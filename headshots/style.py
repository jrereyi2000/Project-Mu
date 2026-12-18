"""Compatibility shim: the fixed headshot style lives in ``faceforge.style``.

Re-exports the same names so ``from headshots import style`` and
``from headshots.style import build_prompt`` keep working unchanged.
"""

from __future__ import annotations

from faceforge.style import (  # noqa: F401
    BACKGROUNDS,
    CALL_SETTINGS,
    COLLARBONE_EXCLUSIONS,
    DEFAULT_BACKGROUND,
    DEFAULT_FRAMING,
    DEFAULT_GARMENT,
    EXCLUSIONS,
    EXPRESSION,
    FRAMING,
    FRAMINGS,
    GARMENTS,
    LIGHTING,
    NECK_EXCLUSIONS,
    PHOTOGRAPHIC,
    REALISM,
    build_prompt,
    garment_text,
    settings_line,
)

__all__ = [
    "BACKGROUNDS", "CALL_SETTINGS", "COLLARBONE_EXCLUSIONS",
    "DEFAULT_BACKGROUND", "DEFAULT_FRAMING", "DEFAULT_GARMENT", "EXCLUSIONS",
    "EXPRESSION", "FRAMING", "FRAMINGS", "GARMENTS", "LIGHTING",
    "NECK_EXCLUSIONS", "PHOTOGRAPHIC", "REALISM", "build_prompt",
    "garment_text", "settings_line",
]
