"""Offline tests for tools/audit_routing.py and its path -> auditor routing rules (D56).

No network, database, PC/Madden access, paid API or live model call: pure path classification,
rules-file checks, and read-only git input on throwaway repositories.
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

import tools.audit_routing as ar

REPO_ROOT = Path(__file__).resolve().parent.parent
RULES_PATH = REPO_ROOT / "tools" / "audit_routing_rules.json"


@pytest.fixture(scope="module")
def rules():
    return ar.load_rules(RULES_PATH)


def route(rules, *paths, **kw):
    return ar.classify_paths(list(paths), rules=rules, **kw)


# --------------------------------------------------------------------------- rules file


def test_rules_schema_and_required_surfaces(rules):
    assert rules["schema"] == ar.RULES_SCHEMA
    types = [s["type"] for s in rules["surfaces"]]
    assert len(types) == len(set(types))
    expected = {
        "ui_frontend",
        "agent_policy_docs",
        "model_routing_quota",
        "audit_tooling",
        "coordination_tooling",
        "newsroom_editorial",
        "database_migration",
        "database_core",
        "tuning_sim",
        "engine_core",
        "personality_social_sim",
        "pipeline_ingest_save",
        "api_backend",
        "image_generation",
        "pc_madden_harness",
        "config_wiring_simple",
        "data_assets",
        "tests_fixtures",
        "docs_status",
        "tools_utility",
    }
    assert expected <= set(types)
    for surface in rules["surfaces"]:
        assert surface["auditor"] in ar.MODEL_BY_CLASS
        assert surface["patterns"]
        assert surface["evidence"]
    assert rules["migration_additive"]["auditor"] == "glm53"
    assert rules["migration_additive"]["evidence"]


def test_glob_matching_semantics():
    assert ar.glob_to_regex("Mu_Network/**").match("Mu_Network/src/App.tsx")
    assert ar.glob_to_regex("Mu_Network/**").match("Mu_Network/src/components/shell/Shell.tsx")
    assert not ar.glob_to_regex("Mu_Network/**").match("Mu_NetworkX/src/App.tsx")
    assert ar.glob_to_regex("tests/test_ui_*").match("tests/test_ui_type_scale.py")
    assert not ar.glob_to_regex("tests/test_ui_*").match("tests/sub/test_ui_type_scale.py")
    assert not ar.glob_to_regex("tests/test_ui_*").match("tests/other.py")
    assert ar.glob_to_regex("docs/reference/OPEN_DECISIONS.md").match(
        "docs/reference/OPEN_DECISIONS.md"
    )
    assert not ar.glob_to_regex("docs/**").match("docsx/file.md")


def test_normalize_path_strips_dot_slash_and_backslashes():
    assert ar.normalize_path("./Mu_Network\\src\\App.tsx") == "Mu_Network/src/App.tsx"


# --------------------------------------------------------------------------- path -> type/auditor


@pytest.mark.parametrize(
    "path",
    [
        "Mu_Network/src/App.tsx",
        "Mu_Network/src/index.css",
        "Mu_Network/src/components/shell/Shell.tsx",
        "static/site.css",
        "static/players/689.webp",
        "MuPhone",
        "MuPhone/src/simulator/phoneSimClient.ts",
        "tools/ui_layout_check.mjs",
        "tools/press_archive_walk.mjs",
        "tests/test_ui_type_scale.py",
        "tests/test_press_history_entry.py",
    ],
)
def test_ui_and_mu_network_paths_route_to_minimax(rules, path):
    result = route(rules, path)
    assert result["primary_type"] == "ui_frontend"
    assert result["initial_auditor"] == "minimax-m4"
    assert result["initial_auditor_class"] == "minimax"
    assert result["rechecker"] == "qwen4-max"
    assert result["rechecker_class"] == "qwen"
    assert result["escalation_flag"] is False
    assert result["fail_closed"] is False
    assert result["specialists"] == []


@pytest.mark.parametrize(
    "path, expected_type",
    [
        ("engines/tuning/season_loop.py", "tuning_sim"),
        ("engines/progression.py", "tuning_sim"),
        ("engines/game_stat_generator.py", "tuning_sim"),
        ("tools/tuning_ledger.py", "tuning_sim"),
        ("data/tuning/acceptance.json", "tuning_sim"),
        ("engines/gotw_engine.py", "engine_core"),
        ("engines/draft_room.py", "engine_core"),
        ("engines/inbox/store.py", "engine_core"),
        ("engines/tuning/compare.py", "tuning_sim"),
    ],
)
def test_engine_tuning_sim_routes_to_kimi(rules, path, expected_type):
    result = route(rules, path)
    assert result["primary_type"] == expected_type
    assert result["initial_auditor"] == "kimi-k3.1-pro"
    assert result["initial_auditor_class"] == "kimi"
    assert result["rechecker"] == "qwen4-max"
    assert result["rechecker_class"] == "qwen"
    assert result["fail_closed"] is False


@pytest.mark.parametrize(
    "path",
    [
        "newsroom/fact_gate.py",
        "newsroom/quote_ledger.py",
        "newsroom/quote_desk.py",
        "newsroom/opinion_desk.py",
        "newsroom/social_desk.py",
        "newsroom/press_room.py",
        "newsroom/config/coach_personas/x.json",
        "newsroom/model_default.py",
        "docs/writers/writer_guide.md",
    ],
)
def test_newsroom_prompt_model_fact_gate_quote_opinion_routes_to_kimi(rules, path):
    result = route(rules, path)
    expected_type = "model_routing_quota" if path == "newsroom/model_default.py" else "newsroom_editorial"
    assert result["primary_type"] == expected_type
    assert result["initial_auditor"] == "kimi-k3.1-pro"
    assert result["initial_auditor_class"] == "kimi"
    assert result["rechecker"] == "qwen4-max"
    if expected_type == "newsroom_editorial":
        assert any("fact-gate" in item or "writer/tool-loop" in item
                   for item in result["golden_path_evidence_required"])
    else:
        assert any("route/price/limit" in item or "tests/test_go_usage.py" in item
                   for item in result["golden_path_evidence_required"])


def test_database_migration_defaults_to_kimi_and_additive_is_glm_with_evidence(rules):
    path = "db/migrations/2027_03_13_x.sql"
    default = route(rules, path)
    assert default["primary_type"] == "database_migration"
    assert default["initial_auditor"] == "kimi-k3.1-pro"
    assert default["initial_auditor_class"] == "kimi"
    assert default["rechecker"] == "qwen4-max"
    assert default["fail_closed"] is False

    additive = route(rules, path, additive_migration=True)
    assert additive["primary_type"] == "database_additive_migration"
    # HIGH-3: additive is GLM-eligible only with named golden-path evidence;
    # missing evidence fails closed to Kimi by default (no --require-evidence needed).
    assert additive["initial_auditor"] == "kimi-k3.1-pro"
    assert additive["initial_auditor_class"] == "kimi"
    assert additive["fail_closed"] is True
    assert "golden-path" in additive["fail_closed_reason"]
    assert any("db.migrate status" in item for item in additive["golden_path_evidence_required"])
    assert additive["golden_path_evidence_supplied"] is False

    with_evidence = route(
        rules, path, additive_migration=True,
        golden_path_evidence=["python3 -m db.migrate status; init_db parity test passed"],
    )
    assert with_evidence["primary_type"] == "database_additive_migration"
    assert with_evidence["initial_auditor"] == "glm-5.3"
    assert with_evidence["initial_auditor_class"] == "glm53"
    assert with_evidence["rechecker"] == "glm-5.3"
    assert with_evidence["rechecker_class"] == "glm53"
    assert with_evidence["golden_path_evidence_supplied"] is True
    assert with_evidence["evidence_status"] == "supplied"
    assert with_evidence["fail_closed"] is False

    # --require-evidence remains a backward-compatible no-op.
    with_flag = route(
        rules, path, additive_migration=True,
        golden_path_evidence=["python3 -m db.migrate status; init_db parity test passed"],
        require_evidence=True,
    )
    assert with_flag["initial_auditor"] == "glm-5.3"
    assert with_flag["fail_closed"] is False


def test_additive_migration_flag_only_applies_to_sql_files(rules):
    # MED-1: Python helpers under db/migrations/** are never downgraded by --additive-migration.
    py_path = "db/migrations/2027_02_22_backfill_applied_refs.py"
    result = route(
        rules, py_path, additive_migration=True,
        golden_path_evidence=["python3 -m db.migrate status clean"],
    )
    assert result["primary_type"] == "database_migration"
    assert result["initial_auditor"] == "kimi-k3.1-pro"
    assert result["initial_auditor_class"] == "kimi"
    assert result["fail_closed"] is False

    mixed = route(
        rules, "db/migrations/2027_03_13_x.sql", py_path, additive_migration=True,
        golden_path_evidence=["python3 -m db.migrate status clean"],
    )
    assert mixed["primary_type"] == "database_migration"
    assert mixed["initial_auditor"] == "kimi-k3.1-pro"
    assert "mixed surfaces" in mixed["fail_closed_reason"]


def test_mixed_config_and_additive_migration_fails_closed_to_kimi(rules):
    # MED-2: two substantive GLM-5.3 types are not a small isolated GLM task.
    result = route(
        rules, "pyproject.toml", "db/migrations/2027_03_13_add.sql",
        additive_migration=True,
        golden_path_evidence=["tests/test_x.py: passed; db.migrate status clean"],
    )
    assert result["primary_type"] == "config_wiring_simple"
    assert result["initial_auditor"] == "kimi-k3.1-pro"
    assert result["initial_auditor_class"] == "kimi"
    assert result["rechecker"] == "qwen4-max"
    assert result["fail_closed"] is True
    assert "mixed substantive GLM-5.3 types" in result["fail_closed_reason"]


def test_additive_migration_plus_tests_still_fails_closed_to_kimi(rules):
    result = route(
        rules, "db/migrations/2027_03_13_x.sql", "tests/test_migration.py",
        additive_migration=True,
    )
    assert result["primary_type"] == "tests_fixtures"
    assert result["initial_auditor"] == "kimi-k3.1-pro"
    assert result["fail_closed"] is True
    assert "mixed surfaces" in result["fail_closed_reason"]


@pytest.mark.parametrize(
    "path, expected_type",
    [
        ("db/init_db.sql", "database_core"),
        ("db/migrate.py", "database_core"),
        ("pipeline/load_save.py", "pipeline_ingest_save"),
        ("pipeline/weekly_engines.py", "pipeline_ingest_save"),
        ("pipeline/save_reader/lib.mjs", "pipeline_ingest_save"),
        ("server/api.py", "api_backend"),
        ("server/front_office_api.py", "api_backend"),
        ("personality/evolution.py", "personality_social_sim"),
        ("forgecore/identity.py", "image_generation"),
        ("faceforge/compiler.py", "image_generation"),
        ("swapforge/composite.py", "image_generation"),
        ("headshots/portraits/x.py", "image_generation"),
        ("tools/portrait_cast.py", "image_generation"),
        ("data/history/nfl.csv", "data_assets"),
        ("captures/run/save.json", "data_assets"),
        ("docs/canonical_profiles/x.json", "data_assets"),
        ("tests/test_composite.py", "tests_fixtures"),
        ("tests/fixtures/x.json", "tests_fixtures"),
        ("tools/madden_pilot/navigate.py", "pc_madden_harness"),
        ("tools/mmc_harness/packaging_probe.py", "pc_madden_harness"),
        ("tools/mod_builder/harness.py", "pc_madden_harness"),
        ("tools/presentation_builder/build.py", "pc_madden_harness"),
        ("tools/offseason_check/checks.py", "pc_madden_harness"),
        ("tools/phone_sim/server.mjs", "pc_madden_harness"),
        ("PC_MODS/some.fbmod", "pc_madden_harness"),
    ],
)
def test_core_surfaces_map_to_expected_kimi_types(rules, path, expected_type):
    result = route(rules, path)
    assert result["primary_type"] == expected_type
    assert result["initial_auditor"] == "kimi-k3.1-pro"
    assert result["initial_auditor_class"] == "kimi"
    assert result["rechecker"] == "qwen4-max"
    assert result["fail_closed"] is False


@pytest.mark.parametrize(
    "path",
    [
        "engines/llm_provider.py",
        "engines/llm_config.py",
        "tools/go_usage.py",
        "tools/musage.py",
        "tools/usage_check.py",
        "tools/article_model_compare.py",
        "tools/spawn_agent.sh",
        "tools/opencode_session.sh",
        "tools/muse_session.sh",
        "tools/claude_personal.sh",
    ],
)
def test_model_allowance_routing_routes_to_kimi(rules, path):
    result = route(rules, path)
    assert result["primary_type"] == "model_routing_quota"
    assert result["initial_auditor"] == "kimi-k3.1-pro"
    assert result["rechecker"] == "qwen4-max"


@pytest.mark.parametrize(
    "path, expected_type",
    [
        ("AGENTS.md", "agent_policy_docs"),
        ("CLAUDE.md", "agent_policy_docs"),
        (".claude/skills/audit/SKILL.md", "agent_policy_docs"),
        (".agents/skills/codex/SKILL.md", "agent_policy_docs"),
        (".opencode/opencode.json", "agent_policy_docs"),
        (".mcp.json", "agent_policy_docs"),
        ("docs/reference/OPEN_DECISIONS.md", "agent_policy_docs"),
        ("docs/reference/AGENTS.md", "agent_policy_docs"),
        ("docs/reference/AUDIT_ROUTING.md", "agent_policy_docs"),
        ("tools/mu_coord/store.py", "coordination_tooling"),
        ("tools/agent_board_post.py", "coordination_tooling"),
        ("tools/context_check.py", "coordination_tooling"),
        ("tools/commit_audit.py", "audit_tooling"),
        ("tools/commit_paths.py", "audit_tooling"),
        ("tools/audit_routing.py", "audit_tooling"),
        ("tools/audit_routing_rules.json", "audit_tooling"),
        ("tools/git-hooks/post-commit", "audit_tooling"),
    ],
)
def test_policy_coordination_audit_tooling_routes_to_kimi(rules, path, expected_type):
    result = route(rules, path)
    assert result["primary_type"] == expected_type
    assert result["initial_auditor"] == "kimi-k3.1-pro"
    assert result["initial_auditor_class"] == "kimi"
    assert result["rechecker"] == "qwen4-max"


def test_tools_utility_fallback_fails_closed_to_kimi(rules):
    result = route(rules, "tools/some_new_standalone_tool.py")
    assert result["primary_type"] == "tools_utility"
    assert result["initial_auditor"] == "kimi-k3.1-pro"
    assert result["fail_closed"] is True
    assert "tools/**" in result["fail_closed_reason"]


# --------------------------------------------------------------------------- GLM docs/config


@pytest.mark.parametrize(
    "path",
    [
        "docs/in_progress/SOME_PLAN.md",
        "docs/reference/SOME_REFERENCE.md",
        "docs/done/OLD_PLAN.md",
        "PROJECT_SPEC.md",
        "README.md",
        "AUDIT_LEDGER.md",
        "verify_output/model_compare/report.md",
    ],
)
def test_docs_status_only_uses_glm_with_evidence(rules, path):
    result = route(
        rules, path,
        golden_path_evidence=["doc diff read + any spec invariant test passed"],
    )
    assert result["primary_type"] == "docs_status"
    assert result["initial_auditor"] == "glm-5.3"
    assert result["initial_auditor_class"] == "glm53"
    assert result["rechecker"] == "glm-5.3"
    assert result["rechecker_class"] == "glm53"
    assert result["escalation_flag"] is False
    assert result["fail_closed"] is False
    assert result["specialists"] == []
    assert result["evidence_status"] == "supplied"
    assert result["fail_closed_reason"] is None


@pytest.mark.parametrize(
    "path",
    [
        "docs/in_progress/SOME_PLAN.md",
        "PROJECT_SPEC.md",
        "README.md",
    ],
)
def test_docs_status_without_golden_path_fails_closed_to_kimi(rules, path):
    result = route(rules, path)
    assert result["primary_type"] == "docs_status"
    assert result["initial_auditor"] == "kimi-k3.1-pro"
    assert result["initial_auditor_class"] == "kimi"
    assert result["rechecker"] == "qwen4-max"
    assert result["fail_closed"] is True
    assert "golden-path" in result["fail_closed_reason"]
    assert result["golden_path_evidence_supplied"] is False


@pytest.mark.parametrize(
    "path",
    [
        "pyproject.toml",
        "requirements.txt",
        "pytest.ini",
        ".env.example",
        ".gitignore",
        ".gitmodules",
        "tools/phone_sim/package.json",
        "tools/phone_sim/config.json",
    ],
)
def test_small_config_wiring_routes_to_glm_with_evidence(rules, path):
    result = route(
        rules, path, golden_path_evidence=["tests/test_config.py: 2 passed (defaults)"],
    )
    assert result["primary_type"] == "config_wiring_simple"
    assert result["initial_auditor"] == "glm-5.3"
    assert result["initial_auditor_class"] == "glm53"
    assert result["rechecker"] == "glm-5.3"
    assert result["rechecker_class"] == "glm53"
    assert result["escalation_flag"] is False
    assert result["fail_closed"] is False
    assert result["golden_path_evidence_supplied"] is True
    assert result["evidence_status"] == "supplied"


@pytest.mark.parametrize(
    "path",
    [
        "pyproject.toml",
        "requirements.txt",
        ".env.example",
        "tools/phone_sim/config.json",
    ],
)
def test_small_config_wiring_without_golden_path_fails_closed_to_kimi(rules, path):
    result = route(rules, path)
    assert result["primary_type"] == "config_wiring_simple"
    assert result["initial_auditor"] == "kimi-k3.1-pro"
    assert result["initial_auditor_class"] == "kimi"
    assert result["rechecker"] == "qwen4-max"
    assert result["fail_closed"] is True
    assert "golden-path" in result["fail_closed_reason"]
    assert result["golden_path_evidence_supplied"] is False


def test_config_wiring_with_named_golden_path_evidence(rules):
    result = route(
        rules, "pyproject.toml",
        golden_path_evidence=["tests/test_llm_provider.py: 12 passed (config defaults)"],
        require_evidence=True,
    )
    assert result["initial_auditor"] == "glm-5.3"
    assert result["golden_path_evidence_supplied"] is True
    assert result["builder_golden_path_evidence"] == [
        "tests/test_llm_provider.py: 12 passed (config defaults)"
    ]
    assert result["evidence_status"] == "supplied"
    assert result["fail_closed"] is False


def test_config_wiring_without_evidence_fails_closed_by_default(rules):
    for kwargs in ({}, {"require_evidence": True}):
        result = route(rules, "pyproject.toml", **kwargs)
        assert result["primary_type"] == "config_wiring_simple"
        assert result["initial_auditor"] == "kimi-k3.1-pro"
        assert result["initial_auditor_class"] == "kimi"
        assert result["rechecker"] == "qwen4-max"
        assert result["fail_closed"] is True
        assert "golden-path" in result["fail_closed_reason"]


def test_refactor_with_require_evidence_is_elite_without_kimi_fail_reason(rules):
    # HIGH-3: forced elite is decided before GLM evidence gating; no contradictory Kimi reason.
    result = route(rules, "pyproject.toml", require_evidence=True, refactor=True)
    assert result["initial_auditor_class"] == "elite"
    assert result["rechecker_class"] == "elite"
    assert result["escalation_flag"] is True
    assert result["elite_recommended"] is True
    assert result["fail_closed"] is False
    assert result["fail_closed_reason"] is None
    assert all("fail closed to Kimi" not in r for r in result["reasons"])


# --------------------------------------------------------------------------- mixed / fail closed


def test_ui_plus_engine_is_mixed_kimi_with_minimax_specialist(rules):
    result = route(rules, "Mu_Network/src/App.tsx", "engines/gotw_engine.py")
    assert result["primary_type"] == "engine_core"
    assert result["initial_auditor"] == "kimi-k3.1-pro"
    assert result["initial_auditor_class"] == "kimi"
    assert result["rechecker"] == "qwen4-max"
    assert result["fail_closed"] is True
    assert "mixed surfaces" in result["fail_closed_reason"]
    assert len(result["specialists"]) == 1
    assert result["specialists"][0]["auditor"] == "minimax-m4"
    assert result["specialists"][0]["paths"] == ["Mu_Network/src/App.tsx"]


def test_ui_plus_docs_stays_minimax(rules):
    result = route(rules, "Mu_Network/src/App.tsx", "PROJECT_SPEC.md")
    assert result["primary_type"] == "ui_frontend"
    assert result["initial_auditor"] == "minimax-m4"
    assert result["fail_closed"] is False


def test_docs_companion_does_not_elevate_config(rules):
    result = route(
        rules, "pyproject.toml", "PROJECT_SPEC.md", "README.md",
        golden_path_evidence=["tests/test_config.py: 2 passed (defaults)"],
    )
    assert result["primary_type"] == "config_wiring_simple"
    assert result["initial_auditor"] == "glm-5.3"
    assert result["fail_closed"] is False


def test_mixed_ui_and_config_fails_closed_to_minimax(rules):
    result = route(rules, "Mu_Network/src/App.tsx", "pyproject.toml")
    assert result["primary_type"] == "ui_frontend"
    assert result["initial_auditor"] == "minimax-m4"
    assert result["fail_closed"] is True
    assert "mixed surfaces" in result["fail_closed_reason"]


def test_config_plus_tests_fails_closed_to_kimi(rules):
    result = route(rules, "pyproject.toml", "tests/test_config.py")
    assert result["primary_type"] == "tests_fixtures"
    assert result["initial_auditor"] == "kimi-k3.1-pro"
    assert result["fail_closed"] is True
    assert "mixed surfaces" in result["fail_closed_reason"]


def test_unknown_path_fails_closed_to_kimi(rules):
    result = route(rules, "mystery/thing.xyz")
    assert result["primary_type"] == "unknown"
    assert result["initial_auditor"] == "kimi-k3.1-pro"
    assert result["initial_auditor_class"] == "kimi"
    assert result["rechecker"] == "qwen4-max"
    assert result["fail_closed"] is True
    assert "unknown" in result["fail_closed_reason"]
    assert result["golden_path_evidence_required"]


def test_unknown_plus_ui_fails_closed_to_kimi_with_minimax_specialist(rules):
    result = route(rules, "Mu_Network/src/App.tsx", "mystery/thing.xyz")
    assert result["primary_type"] == "unknown"
    assert result["initial_auditor"] == "kimi-k3.1-pro"
    assert result["fail_closed"] is True
    assert [s["auditor"] for s in result["specialists"]] == ["minimax-m4"]


def test_high_risk_flags_never_glm_or_minimax(rules):
    for flag in (
        "scope_uncertain", "behavior_policy", "tuning_judgment",
        "performance", "concurrency", "security", "high_risk",
    ):
        result = route(rules, "pyproject.toml", **{flag: True})
        assert result["initial_auditor"] == "kimi-k3.1-pro", flag
        assert result["initial_auditor_class"] == "kimi", flag
        assert result["rechecker"] == "qwen4-max", flag
        assert result["fail_closed"] is True, flag
        assert result["overrides"]["high_risk_flags"] == [flag]

    ui = route(rules, "Mu_Network/src/App.tsx", tuning_judgment=True)
    assert ui["initial_auditor"] == "kimi-k3.1-pro"
    assert ui["fail_closed"] is True
    assert [s["auditor"] for s in ui["specialists"]] == ["minimax-m4"]


# --------------------------------------------------------------------------- large / escalation


def test_large_change_fails_closed_to_kimi_and_flags_escalation(rules):
    paths = ["engines/engine_%02d.py" % i for i in range(25)]
    result = route(rules, *paths)
    assert result["primary_type"] == "engine_core"
    assert result["initial_auditor"] == "kimi-k3.1-pro"
    assert result["fail_closed"] is True
    assert "large change" in result["fail_closed_reason"]
    assert result["escalation_flag"] is True
    assert result["elite_recommended"] is False
    assert result["escalation_triggers"]


def test_large_docs_change_fails_closed_to_kimi_and_flags_escalation(rules):
    # HIGH-4: docs_status counts toward the large-change threshold.
    docs = ["docs/note_%02d.md" % i for i in range(25)]
    doc_result = route(
        rules, *docs,
        golden_path_evidence=["doc diff read + spec invariant test passed"],
    )
    assert doc_result["primary_type"] == "docs_status"
    assert doc_result["initial_auditor"] == "kimi-k3.1-pro"
    assert doc_result["initial_auditor_class"] == "kimi"
    assert doc_result["rechecker"] == "qwen4-max"
    assert doc_result["escalation_flag"] is True
    assert doc_result["elite_recommended"] is False
    assert doc_result["fail_closed"] is True
    assert "large change" in doc_result["fail_closed_reason"]
    # explicitly allowed repeated simple config paths below the 20-path gate are not escalated
    config_result = route(
        rules, "pyproject.toml", "requirements.txt", ".env.example",
        golden_path_evidence=["tests/test_config.py: 2 passed (defaults)"],
    )
    assert config_result["escalation_flag"] is False
    assert config_result["initial_auditor"] == "glm-5.3"
    assert config_result["fail_closed"] is False


def test_large_additive_migration_change_fails_closed_to_kimi_and_flags_escalation(rules):
    # HIGH-4: additive migrations count toward the large-change threshold.
    paths = ["db/migrations/m_%02d.sql" % i for i in range(20)]
    result = route(
        rules, *paths,
        additive_migration=True,
        golden_path_evidence=["python3 -m db.migrate status clean; init_db parity passed"],
    )
    assert result["primary_type"] == "database_additive_migration"
    assert result["initial_auditor"] == "kimi-k3.1-pro"
    assert result["initial_auditor_class"] == "kimi"
    assert result["rechecker"] == "qwen4-max"
    assert result["escalation_flag"] is True
    assert result["elite_recommended"] is False
    assert result["fail_closed"] is True
    assert "large change" in result["fail_closed_reason"]


def test_press_ui_source_guards_stay_tests_fixtures_and_studio_unknown(rules):
    # NIT-1: Press UI source guards stay tests_fixtures (Kimi, stricter than MiniMax),
    # matching D56/SKILL's test-file scope; the unused Studio/** rule is removed.
    for path in ("tests/test_press_archive_ui.py", "tests/test_press_panel_note.py"):
        result = route(rules, path)
        assert result["primary_type"] == "tests_fixtures"
        assert result["initial_auditor"] == "kimi-k3.1-pro"
    studio = route(rules, "Studio/app.tsx")
    assert studio["primary_type"] == "unknown"
    assert studio["initial_auditor"] == "kimi-k3.1-pro"
    assert studio["fail_closed"] is True


def test_refactor_repo_wide_escalates_to_elite(rules):
    result = route(rules, "engines/gotw_engine.py", refactor=True)
    assert result["initial_auditor_class"] == "elite"
    assert result["rechecker_class"] == "elite"
    assert "claude-opus-5-5" in result["initial_auditor"]
    assert result["escalation_flag"] is True
    assert result["elite_recommended"] is True
    assert any("refactor" in t for t in result["escalation_triggers"])


def test_escalate_flag_escalates_glm_and_kimi_to_elite(rules):
    for path in ("pyproject.toml", "newsroom/fact_gate.py", "Mu_Network/src/App.tsx"):
        result = route(rules, path, escalate=True)
        assert result["initial_auditor_class"] == "elite"
        assert result["escalation_flag"] is True
        assert result["elite_recommended"] is True
        assert any("escalate" in t.lower() for t in result["escalation_triggers"])


def test_ui_scope_routes_server_api_to_minimax(rules):
    default = route(rules, "server/api.py")
    assert default["initial_auditor"] == "kimi-k3.1-pro"
    assert default["primary_type"] == "api_backend"

    scoped = route(rules, "server/api.py", ui_scope=True)
    assert scoped["primary_type"] == "ui_frontend"
    assert scoped["initial_auditor"] == "minimax-m4"
    assert scoped["rechecker"] == "qwen4-max"
    assert scoped["fail_closed"] is False


def test_commit_types_include_mixed_surfaces_and_matched_rules(rules):
    result = route(
        rules,
        "newsroom/fact_gate.py",
        "Mu_Network/src/App.tsx",
        "docs/in_progress/plan.md",
    )
    types = [item["type"] for item in result["commit_types"]]
    assert types == ["newsroom_editorial", "ui_frontend", "docs_status"]
    assert result["primary_type"] == "newsroom_editorial"
    assert result["initial_auditor"] == "kimi-k3.1-pro"
    assert result["fail_closed"] is True
    assert len(result["matched_rules"]) == 3
    assert result["matched_rules"][0]["paths"] == ["newsroom/fact_gate.py"]


# --------------------------------------------------------------------------- CLI


def run_cli(*args, cwd=REPO_ROOT):
    return subprocess.run(
        [sys.executable, "-m", "tools.audit_routing", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=False,
    )


def test_cli_paths_text_and_json():
    text = run_cli("--paths", "Mu_Network/src/App.tsx")
    assert text.returncode == 0, text.stderr
    assert "ui_frontend -> minimax-m4" in text.stdout
    assert "rechecker: qwen4-max" in text.stdout
    assert "Golden-path evidence required:" in text.stdout

    js = run_cli("--paths", "engines/tuning/season_loop.py", "--json")
    assert js.returncode == 0, js.stderr
    result = json.loads(js.stdout)
    assert result["schema"] == ar.RESULT_SCHEMA
    assert result["initial_auditor"] == "kimi-k3.1-pro"
    assert result["primary_type"] == "tuning_sim"
    assert result["inputs"]["source"] == "paths"
    assert result["fail_closed"] is False


def test_cli_repeated_paths_and_flags():
    proc = run_cli(
        "--paths", "pyproject.toml", "--paths", ".env.example",
        "--golden-path", "tests/test_config.py: 2 passed",
        "--json",
    )
    assert proc.returncode == 0, proc.stderr
    result = json.loads(proc.stdout)
    assert result["inputs"]["path_count"] == 2
    assert result["initial_auditor"] == "glm-5.3"
    assert result["golden_path_evidence_supplied"] is True

    proc = run_cli("--paths", "server/api.py", "--ui-scope", "--json")
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["initial_auditor"] == "minimax-m4"

    proc = run_cli("--paths", "pyproject.toml", "--require-evidence", "--json")
    assert proc.returncode == 0, proc.stderr
    result = json.loads(proc.stdout)
    assert result["initial_auditor"] == "kimi-k3.1-pro"
    assert result["fail_closed"] is True

    proc = run_cli("--paths", "engines/gotw_engine.py", "--repo-wide", "--json")
    assert proc.returncode == 0, proc.stderr
    result = json.loads(proc.stdout)
    assert result["initial_auditor_class"] == "elite"
    assert result["escalation_flag"] is True


def test_cli_errors_usage_and_rules(tmp_path):
    no_source = run_cli("--json")
    assert no_source.returncode == 2
    assert "choose one of --paths, --commit or --diff" in no_source.stderr

    both = run_cli("--paths", "pyproject.toml", "--commit", "HEAD")
    assert both.returncode == 2
    assert "mutually exclusive" in both.stderr

    bad_rules = tmp_path / "rules.json"
    bad_rules.write_text("{not json", encoding="utf-8")
    bad = run_cli("--paths", "pyproject.toml", "--rules", str(bad_rules))
    assert bad.returncode == 2
    assert "not valid JSON" in bad.stderr

    bad_commit = run_cli("--commit", "definitely-not-a-rev")
    assert bad_commit.returncode == 2
    assert "rev-parse" in bad_commit.stderr and "failed" in bad_commit.stderr


def test_cli_malformed_rules_structure_exits_2(tmp_path, rules):
    cases = []

    bad_paths = json.loads(json.dumps(rules))
    bad_paths["large_change"]["max_paths"] = "twenty"
    cases.append(bad_paths)

    bad_bool = json.loads(json.dumps(rules))
    bad_bool["large_change"]["max_surfaces"] = True
    cases.append(bad_bool)

    bad_pattern = json.loads(json.dumps(rules))
    bad_pattern["surfaces"][0]["patterns"] = [123]
    cases.append(bad_pattern)

    bad_evidence = json.loads(json.dumps(rules))
    bad_evidence["surfaces"][0]["evidence"] = [""]
    cases.append(bad_evidence)

    for idx, rules_obj in enumerate(cases):
        path = tmp_path / ("bad_rules_%d.json" % idx)
        path.write_text(json.dumps(rules_obj), encoding="utf-8")
        proc = run_cli("--paths", "pyproject.toml", "--rules", str(path))
        assert proc.returncode == 2, proc.stdout
        assert proc.stderr.startswith("audit_routing:"), proc.stderr
        assert "Traceback" not in proc.stderr
        assert "must be" in proc.stderr or "invalid" in proc.stderr

    with pytest.raises(ar.RoutingError):
        ar.classify_paths(["pyproject.toml"], rules=cases[0])


def _git_ok(repo, *args):
    proc = subprocess.run(
        ["git", *args], cwd=str(repo), capture_output=True, text=True, check=False
    )
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip()


def _init_git_repo(repo):
    repo.mkdir()
    _git_ok(repo, "init", "-q", "-b", "main")
    _git_ok(repo, "config", "user.email", "t@example.com")
    _git_ok(repo, "config", "user.name", "t")


def test_cli_commit_on_merge_commit_diffs_first_parent(tmp_path):
    repo = tmp_path / "merge_repo"
    _init_git_repo(repo)
    (repo / "base.txt").write_text("base\n", encoding="utf-8")
    _git_ok(repo, "add", ".")
    _git_ok(repo, "commit", "-q", "-m", "base")

    _git_ok(repo, "checkout", "-q", "-b", "feature")
    (repo / "engines").mkdir()
    (repo / "engines" / "gotw_engine.py").write_text("x = 1\n", encoding="utf-8")
    _git_ok(repo, "add", ".")
    _git_ok(repo, "commit", "-q", "-m", "feature engine")

    _git_ok(repo, "checkout", "-q", "main")
    (repo / "docs").mkdir()
    (repo / "docs" / "note.md").write_text("note\n", encoding="utf-8")
    _git_ok(repo, "add", ".")
    _git_ok(repo, "commit", "-q", "-m", "main doc")

    _git_ok(repo, "merge", "--no-ff", "-q", "-m", "merge feature", "feature")
    merge_sha = _git_ok(repo, "rev-parse", "HEAD")
    assert _git_ok(repo, "rev-list", "--parents", "-n", "1", merge_sha).count(" ") == 2

    proc = run_cli("--repo", str(repo), "--commit", merge_sha, "--json")
    assert proc.returncode == 0, proc.stderr
    result = json.loads(proc.stdout)
    assert result["inputs"]["paths"] == ["engines/gotw_engine.py"]
    assert result["primary_type"] == "engine_core"
    assert result["initial_auditor"] == "kimi-k3.1-pro"
    assert result["rechecker"] == "qwen4-max"
    assert result["fail_closed"] is False


def test_cli_diff_and_commit_disable_renames_for_cross_surface_moves(tmp_path):
    repo = tmp_path / "rename_repo"
    _init_git_repo(repo)
    _git_ok(repo, "config", "diff.renames", "true")
    (repo / "engines").mkdir()
    (repo / "engines" / "gotw_engine.py").write_text("x = 1\n" * 50, encoding="utf-8")
    _git_ok(repo, "add", ".")
    _git_ok(repo, "commit", "-q", "-m", "engine")
    c1 = _git_ok(repo, "rev-parse", "HEAD")

    (repo / "Mu_Network" / "src").mkdir(parents=True)
    _git_ok(repo, "mv", "engines/gotw_engine.py", "Mu_Network/src/gotw_engine.py")
    _git_ok(repo, "commit", "-q", "-m", "move engine to ui")
    c2 = _git_ok(repo, "rev-parse", "HEAD")

    expected_paths = {"engines/gotw_engine.py", "Mu_Network/src/gotw_engine.py"}
    commit_result = json.loads(
        run_cli("--repo", str(repo), "--commit", c2, "--json").stdout
    )
    diff_proc = run_cli("--repo", str(repo), "--diff", "%s..%s" % (c1, c2), "--json")
    assert diff_proc.returncode == 0, diff_proc.stderr
    diff_result = json.loads(diff_proc.stdout)
    for result in (commit_result, diff_result):
        assert set(result["inputs"]["paths"]) == expected_paths
        assert result["primary_type"] == "engine_core"
        assert result["initial_auditor"] == "kimi-k3.1-pro"
        assert result["rechecker"] == "qwen4-max"
        assert [s["auditor"] for s in result["specialists"]] == ["minimax-m4"]
        assert result["fail_closed"] is True

    # engines -> docs rename likewise keeps the old engine surface (Kimi primary, docs companion).
    _git_ok(repo, "checkout", "-q", "-b", "docs_move", c1)
    (repo / "docs").mkdir()
    _git_ok(repo, "mv", "engines/gotw_engine.py", "docs/gotw_engine.md")
    _git_ok(repo, "commit", "-q", "-m", "move engine to docs")
    c3 = _git_ok(repo, "rev-parse", "HEAD")
    docs_result = json.loads(
        run_cli("--repo", str(repo), "--diff", "%s..%s" % (c1, c3), "--json").stdout
    )
    assert set(docs_result["inputs"]["paths"]) == {
        "engines/gotw_engine.py", "docs/gotw_engine.md"
    }
    assert docs_result["primary_type"] == "engine_core"
    assert docs_result["initial_auditor"] == "kimi-k3.1-pro"


def test_cli_rejects_git_option_injection_and_unresolvable_revisions(tmp_path):
    repo = tmp_path / "inject_repo"
    _init_git_repo(repo)
    (repo / "a.txt").write_text("a\n", encoding="utf-8")
    _git_ok(repo, "add", ".")
    _git_ok(repo, "commit", "-q", "-m", "first")

    pwned = tmp_path / "pwned.txt"
    for flag in ("--diff=--output=%s" % pwned, "--commit=--output=%s" % pwned):
        proc = run_cli("--repo", str(repo), flag, "--json")
        assert proc.returncode == 2, proc.stdout
        assert proc.stderr.startswith("audit_routing:"), proc.stderr
        assert "Traceback" not in proc.stderr
        assert not pwned.exists()

    bad_endpoint = run_cli(
        "--repo", str(repo), "--diff", "HEAD..definitely-not-a-rev", "--json"
    )
    assert bad_endpoint.returncode == 2
    assert bad_endpoint.stderr.startswith("audit_routing:"), bad_endpoint.stderr
    assert "rev-parse" in bad_endpoint.stderr
    assert "Traceback" not in bad_endpoint.stderr
    assert not pwned.exists()


def test_cli_commit_and_diff_inputs_read_only(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args):
        proc = subprocess.run(
            ["git", *args], cwd=str(repo), capture_output=True, text=True, check=False
        )
        assert proc.returncode == 0, proc.stderr
        return proc.stdout.strip()

    git("init", "-q", "-b", "main")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "t")

    (repo / "Mu_Network").mkdir()
    (repo / "Mu_Network" / "App.tsx").write_text("export default 1;\n", encoding="utf-8")
    (repo / "pyproject.toml").write_text("[project]\nname = 'x'\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-q", "-m", "first")
    first = git("rev-parse", "HEAD")

    (repo / "engines").mkdir()
    (repo / "engines" / "gotw_engine.py").write_text("x = 1\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-q", "-m", "second")
    second = git("rev-parse", "HEAD")

    root = run_cli("--repo", str(repo), "--commit", first, "--json")
    assert root.returncode == 0, root.stderr
    root_result = json.loads(root.stdout)
    assert root_result["inputs"]["source"] == "commit"
    assert root_result["inputs"]["commit"] == first
    assert set(root_result["inputs"]["paths"]) == {"Mu_Network/App.tsx", "pyproject.toml"}
    assert root_result["primary_type"] == "ui_frontend"
    assert root_result["fail_closed"] is True  # mixed UI + config

    diff = run_cli("--repo", str(repo), "--diff", "%s..%s" % (first, second), "--json")
    assert diff.returncode == 0, diff.stderr
    diff_result = json.loads(diff.stdout)
    assert diff_result["inputs"]["source"] == "diff"
    assert diff_result["inputs"]["paths"] == ["engines/gotw_engine.py"]
    assert diff_result["initial_auditor"] == "kimi-k3.1-pro"
    assert diff_result["fail_closed"] is False

    # read-only: the classifier did not alter the worktree or index
    assert git("status", "--porcelain") == ""
    assert git("rev-parse", "HEAD") == second
