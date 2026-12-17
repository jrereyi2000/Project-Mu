"""The TUNE clone's sha256 guard (JR 2026-11-19, M-2113 decision 7; MADDEN_PILOT.md §5.9).

A `CAREER-TUNE-*` clone's own sha256 is the guard: every job that names one records the sha on its
receipt, and a run against a clone that no longer hashes to what the last run left is refused with
both hashes named before it launches or presses a key — unless `--allow-changed-save`, whose use
the receipt records. No PC, no database: the scripted fake Madden and a temporary saves folder.

The second half is audit-c1 M-2160 (JR's D36 ruling): Mu's own writers — the league office and
`facescan_build save` — re-record the clone they wrote, but only the write they made (a foreign
change that landed first is not recorded and the next job still refuses it, audit-10 M-2214 N1); a
crash records `crashed` in a `finally`, a registry that cannot be read fails closed, one writer at
a time holds the registry, and a spike passes the same guard. The autosave→clone copy is atomic, so
a copy killed half-way leaves the old clone rather than a truncated one (N2).
"""
import argparse
import hashlib
import json
import os
import threading
import time
from pathlib import Path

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


# ============================================== F1 · Mu's own writers re-record the clone
# audit-c1 M-2160 F1, JR's D36: the league office, the season loop's ingest and `facescan_build
# save` are Mu's sanctioned writers. After their verified write they re-record the clone, so the
# next job reads `unchanged` and the guard keeps refusing only a FOREIGN change.

def test_the_league_office_re_records_the_clone_it_replaced(tmp_path, notices, registry):
    """The real `league_office.run` over a TUNE clone: its replacement becomes the guard's record."""
    from pipeline import league_office as lo
    from tests.test_league_office import FakeCursor, _release_deps, snapshot

    saves = tmp_path / "saves"
    saves.mkdir()
    clone = saves / "CAREER-TUNE-X"
    clone.write_bytes(b"ORIGINAL SAVE")
    jobs.write_save_sha(registry, "CAREER-TUNE-X", sha(clone), status="ok", job="advance",
                        run_dir="/earlier")

    deps = _release_deps()
    cur = FakeCursor()
    deps.snap, deps.cur = snapshot(), cur
    deps.seen["save"] = str(clone)
    out = []
    lo.run(cur, snapshot(), str(clone), "auto", deps=deps, out=out.append,
           confirm_franchise_closed=True)

    assert clone.read_bytes() == b"WRITTEN COPY"                 # the league office wrote the clone
    written = sha(clone)
    receipt = json.loads(out[-1])
    assert receipt["status"] == "WRITTEN" and receipt["save_sha256"] == written
    assert receipt["save_sha_job"] == "league-office"
    recorded = jobs.read_save_shas(registry)["CAREER-TUNE-X"]
    assert recorded["sha256"] == written and recorded["job"] == "league-office"
    state, why = jobs.clone_sha_state(make_pilot(tmp_path / "run", fake_madden()[0]),
                                      "CAREER-TUNE-X", clone)
    assert why is None and state["answer"] == "unchanged"


def test_the_league_office_leaves_a_managed_save_unrecorded(tmp_path, notices, registry):
    """`CAREER-MU*` is driven in place, not guarded (P7-00e): the league office records no sha."""
    from pipeline import league_office as lo
    from tests.test_league_office import FakeCursor, _release_deps, snapshot

    saves = tmp_path / "saves"
    saves.mkdir()
    managed = saves / "CAREER-MU2026"
    managed.write_bytes(b"ORIGINAL SAVE")
    deps = _release_deps()
    cur = FakeCursor()
    deps.snap, deps.cur = snapshot(), cur
    out = []
    lo.run(cur, snapshot(), str(managed), "auto", deps=deps, out=out.append,
           confirm_franchise_closed=True)
    assert managed.read_bytes() == b"WRITTEN COPY"
    assert "save_sha256" not in json.loads(out[-1])
    assert not registry.exists() or "CAREER-MU2026" not in jobs.read_save_shas(registry)


def test_the_league_office_reports_a_registry_it_cannot_read(tmp_path, notices, registry):
    """A write never fails because the registry is broken, and it never talks over that file (F3)."""
    from pipeline import league_office as lo
    from tests.test_league_office import FakeCursor, _release_deps, snapshot

    saves = tmp_path / "saves"
    saves.mkdir()
    clone = saves / "CAREER-TUNE-X"
    clone.write_bytes(b"ORIGINAL SAVE")
    corrupt = '{"CAREER-TUNE-OTHER": {"sha256": "' + "c" * 64 + '"}, "CAREER-TUNE-X": {"sha256": "ab'
    registry.write_text(corrupt)
    deps = _release_deps()
    cur = FakeCursor()
    deps.snap, deps.cur = snapshot(), cur
    out = []
    lo.run(cur, snapshot(), str(clone), "auto", deps=deps, out=out.append,
           confirm_franchise_closed=True)
    receipt = json.loads(out[-1])
    assert receipt["status"] == "WRITTEN" and clone.read_bytes() == b"WRITTEN COPY"
    assert str(registry) in receipt["save_sha_error"]
    assert registry.read_text() == corrupt                      # never replaced by one entry


def test_a_sanctioned_reseed_takes_the_next_advance_to_unchanged(tmp_path, notices, registry,
                                                                  monkeypatch):
    """audit-c1's acceptance test as written: advance → sanctioned replace → advance is ok/unchanged."""
    saves, clone = saves_with_clone(tmp_path)
    auto = saves / "CAREER-TUNE-X-AUTOSAVE"
    headers = {b"week1": 1, b"w2": 2, b"the league office's verified write": 2, b"w3": 3}
    monkeypatch.setattr(jobs, "_save_header",
                        lambda path: {"year": 2026, "phase": "WEEK",
                                      "week": headers[Path(path).read_bytes()]})
    real_sim = jobs._sim_one_week
    writes = iter((b"w2", b"w3"))

    def sim(pilot, timeout=jobs.ADVANCE_STOP_TIMEOUT, fingerprint=None):
        result = real_sim(pilot, timeout=timeout, fingerprint=fingerprint)
        auto.write_bytes(next(writes))
        return result

    monkeypatch.setattr(jobs, "_sim_one_week", sim)
    first = jobs.advance(make_pilot(tmp_path / "run-1", fake_madden(tiles=("TUNE-X",))[0]),
                         save="CAREER-TUNE-X", watcher=lambda: False, folder=saves)
    assert first["status"] == "ok" and first["save_sha"]["answer"] == "first"

    clone.write_bytes(b"the league office's verified write")
    sanctioned = sha(clone)
    assert jobs.record_save_sha("CAREER-TUNE-X", clone, status="ok",
                                job="league-office") == sanctioned

    second = jobs.advance(make_pilot(tmp_path / "run-2", fake_madden(tiles=("TUNE-X",))[0]),
                          save="CAREER-TUNE-X", watcher=lambda: False, folder=saves)
    assert second["status"] == "ok", second
    assert second["save_sha"]["answer"] == "unchanged"
    assert second["save_sha"]["previous"] == sanctioned


def test_a_season_loop_runs_through_the_league_office_without_allow_changed_save(
        tmp_path, notices, registry, monkeypatch):
    """The loop's own step: advance → ingest (the sanctioned write) → advance, no escape flag."""
    import types

    from engines.tuning import season_loop as L

    saves, clone = saves_with_clone(tmp_path)
    jobs.write_save_sha(registry, "CAREER-TUNE-X", sha(clone), status="ok", job="clone-save")
    answers, commands, writes = [], [], []

    def fake_advance(run, *, runner=None, python=None, run_dir=None, allow_changed_save=False):
        # `walk_season` always hands the escape flag through; this walk must leave it off. The
        # signature was never updated when the flag landed, so this test failed with a TypeError
        # on main (fixed in the M-3229 batch, which owns the madden-pilot tests).
        assert allow_changed_save is False
        state, why = jobs.clone_sha_state(_Shim(run_dir), "CAREER-TUNE-X", clone)
        answers.append(state["answer"])
        if why:                                   # what the pilot's guard would have returned
            return {"status": "refused", "why": why}
        clone.write_bytes(clone.read_bytes() + b"+one stop")       # the pilot's own write
        jobs.record_save_sha("CAREER-TUNE-X", clone, status="ok", job="advance")   # what its wrapper does
        writes.append("advance")
        phase = "WEEK" if len(answers) < 4 else "PRESEASON"
        return {"status": "ok", "to": {"phase": phase, "week": len(answers)}}

    def runner(cmd, **kw):
        commands.append([str(c) for c in cmd])
        if "pipeline.watch_save" in cmd:               # the ingest is the sanctioned write
            before = jobs.sha256_file(clone)           # the sha the league office reads before it writes
            clone.write_bytes(b"the league office's decisions")
            jobs.record_save_sha("CAREER-TUNE-X", clone, status="ok", job="league-office",
                                 expect_before=before)
            writes.append("league-office")
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(L, "advance", fake_advance)
    stops = L.walk_season("X", runner=runner, python="py", max_weeks=5,
                          saves_dir=str(saves))
    assert len(stops) == 4 and all(s["status"] == "ok" for s in stops)
    assert answers == ["unchanged"] * 4, answers                  # every advance read unchanged
    assert not any("--allow-changed-save" in " ".join(c) for c in commands)
    # each stop is advance → league office → advance …, and the season's last stop is not ingested
    # (the caller does that), so its own advance leaves the final record
    assert writes == ["advance", "league-office"] * 3 + ["advance"], writes
    recorded = jobs.read_save_shas(registry)["CAREER-TUNE-X"]
    assert recorded["job"] == "advance" and recorded["sha256"] == jobs.sha256_file(clone)


class _Shim:
    """The little a guard needs from a caller: where its run dir is (no dry run)."""

    def __init__(self, run_dir):
        self.run_dir = str(run_dir) if run_dir is not None else None
        self.dry_run = False


def test_facescan_save_records_the_clone_it_wrote(tmp_path, notices, registry, monkeypatch):
    """`facescan_build save` writes a TUNE clone of its own: it re-records it after its writer."""
    from tests.test_facescan_build import _cohort, _player
    from tools import facescan_build as fb

    saves = tmp_path / "saves"
    saves.mkdir()
    (saves / "CAREER-TUNE-X").write_bytes(b"source")
    out_path = saves / "CAREER-TUNE-X-FACES"
    cohort = _cohort(tmp_path, [_player(101, "Keith Abney", tmp_path / "101.png")])

    def run(argv, **kw):
        assert "--out" in argv
        out_path.write_bytes(b"the written clone")
        return type("P", (), {"returncode": 0, "stdout": "ok", "stderr": ""})()

    monkeypatch.setattr(fb.subprocess, "run", run)
    summary = fb.save_cohort(cohort, saves_dir=saves, save="CAREER-TUNE-X",
                             out="CAREER-TUNE-X-FACES", edits_path=tmp_path / "edits.json",
                             manifest_path=tmp_path / "manifest.json")
    assert summary["applied"] is True and summary["save_sha256"] == sha(out_path)
    assert jobs.read_save_shas(registry)["CAREER-TUNE-X-FACES"]["sha256"] == sha(out_path)


# ============================================== F2 · a crash records what the run left
def test_a_crash_records_crashed_so_the_next_run_is_unchanged(tmp_path, notices, registry):
    """audit-c1 M-2160 F2: the wrapper's record happens on any exception, not only a PilotStop."""
    saves, clone = saves_with_clone(tmp_path)

    @jobs.job("toy-crash")
    def crash_after_writing(pilot, progress=None):
        clone.write_bytes(b"half a week")          # the in-job copy already happened
        raise RuntimeError("the driver died")

    pilot = make_pilot(tmp_path / "run-1", fake_madden()[0])
    assert jobs.clone_sha_state(pilot, "CAREER-TUNE-X", clone)[1] is None   # it got past the guard
    with pytest.raises(RuntimeError):
        crash_after_writing(pilot)

    recorded = json.loads(registry.read_text())["CAREER-TUNE-X"]
    assert recorded["sha256"] == sha(clone) and recorded["status"] == "crashed"
    assert not (tmp_path / "run-1" / "result.json").exists()      # a crash writes no receipt
    state, why = jobs.clone_sha_state(make_pilot(tmp_path / "run-2", fake_madden()[0]),
                                      "CAREER-TUNE-X", clone)
    assert why is None and state["answer"] == "unchanged"


def test_a_crashed_step_records_what_it_left(tmp_path, notices, registry, monkeypatch):
    """The same rule on the stepped verbs, which are several CLI calls on one clone."""
    from tools.madden_pilot import __main__ as cli
    from tools.madden_pilot import step_advance

    saves, clone = saves_with_clone(tmp_path)
    monkeypatch.setenv("MADDEN_SAVES_DIR", str(saves))

    def boom(*a, **kw):
        clone.write_bytes(b"half a step")
        raise RuntimeError("driver died mid-step")

    monkeypatch.setattr(step_advance, "start_step_session", boom)
    args = argparse.Namespace(
        job="step-start", run_dir=None, save="CAREER-TUNE-X", dry_run=False, mode="advance",
        to=None, pack=None, managed=False, boundary="action", hold_seconds=None,
        ready_token=None, franchise=None, allow_changed_save=False)
    with pytest.raises(RuntimeError):
        cli._step_verb(args, tmp_path / "step", CAT, lambda *_: None)

    recorded = json.loads(registry.read_text())["CAREER-TUNE-X"]
    assert recorded["status"] == "crashed" and recorded["sha256"] == sha(clone)
    state, why = jobs.clone_sha_state(_Shim(tmp_path / "step"), "CAREER-TUNE-X", clone)
    assert why is None and state["answer"] == "unchanged"


# ======================================== F3 · a registry that cannot be read fails closed
def test_a_corrupt_registry_refuses_and_leaves_every_other_clone_alone(tmp_path, notices, registry):
    """audit-c1 M-2160 F3: `{}` on a truncated file made every clone `first` and wiped the others."""
    saves, clone = saves_with_clone(tmp_path)
    corrupt = ('{"CAREER-TUNE-OTHER": {"sha256": "' + "c" * 64 + '", "status": "ok"}, '
               '"CAREER-TUNE-X": {"sha256": "ab')
    registry.write_text(corrupt)
    fake, _ = fake_madden(tiles=("TUNE-X",))
    out = jobs.advance(make_pilot(tmp_path / "run", fake), save="CAREER-TUNE-X",
                       watcher=lambda: False, folder=saves)
    assert out["status"] == "refused", out
    assert str(registry) in out["why"] and "cannot be read" in out["why"]
    assert fake.keys == [] and fake.looks == 0                 # nothing was pressed or looked at
    assert out["save_sha"]["answer"] == "unreadable"
    assert registry.read_text() == corrupt                     # byte for byte, every entry kept
    with pytest.raises(jobs.SaveShasError):
        jobs.write_save_sha(registry, "CAREER-TUNE-X", sha(clone))
    assert registry.read_text() == corrupt                     # a write never replaces it


@pytest.mark.parametrize("content", [
    '{"CAREER-TUNE-X": "not an entry"}',                       # schema: the entry is not an object
    '[]',                                                      # schema: not a registry object
    '{"CAREER-TUNE-X": {"sha256": "not-a-digest"}}',           # schema: a broken sha256
])
def test_a_schema_invalid_registry_is_an_error_not_an_empty_one(tmp_path, notices, registry,
                                                                content):
    saves, clone = saves_with_clone(tmp_path)
    registry.write_text(content)
    state, why = jobs.clone_sha_state(_Shim(tmp_path / "run"), "CAREER-TUNE-X", clone)
    assert why is not None and str(registry) in why
    assert state["answer"] == "unreadable"
    assert registry.read_text() == content


def test_a_missing_registry_is_still_an_ordinary_first_run(tmp_path, notices, registry):
    """Fail closed is about a file that exists and cannot be read, not about having no file yet."""
    saves, clone = saves_with_clone(tmp_path)
    state, why = jobs.clone_sha_state(_Shim(tmp_path / "run"), "CAREER-TUNE-X", clone)
    assert why is None and state["answer"] == "first" and not registry.exists()


# ============================================================= F4 · one writer at a time
def test_two_writers_never_lose_each_other_s_entry(tmp_path, notices, registry, monkeypatch):
    """audit-c1 M-2160 F4: read-modify-write under one lock, so an interleaved writer is kept."""
    real = jobs.read_save_shas
    calls = {"n": 0}
    done = []

    def slow_read(path):
        calls["n"] += 1
        mine = real(path)                       # writer A reads before B starts
        if calls["n"] == 1:
            def other():
                jobs.write_save_sha(registry, "CAREER-TUNE-B", "b" * 64)
                done.append("b")
            thread = threading.Thread(target=other)
            thread.start()
            time.sleep(0.5)                     # B writes here unless A's lock makes it wait
        return mine

    monkeypatch.setattr(jobs, "read_save_shas", slow_read)
    jobs.write_save_sha(registry, "CAREER-TUNE-A", "a" * 64)
    for _ in range(50):
        if done:
            break
        time.sleep(0.05)
    assert done == ["b"]
    keys = sorted(jobs.read_save_shas(registry))
    assert keys == ["CAREER-TUNE-A", "CAREER-TUNE-B"], keys


# ==================================================== F5 · a spike passes the same guard
def test_spike_start_refuses_a_changed_clone_with_both_hashes(tmp_path, notices, registry):
    from tools.madden_pilot import spike
    from tests.test_madden_pilot_spike import FakePilot, brief_of

    folder = tmp_path / "saves"
    folder.mkdir()
    clone = folder / "CAREER-TUNE-SPIKE"
    clone.write_bytes(b"someone else wrote this")
    registry.write_text(json.dumps({"CAREER-TUNE-SPIKE": {"sha256": "0" * 64, "status": "ok",
                                                          "job": "advance"}}))
    state = tmp_path / "root" / "state.json"
    pilot = FakePilot(screen="FRANCHISE_LIST")
    guard, result = spike.start(brief_of(tmp_path, save="CAREER-TUNE-SPIKE"), pilot, state,
                                dry_run=False, watcher=lambda: False, saves_folder=folder)
    assert guard is None and result["ok"] is False
    assert "0" * 64 in result["refused"] and sha(clone) in result["refused"]
    assert "clone-save a fresh one" in result["refused"]
    assert result["save_sha256"] == sha(clone)
    assert pilot.looks == 0 and not state.exists()


def test_spike_start_records_an_unchanged_clone_and_the_receipt_carries_it(tmp_path, notices,
                                                                         registry):
    from tools.madden_pilot import spike
    from tests.test_madden_pilot_spike import FakePilot, brief_of

    folder = tmp_path / "saves"
    folder.mkdir()
    clone = folder / "CAREER-TUNE-SPIKE"
    clone.write_bytes(b"save")
    jobs.write_save_sha(registry, "CAREER-TUNE-SPIKE", sha(clone), status="ok", job="advance")
    state = tmp_path / "root" / "state.json"
    pilot = FakePilot(screen="FRANCHISE_LIST")

    def load():
        pilot.loaded_franchise = "TUNE-SPIKE"

    guard, result = spike.start(brief_of(tmp_path, save="CAREER-TUNE-SPIKE"), pilot, state,
                                dry_run=False, watcher=lambda: False, saves_folder=folder,
                                launch=lambda: None, load=load, describe_fn=lambda png: None)
    assert guard is not None and result["ok"] is True, result
    assert result["save_sha256"] == sha(clone)
    assert result["save_sha"]["answer"] == "unchanged"
    recorded = jobs.read_save_shas(registry)["CAREER-TUNE-SPIKE"]
    assert recorded["sha256"] == sha(clone) and recorded["job"] == "spike-start"


def test_the_unreadable_registry_refusal_is_one_indexed_signature():
    """A fail-closed refusal is a named signature too, not one row per registry path (F3)."""
    from tools import madden_failures as mf
    why = ("CAREER-TUNE-DEMO: the clone-sha registry cannot be read (/tmp/one/.save_shas.json: not "
           "valid JSON (line 1 column 30)); nothing is written")
    other = why.replace("/tmp/one", "/somewhere/else")
    assert mf.mask(why) != "" and mf.classify("refused", mf.mask(why)) == \
        mf.classify("refused", mf.mask(other)), "two registry paths must be one signature"
    key, signature = mf.classify("refused", mf.mask(why))
    assert key == "refused-registry-unreadable", (key, signature)
    assert "refused-registry-unreadable" in mf.parse_guide()


# ===================== N1 · a sanctioned write never launders a foreign change (audit-10 M-2214)
# D36 lets Mu's own writers re-record the clone — but only the write **they** made. The record is
# compared with the clone's own pre-write sha, so a foreign edit that landed just before the write
# is not accepted as Mu's and the next job still refuses it.
def test_a_foreign_change_before_a_sanctioned_write_is_refused_not_recorded(tmp_path, notices,
                                                                          registry):
    saves, clone = saves_with_clone(tmp_path)
    recorded = sha(clone)
    jobs.write_save_sha(registry, "CAREER-TUNE-X", recorded, status="ok", job="advance")
    clone.write_bytes(b"someone else wrote this")           # between the advance and the write
    foreign = sha(clone)

    with pytest.raises(jobs.SaveShaForeignChange) as excinfo:
        jobs.record_save_sha("CAREER-TUNE-X", clone, status="ok", job="league-office",
                             expect_before=foreign)
    assert excinfo.value.expected == foreign and excinfo.value.found == recorded
    assert recorded in str(excinfo.value) and foreign in str(excinfo.value)
    # the evidence is kept: the registry still says what the last run left...
    assert jobs.read_save_shas(registry)["CAREER-TUNE-X"]["sha256"] == recorded
    # ...so the next job refuses the foreign change with both hashes named
    state, why = jobs.clone_sha_state(_Shim(tmp_path / "run"), "CAREER-TUNE-X", clone)
    assert why is not None and state["answer"] == "changed"
    assert recorded in why and foreign in why


def test_a_sanctioned_write_that_finds_its_own_record_still_re_records(tmp_path, notices, registry):
    """D36 as written: the writer's input is the registry's record, so its output is recorded."""
    saves, clone = saves_with_clone(tmp_path)
    before = sha(clone)
    jobs.write_save_sha(registry, "CAREER-TUNE-X", before, status="ok", job="advance")
    clone.write_bytes(b"the league office's verified write")

    left = jobs.record_save_sha("CAREER-TUNE-X", clone, status="ok", job="league-office",
                                expect_before=before)
    assert left == sha(clone)
    assert jobs.read_save_shas(registry)["CAREER-TUNE-X"]["sha256"] == left
    state, why = jobs.clone_sha_state(_Shim(tmp_path / "run"), "CAREER-TUNE-X", clone)
    assert why is None and state["answer"] == "unchanged"


def test_the_league_office_does_not_record_a_foreign_change_made_before_its_write(
        tmp_path, notices, registry):
    """The real `lo.run`: the write is not blocked, but it does not bless bytes it did not read."""
    from pipeline import league_office as lo
    from tests.test_league_office import FakeCursor, _release_deps, snapshot

    saves = tmp_path / "saves"
    saves.mkdir()
    clone = saves / "CAREER-TUNE-X"
    clone.write_bytes(b"ORIGINAL SAVE")
    recorded = sha(clone)
    jobs.write_save_sha(registry, "CAREER-TUNE-X", recorded, status="ok", job="advance")
    clone.write_bytes(b"FOREIGN SAVE")                      # between the advance and the office
    foreign = sha(clone)

    deps = _release_deps()
    cur = FakeCursor()
    deps.snap, deps.cur = snapshot(), cur
    deps.seen["save"] = str(clone)
    out = []
    lo.run(cur, snapshot(), str(clone), "auto", deps=deps, out=out.append,
           confirm_franchise_closed=True)

    receipt = json.loads(out[-1])
    assert receipt["status"] == "WRITTEN" and clone.read_bytes() == b"WRITTEN COPY"
    # the foreign bytes are not the record, and the receipt names what was expected and found
    assert jobs.read_save_shas(registry)["CAREER-TUNE-X"]["sha256"] == recorded
    assert receipt["save_sha_foreign_change"] == {"expected": foreign, "found": recorded}
    assert foreign in receipt["save_sha_error"] and recorded in receipt["save_sha_error"]
    assert "save_sha256" not in receipt
    state, why = jobs.clone_sha_state(make_pilot(tmp_path / "run", fake_madden()[0]),
                                      "CAREER-TUNE-X", clone)
    assert why is not None and state["answer"] == "changed"


def test_a_foreign_change_before_a_no_op_ingest_is_still_refused(tmp_path, notices, registry):
    """The season loop's own record laundered an ingest that wrote nothing (audit-c1 F1 hole)."""
    import types

    from engines.tuning import season_loop as L

    saves, clone = saves_with_clone(tmp_path)
    recorded = sha(clone)
    jobs.write_save_sha(registry, "CAREER-TUNE-X", recorded, status="ok", job="advance")
    clone.write_bytes(b"someone else wrote this")           # between the advance and the ingest
    foreign = sha(clone)
    commands = []

    def runner(cmd, **kw):
        commands.append([str(c) for c in cmd])
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")     # a no-op ingest

    L.ingest("X", runner=runner, python="py", saves_dir=str(saves))
    assert any("pipeline.watch_save" in c for c in commands)
    # the loop records nothing at all: the league office records its own write
    assert jobs.read_save_shas(registry)["CAREER-TUNE-X"]["sha256"] == recorded
    state, why = jobs.clone_sha_state(_Shim(tmp_path / "run"), "CAREER-TUNE-X", clone)
    assert why is not None and state["answer"] == "changed" and foreign in why


# =============================== N2 · the AUTOSAVE→clone copy is atomic (audit-10 M-2214)
# A copy in place truncates the clone, so a Ctrl-C plus F2's `crashed` record blesses a prefix of
# the autosave. The copy goes to `<save>.mu-tmp` and is renamed into place, so an interrupted one
# leaves the clone exactly as it was.
def _half_a_copy(src, dst, *, follow_symlinks=True):
    """`shutil.copyfile`, interrupted after 10 bytes — a killed copy's own shape.

    Patched at `copyfile`, not `copyfileobj`: on Linux `copyfile` copies with `copy_file_range`
    and never calls `copyfileobj`, so that hook would let a whole copy through on this box."""
    Path(dst).write_bytes(Path(src).read_bytes()[:10])
    raise KeyboardInterrupt


def _newer_autosave(saves, body_old=b"OLD" * 400, body_new=b"NEW" * 400):
    clone = saves / "CAREER-TUNE-X"
    clone.write_bytes(body_old)
    auto = saves / "CAREER-TUNE-X-AUTOSAVE"
    auto.write_bytes(body_new)
    later = time.time() + 60
    os.utime(auto, (later, later))
    return clone, auto


def test_an_interrupted_copy_leaves_the_clone_whole_and_no_temp(tmp_path, monkeypatch):
    saves, _ = saves_with_clone(tmp_path)
    clone, auto = _newer_autosave(saves)
    monkeypatch.setattr(jobs.shutil, "copyfile", _half_a_copy)

    with pytest.raises(KeyboardInterrupt):
        jobs.replace_with_copy(auto, clone)
    assert clone.read_bytes() == b"OLD" * 400                 # never a prefix of the autosave
    assert not list(saves.glob("*.mu-tmp")), "an interrupted copy leaves no temp behind"


def test_a_whole_copy_is_the_autosave_and_leaves_no_temp(tmp_path):
    saves, _ = saves_with_clone(tmp_path)
    clone, auto = _newer_autosave(saves)
    jobs.replace_with_copy(auto, clone)
    assert clone.read_bytes() == b"NEW" * 400
    assert clone.stat().st_mtime == auto.stat().st_mtime       # copy2's metadata survives the rename
    assert not list(saves.glob("*.mu-tmp"))


def test_an_interrupted_catch_up_copy_leaves_the_clone_whole(tmp_path, monkeypatch):
    saves, _ = saves_with_clone(tmp_path)
    clone, auto = _newer_autosave(saves)
    monkeypatch.setattr(jobs.shutil, "copyfile", _half_a_copy)
    with pytest.raises(KeyboardInterrupt):
        jobs._save_copy(clone, auto)
    assert clone.read_bytes() == b"OLD" * 400
    assert not list(saves.glob("*.mu-tmp"))


def test_an_interrupted_stepped_copy_leaves_the_clone_whole(tmp_path, monkeypatch):
    from tools.madden_pilot import step_advance

    saves, _ = saves_with_clone(tmp_path)
    clone, auto = _newer_autosave(saves)
    monkeypatch.setattr(jobs.shutil, "copyfile", _half_a_copy)
    monkeypatch.setattr(jobs, "_save_header",
                        lambda path: {"year": 2026, "phase": "WEEK",
                                      "week": 2 if Path(path).name.endswith("-AUTOSAVE") else 1})
    with pytest.raises(KeyboardInterrupt):
        step_advance._copy_autosave("CAREER-TUNE-X", folder=saves)
    assert clone.read_bytes() == b"OLD" * 400
    assert not list(saves.glob("*.mu-tmp"))
