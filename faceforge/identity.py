"""FaceForge → IdentityPack metadata adapter.

W1 is extraction only: there is no image renderer yet, so
``write_generated_pack`` writes the IdentityPack v1 **metadata skeleton**
(``identity.json``, ``skin.json``, ``hair.json``, ``head_manifest.json``) for a
draw. The rendered face/expression PNGs and ``qa.json`` are added by a later
renderer before the pack passes ``forgecore.identity``'s gate.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Optional

from forgecore.identity import (
    PACK_MANIFEST,
    SCHEMA_VERSION,
    EXPRESSIONS,
    FACE_VIEWS,
)
from faceforge import style

RENDERER = "faceforge"


def _write_json(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n",
                    encoding="utf-8")


def build_generated_metadata(meta: Mapping[str, Any], prompt_text: str,
                             *, identity_id: Optional[str] = None,
                             created_at: Optional[str] = None) -> dict:
    """The ``identity.json`` fields for a FaceForge draw (no images)."""
    return {
        "identity_id": str(identity_id or meta["slug"]),
        "schema_version": SCHEMA_VERSION,
        "provenance": "generated",
        "renderer": RENDERER,
        "model": style.CALL_SETTINGS.get("model", "unknown"),
        "seed": str(meta["slug"]),
        "created_at": created_at or datetime.now(timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"),
        "status": "metadata-only",
        "prompt": prompt_text,
        "parameters": dict(meta),
        "expected_files": {
            "faces": [f"faces/{view}.png" for view in FACE_VIEWS],
            "expressions": [f"expressions/{name}.png" for name in EXPRESSIONS],
            "qa": "qa.json",
        },
    }


def build_skin_metadata(meta: Mapping[str, Any]) -> dict:
    return {
        "tone": meta.get("tone"),
        "undertone": meta.get("undertone"),
        "texture": meta.get("skin"),
        "mark": meta.get("mark"),
        "phrase": f"{meta.get('tone')} skin, {meta.get('undertone')} undertone, "
                  f"{meta.get('skin')}",
    }


def build_hair_metadata(meta: Mapping[str, Any]) -> dict:
    return {
        "texture": meta.get("texture"),
        "length": meta.get("hair_length"),
        "style": meta.get("hair_style"),
        "colour": meta.get("hair_color"),
        "facial_hair": meta.get("facial"),
        "phrase": meta.get("hair"),
    }


def build_head_manifest(meta: Mapping[str, Any], prompt_text: str,
                        *, identity_id: Optional[str] = None) -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "identity_id": str(identity_id or meta["slug"]),
        "seed": str(meta["slug"]),
        "age": meta.get("age"),
        "sex": meta.get("persona"),
        "ancestry": meta.get("race"),
        "face": {
            "shape": meta.get("face_shape"),
            "jaw": meta.get("jaw"),
            "nose": meta.get("nose"),
            "mouth": meta.get("mouth"),
            "brows": meta.get("brows"),
            "eyes": f"{meta.get('eye_shape')} {meta.get('eye_color')}",
            "cheekbones": meta.get("cheekbones"),
        },
        "skin": build_skin_metadata(meta),
        "hair": build_hair_metadata(meta),
        "identity": list(meta.get("anchors") or []),
        "beauty": meta.get("beauty"),
        "build": meta.get("build"),
        "prompt": prompt_text,
    }


def write_generated_pack(out_dir: str | Path, meta: Mapping[str, Any],
                         prompt_text: str, *, identity_id: Optional[str] = None,
                         created_at: Optional[str] = None) -> Path:
    """Write an IdentityPack v1 metadata skeleton and return its directory."""
    pack_dir = Path(out_dir)
    pack_dir.mkdir(parents=True, exist_ok=True)
    (pack_dir / "faces").mkdir(exist_ok=True)
    (pack_dir / "expressions").mkdir(exist_ok=True)
    ident = str(identity_id or meta["slug"])
    _write_json(pack_dir / PACK_MANIFEST, build_generated_metadata(
        meta, prompt_text, identity_id=ident, created_at=created_at))
    _write_json(pack_dir / "skin.json", build_skin_metadata(meta))
    _write_json(pack_dir / "hair.json", build_hair_metadata(meta))
    _write_json(pack_dir / "head_manifest.json",
                build_head_manifest(meta, prompt_text, identity_id=ident))
    return pack_dir


__all__ = [
    "RENDERER",
    "build_generated_metadata",
    "build_skin_metadata",
    "build_hair_metadata",
    "build_head_manifest",
    "write_generated_pack",
]
