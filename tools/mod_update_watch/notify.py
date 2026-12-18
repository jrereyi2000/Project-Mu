"""Notification composition and gated board/ntfy hooks.

Detection messages are **composed** on every confirmed update and only sent when a caller passes
``dry_run=False`` (CLI ``--post`` after ``--apply`` or an explicit live hook). Board posts go
through ``tools.agent_board_post`` (never a raw append); ntfy uses ``pipeline.notify``.
"""
from __future__ import annotations

import json
import subprocess

from tools.mod_update_watch import MODEL_ID, ROOT, WATCHER_LABEL

DEFAULT_RECIPIENTS = "jr, orchestrator-19"


def compose_detection_message(classification, report, *, baseline=None, recipients=DEFAULT_RECIPIENTS,
                              web_update=None):
    """Build a board QUESTION (detection + planned recovery) and an ntfy payload."""
    report = report or {}
    build = report.get("build") or {}
    old = (baseline or {}).get("game_build") or classification.get("old_game_build")
    new = build.get("new_build") or classification.get("game_build")
    audit = report.get("audit") or {}
    asum = audit.get("summary") or {}
    replan = report.get("rebuild_plan") or {}
    swap_plan = report.get("swap_plan") or {}
    lines = [
        f"Madden update detected by {WATCHER_LABEL}: build {old} -> {new}.",
        "",
    ]
    if web_update:
        wu_title = web_update.get("title") or "Title Update"
        wu_date = web_update.get("date") or web_update.get("date_raw") or "date unknown"
        wu_url = web_update.get("url") or ""
        lines.append(f"EA news Title Update post: {wu_title} ({wu_date}) {wu_url}".rstrip())
        lines.append("")
    lines += [
        "Signals: " + "; ".join(classification.get("reasons") or []),
        f"Target build: {new}; cache_build: {build.get('cache_build')}; "
        f"fingerprint: {build.get('fingerprint')}; ebx_readable: {build.get('ebx_readable')}",
        "",
        "Mod compatibility audit (offline): "
        f"{asum.get('packs', 0)} packs, {asum.get('unique_enabled_mods', 0)} unique enabled mods; "
        f"verdicts {json.dumps(asum.get('verdict_counts') or {}, sort_keys=True)}.",
    ]
    if asum.get("broken"):
        lines.append("Broken: " + ", ".join(asum["broken"]))
    if asum.get("rebuild_required"):
        lines.append("Rebuild required: " + ", ".join(asum["rebuild_required"]))
    if asum.get("stale"):
        lines.append("Stale (header build differs): " + ", ".join(asum["stale"]))
    inv = audit.get("mu_test_invariant") or {}
    if inv.get("ok") is not None:
        lines.append(f"Mu Test = Mu Base + one mod invariant: {'OK' if inv.get('ok') else inv.get('reason')}")
    lines.append("")
    lines.append("Rebuild plan (recipes, dry-run; includes Mu-owned and third-party mods with a readable "
                 "recipe; old .fbmod files never overwritten):")
    rebuilds = replan.get("rebuilds") or []
    if rebuilds:
        for r in rebuilds:
            owner = r.get("owner") or ("mu" if str(r.get("mod") or r.get("old_mod") or "").startswith("Mu_")
                                       else "third_party")
            lines.append(
                f"- [{owner}] {r.get('mod') or r.get('old_mod')} -> {r.get('new_mod')} "
                f"(slug {r.get('new_slug')}); commands: {'; '.join(r.get('commands') or [])}"
            )
            if r.get("blocked"):
                lines.append(f"  blocked: {r['blocked']}")
    else:
        lines.append("- none planned (no stale/broken mod matched a readable recipe)")
    manual = replan.get("manual") or []
    if manual:
        lines.append("Decisions for JR (no readable recipe):")
        for m in manual:
            lines.append(f"- {m.get('mod')} [{m.get('owner')}, {m.get('verdict')}]: "
                         f"{'; '.join(m.get('options') or [])}")
    lines.append("")
    if swap_plan and swap_plan.get("changes") is not None:
        lines.append(
            "Pack swap plan (dry-run): packs touched "
            f"{', '.join(swap_plan.get('packs_touched') or []) or 'none'}; "
            f"{len(swap_plan.get('changes') or [])} entry change(s); backup -> {swap_plan.get('backup_path')}"
        )
        lines.append("Mu Test invariant after swap: "
                     f"{(swap_plan.get('mu_test_invariant_after') or {}).get('reason')}")
    lines.append("")
    lines.append("Safe automated steps (offline, no game launch):")
    for step in report.get("safe_steps") or []:
        lines.append(f"- {step}")
    lines.append("Steps needing JR / the PC:")
    for step in report.get("jr_steps") or []:
        lines.append(f"- {step}")
    lines.append("")
    question = report.get("question") or (
        "After the MMC SDK/cache is refreshed (and after JR clears any third-party mod decisions), "
        "run the rebuild commands, review the dry-run swap, apply it with --apply, then verify the "
        "packs live through the elevated Task Scheduler launch. Reply with the new build baseline "
        "acceptance or any mod to disable."
    )
    lines.append("Question: " + question)
    body = "\n".join(lines)
    message = {
        "kind": "QUESTION",
        "to": recipients,
        "label": WATCHER_LABEL,
        "model": MODEL_ID,
        "body": body,
        "re": "M-5392",
    }
    ntfy = {
        "title": f"Madden update detected: build {old} -> {new}",
        "message": (f"Build {old} -> {new}; {asum.get('unique_enabled_mods', 0)} mods audited; "
                    f"broken={len(asum.get('broken') or [])}, rebuild_required="
                    f"{len(asum.get('rebuild_required') or [])}. Plan ready; JR/PC steps required."),
        "priority": "high",
        "tags": ("warning", "video_game"),
    }
    return {"message": message, "ntfy": ntfy}


def compose_sdk_blocked_message(classification, *, baseline=None, posted_update=None,
                                recipients=DEFAULT_RECIPIENTS):
    """Board QUESTION when the update is confirmed/posted but SDK/cache blocks a rebuild (Q3).

    The watcher never launches Madden or clicks MMC: JR does the vanilla launch + MMC Update Profile
    SDK click, then the next daily run retries confirmation/rebuild.
    """
    status = classification.get("status")
    baseline = baseline or {}
    body_lines = [
        f"Madden update watcher needs JR's MMC SDK/cache step before rebuilding (status {status}).",
        "",
        f"Baseline build: {baseline.get('game_build')}; "
        f"classification: {status}; reasons: {'; '.join(classification.get('reasons') or [])}",
    ]
    if posted_update:
        body_lines.append(
            f"EA news Title Update post: {posted_update.get('title')} "
            f"({posted_update.get('date') or posted_update.get('date_raw') or 'date unknown'}) "
            f"{posted_update.get('url') or ''}".rstrip())
    body_lines += [
        "",
        "No rebuild was run and the watcher did not launch Madden or click MMC.",
        "JR step: launch Madden 27 once vanilla through EA Desktop, open MMC Mod Manager's "
        "'Update Profile SDK' window and click Next; then let the next daily watcher run retry "
        "(or run a tick when the PC is free).",
        "",
        "Question: please do the vanilla EA Desktop launch + MMC Update Profile SDK click (or reply "
        "with how you want to proceed); the watcher will re-check MmcHarness info on its next run.",
    ]
    message = {
        "kind": "QUESTION",
        "to": recipients,
        "label": WATCHER_LABEL,
        "model": MODEL_ID,
        "body": "\n".join(body_lines),
        "re": "M-5392",
    }
    ntfy = {
        "title": f"Madden watcher: {status} — JR SDK/cache step needed",
        "message": (f"Madden update classification {status}; rebuild paused until the MMC Update Profile "
                    "SDK/cache is refreshed (vanilla launch + Next). No game launch by watcher."),
        "priority": "high",
        "tags": ("warning", "video_game"),
    }
    return {"message": message, "ntfy": ntfy}


def compose_hint_message(classification, *, baseline=None, recipients=DEFAULT_RECIPIENTS):
    hints = ", ".join(classification.get("hints") or [])
    body = (
        f"Madden update hint (not confirmed) from {WATCHER_LABEL}: {hints}. "
        f"Baseline build {(baseline or {}).get('game_build')}. "
        "Local metadata moved, but only MmcHarness info confirms an update; the watcher will refresh "
        "it when the PC is free (no action taken)."
    )
    return {
        "message": {"kind": "NOTICE", "to": recipients, "label": WATCHER_LABEL,
                    "model": MODEL_ID, "body": body, "re": "M-5392"},
        "ntfy": None,
    }


def send_board_message(message, *, dry_run=True, runner=None):
    """Post a composed message through agent_board_post. Dry-run never touches the board."""
    if dry_run:
        return {"sent": False, "dry_run": True, "kind": message.get("kind"), "to": message.get("to"),
                "body": message.get("body")}
    if runner is not None:
        return runner(message)
    cmd = [
        "python3", "-m", "tools.agent_board_post",
        "--label", message.get("label") or WATCHER_LABEL,
        "--model", message.get("model") or MODEL_ID,
        "--kind", message.get("kind") or "QUESTION",
        "--to", message.get("to") or DEFAULT_RECIPIENTS,
        "--body", "-",
    ]
    if message.get("re"):
        cmd += ["--re", str(message["re"])]
    proc = subprocess.run(cmd, input=message.get("body") or "", text=True, capture_output=True, cwd=ROOT)
    return {"sent": proc.returncode == 0, "returncode": proc.returncode,
            "stdout": (proc.stdout or "").strip(), "stderr": (proc.stderr or "").strip()}


def send_ntfy(payload, *, dry_run=True, runner=None):
    if not payload:
        return {"sent": False, "dry_run": dry_run, "skipped": "no payload"}
    if dry_run:
        return {"sent": False, "dry_run": True, "payload": payload}
    if runner is not None:
        return runner(payload)
    from pipeline import notify as pipeline_notify
    ok = pipeline_notify.notify(payload.get("message") or "", title=payload.get("title") or "Project Mu",
                                priority=payload.get("priority") or "default",
                                tags=payload.get("tags") or ())
    return {"sent": bool(ok), "dry_run": False}
