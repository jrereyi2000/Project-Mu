"""CLI for the Madden update watcher (offline-first; dry-run by default).

    python3 -m tools.mod_update_watch init [--info-json FILE] [--state PATH] [--dry-run]
    python3 -m tools.mod_update_watch accept-baseline --info-json FILE [--state PATH] [--dry-run]
    python3 -m tools.mod_update_watch tick [--info-json FILE] [--probe-harness] [--coord-db PATH]
        [--save-state] [--apply] [--post] [--json]
    python3 -m tools.mod_update_watch audit --config PATH --new-build N [--mods-dir DIR]
        [--listing PATH] [--expected-collectors PATH] [--json]
    python3 -m tools.mod_update_watch plan-rebuild --new-build N [--builds-dir DIR]
        [--config PATH --mods-dir DIR] [--mods A.fbmod,B.fbmod] [--json]
    python3 -m tools.mod_update_watch plan-swap --config PATH --replace OLD=NEW ... [--dry-run]
    python3 -m tools.mod_update_watch apply-swap --config PATH --replace OLD=NEW ... [--apply]
        [--mods-dir DIR] [--backup-dir DIR] [--moddata-dir DIR --clear-moddata]
        [--rollback-record PATH] [--allow-missing-new] [--json]
    python3 -m tools.mod_update_watch rollback --record ROLLBACK.json [--apply] [--json]
    python3 -m tools.mod_update_watch check-pc [--coord-db PATH] [--process STR] [--json]
    python3 -m tools.mod_update_watch status [--state PATH] [--json]
    python3 -m tools.mod_update_watch live [--apply] [--info-json FILE] [--news-url URL]
        [--coord-db PATH] [--state PATH] [--no-post] [--no-rebuild] [--json]
    python3 -m tools.mod_update_watch install-scheduler [--dry-run] [--apply] [--json]

Every command is a dry run unless ``--apply`` is passed (tick also needs ``--save-state`` to write
state and ``--post`` with ``--apply`` to send the composed board/ntfy notice). No command launches
Madden, MMC or the pilot; ``tick --probe-harness`` is the only explicit live harness hook.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from tools.mod_update_watch import (
    DEFAULT_BUILDS_DIR, DEFAULT_CONFIG_PATH, DEFAULT_EDITOR_DIR, DEFAULT_EA_LOG_DIR,
    DEFAULT_GAME_DIR, DEFAULT_KNOWN_BUILDS, DEFAULT_MANAGER_DIR, DEFAULT_STATE_PATH,
)
from tools.mod_update_watch import compat, coord, live, planner, scheduler, signals as sig, state as st, swap, tick
from tools.mod_update_watch import web_updates as web


def _add_metadata_flags(p):
    p.add_argument("--game-dir", default=DEFAULT_GAME_DIR)
    p.add_argument("--ea-log-dir", default=DEFAULT_EA_LOG_DIR)
    p.add_argument("--manager-dir", default=DEFAULT_MANAGER_DIR)
    p.add_argument("--editor-dir", default=DEFAULT_EDITOR_DIR)
    p.add_argument("--config", dest="config_path", default=DEFAULT_CONFIG_PATH)


def _dump(data, as_json, text=None):
    if as_json:
        print(json.dumps(data, indent=2, sort_keys=False))
    else:
        print(text(data) if text else json.dumps(data, indent=2))


def _parse_replacements(items):
    out = {}
    for item in items or []:
        if "=" not in item:
            raise SystemExit(f"--replace expects OLD=NEW, got {item!r}")
        old, new = item.split("=", 1)
        if not old or not new:
            raise SystemExit(f"--replace expects OLD=NEW, got {item!r}")
        out[old] = new
    return out


def _split_list(value):
    return [x.strip() for x in value.split(",") if x.strip()] if value else None


def _collect_for_cli(args, info_json=None, harness_info=None):
    base = sig.collect_local_signals(
        game_dir=args.game_dir, ea_log_dir=args.ea_log_dir, manager_dir=args.manager_dir,
        editor_dir=args.editor_dir, config_path=args.config_path,
    )
    if info_json:
        base = sig.merge_signals(base, info_json)
    elif harness_info is not None:
        base = sig.merge_signals(base, harness_info)
    return base


def _load_harness_receipt(path):
    """Read and validate --info-json; raises ValueError with explicit invalid-receipt detail."""
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"cannot read harness info receipt {path}: {exc}") from exc
    errors = sig.harness_info_errors(raw)
    if errors:
        raise ValueError(f"invalid MmcHarness info receipt {path}: {'; '.join(errors)}")
    return raw


def cmd_init(args):
    if args.info_json:
        try:
            _load_harness_receipt(args.info_json)
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
    signals = _collect_for_cli(args, info_json=args.info_json)
    baseline = sig.baseline_from_signals(signals)
    if baseline.get("game_build") is None:
        print("error: no game_build found from --info-json or local cache header; pass --info-json",
              file=sys.stderr)
        return 1
    state_path = args.state or DEFAULT_STATE_PATH
    doc = st.load_state(state_path)
    st.init_baseline(doc, baseline, event="baseline.initialized",
                     source_note=args.info_json or "local metadata")
    saved = st.save_state(state_path, doc, dry_run=args.dry_run)
    out = {"baseline": baseline, "state": saved, "dry_run": args.dry_run}
    _dump(out, args.json, lambda d: (
        f"baseline: game_build={d['baseline']['game_build']} cache_build={d['baseline']['cache_build']} "
        f"fingerprint={d['baseline']['fingerprint']} source={d['baseline']['source']}\n"
        f"state: {d['state']['path']} written={d['state']['written']} dry_run={d['dry_run']}"))
    return 0


def cmd_accept_baseline(args):
    if args.info_json:
        try:
            _load_harness_receipt(args.info_json)
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
    signals = _collect_for_cli(args, info_json=args.info_json)
    harness = signals.get("harness_info") or {}
    if harness.get("_errors"):
        print(f"error: invalid MmcHarness info receipt: {'; '.join(harness['_errors'])}", file=sys.stderr)
        return 2
    if harness.get("game_build") is None and not args.allow_local:
        print("error: accept-baseline needs authoritative MmcHarness info (--info-json); "
              "use --allow-local for a local-only baseline", file=sys.stderr)
        return 2
    baseline = sig.baseline_from_signals(signals)
    if baseline.get("game_build") is None:
        print("error: no game_build in baseline", file=sys.stderr)
        return 1
    state_path = args.state or DEFAULT_STATE_PATH
    doc = st.load_state(state_path)
    prev = (doc.get("baseline") or {}).get("game_build")
    st.init_baseline(doc, baseline, event="baseline.accepted",
                     source_note=f"accepted_by={args.accepted_by}")
    saved = st.save_state(state_path, doc, dry_run=args.dry_run)
    out = {"baseline": baseline, "previous_game_build": prev, "accepted_by": args.accepted_by,
           "state": saved, "dry_run": args.dry_run}
    _dump(out, args.json, lambda d: (
        f"baseline accepted: {d['previous_game_build']} -> {d['baseline']['game_build']} "
        f"by {d['accepted_by']}; state written={d['state']['written']} dry_run={d['dry_run']}"))
    return 0


def _cli_processes(args):
    """Explicit --process values, else one best-effort local collection (None means unavailable)."""
    if args.process is not None:
        return args.process
    try:
        return coord.collect_processes()
    except Exception:  # noqa: BLE001 - a collector that raises means unavailable, never free
        return None


def cmd_tick(args):
    listing = compat.load_asset_listing(args.listing) if args.listing else None
    expected = None
    if args.expected_collectors:
        expected = json.loads(Path(args.expected_collectors).read_text(encoding="utf-8"))
    if args.apply:
        dry_run = False
    else:
        dry_run = True
    result = tick.run_tick(
        game_dir=args.game_dir, ea_log_dir=args.ea_log_dir, manager_dir=args.manager_dir,
        editor_dir=args.editor_dir, config_path=args.config_path, mods_dir=args.mods_dir,
        builds_dir=args.builds_dir, state_path=args.state or DEFAULT_STATE_PATH,
        report_path=args.report_path, listing=listing, expected_collectors=expected,
        known_builds_path=args.known_builds, info_json=args.info_json,
        probe_harness=args.probe_harness, coord_db=args.coord_db,
        processes=_cli_processes(args),
        self_label=args.label, packs_filter=_split_list(args.packs),
        persist=bool(args.save_state), dry_run=dry_run, post=bool(args.post),
    )
    def text(r):
        cls = r["classification"]
        lines = [f"status: {r['status']} (classification {cls['status']}, dry_run={r['dry_run']})"]
        for reason in cls.get("reasons") or []:
            lines.append(f"  reason: {reason}")
        if r.get("pc_busy"):
            lines.append(f"  pc_busy: {r['pc_busy']['busy']} {r['pc_busy'].get('reasons') or ''}")
        if r.get("defer_reasons"):
            lines.append("  deferred: " + "; ".join(r["defer_reasons"]))
        if r.get("action"):
            lines.append(f"  action: {r['action']}")
        if r.get("report"):
            rep = r["report"]
            asum = (rep.get("audit") or {}).get("summary") or {}
            lines.append(f"  audit: {asum.get('verdict_counts')}")
            lines.append(f"  rebuilds: {(rep.get('rebuild_plan') or {}).get('summary')}")
            lines.append(f"  swap changes: {len((rep.get('swap_plan') or {}).get('changes') or [])}")
        if r.get("notification"):
            lines.append("  notification preview: " + r["notification"]["kind"] + " -> " +
                         r["notification"]["to"] + " (not sent)" if not r.get("notification_sent")
                         else "  notification sent")
        if r.get("state_written"):
            lines.append(f"  state written: {r.get('state_path')}")
        if r.get("state_write_skipped"):
            lines.append(f"  state not written: {r['state_write_skipped']}")
        for step in r.get("next_steps") or []:
            lines.append(f"  next: {step}")
        return "\n".join(lines)
    _dump(result, args.json, text)
    return 0


def cmd_audit(args):
    new_build = args.new_build
    harness_info = None
    if args.info_json:
        try:
            raw_info = _load_harness_receipt(args.info_json)
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        harness_info = sig.normalize_harness_info(raw_info)
        if new_build is None and harness_info:
            new_build = harness_info.get("game_build")
    if new_build is None:
        print("error: audit needs --new-build or --info-json with game_build", file=sys.stderr)
        return 1
    if not sig.valid_build_id(new_build):
        print(f"error: invalid --new-build {new_build!r}: build id must be an integer "
              f"1..{sig.MAX_BUILD_ID}", file=sys.stderr)
        return 2
    listing = compat.load_asset_listing(args.listing) if args.listing else None
    expected = json.loads(Path(args.expected_collectors).read_text(encoding="utf-8")) if args.expected_collectors else None
    report = compat.audit_packs(
        config_path=args.config_path, mods_dir=args.mods_dir, new_build=int(new_build),
        listing=listing, expected_collectors=expected, packs_filter=_split_list(args.packs),
    )
    def text(rep):
        s = rep["summary"]
        lines = [f"audit build {rep['new_build']}: {s['packs']} packs, "
                 f"{s['unique_enabled_mods']} unique enabled mods; verdicts {s['verdict_counts']}"]
        if s["broken"]:
            lines.append("broken: " + ", ".join(s["broken"]))
        if s["rebuild_required"]:
            lines.append("rebuild_required: " + ", ".join(s["rebuild_required"]))
        if s["stale"]:
            lines.append("stale: " + ", ".join(s["stale"]))
        inv = rep["mu_test_invariant"]
        lines.append(f"Mu Test invariant: {inv.get('reason')}")
        return "\n".join(lines)
    _dump(report, args.json, text)
    s = report["summary"]
    return 2 if (s["broken"] or s["rebuild_required"] or s["stale"]) else 0


def cmd_plan_rebuild(args):
    new_build = args.new_build
    if args.info_json:
        try:
            raw_info = _load_harness_receipt(args.info_json)
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        info = sig.normalize_harness_info(raw_info) or {}
        if new_build is None:
            new_build = info.get("game_build")
    if new_build is None:
        print("error: plan-rebuild needs --new-build or --info-json", file=sys.stderr)
        return 1
    if not sig.valid_build_id(new_build):
        print(f"error: invalid --new-build {new_build!r}: build id must be an integer "
              f"1..{sig.MAX_BUILD_ID}", file=sys.stderr)
        return 2
    if args.audit_json:
        audit = json.loads(Path(args.audit_json).read_text(encoding="utf-8"))
        if "report" in audit and isinstance(audit.get("report"), dict):
            audit = audit["report"].get("audit") or audit["report"]
    elif args.config_path and Path(args.config_path).is_file():
        listing = compat.load_asset_listing(args.listing) if args.listing else None
        audit = compat.audit_packs(config_path=args.config_path, mods_dir=args.mods_dir,
                                   new_build=int(new_build), listing=listing)
    elif args.mods:
        plan = planner.plan_rebuilds_for_mods(_split_list(args.mods), args.builds_dir, int(new_build))
        _dump(plan, args.json, lambda p: (
            f"rebuild plan build {p['new_build']}: {p['summary']}\n" +
            "\n".join(f"- {r['old_mod']} -> {r['new_mod']}: {'; '.join(r['commands'])}"
                      for r in p["rebuilds"])))
        return 0
    else:
        print("error: plan-rebuild needs --audit-json, --config/--mods-dir, or --mods", file=sys.stderr)
        return 1
    plan = planner.plan_rebuilds(audit, args.builds_dir, int(new_build))
    _dump(plan, args.json, lambda p: (
        f"rebuild plan build {p['new_build']}: {p['summary']}\n" +
        "\n".join(f"- {r.get('mod') or r['old_mod']} -> {r['new_mod']} (slug {r['new_slug']}): "
                  f"{'; '.join(r['commands'])}" for r in p["rebuilds"]) +
        ("\nmanual: " + "; ".join(m.get("mod", "?") for m in p["manual"]) if p.get("manual") else "")))
    return 0


def _swap_plan_from_args(args):
    replacements = _parse_replacements(args.replace)
    return swap.plan_swap(
        args.config_path, replacements, packs=_split_list(args.packs), mods_dir=args.mods_dir,
        backup_dir=args.backup_dir, clear_moddata=getattr(args, "clear_moddata", False),
        moddata_dir=getattr(args, "moddata_dir", None),
    )


def cmd_plan_swap(args):
    plan = _swap_plan_from_args(args)
    out = {k: v for k, v in plan.items() if k != "new_config"}
    _dump(out, args.json, lambda p: (
        f"swap plan (dry-run): {len(p['changes'])} change(s) across "
        f"{', '.join(p['packs_touched']) or 'no packs'}\n"
        f"backup: {p['backup_path']}\n"
        f"missing new files: {p['missing_new_files'] or 'none'}\n"
        f"Mu Test invariant after: {p['mu_test_invariant_after'].get('reason')}\n"
        f"rollback: {p['rollback']['instruction']}"))
    return 0


def cmd_apply_swap(args):
    plan = _swap_plan_from_args(args)
    result = swap.apply_swap(
        plan, dry_run=not args.apply, allow_missing_new=args.allow_missing_new,
        clear_moddata=bool(args.clear_moddata), moddata_dir=args.moddata_dir,
        rollback_record_path=args.rollback_record,
    )
    def text(r):
        if r.get("dry_run"):
            return (f"apply-swap DRY RUN: would apply {len(r.get('changes') or [])} change(s); "
                    f"backup would be written to {r.get('backup_path')}. Pass --apply to write.")
        return (f"apply-swap APPLIED: {len(r.get('changes') or [])} change(s); backup={r.get('backup_path')}; "
                f"config={r.get('config_path')} sha={r.get('after_sha256')}; rollback record="
                f"{(r.get('rollback_record') or {}).get('record_path', 'returned in JSON')}")
    _dump(result, args.json, text)
    return 0


def cmd_rollback(args):
    record = json.loads(Path(args.record).read_text(encoding="utf-8"))
    if record.get("kind") == "mod_update_watch.tick" or "rollback_record" in record:
        record = record.get("rollback_record") or record
    result = swap.rollback_swap(record, dry_run=not args.apply)
    _dump(result, args.json, lambda r: (
        f"rollback {'APPLIED' if r['restored'] else 'DRY RUN'}: {r['backup_path']} -> {r['config_path']} "
        f"(sha256 {r['sha256']})"))
    return 0


def cmd_check_pc(args):
    snap = coord.read_coord_leases(args.coord_db) if args.coord_db else None
    result = coord.check_pc_busy(coord_snapshot=snap, coord_db=args.coord_db,
                                 processes=_cli_processes(args), self_label=args.label,
                                 require_processes=True)
    _dump(result, args.json, lambda r: (
        f"pc_busy: {r['busy']} ({'; '.join(r['reasons']) if r['reasons'] else 'free'})\n"
        f"leases checked: {r['leases_checked']} (coord_available={r['coord_available']})\n"
        f"processes available: {r.get('processes_available')} "
        f"(checked {r.get('processes_checked')})"))
    return 1 if result["busy"] else 0


def cmd_live(args):
    info_json = None
    if args.info_json:
        try:
            info_json = _load_harness_receipt(args.info_json)
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
    listing = compat.load_asset_listing(args.listing) if args.listing else None
    expected = None
    if args.expected_collectors:
        expected = json.loads(Path(args.expected_collectors).read_text(encoding="utf-8"))
    apply = bool(args.apply) and not bool(args.dry_run)
    result = live.run_live(
        news_url=args.news_url, dry_run=not apply, post=not args.no_post,
        auto_rebuild=not args.no_rebuild, state_path=args.state or DEFAULT_STATE_PATH,
        report_path=args.report_path, game_dir=args.game_dir, ea_log_dir=args.ea_log_dir,
        manager_dir=args.manager_dir, editor_dir=args.editor_dir, config_path=args.config_path,
        mods_dir=args.mods_dir, builds_dir=args.builds_dir, listing=listing,
        expected_collectors=expected, known_builds_path=args.known_builds,
        packs_filter=_split_list(args.packs), coord_db=args.coord_db, box=args.box,
        self_label=args.label, lease_ttl=args.lease_ttl,
        processes=_cli_processes(args), harness_info=info_json,
    )

    def text(r):
        lines = [f"live status: {r.get('status')} (dry_run={r.get('dry_run')})",
                 f"  web: {r.get('web_status')} candidate={r.get('candidate')} "
                 f"new_post={r.get('new_post')}"]
        wc = r.get("web_check") or {}
        newest = wc.get("newest") or {}
        if newest:
            lines.append(f"  newest Title Update: {newest.get('title')} ({newest.get('date')}) "
                         f"{newest.get('url')}")
        if wc.get("error"):
            lines.append(f"  web error: {wc['error']}")
        if r.get("pending_update"):
            lines.append(f"  pending: {r['pending_update'].get('status')}")
        if r.get("pc_busy"):
            lines.append(f"  pc_busy: {r['pc_busy'].get('busy')} {r['pc_busy'].get('reasons') or ''}")
        if r.get("defer_reasons"):
            lines.append("  deferred: " + "; ".join(r["defer_reasons"]))
        if r.get("lease"):
            lines.append(f"  lease: claimed={r['lease'].get('claimed')} released={r['lease'].get('released')}")
        if r.get("classification"):
            lines.append(f"  classification: {r['classification'].get('status')} "
                         f"game_build={r['classification'].get('game_build')}")
        if r.get("action"):
            lines.append(f"  action: {r['action']}")
        if r.get("notification"):
            lines.append("  notification: " + r["notification"]["kind"] + " -> " + r["notification"]["to"] +
                         (" (sent)" if r.get("notification_sent") else " (preview/not sent)"))
        ar = r.get("auto_rebuild")
        if ar:
            lines.append(f"  auto_rebuild: completed={len(ar.get('completed') or [])} "
                         f"blocked={len(ar.get('blocked') or [])} receipts={len(ar.get('receipts') or [])}")
            for blocker in ar.get("blocked") or []:
                lines.append(f"    blocker: {blocker.get('reason') or blocker}")
        if r.get("state_written"):
            lines.append(f"  state written: {r.get('state_path')}")
        elif r.get("state_write_skipped"):
            lines.append(f"  state not written: {r['state_write_skipped']}")
        for step in r.get("next_steps") or []:
            lines.append(f"  next: {step}")
        return "\n".join(lines)
    _dump(result, args.json, text)
    return 0


def cmd_install_scheduler(args):
    apply = bool(args.apply)
    result = scheduler.install_scheduler(
        dry_run=not apply, allow_apply=apply, task_name=args.task_name, daily_time=args.time,
        repo_dir=args.repo_dir, wsl_repo_dir=args.wsl_repo_dir, distro=args.distro,
        python=args.python, label=args.label, box=args.box, lease_ttl=args.lease_ttl,
        news_url=args.news_url, coord_db=args.coord_db, state=args.state,
        report_path=args.report_path, apply=not args.no_apply_in_task, post=not args.no_post,
        rebuild=not args.no_rebuild,
    )
    if apply:
        if args.json:
            print(json.dumps(result, indent=2))
        else:
            print(f"error: {result.get('reason')}", file=sys.stderr)
        return 2

    def text(r):
        t = r["template"]
        lines = [
            f"install-scheduler DRY RUN: created=False dry_run=True writes=[]",
            f"  task name: {t['task_name']}",
            f"  schedule: daily at {t['daily_time']} (StartBoundary {t['start_boundary']})",
            f"  repo placeholder: {t['repo_dir']} -> WSL {t['wsl_repo_dir']} (distro {t['distro']})",
            f"  working dir: {t['working_dir']}",
            f"  command: {t['wsl_command']}",
            "  would create:",
            "    Windows Task Scheduler task (XML below)",
            f"    schtasks: {t['install_commands']['schtasks']}",
            f"    PowerShell: {t['install_commands']['powershell']}",
            f"    cron alternative: {t['install_commands']['cron']}",
            "  notes:",
        ] + [f"    - {n}" for n in t["notes"]] + [
            "  --- Task Scheduler XML (would be created) ---",
            t["task_xml"],
        ]
        return "\n".join(lines)
    _dump(result, args.json, text)
    return 0


def cmd_status(args):
    doc = st.load_state(args.state or DEFAULT_STATE_PATH)
    out = {"state_path": args.state or DEFAULT_STATE_PATH, "baseline": doc.get("baseline"),
           "web_updates": doc.get("web_updates"), "pending_update": doc.get("pending_update"),
           "last_tick": doc.get("last_tick"), "last_live_run": doc.get("last_live_run"),
           "last_rebuild": doc.get("last_rebuild"), "last_swap": doc.get("last_swap"),
           "history_tail": (doc.get("history") or [])[-5:]}
    _dump(out, args.json, lambda d: (
        f"state: {d['state_path']}\n"
        f"baseline: {json.dumps(d['baseline'])}\n"
        f"web_updates: {json.dumps(d['web_updates'])}\n"
        f"pending_update: {json.dumps(d['pending_update'])}\n"
        f"last_tick: {json.dumps(d['last_tick'])}\n"
        f"history tail: {len(d['history_tail'])} event(s)"))
    return 0


def make_parser():
    p = argparse.ArgumentParser(prog="python3 -m tools.mod_update_watch", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)

    q = sub.add_parser("init", help="record the initial baseline (writes state unless --dry-run)")
    _add_metadata_flags(q)
    q.add_argument("--info-json", default=None, help="MmcHarness info JSON receipt")
    q.add_argument("--state", default=None)
    q.add_argument("--dry-run", action="store_true")
    q.add_argument("--json", action="store_true")
    q.set_defaults(func=cmd_init)

    q = sub.add_parser("accept-baseline", help="accept a new build baseline after recovery")
    _add_metadata_flags(q)
    q.add_argument("--info-json", default=None)
    q.add_argument("--allow-local", action="store_true", help="allow a baseline without harness info")
    q.add_argument("--accepted-by", default="JR")
    q.add_argument("--state", default=None)
    q.add_argument("--dry-run", action="store_true")
    q.add_argument("--json", action="store_true")
    q.set_defaults(func=cmd_accept_baseline)

    q = sub.add_parser("tick", help="one detection/planning tick (read-only by default)")
    _add_metadata_flags(q)
    q.add_argument("--mods-dir", default=None)
    q.add_argument("--builds-dir", default=DEFAULT_BUILDS_DIR)
    q.add_argument("--state", default=None)
    q.add_argument("--report-path", default=None)
    q.add_argument("--listing", default=None)
    q.add_argument("--expected-collectors", default=None)
    q.add_argument("--known-builds", default=DEFAULT_KNOWN_BUILDS)
    q.add_argument("--info-json", default=None)
    q.add_argument("--probe-harness", action="store_true",
                   help="opt-in live MmcHarness info probe (never default)")
    q.add_argument("--coord-db", default=None)
    q.add_argument("--process", action="append", default=None)
    q.add_argument("--label", default="mod-update-watcher")
    q.add_argument("--packs", default=None, help="comma-separated pack filter")
    q.add_argument("--save-state", action="store_true")
    q.add_argument("--apply", action="store_true", help="allow writes/posting this tick")
    q.add_argument("--post", action="store_true", help="send composed board/ntfy notice (needs --apply)")
    q.add_argument("--json", action="store_true")
    q.set_defaults(func=cmd_tick)

    q = sub.add_parser("audit", help="offline mod compatibility audit across packs")
    q.add_argument("--config", dest="config_path", required=True)
    q.add_argument("--mods-dir", default=None)
    q.add_argument("--new-build", default=None)
    q.add_argument("--info-json", default=None)
    q.add_argument("--listing", default=None)
    q.add_argument("--expected-collectors", default=None)
    q.add_argument("--packs", default=None)
    q.add_argument("--json", action="store_true")
    q.set_defaults(func=cmd_audit)

    q = sub.add_parser("plan-rebuild", help="plan rebuilds for Mu-owned stale/broken mods")
    q.add_argument("--builds-dir", default=DEFAULT_BUILDS_DIR)
    q.add_argument("--new-build", default=None)
    q.add_argument("--info-json", default=None)
    q.add_argument("--audit-json", default=None)
    q.add_argument("--config", dest="config_path", default=None)
    q.add_argument("--mods-dir", default=None)
    q.add_argument("--listing", default=None)
    q.add_argument("--mods", default=None, help="comma-separated filenames to plan directly")
    q.add_argument("--json", action="store_true")
    q.set_defaults(func=cmd_plan_rebuild)

    q = sub.add_parser("plan-swap", help="dry-run pack manifest swap plan")
    q.add_argument("--config", dest="config_path", required=True)
    q.add_argument("--replace", action="append", required=True, metavar="OLD=NEW")
    q.add_argument("--packs", default=None)
    q.add_argument("--mods-dir", default=None)
    q.add_argument("--backup-dir", default=None)
    q.add_argument("--clear-moddata", action="store_true")
    q.add_argument("--moddata-dir", default=None)
    q.add_argument("--json", action="store_true")
    q.set_defaults(func=cmd_plan_swap)

    q = sub.add_parser("apply-swap", help="apply a pack swap (dry-run unless --apply)")
    q.add_argument("--config", dest="config_path", required=True)
    q.add_argument("--replace", action="append", required=True, metavar="OLD=NEW")
    q.add_argument("--packs", default=None)
    q.add_argument("--mods-dir", default=None)
    q.add_argument("--backup-dir", default=None)
    q.add_argument("--moddata-dir", default=None)
    q.add_argument("--clear-moddata", action="store_true")
    q.add_argument("--rollback-record", default=None)
    q.add_argument("--allow-missing-new", action="store_true")
    q.add_argument("--apply", action="store_true")
    q.add_argument("--json", action="store_true")
    q.set_defaults(func=cmd_apply_swap)

    q = sub.add_parser("rollback", help="restore manager_config from a rollback record (dry-run unless --apply)")
    q.add_argument("--record", required=True)
    q.add_argument("--apply", action="store_true")
    q.add_argument("--json", action="store_true")
    q.set_defaults(func=cmd_rollback)

    q = sub.add_parser("check-pc", help="read-only coordination lease/process busy check")
    q.add_argument("--coord-db", default=None)
    q.add_argument("--process", action="append", default=None)
    q.add_argument("--label", default="mod-update-watcher")
    q.add_argument("--json", action="store_true")
    q.set_defaults(func=cmd_check_pc)

    q = sub.add_parser("status", help="show stored baseline/state")
    q.add_argument("--state", default=None)
    q.add_argument("--json", action="store_true")
    q.set_defaults(func=cmd_status)

    q = sub.add_parser("live", help="thin live daily runner (web check -> confirm -> post -> rebuild; dry-run unless --apply)")
    _add_metadata_flags(q)
    q.add_argument("--news-url", default=web.DEFAULT_NEWS_URL,
                   help="EA official Madden 27 news/updates page URL (configurable)")
    q.add_argument("--mods-dir", default=None)
    q.add_argument("--builds-dir", default=DEFAULT_BUILDS_DIR)
    q.add_argument("--state", default=None)
    q.add_argument("--report-path", default=None)
    q.add_argument("--listing", default=None)
    q.add_argument("--expected-collectors", default=None)
    q.add_argument("--known-builds", default=DEFAULT_KNOWN_BUILDS)
    q.add_argument("--info-json", default=None,
                   help="injected MmcHarness info receipt (offline replay; skips live probe/lease)")
    q.add_argument("--coord-db", default=None)
    q.add_argument("--process", action="append", default=None)
    q.add_argument("--label", default="mod-update-watcher")
    q.add_argument("--box", default="pc1", choices=("pc1", "pc2"))
    q.add_argument("--lease-ttl", type=int, default=600)
    q.add_argument("--packs", default=None, help="comma-separated pack filter")
    q.add_argument("--apply", action="store_true", help="perform live actions (write state, auto-post, auto-rebuild)")
    q.add_argument("--dry-run", action="store_true", help="explicit dry-run (default; no writes/sends/rebuilds)")
    q.add_argument("--no-post", action="store_true", help="do not auto-post the board QUESTION/ntfy on confirmed")
    q.add_argument("--no-rebuild", action="store_true", help="do not auto-run planned rebuild commands")
    q.add_argument("--json", action="store_true")
    q.set_defaults(func=cmd_live)

    q = sub.add_parser("install-scheduler", help="render reusable new-PC Task Scheduler scaffolding (dry-run; refuses creation)")
    q.add_argument("--dry-run", action="store_true", default=True,
                   help="print what would be created; never writes or registers anything (default)")
    q.add_argument("--apply", action="store_true", help="refused in this build (PC-1 migrating; render only)")
    q.add_argument("--task-name", default=scheduler.DEFAULT_TASK_NAME)
    q.add_argument("--time", default=scheduler.DEFAULT_DAILY_TIME, help="daily HH:MM (24-hour)")
    q.add_argument("--repo-dir", default=scheduler.DEFAULT_REPO_PLACEHOLDER,
                   help="Windows repo path placeholder for the new PC")
    q.add_argument("--wsl-repo-dir", default=None, help="WSL repo path placeholder for the new PC")
    q.add_argument("--distro", default=scheduler.DEFAULT_DISTRO_PLACEHOLDER)
    q.add_argument("--python", default="python3")
    q.add_argument("--label", default="mod-update-watcher")
    q.add_argument("--box", default="pc1", choices=("pc1", "pc2"))
    q.add_argument("--lease-ttl", type=int, default=600)
    q.add_argument("--news-url", default=web.DEFAULT_NEWS_URL)
    q.add_argument("--coord-db", default=scheduler.DEFAULT_COORD_DB_REL)
    q.add_argument("--state", default=scheduler.DEFAULT_STATE_REL)
    q.add_argument("--report-path", default=scheduler.DEFAULT_REPORT_REL)
    q.add_argument("--no-apply-in-task", dest="no_apply_in_task", action="store_true",
                   help="render the task without --apply in its live command")
    q.add_argument("--no-post", action="store_true")
    q.add_argument("--no-rebuild", action="store_true")
    q.add_argument("--json", action="store_true")
    q.set_defaults(func=cmd_install_scheduler)
    return p


def main(argv=None):
    parser = make_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except (swap.SwapError, compat.ManifestError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
