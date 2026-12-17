"""Template-fallback telemetry (T-17 revisit, M-5374). Pure: captures stdout and counters, no model, no DB."""
import json

import pytest

from engines import fallback_telemetry as ft


@pytest.fixture(autouse=True)
def _clean_counts():
    ft.reset()
    yield
    ft.reset()


def events(out):
    return [json.loads(line[len("[fallback] "):]) for line in out.splitlines()
            if line.startswith("[fallback] ")]


def test_known_canned_gm_openings_are_flagged_with_speaker_prefix():
    for text in (
        "Terry Fontenot: I'm listening. What did you have in mind?",
        "I'm listening. What did you have in mind?",
        "Terry Fontenot: Let's talk.",
        "Let's talk",
    ):
        assert ft.placeholder_opening_text(text), text
        assert ft.is_placeholder_opening(text)


def test_an_ordinary_reply_is_not_a_placeholder_opening():
    assert not ft.placeholder_opening_text("Terry Fontenot: We can do that. Send it over.")
    assert not ft.placeholder_opening_text("")
    # position alone is enough: a first-line template is a visible placeholder opening
    assert ft.is_placeholder_opening("Terry Fontenot: That doesn't work for us.", first_line=True)
    # ... and the canned wording is enough even later in a thread
    assert ft.is_placeholder_opening("Terry Fontenot: I'm listening. What did you have in mind?")
    assert not ft.is_placeholder_opening("Terry Fontenot: That doesn't work for us.", first_line=False)


def test_record_prints_one_json_line_and_counts_it(capsys):
    event = ft.record("inbox_voice", reason="model timed out", kind="GM_TALK", intent="OPEN_TALKS",
                      placeholder_opening=True, model_attempted=True, retries=1, elapsed_s=10.0,
                      budget_s=10.0, extra_key="kept")
    out = capsys.readouterr().out
    lines = [line for line in out.splitlines() if line.startswith("[fallback] ")]
    assert len(lines) == 1
    parsed = json.loads(lines[0][len("[fallback] "):])
    assert parsed == event
    assert parsed["event"] == "template_fallback" and parsed["source"] == "TEMPLATE"
    assert parsed["site"] == "inbox_voice" and parsed["reason"] == "model timed out"
    assert parsed["placeholder_opening"] is True and parsed["model_attempted"] is True
    assert parsed["retries"] == 1 and parsed["budget_s"] == 10.0 and parsed["extra_key"] == "kept"
    snap = ft.snapshot()
    assert snap["inbox_voice"] == {"template": 1, "placeholder_opening": 1, "model_attempted": 1,
                                   "reasons": {"model timed out": 1}}


def test_snapshot_is_a_copy_and_reset_clears(capsys):
    ft.record("gm_writer", reason="no model", placeholder_opening=False, model_attempted=False)
    snap = ft.snapshot()
    snap["gm_writer"]["template"] = 99
    assert ft.snapshot()["gm_writer"]["template"] == 1
    assert ft.snapshot()["gm_writer"]["model_attempted"] == 0
    ft.reset()
    assert ft.snapshot() == {}
    capsys.readouterr()


def test_record_never_raises_into_the_reply_path(capsys, monkeypatch):
    def broken_print(*a, **k):
        raise OSError("closed stdout")
    monkeypatch.setattr("builtins.print", broken_print)
    # still returns the event and updates counters even when stdout is gone
    event = ft.record("press_agents", reason="x", placeholder_opening=True)
    assert event["event"] == "template_fallback"
    assert ft.snapshot()["press_agents"]["placeholder_opening"] == 1


def test_malformed_optional_fields_degrade_safely_and_keep_valid_counters(capsys):
    """M-5473 LOW: malformed retries/budget/elapsed never raise or lose a valid event/counter."""
    event = ft.record("press_agents", reason="x", retries=None, elapsed_s="not-a-number",
                      budget_s=float("nan"), placeholder_opening=True, model_attempted=True)
    assert event["retries"] == 0
    assert "elapsed_s" not in event and "budget_s" not in event
    assert event["placeholder_opening"] is True and event["model_attempted"] is True
    assert ft.snapshot()["press_agents"]["template"] == 1
    lines = [line for line in capsys.readouterr().out.splitlines() if line.startswith("[fallback] ")]
    assert len(lines) == 1
    parsed = json.loads(lines[0][len("[fallback] "):])
    assert parsed["retries"] == 0 and "elapsed_s" not in parsed and "budget_s" not in parsed
    assert parsed["placeholder_opening"] is True and parsed["model_attempted"] is True

    ft.reset()
    event = ft.record("inbox_voice", reason="y", retries="2", elapsed_s="0.5", budget_s=10,
                      placeholder_opening=False, model_attempted=False)
    assert event["retries"] == 2 and event["elapsed_s"] == 0.5 and event["budget_s"] == 10.0
    assert ft.snapshot()["inbox_voice"] == {"template": 1, "placeholder_opening": 0, "model_attempted": 0,
                                            "reasons": {"y": 1}}
    capsys.readouterr()


def test_malformed_fields_with_closed_stdout_still_return_event_and_counters(capsys, monkeypatch):
    def broken_print(*a, **k):
        raise OSError("closed stdout")
    monkeypatch.setattr("builtins.print", broken_print)
    event = ft.record("gm_writer", reason="x", retries=object(), elapsed_s=object(), budget_s="inf")
    assert event["site"] == "gm_writer" and event["retries"] == 0
    assert "elapsed_s" not in event and "budget_s" not in event
    assert ft.snapshot()["gm_writer"]["template"] == 1
