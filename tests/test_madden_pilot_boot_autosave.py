"""M-5254 F2: boot-game's load branch must verify the named save, not a run-ahead -AUTOSAVE.

The tile loads the named save (M-3316 LOW-10, D4b), so a newer ``-AUTOSAVE`` in the folder must not
false-stop a correct boot-game load. No PC and no database: a scripted fake Madden and a scripted
save header.
"""
import os
import time

import pytest

from tests.test_madden_pilot_jobs import fake_madden, make_pilot
from tools.madden_pilot import jobs


@pytest.fixture
def notices(monkeypatch):
    sent = []
    monkeypatch.setattr("pipeline.notify.notify", lambda msg, **kw: sent.append((msg, kw)) or True)
    return sent


@pytest.fixture(autouse=True)
def no_real_watcher(monkeypatch):
    monkeypatch.setattr(jobs, "watcher_running", lambda: False)


def test_boot_game_load_ignores_run_ahead_autosave(tmp_path, notices, monkeypatch):
    folder = tmp_path / "saves"
    folder.mkdir()
    named = folder / "CAREER-TUNE-X"
    autosave = folder / "CAREER-TUNE-X-AUTOSAVE"
    named.write_bytes(b"named")
    autosave.write_bytes(b"auto")
    now = time.time()
    os.utime(named, (now - 100, now - 100))
    os.utime(autosave, (now, now))

    monkeypatch.setattr(jobs, "_guard_clone_sha", lambda *a, **k: None)
    monkeypatch.setattr(
        jobs, "_save_header",
        lambda path: {"year": 2026, "phase": "WEEK",
                      "week": 7 if str(path).endswith("-AUTOSAVE") else 1},
    )
    fake, _ = fake_madden(start="FRANCHISE_LIST", week=1, tiles=("TUNE-X",))
    pilot = make_pilot(tmp_path, fake)
    out = jobs.boot_game(pilot, save="CAREER-TUNE-X", watcher=lambda: False, folder=folder,
                         launch=False, managed=False, preflight=False)
    assert out["status"] == "ok", out
    assert out["screen"] == "GAME_PREGAME_READY"
    week_check = next(c for c in out["screen_checks"] if c["check"] == "game-week")
    assert week_check["save_week"] == 1
    assert not (tmp_path / "handback.json").exists()
    assert not (tmp_path / "stop.json").exists()
