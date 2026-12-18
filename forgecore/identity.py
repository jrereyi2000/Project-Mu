"""ForgeCore IdentityPack v1 contract, validation and gate.

The split plan (``docs/in_progress/FORGEFORGE_SWAPFORGE_SPLIT_PLAN.md``) freezes
the pack layout:

    identity_id, schema_version, provenance        (identity.json)
    faces/{front,three_quarter,left,right,up,down}.png
    expressions/{neutral,slight_smile,open_smile}.png
    skin.json, hair.json, head_manifest.json
    qa.json    (face boxes, sharpness, ArcFace self-consistency, pass/fail)
    optional body.json, persona.json
    renderer, model, seed, created_at

A pack is a directory with an ``identity.json`` manifest. ``qa.json`` carries
the gate measurements::

    {
      "version": 1,
      "face_boxes": {"front": {"x": 0, "y": 0, "w": 640, "h": 720}, ...},
      "sharpness": {"front": 182.4, ...},
      "occlusion": {"front": false, ...},
      "self_cosine": 0.84,
      "passed": true
    }

Gate frozen by W1: ``front`` plus at least one 3/4 (``three_quarter``) and one
profile (``left`` or ``right``); each gate view's face box short side >= 512 px;
no occlusion; ArcFace self-consistency cosine >= 0.6; sharpness at or above the
floor (50.0 by default); every required JSON file present and valid. Generated
and captured packs pass the same gate. Expressions are checked for PNG validity
when present and required by neither gate path, so a real five-photo captured
pack can pass without synthetic expression renders.

Run it directly to check a pack::

    python3 -m forgecore.identity <pack-dir-or-identity.json>
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from forgecore.errors import IdentityPackError
from forgecore.qa import (
    MIN_FACE_PX,
    MIN_SELF_COSINE,
    SHARPNESS_FLOOR,
    face_box_reasons,
    occlusion_reasons,
    self_cosine_reasons,
    sharpness_reasons,
)

SCHEMA_VERSION = 1
SUPPORTED_VERSIONS = (SCHEMA_VERSION,)
PROVENANCES = ("generated", "captured")
PACK_MANIFEST = "identity.json"

FACE_VIEWS = ("front", "three_quarter", "left", "right", "up", "down")
THREE_QUARTER_VIEWS = ("three_quarter",)
PROFILE_VIEWS = ("left", "right")
EXPRESSIONS = ("neutral", "slight_smile", "open_smile")
REQUIRED_JSON = ("skin.json", "hair.json", "head_manifest.json", "qa.json")
OPTIONAL_JSON = ("body.json", "persona.json")
METADATA_FIELDS = ("identity_id", "schema_version", "provenance", "renderer",
                   "model", "seed", "created_at")

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def _load_json(path: Path) -> tuple[Optional[Any], Optional[str]]:
    if not path.exists():
        return None, f"missing {path.name}"
    try:
        return json.loads(path.read_text(encoding="utf-8")), None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return None, f"{path.name} is not valid JSON: {exc}"


def _png_problem(path: Path) -> Optional[str]:
    if not path.is_file():
        return f"missing {path.parent.name}/{path.name}"
    try:
        head = path.read_bytes()[:24]
    except OSError as exc:
        return f"cannot read {path.parent.name}/{path.name}: {exc}"
    if not head.startswith(PNG_MAGIC):
        return f"{path.parent.name}/{path.name} is not a PNG"
    if len(head) >= 24:
        width = int.from_bytes(head[16:20], "big")
        height = int.from_bytes(head[20:24], "big")
        if width <= 0 or height <= 0:
            return f"{path.parent.name}/{path.name} has an empty PNG header"
    return None


def _iso_problem(value: Any) -> Optional[str]:
    if not isinstance(value, str) or not value.strip():
        return "created_at is missing or not a string"
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        datetime.fromisoformat(text)
    except ValueError:
        return f"created_at is not an ISO-8601 timestamp ({value!r})"
    return None


def _validate_metadata(manifest: Any) -> list[str]:
    reasons: list[str] = []
    if not isinstance(manifest, dict):
        return ["identity.json is not a JSON object"]
    for field in ("identity_id", "renderer", "model"):
        value = manifest.get(field)
        if not isinstance(value, str) or not value.strip():
            reasons.append(f"metadata: {field} is missing or empty")
    schema = manifest.get("schema_version")
    if schema != SCHEMA_VERSION or isinstance(schema, bool):
        reasons.append(
            f"metadata: schema_version {schema!r} is not supported "
            f"(known: {SUPPORTED_VERSIONS})")
    provenance = manifest.get("provenance")
    if provenance not in PROVENANCES:
        reasons.append(
            f"metadata: provenance {provenance!r} must be one of "
            f"{list(PROVENANCES)}")
    seed = manifest.get("seed")
    if seed is None or isinstance(seed, bool) or (
            isinstance(seed, str) and not seed.strip()):
        reasons.append("metadata: seed is missing or empty")
    created = _iso_problem(manifest.get("created_at"))
    if created:
        reasons.append(f"metadata: {created}")
    return reasons


def _gate_view_choice(pack_dir: Path, available_views: set[str],
                      candidates: tuple[str, ...], fallback: str) -> str:
    for view in candidates:
        if view in available_views:
            return view
    return fallback


def validate_pack(
    pack: Any,
    *,
    min_face_px: int = MIN_FACE_PX,
    self_cosine_floor: float = MIN_SELF_COSINE,
    sharpness_floor: float = SHARPNESS_FLOOR,
    check_expressions: bool = False,
) -> list[str]:
    """Return every reason ``pack`` fails validation/the gate (empty = valid).

    ``pack`` is a directory containing ``identity.json`` or the path to the
    manifest JSON itself. All problems are collected; the function never stops
    at the first failure.
    """
    path = Path(pack)
    if path.is_dir():
        manifest_path = path / PACK_MANIFEST
        pack_dir = path
    else:
        manifest_path = path
        pack_dir = path.parent
    manifest, error = _load_json(manifest_path)
    if error:
        return [f"metadata: {error}"]
    reasons = _validate_metadata(manifest)
    if not isinstance(manifest, dict):
        return reasons

    # --- faces -------------------------------------------------------------
    faces_dir = pack_dir / "faces"
    available: set[str] = set()
    for view in FACE_VIEWS:
        face_path = faces_dir / f"{view}.png"
        if face_path.exists():
            available.add(view)
            problem = _png_problem(face_path)
            if problem:
                reasons.append(f"faces: {problem}")
    if "front" not in available:
        reasons.append("faces: missing front.png")
    has_three_quarter = any(view in available for view in THREE_QUARTER_VIEWS)
    if not has_three_quarter:
        reasons.append(
            f"faces: need at least one 3/4 view ({', '.join(THREE_QUARTER_VIEWS)})")
    has_profile = any(view in available for view in PROFILE_VIEWS)
    if not has_profile:
        reasons.append(
            f"faces: need at least one profile view ({', '.join(PROFILE_VIEWS)})")

    # --- expressions (validated when present; required only on request) -----
    expressions_dir = pack_dir / "expressions"
    if check_expressions:
        for name in EXPRESSIONS:
            expr_path = expressions_dir / f"{name}.png"
            if not expr_path.exists():
                reasons.append(f"expressions: missing {name}.png")
            else:
                problem = _png_problem(expr_path)
                if problem:
                    reasons.append(f"expressions: {problem}")
    elif expressions_dir.is_dir():
        for name in EXPRESSIONS:
            expr_path = expressions_dir / f"{name}.png"
            if expr_path.exists():
                problem = _png_problem(expr_path)
                if problem:
                    reasons.append(f"expressions: {problem}")

    # --- JSON evidence files ----------------------------------------------
    loaded: dict[str, Any] = {}
    for name in REQUIRED_JSON:
        data, error = _load_json(pack_dir / name)
        if error:
            reasons.append(f"files: {error}")
            continue
        if not isinstance(data, dict):
            reasons.append(f"files: {name} is not a JSON object")
            continue
        loaded[name] = data
    for name in OPTIONAL_JSON:
        optional_path = pack_dir / name
        if optional_path.exists():
            data, error = _load_json(optional_path)
            if error:
                reasons.append(f"files: {error}")
            elif not isinstance(data, dict):
                reasons.append(f"files: {name} is not a JSON object")

    # --- QA gate -----------------------------------------------------------
    qa = loaded.get("qa.json")
    if qa is None:
        return reasons
    gate_views = ["front"]
    gate_views.append(_gate_view_choice(
        pack_dir, available, THREE_QUARTER_VIEWS, THREE_QUARTER_VIEWS[0]))
    gate_views.append(_gate_view_choice(
        pack_dir, available, PROFILE_VIEWS, PROFILE_VIEWS[0]))

    face_boxes = qa.get("face_boxes")
    if not isinstance(face_boxes, dict):
        reasons.append("qa: face_boxes is missing or not an object")
    else:
        for view in gate_views:
            reasons.extend(face_box_reasons(view, face_boxes.get(view),
                                            min_face_px))

    sharpness = qa.get("sharpness")
    if not isinstance(sharpness, dict):
        reasons.append("qa: sharpness is missing or not an object")
    else:
        for view in gate_views:
            reasons.extend(sharpness_reasons(view, sharpness.get(view),
                                             sharpness_floor))

    occlusion = qa.get("occlusion")
    if not isinstance(occlusion, dict):
        reasons.append("qa: occlusion is missing or not an object")
    else:
        for view in gate_views:
            reasons.extend(occlusion_reasons(view, occlusion.get(view)))

    if "self_cosine" not in qa:
        reasons.append("qa: self_cosine is missing")
    else:
        reasons.extend(self_cosine_reasons(qa.get("self_cosine"),
                                           self_cosine_floor))

    passed = qa.get("passed")
    if not isinstance(passed, bool):
        reasons.append("qa: passed must be true or false")
    elif not passed:
        reasons.append("qa: qa.json reports passed=false")

    return reasons


def validate_or_raise(pack: Any, **kwargs) -> dict:
    """Return the manifest when valid, else raise ``IdentityPackError``."""
    reasons = validate_pack(pack, **kwargs)
    path = Path(pack)
    manifest_path = path / PACK_MANIFEST if path.is_dir() else path
    manifest, error = _load_json(manifest_path)
    if reasons:
        raise IdentityPackError(reasons, str(pack))
    if error or not isinstance(manifest, dict):
        raise IdentityPackError([error or "identity.json is not a JSON object"],
                                str(pack))
    return manifest


def is_valid_pack(pack: Any, **kwargs) -> bool:
    return not validate_pack(pack, **kwargs)


def pack_identity_id(pack: Any) -> Optional[str]:
    path = Path(pack)
    manifest_path = path / PACK_MANIFEST if path.is_dir() else path
    manifest, error = _load_json(manifest_path)
    if error or not isinstance(manifest, dict):
        return None
    value = manifest.get("identity_id")
    return value if isinstance(value, str) else None


# ---------------------------------------------------------------------------
# CLI: python3 -m forgecore.identity <pack>
# ---------------------------------------------------------------------------

def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate a ForgeCore IdentityPack v1 and run the identity gate.")
    parser.add_argument("words", nargs="+", metavar="PACK",
                        help="pack directory containing identity.json, or the manifest "
                             "path (an optional leading 'validate' verb is accepted)")
    parser.add_argument("--json", action="store_true", help="print JSON result")
    args = parser.parse_args(argv)
    words = list(args.words)
    if words and words[0] == "validate":
        words = words[1:]
    if len(words) != 1:
        parser.error("give one pack directory or identity.json path")
    target = words[0]

    reasons = validate_pack(target)
    identity_id = pack_identity_id(target)
    if args.json:
        print(json.dumps({
            "valid": not reasons,
            "identity_id": identity_id,
            "pack": str(target),
            "reasons": reasons,
        }, indent=2))
        return 0 if not reasons else 1
    if not reasons:
        name = identity_id or "pack"
        print(f"VALID IdentityPack {name} — {target}")
        return 0
    name = identity_id or "pack"
    print(f"INVALID IdentityPack {name} — {len(reasons)} reason(s):")
    for reason in reasons:
        print(f"  - {reason}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
