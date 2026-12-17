"""How counterparts speak (FRONT_OFFICE_INBOX_PLAN.md §2.4, D7; U1). Fake models only; offline SQLite fake."""
import json
import time
import types

import pytest

from engines.inbox import InboxError, actors, store, voice
from engines.inbox.kinds import gm_talk
from engines.inbox.registry import ActResult, kinds
from engines.llm_provider import GoText
from engines.spoken import SPOKEN_RULE
from tests.test_inbox_store import InboxDB, thread_row

FACTS = {"player": "Bryce Young", "years": 3, "total": "$44.0M", "guaranteed": "$18.0M", "decision": "COUNTER"}


class FakeKind:
    KIND = "CONTRACT"
    COUNTERPART_TYPE = "player"
    ACTOR_ROLES = ("GM",)

    def __init__(self, decision="COUNTER", close=False, judge=True):
        self.decision, self.close, self.judge, self.acted = decision, close, judge, []

    def template(self, intent, facts):
        return f"[{intent}] I need {facts.get('guaranteed', 'more')} guaranteed."

    def options(self, cur, thread, last):
        return [{"id": "MAKE_OFFER", "label": "Make an offer", "form": "contract_terms"}]

    def act(self, cur, thread, option_id, payload, note):
        self.acted.append((option_id, payload, note))
        return ActResult(dict(FACTS), self.decision, {"offer_id": 77}, close=self.close, judge=self.judge)


class FakeLLM:
    def __init__(self, answer, delay=0.0):
        self.answer, self.delay, self.prompts = answer, delay, []

    def __call__(self, prompt):
        self.prompts.append(prompt)
        if self.delay:
            time.sleep(self.delay)
        return self.answer if isinstance(self.answer, str) else json.dumps(self.answer)


GOOD = {"message": "I want to stay, but get me to $18.0M guaranteed and we're done.",
        "appraisal": {"outcome": "positive", "significance": "routine", "mistreated": False,
                      "reason": "a fair, direct offer"}}


class FakeGoClient:
    """The client `engines.llm_provider.GoText` would build, without a network: one generate_content call."""

    def __init__(self, text, delay=0.0):
        self.text, self.delay, self.calls = text, delay, []
        self.models = types.SimpleNamespace(generate_content=self.generate_content)

    def generate_content(self, model=None, contents=None, config=None):
        self.calls.append((model, contents))
        if self.delay:
            time.sleep(self.delay)
        return types.SimpleNamespace(text=self.text)


def go_llm(answer, delay=0.0):
    """The inbox callable a Go model gets (`make_llm("inbox")` builds a GoText), over a fake client."""
    raw = answer if isinstance(answer, str) else json.dumps(answer)
    return GoText(label="inbox", model="glm-5.3-flash", client=FakeGoClient(raw, delay))


@pytest.fixture
def db(monkeypatch):
    d = InboxDB(personas=True)
    monkeypatch.setattr(actors, "user_teams", lambda: ["CAR"])
    monkeypatch.setattr(voice, "_universe_id", lambda: None)
    d.conn.execute("INSERT INTO persona_sliders VALUES ('gm', '20', 8, 2, 7, 5, 2, 8)")
    d.conn.execute("INSERT INTO persona_traits (persona_type, persona_id, trait_id) VALUES ('gm', '20', 'blunt')")
    d.conn.execute("INSERT INTO persona_sliders VALUES ('writer', 'car_beat', 5, 8, 5, 5, 7, 5)")
    return d


@pytest.fixture
def cur(db):
    return db.cursor()


def player_thread(cur):
    return store.get_thread(cur, store.create_thread(cur, thread_row()))


def gm_thread(cur):
    return store.get_thread(cur, store.create_thread(cur, thread_row(kind="GM_TALK", counterpart_type="gm",
                                                                     counterpart_id="20",
                                                                     counterpart_name="Terry Fontenot",
                                                                     source_ref="trade:1")))


# ------------------------------------------------------------------------------------------------- persona ---

def test_neutral_view_for_a_missing_profile(cur):
    v = voice.persona_view(cur, "player", "100")
    assert v["status"] == "missing" and set(v["sliders"].values()) == {5} and v["traits"] == []
    assert voice.persona_view(cur, "prospect", "abc")["status"] == "missing"


def test_gm_and_writer_views(cur):
    gm = voice.persona_view(cur, "gm", "20")
    assert gm["status"] == "legacy" and gm["sliders"]["temperament"] == 8 and gm["traits"] == ["blunt"]
    writer = voice.persona_view(cur, "writer", "car_beat")
    assert writer["status"] == "legacy" and writer["sliders"]["sociability"] == 8
    assert voice.persona_view(cur, "gm", "999")["status"] == "missing"


# ------------------------------------------------------------------------------------------------- writing ---

def test_model_reply_kept_when_it_checks_out(cur):
    llm = FakeLLM(GOOD)
    text, source, ap = voice.write(cur, FakeKind(), gm_thread(cur), "COUNTER", FACTS, [], llm=llm)
    assert source == "LLM" and text == GOOD["message"]
    assert ap == {"outcome": "positive", "significance": "routine", "mistreated": False, "reason": "a fair, direct offer"}
    assert '"appraisal"' in llm.prompts[0] and "blunt" in llm.prompts[0]


@pytest.mark.parametrize("message, kw", [
    ("Make it $25.0M guaranteed and we're done.", {}),                       # invented money
    ("I'd rather have 5 years.", {}),                                         # invented number
    ("Bijan Robinson got more than this.", {"league": {"players": {"BIJAN ROBINSON"}, "teams": set()}}),
    ("Fine, we have a deal.", {"intent": "REJECT"}),                          # contradicts the decision
])
def test_bad_model_text_falls_back_to_template(cur, message, kw):
    intent = kw.pop("intent", "COUNTER")
    text, source, ap = voice.write(cur, FakeKind(), gm_thread(cur), intent, FACTS, [],
                                   llm=FakeLLM(dict(GOOD, message=message)), **kw)
    assert source == "TEMPLATE" and text.startswith(f"[{intent}]") and ap is None


def test_kind_validate_hook(cur):
    kind = FakeKind()
    kind.validate = lambda text, facts: (False, "wrong school")
    assert voice.write(cur, kind, gm_thread(cur), "COUNTER", FACTS, [], llm=FakeLLM(GOOD))[1] == "TEMPLATE"


def test_per_intent_voice_replaces_the_counterpart_for_that_intent(cur):
    class Kind(FakeKind):
        def intent_voice(self, intent):
            return {"name": "the area scout", "voice": "a third-person scouting memo"} \
                if intent == "SUMMARY" else None

    llm = FakeLLM(dict(GOOD, message="He was prepared and answered every question directly."))
    text, source, _ = voice.write(cur, Kind(), player_thread(cur), "SUMMARY", FACTS, [], llm=llm)
    assert source == "LLM" and text.startswith("He was prepared")
    assert "You are the area scout" in llm.prompts[0]
    assert "Your voice: a third-person scouting memo." in llm.prompts[0]

    second = store.get_thread(cur, store.create_thread(cur, thread_row(source_ref="ext:101:2026")))
    answer_llm = FakeLLM(dict(GOOD, message="I was prepared and answered every question directly."))
    voice.write(cur, Kind(), second, "COUNTER", FACTS, [], llm=answer_llm)
    assert "You are the area scout" not in answer_llm.prompts[0]


def test_slow_model_falls_back_within_budget(cur):
    started = time.monotonic()
    text, source, ap = voice.write(cur, FakeKind(), gm_thread(cur), "COUNTER", FACTS, [],
                                   llm=FakeLLM(GOOD, delay=0.6), budget_s=0.05)
    assert source == "TEMPLATE" and ap is None
    assert time.monotonic() - started < 0.5


def test_garbage_and_failing_models_fall_back(cur):
    class Boom:
        def __call__(self, prompt):
            raise RuntimeError("quota")
    t = gm_thread(cur)
    for llm in (FakeLLM("not json"), FakeLLM({"message": ""}), Boom()):
        assert voice.write(cur, FakeKind(), t, "COUNTER", FACTS, [], llm=llm)[1] == "TEMPLATE"


def test_no_model_is_template(cur):
    assert voice.write(cur, FakeKind(), gm_thread(cur), "COUNTER", FACTS, [], llm=None)[1] == "TEMPLATE"


def test_mu_inbox_llm_off(monkeypatch):
    calls = []
    import engines.gm_llm as gm_llm
    monkeypatch.setattr(gm_llm, "make_llm", lambda label, **k: calls.append(label) or "LLM")
    monkeypatch.setenv("MU_INBOX_LLM", "0")
    assert voice.default_llm() is None and calls == []
    monkeypatch.setenv("MU_INBOX_LLM", "1")
    assert voice.default_llm() == "LLM" and calls == ["inbox"]


def test_appraisal_asked_only_when_allowed(cur):
    llm = FakeLLM(GOOD)
    text, source, ap = voice.write(cur, FakeKind(), player_thread(cur), "COUNTER", FACTS, [], llm=llm)
    assert source == "LLM" and ap is None                     # neutral player: no appraisal even if one comes back
    assert '"appraisal"' not in llm.prompts[0] and "plain and professional" in llm.prompts[0]
    llm = FakeLLM(GOOD)
    assert voice.write(cur, FakeKind(), gm_thread(cur), "COUNTER", FACTS, [], llm=llm, judge=False)[2] is None
    assert '"appraisal"' not in llm.prompts[0]


def test_no_relationship_lines_without_relationship_context(cur):
    llm = FakeLLM(GOOD)
    voice.write(cur, FakeKind(), gm_thread(cur), "COUNTER", FACTS, [], llm=llm)
    assert "How you see them" not in llm.prompts[0] and "trust" not in llm.prompts[0].lower()


def test_extra_json_keys_reach_compose(cur):
    r = voice.compose(cur, FakeKind(), gm_thread(cur), "ASK", FACTS, [], llm=FakeLLM(dict(GOOD, done=True)))
    assert r.data == {"done": True}


# ---------------------------------------------------------------------------------- the spoken register ---

def fact_sheet(prompt_text):
    """The FACT SHEET JSON block a prompt carries."""
    head = "FACT SHEET (JSON; the only facts you may state):\n"
    start = prompt_text.index(head) + len(head)
    return json.loads(prompt_text[start:prompt_text.index("\nWrite 1-4 sentences", start)])


def test_the_prompt_carries_the_spoken_rule_once(cur):
    """U4: a CONTRACT and a GM_TALK prompt both say how to name a person and say a pick, exactly once, before the
    decision line."""
    contract = voice.prompt(player_thread(cur), "COUNTER", FACTS, [], None, {"status": "missing"}, False,
                            FakeKind())
    assert contract.count(SPOKEN_RULE) == 1
    assert contract.index(SPOKEN_RULE) < contract.index("What has been decided")
    talk = voice.prompt(gm_thread(cur), "TALK", FACTS, [], None, {"status": "missing"}, False, gm_talk)
    assert talk.count(SPOKEN_RULE) == 1
    assert talk.index(SPOKEN_RULE) < talk.index("No decision is being made")


def test_a_contract_prompts_sheet_still_carries_years_left(cur):
    """U1 taught validate_rationale to read a contract thread's own `years_left`; U4 keeps it on the sheet."""
    facts = dict(FACTS, years_left=1)
    text = voice.prompt(player_thread(cur), "REJECTED", facts, [], None, {"status": "missing"}, False, FakeKind())
    assert fact_sheet(text)["years_left"] == 1
    ok, why = voice.check("This is the final year of your deal, so the guaranteed money is the whole conversation.",
                          facts, "REJECTED", FakeKind())
    assert ok, why


def test_check_still_accepts_a_line_it_accepted_before():
    """The spoken rule changed the prompt, not the fact check."""
    ok, why = voice.check(GOOD["message"], FACTS, "COUNTER", FakeKind())
    assert ok and why is None


# ------------------------------------------------------------------------------------------------ one turn ---

def test_exchange_order_and_event(db, cur):
    actors.take_control(cur, "CAR", "GM", "10")
    t = gm_thread(cur)
    kind = FakeKind()
    voice.exchange(cur, kind, t["id"], "MAKE_OFFER", {"years": 3, "total": 40_000_000, "guaranteed": 15_000_000},
                   "That's my best offer for now.", llm=FakeLLM(GOOD))
    msgs = store.messages(cur, t["id"])
    assert [(m["author"], m["body_source"]) for m in msgs] == [("JR", "JR"), ("COUNTERPART", "LLM")]
    assert msgs[0]["engine_ref"] == {"offer_id": 77} and msgs[1]["appraisal"]["outcome"] == "positive"
    assert msgs[1]["options"][0]["id"] == "MAKE_OFFER"
    rows = db.rows("SELECT kind, source_event_id, message_id FROM inbox_relationship_events")
    assert rows == [("meaningful_interaction", f"inbox:msg:{msgs[1]['id']}", msgs[1]["id"])]


def test_exchange_template_records_no_event_and_close(db, cur):
    actors.take_control(cur, "CAR", "GM", "10")
    t = gm_thread(cur)
    after = voice.exchange(cur, FakeKind(decision="ACCEPTED", close=True), t["id"], "ACCEPT_COUNTER", None, None,
                           llm=None)
    assert after["status"] == "CLOSED"
    msgs = store.messages(cur, t["id"])
    assert msgs[0]["body"] == "ACCEPT_COUNTER" and msgs[1]["options"] == []
    assert db.rows("SELECT count(*) FROM inbox_relationship_events") == [(0,)]


def test_null_option_is_talk_with_no_engine_act(db, cur):
    actors.take_control(cur, "CAR", "GM", "10")
    t = gm_thread(cur)
    opening = [{"id": "MAKE_OFFER", "label": "Make an offer", "form": "contract_terms"}]
    store.add_message(cur, t["id"], "COUNTERPART", "We are apart on the guaranteed money.", "TEMPLATE",
                      options=opening, facts=dict(FACTS))
    kind, llm = FakeKind(), FakeLLM(GOOD)
    voice.exchange(cur, kind, t["id"], option_id=None, note="What would it take to close this?", llm=llm)
    assert kind.acted == []                                    # talk runs no engine act
    msgs = store.messages(cur, t["id"])
    assert [(m["author"], m["body_source"]) for m in msgs] == [
        ("COUNTERPART", "TEMPLATE"), ("JR", "JR"), ("COUNTERPART", "LLM")]
    assert msgs[1]["body"] == "What would it take to close this?" and msgs[1]["option_id"] is None
    assert msgs[2]["options"] == opening                       # JR keeps the buttons he had
    assert msgs[2]["engine_ref"] is None
    assert "decision" not in msgs[2]["facts"]                  # an old decision is not re-conveyed
    assert "No decision is being made" in llm.prompts[0]
    assert set(store.get_thread(cur, t["id"])["state"]) <= {"_touched"}   # nothing decided or changed


def test_null_option_without_words_is_400(cur):
    actors.take_control(cur, "CAR", "GM", "10")
    t = gm_thread(cur)
    with pytest.raises(InboxError) as e:
        voice.exchange(cur, FakeKind(), t["id"], None, None, "   ")
    assert e.value.status == 400
    assert store.messages(cur, t["id"]) == []


def test_a_typed_text_kind_still_reads_the_note(cur):
    actors.take_control(cur, "CAR", "GM", "10")
    t = gm_thread(cur)

    class TypedKind(FakeKind):
        KIND = "PROSPECT"

    kind = TypedKind()
    voice.exchange(cur, kind, t["id"], option_id=None, note="Why should we draft you?", llm=FakeLLM(GOOD))
    assert kind.acted == [(None, {}, "Why should we draft you?")]


def test_exchange_refuses_read_only_and_long_notes(cur):
    t = gm_thread(cur)
    with pytest.raises(InboxError) as e:                  # JR doesn't control the GM persona
        voice.exchange(cur, FakeKind(), t["id"], None, None, "hi")
    assert e.value.status == 409
    actors.take_control(cur, "CAR", "GM", "10")
    with pytest.raises(InboxError) as e:
        voice.exchange(cur, FakeKind(), t["id"], None, None, "x" * 601)
    assert e.value.status == 400
    with pytest.raises(InboxError) as e:
        voice.exchange(cur, FakeKind(), 999, None, None, "hi")
    assert e.value.status == 404


def test_a_talk_reply_does_not_rebuild_an_old_decision(db, cur):
    """GM_TALK's template echoed "Here's our counter: ..." on every talk turn, because the decision facts (the GM's
    own message, the action, the counter) were still on the sheet."""
    actors.take_control(cur, "CAR", "GM", "10")
    t = gm_thread(cur)
    stale = dict(FACTS, gm_message="Here's our counter: your 1st for Bijan.", action="COUNTER", status="OPEN",
                 counter={"assets": []})
    store.add_message(cur, t["id"], "COUNTERPART", "Here's our counter.", "TEMPLATE", facts=stale)
    voice.exchange(cur, FakeKind(), t["id"], option_id=None, note="How's your week?", llm=None)
    last = store.messages(cur, t["id"])[-1]
    for key in ("gm_message", "action", "status", "counter", "decision", "offer_id"):
        assert key not in last["facts"]
    assert "[TALK]" in last["body"] and "counter" not in last["body"]


def test_a_talk_reply_cannot_settle_anything(db, cur):
    """Nothing is being decided on a talk turn, so either direction of a deal is a contradiction."""
    assert voice.intent_ok("We have a deal, I accept.", "TALK") is False
    assert voice.intent_ok("No deal, we decline.", "TALK") is False
    assert voice.intent_ok("We'll look at the numbers again tomorrow.", "TALK") is True
    # and the ordinary decision guard still works
    assert voice.intent_ok("We have a deal.", "REJECT") is False


def test_a_talk_turn_with_a_settling_model_reply_falls_back(db, cur):
    actors.take_control(cur, "CAR", "GM", "10")
    t = gm_thread(cur)
    store.add_message(cur, t["id"], "COUNTERPART", "We are apart.", "TEMPLATE", facts=dict(FACTS))
    kind = FakeKind()
    voice.exchange(cur, kind, t["id"], option_id=None, note="Can we close this?",
                   llm=FakeLLM("We have a deal, I accept."))
    last = store.messages(cur, t["id"])[-1]
    assert last["body_source"] == "TEMPLATE" and "deal" not in last["body"].lower()


def test_a_talk_reply_does_not_walk_back_past_empty_facts(db, cur):
    """The newest counterpart turn is the one being answered, even when its facts are empty (SCOUT's ACKNOWLEDGED)."""
    actors.take_control(cur, "CAR", "GM", "10")
    t = gm_thread(cur)
    store.add_message(cur, t["id"], "COUNTERPART", "Older line.", "TEMPLATE", facts=dict(FACTS, extra="OLD"))
    store.add_message(cur, t["id"], "COUNTERPART", "Thanks, noted.", "TEMPLATE", facts={})
    voice.exchange(cur, FakeKind(), t["id"], option_id=None, note="Anything else?", llm=None)
    assert "extra" not in store.messages(cur, t["id"])[-1]["facts"]


# --------------------------------------------------------------------------------- the model and its route ---

def test_default_llm_reads_inbox_model(monkeypatch):
    """D3 (JR 2026-11-13): INBOX_MODEL wins when set; unset is the site default `glm-5.3-flash` on OpenCode Go,
    and its id decides the provider. (GLM_5_3_UNIFICATION_PLAN §2.3 built the route.)"""
    calls = []
    import engines.gm_llm as gm_llm
    monkeypatch.setattr(gm_llm, "make_llm", lambda label, **k: calls.append((label, k)) or "LLM")
    for key in ("INBOX_MODEL", "LLM_PROVIDER_INBOX", "LLM_PROVIDER"):
        monkeypatch.delenv(key, raising=False)
    assert voice.default_llm() == "LLM"
    assert calls == [("inbox", {"model": "glm-5.3-flash", "provider": "go"})]   # unset: the D3 default
    monkeypatch.setenv("INBOX_MODEL", "glm-5.3-flash")
    assert voice.default_llm() == "LLM"
    assert calls[-1] == ("inbox", {"model": "glm-5.3-flash", "provider": "go"})
    monkeypatch.setenv("INBOX_MODEL", "gemini-3.8-flash")            # retired paid id is refused
    before = len(calls)
    assert voice.default_llm() is None
    assert len(calls) == before
    monkeypatch.setenv("INBOX_MODEL", "ollama:qwen2.5:14b")          # explicit local Ollama is allowed
    assert voice.default_llm() == "LLM"
    assert calls[-1] == ("inbox", {"model": "ollama:qwen2.5:14b", "provider": "ollama"})
    monkeypatch.setenv("INBOX_MODEL", "glm-5.3-flash")
    monkeypatch.setenv("LLM_PROVIDER_INBOX", "gemini")                # retired provider env value is refused
    before = len(calls)
    assert voice.default_llm() is None
    assert len(calls) == before


def test_default_llm_honours_the_inbox_provider_env_alone(monkeypatch):
    """LLM_PROVIDER_INBOX=go with no INBOX_MODEL: the default GLM id is still what is asked for, and make_llm's
    own route resolves Go."""
    calls = []
    import engines.gm_llm as gm_llm
    monkeypatch.setattr(gm_llm, "make_llm", lambda label, **k: calls.append((label, k)) or "LLM")
    monkeypatch.delenv("INBOX_MODEL", raising=False)
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    monkeypatch.setenv("LLM_PROVIDER_INBOX", "go")
    assert voice.default_llm() == "LLM"
    assert calls == [("inbox", {"model": "glm-5.3-flash", "provider": "go"})]


def test_a_go_voice_call_falls_back_on_a_timeout(cur):
    """A slow Go reply is abandoned at the same INBOX_LLM_BUDGET_S and the kind's template speaks."""
    started = time.monotonic()
    text, source, ap = voice.write(cur, FakeKind(), gm_thread(cur), "COUNTER", FACTS, [],
                                   llm=go_llm(GOOD, delay=0.6), budget_s=0.05)
    assert source == "TEMPLATE" and ap is None and text.startswith("[COUNTER]")
    assert time.monotonic() - started < 0.5
    assert voice.INBOX_LLM_BUDGET_S == 10.0                           # JR raised it from 4.0 s on 2026-11-12


def test_a_go_voice_call_falls_back_on_an_invalid_reply(cur):
    """A Go reply is held to the same checks as any other model reply: invented money, garbage or an empty message."""
    bad = [
        json.dumps(dict(GOOD, message="Make it $25.0M guaranteed and we're done.")),   # invented money
        "not json",
        json.dumps({"message": ""}),
        json.dumps(dict(GOOD, message="Fine, we have a deal.")),                       # contradicts a REJECT
    ]
    t = gm_thread(cur)
    for index, answer in enumerate(bad):
        intent = "REJECT" if index == len(bad) - 1 else "COUNTER"
        text, source, ap = voice.write(cur, FakeKind(), t, intent, FACTS, [], llm=go_llm(answer))
        assert source == "TEMPLATE" and ap is None and text.startswith(f"[{intent}]")


def test_a_go_voice_reply_is_kept_when_it_checks_out(cur):
    llm = go_llm(GOOD)
    text, source, ap = voice.write(cur, FakeKind(), gm_thread(cur), "COUNTER", FACTS, [], llm=llm)
    assert source == "LLM" and text == GOOD["message"] and ap["outcome"] == "positive"
    assert llm.client.calls[0][0] == "glm-5.3-flash"                 # the Go model wrote it


def test_check_handles_gm_talk_scan_string_assets():
    """F7: gm_talk.scan passes spoken label strings in facts['assets']; voice.check must not raise TypeError."""
    facts = {
        "gm": "Brett Veach", "team": "CAR", "other_team": "KC", "proposal_id": 1,
        "headline": "a trade", "assets": ["Josh", "your 2027 second", "my 2027 third"],
    }
    assert voice.check("I like the deal, let's keep talking.", facts, "TALK") == (True, None)
    assert voice.check("Josh is worth your 2027 second.", facts, "TALK") == (True, None)
    ok, why = voice.check("Give us 4 picks for him.", facts, "TALK")
    assert not ok and "number 4 not on the sheet" in why


def test_the_filler_ending_ban_reaches_the_inbox_voice(cur):
    """JR 2026-11-17 (M-1828, audit-c1 INFO-3): the inbox counterpart's voice carries D24's ending ban too."""
    thread = gm_thread(cur)
    for message in (
        "That's where we're at.",
        "Here is where I am at.",
        "thats where im at.",
        "That's  where  I'm  at.",
    ):
        text, source, _ = voice.write(cur, FakeKind(), thread, "COUNTER", FACTS, [],
                                      llm=FakeLLM(dict(GOOD, message=message)))
        assert source == "TEMPLATE" and text.startswith("[COUNTER]"), message
    # the same reply without the filler is kept
    _text, source, _ = voice.write(cur, FakeKind(), thread, "COUNTER", FACTS, [], llm=FakeLLM(GOOD))
    assert source == "LLM"


# Batch C HIGH-1 (audit-h M-1955): the inbox voice carries D24's ending-filler ban alone. `gm_writer.STYLE_BANNED`
# also bans the analyst words the GM's own line may not use, but those are routine vocabulary for a counterpart, so
# importing the whole pattern rejected ordinary sentences in every one of the nine kinds.
NINE_KINDS = ("CONTRACT", "GM_TALK", "LEAGUE_OFFICE", "OWNER", "PRESS", "PROSPECT", "REPORTER", "ROLE_TALK", "SCOUT", "VISION")
DOMAIN_SENTENCES = (
    "We can work through the process if the framework is fair.",
    "There is leverage and efficiency in this, and the market efficiency is real.",
    "Let's keep talking about the framework; that is my process.",
    "The process is simple: bring the leverage, keep the framework tight.",
    "Our value proposition and the asset value are floor-raising, not efficiency.",
)
ENDING_FILLERS = (
    "That's where we're at.",
    "Here's where I'm at.",
    "That's where I stand.",
    "That\u2019s where we\u2019re at.",          # curly apostrophes
    "Here\u2019s where I\u2019m at.",
    "That\u2019s where I stand.",
    "thats where im at",                       # no apostrophe
    "thats where we are at",
    "heres where im at",
    "That's  where  I'm  at.",                 # doubled spaces
)


@pytest.mark.parametrize("kind_name", NINE_KINDS)
def test_domain_vocabulary_is_not_banned_in_the_inbox_voice(kind_name):
    """A counterpart may say process, leverage, framework, efficiency: `voice.check` is not the GM's style gate."""
    kind = kinds()[kind_name]
    for message in DOMAIN_SENTENCES:
        assert voice.check(message, {}, "TALK", kind) == (True, None), (kind_name, message)


@pytest.mark.parametrize("kind_name", NINE_KINDS)
def test_every_ending_filler_still_falls_back_in_every_inbox_kind(kind_name):
    """D24 reaches all nine kinds, in the straight, curly and no-apostrophe spellings."""
    kind = kinds()[kind_name]
    for message in ENDING_FILLERS:
        ok, why = voice.check(message, {}, "TALK", kind)
        assert not ok and "banned phrase" in why, (kind_name, message, ok, why)
    # a look-alike that is not the phrase still passes
    assert voice.check("That is where the ball was.", {}, "TALK", kind) == (True, None)


def test_the_inbox_ban_is_the_ending_filler_class_not_the_whole_gm_style_list():
    """The split constant: `STYLE_BANNED` keeps the GM's analyst words, `ENDING_FILLER_BANNED` is the shared class."""
    from engines.gm_writer import ENDING_FILLER_BANNED, STYLE_BANNED
    for phrase in ("process", "leverage", "framework", "efficiency", "market efficiency",
                   "asset value", "value proposition", "floor-raising"):
        assert ENDING_FILLER_BANNED.search(f"our {phrase}") is None, phrase
        assert STYLE_BANNED.search(f"our {phrase}") is not None, phrase            # the GM's line is unchanged
    for filler in ENDING_FILLERS:
        assert ENDING_FILLER_BANNED.search(filler), filler
        assert STYLE_BANNED.search(filler), filler


def test_a_reply_that_says_process_or_leverage_is_kept(cur):
    """The boundary on the reply path: the same words that fall back at the GM writer reach JR from the inbox."""
    thread = gm_thread(cur)
    for message in ("We can work through the process.", "There is leverage in the framework."):
        text, source, _ = voice.write(cur, FakeKind(), thread, "COUNTER", FACTS, [],
                                      llm=FakeLLM(dict(GOOD, message=message)))
        assert source == "LLM" and text == message, message


# ------------------------------------------------------------------------------------- T-17 (M-5374) ---

class ScriptedLLM:
    """Replies in order; records prompts and calls (the shared FakeLLM above repeats one answer)."""

    def __init__(self, *replies, delay=0.0):
        self.replies, self.delay, self.prompts = list(replies), delay, []

    def __call__(self, prompt):
        self.prompts.append(prompt)
        if self.delay:
            time.sleep(self.delay)
        reply = self.replies.pop(0) if self.replies else GOOD
        return reply if isinstance(reply, str) else json.dumps(reply)


def _fallback_events(out):
    return [json.loads(line[len("[fallback] "):]) for line in out.splitlines()
            if line.startswith("[fallback] ")]


def test_inbox_budget_env_overrides_the_default_and_reads_per_call(monkeypatch, cur, capsys):
    monkeypatch.delenv("MU_INBOX_LLM_BUDGET_S", raising=False)
    assert voice.inbox_budget_seconds() == 10.0
    monkeypatch.setenv("MU_INBOX_LLM_BUDGET_S", "0.05")
    assert voice.inbox_budget_seconds() == 0.05
    # the env budget is what a default write() uses: a 0.4 s model falls back fast with no budget_s argument
    started = time.monotonic()
    text, source, ap = voice.write(cur, FakeKind(), gm_thread(cur), "COUNTER", FACTS, [],
                                   llm=FakeLLM(GOOD, delay=0.4))
    assert source == "TEMPLATE" and text.startswith("[COUNTER]") and ap is None
    assert time.monotonic() - started < 0.35
    monkeypatch.setenv("MU_INBOX_LLM_BUDGET_S", "6")
    assert voice.inbox_budget_seconds() == 6.0
    monkeypatch.setenv("MU_INBOX_LLM_BUDGET_S", "500")                  # clamped to the range top
    assert voice.inbox_budget_seconds() == 120.0
    for bad in ("abc", "0", "-1", "nan", "inf"):
        monkeypatch.setenv("MU_INBOX_LLM_BUDGET_S", bad)
        assert voice.inbox_budget_seconds() == 10.0, bad
    assert "ignoring MU_INBOX_LLM_BUDGET_S" in capsys.readouterr().out


def test_inbox_rejected_reply_gets_one_bounded_retry_then_uses_the_model(cur):
    llm = ScriptedLLM(dict(GOOD, message="Fine, we have a deal."), GOOD)
    text, source, ap = voice.write(cur, FakeKind(), gm_thread(cur), "REJECT", FACTS, [],
                                   llm=llm, budget_s=1.0)
    assert source == "LLM" and text == GOOD["message"]
    assert len(llm.prompts) == 2
    assert "Your previous reply was rejected" in llm.prompts[1] and "contradicts the decision" in llm.prompts[1]


def test_inbox_retry_is_skipped_when_too_little_budget_remains(cur):
    class SlowRejected:
        def __init__(self):
            self.calls = 0

        def __call__(self, prompt):
            self.calls += 1
            time.sleep(0.2)
            return json.dumps(dict(GOOD, message="Fine, we have a deal."))

    llm = SlowRejected()
    text, source, _ = voice.write(cur, FakeKind(), gm_thread(cur), "REJECT", FACTS, [],
                                  llm=llm, budget_s=0.25)
    assert source == "TEMPLATE" and text.startswith("[REJECT]")
    assert llm.calls == 1                      # remaining budget < RETRY_MIN_REMAINING_S: no second call


def test_inbox_timeout_and_failure_are_not_retried_and_fall_back(cur):
    thread = gm_thread(cur)
    llm = FakeLLM(GOOD, delay=0.4)
    calls = []
    wrapped = lambda prompt, inner=llm: (calls.append(prompt), inner(prompt))[1]
    text, source, _ = voice.write(cur, FakeKind(), thread, "COUNTER", FACTS, [],
                                  llm=wrapped, budget_s=0.05)
    assert source == "TEMPLATE" and text.startswith("[COUNTER]")
    assert len(calls) == 1

    class Boom:
        def __init__(self):
            self.calls = 0

        def __call__(self, prompt):
            self.calls += 1
            raise RuntimeError("quota")

    boom = Boom()
    assert voice.write(cur, FakeKind(), thread, "COUNTER", FACTS, [], llm=boom)[1] == "TEMPLATE"
    assert boom.calls == 1


def test_inbox_template_fallback_telemetry_marks_placeholder_openings(cur, capsys):
    thread = gm_thread(cur)
    voice.write(cur, FakeKind(), thread, "COUNTER", FACTS, [], llm=None)
    events = _fallback_events(capsys.readouterr().out)
    assert len(events) == 1
    event = events[0]
    assert event["site"] == "inbox_voice" and event["reason"] == "no model"
    assert event["placeholder_opening"] is True and event["model_attempted"] is False
    assert event["kind"] == "GM_TALK" and event["intent"] == "COUNTER"

    # the GM's canned OPEN_TALKS template is a placeholder opening even when it is not the first thread line
    prior = [{"author": "COUNTERPART", "body": "Earlier.", "body_source": "TEMPLATE"}]
    text, source, _ = voice.write(cur, gm_talk, thread, "OPEN_TALKS", {"gm": "Terry Fontenot"},
                                  prior, llm=None)
    assert source == "TEMPLATE" and "I'm listening. What did you have in mind?" in text
    event = _fallback_events(capsys.readouterr().out)[0]
    assert event["placeholder_opening"] is True

    # a non-opening canned reply is not an opening placeholder
    voice.write(cur, FakeKind(), thread, "COUNTER", FACTS, prior, llm=None)
    event = _fallback_events(capsys.readouterr().out)[0]
    assert event["placeholder_opening"] is False


def test_inbox_banned_twice_falls_back_and_records_retries(cur, capsys):
    banned = dict(GOOD, message="That's where we're at.")
    llm = ScriptedLLM(banned, banned)
    text, source, _ = voice.write(cur, FakeKind(), gm_thread(cur), "COUNTER", FACTS, [], llm=llm, budget_s=1.0)
    assert source == "TEMPLATE" and len(llm.prompts) == 2
    event = _fallback_events(capsys.readouterr().out)[0]
    assert event["site"] == "inbox_voice" and event["retries"] == 1
    assert "banned phrase" in event["reason"] and event["model_attempted"] is True
