"""Combine position tryouts: the save edit, the combine stage hook and the CLI
(pipeline/save_tryouts.py, pipeline/league_office.py, tools/position_tryouts.py; POSITION_TRYOUTS_PLAN U3).

Offline: the sqlite scouting fixture of tests/test_scouting_tryouts.py and the league office's FakeDeps/FakeCursor;
the writer and reader are injected, so no live database and no real save file are ever touched.
"""
import copy
import json
from types import SimpleNamespace

import pytest

from pipeline import league_office as lo
from pipeline import save_tryouts
from pipeline import scouting_tryouts as st
from tests import test_league_office as tlo
from tests import test_scouting_tryouts as sts
from tools import position_tryouts as tool

DRAFT_SEASON = sts.DRAFT_SEASON
STEP = sts.STEP
WEIGHTS = sts.WEIGHTS
EXPECTED_NAMES = sts.EXPECTED_NAMES


def fake_weights(monkeypatch):
    """make scouting_tryouts.plan load the test archetype document instead of the real weights file."""
    monkeypatch.setattr(st.ovr_weights, "load_weights", lambda path=None: WEIGHTS)


def fake_plan_from_db(conn, cur):
    p = st.plan(cur, DRAFT_SEASON, weights=WEIGHTS)
    return p


def fake_snapshot_from_edits(edits_doc):
    """A pc_save_reader-shaped snapshot whose players carry what the edits wrote."""
    players = []
    for edit in edits_doc["players"]:
        s = edit["set"]
        players.append({"pgid": edit["pgid"], "position": s["Position"], "archetype": s["PlayerType"]})
    return {"players": players}


# ------------------------------------------------------------------ edits_for ---
def test_edits_for_builds_position_and_playertype_from_rows():
    conn, cur = sts.make_db()
    p = fake_plan_from_db(conn, cur)
    assert [c["name"] for c in p["candidates"]] == EXPECTED_NAMES
    edits = save_tryouts.edits_for(p["candidates"], weights=WEIGHTS, rows=p["rows"])
    assert edits.refused == []
    assert len(edits) == 3
    by_name = {c["name"]: c for c in p["candidates"]}
    for edit in edits:
        assert set(edit) == {"pgid", "set"}
        assert set(edit["set"]) == {"Position", "PlayerType"}
        cand = next(c for c in p["candidates"] if c["pgid"] == edit["pgid"])
        assert edit["set"]["Position"] == cand["to_position"]
        assert edit["set"]["PlayerType"] in WEIGHTS["slots"][cand["to_position"]]
    a = next(e for e in edits if e["pgid"] == by_name["Corner A"]["pgid"])
    assert a["set"] == {"Position": "FS", "PlayerType": "FS_Any"}
    h = next(e for e in edits if e["pgid"] == by_name["Corner H"]["pgid"])
    assert h["set"] == {"Position": "SS", "PlayerType": "SS_Any"}


def test_edits_for_refuses_an_illegal_archetype_and_reports_it():
    moves = [
        {"pgid": 9001, "name": "Legal", "to_position": "SS", "ratings": {"Tackle": 85}},
        {"pgid": 9002, "name": "Illegal slot", "to_position": "SS", "player_type": "FS_Any",
         "ratings": {"Tackle": 85}},
        {"pgid": 9003, "name": "Not a position archetype", "to_position": "FS", "archetype": "Man To Man",
         "ratings": {"ZoneCoverage": 78}},
        {"pgid": 9004, "name": "No ratings", "to_position": "SS"},
    ]
    lines = []
    refused = []
    edits = save_tryouts.edits_for(moves, weights=WEIGHTS, refused=refused, log_fn=lines.append)
    assert [e["pgid"] for e in edits] == [9001]
    assert edits[0]["set"] == {"Position": "SS", "PlayerType": "SS_Any"}
    assert edits.refused is refused
    assert [r["pgid"] for r in refused] == [9002, 9003, 9004]
    assert "not a legal slot for SS" in refused[0]["reason"]
    assert refused[0]["archetype"] == "FS_Any"
    assert "no Madden archetype" in refused[1]["reason"]
    assert "no ratings" in refused[2]["reason"]
    assert len(lines) == 3 and all("refused" in line for line in lines)


def test_edits_for_refuses_a_position_with_no_legal_slots():
    weights = {"slots": {"SS": [None]}, "archetypes": {}}
    edits = save_tryouts.edits_for(
        [{"pgid": 1, "name": "X", "to_position": "SS", "player_type": "SS_Any", "ratings": {"Tackle": 80}}],
        weights=weights, log_fn=lambda *_: None)
    assert edits == [] and len(edits.refused) == 1
    assert "no legal archetype slots" in edits.refused[0]["reason"]


# --------------------------------------------------------------------- apply ---
def _moves_from_db():
    conn, cur = sts.make_db()
    p = st.plan(cur, DRAFT_SEASON, weights=WEIGHTS)
    return p["candidates"], p["rows"]


def test_apply_writes_a_new_file_and_reads_both_fields_back(tmp_path):
    moves, rows = _moves_from_db()
    save = tmp_path / "CAREER-TEST"
    save.write_bytes(b"ORIGINAL SAVE")
    out = tmp_path / "CAREER-TEST-OUT"
    seen = {}

    def writer(save_path, edits_doc, out_path):
        seen.update(save_path=save_path, edits_doc=edits_doc, out_path=out_path)
        assert out_path != save_path
        with open(out_path, "wb") as fh:
            fh.write(b"WRITTEN COPY")

    def reader(path):
        assert path == str(out)
        return fake_snapshot_from_edits(seen["edits_doc"])

    res = save_tryouts.apply(str(save), moves, str(out), weights=WEIGHTS, rows=rows, writer=writer, reader=reader)
    assert res == {"written": 3, "verified": True, "mismatches": [], "out_path": str(out)}
    assert save.read_bytes() == b"ORIGINAL SAVE"                 # never writes the input save
    assert seen["save_path"] == str(save) and seen["out_path"] == str(out)
    assert len(seen["edits_doc"]["players"]) == 3
    for edit in seen["edits_doc"]["players"]:
        assert set(edit["set"]) == {"Position", "PlayerType"}


def test_apply_default_out_path_is_not_the_input_and_out_may_not_be_the_input(tmp_path):
    moves, rows = _moves_from_db()
    save = tmp_path / "CAREER-TEST"
    save.write_bytes(b"ORIGINAL SAVE")
    seen = {}

    def writer(save_path, edits_doc, out_path):
        seen["out_path"] = out_path
        seen["edits_doc"] = edits_doc

    res = save_tryouts.apply(str(save), moves, weights=WEIGHTS, rows=rows, writer=writer,
                             reader=lambda path: fake_snapshot_from_edits(seen["edits_doc"]))
    assert seen["out_path"] == str(save) + ".tryouts"
    assert res == {"written": 3, "verified": True, "mismatches": [], "out_path": str(save) + ".tryouts"}
    assert save.read_bytes() == b"ORIGINAL SAVE"
    with pytest.raises(ValueError, match="never written"):
        save_tryouts.apply(str(save), moves, str(save), weights=WEIGHTS, rows=rows)


def test_apply_reports_mismatches_on_read_back(tmp_path):
    moves, rows = _moves_from_db()
    save = tmp_path / "CAREER-TEST"
    save.write_bytes(b"ORIGINAL SAVE")
    out = tmp_path / "OUT"
    written = []

    def writer(save_path, edits_doc, out_path):
        written.append(edits_doc)
        with open(out_path, "wb") as fh:
            fh.write(b"x")

    def reader(path):
        snap = fake_snapshot_from_edits(written[-1])
        snap["players"][0]["archetype"] = "SS_Any"               # changed from the written FS_Any
        snap["players"][1]["position"] = "CB"
        return snap

    res = save_tryouts.apply(str(save), moves, str(out), weights=WEIGHTS, rows=rows, writer=writer, reader=reader)
    assert res["written"] == 3 and res["verified"] is False
    assert any("PlayerType" in m and "wrote FS_Any" in m for m in res["mismatches"])
    assert any("Position" in m and "wrote SS, read CB" in m for m in res["mismatches"])


def test_apply_with_no_writable_moves_writes_nothing(tmp_path):
    save = tmp_path / "CAREER-TEST"
    save.write_bytes(b"ORIGINAL SAVE")
    calls = []
    moves = [{"pgid": 1, "name": "Bad", "to_position": "SS", "player_type": "FS_Any", "ratings": {"Tackle": 80}}]
    res = save_tryouts.apply(str(save), moves, str(tmp_path / "OUT"), weights=WEIGHTS,
                             writer=lambda *a: calls.append(a), reader=lambda *a: pytest.fail("read-back called"),
                             log_fn=lambda *_: None)
    assert res == {"written": 0, "verified": True, "mismatches": [], "out_path": None}
    assert calls == []


def test_default_writer_and_reader_use_list_argv_not_a_shell(tmp_path, monkeypatch):
    moves, rows = _moves_from_db()
    save = tmp_path / "CAREER-TEST"
    save.write_bytes(b"ORIGINAL SAVE")
    out = tmp_path / "OUT"
    calls = []
    holder = {}

    def fake_run(argv, **kwargs):
        assert isinstance(argv, list) and argv[0] == "node"
        assert "shell" not in kwargs
        calls.append(argv)
        if argv[1] == save_tryouts.WRITER:
            with open(argv[3]) as fh:
                doc = json.load(fh)
            holder["snap"] = fake_snapshot_from_edits(doc)
            return SimpleNamespace(returncode=0, stdout="", stderr="ok")
        assert argv[1] == save_tryouts.READER and argv[2] == str(out)
        return SimpleNamespace(returncode=0, stdout=json.dumps(holder["snap"]), stderr="")

    monkeypatch.setattr(save_tryouts.subprocess, "run", fake_run)
    res = save_tryouts.apply(str(save), moves, str(out), weights=WEIGHTS, rows=rows)
    assert res["verified"] is True and res["written"] == 3
    assert calls[0][:3] == ["node", save_tryouts.WRITER, str(save)]
    assert calls[0][4:] == ["--out", str(out)]
    assert calls[1] == ["node", save_tryouts.READER, str(out)]


def test_read_back_alone_confirms_both_fields():
    moves, rows = _moves_from_db()
    snapshot = {"players": [
        {"pgid": 9000, "position": "FS", "archetype": "FS_Any"},
        {"pgid": 9007, "position": "SS", "archetype": "SS_Any"},
        {"pgid": 9008, "position": "SS", "archetype": "SS_Any"},
    ]}
    res = save_tryouts.read_back("any-save", moves, weights=WEIGHTS, rows=rows, reader=lambda p: snapshot)
    assert res == {"verified": True, "mismatches": []}
    snapshot["players"][1]["archetype"] = "FS_Any"
    res = save_tryouts.read_back("any-save", moves, weights=WEIGHTS, rows=rows, reader=lambda p: snapshot)
    assert res["verified"] is False and res["mismatches"] == ["pgid 9007 PlayerType: wrote SS_Any, read FS_Any"]


# ----------------------------------------------------------------------- tool ---
def test_tool_plan_is_read_only_and_prints_candidates(capsys):
    conn, cur = sts.make_db()
    before = sts.snapshot(conn)
    rc = tool.main(["plan", "--draft-season", str(DRAFT_SEASON)], connect=lambda dsn: conn, weights=WEIGHTS)
    assert rc == 0
    out = capsys.readouterr().out
    assert sts.snapshot(conn) == before
    for name in EXPECTED_NAMES:
        assert name in out
    assert "composition:" in out and "CB" in out and "S" in out
    assert "thresholds (CB, n=12)" in out


def test_tool_plan_json_shape(capsys):
    conn, cur = sts.make_db()
    rc = tool.main(["plan", "--draft-season", str(DRAFT_SEASON), "--json"], connect=lambda dsn: conn, weights=WEIGHTS)
    assert rc == 0
    got = json.loads(capsys.readouterr().out)
    assert got["draft_season"] == DRAFT_SEASON and got["step"] == STEP
    assert [c["name"] for c in got["candidates"]] == EXPECTED_NAMES
    assert got["before"]["CB"] == pytest.approx(12 / 18) and got["after"]["S"] == pytest.approx(9 / 18)
    assert got["thresholds"]["n"] == 12


def test_tool_apply_dry_run_writes_nothing(tmp_path, capsys):
    conn, cur = sts.make_db()
    before = sts.snapshot(conn)
    save = tmp_path / "CAREER-TEST"
    save.write_bytes(b"ORIGINAL SAVE")
    rc = tool.main(["apply", "--draft-season", str(DRAFT_SEASON), "--db", "scratch", "--dry-run",
                    "--save", str(save)],
                   connect=lambda dsn: conn, weights=WEIGHTS,
                   writer=lambda *a: pytest.fail("writer called on dry run"),
                   reader=lambda *a: pytest.fail("reader called on dry run"))
    assert rc == 0
    assert sts.snapshot(conn) == before
    assert save.read_bytes() == b"ORIGINAL SAVE" and not (tmp_path / "CAREER-TEST.tryouts").exists()
    out = capsys.readouterr().out
    assert "Corner A" in out and "no combine tryouts" not in out
    assert "recorded:" not in out


def test_tool_apply_dry_run_json_marks_dry_run(capsys):
    conn, cur = sts.make_db()
    before = sts.snapshot(conn)
    rc = tool.main(["apply", "--draft-season", str(DRAFT_SEASON), "--db", "scratch", "--dry-run", "--json"],
                   connect=lambda dsn: conn, weights=WEIGHTS)
    assert rc == 0
    got = json.loads(capsys.readouterr().out)
    assert got["dry_run"] is True and len(got["candidates"]) == 3
    assert sts.snapshot(conn) == before


def test_tool_apply_records_events_and_report_reads_them_back(tmp_path, capsys):
    conn, cur = sts.make_db()
    rc = tool.main(["apply", "--draft-season", str(DRAFT_SEASON), "--db", "scratch", "--db-only"],
                   connect=lambda dsn: conn, weights=WEIGHTS)
    assert rc == 0
    assert len(sts.events(cur)) == 3
    assert "recorded: 3 tryout event(s)" in capsys.readouterr().out

    rc = tool.main(["report", "--draft-season", str(DRAFT_SEASON), "--json"], connect=lambda dsn: conn)
    assert rc == 0
    got = json.loads(capsys.readouterr().out)
    assert len(got) == 3
    for ev in got:
        assert ev["payload"]["from_position"] == "CB"
        assert ev["payload"]["to_position"] in ("SS", "FS")
        assert ev["step"] == STEP

    # a second apply writes nothing (the class's tryout events are the guard)
    before = sts.snapshot(conn)
    rc = tool.main(["apply", "--draft-season", str(DRAFT_SEASON), "--db", "scratch", "--db-only"],
                   connect=lambda dsn: conn, weights=WEIGHTS)
    assert rc == 0
    assert sts.snapshot(conn) == before


def test_tool_report_with_no_events_prints_no_combine_tryouts(capsys):
    conn, cur = sts.make_db()
    rc = tool.main(["report", "--draft-season", str(DRAFT_SEASON)], connect=lambda dsn: conn)
    assert rc == 0
    assert "no combine tryouts" in capsys.readouterr().out


def test_tool_apply_with_save_injects_writer_and_reader(tmp_path, capsys):
    conn, cur = sts.make_db()
    save = tmp_path / "CAREER-TEST"
    save.write_bytes(b"ORIGINAL SAVE")
    out = tmp_path / "CAREER-TEST-OUT"
    docs = []

    def writer(save_path, edits_doc, out_path):
        assert save_path == str(save) and out_path == str(out)
        docs.append(edits_doc)

    def reader(path):
        assert path == str(out)
        return fake_snapshot_from_edits(docs[-1])

    rc = tool.main(["apply", "--draft-season", str(DRAFT_SEASON), "--db", "scratch", "--save", str(save),
                    "--out", str(out), "--json"],
                   connect=lambda dsn: conn, weights=WEIGHTS, writer=writer, reader=reader)
    assert rc == 0
    got = json.loads(capsys.readouterr().out)
    assert got["record"]["written"] == 3
    assert got["save"] == {"written": 3, "verified": True, "mismatches": [], "out_path": str(out)}
    assert save.read_bytes() == b"ORIGINAL SAVE"
    assert len(sts.events(cur)) == 3


def test_tool_help_exits_zero_without_a_database(capsys):
    with pytest.raises(SystemExit) as exc:
        tool.main(["--help"], connect=lambda dsn: pytest.fail("a database must not be opened for --help"))
    assert exc.value.code == 0
    assert "position_tryouts" in capsys.readouterr().out


# -------------------------------------------------------------- combine stage ---
def test_combine_stage_calls_the_tryout_step_once(monkeypatch):
    fake_weights(monkeypatch)
    snap = tlo.snapshot("OffSeason", "OffSeason", 5, 4)
    deps = tlo.FakeDeps(snap)
    plan_calls, record_calls = [], []
    candidate = {"name": "Corner A", "prospect_key": "k-a", "pgid": 1, "from_position": "CB",
                 "to_position": "FS", "ovr_before": 54, "ovr_after": 78, "reason": "speed"}
    rows = [{"pgid": 1, "prospect_key": "k-a", "name": "Corner A", "position": "CB",
             "ratings": {"Speed": 84, "ManCoverage": 76, "ZoneCoverage": 78, "Tackle": 70}}]

    def fake_plan(cur, draft_season):
        plan_calls.append(draft_season)
        return {"step": STEP, "rows": rows, "candidates": [candidate], "before": {}, "after": {}}

    def fake_record(cur, draft_season, step, candidates, *, apply=False, log=print, player_types=None):
        record_calls.append((draft_season, step, list(candidates), apply))
        log("combine tryout: Corner A CB -> FS (OVR 54 -> 78, team 20)")
        return {"written": 1, "skipped_existing": 0, "moved": 1, "step": step}

    monkeypatch.setattr(st, "plan", fake_plan)
    monkeypatch.setattr(st, "record", fake_record)
    p = lo.plan_stage(tlo.FakeCursor(), snap, "COMBINE", "seed", deps=deps, wave=3,
                      state=copy.deepcopy(tlo.STATE), source_fingerprint=tlo.FP)
    assert plan_calls == [tlo.SEASON + 1]
    assert record_calls == [(tlo.SEASON + 1, STEP, [candidate], True)]
    assert p["errors"] == []
    assert p["summary"]["combine_tryouts"] == {
        "draft_season": tlo.SEASON + 1, "candidates": 1, "written": 1, "moved": 1, "step": STEP,
        "save_edits": 1, "refused": []}
    assert {e["pgid"]: e["set"] for e in p["edits"]["players"]} == {
        1: {"Position": "FS", "PlayerType": "FS_Any"}}


def test_other_stages_do_not_run_the_tryout_step(monkeypatch):
    calls = []
    monkeypatch.setattr(st, "plan", lambda *a, **k: calls.append("plan"))
    monkeypatch.setattr(st, "record", lambda *a, **k: calls.append("record"))
    for stage, args in (("PRO_DAY", ("OffSeason", "OffSeason", 7, 6)),
                        ("FREE_AGENCY", ("OffSeason", "OffSeason", 2, 1))):
        snap = tlo.snapshot(*args)
        p = lo.plan_stage(tlo.FakeCursor(), snap, stage, "seed", deps=tlo.FakeDeps(snap),
                          state=copy.deepcopy(tlo.STATE), source_fingerprint=tlo.FP)
        assert "combine_tryouts" not in p["summary"]
    assert calls == []


def test_combine_stage_dry_run_forwards_dry_run_and_direct_step_writes_nothing(monkeypatch):
    snap = tlo.snapshot("OffSeason", "OffSeason", 5, 4)
    deps = tlo.FakeDeps(snap)
    seen = []
    real_step = lo.step_combine_tryouts
    monkeypatch.setattr(lo, "step_combine_tryouts", lambda plan, cur, dry_run=False: seen.append(dry_run))
    lo.plan_stage(tlo.FakeCursor(), snap, "COMBINE", "seed", deps=deps, wave=3,
                  state=copy.deepcopy(tlo.STATE), source_fingerprint=tlo.FP, dry_run=True)
    lo.plan_stage(tlo.FakeCursor(), snap, "COMBINE", "seed", deps=deps, wave=3,
                  state=copy.deepcopy(tlo.STATE), source_fingerprint=tlo.FP)
    assert seen == [True, False]

    # the real step on the sqlite class: dry run plans and writes nothing
    fake_weights(monkeypatch)
    conn, cur = sts.make_db()
    before = sts.snapshot(conn)
    plan = SimpleNamespace(season=DRAFT_SEASON - 1, db={})
    rep = real_step(plan, cur, dry_run=True)
    assert rep["candidates"] == 3 and rep["written"] == 0 and rep["dry_run"] is True
    assert sts.snapshot(conn) == before and sts.events(cur) == []
    assert getattr(plan, "edits", {}) == {}


def test_real_combine_step_records_tryouts_and_is_idempotent(monkeypatch, caplog):
    fake_weights(monkeypatch)
    conn, cur = sts.make_db()
    before = sts.snapshot(conn)
    plan = SimpleNamespace(season=DRAFT_SEASON - 1, db={})
    with caplog.at_level("INFO", logger="league_office"):
        rep = lo.step_combine_tryouts(plan, cur)
    assert rep == {"draft_season": DRAFT_SEASON, "candidates": 3, "written": 3, "moved": 3, "step": STEP,
                   "save_edits": 3, "refused": []}
    assert plan.db["combine_tryouts"] == rep
    assert len(sts.events(cur)) == 3
    tryout_lines = [r for r in caplog.records if r.getMessage().startswith("combine tryout:")]
    assert len(tryout_lines) == 3
    # the stage's own writers edit carries Position and PlayerType for every moved prospect, keyed by pgid
    assert plan.edits == {
        9000: {"set": {"Position": "FS", "PlayerType": "FS_Any"}, "contract": None},
        9007: {"set": {"Position": "SS", "PlayerType": "SS_Any"}, "contract": None},
        9008: {"set": {"Position": "SS", "PlayerType": "SS_Any"}, "contract": None},
    }

    after = sts.snapshot(conn)
    calls = []
    monkeypatch.setattr(st, "plan", lambda *a, **k: calls.append("plan"))
    monkeypatch.setattr(st, "record", lambda *a, **k: calls.append("record"))
    caplog.clear()
    plan2 = SimpleNamespace(season=DRAFT_SEASON - 1, db={})
    with caplog.at_level("INFO", logger="league_office"):
        rep2 = lo.step_combine_tryouts(plan2, cur)
    assert rep2["skipped_existing"] is True and rep2["written"] == 0
    assert calls == [] and sts.snapshot(conn) == after
    assert any("already" in r.getMessage() for r in caplog.records)
    assert before != after
    assert getattr(plan2, "edits", {}) == {}


def test_combine_step_with_no_candidates_logs_and_writes_nothing(monkeypatch, caplog):
    fake_weights(monkeypatch)
    rows = []
    for i in range(6):
        ratings = {"Speed": 90 + i, "ManCoverage": 70, "ZoneCoverage": 72, "Tackle": 72}
        rows.append((f"Fast Corner {chr(65 + i)}", "CB", i + 1, 178, 22, 70, ratings, 7000 + i))
    conn, cur = sts.make_db(rows=rows)
    before = sts.snapshot(conn)
    calls = []
    monkeypatch.setattr(st, "record", lambda *a, **k: calls.append("record"))
    plan = SimpleNamespace(season=DRAFT_SEASON - 1, db={})
    with caplog.at_level("INFO", logger="league_office"):
        rep = lo.step_combine_tryouts(plan, cur)
    assert rep == {"draft_season": DRAFT_SEASON, "candidates": 0, "written": 0}
    assert calls == [] and sts.snapshot(conn) == before and sts.events(cur) == []
    assert any("no combine tryouts" in r.getMessage() for r in caplog.records)
    assert getattr(plan, "edits", {}) == {}


def test_combine_step_skips_a_class_with_existing_events_through_plan_stage(monkeypatch):
    class ExistingCursor(tlo.FakeCursor):
        def __init__(self):
            super().__init__()
            self._scout = False

        def execute(self, sql, args=None):
            super().execute(sql, args)
            self._scout = " ".join(sql.split())

        def fetchall(self):
            sql = self._scout
            self._scout = ""
            if "SELECT prospect_key, step, seq, team_id, payload, headline, blurb, impact" in sql:
                return [("k-a", STEP, 0, None, json.dumps({"from_position": "CB", "to_position": "FS"}),
                         "headline", "blurb", None)]
            if "SELECT prospect_key, payload FROM scout_events" in sql:
                return [("k-a", json.dumps({"from_position": "CB", "to_position": "FS"}))]
            return []

    snap = tlo.snapshot("OffSeason", "OffSeason", 5, 4)
    deps = tlo.FakeDeps(snap)
    calls = []
    monkeypatch.setattr(st, "plan", lambda *a, **k: calls.append("plan"))
    monkeypatch.setattr(st, "record", lambda *a, **k: calls.append("record"))
    p = lo.plan_stage(ExistingCursor(), snap, "COMBINE", "seed", deps=deps, wave=3,
                      state=copy.deepcopy(tlo.STATE), source_fingerprint=tlo.FP)
    assert calls == []
    summary = p["summary"]["combine_tryouts"]
    assert summary["draft_season"] == tlo.SEASON + 1 and summary["written"] == 0
    assert summary["skipped_existing"] is True
    assert p["errors"] == []


def test_writable_edits_yields_only_written_edits_without_refused():
    edits = save_tryouts.edits_for(
        [{"pgid": 1, "name": "OK", "to_position": "SS", "player_type": "SS_Any", "ratings": {"Tackle": 80}},
         {"pgid": 2, "name": "Bad", "to_position": "SS", "player_type": "FS_Any", "ratings": {"Tackle": 80}}],
        weights=WEIGHTS, log_fn=lambda *_: None)
    assert len(edits.refused) == 1
    assert list(save_tryouts.writable_edits(edits)) == [(1, {"Position": "SS", "PlayerType": "SS_Any"})]


def test_combine_stage_writer_document_carries_position_and_playertype_for_every_moved_prospect(monkeypatch):
    fake_weights(monkeypatch)
    conn, cur = sts.make_db()
    class_plan = st.plan(cur, DRAFT_SEASON, weights=WEIGHTS)
    moved = class_plan["candidates"]
    players = [tlo.player(c["pgid"], 32, status="Draft", pos="CB", age=22, years_pro=0,
                          first="Corner", last=c["name"].split()[-1]) for c in moved]
    snap = tlo.snapshot("OffSeason", "OffSeason", 5, 4, players=players)
    deps = tlo.FakeDeps(snap)
    monkeypatch.setattr(st, "plan", lambda cur, draft_season: class_plan)
    monkeypatch.setattr(st, "record", lambda cur, draft_season, step, candidates, *, apply=False, log=print,
                        player_types=None:
                        {"written": len(candidates), "skipped_existing": 0, "moved": len(candidates), "step": step})
    p = lo.plan_stage(tlo.FakeCursor(), snap, "COMBINE", "seed", deps=deps, wave=3,
                      state=copy.deepcopy(tlo.STATE), source_fingerprint=tlo.FP)
    assert p["errors"] == []
    by_pgid = {e["pgid"]: e["set"] for e in p["edits"]["players"]}
    assert set(by_pgid) == {9000, 9007, 9008}
    assert by_pgid[9000] == {"Position": "FS", "PlayerType": "FS_Any"}
    assert by_pgid[9007] == {"Position": "SS", "PlayerType": "SS_Any"}
    assert by_pgid[9008] == {"Position": "SS", "PlayerType": "SS_Any"}
    assert p["summary"]["combine_tryouts"]["save_edits"] == 3
    assert p["summary"]["combine_tryouts"]["refused"] == []


def test_combine_step_with_existing_events_adds_no_edits(monkeypatch):
    fake_weights(monkeypatch)
    conn, cur = sts.make_db()
    p = st.plan(cur, DRAFT_SEASON, weights=WEIGHTS)
    st.record(cur, DRAFT_SEASON, p["step"], p["candidates"], apply=True, log=lambda *a: None)
    conn.commit()
    before = sts.snapshot(conn)
    existing = {1: {"set": {"SpeedRating": 88}, "contract": None}}
    plan = SimpleNamespace(season=DRAFT_SEASON - 1, db={}, edits=copy.deepcopy(existing))
    monkeypatch.setattr(st, "plan", lambda *a, **k: pytest.fail("plan must not run when events exist"))
    monkeypatch.setattr(st, "record", lambda *a, **k: pytest.fail("record must not run when events exist"))
    rep = lo.step_combine_tryouts(plan, cur)
    assert rep["draft_season"] == DRAFT_SEASON and rep["candidates"] == 3 and rep["written"] == 0
    assert rep["step"] == STEP and rep["save_edits"] == 0 and rep["refused"] == []
    assert rep["skipped_existing"] is True
    assert plan.edits == existing
    assert sts.snapshot(conn) == before


def test_combine_step_reports_a_refused_archetype_and_adds_no_edit(monkeypatch, caplog):
    fake_weights(monkeypatch)
    conn, cur = sts.make_db()
    class_plan = st.plan(cur, DRAFT_SEASON, weights=WEIGHTS)
    candidate = dict(class_plan["candidates"][0], player_type="SS_Any")   # Corner A moves to FS: SS_Any is illegal
    assert candidate["to_position"] == "FS"
    monkeypatch.setattr(st, "plan", lambda cur, draft_season, **kwargs: {
        "step": STEP, "rows": class_plan["rows"], "candidates": [candidate], "before": {}, "after": {}})
    plan = SimpleNamespace(season=DRAFT_SEASON - 1, db={})
    with caplog.at_level("WARNING", logger="league_office"):
        rep = lo.step_combine_tryouts(plan, cur)
    # F4: a refused move must not change the board either (no event, no board move, no save edit)
    assert rep["written"] == 0 and rep["moved"] == 0
    assert rep["save_edits"] == 0
    assert len(rep["refused"]) == 1
    assert rep["refused"][0]["pgid"] == 9000 and rep["refused"][0]["archetype"] == "SS_Any"
    assert "not a legal slot for FS" in rep["refused"][0]["reason"]
    assert getattr(plan, "edits", {}) == {}
    assert any("tryout save edit refused" in r.getMessage() for r in caplog.records)
    assert len(sts.events(cur)) == 0


def test_combine_step_refuses_a_disagreement_with_an_existing_edit_on_a_real_plan(monkeypatch):
    fake_weights(monkeypatch)
    conn, cur = sts.make_db()
    class_plan = st.plan(cur, DRAFT_SEASON, weights=WEIGHTS)
    snap = tlo.snapshot("OffSeason", "OffSeason", 5, 4,
                        players=[tlo.player(9000, 32, status="Draft", pos="CB", age=22, years_pro=0)])
    real_plan = lo.Plan(snap, lo.COMBINE, DRAFT_SEASON - 1, 5, 3, "seed", {0: tlo.CHI, 1: tlo.AZ},
                        {tlo.pid(9000): 9000}, copy.deepcopy(tlo.STATE))
    real_plan.set_fields(9000, {"Position": "SS"})
    monkeypatch.setattr(st, "plan", lambda cur, draft_season, **kwargs: class_plan)
    monkeypatch.setattr(st, "record", lambda *a, **k: pytest.fail("record must not run on a composition error"))
    with pytest.raises(lo.CompositionError, match="pgid 9000 Position: planned 'SS' and 'FS'"):
        lo.step_combine_tryouts(real_plan, cur)
    assert real_plan.edits[9000]["set"] == {"Position": "SS"}
    assert sts.events(cur) == []


def test_combine_step_refuses_a_disagreement_with_an_existing_edit_on_a_plan_stand_in(monkeypatch):
    fake_weights(monkeypatch)
    conn, cur = sts.make_db()
    class_plan = st.plan(cur, DRAFT_SEASON, weights=WEIGHTS)
    monkeypatch.setattr(st, "plan", lambda cur, draft_season, **kwargs: class_plan)
    plan = SimpleNamespace(season=DRAFT_SEASON - 1, db={},
                           edits={9000: {"set": {"PlayerType": "CB_Any"}, "contract": None}})
    with pytest.raises(lo.CompositionError, match="pgid 9000 PlayerType"):
        lo.step_combine_tryouts(plan, cur)
    assert plan.edits[9000]["set"] == {"PlayerType": "CB_Any"}
    assert sts.events(cur) == []


# ----------------------------------------------------------------- CLI safety (F15/F16/F18) ---
def test_cli_apply_requires_explicit_db_and_save_or_db_only():
    with pytest.raises(SystemExit):
        tool.main(["apply", "--draft-season", str(DRAFT_SEASON)])
    with pytest.raises(SystemExit):
        tool.main(["apply", "--draft-season", str(DRAFT_SEASON), "--db", "scratch"])
    with pytest.raises(SystemExit):
        tool.main(["apply", "--draft-season", str(DRAFT_SEASON), "--db", "scratch", "--save", "x", "--db-only"])


def test_cli_apply_readback_failure_rolls_back_events_and_exits_1(tmp_path, capsys):
    conn, cur = sts.make_db()
    before = sts.snapshot(conn)
    save = tmp_path / "CAREER-TEST"
    save.write_bytes(b"ORIGINAL SAVE")
    out = tmp_path / "CAREER-TEST-OUT"

    def writer(save_path, edits_doc, out_path):
        with open(out_path, "wb") as fh:
            fh.write(b"WRITTEN COPY")

    def reader(path):
        return {"players": []}                 # read-back mismatch: verified False

    rc = tool.main(["apply", "--draft-season", str(DRAFT_SEASON), "--db", "scratch", "--save", str(save),
                    "--out", str(out)],
                   connect=lambda dsn: conn, weights=WEIGHTS, writer=writer, reader=reader)
    assert rc == 1
    assert sts.events(cur) == []
    assert sts.snapshot(conn) == before


def test_cli_dry_run_shows_a_refused_move_without_writing(monkeypatch, capsys):
    conn, cur = sts.make_db()
    before = sts.snapshot(conn)
    class_plan = st.plan(cur, DRAFT_SEASON, weights=WEIGHTS)
    bad = dict(class_plan["candidates"][0], player_type="SS_Any")     # Corner A moves to FS: illegal archetype
    assert bad["to_position"] == "FS"
    monkeypatch.setattr(st, "plan", lambda cur, draft_season, **kw: {
        "step": STEP, "rows": class_plan["rows"], "candidates": [bad], "before": {}, "after": {}})
    rc = tool.main(["apply", "--draft-season", str(DRAFT_SEASON), "--db", "scratch", "--dry-run", "--json"],
                   connect=lambda dsn: conn, weights=WEIGHTS)
    assert rc == 0
    got = json.loads(capsys.readouterr().out)
    assert got["dry_run"] is True and got["save_edits"] == 0
    assert len(got["refused"]) == 1 and got["refused"][0]["pgid"] == 9000
    assert sts.snapshot(conn) == before and sts.events(cur) == []


def test_f17_verify_read_back_checks_position_and_playertype():
    snap = {"players": [{"pgid": 1, "position": "CB", "archetype": "CB_Zone"},
                        {"pgid": 2, "position": "SS", "archetype": "S_Zone"}]}
    bad = lo.verify_read_back({"players": [{"pgid": 1, "set": {"Position": "SS", "PlayerType": "S_Zone"}}]}, snap)
    assert any("Position: wrote SS, read CB" in b for b in bad)
    assert any("PlayerType: wrote S_Zone, read CB_Zone" in b for b in bad)
    assert lo.verify_read_back({"players": [{"pgid": 2, "set": {"Position": "SS", "PlayerType": "S_Zone"}}]},
                               snap) == []
