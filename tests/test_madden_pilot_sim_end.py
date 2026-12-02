"""`sim-season --to regular-season-end` proves the season twice (audit-cp M-3177 R1).

The week-18 header is evidence only when the run also simmed enough weeks to reach it: one advance
is one week, so a season that began at week S cannot be over before S + weeks simmed has passed week
18 (that is 19, the postseason). `d48-rb-route-probe/iter_0000/pilot_1` read its week-13 hub as
"WEEK 18" one advance after `WEEK 12`; the header proof alone accepted the jump, the mtime fallback
walked the header into POSTSEASON, and the run reported `ok` on a season only 10 advances old. The
parent accepts that run; the test below is red there.

The complete cases are pinned beside the rule in `tests/test_madden_pilot_jobs.py`
(`test_sim_regular_season_end_is_proved_by_the_week_18_header` and
`test_sim_regular_season_end_stops_on_phase_change`), which stay green.

No PC, no database: a scripted fake Madden and a scripted header sequence.
"""
import pytest

from tools.madden_pilot import jobs
from tests.test_madden_pilot_jobs import fake_madden, make_pilot, result_json


@pytest.fixture
def notices(monkeypatch):
    sent = []
    monkeypatch.setattr("pipeline.notify.notify", lambda msg, **kw: sent.append((msg, kw)) or True)
    return sent


@pytest.fixture(autouse=True)
def no_real_watcher(monkeypatch):
    monkeypatch.setattr(jobs, "watcher_running", lambda: False)


def test_a_week_13_hub_read_as_18_no_longer_ends_the_regular_season(tmp_path, notices, monkeypatch):
    """Start at week 4, read weeks 5..12, then one advance reads "WEEK 18" (the OCR slip) and the
    next look reads nothing, so the inferred week 19 becomes POSTSEASON. The last week read is 18 —
    the parent's only proof — but 4 + 10 advances cannot have reached week 19, so the run hands
    back instead of reporting `ok`."""
    fake, _ = fake_madden(week=4)
    p = make_pilot(tmp_path, fake)
    heads = [{"year": 2026, "phase": "WEEK", "week": week}
             for week in (4, 5, 6, 7, 8, 9, 10, 11, 12, 18)]
    heads.append(None)                       # the look after the slip reads nothing
    monkeypatch.setattr(jobs, "_week_now",
                        lambda pilot, allow_unreadable=False: heads.pop(0) if heads else None)
    monkeypatch.setattr(jobs, "_save_header", lambda path: None)
    out = jobs.sim_season(p, save="CAREER-TUNE-X", to="regular-season-end", watcher=lambda: False,
                          folder=tmp_path / "none")
    assert out["status"] == "stopped" and out["kind"] == "Stuck", out
    assert "regular season is not complete" in out["reason"], out["reason"]
    assert "week 18" in out["reason"], out["reason"]          # the header proof it did carry
    assert "10 advance(s)" in out["reason"], out["reason"]    # ... and the one it failed
    assert result_json(tmp_path)["status"] == "stopped"


def test_the_start_week_comes_from_the_save_when_the_hub_reads_it_low(tmp_path, notices, monkeypatch):
    """M-3228 F2 (audit-c1 M-3298 §4): a slipped start week hands a complete season back.

    `p5loopd/week_05/0021` and `week_01-6/0022` read `WEEK 1` where the save held 7. The proof is
    `start_week + weeks >= 19`, so a start read one week low is one advance short at the end: the
    run sims the whole season (week 7 → the postseason, 12 advances) and then refuses to call it
    done. The save's own header is the start week; the hub is only the fallback.
    """
    fake, _ = fake_madden(week=7)
    p = make_pilot(tmp_path, fake)
    monkeypatch.setattr(jobs, "_save_header", lambda path: {"year": 2026, "phase": "WEEK", "week": 7})
    heads = [{"year": 2021, "phase": "WEEK", "week": 1}]           # the start read, slipped from 7
    heads += [{"year": 2026, "phase": "WEEK", "week": week} for week in range(8, 19)]
    heads.append({"year": None, "phase": "WILDCARD", "week": None})
    monkeypatch.setattr(jobs, "_week_now",
                        lambda pilot, allow_unreadable=False: heads.pop(0) if heads else
                        {"year": None, "phase": "WILDCARD", "week": None})
    out = jobs.sim_season(p, save="CAREER-TUNE-X", to="regular-season-end", watcher=lambda: False,
                          folder=tmp_path / "none")
    assert out["status"] == "ok", out
    assert out["start_week"] == 7 and out["weeks_simmed"] == 12, out


def test_start_week_ignores_run_ahead_autosave_on_load_path(tmp_path, notices, monkeypatch):
    """M-3316 LOW-10 (audit-c1 repro_start_week.py S7): on the load path the tile loads the named save,
    not a newer autosave ahead of it. Named save WEEK 1 + newer autosave WEEK 7 + hub reads 1..12 then
    slips '18' and None (truly week 13 after 12 advances) must stop as incomplete."""
    import os
    import time

    folder = tmp_path / "saves"
    folder.mkdir()
    sp = folder / "CAREER-TUNE-X"
    ap = folder / "CAREER-TUNE-X-AUTOSAVE"
    sp.write_bytes(b"named")
    ap.write_bytes(b"auto")
    now = time.time()
    os.utime(sp, (now - 100, now - 100))
    os.utime(ap, (now, now))

    monkeypatch.setattr(jobs, "_guard_clone_sha", lambda *a, **k: None)
    fake, _ = fake_madden(week=1)
    p = make_pilot(tmp_path, fake)
    heads = [{"year": 2026, "phase": "WEEK", "week": w} for w in range(1, 13)]
    heads += [{"year": 2026, "phase": "WEEK", "week": 18}, None]
    popped = []

    def week_now(pilot, allow_unreadable=False):
        popped.append(1)
        return heads.pop(0) if heads else None

    monkeypatch.setattr(jobs, "_week_now", week_now)
    monkeypatch.setattr(
        jobs, "_save_header",
        lambda path: (
            {"year": 2026, "phase": "WEEK", "week": 7 if str(path).endswith("-AUTOSAVE") else 1}
            if len(popped) <= 1 else None
        ),
    )
    out = jobs.sim_season(p, save="CAREER-TUNE-X", to="regular-season-end", watcher=lambda: False,
                          folder=folder, preflight=False)
    assert out["status"] == "stopped", out
    assert out["start_week"] == 1, out
    assert "cannot pass week 18" in out["reason"], out["reason"]
