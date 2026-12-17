"""The live-run spend ceiling of tools/social_model_compare.py (JR, 2026-11-19: $1 a run).

No network, no database and no model call: psycopg, the week planner, the prompt builder and the writer call are
all fakes, so the only thing under test is that the tool runs OpenCode Go models only, projects a Go allowance
run at $0 (no card charge), checks the ceiling before the first call, and records actual against ceiling.
"""
import json
from unittest import mock

import pytest

from tools import social_model_compare as SMC

ACCOUNT_COLUMNS = ("agent_id", "archetype", "team_id", "persistent_memory", "handle", "display_name")
PICKS = 3
GO_MODEL = "glm-5.3-flash"            # OpenCode Go id: allowance-backed, no paid per-token card price


class FakeCursor:
    """The one query main makes outside the patched helpers: the agent accounts."""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.sql = sql

    def fetchall(self):
        return [(f"a{i}", "DIE_HARD_FAN", 1, None, f"h{i}", f"H{i}") for i in range(PICKS)]

    def close(self):
        pass


class FakeConn:
    def __init__(self):
        self.read_only = False

    def cursor(self):
        return FakeCursor()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture
def live_run(monkeypatch, tmp_path):
    """Everything a live run needs except the model call, which records itself and returns a fake post."""
    psycopg = pytest.importorskip("psycopg")
    from newsroom import agent_memory
    from newsroom import personas
    from newsroom.tool_loop import go_transport

    picks = [{"kind": "REACTION", "agent_id": f"a{i}", "archetype": "DIE_HARD_FAN", "team_id": 1,
              "facts": {}, "subject": {"type": "game", "label": f"game {i}"}} for i in range(PICKS)]
    calls, clients = [], []
    state = {"prompt": "", "cost": 0.0}

    monkeypatch.setattr(psycopg, "connect", lambda dsn: FakeConn())
    monkeypatch.setattr(SMC, "load_week_context", lambda cur, season, week: {"teams": {}, "recap_games": []})
    monkeypatch.setattr(SMC, "plan_social_week", lambda ctx: {"assignments": []})
    monkeypatch.setattr(SMC, "sample", lambda plan: picks)
    monkeypatch.setattr(SMC, "reply_author", lambda *a, **k: None)
    monkeypatch.setattr(SMC, "build_prompt",
                        lambda writer, assignment, acct, persona, team, memory="", parent=None:
                        ("", state["prompt"]))
    monkeypatch.setattr(personas, "load_personas", lambda: {"DIE_HARD_FAN": "persona"})
    monkeypatch.setattr(personas, "build_persona_block", lambda *a, **k: "persona")
    monkeypatch.setattr(agent_memory, "build_memory_block", lambda *a, **k: "")
    # The Go client is a fake object; the writer call itself is faked below (no network).
    def fake_go_client(label=""):
        clients.append(label)
        return object()

    monkeypatch.setattr(go_transport, "go_client", fake_go_client)

    def fake_safe(writer, client, model, system, prompt):
        calls.append({"model": model, "chars": len(prompt)})
        return {"text": "post", "problems": [], "cost_usd": state["cost"],
                "usage": {"input": 10, "cached": 0, "output": 5, "thinking": 0}}

    monkeypatch.setattr(SMC, "_safe", fake_safe)

    def run(prompt_chars, extra=()):
        state["prompt"] = "x" * prompt_chars
        out = tmp_path / "compare.json"
        SMC.main(["--db", "host=localhost dbname=madden_2036 user=postgres", "--season", "2035", "--week", "9",
                  "--models", GO_MODEL, "--prompts", "new", "--no-memory", "--out", str(out), *extra])
        return json.loads(out.read_text())

    return {"run": run, "calls": calls, "state": state, "clients": clients}


class TestDefaultsAndProjection:
    def test_default_models_are_go_only(self):
        from newsroom.tool_loop.go_transport import is_go_model

        assert SMC.DEFAULT_MODELS == ["glm-5.3-flash", "muse-spark-1.3-contributor"]
        assert all(is_go_model(m) and not m.lower().startswith(("gemini", "ollama")) for m in SMC.DEFAULT_MODELS)

    def test_the_go_projection_is_zero_allowance_not_cash(self):
        prompt = [("system", "x" * 4000)] * PICKS
        projected = SMC.project_spend([GO_MODEL], {"new": prompt})
        assert projected["calls"] == PICKS
        assert projected["total"] == 0.0 and projected["by_model"][GO_MODEL] == 0.0
        assert SMC.projected_cost(GO_MODEL, [("", "x" * 40_000)]) == 0.0
        assert "allowance" in SMC.new_writer.cost_note(GO_MODEL).lower()

    def test_a_retired_gemini_model_is_refused_before_db_or_client(self, monkeypatch, tmp_path):
        psycopg = pytest.importorskip("psycopg")
        from newsroom.tool_loop import go_transport

        built = []
        with mock.patch.object(psycopg, "connect") as connect, \
                mock.patch.object(go_transport, "go_client", side_effect=lambda **k: built.append(k)):
            with pytest.raises(SystemExit) as exc:
                SMC.main(["--models", "gemini-3.8-flash", "--db", "host=localhost dbname=madden_2036",
                          "--out", str(tmp_path / "x.json")])
        assert "retired" in str(exc.value).lower()
        connect.assert_not_called()
        assert built == []


class TestSpendCeiling:
    def test_a_projected_cost_over_the_ceiling_refuses_before_any_call(self, live_run):
        """A synthetic over-ceiling projection refuses with the cost named and makes no call."""
        projection = {"by_model": {GO_MODEL: 1.01}, "total": 1.01, "calls": PICKS}
        with mock.patch.object(SMC, "project_spend", return_value=projection):
            with pytest.raises(SystemExit) as exc:
                live_run["run"](4000)
        message = str(exc.value)
        assert "$1.0100" in message and "--max-spend-usd $1.00" in message
        assert "no model call was made" in message
        assert live_run["calls"] == []
        assert live_run["clients"] == []

    def test_a_run_under_the_ceiling_records_actual_and_ceiling(self, live_run):
        """A Go run projects $0 (allowance, no card) under the $1.00 ceiling and records both figures."""
        results = live_run["run"](4000)
        assert len(live_run["calls"]) == PICKS             # every post was called once
        assert live_run["clients"] == ["social_writer"]
        spend = results["spend"]
        assert spend["ceiling_usd"] == 1.0
        assert spend["projected_usd"] == 0.0
        assert spend["actual_usd"] == 0.0
        assert spend["actual_usd"] <= spend["ceiling_usd"]
        assert spend["by_model_actual"][GO_MODEL] == 0.0

    def test_a_raised_ceiling_lets_an_over_default_projection_through(self, live_run):
        projection = {"by_model": {GO_MODEL: 1.25}, "total": 1.25, "calls": PICKS}
        with mock.patch.object(SMC, "project_spend", return_value=projection):
            results = live_run["run"](4000, extra=("--max-spend-usd", "2.0"))
        assert len(live_run["calls"]) == PICKS
        assert results["spend"]["ceiling_usd"] == pytest.approx(2.0)
        assert results["spend"]["projected_usd"] == pytest.approx(1.25)

    def test_dry_run_is_unchanged_and_makes_no_call(self, live_run):
        results = live_run["run"](4000, extra=("--dry-run",))
        assert live_run["calls"] == [] and live_run["clients"] == []
        assert results["dry_run"] is True and "spend" not in results
        assert results["prompt_pairs"]["new"]["base"]
