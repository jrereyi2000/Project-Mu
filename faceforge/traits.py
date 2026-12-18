"""Named access to FaceForge's trait tables (loaded in ``faceforge.compiler``).

Kept as a small stable surface for callers that want the tables without the
drawing helpers. The values are loaded from ``faceforge/fragments.json`` and
``faceforge/beauty.py``; this module adds no logic and changes no strings.
"""

from __future__ import annotations

from faceforge import beauty, compiler, hair, style

TONES = compiler.TONES
TONE_W = compiler.TONE_W
RACE_TONES = compiler.RACE_TONES
RACE_LABELS = compiler.RACE_LABELS
HAIR_STYLES = hair.HAIR_STYLES
HAIR_AGE_GATE = hair.HAIR_AGE_GATE
BALD_STYLES = hair.BALD_STYLES
BEAUTY_TYPES = beauty.TYPES
FACE_SHAPES = compiler.FACE_SHAPES
BUILDS = compiler.BUILDS
AGE_BANDS = compiler.AGE_BANDS
FRAMINGS = style.FRAMINGS
BACKGROUNDS = style.BACKGROUNDS
GARMENTS = style.GARMENTS

__all__ = [
    "TONES", "TONE_W", "RACE_TONES", "RACE_LABELS",
    "HAIR_STYLES", "HAIR_AGE_GATE", "BALD_STYLES",
    "BEAUTY_TYPES", "FACE_SHAPES", "BUILDS", "AGE_BANDS",
    "FRAMINGS", "BACKGROUNDS", "GARMENTS",
]
