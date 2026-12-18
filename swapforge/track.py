"""Face tracking stub — temporal tracking lands in W3 (video).

W2 SwapForge is image-only. ``track_faces`` fails closed with a clear message
instead of pretending to track.
"""

from __future__ import annotations

from typing import Any, Iterable, Optional


def track_faces(frames: Iterable[Any], **kwargs: Any) -> Optional[dict]:
    raise NotImplementedError(
        "swapforge.track is a W2 stub; multi-frame face tracking is W3 video work")
