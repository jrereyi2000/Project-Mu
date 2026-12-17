"""Tests for `tools/mu_coord/reconcile.py` and `python3 -m tools.mu_coord reconcile` (T-09).

Safe cleanup scope: only pending deliveries addressed to a signed-off session are acknowledged. Active/paused
sessions and `jr`'s inbox keep every unread message, messages are never deleted, and DLQ rows stay as warnings.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from tools.mu_coord import CoordStore
from tools.mu_coord.reconcile import delivery_report, reconcile_deliveries

REPO_ROOT = Path(__file__).resolve().parents[1]
MODEL = "deepseek-v4.1-flash"


def _seed(tmp_path):
    db = tmp_path / "coord.db"
    store = CoordStore(db)
    store.register_session("alpha", MODEL, "deepseek", "builder", "pc1")
    store.register_session("beta", MODEL, "deepseek", "builder", "pc1")
    store.post_message("alpha", MODEL, "NOTICE", "unread for beta 1", to_labels=["beta"])
    store.post_message("alpha", MODEL, "NOTICE", "unread for beta 2", to_labels=["beta"])
    store.post_message("alpha", MODEL, "NOTICE", "unread for alpha", to_labels=["alpha"])
    store.post_message("alpha", MODEL, "NOTICE", "for JR", to_labels=["jr"])
    store.sign_off("beta", summary="done", post_message=False)
    store.post_message("alpha", MODEL, "NOTICE", "to signed-off beta", to_labels=["beta"])
    store.post_message("alpha", MODEL, "NOTICE", "to ghost", to_labels=["ghost"])
    return db, store


def test_report_is_read_only_and_classifies_pending_and_dlq(tmp_path):
    db, store = _seed(tmp_path)
    try:
        before_events = store.conn.execute("SELECT COUNT(*) FROM events WHERE event_type = 'msg.ack'").fetchone()[0]
        report = delivery_report(db)
        assert report["messages"] == 6
        assert report["deliveries"] == {"total": 6, "pending": 4, "acked": 0, "dlq": 2}
        pending = report["pending"]
        assert pending["total"] == 4
        assert pending["active_sessions"] == 1
        assert pending["paused_sessions"] == 0
        assert pending["signed_off_sessions"] == 2
        assert pending["jr"] == 1
        assert pending["unknown_labels"] == 0
        assert pending["safe_to_ack"] == {"deliveries": 2, "labels": 1}
        assert report["dlq"] == {
            "total": 2,
            "by_reason": {"recipient_signed_off": 1, "unknown_label": 1},
        }
        # No writes: all pending rows, messages and ack events are untouched.
        assert store.conn.execute(
            "SELECT COUNT(*) FROM deliveries WHERE status = 'pending'").fetchone()[0] == 4
        assert store.conn.execute(
            "SELECT COUNT(*) FROM events WHERE event_type = 'msg.ack'").fetchone()[0] == before_events
    finally:
        store.close()

    result = reconcile_deliveries(db, apply=False)
    assert result["applied"] is False and result["action"] is None
    assert result["pending"]["signed_off_sessions"] == 2


def test_apply_acks_only_signed_off_pending_and_keeps_active_jr_and_dlq(tmp_path):
    db, store = _seed(tmp_path)
    try:
        messages_before = store.conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
        result = reconcile_deliveries(db, apply=True)
        assert result["action"]["acked_deliveries"] == 2
        assert result["action"]["acked_labels"] == 1
        assert result["action"]["labels"] == [{"label": "beta", "deliveries": 2}]
        # Post-action counts: only the two dead-session rows moved to acked.
        assert result["deliveries"] == {"total": 6, "pending": 2, "acked": 2, "dlq": 2}
        assert result["pending"]["active_sessions"] == 1
        assert result["pending"]["jr"] == 1
        assert result["pending"]["signed_off_sessions"] == 0
        assert result["dlq"]["by_reason"] == {"recipient_signed_off": 1, "unknown_label": 1}
        assert store.conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == messages_before
        # Unread messages for active alpha and for JR are still pending; DLQ rows remain warnings.
        alpha_pending = [entry for entry in store.get_inbox("alpha")
                         if entry["delivery"]["status"] == "pending"]
        assert len(alpha_pending) == 1
        assert len(store.get_inbox("jr")) == 1
        assert store.get_inbox("beta") == []
        assert store.conn.execute(
            "SELECT COUNT(*) FROM deliveries WHERE status = 'dlq'").fetchone()[0] == 2
        ack_events = store.conn.execute(
            "SELECT entity_id, payload_json FROM events WHERE event_type = 'msg.ack'").fetchall()
        assert len(ack_events) == 1
        assert ack_events[0]["entity_id"] == "beta"
        payload = json.loads(ack_events[0]["payload_json"])
        assert payload == {"acked": 2, "first": "M-0001", "last": "M-0002", "reconcile": "signed_off"}
    finally:
        store.close()

    # A second apply is idempotent.
    again = reconcile_deliveries(db, apply=True)
    assert again["action"]["acked_deliveries"] == 0
    assert again["pending"]["active_sessions"] == 1
    assert again["pending"]["jr"] == 1


def test_apply_keeps_reopened_label_and_paused_pending(tmp_path):
    """audit-c5 M-5387 L1: a sign-off then reopen is the current incarnation, and a paused session is not dead."""
    db = tmp_path / "coord.db"
    store = CoordStore(db)
    try:
        store.register_session("gamma", MODEL, "deepseek", "builder", "pc1")
        store.register_session("delta", MODEL, "deepseek", "builder", "pc1")
        store.register_session("epsilon", MODEL, "deepseek", "builder", "pc1")
        store.post_message("gamma", MODEL, "NOTICE", "unread for gamma", to_labels=["gamma"])
        store.post_message("gamma", MODEL, "NOTICE", "unread for delta", to_labels=["delta"])
        store.post_message("gamma", MODEL, "NOTICE", "unread for epsilon", to_labels=["epsilon"])
        store.sign_off("gamma", summary="done", post_message=False)
        store.register_session("gamma", MODEL, "deepseek", "builder", "pc1", allow_reopen=True)
        store.heartbeat("delta", status="paused")
        store.sign_off("epsilon", summary="done", post_message=False)

        result = reconcile_deliveries(db, apply=True)
        assert result["action"]["labels"] == [{"label": "epsilon", "deliveries": 1}]
        assert result["pending"]["paused_sessions"] == 1
        for label in ("gamma", "delta"):
            pending = [entry for entry in store.get_inbox(label)
                       if entry["delivery"]["status"] == "pending"]
            assert len(pending) == 1, f"{label} kept its pending delivery"
        assert store.conn.execute(
            "SELECT COUNT(*) FROM deliveries WHERE recipient_label = 'epsilon' AND status = 'acked'"
        ).fetchone()[0] == 1

        # A message posted to a signed-off label after --apply still lands in the DLQ.
        posted = store.post_message("gamma", MODEL, "NOTICE", "late for epsilon", to_labels=["epsilon"])
        assert [(item["status"], item["reason"]) for item in posted["deliveries"]] == [
            ("dlq", "recipient_signed_off")
        ]
    finally:
        store.close()


def test_reconcile_cli_reports_read_only_then_applies_with_json(tmp_path):
    db, store = _seed(tmp_path)
    store.close()
    env = {
        key: value for key, value in os.environ.items()
        if not key.startswith("MU_COORD_") and key not in ("MU_BOX", "MU_PILOT_MACHINE")
    }
    dry = subprocess.run(
        [sys.executable, "-m", "tools.mu_coord", "reconcile", "--db", str(db), "--json"],
        cwd=str(REPO_ROOT), env=env, capture_output=True, text=True, timeout=120,
    )
    assert dry.returncode == 0, dry.stderr
    report = json.loads(dry.stdout)
    assert report["applied"] is False
    assert report["pending"]["safe_to_ack"] == {"deliveries": 2, "labels": 1}
    assert report["deliveries"]["pending"] == 4

    applied = subprocess.run(
        [sys.executable, "-m", "tools.mu_coord", "reconcile", "--db", str(db), "--apply", "--json"],
        cwd=str(REPO_ROOT), env=env, capture_output=True, text=True, timeout=120,
    )
    assert applied.returncode == 0, applied.stderr
    after = json.loads(applied.stdout)
    assert after["applied"] is True
    assert after["action"]["acked_deliveries"] == 2
    assert after["deliveries"] == {"total": 6, "pending": 2, "acked": 2, "dlq": 2}


def test_reconcile_missing_database_does_not_create_one(tmp_path):
    missing = tmp_path / "absent.db"
    result = subprocess.run(
        [sys.executable, "-m", "tools.mu_coord", "reconcile", "--db", str(missing), "--json"],
        cwd=str(REPO_ROOT), capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 1
    assert "does not exist" in result.stderr
    assert not missing.exists()
