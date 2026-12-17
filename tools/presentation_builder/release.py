"""Dedicated release gate for cutting production presentation over to the static mod.

Implements DYNAMIC_PRESENTATION_PRODUCTION_PLAN §2.5. The generic installer
`tools/mod_builder/install.py` keeps its JR-frozen tuning-ledger rule for `Mu Base`
untouched; this module is the separate, explicit path for the accepted presentation
release (`Mu_Presentation.fbmod`) into `Mu Base`.

    python3 -m tools.presentation_builder.release check --mod PATH [--config PATH] [--json]
    python3 -m tools.presentation_builder.release install --mod PATH --config PATH [--apply]
                                                           [--json] [--receipt PATH]

`check` is read-only and reports every missing gate item with a reason. `install` is a
dry run by default (prints the target, planned `Mu Base` changes, the backup pattern, the
receipt path, verification commands and rollback instructions, changing nothing on disk).
With `--apply` (only after JR's explicit acceptance word) it:

* refuses before any write when the config is not valid/static, the config path is not
  the default production config (`--config` scratch refusal, F3), the acceptance report is
  missing/invalid, the mod file is missing or its SHA-256 mismatches, preflight is not
  `MATCH`, `MMCModManager.exe` is running (fail-closed), the target name is unsafe, or
  `Mu Base` cannot be read/validated;
* backs up `manager_config.json` with `tools.mod_builder.install.backup_config`;
* backs up an existing target `.fbmod` beside itself before replacing it;
* writes a pending receipt first so backup paths/rollback steps are on disk before any live
  write; then copies the mod into `Mods/Madden27/`, updates `Mu Base` (target entry enabled
  in place or appended, legacy presentation/music/scorebug/logo entries turned off, all
  other entries and order preserved), writes the validated config JSON with
  `mode: "static"`, and writes the final
  `data/mod_builds/mu_presentation/release_receipt.json` (overridable with `--receipt` or
  `DEFAULT_RECEIPT_PATH`) with the backup, sha, version, build, acceptance report, `qa.csv`
  evidence, preflight verdict, notice text, target, pack changes and rollback instructions.
  Any exception after the backups restores the mod/manager_config/config, writes a failed
  receipt with the backup paths and raises `ReleaseError` (F2).

Exit codes: 0 all gates pass / applied; 1 a gate failed or the install was refused (including
a valid `mode: "packs"` config, which is non-static rather than invalid); 2 the presentation
config is invalid or missing (schema/static-required fields including acceptance report /
`accepted_by`).
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import sys
from typing import Any

from pipeline import mod_packs, presentation
from tools.mod_builder import install as mod_install

from . import preflight

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_BUILD_DIR = Path("data/mod_builds/mu_presentation")
DEFAULT_RECEIPT_PATH = DEFAULT_BUILD_DIR / "release_receipt.json"

EXIT_OK = 0
EXIT_REFUSED = 1
EXIT_CONFIG_ERROR = 2

VERDICT_PASS = "PASS"
VERDICT_FAIL = "FAIL"
VERDICT_REFUSED = "REFUSED"

# Same legacy groups presentation.validate_base_entries refuses in static mode.
_LEGACY_REGEXES = (
    mod_packs.PRESENTATION,
    mod_packs.MUSIC,
    mod_packs.SCOREBUG,
    mod_packs.LOGOS,
)


class ReleaseError(RuntimeError):
    """The release gate refused the install (nothing was written)."""

    def __init__(self, message: str, report: dict[str, Any] | None = None):
        super().__init__(message)
        self.report = report or {}


def _resolve_receipt_path(receipt_path: str | os.PathLike[str] | None = None) -> Path:
    if receipt_path is not None:
        return Path(receipt_path)
    path = Path(DEFAULT_RECEIPT_PATH)
    return path if path.is_absolute() else REPO_ROOT / path


def _is_legacy_group(name: str) -> bool:
    return any(rx.match(name) for rx in _LEGACY_REGEXES)


def is_safe_target_name(name: Any) -> bool:
    """True only for a plain `Mu_<name>.fbmod` basename (no path separators or traversal)."""
    if not isinstance(name, str) or not name:
        return False
    if not name.startswith("Mu_") or not name.endswith(".fbmod"):
        return False
    if os.path.basename(name) != name or "/" in name or "\\" in name or name in (".", ".."):
        return False
    return len(name) > len("Mu_") + len(".fbmod")


def plan_pack_entries(base_entries: list[tuple[str, bool]] | list[list[Any]],
                      mod_file: str) -> list[tuple[str, bool]]:
    """The planned `Mu Base` entries after an install.

    Preserves every entry and its order. The configured `mod.file` entry is enabled in
    place (appended enabled when absent; duplicate target entries are dropped after the
    first). Any other entry matching PRESENTATION/MUSIC/SCOREBUG/LOGOS is forced off,
    keeping its position. All other entries keep their enabled flag.
    """
    out: list[tuple[str, bool]] = []
    seen_target = False
    for raw_name, raw_on in base_entries or []:
        name, on = str(raw_name), bool(raw_on)
        if name == mod_file:
            if seen_target:
                continue
            seen_target = True
            out.append((name, True))
        elif _is_legacy_group(name):
            out.append((name, False))
        else:
            out.append((name, on))
    if not seen_target:
        out.append((mod_file, True))
    return out


def plan_pack_changes(base_entries: list[tuple[str, bool]] | list[list[Any]],
                      planned_entries: list[tuple[str, bool]],
                      mod_file: str) -> dict[str, Any]:
    """Describe what `plan_pack_entries` changes, with before/after flags for the receipt."""
    before = [(str(n), bool(e)) for n, e in (base_entries or [])]
    after = [(str(n), bool(e)) for n, e in planned_entries]
    mod_states_before = [e for n, e in before if n == mod_file]
    if not mod_states_before:
        entry_action = "added"
    elif any(mod_states_before):
        entry_action = "already_enabled"
    else:
        entry_action = "enabled"
    legacy_turned_off: list[str] = []
    legacy_already_off: list[str] = []
    for name, on in before:
        if name == mod_file or not _is_legacy_group(name):
            continue
        bucket = legacy_turned_off if on else legacy_already_off
        if name not in bucket:
            bucket.append(name)
    before_other = [(n, e) for n, e in before if n != mod_file and not _is_legacy_group(n)]
    after_other = [(n, e) for n, e in after if n != mod_file and not _is_legacy_group(n)]
    before_names = [n for n, _ in before if n != mod_file]
    after_names = [n for n, _ in after if n != mod_file]
    return {
        "pack": mod_packs.BASE_PACK,
        "mod_entry": mod_file,
        "entry_action": entry_action,
        "legacy_turned_off": legacy_turned_off,
        "legacy_already_off": legacy_already_off,
        "other_entries_unchanged": before_other == after_other,
        "order_preserved": before_names == after_names,
        "entries_before": [[n, e] for n, e in before],
        "entries_after": [[n, e] for n, e in after],
    }


def _sha256_file(path: str | os.PathLike[str]) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _timestamp_pattern(path: str) -> str:
    """The naming pattern `tools.mod_builder.install.backup_config` uses for `Mu Base`."""
    stem, ext = os.path.splitext(path)
    return f"{stem}.backup-<YYYYMMDD-HHMMSS>-before-mu-base{ext}"


def _write_json_atomic(path: Path, data: dict[str, Any]) -> None:
    """Write one JSON receipt atomically (same-folder temp + os.replace), removing the temp on failure."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = str(path) + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
            fh.write("\n")
        os.replace(tmp, str(path))
    except Exception:
        try:
            if os.path.exists(tmp):
                os.unlink(tmp)
        except OSError:
            pass
        raise


def _qa_evidence(mod_path: Path) -> dict[str, Any]:
    """qa.csv path/evidence from a sibling build_receipt.json or build dir, or clearly absent."""
    info: dict[str, Any] = {
        "path": None,
        "present": False,
        "exists": False,
        "source": None,
        "build_receipt_path": str(mod_path.parent / "build_receipt.json"),
        "build_receipt_present": False,
    }
    sibling_receipt = mod_path.parent / "build_receipt.json"
    if sibling_receipt.is_file():
        info["build_receipt_present"] = True
        try:
            doc = json.loads(sibling_receipt.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            doc = None
        if isinstance(doc, dict):
            qa = doc.get("qa_csv_path")
            if isinstance(qa, str) and qa.strip():
                info["path"] = qa
                info["present"] = True
                info["source"] = "build_receipt.json"
                candidate = Path(qa)
                if not candidate.is_absolute():
                    for base in (sibling_receipt.parent, Path(qa), REPO_ROOT):
                        try:
                            if (base / candidate).is_file():
                                candidate = base / candidate
                                break
                        except OSError:
                            continue
                try:
                    info["exists"] = candidate.is_file()
                except OSError:
                    info["exists"] = False
    if not info["path"]:
        sibling_qa = mod_path.parent / "qa.csv"
        if sibling_qa.is_file():
            info.update(path=str(sibling_qa), present=True, exists=True, source="sibling qa.csv")
    return info


def check_release(mod_path: str | os.PathLike[str], config_path: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    """Run every release gate read-only and report each missing item with a reason."""
    explicit_cfg = Path(config_path) if config_path is not None else None
    resolved_cfg = explicit_cfg if explicit_cfg is not None else Path(presentation.default_config_path())
    report: dict[str, Any] = {
        "ok": False,
        "verdict": VERDICT_FAIL,
        "reasons": [],
        "config_errors": [],
        "config_path": str(resolved_cfg),
        "mode": None,
        "mod_path": str(mod_path),
        "mod_exists": False,
        "mod_sha256_expected": None,
        "mod_sha256_actual": None,
        "sha256_match": None,
        "version": None,
        "game_build": None,
        "header_hash": None,
        "acceptance_report": None,
        "acceptance_report_exists": False,
        "accepted_by": None,
        "accepted_on": None,
        "target_name": None,
        "target_name_safe": None,
        "preflight_verdict": None,
        "preflight_reasons": [],
        "mmc_running": None,
        "manager_config": None,
        "base_pack_present": False,
        "base_pack_errors": [],
        "base_entries_before": None,
        "planned_entries": None,
        "pack_changes": None,
        "validation_errors": [],
    }
    reasons: list[str] = report["reasons"]
    config_errors: list[str] = report["config_errors"]

    cfg = None
    try:
        if explicit_cfg is None:
            cfg = presentation.load_config()
        else:
            cfg = presentation.load_config(explicit_cfg)
        report["config_path"] = str(resolved_cfg)
    except presentation.PresentationConfigError as exc:
        message = str(exc)
        config_errors.append(message)
        reasons.append(f"config: {message}")

    mod_block: dict[str, Any] = {}
    mod_file = None
    if isinstance(cfg, dict):
        report["mode"] = cfg.get("mode")
        raw_mod = cfg.get("mod")
        if isinstance(raw_mod, dict):
            mod_block = raw_mod
        report["version"] = mod_block.get("version")
        report["game_build"] = mod_block.get("game_build")
        report["header_hash"] = mod_block.get("header_hash")
        report["acceptance_report"] = mod_block.get("acceptance_report")
        report["accepted_by"] = mod_block.get("accepted_by")
        report["accepted_on"] = mod_block.get("accepted_on")
        acc = mod_block.get("acceptance_report")
        if isinstance(acc, str) and acc.strip():
            try:
                report["acceptance_report_exists"] = (Path(presentation.ROOT) / acc).is_file()
            except OSError:
                report["acceptance_report_exists"] = False
        mod_file = mod_block.get("file")
        report["target_name"] = mod_file
        report["mod_sha256_expected"] = mod_block.get("sha256")
        if cfg.get("mode") != "static":
            reasons.append(
                f"config mode is {cfg.get('mode')!r}; the release gate requires 'static' "
                "(set mode: \"static\" only after JR's explicit acceptance)")
        else:
            safe = is_safe_target_name(mod_file)
            report["target_name_safe"] = safe
            if not safe:
                reasons.append(
                    f"unsafe target name {mod_file!r}: mod.file must be a plain Mu_*.fbmod basename")
            if not report["acceptance_report_exists"]:
                reasons.append(
                    f"acceptance report does not exist: {report['acceptance_report']!r}")

    mod_p = Path(mod_path)
    mod_exists = mod_p.is_file()
    report["mod_exists"] = mod_exists
    if not mod_exists:
        reasons.append(f"built mod file not found: {mod_path}")
    else:
        actual_sha = None
        try:
            actual_sha = _sha256_file(mod_p)
            report["mod_sha256_actual"] = actual_sha
        except OSError as exc:
            reasons.append(f"cannot hash built mod {mod_path}: {exc}")
        expected_sha = report["mod_sha256_expected"]
        if actual_sha is not None and expected_sha is not None:
            match = isinstance(expected_sha, str) and actual_sha.lower() == expected_sha.lower()
            report["sha256_match"] = match
            if not match:
                reasons.append(
                    f"mod SHA-256 mismatch: {mod_path} is {actual_sha}, config mod.sha256 is {expected_sha}")
        elif cfg is not None and cfg.get("mode") == "static" and actual_sha is not None:
            report["sha256_match"] = False
            reasons.append("config mod.sha256 is missing or invalid in static mode")

    if mod_exists:
        try:
            stamp = preflight.check_stamp(str(mod_p))
        except (SystemExit, Exception) as exc:  # report a broken preflight as a gate failure
            stamp = {"verdict": None, "reasons": [f"preflight raised: {exc}"]}
        if not isinstance(stamp, dict):
            stamp = {"verdict": None, "reasons": [f"unexpected preflight result: {stamp!r}"]}
        verdict = stamp.get("verdict")
        pf_reasons = [str(r) for r in (stamp.get("reasons") or [])]
        report["preflight_verdict"] = verdict
        report["preflight_reasons"] = pf_reasons
        if verdict != preflight.VERDICT_MATCH:
            detail = f" ({'; '.join(pf_reasons)})" if pf_reasons else ""
            reasons.append(
                f"preflight verdict is {verdict!r}, not {preflight.VERDICT_MATCH!r}{detail}")

    try:
        running = bool(mod_packs.manager_running())
        report["mmc_running"] = running
        if running:
            reasons.append(
                "MMCModManager.exe is running; close it first (it saves its own copy of the packs)")
    except (SystemExit, Exception) as exc:
        report["mmc_running"] = None
        reasons.append(f"cannot check whether MMCModManager.exe is running: {exc}")

    base_entries = None
    try:
        mmc_path = mod_packs.config_path()
        report["manager_config"] = str(mmc_path)
        packs = mod_packs.read_packs(mmc_path)
        if mod_packs.BASE_PACK not in packs:
            message = (f"no '{mod_packs.BASE_PACK}' pack in {mmc_path}: "
                       "create it with seed-base --from <pack>")
            report["base_pack_errors"].append(message)
            reasons.append(message)
        else:
            base_entries = mod_packs.parse_pack(packs[mod_packs.BASE_PACK])
            report["base_pack_present"] = True
            report["base_entries_before"] = [[str(n), bool(e)] for n, e in base_entries]
    except (SystemExit, OSError, KeyError, ValueError, TypeError) as exc:
        message = f"cannot read MMC manager_config.json: {exc}"
        report["base_pack_errors"].append(message)
        reasons.append(message)

    if base_entries is not None and isinstance(cfg, dict) and cfg.get("mode") == "static" \
            and isinstance(mod_file, str) and mod_file:
        planned = plan_pack_entries(base_entries, mod_file)
        report["planned_entries"] = [[n, e] for n, e in planned]
        report["pack_changes"] = plan_pack_changes(base_entries, planned, mod_file)
        try:
            errors = presentation.validate_base_entries(planned, cfg)
        except presentation.PresentationConfigError as exc:
            errors = [str(exc)]
        report["validation_errors"] = list(errors)
        for err in errors:
            reasons.append(f"planned Mu Base validation: {err}")

    report["ok"] = not reasons
    report["verdict"] = VERDICT_PASS if report["ok"] else VERDICT_FAIL
    return report


def _exit_code_for(report: dict[str, Any]) -> int:
    if report.get("ok"):
        return EXIT_OK
    if report.get("config_errors"):
        return EXIT_CONFIG_ERROR
    return EXIT_REFUSED


def _verification_commands(mod_path: Path, cfg_path: Path, manager_dir: Path,
                           target_name: str) -> list[str]:
    mods_root = manager_dir / "Mods"
    return [
        f"python3 -m pipeline.presentation check --config {shlex.quote(str(cfg_path))} "
        f"--mods-dir {shlex.quote(str(mods_root))}",
        f"python3 -m tools.presentation_builder.release check --mod {shlex.quote(str(mod_path))} "
        f"--config {shlex.quote(str(cfg_path))}",
    ]


def _inspect_notes(config_path: Path, manager_config: Path, target_name: str) -> list[str]:
    return [
        f"Inspect Pack '{mod_packs.BASE_PACK}' in {manager_config}: entry '{target_name}' is "
        "enabled, legacy presentation/music/scorebug/logo entries are off, and other entries/order are preserved.",
        f"Inspect {config_path}: \"mode\" is \"static\" and the acceptance report/sha match the installed mod.",
        "After a game launch from a Mu Static ... pack, check ModData/<pack>/Data/mods.json lists "
        f"{target_name} and no legacy presentation mod.",
    ]


def _notice_text(target_name: str, version: Any, receipt_label: str, replaced: bool) -> str:
    return (f"NOTICE: pack '{mod_packs.BASE_PACK}' changed: "
            f"{'replaced' if replaced else 'added'} {target_name} "
            f"(version {version}, receipt {receipt_label}); "
            "notify JR on the board that Mu Base changed.")


def _rollback_instructions(*, config_backup: str, mod_backup: str | None,
                           mod_target: str, manager_config: str, config_path: str,
                           replaced: bool, is_pattern: bool = False) -> dict[str, Any]:
    config_label = config_backup if not is_pattern else f"<config_backup matching {config_backup}>"
    if replaced:
        mod_backup_label = mod_backup if mod_backup else (
            f"<mod_backup matching {_timestamp_pattern(mod_target)}>")
        mod_action = "restore"
        mod_step = (f"Restore the replaced mod file: cp {shlex.quote(str(mod_backup_label))} "
                    f"{shlex.quote(str(mod_target))}")
    else:
        mod_action = "remove"
        mod_backup_label = None
        mod_step = f"Remove the added mod file: rm -f {shlex.quote(str(mod_target))}"
    return {
        "summary": ("Rollback restores the backed-up manager_config.json, restores/removes the "
                    "installed mod file, and sets production.json mode to \"packs\". "
                    "The packs fallback remains available at all times."),
        "config_backup": config_backup,
        "manager_config": str(manager_config),
        "mod_backup": mod_backup_label,
        "mod_target": str(mod_target),
        "mod_action": mod_action,
        "config_path": str(config_path),
        "mode": "packs",
        "is_pattern": is_pattern,
        "steps": [
            f"Restore the MMC config: cp {shlex.quote(str(config_label))} "
            f"{shlex.quote(str(manager_config))}",
            mod_step,
            f"Set mode to \"packs\" in {shlex.quote(str(config_path))} "
            "(restore the committed packs config or edit \"mode\": \"packs\"); "
            "the packs fallback remains available at all times.",
        ],
    }


def install_release(mod_path: str | os.PathLike[str],
                    config_path: str | os.PathLike[str] | None,
                    *,
                    apply: bool = False,
                    receipt_path: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    """Dry-run (default) or apply the gated `Mu Base` presentation release install."""
    report = check_release(mod_path, config_path)
    if not report["ok"]:
        raise ReleaseError("release gate refused: " + "; ".join(report["reasons"]), report=report)

    cfg_file = Path(report["config_path"])
    cfg = presentation.load_config(cfg_file)
    mod_block = cfg["mod"]
    target_name = mod_block["file"]
    mod_p = Path(mod_path)
    manager_config = Path(report["manager_config"])
    manager_dir = Path(mod_packs.manager_dir())
    mods_dir = manager_dir / "Mods" / "Madden27"
    dest = mods_dir / target_name
    receipt_file = _resolve_receipt_path(receipt_path)
    planned_raw = report.get("planned_entries") or []
    planned_entries = [(str(n), bool(e)) for n, e in planned_raw]
    pack_changes = report.get("pack_changes") or {}
    qa_info = _qa_evidence(mod_p)
    verification = _verification_commands(mod_p, cfg_file, manager_dir, target_name)
    inspect_notes = _inspect_notes(cfg_file, manager_config, target_name)

    # An existing non-file target is never touched (refuse before any write/backup).
    if os.path.lexists(dest) and (os.path.islink(dest) or not dest.is_file()):
        raise ReleaseError(f"{dest} exists and isn't a plain file; not touching it", report=report)
    if apply and not mods_dir.is_dir():
        raise ReleaseError(
            f"no Mods/Madden27 folder at {mods_dir} (set MMC_MANAGER_DIR or MMC_MOD_MANAGER_EXE)",
            report=report)

    replaced_predicted = os.path.lexists(dest)
    config_backup_pattern = _timestamp_pattern(str(manager_config))
    mod_backup_pattern = _timestamp_pattern(str(dest))

    if not apply:
        rollback = _rollback_instructions(
            config_backup=config_backup_pattern,
            mod_backup=mod_backup_pattern,
            mod_target=str(dest),
            manager_config=str(manager_config),
            config_path=str(cfg_file),
            replaced=replaced_predicted,
            is_pattern=True,
        )
        return {
            "ok": True,
            "applied": False,
            "dry_run": True,
            "verdict": VERDICT_PASS,
            "mod_path": str(mod_p),
            "mod_sha256": mod_block["sha256"],
            "version": mod_block["version"],
            "game_build": mod_block["game_build"],
            "header_hash": mod_block.get("header_hash"),
            "acceptance_report": mod_block["acceptance_report"],
            "config_path": str(cfg_file),
            "manager_config": str(manager_config),
            "mods_dir": str(mods_dir),
            "target_name": target_name,
            "target_path": str(dest),
            "pack": mod_packs.BASE_PACK,
            "pack_changes": pack_changes,
            "replaced": replaced_predicted,
            "status": "would_replace" if replaced_predicted else "would_add",
            "config_backup_path_pattern": config_backup_pattern,
            "mod_backup_path_pattern": mod_backup_pattern if replaced_predicted else None,
            "receipt_path": str(receipt_file),
            "preflight_verdict": report.get("preflight_verdict"),
            "qa_csv": qa_info,
            "qa_csv_path": qa_info.get("path"),
            "notice_text": _notice_text(target_name, mod_block["version"], str(receipt_file),
                                        replaced_predicted),
            "verification_commands": verification,
            "inspect_notes": inspect_notes,
            "rollback": rollback,
            "claim_required": "CLAIM · Madden PC (Seat 1)",
        }

    # --apply updates Mu Base only from the production presentation config, never a scratch config
    # (audit-cp F3: a scratch static config would leave production.json in packs mode while Mu Base
    # carries Mu_Presentation.fbmod, mixing it with legacy per-game presentation mods).
    default_cfg_path = Path(presentation.default_config_path())
    try:
        cfg_resolved = cfg_file.resolve()
    except OSError:
        cfg_resolved = cfg_file.absolute()
    try:
        default_resolved = default_cfg_path.resolve()
    except OSError:
        default_resolved = default_cfg_path.absolute()
    if cfg_resolved != default_resolved:
        message = (
            f"--apply updates Mu Base only from the production presentation config "
            f"{default_resolved}, not a scratch config ({cfg_file}); refusing"
        )
        refused_report = dict(report)
        refused_report.update(
            {
                "ok": False,
                "verdict": VERDICT_REFUSED,
                "reasons": list(report.get("reasons") or []) + [message],
            }
        )
        raise ReleaseError(message, report=refused_report)

    # --apply: every write below happens only after all gates passed and JR's acceptance.
    cfg_original = cfg_file.read_bytes()
    config_backup = mod_install.backup_config(str(manager_config), mod_packs.BASE_PACK)
    replaced = os.path.lexists(dest)
    mod_backup = None
    if replaced:
        mod_backup = mod_install.backup_config(str(dest), mod_packs.BASE_PACK)

    rollback = _rollback_instructions(
        config_backup=str(config_backup),
        mod_backup=str(mod_backup) if mod_backup else None,
        mod_target=str(dest),
        manager_config=str(manager_config),
        config_path=str(cfg_file),
        replaced=replaced,
    )
    notice = _notice_text(target_name, mod_block["version"], str(receipt_file), replaced)
    created_at = dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")
    receipt: dict[str, Any] = {
        "schema_version": 1,
        "ok": True,
        "created_at_utc": created_at,
        "target_name": target_name,
        "target_path": str(dest),
        "mod_path": str(mod_p),
        "mod_sha256": mod_block["sha256"],
        "version": mod_block["version"],
        "game_build": mod_block["game_build"],
        "header_hash": mod_block.get("header_hash"),
        "acceptance_report": mod_block["acceptance_report"],
        "accepted_by": mod_block["accepted_by"],
        "accepted_on": mod_block["accepted_on"],
        "config_path": str(cfg_file),
        "manager_config": str(manager_config),
        "config_backup": str(config_backup),
        "mod_backup": str(mod_backup) if mod_backup else None,
        "replaced": replaced,
        "status": "replaced" if replaced else "added",
        "pack": mod_packs.BASE_PACK,
        "pack_changes": pack_changes,
        "preflight_verdict": report.get("preflight_verdict"),
        "preflight_reasons": report.get("preflight_reasons") or [],
        "qa_csv": qa_info,
        "qa_csv_path": qa_info.get("path"),
        "notice_text": notice,
        "verification_commands": verification,
        "inspect_notes": inspect_notes,
        "rollback": rollback,
        "receipt_path": str(receipt_file),
    }
    pending = dict(receipt)
    pending.update({"ok": False, "status": "pending", "applied": False, "error": None})
    try:
        # Write the pending receipt first: even a hard crash mid-apply leaves the backup paths
        # and rollback steps on disk (audit-cp F2).
        _write_json_atomic(receipt_file, pending)
    except Exception as exc:
        backup_note = f"backups: config_backup={config_backup}"
        if mod_backup:
            backup_note += f", mod_backup={mod_backup}"
        message = (
            f"release install could not write the pending receipt ({type(exc).__name__}: {exc}); "
            f"nothing beyond the backups was written; {backup_note}"
        )
        refused_report = dict(report)
        refused_report.update(
            {
                "ok": False,
                "verdict": VERDICT_REFUSED,
                "reasons": list(report.get("reasons") or []) + [message],
            }
        )
        raise ReleaseError(message, refused_report) from exc

    def _rollback_live_files() -> list[str]:
        errors: list[str] = []
        try:
            if replaced:
                if mod_backup:
                    shutil.copyfile(str(mod_backup), str(dest))
            elif os.path.lexists(dest):
                try:
                    dest.unlink()
                except OSError as exc:
                    errors.append(f"remove {dest}: {exc}")
        except Exception as exc:
            errors.append(f"restore mod {dest}: {exc}")
        try:
            shutil.copyfile(str(config_backup), str(manager_config))
        except Exception as exc:
            errors.append(f"restore manager_config {manager_config}: {exc}")
        try:
            cfg_tmp_restore = str(cfg_file) + ".rollback.tmp"
            with open(cfg_tmp_restore, "wb") as fh:
                fh.write(cfg_original)
            os.replace(cfg_tmp_restore, str(cfg_file))
        except Exception as exc:
            errors.append(f"restore config {cfg_file}: {exc}")
        return errors

    cfg_tmp = str(cfg_file) + ".tmp"
    cfg_restore_tmp = str(cfg_file) + ".rollback.tmp"
    try:
        if os.path.abspath(str(mod_p)) != os.path.abspath(str(dest)):
            shutil.copyfile(str(mod_p), str(dest))
        mod_packs.write_pack(str(manager_config), mod_packs.BASE_PACK, planned_entries, select=True)

        static_cfg = dict(cfg)
        static_cfg["mode"] = "static"
        with open(cfg_tmp, "w", encoding="utf-8") as fh:
            json.dump(static_cfg, fh, indent=2)
            fh.write("\n")
        os.replace(cfg_tmp, str(cfg_file))

        _write_json_atomic(receipt_file, receipt)
    except Exception as exc:
        rollback_errors = _rollback_live_files()
        for leftover in (cfg_tmp, cfg_restore_tmp):
            try:
                if os.path.exists(leftover):
                    os.unlink(leftover)
            except OSError:
                pass
        failed = dict(receipt)
        failed.update(
            {
                "ok": False,
                "status": "failed",
                "applied": False,
                "error": str(exc),
                "rollback_errors": rollback_errors,
                "created_at_utc": created_at,
            }
        )
        try:
            _write_json_atomic(receipt_file, failed)
        except Exception:
            pass
        backup_note = f"backups: config_backup={config_backup}"
        if mod_backup:
            backup_note += f", mod_backup={mod_backup}"
        restored = (
            "restored the mod, manager_config.json and presentation config"
            if not rollback_errors
            else "rollback errors: " + "; ".join(rollback_errors)
        )
        message = (
            f"release install failed ({type(exc).__name__}: {exc}); {restored}; "
            f"{backup_note}; failed receipt: {receipt_file}"
        )
        refused_report = dict(report)
        refused_report.update(
            {
                "ok": False,
                "verdict": VERDICT_REFUSED,
                "reasons": list(report.get("reasons") or []) + [message],
            }
        )
        raise ReleaseError(message, refused_report) from exc

    result = dict(receipt)
    result.update({"applied": True, "dry_run": False, "verdict": VERDICT_PASS})
    return result


def format_check_text(report: dict[str, Any]) -> str:
    lines = [
        f"Release gate check: {report['verdict']}",
        f"  config:        {report['config_path']} (mode {report['mode']})",
        f"  mod:           {report['mod_path']} (exists {report['mod_exists']})",
        f"  sha256:        expected {report['mod_sha256_expected']} / actual {report['mod_sha256_actual']}",
        f"  acceptance:    {report['acceptance_report']} (accepted_by {report['accepted_by']}, "
        f"{report['accepted_on']}, exists {report['acceptance_report_exists']})",
        f"  preflight:     {report['preflight_verdict']}",
        f"  MMC running:   {report['mmc_running']}",
        f"  manager config:{report['manager_config']}",
        f"  Mu Base:       {mod_packs.BASE_PACK} (present {report['base_pack_present']})",
    ]
    changes = report.get("pack_changes")
    if isinstance(changes, dict):
        lines.append(
            f"  planned pack:  target entry {changes.get('entry_action')} for {changes.get('mod_entry')}; "
            f"legacy turned off {changes.get('legacy_turned_off')}; "
            f"order preserved {changes.get('order_preserved')}")
    if report["reasons"]:
        lines.append("  reasons:")
        lines.extend(f"    - {reason}" for reason in report["reasons"])
    return "\n".join(lines)


def format_install_text(result: dict[str, Any]) -> str:
    if result.get("applied"):
        status = "APPLIED"
    else:
        status = "DRY RUN (nothing modified)"
    lines = [
        f"[{status}] target={result['target_name']} pack={result['pack']}",
        f"  mod:            {result['mod_path']}",
        f"  target path:    {result['target_path']}",
        f"  config:         {result['config_path']}",
        f"  manager config: {result['manager_config']}",
        f"  version/build:  {result['version']} / {result['game_build']}",
        f"  sha256:         {result['mod_sha256']}",
        f"  preflight:      {result.get('preflight_verdict')}",
    ]
    changes = result.get("pack_changes") or {}
    lines.append(
        f"  pack changes:   {result['pack']}: target {changes.get('entry_action')} "
        f"{changes.get('mod_entry')}; legacy turned off {changes.get('legacy_turned_off')}; "
        f"other entries unchanged {changes.get('other_entries_unchanged')}; "
        f"order preserved {changes.get('order_preserved')}")
    if "entries_after" in changes:
        lines.append(f"    planned {result['pack']}: " + "|".join(
            f"{name}:{on}" for name, on in changes["entries_after"]))
    if result.get("applied"):
        lines.append(f"  config backup:  {result['config_backup']}")
        lines.append(f"  mod backup:     {result.get('mod_backup')}")
        lines.append(f"  status:         {result['status']}")
    else:
        lines.append(f"  config backup pattern: {result['config_backup_path_pattern']}")
        lines.append(f"  mod backup pattern:    {result.get('mod_backup_path_pattern')}")
        lines.append(f"  status:         {result['status']}")
    lines.append(f"  receipt:        {result['receipt_path']}")
    lines.append("  verification commands:")
    lines.extend(f"    {cmd}" for cmd in result.get("verification_commands") or [])
    lines.append("  inspect:")
    lines.extend(f"    {note}" for note in result.get("inspect_notes") or [])
    lines.append(f"  notice: {result.get('notice_text')}")
    rollback = result.get("rollback") or {}
    lines.append(f"  rollback ({rollback.get('mode')}):")
    lines.extend(f"    {step}" for step in rollback.get("steps") or [])
    return "\n".join(lines)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m tools.presentation_builder.release",
        description="Project Mu presentation release gate (Mu Base install/rollback).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_check = sub.add_parser(
        "check",
        help="Check every release gate read-only (config/acceptance/sha/preflight/MMC/planned Mu Base).",
    )
    p_check.add_argument("--mod", required=True, help="Path to the built .fbmod.")
    p_check.add_argument("--config", default=None,
                         help="Presentation config path (default: data/presentation/production.json).")
    p_check.add_argument("--json", action="store_true", help="Emit JSON report.")

    p_install = sub.add_parser(
        "install",
        help="Dry-run (default) or --apply the gated Mu Base presentation mod install.",
    )
    p_install.add_argument("--mod", required=True, help="Path to the built .fbmod.")
    p_install.add_argument("--config", required=True, help="Presentation config path.")
    p_install.add_argument("--apply", action="store_true",
                           help="Actually back up, copy, update Mu Base, write static config and receipt.")
    p_install.add_argument("--json", action="store_true", help="Emit JSON result.")
    p_install.add_argument("--receipt", default=None,
                           help="Release receipt path override (default: "
                                "data/mod_builds/mu_presentation/release_receipt.json).")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.command == "check":
        report = check_release(args.mod, args.config)
        if args.json:
            print(json.dumps(report, indent=2))
        else:
            print(format_check_text(report))
        return _exit_code_for(report)

    try:
        result = install_release(args.mod, args.config, apply=bool(args.apply),
                                 receipt_path=args.receipt)
    except ReleaseError as exc:
        report = exc.report or {}
        if args.json:
            payload = {
                "ok": False,
                "verdict": VERDICT_REFUSED,
                "error": str(exc),
                "reasons": report.get("reasons") or [str(exc)],
                "report": report,
            }
            print(json.dumps(payload, indent=2))
        else:
            print(f"release: {exc}", file=sys.stderr)
        return _exit_code_for(report) if report else EXIT_REFUSED
    except Exception as exc:
        # Never die with a bare traceback after backups exist: print the error/backup paths and
        # exit 1 (audit-cp F2).
        if args.json:
            print(json.dumps({"ok": False, "verdict": VERDICT_REFUSED,
                              "error": f"{type(exc).__name__}: {exc}"}, indent=2))
        else:
            print(f"release: {type(exc).__name__}: {exc}", file=sys.stderr)
        return EXIT_REFUSED

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(format_install_text(result))
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
