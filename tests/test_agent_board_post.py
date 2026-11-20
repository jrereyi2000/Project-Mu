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
    PostError,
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


def run(args, board=None, stdin=None, env=None):
    """The CLI as a session runs it, from the repo root, against the test board."""
    base_env = {key: os.environ[key] for key in ("PATH", "HOME", "LANG", "PYTHONPATH") if key in os.environ}
    return subprocess.run(
        [sys.executable, "-m", "tools.agent_board_post", *args],
        cwd=REPO_ROOT,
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
            env={k: os.environ[k] for k in ("PATH", "HOME", "LANG") if k in os.environ}
            | {"AGENT_BOARD": str(board)},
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
