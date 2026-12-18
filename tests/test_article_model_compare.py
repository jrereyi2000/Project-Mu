"""The article comparison tool (tools/article_model_compare.py). Offline: no DB, no network.

Run: pytest -m "not integration" tests/test_article_model_compare.py
"""
import json
import os
from unittest import mock

import pytest

from tools import article_model_compare as compare


# ---------------------------------------------------------------- pure helpers

def test_cost_uses_uncached_cached_and_thinking_tokens():
    calls = [{"input_tokens": 1_000_000, "cached_tokens": 500_000,
              "output_tokens": 100_000, "thinking_tokens": 100_000}]
    # glm-5.3-flash Go list price: 0.5M uncached * 0.15 + 0.5M cached * 0.03 + 0.2M out * 0.50
    assert compare.cost_usd("glm-5.3-flash", calls) == pytest.approx(0.075 + 0.015 + 0.10)
    assert compare.cost_usd("not-a-priced-model", calls) is None
    assert compare.cost_usd("glm-5.3-flash", []) is None
    assert not any("gemini" in model.lower() for model in compare.PRICES)


def test_token_totals_sums_every_row():
    rows = [{"input_tokens": 10, "cached_tokens": 4, "output_tokens": 3, "thinking_tokens": 2},
            {"input_tokens": 5, "cached_tokens": 0, "output_tokens": 1, "thinking_tokens": 0}]
    assert compare.token_totals(rows) == {"input_tokens": 15, "cached_tokens": 4,
                                          "output_tokens": 4, "thinking_tokens": 2, "calls": 2}


def test_grounding_flags_only_numbers_absent_from_the_trace():
    result = {
        "text": "He threw for 4,812 yards. The team finished 16-0 in 2036.",
        "evidence": "record: 16-0, season 2036, yards 4,199",
    }
    flags = compare.grounding_flags(result)
    numbers = {n for flag in flags for n in flag["numbers"]}
    assert "4812" in numbers
    assert "16" not in numbers and "2036" not in numbers


def test_allowance_guard_refuses_a_window_already_over():
    payload = {"windows": {"five_hour": {"percent": 55}, "monthly": {"percent": 3}}}
    assert "5-hour" in compare.allowance_guard("muse-spark-1.3-contributor", payload)
    payload = {"windows": {"five_hour": {"percent": 10}, "monthly": {"percent": 40}}}
    assert "month" in compare.allowance_guard("muse-spark-1.3-contributor", payload)
    payload = {"windows": {"five_hour": {"percent": 10}, "monthly": {"percent": 4}}}
    assert compare.allowance_guard("muse-spark-1.3-contributor", payload) is None
    # A retired Gemini id is not a Go model, so no Go allowance guard applies (client_for refuses it).
    assert compare.allowance_guard("gemini-3.8-flash", {"windows": {"five_hour": {"percent": 99}}}) is None


def test_client_for_is_go_only_and_refuses_gemini_without_building_a_client():
    from newsroom.tool_loop import go_transport

    with mock.patch.object(go_transport, "go_client") as go_client:
        client, error = compare.client_for("gemini-3.8-flash")
    assert client is None and "retired" in error.lower()
    go_client.assert_not_called()

    with mock.patch.object(go_transport, "go_client", return_value="go-client") as go_client:
        client, error = compare.client_for("glm-5.3-flash")
    assert client == "go-client" and error is None
    go_client.assert_called_once_with(label="article_model_compare")


def test_default_models_are_go_ids():
    assert compare.DEFAULT_MODELS == ["muse-spark-1.3-contributor", "glm-5.3-flash"]
    assert all(compare.is_go_model(m) and "gemini" not in m.lower() for m in compare.DEFAULT_MODELS)


# ---------------------------------------------------------------- artifacts

def _records():
    return [
        {"slot": "Hero Slot", "model": "glm-5.3-flash", "repeat": 0, "article_type_id": "MACRO_SLATE_RECAP",
         "handle": "TESTER", "display_name": "Tester", "desk": "national", "seconds": 1.0,
         "text": "# A\n\nA body with 4,812 yards.", "words": 8, "failure_reason": None, "rewrites": [],
         "tool_calls": [], "tool_call_count": 0, "usage_calls": [], "tokens": compare.token_totals([]),
         "cost_usd": 0.1, "evidence": "yards 4,199"},
        {"slot": "Hero Slot", "model": "muse-spark-1.3-contributor", "repeat": 0, "article_type_id": "MACRO_SLATE_RECAP",
         "handle": "TESTER", "display_name": "Tester", "desk": "national", "seconds": 2.0,
         "text": "# B\n\nB body.", "words": 5, "failure_reason": None, "rewrites": [],
         "tool_calls": [], "tool_call_count": 0, "usage_calls": [], "tokens": compare.token_totals([]),
         "cost_usd": 0.01, "evidence": ""},
    ]


def test_blind_read_strips_names_and_writes_a_matching_answer_key(tmp_path):
    jobs = [{"slot": "Hero Slot", "article_type_name": "Slate Recap", "handle": "TESTER", "desk": "national",
             "desk_note": None, "archetype": "TESTER"}]
    models = ["glm-5.3-flash", "muse-spark-1.3-contributor"]
    path = tmp_path / "blind.md"
    compare.blind_read(_records(), jobs, models, 2036, 18, str(path))
    text = path.read_text()
    before_key = text.split("## Answer key")[0]
    assert "glm-5.3-flash" not in before_key and "muse-spark-1.3-contributor" not in before_key
    assert "Answer key" in text
    key_line = [line for line in text.splitlines() if line.startswith("- Hero Slot:")][0]
    for label, model in zip("AB", models):
        assert model in key_line
    assert text.count("### A") == 1 and text.count("### B") == 1


def test_factual_and_grounding_sheets(tmp_path):
    compare.write_factual(_records(), str(tmp_path))
    rows = (tmp_path / "factual_review.csv").read_text().splitlines()
    assert rows[0].startswith("sample,paragraph,text")
    assert any("A body with 4,812 yards." in row for row in rows)

    compare.write_grounding(_records(), str(tmp_path))
    grounded = (tmp_path / "grounding.csv").read_text()
    assert "4,812" in grounded


# ---------------------------------------------------------------- judge

def test_judge_scores_a_pair_both_orders_and_flags_order_dependence(tmp_path):
    answers = [
        {"winner": "a", "a": {}, "b": {}},   # first order: model a wins
        {"winner": "b", "a": {}, "b": {}},   # swapped order: model a wins again (its "b")
        {"winner": "a", "a": {}, "b": {}},   # different pair, first order
        {"winner": "a", "a": {}, "b": {}},   # swapped order: model a wins again (its "a" is now b)
    ]
    jobs = [{"slot": "Hero Slot", "article_type_name": "Slate Recap", "handle": "TESTER",
             "desk": "national", "desk_note": None, "archetype": "TESTER"}]
    with mock.patch.object(compare, "client_for", return_value=(object(), None)), \
         mock.patch.object(compare, "_judge_call", side_effect=answers):
        payload = compare.judge_pairs(_records(), jobs, ["glm-5.3-flash", "muse-spark-1.3-contributor"],
                                      "glm-5.3", str(tmp_path))
    assert payload["scoreboard"]["glm-5.3-flash"]["wins"] == 1
    assert payload["scoreboard"]["muse-spark-1.3-contributor"]["losses"] == 1
    assert (tmp_path / "judge.json").exists() and (tmp_path / "judge.md").exists()


def test_judge_reports_a_split_verdict_as_order_dependent(tmp_path):
    answers = [{"winner": "a", "a": {}, "b": {}}, {"winner": "a", "a": {}, "b": {}}]
    jobs = [{"slot": "Hero Slot", "article_type_name": "Slate Recap", "handle": "TESTER",
             "desk": "national", "desk_note": None, "archetype": "TESTER"}]
    with mock.patch.object(compare, "client_for", return_value=(object(), None)), \
         mock.patch.object(compare, "_judge_call", side_effect=answers):
        payload = compare.judge_pairs(_records(), jobs, ["glm-5.3-flash", "muse-spark-1.3-contributor"],
                                      "glm-5.3", str(tmp_path))
    assert payload["pairs"][0]["verdict"] == "order-dependent"
    assert payload["scoreboard"]["glm-5.3-flash"]["order_dependent"] == 1


# ---------------------------------------------------------------- main

def test_dry_run_writes_prompts_and_makes_no_model_call(tmp_path):
    job = {"slot": "Hero Slot", "article_type_id": "MACRO_SLATE_RECAP", "article_type_name": "Slate Recap",
           "display_name": "Tester", "handle": "TESTER", "archetype": "TESTER", "team_id": 1,
           "desk": "national", "desk_note": None, "system_instruction": "sys", "task_instruction": "task"}
    with mock.patch("tools.llm_compare.use_database_read_only"), \
         mock.patch("newsroom.swarm_dispatcher.SwarmDispatcher", return_value=mock.MagicMock()), \
         mock.patch.object(compare, "plan_jobs", return_value=[job]), \
         mock.patch.object(compare, "client_for") as client_for:
        code = compare.main(["--season", "2036", "--week", "18", "--dry-run", "--out", str(tmp_path)])
    assert code == 0
    client_for.assert_not_called()
    data = json.loads((tmp_path / "prompts.json").read_text())
    assert data["jobs"][0]["task_instruction"] == "task"
    assert data["models"] == compare.DEFAULT_MODELS


def test_main_skips_a_model_when_the_go_window_is_full(tmp_path):
    job = {"slot": "Hero Slot", "article_type_id": "MACRO_SLATE_RECAP", "article_type_name": "Slate Recap",
           "display_name": "Tester", "handle": "TESTER", "archetype": "TESTER", "team_id": 1,
           "desk": "national", "desk_note": None, "system_instruction": "sys", "task_instruction": "task"}
    full = {"windows": {"five_hour": {"percent": 60}, "monthly": {"percent": 5}}}
    with mock.patch("tools.llm_compare.use_database_read_only"), \
         mock.patch("newsroom.swarm_dispatcher.SwarmDispatcher", return_value=mock.MagicMock()), \
         mock.patch.object(compare, "plan_jobs", return_value=[job]), \
         mock.patch.object(compare, "go_allowance", return_value=full), \
         mock.patch.object(compare, "client_for") as client_for:
        code = compare.main(["--season", "2036", "--week", "18", "--models", "muse-spark-1.3-contributor",
                             "--no-judge", "--out", str(tmp_path)])
    assert code == 0
    client_for.assert_not_called()                    # refused before any client is built
    assert json.loads((tmp_path / "results.json").read_text()) == []


def test_a_killed_run_resumes_without_repeating_finished_articles(tmp_path):
    job = {"slot": "Hero Slot", "article_type_id": "MACRO_SLATE_RECAP", "article_type_name": "Slate Recap",
           "display_name": "Tester", "handle": "TESTER", "archetype": "TESTER", "team_id": 1,
           "desk": "national", "desk_note": None, "system_instruction": "sys", "task_instruction": "task"}
    finished = {"slot": "Hero Slot", "model": "muse-spark-1.3-contributor", "repeat": 0,
                "article_type_id": "MACRO_SLATE_RECAP", "handle": "TESTER", "display_name": "Tester",
                "desk": "national", "seconds": 1.0, "text": "done already", "words": 2,
                "failure_reason": None, "rewrites": [], "tool_calls": [], "tool_call_count": 0,
                "usage_calls": [], "tokens": compare.token_totals([]), "cost_usd": 0.0, "evidence": ""}
    (tmp_path / "results.jsonl").write_text(json.dumps(finished) + "\n")
    with mock.patch("tools.llm_compare.use_database_read_only"), \
         mock.patch("newsroom.swarm_dispatcher.SwarmDispatcher", return_value=mock.MagicMock()), \
         mock.patch.object(compare, "plan_jobs", return_value=[job]), \
         mock.patch.object(compare, "go_allowance", return_value={"windows": {"five_hour": {"percent": 5},
                                                                             "monthly": {"percent": 2}}}), \
         mock.patch.object(compare, "client_for") as client_for:
        code = compare.main(["--season", "2036", "--week", "18", "--models", "muse-spark-1.3-contributor",
                             "--no-judge", "--out", str(tmp_path)])
    assert code == 0
    client_for.assert_not_called()                   # nothing left to run
    assert json.loads((tmp_path / "results.json").read_text())[0]["text"] == "done already"


def test_parse_verdict_tolerates_fences_prose_and_thinking_noise():
    fenced = '```json\n{"winner": "b", "a": {}, "b": {}}\n```'
    assert compare._parse_verdict(fenced)["winner"] == "b"
    prose = 'Here is my answer: {"winner": "a"} — because it reads better.'
    assert compare._parse_verdict(prose)["winner"] == "a"
    assert compare._parse_verdict("no json here") is None
    assert compare._parse_verdict('{"score": 4}') is None


def test_clip_words_bounds_a_runaway_article():
    assert compare._clip_words("one two three", 5) == "one two three"
    assert compare._clip_words("one two three four", 2).startswith("one two [")


def test_openai_shaped_row_does_not_double_charge_reasoning():
    from newsroom.tool_loop.openai_loop import extract_openai_usage
    row = extract_openai_usage({"prompt_tokens": 1000, "completion_tokens": 1000,
                                "completion_tokens_details": {"reasoning_tokens": 800}})
    # deepseek-v4.1-flash: 1000 in * 0.15 + 1000 out * 0.60 = $0.00075
    assert compare.cost_usd("deepseek-v4.1-flash", [row]) == pytest.approx(0.00075)
    google_row = {"input_tokens": 1000, "cached_tokens": 0, "output_tokens": 200,
                  "thinking_tokens": 800}
    assert compare.cost_usd("deepseek-v4.1-flash", [google_row]) == pytest.approx(0.00075)
