"""Shared errors for ForgeCore, FaceForge and SwapForge.

Core stays stdlib-only so both products can import it without any renderer or
swapping backend installed.
"""

from __future__ import annotations

from typing import Iterable, Optional


class ForgeError(Exception):
    """Base class for every ForgeCore error."""


class IdentityPackError(ForgeError):
    """An IdentityPack failed validation or the identity gate.

    ``reasons`` is the complete list of named failures, never just the first
    one, so a caller (or CLI) can show every problem before rejecting the pack.
    """

    def __init__(self, reasons: Iterable[str], pack: Optional[str] = None):
        self.reasons = list(reasons)
        self.pack = pack
        where = f"{pack}: " if pack else ""
        count = len(self.reasons)
        summary = self.reasons[0] if count == 1 else (
            f"{count} reasons, first: {self.reasons[0]}" if count else "invalid")
        super().__init__(f"{where}invalid IdentityPack — {summary}")

    def __str__(self) -> str:
        if len(self.reasons) <= 1:
            return super().__str__()
        return "\n".join([super().__str__(), *[f"  - {r}" for r in self.reasons]])


class QualityGateError(ForgeError):
    """A quality gate (sharpness, occlusion, self-cosine, seam, colour) failed."""

    def __init__(self, reasons: Iterable[str], subject: Optional[str] = None):
        self.reasons = list(reasons)
        self.subject = subject
        where = f"{subject}: " if subject else ""
        super().__init__(where + "; ".join(self.reasons) or "quality gate failed")


class BackendUnavailableError(ForgeError):
    """A requested optional renderer/swapping backend is not installed."""


#: Short alias kept for callers that prefer the shorter name.
QAError = QualityGateError

__all__ = [
    "ForgeError",
    "IdentityPackError",
    "QualityGateError",
    "QAError",
    "BackendUnavailableError",
]
