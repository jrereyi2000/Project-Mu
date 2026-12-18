"""SwapForge QA metrics and threshold gate (stdlib only).

QA scores four dimensions of one image swap:

* **identity** -- cosine between the IdentityPack reference face embedding and
  the swapped output face embedding (threshold ``identity_min_cosine``, 0.60,
  the same floor as the IdentityPack self-consistency gate);
* **seam** -- excess luminance discontinuity across the face-mask boundary
  compared with the original target's own boundary gradient
  (``seam_max``);
* **colour** -- mean RGB difference of the swapped face interior from the
  target face interior (``colour_max``) and across the mask boundary
  (``colour_boundary_max``);
* **occlusion** -- dark-pixel fraction and contrast inside the face ellipse
  (``occlusion_max_dark_fraction``, ``occlusion_min_contrast``).

Every threshold is in ``THRESHOLDS`` and copied into each QA report so the
fixture summary is self-describing.
"""

from __future__ import annotations

import hashlib
import math
from typing import Any, Mapping, Optional

from forgecore.qa import cosine_similarity
from swapforge import crop, surface
from swapforge.raster import Image

THRESHOLDS = {
    "identity_min_cosine": 0.60,
    "seam_max": 0.06,
    "colour_max": 0.10,
    "colour_boundary_max": 0.10,
    "occlusion_max_dark_fraction": 0.35,
    "occlusion_min_contrast": 4.0,
    "skin_de_max": 8.0,
    "neck_de_max": 5.0,
    "chin_de_max": 5.0,
    "beard_coverage_max_female": 0.15,
    "hair_seam_max": 0.2,
    # Set from the measured W2.6 composite fixture (max 0.008618, rounded
    # up to 0.010; see docs/reference/SWAPFORGE.md).
    "jaw_seam_max": 0.010,
}

BOUNDARY_SAMPLES = 360


def _boundary_pairs(image: Image, box: Mapping[str, Any]
                    ) -> list[tuple[tuple[int, int], tuple[int, int]]]:
    """Adjacent pixel pairs straddling the four edges of the face box.

    The composite feathers the swapped face to zero weight at the box edge,
    so a proper blend has little excess step across these pairs; a hard paste
    or an unfeathered rectangle shows a high step here.
    """
    x0, y0, bw, bh = crop.clamp_box(box, image.width, image.height)
    x1, y1 = x0 + bw, y0 + bh
    candidates: list[tuple[tuple[int, int], tuple[int, int]]] = []
    # Top and bottom edges.
    for x in range(x0, x1):
        candidates.append(((x, y0), (x, y0 - 1)))
        candidates.append(((x, y1 - 1), (x, y1)))
    # Left and right edges.
    for y in range(y0, y1):
        candidates.append(((x0, y), (x0 - 1, y)))
        candidates.append(((x1 - 1, y), (x1, y)))
    valid = []
    for (ix, iy), (ox, oy) in candidates:
        if (ix < 0 or iy < 0 or ix >= image.width or iy >= image.height or
                ox < 0 or oy < 0 or ox >= image.width or oy >= image.height):
            continue
        valid.append(((ix, iy), (ox, oy)))
    if len(valid) > BOUNDARY_SAMPLES:
        stride = len(valid) / BOUNDARY_SAMPLES
        valid = [valid[int(i * stride)] for i in range(BOUNDARY_SAMPLES)]
    return valid


def seam_score(target: Image, output: Image,
               box: Mapping[str, Any]) -> dict:
    """Excess boundary discontinuity of ``output`` over ``target``."""
    pairs = _boundary_pairs(output, box)
    if not pairs:
        return {"score": 0.0, "boundary_delta": 0.0, "natural_delta": 0.0}
    out_delta = 0.0
    nat_delta = 0.0
    for (ix, iy), (ox, oy) in pairs:
        out_delta += abs(output.luma(ix, iy) - output.luma(ox, oy))
        nat_delta += abs(target.luma(ix, iy) - target.luma(ox, oy))
    count = len(pairs) * 255.0
    boundary = out_delta / count
    natural = nat_delta / count
    return {
        "score": round(max(0.0, boundary - natural), 6),
        "boundary_delta": round(boundary, 6),
        "natural_delta": round(natural, 6),
    }


def _ellipse_mean(image: Image, box: Mapping[str, Any],
                  radius: float = 0.70) -> tuple[float, float, float, int]:
    cx, cy, rx, ry = crop.box_ellipse(box)
    x0 = max(0, int(math.floor(cx - rx)))
    x1 = min(image.width, int(math.ceil(cx + rx)) + 1)
    y0 = max(0, int(math.floor(cy - ry)))
    y1 = min(image.height, int(math.ceil(cy + ry)) + 1)
    total_r = total_g = total_b = 0.0
    count = 0
    px = image.pixels
    w = image.width
    limit = radius * radius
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
                total_r += px[idx]
                total_g += px[idx + 1]
                total_b += px[idx + 2]
                count += 1
    if count == 0:
        return 0.0, 0.0, 0.0, 0
    return total_r / count, total_g / count, total_b / count, count


def colour_score(target: Image, output: Image,
                 box: Mapping[str, Any], *,
                 mask_box: Optional[Mapping[str, Any]] = None) -> dict:
    """Colour continuity: face interior vs target and mask boundary delta."""
    tr, tg, tb, tn = _ellipse_mean(target, box, radius=0.70)
    orr, og, ob, on = _ellipse_mean(output, box, radius=0.70)
    if tn == 0 or on == 0:
        face_delta = 0.0
    else:
        face_delta = (abs(tr - orr) + abs(tg - og) + abs(tb - ob)) / (3.0 * 255.0)
    pairs = _boundary_pairs(output, mask_box or box)
    if pairs:
        total = 0.0
        for (ix, iy), (ox, oy) in pairs:
            a = output.get_pixel(ix, iy)
            b = output.get_pixel(ox, oy)
            total += abs(a[0] - b[0]) + abs(a[1] - b[1]) + abs(a[2] - b[2])
        boundary_delta = total / (len(pairs) * 3.0 * 255.0)
    else:
        boundary_delta = 0.0
    return {
        "face_delta": round(face_delta, 6),
        "boundary_delta": round(boundary_delta, 6),
    }


def occlusion_score(image: Image, box: Mapping[str, Any]) -> dict:
    """Heuristic face occlusion: dark fraction and low contrast in ellipse."""
    cx, cy, rx, ry = crop.box_ellipse(box)
    x0 = max(0, int(math.floor(cx - rx)))
    x1 = min(image.width, int(math.ceil(cx + rx)) + 1)
    y0 = max(0, int(math.floor(cy - ry)))
    y1 = min(image.height, int(math.ceil(cy + ry)) + 1)
    px = image.pixels
    w = image.width
    n = 0
    dark = 0
    total = 0.0
    total_sq = 0.0
    for y in range(y0, y1):
        dy = (y + 0.5 - cy) / ry
        dy2 = dy * dy
        row = y * w
        for x in range(x0, x1):
            dx = (x + 0.5 - cx) / rx
            if dx * dx + dy2 > 0.81:  # radius 0.90
                continue
            idx = (row + x) * 3
            luma = 0.299 * px[idx] + 0.587 * px[idx + 1] + 0.114 * px[idx + 2]
            total += luma
            total_sq += luma * luma
            if luma < 12.0:
                dark += 1
            n += 1
    if n == 0:
        return {"occluded": True, "dark_fraction": 1.0, "contrast": 0.0}
    mean = total / n
    variance = max(0.0, total_sq / n - mean * mean)
    contrast = math.sqrt(variance)
    dark_fraction = dark / n
    occluded = (dark_fraction > THRESHOLDS["occlusion_max_dark_fraction"] or
                contrast < THRESHOLDS["occlusion_min_contrast"])
    return {
        "occluded": bool(occluded),
        "dark_fraction": round(dark_fraction, 6),
        "contrast": round(contrast, 4),
    }


def identity_score(reference_embedding: Optional[list[float]],
                   output_embedding: Optional[list[float]]) -> dict:
    if not reference_embedding or not output_embedding:
        return {"cosine": 0.0, "reference_present": bool(reference_embedding),
                "output_present": bool(output_embedding)}
    return {
        "cosine": round(cosine_similarity(reference_embedding,
                                          output_embedding), 6),
        "reference_present": True,
        "output_present": True,
    }


def evaluate_scores(scores: Mapping[str, Any],
                    thresholds: Optional[Mapping[str, Any]] = None) -> dict:
    """Apply thresholds to scored metrics and name every failure."""
    th = dict(THRESHOLDS)
    if thresholds:
        th.update(thresholds)
    reasons: list[str] = []
    identity = scores.get("identity") or {}
    cosine = float(identity.get("cosine", 0.0) or 0.0)
    if cosine < th["identity_min_cosine"]:
        reasons.append(
            f"identity cosine {cosine:.3f} < {th['identity_min_cosine']:.2f}")
    seam = scores.get("seam") or {}
    seam_value = float(seam.get("score", 0.0) or 0.0)
    if seam_value > th["seam_max"]:
        reasons.append(f"seam {seam_value:.4f} > {th['seam_max']:.4f}")
    colour = scores.get("colour") or {}
    face_delta = float(colour.get("face_delta", 0.0) or 0.0)
    if face_delta > th["colour_max"]:
        reasons.append(
            f"colour face delta {face_delta:.4f} > {th['colour_max']:.4f}")
    boundary_delta = float(colour.get("boundary_delta", 0.0) or 0.0)
    if boundary_delta > th["colour_boundary_max"]:
        reasons.append(
            f"colour boundary delta {boundary_delta:.4f} > "
            f"{th['colour_boundary_max']:.4f}")
    occlusion = scores.get("occlusion") or {}
    if occlusion.get("occluded"):
        reasons.append(
            "occlusion detected "
            f"(dark_fraction={float(occlusion.get('dark_fraction', 0.0)):.3f}, "
            f"contrast={float(occlusion.get('contrast', 0.0)):.2f})")
    skin_de = scores.get("skin_de")
    if skin_de is None:
        skin_de = (scores.get("skin") or {}).get("de", 0.0)
    skin_de_value = float(skin_de or 0.0)
    if skin_de_value > th["skin_de_max"]:
        reasons.append(
            f"skin_de {skin_de_value:.3f} > {th['skin_de_max']:.1f}")
    beard = scores.get("beard") or {}
    beard_coverage = scores.get("beard_coverage")
    if beard_coverage is None:
        beard_coverage = beard.get("coverage", 0.0)
    beard_value = float(beard_coverage or 0.0)
    female_pack = bool(beard.get("female_pack",
                                 scores.get("female_pack", False)))
    if female_pack and beard_value > th["beard_coverage_max_female"]:
        reasons.append(
            f"beard coverage {beard_value:.3f} > "
            f"{th['beard_coverage_max_female']:.2f} on female pack")
    hair_seam = scores.get("hair_seam")
    if hair_seam is None:
        hair_seam = (scores.get("hair") or {}).get("seam", 0.0)
    hair_seam_value = float(hair_seam or 0.0)
    if hair_seam_value > th["hair_seam_max"]:
        reasons.append(
            f"hair seam {hair_seam_value:.4f} > {th['hair_seam_max']:.2f}")
    for key, threshold_key in (("neck_de_left", "neck_de_max"),
                               ("neck_de_right", "neck_de_max"),
                               ("chin_de", "chin_de_max")):
        value = float(scores.get(key, 0.0) or 0.0)
        if value > th[threshold_key]:
            reasons.append(
                f"{key} {value:.3f} > {th[threshold_key]:.1f}")
    jaw_value = float(scores.get("jaw_seam", 0.0) or 0.0)
    if jaw_value > th["jaw_seam_max"]:
        reasons.append(
            f"jaw seam {jaw_value:.4f} > {th['jaw_seam_max']:.4f}")
    hair = scores.get("hair") or {}
    if hair.get("expected") and not hair.get("transferred"):
        reasons.append("hair not transferred (target hair kept)")
    if scores.get("alpha_preserved") is False:
        reasons.append("output alpha differs from target alpha")
    head_scale = scores.get("head_scale") or {}
    if head_scale.get("passed") is False:
        reasons.extend(head_scale["reasons"])
    if head_scale.get("body_framed"):
        skin = scores.get("skin") or {}
        pixels = skin.get("output_zone_pixels") or {}
        if not skin.get("pixels") or not pixels or not all(pixels.values()):
            reasons.append("insufficient skin samples at body resolution")
    return {
        "passed": not reasons,
        "reasons": reasons,
        "thresholds": th,
    }


def _head_scale(box: Mapping[str, Any], output_box: Optional[Mapping[str, Any]],
                fit: Mapping[str, Any], hair: Mapping[str, Any]) -> dict:
    face_width = output_box["w"] if output_box is not None else box["w"]
    fitted_width = max(face_width, hair["fitted_width"])
    reasons = []
    if fit["body_framed"]:
        if output_box is None:
            reasons.append("no output face at the target head position")
        if fit["shoulder_width"] is None:
            reasons.append("could not measure target shoulder width")
    if fitted_width > fit["width_limit"] + 1e-4:
        reasons.append("fitted head exceeds target scale or shoulder width limit")
    return {**fit, "face_width": round(face_width, 4),
            "head_width": round(fitted_width, 4),
            "ratio": round(fitted_width / box["w"], 5),
            "passed": not reasons, "reasons": reasons}


def evaluate_qa(target: Image, output: Image, box: Mapping[str, Any], *,
                reference_embedding: Optional[list[float]],
                output_embedding: Optional[list[float]],
                female_pack: bool = False,
                settings: Optional[Mapping[str, Any]] = None,
                landmarks: Optional[list[list[float]]] = None,
                source_image: Optional[Image] = None,
                source_box: Optional[Mapping[str, Any]] = None,
                source_alpha: Optional[bytes] = None,
                target_alpha: Optional[bytes] = None,
                output_alpha: Optional[bytes] = None,
                head_fit: Optional[Mapping[str, Any]] = None,
                output_box: Optional[Mapping[str, Any]] = None) -> dict:
    """Compute every QA metric for one output and apply the gate."""
    mask_box = crop.expand_box(box, crop.FACEMASK_MARGIN)
    settings = dict(settings or {})
    surface_metrics = surface.analyse_surface(
        target, output, box,
        female=bool(female_pack),
        keep_hat=bool(settings.get("keep_hat", False)),
        keep_jewellery=bool(settings.get("keep_jewellery", False)),
        keep_target_hair=bool(settings.get("keep_target_hair", False)),
        landmarks=landmarks,
        source_image=source_image, source_box=source_box,
        source_alpha=source_alpha, target_alpha=target_alpha, head_fit=head_fit)
    scores = {
        "identity": identity_score(reference_embedding, output_embedding),
        "seam": seam_score(target, output, mask_box),
        "colour": colour_score(target, output, box, mask_box=mask_box),
        "occlusion": occlusion_score(output, box),
        "skin": surface_metrics["skin"],
        "skin_de": surface_metrics["skin_de"],
        "neck_de_left": surface_metrics["neck_de_left"],
        "neck_de_right": surface_metrics["neck_de_right"],
        "chin_de": surface_metrics["chin_de"],
        "jaw_seam": surface_metrics["jaw_seam"],
        "jaw_seam_detail": surface_metrics.get("jaw_seam_detail"),
        "beard": surface_metrics["beard"],
        "beard_coverage": surface_metrics["beard_coverage"],
        "beard_removed": surface_metrics["beard_removed"],
        "hair": surface_metrics["hair"],
        "hair_seam": surface_metrics["hair_seam"],
        "hair_transferred": surface_metrics["hair_transferred"],
        "hair_coverage": surface_metrics["hair"]["coverage"],
        "headwear": surface_metrics["headwear"],
        "jewellery": surface_metrics["jewellery"],
    }
    if head_fit is not None:
        opaque = bytes([255]) * (target.width * target.height)
        before = hashlib.sha256(target_alpha if target_alpha is not None else opaque).hexdigest()
        after = hashlib.sha256(output_alpha if output_alpha is not None else opaque).hexdigest()
        scores["alpha_preserved"] = before == after and (
            target_alpha is None or output_alpha is not None)
        scores["alpha"] = {"target_sha256": before, "output_sha256": after,
                           "target_has_channel": target_alpha is not None,
                           "output_has_channel": output_alpha is not None}
        scores["head_scale"] = _head_scale(box, output_box, head_fit, scores["hair"])
        scores["resolution"] = {"target": [target.width, target.height],
                                "output": [output.width, output.height]}
    verdict = evaluate_scores(scores)
    scores.update(verdict)
    scores["box"] = {
        "x": round(float(box["x"]), 3),
        "y": round(float(box["y"]), 3),
        "w": round(float(box["w"]), 3),
        "h": round(float(box["h"]), 3),
    }
    return scores


__all__ = [
    "THRESHOLDS",
    "BOUNDARY_SAMPLES",
    "seam_score",
    "colour_score",
    "occlusion_score",
    "identity_score",
    "evaluate_scores",
    "evaluate_qa",
]
