"""GM_TALK: trades between JR's GM and another GM (FRONT_OFFICE_INBOX_PLAN.md §2.8, §4; U4).

Offline: the inbox store runs on the shared SQLite fake (tests/test_inbox_store.InboxDB); gm_negotiation and
front_office are patched, so the tests assert exactly what the kind asks the engine for and what it exposes back
(no surplus, the engine's turn message as the reply, a judgment only when JR wrote a note).
"""
import re
import types

import pytest

from engines import gm_negotiation
from engines import gm_talks
from engines import front_office
from engines.inbox import InboxError, actors, store, voice
from engines.inbox.kinds import gm_talk
from engines.inbox.registry import Trigger
from tests.test_inbox_store import InboxDB


@pytest.fixture
def db(monkeypatch):
    d = InboxDB()
    monkeypatch.setattr(actors, "user_teams", lambda: [t.upper() for t in d.user_teams])
    return d


@pytest.fixture
def cur(db):
    return db.cursor()


def proposal(pid=77, origin="ENGINE", a=2, b=1, headline="ATL wants Legette"):
    return {"id": pid, "origin": origin, "status": "PROPOSED", "team_a_id": a, "team_b_id": b,
            "headline": headline, "assets": [{"type": "PLAYER", "player_id": 101, "from": b, "to": a},
                                              {"type": "PICK", "pick": (2027, 2, b), "from": b, "to": a}]}


def thread_row(state=None, source_ref="gm_talk:proposal:77"):
    return {"team_id": 1, "kind": "GM_TALK", "actor_role": "GM", "actor_id": "10", "counterpart_type": "gm",
            "counterpart_id": "20", "counterpart_name": "Terry Fontenot", "subject": "A trade proposal",
            "started_by": "COUNTERPART", "source_ref": source_ref, "season": 2026, "week": 5,
            "state": dict(state or {"proposal_id": 77, "gm_team_id": 2, "phase": "INBOUND"})}


def make_thread(cur, state=None, source_ref="gm_talk:proposal:77"):
    tid = store.create_thread(cur, thread_row(state, source_ref))
    return store.get_thread(cur, tid)


def negotiation(action="COUNTER", message="Terry Fontenot: Here's where we'd get it done.", status="OPEN",
                proposal_id=None, posture="HOLD"):
    counter_assets = [{"type": "PLAYER", "player_id": 200, "from": "ATL", "to": "CAR"}] if action == "COUNTER" else \
        [{"type": "PLAYER", "player_id": 101, "from": "CAR", "to": "ATL"}]
    turns = [{"turn_no": 1, "actor": "JR", "action": "OFFER", "assets": [], "message": None, "surplus_user": 0},
             {"turn_no": 2, "actor": "GM", "action": action, "assets": counter_assets, "message": message,
              "posture": posture or ("HOLD" if action == "COUNTER" else None),
              "surplus_user": 5_000_000}]            # the fake deliberately carries a surplus the kind must drop
    return {"id": 5, "season": 2026, "week": 5, "status": status, "proposal_id": proposal_id, "turns": turns,
            "on_table": {"turn_no": 2, "assets": counter_assets} if action == "COUNTER" else None}


# ---------------------------------------------------------------------------------------------------- scan ---

def test_scan_opens_trade_interest_for_an_engine_proposal(cur, monkeypatch):
    monkeypatch.setattr("engines.gm_trade_engine.read_proposals", lambda c, s, statuses=None: [proposal()])
    out = gm_talk.scan(cur, 2026, 5, {"team_id": 1, "abbr": "CAR", "leader": "x"})
    assert len(out) == 1
    t = out[0]
    assert t.kind == "GM_TALK" and t.intent == "TRADE_INTEREST"
    assert (t.team_id, t.counterpart_type, t.counterpart_id, t.counterpart_name) == (1, "gm", "20", "Terry Fontenot")
    assert t.source_ref == "gm_talk:proposal:77" and t.link_table == "gm_trade_proposals" and t.link_id == 77
    assert t.state == {"proposal_id": 77, "gm_team_id": 2, "phase": "INBOUND", "package": [
        {"type": "PLAYER", "from": "CAR", "to": "ATL", "player_id": 101},
        {"type": "PICK", "from": "CAR", "to": "ATL", "draft_season": 2027, "round": 2, "original_team": "CAR"}]}
    assert t.facts["team"] == "CAR" and t.facts["other_team"] == "ATL"
    # U4: the GM's fact sheet says a man's first name and a pick out loud, not the database's `2027 R2 (CAR)`.
    assert t.facts["assets"] == ["Xavier", "your 2027 second"]
    for label in t.facts["assets"]:
        assert "R2 (" not in label
        assert not re.search(r"\b[A-Z]{2,3} [A-Z][\w.'-]* \d{1,2}\b", label)


def test_scan_labels_never_speak_a_table_entry(cur, monkeypatch):
    """U4: a proposal carrying a pick JR gives back reads 'your 2028 first (via NE)', never '2028 R1 (NE)'."""
    cur.execute("INSERT INTO teams VALUES (?, ?, ?, ?)", (3, "NE", "Patriots", "New England"))
    monkeypatch.setattr("engines.gm_trade_engine.read_proposals",
                        lambda c, s, statuses=None: [dict(proposal(), assets=[
                            {"type": "PICK", "pick": (2028, 1, 3), "from": 1, "to": 2},
                            {"type": "PLAYER", "player_id": 100, "from": 2, "to": 1}])])
    t = gm_talk.scan(cur, 2026, 5, {"team_id": 1, "abbr": "CAR"})[0]
    assert t.facts["assets"] == ["your 2028 first (via NE)", "Bryce"]


def test_scan_skips_user_proposals_and_other_teams(cur, monkeypatch):
    rows = [proposal(), proposal(pid=78, origin="USER"), proposal(pid=79, a=1, b=2),
            proposal(pid=80, a=2, b=2)]              # last one doesn't involve CAR at all
    monkeypatch.setattr("engines.gm_trade_engine.read_proposals", lambda c, s, statuses=None: rows)
    out = gm_talk.scan(cur, 2026, 5, {"team_id": 1, "abbr": "CAR"})
    # 77 (ENGINE, CAR/ATL) and 79 (ENGINE, CAR the other side) are the triggers; 78 is USER and 80 isn't CAR
    assert sorted(t.link_id for t in out) == [77, 79]


def test_scan_is_idempotent_once_a_thread_exists(cur, monkeypatch):
    monkeypatch.setattr("engines.gm_trade_engine.read_proposals", lambda c, s, statuses=None: [proposal()])
    make_thread(cur)
    assert gm_talk.scan(cur, 2026, 5, {"team_id": 1, "abbr": "CAR"}) == []


def test_scan_quiet_without_the_tables_or_a_gm(cur, monkeypatch):
    monkeypatch.setattr("engines.gm_trade_engine.read_proposals",
                        lambda c, s, statuses=None: (_ for _ in ()).throw(RuntimeError("no tables")))
    assert gm_talk.scan(cur, 2026, 5, {"team_id": 1, "abbr": "CAR"}) == []
    monkeypatch.setattr("engines.gm_trade_engine.read_proposals", lambda c, s, statuses=None: [proposal(a=1, b=2)])
    cur.execute("UPDATE gm_profiles SET end_season = 2025 WHERE team_id = 2")
    assert gm_talk.scan(cur, 2026, 5, {"team_id": 1, "abbr": "CAR"}) == []


# --------------------------------------------------------------- the spoken register (U4) ---
# VOICE_REGISTER_AND_FACT_GATE_PLAN §2.1: the fact sheet is the database's register, so the labels handed to the
# writer speak. These call `_asset_labels` directly on the league fake (CAR 1, ATL 2).


def test_asset_labels_speak_a_player_and_a_pick(cur, db):
    db.conn.execute("INSERT INTO players VALUES (?, ?)", (300, "Otis Wilson"))
    labels = gm_talk._asset_labels(cur, [
        {"type": "PLAYER", "player_id": 300, "from": 1, "to": 2},
        {"type": "PICK", "pick": (2027, 3, 1), "from": 1, "to": 2},
    ], whose="yours")
    assert labels == ["Otis", "your 2027 third"]
    for label in labels:
        assert "R2 (" not in label
        assert not re.search(r"\b[A-Z]{2,3} [A-Z][\w.'-]* \d{1,2}\b", label)


def test_an_unknown_speaker_gets_no_wrong_possessive(cur):
    """`whose=None` says 'theirs': a label the caller cannot place must never claim 'your pick'."""
    labels = gm_talk._asset_labels(cur, [{"type": "PICK", "pick": (2027, 3, 1), "from": 1}])
    assert labels == ["their 2027 third"]


def test_a_pick_drafted_by_another_club_says_via(cur, db):
    db.conn.execute("INSERT INTO teams VALUES (?, ?, ?, ?)", (3, "NE", "Patriots", "New England"))
    labels = gm_talk._asset_labels(cur, [{"type": "PICK", "pick": (2028, 1, 3), "from": 1, "to": 2}],
                                   whose="yours")
    assert labels == ["your 2028 first (via NE)"]


def test_two_players_sharing_a_first_name_keep_their_last_names(cur, db):
    db.conn.execute("INSERT INTO players VALUES (?, ?)", (301, "Josh Allen"))
    db.conn.execute("INSERT INTO players VALUES (?, ?)", (302, "Josh Jacobs"))
    labels = gm_talk._asset_labels(cur, [
        {"type": "PLAYER", "player_id": 301, "from": 1, "to": 2},
        {"type": "PLAYER", "player_id": 302, "from": 2, "to": 1},
        {"type": "PLAYER", "player_id": 101, "from": 1, "to": 2},
    ])
    assert labels == ["Josh Allen", "Josh Jacobs", "Xavier"]     # the unique first name stays short


def test_an_unresolvable_team_still_yields_a_readable_label(cur):
    """No exception and no blank: an unknown origin keeps its raw id, and the season/round path reads too."""
    labels = gm_talk._asset_labels(cur, [
        {"type": "PICK", "pick": (2027, 5, 999), "from": 1, "to": 2},
        {"type": "PICK", "draft_season": 2027, "round": 6, "original_team": "CAR", "from": "CAR", "to": "ATL"},
    ], whose="yours")
    assert labels == ["your 2027 fifth (via 999)", "your 2027 sixth"]


def test_start_opens_a_talk_thread_without_running_the_engine(cur):
    t = gm_talk.start(cur, {"team_id": 1, "abbr": "CAR"}, {"gm_team": "ATL"})
    assert t.intent == "OPEN_TALKS" and t.source_ref == "gm_talk:start:CAR:ATL:1"
    assert (t.counterpart_id, t.counterpart_name) == ("20", "Terry Fontenot")
    assert t.state == {"gm_team_id": 2, "phase": "TALKS"}
    assert t.start_payload is None                        # an empty talk: the first MAKE_OFFER opens the engine
    with pytest.raises(InboxError):
        gm_talk.start(cur, {"team_id": 1, "abbr": "CAR"}, {})


def test_start_with_assets_carries_them_as_the_opening_offer(cur):
    """P8-16 F1 / JR 2026-11-13: "Talk to their GM" sends the first offer, one POST and one model call."""
    legs = [{"type": "PLAYER", "player_id": 101, "from": "CAR", "to": "ATL"},
            {"type": "PLAYER", "player_id": 200, "from": "ATL", "to": "CAR"}]
    t = gm_talk.start(cur, {"team_id": 1, "abbr": "CAR"},
                      {"gm_team": "ATL", "assets": legs, "note": "Legette is available"})
    assert t.start_payload == {"assets": legs, "note": "Legette is available"}
    assert t.state == {"gm_team_id": 2, "phase": "TALKS"}
    legacy = gm_talk.start(cur, {"team_id": 1, "abbr": "CAR"}, {"gm_team": "ATL", "players": [101]})
    assert legacy.start_payload == {"players": [101], "picks": [], "note": None}


def test_a_closed_talk_does_not_block_the_next_one_with_that_gm(cur):
    """(team, kind, source_ref) is unique over closed threads, so a fixed ref made every later talk a 409."""
    first = store.create_thread(cur, dict(thread_row(), source_ref="gm_talk:start:CAR:ATL:1"))
    store.close_thread(cur, first)
    t = gm_talk.start(cur, {"team_id": 1, "abbr": "CAR"}, {"gm_team": "ATL"})
    assert t.source_ref == "gm_talk:start:CAR:ATL:2"
    assert store.create_thread(cur, dict(thread_row(), source_ref=t.source_ref)) is not None


def test_a_second_talk_with_the_same_gm_while_one_is_open_is_a_conflict(cur):
    open_id = store.create_thread(cur, dict(thread_row(), source_ref="gm_talk:start:CAR:ATL:1"))
    assert store.get_thread(cur, open_id)["status"] in store.OPEN_STATUSES
    with pytest.raises(InboxError) as e:
        gm_talk.start(cur, {"team_id": 1, "abbr": "CAR"}, {"gm_team": "ATL"})
    assert e.value.status == 409 and "already open" in e.value.message


def test_the_attempt_number_survives_a_gap_in_the_refs(cur):
    """The next attempt is max+1 over every stored ref, not a count: a count of a 50-row page under-reads."""
    keep = store.create_thread(cur, dict(thread_row(), source_ref="gm_talk:start:CAR:ATL:1"))
    store.close_thread(cur, keep)
    gone = store.create_thread(cur, dict(thread_row(), source_ref="gm_talk:start:CAR:ATL:7"))
    store.close_thread(cur, gone)
    assert gm_talk.start(cur, {"team_id": 1, "abbr": "CAR"}, {"gm_team": "ATL"}).source_ref == \
        "gm_talk:start:CAR:ATL:8"


def test_start_refuses_jr_s_own_team(cur):
    with pytest.raises(InboxError) as e:
        gm_talk.start(cur, {"team_id": 1, "abbr": "CAR"}, {"gm_team": "CAR"})
    assert e.value.status == 400 and "own team" in e.value.message


def test_start_declares_the_team_pick_form(cur):
    assert gm_talk.START_FORM == "team_pick"


def test_start_uses_the_typed_note_as_the_subject(cur):
    t = gm_talk.start(cur, {"team_id": 1, "abbr": "CAR"}, {"gm_team": "ATL", "note": "Legette for a second"})
    assert t.subject == "Legette for a second"
    t = gm_talk.start(cur, {"team_id": 1, "abbr": "CAR"}, {"gm_team": "ATL", "topic": "Draft capital"})
    assert t.subject == "Draft capital"


# ------------------------------------------------------------------------------------------------- options ---

def test_options_inbound_and_in_talks(cur):
    t = make_thread(cur)
    assert [o["id"] for o in gm_talk.options(cur, t, None)] == ["OPEN_TALKS", "NOT_INTERESTED"]
    assert gm_talk.options(cur, t, None)[0]["form"] == "trade_assets"
    talks = make_thread(cur, state={"gm_team_id": 2, "negotiation_id": 5, "phase": "TALKS"},
                        source_ref="gm_talk:start:CAR:ATL")
    assert [o["id"] for o in gm_talk.options(cur, talks, None)] == ["MAKE_OFFER", "END_TALKS"]
    talks = make_thread(cur, state={"gm_team_id": 2, "negotiation_id": 5, "phase": "TALKS",
                                    "counter": {"assets": [], "turn_no": 2}},
                        source_ref="gm_talk:start:CAR:ATL:2")
    assert [o["id"] for o in gm_talk.options(cur, talks, None)] == ["MAKE_OFFER", "ACCEPT_COUNTER", "END_TALKS"]


# ----------------------------------------------------------------------------------------------------- act ---

def test_open_talks_calls_open_negotiation_and_uses_the_engine_message(cur, monkeypatch):
    calls = []

    def fake_open(c, user, gm, assets, note=None, llm=None, timeout=None, posture=None, history=None, pair_history=None,
                  ignore_proposal=None):
        calls.append((user, gm, assets, note, llm, timeout))
        return negotiation("COUNTER")

    monkeypatch.setattr(gm_negotiation, "open_negotiation", fake_open)
    t = make_thread(cur)
    payload = {"players": [101], "picks": [{"season": 2027, "round": 2, "original_team": "CAR"}]}
    r = gm_talk.act(cur, t, "OPEN_TALKS", payload, None)

    assert calls == [("CAR", "ATL", [{"type": "PLAYER", "player_id": 101, "from": "CAR", "to": "ATL"},
                                     {"type": "PICK", "draft_season": 2027, "round": 2, "original_team": "CAR",
                                      "from": "CAR", "to": "ATL"}], None, None, voice.INBOX_LLM_BUDGET_S)]
    assert r.intent == "COUNTER" and r.close is False and r.judge is False       # no note -> no judgment
    assert r.facts["gm_message"] == "Terry Fontenot: Here's where we'd get it done."
    assert r.state["negotiation_id"] == 5 and r.state["phase"] == "TALKS" and r.state["counter"]
    assert r.engine_ref == {"negotiation_id": 5, "status": "OPEN", "action": "COUNTER", "turn_no": 2,
                            "posture": "HOLD"}
    assert "surplus" not in repr((r.facts, r.engine_ref, r.state))


def test_a_two_sided_assets_payload_reaches_the_engine_with_both_sides(cur, monkeypatch):
    """P8-16 F1: every listed asset used to go JR -> the GM, so no in-season shape could ever be legal. The
    `assets` form carries from/to on each leg and the engine receives both clubs' sides."""
    calls = []

    def fake_open(c, user, gm, assets, note=None, llm=None, timeout=None, posture=None, history=None, pair_history=None,
                  ignore_proposal=None):
        calls.append((user, gm, assets, note))
        return negotiation("ACCEPT", status="AGREED", proposal_id=88)

    monkeypatch.setattr(gm_negotiation, "open_negotiation", fake_open)
    t = make_thread(cur)
    legs = [{"type": "PLAYER", "player_id": 101, "from": "CAR", "to": "ATL"},
            {"type": "PLAYER", "player_id": 200, "from": "ATL", "to": "CAR"},
            {"type": "PICK", "draft_season": 2027, "round": 4, "original_team": "CAR", "from": "CAR", "to": "ATL"}]
    r = gm_talk.act(cur, t, "OPEN_TALKS", {"assets": legs}, None)

    assert calls == [("CAR", "ATL", legs, None)]
    assert {x["from"] for x in calls[0][2]} == {"CAR", "ATL"}
    assert r.intent == "AGREED" and r.facts["proposal_id"] == 88


def test_a_leg_outside_the_two_clubs_is_refused(cur):
    t = make_thread(cur)
    with pytest.raises(InboxError) as e:
        gm_talk.act(cur, t, "OPEN_TALKS",
                    {"assets": [{"type": "PLAYER", "player_id": 101, "from": "CAR", "to": "BUF"}]}, None)
    assert e.value.status == 400 and "between your team and the GM's team" in e.value.message


def test_a_leg_with_only_one_side_named_takes_the_other_from_the_clubs(cur):
    """`from` alone means "he sends it"; `to` alone means "he wants it": the missing side is inferred."""
    t = make_thread(cur)
    legs = [{"type": "PLAYER", "player_id": 200, "from": "ATL"},
            {"type": "PLAYER", "player_id": 101, "to": "ATL"}]
    assert gm_talk._legs(cur, "CAR", 2, {"assets": legs}) == [
        {"type": "PLAYER", "player_id": 200, "from": "ATL", "to": "CAR"},
        {"type": "PLAYER", "player_id": 101, "from": "CAR", "to": "ATL"}]


def test_the_offer_form_is_seeded_from_the_last_package(cur):
    legs = [{"type": "PLAYER", "player_id": 200, "from": "ATL", "to": "CAR"}]
    talks = make_thread(cur, state={"gm_team_id": 2, "phase": "TALKS", "last_package": legs},
                        source_ref="gm_talk:start:CAR:ATL")
    assert gm_talk.options(cur, talks, None)[0]["default"] == {"assets": legs}
    inbound = make_thread(cur, state={"proposal_id": 77, "gm_team_id": 2, "phase": "INBOUND", "package": legs},
                          source_ref="gm_talk:proposal:78")
    assert gm_talk.options(cur, inbound, None)[0]["default"] == {"assets": legs}
    bare = make_thread(cur, state={"gm_team_id": 2, "phase": "TALKS"}, source_ref="gm_talk:start:CAR:ATL:2")
    assert gm_talk.options(cur, bare, None)[0]["default"] is True          # nothing on the table yet


def test_the_next_offer_form_remembers_the_package_just_offered(cur, monkeypatch):
    monkeypatch.setattr(gm_negotiation, "open_negotiation",
                        lambda c, user, gm, assets, note=None, llm=None, timeout=None, posture=None,
                        history=None, pair_history=None, ignore_proposal=None:
                        negotiation("COUNTER"))
    t = make_thread(cur)
    legs = [{"type": "PLAYER", "player_id": 101, "from": "CAR", "to": "ATL"},
            {"type": "PLAYER", "player_id": 200, "from": "ATL", "to": "CAR"}]
    r = gm_talk.act(cur, t, "OPEN_TALKS", {"assets": legs}, None)
    assert r.state["last_package"] == [{"type": "PLAYER", "player_id": 200, "from": "ATL", "to": "CAR"}]


def test_the_kind_calls_the_real_engine_signatures():
    """Every test above patches gm_negotiation, so a signature drift at the seam is invisible: 9cc0674 passed
    history= from this kind while open_negotiation still refused it (a live TypeError on MAKE_OFFER)."""
    import inspect

    inspect.signature(gm_negotiation.open_negotiation).bind(
        None, "CAR", "ATL", [], None, timeout=1.0, history=[], pair_history={})
    inspect.signature(gm_negotiation.offer).bind(None, 5, [], None, timeout=1.0, history=[], pair_history={})
    inspect.signature(gm_negotiation.accept_counter).bind(None, 5, timeout=1.0, pair_history={})


def test_open_talks_with_a_note_asks_for_a_judgment(cur, monkeypatch):
    monkeypatch.setattr(gm_negotiation, "open_negotiation",
                        lambda c, user, gm, assets, note=None, llm=None, timeout=None, posture=None,
                        history=None, pair_history=None, ignore_proposal=None:
                        negotiation("REJECT"))
    t = make_thread(cur)
    r = gm_talk.act(cur, t, "OPEN_TALKS", {"players": [101]}, "We're not moving Legette cheap.")
    assert r.intent == "REJECT" and r.judge is True


def test_a_walk_away_closes_but_a_reject_stays_open(cur, monkeypatch):
    monkeypatch.setattr(gm_negotiation, "open_negotiation",
                        lambda c, user, gm, assets, note=None, llm=None, timeout=None, posture=None,
                        history=None, pair_history=None, ignore_proposal=None:
                        negotiation("WALK_AWAY", status="WALKED_AWAY"))
    r = gm_talk.act(cur, make_thread(cur), "OPEN_TALKS", {"players": [101]}, None)
    assert r.close is True and r.intent == "WALK_AWAY"
    monkeypatch.setattr(gm_negotiation, "open_negotiation",
                        lambda c, user, gm, assets, note=None, llm=None, timeout=None, posture=None,
                        history=None, pair_history=None, ignore_proposal=None:
                        negotiation("REJECT"))
    r = gm_talk.act(cur, make_thread(cur, source_ref="gm_talk:proposal:78"), "OPEN_TALKS", {"players": [101]}, None)
    assert r.close is False and r.intent == "REJECT"


def test_make_offer_calls_offer_with_the_negotiation_id(cur, monkeypatch):
    calls = []

    def fake_offer(c, nid, assets, note=None, llm=None, timeout=None, posture=None, history=None, pair_history=None,
                   ignore_proposal=None):
        calls.append((nid, assets, note, timeout))
        return negotiation("ACCEPT", status="AGREED", proposal_id=88)

    monkeypatch.setattr(gm_negotiation, "offer", fake_offer)
    t = make_thread(cur, state={"gm_team_id": 2, "negotiation_id": 5, "phase": "TALKS"},
                    source_ref="gm_talk:start:CAR:ATL")
    r = gm_talk.act(cur, t, "MAKE_OFFER", {"players": [101]}, None)
    assert calls == [(5, [{"type": "PLAYER", "player_id": 101, "from": "CAR", "to": "ATL"}], None,
                      voice.INBOX_LLM_BUDGET_S)]
    assert r.intent == "AGREED" and r.close is True
    assert r.facts["proposal_id"] == 88 and r.engine_ref["proposal_id"] == 88


def test_accept_counter_calls_accept_counter(cur, monkeypatch):
    calls = []
    monkeypatch.setattr(gm_negotiation, "accept_counter",
                        lambda c, nid, llm=None, timeout=None, posture=None, ignore_proposal=None:
                        calls.append((nid, timeout, ignore_proposal)) or
                        negotiation("ACCEPT", status="AGREED", proposal_id=88))
    t = make_thread(cur, state={"proposal_id": 77, "gm_team_id": 2, "negotiation_id": 5, "phase": "TALKS",
                                "counter": {"assets": [], "turn_no": 2}})
    r = gm_talk.act(cur, t, "ACCEPT_COUNTER", {}, None)
    assert calls == [(5, voice.INBOX_LLM_BUDGET_S, 77)] and r.close is True and r.intent == "AGREED"


# ------------------------------------------------------- the linked proposal (N1, M-1067) ---
# An inbound TRADE_INTEREST thread's proposal books its own assets, so the seeded default used to be refused on
# `booking`. The kind passes the thread's proposal id through as the engine's `ignore_proposal`.


def test_a_started_talk_passes_no_linked_proposal(cur, monkeypatch):
    seen = {}

    def fake_open(c, user, gm, assets, note=None, llm=None, timeout=None, posture=None, history=None, pair_history=None,
                  ignore_proposal=None):
        seen["ignore"] = ignore_proposal
        return negotiation("COUNTER")

    monkeypatch.setattr(gm_negotiation, "open_negotiation", fake_open)
    t = make_thread(cur, state={"gm_team_id": 2, "phase": "TALKS"}, source_ref="gm_talk:start:CAR:ATL")
    gm_talk.act(cur, t, "OPEN_TALKS", {"players": [101]}, None)
    assert seen["ignore"] is None


def test_open_talks_passes_the_inbound_proposal_as_the_ignore_set(cur, monkeypatch):
    seen = {}

    def fake_open(c, user, gm, assets, note=None, llm=None, timeout=None, posture=None, history=None, pair_history=None,
                  ignore_proposal=None):
        seen["ignore"] = ignore_proposal
        return negotiation("ACCEPT", status="AGREED", proposal_id=88)

    monkeypatch.setattr(gm_negotiation, "open_negotiation", fake_open)
    t = make_thread(cur)                                  # the scan's state: proposal_id 77, package seeded
    r = gm_talk.act(cur, t, "OPEN_TALKS", {"assets": [{"type": "PICK", "draft_season": 2027, "round": 2,
                                                       "original_team": "CAR", "from": "CAR", "to": "ATL"}]}, None)
    assert seen["ignore"] == 77 and r.intent == "AGREED"


def test_a_later_offer_keeps_ignoring_the_same_proposal(cur, monkeypatch):
    seen = {}

    def fake_offer(c, nid, assets, note=None, llm=None, timeout=None, posture=None, history=None, pair_history=None,
                   ignore_proposal=None):
        seen["ignore"] = ignore_proposal
        return negotiation("COUNTER")

    monkeypatch.setattr(gm_negotiation, "offer", fake_offer)
    t = make_thread(cur, state={"proposal_id": 77, "gm_team_id": 2, "negotiation_id": 5, "phase": "TALKS"})
    gm_talk.act(cur, t, "MAKE_OFFER", {"players": [101]}, None)
    assert seen["ignore"] == 77


# ------------------------------------------------------------------- payload shape (nits) ---

def test_assets_as_an_object_is_a_400_not_a_key_iteration(cur):
    """`{"assets": {...}}` used to iterate the dict's keys and answer "each trade asset needs a type"."""
    with pytest.raises(InboxError) as e:
        gm_talk.act(cur, make_thread(cur), "OPEN_TALKS", {"assets": {"type": "PLAYER", "player_id": 101}}, None)
    assert e.value.status == 400 and "list of trade legs" in e.value.message


def test_an_unknown_pick_original_team_is_a_400(cur):
    """A typo used to become the sending team's own pick (XXX 2027 R5 was silently CAR's)."""
    with pytest.raises(InboxError) as e:
        gm_talk.act(cur, make_thread(cur), "OPEN_TALKS",
                    {"assets": [{"type": "PICK", "draft_season": 2027, "round": 5, "original_team": "XXX",
                                 "from": "CAR", "to": "ATL"}]}, None)
    assert e.value.status == 400 and "unknown original team" in e.value.message


def test_jr_line_names_the_legs_not_a_dict_repr(cur, monkeypatch):
    """N4: JR's stored line (and the writer's history) was "Make offer: assets [{'type': 'PICK', ...}]"."""
    monkeypatch.setattr(gm_negotiation, "open_negotiation",
                        lambda c, user, gm, assets, note=None, llm=None, timeout=None, posture=None,
                        history=None, pair_history=None, ignore_proposal=None: negotiation("COUNTER"))
    actors.take_control(cur, "CAR", "GM", "10")
    t = make_thread(cur)
    voice.exchange(cur, gm_talk, t["id"], "OPEN_TALKS",
                   {"assets": [{"type": "PICK", "draft_season": 2027, "round": 6, "original_team": "CAR",
                                "from": "CAR", "to": "ATL"},
                               {"type": "PLAYER", "player_id": 1989, "from": "ATL", "to": "CAR"}]},
                   note=None, llm=None)
    jr = store.messages(cur, t["id"])[0]
    assert jr["author"] == "JR" and jr["body"] == "Offer: CAR sends their 2027 sixth; ATL sends player 1989"
    assert "{" not in jr["body"]


def test_accept_counter_without_a_counter_is_409(cur):
    t = make_thread(cur, state={"gm_team_id": 2, "negotiation_id": 5, "phase": "TALKS"},
                    source_ref="gm_talk:start:CAR:ATL")
    with pytest.raises(InboxError) as e:
        gm_talk.act(cur, t, "ACCEPT_COUNTER", {}, None)
    assert e.value.status == 409


def test_end_talks_closes_via_the_engine(cur, monkeypatch):
    calls = []
    monkeypatch.setattr(gm_negotiation, "close", lambda c, nid, note=None: calls.append((nid, note)))
    t = make_thread(cur, state={"gm_team_id": 2, "negotiation_id": 5, "phase": "TALKS"},
                    source_ref="gm_talk:start:CAR:ATL")
    r = gm_talk.act(cur, t, "END_TALKS", {}, "We're done here.")
    assert calls == [(5, "We're done here.")] and r.close is True and r.intent == "END_TALKS"


def test_not_interested_rejects_the_proposal(cur, monkeypatch):
    calls = []
    monkeypatch.setattr(front_office, "reject", lambda c, pid, reason=None: calls.append((pid, reason)))
    t = make_thread(cur)
    r = gm_talk.act(cur, t, "NOT_INTERESTED", {}, None)
    assert calls and calls[0][0] == 77 and r.close is True and r.intent == "NOT_INTERESTED"


def test_mismatch_text_comes_through(cur, monkeypatch):
    def refuse(c, user, gm, assets, note=None, llm=None, timeout=None, posture=None, history=None, pair_history=None,
               ignore_proposal=None):
        raise front_office.FrontOfficeError(400, "you don't control CAR (tick JR controls on the Front Office card)")
    monkeypatch.setattr(gm_negotiation, "open_negotiation", refuse)
    t = make_thread(cur)
    with pytest.raises(InboxError) as e:
        gm_talk.act(cur, t, "OPEN_TALKS", {"players": [101]}, None)
    assert e.value.status == 400 and "you don't control CAR" in str(e.value)


def test_a_one_sided_refusal_reaches_jr_as_a_400(cur, monkeypatch):
    """Q3 (M-1131): the engine refuses a one-sided package in every window, before any turn; the kind passes the
    reason through as the 400 the page shows, the same path as the ownership refusal (N2)."""
    def refuse(c, user, gm, assets, note=None, llm=None, timeout=None, posture=None, history=None, pair_history=None,
               ignore_proposal=None):
        raise front_office.FrontOfficeError(400, gm_negotiation.SIDES_MESSAGE)
    monkeypatch.setattr(gm_negotiation, "open_negotiation", refuse)
    t = make_thread(cur)
    with pytest.raises(InboxError) as e:
        gm_talk.act(cur, t, "OPEN_TALKS",
                    {"assets": [{"type": "PLAYER", "player_id": 101, "from": "CAR", "to": "ATL"}]}, None)
    assert e.value.status == 400 and e.value.message == gm_negotiation.SIDES_MESSAGE


def test_an_offer_needs_an_asset(cur):
    t = make_thread(cur)
    with pytest.raises(InboxError) as e:
        gm_talk.act(cur, t, "OPEN_TALKS", {"players": [], "picks": []}, None)
    assert e.value.status == 400


# ------------------------------------------------------------------------------------------------- draft ---

def test_draft_matches_players_and_picks_from_team_assets(cur, monkeypatch):
    monkeypatch.setattr(gm_negotiation, "team_assets", lambda c, user, gm, ignore_proposal=None: {"teams": {
        "CAR": {"players": [{"player_id": 101, "name": "Xavier Legette", "pos": "WR", "tradeable": True},
                            {"player_id": 100, "name": "Bryce Young", "pos": "QB", "tradeable": False}],
                "picks": [{"draft_season": 2027, "round": 2, "original_team": "CAR", "label": "2027 R2 (CAR)",
                           "booked": False},
                          {"draft_season": 2028, "round": 1, "original_team": "CAR", "label": "2028 R1 (CAR)",
                           "booked": False}]}}})
    t = make_thread(cur)
    d = gm_talk.draft(cur, t, "Legette and a 2027 second")
    assert d["option_id"] == "OPEN_TALKS"
    assert d["payload"] == {"assets": [
        {"type": "PLAYER", "player_id": 101, "from": "CAR", "to": "ATL"},
        {"type": "PICK", "draft_season": 2027, "round": 2, "original_team": "CAR", "from": "CAR", "to": "ATL"}]}
    assert d["summary"] == "Offer: you send WR Xavier Legette, 2027 R2 (CAR)"


def test_the_typed_draft_builds_both_sides(cur, monkeypatch):
    """M-1095 Q1 (JR): the typed draft matches names on both clubs, so sending it is a legal in-season package
    instead of a one-sided send the shape check refuses."""
    monkeypatch.setattr(gm_negotiation, "team_assets", lambda c, user, gm, ignore_proposal=None: {"teams": {
        "CAR": {"players": [{"player_id": 101, "name": "Xavier Legette", "pos": "WR", "tradeable": True}],
                "picks": [{"draft_season": 2027, "round": 4, "original_team": "CAR", "label": "2027 R4 (CAR)",
                           "booked": False}]},
        "ATL": {"players": [{"player_id": 200, "name": "Bijan Robinson", "pos": "RB", "tradeable": True}],
                "picks": []}}})
    d = gm_talk.draft(cur, make_thread(cur), "Legette and a 2027 fourth for Bijan")
    assert d["payload"] == {"assets": [
        {"type": "PLAYER", "player_id": 101, "from": "CAR", "to": "ATL"},
        {"type": "PICK", "draft_season": 2027, "round": 4, "original_team": "CAR", "from": "CAR", "to": "ATL"},
        {"type": "PLAYER", "player_id": 200, "from": "ATL", "to": "CAR"}]}
    assert d["summary"] == "Offer: you send WR Xavier Legette, 2027 R4 (CAR); you get RB Bijan Robinson"
    # and the payload is one the engine's own leg reader accepts
    legs = gm_talk._legs(cur, "CAR", 2, d["payload"])
    assert {leg["from"] for leg in legs} == {"CAR", "ATL"}


def test_draft_with_nothing_recognisable_is_none(cur, monkeypatch):
    monkeypatch.setattr(gm_negotiation, "team_assets", lambda c, user, gm, ignore_proposal=None: {"teams": {"CAR": {"players": [],
                                                                                           "picks": []}}})
    assert gm_talk.draft(cur, make_thread(cur), "what do you think?") is None


# ---------------------------------------------------------------------------------------------- template ---

def test_template_prefers_the_engine_message():
    assert gm_talk.template("COUNTER", {"gm_message": "Terry Fontenot: Deal."}) == "Terry Fontenot: Deal."
    assert "look elsewhere" in gm_talk.template("NOT_INTERESTED", {"gm": "Terry Fontenot"})


def test_template_names_the_queued_move_on_agreement():
    assert gm_talk.template("AGREED", {"gm": "Terry Fontenot", "pending_move_id": 44}) == \
        "Terry Fontenot: Agreed. Queued for the league office (move #44)."
    assert gm_talk.template("AGREED", {"gm": "Terry Fontenot"}) == \
        "Terry Fontenot: Agreed. Queued for the league office."
    # an engine ACCEPT line never replaces the queued-move reply
    assert gm_talk.template("AGREED", {"gm": "T", "gm_message": "Done!", "pending_move_id": 7}) == \
        "T: Agreed. Queued for the league office (move #7)."


# -------------------------------------------------------------------------------------------------- leak ---

def test_a_leak_draw_runs_after_every_gm_turn_and_never_speaks(cur, monkeypatch):
    draws = []

    def draw(talk, turn, books, rng, turns=None, user_team_id=None):
        draws.append((talk["id"], turn["turn_no"], turn["action"], gm_talks._leak_stage(talk, turn, turns)))
        return []

    monkeypatch.setattr("engines.gm_talks.leak_events", draw)
    monkeypatch.setattr(gm_negotiation, "_books", lambda c: ({}, None))
    monkeypatch.setattr(gm_negotiation, "offer",
                        lambda c, nid, assets, note=None, llm=None, timeout=None, posture=None,
                        history=None, pair_history=None, ignore_proposal=None:
                        negotiation("COUNTER"))
    t = make_thread(cur, state={"gm_team_id": 2, "negotiation_id": 5, "phase": "TALKS"},
                    source_ref="gm_talk:start:CAR:ATL")
    r = gm_talk.act(cur, t, "MAKE_OFFER", {"players": [101]}, None)
    assert draws == [(5, 2, "COUNTER", "OPENED")]     # the GM's first turn is when JR's talk opened
    assert "leak" not in repr(r.facts) and "leak" not in repr(r.engine_ref)


def test_agreed_reply_names_the_queued_pending_move(cur, monkeypatch):
    db = cur  # the fake cursor wraps the InboxDB's sqlite connection
    cur.execute("CREATE TABLE franchise_pending_moves "
                "(id INTEGER PRIMARY KEY, team_id INT, kind TEXT, payload TEXT, status TEXT)")
    cur.execute("INSERT INTO franchise_pending_moves (id, team_id, kind, payload, status) "
                "VALUES (44, 1, 'TRADE', '{\"proposal_id\": 88}', 'PENDING')")
    monkeypatch.setattr(gm_negotiation, "offer",
                        lambda c, nid, assets, note=None, llm=None, timeout=None, posture=None,
                        history=None, pair_history=None, ignore_proposal=None:
                        negotiation("ACCEPT", status="AGREED", proposal_id=88))
    t = make_thread(cur, state={"gm_team_id": 2, "negotiation_id": 5, "phase": "TALKS"},
                    source_ref="gm_talk:start:CAR:ATL")
    r = gm_talk.act(cur, t, "MAKE_OFFER", {"players": [101]}, None)
    assert r.facts["pending_move_id"] == 44
    assert "move #44" in gm_talk.template(r.intent, r.facts)


# --------------------------------------------------------------------------------------------- one turn ---

def test_exchange_stores_the_engine_message_and_no_judgment_without_a_note(cur, monkeypatch):
    actors.take_control(cur, "CAR", "GM", "10")
    monkeypatch.setattr(gm_negotiation, "open_negotiation",
                        lambda c, user, gm, assets, note=None, llm=None, timeout=None, posture=None,
                        history=None, pair_history=None, ignore_proposal=None:
                        negotiation("COUNTER"))
    t = make_thread(cur)
    out = voice.exchange(cur, gm_talk, t["id"], "OPEN_TALKS", {"players": [101]}, note=None, llm=None)
    msgs = store.messages(cur, t["id"])
    jr, gm = msgs[0], msgs[1]
    assert jr["author"] == "JR" and gm["author"] == "COUNTERPART"
    assert gm["body"] == "Terry Fontenot: Here's where we'd get it done." and gm["body_source"] == "TEMPLATE"
    assert gm["appraisal"] is None                     # judge=False without a note
    assert out["status"] == "WAITING_JR"


# ------------------------------------------------------------------- savepoints ----
# The SQLite fake accepts a statement after a failed one; PostgreSQL does not. These use the shared `scratch_pg`
# fixture (tests/conftest.py, INBOX_SAVEPOINT_TEST_DSN), because the bug they pin is a Postgres transaction abort.


@pytest.mark.integration
def test_a_failed_move_lookup_leaves_the_transaction_usable(scratch_pg):
    pg = scratch_pg
    # A real SQL error, not a Python one: only the server aborts the transaction, and that is the failure mode.
    pg.execute("CREATE TABLE franchise_pending_moves (id SERIAL PRIMARY KEY, kind TEXT)")     # no payload column
    assert gm_talk._move_id(pg, 7) is None
    pg.execute("SELECT count(*) FROM franchise_pending_moves")           # InFailedSqlTransaction without a savepoint
    assert pg.fetchone()[0] == 0


@pytest.mark.integration
def test_a_failed_leak_draw_leaves_the_transaction_usable(scratch_pg, monkeypatch):
    turns = [{"turn_no": 2, "actor": "GM", "action": "COUNTER"}]
    thread = {"team_id": 1, "season": 2026, "week": 5}

    def books(cur):
        cur.execute("SELECT * FROM no_such_table")                      # a server error inside the draw
        return {}, None

    monkeypatch.setattr(gm_talk, "_negotiation", lambda: types.SimpleNamespace(_books=books))
    gm_talk._leak_after(scratch_pg, {"id": 5, "turns": turns}, thread, {"gm_team_id": 2})
    scratch_pg.execute("SELECT 1")                                       # InFailedSqlTransaction without a savepoint
    assert scratch_pg.fetchone()[0] == 1


def test_the_writer_sees_the_threads_last_lines(cur, monkeypatch):
    """The writer's history was JR's note alone, so the GM could repeat himself on every turn."""
    seen = {}

    def fake_offer(c, nid, assets, note=None, llm=None, timeout=None, posture=None, history=None, pair_history=None,
                   ignore_proposal=None):
        seen["history"] = list(history or [])
        return negotiation("COUNTER")

    monkeypatch.setattr(gm_negotiation, "offer", fake_offer)
    t = make_thread(cur, state={"gm_team_id": 2, "negotiation_id": 5, "phase": "TALKS"},
                    source_ref="gm_talk:start:CAR:ATL")
    store.add_message(cur, t["id"], "COUNTERPART", "We could talk about a pick.", "TEMPLATE")
    gm_talk.act(cur, t, "MAKE_OFFER", {"players": [101]}, "Have a look at this")
    assert seen["history"]
    assert any("We could talk about a pick" in h["message"] for h in seen["history"])   # not just JR's note


# ------------------------------------------- the pair's memory (COUNTERPART_MEMORY_PLAN §2.2) ---
PAIR = {"deals": [{"week": 3, "status": "EXECUTED", "outcome": "ATL",
                   "assets": [{"kind": "player", "name": "Marcus Hale", "from": "CAR", "to": "ATL"}]}],
        "stalls": [], "walk_aways": [], "leaks": [],
        "lines": ["Week 3: you sent Marcus Hale for a 2027 second; it went through."]}


def test_the_reply_path_passes_the_pair_history_it_read(cur, monkeypatch):
    """The GM remembers the pair, not only this thread: `gm_history` is read for this thread's season/week and the
    two clubs, and handed to the engine as `pair_history` beside the thread's unchanged `history`."""
    from engines import counterpart_memory
    seen = {}

    def fake_history(c, season, week, user_team, gm_team):
        seen["read"] = (season, week, user_team, gm_team)
        return PAIR

    monkeypatch.setattr(counterpart_memory, "gm_history", fake_history)

    def fake_offer(c, nid, assets, note=None, llm=None, timeout=None, posture=None, history=None, pair_history=None,
                   ignore_proposal=None):
        seen["pair"], seen["thread"] = pair_history, list(history or [])
        return negotiation("COUNTER")

    monkeypatch.setattr(gm_negotiation, "offer", fake_offer)
    t = make_thread(cur, state={"gm_team_id": 2, "negotiation_id": 5, "phase": "TALKS"},
                    source_ref="gm_talk:start:CAR:ATL")
    store.add_message(cur, t["id"], "COUNTERPART", "We could talk about a pick.", "TEMPLATE")
    gm_talk.act(cur, t, "MAKE_OFFER", {"players": [101]}, None)

    assert seen["read"] == (2026, 5, 1, 2)                       # season, week, JR's team, the GM's team
    assert seen["pair"]["deals"] and seen["pair"]["lines"]
    assert "We could talk about a pick" in seen["thread"][0]["message"]      # the thread's lines are unchanged


def test_the_reply_path_passes_a_pair_history_on_open_talks_too(cur, monkeypatch):
    """The other reply call site: opening the talk reads the pair's history the same way."""
    from engines import counterpart_memory
    seen = {}
    monkeypatch.setattr(counterpart_memory, "gm_history", lambda c, season, week, user, gm: PAIR)

    def fake_open(c, user, gm, assets, note=None, llm=None, timeout=None, posture=None, history=None,
                  pair_history=None, ignore_proposal=None):
        seen["pair"] = pair_history
        return negotiation("COUNTER")

    monkeypatch.setattr(gm_negotiation, "open_negotiation", fake_open)
    gm_talk.act(cur, make_thread(cur), "OPEN_TALKS", {"players": [101]}, None)
    assert seen["pair"] is PAIR


def test_a_pair_with_a_deal_reaches_the_writer_as_a_memory_block(cur, monkeypatch):
    """End to end down the kind's seam, through `voice.exchange` with a model, and with synthetic books instead of
    a database: the model the inbox hands `act` is the one the engine's writer gets, the pair history the kind read
    is what that writer's prompt quotes, and the earlier player rides on the sheet as `earlier`.

    audit-cp M-1538 F1: the kind used to call the engine with no model, so `gm_message` returned its template and
    the memory block was never built — this test fails on the parent at `seen["llm"]`/`seen["memory"]`.
    """
    import json

    from engines import counterpart_memory
    from engines.gm_negotiation import gm_message
    from tests.test_gm_trade_engine import star_books
    monkeypatch.setattr(counterpart_memory, "gm_history", lambda *a: PAIR)
    b = star_books()                                   # AAA (1) is JR's, BBB (2) has the GM
    seen = {}
    prompts = []
    monkeypatch.setattr("engines.gm_writer.write_line", lambda llm, **kw: seen.update(kw, llm=llm) or ("line", "LLM"))

    def fake_offer(c, nid, assets, note=None, llm=None, timeout=None, posture=None, history=None, pair_history=None,
                   ignore_proposal=None):
        seen["engine_llm"] = llm
        # exactly what the real `_jr_offer` does with the model it was handed
        gm_message(b, "COUNTER", 1, 2, [], counter_assets=[], mood="CLOSE", llm=llm, pair_history=pair_history)
        return negotiation("COUNTER")

    monkeypatch.setattr(gm_negotiation, "offer", fake_offer)

    def fake_llm(prompt):
        prompts.append(prompt)
        return json.dumps({"message": "Here's where we'd get it done."})

    actors.take_control(cur, "CAR", "GM", "10")            # the thread's team is JR's, so it is writable
    t = make_thread(cur, state={"gm_team_id": 2, "negotiation_id": 5, "phase": "TALKS"},
                    source_ref="gm_talk:start:CAR:ATL")
    voice.exchange(cur, gm_talk, t["id"], "MAKE_OFFER", {"players": [101]}, None, llm=fake_llm)
    assert seen["engine_llm"] is fake_llm                    # the kind handed the engine the inbox's model
    assert seen["llm"] is fake_llm                           # ... and the engine's writer got that same model
    assert "WHAT YOU TOLD HIM BEFORE" in seen["memory"]
    assert "Marcus Hale" in seen["memory"] and "Week 3" in seen["memory"]
    assert any(a.get("earlier") and a.get("name") == "Marcus Hale" for a in seen["sheet"]["assets"])


def test_only_a_kind_that_declares_act_llm_is_called_with_the_model(cur):
    """`voice.exchange` hands the model only to a kind that asks for it (ACT_LLM), so every other kind's `act`
    keeps its five-argument shape and cannot be broken by the hand-off."""
    import inspect

    from engines.inbox.kinds import owner
    assert getattr(gm_talk, "ACT_LLM", False) is True
    assert getattr(owner, "ACT_LLM", False) is False
    assert "llm" in inspect.signature(gm_talk.act).parameters
    assert "llm" not in inspect.signature(owner.act).parameters
    inspect.signature(gm_talk.act).bind(None, None, "MAKE_OFFER", {}, None, llm=lambda p: "")
