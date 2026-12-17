"""tools/cache_usage_report.py: per-site cache/token/allowance report from existing ledgers.

Fully offline: temp JSONL fixtures and pure row dicts for the llm_usage section.

Run: pytest -m "not integration" tests/test_cache_usage_report.py
"""
import contextlib
import io
import json
from datetime import datetime, timezone
from unittest import mock

import pytest

from tools import cache_usage_report as report


def _ledger(path, rows):
    with open(path, "w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row) + "\n")


def test_summarize_ledger_shows_uncached_cached_output_allowance_and_cache_writes():
    rows = [
        {"at": "2026-11-13T02:00:00Z", "label": "fact_gate", "model": "deepseek-v4.1-flash",
         "input_tokens": 1000, "cached_tokens": 600, "output_tokens": 250,
         "allowance_usd": 0.01, "list_cost_usd": 0.02, "billing_source": "go"},
        {"at": "2026-11-13T02:00:01Z", "label": "fact_gate", "model": "deepseek-v4.1-flash",
         "input_tokens": 500, "cached_tokens": 0, "output_tokens": 50,
         "cache_write_tokens": 75, "allowance_usd": 0.005, "list_cost_usd": 0.01,
         "billing_source": "go"},
        {"at": "2026-11-13T02:00:02Z", "label": "swarm_dispatcher", "model": "glm-5.3-flash",
         "input_tokens": 2000, "cached_tokens": 1800, "output_tokens": 100,
         "allowance_usd": 0.02, "list_cost_usd": 0.02, "billing_source": "go"},
    ]
    doc = report.summarize_ledger(rows)
    gate = doc["sites"]["fact_gate"]
    assert gate["calls"] == 2
    assert gate["input_tokens"] == 1500
    assert gate["cached_input_tokens"] == 600
    assert gate["uncached_input_tokens"] == 900
    assert gate["output_plus_thinking_tokens"] == 300
    assert gate["cache_write_tokens"] == 75
    assert gate["cache_write_reported_calls"] == 1
    assert gate["allowance_usd"] == pytest.approx(0.015)
    assert gate["list_cost_usd"] == pytest.approx(0.03)
    assert gate["cached_share"] == pytest.approx(0.4)
    assert gate["models"] == ["deepseek-v4.1-flash"]
    # The swim lane with no reported cache writes is n/a, not a fabricated 0.
    writer = doc["sites"]["swarm_dispatcher"]
    assert writer["cache_write_tokens"] is None
    assert writer["cache_write_reported_calls"] == 0
    assert writer["uncached_input_tokens"] == 200
    total = doc["total"]
    assert total["calls"] == 3
    assert total["input_tokens"] == 3500
    assert total["uncached_input_tokens"] == 1100
    assert total["cached_input_tokens"] == 2400
    assert total["cache_write_reported_calls"] == 1
    assert total["allowance_usd"] == pytest.approx(0.035)


def test_summarize_llm_usage_adds_thinking_to_output_and_marks_allowance_unavailable():
    rows = [
        {"source": "newsroom", "label": "@A RECAP", "model": "glm-5.3-flash",
         "input_tokens": 1000, "cached_tokens": 700, "output_tokens": 80, "thinking_tokens": 20},
        {"source": "Newsroom", "label": "@B RECAP", "model": "glm-5.3-flash",
         "input_tokens": 500, "cached_tokens": 0, "output_tokens": 50, "thinking_tokens": 0},
        {"source": "newsroom", "label": "@C RECAP", "model": "glm-5.3-flash",
         "input_tokens": 100, "cached_tokens": 0, "output_tokens": 10, "thinking_tokens": 0},
    ]
    doc = report.summarize_llm_usage(rows)
    assert list(doc["sites"]) == ["newsroom", "Newsroom"]           # source is the site key
    newsroom = doc["sites"]["newsroom"]
    assert newsroom["calls"] == 2
    assert newsroom["uncached_input_tokens"] == 400
    assert newsroom["cached_input_tokens"] == 700
    assert newsroom["output_tokens"] == 90
    assert newsroom["thinking_tokens"] == 20
    assert newsroom["output_plus_thinking_tokens"] == 110
    assert newsroom["allowance_usd"] is None
    assert newsroom["cache_write_tokens"] is None
    assert doc["total"]["calls"] == 3
    assert doc["total"]["output_plus_thinking_tokens"] == 160


def test_filter_ledger_rows_uses_since_inclusive_and_until_exclusive():
    rows = [
        {"at": "2026-11-13T02:00:00Z", "label": "a"},
        {"at": "2026-11-14T00:00:00Z", "label": "b"},
        {"at": "2026-11-15T00:00:00Z", "label": "c"},
        {"at": "not-a-time", "label": "bad"},
    ]
    kept = report.filter_ledger_rows(
        rows,
        since=report.parse_bound("2026-11-13T02:00:00Z"),
        until=report.parse_bound("2026-11-15"),
    )
    assert [row["label"] for row in kept] == ["a", "b"]


def test_parse_bound_rejects_unreadable_values():
    with pytest.raises(ValueError, match="unreadable timestamp"):
        report.parse_bound("not a date")
    assert report.parse_bound("2026-11-13").tzinfo == timezone.utc


def test_resolve_dsn_turns_a_bare_name_into_the_local_dsn():
    assert report.resolve_dsn("madden_mu2026") == (
        "host=localhost dbname=madden_mu2026 user=postgres password=postgres")
    dsn = "host=localhost dbname=madden_test user=postgres password=postgres"
    assert report.resolve_dsn(dsn) == dsn
    assert report.resolve_dsn(None) is None


def test_markdown_renders_n_a_for_unreported_cache_writes_and_missing_allowance():
    rows = [{"at": "2026-11-13T02:00:00Z", "label": "fact_gate", "model": "deepseek-v4.1-flash",
             "input_tokens": 1000, "cached_tokens": 0, "output_tokens": 100,
             "allowance_usd": 0.001, "list_cost_usd": 0.001, "billing_source": "go"}]
    doc = report.build_report(rows, [{"source": "press", "label": "press", "model": "glm-5.3-flash",
                                      "input_tokens": 10, "cached_tokens": 0,
                                      "output_tokens": 5, "thinking_tokens": 2}],
                              ledger_path="x.jsonl",
                              generated_at=datetime(2026, 12, 17, tzinfo=timezone.utc))
    text = report.render_markdown(doc)
    assert "## Go allowance ledger" in text
    assert "## `llm_usage` by source (site)" in text
    assert "| fact_gate | 1 | 1,000 | 0 | n/a | 100 | $0.0010 | $0.0010 | 0.0% |" in text
    assert "| press | 1 | 10 | 0 | n/a | 5 | 2 | 7 | n/a | 0.0% |" in text


def test_cli_reads_a_ledger_file_and_emits_json(tmp_path):
    ledger = tmp_path / "go_allowance.jsonl"
    _ledger(ledger, [
        {"at": "2026-11-13T02:00:00Z", "label": "fact_gate", "model": "deepseek-v4.1-flash",
         "input_tokens": 100, "cached_tokens": 50, "output_tokens": 10, "cache_write_tokens": 5,
         "allowance_usd": 0.0001, "list_cost_usd": 0.0002, "billing_source": "go"},
    ])
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = report.main(["--ledger", str(ledger), "--json"])
    assert code == 0
    doc = json.loads(out.getvalue())
    gate = doc["ledger"]["sites"]["fact_gate"]
    assert gate["uncached_input_tokens"] == 50
    assert gate["cached_input_tokens"] == 50
    assert gate["cache_write_tokens"] == 5
    assert gate["output_plus_thinking_tokens"] == 10
    assert doc["llm_usage"] is None


def test_main_reports_a_db_error_but_still_prints_the_ledger(tmp_path, capsys):
    ledger = tmp_path / "go_allowance.jsonl"
    _ledger(ledger, [
        {"at": "2026-11-13T02:00:00Z", "label": "fact_gate", "model": "deepseek-v4.1-flash",
         "input_tokens": 100, "cached_tokens": 0, "output_tokens": 10,
         "allowance_usd": 0.0001, "list_cost_usd": 0.0001, "billing_source": "go"},
    ])
    with mock.patch.object(report, "load_db_rows", side_effect=RuntimeError("db down")):
        code = report.main(["--ledger", str(ledger), "--db", "madden_test", "--json"])
    assert code == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["llm_usage"] == {"error": "RuntimeError: db down"}
    assert doc["ledger"]["entries"] == 1
