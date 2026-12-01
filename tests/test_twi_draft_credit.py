"""engines.twi_engine.draft_credit — the TWI's blue-chip draft-pedigree component (offline, pure).

A rollover leaves free agents with a `player_seasons` row and a NULL team_id. Indexing the per-team credit
map with that None raised ``KeyError(None)`` inside ``backfill_twi`` and stopped the whole ingest — the 2028
PRESEASON stop in ``madden_tune_p5loop3`` (2026-12-01). An unrostered player now keeps his rank (so the curve
for the men behind him does not move) and is credited to nobody.
"""
import math

from engines.twi_engine import POS_MULTS, TOP_PER_CLASS, W_YEAR_MAP, draft_credit

TEAMS = [(1, "A"), (2, "B")]


def _credit_at(pick, ovr, pos="QB"):
    """What one credit at `pick` is worth, from the module's own weights."""
    snap = 0.90 if ovr >= 80 else (0.60 if ovr >= 74 else 0.30)
    return 100.0 * math.exp(-0.045 * (pick - 1)) * W_YEAR_MAP[0] * POS_MULTS.get(pos, 0.75) * snap * 0.35


def test_a_player_without_a_team_is_credited_to_nobody_and_does_not_raise():
    rows = [(1, "QB", 0, 85), (None, "QB", 0, 90), (2, "QB", 0, 60)]
    credit = draft_credit(TEAMS, rows)                      # used to raise KeyError(None)
    assert set(credit) == {1, 2}
    assert credit[1] == _credit_at(1, 85)
    # the unrostered man keeps pick 2, so team 2's man is still credited as pick 3: the curve does not move
    assert credit[2] == _credit_at(3, 60)


def test_an_unknown_team_is_skipped_too():
    credit = draft_credit(TEAMS, [(99, "QB", 0, 85), (1, "QB", 0, 70)])
    assert credit[1] == _credit_at(2, 70) and 99 not in credit


def test_the_top_of_each_class_is_credited_and_the_total_is_capped_at_100():
    one = draft_credit(TEAMS, [(1, "QB", 0, 99)] * TOP_PER_CLASS)
    assert one[2] == 0.0 and one[1] == 100.0                # 64 class-0 credits, capped at 100
    beyond = draft_credit(TEAMS, [(1, "QB", 0, 99)] * (TOP_PER_CLASS + 10))
    assert beyond == one                                     # pick 65+ earns nothing


def test_only_the_experience_classes_the_curve_knows_are_credited():
    credit = draft_credit(TEAMS, [(1, "QB", 5, 90)])         # a fifth-year player earns nothing
    assert credit == {1: 0.0, 2: 0.0}


def test_an_unrated_player_takes_no_pick_slot_and_does_not_raise():
    """A NULL overall_rating is dropped before the class is ranked, as the caller's SQL already does.

    ``backfill_twi`` filters ``AND ps.overall_rating IS NOT NULL`` before it orders the class, so a direct
    caller passing a ``None`` rating must see the same curve. ``None >= 80`` raised
    ``TypeError: '>=' not supported between instances of 'NoneType' and 'int'`` here (M-3254 LOW-1).
    """
    rows = [(1, "QB", 0, 85), (2, "QB", 0, None), (2, "WR", 0, 60)]
    credit = draft_credit(TEAMS, rows)                       # used to raise TypeError
    assert credit[1] == _credit_at(1, 85)
    # the unrated man took no pick slot, so his team-mate behind him is credited as pick 2
    assert credit[2] == _credit_at(2, 60, "WR")


def test_a_class_of_only_unrated_players_credits_nobody():
    credit = draft_credit(TEAMS, [(1, "QB", 0, None), (2, "QB", 0, None)])
    assert credit == {1: 0.0, 2: 0.0}
