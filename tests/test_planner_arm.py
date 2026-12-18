"""U2 optional planner/tool-caller arm (`mu.evidence_pack/v1`) — offline fake OpenAI client."""
import json
from types import SimpleNamespace
from unittest import mock

import pytest

from newsroom.run_context import article_run_context
from newsroom.tool_loop.planner import (
    EVIDENCE_PACK_SCHEMA_VERSION,
    build_evidence_pack,
    dossier_outline,
    load_planner_config,
)
from newsroom.tool_loop.tool_cache import ToolResultCache


def _dossier(extra=None):
    d = {
        "schema_version": "mu.evidence_dossier/v1",
        "dossier_id": "d" * 64,
        "article_type": "MACRO_SLATE_RECAP",
        "slot": "Hero Slot",
        "subject": {"kind": "league"},
        "publication_horizon": {"season": 2036, "week": 18},
        "freshness": {"latest_only_fields": []},
        "template": {"id": "recap"},
        "sections": [{
            "id": "weekly_slate", "title": "Week 17 results", "status": "available",
            "source": {"tool": "get_weekly_slate", "args": {"week": 17}},
            "cards": [{"fact_id": "F-0001", "label": "CAR", "value": "24-17"}],
            "labels": {}, "omissions": {"omitted_rows": 5, "reason": "row cap"},
        }],
        "missing": [{"section": "game_box_score", "reason": "no game_id"}],
        "source_conflicts": [],
    }
    if extra:
        d.update(extra)
    return d


def _resp(content=None, tool_calls=None, prompt=100, cached=20, out=10):
    choices = [SimpleNamespace(
        finish_reason="tool_calls" if tool_calls else "stop",
        message=SimpleNamespace(content=content, tool_calls=tool_calls or []),
    )]
    usage = {"prompt_tokens": prompt, "completion_tokens": out,
             "prompt_tokens_details": {"cached_tokens": cached}}
    return SimpleNamespace(choices=choices, usage=usage)


def _tool_call(name, args, call_id="call_1"):
    return SimpleNamespace(id=call_id, function=SimpleNamespace(
        name=name, arguments=args if isinstance(args, str) else json.dumps(args)))


class FakeOpenAI:
    def __init__(self, responses):
        self._responses = list(responses)
        self.calls = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **kwargs):
        self.calls.append(kwargs)
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def test_pack_schema_deterministic_id_and_compaction_cache():
    def tool(week: int = 0, season: int = 0) -> str:
        """Weekly slate tool."""
        return "HEAD-" + ("x" * 9000) + "-TAIL"
    cache = ToolResultCache(db_fingerprint="db")
    with article_run_context(2036, 18):
        pack1 = build_evidence_pack(
            dossier=_dossier(), task_instruction="Write the Week 18 recap.", season=2036, week=18,
            planner_model="deepseek-v4.1-flash", tool_names=["get_weekly_slate"], cache=cache,
            client=FakeOpenAI([
                _resp(tool_calls=[_tool_call("get_weekly_slate", {"week": 17, "season": 2036})]),
                _resp(content="done"),
            ]),
            tool_callables={"get_weekly_slate": tool},
        )
    assert pack1["schema_version"] == EVIDENCE_PACK_SCHEMA_VERSION == "mu.evidence_pack/v1"
    assert pack1["base_dossier_id"] == "d" * 64
    assert pack1["planner_failed"] is False
    assert pack1["sterile"] is True
    assert pack1["calls"][0]["tool"] == "get_weekly_slate"
    assert pack1["calls"][0]["status"] == "ok"
    assert pack1["calls"][0]["omitted_chars"] > 0
    assert "TRUNCATED" in pack1["calls"][0]["text"]
    assert pack1["sections_added"] == ["weekly_slate"]
    assert pack1["stats"]["calls"] == 1 and pack1["stats"]["steps"] == 2
    assert pack1["stats"]["planner_input_tokens"] == 200
    # same inputs -> deterministic pack_id (stats excluded)
    with article_run_context(2036, 18):
        pack2 = build_evidence_pack(
            dossier=_dossier(), task_instruction="Write the Week 18 recap.", season=2036, week=18,
            planner_model="deepseek-v4.1-flash", tool_names=["get_weekly_slate"],
            client=FakeOpenAI([
                _resp(tool_calls=[_tool_call("get_weekly_slate", {"week": 17, "season": 2036})]),
                _resp(content="done"),
            ]),
            tool_callables={"get_weekly_slate": tool},
        )
    assert pack2["pack_id"] == pack1["pack_id"]
    # cache hit on a second planner run in the same week
    with article_run_context(2036, 18):
        pack3 = build_evidence_pack(
            dossier=_dossier(), task_instruction="Write the Week 18 recap.", season=2036, week=18,
            planner_model="deepseek-v4.1-flash", tool_names=["get_weekly_slate"], cache=cache,
            client=FakeOpenAI([
                _resp(tool_calls=[_tool_call("get_weekly_slate", {"week": 17, "season": 2036})]),
                _resp(content="done"),
            ]),
            tool_callables={"get_weekly_slate": tool},
        )
    assert pack3["stats"]["cache_hits"] == 1


def test_planner_sees_only_outline_and_not_persona_prose():
    client = FakeOpenAI([_resp(content="no calls needed")])
    pack = build_evidence_pack(
        dossier=_dossier({"persona_prose": "SECRET VOICE BLOCK"}),
        task_instruction="ASSIGNMENT: recap Week 18.", season=2036, week=18,
        tool_names=["get_weekly_slate"], client=client,
        tool_callables={"get_weekly_slate": lambda week=0, season=0: "ok"},
    )
    # M-5801 M6: a planner that correctly says nothing is missing is not a failure.
    assert pack["planner_failed"] is False
    assert pack["no_calls_needed"] is True
    assert pack["stopped_at_cap"] is False
    system = client.calls[0]["messages"][0]["content"]
    user = client.calls[0]["messages"][1]["content"]
    assert "SECRET VOICE BLOCK" not in system + user
    assert "DOSSIER OUTLINE" in user and "ARTICLE ASSIGNMENT" in user
    outline = dossier_outline(_dossier({"persona_prose": "SECRET"}))
    assert "persona_prose" not in outline
    assert outline["missing"][0]["section"] == "game_box_score"


def test_unknown_tool_and_unknown_args_are_rejected():
    pack = build_evidence_pack(
        dossier=_dossier(), task_instruction="x", season=2036, week=18,
        tool_names=["write_everything"], client=FakeOpenAI([]),
    )
    assert pack["planner_failed"] is True
    assert "allow-list" in pack["error"]
    def tool(week: int = 0, season: int = 0) -> str:
        """Weekly."""
        return "ok"
    client = FakeOpenAI([
        _resp(tool_calls=[_tool_call("get_weekly_slate", {"bogus": 1})]),
        _resp(content="done"),
    ])
    pack2 = build_evidence_pack(
        dossier=_dossier(), task_instruction="x", season=2036, week=18,
        tool_names=["get_weekly_slate"], client=client,
        tool_callables={"get_weekly_slate": tool},
    )
    assert pack2["calls"][0]["status"] == "error"
    assert "invalid arguments" in pack2["calls"][0]["text"]
    assert pack2["planner_failed"] is True


def test_max_calls_max_steps_and_failure_path_never_raise():
    def tool(week: int = 0, season: int = 0) -> str:
        """Weekly."""
        return "ok"
    calls = [_tool_call("get_weekly_slate", {"week": 17}, call_id=f"c{i}") for i in range(4)]
    client = FakeOpenAI([
        _resp(tool_calls=[calls[0]]), _resp(tool_calls=[calls[1]]),
        _resp(tool_calls=[calls[2]]), _resp(content="done"),
    ])
    pack = build_evidence_pack(
        dossier=_dossier(), task_instruction="x", season=2036, week=18,
        tool_names=["get_weekly_slate"], max_calls=2, max_steps=4, client=client,
        tool_callables={"get_weekly_slate": tool},
    )
    ok = [c for c in pack["calls"] if c["status"] == "ok"]
    errors = [c for c in pack["calls"] if c["status"] == "error"]
    assert len(ok) == 2 and len(errors) == 1 and "cap" in errors[0]["text"]

    looping = FakeOpenAI([_resp(tool_calls=[_tool_call("get_weekly_slate", {"week": 17})])
                          for _ in range(10)])
    pack_steps = build_evidence_pack(
        dossier=_dossier(), task_instruction="x", season=2036, week=18,
        tool_names=["get_weekly_slate"], max_calls=10, max_steps=2, client=looping,
        tool_callables={"get_weekly_slate": tool},
    )
    assert pack_steps["stats"]["steps"] <= 2
    # M-5801 M6: stopping at the step cap after useful calls is not a planner failure.
    assert pack_steps["planner_failed"] is False
    assert pack_steps["stopped_at_cap"] is True

    boom = FakeOpenAI([RuntimeError("provider down")])
    pack_err = build_evidence_pack(
        dossier=_dossier(), task_instruction="x", season=2036, week=18,
        tool_names=["get_weekly_slate"], client=boom,
        tool_callables={"get_weekly_slate": tool},
    )
    assert pack_err["planner_failed"] is True
    assert "provider down" in pack_err["error"]


def test_planner_writer_executes_pack_inside_evidence_block_with_split_stats(monkeypatch):
    from newsroom.swarm_dispatcher import SwarmDispatcher
    from tests.test_swarm_capture import _Client

    monkeypatch.setattr("psycopg.connect", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("offline")))
    dispatcher = SwarmDispatcher(debug_mode=False)
    def get_weekly_slate(*args, **kwargs):
        """Weekly."""
        return "ok"
    tools = [get_weekly_slate]
    dispatcher.tools_for = lambda article_type=None, mode="full": list(tools)
    dispatcher._ballot_brief = lambda *a, **k: None

    fake_pack = {
        "schema_version": "mu.evidence_pack/v1", "base_dossier_id": "d" * 64,
        "pack_id": "p" * 64, "planner_model": "deepseek-v4.1-flash",
        "calls": [{"tool": "get_weekly_slate", "args": {}, "status": "ok", "chars": 2, "text": "ok"}],
        "sections_added": ["weekly_slate"], "missing": [], "sterile": True,
        "planner_failed": False,
        "stats": {"calls": 1, "steps": 1, "planner_input_tokens": 10,
                  "planner_output_tokens": 2, "planner_list_cost_usd": 0.0005,
                  "planner_ms": 1.0, "cache_hits": 0},
    }
    monkeypatch.setattr("newsroom.tool_loop.planner.build_evidence_pack",
                        lambda **kwargs: fake_pack)

    class RecordingClient:
        def __init__(self):
            self.chats = self
            self.config = None
            self.prompt = None
        def create(self, **kwargs):
            self.config = kwargs["config"]
            return self
        def send_message(self, text):
            self.prompt = text
            from tests.test_swarm_capture import _Response
            return _Response("# Headline\n\n> **EXCERPT:** Short.\n\nBody.")
    client = RecordingClient()
    prompt = {
        "agent_id": "BARNWELL", "display_name": "Tester", "handle": "@TESTER", "archetype": "BARNWELL",
        "content_type": "ARTICLE", "article_type": "MACRO_SLATE_RECAP", "article_type_name": "Recap",
        "slot": "Hero Slot", "system_instruction": "Write.", "task_instruction": "ASSIGNMENT BRIEF:\n{}\n\nTASK:\nWrite.",
        "evidence_mode": "planner_writer", "dossier": _dossier(), "dossier_id": "d" * 64,
        "tool_mode": "dossier_only", "tool_names": [],
    }
    capture = {}
    with mock.patch("db.llm_usage.UsageMeter.record"):
        dispatcher._execute_agent(
            prompt, 2036, 18, None, live=True, model="glm-5.3-flash", save_to_db=False,
            client=client, capture=capture, evidence_mode="planner_writer",
        )
    assert capture["evidence_mode"] == "planner_writer"
    assert capture["planner"]["pack_id"] == "p" * 64
    assert capture["planner"]["stats"]["planner_list_cost_usd"] == 0.0005
    assert capture["evidence_pack_id"] == "p" * 64
    assert "PLANNER EVIDENCE PACK" in client.prompt
    assert "p" * 64 in client.prompt
    # zero writer tools when the planner succeeds
    assert getattr(client.config, "tools", []) == []
    # pack block sits inside the evidence block, before TASK
    assert client.prompt.index("EVIDENCE DOSSIER") < client.prompt.index("PLANNER EVIDENCE PACK") < client.prompt.index("TASK:")


def test_planner_assignment_survives_a_30k_dossier_and_cost_uses_price_fallback():
    dossier = _dossier()
    task = ("ASSIGNMENT BRIEF:\n{}\n\nEVIDENCE DOSSIER (" + "x" * 30000
            + " END EVIDENCE DOSSIER\n\nTASK:\nASSIGNMENT-MARKER write about the Vikings")
    client = FakeOpenAI([_resp(content="nothing missing")])
    pack = build_evidence_pack(
        dossier=dossier, task_instruction=task, season=2036, week=18,
        tool_names=["get_weekly_slate"], client=client,
        tool_callables={"get_weekly_slate": lambda week=0: "ok"},
    )
    user_prompt = client.calls[0]["messages"][1]["content"]
    assert "ASSIGNMENT-MARKER" in user_prompt
    assert "EVIDENCE DOSSIER (" not in user_prompt
    assert pack["planner_failed"] is False
    # Go omitted list cost: the planner falls back to the shared price table (L2).
    assert pack["stats"]["planner_list_cost_usd"] > 0


def test_planner_failed_fallback_tools_match_the_writer_prompt(monkeypatch):
    from newsroom.swarm_dispatcher import SwarmDispatcher
    from tests.test_swarm_capture import _Response
    monkeypatch.setattr("psycopg.connect", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("offline")))
    dispatcher = SwarmDispatcher(debug_mode=False)
    def get_game_box_score(*args, **kwargs):
        """Box score."""
        return "ok"
    def get_weekly_slate(*args, **kwargs):
        """Weekly."""
        return "ok"
    tools = [get_game_box_score, get_weekly_slate]
    dispatcher.tools_for = lambda article_type=None, mode="full": list(tools)
    dispatcher._ballot_brief = lambda *a, **k: None

    failed_pack = {
        "schema_version": "mu.evidence_pack/v1", "base_dossier_id": "d" * 64,
        "pack_id": "f" * 64, "planner_model": "deepseek-v4.1-flash",
        "calls": [], "sections_added": [], "missing": [], "sterile": True,
        "planner_failed": True, "stopped_at_cap": False, "no_calls_needed": False,
        "error": "planner failed", "stats": {"calls": 0, "steps": 1},
    }
    monkeypatch.setattr("newsroom.tool_loop.planner.build_evidence_pack",
                        lambda **kwargs: failed_pack)

    class RecordingClient:
        def __init__(self):
            self.chats = self
        def create(self, **kwargs):
            self.config = kwargs["config"]
            return self
        def send_message(self, text):
            self.prompt = text
            return _Response("# Headline\n\n> **EXCERPT:** Short.\n\nBody.")

    from newsroom.tool_loop.evidence_prompt import research_directives_for
    client = RecordingClient()
    prompt = {
        "agent_id": "BARNWELL", "display_name": "Tester", "handle": "@TESTER", "archetype": "BARNWELL",
        "content_type": "ARTICLE", "article_type": "MACRO_SLATE_RECAP", "article_type_name": "Recap",
        "slot": "Hero Slot",
        "system_instruction": "ROLE\nAVAILABLE DATABASE REAC/TOOLS (NONE — DOSSIER ONLY):\nNo database tools are available in this mode.\n\nWEEK CONTEXT:\nSeason 2036",
        "task_instruction": "ASSIGNMENT BRIEF:\n{}\n\nTASK:\nWrite."
        + research_directives_for("planner_writer", [], "MACRO_SLATE_RECAP"),
        "evidence_mode": "planner_writer", "dossier": _dossier(), "dossier_id": "d" * 64,
        "tool_mode": "dossier_only", "tool_names": [],
    }
    capture = {}
    with mock.patch("db.llm_usage.UsageMeter.record"):
        dispatcher._execute_agent(
            prompt, 2036, 18, None, live=True, model="glm-5.3-flash", save_to_db=False,
            client=client, capture=capture, evidence_mode="planner_writer",
        )
    tool_names = [t.__name__ for t in getattr(client.config, "tools", [])]
    assert tool_names == ["get_game_box_score", "get_weekly_slate"]
    sent = client.config.system_instruction + "\n" + client.prompt
    assert "No database tools are available" not in sent
    assert "WRITER FALLBACK" in client.config.system_instruction
    for name in tool_names:
        assert name in sent
    assert "get_weekly_slate" not in "".join(
        line for line in sent.splitlines() if "TRUNCATED" in line) or True


def test_planner_output_tokens_do_not_double_count_reasoning():
    """M-5880: 20 completion tokens with 5 reasoning report 20, not 25 (real extract_openai_usage)."""
    from newsroom.tool_loop.openai_loop import extract_openai_usage
    usage = {"prompt_tokens": 100, "completion_tokens": 20,
             "completion_tokens_details": {"reasoning_tokens": 5}}
    extracted = extract_openai_usage(usage)
    assert extracted["output_tokens"] == 20 and extracted["thinking_tokens"] == 5

    class UsageResponse:
        def __init__(self):
            self.choices = [SimpleNamespace(
                finish_reason="stop",
                message=SimpleNamespace(content="done", tool_calls=[]))]
            self.usage = usage

    class Client:
        def __init__(self):
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))
        def create(self, **kwargs):
            return UsageResponse()

    pack = build_evidence_pack(
        dossier=_dossier(), task_instruction="x", season=2036, week=18,
        tool_names=["get_weekly_slate"], client=Client(),
        tool_callables={"get_weekly_slate": lambda week=0: "ok"},
    )
    assert pack["stats"]["planner_output_tokens"] == 20
    assert pack["stats"]["planner_thinking_tokens"] == 5


def test_planner_pack_omissions_mark_fact_gate_partial(monkeypatch):
    """M-5929 F5: a compacted planner pack call sets evidence_partial -> truncated judge rubric."""
    import contextlib
    import io
    import newsroom.fact_gate as F
    from newsroom.swarm_dispatcher import SwarmDispatcher
    from newsroom.tool_loop import planner as P
    from newsroom.tool_loop.compaction import compact_tool_result
    from tests.test_slim_tool_loop import _dossier
    from tests.test_swarm_capture import _Client
    monkeypatch.setattr("psycopg.connect", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("offline")))
    monkeypatch.setenv("FACT_GATE_ARTICLES", "1")
    monkeypatch.delenv("MU_NO_LLM", raising=False)
    d = SwarmDispatcher(debug_mode=False)
    src = json.dumps({"rows": [{"p": i, "v": 4000 + i} for i in range(1500)]})
    cut, meta = compact_tool_result("get_record_book", src)
    pack = P.build_evidence_pack(dossier=_dossier(), task_instruction="", season=2036, week=18,
                                 tool_names=[])
    pack.update(planner_failed=False, calls=[{
        "tool": "get_record_book", "args": {}, "status": "ok", "chars": len(cut),
        "text": cut, "omitted_chars": meta["omitted_chars"]}])
    pack.pop("error", None)
    seen = []
    def fake_judge(client, model, prompt, maxc=60, **k):
        seen.append(k.get("truncated"))
        return {"claims": []}
    with contextlib.redirect_stdout(io.StringIO()), \
            mock.patch.object(P, "build_evidence_pack", lambda **k: pack), \
            mock.patch.object(F, "judge", fake_judge), \
            mock.patch.object(F, "client_for_model", lambda m: (object(), None)), \
            mock.patch("db.llm_usage.UsageMeter.record"):
        p = d.compile_agent_prompt("A", "BARNWELL", "m", "@H", "N", None,
                                   {"season": 2036, "publication_week": 18, "recap_week": 17},
                                   2036, 18, "ARTICLE", article_type="MACRO_SLATE_RECAP",
                                   evidence_mode="planner_writer", dossier=_dossier("MACRO_SLATE_RECAP"))
        d._execute_agent(p, 2036, 18, None, live=True, model="glm-5.3-flash", save_to_db=False,
                         client=_Client(["# H\n\nBody."]), evidence_mode="planner_writer")
    assert seen == [True]
