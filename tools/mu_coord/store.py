"""The coordination store: sessions, leases, tasks, messages, deliveries, artifacts, decisions, events.

`CoordStore` is the whole service contract of AGENT_COORDINATION_V2_PLAN §2.3 over the SQLite WAL schema of §2.2. It is
plain Python and stdlib only — the FastAPI/MCP surface of Wave 2 is a thin layer over these methods — and **every write
runs inside one `BEGIN IMMEDIATE` transaction**, which is what replaces the board's read-then-append race with an
atomic operation. Two hundred sessions could post at the same instant and each would get its own number, because the
number is allocated under the write lock, not before it.

What it exists to fix, method by method:

- **No silent routing drops.** `post_message` resolves each recipient against `sessions` and records a `pending`
  delivery for a live session, or a `dlq` row *with a reason* for an unknown, paused or signed-off one, and returns
  those reasons as `warnings`. A message to a dead label is visible, not swallowed.
- **No zombie claims.** A lease has a TTL, a strictly monotonic `fencing_token`, and a holder. A stale holder cannot
  renew or verify with an old token; an expired lease is reclaimed on the next claim. `owner_pid` liveness is probed
  with `os.kill(pid, 0)` **only when the caller and the lease are on the same box** (D5/S10: PC-1 must never read PC-2's
  PID table, where a recycled PID would mean nothing).
- **No cross-PC screen surprises.** Claiming `pc:pc1` for a Madden launch while PC-2 holds `pc:pc2` posts a
  `pc1.launch_warning` NOTICE straight into PC-2's holder's inbox, because a PC-1 launch kicks PC-2's offline EA client.
- **Competing consumers.** `claim_task` is a compare-and-set on `open|partial` with every `blocked_by` task closed, so
  N auditors racing for the next review produce exactly one winner, and a paused auditor's queue is claimable by the
  next one. `branch_name` + `ready_to_merge` carry a PC-2 audited branch to the PC-1 orchestrator's merge.
- **One decision sequence (D4).** `next_decision_id` allocates from `counters('next_decision_id')` inside the write
  lock, skipping any id that already exists, so `D100`/`D101` stay where they are while the next PC-1 decision is
  `D47` — no more two-block split, and no more two boxes taking the same number.
- **Cross-box text.** `put_artifact` stores a ≤128 KiB UTF-8 brief/receipt and `get_artifact` returns it, so PC-1
  reads PC-2's run receipt without `scp` and without a path that only exists on the other machine.

Timestamps are the schema's strict `YYYY-MM-DDTHH:MM:SSZ`. Nothing here reads or writes the Markdown board, Postgres
or Madden: this is the store, and `render.py`/`migrate_board.py` are its only neighbours in this unit.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path

from tools.mu_coord.schema import (
    connect,
    from_iso,
    init_schema,
    iso_age_seconds,
    resolve_db_path,
    to_iso,
    utc_now,
)

# The seven kinds the board header defines; HANDOVER is the older spelling the board used three times and is
# normalised once here, exactly as tools/agent_board_rotate.py does for its own open-item rules.
KINDS = ("NOTICE", "CLAIM", "ANSWER", "QUESTION", "HANDOFF", "RELEASE", "SIGN-OFF")
KIND_ALIASES = {"HANDOVER": "HANDOFF"}

# The roles a session may hold (§2.2 `sessions.role`), plus the per-box spellings a caller may pass instead of
# `pc_driver` when the box is the interesting part. Whatever a session stores, role matching also accepts its box.
SESSION_ROLES = ("builder", "auditor", "orchestrator", "pc_driver", "researcher", "human", "pc1", "pc2")
# The human's authority is not a label a caller can type: every method that would give a caller JR's power (the
# `human` role, a `principal='human'` message, a decision, a human-only release or verdict) takes `jr=True`, which the
# HTTP server sets only for a request carrying `X-Mu-JR-Token` equal to the server's own `MU_COORD_JR_TOKEN`. Audit-c1's
# M-2655/M1: without it, an agent's loopback POST read `decided_by: jr` and a forged `principal: human` message stood.
JR_TOKEN_ENV = "MU_COORD_JR_TOKEN"
AGENT_CLASSES = ("deepseek", "opus", "codex", "argon", "hydrogen", "neon", "argon2", "hydrogen2", "neon2", "muse",
                 "kimi", "qwen", "minimax", "glm53", "unknown")
BOXES = ("pc1", "pc2")
STATUSES = ("active", "paused", "signed_off")
PRINCIPALS = ("agent", "human")

# The task lifecycle. A transition outside this map is refused, which is what stops a task jumping from `open`
# straight to `closed` and skipping the review the state machine exists to record. A state may repeat itself, so a
# caller can update `branch_name`/`summary` without inventing a transition; `closed` reopens only to `partial`, which
# is how a recheck that finds a defect reopens the same trace instead of a new one.
TASK_STATES = ("open", "claimed", "in_review", "ready_to_merge", "partial", "closed", "blocked_jr", "canceled")
TASK_TRANSITIONS = {
    "open": {"open", "claimed", "blocked_jr", "canceled"},
    "claimed": {"claimed", "open", "in_review", "partial", "ready_to_merge", "blocked_jr", "canceled", "closed"},
    "in_review": {"in_review", "claimed", "partial", "ready_to_merge", "blocked_jr", "canceled", "closed"},
    "ready_to_merge": {"ready_to_merge", "partial", "canceled", "closed"},
    "partial": {"partial", "claimed", "blocked_jr", "canceled", "closed"},
    "blocked_jr": {"blocked_jr", "open", "claimed", "canceled", "closed"},
    "closed": {"closed", "partial"},
    "canceled": {"canceled"},
}
# The states that are a verdict on an `audit` task. Only an auditor or the human may set them (JR, §2.3): a builder
# fixing what the audit found cannot declare its own fix reviewed and closed.
VERDICT_STATES = frozenset({"closed", "ready_to_merge"})
OPEN_TASK_STATES = ("open", "claimed", "in_review", "ready_to_merge", "partial", "blocked_jr")
CLAIMABLE_TASK_STATES = ("open", "partial")

# D5: text artifacts/receipts live in the database so the other box can read them; 131072 bytes is §2.2's cap.
ARTIFACT_MAX_BYTES = 131_072
# A message summary is a summary: the soft limit is truncated (with a warning) rather than refused.
SUMMARY_SOFT_LIMIT = 1500
# The verbatim `body` is the full text and is refused above this many UTF-8 bytes (audit-cp M-2848 L2): without a cap
# a 20 MB post was accepted, and `append` writes the body to the board. 64 KiB keeps every realistic notice, hand-off
# and audit report inline (the auditor's reports run to a few KB) while anything longer belongs in an `ART-` artifact.
# It is measured in bytes, not characters, so a multibyte body cannot smuggle four times the storage past the cap;
# a body at or below the limit is stored and read back byte-exact.
BODY_HARD_LIMIT = 65_536

# The two hardware resources whose interaction D5 cares about, and the event/trace name of the PC-1 hook.
PC1_KEY = "pc:pc1"
PC2_KEY = "pc:pc2"
LAUNCH_WARNING_TRACE = "pc1.launch_warning"

# `all` and the human are addressing tokens rather than session rows: `all` expands to the active sessions and the
# human gets a pending delivery he can read from the rendered board or the CLI, even though he has no session row.
ALL_TOKEN = "all"
HUMAN_TOKENS = frozenset({"jr", "human"})

# A live label is ASCII kebab-case, the board's own rule (`tools/agent_board_post.LABEL_RE`, `CLAUDE.md`): letters,
# digits and single hyphens, starting and ending alphanumeric. Audit-c1 P3 (M-2711): the board and the store are read by
# eye, so a label that merely *looks* like `jr` — zero-width characters, fullwidth `ｊｒ`, Cyrillic `јr` — is refused on
# every live registration/write path rather than stored beside the real one. `migrate_board` imports historical labels
# with raw INSERTs (`migrate_board.py:305`), so an older spelling still imports without weakening a live path.
LABEL_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
# A live model id is one token matching `tools/agent_board_post.MODEL_RE` (audit-c1 F1/M-2795): letters, digits,
# and `. _ + / -`, starting alphanumeric, so `sender_model="x (jr)"` or `"x (orchestrator-9)"` can never spoof
# another sender label in `from: <model> (<label>)` when legacy parsers read the board.
MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+/-]*$")

_ART_REF_RE = re.compile(r"^art:ART-\d{4,}$")
_BOXED_REF_RE = re.compile(r"^(?P<box>pc1|pc2):(?P<rel>.+)$")
_WINDOWS_ABS_RE = re.compile(r"^[A-Za-z]:[\\/]")
# ASCII control chars (\x00-\x1f, \x7f) and Unicode line/paragraph separators (\u2028, \u2029) are refused in
# non-summary header/Kind fields so no message metadata can inject a column-0 header into AGENT_CONVERSATION.md.
_CONTROL_OR_LINE_SEP_RE = re.compile(r"[\x00-\x1f\x7f\u0085\u2028\u2029]")

# `has_full_body` says `body` holds text the summary does not. `post_message` derives the summary by stripping the
# body, so a body that differs from its summary only by trailing (or leading) whitespace is the same text, not a
# fuller copy, and must not advertise a `show` hint (audit-cp M-2848 NIT, R2). The trim set matches Python `str.strip()`:
# ASCII whitespace (including \x1c-\x1f), NEL, NBSP, Ogham space (U+1680), U+2000-U+200A, LS/PS, NNBSP (U+202F),
# MMSP (U+205F), and ideographic space (U+3000).
_TRAILING_WHITESPACE_SQL = ("char(9, 10, 11, 12, 13, 28, 29, 30, 31, 32, 133, 160, 5760, "
                            "8192, 8193, 8194, 8195, 8196, 8197, 8198, 8199, 8200, 8201, 8202, "
                            "8232, 8233, 8239, 8287, 12288)")
HAS_FULL_BODY_SQL = f"(body IS NOT NULL AND TRIM(body, {_TRAILING_WHITESPACE_SQL}) <> summary)"

# The inbox's own column list: every field a session routes on, deliberately without `body` (audit-cp M-2848 L2), so
# an inbox poll does not carry every stored 64 KiB body; `has_full_body` and a `show M-<n>` read keep the full text
# one call away.
_INBOX_COLUMNS = ("m.id, m.trace_id, m.reply_to, m.sender_label, m.sender_model, m.principal, m.kind, m.topic,"
                  " m.to_labels_json, m.to_roles_json, m.summary, m.artifact_path, m.created_at")


# ------------------------------------------------------------------------------------------------- exceptions ---

class CoordError(RuntimeError):
    """Base for every refusal the store makes; the message is one plain, actionable line."""


class NotFoundError(CoordError):
    """The session, task, lease, message, decision or artifact named does not exist."""


class ValidationError(CoordError):
    """An argument is outside the shape the schema stores."""


class SessionSignedOffError(CoordError):
    """The session has signed off: it holds nothing, and reusing its label needs `allow_reopen=True`."""


class LeaseConflictError(CoordError):
    """A live lease is held by someone else; the message names holder, purpose, PID and expiry."""


class FencingTokenError(CoordError):
    """A renew carried a token that is not the lease's current one, so it is a stale writer."""


class TaskConflictError(CoordError):
    """The task is no longer claimable (already claimed, or a blocker is not closed)."""


class TaskTransitionError(CoordError):
    """The requested state change is not legal from the task's current state, or the actor may not make it."""


class NotPermittedError(CoordError):
    """The actor is not the lease/verdict owner and is not an orchestrator or the human."""


class DatabaseBusyError(CoordError):
    """The coordination database write lock remained busy past the server timeout; retry shortly."""


# ---------------------------------------------------------------------------------------------------- helpers ---

def is_sqlite_busy(exc):
    """Recognise SQLite's busy and locked errors, including extended result codes."""
    code = getattr(exc, "sqlite_errorcode", None)
    if code is not None:
        return (code & 0xff) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
    return bool(re.search(r"\b(?:locked|busy)\b", str(exc), re.IGNORECASE))


def _required(value, what):
    """`value` stripped as a non-empty string, or ValidationError."""
    text = "" if value is None else str(value).strip()
    if not text:
        raise ValidationError(f"{what} is required and was empty")
    return text


def _choice(value, choices, what):
    text = _required(value, what).casefold()
    if text not in choices:
        raise ValidationError(f"{what} {value!r} is not one of {', '.join(choices)}")
    return text


def _reject_reserved_human_label(label, *, jr, what="session label"):
    """Refuse `jr`/`human` (any case) unless `jr=True`, so agents cannot claim or act under JR's label (N4)."""
    if str(label or "").strip().casefold() in HUMAN_TOKENS and not jr:
        raise NotPermittedError(
            f"{what} {label!r} is reserved for JR and cannot be self-asserted; a request needs "
            f"{JR_TOKEN_ENV} (X-Mu-JR-Token)")


def _label(value, what="session label"):
    """A live label: required, and ASCII kebab-case (`^[a-z0-9]+(?:-[a-z0-9]+)*$`) per audit-c1 P3/M-2711."""
    _validate_single_line(value, what, reject_delimiter=True)
    text = _required(value, what)
    if not LABEL_RE.match(text):
        raise ValidationError(
            f"{what} {value!r} is not ASCII kebab-case; a label is lowercase letters, digits and single hyphens "
            f"({LABEL_RE.pattern}), so a lookalike (zero-width, fullwidth, Cyrillic) can never sit beside a real one")
    return text


def _model_id(value, what="model id"):
    """A live model id: single-line, required, and matching `MODEL_RE` (audit-c1 F1/M-2795)."""
    _validate_single_line(value, what, reject_delimiter=True)
    text = _required(value, what)
    if not MODEL_RE.match(text):
        raise ValidationError(
            f"{what} {value!r} is not a single-token model id ({MODEL_RE.pattern}); "
            f"letters, digits and . _ + / - only so a model id cannot forge another sender label")
    return text


def _json_list(values, what):
    """A JSON array for a `*_json` column; a string is one item rather than a list of characters."""
    if values is None:
        return "[]"
    if isinstance(values, str):
        values = [values]
    items = []
    for value in values:
        text = "" if value is None else str(value).strip()
        if text and text not in items:
            items.append(text)
    return json.dumps(items)


def _load_json(text, default):
    try:
        value = json.loads(text or "")
    except (TypeError, ValueError):
        return default
    return value if isinstance(value, list) else default


def _message_number(message_id):
    return f"M-{int(message_id):04d}"


def _validate_single_line(value, what, *, reject_delimiter=False):
    """Refuse control characters, line breaks, and (optionally) the header delimiter `' · '` in metadata fields."""
    if value is None:
        return None
    text = str(value)
    if _CONTROL_OR_LINE_SEP_RE.search(text):
        raise ValidationError(
            f"{what} contains a control character or line separator; header fields must be single-line"
        )
    if reject_delimiter and " · " in text:
        raise ValidationError(
            f"{what} contains the header separator ' · '; header fields cannot forge board delimiters"
        )
    return text


def validate_reference(value, what="artifact path"):
    """A box-prefixed repo-relative path (`pc1:...`) or `art:ART-NNNN`, or None; absolute paths are refused.

    The rule is S10's: PC-1 cannot read PC-2's `/home/jean-rafael/...`, so a reference that is an absolute path is
    meaningless on the other machine and is refused rather than stored. `..` is refused for the same reason one level
    down — a path that climbs out of the checkout is not portable either.
    """
    if value is None:
        return None
    _validate_single_line(value, what, reject_delimiter=True)
    text = str(value).strip()
    if not text:
        return None
    if _ART_REF_RE.match(text):
        return text
    if os.path.isabs(text) or text.startswith("~") or _WINDOWS_ABS_RE.match(text):
        raise ValidationError(f"{what} {text!r} is an absolute path; use a box-prefixed repo-relative path "
                              f"(pc1:docs/...) or art:ART-NNNN so the other box can resolve it")
    found = _BOXED_REF_RE.match(text)
    if not found:
        raise ValidationError(f"{what} {text!r} is not box-prefixed; use pc1:<repo-relative path>, "
                              f"pc2:<repo-relative path> or art:ART-NNNN")
    rel = found.group("rel")
    if rel.startswith("/") or rel.startswith("~") or "\\" in rel:
        raise ValidationError(f"{what} {text!r} does not hold a repo-relative path after its box prefix")
    if ".." in Path(rel).parts:
        raise ValidationError(f"{what} {text!r} climbs out with '..'; references must stay inside the checkout")
    return text


def _validate_rel_path(value, what="rel_path"):
    """A repo-relative path with no absolute form and no `..`; None stays None."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if os.path.isabs(text) or text.startswith("~") or _WINDOWS_ABS_RE.match(text):
        raise ValidationError(f"{what} {text!r} is absolute; artifacts store a repo-relative path")
    if "\\" in text or text.startswith("/"):
        raise ValidationError(f"{what} {text!r} is not a plain repo-relative path")
    if ".." in Path(text).parts:
        raise ValidationError(f"{what} {text!r} climbs out with '..'")
    return text


class CoordStore:
    """One connection to the coordination database; every method is safe against a concurrent CoordStore.

    A store is a handle, not a lock: several stores may point at the same file (in one process or across processes)
    and SQLite's WAL plus `BEGIN IMMEDIATE` serialises their writes. One store is itself a single connection, so a
    caller sharing **the same store** between threads serialises its calls (the Wave 2 server does).
    """

    def __init__(self, db_path=None, *, busy_timeout_ms=None):
        self.db_path = resolve_db_path(db_path) if db_path is None else Path(db_path)
        self.conn = (
            connect(self.db_path)
            if busy_timeout_ms is None
            else connect(self.db_path, busy_timeout_ms=busy_timeout_ms)
        )
        init_schema(self.conn)

    # -- plumbing ---------------------------------------------------------------------------------------------

    @contextmanager
    def _write(self):
        """One `BEGIN IMMEDIATE` transaction: the write lock is taken up front, then everything or nothing lands."""
        cur = self.conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        try:
            yield cur
        except BaseException:
            try:
                self.conn.execute("ROLLBACK")
            except Exception:                       # already rolled back, or the transaction never started
                pass
            raise
        else:
            self.conn.execute("COMMIT")
        finally:
            cur.close()

    def close(self):
        """Close the connection; a store is not usable after this."""
        self.conn.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.close()
        return False

    def _session(self, cur, label, *, required=True):
        row = cur.execute("SELECT * FROM sessions WHERE label = ?", (label,)).fetchone()
        if row is None and required:
            raise NotFoundError(f"no session registered with the label {label!r}; register it first")
        return row

    def _actor_role(self, cur, label):
        """The actor's role, with `jr`/`human` recognised without a session row (the human acts through the CLI)."""
        text = (label or "").strip().casefold()
        if text in HUMAN_TOKENS:
            return "human"
        row = self._session(cur, label, required=False)
        return row["role"] if row is not None else None

    def _event(self, cur, event_type, actor_label, entity_type, entity_id, payload=None, principal="agent"):
        cur.execute(
            "INSERT INTO events (event_type, actor_label, principal, entity_type, entity_id, payload_json, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (event_type, actor_label, principal, entity_type, str(entity_id), json.dumps(payload or {}), to_iso()),
        )

    def _next_counter(self, cur, name):
        """The next value of a monotonic counter, stored already incremented inside the caller's transaction.

        A counter row is created on first use at 1; every later call returns the stored value and stores value + 1,
        so two callers in two transactions can never receive the same number. `fencing_token`, `task_id` and
        `artifact_id` are all this function.
        """
        row = cur.execute("SELECT value FROM counters WHERE name = ?", (name,)).fetchone()
        if row is None:
            value = 1
            cur.execute("INSERT INTO counters (name, value) VALUES (?, ?)", (name, value + 1))
        else:
            value = int(row["value"])
            cur.execute("UPDATE counters SET value = ? WHERE name = ?", (value + 1, name))
        return value

    def _purge_expired(self, cur, resource_key=None, *, now=None):
        """Delete leases whose TTL has run out, emitting `lease.expire` for each; returns the keys purged.

        Reclaiming on read/claim/expiry is what makes a TTL real without a background sweeper: a dead session's claim
        stops blocking the next session the moment its lease expires, and the audit stream says that is what happened.
        """
        now_iso = to_iso(now)
        if resource_key is None:
            rows = cur.execute("SELECT * FROM leases WHERE expires_at <= ?", (now_iso,)).fetchall()
        else:
            rows = cur.execute("SELECT * FROM leases WHERE resource_key = ? AND expires_at <= ?",
                               (resource_key, now_iso)).fetchall()
        purged = []
        for row in rows:
            cur.execute("DELETE FROM leases WHERE resource_key = ?", (row["resource_key"],))
            self._event(cur, "lease.expire", row["holder_label"], "lease", row["resource_key"],
                        {"purpose": row["purpose"], "expires_at": row["expires_at"],
                         "fencing_token": row["fencing_token"], "box": row["box"]})
            purged.append(row["resource_key"])
        return purged

    # =========================================================================================== sessions ===

    def register_session(self, label, model, agent_class, role, box, pid=None, harness=None, conversation_id=None,
                         *, allow_reopen=False, jr=False):
        """Register (or re-register) a session; a signed-off label is refused unless `allow_reopen=True`.

        A re-register keeps the session's `started_at` — a session restarting its harness is the same session — and
        refreshes its model, PID, harness and heartbeat. Reusing a label whose session *signed off* is refused, because
        the board's sign-off is the declaration that the label holds nothing and a new session under the old label
        would make every earlier SIGN-OFF read as this one's; the caller that really means it passes `allow_reopen`,
        which starts the session afresh.

        **`role='human'` needs `jr=True`** (audit-c1 M1, audit-h W3-M3): the role is what may close an audit task or
        force a live lease, so no agent may claim it for itself; only the server, on a request carrying JR's token,
        passes `jr=True`.
        """
        label = _required(label, "session label")
        _reject_reserved_human_label(label, jr=jr, what="session label")
        label = _label(label, "session label")
        model = _model_id(model, "model id")
        agent_class = _choice(agent_class, AGENT_CLASSES, "agent_class")
        role = _choice(role, SESSION_ROLES, "role")
        if role == "human" and not jr:
            raise NotPermittedError(
                f"the role 'human' is JR's and cannot be self-asserted; a request needs {JR_TOKEN_ENV} (X-Mu-JR-Token) "
                f"to register as the human")
        box = _choice(box, BOXES, "box")
        now = to_iso()
        with self._write() as cur:
            existing = self._session(cur, label, required=False)
            reopened = False
            if existing is not None:
                if existing["status"] == "signed_off" and not allow_reopen:
                    raise SessionSignedOffError(
                        f"the label {label!r} signed off at {existing['signed_off_at']}; a label is not reused after "
                        f"its SIGN-OFF — pick a new label, or pass allow_reopen=True to start it afresh")
                reopened = existing["status"] == "signed_off"
                cur.execute(
                    "UPDATE sessions SET model = ?, agent_class = ?, role = ?, box = ?, status = 'active', pid = ?,"
                    " harness = ?, conversation_id = ?, started_at = ?, last_heartbeat_at = ?, signed_off_at = NULL,"
                    " signoff_summary = NULL WHERE label = ?",
                    (model, agent_class, role, box, pid, harness, conversation_id,
                     now if reopened else existing["started_at"], now, label),
                )
                self._event(cur, "session.reopen" if reopened else "session.register", label, "session", label,
                            {"model": model, "role": role, "box": box})
            else:
                cur.execute(
                    "INSERT INTO sessions (label, model, agent_class, role, box, status, pid, harness, conversation_id,"
                    " started_at, last_heartbeat_at) VALUES (?, ?, ?, ?, ?, 'active', ?, ?, ?, ?, ?)",
                    (label, model, agent_class, role, box, pid, harness, conversation_id, now, now),
                )
                self._event(cur, "session.start", label, "session", label,
                            {"model": model, "role": role, "box": box})
            row = self._session(cur, label)
            return dict(row)

    def heartbeat(self, label, *, status=None, jr=False):
        """Refresh a session's heartbeat, optionally switching `active` ↔ `paused`, and keep its leases alive.

        Q1's rule is that a normal lease is auto-renewed on heartbeat: the session is demonstrably alive, so the thing
        it claimed is still its own. Each lease it holds that has not yet expired has its `expires_at` pushed out by its
        own TTL (the span between its `heartbeat_at` and `expires_at`), so a PC run's 180 minutes stay 180 minutes and a
        file claim's 30 stay 30. An already-expired lease is not resurrected — that is a new claim with a new token.
        """
        label = _required(label, "session label")
        _reject_reserved_human_label(label, jr=jr, what="session label")
        label = _label(label, "session label")
        if status is not None:
            status = _choice(status, ("active", "paused"), "status")
        now = utc_now()
        now_iso = to_iso(now)
        with self._write() as cur:
            session = self._session(cur, label)
            if session["status"] == "signed_off":
                raise SessionSignedOffError(
                    f"the session {label!r} signed off at {session['signed_off_at']} and cannot heartbeat; "
                    f"register it again with allow_reopen=True")
            if status is None:
                status = session["status"]
            cur.execute("UPDATE sessions SET last_heartbeat_at = ?, status = ? WHERE label = ?",
                        (now_iso, status, label))
            if status != session["status"]:
                self._event(cur, "session.resume" if status == "active" else "session.pause", label,
                            "session", label, {"from": session["status"], "to": status})
            for lease in cur.execute("SELECT * FROM leases WHERE holder_label = ?", (label,)).fetchall():
                ttl = _lease_ttl_seconds(lease)
                if ttl <= 0 or lease["expires_at"] <= now_iso:
                    continue
                cur.execute("UPDATE leases SET heartbeat_at = ?, expires_at = ? WHERE resource_key = ?",
                            (now_iso, to_iso(now + timedelta(seconds=ttl)), lease["resource_key"]))
            return dict(self._session(cur, label))

    def sign_off(self, label, *, landed=None, open_items=None, summary="", post_message=True, jr=False,
                 board_max=None):
        """Sign a session off atomically: status, released leases, closed QUESTIONS, one SIGN-OFF message, events.

        Everything lands in one transaction, so no observer sees a session that has signed off while still holding a
        lease or before its SIGN-OFF message exists. The rules, in order:

        - status becomes `signed_off` with `signed_off_at` and the summary;
        - every lease the session holds is released, **except a detached one** — `owner_pid` set to a process other than
          the session's own PID, i.e. a pilot run that outlives the chat session. That lease survives until its PID is
          gone or an orchestrator force-releases it, and its survival is recorded as a `lease.transfer_requested` event
          rather than being silently dropped;
        - its open QUESTIONs are closed with a `question.close` event each (§2.2 has no status column on a message, so
          the audit stream is where a closure is recorded);
        - one `SIGN-OFF` message is posted to `all, jr`, carrying the five lines the board's header asks for — unless
          `post_message=False`, which the board bridge passes after recording the session's own verbatim SIGN-OFF, so a
          bridged sign-off flips the session instead of duplicating the message (audit-h W3-M2);
        - a `session.signoff` event records it.
        Signing off twice is a no-op: the second call returns the already-signed-off session and posts nothing.
        """
        label = _required(label, "session label")
        _reject_reserved_human_label(label, jr=jr, what="session label")
        label = _label(label, "session label")
        with self._write() as cur:
            session = self._session(cur, label)
            if session["status"] == "signed_off":
                return dict(session)
            # Refuse an oversized sign-off before any mutation, now that the session state is known: an unknown
            # label is NotFoundError and a repeated sign-off is the no-op above, never a ValidationError
            # (audit-cp M-2870 NIT 1).
            raw_signoff_bytes = (len(_one_line(landed).encode("utf-8"))
                                 + len(_one_line(open_items).encode("utf-8"))
                                 + len(_one_line(summary).encode("utf-8")))
            if raw_signoff_bytes > BODY_HARD_LIMIT:
                _validate_signoff_body_bytes(raw_signoff_bytes)
            leases = cur.execute("SELECT * FROM leases WHERE holder_label = ?", (label,)).fetchall()
            released_keys = [lease["resource_key"] for lease in leases if not _is_detached(lease, session)]
            kept_keys = [lease["resource_key"] for lease in leases if _is_detached(lease, session)]
            signoff_summary = _signoff_text(label, session["role"], landed=landed, open_items=open_items,
                                            summary=summary, released=released_keys, kept=kept_keys)
            _validate_signoff_body_bytes(len(signoff_summary.encode("utf-8")))
            now = utc_now()
            now_iso = to_iso(now)
            released, kept = self._release_held_leases(cur, label, session, reason="sign_off", leases=leases)
            closed_questions = []
            for row in cur.execute("SELECT id, topic FROM messages WHERE sender_label = ? AND kind = 'QUESTION'",
                                   (label,)).fetchall():
                closed_questions.append(row["id"])
                self._event(cur, "question.close", label, "message", _message_number(row["id"]),
                            {"reason": "author_signed_off"})
            cur.execute(
                "UPDATE sessions SET status = 'signed_off', signed_off_at = ?, last_heartbeat_at = ?,"
                " signoff_summary = ? WHERE label = ?",
                (now_iso, now_iso, signoff_summary, label),
            )
            message = None
            if post_message:
                message = self._post_message(
                    cur, label, session["model"], "SIGN-OFF", signoff_summary,
                    topic="general", to_labels=[ALL_TOKEN], principal="agent", trace_id="session.signoff",
                    allow_signed_off=True, floor=board_max,
                )
            self._event(cur, "session.signoff", label, "session", label,
                        {"released": released, "kept_detached": kept, "questions_closed": closed_questions,
                         "message": None if message is None else message["message_id"]})
            result = dict(self._session(cur, label))
            result["released_leases"] = released
            result["transfer_requested"] = kept
            result["closed_questions"] = closed_questions
            result["message"] = message
            return result

    def _release_held_leases(self, cur, label, session, *, reason, leases=None):
        """Release the label's non-detached leases, keeping detached ones; returns (released, kept) resource keys."""
        released, kept = [], []
        if leases is None:
            leases = cur.execute("SELECT * FROM leases WHERE holder_label = ?", (label,)).fetchall()
        for lease in leases:
            if _is_detached(lease, session):
                kept.append(lease["resource_key"])
                self._event(cur, "lease.transfer_requested", label, "lease", lease["resource_key"],
                            {"owner_pid": lease["owner_pid"], "session_pid": session["pid"],
                             "expires_at": lease["expires_at"], "reason": reason})
                continue
            cur.execute("DELETE FROM leases WHERE resource_key = ?", (lease["resource_key"],))
            self._event(cur, "lease.release", label, "lease", lease["resource_key"],
                        {"reason": reason, "purpose": lease["purpose"], "fencing_token": lease["fencing_token"]})
            released.append(lease["resource_key"])
        return released, kept

    # ============================================================================================== leases ===

    def claim_lease(self, resource_key, holder_label, box, purpose, *, ttl_seconds=1800, owner_pid=None,
                    lease_kind="general", jr=False):
        """Claim `resource_key` for `holder_label`, or renew it if this holder already has it.

        The order is what makes a TTL safe: any expired lease on the key is purged first (with a `lease.expire` event),
        so a crashed session's claim never blocks the next session; then a live lease held by someone else is a
        `LeaseConflictError` naming holder, purpose, PID and expiry; the same holder is an idempotent renew that keeps
        its fencing token. Every new claim takes the next global `fencing_token`, and a stale token can never renew or
        verify afterwards.

        **D5 hook.** Claiming `pc:pc1` with `lease_kind="madden_launch"` while `pc:pc2` holds an unexpired lease posts a
        `pc1.launch_warning` NOTICE (topic `pc2`) straight into PC-2's holder's inbox: a PC-1 Madden launch kicks PC-2's
        offline EA client, and PC-2 should learn that from the coordination plane rather than from a vanished screen.
        """
        resource_key = _required(resource_key, "resource_key")
        holder_label = _required(holder_label, "holder_label")
        _reject_reserved_human_label(holder_label, jr=jr, what="holder_label")
        holder_label = _label(holder_label, "holder_label")
        box = _choice(box, BOXES, "box")
        purpose = _required(purpose, "purpose")
        lease_kind = _required(lease_kind, "lease_kind")
        ttl_seconds = int(ttl_seconds)
        if ttl_seconds <= 0:
            raise ValidationError(f"ttl_seconds must be positive, not {ttl_seconds}")
        now = utc_now()
        now_iso = to_iso(now)
        expires_iso = to_iso(now + timedelta(seconds=ttl_seconds))
        with self._write() as cur:
            session = self._session(cur, holder_label)
            if session["status"] != "active":
                if session["status"] == "signed_off":
                    raise SessionSignedOffError(
                        f"the session {holder_label!r} signed off at {session['signed_off_at']}, so it may not claim "
                        f"{resource_key!r}; register it again with allow_reopen=True")
                raise NotPermittedError(
                    f"the session {holder_label!r} is {session['status']}, so it may not claim {resource_key!r}; "
                    f"heartbeat it back to active first")
            self._purge_expired(cur, resource_key, now=now)
            existing = cur.execute("SELECT * FROM leases WHERE resource_key = ?", (resource_key,)).fetchone()
            renewed = False
            if existing is not None and existing["holder_label"] == holder_label:
                cur.execute(
                    "UPDATE leases SET heartbeat_at = ?, expires_at = ?, purpose = ?, owner_pid = ?, box = ?,"
                    " lease_kind = ? WHERE resource_key = ?",
                    (now_iso, expires_iso, purpose, owner_pid, box, lease_kind, resource_key),
                )
                self._event(cur, "lease.renew", holder_label, "lease", resource_key,
                            {"fencing_token": existing["fencing_token"], "expires_at": expires_iso})
                renewed = True
            elif existing is not None:
                holder = self._session(cur, existing["holder_label"], required=False)
                held_by = existing["holder_label"] + (f" ({holder['model']})" if holder is not None else "")
                raise LeaseConflictError(
                    f"{resource_key!r} is held by {held_by} for {existing['purpose']!r}"
                    f" (PID {existing['owner_pid'] if existing['owner_pid'] is not None else 'none'}, box "
                    f"{existing['box']}, lease {existing['lease_kind']}), expiring {existing['expires_at']}; "
                    f"{holder_label!r} cannot claim it until that lease expires, is released, or is force-released"
                )
            else:
                token = self._next_counter(cur, "fencing_token")
                cur.execute(
                    "INSERT INTO leases (resource_key, holder_label, owner_pid, box, lease_kind, fencing_token,"
                    " purpose, acquired_at, heartbeat_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (resource_key, holder_label, owner_pid, box, lease_kind, token, purpose, now_iso, now_iso,
                     expires_iso),
                )
                self._event(cur, "lease.claim", holder_label, "lease", resource_key,
                            {"purpose": purpose, "lease_kind": lease_kind, "box": box, "owner_pid": owner_pid,
                             "fencing_token": token, "expires_at": expires_iso})
            row = dict(cur.execute("SELECT * FROM leases WHERE resource_key = ?", (resource_key,)).fetchone())
            row["renewed"] = renewed
            row["launch_warning"] = None
            if resource_key == PC1_KEY and lease_kind == "madden_launch":
                row["launch_warning"] = self._launch_warning(cur, holder_label, session, now=now)
            return row

    def _launch_warning(self, cur, holder_label, session, *, now):
        """D5: tell pc:pc2's live holder that a PC-1 Madden launch is starting; None when PC-2 holds nothing."""
        self._purge_expired(cur, PC2_KEY, now=now)
        other = cur.execute("SELECT * FROM leases WHERE resource_key = ?", (PC2_KEY,)).fetchone()
        if other is None or other["holder_label"] == holder_label:
            return None
        summary = (
            f"{holder_label} claimed pc:pc1 for a Madden launch ({session['model']}). pc:pc2 is held by "
            f"{other['holder_label']} for {other['purpose']!r}, so the PC-2 EA client or its screen may close or "
            f"change now (PC2_RUNBOOK.md §36–42: a PC-1 launch kicks PC-2's offline EA client). Re-claim pc:pc2 when "
            f"the screen is stable again."
        )
        message = self._post_message(cur, holder_label, session["model"], "NOTICE", summary,
                                     topic="pc2", to_labels=[other["holder_label"]], trace_id=LAUNCH_WARNING_TRACE)
        self._event(cur, "lease.launch_warning", holder_label, "lease", PC1_KEY,
                    {"pc2_holder": other["holder_label"], "message": message["message_id"]})
        return message

    def get_lease(self, resource_key):
        """The lease row, or None; an expired lease reads as gone (it is reclaimed on the next write)."""
        row = self.conn.execute("SELECT * FROM leases WHERE resource_key = ?", (resource_key,)).fetchone()
        if row is None:
            return None
        result = dict(row)
        result["expired"] = result["expires_at"] <= to_iso()
        result["seconds_remaining"] = _seconds_remaining(result["expires_at"])
        return result

    def renew_lease(self, resource_key, holder_label, fencing_token, *, ttl_seconds=1800, jr=False):
        """Extend a lease this holder still holds and whose fencing token is current.

        A renew with the wrong holder is a conflict; a renew with an old token is a `FencingTokenError`; a renew after
        expiry is refused, because an expired lease is no longer held and the caller must claim it again (which is what
        gives the next claim a new, higher token).
        """
        resource_key = _required(resource_key, "resource_key")
        holder_label = _required(holder_label, "holder_label")
        _reject_reserved_human_label(holder_label, jr=jr, what="holder_label")
        holder_label = _label(holder_label, "holder_label")
        ttl_seconds = int(ttl_seconds)
        if ttl_seconds <= 0:
            raise ValidationError(f"ttl_seconds must be positive, not {ttl_seconds}")
        now = utc_now()
        now_iso = to_iso(now)
        expires_iso = to_iso(now + timedelta(seconds=ttl_seconds))
        with self._write() as cur:
            lease = cur.execute("SELECT * FROM leases WHERE resource_key = ?", (resource_key,)).fetchone()
            if lease is None:
                raise NotFoundError(f"no lease on {resource_key!r}; claim it instead of renewing it")
            if lease["holder_label"] != holder_label:
                raise LeaseConflictError(f"{resource_key!r} is held by {lease['holder_label']!r}, not {holder_label!r}")
            if int(fencing_token) != lease["fencing_token"]:
                raise FencingTokenError(
                    f"fencing token {fencing_token} is stale; {resource_key!r} is at token "
                    f"{lease['fencing_token']} (holder {lease['holder_label']!r})")
            if lease["expires_at"] <= now_iso:
                raise CoordError(f"the lease on {resource_key!r} expired at {lease['expires_at']}; claim it again "
                                 f"for a new fencing token")
            cur.execute("UPDATE leases SET heartbeat_at = ?, expires_at = ? WHERE resource_key = ?",
                        (now_iso, expires_iso, resource_key))
            self._event(cur, "lease.renew", holder_label, "lease", resource_key,
                        {"fencing_token": lease["fencing_token"], "expires_at": expires_iso, "renewed_at": now_iso})
            return dict(cur.execute("SELECT * FROM leases WHERE resource_key = ?", (resource_key,)).fetchone())

    def release_lease(self, resource_key, actor_label, *, caller_box=None, force=False, reason="", jr=False):
        """Release a lease: its owner always; an orchestrator or the human in the cases §2.3 allows.

        The owner releases its own lease, whatever its state. An orchestrator or the human may release a lease whose
        TTL has run out, or a **detached-PID** one — a run that outlived its session — when the PID is provably gone on
        the same box; a live, non-detached lease held by an active session is refused even with `force`, because the
        only honest ways out of it are the holder's release, its sign-off, or its TTL.

        **Box-scoped PID rule (D5).** `os.kill(pid, 0)` runs only when `caller_box == lease.box`. Across boxes the
        liveness evidence is `expires_at` alone: PC-1 cannot see PC-2's PIDs, and a recycled PID on another kernel
        would make a dead run look alive (or worse, a live one look dead). A cross-box release therefore needs
        `force=True`, which is recorded as an explicit audit event.
        """
        resource_key = _required(resource_key, "resource_key")
        actor_label = _required(actor_label, "actor label")
        _reject_reserved_human_label(actor_label, jr=jr, what="actor_label")
        actor_label = _label(actor_label, "actor label")
        if caller_box is not None:
            caller_box = _choice(caller_box, BOXES, "caller_box")
        now_iso = to_iso()
        with self._write() as cur:
            lease = cur.execute("SELECT * FROM leases WHERE resource_key = ?", (resource_key,)).fetchone()
            if lease is None:
                return {"released": False, "resource_key": resource_key, "reason": "no_such_lease"}
            expired = lease["expires_at"] <= now_iso
            holder_session = self._session(cur, lease["holder_label"], required=False)
            detached = _is_detached(lease, holder_session)
            if lease["holder_label"] == actor_label:
                audit_reason = reason or "owner_release"
            else:
                role = self._actor_role(cur, actor_label)
                if role == "human" and not jr:
                    raise NotPermittedError(
                        f"{actor_label!r} is the human's label, and a human-authorised release needs {JR_TOKEN_ENV} "
                        f"(X-Mu-JR-Token)")
                if role not in ("orchestrator", "human"):
                    raise NotPermittedError(
                        f"{actor_label!r} (role {role or 'unknown'}) may not release {resource_key!r}, which "
                        f"{lease['holder_label']!r} holds; only the holder, an orchestrator or the human may")
                alive = _pid_alive(lease, caller_box)
                if expired:
                    audit_reason = reason or "expired"
                elif not detached:
                    raise LeaseConflictError(
                        f"{resource_key!r} is live and held by {lease['holder_label']!r} for {lease['purpose']!r} "
                        f"until {lease['expires_at']}; only its holder, its TTL or its sign-off ends it")
                elif alive is False:
                    audit_reason = reason or "owner_pid_dead"
                elif force:
                    audit_reason = reason or "forced"
                else:
                    evidence = ("its PID is alive on this box" if alive
                                else "it is on another box, where its PID cannot be probed")
                    raise LeaseConflictError(
                        f"{resource_key!r} is a detached lease of {lease['holder_label']!r} (PID {lease['owner_pid']}) "
                        f"and {evidence}; pass force=True with a reason to release it before {lease['expires_at']}")
            cur.execute("DELETE FROM leases WHERE resource_key = ?", (resource_key,))
            self._event(cur, "lease.release", actor_label, "lease", resource_key,
                        {"holder": lease["holder_label"], "reason": audit_reason, "forced": bool(force),
                         "caller_box": caller_box, "lease_box": lease["box"], "expired": expired,
                         "detached": detached, "fencing_token": lease["fencing_token"]})
            return {"released": True, "resource_key": resource_key, "holder_label": lease["holder_label"],
                    "reason": audit_reason, "forced": bool(force), "detached": detached, "expired": expired}

    def verify_lease(self, resource_key, holder_label, fencing_token):
        """True when `holder_label` still holds an unexpired lease whose fencing token is `fencing_token`.

        This is the interlock Phase 2's pilot hooks call before touching the resource: a stale token, an expired lease
        or a new holder all answer False, so a writer that lost its claim cannot act on it.
        """
        row = self.conn.execute("SELECT * FROM leases WHERE resource_key = ?",
                                (str(resource_key or "").strip(),)).fetchone()
        if row is None:
            return False
        if row["holder_label"] != str(holder_label or "").strip():
            return False
        if int(fencing_token) != row["fencing_token"]:
            return False
        return row["expires_at"] > to_iso()

    # =============================================================================================== tasks ===

    def create_task(self, kind, title, assigned_role, created_by, *, trace_id=None, files=None, branch_name=None,
                    report_path=None, blocked_by=None, summary="", state="open", jr=False):
        """Create an `open` task with a monotonic `T-NNNN` id; `files`/`blocked_by` are JSON arrays."""
        kind = _required(kind, "task kind")
        title = _required(title, "task title")
        assigned_role = _required(assigned_role, "assigned_role")
        created_by = _required(created_by, "created_by")
        _reject_reserved_human_label(created_by, jr=jr, what="created_by")
        created_by = _label(created_by, "created_by")
        state = _choice(state, TASK_STATES, "state")
        if state not in ("open", "blocked_jr"):
            raise ValidationError(f"a new task starts open or blocked_jr, not {state!r}")
        trace = (str(trace_id).strip() if trace_id else "") or f"TR-{title[:60]}"
        reference = validate_reference(report_path, "report_path")
        now = to_iso()
        with self._write() as cur:
            task_id = f"T-{self._next_counter(cur, 'task_id'):04d}"
            cur.execute(
                "INSERT INTO tasks (task_id, trace_id, kind, title, state, assigned_role, owner_label, files_json,"
                " branch_name, commit_sha, report_path, blocked_by_json, summary, created_by, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?, NULL, ?, ?, ?, ?, ?, ?)",
                (task_id, trace, kind, title, state, assigned_role, _json_list(files, "files"),
                 (str(branch_name).strip() if branch_name else None), reference,
                 _json_list(blocked_by, "blocked_by"), str(summary or ""), created_by, now, now),
            )
            self._event(cur, "task.create", created_by, "task", task_id,
                        {"kind": kind, "state": state, "assigned_role": assigned_role,
                         "blocked_by": _as_list(blocked_by), "branch_name": branch_name})
            return _task_row(cur.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone())

    def get_task(self, task_id):
        """The task row (with `files`/`blocked_by` decoded), or NotFoundError."""
        row = self.conn.execute("SELECT * FROM tasks WHERE task_id = ?", (str(task_id or "").strip(),)).fetchone()
        if row is None:
            raise NotFoundError(f"no task {task_id!r}")
        return _task_row(row)

    def list_tasks(self, *, states=None, assigned_role=None, owner_label=None, kind=None, trace_id=None, limit=200):
        """Tasks filtered by state/role/owner/kind/trace, newest first; the queue and the renderer's source."""
        clauses, params = [], []
        if states:
            wanted = [states] if isinstance(states, str) else list(states)
            clauses.append(f"state IN ({', '.join('?' for _ in wanted)})")
            params.extend(wanted)
        for column, value in (("assigned_role", assigned_role), ("owner_label", owner_label), ("kind", kind),
                              ("trace_id", trace_id)):
            if value:
                clauses.append(f"{column} = ?")
                params.append(str(value).strip())
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(int(limit))
        rows = self.conn.execute(f"SELECT * FROM tasks{where} ORDER BY task_id DESC LIMIT ?", params).fetchall()
        return [_task_row(row) for row in rows]

    def claim_task(self, task_id, owner_label, *, jr=False):
        """Claim a task for `owner_label` with a compare-and-set; exactly one competing consumer can win.

        The gate is §2.3's: the task must be `open` or `partial` **and** every task in `blocked_by` must be `closed`.
        The `UPDATE ... WHERE state IN ('open', 'partial')` is the compare-and-set — under `BEGIN IMMEDIATE` only one
        caller's update can match, so N auditors racing for the next review get one winner and N-1
        `TaskConflictError`s rather than two sessions fixing the same file.
        """
        task_id = _required(task_id, "task_id")
        owner_label = _required(owner_label, "owner_label")
        _reject_reserved_human_label(owner_label, jr=jr, what="owner_label")
        owner_label = _label(owner_label, "owner_label")
        now = to_iso()
        with self._write() as cur:
            task = cur.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
            if task is None:
                raise NotFoundError(f"no task {task_id!r}")
            session = self._session(cur, owner_label)
            if session["status"] != "active":
                if session["status"] == "signed_off":
                    raise SessionSignedOffError(
                        f"the session {owner_label!r} signed off at {session['signed_off_at']}, so it may not claim "
                        f"{task_id!r}")
                raise NotPermittedError(f"the session {owner_label!r} is {session['status']}, so it may not claim "
                                        f"{task_id!r}")
            if task["state"] not in CLAIMABLE_TASK_STATES:
                holder = f" (held by {task['owner_label']})" if task["owner_label"] else ""
                raise TaskConflictError(f"{task_id!r} is {task['state']}{holder}, not claimable")
            blocked = _load_json(task["blocked_by_json"], [])
            if blocked:
                rows = cur.execute(
                    f"SELECT task_id, state FROM tasks WHERE task_id IN ({', '.join('?' for _ in blocked)})",
                    blocked,
                ).fetchall()
                by_id = {row["task_id"]: row["state"] for row in rows}
                open_blockers = [b for b in blocked if by_id.get(b) != "closed"]
                if open_blockers:
                    detail = ", ".join(f"{b} ({by_id.get(b, 'missing')})" for b in open_blockers)
                    raise TaskConflictError(f"{task_id!r} is blocked by {detail}; it is claimable once every blocker "
                                            f"is closed")
            cur.execute(
                "UPDATE tasks SET state = 'claimed', owner_label = ?, updated_at = ?"
                " WHERE task_id = ? AND state IN ('open', 'partial')",
                (owner_label, now, task_id),
            )
            if cur.rowcount != 1:
                raise TaskConflictError(f"{task_id!r} was claimed by another session first")
            self._event(cur, "task.transition", owner_label, "task", task_id,
                        {"from": task["state"], "to": "claimed", "owner": owner_label})
            return _task_row(cur.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone())

    def transition_task(self, task_id, actor_label, new_state, *, branch_name=None, commit_sha=None,
                        report_path=None, summary=None, jr=False):
        """Move a task to `new_state`, enforcing the lifecycle and the audit-verdict rule; returns the task.

        Two rules beyond the transition map matter. First, **a builder may not set a verdict on an audit task**: for
        `kind='audit'`, `closed` and `ready_to_merge` are the auditor's or the human's call (the roles come from the
        actor's session row, with `jr`/`human` recognised without one), so a builder cannot mark its own fix reviewed.
        Second, `ready_to_merge` is the PC-2 hand-off: it carries `branch_name` (and whatever `commit_sha`/
        `report_path` the auditor recorded) to the PC-1 orchestrator that merges the branch into `main`.
        """
        task_id = _required(task_id, "task_id")
        actor_label = _required(actor_label, "actor label")
        _reject_reserved_human_label(actor_label, jr=jr, what="actor_label")
        actor_label = _label(actor_label, "actor label")
        new_state = _choice(new_state, TASK_STATES, "new_state")
        reference = validate_reference(report_path, "report_path")
        now = to_iso()
        with self._write() as cur:
            task = cur.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
            if task is None:
                raise NotFoundError(f"no task {task_id!r}")
            allowed = TASK_TRANSITIONS.get(task["state"], set())
            if new_state not in allowed:
                raise TaskTransitionError(
                    f"{task_id!r} is {task['state']}; a legal move is one of "
                    f"{', '.join(sorted(allowed - {task['state']})) or 'none (terminal)'}, not {new_state!r}")
            if task["kind"] == "audit" and new_state in VERDICT_STATES:
                role = self._actor_role(cur, actor_label)
                if role == "human" and not jr:
                    raise NotPermittedError(
                        f"{actor_label!r} is the human's label, and a human-authorised verdict needs {JR_TOKEN_ENV} "
                        f"(X-Mu-JR-Token)")
                if role not in ("auditor", "human"):
                    raise TaskTransitionError(
                        f"{actor_label!r} (role {role or 'unknown'}) may not set the audit verdict {new_state!r} on "
                        f"{task_id!r}; only an auditor or the human closes or clears an audited task")
            fields = {
                "branch_name": str(branch_name).strip() if branch_name else None,
                "commit_sha": str(commit_sha).strip() if commit_sha else None,
                "report_path": reference,
                "summary": None if summary is None else str(summary),
            }
            assignments = ["state = ?", "updated_at = ?"]
            params = [new_state, now]
            for name, value in fields.items():
                if value is not None:
                    assignments.append(f"{name} = ?")
                    params.append(value)
            params.append(task_id)
            cur.execute(f"UPDATE tasks SET {', '.join(assignments)} WHERE task_id = ?", params)
            self._event(cur, "task.transition", actor_label, "task", task_id,
                        {"from": task["state"], "to": new_state, "branch_name": fields["branch_name"],
                         "commit_sha": fields["commit_sha"], "report_path": fields["report_path"]})
            return _task_row(cur.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone())

    # ================================================================================== messages & routing ===

    def post_message(self, sender_label, sender_model, kind, summary, *, topic="general", to_labels=None,
                     to_roles=None, reply_to=None, trace_id=None, artifact_path=None, principal="agent",
                     jr=False, board_max=None):
        """Post a message and resolve every recipient; returns the message, its deliveries and any warnings.

        The routing rule is the fix for the board's silent drops (§0 S1/S4):

        - a recipient that is an `active` session gets a `pending` delivery;
        - a recipient that is `paused`, `signed_off` or **unknown** gets a `dlq` delivery whose `reason` says which, and
          the reason is also returned in `warnings` — a typo is now visible instead of vanishing;
        - `all` expands to every active session but the sender, and `jr`/`human` are delivered to the human without a
          session row;
        - `to_roles` resolves to the active sessions holding that role (a session's box matches `pc1`/`pc2`), which is
          how a review request reaches whichever auditor is awake.
        The artifact path (if any) must be box-prefixed or `art:ART-NNNN`; an absolute path is refused because the
        other box cannot resolve it.

        **`principal='human'` needs `jr=True`** (audit-c1 M1): the principal is the difference between JR speaking and
        an agent speaking, and it skipped sender registration, so a self-asserted one turned a web page's POST into
        "JR approves plan X". `board_max` is the dual-write bridge's floor (audit-c1 M2): inside this same transaction
        the `messages` sequence is raised to at least that number, so the `M-` returned is strictly above every number
        the Markdown board already carries.
        """
        principal = _choice(principal, PRINCIPALS, "principal")
        if principal == "human" and not jr:
            raise NotPermittedError(
                f"principal='human' is JR's and cannot be self-asserted; the request needs {JR_TOKEN_ENV} "
                f"(X-Mu-JR-Token)")
        _reject_reserved_human_label(sender_label, jr=jr, what="sender_label")
        sender_label = _label(sender_label, "sender_label")
        with self._write() as cur:
            return self._post_message(cur, sender_label, sender_model, kind, summary, topic=topic,
                                      to_labels=to_labels, to_roles=to_roles, reply_to=reply_to,
                                      trace_id=trace_id, artifact_path=artifact_path, principal=principal,
                                      floor=board_max)

    def _post_message(self, cur, sender_label, sender_model, kind, summary, *, topic="general", to_labels=None,
                      to_roles=None, reply_to=None, trace_id=None, artifact_path=None, principal="agent",
                      allow_signed_off=False, floor=None):
        """The transaction body of `post_message`: `sign_off` and the launch hook post inside their own write."""
        sender_label = _required(sender_label, "sender_label")
        sender_label = _label(sender_label, "sender_label")
        sender_model = _model_id(sender_model, "sender_model")
        _validate_single_line(kind, "kind", reject_delimiter=True)
        kind = _required(kind, "kind").upper().replace("_", "-")
        kind = KIND_ALIASES.get(kind, kind)
        if kind not in KINDS:
            raise ValidationError(f"kind {kind!r} is not one of {', '.join(KINDS)}")
        body = "" if summary is None else str(summary)
        body_bytes = len(body.encode("utf-8"))
        if body_bytes > BODY_HARD_LIMIT:
            raise ValidationError(
                f"the message body is {body_bytes} UTF-8 bytes; BODY_HARD_LIMIT is {BODY_HARD_LIMIT} (64 KiB). "
                f"Store anything longer as an artifact (put_artifact, up to {ARTIFACT_MAX_BYTES} bytes) and link it "
                f"with artifact_path")
        summary = _required(body, "summary")
        warnings = []
        if len(summary) > SUMMARY_SOFT_LIMIT:
            summary = summary[:SUMMARY_SOFT_LIMIT - 1].rstrip() + "…"
            warnings.append(f"summary was longer than {SUMMARY_SOFT_LIMIT} characters and was truncated; full body stored")
        if topic is not None:
            _validate_single_line(topic, "topic", reject_delimiter=True)
        topic = (str(topic or "").strip() or "general").lstrip("#")
        if trace_id is not None:
            _validate_single_line(trace_id, "trace_id", reject_delimiter=True)
        clean_trace_id = None if trace_id is None else (str(trace_id).strip() or None)
        raw_labels = [to_labels] if isinstance(to_labels, str) else (list(to_labels) if to_labels is not None else [])
        for item in raw_labels:
            if item is not None:
                _validate_single_line(item, "to_labels recipient", reject_delimiter=True)
        raw_roles = [to_roles] if isinstance(to_roles, str) else (list(to_roles) if to_roles is not None else [])
        for item in raw_roles:
            if item is not None:
                _validate_single_line(item, "to_roles recipient", reject_delimiter=True)
        principal = _choice(principal, PRINCIPALS, "principal")
        if principal != "human":
            session = self._session(cur, sender_label, required=False)
            if session is None:
                raise NotFoundError(f"the sender {sender_label!r} is not a registered session; register it, or post "
                                    f"with principal='human'")
            if session["status"] == "signed_off" and not allow_signed_off:
                raise SessionSignedOffError(f"the sender {sender_label!r} signed off at {session['signed_off_at']}; "
                                            f"a signed-off session does not post")
        reference = validate_reference(artifact_path, "artifact_path")
        reply_to = self._resolve_reply(cur, reply_to, warnings)
        labels = _as_list(to_labels)
        roles = _as_list(to_roles)
        now = to_iso()
        self._raise_message_sequence(cur, floor)
        cur.execute(
            "INSERT INTO messages (trace_id, reply_to, sender_label, sender_model, principal, kind, topic,"
            " to_labels_json, to_roles_json, summary, body, artifact_path, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (clean_trace_id, reply_to, sender_label, sender_model, principal,
             kind, topic, _json_list(labels, "to_labels"), _json_list(roles, "to_roles"), summary, body, reference, now),
        )
        message_id = cur.lastrowid
        deliveries = self._resolve_deliveries(cur, sender_label, labels, roles, warnings)
        for delivery in deliveries:
            cur.execute(
                "INSERT OR REPLACE INTO deliveries (message_id, recipient_label, status, reason, delivered_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (message_id, delivery["recipient_label"], delivery["status"], delivery["reason"], now),
            )
        self._event(cur, "msg.post", sender_label, "message", _message_number(message_id),
                    {"kind": kind, "topic": topic, "to_labels": labels, "to_roles": roles,
                     "dlq": [d["recipient_label"] for d in deliveries if d["status"] == "dlq"], "principal": principal})
        return {
            "message_id": message_id,
            "number": _message_number(message_id),
            "kind": kind,
            "topic": topic,
            "sender_label": sender_label,
            "sender_model": sender_model,
            "principal": principal,
            "summary": summary,
            "body": body,
            "artifact_path": reference,
            "reply_to": reply_to,
            "trace_id": clean_trace_id,
            "created_at": now,
            "to_labels": labels,
            "to_roles": roles,
            "deliveries": deliveries,
            "warnings": warnings,
        }

    def get_message(self, message_id):
        """Fetch a message by numeric id or board number, including its verbatim body when available."""
        match = re.fullmatch(r"(?:M-)?([0-9]+)", str(message_id))
        if not match:
            raise ValidationError("message id must be a number or M-<number>")
        number = int(match[1])
        row = None
        if number <= 2**63 - 1:
            row = self.conn.execute("SELECT * FROM messages WHERE id = ?", (number,)).fetchone()
        if row is None:
            raise NotFoundError(f"no message {_message_number(number)}")
        return _message_row(row)

    def _raise_message_sequence(self, cur, floor):
        """Raise SQLite's `messages` AUTOINCREMENT floor to `floor` inside the caller's transaction (R3).

        The bridge passes the Markdown board's highest `M-` number here (audit-c1 M2), so a board that is ahead of a
        lagging database cannot be given a number it already carries: the next id — the number the mirror uses — is
        `floor + 1`. Only ever raises: a database already ahead is left where it is, which is the safe direction.
        """
        if floor is None:
            return
        try:
            floor = int(floor)
        except (TypeError, ValueError):
            raise ValidationError(f"board_max {floor!r} is not a number")
        if floor <= 0:
            return
        row = cur.execute("SELECT seq FROM sqlite_sequence WHERE name = 'messages'").fetchone()
        if row is None:
            cur.execute("INSERT INTO sqlite_sequence (name, seq) VALUES ('messages', ?)", (floor,))
        elif int(row[0]) < floor:
            cur.execute("UPDATE sqlite_sequence SET seq = ? WHERE name = 'messages'", (floor,))

    def _resolve_reply(self, cur, reply_to, warnings):
        """The `reply_to` id when that message exists here, else None with a warning (a legacy number may be absent)."""
        if reply_to is None or str(reply_to).strip() == "":
            return None
        try:
            wanted = int(reply_to)
        except (TypeError, ValueError):
            warnings.append(f"reply_to {reply_to!r} is not a message id and was not recorded")
            return None
        row = cur.execute("SELECT id FROM messages WHERE id = ?", (wanted,)).fetchone()
        if row is None:
            warnings.append(f"reply_to {_message_number(wanted)} is not in the database (an older, archived message?); "
                            f"the reply was posted without the link")
            return None
        return wanted

    def _resolve_deliveries(self, cur, sender_label, labels, roles, warnings):
        """Resolve the addressing tokens into (recipient, pending|dlq, reason) rows, appending any warning."""
        resolved = {}
        for token in labels:
            name = token.strip()
            if not name:
                continue
            if name.casefold() == ALL_TOKEN:
                for row in self._active_sessions(cur, exclude=sender_label):
                    resolved.setdefault(row["label"], ("pending", None))
                continue
            if name.casefold() in HUMAN_TOKENS:
                resolved.setdefault("jr", ("pending", None))
                continue
            session = self._session(cur, name, required=False)
            if session is None:
                resolved.setdefault(f"dlq:{name}", ("dlq", "unknown_label"))
                warnings.append(f"recipient {name!r} is not a registered session; its delivery went to the DLQ "
                                f"(unknown_label)")
                continue
            if session["status"] == "active":
                resolved.setdefault(name, ("pending", None))
            elif session["status"] == "paused":
                resolved.setdefault(f"dlq:{name}", ("dlq", "recipient_paused"))
                warnings.append(f"recipient {name!r} is paused; its delivery went to the DLQ (recipient_paused)")
            else:
                reason = "recipient_signed_off"
                resolved.setdefault(f"dlq:{name}", ("dlq", reason))
                warnings.append(f"recipient {name!r} signed off at {session['signed_off_at']}; its delivery went to "
                                f"the DLQ (recipient_signed_off)")
        for role in roles:
            wanted = role.strip().casefold()
            if not wanted:
                continue
            if wanted in HUMAN_TOKENS:
                resolved.setdefault("jr", ("pending", None))
                continue
            if wanted == ALL_TOKEN:
                for row in self._active_sessions(cur, exclude=sender_label):
                    resolved.setdefault(row["label"], ("pending", None))
                continue
            matches = self._active_sessions(cur, exclude=sender_label, role=wanted)
            if not matches:
                warnings.append(f"no active session holds the role {role!r}; nothing was delivered for it")
            for row in matches:
                resolved.setdefault(row["label"], ("pending", None))
        return [{"recipient_label": name, "status": status, "reason": reason}
                for name, (status, reason) in resolved.items()]

    def _active_sessions(self, cur, *, exclude=None, role=None):
        """Active sessions, optionally by role (a session's box matches `pc1`/`pc2`), never the sender."""
        clauses = ["status = 'active'"]
        params = []
        if role:
            clauses.append("(role = ? OR box = ?)")
            params.extend([role, role])
        if exclude:
            clauses.append("label != ?")
            params.append(exclude)
        return cur.execute(f"SELECT * FROM sessions WHERE {' AND '.join(clauses)} ORDER BY label", params).fetchall()

    def get_inbox(self, label, *, include_acked=False, topics=None, limit=50):
        """Unread messages delivered to `label`, plus DLQ notices for messages `label` sent; newest last.

        `topics` narrows by topic. DLQ notices are included whatever the topic because they are about the caller's own
        failed deliveries, which is the one thing it must not miss. `include_acked` is for a review of the history
        rather than an inbox.
        """
        label = _required(label, "label")
        topics = _as_list(topics)
        clauses = ["d.recipient_label = ?"]
        params = [label]
        if not include_acked:
            clauses.append("d.status = 'pending'")
        if topics:
            clauses.append(f"m.topic IN ({', '.join('?' for _ in topics)})")
            params.extend(topics)
        params.append(int(limit))
        rows = self.conn.execute(
            f"SELECT {_INBOX_COLUMNS}, {HAS_FULL_BODY_SQL} AS has_full_body,"
            " d.recipient_label AS delivery_recipient, d.status AS delivery_status,"
            " d.reason AS delivery_reason, d.acked_at AS delivery_acked_at"
            " FROM deliveries d JOIN messages m ON m.id = d.message_id"
            f" WHERE {' AND '.join(clauses)} ORDER BY m.id DESC LIMIT ?",
            params,
        ).fetchall()
        entries = [_inbox_entry(row) for row in rows]
        dlq_rows = self.conn.execute(
            f"SELECT {_INBOX_COLUMNS}, {HAS_FULL_BODY_SQL} AS has_full_body,"
            " d.recipient_label AS delivery_recipient, d.status AS delivery_status,"
            " d.reason AS delivery_reason, d.acked_at AS delivery_acked_at"
            " FROM deliveries d JOIN messages m ON m.id = d.message_id"
            " WHERE d.status = 'dlq' AND m.sender_label = ? ORDER BY m.id DESC LIMIT ?",
            (label, int(limit)),
        ).fetchall()
        entries.extend(_inbox_entry(row, dlq_notice=True) for row in dlq_rows)
        entries.sort(key=lambda entry: entry["id"])
        return entries

    def ack_messages(self, label, message_ids, *, jr=False):
        """Acknowledge pending deliveries to `label`; returns how many changed (already-acked ones do not count).

        Audit-c1 P2 (M-2711): the inbox of a session is its own to read, and `jr`/`human` have no session row, so
        acknowledging JR's inbox needs `jr=True` — the HTTP route passes `jr_ok(request)` and the MCP surface (whose
        client always carries `jr_token=""`) passes `jr=False`. Without it any agent could empty the human's inbox.
        """
        _reject_reserved_human_label(label, jr=jr, what="label")
        label = _label(label, "label")
        ids = [int(value) for value in _as_list(message_ids)]
        if not ids:
            return 0
        now = to_iso()
        with self._write() as cur:
            cur.execute(
                f"UPDATE deliveries SET status = 'acked', acked_at = ? WHERE recipient_label = ?"
                f" AND status = 'pending' AND message_id IN ({', '.join('?' for _ in ids)})",
                [now, label, *ids],
            )
            changed = cur.rowcount
            self._event(cur, "msg.ack", label, "message", ",".join(_message_number(i) for i in ids),
                        {"acked": changed, "requested": len(ids)})
            return changed

    def ack_signed_off_pending(self):
        """Acknowledge pending deliveries addressed to sessions that have already signed off (T-09).

        Dead-session reconciliation only: active and paused sessions keep every unread delivery, `jr`/`human` rows
        are never touched, and messages and DLQ rows are left verbatim. Runs in one `BEGIN IMMEDIATE` transaction so a
        session cannot sign off or reopen halfway; returns `{"deliveries": changed, "labels": [...]}`.
        """
        now = to_iso()
        with self._write() as cur:
            rows = cur.execute(
                "SELECT d.recipient_label AS label, MIN(d.message_id) AS first_id,"
                " MAX(d.message_id) AS last_id, COUNT(*) AS pending"
                " FROM deliveries d JOIN sessions s ON s.label = d.recipient_label"
                " WHERE d.status = 'pending' AND s.status = 'signed_off'"
                " GROUP BY d.recipient_label ORDER BY d.recipient_label"
            ).fetchall()
            labels = []
            total = 0
            for row in rows:
                label = row["label"]
                if str(label or "").strip().casefold() in HUMAN_TOKENS:
                    continue
                # Set-based per label: no id IN-list to hit SQLite's variable cap (audit-c5 M-5387 N1).
                cur.execute(
                    "UPDATE deliveries SET status = 'acked', acked_at = ?"
                    " WHERE status = 'pending' AND recipient_label = ?"
                    " AND recipient_label IN (SELECT label FROM sessions WHERE status = 'signed_off')",
                    [now, label],
                )
                changed = cur.rowcount
                if not changed:
                    continue
                self._event(cur, "msg.ack", label, "message", label,
                            {"acked": changed, "first": _message_number(row["first_id"]),
                             "last": _message_number(row["last_id"]), "reconcile": "signed_off"})
                labels.append({"label": label, "deliveries": changed})
                total += changed
            return {"deliveries": total, "labels": labels}

    # =========================================================================================== artifacts ===

    def put_artifact(self, box, content_text, created_by, *, rel_path=None, content_type="text/markdown", jr=False):
        """Store a ≤128 KiB UTF-8 text brief/receipt; returns its `art:ART-NNNN` ref and sha256.

        Absolute paths and `..` are refused (the same portability rule as the message artifact path), and the byte cap
        is the schema's 131072 — a receipt that large is a document, and documents live in the repo.
        """
        box = _choice(box, BOXES, "box")
        created_by = _required(created_by, "created_by")
        _reject_reserved_human_label(created_by, jr=jr, what="created_by")
        created_by = _label(created_by, "created_by")
        if not isinstance(content_text, str):
            raise ValidationError("content_text must be a string; artifacts store UTF-8 text")
        rel_path = _validate_rel_path(rel_path)
        if rel_path is not None:
            found = _BOXED_REF_RE.match(rel_path)
            if found:
                if found.group("box") != box:
                    raise ValidationError(f"rel_path {rel_path!r} names {found.group('box')} but the artifact's box is "
                                          f"{box!r}")
                rel_path = _validate_rel_path(found.group("rel"))
        size = len(content_text.encode("utf-8"))
        if size > ARTIFACT_MAX_BYTES:
            raise ValidationError(f"the artifact is {size} bytes; the cap is {ARTIFACT_MAX_BYTES} (128 KiB). Put the "
                                  f"document in the repo and store a short receipt here")
        digest = _sha256(content_text)
        now = to_iso()
        with self._write() as cur:
            artifact_id = f"ART-{self._next_counter(cur, 'artifact_id'):04d}"
            cur.execute(
                "INSERT INTO artifacts (artifact_id, box, rel_path, content_type, content_text, sha256, created_by,"
                " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (artifact_id, box, rel_path, str(content_type or "text/markdown"), content_text, digest, created_by,
                 now),
            )
            self._event(cur, "artifact.put", created_by, "artifact", artifact_id,
                        {"box": box, "rel_path": rel_path, "bytes": size, "sha256": digest})
            return {"artifact_id": artifact_id, "ref": f"art:{artifact_id}", "box": box, "rel_path": rel_path,
                    "content_type": str(content_type or "text/markdown"), "sha256": digest, "bytes": size,
                    "created_by": created_by, "created_at": now}

    def get_artifact(self, artifact_id):
        """The stored artifact, content included, so the other box reads it without `scp`; NotFoundError otherwise."""
        text = _required(artifact_id, "artifact_id")
        if text.startswith("art:"):
            text = text[len("art:"):]
        row = self.conn.execute("SELECT * FROM artifacts WHERE artifact_id = ?", (text,)).fetchone()
        if row is None:
            raise NotFoundError(f"no artifact {artifact_id!r}")
        result = dict(row)
        result["ref"] = f"art:{result['artifact_id']}"
        result["bytes"] = len(result["content_text"].encode("utf-8"))
        return result

    # =========================================================================================== decisions ===

    def next_decision_id(self):
        """Allocate the next unified decision number (D4) and store the following one, inside one write transaction.

        The counter starts where the importer seeded it (`max(id < 100) + 1`), and any id that already exists is
        skipped, so the two PC-2 decisions recorded in the old `D100` block are preserved and jumped over rather than
        reused or renumbered. The number is **allocated**, not peeked: a caller that wants it must record the decision
        with it, or it is spent.
        """
        with self._write() as cur:
            return self._next_decision_id(cur)

    def _next_decision_id(self, cur):
        row = cur.execute("SELECT value FROM counters WHERE name = 'next_decision_id'").fetchone()
        candidate = int(row["value"]) if row is not None else 1
        if candidate < 1:
            candidate = 1
        while cur.execute("SELECT 1 FROM decisions WHERE id = ?", (candidate,)).fetchone() is not None:
            candidate += 1
        if row is None:
            cur.execute("INSERT INTO counters (name, value) VALUES ('next_decision_id', ?)", (candidate + 1,))
        else:
            cur.execute("UPDATE counters SET value = ? WHERE name = 'next_decision_id'", (candidate + 1,))
        return candidate

    def propose_decision(self, title, body, proposed_by, *, evidence=None, decision_id=None, jr=False):
        """Record an agent's proposal: `status='open'`, `principal='agent_proposal'`. Nothing here decides anything."""
        _validate_single_line(title, "decision title", reject_delimiter=True)
        title = _required(title, "decision title")
        body = _required(body, "decision body")
        proposed_by = _required(proposed_by, "proposed_by")
        _reject_reserved_human_label(proposed_by, jr=jr, what="proposed_by")
        proposed_by = _label(proposed_by, "proposed_by")
        now = to_iso()
        with self._write() as cur:
            wanted = int(decision_id) if decision_id is not None else self._next_decision_id(cur)
            self._insert_decision(cur, wanted, title, body, status="open", principal="agent_proposal",
                                  proposed_by=proposed_by, evidence=evidence, created_at=now)
            self._event(cur, "decision.propose", proposed_by, "decision", f"D{wanted}",
                        {"title": title, "evidence": _as_list(evidence)})
            return self.get_decision(wanted)

    def record_decision(self, title, body, *, decided_by="jr", principal="human", decision_id=None, evidence=None,
                        jr=False):
        """Record JR's decision: only `principal='human'` may decide, and only `jr` (or the human) may sign it.

        An agent proposing is `propose_decision`; this method is the human's act. A caller that passes
        `principal='agent'` is refused outright rather than recorded as a decision, which is §2.3's separation: a
        proposal is not a decision because an agent says so. **`jr=True` is required** (audit-c1 M1): the principal is
        the server's verdict on `X-Mu-JR-Token`, never a default, so an agent's loopback POST can no longer read
        `decided_by: jr`. Given an existing id, the open proposal is flipped to `decided`; a decision that is already
        decided is not overwritten.
        """
        _validate_single_line(title, "decision title", reject_delimiter=True)
        title = _required(title, "decision title")
        body = _required(body, "decision body")
        principal = _choice(principal, PRINCIPALS, "principal")
        if principal != "human":
            raise NotPermittedError("only principal='human' may record a decision; an agent records a proposal with "
                                    "propose_decision()")
        if not jr:
            raise NotPermittedError(
                f"recording a decision is JR's act and needs {JR_TOKEN_ENV} (X-Mu-JR-Token); an agent records a "
                f"proposal with propose_decision()")
        decided_by = _required(decided_by, "decided_by")
        decided_by = _label(decided_by, "decided_by")
        now = to_iso()
        with self._write() as cur:
            if decision_id is None:
                number = self._next_decision_id(cur)
                self._insert_decision(cur, number, title, body, status="decided", principal="human",
                                      proposed_by=decided_by, decided_by=decided_by, evidence=evidence,
                                      created_at=now, decided_at=now)
            else:
                number = int(decision_id)
                existing = cur.execute("SELECT * FROM decisions WHERE id = ?", (number,)).fetchone()
                if existing is None:
                    raise NotFoundError(f"no decision D{number} to record")
                if existing["status"] == "decided":
                    raise ValidationError(f"D{number} is already decided ({existing['decided_by']} at "
                                          f"{existing['decided_at']}); record a new decision instead of overwriting it")
                fields = evidence if evidence is not None else _load_json(existing["evidence_json"], [])
                cur.execute(
                    "UPDATE decisions SET title = ?, status = 'decided', principal = 'human', decided_by = ?, body = ?,"
                    " evidence_json = ?, decided_at = ? WHERE id = ?",
                    (title, decided_by, body, _json_list(fields, "evidence"), now, number),
                )
            self._event(cur, "decision.record", decided_by, "decision", f"D{number}",
                        {"title": title, "principal": "human"}, principal="human")
            return self.get_decision(number)

    def _insert_decision(self, cur, number, title, body, *, status, principal, proposed_by, evidence,
                         created_at, decided_by=None, decided_at=None):
        existing = cur.execute("SELECT 1 FROM decisions WHERE id = ?", (number,)).fetchone()
        if existing is not None:
            raise ValidationError(f"D{number} already exists; a decision number is never reissued")
        cur.execute(
            "INSERT INTO decisions (id, title, status, principal, proposed_by, decided_by, body, evidence_json,"
            " created_at, decided_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (int(number), title, status, principal, proposed_by, decided_by, body,
             _json_list(evidence, "evidence"), created_at, decided_at),
        )

    def get_decision(self, decision_id):
        """One decision by number (an `art:`-free `D<n>`), with `evidence` decoded."""
        if isinstance(decision_id, str):
            decision_id = decision_id.strip().lstrip("Dd")
        try:
            number = int(decision_id)
        except (TypeError, ValueError):
            raise ValidationError(f"decision id {decision_id!r} is not a number")
        row = self.conn.execute("SELECT * FROM decisions WHERE id = ?", (number,)).fetchone()
        if row is None:
            raise NotFoundError(f"no decision D{number}")
        return _decision_row(row)

    def list_decisions(self, *, status=None, limit=500):
        """Decisions by status (or all), oldest number first."""
        if status:
            rows = self.conn.execute("SELECT * FROM decisions WHERE status = ? ORDER BY id LIMIT ?",
                                     (str(status).strip(), int(limit))).fetchall()
        else:
            rows = self.conn.execute("SELECT * FROM decisions ORDER BY id LIMIT ?", (int(limit),)).fetchall()
        return [_decision_row(row) for row in rows]

    # ============================================================================================ snapshot ===

    def status_snapshot(self, *, recent_messages=25):
        """One call for the board render, `/projectstate` and `/status`: everything the coordination plane knows.

        Expired leases are purged here too (with their `lease.expire` events), so a snapshot never shows a lease that
        is already over — the renderer's "live leases" table is live by construction. Every timestamp stays as stored
        plus a computed age, so a consumer reads the same shape from the store, the HTTP API and the Markdown render.
        """
        now = utc_now()
        with self._write() as cur:
            self._purge_expired(cur, now=now)
            sessions = cur.execute("SELECT * FROM sessions ORDER BY status, label").fetchall()
            leases = cur.execute("SELECT * FROM leases ORDER BY expires_at").fetchall()
            tasks = cur.execute(
                f"SELECT * FROM tasks WHERE state IN ({', '.join('?' for _ in OPEN_TASK_STATES)})"
                " ORDER BY task_id",
                OPEN_TASK_STATES,
            ).fetchall()
            decisions_open = cur.execute(
                "SELECT * FROM decisions WHERE status = 'open' ORDER BY id").fetchall()
            dlq = cur.execute(
                "SELECT d.*, m.sender_label, m.summary, m.kind, m.created_at AS message_created_at"
                " FROM deliveries d JOIN messages m ON m.id = d.message_id"
                " WHERE d.status = 'dlq' ORDER BY m.id DESC LIMIT 25",
            ).fetchall()
            messages = cur.execute(
                "SELECT id, trace_id, reply_to, sender_label, sender_model, principal, kind, topic,"
                " to_labels_json, to_roles_json, summary, artifact_path, created_at,"
                f" {HAS_FULL_BODY_SQL} AS has_full_body"
                " FROM messages ORDER BY id DESC LIMIT ?",
                                   (int(recent_messages),)).fetchall()
            counts = {
                "sessions": cur.execute("SELECT COUNT(*) FROM sessions").fetchone()[0],
                "leases": cur.execute("SELECT COUNT(*) FROM leases").fetchone()[0],
                "tasks_open": cur.execute(
                    f"SELECT COUNT(*) FROM tasks WHERE state IN ({', '.join('?' for _ in OPEN_TASK_STATES)})",
                    OPEN_TASK_STATES).fetchone()[0],
                "messages": cur.execute("SELECT COUNT(*) FROM messages").fetchone()[0],
                "deliveries_pending": cur.execute(
                    "SELECT COUNT(*) FROM deliveries WHERE status = 'pending'").fetchone()[0],
                "dlq": cur.execute("SELECT COUNT(*) FROM deliveries WHERE status = 'dlq'").fetchone()[0],
                "decisions_open": cur.execute(
                    "SELECT COUNT(*) FROM decisions WHERE status = 'open'").fetchone()[0],
            }
        by_status = {status: [] for status in STATUSES}
        for row in sessions:
            entry = dict(row)
            entry["heartbeat_age_seconds"] = iso_age_seconds(entry["last_heartbeat_at"], now=now)
            by_status.setdefault(entry["status"], []).append(entry)
        lease_entries = []
        for row in leases:
            entry = dict(row)
            entry["seconds_remaining"] = _seconds_remaining(entry["expires_at"], now=now)
            entry["expired"] = entry["seconds_remaining"] is not None and entry["seconds_remaining"] <= 0
            lease_entries.append(entry)
        return {
            "generated_at": to_iso(now),
            "db_path": str(self.db_path),
            "sessions": {status: rows for status, rows in by_status.items()},
            "leases": lease_entries,
            "tasks": {"queue": [_task_row(row) for row in tasks]},
            "decisions_open": [_decision_row(row) for row in decisions_open],
            "dlq": [dict(row) for row in dlq],
            "messages": [_message_row(row) for row in reversed(messages)],
            "counts": counts,
        }


# ---------------------------------------------------------------------------------------------- row helpers ---

def _lease_ttl_seconds(lease):
    """The span a lease was granted for, from `heartbeat_at` to `expires_at`; 0 when unreadable."""
    try:
        return max(0.0, (from_iso(lease["expires_at"]) - from_iso(lease["heartbeat_at"])).total_seconds())
    except (TypeError, ValueError):
        return 0.0


def _seconds_remaining(expires_at, *, now=None):
    """Whole seconds until `expires_at` (never negative), or None when it is unreadable."""
    try:
        moment = from_iso(expires_at)
    except (TypeError, ValueError):
        return None
    now = now or utc_now()
    return max(0, int((moment - now).total_seconds()))


def _is_detached(lease, session):
    """True when the lease names an `owner_pid` that is not the holding session's own PID (a detached run)."""
    if lease is None or lease["owner_pid"] is None:
        return False
    return session is None or session["pid"] != lease["owner_pid"]


def _pid_alive(lease, caller_box):
    """`os.kill(pid, 0)` for a detached lease: True/False on the lease's own box, None when it cannot be asked.

    None means "no evidence either way" and is returned for a lease with no PID and — the D5 rule — for any caller not
    on the lease's box, which must never probe another kernel's PIDs. `PermissionError` means the process exists but is
    someone else's, which is alive.
    """
    pid = lease["owner_pid"]
    if pid is None:
        return None
    if caller_box is None or caller_box != lease["box"]:
        return None
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except (OSError, ValueError):
        return None
    return True


def _as_list(value):
    """A list of stripped strings from a string, an iterable, or None (a string is one token, not characters)."""
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    return [str(item).strip() for item in value if str(item).strip()]


def _sha256(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _task_row(row):
    entry = dict(row)
    entry["files"] = _load_json(entry.pop("files_json", "[]"), [])
    entry["blocked_by"] = _load_json(entry.pop("blocked_by_json", "[]"), [])
    return entry


def _decision_row(row):
    entry = dict(row)
    entry["evidence"] = _load_json(entry.pop("evidence_json", "[]"), [])
    entry["ref"] = f"D{entry['id']}"
    return entry


def _message_row(row):
    entry = dict(row)
    entry["to_labels"] = _load_json(entry.pop("to_labels_json", "[]"), [])
    entry["to_roles"] = _load_json(entry.pop("to_roles_json", "[]"), [])
    entry["number"] = _message_number(entry["id"])
    return entry


def _inbox_entry(row, *, dlq_notice=False):
    entry = _message_row(row)
    entry["has_full_body"] = bool(row["has_full_body"])
    entry["delivery"] = {
        "recipient_label": row["delivery_recipient"],
        "status": row["delivery_status"],
        "reason": row["delivery_reason"],
        "acked_at": row["delivery_acked_at"],
    }
    entry["dlq"] = bool(dlq_notice) or row["delivery_status"] == "dlq"
    return entry


def _validate_signoff_body_bytes(byte_len):
    """Refuse an oversized sign_off summary before mutating any session, lease, question, or message."""
    if byte_len > BODY_HARD_LIMIT:
        raise ValidationError(
            f"sign_off body is {byte_len} UTF-8 bytes; BODY_HARD_LIMIT is {BODY_HARD_LIMIT} (64 KiB). "
            f"Keep sign_off summary/landed/open_items concise or store details as an artifact "
            f"(put_artifact, up to {ARTIFACT_MAX_BYTES} bytes)")


def _signoff_text(label, role, *, landed=None, open_items=None, summary="", released=None, kept=None):
    """The SIGN-OFF body the board's header asks for: label and role, landed, open, claims, listener line."""
    lines = [f"SIGN-OFF — {label} ({role}).",
             f"Landed: {_one_line(landed) or 'nothing in this sign-off'}.",
             f"Open: {_one_line(open_items) or 'nothing; no new work taken'}."]
    released = released or []
    kept = kept or []
    claims = ", ".join(released) if released else "none held"
    if kept:
        claims += f"; detached and kept until PID/force release: {', '.join(kept)}"
    lines.append(f"Claims released: {claims}.")
    lines.append("Listener stopped; this session takes no new work.")
    if summary:
        lines.append(_one_line(summary))
    return "\n".join(lines)


def _one_line(value):
    """A free-text field flattened to one line, so the board's header and Kind line stay parseable."""
    if value is None:
        return ""
    return " ".join(str(value).split())
