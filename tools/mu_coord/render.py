"""The compact, read-only board projection: what `AGENT_CONVERSATION.md` becomes once `mu_coord` owns the messages.

The live board is about 2,242 lines and ~98k tokens once every open claim, every hand-off and every notice since the
last rotation is counted, and a new session reads it at startup (D3, §0 S4). The projection replaces the *reading* of
that history with two tables and three short sections — sessions, live leases, the open work/audit queue, the open JR
decisions, and the last 25 messages — around 150–250 lines, so a session start costs a few thousand tokens instead of
a hundred thousand.

It is **read-only by design**: the banner says so, `write_atomic` is the only writer, and it writes `tmp` + `os.replace`
so a reader never sees a half-written file and an interrupted render leaves the previous projection intact. Hand-writes
to this file are lost on the next render; the MCP tools, the CLI and `tools/agent_board_post` are where a message goes.

`render_board(store, recent_messages=25)` returns the Markdown and `render_decisions_md(store)` returns the decision
file's canonical sections; neither touches the disk unless the caller asks `write_atomic` to.
"""

from __future__ import annotations

import contextlib
import fcntl
import os
import re
import sys
import tempfile
import time
from pathlib import Path

from tools.mu_coord.schema import iso_age_seconds, utc_now
from tools.mu_coord.store import CoordStore

# The projection's budget: §2.4's "~150–250 lines (~4–6k tokens)". The sections are capped by rows and the finished
# document is hard-capped as a last resort, so a pathological database still renders a readable file.
MAX_RENDERED_LINES = 250
MAX_SESSIONS = 40
MAX_LEASES = 30
MAX_TASKS = 40
MAX_DECISIONS = 40
# Limit the board preview. Use show to read the full body stored in the coordination DB.
SUMMARY_DISPLAY_CHARS = 280
PROJECTION_ENV = "MU_COORD_PROJECTION_MODE"
PROJECTION_MODES = ("append", "render")
BOARD_LOCK_POLL_SECONDS = 0.05
DEFAULT_BOARD_LOCK_TIMEOUT = 10.0
# Server-side projection lock wait: strictly shorter than CoordClient's 10 s HTTP timeout (audit-c1 M2 / L1).
SERVER_BOARD_LOCK_TIMEOUT = 2.0

BANNER = (
    "<!-- Auto-rendered from mu_coord: do not hand-edit. This file is a read-only projection. -->\n"
    "# Agent Conversation\n"
    "\n"
    "**Auto-rendered from `mu_coord` — do not hand-edit.** This projection is written by `tools/mu_coord/render.py`\n"
    "from the coordination database; a hand edit is lost on the next render. Post with the MCP tools\n"
    "(`coord_post`), `python3 -m tools.mu_coord`, or `python3 -m tools.agent_board_post`, and read the full history\n"
    "from the store.\n"
)

PROJECTION_HEADER = BANNER.splitlines()[0]
APPEND_MARKER = "<!-- Appended board messages -->"
# The projection's closing line (audit-cp M-2848 L1). It marks where the rendered document ends, so a legacy
# offset listener can tell genuinely appended traffic from the projection above it: anything below this line was
# written by an `append` bridge after the render and is live. `tools/agent_board_listen.sh` treats it as its
# append signal, like `APPEND_MARKER`.
END_MARKER = "<!-- End of mu_coord projection; messages below are appended live -->"
_BOARD_FLOOR_RE = re.compile(r"<!-- mu_coord board floor: ([0-9]+) -->")

_HEADER_RE = re.compile(r"^(?:#|##|###|####)\s")
_FENCE_RE = re.compile(r"^```")
BODY_FORGER_RE = re.compile(r"^(?:## |\*\*Kind:\*\*|<!--)")
MESSAGE_RE = re.compile(r"^## M-(\d{4,}) ", re.M)
_CONTROL_OR_LINE_SEP_RE = re.compile(r"[\x00-\x1f\x7f\u0085\u2028\u2029]+")
_BLOCK_HEADER_RE = re.compile(r"^## M-\d{4,} ")


def _header_safe(value, *, default=""):
    """Flatten header/Kind metadata to a single line free of control characters and delimiter spoofing."""
    if value is None:
        return default
    cleaned = _CONTROL_OR_LINE_SEP_RE.sub(" ", str(value))
    cleaned = " ".join(cleaned.split()).replace(" · ", " / ")
    return cleaned or default


def _validate_message_block(lines):
    """Refuse any rendered message block carrying an unintended column-0 header or Kind line."""
    expanded = "\n".join(lines).splitlines()
    if len(expanded) < 2 or not _BLOCK_HEADER_RE.match(expanded[0]) or not expanded[1].startswith("**Kind:** "):
        raise ValueError("rendered message block does not start with a single header and Kind line")
    for line in expanded[2:]:
        if BODY_FORGER_RE.match(line):
            raise ValueError(f"refusing forged column-0 board structure in rendered message block: {line[:80]!r}")
    return lines


def _age(seconds):
    """A compact age/time-left: 45s, 12m, 3h, 2d; '?' when the timestamp is missing."""
    if seconds is None:
        return "?"
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m"
    if seconds < 86_400:
        return f"{seconds // 3600}h"
    return f"{seconds // 86_400}d"


def _cell(value, *, limit=60):
    """One table cell: no pipes, no newlines, truncated with an ellipsis."""
    text = " ".join(str("" if value is None else value).split())
    text = text.replace("|", "\\|")
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text or "—"


def _one_line(text, *, limit=SUMMARY_DISPLAY_CHARS):
    """A summary flattened to one line and truncated for display."""
    flat = " ".join(str(text or "").split())
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"


def _sanitised_lines(text):
    """Body lines that cannot read as board structure.

    The rendered file is Markdown a human and (transitionally) the legacy readers parse, so a message body must not
    contribute a column-0 `## ` header, a `**Kind:**` line, a code fence, or an HTML comment marker (`<!-- ...`).
    Indenting such a line keeps it visible and harmless.
    """
    out = []
    for line in str(text or "").splitlines():
        if _HEADER_RE.match(line) or line.startswith("**Kind:**") or _FENCE_RE.match(line) or line.startswith("<!--"):
            line = "  " + line
        out.append(line.rstrip())
    return out


def _table(headers, rows):
    """A Markdown table from headers and pre-formatted cell lists; one italic row when there is nothing to show."""
    if not rows:
        empty = " | ".join(["_none_"] + [""] * (len(headers) - 1))
        return f"| {' | '.join(headers)} |\n|{'|'.join('---' for _ in headers)}|\n| {empty} |"
    lines = [f"| {' | '.join(headers)} |", f"|{'|'.join('---' for _ in headers)}|"]
    for row in rows:
        lines.append(f"| {' | '.join(row)} |")
    return "\n".join(lines)


def render_board(store: CoordStore, *, recent_messages=25) -> str:
    """The compact read-only projection of the coordination plane, as Markdown.

    Five sections, in the order a session reads them: who is alive, what is claimed, what is open, what JR still has
    to decide, and what was just said. The snapshot purges expired leases first, so the leases table cannot show a
    claim that is already over.
    """
    snapshot = store.status_snapshot(recent_messages=max(int(recent_messages), 0))
    sessions = snapshot["sessions"]
    leases = snapshot["leases"]
    tasks = snapshot["tasks"]["queue"]
    decisions = snapshot["decisions_open"]
    messages = snapshot["messages"]
    dlq = snapshot["dlq"]
    counts = snapshot["counts"]

    parts = [BANNER.rstrip("\n"), ""]
    parts.append(
        f"**As of {snapshot['generated_at']}** · {counts['sessions']} session(s) · {counts['leases']} live lease(s) · "
        f"{counts['tasks_open']} open task(s) · {counts['messages']} message(s) · {counts['dlq']} DLQ warning(s) · "
        f"{counts['decisions_open']} open JR decision(s)"
    )
    parts.append("")

    # 2. Active sessions.
    parts.append("## Sessions")
    parts.append("")
    rows = []
    for status in ("active", "paused", "signed_off"):
        for session in sessions.get(status, []):
            rows.append([
                _cell(session["label"], limit=28),
                _cell(session["role"]),
                _cell(session["model"], limit=34),
                _cell(session["box"], limit=6),
                _cell(status, limit=10),
                _age(iso_age_seconds(session.get("last_heartbeat_at"))),
            ])
    rows = rows[:MAX_SESSIONS]
    parts.append(_table(["label", "role", "model", "box", "status", "heartbeat age"], rows))
    parts.append("")

    # 3. Live leases.
    parts.append("## Live leases")
    parts.append("")
    lease_rows = []
    for lease in leases[:MAX_LEASES]:
        lease_rows.append([
            _cell(lease["resource_key"], limit=34),
            _cell(lease["holder_label"], limit=28),
            _cell(lease["owner_pid"] if lease["owner_pid"] is not None else "—", limit=8),
            _cell(_age(lease.get("seconds_remaining")), limit=8),
            _cell(lease["purpose"], limit=52),
        ])
    parts.append(_table(["resource", "holder", "PID", "expires in", "purpose"], lease_rows))
    parts.append("")

    # 4. Open work and the audit queue.
    parts.append("## Open work & audit queue")
    parts.append("")
    task_rows = []
    for task in tasks[:MAX_TASKS]:
        artifact = task.get("commit_sha") or task.get("report_path") or ""
        owner = task.get("owner_label") or task["assigned_role"]
        blocked = ",".join(task.get("blocked_by") or []) or "—"
        task_rows.append([
            _cell(task["task_id"], limit=10),
            _cell(task["state"], limit=14),
            _cell(owner, limit=24),
            _cell(artifact, limit=18),
            _cell(blocked, limit=16),
            _cell(task["title"], limit=56),
        ])
    parts.append(_table(["task_id", "state", "role/owner", "sha/report", "blocked_by", "title"], task_rows))
    parts.append("")

    # 5. Open JR decisions and blockers.
    parts.append("## Open JR decisions & blockers")
    parts.append("")
    bullets = []
    for decision in decisions[:MAX_DECISIONS]:
        bullets.append(f"- **D{decision['id']}** · {_one_line(decision['title'], limit=110)} "
                       f"_(proposed by `{decision['proposed_by']}`)_")
    for task in tasks:
        if task["state"] == "blocked_jr":
            bullets.append(f"- **{task['task_id']}** is blocked on JR: {_one_line(task['title'], limit=110)}")
    if dlq:
        reasons = {}
        for row in dlq:
            reasons[row["reason"] or "unknown"] = reasons.get(row["reason"] or "unknown", 0) + 1
        detail = ", ".join(f"{reason} ×{count}" for reason, count in sorted(reasons.items()))
        bullets.append(f"- **DLQ:** {len(dlq)} delivery warning(s) — {detail}")
    parts.append("\n".join(bullets) if bullets else "_Nothing open for JR._")
    parts.append("")

    # 6. Recent activity: the last N messages, one compact block each.
    parts.append(f"## Recent activity (last {len(messages)} message(s))")
    parts.append("")
    for message in messages:
        parts.extend(_message_block(message))
    if not messages:
        parts.append("_No messages yet._")
        parts.append("")

    text = "\n".join(parts).rstrip("\n") + "\n"
    # The end marker is added after the hard line cap so it is always the last line of the projection, and any
    # `append`-mode post that follows it is visibly below the rendered document (audit-cp M-2848 L1). The body is
    # capped two lines short so the marker and its blank line stay inside `MAX_RENDERED_LINES`.
    body_lines = max(1, MAX_RENDERED_LINES - 2)
    return _cap_lines(text, body_lines).rstrip("\n") + "\n\n" + END_MARKER + "\n"


def _format_message_lines(message, *, max_body_chars=SUMMARY_DISPLAY_CHARS):
    """One message formatted as header line, Kind line, sanitised body and optional artifact."""
    recipient_bits = []
    to_labels = message.get("to_labels") or []
    to_roles = message.get("to_roles") or []
    for token in to_labels:
        safe_token = _header_safe(token)
        if safe_token:
            recipient_bits.append(safe_token)
    for role in to_roles:
        safe_role = _header_safe(role)
        if not safe_role:
            continue
        token = f"role:{safe_role}"
        if token not in recipient_bits:
            recipient_bits.append(token)
    to_text = ", ".join(recipient_bits) or "—"
    topic = _header_safe(message.get("topic"), default="general").lstrip("#") or "general"
    raw_id = message.get("id") if message.get("id") is not None else message.get("message_id")
    number = _header_safe(message.get("number")) if message.get("number") else f"M-{int(raw_id):04d}"
    created_at = _header_safe(message.get("created_at"), default="?")
    sender_model = _header_safe(message.get("sender_model"), default="unknown").replace("(", "[").replace(")", "]")
    sender_label = _header_safe(message.get("sender_label"), default="?")
    lines = [f"## {number} · {created_at} · from: {sender_model} ({sender_label}) · to: {to_text} · #{topic}"]
    kind_line = f"**Kind:** {_header_safe(message.get('kind'), default='NOTICE')}"
    if message.get("reply_to"):
        kind_line += f" · **Re:** M-{int(message['reply_to']):04d}"
    if message.get("principal") == "human":
        kind_line += " · **Principal:** human"
    if message.get("trace_id"):
        safe_trace = _header_safe(message.get("trace_id"))
        if safe_trace:
            kind_line += f" · trace: {safe_trace}"
    lines.append(kind_line)
    summary = message.get("summary") or ""
    full_body = message.get("body")
    body = full_body if max_body_chars is None and full_body is not None else summary
    clipped = max_body_chars is not None and len(body) > max_body_chars
    if clipped:
        body = body[: max_body_chars - 1].rstrip() + "…"
    lines.extend(_sanitised_lines(body))
    if max_body_chars is not None and (clipped or message.get("has_full_body")):
        lines.append(f"`python3 -m tools.mu_coord show {number}`")
    if message.get("artifact_path"):
        safe_artifact = _header_safe(message.get("artifact_path"))
        if safe_artifact:
            lines.append(f"`Artifact:` {safe_artifact}")
    lines.append("")
    return _validate_message_block(lines)


def _message_block(message):
    """One message as §2.4's compact block: header line, Kind line, summary and artifact."""
    return _format_message_lines(message, max_body_chars=SUMMARY_DISPLAY_CHARS)


def format_appended_message(message):
    """Format one store message dict as a canonical Markdown block for `append` mode."""
    return "\n".join(_format_message_lines(message, max_body_chars=None))


def _cap_lines(text, limit):
    """Hard-cap the document at `limit` lines, saying so on the last line rather than dropping a half block silently."""
    lines = text.splitlines()
    if len(lines) <= limit:
        return text
    kept = lines[: limit - 1]
    kept.append(f"_… truncated at {limit} lines; read the store for the rest (`python3 -m tools.mu_coord`)._")
    return "\n".join(kept) + "\n"




def render_decisions_md(store: CoordStore) -> str:
    """The canonical decision sections as Markdown: what JR decided, then what is still open.

    This is the on-demand export of `docs/reference/OPEN_DECISIONS.md`'s content once `mu_coord` owns the numbering
    (D4): decisions carry their one unified id, the deciding human, and the date, so the file can be regenerated
    instead of hand-edited, and an agent's proposal is visibly not a decision.
    """
    decisions = store.list_decisions(limit=2000)
    decided = [d for d in decisions if d["status"] == "decided"]
    open_items = [d for d in decisions if d["status"] == "open"]
    superseded = [d for d in decisions if d["status"] == "superseded"]
    parts = [
        "# Open decisions — only JR can make these",
        "",
        "**Auto-rendered from `mu_coord` — do not hand-edit.** The numbering is the unified sequence of "
        "AGENT_COORDINATION_V2 D4: one counter, any existing id skipped, so `D100`/`D101` keep their numbers. A "
        "decision is recorded only by the human; an agent's entry is a proposal and says so.",
        "",
        f"**Status:** {len(decided)} decided · {len(open_items)} open · {len(superseded)} superseded "
        f"(as of {utc_now().strftime('%Y-%m-%dT%H:%M:%SZ')}).",
        "",
        "---",
        "",
    ]
    if open_items:
        parts.extend(["## Open (awaiting JR)", ""])
        for decision in open_items:
            parts.extend(_decision_section(decision))
    if decided:
        parts.extend(["## Decided", ""])
        for decision in decided:
            parts.extend(_decision_section(decision))
    if superseded:
        parts.extend(["## Superseded", ""])
        for decision in superseded:
            parts.extend(_decision_section(decision))
    if not decisions:
        parts.extend(["_No decisions recorded yet._", ""])
    return "\n".join(parts).rstrip("\n") + "\n"


def _decision_section(decision):
    """One `### D<n> · title` section with its status line, body and evidence."""
    status = decision["status"]
    if status == "decided":
        when = _header_safe((decision.get("decided_at") or decision.get("created_at") or "")[:10])
        decided_by = _header_safe(decision.get("decided_by"), default="jr")
        status_line = f"**DECIDED {when} — {decided_by}.**"
    elif status == "open":
        proposed_by = _header_safe(decision.get("proposed_by"), default="?")
        principal = _header_safe(decision.get("principal"), default="agent_proposal")
        status_line = f"**PROPOSED by `{proposed_by}` ({principal}) — open, awaiting JR.**"
    else:
        proposed_by = _header_safe(decision.get("proposed_by"), default="?")
        status_line = f"**SUPERSEDED** (proposed by `{proposed_by}`)."
    title = _header_safe(decision.get("title"), default="(untitled)")
    lines = [f"### D{decision['id']} · {title}", status_line, ""]
    lines.extend(_sanitised_lines(decision.get("body") or ""))
    evidence = decision.get("evidence") or []
    if evidence:
        safe_evidence = [_header_safe(item) for item in evidence if _header_safe(item)]
        if safe_evidence:
            lines.extend(["", "**Evidence.** " + ", ".join(safe_evidence)])
    lines.extend(["", "---", ""])
    return lines


def write_atomic(path, text, *, replace=True):
    """Publish complete text through a temporary file. With replace=False, an existing path is refused.

    The temporary file is created in the target's own directory (a cross-filesystem `os.replace` is not atomic), the
    bytes are flushed and fsynced before the rename, and the temporary file is removed if anything fails — a failed
    render leaves the previous projection exactly as it was.
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        mode = target.stat().st_mode & 0o777
    except OSError:
        mode = 0o644                                   # a new projection is group/other readable, like the board
    handle, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
            os.fchmod(stream.fileno(), mode)           # mkstemp is 0600; keep the file's previous permissions
        if replace:
            os.replace(tmp_name, target)
        else:
            os.link(tmp_name, target)
            os.unlink(tmp_name)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return target


def projection_mode(*, explicit=None, env=None, warnings=None):
    """`MU_COORD_PROJECTION_MODE`: `append` (default) or `render`; an unknown value falls back to `append`."""
    if explicit is not None and str(explicit).strip():
        mode = str(explicit).strip().casefold()
    else:
        env_map = os.environ if env is None else env
        mode = (env_map.get(PROJECTION_ENV) or "").strip().casefold() or "append"
    if mode not in PROJECTION_MODES:
        if warnings is not None:
            warnings.append(f"{PROJECTION_ENV}={mode!r} is not append or render; using append")
        return "append"
    return mode


@contextlib.contextmanager
def board_lock(board_path, timeout=DEFAULT_BOARD_LOCK_TIMEOUT):
    """Acquire an exclusive `fcntl.flock` on `<board_path>.lock` (the lock `agent_board_post` uses)."""
    lock_path = Path(str(board_path) + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(lock_path, "a+", encoding="utf-8")
    timeout = float(timeout() if callable(timeout) else timeout)
    deadline = time.monotonic() + max(0.0, timeout)
    try:
        while True:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(f"cannot take the lock {lock_path} within {timeout:g}s")
                time.sleep(min(BOARD_LOCK_POLL_SECONDS, remaining))
        yield handle
    finally:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        finally:
            handle.close()


def board_floor(text):
    """Highest message number, including any legacy floor retained by a compact projection."""
    highest = max((int(found) for found in MESSAGE_RE.findall(text)), default=0)
    if text.startswith(PROJECTION_HEADER + "\n"):
        marker = text.split("\n", 2)[1]
        match = _BOARD_FLOOR_RE.fullmatch(marker)
        if match:
            highest = max(highest, int(match[1]))
    return highest


def read_board_max(board_path) -> int:
    """Return the board's high-water mark, or 0 when absent/empty."""
    target = Path(board_path)
    return board_floor(target.read_text(encoding="utf-8")) if target.is_file() else 0


def _has_marker_line(text, *markers):
    """Return True when `text` has a whole line (ignoring trailing CR) equal to one of `markers`."""
    targets = set(markers)
    return any(line.rstrip("\r") in targets for line in text.splitlines())


def _board_tail_after_projection(text):
    """The board below the projection's end/append marker: live `append` traffic that a re-render must archive first."""
    lines = text.splitlines(keepends=True)
    for idx, line in enumerate(lines):
        if line.rstrip("\r\n") in (END_MARKER, APPEND_MARKER):
            return "".join(lines[idx + 1:])
    return ""


def write_board_projection(path, rendered):
    """Archive any verbatim board history before replacing the board. Caller holds the board lock."""
    target = Path(path)
    try:
        previous = target.read_bytes().decode("utf-8")
    except FileNotFoundError:
        previous = ""
    headers = [line for line in previous.split("\n") if _BLOCK_HEADER_RE.match(line)]
    is_projection = previous.startswith(PROJECTION_HEADER)
    # A board switched back to append may have legacy bridge headers below the projection banner, and a projection
    # with an end marker may carry `append` traffic below it (audit-cp M-2848 L1); both are verbatim history.
    appended_tail = _board_tail_after_projection(previous)
    has_verbatim = (not is_projection or _has_marker_line(previous, APPEND_MARKER)
                    or any(_BLOCK_HEADER_RE.match(line) for line in appended_tail.split("\n"))
                    or any(not re.search(r" · #[^\r\n]+$", line.rstrip("\r")) for line in headers))
    if headers and has_verbatim:
        numbers = [int(number) for number in MESSAGE_RE.findall(previous)]
        archive = (target.parent / "docs" / "agent_board_archive"
                   / f"AGENT_CONVERSATION_M-{min(numbers):04d}_to_M-{max(numbers):04d}.md")
        try:
            write_atomic(archive, previous, replace=False)
        except FileExistsError:
            # An interrupted cutover may have archived this exact source on its previous attempt.
            if archive.read_bytes() != previous.encode("utf-8"):
                raise
    floor = board_floor(previous)
    if floor > board_floor(rendered):
        header, separator, rest = rendered.partition("\n")
        rendered = f"{header}{separator}<!-- mu_coord board floor: {floor} -->\n{rest}"
    return write_atomic(target, rendered)


def append_board_message(path, message):
    """Append one formatted `mu_coord` message to `path`; caller must hold `board_lock(path)`."""
    target = Path(path)
    if target.exists():
        if not target.is_file():
            raise OSError(f"{target} is not a file")
        existing = target.read_text(encoding="utf-8")
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        existing = ""
    if not existing or existing.endswith(("\n\n", "\n\r\n")):
        separator = ""
    elif existing.endswith("\n"):
        separator = "\n"
    else:
        separator = "\n\n"
    block = format_appended_message(message)
    _validate_message_block(block.splitlines())
    with open(target, "a", encoding="utf-8") as handle:
        if (existing.startswith(PROJECTION_HEADER)
                and not _has_marker_line(existing, APPEND_MARKER, END_MARKER)):
            separator += APPEND_MARKER + "\n"
        handle.write(separator + block)


def project_board(board_path, *, store=None, lock=None, message=None, mode=None, env=None,
                  timeout=DEFAULT_BOARD_LOCK_TIMEOUT):
    """Project `mu_coord` state or a new message onto `board_path` under `<board_path>.lock`."""
    warnings = []
    resolved_mode = projection_mode(explicit=mode, env=env, warnings=warnings)
    target = Path(board_path)
    with board_lock(target, timeout=timeout):
        if resolved_mode == "render":
            if store is None:
                raise ValueError("render projection requires a CoordStore")
            if lock is not None:
                with lock:
                    rendered = render_board(store)
            else:
                rendered = render_board(store)
            try:
                write_board_projection(target, rendered)
            except OSError as exc:
                warnings.append(f"coord projection: {exc}; board archive or rewrite failed")
                if message is not None:
                    append_board_message(target, message)
                    warnings.append("coord projection: archive or rewrite failed; message appended instead")
        elif message is not None:
            append_board_message(target, message)
    return warnings


def try_project_board(board_path, *, store=None, lock=None, message=None, mode=None, env=None,
                      timeout=DEFAULT_BOARD_LOCK_TIMEOUT):
    """Fail-soft wrapper around `project_board`: never raises, returns warnings instead."""
    try:
        return project_board(board_path, store=store, lock=lock, message=message, mode=mode, env=env, timeout=timeout)
    except Exception as exc:
        return [f"coord projection: {type(exc).__name__}: {exc}; message committed to mu_coord only"]


def commit_and_project(
    board_path,
    commit,
    *,
    store=None,
    lock=None,
    caller_board_max=None,
    mode=None,
    env=None,
    timeout=DEFAULT_BOARD_LOCK_TIMEOUT,
    project=True,
    extract_message=None,
):
    """Acquire `<board>.lock` BEFORE committing so `board_max` floor and projection stay ordered and monotonic.

    When `project=False` or `board_path is None`, skips `<board>.lock` and commits directly with `caller_board_max`.
    If acquiring `<board>.lock` or reading `board_path` fails (e.g. `TimeoutError` within `timeout`), falls back
    fail-soft: commits to SQLite with `caller_board_max` and attaches a projection warning without losing the message.
    """
    if not project or board_path is None:
        return commit(caller_board_max)

    target = Path(board_path)
    warnings = []
    resolved_mode = projection_mode(explicit=mode, env=env, warnings=warnings)
    lock_cm = board_lock(target, timeout=timeout)
    try:
        lock_cm.__enter__()
    except Exception as exc:
        result = commit(caller_board_max)
        msg = extract_message(result) if extract_message else result
        if isinstance(msg, dict):
            if warnings:
                msg.setdefault("warnings", []).extend(warnings)
            msg.setdefault("warnings", []).append(
                f"coord projection: {type(exc).__name__}: {exc}; message committed to mu_coord only"
            )
        return result

    exc_info = (None, None, None)
    try:
        try:
            file_max = read_board_max(target)
        except Exception as exc:
            result = commit(caller_board_max)
            msg = extract_message(result) if extract_message else result
            if isinstance(msg, dict):
                if warnings:
                    msg.setdefault("warnings", []).extend(warnings)
                msg.setdefault("warnings", []).append(
                    f"coord projection: {type(exc).__name__}: {exc}; message committed to mu_coord only"
                )
            return result

        floor = max(int(caller_board_max or 0), file_max) or None
        result = commit(floor)
        msg = extract_message(result) if extract_message else result
        if msg is not None:
            try:
                if resolved_mode == "render":
                    if store is None:
                        raise ValueError("render projection requires a CoordStore")
                    if lock is not None:
                        with lock:
                            rendered = render_board(store)
                    else:
                        rendered = render_board(store)
                    try:
                        write_board_projection(target, rendered)
                    except OSError as exc:
                        append_board_message(target, msg)
                        warnings.append(f"coord projection: archive or rewrite failed ({exc}); message appended instead")
                else:
                    append_board_message(target, msg)
            except Exception as exc:
                warnings.append(
                    f"coord projection: {type(exc).__name__}: {exc}; message committed to mu_coord only"
                )
        if warnings and isinstance(msg, dict):
            msg.setdefault("warnings", []).extend(warnings)
        return result
    except BaseException:
        exc_info = sys.exc_info()
        raise
    finally:
        lock_cm.__exit__(*exc_info)
