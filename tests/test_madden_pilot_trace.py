"""Offline tests for the structured per-run trace (PILOT_AGENTIC_PLAN §2.1 / U1)."""
from __future__ import annotations

import json

from tools.madden_pilot import trace


def _lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def test_trace_event_schema_and_path(tmp_path):
    writer = trace.TraceWriter(tmp_path / "run")
    assert trace.trace_path(tmp_path / "run") == tmp_path / "run" / "trace.jsonl"
    writer.set_step(7)
    event = writer.event("look", screen="HUB_WEEKLY", png="steps/0007.png")
    assert event["v"] == trace.TRACE_VERSION == 1
    assert event["step"] == 7
    assert event["kind"] == "look"
    assert isinstance(event["t"], float) and isinstance(event["mono"], float)
    assert event["data"] == {"screen": "HUB_WEEKLY", "png": "steps/0007.png"}
    rows = _lines(writer.path)
    assert rows == [event]


def test_trace_appends_in_order_and_step_override(tmp_path):
    writer = trace.TraceWriter(tmp_path)
    first = writer.event("run_start", mission="advance")
    second = writer.event("decision", step=12, choice="confirm")
    third = writer.action(tool="confirm", decision="deterministic", expected=["HUB_GAMEDAY"])
    assert [event["step"] for event in (first, second, third)] == [None, 12, None]
    assert third["data"]["decision"] == "deterministic"
    assert third["data"]["expected"] == ["HUB_GAMEDAY"]
    rows = _lines(writer.path)
    assert [row["kind"] for row in rows] == ["run_start", "decision", "action"]
    assert all(row["v"] == 1 for row in rows)


def test_trace_kinds_cover_plan(tmp_path):
    writer = trace.TraceWriter(tmp_path)
    for kind in trace.TRACE_KINDS:
        assert writer.event(kind)["kind"] == kind


def test_trace_write_failure_never_raises(tmp_path):
    blocker = tmp_path / "not_a_dir"
    blocker.write_text("x", encoding="utf-8")
    writer = trace.TraceWriter(blocker / "run")
    event = writer.event("look", screen="UNKNOWN")
    assert event["kind"] == "look"
    assert writer.failed is True
    assert writer.failure and "Error" in writer.failure
    # Subsequent events still return dicts and do not raise.
    again = writer.event("decision", choice="handback")
    assert again["kind"] == "decision"


def test_trace_makes_values_json_safe_and_redacts_secrets(tmp_path):
    from dataclasses import dataclass
    from pathlib import Path

    @dataclass
    class Sample:
        screen: str
        confidence: float

    writer = trace.TraceWriter(tmp_path)
    event = writer.event("observation", path=Path("/tmp/frame.png"), sample=Sample("HUB", 0.9),
                         api_key="sk-secret", token="abc", authorization="Bearer x",
                         nested={"password": "p", "input_tokens": 12},
                         bad_float=float("nan"), raw=b"bytes")
    text = writer.path.read_text(encoding="utf-8")
    assert "sk-secret" not in text
    assert "Bearer x" not in text
    assert '"p"' not in text
    data = event["data"]
    assert data["api_key"] == "[redacted]"
    assert data["token"] == "[redacted]"
    assert data["nested"]["password"] == "[redacted]"
    assert data["nested"]["input_tokens"] == 12          # token *count* is not a credential
    assert data["path"] == "/tmp/frame.png"
    assert data["sample"] == {"screen": "HUB", "confidence": 0.9}
    assert data["raw"] == "bytes"
    json.loads(text)


def test_trace_model_call_records_cost_fields(tmp_path):
    writer = trace.TraceWriter(tmp_path)
    local = writer.model_call(provider="ollama", model="ollama:qwen3.5:4b",
                              prompt_id="p1", seconds=1.5, input_tokens=100,
                              output_tokens=20, frame_id="run:1:abcd", crop=["header"])
    assert local["data"]["cost_usd"] == 0.0
    assert local["data"]["provider"] == "ollama"
    assert local["data"]["frame_id"] == "run:1:abcd"
    assert local["data"]["crop"] == ["header"]
    cloud = writer.model_call(provider="deepseek", model="deepseek:deepseek-flash",
                              prompt_id="p1", seconds=2.0, input_tokens=2000,
                              output_tokens=200)
    assert cloud["data"]["cost_usd"] == round((2000 * 0.15 + 200 * 0.60) / 1_000_000, 8)
    unknown = writer.model_call(provider="openai", model="openai:x", prompt_id="p1",
                                seconds=1.0, input_tokens=100, output_tokens=10)
    assert unknown["data"]["cost_usd"] is None
    assert trace.estimate_cost_usd("ollama", None, None) == 0.0


def test_trace_timing_helper(tmp_path):
    writer = trace.TraceWriter(tmp_path)
    event = writer.timing("look", {"capture": 70.1, "ocr": 124.0}, screen="HUB_WEEKLY")
    assert event["data"]["timing_ms"] == {"capture": 70.1, "ocr": 124.0}
    assert event["data"]["screen"] == "HUB_WEEKLY"
