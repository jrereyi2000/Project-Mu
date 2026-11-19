"""The live-run spend ceiling of tools/social_model_compare.py (JR, 2026-11-19: $1 a run).

No network, no database and no model call: psycopg, the week planner, the prompt builder and the writer call are
all fakes, so the only thing under test is that the guard reads the run's own projected cost before the first
call and that a run under the ceiling records actual against ceiling."""
import json

import pytest

from tools import social_model_compare as SMC

ACCOUNT_COLUMNS = ("agent_id", "archetype", "team_id", "persistent_memory", "handle", "display_name")
PICKS = 3
PRICED = "gemini-3.8-flash"          # in newsroom.social_writer.PRICES, so the projection is a real dollar figure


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
    """Everything a live run needs except the model call, which records itself and returns a cheap fake post."""
    psycopg = pytest.importorskip("psycopg")
    from newsroom import agent_memory
    from newsroom import personas
    from newsroom.tool_loop import go_transport

    picks = [{"kind": "REACTION", "agent_id": f"a{i}", "archetype": "DIE_HARD_FAN", "team_id": 1,
              "facts": {}, "subject": {"type": "game", "label": f"game {i}"}} for i in range(PICKS)]
    calls = []
    state = {"prompt": "", "cost": 0.1}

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
    # A priced id through the Go transport keeps the client out of the test; the price table is the tool's own.
    monkeypatch.setattr(go_transport, "is_go_model", lambda model: True)

    def fake_safe(writer, client, model, system, prompt):
        calls.append({"model": model, "chars": len(prompt)})
        return {"text": "post", "problems": [], "cost_usd": state["cost"],
                "usage": {"input": 10, "cached": 0, "output": 5, "thinking": 0}}

    monkeypatch.setattr(SMC, "_safe", fake_safe)

    def run(prompt_chars, extra=()):
        state["prompt"] = "x" * prompt_chars
        out = tmp_path / "compare.json"
        SMC.main(["--db", "host=localhost dbname=madden_2036 user=postgres", "--season", "2035", "--week", "9",
                  "--models", PRICED, "--prompts", "new", "--no-memory", "--out", str(out), *extra])
        return json.loads(out.read_text())

    return {"run": run, "calls": calls, "state": state}


class TestProjection:
    def test_the_projection_is_the_tools_own_pricing(self):
        prompt = [("system", "x" * 4000)] * PICKS
        priced = SMC.project_spend([PRICED], {"new": prompt})
        assert priced["calls"] == PICKS and priced["total"] > 0
        assert priced["by_model"][PRICED] == priced["total"]
        # a Go allowance or an unpriced model has no per-token price, so it projects nothing to spend
        assert SMC.project_spend(["glm-5.3-flash"], {"new": prompt})["total"] == 0.0

    def test_each_post_is_projected_as_a_call_plus_its_one_rewrite(self):
        one = SMC.projected_cost(PRICED, [("", "x" * 40_000)])
        usage = SMC.estimate_usage("", "x" * 40_000)
        first = SMC.new_writer.cost_usd(PRICED, usage)
        rewrite = SMC.new_writer.cost_usd(PRICED, {"input": usage["input"] + usage["output"] + SMC.REWRITE_TAIL_TOKENS,
                                                   "cached": 0, "output": usage["output"], "thinking": 0})
        assert one == pytest.approx(first + rewrite)


class TestSpendCeiling:
    def test_a_projected_cost_over_the_ceiling_refuses_before_any_call(self, live_run):
        """~$1.01 projected with the default $1.00 ceiling: no call, and the refusal names the cost."""
        prompt_chars = 900_000
        projected = SMC.projected_cost(PRICED, [("", "x" * prompt_chars)] * PICKS)
        assert 1.00 < projected < 1.02                     # the "$1.01" case, from the tool's own prices
        with pytest.raises(SystemExit) as exc:
            live_run["run"](prompt_chars)
        message = str(exc.value)
        assert f"${projected:.4f}" in message
        assert "--max-spend-usd $1.00" in message and "no model call was made" in message
        assert live_run["calls"] == []

    def test_a_run_under_the_ceiling_records_actual_and_ceiling(self, live_run):
        """~$0.99 projected under the $1.00 ceiling: the run happens and the result carries both figures."""
        prompt_chars = 880_000
        projected = SMC.projected_cost(PRICED, [("", "x" * prompt_chars)] * PICKS)
        assert 0.98 < projected < 1.00                     # the "$0.99" case
        results = live_run["run"](prompt_chars)
        assert len(live_run["calls"]) == PICKS             # every post was called once
        spend = results["spend"]
        assert spend["ceiling_usd"] == 1.0
        assert spend["projected_usd"] == pytest.approx(projected)
        assert spend["actual_usd"] == pytest.approx(round(PICKS * live_run["state"]["cost"], 6))
        assert spend["actual_usd"] <= spend["ceiling_usd"]
        assert spend["by_model_actual"][PRICED] == pytest.approx(spend["actual_usd"])

    def test_a_raised_ceiling_lets_the_same_run_through(self, live_run):
        prompt_chars = 900_000
        projected = SMC.projected_cost(PRICED, [("", "x" * prompt_chars)] * PICKS)
        results = live_run["run"](prompt_chars, extra=("--max-spend-usd", f"{projected + 0.5:.4f}"))
        assert len(live_run["calls"]) == PICKS
        assert results["spend"]["ceiling_usd"] == pytest.approx(projected + 0.5, abs=1e-4)
        assert results["spend"]["projected_usd"] == pytest.approx(projected)

    def test_dry_run_is_unchanged_and_makes_no_call(self, live_run):
        prompt_chars = 900_000
        results = live_run["run"](prompt_chars, extra=("--dry-run",))
        assert live_run["calls"] == []
        assert results["dry_run"] is True and "spend" not in results
        assert results["prompt_pairs"]["new"]["base"]
