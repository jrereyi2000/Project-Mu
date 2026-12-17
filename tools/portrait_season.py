"""CLI for the seasonal portrait pipeline: plan, run, review, mark, status, migrate
(SEASONAL_PORTRAIT_PLAN.md §2.7, §4, U4).

Thin over ``headshots.portraits.season_runner`` and ``headshots.portraits.season_review``:

    python3 -m tools.portrait_season plan    --season 2035 --snapshot roster.json [--dry-run]
    python3 -m tools.portrait_season run     --season 2035 [--dry-run] [--retry-failed] [--rerun]
    python3 -m tools.portrait_season review  --season 2035 [--out FILE]
    python3 -m tools.portrait_season mark    --season 2035 --key pg1325 --ok|--reject [--attempt NN]
    python3 -m tools.portrait_season status  --season 2035 [--json]
    python3 -m tools.portrait_season migrate --season 2035 [--write-state]

Exit codes: 0 ok, 1 at least one player failed (``run``), 2 usage/config/refusal error (nothing
written: invalid season, unknown key, paid/unsupported backend route, existing plan without
``--force-replan --replan-reason``, unknown mark key/attempt/verdict, ...). Offline only; no DB,
network, paid API, pack build or install.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from headshots.portraits import season_context
from headshots.portraits import season_review
from headshots.portraits import season_runner
from headshots.portraits import season_store

SeasonRunnerError = season_runner.SeasonRunnerError


def _nonnegative_int(value: str) -> int:
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{value!r} is not an integer") from None
    if number < 0:
        raise argparse.ArgumentTypeError(f"{number} is negative; pass zero or more")
    return number


def _nonnegative_float(value: str) -> float:
    try:
        number = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{value!r} is not a number") from None
    if number < 0:
        raise argparse.ArgumentTypeError(f"{number} is negative; pass zero or more")
    return number


def _apply_player_overrides(cfg: dict | None, overrides_arg: str | None,
                            seed_args: list[str] | None) -> dict | None:
    """Merge --player-overrides JSON/file and --seed-override KEY=N into the config."""
    if not overrides_arg and not seed_args:
        return cfg
    merged = dict(cfg or {})
    existing = merged.get("player_overrides")
    overrides = dict(existing) if isinstance(existing, dict) else {}
    if overrides_arg:
        parsed = season_runner.parse_mapping_arg(overrides_arg, label="--player-overrides") or {}
        overrides.update(parsed)
    for raw in seed_args or []:
        text = str(raw)
        if "=" not in text:
            raise SeasonRunnerError(f"--seed-override {raw!r} must be KEY=INTEGER")
        key, value = text.split("=", 1)
        key = key.strip()
        if not key:
            raise SeasonRunnerError(f"--seed-override {raw!r} has an empty key")
        try:
            seed = int(value.strip())
        except ValueError:
            raise SeasonRunnerError(f"--seed-override {raw!r} seed is not an integer") from None
        if seed < 0:
            raise SeasonRunnerError(f"--seed-override {raw!r} seed must be zero or more")
        spec = overrides.get(key) if isinstance(overrides.get(key), dict) else {}
        spec = dict(spec)
        spec["seed"] = seed
        overrides[key] = spec
    merged["player_overrides"] = overrides
    return merged


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m tools.portrait_season",
        description="Seasonal portrait pipeline: plan, run, review, mark, status and appearance-state "
                    "migration (never auto-approves; review and mark stay human).",
    )
    commands = parser.add_subparsers(dest="command", required=True,
                                     metavar="{plan,run,review,mark,status,migrate}")

    plan_cmd = commands.add_parser("plan", help="plan one season and write seasons/<YYYY>/plan.json")
    plan_cmd.add_argument("--season", required=True, metavar="N", help="season year, e.g. 2035")
    plan_cmd.add_argument("--snapshot", required=True, metavar="FILE", help="roster snapshot JSON")
    plan_cmd.add_argument("--personality", default=None, metavar="FILE",
                          help="optional persona rows JSON")
    plan_cmd.add_argument("--config", default=None, metavar="FILE|JSON",
                          help="seasonal policy config as a JSON object or JSON file")
    plan_cmd.add_argument("--player-overrides", default=None, metavar="FILE|JSON",
                          help="per-player seed/style overrides keyed by player_key or pgid")
    plan_cmd.add_argument("--seed-override", action="append", default=None, metavar="KEY=N",
                          help="pin an explicit deterministic seed for one player_key/pgid (repeatable)")
    plan_cmd.add_argument("--only", action="append", default=None, metavar="KEYS",
                          help="only these player keys (comma-separated; repeatable)")
    plan_cmd.add_argument("--limit", type=_nonnegative_int, default=None, metavar="N",
                          help="cap the selected players")
    plan_cmd.add_argument("--route-order", default=None, metavar="ROUTES",
                          help="explicit comma-separated backend route order override (defaults per pass: "
                               "base -> codex,antigravity; edits -> comfyui,antigravity)")
    plan_cmd.add_argument("--dry-run", action="store_true",
                          help="print the plan; write nothing")
    plan_cmd.add_argument("--force-replan", action="store_true",
                          help="replace an existing plan (requires --replan-reason)")
    plan_cmd.add_argument("--replan-reason", default=None, metavar="TEXT",
                          help="why the existing plan is being replaced")

    run_cmd = commands.add_parser("run", help="run the season plan with resume (never approves)")
    run_cmd.add_argument("--season", required=True, metavar="N")
    run_cmd.add_argument("--only", action="append", default=None, metavar="KEYS")
    run_cmd.add_argument("--limit", type=_nonnegative_int, default=None, metavar="N")
    run_cmd.add_argument("--backend", "--route", dest="backend", default=None, metavar="NAME",
                         help="explicit backend route override for every pass (codex, antigravity, comfyui); "
                              "defaults are per-pass: base -> codex/antigravity, edits -> comfyui/antigravity")
    run_cmd.add_argument("--backend-config", default=None, metavar="FILE|JSON",
                         help="backend config as a JSON object or JSON file")
    run_cmd.add_argument("--route-order", default=None, metavar="ROUTES",
                         help="explicit comma-separated backend route order override for every pass")
    run_cmd.add_argument("--config", default=None, metavar="FILE|JSON")
    run_cmd.add_argument("--player-overrides", default=None, metavar="FILE|JSON",
                         help="per-player seed/style overrides (with --no-plan)")
    run_cmd.add_argument("--seed-override", action="append", default=None, metavar="KEY=N",
                         help="pin an explicit player seed (repeatable; with --no-plan)")
    run_cmd.add_argument("--time-budget", type=_nonnegative_float, default=None, metavar="SECONDS",
                         help="stop starting new queued jobs after this many seconds; leftovers are "
                              "recorded deferred for a clean resume")
    run_cmd.add_argument("--dry-run", action="store_true",
                         help="report planned/skipped players; call no backend and write nothing")
    resume_group = run_cmd.add_mutually_exclusive_group()
    resume_group.add_argument("--resume", dest="resume", action="store_true", default=True,
                              help="skip completed attempts for the same plan/prompt/route (default)")
    resume_group.add_argument("--no-resume", dest="resume", action="store_false",
                              help="ignore prior completed attempts and run a new attempt")
    run_cmd.add_argument("--retry-failed", action="store_true",
                         help="retry players whose only prior attempts failed")
    run_cmd.add_argument("--rerun", action="store_true",
                         help="run new attempts even for approved players")
    run_cmd.add_argument("--no-plan", action="store_true",
                         help="build the plan in memory (requires --snapshot) and do not write plan.json")
    run_cmd.add_argument("--snapshot", default=None, metavar="FILE",
                         help="roster snapshot JSON (required with --no-plan)")
    run_cmd.add_argument("--personality", default=None, metavar="FILE",
                         help="optional persona rows JSON (with --no-plan)")

    review_cmd = commands.add_parser("review", help="write the static HTML review sheet")
    review_cmd.add_argument("--season", required=True, metavar="N")
    review_cmd.add_argument("--out", default=None, metavar="FILE",
                            help="output HTML path (default seasons/<YYYY>/review.html)")

    mark_cmd = commands.add_parser("mark", help="record a human ok/reject verdict")
    mark_cmd.add_argument("--season", required=True, metavar="N")
    mark_cmd.add_argument("--key", required=True, metavar="KEY")
    choice = mark_cmd.add_mutually_exclusive_group(required=True)
    choice.add_argument("--ok", dest="verdict", action="store_const", const="ok")
    choice.add_argument("--reject", dest="verdict", action="store_const", const="reject")
    mark_cmd.add_argument("--note", default=None, metavar="TEXT")
    mark_cmd.add_argument("--attempt", default=None, metavar="NN")
    mark_cmd.add_argument("--replace-approved", action="store_true",
                          help="deliberately supersede an already approved year (archives the prior "
                               "approved manifest/image under superseded/; refused if a later season "
                               "depends on it)")

    status_cmd = commands.add_parser("status", help="print season ledger counts and per-key state")
    status_cmd.add_argument("--season", required=True, metavar="N")
    status_cmd.add_argument("--json", action="store_true", help="print JSON")

    migrate_cmd = commands.add_parser(
        "migrate", help="preview (default) or --write-state base appearance_state_v1")
    migrate_cmd.add_argument("--season", default=None, metavar="N")
    migrate_cmd.add_argument("--write-state", action="store_true",
                             help="actually write appearance_state_v1 into base manifests")
    migrate_cmd.add_argument("--config", default=None, metavar="FILE|JSON")
    return parser


def _print_run_report(report) -> None:
    counts = report["counts"]
    mode = "dry-run" if report.get("dry_run") else "live"
    print(f"portrait_season run ({mode}): season {report['season']} · "
          f"planned {counts['planned']} · ran {counts['ran']} · failed {counts['failed']} · "
          f"skipped_approved {counts['skipped_approved']} · "
          f"skipped_resume {counts['skipped_resume']} · "
          f"skipped_failed {counts['skipped_failed']} · "
          f"carry_forward {counts['carry_forward']} · needs_base {counts['needs_base']} · "
          f"unchanged {counts['unchanged']} · blocked {counts['blocked']} · "
          f"ineligible {counts.get('ineligible', 0)} · deferred {counts.get('deferred', 0)}")
    for row in report.get("results") or []:
        line = f"  {row.get('status')} {row.get('key')}"
        if row.get("attempt") is not None:
            line += f" [attempt {row['attempt']}]"
        if row.get("route"):
            line += f" route {row['route']}"
        if row.get("error"):
            line += f" · error: {row['error']}"
        print(line)
    if report.get("run_log"):
        print(f"run log: {report['run_log']}")
    print("Approval stays human: review the sheet, then `python3 -m tools.portrait_season mark "
          f"--season {report['season']} --key <KEY> [--attempt NN] --ok|--reject`.")


def _cmd_plan(args: argparse.Namespace) -> int:
    number = season_store.validate_season(args.season)
    cfg = season_runner.parse_mapping_arg(args.config, label="--config")
    cfg = _apply_player_overrides(cfg, getattr(args, "player_overrides", None),
                                  getattr(args, "seed_override", None))
    if args.personality is not None and not Path(args.personality).expanduser().is_file():
        raise SeasonRunnerError(f"--personality file not found: {args.personality}")
    contexts = season_context.build_contexts(
        args.snapshot, season=number, personality=args.personality,
        user_team=(cfg or {}).get("user_team"))
    plan = season_runner.build_season_plan(
        number,
        contexts,
        config=cfg,
        only=args.only,
        limit=args.limit,
        dry_run=args.dry_run,
        force=args.force_replan,
        replan_reason=args.replan_reason,
        route_order=args.route_order,
    )
    if args.dry_run:
        print(json.dumps(plan, indent=2, sort_keys=True))
    else:
        print(f"wrote {season_store.plan_path(number)}")
        print(f"plan_id: {plan.get('plan_id')}")
        counts = plan.get("counts") or {}
        print("counts: " + ", ".join(f"{key}={value}" for key, value in sorted(counts.items())))
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    number = season_store.validate_season(args.season)
    cfg = season_runner.parse_mapping_arg(args.config, label="--config")
    overrides_arg = getattr(args, "player_overrides", None)
    seed_args = getattr(args, "seed_override", None)
    backend_config = season_runner.parse_mapping_arg(
        args.backend_config, label="--backend-config")
    if args.no_plan:
        if not args.snapshot:
            raise SeasonRunnerError("--no-plan requires --snapshot FILE")
        cfg = _apply_player_overrides(cfg, overrides_arg, seed_args)
        if args.personality is not None and not Path(args.personality).expanduser().is_file():
            raise SeasonRunnerError(f"--personality file not found: {args.personality}")
        contexts = season_context.build_contexts(
            args.snapshot, season=number, personality=args.personality,
            user_team=(cfg or {}).get("user_team"))
        plan = season_runner.build_season_plan(
            number,
            contexts,
            config=cfg,
            only=args.only,
            limit=args.limit,
            dry_run=True,
            route_order=args.route_order,
        )
        report = season_runner.run_season(
            number,
            plan=plan,
            only=args.only,
            limit=args.limit,
            backend=args.backend,
            backend_config=backend_config,
            route_order=args.route_order,
            dry_run=args.dry_run,
            resume=args.resume,
            retry_failed=args.retry_failed,
            rerun=args.rerun,
            config=cfg,
            time_budget=args.time_budget,
        )
    else:
        if args.snapshot is not None:
            raise SeasonRunnerError("--snapshot is only used with --no-plan")
        if overrides_arg or seed_args:
            raise SeasonRunnerError(
                "--player-overrides/--seed-override apply to `plan` (or run --no-plan); "
                "replan with --force-replan to change a saved plan")
        report = season_runner.run_season(
            number,
            only=args.only,
            limit=args.limit,
            backend=args.backend,
            backend_config=backend_config,
            route_order=args.route_order,
            dry_run=args.dry_run,
            resume=args.resume,
            retry_failed=args.retry_failed,
            rerun=args.rerun,
            config=cfg,
            time_budget=args.time_budget,
        )
    _print_run_report(report)
    counts = report["counts"]
    return 1 if (counts.get("failed") or counts.get("skipped_failed")) else 0


def _cmd_review(args: argparse.Namespace) -> int:
    number = season_store.validate_season(args.season)
    path = season_review.build_review_sheet(number, out_path=args.out)
    print(f"wrote {path}")
    return 0


def _cmd_mark(args: argparse.Namespace) -> int:
    number = season_store.validate_season(args.season)
    result = season_review.mark_attempt(
        number, args.key, args.verdict, args.note, attempt=args.attempt,
        replace_approved=bool(getattr(args, "replace_approved", False)))
    if args.verdict == "ok":
        print(f"{result.get('player_key')}: approved attempt {result.get('attempt')} "
              f"season {number} (portrait_sha256={result.get('portrait_sha256')})")
    else:
        print(f"{result.get('player_key')}: rejected attempt {result.get('attempt')} "
              f"season {number} (approved manifest untouched)")
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    report = season_runner.season_status(args.season)
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        plan_label = report["plan_id"] if report["plan_exists"] else "missing"
        print(f"season_status: season {report['season']} · plan {plan_label}")
        counts = report["counts"]
        print("counts: " + ", ".join(f"{key}={value}" for key, value in sorted(counts.items())))
        for key, row in report["players"].items():
            detail = f"  {key}: {row['state']}"
            if row.get("attempts"):
                detail += f" · attempts {row['attempts']} (latest {row.get('latest_attempt')})"
            if row.get("approved_attempt") is not None:
                detail += f" · approved attempt {row['approved_attempt']}"
            if row.get("carry_forward"):
                detail += " · carry_forward"
            if row.get("missing_base"):
                detail += " · missing_base"
            print(detail)
    return 0


def _cmd_migrate(args: argparse.Namespace) -> int:
    number = season_store.validate_season(args.season) if args.season is not None else None
    cfg = season_runner.parse_mapping_arg(args.config, label="--config")
    summary = season_runner.migrate_states(number, write=args.write_state, config=cfg)
    print(f"migrate appearance_state_v1: write={bool(args.write_state)} · "
          f"keys {len(summary['keys'])} · migrated {len(summary['migrated'])} · "
          f"written {len(summary['written'])} · missing_state {len(summary['missing_state'])}")
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "plan":
            return _cmd_plan(args)
        if args.command == "run":
            return _cmd_run(args)
        if args.command == "review":
            return _cmd_review(args)
        if args.command == "mark":
            return _cmd_mark(args)
        if args.command == "status":
            return _cmd_status(args)
        if args.command == "migrate":
            return _cmd_migrate(args)
        raise SeasonRunnerError(f"unknown command {args.command!r}")
    except Exception as exc:  # CLI boundary: report refusals cleanly and exit 2
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        print(f"[portrait_season] {exc}", file=sys.stderr)
        return 2


__all__ = ["main"]

if __name__ == "__main__":
    raise SystemExit(main())
