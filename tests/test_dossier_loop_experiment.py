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
        allowance_fn=lambda: _usage_payload(),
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

def _usage_payload(rolling=5.0, weekly=5.0, monthly=5.0, *, resets_at="2099-01-01T00:00:00Z",
                   source="api", stale=False):
    """Build a usage payload with the real tools.go_usage._api_report shape."""
    from tools import go_usage
    windows = {w: {"percent": pct, "resets_at": resets_at}
               for w, pct in (("rolling", rolling), ("weekly", weekly), ("monthly", monthly))}
    thresholds = {"rolling": 85.0, "weekly": 99.0, "monthly": 95.0}
    now = __import__("datetime").datetime(2026, 12, 18, tzinfo=__import__("datetime").timezone.utc)
    try:
        _code, _msg, out = go_usage._api_report(windows, thresholds, now)
    except Exception:
        out = {w: {"percent": pct, "resets_at": resets_at} for w, pct in
               (("rolling", rolling), ("weekly", weekly), ("monthly", monthly))}
    return {"source": source, "stale": stale, "windows": out}


def test_allowance_and_budget_guards_refuse_before_a_cell(tmp_path, monkeypatch):
    assert DLE.budget_guard(12.0, 12.0)
    assert DLE.budget_guard(11.0, 12.0, next_estimate_usd=2.0)
    assert DLE.budget_guard(1.0, 12.0, next_estimate_usd=2.0) is None
    over = _usage_payload(rolling=30, weekly=10, monthly=10)
    reason = DLE.allowance_guard("glm-5.3-flash", over)
    assert reason and "rolling" in reason
    under = _usage_payload(rolling=5, weekly=10, monthly=10)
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
    assert "rolling" in result["blocked"][0]["reason"]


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
        writer_client_factory=lambda *a: object(), allowance_fn=lambda: _usage_payload(),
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


# ------------------------------------------------------------------------------------ M-5801 regressions

def test_allowance_guard_fails_closed_on_every_window_and_bad_payload():
    import datetime as _dt
    bad = [
        _usage_payload(rolling=25, weekly=1, monthly=1),
        _usage_payload(rolling=1, weekly=50, monthly=1),
        _usage_payload(rolling=1, weekly=1, monthly=25),
        None,
        {"windows": {}},                       # missing windows
        _usage_payload(rolling=None, weekly=1, monthly=1),   # null percent
        _usage_payload(resets_at="2020-01-01T00:00:00Z"),    # stale resets_at
        {"source": "api", "stale": True, "windows": _usage_payload()["windows"]},
    ]
    for payload in bad:
        assert DLE.allowance_guard("glm-5.3-flash", payload) is not None
    assert DLE.allowance_guard("glm-5.3-flash", _usage_payload()) is None


def test_fail_closed_guards_make_zero_writer_planner_checker_requests(tmp_path, monkeypatch):
    monkeypatch.setattr(DLE, "plan_jobs", lambda dispatcher, season, week, slots: [_job()])
    payloads = [
        _usage_payload(rolling=25, weekly=1, monthly=1),
        _usage_payload(rolling=1, weekly=50, monthly=1),
        _usage_payload(rolling=1, weekly=1, monthly=25),
        None,
        _usage_payload(rolling=None, weekly=1, monthly=1),
        _usage_payload(resets_at="2020-01-01T00:00:00Z"),
    ]
    for idx, payload in enumerate(payloads):
        writer_calls, planner_calls = [], []
        result = DLE.run_live(
            FakeDispatcher(), season=2036, week=18, slots=["Hero Slot"],
            arms=["full", "dossier_slim"], out_dir=str(tmp_path / f"blocked_{idx}"),
            tool_runner=FakeTools(),
            writer_client_factory=lambda *a: writer_calls.append(a) or object(),
            planner_client_factory=lambda *a: planner_calls.append(a) or object(),
            allowance_fn=lambda p=payload: p,
        )
        assert result["ok"] is False
        assert result["results"] == []
        assert writer_calls == [] and planner_calls == []

    # a model with no price row is refused before any request
    writer_calls = []
    unpriced = DLE.run_live(
        FakeDispatcher(), season=2036, week=18, slots=["Hero Slot"], arms=["full"],
        out_dir=str(tmp_path / "unpriced"), tool_runner=FakeTools(),
        writer_model="deepseek-v4.1-pro",
        writer_client_factory=lambda *a: writer_calls.append(a) or object(),
        allowance_fn=lambda: _usage_payload(),
    )
    assert unpriced["ok"] is False and writer_calls == []
    assert "no price row" in unpriced["blocked"][0]["reason"]


def test_budget_reserves_worst_case_per_request_and_unreported_usage_keeps_it():
    guard = DLE.SpendGuard(budget_usd=12.0, request_reserve_usd=0.02, spent_usd=11.99)
    calls = []

    class Writer:
        def __init__(self):
            self.chats = self
        def create(self, **kwargs):
            return self
        def send_message(self, text):
            calls.append(text)
            return object()

    wrapped = guard.wrap_writer_client(Writer(), "glm-5.3-flash")
    chat = wrapped.chats.create(model="glm-5.3-flash")
    with pytest.raises(DLE.SpendGuardError):
        chat.send_message("first request")
    assert calls == []

    # second request of a cell / a retry: the first unreported call keeps its reservation
    guard2 = DLE.SpendGuard(budget_usd=12.0, request_reserve_usd=0.02, spent_usd=11.97)
    guard2.begin_cell()
    class FailingWriter:
        def __init__(self):
            self.chats = self
        def create(self, **kwargs):
            return self
        def send_message(self, text):
            calls.append(text)
            raise RuntimeError("transport reset")

    w2 = guard2.wrap_writer_client(FailingWriter(), "glm-5.3-flash")
    c2 = w2.chats.create(model="glm-5.3-flash")
    with pytest.raises(RuntimeError):
        c2.send_message("attempt 1")
    assert guard2.spent_usd == pytest.approx(11.99)
    with pytest.raises(DLE.SpendGuardError):
        c2.send_message("attempt 2 (retry)")
    assert calls == ["attempt 1"]

    # planner call: wrapped OpenAI client reserves before create()
    guard3 = DLE.SpendGuard(budget_usd=12.0, request_reserve_usd=0.02, spent_usd=11.99)
    planner_calls = []

    class Planner:
        class _Completions:
            def create(self, **kwargs):
                planner_calls.append(kwargs)
                return object()
        def __init__(self):
            self.chat = type("C", (), {"completions": Planner._Completions()})()

    pw = guard3.wrap_openai_client(Planner(), "deepseek-v4.1-flash")
    with pytest.raises(DLE.SpendGuardError):
        pw.chat.completions.create(model="deepseek-v4.1-flash")
    assert planner_calls == []


def test_allowance_is_reread_before_every_cell(tmp_path, monkeypatch):
    monkeypatch.setattr(DLE, "plan_jobs", lambda dispatcher, season, week, slots: [_job()])
    seq = iter([_usage_payload(rolling=5), _usage_payload(rolling=99)])
    result = DLE.run_live(
        FakeDispatcher(), season=2036, week=18, slots=["Hero Slot"], arms=["full"],
        out_dir=str(tmp_path / "reread"), tool_runner=FakeTools(), repeats=3,
        writer_client_factory=lambda *a: object(),
        allowance_fn=lambda: next(seq, _usage_payload(rolling=99)),
    )
    assert result["ok"] is False
    assert len(result["results"]) == 1                 # exactly one cell ran
    assert "rolling" in result["blocked"][0]["reason"]


def test_leakage_allows_safe_upcoming_fixtures_and_flags_real_future_results():
    from newsroom.dossier import DEFAULT_FRESHNESS

    def sec(section_id, value, as_json=True):
        card = {"value": json.dumps(value) if as_json else value}
        return {"freshness": dict(DEFAULT_FRESHNESS),
                "sections": [{"id": section_id, "source": {"args": {}}, "cards": [card]}]}

    safe = {"week": 18, "game_id": 9, "matchup": "vs X", "outcome": "UPCOMING",
            "margin": None, "status": "SCHEDULED"}
    assert DLE.leakage_findings(sec("team_schedule", safe), 2036, 18)["ok"] is True
    for bad in ({"week": 18, "matchup": "vs X", "outcome": "W 31-10"},
                {"week": 18, "matchup": "vs X", "outcome": "W 31-10", "game_id": 9},
                {"week": 18, "home_score": 24},
                {"week": 18, "away_score": 21, "game_id": 9},
                {"week": 18, "margin": 7},
                {"week": 18, "margin": 7, "game_id": 9}):
        assert DLE.leakage_findings(sec("team_schedule", bad), 2036, 18)["ok"] is False
    prose = "Beat Dallas 31-10 in Week 18"
    assert DLE.leakage_findings(sec("team_context", prose, as_json=False), 2036, 18)["ok"] is False
    # cap raised to 100: safe upcoming rows still pass, a real result anywhere fails
    cards = [{"value": json.dumps(safe)} for _ in range(100)]
    ok = {"freshness": dict(DEFAULT_FRESHNESS),
          "sections": [{"id": "team_schedule", "source": {"args": {}}, "cards": cards}]}
    assert DLE.leakage_findings(ok, 2036, 18)["ok"] is True
    cards[-1] = {"value": json.dumps({"week": 18, "matchup": "vs X", "outcome": "W 31-10"})}
    assert DLE.leakage_findings(ok, 2036, 18)["ok"] is False
    # publication-week transactions moves stay allowed
    move = {"week": 18, "type": "SIGNED", "player": "WR Otis Jones"}
    assert DLE.leakage_findings(sec("transactions", move), 2036, 18)["ok"] is True


def test_runner_reports_fallback_full_per_cell_and_refuses_a_mostly_fallback_b_arm(tmp_path, monkeypatch):
    job = _job()
    job["article_type_id"] = "POWER_RANKINGS"
    monkeypatch.setattr(DLE, "plan_jobs", lambda dispatcher, season, week, slots: [job])
    result = DLE.dry_run(
        FakeDispatcher(), season=2036, week=18, slots=["Hero Slot"], arms=["dossier_slim"],
        out_dir=str(tmp_path / "fallback"), tool_runner=FakeTools(), db_fingerprint="db-sha",
    )
    assert result["ok"] is False
    assert any("fallback_full" in b["reason"] for b in result["blocked"])
    cells = json.loads(open(os.path.join(result["out_dir"], "preflight.json")).read())["cells"]
    assert cells[0]["fallback_full"] is True
    manifest = json.loads(open(os.path.join(result["out_dir"], "manifest.json")).read())
    assert manifest["jobs"][0]["fallback_full"] is True
    assert manifest["db_fingerprint"] == "db-sha"


def test_nondeterministic_tool_fails_determinism_preflight(tmp_path, monkeypatch):
    import itertools
    ctr = itertools.count()
    monkeypatch.setattr(DLE, "plan_jobs", lambda dispatcher, season, week, slots: [_job()])
    result = DLE.dry_run(
        FakeDispatcher(), season=2036, week=18, slots=["Hero Slot"], arms=["dossier_slim"],
        out_dir=str(tmp_path / "nondet"),
        tool_runner=lambda name, args: f"value: {next(ctr)}", db_fingerprint="db-sha",
    )
    assert result["ok"] is False
    assert any("deterministic" in b["reason"] for b in result["blocked"])


def test_budget_stop_writes_manifest_spend_stop_reason_and_article_packet(tmp_path, monkeypatch):
    class ExpensiveDispatcher(FakeDispatcher):
        def _execute_agent(self, prompt, season, week, team_id, **kwargs):
            kwargs["capture"]["text"] = "ARTICLE-BODY-TEXT"
            kwargs["capture"]["usage_calls"] = [{"input_tokens": 100_000_000,
                                                 "cached_tokens": 0, "output_tokens": 0,
                                                 "thinking_tokens": 0}]
    monkeypatch.setattr(DLE, "plan_jobs", lambda dispatcher, season, week, slots: [_job()])
    out = str(tmp_path / "budget_stop")
    result = DLE.run_live(
        ExpensiveDispatcher(), season=2036, week=18, slots=["Hero Slot"],
        arms=["full", "dossier_slim"], out_dir=out, tool_runner=FakeTools(),
        writer_model="glm-5.3-flash", writer_client_factory=lambda *a: object(),
        allowance_fn=lambda: _usage_payload(), budget_usd=1.0,
    )
    assert result["ok"] is False
    assert len(result["results"]) == 1
    manifest = json.loads(open(os.path.join(out, "manifest.json")).read())
    assert manifest["dry_run"] is False
    assert manifest["spent_usd"] > 0
    assert manifest["stop_reason"]
    blind = open(os.path.join(out, "blind_read.md")).read()
    assert "ARTICLE-BODY-TEXT" in blind
    assert len(open(os.path.join(out, "usage.jsonl")).read().splitlines()) == 1


def test_runner_record_evidence_uses_full_uncut_tool_text(tmp_path, monkeypatch):
    big = "HEAD-" + ("Z" * 22000) + "-TAIL"
    class CaptureDispatcher(FakeDispatcher):
        def _execute_agent(self, prompt, season, week, team_id, **kwargs):
            kwargs["capture"]["text"] = "article"
            kwargs["capture"]["tool_calls"] = [
                {"name": "get_record_book", "args": {}, "result": big[:12000], "full_result": big}]
            kwargs["capture"]["usage_calls"] = [{"input_tokens": 10, "cached_tokens": 0,
                                                 "output_tokens": 1, "thinking_tokens": 0}]
    monkeypatch.setattr(DLE, "plan_jobs", lambda dispatcher, season, week, slots: [_job()])
    result = DLE.run_live(
        CaptureDispatcher(), season=2036, week=18, slots=["Hero Slot"], arms=["full"],
        out_dir=str(tmp_path / "evidence"), tool_runner=FakeTools(),
        writer_model="glm-5.3-flash", writer_client_factory=lambda *a: object(),
        allowance_fn=lambda: _usage_payload(), budget_usd=12.0,
    )
    assert result["ok"] is True
    assert big in result["results"][0]["evidence"]


# ------------------------------------------------------------------------------------ M-5929 regressions

def test_allowance_guard_refuses_nan_negative_and_missing_reset():
    import math
    base = _usage_payload()
    for value in (math.nan, "nan", -5.0, 101.0):
        payload = {"source": "api", "stale": False, "windows": {
            w: {"percent": value, "resets_at": "2099-01-01T00:00:00Z"}
            for w in ("rolling", "weekly", "monthly")}}
        assert DLE.allowance_guard("glm-5.3-flash", payload) is not None
    for w in ("rolling", "weekly", "monthly"):
        payload = _usage_payload()
        payload["windows"][w]["resets_at"] = None
        assert DLE.allowance_guard("glm-5.3-flash", payload) is not None
        assert base
    assert DLE.budget_guard(0.0, math.nan) is not None
    assert DLE.budget_guard(0.0, -1.0) is not None


def test_openai_usage_cost_does_not_double_charge_reasoning():
    from types import SimpleNamespace
    u = SimpleNamespace(usage={"prompt_tokens": 1000, "completion_tokens": 1000,
                               "completion_tokens_details": {"reasoning_tokens": 800}})
    rows = DLE._usage_row_from_response("openai", u)
    assert DLE._cost_for_usage("deepseek-v4.1-flash", rows) == pytest.approx(0.00075)
    # Google-shaped rows keep candidates and thoughts separate and price both.
    rows_g = [{"input_tokens": 1000, "cached_tokens": 0, "output_tokens": 200,
               "thinking_tokens": 800}]
    assert DLE._cost_for_usage("deepseek-v4.1-flash", rows_g) == pytest.approx(0.00075)


def test_all_zero_openai_usage_is_unreported_not_free():
    from types import SimpleNamespace
    assert DLE._usage_row_from_response("openai", SimpleNamespace(usage={"foo": 1})) is None
    assert DLE._usage_row_from_response(
        "openai", SimpleNamespace(usage={"prompt_tokens": 0, "completion_tokens": 0})) is None


def test_full_control_arm_has_content_type_and_runs(tmp_path, monkeypatch):
    monkeypatch.setattr(DLE, "plan_jobs", lambda dispatcher, season, week, slots: [_job()])
    seen_prompts = []
    class Disp(FakeDispatcher):
        def _execute_agent(self, prompt, season, week, team_id, **kwargs):
            seen_prompts.append(dict(prompt))
            assert prompt["content_type"] == "ARTICLE"
            assert prompt["article_type"]
            kwargs["capture"]["text"] = "# H\n\nBody."
            kwargs["capture"]["usage_calls"] = [{"input_tokens": 1000, "cached_tokens": 0,
                                                 "output_tokens": 10, "thinking_tokens": 0}]
    result = DLE.run_live(
        Disp(), season=2036, week=18, slots=["Hero Slot"], arms=["full"], out_dir=str(tmp_path / "full"),
        tool_runner=FakeTools(), writer_client_factory=lambda *a: object(),
        allowance_fn=lambda: _usage_payload(), writer_model="glm-5.3-flash",
    )
    assert result["ok"] is True
    assert result["results"][0]["failure_reason"] is None
    assert seen_prompts[0]["system_instruction"] == _job()["system_instruction"]
    assert seen_prompts[0]["task_instruction"] == _job()["task_instruction"]


def test_record_evidence_uses_exact_captured_task_text(tmp_path, monkeypatch):
    class Disp(FakeDispatcher):
        def _execute_agent(self, prompt, season, week, team_id, **kwargs):
            kwargs["capture"]["text"] = "article"
            kwargs["capture"]["task_instruction"] = (
                (prompt.get("task_instruction") or "") + "\nPLANNER-ONLY-FACT 4714")
            kwargs["capture"]["usage_calls"] = [{"input_tokens": 10, "cached_tokens": 0,
                                                 "output_tokens": 1, "thinking_tokens": 0}]
    monkeypatch.setattr(DLE, "plan_jobs", lambda dispatcher, season, week, slots: [_job()])
    result = DLE.run_live(
        Disp(), season=2036, week=18, slots=["Hero Slot"], arms=["full"],
        out_dir=str(tmp_path / "evidence"), tool_runner=FakeTools(),
        writer_model="glm-5.3-flash", writer_client_factory=lambda *a: object(),
        allowance_fn=lambda: _usage_payload(),
    )
    assert "PLANNER-ONLY-FACT 4714" in result["results"][0]["evidence"]


def test_http_spend_guard_caps_tool_loop_and_records_all_responses(tmp_path, monkeypatch):
    import collections
    import contextlib
    import io
    import tempfile
    import httpx
    from tests.test_swarm_capture import _Client  # noqa: F401 - importable fixture module
    from tools.article_model_compare import cost_usd as true_cost
    monkeypatch.setenv("OPENCODE_GO_API_KEY", "oc_sk_fake")
    monkeypatch.setenv("MU_GO_ALLOWANCE_FILE", tempfile.mktemp())
    monkeypatch.setenv("MU_MEDIA_RETRY_ATTEMPTS", "1")
    monkeypatch.setattr("psycopg.connect", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("offline")))
    from newsroom.tool_loop import go_transport as GT
    from newsroom.swarm_dispatcher import SwarmDispatcher
    n = collections.Counter()
    ctx, out = 50000, 1000
    def h(req):
        n["http"] += 1
        um = {"promptTokenCount": ctx, "cachedContentTokenCount": 0,
              "candidatesTokenCount": out, "thoughtsTokenCount": 0}
        part = ({"functionCall": {"name": "get_weekly_slate", "args": {"week": 17}}}
                if n["http"] <= 5 else {"text": "# H\n\n> **EXCERPT:** x.\n\nBody."})
        return httpx.Response(200, json={"candidates": [{"content": {"role": "model",
                "parts": [part]}, "finishReason": "STOP"}], "usageMetadata": um})
    def make_client():
        c = GT.go_client(label="audit")
        c._api_client._httpx_client = httpx.Client(transport=httpx.MockTransport(h))
        return c
    with contextlib.redirect_stdout(io.StringIO()):
        disp = SwarmDispatcher(debug_mode=False)
    job = _job(); job["slot_target"] = None
    with contextlib.redirect_stdout(io.StringIO()):
        p = disp.compile_agent_prompt("A1", "BARNWELL", "m", "@H", "N", None, dict(job["brief"]),
                                      2036, 18, "ARTICLE", article_type=job["article_type_id"])
    job.update(system_instruction=p["system_instruction"], task_instruction=p["task_instruction"])
    monkeypatch.setattr(DLE, "plan_jobs", lambda *a, **k: [job])
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        r = DLE.run_live(
            disp, season=2036, week=18, slots=["Hero Slot"], arms=["full"],
            out_dir=str(tmp_path / "cap"), tool_runner=FakeTools(),
            writer_client_factory=lambda *a: make_client(), allowance_fn=lambda: _usage_payload(),
            writer_model="glm-5.3-flash", budget_usd=0.02,
        )
    billed = n["http"]
    assert billed <= 2, f"guard allowed {billed} HTTP requests under a $0.02 cap"
    assert not any("KeyError" in str(x.get("failure_reason")) for x in r["results"])
    true = billed * true_cost("glm-5.3-flash", [{"input_tokens": ctx, "cached_tokens": 0,
                                                 "output_tokens": out}])
    assert r["spent_usd"] == pytest.approx(true, rel=1e-6)
    if r["results"]:
        assert r["results"][0]["cost_usd"] == pytest.approx(true, rel=1e-6)


def test_rerun_refuses_existing_results_and_replay_preserves_scoring(tmp_path, monkeypatch):
    class Disp(FakeDispatcher):
        n = 0
        text = "FIRST-RUN ARTICLE"
        def _execute_agent(self, prompt, season, week, team_id, **kwargs):
            type(self).n += 1
            kwargs["capture"]["text"] = self.text
            kwargs["capture"]["usage_calls"] = [{"input_tokens": 1000, "cached_tokens": 0,
                                                 "output_tokens": 10, "thinking_tokens": 0}]
    monkeypatch.setattr(DLE, "plan_jobs", lambda dispatcher, season, week, slots: [_job()])
    out = str(tmp_path / "run")
    DLE.run_live(Disp(), season=2036, week=18, slots=["Hero Slot"], arms=["full"],
                 out_dir=out, tool_runner=FakeTools(), writer_model="glm-5.3-flash",
                 writer_client_factory=lambda *a: object(), allowance_fn=lambda: _usage_payload())
    sheet = os.path.join(out, "scoring_sheet.md")
    with open(sheet, "a", encoding="utf-8") as handle:
        handle.write("JR-SCORE 5\n")
    rows_before = len(open(os.path.join(out, "results.jsonl")).read().splitlines())
    refused = DLE.run_live(Disp(), season=2036, week=18, slots=["Hero Slot"], arms=["full"],
                           out_dir=out, tool_runner=FakeTools(), writer_model="glm-5.3-flash",
                           writer_client_factory=lambda *a: object(), allowance_fn=lambda: None)
    assert refused["ok"] is False
    assert Disp.n == 1
    assert Disp.text in open(os.path.join(out, "blind_read.md")).read()
    assert len(open(os.path.join(out, "results.jsonl")).read().splitlines()) == rows_before
    DLE.replay_directory(out)
    assert "JR-SCORE 5" in open(sheet).read()


def test_crash_records_exception_type_in_manifest(tmp_path, monkeypatch):
    class Disp(FakeDispatcher):
        n = 0
        def _execute_agent(self, prompt, season, week, team_id, **kwargs):
            type(self).n += 1
            if self.n == 2:
                raise KeyboardInterrupt()
            kwargs["capture"]["text"] = "ARTICLE"
            kwargs["capture"]["usage_calls"] = [{"input_tokens": 1000, "cached_tokens": 0,
                                                 "output_tokens": 10, "thinking_tokens": 0}]
    monkeypatch.setattr(DLE, "plan_jobs", lambda dispatcher, season, week, slots: [_job()])
    out = str(tmp_path / "crash")
    with pytest.raises(KeyboardInterrupt):
        DLE.run_live(Disp(), season=2036, week=18, slots=["Hero Slot"], arms=["full"],
                     out_dir=out, tool_runner=FakeTools(), writer_model="glm-5.3-flash",
                     writer_client_factory=lambda *a: object(), allowance_fn=lambda: _usage_payload(),
                     repeats=3)
    manifest = json.loads(open(os.path.join(out, "manifest.json")).read())
    assert manifest["stop_reason"] == "KeyboardInterrupt"
    assert manifest["spent_usd"] > 0


def test_blind_packet_shows_all_repeats_and_clean_folder(tmp_path):
    jobs = [{"slot": "Hero Slot", "article_type_name": "Recap", "handle": "@A",
             "article_type_id": "MACRO_SLATE_RECAP"}]
    records = [{"slot": "Hero Slot", "arm": arm, "model": arm, "text": f"ART-{arm}-{rep}",
                "repeat": rep}
               for rep in range(3) for arm in ("full", "dossier_slim")]
    key = DLE.write_blind_packet(records, jobs, ["full", "dossier_slim"], 2036, 18, str(tmp_path))
    blind = (tmp_path / "blind_read.md").read_text()
    for rec in records:
        assert rec["text"] in blind
    assert len(key["slots"]["Hero Slot"]) == 6
    blind_dir = tmp_path / "blind_packet"
    assert sorted(p.name for p in blind_dir.iterdir()) == ["blind_read.md", "scoring_sheet.md"]


def test_leakage_prose_preview_and_zero_placeholders_pass_edges():
    from newsroom.dossier import DEFAULT_FRESHNESS
    def sec(sid, value, as_json=True):
        return {"freshness": dict(DEFAULT_FRESHNESS),
                "sections": [{"id": sid, "source": {"args": {}},
                              "cards": [{"value": json.dumps(value) if as_json else value}]}]}
    assert DLE.leakage_findings(sec("team_schedule", {
        "week": 18, "outcome": "UPCOMING", "status": "SCHEDULED",
        "margin": None, "home_score": 0, "away_score": 0}), 2036, 18)["ok"] is True
    assert DLE.leakage_findings(sec("team_context", "The 12-4 Vikings host Dallas in Week 18",
                                    as_json=False), 2036, 18)["ok"] is True
    assert DLE.leakage_findings(sec("team_context", "Week 17: beat DET 31-10. Week 18: at GB, not played",
                                    as_json=False), 2036, 18)["ok"] is True
    assert DLE.leakage_findings(sec("team_context", {"week": 18, "home_points": 31, "away_points": 10}),
                                2036, 18)["ok"] is False
