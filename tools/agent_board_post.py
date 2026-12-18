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

**A number is four digits today and five or six next.** The header is `M-<n>` with at least four digits, so `M-2551`
is padded and `M-10000` is not: `MESSAGE_RE` and `REFERENCE_RE` read `\\d{4,}`, allocation stops at `M-999999`, and
every message already on the board keeps the number it has (~170 IDs/day hit a four-digit ceiling in 44 active days;
§0 S5).

**Two warnings never stop a post** (exit 0, the message still lands): a body over 2048 bytes
(`warning: body is N bytes; keep board posts short and link a doc`), and a recipient that is neither `all`, `jr`, a
model alias, nor a label that has posted, or whose newest message is a `SIGN-OFF`
(`warning: recipient '<x>' is unknown or already signed off`). A warning says what a reader would otherwise discover
later; it never changes what is written.

**The dual-write bridge** (`--bridge`, or `MU_COORD_BRIDGE=auto|on|off`, plan §2.5.3) records the message in `mu_coord`,
taking the number from SQLite's one monotonic `messages` sequence, then mirrors the identical Markdown onto the board
inside the same `<board>.lock`, so the legacy `agent_board_listen.sh` / `agent_board_wake.py` sessions still receive
it immediately. `auto` (the default) is active only when `MU_COORD_URL` is set or the database already exists: the
bridge never creates it. The board's highest number travels with the allocation as a floor (`board_max`, applied in
the store's own transaction — over HTTP too), so a board ahead of a lagging database cannot be given a number it
already carries (R3, audit-c1 M2); an answer at or below the floor is refused rather than mirrored, and a coord side
that cannot be reached still leaves the post on the board with one warning line — a coordination outage must never
stop a session posting. A bridged `SIGN-OFF` also flips the session to `signed_off` in the plane, without a second
SIGN-OFF message (audit-h W3-M2). With the bridge active, `--append-decisions` takes its number from `mu_coord`'s
unified decision sequence (D4) instead of the D42 blocks, and a PC-2 caller allocates over HTTP and leaves PC-1's
checkout uncommitted.

**At cutover the board becomes a projection.** `MU_COORD_PROJECTION_MODE=render` stops the verbatim mirror: each
bridged post rewrites the whole file from `render.py` (atomically, under the same `<board>.lock`), which is the compact
read-only view §2.4 describes. The default is `append`; a render that fails appends the message instead, with one
warning, because a session must always be able to speak.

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

from tools.agent_board_rotate import BOARD, bare_label, split_board

# What a body may not carry at column 0: the message header the scanner counts, and the Kind line the sign-off reader
# reads. Both are refused rather than escaped (the docstring says why). A decision body may not carry a `### D<n>`
# section or the status line either, for the same reason inside the decision file.
BODY_FORGER_RE = re.compile(r"^(?:## |\*\*Kind:\*\*)", re.M)
DECISION_BODY_FORGER_RE = re.compile(r"^(?:### D\d|\*\*Status of the\b)", re.M)

# The shapes a header field may take (audit-c1's L3). A label is kebab-case; a recipient is a label, a dotted id the
# board already carries (`deepseek-v4.1-flash`), or `all`, each optionally followed by a parenthesised qualifier; a Re:
# is `M-` and four or more digits, optionally with one. None of them may hold ` · `, which is how `--label 'x · to: y'`
# used to reroute a message.
LABEL_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
RECIPIENT_RE = re.compile(r"^(?P<name>[A-Za-z0-9]+(?:[.-][A-Za-z0-9]+)*)(?:\s+\((?P<note>[^()\n]*)\))?$")
REFERENCE_RE = re.compile(r"^M-\d{4,}(?:\s+\([^()\n]*\))?$")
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
# Six digits is the ceiling (plan §2.1 item 5): four are the board's padding and five/six are numbers that outgrew it.
# Formatting is `f"M-{n:04d}"`, so `M-10000` comes out unpadded and `M-2551` keeps its padding.
MAX_NUMBER = 999_999
LOCK_POLL_SECONDS = 0.05

# --- the dual-write bridge (plan §2.5 item 3) --------------------------------------------------------------
# `auto` (the default) turns the bridge on when a coordination endpoint is configured or the database already exists;
# `on` insists on it and degrades to a board-only post (one warning) when it cannot be used; `off` is today's tool.
BRIDGE_ENV = "MU_COORD_BRIDGE"
BRIDGE_MODES = ("auto", "on", "off")
COORD_URL_ENV = "MU_COORD_URL"
# How a bridged post reaches the Markdown file: `append` (the transition, the default) mirrors the verbatim message;
# `render` rewrites the whole file from `render.py` under the same lock, which is the cutover switch (§2.5, audit-h
# W3-M2). It needs an active bridge: without one there is nothing to render from, so the post appends.
PROJECTION_ENV = "MU_COORD_PROJECTION_MODE"
PROJECTION_MODES = ("append", "render")
# A body over this many UTF-8 bytes gets a warning, never a refusal: the board is a message log, and long work belongs
# in a doc the message links.
BODY_WARN_BYTES = 2048
# The recipients that are never warned about: the broadcast, the human, and (below) every model alias the readers know.
NO_WARN_RECIPIENTS = frozenset({"all", "jr", "human"})
# The board's own topic column in `mu_coord`; a legacy post has no better one, and `general` is the schema's default.
DEFAULT_TOPIC = "general"
# How a label says which role and box the bridge should register it as on its first post. A bridge registration is a
# convenience for a session that predates `mu_coord`; it never overrides a session that is already registered.
LABEL_ROLES = (("orchestrator", "orchestrator"), ("audit", "auditor"), ("builder", "builder"),
               ("pc1-", "pc_driver"), ("pc2-", "pc_driver"))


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


def read_text(path, what, *, newline=None):
    """`path`'s text, or PostError as one plain line: a missing file and a non-UTF-8 file are both refusals.

    The invalid-UTF-8 branch is audit-c1's L2: a `UnicodeDecodeError` used to reach the caller as a traceback, because
    only `OSError` was caught.
    """
    try:
        with open(path, encoding="utf-8", newline=newline) as stream:
            return stream.read()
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
    from tools.mu_coord.render import board_floor

    nxt = board_floor(text) + 1
    if nxt > MAX_NUMBER:
        raise PostError(f"the board has reached M-{MAX_NUMBER}; a message number cannot grow past six digits")
    return nxt


def body_warning(body):
    """The stderr warning for a body over `BODY_WARN_BYTES`, or "" — a warning never changes what is written."""
    size = len((body or "").encode("utf-8"))
    if size > BODY_WARN_BYTES:
        return f"body is {size} bytes; keep board posts short and link a doc"
    return ""


# Cached once: the alias table is static, and the import is lazy so this tool posts even without the reader module.
_MODEL_ALIASES = None


def _model_aliases():
    """Every model alias the board's readers know, from the inbox's own table (one source of truth, S5).

    Imported lazily so this tool still posts if the reader module is broken or absent: a missing alias table costs a
    needless warning, never a post.
    """
    global _MODEL_ALIASES
    if _MODEL_ALIASES is None:
        try:
            from tools.agent_board_inbox import RECIPIENTS

            _MODEL_ALIASES = frozenset(RECIPIENTS) | frozenset().union(*RECIPIENTS.values())
        except Exception:                       # no reader module here: nothing is a known alias
            _MODEL_ALIASES = frozenset()
    return _MODEL_ALIASES


def recipient_warnings(text, to):
    """Warnings for `--to` recipients that cannot receive: never posted here, or signed off at their newest message.

    `all`, `jr`, `human` and every model alias are always fine, and so is any label the board carries: a label is a
    live session unless its newest message is a `SIGN-OFF` (§2.1 item 5). The warning names the recipient as the caller
    wrote it (qualifier stripped), because that is the token whose typo is the thing to fix.
    """
    known = _model_aliases()
    newest_kinds = {}
    _header, messages = split_board(text)
    for message in messages:
        name = bare_label(message.label).casefold()
        if name:
            newest_kinds[name] = message.kinds  # file order: the newest message is the last one written
    warnings = []
    for part in to.split(","):
        found = RECIPIENT_RE.match(part.strip())
        if not found:
            continue                            # `check_recipients` already refused or accepted it
        name = found.group("name")
        folded = name.casefold()
        if folded in NO_WARN_RECIPIENTS or folded in known:
            continue
        kinds = newest_kinds.get(folded)
        if kinds is None or "SIGN-OFF" in kinds:
            warnings.append(f"recipient '{name}' is unknown or already signed off")
    return warnings


def warn(message):
    """One warning line on stderr; a warning never changes the exit code or what is written."""
    print(f"warning: {message}", file=sys.stderr, flush=True)


# --- the dual-write bridge (plan §2.5 item 3) --------------------------------------------------------------

class BridgeError(RuntimeError):
    """The coordination side cannot record this message; the caller still posts to the board, with one warning."""


def caller_box(explicit=None, env=None, label=None, *, env_file=None):
    """'pc1', 'pc2' or None, without refusing: `--box`, `MU_BOX`, a `pc1-`/`pc2-` label, `MU_PILOT_MACHINE`, then `.env`.

    `resolve_box` refuses a caller it cannot place, because a D42 decision number is only safe inside its own block.
    The bridge only needs to know whether this is PC-2 — which never opens a local database (D5) and relies on PC-1's
    daemon to project onto PC-1's board (`project=True`) — so it asks the same sources and answers None rather than
    raising.
    """
    env_map = os.environ if env is None else env
    for source in (explicit, env_map.get("MU_BOX")):
        box = (source or "").strip().casefold()
        if box in DECISION_BLOCKS:
            return box
    for prefix, box in LABEL_BOXES:
        if (label or "").casefold().startswith(prefix):
            return box
    machine = (env_map.get("MU_PILOT_MACHINE") or "").strip().casefold()
    if machine in DECISION_BLOCKS:
        return machine
    if env is None or env_file is not None:
        try:
            from tools.mu_coord.client import read_safe_dotenv

            dotenv_box = (read_safe_dotenv(env_file=env_file, env=env_map).get("MU_BOX") or "").strip().casefold()
            if dotenv_box in DECISION_BLOCKS:
                return dotenv_box
        except Exception:
            pass
    return None


def _coord_db_path(env):
    """The `mu_coord` database path (`$MU_COORD_DB`, else the main checkout's), or None when it cannot be resolved.

    Resolving never opens or creates anything; an unimportable/unsure `mu_coord` simply means the bridge has no
    database to write to.
    """
    try:
        from tools.mu_coord.schema import resolve_db_path

        return resolve_db_path(env=env)
    except Exception:
        return None


def _coord_client(url):
    """The `mu_coord` HTTP client for `url`, built through `tools.mu_coord.client` (U3's surface), or BridgeError.

    The client is optional here: U4 only needs the same method names `CoordStore` uses (`post_message`,
    `propose_decision`, `list_decisions`). When the module is absent or the endpoint refuses the call, the caller
    degrades to a board-only post rather than failing — a coordination outage must never stop a session posting.
    """
    try:
        from tools.mu_coord.client import CoordClient
    except Exception as exc:
        raise BridgeError(f"the mu_coord HTTP client is not available ({type(exc).__name__}: {exc})")
    # `create=False`: the bridge never brings a database into being (§2.5 item 3). Without it, an unreachable endpoint
    # on PC-1 would fall back to the local store and create the LIVE database as a side effect of a failed probe.
    for build in (lambda: CoordClient(url=url, create=False),
                  lambda: CoordClient(base_url=url, create=False),
                  lambda: CoordClient(url, create=False)):
        try:
            return build()
        except TypeError:                       # the constructor's shape differs; try the next spelling
            continue
    raise BridgeError(f"the mu_coord client at {url} could not be built")


def _labels_for(to):
    """`--to` as the store's `to_labels`: each token without its parenthesised qualifier (`all`, `jr`, `builder-97`)."""
    labels = []
    for part in (to or "").split(","):
        found = RECIPIENT_RE.match(part.strip())
        if found:
            labels.append(found.group("name"))
    return labels


def _first_reference(re_line):
    """The first `M-<n>` in `--re`, as the single integer `reply_to` the schema stores (None when there is none)."""
    found = re.search(r"M-(\d{4,})", re_line or "")
    return int(found.group(1)) if found else None


def _number_from(result):
    """The `M-<n>` a posted message came back with, as an int; BridgeError when the answer carries no number."""
    value = None
    if isinstance(result, dict):
        for key in ("number", "message_id", "id"):
            if result.get(key) is not None:
                value = result[key]
                break
    found = re.search(r"(\d+)", str(value)) if value is not None else None
    if not found:
        raise BridgeError(f"the coordination side returned no message number ({result!r})")
    return int(found.group(1))


def _decision_number(result):
    """The `D<n>` a recorded decision came back with, as an int; BridgeError when it carries none."""
    value = None
    if isinstance(result, dict):
        for key in ("id", "decision_id", "number"):
            if result.get(key) is not None:
                value = result[key]
                break
    found = re.search(r"(\d+)", str(value)) if value is not None else None
    if not found:
        raise BridgeError(f"the coordination side returned no decision number ({result!r})")
    return int(found.group(1))


def _valid_agent_classes():
    """The valid `mu_coord` session classes, read from `store.AGENT_CLASSES` when importable."""
    try:
        from tools.mu_coord.store import AGENT_CLASSES

        return frozenset(AGENT_CLASSES)
    except Exception:
        return frozenset({"deepseek", "opus", "codex", "argon", "hydrogen", "neon",
                          "argon2", "hydrogen2", "neon2", "muse", "kimi", "qwen", "minimax",
                          "glm53", "unknown"})


def _env_agent_class(env=None):
    """Valid `MU_AGENT_CLASS` from `env` (default `os.environ`), or None when unset, unknown, or invalid."""
    env_map = os.environ if env is None else env
    raw = (env_map.get("MU_AGENT_CLASS") or "").strip().casefold()
    if raw and raw != "unknown" and raw in _valid_agent_classes():
        return raw
    return None


def _glm53_model_id(name):
    """Exact GLM-5.3 model-id match: `glm-5.3` or `glm53`, optionally with a provider prefix or an
    `:effort` / `#variant` suffix. `glm-5.3-flash` is a different model and never matches."""
    text = re.sub(r"^go:", "", name)
    base = text.rsplit("/", 1)[-1]
    base = re.split(r"[:#]", base, maxsplit=1)[0]
    return base in ("glm53", "glm-5.3")


def _agent_class(model, env=None):
    """The `agent_class` a bridged legacy session registers as: valid `MU_AGENT_CLASS` first, else from `model`."""
    if env is not None:
        from_env = _env_agent_class(env)
        if from_env:
            return from_env
    name = (model or "").casefold()
    if _glm53_model_id(name):
        return "glm53"
    for needle, agent_class in (("deepseek", "deepseek"), ("claude-opus", "opus"), ("opus", "opus"),
                                ("gpt", "codex"), ("codex", "codex"), ("helium2", "hydrogen2"),
                                ("hydrogen2", "hydrogen2"), ("argon2", "argon2"), ("neon2", "neon2"),
                                ("helium", "hydrogen"), ("hydrogen", "hydrogen"),
                                ("argon", "argon"), ("neon", "neon"), ("muse", "muse"),
                                ("kimi", "kimi"), ("qwen", "qwen"), ("minimax", "minimax")):
        if needle in name:
            return agent_class
    return "unknown"


def _role_for(label):
    """The `role` a bridged legacy session registers as, from its work label: the label says what the session does."""
    name = (label or "").casefold()
    for prefix, role in LABEL_ROLES:
        if name.startswith(prefix):
            return role
    return "researcher"


class CoordBridge:
    """The `mu_coord` half of a post: reserve the number there, hand it back for the Markdown mirror.

    The bridge creates nothing on the coordination side. The database must already exist (the daemon creates it, and
    `auto` leaves the bridge off until it does), PC-2 never opens a local one (D5), and an unconfigured box behaves
    exactly like today's tool. Every failure is a `BridgeError` the caller prints as one warning: the board post
    always lands, because a coordination outage is not a reason for a session to be unable to speak.
    """

    def __init__(self, *, url="", db_path=None, box=None, agent_class=None, env=None):
        self.url = url
        self.db_path = Path(db_path) if db_path else None
        self.box = box
        self.agent_class = agent_class
        self._env = env
        self._store = None
        self._client = None

    def close(self):
        """Close the database handle, if one was opened."""
        if self._store is not None:
            self._store.close()
            self._store = None

    def _connect(self):
        """('local', CoordStore) or ('remote', client), or BridgeError saying why there is nothing to write to."""
        if self._store is not None:
            return "local", self._store
        if self._client is not None:
            return "remote", self._client
        if self.url:
            self._client = _coord_client(self.url)
            return "remote", self._client
        if self.box == "pc2":
            raise BridgeError("PC-2 never opens a local coordination database (D5) and MU_COORD_URL is not set")
        if self.db_path is None or not self.db_path.is_file():
            raise BridgeError(f"the mu_coord database {self.db_path or '(unresolved)'} does not exist and the "
                              "bridge never creates it")
        try:
            from tools.mu_coord.store import CoordStore
        except Exception as exc:
            raise BridgeError(f"the mu_coord store is not importable ({type(exc).__name__}: {exc})")
        try:
            self._store = CoordStore(self.db_path)
        except Exception as exc:
            raise BridgeError(f"cannot open the mu_coord database {self.db_path} ({type(exc).__name__}: {exc})")
        return "local", self._store

    def record_message(self, board_text, *, kind, to, re_line, body, label, model):
        """Record one message and return (number, warnings); raises BridgeError when it could not be recorded.

        The number is allocated inside the caller's board lock and always above the board's highest `M-` (R3): the
        floor travels with the call — to the server over HTTP or into the store's own transaction locally — and the
        store raises the `messages` sequence to it, so the number the mirror carries is strictly above everything the
        Markdown already has (audit-c1 M2). An answer at or below the floor is refused rather than mirrored. A session
        that predates `mu_coord` is registered on its first bridged post, with the role and box its label and
        `--box`/`MU_BOX` name.

        A `SIGN-OFF` also flips the session's status in the plane (`sign_off(post_message=False)`), so a bridged
        sign-off leaves `signed_off` behind instead of an eternally `active` session (audit-h W3-M2).
        """
        where, handle = self._connect()
        labels = _labels_for(to)
        reference = _first_reference(re_line)
        from tools.mu_coord.render import board_floor

        board_max = board_floor(board_text)
        if where == "remote":
            # Audit-c1 F3/M-2795: only PC-2 asks PC-1's daemon to project onto PC-1's board; PC-1 callers (even via
            # Tailscale IP) already hold `<board>.lock` and write the board themselves.
            remote_project = self.box == "pc2"
            result = handle.post_message(sender_label=label, sender_model=model, kind=kind, summary=body,
                                         topic=DEFAULT_TOPIC, to_labels=labels, reply_to=reference,
                                         board_max=board_max, project=remote_project)
            warnings = result.get("warnings") if isinstance(result, dict) else None
            number = _number_from(result)
            if number <= board_max:
                raise BridgeError(f"the coordination side allocated M-{number:04d}, not above the board's "
                                  f"M-{board_max:04d}")
        else:
            store = handle
            from tools.mu_coord.store import NotFoundError

            def deliver():
                return store.post_message(label, model, kind, body, topic=DEFAULT_TOPIC, to_labels=labels,
                                          reply_to=reference, board_max=board_max)

            try:
                result = deliver()
            except NotFoundError:
                # A legacy session posting for the first time: register it, then post as itself. Anything else (a
                # label that signed off, a malformed field) is the store's refusal, and the caller degrades to the
                # board.
                resolved_class = self.agent_class or _agent_class(
                    model, env=(os.environ if self._env is None else self._env)
                )
                store.register_session(label, model, agent_class=resolved_class, role=_role_for(label),
                                       box=self.box or "pc1", harness="board-post")
                result = deliver()
            number = int(result["message_id"])
            if number <= board_max:
                raise BridgeError(f"the coordination side allocated M-{number:04d}, not above the board's "
                                  f"M-{board_max:04d}")
            warnings = list(result.get("warnings") or [])
        if str(kind).upper() == "SIGN-OFF":
            self._mark_signed_off(handle, where, label, body, warnings)
        return number, warnings

    def _mark_signed_off(self, handle, where, label, body, warnings):
        """Flip the session to `signed_off` after its own verbatim SIGN-OFF was recorded (audit-h W3-M2).

        The store's `sign_off(post_message=False)` does it atomically (status, leases, open QUESTIONs, event) without
        posting a second, differently-worded SIGN-OFF. A label the plane has never seen is registered first, exactly as
        a first post does; any refusal is a warning, never a failed board post.
        """
        summary = " ".join(str(body or "").split())[:1500]
        try:
            if where == "remote":
                remote_project = self.box == "pc2"
                try:
                    handle.sign_off(label, summary=summary, record_message=False, project=remote_project)
                except TypeError:
                    handle.sign_off(label, summary=summary, record_message=False)
            else:
                handle.sign_off(label, summary=summary, post_message=False)
        except Exception as exc:                    # a status flip must never stop the board post
            warnings.append(f"coord bridge: the SIGN-OFF was recorded but the session status did not flip "
                            f"({type(exc).__name__}: {exc})")

    def render_board(self):
        """The plane's compact Markdown projection, for `MU_COORD_PROJECTION_MODE=render` (§2.5)."""
        where, handle = self._connect()
        if where == "remote":
            return handle.board()
        from tools.mu_coord.render import render_board as render

        return render(handle)

    def peek_decision(self, taken=()):
        """The next free unified `D<n>` without reserving it: the peek reads, it never advances the counter (D4/M1)."""
        where, handle = self._connect()
        taken = {int(number) for number in taken}
        if where == "remote":
            used = _decision_ids(handle.list_decisions())
            candidate = max(used) + 1 if used else 1
        else:
            used = {int(row[0]) for row in handle.conn.execute("SELECT id FROM decisions").fetchall()}
            row = handle.conn.execute("SELECT value FROM counters WHERE name = 'next_decision_id'").fetchone()
            counter = int(row[0]) if row is not None else 1
            candidate = max([counter, max(used) + 1 if used else 1])
        while candidate in used or candidate in taken:
            candidate += 1
        return candidate

    def allocate_decision(self, title, body, label, taken=()):
        """Reserve the next unified decision number and record the proposal with it; returns the number (D4).

        `next_decision_id` is the reservation (it advances the counter in its own `BEGIN IMMEDIATE`), and a number
        already in the Markdown file is skipped rather than reused when the database was never seeded by the
        importer: a spent number is a gap, a duplicated one is a wrong decision.
        """
        where, handle = self._connect()
        if where == "remote":
            return _decision_number(handle.propose_decision(title, body, proposed_by=label))
        taken = {int(number) for number in taken}
        number = None
        for _attempt in range(len(taken) + 2):
            candidate = handle.next_decision_id()
            if candidate not in taken:
                number = candidate
                break
        if number is None:
            raise BridgeError("the mu_coord decision sequence could not pass the numbers already in the file")
        handle.propose_decision(title, body, proposed_by=label, decision_id=number)
        return number


def _decision_ids(listed):
    """The decision ids in a client's `list_decisions()` answer, tolerating the dict shape the store returns."""
    ids = set()
    for item in listed or []:
        if isinstance(item, dict):
            for key in ("id", "decision_id", "number"):
                if item.get(key) is not None:
                    found = re.search(r"(\d+)", str(item[key]))
                    if found:
                        ids.add(int(found.group(1)))
                    break
    return ids


def projection_mode(env=None, warnings=None, *, env_file=None):
    """`MU_COORD_PROJECTION_MODE`: `append` (default) or `render`; an unknown value appends, with a warning."""
    env_map = os.environ if env is None else env
    raw = (env_map.get(PROJECTION_ENV) or "").strip()
    if not raw and env is None:
        try:
            from tools.mu_coord.client import read_safe_dotenv

            raw = (read_safe_dotenv(env_file=env_file, env=env_map).get(PROJECTION_ENV) or "").strip()
        except Exception:
            raw = ""
    mode = raw.casefold() or "append"
    if mode not in PROJECTION_MODES:
        if warnings is not None:
            warnings.append(f"{PROJECTION_ENV}={mode!r} is not append or render; using append")
        return "append"
    return mode


def resolve_bridge(env=None, *, label=None, explicit_box=None, mode=None):
    """(bridge, warnings): the bridge this caller should use, or (None, warnings) when it is off.

    `auto` (the default) is active only when `MU_COORD_URL` is set or the resolved database already exists; the
    bridge never creates the database (§2.5 item 3), so an unconfigured box behaves exactly like today's tool. `on`
    insists on the bridge and degrades to a board-only post with one warning when there is nothing to write to. `off`
    is always None. `mode` is `--bridge`, which wins over `MU_COORD_BRIDGE`; an unknown value is auto, with a warning,
    because a typo must not stop posts.
    """
    env_arg = env
    env = os.environ if env is None else env
    mode = (mode or env.get(BRIDGE_ENV) or "").strip().casefold() or "auto"
    warnings = []
    if mode not in BRIDGE_MODES:
        warnings.append(f"{BRIDGE_ENV}={mode!r} is not auto, on or off; using auto")
        mode = "auto"
    if mode == "off":
        return None, warnings
    raw_url = env.get(COORD_URL_ENV)
    if raw_url is None and env_arg is None:
        from tools.mu_coord.client import read_safe_dotenv

        raw_url = read_safe_dotenv(env=env).get(COORD_URL_ENV)
    url = (raw_url or "").strip()
    db_path = _coord_db_path(env)
    exists = db_path is not None and Path(db_path).is_file()
    if not url and not exists:
        if mode == "on":
            warnings.append(f"the mu_coord database {db_path or '(unresolved)'} does not exist and the bridge never "
                            "creates it; posted to the board only")
        return None, warnings
    return CoordBridge(
        url=url,
        db_path=db_path,
        box=caller_box(explicit_box, env_arg, label),
        agent_class=_env_agent_class(env),
        env=env,
    ), warnings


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


def post(path, *, kind, to, re_line, body, label, model, lock_timeout, bridge=None, projection=None):
    """Allocate the next number and write the message in one lock; returns (number, header, kind_line, warnings).

    The board is read once before the lock is taken, so a missing or unreadable board is refused without creating a
    `.lock` beside it (audit-c1's L2); the read inside the lock is the one the number comes from. With a bridge the
    number comes from `mu_coord`, allocated above the board's maximum from inside that same lock (R3); a bridge that
    cannot record is one warning in `warnings`, never a failed post.

    `projection` is `append` (default) or `render` (`MU_COORD_PROJECTION_MODE`): in `render` the message goes into the
    plane only and the whole Markdown file is rewritten from `render.py` under this same lock, which is the cutover
    switch (§2.5). A render that fails, or no bridge to render from, appends instead with one warning: a session must
    always be able to speak.
    """
    if not Path(path).is_file():
        raise PostError(f"cannot read the board {path}: not a file, so nothing was posted and no lock was taken")
    warnings = []
    mode = projection if projection is not None else projection_mode(warnings=warnings)
    with locked(str(path) + ".lock", lock_timeout):
        stamp = board_timestamp()
        text = read_text(path, "board")
        warnings.extend(recipient_warnings(text, to))
        number = None
        if bridge is not None:
            try:
                number, bridge_warnings = bridge.record_message(text, kind=kind, to=to, re_line=re_line,
                                                                body=body, label=label, model=model)
                warnings.extend(bridge_warnings)
            except BridgeError as exc:
                warnings.append(f"coord bridge: {exc}; the message was posted to the board only")
            except Exception as exc:            # no coordination failure may stop a board post
                warnings.append(f"coord bridge: {type(exc).__name__}: {exc}; "
                                "the message was posted to the board only")
        rendered = False
        if mode == "render" and bridge is None:
            warnings.append(f"{PROJECTION_ENV}=render needs an active coord bridge; the message was appended instead")
        elif number is not None and mode == "render":
            try:
                from tools.mu_coord.render import write_board_projection

                write_board_projection(path, bridge.render_board())
                rendered = True
            except Exception as exc:            # a projection failure falls back to the verbatim mirror
                warnings.append(f"coord projection: {type(exc).__name__}: {exc}; the message was appended instead")
        if not rendered:
            if number is None:
                number = next_number(text)
            message, header, kind_line = message_text(number, stamp, model, label, to, kind, re_line, body)
            append_message(path, message, text)
        else:
            _, header, kind_line = message_text(number, stamp, model, label, to, kind, re_line, body)
    return number, header, kind_line, warnings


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


def commit_decision(path, model, number, title, first_line, last_line, *, block=""):
    """Commit only the inserted hunk through tools.commit_paths; returns its exit code and output.

    `commit_paths` runs in the file's own checkout (it reads git from its working directory), so this module's checkout
    goes on its PYTHONPATH — the decision file can be reviewed in a worktree without the tool being installed there.
    `block` is where the number came from, for the commit body: the caller's D42 block, or `mu_coord`'s unified
    sequence when the bridge is active.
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
    allocated = (f"Allocated inside its D42 block ({block}) by tools/agent_board_post.py."
                 if block else "Allocated from mu_coord's unified decision sequence by tools/agent_board_post.py.")
    message = (f"docs(decisions): D{number} · {title}\n\n"
               f"{allocated}\n\n"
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
        if hasattr(sys.stdin, "buffer"):
            return sys.stdin.buffer.read().decode("utf-8")
        return sys.stdin.read()
    return read_text(path, "body", newline="")


def _decision_title(value):
    """The `### D<n> · <title>` title: one line, and no ` · `, which the section line would read as a field."""
    title = _check_token(value, "decision title", allow_parens=True)
    if "·" in title:
        raise PostError(f"decision title {value!r} carries a ` · `, which the section line would read as a "
                        "field; nothing written")
    return title


def _bridge_call(method, *args):
    """Run a bridge allocation, turning a BridgeError (or any coord error) into one plain PostError line.

    A decision number has to be reserved where the unified sequence lives, so unlike a message the tool cannot
    degrade to a legacy allocation: a legacy `D44` taken during an outage could be reissued by `mu_coord` later.
    Refusing with one line leaves nothing half-written, which is the safe half of that trade.
    """
    try:
        return method(*args)
    except PostError:
        raise
    except Exception as exc:
        detail = str(exc) if isinstance(exc, BridgeError) else f"{type(exc).__name__}: {exc}"
        raise PostError(f"the coord bridge could not allocate a decision number ({detail}); nothing written")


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
    ap.add_argument("--bridge", choices=BRIDGE_MODES, default=None,
                    help="dual-write this post to mu_coord: auto (default: on when $MU_COORD_URL is set or the database "
                         "already exists), on, or off; overrides $MU_COORD_BRIDGE")
    args = ap.parse_args(argv)

    bridge = None
    try:
        model = check_model(resolve_model(args.model))
        label = check_label(args.label)
        # The bridge is resolved for every caller (a message and a decision both need to know); it stays None when
        # MU_COORD_BRIDGE=off or `auto` finds no endpoint and no database, which is exactly today's tool.
        bridge, bridge_warnings = resolve_bridge(None, label=label, explicit_box=args.box, mode=args.bridge)
        if args.append_decisions or args.decision:
            return _decisions(args, label, model, bridge=bridge, bridge_warnings=bridge_warnings)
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
        warnings = [*bridge_warnings]
        overlong = body_warning(body)
        if overlong:
            warnings.append(overlong)
        if args.dry_run:
            # A dry run takes no lock and writes nothing (L1), so it keeps the board's own number: only a real post
            # asks `mu_coord`, and the bridge is not touched here.
            text = read_text(args.board, "board")
            number = next_number(text)
            _message, header, kind_line = message_text(number, board_timestamp(), model, label, to, kind,
                                                      re_line, body)
            warnings.extend(recipient_warnings(text, to))
            if bridge is not None:
                warnings.append("the bridge is active; a real post takes its number from mu_coord")
            print(f"board: {args.board}")
            print(f"number: M-{number:04d}")
            print(f"block: none (a message has no decision block)")
            print(header)
            print(kind_line)
            for message in warnings:
                warn(message)
            print("dry run; nothing written.")
            return 0
        number, header, kind_line, post_warnings = post(
            args.board, kind=kind, to=to, re_line=re_line, body=body, label=label, model=model,
            lock_timeout=args.lock_timeout, bridge=bridge)
        for message in [*warnings, *post_warnings]:
            warn(message)
        print(f"posted M-{number:04d} to {args.board}")
        print(header)
        return 0
    except PostError as exc:
        print(f"agent_board_post: {exc}", file=sys.stderr)
        return 1
    finally:
        if bridge is not None:
            bridge.close()


def _decisions(args, label, model, bridge=None, bridge_warnings=()):
    """Allocate one decision number inside the caller's block; write and commit the section only when asked.

    `--decision` alone is a peek: it reads under the lock, prints the number and holds nothing (M1). Only
    `--append-decisions` reserves, because it allocates and writes in one lock. The file is the main checkout's unless
    `--decisions` names another path, and a write outside the main checkout is refused (M2).

    With the bridge active the number comes from `mu_coord`'s unified sequence instead (D4), which is why this
    function hands over to `_decisions_unified` before any block is consulted.
    """
    for message in bridge_warnings:
        warn(message)
    if bridge is not None:
        return _decisions_unified(args, label, model, bridge)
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
        title = _decision_title(args.title)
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
            code, output = commit_decision(path, model, number, title, first_line, last_line,
                                           block=f"{box.upper()} D{low}–D{high}")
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


def _decisions_unified(args, label, model, bridge):
    """Decisions with the bridge active: the number comes from `mu_coord`'s one unified sequence (D4).

    There are no D42 blocks here — the sequence already knows every number whichever box took it — so the caller
    needs no `--box` and cannot be refused for lacking one. `--append-decisions` reserves the number in the store and
    records an agent proposal with it before writing the section to the decision file exactly as the legacy path
    does; `--decision` peeks by reading the counter and the ids and advancing neither. A number the decision file
    already carries is skipped when the database was never seeded by the importer (a gap is harmless, a duplicate is
    not). A caller allocating over HTTP — every PC-2 caller, which has no local database (D5) — never commits PC-1's
    checkout: PC-1's orchestrator commits the section.
    """
    path = Path(args.decisions) if args.decisions else default_decisions_path()
    path = Path(os.path.abspath(path))
    text = read_text(path, "decision file")
    taken = {int(found) for found in DECISION_RE.findall(text)}
    if args.append_decisions:
        if not args.title or not args.body:
            raise PostError("--append-decisions needs --title and --body")
        body = check_body(_read_body(args.body), decision=True)
        if not body.strip():
            raise PostError("the decision body is empty; nothing written")
        title = _decision_title(args.title)
        check_decision_target(path)
        if args.dry_run:
            # No lock and no reservation on a dry run: it only reads what the sequence would hand out next (L1/M1).
            number = _bridge_call(bridge.peek_decision, taken)
            _joined, first_line, last_line, warning = insert_decision(text, number, title, body)
            if warning:
                print(warning, file=sys.stderr, end="")
            print(f"decisions: {path}")
            print(f"number: D{number}")
            print("block: unified (mu_coord sequence)")
            print(f"lines: {first_line}-{last_line}")
            print("dry run; nothing written.")
            return 0
        number = _bridge_call(bridge.allocate_decision, title, body, label, taken)
        with locked(str(path) + ".lock", args.lock_timeout):
            current = read_text(path, "decision file")
            joined, first_line, last_line, warning = insert_decision(current, number, title, body)
            if warning:
                print(warning, file=sys.stderr, end="")
            path.write_text(joined, encoding="utf-8")
        if args.no_commit:
            print(f"wrote D{number} to {path} (uncommitted: --no-commit)")
            return 0
        if bridge.url:
            print(f"wrote D{number} to {path} (uncommitted: allocated over HTTP; PC-1's orchestrator commits the "
                  "section)")
            return 0
        code, output = commit_decision(path, model, number, title, first_line, last_line)
        if output:
            print(output)
        if code != 0:
            raise PostError(f"D{number} is written to {path} but tools.commit_paths refused it (exit {code})")
        print(f"D{number} · {title} committed (mu_coord's unified sequence)")
        return 0
    number = _bridge_call(bridge.peek_decision, taken)
    if args.dry_run:
        print(f"decisions: {path}")
        print(f"number: D{number}")
        print("block: unified (mu_coord sequence)")
        print("peek: the number is not reserved; --append-decisions reserves and writes it.")
        print("dry run; nothing written.")
        return 0
    print(f"D{number}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
