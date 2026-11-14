"""Counterpart memory readers and their sheet keys (engines/counterpart_memory.py; COUNTERPART_MEMORY_PLAN U1).

Synthetic and offline: hand-built rows and a fake cursor that applies the same season/week/pair filters the real
queries do, so a test that says "the later week is excluded" is testing the reader, not the fixture. No database.
Run: pytest -m "not integration" tests/test_counterpart_memory.py
"""
import copy
import re

import pytest

from engines import counterpart_memory as cm
from engines.gm_rationale import validate_rationale
from newsroom import press_facts
from newsroom.press_facts import check_line

SEASON = 2036
USER, GM, OTHER = 1, 2, 3          # team 1 is JR's, team 2 the GM's, team 3 an unrelated club
ABBR = {1: "BUF", 2: "KC", 3: "NE"}


# ------------------------------------------------------------------------------------------------ fake cursor ---
class FakeCursor:
    """Scripted rows, filtered the way each reader's SQL filters them. Records every statement it is given."""

    def __init__(self, proposals=(), assets=(), negotiations=(), leaks=(), conferences=(), turns=(), missing=()):
        self.proposals = list(proposals)          # (id, season, week, status, team_a, team_b)
        self.assets = list(assets)                # (proposal_id, type, player_name, from, to, ds, rd, orig)
        self.negotiations = list(negotiations)    # {"id", "season", "week", "user", "gm", "status"}
        self.leaks = list(leaks)                  # (season, week, stage, leaker, detail, negotiation_id)
        self.conferences = list(conferences)      # {"id", "season", "week", "team_id", "subject_name"}
        self.turns = list(turns)                  # (conference_id, seq, speaker, kind, text)
        self.missing = set(missing)
        self.statements = []
        self._rows = []

    def execute(self, sql, params=None):
        s = " ".join(sql.split())
        self.statements.append(s)
        p = tuple(params or ())
        guard = re.search(r"to_regclass\('([^']+)'\)", s)
        if guard:
            self._rows = [(guard.group(1) not in self.missing,)]
        elif s.startswith("SELECT p.id, p.week, p.status"):
            season, week, a1, b1, a2, b2 = p
            rows = [r for r in self.proposals
                    if r[1] == season and r[2] < week
                    and ((r[4], r[5]) == (a1, b1) or (r[4], r[5]) == (a2, b2))
                    and r[3] in ("EXECUTED", "REJECTED", "EXPIRED", "STALLED")]
            rows.sort(key=lambda r: (-r[2], -r[0]))
            self._rows = [(r[0], r[2], r[3], r[4], r[5]) for r in rows]
        elif s.startswith("SELECT id, abbreviation FROM teams"):
            wanted = set(p[0])
            self._rows = [(1, "BUF"), (2, "KC"), (3, "NE")]
            self._rows = [r for r in self._rows if r[0] in wanted]
        elif s.startswith("SELECT a.proposal_id"):
            wanted = set(p[0])
            self._rows = [r for r in self.assets if r[0] in wanted]
        elif s.startswith("SELECT n.season, n.week"):
            season, u1, g1, u2, g2 = p
            rows = [n for n in self.negotiations
                    if n["status"] == "WALKED_AWAY" and n["season"] <= season
                    and ((n["user"], n["gm"]) == (u1, g1) or (n["user"], n["gm"]) == (u2, g2))]
            rows.sort(key=lambda n: (-n["season"], -n["week"]))
            self._rows = [(n["season"], n["week"], n["user"], n["gm"]) for n in rows[:1]]
        elif s.startswith("SELECT l.season"):
            season, u1, g1, u2, g2 = p
            talks = {n["id"]: n for n in self.negotiations}
            rows = []
            for r in self.leaks:
                n = talks.get(r[5])
                if not n or r[0] > season:
                    continue
                if (n["user"], n["gm"]) in ((u1, g1), (u2, g2)):
                    rows.append(r)
            rows.sort(key=lambda r: (-r[0], -r[1]))
            self._rows = [r[:5] for r in rows[:1]]
        elif s.startswith("SELECT season, week, team_id, subject_name"):
            self._rows = [(c["season"], c["week"], c["team_id"], c["subject_name"])
                          for c in self.conferences if c["id"] == p[0]]
        elif s.startswith("SELECT id, week FROM press_conferences"):
            team_id, season, week, current, subject_name, limit = p
            rows = [c for c in self.conferences
                    if c["team_id"] == team_id and c["season"] == season and c["week"] < week
                    and c["id"] != current and c["subject_name"] == subject_name]
            rows.sort(key=lambda c: (-c["week"], -c["id"]))
            self._rows = [(c["id"], c["week"]) for c in rows[:limit]]
        elif s.startswith("SELECT seq, speaker, kind, text"):
            self._rows = [t[1:] for t in self.turns if t[0] == p[0]]
        else:                                                # pragma: no cover - a new query needs a route
            raise AssertionError(f"unrouted SQL: {s}")

    def fetchone(self):
        return self._rows.pop(0) if self._rows else None

    def fetchall(self):
        rows, self._rows = self._rows, []
        return rows


def gm_cursor(**kw):
    proposals = kw.pop("proposals", [
        (1, SEASON, 5, "EXECUTED", USER, GM),
        (2, SEASON, 4, "REJECTED", GM, USER),
        (5, SEASON, 2, "EXPIRED", USER, GM),
        (3, SEASON, 8, "EXECUTED", USER, GM),        # this week's: after the current week
        (4, SEASON, 6, "EXECUTED", USER, OTHER),     # another pair
    ])
    assets = kw.pop("assets", [
        (1, "PLAYER", "Otis Jones", "KC", "BUF", None, None, None),
        (1, "PICK", None, "BUF", "KC", 2037, 3, "KC"),
        (2, "PLAYER", "Grant Bayless", "BUF", "KC", None, None, None),
        (5, "PLAYER", "Trent Vale", "KC", "BUF", None, None, None),
        (3, "PLAYER", "Nobody Future", "KC", "BUF", None, None, None),
        (4, "PLAYER", "Other Pair", "KC", "NE", None, None, None),
    ])
    return FakeCursor(proposals=proposals, assets=assets, **kw)


def coach_cursor(**kw):
    conferences = kw.pop("conferences", [
        {"id": 30, "season": SEASON, "week": 5, "team_id": 1, "subject_name": "Andy Reid"},   # current
        {"id": 10, "season": SEASON, "week": 4, "team_id": 1, "subject_name": "Andy Reid"},
        {"id": 11, "season": SEASON, "week": 3, "team_id": 1, "subject_name": "Andy Reid"},
        {"id": 12, "season": SEASON, "week": 2, "team_id": 1, "subject_name": "Andy Reid"},
        {"id": 13, "season": SEASON, "week": 1, "team_id": 1, "subject_name": "Andy Reid"},
    ])
    turns = kw.pop("turns", [
        # the current presser: never read back to the coach as "memory"
        (30, 1, "REPORTER", "QUESTION", "What do you make of this week?"),
        (30, 2, "SUBJECT", "ANSWER", "We are on to the next one."),
        # week 4: the reporter's question is the longest turn; only the coach's own answer may be quoted
        (10, 1, "REPORTER", "QUESTION",
         "Coach, why did the run defence fail so badly in the second half when you had the lead?"),
        (10, 2, "SUBJECT", "ANSWER", "They outplayed us inside and we missed tackles."),
        (10, 3, "SUBJECT", "ANSWER", "We will fix it."),
        # week 3: a refusal, then an unanswered question
        (11, 1, "REPORTER", "QUESTION", "Is your job safe?"),
        (11, 2, "SUBJECT", "NO_COMMENT", "No comment."),
        (11, 3, "REPORTER", "QUESTION", "Any update on the injury?"),
        # week 2: an ordinary answer
        (12, 1, "REPORTER", "QUESTION", "Talk about the loss."),
        (12, 2, "SUBJECT", "ANSWER", "They outplayed us, simple as that."),
        # week 1: the first presser has nothing before it
        (13, 1, "SUBJECT", "ANSWER", "First one."),
    ])
    return FakeCursor(conferences=conferences, turns=turns, **kw)


# ------------------------------------------------------------------------------------------------ gm history ---
def test_executed_deal_appears_and_another_pairs_does_not():
    h = cm.gm_history(gm_cursor(), SEASON, 7, USER, GM)
    assert [d["week"] for d in h["deals"]] == [5]
    deal = h["deals"][0]
    assert deal["status"] == "EXECUTED" and deal["outcome"] == ABBR[USER]
    assert deal["assets"] == [
        {"kind": "player", "name": "Otis Jones", "from": "KC", "to": "BUF"},
        {"kind": "pick", "name": "2037 R3 (KC)", "from": "BUF", "to": "KC"},
    ]
    assert "Other Pair" not in str(h["deals"])


def test_a_stall_appears_newest_first():
    h = cm.gm_history(gm_cursor(), SEASON, 7, USER, GM)
    assert [s["week"] for s in h["stalls"]] == [4, 2]
    assert h["stalls"][0]["status"] == "REJECTED"
    assert h["stalls"][0]["assets"][0] == {"kind": "player", "name": "Grant Bayless",
                                           "from": "BUF", "to": "KC"}


def test_a_later_week_is_not_history():
    h = cm.gm_history(gm_cursor(), SEASON, 7, USER, GM)
    assert all(e["week"] < 7 for e in h["deals"] + h["stalls"])
    assert "Nobody Future" not in str(h)


def test_walk_away_and_leak_are_read_for_the_pair():
    talks = [
        {"id": 1, "season": SEASON, "week": 6, "user": USER, "gm": GM, "status": "OPEN"},
        {"id": 2, "season": SEASON, "week": 7, "user": USER, "gm": GM, "status": "WALKED_AWAY"},
        {"id": 3, "season": SEASON, "week": 3, "user": USER, "gm": OTHER, "status": "WALKED_AWAY"},
    ]
    leaks = [
        (SEASON, 6, "CLOSE", GM, {"teams": ["BUF", "KC"], "picks": 1}, 1),
        (SEASON, 4, "OPENED", GM, {"teams": ["BUF", "NE"]}, 3),
    ]
    h = cm.gm_history(gm_cursor(negotiations=talks, leaks=leaks), SEASON, 9, USER, GM)
    assert h["walk_aways"] == [{"season": SEASON, "week": 7, "outcome": "BUF"}]
    assert h["leaks"][0]["week"] == 6 and h["leaks"][0]["leaker"] == "KC"


def test_lines_are_spoken_facts_and_capped():
    talks = [{"id": 2, "season": SEASON, "week": 7, "user": USER, "gm": GM, "status": "WALKED_AWAY"}]
    leaks = [(SEASON, 6, "CLOSE", GM, {"teams": ["BUF", "KC"]}, 2)]
    h = cm.gm_history(gm_cursor(negotiations=talks, leaks=leaks), SEASON, 8, USER, GM)
    assert len(h["lines"]) == cm.GM_LINE_LIMIT == 3
    assert h["lines"][0] == "Week 5: you sent a 2037 third for Otis Jones; it went through."
    assert h["lines"][1] == "Week 4: a package for Grant Bayless went nowhere."
    assert h["lines"][2] == "You walked away from him in week 7."
    # a line never names a team or a player the entries do not carry
    assert "Other Pair" not in " ".join(h["lines"]) and "Nobody Future" not in " ".join(h["lines"])


def test_missing_optional_tables_return_empty_lists():
    cur = gm_cursor(missing={"gm_trade_negotiations", "gm_trade_leaks"})
    h = cm.gm_history(cur, SEASON, 7, USER, GM)
    assert len(h["deals"]) == 1 and h["walk_aways"] == [] and h["leaks"] == []
    missing_all = cm.gm_history(gm_cursor(missing={"gm_trade_proposals"}), SEASON, 7, USER, GM)
    assert missing_all == {"deals": [], "stalls": [], "walk_aways": [], "leaks": [], "lines": []}


def test_every_statement_is_a_select():
    cur = gm_cursor(negotiations=[], leaks=[])
    cm.gm_history(cur, SEASON, 7, USER, GM)
    ccur = coach_cursor()
    cm.coach_press_history(ccur, 30)
    for statement in cur.statements + ccur.statements:
        assert statement.lstrip().upper().startswith(("SELECT", "WITH")), statement


# ------------------------------------------------------------------------------------------------ coach press ---
def test_coach_quotes_are_his_answers_not_the_reporters_questions():
    h = cm.coach_press_history(coach_cursor(), 30)
    texts = [q["text"] for q in h["quotes"]]
    assert texts[0] == "They outplayed us inside and we missed tackles."   # the longest of week 4
    assert all("?" not in t for t in texts)
    assert [q["week"] for q in h["quotes"]] == [4, 2]
    assert "We are on to the next one." not in texts                     # this week is not memory
    assert "First one." not in texts                                     # capped at COACH_PRESSERS pressers


def test_dodged_questions_are_the_refusals_and_the_unanswered():
    h = cm.coach_press_history(coach_cursor(), 30)
    assert h["dodged"] == ["Is your job safe?", "Any update on the injury?"]


def test_the_first_presser_remembers_nothing():
    assert cm.coach_press_history(coach_cursor(), 13) == {"quotes": [], "dodged": []}


def test_missing_conference_or_tables_are_empty():
    assert cm.coach_press_history(coach_cursor(), 999) == {"quotes": [], "dodged": []}
    cur = coach_cursor(missing={"press_conferences"})
    assert cm.coach_press_history(cur, 30) == {"quotes": [], "dodged": []}


def test_coach_pressers_cap_comes_from_the_constant():
    conferences = [{"id": 40, "season": SEASON, "week": 6, "team_id": 1, "subject_name": "Andy Reid"}]
    turns = []
    for n, week in enumerate((5, 4, 3, 2), start=1):
        conferences.append({"id": 40 + n, "season": SEASON, "week": week, "team_id": 1,
                            "subject_name": "Andy Reid"})
        turns.append((40 + n, 1, "SUBJECT", "ANSWER", f"Week {week} answer."))
    h = cm.coach_press_history(coach_cursor(conferences=conferences, turns=turns), 40)
    assert [q["week"] for q in h["quotes"]] == [5, 4, 3]
    assert len(h["quotes"]) == cm.COACH_PRESSERS == 3


# ------------------------------------------------------------------------------------------------ the block ---
def test_history_block_is_empty_without_lines():
    assert cm.history_block([], "WHAT YOU TOLD HIM BEFORE") == ""
    assert cm.history_block(None, "WHAT YOU TOLD HIM BEFORE") == ""
    assert cm.history_block(["", "   "], "ANY") == ""


def test_history_block_heading_then_one_dash_line_each():
    block = cm.history_block(["Week 5: it went through.", "You walked away in week 7."], "YOUR HISTORY WITH HIM")
    assert block == ("YOUR HISTORY WITH HIM\n"
                     "- Week 5: it went through.\n"
                     "- You walked away in week 7.")


# ------------------------------------------------------------------------------------------------ sheet keys ---
def gm_sheet():
    return {
        "teams": {"a": {"team_id": USER, "abbr": "BUF", "team": "Buffalo Bills",
                        "nickname": "Bills", "gm": "JR", "voice": "plain"},
                  "b": {"team_id": GM, "abbr": "KC", "team": "Kansas City Chiefs",
                        "nickname": "Chiefs", "gm": "Brett Veach", "voice": "plain"}},
        "assets": [{"kind": "player", "name": "Star Player", "from": "KC", "to": "BUF"}],
        "season": SEASON, "week": 7, "trigger": "USER",
    }


def test_gm_sheet_keys_add_the_earlier_player_as_earlier():
    history = cm.gm_history(gm_cursor(), SEASON, 7, USER, GM)
    sheet = gm_sheet()
    untouched = copy.deepcopy(sheet)
    new = cm.history_sheet_keys("gm", history, sheet)
    assert sheet == untouched                                   # never mutates the input
    assert new is not sheet
    earlier = [a for a in new["assets"] if a.get("earlier")]
    assert [a["name"] for a in earlier] == ["Otis Jones", "Grant Bayless", "Trent Vale"]
    assert earlier[0] == {"kind": "player", "name": "Otis Jones", "earlier": True, "from": "KC", "to": "BUF"}
    assert all(a["kind"] == "player" for a in earlier)          # picks need no entry
    assert sum(1 for a in new["assets"] if a["name"] == "Star Player") == 1
    # the name check now accepts a reply that names him, through a real validate_rationale
    league = {"players": {"OTIS JONES", "STAR PLAYER", "SOMEBODY ELSE"}, "teams": set()}
    ok, why = validate_rationale("We nearly had Otis Jones ourselves.", new, league)
    assert ok, why
    ok, why = validate_rationale("We nearly had Somebody Else ourselves.", new, league)
    assert not ok and "Somebody Else" in why


def test_gm_sheet_keys_do_not_duplicate_a_name_already_on_the_sheet():
    history = cm.gm_history(gm_cursor(), SEASON, 7, USER, GM)
    sheet = gm_sheet()
    sheet["assets"].append({"kind": "player", "name": "Otis Jones", "from": "KC", "to": "BUF"})
    new = cm.history_sheet_keys("gm", history, sheet)
    assert sum(1 for a in new["assets"] if a["name"] == "Otis Jones") == 1
    # the other remembered players still arrive, and no pick is added as an asset
    assert [a["name"] for a in new["assets"] if a.get("earlier")] == ["Grant Bayless", "Trent Vale"]


def coach_sheet():
    """A coach's press sheet after the game the quoted presser was about (KC 24, BUF 17)."""
    return {
        "game": {"id": 9, "season": SEASON, "week": 4,
                 "home": {"abbr": "KC"}, "away": {"abbr": "BUF"},
                 "final": {"home": 24, "away": 17},
                 "quarter_scores": {"KC": [7, 7, 3, 7], "BUF": [0, 10, 0, 7]}},
        "teams": [
            {"team_id": GM, "abbr": "KC", "name": "Chiefs", "city": "Kansas City", "home": True,
             "record_after": "6-2", "line": {"sacks": 4, "yards": 350},
             "coach": {"name": "Andy Reid"}},
            {"team_id": USER, "abbr": "BUF", "name": "Bills", "city": "Buffalo", "home": False,
             "record_after": "5-3", "line": {"sacks": 1, "yards": 300},
             "coach": {"name": "Sean McDermott"}},
        ],
        "names": ["Andy Reid", "Sean McDermott"],
        "numbers": [["score", "KC", 24], ["score", "BUF", 17], ["points", "KC", 24], ["points", "BUF", 17],
                    ["sacks", "KC", 4], ["sacks", "BUF", 1], ["yards", "KC", 350], ["yards", "BUF", 300]],
    }


COACH_HISTORY = {"quotes": [
    {"week": 4, "text": "We won 24-17 and Otis Jones had 4 sacks."},
    {"week": 2, "text": "They outplayed us, simple as that."},
], "dodged": []}


def test_coach_sheet_keys_put_the_quoted_score_and_stat_on_the_sheet():
    sheet = coach_sheet()
    untouched = copy.deepcopy(sheet)
    new = cm.history_sheet_keys("coach", COACH_HISTORY, sheet)
    assert sheet == untouched                                   # never mutates the input
    assert new is not sheet
    assert ["last_presser", "number_1", 24] in new["numbers"]
    assert ["last_presser", "number_2", 17] in new["numbers"]
    assert ["last_presser", "number_3", 4] in new["numbers"]
    assert "Otis Jones" in new["names"]                         # the quoted name is gate-legal now

    # One row per distinct value with its own subject key: `press_facts._CheckContext` keys `numbers` by
    # (stat, subject), so a repeated ("last_presser", "number") row would lose every value but the last.
    ctx = press_facts._CheckContext(new, "Dave Canales")
    assert ctx.numbers[("last_presser", "number_1")] == 24
    assert ctx.numbers[("last_presser", "number_2")] == 17
    assert ctx.numbers[("last_presser", "number_3")] == 4
    assert len([k for k in ctx.numbers if k[0] == "last_presser"]) == 3

    # The callback the coach may say, checked by the real checker. `check_line` keys `numbers` by (stat, subject),
    # so the quoted score/stat below is legal because the quoted presser's own sheet carries it; the rows above
    # are the history the checker will read once U3 teaches it `last_presser` (COUNTERPART_MEMORY_PLAN U3).
    text = "We won 24-17 and Otis Jones had 4 sacks."
    assert check_line(text, new, "Andy Reid") == []
    # an invented score or stat is still refused
    invented = check_line("We won 31-10 and Otis Jones had 9 sacks.", new, "Andy Reid")
    assert invented, "an invented number must not pass"
    assert {issue["claim"] for issue in invented} == {"31-10", "9 sacks"}


def test_coach_sheet_keys_dedupe_equal_numbers_and_keep_distinct_ones():
    history = {"quotes": [{"week": 4, "text": "We won 24-17, after winning 24-10 the week before."}],
               "dodged": []}
    new = cm.history_sheet_keys("coach", history, coach_sheet())
    rows = [r for r in new["numbers"] if r[0] == "last_presser"]
    assert rows == [["last_presser", "number_1", 24], ["last_presser", "number_2", 17],
                    ["last_presser", "number_3", 10]]
    ctx = press_facts._CheckContext(new, "Dave Canales")
    assert ctx.numbers[("last_presser", "number_1")] == 24      # the repeated 24 did not overwrite it
    assert ctx.numbers[("last_presser", "number_2")] == 17


def test_coach_sheet_keys_leave_an_unknown_kind_alone():
    sheet = coach_sheet()
    assert cm.history_sheet_keys("owner", COACH_HISTORY, sheet) == sheet
