"""Watcher tick orchestration: detect -> decide -> (if PC free) audit + plan -> notify preview.

A tick is read-only by default. It classifies signals against the stored baseline, defers any
PC-touching step while a coordination lease or PC process is busy, and on a confirmed update
builds the offline compat audit, rebuild plan, dry-run swap plan and notification preview. It
never launches Madden/MMC/harness unless ``probe_harness=True`` (explicit live opt-in), never
writes a pack config, and never updates the baseline (that is ``init``/``accept-baseline``).
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from tools.mod_update_watch import (
    DEFAULT_BUILDS_DIR, DEFAULT_CONFIG_PATH, DEFAULT_EDITOR_DIR, DEFAULT_EA_LOG_DIR,
    DEFAULT_GAME_DIR, DEFAULT_KNOWN_BUILDS, DEFAULT_MANAGER_DIR, DEFAULT_STATE_PATH,
    PROJECT, SCHEMA_VERSION, utc_now,
)
from tools.mod_update_watch import compat, coord, notify, planner, signals as sig, swap, state as st


def known_collectors_for_build(new_build, known_builds_path=DEFAULT_KNOWN_BUILDS):
    """Collector GUID expectations for a build from data/mod_update_watch/known_builds.json."""
    try:
        doc = json.loads(Path(known_builds_path).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}
    for row in (doc or {}).get("builds") or []:
        try:
            if int(row.get("game_build")) == int(new_build):
                return dict(row.get("collectors") or {})
        except (TypeError, ValueError):
            continue
    return {}


def _probe_harness():
    try:
        from tools.mod_builder import harness as mod_harness
        return mod_harness.run(["info"])
    except Exception as exc:  # noqa: BLE001 - report the probe error, never crash a tick
        return {"ok": False, "error": f"MmcHarness info failed: {exc}"}


def build_offline_report(classification, signals, *, config_path, mods_dir, builds_dir,
                         listing=None, expected_collectors=None, packs_filter=None, now=None):
    new_build = classification.get("game_build")
    if new_build is None:
        new_build = classification.get("new_build")
    report = {
        "schema": SCHEMA_VERSION,
        "project": PROJECT,
        "generated_at": now or utc_now(),
        "build": {
            "new_build": new_build,
            "cache_build": classification.get("cache_build"),
            "fingerprint": classification.get("fingerprint"),
            "ebx_readable": (signals.get("harness_info") or {}).get("ebx_readable"),
            "old_game_build": None,
        },
        "classification": classification,
        "signals": sig.signals_summary(signals),
        "audit": None,
        "rebuild_plan": None,
        "swap_plan": None,
    }
    report["incomplete"] = False
    report["assessment_error"] = None
    if not new_build:
        report["incomplete"] = True
        report["assessment_error"] = "no target build known; cannot audit/plan"
        report["note"] = report["assessment_error"]
        report["audit"] = {"error": report["assessment_error"], "incomplete": True}
        return report
    try:
        audit = compat.audit_packs(
            config_path=config_path, mods_dir=mods_dir, new_build=new_build,
            listing=listing, expected_collectors=expected_collectors,
            packs_filter=packs_filter,
        )
    except Exception as exc:  # noqa: BLE001
        err = str(exc)
        report["incomplete"] = True
        report["assessment_error"] = err
        report["audit"] = {"error": err, "incomplete": True}
        report["rebuild_plan"] = None
        report["swap_plan"] = None
        report["note"] = f"offline audit failed: {err}"
        return report
    report["audit"] = audit
    if audit is not None:
        try:
            replan = planner.plan_rebuilds(audit, builds_dir, new_build)
        except Exception as exc:  # noqa: BLE001
            err = str(exc)
            report["incomplete"] = True
            report["assessment_error"] = f"rebuild planning failed: {err}"
            report["rebuild_plan"] = None
            report["swap_plan"] = None
            return report
        report["rebuild_plan"] = replan
        replacements = {}
        for entry in replan.get("rebuilds") or []:
            old_mod = entry.get("old_mod") or entry.get("mod")
            new_mod = entry.get("new_mod")
            if old_mod and new_mod and old_mod != new_mod:
                replacements[old_mod] = new_mod
        if replacements and config_path and Path(config_path).is_file():
            try:
                sp = swap.plan_swap(config_path, replacements, mods_dir=mods_dir,
                                    packs=packs_filter)
                report["swap_plan"] = {k: v for k, v in sp.items() if k != "new_config"}
            except Exception as exc:  # noqa: BLE001
                report["swap_plan"] = {"error": str(exc), "replacements": replacements}
        else:
            report["swap_plan"] = {"replacements": replacements, "changes": [],
                                   "packs_touched": [], "note": "no Mu rebuild replacement or config missing"}
    report["safe_steps"] = [
        "Detection confirmed by MmcHarness info (authoritative build); local mtime/version hints alone never confirm.",
        "Offline mod compatibility audit completed (read-only headers; no decrypt, no mod writes).",
        "Mu-owned rebuild plan generated under new slugs; old .fbmod files left untouched.",
        "Dry-run pack swap plan generated with backup path + rollback record; nothing written by the tick.",
        "Board QUESTION/ntfy notice composed; sent only by an explicit --post/hook.",
    ]
    report["jr_steps"] = [
        "U1 SDK/cache: if MMC opens 'Update Profile SDK', launch Madden once vanilla through EA Desktop and click Next (JR at PC); confirm MmcHarness info game_build == cache_build and ebx_readable=true.",
        "Run the Mu-owned rebuild build/check commands (tools.mod_builder) for the new build slug.",
        "Decide every third-party/no-recipe mod: replace, disable (with JR's call), or test live.",
        "Review the dry-run swap, then apply with `apply-swap ... --apply` while MMCModManager.exe is closed; backup is written first.",
        "Clear stale ModData/<pack> only for packs verified after the swap; never ModData/Mu Base unchecked.",
        "Verify each pack live through the elevated Task Scheduler launch and read ModData/<pack>/Data/mods.json + crashlog.txt.",
        "Record the accepted baseline with `accept-baseline --info-json <info.json>` after recovery.",
    ]
    report["verification"] = [
        "MmcHarness info: game_build == cache_build, ebx_readable true",
        "each rebuilt mod: check.json ok, game_version == new build, header_hash == live layout fingerprint",
        "manager_config: backup exists, entries/order/flags preserved, Mu Test = Mu Base + one mod",
        "live apply: ModData/<pack>/Data/mods.json lists enabled mods in pack order with rebuilt version; crashlog.txt untouched; FRANCHISE_LANDING reached",
    ]
    report["rollback"] = (report.get("swap_plan") or {}).get("rollback") or {
        "instruction": "no swap planned; baseline unchanged until accept-baseline",
    }
    return report


def run_tick(
    *,
    game_dir=DEFAULT_GAME_DIR,
    ea_log_dir=DEFAULT_EA_LOG_DIR,
    manager_dir=DEFAULT_MANAGER_DIR,
    editor_dir=DEFAULT_EDITOR_DIR,
    config_path=DEFAULT_CONFIG_PATH,
    mods_dir=None,
    builds_dir=DEFAULT_BUILDS_DIR,
    state_path=DEFAULT_STATE_PATH,
    report_path=None,
    listing=None,
    expected_collectors=None,
    known_builds_path=DEFAULT_KNOWN_BUILDS,
    info_json=None,
    harness_info=None,
    signals=None,
    probe_harness=False,
    coord_db=None,
    coord_snapshot=None,
    processes=None,
    self_label="mod-update-watcher",
    packs_filter=None,
    persist=False,
    dry_run=True,
    post=False,
    notify_runner=None,
    ntfy_runner=None,
    state=None,
    now=None,
):
    """Evaluate one watcher tick. Returns a JSON-safe result; read-only unless persist/post + !dry_run."""
    at = now or utc_now()
    state_doc = state if state is not None else st.load_state(state_path)
    baseline = state_doc.get("baseline")
    sig_doc = signals if signals is not None else sig.collect_local_signals(
        game_dir=game_dir, ea_log_dir=ea_log_dir, manager_dir=manager_dir,
        editor_dir=editor_dir, config_path=config_path, now=at,
    )
    if signals is not None:
        sig_doc = json.loads(json.dumps(sig_doc))
    live_probe_requested = (
        probe_harness and harness_info is None and info_json is None
        and not sig_doc.get("harness_info")
    )
    if harness_info is None and info_json:
        sig_doc = sig.merge_signals(sig_doc, info_json)
    elif harness_info is not None:
        sig_doc = sig.merge_signals(sig_doc, harness_info)

    busy = None
    require_processes = bool(live_probe_requested)
    if baseline:
        busy = coord.check_pc_busy(coord_snapshot=coord_snapshot, coord_db=coord_db,
                                   processes=processes, self_label=self_label, now=at,
                                   require_processes=require_processes)
    # The opt-in live probe requires an explicit *available* free clearance, not merely the
    # absence of a busy reason: a missing source, unavailable snapshot or uncollected/raising
    # process list never reaches it.
    clearance_ok = (busy is not None and busy.get("coord_available") is True
                    and busy.get("processes_available") is True
                    and not busy.get("busy"))
    if live_probe_requested and baseline and clearance_ok:
        sig_doc = sig.merge_signals(sig_doc, _probe_harness())
    classification = sig.classify(sig_doc, baseline)
    if baseline:
        classification.setdefault("old_game_build", baseline.get("game_build"))
    result = {
        "schema": SCHEMA_VERSION,
        "project": PROJECT,
        "tick_at": at,
        "dry_run": bool(dry_run),
        "self_label": self_label,
        "classification": classification,
        "signals": sig.signals_summary(sig_doc),
        "deferred": False,
        "report": None,
        "notification": None,
        "notification_sent": False,
        "state_written": False,
        "next_steps": [],
    }
    if busy is not None and status_requires_pc_work(classification.get("status")):
        result["pc_busy"] = busy
    status = classification["status"]

    if status == sig.STATUS_NO_BASELINE:
        if live_probe_requested:
            result["next_steps"] = [
                "no live harness probe sent without a baseline; initialize a baseline first",
                "run `python3 -m tools.mod_update_watch init --info-json <info.json>`",
            ]
        result.update(status="NO_BASELINE",
                      action="initialize a baseline (init --info-json <info.json>)")
        result["next_steps"] = result["next_steps"] or [
            "run `python3 -m tools.mod_update_watch init --info-json <info.json>`"]
    elif status in (sig.STATUS_UNCHANGED, sig.STATUS_TOUCH_ONLY):
        result.update(status="TOUCH_IGNORED" if status == sig.STATUS_TOUCH_ONLY else "NO_CHANGE",
                      action="no action")
        if live_probe_requested and baseline and busy["busy"]:
            result.update(status="DEFERRED_PC_BUSY", deferred=True,
                          action="defer opt-in harness probe while PC is busy")
            result["defer_reasons"] = busy["reasons"]
            result["pc_busy"] = busy
        if status == sig.STATUS_TOUCH_ONLY:
            result["next_steps"] = ["ignore the mtime touch; no harness/PC work is needed"]
    elif status == sig.STATUS_INVALID_RECEIPT:
        result.update(status="INVALID_RECEIPT",
                      action="reject the invalid/failed harness receipt; previous baseline retained")
        result["next_steps"] = [reason for reason in classification.get("reasons") or []] + [
            "re-run with a valid MmcHarness info receipt (ok=true, integer game_build, ebx_readable bool)",
            "or pass --allow-local to accept-baseline only for an explicit local-only baseline",
        ]
    elif status == sig.STATUS_UPDATE_HINT:
        if busy is None and baseline:
            busy = coord.check_pc_busy(coord_snapshot=coord_snapshot, coord_db=coord_db,
                                       processes=processes, self_label=self_label, now=at,
                                       require_processes=require_processes)
        if busy is not None:
            result["pc_busy"] = busy
        if busy is not None and busy["busy"]:
            result.update(status="DEFERRED_PC_BUSY", deferred=True,
                          action="defer hint refresh/notice while the PC is busy or its clearance is unavailable")
            result["defer_reasons"] = busy["reasons"]
            result["next_steps"] = [
                "do not probe or post while the PC is busy; re-check on the next tick",
                "run a tick with --probe-harness (or --info-json from a PC session) when the PC lease is free",
            ]
        else:
            result.update(status="HINT_UNCONFIRMED", action="refresh MmcHarness info when PC is free")
            result["next_steps"] = [
                "local metadata moved but only MmcHarness info confirms an update",
                "run a tick with --probe-harness (or --info-json from a PC session) when the PC lease is free",
            ]
            preview = notify.compose_hint_message(classification, baseline=baseline)
            result["notification"] = preview["message"]
            if post and not dry_run:
                result["notification_sent"] = notify.send_board_message(
                    preview["message"], dry_run=False, runner=notify_runner).get("sent", False)
    elif status in (sig.STATUS_CACHE_STALE, sig.STATUS_WRITER_BLOCKED):
        if busy is None:
            busy = coord.check_pc_busy(coord_snapshot=coord_snapshot, coord_db=coord_db,
                                       processes=processes, self_label=self_label, now=at,
                                       require_processes=require_processes)
        result["pc_busy"] = busy
        if busy["busy"]:
            result.update(status="DEFERRED_PC_BUSY", deferred=True,
                          action="defer cache/SDK refresh while the PC is busy or its clearance is unavailable")
            result["defer_reasons"] = busy["reasons"]
            result["next_steps"] = [
                "do not launch or touch the PC; the watcher will re-check on the next tick",
            ]
        else:
            result.update(status=status, action=(
                "refresh MMC cache (run MmcHarness info with a long timeout on a free PC)"
                if status == sig.STATUS_CACHE_STALE else
                "check SDK/key initfs (ebx_readable false); JR SDK update may be needed"))
            result["next_steps"] = [result["action"]]
    elif status in (sig.STATUS_UPDATE_CONFIRMED, sig.STATUS_LAYOUT_CHANGED):
        if busy is None:
            busy = coord.check_pc_busy(coord_snapshot=coord_snapshot, coord_db=coord_db,
                                       processes=processes, self_label=self_label, now=at,
                                       require_processes=require_processes)
        result["pc_busy"] = busy
        if busy["busy"]:
            result.update(status="DEFERRED_PC_BUSY", deferred=True,
                          action="defer recovery/audit work while the PC is busy or its clearance is unavailable")
            result["defer_reasons"] = busy["reasons"]
            result["next_steps"] = [
                "do not launch or touch the PC; the watcher will re-check on the next tick",
                "the confirmed update has not been saved to watcher state; recovery runs when the PC is free on a later tick",
            ]
        else:
            expected = expected_collectors
            if expected is None and builds_dir:
                expected = known_collectors_for_build(classification.get("game_build"), known_builds_path) or None
            report = build_offline_report(
                classification, sig_doc, config_path=config_path, mods_dir=mods_dir,
                builds_dir=builds_dir, listing=listing, expected_collectors=expected,
                packs_filter=packs_filter, now=at,
            )
            report["build"]["old_game_build"] = (baseline or {}).get("game_build")
            result["report"] = report
            if report.get("incomplete") or report.get("assessment_error"):
                err = report.get("assessment_error") or "offline assessment incomplete"
                result["status"] = "UPDATE_CONFIRMED_AUDIT_FAILED"
                result["action"] = "update confirmed by MmcHarness info, but offline audit/planning failed"
                result["next_steps"] = [
                    f"audit/assessment error: {err}",
                    "fix manager_config.json / audit inputs, then re-run the tick; no plans or ready notice emitted",
                ]
                if report_path and not dry_run:
                    rp = Path(report_path)
                    rp.parent.mkdir(parents=True, exist_ok=True)
                    rp.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
                    result["report_path"] = str(rp)
            else:
                preview = notify.compose_detection_message(classification, report, baseline=baseline)
                result["notification"] = preview["message"]
                result["ntfy"] = preview["ntfy"]
                result["status"] = "UPDATE_CONFIRMED_READY"
                result["action"] = "offline audit/plans ready; JR/PC steps pending"
                result["next_steps"] = report.get("jr_steps") or []
                if post and not dry_run:
                    result["notification_sent"] = notify.send_board_message(
                        preview["message"], dry_run=False, runner=notify_runner).get("sent", False)
                    result["ntfy_sent"] = notify.send_ntfy(
                        preview["ntfy"], dry_run=False, runner=ntfy_runner).get("sent", False)
                if report_path and not dry_run:
                    rp = Path(report_path)
                    rp.parent.mkdir(parents=True, exist_ok=True)
                    rp.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
                    result["report_path"] = str(rp)
        # record confirmed detection event on state if we will persist, once per transition
        if persist and not dry_run and not result.get("deferred"):
            last_tick = state_doc.get("last_tick") or {}
            same_transition = (last_tick.get("classification") == classification.get("status")
                               and last_tick.get("status") == result.get("status"))
            if not same_transition:
                st.record_event(state_doc, "update.confirmed",
                                detail={"game_build": classification.get("game_build"),
                                        "cache_build": classification.get("cache_build"),
                                        "fingerprint": classification.get("fingerprint"),
                                        "deferred": bool(result.get("deferred")),
                                        "defer_reasons": result.get("defer_reasons")}, at=at)
    if persist and not dry_run and result.get("deferred"):
        result["state_write_skipped"] = "deferred"
    elif persist and not dry_run:
        st.note_tick(state_doc, result, at=at)
        saved = st.save_state(state_path, state_doc, dry_run=False)
        result["state_written"] = saved["written"]
        result["state_path"] = saved["path"]
    elif persist and dry_run:
        result["state_write_skipped"] = "dry_run"
    return result


def status_requires_pc_work(status):
    return status in (
        sig.STATUS_UPDATE_HINT, sig.STATUS_CACHE_STALE, sig.STATUS_WRITER_BLOCKED,
        sig.STATUS_UPDATE_CONFIRMED, sig.STATUS_LAYOUT_CHANGED,
    )
