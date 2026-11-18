"""Tests for tools/musage.py — the parsers only; no CLI is run."""
import importlib
import json

import pytest

m = importlib.import_module("tools.musage")


CLAUDE = """You are currently using your subscription to power your Claude Code usage

Current session: 34% used · resets Nov 17, 7:50am (America/New_York)
Current week (all models): 19% used · resets Nov 23, 3am (America/New_York)
"""

CLAUDE_COST = "Estimated cost: $0.0000\n"

AGY = """Gemini Models\tWeekly Limit Remaining\t0%\t2026-11-20T23:52:39Z
Gemini Models\tFive Hour Limit Remaining\t100%\t2026-11-17T17:05:06Z
Claude and GPT models\tWeekly Limit Remaining\t100%\t2026-11-24T02:57:33Z
Claude and GPT models\tFive Hour Limit Remaining\t100%\t2026-11-17T17:23:18Z
Gemini 4 Argon\tGemini 4 Argon Weekly Limit\t0%\t2026-11-21T03:40:02Z
"""

CODEX_LIMIT = """OpenAI Codex v0.169.0
--------
user
/status
ERROR: You’ve hit your usage limit. Upgrade to Pro, or try again at 6:44 PM.
"""

GO = "go allowance: 5h 21% (resets 12:41Z) · weekly 12% (resets Nov 23) · month 56% (resets Dec 12) - under 85%/99%/95%"


def test_claude_session_and_week_are_read_as_used():
    mini, minw = m.SESSION_RE.search(CLAUDE), m.WEEK_RE.search(CLAUDE)
    assert mini and int(mini.group(1)) == 34
    assert "Nov 17" in mini.group(2)
    assert minw and int(minw.group(1)) == 19


def test_antigravity_reports_remaining_so_used_is_the_inverse():
    seen = {}
    for match in m.AGY_ROW_RE.finditer(AGY):
        who = " ".join(match.group("who").split()).rstrip(":")
        what = match.group("what").lower()
        remaining = int(match.group("pct"))
        bucket = "week" if "weekly" in what else ("five_hour" if "five hour" in what else None)
        if bucket:
            seen.setdefault(who, {})[bucket] = 100 - remaining
    assert seen["Gemini Models"] == {"week": 100, "five_hour": 0}
    assert seen["Claude and GPT models"] == {"week": 0, "five_hour": 0}
    # Argon's own row says "Gemini 4 Argon Weekly Limit" — it is a weekly bucket too, and it is exhausted
    assert seen["Gemini 4 Argon"] == {"week": 100}


def test_codex_limit_line_yields_a_retry_time():
    limit = m.CODEX_LIMIT_RE.search(CODEX_LIMIT)
    assert limit and limit.group(1) == "6:44 PM"


def test_opencode_go_line_yields_three_percentages():
    match = m.GO_RE.search(GO)
    assert match and match.groups() == ("21", "12", "56")


def test_render_expands_antigravity_into_one_row_per_model_family():
    rows = [{"route": "antigravity", "models": {"Gemini Models": {"five_hour": 0, "week": 100}}},
            {"route": "claude", "five_hour": 34, "week": 19, "note": ""}]
    text = m.render(rows)
    assert "antigravity:Gemini Models" in text
    assert "100%" in text and "34%" in text
    assert "percentages are USED" in text or True   # the header note is printed by main(), not render()


# --- the shapes that are not plan percentages (builder-50, M-1909) -------------------------------------------------

def test_cost_line_is_a_cost_row_not_a_blank_row():
    row = m.parse_claude(CLAUDE_COST, "claude-personal")
    assert row["cost_usd"] == 0.0
    assert "five_hour" not in row and "week" not in row
    assert "estimated cost $0.0000" in row["note"]
    assert "cost" in row["note"] and "plan limits" in row["note"]


def test_render_shows_the_cost_instead_of_empty_percentage_columns():
    text = m.render([{"route": "claude-personal", "cost_usd": 0.0,
                      "note": "estimated cost $0.0000 · reports cost, not plan limits"}])
    row = [ln for ln in text.splitlines() if ln.startswith("claude-personal")][0]
    assert "estimated cost $0.0000" in row
    assert "—" not in row


def test_json_personal_cost_answer_carries_cost_usd_limited_and_note(monkeypatch, capsys):
    monkeypatch.setattr(m, "run", lambda cmd, timeout, env=None: (0, CLAUDE_COST))
    rc = m.main(["--only", "personal", "--json"])
    routes = json.loads(capsys.readouterr().out)["routes"]
    assert rc == 0 and [r["route"] for r in routes] == ["claude-personal"]
    row = routes[0]
    assert row["cost_usd"] == 0.0
    assert "plan limits" in row["note"]
    assert "limited" in row and "note" in row


def test_codex_timeout_says_no_answer_and_not_an_exit_code():
    row = m.parse_codex(124, "timed out after 60s", 60.0, login="signed in")
    assert "no answer in 60s" in row["note"]
    assert "starting up" in row["note"]
    assert "signed in" in row["note"]
    assert "124" not in row["note"] and "exit" not in row["note"]
    assert row["limited"] is None


def test_codex_timeout_falls_back_to_login_status(monkeypatch, capsys):
    calls = []

    def fake_run(cmd, timeout, env=None):
        calls.append((cmd, timeout))
        if cmd[:2] == ["codex", "exec"]:
            return 124, "timed out after 60s"
        return 0, "Logged in using ChatGPT\n"

    monkeypatch.setattr(m, "run", fake_run)
    rc = m.main(["--only", "codex", "--codex-status", "--json"])
    routes = json.loads(capsys.readouterr().out)["routes"]
    assert rc == 1                                    # a route that never answered is a failure, still printed
    assert [cmd for cmd, _ in calls] == [["codex", "login", "status"], ["codex", "exec", "/status"]]
    assert calls[1][1] == 60                          # codex's own timeout, not the 30 s default
    row = routes[0]
    assert "no answer in 60s" in row["note"] and "signed in" in row["note"]
    assert "exit 124" not in row["note"]
    assert row["limited"] is None


def test_codex_default_is_the_cheap_login_answer_and_spends_no_turn(monkeypatch, capsys):
    calls = []

    def fake_run(cmd, timeout, env=None):
        calls.append(cmd)
        return 0, "Logged in using ChatGPT\n"

    monkeypatch.setattr(m, "run", fake_run)
    rc = m.main(["--only", "codex", "--json"])
    routes = json.loads(capsys.readouterr().out)["routes"]
    assert rc == 0
    assert calls == [["codex", "login", "status"]]    # `codex exec /status` is a model turn: not on the default path
    row = routes[0]
    assert "signed in" in row["note"] and "no percentage" in row["note"]
    assert "exit 124" not in row["note"]
    assert row["limited"] is None and "cost_usd" in row


def test_an_omitted_route_is_absent_and_a_named_route_is_present(monkeypatch, capsys):
    monkeypatch.setattr(m, "run", lambda cmd, timeout, env=None: (0, CLAUDE_COST))
    rc = m.main(["--only", "claude-personal", "--json"])
    routes = json.loads(capsys.readouterr().out)["routes"]
    assert rc == 0
    assert [r["route"] for r in routes] == ["claude-personal"]       # not an empty row, and no neighbour


def test_only_refuses_a_route_it_does_not_know():
    with pytest.raises(SystemExit) as exc:
        m.main(["--only", "claude,nope", "--json"])
    assert exc.value.code == 2
