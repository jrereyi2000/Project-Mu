"""The GM agents' offseason stage, driven by the league office (M-3299).

Pure: standalone functions with fakes / monkeypatches, no database.
"""
from engines import gm_trade_engine as ge


def test_the_league_office_stage_map_covers_every_stop():
    assert ge.LEAGUE_STAGE_GM_STAGE["OFFSEASON_START"] == 1          # the post-Super Bowl stage
    assert ge.LEAGUE_STAGE_GM_STAGE["RESIGN"] == 2
    assert ge.LEAGUE_STAGE_GM_STAGE["FREE_AGENCY"] == 3
    assert ge.LEAGUE_STAGE_GM_STAGE["COMBINE"] == 3                  # the third free-agency wave
    assert ge.LEAGUE_STAGE_GM_STAGE["DRAFT"] == 4
    assert ge.LEAGUE_STAGE_GM_STAGE["UDFA"] == 4                     # closes out the draft
    assert ge.LEAGUE_STAGE_GM_STAGE["CUTDOWN"] == 5
    assert ge.LEAGUE_STAGE_GM_STAGE["PRESEASON"] == 5
    # every stage the engine has is reachable, and no step points past the last one
    assert set(ge.LEAGUE_STAGE_GM_STAGE.values()) == set(range(1, len(ge.OFFSEASON_STAGES) + 1))
    # regular-season and playoff stops have no GM offseason stage
    assert "REGULAR_WEEK" not in ge.LEAGUE_STAGE_GM_STAGE and "PLAYOFF_WEEK" not in ge.LEAGUE_STAGE_GM_STAGE


class _Cur:
    def execute(self, *a, **k):
        return None


def _runner(monkeypatch, *, window, stage, want):
    """Point the engine at a fake league: window/stage read from vars, run_week records the stages it is given."""
    calls = []
    state = {"window": window, "stage": stage}
    monkeypatch.setattr(ge, "league_window", lambda cur: state["window"])
    monkeypatch.setattr(ge, "read_stage", lambda cur, season: state["stage"])

    def fake_run_week(cur, season, week, **kw):
        calls.append((season, week, kw.get("stage")))
        state["stage"] = kw.get("stage")                 # write_stage's effect
        return {"proposals": [], "expired": [], "rechecked": [], "talks": {}}

    monkeypatch.setattr(ge, "run_week", fake_run_week)
    logs = []
    ran = ge.run_league_office_stage(_Cur(), want, log=logs.append)
    return calls, ran, logs


def test_it_runs_the_stage_the_stop_closes_out(monkeypatch):
    calls, ran, _ = _runner(monkeypatch, window=(2036, 24, "OFFSEASON"), stage=None, want="OFFSEASON_START")
    assert calls == [(2036, 24, 1)] and [n for n, _ in ran] == [1]


def test_it_is_idempotent_per_stage(monkeypatch):
    calls, ran, _ = _runner(monkeypatch, window=(2036, 26, "OFFSEASON"), stage=3, want="FREE_AGENCY")
    assert calls == [] and ran == []                              # stage 3 already ran at this stop


def test_it_catches_up_a_stage_the_office_never_stopped_at(monkeypatch):
    # COMBINE (week 27) is also GM stage 3; if FREE_AGENCY never ran, the stop catches it up. A jump of two
    # stages runs them one at a time, so each one's stage flag and budget are its own.
    calls, ran, _ = _runner(monkeypatch, window=(2036, 27, "OFFSEASON"), stage=1, want="COMBINE")
    assert [c[2] for c in calls] == [2, 3] and [n for n, _ in ran] == [2, 3]
    calls, ran, _ = _runner(monkeypatch, window=(2036, 31, "OFFSEASON"), stage=None, want="CUTDOWN")
    assert [c[2] for c in calls] == [1, 2, 3, 4, 5]               # a fresh database catches all five up in order


def test_nothing_runs_outside_the_offseason(monkeypatch):
    calls, ran, logs = _runner(monkeypatch, window=(2036, 5, "IN_SEASON"), stage=None, want="OFFSEASON_START")
    assert calls == [] and ran == []
    assert any("isn't in the offseason" in m for m in logs)


def test_a_regular_season_stop_has_no_stage(monkeypatch):
    calls, ran, _ = _runner(monkeypatch, window=(2036, 5, None), stage=None, want="REGULAR_WEEK")
    assert calls == [] and ran == []


def test_the_league_office_hook_never_fails_the_stage(monkeypatch):
    import pipeline.league_office as lo

    def boom(*a, **k):
        raise RuntimeError("engine broke")

    monkeypatch.setattr(ge, "run_league_office_stage", boom)
    warnings = []

    class Log:
        def warning(self, msg, *a):
            warnings.append(msg % a if a else msg)

        def info(self, *a, **k):
            pass

    monkeypatch.setattr(lo, "log", Log())

    class Conn:
        def rollback(self):
            pass

    class C:
        connection = Conn()

    assert lo.plan_gm_offseason_stage(C(), "OFFSEASON_START") == []
    assert any("GM offseason stage skipped" in w for w in warnings)
