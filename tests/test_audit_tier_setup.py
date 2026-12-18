"""Offline invariants for JR's D56 OpenCode Go primary-auditor tier (HANDOFF M-6085).

Covers the routing policy docs and skills, the new model routes/inboxes/coordination classes,
the pricing and Go monthly-limit plumbing, and the new primary-auditor model skill. No network,
database, Madden PC or model calls: only file reads and pure Python constants.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from engines import llm_provider
from tools import agent_board_inbox, agent_board_post, article_model_compare, go_usage
from tools.mu_coord.migrate_board import infer_agent_class
from tools.mu_coord.store import AGENT_CLASSES, CoordStore

REPO_ROOT = Path(__file__).resolve().parents[1]
CATALOGUE = (REPO_ROOT / "verify_output" / "model_compare" / "20261217_model_cast_blind" /
             "go_models_catalogue.json")

PRIMARY = {
    "kimi": ("kimi", "kimi-k3.1-pro"),
    "qwen": ("qwen", "qwen4-max"),
    "minimax": ("minimax", "minimax-m4"),
    "glm53": ("glm53", "glm-5.3"),
}
PRICES = {
    "kimi-k3.1-pro": (2.00, 0.20, 10.00),
    "qwen4-max": (1.50, 0.075, 4.50),
    "minimax-m4": (0.80, 0.05, 3.10),
    "glm-5.3": (1.40, 0.26, 4.40),
}
LIMITS = {"kimi-k3.1-pro": 60.0, "qwen4-max": 15.0, "minimax-m4": 15.0, "glm-5.3": 200.0}


def _read(rel: str) -> str:
    return (REPO_ROOT / rel).read_text(encoding="utf-8")


def test_d56_decision_records_the_tier_and_limits():
    decisions = _read("docs/reference/OPEN_DECISIONS.md")
    assert "### D56 · " in decisions
    section = decisions[decisions.index("### D56 · "):]
    for needle in ("kimi-k3.1-pro", "qwen4-max", "minimax-m4", "glm-5.3",
                   "$60/month", "$15/month", "$200/month", "strict-scope rechecker",
                   "fresh builder", "escalate", "OpenCode Go", "DeepSeek never audits",
                   "Practical audit-routing test", "happy path",
                   "If you cannot name the golden-path check that catches a regression",
                   "docs/reference/AUDIT_ROUTING.md"):
        assert needle in section, needle
    assert "D1–D58 on PC-1" in decisions


def test_d58_decision_records_gemini_helium_default():
    """JR 2026-12-18 (D58): Gemini Helium is the default Antigravity model on both agy and agy2."""
    decisions = _read("docs/reference/OPEN_DECISIONS.md")
    assert "### D58 · Gemini Helium is the default Antigravity model on both accounts" in decisions
    section = decisions[decisions.index("### D58 · "):]
    for needle in ("gemini-helium-high", "agy2", "D58", "MU_HYDROGEN_MODEL", "MU_HYDROGEN2_MODEL",
                   "gemini-helium2", "hydrogen", "hydrogen2"):
        assert needle in section, needle
    for rel in ("AGENTS.md", "docs/reference/AGENTS.md", ".agents/skills/hydrogen/SKILL.md",
                ".agents/skills/hydrogen2/SKILL.md", ".claude/skills/audit/SKILL.md"):
        assert "gemini-helium-high" in _read(rel), rel


def test_agents_docs_carry_the_tiered_audit_rules():
    for rel in ("AGENTS.md", "docs/reference/AGENTS.md"):
        text = _read(rel)
        for needle in ("kimi-k3.1-pro", "qwen4-max", "minimax-m4", "glm-5.3",
                       "primary-auditor", "DeepSeek never audits", "fresh", "strict",
                       "escalation", "Practical audit-routing test", "happy path",
                       "If you cannot name the golden-path check that catches a regression",
                       "AUDIT_ROUTING.md"):
            assert needle in text, (rel, needle)
        assert "restricted to Claude Opus 5.5, Codex, Argon, Gemini 4 Hydrogen or Gemini 4 Neon" not in text
    assert (REPO_ROOT / "AGENTS.md").is_symlink()
    assert (REPO_ROOT / "AGENTS.md").resolve().name == "CLAUDE.md"


def test_audit_skill_supports_the_primary_tier_and_escalation():
    text = _read(".claude/skills/audit/SKILL.md")
    assert "model: claude-opus-5-5" not in text
    for needle in (
        "Kimi K3.1 Pro", "Qwen4 Max", "GLM-5.3", "MiniMax M4", "max reasoning",
        "strict-recheck mode", "simple-task mode", "Mu Network", "Mu_Network",
        "pinned worktree", "mu_coord", "tools.go_usage", "opencode-go",
        "tools/spawn_agent.sh", "never re-arm", "primary-tier failure",
        "DeepSeek never audits", "no session audits its own work",
        "no paid API", "Extra Usage", "whole-repo", "fail-safe",
        "Practical audit-routing test", "If you cannot name the golden-path check that catches a regression",
        "Happy path =", "AUDIT_ROUTING.md", "M-6087", "M-6088",
    ):
        assert needle in text, needle
    # The old restriction wording is gone.
    assert "runs on Opus 5.5, Codex, Argon, Gemini 4 Hydrogen or Gemini 4 Neon" not in text


def test_primary_auditor_skill_documents_routes_models_and_attribution():
    text = _read(".claude/skills/primary-auditor/SKILL.md")
    for route, (_cls, model) in PRIMARY.items():
        assert route in text, route
        assert model in text, model
        assert f"Model: {model}" in text, model
    for needle in ("OpenCode Go", "subscription", "tools/spawn_agent.sh", "tools.go_usage",
                   "fresh", "DeepSeek builder session", "never re-arm", "max reasoning",
                   "DeepSeek never audits", "/audit"):
        assert needle in text, needle


def test_project_spec_records_the_primary_auditor_skill_and_routes():
    spec = _read("PROJECT_SPEC.md")
    for needle in ("primary-auditor/", "Kimi K3.1 Pro", "Qwen4 Max", "GLM-5.3",
                   "MiniMax M4", "kimi-k3.1-pro", "qwen4-max", "minimax-m4", "glm-5.3",
                   "D56"):
        assert needle in spec, needle


def test_primary_inboxes_route_class_aliases_and_model_ids():
    for route, (cls, model) in PRIMARY.items():
        assert route in agent_board_inbox.RECIPIENTS
        assert cls in agent_board_inbox.RECIPIENTS[route]
        assert model in agent_board_inbox.RECIPIENTS[route]
    board = """# Agent Conversation
Board rules.

## M-6085 · Today · from: deepseek-v4.1-flash (builder-x) · to: kimi
**Kind:** HANDOFF · **Re:** —
Complex audit.

## M-6086 · Today · from: deepseek-v4.1-flash (builder-x) · to: qwen4-max
**Kind:** HANDOFF · **Re:** —
Strict recheck.

## M-6087 · Today · from: deepseek-v4.1-flash (builder-x) · to: minimax
**Kind:** HANDOFF · **Re:** —
UI audit.

## M-6088 · Today · from: deepseek-v4.1-flash (builder-x) · to: glm53
**Kind:** HANDOFF · **Re:** —
Small golden-path task.

## M-6089 · Today · from: deepseek-v4.1-flash (builder-x) · to: glm-5.3
**Kind:** HANDOFF · **Re:** —
Same inbox by model id.
"""
    for route, expected in (("kimi", "M-6085"), ("qwen", "M-6086"), ("minimax", "M-6087"),
                            ("glm53", "M-6088")):
        _, messages = agent_board_inbox.model_inbox(board, route)
        assert messages and messages[0].startswith(f"## {expected}"), (route, messages)
    _, glm_messages = agent_board_inbox.model_inbox(board, "glm53")
    assert [m.splitlines()[0].split(" · ")[0] for m in glm_messages] == ["## M-6088", "## M-6089"]


def test_coordination_classes_accept_primary_auditor_sessions(tmp_path):
    expected = {"kimi", "qwen", "minimax", "glm53"}
    assert expected <= set(AGENT_CLASSES)
    for _route, (cls, model) in PRIMARY.items():
        assert agent_board_post._agent_class(model) == cls
        assert infer_agent_class(model) == cls
    with CoordStore(tmp_path / "coord.db") as store:
        for route, (_cls, model) in PRIMARY.items():
            row = store.register_session(f"audit-{route}", model, route, "auditor", "pc1")
            assert row["agent_class"] == route, row


def test_glm_flash_model_id_is_not_classified_as_glm53():
    """M-6113 LOW: exact GLM-5.3 model-id matching; `glm-5.3-flash` is a different model."""
    for model in ("glm-5.3-flash", "opencode-go/glm-5.3-flash", "glm-5.3-flash:low"):
        assert agent_board_post._agent_class(model) != "glm53", model
        assert infer_agent_class(model) != "glm53", model
        assert agent_board_post._agent_class(model) == "unknown", model
        assert infer_agent_class(model) == "unknown", model
    for model in ("glm-5.3", "opencode-go/glm-5.3", "glm-5.3:max", "glm53"):
        assert agent_board_post._agent_class(model) == "glm53", model
        assert infer_agent_class(model) == "glm53", model
    assert agent_board_post._agent_class("opencode-go/glm-5.3-flash:low") == "unknown"
    assert infer_agent_class("opencode-go/glm-5.3-flash:low") == "unknown"


def test_go_prices_and_limits_match_the_d56_catalogue_values():
    for model, rates in PRICES.items():
        assert llm_provider.MODEL_PRICES[model] == rates
        assert article_model_compare.PRICES[model] == rates
        assert go_usage.monthly_limit_for(model) == LIMITS[model]
        assert go_usage.monthly_limit_for(f"opencode-go/{model}") == LIMITS[model]
        assert go_usage.monthly_limit_for(f"opencode-go/{model}:max") == LIMITS[model]


@pytest.mark.skipif(not CATALOGUE.exists(), reason="local Dec-17 Go catalogue is git-ignored")
def test_d56_values_match_the_recorded_go_catalogue():
    data = json.loads(CATALOGUE.read_text(encoding="utf-8"))
    by_id = {m["id"]: m for m in data.get("data", []) if m.get("type") == "chat"}
    for model, (pin, pcached, pout) in PRICES.items():
        cost = by_id[model]["cost"]["text"]
        assert cost["input"]["price"] == pin
        assert cost["input"]["cache"]["read"] == pcached
        assert cost["output"]["price"] == pout
        assert by_id[model]["go"]["monthly_usage"]["go"] == LIMITS[model]
