"""SwapForge-specific errors.

All inherit from ``forgecore.errors.ForgeError`` so callers already handling
ForgeCore errors catch them too. Core SwapForge stays stdlib-only.
"""

from __future__ import annotations

from forgecore.errors import ForgeError


class SwapError(ForgeError):
    """Base error for the SwapForge image pipeline."""


class ImageDecodeError(SwapError):
    """An image could not be decoded by the stdlib PNG reader."""


class DetectionError(SwapError):
    """No usable face was detected in an image."""


class SwapRunError(SwapError):
    """A swap run could not be completed."""


__all__ = ["SwapError", "ImageDecodeError", "DetectionError", "SwapRunError"]
