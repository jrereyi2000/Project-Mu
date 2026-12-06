"""P5 owner/scout/voter feature readers (docs/in_progress/P5_FEATURE_REPORTS_PLAN.md §2.2, §4 test 1-2, §5 U6).

Offline only: fake cursors, a temporary `outputs_root` and JSON fixtures shaped exactly like the rows U2/U3 persist.
No Postgres, no Madden, no network. The readers are read-only (every statement is a SELECT) and fail-soft (a table
that cannot be read becomes an explicit INCOMPLETE, never an exception and never a pass).
"""
import json
import os

import pytest

from engines.tuning import feature_readers_owners as R

SEASON = 2030
DRAFT = SEASON + 1

SECTION_KEYS = {"feature", "mode", "version", "shadow_since", "status", "metrics", "reasons", "sources"}
METRIC_KEYS = {"key", "label", "value", "target", "status", "note"}
SECTION_STATUSES = {"PASS", "FAIL", "REPORT_ONLY", "NOT_MEASURED", "INCOMPLETE"}
METRIC_STATUSES = {"PASS", "FAIL", "REPORT_ONLY", "NOT_MEASURED"}
WRITE_WORDS = ("INSERT", "UPDATE", "DELETE", "COMMIT", "ROLLBACK", "CREATE", "DROP", "ALTER")


class FakeCursor:
    """Dispatches a SELECT to `tables[name]` (rows, or an exception to raise). Records every statement."""

    def __init__(self, **tables):
        self.tables = tables
        self.statements = []
        self._rows = []

    def execute(self, sql, params=()):
        self.statements.append((sql, params))
        self._rows = []
        for name, rows in self.tables.items():
            if f"FROM {name}" in sql:
                if isinstance(rows, Exception):
                    raise rows
                self._rows = list(rows)
                return
        self._rows = []

    def fetchall(self):
        return list(self._rows)

    def fetchone(self):
        return self._rows[0] if self._rows else None


def ctx(**kwargs):
    out = {"season": SEASON, "mode": "shadow", "version": "owner-patience-v1", "shadow_since": SEASON,
           "targets": {}, "outputs_root": None}
    out.update(kwargs)
    return out


def metric(section, key):
    got = [m for m in section["metrics"] if m["key"] == key]
    assert got, f"{key!r} missing from the {section['feature']} section: {[m['key'] for m in section['metrics']]}"
    return got[0]


def notes(section):
    return " ".join((m.get("note") or "") for m in section["metrics"])


def receipts(*items):
    return [(json.dumps({"personality": {"modes": {}, "counts": {}, "receipts": list(items)}}),)]


# ------------------------------------------------------------------------------------------------ 7 features present
def full_cursor():
    """One fake cursor carrying every table the seven readers touch, with representative rows."""
    return FakeCursor(
        coach_hot_seat=[(1, 11, False, {"coach": "A", "owner_shadow": {"team_id": 1, "phase": "BLACK_MONDAY",
                                                                        "fired": False, "owner_fired": True}}),
                        (2, 12, True, {"coach": "B"})],
        gm_team_seasons=[(1, {"hot_seat_score": 1.2,
                              "owner_shadow": {"team_id": 1, "fired": True, "owner_fired": False}}), (2, None)],
        coach_tenures=[(1, 2027, 2029), (2, 2026, None), (3, 2019, 2030)],
        staff_moves=[(1, "HC", "HIRED", "RETREAD", "Old Hand",
                      {"opening_rank": 1, "owner_shadow": [{"opening": "AAA HC", "feature": "owner_hiring",
                                                            "picked": "Old Hand", "owner_pick": "New Face"}],
                       "tree_provenance": {"mentor_coach": "Mentor", "mentor_id": "p:mentor",
                                           "edge_kind": "HC->COORD", "tree_bonus": 0.1,
                                           "followed_from_hc": None}}),
                     (2, "OC", "HIRED", "REHIRED", "Protege",
                      {"tree_provenance": {"mentor_coach": "Old Hand", "mentor_id": "p:old hand",
                                           "edge_kind": "HC->COORD", "tree_bonus": 0.3,
                                           "followed_from_hc": "Old Hand"},
                       "tree_shadow": {"picked": "Stand-in", "tree_pick": "Protege", "edge": None}}),
                     (1, "OC", "LEFT", None, "Poached", None)],
        gm_profiles=[("New GM", 2, DRAFT)],
        owner_cash_ledgers=[(SEASON, 1, "TIER_1", 45_000_000, 20_000_000, 5_000_000, 10_000_000, 0, 10_000_000),
                            (SEASON, 2, "TIER_4", 13_000_000, 4_000_000, 1_000_000, 0, 0, 8_000_000)],
        facility_upgrades=[(1, SEASON, "training_room", 12_000_000, "A", "IN_PROGRESS")],
        team_cap_seasons=[(1, 300_000_000, 305_000_000, 20_000_000, 280_000_000)],
        league_office_runs=receipts(
            {"feature": "owner_spending", "mode": "shadow", "status": "recorded", "what": "free_agency:1",
             "teams": 2, "baseline": {"1": 3, "2": 2}, "adjusted": {"1": 4, "2": 2}},
            {"feature": "owner_meddling", "mode": "shadow", "status": "recorded", "what": "signings",
             "decisions": [{"team_id": 1, "player_id": 9, "fa_rank": 3, "decision": "VETO"}]}),
        owner_decisions=[],
        scout_director_shadows=[(DRAFT, 24, 1, 7, 1.5, 4, 6, 3, 2.5, 0.9, "SIZE")],
        scout_runs=[(DRAFT, 24, {"scout_directors": {"mode": "shadow", "directors": 32, "board_bias": False}})],
        scout_team_boards=[(100,)],
        scout_reports=[(50,)],
        award_ballot_shadows=[("MVP", "AWARDS", "p:1", "Star", "p:1", False, 90, 18),
                              ("ALL_PRO:QB", "ALL_PRO", "p:2", "Arm", None, None, 10, 5)],
        award_ballots=[("MVP", "ESPN"), ("MVP", "SI")],
        awards=[("MVP", "Star")],
    )


def test_readers_cover_the_seven_owner_family_features():
    assert set(R.READERS) == {"owner_patience", "owner_hiring", "coaching_tree_hiring", "owner_spending",
                              "owner_meddling", "scout_directors", "media_voters"}
    assert set(R.FEATURES) == set(R.READERS)
    for feature, reader in R.READERS.items():
        assert callable(reader)
        assert R.READERS[feature] is reader


def test_read_dispatches_and_raises_key_error_for_an_unknown_feature():
    cur = full_cursor()
    with pytest.raises(KeyError):
        R.read(cur, "producers", ctx())
    with pytest.raises(KeyError):
        R.read(cur, "not_a_feature", ctx())


def test_every_section_has_the_documented_shape_and_no_unknown_status():
    cur = full_cursor()
    root = os.path.dirname(os.path.abspath(__file__))
    for feature in R.READERS:
        section = R.read(cur, feature, ctx(outputs_root=root))
        assert set(section) == SECTION_KEYS, feature
        assert section["feature"] == feature
        assert section["mode"] == "shadow"
        assert section["version"] == "owner-patience-v1"
        assert section["shadow_since"] == SEASON
        assert section["status"] in SECTION_STATUSES, (feature, section["status"])
        assert isinstance(section["sources"], list) and section["sources"], feature
        assert all(isinstance(r, str) for r in section["reasons"])
        for m in section["metrics"]:
            assert set(m) == METRIC_KEYS, (feature, m)
            assert m["status"] in METRIC_STATUSES, (feature, m)
            json.dumps(m["value"])          # U7 renders it: every value must serialize


def test_readers_are_read_only():
    cur = full_cursor()
    for feature in R.READERS:
        R.read(cur, feature, ctx(outputs_root="/nonexistent"))
    assert cur.statements
    for sql, _params in cur.statements:
        assert sql.lstrip().upper().startswith("SELECT"), sql
        assert not any(f" {word} " in sql.upper() for word in WRITE_WORDS), sql


# ------------------------------------------------------------------------------------------------ owner_patience
def test_owner_patience_reads_the_shadow_receipts():
    cur = full_cursor()
    section = R.read(cur, "owner_patience", ctx())
    assert section["status"] == "REPORT_ONLY"
    assert metric(section, "teams_evaluated")["value"] == 2
    assert metric(section, "hc_shadow_flips")["value"] == 1
    assert metric(section, "hc_shadow_flip_rate")["value"] == 0.5
    assert metric(section, "gm_shadow_flips")["value"] == 1
    tenure = metric(section, "tenure_lengths")["value"]
    assert tenure["n"] == 3 and tenure["min"] == 3 and tenure["max"] == 12
    assert "A3" in notes(section) and "coach_changes" in notes(section)
    assert "coach_hot_seat" in section["sources"] and "gm_team_seasons" in section["sources"]
    assert "coach_tenures" in section["sources"]


def test_owner_patience_is_incomplete_without_the_hot_seat_rows():
    section = R.read(FakeCursor(), "owner_patience", ctx())
    assert section["status"] == "INCOMPLETE"
    assert any(r.startswith("not measured: no coach_hot_seat rows") for r in section["reasons"])
    assert any("no gm_team_seasons rows" in r for r in section["reasons"])


def test_owner_patience_marks_a_zero_flip_shadow_season_as_report_only():
    # U2's positive marker (audit F4): every evaluated row says so, and `flip` is false where the terms agreed.
    rows = [(1, 11, False, {"coach": "A", "owner_shadow": {"team_id": 1, "evaluated": True, "flip": False,
                                                            "fired": False, "owner_fired": False}}),
            (2, 12, True, {"coach": "B", "owner_shadow": {"team_id": 2, "evaluated": True, "flip": False,
                                                          "fired": True, "owner_fired": True}})]
    gm = [(1, {"hot_seat_score": 0.2, "owner_shadow": {"team_id": 1, "evaluated": True, "flip": False,
                                                       "fired": False, "owner_fired": False}}),
          (2, {"hot_seat_score": 0.4, "owner_shadow": {"team_id": 2, "evaluated": True, "flip": False,
                                                       "fired": False, "owner_fired": False}})]
    cur = FakeCursor(coach_hot_seat=rows, gm_team_seasons=gm, coach_tenures=[(1, 2025, 2030)])
    section = R.read(cur, "owner_patience", ctx())
    assert section["status"] == "REPORT_ONLY"
    assert metric(section, "hc_shadow_flips")["value"] == 0
    assert "2 row(s) carry an owner_shadow receipt" in (metric(section, "hc_shadow_flips")["note"] or "")


# ------------------------------------------------------------------------------------------------ owner_hiring
def hiring_sidecar(root, season=DRAFT, **kw):
    """gm_rollover.write_hiring_sidecar's file shape, for the owner_hiring reader's tier/GM-flip metrics."""
    directory = root / "personality_owners"
    directory.mkdir(parents=True, exist_ok=True)
    hires = {"T2": {"role": "GM", "team": "T2", "tier": "STANDARD", "salary": 5_750_000, "appeal": 0.75,
                    "owner_shadow": {"evaluated": True, "flip": False}}}
    hires.update(kw.pop("hires", {}))
    payload = {"season": season, "schema": "owner_hiring_shadow_v1", "hires": hires}
    payload.update(kw)
    (directory / f"hiring_{season}.json").write_text(json.dumps(payload))
    return str(root)


def test_owner_hiring_reads_hires_sources_and_owner_shadow(tmp_path):
    cur = full_cursor()
    root = hiring_sidecar(tmp_path)
    section = R.read(cur, "owner_hiring", ctx(outputs_root=root))
    assert metric(section, "hires")["value"] == {"HC": 1, "OC": 1}
    assert metric(section, "gm_hires")["value"] == 1
    assert metric(section, "retread_share")["value"] == 1.0
    assert metric(section, "first_timer_share")["value"] == 0.0
    assert metric(section, "owner_shadow_entries")["value"] == {"evaluated_hires": 1, "flips": 1, "pick": 1,
                                                                "opening_order": 0, "owner_meddling": 0}
    assert metric(section, "owner_shadow_flip_rate")["value"] == 0.5
    gm_tier = metric(section, "gm_tier_mix")
    assert gm_tier["status"] == "REPORT_ONLY" and gm_tier["value"] == {"STANDARD": 1}
    gm_shadow = metric(section, "gm_owner_shadow")
    assert gm_shadow["status"] == "REPORT_ONLY"
    assert gm_shadow["value"] == {"hires": 1, "evaluated": 1, "flips": 0}
    assert section["status"] == "REPORT_ONLY"


def test_owner_hiring_derives_the_gm_tier_mix_from_the_filed_salaries():
    # No sidecar tiers: the filed contract's own band decides; a gap salary and a zero are UNKNOWN (audit F7).
    assert R._gm_tier_mix([(501, 10_000_000, DRAFT), (502, 5_750_000, DRAFT),
                           (503, 2_750_000, DRAFT), (504, 7_750_000, DRAFT), (505, 0, DRAFT)]) == {
        "ELITE": 1, "STANDARD": 1, "PROMOTION": 1, "UNKNOWN": 2}
    assert R._gm_tier_mix([(1, 0, DRAFT), (2, 4_500_000, DRAFT)]) == {"UNKNOWN": 1, "STANDARD": 1}


def test_owner_hiring_prefers_the_persisted_hire_tier_over_the_salary_band(tmp_path):
    root = hiring_sidecar(tmp_path)
    section = R.read(full_cursor(), "owner_hiring", ctx(outputs_root=root))
    assert metric(section, "gm_tier_mix")["value"] == {"STANDARD": 1}
    assert metric(section, "gm_tier_mix")["status"] == "REPORT_ONLY"


def test_owner_hiring_counts_every_gm_in_a_shared_tier(tmp_path):
    # audit F10: the sidecar's tiers went through a set comprehension, so two GMs hired at the same tier in one
    # offseason counted once and the mix summed to fewer hires than the search made.
    root = hiring_sidecar(tmp_path, hires={
        "T1": {"role": "GM", "team": "T1", "tier": "STANDARD", "salary": 5_000_000, "appeal": 0.7,
               "owner_shadow": {"evaluated": True, "flip": False}},
        "T3": {"role": "GM", "team": "T3", "tier": "ELITE", "salary": 9_000_000, "appeal": 0.9,
               "owner_shadow": {"evaluated": True, "flip": False}}})
    section = R.read(full_cursor(), "owner_hiring", ctx(outputs_root=root))
    tier_mix = metric(section, "gm_tier_mix")
    assert tier_mix["value"] == {"STANDARD": 2, "ELITE": 1}
    assert sum(tier_mix["value"].values()) == metric(section, "gm_owner_shadow")["value"]["hires"] == 3


def test_gm_tier_mix_counts_repeated_sidecar_tiers():
    # The helper always counted repeats; the caller handed it a set (audit F10). Both are pinned here.
    assert R._gm_tier_mix(None, ["STANDARD", "STANDARD", "PROMOTION"]) == {"STANDARD": 2, "PROMOTION": 1}
    assert R._gm_tier_mix(None, [None, None, "STANDARD"]) == {"UNKNOWN": 2, "STANDARD": 1}
    assert R._gm_tier_mix([], []) is None


def test_owner_hiring_carries_d3_not_scorable_in_p5():
    section = R.read(full_cursor(), "owner_hiring", ctx())
    hire_quality = metric(section, "hire_quality")
    assert hire_quality["status"] == "NOT_MEASURED"
    assert "not scorable in P5 (D3)" in (hire_quality["note"] or "")


def test_owner_hiring_scores_the_flip_rate_only_against_an_explicit_target(tmp_path):
    cur = full_cursor()
    root = hiring_sidecar(tmp_path)
    loose = R.read(cur, "owner_hiring", ctx(outputs_root=root,
                                            targets={"owner_hiring": {"shadow_flip_rate_max": 0.75}}))
    assert metric(loose, "owner_shadow_flip_rate")["status"] == "PASS"
    assert loose["status"] == "PASS"
    tight = R.read(cur, "owner_hiring", ctx(outputs_root=root,
                                            targets={"owner_hiring": {"shadow_flip_rate_max": 0.25}}))
    assert metric(tight, "owner_shadow_flip_rate")["status"] == "FAIL"
    assert tight["status"] == "FAIL"


def test_owner_hiring_is_incomplete_before_the_hiring_cycle_ran():
    section = R.read(FakeCursor(), "owner_hiring", ctx())
    assert section["status"] == "INCOMPLETE"
    assert any("no staff_moves rows" in r for r in section["reasons"])


# ------------------------------------------------------------------------------------------------ coaching_tree_hiring
def tree_sidecar(tmp_path, season=SEASON, **kw):
    directory = tmp_path / "personality_owners"
    directory.mkdir(parents=True, exist_ok=True)
    payload = {"season": season, "schema": "owner_tree_shadow_v1", "tree_connected": 2,
               "edge_kinds": {"HC->COORD": 2}, "tree_bonus_total": 0.4, "hires": {"HC": 1, "OC": 1, "DC": 0}}
    payload.update(kw)
    (directory / f"tree_{season}.json").write_text(json.dumps(payload))
    return str(tmp_path)


def test_coaching_tree_hiring_reads_provenance_edges_and_the_sidecar(tmp_path):
    root = tree_sidecar(tmp_path)
    section = R.read(full_cursor(), "coaching_tree_hiring", ctx(mode="active", outputs_root=root))
    assert metric(section, "tree_connected_share")["value"] == 1.0
    assert metric(section, "mentor_edges")["value"] == {"HC->COORD": 2}
    assert metric(section, "rehired_proteges")["value"] == {"rehired_hires": 1, "followed_from_hc": 1}
    assert metric(section, "tree_shadow_flips")["value"] == 1
    assert metric(section, "tree_shadow_flip_rate")["value"] == 0.5
    sidecar = metric(section, "tree_sidecar")
    assert sidecar["value"] == {"tree_connected": 2, "edge_kinds": {"HC->COORD": 2}, "tree_bonus_total": 0.4}
    assert f"personality_owners/tree_{SEASON}.json" in section["sources"]
    assert section["status"] == "REPORT_ONLY"
    assert "not scorable in P5 (D3)" in (metric(section, "hire_quality")["note"] or "")


def test_coaching_tree_hiring_shadow_reports_the_flip_rate_and_not_the_active_only_share(tmp_path):
    root = tree_sidecar(tmp_path)
    section = R.read(full_cursor(), "coaching_tree_hiring", ctx(outputs_root=root))
    assert metric(section, "tree_connected_share")["status"] == "NOT_MEASURED"
    assert metric(section, "tree_shadow_flip_rate")["value"] == 0.5
    assert section["status"] == "REPORT_ONLY"


def test_coaching_tree_hiring_is_incomplete_without_provenance():
    cur = FakeCursor(staff_moves=[(1, "HC", "HIRED", "OUTSIDE", "New Face", None)])
    section = R.read(cur, "coaching_tree_hiring", ctx())
    assert section["status"] == "INCOMPLETE"
    assert any("no staff_moves.inputs tree_provenance or tree_shadow" in r for r in section["reasons"])
    assert metric(section, "tree_connected_share")["status"] == "NOT_MEASURED"


def test_coaching_tree_hiring_states_an_absent_sidecar():
    section = R.read(full_cursor(), "coaching_tree_hiring", ctx(mode="active", outputs_root="/nonexistent"))
    sidecar = metric(section, "tree_sidecar")
    assert sidecar["status"] == "NOT_MEASURED"
    assert any("no personality_owners/tree_" in r for r in section["reasons"])


def test_coaching_tree_hiring_ignores_an_unreadable_sidecar():
    cur = full_cursor()
    section = R.read(cur, "coaching_tree_hiring", ctx(mode="active", outputs_root="\x00bad"))
    assert section["status"] == "REPORT_ONLY"          # never fatal: the DB evidence still reads
    assert metric(section, "tree_sidecar")["status"] in ("NOT_MEASURED", "REPORT_ONLY")


# ------------------------------------------------------------------------------------------------ owner_spending
def test_owner_spending_reads_ledgers_capex_and_the_fa_nudges():
    section = R.read(full_cursor(), "owner_spending", ctx())
    assert section["status"] == "PASS"                 # the ledger solvency invariant holds
    assert metric(section, "teams_with_ledger")["value"] == 2
    utilisation = metric(section, "cash_utilisation")["value"]
    assert utilisation["n"] == 2 and abs(utilisation["median"] - 0.581) < 0.01
    reserve = metric(section, "reserve_ratio")["value"]
    assert abs(reserve["max"] - round(8_000_000 / 13_000_000, 3)) < 0.01
    assert abs(reserve["min"] - round(10_000_000 / 45_000_000, 3)) < 0.01
    orders = metric(section, "facility_capex_orders")["value"]
    assert orders["TIER_1"]["orders"] == 1 and orders["TIER_1"]["cost"] == 12_000_000
    nudges = metric(section, "fa_bid_nudges")["value"]
    assert nudges == {"waves": 1, "applied_only_waves": 0, "teams_nudged": 1, "offers_baseline": 5,
                      "offers_adjusted": 6}
    assert metric(section, "ledger_solvency")["status"] == "PASS"
    assert "not scorable in P5 (D4)" in (metric(section, "cash_to_cap")["note"] or "")


def test_owner_spending_fails_on_an_impossible_ledger_row():
    bad = [(SEASON, 1, "TIER_1", 45_000_000, -1, 0, 0, 0, 0),
           (SEASON, 2, "TIER_2", 0, 0, 0, 0, 0, 0)]
    cur = FakeCursor(owner_cash_ledgers=bad, facility_upgrades=[], team_cap_seasons=[],
                     league_office_runs=receipts({"feature": "owner_spending", "mode": "shadow",
                                                  "status": "recorded", "what": "free_agency:1",
                                                  "baseline": {"1": 1}, "adjusted": {"1": 1}}))
    section = R.read(cur, "owner_spending", ctx())
    assert section["status"] == "FAIL"
    assert metric(section, "ledger_solvency")["status"] == "FAIL"
    assert metric(section, "ledger_solvency")["value"]["impossible"] == [1, 2]


def test_owner_spending_reads_an_active_wave_with_applied_counts_only():
    cur = FakeCursor(owner_cash_ledgers=full_cursor().tables["owner_cash_ledgers"], facility_upgrades=[],
                     team_cap_seasons=[],
                     league_office_runs=receipts({"feature": "owner_spending", "mode": "active", "status": "applied",
                                                  "what": "free_agency:1", "teams": 2,
                                                  "offers": {"1": 4, "2": 2}}))
    section = R.read(cur, "owner_spending", ctx(mode="active"))
    nudges = metric(section, "fa_bid_nudges")["value"]
    assert nudges["applied_only_waves"] == 1 and nudges["waves"] == 0
    assert nudges["offers_adjusted"] == 6


def test_owner_spending_is_incomplete_without_ledgers_or_receipts():
    section = R.read(FakeCursor(), "owner_spending", ctx())
    assert section["status"] == "INCOMPLETE"
    assert any("no owner_cash_ledgers rows" in r for r in section["reasons"])
    assert any("no owner_spending receipts" in r for r in section["reasons"])


def test_owner_spending_fails_on_a_receipt_error():
    cur = FakeCursor(owner_cash_ledgers=full_cursor().tables["owner_cash_ledgers"], facility_upgrades=[],
                     team_cap_seasons=[],
                     league_office_runs=receipts({"feature": "owner_spending", "mode": "shadow", "status": "error",
                                                  "what": "free_agency:2", "error": "ValueError: boom"}))
    section = R.read(cur, "owner_spending", ctx())
    assert section["status"] == "FAIL"
    assert metric(section, "receipt_errors")["value"] == 1
    assert any("raised ValueError: boom" in r for r in section["reasons"])


# ------------------------------------------------------------------------------------------------ owner_meddling
def test_owner_meddling_counts_shadow_decisions_from_both_paths():
    section = R.read(full_cursor(), "owner_meddling", ctx())
    counts = metric(section, "shadow_vs_active")["value"]
    assert counts["signings"] == {"VETO": 1}
    assert metric(section, "owner_decisions_rows")["value"]["total"] == 0
    # the HC-hire half of the feature: a PUSH only ever appears as a staff_moves owner_shadow entry
    cur = FakeCursor(staff_moves=[(1, "HC", "HIRED", "RETREAD", "Old Hand",
                                   {"owner_shadow": [{"opening": "AAA HC", "feature": "owner_meddling",
                                                      "decision": "PUSH", "picked": "Old Hand",
                                                      "owner_pick": "New Face"}]})],
                     league_office_runs=[], owner_decisions=[])
    pushed = R.read(cur, "owner_meddling", ctx())
    assert metric(pushed, "shadow_vs_active")["value"]["hc_hires"] == {"PUSH": 1}


def test_owner_meddling_shadow_must_write_zero_owner_decisions_rows():
    ok = R.read(full_cursor(), "owner_meddling", ctx())
    assert metric(ok, "shadow_writes")["status"] == "PASS"
    assert metric(ok, "shadow_writes")["value"] == 0
    assert ok["status"] == "PASS"

    bad = full_cursor()
    bad.tables["owner_decisions"] = [(1, "HIRE", "VETO")]
    broken = R.read(bad, "owner_meddling", ctx())
    assert metric(broken, "shadow_writes")["status"] == "FAIL"
    assert broken["status"] == "FAIL"


def test_owner_meddling_active_enforces_the_one_veto_per_team_cap():
    one = full_cursor()
    one.tables["owner_decisions"] = [(1, "SIGNING", "VETO")]
    assert metric(R.read(one, "owner_meddling", ctx(mode="active")), "veto_cap")["status"] == "PASS"

    two = full_cursor()
    two.tables["owner_decisions"] = [(1, "SIGNING", "VETO"), (1, "HIRE", "VETO")]
    section = R.read(two, "owner_meddling", ctx(mode="active"))
    cap = metric(section, "veto_cap")
    assert cap["status"] == "FAIL" and cap["value"] == 2
    assert section["status"] == "FAIL"


def test_owner_meddling_is_incomplete_without_any_review():
    section = R.read(FakeCursor(), "owner_meddling", ctx())
    assert section["status"] == "INCOMPLETE"
    assert any("no owner_meddling receipts" in r for r in section["reasons"])


# ------------------------------------------------------------------------------------------------ scout_directors
def test_scout_directors_reads_the_shadow_table():
    section = R.read(full_cursor(), "scout_directors", ctx())
    assert section["status"] == "REPORT_ONLY"
    assert metric(section, "shadow_rows")["value"] == 1
    assert metric(section, "rank_shift")["value"] == {"max": 7.0, "mean_of_max": 7.0, "mean": 1.5}
    assert metric(section, "turnover")["value"] == {"top_32_mean": 4.0, "top_100_mean": 6.0}
    assert metric(section, "report_grade_shifts")["value"] == {"steps_with_reports": 1, "total": 3}
    assert metric(section, "by_lens")["value"] == {"SIZE": 1}
    assert metric(section, "director_steps")["value"] == {"steps": 1, "modes": {"shadow": 1}}


def test_scout_directors_shadow_with_no_rows_is_an_explicit_incomplete():
    cur = FakeCursor(scout_director_shadows=[], scout_runs=[
        (DRAFT, 24, {"scout_directors": {"mode": "shadow", "directors": 32, "board_bias": False}})])
    section = R.read(cur, "scout_directors", ctx())
    assert section["status"] == "INCOMPLETE"
    assert ("not measured: 0 scout_director_shadows rows "
            "(check persona_lifecycle_batches staff:scout receipt)") in section["reasons"]
    assert section["status"] != "PASS"


def test_scout_directors_reads_the_live_boards_when_active():
    cur = full_cursor()
    section = R.read(cur, "scout_directors", ctx(mode="active"))
    assert section["status"] == "REPORT_ONLY"
    assert metric(section, "active_boards")["value"] == {"boards": 100, "private_reports": 50}
    assert "scout_team_boards" in section["sources"]


def test_scout_directors_active_without_boards_is_incomplete():
    cur = FakeCursor(scout_team_boards=[], scout_reports=[])
    section = R.read(cur, "scout_directors", ctx(mode="active"))
    assert section["status"] == "INCOMPLETE"
    assert any("no scout_team_boards rows" in r for r in section["reasons"])


# ------------------------------------------------------------------------------------------------ media_voters
def test_media_voters_reads_the_shadow_consensus_and_the_diff():
    section = R.read(full_cursor(), "media_voters", ctx())
    assert section["status"] == "REPORT_ONLY"
    assert metric(section, "shadow_rows")["value"] == 2
    assert metric(section, "ballots")["value"] == 2
    assert metric(section, "differs_share")["value"] == 0.0
    assert metric(section, "rows_without_baseline")["value"] == 1
    detail = metric(section, "awards_detail")["value"]
    assert detail["MVP"] == {"winner": "Star", "baseline": "p:1", "differs": False}
    assert len(detail) == 1


def test_media_voters_counts_the_differing_winners():
    cur = FakeCursor(award_ballot_shadows=[("MVP", "AWARDS", "p:1", "Shadow Star", "p:2", True, 90, 18),
                                           ("OPOY", "AWARDS", "p:3", "Other", "p:3", False, 70, 15),
                                           ("ALL_PRO:QB", "ALL_PRO", "p:4", "Arm", None, None, 10, 5)],
                     award_ballots=[("MVP", "ESPN")], awards=[("MVP", "Live Star")])
    section = R.read(cur, "media_voters", ctx())
    assert metric(section, "differs_share")["value"] == 0.5
    assert metric(section, "differs_share")["note"].startswith("1 of 2")


def test_media_voters_shadow_with_no_rows_is_an_explicit_incomplete():
    section = R.read(FakeCursor(), "media_voters", ctx())
    assert section["status"] == "INCOMPLETE"
    assert any(r.startswith("not measured: 0 award_ballot_shadows rows") for r in section["reasons"])


def test_media_voters_reads_the_active_awards():
    section = R.read(full_cursor(), "media_voters", ctx(mode="active"))
    assert metric(section, "awards_rows")["value"] == 1
    assert metric(section, "ballots")["value"] == 2
    assert section["status"] == "REPORT_ONLY"


def test_media_voters_tuning_no_awards_baseline_is_report_only_per_p5_q2():
    cur = FakeCursor(award_ballot_shadows=[("MVP", "AWARDS", "p:1", "Shadow Star", None, None, 90, 18),
                                           ("First Team All-Pro:QB:1", "ALL_PRO", "p:1", "Shadow Star", None, None, None, 18)],
                     award_ballots=[("MVP", "ESPN")], awards=[])
    section = R.read(cur, "media_voters", ctx())
    assert section["status"] == "REPORT_ONLY"
    assert metric(section, "differs_share")["status"] == "NOT_MEASURED"
    assert any("M-1096 P5 Q2" in r for r in section["reasons"])
    dist = metric(section, "vote_distribution")
    assert dist["status"] == "REPORT_ONLY"
    assert dist["value"]["awards"]["MVP"] == {"points": 90, "votes": 18}
    assert dist["value"]["all_pro_votes"]["max"] == 18.0

    # With an `awards` baseline present yet 0 diffed rows (or 0 ballots), still INCOMPLETE.
    cur_with_awards = FakeCursor(award_ballot_shadows=[("MVP", "AWARDS", "p:1", "Shadow Star", None, None, 90, 18)],
                                 award_ballots=[("MVP", "ESPN")], awards=[("MVP", "Live Star")])
    assert R.read(cur_with_awards, "media_voters", ctx())["status"] == "INCOMPLETE"
    cur_no_ballots = FakeCursor(award_ballot_shadows=[("MVP", "AWARDS", "p:1", "Shadow Star", None, None, 90, 18)],
                                award_ballots=[], awards=[])
    assert R.read(cur_no_ballots, "media_voters", ctx())["status"] == "INCOMPLETE"


def test_media_voters_reports_vote_distribution_with_tally_and_without_points():
    tally = [{"id": 1, "points": 120, "first_place": 10}, {"id": 2, "points": 80, "first_place": 10}]
    cur = FakeCursor(
        award_ballot_shadows=[
            ("MVP", "AWARDS", "p:1", "Shadow Star", None, None, 120, 10, tally),
            ("First Team All-Pro:QB:1", "ALL_PRO", "p:1", "Shadow Star", None, None, None, 2, None),
            ("First Team All-Pro:RB:1", "ALL_PRO", "p:2", "Runner", None, None, None, 1, None),
        ],
        award_ballots=[("MVP", "ESPN"), ("MVP", "SI"), ("ALL_PRO:QB", "ESPN"), ("ALL_PRO:QB", "SI")],
        awards=[],
    )
    section = R.read(cur, "media_voters", ctx())
    dist = metric(section, "vote_distribution")
    assert dist["status"] == "REPORT_ONLY"
    assert dist["value"]["awards"]["MVP"] == {
        "points": 120, "votes": 10, "points_share": 0.6, "runner_up_margin": 40, "first_place_share": 0.5,
    }
    assert dist["value"]["unanimous_awards_share"] == 0.0
    assert dist["value"]["all_pro_votes"] == {
        "n": 2, "min": 1.0, "p25": 1.25, "median": 1.5, "p75": 1.75, "max": 2.0,
        "unanimous": 1, "unanimous_share": 0.5,
    }
    json.dumps(dist["value"])

    # Rows without points/votes/tally leave vote_distribution NOT_MEASURED while section stays REPORT_ONLY.
    cur_empty = FakeCursor(
        award_ballot_shadows=[("First Team All-Pro:QB:1", "ALL_PRO", "p:1", "Shadow Star", None, None, None, None)],
        award_ballots=[("ALL_PRO:QB", "ESPN")],
        awards=[],
    )
    sec_empty = R.read(cur_empty, "media_voters", ctx())
    assert sec_empty["status"] == "REPORT_ONLY"
    assert metric(sec_empty, "vote_distribution")["status"] == "NOT_MEASURED"
    assert metric(sec_empty, "vote_distribution")["value"] is None


# ------------------------------------------------------------------------------------------------ fail-soft
def test_a_table_that_cannot_be_read_is_incomplete_never_an_exception():
    cur = FakeCursor(coach_hot_seat=RuntimeError("UndefinedTable: coach_hot_seat"),
                     gm_team_seasons=[], coach_tenures=[])
    section = R.read(cur, "owner_patience", ctx())
    assert section["status"] == "INCOMPLETE"
    assert any("could not read coach_hot_seat" in r and "UndefinedTable" in r for r in section["reasons"])


def test_a_cursor_that_raises_everywhere_is_still_a_section():
    class Broken:
        def execute(self, sql, params=()):
            raise RuntimeError("no connection")

        def fetchall(self):
            raise AssertionError("never reached")

    for feature in R.READERS:
        section = R.read(Broken(), feature, ctx())
        assert section["feature"] == feature
        assert section["status"] == "INCOMPLETE"
        assert section["reasons"]


def test_off_mode_is_incomplete_not_a_pass():
    for feature in R.READERS:
        section = R.read(full_cursor(), feature, ctx(mode="off"))
        assert section["status"] == "INCOMPLETE", feature
        assert any("feature mode is 'off'" in r for r in section["reasons"])


def test_a_missing_season_is_incomplete():
    section = R.read(full_cursor(), "owner_patience", ctx(season=None))
    assert section["status"] == "INCOMPLETE"
    assert any("ctx carries no season" in r for r in section["reasons"])


def test_targets_are_optional_and_never_invented():
    section = R.read(full_cursor(), "owner_patience", ctx(targets={}))
    for m in section["metrics"]:
        assert m["status"] != "PASS", m["key"]          # nothing is scored without an explicit target


# ------------------------------------------- real PostgreSQL: the evaluated marker and the hire sidecar ---
# audit F4/F7: U2 persisted a shadow receipt only where the owner/tree terms would have changed the outcome, so a
# season they agreed with looked identical to one where they never ran, and a GM fallback hire at salary 0 was
# counted as a PROMOTION contract.
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _psql(*args, stdin=None):
    import subprocess
    try:
        return subprocess.run(['docker', 'exec', '-i', 'madden-db', 'psql', '-U', 'postgres', *args],
                              input=stdin, capture_output=True)
    except FileNotFoundError:
        return None


@pytest.fixture(scope='module')
def pg():
    import uuid
    name = f'mu_scratch_p5fix_{uuid.uuid4().hex[:10]}'
    made = _psql('-c', f'CREATE DATABASE "{name}"')
    if made is None or made.returncode != 0:
        pytest.skip('no Postgres container madden-db for the real-database test')
    loaded = _psql('-d', name, '-v', 'ON_ERROR_STOP=1',
                   stdin=open(os.path.join(ROOT, 'db', 'init_db.sql'), 'rb').read())
    if loaded.returncode != 0:
        _psql('-c', f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        pytest.skip(f'db/init_db.sql did not load into {name}')
    with __import__('psycopg').connect(f'host=localhost dbname={name} user=postgres password=postgres',
                                       autocommit=True) as conn:
        conn.execute("INSERT INTO teams (id, name, abbreviation) VALUES (1, 'Alpha', 'AAA'), (2, 'Beta', 'BBB')")
        conn.execute("INSERT INTO coaches (id, coach_name) VALUES (11, 'Coach A'), (12, 'Coach B')")
    yield f'host=localhost dbname={name} user=postgres password=postgres'
    _psql('-c', f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def _clean(pg, *tables):
    psycopg = __import__('psycopg')
    with psycopg.connect(pg, autocommit=True) as conn:
        conn.execute('TRUNCATE ' + ', '.join(tables) + ' CASCADE')


def test_real_db_f4_an_evaluated_zero_flip_hot_seat_reads_report_only(pg):
    psycopg = __import__('psycopg')
    _clean(pg, 'coach_hot_seat', 'gm_team_seasons', 'coach_tenures')
    with psycopg.connect(pg, autocommit=True) as conn:
        conn.execute("INSERT INTO coach_hot_seat (season, team_id, coach_id, score, fired, inputs) VALUES "
                     "(%s, 1, 11, 1.2, false, %s::jsonb)",
                     (SEASON, json.dumps({'owner_shadow': {'team_id': 1, 'evaluated': True, 'flip': False,
                                                           'fired': False, 'owner_fired': False}})))
        conn.execute("INSERT INTO gm_team_seasons (team_id, season, hot_seat_inputs) VALUES (1, %s, %s::jsonb)",
                     (SEASON, json.dumps({'owner_shadow': {'team_id': 1, 'evaluated': True, 'flip': False,
                                                           'fired': False, 'owner_fired': False}})))
    conn = psycopg.connect(pg)
    section = R.read(conn.cursor(), 'owner_patience', ctx())
    conn.close()
    assert section['status'] == 'REPORT_ONLY'
    assert metric(section, 'hc_shadow_flips')['value'] == 0
    assert '1 row(s) carry an owner_shadow receipt' in (metric(section, 'hc_shadow_flips')['note'] or '')


def test_real_db_f4_a_tree_shadow_evaluation_with_zero_flips_is_not_incomplete(pg):
    psycopg = __import__('psycopg')
    _clean(pg, 'staff_moves')
    with psycopg.connect(pg, autocommit=True) as conn:
        conn.execute("INSERT INTO staff_moves (season, team_id, role, action, person, source, inputs) VALUES "
                     "(%s, 1, 'HC', 'HIRED', 'New Coach', 'OUTSIDE', %s::jsonb)",
                     (SEASON, json.dumps({'tree_shadow': {'evaluated': True, 'flip': False}})))
    conn = psycopg.connect(pg)
    section = R.read(conn.cursor(), 'coaching_tree_hiring', ctx())
    conn.close()
    assert section['status'] != 'INCOMPLETE'
    assert metric(section, 'tree_shadow_flips')['value'] == 0
    assert '1 hire(s) evaluated' in (metric(section, 'tree_shadow_flips')['note'] or '')


def test_real_db_f4_f7_the_hire_sidecar_carries_the_tier_and_the_gm_search(pg, tmp_path):
    psycopg = __import__('psycopg')
    from engines import gm_rollover as gr
    _clean(pg, 'staff_moves', 'gm_profiles', 'staff_contracts')
    directory = str(tmp_path / 'personality_owners')
    path = gr.write_hiring_sidecar(SEASON + 1, [{'team': 'BBB', 'tier': 'STANDARD', 'salary': 0,
                                                 'appeal': 0.5,
                                                 'owner_shadow': {'evaluated': True, 'flip': False}}],
                                   directory=directory)
    assert path and os.path.exists(path)
    doc = json.loads(open(path).read())
    assert doc['schema'] == 'owner_hiring_shadow_v1' and doc['hires']['BBB']['tier'] == 'STANDARD'
    with psycopg.connect(pg, autocommit=True) as conn:
        conn.execute("INSERT INTO staff_moves (season, team_id, role, action, person, source, inputs) VALUES "
                     "(%s, 1, 'HC', 'HIRED', 'New Coach', 'OUTSIDE', %s::jsonb)",
                     (SEASON, json.dumps({'owner_shadow': [{'opening': 'AAA HC', 'feature': 'owner_hiring',
                                                            'evaluated': True, 'flip': False}]})))
        conn.execute("INSERT INTO gm_profiles (team_id, gm_name, start_season, risk_appetite, aggressiveness, "
                     "pick_affinity, youth_bias, seed) VALUES (2, 'New GM', %s, 0.5, 0.5, 1.0, 0.0, 'seed')",
                     (SEASON + 1,))
    conn = psycopg.connect(pg)
    section = R.read(conn.cursor(), 'owner_hiring', ctx(outputs_root=str(tmp_path)))
    conn.close()
    assert section['status'] == 'REPORT_ONLY'
    assert metric(section, 'gm_tier_mix')['value'] == {'STANDARD': 1}          # the sidecar's tier, not salary 0
    assert metric(section, 'gm_owner_shadow')['value'] == {'hires': 1, 'evaluated': 1, 'flips': 0}
