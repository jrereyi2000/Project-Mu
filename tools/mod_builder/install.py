"""Install a built mod into the MMC Mod Manager and read a build back (MOD_BUILDER_PLAN §2.6).

`install` copies the .fbmod into the Mod Manager's Mods folder (MMC_MANAGER_DIR/Mods/Madden27) under a
`Mu_` name and writes a pack (`Mu Test` by default): JR's `Mu Base` pack with the new mod enabled at the top
(pack strings run lowest priority first, so it goes last and wins any shared asset). It refuses while
MMCModManager.exe is open, only ever writes files whose name starts with `Mu_`, and copies
manager_config.json to manager_config.backup-<time>-before-<pack>.json first. The pack helpers are
pipeline/mod_packs.py's own.

`--pack "Mu Base"` is allowed only for a VERSIONED build (JR ruling 2026-12-15): the recipe carries a version
that is a JR-frozen ledger version in data/tuning/frozen.json (freezes[].version, frozen_by == "JR") whose
report_path receipt exists in the repo. A Mu Base write returns a `mu_base_notice` string (pack changed, what
was added/replaced, version, receipt) and the CLI prints it; the caller posts it to JR on the board.

`check` parses the built mod with tools/fbmod_inspect.parse_fbmod and compares it with the recipe.
"""
import datetime as dt
import json
import os
import re
import shutil

from pipeline import mod_packs
from tools import fbmod_inspect
from tools.mod_builder import mod_file_name

OUR_PREFIX = "Mu_"
DEFAULT_PACK = "Mu Test"
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
FROZEN_LEDGER = os.path.join(REPO_ROOT, "data", "tuning", "frozen.json")


class InstallError(RuntimeError):
    pass


def mods_dir():
    return os.path.join(os.environ.get("MMC_MANAGER_DIR", mod_packs.DEFAULT_MANAGER_DIR), "Mods", "Madden27")


def target_name(fbmod_path):
    """The file name a build installs as: its own if it is already Mu_..., else Mu_<CamelCase stem>.fbmod."""
    base = os.path.basename(fbmod_path)
    if base.startswith(OUR_PREFIX):
        return base
    return mod_file_name(os.path.splitext(base)[0])


def backup_config(path, pack):
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    tag = re.sub(r"[^A-Za-z0-9]+", "-", pack).strip("-").lower() or "pack"
    stem, ext = os.path.splitext(path)
    dst = f"{stem}.backup-{stamp}-before-{tag}{ext}"
    n = 1
    while os.path.exists(dst):
        n += 1
        dst = f"{stem}.backup-{stamp}-{n}-before-{tag}{ext}"
    shutil.copy2(path, dst)
    return dst


def _load_frozen(frozen_path=None):
    path = frozen_path or FROZEN_LEDGER
    try:
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


def _receipt_exists(report_path):
    """True when report_path is a repo-relative path to an existing file inside the repo."""
    if not isinstance(report_path, str) or not report_path.strip() or os.path.isabs(report_path):
        return False
    full = os.path.abspath(os.path.join(REPO_ROOT, report_path))
    try:
        inside = os.path.commonpath([full, REPO_ROOT]) == REPO_ROOT
    except ValueError:
        inside = False
    return inside and os.path.isfile(full)


def freeze_for_version(version, frozen_path=None):
    """The frozen.json freeze that makes `version` a JR-frozen ledger version with an existing receipt, else None."""
    if not isinstance(version, str) or not version.strip():
        return None
    doc = _load_frozen(frozen_path)
    if doc is None:
        return None
    for freeze in doc.get("freezes") or []:
        if not isinstance(freeze, dict) or freeze.get("version") != version:
            continue
        if freeze.get("frozen_by") != "JR":
            continue
        if not _receipt_exists(freeze.get("report_path")):
            continue
        return freeze
    return None


def versioned_receipt(recipe, frozen_path=None):
    """The freeze record if `recipe` carries a frozen-ledger version, else None (the Mu Base versioned check)."""
    version = getattr(recipe, "version", None) if recipe is not None else None
    return freeze_for_version(version, frozen_path=frozen_path)


def _unversioned_detail(recipe, frozen_path=None):
    if recipe is None:
        return "no recipe supplied"
    version = getattr(recipe, "version", None)
    if not isinstance(version, str) or not version.strip():
        return "the recipe has no version"
    doc = _load_frozen(frozen_path)
    if doc is None:
        return f"cannot read {frozen_path or FROZEN_LEDGER}"
    matches = [f for f in doc.get("freezes") or []
               if isinstance(f, dict) and f.get("version") == version]
    if not matches:
        return f"version {version!r} is not a frozen ledger version"
    freeze = matches[0]
    if freeze.get("frozen_by") != "JR":
        return f"version {version!r} is frozen by {freeze.get('frozen_by')!r}, not JR"
    report = freeze.get("report_path")
    if not _receipt_exists(report):
        return f"version {version!r}'s report_path {report!r} does not exist in the repo"
    return f"version {version!r} is not a JR-frozen version with an existing receipt"


def install(fbmod_path, pack=DEFAULT_PACK, name=None, mods_folder=None, config=None, recipe=None,
            frozen_path=None):
    """Copy the mod in and write `pack` = Mu Base + this mod on top. Returns what it did."""
    if not os.path.isfile(fbmod_path):
        raise InstallError(f"no built mod at {fbmod_path}")
    name = name or target_name(fbmod_path)
    if not name.startswith(OUR_PREFIX) or os.path.basename(name) != name or not name.endswith(".fbmod"):
        raise InstallError(f"refusing to install as {name!r}: our mods are Mu_<Name>.fbmod, and nothing else "
                           "in the Mods folder is ever overwritten")
    mu_base_freeze = None
    if pack == mod_packs.BASE_PACK:
        mu_base_freeze = versioned_receipt(recipe, frozen_path=frozen_path)
        if mu_base_freeze is None:
            raise InstallError(
                f"refusing to write '{mod_packs.BASE_PACK}': unversioned build ({_unversioned_detail(recipe, frozen_path)}). "
                "Mu Base only accepts a VERSIONED change: the recipe must carry a version that is a JR-frozen "
                "ledger version in data/tuning/frozen.json (freezes[].version, frozen_by='JR') with an existing "
                "report_path receipt. Add the version + receipt + JR freeze first.")
    if mod_packs.manager_running():
        raise InstallError("MMCModManager.exe is open; close it first (it saves its own copy of the packs)")
    folder = mods_folder or mods_dir()
    if not os.path.isdir(folder):
        raise InstallError(f"no Mods folder at {folder} (set MMC_MANAGER_DIR)")
    dest = os.path.join(folder, name)
    if os.path.lexists(dest) and (os.path.islink(dest) or not os.path.isfile(dest)):
        raise InstallError(f"{dest} exists and isn't a plain file; not touching it")
    cfg = config or mod_packs.config_path()
    entries = [(n, on) for n, on in mod_packs.base_pack(cfg) if n != name] + [(name, True)]
    backup = backup_config(cfg, pack)
    replaced = os.path.exists(dest)
    if os.path.abspath(fbmod_path) != os.path.abspath(dest):
        shutil.copyfile(fbmod_path, dest)
    mod_packs.write_pack(cfg, pack, entries, select=True)
    notice = None
    if mu_base_freeze is not None:
        notice = (f"NOTICE: pack '{pack}' changed: {'replaced' if replaced else 'added'} {name} "
                  f"(version {mu_base_freeze['version']}, receipt {mu_base_freeze['report_path']}); "
                  "notify JR on the board that Mu Base changed.")
    return {"mod": dest, "replaced": replaced, "pack": pack, "config": cfg, "backup": backup,
            "mods_in_pack": len(entries), "enabled": sum(1 for _, on in entries if on),
            "mu_base_notice": notice}


# ------------------------------------------------------------------------------------------------ check ---
def _expected(recipe):
    out = {}
    for op in recipe.ops:
        if op.asset:
            out[op.asset.lower()] = op.kind
    return out


def check(fbmod_path, recipe):
    """Read the built mod back: every recipe asset present, nothing else (apart from their chunks and the
    legacy collectors), details as in the recipe, every payload FMENC001-encrypted."""
    mod = fbmod_inspect.parse_fbmod(fbmod_path)
    expected = _expected(recipe)
    present, extra, plain = set(), [], []
    for res in mod["resources"]:
        if res["index"] == -1:
            continue
        if res.get("payload_magic") is not None and res["payload_magic"] != fbmod_inspect.ENCRYPTED_MAGIC:
            plain.append(res["name"])
        if res["type"] == "embedded":
            continue
        ud = res.get("user_data") or ""
        if ud.startswith("legacy;Collector"):
            continue
        if ud.startswith("legacy;"):
            key = ud[7:].lower()
        elif res["type"] == "chunk":
            owner = (res.get("owner") or {}).get("name", "").lower()
            if owner not in expected:      # a chunk belongs only when its owner is a recipe asset
                extra.append(res["name"])
            continue
        else:
            key = res["name"].lower()
        if key in expected:
            present.add(key)
        else:
            extra.append(ud[7:] if ud.startswith("legacy;") else res["name"])
    missing = sorted(a for a in expected if a not in present)
    details = {}
    for key in ("title", "author", "version", "category"):
        want, got = getattr(recipe, key), mod.get(key)
        if key == "category" and not want:
            continue
        if want != got:
            details[key] = {"recipe": want, "mod": got}
    result = {
        "fbmod": os.path.abspath(fbmod_path),
        "title": mod.get("title"), "author": mod.get("author"), "version": mod.get("version"),
        "game_version": mod.get("game_version"),
        "resources": len(mod["resources"]),
        "missing": missing, "extra": sorted(set(extra)), "details_mismatch": details,
        "unencrypted": sorted(set(plain)),
    }
    result["ok"] = not (missing or extra or details or plain)
    return result
