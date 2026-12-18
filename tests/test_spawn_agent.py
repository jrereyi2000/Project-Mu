"""Tests for tools/spawn_agent.sh's DeepSeek launch types and hand-off guard (U1).

Offline and side-effect free: every call passes --dry-run and an explicit environment, and a `tmux`
stub on PATH records any attempt to open a window so a test fails loudly if one is made.
"""

from __future__ import annotations

import json
import re
import subprocess
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "tools" / "spawn_agent.sh"

TMUX_STUB = """#!/usr/bin/env bash
printf 'tmux %s\\n' "$*" >> "${MU_TMUX_MARKER:?}"
exit 1
"""


def write_usage(path: Path, five_hour: float, weekly: float, now: float | None = None) -> Path:
    """A status-line-shaped usage file, fresh against the real clock (M-0823 B-2).

    The `claude_account.py` chooser always runs on the real clock, so a fixture written for a fixed past `now`
    silently goes stale and changes the chosen account. Never hard-code a timestamp here.
    """
    now = int(time.time() if now is None else now)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "seen_at": now,
        "five_hour": {"used_percentage": five_hour, "resets_at": now + 3600},
        "seven_day": {"used_percentage": weekly, "resets_at": now + 86400},
    }), encoding="utf-8")
    return path


@pytest.fixture
def env(tmp_path: Path) -> dict[str, str]:
    """An explicit environment with nothing of JR's tmux, shell or live usage files in it.

    M-0823 B-1: the auto routes read `claude_account.py`'s two usage files. Without these overrides the tests
    read JR's live `data/usage/` files and fail whenever both accounts are over quota or unreadable, so the
    fixture owns both files, fresh and under the thresholds.
    """
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    tmux = bin_dir / "tmux"
    tmux.write_text(TMUX_STUB, encoding="utf-8")
    tmux.chmod(0o755)
    home = tmp_path / "home"
    home.mkdir()
    return {
        "PATH": f"{bin_dir}:/usr/local/bin:/usr/bin:/bin",
        "HOME": str(home),
        "LANG": "C.UTF-8",
        "MU_TMUX_SESSION": "mu-test",
        "MU_REPO": str(REPO_ROOT),
        "MU_TMUX_MARKER": str(tmp_path / "tmux-called"),
        "MU_USAGE_FILE": str(write_usage(tmp_path / "usage" / "primary.json", 10, 10)),
        "MU_USAGE_PERSONAL_FILE": str(write_usage(tmp_path / "usage" / "personal.json", 20, 20)),
    }


def _run(env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(SCRIPT), *args],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _assert_no_window(env: dict[str, str]) -> None:
    marker = Path(env["MU_TMUX_MARKER"])
    assert not marker.exists(), marker.read_text(encoding="utf-8") if marker.exists() else ""


def _real_tmux(env: dict[str, str], tmp_path: Path) -> str:
    """Point the script at a real tmux server on its own socket, so a window can be inspected."""
    sock = f"mu-spawn-test-{tmp_path.name}"
    wrapper = Path(env["PATH"].split(":")[0]) / "tmux"
    wrapper.write_text(f'#!/usr/bin/env bash\nexec /usr/bin/tmux -L {sock} "$@"\n', encoding="utf-8")
    wrapper.chmod(0o755)
    return sock


def test_deepseek_dry_run_creates_a_session_with_no_window(env: dict[str, str]) -> None:
    result = _run(env, "--dry-run", "b1", "deepseek", "/builder")

    assert result.returncode == 0, result.stderr
    assert "no_window=1" in result.stdout                       # JR 2026-11-12: no tmux window for DeepSeek
    assert "opencode_session.sh --session-only" in result.stdout
    assert "--run /builder" in result.stdout                    # started inside OpenCode, not in a window
    assert "claude-deepseek" not in result.stdout
    _assert_no_window(env)


def test_deepseek_plain_prompt_gets_the_label_prefix(env: dict[str, str]) -> None:
    result = _run(env, "--dry-run", "b1", "deepseek", "fix the flaky test")

    assert result.returncode == 0, result.stderr
    # The run line is printf %q-quoted, so spaces in the prompt come back as `\ `.
    unquoted = result.stdout.replace("\\ ", " ")
    assert "Your session label is b1. fix the flaky test" in unquoted
    assert "opencode_session.sh --session-only" in result.stdout
    assert "--run Your\\ session\\ label\\ is\\ b1.\\ fix\\ the\\ flaky\\ test" in result.stdout
    _assert_no_window(env)


def test_deepseek_start_opens_no_window_and_runs_the_session_in_opencode(
    env: dict[str, str], tmp_path: Path
) -> None:
    """The real path: create the session, then drive it with `opencode run` in the background."""
    calls = tmp_path / "calls.log"
    stub = tmp_path / "stub-bin" / "opencode"
    stub.parent.mkdir()
    stub.write_text(f'#!/usr/bin/env bash\nprintf "%s\\n" "$*" >> "{calls}"\nexit 0\n', encoding="utf-8")
    stub.chmod(0o755)
    env["MU_OPENCODE_BIN"] = str(stub)
    env["MU_ALLOW_DEEPSEEK_SPAWN"] = "1"
    env["MU_AGENT_LOG_DIR"] = str(tmp_path / "logs")

    result = _run(env, "b1", "deepseek", "/builder")

    assert result.returncode == 0, result.stderr
    started = re.search(r"session (ses_mu_\d{10}_\d{5})$", result.stdout, re.M)
    assert started, result.stdout
    assert f"log: {tmp_path / 'logs' / 'b1.log'}" in result.stdout
    for _ in range(50):                       # the run is backgrounded; wait for the stub to log it
        if calls.exists() and "run --session" in calls.read_text(encoding="utf-8"):
            break
        time.sleep(0.05)
    lines = calls.read_text(encoding="utf-8").splitlines()
    assert any(line.startswith("api post /api/session ") for line in lines), lines
    assert any(line == f"run --session {started.group(1)} --format default /builder" for line in lines), lines
    _assert_no_window(env)


def test_legacy_deepseek_claude_is_no_longer_a_route(env: dict[str, str]) -> None:
    """Q6 (2026-12-16): the expired deepseek-claude fallback route was dropped."""
    result = _run(env, "--dry-run", "b1", "deepseek-claude", "/builder")

    assert result.returncode == 2
    assert "unknown agent 'deepseek-claude'" in result.stderr
    _assert_no_window(env)


def test_guard_refuses_a_deepseek_marked_caller(env: dict[str, str]) -> None:
    env["MU_AGENT_CLASS"] = "deepseek"

    result = _run(env, "--dry-run", "b1", "deepseek", "/builder")

    assert result.returncode == 3
    assert "MU_ALLOW_DEEPSEEK_SPAWN=1" in result.stderr
    assert result.stdout == ""
    _assert_no_window(env)


def test_guard_allows_a_deepseek_caller_that_declares_the_rule(env: dict[str, str]) -> None:
    env["MU_AGENT_CLASS"] = "deepseek"
    env["MU_ALLOW_DEEPSEEK_SPAWN"] = "1"

    result = _run(env, "--dry-run", "b1", "deepseek", "/builder")

    assert result.returncode == 0, result.stderr
    assert "opencode_session.sh --session-only" in result.stdout
    _assert_no_window(env)


def test_guard_refuses_a_legacy_deepseek_endpoint_caller(env: dict[str, str]) -> None:
    env["ANTHROPIC_BASE_URL"] = "https://api.deepseek.com/anthropic"

    result = _run(env, "--dry-run", "b1", "deepseek", "/builder")

    assert result.returncode == 3
    assert "MU_ALLOW_DEEPSEEK_SPAWN=1" in result.stderr
    _assert_no_window(env)


def test_guard_refuses_a_legacy_deepseek_model_caller(env: dict[str, str]) -> None:
    env["ANTHROPIC_MODEL"] = "deepseek-flash"

    result = _run(env, "--dry-run", "b1", "deepseek", "/builder")

    assert result.returncode == 3
    _assert_no_window(env)


def test_a_claude_caller_may_spawn_a_deepseek_session(env: dict[str, str]) -> None:
    env["MU_AGENT_CLASS"] = "claude"

    result = _run(env, "--dry-run", "b1", "deepseek", "/builder")

    assert result.returncode == 0, result.stderr
    assert "opencode_session.sh --session-only" in result.stdout
    _assert_no_window(env)


def test_muse_dry_run_creates_a_session_with_no_window(env: dict[str, str]) -> None:
    result = _run(env, "--dry-run", "muse-lab", "muse", "/builder")

    assert result.returncode == 0, result.stderr
    assert "no_window=1" in result.stdout                       # JR 2026-11-12: no tmux window for Spark
    assert "muse_session.sh --session-only" in result.stdout
    assert "--run /builder" in result.stdout
    assert "opencode_session.sh" not in result.stdout
    _assert_no_window(env)


def test_muse_plain_prompt_gets_the_label_prefix(env: dict[str, str]) -> None:
    result = _run(env, "--dry-run", "muse-lab", "muse", "run the pilot")

    assert result.returncode == 0, result.stderr
    unquoted = result.stdout.replace("\\ ", " ")
    assert "Your session label is muse-lab. run the pilot" in unquoted
    assert "muse_session.sh --session-only" in result.stdout
    _assert_no_window(env)


def test_muse_needs_no_deepseek_spawn_flag(env: dict[str, str]) -> None:
    env["MU_AGENT_CLASS"] = "deepseek"

    result = _run(env, "--dry-run", "muse-lab", "muse", "/builder")

    assert result.returncode == 0, result.stderr
    assert "muse_session.sh --session-only" in result.stdout
    _assert_no_window(env)


def test_usage_lists_the_muse_type(env: dict[str, str]) -> None:
    result = _run(env)

    assert result.returncode == 1
    assert "<claude|opus|claude-personal|opus-personal|claude-auto|opus-auto|deepseek|deepseek-u|muse|codex|argon|hydrogen|neon|argon2|hydrogen2|neon2|kimi|qwen|minimax|glm53>" in result.stderr
    assert "|gemini|" not in result.stderr
    _assert_no_window(env)


def test_hydrogen_dry_run_launches_antigravity_with_the_route_marker(env: dict[str, str]) -> None:
    """JR 2026-12-18 (D58): the `hydrogen` route defaults to Gemini Helium (`gemini-helium-high`)."""
    result = _run(env, "--dry-run", "hydrogen-audit", "hydrogen", "/audit")

    assert result.returncode == 0, result.stderr
    assert "agy --model gemini-helium-high -i /audit" in result.stdout
    assert "MU_AGENT_CLASS=hydrogen" in result.stdout
    assert "MU_AGENT_MODEL=gemini-helium-high" in result.stdout
    _assert_no_window(env)


def test_hydrogen_model_override_sets_both_flag_and_marker(env: dict[str, str]) -> None:
    env["MU_HYDROGEN_MODEL"] = "gemini-4-hydrogen-xhigh"

    result = _run(env, "--dry-run", "hydrogen-audit", "hydrogen", "/audit")

    assert result.returncode == 0, result.stderr
    assert "agy --model gemini-4-hydrogen-xhigh" in result.stdout
    assert "MU_AGENT_MODEL=gemini-4-hydrogen-xhigh" in result.stdout
    _assert_no_window(env)


def test_hydrogen_needs_no_deepseek_spawn_flag(env: dict[str, str]) -> None:
    env["MU_AGENT_CLASS"] = "deepseek"

    result = _run(env, "--dry-run", "hydrogen-audit", "hydrogen", "/audit")

    assert result.returncode == 0, result.stderr
    assert "agy --model" in result.stdout
    _assert_no_window(env)


def test_argon_dry_run_launches_antigravity(env: dict[str, str]) -> None:
    result = _run(env, "--dry-run", "argon-audit", "argon", "/audit")

    assert result.returncode == 0, result.stderr
    assert "agy --model gemini-4-argon-medium -i /audit" in result.stdout
    _assert_no_window(env)


def test_hydrogen_plain_prompt_gets_the_label_prefix(env: dict[str, str]) -> None:
    result = _run(env, "--dry-run", "hydrogen-lab", "hydrogen", "read the spec")

    assert result.returncode == 0, result.stderr
    unquoted = result.stdout.replace("\\ ", " ")
    assert "Your session label is hydrogen-lab. read the spec" in unquoted
    _assert_no_window(env)


@pytest.mark.parametrize(("agent", "expected"), [
    ("opus", "claude-opus-5-5"),
    ("codex", "gpt-6.2-sol"),
    ("argon", "gemini-4-argon-medium"),
    ("hydrogen", "gemini-helium-high"),
    ("argon2", "gemini-4-argon-medium"),
    ("hydrogen2", "gemini-helium-high"),
])
def test_each_route_names_its_actor_for_the_switchboard(
    env: dict[str, str], agent: str, expected: str
) -> None:
    """JR 2026-11-12: every route exports MU_AGENT_MODEL, so features._actor records the model, not JR."""
    result = _run(env, "--dry-run", f"actor-{agent}", agent, "/x")

    assert result.returncode == 0, result.stderr
    assert f"MU_AGENT_MODEL={expected}" in result.stdout
    _assert_no_window(env)


def test_a_bare_route_records_unknown_rather_than_jr(env: dict[str, str]) -> None:
    result = _run(env, "--dry-run", "bare-claude", "claude", "/x")

    assert result.returncode == 0, result.stderr
    assert "MU_AGENT_MODEL=unknown" in result.stdout
    _assert_no_window(env)


def test_the_bare_gemini_route_is_retired(env: dict[str, str]) -> None:
    """JR 2026-12-16 (Q6): the bare gemini CLI route is removed; Antigravity gemini-4-* routes stay."""
    result = _run(env, "--dry-run", "gemini-cli", "gemini", "/x")

    assert result.returncode == 2
    assert "unknown agent" in result.stderr
    _assert_no_window(env)


def test_route_model_overrides_reach_the_export(env: dict[str, str]) -> None:
    env.update({"MU_CLAUDE_MODEL": "claude-fable-5-1", "MU_CODEX_MODEL": "gpt-6.2-sol-xhigh",
                "MU_OPUS_MODEL": "claude-opus-5-6"})

    assert "MU_AGENT_MODEL=claude-fable-5-1" in _run(env, "--dry-run", "o1", "claude", "/x").stdout
    assert "MU_AGENT_MODEL=gpt-6.2-sol-xhigh" in _run(env, "--dry-run", "o2", "codex", "/x").stdout
    opus = _run(env, "--dry-run", "o4", "opus", "/x").stdout
    assert "MU_AGENT_MODEL=claude-opus-5-6" in opus and "--model claude-opus-5-6" in opus
    _assert_no_window(env)


def test_the_opencode_wrappers_set_the_actor_themselves(env: dict[str, str]) -> None:
    deepseek = _run(env, "--dry-run", "wrap-ds", "deepseek", "/x").stdout
    assert "MU_AGENT_MODEL=" not in deepseek and "opencode_session.sh --session-only" in deepseek
    muse = _run(env, "--dry-run", "wrap-muse", "muse", "/x").stdout
    assert "MU_AGENT_MODEL=" not in muse and "muse_session.sh --session-only" in muse
    _assert_no_window(env)


@pytest.mark.parametrize("agent", ["claude", "opus", "claude-personal", "opus-personal",
                                   "claude-auto", "opus-auto", "codex", "argon",
                                   "hydrogen", "argon2", "hydrogen2"])
def test_only_codex_claude_and_agy_routes_get_a_window(env: dict[str, str], agent: str) -> None:
    """JR 2026-11-12: new windows are for codex, claude and agy; DeepSeek/Spark share the OpenCode one."""
    result = _run(env, "--dry-run", f"win-{agent}", agent, "/x")

    assert result.returncode == 0, result.stderr
    assert f"window=win-{agent}" in result.stdout
    assert "no_window" not in result.stdout
    _assert_no_window(env)


# --- the second Antigravity account: argon2 and hydrogen2 (builder-93, M-2302) ------------------

def test_argon2_dry_run_launches_agy2_and_exports_the_class(env: dict[str, str]) -> None:
    result = _run(env, "--dry-run", "argon2-audit", "argon2", "/audit")

    assert result.returncode == 0, result.stderr
    assert "agy2 --model gemini-4-argon-medium -i /audit" in result.stdout
    assert "MU_AGENT_CLASS=argon2" in result.stdout
    assert "MU_AGENT_MODEL=gemini-4-argon-medium" in result.stdout
    _assert_no_window(env)


def test_hydrogen2_dry_run_launches_agy2_and_exports_the_class(env: dict[str, str]) -> None:
    """JR 2026-12-18 (D58): `hydrogen2` on `agy2` also defaults to Gemini Helium."""
    result = _run(env, "--dry-run", "hydrogen2-audit", "hydrogen2", "/audit")

    assert result.returncode == 0, result.stderr
    assert "agy2 --model gemini-helium-high -i /audit" in result.stdout
    assert "MU_AGENT_CLASS=hydrogen2" in result.stdout
    assert "MU_AGENT_MODEL=gemini-helium-high" in result.stdout
    _assert_no_window(env)


def test_account_two_model_overrides_reach_both_flag_and_marker(env: dict[str, str]) -> None:
    env.update({"MU_ARGON2_MODEL": "gemini-4-argon-high",
                "MU_HYDROGEN2_MODEL": "gemini-4-hydrogen-xhigh",
                # the first account's overrides must not move the second account
                "MU_ARGON_MODEL": "gemini-4-argon-low",
                "MU_HYDROGEN_MODEL": "gemini-4-hydrogen-low"})

    argon2 = _run(env, "--dry-run", "a2", "argon2", "/x").stdout
    assert "agy2 --model gemini-4-argon-high" in argon2
    assert "MU_AGENT_CLASS=argon2" in argon2 and "MU_AGENT_MODEL=gemini-4-argon-high" in argon2
    hydrogen2 = _run(env, "--dry-run", "h2", "hydrogen2", "/x").stdout
    assert "agy2 --model gemini-4-hydrogen-xhigh" in hydrogen2
    assert "MU_AGENT_CLASS=hydrogen2" in hydrogen2 and "MU_AGENT_MODEL=gemini-4-hydrogen-xhigh" in hydrogen2
    # account one still follows its own pins
    assert "agy --model gemini-4-argon-low" in _run(env, "--dry-run", "a1", "argon", "/x").stdout
    _assert_no_window(env)


def test_argon2_needs_no_deepseek_spawn_flag(env: dict[str, str]) -> None:
    env["MU_AGENT_CLASS"] = "deepseek"

    result = _run(env, "--dry-run", "argon2-audit", "argon2", "/audit")

    assert result.returncode == 0, result.stderr
    assert "agy2 --model" in result.stdout
    _assert_no_window(env)


def test_argon2_without_the_binary_fails_with_one_plain_line(env: dict[str, str]) -> None:
    """agy2 is not on PATH yet (M-2302): the real spawn names it and opens no window."""
    result = _run(env, "argon2-audit", "argon2", "/audit")

    assert result.returncode != 0
    assert "agy2" in result.stderr
    assert len(result.stderr.strip().splitlines()) == 1
    assert "Traceback" not in result.stderr
    _assert_no_window(env)


def test_usage_lists_both_accounts(env: dict[str, str]) -> None:
    result = _run(env)

    assert result.returncode == 1
    assert "argon2|hydrogen2" in result.stderr
    _assert_no_window(env)



def test_claude_personal_dry_run_uses_the_secondary_wrapper(env: dict[str, str]) -> None:
    result = _run(env, "--dry-run", "personal-1", "claude-personal", "/builder")

    assert result.returncode == 0, result.stderr
    assert "claude_personal.sh /builder" in result.stdout
    assert "MU_AGENT_MODEL=unknown" in result.stdout
    assert "window=personal-1" in result.stdout
    _assert_no_window(env)


def test_opus_personal_keeps_the_opus_model(env: dict[str, str]) -> None:
    result = _run(env, "--dry-run", "personal-2", "opus-personal", "/audit")

    assert result.returncode == 0, result.stderr
    assert "claude_personal.sh --model claude-opus-5-5 --effort medium /audit" in result.stdout
    assert "MU_AGENT_MODEL=claude-opus-5-5" in result.stdout
    _assert_no_window(env)


def test_claude_personal_honours_the_command_override(env: dict[str, str], tmp_path: Path) -> None:
    fake = tmp_path / "bin" / "claude-personal"
    env["MU_CLAUDE_PERSONAL_CMD"] = str(fake)

    result = _run(env, "--dry-run", "personal-3", "claude-personal", "/x")

    assert result.returncode == 0, result.stderr
    assert str(fake) in result.stdout
    _assert_no_window(env)


def test_opus_auto_picks_personal_when_primary_is_over(env: dict[str, str], tmp_path: Path) -> None:
    primary = write_usage(tmp_path / "primary.json", 92, 20)
    personal = write_usage(tmp_path / "personal.json", 10, 20)
    env["MU_USAGE_FILE"] = str(primary)
    env["MU_USAGE_PERSONAL_FILE"] = str(personal)

    result = _run(env, "--dry-run", "auto-1", "opus-auto", "/builder")

    assert result.returncode == 0, result.stderr
    assert "claude_personal.sh --model claude-opus-5-5" in result.stdout
    _assert_no_window(env)


def test_opus_auto_picks_primary_when_it_has_more_room(env: dict[str, str], tmp_path: Path) -> None:
    primary = write_usage(tmp_path / "primary.json", 10, 20)
    personal = write_usage(tmp_path / "personal.json", 60, 20)
    env["MU_USAGE_FILE"] = str(primary)
    env["MU_USAGE_PERSONAL_FILE"] = str(personal)

    result = _run(env, "--dry-run", "auto-2", "opus-auto", "/builder")

    assert result.returncode == 0, result.stderr
    assert "env MU_AGENT_MODEL=claude-opus-5-5 claude --model" in result.stdout
    assert "claude_personal.sh" not in result.stdout
    _assert_no_window(env)


def test_the_auto_routes_need_no_live_usage_files(env: dict[str, str], tmp_path: Path) -> None:
    """M-0823 B-1: the fixture's own fresh files are enough; nothing in `data/usage/` is read."""
    for var in ("MU_USAGE_FILE", "MU_USAGE_PERSONAL_FILE"):
        assert str(tmp_path) in env[var], (var, env[var])
        assert "Project-Mu/data/usage" not in env[var]

    for agent in ("claude-auto", "opus-auto"):
        result = _run(env, "--dry-run", f"auto-fresh-{agent}", agent, "/builder")

        assert result.returncode == 0, result.stderr
        assert f"window=auto-fresh-{agent}" in result.stdout
    _assert_no_window(env)


def test_claude_auto_refuses_when_both_accounts_are_over(env: dict[str, str], tmp_path: Path) -> None:
    for name, pct in (("primary", 92), ("personal", 90)):
        write_usage(tmp_path / f"{name}.json", pct, 20)
    env["MU_USAGE_FILE"] = str(tmp_path / "primary.json")
    env["MU_USAGE_PERSONAL_FILE"] = str(tmp_path / "personal.json")

    result = _run(env, "--dry-run", "auto-3", "claude-auto", "/builder")

    assert result.returncode == 3
    assert "neither account" in result.stderr
    assert result.stdout == ""
    _assert_no_window(env)


def test_unknown_agent_exits_2(env: dict[str, str]) -> None:
    result = _run(env, "--dry-run", "b1", "bogus", "/builder")

    assert result.returncode == 2
    assert "unknown agent 'bogus'" in result.stderr
    _assert_no_window(env)


def test_bad_label_exits_2(env: dict[str, str]) -> None:
    result = _run(env, "--dry-run", "Bad_Label", "deepseek", "/builder")

    assert result.returncode == 2
    assert "kebab-case" in result.stderr
    _assert_no_window(env)


# --- the spawn guard's marker coverage (R3 F3) -------------------------------------------------


@pytest.mark.parametrize(("name", "value"), [
    ("MU_AGENT_MODEL", "deepseek-v4.1-flash"),
    ("MU_OPENCODE_MODEL", "opencode-go/deepseek-v4.1-flash"),
    ("MU_AGENT_CLASS", "DeepSeek"),
    ("MU_AGENT_CLASS", "  DeepSeek  "),
    ("OPENCODE", "1"),
    ("OPENCODE_SESSION_ID", "ses_mu_1794506156_15570"),
])
def test_guard_refuses_every_deepseek_route_marker(
    env: dict[str, str], name: str, value: str
) -> None:
    """R3 F3: the guard covered only MU_AGENT_CLASS=v deepseek, so other markers slipped through."""
    env[name] = value

    result = _run(env, "--dry-run", "b1", "deepseek", "/builder")

    assert result.returncode == 3, result.stdout
    assert "MU_ALLOW_DEEPSEEK_SPAWN=1" in result.stderr
    _assert_no_window(env)


def test_a_windowed_route_is_an_unknown_caller_to_the_guard(env: dict[str, str]) -> None:
    """The guard covers the DeepSeek types only; a claude/opus/codex/agy spawn stays allowed."""
    env.update({"MU_AGENT_CLASS": "deepseek", "OPENCODE": "1"})

    result = _run(env, "--dry-run", "child-opus", "opus", "/builder")

    assert result.returncode == 0, result.stderr
    _assert_no_window(env)


# --- a child must not inherit the caller's route markers (R3 F2) -------------------------------


ROUTE_MARKERS = (
    "MU_AGENT_CLASS", "MU_AGENT_HARNESS", "MU_AGENT_MODEL", "MU_OPENCODE_MODEL",
    "MU_OPENCODE_SESSION", "MU_ALLOW_DEEPSEEK_SPAWN", "MU_COORD_JR_TOKEN",
    "OPENCODE", "OPENCODE_SESSION_ID", "OPENCODE_TERMINAL",
)


def test_a_windowed_child_command_unsets_the_callers_route_markers(env: dict[str, str]) -> None:
    env.update({"MU_AGENT_CLASS": "deepseek", "MU_AGENT_HARNESS": "opencode",
                "MU_AGENT_MODEL": "deepseek-v4.1-flash",
                "MU_OPENCODE_MODEL": "opencode-go/deepseek-v4.1-flash",
                "MU_OPENCODE_SESSION": "ses_mu_PARENT_99999",
                "MU_ALLOW_DEEPSEEK_SPAWN": "1", "MU_COORD_JR_TOKEN": "jr-secret",
                "OPENCODE": "1",
                "OPENCODE_SESSION_ID": "ses_mu_PARENT_99999"})

    result = _run(env, "--dry-run", "child-opus", "opus", "/builder")

    assert result.returncode == 0, result.stderr
    runs = result.stdout.split("runs (in bash -lic): ", 1)[1]
    tokens = runs.replace("\\", "").split()
    unset = {tokens[i + 1] for i, token in enumerate(tokens) if token == "-u"}
    for var in ROUTE_MARKERS:
        assert var in unset, (var, runs)
    assert "MU_AGENT_MODEL=claude-opus-5-5" in runs       # the child's own route still sets its actor
    _assert_no_window(env)

    # The shared OpenCode path is scrubbed too (the session it creates must not resume the parent's).
    deepseek = _run(env, "--dry-run", "child-ds", "deepseek", "/builder")
    create = deepseek.stdout.split("create: ", 1)[1].splitlines()[0]
    tokens = create.replace("\\", "").split()
    unset = {tokens[i + 1] for i, token in enumerate(tokens) if token == "-u"}
    for var in ROUTE_MARKERS:
        assert var in unset, (var, create)
    _assert_no_window(env)


def test_a_deepseek_child_mints_its_own_session_not_the_parents(
    env: dict[str, str], tmp_path: Path
) -> None:
    stub = tmp_path / "stub-bin" / "opencode"
    stub.parent.mkdir()
    stub.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    stub.chmod(0o755)
    env.update({"MU_OPENCODE_BIN": str(stub), "MU_ALLOW_DEEPSEEK_SPAWN": "1",
                "MU_OPENCODE_SESSION": "ses_mu_PARENT_99999",
                "MU_AGENT_LOG_DIR": str(tmp_path / "logs")})

    result = _run(env, "child-ds", "deepseek", "/builder")

    assert result.returncode == 0, result.stderr
    match = re.search(r"^session: (ses_mu_\d+_\d+)$|session (ses_mu_\d+_\d+)$",
                      result.stdout, re.M)
    assert match, result.stdout
    assert (match.group(1) or match.group(2)) != "ses_mu_PARENT_99999"
    _assert_no_window(env)


@pytest.mark.skipif(not Path("/usr/bin/tmux").exists(), reason="needs a real tmux server")
def test_a_personal_caller_does_not_leak_its_config_dir(env: dict[str, str], tmp_path: Path) -> None:
    """M-0823 B-4: a personal-account caller's primary-route child must start on the primary account."""
    personal = tmp_path / "secondary"
    personal.mkdir()
    env.update({"CLAUDE_CONFIG_DIR": str(personal),
                "MU_CLAUDE_PERSONAL_CONFIG_DIR": str(personal)})

    result = _run(env, "--dry-run", "child-opus", "opus", "/builder")

    assert result.returncode == 0, result.stderr
    runs = result.stdout.split("runs (in bash -lic): ", 1)[1]
    tokens = runs.replace("\\", "").split()
    unset = {tokens[i + 1] for i, token in enumerate(tokens) if token == "-u"}
    assert "CLAUDE_CONFIG_DIR" in unset, runs

    # The personal route re-sets it inside claude_personal.sh, so scrubbing must not break it.
    personal_run = _run(env, "--dry-run", "personal-4", "opus-personal", "/audit")
    assert personal_run.returncode == 0, personal_run.stderr
    assert "claude_personal.sh --model claude-opus-5-5 --effort medium /audit" in personal_run.stdout
    _assert_no_window(env)


def test_a_primary_caller_keeps_a_custom_config_dir(env: dict[str, str], tmp_path: Path) -> None:
    """Only the secondary account's directory is scrubbed; a deliberate primary one survives."""
    env.update({"CLAUDE_CONFIG_DIR": str(tmp_path / "primary-config"),
                "MU_CLAUDE_PERSONAL_CONFIG_DIR": str(tmp_path / "secondary")})

    result = _run(env, "--dry-run", "child-opus", "opus", "/builder")

    assert result.returncode == 0, result.stderr
    assert "CLAUDE_CONFIG_DIR" not in result.stdout.split("runs (in bash -lic): ", 1)[1]
    _assert_no_window(env)


def test_a_spawned_window_does_not_inherit_the_callers_markers(
    env: dict[str, str], tmp_path: Path
) -> None:
    """The real path on an isolated tmux server: the child's own environment is inspected."""
    sock = _real_tmux(env, tmp_path)
    fake = Path(env["PATH"].split(":")[0]) / "claude"
    fake.write_text('#!/usr/bin/env bash\nenv > "${MU_CHILD_ENV:?}"\n', encoding="utf-8")
    fake.chmod(0o755)
    child_env = tmp_path / "child.env"
    env.update({
        "MU_CHILD_ENV": str(child_env),
        "MU_AGENT_CLASS": "deepseek", "MU_AGENT_HARNESS": "opencode",
        "MU_AGENT_MODEL": "deepseek-v4.1-flash",
        "MU_OPENCODE_MODEL": "opencode-go/deepseek-v4.1-flash",
        "MU_OPENCODE_SESSION": "ses_mu_PARENT_99999",
        "MU_ALLOW_DEEPSEEK_SPAWN": "1", "MU_COORD_JR_TOKEN": "jr-secret",
        "OPENCODE": "1",
        "OPENCODE_SESSION_ID": "ses_mu_PARENT_99999",
        "CLAUDE_CONFIG_DIR": str(tmp_path / "secondary"),
        "MU_CLAUDE_PERSONAL_CONFIG_DIR": str(tmp_path / "secondary"),
    })

    try:
        result = _run(env, "child-window", "opus", "/builder")
        assert result.returncode == 0, result.stderr + result.stdout
        deadline = time.monotonic() + 10
        while not child_env.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert child_env.exists(), "the spawned window never ran the agent"
        child = dict(
            line.split("=", 1) for line in child_env.read_text(encoding="utf-8").splitlines()
            if "=" in line
        )
        for var in ROUTE_MARKERS:
            if var == "MU_AGENT_MODEL":
                continue        # the route re-sets its own actor after the scrub
            assert var not in child, (var, child.get(var))
        assert child["MU_AGENT_MODEL"] == "claude-opus-5-5"
        assert "CLAUDE_CONFIG_DIR" not in child, child.get("CLAUDE_CONFIG_DIR")   # M-0823 B-4

        shown = subprocess.run(
            ["/usr/bin/tmux", "-L", sock, "show-environment", "-g"],
            capture_output=True, text=True, check=False,
        ).stdout
        global_env = {line.split("=", 1)[0].lstrip("-") for line in shown.splitlines() if "=" in line}
        for var in ROUTE_MARKERS + ("CLAUDE_CONFIG_DIR",):
            assert var not in global_env, (var, shown)
    finally:
        subprocess.run(["/usr/bin/tmux", "-L", sock, "kill-server"],
                       capture_output=True, text=True, check=False)


def test_neon_and_neon2_dry_run_launch_agy_and_agy2_with_route_markers(env: dict[str, str]) -> None:
    """JR 2026-11-28 (M-2796/M-2797): Neon is a first-class route on both agy and agy2."""
    neon = _run(env, "--dry-run", "neon-audit", "neon", "/audit")
    assert neon.returncode == 0, neon.stderr
    assert "agy --model gemini-4-neon-high -i /audit" in neon.stdout
    assert " MU_AGENT_CLASS=neon " in neon.stdout
    assert " MU_AGENT_MODEL=gemini-4-neon-high " in neon.stdout

    neon2 = _run(env, "--dry-run", "neon2-audit", "neon2", "/audit")
    assert neon2.returncode == 0, neon2.stderr
    assert "agy2 --model gemini-4-neon-high -i /audit" in neon2.stdout
    assert " MU_AGENT_CLASS=neon2 " in neon2.stdout
    assert " MU_AGENT_MODEL=gemini-4-neon-high " in neon2.stdout

    # Account-2 override with the `neon2` suffix strips `2` before `--model` so `agy2` gets the real model id.
    env_override = {**env, "MU_NEON_MODEL": "gemini-4-neon-medium", "MU_NEON2_MODEL": "gemini-4-neon2-xhigh"}
    n1_ov = _run(env_override, "--dry-run", "n1", "neon", "/x")
    assert "agy --model gemini-4-neon-medium" in n1_ov.stdout
    assert " MU_AGENT_CLASS=neon " in n1_ov.stdout and " MU_AGENT_MODEL=gemini-4-neon-medium " in n1_ov.stdout
    n2_ov = _run(env_override, "--dry-run", "n2", "neon2", "/x")
    assert "agy2 --model gemini-4-neon-xhigh" in n2_ov.stdout
    assert " MU_AGENT_CLASS=neon2 " in n2_ov.stdout and " MU_AGENT_MODEL=gemini-4-neon-xhigh " in n2_ov.stdout

    # Missing `agy2` fails cleanly with one plain line and opens no window.
    missing = _run(env, "neon2-audit", "neon2", "/audit")
    assert missing.returncode != 0
    assert "agy2" in missing.stderr
    assert len(missing.stderr.strip().splitlines()) == 1
    _assert_no_window(env)


# --- D56 primary-auditor routes on OpenCode Go ---------------------------------------------------

PRIMARY_ROUTES = [
    ("kimi", "kimi", "kimi-k3.1-pro", "opencode-go/kimi-k3.1-pro"),
    ("qwen", "qwen", "qwen4-max", "opencode-go/qwen4-max"),
    ("minimax", "minimax", "minimax-m4", "opencode-go/minimax-m4"),
    ("glm53", "glm53", "glm-5.3", "opencode-go/glm-5.3"),
]


@pytest.mark.parametrize(("agent", "cls", "model", "full"), PRIMARY_ROUTES)
def test_primary_auditor_routes_create_opencode_go_sessions_with_no_window(
    env: dict[str, str], agent: str, cls: str, model: str, full: str
) -> None:
    result = _run(env, "--dry-run", f"audit-{agent}", agent, "/audit")

    assert result.returncode == 0, result.stderr
    assert "no_window=1" in result.stdout
    assert "opencode_session.sh --session-only" in result.stdout
    assert "--run /audit" in result.stdout
    assert f"MU_AGENT_CLASS={cls}" in result.stdout
    assert f"MU_AGENT_MODEL={model}" in result.stdout
    assert f"MU_OPENCODE_MODEL={full}" in result.stdout
    assert f"title Mu\\ audit-{agent}\\ \\({agent}\\)" in result.stdout
    _assert_no_window(env)


@pytest.mark.parametrize(("agent", "cls", "model", "full"), PRIMARY_ROUTES)
def test_primary_auditor_plain_prompts_get_the_label_prefix(
    env: dict[str, str], agent: str, cls: str, model: str, full: str
) -> None:
    result = _run(env, "--dry-run", f"audit-{agent}", agent, "read the board")

    assert result.returncode == 0, result.stderr
    unquoted = result.stdout.replace("\\ ", " ")
    assert f"Your session label is audit-{agent}. read the board" in unquoted
    assert f"MU_AGENT_CLASS={cls}" in result.stdout
    _assert_no_window(env)


@pytest.mark.parametrize(("agent", "env_name", "bare", "full"), [
    ("kimi", "MU_KIMI_MODEL", "kimi-k3.1-pro-xhigh", "opencode-go/kimi-k3.1-pro-xhigh"),
    ("qwen", "MU_QWEN_MODEL", "qwen4-max-high", "opencode-go/qwen4-max-high"),
    ("minimax", "MU_MINIMAX_MODEL", "minimax-m4-max", "opencode-go/minimax-m4-max"),
    ("glm53", "MU_GLM53_MODEL", "glm-5.3-high", "opencode-go/glm-5.3-high"),
])
def test_primary_auditor_model_overrides_reach_the_route_env(
    env: dict[str, str], agent: str, env_name: str, bare: str, full: str
) -> None:
    env[env_name] = bare

    result = _run(env, "--dry-run", f"audit-{agent}", agent, "/audit")

    assert result.returncode == 0, result.stderr
    assert f"MU_AGENT_MODEL={bare}" in result.stdout
    assert f"MU_OPENCODE_MODEL={full}" in result.stdout
    _assert_no_window(env)


def test_a_primary_auditor_model_override_may_name_its_provider(
    env: dict[str, str]
) -> None:
    env["MU_KIMI_MODEL"] = "opencode-go/kimi-k3.1-pro"

    result = _run(env, "--dry-run", "audit-kimi", "kimi", "/audit")

    assert result.returncode == 0, result.stderr
    assert "MU_AGENT_MODEL=kimi-k3.1-pro" in result.stdout
    assert "MU_OPENCODE_MODEL=opencode-go/kimi-k3.1-pro" in result.stdout
    _assert_no_window(env)


@pytest.mark.parametrize(("agent", "cls", "model", "full"), PRIMARY_ROUTES)
def test_primary_auditor_may_spawn_a_fresh_deepseek_builder_without_the_guard_flag(
    env: dict[str, str], agent: str, cls: str, model: str, full: str
) -> None:
    """D56: a seeded Qwen/Kimi/MiniMax/GLM-5.3 auditor can launch a fresh DeepSeek builder."""
    env["MU_AGENT_CLASS"] = cls
    env["MU_AGENT_MODEL"] = model
    env["MU_OPENCODE_MODEL"] = full

    result = _run(env, "--dry-run", "builder-901", "deepseek", "/builder")

    assert result.returncode == 0, result.stderr
    assert "opencode_session.sh --session-only" in result.stdout
    assert "MU_ALLOW_DEEPSEEK_SPAWN=1" not in result.stderr
    _assert_no_window(env)


@pytest.mark.parametrize(("agent", "cls", "model", "full"), PRIMARY_ROUTES)
def test_primary_auditor_real_start_uses_route_env_and_no_window(
    env: dict[str, str], tmp_path: Path, agent: str, cls: str, model: str, full: str
) -> None:
    calls = tmp_path / "calls.log"
    stub = tmp_path / "stub-bin" / "opencode"
    stub.parent.mkdir()
    stub.write_text(f'#!/usr/bin/env bash\nprintf "%s\\n" "$*" >> "{calls}"\nexit 0\n', encoding="utf-8")
    stub.chmod(0o755)
    env["MU_OPENCODE_BIN"] = str(stub)
    env["MU_AGENT_LOG_DIR"] = str(tmp_path / "logs")

    result = _run(env, f"audit-{agent}", agent, "/audit")

    assert result.returncode == 0, result.stderr
    started = re.search(r"session (ses_mu_\d{10}_\d{5})$", result.stdout, re.M)
    assert started, result.stdout
    assert f"log: {tmp_path / 'logs' / f'audit-{agent}.log'}" in result.stdout
    for _ in range(50):
        if calls.exists() and "run " in calls.read_text(encoding="utf-8"):
            break
        time.sleep(0.05)
    lines = calls.read_text(encoding="utf-8").splitlines()
    create = next(line for line in lines if line.startswith("api post /api/session "))
    assert f'"id":"{model}"' in create
    assert '"providerID":"opencode-go"' in create
    pin = next(
        line for line in lines if line.startswith(f"api post /api/session/{started.group(1)}/model ")
    )
    assert f'"id":"{model}"' in pin
    assert '"providerID":"opencode-go"' in pin
    assert full == f"opencode-go/{model}"
    assert any(
        line == f"run --model {full} --session {started.group(1)} --format default /audit"
        for line in lines
    ), lines
    _assert_no_window(env)


@pytest.mark.parametrize(("agent", "cls", "model", "full"), PRIMARY_ROUTES)
def test_primary_auditor_spawn_fails_closed_when_model_pin_fails(
    env: dict[str, str], tmp_path: Path, agent: str, cls: str, model: str, full: str
) -> None:
    """M-6113 HIGH: if the session/model pin API fails, spawn exits 1 and launches no background run."""
    calls = tmp_path / "calls.log"
    stub = tmp_path / "stub-bin" / "opencode"
    stub.parent.mkdir()
    stub.write_text(
        f'#!/usr/bin/env bash\nprintf "%s\\n" "$*" >> "{calls}"\n'
        'if [ "${1:-}" = api ]; then exit 1; fi\nexit 0\n',
        encoding="utf-8",
    )
    stub.chmod(0o755)
    env["MU_OPENCODE_BIN"] = str(stub)
    env["MU_AGENT_LOG_DIR"] = str(tmp_path / "logs")

    result = _run(env, f"audit-{agent}", agent, "/audit")

    assert result.returncode == 1, result.stderr
    assert "could not create the" in result.stderr
    assert "started " not in result.stdout
    assert calls.exists(), "the launcher did not even try to pin the session"
    lines = calls.read_text(encoding="utf-8").splitlines()
    assert lines and all(line.startswith("api post /api/session") for line in lines), lines
    assert not (tmp_path / "logs" / f"audit-{agent}.log").exists()
    _assert_no_window(env)


def test_account_two_suffixed_hydrogen2_and_argon2_overrides_strip_suffix(env: dict[str, str]) -> None:
    """LOW-3 (audit-cp M-2812): suffixed `MU_HYDROGEN2_MODEL`/`MU_ARGON2_MODEL` strip `2` before `agy2 --model`."""
    env_override = {
        **env,
        "MU_HYDROGEN2_MODEL": "gemini-4-hydrogen2-high",
        "MU_ARGON2_MODEL": "gemini-4-argon2-medium",
    }
    h2 = _run(env_override, "--dry-run", "h2-strip", "hydrogen2", "/audit")
    assert h2.returncode == 0, h2.stderr
    assert "agy2 --model gemini-4-hydrogen-high -i /audit" in h2.stdout
    assert " MU_AGENT_CLASS=hydrogen2 " in h2.stdout
    assert " MU_AGENT_MODEL=gemini-4-hydrogen-high " in h2.stdout

    a2 = _run(env_override, "--dry-run", "a2-strip", "argon2", "/audit")
    assert a2.returncode == 0, a2.stderr
    assert "agy2 --model gemini-4-argon-medium -i /audit" in a2.stdout
    assert " MU_AGENT_CLASS=argon2 " in a2.stdout
    assert " MU_AGENT_MODEL=gemini-4-argon-medium " in a2.stdout
    _assert_no_window(env)


def test_account_two_suffixed_helium2_override_strips_suffix(env: dict[str, str]) -> None:
    """D58: an account-2 `gemini-helium2-*` override names the account; `agy2 --model` gets `gemini-helium-*`."""
    env_override = {**env, "MU_HYDROGEN2_MODEL": "gemini-helium2-xhigh"}
    h2 = _run(env_override, "--dry-run", "h2-helium-strip", "hydrogen2", "/audit")
    assert h2.returncode == 0, h2.stderr
    assert "agy2 --model gemini-helium-xhigh -i /audit" in h2.stdout
    assert " MU_AGENT_CLASS=hydrogen2 " in h2.stdout
    assert " MU_AGENT_MODEL=gemini-helium-xhigh " in h2.stdout
    _assert_no_window(env)
