"""Pack-manifest diff, backup, in-place swap plan and rollback.

A rebuilt Mu mod gets a **new filename** (``Mu_<Name>B<build>.fbmod``) so old packs never point at
an overwritten file. The swap replaces the old filename **in place** in each affected pack: same
position, same enabled flag, every other entry untouched. Planning is always a dry run; writing
needs ``apply_swap(..., dry_run=False)`` and refuses if the config changed since the plan.
``manager_config.json`` is backed up beside itself (or in ``backup_dir``) before any write, and a
rollback record restores the exact bytes.
"""
from __future__ import annotations

import copy
import datetime as dt
import hashlib
import json
import os
import shutil
import stat
from pathlib import Path

from tools.mod_update_watch import compat

GAME_PROFILE = compat.GAME_PROFILE


class SwapError(RuntimeError):
    """A swap or rollback was refused or could not be completed."""


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_path(path):
    return sha256_bytes(Path(path).read_bytes())


def _stamp(now=None):
    if isinstance(now, str) and now:
        clean = "".join(ch for ch in now if ch.isalnum())
        return clean[:15]
    return dt.datetime.now().strftime("%Y%m%d-%H%M%S")


def _resolve_mod(name, mods_dir):
    if not mods_dir:
        return None
    idx = compat.index_mod_files(mods_dir)
    return idx.get(Path(name).name)


def _file_record(name, mods_dir):
    path = _resolve_mod(name, mods_dir)
    if path is None:
        return {"name": name, "present": False, "size": None, "sha256": None}
    try:
        raw = Path(path).read_bytes()
        return {"name": name, "present": True, "size": len(raw),
                "sha256": sha256_bytes(raw), "path": str(path)}
    except OSError as exc:
        return {"name": name, "present": False, "size": None, "sha256": None, "error": str(exc)}


def manifest_fingerprint(cfg, pack_name, mods_dir=None):
    raw = (compat.packs(cfg) or {}).get(pack_name)
    if raw is None:
        return None
    entries = compat.parse_pack(raw)
    files = [_file_record(name, mods_dir) for name, on in entries if on]
    payload = {"pack": pack_name, "entries": [[n, bool(on)] for n, on in entries], "files": files}
    digest = sha256_bytes(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8"))
    return {"pack": pack_name, "fingerprint": digest, "entries": len(entries),
            "enabled": sum(1 for _, on in entries if on),
            "files_complete": all(f.get("present") for f in files) if files else None}


def config_fingerprints(cfg, mods_dir=None):
    return {name: manifest_fingerprint(cfg, name, mods_dir) for name in sorted(compat.packs(cfg))}


def replace_in_packs(cfg, replacements, *, packs_filter=None):
    """Return (new_cfg, changes, warnings) replacing filenames in place across packs."""
    norm = {}
    for old, new in (replacements or {}).items():
        norm[str(old)] = str(new)
    lowered = {k.lower(): (k, v) for k, v in norm.items()}
    new_cfg = copy.deepcopy(cfg)
    packs_map = compat.packs(new_cfg)
    changes, warnings = [], []
    for pack_name in list(packs_map):
        if packs_filter and pack_name not in set(packs_filter):
            continue
        entries = compat.parse_pack(packs_map[pack_name])
        out = []
        touched = False
        seen_after = []
        for idx, (name, on) in enumerate(entries):
            replacement = norm.get(name)
            key = None
            if replacement is None and name.lower() in lowered:
                key, replacement = lowered[name.lower()]
            if replacement is not None and replacement != name:
                changes.append({
                    "pack": pack_name, "index": idx, "old": name, "new": replacement,
                    "enabled": bool(on), "position_preserved": True,
                })
                name = replacement
                touched = True
            out.append((name, on))
            seen_after.append(name.lower())
        if len(seen_after) != len(set(seen_after)):
            dupes = sorted({n for n in seen_after if seen_after.count(n) > 1})
            warnings.append(f"{pack_name}: duplicate entries after swap: {dupes}")
        if touched:
            packs_map[pack_name] = compat.format_pack(out)
    return new_cfg, changes, warnings


def _backup_path(config_path, stamp, backup_dir=None):
    cfg = Path(config_path)
    stem = cfg.stem
    suffix = cfg.suffix
    name = f"{stem}.backup-{stamp}-before-mod-update-watch{suffix}"
    folder = Path(backup_dir) if backup_dir else cfg.parent
    path = folder / name
    n = 1
    while path.exists():
        path = folder / f"{stem}.backup-{stamp}-{n}-before-mod-update-watch{suffix}"
        n += 1
    return path


def plan_swap(
    config_path,
    replacements,
    *,
    packs=None,
    mods_dir=None,
    backup_dir=None,
    now=None,
    clear_moddata=False,
    moddata_dir=None,
):
    """Plan an in-place filename swap. Pure: reads config/mod files, writes nothing."""
    if not replacements:
        raise SwapError("no replacements given (OLD=NEW)")
    cfg_path = Path(config_path)
    try:
        raw_before = cfg_path.read_bytes()
    except OSError as exc:
        raise SwapError(f"cannot read manager_config {config_path}: {exc}") from exc
    try:
        cfg = json.loads(raw_before.decode("utf-8-sig"))
    except ValueError as exc:
        raise SwapError(f"{config_path}: invalid JSON ({exc})") from exc
    if not isinstance(cfg, dict) or GAME_PROFILE not in (cfg.get("Games") or {}):
        raise SwapError(f"{config_path}: no Games.{GAME_PROFILE} block")
    new_cfg, changes, warnings = replace_in_packs(cfg, replacements, packs_filter=packs)
    packs_touched = sorted({c["pack"] for c in changes})
    lookup = {name: _file_record(name, mods_dir) for name in replacements.values()}
    missing_new = sorted(name for name, rec in lookup.items() if not rec.get("present"))
    if not mods_dir and missing_new:
        warnings.append("mods_dir not given; replacement file location/presence unknown until apply re-checks it")
    before = config_fingerprints(cfg, mods_dir)
    after = config_fingerprints(new_cfg, mods_dir)
    stamp = _stamp(now)
    backup_path = _backup_path(cfg_path, stamp, backup_dir)
    moddata_plan = []
    if clear_moddata and moddata_dir:
        for pack in packs_touched:
            moddata_plan.append({"pack": pack, "path": str(Path(moddata_dir) / pack),
                                 "action": "delete stale ModData/<pack> before first launch",
                                 "gated": "only after verifying the pack; explicit --clear-moddata"})
    elif clear_moddata:
        warnings.append("clear_moddata requested without moddata_dir; no ModData clearing planned")
    legacy_rollback = (
        f"restore {backup_path} over {cfg_path} (or run `python3 -m tools.mod_update_watch "
        f"rollback --record <rollback-record.json> --apply`)"
    )
    return {
        "dry_run": True,
        "applied": False,
        "config_path": str(cfg_path),
        "config_sha256_before": sha256_bytes(raw_before),
        "replacements": {str(k): str(v) for k, v in replacements.items()},
        "packs_filter": list(packs) if packs else None,
        "packs_touched": packs_touched,
        "changes": changes,
        "warnings": warnings,
        "files": lookup,
        "missing_new_files": missing_new,
        "mods_dir": str(mods_dir) if mods_dir else None,
        "backup_path": str(backup_path),
        "backup_dir": str(backup_dir) if backup_dir else str(cfg_path.parent),
        "fingerprints_before": before,
        "fingerprints_after": after,
        "mu_test_invariant_before": compat.check_mu_test_invariant(cfg),
        "mu_test_invariant_after": compat.check_mu_test_invariant(new_cfg),
        "moddata_clear_plan": moddata_plan,
        "rollback": {
            "backup_path": str(backup_path),
            "config_path": str(cfg_path),
            "before_sha256": sha256_bytes(raw_before),
            "instruction": legacy_rollback,
        },
        "new_config": new_cfg,
        "verification": [
            "read back manager_config.json and confirm each pack's entries/order/flags",
            "confirm old .fbmod files still exist untouched",
            "confirm new .fbmod files parse with tools.fbmod_inspect and check.json game_version matches build",
            "live apply (JR/PC): launch pack through elevated Task Scheduler task; check ModData/<pack>/Data/mods.json order/version and crashlog.txt untouched",
        ],
    }


def _verify_replacements(plan, allow_missing_new):
    """Re-resolve and verify every replacement file referenced by the plan before any write."""
    changes = plan.get("changes") or []
    needed = sorted({str(c.get("new")) for c in changes if c.get("new")})
    if not needed:
        needed = sorted({str(v) for v in (plan.get("replacements") or {}).values()})
    mods_dir = plan.get("mods_dir")
    files = plan.get("files") or {}
    for name in needed:
        planned = files.get(name) or {}
        if not mods_dir:
            if not allow_missing_new:
                raise SwapError(
                    f"cannot verify replacement file {name}: swap plan has no mods_dir; "
                    "re-plan with mods_dir or pass allow_missing_new explicitly")
            continue
        path = _resolve_mod(name, mods_dir)
        if path is None or not planned.get("present"):
            if not allow_missing_new:
                raise SwapError(f"replacement file missing: {name} under {mods_dir}")
            continue
        try:
            raw = Path(path).read_bytes()
        except OSError as exc:
            if not allow_missing_new:
                raise SwapError(f"cannot read replacement file {name}: {exc}") from exc
            continue
        actual_sha = sha256_bytes(raw)
        if planned.get("sha256") and (
                actual_sha != planned.get("sha256")
                or (planned.get("size") is not None and len(raw) != planned.get("size"))):
            raise SwapError(
                f"replacement file changed since the swap plan: {name} ({path}); re-plan")
        if not planned.get("sha256"):
            raise SwapError(f"swap plan has no verified fingerprint for replacement file {name}; re-plan")


def _safe_pack_segment(pack):
    if not isinstance(pack, str) or not pack or pack in (".", ".."):
        return False
    if "/" in pack or "\\" in pack or ":" in pack:
        return False
    if os.path.isabs(pack):
        return False
    if os.sep in pack or (os.altsep and os.altsep in pack):
        return False
    if os.path.basename(pack) != pack or Path(pack).name != pack:
        return False
    return True


def _validate_clear_targets(packs, moddata_dir):
    """Resolve direct child targets for ModData clearing, refusing aliases/links before writes."""
    if not moddata_dir:
        raise SwapError("clear_moddata requires moddata_dir")
    root_raw = Path(moddata_dir)
    root = root_raw.resolve()
    targets = []
    for pack in packs or []:
        if not _safe_pack_segment(pack):
            raise SwapError(f"refusing to clear ModData with unsafe pack name: {pack!r}")
        target = root_raw / pack
        try:
            st = os.lstat(target)
        except FileNotFoundError:
            st = None
        except OSError as exc:
            raise SwapError(f"cannot inspect ModData target {target}: {exc}") from exc
        if st is not None and stat.S_ISLNK(st.st_mode):
            raise SwapError(f"refusing to clear symlink ModData target: {target}")
        resolved = target.resolve(strict=False)
        if resolved == root or resolved.parent != root:
            raise SwapError(f"refusing to clear ModData outside {root}: {target}")
        if st is not None and not stat.S_ISDIR(st.st_mode):
            raise SwapError(f"refusing to clear non-directory ModData target: {target}")
        targets.append((pack, target, resolved))
    return targets


def apply_swap(
    plan,
    *,
    dry_run=True,
    allow_missing_new=False,
    clear_moddata=False,
    moddata_dir=None,
    rollback_record_path=None,
):
    """Apply a swap plan. Dry-run by default; refuses a stale plan, missing/changed new files or unsafe targets."""
    if dry_run:
        out = copy.deepcopy({k: v for k, v in plan.items() if k != "new_config"})
        out.update({"applied": False, "dry_run": True, "would_write": True})
        return out
    if not plan.get("changes"):
        raise SwapError("swap plan has no changes")
    if plan.get("missing_new_files") and not allow_missing_new:
        raise SwapError(f"new mod file(s) missing under mods_dir: {plan['missing_new_files']}")
    cfg_path = Path(plan["config_path"])
    try:
        current = cfg_path.read_bytes()
    except OSError as exc:
        raise SwapError(f"cannot read {cfg_path}: {exc}") from exc
    if sha256_bytes(current) != plan.get("config_sha256_before"):
        raise SwapError("manager_config changed since the swap plan was generated; re-plan")
    _verify_replacements(plan, allow_missing_new)
    clear_targets = []
    if clear_moddata:
        clear_targets = _validate_clear_targets(plan.get("packs_touched") or [], moddata_dir)
    backup_path = Path(plan["backup_path"])
    backup_path.parent.mkdir(parents=True, exist_ok=True)
    backup_path.write_bytes(current)
    new_text = json.dumps(plan["new_config"], indent=2) + "\n"
    tmp = cfg_path.with_name(cfg_path.name + ".tmp")
    tmp.write_text(new_text, encoding="utf-8")
    os.replace(tmp, cfg_path)
    after_sha = sha256_bytes(cfg_path.read_bytes())
    cleared = []
    try:
        for _pack, target, resolved in clear_targets:
            if target.exists() or target.is_symlink():
                if target.is_symlink():
                    raise SwapError(f"ModData target became a symlink before clear: {target}")
                shutil.rmtree(target)
                cleared.append(str(resolved))
    except (OSError, SwapError) as exc:
        restore = cfg_path.with_name(cfg_path.name + ".restore.tmp")
        restore.write_bytes(current)
        os.replace(restore, cfg_path)
        if isinstance(exc, SwapError):
            raise SwapError(f"{exc}; manager_config restored from backup") from exc
        raise SwapError(f"ModData clearing failed ({exc}); manager_config restored from backup") from exc
    record = {
        "kind": "mod_update_watch.rollback",
        "created_at": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "config_path": str(cfg_path),
        "backup_path": str(backup_path),
        "before_sha256": plan.get("config_sha256_before"),
        "after_sha256": after_sha,
        "changes": plan.get("changes"),
        "packs_touched": plan.get("packs_touched"),
        "moddata_cleared": cleared,
        "rollback_steps": [
            f"restore bytes from {backup_path} to {cfg_path}",
            "old .fbmod files were never modified or deleted",
            "launch a verified pack (JR/PC) and clear stale ModData/<pack> if a tree went stale",
        ],
    }
    if rollback_record_path:
        rp = Path(rollback_record_path)
        rp.parent.mkdir(parents=True, exist_ok=True)
        rp.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        record["record_path"] = str(rp)
    return {
        "applied": True,
        "dry_run": False,
        "backup_path": str(backup_path),
        "config_path": str(cfg_path),
        "after_sha256": after_sha,
        "changes": plan.get("changes"),
        "moddata_cleared": cleared,
        "rollback_record": record,
    }


def rollback_swap(record, *, dry_run=True):
    """Restore the backed-up manager_config.json bytes from a rollback record."""
    if not isinstance(record, dict):
        raise SwapError("rollback record must be a dict")
    backup = Path(record.get("backup_path") or "")
    cfg_path = Path(record.get("config_path") or "")
    if not backup.is_file():
        raise SwapError(f"backup file missing: {backup}")
    raw = backup.read_bytes()
    expected = record.get("before_sha256")
    if expected and sha256_bytes(raw) != expected:
        raise SwapError(f"backup sha256 does not match rollback record for {backup}")
    result = {"restored": False, "dry_run": bool(dry_run), "backup_path": str(backup),
              "config_path": str(cfg_path), "sha256": sha256_bytes(raw)}
    if dry_run:
        return result
    tmp = cfg_path.with_name(cfg_path.name + ".rollback.tmp")
    tmp.write_bytes(raw)
    os.replace(tmp, cfg_path)
    result["restored"] = True
    return result
