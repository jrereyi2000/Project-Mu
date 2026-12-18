"""Video swap stub — W2 is image-only; shot split/tracking land in W3.

The W2 SwapForge package exposes only the image path. Any attempt to run a
video swap fails closed with a named error rather than silently ignoring video
inputs; no video dependency is imported.
"""

from __future__ import annotations

from typing import Any

from forgecore.errors import BackendUnavailableError


def swap_video(*args: Any, **kwargs: Any) -> dict:
    raise BackendUnavailableError(
        "swapforge video swapping is not implemented in W2 (image only); "
        "split/track/temporal pass is W3")
