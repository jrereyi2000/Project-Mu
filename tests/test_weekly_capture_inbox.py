"""The weekly run's inbox step (FRONT_OFFICE_INBOX_PLAN.md §2.10; U1): step_inbox runs right after step_gm and a
failure only logs."""
import pytest

from pipeline import weekly_capture as wc

# Every step `run_weekly_engines` calls, stubbed so this file never reaches a real connection. `step_media_voters`
# is named explicitly (audit F9 follow-up): U3 added the shadow-ballot step, and a stub list that does not name it
# lets the call through to `psycopg.connect`, which the conftest live-DB guard must be able to raise into. Keep this
# list in step with the function, never implicit.
STEPS = ("step_engines", "step_gm", "step_inbox", "step_street_fa", "step_scouting", "step_season_archive",
         "step_gm_hot_seat", "step_coach_hot_seat", "step_media_voters")


def test_the_stub_list_names_the_report_only_steps_that_open_their_own_connection():
    assert "step_media_voters" in STEPS
    assert all(hasattr(wc, name) for name in STEPS)


@pytest.fixture
def calls(monkeypatch):
    seen = []
    for name in STEPS:
        monkeypatch.setattr(wc, name, lambda season, _n=name: seen.append(_n))
    return seen


@pytest.mark.parametrize("mode", ["weekly", "playoff"])
def test_step_inbox_runs_after_step_gm(calls, mode):
    wc.run_weekly_engines(2026, mode=mode, log_fn=lambda m: None)
    assert calls.index("step_inbox") == calls.index("step_gm") + 1
    assert calls.index("step_inbox") < calls.index("step_scouting")


def test_postgame_runs_no_inbox(calls):
    wc.run_weekly_engines(2026, mode="postgame", log_fn=lambda m: None)
    assert "step_inbox" not in calls and "step_gm" not in calls


def test_step_inbox_delegates_to_the_engine(monkeypatch):
    import engines.inbox.scan as scan
    got = []
    monkeypatch.setattr(scan, "step_inbox", lambda season, log_fn=None: got.append(season) or {"created": 0})
    assert wc.step_inbox(2026) == {"created": 0} and got == [2026]


def test_step_inbox_errors_are_logged(monkeypatch):
    import engines.inbox.scan as scan
    logs = []

    def boom(season, log_fn=None):
        raise RuntimeError("inbox broke")
    monkeypatch.setattr(scan, "step_inbox", boom)
    monkeypatch.setattr(wc, "log", logs.append)
    assert wc.step_inbox(2026) is None
    assert any("Inbox skipped" in m and "inbox broke" in m for m in logs)
