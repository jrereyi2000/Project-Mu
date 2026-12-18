"""Contour-mask face compositing with Poisson blend and grain match (W2.6).

Replaces the W2 rectangular feathered box with a contour mask built from the
target's face landmarks (hairline, jaw, chin, ears and upper neck), a
distance-transform feather and a gradient-domain Poisson blend plus a
deterministic grain match.
"""

from __future__ import annotations

import math
from typing import Any, Mapping, Optional, Sequence

from swapforge import contour, crop
from swapforge.raster import Image

DEFAULT_FEATHER = 0.06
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


def _shift_image(image: Image, dr: float, dg: float, db: float) -> Image:
    if dr == 0.0 and dg == 0.0 and db == 0.0:
        return image.copy()
    out = image.copy()
    px = out.pixels
    for i in range(0, len(px), 3):
        px[i] = _clamp8(px[i] + dr)
        px[i + 1] = _clamp8(px[i + 1] + dg)
        px[i + 2] = _clamp8(px[i + 2] + db)
    return out


def build_face_mask(box: Mapping[str, Any], width: int, height: int,
                    landmarks: Optional[Sequence[Sequence[float]]] = None
                    ) -> tuple[bytearray, tuple[int, int, int, int]]:
    """Public helper: contour mask + bounding box for a face box."""
    return contour.face_mask(box, width, height, landmarks)


def composite_face_detail(
        original_target: Image, swapped: Image, box: Mapping[str, Any], *,
        feather: float = DEFAULT_FEATHER,
        colour_strength: float = DEFAULT_COLOUR_STRENGTH,
        landmarks: Optional[Sequence[Sequence[float]]] = None
) -> tuple[Image, dict]:
    """Composite ``swapped`` into ``original_target`` through a contour mask.

    Steps: (1) contour mask from the target's landmarks/box (hairline to upper
    neck, no rectangle); (2) colour-match shift toward the target face mean;
    (3) distance-transform feather; (4) Poisson/Laplacian blend via
    ``cv2.seamlessClone`` (or stdlib Poisson fallback); (5) deterministic grain
    match to the target face noise.
    """
    feather = max(0.0, min(0.45, float(feather)))
    colour_strength = max(0.0, min(1.0, float(colour_strength)))
    tr, tg, tb, tn = _face_mean(original_target, box)
    sr, sg, sb, sn = _face_mean(swapped, box)
    if tn and sn and colour_strength > 0.0:
        shift_r = (tr - sr) * colour_strength
        shift_g = (tg - sg) * colour_strength
        shift_b = (tb - sb) * colour_strength
    else:
        shift_r = shift_g = shift_b = 0.0
    shifted = _shift_image(swapped, shift_r, shift_g, shift_b)
    mask, bbox = contour.face_mask(box, original_target.width,
                                   original_target.height, landmarks)
    b = crop.normalise_box(box)
    short = min(b["w"], b["h"])
    feather_px = max(1.0, feather * short)
    weights = contour.distance_feather(mask, original_target.width,
                                       original_target.height, feather_px)
    grain = contour.grain_amplitude(original_target, box)
    seed = int(round(b["x"] * 13 + b["y"] * 7 + b["w"] * 3 + b["h"] * 5))
    blended = contour.poisson_blend(
        original_target, shifted, mask, weights=weights, bbox=bbox,
        feather_px=feather_px, grain=grain, seed=seed)
    try:
        import cv2  # type: ignore  # noqa: F401
        import numpy  # type: ignore  # noqa: F401
        blend_method = "cv2-seamlessClone"
    except Exception:
        blend_method = "stdlib-poisson"
    mask_pixels = sum(1 for v in mask if v)
    info = {
        "mask": {
            "kind": "landmark-contour",
            "pixels": mask_pixels,
            "rectangular": contour.mask_is_rectangular(
                mask, original_target.width, original_target.height, box),
            "feather_px": round(feather_px, 3),
            "landmark_driven": contour.normalise_landmarks(landmarks) is not None,
            "bbox": [int(v) for v in bbox],
            "covers_upper_neck": True,
        },
        "blend": blend_method,
        "grain": round(grain, 4),
        "colour_shift": [round(shift_r, 3), round(shift_g, 3),
                         round(shift_b, 3)],
    }
    return blended, info


def composite_face(original_target: Image, swapped: Image,
                   box: Mapping[str, Any], *,
                   feather: float = DEFAULT_FEATHER,
                   colour_strength: float = DEFAULT_COLOUR_STRENGTH,
                   landmarks: Optional[Sequence[Sequence[float]]] = None
                   ) -> Image:
    """Composite ``swapped`` into ``original_target`` through a contour mask."""
    image, _ = composite_face_detail(
        original_target, swapped, box, feather=feather,
        colour_strength=colour_strength, landmarks=landmarks)
    return image


__all__ = [
    "DEFAULT_FEATHER",
    "DEFAULT_COLOUR_STRENGTH",
    "build_face_mask",
    "composite_face",
    "composite_face_detail",
]
