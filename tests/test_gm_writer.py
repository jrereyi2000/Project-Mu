"""The shared trade-talk line writer and style contract (engines/gm_writer.py). Synthetic only: no database."""
import json

from engines import gm_writer as gw

SHEET = {
    "season": 2026, "week": 5, "window": "IN_SEASON", "trigger": "NEED",
    "teams": {
        "a": {"team_id": 1, "abbr": "ATL", "team": "Atlanta Falcons", "nickname": "Falcons", "record": "5-3",
              "direction": "CONTEND", "needs": ["edge rusher"], "cap_before": "$9M", "cap_after": "$12M",
              "gm": "Beth Novak", "voice": "plain", "coach": "A Coach", "urgent": None},
        "b": {"team_id": 2, "abbr": "BUF", "team": "Buffalo Bills", "nickname": "Bills", "record": "4-4",
              "direction": "RETOOL", "needs": ["receiver"], "cap_before": "$4M", "cap_after": "$7M",
              "gm": "Silas Tremblay", "voice": "plain", "coach": "B Coach", "urgent": None},
    },
    "assets": [{"kind": "player", "name": "Julius Hobbs", "pos": "EDGE", "group": "EDGE", "ovr": 82,
                "age": 25, "dev": "Star", "cap_hit": "$9M", "years_left": 2, "from": "ATL", "to": "BUF"}],
}

CARD = ("REGISTER: Calls players by last name and gets to the point.\n"
        'HOW HE SOUNDS: "Send the kid over and let him hunt."\n'
        "TICS: says 'look' before he argues")

SCENE = {"week": 5, "deadline_week": 8, "who_called": "the Buffalo GM", "mood": "CLOSE",
         "stakes": "a division race", "relationship": "same conference"}
MOVE = {"action": "COUNTER", "posture": "HOLD", "gets": ["Julius Hobbs"],
        "gives": ["a 2037 fourth-round pick"]}
HISTORY = [
    {"team": "ATL", "action": "OFFER", "message": "Start with the kid and a pick and we can talk."},
    {"team": "BUF", "action": "COUNTER", "message": "The pick's too rich for me this early."},
    {"team": "ATL", "action": "COUNTER", "message": "Then meet me in the middle and we'll shake."},
]
CLEAN = "Hobbs is a problem off the edge. Send him over and let him hunt."
# The pair's memory as gm_negotiation.gm_message renders it (counterpart_memory.history_block).
MEMORY = ("WHAT YOU TOLD HIM BEFORE (your history with him; use it only if it fits)\n"
          "- Week 4: you sent Marcus Hale for a 2037 fourth; it went through.")


def answer(text):
    return json.dumps({"message": text})


def model(*replies, seen=None):
    """A fake llm answering the given replies in order; records the prompts it saw."""
    calls = list(replies)

    def llm(prompt):
        if seen is not None:
            seen.append(prompt)
        return calls.pop(0) if calls else answer(CLEAN)

    return llm


# ------------------------------------------------------------------ style ----
def test_a_clean_line_passes():
    ok, why = gw.check_style(CLEAN, [])
    assert ok and why is None


def test_banned_filler_fails():
    ok, why = gw.check_style("We care about efficiency above all.", [])
    assert not ok and "efficiency" in why


def test_every_banned_phrase_is_caught():
    for phrase in ("asset value", "framework", "process", "leverage", "value proposition",
                   "market efficiency", "floor-raising"):
        ok, _ = gw.check_style(f"That is our {phrase} this week.", [])
        assert not ok, phrase


def test_a_repeated_five_word_run_fails():
    prior = ["I watched every snap he took last season and he is a problem."]
    ok, why = gw.check_style("Look, I watched every snap he took. He can play.", prior)
    assert not ok and "repeats" in why


def test_a_sixty_word_line_fails():
    text = " ".join(["word"] * 60)
    ok, why = gw.check_style(text, [])
    assert not ok and "45" in why


def test_more_than_one_ellipsis_fails():
    ok, why = gw.check_style("Well... look... we can talk about it.", [])
    assert not ok and "ellipsis" in why


def test_one_ellipsis_is_allowed():
    ok, _ = gw.check_style("Look... I can move on the pick.", [])
    assert ok


def test_restating_a_previous_line_verbatim_fails():
    ok, why = gw.check_style("Send him over.", ["Send him over."])
    assert not ok and "verbatim" in why


def test_prior_history_dicts_are_read_by_message():
    prior = [{"team": "BUF", "message": "I watched every snap he took last season and he is a problem."}]
    ok, _ = gw.check_style("Look, I watched every snap he took. He can play.", prior)
    assert not ok


def test_a_repeated_run_against_a_template_line_is_allowed():
    prior = [{"team": "BUF", "source": "TEMPLATE",
              "message": "I watched every snap he took last season and he is a problem."}]
    ok, _ = gw.check_style("Look, I watched every snap he took. He can play.", prior)
    assert ok


def test_a_repeated_run_against_a_model_line_still_fails():
    prior = [{"team": "BUF", "source": "LLM",
              "message": "I watched every snap he took last season and he is a problem."}]
    ok, why = gw.check_style("Look, I watched every snap he took. He can play.", prior)
    assert not ok and "repeats" in why


def test_a_speaker_may_repeat_his_own_tic():
    prior = [{"team": "ATL", "source": "LLM",
              "message": "I watched every snap he took last season and he is a problem."}]
    ok, _ = gw.check_style("Look, I watched every snap he took. He can play.", prior, speaker="ATL")
    assert ok


def test_a_repeated_run_at_the_other_gm_still_fails_when_the_speaker_is_known():
    prior = [{"team": "BUF", "source": "LLM",
              "message": "I watched every snap he took last season and he is a problem."}]
    ok, why = gw.check_style("Look, I watched every snap he took. He can play.", prior, speaker="ATL")
    assert not ok and "repeats" in why


def test_a_repeated_run_against_jr_note_is_allowed():
    prior = [{"source": "USER", "message": "I watched every snap he took last season and he is a problem."}]
    ok, _ = gw.check_style("Look, I watched every snap he took. He can play.", prior, speaker="ATL")
    assert ok


# ------------------------------------------------------------------ write ----
def test_a_good_line_is_kept_and_the_prompt_carries_the_inputs():
    seen = []
    text, src = gw.write_line(model(answer(CLEAN), seen=seen), card_text=CARD, sheet=SHEET, history=HISTORY,
                               move=MOVE, scene=SCENE, fallback="TEMPLATE LINE")
    assert (text, src) == (CLEAN, "LLM")
    prompt = seen[0]
    assert CARD in prompt                                                     # the rendered card
    assert "week 5" in prompt and "the deadline is week 8" in prompt          # the scene
    assert "the Buffalo GM" in prompt and "a division race" in prompt
    assert "COUNTER" in prompt and "Julius Hobbs" in prompt and "2037 fourth" in prompt   # the fixed move
    assert "FACT SHEET" in prompt and "Julius Hobbs" in prompt                # the sheet JSON
    for h in HISTORY[-3:]:
        assert h["message"] in prompt                                         # the last three lines verbatim
    assert "efficiency" in prompt and "ellipsis" in prompt                     # the style rules


def test_the_prompt_carries_the_spoken_rule_after_the_card_and_before_the_scene():
    """The GM names people by first name and says picks out loud: the rule rides in the prompt itself."""
    from engines.spoken import SPOKEN_RULE
    prompt = gw._line_prompt(CARD, SHEET, HISTORY, MOVE, SCENE, 45)
    assert SPOKEN_RULE in prompt
    assert prompt.index(CARD) < prompt.index(SPOKEN_RULE) < prompt.index("SCENE:")
    assert "JR" not in SPOKEN_RULE


def test_the_style_check_is_unchanged_by_the_spoken_rule():
    """The rule is prompt text only: a banned word and a repeated five-word run are still rejected."""
    assert not gw.check_style("We care about efficiency above all.", [])[0]
    ok, why = gw.check_style("Look, I watched every snap he took. He can play.",
                             ["I watched every snap he took last season and he is a problem."])
    assert not ok and "repeats" in why


def test_the_prompt_carries_the_memory_block_between_the_card_and_the_scene():
    """COUNTERPART_MEMORY_PLAN §2.2: what he told him before is its own section, ahead of the scene."""
    from engines.spoken import SPOKEN_RULE
    prompt = gw._line_prompt(CARD, SHEET, HISTORY, MOVE, SCENE, 45, memory=MEMORY)
    assert MEMORY in prompt
    assert prompt.index(CARD) < prompt.index(SPOKEN_RULE) < prompt.index("WHAT YOU TOLD HIM BEFORE")
    assert prompt.index("WHAT YOU TOLD HIM BEFORE") < prompt.index("SCENE:")
    # the rest of the prompt is still the one it was
    assert "FACT SHEET (JSON; the only facts you may state):" in prompt
    assert HISTORY[-1]["message"] in prompt


def test_without_a_memory_block_the_prompt_has_no_memory_section():
    prompt = gw._line_prompt(CARD, SHEET, HISTORY, MOVE, SCENE, 45)
    assert "WHAT YOU TOLD HIM BEFORE" not in prompt
    assert prompt == gw._line_prompt(CARD, SHEET, HISTORY, MOVE, SCENE, 45, memory="")


def test_the_writer_sends_the_memory_block_to_the_model():
    seen = []
    text, src = gw.write_line(model(answer(CLEAN), seen=seen), card_text=CARD, sheet=SHEET, history=HISTORY,
                              move=MOVE, scene=SCENE, fallback="TEMPLATE LINE", memory=MEMORY)
    assert (text, src) == (CLEAN, "LLM")
    assert MEMORY in seen[0] and "SCENE:" in seen[0]


def test_the_style_check_is_unaffected_by_a_memory_block():
    """The block is prompt text only: a banned phrase is still rejected with a memory section in play."""
    assert not gw.check_style("We care about efficiency above all.", [])[0]
    assert gw.check_style(CLEAN, [])[0]


def test_the_retry_prompt_carries_the_reason():
    seen = []
    bad = answer("Our efficiency is why this works for us.")
    text, src = gw.write_line(model(bad, answer(CLEAN), seen=seen), card_text=CARD, sheet=SHEET,
                              history=HISTORY, move=MOVE, scene=SCENE, fallback="TEMPLATE LINE")
    assert (text, src) == (CLEAN, "LLM")
    assert len(seen) == 2
    assert "rejected" in seen[1] and "efficiency" in seen[1]


def test_a_second_failure_returns_the_fallback():
    seen = []
    bad = answer("Our efficiency is why this works for us.")
    text, src = gw.write_line(model(bad, bad, seen=seen), card_text=CARD, sheet=SHEET, history=HISTORY,
                              move=MOVE, scene=SCENE, fallback="TEMPLATE LINE")
    assert (text, src) == ("TEMPLATE LINE", "TEMPLATE")
    assert len(seen) == 2


def test_an_invented_fact_retries_then_falls_back():
    seen = []
    bad = answer("Give me 99 firsts and he is yours.")                         # a number not on the sheet
    text, src = gw.write_line(model(bad, bad, seen=seen), card_text=CARD, sheet=SHEET, history=HISTORY,
                              move=MOVE, scene=SCENE, fallback="TEMPLATE LINE")
    assert (text, src) == ("TEMPLATE LINE", "TEMPLATE")
    assert "rejected" in seen[1] and "sheet" in seen[1]


def test_no_llm_returns_the_fallback_immediately():
    assert gw.write_line(None, card_text=CARD, sheet=SHEET, history=HISTORY, move=MOVE, scene=SCENE,
                         fallback="TEMPLATE LINE") == ("TEMPLATE LINE", "TEMPLATE")


def test_timeout_reaches_call_with_timeout(monkeypatch):
    seen = {}

    def fake_timeout(llm, prompt, seconds):
        seen.update(seconds=seconds, prompt=prompt)
        return answer(CLEAN)

    from engines import gm_talks as gt
    monkeypatch.setattr(gt, "call_with_timeout", fake_timeout)
    text, src = gw.write_line(object(), card_text=CARD, sheet=SHEET, history=HISTORY, move=MOVE,
                              scene=SCENE, fallback="TEMPLATE LINE", timeout=8)
    assert (text, src) == (CLEAN, "LLM")
    assert 7.5 < seen["seconds"] <= 8 and "FACT SHEET" in seen["prompt"]


def test_an_unreadable_answer_falls_back():
    text, src = gw.write_line(model("no json here", "still not json"), card_text=CARD, sheet=SHEET,
                              history=HISTORY, move=MOVE, scene=SCENE, fallback="TEMPLATE LINE")
    assert (text, src) == ("TEMPLATE LINE", "TEMPLATE")


def test_the_module_does_not_import_gm_voices_or_gm_talks_at_import_time():
    import subprocess
    import sys
    code = ("import engines.gm_writer, sys; "
            "bad = [m for m in ('engines.gm_voices', 'engines.gm_talks') if m in sys.modules]; "
            "raise SystemExit(1 if bad else 0)")
    assert subprocess.run([sys.executable, "-c", code], cwd=str(__import__("pathlib").Path(__file__).parents[1])).returncode == 0


def test_a_short_earlier_line_does_not_reject_a_later_one_by_its_letters():
    """The old check compared raw strings, so "No." rejected "I know what..." and "JR: no" rejected "JR, no chance...".
    """
    assert gw.check_style("I know what he is about.", ["No."])[0]
    assert gw.check_style("JR, no chance we move him.", ["JR: no"])[0]
    # a real verbatim restatement is still caught
    long_line = "I watched every snap he took last season and he is a real problem"
    assert not gw.check_style(long_line, [long_line])[0]


def test_a_timed_out_call_is_not_retried():
    """A timed-out call already spent the budget and is still running; the retry doubled the wall time and the bill."""
    calls = []

    def llm(prompt):
        calls.append(prompt)
        return None                                  # a timeout

    text, source = gw.write_line(llm, card_text="card", sheet={}, history=[], move={"action": "COUNTER"},
                                 scene={}, fallback="fallback line", timeout=1.0)
    assert (text, source) == ("fallback line", "TEMPLATE")
    assert len(calls) == 1


def test_the_gm_line_may_not_end_where_i_am_at():
    """JR 2026-11-13 / D24: the template card's old tic and widened ending phrases are banned with ' or ’."""
    banned = [
        "That is where I am at.",
        "That's where I'm at.",
        "That\u2019s where I\u2019m at.",
        "That's where we're at.",
        "That\u2019s where we\u2019re at.",
        "That is where we are at.",
        "Here's where I'm at.",
        "Here\u2019s where I\u2019m at.",
        "Here is where I am at.",
        "That's where I stand.",
        "That\u2019s where I stand.",
        "That is where I stand.",
    ]
    for line in banned:
        ok, _ = gw.check_style(line, [])
        assert ok is False, line
    assert gw.check_style("Here's where we'd get it done.", [])[0] is True
    assert gw.check_style("Put a real number on the table or we are done.", [])[0] is True


def test_the_ending_ban_catches_the_no_apostrophe_spellings_too():
    """JR 2026-11-17 (M-1828, audit-c1 INFO-3): "thats where im at" is the same phrase as "that's where I'm at"."""
    for line in (
        "thats where im at.",
        "That is where im at.",                # no apostrophe, same words
        "Thats where we are at.",
        "That's  where  I'm  at.",              # doubled spaces
        "heres where im at.",
        "Thats where i stand.",
    ):
        ok, why = gw.check_style(line, [])
        assert ok is False and "banned phrase" in why, (line, ok, why)
    # and the phrase alone, mid-line, wherever it appears
    ok, _ = gw.check_style("I have said it before and thats where im at with this team.", [])
    assert ok is False
    # a look-alike that is not the phrase still passes
    assert gw.check_style("That is where the ball was.", [])[0] is True


def test_write_line_rejects_curly_apostrophe_banned_ending():
    seen = []
    text, src = gw.write_line(
        model(answer("That\u2019s where I\u2019m at."), answer("Here\u2019s where I\u2019m at."), seen=seen),
        card_text=CARD, sheet=SHEET, history=HISTORY, move=MOVE, scene=SCENE, fallback="TEMPLATE LINE",
    )
    assert (text, src) == ("TEMPLATE LINE", "TEMPLATE")
    assert len(seen) == 2 and "style" in seen[1]



# ------------------------------------------------------------------------------------- T-17 (M-5374) ---

def _fallback_events(out):
    return [json.loads(line[len("[fallback] "):]) for line in out.splitlines()
            if line.startswith("[fallback] ")]


def test_fallback_telemetry_marks_a_gm_opening_placeholder(capsys):
    from engines import fallback_telemetry
    fallback_telemetry.reset()
    opening = "Terry Fontenot: I'm listening. What did you have in mind?"
    text, src = gw.write_line(None, card_text=CARD, sheet=SHEET, history=[], move=MOVE, scene=SCENE,
                              fallback=opening, timeout=10.0)
    assert (text, src) == (opening, "TEMPLATE")
    event = _fallback_events(capsys.readouterr().out)[0]
    assert event["site"] == "gm_writer" and event["reason"] == "no model"
    assert event["placeholder_opening"] is True and event["model_attempted"] is False
    assert event["budget_s"] == 10.0


def test_fallback_telemetry_distinguishes_a_later_template_line(capsys):
    from engines import fallback_telemetry
    fallback_telemetry.reset()
    text, src = gw.write_line(None, card_text=CARD, sheet=SHEET, history=HISTORY, move=MOVE, scene=SCENE,
                              fallback="TEMPLATE LINE")
    assert (text, src) == ("TEMPLATE LINE", "TEMPLATE")
    event = _fallback_events(capsys.readouterr().out)[0]
    assert event["placeholder_opening"] is False


def test_timeout_records_the_fallback_event_without_a_retry(capsys):
    from engines import fallback_telemetry
    fallback_telemetry.reset()

    def llm(prompt):
        return None

    text, src = gw.write_line(llm, card_text=CARD, sheet=SHEET, history=HISTORY, move=MOVE, scene=SCENE,
                              fallback="TEMPLATE LINE", timeout=1.0)
    assert (text, src) == ("TEMPLATE LINE", "TEMPLATE")
    event = _fallback_events(capsys.readouterr().out)[0]
    assert event["site"] == "gm_writer" and event["reason"] == "the model timed out"
    assert event["retries"] == 0 and event["model_attempted"] is True


def test_two_style_rejections_record_one_retry(capsys):
    from engines import fallback_telemetry
    fallback_telemetry.reset()
    bad = answer("Our efficiency is why this works for us.")
    text, src = gw.write_line(model(bad, bad), card_text=CARD, sheet=SHEET, history=HISTORY, move=MOVE,
                              scene=SCENE, fallback="TEMPLATE LINE")
    assert (text, src) == ("TEMPLATE LINE", "TEMPLATE")
    event = _fallback_events(capsys.readouterr().out)[0]
    assert event["retries"] == 1 and "style" in event["reason"]


# ------------------------------------------------------------------------------------- M-5473 (T-17 fix) ---

class _FakeClock:
    def __init__(self, start=100.0):
        self.t = start

    def monotonic(self):
        return self.t

    def advance(self, seconds):
        self.t += seconds


def _fake_clock(monkeypatch):
    import types
    clock = _FakeClock()
    monkeypatch.setattr(gw, "time", types.SimpleNamespace(monotonic=clock.monotonic))
    return clock


def test_budgeted_gm_line_shares_one_deadline_on_the_probe(monkeypatch, capsys):
    """M-5473 MED: the 100 ms probe (a 75 ms empty JSON reply) makes one attempt, not a second full timeout."""
    from engines import fallback_telemetry, gm_talks as gt
    fallback_telemetry.reset()
    clock = _fake_clock(monkeypatch)
    calls = []

    def fake_timeout(llm, prompt, seconds):
        calls.append(seconds)
        clock.advance(0.075)
        return "{}"

    monkeypatch.setattr(gt, "call_with_timeout", fake_timeout)
    text, src = gw.write_line(object(), card_text=CARD, sheet=SHEET, history=HISTORY, move=MOVE,
                              scene=SCENE, fallback="TEMPLATE LINE", timeout=0.1)
    assert (text, src) == ("TEMPLATE LINE", "TEMPLATE") and text
    assert len(calls) == 1 and abs(calls[0] - 0.1) < 1e-9
    event = _fallback_events(capsys.readouterr().out)[0]
    assert event["site"] == "gm_writer" and event["retries"] == 0
    assert event["reason"] == "empty or unreadable answer"
    assert event["elapsed_s"] == 0.075 and event["budget_s"] == 0.1


def test_budgeted_gm_line_retry_uses_only_the_remaining_time(monkeypatch, capsys):
    from engines import fallback_telemetry, gm_talks as gt
    fallback_telemetry.reset()
    clock = _fake_clock(monkeypatch)
    calls = []
    bad = answer("Our efficiency is why this works for us.")

    def fake_timeout(llm, prompt, seconds):
        calls.append((seconds, prompt))
        clock.advance(2.0)
        return bad if len(calls) == 1 else answer(CLEAN)

    monkeypatch.setattr(gt, "call_with_timeout", fake_timeout)
    text, src = gw.write_line(object(), card_text=CARD, sheet=SHEET, history=HISTORY, move=MOVE,
                              scene=SCENE, fallback="TEMPLATE LINE", timeout=10.0)
    assert (text, src) == (CLEAN, "LLM")
    assert [call[0] for call in calls] == [10.0, 8.0]       # the second call gets the remainder only
    assert "rejected" in calls[1][1] and "style" in calls[1][1]
    assert _fallback_events(capsys.readouterr().out) == []


def test_budgeted_gm_line_records_actual_retry_count_and_never_passes_zero(monkeypatch, capsys):
    from engines import fallback_telemetry, gm_talks as gt
    fallback_telemetry.reset()
    clock = _fake_clock(monkeypatch)
    calls = []
    bad = answer("Our efficiency is why this works for us.")

    def fake_timeout(llm, prompt, seconds):
        calls.append(seconds)
        clock.advance(2.0)
        return bad

    monkeypatch.setattr(gt, "call_with_timeout", fake_timeout)
    text, src = gw.write_line(object(), card_text=CARD, sheet=SHEET, history=HISTORY, move=MOVE,
                              scene=SCENE, fallback="TEMPLATE LINE", timeout=10.0)
    assert (text, src) == ("TEMPLATE LINE", "TEMPLATE")
    assert calls == [10.0, 8.0]                              # never zero or negative
    event = _fallback_events(capsys.readouterr().out)[0]
    assert event["retries"] == 1 and "style" in event["reason"]
    assert event["elapsed_s"] == 4.0
    assert len(fallback_telemetry.snapshot()) == 1

    # a spent budget makes no call at all and never falls through to the unbounded path
    fallback_telemetry.reset()
    calls.clear()
    clock.t = 100.0
    text, src = gw.write_line(object(), card_text=CARD, sheet=SHEET, history=HISTORY, move=MOVE,
                              scene=SCENE, fallback="TEMPLATE LINE", timeout=0)
    assert (text, src) == ("TEMPLATE LINE", "TEMPLATE") and calls == []
    event = _fallback_events(capsys.readouterr().out)[0]
    assert event["reason"] == "budget spent" and event["retries"] == 0
