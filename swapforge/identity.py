"""IdentityPack loader and strict gate enforcement for SwapForge.

SwapForge consumes the frozen IdentityPack v1 contract in ``forgecore``. The
gate is checked *before* any backend is resolved or called: a pack that fails
``forgecore.identity.validate_pack`` raises ``IdentityPackError`` carrying every
named reason, and its front image is decoded before the swap pipeline proceeds.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

from forgecore.errors import IdentityPackError
from forgecore.identity import (
    FACE_VIEWS,
    PACK_MANIFEST,
    pack_identity_id,
    validate_or_raise,
    validate_pack,
)
from swapforge import raster
from swapforge.raster import Image


class Pack:
    """A validated IdentityPack directory."""

    def __init__(self, path: Path, manifest: dict, qa: dict,
                 front: Optional[Image] = None):
        self.path = path
        self.manifest = manifest
        self.qa = qa
        self._front = front

    @property
    def identity_id(self) -> str:
        return str(self.manifest.get("identity_id", ""))

    @property
    def provenance(self) -> str:
        return str(self.manifest.get("provenance", ""))

    @property
    def front_path(self) -> Path:
        return self.path / "faces" / "front.png"

    def face_path(self, view: str = "front") -> Path:
        return self.path / "faces" / f"{view}.png"

    def face_box(self, view: str = "front") -> dict:
        boxes = self.qa.get("face_boxes") or {}
        box = boxes.get(view)
        if not isinstance(box, dict):
            raise IdentityPackError(
                [f"qa: face box for {view!r} is missing or malformed"],
                str(self.path))
        return box

    def front_image(self) -> Image:
        if self._front is None:
            try:
                self._front = raster.read_png(self.front_path)
            except Exception as exc:  # ImageDecodeError or OSError
                raise IdentityPackError(
                    [f"faces: front.png is not decodable: {exc}"],
                    str(self.path)) from exc
        return self._front

    def front_alpha(self) -> Optional[bytes]:
        """Return the pack front PNG alpha channel bytes when present.

        The IdentityPack contract is unchanged: RGB front images simply have
        no alpha (``None``), in which case the surface stage falls back to a
        background-derived hair matte.
        """
        try:
            _, alpha = raster.read_png_rgba(self.front_path)
        except Exception:
            return None
        return alpha

    def view_image(self, view: str) -> Image:
        if view == "front":
            return self.front_image()
        try:
            return raster.read_png(self.face_path(view))
        except Exception as exc:
            raise IdentityPackError(
                [f"faces: {view}.png is not decodable: {exc}"],
                str(self.path)) from exc

    @property
    def is_female(self) -> bool:
        return pack_is_female(self)


_FEMALE_VALUES = {"woman", "female", "f", "girl"}
_MALE_VALUES = {"man", "male", "m", "boy"}


def _gender_marker(data: Any) -> Optional[bool]:
    """Find an explicit sex/gender/persona marker in pack metadata."""
    if isinstance(data, dict):
        for key, value in data.items():
            lkey = str(key).strip().lower()
            if lkey in ("sex", "gender", "persona"):
                text = str(value).strip().lower() if value is not None else ""
                if text in _FEMALE_VALUES:
                    return True
                if text in _MALE_VALUES:
                    return False
            nested = _gender_marker(value)
            if nested is not None:
                return nested
    elif isinstance(data, list):
        for item in data:
            nested = _gender_marker(item)
            if nested is not None:
                return nested
    return None


def pack_is_female(pack: Pack) -> bool:
    """Return True when pack metadata marks the identity as female.

    The IdentityPack v1 contract is unchanged: this reads the existing
    optional metadata files (head_manifest.json, persona.json, body.json,
    identity.json parameters) for a ``sex``/``gender``/``persona`` marker.
    Unknown or absent metadata defaults to male (False).
    """
    for name in ("head_manifest.json", "persona.json", "body.json",
                 "identity.json", "skin.json", "hair.json"):
        path = pack.path / name
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
        marker = _gender_marker(data)
        if marker is not None:
            return marker
    return _gender_marker(pack.manifest) is True


def pack_check(pack: str | Path) -> dict:
    """Validate a pack and return a JSON-friendly result with every reason.

    Uses the frozen forgecore gate. When the gate passes, the front image must
    also decode with SwapForge's PNG reader so a malformed image cannot reach a
    backend.
    """
    reasons = validate_pack(pack)
    path = Path(pack)
    if not reasons:
        pack_dir = path if path.is_dir() else path.parent
        try:
            raster.read_png(pack_dir / "faces" / "front.png")
        except Exception as exc:
            reasons = [f"faces: front.png is not decodable: {exc}"]
    return {
        "valid": not reasons,
        "identity_id": pack_identity_id(pack),
        "pack": str(pack),
        "reasons": reasons,
    }


def load_pack(pack: str | Path) -> Pack:
    """Validate ``pack`` with the full gate and return a :class:`Pack`.

    Raises ``IdentityPackError`` listing every gate failure. Nothing in this
    function imports or touches a swap backend.
    """
    path = Path(pack)
    manifest = validate_or_raise(path)
    pack_dir = path if path.is_dir() else path.parent
    qa_path = pack_dir / "qa.json"
    try:
        qa = json.loads(qa_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise IdentityPackError(
            [f"files: qa.json is not valid JSON: {exc}"], str(path)) from exc
    if not isinstance(qa, dict):
        raise IdentityPackError(
            ["files: qa.json is not a JSON object"], str(path))
    obj = Pack(pack_dir, manifest, qa)
    # Decode the front face now; a corrupt image is a pack failure, not a
    # backend failure.
    obj.front_image()
    return obj


def require_pack(pack: str | Path) -> Pack:
    """Alias for :func:`load_pack` used by the swap pipeline."""
    return load_pack(pack)


def available_views(pack: Pack) -> list[str]:
    return [view for view in FACE_VIEWS
            if (pack.path / "faces" / f"{view}.png").is_file()]


__all__ = [
    "Pack",
    "pack_check",
    "load_pack",
    "require_pack",
    "pack_is_female",
    "available_views",
    "PACK_MANIFEST",
]
