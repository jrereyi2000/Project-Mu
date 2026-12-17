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


def build_manifest(*, season: int, week: int, slots: list[str], arms: list[str],
                   jobs: list[dict], dossiers: dict | None = None,
                   writer_model: str | None = None, planner_model: str | None = None,
                   allowance_before=None, allowance_after=None,
                   writer_model_route: str = "go-only", extra: dict | None = None) -> dict:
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
        "max_output_tokens": None,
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
                       dossier: dict | None = None, tool_runner=None, dossier_cache=None) -> dict:
    """Compile the frozen prompt for one arm/slot from the same job inputs."""
    arm = str(arm)
    if arm == "full":
        return {
            "slot": job["slot"], "article_type_id": job["article_type_id"],
            "article_type_name": job["article_type_name"], "display_name": job["display_name"],
            "handle": job["handle"], "archetype": job["archetype"], "team_id": job["team_id"],
            "desk": job["desk"], "desk_note": job.get("desk_note"),
            "system_instruction": job["system_instruction"],
            "task_instruction": job["task_instruction"],
            "evidence_mode": "full",
        }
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
    return {
        **prompt,
        "slot": job["slot"], "article_type_id": job["article_type_id"],
        "article_type_name": job["article_type_name"], "display_name": job["display_name"],
        "handle": job["handle"], "archetype": job["archetype"], "team_id": job["team_id"],
        "desk": job["desk"], "desk_note": job.get("desk_note"),
        "evidence_mode": arm,
    }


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


def _scan_structured_leak(value, season: int, week: int, path: str = "") -> list[str]:
    errors = []
    if isinstance(value, dict):
        row_week = value.get("week")
        row_season = value.get("season")
        try:
            if row_season is not None and int(row_season) > int(season):
                errors.append(f"{path}: later season {row_season} > {season}")
        except Exception:
            pass
        game_markers = {"home_score", "away_score", "home_team_id", "away_team_id", "game_id", "article_id"}
        try:
            if row_week is not None and int(row_week) >= int(week) and (set(value) & game_markers):
                errors.append(f"{path}: week {row_week} >= publication week {week}")
        except Exception:
            pass
        for key, item in value.items():
            errors.extend(_scan_structured_leak(item, season, week, f"{path}.{key}" if path else str(key)))
    elif isinstance(value, list):
        for idx, item in enumerate(value):
            errors.extend(_scan_structured_leak(item, season, week, f"{path}[{idx}]"))
    elif isinstance(value, str):
        stripped = value.strip()
        if stripped[:1] in ("{", "["):
            try:
                errors.extend(_scan_structured_leak(json.loads(stripped), season, week, path))
            except Exception:
                pass
    return errors


def leakage_findings(dossier: dict, season: int, week: int) -> dict:
    """Scan a dossier for future/today rows and mislabeled latest-only fields."""
    errors = []
    context = leakage_context_check(season, week)
    errors.extend(context["errors"])
    if not dossier:
        return {"ok": False, "errors": errors + ["no dossier"]}
    freshness = dossier.get("freshness") or {}
    if list(freshness.get("latest_only_fields") or []) != list(DEFAULT_FRESHNESS["latest_only_fields"]):
        errors.append("freshness.latest_only_fields differs from the shared contract")
    future_week_sections = {"weekly_slate", "game_box_score", "week_results", "transactions", "injury_report"}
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
        errors.extend(_scan_structured_leak(section.get("cards") or [], season, week, f"section:{sid}"))
        if sid in future_week_sections:
            for card in section.get("cards") or []:
                val = str(card.get("value") or "")
                for match in re.finditer(r"\bWeek\s+(\d+)\b", val, re.I):
                    if int(match.group(1)) >= int(week):
                        errors.append(f"section {sid}: card mentions Week {match.group(1)} >= publication week {week}")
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
    # determinism: a second build must produce the same dossier_id (cache may serve results)
    again = build_article_dossier(
        slot=job["slot"], brief=job["brief"], season=season, week=week,
        article_type=job["article_type_id"], agent_id=job.get("agent_id"),
        slot_target=job.get("slot_target"), tool_runner=tool_runner, cache=dossier_cache,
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
    return {
        "slot": job["slot"], "arm": arm, "ok": not blocks, "blocks": blocks,
        "warnings": warnings, "dossier": dossier, "dossier_id": dossier.get("dossier_id"),
        "dossier_stats": dossier.get("stats"), "leakage": leak, "prompt": prompt,
    }


# --------------------------------------------------------------------------- budget / allowance guards

def _window_percent(payload: dict | None, window: str):
    try:
        return float(payload["windows"][window]["percent"])
    except Exception:
        return None


def allowance_guard(model: str, before: dict | None, budget_pct=(25.0, 50.0, 25.0)) -> str | None:
    """Refuse a Go pass that would cross the experiment headroom (five_hour, weekly, monthly)."""
    try:
        from newsroom.tool_loop.go_transport import is_go_model
        if not is_go_model(model):
            return f"model {model!r} is not an OpenCode Go id"
    except Exception:
        pass
    limits = {"five_hour": budget_pct[0], "weekly": budget_pct[1], "monthly": budget_pct[2]}
    for window, limit in limits.items():
        value = _window_percent(before, window)
        if value is not None and value >= limit:
            return f"Go {window} window at {value:.0f}% (limit {limit:.0f}%)"
    return None


def budget_guard(spent_usd: float, budget_usd: float | None, next_estimate_usd: float = 0.0) -> str | None:
    """Refuse the next cell when the experiment budget cap would be crossed."""
    if budget_usd is None:
        return None
    if float(spent_usd) >= float(budget_usd):
        return f"budget cap reached: spent ${float(spent_usd):.4f} >= ${float(budget_usd):.4f}"
    if next_estimate_usd and float(spent_usd) + float(next_estimate_usd) > float(budget_usd):
        return (f"next cell estimate would cross budget: ${float(spent_usd):.4f} + "
                f"${float(next_estimate_usd):.4f} > ${float(budget_usd):.4f}")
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
    by_key = {(r.get("slot"), r.get("arm") or r.get("model"), r.get("repeat", 0)): r for r in records}
    lines = [f"# Evidence dossier + slim tool loop experiment, {season} Week {week} (blind)", "",
             "Each slot compares anonymous versions A/B/C. The answer key is in answer_key.json, not here.", ""]
    answer_key = {"season": int(season), "week": int(week), "slots": {}}
    for job in jobs:
        slot = job.get("slot")
        order = blind_order(slot, arms, season, week)
        labels = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
        slot_key = []
        lines.append(f"## {slot} — {job.get('article_type_name') or job.get('article_type_id')} ({job.get('handle')})")
        lines.append("")
        for idx, arm in enumerate(order):
            label = labels[idx]
            record = by_key.get((slot, arm, 0)) or {}
            slot_key.append({"label": label, "arm": arm})
            lines.append(f"### {label}")
            lines.append("")
            text = record.get("text") or f"*(no text: {record.get('failure_reason') or 'missing'})*"
            lines.append(text)
            lines.append("")
        answer_key["slots"][slot] = slot_key
        lines.append("---")
        lines.append("")
    with open(os.path.join(out_dir, "blind_read.md"), "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")
    with open(os.path.join(out_dir, "answer_key.json"), "w", encoding="utf-8") as handle:
        json.dump(answer_key, handle, indent=1, sort_keys=True)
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
    with open(os.path.join(out_dir, "scoring_sheet.md"), "w", encoding="utf-8") as handle:
        handle.write("\n".join(scoring) + "\n")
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

def dry_run(dispatcher, *, season: int, week: int, slots: list[str], arms: list[str],
            out_dir: str, writer_model: str | None = None, planner_model: str | None = None,
            tool_runner=None, dossier_cache=None, db_fingerprint: str | None = None) -> dict:
    """Offline preflight: build/freeze prompts and dossiers, run gates; no model client."""
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(os.path.join(out_dir, "dossiers"), exist_ok=True)
    os.makedirs(os.path.join(out_dir, "tool_traces"), exist_ok=True)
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
             db_fingerprint: str | None = None, repeats: int = 1) -> dict:
    """Run the paired cells live under the budget/allowance guard. Preflight runs first and a
    blocked cell never constructs a client or spends allowance."""
    writer_model = writer_model or os.environ.get(WRITER_MODEL_ENV) or DEFAULT_WRITER_MODEL
    planner_model = planner_model or planner_model_default()
    dry = dry_run(dispatcher, season=season, week=week, slots=slots, arms=arms, out_dir=out_dir,
                  writer_model=writer_model, planner_model=planner_model, tool_runner=tool_runner,
                  dossier_cache=dossier_cache, db_fingerprint=db_fingerprint)
    if not dry.get("ok"):
        return {"ok": False, "blocked": dry.get("blocked") or [], "out_dir": out_dir, "results": []}
    jobs = dry["jobs"]
    cache = dossier_cache if dossier_cache is not None else ToolResultCache(db_fingerprint=db_fingerprint)
    client = None
    planner_client = None
    allowance_before = allowance_fn() if allowance_fn else None
    guard_reason = allowance_guard(writer_model, allowance_before)
    if guard_reason:
        return {"ok": False, "blocked": [{"slot": None, "arm": None, "reason": guard_reason}],
                "out_dir": out_dir, "results": []}
    results_path = os.path.join(out_dir, "results.jsonl")
    records = []
    spent = 0.0
    for job in jobs:
        for arm in arms:
            for repeat in range(max(1, repeats)):
                reason = budget_guard(spent, budget_usd)
                if reason:
                    return {"ok": False, "blocked": [{"slot": job["slot"], "arm": arm, "reason": reason}],
                            "out_dir": out_dir, "results": records, "spent_usd": round(spent, 6)}
                prompt = compile_arm_prompt(dispatcher, job, arm, season, week,
                                            dossier=dry["dossiers"][job["slot"]],
                                            tool_runner=tool_runner, dossier_cache=cache)
                if client is None:
                    if writer_client_factory is None:
                        from tools.article_model_compare import client_for
                        client, err = client_for(writer_model)
                        if client is None:
                            return {"ok": False, "blocked": [{"slot": job["slot"], "arm": arm, "reason": err}],
                                    "out_dir": out_dir, "results": records}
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
                capture = {}
                started = time.time()
                try:
                    dispatcher._execute_agent(
                        prompt, season, week, job["team_id"], live=True,
                        model=writer_model, save_to_db=False, slot=job["slot"],
                        article_type=job["article_type_id"], client=client, capture=capture,
                        evidence_mode=arm if arm != "full" else "full",
                        tool_cache=cache, planner_client=planner_client,
                        brief=job["brief"], slot_target=job.get("slot_target"),
                        tool_runner=tool_runner,
                    )
                except Exception as exc:  # one failure never loses the paired record
                    capture.setdefault("text", "")
                    capture["failure_reason"] = capture.get("failure_reason") or f"{type(exc).__name__}: {exc}"
                usage_calls = capture.get("usage_calls") or []
                from tools.article_model_compare import cost_usd, token_totals
                cost = cost_usd(writer_model, usage_calls) or 0.0
                planner_stats = (capture.get("planner") or {}).get("stats") or {}
                cost += float(planner_stats.get("planner_list_cost_usd") or 0.0)
                spent += cost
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
                    "cost_usd": round(cost, 6),
                    "evidence": (prompt.get("task_instruction") or "") + "\n" + "\n".join(
                        (c.get("result") or "") for c in tool_calls),
                    "evidence_mode": capture.get("evidence_mode", arm),
                    "dossier_id": capture.get("dossier_id") or prompt.get("dossier_id"),
                    "dossier_stats": capture.get("dossier_stats"),
                    "tool_cache": capture.get("tool_cache"),
                    "compaction": capture.get("compaction"),
                    "planner": capture.get("planner"),
                }
                records.append(record)
                with open(results_path, "a", encoding="utf-8") as handle:
                    handle.write(json.dumps(record) + "\n")
    allowance_after = allowance_fn() if allowance_fn else None
    manifest = build_manifest(
        season=season, week=week, slots=[j["slot"] for j in jobs], arms=arms, jobs=jobs,
        dossiers=dry["dossiers"], writer_model=writer_model, planner_model=planner_model,
        allowance_before=allowance_before, allowance_after=allowance_after,
        extra={"dry_run": False, "db_fingerprint": db_fingerprint,
               "budget_usd": budget_usd, "spent_usd": round(spent, 6)},
    )
    with open(os.path.join(out_dir, "manifest.json"), "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, indent=1, sort_keys=True)
    write_artifacts(out_dir, season=season, week=week, arms=arms, jobs=[
        {"slot": j["slot"], "article_type_id": j["article_type_id"],
         "article_type_name": j["article_type_name"], "display_name": j["display_name"],
         "handle": j["handle"], "archetype": j["archetype"], "team_id": j["team_id"],
         "desk": j["desk"], "desk_note": j.get("desk_note")} for j in jobs],
        records=records, writer_model=writer_model)
    return {"ok": True, "blocked": [], "out_dir": out_dir, "results": records,
            "spent_usd": round(spent, 6), "manifest": manifest}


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
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = args.out or os.path.join(ROOT, "verify_output", "dossier_experiment", stamp)
    os.makedirs(out_dir, exist_ok=True)
    from newsroom.swarm_dispatcher import SwarmDispatcher
    dispatcher = SwarmDispatcher(debug_mode=False)
    if args.dry_run or not args.live:
        result = dry_run(dispatcher, season=args.season, week=args.week, slots=args.slots,
                         arms=arms, out_dir=out_dir, writer_model=args.writer_model,
                         planner_model=args.planner_model)
        print(f"[dossier_experiment] dry-run {'ok' if result['ok'] else 'BLOCKED'}: {out_dir}")
        return 0 if result["ok"] else 1
    result = run_live(dispatcher, season=args.season, week=args.week, slots=args.slots,
                      arms=arms, out_dir=out_dir, writer_model=args.writer_model,
                      planner_model=args.planner_model, budget_usd=args.budget_usd,
                      repeats=args.repeats)
    print(f"[dossier_experiment] live {'ok' if result['ok'] else 'BLOCKED'}: {out_dir}")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
