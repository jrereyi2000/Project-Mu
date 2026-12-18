"""Detection signals and transition classification.

Authoritative build identity comes from ``MmcHarness info`` (``game_build`` / ``cache_build`` /
20-byte layout ``fingerprint`` / ``ebx_readable``). Local metadata (``Madden27.exe`` size/mtime,
EA Desktop ``game_installed_version``, MMC SDK/cache files, ``manager_config.json`` hash) are
**hints only**: EA's anti-cheat launcher touches ``Madden27.exe`` without a patch (measured
2026-11-19), and the EA version string stayed the same across a real patch (2026-11-24). A bare
mtime move is classified ``TOUCH_ONLY`` and never triggers a recovery.
"""
from __future__ import annotations

import hashlib
import json
import os
import struct
from pathlib import Path

from tools.mod_update_watch import SCHEMA_VERSION, utc_now

CACHE_MAGIC = b"FROSTY\x00\x02"
ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"

STATUS_NO_BASELINE = "NO_BASELINE"
STATUS_UNCHANGED = "UNCHANGED"
STATUS_TOUCH_ONLY = "TOUCH_ONLY"
STATUS_UPDATE_HINT = "UPDATE_HINT"
STATUS_UPDATE_CONFIRMED = "UPDATE_CONFIRMED"
STATUS_LAYOUT_CHANGED = "LAYOUT_FINGERPRINT_CHANGED"
STATUS_CACHE_STALE = "CACHE_STALE"
STATUS_WRITER_BLOCKED = "WRITER_BLOCKED"
STATUS_INVALID_RECEIPT = "INVALID_RECEIPT"


def sha256_file(path, limit=None):
    h = hashlib.sha256()
    total = 0
    with open(path, "rb") as fh:
        while True:
            want = 1 << 20 if limit is None else min(1 << 20, limit - total)
            if want <= 0:
                break
            chunk = fh.read(want)
            if not chunk:
                break
            h.update(chunk)
            total += len(chunk)
    return h.hexdigest()


def file_fingerprint(path, *, hash_file=False, hash_limit=None, include_mtime=True):
    """Stat/hash a local file. Never raises: a missing file is ``exists: False``."""
    out = {"path": str(path), "exists": False, "size": None, "mtime_ns": None,
           "mtime_utc": None, "sha256": None}
    if not path:
        return out
    p = Path(path)
    try:
        st = p.stat()
        if not p.is_file():
            return out
        out.update(exists=True, size=int(st.st_size))
        if include_mtime:
            out["mtime_ns"] = int(st.st_mtime_ns)
            out["mtime_utc"] = _iso_from_ns(st.st_mtime_ns)
        if hash_file:
            try:
                out["sha256"] = sha256_file(p, limit=hash_limit)
            except OSError as exc:
                out["error"] = str(exc)
    except OSError as exc:
        out["error"] = str(exc)
    return out


def _iso_from_ns(ns):
    import datetime as dt
    try:
        return dt.datetime.fromtimestamp(ns / 1e9, dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    except (OverflowError, OSError, ValueError):
        return None


def read_cache_header(path):
    """Read the MMC cache header (magic, version, build, 20-byte layout fingerprint).

    Layout used by ``tools/mod_builder/asset_index.open_cache_stream``: magic at 0, version u32 at
    8, the zstd stream magic's offset ``start``, build u32 at ``start - 24`` and the 20-byte layout
    fingerprint at ``start - 20 .. start``. Reads at most 256 bytes; no zstd decompression.
    """
    out = {"path": str(path) if path else None, "exists": False, "magic_ok": False, "version": None,
           "build": None, "fingerprint": None, "size": None, "mtime_ns": None, "error": None}
    if not path:
        return out
    p = Path(path)
    try:
        st = p.stat()
        out.update(exists=p.is_file(), size=int(st.st_size), mtime_ns=int(st.st_mtime_ns))
        if not out["exists"]:
            return out
        with open(p, "rb") as fh:
            head = fh.read(256)
    except OSError as exc:
        out["error"] = str(exc)
        return out
    if head[:8] != CACHE_MAGIC:
        out["error"] = "not an MMC cache header (no FROSTY\\0\\x02 magic)"
        return out
    out["magic_ok"] = True
    if len(head) >= 12:
        out["version"] = struct.unpack_from("<I", head, 8)[0]
    start = head.find(ZSTD_MAGIC, 8)
    if start < 0:
        out["error"] = "no zstd stream magic in the cache header"
        return out
    if start >= 24 and len(head) >= start:
        out["build"] = struct.unpack_from("<I", head, start - 24)[0]
        out["fingerprint"] = head[start - 20:start].hex()
    return out


def read_crashlog(path):
    """MMC Mod Manager ``crashlog.txt`` summary; flags a mod-refusal message."""
    out = {"path": str(path) if path else None, "exists": False, "size": None, "mtime_ns": None,
           "refusal_detected": False, "tail": "", "error": None}
    if not path:
        return out
    p = Path(path)
    try:
        st = p.stat()
        if not p.is_file():
            return out
        out.update(exists=True, size=int(st.st_size), mtime_ns=int(st.st_mtime_ns))
        with open(p, "rb") as fh:
            fh.seek(max(0, st.st_size - 4096))
            tail = fh.read().decode("utf-8", errors="replace")
        out["tail"] = tail[-600:]
        low = tail.lower()
        out["refusal_detected"] = (
            "ensure that this mod is up to date" in low
            or "errors occurred while attempting to load" in low
            or "up to date or compatible" in low
        )
    except OSError as exc:
        out["error"] = str(exc)
    return out


def _ea_installed_version(ea_log_dir):
    if not ea_log_dir:
        return None
    try:
        from tools.presentation_builder.preflight import read_ea_installed_version
        rec = read_ea_installed_version(ea_log_dir)
    except Exception:  # noqa: BLE001 - reading metadata must never break detection
        return None
    return rec["version"] if rec else None


def collect_local_signals(
    *,
    game_dir=None,
    ea_log_dir=None,
    manager_dir=None,
    editor_dir=None,
    config_path=None,
    exe_hash=False,
    now=None,
):
    """Read local metadata only (stat/read, no process launch, no network)."""
    game_dir = str(game_dir) if game_dir else None
    exe_path = os.path.join(game_dir, "Madden27.exe") if game_dir else None
    manager_dir = str(manager_dir) if manager_dir else None
    editor_dir = str(editor_dir) if editor_dir else None
    signals = {
        "schema": SCHEMA_VERSION,
        "collected_at": now or utc_now(),
        "harness_info": None,
        "exe": file_fingerprint(exe_path, hash_file=bool(exe_hash)),
        "ea_installed_version": _ea_installed_version(ea_log_dir),
        "ea_log_dir": str(ea_log_dir) if ea_log_dir else None,
        "mmc": {
            "manager_dir": manager_dir,
            "editor_dir": editor_dir,
            "manager_sdk": file_fingerprint(
                os.path.join(manager_dir, "Profiles", "MADDEN27SDK.dll") if manager_dir else None,
                hash_file=True, hash_limit=64 << 20),
            "editor_sdk": file_fingerprint(
                os.path.join(editor_dir, "Profiles", "MADDEN27SDK.dll") if editor_dir else None,
                hash_file=True, hash_limit=64 << 20),
            "manager_cache": read_cache_header(
                os.path.join(manager_dir, "Caches", "madden27.cache") if manager_dir else None),
            "editor_cache": read_cache_header(
                os.path.join(editor_dir, "Caches", "madden27.cache") if editor_dir else None),
            "tmp_profile_sdk": file_fingerprint(
                os.path.join(manager_dir, "TmpProfiles", "MADDEN27SDK.dll") if manager_dir else None),
            "crashlog": read_crashlog(
                os.path.join(manager_dir, "crashlog.txt") if manager_dir else None),
        },
        "manager_config": file_fingerprint(config_path, hash_file=True),
    }
    return signals


MAX_BUILD_ID = 0xFFFFFFFF


def valid_build_id(value):
    """Build ids are base-10 integers in 1..0xFFFFFFFF (ASCII digits, no bool/float/sign)."""
    if isinstance(value, bool) or value is None:
        return False
    if isinstance(value, int):
        return 0 < value <= MAX_BUILD_ID
    if isinstance(value, str):
        text = value.strip()
        if not text or not text.isascii() or not text.isdigit() or len(text) > 10:
            return False
        try:
            number = int(text)
        except ValueError:
            return False
        return 0 < number <= MAX_BUILD_ID
    return False


_valid_int_field = valid_build_id


def harness_info_errors(info):
    """Validation errors for an injected ``MmcHarness info`` receipt (empty when usable)."""
    if not isinstance(info, dict):
        return ["harness info is not a JSON object"]
    errors = []
    if info.get("ok") is False:
        detail = info.get("error")
        errors.append(f"harness reported ok=false: {detail}" if detail else "harness reported ok=false")
    elif "ok" in info and info.get("ok") is not True:
        errors.append(f"harness ok is not true: {info.get('ok')!r}")
    if not _valid_int_field(info.get("game_build")):
        errors.append(f"game_build missing or invalid: {info.get('game_build')!r}")
    if info.get("cache_build") is not None and not _valid_int_field(info.get("cache_build")):
        errors.append(f"cache_build invalid: {info.get('cache_build')!r}")
    if "ebx_readable" in info and not isinstance(info.get("ebx_readable"), bool):
        errors.append(f"ebx_readable invalid: {info.get('ebx_readable')!r}")
    if info.get("fingerprint") is not None and not isinstance(info.get("fingerprint"), str):
        errors.append(f"fingerprint invalid: {info.get('fingerprint')!r}")
    return errors


def normalize_harness_info(info):
    """Pick the fields the watcher relies on from an ``MmcHarness info`` JSON object."""
    if not isinstance(info, dict):
        msg = "harness info is not a JSON object"
        return {"ok": False, "error": msg, "_errors": [msg]}
    out = dict(info)
    errors = harness_info_errors(info)
    for key in ("game_build", "cache_build"):
        value = out.get(key)
        try:
            out[key] = int(value) if value is not None and _valid_int_field(value) else None
        except (TypeError, ValueError):
            out[key] = None
    if isinstance(out.get("fingerprint"), str):
        out["fingerprint"] = out["fingerprint"].strip().lower() or None
    out["ebx_readable"] = out.get("ebx_readable")
    if errors:
        out["_errors"] = errors
    else:
        out.pop("_errors", None)
    return out


def merge_signals(signals, harness_info=None):
    """Merge an injected ``MmcHarness info`` dict/JSON file into local signals."""
    merged = json.loads(json.dumps(signals))
    if isinstance(harness_info, (str, os.PathLike)):
        path = Path(harness_info)
        try:
            harness_info = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            msg = f"{path}: {exc}"
            merged["harness_info_error"] = msg
            merged["harness_info"] = {"ok": False, "error": msg, "_errors": [msg]}
            return merged
    if harness_info is not None:
        norm = normalize_harness_info(harness_info)
        merged["harness_info"] = norm
        if (norm or {}).get("_errors"):
            merged["harness_info_error"] = "; ".join(norm["_errors"])
    return merged


def baseline_from_signals(signals, *, source=None, now=None):
    """Build a baseline state record from a signals snapshot (harness info wins over local hints)."""
    raw_harness = signals.get("harness_info")
    harness = {}
    if isinstance(raw_harness, dict):
        raw_errors = raw_harness.get("_errors")
        if raw_errors is None:
            raw_errors = harness_info_errors(raw_harness)
        if not raw_errors:
            harness = raw_harness
    mmc = signals.get("mmc") or {}
    cache = mmc.get("manager_cache") or mmc.get("editor_cache") or {}
    cache_build_raw = cache.get("build")
    cache_valid = valid_build_id(cache_build_raw)
    game_build = harness.get("game_build")
    if game_build is None and cache_valid:
        game_build = cache_build_raw
    cache_build = harness.get("cache_build")
    if cache_build is None and cache_valid:
        cache_build = cache_build_raw
    fingerprint = harness.get("fingerprint") or (cache.get("fingerprint") if cache_valid else None)
    src = source or ("harness_info" if harness.get("game_build") is not None else "local_metadata")
    return {
        "game_build": game_build,
        "cache_build": cache_build,
        "fingerprint": fingerprint,
        "ebx_readable": harness.get("ebx_readable"),
        "ebx_count": harness.get("ebx_count"),
        "key_source": harness.get("key_source"),
        "editor_version": harness.get("editor_version"),
        "ea_installed_version": signals.get("ea_installed_version"),
        "exe": {k: (signals.get("exe") or {}).get(k) for k in ("size", "mtime_ns", "sha256")},
        "mmc": {
            "manager_sdk": _fp_brief((mmc.get("manager_sdk") or {})),
            "editor_sdk": _fp_brief((mmc.get("editor_sdk") or {})),
            "manager_cache": _cache_brief(mmc.get("manager_cache") or {}),
            "editor_cache": _cache_brief(mmc.get("editor_cache") or {}),
            "tmp_profile_sdk": _fp_brief((mmc.get("tmp_profile_sdk") or {})),
            "crashlog": _crash_brief(mmc.get("crashlog") or {}),
        },
        "manager_config": {"size": (signals.get("manager_config") or {}).get("size"),
                           "sha256": (signals.get("manager_config") or {}).get("sha256")},
        "recorded_at": now or utc_now(),
        "source": src,
    }


def _fp_brief(fp):
    return {"exists": fp.get("exists"), "size": fp.get("size"), "sha256": fp.get("sha256")}


def _cache_brief(c):
    return {"exists": c.get("exists"), "build": c.get("build"),
            "fingerprint": c.get("fingerprint"), "size": c.get("size")}


def _crash_brief(c):
    return {"exists": c.get("exists"), "size": c.get("size"), "mtime_ns": c.get("mtime_ns")}


def _exe_changes(cur_exe, base_exe):
    cur = cur_exe or {}
    base = base_exe or {}
    out = []
    if cur.get("exists") and base.get("size") is not None and cur.get("size") != base.get("size"):
        out.append("exe_size_changed")
    if cur.get("exists") and base.get("mtime_ns") is not None and cur.get("mtime_ns") != base.get("mtime_ns"):
        out.append("exe_mtime_changed")
    if cur.get("sha256") and base.get("sha256") and cur.get("sha256") != base.get("sha256"):
        out.append("exe_hash_changed")
    return out


def _local_hints(signals, baseline):
    hints = []
    mmc = signals.get("mmc") or {}
    bmmc = baseline.get("mmc") or {}
    hints += _exe_changes(signals.get("exe"), baseline.get("exe"))
    ea = signals.get("ea_installed_version")
    if ea and baseline.get("ea_installed_version") and ea != baseline.get("ea_installed_version"):
        hints.append("ea_installed_version_changed")
    for key in ("manager_sdk", "editor_sdk", "tmp_profile_sdk"):
        cur = _fp_brief(mmc.get(key) or {})
        base = bmmc.get(key) or {}
        if cur.get("exists") and base.get("exists"):
            if cur.get("sha256") and base.get("sha256"):
                if cur.get("sha256") != base.get("sha256"):
                    hints.append(f"{key}_changed")
            elif cur.get("size") != base.get("size"):
                hints.append(f"{key}_changed")
    for key in ("manager_cache", "editor_cache"):
        cur = _cache_brief(mmc.get(key) or {})
        base = bmmc.get(key) or {}
        if cur.get("exists") and base.get("exists"):
            if cur.get("build") is not None and base.get("build") is not None \
                    and cur.get("build") != base.get("build"):
                hints.append(f"{key}_build_changed")
            elif cur.get("fingerprint") and base.get("fingerprint") \
                    and cur.get("fingerprint") != base.get("fingerprint"):
                hints.append(f"{key}_fingerprint_changed")
    cfg = signals.get("manager_config") or {}
    bcfg = baseline.get("manager_config") or {}
    if cfg.get("sha256") and bcfg.get("sha256") and cfg.get("sha256") != bcfg.get("sha256"):
        hints.append("manager_config_changed")
    crash = (mmc.get("crashlog") or {})
    bcrash = bmmc.get("crashlog") or {}
    if crash.get("refusal_detected") and crash.get("mtime_ns") and (
            bcrash.get("mtime_ns") is None or crash.get("mtime_ns") != bcrash.get("mtime_ns")):
        hints.append("crashlog_mod_refusal")
    # de-duplicate while keeping order
    seen, ordered = set(), []
    for h in hints:
        if h not in seen:
            seen.add(h)
            ordered.append(h)
    return ordered


def classify(signals, baseline):
    """Compare a signals snapshot to the baseline -> status, reasons, hints, new build fields."""
    if not baseline:
        return {"status": STATUS_NO_BASELINE, "reasons": ["no baseline recorded; run init"],
                "hints": [], "authoritative": False, "game_build": None, "cache_build": None,
                "fingerprint": None, "installed_verdict": None}
    harness = signals.get("harness_info")
    hints = _local_hints(signals, baseline)
    base_build = baseline.get("game_build")
    base_cache = baseline.get("cache_build")
    base_fp = baseline.get("fingerprint")
    new_build = harness.get("game_build") if harness else None
    cache_build = harness.get("cache_build") if harness else None
    fingerprint = harness.get("fingerprint") if harness else None
    if harness:
        reasons = []
        receipt_errors = harness.get("_errors")
        if receipt_errors is None:
            receipt_errors = harness_info_errors(harness)
        if receipt_errors:
            text = "; ".join(str(e) for e in receipt_errors)
            low = text.lower()
            if "timed out" in low or "timeout" in low or "cache processing" in low:
                return {"status": STATUS_CACHE_STALE,
                        "reasons": [f"harness info unavailable (cache processing): {text}"],
                        "hints": hints, "authoritative": False, "game_build": None,
                        "cache_build": None, "fingerprint": None, "installed_verdict": None,
                        "receipt_errors": list(receipt_errors)}
            return {"status": STATUS_INVALID_RECEIPT,
                    "reasons": [f"invalid harness receipt: {text}"],
                    "hints": hints, "authoritative": False, "game_build": None,
                    "cache_build": None, "fingerprint": None, "installed_verdict": None,
                    "receipt_errors": list(receipt_errors)}
        if harness.get("ok") is False:
            return {"status": STATUS_INVALID_RECEIPT,
                    "reasons": [f"harness info failed: {harness.get('error') or 'ok=false'}"],
                    "hints": hints, "authoritative": False, "game_build": None, "cache_build": None,
                    "fingerprint": None, "installed_verdict": None}
        if harness.get("ebx_readable") is not True:
            return {"status": STATUS_WRITER_BLOCKED,
                    "reasons": [f"ebx_readable is {harness.get('ebx_readable')!r}"],
                    "hints": hints, "authoritative": True, "game_build": new_build,
                    "cache_build": cache_build, "fingerprint": fingerprint,
                    "installed_verdict": None}
        if new_build is not None and base_build is not None and new_build != base_build:
            reasons.append(f"game_build moved {base_build} -> {new_build}")
            if cache_build is not None and cache_build != new_build:
                reasons.append(f"cache_build {cache_build} != game_build {new_build} (MMC cache stale)")
            if fingerprint and base_fp and fingerprint != base_fp:
                reasons.append("layout fingerprint moved")
            return {"status": STATUS_UPDATE_CONFIRMED, "reasons": reasons, "hints": hints,
                    "authoritative": True, "game_build": new_build, "cache_build": cache_build,
                    "fingerprint": fingerprint, "installed_verdict": None}
        if new_build is not None and base_build is None:
            reasons.append(f"harness reports build {new_build} (baseline had no build)")
            return {"status": STATUS_UPDATE_CONFIRMED, "reasons": reasons, "hints": hints,
                    "authoritative": True, "game_build": new_build, "cache_build": cache_build,
                    "fingerprint": fingerprint, "installed_verdict": None}
        if cache_build is not None and new_build is not None and cache_build != new_build:
            return {"status": STATUS_CACHE_STALE,
                    "reasons": [f"cache_build {cache_build} != game_build {new_build}"],
                    "hints": hints, "authoritative": True, "game_build": new_build,
                    "cache_build": cache_build, "fingerprint": fingerprint,
                    "installed_verdict": None}
        if fingerprint and base_fp and fingerprint != base_fp:
            return {"status": STATUS_LAYOUT_CHANGED,
                    "reasons": [f"layout fingerprint moved {base_fp[:16]}… -> {fingerprint[:16]}…"],
                    "hints": hints, "authoritative": True, "game_build": new_build,
                    "cache_build": cache_build, "fingerprint": fingerprint,
                    "installed_verdict": None}
        # authoritative build matches; local hints are noise/hints only.
        if hints == ["exe_mtime_changed"]:
            return {"status": STATUS_TOUCH_ONLY,
                    "reasons": ["Madden27.exe mtime moved but harness build is unchanged (EA launcher touch)"],
                    "hints": hints, "authoritative": True, "game_build": new_build,
                    "cache_build": cache_build, "fingerprint": fingerprint,
                    "installed_verdict": None}
        return {"status": STATUS_UNCHANGED,
                "reasons": ["harness game_build matches baseline"] + (["ignored local hints: " + ", ".join(hints)] if hints else []),
                "hints": hints, "authoritative": True, "game_build": new_build,
                "cache_build": cache_build, "fingerprint": fingerprint,
                "installed_verdict": None}
    # No harness receipt yet: local hints only, never an authoritative update.
    if not hints:
        return {"status": STATUS_UNCHANGED, "reasons": ["no local metadata moved"],
                "hints": [], "authoritative": False, "game_build": None, "cache_build": None,
                "fingerprint": None, "installed_verdict": None}
    only_touch = hints == ["exe_mtime_changed"]
    if only_touch:
        return {"status": STATUS_TOUCH_ONLY,
                "reasons": ["Madden27.exe mtime moved with the same size and no other marker "
                            "(EA launcher touch; needs harness confirmation only if other signals move)"],
                "hints": hints, "authoritative": False, "game_build": None, "cache_build": None,
                "fingerprint": None, "installed_verdict": None}
    return {"status": STATUS_UPDATE_HINT,
            "reasons": [f"local hint(s) moved: {', '.join(hints)}; MmcHarness info confirmation needed"],
            "hints": hints, "authoritative": False, "game_build": None, "cache_build": None,
            "fingerprint": None, "installed_verdict": None}


def signals_summary(signals):
    """Compact JSON-safe view of a signals snapshot for reports/state."""
    harness = signals.get("harness_info")
    mmc = signals.get("mmc") or {}
    return {
        "collected_at": signals.get("collected_at"),
        "game_build": (harness or {}).get("game_build") or (mmc.get("manager_cache") or {}).get("build"),
        "cache_build": (harness or {}).get("cache_build") or (mmc.get("manager_cache") or {}).get("build"),
        "fingerprint": (harness or {}).get("fingerprint") or (mmc.get("manager_cache") or {}).get("fingerprint"),
        "ebx_readable": (harness or {}).get("ebx_readable"),
        "harness_info_present": bool(harness),
        "exe": {k: (signals.get("exe") or {}).get(k) for k in ("exists", "size", "mtime_ns", "sha256")},
        "ea_installed_version": signals.get("ea_installed_version"),
        "manager_config_sha256": (signals.get("manager_config") or {}).get("sha256"),
        "crashlog_refusal_detected": ((mmc.get("crashlog") or {}).get("refusal_detected")),
    }
