"""U1 slim tool exposure, availability-specific prompts, compaction/cache seam — offline."""
import json
from unittest import mock

import pytest

from newsroom.swarm_dispatcher import SwarmDispatcher
from newsroom.tool_loop.evidence_prompt import (
    KNOWN_TOOL_NAMES,
    TOOL_TOKEN_RE,
    assert_no_unavailable_tool_mentions,
    load_article_types,
    load_slim_tool_sets,
    slim_tool_names_for,
    slim_tool_plan,
)
from newsroom.tool_loop.tool_cache import ToolResultCache


@pytest.fixture
def dispatcher(monkeypatch):
    monkeypatch.setattr("psycopg.connect", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("offline")))
    return SwarmDispatcher(debug_mode=False)


def _dossier(article_type="MACRO_SLATE_RECAP"):
    return {
        "schema_version": "mu.evidence_dossier/v1",
        "dossier_id": "d" * 64,
        "franchise": {"name": "Project Mu", "season": 2036, "week": 18},
        "publication_horizon": {"season": 2036, "week": 18, "offseason_event": None},
        "article_type": article_type,
        "slot": "Hero Slot",
        "agent_id": "BARNWELL",
        "subject": {"kind": "league", "team_id": None, "game_id": None, "note": ""},
        "template": {"id": "recap", "version": "v1", "required_sections": ["weekly_slate"]},
        "sections": [{
            "id": "weekly_slate", "title": "Week 17 results", "status": "available",
            "source": {"tool": "get_weekly_slate", "args": {"week": 17, "season": 2036}},
            "cards": [{"fact_id": "F-0001", "label": "CAR vs ATL", "value": "24-17",
                       "scope": "game", "source_field": "get_weekly_slate"}],
            "labels": {"ranked_by": {"label": "points"}},
        }],
        "records": {"events": [], "source_conflicts": []},
        "injuries": [], "recent_articles": [],
        "press": {"available": False, "note": "none"},
        "quotes": {"available": False, "note": "no ledger"},
        "missing": [], "source_conflicts": [],
        "freshness": {"as_of_rule": "article_run_context hides week >= publication week",
                      "latest_only_fields": ["season_stats", "team_seasons", "popularity", "ratings"]},
        "stats": {"sections": 1, "chars": 100, "estimated_tokens": 25, "tool_calls": 1,
                  "cache_hits": 0, "compile_ms": 1.0, "omitted_rows": 0},
    }


def _pack():
    return {
        "schema_version": "mu.evidence_pack/v1",
        "base_dossier_id": "d" * 64,
        "pack_id": "p" * 64,
        "planner_model": "deepseek-v4.1-flash",
        "calls": [{"tool": "get_weekly_slate", "args": {"week": 17}, "status": "ok",
                   "chars": 8, "text": "F-0001\n"}],
        "sections_added": ["weekly_slate"], "missing": [], "sterile": True,
        "planner_failed": False,
        "stats": {"calls": 1, "steps": 1, "planner_input_tokens": 10,
                  "planner_output_tokens": 2, "planner_list_cost_usd": 0.0001,
                  "planner_ms": 1.0, "cache_hits": 0},
    }


# ------------------------------------------------------------------------------------ slim sets

def test_tools_for_slim_returns_family_plus_followup_in_config_order(dispatcher):
    full_names = [t.name for t in dispatcher.tools_for("MACRO_SLATE_RECAP")]
    slim = dispatcher.tools_for("MACRO_SLATE_RECAP", mode="slim")
    names = [t.name for t in slim]
    cfg = load_slim_tool_sets()
    expected = cfg["families"]["recap"]["tools"] + cfg["default_followup_tools"]
    # D54 get_quotes may be appended when the quote-ledger flag is enabled; everything else is config order.
    names_no_quotes = [n for n in names if n != "get_quotes"]
    assert names_no_quotes == expected
    assert len(slim) <= len(full_names)
    # deterministic order across calls
    assert [t.name for t in dispatcher.tools_for("MACRO_SLATE_RECAP", mode="slim")] == names
    # default mode is full and unchanged
    assert dispatcher.tools_for("MACRO_SLATE_RECAP") == dispatcher.tools_for("MACRO_SLATE_RECAP", mode="full")


def test_exploratory_and_too_many_directed_tools_fall_back_to_full(dispatcher):
    full = [t.name for t in dispatcher.tools_for("POWER_RANKINGS")]
    slim = [t.name for t in dispatcher.tools_for("POWER_RANKINGS", mode="slim")]
    assert slim == full
    # FRANCHISE_STATE_OF_THE_UNION names 9 directive tools > max_tools 8 -> full loop fallback
    plan = slim_tool_plan("FRANCHISE_STATE_OF_THE_UNION", known_tool_names=set(KNOWN_TOOL_NAMES))
    assert plan["fallback_full"] is True
    assert [t.name for t in dispatcher.tools_for("FRANCHISE_STATE_OF_THE_UNION", mode="slim")] == [
        t.name for t in dispatcher.tools_for("FRANCHISE_STATE_OF_THE_UNION")]


def test_every_directive_named_tool_is_present_or_type_falls_back_full():
    article_types = load_article_types()
    known = set(KNOWN_TOOL_NAMES) | {"get_quotes"}
    for article_type, info in article_types.items():
        text = " ".join(str(info.get(k) or "") for k in (
            "name", "directive", "curatorial_autonomy", "data_queried", "focus", "example_prompt_hook"))
        named = set(TOOL_TOKEN_RE.findall(text))
        plan = slim_tool_plan(article_type, known_tool_names=known)
        if not plan["fallback_full"]:
            assert not (named - set(plan["tool_names"])), f"{article_type} names absent tools"
            assert all(n in known for n in plan["tool_names"])
    # a config with unknown tool name is a configuration error
    from newsroom.tool_loop.evidence_prompt import validate_slim_config
    validate_slim_config(known)


# ------------------------------------------------------------------------------------ prompts

def _compile(dispatcher, **kwargs):
    return dispatcher.compile_agent_prompt(
        "BARNWELL", "BARNWELL", "I am a veteran columnist.", "@TESTER", "Tester", 12,
        {"season": 2036, "publication_week": 18, "recap_week": 17},
        2036, 18, "ARTICLE", article_type="MACRO_SLATE_RECAP", **kwargs,
    )


def test_full_prompt_is_byte_identical_and_has_no_dossier_seam(dispatcher):
    a = _compile(dispatcher)
    b = _compile(dispatcher, evidence_mode="full")
    assert a == b
    assert set(a) == {"agent_id", "display_name", "handle", "archetype", "content_type",
                      "article_type", "article_type_name", "playoff_override", "temporal_mode",
                      "recap_week", "preview_week", "system_instruction", "task_instruction"}
    assert "AVAILABLE DATABASE REAC/TOOLS:\nYou have autonomous access to query the simulation database using these functions:\n" in a["system_instruction"]
    assert "EVIDENCE DOSSIER" not in a["system_instruction"] + a["task_instruction"]
    assert a["task_instruction"].index("ASSIGNMENT BRIEF:") < a["task_instruction"].index("TASK:")


def test_slim_prompt_uses_availability_specific_blocks_and_precedes_task(dispatcher):
    prompt = _compile(dispatcher, evidence_mode="dossier_slim", dossier=_dossier(), slot="Hero Slot")
    assert prompt["evidence_mode"] == "dossier_slim"
    assert prompt["tool_mode"] == "slim"
    allowed = prompt["tool_names"]
    assert allowed and "get_weekly_slate" in allowed and "get_game_box_score" in allowed
    system = prompt["system_instruction"]
    task = prompt["task_instruction"]
    assert "AVAILABLE DATABASE REAC/TOOLS (SLIM SET" in system
    assert "autonomous access" not in system
    assert "EVIDENCE DOSSIER (mu.evidence_dossier/v1" in task
    assert task.index("ASSIGNMENT BRIEF:") < task.index("EVIDENCE DOSSIER") < task.index("TASK:")
    assert assert_no_unavailable_tool_mentions(system + "\n" + task, allowed) == []
    assert "D-0000" not in task and "/not/ a tool" not in task


def test_dossier_only_and_planner_writer_prompts_contradict_no_tool_mentions(dispatcher):
    prompt = _compile(dispatcher, evidence_mode="planner_writer", tool_mode="dossier_only",
                      dossier=_dossier(), evidence_pack=_pack(), slot="Hero Slot")
    assert prompt["tool_names"] == []
    assert "AVAILABLE DATABASE REAC/TOOLS (NONE — DOSSIER ONLY)" in prompt["system_instruction"]
    task = prompt["task_instruction"]
    assert task.index("EVIDENCE DOSSIER") < task.index("PLANNER EVIDENCE PACK") < task.index("TASK:")
    assert assert_no_unavailable_tool_mentions(
        prompt["system_instruction"] + "\n" + task, []) == []
    assert "No database tools are available" in prompt["system_instruction"]


# ------------------------------------------------------------------------------------ execute seam

def _hybrid_dispatcher(monkeypatch, tools):
    monkeypatch.setattr("psycopg.connect", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("offline")))
    d = SwarmDispatcher(debug_mode=False)
    d.tools_for = lambda article_type=None, mode="full": list(tools)
    d._ballot_brief = lambda *a, **k: None
    return d


def test_dossier_slim_compacts_and_caches_same_text_to_writer_and_gate(monkeypatch):
    from tests.test_swarm_capture import _Client

    def get_weekly_slate(*args, **kwargs):
        """Weekly slate."""
        return "HEAD-" + ("A" * 9000) + "-TAIL"
    get_weekly_slate.__name__ = "get_weekly_slate"
    dispatcher = _hybrid_dispatcher(monkeypatch, [get_weekly_slate])
    prompts = []
    original_create = _Client.__init__
    # custom fake client that records what the tool returned to the chat
    class Client:
        def __init__(self):
            self.chats = self
            self.tool_result = None
        def create(self, **kwargs):
            self.config = kwargs["config"]
            return self
        def send_message(self, text):
            self.prompt = text
            for tool in getattr(self.config, "tools", None) or []:
                self.tool_result = tool(week=17, season=2036)
            from tests.test_swarm_capture import _Response
            return _Response("# Headline\n\n> **EXCERPT:** Body.\n\nBody text.")
    client = Client()
    prompt = {
        "agent_id": "BARNWELL", "display_name": "Tester", "handle": "@TESTER", "archetype": "BARNWELL",
        "content_type": "ARTICLE", "article_type": "MACRO_SLATE_RECAP", "article_type_name": "Recap",
        "slot": "Hero Slot", "system_instruction": "Write.", "task_instruction": "Write the recap.",
        "evidence_mode": "dossier_slim", "dossier": _dossier(), "dossier_id": "d" * 64,
    }
    capture = {}
    cache = ToolResultCache(db_fingerprint="db")
    with mock.patch("db.llm_usage.UsageMeter.record") as record:
        dispatcher._execute_agent(
            prompt, 2036, 18, None, live=True, model="glm-5.3-flash", save_to_db=False,
            client=client, capture=capture, evidence_mode="dossier_slim", tool_cache=cache,
        )
    record.assert_not_called()
    assert capture["evidence_mode"] == "dossier_slim"
    assert capture["dossier_id"] == "d" * 64
    assert capture["tool_cache"]["misses"] == 1
    entry = capture["tool_calls"][0]
    assert entry["name"] == "get_weekly_slate"
    assert entry["chars_before"] == len("HEAD-" + ("A" * 9000) + "-TAIL")
    assert entry["chars_omitted"] > 0
    assert "TRUNCATED" in entry["result"]
    assert client.tool_result == entry["result"]        # writer saw the same compacted text
    assert capture["compaction"]["events"] == 1


def test_full_mode_performs_no_dossier_cache_or_compaction(monkeypatch):
    from tests.test_swarm_capture import _Client

    def get_weekly_slate(*args, **kwargs):
        """Weekly slate."""
        return "HEAD-" + ("A" * 9000) + "-TAIL"
    get_weekly_slate.__name__ = "get_weekly_slate"
    dispatcher = _hybrid_dispatcher(monkeypatch, [get_weekly_slate])
    prompt = {
        "agent_id": "BARNWELL", "display_name": "Tester", "handle": "@TESTER", "archetype": "BARNWELL",
        "content_type": "ARTICLE", "article_type": "MACRO_SLATE_RECAP", "article_type_name": "Recap",
        "slot": "Hero Slot", "system_instruction": "Write.", "task_instruction": "Write the recap.",
    }
    capture = {}
    with mock.patch("db.llm_usage.UsageMeter.record"):
        dispatcher._execute_agent(
            prompt, 2036, 18, None, live=True, model="glm-5.3-flash", save_to_db=False,
            client=_Client(["# Headline\n\n> **EXCERPT:** x\n\nBody."]), capture=capture,
        )
    assert capture["evidence_mode"] == "full"
    assert "dossier_id" not in capture and "tool_cache" not in capture and "compaction" not in capture
    entry = capture["tool_calls"][0]
    assert "chars_before" not in entry
    assert "TRUNCATED" not in entry["result"]
    assert entry["result"].endswith("-TAIL")


def test_hybrid_prompts_keep_every_house_rule_from_split_constant(dispatcher):
    from newsroom.tool_loop.evidence_prompt import HOUSE_RULES, sanitize_tool_mentions
    cases = [
        ("national", "BARNWELL", "MACRO_SLATE_RECAP", None),
        ("beat", "LOCAL_BEAT_REPORTER", "LOCAL_POSTGAME_REPORT_CARD", 12),
        ("fantasy", list(dispatcher.fantasy_writers)[0], "FANTASY_START_SIT", None),
    ]
    for kind, archetype, article_type, team in cases:
        base = {"season": 2036, "publication_week": 18, "recap_week": 17}
        full = dispatcher.compile_agent_prompt(
            "A", archetype, "m", "@H", "N", team, dict(base), 2036, 18, "ARTICLE",
            article_type=article_type)
        slim = dispatcher.compile_agent_prompt(
            "A", archetype, "m", "@H", "N", team, dict(base), 2036, 18, "ARTICLE",
            article_type=article_type, evidence_mode="dossier_slim", dossier=_dossier(article_type))
        planner = dispatcher.compile_agent_prompt(
            "A", archetype, "m", "@H", "N", team, dict(base), 2036, 18, "ARTICLE",
            article_type=article_type, evidence_mode="planner_writer", dossier=_dossier(article_type))
        slim_text = slim["system_instruction"] + slim["task_instruction"]
        plan_text = planner["system_instruction"] + planner["task_instruction"]
        for line in HOUSE_RULES[kind].splitlines():
            line = line.strip()
            if not line or line.startswith(("CRITICAL", "FANTASY DESK RULES")):
                continue
            assert sanitize_tool_mentions(line, slim["tool_names"]) in slim_text
            assert sanitize_tool_mentions(line, []) in plan_text
        # the full prompt still has its original rule set (byte-identical path)
        full_text = full["system_instruction"] + full["task_instruction"]
        assert "Never invent a prospect" in full_text or kind != "national"
        assert "Never mention simulations" in full_text or kind != "fantasy"


def test_fact_gate_partial_rule_and_payload_for_compacted_evidence(monkeypatch):
    from types import SimpleNamespace
    from newsroom import fact_gate
    seen = []

    class FakeChecker:
        models = None

        def __init__(self):
            self.models = self

        def generate_content(self, model, contents, config):
            seen.append(config.system_instruction)
            return SimpleNamespace(text='{"claims": [], "note": "ok"}', candidates=[],
                                   usage_metadata=None)

    monkeypatch.setattr(fact_gate, "client_for_model", lambda model: (FakeChecker(), None))
    monkeypatch.delenv("MU_NO_LLM", raising=False)
    monkeypatch.delenv("FACT_GATE_ARTICLES", raising=False)
    monkeypatch.setenv("FACT_GATE_REWRITE", "0")
    dispatcher = _hybrid_dispatcher(monkeypatch, [])
    chat = SimpleNamespace(send_message=lambda *a, **k: None)
    _status, payload, _text = dispatcher._apply_fact_gate(
        chat, "Article body.", "BRIEF\n\nTOOL get_record_book(season=2036):\n[TRUNCATED: 14000 of 22000 chars omitted]",
        [], evidence_partial=True)
    assert payload is not None and payload["truncated"] is True
    assert any("PARTIAL" in rubric for rubric in seen)
    seen.clear()
    _status, payload2, _text = dispatcher._apply_fact_gate(
        chat, "Article body.", "BRIEF\n\nTOOL get_record_book(season=2036):\nwhole evidence",
        [], evidence_partial=False)
    assert payload2 is not None and payload2["truncated"] is False
    assert all("PARTIAL" not in rubric for rubric in seen)


def test_full_run_capture_keeps_exact_22k_tool_text_for_runner_evidence(monkeypatch):
    from tests.test_swarm_capture import _Client
    big = "HEAD-" + ("B" * 22000) + "-TAIL"

    def get_weekly_slate(*args, **kwargs):
        """Weekly slate."""
        return big
    get_weekly_slate.__name__ = "get_weekly_slate"
    dispatcher = _hybrid_dispatcher(monkeypatch, [get_weekly_slate])
    prompt = {
        "agent_id": "BARNWELL", "display_name": "Tester", "handle": "@TESTER", "archetype": "BARNWELL",
        "content_type": "ARTICLE", "article_type": "MACRO_SLATE_RECAP", "article_type_name": "Recap",
        "slot": "Hero Slot", "system_instruction": "Write.", "task_instruction": "Write the recap.",
    }
    capture = {}
    with mock.patch("db.llm_usage.UsageMeter.record"):
        dispatcher._execute_agent(
            prompt, 2036, 18, None, live=True, model="glm-5.3-flash", save_to_db=False,
            client=_Client(["# Headline\n\n> **EXCERPT:** x\n\nBody."]), capture=capture,
            capture_full_tool_text=True,
        )
    entry = capture["tool_calls"][0]
    assert len(entry["result"]) == 12000          # production trace stays bounded
    assert entry["full_result"] == big            # runner evidence keeps the exact sent text


def test_pinned_slim_fallback_list_and_every_other_type_is_slim():
    from newsroom.tool_loop.evidence_prompt import slim_tool_plan
    article_types = load_article_types()
    allowed = {
        "POWER_RANKINGS": "full-loop fallback",
        "SLATE_LOOKAHEAD_PREDICTIONS": "full-loop fallback",
        "PLAYOFF_PREDICTOR": "full-loop fallback",
        "NATIONAL_OPINION_COLUMN": "full-loop fallback",
        "SUPER_BOWL_ROUNDTABLE_CONSENSUS": "full-loop fallback",
        "FRANCHISE_STATE_OF_THE_UNION": "directive names too many tools",
    }
    known = set(KNOWN_TOOL_NAMES) | {"get_quotes"}
    fallback = {}
    for article_type in article_types:
        plan = slim_tool_plan(article_type, known_tool_names=known)
        if plan["fallback_full"]:
            fallback[article_type] = plan["reason"]
    assert fallback == allowed
    assert len(article_types) - len(fallback) == 62


def test_house_rules_lost_in_hybrid_prompts_are_present():
    """M-5929 F8: the five house rules the audit named survive slim and planner prompts."""
    from newsroom.swarm_dispatcher import SwarmDispatcher
    from tests.test_slim_tool_loop import _dossier
    from unittest import mock
    d = SwarmDispatcher(debug_mode=False)
    brief = {"season": 2036, "publication_week": 18, "recap_week": 17}
    with mock.patch("psycopg.connect", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("offline"))):
        p_full = d.compile_agent_prompt("A", "BARNWELL", "m", "@H", "N", None, dict(brief), 2036, 18,
                                        "ARTICLE", article_type="MACRO_SLATE_RECAP", evidence_mode="full")
        for mode in ("dossier_slim", "planner_writer"):
            p = d.compile_agent_prompt("A", "BARNWELL", "m", "@H", "N", None, dict(brief), 2036, 18,
                                       "ARTICLE", article_type="MACRO_SLATE_RECAP", evidence_mode=mode,
                                       dossier=_dossier("MACRO_SLATE_RECAP"))
            text = p["system_instruction"] + p["task_instruction"]
            for rule in ("never invent single-game details",
                         "keep real-nfl and league totals apart",
                         "don't cite splits when",
                         "trade package that passes the check",
                         "don't invent situational numbers for a game without them"):
                assert rule.lower() in text.lower(), (mode, rule)
    full_text = p_full["system_instruction"] + p_full["task_instruction"]
    assert "never invent single-game details" in full_text.lower()
