"""The TUNE clone's sha256 guard (JR 2026-11-19, M-2113 decision 7; MADDEN_PILOT.md §5.9).

A `CAREER-TUNE-*` clone's own sha256 is the guard: every job that names one records the sha on its
receipt, and a run against a clone that no longer hashes to what the last run left is refused with
both hashes named before it launches or presses a key — unless `--allow-changed-save`, whose use
the receipt records. No PC, no database: the scripted fake Madden and a temporary saves folder.
"""
import hashlib
import json

import pytest

import pipeline.notify
from tools.madden_pilot import jobs
from tools.madden_pilot.__main__ import ScriptedMadden
from tools.madden_pilot.navigate import Pilot
from tools.madden_pilot.screens import load_catalog

CAT = load_catalog()


@pytest.fixture
def notices(monkeypatch):
    sent = []
    monkeypatch.setattr(pipeline.notify, "notify", lambda msg, **kw: sent.append((msg, kw)) or True)
    return sent


@pytest.fixture(autouse=True)
def registry(tmp_path, monkeypatch):
    """One registry file per test, so a test's runs share it and the live one is never touched."""
    path = tmp_path / "save_shas.json"
    monkeypatch.setenv("MU_PILOT_SAVE_SHAS", str(path))      # jobs.SAVE_SHAS_ENV
    return path


@pytest.fixture(autouse=True)
def no_real_watcher(monkeypatch):
    def boom():
        raise AssertionError("tests must not run the real watcher check")
    monkeypatch.setattr(jobs, "watcher_running", boom)


def fake_madden(start="FRANCHISE_LIST", tiles=("ALLUSER", "TUNE-X"), **kw):
    log = []
    return ScriptedMadden(CAT, start=start, tiles=tiles, out=log.append, **kw), log


def make_pilot(run_dir, fake, **kw):
    return Pilot(CAT, run_dir, driver=fake, sleep=fake.sleep, clock=fake.clock,
                 highlight_reader=lambda frame, labels, spec: fake.highlight, **kw)


def result_json(run_dir):
    return json.loads((run_dir / "result.json").read_text())


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def saves_with_clone(tmp_path, body=b"week1"):
    saves = tmp_path / "saves"
    saves.mkdir()
    clone = saves / "CAREER-TUNE-X"
    clone.write_bytes(body)
    return saves, clone


def sim(tmp_path, **kw):
    """One `sim-season` run to week 3 on the scripted fake, with its own fresh run dir."""
    fake, _ = fake_madden()
    kw.setdefault("folder", tmp_path / "saves")
    return fake, jobs.sim_season(make_pilot(kw.pop("run_dir", tmp_path / "run"), fake),
                                 save="CAREER-TUNE-X", to="week 3", watcher=lambda: False, **kw)


# --------------------------------------------------------------- the receipt carries the sha
def test_a_fake_run_s_receipt_carries_the_clone_s_sha(tmp_path, notices, registry):
    saves, clone = saves_with_clone(tmp_path)
    before = sha(clone)
    fake, out = sim(tmp_path)

    assert out["status"] == "ok", out
    assert out["save_sha256"] == before                    # the sha read before anything started
    assert out["save_sha"]["answer"] == "first"            # nothing was recorded for this clone yet
    assert out["save_sha"]["allowed"] is False
    receipt = result_json(tmp_path / "run")
    assert receipt["save_sha256"] == before
    assert receipt["save_sha"]["path"] == str(clone)
    # …and the run was recorded as the clone's last one, with what it left
    recorded = json.loads(registry.read_text())["CAREER-TUNE-X"]
    assert recorded["sha256"] == before and recorded["job"] == "sim-season"
    assert recorded["status"] == "ok" and recorded["run_dir"] == str(tmp_path / "run")


def test_a_dry_run_reports_the_sha_but_records_nothing(tmp_path, notices, registry):
    saves, clone = saves_with_clone(tmp_path)
    fake, _ = fake_madden()
    pilot = make_pilot(tmp_path / "run", fake)
    pilot.dry_run = True
    out = jobs.sim_season(pilot, save="CAREER-TUNE-X", to="week 3", watcher=lambda: False,
                          folder=saves)
    assert out["save_sha256"] == sha(clone)
    assert out["save_sha"]["recorded"] is False
    assert not registry.exists(), "a dry run writes no clone, so it records nothing"


# ----------------------------------------------------------------- an unchanged clone proceeds
def test_an_unchanged_clone_proceeds_and_says_so(tmp_path, notices, registry):
    saves, clone = saves_with_clone(tmp_path)
    _, first = sim(tmp_path, run_dir=tmp_path / "run-1")
    assert first["status"] == "ok" and first["save_sha"]["answer"] == "first"

    _, second = sim(tmp_path, run_dir=tmp_path / "run-2")
    assert second["status"] == "ok", second
    assert second["save_sha"]["answer"] == "unchanged"
    assert second["save_sha"]["previous"] == sha(clone)


# --------------------------------------------------- a changed clone is refused, with both shas
def test_a_changed_clone_is_refused_with_both_hashes_and_no_key(tmp_path, notices, registry):
    saves, clone = saves_with_clone(tmp_path)
    _, first = sim(tmp_path, run_dir=tmp_path / "run-1")
    assert first["status"] == "ok"
    recorded = sha(clone)
    clone.write_bytes(b"someone else wrote this")          # another session, a hand copy, a kill
    now = sha(clone)

    fake, out = sim(tmp_path, run_dir=tmp_path / "run-2")
    assert out["status"] == "refused", out
    assert recorded in out["why"] and now in out["why"], out["why"]
    assert "--allow-changed-save" in out["why"]
    assert out["save_sha"]["answer"] == "changed" and out["save_sha"]["allowed"] is False
    assert out["save_sha256"] == now and out["save_sha"]["previous"] == recorded
    assert fake.keys == [] and fake.looks == 0             # nothing was pressed or looked at
    assert result_json(tmp_path / "run-2")["status"] == "refused"
    # the guard's record is not overwritten by the refusal
    assert json.loads(registry.read_text())["CAREER-TUNE-X"]["sha256"] == recorded


@pytest.mark.parametrize("job", ["advance", "watch-game", "boot-game"])
def test_every_clone_job_refuses_a_changed_clone_before_it_presses(tmp_path, notices, registry, job):
    saves, clone = saves_with_clone(tmp_path)
    registry.write_text(json.dumps({"CAREER-TUNE-X": {"sha256": "0" * 64, "job": "sim-season",
                                                      "status": "ok", "run_dir": "/earlier"}}))
    now = sha(clone)
    fake, _ = fake_madden(tiles=("TUNE-X",))
    pilot = make_pilot(tmp_path / "run", fake)
    if job == "advance":
        out = jobs.advance(pilot, save="CAREER-TUNE-X", watcher=lambda: False, folder=saves)
    elif job == "watch-game":
        out = jobs.watch_game(pilot, save="CAREER-TUNE-X", to="kickoff", hold_seconds=1,
                              watcher=lambda: False, folder=saves)
    else:
        out = jobs.boot_game(pilot, save="CAREER-TUNE-X", watcher=lambda: False, folder=saves,
                             launch=False)
    assert out["status"] == "refused", out
    assert "0" * 64 in out["why"] and now in out["why"]
    assert fake.keys == [] and fake.looks == 0
    assert json.loads(registry.read_text())["CAREER-TUNE-X"]["sha256"] == "0" * 64


# --------------------------------------------------- --allow-changed-save proceeds, and says so
def test_allow_changed_save_proceeds_and_records_that_it_was_used(tmp_path, notices, registry):
    saves, clone = saves_with_clone(tmp_path)
    _, first = sim(tmp_path, run_dir=tmp_path / "run-1")
    assert first["status"] == "ok"
    clone.write_bytes(b"changed on purpose")
    now = sha(clone)

    fake, out = sim(tmp_path, run_dir=tmp_path / "run-2", allow_changed_save=True)
    assert out["status"] == "ok", out
    assert out["save_sha"]["answer"] == "changed" and out["save_sha"]["allowed"] is True
    assert out["save_sha256"] == now
    assert out["save_sha"]["last_run"]["job"] == "sim-season"   # who left the old clone
    assert result_json(tmp_path / "run-2")["save_sha"]["allowed"] is True
    # the escape's run becomes the clone's new record, so the next run is an ordinary one
    assert json.loads(registry.read_text())["CAREER-TUNE-X"]["sha256"] == now
    _, third = sim(tmp_path, run_dir=tmp_path / "run-3")
    assert third["status"] == "ok" and third["save_sha"]["answer"] == "unchanged"


# ------------------------------------------- a run that writes the clone records what it left
def test_a_run_that_writes_the_clone_records_what_it_left(tmp_path, notices, registry, monkeypatch):
    """The record follows the pilot's own write, so the next run is an ordinary one.

    This is the stepped/sequent case: each advance rewrites the named save from Madden's autosave,
    so the record has to be the sha the run left, not the one it found."""
    saves, clone = saves_with_clone(tmp_path)
    before = sha(clone)
    real = jobs._sim_one_week

    def writing_week(pilot, *a, **kw):
        out = real(pilot, *a, **kw)
        clone.write_bytes(clone.read_bytes() + b"+one week")   # what a sim writes
        return out

    monkeypatch.setattr(jobs, "_sim_one_week", writing_week)
    _, first = sim(tmp_path, run_dir=tmp_path / "run-1")
    assert first["status"] == "ok", first
    left = sha(clone)
    assert first["save_sha256"] == before and first["save_sha256_after"] == left
    assert json.loads(registry.read_text())["CAREER-TUNE-X"]["sha256"] == left
    _, second = sim(tmp_path, run_dir=tmp_path / "run-2")
    assert second["status"] == "ok", second
    assert second["save_sha"]["answer"] == "unchanged"


# -------------------------------------------- the stepped route is guarded on every call too
def test_a_stepped_session_refuses_a_changed_clone_before_its_first_step(tmp_path, notices,
                                                                        registry, monkeypatch):
    from tools.madden_pilot import __main__ as cli
    saves, clone = saves_with_clone(tmp_path)
    monkeypatch.setenv("MADDEN_SAVES_DIR", str(saves))
    registry.write_text(json.dumps({"CAREER-TUNE-X": {"sha256": "1" * 64, "status": "ok",
                                                      "run_dir": "/earlier"}}))
    printed = []
    code = cli.main(["sim-season", "--save", "CAREER-TUNE-X", "--dry-run",
                     "--run-dir", str(tmp_path / "step")], out=printed.append)
    assert code == 1
    said = json.loads("\n".join(printed))
    assert said["status"] == "refused" and "1" * 64 in said["why"] and sha(clone) in said["why"]
    assert not (tmp_path / "step" / "step_state.json").exists()     # no session was started


# ------------------------------------------------------------- a fresh clone starts a record
def test_clone_save_records_the_sha_it_wrote(tmp_path, notices, registry):
    saves = tmp_path / "saves"
    saves.mkdir()
    (saves / "CAREER-MU2026").write_bytes(b"the real franchise")
    fake, _ = fake_madden()
    out = jobs.clone_save(make_pilot(tmp_path / "run", fake), src="CAREER-MU2026",
                          dst="CAREER-TUNE-NEW", folder=saves)
    assert out["status"] == "ok", out
    clone = saves / "CAREER-TUNE-NEW"
    assert out["save_sha256"] == sha(clone)
    recorded = json.loads(registry.read_text())["CAREER-TUNE-NEW"]
    assert recorded["sha256"] == sha(clone) and recorded["job"] == "clone-save"


# ------------------------------------------------------------------ the managed class is not
def test_a_managed_save_is_not_guarded(tmp_path, notices, registry):
    # CAREER-MU* is driven in place under P7-00e's own rules, not guarded as a clone.
    saves = tmp_path / "saves"
    saves.mkdir()
    (saves / "CAREER-MU2026").write_bytes(b"the real franchise")
    registry.write_text(json.dumps({"CAREER-MU2026": {"sha256": "0" * 64}}))
    fake, _ = fake_madden(tiles=("ALLUSER", "MU2026"))
    out = jobs.sim_season(make_pilot(tmp_path, fake), save="CAREER-MU2026", to="week 3",
                          watcher=lambda: False, folder=saves, managed=True)
    assert out["status"] == "ok", out
    assert "save_sha" not in out


# ------------------------------------------------------------------------------ the CLI flag
def test_the_cli_carries_the_flag_to_the_job(tmp_path, notices, monkeypatch):
    from tools.madden_pilot import __main__ as cli
    seen = {}

    def fake_sim(pilot, **kw):
        seen.update(kw)
        return {"status": "ok"}

    monkeypatch.setattr(jobs, "sim_season", fake_sim)
    monkeypatch.setattr(jobs, "watcher_running", lambda: False)
    code = cli.main(["sim-season", "--save", "CAREER-TUNE-X", "--allow-changed-save", "--auto",
                     "--dry-run", "--run-dir", str(tmp_path)], out=lambda *_: None)
    assert code == 0
    assert seen["allow_changed_save"] is True


# ------------------------------------------------ the refusal is one indexed signature
def test_the_changed_save_refusal_is_one_signature_with_a_guide_row():
    """The failure index meets a new refusal, so it must name it once, not once per digest pair."""
    from tools import madden_failures as mf
    why = ("CAREER-TUNE-DEMO changed since its last recorded run (left by 2026-11-19T09:00:00+00:00 "
           "in /tmp/x, status ok): sha256 " + "a" * 64 + " -> " + "b" * 64 +
           ". Something other than this pilot wrote the clone; check it, then pass "
           "--allow-changed-save to run against it anyway, or clone-save a fresh one")
    masked = mf.mask(why)
    assert "a" * 64 not in masked and "b" * 64 not in masked and "<sha256>" in masked
    key, signature = mf.classify("refused", masked)
    assert key == "refused-changed-save", (key, signature)
    rows = mf.parse_guide()
    assert "refused-changed-save" in rows, "the guide has no row for the new refusal"
