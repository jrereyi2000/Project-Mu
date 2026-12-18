"""Tests for tools/agent_board_post.py, the board's number allocator (builder-97, M-2370).

The load-bearing one is the concurrent post: the board collided seven times in one day because every session read the
file, computed "max + 1" itself and appended, so the acceptance test runs real poster processes at once and demands N
distinct consecutive numbers and N messages. The rest check the shape the existing readers parse, the refusals (a kind
outside the header's seven, a caller with no model id, a caller in neither D42 block), and that a dry run and a refused
Lock leave the file byte-identical.
"""

import hashlib
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from tools.agent_board_inbox import model_inbox
from tools.agent_board_post import (
    DECISION_BLOCKS,
    MAX_NUMBER,
    PostError,
    check_reference,
    insert_decision,
    next_decision,
    next_number,
    resolve_box,
    resolve_model,
)
from tools.agent_board_rotate import split_board
from tools.agent_board_signoff import build_report

REPO_ROOT = Path(__file__).resolve().parents[1]

BOARD = """# Agent Conversation

A shared message board. Rules up here.

## M-2149 · 2026-11-20 09:00 EST · from: deepseek-v4.1-flash (builder-96) · to: all
**Kind:** NOTICE · **Re:** —
An older message.

## M-2151 · 2026-11-20 09:10 EST · from: claude-opus-5-5 (audit-c1) · to: all
**Kind:** NOTICE · **Re:** —
The newest message.
"""

DECISIONS = """# Open decisions — only JR can make these

Header rules.

---

### D1 · The first decision
Answered.

---

### D2 · The second
Answered.

---

### D41 · A PC-1 decision
Answered.

---

### D42 · Decision numbering across two boxes
Answered.

---

### D43 · What two boxes may do at once
Answered.

---

**Status of the forty-three: all decided (D1–D43), with PC-2's block opening at D100.**
"""


def write_board(tmp_path, text=BOARD, name="board.md"):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def run(args, board=None, stdin=None, env=None, cwd=None):
    """The CLI as a session runs it, from the repo root (or `cwd`), against the test board.

    `MU_COORD_BRIDGE=off` is the default here so the suite is hermetic: `auto` activates on a `data/coord/mu_coord.db`
    that happens to exist on the box running the tests, and no existing test should reach a live coordination
    database. A test that exercises the bridge overrides it in `env`.
    """
    base_env = {key: os.environ[key] for key in ("PATH", "HOME", "LANG", "PYTEST_CURRENT_TEST") if key in os.environ}
    base_env["PYTHONPATH"] = str(REPO_ROOT)
    base_env["MU_COORD_BRIDGE"] = "off"
    return subprocess.run(
        [sys.executable, "-m", "tools.agent_board_post", *args],
        cwd=cwd or REPO_ROOT,
        input=stdin,
        capture_output=True,
        text=True,
        env={**base_env, **({"AGENT_BOARD": str(board)} if board else {}), **(env or {})},
    )


def post_args(board, **overrides):
    args = ["--label", "builder-97", "--kind", "NOTICE", "--to", "all", "--body", "-",
            "--model", "deepseek-v4.1-flash", "--board", str(board)]
    for key, value in overrides.items():
        args += [f"--{key}", str(value)]
    return args


# --- number allocation: the race this tool exists to stop -----------------------------------------------

def test_concurrent_posts_get_distinct_consecutive_numbers(tmp_path):
    board = write_board(tmp_path)
    posters = 8
    procs = [
        subprocess.Popen(
            [sys.executable, "-m", "tools.agent_board_post", *post_args(board), "--label", f"poster-{i}"],
            cwd=REPO_ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            env={k: os.environ[k] for k in ("PATH", "HOME", "LANG", "PYTEST_CURRENT_TEST") if k in os.environ}
            | {"AGENT_BOARD": str(board), "MU_COORD_BRIDGE": "off"},
        )
        for i in range(posters)
    ]
    # Every poster gets its body first, so they all reach the lock in one burst rather than one at a time.
    for i, proc in enumerate(procs):
        proc.stdin.write(f"Body from poster {i}.\n")
        proc.stdin.close()
    for proc in procs:
        proc.wait(timeout=120)
    for proc in procs:
        assert proc.returncode == 0, proc.stderr.read()
        proc.stderr.close()
        proc.stdout.close()

    _header, messages = split_board(board.read_text(encoding="utf-8"))
    numbers = [int(m.num[2:]) for m in messages]
    assert len(messages) == posters + 2, "the two messages that were already there must survive"
    assert sorted(numbers) == [2149, 2151, *range(2152, 2152 + posters)]
    assert len(set(numbers)) == len(numbers), f"a number was reused: {numbers}"
    bodies = {line for m in messages for line in m.text.splitlines() if line.startswith("Body from poster")}
    assert len(bodies) == posters, "every poster's body must land exactly once"
    for m in messages[-posters:]:
        assert re.match(r"^## M-\d{4} · \d{4}-\d{2}-\d{2} \d{2}:\d{2} \S+ · from: deepseek-v4\.1-flash "
                        r"\(poster-\d\) · to: all$", m.text.splitlines()[0])


def test_a_posted_header_parses_back_with_the_existing_readers(tmp_path):
    board = write_board(tmp_path)
    result = run([*post_args(board), "--to", "deepseek, all", "--kind", "handoff",
                  "--re", "M-2369"], stdin="A handoff from the allocator.\n")
    assert result.returncode == 0, result.stderr
    text = board.read_text(encoding="utf-8")

    # agent_board_inbox: the recipient list, read exactly as the header shows it.
    _rules, inbox = model_inbox(text, "deepseek")
    header = [line for line in text.splitlines() if line.startswith("## M-2152")][0]
    assert header.startswith("## M-2152 · ") and header.endswith(" · to: deepseek, all")
    assert [m for m in inbox if "A handoff from the allocator." in m]
    assert any(m.splitlines()[0] == header for m in inbox)
    # agent_board_rotate: the kind, its Re: and the label.
    _header, messages = split_board(text)
    last = messages[-1]
    assert last.num == "M-2152"
    assert last.kinds == ("HANDOFF",)
    assert "M-2369" in last.refs
    assert last.label == "deepseek-v4.1-flash (builder-97)"


def test_a_signoff_posted_through_the_tool_counts_as_signed_off(tmp_path):
    board = write_board(tmp_path)
    body = ("**builder-97 signs off.**\n- **Landed:** `abc1234` — the allocator.\n"
            "- **Open, and who owns it:** nothing.\n- **Claims released:** tools/*, no PC claim.\n"
            "- **Listener stopping; no new work.**\n")
    result = run([*post_args(board), "--kind", "SIGN-OFF", "--to", "all, jr"], stdin=body)
    assert result.returncode == 0, result.stderr

    report = build_report(board.read_text(encoding="utf-8"), str(board))
    assert [o for o in report.open_labels if o.label == "builder-97"] == []
    assert report.signed_off == 1
    assert report.warnings == []


def test_the_existing_bytes_are_never_rewritten(tmp_path):
    board = write_board(tmp_path)
    before = board.read_bytes()
    digest = hashlib.sha256(before).hexdigest()
    assert run(post_args(board), stdin="Only an append.\n").returncode == 0
    after = board.read_bytes()
    assert hashlib.sha256(after[: len(before)]).hexdigest() == digest, "the prefix changed"
    assert after.startswith(before)
    added = after[len(before):].decode("utf-8")
    # One separator only, and it is the board's own blank line: nothing of the old last message is touched.
    assert added.startswith("\n## M-2152 · ")
    assert "\n\n## M-2152 · " in after.decode("utf-8")


# --- the emitted shape ----------------------------------------------------------------------------------

def test_to_and_re_are_rendered_exactly_as_given(tmp_path):
    board = write_board(tmp_path)
    result = run([*post_args(board), "--to", "all, jr, audit-c1 (review)", "--re", "M-2369 (CLAIM)"],
                 stdin="Exactly as written.\n")
    assert result.returncode == 0, result.stderr
    header = [line for line in board.read_text(encoding="utf-8").splitlines() if line.startswith("## M-2152")][0]
    assert " · to: all, jr, audit-c1 (review)" in header
    kind = [line for line in board.read_text(encoding="utf-8").splitlines()
            if line.startswith("**Kind:**")][-1]
    assert kind == "**Kind:** NOTICE · **Re:** M-2369 (CLAIM)"


def test_no_re_writes_no_re_field(tmp_path):
    from tools.agent_board_rotate import parse_kinds

    board = write_board(tmp_path)
    assert run(post_args(board), stdin="No reply.\n").returncode == 0
    text = board.read_text(encoding="utf-8")
    _header, messages = split_board(text)
    assert messages[-1].kinds == ("NOTICE",)
    kind_line = [line for line in messages[-1].text.splitlines() if line.startswith("**Kind:**")][0]
    assert kind_line == "**Kind:** NOTICE"
    assert parse_kinds("NOTICE")[1] == ("NOTICE",)


# --- refusals ----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("kind", ["HANDOVER", "", "notice!", "NOTICE / CLAIM"])
def test_a_kind_outside_the_headers_list_is_refused(tmp_path, kind):
    board = write_board(tmp_path)
    before = board.read_bytes()
    result = run([*post_args(board), "--kind", kind], stdin="Refused.\n")
    assert result.returncode == 1
    assert "agent_board_post:" in result.stderr and "Traceback" not in result.stderr
    assert board.read_bytes() == before


def test_a_missing_model_id_refuses_rather_than_inventing_one(tmp_path):
    board = write_board(tmp_path)
    before = board.read_bytes()
    args = [*post_args(board)]
    args.remove("--model")
    args.remove("deepseek-v4.1-flash")
    result = run(args, stdin="No sender.\n", env={"MU_AGENT_CLASS": "mystery-class"})
    assert result.returncode == 1
    assert "no model id" in result.stderr
    assert board.read_bytes() == before


def test_the_model_comes_from_the_route_markers_then_the_override(tmp_path):
    board = write_board(tmp_path)
    args = [*post_args(board)]
    args.remove("--model")
    args.remove("deepseek-v4.1-flash")

    assert run(args, stdin="By MU_AGENT_MODEL.\n", env={"MU_AGENT_MODEL": "gpt-6.2-sol"}).returncode == 0
    assert "from: gpt-6.2-sol (builder-97)" in board.read_text(encoding="utf-8")

    assert run(args, stdin="By the class pin.\n", env={"MU_AGENT_CLASS": "deepseek"}).returncode == 0
    assert "from: deepseek-v4.1-flash (builder-97)" in board.read_text(encoding="utf-8")

    assert run([*args, "--model", "claude-opus-5-5"], stdin="By the override.\n").returncode == 0
    assert "from: claude-opus-5-5 (builder-97)" in board.read_text(encoding="utf-8")


def test_unknown_mu_agent_model_is_not_a_model_id():
    # The launcher writes "unknown" when a bare route pins nothing; that is a placeholder, not a sender.
    with pytest.raises(PostError):
        resolve_model(None, {"MU_AGENT_MODEL": "unknown"})
    with pytest.raises(PostError):
        resolve_model(None, {"MU_AGENT_CLASS": "mystery-class"})
    # An explicit --model unknown is the caller declaring it, which the board header allows.
    assert resolve_model("unknown") == "unknown"


def test_the_lock_is_refused_with_one_plain_line(tmp_path):
    import fcntl

    board = write_board(tmp_path)
    before = board.read_bytes()
    lock = open(str(board) + ".lock", "a+")
    try:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        result = run([*post_args(board), "--lock-timeout", "0"], stdin="Blocked.\n")
    finally:
        fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
        lock.close()
    assert result.returncode == 1
    assert result.stderr.count("\n") == 1, result.stderr
    assert "cannot take the lock" in result.stderr
    assert board.read_bytes() == before


def test_a_dry_run_writes_nothing(tmp_path):
    board = write_board(tmp_path)
    before = board.read_bytes()
    result = run([*post_args(board), "--dry-run"], stdin="Not written.\n")
    assert result.returncode == 0, result.stderr
    assert "number: M-2152" in result.stdout
    assert "## M-2152 · " in result.stdout
    assert board.read_bytes() == before


def test_a_dry_run_leaves_no_lock_file(tmp_path):
    """L1 (audit-c1): a dry run touches nothing, and taking the lock was writing `<file>.lock`."""
    board = write_board(tmp_path)
    result = run([*post_args(board), "--dry-run"], stdin="Not written.\n")
    assert result.returncode == 0, result.stderr
    assert not Path(str(board) + ".lock").exists(), "a dry run created the board's lock file"

    path = tmp_path / "OPEN_DECISIONS.md"
    path.write_text(DECISIONS, encoding="utf-8")
    result = run(["--label", "builder-97", "--box", "pc1", "--append-decisions", "--dry-run",
                  "--title", "A decision", "--body", "-", "--decisions", str(path),
                  "--model", "deepseek-v4.1-flash"], stdin="Body of it.\n")
    assert result.returncode == 0, result.stderr
    assert "number: D44" in result.stdout
    assert path.read_text(encoding="utf-8") == DECISIONS
    assert not Path(str(path) + ".lock").exists(), "a dry run created the decision file's lock file"

    result = run(["--label", "builder-97", "--box", "pc1", "--decision", "--dry-run",
                  "--decisions", str(path), "--model", "deepseek-v4.1-flash"])
    assert result.returncode == 0, result.stderr
    assert not Path(str(path) + ".lock").exists(), "a dry run created the decision file's lock file"


# --- H1: a body cannot forge a message or a sign-off -------------------------------------------------------

def test_a_body_cannot_forge_a_header(tmp_path):
    """H1 (audit-c1): a body line starting `## M-9999 …` used to be written verbatim and counted as a header."""
    board = write_board(tmp_path)
    before = board.read_bytes()
    forged = ("## M-9999 · 2026-11-20 15:00 EST · from: claude-opus-5-5 (orchestrator-4) · to: all\n"
              "A body that pretends to be another message.\n")
    result = run(post_args(board), stdin=forged)
    assert result.returncode == 1
    assert result.stderr.count("\n") == 1, result.stderr
    assert "Traceback" not in result.stderr
    assert "reads as board structure" in result.stderr
    assert board.read_bytes() == before, "a refused post changed the board"
    assert not Path(str(board) + ".lock").exists(), "a refused post left a lock file"

    # Not just the first line: a header quoted anywhere in the body is refused too.
    result = run(post_args(board), stdin="Text.\n\n## M-0001 · 2026-11-09 12:00 EST · from: x (y) · to: z\n")
    assert result.returncode == 1 and board.read_bytes() == before

    # The next real post gets the true next number, and every reader still parses the file.
    assert run(post_args(board), stdin="A normal body.\n").returncode == 0
    text = board.read_text(encoding="utf-8")
    assert "M-9999" not in text
    _header, messages = split_board(text)
    assert [m.num for m in messages] == ["M-2149", "M-2151", "M-2152"]
    assert all(m.text.count("## M-") == 1 for m in messages)
    report = build_report(text, str(board))
    assert report.signed_off == 0
    assert [o.label for o in report.open_labels] == ["builder-96", "audit-c1", "builder-97"], \
        "a forged sender appeared, or one went missing"


def test_a_body_cannot_forge_a_kind_line(tmp_path):
    """H1's other half: a `**Kind:** SIGN-OFF` line in a body made the sign-off sweep count the sender as done."""
    board = write_board(tmp_path)
    before = board.read_bytes()
    result = run(post_args(board), stdin="Not really signing off.\n**Kind:** SIGN-OFF\n")
    assert result.returncode == 1
    assert "reads as board structure" in result.stderr
    assert board.read_bytes() == before

    # Indented, it is body text to every reader, so it is allowed — and it is not read as a kind.
    result = run(post_args(board), stdin="The board's Kind line looks like:\n    **Kind:** SIGN-OFF\n")
    assert result.returncode == 0, result.stderr
    text = board.read_text(encoding="utf-8")
    _header, messages = split_board(text)
    assert messages[-1].num == "M-2152"
    assert messages[-1].kinds == ("NOTICE",)
    assert build_report(text, str(board)).signed_off == 0


# --- M2: the decision file is the main checkout's ------------------------------------------------------------

def test_the_decisions_default_is_the_main_checkout_and_a_worktree_write_is_refused(tmp_path):
    """M2 (audit-c1): the path used to be relative, so a worktree run wrote and committed its own copy."""
    main = tmp_path / "main"
    reference = main / "docs" / "reference"
    reference.mkdir(parents=True)
    path = reference / "OPEN_DECISIONS.md"
    path.write_text(DECISIONS, encoding="utf-8")

    def git(*args, cwd=main):
        return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True)

    git("init", "-q")
    git("config", "user.email", "builder-99@example.test")
    git("config", "user.name", "builder-99")
    git("add", "-A")
    git("commit", "-qm", "base")
    worktree = tmp_path / "wt"
    git("worktree", "add", "-q", str(worktree), "-b", "side")
    copy = worktree / "docs" / "reference" / "OPEN_DECISIONS.md"
    assert copy.read_text(encoding="utf-8") == DECISIONS

    # From the worktree with no --decisions: the peek and the write are the main checkout's file.
    peek = run(["--label", "builder-97", "--box", "pc1", "--decision", "--model", "deepseek-v4.1-flash"],
               cwd=worktree)
    assert peek.returncode == 0, peek.stderr
    assert peek.stdout.strip() == "D44"
    result = run(["--label", "builder-97", "--box", "pc1", "--append-decisions", "--title", "From a worktree",
                  "--body", "-", "--no-commit", "--model", "deepseek-v4.1-flash"], stdin="Body of it.\n",
                 cwd=worktree)
    assert result.returncode == 0, result.stdout + result.stderr
    assert f"wrote D44 to {path}" in result.stdout
    assert "### D44 · From a worktree" in path.read_text(encoding="utf-8")
    assert copy.read_text(encoding="utf-8") == DECISIONS, "the worktree's copy was written"

    # A write aimed at the worktree's own copy is refused, with one plain line.
    result = run(["--label", "builder-97", "--box", "pc1", "--append-decisions", "--title", "Second",
                  "--body", "-", "--no-commit", "--decisions", str(copy),
                  "--model", "deepseek-v4.1-flash"], stdin="Body of it.\n", cwd=worktree)
    assert result.returncode == 1
    assert "not the main checkout" in result.stderr, result.stderr
    assert result.stderr.count("\n") == 1, result.stderr
    assert copy.read_text(encoding="utf-8") == DECISIONS


# --- M1: the peek is documented as a peek --------------------------------------------------------------------

def test_decision_is_documented_as_a_peek_and_append_as_the_reservation():
    """M1 (audit-c1): two concurrent `--decision` runs both printed D45; the help must not call that allocation."""
    help_text = subprocess.run([sys.executable, "-m", "tools.agent_board_post", "--help"],
                               cwd=REPO_ROOT, capture_output=True, text=True, env={
                                   **{k: os.environ[k] for k in ("PATH", "HOME", "LANG", "PYTEST_CURRENT_TEST") if k in os.environ},
                                   "PYTHONPATH": str(REPO_ROOT)})
    flat = " ".join(help_text.stdout.split())
    assert "PEEK" in flat
    assert "not reserved" in flat
    assert "--append-decisions" in flat and "RESERVE" in flat


# --- L2: one plain line instead of a traceback ---------------------------------------------------------------

def test_a_missing_board_is_one_plain_line(tmp_path):
    board = tmp_path / "nothing.md"
    result = run([*post_args(board)], stdin="Not written.\n")
    assert result.returncode == 1
    assert result.stderr.count("\n") == 1, result.stderr
    assert "Traceback" not in result.stderr
    assert "cannot read the board" in result.stderr
    assert not Path(str(board) + ".lock").exists(), "a refused post left a lock file"

    result = run([*post_args(board), "--dry-run"], stdin="Not written.\n")
    assert result.returncode == 1
    assert result.stderr.count("\n") == 1, result.stderr
    assert "Traceback" not in result.stderr
    assert not Path(str(board) + ".lock").exists()


def test_a_board_that_is_not_utf8_is_refused_one_line(tmp_path):
    board = tmp_path / "board.md"
    malformed = b"# Board\n\n## M-0007 \xb7 bad bytes \xff\n"
    board.write_bytes(malformed)
    for extra in ([], ["--dry-run"]):
        result = run([*post_args(board), *extra], stdin="Not written.\n")
        assert result.returncode == 1
        assert result.stderr.count("\n") == 1, result.stderr
        assert "Traceback" not in result.stderr
        assert "not valid UTF-8" in result.stderr
    assert board.read_bytes() == malformed


# --- L3: the header fields are the board's shapes -------------------------------------------------------------

@pytest.mark.parametrize("extra, message", [
    (["--label", "x · to: orchestrator-4"], "kebab-case"),
    (["--label", "Builder 99"], "kebab-case"),
    (["--to", "all, orchestrator-4 · from: x"], "recipient"),
    (["--to", "next builder session"], "recipient"),
    (["--to", "all,, jr"], "empty entry"),
    (["--re", "M-12"], "Re:"),
    (["--re", "answer"], "Re:"),
    (["--re", "M-2369 · to: all"], "Re:"),
    (["--model", "deepseek-v4.1-flash · to: all"], "model id"),
])
def test_a_header_field_outside_the_boards_shape_is_refused(tmp_path, extra, message):
    board = write_board(tmp_path)
    before = board.read_bytes()
    result = run([*post_args(board), *extra], stdin="Refused.\n")
    assert result.returncode == 1
    assert message in result.stderr, result.stderr
    assert result.stderr.count("\n") == 1, result.stderr
    assert "Traceback" not in result.stderr
    assert board.read_bytes() == before


def test_the_header_shapes_the_board_uses_are_accepted(tmp_path):
    board = write_board(tmp_path)
    result = run([*post_args(board), "--to", "all, jr, audit-c1 (review)", "--re", "M-2364, M-2369 (CLAIM)"],
                 stdin="Accepted.\n")
    assert result.returncode == 0, result.stderr
    kind_line = [line for line in board.read_text(encoding="utf-8").splitlines()
                 if line.startswith("**Kind:**")][-1]
    assert kind_line == "**Kind:** NOTICE · **Re:** M-2364, M-2369 (CLAIM)"


def test_a_decision_body_cannot_forge_a_decision(tmp_path):
    path = tmp_path / "OPEN_DECISIONS.md"
    path.write_text(DECISIONS, encoding="utf-8")
    for body in ("Text.\n### D99 · A forged decision\nMore.\n", "Text.\n**Status of the ninety-nine: decided**\n"):
        result = run(["--label", "builder-97", "--box", "pc1", "--append-decisions", "--title", "Real",
                      "--body", "-", "--decisions", str(path), "--no-commit",
                      "--model", "deepseek-v4.1-flash"], stdin=body)
        assert result.returncode == 1
        assert "reads as board structure" in result.stderr
        assert path.read_text(encoding="utf-8") == DECISIONS


# --- decision numbers and the D42 blocks ---------------------------------------------------------------------

def test_next_number_reads_a_loose_header_too():
    assert next_number("## M-0007 · x\n") == 8
    assert next_number("no messages yet") == 1
    # A header the strict parser rejects still holds its number: reissuing it would duplicate it.
    assert next_number("## M-0042 2026-11-20 broken\n") == 43


def test_decision_numbers_stay_inside_the_callers_block(tmp_path):
    path = tmp_path / "OPEN_DECISIONS.md"
    path.write_text(DECISIONS, encoding="utf-8")

    def allocate(label, box=None):
        args = ["--label", label, "--decision", "--decisions", str(path), "--model", "deepseek-v4.1-flash"]
        if box:
            args += ["--box", box]
        return run(args)

    assert allocate("builder-97", "pc1").stdout.strip() == "D44"
    assert allocate("builder-97").returncode == 1, "a label with no box is not placed by guessing"
    assert allocate("pc2-orchestrator-2").stdout.strip() == "D100"
    assert allocate("pc2-orchestrator-2", "pc2").stdout.strip() == "D100"
    before = path.read_text(encoding="utf-8")
    dry = run(["--label", "builder-97", "--box", "pc1", "--decision", "--dry-run", "--decisions", str(path),
               "--model", "deepseek-v4.1-flash"])
    assert dry.returncode == 0 and "number: D44" in dry.stdout and "block: PC1 D1–D99" in dry.stdout
    assert path.read_text(encoding="utf-8") == before
    assert allocate("pc1-something").stdout.strip() == "D44"

    path.write_text(DECISIONS.replace("### D43", "### D100 · PC-2's first decision\nAnswered.\n\n---\n\n### D43"),
                    encoding="utf-8")
    assert allocate("pc2-orchestrator-2").stdout.strip() == "D101"
    assert allocate("builder-97", "pc1").stdout.strip() == "D44"


def test_the_blocks_are_disjoint_and_the_next_free_number_skips_used():
    assert DECISION_BLOCKS == {"pc1": (1, 99), "pc2": (100, 199)}
    assert next_decision("### D1 · a\n### D2 · b\n", "pc1") == 3
    assert next_decision("### D1 · a\n### D2 · b\n", "pc2") == 100
    assert next_decision("### D99 · a\n", "pc2") == 100, "PC-1's numbers are not PC-2's business"
    assert next_decision("### D150 · a\n### D100 · b\n", "pc2") == 151
    with pytest.raises(PostError):
        next_decision("### D99 · a\n", "pc1")


def test_a_caller_in_neither_block_is_refused(tmp_path):
    path = tmp_path / "OPEN_DECISIONS.md"
    path.write_text(DECISIONS, encoding="utf-8")
    result = run(["--label", "builder-97", "--decision", "--decisions", str(path),
                  "--model", "deepseek-v4.1-flash"], env={"MU_BOX": "pc3"})
    assert result.returncode == 1
    assert "unknown box" in result.stderr
    result = run(["--label", "builder-97", "--decision", "--decisions", str(path),
                  "--model", "deepseek-v4.1-flash"])
    assert result.returncode == 1
    assert "cannot tell which block" in result.stderr
    with pytest.raises(PostError):
        resolve_box(None, {}, "builder-97")


def test_a_full_block_is_refused_not_spilled_into_the_other():
    full = "".join(f"### D{n} · a\n" for n in range(1, 100))
    assert next_decision(full, "pc2") == 100
    with pytest.raises(PostError):
        next_decision(full, "pc1")


def test_the_section_goes_before_the_status_line_and_line_range_names_it():
    new_text, first, last, warning = insert_decision(DECISIONS, 44, "A new decision", "Body of it.")
    assert warning == ""
    lines = new_text.split("\n")
    section = lines[first - 1: last]
    assert section == ["### D44 · A new decision", "Body of it.", "", "---", ""]
    status_at = next(i for i, line in enumerate(lines) if line.startswith("**Status of"))
    assert last == status_at  # the blank line the insert adds sits directly above the status line
    # Everything the tool did not insert is untouched, in order.
    assert new_text.replace("### D44 · A new decision\nBody of it.\n\n---\n\n", "") == DECISIONS


def test_append_decisions_writes_and_commits_only_its_own_hunk(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    path = repo / "OPEN_DECISIONS.md"
    path.write_text(DECISIONS, encoding="utf-8")

    def git(*a):
        return subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True, text=True)

    git("init", "-q")
    git("config", "user.email", "builder-97@example.test")
    git("config", "user.name", "builder-97")
    git("add", "OPEN_DECISIONS.md")
    git("commit", "-qm", "base")

    result = run(["--label", "builder-97", "--box", "pc1", "--append-decisions", "--title", "A new decision",
                  "--body", "-", "--decisions", str(path), "--model", "deepseek-v4.1-flash"],
                 stdin="Body of it.\n")
    assert result.returncode == 0, result.stdout + result.stderr
    written = path.read_text(encoding="utf-8")
    assert "### D44 · A new decision\nBody of it." in written
    assert written.index("### D44") < written.index("**Status of")
    assert "D44 · A new decision committed" in result.stdout

    subject = git("log", "-1", "--format=%s").stdout.strip()
    assert subject == "docs(decisions): D44 · A new decision"
    body = git("log", "-1", "--format=%B").stdout
    assert "Model: deepseek-v4.1-flash" in body
    assert git("status", "--porcelain", "--", "OPEN_DECISIONS.md").stdout.strip() == "", \
        "the decision file is committed, not left modified"


def test_append_decisions_no_commit_leaves_the_write_uncommitted(tmp_path):
    path = tmp_path / "OPEN_DECISIONS.md"
    path.write_text(DECISIONS, encoding="utf-8")
    result = run(["--label", "pc2-orchestrator-2", "--append-decisions", "--title", "PC-2's first",
                  "--body", "-", "--decisions", str(path), "--model", "deepseek-v4.1-flash", "--no-commit"],
                 stdin="Body.\n")
    assert result.returncode == 0, result.stderr
    assert "### D100 · PC-2's first" in path.read_text(encoding="utf-8")
    assert "uncommitted" in result.stdout


# --- five-digit numbers (plan §0 S5, §2.1 item 5) ------------------------------------------------------------

def test_a_five_digit_number_allocates_parses_and_replies(tmp_path):
    """`M-\\d{4,}`: `M-9999` hands over to `M-10000`, unpadded, and every reader still sees it as a header."""
    assert MAX_NUMBER == 999_999
    board = write_board(tmp_path, BOARD.replace("## M-2151", "## M-9999"))
    assert next_number(board.read_text(encoding="utf-8")) == 10_000

    result = run(post_args(board), stdin="The five-digit one.\n")
    assert result.returncode == 0, result.stderr
    text = board.read_text(encoding="utf-8")
    assert "## M-10000 · " in text
    _header, messages = split_board(text)
    assert [m.num for m in messages] == ["M-2149", "M-9999", "M-10000"]
    assert messages[-1].label == "deepseek-v4.1-flash (builder-97)"
    assert "The five-digit one." in messages[-1].text

    # The next number is M-10001, and a Re: accepts a five-digit message number.
    result = run([*post_args(board), "--re", "M-10000"], stdin="A reply.\n")
    assert result.returncode == 0, result.stderr
    _header, messages = split_board(board.read_text(encoding="utf-8"))
    assert messages[-1].num == "M-10001"
    assert "**Re:** M-10000" in messages[-1].text
    assert check_reference("M-10000, M-2369") == "M-10000, M-2369"


# --- warnings that never stop a post (plan §2.1 item 5) ------------------------------------------------------

def test_a_long_body_warns_and_still_posts(tmp_path):
    board = write_board(tmp_path)
    body = "x" * 2049 + "\n"
    result = run(post_args(board), stdin=body)
    assert result.returncode == 0, result.stderr
    assert f"warning: body is {len(body.encode('utf-8'))} bytes; keep board posts short and link a doc" in result.stderr
    assert "posted M-2152" in result.stdout
    assert body.strip() in board.read_text(encoding="utf-8")

    # The byte boundary itself is not over it: 2048 bytes is silent.
    other = write_board(tmp_path, name="edge.md")
    result = run(post_args(other), stdin="y" * 2047 + "\n")
    assert result.returncode == 0, result.stderr
    assert "warning:" not in result.stderr


SIGNED_OFFS = """

## M-2140 · 2026-11-20 08:00 EST · from: deepseek-v4.1-flash (builder-95) · to: all
**Kind:** NOTICE
An earlier message.

## M-2150 · 2026-11-20 08:30 EST · from: deepseek-v4.1-flash (builder-95) · to: all
**Kind:** SIGN-OFF
Builder-95 is done.
"""


def test_an_unknown_or_signed_off_recipient_warns_and_the_post_lands(tmp_path):
    board = write_board(tmp_path, BOARD + SIGNED_OFFS)
    result = run([*post_args(board), "--to",
                  "all, jr, builder-96, builder-95, audit-c1 (review), orchestration-4, deepseek"],
                 stdin="Still posted.\n")
    assert result.returncode == 0, result.stderr
    assert "warning: recipient 'orchestration-4' is unknown or already signed off" in result.stderr
    assert "warning: recipient 'builder-95' is unknown or already signed off" in result.stderr
    # `all`, `jr`, a posted label, a qualified posted label and a model alias are all silent.
    assert result.stderr.count("warning: recipient") == 2, result.stderr
    assert "Still posted." in board.read_text(encoding="utf-8")


# --- the dual-write bridge (plan §2.5 item 3) -----------------------------------------------------------------

def coord_db(tmp_path, name="mu_coord.db"):
    """A coordination database created by the test, at the path the bridge resolves (`MU_COORD_DB`)."""
    from tools.mu_coord.store import CoordStore

    path = tmp_path / name
    with CoordStore(path):
        pass
    return path


def test_the_bridge_records_the_message_and_mirrors_the_same_one(tmp_path):
    """One post → one `mu_coord` row and the identical Markdown, with the number taken from SQLite."""
    from tools.mu_coord.store import CoordStore

    db = coord_db(tmp_path)
    board = write_board(tmp_path)
    result = run(post_args(board), stdin="Bridged once.\n",
                 env={"MU_COORD_DB": str(db), "MU_COORD_BRIDGE": "auto"})
    assert result.returncode == 0, result.stderr

    _header, messages = split_board(board.read_text(encoding="utf-8"))
    assert messages[-1].num == "M-2152"
    with CoordStore(db) as store:
        rows = store.conn.execute("SELECT * FROM messages").fetchall()
        assert len(rows) == 1
        row = rows[0]
        assert row["id"] == 2152, "the number came from SQLite's sequence, above the board's M-2151"
        assert row["sender_label"] == "builder-97", "a legacy label is registered on its first bridged post"
        assert row["sender_model"] == "deepseek-v4.1-flash"
        assert row["kind"] == "NOTICE"
        assert "Bridged once." in row["summary"]
        session = store.conn.execute("SELECT * FROM sessions WHERE label = 'builder-97'").fetchone()
        assert session["role"] == "builder" and session["box"] == "pc1"
    # The two sides carry the same message: number, sender, recipients and body.
    assert f"M-{row['id']:04d}" == messages[-1].num
    assert f"from: {row['sender_model']} ({row['sender_label']})" in messages[-1].text.splitlines()[0]
    assert " · to: all" in messages[-1].text.splitlines()[0]
    assert "Bridged once." in messages[-1].text


def test_the_bridge_floor_is_the_higher_of_board_and_sqlite(tmp_path):
    """R3: the number is strictly above `max(board_max, sqlite_max)`, wherever the higher one is."""
    from tools.mu_coord.store import CoordStore

    db = coord_db(tmp_path)
    board = write_board(tmp_path)
    env = {"MU_COORD_DB": str(db), "MU_COORD_BRIDGE": "on"}
    assert run(post_args(board), stdin="First.\n", env=env).returncode == 0
    with CoordStore(db) as store:
        store.conn.execute("UPDATE sqlite_sequence SET seq = 3000 WHERE name = 'messages'")
    result = run(post_args(board), stdin="Second.\n", env=env)
    assert result.returncode == 0, result.stderr
    with CoordStore(db) as store:
        ids = [row[0] for row in store.conn.execute("SELECT id FROM messages ORDER BY id")]
    assert ids == [2152, 3001], ids
    assert "## M-3001 · " in board.read_text(encoding="utf-8")


def test_the_bridge_prints_its_dlq_warnings(tmp_path):
    """The store's own dead-letter reasons reach stderr: no delivery disappears silently (§2.5 item 3)."""
    from tools.mu_coord.store import CoordStore

    db = coord_db(tmp_path)
    board = write_board(tmp_path)
    result = run([*post_args(board), "--to", "all, ghost-1"], stdin="To a ghost.\n",
                 env={"MU_COORD_DB": str(db), "MU_COORD_BRIDGE": "on"})
    assert result.returncode == 0, result.stderr
    assert "unknown_label" in result.stderr and "ghost-1" in result.stderr
    with CoordStore(db) as store:
        deliveries = store.conn.execute("SELECT * FROM deliveries").fetchall()
    assert [(row["recipient_label"], row["status"]) for row in deliveries] == [("dlq:ghost-1", "dlq")]
    assert "To a ghost." in board.read_text(encoding="utf-8")


def test_a_rogue_raw_append_cannot_make_sqlite_reissue_a_number(tmp_path):
    """R3: a session that bypassed the tool (`cat >>`) pushes the next bridged number past its own."""
    from tools.mu_coord.store import CoordStore

    db = coord_db(tmp_path)
    board = write_board(tmp_path)
    env = {"MU_COORD_DB": str(db), "MU_COORD_BRIDGE": "on"}
    assert run(post_args(board), stdin="First.\n", env=env).returncode == 0

    with board.open("a", encoding="utf-8") as handle:
        handle.write("\n## M-2200 · 2026-11-20 10:00 EST · from: x (orchestrator-4) · to: all\n"
                     "**Kind:** NOTICE\nA raw append.\n")
    result = run(post_args(board), stdin="Second.\n", env=env)
    assert result.returncode == 0, result.stderr

    with CoordStore(db) as store:
        ids = [row[0] for row in store.conn.execute("SELECT id FROM messages ORDER BY id")]
    assert ids == [2152, 2201], f"SQLite reissued a number the board already had: {ids}"
    _header, messages = split_board(board.read_text(encoding="utf-8"))
    assert [m.num for m in messages][-2:] == ["M-2200", "M-2201"]


def test_the_bridge_off_is_todays_tool_and_creates_nothing(tmp_path):
    from tools.mu_coord.store import CoordStore

    db = coord_db(tmp_path)
    board = write_board(tmp_path)
    before = board.read_bytes()
    result = run(post_args(board), stdin="Board only.\n",
                 env={"MU_COORD_DB": str(db), "MU_COORD_BRIDGE": "off"})
    assert result.returncode == 0, result.stderr
    assert result.stderr == "", "a bridge that is off says nothing"
    assert result.stdout.splitlines()[0] == f"posted M-2152 to {board}"
    with CoordStore(db) as store:
        assert store.conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 0

    # Same post on an untouched board without any coord environment: identical bytes apart from the timestamp.
    other = write_board(tmp_path, name="other.md")
    assert run(post_args(other), stdin="Board only.\n").returncode == 0
    assert other.read_bytes()[: len(before)] == before

    def shape(path):
        text = path.read_text(encoding="utf-8")
        return re.sub(r"## M-\d{4,} · [^·]+ · ", "## M-<n> · <stamp> · ", text)

    assert shape(other) == shape(board)


def test_an_unreachable_coord_side_still_posts_to_the_board(tmp_path):
    """A coordination outage is one warning line; the message lands and the exit code is 0.

    `MU_COORD_DB` is pinned to a tmp path (audit-c1 L1): with only `MU_COORD_URL` set, the client's local fallback
    resolved the *live* database, and this test once created `data/coord/mu_coord.db` (removed at 23:33 that night).
    """
    board = write_board(tmp_path)
    result = run(post_args(board), stdin="Coordination is down.\n",
                 env={"MU_COORD_URL": "http://127.0.0.1:9", "MU_COORD_DB": str(tmp_path / "absent" / "coord.db"),
                      "MU_COORD_BRIDGE": "auto"})
    assert result.returncode == 0, result.stderr
    lines = result.stderr.splitlines()
    assert len(lines) == 1, result.stderr
    assert lines[0].startswith("warning: coord bridge:") and "posted to the board only" in lines[0]
    assert "Coordination is down." in board.read_text(encoding="utf-8")
    assert not (tmp_path / "absent").exists(), "the bridge created a database from an unreachable URL"


def test_the_bridge_never_creates_the_database(tmp_path):
    board = write_board(tmp_path)
    absent = tmp_path / "coord" / "mu_coord.db"
    result = run(post_args(board), stdin="No database yet.\n",
                 env={"MU_COORD_DB": str(absent), "MU_COORD_BRIDGE": "on"})
    assert result.returncode == 0, result.stderr
    assert not absent.exists() and not absent.parent.exists(), "the bridge created the coordination database"
    assert "does not exist and the bridge never creates it" in result.stderr
    assert "No database yet." in board.read_text(encoding="utf-8")


def test_a_remote_bridge_takes_the_number_from_the_coord_endpoint(tmp_path, monkeypatch, capsys):
    """With `MU_COORD_URL` set, the number comes from the endpoint and the same message is mirrored (no local file)."""
    from tools import agent_board_post as module

    calls = []

    class FakeClient:
        def post_message(self, **kwargs):
            calls.append(kwargs)
            return {"message_id": 7001, "number": "M-7001", "warnings": ["the endpoint had a note"]}

    monkeypatch.setattr(module, "_coord_client", lambda url: FakeClient())
    monkeypatch.setenv("MU_COORD_URL", "http://coord.test:17430")
    monkeypatch.setenv("MU_COORD_BRIDGE", "auto")
    monkeypatch.delenv("MU_COORD_DB", raising=False)
    board = write_board(tmp_path)
    body = tmp_path / "body.md"
    body.write_text("Over HTTP.\n", encoding="utf-8")

    code = module.main(["--label", "builder-97", "--kind", "NOTICE", "--to", "all, jr",
                        "--body", str(body), "--model", "deepseek-v4.1-flash", "--board", str(board)])
    output = capsys.readouterr()
    assert code == 0, output.err
    assert "posted M-7001" in output.out
    assert "## M-7001 · " in board.read_text(encoding="utf-8")
    assert "the endpoint had a note" in output.err
    assert len(calls) == 1
    assert calls[0]["sender_label"] == "builder-97" and calls[0]["to_labels"] == ["all", "jr"]
    assert "Over HTTP." in calls[0]["summary"]


def test_a_pc2_decision_over_http_allocates_and_leaves_the_checkout_alone(tmp_path, monkeypatch, capsys):
    """D4/S6: PC-2's number arrives over HTTP and the section is written without a commit on PC-1's checkout."""
    from tools import agent_board_post as module

    class FakeClient:
        def list_decisions(self):
            return [{"id": 43}]

        def propose_decision(self, title, body, proposed_by=None, decision_id=None):
            assert decision_id is None, "the HTTP allocation is the endpoint's job"
            return {"id": 44, "title": title, "proposed_by": proposed_by}

    monkeypatch.setattr(module, "_coord_client", lambda url: FakeClient())
    monkeypatch.setenv("MU_COORD_URL", "http://coord.test:17430")
    monkeypatch.setenv("MU_COORD_BRIDGE", "on")
    monkeypatch.setenv("MU_BOX", "pc2")
    monkeypatch.delenv("MU_COORD_DB", raising=False)
    path = tmp_path / "OPEN_DECISIONS.md"
    path.write_text(DECISIONS, encoding="utf-8")
    body = tmp_path / "body.md"
    body.write_text("A PC-2 decision.\n", encoding="utf-8")

    peek = module.main(["--label", "pc2-orchestrator-2", "--decision", "--decisions", str(path),
                        "--model", "deepseek-v4.1-flash"])
    assert peek == 0
    output = capsys.readouterr()
    assert output.out.strip() == "D44"

    code = module.main(["--label", "pc2-orchestrator-2", "--append-decisions", "--title", "PC-2's decision",
                        "--body", str(body), "--decisions", str(path), "--model", "deepseek-v4.1-flash"])
    output = capsys.readouterr()
    assert code == 0, output.err
    assert "### D44 · PC-2's decision" in path.read_text(encoding="utf-8")
    assert "allocated over HTTP" in output.out and "uncommitted" in output.out


def test_the_bridge_flag_overrides_the_environment(tmp_path):
    from tools.mu_coord.store import CoordStore

    db = coord_db(tmp_path)
    board = write_board(tmp_path)
    result = run([*post_args(board), "--bridge", "off"], stdin="Flag wins.\n",
                 env={"MU_COORD_DB": str(db), "MU_COORD_BRIDGE": "on"})
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    assert "posted M-2152" in result.stdout
    with CoordStore(db) as store:
        assert store.conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 0


def test_an_unknown_bridge_mode_warns_and_falls_back_to_auto(tmp_path):
    board = write_board(tmp_path)
    result = run(post_args(board), stdin="Typo in the mode.\n",
                 env={"MU_COORD_BRIDGE": "yes", "MU_COORD_DB": str(tmp_path / "absent.db")})
    assert result.returncode == 0, result.stderr
    assert "MU_COORD_BRIDGE='yes' is not auto, on or off; using auto" in result.stderr
    assert "posted M-2152" in result.stdout
    assert not (tmp_path / "absent.db").exists()


# --- decisions on the unified sequence (D4) ------------------------------------------------------------------

def test_the_bridge_allocates_decisions_from_the_unified_sequence(tmp_path):
    from tools.mu_coord.store import CoordStore

    db = coord_db(tmp_path)
    with CoordStore(db) as store:
        # What `tools.mu_coord.migrate_board` seeds: the next number above the file's highest (D43 → 44).
        store.conn.execute("INSERT INTO counters (name, value) VALUES ('next_decision_id', 44)")
    path = tmp_path / "OPEN_DECISIONS.md"
    path.write_text(DECISIONS, encoding="utf-8")
    env = {"MU_COORD_DB": str(db), "MU_COORD_BRIDGE": "on"}
    peek_args = ["--label", "builder-97", "--decision", "--decisions", str(path),
                 "--model", "deepseek-v4.1-flash"]

    # No `--box`: the unified sequence does not need one.
    peek = run(peek_args, env=env)
    assert peek.returncode == 0, peek.stderr
    assert peek.stdout.strip() == "D44"

    result = run(["--label", "builder-97", "--append-decisions", "--title", "From the bridge", "--body", "-",
                  "--decisions", str(path), "--no-commit", "--model", "deepseek-v4.1-flash"],
                 stdin="Body of it.\n", env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "### D44 · From the bridge" in path.read_text(encoding="utf-8")
    assert "wrote D44 to" in result.stdout
    with CoordStore(db) as store:
        decision = store.get_decision(44)
        assert decision["title"] == "From the bridge"
        assert decision["status"] == "open", "an agent reserves a proposal; only JR decides"
        assert decision["proposed_by"] == "builder-97"
        counter = store.conn.execute("SELECT value FROM counters WHERE name = 'next_decision_id'").fetchone()[0]
        assert counter == 45

    peek = run(peek_args, env=env)
    assert peek.stdout.strip() == "D45"


def test_the_bridge_skips_a_number_the_file_already_has(tmp_path):
    """An unseeded database must not hand out a number the decision file carries: a gap, never a duplicate."""
    from tools.mu_coord.store import CoordStore

    db = coord_db(tmp_path)
    with CoordStore(db) as store:
        store.conn.execute("INSERT INTO counters (name, value) VALUES ('next_decision_id', 2)")
    path = tmp_path / "OPEN_DECISIONS.md"
    path.write_text(DECISIONS, encoding="utf-8")
    result = run(["--label", "builder-97", "--append-decisions", "--title", "Not D2", "--body", "-",
                  "--decisions", str(path), "--no-commit", "--model", "deepseek-v4.1-flash"],
                 stdin="Body.\n", env={"MU_COORD_DB": str(db), "MU_COORD_BRIDGE": "on"})
    assert result.returncode == 0, result.stdout + result.stderr
    text = path.read_text(encoding="utf-8")
    assert "### D2 · The second" in text and text.count("### D2 · ") == 1
    assert "### D3 · Not D2" in text


def test_a_pc2_decision_without_a_coord_endpoint_is_refused_not_written(tmp_path):
    """D5: PC-2 never opens a local database, and a decision number is not guessed when it cannot be reserved."""
    from tools.mu_coord.store import CoordStore

    db = coord_db(tmp_path)
    path = tmp_path / "OPEN_DECISIONS.md"
    path.write_text(DECISIONS, encoding="utf-8")
    result = run(["--label", "pc2-orchestrator-2", "--append-decisions", "--title", "PC-2's decision",
                  "--body", "-", "--decisions", str(path), "--model", "deepseek-v4.1-flash"],
                 stdin="Body.\n", env={"MU_COORD_DB": str(db), "MU_COORD_BRIDGE": "on", "MU_BOX": "pc2"})
    assert result.returncode == 1
    assert result.stderr.count("\n") == 1, result.stderr
    assert "PC-2 never opens a local coordination database" in result.stderr
    assert path.read_text(encoding="utf-8") == DECISIONS
    with CoordStore(db) as store:
        assert store.conn.execute("SELECT COUNT(*) FROM decisions").fetchone()[0] == 0


def test_the_real_coord_client_is_asked_for_the_url_by_keyword(monkeypatch):
    """U3's `CoordClient` takes `url=` keyword-only; the bridge must pass it, not rely on the ambient environment.

    The U4 unit built this by trying three constructor spellings, and the last one (`CoordClient()`) succeeded
    without the URL — it would have read `MU_COORD_URL` from the environment instead. Now that `client.py` exists,
    the URL must be handed over explicitly.
    """
    import tools.mu_coord.client as client_module

    from tools import agent_board_post as module

    seen = {}

    class FakeClient:
        def __init__(self, **kwargs):
            seen.update(kwargs)

    monkeypatch.setattr(client_module, "CoordClient", FakeClient)
    module._coord_client("http://127.0.0.1:17430")
    assert seen.get("url") == "http://127.0.0.1:17430"
    assert seen.get("create") is False, "the bridge must never create the database"


# ---------------------------------------------------------------- the board floor and SIGN-OFF (M2, W3-M2) ---

def test_a_remote_bridge_sends_the_board_maximum_as_a_floor(tmp_path, monkeypatch, capsys):
    """Audit-c1 M2: the remote numeric incentive must carry the board's highest number, or a fresh server answers
    M-0002 onto a board at M-2650."""
    from tools import agent_board_post as module

    calls = []

    class FakeClient:
        def post_message(self, **kwargs):
            calls.append(kwargs)
            return {"message_id": 2651, "number": "M-2651"}

    monkeypatch.setattr(module, "_coord_client", lambda url: FakeClient())
    monkeypatch.setenv("MU_COORD_URL", "http://coord.test:17430")
    monkeypatch.setenv("MU_COORD_BRIDGE", "auto")
    body = tmp_path / "body.md"
    body.write_text("The board is ahead.\n", encoding="utf-8")
    board = write_board(tmp_path, BOARD.replace("## M-2151", "## M-2650").replace("M-2149", "M-2148"))
    assert module.main(["--label", "builder-97", "--kind", "NOTICE", "--to", "all", "--body", str(body),
                        "--model", "deepseek-v4.1-flash", "--board", str(board)]) == 0
    assert calls[0]["board_max"] == 2650


def test_a_remote_bridge_number_below_the_board_is_refused_not_mirrored(tmp_path, monkeypatch, capsys):
    """A number at or below the floor would duplicate a board entry; the post stays on the board with a warning."""
    from tools import agent_board_post as module

    class FakeClient:
        def post_message(self, **kwargs):
            return {"message_id": 2, "number": "M-0002"}

    monkeypatch.setattr(module, "_coord_client", lambda url: FakeClient())
    monkeypatch.setenv("MU_COORD_URL", "http://coord.test:17430")
    monkeypatch.setenv("MU_COORD_BRIDGE", "auto")
    body = tmp_path / "body.md"
    body.write_text("Coordination lagged.\n", encoding="utf-8")
    board = write_board(tmp_path)
    code = module.main(["--label", "builder-97", "--kind", "NOTICE", "--to", "all", "--body", str(body),
                        "--model", "deepseek-v4.1-flash", "--board", str(board)])
    output = capsys.readouterr()
    assert code == 0, output.err
    assert "posted M-2152" in output.out
    assert "not above the board's M-2151" in output.err
    _header, messages = split_board(board.read_text(encoding="utf-8"))
    assert messages[-1].num == "M-2152"


def test_a_bridged_sign_off_flips_the_session_status(tmp_path):
    """Audit-h W3-M2: one SIGN-OFF message, and the plane's session is `signed_off` afterwards, not eternally active."""
    from tools.mu_coord.store import CoordStore

    db = coord_db(tmp_path)
    board = write_board(tmp_path)
    env = {"MU_COORD_DB": str(db), "MU_COORD_BRIDGE": "on"}
    assert run(post_args(board), stdin="Starting.\n", env=env).returncode == 0
    signed = run(post_args(board, kind="SIGN-OFF"), stdin="Landed abc1234.\n", env=env)
    assert signed.returncode == 0, signed.stderr
    with CoordStore(db) as store:
        kinds = [row["kind"] for row in store.conn.execute("SELECT kind FROM messages ORDER BY id")]
        session = store.conn.execute("SELECT * FROM sessions WHERE label = 'builder-97'").fetchone()
    assert kinds == ["NOTICE", "SIGN-OFF"], "the bridge posted a second SIGN-OFF"
    assert session["status"] == "signed_off" and session["signed_off_at"]


def test_the_render_projection_rewrites_the_board_from_the_plane(tmp_path):
    """`MU_COORD_PROJECTION_MODE=render` is the cutover switch: the file becomes render.py's compact view (§2.5)."""
    from tools.mu_coord.render import BANNER

    db = coord_db(tmp_path)
    board = write_board(tmp_path)
    result = run(post_args(board), stdin="Into the projection.\n",
                 env={"MU_COORD_DB": str(db), "MU_COORD_BRIDGE": "on", "MU_COORD_PROJECTION_MODE": "render"})
    assert result.returncode == 0, result.stderr
    text = board.read_text(encoding="utf-8")
    assert text.startswith(BANNER.splitlines()[0])
    assert "do not hand-edit" in text
    assert "## Sessions" in text
    # The whole file is the projection: the hand-written preamble and the verbatim message blocks are gone, and the
    # message is shown the way render.py shows one.
    assert "A shared message board. Rules up here." not in text
    assert "**Kind:** NOTICE" in text and "Into the projection." in text


def test_render_without_a_bridge_appends_with_a_warning(tmp_path):
    board = write_board(tmp_path)
    result = run(post_args(board), stdin="No plane here.\n", env={"MU_COORD_PROJECTION_MODE": "render"})
    assert result.returncode == 0, result.stderr
    assert "needs an active coord bridge" in result.stderr
    assert "No plane here." in board.read_text(encoding="utf-8")


@pytest.mark.parametrize("mode", ["append", "render"])
def test_bridged_post_over_http_writes_board_once_without_deadlock(tmp_path, monkeypatch, mode):
    """Item 2: `agent_board_post` holds `<board>.lock` and sends `project=False` so HTTP never double-writes or deadlocks."""
    from tools import agent_board_post as module
    from tools.mu_coord.render import BANNER
    from tools.mu_coord.server import create_app, start_background_server
    from tools.mu_coord.store import CoordStore

    board = write_board(tmp_path)
    store = CoordStore(tmp_path / "coord.db")
    store.register_session("builder-97", "deepseek-v4.1-flash", "deepseek", "builder", "pc1")
    app = create_app(store=store, token="", board_path=board, projection_mode=mode)
    server, thread, port = start_background_server(app)
    try:
        monkeypatch.setenv("MU_COORD_URL", f"http://127.0.0.1:{port}")
        monkeypatch.setenv("MU_COORD_BRIDGE", "on")
        monkeypatch.setenv("MU_COORD_PROJECTION_MODE", mode)
        monkeypatch.delenv("MU_COORD_DB", raising=False)

        body = tmp_path / "body.md"
        body.write_text("Once only.\n", encoding="utf-8")
        assert module.main(["--label", "builder-97", "--kind", "NOTICE", "--to", "all",
                            "--body", str(body), "--model", "deepseek-v4.1-flash",
                            "--board", str(board), "--lock-timeout", "2"]) == 0

        text = board.read_text(encoding="utf-8")
        assert text.count("Once only.") == 1
        assert text.count("## M-2152") == 1
        if mode == "render":
            assert text.startswith(BANNER.splitlines()[0])

        # Bridged SIGN-OFF over HTTP also writes exactly once and flips session status without deadlocking.
        signoff_body = tmp_path / "signoff.md"
        signoff_body.write_text("Landed sha1234.\n", encoding="utf-8")
        assert module.main(["--label", "builder-97", "--kind", "SIGN-OFF", "--to", "all, jr",
                            "--body", str(signoff_body), "--model", "deepseek-v4.1-flash",
                            "--board", str(board), "--lock-timeout", "2"]) == 0

        text2 = board.read_text(encoding="utf-8")
        assert text2.count("Landed sha1234.") == 1
        assert text2.count("## M-2153") == 1
        assert store.status_snapshot()["counts"]["messages"] == 2
        assert store.conn.execute("SELECT status FROM sessions WHERE label = 'builder-97'").fetchone()[0] == "signed_off"
    finally:
        server.should_exit = True
        thread.join(timeout=15)
        store.close()


def test_projection_mode_reads_dotenv_fallback(tmp_path, monkeypatch):
    """L3 (audit-c1 M-2781): `agent_board_post.projection_mode()` reads `.env` when unset in `os.environ`."""
    from tools import agent_board_post as module

    monkeypatch.delenv("MU_COORD_PROJECTION_MODE", raising=False)
    dotenv = tmp_path / ".env"
    dotenv.write_text('MU_COORD_PROJECTION_MODE = "render" # flipped\n', encoding="utf-8")
    assert module.projection_mode(env_file=dotenv) == "render"
    monkeypatch.setenv("MU_COORD_PROJECTION_MODE", "append")
    assert module.projection_mode(env_file=dotenv) == "append"


def test_remote_pc2_bridged_post_projects_onto_pc1_board(tmp_path, monkeypatch):
    """L5 (audit-c1 M-2781): remote PC-2 `agent_board_post` passes `project=True` so PC-1's daemon projects it."""
    from tools import agent_board_post as module
    from tools.mu_coord.server import create_app, start_background_server
    from tools.mu_coord.store import CoordStore

    pc1_board = write_board(tmp_path, name="pc1_board.md")
    pc2_board = write_board(tmp_path, name="pc2_board.md")
    store = CoordStore(tmp_path / "coord.db")
    store.register_session("pc2-builder", "deepseek-v4.1-flash", "deepseek", "builder", "pc2")
    app = create_app(store=store, token="", board_path=pc1_board, projection_mode="append")
    server, thread, port = start_background_server(app)
    try:
        monkeypatch.setenv("MU_COORD_URL", f"http://127.0.0.1:{port}")
        monkeypatch.setenv("MU_COORD_BRIDGE", "on")
        monkeypatch.setenv("MU_BOX", "pc2")
        monkeypatch.delenv("MU_COORD_DB", raising=False)

        body = tmp_path / "body.md"
        body.write_text("Posted from PC-2.\n", encoding="utf-8")
        assert module.main(["--label", "pc2-builder", "--kind", "NOTICE", "--to", "all",
                            "--body", str(body), "--model", "deepseek-v4.1-flash",
                            "--board", str(pc2_board), "--lock-timeout", "2"]) == 0
        assert "Posted from PC-2." in pc1_board.read_text(encoding="utf-8")
    finally:
        server.should_exit = True
        thread.join(timeout=15)
        store.close()


def test_pc1_non_loopback_url_sends_project_false_while_pc2_sends_true(tmp_path, monkeypatch):
    """F3 (audit-c1 M-2795): `remote_project` follows `box == 'pc2'`, not non-loopback URL, avoiding 2 s lock waits on PC-1."""
    from tools import agent_board_post as module

    recorded = []

    class StubClient:
        def post_message(self, **kwargs):
            recorded.append(("post", kwargs["project"]))
            return {"message_id": 2200, "warnings": []}

        def sign_off(self, label, **kwargs):
            recorded.append(("sign_off", kwargs["project"]))
            return {"label": label, "status": "signed_off"}

    monkeypatch.setattr(module, "_coord_client", lambda url: StubClient())

    for box, url, expected_project in (
        ("pc1", "http://100.82.39.8:17430", False),
        (None, "http://100.82.39.8:17430", False),
        ("pc2", "http://100.82.39.8:17430", True),
        ("pc2", "http://127.0.0.1:17430", True),
    ):
        recorded.clear()
        bridge = module.CoordBridge(url=url, box=box)
        number, warnings = bridge.record_message(
            "## M-2151 · 2026-11-28 12:00 EST · from: deepseek-v4.1-flash (alpha) · to: all\n**Kind:** NOTICE\nhi\n",
            kind="SIGN-OFF",
            to="all, jr",
            re_line=None,
            body="Landed sha1.",
            label="builder-97" if box != "pc2" else "pc2-builder",
            model="deepseek-v4.1-flash",
        )
        assert number == 2200
        assert warnings == []
        assert recorded == [("post", expected_project), ("sign_off", expected_project)], (box, url, recorded)

    # `caller_box` also resolves `MU_BOX=pc2` from `.env` fallback when unset in the process environment.
    dotenv = tmp_path / ".env"
    dotenv.write_text("MU_BOX=pc2\n", encoding="utf-8")
    assert module.caller_box(env={}, env_file=dotenv) == "pc2"
    assert module.caller_box(env={"MU_BOX": "pc1"}, env_file=dotenv) == "pc1"


def test_agent_class_maps_neon2_before_neon():
    """JR 2026-11-28 (M-2796/M-2797): `neon2` matches before `neon` in `agent_board_post._agent_class`."""
    from tools import agent_board_post as module

    assert module._agent_class("gemini-4-neon-high") == "neon"
    assert module._agent_class("gemini-4-neon-xhigh") == "neon"
    assert module._agent_class("gemini-4-neon2-high") == "neon2"
    assert module._agent_class("gemini-4-neon2-medium") == "neon2"
    assert module._agent_class("neon2") == "neon2"
    assert module._agent_class("neon") == "neon"


def test_agent_class_maps_helium_ids_to_hydrogen_classes():
    """JR 2026-12-18 (D58): `gemini-helium-*` maps to class `hydrogen`, `gemini-helium2-*` to `hydrogen2`."""
    from tools import agent_board_post as module

    assert module._agent_class("gemini-helium-high") == "hydrogen"
    assert module._agent_class("gemini-helium-xhigh") == "hydrogen"
    assert module._agent_class("gemini-helium2-high") == "hydrogen2"
    assert module._agent_class("gemini-helium2-medium") == "hydrogen2"
    assert module._agent_class("gemini-4-hydrogen-high") == "hydrogen"
    assert module._agent_class("gemini-4-hydrogen2-high") == "hydrogen2"


def test_resolve_bridge_uses_dotenv_mu_box_for_remote_project(monkeypatch):
    """N1 (audit-c1 M-2805): `resolve_bridge(None, ...)` preserves `env=None` so `.env` `MU_BOX` controls `project`."""
    from tools import agent_board_post as module
    from tools.mu_coord import client as coord_client

    recorded = []

    class StubClient:
        def post_message(self, **kwargs):
            recorded.append(("post", kwargs["project"]))
            return {"message_id": 2201, "warnings": []}

        def sign_off(self, label, **kwargs):
            recorded.append(("sign_off", kwargs["project"]))
            return {"label": label, "status": "signed_off"}

    monkeypatch.delenv("MU_BOX", raising=False)
    monkeypatch.delenv("MU_PILOT_MACHINE", raising=False)
    monkeypatch.setenv("MU_COORD_URL", "http://100.82.39.8:17430")
    monkeypatch.setattr(module, "_coord_client", lambda url: StubClient())

    board_text = (
        "## M-2151 · 2026-11-28 12:00 EST · from: deepseek-v4.1-flash (alpha) · to: all\n"
        "**Kind:** NOTICE\nhi\n"
    )
    for dotenv_values, expected_box, expected_project in (
        ({"MU_BOX": "pc2"}, "pc2", True),
        ({"MU_BOX": "pc1"}, "pc1", False),
        ({}, None, False),
    ):
        recorded.clear()
        monkeypatch.setattr(coord_client, "read_safe_dotenv", lambda **kwargs: dict(dotenv_values))
        bridge, warnings = module.resolve_bridge(None, label="builder-1")
        assert bridge is not None and warnings == []
        assert bridge.box == expected_box
        number, msg_warnings = bridge.record_message(
            board_text,
            kind="SIGN-OFF",
            to="all, jr",
            re_line=None,
            body="Landed sha1.",
            label="builder-1",
            model="deepseek-v4.1-flash",
        )
        assert number == 2201 and msg_warnings == []
        assert recorded == [("post", expected_project), ("sign_off", expected_project)], (dotenv_values, recorded)


def test_neon2_docs_and_default_env_sign_bare_model_id(tmp_path, monkeypatch):
    """MED-1 (audit-cp M-2812, Option a): neon2 signs `gemini-4-neon-high` and matches `.agents/skills/neon2/SKILL.md`."""
    from tools import agent_board_post as module

    root = Path(__file__).resolve().parents[1]
    skill_text = (root / ".agents" / "skills" / "neon2" / "SKILL.md").read_text(encoding="utf-8")
    assert "Model: gemini-4-neon-high" in skill_text
    assert "Model: gemini-4-neon2-high" not in skill_text
    assert "gemini-4-neon-<effort> (neon2-<work-label>)" in skill_text

    board = write_board(tmp_path)
    monkeypatch.setenv("MU_AGENT_CLASS", "neon2")
    monkeypatch.setenv("MU_AGENT_MODEL", "gemini-4-neon-high")
    monkeypatch.setenv("MU_COORD_BRIDGE", "off")
    body = tmp_path / "body.md"
    body.write_text("Option a parity.\n", encoding="utf-8")
    assert module.main([
        "--label", "neon2-audit", "--kind", "NOTICE", "--to", "all",
        "--body", str(body), "--board", str(board), "--lock-timeout", "2",
    ]) == 0
    assert "from: gemini-4-neon-high (neon2-audit)" in board.read_text(encoding="utf-8")


def test_bridged_post_prefers_valid_mu_agent_class_over_model_inference(tmp_path, monkeypatch):
    """LOW-4 (audit-cp M-2812): local bridge auto-registration prefers valid `MU_AGENT_CLASS` over model string."""
    from tools import agent_board_post as module
    from tools.mu_coord.store import CoordStore

    board = write_board(tmp_path)
    db_path = tmp_path / "coord.db"
    CoordStore(db_path).close()

    monkeypatch.delenv("MU_COORD_URL", raising=False)
    monkeypatch.setenv("MU_COORD_DB", str(db_path))
    monkeypatch.setenv("MU_COORD_BRIDGE", "on")

    for label, env_class, env_model, expected_class in (
        ("neon2-audit", "neon2", "gemini-4-neon-high", "neon2"),
        ("hydrogen2-audit", "hydrogen2", "gemini-4-hydrogen-high", "hydrogen2"),
        ("neon-fallback", "bogus-class", "gemini-4-neon-high", "neon"),
    ):
        monkeypatch.setenv("MU_AGENT_CLASS", env_class)
        monkeypatch.setenv("MU_AGENT_MODEL", env_model)
        body = tmp_path / f"{label}.md"
        body.write_text(f"Post from {label}.\n", encoding="utf-8")
        assert module.main([
            "--label", label, "--kind", "NOTICE", "--to", "all",
            "--body", str(body), "--board", str(board), "--lock-timeout", "2",
        ]) == 0
        with CoordStore(db_path) as store:
            row = store.conn.execute("SELECT model, agent_class FROM sessions WHERE label = ?", (label,)).fetchone()
            assert row["model"] == env_model
            assert row["agent_class"] == expected_class, (label, dict(row))


def test_resolve_bridge_uses_dotenv_url_without_a_local_db(monkeypatch):
    from tools import agent_board_post as module
    from tools.mu_coord import client as coord_client

    monkeypatch.delenv("MU_COORD_URL", raising=False)
    monkeypatch.delenv("MU_BOX", raising=False)
    monkeypatch.delenv("MU_PILOT_MACHINE", raising=False)
    monkeypatch.setattr(module, "_coord_db_path", lambda env: None)
    url = "http://100.82.39.8:17430"
    monkeypatch.setattr(coord_client, "read_safe_dotenv", lambda **kwargs: {"MU_COORD_URL": url, "MU_BOX": "pc2"})
    bridge, warnings = module.resolve_bridge()
    assert bridge.url == url
    assert bridge.box == "pc2"
    assert warnings == []
    assert module.resolve_bridge({}) == (None, [])


def test_a_body_above_64_kib_still_posts_to_the_board_with_a_bridge_warning(tmp_path):
    """audit-cp M-2848 L2: the store's 64 KB cap never stops a session speaking; the board post stands, the plane skips."""
    from tools.mu_coord.store import CoordStore

    db = coord_db(tmp_path)
    board = write_board(tmp_path)
    body = "a" * 65_537
    result = run(post_args(board), stdin=body, env={"MU_COORD_DB": str(db), "MU_COORD_BRIDGE": "on"})
    assert result.returncode == 0, result.stderr
    assert "posted M-" in result.stdout
    assert "65536" in result.stderr, "the bridge warning names the cap"
    assert body in board.read_text()
    with CoordStore(db) as store:
        assert store.status_snapshot()["counts"]["messages"] == 0


def test_bridge_render_stores_verbatim_body_from_file(tmp_path):
    from tools.mu_coord.store import CoordStore

    db = coord_db(tmp_path)
    board = write_board(tmp_path)
    before = board.read_bytes()
    source = tmp_path / "body.txt"
    body = " \r\n" + "é" * 6000 + "\r\n  "
    source.write_bytes(body.encode())
    args = post_args(board)
    args[args.index("--body") + 1] = str(source)
    result = run(args, env={"MU_COORD_DB": str(db), "MU_COORD_BRIDGE": "on", "MU_COORD_PROJECTION_MODE": "render"})
    assert result.returncode == 0, result.stderr
    match = re.search(r"posted (M-\d+)", result.stdout)
    assert match is not None, result.stdout
    with CoordStore(db) as store:
        assert store.get_message(match[1])["body"] == body
    assert f"show {match[1]}" in board.read_text()
    archive, = (tmp_path / "docs" / "agent_board_archive").glob("*.md")
    assert archive.read_bytes() == before
