"""
LEAGUE_OFFICE: system notices from the league office to JR's front office (e.g. an accepted offer that could not be
signed when the league office ran because the player was on waivers).

A notice, not a negotiation: `pipeline/league_office.py` creates the thread (`status='OPEN'`, then `add_message` sets
`WAITING_JR` and `unread=True`) with `source_ref = "offer_refused:<offer_id>"`, `link_table = 'contract_offers'`,
and `link_id = <offer_id>`. `scan` returns nothing and `start` refuses with 400. JR can acknowledge the notice
(`ACKNOWLEDGE`, which closes the thread) or close it directly; any unknown option raises 400 so replies never 500.
"""
from engines.inbox import InboxError
from engines.inbox.registry import ActResult

KIND = "LEAGUE_OFFICE"
COUNTERPART_TYPE = "system"
ACTOR_ROLES = ("GM",)
CAN_START = False
PERSONA_ROLE = None
VOICE = "the league office, concise and matter-of-fact"
COUNTERPART_ID = "league_office"
COUNTERPART_NAME = "League Office"

ACKNOWLEDGE = {"id": "ACKNOWLEDGE", "label": "Thanks, noted", "form": None, "needs_note": False, "default": None}


def scan(cur, season, week, team):
    """League-office notices are emitted by pipeline/league_office.py on write, not by the inbox scan."""
    return []


def options(cur, thread, last):
    return [dict(ACKNOWLEDGE)]


def act(cur, thread, option_id, payload, note):
    """ACKNOWLEDGE closes the notice cleanly; any other option is a 400."""
    if str(option_id or "").strip().upper() != "ACKNOWLEDGE":
        raise InboxError(400, "acknowledge this league office notice with ACKNOWLEDGE")
    return ActResult(facts={}, intent="ACKNOWLEDGED", engine_ref=None, close=True, judge=False)


def template(intent, facts):
    if intent == "ACKNOWLEDGED":
        return "Noted."
    player = facts.get("player") or "that player"
    reason = facts.get("reason") or "the signing was refused"
    if intent == "TALK":
        if facts.get("reason"):
            return f"Your accepted offer to {player} could not be signed: {reason}. You can re-offer once waivers clear."
        return "This is a notice from the League Office. Acknowledge it when you're ready."
    return f"Your accepted offer to {player} could not be signed: {reason}. You can re-offer once waivers clear."


def start(cur, team, body):
    raise InboxError(400, "the league office starts these notices")
