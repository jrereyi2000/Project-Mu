"""Two-GM CPU trade talks (engines/gm_talks.py). Synthetic books: no database except scripted cursors."""
import json
import random
import re
import time

from engines import gm_negotiation as gn
from engines import gm_talks as gt
from engines import gm_trade_engine as ge
from tests.test_gm_trade_engine import FITS, STAR, deal, pk, pl, star_books

# STAR (WR 82, team 2) for the two picks team 1 owns: a package both GMs accept, so a talk can open on it.
OPENING = [pl(STAR, 2, 1), pk(4, 1, 1, 2), pk(5, 1, 1, 2)]
TALK = {"id": 1, "season": 2036, "week": 4, "trade_window": "IN_SEASON", "user_team_id": 1,
        "gm_team_id": 2, "initiator_team_id": 1, "patience": 4, "patience_left": 4, "carried_weeks": 0,
        "counter_counts": {}}


def setup(**kw):
    b = star_books(**kw)
    return b, ge.Valuer(b, FITS)


def keys(assets):
    return {ge.asset_key(x) for x in assets or []}


def persona(agg=0.5, traits=(), **sl):
    sliders = {"temperament": 5, "sociability": 5, "confidence": 5, "openness": 5, "warmth": 5, "drive": 5}
    sliders.update(sl)
    return {"gm_name": "Bob B", "aggressiveness": agg, "traits": list(traits), "sliders": sliders}


class NoRowsCur:
    """A cursor for the pure turn core: every query answers no rows (recent_form finds no games)."""

    def execute(self, sql, params=()):
        return self

    def fetchone(self):
        return None

    def fetchall(self):
        return []


def turn_choice(b, v, talk, turns, actor, offer, opening=False, llm=None):
    """The real turn core (options + policy + writer) with no database behind it."""
    opts = gt.options_for(b, v, dict(talk, opening=True) if opening else talk, actor, offer)
    offerer = talk["gm_team_id"] if opening else (1 if actor == 2 else 2)
    return gt._choose(NoRowsCur(), b, dict(talk, opening=opening), actor, offerer, offer, opts, turns,
                      random.Random(1), llm)


def simulate(b, v, opening=OPENING, llm=None, patience=(4, 4), max_turns=8, nid=1):
    """A scripted two-persona talk (the pure turn core: options + policy + writer), no database."""
    talk = dict(TALK, id=nid, patience=patience[0], patience_left=patience[1])
    turns = []
    opt, text, source = turn_choice(b, v, talk, turns, 1, opening, opening=True, llm=llm)
    turns.append({"actor_team_id": 1, "action": "OFFER", "assets": opt.assets, "message": text})
    offer = opt.assets
    for n in range(2, max_turns + 1):
        actor = 2 if turns[-1]["actor_team_id"] == 1 else 1
        opt, text, source = turn_choice(b, v, talk, turns, actor, offer, llm=llm)
        if opt.action == "ACCEPT":
            return "AGREED", offer
        if opt.action == "WALK_AWAY":
            return "WALKED_AWAY", offer
        offer = opt.assets or offer
        turns.append({"actor_team_id": actor, "action": opt.action, "assets": opt.assets, "message": text})
        col = "patience" if actor == 1 else "patience_left"
        talk[col] = max(0, talk[col] - 1)
        if talk[col] <= 0:
            return "WALKED_AWAY", offer
    return "STALLED", offer


def fake_writer(prompt):
    """A writer-only model: it answers a line and never a move key."""
    return json.dumps({"message": "That works for us. Send the paperwork."})


CARD = {"register": "Calls players by last name and gets straight to the point.",
        "samples": ["Look, I need a receiver who can play.", "That works for me. Send it."],
        "tics": ["says look before he disagrees"], "avoids": ["asset"],
        "wants": "a receiver who can help on Sunday."}


# ------------------------------------------------------------------ options ----
def test_options_are_all_legal_and_keep_the_core():
    b, v = setup()
    opening = gt.options_for(b, v, dict(TALK, opening=True), 1, OPENING)
    assert opening[0].key == "FIRM" and keys(opening[0].assets) == keys(OPENING)
    assert any(o.posture == "ANCHOR" for o in opening)
    for o in opening:
        assert ge.legal(ge.check_legality({"a": 1, "b": 2, "assets": o.assets}, b, None))
    lowball = [pl(STAR, 2, 1)]                                   # the responder sees counters, no ACCEPT
    resp = gt.options_for(b, v, TALK, 2, lowball)
    assert not any(o.action == "ACCEPT" for o in resp)
    for o in resp:
        if o.action == "COUNTER":
            assert ge.legal(ge.check_legality({"a": 1, "b": 2, "assets": o.assets}, b, None))
            assert ("P", STAR) in keys(o.assets)                 # the core never comes off


def test_accept_appears_only_above_the_actor_floor():
    b, v = setup()
    assert any(o.action == "ACCEPT" for o in gt.options_for(b, v, TALK, 2, OPENING))
    assert not any(o.action == "ACCEPT" for o in gt.options_for(b, v, TALK, 2, [pl(STAR, 2, 1)]))


def test_patience_zero_offers_only_walk_away():
    b, v = setup()
    opts = gt.options_for(b, v, dict(TALK, patience_left=0), 2, [pl(STAR, 2, 1)])
    assert [(o.key, o.action) for o in opts] == [("WALK_AWAY", "WALK_AWAY")]


def test_an_anchor_can_sit_below_the_other_floor():
    b, v = setup()
    opening = gt.options_for(b, v, dict(TALK, opening=True), 1, OPENING)
    anchor = next(o for o in opening if o.posture == "ANCHOR")
    j = gn.judge(b, v, {"a": 1, "b": 2, "assets": anchor.assets}, 1, 2, 0)
    assert not j["ok"] and j["mood"] == "CLOSE"                  # posturing below the floor, still legal
    assert ge.legal(j["checks"])


def test_opening_options_include_pick_downgrade_anchor_for_single_pick_rental():
    """A 1-for-1 rental can only anchor by sending a later pick: R4 -> R5 (the ladder's later round), and every
    anchor is a legal offer checked with the valuer (shape included)."""
    b, v = setup()
    offer = [pl(STAR, 2, 1), pk(4, 1, 1, 2)]                     # one pick: the top of the 82 OVR ladder
    options = gt.options_for(b, v, dict(TALK, opening=True), 1, offer)
    assert options[0].key == "FIRM" and keys(options[0].assets) == keys(offer)
    anchors = [o for o in options if o.posture == "ANCHOR"]
    assert anchors                                               # the drop/add edits alone are illegal here
    for o in anchors:
        assert ge.legal(ge.check_legality({"a": 1, "b": 2, "assets": o.assets}, b, v))
        assert ("P", STAR) in keys(o.assets)                     # the core never comes off
    downgraded = [o for o in anchors
                  if ("K", 2037, 5, 1) in keys(o.assets) and ("K", 2037, 4, 1) not in keys(o.assets)]
    assert downgraded                                           # R5 instead of R4, same draft


def test_unilateral_lowball_triggers_counter_or_stall_instead_of_auto_accept():
    """Team 1 opens on an ANCHOR the receiver does not value enough: Turn 2 is a counter (MEET/HOLD) plus REJECT,
    never ACCEPT; the talk either compromises onto a raised package or stalls/walks away."""
    b, v = setup()
    opening = gt.options_for(b, v, dict(TALK, opening=True), 1, OPENING)
    lowball = next(o for o in opening if o.posture == "ANCHOR")
    j = gn.judge(b, v, {"a": 1, "b": 2, "assets": lowball.assets}, 1, 2, 0)
    assert not j["ok"] and j["mood"] in ("CLOSE", "APART", "INSULTED")
    resp = gt.options_for(b, v, TALK, 2, lowball.assets)
    assert not any(o.action == "ACCEPT" for o in resp)
    assert any(o.action == "COUNTER" for o in resp)
    assert any(o.action == "REJECT" for o in resp)
    status, final = simulate(b, v, opening=lowball.assets)
    assert status in ("AGREED", "STALLED", "WALKED_AWAY")
    if status == "AGREED":                                       # only ever on a raised package, not the lowball
        assert keys(final) != keys(lowball.assets)
        assert ge.accepts(deal(final), v, b)[0]


def test_policy_is_seeded_and_follows_sliders():
    b, v = setup()
    opening = gt.options_for(b, v, dict(TALK, opening=True), 1, OPENING)
    p = persona()
    assert gt.policy_choice(opening, p, random.Random(7)) == gt.policy_choice(opening, p, random.Random(7))
    wild = persona(agg=0.9, confidence=10, warmth=1)
    mild = persona(agg=0.1, confidence=1, warmth=10)
    n_wild = sum(gt.policy_choice(opening, wild, random.Random(i)).startswith("ANCHOR") for i in range(1000))
    n_mild = sum(gt.policy_choice(opening, mild, random.Random(i)).startswith("ANCHOR") for i in range(1000))
    assert n_wild > n_mild and n_mild <= 80


# ------------------------------------------------------------------ model ----
def test_the_policy_alone_picks_the_move_and_the_model_cannot_change_it():
    """The writer is never shown the legal keys: a model answering a different key still gets its line said, but
    the move is the policy's."""
    b, v = setup()
    opts = gt.options_for(b, v, TALK, 2, OPENING)
    expected = gt.policy_choice(opts, dict(b["gm"][2]), random.Random("talk:2036:1:1"))
    prompts = []

    def fake(prompt):
        prompts.append(prompt)
        return '{"choice": "WALK_AWAY", "message": "We can do that. Send it over."}'

    opt, text, source = gt._choose(NoRowsCur(), b, TALK, 2, 1, OPENING, opts, [], random.Random(1), fake)
    assert opt.key == expected and opt.action != "WALK_AWAY"
    assert text == "We can do that. Send it over." and source == "LLM"
    assert "WALK_AWAY" not in prompts[0] and "LEGAL MOVES" not in prompts[0]   # no move list, no key to parse


def test_the_writer_receives_the_card_the_sheet_and_the_move(monkeypatch):
    b, v = setup()
    b["players"][STAR]["name"] = "Tariq Woolen"
    b["gm"][2]["voice_card"] = CARD
    opts = gt.options_for(b, v, TALK, 2, OPENING)
    seen = {}
    from engines import gm_writer
    monkeypatch.setattr(gm_writer, "write_line", lambda llm, **kw: (seen.update(kw), ("spoken", "LLM"))[1])
    opt, text, source = gt._choose(NoRowsCur(), b, TALK, 2, 1, OPENING, opts, [], random.Random(1), object())
    assert "REGISTER: Calls players by last name" in seen["card_text"] and "TICS:" in seen["card_text"]
    assert seen["sheet"]["teams"]["b"]["abbr"] == "BBB" and seen["sheet"]["assets"]
    assert seen["move"]["action"] == opt.action
    # the spoken register (plan §2.2): his own player by first name, the other club's picks said out loud
    assert seen["move"]["gives"] == ["Tariq"]
    assert seen["move"]["gets"]
    for label in seen["move"]["gets"]:
        assert re.match(r"^your 2037 (first|second|third|fourth|fifth|sixth|seventh)$", label), label
    assert not any("(" in label or "R" in label for label in seen["move"]["gets"] + seen["move"]["gives"])
    assert seen["scene"]["deadline"] == "the trade deadline" and seen["scene"]["week"] == b["week"]
    assert "AAA" in seen["scene"]["who_called"]
    assert "AAA" in seen["scene"]["stakes"] and "BBB" in seen["scene"]["stakes"]
    assert isinstance(seen["scene"]["relationship"], str)
    assert seen["history"] == []
    assert text == "spoken" and source == "LLM"


def test_a_gm_without_a_card_gets_a_template_card(monkeypatch):
    b, v = setup()
    b["gm"][2]["voice_card"] = None
    opts = gt.options_for(b, v, TALK, 2, OPENING)
    seen = {}
    from engines import gm_writer
    monkeypatch.setattr(gm_writer, "write_line", lambda llm, **kw: (seen.update(kw), ("spoken", "LLM"))[1])
    gt._choose(NoRowsCur(), b, TALK, 2, 1, OPENING, opts, [], random.Random(1), object())
    assert "REGISTER:" in seen["card_text"] and "HOW HE SOUNDS:" in seen["card_text"]
    assert "WANTS:" in seen["card_text"]


def test_a_style_failure_falls_back_to_the_template():
    b, v = setup()
    opts = gt.options_for(b, v, TALK, 2, OPENING)
    bad = lambda p: json.dumps({"message": "We need to improve our value proposition."})
    opt, text, source = gt._choose(NoRowsCur(), b, TALK, 2, 1, OPENING, opts, [], random.Random(1), bad)
    assert source == "TEMPLATE"
    assert text == gt._template_line(dict(b["gm"][2]), opt)


def test_history_keeps_the_last_three_lines():
    b, _ = setup()
    turns = [{"turn_no": i, "actor": "GM", "actor_team_id": 2, "action": "COUNTER", "message": f"line {i}"}
             for i in range(1, 7)]
    h = gt._history(turns, TALK, b)
    assert [x["message"] for x in h] == ["line 4", "line 5", "line 6"]
    assert h[-1]["team"] == "BBB"


# ------------------------------------------------------------------ talks ----
def test_two_fixed_personas_converge_to_agreed_and_the_deal_passes_accepts():
    b, v = setup()
    b["gm"][1].update(aggressiveness=0.12, sliders=persona(agg=0.12, confidence=1, warmth=10)["sliders"])
    b["gm"][2].update(aggressiveness=0.12, sliders=persona(agg=0.12)["sliders"])
    status, final = simulate(b, v)
    assert status == "AGREED"
    assert ge.accepts(deal(final), v, b)[0]


def test_a_writer_model_cannot_change_a_talk():
    """The model only writes words: the same policy run with and without it reaches the same status and package."""
    b, v = setup()
    b["gm"][1].update(sliders=persona(confidence=1, warmth=10)["sliders"])
    assert simulate(b, v) == simulate(b, v, llm=fake_writer)


def test_an_anchor_met_with_no_patience_stalls():
    b, v = setup()
    b["gm"][1].update(aggressiveness=0.9, sliders=persona(agg=0.9, confidence=10, warmth=1)["sliders"])
    status, final = simulate(b, v, patience=(4, 0))
    assert status == "WALKED_AWAY"                               # a breakdown: advance_talk stores it STALLED
    assert not ge.accepts(deal(final), v, b)[0]


def test_a_breakdown_stores_a_stalled_proposal(monkeypatch):
    b, v = setup()
    calls = {}
    monkeypatch.setattr(ge, "rationale_for", lambda b, d, llm, timeout=None: {
        "rationale_a": "", "rationale_b": "", "headline": "", "source": "TEMPLATE"})
    monkeypatch.setattr(ge, "store", lambda *a, **k: (calls.update(kwargs=k, args=a), 9)[1])
    cur = ScriptedCur(lambda sql, params: [])
    assert gt._stall(cur, b, v, dict(TALK, flags=["stage:3", "shape:RENTAL"]), OPENING, "broke down") == 9
    assert calls["kwargs"]["status"] == "STALLED"
    assert calls["args"][5] == ["talks:1", "stage:3", "shape:RENTAL"]     # the deal's flags ride along
    assert any("STALLED" in p for p in cur.params)


def test_an_agreement_stores_approved_with_the_talk_flags(monkeypatch):
    b, v = setup()
    seen = {}
    monkeypatch.setattr(ge, "check_legality", lambda d, b, valuer=None: {})
    monkeypatch.setattr(ge, "rationale_for", lambda b, d, llm, timeout=None: {
        "rationale_a": "", "rationale_b": "", "headline": "", "source": "TEMPLATE"})
    monkeypatch.setattr(ge, "release_flags", lambda checks, b: [])
    monkeypatch.setattr(ge, "llm_flags", lambda rat: [])
    monkeypatch.setattr(ge, "store", lambda *a, **k: (seen.update(kwargs=k, flags=a[5]), 9)[1])
    assert gt._agree(ScriptedCur(lambda sql, params: []), b, v, TALK, OPENING, None) == 9
    assert seen["kwargs"]["status"] == "APPROVED"
    assert "talks:1" in seen["flags"] and "auto_approved" in seen["flags"]


def test_an_agreement_carries_the_deals_flags_and_a_resumed_talk_with_none_still_agrees(monkeypatch):
    """A talk opened from a CPU pick stores that pick's flags too (talks:/auto_approved still first); a talk
    resumed from the database (no "flags" key) keeps working with empty flags (V2.11 U8)."""
    b, v = setup()
    seen = {}
    monkeypatch.setattr(ge, "check_legality", lambda d, b, valuer=None: {})
    monkeypatch.setattr(ge, "rationale_for", lambda b, d, llm, timeout=None: {
        "rationale_a": "", "rationale_b": "", "headline": "", "source": "TEMPLATE"})
    monkeypatch.setattr(ge, "release_flags", lambda checks, b: [])
    monkeypatch.setattr(ge, "llm_flags", lambda rat: [])
    monkeypatch.setattr(ge, "store", lambda *a, **k: (seen.update(flags=a[5]), 9)[1])
    talk = dict(TALK, flags=["stage:3", "shape:BLOCKBUSTER"])
    assert gt._agree(ScriptedCur(lambda sql, params: []), b, v, talk, OPENING, None) == 9
    assert seen["flags"][:2] == ["talks:1", "auto_approved"]
    assert "stage:3" in seen["flags"] and "shape:BLOCKBUSTER" in seen["flags"]
    resumed = dict(TALK, flags=[])                              # a resumed talk's stored flags
    assert gt._agree(ScriptedCur(lambda sql, params: []), b, v, resumed, OPENING, None) == 9
    assert seen["flags"] == ["talks:1", "auto_approved"]


OPEN_TALK_ROW = (7, 2036, 24, "OFFSEASON", 3, 1, 2, "CPU", 1, None, 0, None, "OPEN", None, 4, 4, None, "INJURY",
                 "2026-01-01", "2026-01-02", [])


def open_talk_router(sql, params):
    if "INSERT INTO gm_trade_negotiations" in sql:
        return [(7,)]
    if "FROM gm_trade_negotiations WHERE id" in sql:
        return [OPEN_TALK_ROW]
    if "COALESCE(max(turn_no)" in sql:
        return [(0,)]
    return []


def test_open_talk_stores_the_deals_flags_for_a_carried_talk():
    b, v = setup()
    cur = ScriptedCur(open_talk_router)
    d = deal(OPENING)
    d["flags"] = ["stage:3", "shape:BLOCKBUSTER"]
    talk = gt.open_talk(cur, b, v, d, random.Random(1))
    insert = next(p for s, p in zip(cur.sql, cur.params) if "INSERT INTO gm_trade_negotiations" in s)
    assert talk["id"] == 7 and insert[-1] == ["stage:3", "shape:BLOCKBUSTER"]     # P1-16: on the row


def test_a_resumed_talk_reads_its_stored_flags():
    """P1-16: a talk that carried over reads shape:/stage: from its row, so its eventual proposal keeps them."""
    row = OPEN_TALK_ROW[:-1] + (["stage:3", "shape:BLOCKBUSTER"],)
    talk = gt._talk(ScriptedCur(lambda sql, params: [row]), 7)
    assert talk["flags"] == ["stage:3", "shape:BLOCKBUSTER"]


def test_open_talk_writes_the_opening_through_the_writer(monkeypatch):
    """The opening turn's words come from gm_writer.write_line; the search/policy still owns the package."""
    b, v = setup()
    seen = {}
    from engines import gm_writer
    monkeypatch.setattr(gm_writer, "write_line",
                        lambda llm, **kw: (seen.update(kw), ("You called about the receiver.", "LLM"))[1])
    cur = ScriptedCur(open_talk_router)
    gt.open_talk(cur, b, v, deal(OPENING), random.Random(1), llm=object())
    i = next(i for i, s in enumerate(cur.sql) if "INSERT INTO gm_trade_negotiation_turns" in s)
    params = cur.params[i]
    assert seen["move"]["action"] == "OFFER" and seen["move"]["gives"]
    assert seen["scene"]["deadline"] == "the trade deadline"
    assert seen["history"] == []
    assert params[14] == "You called about the receiver."      # the writer's line
    assert params[15] == "LLM"                                 # message_source
    assert params[8] == "POLICY"                               # the policy chose the move


def test_open_talk_opens_with_the_personality_selected_anchor():
    """A unilateral deal carries opening_posture/opening_options: Turn 1 records the choice's ANCHOR posture and
    its assets, rather than relabelling the deal's opening as FIRM."""
    b, v = setup()
    opts = gt.options_for(b, v, dict(TALK, opening=True), 1, OPENING)
    anchor = next(o for o in opts if o.posture == "ANCHOR")
    d = deal(anchor.assets)
    d["opening_posture"] = "ANCHOR"
    d["opening_options"] = [{"key": o.key, "posture": o.posture, "assets": o.assets} for o in opts]
    cur = ScriptedCur(open_talk_router)
    gt.open_talk(cur, b, v, d, random.Random(1))
    i = next(i for i, s in enumerate(cur.sql) if "INSERT INTO gm_trade_negotiation_turns" in s)
    params = cur.params[i]
    assert params[2] == "GM_A" and params[3] == "OFFER"
    assert params[9] == "ANCHOR" and params[7].startswith("ANCHOR")
    assert len(json.loads(params[5])) == len(anchor.assets)


def test_open_talk_stores_the_deals_trigger_for_a_carried_talk():
    b, v = setup()
    cur = ScriptedCur(open_talk_router)
    d = deal(OPENING)
    d["trigger"] = "SELL"
    talk = gt.open_talk(cur, b, v, d, random.Random(1))
    insert = next(p for s, p in zip(cur.sql, cur.params) if "INSERT INTO gm_trade_negotiations" in s)
    assert insert[-2] == "SELL" and insert[-1] == [] and talk["trigger_kind"] == "INJURY"
    # the trigger and the flags are on the row, which is what a resumed talk reads (P1-16)


def test_an_agreed_talk_uses_the_trigger_stored_on_it(monkeypatch):
    b, v = setup()
    seen = {}
    monkeypatch.setattr(ge, "rationale_for", lambda *a, **k: {"rationale_a": "", "rationale_b": "",
                                                              "headline": "", "source": "TEMPLATE"})
    monkeypatch.setattr(ge, "store", lambda *a, **k: (seen.update(k), 9)[1])
    pid = gt._agree(ScriptedCur(lambda s, p: []), b, v, dict(TALK, status="OPEN", trigger_kind="INJURY"),
                    OPENING, None)
    assert pid == 9 and seen["trigger"] == "INJURY"


def _reject_talk():
    """A talk whose last stored turn is a REJECT with no counter: turn 1 offers, turn 2 declines. The package on the
    table is the opening's own, so the turn after it belongs to the author."""
    stored = [{"type": "PLAYER", "player_id": STAR, "from": "BBB", "to": "AAA"},
              {"type": "PICK", "draft_season": 2037, "round": 4, "original_team": "AAA",
               "from": "AAA", "to": "BBB"},
              {"type": "PICK", "draft_season": 2037, "round": 5, "original_team": "AAA",
               "from": "AAA", "to": "BBB"}]
    turns = [
        {"turn_no": 1, "actor": "GM_A", "actor_team_id": 1, "action": "OFFER", "assets": stored,
         "mood": None, "message": "the opening", "message_source": "TEMPLATE", "options": None,
         "choice": None, "choice_source": "POLICY", "posture": "FIRM", "surplus_user": None,
         "surplus_gm": None, "legality": None},
        {"turn_no": 2, "actor": "GM", "actor_team_id": 2, "action": "REJECT", "assets": None,
         "mood": "APART", "message": "no", "message_source": "TEMPLATE", "options": None,
         "choice": "REJECT", "choice_source": "POLICY", "posture": None, "surplus_user": None,
         "surplus_gm": None, "legality": None},
    ]
    return stored, turns


def _advance_reject(monkeypatch, b, v, turns, store=None, leaks=None):
    monkeypatch.setattr(gt, "_turns", lambda cur, nid: list(turns))
    monkeypatch.setattr(gt, "record_leaks", leaks or (lambda *a, **k: 0))
    monkeypatch.setattr(ge, "rationale_for", lambda b, d, llm, timeout=None: {
        "rationale_a": "", "rationale_b": "", "headline": "", "source": "TEMPLATE"})
    monkeypatch.setattr(ge, "store", store or (lambda *a, **k: 9))
    return gt.advance_talk(
        ScriptedCur(lambda sql, params: [(3,)] if "max(turn_no)" in sql else []), b, v,
        dict(TALK, status="OPEN"), random.Random(1), None)


def test_a_reject_ends_the_talk_instead_of_accepting_the_author_s_own_offer(monkeypatch):
    """Turn 1 offers, turn 2 rejects with no counter. The turn 3 actor is the offer's author and the package on the
    table is its own: it must not be judged as the package's receiver and ACCEPT it (which executed a rejected
    deal). The decline stands, with the last package stored STALLED (P3-08 replay, 2026-11-12)."""
    b, v = setup()
    stored, turns = _reject_talk()
    seen = {}

    def fake_store(*a, **k):
        seen.update(k)
        seen["deal"] = a[2]
        return 9

    status = _advance_reject(monkeypatch, b, v, turns, store=fake_store)
    assert status == "STALLED" and seen.get("status") == "STALLED"
    assert keys(seen["deal"]["assets"]) == keys(gt._engine_assets(b, stored))  # the last package stands


def test_a_reject_stall_draws_the_stalled_stage_leak(monkeypatch):
    """The REJECT branch must draw a leak at the STALLED stage, like the walk-away and run-limit stalls
    (audit-p3-trade F1). The status has to be set before `record_leaks`: `_leak_stage` reads it, and with an OPEN
    talk the most heavily weighted stage (STAGE_W 1.3) never fires on the 15 of 16 stalls that end on a REJECT."""
    b, v = setup()
    _stored, turns = _reject_talk()
    draws = []

    def fake_leaks(cur, talk, turn, books, rng, turns=None, user_team_id=None):
        draws.append((talk.get("status"), gt._leak_stage(talk, turn, turns)))
        return 0

    monkeypatch.setattr(gt, "record_leaks", fake_leaks)
    status = _advance_reject(monkeypatch, b, v, turns, leaks=fake_leaks)
    assert status == "STALLED"
    assert draws == [("STALLED", "STALLED")]


def _run_limit_turns():
    """Eight turns (the talk's maximum) whose last is a REJECT with no assets; the opening carries the offer."""
    stored = [{"type": "PLAYER", "player_id": STAR, "from": "BBB", "to": "AAA"},
              {"type": "PICK", "draft_season": 2037, "round": 4, "original_team": "AAA",
               "from": "AAA", "to": "BBB"}]
    turns = [{"turn_no": i, "actor": "GM_A" if i % 2 else "GM", "actor_team_id": 1 if i % 2 else 2,
              "action": "OFFER" if i == 1 else "REJECT", "assets": stored if i == 1 else None,
              "mood": "APART", "message": None, "surplus_user": None, "surplus_gm": None, "options": None,
              "choice": None, "choice_source": None, "posture": None, "legality": None,
              "message_source": None} for i in range(1, gt.TALK_MAX_TURNS + 1)]
    return turns, stored


def _run_limit_stall(monkeypatch, store=None, extra=None):
    b, v = setup()
    turns, stored = _run_limit_turns()
    monkeypatch.setattr(gt, "_turns", lambda cur, nid: list(turns))
    monkeypatch.setattr(gt, "carry_allowed", lambda *a, **k: False)
    monkeypatch.setattr(ge, "rationale_for", lambda b, d, llm, timeout=None: {
        "rationale_a": "", "rationale_b": "", "headline": "", "source": "TEMPLATE"})
    monkeypatch.setattr(ge, "store", store or (lambda *a, **k: 9))
    for name, fn in dict({"leak_events": lambda *a, **k: []}, **(extra or {})).items():
        monkeypatch.setattr(gt, name, fn)
    talk = dict(TALK, status="OPEN")
    status = gt.advance_talk(ScriptedCur(lambda sql, params: []), b, v, talk, random.Random(1), None)
    return b, v, stored, talk, status


def test_a_run_limit_stall_stores_the_last_offer_not_the_reject(monkeypatch):
    seen = {}
    b, v, stored, talk, status = _run_limit_stall(
        monkeypatch, store=lambda *a, **k: (seen.update(deal=a[2]), 9)[1])
    assert status == "STALLED" and talk["status"] == "STALLED"
    # the STALLED row is the previous package, not the assetless REJECT turn
    assert keys(seen["deal"]["assets"]) == keys(gt._engine_assets(b, stored))


def test_a_run_limit_stall_leaks_at_the_stalled_stage(monkeypatch):
    seen = []

    def fake_events(talk, turn, books, rng, turns=None, user_team_id=None):
        seen.append((gt._leak_stage(talk, turn, turns), bool(turn.get("assets"))))
        return []

    b, v, stored, talk, status = _run_limit_stall(monkeypatch, extra={"leak_events": fake_events})
    assert status == "STALLED" and talk["status"] == "STALLED"
    assert seen and seen[-1] == ("STALLED", True)            # highest weight, and the offer's positions


def test_carry_over_only_from_close_never_past_the_deadline_at_most_once():
    b, v = setup()
    t = dict(TALK)
    assert gt.carry_allowed(t, b, "CLOSE", random.Random(1))
    assert not gt.carry_allowed(t, b, "INSULTED", random.Random(1))
    assert not gt.carry_allowed(t, b, "APART", random.Random(1))
    assert not gt.carry_allowed(dict(t, carried_weeks=1), b, "CLOSE", random.Random(1))
    assert not gt.carry_allowed(t, dict(b, week=ge.TRADE_DEADLINE_WEEK), "CLOSE", random.Random(1))
    off = dict(b, window="OFFSEASON")
    assert gt.carry_allowed(dict(t, offseason_stage=1), off, "CLOSE", random.Random(1))
    assert not gt.carry_allowed(dict(t, offseason_stage=len(ge.OFFSEASON_STAGES)), off, "CLOSE",
                                random.Random(1))


def test_a_resumed_talk_with_an_injured_core_stalls():
    b, v = setup()
    assert gt._rejudge(b, v, TALK, [pl(STAR, 2, 1), pk(4, 1, 1, 2)]) is None
    b["injuries"] = {STAR: {"is_ir": False, "weeks_remaining": 4}}
    b["injured"] = {STAR}
    assert gt._rejudge(b, v, TALK, OPENING) == "the deal stopped working"


# ------------------------------------------------------------------ leaks ----
def _leak_turn(assets=None):
    return {"turn_no": 1, "action": "OFFER", "mood": None,
            "assets": assets or [pl(STAR, 2, 1), pk(4, 1, 1, 2)]}


def test_guarded_halves_the_leak_rate():
    b, v = setup()
    b["gm"][1]["sociability"] = 5
    b["gm"][2]["sociability"] = 5
    turn = _leak_turn()
    loud = sum(bool(gt.leak_events(dict(TALK, status="OPEN"), turn, b, random.Random(i))) for i in range(1000))
    for t in (1, 2):
        b["gm"][t]["traits"] = ["GUARDED"]
    quiet = sum(bool(gt.leak_events(dict(TALK, status="OPEN"), turn, b, random.Random(i))) for i in range(1000))
    assert 0 <= quiet < loud
    assert 0.3 < quiet / loud < 0.7


def test_leaks_name_players_only_for_aggressive_leakers():
    b, v = setup()
    b["gm"][1].update(aggressiveness=0.9, traits=[])
    b["gm"][2].update(aggressiveness=0.1, traits=[])
    turn = _leak_turn()
    named = [gt.leak_events(dict(TALK, status="OPEN"), turn, b, random.Random(i)) for i in range(300)]
    named = [e[0] for e in named if e]
    assert named and any(e.named_player_ids for e in named)
    b["gm"][1].update(aggressiveness=0.1)
    passive = [gt.leak_events(dict(TALK, status="OPEN"), turn, b, random.Random(i)) for i in range(300)]
    passive = [e[0] for e in passive if e]
    assert passive and all(not e.named_player_ids for e in passive)


def test_leaks_never_on_an_agreed_turn_and_at_most_one_per_week():
    b, v = setup()
    turn = _leak_turn()
    assert gt.leak_events(dict(TALK, status="AGREED"), turn, b, random.Random(1)) == []
    assert gt.leak_events(dict(TALK, status="OPEN"), dict(turn, action="ACCEPT"), b, random.Random(1)) == []
    assert all(len(gt.leak_events(dict(TALK, status="OPEN"), turn, b, random.Random(i))) <= 1
               for i in range(200))


def test_the_open_stage_is_the_first_turn_a_gm_speaks():
    """A USER talk's turn 1 is JR's own offer: the GM's first reply is what "talks opened" means, not turn 1."""
    talk = dict(TALK, status="OPEN")
    jr_offer = {"turn_no": 1, "actor": "JR", "action": "OFFER"}
    gm_reply = {"turn_no": 2, "actor": "GM", "action": "COUNTER"}
    turns = [jr_offer, gm_reply]
    assert gt._leak_stage(talk, jr_offer, turns) is None
    assert gt._leak_stage(talk, gm_reply, turns) == "OPENED"
    later = turns + [{"turn_no": 3, "actor": "JR", "action": "COUNTER"},
                     {"turn_no": 4, "actor": "GM", "action": "COUNTER"}]
    assert gt._leak_stage(talk, later[-1], later) is None
    cpu = [{"turn_no": 1, "actor": "GM_A", "action": "OFFER"}]
    assert gt._leak_stage(talk, cpu[0], cpu) == "OPENED"
    assert gt._leak_stage(talk, cpu[0]) == "OPENED"          # no transcript given: the old turn-1 rule


def test_record_leaks_is_the_public_writer(monkeypatch):
    b, v = setup()
    leak = gt.Leak(negotiation_id=1, turn_no=2, season=2036, week=4, leaker_team_id=1, stage="OPENED",
                   named_player_ids=[], detail={"teams": ["AAA", "BBB"]}, insider_key=None)
    monkeypatch.setattr(gt, "leak_events", lambda *a, **k: [leak])
    stored = []
    monkeypatch.setattr(gt, "_store_leak", lambda cur, l: stored.append(l) or True)
    n = gt.record_leaks(ScriptedCur(lambda s, p: []), dict(TALK), {"turn_no": 2, "actor": "GM"}, b,
                        random.Random(1), [{"turn_no": 2, "actor": "GM"}])
    assert n == 1 and stored == [leak]


# ------------------------------------------------------------------ transcript ----
class ScriptedCur:
    """A cursor whose every query is answered by a router: `router(sql, params) -> rows`."""

    def __init__(self, router):
        self.router, self.sql, self.params, self.rowcount = router, [], [], 0
        self._rows, self._i = [], 0

    def execute(self, sql, params=()):
        self.sql.append(sql)
        self.params.append(params)
        self._rows, self._i = self.router(sql, params) or [], 0
        return self

    def fetchone(self):
        if self._i < len(self._rows):
            r = self._rows[self._i]
            self._i += 1
            return r
        return None

    def fetchall(self):
        rows = self._rows[self._i:]
        self._i = len(self._rows)
        return rows


TALK_ROW = (41, 2036, 6, "IN_SEASON", None, 1, 2, "CPU", 1, 512, 1, None, "AGREED", None, 4, 4, 512,
            "2026-01-01", "2026-01-02")
TURNS_ROWS = [
    (1, "GM_A", "OFFER", [{"type": "PLAYER", "player_id": 900, "from": "AAA", "to": "BBB"}], 100, 200, None,
     {}, "the opening", "TEMPLATE", 1, [{"key": "FIRM", "action": "OFFER", "assets": [], "su": 1, "sg": 2}],
     "FIRM", "POLICY", "FIRM", "2026-01-01"),
    (2, "GM", "ACCEPT", [{"type": "PLAYER", "player_id": 900, "from": "BBB", "to": "AAA"}], 300, 400, None,
     {"cap": {"ok": True}}, "agreed", "TEMPLATE", 2, [], "ACCEPT", "POLICY", "MEET", "2026-01-02"),
]


def talk_router(sql, params):
    if "FROM gm_trade_negotiations WHERE id" in sql:
        return [TALK_ROW]
    if "FROM teams WHERE id = ANY" in sql:
        return [(1, "AAA"), (2, "BBB")]
    if "FROM gm_profiles WHERE team_id = ANY" in sql:
        return [(1, "Ann A"), (2, "Bob B")]
    if "FROM gm_trade_negotiation_turns WHERE negotiation_id" in sql:
        return list(TURNS_ROWS)
    if "FROM players p" in sql:
        return [(900, "Player 900", "WR", 82)]
    return []


def all_keys(obj):
    out = set()
    if isinstance(obj, dict):
        out |= set(obj)
        for v in obj.values():
            out |= all_keys(v)
    elif isinstance(obj, list):
        for v in obj:
            out |= all_keys(v)
    return out


def test_talk_json_public_has_no_surpluses_options_or_legality():
    cur = ScriptedCur(talk_router)
    pub = gt.talk_json(cur, 41, public=True)
    assert pub["weeks"] == [6, 7]
    assert pub["teams"][0]["role"] == "initiator" and pub["teams"][1]["abbr"] == "BBB"
    assert {"su", "sg", "options", "choice_source", "legality"} & all_keys(pub) == set()
    assert pub["turns"][0]["team"] == "AAA" and pub["turns"][1]["action"] == "ACCEPT"
    assert pub["final"]["assets"]
    full = gt.talk_json(ScriptedCur(talk_router), 41, public=False)
    assert {"su", "sg", "options", "choice_source", "legality"} <= all_keys(full)


def test_talk_thread_order_and_shape():
    thread = gt.talk_thread(ScriptedCur(talk_router), 41)
    assert [m["author"] for m in thread] == ["JR", "COUNTERPART"]
    assert thread[0]["engine_ref"] == {"negotiation_id": 41, "turn_no": 1}
    assert set(thread[0]) == {"author", "body", "source", "engine_ref", "created_at"}


# ------------------------------------------------------------------ timeout / queue ----
def test_call_with_timeout_returns_none_on_a_slow_fake():
    assert gt.call_with_timeout(lambda p: (time.sleep(0.2), "late")[1], "p", 0.05) is None
    assert gt.call_with_timeout(lambda p: "fast", "p", 1) == "fast"
    assert gt.call_with_timeout(None, "p", 1) is None


def test_call_with_timeout_zero_wait_returns_none_instead_of_unbounded():
    """M-5473 MED: a zero/negative wait must never fall through to the unbounded gm_llm.call."""
    calls = []

    def slow(prompt):
        calls.append(prompt)
        time.sleep(0.2)
        return "late"

    started = time.monotonic()
    assert gt.call_with_timeout(slow, "p", 0) is None
    assert gt.call_with_timeout(slow, "p", -1) is None
    assert time.monotonic() - started < 0.05 and calls == []
    assert gt.call_with_timeout(slow, "p", None) == "late"      # None keeps the unbudgeted call


def test_the_agree_rationale_is_one_bounded_call_that_falls_back_to_the_template(monkeypatch):
    """D22 (JR 2026-11-13, "b"; audit-cp M-1550 N1): the agreed deal's rationale is one model call with a budget.

    `_agree` passed no timeout to `gm_trade_engine.rationale_for`, so `gm_rationale.write_rationale` reached
    `call_with_timeout(llm, prompt, None)`, which falls through to the unbounded `gm_llm.call` — a model that never
    answered could hang a run's whole week. On the parent the fake below is slept through in full (0.6 s) and the
    turn cannot complete until it returns; with the budget the call is cut, the template speaks and the turn ends.
    A slow GM answer still costs time (no turn-wide deadline), it just cannot cost forever."""
    b, v = setup()
    seen = {}
    monkeypatch.setattr(ge, "check_legality", lambda d, b, valuer=None: {})
    monkeypatch.setattr(ge, "release_flags", lambda checks, b: [])
    monkeypatch.setattr(ge, "llm_flags", lambda rat: [])
    monkeypatch.setattr(ge, "store", lambda *a, **k: (seen.update(args=a), 9)[1])
    monkeypatch.setattr(gt, "AGREE_RATIONALE_BUDGET_S", 0.05, raising=False)   # raising=False: the parent has no
    # constant at all, and this test must fail there for the unbounded call, not for the missing name

    def slow(prompt):                                     # a model that outlasts the budget and never answers
        time.sleep(0.6)
        return '{"headline": "x", "rationale_a": "y", "rationale_b": "z"}'

    t0 = time.monotonic()
    pid = gt._agree(ScriptedCur(lambda sql, params: []), b, v, TALK, OPENING, slow)
    elapsed = time.monotonic() - t0
    assert pid == 9                                       # the turn completed
    assert elapsed < 0.4, f"the rationale call was not bounded: {elapsed:.3f}s"
    rat = seen["args"][4]                                 # _agree(cur, b, deal, valuer, rat, flags, ...)
    assert rat["source"] == "TEMPLATE"                    # the template speaks, as on every other path
    assert rat["headline"] and rat["rationale_a"]


def queue_router(exists=True):
    def router(sql, params):
        if "to_regclass('franchise_pending_moves')" in sql:
            return [(exists,)]
        if "SELECT team_a_id, team_b_id FROM gm_trade_proposals" in sql:
            return [(1, 2)]
        if "SELECT 1 FROM franchise_pending_moves" in sql:
            return []
        if "FROM gm_trade_assets WHERE proposal_id" in sql:
            return [("PLAYER", 900, None, None, None, 1, 2), ("PICK", None, 2037, 4, 1, 1, 2),
                    ("PLAYER", 901, None, None, None, 2, 1)]
        if "INSERT INTO franchise_pending_moves" in sql:
            return [(9,)]
        return []
    return router


def test_queue_trade_move_payload_and_no_op_without_the_table():
    cur = ScriptedCur(queue_router())
    assert gt.queue_trade_move(cur, 512) == 9
    payload = json.loads(cur.params[-1][1])
    assert payload["proposal_id"] == 512 and payload["other_team_id"] == 2
    assert payload["send"] == {"players": [900], "picks": [{"season": 2037, "round": 4, "original_team_id": 1}]}
    assert payload["receive"] == {"players": [901], "picks": []}


def test_queue_trade_move_no_op_when_the_table_is_absent():
    cur = ScriptedCur(queue_router(exists=False))
    assert gt.queue_trade_move(cur, 512) is None
    assert not any("INSERT" in s for s in cur.sql)


# ------------------------------------------------------------------ replay wk window ----
def test_a_replayed_week_uses_its_own_window_not_the_leagues_current_one():
    # The 2036 archive sits at week 21, past the deadline: --week 6 must still replay in season.
    assert gt.replay_target((2036, 21, None), 2036, 6) == (2036, 6, "IN_SEASON")
    assert gt.replay_target((2036, 26, "OFFSEASON"), week=24) == (2036, 24, "OFFSEASON")
    # No --week: the league's own season/week/window, unchanged.
    assert gt.replay_target((2036, 7, "IN_SEASON")) == (2036, 7, "IN_SEASON")
    assert gt.replay_target((2036, 21, None)) == (2036, 21, None)


def test_a_talk_jr_is_in_leaks_positions_only_and_stops_after_an_insult():
    """D4: GMs may leak JR's talks, positions only, unless JR insulted the GM."""
    b, v = setup()
    b["gm"][1].update(aggressiveness=0.9, traits=[])
    b["gm"][2].update(aggressiveness=0.9, traits=[])
    turn = _leak_turn()
    leaks = [e for i in range(300)
             for e in gt.leak_events(dict(TALK, status="OPEN"), turn, b, random.Random(i), user_team_id=1)]
    assert leaks
    assert all(not e.named_player_ids for e in leaks)          # positions only, whatever the leaker's appetite
    assert all(e.leaker_team_id != 1 for e in leaks)           # JR's own front office doesn't leak
    insulted = dict(turn, mood="INSULTED")
    assert all(gt.leak_events(dict(TALK, status="OPEN"), insulted, b, random.Random(i), user_team_id=1) == []
               for i in range(100))


# --------------------------------------------------- resume stop (2027_02_14, chunk-4 B8) ----
def _resume_books(**kw):
    b, v = setup()
    return {**b, "week": 8, "stage": None, **kw}, v


def test_each_turn_records_the_stop_it_was_played_at():
    """A turn stores the run's (week, offseason stage), which is what resume_talks compares against; before
    2027_02_14 only the talk's opening week existed, so a re-run could not tell its own work apart."""
    b, v = _resume_books(stage=3, window="OFFSEASON")
    cur = ScriptedCur(lambda sql, params: [(1,)] if "COALESCE(max(turn_no)" in sql else [])
    gt._add_turn(cur, 1, "GM", "COUNTER", 2, assets=[], books=b)
    ins = next(i for i, s in enumerate(cur.sql) if "INSERT INTO gm_trade_negotiation_turns" in s)
    assert cur.params[ins][-2:] == (8, 3)


def test_rerunning_a_stop_does_not_play_a_carried_talk_twice(monkeypatch):
    """Chunk-4 B8: a second run of the same week (or offseason stage) skips the talk instead of advancing it again,
    and its teams still count as negotiating so the search does not hand them a second deal (P1-17)."""
    b, v = _resume_books()
    turn = dict(_leak_turn(), week=8, stage=None)
    monkeypatch.setattr(gt, "stall_orphan_talks", lambda *a, **k: [])
    monkeypatch.setattr(gt, "_talk", lambda cur, nid: dict(TALK))
    monkeypatch.setattr(gt, "_turns", lambda cur, nid: [turn])
    monkeypatch.setattr(gt, "advance_talk",
                        lambda *a, **k: pytest.fail("replayed a talk already played at this stop"))
    rep = gt.resume_talks(ScriptedCur(lambda sql, params: [(7,)]), b, v, random.Random(1), None)
    assert rep["talks"] == [{"id": 7, "status": "OPEN", "resumed": False, "carried": True}]
    assert rep["teams"] == {1, 2} and rep["agreed"] == [] and rep["stalled"] == []


def test_a_carried_talk_plays_on_at_the_next_week(monkeypatch):
    b, v = _resume_books()
    turn = dict(_leak_turn(), week=7, stage=None)
    calls = []
    monkeypatch.setattr(gt, "stall_orphan_talks", lambda *a, **k: [])
    monkeypatch.setattr(gt, "_talk", lambda cur, nid: dict(TALK))
    monkeypatch.setattr(gt, "_turns", lambda cur, nid: [turn])
    monkeypatch.setattr(gt, "_rejudge", lambda *a, **k: None)
    monkeypatch.setattr(gt, "advance_talk", lambda *a, **k: calls.append(k) or "OPEN")
    rep = gt.resume_talks(ScriptedCur(lambda sql, params: [(7,)]), b, v, random.Random(1), None)
    assert calls and rep["talks"][0] == {"id": 7, "status": "OPEN", "resumed": True, "carried": True}


def test_the_offseason_stage_is_what_moves_a_carried_talk(monkeypatch):
    """Week 24 is every offseason stage, so a talk played at stage 2 must still play at stage 3."""
    def resume(week, stage, turn_stage):
        b, v = _resume_books(week=week, stage=stage, window="OFFSEASON")
        monkeypatch.setattr(gt, "stall_orphan_talks", lambda *a, **k: [])
        monkeypatch.setattr(gt, "_talk", lambda cur, nid: dict(TALK))
        monkeypatch.setattr(gt, "_turns", lambda cur, nid: [dict(_leak_turn(), week=24, stage=turn_stage)])
        monkeypatch.setattr(gt, "_rejudge", lambda *a, **k: None)
        played = []
        monkeypatch.setattr(gt, "advance_talk", lambda *a, **k: played.append(1) or "OPEN")
        gt.resume_talks(ScriptedCur(lambda sql, params: [(7,)]), b, v, random.Random(1), None)
        return bool(played)

    assert not resume(24, 2, 2)                                  # same stage: already played
    assert resume(24, 3, 2)                                      # the stage moved: the talk resumes


# ---------------------------------------------------------------- diagnostics (chunk-5 plan gap) ----
def _diagnostics_router(rows=None):
    data = {
        "status": [("AGREED", 2), ("STALLED", 1), ("WALKED_AWAY", 1)],
        "posture": [("FIRM", 3), ("ANCHOR", 1)],
        "action": [("OFFER", 4), ("COUNTER", 3), ("ACCEPT", 2), ("REJECT", 1), ("WALK_AWAY", 1)],
        "pairs": [(1, 2), (1, 3), (2, 4), (1, 5)],
        "quality": [(1, "NFC", "South"), (2, "NFC", "South"), (3, "NFC", "East"), (4, "AFC", "East"),
                    (5, "AFC", "North")],
        "leaks": [(2,)],
    }
    data.update(rows or {})

    def router(sql, params):
        if "GROUP BY status" in sql:
            return data["status"]
        if "GROUP BY t.posture" in sql:
            return data["posture"]
        if "GROUP BY t.action" in sql:
            return data["action"]
        if "SELECT user_team_id, gm_team_id" in sql:
            return data["pairs"]
        if "conference, division FROM teams" in sql:
            return data["quality"]
        if "to_regclass('gm_trade_leaks')" in sql:
            return [(True,)]
        if "FROM gm_trade_leaks" in sql:
            return data["leaks"]
        raise AssertionError("unexpected SQL: " + sql)
    return router


def test_talk_diagnostics_reports_openings_counters_rivals_and_leaks():
    """UNILATERAL_TRADE_ENGINE_PLAN §9.1's diagnostics: what the season's stored CPU talks looked like, which is what
    a TALK_STALL re-measure needs and what the pacing model alone cannot say."""
    d = gt.talk_diagnostics(ScriptedCur(_diagnostics_router()), 2036)
    assert d["talks"] == 4 and d["breakdown_share"] == 0.5
    assert d["openings_share"] == {"FIRM": 0.75, "ANCHOR": 0.25}
    assert d["turns"] == 11 and d["counters_per_talk"] == 0.75 and d["counter_share_of_turns"] == 0.273
    assert d["rivals"] == {"division": 1, "conference": 1, "other": 2}
    assert d["leaks"] == 2


def test_talk_diagnostics_is_quiet_on_a_season_with_no_talks():
    d = gt.talk_diagnostics(ScriptedCur(_diagnostics_router({
        "status": [], "posture": [], "action": [], "pairs": [], "quality": [], "leaks": []})), 2036)
    assert d["talks"] == 0 and d["breakdown_share"] is None and d["counters_per_talk"] is None
    assert d["rivals"] == {"division": 0, "conference": 0, "other": 0}


def test_borderline_cpu_talk_without_strict_counters_uses_floor_slack(monkeypatch):
    """M-3766 / M-3776 A4 / M-3782 F1: with real judge + real counter_options (zero stubs), a legal
    offer within CPU_FLOOR_SLACK when no strict counter exists is ACCEPTed, an offer even just outside
    floor - CPU_FLOOR_SLACK unconditionally REJECTs, the 1-dollar boundary slack=gap vs slack=gap-1 is
    pinned, and a user-controlled team deal never routes to CPU talks."""
    def _no_counter_books(sal=None):
        b, _ = setup()
        b["picks"] = {k: o for k, o in b["picks"].items() if not (o == 1 and not (k[0] == 2037 and k[1] == 4))}
        b["booked_players"] = set(b["roster"][1])
        if sal is not None:
            b["players"][STAR]["contract"]["end_season"] = 2037
            b["players"][STAR]["contract"]["years"] = {2036: (sal, False), 2037: (sal, False)}
        return b

    offer = [pl(STAR, 2, 1), pk(4, 1, 1, 2)]

    # Tight offers bracketing the real CPU_FLOOR_SLACK ($2.5M): ~$2.496M deficit -> ACCEPT; ~$2.505M -> REJECT
    b_in = _no_counter_books(sal=3_910_000)
    v_in = ge.Valuer(b_in, FITS)
    res_in = gn.reserve_for(TALK["season"], TALK["id"], b_in["gm"][2].get("aggressiveness", 0.5))
    j_in = gn.judge(b_in, v_in, {"a": 1, "b": 2, "assets": offer}, 1, 2, res_in)
    gap_in = j_in["floor"] - j_in["sg"]
    assert 2_400_000 < gap_in <= gt.CPU_FLOOR_SLACK
    assert gn.counter_options(b_in, v_in, {"a": 1, "b": 2, "assets": offer}, 1, 2, res_in, 0) == []
    assert [o.action for o in gt.options_for(b_in, v_in, TALK, 2, offer)] == ["ACCEPT"]

    b_out = _no_counter_books(sal=3_900_000)
    v_out = ge.Valuer(b_out, FITS)
    res_out = gn.reserve_for(TALK["season"], TALK["id"], b_out["gm"][2].get("aggressiveness", 0.5))
    j_out = gn.judge(b_out, v_out, {"a": 1, "b": 2, "assets": offer}, 1, 2, res_out)
    gap_out = j_out["floor"] - j_out["sg"]
    assert gt.CPU_FLOOR_SLACK < gap_out < 2_600_000
    assert gn.counter_options(b_out, v_out, {"a": 1, "b": 2, "assets": offer}, 1, 2, res_out, 0) == []
    assert [o.action for o in gt.options_for(b_out, v_out, TALK, 2, offer)] == ["REJECT"]

    # Exact 1-dollar boundary on one legal no-counter offer: slack == gap -> ACCEPT, slack == gap - 1 -> REJECT
    with monkeypatch.context() as m:
        m.setattr(gt, "CPU_FLOOR_SLACK", gap_out)
        assert [o.action for o in gt.options_for(b_out, v_out, TALK, 2, offer)] == ["ACCEPT"]
        m.setattr(gt, "CPU_FLOOR_SLACK", gap_out - 1)
        assert [o.action for o in gt.options_for(b_out, v_out, TALK, 2, offer)] == ["REJECT"]

    # User-controlled team deal never routes to CPU talks / CPU_FLOOR_SLACK
    b3 = _no_counter_books()
    b3["gm"][1]["user_controlled"] = True
    assert ge.cpu_deal(b3, {"a": 1, "b": 2, "assets": offer}) is False


def test_resume_talks_stalls_if_side_became_user_controlled(monkeypatch):
    """M-3776 A7 / M-3782 F2: a carried-over CPU talk with well-formed stored assets stalls (never
    reaches advance_talk) if either side is now user-controlled, while a CPU companion reaches advance_talk."""
    b_cpu, v_cpu = setup()
    abbr = {tid: t["abbr"] for tid, t in b_cpu["teams"].items()}
    stored_opening = [
        {"type": "PLAYER", "player_id": a["player_id"], "from": abbr[a["from"]], "to": abbr[a["to"]]}
        if a["type"] == "PLAYER" else
        {"type": "PICK", "draft_season": a["pick"][0], "round": a["pick"][1],
         "original_team": abbr[a["pick"][2]], "from": abbr[a["from"]], "to": abbr[a["to"]]}
        for a in OPENING
    ]
    assert gt._rejudge(b_cpu, v_cpu, TALK, gt._engine_assets(b_cpu, stored_opening)) is None

    class _Cur:
        def __init__(self):
            self._rows = [(77,)]

        def execute(self, sql, params=()):
            s = " ".join(sql.split())
            if "WHERE season = %s AND kind = 'CPU' AND status = 'OPEN'" in s:
                self._rows = [(77,)]
            else:
                self._rows = []
            return self

        def fetchall(self):
            return list(self._rows)

        def fetchone(self):
            return None

    turns_stored = [
        {"turn_no": 1, "actor": "GM_A", "action": "OFFER", "actor_team_id": 1,
         "assets": stored_opening, "week": 3, "stage": None}
    ]
    monkeypatch.setattr(gt, "stall_orphan_talks", lambda *a, **k: None)
    monkeypatch.setattr(gt, "_talk", lambda cur, nid: dict(TALK, id=nid, status="OPEN"))
    monkeypatch.setattr(gt, "_turns", lambda cur, nid: turns_stored)

    # 1. User-controlled side -> stalls immediately, advance_talk never called
    b_user, v_user = setup()
    b_user["gm"][1]["user_controlled"] = True
    stalled_calls = []
    with monkeypatch.context() as m:
        m.setattr(gt, "_stall", lambda cur, books, valuer, talk, offer, reason, status="STALLED":
                  stalled_calls.append((talk["id"], reason, status)))
        m.setattr(gt, "advance_talk", lambda *a, **k:
                  (_ for _ in ()).throw(AssertionError("advance_talk must not run")))
        rep = gt.resume_talks(_Cur(), b_user, v_user, random.Random(1), None)
    assert rep["stalled"] == [77]
    assert rep["agreed"] == []
    assert stalled_calls == [(77, "one side is now user-controlled", "STALLED")]

    # 2. Companion: both sides CPU-controlled -> _rejudge passes and advance_talk runs
    stalled_cpu = []
    advanced_cpu = []
    with monkeypatch.context() as m:
        m.setattr(gt, "_stall", lambda cur, books, valuer, talk, offer, reason, status="STALLED":
                  stalled_cpu.append((talk["id"], reason, status)))
        m.setattr(gt, "advance_talk", lambda cur, books, valuer, talk, rng, llm:
                  advanced_cpu.append(talk["id"]) or "AGREED")
        rep_cpu = gt.resume_talks(_Cur(), b_cpu, v_cpu, random.Random(1), None)
    assert rep_cpu["agreed"] == [77]
    assert rep_cpu["stalled"] == []
    assert stalled_cpu == []
    assert advanced_cpu == [77]


def test_an_accept_is_dropped_when_the_stage_has_reserved_the_cap(monkeypatch):
    """M-4705 F4: a talk that would accept a package must not accept it once other approvals in the same stage have
    reserved the room (the stage's deals are unwritten, so the books alone still fit). The response keeps the talk
    alive with a REJECT when no counter exists; on a live database the same package is still accepted."""
    b, v = setup()
    offer = [pl(STAR, 2, 1), pk(4, 1, 1, 2)]
    hit = ge.cap_hit_now(b["players"][STAR], b["value_season"])
    b["window"], b["tuning"] = "OFFSEASON", True
    b["cap"][1] = {"cap_space": hit + 1_500_000, "derived": False}     # the offer alone leaves $1.5M, above the $1M margin
    b = ge.finish_books(b)
    assert ge.check_legality(deal(offer), b)["cap"]["ok"]
    b["open"].append({"id": 4242, "status": "APPROVED", "trade_window": "OFFSEASON", "team_a_id": 1,
                      "team_b_id": 2, "assets": [pl(900, 2, 1)]})      # a pending approval reserves $5M
    b = ge.finish_books(b)
    assert not ge.check_legality(deal(offer), b)["cap"]["ok"]
    monkeypatch.setattr(gt, "_options_for_response",
                        lambda *a, **k: [gt.Option("ACCEPT", "ACCEPT", "MEET", list(offer), 0, 0)])
    assert [o.action for o in gt.options_for(b, v, TALK, 2, offer)] == ["REJECT"]
    b["tuning"] = False
    b = ge.finish_books(b)
    assert [o.action for o in gt.options_for(b, v, TALK, 2, offer)] == ["ACCEPT"]
