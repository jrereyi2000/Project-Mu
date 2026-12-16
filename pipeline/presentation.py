"""Production presentation policy and validator (DYNAMIC_PRESENTATION_PRODUCTION_PLAN §2.1).

`data/presentation/production.json` selects how Madden 27 presentation is produced:

* `packs` (the committed default): today's per-game MMC mod packs in `pipeline/mod_packs.py`
  switch the third-party broadcast groups (presentation, music, scorebug, logos).
* `static`: one owned `Mu_Presentation.fbmod` sits enabled in `Mu Base`, Madden's native context
  selects the broadcast package, and `mod_packs` forces the legacy groups off and names packs in
  the fresh `Mu Static …` namespace.

    python3 -m pipeline.presentation show [--config PATH]
    python3 -m pipeline.presentation check [--config PATH] [--mods-dir DIR]

Pure and offline: JSON files only, never a database, pack write or launch. The broadcast-window
rule (`broadcast_window`, `parse_game_time`, `Choice`) stays in `pipeline/mod_packs.py`.
"""
import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path

from pipeline import mod_packs

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_CONFIG_REL = os.path.join("data", "presentation", "production.json")
SCHEMA_VERSION = 1
VALID_MODES = ("packs", "static")
SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
STATIC_PREFIX = "Mu Static"


class PresentationConfigError(ValueError):
    """The presentation config is missing (when explicitly named), unreadable or invalid."""


def default_config_path():
    """Repo-root path of the committed production presentation config."""
    return Path(ROOT) / DEFAULT_CONFIG_REL


def _default_config():
    return {
        "schema_version": SCHEMA_VERSION,
        "mode": "packs",
        "mod": {
            "file": "Mu_Presentation.fbmod",
            "version": "1.0-b3491796",
            "game_build": 3491796,
            "header_hash": None,
            "sha256": None,
            "acceptance_report": None,
            "accepted_by": None,
            "accepted_on": None,
        },
        "pack_prefix": STATIC_PREFIX,
    }


def _non_empty_str(value):
    return isinstance(value, str) and bool(value.strip())


def _resolve_acceptance_report(value, errors):
    """Resolve `mod.acceptance_report` repo-relatively and require it to be an existing file."""
    if not _non_empty_str(value):
        errors.append("mod.acceptance_report is required in static mode")
        return None
    rel = Path(value)
    if rel.is_absolute():
        errors.append(f"mod.acceptance_report must be repo-relative, got absolute path {value!r}")
        return None
    root = Path(ROOT).resolve()
    target = (root / rel).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        errors.append(f"mod.acceptance_report escapes the repo root: {value!r}")
        return None
    if not target.is_file():
        errors.append(f"mod.acceptance_report does not exist: {value!r} (resolved {target})")
        return None
    return target


def validate_config(raw):
    """Validate a presentation config dict (`schema_version` 1; static-required fields). Raises
    PresentationConfigError listing every problem found."""
    if not isinstance(raw, dict):
        raise PresentationConfigError("presentation config must be a JSON object")
    errors = []
    schema = raw.get("schema_version")
    if type(schema) is not int or schema != SCHEMA_VERSION:
        errors.append(f"schema_version must be {SCHEMA_VERSION}, got {schema!r}")
    mode = raw.get("mode")
    if mode not in VALID_MODES:
        errors.append(f"mode must be one of {VALID_MODES}, got {mode!r}")
    if "pack_prefix" in raw and raw["pack_prefix"] is not None and not _non_empty_str(raw["pack_prefix"]):
        errors.append("pack_prefix must be a non-empty string")
    mod = raw.get("mod")
    if mod is not None and not isinstance(mod, dict):
        errors.append("mod must be a JSON object")
        mod = None
    if mod is not None and "header_hash" in mod and mod["header_hash"] is not None \
            and not isinstance(mod["header_hash"], str):
        errors.append("mod.header_hash must be a string or null")
    if mode == "static":
        if mod is None:
            errors.append("mod block is required in static mode")
            mod = {}
        if not _non_empty_str(mod.get("file")):
            errors.append("mod.file is required in static mode")
        if not _non_empty_str(mod.get("version")):
            errors.append("mod.version is required in static mode")
        build = mod.get("game_build")
        if type(build) is not int or build <= 0:
            errors.append(f"mod.game_build must be a positive integer in static mode, got {build!r}")
        sha = mod.get("sha256")
        if not isinstance(sha, str) or not SHA256_RE.fullmatch(sha):
            errors.append(f"mod.sha256 must be 64 hex characters in static mode, got {sha!r}")
        _resolve_acceptance_report(mod.get("acceptance_report"), errors)
        if mod.get("accepted_by") != "JR":
            errors.append(f"mod.accepted_by must be 'JR' in static mode, got {mod.get('accepted_by')!r}")
        if not _non_empty_str(mod.get("accepted_on")):
            errors.append("mod.accepted_on is required in static mode")
    if errors:
        raise PresentationConfigError("; ".join(errors))
    return raw


def load_config(path=None):
    """Load and validate the presentation config. A missing *default* config means packs mode;
    an explicit missing path, an unreadable file or an invalid config raises
    PresentationConfigError rather than guessing."""
    explicit = path is not None
    location = Path(path) if explicit else default_config_path()
    if not location.exists():
        if explicit:
            raise PresentationConfigError(f"presentation config not found: {location}")
        return _default_config()
    try:
        with open(location, encoding="utf-8") as fh:
            raw = json.load(fh)
    except (OSError, ValueError) as e:
        raise PresentationConfigError(f"cannot read presentation config {location}: {e}") from e
    try:
        return validate_config(raw)
    except PresentationConfigError as e:
        raise PresentationConfigError(f"invalid presentation config {location}: {e}") from e


def active_mode(path=None):
    """'packs' or 'static'. A missing default config is 'packs'; an invalid one raises."""
    return load_config(path)["mode"]


def _is_legacy_group(name):
    return any(rx.match(name) for rx in
               (mod_packs.PRESENTATION, mod_packs.MUSIC, mod_packs.SCOREBUG, mod_packs.LOGOS))


def _sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _resolve_mod_file(mods_dir, mod_file):
    """Find the presentation mod under the Mods tree: Mods/Madden27/<file> first, then Mods/<file>,
    then any matching copy below the folder. Returns (path, None) or (None, error)."""
    folder = Path(mods_dir)
    name = Path(mod_file).name
    if not folder.is_dir():
        return None, f"mods directory does not exist: {folder}"
    candidates = []
    for candidate in (folder / "Madden27" / mod_file, folder / mod_file,
                      folder / "Madden27" / name, folder / name):
        if candidate not in candidates:
            candidates.append(candidate)
    for candidate in candidates:
        if candidate.is_file():
            return candidate, None
    matches = sorted(p for p in folder.rglob(name) if p.is_file())
    if matches:
        return matches[0], None
    return None, f"presentation mod file '{mod_file}' not found in {folder}"


def validate_base_entries(base_entries, config, mods_dir=None):
    """Errors that make a base pack unusable in the config's mode.

    In packs mode the configured static presentation mod (`mod.file`) must not be enabled in
    the base pack (audit-cp F3: once Mu Base carries `Mu_Presentation.fbmod`, flipping mode
    back to packs without restoring Mu Base would otherwise run it alongside the legacy
    per-game presentation mods; packs mode therefore refuses it, fail-closed).

    In static mode the base pack must have `(mod.file, True)` and no enabled entry matching
    `mod_packs.PRESENTATION`, `MUSIC`, `SCOREBUG` or `LOGOS`. When `mods_dir` is given the mod
    file must exist under it and its SHA-256 must match `mod.sha256`."""
    if not isinstance(config, dict):
        raise PresentationConfigError("presentation config must be a dict")
    mode = config.get("mode", "packs")
    mod = config.get("mod")
    if not isinstance(mod, dict):
        mod = {}
    mod_file = mod.get("file")
    entries = [(str(name), bool(enabled)) for name, enabled in (base_entries or [])]
    if mode != "static":
        errors = []
        if _non_empty_str(mod_file):
            for name, enabled in entries:
                if enabled and name == mod_file:
                    errors.append(
                        f"static presentation mod '{mod_file}' is enabled in the base pack "
                        "while mode is 'packs'; disable it or restore Mu Base before using "
                        "the packs fallback"
                    )
                    break
        return errors
    errors = []
    if not _non_empty_str(mod_file):
        errors.append("static mode config has no mod.file")
    else:
        states = [enabled for name, enabled in entries if name == mod_file]
        if not states:
            errors.append(f"base pack has no '{mod_file}' entry; static mode requires it enabled")
        elif not any(states):
            errors.append(f"base pack has '{mod_file}' disabled; static mode requires it enabled")
    for name, enabled in entries:
        if enabled and _is_legacy_group(name):
            errors.append(f"legacy presentation mod is enabled in the base pack: '{name}' (static mode requires it off)")
    if mods_dir is not None and _non_empty_str(mod_file):
        target, err = _resolve_mod_file(mods_dir, mod_file)
        if err:
            errors.append(err)
        else:
            sha = mod.get("sha256")
            if not isinstance(sha, str) or not SHA256_RE.fullmatch(sha):
                errors.append("static mode config has no valid mod.sha256 (64 hex) to check the mod file against")
            else:
                try:
                    actual = _sha256_file(target)
                except OSError as e:
                    errors.append(f"cannot hash presentation mod {target}: {e}")
                else:
                    if actual.lower() != sha.lower():
                        errors.append(f"SHA-256 mismatch for {target}: config has {sha.lower()}, file is {actual}")
    return errors


def check_live(config=None, config_path=None, mods_dir=None):
    """Offline report for `python3 -m pipeline.presentation check`: active mode, config errors,
    base-pack validation against the live MMC config, and expected pack naming. Never raises for a
    missing live MMC config or an invalid presentation config; both are reported as error lists."""
    report = {
        "mode": None,
        "config_path": str(Path(config_path) if config_path is not None else default_config_path()),
        "config_errors": [],
        "mmc_config": None,
        "base_pack_errors": [],
        "validation_errors": [],
        "expected_pack_names": {},
        "ok": False,
    }
    cfg = None
    if config is not None:
        try:
            cfg = validate_config(config)
        except PresentationConfigError as e:
            report["config_errors"].append(str(e))
    else:
        try:
            cfg = load_config(config_path)
        except PresentationConfigError as e:
            report["config_errors"].append(str(e))
    if isinstance(cfg, dict):
        report["mode"] = cfg.get("mode")
    naming_mode = report["mode"] if report["mode"] in VALID_MODES else "packs"
    prefix = mod_packs.STATIC_PACK_PREFIX if naming_mode == "static" else mod_packs.PACK_PREFIX
    report["expected_pack_names"] = {
        "prefix": prefix,
        "examples": [
            mod_packs.Choice("FOX", 2, None, False, mode=naming_mode).pack_name,
            mod_packs.Choice("SNF", "FULL", None, True, mode=naming_mode).pack_name,
        ],
    }
    base_entries = None
    try:
        mmc_path = mod_packs.config_path()
        report["mmc_config"] = mmc_path
        packs = mod_packs.read_packs(mmc_path)
        if mod_packs.BASE_PACK not in packs:
            report["base_pack_errors"].append(
                f"no '{mod_packs.BASE_PACK}' pack in {mmc_path}: create it with seed-base --from <pack>")
        else:
            base_entries = mod_packs.parse_pack(packs[mod_packs.BASE_PACK])
    except (SystemExit, OSError, KeyError, ValueError, TypeError) as e:
        report["base_pack_errors"].append(f"cannot read live MMC config: {e}")
    if cfg is not None and base_entries is not None:
        try:
            report["validation_errors"].extend(validate_base_entries(base_entries, cfg, mods_dir=mods_dir))
        except PresentationConfigError as e:
            report["config_errors"].append(str(e))
    report["ok"] = not (report["config_errors"] or report["base_pack_errors"] or report["validation_errors"])
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(description="Project Mu production presentation policy")
    sub = ap.add_subparsers(dest="cmd", required=True)
    show = sub.add_parser("show", help="print the active production presentation config")
    show.add_argument("--config", help="config path (default: data/presentation/production.json)")
    check = sub.add_parser("check", help="validate the config and the live MMC base pack (offline)")
    check.add_argument("--config", help="config path (default: data/presentation/production.json)")
    check.add_argument("--mods-dir", help="Mods directory to resolve the configured mod file under")
    args = ap.parse_args(argv)
    if args.cmd == "show":
        try:
            cfg = load_config(args.config)
        except PresentationConfigError as e:
            print(f"presentation: {e}", file=sys.stderr)
            return 2
        print(json.dumps(cfg, indent=2))
        return 0
    report = check_live(config_path=args.config, mods_dir=args.mods_dir)
    print(json.dumps(report, indent=2))
    if report["config_errors"]:
        print("presentation: " + "; ".join(report["config_errors"]), file=sys.stderr)
        return 2
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
