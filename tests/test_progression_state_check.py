"""The stale-progression-state report (M-3285, 2026-12-01).

The weekly plan refuses the whole league when one player's `progression_player_state` never reached the
season being planned, so the refusal has to say who and this report has to name the shape: a practice-squad
player who left the save at the offseason stop and came back under a recycled PresentationId.
"""
import pytest

from engines import progression_checkpoint as cp
from engines import progression_state as state
from tools import progression_state_check as check


class Rows:
    """A cursor that answers the handful of queries this module makes, keyed by their shape.

    The report's own queries are the contract under test, so the fake answers by substring rather than by
    call order; an unexpected statement raises so a change to the SQL fails here instead of silently going
    untested.
    """

    def __init__(self, *, states, columns=("madden_pgid", "player_name"), players=(), seasons=()):
        self.states, self.columns = states, tuple(columns)
        self.players, self.seasons = tuple(players), tuple(seasons)
        self.description = None
        self._result = []
        self.sql = ""

    def execute(self, sql, params=None):
        self.sql = " ".join(sql.split())
        params = tuple(params or ())
        if "FROM progression_player_state WHERE application_season < " in self.sql:
            season = params[0]
            self._result = [(pid, at) for pid, at in self.states if at < season]
        elif "application_season <> %s" in self.sql:
            season, ids = params[0], set(params[1:])
            self._result = [(pid, at) for pid, at in self.states if at != season and pid in ids]
        elif "count(*) FROM progression_player_state" in self.sql:
            self._result = [(len(self.states),)]
        elif "information_schema.columns" in self.sql:
            self._result = [(name,) for name in self.columns]
        elif "FROM players WHERE id IN" in self.sql:
            self._result = [row for row in self.players if row[0] in params]
        elif "FROM player_seasons" in self.sql:
            self._result = [row for row in self.seasons if row[0] in params]
        else:
            raise AssertionError(f"unexpected statement: {self.sql}")

    def fetchone(self):
        return self._result[0]

    def fetchall(self):
        return list(self._result)


# ------------------------------------------------------------------ the reuse evidence


def test_an_age_that_falls_is_a_recycled_presentation_id():
    reused, why = check.reused_pgid([{"season": 2026, "age": 34}, {"season": 2027, "age": 22}])
    assert reused and "34 in 2026" in why and "22 in 2027" in why


def test_an_age_that_holds_or_rises_is_the_same_person():
    assert check.reused_pgid([{"season": 2026, "age": 27}, {"season": 2027, "age": 28}]) == \
        (False, "age never falls")
    assert check.reused_pgid([{"season": 2026, "age": 27}, {"season": 2027, "age": 27}])[0] is False


def test_no_stored_age_is_not_a_reuse_claim():
    assert check.reused_pgid([{"season": 2026}, {"season": 2027}]) == (False, "no stored age")
    assert check.reused_pgid([]) == (False, "no stored age")


def test_the_person_is_described_by_his_own_seasons():
    assert check.describe_seasons([{"season": 2026, "age": 34, "position": "HB", "overall_rating": 71},
                                   {"season": 2027, "age": 22, "position": "QB"}]) == \
        "2026 34 HB 71; 2027 22 QB"


# ------------------------------------------------------------------ which rows block a plan


def test_only_a_player_in_the_season_is_reported_as_blocking_and_in_save_sorts_first():
    players = [
        {"player_id": 9, "pgid": 900, "name": "Gone", "application_season": 2027, "in_season": False,
         "seasons": [{"season": 2026, "age": 30}]},
        {"player_id": 2, "pgid": 2402, "name": "Ameer Abdullah", "application_season": 2027, "in_season": True,
         "seasons": [{"season": 2026, "age": 34}, {"season": 2027, "age": 22, "position": "QB"},
                     {"season": 2028, "age": 22, "position": "QB"}]},
        {"player_id": 3, "pgid": 300, "name": "Current", "application_season": 2028, "in_season": True,
         "seasons": [{"season": 2028, "age": 25}]},
    ]
    rows = check.report_rows(players, 2028)
    assert [row["player_id"] for row in rows] == [2, 9]          # in-season first, then by id
    assert rows[0]["in_save"] is True and rows[0]["reused_pgid"] is True
    assert rows[1]["in_save"] is False and rows[1]["evidence"] == "age never falls"

def test_the_summary_names_the_season_to_reconcile_and_the_count_that_blocks():
    rows = check.report_rows([
        {"player_id": 2, "pgid": 2402, "name": "Ameer Abdullah", "application_season": 2027,
         "in_season": True, "seasons": [{"season": 2026, "age": 34}, {"season": 2027, "age": 22}]}], 2028)
    text = "\n".join(check.summary_lines(rows, database="madden_tune_p5loopd", season=2028, tracked=3616))
    assert "authoritative season 2028" in text and "3616 player(s) with state" in text
    assert "Ameer Abdullah" in text and "pgid reused: age 34 in 2026 falls to 22 in 2027" in text
    assert "1 player(s) in season 2028 are behind (1 with a reused pgid)" in text
    assert "2027->2028" in text


def test_a_stale_set_that_is_no_longer_in_the_season_blocks_nothing():
    rows = check.report_rows([
        {"player_id": 9, "pgid": 900, "name": "Retired", "application_season": 2026, "in_season": False,
         "seasons": [{"season": 2026, "age": 30}]}], 2028)
    text = "\n".join(check.summary_lines(rows, database="db", season=2028, tracked=10))
    assert "no weekly plan for 2028 is blocked" in text


def test_a_clean_database_says_so():
    assert check.summary_lines([], database="db", season=2028, tracked=10) == [
        "progression_state_check: db — authoritative season 2028, 10 player(s) with state",
        "no player's state is behind the season"]


# ------------------------------------------------------------------ the queries themselves


def test_the_database_read_names_the_three_players_and_their_seasons():
    cur = Rows(states=[(2, 2027), (3, 2027), (4, 2028)],
               players=[(2, 2402, "Ameer Abdullah"), (3, 2431, "Michael Burton"), (4, 2560, "Current")],
               seasons=[(2, 2026, 34, "HB", 71), (2, 2027, 22, "QB", 12), (2, 2028, 22, "QB", 12),
                        (3, 2026, 34, "FB", 66), (3, 2027, 22, "CB", 20), (3, 2028, 22, "CB", 20),
                        (4, 2028, 25, "K", 70)])
    players, tracked = check._rows(cur, 2028)
    assert tracked == 3
    rows = check.report_rows(players, 2028)
    assert [(row["player_id"], row["in_save"], row["reused_pgid"]) for row in rows] == [(2, True, True),
                                                                                       (3, True, True)]


def test_the_report_still_answers_on_a_progression_only_schema():
    """`tests/test_progression_state.py`'s scratch schema has a `players` table with only `id`."""
    cur = Rows(states=[(1, 2027)], columns=(), seasons=[(1, 2027, 22, "QB", 12), (1, 2028, 23, "QB", 13)])
    players, _ = check._rows(cur, 2028)
    assert players == [{"player_id": 1, "pgid": None, "name": None, "application_season": 2027,
                        "in_season": True, "seasons": [{"season": 2027, "age": 22, "position": "QB",
                                                        "overall_rating": 12},
                                                       {"season": 2028, "age": 23, "position": "QB",
                                                        "overall_rating": 13}]}]


# ------------------------------------------------------------------ the plan's own refusal


def test_a_plan_refuses_once_naming_every_stale_player():
    cur = Rows(states=[(2, 2027), (3, 2027)], players=[(2, 2402, "Ameer Abdullah"), (3, 2431, "Michael Burton")],
               seasons=[])
    stale = cp.stale_states(cur, {2: {}, 3: {}, 4: {}}, 2028)
    assert [(row["player_id"], row["pgid"], row["name"]) for row in stale] == [(2, 2402, "Ameer Abdullah"),
                                                                              (3, 2431, "Michael Burton")]
    message = cp.stale_state_message(stale, 2028, 3)
    assert "season 2028 week 3" in message and "2 of this save's players" in message
    assert "player 2 (pgid 2402, Ameer Abdullah) is still reconciled at 2027" in message
    assert "tools.progression_state_check" in message and "2027->2028" in message


def test_a_plan_with_every_state_current_asks_nothing():
    cur = Rows(states=[(2, 2028)], players=[(2, 2402, "Now")], seasons=[])
    assert cp.stale_states(cur, {2: {}}, 2028) == []


def test_a_cursor_free_call_is_a_stubbed_unit_test_and_prepares_as_before():
    """`prepare_pass(None, ...)` with `prepare_player` patched keeps working: nothing to read, so nothing to say."""
    assert cp.stale_states(None, {1: {"pgid": 101}}, 2034) == []


@pytest.mark.parametrize("count", [1, 6])
def test_the_message_lists_five_and_counts_the_rest(count):
    stale = [{"player_id": pid, "application_season": 2027, "pgid": 100 + pid, "name": f"P{pid}"}
             for pid in range(1, count + 1)]
    message = cp.stale_state_message(stale, 2028)
    assert message.count("is still reconciled at 2027") == min(count, 5)
    assert ("and 1 more" in message) is (count > 5)


def test_the_player_level_backstop_names_the_seasons_too(monkeypatch):
    """`prepare_pass` refuses before the loop, but `prepare_player` is public and keeps its own guard."""
    class Current(dict):
        pass

    monkeypatch.setattr(state, "load_state", lambda cur, pid, for_update=False: {
        "application_season": 2027, "base_ratings": {}, "band": {}, "revision": 0})
    with pytest.raises(state.ProgressionStateError) as exc:
        cp.prepare_player(None, player_id=2, pgid=2402, earned_season=2028, application_season=2028,
                          as_of_week=1, source_fingerprint="s", player_games=[], team_games=[],
                          position="QB")
    assert "player 2 (pgid 2402)" in str(exc.value)
    assert "authoritative season 2028" in str(exc.value) and "reconciled at 2027" in str(exc.value)
    assert "tools.progression_state_check" in str(exc.value)
