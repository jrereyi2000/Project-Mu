"""Resumable per-season portrait planner and runner
(SEASONAL_PORTRAIT_PLAN.md §2.2, §2.7, §4, U4).

Two entry points shape the whole seasonal loop, and neither one ever approves a portrait:

``build_season_plan(season, contexts, ...)``
    Plans every player in ``contexts`` (from ``season_context.build_contexts``) through the pure
    deterministic ``season_policy.plan_player``, adopting each player's base ``appearance_state_v1`` or
    the previous approved season's ``appearance_after`` as the state before this season. The rendered
    pass prompts, seed, planned state before/after, passes, eligibility flags and the season route
    order are written atomically to ``data/portraits/seasons/<YYYY>/plan.json`` unless ``dry_run``.
    An existing plan is refused unless ``force=True`` with an explicit ``replan_reason``; a replan
    records a new ``plan_id`` and never silently changes the prior plan.

``run_season(season, ...)``
    Walks the plan's players in order. Approved season manifests are skipped unless ``rerun``;
    successful attempts for the same plan hash, prompt and route are skipped on resume; failed
    attempts are retried only with ``retry_failed`` (or ``rerun``/``resume=False``); unchanged
    players with a prior approved season are carried forward through
    ``season_store.record_carry_forward`` with no generation call. Every generated pass chain is
    recorded atomically through ``season_store.save_attempt`` with full route/backend/model/prompt
    hash/seed/config hash/reference hash provenance. A failed pass records an error attempt (when a
    valid fallback image exists) and moves to the next player; live runs write a ``run_<UTC>.json``
    log via ``season_store.write_run_log``. Nothing here sets ``approved`` or changes ``portrait_id``.

Offline, stdlib + Pillow + existing seasonal modules only: no DB, network, paid API, pack or install
code is imported or called.
"""
from __future__ import annotations

import copy
import hashlib
import io
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

from PIL import Image

from headshots.portraits import season_backends
from headshots.portraits import season_context
from headshots.portraits import season_policy
from headshots.portraits import season_prompts
from headshots.portraits import season_store
from headshots.portraits import store
from headshots.local.donors import normalize_team

#: Recorded in every plan.json and run log.
PLAN_KIND = "season_plan"
PLAN_SCHEMA_VERSION = 1
RUN_LOG_KIND = "season_run"
DEFAULT_SIZE = (896, 1152)

#: Per-player result statuses written into the run log and returned in the report.
STATUS_RAN = "ran"
STATUS_PLANNED = "planned"
STATUS_SKIPPED_APPROVED = "skipped_approved"
STATUS_SKIPPED_RESUME = "skipped_resume"
STATUS_SKIPPED_FAILED = "skipped_failed"
STATUS_FAILED = "failed"
STATUS_CARRY_FORWARD = "carry_forward"
STATUS_NEEDS_BASE = "needs_base"
STATUS_UNCHANGED = "unchanged"
STATUS_BLOCKED = "blocked"
STATUS_INELIGIBLE = "ineligible"
STATUS_DEFERRED = "deferred"

#: Pass priorities inside the persistent per-season backlog queue (JR M-5319):
#: required due edits (jersey swap / one-time age-up) first, optional style edits later.
REQUIRED_PASS_KINDS = ("jersey", "age_up")
OPTIONAL_STYLE_PASS_KINDS = ("hair", "facial_hair", "jewelry")


class SeasonRunnerError(ValueError):
    """A seasonal plan/run/status request was refused before any write."""


# --- small helpers --------------------------------------------------------------------------------
def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _normalize_only(only: Iterable[str] | str | None) -> list[str] | None:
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
        raise SeasonRunnerError("--only gave no player keys")
    return keys


def _normalize_limit(limit: int | str | None) -> int | None:
    if limit is None:
        return None
    if isinstance(limit, bool):
        raise SeasonRunnerError("--limit must be zero or more")
    try:
        value = int(limit)
    except (TypeError, ValueError):
        raise SeasonRunnerError(f"--limit {limit!r} is not a number") from None
    if value < 0:
        raise SeasonRunnerError(f"--limit must be zero or more, not {value}")
    return value


def _normalize_time_budget(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise SeasonRunnerError("--time-budget must be zero or more seconds")
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        raise SeasonRunnerError(f"--time-budget {value!r} is not a number") from None
    if seconds < 0:
        raise SeasonRunnerError(f"--time-budget must be zero or more, not {seconds}")
    return seconds


def parse_mapping_arg(value: Any, *, label: str) -> dict[str, Any] | None:
    """Read a JSON object or a path to a JSON object file (``--config``/``--backend-config``)."""
    if value is None:
        return None
    if isinstance(value, Mapping):
        return copy.deepcopy(dict(value))
    text = str(value).strip()
    if not text:
        raise SeasonRunnerError(f"{label} is empty; pass a JSON object or a JSON file path")
    if text.startswith("{"):
        try:
            parsed = json.loads(text)
        except ValueError as exc:
            raise SeasonRunnerError(f"{label} is not valid inline JSON: {exc}") from None
    else:
        path = Path(text).expanduser()
        try:
            parsed = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise SeasonRunnerError(f"{label} file not found: {path}") from None
        except (OSError, ValueError) as exc:
            raise SeasonRunnerError(f"{label} file {path} is not valid JSON: {exc}") from None
    if not isinstance(parsed, dict):
        raise SeasonRunnerError(f"{label} must be a JSON object, not {type(parsed).__name__}")
    return parsed


def _validate_route_order(route_order: Any) -> list[str]:
    if route_order is None:
        return list(season_policy.ROUTE_ORDER)
    if isinstance(route_order, str):
        raw: list[str] = []
        for chunk in route_order.split(","):
            item = chunk.strip()
            if item:
                raw.append(item)
    else:
        raw = [str(item).strip() for item in route_order]
    names: list[str] = []
    seen: set[str] = set()
    for name in raw:
        if not name:
            continue
        valid = season_backends.validate_backend_name(name)
        if valid not in seen:
            seen.add(valid)
            names.append(valid)
    if not names:
        raise SeasonRunnerError("route_order must name at least one backend route")
    return names


def _resolve_path(path_value: Any) -> Path | None:
    if path_value in (None, ""):
        return None
    path = Path(str(path_value))
    candidates = [path]
    if not path.is_absolute():
        candidates.append(store.REPO_ROOT / path)
    for candidate in candidates:
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            continue
    return None


def _is_valid_png(data: Any) -> bool:
    if not isinstance(data, (bytes, bytearray)) or not bytes(data):
        return False
    raw = bytes(data)
    if not season_store.is_png_bytes(raw):
        return False
    try:
        with Image.open(io.BytesIO(raw)) as image:
            if image.format != "PNG":
                return False
            image.verify()
    except Exception:
        return False
    return True


def _ensure_png(data: Any) -> bytes:
    if not _is_valid_png(data):
        raise ValueError("backend returned empty, non-PNG or invalid PNG image bytes")
    return bytes(data)


def _base_ref_and_bytes(key: str) -> tuple[dict[str, Any], bytes | None]:
    reference = season_store.base_reference(key)
    if not reference.get("available"):
        return reference, None
    path = _resolve_path(reference.get("path"))
    if path is None:
        return {**reference, "available": False, "reason": "needs_base"}, None
    try:
        return reference, path.read_bytes()
    except OSError:
        return {**reference, "available": False, "reason": "needs_base"}, None


def _prior_and_bytes(key: str, season: int) -> tuple[dict[str, Any] | None, bytes | None]:
    prior = season_store.prior_approved(key, season)
    if prior is None:
        return None, None
    try:
        prior_season = season_store.validate_season(prior.get("season"))
    except ValueError:
        return prior, None
    image_path = season_store.season_portrait_path(key, prior_season)
    if not image_path.is_file():
        return prior, None
    try:
        return prior, image_path.read_bytes()
    except OSError:
        return prior, None


def _prior_state(key: str, season: int) -> Any:
    """State before this season: previous approved season's appearance_after, else base state."""
    prior = season_store.prior_approved(key, season)
    if prior is not None:
        return prior
    return season_store.get_appearance_state(key)


def _context_key(context: Mapping[str, Any]) -> str | None:
    key = context.get("player_key")
    if key is None or key == "":
        return None
    try:
        return season_store.validate_key(key)
    except ValueError:
        return None


def _enrich_context(context: Mapping[str, Any], season: int) -> dict[str, Any]:
    if not isinstance(context, Mapping):
        raise SeasonRunnerError("each context must be a mapping")
    ctx = copy.deepcopy(dict(context))
    raw_key = ctx.get("player_key")
    key = _context_key(ctx)
    ctx["needs_key"] = key is None
    if key is None:
        ctx["needs_base"] = True
        ctx["blocked"] = True
        return ctx
    ctx["player_key"] = key
    reference, _ = _base_ref_and_bytes(key)
    available = bool(reference.get("available"))
    ctx["needs_base"] = not available
    if available:
        if not ctx.get("base"):
            ctx["base"] = reference.get("path")
        if not ctx.get("base_source_kind"):
            ctx["base_source_kind"] = reference.get("source_kind")
        if isinstance(ctx.get("reasons"), list):
            ctx["reasons"] = [reason for reason in ctx["reasons"] if reason != "base_missing"]
    ctx.setdefault("season", season)
    return ctx


def _player_plan_hash(record: Mapping[str, Any]) -> str:
    fields = {
        name: record.get(name)
        for name in (
            "player_key", "season", "seed", "config_hash", "context_hash",
            "appearance_before", "appearance_after", "plan", "passes", "prompts",
            "rendered_prompts", "route_order",
        )
    }
    return hashlib.sha256(_canonical_json(fields).encode("utf-8")).hexdigest()


def _combined_prompt_sha(rendered: Sequence[Mapping[str, Any]]) -> str:
    shas = [str(entry.get("prompt_sha256") or "") for entry in rendered]
    if not shas:
        return hashlib.sha256(b"").hexdigest()
    if len(shas) == 1:
        return shas[0]
    return hashlib.sha256("\n".join(shas).encode("utf-8")).hexdigest()


def _plan_digest(payload: Mapping[str, Any]) -> str:
    stable = {
        name: value
        for name, value in payload.items()
        if name not in {"plan_id", "replan", "replan_reason", "created_at", "updated_at"}
    }
    return hashlib.sha256(_canonical_json(stable).encode("utf-8")).hexdigest()


def _plan_counts(records: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    return {
        "planned": len(records),
        "eligible": sum(1 for r in records if r.get("eligible")),
        "ineligible": sum(1 for r in records if r.get("ineligible")),
        "needs_base": sum(1 for r in records if r.get("needs_base")),
        "needs_pgid": sum(1 for r in records if r.get("needs_pgid")),
        "needs_key": sum(1 for r in records if r.get("needs_key")),
        "blocked": sum(1 for r in records if r.get("blocked")),
        "carry_forward": sum(1 for r in records if r.get("unchanged") or r.get("carry_forward")),
        "with_passes": sum(1 for r in records if r.get("passes")),
        "passes": sum(len(r.get("passes") or []) for r in records),
    }


# --- plan -----------------------------------------------------------------------------------------
def build_season_plan(
    season: Any,
    contexts: Sequence[Mapping[str, Any]],
    *,
    config: Any = None,
    only: Iterable[str] | str | None = None,
    limit: int | str | None = None,
    dry_run: bool = False,
    force: bool = False,
    replan_reason: str | None = None,
    route_order: Any = None,
) -> dict[str, Any]:
    """Plan one season's portraits and (unless ``dry_run``) write ``seasons/<YYYY>/plan.json``.

    ``only`` filters to the named player keys (unknown keys refused before anything is built or
    written); ``limit`` caps the selected players after ``only``. An existing plan is refused unless
    ``force=True`` with a non-empty ``replan_reason``; the saved plan gets a fresh ``plan_id``.
    """
    number = season_store.validate_season(season)
    if not isinstance(contexts, (list, tuple)):
        contexts = list(contexts)
    cfg = season_policy.normalize_config(config)
    cfg_hash = season_policy.config_hash(cfg)
    route_policy = copy.deepcopy(cfg["route_policy"])
    route_explicit = route_order is not None
    order = _validate_route_order(route_order)
    if route_explicit and "codex" in order:
        raise SeasonRunnerError(
            "route_order cannot name codex for seasonal edit passes: codex (gpt-image-2.5-sunburst) "
            "is reserved for initial base headshot generation (use comfyui/antigravity for edits)")
    if force and not (isinstance(replan_reason, str) and replan_reason.strip()):
        raise SeasonRunnerError("--force-replan requires a non-empty --replan-reason")
    if replan_reason is not None and not isinstance(replan_reason, str):
        raise SeasonRunnerError("replan_reason must be a string")

    enriched: list[dict[str, Any]] = []
    for ctx in contexts:
        enriched_ctx = _enrich_context(ctx, number)
        # Refresh the context hash over the enriched record (season/base flags added by
        # _enrich_context) so run-time context_hash verification (audit-c5 INFO-1) matches.
        enriched_ctx["context_hash"] = season_context.sha256_canonical(
            {key: value for key, value in enriched_ctx.items() if key != "context_hash"})
        enriched.append(enriched_ctx)
    all_keys = [ctx.get("player_key") for ctx in enriched if ctx.get("player_key")]
    only_keys = _normalize_only(only)
    if only_keys is not None:
        known = set(all_keys)
        unknown = [key for key in only_keys if key not in known]
        if unknown:
            raise SeasonRunnerError(
                f"unknown --only portrait key(s) for season {number}: {', '.join(unknown)}")
        wanted = set(only_keys)
        enriched = [ctx for ctx in enriched if ctx.get("player_key") in wanted]
    limit_value = _normalize_limit(limit)
    if limit_value is not None:
        enriched = enriched[:limit_value]

    seen_keys: set[str] = set()
    records: list[dict[str, Any]] = []
    for ctx in enriched:
        key = ctx.get("player_key")
        if key is not None:
            if key in seen_keys:
                raise SeasonRunnerError(f"duplicate player key {key!r} in contexts")
            seen_keys.add(key)
        prior_state = _prior_state(key, number) if key else None
        has_prior_season = bool(key) and season_store.prior_approved(key, number) is not None
        planned = season_policy.plan_player(
            ctx, prior_state, season=number, config=cfg, has_prior_season=has_prior_season)
        record = copy.deepcopy(dict(planned))
        record["player_key"] = key
        record["name"] = ctx.get("name")
        record["position"] = ctx.get("position")
        record["pgid"] = ctx.get("pgid")
        record["team"] = ctx.get("team")
        record["jersey_number"] = ctx.get("jersey_number")
        record["age"] = ctx.get("age")
        record["has_prior_season"] = has_prior_season
        base_manifest = season_store.base_manifest(key) if key else {}
        base_portrait_id = base_manifest.get("portrait_id") if isinstance(base_manifest, Mapping) else None
        snapshot_portrait_id = ctx.get("portrait_id")
        if base_portrait_id in (None, ""):
            record["portrait_id"] = snapshot_portrait_id
        else:
            record["portrait_id"] = base_portrait_id
        portrait_id_mismatch = (
            base_portrait_id not in (None, "")
            and snapshot_portrait_id not in (None, "")
            and str(base_portrait_id) != str(snapshot_portrait_id)
        )
        if portrait_id_mismatch:
            record["portrait_id_mismatch"] = True
            record["snapshot_portrait_id"] = snapshot_portrait_id
        record["context"] = copy.deepcopy(ctx)
        record["context_hash"] = ctx.get("context_hash") or hashlib.sha256(
            _canonical_json(ctx).encode("utf-8")).hexdigest()
        eligibility = record.get("eligibility")
        if not isinstance(eligibility, dict):
            eligibility = season_policy.evaluate_eligibility(ctx, cfg)
            record["eligibility"] = eligibility
        gate_ok = bool(eligibility.get("eligible"))
        record["needs_pgid"] = ctx.get("pgid") in (None, "") or not key
        record["needs_key"] = not key
        record["needs_base"] = bool(record.get("needs_base")) or not key
        record["blocked"] = bool(record.get("blocked")) or not key
        record["ineligible"] = (not gate_ok) and not record["blocked"] and not record["needs_key"]
        if portrait_id_mismatch and not record["blocked"]:
            # F6: the season manifest/install ID comes from the base slot allocator, never the live
            # snapshot's PLYR_PORTRAIT; a disagreement blocks the row with a recorded reason.
            record["blocked"] = True
            record["ineligible"] = False
            reasons = list(record.get("reasons") or [])
            if "portrait_id_mismatch" not in reasons:
                reasons.append("portrait_id_mismatch")
            record["reasons"] = reasons
            record["passes"] = []
            record["prompts"] = []
            record["rendered_prompts"] = []
            record["unchanged"] = False
            record["carry_forward"] = False
        if record["ineligible"]:
            # Q-Pop gate: ineligible players (unsigned FA / PracticeSquad / Draft / below min_overall /
            # optional out-of-scope team) are recorded but never planned, generated or carried forward.
            record["passes"] = []
            record["prompts"] = []
            record["rendered_prompts"] = []
            record["unchanged"] = False
            record["carry_forward"] = False
        if (not record["blocked"] and not record["ineligible"] and not record["needs_base"]
                and any(p.get("kind") == "jersey" for p in (record.get("passes") or []))):
            # F3: a jersey pass needs its team's donor plate (Image 2); with no plate the row is
            # blocked rather than running a prompt that names an image it does not have.
            explicit_plate = None
            for name in ("team_jersey_ref", "jersey_ref"):
                value = ctx.get(name)
                if isinstance(value, (str, Path)):
                    path = _resolve_path(value)
                    if path is not None:
                        try:
                            explicit_plate = {
                                "path": str(path), "team": str(ctx.get("team") or "").upper(),
                                "tier": None, "number": ctx.get("jersey_number"),
                                "sha256": _sha256_bytes(path.read_bytes()),
                            }
                        except OSError:
                            explicit_plate = None
                if explicit_plate is not None:
                    break
            plate = explicit_plate or donor_plate_for(
                ctx.get("team"), ctx.get("jersey_number"), weight_lbs=ctx.get("weight_lbs"),
                position=ctx.get("position"), donor_dir=cfg.get("donor_dir"))
            if plate is None:
                record["blocked"] = True
                record["blocked_reason"] = "jersey_plate_missing"
                reasons = list(record.get("reasons") or [])
                if "jersey_plate_missing" not in reasons:
                    reasons.append("jersey_plate_missing")
                record["reasons"] = reasons
                record["passes"] = []
                record["prompts"] = []
                record["rendered_prompts"] = []
                record["unchanged"] = False
                record["carry_forward"] = False
            else:
                record["donor_plate"] = plate
        record["eligible"] = (
            gate_ok and (not record["blocked"]) and (not record["needs_base"]) and bool(key)
            and not record["ineligible"]
        )
        # N-2: a canonical 30s sheet stage needs the approved sheet bytes as Image 1; if the
        # sheet file is absent the row is blocked with canonical_sheet_missing rather than
        # sending a prompt that only names an unreadable path.
        if (not record["blocked"] and not record["ineligible"] and not record["needs_base"]):
            for pass_entry in record.get("passes") or []:
                if pass_entry.get("kind") == "age_up" and _is_canonical_sheet_pass(pass_entry):
                    sheet_value = _canonical_sheet_for_pass(record, pass_entry,
                                                            record.get("prompts"))
                    sheet_path, sheet_bytes = _staged_canonical_sheet(sheet_value)
                    if sheet_path is None or sheet_bytes is None:
                        record["blocked"] = True
                        record["blocked_reason"] = "canonical_sheet_missing"
                        reasons = list(record.get("reasons") or [])
                        if "canonical_sheet_missing" not in reasons:
                            reasons.append("canonical_sheet_missing")
                        record["reasons"] = reasons
                        record["passes"] = []
                        record["prompts"] = []
                        record["rendered_prompts"] = []
                        record["unchanged"] = False
                        record["carry_forward"] = False
                        record["eligible"] = False
                        record.pop("canonical_sheet", None)
                    else:
                        record["canonical_sheet"] = {
                            "path": str(sheet_path),
                            "sha256": _sha256_bytes(sheet_bytes),
                            "source_path": str(sheet_value),
                        }
                    break
        record["route_order"] = list(order)
        record["route_policy"] = copy.deepcopy(route_policy)
        record["config_hash"] = cfg_hash
        record["plan_version"] = season_policy.PLAN_VERSION
        record["rendered_prompts"] = list(record.get("rendered_prompts") or [])
        if record.get("prompts") and route_explicit:
            for prompt_entry in record["prompts"]:
                if isinstance(prompt_entry, dict):
                    prompt_entry["route_order"] = list(order)
        if not gate_ok:
            # Keep the policy's planned appearance decision for audit, but no prompts are rendered.
            record["planned_passes_before_gate"] = list(planned.get("passes") or [])
        if record.get("passes") and gate_ok and not record["ineligible"] and not record["blocked"]:
            try:
                rendered = season_prompts.render_pass_prompts(planned, context=ctx, config=cfg)
            except Exception as exc:  # one player's prompt problem is recorded, not fatal
                record["prompt_error"] = f"{type(exc).__name__}: {exc}"
            else:
                record["rendered_prompts"] = rendered
                if len(rendered) != len(record.get("passes") or []):
                    record["prompt_error"] = (
                        f"rendered {len(rendered)} prompts for {len(record.get('passes') or [])} passes")
        # Persistent per-season backlog / priority queue record (JR M-5319).
        passes_now = list(record.get("passes") or []) if record.get("eligible") else []
        pass_kinds = [str(p.get("kind")) for p in passes_now]
        required_passes = [kind for kind in pass_kinds if kind in REQUIRED_PASS_KINDS]
        optional_passes = [kind for kind in pass_kinds if kind in OPTIONAL_STYLE_PASS_KINDS]
        if record.get("eligible"):
            if required_passes:
                queue_tier, queue_priority = 1, "required"
            elif pass_kinds:
                queue_tier, queue_priority = 2, "optional_style"
            else:
                queue_tier, queue_priority = 3, "extra_eligible"
        else:
            queue_tier, queue_priority = None, "not_queued"
        record["queue"] = {
            "tier": queue_tier,
            "priority": queue_priority,
            "required": queue_tier == 1,
            "queued": queue_tier is not None,
            "required_passes": required_passes,
            "optional_passes": optional_passes,
            "pass_priorities": {
                kind: (1 if kind in REQUIRED_PASS_KINDS else 2) for kind in pass_kinds
            },
        }
        record["plan_hash"] = _player_plan_hash(record)
        records.append(record)

    # Top-level persistent queue in plan.json, ordered by tier then plan order.
    queue_entries: list[dict[str, Any]] = []
    for index, record in enumerate(records):
        queue = record.get("queue") if isinstance(record.get("queue"), Mapping) else {}
        tier = queue.get("tier")
        if tier is None:
            continue
        queue_entries.append({
            "plan_index": index,
            "player_key": record.get("player_key"),
            "tier": int(tier),
            "priority": queue.get("priority"),
            "required": bool(queue.get("required")),
            "required_passes": list(queue.get("required_passes") or []),
            "optional_passes": list(queue.get("optional_passes") or []),
            "passes": [str(p.get("kind")) for p in (record.get("passes") or [])],
            "pass_priorities": copy.deepcopy(queue.get("pass_priorities") or {}),
        })
    queue_entries.sort(key=lambda item: (int(item["tier"]), int(item["plan_index"])))
    for rank, entry in enumerate(queue_entries, start=1):
        entry["rank"] = rank
    tiers: dict[str, list[str]] = {"1": [], "2": [], "3": []}
    for entry in queue_entries:
        tiers[str(entry["tier"])].append(str(entry["player_key"]))
    backlog = {
        "policy": {
            "required_tier": 1,
            "optional_style_tier": 2,
            "extra_eligible_tier": 3,
            "required_pass_kinds": list(REQUIRED_PASS_KINDS),
            "optional_style_pass_kinds": list(OPTIONAL_STYLE_PASS_KINDS),
            "gate": "Signed + overall>=75, no opponent filter (default)",
        },
        "queue": queue_entries,
        "tiers": tiers,
        "counts": {key: len(value) for key, value in tiers.items()},
    }

    gate_config = {
        key: copy.deepcopy(cfg.get(key))
        for key in ("eligible_statuses", "min_overall", "opponent_schedule_filter",
                    "user_team", "opponent_teams", "eligible_teams")
    }
    payload: dict[str, Any] = {
        "schema_version": PLAN_SCHEMA_VERSION,
        "kind": PLAN_KIND,
        "plan_version": season_policy.PLAN_VERSION,
        "config_hash": cfg_hash,
        "config": cfg,
        "season": number,
        "route_order": list(order),
        "route_policy": copy.deepcopy(route_policy),
        "route_override": bool(route_explicit),
        "eligibility_config": gate_config,
        "created_at": _utc_now(),
        "counts": _plan_counts(records),
        "backlog": backlog,
        "players": records,
    }
    payload["plan_id"] = f"plan-{number}-{_plan_digest(payload)[:12]}"
    if replan_reason:
        payload["replan_reason"] = replan_reason.strip()
    if dry_run:
        return payload
    return season_store.save_plan(number, payload, force=force)


# --- run ------------------------------------------------------------------------------------------
def _coerce_backend_configs(backend_config: Any, backend_configs: Any) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    base_raw = parse_mapping_arg(backend_config, label="--backend-config")
    base_cfg = season_backends.validate_backend_config("request", base_raw or {})
    configs: dict[str, dict[str, Any]] = {}
    if backend_configs is not None:
        if not isinstance(backend_configs, Mapping):
            raise SeasonRunnerError("backend_configs must be a mapping of route -> config")
        for route, cfg in backend_configs.items():
            name = season_backends.validate_backend_name(route)
            parsed = parse_mapping_arg(cfg, label=f"backend_configs[{name}]") or {}
            configs[name] = parsed
    return base_cfg, configs


def _route_configs(
    base_cfg: Mapping[str, Any],
    route_configs: Mapping[str, Mapping[str, Any]],
    routes: Sequence[str],
) -> dict[str, dict[str, Any]]:
    merged_by_route: dict[str, dict[str, Any]] = {}
    for route in routes:
        merged = copy.deepcopy(dict(base_cfg))
        merged.update(copy.deepcopy(dict(route_configs.get(route, {}))))
        merged_by_route[route] = season_backends.validate_backend_config(route, merged)
    return merged_by_route


_DEFAULT_DONOR_DIR = Path(__file__).resolve().parents[2] / "data" / "headshots" / "donors"
_DONOR_TIERS = ("tier1_speed", "tier2_skill", "tier3_power", "tier4_edge", "tier5_lineman")
_DONOR_POSITION_TIERS = {
    "QB": "tier2_skill", "WR": "tier1_speed", "HB": "tier2_skill", "RB": "tier2_skill",
    "FB": "tier3_power", "TE": "tier3_power", "CB": "tier1_speed", "NB": "tier1_speed",
    "FS": "tier2_skill", "SS": "tier2_skill", "S": "tier2_skill",
    "K": "tier1_speed", "P": "tier1_speed", "LS": "tier1_speed",
    "LB": "tier3_power", "MIKE": "tier3_power", "WILL": "tier3_power", "SAM": "tier3_power",
    "MLB": "tier3_power", "LOLB": "tier3_power", "ROLB": "tier3_power",
    "DE": "tier4_edge", "EDGE": "tier4_edge", "LEDG": "tier4_edge", "REDG": "tier4_edge",
    "LE": "tier4_edge", "RE": "tier4_edge",
    "DT": "tier5_lineman", "NT": "tier5_lineman", "OT": "tier5_lineman", "LT": "tier5_lineman",
    "RT": "tier5_lineman", "OG": "tier5_lineman", "LG": "tier5_lineman", "RG": "tier5_lineman",
    "C": "tier5_lineman", "IOL": "tier5_lineman",
}


def _donor_tier(weight_lbs: Any = None, position: Any = None) -> str:
    if weight_lbs is not None and not isinstance(weight_lbs, bool):
        try:
            weight = float(weight_lbs)
        except (TypeError, ValueError):
            weight = None
        if weight is not None:
            if weight < 200:
                return "tier1_speed"
            if weight < 225:
                return "tier2_skill"
            if weight < 255:
                return "tier3_power"
            if weight < 290:
                return "tier4_edge"
            return "tier5_lineman"
    return _DONOR_POSITION_TIERS.get(str(position or "").strip().upper(), "tier2_skill")


_TEAM_ABBR_RE = re.compile(r"^[A-Z]{2,3}$")


def donor_plate_for(team_abbr: Any, number: Any = None, *, weight_lbs: Any = None,
                    position: Any = None, donor_dir: Any = None) -> dict[str, Any] | None:
    """Resolve a team's donor-jersey plate (`<donor_dir>/<TEAM>/<tier>_base.png`) for the jersey pass.

    Team abbreviations are normalised through the shared alias table (N-1: `AZ` -> `ARI`,
    `WSH` -> `WAS`, `JAC` -> `JAX`, `LA` -> `LAR`, `OAK` -> `LV`, `SD` -> `LAC`) and must be
    2-3 ASCII uppercase letters (N-5); the resolved team folder must stay inside the donor root.
    The default donor dir is `MU_DONOR_DIR` when set, else `data/headshots/donors` under the repo
    root; an explicit ``donor_dir`` wins. Returns None when the team has no plate (the planner blocks
    the jersey pass with `jersey_plate_missing` rather than running a prompt without Image 2).
    """
    raw = str(team_abbr or "").strip()
    if not raw:
        return None
    team = normalize_team(raw)
    if not _TEAM_ABBR_RE.match(team):
        return None
    base = Path(str(donor_dir)) if donor_dir not in (None, "") else Path(
        os.environ.get("MU_DONOR_DIR") or _DEFAULT_DONOR_DIR)
    base_resolved = base.resolve()
    team_dir = (base / team).resolve()
    try:
        team_dir.relative_to(base_resolved)
    except ValueError:
        return None
    if not team_dir.is_dir():
        return None
    preferred = _donor_tier(weight_lbs, position)
    order = [preferred] + [tier for tier in _DONOR_TIERS if tier != preferred]
    path = None
    chosen_tier = preferred
    for tier in order:
        candidate = team_dir / f"{tier}_base.png"
        if candidate.is_file():
            path, chosen_tier = candidate, tier
            break
    if path is None:
        candidates = sorted(team_dir.glob("*_base.png"))
        if candidates:
            path = candidates[0]
            chosen_tier = path.name[:-9]
    if path is None:
        return None
    try:
        path.resolve().relative_to(base_resolved)
    except ValueError:
        return None
    try:
        data = path.read_bytes()
    except OSError:
        return None
    return {
        "path": str(path),
        "team": team,
        "tier": chosen_tier,
        "number": number,
        "sha256": _sha256_bytes(data),
    }


def _ordered_refs(
    base_bytes: bytes | None,
    prior_bytes: bytes | None,
    current_bytes: bytes | None,
    jersey_bytes: bytes | None,
) -> list[bytes]:
    """Legacy ordered refs helper (kept for callers; runner uses :func:`_refs_for_pass`)."""
    refs: list[bytes] = []
    seen: set[str] = set()
    for data in (base_bytes, prior_bytes, current_bytes, jersey_bytes):
        if data is None:
            continue
        digest = _sha256_bytes(bytes(data))
        if digest in seen:
            continue
        seen.add(digest)
        refs.append(bytes(data))
    return refs


_REPO_ROOT = Path(__file__).resolve().parents[2]


def _canonical_sheet_path(sheet_value: Any) -> Path | None:
    if not isinstance(sheet_value, (str, Path)):
        return None
    text = str(sheet_value).strip()
    if not text:
        return None
    raw = Path(text).expanduser()
    candidates = [raw] if raw.is_absolute() else [
        _REPO_ROOT / raw,
        Path.cwd() / raw,
        raw,
    ]
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except OSError:
            continue
        if resolved.is_file():
            return resolved
    return None


def _staged_canonical_sheet(sheet_value: Any) -> tuple[Path | None, bytes | None]:
    """Load the approved canonical sheet and return deterministic RGBA PNG bytes (N-2)."""
    path = _canonical_sheet_path(sheet_value)
    if path is None:
        return None, None
    try:
        raw_bytes = path.read_bytes()
    except OSError:
        return None, None
    try:
        if path.suffix.lower() == ".png" and raw_bytes[:8] == b"\x89PNG\r\n\x1a\n":
            with Image.open(io.BytesIO(raw_bytes)) as img:
                if img.mode == "RGBA":
                    return path, raw_bytes
        with Image.open(io.BytesIO(raw_bytes)) as img:
            converted = img.convert("RGBA")
            buffer = io.BytesIO()
            converted.save(buffer, format="PNG")
            return path, buffer.getvalue()
    except Exception:
        return path, None


def _canonical_sheet_for_pass(record: Mapping[str, Any], pass_entry: Mapping[str, Any],
                              prompt_entry: Mapping[str, Any] | None = None) -> Any:
    for source in (pass_entry, prompt_entry or {}):
        if isinstance(source, Mapping) and source.get("sheet"):
            return source.get("sheet")
    plan_block = record.get("plan") if isinstance(record.get("plan"), Mapping) else {}
    age_plan = plan_block.get("age_up") if isinstance(plan_block.get("age_up"), Mapping) else {}
    if age_plan.get("sheet"):
        return age_plan.get("sheet")
    for prompt in record.get("prompts") or []:
        if isinstance(prompt, Mapping) and prompt.get("kind") == "age_up" and prompt.get("sheet"):
            return prompt.get("sheet")
    return None


def _is_canonical_sheet_pass(pass_entry: Mapping[str, Any],
                             prompt_entry: Mapping[str, Any] | None = None) -> bool:
    if str(pass_entry.get("rule") or "").upper() == "AGE_UP_CANONICAL_SHEET":
        return True
    if str(pass_entry.get("action") or "").lower() == "canonical_sheet":
        return True
    if isinstance(prompt_entry, Mapping):
        if str(prompt_entry.get("rule") or "").upper() == "AGE_UP_CANONICAL_SHEET":
            return True
        if str(prompt_entry.get("template") or "") == "canonical_sheet_stage":
            return True
    return False


def _refs_for_pass(kind: str, *, working_image: bytes | None, base_bytes: bytes | None,
                   donor_plate_bytes: bytes | None = None,
                   sheet_bytes: bytes | None = None) -> list[bytes]:
    """Reference images matching what each pass prompt names (audit-c5 F3 / r4 / N-2).

    * ``jersey``: ``[current head portrait, donor jersey plate]`` (Image 1 / Image 2 in the prompt).
    * ``age_up``: ``[sheet]`` for a canonical 30s sheet stage (Image 1 is the approved sheet,
      audit-c5 N-2); otherwise ``[immutable base]`` (never chained aging).
    * ``hair`` / ``facial_hair`` / ``jewelry`` / ``base``: ``[current working portrait]`` — the
      previous approved season image if any, else the output of the prior pass, else the base.
    """
    kind_text = str(kind or "").strip().lower()
    if kind_text == "jersey":
        head = working_image if working_image is not None else base_bytes
        refs: list[bytes] = []
        if head is not None:
            refs.append(bytes(head))
        if donor_plate_bytes is not None:
            refs.append(bytes(donor_plate_bytes))
        return refs
    if kind_text == "age_up":
        if sheet_bytes is not None:
            return [bytes(sheet_bytes)]
        image = base_bytes if base_bytes is not None else working_image
        return [bytes(image)] if image is not None else []
    image = working_image if working_image is not None else base_bytes
    return [bytes(image)] if image is not None else []


def _jersey_ref_bytes(record: Mapping[str, Any], route_cfg: Mapping[str, Any]) -> bytes | None:
    for source in (record, route_cfg):
        if not isinstance(source, Mapping):
            continue
        for name in ("team_jersey_ref", "jersey_ref"):
            value = source.get(name)
            if isinstance(value, (str, Path)):
                path = _resolve_path(value)
                if path is not None:
                    try:
                        return path.read_bytes()
                    except OSError:
                        pass
    return None


def _donor_plate_bytes(record: Mapping[str, Any], route_cfg: Mapping[str, Any],
                       donor_dir: Any = None) -> bytes | None:
    explicit = _jersey_ref_bytes(record, route_cfg)
    if explicit is not None:
        return explicit
    plate = record.get("donor_plate")
    if isinstance(plate, Mapping) and plate.get("path"):
        path = _resolve_path(plate.get("path"))
        if path is not None:
            try:
                return path.read_bytes()
            except OSError:
                pass
    ctx = record.get("context") if isinstance(record.get("context"), Mapping) else {}
    team = ctx.get("team") or record.get("team")
    if isinstance(team, Mapping):
        team = team.get("abbr")
    number = ctx.get("jersey_number", record.get("jersey_number"))
    resolved = donor_plate_for(
        team, number, weight_lbs=ctx.get("weight_lbs"), position=ctx.get("position") or record.get("position"),
        donor_dir=donor_dir if donor_dir not in (None, "") else None,
    )
    if resolved is None:
        return None
    path = _resolve_path(resolved.get("path"))
    if path is None:
        return None
    try:
        return path.read_bytes()
    except OSError:
        return None


def _resolve_rendered_prompts(record: Mapping[str, Any], cfg: Mapping[str, Any]) -> list[dict[str, Any]]:
    passes = list(record.get("passes") or [])
    rendered = record.get("rendered_prompts")
    if isinstance(rendered, list) and rendered and len(rendered) == len(passes):
        return [dict(entry) for entry in rendered]
    prompts_specs = record.get("prompts")
    plan_for_render = dict(record)
    if not prompts_specs and passes:
        plan_for_render.pop("prompts", None)
    rendered_new = season_prompts.render_pass_prompts(
        plan_for_render, context=record.get("context"), config=cfg)
    if len(rendered_new) != len(passes):
        raise ValueError(
            f"rendered {len(rendered_new)} prompts for {len(passes)} passes")
    return rendered_new


def _optional_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _team_age_fields(record: Mapping[str, Any], ctx: Mapping[str, Any]) -> tuple[dict[str, Any] | None, int | None]:
    plan = record.get("plan") if isinstance(record.get("plan"), Mapping) else {}
    jersey_plan = plan.get("jersey") if isinstance(plan.get("jersey"), Mapping) else {}
    team_abbr = ctx.get("team")
    if isinstance(team_abbr, Mapping):
        team_abbr = team_abbr.get("abbr") or team_abbr.get("team_abbr")
    if not team_abbr:
        team_abbr = jersey_plan.get("to_team") or record.get("team")
    if isinstance(team_abbr, Mapping):
        team_abbr = team_abbr.get("abbr")
    number = _optional_int(ctx.get("jersey_number"))
    if number is None:
        number = _optional_int(jersey_plan.get("number"))
    team = None
    if team_abbr or number is not None:
        team = {"abbr": team_abbr, "jersey_number": number}
    age = _optional_int(ctx.get("age"))
    if age is None:
        after = record.get("appearance_after") if isinstance(record.get("appearance_after"), Mapping) else {}
        age = _optional_int(after.get("age"))
    return team, age


def _attempt_payload(
    *,
    season: int,
    record: Mapping[str, Any],
    plan: Mapping[str, Any],
    rendered: Sequence[Mapping[str, Any]],
    pass_provenance: Sequence[Mapping[str, Any]],
    base_reference: Mapping[str, Any],
    prior_manifest: Mapping[str, Any] | None,
    prior_sha: str | None,
    input_shas: Sequence[str],
    error: str | None,
    final_route: str | None,
    final_backend: str | None,
    final_model: str | None,
    seed: int | None,
    config_hash: str,
    request_config: Mapping[str, Any],
) -> dict[str, Any]:
    ctx = record.get("context") if isinstance(record.get("context"), Mapping) else {}
    team, age = _team_age_fields(record, ctx)
    base_manifest = season_store.base_manifest(str(record.get("player_key") or "")) if record.get("player_key") else {}
    portrait_id = base_manifest.get("portrait_id") if isinstance(base_manifest, Mapping) else None
    if portrait_id in (None, ""):
        portrait_id = ctx.get("portrait_id")
    if portrait_id in (None, ""):
        portrait_id = record.get("portrait_id")
    prompt_sha = _combined_prompt_sha(rendered)
    last_pass = pass_provenance[-1] if pass_provenance else None
    last_prompt = ""
    for entry in rendered:
        if isinstance(entry.get("prompt"), str):
            last_prompt = str(entry["prompt"])
    base_record = None
    if isinstance(base_reference, Mapping) and base_reference.get("available"):
        base_record = {
            "path": base_reference.get("path"),
            "sha256": base_reference.get("sha256"),
            "source_kind": base_reference.get("source_kind"),
        }
    prior_record = None
    if prior_manifest is not None:
        try:
            prior_season = season_store.validate_season(prior_manifest.get("season"))
            prior_record = {
                "season": prior_season,
                "portrait_sha256": prior_sha or prior_manifest.get("portrait_sha256"),
                "manifest": f"seasons/{prior_season:04d}/manifest.json",
            }
        except ValueError:
            prior_record = None
    backend_config_sha = None
    ref_image_sha = None
    if last_pass is not None:
        backend_config_sha = last_pass.get("config_sha256")
        ref_image_sha = last_pass.get("ref_image_sha256")
    if backend_config_sha is None:
        backend_config_sha = season_backends.config_sha256(request_config)
    return {
        "pgid": ctx.get("pgid"),
        "name": ctx.get("name") or record.get("name") or base_manifest.get("name") or "",
        "position": ctx.get("position") or record.get("position"),
        "person_kind": record.get("person_kind") or ctx.get("person_kind"),
        "release_eligible": record.get("release_eligible"),
        "portrait_id": portrait_id,
        "team": team,
        "age": age,
        "base": base_record,
        "prior": prior_record,
        "appearance_before": copy.deepcopy(record.get("appearance_before")),
        "appearance_after": copy.deepcopy(record.get("appearance_after")),
        "plan": copy.deepcopy(record.get("plan")),
        "prompt": last_prompt or None,
        "prompt_sha256": prompt_sha,
        "seed": seed,
        "route": final_route,
        "backend": final_backend,
        "model": final_model,
        "backend_config_sha256": backend_config_sha,
        "config_sha256": backend_config_sha,
        "ref_image_sha256": ref_image_sha,
        "input_sha256": list(input_shas),
        "passes": [copy.deepcopy(dict(entry)) for entry in pass_provenance],
        "config_hash": config_hash,
        "plan_id": plan.get("plan_id"),
        "plan_hash": record.get("plan_hash") or _player_plan_hash(record),
        "carry_forward": False,
        "qa": {"eyeball": None, "note": ""},
        "error": error,
        "season": season,
        "player_key": record.get("player_key"),
    }


def _unique_run_stamp(season: int, started: datetime) -> str:
    base = started.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    token = base
    counter = 1
    folder = season_store.season_dir(season)
    while (folder / f"run_{token}.json").exists():
        token = f"{base}_{counter}"
        counter += 1
    return token


def run_season(
    season: Any,
    *,
    plan: Mapping[str, Any] | None = None,
    only: Iterable[str] | str | None = None,
    limit: int | str | None = None,
    backend: str | None = None,
    backend_config: Any = None,
    route_order: Any = None,
    dry_run: bool = False,
    resume: bool = True,
    retry_failed: bool = False,
    rerun: bool = False,
    generate: Any = None,
    backend_configs: Any = None,
    config: Any = None,
    time_budget: float | str | None = None,
    clock: Callable[[], float] | None = None,
) -> dict[str, Any]:
    """Run one season's planned pass chains with resume/priority queue; never approves anything.

    N-7: refuses a stale plan_version, a plan missing route_policy/eligibility_config, a plan
    config_hash/eligibility gate disagreement, or a --config that differs from the plan; re-evaluates
    the eligibility gate for every record at run time; and edit passes can never route to codex.
    Also refuses non-edit pass kinds (audit-c5 F-C), verifies the stored context_hash/plan_hash
    (INFO-1) and the canonical sheet sha (N-2 NIT). The persistent per-season priority queue
    (plan.json `backlog`) is processed in tier order (required due edits -> optional style edits ->
    extra eligible rows); `--limit` and `--time-budget` charge only rows about to generate
    (approved/resume-skipped/unchanged/carry-forward rows cost no budget) and leave the remaining
    queue jobs as `deferred` without attempts/rework, recorded in `seasons/<YYYY>/backlog.json`
    for a clean resume. ``clock`` optionally injects a monotonic seconds callable for tests.
    """
    number = season_store.validate_season(season)
    if plan is None:
        plan = season_store.load_plan(number)
    if not isinstance(plan, Mapping):
        raise SeasonRunnerError("plan must be a mapping")
    raw_plan_season = plan.get("season")
    if raw_plan_season is not None:
        try:
            plan_number = season_store.validate_season(raw_plan_season)
        except ValueError:
            raise SeasonRunnerError(f"plan season {raw_plan_season!r} is not a valid season") from None
        if plan_number != number:
            raise SeasonRunnerError(f"plan belongs to season {plan_number}, not {number}")

    # N-7: refuse a stale / legacy plan before any gate or backend decision.
    plan_version = plan.get("plan_version")
    if plan_version != season_policy.PLAN_VERSION:
        raise SeasonRunnerError(
            f"stale plan_version {plan_version!r}; expected {season_policy.PLAN_VERSION!r} — "
            "replan with --force-replan")
    if not isinstance(plan.get("route_policy"), Mapping) or \
            not isinstance(plan.get("eligibility_config"), Mapping):
        raise SeasonRunnerError(
            "plan is missing route_policy or eligibility_config (legacy/hand-edited plan) — "
            "replan with --force-replan")

    records_all = list(plan.get("players") or [])
    if not all(isinstance(record, Mapping) for record in records_all):
        raise SeasonRunnerError("plan players must be mappings")
    plan_keys = {str(r.get("player_key")) for r in records_all if r.get("player_key") is not None}
    only_keys = _normalize_only(only)
    records = list(records_all)
    if only_keys is not None:
        unknown = [key for key in only_keys if key not in plan_keys]
        if unknown:
            raise SeasonRunnerError(
                f"unknown --only portrait key(s) for season {number}: {', '.join(unknown)}")
        wanted = set(only_keys)
        records = [r for r in records if str(r.get("player_key")) in wanted]
    limit_value = _normalize_limit(limit)
    time_budget_value = _normalize_time_budget(time_budget)

    try:
        plan_cfg = season_policy.normalize_config(plan.get("config"))
        policy_cfg = season_policy.normalize_config(config) if config is not None else plan_cfg
    except ValueError as exc:
        raise SeasonRunnerError(f"invalid seasonal config: {exc}") from None
    if config is not None and policy_cfg != plan_cfg:
        raise SeasonRunnerError(
            "run --config differs from the plan's config/eligibility gate — replan with "
            "--force-replan instead of overriding the gate at run time")
    config_hash = season_policy.config_hash(policy_cfg)
    if plan.get("config_hash") != config_hash:
        raise SeasonRunnerError(
            f"plan config_hash {plan.get('config_hash')!r} does not match the normalized config "
            f"({config_hash}); replan with --force-replan")
    gate_keys = ("eligible_statuses", "min_overall", "opponent_schedule_filter",
                 "user_team", "opponent_teams", "eligible_teams")
    expected_gate = {key: copy.deepcopy(policy_cfg.get(key)) for key in gate_keys}
    stored_gate = plan.get("eligibility_config")
    if not isinstance(stored_gate, Mapping) or {
            key: copy.deepcopy(stored_gate.get(key)) for key in gate_keys} != expected_gate:
        raise SeasonRunnerError(
            "plan eligibility_config does not match the plan config — replan with --force-replan")

    try:
        plan_route_policy = season_policy.normalize_route_policy(plan.get("route_policy"))
    except ValueError as exc:
        raise SeasonRunnerError(f"invalid route_policy: {exc}") from None
    backend_name: str | None = None
    if backend not in (None, ""):
        backend_name = season_backends.validate_backend_name(backend)
        if backend_name == "codex":
            raise SeasonRunnerError(
                "codex (gpt-image-2.5-sunburst) is reserved for initial base headshot generation; "
                "seasonal edit passes cannot use --backend/--route codex")
    # Explicit --route-order/route_order wins for every pass; a plan made with an explicit route_order
    # stores route_override so run honors it. Otherwise each pass takes its per-pass route policy
    # (base -> codex/antigravity; edits -> comfyui/antigravity). Edit passes can never name codex.
    if route_order is not None:
        effective_override = _validate_route_order(route_order)
    elif plan.get("route_override") and plan.get("route_order") is not None:
        effective_override = _validate_route_order(plan.get("route_order"))
    else:
        effective_override = None
    if effective_override is not None and "codex" in effective_override:
        raise SeasonRunnerError(
            "route_order cannot name codex for seasonal edit passes: codex is reserved for "
            "initial base headshot generation")
    if backend_name is not None:
        routes_to_validate = [backend_name]
        expected_routes = {backend_name}
    elif effective_override is not None:
        routes_to_validate = list(effective_override)
        expected_routes = set(effective_override)
    else:
        routes_to_validate = []
        for routes in plan_route_policy.values():
            for name in routes:
                if name not in routes_to_validate:
                    routes_to_validate.append(name)
        expected_routes = set(routes_to_validate)
    default_edit_order = list(season_policy.ROUTE_ORDER)

    def _order_for_kind(kind: Any) -> list[str]:
        kind_text = str(kind or "").strip().lower()
        if kind_text not in season_policy.EDIT_PASS_KINDS:
            raise SeasonRunnerError(
                f"seasonal runner only runs edit passes; invalid pass kind {kind!r}")
        if effective_override is not None:
            order_for = list(effective_override)
        else:
            order_for = season_policy.route_order_for(kind, plan_route_policy)
        if "codex" in order_for:
            raise SeasonRunnerError(
                f"edit pass kind {kind!r} cannot route to codex; codex is reserved for initial "
                "base headshot generation")
        return order_for

    base_cfg, per_route_cfg = _coerce_backend_configs(backend_config, backend_configs)
    configs_by_route = _route_configs(base_cfg, per_route_cfg, routes_to_validate)
    request_config = base_cfg
    if generate is None and backend_configs is None and backend_config is None:
        # No configs supplied: generate_with_fallback still validates empty configs and each
        # backend reports itself unavailable.
        pass

    started = datetime.now(timezone.utc)
    started_at = started.replace(microsecond=0).isoformat().replace("+00:00", "Z")
    results: list[dict[str, Any]] = []
    counts: dict[str, int] = {
        "selected": len(records),
        "planned": 0,
        "ran": 0,
        "failed": 0,
        "skipped_approved": 0,
        "skipped_resume": 0,
        "skipped_failed": 0,
        "carry_forward": 0,
        "needs_base": 0,
        "unchanged": 0,
        "blocked": 0,
        "ineligible": 0,
        "deferred": 0,
    }

    def add_result(status: str, **fields: Any) -> None:
        row = {"status": status, **fields}
        results.append(row)

    # Process the persistent priority queue: tier 1 required -> tier 2 optional style -> tier 3 extra.
    def _queue_tier(record: Mapping[str, Any]) -> int:
        queue_info = record.get("queue") if isinstance(record.get("queue"), Mapping) else {}
        tier = queue_info.get("tier")
        if isinstance(tier, int) and not isinstance(tier, bool):
            return tier
        if record.get("eligible") and not record.get("blocked") and not record.get("needs_base"):
            passes_now = [str(p.get("kind")) for p in (record.get("passes") or [])]
            if any(kind in REQUIRED_PASS_KINDS for kind in passes_now):
                return 1
            if passes_now:
                return 2
            return 3
        return 99

    indexed_records = list(enumerate(records))
    indexed_records.sort(key=lambda pair: (_queue_tier(pair[1]), pair[0]))
    records = [record for _, record in indexed_records]

    # Persistent backlog state file: carry prior entries when the plan matches, else seed from plan.
    backlog_entries: dict[str, dict[str, Any]] = {}
    plan_id = plan.get("plan_id")
    existing_backlog = None
    if not dry_run:
        try:
            existing_backlog = season_store.load_backlog(number)
        except (OSError, ValueError):
            existing_backlog = None
    if isinstance(existing_backlog, Mapping) and existing_backlog.get("plan_id") == plan_id \
            and isinstance(existing_backlog.get("entries"), Mapping):
        backlog_entries = {str(key): dict(value) for key, value in existing_backlog["entries"].items()
                           if isinstance(value, Mapping)}
    for record in records_all:
        key_value = record.get("player_key")
        if key_value is None:
            continue
        queue_info = record.get("queue") if isinstance(record.get("queue"), Mapping) else {}
        if queue_info.get("tier") is None:
            continue
        backlog_entries.setdefault(str(key_value), {
            "tier": queue_info.get("tier"),
            "priority": queue_info.get("priority"),
            "required": bool(queue_info.get("required")),
            "required_passes": list(queue_info.get("required_passes") or []),
            "optional_passes": list(queue_info.get("optional_passes") or []),
            "status": "pending",
            "attempt": None,
            "updated_at": None,
        })
    if clock is not None and not callable(clock):
        raise SeasonRunnerError("clock must be a callable returning monotonic seconds")
    clock_fn = clock if clock is not None else time.monotonic
    processed_jobs = 0
    loop_started = clock_fn()

    for record in records:
        key_raw = record.get("player_key")
        if not key_raw:
            counts["blocked"] += 1
            add_result(STATUS_BLOCKED, key=None, error="missing player key")
            continue
        try:
            key = season_store.validate_key(key_raw)
        except ValueError as exc:
            counts["blocked"] += 1
            add_result(STATUS_BLOCKED, key=str(key_raw), error=str(exc))
            continue

        # F-C: seasonal plans only ever contain edit passes; refuse a hand-edited non-edit kind
        # (for example "base") before any work on the record so codex can never be reached.
        pass_entries = record.get("passes") or []
        invalid_kinds = []
        for entry in pass_entries:
            entry_kind = entry.get("kind") if isinstance(entry, Mapping) else None
            if str(entry_kind or "").strip().lower() not in season_policy.EDIT_PASS_KINDS:
                invalid_kinds.append(entry_kind)
        if invalid_kinds:
            counts["blocked"] += 1
            add_result(STATUS_BLOCKED, key=key, error="invalid_pass_kind",
                       reasons=["invalid_pass_kind"], passes=[])
            continue

        # INFO-1 hardening: verify the plan record hashes so hand-edited context/prompts are caught.
        stored_context = record.get("context")
        stored_context_hash = record.get("context_hash")
        if isinstance(stored_context, Mapping) and stored_context_hash is not None:
            fresh_context_hash = season_context.sha256_canonical(
                {k: v for k, v in stored_context.items() if k != "context_hash"})
            if fresh_context_hash != stored_context_hash:
                counts["blocked"] += 1
                add_result(STATUS_BLOCKED, key=key, error="context_hash_mismatch",
                           reasons=["context_hash_mismatch"])
                continue
        stored_plan_hash = record.get("plan_hash")
        if stored_plan_hash is not None and _player_plan_hash(record) != stored_plan_hash:
            counts["blocked"] += 1
            add_result(STATUS_BLOCKED, key=key, error="plan_hash_mismatch",
                       reasons=["plan_hash_mismatch"])
            continue

        # N-7: re-evaluate the eligibility gate at run time; never trust plan.json's stored flag.
        if not record.get("blocked"):
            context = record.get("context")
            if not isinstance(context, Mapping):
                counts["blocked"] += 1
                add_result(STATUS_BLOCKED, key=key, error="eligibility_changed",
                           reasons=["eligibility_unverified"],
                           error_detail="plan record has no context to re-evaluate the gate")
                continue
            fresh_eligibility = season_policy.evaluate_eligibility(context, policy_cfg)
            stored_eligibility = record.get("eligibility")
            stored_gate = stored_eligibility.get("eligible") \
                if isinstance(stored_eligibility, Mapping) else None
            if fresh_eligibility.get("eligible") is not True:
                counts["ineligible"] += 1
                add_result(
                    STATUS_INELIGIBLE,
                    key=key,
                    error=None,
                    reasons=list(fresh_eligibility.get("reasons") or []),
                    eligibility=copy.deepcopy(fresh_eligibility),
                )
                continue
            if stored_gate is not True or record.get("ineligible"):
                counts["blocked"] += 1
                add_result(
                    STATUS_BLOCKED,
                    key=key,
                    error="eligibility_changed",
                    reasons=["eligibility_changed"],
                    eligibility=copy.deepcopy(fresh_eligibility),
                )
                continue

        # 1. An approved season manifest is current: skip unless the caller asked to rerun.
        if not rerun:
            try:
                existing_manifest = season_store.latest_approved(key, number)
            except ValueError as exc:
                counts["failed"] += 1
                add_result(STATUS_FAILED, key=key, error=str(exc))
                continue
            if existing_manifest is not None:
                counts["skipped_approved"] += 1
                add_result(
                    STATUS_SKIPPED_APPROVED,
                    key=key,
                    attempt=existing_manifest.get("attempt"),
                    carry_forward=bool(existing_manifest.get("carry_forward")),
                    error=None,
                )
                continue

        passes = list(record.get("passes") or [])
        plan_unchanged = bool(record.get("unchanged") or record.get("carry_forward")) or not passes
        needs_base = bool(record.get("needs_base"))
        blocked = bool(record.get("blocked"))

        if blocked:
            if needs_base:
                counts["needs_base"] += 1
                add_result(STATUS_NEEDS_BASE, key=key, passes=[], error=None,
                           reasons=list(record.get("reasons") or []))
            else:
                counts["blocked"] += 1
                add_result(STATUS_BLOCKED, key=key, passes=[], error=None,
                           reasons=list(record.get("reasons") or []))
            continue

        # 2. Unchanged/no-pass plan: carry forward the prior approved year when possible.
        if plan_unchanged:
            try:
                prior_manifest = season_store.prior_approved(key, number)
            except ValueError as exc:
                counts["failed"] += 1
                add_result(STATUS_FAILED, key=key, error=str(exc))
                continue
            prior_image_exists = False
            if prior_manifest is not None:
                try:
                    prior_season = season_store.validate_season(prior_manifest.get("season"))
                    prior_image_exists = season_store.season_portrait_path(key, prior_season).is_file()
                except ValueError:
                    prior_image_exists = False
            if prior_manifest is not None and prior_image_exists:
                if dry_run:
                    counts["carry_forward"] += 1
                    add_result(STATUS_CARRY_FORWARD, key=key, carry_forward=True,
                               prior_season=prior_manifest.get("season"), dry_run=True, error=None)
                    continue
                try:
                    carried = season_store.record_carry_forward(key, number, prior_manifest)
                except Exception as exc:
                    counts["failed"] += 1
                    add_result(STATUS_FAILED, key=key, error=f"{type(exc).__name__}: {exc}")
                    continue
                counts["carry_forward"] += 1
                add_result(
                    STATUS_CARRY_FORWARD,
                    key=key,
                    carry_forward=True,
                    prior_season=carried.get("prior", {}).get("season")
                    if isinstance(carried.get("prior"), Mapping) else prior_manifest.get("season"),
                    portrait_sha256=carried.get("portrait_sha256"),
                    error=None,
                )
                continue
            base_ref, base_bytes = _base_ref_and_bytes(key)
            if needs_base or base_bytes is None:
                counts["needs_base"] += 1
                add_result(STATUS_NEEDS_BASE, key=key, passes=[], error=None)
            else:
                counts["unchanged"] += 1
                add_result(STATUS_UNCHANGED, key=key, carry_forward=False, error=None)
            continue

        if needs_base:
            counts["needs_base"] += 1
            add_result(STATUS_NEEDS_BASE, key=key, passes=[], error=None)
            continue

        base_ref, base_bytes = _base_ref_and_bytes(key)
        try:
            prior_manifest, prior_bytes = _prior_and_bytes(key, number)
        except ValueError as exc:
            counts["failed"] += 1
            add_result(STATUS_FAILED, key=key, error=str(exc))
            continue
        if base_bytes is None and prior_bytes is None:
            counts["needs_base"] += 1
            add_result(STATUS_NEEDS_BASE, key=key, passes=[], error=None)
            continue

        try:
            rendered = _resolve_rendered_prompts(record, policy_cfg)
        except Exception as exc:
            error = f"prompts: {type(exc).__name__}: {exc}"
            error_attempt = None
            fallback_image = prior_bytes or base_bytes
            if not dry_run:
                counts["planned"] += 1
                if fallback_image is not None and _is_valid_png(fallback_image):
                    payload = _attempt_payload(
                        season=number, record=record, plan=plan, rendered=[], pass_provenance=[],
                        base_reference=base_ref, prior_manifest=prior_manifest,
                        prior_sha=_sha256_bytes(prior_bytes) if prior_bytes else None,
                        input_shas=[], error=error, final_route=None, final_backend=None,
                        final_model=None, seed=_optional_int(record.get("seed")),
                        config_hash=config_hash, request_config=request_config,
                    )
                    try:
                        saved = season_store.save_attempt(key, number, payload, fallback_image)
                        error_attempt = saved.get("attempt")
                    except Exception:
                        error_attempt = None
                counts["failed"] += 1
                add_result(STATUS_FAILED, key=key, attempt=error_attempt, error=error, passes=[])
            else:
                counts["planned"] += 1
                add_result(STATUS_PLANNED, key=key, error=error, passes=[])
            continue

        plan_hash = record.get("plan_hash") or _player_plan_hash(record)
        expected_prompt_sha = _combined_prompt_sha(rendered)

        # 3. Resume: skip completed successful attempts for the same plan hash/prompt/route.
        if resume and not rerun:
            try:
                prior_attempts = season_store.list_attempts(key, number)
            except Exception as exc:
                counts["failed"] += 1
                add_result(STATUS_FAILED, key=key, error=f"{type(exc).__name__}: {exc}")
                continue
            matching_success = None
            prior_failed: list[dict[str, Any]] = []
            for attempt in prior_attempts:
                same_plan = attempt.get("plan_hash") == plan_hash
                same_prompt = attempt.get("prompt_sha256") == expected_prompt_sha
                same_route = attempt.get("route") in expected_routes
                if not (same_plan and same_prompt and same_route):
                    continue
                if attempt.get("error"):
                    prior_failed.append(attempt)
                    continue
                qa = attempt.get("qa") if isinstance(attempt.get("qa"), Mapping) else {}
                if qa.get("eyeball") == "reject":
                    continue
                matching_success = attempt
            if matching_success is not None:
                counts["skipped_resume"] += 1
                add_result(
                    STATUS_SKIPPED_RESUME,
                    key=key,
                    attempt=matching_success.get("attempt"),
                    route=matching_success.get("route"),
                    backend=matching_success.get("backend"),
                    prompt_sha256=matching_success.get("prompt_sha256"),
                    seed=matching_success.get("seed"),
                    error=None,
                )
                continue
            if prior_failed and not retry_failed:
                last_failed = prior_failed[-1]
                counts["skipped_failed"] += 1
                add_result(
                    STATUS_SKIPPED_FAILED,
                    key=key,
                    attempt=last_failed.get("attempt"),
                    error=last_failed.get("error") or "prior attempt failed",
                )
                continue

        # Priority queue budget (audit-c5 F-A): charge --limit / --time-budget only when a row is
        # about to generate. Approved, blocked, ineligible, unchanged/carry-forward, needs_base,
        # skipped-failed and resume-skipped rows never consume a slot.
        queue_info = record.get("queue") if isinstance(record.get("queue"), Mapping) else {}
        is_queued_job = (queue_info.get("tier") is not None and not record.get("blocked")
                         and not record.get("needs_base"))
        if is_queued_job:
            defer_reason = None
            if limit_value is not None and processed_jobs >= limit_value:
                defer_reason = "limit"
            elif time_budget_value is not None and \
                    (clock_fn() - loop_started) >= time_budget_value:
                defer_reason = "time_budget"
            if defer_reason is not None:
                counts["deferred"] += 1
                add_result(
                    STATUS_DEFERRED,
                    key=key,
                    tier=queue_info.get("tier"),
                    priority=queue_info.get("priority"),
                    reason=defer_reason,
                    error=None,
                )
                continue
            processed_jobs += 1

        # 4. Dry run never calls a backend and writes nothing.
        if dry_run:
            counts["planned"] += 1
            add_result(
                STATUS_PLANNED,
                key=key,
                passes=[{"kind": p.get("kind"), "rule": p.get("rule")} for p in passes],
                route_order=effective_override or default_edit_order,
                route_policy=copy.deepcopy(plan_route_policy),
                backend=backend_name,
                error=None,
            )
            continue

        counts["planned"] += 1
        seed_value = _optional_int(record.get("seed"))
        working_image = prior_bytes or base_bytes
        last_good = working_image
        pass_provenance: list[dict[str, Any]] = []
        error: str | None = None
        final_provenance: dict[str, Any] | None = None
        current_route: str | None = None
        input_shas = [digest for digest in (
            base_ref.get("sha256") if isinstance(base_ref, Mapping) and base_ref.get("available") else None,
            _sha256_bytes(prior_bytes) if prior_bytes else None,
        ) if digest]

        for index, pass_entry in enumerate(passes):
            if index >= len(rendered):
                error = f"missing rendered prompt for pass {index + 1} ({pass_entry.get('kind')})"
                break
            prompt_entry = rendered[index]
            kind = str(prompt_entry.get("kind") or pass_entry.get("kind"))
            prompt_text = prompt_entry.get("prompt")
            if not isinstance(prompt_text, str) or not prompt_text.strip():
                error = f"empty rendered prompt for pass {index + 1} ({kind})"
                break
            pass_seed = _optional_int(pass_entry.get("pass_seed"))
            if pass_seed is None:
                pass_seed = seed_value
            if str(kind or "").strip().lower() not in season_policy.EDIT_PASS_KINDS:
                error = f"pass {index + 1} invalid_pass_kind: {kind!r}"
                break
            pass_order = _order_for_kind(kind)
            default_route = backend_name or (pass_order[0] if pass_order else None)
            route_cfg_for_refs = configs_by_route.get(
                backend_name or (pass_order[0] if pass_order else ""), request_config)
            donor_bytes = None
            if kind == "jersey":
                donor_bytes = _donor_plate_bytes(record, route_cfg_for_refs, policy_cfg.get("donor_dir"))
                if donor_bytes is None:
                    error = f"pass {index + 1} (jersey) failed: jersey_plate_missing"
                    break
            sheet_bytes = None
            if kind == "age_up" and (_is_canonical_sheet_pass(pass_entry, prompt_entry)
                                     or prompt_entry.get("template") == "canonical_sheet_stage"):
                sheet_value = _canonical_sheet_for_pass(record, pass_entry, prompt_entry)
                _, sheet_bytes = _staged_canonical_sheet(sheet_value)
                if sheet_bytes is None:
                    error = f"pass {index + 1} (age_up) failed: canonical_sheet_missing"
                    break
                expected_sheet = record.get("canonical_sheet")
                expected_sheet_sha = expected_sheet.get("sha256") \
                    if isinstance(expected_sheet, Mapping) else None
                if expected_sheet_sha and _sha256_bytes(sheet_bytes) != expected_sheet_sha:
                    error = f"pass {index + 1} (age_up) failed: canonical_sheet_sha_mismatch"
                    break
            refs = _refs_for_pass(kind, working_image=working_image, base_bytes=base_bytes,
                                  donor_plate_bytes=donor_bytes, sheet_bytes=sheet_bytes)
            request = season_backends.PortraitRequest(
                kind=kind,
                prompt=prompt_text,
                ref_images=refs,
                size=DEFAULT_SIZE,
                seed=pass_seed,
                config=request_config,
            )
            prompt_sha = season_prompts.prompt_sha256(prompt_text)
            try:
                if generate is not None:
                    raw_result = generate(request)
                    if isinstance(raw_result, tuple) and len(raw_result) == 2:
                        raw_image, extra = raw_result
                    else:
                        raw_image, extra = raw_result, {}
                    if not isinstance(extra, Mapping):
                        extra = {}
                    image_bytes = _ensure_png(raw_image)
                    route_name = extra.get("route")
                    if route_name is None:
                        route_name = default_route or "injected"
                    route_name = str(route_name)
                    if route_name.strip().lower() in season_backends.PAID_OR_UNSUPPORTED_ROUTES:
                        raise season_backends.SeasonBackendError(
                            f"refused paid/unsupported route {route_name!r} from generate()")
                    if route_name.strip().lower() == "codex":
                        raise season_backends.SeasonBackendError(
                            f"refused codex route for seasonal pass kind {kind!r}; codex is reserved "
                            "for initial base headshot generation")
                    backend_value = str(extra.get("backend") or route_name)
                    model_value = extra.get("model")
                    if model_value is None:
                        model_value = route_name
                    route_cfg = configs_by_route.get(route_name, request_config)
                    prov = season_backends.build_provenance(
                        route=route_name,
                        backend=backend_value,
                        model=model_value,
                        prompt=prompt_text,
                        seed=pass_seed,
                        config=route_cfg,
                        attempts=extra.get("attempts"),
                        ref_images=refs,
                        size=request.size,
                    )
                    for extra_key, extra_value in extra.items():
                        if extra_key in ("route", "backend", "prompt_sha256", "seed",
                                         "ref_image_sha256", "size"):
                            continue
                        prov[extra_key] = extra_value
                    if extra.get("attempts") is not None:
                        prov["attempts"] = list(extra["attempts"])
                else:
                    image_bytes, prov = season_backends.generate_with_fallback(
                        request,
                        route_order=pass_order if backend_name is None else None,
                        configs=configs_by_route,
                        backend=backend_name,
                        route_policy=plan_route_policy,
                    )
                    image_bytes = _ensure_png(image_bytes)
            except Exception as exc:
                current_route = backend_name or (pass_order[0] if pass_order else current_route)
                pass_provenance.append({
                    "kind": kind,
                    "rule": pass_entry.get("rule"),
                    "route": current_route,
                    "backend": current_route,
                    "model": None,
                    "prompt_sha256": prompt_sha,
                    "prompt_template": prompt_entry.get("template"),
                    "seed": pass_seed,
                    "sha256": None,
                    "config_sha256": season_backends.config_sha256(
                        configs_by_route.get(current_route or "", request_config)),
                    "ref_image_sha256": season_backends.ref_image_sha256(refs),
                    "error": str(exc),
                })
                error = f"pass {index + 1} ({kind}) failed: {type(exc).__name__}: {exc}"
                break
            final_provenance = prov
            current_route = str(prov.get("route") or current_route or "")
            pass_provenance.append({
                "kind": kind,
                "rule": pass_entry.get("rule"),
                "route": prov.get("route"),
                "backend": prov.get("backend"),
                "model": prov.get("model"),
                "prompt_sha256": prompt_sha,
                "prompt_template": prompt_entry.get("template"),
                "seed": pass_seed,
                "sha256": _sha256_bytes(image_bytes),
                "config_sha256": prov.get("config_sha256"),
                "ref_image_sha256": prov.get("ref_image_sha256") or season_backends.ref_image_sha256(refs),
                "attempts": list(prov.get("attempts") or []),
            })
            working_image = image_bytes
            last_good = image_bytes

        final_route = final_backend = final_model = None
        if final_provenance is not None:
            final_route = final_provenance.get("route")
            final_backend = final_provenance.get("backend")
            final_model = final_provenance.get("model")
        if final_route is None:
            if pass_provenance:
                final_route = pass_provenance[-1].get("route")
                final_backend = pass_provenance[-1].get("backend")
            if final_route is None:
                final_route = backend_name or (
                    _order_for_kind(passes[0].get("kind"))[0]
                    if passes and _order_for_kind(passes[0].get("kind")) else None)
            if final_backend is None:
                final_backend = final_route

        saved_attempt: dict[str, Any] | None = None
        if error is None:
            final_image = working_image
            payload = _attempt_payload(
                season=number, record=record, plan=plan, rendered=rendered,
                pass_provenance=pass_provenance, base_reference=base_ref,
                prior_manifest=prior_manifest,
                prior_sha=_sha256_bytes(prior_bytes) if prior_bytes else None,
                input_shas=input_shas, error=None, final_route=final_route,
                final_backend=final_backend, final_model=final_model, seed=seed_value,
                config_hash=config_hash, request_config=request_config,
            )
            try:
                saved_attempt = season_store.save_attempt(key, number, payload, final_image)
            except Exception as exc:
                error = f"save_attempt failed: {type(exc).__name__}: {exc}"
        if error is None and saved_attempt is not None:
            counts["ran"] += 1
            add_result(
                STATUS_RAN,
                key=key,
                attempt=saved_attempt.get("attempt"),
                route=saved_attempt.get("route"),
                backend=saved_attempt.get("backend"),
                model=saved_attempt.get("model"),
                prompt_sha256=saved_attempt.get("prompt_sha256"),
                seed=saved_attempt.get("seed"),
                portrait_sha256=saved_attempt.get("portrait_sha256"),
                passes=pass_provenance,
                error=None,
            )
            continue

        # 5. Failure: record an error attempt (with a valid fallback PNG) and move on.
        counts["failed"] += 1
        error_attempt_number = None
        fallback_image = last_good or working_image
        if fallback_image is not None and _is_valid_png(fallback_image):
            payload = _attempt_payload(
                season=number, record=record, plan=plan, rendered=rendered,
                pass_provenance=pass_provenance, base_reference=base_ref,
                prior_manifest=prior_manifest,
                prior_sha=_sha256_bytes(prior_bytes) if prior_bytes else None,
                input_shas=input_shas, error=error, final_route=final_route,
                final_backend=final_backend, final_model=final_model, seed=seed_value,
                config_hash=config_hash, request_config=request_config,
            )
            try:
                failed_attempt = season_store.save_attempt(key, number, payload, fallback_image)
                error_attempt_number = failed_attempt.get("attempt")
            except Exception as exc:
                error = f"{error}; could not record failed attempt: {type(exc).__name__}: {exc}"
        add_result(
            STATUS_FAILED,
            key=key,
            attempt=error_attempt_number,
            route=final_route,
            backend=final_backend,
            model=final_model,
            prompt_sha256=_combined_prompt_sha(rendered),
            seed=seed_value,
            passes=pass_provenance,
            error=error,
        )

    finished_at = _utc_now()
    report: dict[str, Any] = {
        "season": number,
        "kind": RUN_LOG_KIND,
        "dry_run": bool(dry_run),
        "started_at": started_at,
        "finished_at": finished_at,
        "plan_id": plan.get("plan_id"),
        "backend": backend_name,
        "route_order": effective_override or default_edit_order,
        "route_policy": copy.deepcopy(plan_route_policy),
        "route_override": effective_override is not None,
        "resume": bool(resume),
        "retry_failed": bool(retry_failed),
        "rerun": bool(rerun),
        "config_hash": config_hash,
        "counts": counts,
        "results": results,
        "run_log": None,
        "approved_written": False,
    }
    # Update and persist the per-season backlog state (defers survive for a clean resume).
    by_key_result = {str(row.get("key")): row for row in results if row.get("key") is not None}
    for key, entry in backlog_entries.items():
        row = by_key_result.get(key)
        if row is not None:
            entry["status"] = row.get("status")
            entry["attempt"] = row.get("attempt")
            entry["error"] = row.get("error")
            entry["updated_at"] = finished_at
            if row.get("reason"):
                entry["defer_reason"] = row.get("reason")
    backlog_payload = {
        "schema_version": 1,
        "kind": "season_backlog",
        "season": number,
        "plan_id": plan_id,
        "updated_at": finished_at,
        "queue_order": [str(r.get("player_key")) for r in records if r.get("player_key") is not None],
        "entries": backlog_entries,
        "counts": {
            status: sum(1 for entry in backlog_entries.values() if entry.get("status") == status)
            for status in sorted({str(entry.get("status")) for entry in backlog_entries.values()})
        },
        "deferred": sorted(key for key, entry in backlog_entries.items()
                           if entry.get("status") == STATUS_DEFERRED),
    }
    report["backlog"] = backlog_payload
    if not dry_run:
        stamp = _unique_run_stamp(number, started)
        log_path = season_store.season_dir(number) / f"run_{stamp}.json"
        report["run_log"] = str(log_path)
        season_store.write_run_log(number, report, utc_stamp=stamp)
        season_store.write_backlog(number, backlog_payload)
    return report


# --- status ---------------------------------------------------------------------------------------
def season_status(season: Any) -> dict[str, Any]:
    """Season ledger counts and per-key state (planned/attempted/approved/rejected/etc.)."""
    number = season_store.validate_season(season)
    plan = None
    plan_exists = season_store.plan_path(number).is_file()
    if plan_exists:
        plan = season_store.load_plan(number)
    plan_records = list(plan.get("players") or []) if isinstance(plan, Mapping) else []
    approved_rows: dict[str, dict[str, Any]] = {}
    for manifest in season_store.iter_season(number):
        key = manifest.get("player_key")
        if key:
            approved_rows[str(key)] = manifest

    ordered_keys: list[str] = []
    seen: set[str] = set()
    plan_by_key: dict[str, Mapping[str, Any]] = {}
    for record in plan_records:
        key = record.get("player_key") if isinstance(record, Mapping) else None
        if not key:
            continue
        key_text = str(key)
        if key_text not in seen:
            seen.add(key_text)
            ordered_keys.append(key_text)
        plan_by_key[key_text] = record
    for key in sorted(approved_rows):
        if key not in seen:
            seen.add(key)
            ordered_keys.append(key)

    counts = {
        "planned": 0,
        "attempted": 0,
        "approved": 0,
        "rejected": 0,
        "missing_base": 0,
        "carry_forward": 0,
        "blocked": 0,
        "failed": 0,
        "unchanged": 0,
    }
    players: dict[str, dict[str, Any]] = {}
    for key in ordered_keys:
        record = plan_by_key.get(key)
        manifest = approved_rows.get(key)
        attempts: list[dict[str, Any]] = []
        try:
            attempts = season_store.list_attempts(key, number)
        except Exception:
            attempts = []
        latest_attempt = attempts[-1].get("attempt") if attempts else None
        latest_success = None
        try:
            success = season_store.latest_successful_attempt(key, number)
            if success is not None:
                latest_success = success.get("attempt")
        except Exception:
            latest_success = None
        rejected_attempts = [
            att.get("attempt") for att in attempts
            if ((att.get("qa") if isinstance(att.get("qa"), Mapping) else {}).get("eyeball") == "reject")
        ]
        latest_attempt_row = attempts[-1] if attempts else None
        latest_rejected = bool(
            latest_attempt_row
            and isinstance(latest_attempt_row.get("qa"), Mapping)
            and latest_attempt_row["qa"].get("eyeball") == "reject"
        )
        latest_failed = bool(latest_attempt_row and latest_attempt_row.get("error"))
        planned = record is not None
        missing_base = False
        if record is not None:
            missing_base = bool(record.get("needs_base"))
        if not missing_base and isinstance(manifest, Mapping) and manifest.get("base") is None:
            try:
                missing_base = not season_store.base_reference(key).get("available")
            except ValueError:
                missing_base = False
        blocked = bool(record.get("blocked")) if record is not None else False
        approved = manifest is not None
        carry_forward = bool(manifest.get("carry_forward")) if manifest is not None else False
        unchanged = bool(record.get("unchanged")) if record is not None else False

        if approved:
            state = "carry_forward" if carry_forward else "approved"
        elif latest_rejected:
            state = "rejected"
        elif attempts:
            state = "attempted"
        elif missing_base:
            state = "missing_base"
        elif blocked:
            state = "blocked"
        elif planned:
            state = "planned"
        else:
            state = "missing"

        row = {
            "player_key": key,
            "name": (manifest.get("name") if isinstance(manifest, Mapping) else None)
            or (record.get("name") if record is not None else None) or "",
            "state": state,
            "planned": planned,
            "attempted": bool(attempts),
            "attempts": len(attempts),
            "latest_attempt": latest_attempt,
            "latest_successful_attempt": latest_success,
            "approved": approved,
            "approved_attempt": manifest.get("attempt") if isinstance(manifest, Mapping) else None,
            "carry_forward": carry_forward,
            "rejected": bool(rejected_attempts),
            "latest_rejected": latest_rejected,
            "failed": latest_failed or bool(
                latest_attempt_row and latest_attempt_row.get("error") and not approved),
            "missing_base": missing_base,
            "blocked": blocked,
            "eligible": bool(record.get("eligible")) if record is not None else (
                approved and not missing_base),
            "unchanged": unchanged,
            "needs_pgid": bool(record.get("needs_pgid")) if record is not None else False,
        }
        players[key] = row
        if planned:
            counts["planned"] += 1
        if attempts:
            counts["attempted"] += 1
        if approved:
            counts["approved"] += 1
        if rejected_attempts:
            counts["rejected"] += 1
        if missing_base:
            counts["missing_base"] += 1
        if carry_forward:
            counts["carry_forward"] += 1
        if blocked:
            counts["blocked"] += 1
        if latest_failed and not approved:
            counts["failed"] += 1
        if unchanged:
            counts["unchanged"] += 1

    return {
        "season": number,
        "plan_exists": plan_exists,
        "plan_id": plan.get("plan_id") if isinstance(plan, Mapping) else None,
        "plan_counts": plan.get("counts") if isinstance(plan, Mapping) else None,
        "counts": counts,
        "players": players,
    }


# --- appearance_state_v1 migration preview/write ------------------------------------------------
def _migrate_state_for_key(key: str, manifest: Mapping[str, Any], season: int | None,
                           cfg: Mapping[str, Any]) -> dict[str, Any]:
    existing = manifest.get("appearance_state_v1")
    if isinstance(existing, Mapping):
        return season_store.validate_appearance_state(existing)
    seed_season = season
    if seed_season is None:
        raw_class_season = manifest.get("class_season")
        try:
            seed_season = season_store.validate_season(raw_class_season)
        except ValueError:
            seed_season = 2035
    context: dict[str, Any] = {
        "player_key": key,
        "season": seed_season,
        "name": manifest.get("name"),
        "position": manifest.get("position"),
        "pgid": manifest.get("pgid"),
        "team": manifest.get("team"),
        "jersey_number": manifest.get("jersey_number"),
        "age": manifest.get("age"),
        "base_metadata": manifest.get("base_metadata") if isinstance(manifest.get("base_metadata"), Mapping) else {},
    }
    state = season_policy.initial_state(context, None, cfg)
    state = copy.deepcopy(dict(state))
    state["state_source"] = "inferred_from_base"
    for field in ("age",):
        if state.get(field) is None:
            state.pop(field, None)
    for field in ("hair_texture", "hair_length", "hair_style", "hair_color", "facial_hair"):
        if not isinstance(state.get(field), str) or not state[field].strip():
            state[field] = "clean" if field == "facial_hair" else (
                "short" if field in ("hair_length", "hair_style") else (
                    "black" if field == "hair_color" else (
                        "straight" if field == "hair_texture" else "short hair")))
    if not isinstance(state.get("jewelry"), list):
        state["jewelry"] = []
    return season_store.validate_appearance_state(state)


def migrate_states(
    season: Any = None,
    *,
    write: bool = False,
    config: Any = None,
    keys: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Preview or write base manifest ``appearance_state_v1`` (never touches ids/source/season data)."""
    number = season_store.validate_season(season) if season is not None else None
    cfg = season_policy.normalize_config(config)
    selected = [season_store.validate_key(key) for key in keys] if keys is not None \
        else season_store.iter_manifest_keys()
    states: dict[str, dict[str, Any]] = {}
    for key in selected:
        manifest = season_store.base_manifest(key)
        if not manifest:
            continue
        states[key] = _migrate_state_for_key(key, manifest, number, cfg)
    summary = season_store.migrate_all(states, write=write, keys=selected)
    summary["season"] = number
    summary["write"] = bool(write)
    return summary



__all__ = [
    "SeasonRunnerError",
    "PLAN_KIND",
    "PLAN_SCHEMA_VERSION",
    "RUN_LOG_KIND",
    "STATUS_RAN",
    "STATUS_PLANNED",
    "STATUS_SKIPPED_APPROVED",
    "STATUS_SKIPPED_RESUME",
    "STATUS_SKIPPED_FAILED",
    "STATUS_FAILED",
    "STATUS_CARRY_FORWARD",
    "STATUS_NEEDS_BASE",
    "STATUS_UNCHANGED",
    "STATUS_BLOCKED",
    "parse_mapping_arg",
    "build_season_plan",
    "run_season",
    "season_status",
    "migrate_states",
]
