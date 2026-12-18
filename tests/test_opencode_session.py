"""DeepSeek-specific tests for tools/opencode_session.sh (OPENCODE_DEEPSEEK_ROUTE_PLAN §2.3, U1).

The shared launch contract (refusals, route markers, session mint/reuse, headless run, route
line, secret hygiene) is parametrised over both launchers in
tests/test_session_launcher_contract.py. These cases pin OpenCode's own branches: the model
override, the free-tier unsessioned run, the session-only route line, and minting a session id
passed as `--session`.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from tests.test_session_launcher_contract import (
    OPENCODE_LAUNCHER,
    REPO_ROOT,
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
    created_match = re.search(r"^session: (ses_mu_\d{10}_\d{5})$", created.stdout, re.M)
    assert created_match, created.stdout
    created_session = created_match.group(1)
    api = _api_calls(tmp_path)
    assert len(api) == 4 and api[0].startswith("api post /api/session ")
    assert '"id":"kimi-k3.1-pro"' in api[0]
    assert '"providerID":"opencode-go"' in api[0]
    assert json.loads(api[0].split("--data ", 1)[1])["id"] == session
    assert api[1].startswith(f"api post /api/session/{session}/model ")
    assert api[2].startswith("api post /api/session ")
    assert json.loads(api[2].split("--data ", 1)[1])["title"] == "Mu audit-kimi (kimi)"
    assert json.loads(api[2].split("--data ", 1)[1])["id"] == created_session
    assert api[3].startswith(f"api post /api/session/{created_session}/model ")


def test_mints_a_session_id_and_passes_it_as_session(
    checkout: Path, bin_dir: Path, tmp_path: Path
) -> None:
    result = _run(OPENCODE_LAUNCHER.wrapper, checkout, _env(bin_dir, tmp_path))

    assert result.returncode == 0, result.stderr
    values, args = _parse(result.stdout)
    session = values["MU_OPENCODE_SESSION"]
    assert SESSION_RE.match(session), session
    assert args[:2] == ["--session", session]


NON_DEEPSEEK_ROUTES = [
    ("kimi", "kimi-k3.1-pro", "opencode-go/kimi-k3.1-pro", "opencode-go", "kimi-k3.1-pro"),
    ("qwen", "qwen4-max", "opencode-go/qwen4-max", "opencode-go", "qwen4-max"),
    ("minimax", "minimax-m4", "opencode-go/minimax-m4", "opencode-go", "minimax-m4"),
    ("glm53", "glm-5.3", "opencode-go/glm-5.3", "opencode-go", "glm-5.3"),
    (
        "deepseek-u",
        "deepseek-v4-1-flash-uncensored",
        "venice/deepseek-v4-1-flash-uncensored",
        "venice",
        "deepseek-v4-1-flash-uncensored",
    ),
]


@pytest.mark.parametrize(("cls", "model", "full", "_provider", "_model_id"), NON_DEEPSEEK_ROUTES)
def test_non_deepseek_direct_launch_pins_the_session_model(
    checkout: Path,
    bin_dir: Path,
    tmp_path: Path,
    cls: str,
    model: str,
    full: str,
    _provider: str,
    _model_id: str,
) -> None:
    """M-6113 HIGH: a direct launch must pin the session model, not fall back to the DeepSeek TUI pin."""
    env = _env(
        bin_dir,
        tmp_path,
        MU_AGENT_CLASS=cls,
        MU_AGENT_MODEL=model,
        MU_OPENCODE_MODEL=full,
    )

    result = _run(OPENCODE_LAUNCHER.wrapper, checkout, env)

    assert result.returncode == 0, result.stderr
    values, args = _parse(result.stdout)
    session = values["MU_OPENCODE_SESSION"]
    api = _api_calls(tmp_path)
    assert len(api) == 2, api
    assert api[0].startswith("api post /api/session ")
    create = json.loads(api[0].split("--data ", 1)[1])
    assert create["id"] == session
    assert create["model"] == {"id": model, "providerID": full.split("/", 1)[0]}
    assert api[1].startswith(f"api post /api/session/{session}/model ")
    assert json.loads(api[1].split("--data ", 1)[1])["model"] == {
        "id": model,
        "providerID": full.split("/", 1)[0],
    }
    assert args[:2] == ["--session", session]


@pytest.mark.parametrize(("cls", "model", "full", "_provider", "_model_id"), NON_DEEPSEEK_ROUTES)
def test_non_deepseek_resume_re_pins_the_session_model(
    checkout: Path,
    bin_dir: Path,
    tmp_path: Path,
    cls: str,
    model: str,
    full: str,
    _provider: str,
    _model_id: str,
) -> None:
    """M-6113 HIGH: resuming an existing session must re-pin its model, not keep an old/DeepSeek pin."""
    session = "ses_mu_1700000000_04242"
    env = _env(
        bin_dir,
        tmp_path,
        MU_OPENCODE_SESSION=session,
        MU_AGENT_CLASS=cls,
        MU_AGENT_MODEL=model,
        MU_OPENCODE_MODEL=full,
    )

    result = _run(OPENCODE_LAUNCHER.wrapper, checkout, env)

    assert result.returncode == 0, result.stderr
    _values, args = _parse(result.stdout)
    api = _api_calls(tmp_path)
    assert len(api) == 2, api
    assert api[0].startswith("api post /api/session ")
    assert json.loads(api[0].split("--data ", 1)[1])["id"] == session
    assert api[1].startswith(f"api post /api/session/{session}/model ")
    assert json.loads(api[1].split("--data ", 1)[1])["model"] == {
        "id": model,
        "providerID": full.split("/", 1)[0],
    }
    assert args[:2] == ["--session", session]


@pytest.mark.parametrize(("cls", "model", "full", "_provider", "_model_id"), NON_DEEPSEEK_ROUTES)
@pytest.mark.parametrize(
    "extra_args",
    [(), ("--session-only", "--title", "Mu audit-kimi (kimi)"), ("--run", "/audit")],
    ids=["direct", "session-only", "run"],
)
def test_non_deepseek_pin_failure_exits_3_without_launching(
    checkout: Path,
    bin_dir: Path,
    tmp_path: Path,
    cls: str,
    model: str,
    full: str,
    _provider: str,
    _model_id: str,
    extra_args: tuple[str, ...],
) -> None:
    """M-6113 HIGH: API failure must fail closed (exit 3), never fall back to DeepSeek."""
    env = _env(
        bin_dir,
        tmp_path,
        STUB_API_FAIL="1",
        MU_AGENT_CLASS=cls,
        MU_AGENT_MODEL=model,
        MU_OPENCODE_MODEL=full,
    )

    result = _run(OPENCODE_LAUNCHER.wrapper, checkout, env, *extra_args)

    assert result.returncode == 3, result.stderr
    assert "could not pin" in result.stderr
    assert "session: " not in result.stdout
    _values, args = _parse(result.stdout)
    assert args == []


@pytest.mark.parametrize(("cls", "model", "full", "_provider", "_model_id"), NON_DEEPSEEK_ROUTES[:4])
def test_non_deepseek_run_pins_and_passes_the_model(
    checkout: Path,
    bin_dir: Path,
    tmp_path: Path,
    cls: str,
    model: str,
    full: str,
    _provider: str,
    _model_id: str,
) -> None:
    """M-6113 HIGH: headless `--run` for a non-DeepSeek route pins and passes --model alongside --session."""
    env = _env(
        bin_dir,
        tmp_path,
        MU_AGENT_CLASS=cls,
        MU_AGENT_MODEL=model,
        MU_OPENCODE_MODEL=full,
    )

    result = _run(OPENCODE_LAUNCHER.wrapper, checkout, env, "--run", "/audit")

    assert result.returncode == 0, result.stderr
    values, args = _parse(result.stdout)
    session = values["MU_OPENCODE_SESSION"]
    api = _api_calls(tmp_path)
    assert len(api) == 2, api
    assert api[0].startswith("api post /api/session ")
    assert api[1].startswith(f"api post /api/session/{session}/model ")
    assert args == [
        "run",
        "--model",
        full,
        "--session",
        session,
        "--format",
        "default",
        "/audit",
    ]


def test_venice_deepseek_u_direct_launch_pins_its_venice_model(
    checkout: Path, bin_dir: Path, tmp_path: Path
) -> None:
    """M-6113 HIGH: deepseek-u through venice_session.sh must pin its own model, not DeepSeek's."""
    wrapper = REPO_ROOT / "tools" / "venice_session.sh"

    result = _run(wrapper, checkout, _env(bin_dir, tmp_path))

    assert result.returncode == 0, result.stderr
    values, args = _parse(result.stdout)
    session = values["MU_OPENCODE_SESSION"]
    api = _api_calls(tmp_path)
    assert len(api) == 2, api
    assert api[0].startswith("api post /api/session ")
    assert json.loads(api[0].split("--data ", 1)[1])["model"] == {
        "id": "deepseek-v4-1-flash-uncensored",
        "providerID": "venice",
    }
    assert api[1].startswith(f"api post /api/session/{session}/model ")
    assert args[:2] == ["--session", session]
