"""server/inbox_api.py: every §2.12 endpoint on patched data (FRONT_OFFICE_INBOX_PLAN.md U5).

Offline: the routes run against the shared in-memory SQLite fake (tests/test_inbox_store.py) through a patched
`_connect`; the model is off (voice.default_llm -> None), so replies and opening messages are templates. The tests
check the exact JSON contract of Mu_Network/src/types/franchiseInbox.ts: Actor, Thread (with actor/counterpart and
no state), Message (no facts, no surplus, appraisal {outcome, reason} only), options and drafts.
"""
import sqlite3

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from engines.inbox import actors, scan, store, voice
from server import inbox_api
from tests.test_inbox_store import InboxDB, thread_row


class ApiConn:
    """A psycopg-shaped connection over the shared SQLite dbt; the route owns commit/rollback/close."""

    def __init__(self, db):
        self.db = db

    def cursor(self):
        return self.db.cursor()

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass


@pytest.fixture
def db(monkeypatch):
    # TestClient runs sync endpoints in a worker thread; the fake's in-memory connection must accept that.
    real_connect = sqlite3.connect
    monkeypatch.setattr(sqlite3, "connect",
                        lambda *a, **k: real_connect(*a, **dict(k, check_same_thread=False)))
    d = InboxDB()
    monkeypatch.setattr(actors, "user_teams", lambda: [t.upper() for t in d.user_teams])
    monkeypatch.setattr(voice, "default_llm", lambda: None)
    monkeypatch.setattr(scan, "_OPENED", set())            # the open scan's once-per-process cache
    monkeypatch.setattr(inbox_api, "_connect", lambda: ApiConn(d))
    return d


@pytest.fixture
def client(db):
    app = FastAPI()
    app.include_router(inbox_api.router)
    return TestClient(app)


TARGETS_DDL = """
ALTER TABLE players ADD COLUMN full_name TEXT;
ALTER TABLE player_seasons ADD COLUMN position TEXT;
ALTER TABLE player_seasons ADD COLUMN overall_rating INTEGER;
ALTER TABLE player_seasons ADD COLUMN released_week INTEGER;
CREATE TABLE player_contracts (id INTEGER PRIMARY KEY, player_id INT, team_id INT, season INT, status TEXT);
CREATE TABLE injuries (id INTEGER PRIMARY KEY, player_id INT, team_id INT, season INT, week INT,
                       injury_type TEXT, weeks_remaining INT, mu_weeks_out INT, is_ir BOOLEAN);
"""


@pytest.fixture
def roster_db(db):
    """`db` plus the few league columns/rows the targets endpoint reads: Carolina's 2026 active roster."""
    db.conn.executescript(TARGETS_DDL)
    db.conn.executemany("INSERT INTO players (id, player_name) VALUES (?, ?)",
                        [(102, "Chuba Hubbard"), (103, "Jaycee Horn"), (104, "Adam Thielen")])
    db.conn.executemany("UPDATE players SET full_name = ? WHERE id = ?",
                        [("Bryce Young", 100), ("Xavier Legette", 101), ("Chuba Hubbard", 102),
                         ("Jaycee Horn", 103), ("Adam Thielen", 104), ("Bijan Robinson", 200)])
    db.conn.executemany("INSERT INTO player_seasons (player_id, team_id, season) VALUES (?, ?, ?)",
                        [(102, 1, 2026), (103, 1, 2026), (104, 1, 2026)])
    db.conn.executemany("UPDATE player_seasons SET position = ?, overall_rating = ? WHERE player_id = ?",
                        [("QB", 78, 100), ("WR", 74, 101), ("RB", 71, 102), ("CB", 82, 103),
                         ("WR", 76, 104), ("RB", 90, 200)])
    # 100 and 103 are active; 101 is on IR; 102 has no contract (PS); 104 was released
    db.conn.executemany("INSERT INTO player_contracts (player_id, team_id, season, status) VALUES (?, ?, ?, ?)",
                        [(100, 1, 2026, "ACTIVE"), (101, 1, 2026, "ACTIVE"), (103, 1, 2026, "ACTIVE"),
                         (104, 1, 2026, "ACTIVE"), (200, 2, 2026, "ACTIVE")])
    db.conn.execute("UPDATE player_seasons SET released_week = 4 WHERE player_id = 104")
    db.conn.execute("INSERT INTO injuries (player_id, team_id, season, week, injury_type, weeks_remaining, "
                    "mu_weeks_out, is_ir) VALUES (101, 1, 2026, 5, 'Hamstring', 4, 4, 1)")
    return db


def control(db, role="GM", persona_id="10"):
    actors.take_control(db.cursor(), "CAR", role, persona_id)


def make_thread(db, **kw):
    return store.create_thread(db.cursor(), thread_row(**kw))


THREAD_KEYS = {"id", "kind", "actor", "counterpart", "subject", "status", "unread", "season", "week", "actor_role",
               "actor_id", "counterpart_type", "counterpart_id", "counterpart_name", "started_by", "source_ref",
               "link_table", "link_id", "offseason_stage", "expires_season", "expires_week", "created_at",
               "updated_at"}
MESSAGE_KEYS = {"id", "seq", "author", "body", "source", "option_id", "engine_ref", "appraisal", "created_at"}


# ----------------------------------------------------------------------- actors ---

def test_actors_empty_then_control_and_release(client):
    body = client.get("/api/franchise/CAR/inbox/actors").json()
    assert body == {"controlled": [], "candidates": [
        {"role": "GM", "persona_id": "10", "name": "Dan Morgan", "also": None},
        {"role": "COACH", "persona_id": "41", "name": "Dave Canales", "also": None}]}

    r = client.post("/api/franchise/CAR/inbox/actors", json={"role": "GM", "persona_id": "10"})
    assert r.status_code == 201 and r.json() == {"role": "GM", "id": "10", "name": "Dan Morgan"}

    body = client.get("/api/franchise/CAR/inbox/actors").json()
    assert body["controlled"] == [{"role": "GM", "id": "10", "name": "Dan Morgan"}]

    r = client.delete("/api/franchise/CAR/inbox/actors/GM/10")
    assert r.status_code == 204 and r.content == b""
    assert client.get("/api/franchise/CAR/inbox/actors").json()["controlled"] == []


def test_actor_errors(client):
    assert client.post("/api/franchise/ATL/inbox/actors",
                       json={"role": "GM", "persona_id": "20"}).status_code == 403     # not a user team
    assert client.post("/api/franchise/CAR/inbox/actors",
                       json={"role": "GM", "persona_id": "20"}).status_code == 409      # Atlanta's GM
    assert client.post("/api/franchise/CAR/inbox/actors", json={"persona_id": "10"}).status_code == 400
    assert client.post("/api/franchise/CAR/inbox/actors", json={"role": "OWNER", "persona_id": "1"}).status_code == 400
    assert client.get("/api/franchise/XYZ/inbox/actors").status_code == 404             # no such team
    assert client.get("/api/franchise/ATL/inbox").status_code == 403


def test_an_empty_registry_refuses_every_team_with_the_honest_message(db, client):
    """P8-08: with `user_teams: []` the inbox refuses every team — and says why, not "CAR isn't one of your teams"."""
    db.user_teams = []
    for abbr in ("CAR", "ATL"):
        for path in ("/inbox", "/inbox/actors", "/inbox/kinds"):
            r = client.get(f"/api/franchise/{abbr}{path}")
            assert r.status_code == 403, (abbr, path, r.text)
            assert r.json()["detail"] == "no user team is registered for this franchise", (abbr, path)


def test_one_user_team_refuses_the_others_and_names_it(client):
    assert client.get("/api/franchise/CAR/inbox").status_code == 200
    r = client.get("/api/franchise/ATL/inbox")
    assert r.status_code == 403
    assert r.json()["detail"] == "ATL isn't one of your user teams (CAR)"


def test_coach_gm_candidate_carries_also_as_a_string(db, client):
    db.make_coach_gm()
    cands = client.get("/api/franchise/CAR/inbox/actors").json()["candidates"]
    assert cands == [{"role": "GM", "persona_id": "10", "name": "Dan Morgan", "also": "COACH"}]


# ------------------------------------------------------------------------ kinds ---

def test_kinds_are_the_ones_a_controlled_actor_can_use(db, client):
    assert client.get("/api/franchise/CAR/inbox/kinds").json() == []          # no actor, no kinds

    control(db, "GM", "10")
    kinds = {k["kind"]: k for k in client.get("/api/franchise/CAR/inbox/kinds").json()}
    assert {"GM_TALK", "CONTRACT", "OWNER", "REPORTER", "VISION"} <= set(kinds)
    assert "ROLE_TALK" not in kinds                                          # COACH only
    assert kinds["OWNER"]["can_start"] is False
    assert kinds["GM_TALK"]["can_start"] is True
    assert kinds["GM_TALK"]["actor_roles"] == ["GM"]
    assert kinds["VISION"]["actor_roles"] == ["GM", "COACH"]                # no ACTOR_ROLES -> the default
    assert all(set(k) == {"kind", "actor_roles", "can_start", "start_form"} for k in kinds.values())

    control(db, "COACH", "41")
    kinds = {k["kind"] for k in client.get("/api/franchise/CAR/inbox/kinds").json()}
    assert "ROLE_TALK" in kinds and "GM_TALK" in kinds


# ---------------------------------------------------------------------- targets ---

def test_role_talk_targets_are_the_active_roster(roster_db, client):
    """ROLE_TALK keeps the active-roster query unchanged by U10."""
    assert client.get("/api/franchise/CAR/inbox/targets?kind=role_talk").json() == {
        "kind": "ROLE_TALK", "targets": [
            {"id": "103", "name": "Jaycee Horn", "position": "CB", "overall": 82},
            {"id": "100", "name": "Bryce Young", "position": "QB", "overall": 78}]}   # IR/PS/released left out


def _contract_players():
    """A patched `_context` player list: two active, one on IR, one without a contract."""
    return [
        {"player_id": 100, "name": "Bryce Young", "position": "QB", "overall": 78,
         "contract": {"length": 2}, "injury": None},
        {"player_id": 103, "name": "Jaycee Horn", "position": "CB", "overall": 82,
         "contract": {"length": 3}, "injury": None},
        {"player_id": 101, "name": "Xavier Legette", "position": "WR", "overall": 74,
         "contract": {"length": 1}, "injury": {"on_ir": True}},
        {"player_id": 102, "name": "Chuba Hubbard", "position": "RB", "overall": 71,
         "contract": None, "injury": None}]


def test_contract_targets_only_list_eligible_players(db, client, monkeypatch):
    """CONTRACT lists only what `franchise_api._eligibility` accepts (U10); IR and contractless players never show."""
    from server import franchise_api
    players = _contract_players()
    monkeypatch.setattr(franchise_api, "_context",
                        lambda cur, abbr: {"season": 2026, "week": 5, "players": players})

    def eligibility(p, ctx):
        return (False, "not extension-eligible yet") if p["player_id"] == 100 else (True, "extension window")
    monkeypatch.setattr(franchise_api, "_eligibility", eligibility)

    body = client.get("/api/franchise/CAR/inbox/targets?kind=CONTRACT").json()
    assert body == {"kind": "CONTRACT", "targets": [
        {"id": "103", "name": "Jaycee Horn", "position": "CB", "overall": 82}]}      # 100 refused; 101 IR; 102 PS


def test_contract_targets_degrade_to_empty_when_context_or_eligibility_fail(db, client, monkeypatch):
    """A `_context` (no league_state row) or `_eligibility` failure answers an empty list with 200, never a 500."""
    from server import franchise_api

    def boom(cur, abbr):
        raise RuntimeError("league_state has no row")
    monkeypatch.setattr(franchise_api, "_context", boom)
    r = client.get("/api/franchise/CAR/inbox/targets?kind=CONTRACT")
    assert r.status_code == 200 and r.json() == {"kind": "CONTRACT", "targets": []}

    players = _contract_players()
    monkeypatch.setattr(franchise_api, "_context",
                        lambda cur, abbr: {"season": 2026, "week": 5, "players": players})

    def broken_eligibility(p, ctx):
        raise RuntimeError("eligibility blew up")
    monkeypatch.setattr(franchise_api, "_eligibility", broken_eligibility)
    r = client.get("/api/franchise/CAR/inbox/targets?kind=CONTRACT")
    assert r.status_code == 200 and r.json() == {"kind": "CONTRACT", "targets": []}


def test_gm_talk_targets_are_other_teams_open_gms(db, client):
    body = client.get("/api/franchise/CAR/inbox/targets?kind=GM_TALK").json()
    assert body == {"kind": "GM_TALK", "targets": [
        {"id": "20", "name": "Terry Fontenot", "team": "ATL"}]}    # not Dan Morgan (yours) or Fitterer (closed)


def test_unknown_and_targetless_kinds_are_empty(db, client):
    assert client.get("/api/franchise/CAR/inbox/targets?kind=REPORTER").json() == {
        "kind": "REPORTER", "targets": []}
    assert client.get("/api/franchise/CAR/inbox/targets?kind=BOGUS").json() == {"kind": "BOGUS", "targets": []}


def test_targets_errors(db, client):
    assert client.get("/api/franchise/CAR/inbox/targets").status_code == 400
    assert client.get("/api/franchise/CAR/inbox/targets?kind=").status_code == 400
    assert client.get("/api/franchise/ATL/inbox/targets?kind=CONTRACT").status_code == 403    # not a user team
    assert client.get("/api/franchise/XYZ/inbox/targets?kind=CONTRACT").status_code == 404    # no such team


# ------------------------------------------------------------------------- list ---

def test_list_is_empty_with_no_actors_even_with_stored_threads(db, client):
    make_thread(db, source_ref="stored")
    body = client.get("/api/franchise/CAR/inbox").json()
    assert body == {"team": "CAR", "actors": [], "unread": 0, "threads": []}
    assert client.get("/api/franchise/CAR/inbox?as=GM").status_code == 403      # nobody controlled


def test_list_and_thread_shape(db, client):
    control(db)
    tid = make_thread(db, source_ref="list-me")
    store.mark_read(db.cursor(), tid)
    body = client.get("/api/franchise/CAR/inbox").json()
    assert body["team"] == "CAR" and body["actors"] == [{"role": "GM", "id": "10", "name": "Dan Morgan"}]
    thread = body["threads"][0]
    assert set(thread) == THREAD_KEYS and "state" not in thread and "team_id" not in thread
    assert thread["id"] == tid and thread["kind"] == "CONTRACT" and thread["subject"] == "Extension"
    assert thread["actor"] == {"role": "GM", "id": "10", "name": "Dan Morgan"}
    assert thread["counterpart"] == {"role": "player", "id": "100", "name": "Bryce Young"}
    assert thread["unread"] is False                          # a bool, never 0/1


def test_list_open_filter_includes_waiting_jr(db, client):
    control(db)
    open_tid = make_thread(db, source_ref="open")
    wait_tid = make_thread(db, source_ref="wait")
    closed_tid = make_thread(db, source_ref="closed")
    store.mark_read(db.cursor(), open_tid)
    store.add_message(db.cursor(), wait_tid, "COUNTERPART", "Talk to me.", "TEMPLATE")
    store.mark_read(db.cursor(), closed_tid)
    store.close_thread(db.cursor(), closed_tid)

    ids = [t["id"] for t in client.get("/api/franchise/CAR/inbox?status=OPEN").json()["threads"]]
    assert set(ids) == {open_tid, wait_tid}                   # Open means every open status
    ids = [t["id"] for t in client.get("/api/franchise/CAR/inbox?status=CLOSED").json()["threads"]]
    assert ids == [closed_tid]
    body = client.get("/api/franchise/CAR/inbox?status=OPEN").json()
    assert body["unread"] == 1                                 # the WAITING_JR thread


def test_opening_the_list_runs_the_open_scan(db, client, monkeypatch):
    """§2.10: opening the inbox scans. Only the detail endpoint did, so an empty inbox stayed empty."""
    calls = []
    monkeypatch.setattr(scan, "scan_on_open", lambda *a, **k: calls.append(a))
    control(db)
    client.get("/api/franchise/CAR/inbox")
    assert calls and calls[0][1:] == ("CAR", 2026, 5)


def test_list_kind_as_and_limit_filters(db, client):
    control(db, "GM", "10")
    control(db, "COACH", "41")
    g = make_thread(db, source_ref="gm", kind="CONTRACT")
    c = make_thread(db, source_ref="coach", kind="ROLE_TALK", actor_role="COACH", actor_id="41")
    assert [t["id"] for t in client.get("/api/franchise/CAR/inbox?kind=ROLE_TALK").json()["threads"]] == [c]
    assert [t["id"] for t in client.get("/api/franchise/CAR/inbox?as=COACH").json()["threads"]] == [c]
    assert [t["id"] for t in client.get("/api/franchise/CAR/inbox?as=GM").json()["threads"]] == [g]
    assert len(client.get("/api/franchise/CAR/inbox?limit=1").json()["threads"]) == 1
    assert client.get("/api/franchise/CAR/inbox?as=PLAYER").status_code == 403     # not a controlled role


# ----------------------------------------------------------------------- detail ---

def test_detail_marks_read_and_strips_facts_surplus_and_trust(db, client):
    control(db)
    tid = make_thread(db, source_ref="detail")
    store.add_message(db.cursor(), tid, "COUNTERPART", "We want 3 years.", "LLM",
                      options=[{"id": "MAKE_OFFER", "label": "Make an offer", "form": "contract_terms",
                                "needs_note": False, "default": True}],
                      facts={"secret": "never sent"},
                      engine_ref={"offer_id": 7, "surplus": 999, "turns": [{"surplus": 1, "action": "COUNTER"}]},
                      appraisal={"outcome": "positive", "significance": "meaningful", "mistreated": False,
                                 "reason": "a fair, direct offer"})
    assert store.get_thread(db.cursor(), tid)["unread"]

    body = client.get(f"/api/franchise/CAR/inbox/{tid}").json()
    assert set(body) == {"thread", "messages", "options"}
    assert set(body["thread"]) == THREAD_KEYS and body["thread"]["unread"] is False
    assert not store.get_thread(db.cursor(), tid)["unread"]                  # marked read

    (message,) = body["messages"]
    assert set(message) == MESSAGE_KEYS and "facts" not in message
    assert message["source"] == "LLM" and message["seq"] == 1
    assert message["engine_ref"] == {"offer_id": 7, "turns": [{"action": "COUNTER"}]}     # no surplus, ever
    assert message["appraisal"] == {"outcome": "positive", "reason": "a fair, direct offer"}   # no significance
    assert body["options"] == [{"id": "MAKE_OFFER", "label": "Make an offer", "form": "contract_terms",
                                "needs_note": False, "default": True}]


def test_detail_404_for_a_missing_or_another_teams_thread(db, client):
    control(db)
    other = make_thread(db, team_id=2, source_ref="atl")
    assert client.get(f"/api/franchise/CAR/inbox/{other}").status_code == 404
    assert client.get("/api/franchise/CAR/inbox/99999").status_code == 404


# ------------------------------------------------------------------------- draft ---

def test_draft_returns_a_draft_and_acts_on_nothing(db, client):
    control(db)
    tid = make_thread(db, source_ref="draft")
    before = (store.messages(db.cursor(), tid), store.get_thread(db.cursor(), tid))

    body = client.post(f"/api/franchise/CAR/inbox/{tid}/draft",
                       json={"text": "3 years, 40 million, 15 guaranteed"}).json()
    assert body == {"draft": {"option_id": "MAKE_OFFER",
                              "payload": {"years": 3, "total_value": 40_000_000, "bonus": 0,
                                          "guaranteed": 15_000_000},
                              "summary": "Offer 3 years, $40.0M total, $15.0M guaranteed, $0 bonus"}}
    after = (store.messages(db.cursor(), tid), store.get_thread(db.cursor(), tid))
    assert after == before                                                    # no message, no state change


def test_draft_is_null_for_a_kind_without_one_and_409_when_closed(db, client):
    control(db)
    owner = make_thread(db, source_ref="owner", kind="OWNER", counterpart_type="owner", counterpart_id="owner:CAR",
                        counterpart_name="The Owner")
    assert client.post(f"/api/franchise/CAR/inbox/{owner}/draft", json={"text": "40 million"}).json() == {"draft": None}

    closed = make_thread(db, source_ref="closed-draft")
    store.close_thread(db.cursor(), closed)
    assert client.post(f"/api/franchise/CAR/inbox/{closed}/draft", json={"text": "3 years, 40 million"}).status_code == 409
    assert client.post("/api/franchise/CAR/inbox/99999/draft", json={"text": "hi"}).status_code == 404


# ------------------------------------------------------------------------- reply ---

def test_reply_drives_exchange_and_closes(db, client):
    control(db)
    tid = make_thread(db, source_ref="reply", kind="OWNER", counterpart_type="owner",
                      counterpart_id="owner:CAR", counterpart_name="The Owner", subject="Season expectations")
    body = client.post(f"/api/franchise/CAR/inbox/{tid}/reply",
                       json={"option_id": "ACKNOWLEDGE", "payload": None, "note": None}).json()

    assert set(body) == {"thread", "messages", "options"}
    assert body["thread"]["status"] == "CLOSED" and body["options"] == []
    jr, them = body["messages"]
    assert (jr["author"], jr["source"], jr["option_id"]) == ("JR", "JR", "ACKNOWLEDGE")
    assert (them["author"], them["source"]) == ("COUNTERPART", "TEMPLATE")
    assert them["body"] == "Good. Keep me posted."                 # owner.template ACKNOWLEDGED
    assert all("facts" not in m for m in body["messages"])

    # a closed conversation is read-only
    assert client.post(f"/api/franchise/CAR/inbox/{tid}/reply",
                       json={"option_id": "ACKNOWLEDGE"}).status_code == 409


def test_a_reply_stamps_the_league_week_not_the_creation_week(db, client):
    """voice.exchange falls back to the thread's own week; without `at` a live conversation expired anyway."""
    control(db)
    tid = make_thread(db, source_ref="stamp", kind="REPORTER", counterpart_type="writer",
                      counterpart_id="car_beat", counterpart_name="Joe Person", subject="A word?",
                      state={"questions_asked": 0, "topic": "GENERAL"})
    db.conn.execute("UPDATE league_state SET current_week = 7")
    r = client.post(f"/api/franchise/CAR/inbox/{tid}/reply",
                    json={"option_id": "ON_RECORD", "note": "We're happy with the group."})
    assert r.status_code == 200, r.text
    t = store.get_thread(db.cursor(), tid)
    assert t["state"]["_touched"] == [2026, 7]


def test_reply_errors(db, client):
    control(db)
    tid = make_thread(db, source_ref="reply-errors", kind="OWNER", counterpart_type="owner",
                      counterpart_id="owner:CAR", counterpart_name="The Owner")
    assert client.post(f"/api/franchise/CAR/inbox/{tid}/reply",
                       json={"option_id": "SHRUG"}).status_code == 400
    assert client.post(f"/api/franchise/CAR/inbox/{tid}/reply",
                       json={"option_id": "ACKNOWLEDGE", "note": "x" * 601}).status_code == 400
    assert client.post("/api/franchise/CAR/inbox/99999/reply",
                       json={"option_id": "ACKNOWLEDGE"}).status_code == 404

    bogus = make_thread(db, source_ref="bogus", kind="BOGUS")
    assert client.post(f"/api/franchise/CAR/inbox/{bogus}/reply",
                       json={"option_id": "X"}).status_code == 400


# ------------------------------------------------------------------------ create ---

def test_start_opens_a_conversation(db, client):
    control(db)
    r = client.post("/api/franchise/CAR/inbox",
                    json={"kind": "REPORTER", "as": "GM", "note": "Anything for me?", "topic": "The season"})
    assert r.status_code == 201
    thread = r.json()
    assert set(thread) == THREAD_KEYS and "state" not in thread
    assert (thread["kind"], thread["status"], thread["unread"]) == ("REPORTER", "WAITING_JR", True)
    assert thread["actor"] == {"role": "GM", "id": "10", "name": "Dan Morgan"}
    assert thread["counterpart"] == {"role": "writer", "id": "car_beat", "name": "Joe Person"}
    assert thread["season"] == 2026 and thread["week"] == 5


def test_trade_assets_ignores_the_proposal_the_talk_came_from(db, client, monkeypatch):
    """N1 (M-1067): the checklist for an inbound talk passes the linked proposal, so its own legs are not marked
    "in an open proposal" / booked and the seeded default can be sent."""
    from engines import gm_negotiation
    control(db)
    seen = {}

    def fake_assets(c, user, gm, ignore_proposal=None):
        seen.update(user=user, gm=gm, ignore=ignore_proposal)
        return {"window": "IN_SEASON", "week": 5, "teams": {"CAR": {}, "ATL": {}}}

    monkeypatch.setattr(gm_negotiation, "team_assets", fake_assets)
    tid = make_thread(db, kind="GM_TALK", counterpart_type="gm", counterpart_id="20",
                      counterpart_name="Terry Fontenot", source_ref="gm_talk:proposal:77",
                      state={"proposal_id": 77, "gm_team_id": 2, "phase": "INBOUND"})
    r = client.get(f"/api/franchise/CAR/inbox/{tid}/trade-assets")
    assert r.status_code == 200, r.text
    assert seen == {"user": "CAR", "gm": 2, "ignore": 77}


def test_start_with_assets_makes_the_opening_offer(db, client, monkeypatch):
    """P8-16 F1/F1-2: the ticked package is the first offer, in one POST and one model call, as turn 1 of the
    negotiation (JR OFFER) and the GM's answer; a second talk with the same GM still 409s."""
    from engines import gm_negotiation
    control(db)
    calls = []
    counter = [{"type": "PLAYER", "player_id": 200, "from": "ATL", "to": "CAR"}]

    def fake_open(c, user, gm, assets, note=None, llm=None, timeout=None, posture=None, history=None,
                  ignore_proposal=None, pair_history=None):
        calls.append((user, gm, assets, note))
        return {"id": 5, "season": 2026, "week": 5, "status": "OPEN", "proposal_id": None,
                "turns": [{"turn_no": 1, "actor": "JR", "action": "OFFER", "assets": assets, "message": None},
                          {"turn_no": 2, "actor": "GM", "action": "COUNTER", "assets": counter,
                           "message": "Terry Fontenot: Add a pick and we'll talk.", "posture": "HOLD"}],
                "on_table": {"turn_no": 2, "assets": counter}}

    monkeypatch.setattr(gm_negotiation, "open_negotiation", fake_open)
    legs = [{"type": "PLAYER", "player_id": 101, "from": "CAR", "to": "ATL"},
            {"type": "PLAYER", "player_id": 200, "from": "ATL", "to": "CAR"}]
    r = client.post("/api/franchise/CAR/inbox",
                    json={"kind": "GM_TALK", "as": "GM", "gm_team": "ATL", "note": "Legette is on the table",
                          "assets": legs})
    assert r.status_code == 201, r.text
    assert calls == [("CAR", "ATL", legs, "Legette is on the table")]

    tid = r.json()["id"]
    detail = client.get(f"/api/franchise/CAR/inbox/{tid}").json()
    assert [m["author"] for m in detail["messages"]] == ["JR", "COUNTERPART"]
    assert detail["messages"][0]["option_id"] == "OPEN_TALKS"
    assert "Add a pick" in detail["messages"][1]["body"]
    make = next(o for o in detail["options"] if o["id"] == "MAKE_OFFER")
    assert make["default"] == {"assets": counter}           # the next form starts from the package on the table

    again = client.post("/api/franchise/CAR/inbox",
                        json={"kind": "GM_TALK", "as": "GM", "gm_team": "ATL", "assets": legs})
    assert again.status_code == 409


class FakeModel:
    """A stand-in model: every call answers unusable text (the template speaks) and every flush is counted."""

    def __init__(self, fail=False):
        self.flushes = 0
        self.fail = fail

    def __call__(self, prompt):
        return "not json"

    def flush(self):
        self.flushes += 1
        if self.fail:
            raise RuntimeError("no llm_usage table")


def test_a_start_and_a_reply_each_flush_the_inboxes_model(db, client, monkeypatch):
    """P8-16 F3: the meter only writes from flush(), and nothing in the inbox called it, so every inbox call was
    unrecorded (madden_mu2026 had no source='inbox' row at all)."""
    control(db)
    model = FakeModel()
    monkeypatch.setattr(voice, "default_llm", lambda: model)
    r = client.post("/api/franchise/CAR/inbox", json={"kind": "REPORTER", "as": "GM"})
    assert r.status_code == 201 and model.flushes == 1
    tid = r.json()["id"]
    assert client.post(f"/api/franchise/CAR/inbox/{tid}/reply",
                       json={"option_id": "ON_RECORD", "note": "We like our group."}).status_code == 200
    assert model.flushes == 2


def test_a_usage_logging_failure_never_breaks_the_request(db, client, monkeypatch):
    control(db)
    model = FakeModel(fail=True)
    monkeypatch.setattr(voice, "default_llm", lambda: model)
    r = client.post("/api/franchise/CAR/inbox", json={"kind": "REPORTER", "as": "GM"})
    assert r.status_code == 201 and model.flushes == 1


def test_start_errors(db, client):
    control(db)
    assert client.post("/api/franchise/CAR/inbox", json={"as": "GM"}).status_code == 400
    assert client.post("/api/franchise/CAR/inbox", json={"kind": "REPORTER"}).status_code == 400
    assert client.post("/api/franchise/CAR/inbox",
                       json={"kind": "BOGUS", "as": "GM"}).status_code == 400
    assert client.post("/api/franchise/CAR/inbox",
                       json={"kind": "REPORTER", "as": "COACH"}).status_code == 403      # not controlled
    assert client.post("/api/franchise/CAR/inbox",
                       json={"kind": "REPORTER", "as": "GM", "note": "x" * 601}).status_code == 400


# ------------------------------------------------------------------------- close ---

def test_close_returns_the_thread_and_a_second_close_is_409(db, client):
    control(db)
    tid = make_thread(db, source_ref="close-me")
    body = client.post(f"/api/franchise/CAR/inbox/{tid}/close").json()
    assert set(body) == THREAD_KEYS and body["status"] == "CLOSED"
    assert client.get(f"/api/franchise/CAR/inbox/{tid}").status_code == 200     # stays readable
    assert client.post(f"/api/franchise/CAR/inbox/{tid}/close").status_code == 409
    assert client.post("/api/franchise/CAR/inbox/99999/close").status_code == 404


# -------------------------------------------------------------------- no migration ---

def test_without_the_migration_reads_are_empty_and_writes_are_409(monkeypatch):
    real_connect = sqlite3.connect
    monkeypatch.setattr(sqlite3, "connect",
                        lambda *a, **k: real_connect(*a, **dict(k, check_same_thread=False)))
    d = InboxDB(inbox=False)
    monkeypatch.setattr(actors, "user_teams", lambda: ["CAR"])
    monkeypatch.setattr(inbox_api, "_connect", lambda: ApiConn(d))
    app = FastAPI()
    app.include_router(inbox_api.router)
    client = TestClient(app)

    assert client.get("/api/franchise/CAR/inbox").json() == {
        "team": "CAR", "actors": [], "unread": 0, "threads": []}
    assert client.post("/api/franchise/CAR/inbox/actors",
                       json={"role": "GM", "persona_id": "10"}).status_code == 409
    assert client.post("/api/franchise/CAR/inbox",
                       json={"kind": "REPORTER", "as": "GM"}).status_code == 409
    assert client.get("/api/franchise/CAR/inbox/targets?kind=CONTRACT").status_code == 409
