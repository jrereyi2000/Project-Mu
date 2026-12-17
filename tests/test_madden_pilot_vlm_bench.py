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
            "f0": _result("HUB_WEEKLY", "settle_region", seconds=1.0, hazards=["modal"],
                          tokens=(100, 20)),
            "f1": _result("MAIN_MENU", "occlusion_audit", seconds=1.0, tokens=(100, 20)),
        },
        "ollama:big": {
            "f0": _result("HUB_WEEKLY", "settle_region", seconds=2.5, hazards=["modal"],
                          tokens=(200, 30), cost=0.0),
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
        "ollama:ok": {"f0": _result("HUB_WEEKLY", None, seconds=1.0, hazards=["modal"]),
                      "f1": _result("MAIN_MENU", None, seconds=1.0)},
        "ollama:bad": {"f0": _result("HUB_WEEKLY", None, seconds=1.0, hazards=["modal"]),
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
         "novel": {"summary": "s", "kind": "hub"}, "hazards": ["modal"],
         "known_screens": ["HUB_WEEKLY", "MAIN_MENU"], "context": {"hint": "x"},
         "ocr_lines": ["2026 WEEK 3"], "candidates": [{"screen": "HUB_WEEKLY"}]},
    ]), encoding="utf-8")
    labels = vision_bench.load_labels(path)
    assert labels[0]["screen"] == "HUB_WEEKLY"
    assert labels[0]["recovery"] == "settle_region"
    assert labels[0]["hazards"] == ["modal"]
    assert labels[0]["novel"] == {"summary": "s", "kind": "hub"}
    assert labels[0]["known_screens"] == ["HUB_WEEKLY", "MAIN_MENU"]
    assert labels[0]["context"] == {"hint": "x"}
    assert labels[0]["ocr_lines"] == ["2026 WEEK 3"]
    assert labels[0]["candidates"] == [{"screen": "HUB_WEEKLY"}]


def test_structured_query_never_leaks_gold_screen_filename_or_recovery():
    labels = _labels()
    variants = []
    for png, screen, recovery in (
            ("a_HUB_WEEKLY.png", "HUB_WEEKLY", "settle_region"),
            ("z_MAIN_MENU.png", "MAIN_MENU", "handback_evidence")):
        label = dict(labels[0], png=png, screen=screen, recovery=recovery,
                     kind="fake", selected="OTHER")
        variants.append(vision_bench._structured_query(label, task="recovery",
                                                       frame_id="frame-0000"))
    first, second = variants
    assert first == second
    dumped = json.dumps({"known": first.known_screens, "expected": first.expected_next,
                         "ocr": first.ocr_lines, "context": first.context,
                         "crops": first.crops})
    assert "HUB_WEEKLY.png" not in dumped and "a_HUB_WEEKLY" not in dumped
    assert "settle_region" not in dumped and "expected_screen" not in dumped
    assert first.context["frame_id"] == "frame-0000"


def test_recovery_gate_requires_screen_hazard_and_evidence():
    labels = _labels()
    # Failing screen identification but perfect recovery must not pass the gate.
    wrong_screen = {
        "ollama:x": {"f0": _result("MAIN_MENU", "settle_region", hazards=["modal"]),
                     "f1": _result("UNKNOWN", "occlusion_audit", hazards=["modal"])},
    }
    result = vision_bench.bench_structured(
        ["ollama:x"], labels, task="recovery",
        probe_fn=lambda label, *, model, task, timeout: wrong_screen[model][Path(label["png"]).name])
    assert result["gate_pass"]["ollama:x"] is False
    assert result["live"] is None

    # Missing hazard truth is missing evidence, so it must not promote either.
    no_hazard_labels = [dict(item, hazards=[]) for item in labels]
    good = {"f0": _result("HUB_WEEKLY", "settle_region"),
            "f1": _result("MAIN_MENU", "occlusion_audit")}
    result2 = vision_bench.bench_structured(
        ["ollama:x"], no_hazard_labels, task="recovery",
        probe_fn=lambda label, *, model, task, timeout: good[Path(label["png"]).name])
    assert result2["gate_pass"]["ollama:x"] is False

    # Labels without recovery truth also fail; all-failure runs fail.
    result3 = vision_bench.bench_structured(
        ["ollama:x"], [dict(item, recovery=None) for item in labels], task="recovery",
        probe_fn=lambda label, *, model, task, timeout: good[Path(label["png"]).name])
    assert result3["gate_pass"]["ollama:x"] is False
    result4 = vision_bench.bench_structured(
        ["ollama:x"], labels, task="recovery",
        probe_fn=lambda label, *, model, task, timeout: None)
    assert result4["gate_pass"]["ollama:x"] is False
    assert result4["live"] is None and result4["heavy"] is None


def test_bench_structured_shares_one_call_budget_across_labels_and_models(monkeypatch):
    labels = _labels()
    calls = []

    def transport(query, png, crops, timeout, *, client=None, backend=None, env=None, prompt=None):
        calls.append(backend)
        return ('{"screen":"HUB_WEEKLY","recovery":"settle_region","hazards":["modal"]}',
                0.1, backend, {"input_tokens": 10, "output_tokens": 4})

    monkeypatch.setenv("MU_PILOT_VLM_MAX_CALLS", "1")
    monkeypatch.setattr(vision, "structured_call_usage", transport)
    result = vision_bench.bench_structured(["ollama:one", "ollama:two"], labels,
                                           task="recovery")
    assert len(calls) == 1
    assert result["models"]["ollama:one"]["frames"] == 1
    assert result["models"]["ollama:two"]["frames"] == 0


def test_cli_preserves_legacy_choice_on_failed_recovery_and_promotes_valid_winner(
        tmp_path, monkeypatch):
    labels_path = tmp_path / "labels.json"
    labels = _labels()
    for item in labels:
        item["hazards"] = ["modal"]
    labels_path.write_text(json.dumps(labels), encoding="utf-8")
    canonical = tmp_path / "choice.json"
    prior = {"live": "ollama:old", "heavy": "ollama:old", "fallback": "none",
             "deepseek_images": False, "scores": {}}
    canonical.write_text(json.dumps(prior), encoding="utf-8")
    env = {vision.ENV_VISION_CHOICE: str(canonical), vision.ENV_VISION: "",
           "MU_PILOT_VLM_CLOUD": "1"}
    monkeypatch.setenv(vision.ENV_VISION_CHOICE, str(canonical))
    monkeypatch.delenv(vision.ENV_VISION, raising=False)
    monkeypatch.setenv("MU_PILOT_VLM_CLOUD", "1")

    # Failing recovery (wrong recovery) must leave the prior live choice byte-identical.
    with monkeypatch.context() as m:
        m.setattr(vision, "structured_call_usage", lambda *a, **k: (
            '{"screen":"HUB_WEEKLY","recovery":"settle_region",'
            '"novel":{"summary":"hub","kind":"hub","hazards":["modal"]}}',
            0.1, "ollama:test", {"input_tokens": 10, "output_tokens": 4}))
        vision_bench.main(["--labels", str(labels_path), "--task", "recovery",
                           "--models", "ollama:test", "--out", str(tmp_path / "out_fail")])
    assert canonical.read_text(encoding="utf-8") == json.dumps(prior)

    # A valid compatible local winner passing every gate updates the canonical choice.
    with monkeypatch.context() as m:
        m.setattr(vision, "structured_call_usage", lambda *a, **k: (
            '{"screen":"HUB_WEEKLY","recovery":"settle_region",'
            '"novel":{"summary":"hub","kind":"hub","hazards":["modal"]}}',
            0.1, "ollama:test", {"input_tokens": 10, "output_tokens": 4}))
        # This fixed reply matches only f0; make both labels identical so recovery passes.
        labels_path.write_text(json.dumps([dict(labels[0], png="f0"),
                                           dict(labels[0], png="f1")]), encoding="utf-8")
        vision_bench.main(["--labels", str(labels_path), "--task", "recovery",
                           "--models", "ollama:test", "--out", str(tmp_path / "out_ok")])
    doc = json.loads(canonical.read_text(encoding="utf-8"))
    assert doc["live"] == "ollama:test"
    assert vision.parse_backend(doc["live"]) == ("ollama", "test")

    # Incompatible openai: model (even if gate-passed) never replaces the legacy choice.
    prior_text = canonical.read_text(encoding="utf-8")
    fake_result = {"models": {"openai:test": {"status": "ok", "frames": 2, "failed": 0,
                                              "screen_acc": 1.0, "recovery_acc": 1.0,
                                              "hazard_recall": 1.0, "p95_s": 0.2}},
                   "live": "openai:test", "heavy": "openai:test", "fallback": "none",
                   "deepseek_images": False, "labels": 2, "budget_gb": 5.0, "task": "recovery",
                   "gate_pass": {"openai:test": True},
                   "gate_thresholds": {"recovery_acc_min": 1.0, "screen_acc_min": 0.95,
                                       "hazard_recall_min": 1.0, "p95_s_max": 3.0}}
    with monkeypatch.context() as m:
        m.setattr(vision_bench, "bench_structured", lambda *a, **k: fake_result)
        vision_bench.main(["--labels", str(labels_path), "--task", "recovery",
                           "--models", "openai:test", "--out", str(tmp_path / "out_bad")])
    assert canonical.read_text(encoding="utf-8") == prior_text
