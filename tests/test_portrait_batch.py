"""The resumable portrait batch runner (PORTRAIT_PIPELINE_PLAN §2.7, U4).

Everything here is offline: the portrait tree is a `tmp_path` (`MU_PORTRAIT_DIR`), the "generator" is a
fake that records its arguments and returns a tiny PIL PNG, and no test loads a backend, a model, the
network or a database. The real generator is never imported on a dry run or with an injected fake.
"""

import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image

from headshots.portraits import passes, store
from tools import portrait_batch

REPO_ROOT = Path(__file__).resolve().parents[1]


# --- fixtures and fakes ---------------------------------------------------------------------------
@pytest.fixture
def portrait_root(tmp_path, monkeypatch):
    """An empty portrait tree, through the environment the store reads on every call."""
    root = tmp_path / "portraits"
    monkeypatch.setenv("MU_PORTRAIT_DIR", str(root))
    return root


def tiny_png(color=(30, 90, 200), size=8):
    """A valid, tiny PNG, so the runner's bytes are a real image."""
    image = Image.new("RGB", (size, size), color)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


class FakeGenerate:
    """A generator with `generate_headshot`'s interface: records each call, returns a distinct PNG."""

    def __init__(self, fail_on=None):
        self.calls = []
        self.outputs = []
        self.fail_on = fail_on

    def __call__(self, *, prompt, ref_image=None, backend=None, config=None):
        self.calls.append({"prompt": prompt, "ref_image": ref_image, "backend": backend, "config": config})
        index = len(self.calls)
        if self.fail_on == index:
            raise RuntimeError("the browser command timed out")
        image = tiny_png(color=(10 * index % 255, 90, 200))
        self.outputs.append(image)
        return image


DONE_PASSES = [{"kind": "swap", "route": "browser", "sha256": "0" * 64}]


def make_portrait(key, *, class_season=2030, photo_year=2026, source_kind="photo", normalized=True,
                  source=True, passes_record=None, portrait=None, **fields):
    """One portrait folder: manifest, canonical crop/source, optional `portrait.png`, then its row."""
    folder = store.portrait_dir(key)
    folder.mkdir(parents=True, exist_ok=True)
    if normalized:
        (folder / passes.NORMALIZED_NAME).write_bytes(tiny_png(color=(100, 100, 100)))
    if source:
        (folder / "source.png").write_bytes(tiny_png(color=(50, 50, 50)))
    if portrait is not None:
        (folder / passes.PORTRAIT_NAME).write_bytes(portrait)
    fields.setdefault("name", "John Smith")
    fields.setdefault("position", "QB")
    store.save(key, store.new_manifest(
        class_season=class_season, photo_year=photo_year, source_kind=source_kind,
        passes=list(passes_record) if passes_record is not None else [], **fields,
    ))
    return folder


def _run_cli(*args, root):
    """Run the CLI as a subprocess against a scratch portrait tree."""
    env = dict(os.environ)
    env["MU_PORTRAIT_DIR"] = str(root)
    env["PYTHONPATH"] = str(REPO_ROOT)
    return subprocess.run([sys.executable, "-m", "tools.portrait_batch", *args],
                          cwd=str(REPO_ROOT), env=env, capture_output=True, text=True, timeout=120)


# --- a live run ------------------------------------------------------------------------------------
def test_run_processes_fixture_class_with_fake_generator(portrait_root):
    make_portrait("pg2", class_season=2030, photo_year=2029, source_kind="photo")
    make_portrait("pg1", class_season=2030, photo_year=2026, source_kind="generated")
    fake = FakeGenerate()

    report = portrait_batch.run_batch(2030, generate=fake)

    assert [row["key"] for row in report["results"]] == ["pg1", "pg2"]        # iter_class order
    assert [row["status"] for row in report["results"]] == ["ran", "ran"]
    assert report["counts"] == {"planned": 2, "ran": 2, "skipped_done": 0, "failed": 0}
    # pg1 generated class 2030 vs photo 2026 -> base + age(4) + swap; pg2 photo 2029 -> age(1) + swap.
    assert [entry["kind"] for entry in store.load("pg1")["passes"]] == ["base", "age", "swap"]
    assert store.load("pg1")["passes"][1]["years"] == 4
    assert [entry["kind"] for entry in store.load("pg2")["passes"]] == ["age", "swap"]
    assert len(fake.calls) == 5
    assert all(call["backend"] == "browser" for call in fake.calls)
    for key in ("pg1", "pg2"):
        assert (store.portrait_dir(key) / passes.PORTRAIT_NAME).is_file()
        assert store.load(key)["route"] == "browser"


def test_resume_skips_complete_and_reruns_incomplete(portrait_root):
    make_portrait("pg1", class_season=2026, passes_record=DONE_PASSES, portrait=tiny_png())
    done_manifest = store.manifest_path("pg1").read_bytes()
    # Incomplete passes record even though a portrait.png exists -> rerun.
    make_portrait("pg2", class_season=2026, passes_record=[], portrait=tiny_png())
    # Non-empty passes record but no portrait.png -> rerun.
    make_portrait("pg3", class_season=2026, passes_record=DONE_PASSES)
    make_portrait("pg4", class_season=2026)
    fake = FakeGenerate()

    report = portrait_batch.run_batch(2026, generate=fake)

    by_key = {row["key"]: row for row in report["results"]}
    assert by_key["pg1"]["status"] == "skipped_done"
    assert all(by_key[key]["status"] == "ran" for key in ("pg2", "pg3", "pg4"))
    assert report["counts"] == {"planned": 3, "ran": 3, "skipped_done": 1, "failed": 0}
    # One swap pass per 2026 photo; the done key never called the generator or changed its manifest.
    assert len(fake.calls) == 3
    assert store.manifest_path("pg1").read_bytes() == done_manifest
    assert store.load("pg1")["passes"] == DONE_PASSES
    for key in ("pg2", "pg3", "pg4"):
        assert store.load(key)["passes"]
        assert (store.portrait_dir(key) / passes.PORTRAIT_NAME).is_file()


def test_a_failing_pass_records_the_key_and_does_not_stop_later_keys(portrait_root):
    make_portrait("pg1", class_season=2026)
    make_portrait("pg2", class_season=2026)
    make_portrait("pg3", class_season=2026)
    fake = FakeGenerate(fail_on=2)                         # pg2's single swap pass fails

    report = portrait_batch.run_batch(2026, generate=fake)

    by_key = {row["key"]: row for row in report["results"]}
    assert [row["status"] for row in report["results"]] == ["ran", "failed", "ran"]
    assert report["counts"] == {"planned": 3, "ran": 2, "skipped_done": 0, "failed": 1}
    assert "pg2" in by_key["pg2"]["error"] and "PortraitPassError" in by_key["pg2"]["error"]
    assert len(fake.calls) == 3                           # pg3 still ran after pg2 failed
    assert store.load("pg2")["passes"] == [] and not (store.portrait_dir("pg2") / "portrait.png").exists()
    for key in ("pg1", "pg3"):
        assert store.load(key)["passes"] and (store.portrait_dir(key) / "portrait.png").is_file()
    log = json.loads(Path(report["run_log"]).read_text(encoding="utf-8"))
    assert [row["key"] for row in log["results"]] == ["pg1", "pg2", "pg3"]
    assert log["results"][1]["status"] == "failed" and log["results"][1]["error"]


def test_a_non_pass_exception_is_recorded_and_the_batch_continues(portrait_root):
    make_portrait("pg1", class_season=2026)
    make_portrait("pg2", class_season=2026, normalized=False, source=False)   # no stage input
    make_portrait("pg3", class_season=2026)
    fake = FakeGenerate()

    report = portrait_batch.run_batch(2026, generate=fake)

    by_key = {row["key"]: row for row in report["results"]}
    assert by_key["pg2"]["status"] == "failed"
    assert "FileNotFoundError" in by_key["pg2"]["error"]
    assert by_key["pg1"]["status"] == "ran" and by_key["pg3"]["status"] == "ran"
    assert report["counts"]["failed"] == 1 and report["counts"]["ran"] == 2
    assert len(fake.calls) == 2


def test_failed_key_makes_the_cli_exit_one(portrait_root):
    make_portrait("pg1", class_season=2026)
    make_portrait("pg2", class_season=2026)
    fake = FakeGenerate(fail_on=1)

    code = portrait_batch.main(["run", "--class-season", "2026"], generate=fake)

    assert code == 1
    assert portrait_batch.main(["run", "--class-season", "2026"], generate=FakeGenerate()) == 0


# --- selection -------------------------------------------------------------------------------------
def test_only_filters_to_named_keys(portrait_root):
    make_portrait("pg1", class_season=2026)
    make_portrait("pg2", class_season=2026)
    make_portrait("pg3", class_season=2026)
    fake = FakeGenerate()

    report = portrait_batch.run_batch(2026, only=["pg3", "pg1"], generate=fake)

    assert [row["key"] for row in report["results"]] == ["pg1", "pg3"]      # class order
    assert report["counts"] == {"planned": 2, "ran": 2, "skipped_done": 0, "failed": 0}
    assert store.load("pg2")["passes"] == []
    assert not (store.portrait_dir("pg2") / "portrait.png").exists()
    assert len(fake.calls) == 2


def test_only_accepts_comma_lists_and_repeats_on_the_cli(portrait_root, capsys):
    make_portrait("pg1", class_season=2026)
    make_portrait("pg2", class_season=2026)
    make_portrait("pg3", class_season=2026)
    make_portrait("pg4", class_season=2026)

    code = portrait_batch.main(
        ["run", "--class-season", "2026", "--only", "pg1,pg3", "--only", "pg2", "--dry-run"])

    assert code == 0
    out = capsys.readouterr().out
    for key in ("pg1", "pg2", "pg3"):
        assert key in out
    assert "pg4" not in out
    assert "planned 3" in out


def test_an_unknown_only_key_exits_two_before_running_or_writing(portrait_root, capsys):
    make_portrait("pg1", class_season=2026)
    fake = FakeGenerate()

    with pytest.raises(portrait_batch.PortraitBatchError) as failure:
        portrait_batch.run_batch(2026, only=["pg1", "nope"], generate=fake)
    assert "nope" in str(failure.value)

    code = portrait_batch.main(["run", "--class-season", "2026", "--only", "pg1,nope"], generate=fake)
    captured = capsys.readouterr()
    assert code == 2
    assert "nope" in captured.err
    assert fake.calls == []
    assert store.load("pg1")["passes"] == []
    assert not (portrait_root / "review").exists()


def test_limit_caps_the_batch(portrait_root):
    make_portrait("pg1", class_season=2026)
    make_portrait("pg2", class_season=2026)
    make_portrait("pg3", class_season=2026)
    fake = FakeGenerate()

    report = portrait_batch.run_batch(2026, limit=2, generate=fake)

    assert [row["key"] for row in report["results"]] == ["pg1", "pg2"]
    assert report["counts"] == {"planned": 2, "ran": 2, "skipped_done": 0, "failed": 0}
    assert store.load("pg2")["passes"]
    assert store.load("pg3")["passes"] == []
    assert not (store.portrait_dir("pg3") / "portrait.png").exists()
    assert len(fake.calls) == 2


def test_a_negative_limit_is_a_usage_error(portrait_root):
    make_portrait("pg1", class_season=2026)
    result = _run_cli("run", "--class-season", "2026", "--limit", "-1", "--dry-run", root=portrait_root)
    assert result.returncode == 2
    assert not (portrait_root / "review").exists()


# --- dry run ---------------------------------------------------------------------------------------
def test_dry_run_writes_nothing_and_calls_no_generator(portrait_root, capsys):
    make_portrait("pg1", class_season=2026, passes_record=DONE_PASSES, portrait=tiny_png())
    make_portrait("pg2", class_season=2026)
    pending_manifest = store.manifest_path("pg2").read_bytes()
    done_manifest = store.manifest_path("pg1").read_bytes()
    fake = FakeGenerate()

    code = portrait_batch.main(["run", "--class-season", "2026", "--dry-run"], generate=fake)

    captured = capsys.readouterr()
    assert code == 0
    assert fake.calls == []
    assert not (store.portrait_dir("pg2") / "portrait.png").exists()
    assert store.manifest_path("pg2").read_bytes() == pending_manifest
    assert store.manifest_path("pg1").read_bytes() == done_manifest
    assert not (portrait_root / "review").exists()          # no run log, no review directory
    assert "planned 1" in captured.out and "skipped_done 1" in captured.out
    assert "would run pg2" in captured.out and "skipped_done pg1" in captured.out
    assert "review sheet" in captured.out and "mark --key" in captured.out


def test_dry_run_report_lists_would_run_and_done(portrait_root):
    make_portrait("pg1", class_season=2026, passes_record=DONE_PASSES, portrait=tiny_png())
    make_portrait("pg2", class_season=2026)
    fake = FakeGenerate()

    report = portrait_batch.run_batch(2026, dry_run=True, generate=fake)

    assert report["dry_run"] is True
    assert report["run_log"] is None
    assert report["counts"] == {"planned": 1, "ran": 0, "skipped_done": 1, "failed": 0}
    by_key = {row["key"]: row for row in report["results"]}
    assert by_key["pg1"]["status"] == "skipped_done"
    assert by_key["pg2"]["status"] == "planned"
    assert [entry["kind"] for entry in by_key["pg2"]["passes"]] == ["swap"]
    assert fake.calls == []


def test_route_backend_mismatch_is_refused_before_running(portrait_root, capsys):
    make_portrait("pg1", class_season=2026)
    fake = FakeGenerate()
    with pytest.raises(portrait_batch.PortraitBatchError, match="does not match --backend"):
        portrait_batch.run_batch(2026, route="mock", generate=fake)
    assert fake.calls == []
    assert not (portrait_root / "review").exists()

    code = portrait_batch.main(["run", "--class-season", "2026", "--route", "mock"], generate=fake)
    assert code == 2
    assert "does not match --backend" in capsys.readouterr().err
    assert fake.calls == []


def test_route_without_registered_backend_is_refused_before_running(portrait_root, capsys):
    make_portrait("pg1", class_season=2026)
    fake = FakeGenerate()
    for route in ("openai", "agy"):
        with pytest.raises(portrait_batch.PortraitBatchError, match="no registered backend"):
            portrait_batch.run_batch(2026, route=route, backend=route, generate=fake)
        with pytest.raises(portrait_batch.PortraitBatchError, match="no registered backend"):
            portrait_batch.run_batch(2026, route=route, generate=fake)
    assert fake.calls == []
    assert not (portrait_root / "review").exists()

    code = portrait_batch.main(["run", "--class-season", "2026", "--route", "openai"], generate=fake)
    assert code == 2
    err = capsys.readouterr().err
    assert "no registered backend" in err
    assert fake.calls == []


def test_omitted_route_is_derived_from_the_backend(portrait_root, capsys):
    make_portrait("pg1", class_season=2026)
    fake = FakeGenerate()
    report = portrait_batch.run_batch(2026, backend="mock", generate=fake)
    assert report["route"] == "mock"
    assert report["backend"] == "mock"
    assert all(call["backend"] == "mock" for call in fake.calls)
    manifest = store.load("pg1")
    assert manifest["route"] == "mock"
    assert manifest["passes"] and all(entry["route"] == "mock" for entry in manifest["passes"])
    log = json.loads(Path(report["run_log"]).read_text(encoding="utf-8"))
    assert log["route"] == "mock" and log["backend"] == "mock"

    make_portrait("pg2", class_season=2026)
    code = portrait_batch.main(
        ["run", "--class-season", "2026", "--only", "pg2", "--backend", "comfyui"],
        generate=FakeGenerate(),
    )
    assert code == 0
    assert "route comfyui" in capsys.readouterr().out
    assert store.load("pg2")["route"] == "comfyui"
    assert all(entry["route"] == "comfyui" for entry in store.load("pg2")["passes"])

    with pytest.raises(portrait_batch.PortraitBatchError, match="has no registered backend"):
        portrait_batch.run_batch(2026, backend="bogus", generate=FakeGenerate())
    bad = portrait_batch.main(["run", "--class-season", "2026", "--backend", "bogus"],
                              generate=FakeGenerate())
    assert bad == 2


# --- run log, approvals and reminder ---------------------------------------------------------------
def test_run_log_is_written_under_review_with_the_required_fields(portrait_root):
    make_portrait("pg1", class_season=2030, photo_year=2026)
    make_portrait("pg2", class_season=2030, photo_year=2029)
    fake = FakeGenerate()

    report = portrait_batch.run_batch(2030, route="mock", backend="mock", generate=fake)

    log_path = Path(report["run_log"])
    assert log_path.parent == (portrait_root / "review").resolve()
    assert log_path.name.startswith("batch_2030_") and log_path.suffix == ".json"
    log = json.loads(log_path.read_text(encoding="utf-8"))
    assert log["class_season"] == 2030
    assert log["route"] == "mock"
    assert log["backend"] == "mock"
    assert log["dry_run"] is False
    assert log["started_at"].endswith("Z") and log["finished_at"].endswith("Z")
    assert log["counts"] == {"planned": 2, "ran": 2, "skipped_done": 0, "failed": 0}
    assert [row["key"] for row in log["results"]] == ["pg1", "pg2"]
    for row in log["results"]:
        assert set(row) == {"key", "status", "passes", "error"}
        assert row["status"] == "ran" and row["error"] is None
        assert row["passes"] and all(entry["route"] == "mock" for entry in row["passes"])
    # The review folder holds a file, not a manifest folder, so iter_class still sees just the class.
    assert [row["player_key"] for row in store.iter_class(2030)] == ["pg1", "pg2"]


def test_the_batch_writes_no_approvals(portrait_root):
    make_portrait("pg1", class_season=2026)
    fake = FakeGenerate()

    portrait_batch.run_batch(2026, generate=fake)

    manifest = store.load("pg1")
    assert manifest["qa"] == {"eyeball": None, "note": ""}
    assert manifest["approved"] is False
    assert manifest["portrait_id"] is None
    assert manifest["passes"] and manifest["passes"][0]["kind"] == "swap"


def test_the_reviewer_reminder_names_sheet_and_mark(portrait_root, capsys):
    reminder = portrait_batch.reviewer_reminder(2030)
    assert "review sheet" in reminder
    assert "python3 -m headshots.portraits.review sheet --class-season 2030" in reminder
    assert "python3 -m headshots.portraits.review mark --key <key> --ok|--reject" in reminder

    make_portrait("pg1", class_season=2026)
    code = portrait_batch.main(["run", "--class-season", "2026"], generate=FakeGenerate())
    assert code == 0
    out = capsys.readouterr().out
    assert "review sheet" in out
    assert "python3 -m headshots.portraits.review mark --key" in out
    assert "sheet --class-season 2026" in out


# --- backend and backend config --------------------------------------------------------------------
def test_backend_config_file_is_overlaid_on_the_manifest_config(portrait_root, tmp_path):
    make_portrait("pg1", class_season=2026, backend_config={"out_dir": "/manifest", "profile": "work"})
    make_portrait("pg2", class_season=2026)
    config_file = tmp_path / "backend.json"
    config_file.write_text(json.dumps({"command": "run-browser", "out_dir": "/cli"}), encoding="utf-8")
    fake = FakeGenerate()

    code = portrait_batch.main(
        ["run", "--class-season", "2026", "--backend-config", str(config_file)], generate=fake)

    assert code == 0
    by_prompt_calls = fake.calls
    assert len(by_prompt_calls) == 2
    # pg1's manifest config survives for keys the CLI did not set; the CLI's out_dir wins.
    assert by_prompt_calls[0]["config"] == {"command": "run-browser", "out_dir": "/cli", "profile": "work"}
    assert by_prompt_calls[1]["config"] == {"command": "run-browser", "out_dir": "/cli"}
    assert all(call["backend"] == "browser" for call in by_prompt_calls)


def test_inline_backend_config_reaches_the_generator_and_manifest_config_is_untouched_without_it(portrait_root):
    make_portrait("pg1", class_season=2026, backend_config={"command": "run-browser", "out_dir": "/m"})
    fake = FakeGenerate()
    portrait_batch.run_batch(2026, generate=fake)
    assert fake.calls[0]["backend"] == "browser"
    assert fake.calls[0]["config"] == {"command": "run-browser", "out_dir": "/m"}

    assert portrait_batch.parse_backend_config('{"timeout": 5}') == {"timeout": 5}
    assert portrait_batch.parse_backend_config({"timeout": 5}) == {"timeout": 5}
    with pytest.raises(portrait_batch.PortraitBatchError):
        portrait_batch.parse_backend_config("[1, 2]")
    with pytest.raises(portrait_batch.PortraitBatchError):
        portrait_batch.parse_backend_config("{not json")
    with pytest.raises(portrait_batch.PortraitBatchError):
        portrait_batch.parse_backend_config("")


def test_inline_backend_config_via_the_cli(portrait_root):
    make_portrait("pg1", class_season=2026)
    fake = FakeGenerate()

    code = portrait_batch.main(
        ["run", "--class-season", "2026", "--backend-config", '{"command": "x", "out_dir": "/o"}'],
        generate=fake)

    assert code == 0
    assert fake.calls[0]["config"] == {"command": "x", "out_dir": "/o"}


def test_bad_backend_config_exits_two_without_writing(portrait_root, tmp_path, capsys):
    make_portrait("pg1", class_season=2026)
    fake = FakeGenerate()

    code = portrait_batch.main(["run", "--class-season", "2026", "--backend-config", "no-such.json"],
                               generate=fake)
    assert code == 2
    assert fake.calls == []
    assert not (portrait_root / "review").exists()

    bad = tmp_path / "list.json"
    bad.write_text("[1, 2]", encoding="utf-8")
    assert portrait_batch.main(["run", "--class-season", "2026", "--backend-config", str(bad)],
                               generate=fake) == 2
    capsys.readouterr()


# --- CLI -------------------------------------------------------------------------------------------
def test_cli_help_exits_zero():
    root = Path("/tmp/opencode/u4-batch-help-unused")
    top = _run_cli("--help", root=root)
    assert top.returncode == 0, top.stderr
    assert "run" in top.stdout

    run_help = _run_cli("run", "--help", root=root)
    assert run_help.returncode == 0, run_help.stderr
    for flag in ("--class-season", "--only", "--route", "--backend-config", "--dry-run", "--limit"):
        assert flag in run_help.stdout


def test_cli_dry_run_and_usage_exit_codes(portrait_root):
    make_portrait("pg1", class_season=2026)
    make_portrait("pg2", class_season=2030)                # another class, not selected

    observed = _run_cli("run", "--class-season", "2026", "--dry-run", root=portrait_root)

    assert observed.returncode == 0, observed.stderr
    assert "planned 1" in observed.stdout and "review sheet" in observed.stdout
    assert "mark --key" in observed.stdout
    assert store.load("pg1")["passes"] == []
    assert not (portrait_root / "review").exists()

    unknown = _run_cli("run", "--class-season", "2026", "--only", "pg1,nope", "--dry-run", root=portrait_root)
    assert unknown.returncode == 2
    assert "nope" in unknown.stderr

    bad_route = _run_cli("run", "--class-season", "2026", "--route", "carrier-pigeon", "--dry-run",
                         root=portrait_root)
    assert bad_route.returncode == 2

    bad_season = _run_cli("run", "--class-season", "twenty-thirty", "--dry-run", root=portrait_root)
    assert bad_season.returncode == 2
    assert not (portrait_root / "review").exists()
