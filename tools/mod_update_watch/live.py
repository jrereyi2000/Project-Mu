"""Thin live runner for the Madden mod-update watcher (HANDOFF M-6260, JR 2026-12-18).

One daily run performs:

1. **Q1** fetch + parse EA's official Madden 27 news page for the newest Title Update entry;
   compare it with the stored web baseline. No new post (or a fetch/parse failure) means no
   probe, no launch, no rebuild. A new post (or an unresolved pending update being retried) is an
   update candidate.
2. Only for a candidate: fail-closed PC-free check (coord DB/leases + process list) -> claim a
   short ``pc:pc1`` ``harness`` lease -> ``MmcHarness info`` -> classify against the authoritative
   baseline. The post alone is never proof: if the game build is unchanged, record the post as
   pending and retry on the next daily run.
3. **Q2** on a confirmed update, compose and automatically post the board QUESTION + ntfy notice
   (no manual ``--post`` in the live runner).
4. **Q3** when the PC is free and SDK/cache state is current, automatically run the planned
   rebuild commands (``tools.mod_builder build/check``) with injectable command runner and record
   rebuild receipts/blockers. Pack swap/apply and baseline acceptance stay gated/report-only.
   When ``WRITER_BLOCKED``/cache-stale, post a board QUESTION asking JR for the vanilla EA Desktop
   launch + MMC Update Profile SDK click; never launch the game.
5. Release the lease, write state/telemetry and the report; never touch saves or PostgreSQL.

Dry-run is the CLI default; every external side effect (fetch, process list, harness receipt,
lease claim/release, board/ntfy poster, rebuild command runner) is injectable for offline tests.
"""
from __future__ import annotations

import copy
import json
import shlex
import subprocess
from pathlib import Path

from tools.mod_update_watch import (
    DEFAULT_BUILDS_DIR, DEFAULT_CONFIG_PATH, DEFAULT_COORD_DB, DEFAULT_EDITOR_DIR, DEFAULT_EA_LOG_DIR,
    DEFAULT_GAME_DIR, DEFAULT_KNOWN_BUILDS, DEFAULT_MANAGER_DIR, DEFAULT_STATE_PATH, MODEL_ID,
    PROJECT, ROOT, SCHEMA_VERSION, WATCHER_LABEL, utc_now,
)
from tools.mod_update_watch import coord, notify, signals as sig, state as st, tick
from tools.mod_update_watch import web_updates as web

LEASE_RESOURCE = "pc:pc1"
LEASE_KIND = "harness"
LEASE_PURPOSE = "mod-update-watch MmcHarness info / rebuild"


# ------------------------------------------------------------------------------------ default hooks
def default_lease_claim(*, coord_db, label=WATCHER_LABEL, box="pc1", resource=LEASE_RESOURCE,
                        kind=LEASE_KIND, purpose=LEASE_PURPOSE, ttl=600):
    """Claim the short PC/harness lease through the coordination plane; returns ``{ok, ...}``."""
    if not coord_db or not Path(coord_db).is_file():
        return {"ok": False, "error": f"coord db not found: {coord_db}"}
    try:
        from tools.mu_coord.client import CoordClient
        from tools.mu_coord.store import NotFoundError
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"coordination client unavailable: {exc}"}
    try:
        with CoordClient(db_path=coord_db, create=False) as client:
            try:
                lease = client.claim_lease(resource, label, box, purpose, ttl_seconds=int(ttl),
                                           lease_kind=kind)
            except NotFoundError:
                client.register_session(label, MODEL_ID, "deepseek", "researcher", box,
                                        harness="mod-update-watch")
                lease = client.claim_lease(resource, label, box, purpose, ttl_seconds=int(ttl),
                                           lease_kind=kind)
            return {"ok": True, "lease": lease}
    except Exception as exc:  # noqa: BLE001 - a refused/unreadable plane is fail-closed
        return {"ok": False, "error": str(exc)}


def default_lease_release(*, coord_db, label=WATCHER_LABEL, box="pc1", resource=LEASE_RESOURCE,
                          reason="mod-update-watch done"):
    if not coord_db or not Path(coord_db).is_file():
        return {"ok": False, "error": f"coord db not found: {coord_db}"}
    try:
        from tools.mu_coord.client import CoordClient
        with CoordClient(db_path=coord_db, create=False) as client:
            result = client.release_lease(resource, label, caller_box=box, reason=reason)
            return {"ok": True, "release": result}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}


def default_command_runner(argv, *, cwd=ROOT, timeout=1800):
    """Run one planned rebuild command; returns a JSON-safe receipt dict."""
    proc = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    return {"returncode": proc.returncode, "ok": proc.returncode == 0,
            "stdout": proc.stdout or "", "stderr": proc.stderr or ""}


def _norm_harness_runner(harness_runner):
    if harness_runner is not None:
        return harness_runner
    return lambda: tick._probe_harness()


def _claim_ok(res):
    if not isinstance(res, dict):
        return False, "lease claim returned no result"
    if res.get("error") or res.get("ok") is False:
        return False, str(res.get("error") or "lease claim refused")
    return True, None


def _release_ok(res):
    return isinstance(res, dict) and not res.get("error") and res.get("ok") is not False


# ------------------------------------------------------------------------------------ web state
def _web_check_summary(check, decision):
    newest = (check or {}).get("newest")
    out = {
        "ok": bool((check or {}).get("ok")),
        "available": bool((check or {}).get("available")),
        "url": (check or {}).get("url"),
        "checked_at": (check or {}).get("checked_at"),
        "entry_count": (check or {}).get("entry_count", 0),
        "newest": copy.deepcopy(newest),
        "error": (check or {}).get("error"),
        "web_status": (decision or {}).get("web_status"),
        "candidate": bool((decision or {}).get("candidate")),
        "new_post": bool((decision or {}).get("new_post")),
    }
    if (decision or {}).get("previous_baseline"):
        out["previous_baseline"] = copy.deepcopy(decision["previous_baseline"])
    return out


def _update_web_state(state_doc, check, decision, *, now):
    web_doc = state_doc.get("web_updates")
    if not isinstance(web_doc, dict):
        web_doc = {}
    web_doc["url"] = (check or {}).get("url") or web_doc.get("url") or web.DEFAULT_NEWS_URL
    web_doc["last_checked_at"] = now
    web_doc["last_status"] = (decision or {}).get("web_status")
    web_doc["last_error"] = (check or {}).get("error")
    web_doc["entry_count"] = (check or {}).get("entry_count", 0)
    if (check or {}).get("ok") and (check or {}).get("newest"):
        entry = copy.deepcopy(check["newest"])
        if not web_doc.get("baseline"):
            web_doc["baseline"] = entry
            web_doc["baseline_initialized_at"] = now
        else:
            web_doc["baseline"] = entry
        web_doc["latest_posted"] = entry
        seen = web_doc.get("seen") if isinstance(web_doc.get("seen"), list) else []
        fp = entry.get("fingerprint")
        if fp and not any(isinstance(s, dict) and s.get("fingerprint") == fp for s in seen):
            seen.append({
                "fingerprint": fp, "title": entry.get("title"), "date": entry.get("date"),
                "url": entry.get("url"), "first_seen_at": now,
            })
        web_doc["seen"] = seen[-50:]
    state_doc["web_updates"] = web_doc
    return web_doc


def _new_pending(entry, *, now):
    return {
        "web_update": copy.deepcopy(entry),
        "first_seen_at": now,
        "last_seen_at": now,
        "status": web.WEB_STATUS_UPDATE_POSTED,
        "attempts": 0,
        "last_attempt_at": None,
        "last_result": None,
        "confirmed_build": None,
        "handled_for_build": None,
    }


def _pending_summary(pending):
    if not isinstance(pending, dict):
        return None
    return {
        "status": pending.get("status"),
        "attempts": pending.get("attempts", 0),
        "last_attempt_at": pending.get("last_attempt_at"),
        "last_result": pending.get("last_result"),
        "confirmed_build": pending.get("confirmed_build"),
        "handled_for_build": pending.get("handled_for_build"),
        "web_update": copy.deepcopy(pending.get("web_update")),
    }


def _persist_and_finish(state_doc, result, *, state_path, report_path, dry_run, pending, at):
    if not dry_run:
        if pending is not None:
            state_doc["pending_update"] = pending
        state_doc["last_live_run"] = {
            "at": at,
            "status": result.get("status"),
            "web_status": result.get("web_status"),
            "dry_run": False,
            "self_label": result.get("self_label"),
            "news_url": result.get("news_url"),
            "auto_rebuild": {
                k: (v if k in ("completed", "blocked", "skipped", "skipped_reason", "enabled")
                    else None)
                for k, v in (result.get("auto_rebuild") or {}).items()
            } if result.get("auto_rebuild") else None,
            "lease": result.get("lease"),
            "pc_busy": result.get("pc_busy"),
        }
        saved = st.save_state(state_path, state_doc, dry_run=False)
        result["state_written"] = bool(saved.get("written"))
        result["state_path"] = saved.get("path")
        if report_path and result.get("report") is not None:
            rp = Path(report_path)
            rp.parent.mkdir(parents=True, exist_ok=True)
            rp.write_text(json.dumps(result["report"], indent=2) + "\n", encoding="utf-8")
            result["report_path"] = str(rp)
    else:
        result["state_written"] = False
        result["state_write_skipped"] = "dry_run"
    result["pending_update"] = _pending_summary(pending)
    return result


# ------------------------------------------------------------------------------------ rebuild
def _runner_result(res):
    ok = None
    rc = None
    stdout = ""
    stderr = ""
    if isinstance(res, dict):
        rc = res.get("returncode", res.get("rc"))
        ok = res.get("ok")
        stdout = res.get("stdout") or ""
        stderr = res.get("stderr") or ""
        if ok is None and rc is not None:
            ok = rc == 0
    elif isinstance(res, bool):
        ok = res
        rc = 0 if res else 1
    elif isinstance(res, int):
        rc = res
        ok = res == 0
    elif res is None:
        ok = True
    else:
        ok = True
        stdout = str(res)
    if ok is None:
        ok = False
    return bool(ok), rc, str(stdout)[-2000:], str(stderr)[-2000:]


def _sdk_cache_current(classification, signals_doc):
    status = (classification or {}).get("status")
    if status not in (sig.STATUS_UPDATE_CONFIRMED, sig.STATUS_LAYOUT_CHANGED):
        return False, f"classification {status} is not a confirmed update ready for rebuild"
    harness = (signals_doc or {}).get("harness_info") or {}
    if harness.get("ebx_readable") is not True:
        return False, "ebx_readable is not true (SDK/cache or MMC update needed)"
    game_build = harness.get("game_build")
    cache_build = harness.get("cache_build")
    if game_build is not None and cache_build is not None and cache_build != game_build:
        return False, f"cache_build {cache_build} != game_build {game_build} (MMC cache stale)"
    return True, None


def run_auto_rebuild(report, *, classification, signals_doc, command_runner=None, now=None,
                     pc_busy_recheck=None, dry_run=False):
    """Run the planned rebuild build/check commands when PC-free + SDK/cache current.

    Returns a JSON-safe result with receipts and blockers; never applies a swap or baseline.
    """
    at = now or utc_now()
    runner = command_runner or default_command_runner
    rebuilds = ((report or {}).get("rebuild_plan") or {}).get("rebuilds") or []
    out = {
        "enabled": True,
        "run_at": at,
        "dry_run": bool(dry_run),
        "planned_mods": [r.get("mod") or r.get("old_mod") for r in rebuilds],
        "attempted": [],
        "completed": [],
        "receipts": [],
        "blocked": [],
        "skipped": [],
        "gated": ["swap_apply", "accept_baseline"],
    }
    current, why = _sdk_cache_current(classification, signals_doc)
    if not current:
        out["blocked"].append({"reason": why})
        out["skipped_reason"] = why
        return out
    if pc_busy_recheck is not None and pc_busy_recheck.get("busy"):
        out["blocked"].append({
            "reason": "PC busy (fail closed)",
            "defer_reasons": pc_busy_recheck.get("reasons") or [],
        })
        out["skipped_reason"] = "pc_busy"
        return out
    if not rebuilds:
        out["skipped"].append({"reason": "no rebuild entries planned"})
        return out
    if dry_run:
        would_run = [{"mod": r.get("mod") or r.get("old_mod"), "commands": list(r.get("commands") or [])}
                     for r in rebuilds if not r.get("blocked") and r.get("commands")]
        out["would_run"] = would_run
        out["skipped"].append({"reason": "dry_run"})
        out["dry_run"] = True
        return out
    for entry in rebuilds:
        mod = entry.get("mod") or entry.get("old_mod")
        owner = entry.get("owner") or ("mu" if str(mod or "").startswith("Mu_") else "third_party")
        if entry.get("blocked"):
            out["skipped"].append({"mod": mod, "reason": "blocked", "detail": entry.get("blocked")})
            out["blocked"].append({"mod": mod, "reason": f"plan blocked: {entry.get('blocked')}"})
            continue
        commands = [c for c in (entry.get("commands") or []) if c]
        if not commands:
            out["skipped"].append({"mod": mod, "reason": "no rebuild commands (blocked/empty plan)"})
            continue
        out["attempted"].append(mod)
        entry_receipts = []
        failed = False
        for command in commands:
            try:
                argv = shlex.split(command) if isinstance(command, str) else [str(x) for x in command]
            except ValueError as exc:
                out["blocked"].append({"mod": mod, "command": command, "reason": f"bad command: {exc}"})
                failed = True
                break
            receipt = {
                "at": at, "mod": mod, "owner": owner, "new_slug": entry.get("new_slug"),
                "new_mod": entry.get("new_mod"), "command": command if isinstance(command, str) else " ".join(argv),
                "argv": argv, "ok": False, "returncode": None, "stdout": "", "stderr": "",
            }
            try:
                res = runner(argv)
                ok, rc, stdout, stderr = _runner_result(res)
                receipt.update(ok=ok, returncode=rc, stdout=stdout, stderr=stderr)
            except Exception as exc:  # noqa: BLE001 - a failed command is a recorded blocker, never a crash
                receipt.update(ok=False, error=str(exc), stderr=str(exc))
            out["receipts"].append(receipt)
            entry_receipts.append(receipt)
            if not receipt["ok"]:
                failed = True
                out["blocked"].append({
                    "mod": mod, "command": receipt["command"],
                    "reason": receipt.get("error") or f"returncode {receipt.get('returncode')}",
                })
                break
        if not failed:
            out["completed"].append({
                "mod": mod, "owner": owner, "new_slug": entry.get("new_slug"),
                "new_mod": entry.get("new_mod"), "receipts": entry_receipts,
            })
    return out


# ------------------------------------------------------------------------------------ main runner
def run_live(
    *,
    news_url=web.DEFAULT_NEWS_URL,
    fetcher=None,
    fetch_timeout=30,
    dry_run=True,
    post=True,
    auto_rebuild=True,
    state_path=DEFAULT_STATE_PATH,
    report_path=None,
    game_dir=DEFAULT_GAME_DIR,
    ea_log_dir=DEFAULT_EA_LOG_DIR,
    manager_dir=DEFAULT_MANAGER_DIR,
    editor_dir=DEFAULT_EDITOR_DIR,
    config_path=DEFAULT_CONFIG_PATH,
    mods_dir=None,
    builds_dir=DEFAULT_BUILDS_DIR,
    listing=None,
    expected_collectors=None,
    known_builds_path=DEFAULT_KNOWN_BUILDS,
    packs_filter=None,
    coord_db=DEFAULT_COORD_DB,
    coord_snapshot=None,
    box="pc1",
    self_label=WATCHER_LABEL,
    lease_ttl=600,
    processes=None,
    process_collector=None,
    harness_info=None,
    harness_runner=None,
    lease_claim=None,
    lease_release=None,
    poster=None,
    board_runner=None,
    notify_runner=None,
    ntfy_runner=None,
    command_runner=None,
    state=None,
    now=None,
    force=False,
):
    """Run one daily live watcher pass. Dry-run by default; returns a JSON-safe result."""
    at = now or utc_now()
    state_doc = state if state is not None else st.load_state(state_path)
    baseline = state_doc.get("baseline")
    board_poster = poster or board_runner or notify_runner

    # 1) Daily web update check (Q1).
    check = web.fetch_news_updates(news_url, fetcher=fetcher, timeout=fetch_timeout, now=at)
    decision = web.evaluate_web_update(state_doc, check, now=at)
    result = {
        "schema": SCHEMA_VERSION,
        "project": PROJECT,
        "run_at": at,
        "dry_run": bool(dry_run),
        "self_label": self_label,
        "news_url": news_url,
        "web_status": decision.get("web_status"),
        "web_check": _web_check_summary(check, decision),
        "candidate": bool(decision.get("candidate")),
        "new_post": bool(decision.get("new_post")),
        "status": decision.get("web_status"),
        "action": None,
        "deferred": False,
        "pc_busy": None,
        "lease": None,
        "classification": None,
        "report": None,
        "notification": None,
        "ntfy": None,
        "notification_sent": False,
        "ntfy_sent": False,
        "auto_rebuild": None,
        "rebuild_blockers": [],
        "state_written": False,
        "pending_update": None,
        "next_steps": [],
        "events": [],
    }

    pending = decision.get("pending")
    if decision.get("new_post") and decision.get("new_entry"):
        pending = _new_pending(decision["new_entry"], now=at)
        result["events"].append("web.update_posted")

    lease_claimed = False
    claim_fn = lease_claim or default_lease_claim
    release_fn = lease_release or default_lease_release
    probe_fn = _norm_harness_runner(harness_runner)

    def _release(reason="mod-update-watch run complete"):
        nonlocal lease_claimed
        if not lease_claimed:
            return None
        lease_claimed = False
        try:
            release_res = release_fn(coord_db=coord_db, label=self_label, box=box,
                                     resource=LEASE_RESOURCE, reason=reason)
        except Exception as exc:  # noqa: BLE001 - report the release failure, never crash
            release_res = {"ok": False, "error": str(exc)}
        if isinstance(result.get("lease"), dict):
            result["lease"]["released"] = _release_ok(release_res)
            result["lease"]["release"] = release_res
            result["lease"]["release_ok"] = _release_ok(release_res)
        if _release_ok(release_res):
            result.setdefault("events", []).append("lease.released")
        return release_res

    def _persist(res, *, pend=pending, record_web=True):
        # Release the short PC lease before state/telemetry/report writes.
        _release("mod-update-watch run complete")
        if not dry_run:
            if record_web:
                _update_web_state(state_doc, check, decision, now=at)
            st.record_event(state_doc, "web.check", detail={
                "web_status": decision.get("web_status"),
                "candidate": bool(decision.get("candidate")),
                "new_post": bool(decision.get("new_post")),
                "newest_fingerprint": ((check or {}).get("newest") or {}).get("fingerprint"),
                "newest_title": ((check or {}).get("newest") or {}).get("title"),
                "error": (check or {}).get("error"),
            }, at=at)
            for ev in res.get("events") or []:
                if ev != "web.check":
                    st.record_event(state_doc, ev, detail={
                        "status": res.get("status"),
                        "newest_fingerprint": ((check or {}).get("newest") or {}).get("fingerprint"),
                        "game_build": (res.get("classification") or {}).get("game_build"),
                    }, at=at)
        return _persist_and_finish(
            state_doc, res, state_path=state_path, report_path=report_path, dry_run=dry_run,
            pending=pend, at=at)

    # 1a) Fetch/parse failure fails closed: no probe/launch/rebuild.
    if decision.get("web_status") == web.WEB_STATUS_FAILED:
        result["status"] = "WEB_CHECK_FAILED"
        result["action"] = "EA news Title Update check failed; fail closed (no probe/launch/rebuild)"
        result["next_steps"] = [
            f"news check error: {decision.get('error')}",
            "no MmcHarness probe, post or rebuild was attempted; retry on the next daily run",
        ]
        if pending is not None:
            pending["last_attempt_at"] = at
            pending["last_result"] = "WEB_CHECK_FAILED"
        return _persist(result, pend=pending)

    # 1b) Seed/update web baseline or stop when there is no new post and no pending retry.
    if not decision.get("candidate"):
        if decision.get("web_status") == web.WEB_STATUS_NO_ENTRY:
            result["status"] = "NO_TITLE_UPDATE_FOUND"
            result["action"] = "no Title Update entry found on EA news page; no probe/launch"
        elif decision.get("web_status") == web.WEB_STATUS_BASELINE_INIT:
            result["status"] = "WEB_BASELINE_INITIALIZED"
            result["action"] = "recorded newest Title Update entry as web baseline; no probe/launch"
        else:
            result["status"] = "NO_NEW_UPDATE_POST"
            result["action"] = "no new Title Update posted; no probe/launch"
        result["next_steps"] = ["daily loop; check again tomorrow"]
        return _persist(result, pend=pending)

    if pending is None:
        # Defensive: candidate without pending should still retry the newest posted update.
        newest = decision.get("new_entry") or decision.get("newest") or (check or {}).get("newest")
        pending = _new_pending(newest or {}, now=at)
    pending["last_seen_at"] = at

    # 2) PC-free gate + coord fail-closed before any lease/probe.
    def _collect_procs():
        if process_collector is not None:
            try:
                return process_collector()
            except Exception:  # noqa: BLE001 - unreadable list is unavailable -> fail closed
                return None
        if processes is not None:
            return processes
        try:
            return coord.collect_processes()
        except Exception:  # noqa: BLE001
            return None

    proc_list = _collect_procs()
    busy = coord.check_pc_busy(
        coord_snapshot=coord_snapshot, coord_db=coord_db, processes=proc_list,
        self_label=self_label, now=at, require_processes=True,
    )
    result["pc_busy"] = busy
    if busy.get("busy"):
        result["status"] = "DEFERRED_PC_BUSY"
        result["deferred"] = True
        result["defer_reasons"] = busy.get("reasons") or []
        result["action"] = "update candidate seen, but PC is busy or coord clearance unavailable; deferred"
        result["next_steps"] = [
            "no lease claimed, no probe, no post, no rebuild while busy; retry on next daily check",
        ]
        pending["status"] = "WAITING_PC_FREE"
        pending["last_attempt_at"] = at
        pending["last_result"] = "DEFERRED_PC_BUSY"
        result["events"].append("update.deferred")
        return _persist(result, pend=pending)

    try:
        # 3) Live probe under a short pc:pc1/harness lease (only when no receipt was injected).
        harness_raw = harness_info
        if harness_raw is None and dry_run:
            # Dry-run never claims a coord lease or calls the live harness; inject --info-json
            # to simulate classification/audit/plans offline.
            result["status"] = "UPDATE_POSTED_DRY_RUN"
            result["action"] = ("update candidate detected; dry-run makes no lease claim or "
                                "MmcHarness probe")
            result["next_steps"] = [
                "re-run with --apply on a free PC to confirm with MmcHarness info and auto-rebuild",
                "or pass --info-json <receipt> to simulate classification/plans offline",
            ]
            return _persist(result, pend=pending)
        if harness_raw is None:
            try:
                claim_res = claim_fn(
                    coord_db=coord_db, label=self_label, box=box, resource=LEASE_RESOURCE,
                    kind=LEASE_KIND, purpose=LEASE_PURPOSE, ttl=lease_ttl,
                )
            except Exception as exc:  # noqa: BLE001
                claim_res = {"ok": False, "error": str(exc)}
            ok, why = _claim_ok(claim_res)
            if not ok:
                result["lease"] = {"claimed": False, "resource": LEASE_RESOURCE, "kind": LEASE_KIND,
                                   "error": why}
                result["status"] = "DEFERRED_PC_BUSY"
                result["deferred"] = True
                result["defer_reasons"] = [f"coord lease claim failed (fail closed): {why}"]
                result["action"] = "could not claim short pc:pc1/harness lease; no probe/post/rebuild"
                result["next_steps"] = ["re-check coordination plane/lease on the next daily run"]
                pending["status"] = "WAITING_PC_FREE"
                pending["last_attempt_at"] = at
                pending["last_result"] = "LEASE_CLAIM_FAILED"
                result["events"].append("update.deferred")
                return _persist(result, pend=pending)
            lease_claimed = True
            result["lease"] = {
                "claimed": True, "resource": LEASE_RESOURCE, "kind": LEASE_KIND,
                "ttl": int(lease_ttl), "label": self_label, "box": box,
                "response": claim_res.get("lease") if isinstance(claim_res, dict) else None,
            }
            result["events"].append("lease.claimed")
            try:
                harness_raw = probe_fn()
            except Exception as exc:  # noqa: BLE001
                harness_raw = {"ok": False, "error": f"MmcHarness info failed: {exc}"}

        # 4) Classify authoritatively against baseline.
        signals_doc = sig.collect_local_signals(
            game_dir=game_dir, ea_log_dir=ea_log_dir, manager_dir=manager_dir,
            editor_dir=editor_dir, config_path=config_path, now=at,
        )
        signals_doc = sig.merge_signals(signals_doc, harness_raw)
        classification = sig.classify(signals_doc, baseline)
        if baseline:
            classification.setdefault("old_game_build", baseline.get("game_build"))
        result["classification"] = classification
        pending["attempts"] = int(pending.get("attempts") or 0) + 1
        pending["last_attempt_at"] = at
        pending["confirmed_build"] = classification.get("game_build")
        status = classification.get("status")
        pending["last_result"] = status
        result["events"].append("harness.probed")
        if result["lease"] is not None and isinstance(result["lease"], dict):
            # A receipt injected by a caller was not a lease probe; keep lease None in that case.
            pass

        if status == sig.STATUS_NO_BASELINE:
            result["status"] = "NO_BASELINE"
            result["action"] = "no baseline recorded; cannot treat the post as confirmed — run init"
            result["next_steps"] = [
                "run `python3 -m tools.mod_update_watch init --info-json <info.json>`",
                "no rebuild/post emitted; pending update kept for retry",
            ]
            pending["status"] = "WAITING_BASELINE"
            return _persist(result, pend=pending)

        if status == sig.STATUS_INVALID_RECEIPT:
            result["status"] = "UPDATE_POSTED_INVALID_RECEIPT"
            result["action"] = "MmcHarness info receipt invalid/failed; never treated as proof to rebuild"
            result["next_steps"] = [r for r in classification.get("reasons") or []] + [
                "no post/rebuild emitted; retry with a valid MmcHarness info receipt on the next daily run",
            ]
            pending["status"] = "WAITING_VALID_RECEIPT"
            return _persist(result, pend=pending)

        if status in (sig.STATUS_UNCHANGED, sig.STATUS_TOUCH_ONLY):
            result["status"] = "UPDATE_POSTED_PENDING_PATCH"
            result["action"] = (
                "Title Update posted on EA news, but MmcHarness info shows the game build is still "
                "the baseline; record pending and wait/retry — never rebuild from the post alone"
            )
            result["next_steps"] = [
                "wait for EA Desktop to install the patch, then the next daily run retries MmcHarness info",
                "no audit/post/rebuild emitted until MmcHarness info confirms a changed build",
            ]
            pending["status"] = "PENDING_GAME_PATCH"
            result["events"].append("update.pending_patch")
            return _persist(result, pend=pending)

        if status in (sig.STATUS_WRITER_BLOCKED, sig.STATUS_CACHE_STALE):
            preview = notify.compose_sdk_blocked_message(
                classification, baseline=baseline, posted_update=pending.get("web_update"))
            result["notification"] = preview["message"]
            result["ntfy"] = preview["ntfy"]
            result["status"] = ("UPDATE_CONFIRMED_WRITER_BLOCKED"
                                if status == sig.STATUS_WRITER_BLOCKED
                                else "UPDATE_CONFIRMED_CACHE_STALE")
            result["action"] = (
                "SDK/cache not current (WRITER_BLOCKED/CACHE_STALE); board QUESTION for JR, no rebuild, "
                "no game launch"
            )
            result["next_steps"] = [
                "JR: launch Madden 27 once vanilla through EA Desktop, open MMC Update Profile SDK and click Next",
                "watcher re-checks MmcHarness info on the next daily run; it never launches the game",
            ]
            key = f"{result['status']}:{(pending.get('web_update') or {}).get('fingerprint')}"
            already = pending.get("sdk_question_posted_key") == key
            if post and not dry_run and not already:
                board_sent = notify.send_board_message(
                    preview["message"], dry_run=False, runner=board_poster).get("sent", False)
                ntfy_sent = notify.send_ntfy(
                    preview["ntfy"], dry_run=False, runner=ntfy_runner).get("sent", False)
                result["notification_sent"] = bool(board_sent)
                result["ntfy_sent"] = bool(ntfy_sent)
                if board_sent:
                    pending["sdk_question_posted_key"] = key
                    pending["sdk_question_posted_at"] = at
                    result["events"].append("sdk.question_posted")
            elif already:
                result["notification_skipped"] = "already_posted_for_this_update"
            pending["status"] = ("WAITING_SDK_UPDATE" if status == sig.STATUS_WRITER_BLOCKED
                                 else "WAITING_CACHE_REFRESH")
            return _persist(result, pend=pending)

        if status in (sig.STATUS_UPDATE_CONFIRMED, sig.STATUS_LAYOUT_CHANGED):
            # Use the existing tick for offline audit/plans/notification composition + gated send.
            tick_res = tick.run_tick(
                signals=signals_doc, state=state_doc, config_path=config_path, mods_dir=mods_dir,
                builds_dir=builds_dir, listing=listing, expected_collectors=expected_collectors,
                known_builds_path=known_builds_path, packs_filter=packs_filter,
                coord_db=coord_db, coord_snapshot=coord_snapshot, processes=proc_list,
                self_label=self_label, persist=False, dry_run=dry_run, post=post,
                notify_runner=board_poster, ntfy_runner=ntfy_runner, now=at,
                report_path=None,
            )
            result["classification"] = tick_res.get("classification") or classification
            result["report"] = tick_res.get("report")
            result["notification"] = tick_res.get("notification")
            result["ntfy"] = tick_res.get("ntfy")
            result["notification_sent"] = bool(tick_res.get("notification_sent"))
            result["ntfy_sent"] = bool(tick_res.get("ntfy_sent"))
            result["status"] = tick_res.get("status")
            result["action"] = tick_res.get("action")
            result["deferred"] = bool(tick_res.get("deferred"))
            result["next_steps"] = list(tick_res.get("next_steps") or [])
            if tick_res.get("deferred"):
                result["defer_reasons"] = tick_res.get("defer_reasons") or []
                pending["status"] = "WAITING_PC_FREE"
                pending["last_result"] = "DEFERRED_PC_BUSY"
                result["events"].append("update.deferred")
                return _persist(result, pend=pending)
            if result["status"] == "UPDATE_CONFIRMED_AUDIT_FAILED":
                pending["status"] = "CONFIRMED_AUDIT_FAILED"
                result["events"].append("update.audit_failed")
                return _persist(result, pend=pending)

            # UPDATE_CONFIRMED_READY: Q2 auto-post already happened in tick when post+!dry_run.
            if result["notification_sent"]:
                result["events"].append("update.question_posted")
            result["events"].append("update.confirmed")
            pending["status"] = "CONFIRMED_READY"
            pending["confirmed_build"] = (result.get("classification") or {}).get("game_build")
            if pending["confirmed_build"] is not None:
                pending["handled_for_build"] = pending["confirmed_build"]

            # Q3: auto-rebuild when PC free + SDK/cache current; swap/baseline stay report-only.
            if auto_rebuild:
                # Re-check PC busy right before running commands.
                recheck_procs = _collect_procs()
                busy_recheck = coord.check_pc_busy(
                    coord_snapshot=coord_snapshot, coord_db=coord_db, processes=recheck_procs,
                    self_label=self_label, now=at, require_processes=True,
                )
                auto_res = run_auto_rebuild(
                    result.get("report"), classification=result.get("classification"),
                    signals_doc=signals_doc, command_runner=command_runner, now=at,
                    pc_busy_recheck=busy_recheck, dry_run=dry_run,
                )
                result["auto_rebuild"] = auto_res
                result["rebuild_blockers"] = list(auto_res.get("blocked") or [])
                if result.get("report") is not None:
                    result["report"]["auto_rebuild"] = auto_res
                if not dry_run:
                    state_doc["last_rebuild"] = {
                        "at": at, "build": pending.get("confirmed_build"),
                        "completed": [c.get("mod") for c in auto_res.get("completed") or []],
                        "blocked": auto_res.get("blocked") or [],
                        "receipts": auto_res.get("receipts") or [],
                    }
                    if auto_res.get("receipts"):
                        result["events"].append("update.rebuild_receipts")
                if auto_res.get("completed"):
                    result["action"] = (result.get("action") or "") + \
                        f"; auto-rebuilt {len(auto_res['completed'])} mod(s)"
                elif auto_res.get("blocked"):
                    result["next_steps"] = list(result.get("next_steps") or []) + [
                        "auto-rebuild blocked: " + "; ".join(
                            str(b.get("reason") or b.get("mod")) for b in auto_res.get("blocked") or [])]
            else:
                result["auto_rebuild"] = {"enabled": False, "skipped": [{"reason": "disabled"}],
                                          "receipts": [], "blocked": []}
            pending["last_result"] = result["status"]
            if pending.get("handled_for_build") is not None:
                pending["status"] = "CONFIRMED_HANDLED"
            return _persist(result, pend=pending)

        result["status"] = status or "UNKNOWN"
        result["action"] = f"classification {status} has no live action; nothing launched"
        result["next_steps"] = ["re-check on the next daily run"]
        return _persist(result, pend=pending)
    finally:
        _release("mod-update-watch run complete")
