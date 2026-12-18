"""Offline/replay runner for the evidence-dossier + slim-tool-loop experiment (U3).

Offline by default: `--dry-run` compiles frozen prompts, builds/validates dossiers, runs the
leakage/preflight gates and writes the E1-compatible artifact skeleton without constructing any
model client. `--live` (only after JR's model-cast read and explicit Go budget approval) runs the
paired arms through the production `SwarmDispatcher._execute_agent` capture path with the
database opened read-only and never writes `news_feed`, memory or `llm_usage`.

  python3 -m tools.dossier_loop_experiment --season 2036 --week 18 --dry-run
  python3 -m tools.dossier_loop_experiment --replay verify_output/dossier_experiment/<run>
"""
from __future__ import annotations

import argparse
import csv
import datetime
import hashlib
import json
import math
import os
import random
import re
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from newsroom.dossier import (  # noqa: E402
    DEFAULT_FRESHNESS,
    DOSSIER_SCHEMA_VERSION,
    build_article_dossier,
    dossier_preflight,
)
from newsroom.run_context import article_run_context, cutoff_week, is_visible_week  # noqa: E402
from newsroom.tool_loop.evidence_prompt import (  # noqa: E402
    KNOWN_TOOL_NAMES,
    assert_no_unavailable_tool_mentions,
    config_sha256,
    load_dossier_templates,
    slim_tool_names_for,
    slim_tool_plan,
)
from newsroom.tool_loop.planner import (  # noqa: E402
    EVIDENCE_PACK_SCHEMA_VERSION,
    load_planner_config,
    planner_model_default,
)
from newsroom.tool_loop.tool_cache import ToolResultCache  # noqa: E402

DEFAULT_DB = "host=localhost dbname=madden_2036 user=postgres password=postgres"
DEFAULT_SLOTS = ["Hero Slot", "Slot 4", "Fantasy 1", "Slot 1"]
DEFAULT_ARMS = ["full", "dossier_slim"]
WRITER_MODEL_ENV = "NEWSROOM_MODEL"
DEFAULT_WRITER_MODEL = "glm-5.3-flash"
FACT_GATE_MODEL = "deepseek-v4.1-flash"
TEMPERATURE = 0.7
GO_SESSION_PREFIX = "mu-dossier-exp"
PLANNER_CONFIG_SHA = config_sha256(os.path.join(ROOT, "newsroom", "config", "planner.json"))
DOSSIER_CONFIG_SHA = config_sha256(os.path.join(ROOT, "newsroom", "config", "dossier_templates.json"))
SLIM_CONFIG_SHA = config_sha256(os.path.join(ROOT, "newsroom", "config", "slim_tool_sets.json"))


# --------------------------------------------------------------------------- read-only / manifest

def configure_read_only_db(dsn: str) -> dict:
    """Point the process at `dsn` read-only (PGOPTIONS + DATABASE_URL) and return the env proof."""
    from tools.llm_compare import use_database_read_only
    use_database_read_only(dsn)
    opts = os.environ.get("PGOPTIONS", "")
    if "default_transaction_read_only=on" not in opts:
        os.environ["PGOPTIONS"] = (opts + " -c default_transaction_read_only=on").strip()
    return {"DATABASE_URL": os.environ["DATABASE_URL"], "PGOPTIONS": os.environ["PGOPTIONS"]}


def assert_read_only_db() -> bool:
    opts = os.environ.get("PGOPTIONS", "")
    return "default_transaction_read_only=on" in opts


def git_commit() -> str:
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True,
                             cwd=ROOT, timeout=10)
        if out.returncode == 0:
            return out.stdout.strip()
    except Exception:
        pass
    return "unknown"


def sha256_json(value) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def brief_sha256(job: dict) -> str:
    brief = job.get("brief")
    if brief is None:
        brief = {"task_instruction": job.get("task_instruction") or ""}
    return sha256_json(brief)


def _slim_plan(job: dict) -> dict:
    at = job.get("article_type_id") or job.get("article_type")
    return slim_tool_plan(at, known_tool_names=set(KNOWN_TOOL_NAMES) | {"get_quotes"})


def build_manifest(*, season: int, week: int, slots: list[str], arms: list[str],
                   jobs: list[dict], dossiers: dict | None = None,
                   writer_model: str | None = None, planner_model: str | None = None,
                   allowance_before=None, allowance_after=None,
                   writer_model_route: str = "go-only", extra: dict | None = None,
                   max_output_tokens: int | None = None) -> dict:
    writer_model = writer_model or os.environ.get(WRITER_MODEL_ENV) or DEFAULT_WRITER_MODEL
    planner_model = planner_model or planner_model_default()
    job_rows = []
    for job in jobs:
        job_rows.append({
            "slot": job.get("slot"),
            "article_type": job.get("article_type_id") or job.get("article_type"),
            "article_type_name": job.get("article_type_name"),
            "agent_id": job.get("agent_id") or (job.get("agent_record") or [None])[0],
            "archetype": job.get("archetype"),
            "team_id": job.get("team_id"),
            "desk": job.get("desk"),
            "brief_sha256": brief_sha256(job),
            "dossier_sha256": (sha256_json(dossiers[job.get("slot")]) if dossiers and job.get("slot") in dossiers else None),
            "dossier_id": (dossiers[job.get("slot")] or {}).get("dossier_id") if dossiers and job.get("slot") in dossiers else None,
            "fallback_full": bool(_slim_plan(job).get("fallback_full")),
            "fallback_reason": _slim_plan(job).get("reason"),
        })
    manifest = {
        "schema_version": "mu.dossier_experiment_manifest/v1",
        "commit": git_commit(),
        "prompt_builder": "swarm_dispatcher.compile_agent_prompt",
        "dossier_schema_version": DOSSIER_SCHEMA_VERSION,
        "pack_schema_version": EVIDENCE_PACK_SCHEMA_VERSION,
        "dossier_templates_sha256": DOSSIER_CONFIG_SHA,
        "slim_tool_sets_sha256": SLIM_CONFIG_SHA,
        "planner_config_sha256": PLANNER_CONFIG_SHA,
        "writer_model": writer_model,
        "planner_model": planner_model,
        "fact_gate_model": os.environ.get("FACT_GATE_MODEL") or FACT_GATE_MODEL,
        "temperature": TEMPERATURE,
        "max_output_tokens": (int(max_output_tokens) if max_output_tokens is not None
                              else EXPERIMENT_MAX_OUTPUT_TOKENS),
        "thinking_effort": "default",
        "retry_policy": "go_client media_guard retry_options (MU_MEDIA_RETRY_ATTEMPTS)",
        "go_session_prefix": GO_SESSION_PREFIX,
        "season": int(season),
        "week": int(week),
        "slots": list(slots),
        "arms": list(arms),
        "jobs": job_rows,
        "model_route_check": {"writer": writer_model_route, "provider": "opencode-go",
                              "paid_api": False},
        "allowance": {"before": allowance_before, "after": allowance_after},
        "read_only": True,
    }
    if extra:
        manifest.update(extra)
    return manifest


# --------------------------------------------------------------------------- jobs / arm prompts

def plan_jobs(dispatcher, season: int, week: int, slots: list[str]) -> list[dict]:
    """Compiled jobs for the named slots from production commissioning, with compile metadata.

    Mirrors tools/article_model_compare.py plan_jobs and additionally carries the brief, slot
    target and agent record so every arm can be recompiled from the same frozen inputs.
    """
    from db.db_handler import DatabaseHandler
    from newsroom.swarm_dispatcher import build_weekly_assignment_brief

    wanted = {s.strip().lower() for s in slots}
    jobs = []
    brief = None
    national = dispatcher.commission_weekly_editorial_slate(season, week, target_articles=None)
    for item in national:
        slot = (item.get("slot") or "").strip()
        if wanted and slot.lower() not in wanted:
            continue
        agent = item["agent_record"]
        target = item.get("target")
        subject_team_id = target["team_id"] if target else agent[5]
        if brief is None:
            brief = build_weekly_assignment_brief(DatabaseHandler().db_conn_info, season=season, week=week)
        prompt = dispatcher.compile_agent_prompt(
            agent[0], agent[1], agent[2], agent[3], agent[4], subject_team_id,
            brief, season, week, "ARTICLE", article_type=item["article_type_id"], slot_target=target,
        )
        jobs.append({
            "slot": slot, "article_type_id": item["article_type_id"],
            "article_type_name": item["article_type_name"], "display_name": item["display_name"],
            "handle": item["handle"], "archetype": item["archetype"], "team_id": subject_team_id,
            "desk": "national", "desk_note": None, "agent_record": agent,
            "agent_id": agent[0], "brief": brief, "slot_target": target,
            "system_instruction": prompt["system_instruction"],
            "task_instruction": prompt["task_instruction"],
        })
    if any(w.startswith("fantasy") for w in wanted):
        from newsroom.fantasy_desk import fantasy_phase, fantasy_week_label
        phase = fantasy_phase(week)
        for item in (dispatcher.commission_fantasy_slate(season, week) if phase else []):
            slot = (item.get("slot") or "").strip()
            if slot.lower() not in wanted:
                continue
            agent = item["agent_record"]
            fbrief = {
                "desk": "Mu Fantasy", "season": season, "publication_week": week, "fantasy_phase": phase,
                "this_week": fantasy_week_label(week) if week > 1 else "preseason draft prep",
                "results_available_through_week": week - 1, "scoring": "full PPR",
            }
            prompt = dispatcher.compile_agent_prompt(
                agent[0], agent[1], agent[2], agent[3], agent[4], None, fbrief, season, week, "ARTICLE",
                article_type=item["article_type_id"], desk_note=item["desk_note"],
            )
            jobs.append({
                "slot": slot, "article_type_id": item["article_type_id"],
                "article_type_name": item["article_type_name"], "display_name": item["display_name"],
                "handle": item.get("handle") or agent[3], "archetype": item["archetype"], "team_id": None,
                "desk": "fantasy", "desk_note": item["desk_note"], "agent_record": agent,
                "agent_id": agent[0], "brief": fbrief, "slot_target": None,
                "system_instruction": prompt["system_instruction"],
                "task_instruction": prompt["task_instruction"],
            })
    return jobs


def compile_arm_prompt(dispatcher, job: dict, arm: str, season: int, week: int, *,
                       dossier: dict | None = None, tool_runner=None, dossier_cache=None,
                       max_output_tokens: int | None = None) -> dict:
    """Compile the frozen prompt for one arm/slot from the same job inputs."""
    arm = str(arm)
    if arm == "full":
        # M-5929 F2: the control arm must carry every key `_execute_agent` reads (content_type,
        # article_type, temporal fields); the production prompt fields stay byte-identical.
        prompt = {
            "agent_id": job.get("agent_id"),
            "slot": job["slot"], "article_type_id": job["article_type_id"],
            "article_type": job["article_type_id"],
            "article_type_name": job["article_type_name"], "display_name": job["display_name"],
            "handle": job["handle"], "archetype": job["archetype"], "team_id": job["team_id"],
            "desk": job["desk"], "desk_note": job.get("desk_note"),
            "content_type": job.get("content_type", "ARTICLE"),
            "playoff_override": job.get("playoff_override"),
            "temporal_mode": job.get("temporal_mode"),
            "recap_week": job.get("recap_week"),
            "preview_week": job.get("preview_week"),
            "system_instruction": job["system_instruction"],
            "task_instruction": job["task_instruction"],
            "evidence_mode": "full",
        }
        if max_output_tokens:
            prompt["max_output_tokens"] = int(max_output_tokens)
        return prompt
    agent = job.get("agent_record") or [
        job.get("agent_id"), job.get("archetype"), "", job.get("handle", ""), job.get("display_name", "")] + [job.get("team_id")]
    kwargs = {
        "article_type": job["article_type_id"], "slot_target": job.get("slot_target"),
        "desk_note": job.get("desk_note"), "evidence_mode": arm, "slot": job["slot"],
        "tool_runner": tool_runner, "dossier_cache": dossier_cache,
    }
    if dossier is not None:
        kwargs["dossier"] = dossier
    prompt = dispatcher.compile_agent_prompt(
        agent[0] if isinstance(agent, (list, tuple)) else job.get("agent_id"),
        job["archetype"], agent[2] if isinstance(agent, (list, tuple)) and len(agent) > 2 else "",
        job["handle"], job["display_name"], job["team_id"], job["brief"], season, week, "ARTICLE",
        **kwargs,
    )
    _plan = slim_tool_plan(job["article_type_id"], known_tool_names=set(KNOWN_TOOL_NAMES) | {"get_quotes"})
    out = {
        **prompt,
        "slot": job["slot"], "article_type_id": job["article_type_id"],
        "article_type_name": job["article_type_name"], "display_name": job["display_name"],
        "handle": job["handle"], "archetype": job["archetype"], "team_id": job["team_id"],
        "desk": job["desk"], "desk_note": job.get("desk_note"),
        "evidence_mode": arm,
        "fallback_full": bool(_plan.get("fallback_full")),
        "fallback_reason": _plan.get("reason"),
    }
    if max_output_tokens:
        out["max_output_tokens"] = int(max_output_tokens)
    return out


# --------------------------------------------------------------------------- leakage / preflight

def leakage_context_check(season: int, week: int) -> dict:
    """Check the as-of-week context itself hides the publication week."""
    errors = []
    with article_run_context(int(season), int(week)):
        cut = cutoff_week(int(season))
        if cut != int(week):
            errors.append(f"cutoff_week({season})={cut}, expected {week}")
        if is_visible_week(int(season), int(week)):
            errors.append(f"publication week {week} is visible")
        if int(week) > 1 and not is_visible_week(int(season), int(week) - 1):
            errors.append(f"week {week - 1} is not visible")
        if is_visible_week(int(season) + 1, 1):
            errors.append("next season is visible")
    return {"ok": not errors, "errors": errors}


_RESULT_KEYS = (
    "home_score", "away_score", "team_score", "opponent_score", "score", "final_score",
    "home_points", "away_points", "home_pts", "away_pts", "team_points", "opponent_points",
    "margin", "outcome", "result", "winner", "loser", "winner_name", "loser_name",
)
_EMPTY_OUTCOME = {"", "UPCOMING", "SCHEDULED", "NOT PLAYED", "TBD", "TBA", "NONE", "NULL"}
_UPCOMING_STATUS = {"", "SCHEDULED", "UPCOMING", "NOT PLAYED", "TBD", "TBA"}
_SCORE_RE = re.compile(r"\b\d{1,3}\s*[-\u2013]\s*\d{1,3}\b")
_PROSE_RESULT_VERB_RE = re.compile(
    r"\b(?:beat|beats|defeated|defeats|lost to|loses to|fell to|falls to|topped|routed|"
    r"shut out|tied|ties|won|wins|final score|outcome)\b", re.I)


def _row_week_value(value):
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    match = re.search(r"(\d+)", str(value))
    return int(match.group(1)) if match else None


def _has_result_value(row: dict) -> bool:
    """True when a future row carries a played result (score, margin, outcome, winner)."""
    status = str(row.get("status") or "").strip().upper()
    outcome = str(row.get("outcome") or "").strip().upper()
    upcoming = status in _UPCOMING_STATUS and (not outcome or outcome in _EMPTY_OUTCOME)
    for key in _RESULT_KEYS:
        if key not in row:
            continue
        val = row.get(key)
        if val is None:
            continue
        if key in ("outcome", "result", "winner", "loser", "winner_name", "loser_name"):
            if str(val).strip().upper() in _EMPTY_OUTCOME:
                continue
            return True
        if isinstance(val, str) and val.strip().upper() in _EMPTY_OUTCOME:
            continue
        # Unplayed fixtures may carry 0-0 score placeholders; any non-zero score is a result.
        if upcoming and isinstance(val, (int, float)) and float(val) == 0.0:
            continue
        return True
    return False


def _scan_structured_leak(value, season: int, week: int, path: str = "",
                          *, allow_future_rows: bool = False,
                          future_context: bool = False) -> list[str]:
    errors = []
    if isinstance(value, dict):
        row_week = _row_week_value(value.get("week"))
        row_season = value.get("season")
        try:
            if row_season is not None and int(row_season) > int(season):
                errors.append(f"{path}: later season {row_season} > {season}")
        except Exception:
            pass
        is_future = future_context
        if row_week is not None and row_week >= int(week):
            is_future = True
            if not allow_future_rows:
                status = str(value.get("status") or "").strip().upper()
                if status == "COMPLETED":
                    errors.append(f"{path}: week {row_week} >= publication week {week} has COMPLETED status")
                elif _has_result_value(value):
                    errors.append(f"{path}: week {row_week} >= publication week {week} carries a result")
        elif is_future and not allow_future_rows and value is not None:
            # Nested result block under a future week row (e.g. {"week":18,"final":{...}}).
            if _has_result_value(value) and not any(k in ("week", "season") for k in value):
                errors.append(f"{path}: nested result under a week >= publication week {week}")
        for key, item in value.items():
            errors.extend(_scan_structured_leak(
                item, season, week, f"{path}.{key}" if path else str(key),
                allow_future_rows=allow_future_rows, future_context=is_future))
    elif isinstance(value, list):
        for idx, item in enumerate(value):
            errors.extend(_scan_structured_leak(
                item, season, week, f"{path}[{idx}]", allow_future_rows=allow_future_rows,
                future_context=future_context))
    elif isinstance(value, str):
        stripped = value.strip()
        if stripped[:1] in ("{", "["):
            try:
                errors.extend(_scan_structured_leak(
                    json.loads(stripped), season, week, path,
                    allow_future_rows=allow_future_rows, future_context=future_context))
            except Exception:
                pass
    return errors


def _scan_prose_future_results(text: str, season: int, week: int, path: str) -> list[str]:
    errors = []
    body = text or ""
    for match in re.finditer(r"\b(?:Week|Wk\.?)\s*(\d+)\b", body, re.I):
        if int(match.group(1)) < int(week):
            continue
        # Keep to the sentence carrying this week reference so an earlier Week-17 result does not
        # taint a safe "Week 18: at GB, not played" fixture note.
        left = max(body.rfind(".", 0, match.start()), body.rfind("\n", 0, match.start())) + 1
        ends = [pos for pos in (body.find(".", match.end()), body.find("\n", match.end())) if pos >= 0]
        right = min(ends) if ends else len(body)
        window = body[left:right]
        w_marker = re.search(r"\b(?:W|L|T)\s+\d{1,3}\s*[-\u2013]\s*\d{1,3}\b", window, re.I)
        has_score = bool(_SCORE_RE.search(window))
        has_verb = bool(_PROSE_RESULT_VERB_RE.search(window))
        if w_marker or (has_score and has_verb) or (has_verb and re.search(
                r"\b(?:in\s+)?(?:Week|Wk\.?)\s*\d+\b", window, re.I)
                and not re.search(r"\b(?:host|hosts|visit|visits|face|faces|at|vs\.?|@)\b",
                                  window, re.I)):
            errors.append(f"{path}: prose mentions a Week {match.group(1)} result >= publication week {week}")
    return errors


def leakage_findings(dossier: dict, season: int, week: int) -> dict:
    """Scan a dossier for future/today results and mislabeled latest-only fields."""
    errors = []
    context = leakage_context_check(season, week)
    errors.extend(context["errors"])
    if not dossier:
        return {"ok": False, "errors": errors + ["no dossier"]}
    freshness = dossier.get("freshness") or {}
    if list(freshness.get("latest_only_fields") or []) != list(DEFAULT_FRESHNESS["latest_only_fields"]):
        errors.append("freshness.latest_only_fields differs from the shared contract")
    future_week_sections = {"weekly_slate", "game_box_score", "week_results", "recent_articles"}
    transactions_sections = {"transactions", "league_transactions"}
    for section in dossier.get("sections") or []:
        sid = section.get("id")
        source = section.get("source") or {}
        args = source.get("args") or {}
        call_args = (args.get("calls") if isinstance(args, dict) and isinstance(args.get("calls"), list) else [args])
        for one in call_args:
            if not isinstance(one, dict):
                continue
            try:
                if one.get("season") is not None and int(one["season"]) > int(season):
                    errors.append(f"section {sid}: source args season {one['season']} > {season}")
            except Exception:
                pass
            try:
                if (sid in future_week_sections and one.get("week") is not None
                        and int(one["week"]) >= int(week)):
                    errors.append(f"section {sid}: source args week {one['week']} >= publication week {week}")
            except Exception:
                pass
        allow_future_rows = sid in transactions_sections
        errors.extend(_scan_structured_leak(
            section.get("cards") or [], season, week, f"section:{sid}",
            allow_future_rows=allow_future_rows))
        for card in section.get("cards") or []:
            val = str(card.get("value") or "")
            if not val.strip()[:1] in ("{", "["):
                errors.extend(_scan_prose_future_results(val, season, week, f"section:{sid}"))
            row = card.get("row")
            if isinstance(row, dict):
                errors.extend(_scan_structured_leak(
                    row, season, week, f"section:{sid}.row",
                    allow_future_rows=allow_future_rows))
    # de-dup preserving order
    seen, unique = set(), []
    for item in errors:
        if item not in seen:
            seen.add(item)
            unique.append(item)
    return {"ok": not unique, "errors": unique}


def _prompt_allowed_names(arm: str, prompt: dict, job: dict) -> set[str]:
    if arm == "full":
        return set(KNOWN_TOOL_NAMES) | {"get_quotes"}
    names = prompt.get("tool_names")
    if names is None:
        names = slim_tool_names_for(job.get("article_type_id")) or list(KNOWN_TOOL_NAMES)
    return set(names)


def preflight_cell(dispatcher, job: dict, arm: str, season: int, week: int, *,
                   dossier: dict | None = None, tool_runner=None, dossier_cache=None,
                   prompt: dict | None = None) -> dict:
    """Offline preflight for one (job, arm) cell: dossier determinism, required sections, tool
    availability, prompt availability assertions and leakage. Never constructs a model client."""
    blocks = []
    warnings = []
    if dossier is None:
        dossier = build_article_dossier(
            slot=job["slot"], brief=job["brief"], season=season, week=week,
            article_type=job["article_type_id"], agent_id=job.get("agent_id"),
            slot_target=job.get("slot_target"), tool_runner=tool_runner, cache=dossier_cache,
        )
    # determinism: a second build with a FRESH cache must produce the same dossier_id, so a
    # tool returning a new value each call cannot pass by replaying one cached result (L3).
    fresh_cache = None
    if dossier_cache is not None:
        from newsroom.tool_loop.tool_cache import ToolResultCache
        fresh_cache = ToolResultCache(
            db_fingerprint=getattr(dossier_cache, "db_fingerprint", None),
            allowed_tools=getattr(dossier_cache, "allowed_tools", None),
        )
    again = build_article_dossier(
        slot=job["slot"], brief=job["brief"], season=season, week=week,
        article_type=job["article_type_id"], agent_id=job.get("agent_id"),
        slot_target=job.get("slot_target"), tool_runner=tool_runner, cache=fresh_cache,
    )
    if again.get("dossier_id") != dossier.get("dossier_id"):
        blocks.append("dossier_id is not deterministic across two builds")
    pre = dossier_preflight(dossier)
    if not pre.get("ok"):
        blocks.extend(pre.get("blocks") or [])
    warnings.extend(pre.get("warnings") or [])
    leak = leakage_findings(dossier, season, week)
    if not leak.get("ok"):
        blocks.extend(leak.get("errors") or [])
    if prompt is None:
        prompt = compile_arm_prompt(dispatcher, job, arm, season, week, dossier=dossier,
                                    tool_runner=tool_runner, dossier_cache=dossier_cache)
    allowed = _prompt_allowed_names(arm, prompt, job)
    prompt_text = (prompt.get("system_instruction") or "") + "\n" + (prompt.get("task_instruction") or "")
    unavailable = assert_no_unavailable_tool_mentions(prompt_text, allowed)
    if unavailable:
        blocks.append("prompt names unavailable tools: " + ", ".join(unavailable))
    _plan = _slim_plan(job)
    fallback_full = bool(_plan.get("fallback_full")) if arm in ("dossier_slim", "planner_writer") else False
    return {
        "slot": job["slot"], "arm": arm, "ok": not blocks, "blocks": blocks,
        "warnings": warnings, "dossier": dossier, "dossier_id": dossier.get("dossier_id"),
        "dossier_stats": dossier.get("stats"), "leakage": leak, "prompt": prompt,
        "fallback_full": fallback_full, "fallback_reason": _plan.get("reason"),
    }


# --------------------------------------------------------------------------- budget / allowance guards

DEFAULT_REQUEST_RESERVE_USD = 0.02
# M-5929 F1: a real HTTP request's reservation is computed from its actual input size at the
# uncached price plus this explicit output cap (also sent to the provider), never a flat guess.
EXPERIMENT_MAX_OUTPUT_TOKENS = int(os.environ.get("DOSSIER_MAX_OUTPUT_TOKENS", "8192"))
_ALLOWANCE_WINDOWS = ("rolling", "weekly", "monthly")


class SpendGuardError(RuntimeError):
    """A spend guard refused a request/cell before any model call was made."""


def _window_info(payload: dict | None, window: str):
    if not isinstance(payload, dict):
        return None
    windows = payload.get("windows")
    if isinstance(windows, dict):
        info = windows.get(window)
        return info if isinstance(info, dict) else None
    info = payload.get(window)
    return info if isinstance(info, dict) else None


def _window_percent(payload: dict | None, window: str):
    info = _window_info(payload, window)
    if not isinstance(info, dict):
        return None
    value = info.get("percent")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    if not math.isfinite(value) or value < 0.0 or value > 100.0:
        return None
    return value


def _window_stale(info: dict, now=None) -> str | None:
    """Refuse a window without a readable future resets_at (missing is not fresh)."""
    resets_at = info.get("resets_at") if isinstance(info, dict) else None
    if resets_at is None and isinstance(info, dict):
        resets_at = info.get("resetsAt")
    if resets_at is None:
        return "resets_at is missing"
    try:
        from tools.go_usage import _parse_at
        parsed = _parse_at(resets_at)
    except Exception:
        parsed = None
    if parsed is None:
        return "resets_at is unreadable"
    ref = now or datetime.datetime.now(datetime.timezone.utc)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=datetime.timezone.utc)
    if parsed <= ref:
        return f"resets_at {resets_at!r} is in the past"
    return None


def allowance_guard(model: str, before: dict | None, budget_pct=(25.0, 50.0, 25.0),
                    now=None) -> str | None:
    """Refuse a Go pass unless every Go window is present, known, fresh and under its cap.

    Fails closed: missing usage payload, missing window, null/non-numeric percent, a stale
    payload or a past resets_at all refuse. The windows are Go's own names: rolling (5-hour),
    weekly and monthly.
    """
    try:
        from newsroom.tool_loop.go_transport import is_go_model
        if not is_go_model(model):
            return f"model {model!r} is not an OpenCode Go id"
    except Exception:
        pass
    if not isinstance(before, dict):
        return "Go allowance unknown (no usage payload); refusing to spend"
    if before.get("stale"):
        return "Go allowance payload is stale; refusing to spend"
    limits = {"rolling": budget_pct[0], "weekly": budget_pct[1], "monthly": budget_pct[2]}
    for window in _ALLOWANCE_WINDOWS:
        limit = limits[window]
        info = _window_info(before, window)
        if not isinstance(info, dict):
            return f"Go {window} window missing from usage payload; refusing to spend"
        value = _window_percent(before, window)
        if value is None:
            return f"Go {window} window percent unknown; refusing to spend"
        if value >= limit:
            return f"Go {window} window at {value:.0f}% (limit {limit:.0f}%)"
        stale = _window_stale(info, now=now)
        if stale:
            return f"Go {window} window stale ({stale}); refusing to spend"
    return None


def budget_guard(spent_usd: float, budget_usd: float | None, next_estimate_usd: float = 0.0) -> str | None:
    """Refuse the next cell/request when the experiment budget cap would be crossed."""
    try:
        spent = float(spent_usd)
        estimate = float(next_estimate_usd or 0.0)
    except Exception:
        return "budget/spend value is not numeric; refusing to spend"
    if not math.isfinite(spent) or spent < 0:
        return f"spent amount {spent_usd!r} is not a finite non-negative number; refusing to spend"
    if not math.isfinite(estimate) or estimate < 0:
        return f"next estimate {next_estimate_usd!r} is invalid; refusing to spend"
    if budget_usd is None:
        return None
    try:
        budget = float(budget_usd)
    except Exception:
        return f"budget {budget_usd!r} is not numeric; refusing to spend"
    if not math.isfinite(budget) or budget <= 0:
        return f"budget {budget_usd!r} is not a finite positive amount; refusing to spend"
    if spent >= budget:
        return f"budget cap reached: spent ${spent:.4f} >= ${budget:.4f}"
    if estimate and spent + estimate > budget:
        return (f"next estimate would cross budget: ${spent:.4f} + "
                f"${estimate:.4f} > ${budget:.4f}")
    return None


def go_allowance() -> dict | None:
    try:
        out = subprocess.run([sys.executable, "-m", "tools.go_usage", "--json"],
                             capture_output=True, text=True, timeout=60, cwd=ROOT)
        if out.returncode not in (0, 2):
            return None
        return json.loads(out.stdout)
    except Exception:
        return None


def _price_for_model(model: str):
    try:
        from tools.article_model_compare import price_for
        return price_for(model)
    except Exception:
        return None


def _cost_for_usage(model: str, usage_calls: list) -> float | None:
    if not usage_calls:
        return None
    try:
        from tools.article_model_compare import cost_usd
        return cost_usd(model, usage_calls)
    except Exception:
        return None


def _usage_all_zero(rows) -> bool:
    if not rows:
        return True
    keys = ("input_tokens", "cached_tokens", "output_tokens", "thinking_tokens",
            "billing_output_tokens")
    return all(all(int(r.get(k) or 0) == 0 for k in keys) for r in rows if isinstance(r, dict))


def _usage_row_from_response(kind: str, response) -> list[dict] | None:
    """One usage-call row from a Go/OpenAI response, or None when the provider reported none."""
    if response is None:
        return None
    if kind == "openai":
        usage = getattr(response, "usage", None)
        if not usage:
            return None
        try:
            from newsroom.tool_loop.openai_loop import extract_openai_usage
            row = extract_openai_usage(usage)
        except Exception:
            def g(key):
                return usage.get(key) if isinstance(usage, dict) else getattr(usage, key, None)
            think = int(g("thinking_tokens") or 0)
            out_tok = int(g("completion_tokens") or g("output_tokens") or 0)
            row = {"input_tokens": int(g("prompt_tokens") or g("input_tokens") or 0),
                   "cached_tokens": int(g("cached_tokens") or 0),
                   "output_tokens": out_tok,
                   "billing_output_tokens": out_tok,
                   "thinking_tokens": think}
        if _usage_all_zero([row]):
            return None
        return [row]
    # google-genai style (writer / checker)
    meta = getattr(response, "usage_metadata", None)
    if meta is None:
        meta = getattr(response, "usage", None)
    if not meta:
        return None
    def gm(key):
        if isinstance(meta, dict):
            return meta.get(key)
        return getattr(meta, key, None)
    inp = int(gm("prompt_token_count") or gm("promptTokenCount") or gm("input_tokens") or 0)
    out = int(gm("candidates_token_count") or gm("candidatesTokenCount") or gm("output_tokens") or 0)
    think = int(gm("thoughts_token_count") or gm("thoughtsTokenCount") or gm("thinking_tokens") or 0)
    cached = int(gm("cached_content_token_count") or gm("cachedContentTokenCount") or gm("cached_tokens") or 0)
    row = {"input_tokens": inp, "cached_tokens": cached, "output_tokens": out,
           "thinking_tokens": think}
    if _usage_all_zero([row]):
        return None
    return [row]


def _google_usage_row_from_mapping(body) -> list[dict] | None:
    """Usage row from a raw Google-shaped JSON body (camelCase or snake_case counts)."""
    if isinstance(body, (bytes, bytearray)):
        body = body.decode("utf-8", "replace")
    if isinstance(body, str):
        try:
            body = json.loads(body)
        except Exception:
            return None
    if not isinstance(body, dict):
        return None
    meta = body.get("usageMetadata") or body.get("usage_metadata") or body.get("usage")
    if not isinstance(meta, dict):
        return None
    inp = int(meta.get("promptTokenCount") or meta.get("prompt_token_count") or 0)
    cached = int(meta.get("cachedContentTokenCount") or meta.get("cached_content_token_count") or 0)
    cand = int(meta.get("candidatesTokenCount") or meta.get("candidates_token_count") or 0)
    think = int(meta.get("thoughtsTokenCount") or meta.get("thoughts_token_count") or 0)
    row = {"input_tokens": inp, "cached_tokens": cached, "output_tokens": cand,
           "thinking_tokens": think}
    if _usage_all_zero([row]):
        return None
    return [row]


def _google_rows_from_http_response(resp) -> list[dict] | None:
    body = None
    if isinstance(resp, dict):
        body = resp
    else:
        stream = getattr(resp, "response_stream", None)
        if isinstance(stream, list) and stream:
            body = stream[0]
        elif isinstance(stream, (str, bytes, bytearray)):
            body = stream
        elif isinstance(resp, (str, bytes, bytearray)):
            body = resp
    return _google_usage_row_from_mapping(body) if body is not None else None


def _openai_rows_from_http_response(resp) -> list[dict] | None:
    status = getattr(resp, "status_code", 200)
    if status is not None and int(status) >= 400:
        return None
    data = None
    try:
        data = resp.json()
    except Exception:
        try:
            data = json.loads(getattr(resp, "text", "") or "")
        except Exception:
            data = None
    if not isinstance(data, dict):
        return None
    usage = data.get("usage")
    if not usage:
        return None
    try:
        from newsroom.tool_loop.openai_loop import extract_openai_usage
        row = extract_openai_usage(usage)
    except Exception:
        return None
    if _usage_all_zero([row]):
        return None
    return [row]


def _estimate_input_tokens(payload) -> int:
    if payload is None:
        return 0
    if isinstance(payload, (bytes, bytearray)):
        text = payload.decode("utf-8", "replace")
    elif isinstance(payload, str):
        text = payload
    else:
        try:
            text = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
        except Exception:
            text = str(payload)
    return max(1, int(math.ceil(len(text) / 4.0)))


def _request_max_output_tokens(payload, default: int) -> int:
    found = []

    def walk(node, depth=0):
        if depth > 8:
            return
        if isinstance(node, dict):
            for key, val in node.items():
                if str(key) in ("max_output_tokens", "maxOutputTokens", "max_tokens",
                                "max_completion_tokens") and isinstance(val, (int, float)) and val > 0:
                    found.append(int(val))
                else:
                    walk(val, depth + 1)
        elif isinstance(node, list):
            for item in node[:20]:
                walk(item, depth + 1)
        elif isinstance(node, str) and depth == 0 and node[:1] in ("{", "["):
            try:
                walk(json.loads(node), depth + 1)
            except Exception:
                pass

    walk(payload)
    return max(found) if found else int(default)


def _usage_rows_cost(model: str, usage_calls) -> float | None:
    if not usage_calls or _usage_all_zero(usage_calls):
        return None
    return _cost_for_usage(model, usage_calls)


class SpendGuard:
    """Reserve worst-case USD before every HTTP request and settle with actual usage.

    M-5929 F1: hooks the HTTP layer (Google `_api_client._request_once`, OpenAI
    `_send_request`) so every billed request in a tool loop, retry, follow-up or rewrite is
    reserved before it is sent and settled from that response's own usage. The reservation is
    computed from the request's actual input size at the uncached price plus an explicit max
    output token cap. Unreported (or all-zero) usage keeps the reservation.
    """

    def __init__(self, *, budget_usd: float | None, request_reserve_usd: float = DEFAULT_REQUEST_RESERVE_USD,
                 spent_usd: float = 0.0, max_output_tokens: int = EXPERIMENT_MAX_OUTPUT_TOKENS):
        self.budget_usd = budget_usd
        self.request_reserve_usd = float(request_reserve_usd)
        self.spent_usd = float(spent_usd)
        self.max_output_tokens = int(max_output_tokens or EXPERIMENT_MAX_OUTPUT_TOKENS)
        self.outstanding = 0.0
        self.requests = 0
        self.cell_charged = 0.0
        self.cell_requests = 0
        self.refusal: str | None = None

    def begin_cell(self) -> None:
        self.cell_charged = 0.0
        self.cell_requests = 0

    def _refuse(self, reason: str):
        self.refusal = reason
        raise SpendGuardError(reason)

    def reserve(self, model: str, *, request_payload=None, max_output_tokens: int | None = None) -> float:
        prices = _price_for_model(model)
        if not prices:
            self._refuse(f"model {model!r} has no price row; refusing to spend")
        if request_payload is not None:
            p_in, _p_cache, p_out = prices
            input_tokens = _estimate_input_tokens(request_payload)
            max_out = _request_max_output_tokens(
                request_payload, max_output_tokens or self.max_output_tokens)
            reserve = (input_tokens * float(p_in) + max_out * float(p_out)) / 1_000_000.0
            reserve = max(0.0, round(reserve, 8))
        else:
            reserve = self.request_reserve_usd
        if self.budget_usd is not None:
            committed = self.spent_usd + self.outstanding
            reason = budget_guard(committed, self.budget_usd, next_estimate_usd=reserve)
            if reason:
                self._refuse(reason)
        self.outstanding += reserve
        self.requests += 1
        self.cell_requests += 1
        return reserve

    def settle(self, reserve: float, model: str, usage_calls: list | None,
               *, refund: bool = False) -> float:
        self.outstanding = max(0.0, self.outstanding - reserve)
        actual = _usage_rows_cost(model, usage_calls) if usage_calls else None
        if refund:
            charged = 0.0
        else:
            charged = reserve if actual is None else max(0.0, float(actual))
        self.spent_usd += charged
        self.cell_charged += charged
        return charged

    def _install_google_http_guard(self, client, model: str) -> bool:
        api = getattr(client, "_api_client", None)
        if api is None or not callable(getattr(api, "_request_once", None)):
            return False
        state = getattr(api, "_dossier_spend_guard_state", None)
        if state is None:
            orig = api._request_once
            state = {"guard": self, "model": model, "orig": orig}
            def guarded(http_request, stream=False, *args, **kwargs):
                st = api._dossier_spend_guard_state
                g, m = st["guard"], st["model"]
                payload = getattr(http_request, "data", None)
                reserve = g.reserve(m, request_payload=payload)
                try:
                    resp = st["orig"](http_request, stream, *args, **kwargs)
                except Exception as exc:
                    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
                    try:
                        code = int(code)
                    except Exception:
                        code = None
                    # A retryable HTTP error response was not billed; release that attempt's hold.
                    g.settle(reserve, m, None, refund=(code in (408, 409, 429, 500, 502, 503, 504)))
                    raise
                g.settle(reserve, m, _google_rows_from_http_response(resp))
                return resp
            api._request_once = guarded
            api._dossier_spend_guard_state = state
        else:
            state["guard"] = self
            state["model"] = model
        return True

    def _install_openai_http_guard(self, client, model: str) -> bool:
        send = getattr(client, "_send_request", None)
        if not callable(send):
            return False
        state = getattr(client, "_dossier_spend_guard_state", None)
        if state is None:
            state = {"guard": self, "model": model, "orig": send}
            def guarded(request, *, stream=False, **kwargs):
                st = client._dossier_spend_guard_state
                g, m = st["guard"], st["model"]
                payload = getattr(request, "content", None)
                reserve = g.reserve(m, request_payload=payload)
                try:
                    resp = st["orig"](request, stream=stream, **kwargs)
                except Exception:
                    g.settle(reserve, m, None)
                    raise
                status = getattr(resp, "status_code", 200)
                if status is not None and int(status) >= 400:
                    g.settle(reserve, m, None, refund=True)
                else:
                    g.settle(reserve, m, _openai_rows_from_http_response(resp))
                return resp
            client._send_request = guarded
            client._dossier_spend_guard_state = state
        else:
            state["guard"] = self
            state["model"] = model
        return True

    def wrap_writer_client(self, client, model: str):
        if client is None:
            return None
        guard = self
        http_hooked = self._install_google_http_guard(client, model)

        class _ChatProxy:
            def __init__(self, chat):
                self._chat = chat

            def send_message(self, *args, **kwargs):
                if http_hooked:
                    return self._chat.send_message(*args, **kwargs)
                reserve = guard.reserve(model)
                try:
                    response = self._chat.send_message(*args, **kwargs)
                except Exception:
                    guard.settle(reserve, model, None)
                    raise
                guard.settle(reserve, model, _usage_row_from_response("google", response))
                return response

            def __getattr__(self, name):
                return getattr(self._chat, name)

        class _ChatsProxy:
            def __init__(self, chats):
                self._chats = chats

            def create(self, *args, **kwargs):
                return _ChatProxy(self._chats.create(*args, **kwargs))

            def __getattr__(self, name):
                return getattr(self._chats, name)

        class _ClientProxy:
            def __init__(self, inner):
                self._inner = inner

            @property
            def chats(self):
                return _ChatsProxy(self._inner.chats)

            def __getattr__(self, name):
                return getattr(self._inner, name)

        return _ClientProxy(client)

    def wrap_openai_client(self, client, model: str):
        if client is None:
            return None
        guard = self
        http_hooked = self._install_openai_http_guard(client, model)

        class _CompletionsProxy:
            def __init__(self, completions):
                self._completions = completions

            def create(self, *args, **kwargs):
                if http_hooked:
                    return self._completions.create(*args, **kwargs)
                reserve = guard.reserve(model)
                try:
                    response = self._completions.create(*args, **kwargs)
                except Exception:
                    guard.settle(reserve, model, None)
                    raise
                guard.settle(reserve, model, _usage_row_from_response("openai", response))
                return response

            def __getattr__(self, name):
                return getattr(self._completions, name)

        class _ChatProxy:
            def __init__(self, chat):
                self._chat = chat

            @property
            def completions(self):
                return _CompletionsProxy(self._chat.completions)

            def __getattr__(self, name):
                return getattr(self._chat, name)

        class _ClientProxy:
            def __init__(self, inner):
                self._inner = inner

            @property
            def chat(self):
                return _ChatProxy(self._inner.chat)

            def __getattr__(self, name):
                return getattr(self._inner, name)

        return _ClientProxy(client)

    def wrap_checker_client(self, client, model: str):
        if client is None:
            return None
        guard = self
        http_hooked = self._install_google_http_guard(client, model)

        class _ModelsProxy:
            def __init__(self, models):
                self._models = models

            def generate_content(self, *args, **kwargs):
                if http_hooked:
                    return self._models.generate_content(*args, **kwargs)
                reserve = guard.reserve(model)
                try:
                    response = self._models.generate_content(*args, **kwargs)
                except Exception:
                    guard.settle(reserve, model, None)
                    raise
                guard.settle(reserve, model, _usage_row_from_response("google", response))
                return response

            def __getattr__(self, name):
                return getattr(self._models, name)

        class _ClientProxy:
            def __init__(self, inner):
                self._inner = inner

            @property
            def models(self):
                return _ModelsProxy(self._inner.models)

            def __getattr__(self, name):
                return getattr(self._inner, name)

        return _ClientProxy(client)


def check_model_prices(models: dict[str, str | None]) -> str | None:
    """Refuse a run when any model it can call has no price row (unknown cost is not $0)."""
    for role, model in models.items():
        if not model:
            continue
        if _price_for_model(model) is None:
            return f"{role} model {model!r} has no price row; refusing to run"
    return None


def database_fingerprint(dsn: str | None = None) -> str:
    """A stable identity for the read-only database, so a cache from another DB is refused.

    Derived from the normalized connection DSN without opening a connection, so it is set by
    the CLI and production and safe in offline unit tests.
    """
    source = str(dsn or os.environ.get("DATABASE_URL") or DEFAULT_DB).strip()
    parts = sorted(part.strip() for part in source.split() if part.strip())
    normalized = " ".join(parts).lower()
    return hashlib.sha256(f"dsn:{normalized}".encode("utf-8")).hexdigest()[:24]


# --------------------------------------------------------------------------- artifacts / blind packet

def _safe_name(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", str(text or "slot")).strip("_") or "slot"


def grounding_flags(result: dict) -> list:
    def digits(text):
        out = set()
        for match in re.findall(r"\d[\d,\.]*", text or ""):
            token = re.sub(r"[^0-9.]", "", match).rstrip(".")
            if token:
                out.add(token)
        return out
    evidence = digits(result.get("evidence") or "")
    out = []
    for sentence in re.split(r"(?<=[.!?])\s+", result.get("text") or ""):
        missing = sorted(d for d in digits(sentence) - evidence if d)
        if missing:
            out.append({"numbers": missing, "sentence": sentence.strip()[:300]})
    return out


def blind_order(slot: str, arms: list[str], season: int, week: int) -> list[str]:
    order = list(arms)
    random.Random(f"{season}-{week}-{slot}").shuffle(order)
    return order


def write_blind_packet(records: list[dict], jobs: list[dict], arms: list[str], season: int, week: int,
                       out_dir: str) -> dict:
    """Write blind_read.md + scoring_sheet.md + answer_key.json. Names stripped from blind_read."""
    by_key = {(r.get("slot"), r.get("arm") or r.get("model"), int(r.get("repeat", 0) or 0)): r
              for r in records}
    lines = [f"# Evidence dossier + slim tool loop experiment, {season} Week {week} (blind)", "",
             "Each slot compares anonymous versions A/B/C. The answer key is in answer_key.json, not here.", ""]
    answer_key = {"season": int(season), "week": int(week), "slots": {}}
    labels = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    for job in jobs:
        slot = job.get("slot")
        lines.append(f"## {slot} — {job.get('article_type_name') or job.get('article_type_id')} ({job.get('handle')})")
        lines.append("")
        slot_key = []
        label_index = 0
        # M-5929 F12: show every repeat (not only repeat 0) so a --repeats 3 run shows all 6
        # anonymous articles per slot, with a label per article and repeat recorded in the key.
        repeats = sorted({int(r.get("repeat", 0) or 0) for r in records
                          if r.get("slot") == slot}) or [0]
        order = blind_order(slot, arms, season, week)
        for rep in repeats:
            if len(repeats) > 1:
                lines.append(f"#### Repeat {rep + 1}")
                lines.append("")
            shown = 0
            for arm in order:
                record = by_key.get((slot, arm, rep))
                if record is None:
                    continue
                shown += 1
                label = labels[label_index] if label_index < len(labels) else f"R{label_index}"
                label_index += 1
                entry = {"label": label, "arm": arm}
                if rep:
                    entry["repeat"] = rep
                slot_key.append(entry)
                lines.append(f"### {label}")
                lines.append("")
                text = record.get("text") or f"*(no text: {record.get('failure_reason') or 'missing'})*"
                lines.append(text)
                lines.append("")
            if shown == 0 and len(repeats) > 1:
                lines.append("*(no articles for this repeat)*")
                lines.append("")
        answer_key["slots"][slot] = slot_key
        lines.append("---")
        lines.append("")
    blind_text = "\n".join(lines) + "\n"
    with open(os.path.join(out_dir, "blind_read.md"), "w", encoding="utf-8") as handle:
        handle.write(blind_text)
    with open(os.path.join(out_dir, "answer_key.json"), "w", encoding="utf-8") as handle:
        json.dump(answer_key, handle, indent=1, sort_keys=True)
    scoring_path = os.path.join(out_dir, "scoring_sheet.md")
    if os.path.exists(scoring_path):
        # Never overwrite an existing sheet: it may hold JR's filled-in scores (F6/F12).
        try:
            with open(scoring_path, encoding="utf-8") as handle:
                scoring_text = handle.read()
        except Exception:
            scoring_text = ""
    else:
        scoring = [
            "# Blind scoring sheet", "",
            "Score each anonymous version 1-5 on: voice/persona fidelity, instruction/structure compliance, "
            "depth/analysis, factual grounding, slop/cliche, and overall preference. Rank/Borda with ties allowed.",
            "",
            "| slot | label | voice | structure | depth | grounding | slop | overall | rank |",
            "|---|---|---|---|---|---|---|---|---|",
        ]
        for job in jobs:
            for entry in answer_key["slots"].get(job.get("slot"), []):
                scoring.append(f"| {job.get('slot')} | {entry['label']} |  |  |  |  |  |  |  |")
        scoring_text = "\n".join(scoring) + "\n"
        with open(scoring_path, "w", encoding="utf-8") as handle:
            handle.write(scoring_text)
    # Give JR a clean folder holding only the two blind files (no answer key / results / summary
    # naming the arms). Legacy root copies stay for E1/replay compatibility.
    try:
        blind_dir = os.path.join(out_dir, "blind_packet")
        os.makedirs(blind_dir, exist_ok=True)
        with open(os.path.join(blind_dir, "blind_read.md"), "w", encoding="utf-8") as handle:
            handle.write(blind_text)
        if not os.path.exists(os.path.join(blind_dir, "scoring_sheet.md")):
            with open(os.path.join(blind_dir, "scoring_sheet.md"), "w", encoding="utf-8") as handle:
                handle.write(scoring_text)
    except Exception:
        pass
    return answer_key


def write_artifacts(out_dir: str, *, season: int, week: int, arms: list[str], jobs: list[dict],
                    records: list[dict] | None = None, writer_model: str | None = None) -> dict:
    """Write the E1-compatible artifact set (and blind packet/key)."""
    os.makedirs(out_dir, exist_ok=True)
    records = list(records or [])
    prompts_payload = {
        "season": int(season), "week": int(week), "models": list(arms),
        "writer_model": writer_model or os.environ.get(WRITER_MODEL_ENV) or DEFAULT_WRITER_MODEL,
        "jobs": [{k: v for k, v in job.items()
                  if k in ("slot", "article_type_id", "article_type_name", "display_name", "handle",
                           "archetype", "team_id", "desk", "desk_note", "system_instruction",
                           "task_instruction", "evidence_mode", "tool_names", "dossier_id")}
                 for job in jobs],
    }
    with open(os.path.join(out_dir, "prompts.json"), "w", encoding="utf-8") as handle:
        json.dump(prompts_payload, handle, indent=1)
    with open(os.path.join(out_dir, "results.jsonl"), "w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record) + "\n")
    with open(os.path.join(out_dir, "veracity.jsonl"), "w", encoding="utf-8") as handle:
        for record in records:
            if record.get("veracity"):
                handle.write(json.dumps(record["veracity"]) + "\n")
    with open(os.path.join(out_dir, "grounding.csv"), "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["slot", "model", "repeat", "numbers", "sentence"])
        for record in records:
            for flag in grounding_flags(record):
                writer.writerow([record.get("slot"), record.get("arm") or record.get("model"),
                                 record.get("repeat", 0), " ".join(flag["numbers"]), flag["sentence"]])
    with open(os.path.join(out_dir, "factual_review.csv"), "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["sample", "paragraph", "text", "claim", "source_reference", "expected_value",
                         "verdict", "reviewer_note"])
        for record in records:
            sample = hashlib.sha256(
                f"{record.get('slot')}:{record.get('arm') or record.get('model')}:{record.get('repeat', 0)}".encode()
            ).hexdigest()[:10]
            for paragraph, text in enumerate((record.get("text") or "").split("\n\n"), 1):
                if text.strip():
                    writer.writerow([sample, paragraph, text, "", "", "", "unreviewed", ""])
    answer_key = write_blind_packet(records, jobs, arms, season, week, out_dir)
    usage_rows = []
    summary = ["# Evidence dossier + slim tool loop experiment summary", "",
               "| slot | arm | words | tools | seconds | $ | failure |", "|---|---|---|---|---|---|---|"]
    for record in records:
        usage_rows.extend(record.get("usage_calls") or [])
        summary.append("| {} | {} | {} | {} | {} | {} | {} |".format(
            record.get("slot"), record.get("arm") or record.get("model"), record.get("words", 0),
            record.get("tool_call_count", 0), record.get("seconds", 0),
            record.get("cost_usd"), record.get("failure_reason") or "—"))
    with open(os.path.join(out_dir, "usage.jsonl"), "w", encoding="utf-8") as handle:
        for row in usage_rows:
            handle.write(json.dumps(row) + "\n")
    with open(os.path.join(out_dir, "summary.md"), "w", encoding="utf-8") as handle:
        handle.write("\n".join(summary) + "\n")
    return answer_key


# --------------------------------------------------------------------------- dry run / live / replay

def _existing_results(out_dir: str) -> bool:
    path = os.path.join(out_dir, "results.jsonl")
    if not os.path.isfile(path):
        return False
    try:
        with open(path, encoding="utf-8") as handle:
            return any(line.strip() for line in handle)
    except Exception:
        return True


def dry_run(dispatcher, *, season: int, week: int, slots: list[str], arms: list[str],
            out_dir: str, writer_model: str | None = None, planner_model: str | None = None,
            tool_runner=None, dossier_cache=None, db_fingerprint: str | None = None,
            new_run: bool = False, max_output_tokens: int | None = None) -> dict:
    """Offline preflight: build/freeze prompts and dossiers, run gates; no model client."""
    if not new_run and _existing_results(out_dir):
        reason = (f"output folder {out_dir} already holds scored/unscored results; refusing to "
                  "overwrite it (pass --new-run / new_run=True to start a fresh run)")
        return {"ok": False, "blocked": [{"slot": None, "arm": None, "reason": reason}],
                "out_dir": out_dir, "jobs": [], "dossiers": {}, "existing_results": True}
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(os.path.join(out_dir, "dossiers"), exist_ok=True)
    os.makedirs(os.path.join(out_dir, "tool_traces"), exist_ok=True)
    if db_fingerprint is None:
        db_fingerprint = database_fingerprint()
    jobs = plan_jobs(dispatcher, season, week, slots)
    if not jobs:
        return {"ok": False, "blocked": [{"slot": None, "arm": None, "reason": "no jobs matched slots"}],
                "out_dir": out_dir, "jobs": []}
    cache = dossier_cache if dossier_cache is not None else ToolResultCache(db_fingerprint=db_fingerprint)
    cells = []
    blocked = []
    dossiers = {}
    frozen_jobs = []
    for job in jobs:
        dossier = build_article_dossier(
            slot=job["slot"], brief=job["brief"], season=season, week=week,
            article_type=job["article_type_id"], agent_id=job.get("agent_id"),
            slot_target=job.get("slot_target"), tool_runner=tool_runner, cache=cache,
        )
        dossiers[job["slot"]] = dossier
        with open(os.path.join(out_dir, "dossiers", _safe_name(job["slot"]) + ".json"), "w",
                  encoding="utf-8") as handle:
            json.dump(dossier, handle, indent=1, sort_keys=True)
        arm_prompts = {}
        for arm in arms:
            prompt = compile_arm_prompt(dispatcher, job, arm, season, week, dossier=dossier,
                                        tool_runner=tool_runner, dossier_cache=cache)
            cell = preflight_cell(dispatcher, job, arm, season, week, dossier=dossier,
                                  tool_runner=tool_runner, dossier_cache=cache, prompt=prompt)
            cells.append({k: v for k, v in cell.items() if k not in ("dossier", "prompt")})
            if cell["ok"]:
                arm_prompts[arm] = prompt
            else:
                blocked.append({"slot": job["slot"], "arm": arm, "reason": "; ".join(cell["blocks"])})
                print(f"BLOCKED: {job['slot']} [{arm}] {'; '.join(cell['blocks'])}")
        frozen_jobs.append({**job, "mode_prompts": arm_prompts})
    prompts_frozen = {
        "season": int(season), "week": int(week), "arms": list(arms),
        "writer_model": writer_model or os.environ.get(WRITER_MODEL_ENV) or DEFAULT_WRITER_MODEL,
        "jobs": [{
            "slot": job["slot"], "article_type_id": job["article_type_id"],
            "article_type_name": job["article_type_name"], "display_name": job["display_name"],
            "handle": job["handle"], "archetype": job["archetype"], "team_id": job["team_id"],
            "desk": job["desk"], "desk_note": job.get("desk_note"),
            "brief": job["brief"], "slot_target": job.get("slot_target"),
            "agent_id": job.get("agent_id"),
            "prompts": job.get("mode_prompts") or {},
        } for job in frozen_jobs],
    }
    with open(os.path.join(out_dir, "prompts_frozen.json"), "w", encoding="utf-8") as handle:
        json.dump(prompts_frozen, handle, indent=1, sort_keys=True)
    manifest = build_manifest(
        season=season, week=week, slots=[j["slot"] for j in jobs], arms=arms, jobs=jobs,
        dossiers=dossiers, writer_model=writer_model, planner_model=planner_model,
        allowance_before=None, allowance_after=None,
        extra={"dry_run": True, "db_fingerprint": db_fingerprint},
    )
    with open(os.path.join(out_dir, "manifest.json"), "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, indent=1, sort_keys=True)
    # M4: a hybrid arm that mostly falls back to the full loop is not a slim test; refuse it.
    for arm in arms:
        if arm not in ("dossier_slim", "planner_writer"):
            continue
        arm_cells = [c for c in cells if c.get("arm") == arm]
        if not arm_cells:
            continue
        fb = sum(1 for c in arm_cells if c.get("fallback_full"))
        if fb > len(arm_cells) / 2:
            reason = (f"{arm} arm is mostly fallback_full ({fb}/{len(arm_cells)} cells fall back to "
                      "the full loop); refusing a mostly-full B arm")
            blocked.append({"slot": None, "arm": arm, "reason": reason})
            print(f"BLOCKED: {reason}")
    preflight_payload = {"ok": not blocked, "blocked": blocked, "cells": cells,
                         "season": int(season), "week": int(week)}
    with open(os.path.join(out_dir, "preflight.json"), "w", encoding="utf-8") as handle:
        json.dump(preflight_payload, handle, indent=1, sort_keys=True)
    leakage_payload = {"ok": all(c.get("leakage", {}).get("ok") for c in cells),
                       "cells": [{"slot": c["slot"], "arm": c["arm"], "leakage": c.get("leakage")}
                                 for c in cells]}
    with open(os.path.join(out_dir, "leakage_test.json"), "w", encoding="utf-8") as handle:
        json.dump(leakage_payload, handle, indent=1, sort_keys=True)
    # E1-compatible skeleton (no results yet)
    write_artifacts(out_dir, season=season, week=week, arms=arms, jobs=[
        {"slot": j["slot"], "article_type_id": j["article_type_id"],
         "article_type_name": j["article_type_name"], "display_name": j["display_name"],
         "handle": j["handle"], "archetype": j["archetype"], "team_id": j["team_id"],
         "desk": j["desk"], "desk_note": j.get("desk_note")} for j in jobs],
        records=[], writer_model=writer_model)
    return {"ok": not blocked, "blocked": blocked, "cells": cells, "out_dir": out_dir,
            "jobs": jobs, "dossiers": dossiers, "manifest": manifest}


def run_live(dispatcher, *, season: int, week: int, slots: list[str], arms: list[str],
             out_dir: str, writer_model: str | None = None, planner_model: str | None = None,
             budget_usd: float = 12.0, tool_runner=None, dossier_cache=None,
             writer_client_factory=None, planner_client_factory=None,
             allowance_fn=go_allowance, tool_cache_shared: ToolResultCache | None = None,
             db_fingerprint: str | None = None, repeats: int = 1,
             request_reserve_usd: float = DEFAULT_REQUEST_RESERVE_USD,
             checker_model: str | None = None, new_run: bool = False,
             max_output_tokens: int = EXPERIMENT_MAX_OUTPUT_TOKENS) -> dict:
    """Run the paired cells live under the fail-closed allowance/budget guards.

    Preflight runs first and a blocked cell never constructs a client or spends allowance.
    Allowance is re-read before every cell; worst-case USD is reserved before every model
    request (writer, planner and checker, retries included) and settled with actual usage.
    A stopped or failed run still writes its manifest and artifacts (M-5801 M9).
    """
    writer_model = writer_model or os.environ.get(WRITER_MODEL_ENV) or DEFAULT_WRITER_MODEL
    planner_model = planner_model or planner_model_default()
    checker_model = checker_model or os.environ.get("FACT_GATE_MODEL") or "deepseek-v4.1-flash"
    if db_fingerprint is None:
        db_fingerprint = database_fingerprint()
    _budget_reason = budget_guard(0.0, budget_usd, 0.0)
    if _budget_reason:
        return {"ok": False, "blocked": [{"slot": None, "arm": None, "reason": _budget_reason}],
                "out_dir": out_dir, "results": []}
    dry = dry_run(dispatcher, season=season, week=week, slots=slots, arms=arms, out_dir=out_dir,
                  writer_model=writer_model, planner_model=planner_model, tool_runner=tool_runner,
                  dossier_cache=dossier_cache, db_fingerprint=db_fingerprint, new_run=new_run,
                  max_output_tokens=max_output_tokens)
    if not dry.get("ok"):
        return {"ok": False, "blocked": dry.get("blocked") or [], "out_dir": out_dir, "results": []}
    jobs = dry["jobs"]
    cache = dossier_cache if dossier_cache is not None else ToolResultCache(db_fingerprint=db_fingerprint)
    client = None
    planner_client = None
    allowance_before = None
    allowance_after = None
    records = []
    blocked = []
    stop_reason = None
    guard = SpendGuard(budget_usd=budget_usd, request_reserve_usd=request_reserve_usd,
                       max_output_tokens=max_output_tokens)
    results_path = os.path.join(out_dir, "results.jsonl")
    manifest = None
    artifact_jobs = [
        {"slot": j["slot"], "article_type_id": j["article_type_id"],
         "article_type_name": j["article_type_name"], "display_name": j["display_name"],
         "handle": j["handle"], "archetype": j["archetype"], "team_id": j["team_id"],
         "desk": j["desk"], "desk_note": j.get("desk_note")} for j in jobs
    ]
    try:
        price_reason = check_model_prices({
            "writer": writer_model, "planner": planner_model, "checker": checker_model,
        })
        if price_reason:
            stop_reason = price_reason
            blocked.append({"slot": None, "arm": None, "reason": price_reason})
        else:
            stop = False
            for job in jobs:
                if stop:
                    break
                for arm in arms:
                    if stop:
                        break
                    for repeat in range(max(1, repeats)):
                        if stop:
                            break
                        # Re-read the Go allowance before every cell (plan 3.6).
                        if allowance_fn is None:
                            reason = "Go allowance source unavailable; refusing to spend"
                            payload = None
                        else:
                            payload = allowance_fn()
                            reason = allowance_guard(writer_model, payload)
                            if not reason:
                                reason = allowance_guard(planner_model, payload)
                            if not reason:
                                reason = allowance_guard(checker_model, payload)
                        if allowance_before is None:
                            allowance_before = payload
                        allowance_after = payload
                        if reason:
                            blocked.append({"slot": job["slot"], "arm": arm, "reason": reason})
                            stop_reason = reason
                            stop = True
                            break
                        reason = budget_guard(
                            guard.spent_usd + guard.outstanding, budget_usd,
                            next_estimate_usd=request_reserve_usd)
                        if reason:
                            blocked.append({"slot": job["slot"], "arm": arm, "reason": reason})
                            stop_reason = reason
                            stop = True
                            break
                        prompt = compile_arm_prompt(dispatcher, job, arm, season, week,
                                                    dossier=dry["dossiers"][job["slot"]],
                                                    tool_runner=tool_runner, dossier_cache=cache,
                                                    max_output_tokens=max_output_tokens)
                        if client is None:
                            if writer_client_factory is None:
                                from tools.article_model_compare import client_for
                                client, err = client_for(writer_model)
                                if client is None:
                                    blocked.append({"slot": job["slot"], "arm": arm, "reason": err})
                                    stop_reason = err
                                    stop = True
                                    break
                            else:
                                client = writer_client_factory(arm, writer_model)
                        if arm == "planner_writer" and planner_client is None:
                            try:
                                from newsroom.tool_loop.openai_loop import build_default_client
                                planner_client = (planner_client_factory(arm, planner_model)
                                                  if planner_client_factory else build_default_client("opencode-go"))
                            except Exception as exc:
                                planner_client = None
                                print(f"[dossier_experiment] planner client unavailable: {exc}")
                        wrapped_writer = guard.wrap_writer_client(client, writer_model)
                        wrapped_planner = guard.wrap_openai_client(planner_client, planner_model)
                        capture = {}
                        started = time.time()
                        guard.begin_cell()
                        try:
                            dispatcher._execute_agent(
                                prompt, season, week, job["team_id"], live=True,
                                model=writer_model, save_to_db=False, slot=job["slot"],
                                article_type=job["article_type_id"], client=wrapped_writer,
                                capture=capture,
                                evidence_mode=arm if arm != "full" else "full",
                                tool_cache=cache, planner_client=wrapped_planner,
                                brief=job["brief"], slot_target=job.get("slot_target"),
                                tool_runner=tool_runner, capture_full_tool_text=True,
                            )
                        except SpendGuardError as exc:
                            capture.setdefault("text", "")
                            capture["failure_reason"] = capture.get("failure_reason") or str(exc)
                            guard.refusal = guard.refusal or str(exc)
                        except Exception as exc:  # one failure never loses the paired record
                            capture.setdefault("text", "")
                            capture["failure_reason"] = capture.get("failure_reason") or f"{type(exc).__name__}: {exc}"
                        if guard.refusal:
                            blocked.append({"slot": job["slot"], "arm": arm, "reason": guard.refusal})
                            stop_reason = stop_reason or guard.refusal
                        usage_calls = capture.get("usage_calls") or []
                        planner_stats = (capture.get("planner") or {}).get("stats") or {}
                        if guard.cell_requests > 0:
                            cost = guard.cell_charged
                        else:
                            cost = _cost_for_usage(writer_model, usage_calls)
                            if cost is None:
                                # Unreported usage (failed call / no meter rows) keeps its reservation.
                                cost = request_reserve_usd
                            cost += float(planner_stats.get("planner_list_cost_usd") or 0.0)
                            guard.spent_usd += max(0.0, float(cost))
                            guard.cell_charged += max(0.0, float(cost))
                        spent_now = guard.spent_usd
                        from tools.article_model_compare import token_totals
                        tool_calls = capture.get("tool_calls") or []
                        record = {
                            "arm": arm, "model": arm, "writer_model": writer_model,
                            "repeat": repeat, "slot": job["slot"],
                            "article_type_id": job["article_type_id"],
                            "handle": job["handle"], "display_name": job["display_name"],
                            "desk": job["desk"],
                            "seconds": round(time.time() - started, 1),
                            "text": capture.get("text") or "",
                            "words": len((capture.get("text") or "").split()),
                            "failure_reason": capture.get("failure_reason"),
                            "rewrites": capture.get("rewrites") or [],
                            "tool_calls": tool_calls,
                            "tool_call_count": len(tool_calls),
                            "usage_calls": usage_calls,
                            "tokens": token_totals(usage_calls),
                            "cost_usd": round(max(0.0, float(cost)), 6),
                            "evidence": ((capture.get("task_instruction")
                                          if capture.get("task_instruction") is not None
                                          else prompt.get("task_instruction")) or "") + "\n" + "\n".join(
                                (c.get("full_result") if c.get("full_result") is not None
                                 else (c.get("result") or "")) for c in tool_calls),
                            "evidence_mode": capture.get("evidence_mode", arm),
                            "dossier_id": capture.get("dossier_id") or prompt.get("dossier_id"),
                            "dossier_stats": capture.get("dossier_stats"),
                            "tool_cache": capture.get("tool_cache"),
                            "compaction": capture.get("compaction"),
                            "planner": capture.get("planner"),
                            "fallback_full": bool(prompt.get("fallback_full")),
                        }
                        records.append(record)
                        with open(results_path, "a", encoding="utf-8") as handle:
                            handle.write(json.dumps(record) + "\n")
                        if guard.refusal:
                            stop = True
                            break
    finally:
        _exc_type = sys.exc_info()[0]
        if _exc_type is not None and stop_reason is None:
            stop_reason = _exc_type.__name__
        try:
            if _exc_type is None:
                allowance_after = allowance_fn() if allowance_fn else None
        except Exception:
            allowance_after = None
        manifest = build_manifest(
            season=season, week=week, slots=[j["slot"] for j in jobs], arms=arms, jobs=jobs,
            dossiers=dry["dossiers"], writer_model=writer_model, planner_model=planner_model,
            allowance_before=allowance_before, allowance_after=allowance_after,
            max_output_tokens=max_output_tokens,
            extra={"dry_run": False, "db_fingerprint": db_fingerprint,
                   "budget_usd": budget_usd, "spent_usd": round(guard.spent_usd, 6),
                   "stop_reason": stop_reason, "blocked": blocked},
        )
        with open(os.path.join(out_dir, "manifest.json"), "w", encoding="utf-8") as handle:
            json.dump(manifest, handle, indent=1, sort_keys=True)
        write_artifacts(out_dir, season=season, week=week, arms=arms, jobs=artifact_jobs,
                        records=records, writer_model=writer_model)
    return {"ok": not blocked, "blocked": blocked, "out_dir": out_dir, "results": records,
            "spent_usd": round(guard.spent_usd, 6), "manifest": manifest,
            "stop_reason": stop_reason}


def replay_directory(run_dir: str) -> dict:
    """Rebuild offline artifacts (blind packet/key, grounding, factual csv) from a run directory."""
    with open(os.path.join(run_dir, "prompts.json"), encoding="utf-8") as handle:
        prompts = json.load(handle)
    results_path = os.path.join(run_dir, "results.jsonl")
    records = []
    if os.path.exists(results_path):
        with open(results_path, encoding="utf-8") as handle:
            for line in handle:
                if line.strip():
                    records.append(json.loads(line))
    jobs = prompts.get("jobs") or []
    arms = prompts.get("models") or sorted({r.get("arm") or r.get("model") for r in records})
    answer_key = write_artifacts(
        run_dir, season=prompts.get("season", 0), week=prompts.get("week", 0),
        arms=arms, jobs=jobs, records=records, writer_model=prompts.get("writer_model"))
    return {"ok": True, "out_dir": run_dir, "records": len(records), "answer_key": answer_key}


# --------------------------------------------------------------------------- CLI

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Evidence dossier + slim tool loop experiment runner.")
    ap.add_argument("--season", type=int, default=2036)
    ap.add_argument("--week", type=int, default=18)
    ap.add_argument("--slots", nargs="+", default=DEFAULT_SLOTS)
    ap.add_argument("--arms", default=",".join(DEFAULT_ARMS),
                    help="comma list: full,dossier_slim[,planner_writer]")
    ap.add_argument("--db", default=None, help="read-only Postgres DSN (default madden_2036)")
    ap.add_argument("--out", default=None)
    ap.add_argument("--writer-model", default=None)
    ap.add_argument("--planner-model", default=None)
    ap.add_argument("--budget-usd", type=float, default=12.0)
    ap.add_argument("--repeats", type=int, default=1)
    ap.add_argument("--dry-run", action="store_true", help="offline preflight; no model calls")
    ap.add_argument("--live", action="store_true", help="live paired run (requires JR approval/caps)")
    ap.add_argument("--replay", default=None, help="rebuild artifacts from an existing run directory")
    ap.add_argument("--new-run", action="store_true",
                    help="explicitly allow writing a fresh run into an --out folder that already has results")
    args = ap.parse_args(argv)
    arms = [a.strip() for a in str(args.arms).split(",") if a.strip()]
    if args.replay:
        result = replay_directory(args.replay)
        print(f"[dossier_experiment] replayed {result['records']} record(s) in {result['out_dir']}")
        return 0
    dsn = args.db or os.environ.get("MU_COMPARE_DB") or DEFAULT_DB
    configure_read_only_db(dsn)
    if not assert_read_only_db():
        print("BLOCKED: database connection is not read-only")
        return 2
    db_fp = database_fingerprint(dsn)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = args.out or os.path.join(ROOT, "verify_output", "dossier_experiment", stamp)
    os.makedirs(out_dir, exist_ok=True)
    from newsroom.swarm_dispatcher import SwarmDispatcher
    dispatcher = SwarmDispatcher(debug_mode=False)
    if args.dry_run or not args.live:
        result = dry_run(dispatcher, season=args.season, week=args.week, slots=args.slots,
                         arms=arms, out_dir=out_dir, writer_model=args.writer_model,
                         planner_model=args.planner_model, db_fingerprint=db_fp,
                         new_run=args.new_run)
        print(f"[dossier_experiment] dry-run {'ok' if result['ok'] else 'BLOCKED'}: {out_dir}")
        return 0 if result["ok"] else 1
    result = run_live(dispatcher, season=args.season, week=args.week, slots=args.slots,
                      arms=arms, out_dir=out_dir, writer_model=args.writer_model,
                      planner_model=args.planner_model, budget_usd=args.budget_usd,
                      repeats=args.repeats, db_fingerprint=db_fp, new_run=args.new_run)
    print(f"[dossier_experiment] live {'ok' if result['ok'] else 'BLOCKED'}: {out_dir}")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
