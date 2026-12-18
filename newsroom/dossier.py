"""Deterministic as-of-week evidence dossier (`mu.evidence_dossier/v1`, U0).

`build_article_dossier(slot, brief, season, week, article_type, ...)` enters
`newsroom.run_context.article_run_context` and calls existing read-only newsroom DB tools
(or an injected `tool_runner` in tests). It makes zero model calls and never writes the
database. Template selection is per article family (`newsroom/config/dossier_templates.json`);
every section carries explicit status (`available` / `missing` / `error` /
`source_conflict` / `not_recorded`), source tool/args/hash, compact source-indexed cards with
stable `fact_id`s, P8-04 labels carried verbatim, latest-only labels, and explicit omissions.

The dossier id is the SHA-256 of the canonical dossier content excluding `dossier_id` and the
runtime-only `stats` block, so two builds against the same data are byte-stable.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import time
from typing import Any, Callable

from newsroom.run_context import (
    article_run_context,
    context_offseason_event,
    context_season,
    context_week,
)
from newsroom.tool_loop.evidence_prompt import (
    CONFIG_DIR,
    DOSSIER_TEMPLATES_PATH,
    family_for_article_type,
    load_dossier_templates,
)

DOSSIER_SCHEMA_VERSION = "mu.evidence_dossier/v1"
DEFAULT_MAX_CARDS_PER_SECTION = 15
RECORD_BOOK_MAX_CARDS = 96
DEFAULT_MAX_CHARS = 30000

LATEST_ONLY_TOOLS = frozenset({
    "get_season_standings", "get_team_efficiency_profile", "get_player_season_stats",
    "get_player_context", "get_team_context", "get_advanced_team_analytics",
    "get_forward", "get_record_book", "get_top_popular_players", "get_top_rated_players",
    "get_all_team_popularities", "get_player_career", "get_team_history",
})
DEFAULT_FRESHNESS = {
    "as_of_rule": "article_run_context hides week >= publication week",
    "latest_only_fields": ["season_stats", "team_seasons", "popularity", "ratings"],
}
LABEL_KEYS = (
    "metric_labels", "metric_scope", "not_recorded", "latest_only_fields", "ranked_by",
    "source_conflict", "source_conflicts", "source_conflict_detail", "quote_source",
)
_OVR_PATTERNS = (
    (re.compile(r"\b\d{2,3}\s*(?:OVR|overall)\b", re.I), "[OVR omitted]"),
    (re.compile(r"\b(?:OVR|overall_rating|overall)\s*[:=]?\s*\d{2,3}\b", re.I), "[OVR omitted]"),
)
_PLACEHOLDER_RE = re.compile(r"^\$([a-z_]+)$")


def _sha256_text(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def _sanitize_text(text: Any) -> str:
    out = "" if text is None else str(text)
    for pattern, repl in _OVR_PATTERNS:
        out = pattern.sub(repl, out)
    return out


def _redact_ovr(value: Any) -> Any:
    """Remove numeric OVR fields from structured tool payloads before they become evidence."""
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            low = str(key).lower()
            if low in {"overall_rating", "ovr", "overall", "player_ovr", "team_ovr", "off_ovr", "def_ovr"}:
                continue
            out[key] = _redact_ovr(item)
        return out
    if isinstance(value, list):
        return [_redact_ovr(item) for item in value]
    if isinstance(value, str):
        return _sanitize_text(value)
    return value


def _parse_result(result: Any) -> tuple[Any, str]:
    """Return `(structured_or_none, text)` for a tool result."""
    if isinstance(result, (dict, list)):
        cleaned = _redact_ovr(result)
        return cleaned, _canonical_json(cleaned)
    if result is None:
        return None, ""
    text = _sanitize_text(result)
    stripped = text.strip()
    if stripped[:1] in ("{", "["):
        try:
            parsed = _redact_ovr(json.loads(stripped))
            return parsed, _canonical_json(parsed)
        except Exception:
            pass
    return None, text


def _merge_labels(target: dict, data: Any) -> None:
    if not isinstance(data, dict):
        return
    nested = data.get("labels")
    if isinstance(nested, dict):
        for key in LABEL_KEYS:
            if nested.get(key) not in (None, {}, [], ""):
                target[key] = copy.deepcopy(nested[key])
    for key in LABEL_KEYS:
        val = data.get(key)
        if val not in (None, {}, [], ""):
            if key == "source_conflicts" and isinstance(val, list):
                existing = target.setdefault("source_conflicts", [])
                if isinstance(existing, list):
                    for item in val:
                        if item not in existing:
                            existing.append(copy.deepcopy(item))
                else:
                    target[key] = copy.deepcopy(val)
            else:
                target[key] = copy.deepcopy(val)


def _normalise_card(raw: dict, fact_id: str, tool_name: str) -> dict:
    card = {
        "fact_id": fact_id,
        "label": _sanitize_text(raw.get("label") or raw.get("name") or tool_name),
        "value": _sanitize_text(raw.get("value") if raw.get("value") is not None else ""),
        "scope": raw.get("scope") or "",
        "source_field": raw.get("source_field") or tool_name,
    }
    for key in ("unit", "league_rank", "as_of"):
        if raw.get(key) not in (None, ""):
            card[key] = raw[key] if key == "league_rank" else _sanitize_text(raw[key])
    if isinstance(raw.get("row"), (dict, list)):
        card["row"] = raw["row"]
    return card


_ROW_KEY_ORDER = (
    "week", "game_id", "status", "outcome", "margin", "matchup", "team", "team_id",
    "opponent", "opponent_id", "record", "win_pct", "points_for", "points_against",
    "point_differential", "holder", "label", "category", "value", "season", "source",
    "source_conflict",
)
# Terse render keys for the long stat names (every value stays intact; cards keep the full
# structured row too).
_ROW_KEY_ALIASES = {
    "points_for": "pf", "points_against": "pa", "point_differential": "diff",
    "win_pct": "pct", "pythagorean_wins": "pw", "pyth_luck": "pl",
    "pace_production": "pace", "pass_yds_per_game": "py", "rush_yds_per_game": "ry",
    "giveaways_per_game": "gy", "takeaways_per_game": "ty",
    "turnover_margin": "tm", "category": "cat", "value": "val",
    "excitement_index": "E", "one_score_game": "one_score",
    "projected_excitement": "px", "projected_points": "pp",
    "away_score": "as", "home_score": "hs", "team_id": "tid",
    "discipline_rank": "disc_r", "fourth_down": "4th", "fourth_down_pct": "4th_pct",
    "fourth_down_rank": "4th_r", "penalties_per_game": "pen_g",
    "penalty_yards_per_game": "pen_ypg", "red_zone_defense_rank": "rz_def_r",
    "red_zone_rank": "rz_r", "red_zone_scoring_pct": "rz_score_pct",
    "red_zone_td_fg": "rz_tdfg", "red_zone_td_fg_allowed": "rz_tdfg_a",
    "red_zone_td_pct": "rz_td_pct", "red_zone_td_pct_allowed": "rz_td_pct_a",
    "red_zone_trips": "rz_trips", "red_zone_trips_allowed": "rz_trips_a",
    "third_down": "3rd", "third_down_pct": "3rd_pct", "third_down_rank": "3rd_r",
    "third_down_allowed": "3rd_a", "third_down_defense_rank": "3rd_def_r",
    "two_point_tries": "2pt", "two_point_successes": "2pt_ok",
    "previous_record": "prev", "previous_holders": "prev_h", "holder": "hr",
    "situational": "sit", "red_zone_trips_per_game": "rz_trips_g",
    "third_down_conversions_allowed": "3rd_a_conv", "third_down_pct_allowed": "3rd_pct_a",
    "third_down_defense_rank": "3rd_def_r", "through_week": "thru_wk",
    "two_point": "2pt", "two_point_tries": "2pt_tries", "two_point_successes": "2pt_ok",
    "team": "tm", "record": "rec", "season": "yr", "label": "lb", "source": "src",
    "matchup": "mu", "away_team": "at", "home_team": "ht", "status": "st",
    "game_id": "gid", "margin": "mg",
}


def _compact_scalar(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return _sanitize_text(value)
    if isinstance(value, (int, float, bool)):
        return str(value)
    return _canonical_json(value)


def _compact_row(item: Any) -> str:
    """One terse line per row (team/game/record), flattening nested dicts with terse keys.

    Every field value stays intact (one key=value per fact); nested dicts become their own
    key=value fields on the same line instead of a verbose JSON blob.
    """
    if isinstance(item, dict):
        keys = [k for k in _ROW_KEY_ORDER if k in item]
        keys.extend(k for k in item if k not in keys)
        parts = []
        for key in keys:
            val = item.get(key)
            if val is None or val == "" or val == [] or val == {}:
                continue
            shown_key = _ROW_KEY_ALIASES.get(key, key)
            if isinstance(val, dict):
                nested = _compact_row(val)
                if nested:
                    parts.append(nested)
                continue
            parts.append(f"{shown_key}={_compact_scalar(val)}")
        return "; ".join(parts)
    if isinstance(item, list):
        return ", ".join(_compact_scalar(x) for x in item)
    return _sanitize_text(item)


def _row_card(label: str, item: Any, tool_name: str, source_field: str) -> dict:
    return {
        "label": label,
        "value": _compact_row(item),
        "source_field": source_field,
        "row": item if isinstance(item, (dict, list)) else None,
    }


def _cards_from_data(data: Any, text: str, tool_name: str, start_index: int,
                     max_cards: int | None = DEFAULT_MAX_CARDS_PER_SECTION,
                     *, section_id: str | None = None) -> tuple[list[dict], int, list[str]]:
    """Turn structured or plain-text tool output into compact fact cards.

    `max_cards=None` means no cap (required sections). Tabular rows render as one compact line
    each; schedules are ordered newest first. Returns `(cards, omitted_rows, omitted_labels)`.
    """
    raw_cards: list[dict] = []

    def add_from_obj(obj: Any, prefix: str = ""):
        if max_cards is not None and len(raw_cards) > max_cards + 500:
            return
        if isinstance(obj, dict):
            if "cards" in obj and isinstance(obj["cards"], list):
                for item in obj["cards"]:
                    if isinstance(item, dict):
                        raw_cards.append(item)
                    else:
                        raw_cards.append({"label": prefix or tool_name, "value": item})
                return
            # Known tabular collections render one compact row per entry.
            for key in ("leaders", "rows", "events", "entries", "transactions", "results", "items"):
                if isinstance(obj.get(key), list) and obj[key]:
                    for item in obj[key]:
                        if isinstance(item, dict):
                            raw_cards.append(_row_card(
                                f"{prefix + '.' if prefix else ''}{key}", item, tool_name,
                                f"{tool_name}.{key}"))
                        else:
                            raw_cards.append({
                                "label": f"{prefix + '.' if prefix else ''}{key}",
                                "value": _compact_scalar(item),
                                "source_field": f"{tool_name}.{key}",
                            })
            for key, val in obj.items():
                if key in {"cards", "labels", "leaders", "rows", "events", "entries",
                           "transactions", "results", "items", "metric_labels", "metric_scope",
                           "not_recorded", "latest_only_fields", "ranked_by", "source_conflict",
                           "source_conflicts"}:
                    continue
                full_key = f"{prefix}.{key}" if prefix else str(key)
                if isinstance(val, (str, int, float, bool)) or val is None:
                    raw_cards.append({
                        "label": full_key,
                        "value": _sanitize_text(val if val is not None else ""),
                        "source_field": f"{tool_name}.{full_key}",
                    })
                elif isinstance(val, dict):
                    if len(val) <= 12 and all(not isinstance(v, (dict, list)) for v in val.values()):
                        raw_cards.append({
                            "label": full_key,
                            "value": _compact_row(val),
                            "source_field": f"{tool_name}.{full_key}",
                            "row": val,
                        })
                    else:
                        add_from_obj(val, full_key)
                elif isinstance(val, list):
                    items = val
                    if key == "season_schedule" or section_id == "team_schedule":
                        def _week_key(entry):
                            if isinstance(entry, dict):
                                try:
                                    return -int(entry.get("week") or 0)
                                except Exception:
                                    return 0
                            return 0
                        items = sorted(items, key=_week_key)
                    for idx, item in enumerate(items):
                        if isinstance(item, dict):
                            raw_cards.append(_row_card(
                                f"{full_key}[{idx}]", item, tool_name, f"{tool_name}.{full_key}"))
                        else:
                            raw_cards.append({
                                "label": f"{full_key}[{idx}]",
                                "value": _compact_scalar(item),
                                "source_field": f"{tool_name}.{full_key}",
                            })
        elif isinstance(obj, list):
            items = obj
            if section_id == "team_schedule":
                items = sorted(items, key=lambda entry: -int(entry.get("week") or 0)
                               if isinstance(entry, dict) else 0)
            for idx, item in enumerate(items):
                if isinstance(item, dict):
                    raw_cards.append(_row_card(
                        f"{prefix or tool_name}[{idx}]", item, tool_name, tool_name))
                else:
                    raw_cards.append({
                        "label": f"{prefix or tool_name}[{idx}]",
                        "value": _compact_scalar(item),
                        "source_field": tool_name,
                    })

    if data is not None:
        add_from_obj(data)
    else:
        for line in (text or "").splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            if stripped.startswith(("- ", "* ")):
                stripped = stripped[2:].strip()
            if ":" in stripped:
                label, value = stripped.split(":", 1)
                if len(label) <= 48:
                    raw_cards.append({"label": label.strip(), "value": value.strip(),
                                      "source_field": tool_name})
                    continue
            raw_cards.append({"label": tool_name, "value": stripped, "source_field": tool_name})

    # Newest first for team schedules wherever the payload placed the week list.
    if section_id == "team_schedule" or tool_name == "get_team_season_schedule":
        def _row_week(card):
            row = card.get("row")
            if isinstance(row, dict):
                try:
                    return int(row.get("week") or 0)
                except Exception:
                    return 0
            return 0
        if any(_row_week(c) for c in raw_cards):
            raw_cards = sorted(raw_cards, key=_row_week, reverse=True)

    kept = raw_cards if max_cards is None else raw_cards[:max_cards]
    omitted = raw_cards[len(kept):]
    omitted_labels = [
        str(item.get("label") or item.get("name") or item.get("fact_id") or "")
        for item in omitted[:25]
    ]
    cards = [
        _normalise_card(item, f"F-{start_index + idx:04d}", tool_name)
        for idx, item in enumerate(kept, 1)
    ]
    return cards, len(omitted), omitted_labels


def _first_present(mapping: dict, keys: tuple[str, ...]):
    for key in keys:
        if mapping.get(key) not in (None, ""):
            return mapping[key]
    return None


def _subject_context(slot_target: dict | None, brief: dict) -> dict:
    target = slot_target or {}
    brief = brief or {}
    team_id = _first_present(target, ("team_id",))
    if team_id is None:
        team_id = _first_present(brief, ("team_id", "assigned_team_id", "subject_team_id"))
    game_id = _first_present(target, ("game_id",))
    if game_id is None:
        game_id = _first_present(brief, ("game_id", "subject_game_id"))
    opponent = _first_present(target, ("opponent_team_id",))
    if opponent is None:
        opponent = _first_present(brief, ("opponent_team_id", "opponent_identifier", "opponent"))
    player = _first_present(brief, (
        "player_identifier", "subject_player", "subject_player_id", "player_id",
        "player_name", "player", "subject_player_name",
    ))
    if player is None:
        player = _first_present(target, ("player_identifier", "player_id", "player_name"))
    team = team_id
    if team is None:
        team = _first_present(brief, ("team_identifier", "team_abbr", "team", "team_name"))
    if team is None:
        team = _first_present(target, ("team_abbreviation", "team_name"))
    award = _first_present(brief, ("award", "subject_award")) or _first_present(target, ("award",))
    note = _first_present(target, ("note",)) or _first_present(brief, ("note", "subject_note")) or ""
    kind = "game" if game_id else "player" if player else "team" if (team_id is not None or team) else "league"
    return {
        "kind": kind,
        "team_id": team_id,
        "game_id": game_id,
        "note": str(note),
        "team": "" if team is None else str(team),
        "opponent": "" if opponent is None else str(opponent),
        "player": "" if player is None else str(player),
        "award": "" if award is None else str(award),
    }


def _resolve_one_arg(value: Any, tokens: dict) -> tuple[Any, str | None]:
    if isinstance(value, str):
        match = _PLACEHOLDER_RE.match(value.strip())
        if match:
            token = match.group(1)
            resolved = tokens.get(token)
            if resolved is None or resolved == "":
                return None, token
            return resolved, None
    return value, None


def _resolve_args(args: dict | None, tokens: dict, allow_empty: bool = False) -> tuple[dict, list[str]]:
    out, missing = {}, []
    for key, raw in (args or {}).items():
        val, missing_token = _resolve_one_arg(raw, tokens)
        if missing_token is not None:
            if allow_empty:
                out[key] = ""
            else:
                missing.append(missing_token)
        else:
            out[key] = val
    return out, missing


def _default_tool_runner(tool_name: str, args: dict):
    from newsroom import db_tools
    fn = getattr(db_tools, tool_name, None)
    if fn is None:
        try:
            from newsroom import fantasy_tools
            fn = getattr(fantasy_tools, tool_name, None)
        except Exception:
            fn = None
    if fn is None:
        raise AttributeError(f"unknown newsroom DB tool {tool_name!r}")
    fn = getattr(fn, "func", fn)
    return fn(**(args or {}))


def _tool_exists(tool_name: str, tool_runner=None) -> bool:
    tools = getattr(tool_runner, "tools", None) if tool_runner is not None else None
    if tools is not None and tool_name in tools:
        return True
    try:
        from newsroom import db_tools
        if getattr(db_tools, tool_name, None) is not None:
            return True
    except Exception:
        pass
    try:
        from newsroom import fantasy_tools
        if getattr(fantasy_tools, tool_name, None) is not None:
            return True
    except Exception:
        pass
    return False


def _invoke(tool_name: str, args: dict, tool_runner, cache):
    runner = tool_runner or _default_tool_runner

    def call(**kwargs):
        return runner(tool_name, kwargs)

    if cache is not None:
        return cache.get_or_call(tool_name, call, **(args or {}))
    return runner(tool_name, args)


def _errorish(text: str) -> bool:
    stripped = (text or "").lstrip()
    return stripped.startswith("Error:") or stripped.startswith("Tool Error:")


def _empty_result(data: Any, text: str) -> bool:
    if data is not None:
        return data in ({}, [])
    return not (text or "").strip() or (text or "").strip().lower() in {"none", "null", "{}", "[]"}


def _build_section(section_id: str, title: str, tool_name: str, template: dict,
                   tokens: dict, tool_runner, cache, start_index: int) -> tuple[dict, int, int, bool]:
    """Build one dossier section. Returns `(section, next_card_index, calls, cache_hit_count)`."""
    allow_empty = section_id in (template.get("section_allow_empty") or [])
    args_list = (template.get("section_args_list") or {}).get(section_id)
    raw_calls: list[tuple[dict, Any, str, str | None, list[str]]] = []
    if args_list:
        resolved_calls = []
        all_missing: list[str] = []
        for raw_args in args_list:
            args, missing = _resolve_args(raw_args, tokens, allow_empty=allow_empty)
            if missing:
                all_missing.extend(missing)
                continue
            resolved_calls.append(args)
        if not resolved_calls:
            return (_missing_section(section_id, title, tool_name, args_list[0] if args_list else {},
                                     allow_empty, template, "no " + ", ".join(sorted(set(all_missing))) + " selected yet",
                                     start_index, 0, 0), start_index, 0, 0)
        call_args_for_source = {"calls": resolved_calls}
        calls_to_run = [(None, resolved_calls)]
    else:
        args, missing = _resolve_args((template.get("section_args") or {}).get(section_id), tokens,
                                      allow_empty=allow_empty)
        if missing:
            return (_missing_section(section_id, title, tool_name,
                                     (template.get("section_args") or {}).get(section_id) or {},
                                     allow_empty, template, "no " + ", ".join(sorted(set(missing))) + " selected yet",
                                     start_index, 0, 0), start_index, 0, 0)
        call_args_for_source = args
        calls_to_run = [(args, None)]

    calls = 0
    hits_before = cache.stats().get("hits", 0) if cache is not None else 0
    raw_texts: list[str] = []
    merged_data: Any = None
    labels: dict = {}
    status = "available"
    detail = None
    errors: list[str] = []
    conflicts: list[str] = []
    for single_args, multi_list in calls_to_run:
        arg_batch = [single_args] if multi_list is None else multi_list
        for one_args in arg_batch:
            calls += 1
            try:
                result = _invoke(tool_name, one_args, tool_runner, cache)
            except Exception as exc:  # noqa: BLE001 - a tool error is recorded, never evidence prose
                errors.append(str(exc) or type(exc).__name__)
                status = "error"
                continue
            data, text = _parse_result(result)
            if _empty_result(data, text):
                if status != "error":
                    status = "missing"
                continue
            if data is None and _errorish(text):
                errors.append(text)
                status = "error"
                continue
            raw_texts.append(text)
            if data is not None:
                if merged_data is None:
                    merged_data = data
                elif isinstance(merged_data, list) and isinstance(data, list):
                    merged_data = merged_data + data
                elif isinstance(merged_data, dict) and isinstance(data, dict):
                    merged_data = {**merged_data, **data}
                else:
                    raw_texts.append(_canonical_json(data))
            _merge_labels(labels, data)
            if data is None and "source_conflict" in text.lower():
                labels.setdefault("source_conflict", "mentioned in source text")
            conflict_val = labels.get("source_conflict") or labels.get("source_conflicts")
            if conflict_val not in (None, {}, [], "", False):
                conflicts.append(_canonical_json(conflict_val) if not isinstance(conflict_val, str) else conflict_val)

    hits_after = cache.stats().get("hits", 0) if cache is not None else 0
    if status == "error" or errors:
        # Any tool error on a section marks the whole section error; error text is never evidence prose.
        sec = {
            "id": section_id,
            "title": title,
            "status": "error",
            "source": {"tool": tool_name, "args": call_args_for_source, "cutoff_applied": True,
                       "raw_sha256": _sha256_text("\n".join(errors))},
            "cards": [],
            "labels": labels,
            "original_sha256": _sha256_text("\n".join(errors)),
            "detail": "; ".join(errors),
        }
        return sec, start_index, calls, max(0, hits_after - hits_before)
    if not raw_texts:
        return (_missing_section(section_id, title, tool_name, call_args_for_source, allow_empty, template,
                                 "tool returned no data" if not errors else "; ".join(errors),
                                 start_index, calls, max(0, hits_after - hits_before)),
                start_index, calls, max(0, hits_after - hits_before))
    if status == "missing":
        status = "available"

    combined_text = "\n".join(raw_texts)
    combined_data = merged_data if isinstance(merged_data, (dict, list)) else None
    required_section = section_id in (template.get("required_sections") or [])
    # M-5929 F7: the record-book overview carries hundreds of league-wide rows and made recap
    # dossiers 43.5-45.7k chars. Keep every team/game row uncapped, but bound this one
    # non-team/non-game bulk section (with explicit omissions and labels) so recap dossiers stay
    # within the 20-30k target.
    max_cards = None if required_section else DEFAULT_MAX_CARDS_PER_SECTION
    if section_id == "record_book":
        max_cards = RECORD_BOOK_MAX_CARDS
    cards, omitted_rows, omitted_labels = _cards_from_data(
        combined_data, combined_text, tool_name, start_index,
        max_cards=max_cards, section_id=section_id)
    # Preserve P8-04 / freshness labels verbatim.
    if tool_name in LATEST_ONLY_TOOLS:
        labels.setdefault("latest_only_fields", list(DEFAULT_FRESHNESS["latest_only_fields"]))
    if conflicts:
        status = "source_conflict"
    elif labels.get("not_recorded") and not cards:
        status = "not_recorded"
    raw_hash = _sha256_text(combined_text)
    sec = {
        "id": section_id,
        "title": title,
        "status": status,
        "source": {
            "tool": tool_name,
            "args": call_args_for_source,
            "cutoff_applied": True,
            "raw_sha256": raw_hash,
        },
        "cards": cards,
        "labels": labels,
        "original_sha256": raw_hash,
    }
    if detail:
        sec["detail"] = detail
    if omitted_rows:
        sec["omissions"] = {"omitted_rows": omitted_rows, "reason": "row cap", "expand_tool": tool_name}
        if omitted_labels:
            sec["omissions"]["omitted_labels"] = omitted_labels
    return sec, start_index + len(cards), calls, max(0, hits_after - hits_before)


def _missing_section(section_id: str, title: str, tool_name: str, args: Any, allow_empty: bool,
                     template: dict, reason: str, start_index: int, calls: int, hits: int) -> dict:
    sec = {
        "id": section_id,
        "title": title,
        "status": "missing",
        "source": {"tool": tool_name, "args": args or {}, "cutoff_applied": True, "raw_sha256": None},
        "cards": [],
        "labels": {},
        "original_sha256": None,
        "detail": reason,
    }
    if not allow_empty and section_id not in (template.get("section_missing_allowed") or []):
        sec["required"] = True
    return sec


def _section_title(section_id: str, family: str, week: int) -> str:
    titles = {
        "weekly_slate": f"Week {week} results (as of publication)",
        "game_box_score": "Game box score and game script",
        "standings": "League standings (latest-only aggregates labelled)",
        "team_efficiency": "Team efficiency and situational profile",
        "record_book": "Record book (source conflicts preserved)",
        "player_season_stats": "Player season stat line",
        "transactions": "League transactions (through publication week)",
        "coach_profile": "Head coach profile",
        "player_context": "Player context and career arc",
        "player_career": "Player career record",
        "player_contract": "Player contract",
        "team_context": "Team context and roster baseline",
        "team_history": "Franchise history and five-year arc",
        "season_standings": "League standings",
        "fantasy_rankings": "Fantasy rankings for the week",
        "fantasy_player_profile": "Fantasy player profile",
        "fantasy_usage": "Fantasy usage and volume",
        "defense_vs_position": "Defense vs position",
        "scheme_splits": "Player scheme splits (labeled per game)",
        "injury_report": "Injury report",
        "week_results": "Last week's fantasy results",
        "matchup_edges": "Matchup edges",
        "team_schedule": "Team season schedule and game log",
        "league_transactions": "League transactions",
        "press_conference": "Head coach press conference transcripts",
        "award_race": "Award candidate races",
        "defense_leaders": "Defense and special teams leaders (ranked_by labeled)",
        "quotes": "Canonical quote ledger entries",
    }
    return titles.get(section_id, section_id.replace("_", " ").capitalize())


def _quote_ledger_available(tool_runner) -> bool:
    if tool_runner is not None:
        tools = getattr(tool_runner, "tools", None)
        if tools is not None:
            return "get_quotes" in tools
    try:
        from newsroom import quote_desk
        if not quote_desk.enabled():
            return False
    except Exception:
        pass
    return _tool_exists("get_quotes", tool_runner)


def _build_quotes(tool_runner, cache, tokens: dict, start_index: int) -> tuple[dict, int, int, int, dict | None]:
    if not _quote_ledger_available(tool_runner):
        return (
            {"available": False,
             "note": "canonical quote ledger not enabled/available; no named quotes supplied in the dossier"},
            start_index, 0, 0, None,
        )
    args = {"team_identifier": tokens.get("team") or "", "season": tokens.get("season"),
            "week": tokens.get("week")}
    hits_before = cache.stats().get("hits", 0) if cache is not None else 0
    try:
        result = _invoke("get_quotes", args, tool_runner, cache)
        data, text = _parse_result(result)
        if data is None and _errorish(text):
            return ({"available": False, "note": text}, start_index, 1,
                    max(0, (cache.stats().get("hits", 0) if cache else 0) - hits_before), None)
        if _empty_result(data, text):
            return ({"available": True, "source": {"tool": "get_quotes", "args": args},
                     "entries": [], "note": "no ledger quotes for this subject/week"},
                    start_index, 1, max(0, (cache.stats().get("hits", 0) if cache else 0) - hits_before), None)
        entries = []
        if isinstance(data, dict):
            entries = data.get("quotes") or data.get("entries") or data.get("cards") or [data]
        elif isinstance(data, list):
            entries = data
        else:
            entries = [{"text": line.strip(), "source": "get_quotes"} for line in text.splitlines() if line.strip()]
        entries = [_redact_ovr(e) for e in entries]
        cards, omitted, omitted_labels = _cards_from_data({"cards": [
            {"label": str(e.get("speaker") or "quote") if isinstance(e, dict) else "quote",
             "value": _canonical_json(e) if isinstance(e, dict) else str(e),
             "source_field": "quote_ledger"}
            for e in entries
        ]}, "", "get_quotes", start_index, max_cards=DEFAULT_MAX_CARDS_PER_SECTION,
            section_id="quotes")
        section = {
            "id": "quotes",
            "title": _section_title("quotes", "any", tokens.get("week") or 0),
            "status": "available",
            "source": {"tool": "get_quotes", "args": args, "cutoff_applied": True,
                       "raw_sha256": _sha256_text(text)},
            "cards": cards,
            "labels": {"quote_source": "canonical_quote_ledger"},
            "original_sha256": _sha256_text(text),
            "quote_entries": entries,
        }
        if omitted:
            section["omissions"] = {"omitted_rows": omitted, "reason": "row cap", "expand_tool": "get_quotes"}
            if omitted_labels:
                section["omissions"]["omitted_labels"] = omitted_labels
        summary = {
            "available": True,
            "source": {"tool": "get_quotes", "args": args},
            "entries": entries[:len(cards)],
            "note": "only verbatim canonical ledger entries are citable named speech",
        }
        return summary, start_index + len(cards), 1, max(0, (cache.stats().get("hits", 0) if cache else 0) - hits_before), section
    except Exception as exc:  # noqa: BLE001 - quote ledger errors never become evidence prose
        return ({"available": False, "note": f"quote ledger error: {exc}"}, start_index, 1, 0, None)


def _apply_max_chars(dossier: dict, max_chars: int | None) -> None:
    if max_chars is None:
        return
    from newsroom.tool_loop.evidence_prompt import render_dossier_block
    budget = int(max_chars)
    if budget <= 0:
        return
    trimmed = 0
    protected = {"weekly_slate", "standings", "team_schedule", "team_efficiency",
                 "game_box_score", "season_standings"}
    while len(render_dossier_block(dossier)) > budget:
        sections = [s for s in (dossier.get("sections") or []) if s.get("cards")]
        if not sections:
            break
        # Trim bulky non-team/non-game sections first; keep every team and game row where possible.
        target = max(sections, key=lambda s: (0 if s.get("id") in protected else 1,
                                              len(s.get("cards") or [])))
        popped = target["cards"].pop()
        trimmed += 1
        omissions = target.setdefault("omissions", {})
        omissions["omitted_rows"] = int(omissions.get("omitted_rows") or 0) + 1
        omissions["reason"] = "max_chars safety cap"
        omissions["expand_tool"] = (target.get("source") or {}).get("tool")
        labels = omissions.setdefault("omitted_labels", [])
        if isinstance(labels, list) and len(labels) < 25:
            labels.append(str(popped.get("label") or popped.get("fact_id") or ""))
    if trimmed:
        dossier["omissions"] = {"omitted_rows": trimmed, "reason": "max_chars safety cap"}


def _dossier_id(dossier: dict) -> str:
    payload = copy.deepcopy(dossier)
    payload.pop("dossier_id", None)
    payload.pop("stats", None)
    return _sha256_text(_canonical_json(payload))


def _aggregate_source_conflicts(sections: list[dict]) -> list[dict]:
    conflicts: list[dict] = []
    for section in sections:
        labels = section.get("labels") or {}
        for key in ("source_conflict", "source_conflicts"):
            val = labels.get(key)
            if val not in (None, {}, [], "", False):
                detail = val if isinstance(val, str) else _canonical_json(val)
                entry = {"section": section["id"], "detail": detail}
                if entry not in conflicts:
                    conflicts.append(entry)
        if section.get("status") == "source_conflict" and not any(
                c.get("section") == section["id"] for c in conflicts):
            conflicts.append({"section": section["id"], "detail": "source_conflict status"})
    return conflicts


def build_article_dossier(
    *,
    slot: str,
    brief: dict,
    season: int,
    week: int,
    article_type: str,
    agent_id: str | None = None,
    slot_target: dict | None = None,
    tool_runner: Callable | None = None,
    cache=None,
    max_chars: int | None = DEFAULT_MAX_CHARS,
    article_types_dir: str | None = None,
) -> dict:
    """Build the deterministic `mu.evidence_dossier/v1` for one article assignment.

    `tool_runner(tool_name, args_dict) -> result` is the test seam; default calls existing
    read-only `newsroom.db_tools` / `newsroom.fantasy_tools` callables. `cache` is an optional
    `newsroom.tool_loop.tool_cache.ToolResultCache` shared per week. No model calls, no writes.
    """
    started = time.perf_counter()
    brief = brief or {}
    templates = load_dossier_templates()
    at = str(article_type or brief.get("article_type") or "").strip().upper()
    family = family_for_article_type(at, templates) or "exploratory"
    template = templates.get("families", {}).get(family, {})
    required_sections = list(template.get("required_sections") or [])
    optional_sections = list(template.get("optional_sections") or [])
    section_order = required_sections + [s for s in optional_sections if s not in required_sections]
    section_tools = template.get("section_tools") or {}
    ctx = _subject_context(slot_target, brief)
    tokens = {
        "season": int(season),
        "week": int(week),
        "recap_week": brief.get("recap_week") or max(1, int(week) - 1),
        "team": ctx["team"],
        "opponent": ctx["opponent"],
        "game_id": ctx["game_id"],
        "player": ctx["player"],
        "award": ctx["award"],
    }

    cache_hits_total = 0
    calls_total = 0
    sections: list[dict] = []
    missing: list[dict] = []
    fact_index = 1
    with article_run_context(int(season), int(week), brief.get("offseason_event")):
        for section_id in section_order:
            tool_name = section_tools.get(section_id)
            if not tool_name:
                continue
            section, fact_index, calls, hits = _build_section(
                section_id, _section_title(section_id, family, tokens["recap_week"]),
                tool_name, template, tokens, tool_runner, cache, fact_index,
            )
            calls_total += calls
            cache_hits_total += hits
            sections.append(section)
            if section.get("status") in ("missing", "error"):
                item = {
                    "section": section_id,
                    "reason": section.get("detail") or section.get("status"),
                    "expand_tool": tool_name,
                }
                missing.append(item)
        quote_summary, fact_index, q_calls, q_hits, quote_section = _build_quotes(
            tool_runner, cache, tokens, fact_index,
        )
        calls_total += q_calls
        cache_hits_total += q_hits
        if quote_section is not None:
            sections.append(quote_section)

    source_conflicts = _aggregate_source_conflicts(sections)
    press_section = next((s for s in sections if s.get("id") == "press_conference"), None)
    if press_section is None:
        press = {"available": False, "note": "no press conference section in this template"}
    elif press_section.get("status") == "available":
        press = {"available": True, "source": press_section.get("source"),
                 "cards": press_section.get("cards") or []}
    else:
        press = {"available": False,
                 "note": press_section.get("detail") or "no closed presser before publication week"}
    injuries_section = next((s for s in sections if s.get("id") == "injury_report"), None)
    injuries = list(injuries_section.get("cards") or []) if injuries_section else []
    articles_section = next((s for s in sections if s.get("id") == "recent_articles"), None)
    recent_articles = list(articles_section.get("cards") or []) if articles_section else []
    record_section = next((s for s in sections if s.get("id") == "record_book"), None)
    record_events = []
    if record_section:
        for card in record_section.get("cards") or []:
            record_events.append({
                "fact_id": card.get("fact_id"),
                "label": card.get("label"),
                "value": card.get("value"),
                "source_field": card.get("source_field"),
            })

    dossier = {
        "schema_version": DOSSIER_SCHEMA_VERSION,
        "franchise": {
            "name": str(brief.get("franchise_name") or brief.get("league_name") or "Project Mu"),
            "season": int(season),
            "week": int(week),
        },
        "publication_horizon": {
            "season": int(season),
            "week": int(week),
            "offseason_event": context_offseason_event(),
        },
        "article_type": at,
        "slot": slot,
        "agent_id": agent_id,
        "subject": {
            "kind": ctx["kind"],
            "team_id": ctx["team_id"],
            "game_id": ctx["game_id"],
            "note": ctx["note"],
        },
        "template": {
            "id": family,
            "version": templates.get("version", "v1"),
            "required_sections": required_sections,
        },
        "sections": sections,
        "records": {"events": record_events, "source_conflicts": source_conflicts},
        "injuries": injuries,
        "recent_articles": recent_articles,
        "press": press,
        "quotes": quote_summary,
        "missing": missing,
        "source_conflicts": source_conflicts,
        "freshness": dict(DEFAULT_FRESHNESS),
    }
    _apply_max_chars(dossier, max_chars)
    if max_chars is not None:
        dossier["max_chars"] = int(max_chars)
        dossier.setdefault("omissions", {})
        dossier["omissions"].setdefault("reason", "max_chars safety cap")
        dossier["omissions"]["max_chars"] = int(max_chars)
    dossier["dossier_id"] = _dossier_id(dossier)
    from newsroom.tool_loop.evidence_prompt import render_dossier_block
    rendered = render_dossier_block(dossier)
    omitted_rows = sum(int((s.get("omissions") or {}).get("omitted_rows") or 0) for s in sections)
    dossier["stats"] = {
        "sections": len(sections),
        "chars": len(rendered),
        "estimated_tokens": max(1, round(len(rendered) / 4)) if rendered else 0,
        "tool_calls": calls_total,
        "cache_hits": cache_hits_total,
        "compile_ms": round((time.perf_counter() - started) * 1000, 2),
        "omitted_rows": omitted_rows,
    }
    return dossier


def dossier_preflight(dossier: dict, *, templates: dict | None = None) -> dict:
    """Offline preflight checks for an experiment cell.

    Blocks on any `error` section, any required section that is missing/absent when not
    explicitly missing-allowed, and any unknown/absent template tool. `source_conflict`
    sections are allowed and carried; they are never silently resolved.
    """
    templates = templates or load_dossier_templates()
    blocks: list[str] = []
    warnings: list[str] = []
    family = (dossier.get("template") or {}).get("id")
    template = (templates.get("families") or {}).get(family) or {}
    by_id = {s.get("id"): s for s in dossier.get("sections") or []}
    required_ids = set(template.get("required_sections") or [])
    for section in dossier.get("sections") or []:
        if section.get("status") == "error":
            if section.get("id") in required_ids or section.get("id") not in by_id:
                blocks.append(f"required section {section.get('id')} error: {section.get('detail')}")
            else:
                warnings.append(f"optional section {section.get('id')} error: {section.get('detail')}")
    missing_allowed = set(template.get("section_missing_allowed") or [])
    for section_id in template.get("required_sections") or []:
        section = by_id.get(section_id)
        if section is None:
            blocks.append(f"required section {section_id} absent")
        elif section.get("status") == "missing" and section_id not in missing_allowed:
            blocks.append(f"required section {section_id} missing: {section.get('detail')}")
        elif section.get("status") == "missing":
            warnings.append(f"required section {section_id} explicitly missing (allowed)")
    for section in dossier.get("sections") or []:
        tool = (section.get("source") or {}).get("tool")
        if tool and tool not in ("get_quotes",) and not _tool_exists(tool):
            blocks.append(f"section {section.get('id')} names unknown tool {tool}")
    for conflict in dossier.get("source_conflicts") or []:
        warnings.append(f"source conflict carried: {conflict.get('section')}: {conflict.get('detail')}")
    return {"ok": not blocks, "blocks": blocks, "warnings": warnings,
            "dossier_id": dossier.get("dossier_id")}
