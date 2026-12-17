"""P5 owner/tree shadow persistence (docs/done/P5_FEATURE_REPORTS_PLAN.md §2.3 item 3, §4 U2).

Offline only: fake cursors, a fake coaching-tree graph and monkeypatched engine reads. The features' evidence lands in
the existing JSONB columns — `staff_moves.inputs` (`tree_provenance`, `tree_shadow`, `owner_shadow`),
`coach_hot_seat.inputs` and `gm_team_seasons.hot_seat_inputs` (`owner_shadow`) — plus the cycle sidecar
`verify_output/personality_owners/tree_<season>.json`. Every pick, firing, hire and `owner_decisions` write stays
exactly as the base commit made it: these keys are report evidence only.
"""
import json
from pathlib import Path

import pytest

from engines import coach_hot_seat as chs
from engines import coaching_carousel as cc
from engines import gm_rollover as gr
from engines import owner_context as octx
from engines import owner_policy as op
from personality import owner_profiles as opf

SEASON = 2030
# The real read, kept before `run_cycle` replaces it: the F1 test drives the cycle's own owner read.
real_team_owner_views = octx.team_owner_views
PATIENT = {"traits": ["PATIENT_BUILDER", "HANDS_OFF"], "sliders": {"temperament": 5, "drive": 5, "openness": 5}}
OPEN = {"traits": [], "sliders": {"openness": 10}}          # +0.05 on a first-timer, 0 on a retread
HUNTER = {"traits": ["HEADLINE_HUNTER"], "sliders": {"temperament": 9, "drive": 9, "openness": 5}}

# The fake coaching tree: Ann Head -> Bo Coord (a protégé with a winning record) and Ann Head -> Cy Coord.
RECORDS = {"p:ann head": {"wins": 90, "losses": 60, "super_bowl_wins": 1}}
GRAPH = {"edges": [
    {"key": "sim:p:ann head>p:bo coord", "mentor_pk": "p:ann head", "mentor_name": "Ann Head",
     "protege_pk": "p:bo coord", "protege_name": "Bo Coord", "seasons": 3, "span": [2026, 2028],
     "outcome": "positive", "basis": "simulated"},
    {"key": "sim:p:ann head>p:cy coord", "mentor_pk": "p:ann head", "mentor_name": "Ann Head",
     "protege_pk": "p:cy coord", "protege_name": "Cy Coord", "seasons": 3, "span": [2026, 2028],
     "outcome": "positive", "basis": "simulated"},
]}


# ------------------------------------------------------------------------------------------------ the fake cursor ---
class CarouselCur:
    """hiring_cycle's own reads (fired hot-seat rows, the retread query, coach rows, out-of-work coordinators) and
    every write, recorded. SQL reached through a helper the tests monkeypatch never gets here."""

    def __init__(self, *, fired_hc, fired_coord=(), retreads=(), follow_rows=(), out_of_work=()):
        self.fired_hc, self.fired_coord = list(fired_hc), list(fired_coord)
        self.retreads, self.follow_rows = list(retreads), list(follow_rows)
        self.out_of_work = list(out_of_work)
        self.moves, self.writes, self._last, self._next_id = [], [], [], 500

    def execute(self, sql, params=()):
        self.writes.append((sql, params))
        if sql.startswith(("SAVEPOINT", "RELEASE", "ROLLBACK")):
            self._last = []
        elif "FROM coach_hot_seat h JOIN coaches" in sql:
            self._last = self.fired_hc
        elif "FROM coordinator_hot_seat" in sql:
            self._last = self.fired_coord
        elif "FROM coaches c LEFT JOIN coach_records" in sql:
            self._last = self.retreads
        elif "SELECT id FROM coaches WHERE lower" in sql:
            self._last = []
        elif sql.startswith("INSERT INTO coaches"):
            self._next_id += 1
            self._last = [(self._next_id,)]
        elif "SELECT id, coordinator_name, scheme FROM coordinators" in sql:
            self._last = self.follow_rows
        elif "FROM coordinators c WHERE c.id = ANY" in sql:
            self._last = self.out_of_work
        elif sql.startswith("INSERT INTO staff_moves"):
            cols = sql[sql.index("(") + 1:sql.index(")")].split(", ")
            self.moves.append(dict(zip(cols, params)))
            self._last = []
        elif "FROM information_schema.columns" in sql:
            self._last = [(c,) for c in cc.STAFF_TREE_COLUMNS]
        else:
            self._last = []

    def fetchone(self):
        return self._last[0] if self._last else None

    def fetchall(self):
        return list(self._last)


def moves(cur, *, action="HIRED", role=None, team_id=None):
    out = [m for m in cur.moves if m["action"] == action]
    if role is not None:
        out = [m for m in out if m["role"] == role]
    if team_id is not None:
        out = [m for m in out if m["team_id"] == team_id]
    return out


def one_move(cur, **kw):
    found = moves(cur, **kw)
    assert len(found) == 1, found
    return found[0]


def inputs_of(move):
    return json.loads(move["inputs"]) if move.get("inputs") is not None else None


def choices(cur):
    """Every staff_moves row's engine-decided columns, `inputs` left out: what must never change."""
    keys = ("season", "team_id", "role", "action", "person", "source", "score", "coach_id", "coordinator_id", "notes")
    return [tuple(m.get(k) for k in keys) for m in cur.moves]


# ------------------------------------------------------------------------------------------------------ the cycle ---
def _score_to_win(*, own_key, seed, rivals, margin):
    """A score for `own_key` that beats every rival in `rivals` ({key: score}) by `margin` under the same seeded
    Gumbel noise `cc.pick` uses (a negative margin loses by that much)."""
    best = max(v + cc.gumbel(f"{seed}:{k}") for k, v in rivals.items())
    return round(best - cc.gumbel(f"{seed}:{own_key}") + margin, 3)


def run_cycle(monkeypatch, tmp_path, *, tree="off", owner_hiring="off", owner_meddling="off", view=None,
              hc_mode="poach", dc="win", meddle=None, broken_owner_profiles=False, log=None):
    """Run coaching_carousel.hiring_cycle for SEASON against the fakes.

    Two teams: AAA fires its head coach, and BBB's OC Bo Coord is poached as AAA's head coach while BBB also fires its
    DC Cy Coord. `hc_mode` 'poach' makes Bo Coord AAA's base pick, 'retread' makes the retread (a CEO, so no
    coordinator comes with him) the base pick; `dc` 'win' makes the rehired Cy Coord win the DC opening outright,
    'flip' puts him 0.05 behind the promotion and the tree term's +0.20 ahead. `broken_owner_profiles` puts the cycle
    back on the real owner read with a profile that raises, which is the F1 (31a087b0) repro; `log` collects the
    cycle's log lines.
    """

    teams = {1: {"abbr": "AAA", "city": "Alpha", "name": "Alphas"},
             2: {"abbr": "BBB", "city": "Beta", "name": "Betas"},
             3: {"abbr": "CCC", "city": "Gamma", "name": "Gammas"}}
    bo = {"coordinator_id": 21, "name": "Bo Coord", "start_season": 2028, "scheme": "Spread", "playbook": "Spread",
          "pass_lean": "High", "blitz_rate": "Low", "man_coverage": "Zone"}
    staff = {(2, "OC"): dict(bo)}
    # Next season's staff: everything is filled except BBB's DC, the one opening this cycle decides.
    next_staff = {(1, "OC"): dict(bo, coordinator_id=41, name="Retained One"),
                  (1, "DC"): dict(bo, coordinator_id=42, name="Retained Two"),
                  (2, "OC"): dict(bo, coordinator_id=43, name="Retained Three"),
                  (3, "OC"): dict(bo, coordinator_id=44, name="Retained Four"),
                  (3, "DC"): dict(bo, coordinator_id=45, name="Retained Five")}

    hc_seed = f"{SEASON}:AAA:HC"
    dc_seed = f"{SEASON}:BBB:DC"
    retread = (51, "Old Vet", "CEO", "West Coast", "4-3", "Medium", "Medium", "Man", 95, 5, 0, 1)
    retread_score = round((95 / 100 - 0.5) * 4 - cc.RETREAD_PENALTY, 3)         # 1.5
    assert retread_score == 1.5
    if hc_mode == "poach":
        hc_rivals = {"outside:AAA": cc.OUTSIDE_SCORE["HC"], "coach:51": retread_score}
        bo_score = _score_to_win(own_key="coord:21", seed=hc_seed, rivals=hc_rivals, margin=0.30)
    else:      # the retread wins the base pick by 0.03; the owner's +0.05 on a first-timer flips it
        bo_score = round(retread_score + cc.gumbel(f"{hc_seed}:coach:51")
                         - cc.gumbel(f"{hc_seed}:coord:21") - 0.03, 3)
    dc_rivals = {"promote": cc.PROMOTION_SCORE, "outside:BBB:DC": cc.OUTSIDE_SCORE["DC"]}
    rehired = _score_to_win(own_key="coord:31", seed=dc_seed, rivals=dc_rivals,
                            margin=-0.05 if dc == "flip" else 0.30)
    # The pool subtracts the 0.3 rehire penalty; `coordinator_candidacy` must return the pre-penalty score.
    candidacy_target = round(rehired + 0.3, 3)

    cur = CarouselCur(fired_hc=[(1, 11, "Old Coach")], fired_coord=[(3, "DC", 31)], retreads=[retread],
                      out_of_work=[(31, "Cy Coord", "Power", None, "High", "Low", "Zone")])

    monkeypatch.setattr(cc, "teams", lambda c: teams)
    monkeypatch.setattr(cc, "jr_teams", lambda c: set())
    monkeypatch.setattr(cc, "unit_ranks", lambda c, s: {})
    monkeypatch.setattr(chs, "playoff_results", lambda c, s: {})
    monkeypatch.setattr(cc, "staff_in", lambda c, s: dict(staff) if s == SEASON else dict(next_staff))
    monkeypatch.setattr(cc, "head_coaches", lambda c, s: {2: {"name": "Ann Head", "coach_id": 7}})
    monkeypatch.setattr(cc, "_coordinator_years", lambda c, s: {21: 3, 31: 2})
    monkeypatch.setattr(cc, "taken_names", lambda c: set())
    monkeypatch.setattr(cc, "candidate_sliders", lambda c: {})
    monkeypatch.setattr(cc, "opening_parts", lambda c, s, ids: {t: {"qb": 0.5} for t in ids})
    monkeypatch.setattr(cc, "opening_appeal", lambda parts: 0.8)

    def candidacy(*args, **kw):
        # The head-coach pool passes five positionals; the coordinator loop passes two plus `years`.
        return bo_score if len(args) >= 3 else candidacy_target

    monkeypatch.setattr(cc, "coordinator_candidacy", candidacy)
    monkeypatch.setattr(cc, "_maybe_godfather", lambda *a, **k: None)
    monkeypatch.setattr(cc, "_store_created_profile", lambda *a, **k: None)
    monkeypatch.setattr(cc, "record_staff_departure", lambda *a, **k: False)
    monkeypatch.setattr(cc, "check_staffs", lambda *a, **k: None)
    monkeypatch.setattr(cc, "staff_lifecycle", lambda *a, **k: {})
    counter = {"cid": 700}

    def insert_coordinator(*a, **k):
        counter["cid"] += 1
        return counter["cid"]

    monkeypatch.setattr(cc, "_insert_coordinator", insert_coordinator)

    from engines import coaching_tree_facts as ctf
    from engines import staff_contracts_run as scr
    monkeypatch.setattr(ctf, "tree_graph", lambda c, through: GRAPH)
    monkeypatch.setattr(cc.th, "mentor_records", lambda c: RECORDS)
    monkeypatch.setattr(cc.th, "tree_mode", lambda c: tree)
    monkeypatch.setattr(gr, "fill_vacant_gms", lambda c, s, log=print: [])
    monkeypatch.setattr(scr, "file_hires", lambda c, s: [])

    decisions = []
    monkeypatch.setattr(octx, "feature_mode",
                        lambda c, f: {"owner_hiring": owner_hiring, "owner_meddling": owner_meddling}.get(f, "off"))
    if broken_owner_profiles:
        def malformed(directory=None, *, skipped=None):
            raise ValueError("malformed owner profile file")
        monkeypatch.setattr(octx, "owner_views", malformed)
        monkeypatch.setattr(octx, "team_owner_views", real_team_owner_views)
    else:
        monkeypatch.setattr(octx, "team_owner_views", lambda c, exclude=(), skipped=None: {1: view} if view else {})
    monkeypatch.setattr(octx, "vetoes_used", lambda c, s, t: 0)
    monkeypatch.setattr(octx, "record_decision", lambda c, **kw: decisions.append(kw))
    if meddle is not None:
        monkeypatch.setattr(op, "meddle_choice", lambda move, v, **kw: meddle)
    monkeypatch.setattr(cc, "OWNER_SIDECAR_DIR", str(tmp_path / "personality_owners"))

    report = cc.hiring_cycle(cur, SEASON, log=log or (lambda m: None))
    return cur, {"report": report, "decisions": decisions, "tmp_path": tmp_path}


# ------------------------------------------------------------------------------------------ the carousel: trees ---
def test_active_stores_tree_provenance_on_the_hc_and_coordinator_hires(monkeypatch, tmp_path):
    cur, _ = run_cycle(monkeypatch, tmp_path, tree="active")
    hc = one_move(cur, role="HC", team_id=1)
    assert hc["source"] == "POACHED" and hc["person"] == "Bo Coord"
    got = inputs_of(hc)
    prov = {"mentor_coach": "Ann Head", "mentor_id": "p:ann head", "edge_kind": "HC->COORD",
            "tree_bonus": 0.1, "followed_from_hc": None}
    assert got["tree_provenance"] == prov
    assert set(got) >= {"opening_rank", "openings", "appeal", "parts"}    # the keys stored before this change
    # 2027_03_10 explicit columns carry the same provenance (and stay additive beside inputs).
    assert json.loads(hc["tree_edge"]) == prov
    assert hc["mentor_coach"] == "Ann Head" and hc["mentor_id"] == "p:ann head"
    assert hc["edge_kind"] == "HC->COORD" and hc["tree_bonus"] == 0.1
    dc = one_move(cur, role="DC", team_id=2)
    assert dc["source"] == "REHIRED" and dc["person"] == "Cy Coord"
    dc_prov = {"mentor_coach": "Ann Head", "mentor_id": "p:ann head", "edge_kind": "HC->COORD",
               "tree_bonus": 0.2, "followed_from_hc": None}
    assert inputs_of(dc)["tree_provenance"] == dc_prov
    assert json.loads(dc["tree_edge"]) == dc_prov and dc["tree_bonus"] == 0.2
    assert "tree_shadow" not in inputs_of(hc) and "tree_shadow" not in inputs_of(dc)
    assert hc.get("tree_shadow") is None and dc.get("tree_shadow") is None


def test_shadow_stores_tree_shadow_without_changing_the_pick(monkeypatch, tmp_path):
    off, _ = run_cycle(monkeypatch, tmp_path / "off", tree="off", dc="flip")
    shadow, ctx = run_cycle(monkeypatch, tmp_path / "shadow", tree="shadow", dc="flip")
    # The shadow run hires exactly who the off run hired: the tree terms are noted, never applied.
    assert choices(shadow) == choices(off)
    dc = one_move(shadow, role="DC", team_id=2)
    assert dc["source"] == "PROMOTED"
    note = inputs_of(dc)["tree_shadow"]
    # A promotion has no name before it is made, so `picked` is the pool key, exactly as the report has always said.
    assert note["tree_pick"] == "Cy Coord" and note["picked"] == "promote"
    assert note["edge"]["tree_bonus"] == 0.2 and note["edge"]["mentor_id"] == "p:ann head"
    assert note["evaluated"] is True and note["flip"] is True
    assert json.loads(dc["tree_shadow"]) == note                                  # 2027_03_10 column
    # The in-memory report keeps its shape and still names the opening.
    assert ctx["report"]["tree_shadow"] == [{"opening": "BBB DC", "picked": "promote", "tree_pick": "Cy Coord"}]
    # A shadow run records no contribution: no edge contributed to a hire.
    hc = inputs_of(one_move(shadow, role="HC", team_id=1))
    assert "tree_provenance" not in hc
    # A hire the tree terms agreed with still says it was evaluated (audit F4): 0 flips is evidence, not silence.
    assert hc["tree_shadow"] == {"evaluated": True, "flip": False}
    hc_move = one_move(shadow, role="HC", team_id=1)
    assert json.loads(hc_move["tree_shadow"]) == hc["tree_shadow"]
    assert hc_move.get("tree_edge") is None and hc_move.get("mentor_id") is None


def test_off_stores_only_the_inputs_it_stored_before(monkeypatch, tmp_path):
    cur, ctx = run_cycle(monkeypatch, tmp_path, tree="off")
    assert set(inputs_of(one_move(cur, role="HC", team_id=1))) == {"opening_rank", "openings", "appeal", "parts"}
    # Coordinator rows carried no `inputs` at all, and an off run must not add one.
    assert all("inputs" not in m for m in moves(cur, role="OC") + moves(cur, role="DC"))
    assert "tree_shadow" not in ctx["report"] and "owner_shadow" not in ctx["report"]
    assert not (tmp_path / "personality_owners").exists()


def test_a_pre_migration_database_keeps_the_inputs_fallback_only(monkeypatch, tmp_path):
    """Without 2027_03_10 the carousel still writes the legacy inputs JSONB and never names the new columns."""
    monkeypatch.setattr(cc, "_staff_tree_columns", lambda cur: set())
    cur, _ = run_cycle(monkeypatch, tmp_path, tree="active")
    hc = one_move(cur, role="HC", team_id=1)
    assert inputs_of(hc)["tree_provenance"]["mentor_id"] == "p:ann head"
    assert all(c not in hc for c in cc.STAFF_TREE_COLUMNS)


# ----------------------------------------------------------------------------------------- the carousel: owners ---
def test_owner_meddling_shadow_lands_on_the_hire_and_writes_no_decisions(monkeypatch, tmp_path):
    cur, ctx = run_cycle(monkeypatch, tmp_path, owner_meddling="shadow", view=PATIENT, meddle="VETO")
    hc = one_move(cur, role="HC", team_id=1)
    entries = inputs_of(hc)["owner_shadow"]
    assert [e["feature"] for e in entries] == ["owner_meddling"]
    assert entries[0]["decision"] == "VETO" and entries[0]["picked"] == "Bo Coord"
    assert entries[0]["opening"] == "AAA HC"
    assert hc["person"] == "Bo Coord"                     # the shadow run hires as off
    assert ctx["decisions"] == []                         # 0 owner_decisions rows
    assert not any("owner_decisions" in sql for sql, _ in cur.writes)


def test_owner_hiring_shadow_keeps_the_pick_and_records_it(monkeypatch, tmp_path):
    cur, ctx = run_cycle(monkeypatch, tmp_path, owner_hiring="shadow", view=OPEN, hc_mode="retread")
    hc = one_move(cur, role="HC", team_id=1)
    assert hc["source"] == "RETREAD" and hc["person"] == "Old Vet"      # the owner's term is not applied
    entries = inputs_of(hc)["owner_shadow"]
    assert entries[0]["feature"] == "owner_hiring" and entries[0]["picked"] == "Old Vet"
    assert entries[0]["owner_pick"] == "Bo Coord"
    assert ctx["decisions"] == []


def test_owner_shadow_is_absent_when_both_features_are_off(monkeypatch, tmp_path):
    cur, ctx = run_cycle(monkeypatch, tmp_path, view=PATIENT)
    assert "owner_shadow" not in inputs_of(one_move(cur, role="HC", team_id=1))
    assert ctx["decisions"] == []


def test_a_malformed_owner_profile_never_aborts_the_cycle_in_shadow(monkeypatch, tmp_path):
    """Audit F1 of 31a087b0: `hiring_cycle` read the owner views itself when an owner feature was shadow or active,
    so a malformed `<TEAM>.json` raised out of the cycle before `godfather_owner_views` was ever reached, and the
    commit's "a malformed profile no longer aborts the cycle" was false. The cycle now takes that read through the
    one never-raising helper, so it completes, hires exactly what the off run hired, logs the failure and says so in
    `report['warnings']`. Run against the pre-fix code this test raises `ValueError: malformed owner profile
    file`."""
    off_log, shadow_log = [], []
    off_cur, off_ctx = run_cycle(monkeypatch, tmp_path / "off", owner_hiring="off",
                                broken_owner_profiles=True, log=off_log.append)
    shadow_cur, shadow_ctx = run_cycle(monkeypatch, tmp_path / "shadow", owner_hiring="shadow",
                                       broken_owner_profiles=True, log=shadow_log.append)
    # The shadow run hired exactly who the off run hired: a failed owner read changes no pick.
    assert choices(shadow_cur) == choices(off_cur)
    assert one_move(shadow_cur, role="HC", team_id=1)["person"] == "Bo Coord"
    # The failure is no longer silent (F3): one log line through the cycle's logger, and a report warning.
    for log, ctx in ((off_log, off_ctx), (shadow_log, shadow_ctx)):
        said = [m for m in log if "owner views unread" in m and "malformed owner profile file" in m]
        assert len(said) == 1, log
        assert ctx["report"]["warnings"] == [
            "godfather: owner views unread (ValueError: malformed owner profile file); "
            "the gate stays shut and no other owner term moves"]
    # The F5 boundary still holds: an all-off run writes no sidecar, a shadow run does, and the report keeps shape.
    assert not (tmp_path / "off" / "personality_owners").exists()
    assert (tmp_path / "shadow" / "personality_owners" / f"tree_{SEASON}.json").exists()
    assert shadow_ctx["report"]["godfather"] and "owner_shadow" in shadow_ctx["report"]


# ------------------------------------------------------------------------------------------------- cycle sidecar ---
def test_the_cycle_sidecar_records_the_totals(monkeypatch, tmp_path):
    _, ctx = run_cycle(monkeypatch, tmp_path, tree="active", owner_meddling="shadow", view=PATIENT, meddle="VETO")
    path = tmp_path / "personality_owners" / f"tree_{SEASON}.json"
    doc = json.loads(path.read_text())
    assert doc["schema"] == "owner_tree_shadow_v1" and doc["season"] == SEASON
    assert doc["coaching_tree_hiring"] == "active"
    assert doc["owner_modes"] == {"owner_hiring": "off", "owner_meddling": "shadow"}
    assert doc["tree_connected"] == 2 and doc["tree_bonus_total"] == 0.3
    assert doc["edge_kinds"] == {"HC->COORD": 2}
    assert [h["coach"] for h in doc["tree_hires"]] == ["Bo Coord", "Cy Coord"]
    assert [e["feature"] for e in doc["owner_shadow"]] == ["owner_meddling"]
    assert doc["hires"] == {"HC": 1, "OC": 2, "DC": 1}


def test_an_unwritable_sidecar_never_fails_the_cycle(monkeypatch, tmp_path):
    blocker = tmp_path / "not_a_dir"
    blocker.write_text("x")
    _, ctx = run_cycle(monkeypatch, tmp_path, tree="active")
    assert cc.write_tree_sidecar(SEASON, {"tree_connected": 0}, directory=str(blocker)) is None
    assert ctx["report"]["head_coaches"]                     # the cycle still finished


# ------------------------------------------------------------------------------------------------ coach hot seat ---
class HotSeatCur:
    def __init__(self):
        self.rows, self.writes = [], []

    def execute(self, sql, params=()):
        self.writes.append((sql, params))
        if "INSERT INTO coach_hot_seat" in sql:
            self.rows.append(params)

    def fetchone(self):
        return None

    def fetchall(self):
        return []


def coach_row(tid, wins, *, start=SEASON - 3):
    return {"team_id": tid, "abbr": f"T{tid}", "coach_id": 100 + tid, "coach_name": f"Coach {tid}",
            "start_season": start, "wins": wins, "losses": 17 - wins, "expected_wins": 8.5, "made_playoffs": False,
            "history": [], "super_bowl_win": None, "user_controlled": False, "coach_gm": False}


def run_hot_seat(monkeypatch, mode):
    # T1 is a second-year coach who just went 1-16: fired today, kept by a patient owner whose minimum tenure is
    # three seasons — the shadow comparison the report keeps.
    rows = [coach_row(1, 1, start=SEASON - 1), coach_row(2, 8, start=SEASON - 4),
            coach_row(3, 11, start=SEASON - 4)]
    terms = {1: op.patience(PATIENT), 2: op.patience(HUNTER)}
    cur = HotSeatCur()
    monkeypatch.setattr(chs, "decided", lambda c, s: False)
    monkeypatch.setattr(chs, "ready", lambda c, s: True)
    monkeypatch.setattr(chs, "read_rows", lambda c, s: [dict(r) for r in rows])
    monkeypatch.setattr(chs, "playoff_results", lambda c, s: {})
    monkeypatch.setattr(chs, "_vacate_gm_seat", lambda *a, **k: None)
    monkeypatch.setattr(octx, "feature_mode", lambda c, f: mode)
    monkeypatch.setattr(octx, "patience_terms", lambda c, **_: terms)
    rep = chs.run(cur, SEASON, log=lambda m: None)
    return cur, rep


def test_the_hot_seat_persists_owner_shadow_without_changing_fired(monkeypatch):
    off_cur, off = run_hot_seat(monkeypatch, "off")
    shadow_cur, shadow = run_hot_seat(monkeypatch, "shadow")
    assert [r[4] for r in shadow_cur.rows] == [r[4] for r in off_cur.rows]     # the same coaches are fired
    assert shadow["fired"] == off["fired"]
    stored = {r[1]: json.loads(r[5]) for r in shadow_cur.rows}
    flipped = {e["team_id"] for e in shadow["owner_shadow"] if e["flip"]}
    assert flipped and flipped <= set(stored)
    # Every evaluated team carries a receipt (audit F4): the agreement rows say flip false, so a 0-flip season is
    # distinguishable from one where the owner terms never ran.
    assert {e["team_id"] for e in shadow["owner_shadow"]} == set(stored) and all(
        e["evaluated"] for e in shadow["owner_shadow"])
    for tid, got in stored.items():
        assert set(got) >= {"coach", "wins", "terms", "p", "draw", "safe"}
        assert "owner_shadow" in got and got["owner_shadow"]["evaluated"] is True
        assert got["owner_shadow"]["flip"] == (tid in flipped)
    entry = stored[next(iter(flipped))]["owner_shadow"]
    assert set(entry) >= {"team_id", "phase", "fired", "owner_fired", "evaluated", "flip"}
    assert not any("owner_shadow" in json.loads(r[5]) for r in off_cur.rows)
    # `fired` is the stored column, not the added key: identical in both modes.
    assert [r[4] for r in shadow_cur.rows] == [r[4] for r in off_cur.rows]


def test_hot_seat_fails_soft_when_the_owner_read_raises(monkeypatch):
    """Godfather N1 + JR's Q2 (M-1364/1365, fail soft with a logged warning): `coach_hot_seat.run`'s
    `patience_terms` read never raises out of the hot seat in shadow or active — a malformed owner profile
    completes the run with no terms and a `warnings` line on the report; off-mode is untouched."""
    def boom(c, *, views=None, skipped=None, log=None, warnings=None):
        warnings.append("owner patience terms unread (ValueError: malformed owner profile file); "
                        "no owner term moves")
        return {}

    rows = [coach_row(1, 1, start=SEASON - 1)]
    cur = HotSeatCur()
    monkeypatch.setattr(chs, "decided", lambda c, s: False)
    monkeypatch.setattr(chs, "ready", lambda c, s: True)
    monkeypatch.setattr(chs, "read_rows", lambda c, s: [dict(r) for r in rows])
    monkeypatch.setattr(chs, "playoff_results", lambda c, s: {})
    monkeypatch.setattr(chs, "_vacate_gm_seat", lambda *a, **k: None)
    monkeypatch.setattr(octx, "feature_mode", lambda c, f: "shadow")
    monkeypatch.setattr(octx, "patience_terms", boom)

    rep = chs.run(cur, SEASON, log=lambda m: None)      # never raises
    assert rep["warnings"] == ["owner patience terms unread (ValueError: malformed owner profile file); "
                               "no owner term moves"]


# ------------------------------------------- a real malformed file, active mode (NEW-1 of 420fc52a) ---
TEAM_ABBRS = sorted({team for team, _, _ in opf.OWNERS_DATA})
CLE_ID = TEAM_ABBRS.index('CLE') + 1
OTHER_ID = 1 if CLE_ID != 1 else 2


class OwnerProfileCur:
    """The reads the real `patience_terms` makes (savepoints, table probes and the 32-team list); the hot seat's
    writes are recorded. No `gm_team_settings` row, so JR is on no team."""

    def __init__(self):
        self.rows, self._last = [], []

    def execute(self, sql, params=()):
        if 'FROM teams' in sql:
            self._last = [(i + 1, abbr) for i, abbr in enumerate(TEAM_ABBRS)]
        elif 'INSERT INTO coach_hot_seat' in sql:
            self.rows.append(params)
            self._last = []
        else:
            self._last = []

    def fetchone(self):
        return None

    def fetchall(self):
        return list(self._last)


def real_personas_with_a_broken_cle(monkeypatch, tmp_path):
    """All 32 reviewed profiles, copied, then CLE.json replaced by `[]` — the wrong-shaped file the audit's
    `non_dict_json` row used."""
    src = Path(opf.__file__).resolve().parent.parent / 'newsroom' / 'config' / 'owner_personas'
    for f in src.glob('*.json'):
        (tmp_path / f.name).write_text(f.read_text())
    (tmp_path / 'CLE.json').write_text('[]')
    monkeypatch.setattr(opf, 'PROFILE_DIR', str(tmp_path))


def test_the_active_hot_seat_keeps_31_owner_terms_when_one_profile_is_not_an_object(monkeypatch, tmp_path):
    """NEW-1 of 420fc52a, behaviour level: at the pin a CLE.json of `[]` raised `AttributeError` out of
    `owner_views`, so `coach_hot_seat.run` lost *every* team's owner terms in active mode. With the guard the run
    completes, CLE alone is dropped with one warning on the report and one log line, and the other 31 teams keep
    their terms."""
    real_personas_with_a_broken_cle(monkeypatch, tmp_path)
    rows = [coach_row(OTHER_ID, 1, start=SEASON - 1), coach_row(CLE_ID, 8, start=SEASON - 4)]
    cur, log = OwnerProfileCur(), []
    monkeypatch.setattr(chs, "decided", lambda c, s: False)
    monkeypatch.setattr(chs, "ready", lambda c, s: True)
    monkeypatch.setattr(chs, "read_rows", lambda c, s: [dict(r) for r in rows])
    monkeypatch.setattr(chs, "playoff_results", lambda c, s: {})
    monkeypatch.setattr(chs, "_vacate_gm_seat", lambda *a, **k: None)
    monkeypatch.setattr(octx, "feature_mode", lambda c, f: "active")
    rep = chs.run(cur, SEASON, log=log.append)          # AttributeError at the pin
    assert rep["owner_mode"] == "active"
    assert len(rep["warnings"]) == 1
    assert rep["warnings"][0].startswith("owner patience terms: profile CLE.json skipped")
    assert len([m for m in log if "profile CLE.json skipped" in m]) == 1
    terms = octx.patience_terms(cur)                    # the read the hot seats share: 31 teams, CLE dropped
    assert len(terms) == 31 and CLE_ID not in terms and OTHER_ID in terms


def test_the_gm_hot_seat_keeps_31_owner_terms_when_one_profile_is_not_an_object(monkeypatch, tmp_path):
    """NEW-1 of 420fc52a through `gm_rollover._owner_state` in active mode: the same wrong-shaped CLE.json used to
    raise out of the GM hot seat's owner read and drop every team's terms. It now completes with CLE alone
    neutral and one warning."""
    real_personas_with_a_broken_cle(monkeypatch, tmp_path)
    rows = [{"team_id": OTHER_ID, "user_controlled": False}, {"team_id": CLE_ID, "user_controlled": False}]
    state, cur, rep = {"hot_seat_rows": rows, "hot_seat_decided": True}, OwnerProfileCur(), {"season": SEASON}
    monkeypatch.setattr(octx, "feature_mode", lambda c, f: "active")
    out = gr._owner_state(cur, SEASON, state, rep, log=lambda m: None)   # AttributeError at the pin
    assert rep["owner_mode"] == "active"
    assert len(rep["warnings"]) == 1
    assert rep["warnings"][0].startswith("owner patience terms: profile CLE.json skipped")
    owned = {r["team_id"]: r.get("owner") for r in out["hot_seat_rows"]}
    assert owned[OTHER_ID] is not None and owned[CLE_ID] is None


# -------------------------------------------------------------------------------------------------- GM rollover ---
class GmCur:
    rowcount = 0

    def __init__(self):
        self.updates, self.writes, self._row = [], [], None

    def execute(self, sql, params=()):
        self.writes.append((sql, params))
        if sql.startswith("UPDATE gm_team_seasons SET hot_seat_score"):
            self.updates.append(params)
            self._row = None
        elif "LEFT JOIN gm_profiles" in sql:
            self._row = ("TT", None)

    def fetchone(self):
        return self._row

    def fetchall(self):
        return []


def gm_row(tid, wins, *, start=SEASON - 5, wins_before=5):
    return {"team_id": tid, "abbr": f"T{tid}", "start_season": start, "direction": "CONTEND", "wins": wins,
            "wins_before": wins_before, "user_controlled": False, "fo_score": None, "fo_rank": None}


def run_gm(monkeypatch, mode, *, path):
    cur = GmCur()
    # T1 is a second-year GM who just went 5-12: fired today, kept by a patient owner whose minimum tenure is three
    # seasons — the shadow comparison the report keeps.
    state = {"season": SEASON + 1, "team_ids": [], "hot_seat_decided": False,
             "hot_seat_rows": [gm_row(1, 5, start=SEASON - 1), gm_row(2, 8), gm_row(3, 10), gm_row(4, 11)],
             "team_rows": [], "direction_missing": set(), "fo_carry": set(), "picks_existing": set(),
             "unused_past": 0}
    monkeypatch.setattr(gr, "super_bowl_complete", lambda c, s: True)
    monkeypatch.setattr(gr, "read_state",
                        lambda c, s: dict(state, hot_seat_rows=[dict(r) for r in state["hot_seat_rows"]]))
    monkeypatch.setattr(gr, "_hire_gm", lambda c, season, prior, abbr, tid, llm, **k: {"vacated": True, "tier": "X"})
    monkeypatch.setattr(gr, "_settle_gm_contract", lambda *a, **k: None)
    monkeypatch.setattr(octx, "feature_mode", lambda c, f: mode)
    monkeypatch.setattr(octx, "patience_terms", lambda c, **_: {t: op.patience(PATIENT) for t in (1, 2, 3, 4)})
    rep = gr.hot_seat_only(cur, SEASON + 1, log=lambda m: None) if path == "hot_seat_only" \
        else gr.rollover(cur, SEASON + 1, log=lambda m: None)
    return cur, rep


@pytest.mark.parametrize("path", ["hot_seat_only", "rollover"])
def test_gm_rollover_persists_owner_shadow_without_changing_fired(monkeypatch, path):
    off_cur, off = run_gm(monkeypatch, "off", path=path)
    shadow_cur, shadow = run_gm(monkeypatch, "shadow", path=path)
    fired = lambda rep: [f["team"] for f in rep["fired"]]                  # noqa: E731
    assert fired(shadow) == fired(off)
    assert [u[0] for u in shadow_cur.updates] == [u[0] for u in off_cur.updates]
    stored = {u[2]: json.loads(u[1]) for u in shadow_cur.updates}
    flipped = {e["team_id"] for e in shadow["owner_shadow"] if e["flip"]}
    assert flipped
    # Every evaluated team is recorded with its flip (audit F4), not only the differing ones.
    assert {e["team_id"] for e in shadow["owner_shadow"]} == set(stored) and all(
        e["evaluated"] for e in shadow["owner_shadow"])
    for tid, got in stored.items():
        assert set(got) >= {"direction", "expected_wins", "wins", "tenure", "p"}
        assert "owner_shadow" in got and got["owner_shadow"]["evaluated"] is True
        assert got["owner_shadow"]["flip"] == (tid in flipped)
    entry = stored[next(iter(flipped))]["owner_shadow"]
    assert set(entry) >= {"team_id", "fired", "owner_fired", "evaluated", "flip"}
    assert not any("owner_shadow" in json.loads(u[1]) for u in off_cur.updates)
