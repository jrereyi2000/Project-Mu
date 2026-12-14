"""The NFL weekly mirror's league-office wiring (NFL_WEEKLY_MIRROR_PLAN §2.9, U6).

Two layers, both offline: `pipeline/league_office_mirror.py`'s adapter with every collaborator injected (no network,
no database), and `PRIORITY_MIRROR` / `step_nfl_mirror` / the plan_stage wiring against the league office's fake
deps. A `FakeCursor` only records SQL, so `record_written` is exercised without a PostgreSQL connection.
"""
import copy
import json
import hashlib
import os
import shutil
import subprocess
import types

import pytest

from engines.nfl_mirror import contracts as mirror_contracts
from engines.nfl_mirror import diff as mirror_diff
from engines.nfl_mirror import injuries as mirror_injuries
from engines.nfl_mirror import real_state
from engines.nfl_mirror import store as mirror_store
from engines.nfl_mirror.trades import TradeLeg
from pipeline import league_office as lo
from pipeline import league_office_mirror as lom
from tests.test_league_office import (AZ, CHI, SEASON, FakeCursor, FakeDeps, contract, pid, player,
                                      plan as lo_plan, snapshot)

# Spike A's Injuries / Practice Injuries field, the S18 settings shape (both switches share one record row).
INJURIES_FIELD = {
    "table": "LeagueSetting", "tableId": 4290, "row": 0,
    "fields": {"Injuries": {"field": "Field_100", "off": 0, "on": 1},
               "Practice Injuries": {"field": "Field_110", "off": 0, "on": 1}},
}
ON_EDIT = {"table": "LeagueSetting", "tableId": 4290, "row": 0, "set": {"Field_100": 1, "Field_110": 1}}
OFF_EDIT = {"table": "LeagueSetting", "tableId": 4290, "row": 0, "set": {"Field_100": 0, "Field_110": 0}}

CREATE_GSIS, RELEASE_GSIS, TRADE_GSIS, IR_GSIS, ACTIVATE_GSIS = (
    "00-9001", "00-9002", "00-9003", "00-9004", "00-9005")


# ---------------------------------------------------------------------------------------------- helpers ----
def make_mirror(mode=lom.CATCH_UP, **kw):
    """A MirrorWeek with this week's real week empty; tests pass only the parts they exercise."""
    args = dict(season=SEASON, week=3, real_week=3, stage="REGULAR_WEEK", mode=mode,
                real=types.SimpleNamespace(season=2026, week=3, depth={}))
    args.update(kw)
    return lom.MirrorWeek(**args)


class MirrorDeps(FakeDeps):
    """The league office fakes with one mirrored week injected: no fetch, no store, no database."""

    def __init__(self, snap=None, mirror=None, restore=None, charts=None, **kw):
        super().__init__(snap, **kw)
        self.mirror = mirror
        self.restore = restore
        self.charts = charts or {}
        self.mirror_calls, self.restore_calls, self.chart_calls, self.bound = [], [], [], []

    def mirror_week(self, cur, snapshot, season, stage, week):
        self.mirror_calls.append((season, stage, week))
        return self.mirror

    def mirror_restore(self, cur, season, stage, week):
        self.restore_calls.append((season, stage, week))
        return self.restore

    def chart_override(self, team_index):
        self.chart_calls.append(team_index)
        return self.charts.get(team_index)

    def bind_mirror(self, mirror, plan):
        self.bound.append((mirror, plan))

    def engine_trades(self, cur, season):
        self.calls.append(("engine_trades", season))
        return self.engine_props


class AdapterDeps(MirrorDeps):
    """MirrorDeps whose chart override comes from a real MirrorAdapter bound to this run's plan (S20)."""

    def __init__(self, snap=None, adapter=None, **kw):
        super().__init__(snap, **kw)
        self.adapter = adapter or lom.MirrorAdapter()

    def chart_override(self, team_index):
        self.chart_calls.append(team_index)
        return self.adapter.chart_override(team_index)

    def bind_mirror(self, mirror, plan):
        self.bound.append((mirror, plan))
        self.adapter.bind(mirror, plan)


class RecordingPlan(lo.Plan):
    """A Plan that logs the order step_nfl_mirror applies its parts in."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.log = []

    def set_fields(self, pgid, fields, tag=None):
        self.log.append(("fields", pgid))
        return super().set_fields(pgid, fields, tag=tag)

    def sign_player(self, *a, **kw):
        self.log.append(("sign", a[0]))
        return super().sign_player(*a, **kw)

    def release_player(self, *a, **kw):
        self.log.append(("release", a[0]))
        return super().release_player(*a, **kw)

    def trade_player(self, *a, **kw):
        self.log.append(("trade", a[0]))
        return super().trade_player(*a, **kw)

    def add_records(self, records):
        self.log.append(("records", len(records or [])))
        return super().add_records(records)


def new_plan(snap=None, cls=lo.Plan):
    snap = snap or snapshot()
    return cls(snap, "REGULAR_WEEK", SEASON, 3, None, "seed", {0: CHI, 1: AZ},
               {pid(p["pgid"]): p["pgid"] for p in snap["players"]})


def create_entry(pgid_=5, team=0):
    return {"gsis_id": CREATE_GSIS, "real": types.SimpleNamespace(name="Nate New"),
            "edit": {"pgid": pgid_, "set": {"FirstName": "Nate", "LastName": "New"}},
            "player_id": pid(pgid_), "team_index": team, "list": "Roster", "contract": contract(),
            "position": "WR", "source": "TEMPLATE", "donor_pgid": pgid_}


def injured_snapshot():
    snap = snapshot()
    for p in snap["players"]:
        if p["pgid"] in (2, 3):
            p["injury"] = {"status": "Injured", "type": "Invalid_", "min_weeks": 0, "max_weeks": 0,
                           "injured_reserve": False}
    return snap


def player_sets(p):
    return {e["pgid"]: e["set"] for e in p["edits"].get("players") or []}


# ------------------------------------------------------------------------------ step_nfl_mirror (§2.9) ----
def test_mirrored_week_plans_the_2_9_steps_in_order_with_the_mirror_priority_and_tags():
    mirror = make_mirror(
        creates=[create_entry()],
        ops=[{"kind": "release", "gsis_id": RELEASE_GSIS, "pgid": 1, "why": "cut by the real team"},
             {"kind": "trade", "gsis_id": TRADE_GSIS, "pgid": 3, "to_index": 0, "why": "traded"},
             {"kind": "ir", "gsis_id": IR_GSIS, "pgid": 2},
             {"kind": "activate", "gsis_id": ACTIVATE_GSIS, "pgid": 6}],
        injuries=[{"kind": "HEAL", "gsis_id": TRADE_GSIS, "pgid": 3, "fields": dict(mirror_injuries.HEAL_FIELDS),
                   "weeks": 0, "why": "healthy on the real roster"}],
        ps_signs=[{"pgid": 4, "team_index": 0, "why": "real practice squad has a WR"}],
        setting={"state": "OFF", "edit": dict(OFF_EDIT)},
        review=[{"gsis_id": TRADE_GSIS, "reason": "same name"}],
        counts={"create": 1}, report="1 created")
    p = new_plan(cls=RecordingPlan)

    lo.step_nfl_mirror(p, mirror)

    # creates -> roster ops (in the diff's order) -> injury/IR fields -> practice squad -> the switches record
    # (F2: the signing is claimed before the donor's fields are edited)
    assert p.log == [("sign", 5), ("fields", 5), ("release", 1), ("trade", 3), ("fields", 2), ("fields", 6),
                     ("fields", 3), ("sign", 4), ("records", 1)]
    # every move claims at the mirror priority (the engine-trade level) with `mirror:<kind>:<gsis_id>`
    assert p.claimed[1] == ("release", 0, lo.PRIORITY_MIRROR)
    assert p.claimed[3] == ("trade", 0, lo.PRIORITY_MIRROR)
    assert p.claimed[5] == ("sign", 0, lo.PRIORITY_MIRROR)
    assert p.claimed[4] == ("sign", 0, lo.PRIORITY_MIRROR)
    assert [s["pgid"] for s in p.signs] == [5, 4]
    assert [s["priority"] for s in p.signs] == [lo.PRIORITY_MIRROR, lo.PRIORITY_MIRROR]
    assert [s["tag"] for s in p.signs] == [f"mirror:create:{CREATE_GSIS}", "mirror:ps:4"]
    for tag in (f"mirror:release:{RELEASE_GSIS}", f"mirror:trade:{TRADE_GSIS}", f"mirror:ir:{IR_GSIS}",
                f"mirror:activate:{ACTIVATE_GSIS}"):
        assert p.results[tag][0] is True, tag
    assert p.trades == [(1, 0, 3)] and p.release == [1]
    assert p.edits[2]["set"] == {"IsInjuredReserve": True}
    assert p.edits[6]["set"] == {"IsInjuredReserve": False}
    assert p.edits[3]["set"] == mirror_injuries.HEAL_FIELDS
    assert p.records == [OFF_EDIT]
    assert p.db["mirror_setting"] == {"state": "OFF", "season": SEASON, "week": 3}
    assert p.counts["mirror_moves"] == 3

    # one transactions row per applied SIGN / RELEASE / TRADE, with the real gsis id and Madden team ids
    txns = p.db["mirror"]["transactions"]
    assert [t["kind"] for t in txns] == ["SIGN", "RELEASE", "TRADE"]
    assert (txns[0]["gsis_id"], txns[0]["to_team_id"], txns[0]["player_name"]) == (CREATE_GSIS, CHI, "Nate New")
    assert (txns[1]["gsis_id"], txns[1]["from_team_id"], txns[1]["player_id"]) == (RELEASE_GSIS, CHI, pid(1))
    assert (txns[2]["from_team_id"], txns[2]["to_team_id"]) == (AZ, CHI)

    doc, _ = p.finalize()
    # signing tags are noted when finalize resolves the queued signings against the contract rows
    assert p.results[f"mirror:create:{CREATE_GSIS}"][0] is True
    assert p.results["mirror:ps:4"][0] is True
    assert doc["release"] == [1]
    assert [s["pgid"] for s in doc["sign"]] == [5, 4]
    assert doc["trade"] == [{"from_team_index": 1, "to_team_index": 0, "pgids": [3], "picks": []}]
    assert OFF_EDIT in doc["records"]
    assert {e["pgid"] for e in doc["players"]} == {2, 3, 5, 6}


def test_plan_stage_uses_the_mirror_week_instead_of_engine_trades():
    snap = snapshot()
    mirror = make_mirror(ops=[{"kind": "trade", "gsis_id": TRADE_GSIS, "pgid": 3, "to_index": 0,
                               "why": "traded"}],
                         review=[{"gsis_id": TRADE_GSIS, "reason": "same name"}],
                         counts={"trade": 1}, report="1 traded")
    deps = MirrorDeps(snap, mirror=mirror)
    deps.engine_props = [{"id": 41, "status": "APPROVED", "flags": [], "refusals": 0,
                          "assets": [{"type": "PLAYER", "player_id": pid(1), "from": CHI, "to": AZ}]}]

    p = lo_plan("REGULAR_WEEK", snap=snap, deps=deps)

    # league_week: the snapshot's week 3 is played, so this write plans week 4
    assert deps.mirror_calls == [(SEASON, "REGULAR_WEEK", 4)]
    assert ("engine_trades", SEASON) not in deps.calls             # the mirror replaced the step
    assert p["db"]["engine_trades"] == []
    assert {(x["from_team_index"], x["to_team_index"], tuple(x["pgids"]))
            for x in p["edits"]["trade"]} == {(1, 0, (3,))}
    assert deps.bound and deps.bound[0][0] is mirror
    assert p["summary"]["mirror"]["mode"] == lom.CATCH_UP
    assert p["summary"]["mirror"]["review"] == [{"gsis_id": TRADE_GSIS, "reason": "same name"}]
    assert [t["kind"] for t in p["db"]["mirror"]["transactions"]] == ["TRADE"]
    json.dumps(p["db"]["mirror"])                                  # JSON-safe: plan_record / --recover


def test_a_week_without_a_mirror_plans_exactly_as_before():
    plain = lo_plan("REGULAR_WEEK", snap=snapshot(), deps=FakeDeps())
    deps = MirrorDeps(snapshot(), mirror=None)
    typed = lo_plan("REGULAR_WEEK", snap=snapshot(), deps=deps)

    assert deps.mirror_calls == [(SEASON, "REGULAR_WEEK", 4)]      # asked, answered None: not a mirrored week
    assert typed["edits"] == plain["edits"]
    assert "mirror" not in typed["summary"] and "mirror_setting" not in typed["db"]
    assert sorted(typed["summary"]) == sorted(plain["summary"])


def test_a_week_without_a_mirror_restores_the_injury_switches_the_mirror_left_off():
    deps = MirrorDeps(mirror=None, restore={"state": "ON", "edit": dict(ON_EDIT)})
    p = lo_plan("REGULAR_WEEK", deps=deps)

    assert deps.restore_calls == [(SEASON, "REGULAR_WEEK", 4)]
    assert ON_EDIT in p["edits"]["records"]
    assert p["db"]["mirror_setting"] == {"state": "ON", "season": SEASON, "week": 4}


def test_a_catch_up_week_skips_step_injuries_and_the_waivers():
    mirror = make_mirror(injuries=[{"kind": "INJURY", "gsis_id": IR_GSIS, "pgid": 2,
                                    "fields": {"InjuryStatus": "Injured"}, "weeks": 2, "why": "real IR"}],
                         injury_players={2})
    deps = MirrorDeps(injured_snapshot(), mirror=mirror)
    deps.released = [5]
    plain_deps = MirrorDeps(injured_snapshot(), mirror=None)
    plain_deps.released = [5]

    plain = lo_plan("REGULAR_WEEK", snap=injured_snapshot(), deps=plain_deps)
    p = lo_plan("REGULAR_WEEK", snap=injured_snapshot(), deps=deps)

    assert ("waivers", [pid(5)]) in plain_deps.calls
    assert not any(c[0] == "waivers" for c in deps.calls)          # never in a mirrored week
    assert "MinInjuryDuration" in player_sets(plain)[2]            # Madden's own clock, without the mirror
    sets = player_sets(p)
    assert sets[2] == {"InjuryStatus": "Injured"}                  # the mirror's fields, not a second duration
    assert 3 not in sets                                           # the whole step is skipped in a catch-up week


def test_a_live_week_spares_the_mirrors_players_and_turns_both_switches_on():
    mirror = make_mirror(mode=lom.LIVE, setting={"state": "ON", "edit": dict(ON_EDIT)}, injury_players={2},
                         injuries=[{"kind": "INJURY", "gsis_id": IR_GSIS, "pgid": 2,
                                    "fields": {"InjuryStatus": "Injured"}, "weeks": 4, "why": "IR placement"}])
    deps = MirrorDeps(injured_snapshot(), mirror=mirror)

    p = lo_plan("REGULAR_WEEK", snap=injured_snapshot(), deps=deps)

    sets = player_sets(p)
    assert sets[2] == {"InjuryStatus": "Injured"}                  # D12: the mirror's player is left alone
    assert "MinInjuryDuration" in sets[3]                          # Madden's own injury clock still runs
    assert ON_EDIT in p["edits"]["records"]                        # D10: both switches back on
    assert p["db"]["mirror_setting"] == {"state": "ON", "season": SEASON, "week": 3}

    cur = FakeCursor()
    lo.record_written(cur, p, 77)
    states = [a for s, a in cur.sql if s.startswith("UPDATE nfl_mirror_settings SET injuries_state")]
    assert states == [("ON", 1)]                                   # recorded once, for this write

    # the first live week writes the record once: once ON, `_setting` has nothing left to write
    assert lom._setting({"injuries_state": "OFF", "madden_injuries_field": INJURIES_FIELD},
                        lom.LIVE) == {"state": "ON", "edit": ON_EDIT}
    assert lom._setting({"injuries_state": "ON", "madden_injuries_field": INJURIES_FIELD}, lom.LIVE) is None


def test_the_first_catch_up_week_turns_both_switches_off_once():
    settings = {"injuries_state": "ON", "madden_injuries_field": INJURIES_FIELD}
    assert lom._setting(settings, lom.CATCH_UP) == {"state": "OFF", "edit": OFF_EDIT}
    settings["injuries_state"] = "OFF"
    assert lom._setting(settings, lom.CATCH_UP) is None


def test_the_restore_turns_the_switches_on_only_while_the_mirror_is_off_and_they_are_off():

    class Store:
        def __init__(self):
            self.settings = {"injuries_state": "OFF", "madden_injuries_field": INJURIES_FIELD}
            self.active = False

        def read_settings(self, cur):
            return dict(self.settings)

        def mirror_active(self, cur, season, stage, week):
            return self.active

    store = Store()
    adapter = lom.MirrorAdapter(store=store)
    assert adapter.mirror_restore(FakeCursor(), SEASON, "REGULAR_WEEK", 3) == {"state": "ON", "edit": ON_EDIT}
    store.settings["injuries_state"] = "ON"
    assert adapter.mirror_restore(FakeCursor(), SEASON, "REGULAR_WEEK", 3) is None
    store.settings["injuries_state"] = "OFF"
    store.active = True                                            # a LIVE week restores through its own week
    assert adapter.mirror_restore(FakeCursor(), SEASON, "REGULAR_WEEK", 3) is None


# ------------------------------------------------------------------------------------ the declared switch ----
def test_a_release_then_a_sign_to_another_team_is_a_declared_switch():
    p = new_plan()
    assert p.release_player(1, lo.PRIORITY_MIRROR, "cut by the real team")
    assert p.sign_player(1, 1, "Roster", contract(), lo.PRIORITY_MIRROR, "claimed by the real ARI")

    assert p.switches == {1}
    assert p.signs[-1]["switch"] is True
    assert p.claimed[1] == ("sign", 1, lo.PRIORITY_MIRROR)
    p.set_fields(1, {"InjuryStatus": "Injured"})                    # a switch is not a departure: fields may ride
    doc, _ = p.finalize()
    assert doc["release"] == [1]
    assert doc["sign"] == [{"pgid": 1, "team_index": 1, "list": "Roster",
                            "contract": p.signs[0]["block"], "switch": True}]


def test_a_same_team_double_move_is_still_refused_and_never_a_switch():
    p = new_plan()
    assert p.release_player(2, lo.PRIORITY_STAGE, "cut")
    assert p.sign_player(2, 0, "Roster", contract(), lo.PRIORITY_MIRROR, "re-sign", tag="promotion") is False
    assert p.results["promotion"] == (False, "P L2 already has a release this write")
    assert p.switches == set() and p.signs == []


def test_step_nfl_mirror_emits_the_switch_only_for_the_pair():
    mirror = make_mirror(ops=[{"kind": "release", "gsis_id": RELEASE_GSIS, "pgid": 1,
                               "why": "off the real roster"},
                              {"kind": "sign", "gsis_id": RELEASE_GSIS, "pgid": 1, "to_index": 1,
                               "list": "Roster", "contract": contract(), "why": "claimed by the real ARI"}])
    p = new_plan()

    lo.step_nfl_mirror(p, mirror)

    doc, _ = p.finalize()
    assert doc["sign"][0]["switch"] is True
    assert [t["kind"] for t in p.db["mirror"]["transactions"]] == ["RELEASE", "SIGN"]
    assert p.results[f"mirror:sign:{RELEASE_GSIS}"][0] is True


# ------------------------------------------------ audit-5 U18 R3/R4: same-team list changes ----
def deal_contract():
    """A contract with real money (the test `contract()` is already in $10,000 units, so it writes zero)."""
    return contract(sal=(10_000_000, 12_000_000, 9_000_000, 8_000_000), bon=(5_000_000, 5_000_000, 5_000_000, 0))


def list_op(pgid_, gsis, to_index, list_, contract_=None, why="real list"):
    return {"kind": "list", "gsis_id": gsis, "pgid": pgid_, "to_index": to_index, "list": list_,
            "contract": contract_, "why": why}


def test_r3_a_promotion_is_one_list_change_with_no_release_or_signing():
    p = new_plan()                                  # pgid 6 is ARI's PracticeSquad player
    mirror = make_mirror(ops=[list_op(6, "00-r3a", 1, "Roster", deal_contract())])

    lo.step_nfl_mirror(p, mirror)

    doc, _ = p.finalize()
    assert "release" not in doc and "sign" not in doc
    assert [entry["pgid"] for entry in doc["lists"]] == [6]
    assert doc["lists"][0]["list"] == "Roster" and doc["lists"][0]["contract"]["Length"] == 4
    assert p.roster_status(6) == ("Signed", 1) and 6 in p.rosters()[1]
    assert p.cap[1][0] < 0 and p.cap[1][1] < 0 and p.cap[1][2] > 0      # the new deal's cap hit
    assert p.db["mirror"]["transactions"] == []                         # not a signing: no transactions row
    assert p.db["mirror"]["outcomes"]["mirror:list:00-r3a"] == ["WRITTEN", None]


def test_r3_a_demotion_frees_the_old_deal_and_leaves_no_transaction():
    p = new_plan()                                  # pgid 2 is CHI active
    old_block = lo.snapshot_block(p.players[2]["contract"])
    mirror = make_mirror(ops=[list_op(2, "00-r3b", 0, "PracticeSquad",
                                     why="real practice squad")])

    lo.step_nfl_mirror(p, mirror)

    doc, _ = p.finalize()
    assert "release" not in doc and "sign" not in doc
    assert doc["lists"] == [{"pgid": 2, "team_index": 0, "list": "PracticeSquad"}]
    assert p.roster_status(2) == ("PracticeSquad", 0) and 2 not in p.rosters()[0]
    room, nxt, base = lo.release_cap(old_block)
    assert p.cap[0] == [room, nxt, -base]
    assert p.db["mirror"]["transactions"] == []
    assert p.db["mirror"]["outcomes"]["mirror:list:00-r3b"] == ["WRITTEN", None]


def test_r3_a_jr_claim_or_another_engine_claim_refuses_the_list_change():
    p = new_plan()
    assert p.release_player(6, lo.PRIORITY_JR, "JR cuts him")
    mirror = make_mirror(ops=[list_op(6, "00-r3c", 1, "Roster", deal_contract())])

    lo.step_nfl_mirror(p, mirror)

    doc, _ = p.finalize()
    assert "lists" not in doc and doc["release"] == [6]
    assert p.db["mirror"]["outcomes"]["mirror:list:00-r3c"][0] == "REFUSED"
    assert p.db["mirror"]["outcomes"]["mirror:list:00-r3c"][1]      # JR's release left him no roster to change

    p = new_plan()
    assert p.trade_player(2, 1, lo.PRIORITY_DRIFT, "the drift engine trades him")
    mirror = make_mirror(ops=[list_op(2, "00-r3d", 0, "PracticeSquad")])
    lo.step_nfl_mirror(p, mirror)
    doc, _ = p.finalize()
    assert "lists" not in doc
    assert p.db["mirror"]["outcomes"]["mirror:list:00-r3d"][0] == "REFUSED"
    assert "already has a trade" in p.db["mirror"]["outcomes"]["mirror:list:00-r3d"][1]


def test_r4_a_trade_with_a_list_change_carries_it_in_the_same_trade_entry():
    p = new_plan()                                  # pgid 2 CHI active -> ARI practice squad
    mirror = make_mirror(ops=[{"kind": "trade", "gsis_id": "00-r4", "pgid": 2, "to_index": 1,
                               "list": "PracticeSquad", "contract": None, "why": "trade T7"}])

    lo.step_nfl_mirror(p, mirror)

    doc, _ = p.finalize()
    assert doc["trade"] == [{"from_team_index": 0, "to_team_index": 1, "pgids": [2], "picks": [],
                             "lists": [{"pgid": 2, "list": "PracticeSquad", "contract": None}]}]
    assert doc["trade"][0]["lists"] and "sign" not in doc and "release" not in doc
    assert p.roster_status(2) == ("PracticeSquad", 1)
    assert [t["kind"] for t in p.db["mirror"]["transactions"]] == ["TRADE"]   # the authoritative TRADED row stays


def test_r4_a_promoting_trade_gets_the_new_deal_and_its_cap_salary():
    p = new_plan()                                  # pgid 6 ARI practice squad -> CHI active
    mirror = make_mirror(ops=[{"kind": "trade", "gsis_id": "00-r4b", "pgid": 6, "to_index": 0,
                               "list": "Roster", "contract": deal_contract(), "why": "trade T8"}])

    lo.step_nfl_mirror(p, mirror)

    doc, _ = p.finalize()
    promoted = doc["trade"][0]["lists"][0]
    assert promoted["pgid"] == 6 and promoted["list"] == "Roster"
    # The virtual status is canonical, not the native list name (audit-5 N1): every Signed reader, the real-chart
    # filter included, must see the promoted man as active. The writer payload above keeps the list name "Roster".
    assert p.roster_status(6) == ("Signed", 0)
    assert promoted["contract"]["Length"] == 4
    assert next(x for x in doc["players"] if x["pgid"] == 6)["set"]["PLYR_CAPSALARY"] == \
        lo._clamp(lo.block_hit(promoted["contract"], 0), lo.CAPSALARY_RANGE)
    assert p.cap[0][0] < 0 and p.cap[0][1] < 0 and p.cap[0][2] > 0


def test_a_list_change_conflicts_with_a_players_edit_that_sets_its_fields():
    p = new_plan()
    assert p.change_list(2, "PracticeSquad", None, lo.PRIORITY_MIRROR, "bench")
    p.set_fields(2, {"ContractStatus": "Signed"})
    with pytest.raises(lo.CompositionError, match="list move sets ContractStatus"):
        p.finalize()


def test_the_move_ledger_records_a_list_change_as_PS_with_both_lists():
    snap = snapshot()
    real = types.SimpleNamespace(season=2026, week=3, mode="CATCH_UP", depth={})
    roster = types.SimpleNamespace(ops=[list_op(2, "00-ledger", 0, "PracticeSquad")])
    moves = lom._moves(real, roster, [], [], [], [], None, {}, {0: CHI}, {}, snap)
    assert [(m["kind"], m["pgid"], m["detail"].get("list"), m["detail"].get("from_list")) for m in moves] == [
        ("PS", 2, "PracticeSquad", "Roster")]
    trade_roster = types.SimpleNamespace(ops=[{"kind": "trade", "gsis_id": "00-ledger-t", "pgid": 6,
                                               "to_index": 0, "list": "Roster", "why": "trade"}])
    moves = lom._moves(real, trade_roster, [], [], [], [], None, {}, {0: CHI}, {}, snap)
    assert [(m["kind"], m["detail"].get("list"), m["detail"].get("from_list")) for m in moves] == [
        ("TRADE", "Roster", "PracticeSquad")]


# ---------------------------------------------------------------------------------------------- S20 / charts ----
def s20_snapshot():
    return snapshot(players=[player(2, 0, pos="WR", injury={"status": "Injured", "type": "Invalid_", "min_weeks": 3,
                                                             "max_weeks": 5, "injured_reserve": True})])


def s20_mirror():
    return make_mirror(mode=lom.LIVE, codes={0: "CHI"}, links={IR_GSIS: 2},
                       real=types.SimpleNamespace(season=2026, week=3, depth={"CHI": {"WR": [IR_GSIS]}}),
                       ops=[{"kind": "activate", "gsis_id": IR_GSIS, "pgid": 2}],
                       injuries=[{"kind": "HEAL", "gsis_id": IR_GSIS, "pgid": 2,
                                  "fields": dict(mirror_injuries.HEAL_FIELDS), "weeks": 0,
                                  "why": "healthy on the real roster"}],
                       injury_players={2})


def test_s20_heal_and_activation_ride_the_same_write_and_reach_the_chart():
    snap = s20_snapshot()
    mirror = s20_mirror()
    p = new_plan(snap)
    adapter = lom.MirrorAdapter()
    adapter.bind(mirror, p)

    assert adapter.chart_override(0) == {}                          # still hurt in the snapshot: dropped

    lo.step_nfl_mirror(p, mirror)

    assert p.edits[2]["set"] == dict(mirror_injuries.HEAL_FIELDS, IsInjuredReserve=False)
    assert adapter.chart_override(0) == {"WR": [2]}                 # the real chart sees the post-write roster


def test_s20_the_real_chart_goes_in_front_of_the_engines():
    snap = s20_snapshot()
    mirror = s20_mirror()
    deps = AdapterDeps(snap, mirror=mirror, adapter=lom.MirrorAdapter())

    p = lo_plan("REGULAR_WEEK", snap=snap, deps=deps)

    assert deps.chart_calls and deps.bound
    charts = {c["team_index"]: c["slots"] for c in p["edits"]["depthCharts"]}
    assert charts[0]["WR"][0] == 2                                  # the healed, activated real starter
    assert p["db"]["charts"][0] == {"team_index": 0, "team_id": CHI, "source": "MU_COACH"}


# ------------------------------------------------------------------------------------------ created players ----
class FakeMirrorStore:
    """The handful of store calls plan_week makes, recorded instead of run."""

    def __init__(self, settings=None):
        self.settings = dict(settings or {"injuries_state": "ON", "madden_injuries_field": INJURIES_FIELD})
        self.active = True
        self.weeks, self.moves = [], []

    def read_settings(self, cur):
        return dict(self.settings)

    def links(self, cur):
        return {}

    def mirror_active(self, cur, season, stage, week):
        return self.active

    def record_week(self, cur, season, week, **fields):
        self.weeks.append((season, week, fields))

    def record_moves(self, cur, season, week, moves, replace=False):
        self.moves.append((season, week, list(moves), replace))


def creation_adapter(snap, real_card=None, later=None, roster_plan=None, match_links=None, contract_book=None):
    """A real MirrorAdapter with fetch/build/diff fakes: the whole plan_week path runs offline."""
    store = FakeMirrorStore()
    real_card = real_card or real_state.RealPlayer(
        gsis_id=CREATE_GSIS, name="Nate New", position="WR", team="CHI", status="ACTIVE", designation="",
        college="State U", birth_date="2000-04-02", height_in=72, weight_lbs=200, entry_year=2022, jersey=12)
    real = real_state.RealWeek(season=2026, week=3, mode=real_state.CATCH_UP, rosters={"CHI": [real_card]},
                               depth={"CHI": {"WR": [real_card.gsis_id]}})
    roster_plan = roster_plan or types.SimpleNamespace(ops=[], creates=[real_card], ps_fill=[],
                                                       review=[{"gsis_id": real_card.gsis_id, "reason": "reviewed"}],
                                                       unlinked_new=[])
    files = {name: types.SimpleNamespace(path=f"/fake/{name}.csv")
             for name in ("rosters", "injuries", "depth", "games", "contracts")}
    adapter = lom.MirrorAdapter(
        store=store, fetch=lambda season, refresh=True: dict(files), read_rows=lambda f: [],
        sources=lambda f: {"rosters": "sha256"}, build=lambda *a, **k: real,
        later=lambda *a, **k: later or {},
        head_coaches=lambda rows, season, week: {}, plan_rosters=lambda *a: roster_plan,
        read_trades=lambda: [],
        contract_book=contract_book or (lambda path: types.SimpleNamespace(
            contract_for=lambda *a, **k: contract())),
        read_staff=lambda: {}, real_staff=lambda *a, **k: [], apply_staff=lambda *a, **k: [],
        ea_iteration=None, ea_items=None, ea_index=None, ea_find=None,
        match_links=match_links,
        donor_links=lambda cur, links, real_gsis: set(),
        team_codes=lambda snapshot, season=None: {"CHI": 0, "ARI": 1},
        team_ids=lambda cur, snapshot: {0: CHI, 1: AZ},
        user_team_ids=lambda cur: set(),
        pid_by_pgid=lambda cur: {p["pgid"]: pid(p["pgid"]) for p in snap["players"]},
        free_pool=lambda cur, season, target: [{"id": pid(4), "pos": "WR", "ovr": 80}],
        cap=lambda snapshot: 255_400_000)
    return adapter, store


def test_a_created_player_gets_a_template_edit_and_a_created_link_with_his_evidence():
    snap = snapshot()
    adapter, store = creation_adapter(snap)

    mirror = adapter.plan_week(FakeCursor(), snap, SEASON, "REGULAR_WEEK", 3)

    assert len(mirror.creates) == 1
    c = mirror.creates[0]
    assert (c["gsis_id"], c["donor_pgid"], c["source"], c["player_id"]) == (CREATE_GSIS, 5, "TEMPLATE", pid(5))
    assert c["evidence"] == {"name": "Nate New", "position": "WR", "college": "State U",
                             "birth_date": "2000-04-02", "source": "TEMPLATE", "donor_pgid": 5,
                             "evidence": lom.CREATION_EVIDENCE}
    assert c["edit"]["set"]["FirstName"] == "Nate" and c["edit"]["set"]["LastName"] == "New"

    rec = mirror.record()
    # F2: a created link is not preloaded; `step_nfl_mirror` appends it only after the signing is accepted
    assert rec["links"] == []
    assert mirror.links[CREATE_GSIS] == 5
    assert rec["review"] == [{"gsis_id": CREATE_GSIS, "reason": "reviewed"}]      # U12 shape, surfaced
    json.dumps(rec)                                                               # plan_record / --recover safe

    season, week, fields = store.weeks[0]
    assert (season, week, fields["status"], fields["mode"]) == (SEASON, 3, "PLANNED", real_state.CATCH_UP)
    moves = store.moves[0]
    assert moves[3] is True                                                       # replace=True
    kinds = [m["kind"] for m in moves[2]]
    assert "CREATE" in kinds and "SETTING" in kinds and "CHART" in kinds


def test_record_written_stores_the_transactions_and_the_created_link(monkeypatch):
    snap = snapshot()
    adapter, _ = creation_adapter(snap)
    mirror = adapter.plan_week(FakeCursor(), snap, SEASON, "REGULAR_WEEK", 3)
    deps = AdapterDeps(snap, mirror=mirror, adapter=adapter)

    p = lo_plan("REGULAR_WEEK", snap=snap, deps=deps)

    assert p["db"]["mirror"]["links"][0]["evidence"]["name"] == "Nate New"
    cur = FakeCursor()
    lo.record_written(cur, p, 77)

    links = [a for s, a in cur.sql if s.startswith("INSERT INTO nfl_player_links")]
    assert links and links[0][0] == pid(5) and links[0][1] == CREATE_GSIS
    evidence = getattr(links[0][2], "obj", links[0][2])             # psycopg3 Jsonb wraps the evidence dict
    assert evidence["name"] == "Nate New"
    txns = [a for s, a in cur.sql if s.startswith("INSERT INTO transactions")]
    assert txns and txns[0][3] == "SIGNED" and txns[0][9] == f"mirror:{SEASON}:3:{CREATE_GSIS}:SIGN"
    # F3: the move rows take their own outcomes (`detail.tag`), not a blanket WRITTEN
    updates = [a for s, a in cur.sql if s.startswith("UPDATE nfl_mirror_moves SET status = %s")]
    assert updates and ("WRITTEN", None, SEASON, 3, f"mirror:create:{CREATE_GSIS}") in updates
    states = [a for s, a in cur.sql if s.startswith("UPDATE nfl_mirror_settings SET injuries_state")]
    assert states == [("OFF", 1)]                                                 # the catch-up turned them off


# ------------------------------------------------------------------- audit-4 U6 F1: creation state ----
def real_card(status="ACTIVE", gsis=CREATE_GSIS, team="CHI", position="WR"):
    return real_state.RealPlayer(gsis_id=gsis, name="Nate New", position=position, team=team, status=status,
                                 designation="", college="State U", birth_date="2000-04-02",
                                 height_in=72, weight_lbs=200, entry_year=2022, jersey=12)


@pytest.mark.parametrize("status", ["IR", "PUP", "NFI"])
def test_f1_a_created_reserve_player_is_reserve_and_injured_in_the_same_edit(status):
    snap = snapshot()
    adapter, _ = creation_adapter(
        snap, real_card=real_card(status=status),
        later={4: {CREATE_GSIS: {"status": "ACTIVE", "report_status": None}}})

    mirror = adapter.plan_week(FakeCursor(), snap, SEASON, "REGULAR_WEEK", 3)

    c = mirror.creates[0]
    assert c["list"] == "Roster"
    assert c["edit"]["set"]["IsInjuredReserve"] is True
    assert c["edit"]["set"]["InjuryStatus"] == "Injured"
    assert c["edit"]["set"]["MinInjuryDuration"] == 1          # week 4 is his next healthy week
    assert mirror.links[CREATE_GSIS] == c["donor_pgid"]        # registered before chart/injury reconciliation
    assert mirror.injuries == []                               # F1: `_injuries` does not add a duplicate row
    assert c["donor_pgid"] in mirror.injury_players


def test_f1_a_created_active_starter_is_healthy_normalized_and_first_in_the_real_slot():
    snap = snapshot()
    for p in snap["players"]:                                  # an injured/IR spare record is fully normalized
        if p["pgid"] == 5:
            p["injury"] = {"status": "Injured", "type": "Invalid_", "min_weeks": 3, "max_weeks": 5,
                           "injured_reserve": True}
    adapter, _ = creation_adapter(snap, real_card=real_card(status="ACTIVE"))

    mirror = adapter.plan_week(FakeCursor(), snap, SEASON, "REGULAR_WEEK", 3)

    c = mirror.creates[0]
    assert c["list"] == "Roster"
    assert c["edit"]["set"]["IsInjuredReserve"] is False
    assert c["edit"]["set"]["InjuryStatus"] == "Uninjured"
    assert c["edit"]["set"]["MinInjuryDuration"] == 0 and c["edit"]["set"]["MaxInjuryDuration"] == 0

    p = new_plan(snap)
    adapter.bind(mirror, p)
    assert adapter.chart_override(0) == {}                     # not signed yet: no real slot
    lo.step_nfl_mirror(p, mirror)
    assert adapter.chart_override(0) == {"WR": [c["donor_pgid"]]}


def test_f1_a_created_practice_squad_player_signs_to_the_practice_squad():
    snap = snapshot()
    adapter, _ = creation_adapter(snap, real_card=real_card(status="PS"))

    mirror = adapter.plan_week(FakeCursor(), snap, SEASON, "REGULAR_WEEK", 3)

    c = mirror.creates[0]
    assert c["list"] == "PracticeSquad"
    p = new_plan(snap)
    lo.step_nfl_mirror(p, mirror)
    assert p.signs[0]["list"] == "PracticeSquad" and p.signs[0]["block"] is None


# ------------------------------------------------------------------- audit-4 U6 F2: refused creation ----
def test_f2_a_refused_creation_leaves_no_edit_link_or_transaction():
    snap = snapshot()
    mirror = make_mirror(creates=[create_entry()])
    p = new_plan(snap)
    assert p.sign_player(5, 1, "Roster", contract(), lo.PRIORITY_JR, "JR signs him first")
    p.db["mirror"] = mirror.record()

    lo.step_nfl_mirror(p, mirror)

    assert p.edits.get(5) is None                              # no FirstName/LastName edit on JR's player
    assert p.db["mirror"]["links"] == []
    assert p.db["mirror"]["transactions"] == []
    assert p.db["mirror"]["outcomes"][f"mirror:create:{CREATE_GSIS}"][0] == "REFUSED"


def test_f2_a_creation_without_a_contract_is_refused_before_the_edit():
    snap = snapshot()
    entry = create_entry()
    entry["contract"] = None
    mirror = make_mirror(creates=[entry])
    p = new_plan(snap)
    p.db["mirror"] = mirror.record()

    lo.step_nfl_mirror(p, mirror)

    assert p.edits.get(5) is None
    assert p.db["mirror"]["links"] == []
    outcome = p.db["mirror"]["outcomes"][f"mirror:create:{CREATE_GSIS}"]
    assert outcome[0] == "REFUSED" and "needs a contract" in outcome[1]


def test_f2_a_mirror_sign_cannot_ride_a_release_jr_already_planned():
    snap = snapshot()
    p = new_plan(snap)
    assert p.release_player(1, lo.PRIORITY_JR, "JR cuts him")
    mirror = make_mirror(ops=[
        {"kind": "release", "gsis_id": RELEASE_GSIS, "pgid": 1, "why": "off the real roster"},
        {"kind": "sign", "gsis_id": RELEASE_GSIS, "pgid": 1, "to_index": 1, "list": "Roster",
         "contract": contract(), "why": "claimed by the real ARI"}])
    p.db["mirror"] = mirror.record()

    lo.step_nfl_mirror(p, mirror)

    assert p.switches == set()                                 # JR's free-agent outcome stands
    assert p.roster_status(1) == ("FreeAgent", lo.FREE_AGENT_TEAM)
    assert p.db["mirror"]["transactions"] == []
    for kind in ("release", "sign"):
        assert p.db["mirror"]["outcomes"][f"mirror:{kind}:{RELEASE_GSIS}"][0] == "REFUSED"


def test_f2_a_same_owner_release_then_sign_is_still_a_declared_switch():
    snap = snapshot()
    p = new_plan(snap)
    mirror = make_mirror(ops=[
        {"kind": "release", "gsis_id": RELEASE_GSIS, "pgid": 1, "why": "off the real roster"},
        {"kind": "sign", "gsis_id": RELEASE_GSIS, "pgid": 1, "to_index": 1, "list": "Roster",
         "contract": contract(), "why": "claimed by the real ARI"}])

    lo.step_nfl_mirror(p, mirror)

    assert p.switches == {1}
    assert [t["kind"] for t in p.db["mirror"]["transactions"]] == ["RELEASE", "SIGN"]


# ------------------------------------------------------------------- audit-4 U6 F3: move outcomes ----
def test_f3_a_refused_move_is_recorded_refused_and_only_applied_moves_are_written():
    snap = snapshot()
    p = new_plan(snap)
    assert p.release_player(3, lo.PRIORITY_JR, "JR cuts him first")
    trade_tag = f"mirror:trade:{TRADE_GSIS}"
    release_tag = f"mirror:release:{RELEASE_GSIS}"
    mirror = make_mirror(
        ops=[{"kind": "trade", "gsis_id": TRADE_GSIS, "pgid": 3, "to_index": 0, "why": "traded"},
             {"kind": "release", "gsis_id": RELEASE_GSIS, "pgid": 1, "why": "cut by the real team"}],
        moves=[{"kind": "TRADE", "gsis_id": TRADE_GSIS, "pgid": 3, "detail": {"tag": trade_tag}},
               {"kind": "RELEASE", "gsis_id": RELEASE_GSIS, "pgid": 1, "detail": {"tag": release_tag}}])
    p.db["mirror"] = mirror.record()

    lo.step_nfl_mirror(p, mirror)

    assert p.db["mirror"]["outcomes"][trade_tag][0] == "REFUSED"
    assert p.db["mirror"]["outcomes"][release_tag][0] == "WRITTEN"
    assert [t["kind"] for t in p.db["mirror"]["transactions"]] == ["RELEASE"]

    rec = {"db": p.db, "season": p.season, "week": p.week, "calendar_year": p.calendar, "edits": {},
           "team_ids": p.teams, "pid_by_pgid": p.pid_by_pgid, "cap": p.cap,
           "trade_cap_db": p.trade_cap_db}
    cur = FakeCursor()
    lo.record_written(cur, rec, 77)
    updates = {args[4]: args[0] for s, args in cur.sql
               if s.startswith("UPDATE nfl_mirror_moves SET status = %s") and args and args[4]}
    assert updates == {trade_tag: "REFUSED", release_tag: "WRITTEN"}
    assert not any(s.startswith("UPDATE nfl_mirror_moves SET status = 'WRITTEN'") for s, _ in cur.sql)
    counts, report = lo._mirror_applied(p.db["mirror"], p.db["mirror"]["outcomes"])
    assert counts == {"release": 1} and "1 refused" in report


def test_f3_every_move_kind_counts_its_own_outcome():
    kinds = ["CREATE", "SIGN", "RELEASE", "TRADE", "IR", "HEAL", "PS", "CHART", "STAFF", "SETTING"]
    moves = [{"kind": kind, "detail": {"tag": f"mirror:test:{kind.lower()}"}} for kind in kinds]
    outcomes = {move["detail"]["tag"]: ["WRITTEN", None] for move in moves}
    for kind in ("TRADE", "CHART", "SETTING"):
        outcomes[f"mirror:test:{kind.lower()}"] = ["REFUSED", "refused for the test"]
    mirror = {"real_week": 3, "mode": real_state.CATCH_UP, "review": [], "moves": moves}

    counts, report = lo._mirror_applied(mirror, outcomes)

    assert counts == {kind.lower(): 1 for kind in kinds if kind not in ("TRADE", "CHART", "SETTING")}
    assert "3 refused" in report and "5 roster moves written" in report


# ------------------------------------------------------------------- audit-4 U6 F4: durable links ----
def test_f4_an_ordinary_new_link_is_recorded_with_the_linkers_method_and_evidence():
    snap = snapshot()
    gsis = "00-U13-MATCH"
    details = {gsis: {"player_id": pid(4), "gsis_id": gsis, "method": "OVERRIDE", "score": None,
                      "evidence": {"note": "JR accepted this pair"}}}
    roster_plan = types.SimpleNamespace(ops=[], creates=[], ps_fill=[], review=[], unlinked_new=[(gsis, 4)])
    adapter, _ = creation_adapter(snap, roster_plan=roster_plan, match_links=lambda *a: details)

    mirror = adapter.plan_week(FakeCursor(), snap, SEASON, "REGULAR_WEEK", 3)

    assert mirror.record()["links"] == [{"player_id": pid(4), "gsis_id": gsis, "method": "OVERRIDE",
                                         "score": None, "evidence": {"note": "JR accepted this pair"}}]
    p = {"db": {"mirror": mirror.record()}, "team_ids": {0: CHI}, "pid_by_pgid": {4: pid(4)}}
    cur = FakeCursor()
    lo._record_mirror(cur, p, 77)
    inserts = [a for s, a in cur.sql if s.startswith("INSERT INTO nfl_player_links")]
    assert inserts and inserts[0][0] == pid(4) and inserts[0][1] == gsis and inserts[0][2] == "OVERRIDE"


def test_f4_every_linked_player_is_excluded_as_a_creation_donor():
    links = {"00-OLD": 5, "00-NEW": 4}
    assert lom._donor_links(FakeCursor(), links, {"00-NEW"}) == {5: "00-OLD", 4: "00-NEW"}


def test_f4_the_method_comes_from_the_same_linker_call_as_the_diffs_pair():
    wp = player(7, 0, pos="WR", first="Nate", last="New")
    wp.update({"college": "State U", "height_in": 72, "weight_lbs": 200, "years_pro": 3})
    snap = snapshot(players=[wp])
    card = real_card(status="ACTIVE", gsis="00-9099")
    real = real_state.RealWeek(season=2026, week=3, mode=real_state.CATCH_UP, rosters={"CHI": [card]})

    details = lom._match_links(snap, real, {}, {"CHI": 0})

    assert (details["00-9099"]["player_id"], details["00-9099"]["method"]) == (7, "EXACT")
    assert mirror_diff._new_links({7: wp}, {"00-9099": card}, {}, {"CHI": 0}, 2026) == [("00-9099", 7)]


# ------------------------------------------------------------------- audit-5 U18 R2: real-person identity ----
def test_r2_the_link_evidence_carries_the_real_persons_identity():
    card = real_state.RealPlayer(gsis_id="00-R2-PERSON", name="Real Person", position="WR", team="CHI",
                                 status="ACTIVE", designation="A01", college="State U",
                                 birth_date="2001-02-03", height_in=72, weight_lbs=200, entry_year=2023)
    real = real_state.RealWeek(season=2026, week=3, mode=real_state.CATCH_UP, rosters={"CHI": [card]})
    details = {"00-R2-PERSON": {"player_id": pid(4), "gsis_id": "00-R2-PERSON", "method": "EXACT",
                                "score": 3.0, "evidence": {"position": True, "team": True}}}
    adapter = lom.MirrorAdapter(match_links=lambda *a: details)

    records = adapter._link_records(snapshot(), real, {}, {"CHI": 0}, [("00-R2-PERSON", 4)], {4: pid(4)})

    assert records[0]["evidence"] == {
        "position": True, "team": True,
        "person": {"name": "Real Person", "position": "WR", "college": "State U",
                   "birth_date": "2001-02-03"}}


# ------------------------------------------------------------------- audit-5 U18 R1: donor reservation ----
def _roster_plan(ops=(), creates=(), ps_fill=(), review=(), unlinked_new=()):
    return types.SimpleNamespace(ops=list(ops), creates=list(creates), ps_fill=[dict(s) for s in ps_fill],
                                 review=list(review), unlinked_new=list(unlinked_new))


def test_r1_a_created_donor_and_the_ps_fill_choose_distinct_players():
    """The auditor's two-donor case, offline: the creation takes the lowest-OVR donor and the PS fill the next
    best remaining free agent, never the same pgid (audit-5 U18 R1)."""
    snap = snapshot()
    card = real_card(status="ACTIVE")
    adapter, _ = creation_adapter(
        snap, real_card=card,
        roster_plan=_roster_plan(creates=[card], ps_fill=[{"team_index": 0, "position": "WR"}]))
    adapter.free_pool = lambda *a: [{"id": pid(5), "pos": "WR", "ovr": 99},
                                    {"id": pid(4), "pos": "WR", "ovr": 80}]

    mirror = adapter.plan_week(FakeCursor(), snap, SEASON, "REGULAR_WEEK", 3)

    assert mirror.creates[0]["donor_pgid"] == 5          # production donor choice is unchanged
    assert [s["pgid"] for s in mirror.ps_signs] == [4]    # pre-fix this was 5 and the fill was refused
    p = new_plan(snap)
    p.db["mirror"] = mirror.record()
    lo.step_nfl_mirror(p, mirror)
    assert p.roster_status(5) == ("Signed", 0)
    assert p.roster_status(4) == ("PracticeSquad", 0)
    assert p.db["mirror"]["outcomes"]["mirror:ps:4"] == ["WRITTEN", None]
    assert p.db["mirror"]["outcomes"][f"mirror:create:{CREATE_GSIS}"][0] == "WRITTEN"


def test_r1_an_ordinary_real_signing_consumes_the_top_ps_candidate():
    snap = snapshot()
    signing = {"kind": "sign", "gsis_id": "00-R1-SIGNED", "pgid": 4, "to_index": 1, "list": "Roster",
               "contract": contract(), "why": "real active for ARI"}
    adapter, _ = creation_adapter(
        snap, roster_plan=_roster_plan(ops=[signing], ps_fill=[{"team_index": 0, "position": "WR"}]))
    adapter.free_pool = lambda *a: [{"id": pid(4), "pos": "WR", "ovr": 99},
                                    {"id": pid(5), "pos": "WR", "ovr": 80}]

    mirror = adapter.plan_week(FakeCursor(), snap, SEASON, "REGULAR_WEEK", 3)

    assert [s["pgid"] for s in mirror.ps_signs] == [5]
    p = new_plan(snap)
    p.db["mirror"] = mirror.record()
    lo.step_nfl_mirror(p, mirror)
    assert p.roster_status(4) == ("Signed", 1)            # the ordinary signing
    assert p.roster_status(5) == ("PracticeSquad", 0)     # the PS fill took the next candidate
    assert p.db["mirror"]["outcomes"]["mirror:ps:5"] == ["WRITTEN", None]


def test_r1_multiple_creates_and_fills_never_share_a_pgid():
    snap = snapshot(players=[
        player(1, 0, pos="QB", ovr=85), player(2, 0, ovr=75), player(3, 1, ovr=74),
        player(4, 32, status="FreeAgent", pos="WR", ovr=78),
        player(5, 32, status="FreeAgent", pos="WR", ovr=60),
        player(6, 1, status="PracticeSquad", pos="WR", years_pro=1),
        player(7, 32, status="FreeAgent", pos="QB", ovr=70),
        player(8, 32, status="FreeAgent", pos="QB", ovr=55)])
    qb = real_card(status="ACTIVE", gsis="00-R1-QB", position="QB")
    wr = real_card(status="ACTIVE", gsis="00-R1-WR", position="WR")
    adapter, _ = creation_adapter(
        snap, real_card=wr,
        roster_plan=_roster_plan(creates=[qb, wr],
                                 ps_fill=[{"team_index": 0, "position": "QB"}, {"team_index": 1, "position": "WR"}]))
    adapter.free_pool = lambda *a: [{"id": pid(8), "pos": "QB", "ovr": 99},
                                    {"id": pid(7), "pos": "QB", "ovr": 70},
                                    {"id": pid(5), "pos": "WR", "ovr": 95},
                                    {"id": pid(4), "pos": "WR", "ovr": 40}]

    mirror = adapter.plan_week(FakeCursor(), snap, SEASON, "REGULAR_WEEK", 3)

    creates = {c["gsis_id"]: c["donor_pgid"] for c in mirror.creates}
    fills = [s["pgid"] for s in mirror.ps_signs]
    assert creates == {"00-R1-QB": 8, "00-R1-WR": 5}
    assert fills == [7, 4]
    each = list(creates.values()) + fills
    assert len(each) == len(set(each))                    # no pgid is written twice in one batch


def test_r1_a_jr_preclaim_keeps_its_donor_and_the_ps_fill_uses_another():
    snap = snapshot()
    card = real_card(status="ACTIVE")
    adapter, _ = creation_adapter(
        snap, real_card=card,
        roster_plan=_roster_plan(creates=[card], ps_fill=[{"team_index": 0, "position": "WR"}]))
    adapter.free_pool = lambda *a: [{"id": pid(5), "pos": "WR", "ovr": 99},
                                    {"id": pid(4), "pos": "WR", "ovr": 80}]
    mirror = adapter.plan_week(FakeCursor(), snap, SEASON, "REGULAR_WEEK", 3)

    p = new_plan(snap)
    assert p.sign_player(5, 1, "Roster", contract(), lo.PRIORITY_JR, "JR signs him first")
    p.db["mirror"] = mirror.record()
    lo.step_nfl_mirror(p, mirror)

    assert p.roster_status(5) == ("Signed", 1)            # JR's signing is untouched: no silent rename/link
    assert p.edits.get(5) is None and p.db["mirror"]["links"] == []
    assert p.db["mirror"]["outcomes"][f"mirror:create:{CREATE_GSIS}"][0] == "REFUSED"
    assert p.roster_status(4) == ("PracticeSquad", 0)


def test_r1_an_exhausted_pool_is_an_explicit_refusal():
    snap = snapshot()
    card = real_card(status="ACTIVE")
    adapter, _ = creation_adapter(
        snap, real_card=card,
        roster_plan=_roster_plan(creates=[card], ps_fill=[{"team_index": 1, "position": "WR"}]))
    adapter.free_pool = lambda *a: [{"id": pid(5), "pos": "WR", "ovr": 99}]   # only the creation donor

    mirror = adapter.plan_week(FakeCursor(), snap, SEASON, "REGULAR_WEEK", 3)

    assert [s["pgid"] for s in mirror.ps_signs] == [None]
    refusal = mirror.ps_signs[0]
    assert refusal["tag"] == "mirror:ps:unfilled:1:WR:0" and "no free agent at WR" in refusal["refused"]
    p = new_plan(snap)
    p.db["mirror"] = mirror.record()
    lo.step_nfl_mirror(p, mirror)
    assert p.db["mirror"]["outcomes"][refusal["tag"]][0] == "REFUSED"
    assert "no free agent at WR" in p.db["mirror"]["outcomes"][refusal["tag"]][1]
    moves = lom._moves(mirror.real, mirror, mirror.ps_signs, mirror.creates, [], [], None,
                       mirror.team_index, {}, {}, snap)
    ps_move = next(m for m in moves if m["kind"] == "PS")
    assert ps_move["pgid"] is None and ps_move["detail"]["tag"] == refusal["tag"]


def test_r1_a_replan_after_a_successful_batch_fills_nothing():
    snap = snapshot()
    card = real_card(status="ACTIVE")
    plan_slots = _roster_plan(creates=[card], ps_fill=[{"team_index": 0, "position": "WR"}])
    pool = [{"id": pid(5), "pos": "WR", "ovr": 99}, {"id": pid(4), "pos": "WR", "ovr": 80}]
    adapter, _ = creation_adapter(snap, real_card=card, roster_plan=plan_slots)
    adapter.free_pool = lambda *a: pool
    mirror = adapter.plan_week(FakeCursor(), snap, SEASON, "REGULAR_WEEK", 3)
    assert mirror.creates[0]["donor_pgid"] == 5 and [s["pgid"] for s in mirror.ps_signs] == [4]

    # The write's result: the donor is signed, the substitute is on the practice squad, and the created person's
    # link makes the active player matched. Replanning the same week must not fill a slot a second time.
    after = copy.deepcopy(snap)
    for row in after["players"]:
        if row["pgid"] == 5:
            row["status"], row["team_index"] = "Signed", 0
        elif row["pgid"] == 4:
            row["status"], row["team_index"] = "PracticeSquad", 0
    replan_slots = _roster_plan(ps_fill=[{"team_index": 0, "position": "WR"}])
    adapter2, _ = creation_adapter(after, real_card=card, roster_plan=replan_slots)
    adapter2.free_pool = lambda *a: pool
    mirror2 = adapter2.plan_week(FakeCursor(), after, SEASON, "REGULAR_WEEK", 3)
    assert [s["pgid"] for s in mirror2.ps_signs if s["pgid"] is not None] == []


# ------------------------------------------------------------------- audit-4 U6 F5: as-of boundary ----
@pytest.mark.parametrize("week,expected", [(1, "2026-09-15"), (3, "2026-09-29"), (19, "2027-01-19")])
def test_f5_the_creation_as_of_is_the_diffs_canonical_boundary(week, expected):
    real = types.SimpleNamespace(season=2026, week=week)
    assert lom._week_as_of(real) == mirror_diff._week_as_of(real) == expected


@pytest.mark.parametrize("deal_date,contract_type", [("2026-09-29", "STANDARD"),
                                                     ("2026-09-30", "MINIMUM")])
def test_f5_a_deal_on_the_boundary_is_used_and_the_following_day_is_not(deal_date, contract_type):
    deal = mirror_contracts.OtcDeal(gsis_id=CREATE_GSIS, team="CHI", year_signed=2026, signed=deal_date,
                                    years=3, apy=10.0, total=30.0, guaranteed=0.0, draft_year=2022, active=True)
    book = mirror_contracts.ContractBook({CREATE_GSIS: [deal]})
    snap = snapshot()
    adapter, _ = creation_adapter(snap, real_card=real_card(status="ACTIVE"),
                                  contract_book=lambda path: book)

    mirror = adapter.plan_week(FakeCursor(), snap, SEASON, "REGULAR_WEEK", 3)

    assert mirror.creates[0]["contract"]["contract_type"] == contract_type


# ----------------------------------------------------------- audit-4 U6: real-save acceptance ----
MUBASE = os.path.join(os.environ.get("MU_SAVES_DIR", "/mnt/c/Users/jrere/Documents/Madden NFL 27/saves"),
                      "CAREER-MUBASE")


@pytest.fixture(scope="module")
def mubase_snapshot():
    if not shutil.which("node") or not os.path.exists(MUBASE):
        pytest.skip("node or the CAREER-MUBASE save is not available")
    return lo.Deps().read_snapshot(MUBASE)


def test_f1_a_created_real_reserve_player_is_reserve_and_injured_on_mubase(mubase_snapshot):
    snap = mubase_snapshot
    adapter, _ = creation_adapter(snap, real_card=real_card(status="IR"),
                                  later={4: {CREATE_GSIS: {"status": "ACTIVE", "report_status": None}}})
    mirror = adapter.plan_week(FakeCursor(), snap, SEASON, "REGULAR_WEEK", 3)
    if not mirror.creates:
        pytest.skip("the MUBASE snapshot has no spare free-agent record at WR")
    c = mirror.creates[0]
    donor = next(p for p in snap["players"] if p["pgid"] == c["donor_pgid"])
    assert donor["status"] == "FreeAgent"
    assert c["edit"]["set"]["IsInjuredReserve"] is True
    assert c["edit"]["set"]["InjuryStatus"] == "Injured"
    assert c["edit"]["set"]["MinInjuryDuration"] >= 1
    assert mirror.links[CREATE_GSIS] == c["donor_pgid"]


def test_f1_a_created_real_active_starter_reaches_the_real_slot_on_mubase(mubase_snapshot):
    snap = mubase_snapshot
    adapter, _ = creation_adapter(snap, real_card=real_card(status="ACTIVE"))
    mirror = adapter.plan_week(FakeCursor(), snap, SEASON, "REGULAR_WEEK", 3)
    if not mirror.creates:
        pytest.skip("the MUBASE snapshot has no spare free-agent record at WR")
    c = mirror.creates[0]
    p = lo.Plan(snap, "REGULAR_WEEK", SEASON, 3, None, "seed", {0: CHI, 1: AZ},
                {pid(x["pgid"]): x["pgid"] for x in snap["players"]})
    adapter.bind(mirror, p)

    lo.step_nfl_mirror(p, mirror)

    assert p.roster_status(c["donor_pgid"]) == ("Signed", 0)
    assert adapter.chart_override(0) == {"WR": [c["donor_pgid"]]}
    assert p.edits[c["donor_pgid"]]["set"]["IsInjuredReserve"] is False


# ----------------------------------------------------------- audit-5 U18 R3/R4: actual-save acceptance ----
READER_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "pipeline", "save_reader")
WRITER = os.path.join(READER_DIR, "save_writer.mjs")
CAP = 255_400_000
NO_REF = "0" * 32

INSPECT_JS = r'''
import Franchise from 'madden-franchise';
import { decodeRef } from './lib.mjs';
import { leagueContext, moveTables, readList } from './sign.mjs';
const save = process.argv[1];
const want = new Set(process.argv.slice(2).map(Number));
const f = await Franchise.create(save, { autoParse: true, saveOnChange: false });
const tables = moveTables(f);
const ctx = await leagueContext(tables);
const { playerTable: players, teamTable, PID } = ctx;
const league = await tables.byName('League');
const members = async bits => {
  const list = await readList(tables, bits, 'inspect');
  return list ? list.before.map(decodeRef).filter(d => d && d.table === PID)
    .map(d => players.records[d.row].PresentationId) : [];
};
const teams = {}, memberships = {};
for (const t of ctx.teams) {
  const roster = await members(t.Roster), ps = await members(t.PracticeSquad);
  teams[t.TeamIndex] = { active: t.ActiveRosterSize, cap: t.SalCapRosterSize, next: t.SalCapNextYearRosterSize,
    roster, ps };
  for (const g of roster) (memberships[g] ??= {}).roster = t.TeamIndex;
  for (const g of ps) (memberships[g] ??= {}).ps = t.TeamIndex;
}
const fa = await members(league.records[0]?.FreeAgents);
const faSet = new Set(fa);
for (const g of fa) (memberships[g] ??= {}).fa = true;
const holders = {};
for (const p of players.records) {
  if (p.isEmpty || !decodeRef(p.Contract)) continue;
  holders[String(p.Contract)] = (holders[String(p.Contract)] ?? 0) + 1;
}
const out = { teams, players: {}, holders };
for (const p of players.records) {
  if (p.isEmpty || !want.has(p.PresentationId)) continue;
  const c = decodeRef(p.Contract);
  let contractRow = null;
  if (c) {
    const t = await tables.byId(c.table);
    const rec = t.records[c.row];
    contractRow = { table: c.table, row: c.row, Length: rec.Length, CurrentYear: rec.CurrentYear,
      SalaryYear0: rec.SalaryYear0, BonusYear0: rec.BonusYear0 };
  }
  out.players[p.PresentationId] = { status: p.ContractStatus, team: p.TeamIndex, contract: String(p.Contract),
    contractRow, memberships: memberships[p.PresentationId] ?? {}, freeAgent: faSet.has(p.PresentationId) };
}
process.stdout.write(JSON.stringify(out));
'''


def _inspect(save, pgids):
    result = subprocess.run(["node", "--input-type=module", "-e", INSPECT_JS, save, *map(str, pgids)],
                            cwd=READER_DIR, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr[-2000:]
    out = json.loads(result.stdout)
    out["players"] = {int(k): v for k, v in out["players"].items()}
    return out


def _sha256(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def _write_read(base, doc, out):
    edits = str(out) + ".json"
    with open(edits, "w") as fh:
        json.dump(doc, fh)
    result = subprocess.run(["node", WRITER, base, edits, "--out", str(out), "--overwrite-out"],
                            capture_output=True, text=True)
    assert result.returncode == 0, (result.stdout + result.stderr)[-3000:]
    return lo.Deps().read_snapshot(str(out)), result.stdout + result.stderr


def _team_code(codes, index):
    return next(code for code, idx in codes.items() if idx == index)


def _pick(snap, status, preferred):
    # The save's live contract talks (open_negotiation) block a trade/release/retire (M-4932), so this list/trade
    # mechanics test picks a player without one.
    players = {p["pgid"]: p for p in snap["players"]}
    p = players.get(preferred)
    if p and p["status"] == status and p["team_index"] < 32 and not p.get("open_negotiation"):
        return p
    return next(x for x in snap["players"] if x["status"] == status and x["team_index"] < 32
                and not x.get("open_negotiation"))


def _run_mirror_list_week(snap, player, wanted, to_index, trade, leg=None, label="u18"):
    gsis = f"00-U18-{label}"
    codes = lom._team_codes(snap)
    card = real_state.RealPlayer(gsis_id=gsis, name=f"{player['first_name']} {player['last_name']}",
                                 position=player["position"], team=_team_code(codes, to_index), status=wanted,
                                 designation="A01" if wanted == "ACTIVE" else "P01",
                                 entry_year=2026 - player["years_pro"])
    real = real_state.RealWeek(season=2026, week=3, mode="CATCH_UP", rosters={card.team: [card]})
    legs = [TradeLeg("U18", "2026-09-20", 3, _team_code(codes, player["team_index"]), card.team, gsis,
                     card.name, None)] if trade else []
    result = mirror_diff.plan_rosters(snap, real, {gsis: player["pgid"]}, legs, codes,
                                      mirror_contracts.ContractBook({}), CAP)
    p = lo.Plan(snap, lo.PRESEASON, 2026, 3, None, "u18", {}, {})
    mirror = make_mirror(ops=result.ops, real_week=3)
    p.db["mirror"] = mirror.record()
    lo.step_nfl_mirror(p, mirror)
    doc, _ = p.finalize()
    return result, p, doc, real, legs, {gsis: player["pgid"]}


def test_r3_r4_actual_save_lists_and_trades_both_directions(tmp_path, mubase_snapshot):
    """Production diff + Plan + the real save writer on copies of CAREER-MUBASE, both list directions and trades.

    R3: a same-team PS/Roster change stays on the team, moves the list arrays/counts/contracts in one write and
    replans empty (no free-agent detour). R4: a CSV trade that changes the list does the same in its one trade write,
    keeping the TRADED transaction. The source save is only ever read.
    """
    snap = mubase_snapshot
    before_sha = _sha256(MUBASE)
    base = tmp_path / "CAREER-MUBASE"
    shutil.copy2(MUBASE, base)
    promote = _pick(snap, "PracticeSquad", 14668)
    demote = _pick(snap, "Signed", 10823)
    control = _pick(snap, "Signed", None)
    before = _inspect(base, [promote["pgid"], demote["pgid"], control["pgid"]])

    def counts(insp, index):
        t = insp["teams"][str(index)]
        return [t["active"], t["cap"], t["next"]]

    def next_year(contract_row):
        return 1 if contract_row and contract_row["Length"] - contract_row["CurrentYear"] > 1 else 0

    # 1. same-team promotion (audit R3): KC PS WR -> KC active
    result, p, doc, real, legs, links = _run_mirror_list_week(snap, promote, "ACTIVE", promote["team_index"], False,
                                                              label="promote")
    assert [o["kind"] for o in result.ops] == ["list"]
    assert doc["lists"] == [{"pgid": promote["pgid"], "team_index": promote["team_index"], "list": "Roster",
                             "contract": p.list_changes[0]["block"]}]
    assert "release" not in doc and "sign" not in doc
    assert p.roster_status(promote["pgid"]) == ("Signed", promote["team_index"])   # same-team control
    out = tmp_path / "promote.save"
    after_snap, log = _write_read(base, doc, out)
    assert "list changes: 1 (1 promoted, 0 demoted)" in log
    row = next(x for x in after_snap["players"] if x["pgid"] == promote["pgid"])
    assert (row["status"], row["team_index"]) == ("Signed", promote["team_index"])
    after = _inspect(out, [promote["pgid"]])
    me, team = after["players"][promote["pgid"]], promote["team_index"]
    assert me["memberships"].get("roster") == team and "ps" not in me["memberships"] and me["freeAgent"] is False
    assert me["contractRow"] is not None and after["holders"][me["contract"]] == 1
    assert counts(after, team) == [counts(before, team)[0] + 1, counts(before, team)[1] + 1,
                                   counts(before, team)[2] + next_year(me["contractRow"])]
    assert mirror_diff.plan_rosters(after_snap, real, links, legs, lom._team_codes(after_snap),
                                    mirror_contracts.ContractBook({}), CAP).ops == []

    # 2. same-team demotion: CHI active -> CHI practice squad (the old deal left unreferenced)
    result, p, doc, real, legs, links = _run_mirror_list_week(snap, demote, "PS", demote["team_index"], False,
                                                              label="demote")
    assert [o["kind"] for o in result.ops] == ["list"]
    assert doc["lists"] == [{"pgid": demote["pgid"], "team_index": demote["team_index"], "list": "PracticeSquad"}]
    assert "release" not in doc and "sign" not in doc
    out = tmp_path / "demote.save"
    after_snap, log = _write_read(base, doc, out)
    assert "list changes: 1 (0 promoted, 1 demoted)" in log
    row = next(x for x in after_snap["players"] if x["pgid"] == demote["pgid"])
    assert (row["status"], row["team_index"]) == ("PracticeSquad", demote["team_index"])
    after = _inspect(out, [demote["pgid"]])
    me, team = after["players"][demote["pgid"]], demote["team_index"]
    assert me["memberships"].get("ps") == team and "roster" not in me["memberships"] and me["freeAgent"] is True
    old_ref = before["players"][demote["pgid"]]["contract"]
    assert me["contract"] == NO_REF and after["holders"].get(old_ref, 0) == 0   # old deal left unreferenced
    old_row = before["players"][demote["pgid"]]["contractRow"]
    assert counts(after, team) == [counts(before, team)[0] - 1, counts(before, team)[1] - 1,
                                   counts(before, team)[2] - next_year(old_row)]
    assert mirror_diff.plan_rosters(after_snap, real, links, legs, lom._team_codes(after_snap),
                                    mirror_contracts.ContractBook({}), CAP).ops == []

    # 3. CSV trade, PS -> Roster (audit R4): the team AND the list change in the one trade write
    destination = 0 if promote["team_index"] != 0 else 1
    assert before["teams"][str(destination)]["active"] < 100
    result, p, doc, real, legs, links = _run_mirror_list_week(snap, promote, "ACTIVE", destination, True,
                                                              label="trade-promote")
    assert [o["kind"] for o in result.ops] == ["trade"] and result.ops[0]["contract"] is not None
    assert doc["trade"][0]["lists"] == [{"pgid": promote["pgid"], "list": "Roster",
                                         "contract": p.trade_lists[promote["pgid"]]["contract"]}]
    assert [t["kind"] for t in p.db["mirror"]["transactions"]] == ["TRADE"]
    # audit-5 N1: the plan's virtual status is canonical Signed, not the native list name, so the real-chart filter
    # (league_office_mirror.py:199) places the promoted starter in this same write's chart. The card here mirrors the
    # helper's RealWeek card (same gsis) with a first WR slot on the destination team.
    assert p.roster_status(promote["pgid"]) == ("Signed", destination)
    gsis = "00-U18-trade-promote"
    code = _team_code(lom._team_codes(snap), destination)
    chart_mirror = make_mirror(codes={destination: code}, links={gsis: promote["pgid"]},
                               real=types.SimpleNamespace(season=2026, week=3, depth={code: {"WR": [gsis]}}))
    adapter = lom.MirrorAdapter()
    adapter.bind(chart_mirror, p)
    assert adapter.chart_override(destination) == {"WR": [promote["pgid"]]}
    out = tmp_path / "trade-promote.save"
    after_snap, _ = _write_read(base, doc, out)
    row = next(x for x in after_snap["players"] if x["pgid"] == promote["pgid"])
    assert (row["status"], row["team_index"]) == ("Signed", destination)
    after = _inspect(out, [promote["pgid"]])
    me = after["players"][promote["pgid"]]
    assert me["memberships"].get("roster") == destination and "ps" not in me["memberships"]
    assert me["contractRow"] is not None and after["holders"][me["contract"]] == 1
    assert counts(after, destination) == [counts(before, destination)[0] + 1, counts(before, destination)[1] + 1,
                                          counts(before, destination)[2] + next_year(me["contractRow"])]
    assert counts(after, promote["team_index"]) == counts(before, promote["team_index"])   # PS side unchanged
    assert mirror_diff.plan_rosters(after_snap, real, links, legs, lom._team_codes(after_snap),
                                    mirror_contracts.ContractBook({}), CAP).ops == []

    # 4. CSV trade, Roster -> PracticeSquad
    destination = next(i for i in range(32) if i != demote["team_index"]
                       and before["teams"][str(i)]["ps"] and len(before["teams"][str(i)]["ps"]) < 12)
    result, p, doc, real, legs, links = _run_mirror_list_week(snap, demote, "PS", destination, True,
                                                              label="trade-demote")
    assert [o["kind"] for o in result.ops] == ["trade"]
    assert doc["trade"][0]["lists"] == [{"pgid": demote["pgid"], "list": "PracticeSquad", "contract": None}]
    assert p.roster_status(demote["pgid"]) == ("PracticeSquad", destination)   # a demotion is never Signed
    out = tmp_path / "trade-demote.save"
    after_snap, _ = _write_read(base, doc, out)
    row = next(x for x in after_snap["players"] if x["pgid"] == demote["pgid"])
    assert (row["status"], row["team_index"]) == ("PracticeSquad", destination)
    after = _inspect(out, [demote["pgid"]])
    me = after["players"][demote["pgid"]]
    assert me["memberships"].get("ps") == destination and "roster" not in me["memberships"] and me["freeAgent"] is True
    assert me["contract"] == NO_REF
    assert counts(after, demote["team_index"]) == [counts(before, demote["team_index"])[0] - 1,
                                                   counts(before, demote["team_index"])[1] - 1,
                                                   counts(before, demote["team_index"])[2]
                                                   - next_year(before["players"][demote["pgid"]]["contractRow"])]
    assert counts(after, destination) == counts(before, destination)
    assert mirror_diff.plan_rosters(after_snap, real, links, legs, lom._team_codes(after_snap),
                                    mirror_contracts.ContractBook({}), CAP).ops == []

    # 5. a trade that does not change the list (control): status and contract reference travel unchanged
    destination = next(i for i in range(32) if i != control["team_index"] and before["teams"][str(i)]["active"] < 100)
    result, p, doc, real, legs, links = _run_mirror_list_week(snap, control, "ACTIVE", destination, True,
                                                              label="trade-control")
    assert [o["kind"] for o in result.ops] == ["trade"] and "lists" not in doc["trade"][0]
    assert p.trade_lists == {}
    assert p.roster_status(control["pgid"]) == ("Signed", destination)   # unchanged-list trade keeps its status
    out = tmp_path / "trade-control.save"
    after_snap, _ = _write_read(base, doc, out)
    row = next(x for x in after_snap["players"] if x["pgid"] == control["pgid"])
    assert (row["status"], row["team_index"]) == ("Signed", destination)
    after = _inspect(out, [control["pgid"]])
    me = after["players"][control["pgid"]]
    assert me["contract"] == before["players"][control["pgid"]]["contract"]      # reference unchanged
    assert me["memberships"].get("roster") == destination
    assert mirror_diff.plan_rosters(after_snap, real, links, legs, lom._team_codes(after_snap),
                                    mirror_contracts.ContractBook({}), CAP).ops == []

    assert _sha256(MUBASE) == before_sha          # the original was only read


# ----------------------------------------------------------- audit-4 U6: PostgreSQL acceptance ----
def _scratch_conn():
    dsn = os.environ.get("MU_U13_TEST_DSN") or os.environ.get("TEST_DATABASE_URL") \
        or os.environ.get("DATABASE_URL")
    if not dsn:
        pytest.skip("no scratch database DSN")
    import psycopg
    conn = psycopg.connect(dsn)
    with conn.cursor() as cur:
        cur.execute("SELECT to_regclass('public.nfl_mirror_moves') IS NOT NULL")
        if not cur.fetchone()[0]:
            conn.close()
            pytest.skip("the scratch database lacks the nfl_mirror schema")
    return conn


def _run_row(cur, season, week):
    """A `league_office_runs` row for the week (`nfl_mirror_weeks.run_id` is a foreign key)."""
    cur.execute("""INSERT INTO league_office_runs (season, week, stage, save_name, status, edits)
                   VALUES (%s, %s, 'REGULAR_WEEK', 'u13 scratch', 'PLANNED', '{}'::jsonb) RETURNING id""",
                (season, week))
    return cur.fetchone()[0]


@pytest.mark.integration
def test_f3_postgres_mark_written_keeps_refused_moves_refused():
    conn = _scratch_conn()
    season, week, tags = 2099, 3, {"trade": "mirror:trade:u13-f3a", "release": "mirror:release:u13-f3b",
                                   "sign": "mirror:sign:u13-f3c"}
    try:
        with conn.cursor() as cur:
            run_id = _run_row(cur, season, week)
            cur.execute("DELETE FROM nfl_mirror_moves WHERE season = %s AND week = %s", (season, week))
            mirror_store.record_week(cur, season, week, status="PLANNED", real_week=3, mode="CATCH_UP")
            mirror_store.record_moves(cur, season, week, [
                {"kind": "TRADE", "detail": {"tag": tags["trade"]}},
                {"kind": "RELEASE", "detail": {"tag": tags["release"]}},
                {"kind": "SIGN", "detail": {"tag": tags["sign"]}}], replace=True)
            outcomes = {tags["trade"]: ["REFUSED", "P L3 is FreeAgent, not on a roster"],
                        tags["release"]: ["WRITTEN", None]}
            mirror_store.mark_written(cur, season, week, run_id, outcomes=outcomes,
                                      counts={"release": 1}, report="1 roster move written; 1 refused")
            cur.execute("""SELECT detail ->> 'tag', status, reason FROM nfl_mirror_moves
                           WHERE season = %s AND week = %s""", (season, week))
            rows = {tag: (status, reason) for tag, status, reason in cur.fetchall()}
            assert rows[tags["trade"]][0] == "REFUSED"
            assert rows[tags["release"]][0] == "WRITTEN"
            assert rows[tags["sign"]][0] == "SKIPPED" and "no outcome recorded" in rows[tags["sign"]][1]
            cur.execute("SELECT status, counts, report FROM nfl_mirror_weeks WHERE season = %s AND week = %s",
                        (season, week))
            status, counts, report = cur.fetchone()
            assert (status, counts, report) == ("WRITTEN", {"release": 1}, "1 roster move written; 1 refused")
            mirror_store.mark_written(cur, season, week, run_id, outcomes=outcomes,
                                      counts={"release": 1}, report="1 roster move written; 1 refused")
            cur.execute("""SELECT detail ->> 'tag', status FROM nfl_mirror_moves
                           WHERE season = %s AND week = %s""", (season, week))
            assert {tag: status for tag, status in cur.fetchall()} == {
                tags["trade"]: "REFUSED", tags["release"]: "WRITTEN", tags["sign"]: "SKIPPED"}
    finally:
        conn.rollback()
        conn.close()


@pytest.mark.integration
def test_f4_postgres_a_link_persists_once_with_its_method():
    conn = _scratch_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM nfl_player_links WHERE gsis_id LIKE '00-U13-%'")
            cur.execute("DELETE FROM nfl_players WHERE gsis_id LIKE '00-U13-%'")
            cur.execute("DELETE FROM players WHERE player_name = 'U13 Link'")
            cur.execute("""INSERT INTO players (player_name, full_name, origin, madden_pgid)
                           VALUES ('U13 Link', 'U13 Link', 'SAVE', 990013) RETURNING id""")
            player_id = cur.fetchone()[0]
            cur.execute("INSERT INTO nfl_players (gsis_id, display_name) VALUES ('00-U13-OVR', 'Override Man')")
            assert lo._record_link(cur, player_id, "00-U13-OVR", "OVERRIDE", None, {"note": "JR"}) is True
            assert lo._record_link(cur, player_id, "00-U13-OVR", "OVERRIDE", None, {"note": "JR"}) is False
            cur.execute("SELECT method, evidence ->> 'note' FROM nfl_player_links WHERE player_id = %s",
                        (player_id,))
            assert cur.fetchall() == [("OVERRIDE", "JR")]
            cur.execute("""INSERT INTO players (player_name, full_name, origin, madden_pgid)
                           VALUES ('U13 Link', 'U13 Link 2', 'SAVE', 990014) RETURNING id""")
            other = cur.fetchone()[0]
            with pytest.raises(ValueError):
                lo._record_link(cur, other, "00-U13-OVR", "ALIAS", 3, {})
            with pytest.raises(ValueError):
                lo._record_link(cur, other, "00-U13-CRE", "CREATED", None, {})
            assert mirror_store.add_created_link(cur, other, "00-U13-CRE",
                                                 {"name": "Created Man", "position": "WR"}) is True
            assert mirror_store.add_created_link(cur, other, "00-U13-CRE",
                                                 {"name": "Created Man"}) is False
    finally:
        conn.rollback()
        conn.close()


@pytest.mark.integration
def test_f2_postgres_a_refused_creation_persists_no_link_or_transaction():
    conn = _scratch_conn()
    season, week, gsis = 2099, 4, "00-U13-REFUSED"
    snap = snapshot()
    entry = create_entry()
    entry["gsis_id"] = gsis
    mirror = make_mirror(creates=[entry])
    try:
        with conn.cursor() as cur:
            run_id = _run_row(cur, season, week)
            cur.execute("DELETE FROM nfl_player_links WHERE gsis_id = %s", (gsis,))
            p = new_plan(snap)
            assert p.sign_player(5, 1, "Roster", contract(), lo.PRIORITY_JR, "JR signs him first")
            p.db["mirror"] = mirror.record()
            lo.step_nfl_mirror(p, mirror)
            assert p.db["mirror"]["links"] == []
            plan = {"db": p.db, "team_ids": p.teams, "pid_by_pgid": p.pid_by_pgid}
            lo._record_mirror(cur, plan, run_id)
            lo._record_mirror(cur, plan, run_id)                   # recover is idempotent
            cur.execute("SELECT count(*) FROM nfl_player_links WHERE gsis_id = %s", (gsis,))
            assert cur.fetchone()[0] == 0
            cur.execute("""SELECT count(*) FROM transactions
                           WHERE season = %s AND week = %s AND raw_text = 'NFL mirror'""", (season, week))
            assert cur.fetchone()[0] == 0
            assert p.db["mirror"]["outcomes"][f"mirror:create:{gsis}"][0] == "REFUSED"
            assert p.edits.get(5) is None
    finally:
        conn.rollback()
        conn.close()


@pytest.mark.integration
def test_r3_r4_postgres_ledger_and_transactions():
    """The written ledger and transaction rows for the new moves on a real database (audit-5 U18 R3/R4).

    A same-team list change is one PS ledger kind with its from_list/list detail and NO transaction (a RELEASED row
    would feed compensatory picks); a trade that also changes the list is one TRADE ledger kind and exactly one
    TRADED transaction. Both stay WRITTEN and the transaction row is idempotent on a repeated record.
    """
    conn = _scratch_conn()
    season, week = 2099, 5
    list_gsis, trade_gsis = "00-U18-LIST", "00-U18-TRADE"
    try:
        with conn.cursor() as cur:
            run_id = _run_row(cur, season, week)
            cur.execute("DELETE FROM nfl_mirror_moves WHERE season = %s AND week = %s", (season, week))
            cur.execute("""DELETE FROM transactions WHERE season = %s AND week = %s AND raw_text = 'NFL mirror'""",
                        (season, week))
            snap = snapshot()
            p = lo.Plan(snap, "REGULAR_WEEK", season, week, None, "seed", {}, {})
            p.teams, p.pid_by_pgid = {}, {}       # no players/teams rows needed: player_id and team ids stay null
            mirror = make_mirror(season=season, week=week, real_week=week,
                                 real=types.SimpleNamespace(season=season, week=week, mode="CATCH_UP", depth={}),
                                 ops=[list_op(6, list_gsis, 1, "Roster", deal_contract()),
                                      {"kind": "trade", "gsis_id": trade_gsis, "pgid": 2, "to_index": 1,
                                       "list": "PracticeSquad", "contract": None, "why": "trade U18"}])
            p.db["mirror"] = mirror.record()
            lo.step_nfl_mirror(p, mirror)
            assert p.db["mirror"]["outcomes"] == {
                f"mirror:list:{list_gsis}": ["WRITTEN", None],
                f"mirror:trade:{trade_gsis}": ["WRITTEN", None],
            }
            moves = lom._moves(mirror.real, mirror, [], [], [], [], None, {}, {}, {}, snap)
            assert [(m["kind"], m["detail"]["tag"]) for m in moves] == [
                ("PS", f"mirror:list:{list_gsis}"), ("TRADE", f"mirror:trade:{trade_gsis}")]
            assert moves[0]["detail"]["from_list"] == "PracticeSquad" and moves[0]["detail"]["list"] == "Roster"
            assert moves[1]["detail"]["from_list"] == "Roster" and moves[1]["detail"]["list"] == "PracticeSquad"
            assert all(m["player_id"] is None and m["to_team_id"] is None for m in moves)
            mirror_store.record_week(cur, season, week, status="PLANNED", real_week=week, mode="CATCH_UP")
            mirror_store.record_moves(cur, season, week, moves, replace=True)
            plan = {"db": p.db, "team_ids": {}, "pid_by_pgid": {}}
            lo._record_mirror(cur, plan, run_id)
            cur.execute("""SELECT detail ->> 'tag', kind, status, detail ->> 'from_list', detail ->> 'list'
                           FROM nfl_mirror_moves WHERE season = %s AND week = %s
                           ORDER BY kind""", (season, week))
            assert cur.fetchall() == [
                (f"mirror:list:{list_gsis}", "PS", "WRITTEN", "PracticeSquad", "Roster"),
                (f"mirror:trade:{trade_gsis}", "TRADE", "WRITTEN", "Roster", "PracticeSquad"),
            ]
            cur.execute("""SELECT type, player_name, raw_text, row_key FROM transactions
                           WHERE season = %s AND week = %s AND raw_text = 'NFL mirror'""", (season, week))
            rows = cur.fetchall()
            assert [(t, n, r) for t, n, r, _ in rows] == [("TRADED", "P L2", "NFL mirror")]
            assert rows[0][3] == f"mirror:{season}:{week}:{trade_gsis}:TRADE"     # the list change has no row
            lo._record_mirror(cur, plan, run_id)                                  # recover is idempotent
            cur.execute("""SELECT count(*) FROM nfl_mirror_moves WHERE season = %s AND week = %s
                           AND status = 'WRITTEN'""", (season, week))
            assert cur.fetchone()[0] == 2
            cur.execute("""SELECT count(*) FROM transactions WHERE season = %s AND week = %s
                           AND raw_text = 'NFL mirror'""", (season, week))
            assert cur.fetchone()[0] == 1
    finally:
        conn.rollback()
        conn.close()


# ----------------------------------------------------------- audit-5 U18 R1: ledger on a real database ----
@pytest.mark.integration
def test_r1_postgres_the_ledger_counts_each_fill_once_and_records_only_real_refusals():
    conn = _scratch_conn()
    season, week = 2099, 7
    snap = snapshot()
    unfilled = "mirror:ps:unfilled:0:WR:1"
    reason = "no free agent at WR for team 0's practice squad: every candidate is already used by this write"
    ps_signs = [{"pgid": 4, "team_index": 0, "position": "WR", "tag": "mirror:ps:4",
                 "why": "real practice squad has a WR the save lacks"},
                {"pgid": None, "team_index": 0, "position": "WR", "tag": unfilled, "refused": reason}]
    try:
        with conn.cursor() as cur:
            run_id = _run_row(cur, season, week)
            cur.execute("DELETE FROM nfl_mirror_moves WHERE season = %s AND week = %s", (season, week))
            mirror = make_mirror(season=season, week=week, real_week=week,
                                 real=types.SimpleNamespace(season=season, week=week, mode="CATCH_UP", depth={}),
                                 ps_signs=ps_signs)
            p = lo.Plan(snap, "REGULAR_WEEK", season, week, None, "u18r1", {}, {})
            record = mirror.record()
            p.db["mirror"] = record
            lo.step_nfl_mirror(p, mirror)
            assert record["outcomes"]["mirror:ps:4"] == ["WRITTEN", None]
            assert record["outcomes"][unfilled] == ["REFUSED", reason]
            moves = lom._moves(mirror.real, mirror, mirror.ps_signs, [], [], [], None, mirror.team_index,
                               {}, {}, snap)
            record["moves"] = moves
            mirror_store.record_week(cur, season, week, status="PLANNED", real_week=week, mode="CATCH_UP")
            mirror_store.record_moves(cur, season, week, moves, replace=True)
            plan = {"db": p.db, "team_ids": {}, "pid_by_pgid": {}}
            lo._record_mirror(cur, plan, run_id)
            cur.execute("""SELECT detail ->> 'tag', status, reason FROM nfl_mirror_moves
                           WHERE season = %s AND week = %s ORDER BY id""", (season, week))
            rows = {tag: (status, why) for tag, status, why in cur.fetchall()}
            assert rows["mirror:ps:4"][0] == "WRITTEN"
            assert rows[unfilled][0] == "REFUSED" and rows[unfilled][1] == reason
            cur.execute("SELECT counts, report FROM nfl_mirror_weeks WHERE season = %s AND week = %s",
                        (season, week))
            counts, report = cur.fetchone()
            assert counts == {"ps": 1} and "1 refused" in report
            lo._record_mirror(cur, plan, run_id)                            # recover is idempotent
            cur.execute("""SELECT count(*) FROM nfl_mirror_moves WHERE season = %s AND week = %s
                           AND status = 'WRITTEN'""", (season, week))
            assert cur.fetchone()[0] == 1
            cur.execute("""SELECT count(*) FROM nfl_mirror_moves WHERE season = %s AND week = %s
                           AND status = 'REFUSED'""", (season, week))
            assert cur.fetchone()[0] == 1
    finally:
        conn.rollback()
        conn.close()


# ----------------------------------------------------------- audit-5 U18 R1: two donors on the real save ----
def test_r1_the_two_donor_case_reaches_the_save_with_distinct_players(tmp_path, mubase_snapshot):
    """The auditor's exact reproduction on a copy of CAREER-MUBASE (audit-5 U18 R1).

    Production `plan_rosters` asks for one created active WR and one PS WR slot; the adapter chooses the creation
    donor (22087, the lowest-OVR free WR) and must fill the slot with the next ranked free agent (505), never the
    same pgid. The production Plan and save writer apply both, and the readback shows two distinct players.
    """
    snap = mubase_snapshot
    codes = lom._team_codes(snap)
    create_card = real_state.RealPlayer(gsis_id="00-U18R1-ACTIVE", name="Zzr One Create", position="WR",
                                        team="CHI", status="ACTIVE", designation="A01", birth_date="2001-01-01",
                                        entry_year=2023, height_in=72, weight_lbs=200, jersey=12)
    ps_card = real_state.RealPlayer(gsis_id="00-U18R1-PS", name="Zzr One Squad", position="WR", team="CIN",
                                    status="PS", designation="P01", entry_year=2026)
    real = real_state.RealWeek(season=2026, week=3, mode=real_state.CATCH_UP,
                               rosters={"CHI": [create_card], "CIN": [ps_card]})
    result = mirror_diff.plan_rosters(snap, real, {}, [], codes, mirror_contracts.ContractBook({}), CAP)
    assert len(result.creates) == 1 and result.ps_fill == [{"team_index": codes["CIN"], "position": "WR"}]
    before_sha = _sha256(MUBASE)

    adapter, _ = creation_adapter(snap, real_card=create_card, roster_plan=result)
    adapter.free_pool = lambda *a: [{"id": pid(22087), "pos": "WR", "ovr": 99},
                                    {"id": pid(505), "pos": "WR", "ovr": 80}]
    mirror = adapter.plan_week(FakeCursor(), snap, SEASON, "REGULAR_WEEK", 3)

    assert mirror.creates[0]["donor_pgid"] == 22087        # preserved donor identity
    assert [s["pgid"] for s in mirror.ps_signs] == [505]    # the best remaining eligible donor
    mirror.setting = None
    p = lo.Plan(snap, lo.PRESEASON, 2026, 3, None, "u18r1", {}, {})
    p.db["mirror"] = mirror.record()
    lo.step_nfl_mirror(p, mirror)
    assert p.db["mirror"]["outcomes"][f"mirror:create:{create_card.gsis_id}"][0] == "WRITTEN"
    assert p.db["mirror"]["outcomes"]["mirror:ps:505"] == ["WRITTEN", None]

    doc, _ = p.finalize()
    after, _ = _write_read(MUBASE, doc, tmp_path / "u18-r1-two-donor.save")
    created = next(x for x in after["players"] if x["pgid"] == 22087)
    substitute = next(x for x in after["players"] if x["pgid"] == 505)
    assert (created["status"], created["team_index"]) == ("Signed", 0)
    assert (substitute["status"], substitute["team_index"]) == ("PracticeSquad", 1)
    assert _sha256(MUBASE) == before_sha                    # the source save was only read


# ----------------------------------------------------------- audit-5 U18 R2: ordinary link persistence ----
def _u18r2_clean(cur):
    cur.execute("DELETE FROM nfl_player_links WHERE gsis_id LIKE '00-U18R2-%'")
    cur.execute("DELETE FROM nfl_players WHERE gsis_id LIKE '00-U18R2-%'")
    cur.execute("DELETE FROM players WHERE player_name LIKE 'U18R2 %'")


def _u18r2_player(cur, tag, pgid):
    cur.execute("""INSERT INTO players (player_name, full_name, origin, madden_pgid)
                   VALUES (%s, %s, 'SAVE', %s) RETURNING id""", (f"U18R2 {tag}", f"U18R2 {tag}", pgid))
    return cur.fetchone()[0]


@pytest.mark.integration
def test_r2_postgres_a_missing_real_person_is_created_for_exact_and_override_links():
    """An ordinary link to a current newcomer absent from nfl_players persists, with a minimal person row and the
    acknowledgement transaction still usable; repeating it changes nothing (audit-5 U18 R2)."""
    conn = _scratch_conn()
    try:
        with conn.cursor() as cur:
            _u18r2_clean(cur)
            exact_id = _u18r2_player(cur, "Exact", 991201)
            override_id = _u18r2_player(cur, "Override", 991202)
            links = [
                {"player_id": exact_id, "gsis_id": "00-U18R2-EXACT", "method": "EXACT", "score": 4.0,
                 "evidence": {"position": True,
                              "person": {"name": "U18R2 Exact", "position": "WR", "college": "State U",
                                         "birth_date": "2001-01-01"}}},
                {"player_id": override_id, "gsis_id": "00-U18R2-OVR", "method": "OVERRIDE", "score": None,
                 "evidence": {"note": "JR accepted this pair",
                              "person": {"name": "U18R2 Override", "position": "CB", "college": "Tech",
                                         "birth_date": "2002-02-02"}}},
            ]
            lo._record_mirror_links(cur, {"links": links}, mirror_store)
            cur.execute("""SELECT gsis_id, display_name, position, college FROM nfl_players
                           WHERE gsis_id LIKE '00-U18R2-%' ORDER BY gsis_id""")
            assert cur.fetchall() == [("00-U18R2-EXACT", "U18R2 Exact", "WR", "State U"),
                                      ("00-U18R2-OVR", "U18R2 Override", "CB", "Tech")]
            cur.execute("""SELECT gsis_id, method, evidence ->> 'note' FROM nfl_player_links
                           WHERE gsis_id LIKE '00-U18R2-%' ORDER BY gsis_id""")
            assert cur.fetchall() == [("00-U18R2-EXACT", "EXACT", None),
                                      ("00-U18R2-OVR", "OVERRIDE", "JR accepted this pair")]
            cur.execute("SELECT 1")                     # the acknowledgement transaction is still usable
            assert cur.fetchone() == (1,)
            lo._record_mirror_links(cur, {"links": links}, mirror_store)     # recover is idempotent
            cur.execute("SELECT count(*) FROM nfl_players WHERE gsis_id LIKE '00-U18R2-%'")
            assert cur.fetchone()[0] == 2
            cur.execute("SELECT count(*) FROM nfl_player_links WHERE gsis_id LIKE '00-U18R2-%'")
            assert cur.fetchone()[0] == 2
    finally:
        conn.rollback()
        conn.close()


@pytest.mark.integration
def test_r2_postgres_an_existing_dimension_person_is_not_duplicated_or_rewritten():
    conn = _scratch_conn()
    try:
        with conn.cursor() as cur:
            _u18r2_clean(cur)
            cur.execute("""INSERT INTO nfl_players (gsis_id, display_name, position)
                           VALUES ('00-U18R2-EXIST', 'Historical Name', 'WR')""")
            player_id = _u18r2_player(cur, "Existing", 991211)
            record = {"player_id": player_id, "gsis_id": "00-U18R2-EXIST", "method": "OVERRIDE", "score": None,
                      "evidence": {"person": {"name": "Current Name", "position": "CB", "college": "Other",
                                              "birth_date": "1999-09-09"}}}
            lo._record_mirror_links(cur, {"links": [record]}, mirror_store)
            cur.execute("""SELECT display_name, position, college, birth_date FROM nfl_players
                           WHERE gsis_id = '00-U18R2-EXIST'""")
            assert cur.fetchall() == [("Historical Name", "WR", None, None)]   # never rewritten or deleted
            cur.execute("SELECT count(*) FROM nfl_players WHERE gsis_id = '00-U18R2-EXIST'")
            assert cur.fetchone()[0] == 1
            cur.execute("SELECT method FROM nfl_player_links WHERE gsis_id = '00-U18R2-EXIST'")
            assert cur.fetchall() == [("OVERRIDE",)]
            cur.execute("SELECT 1")
            assert cur.fetchone() == (1,)
    finally:
        conn.rollback()
        conn.close()


@pytest.mark.integration
def test_r2_postgres_a_linked_person_or_gsis_collision_is_refused_and_keeps_the_transaction():
    conn = _scratch_conn()
    try:
        with conn.cursor() as cur:
            _u18r2_clean(cur)
            first = _u18r2_player(cur, "First", 991221)
            second = _u18r2_player(cur, "Second", 991222)
            good = {"player_id": first, "gsis_id": "00-U18R2-GOOD", "method": "EXACT", "score": 2.0,
                    "evidence": {"person": {"name": "U18R2 First", "position": "WR"}}}
            lo._record_mirror_links(cur, {"links": [good]}, mirror_store)
            collisions = [
                {"player_id": second, "gsis_id": "00-U18R2-GOOD", "method": "ALIAS", "score": 1.0,
                 "evidence": {"person": {"name": "U18R2 Second", "position": "WR"}}},
                {"player_id": first, "gsis_id": "00-U18R2-OTHER", "method": "ALIAS", "score": 1.0,
                 "evidence": {"person": {"name": "U18R2 Other", "position": "CB"}}},
            ]
            lo._record_mirror_links(cur, {"links": collisions}, mirror_store)   # tolerated, never raised
            cur.execute("SELECT player_id, gsis_id FROM nfl_player_links WHERE gsis_id LIKE '00-U18R2-%'")
            assert cur.fetchall() == [(first, "00-U18R2-GOOD")]
            cur.execute("SELECT count(*) FROM nfl_players WHERE gsis_id LIKE '00-U18R2-%'")
            assert cur.fetchone()[0] == 1               # a refused link adds no person
            cur.execute("SELECT 1")                     # every later statement still works
            assert cur.fetchone() == (1,)
    finally:
        conn.rollback()
        conn.close()


@pytest.mark.integration
def test_r2_postgres_a_rolled_back_acknowledgement_persists_no_link_or_person():
    conn = _scratch_conn()
    try:
        with conn.cursor() as cur:
            _u18r2_clean(cur)
            player_id = _u18r2_player(cur, "Rollback", 991231)
            links = [{"player_id": player_id, "gsis_id": "00-U18R2-ROLLBACK", "method": "ESPN", "score": 1.0,
                      "evidence": {"person": {"name": "U18R2 Rollback", "position": "FS"}}}]
            lo._record_mirror_links(cur, {"links": links}, mirror_store)
            cur.execute("SELECT count(*) FROM nfl_player_links WHERE gsis_id = '00-U18R2-ROLLBACK'")
            assert cur.fetchone()[0] == 1
        conn.rollback()                                 # a dry run / failed acknowledgement persists nothing
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM nfl_player_links WHERE gsis_id = '00-U18R2-ROLLBACK'")
            assert cur.fetchone()[0] == 0
            cur.execute("SELECT count(*) FROM nfl_players WHERE gsis_id = '00-U18R2-ROLLBACK'")
            assert cur.fetchone()[0] == 0
    finally:
        conn.rollback()
        conn.close()
