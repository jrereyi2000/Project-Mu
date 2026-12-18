"""Face-box geometry, cropping and ellipse helpers (stdlib only)."""

from __future__ import annotations

import math
from typing import Any, Mapping, Optional

from swapforge.raster import Image

#: Composite/QA mask is the detected face box expanded by this margin so the
#: whole swapped face region (including hair/ears past the tight detector box)
#: is kept before feathering to the original target.
FACEMASK_MARGIN = 0.15


def normalise_box(box: Any) -> dict:
    """Return a clamped-ish ``{x, y, w, h}`` float dict from a box shape."""
    if isinstance(box, Mapping):
        x = box.get("x", box.get("left", 0))
        y = box.get("y", box.get("top", 0))
        w = box.get("w", box.get("width"))
        h = box.get("h", box.get("height"))
    elif isinstance(box, (list, tuple)) and len(box) == 4:
        # [x1, y1, x2, y2] is accepted only via explicit conversion helpers;
        # the canonical box is x/y/w/h.
        x, y, w, h = box
    else:
        raise ValueError(f"malformed face box: {box!r}")
    try:
        x, y, w, h = float(x), float(y), float(w), float(h)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"malformed face box: {box!r}") from exc
    if w <= 0 or h <= 0:
        raise ValueError(f"face box has non-positive size: {box!r}")
    return {"x": x, "y": y, "w": w, "h": h}


def clamp_box(box: Mapping[str, Any], width: int,
              height: int) -> tuple[int, int, int, int]:
    """Clamp a box to an image and return integer ``(x, y, w, h)``."""
    b = normalise_box(box)
    x0 = max(0, min(width - 1, int(round(b["x"]))))
    y0 = max(0, min(height - 1, int(round(b["y"]))))
    x1 = max(x0 + 1, min(width, int(round(b["x"] + b["w"]))))
    y1 = max(y0 + 1, min(height, int(round(b["y"] + b["h"]))))
    return x0, y0, x1 - x0, y1 - y0


def crop_face(image: Image, box: Mapping[str, Any]) -> Image:
    """Crop the face rectangle (clamped to the image) from ``image``."""
    x, y, w, h = clamp_box(box, image.width, image.height)
    return image.crop(x, y, w, h)


def box_ellipse(box: Mapping[str, Any]) -> tuple[float, float, float, float]:
    """Return ``(cx, cy, rx, ry)`` for the ellipse inscribed in ``box``."""
    b = normalise_box(box)
    cx = b["x"] + b["w"] / 2.0
    cy = b["y"] + b["h"] / 2.0
    return cx, cy, b["w"] / 2.0, b["h"] / 2.0


def ellipse_distance(x: float, y: float,
                     ellipse: tuple[float, float, float, float]) -> float:
    cx, cy, rx, ry = ellipse
    dx = (x - cx) / rx
    dy = (y - cy) / ry
    return math.hypot(dx, dy)


def box_to_list(box: Mapping[str, Any]) -> list[float]:
    b = normalise_box(box)
    return [round(b["x"], 3), round(b["y"], 3),
            round(b["w"], 3), round(b["h"], 3)]


def box_iou(a: Mapping[str, Any], b: Mapping[str, Any]) -> float:
    ax1, ay1 = a["x"], a["y"]
    ax2, ay2 = ax1 + a["w"], ay1 + a["h"]
    bx1, by1 = b["x"], b["y"]
    bx2, by2 = bx1 + b["w"], by1 + b["h"]
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    iw = max(0.0, ix2 - ix1)
    ih = max(0.0, iy2 - iy1)
    inter = iw * ih
    if inter <= 0:
        return 0.0
    union = a["w"] * a["h"] + b["w"] * b["h"] - inter
    return inter / union if union > 0 else 0.0


def expand_box(box: Mapping[str, Any], margin: float = FACEMASK_MARGIN) -> dict:
    """Expand a face box by ``margin`` of its width/height on each side."""
    b = normalise_box(box)
    mx = b["w"] * float(margin)
    my = b["h"] * float(margin)
    return {"x": b["x"] - mx, "y": b["y"] - my,
            "w": b["w"] + 2.0 * mx, "h": b["h"] + 2.0 * my}


def central_box(width: int, height: int) -> dict:
    """Deterministic square central face box used by the mock backend."""
    side = max(1, int(round(min(width * 0.38, height * 0.42))))
    x = max(0, (width - side) // 2)
    y = max(0, int(round(height * 0.18)))
    if y + side > height:
        y = max(0, height - side)
    return {"x": float(x), "y": float(y), "w": float(side), "h": float(side)}


__all__ = [
    "normalise_box",
    "clamp_box",
    "crop_face",
    "box_ellipse",
    "ellipse_distance",
    "box_to_list",
    "box_iou",
    "expand_box",
    "FACEMASK_MARGIN",
    "central_box",
]
