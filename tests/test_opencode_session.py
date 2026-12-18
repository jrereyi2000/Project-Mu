"""DeepSeek-specific tests for tools/opencode_session.sh (OPENCODE_DEEPSEEK_ROUTE_PLAN §2.3, U1).

The shared launch contract (refusals, route markers, session mint/reuse, headless run, route
line, secret hygiene) is parametrised over both launchers in
tests/test_session_launcher_contract.py. These cases pin OpenCode's own branches: the model
override, the free-tier unsessioned run, the session-only route line, and minting a session id
passed as `--session`.
"""

from __future__ import annotations

import re
from pathlib import Path

from tests.test_session_launcher_contract import (
    OPENCODE_LAUNCHER,
    SESSION_RE,
    _api_calls,
    _env,
    _parse,
    _run,
    bin_dir,
    checkout,
)


def test_honours_a_model_override(checkout: Path, bin_dir: Path, tmp_path: Path) -> None:
    env = _env(bin_dir, tmp_path, MU_OPENCODE_MODEL="other-provider/other-model")

    result = _run(OPENCODE_LAUNCHER.wrapper, checkout, env)

    assert result.returncode == 0, result.stderr
    values, _ = _parse(result.stdout)
    assert values["MU_OPENCODE_MODEL"] == "other-provider/other-model"


def test_run_refuses_a_minted_session_for_a_free_tier_model(
    checkout: Path, bin_dir: Path, tmp_path: Path
) -> None:
    """M-1207: `opencode/<model>-free` models are refused on a minted session ("Free usage limit
    reached") but answer a bare `run --model`, so the launcher must run those unsessioned."""
    env = _env(bin_dir, tmp_path, MU_OPENCODE_MODEL="opencode/glm-5.3-flash-free")

    result = _run(OPENCODE_LAUNCHER.wrapper, checkout, env, "--run", "/builder b1")

    assert result.returncode == 0, result.stderr
    _values, args = _parse(result.stdout)
    assert args == ["run", "--model", "opencode/glm-5.3-flash-free", "--format", "default",
                    "/builder b1"]
    assert "--session" not in args


def test_session_only_still_prints_the_route_line(
    checkout: Path, bin_dir: Path, tmp_path: Path
) -> None:
    result = _run(OPENCODE_LAUNCHER.wrapper, checkout, _env(bin_dir, tmp_path), "--session-only")

    assert result.returncode == 0, result.stderr
    assert "Project Mu DeepSeek route:" in result.stderr
    assert re.search(r"^session: ses_mu_\d{10}_\d{5}$", result.stdout, re.M)


def test_primary_auditor_route_markers_and_route_line(
    checkout: Path, bin_dir: Path, tmp_path: Path
) -> None:
    """D56: spawn_agent.sh reuses this launcher for kimi/qwen/minimax/glm53 with its own env."""
    env = _env(
        bin_dir,
        tmp_path,
        MU_AGENT_CLASS="kimi",
        MU_AGENT_MODEL="kimi-k3.1-pro",
        MU_OPENCODE_MODEL="opencode-go/kimi-k3.1-pro",
    )

    result = _run(OPENCODE_LAUNCHER.wrapper, checkout, env)

    assert result.returncode == 0, result.stderr
    values, _args = _parse(result.stdout)
    assert values["MU_AGENT_CLASS"] == "kimi"
    assert values["MU_AGENT_HARNESS"] == "opencode"
    assert values["MU_AGENT_MODEL"] == "kimi-k3.1-pro"
    assert values["MU_OPENCODE_MODEL"] == "opencode-go/kimi-k3.1-pro"
    session = values["MU_OPENCODE_SESSION"]
    assert re.match(SESSION_RE, session), session
    assert (
        f"Project Mu kimi route: opencode-go/kimi-k3.1-pro "
        f"(harness opencode, model kimi-k3.1-pro, session {session})"
    ) in result.stderr

    created = _run(OPENCODE_LAUNCHER.wrapper, checkout, env, "--session-only", "--title",
                   "Mu audit-kimi (kimi)")
    assert created.returncode == 0, created.stderr
    assert re.search(r"^session: ses_mu_\d{10}_\d{5}$", created.stdout, re.M)
    api = _api_calls(tmp_path)
    assert len(api) == 1 and api[0].startswith("api post /api/session ")
    assert '"id":"kimi-k3.1-pro"' in api[0]
    assert '"providerID":"opencode-go"' in api[0]


def test_mints_a_session_id_and_passes_it_as_session(
    checkout: Path, bin_dir: Path, tmp_path: Path
) -> None:
    result = _run(OPENCODE_LAUNCHER.wrapper, checkout, _env(bin_dir, tmp_path))

    assert result.returncode == 0, result.stderr
    values, args = _parse(result.stdout)
    session = values["MU_OPENCODE_SESSION"]
    assert SESSION_RE.match(session), session
    assert args[:2] == ["--session", session]
