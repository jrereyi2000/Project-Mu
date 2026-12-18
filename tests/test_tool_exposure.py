"""Offline tests for C3 selective tool exposure / per-article-type budgets (Spike 5, M-5736)."""
import dataclasses
import json
import os
import unittest
from unittest import mock

from newsroom.tool_loop import research_bundles as rb
from newsroom.tool_loop import tool_exposure as te
from newsroom.tool_loop import tool_result_budget as tb

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _article_types():
    with open(os.path.join(ROOT, "newsroom", "config", "article_types.json"), "r", encoding="utf-8") as fh:
        return json.load(fh)["article_types"]


def _catalog():
    from newsroom import db_tools, fantasy_tools

    base = [obj for _name, obj in sorted(vars(db_tools).items())
            if hasattr(obj, "name") and hasattr(obj, "description") and hasattr(obj, "func")]
    fantasy = list(fantasy_tools.FANTASY_TOOLS)
    bundles = rb.bundle_tools()
    return base, fantasy, bundles


class FakeTool:
    def __init__(self, name, description=""):
        self.name = name
        self.description = description or f"Fake tool {name}."

    def __call__(self, *args, **kwargs):
        return "{}"


def _minimal_config(**overrides):
    cfg = {
        "version": "v1",
        "default_mode": "full",
        "max_tools_default": 10,
        "fallback_policy": "full_on_over_budget",
        "core_tools": ["core_tool"],
        "search_mechanism": {"enabled": False, "tool": te.TOOL_SEARCH_TOOL_NAME, "max_results": 8},
        "type_fallbacks": {},
        "type_overrides": {},
        "type_budgets": {},
    }
    cfg.update(overrides)
    return cfg


class ConfigAndFullModeTests(unittest.TestCase):
    def test_shipped_config_is_valid_and_full_is_default(self):
        cfg = te.load_exposure_config()
        self.assertEqual(cfg["default_mode"], "full")
        base, fantasy, bundles = _catalog()
        all_tools = base + fantasy + bundles
        known = [te.tool_name(t) for t in all_tools]
        errors = te.validate_exposure_config(cfg, known, article_type_ids=_article_types().keys())
        self.assertEqual(errors, [])

    def test_full_mode_returns_every_tool_in_original_order(self):
        base, fantasy, _bundles = _catalog()
        pool = base + fantasy
        info = {"id": "TRADE_GRADES", **_article_types()["TRADE_GRADES"]}
        plan = te.select_tools(pool, info, mode="full")
        self.assertEqual(plan.mode, "full")
        self.assertEqual(plan.tool_names, [te.tool_name(t) for t in pool])
        self.assertEqual(plan.omitted_count, 0)
        self.assertIsNone(plan.fallback_reason)
        # default mode from config is full as well
        plan_default = te.select_tools(pool, info)
        self.assertEqual(plan_default.mode, "full")
        self.assertEqual(plan_default.tool_names, plan.tool_names)
        with self.assertRaises(ValueError):
            te.select_tools(pool, info, mode="bogus")


class SelectiveExposureTests(unittest.TestCase):
    def setUp(self):
        self.cfg = te.load_exposure_config()
        self.article_types = _article_types()
        self.base, self.fantasy, self.bundles = _catalog()
        self.pool = self.base + self.bundles

    def test_trade_grades_selective_is_deterministic_covered_and_budgeted(self):
        info = {"id": "TRADE_GRADES", **self.article_types["TRADE_GRADES"]}
        plan = te.select_tools(self.pool, info, config=self.cfg, mode="selective")
        self.assertEqual(plan.mode, "selective")
        self.assertIsNone(plan.fallback_reason)
        self.assertLessEqual(len(plan.tool_names), plan.budget)
        self.assertGreater(plan.omitted_count, 0)
        for name in ("get_league_transactions", "get_player_contract", "get_team_cap_sheet",
                     "get_player_season_stats", "get_team_context", "get_season_standings"):
            self.assertIn(name, plan.required_names)
            self.assertIn(name, plan.tool_names)
        core = [n for n in self.cfg["core_tools"] if n in plan.tool_names]
        self.assertEqual(plan.tool_names[:len(core)], core)
        self.assertEqual(plan.tool_names[-1], te.TOOL_SEARCH_TOOL_NAME)
        self.assertEqual(plan.tool_names[-2], te.CALL_RESEARCH_TOOL_NAME)
        self.assertEqual(plan.call_tool_name, te.CALL_RESEARCH_TOOL_NAME)
        required_segment = plan.tool_names[len(core):-2]
        self.assertEqual(required_segment, sorted(required_segment))
        again = te.select_tools(self.pool, info, config=self.cfg, mode="selective")
        self.assertEqual(plan.tool_names, again.tool_names)
        self.assertEqual(plan.to_dict(), again.to_dict())

    def test_every_article_type_exposes_all_required_tools_or_falls_back_full(self):
        fallback_types = []
        selective_plans = 0
        all_names = [te.tool_name(t) for t in self.pool]
        for tid, info in self.article_types.items():
            pool = list(self.pool)
            if tid.upper().startswith("FANTASY_"):
                pool += self.fantasy
            plan = te.select_tools(pool, {"id": tid, **info}, config=self.cfg, mode="selective")
            if plan.fallback_reason:
                fallback_types.append(tid)
                self.assertEqual(plan.mode, "full")
                self.assertEqual(plan.tool_names, [te.tool_name(t) for t in pool])
            else:
                selective_plans += 1
                self.assertEqual(plan.mode, "selective")
                for name in plan.required_names:
                    self.assertIn(name, plan.tool_names, tid)
                self.assertLessEqual(len(plan.tool_names), plan.budget, tid)
                self.assertIsNone(plan.fallback_reason, tid)
                # required tools are not duplicated in tool_names
                self.assertEqual(len(plan.tool_names), len(set(plan.tool_names)), tid)
        self.assertIn("FRANCHISE_STATE_OF_THE_UNION", fallback_types)
        self.assertGreaterEqual(selective_plans, len(self.article_types) - len(fallback_types))

    def test_fallback_metric_types_get_curated_tools(self):
        info = {"id": "MACRO_SLATE_RECAP", **self.article_types["MACRO_SLATE_RECAP"]}
        plan = te.select_tools(self.pool, info, config=self.cfg, mode="selective")
        self.assertEqual(plan.mode, "selective")
        for name in ("get_weekly_slate", "get_season_standings", "get_game_recap_bundle"):
            self.assertIn(name, plan.required_names)
            self.assertIn(name, plan.tool_names)
        self.assertIn(te.TOOL_SEARCH_TOOL_NAME, plan.tool_names)

    def test_fantasy_type_pool_gets_fantasy_tools_only_when_available(self):
        info = {"id": "FANTASY_START_SIT", **self.article_types["FANTASY_START_SIT"]}
        plan_with = te.select_tools(self.pool + self.fantasy, info, config=self.cfg, mode="selective")
        self.assertEqual(plan_with.mode, "selective")
        self.assertIn("get_fantasy_rankings", plan_with.tool_names)
        self.assertNotIn("get_team_context", plan_with.tool_names)
        # Without fantasy tools in the pool the required fantasy tools are unsupported -> explicit full fallback
        plan_without = te.select_tools(self.pool, info, config=self.cfg, mode="selective")
        self.assertEqual(plan_without.mode, "full")
        self.assertIn("required_tool_unavailable", plan_without.fallback_reason)
        self.assertTrue(plan_without.unsupported_required)

    def test_no_article_type_info_falls_back_full(self):
        plan = te.select_tools(self.pool, None, config=self.cfg, mode="selective")
        self.assertEqual(plan.mode, "full")
        self.assertEqual(plan.fallback_reason, "no_article_type_info")
        bare = te.select_tools(self.pool, "UNKNOWN_TYPE", config=self.cfg, mode="selective")
        self.assertEqual(bare.mode, "full")
        self.assertEqual(bare.fallback_reason, "article_type_definition_missing")


class CustomConfigTests(unittest.TestCase):
    def setUp(self):
        self.tools = [FakeTool("core_tool"), FakeTool("get_req_tool"),
                      FakeTool("get_extra_tool"), FakeTool("hidden_tool")]
        self.info = {"id": "CUSTOM", "directive": "Always call get_req_tool for this article."}

    def test_overrides_add_and_remove(self):
        cfg = _minimal_config(type_overrides={"CUSTOM": {"add": ["get_extra_tool"], "remove": []}})
        plan = te.select_tools(self.tools, self.info, config=cfg, mode="selective")
        self.assertEqual(plan.mode, "selective")
        self.assertEqual(plan.tool_names, ["core_tool", "get_extra_tool", "get_req_tool"])
        self.assertIsNone(plan.fallback_reason)
        removed = _minimal_config(type_overrides={"CUSTOM": {"add": [], "remove": ["get_req_tool"]}})
        plan2 = te.select_tools(self.tools, self.info, config=removed, mode="selective")
        self.assertEqual(plan2.tool_names, ["core_tool"])

    def test_missing_required_tool_falls_back_full_explicitly(self):
        cfg = _minimal_config()
        plan = te.select_tools([FakeTool("core_tool")], self.info, config=cfg, mode="selective")
        self.assertEqual(plan.mode, "full")
        self.assertEqual(plan.tool_names, ["core_tool"])
        self.assertEqual(plan.unsupported_required, ["get_req_tool"])
        self.assertIn("required_tool_unavailable", plan.fallback_reason)

    def test_budget_exceeded_falls_back_full_never_drops_required(self):
        cfg = _minimal_config(max_tools_default=1)
        plan = te.select_tools(self.tools, self.info, config=cfg, mode="selective")
        self.assertEqual(plan.mode, "full")
        self.assertEqual(plan.tool_names, [t.name for t in self.tools])
        self.assertEqual(plan.fallback_reason, "required_2_exceeds_budget_1")
        self.assertEqual(plan.omitted_count, 0)
        # type_budgets overrides max_tools_default
        cfg2 = _minimal_config(max_tools_default=10, type_budgets={"CUSTOM": 1})
        plan2 = te.select_tools(self.tools, self.info, config=cfg2, mode="selective")
        self.assertEqual(plan2.mode, "full")
        self.assertEqual(plan2.fallback_reason, "required_2_exceeds_budget_1")
        cfg3 = _minimal_config(max_tools_default=1, type_budgets={"CUSTOM": 3})
        plan3 = te.select_tools(self.tools, self.info, config=cfg3, mode="selective")
        self.assertEqual(plan3.mode, "selective")
        self.assertEqual(plan3.tool_names, ["core_tool", "get_req_tool"])

    def test_search_mechanism_enabled_added_last_and_extra_tools(self):
        cfg = _minimal_config(search_mechanism={"enabled": True, "tool": te.TOOL_SEARCH_TOOL_NAME, "max_results": 8})
        plan = te.select_tools(self.tools, self.info, config=cfg, mode="selective",
                               extra_tools=["hidden_tool"])
        self.assertEqual(plan.tool_names[-1], te.TOOL_SEARCH_TOOL_NAME)
        self.assertIn("hidden_tool", plan.tool_names)
        self.assertEqual(plan.search_tool_name, te.TOOL_SEARCH_TOOL_NAME)

    def test_unavailable_configured_search_tool_falls_back_full(self):
        cfg = _minimal_config(search_mechanism={"enabled": True, "tool": "missing_search_tool", "max_results": 8})
        plan = te.select_tools(self.tools, self.info, config=cfg, mode="selective")
        self.assertEqual(plan.mode, "full")
        self.assertIn("search_tool_unavailable", plan.fallback_reason)

    def test_validate_config_catches_bad_names_and_budgets(self):
        base, fantasy, bundles = _catalog()
        known = [te.tool_name(t) for t in base + fantasy + bundles]
        bad = _minimal_config(core_tools=["no_such_tool"], max_tools_default=0,
                              type_fallbacks={"TRADE_GRADES": ["nope"]},
                              type_overrides={"TRADE_GRADES": {"add": ["nope2"]}},
                              type_budgets={"TRADE_GRADES": -1})
        errors = te.validate_exposure_config(bad, known, article_type_ids=_article_types().keys())
        joined = " | ".join(errors)
        self.assertIn("no_such_tool", joined)
        self.assertIn("max_tools_default", joined)
        self.assertIn("nope", joined)
        self.assertIn("type_budgets", joined)


class DiscoveryAndSearchTests(unittest.TestCase):
    def setUp(self):
        self.base, self.fantasy, self.bundles = _catalog()
        self.pool = self.base + self.bundles
        self.cfg = te.load_exposure_config()
        self.info = {"id": "TRADE_GRADES", **_article_types()["TRADE_GRADES"]}
        te.reset_tool_catalog()

    def tearDown(self):
        te.reset_tool_catalog()

    def test_grant_discovered_tools_within_and_over_budget(self):
        plan = te.select_tools(self.pool, self.info, config=self.cfg, mode="selective")
        hidden = [te.tool_name(t) for t in self.pool if te.tool_name(t) not in plan.tool_names]
        self.assertGreaterEqual(len(hidden), 2)
        room = (plan.budget or len(plan.tool_names)) - len(plan.tool_names)
        self.assertGreaterEqual(room, 1)
        granted = te.grant_discovered_tools(plan, [hidden[0], "unknown_tool"], self.pool)
        self.assertEqual(granted.mode, "selective")
        self.assertIn(hidden[0], granted.tool_names)
        self.assertEqual(len(granted.tool_names), len(plan.tool_names) + 1)
        self.assertNotIn("unknown_tool", granted.tool_names)
        # no-op when already present / full plan
        self.assertEqual(te.grant_discovered_tools(granted, [hidden[0]], self.pool).tool_names,
                         granted.tool_names)
        full = te.select_tools(self.pool, self.info, config=self.cfg, mode="full")
        self.assertIs(te.grant_discovered_tools(full, [hidden[0]], self.pool), full)
        # over budget -> full fallback explicit
        if room >= 2:
            over = te.grant_discovered_tools(plan, hidden[:2], self.pool)
        else:
            over = granted and te.grant_discovered_tools(granted, hidden[1:2], self.pool)
        self.assertEqual(over.mode, "full")
        self.assertIn("discovery_exceeds_budget", over.fallback_reason)
        self.assertEqual(over.tool_names, [te.tool_name(t) for t in self.pool])

    def test_resolve_selected_tools_injects_search_mechanism(self):
        plan = te.select_tools(self.pool, self.info, config=self.cfg, mode="selective")
        resolved = te.resolve_selected_tools(plan, self.pool)
        names = [te.tool_name(t) for t in resolved]
        self.assertEqual(names, plan.tool_names)
        self.assertEqual(names[-1], te.TOOL_SEARCH_TOOL_NAME)
        with self.assertRaises(KeyError):
            te.resolve_selected_tools(dataclasses.replace(plan, tool_names=["not_real"]), self.pool)

    def test_search_catalog_finds_tools_and_is_bounded(self):
        all_tools = self.base + self.fantasy + self.bundles
        te.register_tool_catalog(all_tools)
        payload = json.loads(te.search_tool_result("game box score", limit=3))
        self.assertEqual(payload["tool"], te.TOOL_SEARCH_TOOL_NAME)
        self.assertEqual(payload["matches"][0]["name"], "get_game_box_score")
        self.assertLessEqual(len(payload["matches"]), 3)
        self.assertEqual(payload["total_available"], len(all_tools))
        self.assertIn("hint", payload)
        empty = json.loads(te.search_tool_result("", limit=5))
        self.assertEqual(len(empty["matches"]), 5)
        names = [m["name"] for m in empty["matches"]]
        self.assertEqual(names, sorted(names))
        none = json.loads(te.search_tool_result("zzzz_not_a_tool_qqqq", limit=5))
        self.assertEqual(none["matches"], [])
        # limit clamped to configured max_results (8)
        capped = json.loads(te.search_tool_result("get", limit=50))
        self.assertLessEqual(len(capped["matches"]), 8)
        # @tool wrapper uses the registered catalog
        wrapped = json.loads(te.search_research_tools.func("team injury report", 2))
        self.assertTrue(wrapped["matches"])
        self.assertTrue(any("injury" in m["name"] or "injury" in m["description"].lower()
                            for m in wrapped["matches"]))

    def test_search_without_registered_catalog_is_explicit_error(self):
        payload = json.loads(te.search_tool_result("anything"))
        self.assertEqual(payload["error"], "no_tool_catalog_registered")


class AuditFixRegressionTests(unittest.TestCase):
    """Regressions for audit M-5795 (MED-6, MED-7, LOW-1, LOW-4)."""

    def test_playoff_override_tools_are_scanned(self):
        cfg = te.load_exposure_config()
        base, fantasy, bundles = _catalog()
        pool = base + bundles
        overrides = te.load_playoff_overrides()
        article_types = _article_types()
        slate = te.select_tools(
            pool, {"id": "SLATE_LOOKAHEAD_PREDICTIONS", **article_types["SLATE_LOOKAHEAD_PREDICTIONS"]},
            config=cfg, mode="selective", week=19, playoff_overrides=overrides,
        )
        self.assertEqual(slate.mode, "selective")
        self.assertIn("get_defense_special_teams_leaders", slate.required_names)
        self.assertIn("get_player_season_stats", slate.required_names)
        super_bowl = te.select_tools(
            pool, {"id": "SUPER_BOWL_CONTENDER_BLUEPRINT", **article_types["SUPER_BOWL_CONTENDER_BLUEPRINT"]},
            config=cfg, mode="selective", week=20, playoff_overrides=overrides,
        )
        self.assertIn("get_team_season_schedule", super_bowl.required_names)
        self.assertIn("get_weekly_slate", super_bowl.required_names)

    def test_compiled_prompts_name_only_exposed_or_explicitly_marked_tools(self):
        import glob
        from unittest import mock
        from newsroom.swarm_dispatcher import SwarmDispatcher
        from newsroom import db_tools, personas as persona_lib

        cfg = te.load_exposure_config()
        base, fantasy, bundles = _catalog()
        all_known = base + fantasy + bundles
        article_types = _article_types()
        config_dir = os.path.join(ROOT, "newsroom", "config")

        dispatcher = object.__new__(SwarmDispatcher)
        dispatcher.db = type("OfflineDB", (), {"db_conn_info": "offline"})()
        dispatcher.debug_mode = False
        dispatcher.personas_data = persona_lib.load_personas(os.path.join(config_dir, "agent_personas.json"))
        dispatcher.article_structure_directives = json.load(
            open(os.path.join(config_dir, "article_structure_directives.json")))
        dispatcher.fantasy_writers = json.load(
            open(os.path.join(config_dir, "fantasy_writers.json"))).get("writers", {})
        dispatcher.curatorial_autonomy_directives = json.load(
            open(os.path.join(config_dir, "curatorial_autonomy_directives.json")))
        dispatcher.article_types_data = article_types
        dispatcher.playoff_overrides = json.load(
            open(os.path.join(config_dir, "playoff_overrides.json")))["playoff_overrides"]
        dispatcher.tools = base

        def check_type(tid, info, week):
            pool = list(base + bundles)
            if str(tid).upper().startswith("FANTASY_"):
                pool += fantasy
            plan = te.select_tools(
                pool, {"id": tid, **info}, config=cfg, mode="selective",
                week=week, playoff_overrides=dispatcher.playoff_overrides,
            )
            selected_tools = te.make_selective_toolset(plan, pool)
            dispatcher.tools_for = lambda article_type=None, mode="full", _sel=selected_tools: list(_sel)
            archetype = ("LOCAL_BEAT_REPORTER"
                         if "LOCAL_BEAT_REPORTER" in [w.upper() for w in info.get("allowed_writers", [])]
                         else "BARNWELL")
            with mock.patch("psycopg.connect", side_effect=RuntimeError("offline")):
                compiled = dispatcher.compile_agent_prompt(
                    "offline-agent", archetype, "memory", "@off", "Offline", 17 if archetype == "LOCAL_BEAT_REPORTER" else None,
                    {}, 2036, week, "ARTICLE", tid,
                )
            annotated = te.annotate_compiled_prompt(compiled, plan, all_known)
            combined = annotated["system_instruction"] + "\n" + annotated["task_instruction"]
            marker_part = ""
            if te.PROMPT_UNAVAILABLE_MARKER in combined:
                marker_part = combined.split(te.PROMPT_UNAVAILABLE_MARKER, 1)[1]
            exposed = set(plan.tool_names)
            for name in te.prompt_tool_names(combined, all_known):
                if name in exposed:
                    continue
                self.assertIn(name, marker_part,
                              f"{tid} week {week}: prompt names {name} which is neither exposed nor marked unavailable")
            return plan, annotated, marker_part

        for tid, info in article_types.items():
            check_type(tid, info, 11)
        override_weeks = [
            ("SLATE_LOOKAHEAD_PREDICTIONS", 19),
            ("SINGLE_GAME_SCHEMATIC_AUTOPSY", 20),
            ("AWARDS_TRACKER", 21),
            ("SUPER_BOWL_CONTENDER_BLUEPRINT", 20),
        ]
        for tid, week in override_weeks:
            plan, annotated, marker_part = check_type(tid, article_types[tid], week)
            self.assertIn(plan.mode, ("selective", "full"))
            # A beat-writer prompt names tools selective mode hides; they must be marked.
        local_plan, _local_prompt, local_marker = check_type(
            "LOCAL_POSTGAME_REPORT_CARD", article_types["LOCAL_POSTGAME_REPORT_CARD"], 11)
        self.assertEqual(local_plan.mode, "selective")
        self.assertTrue(local_marker)
        self.assertIn("get_press_conference", local_marker)

    def test_search_then_call_found_tool_through_the_selective_toolset(self):
        from langchain_core.tools import StructuredTool

        def make_tool(name, text):
            def inner(team_identifier: str = "") -> str:
                return json.dumps({"tool": name, "team": team_identifier, "value": text})
            return StructuredTool.from_function(func=inner, name=name, description=f"{name} alpha value tool")

        core = make_tool("core_tool", "CORE")
        found = make_tool("get_alpha_value", "ALPHA-RESULT-42")
        other = make_tool("get_beta_value", "BETA")
        all_tools = [core, found, other]
        cfg = _minimal_config(
            core_tools=["core_tool"], max_tools_default=10,
            search_mechanism={"enabled": True, "tool": te.TOOL_SEARCH_TOOL_NAME,
                              "call_tool": te.CALL_RESEARCH_TOOL_NAME, "max_results": 8},
        )
        plan = te.select_tools(all_tools, {"id": "CUSTOM", "directive": "Use core_tool."},
                               config=cfg, mode="selective")
        self.assertEqual(plan.mode, "selective")
        self.assertNotIn("get_alpha_value", plan.tool_names)
        self.assertIn(te.CALL_RESEARCH_TOOL_NAME, plan.tool_names)
        evidence_blocks = []
        capture = {}
        tools = te.make_selective_toolset(plan, all_tools, evidence_blocks=evidence_blocks, capture=capture)
        chat_tools = {t.name: t for t in tools}
        self.assertIn(te.TOOL_SEARCH_TOOL_NAME, chat_tools)
        self.assertIn(te.CALL_RESEARCH_TOOL_NAME, chat_tools)

        class ScriptedChat:
            def __init__(self, tool_map):
                self.tool_map = tool_map
                self.received = None

            def send_message(self, _prompt):
                search_raw = self.tool_map[te.TOOL_SEARCH_TOOL_NAME].func("alpha value", 5)
                payload = json.loads(search_raw)
                found_name = payload["matches"][0]["name"]
                self.received = self.tool_map[te.CALL_RESEARCH_TOOL_NAME].func(
                    found_name, json.dumps({"team_identifier": "Patriots"}))
                return type("Resp", (), {"text": f"Found: {self.received}", "candidates": []})()

        chat = ScriptedChat(chat_tools)
        response = chat.send_message("task")
        self.assertEqual(json.loads(chat.received)["value"], "ALPHA-RESULT-42")
        self.assertIn("ALPHA-RESULT-42", response.text)
        self.assertTrue(any("get_alpha_value" in b and "ALPHA-RESULT-42" in b for b in evidence_blocks))
        self.assertEqual(capture["tool_calls"][0]["name"], "get_alpha_value")
        # unknown tool and bad args are explicit errors, never unhandled exceptions
        proxy = chat_tools[te.CALL_RESEARCH_TOOL_NAME].func
        self.assertEqual(json.loads(proxy("get_missing", "{}"))["error"], "unknown_tool")
        self.assertEqual(json.loads(proxy("get_alpha_value", "[1,2]"))["error"], "invalid_args")

    def test_per_article_catalogs_are_isolated(self):
        t1 = te.ToolCatalog([FakeTool("get_alpha_special", "alpha only")])
        t2 = te.ToolCatalog([FakeTool("get_beta_special", "beta only")])
        search1 = t1.make_search_tool()
        search2 = t2.make_search_tool()
        r1 = json.loads(search1.func("special", 5))
        r2 = json.loads(search2.func("special", 5))
        self.assertEqual([m["name"] for m in r1["matches"]], ["get_alpha_special"])
        self.assertEqual(r1["total_available"], 1)
        self.assertEqual([m["name"] for m in r2["matches"]], ["get_beta_special"])
        self.assertEqual(r2["total_available"], 1)
        # Both catalogs stay alive at once and neither leaks into the other or the global.
        self.assertEqual([m["name"] for m in json.loads(search1.func("special", 5))["matches"]],
                         ["get_alpha_special"])
        self.assertNotIn("get_alpha_special", t2.names())

    def test_validate_config_checks_call_tool(self):
        base, fantasy, bundles = _catalog()
        known = [te.tool_name(t) for t in base + fantasy + bundles]
        bad = _minimal_config(search_mechanism={
            "enabled": True, "tool": te.TOOL_SEARCH_TOOL_NAME, "call_tool": "no_such_call", "max_results": 8,
        })
        errors = te.validate_exposure_config(bad, known)
        self.assertTrue(any("call_tool" in e and "no_such_call" in e for e in errors), errors)
        good = _minimal_config(core_tools=[known[0]], search_mechanism={
            "enabled": True, "tool": te.TOOL_SEARCH_TOOL_NAME, "call_tool": te.CALL_RESEARCH_TOOL_NAME,
            "max_results": 8,
        })
        self.assertEqual(te.validate_exposure_config(good, known), [])


class _AgentFakeClient:
    """Minimal Go-transport client for driving SwarmDispatcher._execute_agent offline."""

    def __init__(self, on_send):
        self._on_send = on_send
        self.chats = self
        self.config = None
        self.declarations = []
        self.tool_map = {}

    def create(self, **kwargs):
        self.config = kwargs["config"]
        return self

    def send_message(self, prompt):
        from google.genai import types

        self.declarations = [
            types.FunctionDeclaration.from_callable_with_api_option(callable=f)
            for f in self.config.tools
        ]
        self.tool_map = {f.__name__: f for f in self.config.tools}
        self._on_send(self.tool_map, self)
        return type("Resp", (), {"text": "# Headline\n\nBody.", "candidates": [], "usage_metadata": None})()


def _agent_prompt(**extra):
    base = {
        "display_name": "Tester", "handle": "TESTER", "content_type": "ARTICLE",
        "article_type": "MACRO_SLATE_RECAP", "article_type_name": "Slate Recap", "slot": "Hero Slot",
        "system_instruction": "Write like a columnist.", "task_instruction": "Write the recap.",
        "archetype": "TESTER",
    }
    base.update(extra)
    return base


def _agent_dispatcher(tools):
    from newsroom.swarm_dispatcher import SwarmDispatcher

    dispatcher = SwarmDispatcher(debug_mode=False)
    dispatcher.tools_for = lambda *a, **k: list(tools)
    dispatcher._ballot_brief = lambda *a, **k: None
    return dispatcher


class AuditM5917RegressionTests(unittest.TestCase):
    """Regressions for audit-cp recheck M-5917 (F1, F2, F7)."""

    def test_dispatcher_offers_real_names_descriptions_and_calls_proxy_and_expand(self):
        import re
        from langchain_core.tools import tool

        @tool
        def core_tool(query: str = "") -> str:
            """Core research tool."""
            return json.dumps({"core": query})

        @tool
        def get_alpha_value(team_identifier: str = "") -> str:
            """Alpha value tool."""
            return "ALPHA-" + ("x" * 9000)

        all_tools = [core_tool, get_alpha_value]
        cfg = _minimal_config(
            core_tools=["core_tool"], max_tools_default=10,
            search_mechanism={"enabled": True, "tool": te.TOOL_SEARCH_TOOL_NAME,
                              "call_tool": te.CALL_RESEARCH_TOOL_NAME, "max_results": 8},
        )
        plan = te.select_tools(all_tools, {"id": "CUSTOM", "directive": "Use core_tool."},
                               config=cfg, mode="selective")
        self.assertEqual(plan.mode, "selective")
        store = tb.ToolResultStore()
        tools = te.make_selective_toolset(plan, all_tools, store=store) + [tb.make_expand_tool(store)]

        captured = {}

        def on_send(tool_map, client):
            search = json.loads(tool_map[te.TOOL_SEARCH_TOOL_NAME](query="alpha value", limit=5))
            found = search["matches"][0]["name"]
            self.assertEqual(found, "get_alpha_value")
            call_out = tool_map[te.CALL_RESEARCH_TOOL_NAME](
                name=found, args=json.dumps({"team_identifier": "Patriots"}))
            self.assertIn(tb.TRUNCATION_MARKER_PREFIX, call_out)
            match = re.search(r'call_id="([^"]+)"', call_out)
            self.assertIsNotNone(match)
            expanded = json.loads(tool_map[tb.EXPAND_TOOL_NAME](
                call_id=match.group(1), offset=0, limit=50))
            captured["call_out"] = call_out
            captured["expanded"] = expanded

        client = _AgentFakeClient(on_send)
        dispatcher = _agent_dispatcher(tools)
        capture = {}
        with mock.patch("db.llm_usage.UsageMeter.record"):
            dispatcher._execute_agent(
                _agent_prompt(), 2036, 11, None, live=True, model="glm-5.3-flash",
                save_to_db=False, client=client, capture=capture)

        names = [d.name for d in client.declarations]
        self.assertEqual(names, list(plan.tool_names) + [tb.EXPAND_TOOL_NAME])
        self.assertIn(te.TOOL_SEARCH_TOOL_NAME, names)
        self.assertIn(te.CALL_RESEARCH_TOOL_NAME, names)
        for decl in client.declarations:
            self.assertTrue((decl.description or "").strip(), decl.name)
        self.assertEqual(captured["expanded"]["returned_chars"], 50)
        self.assertEqual(captured["expanded"]["text"], "ALPHA-" + "x" * 44)

    def test_proxied_call_logged_once_under_inner_name_and_failure_not_in_evidence(self):
        import contextlib
        import io
        from langchain_core.tools import tool
        from newsroom import groundedness

        pc_text = (
            "Dan Coach: Week 10 vs Jets\nOPENING: We played hard.\nQ: And the line?\n"
            "A: Our line was outstanding tonight and I told them so."
        )

        @tool
        def core_tool(query: str = "") -> str:
            """Core research tool."""
            return json.dumps({"core": query})

        @tool
        def get_press_conference(team_identifier: str) -> str:
            """Press conference."""
            return pc_text

        @tool
        def get_boom(n: int = 0) -> str:
            """Fails."""
            raise RuntimeError("db down")

        all_tools = [core_tool, get_press_conference, get_boom]
        cfg = _minimal_config(
            core_tools=["core_tool"], max_tools_default=10,
            search_mechanism={"enabled": True, "tool": te.TOOL_SEARCH_TOOL_NAME,
                              "call_tool": te.CALL_RESEARCH_TOOL_NAME, "max_results": 8},
        )
        plan = te.select_tools(all_tools, {"id": "CUSTOM", "directive": "Use core_tool."},
                               config=cfg, mode="selective")
        evidence_passed = []
        capture = {}
        tools = te.make_selective_toolset(
            plan, all_tools, evidence_blocks=evidence_passed, capture=capture)

        def on_send(tool_map, client):
            tool_map[te.CALL_RESEARCH_TOOL_NAME](
                name="get_press_conference", args='{"team_identifier":"NE"}')

        client = _AgentFakeClient(on_send)
        dispatcher = _agent_dispatcher(tools)
        buf = io.StringIO()
        with mock.patch("db.llm_usage.UsageMeter.record"), contextlib.redirect_stdout(buf):
            dispatcher._execute_agent(
                _agent_prompt(), 2036, 11, None, live=True, model="glm-5.3-flash",
                save_to_db=False, client=client, capture=capture)
        entries = capture["tool_calls"]
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["name"], "get_press_conference")
        self.assertEqual(entries[0]["args"], {"team_identifier": "NE"})
        self.assertIsNone(entries[0]["error"])
        self.assertIn("Total Database Tool Calls: 1", buf.getvalue())
        self.assertEqual(evidence_passed, [])  # the dispatcher wrapper owns the one entry

        # Gate on (capture=None): one evidence block under the inner tool; a raising tool adds none.
        gate_seen = {}

        def fake_gate(chat, text, evidence, rewrites, **kwargs):
            gate_seen["evidence"] = evidence
            return "clean", {}, text

        def on_send_gate(tool_map, client):
            tool_map[te.CALL_RESEARCH_TOOL_NAME](
                name="get_press_conference", args='{"team_identifier":"NE"}')
            failed = tool_map[te.CALL_RESEARCH_TOOL_NAME](name="get_boom", args="{}")
            self.assertIn("Tool Error: db down", failed)

        client2 = _AgentFakeClient(on_send_gate)
        dispatcher2 = _agent_dispatcher(tools)
        dispatcher2._apply_fact_gate = fake_gate
        with mock.patch.dict(os.environ, {"MU_NO_LLM": "", "FACT_GATE_ARTICLES": "1"}), \
                mock.patch("db.llm_usage.UsageMeter.record"), contextlib.redirect_stdout(io.StringIO()):
            dispatcher2._execute_agent(
                _agent_prompt(), 2036, 11, None, live=True, model="glm-5.3-flash",
                save_to_db=False, client=client2, capture=None)
        evidence = gate_seen["evidence"]
        self.assertEqual(evidence.count("TOOL get_press_conference"), 1)
        self.assertNotIn("TOOL call_research_tool", evidence)
        self.assertNotIn("db down", evidence)
        direct = groundedness.build_evidence_context(
            "assignment\n\n" + f"TOOL get_press_conference(team_identifier=NE):\n{pc_text}")
        proxy = groundedness.build_evidence_context("assignment\n\n" + evidence)
        self.assertEqual(len(proxy.get("transcript_answers", [])),
                         len(direct.get("transcript_answers", [])))
        self.assertEqual(proxy.get("transcript_answers"), direct.get("transcript_answers"))

    def test_proxy_validates_and_coerces_args_and_skips_removed_tools(self):
        from langchain_core.tools import tool

        calls = []

        @tool
        def get_num(n: int) -> str:
            """Return the number and its type."""
            calls.append(n)
            return json.dumps({"n_type": type(n).__name__, "n": n})

        @tool
        def get_boom(n: int = 0) -> str:
            """Fails."""
            raise RuntimeError("db down")

        proxy = te.make_call_research_tool([get_num, get_boom]).func
        coerced = json.loads(proxy("get_num", '{"n":"5"}'))
        self.assertEqual(coerced, {"n_type": "int", "n": 5})
        self.assertEqual(calls, [5])
        calls.clear()
        bad = json.loads(proxy("get_num", '{"n":"not-an-int"}'))
        self.assertEqual(bad["error"], "invalid_args")
        self.assertEqual(calls, [])
        # Standalone failed call stays a Tool Error without an evidence entry.
        ev, cap = [], {}
        standalone = te.make_call_research_tool(
            [get_boom], evidence_blocks=ev, capture=cap).func
        out = standalone("get_boom", "{}")
        self.assertIn("Tool Error: db down", out)
        self.assertEqual(ev, [])
        self.assertEqual(cap["tool_calls"][0]["error"], "db down")

        # A tool listed in type_overrides.<type>.remove is absent from tool names, search, and proxy.
        @tool
        def core_tool(query: str = "") -> str:
            """Core research tool."""
            return json.dumps({"core": query})

        all_tools = [core_tool, get_num]
        cfg = _minimal_config(
            core_tools=["core_tool"], max_tools_default=10,
            search_mechanism={"enabled": True, "tool": te.TOOL_SEARCH_TOOL_NAME,
                              "call_tool": te.CALL_RESEARCH_TOOL_NAME, "max_results": 8},
            type_overrides={"CUSTOM": {"add": [], "remove": ["get_num"]}},
        )
        plan = te.select_tools(
            all_tools, {"id": "CUSTOM", "directive": "Use get_num and core_tool."},
            config=cfg, mode="selective")
        self.assertEqual(plan.removed_names, ["get_num"])
        self.assertNotIn("get_num", plan.tool_names)
        tools = te.make_selective_toolset(plan, all_tools)
        by_name = {t.name: t for t in tools}
        removed = json.loads(by_name[te.CALL_RESEARCH_TOOL_NAME].func("get_num", '{"n":1}'))
        self.assertEqual(removed["error"], "unknown_tool")
        search = json.loads(by_name[te.TOOL_SEARCH_TOOL_NAME].func("get_num", 8))
        self.assertFalse(any(m["name"] == "get_num" for m in search["matches"]))
        self.assertEqual(search["total_available"], 1)


if __name__ == "__main__":
    unittest.main()
