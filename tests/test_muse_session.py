"""Muse-specific tests for tools/muse_session.sh (MUSE_EMBER_ROTATION_PLAN §2.2, U1).

The shared launch contract (refusals, route markers, session mint/reuse, headless run, route
line, secret hygiene) is parametrised over both launchers in
tests/test_session_launcher_contract.py. These cases pin Muse's own branches: the Ember override,
the session-pinned Spark model via `opencode api`, never passing `--model` to the TUI (which has no
such flag in v2.2.7, spike S-M1), and refusing to start when the pin fails.
"""

from __future__ import annotations

import json
from pathlib import Path

from tests.test_session_launcher_contract import (
    MUSE_DEFAULT_MODEL,
    MUSE_EMBER_MODEL,
    MUSE_LAUNCHER,
    SESSION_RE,
    _api_calls,
    _env,
    _parse,
    _run,
    bin_dir,
    checkout,
)

DEFAULT_MODEL = MUSE_DEFAULT_MODEL
EMBER_MODEL = MUSE_EMBER_MODEL


def test_honours_the_ember_model_override(
    checkout: Path, bin_dir: Path, tmp_path: Path
) -> None:
    env = _env(bin_dir, tmp_path, MU_MUSE_MODEL=EMBER_MODEL)

    result = _run(MUSE_LAUNCHER.wrapper, checkout, env)

    assert result.returncode == 0, result.stderr
    values, _ = _parse(result.stdout)
    api = _api_calls(tmp_path)
    assert values["MU_OPENCODE_MODEL"] == EMBER_MODEL
    assert values["MU_AGENT_MODEL"] == "muse-ember-1.0"
    assert any('"providerID":"opencode"' in call and '"id":"muse-ember-1.0"' in call for call in api)


def test_creates_the_session_with_the_model_and_pins_it(
    checkout: Path, bin_dir: Path, tmp_path: Path
) -> None:
    result = _run(MUSE_LAUNCHER.wrapper, checkout, _env(bin_dir, tmp_path))

    assert result.returncode == 0, result.stderr
    values, _ = _parse(result.stdout)
    api = _api_calls(tmp_path)
    session = values["MU_OPENCODE_SESSION"]
    assert len(api) == 2, api
    create, pin = api
    assert create.startswith("api post /api/session ")
    payload = json.loads(create.split("--data ", 1)[1])
    assert payload["id"] == session
    assert payload["model"] == {"id": "muse-spark-1.3-contributor", "providerID": "opencode-go"}
    assert payload["location"]["directory"] == str(checkout)
    assert pin.startswith(f"api post /api/session/{session}/model ")
    assert json.loads(pin.split("--data ", 1)[1]) == {
        "model": {"id": "muse-spark-1.3-contributor", "providerID": "opencode-go"}
    }


def test_never_passes_model_to_the_tui(checkout: Path, bin_dir: Path, tmp_path: Path) -> None:
    """The TUI rejects `--model` (spike S-M1); the session carries the model instead."""
    result = _run(MUSE_LAUNCHER.wrapper, checkout, _env(bin_dir, tmp_path))

    assert result.returncode == 0, result.stderr
    values, args = _parse(result.stdout)
    session = values["MU_OPENCODE_SESSION"]
    assert SESSION_RE.match(session), session
    assert args == ["--session", session]


def test_refuses_to_start_when_the_model_cannot_be_pinned(
    checkout: Path, bin_dir: Path, tmp_path: Path
) -> None:
    result = _run(MUSE_LAUNCHER.wrapper, checkout, _env(bin_dir, tmp_path, STUB_API_FAIL="1"))

    assert result.returncode == 3
    assert result.stdout == ""
    assert "refusing to start" in result.stderr
    assert DEFAULT_MODEL in result.stderr
