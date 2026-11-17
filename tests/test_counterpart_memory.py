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
        self.turns = list(turns)                  # (conference_id, seq, speaker, kind, text[, on_record])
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
            season, season2, week, u1, g1, u2, g2 = p
            rows = [n for n in self.negotiations
                    if n["status"] == "WALKED_AWAY"
                    and (n["season"] < season or (n["season"] == season2 and n["week"] < week))
                    and ((n["user"], n["gm"]) == (u1, g1) or (n["user"], n["gm"]) == (u2, g2))]
            rows.sort(key=lambda n: (-n["season"], -n["week"]))
            self._rows = [(n["season"], n["week"], n["user"], n["gm"]) for n in rows[:1]]
        elif s.startswith("SELECT l.season"):
            season, season2, week, u1, g1, u2, g2 = p
            talks = {n["id"]: n for n in self.negotiations}
            rows = []
            for r in self.leaks:
                n = talks.get(r[5])
                # the same bound the deals keep: a later season, or this season's current week, is not history
                if not n or r[0] > season or (r[0] == season2 and r[1] >= week):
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
            m_eq = re.search(r"\bstatus\s*=\s*'([^']+)'", s)
            m_in = re.search(r"\bstatus\s+IN\s*\(([^)]+)\)", s, re.IGNORECASE)
            if m_eq:
                allowed = {m_eq.group(1)}
                rows = [c for c in rows if c.get("status", "CLOSED") in allowed]
            elif m_in:
                allowed = set(re.findall(r"'([^']+)'", m_in.group(1)))
                rows = [c for c in rows if c.get("status", "CLOSED") in allowed]
            rows.sort(key=lambda c: (-c["week"], -c["id"]))
            self._rows = [(c["id"], c["week"]) for c in rows[:limit]]
        elif s.startswith("SELECT seq, speaker, kind, text, on_record FROM press_turns"):
            self._rows = [
                (t[1], t[2], t[3], t[4], t[5] if len(t) > 5 else True)
                for t in self.turns if t[0] == p[0]
            ]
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
        (2, "PLAYER", "Jourdan Lewis", "KC", "BUF", None, None, None),     # the man JR was after in the stall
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
    assert [(a["kind"], a["name"], a["from"], a["to"]) for a in h["stalls"][0]["assets"]] == [
        ("player", "Grant Bayless", "BUF", "KC"), ("player", "Jourdan Lewis", "KC", "BUF")]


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
    assert h["walk_aways"] == [{"season": SEASON, "week": 7, "outcome": "BUF", "speaker_walked": True}]
    assert h["leaks"][0]["week"] == 6 and h["leaks"][0]["leaker"] == "KC"


def test_a_walk_away_or_a_leak_after_this_week_is_not_history():
    """The same bound the deals keep (audit-cp M-1538 F4): read at week 5, the week-9 walk-away does not exist yet
    and the live talk's own week-5 leak is not something the GM may have heard about."""
    talks = [
        {"id": 1, "season": SEASON, "week": 5, "user": USER, "gm": GM, "status": "OPEN"},
        {"id": 2, "season": SEASON, "week": 9, "user": USER, "gm": GM, "status": "WALKED_AWAY"},
    ]
    leaks = [(SEASON, 5, "OPENED", GM, {"teams": ["BUF", "KC"]}, 1),
             (SEASON, 9, "CLOSE", GM, {"teams": ["BUF", "KC"]}, 2)]
    h = cm.gm_history(gm_cursor(negotiations=talks, leaks=leaks), SEASON, 5, USER, GM)
    assert h["walk_aways"] == [] and h["leaks"] == []
    assert not any("walked away" in line or "word of your talks" in line for line in h["lines"])
    # ... and one week later they are: the same rows, read at week 10
    later = cm.gm_history(gm_cursor(negotiations=talks, leaks=leaks), SEASON, 10, USER, GM)
    assert later["walk_aways"][0]["week"] == 9 and later["leaks"][0]["week"] == 9


@pytest.mark.integration
def test_the_week_bound_is_in_the_sql_on_postgres(scratch_pg):
    """The offline fake above mirrors the reader's own SQL, so only the server shows the query's real filter: on the
    parent the week-9 walk-away and the live talk's own week-5 leak came back when the league was in week 5
    (audit-cp M-1538 F4)."""
    cur = scratch_pg
    cur.execute("CREATE TABLE teams (id integer, abbreviation text)")
    cur.execute("CREATE TABLE gm_trade_proposals (id integer, season integer, week integer, status text, "
                "team_a_id integer, team_b_id integer)")
    cur.execute("CREATE TABLE gm_trade_negotiations (id integer, season integer, week integer, "
                "user_team_id integer, gm_team_id integer, status text)")
    cur.execute("CREATE TABLE gm_trade_leaks (id integer, season integer, week integer, stage text, "
                "leaker_team_id integer, detail jsonb, negotiation_id integer)")
    cur.execute("INSERT INTO teams VALUES (1, 'BUF'), (2, 'KC')")
    cur.execute("INSERT INTO gm_trade_negotiations VALUES "
                "(1, %s, 5, 1, 2, 'OPEN'), (2, %s, 9, 1, 2, 'WALKED_AWAY')", (SEASON, SEASON))
    cur.execute("INSERT INTO gm_trade_leaks VALUES "
                "(1, %s, 5, 'OPENED', 2, '{}'::jsonb, 1), (2, %s, 9, 'CLOSE', 2, '{}'::jsonb, 2)",
                (SEASON, SEASON))

    week5 = cm.gm_history(cur, SEASON, 5, USER, GM)
    assert week5["walk_aways"] == [] and week5["leaks"] == []
    week10 = cm.gm_history(cur, SEASON, 10, USER, GM)
    assert week10["walk_aways"] == [{"season": SEASON, "week": 9, "outcome": "BUF", "speaker_walked": True}]
    assert week10["leaks"][0]["week"] == 9 and week10["leaks"][0]["leaker"] == "KC"


def test_a_walk_away_from_last_season_is_still_history():
    talks = [{"id": 2, "season": SEASON - 1, "week": 18, "user": USER, "gm": GM, "status": "WALKED_AWAY"}]
    h = cm.gm_history(gm_cursor(negotiations=talks), SEASON, 2, USER, GM)
    assert h["walk_aways"] == [{"season": SEASON - 1, "week": 18, "outcome": "BUF", "speaker_walked": True}]
    assert "I walked away from you in week 18 of 2035." in h["lines"]


def test_a_reversed_pair_walk_away_is_you_not_i():
    # the pair is read both ways: BUF's GM (the row's gm side, team 1) walked away from KC, but KC's GM is the
    # speaker, so it is "You walked away from me", never "I" (audit-cp M-1550 N2).
    talks = [{"id": 5, "season": SEASON, "week": 3, "user": GM, "gm": USER, "status": "WALKED_AWAY"}]
    h = cm.gm_history(gm_cursor(negotiations=talks), SEASON, 7, USER, GM)
    assert h["walk_aways"][0]["speaker_walked"] is False
    assert "You walked away from me in week 3." in h["lines"]
    assert not any("I walked away" in line for line in h["lines"])


def test_lines_are_spoken_facts_and_capped():
    talks = [{"id": 2, "season": SEASON, "week": 7, "user": USER, "gm": GM, "status": "WALKED_AWAY"}]
    leaks = [(SEASON, 6, "CLOSE", GM, {"teams": ["BUF", "KC"]}, 2)]
    h = cm.gm_history(gm_cursor(negotiations=talks, leaks=leaks), SEASON, 8, USER, GM)
    assert len(h["lines"]) == cm.GM_LINE_LIMIT == 3
    assert h["lines"][0] == "Week 5: you sent a 2037 third for Otis Jones; it went through."
    # the stall names the man JR wanted — the one the GM would have sent — not the one JR offered (F3)
    assert h["lines"][1] == "Week 4: a package for Jourdan Lewis went nowhere."
    # WALKED_AWAY is the GM's own walk-away, so the GM says "I", never "you" (F3)
    assert h["lines"][2] == "I walked away from you in week 7."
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


def test_dodged_questions_are_only_explicit_refusals():
    h = cm.coach_press_history(coach_cursor(), 30)
    assert h["dodged"] == ["Is your job safe?"]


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


# ------------------------------------------------------------------- the memory guards (real PostgreSQL, F5) ---
# audit-cp M-1538 F5: on PostgreSQL a failed statement aborts the caller's whole transaction, so a guard that only
# caught the exception left every later query raising `InFailedSqlTransaction` and the turn FAILED. The SQLite fake
# cannot show it; these run in a throwaway schema of madden_test / a mu_scratch_* database.

@pytest.mark.integration
def test_a_failed_pair_memory_read_leaves_the_transaction_usable(scratch_pg):
    from engines.inbox.kinds import gm_talk
    cur = scratch_pg
    cur.execute("CREATE TABLE gm_trade_proposals (id serial)")      # no season/week/status columns: the read fails
    assert gm_talk._pair_history(cur, {"season": SEASON, "week": 5, "team_id": USER}, GM) == {}
    cur.execute("SELECT 1")
    assert cur.fetchone() == (1,)                                   # the turn can go on writing


@pytest.mark.integration
def test_a_failed_coach_memory_read_leaves_the_transaction_usable(scratch_pg):
    from newsroom import press_room
    cur = scratch_pg
    cur.execute("CREATE TABLE press_conferences (id integer, season integer, week integer, team_id integer)")
    assert press_room._coach_memory(cur, 1) == {"quotes": [], "dodged": []}
    cur.execute("SELECT 1")
    assert cur.fetchone() == (1,)


@pytest.mark.integration
def test_the_guards_still_read_when_the_tables_are_there(scratch_pg):
    """The savepoint is not a short circuit: with the tables present the reader's own rows come back."""
    from engines.inbox.kinds import gm_talk
    cur = scratch_pg
    for table in ("teams", "gm_trade_proposals"):
        cur.execute(f"CREATE TABLE {table} (id integer)")
    cur.execute("ALTER TABLE gm_trade_proposals ADD COLUMN season integer, ADD COLUMN week integer, "
                "ADD COLUMN status text, ADD COLUMN team_a_id integer, ADD COLUMN team_b_id integer")
    cur.execute("ALTER TABLE teams ADD COLUMN abbreviation text")
    cur.execute("INSERT INTO teams VALUES (1, 'BUF'), (2, 'KC')")
    cur.execute("INSERT INTO gm_trade_proposals (id, season, week, status, team_a_id, team_b_id) "
                "VALUES (7, %s, 3, 'EXECUTED', 1, 2)", (SEASON,))
    h = gm_talk._pair_history(cur, {"season": SEASON, "week": 5, "team_id": USER}, GM)
    assert h["deals"] and h["deals"][0]["week"] == 3
    cur.execute("SELECT 1")
    assert cur.fetchone() == (1,)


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
    assert [a["name"] for a in earlier] == ["Otis Jones", "Grant Bayless", "Jourdan Lewis", "Trent Vale"]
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
    assert [a["name"] for a in new["assets"] if a.get("earlier")] == ["Grant Bayless", "Jourdan Lewis",
                                                                         "Trent Vale"]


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

    # The memory block's quotes ride on the sheet, so the checker knows each number's kind (audit-cp M-1538 F2),
    # and each quote keeps its week so an explicit "in week N" callback is checkable (D32).
    assert new["memory"]["quotes"] == [
        {"text": "We won 24-17 and Otis Jones had 4 sacks.", "week": 4, "off_record": False},
        {"text": "They outplayed us, simple as that.", "week": 2, "off_record": False}]
    assert (24, 17) in ctx.memory_scores and (17, 24) in ctx.memory_scores
    # First-person / unrostered quotes resolve to the speaker's default team ("KC" on coach_sheet()), so
    # ("KC", "sacks", 4) is stored instead of (None, "sacks", 4) (N6).
    assert ("KC", "sacks", 4) in ctx.memory_stats

    # The callback the coach may say, checked by the real checker: a line that points back at the earlier presser
    # may repeat its score and stat.
    text = "Last week I said we won 24-17 and Otis Jones had 4 sacks."
    assert check_line(text, new, "Andy Reid") == []
    text = "We won that one 24-17, and Otis had 4 sacks."
    assert check_line(text, new, "Andy Reid") == []
    # an invented score or stat is still refused
    invented = check_line("Last week we won 31-10 and Otis Jones had 9 sacks.", new, "Andy Reid")
    assert invented, "an invented number must not pass"
    assert {issue["claim"] for issue in invented} == {"31-10", "9 sacks"}

    # Opponent-against-us memory must NOT be keyed onto the speaker's team (N6 negative).
    opp_history = {"quotes": [{"week": 4, "text": "Saquon Barkley had a big day against us, 138 rushing yards."}],
                   "dodged": []}
    opp_new = cm.history_sheet_keys("coach", opp_history, coach_sheet())
    opp_ctx = press_facts._CheckContext(opp_new, "Andy Reid")
    assert ("KC", "rush_yards", 138.0) not in opp_ctx.memory_stats
    assert check_line("Last week I said we ran for 138 yards.", opp_new, "Andy Reid")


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


def test_coach_sheet_keys_first_person_memory_matches_callback():
    history = {"quotes": [{"week": 4, "text": "We ran for 138 yards in the opener."}], "dodged": []}
    new = cm.history_sheet_keys("coach", history, coach_sheet())
    ctx = press_facts._CheckContext(new, "Andy Reid")
    assert ("KC", "rush_yards", 138) in ctx.memory_stats
    assert check_line("Last week I said we ran for 138 yards.", new, "Andy Reid") == []
    assert check_line("Last week I said Kansas City ran for 138 yards.", new, "Andy Reid") == []
    assert check_line("Last week I said we threw for 138 yards.", new, "Andy Reid")
    assert check_line("We ran for 138 yards today.", new, "Andy Reid")


def test_coach_sheet_keys_carry_the_quote_week_for_an_explicit_callback():
    """D32: an explicit "in week N" must name the week the remembered quote was said; a fuzzy phrase is colour."""
    history = {"quotes": [{"week": 1, "text": "We ran for 138 yards in the opener."}], "dodged": []}
    new = cm.history_sheet_keys("coach", history, coach_sheet())
    assert new["memory"]["quotes"] == [
        {"text": "We ran for 138 yards in the opener.", "week": 1, "off_record": False}]
    ctx = press_facts._CheckContext(new, "Andy Reid")
    assert ctx.memory_stat_weeks[("KC", "rush_yards", 138)] == {1}
    # the week it was said still answers
    assert check_line("Like I said in week 1, we ran for 138 yards.", new, "Andy Reid") == []
    # another past week is a fact error, not a callback
    bad = check_line("Like I said in week 2, we ran for 138 yards.", new, "Andy Reid")
    assert bad and [issue["claim"] for issue in bad] == ["138 yards"]
    # a fuzzy phrase stays unverified (D32: only explicit numbers are checked)
    assert check_line("Like I said last week, we ran for 138 yards.", new, "Andy Reid") == []


def test_coach_sheet_keys_leave_an_unknown_kind_alone():
    sheet = coach_sheet()
    assert cm.history_sheet_keys("owner", COACH_HISTORY, sheet) == sheet


def test_coach_press_history_ignores_non_closed_pressers():
    conferences = [
        {"id": 50, "season": SEASON, "week": 7, "team_id": 1, "subject_name": "Andy Reid", "status": "SCHEDULED"},
        {"id": 51, "season": SEASON, "week": 6, "team_id": 1, "subject_name": "Andy Reid", "status": "DECLINED"},
        {"id": 52, "season": SEASON, "week": 5, "team_id": 1, "subject_name": "Andy Reid", "status": "FAILED"},
        {"id": 53, "season": SEASON, "week": 4, "team_id": 1, "subject_name": "Andy Reid", "status": "LIVE"},
        {"id": 54, "season": SEASON, "week": 3, "team_id": 1, "subject_name": "Andy Reid", "status": "REVIEW"},
        {"id": 55, "season": SEASON, "week": 2, "team_id": 1, "subject_name": "Andy Reid", "status": "CLOSED"},
    ]
    turns = []
    for cid in (51, 52, 53, 54):
        turns.append((cid, 1, "REPORTER", "QUESTION", f"Refused in {cid}?"))
        turns.append((cid, 2, "SUBJECT", "NO_COMMENT", "Next question."))
        turns.append((cid, 3, "REPORTER", "QUESTION", f"Quote in {cid}?"))
        turns.append((cid, 4, "SUBJECT", "ANSWER", f"Non-closed answer {cid}."))
    turns.append((55, 1, "REPORTER", "QUESTION", "Week 2 closed?"))
    turns.append((55, 2, "SUBJECT", "ANSWER", "Week 2 closed answer."))
    turns.append((55, 3, "REPORTER", "QUESTION", "Week 2 refused?"))
    turns.append((55, 4, "SUBJECT", "NO_COMMENT", "No comment."))

    cur = FakeCursor(conferences=conferences, turns=turns)
    h = cm.coach_press_history(cur, 50)
    assert h == {
        "quotes": [{"week": 2, "text": "Week 2 closed answer.", "off_record": False}],
        "dodged": ["Week 2 refused?"],
    }


def test_user_closed_presser_open_question_not_dodged_and_answer_kept():
    """D19 + F7: JR's typed USER answer stays in coach memory, while a trailing picked question left open when
    clicking 'That's all, thanks' (`CLOSED`) does not surface as dodged."""
    conferences = [
        {"id": 68, "season": SEASON, "week": 6, "team_id": 1, "subject_name": "Mike Evans", "controller": "USER",
         "status": "LIVE"},
        {"id": 47, "season": SEASON, "week": 4, "team_id": 1, "subject_name": "Mike Evans", "controller": "USER",
         "status": "CLOSED", "end_reason": "SUBJECT_ENDED"},
    ]
    turns = [
        (47, 1, "SUBJECT", "OPENING", "Good team win."),
        (47, 2, "REPORTER", "QUESTION", "Coach, what worked in the fourth quarter?"),
        (47, 3, "SUBJECT", "ANSWER", "We protected the football and finished drives."),
        (47, 4, "REPORTER", "QUESTION", "Coach, Devin Lloyd had three catches — what does he do for this offense?"),
    ]
    cur = FakeCursor(conferences=conferences, turns=turns)
    h = cm.coach_press_history(cur, 68)
    assert h == {
        "quotes": [{"week": 4, "text": "We protected the football and finished drives.", "off_record": False}],
        "dodged": [],
    }


def test_coach_press_history_records_off_record_flag():
    """D30: off-the-record answers stay in coach memory with `off_record: True` taken from `on_record`."""
    conferences = [
        {"id": 70, "season": SEASON, "week": 5, "team_id": 1, "subject_name": "Andy Reid", "status": "LIVE"},
        {"id": 69, "season": SEASON, "week": 4, "team_id": 1, "subject_name": "Andy Reid", "status": "CLOSED"},
        {"id": 68, "season": SEASON, "week": 3, "team_id": 1, "subject_name": "Andy Reid", "status": "CLOSED"},
    ]
    turns = [
        (69, 1, "REPORTER", "QUESTION", "What happened on third down?"),
        (69, 2, "SUBJECT", "ANSWER", "Off the record, the protection broke down.", False),
        (68, 1, "REPORTER", "QUESTION", "How was the defense?"),
        (68, 2, "SUBJECT", "ANSWER", "They played fast all night.", True),
    ]
    h = cm.coach_press_history(FakeCursor(conferences=conferences, turns=turns), 70)
    assert h == {
        "quotes": [
            {"week": 4, "text": "Off the record, the protection broke down.", "off_record": True},
            {"week": 3, "text": "They played fast all night.", "off_record": False},
        ],
        "dodged": [],
    }


def test_fake_cursor_filters_status_regardless_of_sql_spelling():
    """M-1703 F-2: FakeCursor filters on the `status` column for both `=` and `IN (...)` predicates."""
    conferences = [
        {"id": 1, "season": SEASON, "week": 2, "team_id": 1, "subject_name": "Andy Reid", "status": "CLOSED"},
        {"id": 2, "season": SEASON, "week": 3, "team_id": 1, "subject_name": "Andy Reid", "status": "REVIEW"},
    ]
    cur = FakeCursor(conferences=conferences)
    cur.execute(
        "SELECT id, week FROM press_conferences WHERE team_id = %s AND season = %s "
        "AND week < %s AND id <> %s AND subject_name = %s AND status IN ('CLOSED') LIMIT %s",
        (1, SEASON, 5, 99, "Andy Reid", 3),
    )
    assert cur.fetchall() == [(1, 2)]


@pytest.mark.integration
def test_coach_press_history_on_postgres(scratch_pg):
    """Real PostgreSQL check for `coach_press_history` (M-1703 F-2 & D30): CLOSED status filter, explicit-only
    dodged questions (trailing open questions not dodged), and `on_record` -> `off_record` flag."""
    cur = scratch_pg
    cur.execute("CREATE TABLE press_conferences (id serial primary key, season integer, week integer, "
                "team_id integer, subject_name text, controller text, status text)")
    cur.execute("CREATE TABLE press_turns (id serial primary key, conference_id integer, seq integer, "
                "speaker text, kind text, text text, source text, on_record boolean NOT NULL DEFAULT TRUE)")

    def add_presser(week, status, controller="AGENT", turns=()):
        cur.execute(
            "INSERT INTO press_conferences (season, week, team_id, subject_name, controller, status) "
            "VALUES (%s, %s, 9001, 'Audit Coach', %s, %s) RETURNING id",
            (SEASON, week, controller, status),
        )
        cid = cur.fetchone()[0]
        for seq, turn in enumerate(turns, 1):
            speaker, kind, text = turn[:3]
            on_record = turn[3] if len(turn) > 3 else True
            source = "USER" if controller == "USER" and speaker == "SUBJECT" else "AGENT"
            cur.execute(
                "INSERT INTO press_turns (conference_id, seq, speaker, kind, text, source, on_record) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                (cid, seq, speaker, kind, text, source, on_record),
            )
        return cid

    add_presser(1, "CLOSED", "USER", [
        ("REPORTER", "QUESTION", "Q1?"),
        ("SUBJECT", "ANSWER", "JR words.", True),
        ("REPORTER", "QUESTION", "Trailing?"),
    ])
    add_presser(2, "CLOSED", "AGENT", [
        ("REPORTER", "QUESTION", "Job safe?"),
        ("SUBJECT", "NO_COMMENT", "Next."),
    ])
    add_presser(3, "CLOSED", "USER", [
        ("REPORTER", "QUESTION", "Off?"),
        ("SUBJECT", "ANSWER", "Off-record note with 24-17.", False),
    ])
    for wk, st in ((4, "FAILED"), (5, "DECLINED"), (6, "REVIEW")):
        add_presser(wk, st, "AGENT", [
            ("REPORTER", "QUESTION", f"{st}?"),
            ("SUBJECT", "ANSWER", f"{st} words."),
        ])
    now = add_presser(7, "SCHEDULED")

    want = {
        "quotes": [
            {"week": 3, "text": "Off-record note with 24-17.", "off_record": True},
            {"week": 1, "text": "JR words.", "off_record": False},
        ],
        "dodged": ["Job safe?"],
    }
    assert cm.coach_press_history(cur, now) == want

    # Case B: only CLOSED pressers remain -> isolates trailing-question dodge & off_record from status filter.
    cur.execute("DELETE FROM press_conferences WHERE team_id = 9001 AND status IN ('FAILED', 'DECLINED', 'REVIEW')")
    assert cm.coach_press_history(cur, now) == want



def test_off_record_quote_keeps_its_flag_and_adds_no_gate_legal_facts():
    """JR 2026-11-17 (M-1828, audit-c1 MED-1): an off-record remark is never gate-legal, not even its names."""
    history = {"quotes": [
        {"week": 3, "text": "Between us, Otis Jones had 4 sacks and we won 27-20.", "off_record": True},
        {"week": 2, "text": "We won 31-17 and the front seven set the tone.", "off_record": False},
    ], "dodged": []}
    new = cm.history_sheet_keys("coach", history, coach_sheet())
    assert new["memory"]["quotes"] == [
        {"text": "Between us, Otis Jones had 4 sacks and we won 27-20.", "week": 3, "off_record": True},
        {"text": "We won 31-17 and the front seven set the tone.", "week": 2, "off_record": False}]
    rows = [r for r in new["numbers"] if r[0] == "last_presser"]
    assert rows == [["last_presser", "number_1", 31], ["last_presser", "number_2", 17]]
    assert "Otis Jones" not in new["names"]
    # the on-record quote's score still answers; the off-record one's does not
    assert check_line("Like I said in week 2, we won 31-17.", new, "Andy Reid") == []
    issues = check_line("Like I said in week 3, we won 27-20.", new, "Andy Reid")
    assert [i["kind"] for i in issues] == ["NUMBER"], issues
