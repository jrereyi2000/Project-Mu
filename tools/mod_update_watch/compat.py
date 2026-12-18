"""Mod compatibility audit across MMC packs (offline, read-only).

Reads ``manager_config.json`` packs, parses each enabled ``.fbmod`` header with
``tools.fbmod_inspect.parse_fbmod`` (no decryption), and flags:

* ``STALE_BUILD`` — header ``game_version`` differs from the target build;
* ``LEGACY_REBUILD_REQUIRED`` — a legacy-file mod (``legacy-replace`` / ``legacy;Collector``
  chunk) was built for another build. A patch can re-issue collector GUIDs, and Frosty refuses
  the pack at apply (``MOD_BUILDING.md`` §8);
* ``LEGACY_COLLECTOR_STALE`` — a collector chunk GUID disagrees with an expected new-build GUID;
* ``MISSING_TARGET`` — a non-added ``ebx``/``res``/``chunk`` target is absent from an optional
  asset listing (JSON or the offline ``asset_index`` SQLite cache);
* ``MISSING_FILE`` / ``UNREADABLE`` — the enabled mod file is missing or its header cannot parse.

No asset listing is required: without one, target presence is reported ``UNCHECKED`` and the
audit still flags header/legacy staleness. Nothing here writes a mod, pack or config.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from pathlib import Path

from tools import fbmod_inspect

GAME_PROFILE = "Madden27"
MU_PREFIX = "Mu_"
LISTING_KINDS = ("ebx", "res", "chunk", "legacy", "bundle", "any")
_COLLECTOR_RE = re.compile(r"legacy;Collector(?:\s*\(([^)]*)\))?", re.I)


class ManifestError(ValueError):
    """Manager config or pack string could not be read."""


def load_manager_config(path):
    try:
        with open(path, encoding="utf-8-sig") as fh:
            cfg = json.load(fh)
    except (OSError, ValueError) as exc:
        raise ManifestError(f"cannot read manager_config {path}: {exc}") from exc
    if not isinstance(cfg, dict) or not isinstance(cfg.get("Games"), dict):
        raise ManifestError(f"{path}: not an MMC manager_config JSON")
    game = cfg["Games"].get(GAME_PROFILE)
    if not isinstance(game, dict):
        raise ManifestError(f"{path}: no Games.{GAME_PROFILE} block")
    return cfg


def game_block(cfg):
    return cfg["Games"][GAME_PROFILE]


def packs(cfg):
    out = game_block(cfg).get("Packs") or {}
    if not isinstance(out, dict):
        raise ManifestError("Games.Madden27.Packs is not an object")
    return out


def selected_pack(cfg):
    return (game_block(cfg).get("Options") or {}).get("SelectedPack")


def parse_pack(text):
    """[(file, enabled)] from 'a.fbmod:True|b.fbmod:False' (lowest priority first)."""
    out = []
    for item in filter(None, (text or "").split("|")):
        name, _, flag = item.rpartition(":")
        out.append((name, flag == "True"))
    return out


def format_pack(entries):
    return "|".join(f"{name}:{on}" for name, on in entries)


def config_file_fingerprint(path):
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


def _normalize_guid(value):
    return str(value or "").strip().lower().replace("-", "")


def _collector_label(user_data):
    m = _COLLECTOR_RE.search(user_data or "")
    label = (m.group(1) if m and m.group(1) else "").strip()
    return label or "Collector"


def _collector_key_matches(label, expected):
    """Look up expected collector GUID by full label or its last path segment."""
    if not isinstance(expected, dict):
        return None
    if label in expected:
        return expected[label]
    tail = label.rstrip("/").rsplit("/", 1)[-1]
    for k, v in expected.items():
        if str(k).rstrip("/").rsplit("/", 1)[-1] == tail:
            return v
    return None


def _target_record(res):
    """Whether a resource is a *replaced* (non-added) target in the vanilla build."""
    if res.get("type") in ("embedded", "bundle", "fsfile"):
        return False
    if res.get("index") == -1:
        return False
    flags = int(res.get("flags") or 0)
    return not bool(flags & 0x08)


def audit_mod_bytes(data, *, mod_name, new_build, listing=None, expected_collectors=None):
    """Audit one .fbmod from bytes (also used for fixture paths)."""
    out = {
        "name": mod_name,
        "mu_owned": str(mod_name).startswith(MU_PREFIX),
        "verdict": "OK",
        "issues": [],
        "missing": {},
        "targets": {"ebx": 0, "res": 0, "chunk": 0, "legacy": 0},
        "target_presence": "UNCHECKED",
        "game_version": None,
        "header_hash": None,
        "title": None,
        "version": None,
        "resource_count": 0,
        "legacy_collectors": [],
        "legacy_files": [],
        "file_size": None,
    }
    try:
        mod = fbmod_inspect.parse_fbmod(data)
    except Exception as exc:  # noqa: BLE001 - header parse errors are reported, never raised
        out["verdict"] = "UNREADABLE"
        out["issues"].append({"code": "UNREADABLE", "detail": str(exc)})
        return out
    out.update(
        game_version=mod.get("game_version"),
        header_hash=mod.get("header_hash"),
        title=mod.get("title"),
        version=mod.get("version"),
        resource_count=len(mod.get("resources") or []),
        file_size=mod.get("file_size"),
    )
    collectors = []
    legacy_files = []
    targets = {"ebx": set(), "res": set(), "chunk": set(), "legacy": set()}
    for res in mod.get("resources") or []:
        ud = res.get("user_data") or ""
        if res.get("type") == "chunk" and ud.lower().startswith("legacy;collector"):
            collectors.append({"label": _collector_label(ud),
                               "chunk_guid": str(res.get("name") or "").lower()})
            continue
        if res.get("type") == "chunk" and ud.lower().startswith("legacy;"):
            legacy_files.append(ud.split(";", 1)[1])
            if _target_record(res):
                targets["legacy"].add(ud.split(";", 1)[1].lower())
            continue
        if _target_record(res) and res.get("type") in ("ebx", "res", "chunk"):
            targets[res["type"]].add(str(res.get("name") or "").lower())
    out["legacy_collectors"] = collectors
    out["legacy_files"] = legacy_files
    out["targets"] = {k: len(v) for k, v in targets.items()}
    out["target_names"] = {k: sorted(v) for k, v in targets.items()}

    issues = out["issues"]
    if mod.get("game_version") != new_build:
        issues.append({"code": "STALE_BUILD",
                       "detail": f"game_version {mod.get('game_version')} != target build {new_build}"})
    if collectors:
        if isinstance(expected_collectors, dict) and expected_collectors:
            for c in collectors:
                expected = _collector_key_matches(c["label"], expected_collectors)
                if expected is not None and _normalize_guid(c["chunk_guid"]) != _normalize_guid(expected):
                    issues.append({
                        "code": "LEGACY_COLLECTOR_STALE",
                        "detail": (f"{c['label']} collector {c['chunk_guid']} != expected {expected} "
                                   "on build " + str(new_build)),
                        "label": c["label"], "actual": c["chunk_guid"], "expected": expected,
                    })
        elif mod.get("game_version") != new_build:
            issues.append({
                "code": "LEGACY_REBUILD_REQUIRED",
                "detail": ("legacy-file mod built for another build carries a merged collector; "
                           "rebuild under a new slug for build " + str(new_build)),
            })
    if listing is not None:
        view = _listing_view(listing)
        missing = {}
        target_kinds = [k for k in ("ebx", "res", "chunk", "legacy") if targets[k]]
        checked_kinds = []
        coverage = {}
        any_checked = False
        for kind in ("ebx", "res", "chunk", "legacy"):
            state, allowed = _listing_kind(view, kind)
            coverage[kind] = state
            if not targets[kind]:
                continue
            scope = (view.get("scope") or {}).get(kind)
            if state == "complete":
                checked_names = sorted(targets[kind])
                allowed_set = allowed
            elif scope and scope.get("complete"):
                # Filtered find (e.g. pattern "a*"): only targets matching the glob are in
                # scope; every out-of-scope target stays unchecked, never BROKEN.
                normalized_pattern = scope.get("pattern")
                checked_names = sorted(n for n in targets[kind]
                                       if _scope_match_normalized(n, normalized_pattern))
                allowed_set = view.get("kinds", {}).get(kind, set())
            else:
                continue
            if not checked_names:
                continue
            any_checked = True
            if len(checked_names) == len(targets[kind]):
                checked_kinds.append(kind)
            gone = sorted(n for n in checked_names if n not in allowed_set)
            if gone:
                missing[kind] = gone
                issues.append({"code": "MISSING_TARGET", "kind": kind, "count": len(gone),
                               "detail": f"{len(gone)} {kind} target(s) absent from build {new_build}",
                               "names": gone[:10]})
        out["missing"] = missing
        out["listing_coverage"] = coverage
        out["listing_truncated"] = bool(view.get("truncated"))
        if not target_kinds:
            out["target_presence"] = "CHECKED"
        elif len(checked_kinds) == len(target_kinds):
            out["target_presence"] = "CHECKED"
        elif any_checked:
            out["target_presence"] = "PARTIAL"
        else:
            out["target_presence"] = "UNCHECKED"

    codes = {i["code"] for i in issues}
    if codes & {"MISSING_TARGET", "LEGACY_COLLECTOR_STALE"}:
        out["verdict"] = "BROKEN"
    elif "LEGACY_REBUILD_REQUIRED" in codes:
        out["verdict"] = "REBUILD_REQUIRED"
    elif "STALE_BUILD" in codes:
        out["verdict"] = "STALE_UNVERIFIED"
    else:
        out["verdict"] = "OK"
    return out


def audit_mod_file(path, *, mod_name=None, new_build, listing=None, expected_collectors=None):
    name = mod_name or os.path.basename(str(path))
    p = Path(path)
    try:
        data = p.read_bytes()
    except OSError as exc:
        return {"name": name, "mu_owned": name.startswith(MU_PREFIX), "verdict": "MISSING_FILE",
                "issues": [{"code": "MISSING_FILE", "detail": str(exc)}], "missing": {},
                "targets": {"ebx": 0, "res": 0, "chunk": 0, "legacy": 0},
                "target_presence": "UNCHECKED", "game_version": None, "header_hash": None,
                "title": None, "version": None, "resource_count": 0,
                "legacy_collectors": [], "legacy_files": [], "file_size": None, "path": str(p)}
    rec = audit_mod_bytes(data, mod_name=name, new_build=new_build, listing=listing,
                          expected_collectors=expected_collectors)
    rec["path"] = str(p)
    return rec


def _empty_listing_view():
    return {"kinds": {}, "coverage": {}, "scope": {}, "truncated": False,
            "any_covers_legacy": False, "pattern": None, "count": None}


def _normalize_scope_pattern(pattern):
    """Mirror the harness NoiseMatcherNorm: backslashes to slashes, trim, strip leading /, fold case."""
    return str(pattern or "").replace("\\", "/").strip().lstrip("/").lower()


def _scope_match_normalized(name, normalized_pattern):
    """Match a target name against an already-normalised find pattern (harness MakeMatcher)."""
    p = normalized_pattern or ""
    n = str(name).lower()
    if "*" not in p and "?" not in p:
        return p in n
    regex = re.escape(p).replace(r"\*", ".*").replace(r"\?", ".")
    return re.fullmatch(regex, n) is not None


def _scope_matches(name, pattern):
    """Whether a target name falls inside a find pattern (harness ``MakeMatcher`` rule).

    No ``*`` or ``?`` means a substring match; otherwise ``*`` matches any run and ``?`` one
    character. Brackets are literal (``fnmatch`` would read them as a character class).
    Normalisation happens once here; ``_parse_find_doc`` stores the normalised pattern in scope
    and audit checks call ``_scope_match_normalized`` so a pattern such as ``"/ a*"`` is not
    stripped a second time.
    """
    return _scope_match_normalized(name, _normalize_scope_pattern(pattern))


def _parse_find_doc(doc):
    view = _empty_listing_view()
    matches = doc.get("matches")
    if not isinstance(matches, list):
        return None
    pattern = doc.get("pattern")
    if isinstance(pattern, str):
        text_pattern = _normalize_scope_pattern(pattern)
        universal = text_pattern in ("", "*", "**")
    elif pattern is None:
        text_pattern = None
        universal = True
    else:
        text_pattern = _normalize_scope_pattern(str(pattern))
        universal = False
    view["pattern"] = pattern
    view["count"] = doc.get("count")
    truncated = bool(doc.get("truncated"))
    count = doc.get("count")
    complete = (doc.get("ok") is not False) and not truncated and (
        count is None or (isinstance(count, int) and count == len(matches)))
    view["truncated"] = truncated or not complete
    for item in matches:
        if not isinstance(item, dict):
            continue
        name, kind = item.get("name"), str(item.get("kind") or "").lower()
        if name is None or not kind:
            continue
        view["kinds"].setdefault(kind, set()).add(str(name).lower())
    explicit_kind = str(doc.get("kind") or "").lower()
    if explicit_kind and explicit_kind in LISTING_KINDS:
        view["kinds"].setdefault(explicit_kind, set())
    for kind in view["kinds"]:
        if universal:
            view["coverage"][kind] = "complete" if complete else "incomplete"
        else:
            # A filtered find (e.g. pattern "a*") never gives whole-kind coverage; record
            # its glob so only in-scope targets are checked and out-of-scope ones stay unchecked.
            view["coverage"][kind] = "incomplete"
            view["scope"][kind] = {"pattern": text_pattern, "complete": complete}
    return view


def _view_from_mapping(mapping):
    view = _empty_listing_view()
    keys = {str(k).lower(): v for k, v in mapping.items() if not str(k).startswith("__")}
    if isinstance(keys.get("matches"), list):
        parsed = _parse_find_doc(keys)
        if parsed is not None:
            return parsed
    coverage = mapping.get("__coverage__") if isinstance(mapping, dict) else None
    if isinstance(coverage, dict):
        for k, state in coverage.items():
            if isinstance(state, str):
                view["coverage"][str(k).lower()] = state
    if isinstance(mapping, dict) and mapping.get("__any_covers_legacy__"):
        view["any_covers_legacy"] = True
    if mapping.get("__truncated__"):
        view["truncated"] = True
    for k, v in keys.items():
        if isinstance(v, (list, set, tuple)):
            view["kinds"][k] = {str(x).lower() for x in v}
            view["coverage"].setdefault(k, "incomplete" if view["truncated"] else "complete")
        elif v is None:
            view["coverage"].setdefault(k, "absent")
    if "assets" in keys and isinstance(keys["assets"], list):
        parsed = _view_from_sequence(keys["assets"])
        return parsed
    if "listings" in keys and isinstance(keys["listings"], dict):
        return _view_from_mapping(keys["listings"])
    return view


def _view_from_sequence(items):
    view = _empty_listing_view()
    if items and isinstance(items[0], dict):
        for item in items:
            if not isinstance(item, dict) or not item.get("name"):
                continue
            kind = str(item.get("kind") or "any").lower()
            view["kinds"].setdefault(kind, set()).add(str(item["name"]).lower())
        for kind in view["kinds"]:
            view["coverage"][kind] = "complete"
        return view
    view["kinds"]["any"] = {str(x).lower() for x in items}
    view["coverage"]["any"] = "complete"
    view["any_covers_legacy"] = True
    return view


def _listing_view(listing):
    """Normalize JSON/mapping/find listings into per-kind sets + explicit coverage states."""
    if isinstance(listing, dict) and isinstance(listing.get("__view__"), dict):
        return listing["__view__"]
    if isinstance(listing, dict):
        view = _view_from_mapping(listing)
    elif isinstance(listing, (list, set, tuple)):
        view = _view_from_sequence(listing)
    else:
        view = _empty_listing_view()
    return view


def _listing_kind(view, kind):
    """(coverage_state, allowed_set) for one kind. States: complete, incomplete, absent."""
    state = view.get("coverage", {}).get(kind, "absent")
    if state == "complete" and kind in view.get("kinds", {}):
        return "complete", view["kinds"][kind]
    if state == "incomplete":
        return "incomplete", None
    any_state = view.get("coverage", {}).get("any")
    if any_state == "complete" and "any" in view.get("kinds", {}):
        if kind != "legacy" or view.get("any_covers_legacy"):
            return "complete", view["kinds"]["any"]
    if any_state == "incomplete" and (kind != "legacy" or view.get("any_covers_legacy")):
        return "incomplete", None
    return "absent", None


def load_asset_listing(source):
    """Load an asset listing from JSON (dict/list/find output) or a read-only sqlite asset index.

    Coverage is explicit per kind: a mapping key with a list (even empty) is a complete listing
    for that kind; a find result covers only the kinds it actually returned and not at all when
    truncated; a SQLite index covers the kinds its rows contain (asset_index never emits chunks,
    so chunk targets stay unavailable instead of being marked missing from an empty list).
    """
    if source is None:
        return None
    if isinstance(source, (dict, list, set, tuple)):
        return source
    p = Path(source)
    if p.suffix.lower() in (".sqlite", ".db", ".sqlite3"):
        uri = f"file:{p}?mode=ro"
        conn = sqlite3.connect(uri, uri=True)
        try:
            kinds = {}
            for name, kind in conn.execute("SELECT name, kind FROM assets"):
                k = str(kind or "any").lower()
                kinds.setdefault(k, []).append(str(name).lower())
            if not kinds:
                return {"__view__": _empty_listing_view()}
            listing = {k: v for k, v in kinds.items()}
            listing["__coverage__"] = {k: "complete" for k in kinds}
            return listing
        finally:
            conn.close()
    raw = json.loads(p.read_text(encoding="utf-8"))
    if isinstance(raw, list):
        return {"__view__": _view_from_sequence(raw)}
    if isinstance(raw, dict):
        view = _listing_view(raw)
        out = {k: sorted(v) for k, v in view["kinds"].items()}
        out["__view__"] = view
        return out
    raise ValueError(f"unsupported asset listing {source}")


def index_mod_files(mods_dir):
    """Map file name -> preferred path inside a Mods folder tree (Madden27 subfolder first)."""
    if not mods_dir:
        return {}
    root = Path(mods_dir)
    out = {}
    if not root.exists():
        return out
    for found in sorted(root.rglob("*.fbmod")):
        rel = found.relative_to(root).as_posix().split("/")
        key = found.name
        prefer = len(rel) >= 2 and rel[-2] == GAME_PROFILE
        if key not in out or prefer:
            out[key] = found
    return out


def _resolve_mod_path(name, mods_dir, index=None):
    if mods_dir:
        root = Path(mods_dir)
        for cand in (root / GAME_PROFILE / name, root / "Mods" / GAME_PROFILE / name,
                     root / "Mods" / name, root / name):
            if cand.is_file():
                return cand
        idx = index if index is not None else index_mod_files(mods_dir)
        if name in idx:
            return idx[name]
        # allow a pack entry to carry a relative path
        cand = root / name
        if cand.is_file():
            return cand
    return None


def check_mu_test_invariant(cfg):
    """Check `Mu Test = Mu Base + at most one enabled mod` on a manager config."""
    packs_map = packs(cfg)
    if "Mu Base" not in packs_map or "Mu Test" not in packs_map:
        return {"ok": None, "reason": "Mu Base or Mu Test pack missing", "extra_enabled": [], "missing_base_enabled": []}
    base = parse_pack(packs_map["Mu Base"])
    test = parse_pack(packs_map["Mu Test"])
    base_on = {n for n, on in base if on}
    test_on = {n for n, on in test if on}
    extra = sorted(test_on - base_on)
    missing = sorted(base_on - test_on)
    ok = not missing and len(extra) <= 1
    reason = "ok"
    if missing:
        reason = f"Mu Test is missing {len(missing)} Mu Base enabled mod(s): {missing[:3]}"
    elif len(extra) > 1:
        reason = f"Mu Test enables {len(extra)} mods beyond Mu Base: {extra[:3]}"
    return {"ok": ok, "reason": reason, "extra_enabled": extra, "missing_base_enabled": missing,
            "base_enabled": len(base_on), "test_enabled": len(test_on)}


def audit_packs(
    config_path=None,
    *,
    cfg=None,
    mods_dir=None,
    new_build,
    listing=None,
    expected_collectors=None,
    packs_filter=None,
):
    """Audit every enabled mod across packs. Returns a JSON-safe report (no writes)."""
    if cfg is None:
        if not config_path:
            raise ManifestError("audit_packs needs config_path or cfg")
        cfg = load_manager_config(config_path)
    new_build = int(new_build)
    packs_map = packs(cfg)
    if packs_filter:
        wanted = set(packs_filter)
        packs_map = {k: v for k, v in packs_map.items() if k in wanted}
    index = index_mod_files(mods_dir) if mods_dir else {}
    mod_cache = {}
    pack_reports = {}
    verdict_counts = {}
    for pack_name in sorted(packs_map):
        entries = parse_pack(packs_map[pack_name])
        enabled = [n for n, on in entries if on]
        mods_out = []
        for mod_name in enabled:
            if mod_name not in mod_cache:
                path = _resolve_mod_path(mod_name, mods_dir, index)
                if path is None and not mods_dir:
                    rec = {"name": mod_name, "mu_owned": mod_name.startswith(MU_PREFIX),
                           "verdict": "UNCHECKED_FILE",
                           "issues": [{"code": "MODS_DIR_MISSING",
                                       "detail": "no mods_dir given; file header/targets not checked"}],
                           "missing": {}, "targets": {"ebx": 0, "res": 0, "chunk": 0, "legacy": 0},
                           "target_presence": "UNCHECKED", "game_version": None, "header_hash": None,
                           "title": None, "version": None, "resource_count": 0,
                           "legacy_collectors": [], "legacy_files": [], "file_size": None, "path": None}
                elif path is None:
                    rec = {"name": mod_name, "mu_owned": mod_name.startswith(MU_PREFIX),
                           "verdict": "MISSING_FILE",
                           "issues": [{"code": "MISSING_FILE",
                                       "detail": f"file not found under mods_dir {mods_dir}"}],
                           "missing": {}, "targets": {"ebx": 0, "res": 0, "chunk": 0, "legacy": 0},
                           "target_presence": "UNCHECKED", "game_version": None, "header_hash": None,
                           "title": None, "version": None, "resource_count": 0,
                           "legacy_collectors": [], "legacy_files": [], "file_size": None, "path": None}
                else:
                    rec = audit_mod_file(path, mod_name=mod_name, new_build=new_build,
                                         listing=listing, expected_collectors=expected_collectors)
                mod_cache[mod_name] = rec
            rec = mod_cache[mod_name]
            verdict_counts[rec["verdict"]] = verdict_counts.get(rec["verdict"], 0) + 1
            mods_out.append({"name": mod_name, "verdict": rec["verdict"],
                             "mu_owned": rec["mu_owned"], "issues": [i["code"] for i in rec["issues"]]})
        counts = {}
        for m in mods_out:
            counts[m["verdict"]] = counts.get(m["verdict"], 0) + 1
        pack_reports[pack_name] = {
            "entries": len(entries),
            "enabled": len(enabled),
            "selected": pack_name == selected_pack(cfg),
            "mods": mods_out,
            "verdict_counts": counts,
            "broken": [m["name"] for m in mods_out if m["verdict"] in ("BROKEN", "MISSING_FILE", "UNREADABLE")],
            "rebuild_required": [m["name"] for m in mods_out if m["verdict"] == "REBUILD_REQUIRED"],
            "stale": [m["name"] for m in mods_out if m["verdict"] == "STALE_UNVERIFIED"],
        }
    summary = {
        "packs": len(pack_reports),
        "unique_enabled_mods": len(mod_cache),
        "verdict_counts": verdict_counts,
        "broken": sorted(n for n, r in mod_cache.items() if r["verdict"] in ("BROKEN", "MISSING_FILE", "UNREADABLE")),
        "rebuild_required": sorted(n for n, r in mod_cache.items() if r["verdict"] == "REBUILD_REQUIRED"),
        "stale": sorted(n for n, r in mod_cache.items() if r["verdict"] == "STALE_UNVERIFIED"),
        "unchecked_file": sorted(n for n, r in mod_cache.items() if r["verdict"] == "UNCHECKED_FILE"),
        "mu_owned": sorted(n for n, r in mod_cache.items() if r["mu_owned"]),
        "third_party": sorted(n for n, r in mod_cache.items() if not r["mu_owned"]),
    }
    return {
        "new_build": new_build,
        "config_path": str(config_path) if config_path else None,
        "config_sha256": config_file_fingerprint(config_path) if config_path else None,
        "mods_dir": str(mods_dir) if mods_dir else None,
        "listing_provided": listing is not None,
        "expected_collectors_provided": bool(expected_collectors),
        "packs": pack_reports,
        "mods": {k: mod_cache[k] for k in sorted(mod_cache)},
        "summary": {
            **summary,
            "pack_verdicts": {p: pack_reports[p]["verdict_counts"] for p in pack_reports},
        },
        "mu_test_invariant": check_mu_test_invariant(cfg),
    }
