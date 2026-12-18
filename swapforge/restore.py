"""Deterministic face-region sharpening after a swap (stdlib only)."""

from __future__ import annotations

import math
from typing import Any, Mapping

from swapforge import crop
from swapforge.raster import Image

DEFAULT_RESTORE_STRENGTH = 0.25


def _clamp8(value: float) -> int:
    if value <= 0.0:
        return 0
    if value >= 255.0:
        return 255
    return int(value + 0.5)


def restore_face(image: Image, box: Mapping[str, Any], *,
                 strength: float = DEFAULT_RESTORE_STRENGTH) -> Image:
    """Unsharp-mask the face ellipse interior by ``strength``.

    ``strength <= 0`` returns a copy unchanged. Only pixels inside 0.85 of the
    ellipse radius are touched so the mask boundary produces no new edge.
    """
    strength = float(strength)
    if strength <= 0.0:
        return image.copy()
    src = image
    out = image.copy()
    cx, cy, rx, ry = crop.box_ellipse(box)
    x0 = max(1, int(math.floor(cx - rx)))
    x1 = min(image.width - 1, int(math.ceil(cx + rx)) + 1)
    y0 = max(1, int(math.floor(cy - ry)))
    y1 = min(image.height - 1, int(math.ceil(cy + ry)) + 1)
    spx = src.pixels
    opx = out.pixels
    w = image.width
    limit = 0.85 * 0.85
    for y in range(y0, y1):
        dy = (y + 0.5 - cy) / ry
        dy2 = dy * dy
        if dy2 >= limit:
            continue
        row = y * w
        for x in range(x0, x1):
            dx = (x + 0.5 - cx) / rx
            if dx * dx + dy2 > limit:
                continue
            c = (row + x) * 3
            up = ((row - w) + x) * 3
            down = ((row + w) + x) * 3
            left = (row + x - 1) * 3
            right = (row + x + 1) * 3
            for ch in range(3):
                center = spx[c + ch]
                avg = (spx[up + ch] + spx[down + ch] +
                       spx[left + ch] + spx[right + ch]) / 4.0
                opx[c + ch] = _clamp8(center + strength * (center - avg))
    return out


__all__ = ["DEFAULT_RESTORE_STRENGTH", "restore_face"]
