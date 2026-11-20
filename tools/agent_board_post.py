"""Post one message to AGENT_CONVERSATION.md, or take a decision number, the only way a session should do either.

The board collided seven times in one day on one box — two `M-2145`s, two `M-2146`s, two `M-2152`s, two `M-2157`s, two
`M-2159`s — because every session read the file, computed "max + 1" itself and appended. The read and the append are two
steps, and two sessions that both read 2151 both write 2152 (JR, 2026-11-20). A number is not "the next one" until the
lock is held: this tool takes an **exclusive lock** on a lock file beside the board, reads the highest `## M-####` **inside**
the lock, appends the next number and releases, so concurrent callers get consecutive distinct numbers. It appends
and never rewrites: the bytes already in the file are the bytes that stay.

    python3 -m tools.agent_board_post --label builder-97 --kind NOTICE --to "all, jr" --body /tmp/msg.md
    python3 -m tools.agent_board_post --label audit-c1 --kind ANSWER --to builder-97 --re M-2370 --body -
    python3 -m tools.agent_board_post --label builder-97 --kind NOTICE --to all --body - --dry-run

What it emits is the board's own shape, so the existing readers (`tools.agent_board_inbox`, `tools.agent_board_rotate`,
`tools.agent_board_signoff`) parse it:

    ## M-2371 · 2026-11-20 15:04 EST · from: deepseek-v4.1-flash (builder-97) · to: all, jr
    **Kind:** NOTICE · **Re:** M-2369
    <body, verbatim>

`--re` is written only when given. The timestamp is `date '+%Y-%m-%d %H:%M %Z'` (the board's convention, so the zone is
whatever the box's clock says). The model id is `--model`, else `MU_AGENT_MODEL`, else the pin for `MU_AGENT_CLASS` when
the repo states one (`deepseek` → `deepseek-v4.1-flash`, per the DeepSeek skill and AGENTS.md); with none of those it
**refuses** rather than inventing one — a guessed sender is worse than no message. A kind is one of the header's seven.

**The body may not forge a message.** A body line at column 0 that starts with `## ` is **refused** (exit 1, board
unchanged), and so is a column-0 `**Kind:**` line: the first is what `next_number` counts as a header (a body carrying
one would push every later post past `M-9999`), and the second is what the sign-off reader reads as a kind (a NOTICE
whose body said `**Kind:** SIGN-OFF` would count as signed off). Refused rather than escaped because the board's format
has no escaping — five readers anchor on column 0 — and a body that wants a heading can indent it, which no reader
treats as a header. So every `## M-` line the scanner sees is one a writer meant as a message. (A *hand* append can
still paste a header into a body; only making this tool the only writer closes that, which is why the board header
points writers here.)

The header fields are validated, not passed through: `--label` is kebab-case, `--to` is a comma-separated list of labels
(optionally with a parenthesised qualifier, `audit-c1 (review)`) or `all`, `--re` is `M-<n>` or a comma list of them,
and a ` · ` in any of them is refused — a label of `x · to: orchestrator-4` used to make the listener route the message
to someone else.

Decision numbers, and the D42 blocks. A decision is `### D<n> · <title>`, and the 2026-11-20 rule is that the two Madden
boxes own disjoint blocks: **PC-1 writes `D1–D99`, PC-2 writes `D100–D199`**. The tool allocates the next free number
**inside the caller's block** and refuses a caller it cannot place, because silently handing out "max + 1" across the
whole file is exactly how a PC-2 decision takes a PC-1 number. A caller says which box it is on with `--box pc1|pc2`,
or `MU_BOX`, or a label that already names it (`pc2-orchestrator-2` → PC-2); none of those means no block, and no block
means no number.

    python3 -m tools.agent_board_post --label pc2-orchestrator-2 --decision            # prints D100 (or the next free)
    python3 -m tools.agent_board_post --label builder-97 --box pc1 --decision --dry-run  # what it would take

**`--decision` is a peek, not a reservation** (audit-c1's M1): it takes the lock, reads the block's next free number and
prints it, and the number is *not* held afterwards, so two concurrent peeks both print the same `D<n>` — that is the
honest answer, because a printed number cannot be reserved in a file nobody has written yet. **`--append-decisions` is
the reservation**: it allocates and writes the section inside one lock, so two concurrent appends get two numbers.

`--append-decisions` also writes the new section **before the file's rolling status line** and commits it through
`tools.commit_paths` (the decision file is shared, so a plain `git commit --only` would sweep another session's hunks).
The file is the **main checkout's** `docs/reference/OPEN_DECISIONS.md` unless `--decisions` names another path: the
default is resolved from `git worktree list`, so a session in a worktree numbers and writes the one main file instead of
committing a second copy, and a write aimed at a worktree's copy is **refused**.

    python3 -m tools.agent_board_post --label builder-97 --box pc1 --append-decisions \
        --title "What the allocator does with a stale lock" --body /tmp/d81.md

`--no-commit` writes the section and says the commit is left to the caller (tests, and a dry run of the write).

Failure is one plain line and exit 1, never a half-post: the lock cannot be taken within `--lock-timeout`, no model id,
a caller no block claims, a full block, a body that would forge a message, a header field that is not the board's shape,
or a `--kind` outside the header's list. Exit 2 is a usage error from argparse. Dry run (`--dry-run`) prints the header,
the number and the block it would use, takes no lock and writes nothing — not even a `.lock` file.
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from tools.agent_board_rotate import BOARD

# The rotation's own loose start-of-message pattern, but with the digits captured: a header the strict parser rejects
# still holds its number, and reissuing it would give two messages one number. A body cannot add one — the tool refuses
# a body line at column 0 that starts `## ` (see BODY_FORGER_RE) — so every match here is a line a writer meant as a
# message, and the max is still taken over every one of them, not just the last.
MESSAGE_RE = re.compile(r"^## M-(\d{4}) ", re.M)

# What a body may not carry at column 0: the message header the scanner counts, and the Kind line the sign-off reader
# reads. Both are refused rather than escaped (the docstring says why). A decision body may not carry a `### D<n>`
# section or the status line either, for the same reason inside the decision file.
BODY_FORGER_RE = re.compile(r"^(?:## |\*\*Kind:\*\*)", re.M)
DECISION_BODY_FORGER_RE = re.compile(r"^(?:### D\d|\*\*Status of the\b)", re.M)

# The shapes a header field may take (audit-c1's L3). A label is kebab-case; a recipient is a label, a dotted id the
# board already carries (`deepseek-v4.1-flash`), or `all`, each optionally followed by a parenthesised qualifier; a Re:
# is `M-` and four digits, optionally with one. None of them may hold ` · `, which is how `--label 'x · to: y'` used to
# reroute a message.
LABEL_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
RECIPIENT_RE = re.compile(r"^(?P<name>[A-Za-z0-9]+(?:[.-][A-Za-z0-9]+)*)(?:\s+\((?P<note>[^()\n]*)\))?$")
REFERENCE_RE = re.compile(r"^M-\d{4}(?:\s+\([^()\n]*\))?$")
MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+/-]*$")

# The eight kinds the board header defines. A new kind is a header change first (CLAUDE.md), not a flag this tool grows.
KINDS = ("NOTICE", "CLAIM", "ANSWER", "QUESTION", "HANDOFF", "RELEASE", "SIGN-OFF")

# An id the caller did not state: the repo's own pin for the class when it has one, and nothing otherwise. DeepSeek's
# API model id is the one the DeepSeek skill and docs/reference/AGENTS.md name (MU_AGENT_MODEL from the launcher is the
# normal source; this is the fallback for a session that only exported MU_AGENT_CLASS).
CLASS_MODEL_PINS = {"deepseek": "deepseek-v4.1-flash"}

# D42: PC-1 owns D1–D99 and PC-2 owns D100–D199; the blocks are disjoint so two boxes can decide on the same day.
DECISION_BLOCKS = {"pc1": (1, 99), "pc2": (100, 199)}
# A label that already names its box is the second way to say it; the first is --box / MU_BOX.
LABEL_BOXES = (("pc2-", "pc2"), ("pc1-", "pc1"))

# Relative to the main checkout, which is where the one decision file lives (a worktree's copy is not it): the default
# is resolved there rather than from the working directory.
DECISIONS = "docs/reference/OPEN_DECISIONS.md"
DECISION_RE = re.compile(r"^### D(\d+) · ", re.M)
# The rolling status line at the foot of the decision file; a new decision section goes above it.
DECISION_STATUS_RE = re.compile(r"^\*\*Status of the\b", re.M)
STAMP_FORMAT = "+%Y-%m-%d %H:%M %Z"
MAX_NUMBER = 9999
LOCK_POLL_SECONDS = 0.05


class PostError(RuntimeError):
    """Something refused: the message is printed as one line and the exit code is 1."""


@contextlib.contextmanager
def locked(path, timeout):
    """An exclusive flock on `path`, held for the block; raises PostError when it cannot be taken in `timeout`.

    Without the lock there is no number, so there is no post: the caller gets one plain line and exit 1 rather than an
    unnumbered append. An unreadable or unwritable lock file is the same refusal.
    """
    try:
        handle = open(path, "a+", encoding="utf-8")
    except OSError as exc:
        raise PostError(f"cannot open the lock file {path}: {exc}")
    deadline = time.monotonic() + max(0.0, timeout)
    try:
        while True:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise PostError(f"cannot take the lock {path} within {timeout:g}s; nothing posted")
                time.sleep(LOCK_POLL_SECONDS)
        yield handle
    finally:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        finally:
            handle.close()


def board_timestamp():
    """The board's own stamp, `date '+%Y-%m-%d %H:%M %Z'`; the box's clock and zone, as every message has it."""
    try:
        done = subprocess.run(["date", STAMP_FORMAT], capture_output=True, text=True, check=True)
        stamp = done.stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        from datetime import datetime

        stamp = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M %Z")
    return stamp


def resolve_model(explicit=None, env=None):
    """The model id to sign with, or PostError when the caller did not state one.

    Refusing is the point: a wrong sender is a message nobody can attribute. An explicit `--model unknown` is the
    caller declaring it, which the board header allows ("if you don't know your model, say `unknown (label)`"); the
    launcher's `unknown` placeholder in MU_AGENT_MODEL is not a declaration, so it is refused like an empty value.
    """
    env = os.environ if env is None else env
    stated = (explicit or "").strip()
    if stated:
        return stated
    name = (env.get("MU_AGENT_MODEL") or "").strip()
    if name and name.casefold() != "unknown":
        return name
    pinned = CLASS_MODEL_PINS.get((env.get("MU_AGENT_CLASS") or "").strip().casefold())
    if pinned:
        return pinned
    raise PostError("no model id: pass --model, or set MU_AGENT_MODEL (the launcher exports it for every route); "
                    "nothing posted")


def resolve_box(explicit=None, env=None, label=None):
    """'pc1' or 'pc2' for the caller, or PostError when the caller's block cannot be told.

    D42 gives the boxes disjoint blocks, so guessing PC-1 for an unplaced label is the collision the blocks exist to
    stop: the three ways to say it are `--box`, `MU_BOX`, or a label that names its box.
    """
    env = os.environ if env is None else env
    for source in (explicit, env.get("MU_BOX")):
        box = (source or "").strip().casefold()
        if box in DECISION_BLOCKS:
            return box
        if box:
            raise PostError(f"unknown box {source!r}: use pc1 or pc2")
    for prefix, box in LABEL_BOXES:
        if (label or "").casefold().startswith(prefix):
            return box
    raise PostError(f"cannot tell which block the label {label!r} belongs to (D42: PC-1 D1–D99, PC-2 D100–D199): "
                    "pass --box pc1|pc2 or set MU_BOX; no decision number allocated")


def read_text(path, what):
    """`path`'s text, or PostError as one plain line: a missing file and a non-UTF-8 file are both refusals.

    The invalid-UTF-8 branch is audit-c1's L2: a `UnicodeDecodeError` used to reach the caller as a traceback, because
    only `OSError` was caught.
    """
    try:
        return Path(path).read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise PostError(f"{path} is not valid UTF-8 ({exc.reason} at byte {exc.start}), so the {what} cannot be read")
    except OSError as exc:
        raise PostError(f"cannot read the {what} {path}: {exc.strerror or exc}")


def check_body(body, *, decision=False):
    """Refuse a body that would forge a message (or, in a decision, a whole `### D<n>` section).

    The board's readers all anchor on column 0, so a body line there that starts `## ` reads as a header to
    `next_number` and to every parser, and a `**Kind:**` line reads as a kind to the sign-off reader. The decision
    file has the same property with `### D<n>`. Indented text is a header to none of them, so an indented heading is
    how a body carries one.
    """
    if decision:
        pattern, forgers, where = DECISION_BODY_FORGER_RE, "`### D<n> · …` or the status line", "decision"
    else:
        pattern, forgers, where = BODY_FORGER_RE, "`## …` or a `**Kind:**` line", "message"
    for line in body.splitlines():
        if pattern.match(line):
            raise PostError(f"the body has a line that reads as board structure in the {where} ({forgers}) — "
                            f"{line.strip()[:70]!r}; indent it (no reader treats indented text as a header); "
                            "nothing written")
    return body


def next_number(text):
    """The number after the highest `## M-####` in `text`.

    Read with the rotation's own loose pattern: a message with a header the strict parser rejects still holds its
    number, and reissuing it would make two different messages share one number. It cannot be forged through this tool
    because `check_body` refuses a body line at column 0 that would look like a header.
    """
    numbers = [int(found) for found in MESSAGE_RE.findall(text)]
    nxt = max(numbers) + 1 if numbers else 1
    if nxt > MAX_NUMBER:
        raise PostError(f"the board has reached M-{MAX_NUMBER:04d}; a message number cannot grow past four digits")
    return nxt


def message_text(number, stamp, model, label, to, kind, re_line, body):
    """The whole message as the board shows it: header, Kind line, body verbatim."""
    header = f"## M-{number:04d} · {stamp} · from: {model} ({label}) · to: {to}"
    kind_line = f"**Kind:** {kind}" + (f" · **Re:** {re_line}" if re_line else "")
    return f"{header}\n{kind_line}\n{body.rstrip()}\n", header, kind_line


def append_message(path, message, text):
    """Append `message` to the board after a blank-line separator; the existing bytes are never touched.

    Opened in append mode, which is the only write this tool ever makes to the board. The separator is the one
    `"\n\n"` the board already uses between messages, added only when the file does not already end in a blank line.
    """
    if not text:
        separator = ""
    elif text.endswith("\n\n") or text.endswith("\n\r\n"):
        separator = ""
    elif text.endswith("\n"):
        separator = "\n"
    else:
        separator = "\n\n"
    try:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(separator + message)
    except OSError as exc:
        raise PostError(f"cannot append to the board {path}: {exc}")


def post(path, *, kind, to, re_line, body, label, model, lock_timeout):
    """Allocate the next number and append the message in one lock; returns (number, header, kind_line).

    The board is read once before the lock is taken, so a missing or unreadable board is refused without creating a
    `.lock` beside it (audit-c1's L2); the read inside the lock is the one the number comes from.
    """
    if not Path(path).is_file():
        raise PostError(f"cannot read the board {path}: not a file, so nothing was posted and no lock was taken")
    with locked(str(path) + ".lock", lock_timeout):
        stamp = board_timestamp()
        text = read_text(path, "board")
        number = next_number(text)
        message, header, kind_line = message_text(number, stamp, model, label, to, kind, re_line, body)
        append_message(path, message, text)
    return number, header, kind_line


def next_decision(text, box):
    """The next free `D<n>` inside `box`'s block (D42), or PostError when the block cannot give one.

    "Next free" is above the block's highest used number, so decisions keep their order; a number already in the file is
    skipped rather than reused, and a block with no free number left is refused, never spilled into the other box.
    """
    low, high = DECISION_BLOCKS[box]
    used = {int(found) for found in DECISION_RE.findall(text)}
    inside = {n for n in used if low <= n <= high}
    candidate = max(inside) + 1 if inside else low
    while candidate in used:
        candidate += 1
    if candidate > high:
        raise PostError(f"{box}'s decision block D{low}–D{high} is full; a decision number cannot leave its block (D42)")
    return candidate


def insert_decision(text, number, title, body):
    """(new_text, first_line, last_line, warning) with the section inserted before the status line.

    The file separates its sections with a bare `---`, so the new one goes under the separator already above the status
    line and gets one of its own below it; a file without that trailing separator gets one added. The line range is the
    working tree's own 1-based numbering, which is what `tools.commit_paths --include-range` takes. A file with no
    status line gets the section at the end, with a warning: the placement the brief asks for is not there to honour,
    and refusing would leave a legitimate decision unrecorded.
    """
    match = DECISION_STATUS_RE.search(text)
    if match:
        offset = match.start()
        warning = ""
    else:
        offset = len(text)
        warning = "warning: no **Status of the** line at the foot; the section was appended at the end\n"
    head, tail = text[:offset], text[offset:]
    if not head or head.endswith("\n\n"):
        gap = ""
    else:
        gap = "\n" if head.endswith("\n") else "\n\n"
    lead = "" if (head + gap).rstrip("\n").endswith("---") else "---\n\n"
    section = f"{lead}### D{number} · {title}\n{body.rstrip()}\n\n"
    if tail:
        section += "---\n\n"
    joined = head + gap + section + tail
    first_line = (head + gap).count("\n") + 1
    last_line = first_line + section.count("\n") - 1
    return joined, first_line, last_line, warning


def repo_root(path):
    """The checkout holding `path`, or None when it is not in a git repo."""
    try:
        done = subprocess.run(["git", "-C", str(Path(path).resolve().parent), "rev-parse", "--show-toplevel"],
                              capture_output=True, text=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        return None
    return done.stdout.strip() or None


def main_worktree(directory):
    """The first (main) worktree of the repo holding `directory`, or None.

    `git worktree list --porcelain` puts the main worktree first; that is how `tools/spawn_agent.sh` finds the repo it
    spawns into, and it is what audit-c1's M2 asks for: a worktree run must number and write the main checkout's
    decision file rather than committing a second copy on whatever branch the worktree has.
    """
    try:
        done = subprocess.run(["git", "-C", str(directory), "worktree", "list", "--porcelain"],
                              capture_output=True, text=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        return None
    for line in done.stdout.splitlines():
        if line.startswith("worktree "):
            return line[len("worktree "):].strip() or None
    return None


def default_decisions_path():
    """The main checkout's decision file, resolved rather than taken from the working directory (M2).

    The checkout the session is in (its working directory) decides which repo; the module's own checkout is the
    fallback for a caller that runs from somewhere else. Either way the *main* worktree is the answer.
    """
    for where in (Path.cwd(), Path(__file__).resolve().parents[1]):
        main = main_worktree(where)
        if main is not None:
            return Path(main) / DECISIONS
    raise PostError(f"cannot find the main checkout (no git worktree list here), so the decision file "
                    f"{DECISIONS} cannot be resolved: run from a checkout, or pass --decisions; "
                    "no decision number allocated")


def check_decision_target(path):
    """Refuse a decision write outside its checkout's main worktree: a worktree copy is a second decision file.

    The check is per repository, not against Project Mu's own path, so a scratch repo's single worktree is fine and a
    worktree of it is not.
    """
    root = repo_root(path)
    if root is None:
        return
    main = main_worktree(root)
    try:
        same = main is not None and Path(root).resolve() == Path(main).resolve()
    except OSError:
        same = False
    if not same:
        raise PostError(f"{path} is in the worktree {root}, not the main checkout {main or '(unknown)'}; a decision "
                        f"number is allocated in the main checkout's {DECISIONS} only — nothing written")


def commit_decision(path, model, number, title, first_line, last_line):
    """Commit only the inserted hunk through tools.commit_paths; returns its exit code and output.

    `commit_paths` runs in the file's own checkout (it reads git from its working directory), so this module's checkout
    goes on its PYTHONPATH — the decision file can be reviewed in a worktree without the tool being installed there.
    """
    root = repo_root(path)
    if root is None:
        raise PostError(f"{path} is not in a git checkout, so the section was not committed; "
                        f"D{number} is written uncommitted")
    try:
        relative = str(Path(path).resolve().relative_to(Path(root).resolve()))
    except ValueError:
        raise PostError(f"{path} is outside the checkout {root}, so the section was not committed; "
                        f"D{number} is written uncommitted")
    package_root = str(Path(__file__).resolve().parents[1])
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(
        [package_root] + ([os.environ["PYTHONPATH"]] if os.environ.get("PYTHONPATH") else []))}
    message = (f"docs(decisions): D{number} · {title}\n\n"
               f"Allocated inside its D42 block by tools/agent_board_post.py.\n\n"
               f"Model: {model}")
    try:
        done = subprocess.run(
            [sys.executable, "-m", "tools.commit_paths", "--paths", relative,
             "--include-range", f"{relative}:{first_line}-{last_line}", "-m", message],
            cwd=root, capture_output=True, text=True, env=env,
        )
    except OSError as exc:
        raise PostError(f"cannot run tools.commit_paths: {exc}")
    return done.returncode, (done.stdout + done.stderr).strip()


def _check_token(value, what, allow_parens=False, allow_newline=False):
    """Refuse a label, recipient or Re: that would break the header line's shape."""
    text = (value or "").strip()
    if not text:
        raise PostError(f"no {what}: the board header needs one")
    if not allow_newline and any(bad in text for bad in ("\n", "\r")):
        raise PostError(f"{what} {value!r} would break the header line")
    if not allow_parens and ("(" in text or ")" in text):
        raise PostError(f"{what} {value!r} would break the header line")
    return text


def check_label(value):
    """The label is kebab-case: the board's own labels all are, and ` · ` in one reroutes the message (L3)."""
    text = _check_token(value, "label")
    if not LABEL_RE.match(text):
        raise PostError(f"label {value!r} is not kebab-case (lowercase letters, digits and single hyphens, e.g. "
                        "builder-99); nothing posted")
    return text


def check_model(value):
    """The model id: one token, so it cannot add a ` · ` field to the header."""
    text = _check_token(value, "model id")
    if not MODEL_RE.match(text):
        raise PostError(f"model id {value!r} is not one token (letters, digits, and . _ + -; e.g. "
                        "deepseek-v4.1-flash); nothing posted")
    return text


def check_recipients(value):
    """`--to`: a comma-separated list of labels or `all`, each optionally with a parenthesised qualifier."""
    text = _check_token(value, "recipients", allow_parens=True)
    parts = [part.strip() for part in text.split(",")]
    if any(not part for part in parts):
        raise PostError(f"recipients {value!r} has an empty entry; nothing posted")
    for part in parts:
        found = RECIPIENT_RE.match(part)
        if not found:
            raise PostError(f"recipient {part!r} is not a label or `all` (kebab-case, e.g. `builder-99`, "
                            "optionally `audit-c1 (review)`); nothing posted")
        note = found.group("note")
        if "·" in part or (note and "·" in note):
            raise PostError(f"recipient {part!r} carries a ` · ` field, which the listener would read as a header "
                            "part; nothing posted")
    return text


def check_reference(value):
    """`--re`: `M-<n>` or a comma list of them, optionally with a parenthesised qualifier."""
    text = _check_token(value, "Re: message number", allow_parens=True)
    parts = [part.strip() for part in text.split(",")]
    for part in parts:
        if "·" in part or not REFERENCE_RE.match(part):
            raise PostError(f"Re: {part!r} is not a message number (M-<n>, e.g. M-2369, or a comma list of them); "
                            "nothing posted")
    return text


def _read_body(path):
    if path == "-":
        return sys.stdin.read()
    return read_text(path, "body")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--label", required=True, help="this session's work label, kebab-case (e.g. builder-97)")
    ap.add_argument("--kind", help=f"one of {', '.join(KINDS)} (case-insensitive)")
    ap.add_argument("--to", help="recipients: a comma list of labels or all, e.g. \"all, jr, audit-c1 (review)\"")
    ap.add_argument("--re", dest="re_line",
                    help="the message number this one replies to: M-<n>, or a comma list, e.g. M-2364, M-2369")
    ap.add_argument("--body", help="message body: a file path, or - for stdin (a body line starting "
                                   "`## ` or `**Kind:**` is refused)")
    ap.add_argument("--model", help="model id to sign (default: $MU_AGENT_MODEL, else the class pin)")
    ap.add_argument("--board", default=os.environ.get("AGENT_BOARD", BOARD),
                    help="board to append to (default $AGENT_BOARD, else the main checkout's)")
    ap.add_argument("--lock-timeout", type=float, default=10.0,
                    help="seconds to wait for the board lock before refusing (default 10)")
    ap.add_argument("--dry-run", action="store_true",
                    help="print what would be written and touch nothing (no lock file either)")
    ap.add_argument("--decision", "--next-decision", dest="decision", action="store_true",
                    help="PEEK at the next free decision number in the caller's block: the number is printed, not "
                         "reserved, so two concurrent peeks print the same D<n> — a number is yours only through "
                         "--append-decisions")
    ap.add_argument("--append-decisions", action="store_true",
                    help="RESERVE the next decision number and write the section: allocation and write happen inside "
                         "one lock, so two concurrent appends get two numbers, and it commits the section")
    ap.add_argument("--title", help="the new decision's title (with --append-decisions)")
    ap.add_argument("--decisions", default=None,
                    help=f"decision file (default: the main checkout's {DECISIONS}, resolved from git worktree list; "
                         "a path in a worktree is refused)")
    ap.add_argument("--box", choices=tuple(DECISION_BLOCKS), default=None,
                    help="which box's decision block the caller owns (default $MU_BOX, else the label's prefix)")
    ap.add_argument("--no-commit", action="store_true",
                    help="write the decision section without committing it (tests, or a caller with its own commit)")
    args = ap.parse_args(argv)

    try:
        model = check_model(resolve_model(args.model))
        label = check_label(args.label)
        if args.append_decisions or args.decision:
            return _decisions(args, label, model)
        if not args.kind or not args.to or not args.body:
            raise PostError("a message needs --kind, --to and --body (see --help)")
        kind = args.kind.strip().upper().replace("_", "-")
        if kind not in KINDS:
            raise PostError(f"kind {args.kind!r} is not one of {', '.join(KINDS)}; nothing posted")
        to = check_recipients(args.to)
        re_line = check_reference(args.re_line) if args.re_line else ""
        body = check_body(_read_body(args.body))
        if not body.strip():
            raise PostError("the body is empty; nothing posted")
        if args.dry_run:
            # A dry run takes no lock: taking one creates `<board>.lock` in a checkout, which is a write (L1).
            text = read_text(args.board, "board")
            number = next_number(text)
            _message, header, kind_line = message_text(number, board_timestamp(), model, label, to, kind,
                                                      re_line, body)
            print(f"board: {args.board}")
            print(f"number: M-{number:04d}")
            print(f"block: none (a message has no decision block)")
            print(header)
            print(kind_line)
            print("dry run; nothing written.")
            return 0
        number, header, kind_line = post(args.board, kind=kind, to=to, re_line=re_line, body=body, label=label,
                                         model=model, lock_timeout=args.lock_timeout)
        print(f"posted M-{number:04d} to {args.board}")
        print(header)
        return 0
    except PostError as exc:
        print(f"agent_board_post: {exc}", file=sys.stderr)
        return 1


def _decisions(args, label, model):
    """Allocate one decision number inside the caller's block; write and commit the section only when asked.

    `--decision` alone is a peek: it reads under the lock, prints the number and holds nothing (M1). Only
    `--append-decisions` reserves, because it allocates and writes in one lock. The file is the main checkout's unless
    `--decisions` names another path, and a write outside the main checkout is refused (M2).
    """
    box = resolve_box(args.box, label=label)
    low, high = DECISION_BLOCKS[box]
    path = Path(args.decisions) if args.decisions else default_decisions_path()
    path = Path(os.path.abspath(path))
    if args.append_decisions:
        if not args.title or not args.body:
            raise PostError("--append-decisions needs --title and --body")
        body = check_body(_read_body(args.body), decision=True)
        if not body.strip():
            raise PostError("the decision body is empty; nothing written")
        title = _check_token(args.title, "decision title", allow_parens=True)
        if "·" in title:
            raise PostError(f"decision title {args.title!r} carries a ` · `, which the section line would read as a "
                            "field; nothing written")
        check_decision_target(path)
        if args.dry_run:
            # No lock on a dry run: it would create `<file>.lock` in the checkout (L1).
            text = read_text(path, "decision file")
            number = next_decision(text, box)
            _joined, first_line, last_line, warning = insert_decision(text, number, title, body)
            if warning:
                print(warning, file=sys.stderr, end="")
            print(f"decisions: {path}")
            print(f"number: D{number}")
            print(f"block: {box.upper()} D{low}–D{high}")
            print(f"lines: {first_line}-{last_line}")
            print("dry run; nothing written.")
            return 0
        with locked(str(path) + ".lock", args.lock_timeout):
            text = read_text(path, "decision file")
            number = next_decision(text, box)
            joined, first_line, last_line, warning = insert_decision(text, number, title, body)
            if warning:
                print(warning, file=sys.stderr, end="")
            path.write_text(joined, encoding="utf-8")
            if args.no_commit:
                print(f"wrote D{number} to {path} (uncommitted: --no-commit)")
                return 0
            code, output = commit_decision(path, model, number, title, first_line, last_line)
        if output:
            print(output)
        if code != 0:
            raise PostError(f"D{number} is written to {path} but tools.commit_paths refused it (exit {code})")
        print(f"D{number} · {title} committed ({box.upper()} block D{low}–D{high})")
        return 0
    if args.dry_run:
        text = read_text(path, "decision file")
    else:
        with locked(str(path) + ".lock", args.lock_timeout):
            text = read_text(path, "decision file")
    number = next_decision(text, box)
    if args.dry_run:
        print(f"decisions: {path}")
        print(f"number: D{number}")
        print(f"block: {box.upper()} D{low}–D{high}")
        print("peek: the number is not reserved; --append-decisions reserves and writes it.")
        print("dry run; nothing written.")
        return 0
    print(f"D{number}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
