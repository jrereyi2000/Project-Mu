"""Direct offline tests for engines/popularity_engine.py: POP formula, TWI/win_pct defaults, hardware bump cap,
clamp, rounding, update parameters, sorting and tier labels. No real database is opened."""
import re
from types import SimpleNamespace

import engines.popularity_engine as pe


class FakeCursor:
    def __init__(self, teams):
        self.teams = teams
        self.executions = []
        self.fetching_teams = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.executions.append((sql, params))
        if "SELECT t.id" in sql:
            self.fetching_teams = True
        elif "UPDATE team_seasons" not in sql:
            raise AssertionError(f"unexpected SQL in popularity engine test: {sql}")

    def fetchall(self):
        assert self.fetching_teams, "fetchall called before the teams SELECT"
        return list(self.teams)


class FakeConnection:
    def __init__(self, cursor):
        self.cursor_obj = cursor
        self.commits = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self):
        return self.cursor_obj

    def commit(self):
        self.commits += 1


class FakeDatabaseHandler:
    def __init__(self):
        self.db_conn_info = "fake-dsn"
        self.state_calls = 0
        self.current_league_state = (2020, 1)

    def get_current_league_state(self):
        self.state_calls += 1
        return self.current_league_state


def run_popularity(monkeypatch, teams, markets, bumps=None, *, season=2028, league_season=2020):
    cur = FakeCursor(teams)
    conn = FakeConnection(cur)
    connect_calls = []

    def fake_connect(conninfo, *args, **kwargs):
        connect_calls.append((conninfo, args, kwargs))
        return conn

    market_calls = []

    def fake_market(name):
        market_calls.append(name)
        entry = markets.get(name, {"B": 50.0, "S_all_time": 50.0})
        return {"B": entry["B"], "S_all_time": entry["S_all_time"], "L": None, "D": None, "N": None}

    bumps_calls = []

    def fake_bumps(cur_arg, season_arg):
        bumps_calls.append((cur_arg, season_arg))
        return dict(bumps or {})

    class LeagueDB(FakeDatabaseHandler):
        def __init__(self):
            super().__init__()
            self.current_league_state = (league_season, 1)

    monkeypatch.setattr(pe, "DatabaseHandler", LeagueDB)
    monkeypatch.setattr(pe, "psycopg", SimpleNamespace(connect=fake_connect))
    monkeypatch.setattr(pe, "market", fake_market)
    monkeypatch.setattr(pe, "recent_hardware_bumps", fake_bumps)
    engine = pe.PopularityEngine()
    engine.calculate_popularity(season)
    return {
        "engine": engine, "cur": cur, "conn": conn, "connect_calls": connect_calls,
        "market_calls": market_calls, "bumps_calls": bumps_calls,
    }


def update_params(cur):
    return [params for sql, params in cur.executions if "UPDATE team_seasons" in sql]


def select_params(cur):
    return [params for sql, params in cur.executions if "SELECT t.id" in sql]


def test_exact_pop_formula_rounding_update_params_and_display(monkeypatch, capsys):
    # win_pct = 3/7 -> S_recent_base 42.857..., +10 bump -> 52.857...; H = .85*S + .15*60 = 53.92857...;
    # POP = .35*70 + .30*H + .35*80 = 68.67857... -> 68.68.
    out = run_popularity(
        monkeypatch,
        [(1, "Alpha", 80, 3, 4)],
        {"Alpha": {"B": 70.0, "S_all_time": 60.0}},
        bumps={1: 10},
        season=2028,
    )
    cur, conn = out["cur"], out["conn"]
    assert out["connect_calls"] == [("fake-dsn", (), {})]
    assert select_params(cur) == [(2028,)]
    assert update_params(cur) == [(68.68, 1, 2028)]
    assert conn.commits == 1
    assert out["bumps_calls"] == [(cur, 2028)]
    assert out["market_calls"] == ["Alpha"]
    assert out["engine"].db.state_calls == 0

    printed = capsys.readouterr().out
    assert "--- Calculating Franchise Popularity Index (POP) for Season 2028 ---" in printed
    assert "FINAL NFL FRANCHISE POPULARITY INDEX (POP)" in printed
    assert "POP: 68.68" in printed
    assert "B: 70.00" in printed
    assert "H: 53.93" in printed
    assert "TWI: 80.00" in printed
    assert "-> Ascending Sandbox" in printed


def test_twi_defaults_to_50_and_zero_games_defaults_to_fifty_percent(monkeypatch, capsys):
    out = run_popularity(
        monkeypatch,
        [(1, "NoTwi", None, 0, 0), (2, "ZeroTwi", 0, 0, 0)],
        {"NoTwi": {"B": 50.0, "S_all_time": 50.0}, "ZeroTwi": {"B": 50.0, "S_all_time": 50.0}},
        bumps={},
        season=2030,
    )
    # win_pct 0.5, S_recent 50, S_all_time 50 -> H 50; POP = .35*50 + .30*50 + .35*50 = 50.
    assert update_params(out["cur"]) == [(50.0, 1, 2030), (50.0, 2, 2030)]
    printed = capsys.readouterr().out
    assert printed.count("TWI: 50.00") == 2
    assert printed.count("POP: 50.00") == 2
    assert printed.count("H: 50.00") == 2


def test_hardware_bump_caps_s_recent_at_100(monkeypatch):
    # win_pct 18/20 = .9 -> base 90; +50 bump would be 140, capped to 100.
    # H = .85*100 + .15*20 = 88; POP = .35*60 + .30*88 + .35*70 = 21 + 26.4 + 24.5 = 71.90.
    out = run_popularity(
        monkeypatch,
        [(1, "Bumped", 70, 18, 2)],
        {"Bumped": {"B": 60.0, "S_all_time": 20.0}},
        bumps={1: 50},
        season=2027,
    )
    assert update_params(out["cur"]) == [(71.9, 1, 2027)]


def test_pop_clamped_to_0_and_100(monkeypatch, capsys):
    out = run_popularity(
        monkeypatch,
        [(1, "High", 200, 1, 0), (2, "Low", 10, 0, 1)],
        {"High": {"B": 100.0, "S_all_time": 100.0}, "Low": {"B": -50.0, "S_all_time": 0.0}},
        bumps={},
        season=2029,
    )
    # High: 35 + 30 + 70 = 135 -> 100. Low: -17.5 + 0 + 3.5 = -14 -> 0.
    assert update_params(out["cur"]) == [(100.0, 1, 2029), (0.0, 2, 2029)]
    printed = capsys.readouterr().out
    assert "POP: 100.00" in printed
    assert "POP:  0.00" in printed
    assert "-> Apex National Draw" in printed
    assert "-> Regional Invisible" in printed


def test_season_none_uses_league_state_season(monkeypatch, capsys):
    out = run_popularity(
        monkeypatch,
        [(1, "Alpha", 80, 10, 5)],
        {"Alpha": {"B": 70.0, "S_all_time": 60.0}},
        bumps={},
        season=None,
        league_season=2031,
    )
    # win_pct 2/3 -> 66.666..., H = .85*66.666... + .15*60 = 65.666...; POP = 24.5 + 19.7 + 28 = 72.2.
    assert out["engine"].db.state_calls == 1
    assert select_params(out["cur"]) == [(2031,)]
    assert update_params(out["cur"]) == [(72.2, 1, 2031)]
    assert out["bumps_calls"] == [(out["cur"], 2031)]
    assert "for Season 2031 ---" in capsys.readouterr().out


def test_results_sorted_descending_with_tier_boundaries(monkeypatch, capsys):
    # win 0-0 -> S_recent 50; S_all_time 50 -> H = 50 (0.30*H = 15); twi 50 (0.35*twi = 17.5).
    # POP = 0.35*B + 32.5, so B = (target - 32.5) / 0.35 gives an exact target POP.
    cases = [
        ("P85", 85.0, "Apex National Draw"),
        ("P80", 80.0, "Apex National Draw"),
        ("P79", 79.99, "Heritage Anchor/Bandwagon"),
        ("P70", 70.0, "Heritage Anchor/Bandwagon"),
        ("P69", 69.99, "Ascending Sandbox"),
        ("P55", 55.0, "Ascending Sandbox"),
        ("P54", 54.99, "Purgatory Franchise"),
        ("P35", 35.0, "Purgatory Franchise"),
        ("P34", 34.99, "Regional Invisible"),
    ]
    teams, markets = [], {}
    for i, (name, target, _tier) in enumerate(reversed(cases), start=1):
        teams.append((i, name, 50, 0, 0))
        markets[name] = {"B": (target - 32.5) / 0.35, "S_all_time": 50.0}
    out = run_popularity(monkeypatch, teams, markets, bumps={}, season=2033)
    assert len(update_params(out["cur"])) == len(cases)

    lines = [line for line in capsys.readouterr().out.splitlines() if " | POP: " in line]
    parsed = []
    full = re.compile(
        r"^\s*(\d+)\.\s+(\S+)\s+\| POP:\s+([\d.]+) \(B:\s+[\d.-]+ \| H:.*? \| TWI:\s+[\d.-]+\) -> (.+)$"
    )
    for line in lines:
        m = full.match(line)
        assert m, line
        parsed.append((int(m.group(1)), m.group(2), float(m.group(3)), m.group(4)))
    assert [p[0] for p in parsed] == list(range(1, len(cases) + 1))
    assert [p[1] for p in parsed] == [name for name, _target, _tier in cases]
    assert [p[2] for p in parsed] == [round(target, 2) for _name, target, _tier in cases]
    assert [p[3] for p in parsed] == [tier for _name, _target, tier in cases]
