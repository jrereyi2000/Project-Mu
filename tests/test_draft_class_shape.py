"""Rookie-class shape gate (engines/draft_class_shape.py, tools/draft_class_fit.py; DRAFT_CLASS plan §2.5, U3).

Offline: every row is synthetic and the one database-shaped test reads a sqlite3 fixture built here, never a
live database. The weights document is a fixture too, so self-consistency is `Speed` on the same scale as the
stored OVR.
"""
import json
import math
import sqlite3

import pytest

from engines import draft_class_shape as shape
from engines.trade_value import PRIOR_PICK_OVR
from tools import draft_class_fit as fit

# One archetype per position group, all `Speed`-on-the-same-scale, so every fixture row is checkable whatever
# group the composition fixture gives it.
WEIGHTS = {"slots": {g: [f"{g}_Any"] for g in ("QB", "RB", "WR", "TE", "OT", "IOL", "EDGE", "DT", "LB", "CB",
                                               "S", "K", "P", "LS")},
           "archetypes": {f"{g}_Any": {"intercept": 0.0, "terms": {"Speed": [1.0, 0.0]}, "skills": ["Speed"]}
                          for g in ("QB", "RB", "WR", "TE", "OT", "IOL", "EDGE", "DT", "LB", "CB", "S", "K", "P",
                                    "LS")}}
DRAFT_SEASON = 2030


# ------------------------------------------------------------------ fixtures ----
def offsets(n, sd):
    """n offsets with mean 0 and the population sd exactly `sd`: a symmetric ramp around the expected level, so
    a fixture class sits on the curve without sampling noise."""
    raw = [i - (n - 1) / 2 for i in range(n)]
    var = sum(x * x for x in raw) / n
    scale = sd / math.sqrt(var) if var else 0.0
    return [x * scale for x in raw]


def dev_for(n, index):
    """Dev traits in the fixture's target proportions, spread over the class."""
    star = round(shape.DEV_SHARES["Star"] * n)
    superstar = round(shape.DEV_SHARES["Superstar"] * n)
    xfactor = round(shape.DEV_SHARES["X-Factor"] * n)
    if index < xfactor:
        return "X-Factor"
    if index < xfactor + superstar:
        return "Superstar"
    if index < xfactor + superstar + star:
        return "Star"
    return "Normal"


def groups_for(n):
    """`n` position groups in `EXPECTED_COMPOSITION`'s proportions (largest remainder), so a fixture class is
    composition-correct by construction."""
    raw = [(g, shape.EXPECTED_COMPOSITION[g] * n) for g in sorted(shape.EXPECTED_COMPOSITION)]
    counts = {g: int(v) for g, v in raw}
    left = n - sum(counts.values())
    for g, _ in sorted(raw, key=lambda kv: -(kv[1] - int(kv[1])))[:left]:
        counts[g] += 1
    # Round-robin, not blocks: a group's rows then spread over every pick band, so a group mean is not skewed by
    # the band it happened to land in.
    out = []
    while any(counts.values()):
        for g in sorted(counts):
            if counts[g]:
                out.append(g)
                counts[g] -= 1
    return out


def mid(group):
    """A height and a weight inside the group's own band, so the physicals gate is satisfied by construction."""
    h = shape.HEIGHT_BANDS.get(group)
    w = shape.WEIGHT_BANDS.get(group)
    return (round(sum(h) / 2) if h else 73), (round(sum(w) / 2) if w else 195)


def on_curve_rows():
    """A class whose bands sit exactly on EXPECTED: mean at the expected level, sd at the expected sd.

    Every row is a receiver on purpose: the position gate then compares a group against its own exact mean, and
    the composition gate is exercised by its own fixtures (`composition_rows`), which re-label positions.
    """
    rows = []
    for label, lo, hi in shape.BANDS:
        n = (hi - lo + 1) if lo is not None else 40
        picks = list(range(lo, hi + 1)) if lo is not None else [None] * n
        for pick, off in zip(picks, offsets(n, shape.EXPECTED["sd"][label])):
            ovr = shape.EXPECTED["level"][label] + off
            i = len(rows)
            # Letters only: the prospect key strips everything but A-Z (engines.scouting_value.name_key).
            letters = chr(65 + i // 26) + chr(65 + i % 26)
            rows.append({"name": f"Prospect {letters}", "position": "WR", "pick": pick, "ovr": ovr,
                         "dev_trait": dev_for(296, i), "height": 73, "weight": 195, "age": 22,
                         "ratings": {"Speed": round(ovr)}})
    return rows


SIX = ("level", "spread", "position", "dev", "physicals", "self_consistency")


def composition_rows():
    """`on_curve_rows` re-labelled into `EXPECTED_COMPOSITION`, with heights and weights inside each group's band.

    Composition is measured over positions only, so the OVRs stay the class curve's own.
    """
    rows = on_curve_rows()
    cycle = groups_for(len(rows))
    # Deal the group cycle over the rows sorted by OVR: each group's rows are then spread across the whole quality
    # range, so every group mean lands on the class level and the position gate is not exercised by the dealing.
    order = sorted(range(len(rows)), key=lambda i: -rows[i]["ovr"])
    for rank, i in enumerate(order):
        group = cycle[rank]
        rows[i]["position"] = group
        rows[i]["height"], rows[i]["weight"] = mid(group)
    return rows


# -------------------------------------------------------------------- gates ----
def test_bands_cover_every_pick_once_and_end_undrafted():
    assert [label for label, _, _ in shape.BANDS] == ["1-8", "9-32", "33-64", "65-128", "129-256", "undrafted"]
    assert [shape.band_of(p) for p in (1, 8, 9, 32, 33, 64, 65, 128, 129, 256)] == [
        "1-8", "1-8", "9-32", "9-32", "33-64", "33-64", "65-128", "65-128", "129-256", "129-256"]
    assert shape.band_of(257) == "undrafted"
    assert shape.band_of(None) == "undrafted"
    assert shape.band_of(0) == "undrafted"


def test_expected_level_is_derived_from_the_prior_pick_curve():
    # Not copied: the first and last anchors and the flat tail come straight from PRIOR_PICK_OVR.
    assert shape._prior_at(1) == PRIOR_PICK_OVR[0][1]
    assert shape._prior_at(235) == PRIOR_PICK_OVR[-1][1]
    assert shape._prior_at(shape.DRAFT_PICKS) == PRIOR_PICK_OVR[-1][1]
    # Each band's level is the mean of the interpolated prior over its picks.
    for label, lo, hi in shape.BANDS[:5]:
        expected = sum(shape._prior_at(p) for p in range(lo, hi + 1)) / (hi - lo + 1)
        assert shape.EXPECTED["level"][label] == pytest.approx(expected, abs=1e-3)
    levels = [shape.EXPECTED["level"][label] for label, _, _ in shape.BANDS]
    assert levels == sorted(levels, reverse=True)
    assert shape.EXPECTED["level"]["undrafted"] == pytest.approx(shape._prior_at(shape.DRAFT_PICKS)
                                                                - shape.UNDRAFTED_GAP)


def test_a_class_on_the_curve_passes_the_six_shape_gates():
    sections = shape.compare(on_curve_rows(), weights=WEIGHTS)
    assert set(sections) == set(shape.SECTION_NAMES)
    for name in SIX:
        assert sections[name]["pass"], (name, [e for e in sections[name]["entries"] if not e["pass"]])
    # The fixture is a one-position class, so composition is reported and fails on purpose.
    assert sections["composition"]["class_size"] == len(on_curve_rows())
    assert not shape.verdict(sections)


def test_a_class_six_points_high_fails_the_level_gate_and_keeps_the_spread():
    rows = on_curve_rows()
    for r in rows:
        r["ovr"] += 6
        r["ratings"] = {"Speed": round(r["ovr"])}
    sections = shape.compare(rows, weights=WEIGHTS)
    assert not sections["level"]["pass"]
    assert all(not e["pass"] for e in sections["level"]["entries"])
    assert sections["spread"]["pass"]
    assert sections["spread"]["entries"][0]["direction"] is None


def test_a_flat_class_fails_the_spread_as_flat():
    rows = on_curve_rows()
    for r in rows:
        r["ovr"] = shape.EXPECTED["level"][shape.band_of(r["pick"])]
        r["ratings"] = {"Speed": round(r["ovr"])}
    sections = shape.compare(rows, weights=WEIGHTS)
    assert sections["level"]["pass"]                     # every band's mean is exactly right
    assert not sections["spread"]["pass"]                # but the class has no spread at all
    assert sections["spread"]["entries"][0]["direction"] == "flat"


def test_a_dev_share_above_target_fails():
    rows = on_curve_rows()
    for r in rows:
        r["dev_trait"] = "Star"
    sections = shape.compare(rows, weights=WEIGHTS)
    dev = sections["dev"]
    assert not dev["pass"]
    star = next(e for e in dev["entries"] if e["gate"] == "Star")
    assert star["actual"] == 1.0
    assert not star["pass"]


def test_dev_unknown_rows_are_counted_not_called_normal():
    rows = on_curve_rows()
    for r in rows[:20]:
        r["dev_trait"] = None
    dev = shape.compare(rows, weights=WEIGHTS)["dev"]
    assert dev["unknown"] == 20
    assert dev["rated_rows"] == len(rows) - 20


def test_a_row_whose_predict_ovr_differs_by_two_fails_self_consistency():
    rows = on_curve_rows()
    bad = rows[5]
    bad["ovr"] += 5
    sections = shape.compare(rows, weights=WEIGHTS)
    sc = sections["self_consistency"]
    assert not sc["pass"]
    assert sc["entries"][0]["n"] == len(rows)
    assert [f["name"] for f in sc["entries"][0]["failures"]] == [bad["name"]]
    assert sc["entries"][0]["failures"][0]["delta"] > shape.SELF_CONSISTENCY_TOLERANCE


def test_rows_without_ratings_are_skipped_with_a_count():
    rows = on_curve_rows()
    for r in rows[:7]:
        r["ratings"] = None
    sc = shape.compare(rows, weights=WEIGHTS)["self_consistency"]
    assert sc["pass"]
    assert sc["skipped_no_ratings"] == 7
    assert sc["entries"][0]["n"] == len(rows) - 7


def test_no_weights_document_skips_self_consistency():
    sections = shape.compare(on_curve_rows(), weights={})
    assert sections["self_consistency"]["pass"]
    assert sections["self_consistency"]["skipped"]


def test_every_entry_carries_actual_expected_tolerance_and_a_verdict():
    sections = shape.compare(on_curve_rows(), weights=WEIGHTS)
    for name, section in sections.items():
        assert isinstance(section["pass"], bool)
        for entry in section["entries"]:
            assert {"actual", "expected", "tolerance", "pass"} <= set(entry), (name, entry)


# ---------------------------------------------------------------- the CLI ----
def write_rows_json(tmp_path, rows):
    path = tmp_path / "class.json"
    path.write_text(json.dumps([{k: v for k, v in r.items()} for r in rows]))
    return path


def sqlite_class(tmp_path, rows, season=DRAFT_SEASON):
    """The same class in a sqlite fixture with the real tables and column names: draft_prospects (pick, position,
    OVR, height, weight, age), players, player_seasons (dev trait, joined on season = draft_season) and
    scout_prospect_ratings (ratings)."""
    from engines.scouting_value import prospect_key
    path = tmp_path / "class.db"
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE players (id INTEGER PRIMARY KEY, madden_pgid INTEGER);
        CREATE TABLE player_seasons (id INTEGER PRIMARY KEY, player_id INT, season INT, dev_trait TEXT,
                                     UNIQUE (player_id, season));
        CREATE TABLE draft_prospects (id INTEGER PRIMARY KEY, draft_season INT, projected_pick INT,
                                      full_name TEXT, position TEXT, ovr REAL, height_in INT, weight INT,
                                      age INT, player_id INT);
        CREATE TABLE scout_prospect_ratings (draft_season INT, prospect_key TEXT, pgid INTEGER, ratings TEXT);
    """)
    for i, r in enumerate(rows):
        conn.execute("INSERT INTO players (id, madden_pgid) VALUES (?, ?)", (i + 1, 9000 + i))
        conn.execute("INSERT INTO player_seasons (player_id, season, dev_trait) VALUES (?, ?, ?)",
                     (i + 1, season, r["dev_trait"]))
        conn.execute("INSERT INTO draft_prospects (id, draft_season, projected_pick, full_name, position, ovr, "
                     "height_in, weight, age, player_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                     (i + 1, season, r["pick"], r["name"], r["position"], r["ovr"], r["height"], r["weight"],
                      r["age"], i + 1))
        if r.get("ratings"):
            conn.execute("INSERT INTO scout_prospect_ratings (draft_season, prospect_key, pgid, ratings) "
                         "VALUES (?, ?, ?, ?)",
                         (season, prospect_key(season, r["name"], r["position"]), 9000 + i, json.dumps(r["ratings"])))
    conn.commit()
    return path


def test_cli_rows_and_database_fixture_report_the_same_sections(tmp_path, capsys):
    rows = on_curve_rows()
    path = write_rows_json(tmp_path, rows)
    assert fit.main(["--rows", str(path), "--json"], weights=WEIGHTS) == 0
    from_rows = json.loads(capsys.readouterr().out)

    db = sqlite_class(tmp_path, rows)
    conn = sqlite3.connect(db)
    try:
        assert fit.main(["--draft-season", str(DRAFT_SEASON), "--json"],
                        connect=lambda dsn: sqlite3.connect(db), weights=WEIGHTS) == 0
    finally:
        conn.close()
    from_db = json.loads(capsys.readouterr().out)

    assert from_rows["sections"] == from_db["sections"]
    assert from_rows["verdict"] == from_db["verdict"] is False      # one-position fixture: composition fails
    assert from_rows["row_count"] == from_db["row_count"] == len(rows)


def test_cli_json_shape(tmp_path, capsys):
    path = write_rows_json(tmp_path, on_curve_rows())
    assert fit.main(["--rows", str(path), "--json"], weights=WEIGHTS) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["verdict"] is False      # one-position fixture: composition fails by construction
    assert set(doc["sections"]) == set(shape.SECTION_NAMES)
    assert set(doc["verdicts"]) == set(shape.SECTION_NAMES)
    assert doc["expected"]["level"] == shape.EXPECTED["level"]
    assert all(isinstance(v, bool) for v in doc["verdicts"].values())


def test_cli_prints_the_tables_and_one_verdict_line_per_gate(tmp_path, capsys):
    path = write_rows_json(tmp_path, on_curve_rows())
    assert fit.main(["--rows", str(path)], weights=WEIGHTS) == 0
    out = capsys.readouterr().out
    assert f"{len(on_curve_rows())} rows" in out
    # The fixture is one position, so composition fails and the class verdict is FAIL by construction; every gate
    # still prints a line.
    assert "VERDICT FAIL" in out
    for name in shape.SECTION_NAMES:
        assert f"GATE {name}" in out


def test_cli_help_needs_no_database(capsys):
    with pytest.raises(SystemExit) as exc:
        fit.main(["--help"])
    assert exc.value.code == 0
    assert "--draft-season" in capsys.readouterr().out


# -------------------------------------------------------------- composition ----
def test_composition_is_a_gate_with_the_expected_shares():
    assert "composition" in shape.SECTION_NAMES
    rows = composition_rows()
    sections = shape.compare(rows, weights=WEIGHTS)
    comp = sections["composition"]
    assert comp["class_size"] == len(rows)
    assert comp["pass"], [e for e in comp["entries"] if not e["pass"]]
    assert {e["gate"] for e in comp["entries"]} == set(shape.EXPECTED_COMPOSITION)


def test_a_class_with_too_many_cornerbacks_fails_composition():
    rows = on_curve_rows()
    # Re-label 40 receivers as corners, keeping the class size.
    moved = 0
    for row in rows:
        if moved == 40:
            break
        if row["position"] == "WR":
            row["position"], row["height"], row["weight"] = "CB", *mid("CB")
            row["ratings"] = {}
            moved += 1
    sections = shape.compare(rows, weights=WEIGHTS)
    comp = sections["composition"]
    entry = next(e for e in comp["entries"] if e["gate"] == "CB")
    assert not entry["pass"]
    assert entry["actual"] > entry["expected"]
    assert not comp["pass"]


def test_a_named_group_with_no_rows_fails_and_an_unnamed_group_never_does():
    # WR is a big share, so a class with none of them is a real composition failure (LS's 0.4% share is smaller
    # than the tolerance and could not fail this way).
    rows = [r for r in composition_rows() if r["position"] != "WR"]
    sections = shape.compare(rows, weights=WEIGHTS)
    comp = sections["composition"]
    missing = next(e for e in comp["entries"] if e["gate"] == "WR")
    assert missing["n"] == 0 and missing["actual"] == 0 and not missing["pass"]

    for row in rows:
        row["position"] = "UNICORN"          # a group the table does not name
    comp = shape.compare(rows, weights=WEIGHTS)["composition"]
    unicorn = next(e for e in comp["entries"] if e["gate"] == "UNICORN")
    assert unicorn["pass"] and unicorn["expected"] is None
    assert unicorn.get("note") == "no expected share"
