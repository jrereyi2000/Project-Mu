"""Tests for tools/agy_batch.sh: the print-mode Hydrogen batch launcher.

Offline only: every case runs the launcher against a stub `agy` (MU_AGY_BIN), so no model is called
and nothing is spent. The stub reports its argv and prints the JSON result the case needs, the same
shape `agy --output-format json` really returns (docs/reference/AUDIT_QUEUE_INVENTORY.md §11.1).
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = REPO_ROOT / "tools" / "agy_batch.sh"

STUB = """#!/usr/bin/env bash
for arg in "$@"; do printf 'ARG=%s\\n' "$arg"; done >> "$AGY_STUB_LOG"
resume=0
for arg in "$@"; do [ "$arg" = "--conversation" ] && resume=1; done
printf '{"conversation_id": "conv-fixed", "status": "%s", "response": "BATCH-OK", "num_turns": %s, "duration_seconds": 1.25, "usage": {"input_tokens": 120, "output_tokens": 12, "thinking_tokens": 6, "cache_read_tokens": 0, "total_tokens": 132}}\\n' \
  "${AGY_STUB_STATUS:-SUCCESS}" "$([ "$resume" = 1 ] && echo 2 || echo 1)"
"""


@pytest.fixture
def stub(tmp_path: Path) -> Path:
    binary = tmp_path / "agy"
    binary.write_text(STUB, encoding="utf-8")
    binary.chmod(0o755)
    return binary


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    return repo


def _env(tmp_path: Path, stub: Path, **overrides: str) -> dict[str, str]:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    (tmp_path / "tmp").mkdir(exist_ok=True)
    board = tmp_path / "board.md"
    if not board.exists():
        board.write_text("# Board\n\n" + header(1), encoding="utf-8")
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": str(home),
        "LANG": "C.UTF-8",
        "TMPDIR": str(tmp_path / "tmp"),
        "MU_AGY_BIN": str(stub),
        "MU_AGY_BOARD": str(board),
        "AGY_STUB_LOG": str(tmp_path / "agy.log"),
        "MU_ANTIGRAVITY_LEDGER": str(tmp_path / "usage.jsonl"),
    }
    env.update(overrides)
    return env


def header(number: int, recipient: str = "hydrogen") -> str:
    return (f"## M-{number:04d} · Today · from: gpt-6.1-sol (other) · to: {recipient}\n"
            "**Kind:** NOTICE\nhello\n")


def _run(cwd: Path, env: dict[str, str], *args: str, stdin: str | None = None):
    return subprocess.run(
        [str(LAUNCHER), *args], cwd=str(cwd), env=env, capture_output=True, text=True,
        input=stdin, check=False,
    )


def _args(tmp_path: Path) -> list[str]:
    return [line[len("ARG="):] for line in (tmp_path / "agy.log").read_text().splitlines()]


def test_first_turn_records_the_conversation_id_under_the_label(
    checkout: Path, stub: Path, tmp_path: Path
) -> None:
    prompt = tmp_path / "brief.txt"
    prompt.write_text("Audit R5a and report.\n")

    result = _run(checkout, _env(tmp_path, stub), "--label", "audit-x", str(prompt))

    assert result.returncode == 0, result.stderr
    assert "conversation: conv-fixed" in result.stdout
    assert "status: SUCCESS" in result.stdout
    state = checkout / "data" / "audit_reports" / "audit-x" / "agy_batch.json"
    saved = json.loads(state.read_text())
    assert saved["conversation_id"] == "conv-fixed"
    assert saved["label"] == "audit-x"
    assert saved["model"] == "gemini-helium-high"
    args = _args(tmp_path)
    assert args[:2] == ["--model", "gemini-helium-high"]
    assert args[args.index("--output-format") + 1] == "json"
    assert args[args.index("--print-timeout") + 1] == "0"
    assert "--conversation" not in args          # first turn opens the conversation
    assert args[-1] == "-p=Audit R5a and report."   # trailing newline stripped by command substitution


def test_second_call_resumes_the_recorded_conversation(
    checkout: Path, stub: Path, tmp_path: Path
) -> None:
    prompt = tmp_path / "brief.txt"
    prompt.write_text("First turn.\n")
    env = _env(tmp_path, stub)
    assert _run(checkout, env, "--label", "audit-x", str(prompt)).returncode == 0

    (tmp_path / "agy.log").unlink()
    prompt.write_text("Second turn.\n")
    result = _run(checkout, env, "--label", "audit-x", str(prompt))

    assert result.returncode == 0, result.stderr
    args = _args(tmp_path)
    assert args[args.index("--conversation") + 1] == "conv-fixed"
    assert "turns: 2" in result.stdout
    assert "resuming audit-x" in result.stderr


def test_label_state_files_are_separate(checkout: Path, stub: Path, tmp_path: Path) -> None:
    prompt = tmp_path / "brief.txt"
    prompt.write_text("Turn.\n")
    env = _env(tmp_path, stub)
    assert _run(checkout, env, "--label", "audit-x", str(prompt)).returncode == 0
    (tmp_path / "agy.log").unlink()

    assert _run(checkout, env, "--label", "audit-y", str(prompt)).returncode == 0

    assert "--conversation" not in _args(tmp_path)   # a new label starts a new conversation
    assert (checkout / "data" / "audit_reports" / "audit-y" / "agy_batch.json").exists()


def test_explicit_state_path_is_used(checkout: Path, stub: Path, tmp_path: Path) -> None:
    prompt = tmp_path / "brief.txt"
    prompt.write_text("Turn.\n")
    state = tmp_path / "custom" / "state.json"

    result = _run(checkout, _env(tmp_path, stub), "--label", "audit-x", "--state", str(state), str(prompt))

    assert result.returncode == 0, result.stderr
    assert json.loads(state.read_text())["conversation_id"] == "conv-fixed"


def test_model_defaults_to_mu_hydrogen_model_and_takes_an_override(
    checkout: Path, stub: Path, tmp_path: Path
) -> None:
    prompt = tmp_path / "brief.txt"
    prompt.write_text("Turn.\n")

    result = _run(checkout, _env(tmp_path, stub, MU_HYDROGEN_MODEL="gemini-4-hydrogen-xhigh"), str(prompt))

    assert result.returncode == 0, result.stderr
    assert _args(tmp_path)[:2] == ["--model", "gemini-4-hydrogen-xhigh"]


def test_non_success_status_exits_one_and_still_records_the_id(
    checkout: Path, stub: Path, tmp_path: Path
) -> None:
    prompt = tmp_path / "brief.txt"
    prompt.write_text("Turn.\n")

    result = _run(checkout, _env(tmp_path, stub, AGY_STUB_STATUS="FAILED"), "--label", "audit-x", str(prompt))

    assert result.returncode == 1
    assert "status: FAILED" in result.stdout
    assert "conversation: conv-fixed" in result.stdout
    assert (checkout / "data" / "audit_reports" / "audit-x" / "agy_batch.json").exists()


def test_no_json_result_exits_three(checkout: Path, tmp_path: Path) -> None:
    quiet = tmp_path / "quiet-agy"
    quiet.write_text("#!/usr/bin/env bash\nprintf 'agy: model overloaded\\n'\n", encoding="utf-8")
    quiet.chmod(0o755)
    prompt = tmp_path / "brief.txt"
    prompt.write_text("Turn.\n")

    result = _run(checkout, _env(tmp_path, quiet), "--label", "audit-x", str(prompt))

    assert result.returncode == 3
    assert "no JSON result" in result.stderr


def test_usage_is_printed_and_ledgered(checkout: Path, stub: Path, tmp_path: Path) -> None:
    prompt = tmp_path / "brief.txt"
    prompt.write_text("Turn.\n")

    result = _run(checkout, _env(tmp_path, stub), "--label", "audit-x", str(prompt))

    assert result.returncode == 0, result.stderr
    assert '"total_tokens": 132' in result.stdout
    assert "usage recorded:" in result.stdout
    record = json.loads((tmp_path / "usage.jsonl").read_text().splitlines()[0])
    assert record["conversation_id"] == "conv-fixed"
    assert record["model"] == "gemini-helium-high"
    assert record["total_tokens"] == 132
    assert record["list_cost_usd"] > 0


def test_prompt_is_one_argument_and_board_text_is_not_evaluated(
    checkout: Path, stub: Path, tmp_path: Path
) -> None:
    prompt = tmp_path / "brief.txt"
    prompt.write_text("Handle $(touch nope) as data · not a command.\n")

    result = _run(checkout, _env(tmp_path, stub), "--label", "audit-x", str(prompt))

    assert result.returncode == 0, result.stderr
    assert _args(tmp_path)[-1] == "-p=Handle $(touch nope) as data · not a command."
    assert not (checkout / "nope").exists()


def test_stdin_prompt_and_missing_or_empty_prompt_are_handled(
    checkout: Path, stub: Path, tmp_path: Path
) -> None:
    env = _env(tmp_path, stub)
    assert _run(checkout, env, "--label", "audit-x", "-", stdin="From stdin.\n").returncode == 0
    assert _args(tmp_path)[-1] == "-p=From stdin."

    empty = tmp_path / "empty.txt"
    empty.write_text("   \n")
    assert _run(checkout, env, str(empty)).returncode == 2
    assert _run(checkout, env, str(tmp_path / "absent.txt")).returncode == 2
    assert _run(checkout, env).returncode == 2


def test_unknown_option_and_bad_timeout_are_refused(checkout: Path, stub: Path, tmp_path: Path) -> None:
    env = _env(tmp_path, stub)
    assert _run(checkout, env, "--nope", "x").returncode == 2
    assert _run(checkout, env, "--timeout", "soon", "x").returncode == 2


# --- the child's route markers (M-0957 F1) ------------------------------------------------------

ENV_STUB = """#!/usr/bin/env bash
printf 'ENV=%s\\n' "MU_AGENT_CLASS=${MU_AGENT_CLASS-<unset>} MU_AGENT_MODEL=${MU_AGENT_MODEL-<unset>} OPENCODE=${OPENCODE-<unset>} OPENCODE_SESSION_ID=${OPENCODE_SESSION_ID-<unset>} MU_OPENCODE_SESSION=${MU_OPENCODE_SESSION-<unset>} MU_AGENT_HARNESS=${MU_AGENT_HARNESS-<unset>} MU_COORD_JR_TOKEN=${MU_COORD_JR_TOKEN-<unset>}" >> "$AGY_STUB_LOG"
printf '{"conversation_id": "conv-fixed", "status": "SUCCESS", "response": "OK", "num_turns": 1, "duration_seconds": 1, "usage": {"input_tokens": 3, "output_tokens": 1, "total_tokens": 4}}\\n'
"""


def env_stub(tmp_path: Path) -> Path:
    binary = tmp_path / "env-agy"
    binary.write_text(ENV_STUB, encoding="utf-8")
    binary.chmod(0o755)
    return binary


def _child_env(tmp_path: Path) -> dict[str, str]:
    line = [entry for entry in (tmp_path / "agy.log").read_text().splitlines()
            if entry.startswith("ENV=")][-1]
    return dict(item.split("=", 1) for item in line[len("ENV="):].split(" "))


def test_child_is_a_hydrogen_route_and_not_the_callers(checkout: Path, tmp_path: Path) -> None:
    """A batch started from a DeepSeek session must not hand the child DeepSeek markers."""
    prompt = tmp_path / "brief.txt"
    prompt.write_text("Turn.\n")
    env = _env(tmp_path, env_stub(tmp_path), MU_AGENT_CLASS="deepseek",
               MU_AGENT_MODEL="deepseek-v4.1-flash", MU_AGENT_HARNESS="opencode",
               MU_OPENCODE_SESSION="ses_parent", OPENCODE="1",
               OPENCODE_SESSION_ID="ses_x", OPENCODE_TERMINAL="1",
               MU_COORD_JR_TOKEN="jr-secret-A1")

    result = _run(checkout, env, "--label", "audit-x", str(prompt))

    assert result.returncode == 0, result.stderr
    child = _child_env(tmp_path)
    assert child["MU_AGENT_CLASS"] == "hydrogen"
    assert child["MU_AGENT_MODEL"] == "gemini-helium-high"
    # P1 (audit-c1 M-2711): JR's authority secret is scrubbed like spawn_agent.sh scrubs it.
    assert child["MU_COORD_JR_TOKEN"] == "<unset>"
    for name in ("OPENCODE", "OPENCODE_SESSION_ID", "MU_OPENCODE_SESSION", "MU_AGENT_HARNESS"):
        assert child[name] == "<unset>", name


def test_child_model_is_the_one_passed_and_an_argon_id_is_argon(checkout: Path, tmp_path: Path) -> None:
    prompt = tmp_path / "brief.txt"
    prompt.write_text("Turn.\n")
    env = _env(tmp_path, env_stub(tmp_path))

    assert _run(checkout, env, "--label", "audit-x", "--model", "gemini-4-hydrogen-xhigh",
                str(prompt)).returncode == 0
    assert _child_env(tmp_path)["MU_AGENT_MODEL"] == "gemini-4-hydrogen-xhigh"
    assert _child_env(tmp_path)["MU_AGENT_CLASS"] == "hydrogen"

    assert _run(checkout, env, "--label", "audit-x", "--model", "gemini-4-argon-medium",
                str(prompt)).returncode == 0
    assert _child_env(tmp_path)["MU_AGENT_MODEL"] == "gemini-4-argon-medium"
    assert _child_env(tmp_path)["MU_AGENT_CLASS"] == "argon"


# --- the second Antigravity account (`agy2`, JR 2026-11-20) -------------------------------------


def agy2_stub(tmp_path: Path, body: str = ENV_STUB) -> Path:
    binary = tmp_path / "agy2"
    binary.write_text(body, encoding="utf-8")
    binary.chmod(0o755)
    return binary


def test_an_account_2_run_writes_the_account_2_ledger_and_its_class(
    checkout: Path, tmp_path: Path
) -> None:
    prompt = tmp_path / "brief.txt"
    prompt.write_text("Turn.\n")
    binary = agy2_stub(tmp_path)
    env = _env(tmp_path, env_stub(tmp_path), MU_AGY2_BIN=str(binary),
               MU_ANTIGRAVITY_LEDGER=str(tmp_path / "usage1.jsonl"),
               MU_ANTIGRAVITY2_LEDGER=str(tmp_path / "usage2.jsonl"))

    result = _run(checkout, env, "--label", "hydrogen2-batch", "--account", "agy2", str(prompt))

    assert result.returncode == 0, result.stderr
    assert _child_env(tmp_path)["MU_AGENT_CLASS"] == "hydrogen2"
    assert "on agy2" in result.stderr
    record = json.loads((tmp_path / "usage2.jsonl").read_text().splitlines()[0])
    assert record["total_tokens"] == 4
    assert not (tmp_path / "usage1.jsonl").exists()      # the two budgets never mix


def test_an_account_2_model_id_selects_agy2_and_argon2(checkout: Path, tmp_path: Path) -> None:
    """Without --account, the model id's `2` suffix picks the account, its binary and its class.

    The suffix is a class spelling, not a model id: `agy2` runs the bare `gemini-4-argon-medium`
    (M-2332 N2), and the bare id is what the child and the ledger record.
    """
    prompt = tmp_path / "brief.txt"
    prompt.write_text("Turn.\n")
    binary = agy2_stub(tmp_path)
    env = _env(tmp_path, env_stub(tmp_path), MU_AGY2_BIN=str(binary),
               MU_ANTIGRAVITY2_LEDGER=str(tmp_path / "usage2.jsonl"))

    result = _run(checkout, env, "--label", "argon2-batch", "--model", "gemini-4-argon2-medium",
                  str(prompt))

    assert result.returncode == 0, result.stderr
    child = _child_env(tmp_path)
    assert child["MU_AGENT_CLASS"] == "argon2"
    assert child["MU_AGENT_MODEL"] == "gemini-4-argon-medium"
    record = json.loads((tmp_path / "usage2.jsonl").read_text().splitlines()[0])
    assert record["model"] == "gemini-4-argon-medium"


ARG_ENV_STUB = """#!/usr/bin/env bash
for arg in "$@"; do printf 'ARG=%s\\n' "$arg"; done >> "$AGY_STUB_LOG"
printf 'ENV=%s\\n' "MU_AGENT_CLASS=${MU_AGENT_CLASS-<unset>} MU_AGENT_MODEL=${MU_AGENT_MODEL-<unset>}" >> "$AGY_STUB_LOG"
printf '{"conversation_id": "conv-fixed", "status": "SUCCESS", "response": "OK", "num_turns": 1, "duration_seconds": 1, "usage": {"input_tokens": 3, "output_tokens": 1, "total_tokens": 4}}\\n'
"""


def arg_stub(tmp_path: Path, name: str) -> Path:
    binary = tmp_path / name
    binary.write_text(ARG_ENV_STUB, encoding="utf-8")
    binary.chmod(0o755)
    return binary


def test_the_account_suffix_is_stripped_before_the_model_reaches_agy2(
    checkout: Path, tmp_path: Path
) -> None:
    """`gemini-4-hydrogen2-high` names account 2; `agy2 --model` gets the bare id (M-2332 N2)."""
    prompt = tmp_path / "brief.txt"
    prompt.write_text("Turn.\n")
    env = _env(tmp_path, arg_stub(tmp_path, "agy"), MU_AGY2_BIN=str(arg_stub(tmp_path, "agy2")),
               MU_ANTIGRAVITY2_LEDGER=str(tmp_path / "usage2.jsonl"))

    result = _run(checkout, env, "--label", "hydrogen2-batch", "--model", "gemini-4-hydrogen2-high",
                  str(prompt))

    assert result.returncode == 0, result.stderr
    assert _args(tmp_path)[:2] == ["--model", "gemini-4-hydrogen-high"]
    child = _child_env(tmp_path)
    assert child["MU_AGENT_CLASS"] == "hydrogen2"
    assert child["MU_AGENT_MODEL"] == "gemini-4-hydrogen-high"
    record = json.loads((tmp_path / "usage2.jsonl").read_text().splitlines()[0])
    assert record["model"] == "gemini-4-hydrogen-high"
    assert not (tmp_path / "usage.jsonl").exists()


def test_helium_model_ids_map_to_hydrogen_classes_and_strip_the_account2_alias(
    checkout: Path, tmp_path: Path
) -> None:
    """JR 2026-12-18 (D58): `gemini-helium-high` runs class `hydrogen`; `gemini-helium2-high` selects agy2."""
    prompt = tmp_path / "brief.txt"
    prompt.write_text("Turn.\n")
    env = _env(tmp_path, arg_stub(tmp_path, "agy"), MU_AGY2_BIN=str(arg_stub(tmp_path, "agy2")),
               MU_ANTIGRAVITY_LEDGER=str(tmp_path / "usage1.jsonl"),
               MU_ANTIGRAVITY2_LEDGER=str(tmp_path / "usage2.jsonl"))

    first = _run(checkout, env, "--label", "helium-batch", "--model", "gemini-helium-high", str(prompt))
    assert first.returncode == 0, first.stderr
    assert _args(tmp_path)[:2] == ["--model", "gemini-helium-high"]
    child1 = _child_env(tmp_path)
    assert child1["MU_AGENT_CLASS"] == "hydrogen"
    assert child1["MU_AGENT_MODEL"] == "gemini-helium-high"
    rec1 = json.loads((tmp_path / "usage1.jsonl").read_text().splitlines()[0])
    assert rec1["model"] == "gemini-helium-high"
    assert rec1["list_cost_usd"] > 0

    (tmp_path / "agy.log").unlink()
    second = _run(checkout, env, "--label", "helium2-batch", "--model", "gemini-helium2-high", str(prompt))
    assert second.returncode == 0, second.stderr
    assert _args(tmp_path)[:2] == ["--model", "gemini-helium-high"]
    child2 = _child_env(tmp_path)
    assert child2["MU_AGENT_CLASS"] == "hydrogen2"
    assert child2["MU_AGENT_MODEL"] == "gemini-helium-high"
    rec2 = json.loads((tmp_path / "usage2.jsonl").read_text().splitlines()[0])
    assert rec2["model"] == "gemini-helium-high"
    assert rec2["list_cost_usd"] > 0


def test_a_resumed_batch_keeps_the_account_it_started_on(checkout: Path, tmp_path: Path) -> None:
    """A label started with `--account agy2` and resumed without it stays on agy2, on its ledger (M-2332 N1)."""
    prompt = tmp_path / "brief.txt"
    prompt.write_text("First turn.\n")
    env = _env(tmp_path, arg_stub(tmp_path, "agy"), MU_AGY2_BIN=str(arg_stub(tmp_path, "agy2")),
               MU_ANTIGRAVITY2_LEDGER=str(tmp_path / "usage2.jsonl"))
    first = _run(checkout, env, "--label", "hydrogen2-batch", "--account", "agy2", str(prompt))
    assert first.returncode == 0, first.stderr
    (tmp_path / "agy.log").unlink()

    prompt.write_text("Second turn.\n")
    result = _run(checkout, env, "--label", "hydrogen2-batch", str(prompt))

    assert result.returncode == 0, result.stderr
    assert _child_env(tmp_path)["MU_AGENT_CLASS"] == "hydrogen2"   # the account-1 stub never ran
    assert "resuming hydrogen2-batch" in result.stderr
    assert "on agy2" in result.stderr
    assert "(account agy2)" in result.stdout                      # the receipt says which account
    assert "--conversation" in _args(tmp_path)
    state = json.loads(
        (checkout / "data" / "audit_reports" / "hydrogen2-batch" / "agy_batch.json").read_text()
    )
    assert state["account"] == "agy2"
    records = [json.loads(line) for line in (tmp_path / "usage2.jsonl").read_text().splitlines()]
    assert len(records) == 2                                       # every turn metered on account 2
    assert not (tmp_path / "usage.jsonl").exists()                  # never account 1's ledger


def test_an_account_that_contradicts_the_stored_one_is_refused(
    checkout: Path, tmp_path: Path
) -> None:
    """An explicit `--account agy` on an agy2 label exits 2 with one plain line, and runs no turn."""
    prompt = tmp_path / "brief.txt"
    prompt.write_text("First turn.\n")
    env = _env(tmp_path, arg_stub(tmp_path, "agy"), MU_AGY2_BIN=str(arg_stub(tmp_path, "agy2")),
               MU_ANTIGRAVITY2_LEDGER=str(tmp_path / "usage2.jsonl"))
    assert _run(checkout, env, "--label", "hydrogen2-batch", "--account", "agy2",
                str(prompt)).returncode == 0
    log_before = (tmp_path / "agy.log").read_text()

    result = _run(checkout, env, "--label", "hydrogen2-batch", "--account", "agy", str(prompt))

    assert result.returncode == 2
    assert "started on agy2" in result.stderr
    assert "refusing --account agy" in result.stderr
    assert (tmp_path / "agy.log").read_text() == log_before        # no second turn ran
    assert not (tmp_path / "usage.jsonl").exists()                  # account 1's ledger untouched


def test_an_account_1_run_keeps_its_own_class_and_ledger(checkout: Path, tmp_path: Path) -> None:
    """A run with no account flag and no `2` model id is byte-for-byte the first account's path."""
    prompt = tmp_path / "brief.txt"
    prompt.write_text("Turn.\n")
    env = _env(tmp_path, env_stub(tmp_path),
               MU_ANTIGRAVITY2_LEDGER=str(tmp_path / "usage2.jsonl"))

    result = _run(checkout, env, "--label", "audit-x", str(prompt))

    assert result.returncode == 0, result.stderr
    assert _child_env(tmp_path)["MU_AGENT_CLASS"] == "hydrogen"
    assert (tmp_path / "usage.jsonl").exists()
    assert not (tmp_path / "usage2.jsonl").exists()


def test_the_antigravity_spelling_of_the_account_is_accepted(checkout: Path, tmp_path: Path) -> None:
    prompt = tmp_path / "brief.txt"
    prompt.write_text("Turn.\n")
    binary = agy2_stub(tmp_path)
    env = _env(tmp_path, env_stub(tmp_path), MU_AGY2_BIN=str(binary),
               MU_ANTIGRAVITY2_LEDGER=str(tmp_path / "usage2.jsonl"))

    result = _run(checkout, env, "--label", "hydrogen2-batch", "--account", "antigravity2", str(prompt))

    assert result.returncode == 0, result.stderr
    assert _child_env(tmp_path)["MU_AGENT_CLASS"] == "hydrogen2"


def test_an_absent_agy2_is_a_stated_line_not_a_traceback(
    checkout: Path, stub: Path, tmp_path: Path
) -> None:
    prompt = tmp_path / "brief.txt"
    prompt.write_text("Turn.\n")
    env = _env(tmp_path, stub, MU_AGY2_BIN=str(tmp_path / "nowhere" / "agy2"))

    result = _run(checkout, env, "--account", "agy2", str(prompt))

    assert result.returncode == 2
    assert "agy2 is not installed" in result.stderr
    assert "Traceback" not in result.stderr
    assert not (tmp_path / "agy.log").exists()           # the CLI was never run


def test_an_unknown_account_is_refused(checkout: Path, stub: Path, tmp_path: Path) -> None:
    prompt = tmp_path / "brief.txt"
    prompt.write_text("Turn.\n")

    result = _run(checkout, _env(tmp_path, stub), "--account", "gemini", str(prompt))

    assert result.returncode == 2
    assert "--account must be agy or agy2" in result.stderr


# --- one writer per conversation (M-0957 F3) ----------------------------------------------------

SLOW_STUB = """#!/usr/bin/env bash
printf 'start\\n' >> "$AGY_STUB_LOG"
sleep 2
printf '{"conversation_id": "conv-fixed", "status": "SUCCESS", "response": "OK", "num_turns": 1, "duration_seconds": 2, "usage": {"input_tokens": 3, "output_tokens": 1, "total_tokens": 4}}\\n'
"""


def test_a_second_batch_on_the_same_label_refuses_while_a_turn_runs(
    checkout: Path, tmp_path: Path
) -> None:
    prompt = tmp_path / "brief.txt"
    prompt.write_text("Turn.\n")
    slow = tmp_path / "slow-agy"
    slow.write_text(SLOW_STUB, encoding="utf-8")
    slow.chmod(0o755)
    env = _env(tmp_path, slow)

    first = subprocess.Popen([str(LAUNCHER), "--label", "audit-x", str(prompt)],
                             cwd=str(checkout), env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        log = tmp_path / "agy.log"
        for _ in range(500):
            if log.exists() and log.read_text().strip():
                break
            time.sleep(0.01)
        else:
            pytest.fail("the first turn never started")

        second = _run(checkout, env, "--label", "audit-x", str(prompt))

        assert second.returncode == 2
        assert "conversation busy" in second.stderr
    finally:
        stdout, stderr = first.communicate(timeout=20)
    assert first.returncode == 0, (stdout, stderr)


# --- the documented exit codes (M-0957 F5) ------------------------------------------------------


def test_an_agy_failure_maps_to_four_and_keeps_its_code(checkout: Path, tmp_path: Path) -> None:
    failing = tmp_path / "failing-agy"
    failing.write_text('#!/usr/bin/env bash\necho "quota exhausted" >&2\nexit 2\n', encoding="utf-8")
    failing.chmod(0o755)
    prompt = tmp_path / "brief.txt"
    prompt.write_text("Turn.\n")

    result = _run(checkout, _env(tmp_path, failing), "--label", "audit-x", str(prompt))

    assert result.returncode == 4
    assert "its exit code 2" in result.stderr
    assert "quota exhausted" in result.stderr


def test_a_timed_out_turn_maps_to_five_and_says_it_may_have_run(
    checkout: Path, tmp_path: Path
) -> None:
    sleeping = tmp_path / "sleeping-agy"
    sleeping.write_text("#!/usr/bin/env bash\nsleep 10\n", encoding="utf-8")
    sleeping.chmod(0o755)
    prompt = tmp_path / "brief.txt"
    prompt.write_text("Turn.\n")

    result = _run(checkout, _env(tmp_path, sleeping), "--label", "audit-x", "--timeout", "1", str(prompt))

    assert result.returncode == 5
    assert "may have run" in result.stderr and "check the conversation" in result.stderr


def test_an_oversized_prompt_is_refused_before_exec(checkout: Path, stub: Path, tmp_path: Path) -> None:
    prompt = tmp_path / "brief.txt"
    prompt.write_text("x" * 140_000, encoding="utf-8")

    result = _run(checkout, _env(tmp_path, stub), "--label", "audit-x", str(prompt))

    assert result.returncode == 2
    assert "prompt too large" in result.stderr
    assert not (tmp_path / "agy.log").exists()      # agy was never run


# --- the label is a path component (M-0957 F6) --------------------------------------------------


def test_a_label_that_escapes_the_state_directory_is_refused(
    checkout: Path, stub: Path, tmp_path: Path
) -> None:
    prompt = tmp_path / "brief.txt"
    prompt.write_text("Turn.\n")

    result = _run(checkout, _env(tmp_path, stub), "--label", "../x", str(prompt))

    assert result.returncode == 2
    assert "label must be short kebab-case" in result.stderr
    assert not (checkout / "data").exists()


# --- the wake baseline is the board as it was before the first turn (M-0957 F7) -----------------


def test_the_wake_baseline_is_taken_before_the_first_long_turn(
    checkout: Path, stub: Path, tmp_path: Path
) -> None:
    board = tmp_path / "board.md"
    board.write_text("# Board\n\n" + header(1), encoding="utf-8")
    prompt = tmp_path / "brief.txt"
    prompt.write_text("Turn.\n")
    env = _env(tmp_path, stub, MU_AGY_BOARD=str(board))

    first = _run(checkout, env, "--label", "audit-x", str(prompt))

    assert first.returncode == 0, first.stderr
    assert "wake baseline:" in first.stderr
    wake_state = checkout / "data" / "audit_reports" / "audit-x" / "wake.json"
    assert wake_state.exists()
    with board.open("a", encoding="utf-8") as handle:      # arrived during the turn
        handle.write("\n" + header(2))
    (tmp_path / "agy.log").unlink()

    wake = subprocess.run(
        [sys.executable, "-m", "tools.agent_board_wake", "--harness", "agy",
         "--conversation", "conv-fixed", "--label", "audit-x", "--board", str(board),
         "--state", str(wake_state), "--once"],
        cwd=str(REPO_ROOT), env={**env, "MU_AGY_BIN": str(stub)},
        capture_output=True, text=True, check=False,
    )

    assert wake.returncode == 0, wake.stderr
    log_text = (tmp_path / "agy.log").read_text()
    # The prompt is one argv element but spans lines once the stub prints it, so read the whole log.
    assert log_text.count("ARG=-p=") == 1
    assert "M-0002" in log_text
    assert "M-0001" not in log_text                 # baselined, not replayed


def test_neon_and_neon2_batch_routes_export_class_strip_suffix_and_meter_unpriced_tokens(
    checkout: Path, tmp_path: Path
) -> None:
    """JR 2026-11-28 (M-2796/M-2797): Neon on agy/agy2 strips `neon2` suffix, sets class, and records unpriced tokens."""
    prompt = tmp_path / "brief.txt"
    prompt.write_text("Turn.\n")
    env = _env(tmp_path, arg_stub(tmp_path, "agy"), MU_AGY2_BIN=str(arg_stub(tmp_path, "agy2")),
               MU_ANTIGRAVITY2_LEDGER=str(tmp_path / "usage2.jsonl"))

    res1 = _run(checkout, env, "--label", "neon-batch", "--model", "gemini-4-neon-high", str(prompt))
    assert res1.returncode == 0, res1.stderr
    assert _args(tmp_path)[:2] == ["--model", "gemini-4-neon-high"]
    child1 = _child_env(tmp_path)
    assert child1["MU_AGENT_CLASS"] == "neon"
    assert child1["MU_AGENT_MODEL"] == "gemini-4-neon-high"
    rec1 = json.loads((tmp_path / "usage.jsonl").read_text().splitlines()[0])
    assert rec1["model"] == "gemini-4-neon-high"
    assert rec1["total_tokens"] == 4
    assert rec1["list_cost_usd"] is None

    (tmp_path / "agy.log").unlink()
    res2 = _run(checkout, env, "--label", "neon2-batch", "--model", "gemini-4-neon2-high", str(prompt))
    assert res2.returncode == 0, res2.stderr
    assert _args(tmp_path)[:2] == ["--model", "gemini-4-neon-high"]
    child2 = _child_env(tmp_path)
    assert child2["MU_AGENT_CLASS"] == "neon2"
    assert child2["MU_AGENT_MODEL"] == "gemini-4-neon-high"
    rec2 = json.loads((tmp_path / "usage2.jsonl").read_text().splitlines()[0])
    assert rec2["model"] == "gemini-4-neon-high"
    assert rec2["total_tokens"] == 4
    assert rec2["list_cost_usd"] is None


def test_resumed_neon_batch_without_model_flag_keeps_stored_neon_model(
    checkout: Path, tmp_path: Path
) -> None:
    """NIT-6 (audit-cp M-2812): resuming a Neon label without `--model` keeps Neon instead of defaulting to Hydrogen."""
    prompt = tmp_path / "brief.txt"
    prompt.write_text("First turn.\n")
    env = _env(tmp_path, arg_stub(tmp_path, "agy"), MU_AGY2_BIN=str(arg_stub(tmp_path, "agy2")),
               MU_ANTIGRAVITY2_LEDGER=str(tmp_path / "usage2.jsonl"))

    first = _run(checkout, env, "--label", "neon-resume", "--model", "gemini-4-neon-high", str(prompt))
    assert first.returncode == 0, first.stderr
    (tmp_path / "agy.log").unlink()

    prompt.write_text("Second turn.\n")
    resumed = _run(checkout, env, "--label", "neon-resume", str(prompt))
    assert resumed.returncode == 0, resumed.stderr
    assert _args(tmp_path)[:2] == ["--model", "gemini-4-neon-high"]
    child = _child_env(tmp_path)
    assert child["MU_AGENT_CLASS"] == "neon"
    assert child["MU_AGENT_MODEL"] == "gemini-4-neon-high"
