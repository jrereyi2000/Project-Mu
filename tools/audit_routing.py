"""Offline classifier: changed paths -> Project Mu commit type -> D56 auditor class.

Reads `tools/audit_routing_rules.json` (or `--rules PATH`), maps every changed path to its
first matching repo-surface rule, and reports the D56 tiered audit route:

    GLM-5.3 (glm53)      small self-contained config/wiring/docs/status or additive migration
                         candidates whose blast radius a named golden-path check already covers
    MiniMax M4 (minimax) Mu Network and UI / front-end / layout specialist (max reasoning)
    Kimi K3.1 Pro (kimi) default complex-work primary auditor (engines, newsroom, pipeline,
                         database, PC/Madden harness, model routing, policy, tools, unknown)
    elite                escalation only (repo-wide/refactor, --escalate); never the default

The classifier is offline and read-only: stdlib only, no network, no database, no PC/Madden
access, no paid API or live model call. `--commit` and `--diff` only read `git diff-tree` /
`git diff --name-only`. Unknown, mixed, high-risk, large, scope-uncertain or evidence-missing
cases fail closed to Kimi K3.1 Pro complex.

    python3 -m tools.audit_routing --paths Mu_Network/src/App.tsx
    python3 -m tools.audit_routing --paths newsroom/fact_gate.py --json
    python3 -m tools.audit_routing --diff origin/main..HEAD --json
    python3 -m tools.audit_routing --commit 5bcb11c0 --json
    python3 -m tools.audit_routing --paths db/migrations/2027_03_13_x.sql --additive-migration

Exit codes: 0 routed; 2 usage, rules-file or git error.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parent
DEFAULT_RULES = TOOL_DIR / "audit_routing_rules.json"
RULES_SCHEMA = "audit-routing-rules/v1"
RESULT_SCHEMA = "audit-routing/v1"

# Auditor class -> exact model ids, rechecker and rechecker mode (D56, OPEN_DECISIONS.md).
MODEL_BY_CLASS = {
    "glm53": {
        "initial_auditor": "glm-5.3",
        "auditor_class": "glm53",
        "rechecker": "glm-5.3",
        "rechecker_class": "glm53",
        "rechecker_mode": "GLM-5.3 rechecks its own findings after builder fixes; "
                          "escalate to Kimi K3.1 Pro if the scope grew",
    },
    "minimax": {
        "initial_auditor": "minimax-m4",
        "auditor_class": "minimax",
        "rechecker": "qwen4-max",
        "rechecker_class": "qwen",
        "rechecker_mode": "Qwen4 Max strict-scope recheck: changed commit diff + original "
                          "finding list + relevant tests; fresh DeepSeek builder on any "
                          "remaining issue or missed logic/data bug",
    },
    "kimi": {
        "initial_auditor": "kimi-k3.1-pro",
        "auditor_class": "kimi",
        "rechecker": "qwen4-max",
        "rechecker_class": "qwen",
        "rechecker_mode": "Qwen4 Max strict-scope recheck: changed commit diff + original "
                          "finding list + relevant tests; fresh DeepSeek builder on any "
                          "remaining issue or missed logic/data bug",
    },
    "elite": {
        "initial_auditor": "elite (claude-opus-5-5 / codex / gemini-helium / "
                           "gemini-4-neon / gemini-4-argon)",
        "auditor_class": "elite",
        "rechecker": "elite (claude-opus-5-5 / codex / gemini-helium / "
                     "gemini-4-neon / gemini-4-argon)",
        "rechecker_class": "elite",
        "rechecker_mode": "elite re-audit/recheck as routed (Opus 5.5, Codex, Helium "
                          "(hydrogen route), Neon or Argon); same CLOSED/PARTIAL/OPEN evidence standard",
    },
}
CLASS_RANK = {"glm53": 10, "minimax": 25, "kimi": 40, "elite": 100}
HIGH_RISK_FLAG_REASONS = {
    "scope_uncertain": "scope uncertain: fail closed to Kimi K3.1 Pro complex (--scope-uncertain)",
    "behavior_policy": "behavior-policy judgment: never GLM-5.3, route Kimi K3.1 Pro complex (--behavior-policy)",
    "tuning_judgment": "tuning logic/constants/realism judgment: never GLM-5.3, route Kimi K3.1 Pro complex (--tuning-judgment)",
    "performance": "performance judgment is never GLM-5.3: route Kimi K3.1 Pro complex (--performance)",
    "concurrency": "concurrency judgment is never GLM-5.3: route Kimi K3.1 Pro complex (--concurrency)",
    "security": "security judgment is never GLM-5.3: route Kimi K3.1 Pro complex (--security)",
    "high_risk": "high-risk change: fail closed to Kimi K3.1 Pro complex (--high-risk)",
}


class RoutingError(Exception):
    """A usage/rules/git problem; the CLI exits 2 with one line."""


def normalize_path(path):
    """POSIX-style repo-relative path for rule matching."""
    p = str(path).replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p


def glob_to_regex(pattern):
    """Compile one rule pattern: `**` crosses `/`, `*`/`?` stay inside one segment."""
    out = ["^"]
    i = 0
    while i < len(pattern):
        if pattern[i:i + 3] == "**/":
            out.append("(?:.*/)?")
            i += 3
        elif pattern[i:i + 2] == "**":
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    out.append("$")
    return re.compile("".join(out))


def _nonempty_str(value):
    return isinstance(value, str) and bool(value.strip())


def _positive_int(value):
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _validate_entry(entry, where):
    if not isinstance(entry, dict):
        raise RoutingError("%s must be an object" % where)
    auditor = entry.get("auditor")
    if auditor not in MODEL_BY_CLASS:
        raise RoutingError("%s has unknown auditor %r" % (where, auditor))
    if not _nonempty_str(entry.get("type")):
        raise RoutingError("%s has no commit type" % where)
    return entry


def _validate_evidence(entry, where):
    evidence = entry.get("evidence")
    if not isinstance(evidence, list) or not evidence:
        raise RoutingError("%s has no evidence" % where)
    for item in evidence:
        if not _nonempty_str(item):
            raise RoutingError("%s has an invalid evidence entry %r" % (where, item))


def _validate_rules(rules, label="rules"):
    if not isinstance(rules, dict) or rules.get("schema") != RULES_SCHEMA:
        raise RoutingError("%s schema must be %s" % (label, RULES_SCHEMA))
    surfaces = rules.get("surfaces")
    if not isinstance(surfaces, list) or not surfaces:
        raise RoutingError("%s has no surfaces" % label)
    seen = set()
    for idx, surface in enumerate(surfaces):
        where = "surface[%d]" % idx
        _validate_entry(surface, where)
        if surface["type"] in seen:
            raise RoutingError("duplicate surface type %r" % surface["type"])
        seen.add(surface["type"])
        patterns = surface.get("patterns")
        if not isinstance(patterns, list) or not patterns:
            raise RoutingError("surface %r has no patterns" % surface["type"])
        for pat in patterns:
            if not _nonempty_str(pat):
                raise RoutingError(
                    "surface %r has an invalid pattern %r" % (surface["type"], pat)
                )
        _validate_evidence(surface, where)
    mig = rules.get("migration_additive")
    if mig is not None:
        _validate_entry(mig, "migration_additive")
        _validate_evidence(mig, "migration_additive")
    large = rules.get("large_change")
    if large is not None:
        if not isinstance(large, dict):
            raise RoutingError("%s large_change must be an object" % label)
        for key in ("max_paths", "max_surfaces"):
            if not _positive_int(large.get(key)):
                raise RoutingError(
                    "%s large_change.%s must be a positive integer" % (label, key)
                )
    return rules


def load_rules(path=None):
    p = Path(path) if path else DEFAULT_RULES
    try:
        text = p.read_text(encoding="utf-8")
    except OSError as exc:
        raise RoutingError("cannot read rules file %s: %s" % (p, exc))
    try:
        rules = json.loads(text)
    except ValueError as exc:
        raise RoutingError("rules file %s is not valid JSON: %s" % (p, exc))
    return _validate_rules(rules, "rules file %s" % p)


def _prepare(rules):
    surfaces = []
    for idx, surface in enumerate(rules["surfaces"]):
        compiled = [(pat, glob_to_regex(pat)) for pat in surface["patterns"]]
        surfaces.append({
            "entry": surface,
            "index": idx,
            "compiled": compiled,
            "order": idx,
        })
    mig = None
    if rules.get("migration_additive") is not None:
        mig_entry = dict(rules["migration_additive"])
        mig = {"entry": mig_entry, "index": len(surfaces) + 1, "compiled": [],
               "order": len(surfaces) + 1}
    return surfaces, mig


def _match_path(path, surfaces):
    for item in surfaces:
        for pat, rx in item["compiled"]:
            if rx.match(path):
                return item["entry"], pat, item["order"]
    return None


def _source_info(paths, source):
    info = {"source": source.get("source", "paths"), "path_count": len(paths), "paths": paths}
    for key in ("repo", "commit", "diff"):
        if source.get(key) is not None:
            info[key] = source[key]
    return info


def classify_paths(
    paths,
    *,
    rules=None,
    rules_path=None,
    golden_path_evidence=None,
    additive_migration=False,
    ui_scope=False,
    refactor=False,
    escalate=False,
    require_evidence=False,
    scope_uncertain=False,
    behavior_policy=False,
    tuning_judgment=False,
    performance=False,
    concurrency=False,
    security=False,
    high_risk=False,
    source=None,
):
    """Classify changed paths and return the audit-routing result dict."""
    if rules is None:
        rules = load_rules(rules_path)
    else:
        _validate_rules(rules)
    rules = dict(rules)
    surfaces, migration_additive = _prepare(rules)
    entries_by_type = {item["entry"]["type"]: item["entry"] for item in surfaces}
    order_by_type = {item["entry"]["type"]: item["order"] for item in surfaces}

    evidence = [str(e).strip() for e in (golden_path_evidence or []) if str(e).strip()]
    evidence_supplied = bool(evidence)
    norm_paths = [normalize_path(p) for p in (paths or [])]
    if not norm_paths:
        raise RoutingError("no changed paths supplied")

    groups = {}
    unknown_paths = []

    def add(type_name, entry, path, pattern, order):
        group = groups.get(type_name)
        if group is None:
            group = {
                "entry": entry,
                "type": type_name,
                "paths": [],
                "patterns": [],
                "order": order,
            }
            groups[type_name] = group
        group["paths"].append(path)
        if pattern not in group["patterns"]:
            group["patterns"].append(pattern)

    for p in norm_paths:
        matched = _match_path(p, surfaces)
        if matched is None:
            unknown_paths.append(p)
            continue
        entry, pattern, order = matched
        type_name = entry["type"]
        if ui_scope and type_name == "api_backend" and "ui_frontend" in entries_by_type:
            entry = entries_by_type["ui_frontend"]
            type_name = entry["type"]
            order = order_by_type[type_name]
            pattern = "%s (--ui-scope -> ui_frontend)" % pattern
        if (additive_migration and type_name == "database_migration" and migration_additive is not None
                and p.lower().endswith(".sql")):
            entry = migration_additive["entry"]
            type_name = entry["type"]
            order = migration_additive["order"]
            pattern = "%s (--additive-migration)" % pattern
        add(type_name, entry, p, pattern, order)

    if unknown_paths:
        unknown_entry = {
            "type": "unknown",
            "auditor": "kimi",
            "description": "Path not mapped in tools/audit_routing_rules.json; fail closed to Kimi K3.1 Pro complex.",
            "evidence": [
                "none — an unknown path does not qualify for a lower tier; route Kimi K3.1 Pro and add a surface rule if recurring"
            ],
            "_order": 999,
        }
        group = {
            "entry": unknown_entry,
            "type": "unknown",
            "paths": list(unknown_paths),
            "patterns": ["no matching rule"],
            "order": 999,
        }
        groups["unknown"] = group

    records = []
    for type_name, group in groups.items():
        entry = group["entry"]
        cls = entry["auditor"]
        model = MODEL_BY_CLASS[cls]
        records.append({
            "type": type_name,
            "description": entry.get("description", ""),
            "auditor": model["initial_auditor"],
            "auditor_class": cls,
            "rechecker": model["rechecker"],
            "rechecker_class": model["rechecker_class"],
            "paths": group["paths"],
            "matched_patterns": group["patterns"],
            "evidence": list(entry.get("evidence", [])),
            "_rank": CLASS_RANK[cls],
            "_order": group["order"],
        })
    records.sort(key=lambda r: (-r["_rank"], r["_order"], r["type"]))
    primary = records[0]

    reasons = []
    for record in records:
        if record["type"] == "unknown":
            reasons.append(
                "unknown path(s) fail closed to Kimi K3.1 Pro complex: %s"
                % ", ".join(record["paths"])
            )
        else:
            reasons.append(
                "%s: %d path(s) -> %s (%s) via %s"
                % (
                    record["type"],
                    len(record["paths"]),
                    record["auditor"],
                    record["auditor_class"],
                    ", ".join(record["matched_patterns"]),
                )
            )

    warnings = []
    fail_reasons = []
    escalation_triggers = []
    forced_kimi_reasons = []

    if additive_migration and "database_additive_migration" in groups:
        reasons.append(
            "strictly additive migration confirmed (--additive-migration): "
            "database_additive_migration is GLM-5.3 eligible with db.migrate status + init_db parity evidence"
        )
    if ui_scope and any("--ui-scope" in p for r in records for p in r["matched_patterns"]):
        reasons.append("UI-only API payload scope declared (--ui-scope): server API paths routed with MiniMax M4")

    # Mixed surfaces: ignore docs_status as a companion (a spec/doc update travels with code).
    substantive = [r for r in records if r["type"] != "docs_status"]
    substantive_types = [r["type"] for r in substantive]
    substantive_classes = {r["auditor_class"] for r in substantive}
    mixed = len(substantive_types) > 1
    if mixed:
        if len(substantive_classes) > 1:
            fail_reasons.append(
                "mixed surfaces (%s) fail closed to the highest-risk class (%s)"
                % (", ".join(substantive_types), primary["auditor_class"])
            )
            reasons.append(
                "mixed surfaces: %s -> fail closed to %s"
                % (", ".join(substantive_types), primary["auditor"])
            )
        elif primary["auditor_class"] == "glm53":
            msg = (
                "mixed substantive GLM-5.3 types (%s) are not a small isolated task: "
                "fail closed to Kimi K3.1 Pro complex"
                % ", ".join(substantive_types)
            )
            fail_reasons.append(msg)
            reasons.append(msg)
            forced_kimi_reasons.append(msg)
        else:
            reasons.append(
                "mixed commit types %s share the same tier (%s)"
                % (", ".join(substantive_types), primary["auditor_class"])
            )

    if unknown_paths and not any("unknown" in r for r in fail_reasons):
        fail_reasons.append("unknown path(s) present: fail closed to Kimi K3.1 Pro complex")

    # Explicit high-risk flags: never GLM/MiniMax; force at least Kimi.
    flag_values = {
        "scope_uncertain": scope_uncertain,
        "behavior_policy": behavior_policy,
        "tuning_judgment": tuning_judgment,
        "performance": performance,
        "concurrency": concurrency,
        "security": security,
        "high_risk": high_risk,
    }
    for key, value in flag_values.items():
        if value:
            msg = HIGH_RISK_FLAG_REASONS[key]
            forced_kimi_reasons.append(msg)
            reasons.append(msg)
            fail_reasons.append(msg)

    if "tools_utility" in groups:
        msg = "standalone tools/** utility is not on the simple config/wiring allowlist: fail closed to Kimi K3.1 Pro"
        reasons.append(msg)
        fail_reasons.append(msg)

    # Large change: fail closed to Kimi complex; flag as an elite-escalation candidate.
    # Count every matched path (docs_status, config_wiring_simple and additive migrations
    # included): D56 restricts GLM-5.3 to small, self-contained tasks.
    large = rules.get("large_change") or {}
    max_paths = int(large.get("max_paths", 20))
    max_surfaces = int(large.get("max_surfaces", 5))
    substantial_paths = []
    for record in records:
        substantial_paths.extend(record["paths"])
    roots = sorted({p.split("/", 1)[0] if "/" in p else p for p in substantial_paths})
    large_change = (
        len(substantial_paths) >= max_paths or len(roots) >= max_surfaces
    )
    if large_change:
        trigger = (
            "large change: %d changed path(s) across %d top-level surface(s) "
            "(threshold %d paths / %d surfaces) — Kimi default; escalate to elite if "
            "repo-wide review/refactor or repeated rounds"
            % (len(substantial_paths), len(roots), max_paths, max_surfaces)
        )
        escalation_triggers.append(trigger)
        reasons.append(trigger)
        fail_reasons.append(
            "large change fails closed to Kimi K3.1 Pro complex (or elite escalation if repo-wide)"
        )
        forced_kimi_reasons.append("large change: at least Kimi K3.1 Pro complex required")
        warnings.append(
            "large change threshold met; if this is a large-scale repo review/refactor, "
            "use --refactor/--repo-wide or escalate to the elite tier"
        )

    # Explicit escalation triggers.
    forced_elite_reason = None
    elite_recommended = False
    if refactor:
        forced_elite_reason = "large-scale repo review or refactor (--refactor/--repo-wide)"
        elite_recommended = True
        escalation_triggers.append(forced_elite_reason)
        reasons.append("escalate to elite tier: " + forced_elite_reason)
    if escalate:
        reason = ("escalation trigger declared (--escalate: Qwen-found Kimi miss / "
                  "repeated failed primary recheck loops)")
        elite_recommended = True
        escalation_triggers.append(reason)
        reasons.append("escalate to elite tier: " + reason)
        if forced_elite_reason is None:
            forced_elite_reason = reason

    escalation_flag = bool(escalation_triggers)

    # Final auditor: primary type's class, then fail-closed overrides.
    final_class = primary["auditor_class"]
    if forced_kimi_reasons and CLASS_RANK[final_class] < CLASS_RANK["kimi"]:
        final_class = "kimi"
        reasons.append("fail-closed override: routed to Kimi K3.1 Pro complex")
    if forced_elite_reason:
        final_class = "elite"
    # D56 (M-6088): a GLM-5.3 candidate with no named golden-path evidence fails closed
    # to Kimi by default. --require-evidence stays a backward-compatible no-op.
    if final_class == "glm53" and not evidence_supplied:
        msg = ("GLM-5.3 requires a named golden-path test/fixture/smoke + expected result; "
               "none supplied: fail closed to Kimi K3.1 Pro complex")
        final_class = "kimi"
        fail_reasons.append(msg)
        reasons.append(msg)
        forced_kimi_reasons.append(msg)

    model = MODEL_BY_CLASS[final_class]

    # Specialists: a mixed UI+Kimi/elite commit carries MiniMax M4 alongside the primary auditor.
    specialists = []
    ui_paths = []
    for record in records:
        if record["auditor_class"] == "minimax":
            ui_paths.extend(record["paths"])
    if ui_paths and final_class != "minimax":
        mm = MODEL_BY_CLASS["minimax"]
        specialists.append({
            "auditor": mm["initial_auditor"],
            "auditor_class": mm["auditor_class"],
            "role": "UI/front-end/layout specialist (max reasoning)",
            "paths": ui_paths,
        })

    evidence_required = []
    for record in records:
        for item in record["evidence"]:
            if item not in evidence_required:
                evidence_required.append(item)

    if final_class == "glm53":
        evidence_status = (
            "supplied" if evidence_supplied else
            "missing: builder must name an existing golden-path test/fixture/smoke + expected "
            "result in the HANDOFF; if none exists, fail closed to Kimi K3.1 Pro"
        )
    else:
        evidence_status = (
            "supplied" if evidence_supplied else
            "builder must name the golden-path test/fixture/smoke + expected result in the HANDOFF"
        )

    commit_types = []
    for record in records:
        commit_types.append({
            "type": record["type"],
            "description": record["description"],
            "auditor": record["auditor"],
            "auditor_class": record["auditor_class"],
            "rechecker": record["rechecker"],
            "rechecker_class": record["rechecker_class"],
            "paths": record["paths"],
            "matched_patterns": record["matched_patterns"],
        })
    matched_rules = [
        {
            "type": record["type"],
            "patterns": record["matched_patterns"],
            "paths": record["paths"],
            "auditor": record["auditor"],
            "auditor_class": record["auditor_class"],
        }
        for record in records
    ]

    source = source or {"source": "paths"}
    result = {
        "schema": RESULT_SCHEMA,
        "inputs": _source_info(norm_paths, source),
        "commit_types": commit_types,
        "primary_type": primary["type"],
        "primary_description": primary["description"],
        "initial_auditor": model["initial_auditor"],
        "initial_auditor_class": model["auditor_class"],
        "rechecker": model["rechecker"],
        "rechecker_class": model["rechecker_class"],
        "rechecker_mode": model["rechecker_mode"],
        "specialists": specialists,
        "escalation_flag": escalation_flag,
        "escalation_triggers": escalation_triggers,
        "elite_recommended": elite_recommended,
        "golden_path_evidence_required": evidence_required,
        "builder_golden_path_evidence": evidence,
        "golden_path_evidence_supplied": evidence_supplied,
        "evidence_status": evidence_status,
        "fail_closed": bool(fail_reasons),
        "fail_closed_reason": "; ".join(fail_reasons) if fail_reasons else None,
        "reasons": reasons,
        "matched_rules": matched_rules,
        "warnings": warnings,
        "overrides": {
            "additive_migration": bool(additive_migration),
            "ui_scope": bool(ui_scope),
            "refactor": bool(refactor),
            "escalate": bool(escalate),
            "require_evidence": bool(require_evidence),
            "high_risk_flags": sorted(k for k, v in flag_values.items() if v),
        },
    }
    return result


def render_text(result):
    """Concise human-readable version of the JSON result."""
    lines = []
    lines.append(
        "Audit routing: %s -> %s (%s) | rechecker: %s (%s) | escalation: %s | fail-closed: %s"
        % (
            result["primary_type"],
            result["initial_auditor"],
            result["initial_auditor_class"],
            result["rechecker"],
            result["rechecker_class"],
            "yes" if result["escalation_flag"] else "no",
            "yes" if result["fail_closed"] else "no",
        )
    )
    path_map = {}
    for rule in result["matched_rules"]:
        for path in rule["paths"]:
            path_map[path] = rule
    lines.append("Paths (%d):" % len(result["inputs"]["paths"]))
    for path in result["inputs"]["paths"]:
        rule = path_map.get(path)
        if rule is None:
            lines.append("  %s -> unknown" % path)
        else:
            lines.append(
                "  %s -> %s [%s]"
                % (path, rule["type"], ", ".join(rule["patterns"]))
            )
    lines.append(
        "Types: " + ", ".join(
            "%s -> %s" % (t["type"], t["auditor"]) for t in result["commit_types"]
        )
    )
    if result["specialists"]:
        lines.append(
            "Specialists: " + "; ".join(
                "%s for %s" % (s["auditor"], s["role"]) for s in result["specialists"]
            )
        )
    if result["escalation_triggers"]:
        lines.append("Escalation triggers: " + "; ".join(result["escalation_triggers"]))
    if result["fail_closed_reason"]:
        lines.append("Fail closed: " + result["fail_closed_reason"])
    lines.append("Golden-path evidence required:")
    for item in result["golden_path_evidence_required"]:
        lines.append("  - " + item)
    if result["builder_golden_path_evidence"]:
        lines.append("Builder-supplied golden-path evidence:")
        for item in result["builder_golden_path_evidence"]:
            lines.append("  - " + item)
    lines.append("Evidence status: " + result["evidence_status"])
    if result["warnings"]:
        lines.append("Warnings:")
        for item in result["warnings"]:
            lines.append("  - " + item)
    lines.append("Reasons:")
    for item in result["reasons"]:
        lines.append("  - " + item)
    return "\n".join(lines)


def _git_output(repo, args):
    """Run one read-only git subcommand and return stdout, or raise RoutingError."""
    cmd = ["git", "-C", repo] + list(args)
    try:
        proc = subprocess.run(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=False
        )
    except OSError as exc:
        raise RoutingError("cannot run git: %s" % exc)
    if proc.returncode != 0:
        raise RoutingError(
            "git %s failed: %s"
            % (" ".join(args), proc.stderr.strip() or "exit %d" % proc.returncode)
        )
    return proc.stdout


def _resolve_commit(repo, rev, *, what):
    """Reject option-like/invalid revisions and resolve rev to one commit sha."""
    if not isinstance(rev, str) or not rev.strip() or rev.strip().startswith("-"):
        raise RoutingError("invalid %s revision %r" % (what, rev))
    rev = rev.strip()
    if ".." in rev:
        raise RoutingError("invalid %s revision %r" % (what, rev))
    sha = _git_output(repo, ["rev-parse", "--verify", "%s^{commit}" % rev]).strip()
    if not sha:
        raise RoutingError("cannot resolve %s revision %r" % (what, rev))
    return sha


def git_changed_paths(repo, *, commit=None, diff=None):
    """Read-only path list from `git diff-tree` (commit) or `git diff --name-only` (range).

    Merge commits are diffed against their first parent (`git rev-list --parents`).
    Rename detection is disabled (`--no-renames`) so a cross-surface rename reports
    both the old and the new path, matching `--commit` and `--diff`.
    """
    if commit is not None:
        sha = _resolve_commit(repo, commit, what="--commit")
        parents = _git_output(repo, ["rev-list", "--parents", "-n", "1", sha]).split()
        if len(parents) >= 3:
            out = _git_output(
                repo, ["diff", "--no-renames", "--name-only", parents[1], sha]
            )
        else:
            out = _git_output(
                repo,
                ["diff-tree", "--no-renames", "--no-commit-id", "--name-only",
                 "-r", "--root", sha],
            )
    else:
        if not isinstance(diff, str) or not diff.strip() or diff.strip().startswith("-"):
            raise RoutingError("invalid --diff range %r (want A..B)" % diff)
        diff_text = diff.strip()
        parts = diff_text.split("..")
        if (len(parts) != 2 or not parts[0] or not parts[1] or "..." in diff_text
                or parts[0].startswith("-") or parts[1].startswith("-")):
            raise RoutingError("invalid --diff range %r (want A..B)" % diff)
        left = _resolve_commit(repo, parts[0], what="--diff")
        right = _resolve_commit(repo, parts[1], what="--diff")
        out = _git_output(
            repo, ["diff", "--no-renames", "--name-only", "%s..%s" % (left, right)]
        )
    return [line for line in out.splitlines() if line.strip()]


def build_parser():
    parser = argparse.ArgumentParser(
        prog="python3 -m tools.audit_routing",
        description="Offline Project Mu commit-type -> auditor-class routing classifier "
                    "(D56). Unknown/mixed/high-risk/large changes fail closed to Kimi K3.1 Pro.",
    )
    parser.add_argument(
        "--paths", nargs="+", action="append", metavar="PATH",
        help="changed repo-relative paths (repeatable: --paths a b --paths c)",
    )
    parser.add_argument(
        "--commit", metavar="SHA",
        help="read changed paths from git diff-tree --no-renames --name-only -r --root SHA "
             "(merge commits diff their first parent; read-only, rev-parse verified)",
    )
    parser.add_argument(
        "--diff", metavar="A..B",
        help="read changed paths from git diff --no-renames --name-only A..B "
        "(read-only, both endpoints rev-parse verified)",
    )
    parser.add_argument(
        "--repo", default=".", metavar="DIR",
        help="git repository for --commit/--diff (default: current directory)",
    )
    parser.add_argument(
        "--rules", metavar="PATH",
        help="rules JSON (default: tools/audit_routing_rules.json beside this module)",
    )
    parser.add_argument(
        "--golden-path", action="append", default=[], metavar="EVIDENCE",
        help="builder-named golden-path test/fixture/smoke + expected result (repeatable)",
    )
    parser.add_argument(
        "--require-evidence", action="store_true",
        help="backward-compatible no-op: a GLM-5.3 candidate without --golden-path evidence "
             "always fails closed to Kimi K3.1 Pro",
    )
    parser.add_argument(
        "--additive-migration", action="store_true",
        help="caller confirms a db/migrations/** .sql change is strictly additive; allows "
             "GLM-5.3 route for database_additive_migration with db.migrate status + init_db "
             "parity evidence (non-.sql files stay database_migration -> Kimi)",
    )
    parser.add_argument(
        "--ui-scope", action="store_true",
        help="caller confirms server/** change is UI-only payload wiring; route those paths to MiniMax M4",
    )
    parser.add_argument(
        "--refactor", "--repo-wide", dest="refactor", action="store_true",
        help="especially large-scale repo review or refactor: elite-tier escalation",
    )
    parser.add_argument(
        "--escalate", action="store_true",
        help="Qwen-found Kimi miss / repeated failed primary recheck loops: elite-tier escalation",
    )
    parser.add_argument(
        "--scope-uncertain", action="store_true",
        help="scope is uncertain: fail closed to Kimi K3.1 Pro complex",
    )
    parser.add_argument(
        "--behavior-policy", action="store_true",
        help="behavior-policy judgment: never GLM-5.3, route Kimi K3.1 Pro complex",
    )
    parser.add_argument(
        "--tuning-judgment", action="store_true",
        help="tuning logic/constants/realism judgment: never GLM-5.3, route Kimi K3.1 Pro complex",
    )
    parser.add_argument(
        "--performance", action="store_true",
        help="performance judgment: never GLM-5.3, route Kimi K3.1 Pro complex",
    )
    parser.add_argument(
        "--concurrency", action="store_true",
        help="concurrency judgment: never GLM-5.3, route Kimi K3.1 Pro complex",
    )
    parser.add_argument(
        "--security", action="store_true",
        help="security judgment: never GLM-5.3, route Kimi K3.1 Pro complex",
    )
    parser.add_argument(
        "--high-risk", action="store_true",
        help="any other high-risk change: fail closed to Kimi K3.1 Pro complex",
    )
    parser.add_argument(
        "--json", action="store_true",
        help="print the full JSON result instead of concise text",
    )
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    sources = [
        args.paths is not None,
        args.commit is not None,
        args.diff is not None,
    ]
    if sum(sources) == 0:
        parser.error("choose one of --paths, --commit or --diff")
    if sum(sources) > 1:
        parser.error("--paths, --commit and --diff are mutually exclusive")

    try:
        if args.paths is not None:
            raw_paths = [p for group in args.paths for p in group]
            source = {"source": "paths"}
        elif args.commit is not None:
            raw_paths = git_changed_paths(args.repo, commit=args.commit)
            source = {"source": "commit", "repo": args.repo, "commit": args.commit}
        else:
            raw_paths = git_changed_paths(args.repo, diff=args.diff)
            source = {"source": "diff", "repo": args.repo, "diff": args.diff}
        rules = load_rules(args.rules)
        result = classify_paths(
            raw_paths,
            rules=rules,
            golden_path_evidence=args.golden_path,
            additive_migration=args.additive_migration,
            ui_scope=args.ui_scope,
            refactor=args.refactor,
            escalate=args.escalate,
            require_evidence=args.require_evidence,
            scope_uncertain=args.scope_uncertain,
            behavior_policy=args.behavior_policy,
            tuning_judgment=args.tuning_judgment,
            performance=args.performance,
            concurrency=args.concurrency,
            security=args.security,
            high_risk=args.high_risk,
            source=source,
        )
    except RoutingError as exc:
        print("audit_routing: %s" % exc, file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print(render_text(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
