"""The RB rotation measure's line restore and depth pass (`tools/rotation_measure.py`).

Offline: `line_restore` reads the sim database through `_query`, so the tests replace that one
function with a fake returning the four result sets in order (box score, stored game lines,
surviving season rows, stored player lines). No database, no docker, no save.

The contract these tests pin is the one `audit-cp` M-4823 F2 asked for: **a team-season's restored
carries can never exceed its box-score gap**. Before the cap `line_restore` credited a player with no
lines at all to his season row's team without checking that team's box, so a team missing nothing
still gained carries (`max(0, ...)` hid the excess). The zero-gap test below fails on that code:
the lineless 36 carries land on a team whose box and lines are both 25.

The `N1` tests (`M-4829`) pin the other audit point: the HB-chart depth is **Madden's chart only**
(`depth_charts.source = 'MADDEN'`), never the merged MU_COACH chart; `test_chart_depth_reads_madden_
chart_only` fails on the pre-N1 SQL, which had no source filter.
"""
import pytest

from tools import rotation_measure as rm

SEASONS = ", ".join(str(s) for s in rm.SIM_SEASONS)
WEEKS = ", ".join(str(w) for w in rm.CHART_WEEKS)
BOX_SQL = rm.SIM_BOX_SQL.format(seasons=SEASONS)
GAME_LINES_SQL = rm.SIM_GAME_LINES_SQL.format(seasons=SEASONS)
SEASON_ROWS_SQL = rm.SIM_SEASON_ROW_SQL.format(seasons=SEASONS)
PLAYER_LINES_SQL = rm.SIM_PLAYER_LINES_SQL.format(seasons=SEASONS)


def fake_query(box, game_lines, season_rows, player_lines):
    """`rm._query` stand-in returning each of the restore pass's four result sets."""
    def query(db, sql, types, container="madden-db"):
        if sql == BOX_SQL:
            return list(box)
        if sql == GAME_LINES_SQL:
            return list(game_lines)
        if sql == SEASON_ROWS_SQL:
            return list(season_rows)
        if sql == PLAYER_LINES_SQL:
            return list(player_lines)
        raise AssertionError(f"unexpected SQL: {sql[:60]}")
    return query


def rb_row(player=777, name="R. Dowdle", ra=25):
    return {"player": player, "name": name, "position": "HB", "ra": ra, "rec": 1, "recy": 5,
            "dp": 20, "games": 1}


def test_a_zero_gap_team_restores_nothing(monkeypatch):
    """A team whose lines match its box score gains no carries from a lineless player."""
    monkeypatch.setattr(rm, "_query", fake_query(
        box=[(2028, "CIN", 1, 25)],
        game_lines=[(2028, "CIN", 1, 25)],
        season_rows=[(2028, 555, "CIN", 36, "J. Jackson", "HB")],
        player_lines=[],
    ))
    grouped = {(2028, "CIN"): [rb_row()]}

    correction, summary = rm.line_restore("fake", grouped)
    c = correction[(2028, "CIN")]

    assert c["gap"] == 0
    assert c["restored"] == []
    assert c["restored_carries"] == 0
    assert c["unattributed_carries"] == 0
    assert summary["carries_restored"] == 0
    assert summary["team_seasons_restored"] == 0
    assert [(u["name"], u["carries"], u["reason"]) for u in summary["unattributed"]] == [
        ("J. Jackson", 36, "beyond the team-season's box-score gap")]


def test_restored_carries_never_exceed_the_box_gap(monkeypatch):
    """Two lineless players overrun a small gap: the team keeps only the gap, the rest is unattributed."""
    monkeypatch.setattr(rm, "_query", fake_query(
        box=[(2027, "PIT", 1, 30)],
        game_lines=[(2027, "PIT", 1, 20)],
        season_rows=[(2027, 601, "PIT", 23, "A. Randall", "HB"),
                     (2027, 602, "PIT", 9, "T. Spears", "HB")],
        player_lines=[],
    ))
    grouped = {(2027, "PIT"): [rb_row(player=700, name="J. Warren", ra=20)]}

    correction, summary = rm.line_restore("fake", grouped)
    c = correction[(2027, "PIT")]

    assert c["gap"] == 10
    assert c["restored_carries"] == 10          # capped at the gap, not 23 + 9
    assert c["restored_carries"] <= c["gap"]
    assert sum(u["carries"] for u in summary["unattributed"]) == 22   # 13 + 9 over the cap
    assert summary["carries_restored"] == 10
    assert summary["carries_restorable"] == 32
    assert summary["carries_capped_off"] == 22


def test_the_cap_keeps_every_team_season_within_its_gap():
    """The invariant on the allocation itself, across gaps and fills of every size."""
    for gap in range(0, 12):
        for carries in ([1], [gap + 1], [1, gap + 2], [gap, gap, gap + 3]):
            players = [{"player": 100 + i, "name": f"P{i}", "position": "HB",
                        "carries": n, "basis": "season-row team"} for i, n in enumerate(carries)]
            kept, excess = rm._allocate_fills(players, gap)
            assert sum(f["carries"] for f in kept) <= max(0, gap)
            assert all(f["carries"] > 0 for f in kept)
            assert (sum(f["carries"] for f in kept) + sum(f["carries"] for f in excess)
                    == sum(carries))


def test_a_player_the_lines_place_on_the_team_is_restored_before_a_guess():
    """A lineless player's season-row team is a guess; a player with lines there is not."""
    players = [{"player": 1, "name": "Guess", "position": "HB", "carries": 5,
                "basis": "season-row team"},
               {"player": 2, "name": "Observed", "position": "HB", "carries": 2, "basis": "lines"}]
    kept, excess = rm._allocate_fills(players, 6)

    assert [f["name"] for f in kept] == ["Observed", "Guess"]
    assert [f["carries"] for f in kept] == [2, 4]
    assert [(f["name"], f["carries"]) for f in excess] == [("Guess", 1)]


def test_chart_depth_counts_only_actual_running_backs(monkeypatch):
    """Madden's six HB slots are six players, not six running backs."""
    def query(db, sql, types, container="madden-db"):
        if sql == rm.SIM_CHART_POSITIONS_SQL.format(seasons=SEASONS):
            return [(1, 2028, "HB"), (2, 2028, "HB"), (3, 2028, "WR"), (4, 2028, "HB")]
        if sql == rm.SIM_CHART_SQL.format(seasons=SEASONS, weeks=WEEKS):
            return [(2028, "CIN", 1, 1), (2028, "CIN", 1, 2), (2028, "CIN", 1, 3),
                    (2028, "CIN", 1, 4), (2028, "CIN", 2, 1), (2028, "CIN", 2, 3)]
        raise AssertionError(f"unexpected SQL: {sql[:60]}")
    monkeypatch.setattr(rm, "_query", query)

    depth = rm.chart_depth("fake")["2028"]

    assert depth["team_weeks"] == 2
    assert depth["chart_entries"] == 6
    assert depth["chart_entries_not_hb"] == 2
    assert depth["hb_per_team_week_mean"] == 2.0
    assert depth["one_hb_team_weeks"] == 1
    assert depth["hb_per_team_season_mean"] == 3.0


def test_chart_depth_reads_madden_chart_only(monkeypatch):
    """Mu's own chart (`MU_COACH`) is not the save's chart and must not be counted.

    `depth_charts` holds both sources for the same team-week (audit-cp M-4829 N1). The fake stands
    in for it: it only withholds the MU_COACH rows when the script's SQL actually constrains the
    source. On the pre-N1 SQL (no `source` filter) the MU_COACH row comes back and the team-week
    reads three HBs instead of two, so this test fails there.
    """
    madden = [(2028, "CIN", 1, 1), (2028, "CIN", 1, 2), (2028, "CIN", 1, 3)]
    mu_coach = [(2028, "CIN", 1, 5)]
    positions = [(1, 2028, "HB"), (2, 2028, "HB"), (3, 2028, "WR"), (5, 2028, "HB")]

    def query(db, sql, types, container="madden-db"):
        if sql == rm.SIM_CHART_POSITIONS_SQL.format(seasons=SEASONS):
            return positions
        if sql == rm.SIM_CHART_SQL.format(seasons=SEASONS, weeks=WEEKS):
            rows = list(madden)
            if "source = 'MADDEN'" not in sql:
                rows += mu_coach
            return rows
        raise AssertionError(f"unexpected SQL: {sql[:60]}")
    monkeypatch.setattr(rm, "_query", query)

    depth = rm.chart_depth("fake")["2028"]

    assert depth["team_weeks"] == 1
    assert depth["chart_entries"] == 3                                  # the MU_COACH row is not an entry
    assert depth["chart_entries_not_hb"] == 1
    assert depth["hb_per_team_week_mean"] == 2.0                        # not 3
    assert depth["one_hb_team_weeks"] == 0
    assert depth["hb_per_team_season_mean"] == 2.0


def room(carries):
    """Line dicts for one team-season's room, in the given order (unsorted on purpose)."""
    return [{"player": 100 + i, "name": f"RB{i + 1}", "position": "HB", "ra": ra,
             "rec": 0, "recy": 0, "dp": 0, "games": 1} for i, ra in enumerate(carries)]


def test_carry_columns_are_the_sorted_carries_and_never_negative():
    """`rb2_rushes`/`rb3_rushes` come from the sorted carries; rb3+ = total - RB1 - RB2."""
    share = rm.team_season_shares(2028, "CIN", room([5, 120, 25, 60]), rm.SIM_RB, has_downs=True)

    assert share["rb_rushes"] == 210
    assert (share["rb1_rushes"], share["rb2_rushes"], share["rb3_rushes"]) == (120, 60, 30)
    assert share["rb3_rushes"] == share["rb_rushes"] - share["rb1_rushes"] - share["rb2_rushes"]
    assert share["rb3_rushes"] >= 0
    assert share["rb2_rush_share"] == 60 / 210
    assert share["top2_rush_share"] == (120 + 60) / 210


def test_the_third_column_is_floored_at_zero():
    """A remainder that would be negative (a mis-keyed room) reads 0, never a negative carry count."""
    assert rm.carry_split(10, [8, 5]) == (8, 5, 0)
    assert rm.carry_split(40, []) == (0, 0, 40)


def test_a_two_back_room_has_no_third_back():
    share = rm.team_season_shares(2028, "CIN", room([150, 40]), rm.SIM_RB, has_downs=True)

    assert share["rb2_rushes"] == 40
    assert share["rb3_rushes"] == 0


def test_a_three_back_room_reports_the_third_backs_carries():
    share = rm.team_season_shares(2028, "CIN", room([150, 40, 17]), rm.SIM_RB, has_downs=True)

    assert (share["rb1_rushes"], share["rb2_rushes"], share["rb3_rushes"]) == (150, 40, 17)


def test_restored_shares_carries_the_carry_columns_and_adds_the_restored_carries():
    """The restored variant splits the restored room the same way (`rb3+` is still a remainder)."""
    rows = room([150, 40, 10])                                          # a 200-carry room
    share = rm.team_season_shares(2028, "CIN", rows, rm.SIM_RB, has_downs=False)
    correction = {(2028, "CIN"): {"restored": [
        {"player": 100, "name": "RB1", "position": "HB", "carries": 20},
        {"player": 999, "name": "Bench", "position": "HB", "carries": 5},
    ]}}

    fixed = rm.restored_shares(share, rows, correction)

    assert fixed["rb_rushes"] == 225                                    # 200 + 20 + 5
    assert (fixed["rb1_rushes"], fixed["rb2_rushes"], fixed["rb3_rushes"]) == (170, 40, 15)
    assert fixed["rb3_rushes"] == fixed["rb_rushes"] - fixed["rb1_rushes"] - fixed["rb2_rushes"]
    assert fixed["rb2_rush_share"] == 40 / 225


def test_summary_and_markdown_report_the_carry_columns():
    """`summarize` carries the four distributions for real and sim; the markdown has the table."""
    real = [rm.team_season_shares(2015 + i, "CIN", room([200, 90, 50]), rm.REAL_RB, has_downs=False)
            for i in range(3)]
    sim = [rm.team_season_shares(2026 + i, "CIN", room([215, 78, 15]), rm.SIM_RB, has_downs=True)
           for i in range(3)]
    restored = [dict(r, **rm.restored_shares(r, room([215, 78, 15]), {})) for r in sim]

    summary = rm.summarize(real, sim, restored)

    for block in ("real", "sim", "sim_restored"):
        for key in rm.CARRY_KEYS:
            assert summary[block][key]["n"] == 3, (block, key)
    assert summary["real"]["rb_rushes"]["median"] == 340                # 200 + 90 + 50
    assert summary["sim"]["rb2_rushes"]["median"] == 78
    assert summary["sim"]["rb3_rushes"]["median"] == 15
    assert summary["sim_restored"]["rb3_rushes"]["median"] == 15
    # the per-row reads carry the split too
    assert {"rb2_rushes", "rb3_rushes"} <= set(summary["sim"]["worst_rb1"][0])
    assert {"rb2_rushes", "rb3_rushes"} <= set(summary["sim_restored"]["highest_rb1"][0])

    md = rm.markdown(summary)
    for label in ("RB1 carries", "RB2 carries", "RB3+ carries", "team RB carries"):
        assert f"| {label} |" in md
    assert "carries per team-season" in md

