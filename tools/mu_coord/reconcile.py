"""Read-only reconciliation report and safe cleanup for `mu_coord` delivery backlog (T-09).

The delivery table keeps a row per `(message_id, recipient_label)`:

- `pending` — unread for an active/paused session (or for `jr`), or left behind by a session that later signed off;
- `acked` — the recipient read it (or T-09 reconciliation retired a dead-session pending row);
- `dlq` — addressed to an unknown, paused or signed-off label; the reason is recorded and the message itself stays.

The safe cleanup rule is deliberately narrow: only `pending` deliveries whose recipient session is currently
`signed_off` are acknowledged. Active and paused sessions keep every unread message, `jr`/`human` rows are never
touched, messages are never deleted, and DLQ rows are reported read-only (their reasons are historical warnings, not
something to silently erase). The default is a read-only report; `--apply` (or `apply=True`) performs the acks in one
store transaction through `CoordStore.ack_signed_off_pending`.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from urllib.parse import quote

from tools.mu_coord.schema import resolve_db_path, to_iso
from tools.mu_coord.store import HUMAN_TOKENS, CoordError, CoordStore


def _readonly_connect(db_path):
    path = Path(db_path)
    if not path.is_file():
        raise CoordError(f"coordination database {path} does not exist; nothing to reconcile")
    uri = f"file:{quote(str(path.resolve()), safe='/:')}?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True)
        conn.row_factory = sqlite3.Row
    except sqlite3.Error as exc:
        raise CoordError(f"cannot open coordination database {path}: {exc}")
    try:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    except sqlite3.Error as exc:
        conn.close()
        raise CoordError(f"cannot read coordination database {path}: {exc}")
    required = {"sessions", "messages", "deliveries"}
    if not required.issubset(tables):
        conn.close()
        raise CoordError(f"{path} is not a mu_coord database (missing {sorted(required - tables)})")
    return conn


def delivery_report(db_path):
    """A read-only snapshot of delivery backlog: counts by status and safe-to-ack split, plus DLQ reasons."""
    path = Path(db_path)
    conn = _readonly_connect(path)
    try:
        messages = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
        statuses = {row["status"]: int(row["count"]) for row in conn.execute(
            "SELECT status, COUNT(*) AS count FROM deliveries GROUP BY status")}
        pending_rows = conn.execute(
            "SELECT d.recipient_label AS label, s.status AS session_status, COUNT(*) AS count"
            " FROM deliveries d LEFT JOIN sessions s ON s.label = d.recipient_label"
            " WHERE d.status = 'pending' GROUP BY d.recipient_label, s.status"
        ).fetchall()
        buckets = {
            "active_sessions": 0,
            "paused_sessions": 0,
            "signed_off_sessions": 0,
            "jr": 0,
            "unknown_labels": 0,
        }
        labels = {name: set() for name in buckets}
        for row in pending_rows:
            label = row["label"]
            session_status = row["session_status"]
            amount = int(row["count"])
            if str(label or "").strip().casefold() in HUMAN_TOKENS:
                bucket = "jr"
            elif session_status == "active":
                bucket = "active_sessions"
            elif session_status == "paused":
                bucket = "paused_sessions"
            elif session_status == "signed_off":
                bucket = "signed_off_sessions"
            else:
                bucket = "unknown_labels"
            buckets[bucket] += amount
            if label is not None:
                labels[bucket].add(label)
        dlq = {row["reason"] or "unknown": int(row["count"]) for row in conn.execute(
            "SELECT reason, COUNT(*) AS count FROM deliveries WHERE status = 'dlq' GROUP BY reason ORDER BY reason")}
    finally:
        conn.close()
    pending_total = sum(buckets.values())
    return {
        "db_path": str(path),
        "generated_at": to_iso(),
        "messages": int(messages),
        "deliveries": {
            "total": sum(statuses.values()),
            "pending": int(statuses.get("pending", 0)),
            "acked": int(statuses.get("acked", 0)),
            "dlq": int(statuses.get("dlq", 0)),
        },
        "pending": {
            "total": pending_total,
            **buckets,
            "labels": {name: len(found) for name, found in labels.items()},
            "safe_to_ack": {
                "deliveries": buckets["signed_off_sessions"],
                "labels": len(labels["signed_off_sessions"]),
            },
        },
        "dlq": {
            "total": sum(dlq.values()),
            "by_reason": dlq,
        },
    }


def reconcile_deliveries(db_path=None, *, apply=False):
    """Report the backlog; with `apply=True`, ack pending deliveries to signed-off sessions only."""
    resolved = resolve_db_path(db_path)
    before = delivery_report(resolved)
    result = {
        "db_path": str(resolved),
        "generated_at": before["generated_at"],
        "applied": apply,
        "before": before,
        "action": None,
        "after": None,
    }
    if apply:
        if not Path(resolved).is_file():
            raise CoordError(f"coordination database {resolved} does not exist; nothing to reconcile")
        with CoordStore(resolved) as store:
            action = store.ack_signed_off_pending()
        after = delivery_report(resolved)
        result["action"] = {
            "acked_deliveries": action["deliveries"],
            "acked_labels": len(action["labels"]),
            "labels": action["labels"],
        }
        # Top-level counts after the ack make the CLI's summary and tests read the post-action state directly.
        result.update({key: after[key] for key in ("messages", "deliveries", "pending", "dlq")})
    else:
        result.update({key: before[key] for key in ("messages", "deliveries", "pending", "dlq")})
    return result
