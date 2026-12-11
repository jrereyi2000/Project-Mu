"""Behaviour-preserving replay micro-optimisations (LONG_HORIZON_PROGRESSION_FIT_PLAN §2.6, §4, R8).

The replay's league-term calibration calls compute_player_delta 169 times per staying player-season although only
`league_adj` (dev) and `star_adj` (star) vary. The fast path precomputes the base at (0, 0) once and applies the
engine's clamp/round block locally; these tests pin it to the engine over a grid (including the clamp boundaries at
90/95/99 and ages 29/32), pin a whole 3-season fixture replay hash-identical fast-on vs fast-off, and pin the
`dev_rank` memo. Synthetic leagues only: no snapshot files, no database.
"""
import hashlib
import itertools
import json

import pytest

from engines import progression as P
from engines.dev_quality import dev_rank
from engines.trade_value import fit_aging
from engines.tuning import progression_fit as pf

AGING = fit_aging([])

DEV_TRAITS = ("Normal", "Star", "Superstar", "X-Factor", "Hidden")
AGES = (22, 24, 25, 28, 29, 30, 32, 34, 37)
OVRS = (40, 55, 70, 84, 86, 89, 90, 94, 95, 98, 99)
GAMES = (0, 6, 11, 15, 17)
POSITIONS = ("QB", "HB", "WR", "LT", "LE", "CB", "K")

# Both extremes of each term ladder plus a mixed and the no-term case. `calibrate_league_term` only ever asks for
# values on these ladders (LEAGUE_TERM_STEPS x STAR_TERM_STEPS), so these are the calls the fast path must reproduce.
TERMS = (
    (P.LEAGUE_TERM_STEPS[0], P.STAR_TERM_STEPS[0]),
    (P.LEAGUE_TERM_STEPS[-1], P.STAR_TERM_STEPS[-1]),
    (P.LEAGUE_TERM_STEPS[0], P.STAR_TERM_STEPS[-1]),
    (P.LEAGUE_TERM_STEPS[-1], P.STAR_TERM_STEPS[0]),
    (1.5, 0.25),
    (0.0, 0.0),
)


def _full(pid, position, age, ovr, dev, games, is_ir, season, performance, upkeep, league_adj=0.0, star_adj=0.0):
    """One compute_player_delta call with the replay closure's own argument set."""
    return P.compute_player_delta(
        player_id=pid, position=position, age=age, ovr=ovr, dev_trait=dev,
        ceiling=float(min(P.OVR_MAX, ovr + 12)), games_played=games, downs_played=None,
        is_starter=games >= 11, is_ir=is_ir, injury_weeks=6 if is_ir else 0, season=season,
        aging_curves=AGING, league_adj=league_adj, star_adj=star_adj, performance=performance,
        upkeep=upkeep)


def _base(pid, position, age, ovr, dev, games, is_ir, season, performance, upkeep):
    """The pre-clamp base at zero terms, exactly as the fast path caches it (its league term still carries upkeep)."""
    return _full(pid, position, age, ovr, dev, games, is_ir, season, performance, upkeep)[2]["unclamped_delta"]


def _row(i):
    """One grid row: age, OVR, dev trait and games from the cartesian product; upkeep, performance and IR on a
    deterministic subset so every term group takes part."""
    age, ovr, dev, games = GRID[i]
    return {
        "pid": 1000 + i % 7,
        "position": POSITIONS[i % len(POSITIONS)],
        "age": age, "ovr": ovr, "dev": dev, "games": games,
        "is_ir": i % 7 == 0,
        "season": 2027 + i % 5,
        "upkeep": -round(0.25 + (i % 5) * 0.2, 3) if (ovr >= 90 and i % 3 == 0) else 0.0,
        "performance": round(-1.0 + (i % 9) * 0.25, 3) if i % 4 == 0 else 0.0,
    }


GRID = list(itertools.product(AGES, OVRS, DEV_TRAITS, GAMES))


def test_fast_path_matches_the_engine_over_the_grid():
    """Fast-path new OVR == compute_player_delta's new OVR on every grid row and term pair (R8 drift pin)."""
    assert pf.FAST_PATH is True
    checked = 0
    for i, _ in enumerate(GRID):
        r = _row(i)
        base = _base(r["pid"], r["position"], r["age"], r["ovr"], r["dev"], r["games"], r["is_ir"],
                     r["season"], r["performance"], r["upkeep"])
        for dev_adj, star_adj in TERMS:
            want = _full(r["pid"], r["position"], r["age"], r["ovr"], r["dev"], r["games"], r["is_ir"],
                         r["season"], r["performance"], r["upkeep"], dev_adj, star_adj)[1]
            got = pf._fast_new_ovr(r["ovr"], r["age"], base, dev_adj, star_adj)
            assert got == want, (r, dev_adj, star_adj, got, want)
            checked += 1
    assert checked == len(GRID) * len(TERMS)


def test_fast_path_reads_patched_constants_at_call_time():
    """`patched()` rewrites engines.progression attributes, so the fast path must read them per call, never capture
    them at import: the whole calibration loop runs inside the patched block during a search."""
    r = {"pid": 7, "position": "QB", "age": 29, "ovr": 90, "dev": "Star", "games": 12, "is_ir": False,
         "season": 2029, "upkeep": 0.0, "performance": 0.5}
    base = _base(r["pid"], r["position"], r["age"], r["ovr"], r["dev"], r["games"], r["is_ir"],
                 r["season"], r["performance"], r["upkeep"])
    params = {"MAX_SEASON_CHANGE": 4, "STAR_OVR": 90, "STAR_MAX_AGE": 30,
              "LEAGUE_TERM_WEIGHT[0][1]": 0.2, "LEAGUE_TERM_OVR_WEIGHT[0][1]": 0.5}
    with pf.patched(params):
        assert P.STAR_OVR == 90 and P.MAX_SEASON_CHANGE == 4
        for dev_adj, star_adj in TERMS:
            want = _full(r["pid"], r["position"], r["age"], r["ovr"], r["dev"], r["games"], r["is_ir"],
                         r["season"], r["performance"], r["upkeep"], dev_adj, star_adj)[1]
            assert pf._fast_new_ovr(r["ovr"], r["age"], base, dev_adj, star_adj) == want
    assert P.STAR_OVR == 86 and P.MAX_SEASON_CHANGE == 8


@pytest.mark.parametrize("age,ovr,cap", [
    (34, 99, 0),    # ovr >= 99: can never rise
    (30, 95, 1),    # ovr >= 95: at most +1
    (32, 88, 1),    # age >= 32: at most +1
    (29, 88, 2),    # age >= 29: at most +2
    (24, 80, 8),    # age <= 24: at most +8 (then MAX_SEASON_CHANGE)
    (25, 80, 6),    # the middle band: at most +6
])
def test_clamp_boundaries_90_95_99_and_ages_29_32_bind(age, ovr, cap):
    """The drift risk is the clamp cascade: with maximal development each boundary must cap exactly as the engine."""
    base = _base(99, "QB", age, ovr, "X-Factor", 17, False, 2030, 1.0, -0.5)
    new = _full(99, "QB", age, ovr, "X-Factor", 17, False, 2030, 1.0, -0.5,
                P.LEAGUE_TERM_STEPS[-1], P.STAR_TERM_STEPS[-1])[1]
    assert pf._fast_new_ovr(ovr, age, base, P.LEAGUE_TERM_STEPS[-1], P.STAR_TERM_STEPS[-1]) == new
    assert new - ovr <= cap, (age, ovr, new)
    if ovr >= 99:
        assert new <= ovr


# ---------- a whole fixture replay, fast path on vs off ----------

def _player(pid, team, position, engine_position, group, age, ovr, years_pro, dev="Normal"):
    return {"pid": pid, "team": team, "position": position, "engine_position": engine_position, "group": group,
            "age": age, "ovr": ovr, "dev": dev, "years_pro": years_pro, "last_games": None, "last_prod": None,
            "draft_round": None, "draft_pick": None}


def _fixture_league():
    """A small league wide enough to exercise every clamp band and the calibration loop: ages 22-36, OVRs 55-97,
    all five dev traits, injuries on, a reference rookie class, and a fixed release cut line."""
    players = []
    positions = (("QB", "QB", "QB"), ("HB", "HB", "RB"), ("WR", "WR", "REC"), ("LT", "LT", "OL"),
                 ("LE", "LE", "FRONT"), ("CB", "CB", "DB"), ("K", "K", "K"), ("P", "P", "P"))
    devs = ("Normal", "Star", "Superstar", "X-Factor", "Hidden")
    for i in range(40):
        position, engine_position, group = positions[i % len(positions)]
        players.append(_player(
            i + 1, i % 8, position, engine_position, group,
            age=22 + (i * 3) % 15, ovr=55 + (i * 7) % 43, years_pro=min((i * 3) % 15, (i * 5) % 12),
            dev=devs[i % len(devs)]))
    rookies = [{"position": "QB", "engine_position": "QB", "group": "QB", "age": 22 + i % 3,
                "ovr": 58 + i * 3, "dev": devs[i % len(devs)]} for i in range(6)]
    return {"_league": True, "players": players, "rookies": rookies, "calendar_year": 2026,
            "last_year": 2026, "injury_share": 0.08, "games": {"starter": 15.0, "backup": 7.0},
            "cut_line": {g: 55.0 for g in ("QB", "RB", "REC", "OL", "FRONT", "DB", "K", "P")},
            "shape": pf.league_shape(players)}


def _hash(history):
    return hashlib.sha256(json.dumps(history["seasons"], sort_keys=True).encode()).hexdigest()


def test_fixture_replay_is_hash_identical_fast_on_and_off():
    """3 seasons on the fixture with hold_shape on (so the 169-candidate calibration loop really runs): per-season
    shapes, terms, exits, rookies and every player's OVR/age must hash identically with the fast path on and off."""
    league = _fixture_league()
    off = pf.replay(league, seasons=3, seed=3, retain_players=True, fast_path=False)
    on = pf.replay(league, seasons=3, seed=3, retain_players=True, fast_path=True)
    assert _hash(off) == _hash(on)
    assert [s["league_term"] for s in on["seasons"]] == [s["league_term"] for s in off["seasons"]]
    assert [s["star_term"] for s in on["seasons"]] == [s["star_term"] for s in off["seasons"]]
    # The calibration loop did move the terms (otherwise the hash pin would be vacuous).
    assert any(s["league_term"] or s["star_term"] for s in on["seasons"])


def test_replay_uses_the_fast_path_unless_the_opt_out_or_no_hold_shape(monkeypatch):
    calls = []
    real = pf._fast_new_ovr

    def spy(*args, **kwargs):
        calls.append(args)
        return real(*args, **kwargs)

    monkeypatch.setattr(pf, "_fast_new_ovr", spy)
    league = _fixture_league()
    pf.replay(league, seasons=1, fast_path=True)
    assert calls, "fast path not used with hold_shape on"
    calls.clear()
    pf.replay(league, seasons=1, fast_path=False)
    assert not calls, "opt-out must force the plain full call"
    pf.replay(league, seasons=1, hold_shape=False, fast_path=True)
    assert not calls, "no calibration loop runs without hold_shape, so there is nothing to fast-path"


# ---------- dev_rank memo ----------

def test_dev_rank_memo_gives_the_same_outputs_and_fills_the_cache():
    inputs = [None, "", "Hidden", "hidden", "Normal", "Star", "Superstar", "X-Factor",
              "SUPERSTAR X-FACTOR", "Superstar X-Factor", "Unknown", " Star "]
    expected = [None, None, None, None, 0, 1, 2, 3, 3, 3, 0, 1]
    dev_rank.cache_clear()
    first = [dev_rank(x) for x in inputs]
    dev_rank.cache_clear()
    second = [dev_rank(x) for x in inputs]
    assert first == second == expected
    assert dev_rank.cache_info().currsize == len(inputs)
    for x in inputs:
        dev_rank(x)
    assert dev_rank.cache_info().hits == len(inputs)
