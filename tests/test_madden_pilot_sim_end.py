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
