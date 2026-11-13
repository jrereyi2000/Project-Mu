"""engines.tuning.season_loop's P5-00 feature report (P5_FEATURE_REPORTS_PLAN §2.1 item 2, §4, U8).

Offline: every Madden-touching step is a stub, the season report is a stub, and the feature report either
runs through `feature_compare` on a fake cursor/`connect` or through a stub `FC.run`. No PC, no database, no
season. The tests cover the unit's contract:
  * `run` calls `feature_fn` after `decision_fn`, records `out["feature_report"]` in `run.json`, and the report
    lands in the run dir beside `decisions_<season>.md`;
  * `--no-features` disables it cleanly (no key, no report) without touching `--no-decisions`;
  * the feature report is fail-soft: a missing/unreadable/malformed targets file, a dead database or any
    other error is `{"skipped": ...}` and never fails the finished season.
"""
import json
import os

import pytest

from engines.tuning import feature_compare as FC
from engines.tuning import season_loop as L
from tests.test_feature_compare import FakeCursor, connect_to

SEASON = 2026
TARGETS = {"meta": {"seasons": [2015, 2025]},
           "stats": {"league.points_per_team_team": {"mean": 22.0, "lo": 21.0, "hi": 23.0, "n": 11}}}
STAFF = {"status": "ok", "to": {"year": SEASON, "phase": "OFFSEASON", "week": None, "stage": 0, "stop": "STAFF"}}


@pytest.fixture(autouse=True)
def _db_present(monkeypatch):
    """The resume check asks the server; these tests run without a tuning database."""
    monkeypatch.setattr(L, "db_exists", lambda db: True)


def _targets_file(tmp_path):
    path = tmp_path / "targets.json"
    path.write_text(json.dumps(TARGETS))
    return str(path)


def _stub_finished_season(monkeypatch, season=SEASON):
    """A finished season with no PC: every step is a no-op and the walk lands on the offseason's first stop."""
    monkeypatch.setattr(L, "release", lambda *a, **k: {"status": "ok"})
    monkeypatch.setattr(L, "clone", lambda *a, **k: None)
    monkeypatch.setattr(L, "ingest", lambda *a, **k: None)
    monkeypatch.setattr(L, "snapshot", lambda *a, **k: None)
    monkeypatch.setattr(L, "walk_season", lambda *a, **k: [STAFF])
    monkeypatch.setattr(L, "walk_offseason", lambda *a, **k: [])
    monkeypatch.setattr(L, "report", lambda *a, **k: {"season": season, "report": f"season_{season}.md",
                                                      "json": f"season_{season}.json"})


# ---------------------------------------------------------------- the run's order and its record
def test_run_calls_feature_fn_after_decision_fn_and_records_the_report(tmp_path, monkeypatch):
    _stub_finished_season(monkeypatch)
    seen = []

    def decision_fn(run, season, out_dir, *, targets_path=None):
        seen.append(("decision", run, season, out_dir, targets_path))
        path = os.path.join(out_dir, f"decisions_{season}.md")
        with open(path, "w") as fh:
            fh.write("# decisions\n")
        return {"season": season, "verdict": "INCOMPLETE", "report": path,
                "json": os.path.join(out_dir, f"decisions_{season}.json")}

    def feature_fn(run, season, out_dir, *, targets_path=None):
        seen.append(("feature", run, season, out_dir, targets_path))
        md_path = os.path.join(out_dir, f"features_{season}.md")
        json_path = os.path.join(out_dir, f"features_{season}.json")
        with open(md_path, "w") as fh:
            fh.write("# features\n")
        with open(json_path, "w") as fh:
            json.dump({"report": {"overall": "INCOMPLETE"}}, fh)
        return {"season": season, "verdict": "INCOMPLETE", "counts": {"OFF": 20},
                "report": md_path, "json": json_path}

    out = L.run("unit", python="py", seasons_dir=str(tmp_path / "s"), saves_dir="/saves",
                targets_path=_targets_file(tmp_path), report_fn=lambda s: None,
                decision_fn=decision_fn, decision_targets="dt.json",
                feature_fn=feature_fn, feature_targets="ft.json")

    assert [s[0] for s in seen] == ["decision", "feature"]        # the feature report runs second
    assert seen[0][1:] == ("unit", SEASON, out["run_dir"], "dt.json")
    assert seen[1][1:] == ("unit", SEASON, out["run_dir"], "ft.json")
    assert out["feature_report"]["verdict"] == "INCOMPLETE"
    assert out["feature_report"]["counts"] == {"OFF": 20}

    run_dir = out["run_dir"]
    for name in ("decisions_2026.md", "features_2026.md", "features_2026.json"):
        assert os.path.exists(os.path.join(run_dir, name))
    assert os.path.dirname(out["feature_report"]["report"]) == run_dir

    run_json = json.load(open(os.path.join(run_dir, "run.json")))
    assert run_json["feature_report"] == out["feature_report"]
    assert run_json["decisions"]["verdict"] == "INCOMPLETE"


def test_feature_report_writes_features_files_beside_the_decision_report(tmp_path):
    out_dir = tmp_path / "seasons" / "unit"
    out_dir.mkdir(parents=True)
    decisions = out_dir / "decisions_2026.md"
    decisions.write_text("# decisions\n")

    out = L.feature_report("unit", SEASON, str(out_dir), connect=connect_to(FakeCursor(modes={})))

    assert out["season"] == SEASON and out["verdict"] == "INCOMPLETE"
    assert out["counts"]["OFF"] == 20                        # every feature off on an empty tuning database
    assert out["report"] == str(out_dir / "features_2026.md")
    assert out["json"] == str(out_dir / "features_2026.json")
    assert os.path.dirname(out["report"]) == str(decisions.parent)
    assert os.path.exists(out["json"])
    with open(out["report"], encoding="utf-8") as fh:
        assert "OFF — not measured" in fh.read()
    assert decisions.read_text() == "# decisions\n"          # the report it sits beside is untouched


def test_a_feature_report_error_never_fails_a_finished_season(tmp_path, monkeypatch):
    _stub_finished_season(monkeypatch)

    def feature_boom(*a, **k):
        raise PermissionError("denied")

    out = L.run("unit", python="py", seasons_dir=str(tmp_path / "s"), saves_dir="/saves",
                targets_path=_targets_file(tmp_path), report_fn=lambda s: None,
                feature_fn=feature_boom)
    assert out["season_complete"] is True                    # the season is still finished
    assert out["report"]["season"] == SEASON                 # and its stat report is still there
    assert out["feature_report"] == {"skipped": "PermissionError: denied"}
    run_json = json.load(open(os.path.join(out["run_dir"], "run.json")))
    assert run_json["feature_report"]["skipped"].startswith("PermissionError")


def test_a_missing_feature_targets_file_is_skipped_by_the_real_report(tmp_path, monkeypatch):
    _stub_finished_season(monkeypatch)
    out = L.run("unit", python="py", seasons_dir=str(tmp_path / "s"), saves_dir="/saves",
                targets_path=_targets_file(tmp_path), report_fn=lambda s: None,
                feature_fn=L.feature_report, feature_targets=str(tmp_path / "nope.json"))
    assert out["season_complete"] is True
    assert "no feature targets" in out["feature_report"]["skipped"]


# ---------------------------------------------------------------- the feature report's own fail-soft shape
def test_feature_report_skips_a_bad_targets_file_a_dead_database_or_any_other_error(tmp_path, monkeypatch):
    psycopg = pytest.importorskip("psycopg")

    class Rep:
        season = SEASON
        overall = "INCOMPLETE"

        def counts(self):
            return {"PASS": 1, "OFF": 19}

    seen = {}

    def ok(dsn, season, **kw):
        seen.update(dsn=dsn, season=season, **kw)
        return {"report": Rep(), "paths": {"md": str(tmp_path / "f.md"), "json": str(tmp_path / "f.json")}}

    monkeypatch.setattr(FC, "run", ok)
    monkeypatch.setattr(FC, "load_targets", lambda path=None: {"meta": {}, "features": {}})
    stub = connect_to(FakeCursor(modes={}))
    out = L.feature_report("unit", SEASON, str(tmp_path), targets_path="ft.json", outputs_root="/sidecars",
                           connect=stub)
    assert out == {"season": SEASON, "verdict": "INCOMPLETE", "counts": {"PASS": 1, "OFF": 19},
                   "report": str(tmp_path / "f.md"), "json": str(tmp_path / "f.json")}
    assert seen["dsn"] == L.dsn_for("unit") and seen["targets_path"] == "ft.json"
    assert seen["outputs_root"] == "/sidecars" and seen["connect"] is stub

    def missing(*a, **k):
        raise FileNotFoundError("no feature targets at /nowhere")

    monkeypatch.setattr(FC, "load_targets", missing)
    assert "no feature targets" in L.feature_report("unit", SEASON, str(tmp_path))["skipped"]

    # a malformed or partial targets file: only the target read is labelled that way (audit F8)
    for exc in (json.JSONDecodeError("Expecting value", "{\"meta\": ", 9), TypeError("not an object"),
                KeyError("D1")):
        def broken(*a, **k):
            raise exc

        monkeypatch.setattr(FC, "load_targets", broken)
        skipped = L.feature_report("unit", SEASON, str(tmp_path), targets_path="ft.json")["skipped"]
        assert skipped.startswith("the feature targets at ft.json are unreadable:")
        assert type(exc).__name__ in skipped

    # A renderer/reader bug with valid targets is NOT a targets error: the type is named and the traceback printed.
    monkeypatch.setattr(FC, "load_targets", lambda path=None: {"meta": {}, "features": {}})
    for exc in (ValueError("a bug in the renderer, not the targets"), TypeError("bug"), KeyError("bug")):
        def renderer_bug(*a, **k):
            raise exc

        monkeypatch.setattr(FC, "run", renderer_bug)
        skipped = L.feature_report("unit", SEASON, str(tmp_path), targets_path="ft.json")["skipped"]
        assert skipped == f"{type(exc).__name__}: {exc}"
        assert not skipped.startswith("the feature targets at")

    def refused(*a, **k):
        raise psycopg.OperationalError("connection refused")

    monkeypatch.setattr(FC, "run", refused)
    assert L.feature_report("unit", SEASON, str(tmp_path))["skipped"].startswith("cannot read madden_tune_unit")

    # audit-shaped rule: anything else is skipped too, never raised out of a finished season
    for exc in (PermissionError("denied"), OSError("busy"), AttributeError("no attr")):
        def boom(*a, **k):
            raise exc

        monkeypatch.setattr(FC, "run", boom)
        assert type(exc).__name__ in L.feature_report("unit", SEASON, str(tmp_path))["skipped"]


# ---------------------------------------------------------------- --no-features and the CLI
def test_no_features_disables_the_report_cleanly(tmp_path, monkeypatch):
    _stub_finished_season(monkeypatch)
    out = L.run("unit", python="py", seasons_dir=str(tmp_path / "s"), saves_dir="/saves",
                targets_path=_targets_file(tmp_path), report_fn=lambda s: None,
                decision_fn=lambda *a, **k: {"season": SEASON, "verdict": "INCOMPLETE"},
                feature_fn=None)
    assert out["season_complete"] is True and "decisions" in out
    assert "feature_report" not in out
    assert not os.path.exists(os.path.join(out["run_dir"], "features_2026.md"))
    run_json = json.load(open(os.path.join(out["run_dir"], "run.json")))
    assert "feature_report" not in run_json


def test_main_hands_the_feature_flags_to_the_run(tmp_path, monkeypatch):
    captured = {}

    def fake_run(name, **kw):
        captured.clear()
        captured.update(name=name, **kw)
        return {"run_dir": str(tmp_path), "report": {"season": SEASON}, "stops": [], "minutes": 1.0}

    monkeypatch.setattr(L, "run", fake_run)
    assert L.main(["--run", "unit"]) == 0
    assert captured["feature_fn"] is L.feature_report and captured["feature_targets"] is None
    assert captured["decision_fn"] is L.decision_report        # the existing flags are unchanged
    assert L.main(["--run", "unit", "--no-features"]) == 0
    assert captured["feature_fn"] is None
    assert L.main(["--run", "unit", "--feature-targets", "ft.json"]) == 0
    assert captured["feature_targets"] == "ft.json"
    assert L.main(["--run", "unit", "--no-decisions"]) == 0
    assert captured["feature_fn"] is L.feature_report         # --no-decisions leaves the features on


def test_main_dry_run_plans_the_feature_report(capsys):
    assert L.main(["--run", "p2c", "--dry-run"]) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["features"] is True and plan["steps"][-2:] == ["decision comparison", "feature report"]
    assert L.main(["--run", "p2c", "--dry-run", "--no-features"]) == 0
    assert json.loads(capsys.readouterr().out)["features"] is False
