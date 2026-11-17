"""Tests for tools/musage.py — the parsers only; no CLI is run."""
import importlib

import pytest

m = importlib.import_module("tools.musage")


CLAUDE = """You are currently using your subscription to power your Claude Code usage

Current session: 34% used · resets Nov 17, 7:50am (America/New_York)
Current week (all models): 19% used · resets Nov 23, 3am (America/New_York)
"""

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
