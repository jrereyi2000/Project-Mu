"""Update-resilience build-stamp and layout-fingerprint preflight for Mu presentation mods.

Compares a built ``.fbmod`` header (``game_version`` and 20-byte ``header_hash`` via
``tools.fbmod_inspect.parse_fbmod``) against live game metadata from ``MmcHarness.exe info``
(or an injected JSON/dict receipt) plus optional Windows install markers (``Madden27.exe``
mtime and newest ``EADesktop*.log`` ``game_installed_version``, per
``docs/reference/MADDEN_FAILURES.md`` §6).

Verdicts and exit codes:
    MATCH          (0): mod, game, and cache builds match; fingerprints match; ebx_readable is True;
                        and no supplied EA version / Madden27.exe mtime drift.
    NO_GAME_DATA   (1): missing/unreadable .fbmod or unavailable MmcHarness info.
    STALE_MOD      (2): mod game_version != game_build or mod header_hash != fingerprint.
    CACHE_STALE    (2): cache_build != game_build (or cache metadata missing), or EA Desktop log
                        game_installed_version / Madden27.exe mtime drifted from expected baseline.
    WRITER_BLOCKED (3): info["ebx_readable"] is not True (initfs key/readability missing).

CLI:
    python3 -m tools.presentation_builder.preflight --mod <fbmod>
        [--info-json <path>] [--ea-log-dir <dir>] [--madden-exe <path>]
        [--expected-installed-version <ver>] [--expected-exe-mtime <ts>] [--json]
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import struct
import sys
from typing import Any, Callable

from tools.fbmod_inspect import parse_fbmod
from tools.mod_builder import harness as mod_harness

VERDICT_MATCH = "MATCH"
VERDICT_NO_GAME_DATA = "NO_GAME_DATA"
VERDICT_STALE_MOD = "STALE_MOD"
VERDICT_CACHE_STALE = "CACHE_STALE"
VERDICT_WRITER_BLOCKED = "WRITER_BLOCKED"

EXIT_CODES: dict[str, int] = {
    VERDICT_MATCH: 0,
    VERDICT_NO_GAME_DATA: 1,
    VERDICT_STALE_MOD: 2,
    VERDICT_CACHE_STALE: 2,
    VERDICT_WRITER_BLOCKED: 3,
}

REBUILD_CMD = "python3 -m tools.presentation_builder build"

# EA Desktop telemetry events that carry `game_installed_version` (MADDEN_FAILURES.md §6).
EA_VERSION_EVENTS: tuple[str, ...] = (
    "game.sess.exit",
    "title_close",
    "game.cloud.strt",
)
EA_LOG_GLOB = "EADesktop*.log"
_EA_INSTALLED_VERSION_RE = re.compile(r'"game_installed_version"\s*:\s*"([^"]+)"')
_MTIME_TOLERANCE_S = 0.5


def _norm_hex(value: Any) -> str | None:
    if value is None:
        return None
    s = str(value).strip().lower()
    return s or None


def _coerce_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _parse_mtime_value(value: float | int | str | None) -> float | None:
    """Parse an expected mtime given as Unix epoch seconds or ISO-8601 timestamp."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        pass
    iso = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
    try:
        dt = datetime.fromisoformat(iso)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _format_utc(timestamp: float | None) -> str | None:
    if timestamp is None:
        return None
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat().replace("+00:00", "Z")


def _find_json_key(obj: Any, target: str) -> str | None:
    """Recursively find the first non-empty string value for `target` in parsed JSON."""
    if isinstance(obj, dict):
        if target in obj and isinstance(obj[target], str) and obj[target].strip():
            return obj[target].strip()
        for value in obj.values():
            found = _find_json_key(value, target)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for item in obj:
            found = _find_json_key(item, target)
            if found is not None:
                return found
    return None


def _extract_version_from_line(line: str) -> tuple[str, str] | None:
    """Extract `(installed_version, event_name)` from one EA Desktop log line, or None."""
    if "game_installed_version" not in line:
        return None
    matched_event = next((ev for ev in EA_VERSION_EVENTS if ev in line), None)
    if matched_event is None:
        return None

    decoder = json.JSONDecoder()
    pos = 0
    while True:
        brace = line.find("{", pos)
        if brace < 0:
            break
        try:
            parsed, end = decoder.raw_decode(line, brace)
        except json.JSONDecodeError:
            pos = brace + 1
            continue
        version = _find_json_key(parsed, "game_installed_version")
        if version is not None:
            return version, matched_event
        pos = max(end, brace + 1)

    match = _EA_INSTALLED_VERSION_RE.search(line)
    if match:
        version = match.group(1).strip()
        if version:
            return version, matched_event
    return None


def read_ea_installed_version(log_dir: str | os.PathLike[str] | None) -> dict[str, str] | None:
    """Read the newest ``game_installed_version`` marker from ``EADesktop*.log``.

    Scans ``EADesktop*.log`` files in ``log_dir`` (or a single log file if passed directly)
    newest-mtime first, taking the last matching ``game.sess.exit`` / ``title_close`` /
    ``game.cloud.strt`` JSON line. Returns ``{"version", "event", "file"}`` or ``None``.
    """
    if log_dir is None:
        return None
    root = Path(log_dir)
    candidates: list[Path] = []
    try:
        if root.is_file():
            candidates = [root]
        elif root.is_dir():
            sized: list[tuple[float, str, Path]] = []
            for path in root.glob(EA_LOG_GLOB):
                try:
                    if path.is_file():
                        sized.append((path.stat().st_mtime, path.name, path))
                except OSError:
                    continue
            sized.sort(key=lambda item: (item[0], item[1]), reverse=True)
            candidates = [item[2] for item in sized]
        else:
            return None
    except OSError:
        return None

    for path in candidates:
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in reversed(lines):
            found = _extract_version_from_line(line)
            if found is not None:
                version, event = found
                return {"version": version, "event": event, "file": str(path)}
    return None


def parse_ea_installed_version(log_dir: str | os.PathLike[str] | None) -> str | None:
    """Return the latest ``game_installed_version`` string from ``EADesktop*.log``, or ``None``."""
    rec = read_ea_installed_version(log_dir)
    return rec["version"] if rec is not None else None


def _read_mod_summary(mod_path: str | os.PathLike[str] | None) -> tuple[dict[str, Any] | None, str | None]:
    if mod_path is None:
        return None, "mod path was not provided"
    path = Path(mod_path)
    if not path.is_file():
        return None, f"mod file not found: {path}"
    try:
        parsed = parse_fbmod(path)
    except (OSError, ValueError, struct.error, IndexError) as exc:
        return None, f"failed to parse .fbmod '{path}': {exc}"

    resources = parsed.get("resources") or []
    legacy_collectors = sum(
        1 for res in resources if str(res.get("user_data") or "").startswith("legacy;Collector")
    )
    return {
        "path": str(path),
        "title": parsed.get("title", ""),
        "version": parsed.get("version", ""),
        "profile": parsed.get("profile", ""),
        "format": parsed.get("format"),
        "game_version": _coerce_int(parsed.get("game_version")),
        "header_hash": _norm_hex(parsed.get("header_hash")),
        "resource_count": len(resources),
        "legacy_collector_count": legacy_collectors,
    }, None


def _obtain_info(
    info: dict[str, Any] | None,
    info_json: str | os.PathLike[str] | None,
    info_runner: Callable[[], dict[str, Any]] | None,
) -> tuple[dict[str, Any] | None, str | None]:
    if info is not None:
        if not isinstance(info, dict):
            return None, "injected info must be a dict"
        return info, None
    if info_json is not None:
        path = Path(info_json)
        if not path.is_file():
            return None, f"info JSON not found: {path}"
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            return None, f"failed to read info JSON '{path}': {exc}"
        if not isinstance(loaded, dict):
            return None, f"info JSON '{path}' did not contain a JSON object"
        return loaded, None
    runner = info_runner or (lambda: mod_harness.run(["info"]))
    try:
        result = runner()
    except (mod_harness.HarnessError, OSError, ValueError) as exc:
        return None, f"MmcHarness info unavailable: {exc}"
    if not isinstance(result, dict):
        return None, "MmcHarness info returned non-dict output"
    return result, None


def _read_markers(
    madden_exe: str | os.PathLike[str] | None,
    ea_log_dir: str | os.PathLike[str] | None,
    expected_installed_version: str | None,
    expected_exe_mtime: float | int | str | None,
) -> dict[str, Any]:
    exe_mtime: float | None = None
    exe_path_str = str(madden_exe) if madden_exe is not None else None
    if madden_exe is not None:
        exe_path = Path(madden_exe)
        try:
            if exe_path.is_file():
                exe_mtime = float(exe_path.stat().st_mtime)
        except OSError:
            exe_mtime = None

    expected_mtime_num = _parse_mtime_value(expected_exe_mtime)
    exe_mtime_drifted: bool | None = None
    if exe_mtime is not None and expected_mtime_num is not None:
        exe_mtime_drifted = abs(exe_mtime - expected_mtime_num) > _MTIME_TOLERANCE_S

    ea_rec = read_ea_installed_version(ea_log_dir)
    installed_version = ea_rec["version"] if ea_rec is not None else None
    expected_ver_norm = expected_installed_version.strip() if isinstance(expected_installed_version, str) and expected_installed_version.strip() else None
    installed_version_drifted: bool | None = None
    if installed_version is not None and expected_ver_norm is not None:
        installed_version_drifted = installed_version != expected_ver_norm

    return {
        "madden_exe": exe_path_str,
        "exe_mtime": exe_mtime,
        "exe_mtime_utc": _format_utc(exe_mtime),
        "expected_exe_mtime": expected_mtime_num,
        "exe_mtime_drifted": exe_mtime_drifted,
        "ea_log_dir": str(ea_log_dir) if ea_log_dir is not None else None,
        "ea_log_file": ea_rec["file"] if ea_rec is not None else None,
        "ea_log_event": ea_rec["event"] if ea_rec is not None else None,
        "installed_version": installed_version,
        "expected_installed_version": expected_ver_norm,
        "installed_version_drifted": installed_version_drifted,
    }


def _make_result(
    verdict: str,
    reasons: list[str],
    action: str | None,
    mod_summary: dict[str, Any] | None,
    game_summary: dict[str, Any] | None,
    markers: dict[str, Any],
) -> dict[str, Any]:
    return {
        "verdict": verdict,
        "ok": verdict == VERDICT_MATCH,
        "exit_code": EXIT_CODES[verdict],
        "reasons": reasons,
        "action": action,
        "rebuild_command": REBUILD_CMD if verdict in (VERDICT_STALE_MOD, VERDICT_CACHE_STALE) else None,
        "mod": mod_summary,
        "game": game_summary,
        "markers": markers,
    }


def check_stamp(
    mod_path: str | os.PathLike[str],
    info: dict[str, Any] | None = None,
    madden_exe: str | os.PathLike[str] | None = None,
    ea_log_dir: str | os.PathLike[str] | None = None,
    expected_installed_version: str | None = None,
    expected_exe_mtime: float | int | str | None = None,
    *,
    info_json: str | os.PathLike[str] | None = None,
    info_runner: Callable[[], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Compare a built ``.fbmod`` build stamp & fingerprint against live game/cache metadata."""
    markers = _read_markers(madden_exe, ea_log_dir, expected_installed_version, expected_exe_mtime)
    mod_summary, mod_err = _read_mod_summary(mod_path)
    if mod_err is not None:
        return _make_result(
            VERDICT_NO_GAME_DATA,
            [mod_err],
            f"Provide an existing .fbmod or build one with: {REBUILD_CMD}",
            mod_summary,
            None,
            markers,
        )

    raw_info, info_err = _obtain_info(info, info_json, info_runner)
    if info_err is not None or raw_info is None:
        return _make_result(
            VERDICT_NO_GAME_DATA,
            [info_err or "game info unavailable"],
            "Verify MmcHarness.exe and Madden 27 game files (or pass --info-json).",
            mod_summary,
            None,
            markers,
        )

    if raw_info.get("ok") is False:
        err = raw_info.get("error") or "MmcHarness info reported ok=false"
        return _make_result(
            VERDICT_NO_GAME_DATA,
            [str(err)],
            "Verify MmcHarness.exe and Madden 27 game files (or pass --info-json).",
            mod_summary,
            None,
            markers,
        )

    game_build = _coerce_int(raw_info.get("game_build"))
    cache_build = _coerce_int(raw_info.get("cache_build"))
    fingerprint = _norm_hex(raw_info.get("fingerprint"))
    ebx_readable = raw_info.get("ebx_readable")

    game_summary = {
        "game_build": game_build,
        "cache_build": cache_build,
        "fingerprint": fingerprint,
        "ebx_readable": ebx_readable,
        "key_source": raw_info.get("key_source"),
        "editor_version": raw_info.get("editor_version"),
        "game_dir": raw_info.get("game_dir"),
        "profile": raw_info.get("profile"),
    }

    if game_build is None:
        return _make_result(
            VERDICT_NO_GAME_DATA,
            ["info payload missing game_build"],
            "Run MmcHarness.exe info against a valid Madden 27 installation.",
            mod_summary,
            game_summary,
            markers,
        )

    # 1. Initfs / EBX writer readability check.
    if ebx_readable is not True:
        return _make_result(
            VERDICT_WRITER_BLOCKED,
            [f"ebx_readable is {ebx_readable!r} (initfs key missing or game EBX unreadable)"],
            "Verify MU_MMC_EDITOR_DIR / initfs key (MU_MMC_KEY_FILE) so MmcHarness info reports ebx_readable=true.",
            mod_summary,
            game_summary,
            markers,
        )

    # 2. Cache staleness / install-marker drift check (must refresh MMC cache before rebuilding).
    cache_reasons: list[str] = []
    if cache_build is None:
        cache_reasons.append("info payload missing cache_build (madden27.cache not built)")
    elif cache_build != game_build:
        cache_reasons.append(f"MMC cache_build {cache_build} != live game_build {game_build}")

    if fingerprint is None:
        cache_reasons.append("info payload missing 20-byte layout fingerprint (madden27.cache not built)")

    if markers["installed_version_drifted"] is True:
        cache_reasons.append(
            f"EADesktop.log game_installed_version {markers['installed_version']!r} "
            f"drifted from expected {markers['expected_installed_version']!r} "
            f"(cache_build still reports {cache_build})"
        )

    if markers["exe_mtime_drifted"] is True:
        cache_reasons.append(
            f"Madden27.exe mtime {markers['exe_mtime_utc']} ({markers['exe_mtime']:.0f}) "
            f"drifted from expected {_format_utc(markers['expected_exe_mtime'])} "
            f"({markers['expected_exe_mtime']:.0f}) (cache_build still reports {cache_build})"
        )

    # 3. Mod build-stamp & layout fingerprint check.
    mod_reasons: list[str] = []
    assert mod_summary is not None
    if mod_summary["game_version"] != game_build:
        mod_reasons.append(
            f"mod game_version {mod_summary['game_version']} != live game_build {game_build}"
        )
    if fingerprint is not None and mod_summary["header_hash"] != fingerprint:
        mod_reasons.append(
            f"mod header_hash {mod_summary['header_hash']} != live fingerprint {fingerprint}"
        )

    if cache_reasons:
        return _make_result(
            VERDICT_CACHE_STALE,
            cache_reasons + mod_reasons,
            f"Refresh MMC Editor cache (madden27.cache), then rebuild with: {REBUILD_CMD}",
            mod_summary,
            game_summary,
            markers,
        )

    if mod_reasons:
        return _make_result(
            VERDICT_STALE_MOD,
            mod_reasons,
            f"Rebuild presentation mod for build {game_build}: {REBUILD_CMD}",
            mod_summary,
            game_summary,
            markers,
        )

    return _make_result(
        VERDICT_MATCH,
        [],
        None,
        mod_summary,
        game_summary,
        markers,
    )


def format_report(result: dict[str, Any]) -> str:
    """Human-readable summary for CLI output."""
    lines = [f"verdict: {result['verdict']} (exit {result['exit_code']})"]
    mod = result.get("mod")
    if mod:
        lines.append(
            f"  mod: {mod['title'] or Path(mod['path']).name} {mod['version']} "
            f"(build {mod['game_version']}, hash {mod['header_hash']}, "
            f"{mod['resource_count']} resources)"
        )
    game = result.get("game")
    if game:
        lines.append(
            f"  game: build {game['game_build']}, cache {game['cache_build']}, "
            f"fingerprint {game['fingerprint']}, ebx_readable={game['ebx_readable']}"
        )
    markers = result.get("markers") or {}
    if markers.get("installed_version") or markers.get("exe_mtime_utc"):
        parts: list[str] = []
        if markers.get("installed_version"):
            parts.append(f"EA installed_version={markers['installed_version']}")
        if markers.get("exe_mtime_utc"):
            parts.append(f"Madden27.exe mtime={markers['exe_mtime_utc']}")
        lines.append("  markers: " + ", ".join(parts))
    for reason in result.get("reasons") or []:
        lines.append(f"  reason: {reason}")
    if result.get("action"):
        lines.append(f"  action: {result['action']}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 -m tools.presentation_builder.preflight",
        description="Verify .fbmod build stamp and layout fingerprint against live Madden 27 metadata.",
    )
    parser.add_argument("--mod", required=True, help="Path to the built .fbmod file.")
    parser.add_argument("--info-json", default=None, help="Path to cached MmcHarness info JSON.")
    parser.add_argument("--ea-log-dir", default=None, help="Directory containing EADesktop*.log files.")
    parser.add_argument("--madden-exe", default=None, help="Path to Madden27.exe for mtime check.")
    parser.add_argument(
        "--expected-installed-version",
        default=None,
        help="Last known good EA game_installed_version (e.g. v-1.0.141.28472).",
    )
    parser.add_argument(
        "--expected-exe-mtime",
        default=None,
        help="Last known good Madden27.exe mtime (Unix epoch seconds or ISO-8601 UTC).",
    )
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON to stdout.")
    args = parser.parse_args(argv)

    result = check_stamp(
        mod_path=args.mod,
        info_json=args.info_json,
        madden_exe=args.madden_exe,
        ea_log_dir=args.ea_log_dir,
        expected_installed_version=args.expected_installed_version,
        expected_exe_mtime=args.expected_exe_mtime,
    )
    if args.json:
        json.dump(result, sys.stdout, indent=2)
        sys.stdout.write("\n")
    else:
        print(format_report(result))
    return int(result["exit_code"])


if __name__ == "__main__":
    raise SystemExit(main())
