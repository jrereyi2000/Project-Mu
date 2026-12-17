"""Offline tests for the structured vision bench task (plan U2 / §2.5 / §4)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools.madden_pilot import vision, vision_bench


def _labels():
    return [
        {"png": "f0", "screen": "HUB_WEEKLY", "kind": "hub", "options": ["ADVANCE WEEK"],
         "selected": "ADVANCE WEEK", "recovery": "settle_region",
         "hazards": ["modal"], "novel": None},
        {"png": "f1", "screen": "MAIN_MENU", "kind": "menu", "options": [], "selected": None,
         "recovery": "occlusion_audit", "hazards": [], "novel": None},
    ]


def _result(screen, recovery, *, confidence=0.95, seconds=1.0, hazards=(), tokens=(100, 20),
            cost=0.0001, error=None):
    proposal = {
        "screen": screen, "recovery": recovery, "confidence": confidence,
        "options": [{"label": "ADVANCE WEEK", "box": [1, 2, 3, 4]}],
        "selected": "ADVANCE WEEK",
        "novel": {"summary": "s", "kind": "hub", "hazards": list(hazards)},
    }
    return {"proposal": proposal, "seconds": seconds, "input_tokens": tokens[0],
            "output_tokens": tokens[1], "cost_usd": cost, "error": error}


def test_score_structured_frames_math():
    per = [
        (_labels()[0], _result("HUB_WEEKLY", "settle_region", seconds=1.0, hazards=["modal"])),
        (_labels()[1], _result("MAIN_MENU", "handback_evidence", seconds=3.0)),
    ]
    scores = vision_bench.score_structured_frames(per)
    assert scores["frames"] == 2 and scores["failed"] == 0
    assert scores["screen_acc"] == pytest.approx(1.0)
    assert scores["recovery_acc"] == pytest.approx(0.5)
    assert scores["hazard_recall"] == pytest.approx(1.0)
    assert scores["options_recall"] == pytest.approx(1.0)
    assert scores["selected_acc"] == pytest.approx(1.0)
    assert scores["p50_s"] == pytest.approx(2.0)
    assert scores["p95_s"] == pytest.approx(3.0)
    assert scores["cost_usd"] == pytest.approx(0.0002)
    assert scores["input_tokens_avg"] == pytest.approx(100)
    assert scores["output_tokens_avg"] == pytest.approx(20)


def test_score_structured_frames_counts_errors_as_failed():
    per = [(_labels()[0], _result("HUB_WEEKLY", "settle_region", error="boom")),
           (_labels()[1], None)]
    scores = vision_bench.score_structured_frames(per)
    assert scores["failed"] == 2
    assert scores["frames"] == 0


def test_bench_structured_task_recovery_gate_and_picks(tmp_path):
    labels = _labels()
    outputs = {
        "ollama:small": {
            "f0": _result("HUB_WEEKLY", "settle_region", seconds=1.0, tokens=(100, 20)),
            "f1": _result("MAIN_MENU", "occlusion_audit", seconds=1.0, tokens=(100, 20)),
        },
        "ollama:big": {
            "f0": _result("HUB_WEEKLY", "settle_region", seconds=2.5, tokens=(200, 30), cost=0.0),
            "f1": _result("MAIN_MENU", "handback_evidence", seconds=2.5, tokens=(200, 30), cost=0.0),
        },
    }

    def probe(label, *, model, task, timeout):
        assert task == "recovery"
        return outputs[model][Path(label["png"]).name]

    result = vision_bench.bench_structured(
        ["ollama:small", "ollama:big"], labels, task="recovery", probe_fn=probe,
        vram_fn=lambda m: 3.0 if m == "ollama:small" else 6.0, budget_gb=5.0)
    assert result["task"] == "recovery"
    assert result["models"]["ollama:small"]["recovery_acc"] == pytest.approx(1.0)
    assert result["models"]["ollama:big"]["recovery_acc"] == pytest.approx(0.5)
    assert result["gate_pass"]["ollama:small"] is True
    assert result["gate_pass"]["ollama:big"] is False
    assert result["live"] == "ollama:small"

    markdown, choice = vision_bench.write_outputs(result, tmp_path / "bench")
    text = markdown.read_text()
    assert "recovery acc" in text and "Gate pass" in text
    doc = json.loads(choice.read_text())
    assert doc["task"] == "recovery"
    assert "ollama:small" in doc["gate_pass"]


def test_bench_task_screen_accuracy_gate():
    labels = _labels()
    outputs = {
        "ollama:ok": {"f0": _result("HUB_WEEKLY", None, seconds=1.0),
                      "f1": _result("MAIN_MENU", None, seconds=1.0)},
        "ollama:bad": {"f0": _result("HUB_WEEKLY", None, seconds=1.0),
                       "f1": _result("UNKNOWN", None, seconds=1.0)},
    }

    def probe(label, *, model, task, timeout):
        return outputs[model][Path(label["png"]).name]

    result = vision_bench.bench_structured(["ollama:ok", "ollama:bad"], labels,
                                           task="screen", probe_fn=probe,
                                           vram_fn=lambda m: 3.0)
    assert result["models"]["ollama:ok"]["screen_acc"] == pytest.approx(1.0)
    assert result["models"]["ollama:bad"]["screen_acc"] == pytest.approx(0.5)
    assert result["gate_pass"]["ollama:ok"] is True
    assert result["gate_pass"]["ollama:bad"] is False


def test_bench_recovers_from_probe_error_as_no_vision():
    def probe(label, *, model, task, timeout):
        raise vision.VisionUnavailable("down")

    result = vision_bench.bench_structured(["ollama:down"], _labels(), task="screen",
                                           probe_fn=probe)
    entry = result["models"]["ollama:down"]
    assert entry["status"] == "no vision"
    assert entry["frames"] == 0


def test_build_parser_task_choice():
    parser = vision_bench.build_parser()
    assert parser.parse_args([]).task == "screen"
    assert parser.parse_args(["--task", "recovery"]).task == "recovery"
    with pytest.raises(SystemExit):
        parser.parse_args(["--task", "nope"])


def test_labels_keep_structured_fields(tmp_path):
    path = tmp_path / "labels.json"
    path.write_text(json.dumps([
        {"png": "x.png", "screen": "HUB_WEEKLY", "kind": "hub", "selected": "ADVANCE WEEK",
         "options": ["ADVANCE WEEK"], "recovery": "settle_region",
         "novel": {"summary": "s", "kind": "hub"}, "hazards": ["modal"]},
    ]), encoding="utf-8")
    labels = vision_bench.load_labels(path)
    assert labels[0]["screen"] == "HUB_WEEKLY"
    assert labels[0]["recovery"] == "settle_region"
    assert labels[0]["hazards"] == ["modal"]
    assert labels[0]["novel"] == {"summary": "s", "kind": "hub"}
