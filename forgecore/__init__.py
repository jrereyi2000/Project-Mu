"""ForgeCore — shared IdentityPack contract and quality-gate primitives.

The only package shared by FaceForge (person generation) and SwapForge (image
and video swapping). Stdlib only: no rendering or swapping logic lives here.
"""
from __future__ import annotations

from forgecore.errors import (
    BackendUnavailableError,
    ForgeError,
    IdentityPackError,
    QAError,
    QualityGateError,
)

__all__ = [
    "ForgeError",
    "IdentityPackError",
    "QualityGateError",
    "QAError",
    "BackendUnavailableError",
]
__version__ = "0.1.0"
