"""Rebuild planning for Mu-owned mods on a new game build (pure planning, never executes).

Scans ``data/mod_builds/*/recipe.json``, matches a stale/broken Mu-owned mod to its recipe,
and proposes a **new slug** ``..._b<newbuild>`` with a fresh ``Mu_<Name>B<newbuild>.fbmod``
filename so the old ``.fbmod`` is never overwritten. Legacy-file recipes get a vanilla
pre-check step first (``export-legacy`` + ``cmp``): a plain rebuild is only valid when the
vanilla file is unchanged (``MOD_BUILDING.md`` §8). Third-party mods are never planned for
automatic rebuild; they are listed for JR's call.
"""
from __future__ import annotations

import copy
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
            "legacy_replace": [{"path": o.get("path"), "file": o.get("file")} for o in legacy_ops],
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
    if legacy:
        steps.append({
            "kind": "vanilla_precheck",
            "detail": ("export the vanilla legacy file on the new build and cmp it against the recipe's "
                       "work copy; if identical, the plain rebuild is safe. If it differs, stop and "
                       "re-author the edit against the new vanilla file."),
        })
        for op in legacy:
            legacy_path = op.get("path")
            work_file = op.get("file")
            base = os.path.basename(str(work_file or legacy_path or "file"))
            out_path = str(new_dir / "work" / f"check_vanilla_{base}")
            steps.append({
                "kind": "harness_precheck",
                "command": ["MmcHarness", "export-legacy", legacy_path, out_path],
                "compare": ["cmp", work_file, out_path],
                "legacy_path": legacy_path,
            })
    build_commands = []
    if not already_target and (new_dir.exists() or new_fbmod.exists()):
        blocked = "new build folder or .fbmod already exists; inspect/reuse it instead of overwriting"
    else:
        blocked = None
        build_commands.append(f"python3 -m tools.mod_builder build {new_slug} --route harness")
        build_commands.append(f"python3 -m tools.mod_builder check {new_slug}")
    if already_target:
        blocked = "recipe slug already carries this build suffix"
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
        issues = [i.get("code") for i in rec.get("issues") or []]
        if not mu:
            manual.append({
                "mod": mod_name,
                "owner": "third_party",
                "verdict": verdict,
                "issues": issues,
                "action": "JR decision",
                "options": [
                    "replace with a build-%s release from the author" % int(new_build),
                    "disable it in affected packs (needs JR's call)",
                    "leave enabled and test live (not recommended; can crash at apply or boot)",
                ],
            })
            continue
        recipe = _match_recipe(mod_name, recipes)
        if recipe is None:
            manual.append({
                "mod": mod_name,
                "owner": "mu",
                "verdict": verdict,
                "issues": issues,
                "action": "manual",
                "reason": "no matching recipe in data/mod_builds",
                "options": ["author a recipe or hand-fix", "disable in packs pending JR's call"],
            })
            continue
        if recipe.get("error"):
            manual.append({
                "mod": mod_name,
                "owner": "mu",
                "verdict": verdict,
                "issues": issues,
                "action": "manual",
                "reason": f"recipe unreadable: {recipe['error']}",
                "options": ["fix recipe.json / hand-fix build"],
            })
            continue
        plan = plan_recipe_rebuild(recipe, new_build, builds_dir=builds_dir)
        plan.update(mod=mod_name, verdict=verdict, issues=issues)
        entries.append(plan)
    return {
        "new_build": int(new_build),
        "builds_dir": str(builds_dir),
        "recipes_scanned": len(recipes),
        "rebuilds": entries,
        "manual": manual,
        "summary": {
            "rebuild_builds": len(entries),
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
