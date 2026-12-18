"""Native-resolution body framing and head-fit measurements."""

from __future__ import annotations

import math
from statistics import median
from typing import Mapping, Optional

from swapforge.raster import Image

DEFAULT_HEAD_SCALE = 1.35


def head_scale_cap(value: float) -> float:
    """The transplanted face is registered to the existing target face."""
    cap = float(value)
    if not math.isfinite(cap) or cap < 1.0:
        raise ValueError("head scale cap must be finite and at least 1.0")
    return cap


def body_framed(image: Image, box: Mapping[str, float]) -> bool:
    """Recognise a small face high in a frame with room for the torso."""
    return (box["y"] + box["h"] <= 0.35 * image.height and
            box["h"] <= 0.25 * image.height)


def shoulder_width(image: Image, box: Mapping[str, float],
                   alpha: Optional[bytes]) -> Optional[float]:
    """Estimate shoulder span across several rows below the face.

    Prefer the connected alpha silhouette. On opaque images use the span of
    skin on both sides of the centre, including the garment between them.
    """
    from swapforge.surface import _is_skin_rgb

    x, y, w, h = (box[k] for k in ("x", "y", "w", "h"))
    cx = min(image.width - 1, max(0, int(x + w / 2)))
    spans = []
    for fraction in (1.22, 1.30, 1.38, 1.46):
        yy = min(image.height - 1, max(0, int(y + fraction * h)))
        row = alpha[yy * image.width:(yy + 1) * image.width] if alpha else None
        if row and row[cx] >= 128 and (row[0] < 128 or row[-1] < 128):
            left = cx
            right = cx
            while left > 0 and row[left - 1] >= 128:
                left -= 1
            while right < image.width - 1 and row[right + 1] >= 128:
                right += 1
        else:
            xs = [xx for xx in range(max(0, int(cx - 2.4 * w)),
                                     min(image.width, int(cx + 2.4 * w) + 1))
                  if _is_skin_rgb(*image.get_pixel(xx, yy))]
            if not xs or not xs[0] < cx < xs[-1]:
                continue
            left, right = xs[0], xs[-1]
        spans.append(right - left + 1)
    return float(median(spans)) if spans else None


def fit_head(target: Image, box: Mapping[str, float],
             source_box: Mapping[str, float], alpha: Optional[bytes],
             cap: float) -> dict:
    """Register the source face to the target and bound the hair envelope."""
    full_body = body_framed(target, box)
    shoulders = shoulder_width(target, box, alpha) if full_body else None
    if shoulders is None:
        limit = cap * box["w"]
    else:
        limit = min(cap * box["w"], shoulders)
    return {
        "body_framed": full_body,
        "cap": cap,
        "width_limit": limit,
        "shoulder_width": shoulders,
        "face_fit_x": box["w"] / source_box["w"],
        "face_fit_y": box["h"] / source_box["h"],
    }
