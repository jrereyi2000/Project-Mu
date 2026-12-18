"""Import the live Markdown board and `OPEN_DECISIONS.md` into `mu_coord`, once, without changing either file.

The cutover cannot ask sixteen running sessions to stop and restart, so the coordination plane has to arrive already
knowing what the board knows: every message, every label, every decision number. This module is that one-shot import,
and it is **idempotent** — a second run imports nothing new, so the daemon can safely call it on every start.

What it reads and how it maps:

- **`AGENT_CONVERSATION.md`** (default: the main checkout's, resolved from `git worktree list`), parsed with the
  board's own grammar (`tools.agent_board_rotate.split_board`) but the message number, sender and recipients read here
  from the header line, so a widened `M-\\d{4,}` in either place still agrees. Each message keeps **its own id**, so
  `M-2540` in the store is `M-2540` on the board and every `Re:` citation still resolves. The board's local
  `date '+%Y-%m-%d %H:%M %Z'` stamp is converted to the schema's UTC `YYYY-MM-DDTHH:MM:SSZ` (the writer's own box
  decided the zone; an unreadable stamp inherits the previous message's time so order is preserved).
- **`docs/reference/OPEN_DECISIONS.md`** (default: the main checkout's): every `### D<n> · title` section becomes a
  decision with that id, `decided` when the section says DECIDED (the human decided it) and `open`/`agent_proposal`
  otherwise. `counters('next_decision_id')` is then seeded to `max(id < 100) + 1`, so the next PC-1 decision is `D47`
  while `D100`/`D101` are preserved and skipped when allocation reaches them (D4).
- **Sessions:** each label the board names is registered with the model id from its messages, a role and agent class
  inferred from the label and model, and `active` unless its newest message is a `SIGN-OFF` (which makes it
  `signed_off`, with that message's body as its summary). An existing session row is never overwritten — a live
  session's registration always wins over an inferred one.

**Neither source file is ever written.** They are opened read-only by the caller and this module only parses the text
it was given; the database is the only thing it changes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from tools.agent_board_rotate import split_board
from tools.mu_coord import schema
from tools.mu_coord.schema import to_iso, utc_now
from tools.mu_coord.store import KINDS, CoordStore, _json_list

# `## M-2540 · 2026-11-20 15:04 EST · from: deepseek-v4.1-flash (builder-97) · to: all, jr` — the number is read with
# §2.1's widened `\d{4,}` so this reader and the Phase 0 readers agree on a five-digit board. The middle field is cut
# into its stamp, sender and recipients separately, because a legacy header may carry no `· to:` at all.
BOARD_HEADER_RE = re.compile(r"^## M-(?P<number>\d{4,})\s+·\s+(?P<middle>[^\n]*)$", re.M)
FROM_RE = re.compile(r"·\s*from:\s*(?P<sender>[^·]*?)\s*(?:·\s*to:\s*(?P<to>[^\n]*))?$")
SENDER_RE = re.compile(r"^(?P<model>.*?)\s*\((?P<label>[^()\n]*)\)\s*$")
KIND_LINE_RE = re.compile(r"^\*\*Kind:\*\*[ \t]*(?P<field>[^\n]*)$", re.M)
REPLY_RE = re.compile(r"(?i)\bRe:\s*(?P<refs>.*)$")
M_REF_RE = re.compile(r"M-(\d{4,})")

# A decision section heading and the file's rolling status line; the status line marks the end of the sections.
DECISION_HEADING_RE = re.compile(r"^### D(?P<number>\d+)\s+·\s+(?P<title>[^\n]*)$", re.M)
DECISION_STATUS_RE = re.compile(r"^\*\*Status of the\b", re.M)
DECIDED_RE = re.compile(r"\bDECIDED\s+(?P<date>\d{4}-\d{2}-\d{2})")
# The opening line of a section that JR has settled. The file has written it several ways ("**DECIDED 2026-11-12 —
# …**", "**DECIDED IN PRACTICE …**", "**P8-13 — SETTLED …**", "**ACTED BY JR …**"), so the marker is read from the
# section's own first line only: a later mention of DECIDED is a citation of another decision, not this one's status.
DECISION_MARKER_RE = re.compile(r"\b(?:DECIDED|SETTLED|ACTED BY JR|ANSWERED|RESOLVED)\b")

# A board stamp has no seconds and is the writer's local zone: `2026-11-20 15:04 EST`.
STAMP_RE = re.compile(r"^(?P<date>\d{4}-\d{2}-\d{2})\s+(?P<time>\d{2}:\d{2})")

# What a label and a model id imply about the session. These are inferences, recorded as such: an existing session row
# is never overwritten, so a real registration always beats a guess.
ROLE_PREFIXES = (
    ("audit", "auditor"),
    ("builder", "builder"),
    ("orchestr", "orchestrator"),
    ("pc1-", "pc_driver"),
    ("pc2-", "pc_driver"),
    ("madden", "pc_driver"),
    ("pilot", "pc_driver"),
    ("decide", "orchestrator"),
    ("project", "orchestrator"),
)
MODEL_CLASSES = (
    # JR 2026-12-18, D58: Gemini Helium is the default Antigravity model and maps to the existing
    # Hydrogen route classes (`hydrogen`/`hydrogen2`); keep the older gemini-4-* mappings too.
    ("gemini-helium2", "hydrogen2"),
    ("gemini-helium", "hydrogen"),
    ("gemini-4-hydrogen2", "hydrogen2"),
    ("gemini-4-argon2", "argon2"),
    ("gemini-4-neon2", "neon2"),
    ("gemini-4-hydrogen", "hydrogen"),
    ("gemini-4-argon", "argon"),
    ("gemini-4-neon", "neon"),
    ("hydrogen2", "hydrogen2"),
    ("argon2", "argon2"),
    ("neon2", "neon2"),
    ("hydrogen", "hydrogen"),
    ("argon", "argon"),
    ("neon", "neon"),
    ("deepseek", "deepseek"),
    ("muse", "muse"),
    ("kimi", "kimi"),
    ("qwen", "qwen"),
    ("minimax", "minimax"),
    ("gpt", "codex"),
    ("codex", "codex"),
    ("claude", "opus"),
    ("opus", "opus"),
    ("sonnet", "opus"),
    ("haiku", "opus"),
    ("fable", "opus"),
)


# ----------------------------------------------------------------------------------------------------- parsing ---

def _board_moment(stamp, *, fallback):
    """The board's `YYYY-MM-DD HH:MM Z` local stamp as an aware UTC datetime, or `fallback` when unreadable."""
    found = STAMP_RE.match((stamp or "").strip())
    if not found:
        return fallback
    try:
        naive = datetime.strptime(f"{found.group('date')} {found.group('time')}", "%Y-%m-%d %H:%M")
    except ValueError:
        return fallback
    # The board writes the box's local wall-clock time, so the naive value is that box's local time and attaching the
    # local zone is the honest conversion. The store keeps UTC, which is what lets two boxes compare stamps.
    return naive.astimezone(timezone.utc)


def _split_header(chunk):
    """(number, stamp, model, label, recipients) from a message header, or Nones when it has none."""
    found = BOARD_HEADER_RE.search(chunk)
    if not found:
        return None, None, None, None, []
    middle = found.group("middle")
    stamp = middle.split("·")[0].strip()
    from_field = FROM_RE.search(middle)
    if from_field is None:
        return int(found.group("number")), stamp, middle.strip(), "unknown", []
    sender = SENDER_RE.match(from_field.group("sender").strip())
    model = sender.group("model").strip() if sender else from_field.group("sender").strip()
    label = sender.group("label").strip() if sender else "unknown"
    recipients = []
    for token in (from_field.group("to") or "").split(","):
        text = " ".join(token.split())
        if text:
            recipients.append(text)
    return int(found.group("number")), stamp, model or "unknown", label, recipients


def _split_body(chunk):
    """(kind, kinds, body, reply_numbers) for a message chunk: the Kind line read, the body after it, its `Re:` refs.

    A Kind field may name several kinds (`NOTICE · SIGN-OFF`). The store's column holds one, so a SIGN-OFF wins when it
    is named — that is the decisive one for a label's state and it is how the board's own sign-off reader counts it —
    and otherwise the first kind the header names.
    """
    kinds = []
    body_lines = []
    lines = chunk.splitlines()
    seen_kind = False
    for index, line in enumerate(lines):
        if index == 0:
            continue                                    # the header line
        if not seen_kind and KIND_LINE_RE.match(line):
            seen_kind = True
            field = KIND_LINE_RE.match(line).group("field")
            for token in re.split(r"[·/+]|,(?=\s|$)", field.replace("**", " ")):
                name = token.strip().upper()
                name = "HANDOFF" if name == "HANDOVER" else name   # the board's older spelling
                if name in KINDS and name not in kinds:
                    kinds.append(name)
            continue
        body_lines.append(line)
    kind = "SIGN-OFF" if "SIGN-OFF" in kinds else (kinds[0] if kinds else "NOTICE")
    body = "\n".join(body_lines).strip()
    reply_numbers = []
    found_kind = KIND_LINE_RE.search(chunk)
    if found_kind:
        reply = REPLY_RE.search(found_kind.group("field"))
        if reply:
            reply_numbers = [int(number) for number in M_REF_RE.findall(reply.group("refs"))]
    return kind, kinds, body, reply_numbers


def parse_board(text, *, source_box="pc1"):
    """Every message and every label a board's text holds, in file order; nothing is written.

    `id` is the board's own `M-` number, so the store's ids and the board's citations stay the same numbers. A message
    whose header is unreadable is skipped rather than guessed at (the board's remaining text is not a message).
    """
    _header, messages = split_board(text)
    parsed = []
    sessions = {}
    fallback = utc_now()
    for message in messages:
        number, stamp, model, label, recipients = _split_header(message.text)
        if number is None:
            continue
        moment = _board_moment(stamp, fallback=fallback)
        fallback = moment
        kind, _kinds, body, reply_numbers = _split_body(message.text)
        summary = body if len(body) <= 1500 else body[:1499].rstrip() + "…"
        parsed.append({
            "id": number,
            "sender_label": label,
            "sender_model": model,
            "kind": kind,
            "topic": "general",
            "to_labels": recipients,
            "summary": summary or f"({kind})",
            "created_at": to_iso(moment),
            "reply_numbers": reply_numbers,
        })
        entry = sessions.setdefault(label, {
            "label": label, "model": model, "started_at": to_iso(moment),
            "last_heartbeat_at": to_iso(moment), "status": "active", "summary": "",
        })
        entry["model"] = model
        entry["last_heartbeat_at"] = to_iso(moment)
        entry["status"] = "signed_off" if kind == "SIGN-OFF" else "active"
        if kind == "SIGN-OFF":
            entry["summary"] = summary
        entry["box"] = "pc2" if label.casefold().startswith("pc2") else source_box
    return {"messages": parsed, "sessions": sessions}


def parse_decisions(text):
    """Every `### D<n> · title` section of the decision file, with its status, body and date.

    A section is decided when its own opening lines say DECIDED — that is how JR's answers are recorded — and open
    otherwise, in which case it is an `agent_proposal` (an agent's brief is not a decision). The date is the one the
    section names, or None when it names a decision without one.
    """
    headings = list(DECISION_HEADING_RE.finditer(text))
    status = DECISION_STATUS_RE.search(text)
    limit = status.start() if status else len(text)
    parsed = []
    for index, heading in enumerate(headings):
        start = heading.end()
        end = headings[index + 1].start() if index + 1 < len(headings) else limit
        if start >= limit:
            continue
        body = text[start:end]
        body = re.sub(r"\n+\s*---\s*$", "", body.strip()).strip()
        opening = body[:400]
        first_line = body.splitlines()[0] if body.splitlines() else ""
        date = DECIDED_RE.search(opening)
        decided = bool(DECISION_MARKER_RE.search(first_line)) or date is not None
        parsed.append({
            "id": int(heading.group("number")),
            "title": heading.group("title").strip(),
            "status": "decided" if decided else "open",
            "principal": "human" if decided else "agent_proposal",
            "decided_by": "jr" if decided else None,
            "decided_date": date.group("date") if date else None,
            "body": body,
        })
    return parsed


def infer_agent_class(model):
    """The session's agent class from its model id; `unknown` when nothing matches, never a guess at a route."""
    text = (model or "").casefold()
    # Exact GLM-5.3 model-id match: `glm-5.3`/`glm53` (optionally provider-prefixed or with an
    # `:effort`/`#variant` suffix), never `glm-5.3-flash` or another longer model id.
    base = re.sub(r"^go:", "", text).rsplit("/", 1)[-1]
    if re.split(r"[:#]", base, maxsplit=1)[0] in ("glm53", "glm-5.3"):
        return "glm53"
    for needle, agent_class in MODEL_CLASSES:
        if needle in text:
            return agent_class
    return "unknown"


def infer_role(label):
    """The session's role from its board label's prefix; `researcher` when the label says nothing."""
    text = (label or "").casefold()
    if text.startswith("jr") or text in ("human", "jr"):
        return "human"
    for prefix, role in ROLE_PREFIXES:
        if text.startswith(prefix):
            return role
    return "researcher"


# --------------------------------------------------------------------------------------------------- importing ---

def _seed_counter(cur, name, value):
    """Raise a counter to `value`; never lower it, so a live allocation is not undone by a re-import."""
    row = cur.execute("SELECT value FROM counters WHERE name = ?", (name,)).fetchone()
    if row is None:
        cur.execute("INSERT INTO counters (name, value) VALUES (?, ?)", (name, int(value)))
    elif int(row["value"]) < int(value):
        cur.execute("UPDATE counters SET value = ? WHERE name = ?", (int(value), name))


def _seed_message_sequence(cur, highest):
    """Raise SQLite's AUTOINCREMENT floor for `messages` to `highest`, so no later post reuses an imported number."""
    row = cur.execute("SELECT seq FROM sqlite_sequence WHERE name = 'messages'").fetchone()
    if row is None:
        cur.execute("INSERT INTO sqlite_sequence (name, seq) VALUES ('messages', ?)", (int(highest),))
    elif int(row["seq"]) < int(highest):
        cur.execute("UPDATE sqlite_sequence SET seq = ? WHERE name = 'messages'", (int(highest),))


def import_board(store: CoordStore, board_text, *, source_box="pc1"):
    """Import a board's messages and inferred sessions; returns {'messages': {'imported','skipped'}, ...}.

    A number the board used twice is reported in `duplicates`: the schema's primary key keeps the first message and the
    second cannot be stored without renumbering it, so the collision is surfaced rather than silently resolved (the
    board's own rule is that both messages stand, which is exactly what the store's ids stop happening).
    """
    parsed = parse_board(board_text, source_box=source_box)
    imported = skipped = 0
    sessions_imported = 0
    highest = 0
    seen_numbers = set()
    duplicates = set()
    duplicate_artifacts = {}
    with store._write() as cur:                          # one transaction: an import is all or nothing
        for entry in parsed["sessions"].values():
            existing = cur.execute("SELECT label FROM sessions WHERE label = ?", (entry["label"],)).fetchone()
            if existing is not None:
                continue
            cur.execute(
                "INSERT INTO sessions (label, model, agent_class, role, box, status, pid, harness, conversation_id,"
                " started_at, last_heartbeat_at, signed_off_at, signoff_summary)"
                " VALUES (?, ?, ?, ?, ?, ?, NULL, NULL, NULL, ?, ?, ?, ?)",
                (entry["label"], entry["model"], infer_agent_class(entry["model"]), infer_role(entry["label"]),
                 entry["box"], entry["status"], entry["started_at"], entry["last_heartbeat_at"],
                 entry["last_heartbeat_at"] if entry["status"] == "signed_off" else None,
                 entry["summary"] or None),
            )
            sessions_imported += 1
        for message in parsed["messages"]:
            highest = max(highest, message["id"])
            if message["id"] in seen_numbers:
                duplicates.add(message["id"])
                # The second message of a reused number cannot be a row (the id is the primary key and renumbering
                # would break every `Re:`), so its record is kept whole as an artifact: nothing the board showed is
                # lost, and `messages` still holds exactly one row per number (audit-c1 M-2645 F3).
                record = {key: message[key] for key in
                          ("id", "sender_label", "sender_model", "kind", "to_labels", "summary", "created_at")}
                text = (f"Duplicate M-{message['id']:04d} on the board: this is the second message that carries that "
                        f"number (the first one stands in `messages`).\n\n"
                        f"```json\n{json.dumps(record, indent=2, sort_keys=True)}\n```\n")
                artifact_id = f"ART-{store._next_counter(cur, 'artifact_id'):04d}"
                cur.execute(
                    "INSERT INTO artifacts (artifact_id, box, rel_path, content_type, content_text, sha256,"
                    " created_by, created_at) VALUES (?, ?, NULL, 'text/markdown', ?, ?, 'migrate_board', ?)",
                    (artifact_id, source_box, text, hashlib.sha256(text.encode()).hexdigest(), to_iso()),
                )
                duplicate_artifacts[message["id"]] = artifact_id
            seen_numbers.add(message["id"])
            reply_to = _resolve_reply(cur, message)
            cur.execute(
                "INSERT INTO messages (id, trace_id, reply_to, sender_label, sender_model, principal, kind, topic,"
                " to_labels_json, to_roles_json, summary, artifact_path, created_at)"
                " VALUES (?, NULL, ?, ?, ?, 'agent', ?, ?, ?, '[]', ?, NULL, ?)"
                " ON CONFLICT(id) DO NOTHING",
                (message["id"], reply_to, message["sender_label"], message["sender_model"], message["kind"],
                 message["topic"], _json_list(message["to_labels"], "to_labels"), message["summary"],
                 message["created_at"]),
            )
            if cur.rowcount:
                imported += 1
            else:
                skipped += 1
        _seed_message_sequence(cur, highest)
        store._event(cur, "board.import", "migrate_board", "board", "AGENT_CONVERSATION.md",
                     {"imported": imported, "skipped": skipped, "sessions": sessions_imported,
                      "highest": highest, "duplicates": sorted(duplicates),
                       "duplicate_artifacts": duplicate_artifacts})
    return {"messages": {"imported": imported, "skipped": skipped, "highest": highest,
                         "duplicates": sorted(duplicates), "duplicate_artifacts": duplicate_artifacts},
            "sessions": {"imported": sessions_imported}}


def _resolve_reply(cur, message):
    """The first `Re:` number already in the database; a reply to an absent (archived) message stays unlinked."""
    for number in message["reply_numbers"]:
        if number == message["id"]:
            continue
        if cur.execute("SELECT 1 FROM messages WHERE id = ?", (number,)).fetchone() is not None:
            return number
    return None


def import_decisions(store: CoordStore, decisions_text):
    """Import the decision file's sections and seed the unified counter past the pre-100 block (D4)."""
    parsed = parse_decisions(decisions_text)
    imported = skipped = 0
    with store._write() as cur:
        for entry in parsed:
            decided_at = f"{entry['decided_date']}T00:00:00Z" \
                if entry["decided_date"] and entry["status"] == "decided" else None
            cur.execute(
                "INSERT INTO decisions (id, title, status, principal, proposed_by, decided_by, body, evidence_json,"
                " created_at, decided_at) VALUES (?, ?, ?, ?, 'legacy-board', ?, ?, '[]', ?, ?)"
                " ON CONFLICT(id) DO NOTHING",
                (entry["id"], entry["title"], entry["status"], entry["principal"], entry["decided_by"],
                 entry["body"], decided_at or utc_now().strftime("%Y-%m-%dT%H:%M:%SZ"), decided_at),
            )
            if cur.rowcount:
                imported += 1
            else:
                skipped += 1
        # D4: one unified sequence from just above the old PC-1 block. Never lowered, so a decision allocated since
        # the last import keeps its place and its number is never reissued.
        below = cur.execute("SELECT COALESCE(MAX(id), 0) FROM decisions WHERE id < 100").fetchone()[0]
        _seed_counter(cur, "next_decision_id", int(below) + 1)
        counter = cur.execute("SELECT value FROM counters WHERE name = 'next_decision_id'").fetchone()["value"]
        store._event(cur, "decisions.import", "migrate_board", "decision_file", "OPEN_DECISIONS.md",
                     {"imported": imported, "skipped": skipped, "next_decision_id": int(counter)})
    return {"decisions": {"imported": imported, "skipped": skipped, "next_decision_id": int(counter)}}


# -------------------------------------------------------------------------------------------------------- CLI ---

def main_worktree_file(relative):
    """A path in the main checkout (so a worktree session imports the one live file, not its own branch's copy)."""
    root = schema.main_checkout() or Path(__file__).resolve().parents[2]
    return Path(root) / relative


def migrate(store: CoordStore, *, board_path=None, decisions_path=None, source_box="pc1"):
    """Import the board and the decision file into `store`; both are read and never written."""
    board_path = Path(board_path) if board_path else main_worktree_file("AGENT_CONVERSATION.md")
    decisions_path = Path(decisions_path) if decisions_path \
        else main_worktree_file("docs/reference/OPEN_DECISIONS.md")
    report = {"board": str(board_path), "decisions_file": str(decisions_path), "box": source_box}
    try:
        board_text = board_path.read_text(encoding="utf-8")
    except OSError as exc:
        report["board_error"] = f"cannot read {board_path}: {exc.strerror or exc}"
        board_text = None
    if board_text is not None:
        report.update(import_board(store, board_text, source_box=source_box))
    try:
        decisions_text = decisions_path.read_text(encoding="utf-8")
    except OSError as exc:
        report["decisions_error"] = f"cannot read {decisions_path}: {exc.strerror or exc}"
        decisions_text = None
    if decisions_text is not None:
        report.update(import_decisions(store, decisions_text))
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--db", default=None, help="database path (default $MU_COORD_DB, else the main checkout's)")
    parser.add_argument("--board", default=None,
                        help="board to import (default the main checkout's AGENT_CONVERSATION.md)")
    parser.add_argument("--decisions", default=None,
                        help="decision file to import (default the main checkout's docs/reference/OPEN_DECISIONS.md)")
    parser.add_argument("--box", choices=("pc1", "pc2"), default="pc1",
                        help="the box whose board this is, for labels that do not name their box (default pc1)")
    parser.add_argument("--json", action="store_true", help="print the import report as JSON")
    args = parser.parse_args(argv)
    db_path = schema.resolve_db_path(args.db)
    # Until the cutover, creating the LIVE database must be a deliberate act (audit-c1 M-2645): its existence alone
    # switches `agent_board_post.py`'s dual-write bridge on for every session on PC-1, so a bare `migrate_board` on a
    # box with no database would flip the board into bridged mode as a side effect of a dry run against the wrong file.
    if args.db is None and not db_path.is_file():
        print(f"migrate_board: no database at {db_path}; pass --db to choose the file this import creates "
              f"(the live one is created by the daemon at cutover)", file=sys.stderr)
        return 1
    with CoordStore(db_path) as store:
        report = migrate(store, board_path=args.board, decisions_path=args.decisions, source_box=args.box)
    report["db_path"] = str(db_path)
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0
    print(f"db: {db_path}")
    print(f"board: {report['board']}")
    if "board_error" in report:
        print(f"  {report['board_error']}", file=sys.stderr)
    else:
        messages = report.get("messages", {})
        print(f"  messages imported {messages.get('imported', 0)}, already present {messages.get('skipped', 0)}"
              f" (highest M-{messages.get('highest', 0):04d})")
        if messages.get("duplicates"):
            kept = messages.get("duplicate_artifacts") or {}
            named = ", ".join(f"M-{n:04d} -> {kept[n]}" if n in kept else f"M-{n:04d}"
                              for n in messages["duplicates"])
            print(f"  warning: the board used {len(messages['duplicates'])} number(s) twice; the first message of"
                  f" each stood and the second was kept as an artifact ({named})", file=sys.stderr)
        print(f"  sessions imported {report.get('sessions', {}).get('imported', 0)}")
    print(f"decisions: {report['decisions_file']}")
    if "decisions_error" in report:
        print(f"  {report['decisions_error']}", file=sys.stderr)
    else:
        decisions = report.get("decisions", {})
        print(f"  decisions imported {decisions.get('imported', 0)}, already present {decisions.get('skipped', 0)};"
              f" next decision id {decisions.get('next_decision_id')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
