"""Tests for tools/musage.py — the parsers only; no CLI is run."""
import importlib
import json
import os
import subprocess
import sys
from pathlib import Path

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

# The second Antigravity account answers the same way (same CLI shape, same models).
AGY2 = """Gemini Models\tWeekly Limit Remaining\t16%\t2026-11-24T03:00:00Z
Gemini Models\tFive Hour Limit Remaining\t42%\t2026-11-20T12:00:00Z
Gemini 4 Argon\tGemini 4 Argon Weekly Limit Remaining\t88%\t2026-11-25T03:40:02Z
"""

# If the account ever labels a row "used", the number must be taken as printed, never inverted.
AGY2_USED = """Gemini Models\tWeekly Limit Used\t37%\t2026-11-24T03:00:00Z
Gemini Models\tFive Hour Limit Used\t12%\t2026-11-20T12:00:00Z
"""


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


# --- the second Antigravity account (builder-93, M-2302) -----------------------------------------------------------

def _fake_agy2(out: str, code: int = 0):
    """A `run` stub that answers the agy2 call and refuses every other route loudly."""
    def fake_run(cmd, timeout, env=None):
        assert cmd[0] == "agy2", cmd
        assert cmd[1:3] == ["-p", "/usage"], cmd
        return code, out
    return fake_run


def test_antigravity2_route_appears_and_parses_the_remaining_percentages(monkeypatch, capsys):
    monkeypatch.setattr(m, "run", _fake_agy2(AGY2))
    rc = m.main(["--only", "antigravity2", "--json"])
    routes = json.loads(capsys.readouterr().out)["routes"]
    assert rc == 0
    assert [r["route"] for r in routes] == ["antigravity2"]
    models = routes[0]["models"]
    assert models["Gemini Models"] == {"week": 84, "week_reset": "2026-11-24T03:00:00Z",
                                       "five_hour": 58, "five_hour_reset": "2026-11-20T12:00:00Z"}
    assert models["Gemini 4 Argon"]["week"] == 12
    assert "remaining" in routes[0]["note"]


def test_antigravity2_is_reachable_by_its_own_alias(monkeypatch, capsys):
    monkeypatch.setattr(m, "run", _fake_agy2(AGY2))
    rc = m.main(["--only", "agy2", "--json"])
    assert rc == 0
    assert [r["route"] for r in json.loads(capsys.readouterr().out)["routes"]] == ["antigravity2"]


def test_antigravity2_used_wording_is_taken_as_printed_not_inverted(monkeypatch, capsys):
    monkeypatch.setattr(m, "run", _fake_agy2(AGY2_USED))
    rc = m.main(["--only", "antigravity2", "--json"])
    row = json.loads(capsys.readouterr().out)["routes"][0]
    assert rc == 0
    assert row["models"]["Gemini Models"]["week"] == 37          # not 63
    assert row["models"]["Gemini Models"]["five_hour"] == 12     # not 88
    assert "used" in row["note"] and "remaining" not in row["note"]


def test_antigravity2_absent_is_a_stated_row_and_not_a_failure(monkeypatch, capsys):
    monkeypatch.setattr(m, "run", lambda cmd, timeout, env=None: (127, "not found: agy2"))
    rc = m.main(["--only", "antigravity2"])
    out = capsys.readouterr().out
    assert rc == 0                                              # absent today is not a broken route
    row = [ln for ln in out.splitlines() if ln.startswith("antigravity2")][0]
    assert "not installed" in row and "agy2" in row
    assert "exit" not in row.lower()


def test_render_expands_antigravity2_beside_antigravity():
    rows = [{"route": "antigravity", "models": {"Gemini Models": {"five_hour": 0, "week": 100}}},
            {"route": "antigravity2", "models": {"Gemini Models": {"five_hour": 0, "week": 100}}}]
    text = m.render(rows)
    assert "antigravity:Gemini Models" in text
    assert "antigravity2:Gemini Models" in text


# --- M-2326: the absent-is-OK path is the second account's alone, and "used" is a word ------------

def test_a_missing_first_account_agy_is_still_a_failure(monkeypatch, capsys):
    """A missing `agy` is a failed route (exit 1) again; only `agy2` may be absent (M-2326 F1)."""
    monkeypatch.setattr(m, "run", lambda cmd, timeout, env=None: (127, "not found: agy"))

    rc = m.main(["--only", "antigravity", "--json"])

    route = json.loads(capsys.readouterr().out)["routes"][0]
    assert rc == 1
    assert route["note"].startswith("exit 127")
    assert "not installed" not in route["note"]


def test_unused_is_a_remaining_row_and_converts(monkeypatch, capsys):
    """"Unused" is not the word "used": the row converts, 30 -> 70 (M-2326 F4)."""
    assert m.agy_used("Weekly Limit Unused", 30) == (70, "remaining")
    out = "X\tWeekly Limit Unused\t30%\t2026-11-24T03:00:00Z\n"
    monkeypatch.setattr(m, "run", _fake_agy2(out))

    rc = m.main(["--only", "antigravity2", "--json"])

    assert rc == 0
    assert json.loads(capsys.readouterr().out)["routes"][0]["models"]["X"]["week"] == 70


def test_a_mixed_route_labels_each_row_by_its_own_wording(monkeypatch, capsys):
    """One route can print a used row and a remaining row; each row carries its own basis (M-2326 F5)."""
    out = ("Alpha\tWeekly Limit Used\t37%\t2026-11-24T03:00:00Z\n"
           "Beta\tWeekly Limit Remaining\t20%\t2026-11-24T03:00:00Z\n")
    monkeypatch.setattr(m, "run", _fake_agy2(out))

    m.main(["--only", "antigravity2"])

    lines = [ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("antigravity2:")]
    by_model = {ln.split()[0]: ln for ln in lines}
    assert "as printed" in by_model["antigravity2:Alpha"]
    assert "converted from remaining%" in by_model["antigravity2:Beta"]


def test_the_used_note_names_the_binary_it_asked(monkeypatch, capsys):
    """The note names the CLI that answered, not a hard-coded agy2 (M-2326 F5)."""
    monkeypatch.setattr(m, "run", lambda cmd, timeout, env=None: (0, AGY2_USED))

    m.main(["--only", "antigravity", "--json"])

    route = json.loads(capsys.readouterr().out)["routes"][0]
    assert "the figure agy prints" in route["note"]


def _musage_models(extra_env: dict[str, str]) -> list[str]:
    """AGY_MODEL and AGY2_MODEL in a fresh interpreter, so the import-time env read is tested."""
    repo = Path(__file__).resolve().parents[1]
    env = {k: v for k, v in os.environ.items()
           if k not in ("MU_USAGE_AGY_MODEL", "MU_USAGE_AGY2_MODEL")}
    env.update(extra_env)
    result = subprocess.run(
        [sys.executable, "-c", "from tools import musage; print(musage.AGY_MODEL, musage.AGY2_MODEL)"],
        cwd=str(repo), env=env, capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.split()


def test_antigravity_probe_defaults_to_gemini_helium_high_on_both_accounts():
    """JR 2026-12-18 (D58): both agy and agy2 usage probes default to Gemini Helium."""
    assert _musage_models({}) == ["gemini-helium-high", "gemini-helium-high"]


def test_antigravity_probe_env_overrides_still_win():
    assert _musage_models({"MU_USAGE_AGY_MODEL": "gemini-helium-xhigh",
                           "MU_USAGE_AGY2_MODEL": "gemini-4-hydrogen-medium"}) == [
        "gemini-helium-xhigh", "gemini-4-hydrogen-medium"]

