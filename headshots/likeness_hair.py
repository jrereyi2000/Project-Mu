"""Compatibility shim: hair looks live in ``faceforge.hair``.

Re-exports the same tables and helper so existing imports keep working.
"""

from __future__ import annotations

from faceforge.hair import (  # noqa: F401
    BALD_STYLES,
    HAIR_AGE_GATE,
    HAIR_STYLES,
    styles_for,
)

__all__ = ["HAIR_STYLES", "HAIR_AGE_GATE", "BALD_STYLES", "styles_for"]
