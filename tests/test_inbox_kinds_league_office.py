"""The LEAGUE_OFFICE inbox notice (M-3485).

Offline: uses the shared InboxDB SQLite fake. No PostgreSQL connection is opened.
"""
import pytest

from engines.inbox import InboxError, actors, registry, store, voice
from engines.inbox.kinds import league_office
from tests.test_inbox_store import InboxDB

SEASON = 2026
WEEK = 31


@pytest.fixture
def db(monkeypatch):
    d = InboxDB()
    monkeypatch.setattr(actors, "user_teams", lambda: [t.upper() for t in d.user_teams])
    return d


@pytest.fixture
def cur(db):
    return db.cursor()


def _create_notice(cur, offer_id=101, player_name="Gavin Street", reason="Gavin Street is on waivers until week 1"):
    tid = store.create_thread(cur, {
        "team_id": 1,
        "kind": league_office.KIND,
        "actor_role": "TEAM",
        "actor_id": "TEAM",
        "counterpart_type": league_office.COUNTERPART_TYPE,
        "counterpart_id": league_office.COUNTERPART_ID,
        "counterpart_name": league_office.COUNTERPART_NAME,
        "subject": f"Offer refused: {player_name}",
        "status": "OPEN",
        "started_by": "SYSTEM",
        "source_ref": f"offer_refused:{offer_id}",
        "link_table": "contract_offers",
        "link_id": offer_id,
        "state": {"offer_id": offer_id, "player_id": 42, "reason": reason},
        "season": SEASON,
        "week": WEEK,
        "offseason_stage": "CUTDOWN",
    }, enforce_cap=False)
    facts = {"offer_id": offer_id, "player_id": 42, "player": player_name, "reason": reason}
    store.add_message(
        cur, tid, "SYSTEM", league_office.template("OFFER_REFUSED", facts), "TEMPLATE",
        options=[dict(league_office.ACKNOWLEDGE)],
        facts=facts,
        at={"season": SEASON, "week": WEEK, "offseason_stage": "CUTDOWN"},
    )
    return tid


def test_the_kind_is_discovered():
    assert registry.kinds(refresh=True).get("LEAGUE_OFFICE") is league_office
    assert league_office.KIND == "LEAGUE_OFFICE"
    assert league_office.COUNTERPART_TYPE == "system"
    assert league_office.CAN_START is False
    assert league_office.ACTOR_ROLES == ("GM",)


def test_scan_returns_empty_and_start_raises_400(cur):
    assert league_office.scan(cur, SEASON, WEEK, {"team_id": 1, "abbr": "CAR"}) == []
    with pytest.raises(InboxError) as err:
        league_office.start(cur, {"team_id": 1, "abbr": "CAR"}, {})
    assert err.value.status == 400


def test_notice_is_in_open_statuses_and_acknowledge_closes(cur):
    tid = _create_notice(cur)
    thread = store.get_thread(cur, tid)
    assert thread["status"] in store.OPEN_STATUSES
    assert thread["unread"] in (True, 1)
    assert [o["id"] for o in league_office.options(cur, thread, None)] == ["ACKNOWLEDGE"]

    # Unknown option raises 400 cleanly
    with pytest.raises(InboxError) as err:
        league_office.act(cur, thread, "MAKE_OFFER", {}, None)
    assert err.value.status == 400

    # Free-text talk keeps it open without error
    out_talk = voice.exchange(cur, league_office, tid, option_id=None, note="When do waivers clear?", llm=None)
    assert out_talk["status"] in store.OPEN_STATUSES

    # ACKNOWLEDGE closes the thread
    out_ack = voice.exchange(cur, league_office, tid, option_id="ACKNOWLEDGE", note=None, llm=None)
    assert out_ack["status"] == "CLOSED"
    bodies = [m["body"] for m in store.messages(cur, tid)]
    assert "Noted." in bodies
