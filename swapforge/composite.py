"""Seam feathering and colour matching around a swapped face (stdlib only)."""

from __future__ import annotations

import math
from typing import Any, Mapping, Optional

from swapforge import crop
from swapforge.raster import Image

DEFAULT_FEATHER = 0.10
DEFAULT_COLOUR_STRENGTH = 0.85


def _clamp8(value: float) -> int:
    if value <= 0.0:
        return 0
    if value >= 255.0:
        return 255
    return int(value + 0.5)


def _face_mean(image: Image, box: Mapping[str, Any],
               radius: float = 0.75) -> tuple[float, float, float, int]:
    cx, cy, rx, ry = crop.box_ellipse(box)
    x0 = max(0, int(math.floor(cx - rx)))
    x1 = min(image.width, int(math.ceil(cx + rx)) + 1)
    y0 = max(0, int(math.floor(cy - ry)))
    y1 = min(image.height, int(math.ceil(cy + ry)) + 1)
    px = image.pixels
    w = image.width
    limit = radius * radius
    sr = sg = sb = 0.0
    n = 0
    for y in range(y0, y1):
        dy = (y + 0.5 - cy) / ry
        dy2 = dy * dy
        if dy2 >= limit:
            continue
        row = y * w
        for x in range(x0, x1):
            dx = (x + 0.5 - cx) / rx
            if dx * dx + dy2 <= limit:
                idx = (row + x) * 3
                sr += px[idx]
                sg += px[idx + 1]
                sb += px[idx + 2]
                n += 1
    if n == 0:
        return 0.0, 0.0, 0.0, 0
    return sr / n, sg / n, sb / n, n


def composite_face(original_target: Image, swapped: Image,
                   box: Mapping[str, Any], *,
                   feather: float = DEFAULT_FEATHER,
                   colour_strength: float = DEFAULT_COLOUR_STRENGTH) -> Image:
    """Feather ``swapped`` into ``original_target`` inside the face box.

    First the swapped face's mean colour is shifted toward the original
    target face mean (``colour_strength``). Then the face box is blended from
    full swapped weight in the interior to zero at the box edge over a border
    band of ``feather`` times the box size. Pixels outside the box are the
    untouched original target. A feathered rectangle keeps the whole detected
    face (including box corners) while producing no hard edge at the box.
    """
    feather = max(0.0, min(0.45, float(feather)))
    colour_strength = max(0.0, min(1.0, float(colour_strength)))
    # Colour-match over the detected face box, but feather over the expanded
    # mask box so swapped hair/ears past the tight detector box survive.
    tr, tg, tb, tn = _face_mean(original_target, box)
    sr, sg, sb, sn = _face_mean(swapped, box)
    if tn and sn and colour_strength > 0.0:
        shift_r = (tr - sr) * colour_strength
        shift_g = (tg - sg) * colour_strength
        shift_b = (tb - sb) * colour_strength
    else:
        shift_r = shift_g = shift_b = 0.0

    mask = crop.expand_box(box, crop.FACEMASK_MARGIN)
    bx, by, bw, bh = mask["x"], mask["y"], mask["w"], mask["h"]
    out = original_target.copy()
    x0 = max(0, int(math.floor(bx)))
    x1 = min(original_target.width, int(math.ceil(bx + bw)))
    y0 = max(0, int(math.floor(by)))
    y1 = min(original_target.height, int(math.ceil(by + bh)))
    border_x = max(1e-6, bw * feather)
    border_y = max(1e-6, bh * feather)
    opx = out.pixels
    spx = swapped.pixels
    tpx = original_target.pixels
    w = original_target.width
    for y in range(y0, y1):
        row = y * w
        cy = y + 0.5
        ty = min((cy - by) / border_y, (by + bh - cy) / border_y)
        if feather <= 0.0:
            ty = 1.0
        for x in range(x0, x1):
            cx = x + 0.5
            if feather <= 0.0:
                weight = 1.0
            else:
                tx = min((cx - bx) / border_x, (bx + bw - cx) / border_x)
                t = min(1.0, max(0.0, min(tx, ty)))
                weight = t * t * (3.0 - 2.0 * t)
            idx = (row + x) * 3
            inv = 1.0 - weight
            srp = spx[idx] + shift_r
            sgp = spx[idx + 1] + shift_g
            sbp = spx[idx + 2] + shift_b
            opx[idx] = _clamp8(weight * srp + inv * tpx[idx])
            opx[idx + 1] = _clamp8(weight * sgp + inv * tpx[idx + 1])
            opx[idx + 2] = _clamp8(weight * sbp + inv * tpx[idx + 2])
    return out


__all__ = ["DEFAULT_FEATHER", "DEFAULT_COLOUR_STRENGTH", "composite_face"]
