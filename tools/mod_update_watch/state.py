"""State/telemetry store: baseline build, fingerprints, tick/event history, rollback record.

State defaults to ``data/mod_update_watch/state.json`` (override ``MU_MOD_UPDATE_WATCH_STATE``).
Writes are atomic (temp file + ``os.replace``) and a dry-run write is a no-op. The baseline only
moves through an explicit ``init`` or ``accept-baseline`` call, never automatically on a tick.
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path

from tools.mod_update_watch import PROJECT, SCHEMA_VERSION, state_path as default_state_path, utc_now

HISTORY_LIMIT = 200


def empty_state():
    return {
        "schema": SCHEMA_VERSION,
        "project": PROJECT,
        "baseline": None,
        "web_updates": None,
        "pending_update": None,
        "last_tick": None,
        "last_live_run": None,
        "last_rebuild": None,
        "last_swap": None,
        "history": [],
    }


def load_state(path=None, *, required=False):
    path = path or default_state_path()
    p = Path(path)
    if not p.exists():
        if required:
            raise FileNotFoundError(path)
        return empty_state()
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"unreadable watcher state {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"watcher state {path} is not a JSON object")
    state = empty_state()
    state.update(data)
    if not isinstance(state.get("history"), list):
        state["history"] = []
    return state


def save_state(path, state, *, dry_run=False):
    """Atomically write state; dry-run leaves the filesystem untouched."""
    if dry_run:
        return {"path": str(path), "written": False, "dry_run": True}
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(state, indent=2, sort_keys=False) + "\n", encoding="utf-8")
    os.replace(tmp, p)
    return {"path": str(p), "written": True, "dry_run": False}


def record_event(state, event, *, detail=None, at=None):
    entry = {"at": at or utc_now(), "event": event}
    if detail is not None:
        entry["detail"] = detail
    state.setdefault("history", []).append(entry)
    if len(state["history"]) > HISTORY_LIMIT:
        state["history"] = state["history"][-HISTORY_LIMIT:]
    return entry


def init_baseline(state, baseline, *, event="baseline.initialized", source_note=None, at=None):
    """Set the baseline and keep the previous one in history."""
    previous = copy.deepcopy(state.get("baseline"))
    baseline = copy.deepcopy(baseline)
    baseline.setdefault("recorded_at", at or utc_now())
    state["baseline"] = baseline
    record_event(state, event, detail={
        "game_build": baseline.get("game_build"),
        "cache_build": baseline.get("cache_build"),
        "fingerprint": baseline.get("fingerprint"),
        "source": baseline.get("source"),
        "previous_game_build": (previous or {}).get("game_build"),
        "previous_fingerprint": (previous or {}).get("fingerprint"),
        "note": source_note,
    }, at=at)
    return state


def has_usable_baseline(baseline):
    return bool(baseline) and baseline.get("game_build") is not None


def note_tick(state, result, *, at=None):
    """Store the latest tick summary and append a history entry when the status changes."""
    at = at or utc_now()
    cls = result.get("classification") or {}
    event = result.get("status") or cls.get("status")
    last = state.get("last_tick") or {}
    state["last_tick"] = {
        "at": at,
        "status": event,
        "classification": cls.get("status"),
        "reasons": cls.get("reasons") or [],
        "hints": cls.get("hints") or [],
        "pc_busy": result.get("pc_busy"),
        "deferred": bool(result.get("deferred")),
        "game_build": cls.get("game_build"),
    }
    if last.get("status") != event or last.get("classification") != cls.get("status"):
        record_event(state, "tick." + str(event), detail={
            "classification": cls.get("status"),
            "game_build": cls.get("game_build"),
            "hints": cls.get("hints") or [],
        }, at=at)
    return state
