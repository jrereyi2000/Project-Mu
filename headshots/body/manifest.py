"""HeadManifest: the pinned head a body profile is built onto.

The headshot session owns every craniofacial axis and the identity. The body
pins the manifest's skin, hair and ancestry and never re-describes the face, so
the manifest carries the light and camera the head was shot with and a sha256
that proves the PNG on disk is the one the manifest describes.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import List

SCHEMA_VERSION = 1
SUPPORTED_VERSIONS = (1,)

REQUIRED = ("id", "head_png", "sha256", "face", "skin", "hair", "ancestry",
            "age", "identity", "light", "camera", "schema_version")
FACE_REQUIRED = ("vault", "brow_ridge", "orbits", "nose", "malar", "mouth", "chin", "ears")
SKIN_REQUIRED = ("tone", "undertone", "texture")
HAIR_REQUIRED = ("colour", "texture", "length", "style")
LIGHT_REQUIRED = ("key",)
CAMERA_REQUIRED = ("focal_mm", "height", "angle")
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
COLOUR_TYPES = {4: "grayscale+alpha", 6: "rgba"}


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path) -> dict:
    """Load and structurally check a manifest; raises ValueError when malformed."""
    path = Path(path)
    if not path.exists():
        raise ValueError(f"no manifest at {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path} is not JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{path} is not a manifest object")
    structural(data, path)
    return data


def structural(manifest: dict, path=None) -> None:
    """Field presence and shape, without touching the PNG."""
    where = f"{path}: " if path else ""
    for key in REQUIRED:
        if key not in manifest:
            raise ValueError(f"{where}missing {key!r}")
    for key, required in (("face", FACE_REQUIRED), ("skin", SKIN_REQUIRED),
                          ("hair", HAIR_REQUIRED), ("light", LIGHT_REQUIRED),
                          ("camera", CAMERA_REQUIRED)):
        block = manifest[key]
        if not isinstance(block, dict):
            raise ValueError(f"{where}{key} is not an object")
        for sub in required:
            if sub not in block:
                raise ValueError(f"{where}{key}.{sub} is required")
    if not isinstance(manifest["identity"], list) or not manifest["identity"]:
        raise ValueError(f"{where}identity must be a non-empty list")
    version = manifest.get("schema_version")
    if version not in SUPPORTED_VERSIONS:
        raise ValueError(f"{where}schema_version {version!r} is not supported (known: {SUPPORTED_VERSIONS})")
    age = manifest.get("age")
    if not isinstance(age, int) or isinstance(age, bool) or not 14 <= age <= 80:
        raise ValueError(f"{where}age {age!r} outside 14-80")
    sha = manifest.get("sha256")
    if not isinstance(sha, str) or len(sha) != 64:
        raise ValueError(f"{where}sha256 is not a 64-hex digest")


def verify(manifest: dict, png_path) -> List[str]:
    """Problems with the manifest against its PNG; empty means it verifies."""
    out: List[str] = []
    try:
        structural(manifest)
    except ValueError as exc:
        return [str(exc)]
    png = Path(png_path)
    if not png.exists():
        return [f"no head PNG at {png}"]
    if str(manifest.get("head_png")) != str(png_path):
        out.append(f"manifest names {manifest.get('head_png')!r}, verifying {str(png_path)!r}")
    with open(png, "rb") as handle:
        head = handle.read(33)
    if not head.startswith(PNG_MAGIC):
        out.append(f"{png} is not a PNG")
        return out
    colour_type = head[25]
    if colour_type not in COLOUR_TYPES:
        out.append(f"{png} colour type {colour_type} has no alpha channel; the body composite needs alpha")
    digest = _sha256(png)
    if digest != manifest.get("sha256"):
        out.append(f"sha256 mismatch: manifest {manifest.get('sha256')[:12]}… file {digest[:12]}…")
    width = int.from_bytes(head[16:20], "big")
    height = int.from_bytes(head[20:24], "big")
    if height <= width:
        out.append(f"{png} is {width}x{height}; a head crop should be taller than wide")
    if manifest.get("head_png") and Path(manifest["head_png"]).name != png.name:
        out.append("manifest head_png basename differs from the verified file")
    return out


def write(path, manifest: dict) -> Path:
    """Write a manifest as sorted JSON after a structural check."""
    structural(manifest)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def build(*, manifest_id: str, head_png, face: dict, skin: dict, hair: dict,
          ancestry: str, age: int, identity: List[str], light: dict, camera: dict,
          sex: str = "female") -> dict:
    """A manifest with its sha256 computed from the PNG on disk."""
    png = Path(head_png)
    manifest = {
        "id": manifest_id,
        "head_png": str(head_png),
        "sha256": _sha256(png),
        "face": face,
        "skin": skin,
        "hair": hair,
        "ancestry": ancestry,
        "age": age,
        "sex": sex,
        "identity": identity,
        "light": light,
        "camera": camera,
        "schema_version": SCHEMA_VERSION,
    }
    structural(manifest)
    return manifest
