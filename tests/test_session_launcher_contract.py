"""Shared launch-contract tests for tools/muse_session.sh and tools/opencode_session.sh.

The two launchers share one contract: refuse to start outside a git checkout or a checkout
without the project OpenCode config, export the route markers and default model, mint or reuse a
session, share a headless `--run` invocation and remaining-argument pass-through, print the route
line, never print a secret, and scrub MU_COORD_JR_TOKEN. Each script's expected values (route
markers, route-line wording, session-only API calls, forbidden secret strings, model-pin
behaviour) are explicit data in a LauncherSpec, so shared cases run against both wrappers without
forcing identical assertions where the scripts differ.

Offline only: the wrapper is run against a throwaway git checkout and a stub `opencode`
(MU_OPENCODE_BIN), so nothing starts a real OpenCode session and no network is touched.
"""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]

STUB = """#!/usr/bin/env bash
if [ "${1:-}" = "api" ]; then
  if [ "${STUB_API_FAIL:-}" = "1" ]; then exit 1; fi
  if [ -n "${STUB_API_LOG:-}" ]; then printf '%s\\n' "$*" >> "$STUB_API_LOG"; fi
  exit 0
fi
for arg in "$@"; do printf 'ARG=%s\\n' "$arg"; done
printf 'MU_AGENT_CLASS=%s\\n' "${MU_AGENT_CLASS:-}"
printf 'MU_AGENT_HARNESS=%s\\n' "${MU_AGENT_HARNESS:-}"
printf 'MU_AGENT_MODEL=%s\\n' "${MU_AGENT_MODEL:-}"
printf 'MU_MUSE_MODEL=%s\\n' "${MU_MUSE_MODEL:-}"
printf 'MU_OPENCODE_MODEL=%s\\n' "${MU_OPENCODE_MODEL:-}"
printf 'MU_OPENCODE_SESSION=%s\\n' "${MU_OPENCODE_SESSION:-}"
printf 'MU_COORD_JR_TOKEN=%s\\n' "${MU_COORD_JR_TOKEN:-}"
"""

MUSE_DEFAULT_MODEL = "opencode-go/muse-spark-1.3-contributor"
MUSE_EMBER_MODEL = "opencode/muse-ember-1.0"
OPENCODE_DEFAULT_MODEL = "opencode-go/deepseek-v4.1-flash"
SESSION_RE = re.compile(r"^ses_mu_\d{10}_\d{5}$")


@dataclass(frozen=True)
class LauncherSpec:
    id: str
    wrapper: Path
    default_model: str
    agent_model: str
    route_markers: dict[str, str]
    route_line: str
    forbidden_secrets: tuple[str, ...]
    session_only_title: str
    session_only_api_calls: int
    session_only_pin_model_id: str | None
    run_prompt: str
    api_calls_on_run: int
    pins_on_resume: bool

    def expected_route_line(self, session: str) -> str:
        return self.route_line.format(
            default_model=self.default_model,
            agent_model=self.agent_model,
            session=session,
        )


MUSE_LAUNCHER = LauncherSpec(
    id="muse",
    wrapper=REPO_ROOT / "tools" / "muse_session.sh",
    default_model=MUSE_DEFAULT_MODEL,
    agent_model="muse-spark-1.3-contributor",
    route_markers={
        "MU_AGENT_CLASS": "muse",
        "MU_AGENT_HARNESS": "opencode",
        "MU_AGENT_MODEL": "muse-spark-1.3-contributor",
        "MU_MUSE_MODEL": MUSE_DEFAULT_MODEL,
        "MU_OPENCODE_MODEL": MUSE_DEFAULT_MODEL,
    },
    route_line=(
        "Project Mu Muse route: {default_model} "
        "(harness opencode, model {agent_model}, session {session})"
    ),
    forbidden_secrets=("AUTH_TOKEN", "API_KEY"),
    session_only_title="Mu muse-1 (muse)",
    session_only_api_calls=2,
    session_only_pin_model_id="muse-spark-1.3-contributor",
    run_prompt="/builder muse-1",
    api_calls_on_run=2,
    pins_on_resume=True,
)

OPENCODE_LAUNCHER = LauncherSpec(
    id="opencode",
    wrapper=REPO_ROOT / "tools" / "opencode_session.sh",
    default_model=OPENCODE_DEFAULT_MODEL,
    agent_model="deepseek-v4.1-flash",
    route_markers={
        "MU_AGENT_CLASS": "deepseek",
        "MU_AGENT_HARNESS": "opencode",
        "MU_AGENT_MODEL": "deepseek-v4.1-flash",
        "MU_OPENCODE_MODEL": OPENCODE_DEFAULT_MODEL,
    },
    route_line="Project Mu DeepSeek route: {default_model} (harness opencode, session {session})",
    forbidden_secrets=("AUTH_TOKEN", "DEEPSEEK_API_KEY", "api.deepseek.com"),
    session_only_title="Mu builder-12 (deepseek)",
    session_only_api_calls=1,
    session_only_pin_model_id=None,
    run_prompt="/builder b1",
    api_calls_on_run=0,
    pins_on_resume=False,
)


@pytest.fixture
def bin_dir(tmp_path: Path) -> Path:
    """A PATH directory holding a stub `opencode` that reports its environment and argv."""
    directory = tmp_path / "bin"
    directory.mkdir()
    stub = directory / "opencode"
    stub.write_text(STUB, encoding="utf-8")
    stub.chmod(0o755)
    return directory


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    """A temporary git checkout carrying a project OpenCode config."""
    repo = tmp_path / "repo"
    (repo / ".opencode").mkdir(parents=True)
    (repo / ".opencode" / "opencode.json").write_text('{"model": "x"}\n', encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    return repo


def _env(bin_dir: Path, tmp_path: Path, **overrides: str) -> dict[str, str]:
    """A minimal explicit environment, so the caller's own MU_* / ANTHROPIC_* never leak in."""
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    env = {
        "PATH": f"{bin_dir}:/usr/local/bin:/usr/bin:/bin",
        "HOME": str(home),
        "LANG": "C.UTF-8",
        "MU_OPENCODE_BIN": str(bin_dir / "opencode"),
        "STUB_API_LOG": str(tmp_path / "api.log"),
    }
    env.update(overrides)
    return env


def _run(wrapper: Path, cwd: Path, env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(wrapper), *args],
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _parse(stdout: str) -> tuple[dict[str, str], list[str]]:
    values: dict[str, str] = {}
    args: list[str] = []
    for line in stdout.splitlines():
        if line.startswith("ARG="):
            args.append(line[len("ARG=") :])
        elif "=" in line:
            key, _, value = line.partition("=")
            values[key] = value
    return values, args


def _api_calls(tmp_path: Path) -> list[str]:
    """The stub's record of every `opencode api ...` call the wrapper made."""
    log = tmp_path / "api.log"
    if not log.exists():
        return []
    return [line for line in log.read_text(encoding="utf-8").splitlines() if line]


@pytest.fixture(params=[MUSE_LAUNCHER, OPENCODE_LAUNCHER], ids=lambda spec: spec.id)
def launcher(request: pytest.FixtureRequest) -> LauncherSpec:
    return request.param


def test_refuses_outside_a_git_checkout(
    launcher: LauncherSpec, tmp_path: Path, bin_dir: Path
) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()

    result = _run(launcher.wrapper, plain, _env(bin_dir, tmp_path))

    assert result.returncode == 2
    assert result.stdout == ""
    assert result.stderr.count("\n") == 1
    assert "not inside a git checkout" in result.stderr


def test_refuses_a_checkout_without_the_opencode_config(
    launcher: LauncherSpec, tmp_path: Path, bin_dir: Path
) -> None:
    repo = tmp_path / "bare-repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)

    result = _run(launcher.wrapper, repo, _env(bin_dir, tmp_path))

    assert result.returncode == 2
    assert result.stdout == ""
    assert result.stderr.count("\n") == 1
    assert ".opencode/opencode.json" in result.stderr


def test_exports_the_route_markers_and_the_default_model(
    launcher: LauncherSpec, checkout: Path, bin_dir: Path, tmp_path: Path
) -> None:
    result = _run(launcher.wrapper, checkout, _env(bin_dir, tmp_path))

    assert result.returncode == 0, result.stderr
    values, _ = _parse(result.stdout)
    for key, expected in launcher.route_markers.items():
        assert values[key] == expected


def test_session_only_creates_the_session_and_prints_the_id(
    launcher: LauncherSpec, checkout: Path, bin_dir: Path, tmp_path: Path
) -> None:
    """JR 2026-11-12: a spawned session belongs to the shared OpenCode window, so the launcher
    creates the session (title from the spawn label) and prints the id instead of opening a TUI;
    Muse also pins its model on the session."""
    result = _run(
        launcher.wrapper,
        checkout,
        _env(bin_dir, tmp_path),
        "--session-only",
        "--title",
        launcher.session_only_title,
    )

    assert result.returncode == 0, result.stderr
    session = re.search(r"^session: (ses_mu_\d{10}_\d{5})$", result.stdout, re.M)
    assert session, result.stdout
    _, args = _parse(result.stdout)
    assert "--session" not in args                     # no TUI exec
    assert "--session" not in result.stdout
    api = _api_calls(tmp_path)
    assert len(api) == launcher.session_only_api_calls, api
    create = api[0]
    assert create.startswith("api post /api/session ")
    payload = json.loads(create.split("--data ", 1)[1])
    assert payload["title"] == launcher.session_only_title
    assert payload["id"] == session.group(1)
    if launcher.session_only_pin_model_id is not None:
        assert (
            json.loads(api[1].split("--data ", 1)[1])["model"]["id"]
            == launcher.session_only_pin_model_id
        )


def test_run_starts_the_session_headlessly(
    launcher: LauncherSpec, checkout: Path, bin_dir: Path, tmp_path: Path
) -> None:
    """JR 2026-11-12: a spawned session runs inside OpenCode via `opencode run`."""
    result = _run(
        launcher.wrapper, checkout, _env(bin_dir, tmp_path), "--run", launcher.run_prompt
    )

    assert result.returncode == 0, result.stderr
    values, args = _parse(result.stdout)
    session = values["MU_OPENCODE_SESSION"]
    assert args == ["run", "--session", session, "--format", "default", launcher.run_prompt]
    assert len(_api_calls(tmp_path)) == launcher.api_calls_on_run


def test_reuses_a_given_session_instead_of_minting_one(
    launcher: LauncherSpec, checkout: Path, bin_dir: Path, tmp_path: Path
) -> None:
    env = _env(bin_dir, tmp_path, MU_OPENCODE_SESSION="ses_mu_1700000000_04242")

    result = _run(launcher.wrapper, checkout, env)

    assert result.returncode == 0, result.stderr
    values, args = _parse(result.stdout)
    api = _api_calls(tmp_path)
    assert values["MU_OPENCODE_SESSION"] == "ses_mu_1700000000_04242"
    assert args == ["--session", "ses_mu_1700000000_04242"]
    if launcher.pins_on_resume:
        # A create on an existing id leaves that session's model alone, so the model is re-pinned.
        assert any(
            call.startswith("api post /api/session/ses_mu_1700000000_04242/model ") for call in api
        )


def test_passes_the_remaining_arguments_through_unchanged(
    launcher: LauncherSpec, checkout: Path, bin_dir: Path, tmp_path: Path
) -> None:
    result = _run(
        launcher.wrapper, checkout, _env(bin_dir, tmp_path), "--prompt", "/builder", "--extra=1"
    )

    assert result.returncode == 0, result.stderr
    values, args = _parse(result.stdout)
    session = values["MU_OPENCODE_SESSION"]
    assert args == ["--session", session, "--prompt", "/builder", "--extra=1"]


def test_prints_the_route_line(
    launcher: LauncherSpec, checkout: Path, bin_dir: Path, tmp_path: Path
) -> None:
    result = _run(launcher.wrapper, checkout, _env(bin_dir, tmp_path))

    assert result.returncode == 0, result.stderr
    values, _ = _parse(result.stdout)
    session = values["MU_OPENCODE_SESSION"]
    assert launcher.expected_route_line(session) in result.stderr


def test_prints_no_secret(
    launcher: LauncherSpec, checkout: Path, bin_dir: Path, tmp_path: Path
) -> None:
    result = _run(launcher.wrapper, checkout, _env(bin_dir, tmp_path), "--prompt", "/builder")

    combined = result.stdout + result.stderr
    assert not re.search(r"sk-[A-Za-z0-9]", combined)
    for forbidden in launcher.forbidden_secrets:
        assert forbidden not in combined


def test_scrubs_mu_coord_jr_token(
    launcher: LauncherSpec, checkout: Path, bin_dir: Path, tmp_path: Path
) -> None:
    """Audit-c1 N2: JR's token must never survive into a spawned session."""
    result = _run(
        launcher.wrapper, checkout, _env(bin_dir, tmp_path, MU_COORD_JR_TOKEN="jr-secret-XYZ")
    )

    assert result.returncode == 0, result.stderr
    values, _ = _parse(result.stdout)
    assert values["MU_COORD_JR_TOKEN"] == ""
