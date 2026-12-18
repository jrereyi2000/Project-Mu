"""Rebuild planning for Mu-owned mods on a new game build (pure planning, never executes).

Scans ``data/mod_builds/*/recipe.json``, matches a stale/broken Mu-owned mod to its recipe,
and proposes a **new slug** ``..._b<newbuild>`` with a fresh ``Mu_<Name>B<newbuild>.fbmod``
filename so the old ``.fbmod`` is never overwritten. Legacy-file recipes get a vanilla
pre-check step first (``export-legacy`` + ``cmp``): a plain rebuild is only valid when the
vanilla file is unchanged (``MOD_BUILDING.md`` §8). Q4 (JR 2026-12-18): any stale/broken mod
with a readable recipe is planned for a rebuild, including third-party mods; only mods without
a readable recipe go to JR/manual decisions.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
from pathlib import Path

from tools.mod_builder import mod_file_name

BUILD_SUFFIX_RE = re.compile(r"_b\d+$")
VERSION_SUFFIX_RE = re.compile(r"-b\d+$")
TRAILING_BUILD_RE = re.compile(r"[_-]b?\d+$")


def scan_recipes(builds_dir):
    """List every recipe folder under builds_dir with its parsed recipe JSON."""
    root = Path(builds_dir) if builds_dir else None
    out = []
    if not root or not root.is_dir():
        return out
    for folder in sorted(root.iterdir()):
        if not folder.is_dir():
            continue
        rpath = folder / "recipe.json"
        if not rpath.is_file():
            continue
        try:
            raw = json.loads(rpath.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            out.append({"folder": str(folder), "slug": folder.name, "error": str(exc),
                        "recipe_path": str(rpath)})
            continue
        slug = raw.get("slug") or folder.name
        ops = raw.get("ops") or []
        legacy_ops = [o for o in ops if isinstance(o, dict) and o.get("op") == "legacy-replace"]
        fbmod_candidates = [folder / f"{slug}.fbmod", folder / f"{folder.name}.fbmod"]
        fbmod = next((str(p) for p in fbmod_candidates if p.is_file()), None)
        out.append({
            "folder": str(folder),
            "folder_name": folder.name,
            "slug": slug,
            "recipe_path": str(rpath),
            "recipe": raw,
            "title": raw.get("title"),
            "version": raw.get("version"),
            "route": raw.get("route", "harness"),
            "ops": ops,
            "op_kinds": [o.get("op") for o in ops if isinstance(o, dict)],
            "legacy_replace": [dict(o) for o in legacy_ops],
            "mod_file_name": mod_file_name(slug),
            "fbmod_path": fbmod,
            "target_build_suffix": bool(BUILD_SUFFIX_RE.search(slug)),
        })
    return out


def _match_recipe(mod_name, recipes):
    wanted = str(mod_name or "").lower()
    for r in recipes:
        if r.get("error"):
            continue
        if str(r.get("mod_file_name") or "").lower() == wanted:
            return r
    # fallback: a recipe slug or folder is the mod filename stem (case-folded, separators ignored)
    stem = re.sub(r"[^a-z0-9]+", "", wanted.replace(".fbmod", ""))
    for r in recipes:
        if r.get("error"):
            continue
        slug_key = re.sub(r"[^a-z0-9]+", "", str(r.get("slug") or "").lower())
        if slug_key and stem in ("mu" + slug_key, slug_key):
            return r
    return None


def _new_slug(slug, new_build):
    slug = str(slug)
    if BUILD_SUFFIX_RE.search(slug):
        return BUILD_SUFFIX_RE.sub(f"_b{int(new_build)}", slug)
    return f"{slug}_b{int(new_build)}"


def _new_version(version, new_build):
    if not isinstance(version, str) or not version.strip():
        return f"1.0-b{int(new_build)}"
    if VERSION_SUFFIX_RE.search(version):
        return VERSION_SUFFIX_RE.sub(f"-b{int(new_build)}", version)
    return f"{version}-b{int(new_build)}"


def _resolve_recipe_file(recipe, rel):
    path = Path(rel)
    if not path.is_absolute():
        path = Path(recipe["folder"]) / path
    return path


def _sha256_path(path):
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


def _resolve_vanilla_baseline(recipe, op):
    """Resolve the unmodified prior vanilla export for one legacy-replace op.

    Explicit baseline evidence (op/recipe vanilla file or sha256) wins; otherwise a sibling
    ``*_vanilla*`` export in the old recipe folder's work directory is used. The edited payload
    (op.file) is never a baseline.
    """
    raw_recipe = recipe.get("recipe") or {}
    baselines = (raw_recipe.get("vanilla_baselines") or raw_recipe.get("legacy_baselines")
                 or recipe.get("vanilla_baselines") or {})
    entry = baselines.get(op.get("path")) if isinstance(baselines, dict) else None
    explicit = None
    expected_sha = None
    if isinstance(entry, dict):
        explicit = entry.get("file") or entry.get("path") or entry.get("vanilla_file")
        expected_sha = entry.get("sha256") or entry.get("vanilla_sha256")
    elif isinstance(entry, str):
        explicit = entry
    explicit = (op.get("vanilla_file") or op.get("vanilla") or op.get("baseline_file")
                or op.get("baseline_path") or explicit)
    expected_sha = (op.get("vanilla_sha256") or op.get("baseline_sha256") or expected_sha)
    work_rel = op.get("file")
    edited_path = _resolve_recipe_file(recipe, work_rel) if work_rel else None
    candidate = None
    if explicit:
        candidate = _resolve_recipe_file(recipe, explicit)
    elif edited_path is not None:
        parent = edited_path.parent
        suffix = edited_path.suffix
        stem = edited_path.stem
        legacy_stem = Path(str(op.get("path") or "")).stem
        base = stem.split("_")[0] if "_" in stem else stem
        names = []
        for prefix in (stem, base, legacy_stem):
            if prefix:
                names.append(f"{prefix}_vanilla{suffix}")
        for name in names:
            p = parent / name
            if p.is_file():
                candidate = p
                break
        if candidate is None and parent.is_dir():
            globbed = sorted(p for p in parent.glob("*_vanilla*")
                             if p.is_file() and (p.name.startswith(base) or
                                                 (legacy_stem and p.name.startswith(legacy_stem))))
            if len(globbed) == 1:
                candidate = globbed[0]
    if candidate is None:
        return None, "vanilla baseline not found in the old recipe folder", None
    candidate = candidate.resolve()
    if not candidate.is_file():
        return None, f"vanilla baseline missing: {candidate}", None
    if edited_path is not None and candidate == edited_path.resolve():
        return None, f"vanilla baseline resolves to the edited payload: {edited_path}", None
    edited_sha = _sha256_path(edited_path) if edited_path is not None else None
    vanilla_sha = _sha256_path(candidate)
    if edited_sha and vanilla_sha and edited_sha == vanilla_sha:
        return None, (f"vanilla baseline bytes equal the edited payload ({edited_path}); "
                      "the prior unmodified vanilla export is required"), None
    if expected_sha and str(expected_sha).strip().lower() != str(vanilla_sha).lower():
        return None, (f"vanilla baseline changed (sha256 {vanilla_sha} != expected "
                      f"{str(expected_sha).strip().lower()})"), None
    return candidate, None, vanilla_sha


def plan_recipe_rebuild(recipe, new_build, builds_dir=None):
    """The concrete plan for one recipe under a new build (no filesystem writes)."""
    new_build = int(new_build)
    old_slug = recipe["slug"]
    new_slug = _new_slug(old_slug, new_build)
    new_mod = mod_file_name(new_slug)
    already_target = new_slug == old_slug
    root = Path(builds_dir) if builds_dir else Path(recipe["folder"]).parent
    new_dir = root / new_slug
    new_fbmod = new_dir / f"{new_slug}.fbmod"
    proposal = copy.deepcopy(recipe.get("recipe") or {})
    proposal["slug"] = new_slug
    proposal["version"] = _new_version(recipe.get("version"), new_build)
    rel_old = None
    try:
        rel_old = os.path.relpath(recipe["folder"], root)
    except (ValueError, TypeError):
        pass
    steps = []
    legacy = recipe.get("legacy_replace") or []
    baseline_errors = []
    if legacy:
        steps.append({
            "kind": "vanilla_precheck",
            "detail": ("export the vanilla legacy file on the new build and cmp it against the "
                       "previous unmodified vanilla export (never the recipe's edited work file); "
                       "if identical, the plain rebuild is safe. If it differs, stop and re-author "
                       "the edit against the new vanilla file."),
        })
        resolved_legacy = []
        used_vanillas = []
        for op in legacy:
            legacy_path = op.get("path")
            vanilla_path, error, vanilla_sha = _resolve_vanilla_baseline(recipe, op)
            if not error and vanilla_path is not None:
                key = str(vanilla_path.resolve())
                try:
                    st_v = vanilla_path.stat()
                    ident = (st_v.st_dev, st_v.st_ino)
                except OSError:
                    ident = None
                prior_path = None
                claimed = False
                for seen_key, seen_ident, seen_legacy in used_vanillas:
                    if seen_key == key or (ident is not None and seen_ident is not None
                                           and seen_ident == ident):
                        claimed = True
                        prior_path = seen_legacy
                        break
                if claimed:
                    # A second same-prefix op must never borrow the first op's vanilla export
                    # (including a hard link or another spelling of the same file): without its
                    # own distinct baseline the rebuild is blocked.
                    owner = repr(prior_path) if prior_path is not None else "an earlier op"
                    error = (f"vanilla baseline {vanilla_path} is already claimed by "
                             f"legacy-replace op {owner}; each op needs its own prior "
                             "unmodified vanilla export")
                    vanilla_path, vanilla_sha = None, None
                else:
                    used_vanillas.append((key, ident, legacy_path))
            resolved_legacy.append((op, vanilla_path, error, vanilla_sha))
        for op, vanilla_path, error, vanilla_sha in resolved_legacy:
            legacy_path = op.get("path")
            work_file = op.get("file")
            if error:
                baseline_errors.append(f"{legacy_path}: {error}")
                steps.append({
                    "kind": "vanilla_precheck_missing",
                    "detail": error,
                    "legacy_path": legacy_path,
                    "edited_file": work_file,
                    "compare": None,
                    "blocked": True,
                })
                continue
            base = os.path.basename(str(work_file or legacy_path or "file"))
            out_path = str(new_dir / "work" / f"check_vanilla_{base}")
            steps.append({
                "kind": "harness_precheck",
                "command": ["MmcHarness", "export-legacy", legacy_path, out_path],
                "compare": ["cmp", str(vanilla_path), out_path],
                "legacy_path": legacy_path,
                "vanilla_file": str(vanilla_path),
                "vanilla_sha256": vanilla_sha,
                "edited_file": work_file,
                "stop_on_mismatch": True,
                "on_mismatch": "stop: vanilla file changed on the new build; re-author the edit",
            })
    blocked_reasons = []
    if already_target:
        blocked_reasons.append("recipe slug already carries this build suffix")
    if new_dir.exists() or new_fbmod.exists():
        blocked_reasons.append(
            "new build folder or .fbmod already exists; inspect/reuse it instead of overwriting")
    if baseline_errors:
        blocked_reasons.append(
            "vanilla precheck baseline unavailable/changed: " + "; ".join(baseline_errors))
    blocked = "; ".join(blocked_reasons) if blocked_reasons else None
    build_commands = []
    if blocked is None:
        build_commands.append(f"python3 -m tools.mod_builder build {new_slug} --route harness")
        build_commands.append(f"python3 -m tools.mod_builder check {new_slug}")
    return {
        "old_slug": old_slug,
        "old_mod": recipe.get("mod_file_name"),
        "old_fbmod": recipe.get("fbmod_path"),
        "old_folder": recipe["folder"],
        "new_slug": new_slug,
        "new_mod": new_mod,
        "new_folder": str(new_dir),
        "new_fbmod": str(new_fbmod),
        "new_version": proposal.get("version"),
        "recipe_path": recipe["recipe_path"],
        "recipe_proposal": proposal,
        "legacy_replace": legacy,
        "steps": steps,
        "commands": build_commands,
        "blocked": blocked,
        "already_target": already_target,
        "new_dir_exists": new_dir.exists(),
        "new_fbmod_exists": new_fbmod.exists(),
        "old_file_untouched": True,
    }


def plan_rebuilds(audit, builds_dir, new_build):
    """Turn an ``audit_packs`` report into a rebuild/decision plan."""
    recipes = scan_recipes(builds_dir)
    mods = (audit or {}).get("mods") or {}
    entries = []
    manual = []
    for mod_name in sorted(mods):
        rec = mods[mod_name]
        verdict = rec.get("verdict")
        if verdict in ("OK", None):
            continue
        mu = bool(rec.get("mu_owned") or str(mod_name).startswith("Mu_"))
        owner = "mu" if mu else "third_party"
        issues = [i.get("code") for i in rec.get("issues") or []]
        # Q4 (JR 2026-12-18): any broken/stale mod with a readable recipe is planned for a
        # rebuild, including third-party mods; only mods without a readable recipe go manual.
        recipe = _match_recipe(mod_name, recipes)
        if recipe is None:
            manual.append({
                "mod": mod_name,
                "owner": owner,
                "verdict": verdict,
                "issues": issues,
                "action": "JR decision" if not mu else "manual",
                "reason": "no readable matching recipe in data/mod_builds",
                "options": (
                    [
                        "replace with a build-%s release from the author" % int(new_build),
                        "disable it in affected packs (needs JR's call)",
                        "leave enabled and test live (not recommended; can crash at apply or boot)",
                    ] if not mu else
                    ["author a recipe or hand-fix", "disable in packs pending JR's call"]
                ),
            })
            continue
        if recipe.get("error"):
            manual.append({
                "mod": mod_name,
                "owner": owner,
                "verdict": verdict,
                "issues": issues,
                "action": "manual",
                "reason": f"recipe unreadable: {recipe['error']}",
                "options": ["fix recipe.json / hand-fix build"],
            })
            continue
        plan = plan_recipe_rebuild(recipe, new_build, builds_dir=builds_dir)
        plan.update(mod=mod_name, verdict=verdict, issues=issues, owner=owner)
        entries.append(plan)
    return {
        "new_build": int(new_build),
        "builds_dir": str(builds_dir),
        "recipes_scanned": len(recipes),
        "rebuilds": entries,
        "manual": manual,
        "summary": {
            "rebuild_builds": len(entries),
            "third_party_rebuilds": sum(1 for e in entries if e.get("owner") == "third_party"),
            "manual_mu": sum(1 for m in manual if m.get("owner") == "mu"),
            "third_party_decisions": sum(1 for m in manual if m.get("owner") == "third_party"),
        },
    }


def plan_rebuilds_for_mods(mod_names, builds_dir, new_build):
    """Plan rebuilds from a simple list of Mu mod filenames (CLI convenience)."""
    recipes = scan_recipes(builds_dir)
    entries, manual = [], []
    for mod_name in mod_names:
        recipe = _match_recipe(mod_name, recipes)
        if recipe is None:
            manual.append({"mod": mod_name, "owner": "mu", "action": "manual",
                           "reason": "no matching recipe in data/mod_builds"})
            continue
        entries.append(plan_recipe_rebuild(recipe, new_build, builds_dir=builds_dir))
    return {"new_build": int(new_build), "builds_dir": str(builds_dir),
            "recipes_scanned": len(recipes), "rebuilds": entries, "manual": manual,
            "summary": {"rebuild_builds": len(entries), "manual_mu": len(manual),
                        "third_party_decisions": 0}}
