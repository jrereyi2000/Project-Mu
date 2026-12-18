"""Compatibility shim: the baddie-type table lives in ``faceforge.beauty``.

Re-exports the same names so existing imports keep working unchanged. The
strings and weights themselves live in ``faceforge/beauty.py`` (hard rule 1).
"""

from __future__ import annotations

from faceforge.beauty import (  # noqa: F401
    TYPES,
    VALUES,
    bias,
    draw,
    phrase,
    symmetries,
)

__all__ = ["TYPES", "VALUES", "draw", "phrase", "bias", "symmetries"]
