"""Pure-stdlib quality-gate primitives shared by FaceForge and SwapForge.

The gate in the IdentityPack contract is:

* front plus at least one 3/4 and one profile (see ``forgecore.identity``);
* face box at least 512 px on its short side;
* no occlusion;
* ArcFace self-consistency cosine >= 0.6;
* sharpness at or above the sharpness floor.

This module carries the measurable primitives only -- geometry, Laplacian
sharpness, cosine similarity, and threshold helpers. Image decoding and ArcFace
embedding are injected or supplied by an optional renderer/backend, so importing
ForgeCore never needs Pillow, OpenCV, numpy or InsightFace.
"""

from __future__ import annotations

import math
from typing import Any, Mapping, Optional, Sequence

#: Gate defaults frozen by the IdentityPack v1 contract.
MIN_FACE_PX = 512
MIN_SELF_COSINE = 0.6
SHARPNESS_FLOOR = 50.0


# ---------------------------------------------------------------------------
# Geometry -- face boxes
# ---------------------------------------------------------------------------

def face_box_size(box: Any) -> Optional[tuple[float, float]]:
    """Return ``(width, height)`` for a face box, or ``None`` if malformed.

    Accepted shapes: ``{"x", "y", "w", "h"}``, ``{"x", "y", "width", "height"}``,
    ``{"left", "top", "width", "height"}`` or a sequence ``[x, y, w, h]``.
    """
    if isinstance(box, Mapping):
        width = box.get("w", box.get("width"))
        height = box.get("h", box.get("height"))
    elif isinstance(box, (list, tuple)) and len(box) == 4:
        width, height = box[2], box[3]
    else:
        return None
    try:
        w, h = float(width), float(height)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(w) and math.isfinite(h)) or w <= 0 or h <= 0:
        return None
    return w, h


def face_box_reasons(view: str, box: Any, min_px: int = MIN_FACE_PX) -> list[str]:
    """Every reason ``box`` fails the face-size gate for ``view`` (empty = ok)."""
    size = face_box_size(box)
    if size is None:
        return [f"qa: face box for {view!r} is missing or malformed"]
    w, h = size
    if min(w, h) < min_px:
        return [
            f"qa: {view} face box is {w:g}x{h:g} px; "
            f"short side {min(w, h):g} px < {min_px} px"
        ]
    return []


#: Older spelling used in early drafts.
gate_face_box = face_box_reasons
face_box_check = face_box_reasons


# ---------------------------------------------------------------------------
# Sharpness -- variance of the 4-neighbour Laplacian on a grayscale image
# ---------------------------------------------------------------------------

def _gray_matrix(gray: Any, width: Optional[int] = None,
                 height: Optional[int] = None) -> list[list[float]]:
    if isinstance(gray, (bytes, bytearray, memoryview)):
        values = list(gray)
    else:
        values = list(gray)
    if not values:
        return []
    if width is None and isinstance(values[0], (list, tuple, bytes, bytearray, memoryview)):
        return [[float(v) for v in row] for row in values]
    if width is None:
        raise ValueError("width is required for a flat grayscale buffer")
    width = int(width)
    if width <= 0:
        raise ValueError("width must be positive")
    if height is not None and int(height) * width != len(values):
        raise ValueError(
            f"height*width ({int(height) * width}) != pixel count ({len(values)})")
    return [[float(v) for v in values[start:start + width]]
            for start in range(0, len(values), width)]


def laplacian_variance(gray: Any, width: Optional[int] = None,
                       height: Optional[int] = None) -> float:
    """Variance of the 4-neighbour Laplacian response over the image interior.

    Accepts a flat row-major sequence with ``width`` (and optional ``height``)
    or a sequence of rows. Pure stdlib; typical scores on sharp photographic
    crops are well above 50, blurred/flat ones near 0.
    """
    matrix = _gray_matrix(gray, width, height)
    rows = len(matrix)
    if rows < 3:
        return 0.0
    cols = min(len(row) for row in matrix)
    if cols < 3:
        return 0.0
    responses: list[float] = []
    for y in range(1, rows - 1):
        up, mid, down = matrix[y - 1], matrix[y], matrix[y + 1]
        for x in range(1, cols - 1):
            responses.append(
                up[x] + down[x] + mid[x - 1] + mid[x + 1] - 4.0 * mid[x])
    if not responses:
        return 0.0
    mean = sum(responses) / len(responses)
    return sum((value - mean) ** 2 for value in responses) / len(responses)


def sharpness_reasons(view: str, score: Any,
                      floor: float = SHARPNESS_FLOOR) -> list[str]:
    """Every reason ``score`` fails the sharpness gate (empty = ok)."""
    if score is None or isinstance(score, bool):
        return [f"qa: sharpness for {view!r} is missing"]
    try:
        value = float(score)
    except (TypeError, ValueError):
        return [f"qa: sharpness for {view!r} is not a number ({score!r})"]
    if not math.isfinite(value):
        return [f"qa: sharpness for {view!r} is not finite ({score!r})"]
    if value < floor:
        return [f"qa: {view} sharpness {value:g} < floor {floor:g}"]
    return []


gate_sharpness = sharpness_reasons
sharpness_check = sharpness_reasons


# ---------------------------------------------------------------------------
# Occlusion
# ---------------------------------------------------------------------------

def occlusion_clear(value: Any) -> bool:
    """True only for an explicit "not occluded" result.

    Accepted clear shapes: ``False``, an empty list/dict/tuple/set, the strings
    ``"none"``/``"clear"``/``"no"``, or a mapping with ``occluded: False``.
    """
    if value is False:
        return True
    if isinstance(value, str):
        return value.strip().lower() in ("none", "clear", "no", "false", "ok")
    if isinstance(value, (list, tuple, set)):
        return len(value) == 0
    if isinstance(value, Mapping):
        if "occluded" in value:
            return occlusion_clear(value["occluded"])
        if "occlusions" in value:
            return occlusion_clear(value["occlusions"])
        if not value:
            return True
        # A per-occluder map {name: false} is clear only when every entry is clear.
        return all(occlusion_clear(item) for item in value.values())
    return False


def occlusion_reasons(view: str, value: Any) -> list[str]:
    """Every reason the occlusion result fails for ``view`` (empty = ok)."""
    if value is None:
        return [f"qa: occlusion result for {view!r} is missing"]
    if occlusion_clear(value):
        return []
    if isinstance(value, (list, tuple, set)):
        named = ", ".join(str(item) for item in value)
        return [f"qa: {view} is occluded ({named})"]
    if isinstance(value, Mapping):
        named = ", ".join(str(key) for key, item in value.items()
                          if not occlusion_clear(item)) or "occluded"
        return [f"qa: {view} is occluded ({named})"]
    return [f"qa: {view} is occluded"]


gate_occlusion = occlusion_reasons
occlusion_check = occlusion_reasons


# ---------------------------------------------------------------------------
# Identity -- cosine similarity and self-consistency
# ---------------------------------------------------------------------------

def cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    """Cosine similarity of two numeric vectors; 0.0 when either is zero."""
    left = [float(x) for x in a]
    right = [float(x) for x in b]
    if len(left) != len(right):
        raise ValueError(
            f"cosine vectors differ in length: {len(left)} vs {len(right)}")
    if not left:
        return 0.0
    dot = sum(x * y for x, y in zip(left, right))
    na = math.sqrt(sum(x * x for x in left))
    nb = math.sqrt(sum(y * y for y in right))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


#: Short alias.
cosine = cosine_similarity


def self_consistency(embeddings: Any,
                     reference: Optional[str] = None) -> dict:
    """Compare each view embedding to the reference (front by default).

    ``embeddings`` may be a mapping ``{view: vector}`` or a sequence of vectors.
    Returns ``{"reference", "values", "min", "mean"}``; ``min`` is the gate
    score. A single vector scores 1.0 against itself.
    """
    if isinstance(embeddings, Mapping):
        items = [(str(key), value) for key, value in embeddings.items()]
    else:
        items = [(str(index), value) for index, value in enumerate(embeddings)]
    if not items:
        return {"reference": None, "values": {}, "min": 0.0, "mean": 0.0}
    names = [key for key, _ in items]
    if reference is None or reference not in names:
        reference = "front" if "front" in names else names[0]
    ref_index = names.index(reference)
    ref_vector = items[ref_index][1]
    values: dict[str, float] = {}
    for key, vector in items:
        if key == reference:
            continue
        values[key] = round(cosine_similarity(ref_vector, vector), 6)
    if not values:
        values[reference] = 1.0
        score = 1.0
        mean = 1.0
    else:
        score = min(values.values())
        mean = sum(values.values()) / len(values)
    return {
        "reference": reference,
        "values": values,
        "min": round(score, 6),
        "mean": round(mean, 6),
    }


def self_cosine(embeddings: Any, reference: Optional[str] = None) -> float:
    """The minimum self-consistency cosine (the gated number)."""
    return float(self_consistency(embeddings, reference)["min"])


def self_cosine_reasons(score: Any,
                        floor: float = MIN_SELF_COSINE) -> list[str]:
    """Every reason ``score`` fails the self-cosine gate (empty = ok)."""
    if score is None or isinstance(score, bool):
        return ["qa: self-cosine score is missing"]
    if isinstance(score, Mapping):
        if "min" in score:
            return self_cosine_reasons(score["min"], floor)
        if not score:
            return ["qa: self-cosine score is empty"]
        score = min(score.values())
    try:
        value = float(score)
    except (TypeError, ValueError):
        return [f"qa: self-cosine score is not a number ({score!r})"]
    if not math.isfinite(value):
        return [f"qa: self-cosine score is not finite ({score!r})"]
    if value < floor:
        return [f"qa: self-cosine {value:.3f} < floor {floor:.3f}"]
    return []


gate_self_cosine = self_cosine_reasons
self_cosine_check = self_cosine_reasons


__all__ = [
    "MIN_FACE_PX",
    "MIN_SELF_COSINE",
    "SHARPNESS_FLOOR",
    "face_box_size",
    "face_box_reasons",
    "gate_face_box",
    "face_box_check",
    "laplacian_variance",
    "sharpness_reasons",
    "gate_sharpness",
    "sharpness_check",
    "occlusion_clear",
    "occlusion_reasons",
    "gate_occlusion",
    "occlusion_check",
    "cosine_similarity",
    "cosine",
    "self_consistency",
    "self_cosine",
    "self_cosine_reasons",
    "gate_self_cosine",
    "self_cosine_check",
]
