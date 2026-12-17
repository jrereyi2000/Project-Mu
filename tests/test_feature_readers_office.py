"""Feature readers for the league office's eight personality features (P5_FEATURE_REPORTS_PLAN §2.2, U5).

Offline: a scripted cursor answers the readers' SELECTs from in-memory rows and temporary directories; nothing
connects to a database, opens the PC, or calls a model. Each reader must produce a complete section or an explicit
INCOMPLETE / NOT_MEASURED with its reason, D1/D2 must carry "not scorable in P5", and no reader may write.
"""
import json
import os
import re

import pytest

from engines.tuning import feature_readers_office as R

SEASON = 2030

TABLES = {
    "league_office_runs": True, "progression_events": True, "personality_shadow_summaries": True,
    "player_trade_request_decisions": True, "player_trade_requests": True,
    "player_trade_request_actions": True, "player_retirements": True, "players": True,
    "season_stat_general": True, "depth_charts": True, "agent_loop_decisions": True,
    "contract_policy_decisions": True, "contract_offers": True,
}


# ------------------------------------------------------------------------------------------- fake database ---
class Cursor:
    """Answers each query from Database.answers by its /* q:name */ marker; an unknown query is a failure."""

    def __init__(self, db):
        self.db = db
        self._rows = []

    def execute(self, sql, params=None):
        text = " ".join(str(sql).split())
        self.db.sql.append(text)
        if "to_regclass" in text:
            name = (params or (None,))[0]
            self._rows = [(self.db.tables.get(name, False),)]
            return
        for needle, rows in self.db.answers:
            if needle in text:
                self._rows = list(rows)
                return
        raise AssertionError(f"unexpected SQL: {text}")

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return self._rows


class Database:
    def __init__(self, *, tables=None, lo_runs=(), progression=(), shadow_summary=(), tr_decisions=(),
                 tr_requests=(), tr_actions=(), retirements=(), pgid_age=(), snap_rows=(), starters=(),
                 loop_rows=(), policy_modes=(), offer_statuses=()):
        self.tables = dict(TABLES)
        self.tables.update(tables or {})
        self.answers = [
            ("/* q:lo-runs */", lo_runs),
            ("/* q:contract-policy */", policy_modes),
            ("/* q:contract-offers */", offer_statuses),
            ("/* q:progression */", progression),
            ("/* q:shadow-summary */", shadow_summary),
            ("/* q:tr-decisions */", tr_decisions),
            ("/* q:tr-requests */", tr_requests),
            ("/* q:tr-actions */", tr_actions),
            ("/* q:retirements */", retirements),
            ("/* q:pgid-age */", pgid_age),
            ("/* q:snap-rows */", snap_rows),
            ("/* q:starters */", starters),
            ("/* q:loop-rows */", loop_rows),
        ]
        self.sql = []

    def cursor(self):
        return Cursor(self)


def read(db, feature, **ctx):
    ctx.setdefault("season", SEASON)
    ctx.setdefault("mode", "shadow")
    return R.read(db.cursor(), feature, ctx)


def metric(section, key):
    found = [m for m in section["metrics"] if m["key"] == key]
    assert found, f"no metric {key!r} in {[m['key'] for m in section['metrics']]}"
    return found[0]


def values(section):
    return {m["key"]: m["value"] for m in section["metrics"]}


def lo_run(run_id, stage, week, receipts, modes=None):
    report = {"modes": modes or {}, "counts": {}, "receipts": list(receipts)}
    return (run_id, stage, week, {"stage": stage, "personality": report})


def loop_row(**kw):
    row = dict(season=SEASON, tick=1, kind="CHART", subject_key="team:7:chart", persona_type="coach",
               policy_key="NEUTRAL", chosen_key="NEUTRAL", choice_source="POLICY", visibility="private",
               options=[{"key": "NEUTRAL", "action": "KEEP", "detail": {}, "label": "keep"}], facts={})
    row.update(kw)
    return tuple(row[field] for field in R.LOOP_FIELDS)


# ---------------------------------------------------------------------------------------------- contracts ---
def contract_receipt(**kw):
    receipt = {"feature": "contracts", "mode": "shadow", "status": "recorded", "stage": "FREE_AGENCY",
               "season": SEASON, "what": "free_agency:1",
               "baseline": [{"player_id": 1, "team_id": 7, "status": "ACCEPT", "utility": 10.0},
                            {"player_id": 2, "team_id": 7, "status": "REJECT", "utility": 2.0}],
               "adjusted": [{"player_id": 1, "team_id": 7, "status": "COUNTER", "utility": 11.0},
                            {"player_id": 2, "team_id": 7, "status": "REJECT", "utility": 1.5}]}
    receipt.update(kw)
    return receipt


def test_contracts_ambition_reads_league_office_receipts_and_tags_d1():
    db = Database(lo_runs=[lo_run(1, "FREE_AGENCY", 1, [contract_receipt()],
                                 {"contracts_ambition": "shadow", "contracts_relationships": "shadow"}),
                           lo_run(2, "RESIGN", 0, [contract_receipt(
                               what="resign",
                               baseline=[{"player_id": 3, "team_id": 7, "kind": "LET_GO", "utility": 1.0}],
                               adjusted=[{"player_id": 3, "team_id": 7, "kind": "CONTRACT", "utility": 4.0}])])])
    section = read(db, "contracts_ambition")

    assert section["feature"] == "contracts_ambition"
    assert section["mode"] == "shadow"
    assert section["status"] == R.REPORT_ONLY, section["reasons"]
    assert metric(section, "receipts")["value"] == 2
    assert metric(section, "evaluations")["value"] == 3
    assert metric(section, "flips")["value"] == 2
    assert metric(section, "flip_rate")["value"] == round(2 / 3, 4)
    delta = metric(section, "utility_delta")["value"]
    assert (delta["n"], delta["min"], delta["max"]) == (3, -0.5, 3.0)
    assert "free_agency:1=" in metric(section, "stages")["value"]
    assert "resign=" in metric(section, "stages")["value"]

    band = metric(section, "d1_band")
    assert band["status"] == R.NOT_MEASURED
    assert "not scorable in P5 (D1)" in band["value"]
    assert any("league_office_runs" in source for source in section["sources"])
    assert any("A5" in reason for reason in section["reasons"])


def test_contracts_relationships_shares_the_rollup_and_tags_d1():
    db = Database(lo_runs=[lo_run(1, "FREE_AGENCY", 1, [contract_receipt()],
                                  {"contracts_ambition": "shadow", "contracts_relationships": "shadow"})])
    section = read(db, "contracts_relationships")

    assert metric(section, "flips")["value"] == 1
    assert metric(section, "counter_share")["value"] == 1.0
    assert metric(section, "d1_band")["status"] == R.NOT_MEASURED
    assert "not scorable in P5 (D1)" in metric(section, "d1_band")["value"]


def test_the_two_contract_sections_name_the_shared_receipt_and_their_own_framing():
    db = Database(lo_runs=[lo_run(1, "FREE_AGENCY", 1, [contract_receipt()],
                                  {"contracts_ambition": "shadow", "contracts_relationships": "shadow"})])
    ambition = read(db, "contracts_ambition")
    relationships = read(db, "contracts_relationships")
    assert metric(ambition, "shared_receipt")["value"] == {"receipt": "contracts", "feature": "contracts_ambition",
                                                           "framing": "ambition"}
    assert metric(relationships, "shared_receipt")["value"] == {
        "receipt": "contracts", "feature": "contracts_relationships", "framing": "counter"}
    assert metric(ambition, "shared_receipt")["value"] != metric(relationships, "shared_receipt")["value"]
    assert any("told apart" in reason for reason in ambition["reasons"])


def test_contracts_without_receipts_is_incomplete_not_a_silent_pass():
    db = Database(lo_runs=[(1, "FREE_AGENCY", 1, {"stage": "FREE_AGENCY"})])
    section = read(db, "contracts_ambition")

    assert section["status"] == R.INCOMPLETE
    assert section["reasons"][0].startswith("not measured:")
    assert "no feature='contracts' personality receipts" in section["reasons"][0]


def test_contracts_without_the_lane_office_table_is_incomplete():
    section = read(Database(tables={"league_office_runs": False}), "contracts_ambition")

    assert section["status"] == R.INCOMPLETE
    assert "not migrated" in section["reasons"][0]


def test_contracts_ui_receipts_are_optional_for_a_cpu_season():
    db = Database(lo_runs=[lo_run(1, "FREE_AGENCY", 1, [contract_receipt()])],
                  policy_modes=[("off",), ("off",)], offer_statuses=[("ACCEPTED",)])
    section = read(db, "contracts_ambition")

    assert metric(section, "ui_receipts")["value"] == 2
    assert metric(section, "offers")["value"] == 1
    assert section["status"] == R.REPORT_ONLY


# ----------------------------------------------------------------------------------- development learning ---
def development_event(event_id, player_id, status, mode, effect_key, effect, cap_reasons, mentor="disabled"):
    block = {"mode": mode, effect_key: effect, "cap_reasons": list(cap_reasons),
             "mentor": {"status": mentor, "reason": "MENTOR_COMPONENT_NOT_ISOLATED"},
             "policy_version": "dev-test"}
    return (event_id, player_id, status, {R.DEVELOPMENT_KEY: block})


def test_development_learning_aggregates_shadow_effect_and_shadow_caps():
    db = Database(progression=[
        development_event("e1", 1, "PREPARED", "shadow", "shadow_effect",
                          {"Catching": 0.5, "RouteRunning": -0.25}, [R.SHADOW_CAPS_NOT_CONFIGURED]),
        development_event("e2", 2, "APPLIED", "enabled", "attributed_effect",
                          {"Tackle": 1.0}, ["MAX_ANNUAL_ABS_POINTS"]),
        ("e3", 3, "PREPARED", {"other_key": {"shadow_effect": {"Catching": 9.0}}}),
    ])
    section = read(db, "development_learning")

    assert section["status"] == R.REPORT_ONLY
    assert metric(section, "events")["value"] == 2
    assert metric(section, "applied")["value"] == 1
    assert metric(section, "events_with_effect")["value"] == 2
    shift = metric(section, "shift")["value"]
    assert (shift["n"], shift["min"], shift["max"]) == (3, -0.25, 1.0)
    assert metric(section, "shadow_caps_not_configured")["value"] == 1
    assert metric(section, "cap_hits")["value"] == 1
    assert metric(section, "mentor")["value"] == "disabled=2"
    assert "SHADOW_CAPS_NOT_CONFIGURED" in metric(section, "shadow_caps_not_configured")["note"]
    assert any(R.SHADOW_CAPS_NOT_CONFIGURED in reason for reason in section["reasons"])


def test_development_learning_without_the_exact_key_is_incomplete():
    section = read(Database(progression=[("e1", 1, "PREPARED", {"personality_development_v2": {}})]),
                   "development_learning")

    assert section["status"] == R.INCOMPLETE
    assert "'personality_development_v1'" in section["reasons"][0]


# ---------------------------------------------------------------------------------------- trade requests ---
def shadow_file(root, tick, decisions):
    directory = os.path.join(str(root), "personality_trade_requests")
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, f"shadow_mu_0000_{SEASON}_{tick:02d}.json")
    with open(path, "w") as fh:
        json.dump({"status": "shadow", "counts": {d["outcome"]: 1 for d in decisions},
                   "decisions": decisions}, fh)
    return path


def shadow_decision(persona, outcome, cause=None):
    reasons = [f"qualifies:incident-{persona}:{cause}"] if cause else ["no_qualifying_incident"]
    return {"persona_id": persona, "team_id": 7, "outcome": outcome,
            "decision": {"outcome": outcome, "qualification": {"eligible": bool(cause), "reasons": reasons}}}


def test_trade_requests_reads_the_per_tick_json_when_the_tables_are_empty(tmp_path):
    shadow_file(tmp_path, 4, [shadow_decision("player:a", "REQUEST", "lost_role"),
                              shadow_decision("player:b", "NO_REQUEST")])
    shadow_file(tmp_path, 5, [shadow_decision("player:a", "NO_REQUEST"),
                              shadow_decision("player:c", "REQUEST", "broken_promise"),
                              shadow_decision("player:d", "INELIGIBLE")])
    section = read(Database(), "trade_requests", outputs_root=str(tmp_path))

    assert section["status"] == R.REPORT_ONLY, section["reasons"]
    assert metric(section, "evaluated")["value"] == 4  # latest tick per player: a, b, c, d
    assert "NO_REQUEST=2" in metric(section, "outcome_mix")["value"]
    assert "REQUEST=1" in metric(section, "outcome_mix")["value"]
    assert "INELIGIBLE=1" in metric(section, "outcome_mix")["value"]
    assert metric(section, "causes")["value"] == "BROKEN_PROMISE=1"
    band = metric(section, "d2_band")
    assert band["status"] == R.NOT_MEASURED and "not scorable in P5 (D2)" in band["value"]
    assert any("personality_trade_requests" in source for source in section["sources"])


def test_trade_requests_prefers_the_season_summary_row(tmp_path):
    shadow_file(tmp_path, 5, [shadow_decision("player:a", "REQUEST")])
    db = Database(shadow_summary=[("mu:u1", "shadow",
                                   {"ticks": {"04": {"REQUEST": 1, "NO_REQUEST": 2},
                                              "05": {"REQUEST": 0, "NO_REQUEST": 3}}}, "r.md")])
    section = read(db, "trade_requests", outputs_root=str(tmp_path))

    assert metric(section, "ticks")["value"] == 2
    assert metric(section, "evaluated")["value"] == 3
    assert "NO_REQUEST=5" in metric(section, "outcome_mix")["value"]
    assert any("personality_shadow_summaries" in source for source in section["sources"])


def test_trade_requests_reads_the_active_ledgers():
    db = Database(tr_decisions=[("REQUEST",), ("NO_REQUEST",), ("NO_REQUEST",)],
                  tr_requests=[("ACTIVE", {"visibility": "PUBLIC"}),
                               ("WITHDRAWN", {"visibility": "PRIVATE"})],
                  tr_actions=[("REVIEW",), ("REVIEW",), ("ACKNOWLEDGE",)])
    section = read(db, "trade_requests", mode="active", outputs_root="/nonexistent")

    assert metric(section, "evaluated")["value"] == 3
    assert metric(section, "request_share")["value"] == round(1 / 3, 4)
    assert metric(section, "episodes")["value"] == 2
    assert metric(section, "public_share")["value"] == 0.5
    assert metric(section, "actions")["value"] == 3
    assert section["status"] == R.REPORT_ONLY


def test_trade_requests_without_any_evidence_is_incomplete(tmp_path):
    section = read(Database(), "trade_requests", outputs_root=str(tmp_path))

    assert section["status"] == R.INCOMPLETE
    assert section["reasons"][0].startswith("not measured:")
    assert "no trade-request evidence" in section["reasons"][0]
    assert metric(section, "d2_band")["status"] == R.NOT_MEASURED


# --------------------------------------------------------------------------------------------- retirement ---
def retirement_receipt(pgid, baseline, keep, blocked=False):
    return {"feature": "retirement", "mode": "shadow", "status": "recorded", "stage": "OFFSEASON_START",
            "season": SEASON, "what": f"player:{pgid}", "baseline": baseline,
            "adjusted": {"keep": keep, "reason": "the policy's reason", "blocked": blocked}}


def test_retirement_diffs_baseline_without_a2():
    db = Database(
        lo_runs=[lo_run(1, "OFFSEASON_START", 0, [
            retirement_receipt(101, [True, "kept by the rule"], False),      # keep -> retire
            retirement_receipt(102, [False, "retired by the rule"], False),  # no flip
            retirement_receipt(103, [True, "kept by the rule"], True, blocked=True),
        ])],
        retirements=[(101, "Player One"), (102, "Player Two")],
        pgid_age=[(101, 23), (102, 31), (103, 28)],
    )
    section = read(db, "retirement")

    assert section["status"] == R.REPORT_ONLY
    assert metric(section, "evaluated")["value"] == 3
    assert metric(section, "observed")["value"] == 2
    assert metric(section, "counterfactual")["value"] == 3
    assert metric(section, "flips")["value"] == 1
    assert metric(section, "flip_directions")["value"] == "keep->retire=1"
    assert metric(section, "flip_ages")["value"] == "youth=1"
    assert metric(section, "blocked")["value"] == 1
    a2 = metric(section, "a2_retirement_age")
    assert "league-health gate" in a2["note"]
    assert any("A2" in reason for reason in section["reasons"])
    # A2 is never computed: no query reads a retirement age
    assert not any("retirement_age" in sql for sql in db.sql)


def test_retirement_active_receipts_without_a_baseline_are_not_measured():
    db = Database(lo_runs=[lo_run(1, "OFFSEASON_START", 0, [
        {"feature": "retirement", "mode": "active", "status": "applied", "stage": "OFFSEASON_START",
         "season": SEASON, "what": "player:101", "adjusted": {"keep": False, "reason": "retired"}}])],
        retirements=[(101, "Player One")], pgid_age=[(101, 30)])
    section = read(db, "retirement", mode="active")

    assert metric(section, "counterfactual")["value"] == 0
    assert metric(section, "flips")["status"] == R.NOT_MEASURED
    assert metric(section, "flips")["value"] is None
    assert any("no baseline" in reason for reason in section["reasons"])


def test_retirement_without_evidence_is_incomplete():
    section = read(Database(lo_runs=[]), "retirement")

    assert section["status"] == R.INCOMPLETE
    assert "no retirement evidence" in section["reasons"][0]


# ------------------------------------------------------------------------------- development opportunity ---
def test_development_opportunity_computes_youth_and_veteran_snap_share():
    db = Database(
        lo_runs=[lo_run(1, "FREE_AGENCY", 1, [
            {"feature": "development_opportunity", "mode": "shadow", "status": "recorded",
             "stage": "FREE_AGENCY", "season": SEASON, "what": "chart:7", "baseline": None,
             "adjusted": {"QB": {101: 0.013}, "HB": {102: 0.013, 103: -0.013}}}])],
        snap_rows=[(101, "QB", 7, 600, 23), (102, "HB", 7, 900, 26),
                   (103, "HB", 7, 300, 31), (104, "WR", 7, 0, 22)],
        starters=[(101,), (102,)],
    )
    section = read(db, "development_opportunity")

    assert section["status"] == R.REPORT_ONLY
    assert metric(section, "charts")["value"] == 1
    assert metric(section, "swap_flips")["value"] == 3
    assert metric(section, "swap_pairs")["value"] == 1
    assert metric(section, "snap:youth:starter")["value"] == 0.667     # 600 / 900
    assert metric(section, "snap:youth:backup")["value"] == 0.0
    assert metric(section, "snap:mid:starter")["value"] == 1.0
    assert metric(section, "snap:veteran:backup")["value"] == 0.333
    assert metric(section, "snap:mid:backup")["status"] == R.NOT_MEASURED
    assert "compensatory_picks_run" in metric(section, "snap:mid:starter")["note"]
    assert not any("without a chart row the role split is not measured" in reason for reason in section["reasons"])


def test_development_opportunity_without_depth_charts_leaves_the_roles_unmeasured():
    db = Database(tables={"depth_charts": False}, snap_rows=[(101, "QB", 7, 600, 23)],
                  lo_runs=[lo_run(1, "FREE_AGENCY", 1, [
                      {"feature": "development_opportunity", "mode": "shadow", "status": "recorded",
                       "stage": "FREE_AGENCY", "season": SEASON, "what": "chart:7", "baseline": None,
                       "adjusted": {"QB": {101: 0.01}}}])])
    section = read(db, "development_opportunity")

    assert metric(section, "snap_all")["value"] == 1.0
    assert metric(section, "snap:youth:starter")["status"] == R.NOT_MEASURED
    assert "depth-1 chart row" in metric(section, "snap:youth:backup")["note"]
    assert any("without a chart row the role split is not measured" in reason for reason in section["reasons"])
    assert section["status"] == R.REPORT_ONLY


def test_development_opportunity_without_the_stat_table_still_reports_flips():
    db = Database(tables={"season_stat_general": False}, lo_runs=[lo_run(1, "FREE_AGENCY", 1, [
        {"feature": "development_opportunity", "mode": "shadow", "status": "recorded",
         "stage": "FREE_AGENCY", "season": SEASON, "what": "chart:7", "baseline": None,
         "adjusted": {"QB": {101: 0.01}}}])])
    section = read(db, "development_opportunity")

    assert section["status"] == R.REPORT_ONLY
    assert metric(section, "swap_flips")["value"] == 1
    assert metric(section, "snap_all")["status"] == R.NOT_MEASURED
    assert any("snap share could not be read" in reason for reason in section["reasons"])
    assert not any("without a chart row the role split is not measured" in reason for reason in section["reasons"])


# ---------------------------------------------------------------------------------------------- coach loop ---
def chart_row(tick, chosen="NEUTRAL", source="POLICY", policy="NEUTRAL"):
    return loop_row(tick=tick, kind="CHART", chosen_key=chosen, policy_key=policy, choice_source=source,
                    options=[{"key": "NEUTRAL", "action": "KEEP", "detail": {}, "label": "keep"},
                             {"key": "SWAP:QB:101:102", "action": "SWAP", "detail": {}, "label": "swap"}])


def test_coach_loop_marquee_cap_passes_at_four():
    rows = [chart_row(1, source="MODEL", chosen="SWAP:QB:101:102", policy="NEUTRAL") for _ in range(3)]
    rows.append(loop_row(tick=1, kind="PROMISE", choice_source="MODEL", chosen_key="ACCEPT",
                         policy_key="ACCEPT"))
    rows.append(loop_row(tick=2, kind="PROMISE_REVIEW", choice_source="POLICY", chosen_key="KEEP",
                         policy_key="KEEP"))
    rows.append(loop_row(tick=2, kind="INBOX_REPLY", choice_source="MODEL_REJECTED", chosen_key="BUY_IN",
                         policy_key="BUY_IN"))
    section = read(Database(loop_rows=rows), "coach_loop")

    assert section["status"] == R.PASS
    assert metric(section, "decisions")["value"] == 6
    assert metric(section, "kind:CHART")["value"] == 3
    assert metric(section, "kind:PROMISE")["value"] == 1
    assert metric(section, "kind:PROMISE_REVIEW")["value"] == 1
    assert metric(section, "kind:INBOX_REPLY")["value"] == 1
    assert metric(section, "override_rate")["value"] == 0.5
    assert metric(section, "swap_rate")["value"] == 1.0
    marquee = metric(section, "marquee_per_week")
    assert (marquee["value"], marquee["target"], marquee["status"]) == (4, "<= 4", R.PASS)


def test_coach_loop_marquee_cap_passes_with_four_and_fails_with_five():
    four = [chart_row(1, source="MODEL", chosen="NEUTRAL") for _ in range(4)]
    pass_section = read(Database(loop_rows=four), "coach_loop")
    assert metric(pass_section, "marquee_per_week")["value"] == 4
    assert metric(pass_section, "marquee_per_week")["status"] == R.PASS

    five = four + [chart_row(1, source="MODEL", chosen="NEUTRAL")]
    fail_section = read(Database(loop_rows=five), "coach_loop")
    assert metric(fail_section, "marquee_per_week")["status"] == R.FAIL
    assert fail_section["status"] == R.FAIL


def test_coach_loop_marquee_is_not_measured_on_a_season_without_model_cases():
    rows = [loop_row(tick=1, kind="INBOX_REPLY", choice_source="POLICY", chosen_key="KEEP",
                     policy_key="KEEP")]
    section = read(Database(loop_rows=rows), "coach_loop")

    assert metric(section, "marquee_per_week")["status"] == R.NOT_MEASURED
    assert metric(section, "marquee_per_week")["value"] is None
    assert section["status"] == R.REPORT_ONLY


def test_coach_loop_without_decisions_is_incomplete():
    section = read(Database(loop_rows=[]), "coach_loop")

    assert section["status"] == R.INCOMPLETE
    assert "no coach-loop decisions" in section["reasons"][0]


# --------------------------------------------------------------------------------------------- player loop ---
def contract_row(options, chosen, tick=1, policy="COUNTER_MIN"):
    return loop_row(tick=tick, kind="CONTRACT", persona_type="player", subject_key="player:9:offer:1",
                    chosen_key=chosen, policy_key=policy, choice_source="POLICY",
                    options=[{"key": key, "action": "ACCEPT" if key == "ACCEPT" else "COUNTER", "detail": {},
                              "label": key} for key in options])


def leak_row(player, tick):
    return loop_row(tick=tick, kind="LEAK", persona_type="player", subject_key=f"player:{player}:leak",
                    chosen_key="STATEMENT", policy_key="STATEMENT", visibility="private",
                    facts={"player_id": player}, options=[{"key": "STATEMENT", "action": "STATEMENT",
                                                           "detail": {}, "label": "say it"}])


def test_player_loop_flags_the_leak_cap_per_player():
    rows = [contract_row(["ACCEPT", "COUNTER_MIN"], "ACCEPT"),
            contract_row(["REJECT"], "REJECT", tick=2),
            loop_row(tick=3, kind="INBOX_REPLY", persona_type="player", chosen_key="BUY_IN")]
    rows += [leak_row(9, tick) for tick in (1, 2, 3, 4)]
    section = read(Database(loop_rows=rows), "player_loop")

    assert section["status"] == R.FAIL
    assert metric(section, "decisions")["value"] == 7
    assert metric(section, "kind:CONTRACT")["value"] == 2
    assert metric(section, "kind:LEAK")["value"] == 4
    assert metric(section, "kind:INBOX_REPLY")["value"] == 1
    assert metric(section, "leak_per_player_season")["value"] == 4
    assert metric(section, "leak_per_player_season")["status"] == R.FAIL
    assert metric(section, "leak_per_week")["value"] == 1
    assert metric(section, "leak_per_week")["status"] == R.PASS
    assert metric(section, "accept_bar_moved")["value"] == 0
    assert metric(section, "accept_bar_moved")["status"] == R.PASS
    assert metric(section, "accepts_offered")["value"] == 1
    assert metric(section, "accepts_chosen")["value"] == 1
    assert "ACCEPT=1" in metric(section, "action_mix")["value"]
    assert metric(section, "d2_band")["status"] == R.NOT_MEASURED


def test_player_loop_flags_the_weekly_leak_cap():
    rows = [leak_row(player, 5) for player in (1, 2, 3, 4)]
    section = read(Database(loop_rows=rows), "player_loop")

    assert metric(section, "leak_per_player_season")["status"] == R.PASS
    assert metric(section, "leak_per_week")["value"] == 4
    assert metric(section, "leak_per_week")["status"] == R.FAIL
    assert section["status"] == R.FAIL


def test_player_loop_flags_an_acceptance_outside_the_engine_bar():
    rows = [contract_row(["COUNTER_MIN"], "ACCEPT")]
    section = read(Database(loop_rows=rows), "player_loop")

    assert metric(section, "accept_bar_moved")["value"] == 1
    assert metric(section, "accept_bar_moved")["status"] == R.FAIL
    assert section["status"] == R.FAIL


def test_player_loop_caps_are_not_measured_when_never_exercised():
    rows = [loop_row(tick=2, kind="INBOX_REPLY", persona_type="player", chosen_key="BUY_IN",
                     policy_key="BUY_IN")]
    section = read(Database(loop_rows=rows), "player_loop")

    assert metric(section, "leak_per_player_season")["status"] == R.NOT_MEASURED
    assert metric(section, "leak_per_week")["status"] == R.NOT_MEASURED
    assert metric(section, "accept_bar_moved")["status"] == R.NOT_MEASURED
    assert section["status"] == R.REPORT_ONLY  # a cap nobody exercised is reported, never passed


def test_player_loop_reads_the_lane_office_counter_chooser_receipts():
    db = Database(loop_rows=[contract_row(["ACCEPT"], "ACCEPT")],
                  lo_runs=[lo_run(1, "FREE_AGENCY", 1, [
                      {"feature": "player_loop", "mode": "shadow", "status": "recorded", "stage": "FREE_AGENCY",
                       "season": SEASON, "what": "contract:9", "outcome": "COUNTER",
                       "counter": {"years": 3, "total_value": 30}}])])
    section = read(db, "player_loop")

    assert metric(section, "lo_contract_responses")["value"] == 1
    assert "COUNTER=1" in metric(section, "lo_contract_responses")["note"]
    assert any("player_loop" in source for source in section["sources"])


# -------------------------------------------------------------------------------------------------- spine ---
def test_read_dispatches_every_feature_and_rejects_an_unknown_one():
    assert set(R.READERS) == set(R.FEATURES)
    assert len(R.FEATURES) == 8
    section = read(Database(), "development_learning")
    assert section["feature"] == "development_learning"
    with pytest.raises(KeyError):
        R.read(Database().cursor(), "not_a_feature", {"season": SEASON})


def test_every_reader_returns_the_plain_section_shape():
    db = Database(lo_runs=[lo_run(1, "FREE_AGENCY", 1, [contract_receipt()])],
                  loop_rows=[chart_row(1)])
    for feature in R.FEATURES:
        section = read(db, feature, outputs_root="/nonexistent-shape")
        assert set(section) == {"feature", "mode", "version", "shadow_since", "status", "metrics", "reasons",
                                "sources"}, section
        assert section["feature"] == feature
        assert section["status"] in (R.PASS, R.FAIL, R.REPORT_ONLY, R.NOT_MEASURED, R.INCOMPLETE)
        for entry in section["metrics"]:
            assert set(entry) == {"key", "label", "value", "target", "status", "note"}
            assert entry["status"] in R.METRIC_STATUSES
        assert isinstance(section["reasons"], list) and isinstance(section["sources"], list)


def test_read_is_fail_soft_on_a_broken_cursor():
    class Broken(Cursor):
        def execute(self, sql, params=None):
            raise RuntimeError("connection lost")

    section = R.read(Broken(Database()), "retirement", {"season": SEASON, "mode": "shadow"})

    assert section["status"] == R.INCOMPLETE
    assert section["reasons"][0].startswith("not measured: could not read the retirement evidence")
    assert "connection lost" in section["reasons"][0]


def test_missing_season_is_incomplete_not_a_pass():
    section = R.read(Database().cursor(), "coach_loop", {"mode": "shadow"})

    assert section["status"] == R.INCOMPLETE
    assert "ctx has no season" in section["reasons"][0]


def test_readers_never_write():
    db = Database(lo_runs=[lo_run(1, "FREE_AGENCY", 1, [contract_receipt()])],
                  progression=[development_event("e1", 1, "PREPARED", "shadow", "shadow_effect",
                                                 {"Catching": 0.5}, [R.SHADOW_CAPS_NOT_CONFIGURED])],
                  shadow_summary=[("mu:u1", "shadow", {"ticks": {"04": {"REQUEST": 1}}}, None)],
                  tr_decisions=[("NO_REQUEST",)], tr_requests=[("ACTIVE", {"visibility": "PRIVATE"})],
                  tr_actions=[("REVIEW",)], retirements=[(101, "One")], pgid_age=[(101, 30)],
                  snap_rows=[(101, "QB", 7, 600, 23)], starters=[(101,)], loop_rows=[chart_row(1)])
    for feature in R.FEATURES:
        read(db, feature, outputs_root="/nonexistent-writes")

    forbidden = re.compile(r"\b(INSERT|UPDATE|DELETE|COMMIT|ROLLBACK|SAVEPOINT|CREATE|DROP|ALTER)\b",
                           re.IGNORECASE)
    for sql in db.sql:
        assert "SELECT" in sql.upper(), sql
        assert not forbidden.search(sql), sql


def test_targets_do_not_invent_a_band_for_d1_and_d2():
    db = Database(lo_runs=[lo_run(1, "FREE_AGENCY", 1, [contract_receipt()])], loop_rows=[chart_row(1)])
    targets = {"D1": "not_scorable_p5", "D2": "not_scorable_p5",
               "contracts_ambition": {"fa_band": 0.20}, "player_loop": {"leaks": {"max": 2}}}
    for feature, decision in (("contracts_ambition", "D1"), ("contracts_relationships", "D1"),
                              ("trade_requests", "D2"), ("player_loop", "D2")):
        section = read(db, feature, targets=targets, outputs_root="/nonexistent-targets")
        band = metric(section, f"{decision.lower()}_band")
        assert band["status"] == R.NOT_MEASURED, (feature, band)
        assert band["value"] is not None and "not" in band["value"].lower()


# ------------------------------------------------------------------------------- MU_NO_LLM model half ---
def test_coach_loop_reports_the_llm_half_not_measured_under_mu_no_llm(monkeypatch):
    monkeypatch.setenv("MU_NO_LLM", "1")
    rows = [chart_row(1, source="POLICY", chosen="NEUTRAL")]
    section = read(Database(loop_rows=rows), "coach_loop")
    llm_half = metric(section, "llm_half")
    assert llm_half["status"] == R.NOT_MEASURED
    assert llm_half["value"]["mu_no_llm"] is True and llm_half["value"]["model_backed"] == 0
    assert "MU_NO_LLM" in (llm_half["note"] or "")
    assert metric(section, "model_share")["value"] == 0.0
    assert metric(section, "model_share")["status"] == R.NOT_MEASURED
    assert "not measured" in metric(section, "model_share")["note"]
    assert metric(section, "model_decisions")["value"] == 0
    assert metric(section, "model_decisions")["status"] == R.NOT_MEASURED
    assert section["status"] == R.REPORT_ONLY          # zero model calls is reported, never a silent pass


def test_coach_loop_reports_model_share_when_model_decisions_are_recorded(monkeypatch):
    monkeypatch.delenv("MU_NO_LLM", raising=False)
    rows = [chart_row(1, source="MODEL", chosen="SWAP:QB:101:102", policy="NEUTRAL"), chart_row(2)]
    section = read(Database(loop_rows=rows), "coach_loop")
    assert metric(section, "llm_half")["status"] == R.REPORT_ONLY
    assert metric(section, "llm_half")["value"] == {"model_backed": 1, "model": 1, "rejected": 0,
                                                    "mu_no_llm": False}
    assert metric(section, "model_decisions")["status"] == R.REPORT_ONLY
    assert metric(section, "model_decisions")["value"] == 1
    assert metric(section, "model_share")["status"] == R.REPORT_ONLY
    assert metric(section, "model_share")["value"] == 0.5
    assert section["status"] == R.PASS


def test_player_loop_reports_its_llm_half_and_model_sources(monkeypatch):
    monkeypatch.setenv("MU_NO_LLM", "1")
    rows = [contract_row(["ACCEPT", "COUNTER_MIN"], "ACCEPT"),
            loop_row(tick=2, kind="LEAK", persona_type="player", chosen_key="STATEMENT", policy_key="STATEMENT",
                     facts={"player_id": 9}, visibility="private")]
    section = read(Database(loop_rows=rows), "player_loop")
    assert metric(section, "llm_half")["status"] == R.NOT_MEASURED
    assert metric(section, "llm_half")["value"]["mu_no_llm"] is True
    assert metric(section, "model_decisions")["value"] == 0
    assert metric(section, "model_decisions")["status"] == R.NOT_MEASURED
    assert metric(section, "model_share")["status"] == R.NOT_MEASURED
    assert "not measured" in metric(section, "model_share")["note"]

    model_row = loop_row(tick=3, kind="CONTRACT", persona_type="player", chosen_key="ACCEPT",
                         policy_key="COUNTER_MIN", choice_source="MODEL",
                         options=[{"key": "ACCEPT", "action": "ACCEPT", "detail": {}, "label": "accept"},
                                  {"key": "COUNTER_MIN", "action": "COUNTER", "detail": {}, "label": "counter"}])
    monkeypatch.delenv("MU_NO_LLM", raising=False)
    model = read(Database(loop_rows=[model_row]), "player_loop")
    assert metric(model, "llm_half")["status"] == R.REPORT_ONLY
    assert metric(model, "model_decisions")["status"] == R.REPORT_ONLY
    assert metric(model, "model_decisions")["value"] == 1
    assert metric(model, "model_share")["status"] == R.REPORT_ONLY
    assert metric(model, "model_share")["value"] == 1.0
