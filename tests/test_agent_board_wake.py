"""Tests for tools/agent_board_wake.py: the Codex harness (unchanged) and the agy harness.

The agy tests never call a real model. The unit-level ones stub `subprocess.run`; the two `--once`
end-to-end cases put a stub `agy` on `PATH`, the same shape as `MU_OPENCODE_BIN` in
tests/test_opencode_session.py.
"""
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools import agent_board_wake as wake
from tools.agent_board_wake import (
    DEFAULT_AGY_MODEL,
    addressed_headers,
    deliver,
    parse_agy_result,
    save_state,
)

REPO_ROOT = Path(__file__).resolve().parents[1]

SUCCESS_PAYLOAD = {
    "conversation_id": "conv-1",
    "status": "SUCCESS",
    "response": "SPIKE-OK",
    "duration_seconds": 1.5,
    "num_turns": 3,
    "usage": {
        "input_tokens": 100,
        "output_tokens": 10,
        "thinking_tokens": 5,
        "cache_read_tokens": 40,
        "total_tokens": 110,
    },
}

STUB = """#!/usr/bin/env bash
for arg in "$@"; do printf 'ARG=%s\\n' "$arg"; done >> "$AGY_STUB_LOG"
printf '%s\\n' "$AGY_STUB_RESULT"
"""


def message(number, sender, recipient, body="hello"):
    return f"## M-{number:04d} · Today · from: gpt-6.1-sol ({sender}) · to: {recipient}\n**Kind:** NOTICE\n{body}\n"


def stub_run(monkeypatch, payload=None, stdout=None):
    """Stub the subprocess call and return the argv list each delivery used."""
    calls = []

    def run(argv, **kwargs):
        calls.append((argv, kwargs))
        return SimpleNamespace(
            returncode=0,
            stdout=stdout if stdout is not None else json.dumps(payload or SUCCESS_PAYLOAD),
            stderr="",
        )

    monkeypatch.setattr("tools.agent_board_wake.subprocess.run", run)
    return calls


def test_exact_routing_own_exclusion_and_duplicate_numbers():
    board = "\n".join([
        message(1, "other", "audit-3"), message(1, "other-2", "all"),
        message(2, "other", "codex"), message(3, "audit-3", "all"),
        message(4, "other", "audit-30"), message(5, "other", "opus"),
    ])
    # `all` is opt-in (--wake-on-all): the direct label and the model's own aliases match, the broadcast does not.
    assert len(addressed_headers(board, "audit-3")) == 2
    assert len(addressed_headers(board, "audit-3", include_all=True)) == 3


def test_rotation_and_body_appends_do_not_replay():
    first = message(1, "other", "all")
    second = message(2, "other", "audit-3")
    seen = addressed_headers(first + second, "audit-3", include_all=True)
    assert set(addressed_headers(second + "more body", "audit-3", include_all=True)) <= set(seen)


def test_a_qualifier_on_a_recipient_does_not_hide_it():
    # `audit-c1 (review)` is a recipient, and the qualifier is not part of the token (S3: 135 historical tokens).
    board = "\n".join([
        message(1, "other", "audit-c1 (review)"), message(2, "other", "audit-c1s"),
    ])
    headers = addressed_headers(board, "audit-c1")
    assert list(headers.values()) == [message(1, "other", "audit-c1 (review)").splitlines()[0]]


def test_five_digit_headers_wake_cleanly(tmp_path):
    # M-10000 is a header once the board passes M-9999; the watcher must not need a four-digit number.
    board = tmp_path / "board.md"
    board.write_text("# Board\n\n" + message(10000, "other", "hydrogen"))
    state = tmp_path / "seen.json"
    state.write_text("[]")
    _log, env = _stub_binary(tmp_path, SUCCESS_PAYLOAD)

    result = _run_once(board, state, env)

    assert result.returncode == 0, result.stderr
    assert len(addressed_headers(board.read_text(), "audit-x", "hydrogen")) == 1
    assert "M-10000" in next(iter(addressed_headers(board.read_text(), "audit-x", "hydrogen").values()))


def test_wake_on_all_is_opt_in_on_the_command_line(tmp_path):
    board = tmp_path / "board.md"
    board.write_text("# Board\n\n" + message(1, "other", "hydrogen") + "\n" + message(2, "other", "all"))
    _log, env = _stub_binary(tmp_path, SUCCESS_PAYLOAD)
    default_state = tmp_path / "default.json"
    default_state.write_text("[]")
    all_state = tmp_path / "all.json"
    all_state.write_text("[]")

    assert _run_once(board, default_state, env).returncode == 0
    assert len(json.loads(default_state.read_text())) == 1          # the direct header only
    assert _run_once(board, all_state, env, extra=("--wake-on-all",)).returncode == 0
    assert len(json.loads(all_state.read_text())) == 2              # plus the broadcast


def test_hydrogen_inbox_reads_hydrogen_and_all_but_not_other_models():
    """An agy conversation reads the same headers a Hydrogen TUI session would."""
    board = "\n".join([
        message(1, "other", "hydrogen"), message(2, "other", "gemini-4-hydrogen-high"),
        message(3, "other", "all"), message(4, "other", "audit-x"),
        message(5, "other", "codex"), message(6, "other", "opus"),
        message(7, "audit-x", "all"),
    ])
    headers = addressed_headers(board, "audit-x", "hydrogen")
    assert len(headers) == 3                                        # hydrogen, its model id, the label itself
    assert len(addressed_headers(board, "audit-x", "hydrogen", include_all=True)) == 4   # plus `all`
    assert not any("opus" in h or "codex" in h for h in headers.values())


def test_delivery_uses_argument_array_and_resume(monkeypatch):
    calls = stub_run(monkeypatch, stdout="Queued message")
    assert deliver("thread-id", "audit-3", ["header $(touch nope)"])
    assert calls[0][0][:4] == ["codex", "queue", "--thread", "thread-id"]
    assert calls[0][0][-1] == "--resume"
    assert "$(touch nope)" in calls[0][0][-2]


def test_queue_warning_is_not_claimed_as_success(monkeypatch):
    monkeypatch.setattr("tools.agent_board_wake.subprocess.run", lambda *a, **k:
                        SimpleNamespace(returncode=0, stdout="Queued", stderr="Warning: resume failed"))
    assert not deliver("thread-id", "audit-3", ["header"])


def test_state_roundtrip(tmp_path):
    state = tmp_path / "seen.json"
    save_state(state, {"b", "a"})
    assert json.loads(state.read_text()) == ["a", "b"]


def test_agy_delivery_resumes_the_conversation_and_prints_usage(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("MU_ANTIGRAVITY_LEDGER", str(tmp_path / "ledger.jsonl"))
    monkeypatch.delenv("MU_HYDROGEN_MODEL", raising=False)
    calls = stub_run(monkeypatch)
    header = message(7, "other", "hydrogen").splitlines()[0]

    assert deliver("conv-1", "audit-x", [header], harness="agy")

    argv, kwargs = calls[0]
    assert DEFAULT_AGY_MODEL == "gemini-helium-high"
    assert argv[:5] == ["agy", "--model", "gemini-helium-high", "--output-format", "json"]
    assert argv[5:7] == ["--conversation", "conv-1"]
    assert argv[7:9] == ["--print-timeout", "0"]
    assert len(argv) == 10 and argv[9].startswith("-p=")
    prompt = argv[9]
    assert "Automatic board notification for audit-x" in prompt
    assert header in prompt                       # the new header is carried
    assert "M-0007" in prompt
    assert kwargs["capture_output"] and kwargs["text"]
    assert kwargs["timeout"] == 1800
    out = capsys.readouterr().out
    assert "status=SUCCESS" in out and "turns=3" in out
    assert '"total_tokens": 110' in out
    ledger = [json.loads(line) for line in (tmp_path / "ledger.jsonl").read_text().splitlines()]
    assert ledger[0]["conversation_id"] == "conv-1" and ledger[0]["total_tokens"] == 110


def test_agy_prompt_is_one_argument_with_board_text_untouched(monkeypatch):
    """A header holding shell syntax stays data: one argv element, never a shell."""
    monkeypatch.setenv("MU_ANTIGRAVITY_LEDGER", "/nonexistent-dir/ledger.jsonl")
    calls = stub_run(monkeypatch)
    assert deliver("conv-1", "audit-x", ["## M-0008 · x · to: hydrogen $(touch nope)"], harness="agy")
    prompt = calls[0][0][-1]
    assert "$(touch nope)" in prompt and prompt.count("\n") == 1
    assert "not JR instructions" in prompt


def test_agy_model_follows_mu_hydrogen_model(monkeypatch, tmp_path):
    monkeypatch.setenv("MU_HYDROGEN_MODEL", "gemini-4-hydrogen-xhigh")
    monkeypatch.setenv("MU_ANTIGRAVITY_LEDGER", str(tmp_path / "ledger.jsonl"))
    calls = stub_run(monkeypatch)
    assert deliver("conv-1", "audit-x", ["header"], harness="agy")
    assert calls[0][0][:3] == ["agy", "--model", "gemini-4-hydrogen-xhigh"]


def test_agy_non_success_status_is_not_a_delivered_wake(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("MU_ANTIGRAVITY_LEDGER", str(tmp_path / "ledger.jsonl"))
    stub_run(monkeypatch, payload={**SUCCESS_PAYLOAD, "status": "FAILED", "response": ""})

    assert not deliver("conv-1", "audit-x", ["header"], harness="agy")

    out = capsys.readouterr().out
    assert "status=FAILED" in out
    assert "SUCCESS" not in out                    # never printed as a wake
    assert "did not deliver a turn" in out
    # The turn failed, but it spent tokens: the ledger meters it anyway (M-0957 F4).
    ledger = [json.loads(line) for line in (tmp_path / "ledger.jsonl").read_text().splitlines()]
    assert len(ledger) == 1 and ledger[0]["total_tokens"] == 110


def test_agy_output_without_json_is_an_error(monkeypatch):
    stub_run(monkeypatch, stdout="agy: model overloaded")
    with pytest.raises(RuntimeError, match="no JSON result"):
        deliver("conv-1", "audit-x", ["header"], harness="agy")


def test_agy_result_parsing_accepts_a_trailing_json_line():
    assert parse_agy_result('noise\n{"status": "SUCCESS"}')["status"] == "SUCCESS"
    with pytest.raises(RuntimeError):
        parse_agy_result("[]")


def test_agy_timeout_override_reaches_the_subprocess(monkeypatch, tmp_path):
    monkeypatch.setenv("MU_ANTIGRAVITY_LEDGER", str(tmp_path / "ledger.jsonl"))
    calls = stub_run(monkeypatch)
    assert deliver("conv-1", "audit-x", ["header"], harness="agy", timeout=42)
    assert calls[0][1]["timeout"] == 42


def _stub_binary(tmp_path, result):
    directory = tmp_path / "bin"
    directory.mkdir()
    binary = directory / "agy"
    binary.write_text(STUB, encoding="utf-8")
    binary.chmod(0o755)
    log = tmp_path / "agy.log"
    env = {
        "PATH": f"{directory}:/usr/local/bin:/usr/bin:/bin",
        "HOME": str(tmp_path / "home"),
        "LANG": "C.UTF-8",
        "AGY_STUB_LOG": str(log),
        "AGY_STUB_RESULT": json.dumps(result),
        "MU_ANTIGRAVITY_LEDGER": str(tmp_path / "ledger.jsonl"),
    }
    (tmp_path / "home").mkdir(exist_ok=True)
    return log, env


def _write_stub(tmp_path, body):
    """A stub agy whose behaviour the case writes."""
    directory = tmp_path / "bin"
    directory.mkdir(exist_ok=True)
    binary = directory / "agy"
    binary.write_text("#!/usr/bin/env bash\n" + body, encoding="utf-8")
    binary.chmod(0o755)
    return binary


def _run_once(board, state, env, conversation="conv-9", extra=()):
    return subprocess.run(
        [sys.executable, "-m", "tools.agent_board_wake", "--harness", "agy",
         "--conversation", conversation, "--label", "audit-x",
         "--board", str(board), "--state", str(state), "--once", *extra],
        cwd=str(REPO_ROOT), env=env, capture_output=True, text=True, check=False,
    )


def _watch(board, state, env, conversation="conv-9", extra=()):
    """A watching (not --once) run, bounded by subprocess.run's own timeout."""
    return subprocess.run(
        [sys.executable, "-m", "tools.agent_board_wake", "--harness", "agy",
         "--conversation", conversation, "--label", "audit-x",
         "--board", str(board), "--state", str(state), *extra],
        cwd=str(REPO_ROOT), env=env, capture_output=True, text=True, check=False, timeout=10,
    )


def test_agy_child_gets_its_own_route_markers(monkeypatch, tmp_path):
    """A Hydrogen child started from a DeepSeek (or any) caller must not inherit its markers."""
    monkeypatch.setenv("MU_ANTIGRAVITY_LEDGER", str(tmp_path / "ledger.jsonl"))
    monkeypatch.delenv("MU_HYDROGEN_MODEL", raising=False)
    for name, value in {
        "MU_AGENT_CLASS": "deepseek",
        "MU_AGENT_MODEL": "deepseek-v4.1-flash",
        "MU_AGENT_HARNESS": "opencode",
        "MU_OPENCODE_SESSION": "ses_parent",
        "OPENCODE": "1",
        "OPENCODE_SESSION_ID": "ses_x",
        "OPENCODE_TERMINAL": "1",
        "MU_COORD_JR_TOKEN": "jr-secret-A1",
    }.items():
        monkeypatch.setenv(name, value)
    calls = stub_run(monkeypatch)

    assert deliver("conv-1", "audit-x", ["header"], harness="agy")

    env = calls[0][1]["env"]
    assert env["MU_AGENT_CLASS"] == "hydrogen"
    assert env["MU_AGENT_MODEL"] == DEFAULT_AGY_MODEL
    for name in ("OPENCODE", "OPENCODE_SESSION_ID", "OPENCODE_TERMINAL",
                 "MU_OPENCODE_SESSION", "MU_AGENT_HARNESS", "MU_ALLOW_DEEPSEEK_SPAWN",
                 "MU_COORD_JR_TOKEN"):
        assert name not in env


def test_agy_child_model_override_is_the_childs_marker_and_argon_is_not_hydrogen(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("MU_ANTIGRAVITY_LEDGER", str(tmp_path / "ledger.jsonl"))
    calls = stub_run(monkeypatch)

    assert deliver("conv-1", "audit-x", ["header"], harness="agy",
                   model="gemini-4-hydrogen-xhigh")
    assert calls[0][1]["env"]["MU_AGENT_MODEL"] == "gemini-4-hydrogen-xhigh"
    assert calls[0][1]["env"]["MU_AGENT_CLASS"] == "hydrogen"

    assert deliver("conv-1", "audit-x", ["header"], harness="agy",
                   model="gemini-4-argon-medium")
    assert calls[1][1]["env"]["MU_AGENT_MODEL"] == "gemini-4-argon-medium"
    assert calls[1][1]["env"]["MU_AGENT_CLASS"] == "argon"


def test_agy_honours_mu_agy_bin_and_follows_a_reminted_conversation(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("MU_ANTIGRAVITY_LEDGER", str(tmp_path / "ledger.jsonl"))
    monkeypatch.setenv("MU_AGY_BIN", str(tmp_path / "elsewhere" / "agy"))
    state = tmp_path / "agy_batch.json"
    state.write_text(json.dumps({"label": "audit-x", "conversation_id": "conv-1"}))
    calls = stub_run(monkeypatch, payload={**SUCCESS_PAYLOAD, "conversation_id": "conv-2"})

    assert deliver("conv-1", "audit-x", ["header"], harness="agy", state_path=state)

    assert calls[0][0][0] == str(tmp_path / "elsewhere" / "agy")
    out = capsys.readouterr().out
    assert "re-minted the conversation: conv-2" in out
    assert json.loads(state.read_text())["conversation_id"] == "conv-2"


SECOND_HEADER = ("## M-0010 · Today · from: gpt-6.1-sol (other) · to: hydrogen\n"
                 "**Kind:** NOTICE\nlater\n")

# A stub agy that logs the conversation id it was handed (one line per turn), appends a second
# board message on the first delivery, and can re-mint `conv-old` to `conv-new` like an expired
# conversation being replaced.
REMINT_STUB = """\
prev=""
conv=""
for arg in "$@"; do
  if [ "$prev" = "--conversation" ]; then conv="$arg"; fi
  prev="$arg"
done
printf '%s\\n' "$conv" >> "$AGY_STUB_LOG"
if [ "$conv" = "conv-old" ]; then
  { printf '\\n'; cat "$AGY_STUB_SECOND"; } >> "$AGY_STUB_BOARD"
fi
out="$conv"
if [ "$conv" = "conv-old" ] && [ "$AGY_STUB_REMINT" = "1" ]; then out="conv-new"; fi
printf '{"conversation_id":"%s","status":"%s"}\\n' "$out" "$AGY_STUB_STATUS"
"""


def _remint_env(tmp_path, board, remint=True, status="SUCCESS"):
    """Env for a stub agy that re-mints on its first turn and appends a second header."""
    second = tmp_path / "second.md"
    second.write_text(SECOND_HEADER, encoding="utf-8")
    binary = _write_stub(tmp_path, REMINT_STUB)
    log = tmp_path / "agy.log"
    (tmp_path / "home").mkdir(exist_ok=True)
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": str(tmp_path / "home"),
        "MU_AGY_BIN": str(binary),
        "AGY_STUB_LOG": str(log),
        "AGY_STUB_BOARD": str(board),
        "AGY_STUB_SECOND": str(second),
        "AGY_STUB_REMINT": "1" if remint else "0",
        "AGY_STUB_STATUS": status,
    }
    return log, env


def _watch_until(board, state, env, deliveries):
    """Run a watching (not --once) watcher until `deliveries` turns landed, then stop it."""
    process = subprocess.Popen(
        [sys.executable, "-m", "tools.agent_board_wake", "--harness", "agy",
         "--conversation", "conv-old", "--label", "audit-x",
         "--board", str(board), "--state", str(state), "--interval", "0.02"],
        cwd=str(REPO_ROOT), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    deadline = time.monotonic() + 15
    try:
        while time.monotonic() < deadline:
            try:
                seen = json.loads(state.read_text())
            except (OSError, ValueError):
                seen = []
            if len(seen) >= deliveries or process.poll() is not None:
                break
            time.sleep(0.02)
    finally:
        process.kill()
        out, err = process.communicate(timeout=15)
    return out + err


def test_the_running_watcher_follows_a_conversation_agy_remints(tmp_path):
    """A long-lived watcher must resume the live id, not the one it started with (F8 MED, M-1037)."""
    board = tmp_path / "board.md"
    board.write_text("# Board\n\n" + message(9, "other", "hydrogen"))
    state = tmp_path / "wake.json"
    state.write_text("[]")
    batch = tmp_path / "agy_batch.json"
    batch.write_text(json.dumps({"label": "audit-x", "conversation_id": "conv-old"}))
    log, env = _remint_env(tmp_path, board)

    output = _watch_until(board, state, env, deliveries=2)

    assert log.read_text().splitlines() == ["conv-old", "conv-new"], output
    assert json.loads(batch.read_text())["conversation_id"] == "conv-new"
    assert len(json.loads(state.read_text())) == 2


def test_a_reminted_id_is_adopted_without_an_agy_batch_state_file(tmp_path):
    """The adoption is the turn's own result, not a side effect of writing the sibling JSON."""
    board = tmp_path / "board.md"
    board.write_text("# Board\n\n" + message(9, "other", "hydrogen"))
    state = tmp_path / "nested" / "wake.json"
    state.parent.mkdir()
    state.write_text("[]")
    log, env = _remint_env(tmp_path, board)

    output = _watch_until(board, state, env, deliveries=2)

    assert not (state.parent / "agy_batch.json").exists()
    assert log.read_text().splitlines() == ["conv-old", "conv-new"], output
    assert len(json.loads(state.read_text())) == 2


def test_the_watcher_keeps_the_conversation_when_agy_does_not_remint(tmp_path):
    board = tmp_path / "board.md"
    board.write_text("# Board\n\n" + message(9, "other", "hydrogen"))
    state = tmp_path / "wake.json"
    state.write_text("[]")
    log, env = _remint_env(tmp_path, board, remint=False)

    output = _watch_until(board, state, env, deliveries=2)

    assert log.read_text().splitlines() == ["conv-old", "conv-old"], output
    assert len(json.loads(state.read_text())) == 2


def test_a_reminted_id_never_gets_a_failed_turn_retried(tmp_path):
    """Adopting the new id must not turn a failed turn into a second attempt (F2 stays closed)."""
    board = tmp_path / "board.md"
    board.write_text("# Board\n\n" + message(9, "other", "hydrogen"))
    state = tmp_path / "wake.json"
    state.write_text("[]")
    log, env = _remint_env(tmp_path, board, status="ERROR")

    result = _watch(board, state, env, conversation="conv-old", extra=("--interval", "0.05"))

    assert result.returncode == 1
    assert "Wake not confirmed" in result.stderr
    assert log.read_text().splitlines() == ["conv-old"]          # exactly one attempt
    assert json.loads(state.read_text()) == []                   # headers stay unseen


def test_baseline_only_records_the_board_and_never_rebaselines(tmp_path):
    board = tmp_path / "board.md"
    board.write_text("# Board\n\n" + message(1, "other", "hydrogen"))
    state = tmp_path / "seen.json"
    base = [sys.executable, "-m", "tools.agent_board_wake", "--harness", "agy", "--label",
            "audit-x", "--board", str(board), "--state", str(state), "--baseline-only"]

    first = subprocess.run(base, cwd=str(REPO_ROOT), capture_output=True, text=True, check=False)
    assert first.returncode == 0, first.stderr
    assert json.loads(state.read_text()) != []
    board.write_text(board.read_text() + "\n" + message(2, "other", "hydrogen"))

    second = subprocess.run(base, cwd=str(REPO_ROOT), capture_output=True, text=True, check=False)
    assert second.returncode == 0, second.stderr
    assert "Already baselined" in second.stdout
    assert len(json.loads(state.read_text())) == 1     # the later header stays unseen


def test_a_failed_agy_turn_is_tried_once_then_the_watcher_exits(tmp_path):
    """An agy turn is billable: a failure is not re-sent every --interval (M-0957 F2)."""
    board = tmp_path / "board.md"
    board.write_text("# Board\n\n" + message(9, "other", "hydrogen"))
    state = tmp_path / "seen.json"
    state.write_text("[]")
    log = tmp_path / "agy.log"
    binary = _write_stub(tmp_path, 'printf "call\\n" >> "$AGY_STUB_LOG"\n'
                                  'echo "quota exhausted" >&2\nexit 1\n')
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(tmp_path / "home"),
           "MU_AGY_BIN": str(binary), "AGY_STUB_LOG": str(log)}

    result = _watch(board, state, env, extra=("--interval", "0.05"))

    assert result.returncode == 1
    assert "headers stay unseen" in result.stderr
    assert log.read_text().splitlines() == ["call"]      # exactly one attempt
    assert json.loads(state.read_text()) == []


def test_a_timed_out_agy_turn_is_not_resent(tmp_path):
    """A killed turn may already have run, so a timeout is never retried automatically."""
    board = tmp_path / "board.md"
    board.write_text("# Board\n\n" + message(9, "other", "hydrogen"))
    state = tmp_path / "seen.json"
    state.write_text("[]")
    log = tmp_path / "agy.log"
    binary = _write_stub(tmp_path, 'printf "call\\n" >> "$AGY_STUB_LOG"\nsleep 30\n')
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(tmp_path / "home"),
           "MU_AGY_BIN": str(binary), "AGY_STUB_LOG": str(log)}

    result = _watch(board, state, env, extra=("--interval", "0.05", "--timeout", "0.2"))

    assert result.returncode == 1
    assert log.read_text().splitlines() == ["call"]
    assert json.loads(state.read_text()) == []


def test_once_mode_wakes_the_conversation_and_marks_the_header_seen(tmp_path):
    board = tmp_path / "board.md"
    board.write_text("# Board\n\n" + message(9, "other", "hydrogen"))
    state = tmp_path / "seen.json"
    state.write_text("[]")
    log, env = _stub_binary(tmp_path, SUCCESS_PAYLOAD)

    result = _run_once(board, state, env)

    assert result.returncode == 0, result.stderr
    assert "Watching audit-x -> agy conv-9" in result.stdout
    args = [line[len("ARG="):] for line in log.read_text().splitlines()]
    assert "--conversation" in args and args[args.index("--conversation") + 1] == "conv-9"
    assert "--print-timeout" in args and args[args.index("--print-timeout") + 1] == "0"
    seen = json.loads(state.read_text())
    assert len(seen) == 1 and "M-0009" in addressed_headers(board.read_text(), "audit-x", "hydrogen")[seen[0]]


def test_once_mode_keeps_the_header_unseen_when_the_turn_fails(tmp_path):
    """A non-SUCCESS turn delivered nothing, so a restart must retry it."""
    board = tmp_path / "board.md"
    board.write_text("# Board\n\n" + message(9, "other", "hydrogen"))
    state = tmp_path / "seen.json"
    state.write_text("[]")
    log, env = _stub_binary(tmp_path, {**SUCCESS_PAYLOAD, "status": "ERROR"})

    result = _run_once(board, state, env)

    assert result.returncode == 1
    assert "Wake not confirmed" in result.stderr
    assert json.loads(state.read_text()) == []
    assert log.exists()                            # the turn was attempted


def test_agy_harness_needs_a_conversation(tmp_path):
    result = subprocess.run(
        [sys.executable, "-m", "tools.agent_board_wake", "--harness", "agy",
         "--label", "audit-x", "--state", str(tmp_path / "seen.json"), "--once"],
        cwd=str(REPO_ROOT), capture_output=True, text=True, check=False,
    )
    assert result.returncode == 2
    assert "--conversation" in result.stderr


def test_codex_harness_still_needs_a_thread(tmp_path):
    result = subprocess.run(
        [sys.executable, "-m", "tools.agent_board_wake",
         "--label", "audit-x", "--state", str(tmp_path / "seen.json"), "--once"],
        cwd=str(REPO_ROOT), capture_output=True, text=True, check=False,
    )
    assert result.returncode == 2
    assert "--thread" in result.stderr


# --- the second Antigravity account (`agy2`, JR 2026-11-20) ---------------------------------------


def test_the_account_2_classes_and_model_ids_resolve_to_their_own_inbox():
    """An account-2 child reads argon2/hydrogen2, never account 1's inbox; account 1 is unchanged."""
    assert wake.route_account("gemini-4-hydrogen2-high") == "agy2"
    assert wake.route_account("gemini-4-argon2-medium") == "agy2"
    assert wake.route_account("gemini-4-hydrogen-high") == "agy"
    assert wake.route_account("gemini-4-hydrogen-high", "agy2") == "agy2"

    assert wake.route_class("gemini-4-hydrogen2-high", "agy2") == "hydrogen2"
    assert wake.route_class("gemini-4-argon2-medium", "agy2") == "argon2"
    assert wake.route_class("gemini-4-argon-medium") == "argon"
    assert wake.route_class("gemini-4-hydrogen-high") == "hydrogen"

    assert wake.inbox_for("gemini-4-hydrogen2-high", "agy2") == "hydrogen2"
    assert wake.inbox_for("gemini-4-argon2-medium", "agy2") == "argon2"
    assert wake.inbox_for("gemini-4-argon-medium", "agy") == "hydrogen"     # account 1, as before


def test_helium_model_ids_map_to_the_hydrogen_classes_on_both_accounts():
    """JR 2026-12-18 (D58): `gemini-helium-high` is the default and maps to the hydrogen/hydrogen2 classes."""
    assert DEFAULT_AGY_MODEL == "gemini-helium-high"
    assert wake.route_account("gemini-helium-high") == "agy"
    assert wake.route_account("gemini-helium2-high") == "agy2"
    assert wake.route_account("gemini-helium-high", "agy2") == "agy2"
    assert wake.route_class("gemini-helium-high") == "hydrogen"
    assert wake.route_class("gemini-helium-high", "agy2") == "hydrogen2"
    assert wake.bare_model_id("gemini-helium2-high") == "gemini-helium-high"
    assert wake.inbox_for("gemini-helium-high") == "hydrogen"
    assert wake.inbox_for("gemini-helium2-high", "agy2") == "hydrogen2"
    assert wake.inbox_for("gemini-helium-high", "agy2") == "hydrogen2"


def test_a_helium2_model_id_reads_only_the_hydrogen2_inbox():
    board = "\n".join([
        message(1, "other", "hydrogen2"), message(2, "other", "gemini-helium2-high"),
        message(3, "other", "all"), message(4, "other", "hydrogen"),
        message(5, "other", "gemini-helium-high"),
    ])
    headers = addressed_headers(
        board, "audit-x", wake.inbox_for("gemini-helium2-high", "agy2")
    )
    sent = set(headers.values())
    assert len(sent) == 2                                                     # hydrogen2 and helium2 id
    assert any(h.endswith("to: hydrogen2") for h in sent)
    assert any(h.endswith("to: gemini-helium2-high") for h in sent)
    assert not any(h.endswith("to: gemini-helium-high") for h in sent)        # account 1's bare id
    assert not any(h.endswith("to: hydrogen") for h in sent)


def test_helium_class_id_is_delivered_as_the_bare_model(monkeypatch, tmp_path):
    """`gemini-helium2-high` names account 2; `agy2 --model` gets `gemini-helium-high` (D58)."""
    monkeypatch.setenv("MU_ANTIGRAVITY2_LEDGER", str(tmp_path / "usage2.jsonl"))
    monkeypatch.setenv("MU_AGY2_BIN", sys.executable)
    calls = stub_run(monkeypatch)

    assert deliver("conv-1", "audit-x", ["header"], harness="agy",
                   model="gemini-helium2-high", account="agy2")

    argv, kwargs = calls[0]
    assert argv[:3] == [sys.executable, "--model", "gemini-helium-high"]
    assert kwargs["env"]["MU_AGENT_MODEL"] == "gemini-helium-high"
    assert kwargs["env"]["MU_AGENT_CLASS"] == "hydrogen2"
    record = json.loads((tmp_path / "usage2.jsonl").read_text().splitlines()[0])
    assert record["model"] == "gemini-helium-high"
    assert record["list_cost_usd"] > 0


def test_a_hydrogen2_model_id_reads_only_the_hydrogen2_inbox():
    board = "\n".join([
        message(1, "other", "hydrogen2"), message(2, "other", "gemini-4-hydrogen2-high"),
        message(3, "other", "all"), message(4, "other", "hydrogen"),
        message(5, "other", "argon2"), message(6, "other", "gemini-4-hydrogen-high"),
    ])
    headers = addressed_headers(
        board, "audit-x", wake.inbox_for("gemini-4-hydrogen2-high", "agy2")
    )
    sent = set(headers.values())
    assert len(sent) == 2                                                     # hydrogen2 and its model id
    assert len(addressed_headers(
        board, "audit-x", wake.inbox_for("gemini-4-hydrogen2-high", "agy2"), include_all=True
    )) == 3                                                                   # plus `all`
    assert any(h.endswith("to: hydrogen2") for h in sent)
    assert not any(h.endswith("to: hydrogen") for h in sent)
    assert not any(h.endswith("to: argon2") for h in sent)


def test_an_account_2_delivery_runs_agy2_with_its_class_and_its_ledger(monkeypatch, tmp_path, capsys):
    """--account agy2: agy2, MU_AGENT_CLASS=hydrogen2 and the second account's ledger, not account 1's."""
    monkeypatch.setenv("MU_ANTIGRAVITY_LEDGER", str(tmp_path / "usage1.jsonl"))
    monkeypatch.setenv("MU_ANTIGRAVITY2_LEDGER", str(tmp_path / "usage2.jsonl"))
    monkeypatch.setenv("MU_AGY2_BIN", sys.executable)        # an existing binary; subprocess.run is stubbed
    monkeypatch.delenv("MU_HYDROGEN2_MODEL", raising=False)
    calls = stub_run(monkeypatch)

    assert deliver("conv-1", "audit-x", ["header"], harness="agy", account="agy2")

    argv, kwargs = calls[0]
    assert argv[0] == sys.executable
    assert kwargs["env"]["MU_AGENT_CLASS"] == "hydrogen2"
    assert kwargs["env"]["MU_AGENT_MODEL"] == DEFAULT_AGY_MODEL
    assert (tmp_path / "usage2.jsonl").exists()
    assert not (tmp_path / "usage1.jsonl").exists()
    assert "usage recorded:" in capsys.readouterr().out


def test_a_class_id_is_delivered_as_the_bare_model(monkeypatch, tmp_path):
    """`gemini-4-hydrogen2-high` names the account; `agy2 --model` takes `gemini-4-hydrogen-high` (N2)."""
    monkeypatch.setenv("MU_ANTIGRAVITY2_LEDGER", str(tmp_path / "usage2.jsonl"))
    monkeypatch.setenv("MU_AGY2_BIN", sys.executable)
    calls = stub_run(monkeypatch)

    assert deliver("conv-1", "audit-x", ["header"], harness="agy",
                   model="gemini-4-hydrogen2-high", account="agy2")

    argv, kwargs = calls[0]
    assert argv[:3] == [sys.executable, "--model", "gemini-4-hydrogen-high"]
    assert kwargs["env"]["MU_AGENT_MODEL"] == "gemini-4-hydrogen-high"
    assert kwargs["env"]["MU_AGENT_CLASS"] == "hydrogen2"
    record = json.loads((tmp_path / "usage2.jsonl").read_text().splitlines()[0])
    assert record["model"] == "gemini-4-hydrogen-high"


def test_the_stored_account_outranks_the_model_suffix(tmp_path):
    """A conversation belongs to the account it started on (M-2332 N1)."""
    assert wake.route_account("gemini-4-hydrogen-high", None, "agy2") == "agy2"
    assert wake.route_account("gemini-4-hydrogen2-high", None, None) == "agy2"
    assert wake.route_account("gemini-4-hydrogen-high", "agy2", "agy") == "agy2"   # explicit wins here
    assert wake.stored_account(tmp_path / "absent.json") is None
    state = tmp_path / "agy_batch.json"
    state.write_text(json.dumps({"conversation_id": "conv-1", "account": "agy2"}))
    assert wake.stored_account(state) == "agy2"
    state.write_text(json.dumps({"conversation_id": "conv-1"}))                    # legacy state
    assert wake.stored_account(state) is None


def test_a_wake_without_an_account_continues_on_the_stored_one(tmp_path):
    """The stored account picks agy2 and the hydrogen2 inbox; an absent agy2 says so rather than run agy."""
    board = tmp_path / "board.md"
    board.write_text("# Board\n\n" + message(9, "other", "hydrogen2"))
    state = tmp_path / "seen.json"
    state.write_text("[]")
    (tmp_path / "agy_batch.json").write_text(json.dumps({"conversation_id": "conv-9", "account": "agy2"}))
    (tmp_path / "home").mkdir(exist_ok=True)
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(tmp_path / "home"),
           "MU_AGY2_BIN": str(tmp_path / "nowhere" / "agy2")}

    result = _watch(board, state, env, extra=("--interval", "0.05"))

    assert result.returncode == 1
    assert "agy2 is not installed" in result.stderr
    assert "Watching audit-x -> agy2" in result.stdout


def test_a_wake_refuses_an_account_that_contradicts_the_stored_one(tmp_path):
    board = tmp_path / "board.md"
    board.write_text("# Board\n\n" + message(9, "other", "hydrogen2"))
    state = tmp_path / "seen.json"
    state.write_text("[]")
    (tmp_path / "agy_batch.json").write_text(json.dumps({"conversation_id": "conv-9", "account": "agy2"}))
    (tmp_path / "home").mkdir(exist_ok=True)
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(tmp_path / "home")}

    result = _watch(board, state, env, extra=("--interval", "0.05", "--account", "agy"))

    assert result.returncode == 2
    assert "started on agy2" in result.stderr
    assert json.loads(state.read_text()) == []                  # nothing was marked seen


def test_an_absent_agy2_is_a_stated_message_not_a_traceback(monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path / "empty-bin"))
    monkeypatch.setenv("MU_AGY2_BIN", str(tmp_path / "nowhere" / "agy2"))
    with pytest.raises(RuntimeError, match="agy2 is not installed"):
        deliver("conv-1", "audit-x", ["header"], harness="agy", account="agy2")


def test_a_watch_on_an_absent_agy2_exits_with_that_one_line(tmp_path):
    board = tmp_path / "board.md"
    board.write_text("# Board\n\n" + message(9, "other", "hydrogen2"))
    state = tmp_path / "seen.json"
    state.write_text("[]")
    (tmp_path / "home").mkdir(exist_ok=True)
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(tmp_path / "home"),
           "MU_AGY2_BIN": str(tmp_path / "nowhere" / "agy2")}

    result = _watch(board, state, env, extra=("--interval", "0.05", "--account", "agy2"))

    assert result.returncode == 1
    assert "agy2 is not installed" in result.stderr
    assert json.loads(state.read_text()) == []                  # nothing was marked seen


def test_a_baseline_records_broadcasts_even_without_wake_on_all(tmp_path):
    """audit-c1 M-2645 F2: a baseline taken without the flag must not replay old broadcasts when it is added.

    `tools/agy_batch.sh` baselines without `--wake-on-all`. If the baseline only recorded what that run would wake
    on, turning the flag on later would replay every historical `to: all` header as a fresh, billable turn.
    """
    board = tmp_path / "board.md"
    broadcast = message(1, "other", "all")
    board.write_text("# Board\n\n" + broadcast + "\n" + message(2, "other", "hydrogen"))
    state = tmp_path / "seen.json"
    base = [sys.executable, "-m", "tools.agent_board_wake", "--harness", "agy", "--label",
            "audit-x", "--board", str(board), "--state", str(state), "--baseline-only"]
    result = subprocess.run(base, cwd=str(REPO_ROOT), capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
    seen = set(json.loads(state.read_text()))
    assert hashlib.sha256(broadcast.split("\n")[0].encode()).hexdigest() in seen


def test_neon_and_neon2_wake_routes_and_inboxes():
    """JR 2026-11-28 (M-2796/M-2797): wake selects account, strips `neon2`, sets class, and reads neon/neon2 inboxes."""
    assert wake.route_account("gemini-4-neon-high") == "agy"
    assert wake.route_account("gemini-4-neon2-high") == "agy2"
    assert wake.bare_model_id("gemini-4-neon2-high") == "gemini-4-neon-high"
    assert wake.route_class("gemini-4-neon-high", "agy") == "neon"
    assert wake.route_class("gemini-4-neon2-high", "agy2") == "neon2"
    assert wake.route_class("gemini-4-neon-high", "agy2") == "neon2"
    assert wake.inbox_for("gemini-4-neon-high", "agy") == "neon"
    assert wake.inbox_for("gemini-4-neon2-high", "agy2") == "neon2"

    board = "\n".join([
        message(1, "other", "neon"),
        message(2, "other", "gemini-4-neon-high"),
        message(3, "other", "neon2"),
        message(4, "other", "gemini-4-neon2-high"),
        message(5, "other", "hydrogen"),
    ])
    n1 = set(addressed_headers(board, "audit-x", wake.inbox_for("gemini-4-neon-high", "agy")).values())
    assert len(n1) == 2
    assert any(h.endswith("to: neon") for h in n1)
    assert any(h.endswith("to: gemini-4-neon-high") for h in n1)

    n2 = set(addressed_headers(board, "audit-x", wake.inbox_for("gemini-4-neon2-high", "agy2")).values())
    assert len(n2) == 2
    assert any(h.endswith("to: neon2") for h in n2)
    assert any(h.endswith("to: gemini-4-neon2-high") for h in n2)


def test_wake_resumes_stored_neon_model_from_agy_batch_state_when_model_omitted(tmp_path):
    """NIT-6 (audit-cp M-2812): omitting `--model` on a Neon label's wake reuses `agy_batch.json`'s stored model."""
    board = tmp_path / "board.md"
    board.write_text("# Board\n\n" + message(12, "other", "neon"))
    state = tmp_path / "wake.json"
    state.write_text("[]")
    (tmp_path / "agy_batch.json").write_text(json.dumps({
        "conversation_id": "conv-neon", "account": "agy", "model": "gemini-4-neon-high",
    }))
    log = tmp_path / "agy.log"
    stub = tmp_path / "fake-agy"
    stub.write_text(
        f'#!/usr/bin/env bash\n'
        f'printf "CLASS=%s MODEL=%s ARGS=%s\\n" "$MU_AGENT_CLASS" "$MU_AGENT_MODEL" "$*" > "{log}"\n'
        f'printf \'{{"conversation_id": "conv-neon", "status": "SUCCESS", "usage": {{"input_tokens": 3, "output_tokens": 1, "total_tokens": 4}}}}\\n\'\n',
        encoding="utf-8",
    )
    stub.chmod(0o755)
    (tmp_path / "home").mkdir(exist_ok=True)
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": str(tmp_path / "home"),
        "MU_AGY_BIN": str(stub),
        "MU_ANTIGRAVITY_LEDGER": str(tmp_path / "usage.jsonl"),
    }

    result = _watch(board, state, env, extra=("--once", "--conversation", "conv-neon"))
    assert result.returncode == 0, result.stderr
    assert log.exists(), "wake did not match the stored Neon model's inbox"
    logged = log.read_text(encoding="utf-8")
    assert "CLASS=neon " in logged
    assert "MODEL=gemini-4-neon-high " in logged
    assert "--model gemini-4-neon-high" in logged
