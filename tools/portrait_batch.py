"""Resumable batch runner for the photo-first portrait chain (P8-15, PORTRAIT_PIPELINE_PLAN U4).

`store.iter_class(class_season)` -> `passes.run_passes(key, ...)` with resume:

    python3 -m tools.portrait_batch run --class-season 2030 [--only KEYS] [--route browser|agy|openai]
        [--backend-config JSON] [--backend NAME] [--dry-run] [--limit N]

The runner walks one draft class in `store.iter_class` order (sorted by `player_key`), runs the recorded
passes (base / age / swap) for every portrait that is not already done, and records each key's outcome:

- **Resume:** a portrait whose manifest carries a non-empty `passes` record and whose folder has a
  `portrait.png` is skipped (`skipped_done`) and never regenerated. A staged canonical cast portrait
  (`cast_stage` / `source_note` under `docs/canonical_profiles/`) with a `portrait.png` is done too and
  is never regenerated over. A portrait missing `portrait.png`, or whose `passes` record is
  empty/missing (an incomplete record), is run again.
- **`--only`:** filters to the named keys; the flag is repeatable and each value may be a comma-separated
  list (`--only pg1,pg2 --only pg3`). An unknown key for the class is reported on stderr and the command
  exits 2 before anything runs or is written.
- **`--limit N`:** caps the batch to the first `N` selected keys (after `--only`), whether those keys
  would run or be skipped as done. `N` must be zero or more; a negative value is a usage error (exit 2).
- **`--route`:** a route recorded through `passes.run_passes(route=...)` so every pass of the portrait
  carries that route. A route must name a registered generator backend (`browser`, `comfyui`,
  `diffusers`, `mock` today, read from `headshots.local.backends._BACKEND_REGISTRY`); the planned paid
  routes `openai` and `agy` have no registered backend yet and are refused (`PortraitBatchError`/exit 2)
  before anything runs. `--route` must match `--backend` (a mismatch is refused too), so a pass is never
  recorded under a route its generator did not run. **When `--route` is omitted, the route is derived
  from the backend** (for example `--backend mock` records `route: mock`, `--backend comfyui` records
  `route: comfyui`); with `--backend ""`/`backend=None` no route is derived and `run_passes` keeps each
  kind's preferred route (`ROUTE_ORDER`).
- **`--backend`:** generator backend name, default `browser` (`BrowserBackend`, the configured external
  command). Must be a registered backend when given. Passed to `run_passes(backend=...)`. Pass
  `--backend ""` or call `run_batch(backend=None)` to let `generate_headshot` read
  `LOCAL_HEADSHOT_BACKEND`/its own default.
- **`--backend-config`:** a JSON object giving generator/backend config (`command`, `out_dir`,
  `timeout`, `profile`, ... for `BrowserBackend`). The value is either a path to a JSON file or an inline
  JSON object (anything starting with `{` is parsed inline; otherwise it is read as a file path). The
  mapping must be an object. It reaches the generator as `config=`: the batch wraps the generator so the
  effective config is the manifest's own `backend_config` (which `passes._backend_config` reads) overlaid
  with this CLI mapping (CLI keys win). With no `--backend-config`, the generator receives exactly the
  `config=` `run_passes` passes (the manifest's own config, unchanged).
- **`--dry-run`:** writes nothing at all - no pass, no manifest change, no `portrait.png`, no run log - and
  never resolves or calls a generator. It prints the plan of keys that would run vs keys already skipped
  as done.

Failures: any exception from a key's run (a `PortraitPassError` naming the failed pass, a missing manifest
or source image, a bad manifest) is recorded for that key in the run log with its error message and the
batch continues to the next key; `run_passes` already restores the failed key's manifest and previous
`portrait.png`. The command exits 1 when at least one key failed, 0 otherwise, and 2 for usage/config
errors (unknown `--only` key, malformed `--backend-config`, invalid arguments).

Run log: every live run writes `<portrait root>/review/batch_<season>_<UTC timestamp>.json` (the root is
`store.portrait_root()`, which honours `MU_PORTRAIT_DIR`; the file sits directly under `review/`, which
`store.iter_class` ignores because it only reads folders with a `manifest.json`). The log carries
`class_season`, `started_at`, `finished_at`, `route`, `backend`, `dry_run`, `counts`
(`planned` = selected keys that needed running, `ran` = keys whose passes completed, `skipped_done` = keys
already done, `failed` = keys whose run raised; live runs satisfy `planned == ran + failed` and
`selected == planned + skipped_done`), and `results` rows `{key, status, passes, error}` where `status`
is `ran`, `skipped_done`, `failed`, or on a dry run `planned`/`skipped_done`. `--dry-run` writes no log.

The batch never approves anything: it never calls `review.mark`/`store.set_qa` and never writes `qa`,
`approved` or `portrait_id`. After a live run it prints a reminder for the human reviewer to build the
review sheet and record the verdicts:

    python3 -m headshots.portraits.review sheet --class-season N
    python3 -m headshots.portraits.review mark --key <key> --ok|--reject [--note "<why>"]

Offline, stdlib + existing headshots code only. The real generator
(`headshots.local.generator.generate_headshot`) is lazy-imported only for a live run without an injected
generator; tests inject a fake through `run_batch(..., generate=fake)` or `main(argv, generate=fake)`.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from headshots.portraits import passes, store

#: Folder inside the portrait tree where review artefacts live; `batch_<season>_<stamp>.json` run logs go
#: here, beside `review.py`'s `class_<season>.html` sheet.
REVIEW_DIR = "review"

#: The generator backend a live batch uses unless `--backend`/`backend=` says otherwise: the configured
#: external command (`BrowserBackend`), the chain's documented route mechanism.
DEFAULT_BACKEND = "browser"

#: Route names the portrait plan names (PORTRAIT_PIPELINE_PLAN §2.7). A route must name a registered
#: generator backend to run: the paid `openai`/`agy` routes have no registered backend yet and are
#: refused before running (audit-cp F9). Registered backends are read from
#: `headshots.local.backends._BACKEND_REGISTRY` (browser, comfyui, diffusers, mock today).
ROUTES = ("browser", "agy", "openai")

#: Result statuses written into the run log's per-key rows.
STATUS_RAN = "ran"
STATUS_SKIPPED = "skipped_done"
STATUS_FAILED = "failed"
STATUS_PLANNED = "planned"


class PortraitBatchError(ValueError):
    """A batch cannot start (unknown `--only` key, malformed `--backend-config`, bad arguments)."""


# --- helpers --------------------------------------------------------------------------------------
def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def reviewer_reminder(season: int) -> str:
    """The reminder printed after a batch: review sheet first, then human verdicts via `mark`."""
    return (
        f"Review stays human: build the review sheet with "
        f"`python3 -m headshots.portraits.review sheet --class-season {int(season)}`, then mark each key with "
        f"`python3 -m headshots.portraits.review mark --key <key> --ok|--reject [--note \"<why>\"]`. "
        "This batch wrote no qa, approval or portrait_id."
    )


def _normalize_only(only: Iterable[str] | str | None) -> list[str] | None:
    """`--only` as an ordered, de-duplicated list of keys (comma lists and repeats both allowed)."""
    if only is None:
        return None
    if isinstance(only, str):
        raw = [only]
    else:
        raw = [str(item) for item in only]
    keys: list[str] = []
    seen: set[str] = set()
    for chunk in raw:
        for part in str(chunk).split(","):
            key = part.strip()
            if key and key not in seen:
                seen.add(key)
                keys.append(key)
    if not keys:
        raise PortraitBatchError("--only gave no portrait keys")
    return keys


def parse_backend_config(value: str | Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Read `--backend-config`: a JSON file path or an inline JSON object, as a `str -> Any` mapping.

    Anything starting with `{` is parsed as inline JSON; anything else is a path to a JSON file. The
    parsed value must be a JSON object.
    """
    if value is None:
        return None
    if isinstance(value, Mapping):
        return dict(value)
    text = str(value).strip()
    if not text:
        raise PortraitBatchError("--backend-config is empty; pass a JSON object or a JSON file path")
    if text.startswith("{"):
        try:
            parsed = json.loads(text)
        except ValueError as exc:
            raise PortraitBatchError(f"--backend-config is not valid inline JSON: {exc}") from None
    else:
        path = Path(text).expanduser()
        try:
            parsed = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise PortraitBatchError(f"--backend-config file not found: {path}") from None
        except (OSError, ValueError) as exc:
            raise PortraitBatchError(f"--backend-config file {path} is not valid JSON: {exc}") from None
    if not isinstance(parsed, dict):
        raise PortraitBatchError(f"--backend-config must be a JSON object mapping, not {type(parsed).__name__}")
    return parsed


def _parse_only_cli(raw: list[str] | None) -> list[str] | None:
    return _normalize_only(raw)


def is_canonical_cast(manifest: Mapping[str, Any]) -> bool:
    """True for a staged canonical cast portrait (never run generative passes over it)."""
    if not hasattr(manifest, "get"):
        return False
    stage = manifest.get("cast_stage")
    if isinstance(stage, str) and stage.strip():
        return True
    note = manifest.get("source_note")
    if isinstance(note, str):
        normalized = note.replace("\\", "/")
        if "docs/canonical_profiles/" in normalized:
            return True
    return False


def is_done(key: str, manifest: Mapping[str, Any]) -> bool:
    """True when a portrait is complete: a `portrait.png` on disk plus a non-empty `passes` record or
    a staged canonical cast marker (`cast_stage`/canonical `source_note`)."""
    if not (store.portrait_dir(key) / passes.PORTRAIT_NAME).is_file():
        return False
    if is_canonical_cast(manifest):
        return True
    recorded = manifest.get("passes") if hasattr(manifest, "get") else None
    return isinstance(recorded, list) and bool(recorded)


def _wrap_generator(generate: Callable, backend_config: Mapping[str, Any] | None) -> Callable:
    """Overlay the CLI's backend config on the manifest's config, preserving `_backend_config` semantics.

    `passes.run_passes` resolves the manifest's own `backend_config` and calls the generator with
    `config=`. With no CLI config the generator is returned untouched; with one, the effective config is
    the manifest's config (if any) overlaid with the CLI mapping, so CLI keys win.
    """
    if backend_config is None:
        return generate

    def wrapped(*, prompt, ref_image=None, backend=None, config=None):
        merged = dict(config) if isinstance(config, Mapping) else {}
        merged.update(backend_config)
        return generate(prompt=prompt, ref_image=ref_image, backend=backend, config=merged)

    return wrapped


def _resolve_generator(generate: Callable | None, backend_config: Mapping[str, Any] | None) -> Callable:
    if generate is None:
        from headshots.local.generator import generate_headshot as generate
    return _wrap_generator(generate, backend_config)


def _planned_passes(plan: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The compact pass rows a dry run reports for a planned key (no prompt text, no sha)."""
    rows: list[dict[str, Any]] = []
    for step in plan:
        entry: dict[str, Any] = {"kind": step.get("kind")}
        if "years" in step:
            entry["years"] = step["years"]
        entry["route"] = step.get("route")
        rows.append(entry)
    return rows


def _manifest_passes(key: str) -> list[Any]:
    """The key's current recorded passes, or `[]` when the manifest cannot be read."""
    try:
        recorded = store.load(key).get("passes")
    except (OSError, ValueError):
        return []
    return recorded if isinstance(recorded, list) else []


def _run_log_path(season: int, started: datetime) -> Path:
    """`<portrait root>/review/batch_<season>_<UTC stamp>.json`, suffixed if the same second recurs."""
    review = store.portrait_root() / REVIEW_DIR
    stamp = started.strftime("%Y%m%dT%H%M%SZ")
    candidate = review / f"batch_{season}_{stamp}.json"
    counter = 1
    while candidate.exists():
        candidate = review / f"batch_{season}_{stamp}_{counter}.json"
        counter += 1
    return candidate


def _write_json_atomic(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    os.replace(temp, path)


def _registered_backends() -> tuple[str, ...]:
    """The registered generator backend names (read live so `register_backend` is reflected)."""
    from headshots.local import backends
    return tuple(sorted(backends._BACKEND_REGISTRY))


def _validate_route_backend(route: str | None, backend: str | None) -> tuple[str | None, str | None]:
    """Normalize/check `--route`/`--backend` and derive the route when omitted (audit-cp F9).

    A route or backend must name a registered backend (a paid `openai`/`agy` route has none and is
    refused before running). With `route` omitted, the route is derived from `backend` (so
    `backend="mock"` records `route="mock"` instead of mislabelling it `browser`). An explicit
    route must match an explicit backend.
    """
    registered = _registered_backends()
    route_name = str(route).strip().lower() if route not in (None, "") else None
    backend_name = str(backend).strip().lower() if backend not in (None, "") else None
    if route_name is not None:
        if route_name not in ROUTES and route_name not in registered:
            known = sorted(set(ROUTES) | set(registered))
            raise PortraitBatchError(f"unknown --route {route!r}; routes are {', '.join(known)}")
        if route_name not in registered:
            raise PortraitBatchError(
                f"--route {route_name!r} has no registered backend (registered: "
                f"{', '.join(registered)}); refusing to record a route that cannot run")
        if backend_name is None:
            backend_name = route_name
        elif backend_name != route_name:
            raise PortraitBatchError(
                f"--route {route_name!r} does not match --backend {backend!r}; pass "
                f"--backend {route_name!r} (or drop --route) so the recorded route names the backend "
                "that ran")
        return route_name, backend_name
    if backend_name is None:
        return None, None
    if backend_name not in registered:
        raise PortraitBatchError(
            f"--backend {backend_name!r} has no registered backend (registered: "
            f"{', '.join(registered)}); cannot derive a route for it")
    return backend_name, backend_name


# --- the batch ------------------------------------------------------------------------------------
def run_batch(class_season: int | str, *, only: Iterable[str] | str | None = None, route: str | None = None,
              backend: str | None = DEFAULT_BACKEND, backend_config: Mapping[str, Any] | str | None = None,
              dry_run: bool = False, limit: int | None = None,
              generate: Callable | None = None) -> dict[str, Any]:
    """Run the portrait passes for one class with resume, recording failures per key.

    Args:
        class_season: the draft class season, e.g. 2030.
        only: optional key filter (a comma-separated string, a list, or a mix); unknown keys refuse the
            whole batch before anything runs.
        route: passed to `passes.run_passes(route=...)` for every pass; `None` keeps each kind's
            preferred `ROUTE_ORDER` route.
        backend: generator backend name passed to `passes.run_passes(backend=...)` (default `browser`).
        backend_config: a mapping, inline JSON string, or JSON file path; overlaid on the manifest's own
            `backend_config` and passed to the generator as `config=`.
        dry_run: classify and plan every selected key without running a pass, touching any manifest,
            writing any portrait, resolving a generator, or writing a run log.
        limit: cap the selected keys (after `--only`) to the first `limit`; negative is refused.
        generate: generator callable (`generate(prompt=..., ref_image=..., backend=..., config=...) ->
            PNG bytes`), injected by tests; `None` lazy-imports `generate_headshot` for a live run only.

    Returns:
        The run report (`class_season`, `route`, `backend`, `dry_run`, `started_at`, `finished_at`,
        `counts`, `results`, `run_log`, `reviewer_reminder`). For a live run it is also written to the
        JSON run log.
    """
    try:
        season = int(class_season)
    except (TypeError, ValueError):
        raise PortraitBatchError(f"class season {class_season!r} is not a number") from None
    if limit is not None:
        try:
            limit = int(limit)
        except (TypeError, ValueError):
            raise PortraitBatchError(f"--limit {limit!r} is not a number") from None
        if limit < 0:
            raise PortraitBatchError(f"--limit must be zero or more, not {limit}")
    only_keys = _normalize_only(only)
    config = parse_backend_config(backend_config)
    route, backend = _validate_route_backend(route, backend)

    rows = store.iter_class(season)
    class_keys = [str(row["player_key"]) for row in rows]
    if only_keys is not None:
        unknown = [key for key in only_keys if key not in set(class_keys)]
        if unknown:
            raise PortraitBatchError(
                f"unknown portrait key(s) for the {season} class: {', '.join(unknown)}")
        wanted = set(only_keys)
        rows = [row for row in rows if str(row["player_key"]) in wanted]
    if limit is not None:
        rows = rows[:limit]

    started = datetime.now(timezone.utc)
    started_at = started.replace(microsecond=0).isoformat().replace("+00:00", "Z")
    results: list[dict[str, Any]] = []
    planned = ran = skipped = failed = 0

    if dry_run:
        for row in rows:
            key = str(row["player_key"])
            if is_done(key, row):
                skipped += 1
                results.append({"key": key, "status": STATUS_SKIPPED, "passes": row.get("passes") or [],
                                "error": None})
                continue
            planned += 1
            error = None
            planned_passes: list[dict[str, Any]] = []
            try:
                plan_result = passes.run_passes(key, route=route, dry_run=True)
                planned_passes = _planned_passes(plan_result.get("plan") or [])
            except Exception as exc:                      # a dry run reports a broken row, never writes
                error = f"{type(exc).__name__}: {exc}"
            results.append({"key": key, "status": STATUS_PLANNED, "passes": planned_passes, "error": error})
        finished_at = _utc_now()
        return {
            "class_season": season,
            "route": route,
            "backend": backend,
            "dry_run": True,
            "started_at": started_at,
            "finished_at": finished_at,
            "counts": {"planned": planned, "ran": 0, "skipped_done": skipped, "failed": 0},
            "results": results,
            "run_log": None,
            "reviewer_reminder": reviewer_reminder(season),
        }

    generator = _resolve_generator(generate, config)
    for row in rows:
        key = str(row["player_key"])
        if is_done(key, row):
            skipped += 1
            results.append({"key": key, "status": STATUS_SKIPPED, "passes": row.get("passes") or [],
                            "error": None})
            continue
        planned += 1
        try:
            result = passes.run_passes(key, route=route, backend=backend, generate=generator)
        except Exception as exc:                          # one key's failure never stops the class
            failed += 1
            results.append({"key": key, "status": STATUS_FAILED, "passes": _manifest_passes(key),
                            "error": f"{type(exc).__name__}: {exc}"})
            continue
        ran += 1
        results.append({"key": key, "status": STATUS_RAN, "passes": result.get("passes") or [],
                        "error": None})

    finished_at = _utc_now()
    report: dict[str, Any] = {
        "class_season": season,
        "route": route,
        "backend": backend,
        "dry_run": False,
        "started_at": started_at,
        "finished_at": finished_at,
        "counts": {"planned": planned, "ran": ran, "skipped_done": skipped, "failed": failed},
        "results": results,
        "run_log": None,
        "reviewer_reminder": reviewer_reminder(season),
    }
    log_path = _run_log_path(season, started)
    report["run_log"] = str(log_path)
    _write_json_atomic(log_path, report)
    return report


# --- CLI ------------------------------------------------------------------------------------------
def _nonnegative_int(value: str) -> int:
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{value!r} is not an integer") from None
    if number < 0:
        raise argparse.ArgumentTypeError(f"{number} is negative; pass zero or more")
    return number


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m tools.portrait_batch",
        description="Resumable batch runner for the photo-first portrait chain: runs the recorded passes "
                    "for one draft class (never approves; review stays human).",
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="{run}")

    run = commands.add_parser("run", help="run the portrait passes for one draft class with resume")
    run.add_argument("--class-season", type=int, required=True, metavar="N",
                     help="the draft class season, e.g. 2030")
    run.add_argument("--only", action="append", default=None, metavar="KEYS",
                     help="only these player keys (comma-separated; repeatable); an unknown key exits 2")
    run.add_argument("--route", default=None, metavar="NAME",
                     help="route recorded for every pass; must name a registered backend and match "
                          "--backend; omitted, it is derived from --backend (openai/agy are refused "
                          "until a backend is registered)")
    run.add_argument("--backend", default=DEFAULT_BACKEND, metavar="NAME",
                     help=f"generator backend name (default: {DEFAULT_BACKEND}; empty = generator default)")
    run.add_argument("--backend-config", default=None, metavar="JSON",
                     help="backend/generator config as a JSON object or a path to a JSON file; overlaid "
                          "on each manifest's own backend_config")
    run.add_argument("--dry-run", action="store_true",
                     help="print which keys would run vs are already done; write nothing and call no generator")
    run.add_argument("--limit", type=_nonnegative_int, default=None, metavar="N",
                     help="cap the batch to the first N selected keys")
    return parser


def _print_report(report: Mapping[str, Any]) -> None:
    season = report["class_season"]
    counts = report["counts"]
    route = report.get("route") or "default"
    backend = report.get("backend") or "env"
    mode = "dry-run" if report.get("dry_run") else "live"
    print(f"portrait_batch ({mode}): class {season} · route {route} · backend {backend} · "
          f"planned {counts['planned']} · ran {counts['ran']} · "
          f"skipped_done {counts['skipped_done']} · failed {counts['failed']}")
    for row in report.get("results") or []:
        status = row.get("status")
        label = "would run" if (report.get("dry_run") and status == STATUS_PLANNED) else status
        recorded = row.get("passes") or []
        kinds = []
        for entry in recorded:
            if isinstance(entry, Mapping):
                kind = str(entry.get("kind") or "pass")
                if entry.get("years") is not None:
                    kind = f"{kind} ({entry['years']}y)"
                kinds.append(kind)
            else:
                kinds.append(str(entry))
        detail = f" [{', '.join(kinds)}]" if kinds else ""
        line = f"  {label} {row.get('key')}{detail}"
        if row.get("error"):
            line += f" · error: {row['error']}"
        print(line)
    if report.get("run_log"):
        print(f"run log: {report['run_log']}")
    if report.get("reviewer_reminder"):
        print(report["reviewer_reminder"])


def main(argv: list[str] | None = None, *, generate: Callable | None = None) -> int:
    """CLI entry point. Exit codes: 0 ok, 1 at least one key failed, 2 usage/config error."""
    args = _parser().parse_args(argv)
    try:
        backend = args.backend if args.backend not in (None, "") else None
        report = run_batch(
            args.class_season,
            only=_parse_only_cli(args.only),
            route=args.route,
            backend=backend,
            backend_config=args.backend_config,
            dry_run=args.dry_run,
            limit=args.limit,
            generate=generate,
        )
    except PortraitBatchError as exc:
        print(f"[portrait_batch] {exc}", file=sys.stderr)
        return 2
    _print_report(report)
    return 1 if report["counts"]["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "DEFAULT_BACKEND",
    "REVIEW_DIR",
    "ROUTES",
    "STATUS_FAILED",
    "STATUS_PLANNED",
    "STATUS_RAN",
    "STATUS_SKIPPED",
    "PortraitBatchError",
    "is_done",
    "main",
    "parse_backend_config",
    "reviewer_reminder",
    "run_batch",
]
