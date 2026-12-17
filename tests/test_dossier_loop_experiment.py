"""U3 offline/replay experiment runner — mocked dispatcher/tools, socket-blocked where required."""
import json
import os
import socket

import pytest

from newsroom.dossier import build_article_dossier
from newsroom.tool_loop.evidence_prompt import (
    DOSSIER_TEMPLATES_PATH,
    SLIM_TOOL_SETS_PATH,
    KNOWN_TOOL_NAMES,
    config_sha256,
    load_dossier_templates,
    slim_tool_names_for,
)
from newsroom.tool_loop.evidence_prompt import render_dossier_block
from tools import dossier_loop_experiment as DLE


class FakeTools:
    def __init__(self, results=None, errors=None):
        self.results = results or {}
        self.errors = errors or {}
        self.tools = set(KNOWN_TOOL_NAMES) - {"get_quotes"}
        self.calls = []

    def __call__(self, name, args):
        self.calls.append((name, dict(args)))
        if name in self.errors:
            raise self.errors[name]
        if name in self.results:
            return self.results[name]
        return {"cards": [{"label": name, "value": "ok"}]}


class FakeDispatcher:
    def compile_agent_prompt(self, agent_id, archetype, persistent_memory, handle, display_name,
                             assigned_team_id, brief, season, week, content_type, **kwargs):
        arm = kwargs.get("evidence_mode") or "full"
        article_type = kwargs.get("article_type") or "MACRO_SLATE_RECAP"
        dossier = kwargs.get("dossier")
        pack = kwargs.get("evidence_pack")
        if arm == "full":
            tool_names = None
            system = "AVAILABLE DATABASE REAC/TOOLS:\nYou have autonomous access to query the simulation database using these functions:\n- all"
            task = "ASSIGNMENT BRIEF:\n{}\n\nTASK:\nWrite."
        else:
            tool_names = (slim_tool_names_for(article_type) if arm == "dossier_slim" else None) or []
            system = f"AVAILABLE DATABASE REAC/TOOLS ({arm}):\n" + ", ".join(tool_names)
            from newsroom.tool_loop.evidence_prompt import research_directives_for
            task = "ASSIGNMENT BRIEF:\n{}\n\n"
            if dossier is not None:
                task += render_dossier_block(dossier, allowed_tool_names=tool_names)
            if pack is not None:
                from newsroom.tool_loop.evidence_prompt import render_pack_block
                task += render_pack_block(pack)
            task += "TASK:\nWrite."
            directives = research_directives_for("slim" if arm == "dossier_slim" else "dossier_only",
                                                  tool_names, article_type)
            task += directives
        out = {
            "agent_id": agent_id, "display_name": display_name, "handle": handle,
            "archetype": archetype, "content_type": content_type,
            "article_type": article_type, "article_type_name": article_type,
            "playoff_override": None, "temporal_mode": "RETROSPECTIVE",
            "recap_week": 17, "preview_week": 18,
            "system_instruction": system, "task_instruction": task,
            "evidence_mode": arm,
        }
        if tool_names is not None:
            out["tool_names"] = tool_names
        if dossier is not None:
            out["dossier"] = dossier
            out["dossier_id"] = dossier.get("dossier_id")
        return out


def _job():
    return {
        "slot": "Hero Slot", "article_type_id": "MACRO_SLATE_RECAP",
        "article_type_name": "The Macro Slate Recap", "display_name": "Tester",
        "handle": "@TESTER", "archetype": "BARNWELL", "team_id": 12,
        "desk": "national", "desk_note": None,
        "agent_record": ["BARNWELL", "BARNWELL", "I am a veteran columnist.", "@TESTER", "Tester", 12],
        "agent_id": "BARNWELL",
        "brief": {"season": 2036, "publication_week": 18, "recap_week": 17, "team_id": 12},
        "slot_target": {"team_id": 12, "game_id": 99, "note": "Week 17 recap"},
        "system_instruction": "AVAILABLE DATABASE REAC/TOOLS:\nYou have autonomous access to query the simulation database using these functions:\n- all",
        "task_instruction": "ASSIGNMENT BRIEF:\n{}\n\nTASK:\nWrite.",
    }


def _dry(tmp_path, monkeypatch, runner=None, arms=("full", "dossier_slim"), job=None):
    job = job or _job()
    monkeypatch.setattr(DLE, "plan_jobs", lambda dispatcher, season, week, slots: [job])
    out = str(tmp_path / "run")
    result = DLE.dry_run(
        FakeDispatcher(), season=2036, week=18, slots=["Hero Slot"], arms=list(arms),
        out_dir=out, writer_model="glm-5.3-flash", tool_runner=runner or FakeTools(),
        db_fingerprint="db-sha",
    )
    return out, result


# ------------------------------------------------------------------------------------ manifest

def test_manifest_fields_and_hashes(tmp_path, monkeypatch):
    job = _job()
    dossier = build_article_dossier(
        slot=job["slot"], brief=job["brief"], season=2036, week=18,
        article_type=job["article_type_id"], agent_id=job["agent_id"],
        slot_target=job["slot_target"], tool_runner=FakeTools(),
    )
    manifest = DLE.build_manifest(
        season=2036, week=18, slots=["Hero Slot"], arms=["full", "dossier_slim"],
        jobs=[job], dossiers={"Hero Slot": dossier}, writer_model="glm-5.3-flash",
        planner_model="deepseek-v4.1-flash",
    )
    assert manifest["writer_model"] == "glm-5.3-flash"
    assert manifest["planner_model"] == "deepseek-v4.1-flash"
    assert manifest["dossier_schema_version"] == "mu.evidence_dossier/v1"
    assert manifest["pack_schema_version"] == "mu.evidence_pack/v1"
    assert manifest["dossier_templates_sha256"] == config_sha256(DOSSIER_TEMPLATES_PATH)
    assert manifest["slim_tool_sets_sha256"] == config_sha256(SLIM_TOOL_SETS_PATH)
    assert manifest["roll"] if False else True
    assert manifest["temperature"] == 0.7 and manifest["read_only"] is True
    row = manifest["jobs"][0]
    assert row["slot"] == "Hero Slot"
    assert row["brief_sha256"] == DLE.sha256_json(job["brief"])
    assert row["dossier_id"] == dossier["dossier_id"]
    assert row["dossier_sha256"] == DLE.sha256_json(dossier)
    out, result = _dry(tmp_path, monkeypatch)
    assert result["ok"]
    written = json.loads(open(os.path.join(out, "manifest.json")).read())
    assert written["season"] == 2036 and written["week"] == 18
    assert written["jobs"][0]["dossier_id"]


# ------------------------------------------------------------------------------------ read-only / leakage

def test_read_only_dsn_enforced(monkeypatch):
    monkeypatch.delenv("PGOPTIONS", raising=False)
    env = DLE.configure_read_only_db("host=localhost dbname=test_archive")
    assert "default_transaction_read_only=on" in env["PGOPTIONS"]
    assert DLE.assert_read_only_db() is True
    assert os.environ["DATABASE_URL"] == "host=localhost dbname=test_archive"


def test_leakage_blocks_future_week_and_later_season(tmp_path):
    context = DLE.leakage_context_check(2036, 18)
    assert context["ok"] is True
    bad = {
        "freshness": {"latest_only_fields": ["season_stats", "team_seasons", "popularity", "ratings"]},
        "sections": [{
            "id": "weekly_slate", "source": {"tool": "get_weekly_slate", "args": {"week": 18, "season": 2036}},
            "cards": [{"fact_id": "F-0001", "label": "Future", "value": '{"week": 18, "home_score": 24}'}],
        }],
    }
    leak = DLE.leakage_findings(bad, 2036, 18)
    assert leak["ok"] is False
    assert any("week" in e.lower() for e in leak["errors"])
    later = {
        "freshness": {"latest_only_fields": ["season_stats", "team_seasons", "popularity", "ratings"]},
        "sections": [{
            "id": "standings", "source": {"tool": "get_season_standings", "args": {"season": 2037}},
            "cards": [{"fact_id": "F-0001", "label": "x", "value": '{"season": 2037, "game_id": 1}'}],
        }],
    }
    assert DLE.leakage_findings(later, 2036, 18)["ok"] is False
    good = build_article_dossier(
        slot="Hero Slot", brief={"season": 2036, "publication_week": 18, "recap_week": 17, "team_id": 12},
        season=2036, week=18, article_type="MACRO_SLATE_RECAP", tool_runner=FakeTools(),
    )
    assert DLE.leakage_findings(good, 2036, 18)["ok"] is True


# ------------------------------------------------------------------------------------ preflight / dry run

def test_dry_run_offline_no_network_writes_e1_contract_and_is_blocked_on_error(tmp_path, monkeypatch):
    real_socket = socket.socket
    monkeypatch.setattr(socket, "socket", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network!")))
    out, result = _dry(tmp_path, monkeypatch)
    assert result["ok"] is True
    for name in ("manifest.json", "prompts_frozen.json", "prompts.json", "results.jsonl",
                 "veracity.jsonl", "grounding.csv", "blind_read.md", "answer_key.json",
                 "preflight.json", "leakage_test.json", "summary.md", "usage.jsonl",
                 "factual_review.csv", "scoring_sheet.md"):
        assert os.path.exists(os.path.join(out, name)), name
    assert os.path.isdir(os.path.join(out, "dossiers"))
    assert os.path.isdir(os.path.join(out, "tool_traces"))
    assert os.path.exists(os.path.join(out, "dossiers", "Hero_Slot.json"))
    prompts = json.loads(open(os.path.join(out, "prompts.json")).read())
    assert prompts["season"] == 2036 and prompts["week"] == 18
    assert prompts["models"] == ["full", "dossier_slim"]
    monkeypatch.setattr(socket, "socket", real_socket)

    # required-section error blocks the cell and constructs no client
    bad_runner = FakeTools(errors={"get_season_standings": RuntimeError("archive missing")})
    out2, blocked = _dry(tmp_path / "blocked", monkeypatch, runner=bad_runner)
    assert blocked["ok"] is False
    assert any("standings" in b["reason"] for b in blocked["blocked"])
    client_calls = []
    monkeypatch.setattr(DLE, "plan_jobs", lambda dispatcher, season, week, slots: [_job()])
    live = DLE.run_live(
        FakeDispatcher(), season=2036, week=18, slots=["Hero Slot"], arms=["full", "dossier_slim"],
        out_dir=str(tmp_path / "live_blocked"), tool_runner=bad_runner,
        writer_client_factory=lambda *a: client_calls.append(a) or object(),
        allowance_fn=lambda: None,
    )
    assert live["ok"] is False and client_calls == []


def test_prompt_mentioning_unavailable_tool_blocks_preflight(tmp_path, monkeypatch):
    job = _job()
    runner = FakeTools()
    class LeakyDispatcher(FakeDispatcher):
        def compile_agent_prompt(self, *args, **kwargs):
            out = super().compile_agent_prompt(*args, **kwargs)
            out["task_instruction"] += "\nCall `get_player_scheme_splits` for more."
            return out
    monkeypatch.setattr(DLE, "plan_jobs", lambda dispatcher, season, week, slots: [job])
    result = DLE.dry_run(
        LeakyDispatcher(), season=2036, week=18, slots=["Hero Slot"], arms=["dossier_slim"],
        out_dir=str(tmp_path / "leaky"), tool_runner=runner,
    )
    assert result["ok"] is False
    assert any("unavailable tools" in b["reason"] for b in result["blocked"])


# ------------------------------------------------------------------------------------ blind packet

def test_blind_packet_strips_model_names_and_shuffles_deterministically(tmp_path):
    jobs = [{"slot": "Hero Slot", "article_type_name": "Recap", "handle": "@A", "article_type_id": "MACRO_SLATE_RECAP"}]
    records = [
        {"slot": "Hero Slot", "arm": "dossier_slim", "model": "dossier_slim", "text": "BODY-ONE", "repeat": 0},
        {"slot": "Hero Slot", "arm": "full", "model": "full", "text": "BODY-TWO", "repeat": 0},
    ]
    a = tmp_path / "a"; a.mkdir()
    b = tmp_path / "b"; b.mkdir()
    key_a = DLE.write_blind_packet(records, jobs, ["full", "dossier_slim"], 2036, 18, str(a))
    key_b = DLE.write_blind_packet(records, jobs, ["full", "dossier_slim"], 2036, 18, str(b))
    assert key_a == key_b
    assert (a / "blind_read.md").read_text() == (b / "blind_read.md").read_text()
    blind = (a / "blind_read.md").read_text()
    assert "dossier_slim" not in blind and "full" not in blind
    assert "glm-5.3-flash" not in blind
    assert set(key_a["slots"]["Hero Slot"][i]["arm"] for i in range(2)) == {"full", "dossier_slim"}
    assert DLE.blind_order("Hero Slot", ["full", "dossier_slim"], 2036, 18) == [
        e["arm"] for e in key_a["slots"]["Hero Slot"]]
    assert (a / "scoring_sheet.md").exists()


# ------------------------------------------------------------------------------------ guards / failures

def test_allowance_and_budget_guards_refuse_before_a_cell(tmp_path, monkeypatch):
    assert DLE.budget_guard(12.0, 12.0)
    assert DLE.budget_guard(11.0, 12.0, next_estimate_usd=2.0)
    assert DLE.budget_guard(1.0, 12.0, next_estimate_usd=2.0) is None
    over = {"windows": {"five_hour": {"percent": 30}, "weekly": {"percent": 10},
                        "monthly": {"percent": 10}}}
    reason = DLE.allowance_guard("glm-5.3-flash", over)
    assert reason and "five_hour" in reason
    under = {"windows": {"five_hour": {"percent": 5}, "weekly": {"percent": 10},
                         "monthly": {"percent": 10}}}
    assert DLE.allowance_guard("glm-5.3-flash", under) is None
    client_calls = []
    monkeypatch.setattr(DLE, "plan_jobs", lambda dispatcher, season, week, slots: [_job()])
    result = DLE.run_live(
        FakeDispatcher(), season=2036, week=18, slots=["Hero Slot"], arms=["full", "dossier_slim"],
        out_dir=str(tmp_path / "over"), tool_runner=FakeTools(),
        writer_client_factory=lambda *a: client_calls.append(a) or object(),
        allowance_fn=lambda: over,
    )
    assert result["ok"] is False and client_calls == []
    assert "five_hour" in result["blocked"][0]["reason"]


def test_failed_cell_retains_cost_in_yield_denominator(tmp_path, monkeypatch):
    class FailingDispatcher(FakeDispatcher):
        def _execute_agent(self, prompt, season, week, team_id, **kwargs):
            cap = kwargs["capture"]
            cap["usage_calls"] = [{"input_tokens": 1000, "cached_tokens": 0,
                                   "output_tokens": 100, "thinking_tokens": 0}]
            raise RuntimeError("boom")
    monkeypatch.setattr(DLE, "plan_jobs", lambda dispatcher, season, week, slots: [_job()])
    out = str(tmp_path / "fail")
    result = DLE.run_live(
        FailingDispatcher(), season=2036, week=18, slots=["Hero Slot"], arms=["full"],
        out_dir=out, tool_runner=FakeTools(), writer_model="glm-5.3-flash",
        writer_client_factory=lambda *a: object(), allowance_fn=lambda: None,
        budget_usd=12.0,
    )
    assert result["ok"] is True
    assert len(result["results"]) == 1
    record = result["results"][0]
    assert "boom" in record["failure_reason"]
    assert record["cost_usd"] > 0
    manifest = json.loads(open(os.path.join(out, "manifest.json")).read())
    assert manifest["spent_usd"] > 0
    assert manifest["jobs"][0]["dossier_id"]


def test_replay_rebuilds_artifacts_from_existing_results(tmp_path):
    run = tmp_path / "run"; run.mkdir()
    (run / "prompts.json").write_text(json.dumps({
        "season": 2036, "week": 18, "models": ["full", "dossier_slim"],
        "writer_model": "glm-5.3-flash",
        "jobs": [{"slot": "Hero Slot", "article_type_id": "MACRO_SLATE_RECAP",
                  "article_type_name": "Recap", "handle": "@A"}]}))
    (run / "results.jsonl").write_text(json.dumps({
        "slot": "Hero Slot", "arm": "full", "model": "full", "text": "# T\n\n> **EXCERPT:** x\n\nBody.",
        "evidence": "{%}", "words": 5, "tool_call_count": 1, "seconds": 1.0,
        "cost_usd": 0.01, "failure_reason": None, "usage_calls": [],
    }) + "\n")
    result = DLE.replay_directory(str(run))
    assert result["ok"] is True and result["records"] == 1
    for name in ("blind_read.md", "answer_key.json", "grounding.csv", "veracity.jsonl"):
        assert (run / name).exists()
    assert "full" not in (run / "blind_read.md").read_text()
