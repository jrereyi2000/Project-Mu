"""SwapForge W2.5 surface-quality pass (stdlib only).

The W2 pipeline swaps identity geometry but leaves the target's surface
appearance: skin tone, beard/jaw shadow, headwear/hair and jewellery. This
module adds a deterministic, dependency-free surface stage that runs after
the existing composite pass:

* **skin transfer** -- sample skin from the target neck/upper chest, convert
  to CIELAB, shift the swapped face patch toward that reference and feather
  the transition to the face boundary;
* **beard/jaw cleanup** -- detect dark beard/jaw-shadow coverage on the lower
  face of the target (and residual output) and inpaint it with skin for
  identity packs marked female;
* **headwear/hair** -- detect hats/caps/headbands and target hair over the
  forehead and sides; mask them and replace them with the corresponding hair
  region of the IdentityPack front face. ``keep_hat`` retains the target hat;
* **jewellery** -- flag bright earrings/necklace in the target's ear and
  neckline zones; men keep them by default, women keep them only with
  ``keep_jewellery`` (otherwise they are inpainted away).

All thresholds and QA measurements live here / in :mod:`swapforge.qa`; the
core stays stdlib-only and never imports FaceForge, tools or project modules.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Mapping, Optional, Sequence

from swapforge import crop
from swapforge.raster import Image

DEFAULT_SKIN_STRENGTH = 0.85
HAIR_MARGIN = 0.22
HAIR_TOP_MARGIN = 0.45
HAIR_BOTTOM_FRACTION = 0.95

# Skin-transfer and surface heuristics (documented in docs/reference/SWAPFORGE.md).
SKIN_LUMA_MIN = 18.0
BEARD_DARK_RATIO = 0.62
NON_SKIN_DE = 13.0
SIDE_NON_SKIN_DE = 11.0
HEADWEAR_SMOOTH_STD = 16.0
JEWEL_LUMA_ABS = 150.0
JEWEL_LUMA_DELTA = 40.0
JEWEL_SAT_MAX = 0.42


def _clamp8(value: float) -> int:
    if value <= 0.0:
        return 0
    if value >= 255.0:
        return 255
    return int(value + 0.5)


def _clamp01(value: float) -> float:
    return 0.0 if value < 0.0 else (1.0 if value > 1.0 else value)


def _smoothstep(t: float) -> float:
    t = _clamp01(t)
    return t * t * (3.0 - 2.0 * t)


def _linear_to_srgb(c: float) -> float:
    if c <= 0.0031308:
        return 12.92 * c
    return 1.055 * (max(0.0, c) ** (1.0 / 2.4)) - 0.055


def _srgb_to_linear(c: float) -> float:
    c = c / 255.0
    if c <= 0.04045:
        return c / 12.92
    return ((c + 0.055) / 1.055) ** 2.4


def rgb_to_lab(r: float, g: float, b: float) -> tuple[float, float, float]:
    """Convert sRGB (0..255) to CIELAB (D65)."""
    lr = _srgb_to_linear(r)
    lg = _srgb_to_linear(g)
    lb = _srgb_to_linear(b)
    x = 0.4124564 * lr + 0.3575761 * lg + 0.1804375 * lb
    y = 0.2126729 * lr + 0.7151522 * lg + 0.0721750 * lb
    z = 0.0193339 * lr + 0.1191920 * lg + 0.9503041 * lb
    x /= 0.95047
    y /= 1.0
    z /= 1.08883
    eps = 216.0 / 24389.0
    kappa = 24389.0 / 27.0

    def f(t: float) -> float:
        if t > eps:
            return t ** (1.0 / 3.0)
        return (kappa * t + 16.0) / 116.0

    fx, fy, fz = f(x), f(y), f(z)
    return 116.0 * fy - 16.0, 500.0 * (fx - fy), 200.0 * (fy - fz)


def lab_to_rgb(L: float, a: float, b: float) -> tuple[float, float, float]:
    """Convert CIELAB (D65) back to sRGB floats in 0..255."""
    fy = (L + 16.0) / 116.0
    fx = fy + a / 500.0
    fz = fy - b / 200.0
    delta = 6.0 / 29.0
    eps = 216.0 / 24389.0

    def f_inv(t: float) -> float:
        if t > delta:
            return t * t * t
        return 3.0 * delta * delta * (t - 4.0 / 29.0)

    x = f_inv(fx) * 0.95047
    y = fy ** 3 if (L > 8.0) else L / (24389.0 / 27.0)
    z = f_inv(fz) * 1.08883
    lr = 3.2404542 * x - 1.5371385 * y - 0.4985314 * z
    lg = -0.9692660 * x + 1.8760108 * y + 0.0415560 * z
    lb = 0.0556434 * x - 0.2040259 * y + 1.0572252 * z
    return (
        max(0.0, min(255.0, _linear_to_srgb(lr) * 255.0)),
        max(0.0, min(255.0, _linear_to_srgb(lg) * 255.0)),
        max(0.0, min(255.0, _linear_to_srgb(lb) * 255.0)),
    )


def delta_e(lab_a: Sequence[float], lab_b: Sequence[float]) -> float:
    """CIE76 colour difference between two LAB triples."""
    return math.sqrt(
        (lab_a[0] - lab_b[0]) ** 2 +
        (lab_a[1] - lab_b[1]) ** 2 +
        (lab_a[2] - lab_b[2]) ** 2)


def _luma(r: float, g: float, b: float) -> float:
    return 0.299 * r + 0.587 * g + 0.114 * b


def _is_skin_rgb(r: float, g: float, b: float) -> bool:
    """Loose skin-tone predicate that rejects background and garments."""
    luma = _luma(r, g, b)
    if luma < SKIN_LUMA_MIN or luma > 252.0:
        return False
    mx = max(r, g, b)
    if mx <= 0.0:
        return False
    sat = (mx - min(r, g, b)) / mx
    if sat > 0.78:
        return False
    if r + 3.0 < g or g + 3.0 < b:
        return False
    return r >= g * 0.88 and g >= b * 0.85 and (r - b) >= 4.0


def _is_background(r: float, g: float, b: float) -> bool:
    """Near-black transparent/black studio backdrop used by headshots."""
    return _luma(r, g, b) < 8.0


def _region_mean_lab(image: Image, x0: int, y0: int, x1: int, y1: int,
                     *, step: int = 1,
                     skin_only: bool = True,
                     ) -> tuple[tuple[float, float, float], tuple[float, float, float], int]:
    """Mean RGB and LAB of qualifying pixels in a clamped region."""
    x0 = max(0, min(image.width, x0))
    y0 = max(0, min(image.height, y0))
    x1 = max(x0, min(image.width, x1))
    y1 = max(y0, min(image.height, y1))
    if x1 <= x0 or y1 <= y0:
        return (0.0, 0.0, 0.0), (0.0, 0.0, 0.0), 0
    px = image.pixels
    w = image.width
    sr = sg = sb = 0.0
    sl = sa = sb_lab = 0.0
    count = 0
    for y in range(y0, y1, step):
        row = y * w
        for x in range(x0, x1, step):
            idx = (row + x) * 3
            r, g, b = float(px[idx]), float(px[idx + 1]), float(px[idx + 2])
            if skin_only and not _is_skin_rgb(r, g, b):
                continue
            L, a, bb = rgb_to_lab(r, g, b)
            sr += r
            sg += g
            sb += b
            sl += L
            sa += a
            sb_lab += bb
            count += 1
    if count == 0:
        return (0.0, 0.0, 0.0), (0.0, 0.0, 0.0), 0
    return ((sr / count, sg / count, sb / count),
            (sl / count, sa / count, sb_lab / count), count)


def _sample_step(box: Mapping[str, Any]) -> int:
    b = crop.normalise_box(box)
    short = min(b["w"], b["h"])
    return max(1, int(short // 180))


def sample_target_skin(image: Image, box: Mapping[str, Any]) -> dict:
    """Sample the target's neck / upper-chest skin reference in LAB."""
    b = crop.normalise_box(box)
    x, y, w, h = b["x"], b["y"], b["w"], b["h"]
    step = _sample_step(b)
    neck_regions = [
        (x + 0.25 * w, y + 0.98 * h, x + 0.75 * w, y + 1.15 * h),
        (x + 0.25 * w, y + 1.15 * h, x + 0.75 * w, y + 1.30 * h),
    ]
    chest_region = (x + 0.25 * w, y + 1.30 * h,
                    x + 0.75 * w, y + 1.55 * h)

    def collect(regions):
        sr = sg = sb = sl = sa = sbb = 0.0
        n = 0
        for rx0, ry0, rx1, ry1 in regions:
            rgb, lab, count = _region_mean_lab(
                image, int(math.floor(rx0)), int(math.floor(ry0)),
                int(math.ceil(rx1)), int(math.ceil(ry1)), step=step)
            if count:
                sr += rgb[0] * count
                sg += rgb[1] * count
                sb += rgb[2] * count
                sl += lab[0] * count
                sa += lab[1] * count
                sbb += lab[2] * count
                n += count
        if n == 0:
            return None
        return ([sr / n, sg / n, sb / n],
                [sl / n, sa / n, sbb / n], n)

    neck = collect(neck_regions)
    chest = collect([chest_region])
    count = (neck[2] if neck else 0) + (chest[2] if chest else 0)
    if count >= 2:
        sr = sg = sb = sl = sa = sbb = 0.0
        for item in (neck, chest):
            if not item:
                continue
            rgb, lab, n = item
            sr += rgb[0] * n
            sg += rgb[1] * n
            sb += rgb[2] * n
            sl += lab[0] * n
            sa += lab[1] * n
            sbb += lab[2] * n
        all_rgb = [sr / count, sg / count, sb / count]
        all_lab = [sl / count, sa / count, sbb / count]
        source = "neck_upper_chest"
        chosen_rgb, chosen_lab, chosen_n = all_rgb, all_lab, count
        # Deep-shadowed neck under dark beard/jaw can read much darker than
        # the lit upper chest; when the chest skin is clearly lit and not a
        # highlight above the face skin, prefer it as the skin reference.
        if chest is not None and neck is not None:
            face = face_skin_reference(image, b)
            face_luma = _luma(*face["rgb"])
            chest_luma = _luma(*chest[0])
            all_luma = _luma(*all_rgb)
            if (face_luma > 0 and chest[2] >= max(8, count * 0.05) and
                    chest_luma < 0.80 * face_luma and
                    chest_luma > all_luma + 1.5):
                chosen_rgb, chosen_lab, chosen_n = chest
                source = "upper_chest_lit"
        return {
            "rgb": [round(v, 3) for v in chosen_rgb],
            "lab": [round(v, 3) for v in chosen_lab],
            "pixels": chosen_n,
            "source": source,
            "fallback": False,
        }
    # Fallback for tightly cropped faces with no neck pixels: sample the
    # lower face ellipse skin.
    cx, cy, rx, ry = crop.box_ellipse(b)
    x0 = max(0, int(math.floor(cx - rx)))
    x1 = min(image.width, int(math.ceil(cx + rx)) + 1)
    y0 = max(image.height // 2, int(math.floor(cy - ry)))
    y1 = min(image.height, int(math.ceil(cy + ry)) + 1)
    rgb, lab, n = _region_mean_lab(image, x0, y0, x1, y1, step=step)
    if n == 0:
        rgb, lab, n = _region_mean_lab(image, x0, y0, x1, y1, step=step,
                                       skin_only=False)
    return {
        "rgb": [round(v, 3) for v in rgb],
        "lab": [round(v, 3) for v in lab],
        "pixels": n,
        "source": "face_fallback",
        "fallback": True,
    }


def face_skin_reference(image: Image, box: Mapping[str, Any]) -> dict:
    """Sample upper-face (forehead/cheek) skin of ``image`` in LAB."""
    b = crop.normalise_box(box)
    x, y, w, h = b["x"], b["y"], b["w"], b["h"]
    step = _sample_step(b)
    cx, cy, rx, ry = crop.box_ellipse(b)
    x0 = int(math.floor(x + 0.16 * w))
    x1 = int(math.ceil(x + 0.84 * w))
    y0 = int(math.floor(y + 0.12 * h))
    y1 = int(math.ceil(y + 0.58 * h))
    x0 = max(0, x0)
    y0 = max(0, y0)
    x1 = min(image.width, x1)
    y1 = min(image.height, y1)
    px = image.pixels
    pw = image.width
    sum_r = sum_g = sum_b = 0.0
    sum_l = sum_a = sum_bb = 0.0
    count = 0
    for yy in range(y0, y1, step):
        row = yy * pw
        dy = (yy + 0.5 - cy) / ry
        for xx in range(x0, x1, step):
            dx = (xx + 0.5 - cx) / rx
            if dx * dx + dy * dy > 0.86 * 0.86:
                continue
            idx = (row + xx) * 3
            r, g, bch = float(px[idx]), float(px[idx + 1]), float(px[idx + 2])
            if not _is_skin_rgb(r, g, bch):
                continue
            L, a, bb = rgb_to_lab(r, g, bch)
            sum_r += r
            sum_g += g
            sum_b += bch
            sum_l += L
            sum_a += a
            sum_bb += bb
            count += 1
    if count == 0:
        rgb, lab, n = _region_mean_lab(image, x0, y0, x1, y1, step=step,
                                       skin_only=False)
        return {"rgb": list(rgb), "lab": list(lab), "pixels": n}
    return {
        "rgb": [round(sum_r / count, 3), round(sum_g / count, 3),
                round(sum_b / count, 3)],
        "lab": [round(sum_l / count, 3), round(sum_a / count, 3),
                round(sum_bb / count, 3)],
        "pixels": count,
    }


def _sample_bilinear(image: Image, sx: float, sy: float
                     ) -> tuple[float, float, float]:
    x = max(0.0, min(image.width - 1.0, sx))
    y = max(0.0, min(image.height - 1.0, sy))
    x0 = int(math.floor(x))
    y0 = int(math.floor(y))
    x1 = min(image.width - 1, x0 + 1)
    y1 = min(image.height - 1, y0 + 1)
    fx = x - x0
    fy = y - y0
    px = image.pixels
    w = image.width

    def pix(ix: int, iy: int) -> tuple[float, float, float]:
        idx = (iy * w + ix) * 3
        return float(px[idx]), float(px[idx + 1]), float(px[idx + 2])

    r00, g00, b00 = pix(x0, y0)
    r10, g10, b10 = pix(x1, y0)
    r01, g01, b01 = pix(x0, y1)
    r11, g11, b11 = pix(x1, y1)
    w00 = (1.0 - fx) * (1.0 - fy)
    w10 = fx * (1.0 - fy)
    w01 = (1.0 - fx) * fy
    w11 = fx * fy
    return (r00 * w00 + r10 * w10 + r01 * w01 + r11 * w11,
            g00 * w00 + g10 * w10 + g01 * w01 + g11 * w11,
            b00 * w00 + b10 * w10 + b01 * w01 + b11 * w11)


def transfer_skin(image: Image, target: Image, box: Mapping[str, Any], *,
                  strength: float = DEFAULT_SKIN_STRENGTH) -> tuple[Image, dict]:
    """Shift the swapped face patch toward the target neck/chest LAB skin.

    Returns the adjusted image and an info dict (target reference, face skin
    before/after, LAB delta, pixels changed).
    """
    strength = max(0.0, min(1.5, float(strength)))
    ref = sample_target_skin(target, box)
    ref_lab = tuple(ref["lab"])
    face = face_skin_reference(image, box)
    face_lab = tuple(face["lab"])
    out = image.copy()
    info = {
        "target_lab": [round(v, 3) for v in ref_lab],
        "face_before_lab": [round(v, 3) for v in face_lab],
        "strength": strength,
        "delta_lab": [0.0, 0.0, 0.0],
        "pixels": 0,
        "reference_source": ref.get("source"),
    }
    if (ref["pixels"] <= 0 or face["pixels"] <= 0 or strength <= 0.0 or
            ref.get("fallback")):
        info["face_after_lab"] = info["face_before_lab"]
        info["skipped"] = "no_confident_neck_skin_reference"
        return out, info
    dl = (ref_lab[0] - face_lab[0]) * strength
    da = (ref_lab[1] - face_lab[1]) * strength
    db = (ref_lab[2] - face_lab[2]) * strength
    info["delta_lab"] = [round(dl, 3), round(da, 3), round(db, 3)]
    cx, cy, rx, ry = crop.box_ellipse(box)
    pad = 1.18
    x0 = max(0, int(math.floor(cx - rx * pad)))
    x1 = min(out.width, int(math.ceil(cx + rx * pad)) + 1)
    y0 = max(0, int(math.floor(cy - ry * pad)))
    y1 = min(out.height, int(math.ceil(cy + ry * pad)) + 1)
    opx = out.pixels
    w = out.width
    changed = 0
    for y in range(y0, y1):
        row = y * w
        ny = (y + 0.5 - cy) / ry
        for x in range(x0, x1):
            nx = (x + 0.5 - cx) / rx
            d = math.sqrt(nx * nx + ny * ny)
            if d >= pad:
                continue
            if d <= 0.95:
                weight = 1.0
            else:
                weight = _smoothstep((pad - d) / (pad - 0.95))
            idx = (row + x) * 3
            r, g, b = float(opx[idx]), float(opx[idx + 1]), float(opx[idx + 2])
            L, aa, bb = rgb_to_lab(r, g, b)
            nr, ng, nb = lab_to_rgb(L + dl * weight,
                                    aa + da * weight,
                                    bb + db * weight)
            opx[idx] = _clamp8(nr)
            opx[idx + 1] = _clamp8(ng)
            opx[idx + 2] = _clamp8(nb)
            changed += 1
    info["pixels"] = changed
    after = face_skin_reference(out, box)
    info["face_after_lab"] = after["lab"]
    return out, info


def skin_ring_de(output: Image, box: Mapping[str, Any],
                 reference_lab: Sequence[float]) -> dict:
    """Mean ΔE of output skin pixels in the lower face / neck ring."""
    b = crop.normalise_box(box)
    cx, cy, rx, ry = crop.box_ellipse(b)
    ref_luma = 2.55 * float(reference_lab[0])
    step = _sample_step(b)
    px = output.pixels
    w = output.width
    x0 = max(0, int(math.floor(cx - rx)))
    x1 = min(output.width, int(math.ceil(cx + rx)) + 1)
    y0 = max(0, int(math.floor(cy - ry * 0.20)))
    y1 = min(output.height, int(math.ceil(cy + ry)) + 1)
    sum_l = sum_a = sum_b = 0.0
    total = 0.0
    count = 0
    ymin_skin = max(15.0, 0.50 * ref_luma)
    for y in range(y0, y1, step):
        row = y * w
        ny = (y + 0.5 - cy) / ry
        if ny < -0.20:
            continue
        for x in range(x0, x1, step):
            nx = (x + 0.5 - cx) / rx
            d = math.sqrt(nx * nx + ny * ny)
            if d < 0.72 or d > 0.98:
                continue
            idx = (row + x) * 3
            r, g, bb = float(px[idx]), float(px[idx + 1]), float(px[idx + 2])
            if not _is_skin_rgb(r, g, bb):
                continue
            if _luma(r, g, bb) < ymin_skin:
                continue
            lab = rgb_to_lab(r, g, bb)
            sum_l += lab[0]
            sum_a += lab[1]
            sum_b += lab[2]
            total += delta_e(lab, reference_lab)
            count += 1
    if count == 0:
        return {"de": 0.0, "pixels": 0,
                "reference_lab": [round(v, 3) for v in reference_lab]}
    mean_lab = (sum_l / count, sum_a / count, sum_b / count)
    return {
        "de": round(delta_e(mean_lab, reference_lab), 4),
        "pixel_mean_de": round(total / count, 4),
        "mean_lab": [round(v, 3) for v in mean_lab],
        "pixels": count,
        "reference_lab": [round(v, 3) for v in reference_lab],
    }


@dataclass
class BeardAnalysis:
    coverage: float
    skin_rgb: tuple[float, float, float]
    skin_lab: tuple[float, float, float]
    pixels: list[tuple[int, int]] = field(default_factory=list)
    region: tuple[int, int, int, int] = (0, 0, 0, 0)


def _in_mouth(dx_norm: float, dy_norm: float) -> bool:
    # Ellipse around the mouth so dark lips/teeth do not count as beard.
    return (abs(dx_norm) <= 0.30) and (-0.02 <= dy_norm <= 0.40)


def beard_analysis(image: Image, box: Mapping[str, Any]) -> BeardAnalysis:
    """Detect beard / jaw-shadow coverage in the lower face ellipse."""
    b = crop.normalise_box(box)
    ref = face_skin_reference(image, b)
    skin_rgb = tuple(ref["rgb"])
    skin_lab = tuple(ref["lab"])
    skin_luma = _luma(*skin_rgb)
    threshold = max(8.0, skin_luma * BEARD_DARK_RATIO)
    cx, cy, rx, ry = crop.box_ellipse(b)
    step = max(1, _sample_step(b))
    x0 = max(0, int(math.floor(b["x"] - 0.02 * b["w"])))
    x1 = min(image.width, int(math.ceil(b["x"] + 1.02 * b["w"])) + 1)
    y0 = max(0, int(math.floor(cy + 0.10 * ry)))
    y1 = min(image.height, int(math.ceil(b["y"] + b["h"])) + 1)
    px = image.pixels
    w = image.width
    total = 0
    dark = 0
    pixels: list[tuple[int, int]] = []
    for y in range(y0, y1, step):
        row = y * w
        ny = (y + 0.5 - cy) / ry
        for x in range(x0, x1, step):
            nx = (x + 0.5 - cx) / rx
            in_ellipse = nx * nx + ny * ny <= 0.98 * 0.98
            # Taper the jaw strip so the black backdrop at the box corners
            # is not mistaken for beard shadow.
            taper = (0.90 if ny <= 0.75 else
                     max(0.62, 0.90 - (ny - 0.75) * 0.95))
            in_jaw = (ny >= 0.45 and ny <= 1.0 and abs(nx) <= taper)
            if not (in_ellipse or in_jaw):
                continue
            if _in_mouth(nx, ny):
                continue
            idx = (row + x) * 3
            r, g, bb = float(px[idx]), float(px[idx + 1]), float(px[idx + 2])
            # Inside the face/jaw silhouette near-black pixels are beard /
            # hair shadow, not the transparent backdrop.
            # Ignore blue/green garments that touch the lower jaw.
            if bb > r * 1.25 and bb > g * 1.05:
                continue
            total += 1
            luma = _luma(r, g, bb)
            if luma < threshold:
                dark += 1
                pixels.append((x, y))
    coverage = (dark / total) if total else 0.0
    return BeardAnalysis(
        coverage=round(coverage, 6),
        skin_rgb=skin_rgb, skin_lab=skin_lab,
        pixels=pixels,
        region=(x0, y0, x1, y1))


def _dilate_coords(coords: Sequence[tuple[int, int]], radius: int,
                   width: int, height: int) -> set[tuple[int, int]]:
    if radius <= 0:
        return set(coords)
    out: set[tuple[int, int]] = set()
    for x, y in coords:
        for dy in range(-radius, radius + 1):
            yy = y + dy
            if yy < 0 or yy >= height:
                continue
            for dx in range(-radius, radius + 1):
                if dx * dx + dy * dy > radius * radius + 1:
                    continue
                xx = x + dx
                if 0 <= xx < width:
                    out.add((xx, yy))
    return out


def _inpaint_pixels(image: Image, coords: set[tuple[int, int]],
                    fallback: tuple[float, float, float], *,
                    passes: int = 2, feather: int = 0,
                    fill_pixels: Optional[Mapping[tuple[int, int],
                                                  tuple[float, float, float]]] = None
                    ) -> Image:
    """Fill ``coords`` with a diffused skin/background colour.

    With ``feather > 0`` the replaced mask edge is blurred so the inpainting
    does not leave a hard rectangular patch boundary. ``fill_pixels`` supplies
    per-pixel source-aligned colours (used to inpaint skin from the pack).
    """
    if not coords:
        return image.copy()
    out = image.copy()
    px = out.pixels
    w, h = out.width, out.height
    fr, fg, fb = fallback
    ordered = sorted(coords, key=lambda p: (p[1], p[0]))
    mask = bytearray(w * h)
    for x, y in coords:
        idx = (y * w + x) * 3
        mask[y * w + x] = 1
        color = fill_pixels.get((x, y)) if fill_pixels else None
        if color is None:
            color = (fr, fg, fb)
        px[idx] = _clamp8(color[0])
        px[idx + 1] = _clamp8(color[1])
        px[idx + 2] = _clamp8(color[2])
    neighbors = ((1, 0), (-1, 0), (0, 1), (0, -1),
                 (1, 1), (-1, -1), (1, -1), (-1, 1))
    for _ in range(max(0, passes)):
        snap = bytes(px)
        for x, y in ordered:
            sr = sg = sb = 0.0
            n = 0
            for dx, dy in neighbors:
                xx, yy = x + dx, y + dy
                if 0 <= xx < w and 0 <= yy < h:
                    j = (yy * w + xx) * 3
                    sr += snap[j]
                    sg += snap[j + 1]
                    sb += snap[j + 2]
                    n += 1
            if n:
                idx = (y * w + x) * 3
                px[idx] = _clamp8(0.5 * px[idx] + 0.5 * sr / n)
                px[idx + 1] = _clamp8(0.5 * px[idx + 1] + 0.5 * sg / n)
                px[idx + 2] = _clamp8(0.5 * px[idx + 2] + 0.5 * sb / n)
    if feather > 0:
        xs = [p[0] for p in ordered]
        ys = [p[1] for p in ordered]
        bx0, bx1 = max(0, min(xs) - feather), min(w, max(xs) + feather + 1)
        by0, by1 = max(0, min(ys) - feather), min(h, max(ys) + feather + 1)
        bw, bh = bx1 - bx0, by1 - by0
        local = bytearray(bw * bh)
        for x, y in ordered:
            if bx0 <= x < bx1 and by0 <= y < by1:
                local[(y - by0) * bw + (x - bx0)] = 1
        weights = _box_blur_mask(local, bw, bh, max(1, feather))
        orig = image.pixels
        for ly in range(bh):
            gy = by0 + ly
            row = gy * w
            for lx in range(bw):
                weight = weights[ly * bw + lx]
                if weight <= 0.004:
                    continue
                gx = bx0 + lx
                idx = (row + gx) * 3
                inv = 1.0 - weight
                px[idx] = _clamp8(weight * px[idx] + inv * orig[idx])
                px[idx + 1] = _clamp8(weight * px[idx + 1] + inv * orig[idx + 1])
                px[idx + 2] = _clamp8(weight * px[idx + 2] + inv * orig[idx + 2])
    return out


def cleanup_beard(output: Image, target: Image, box: Mapping[str, Any], *,
                  female: bool,
                  source_image: Optional[Image] = None,
                  source_box: Optional[Mapping[str, Any]] = None
                  ) -> tuple[Image, dict]:
    """Remove beard/jaw shadow for female packs by skin inpainting.

    When the pack front image is given, masked pixels are inpainted from the
    pack's own aligned lower-face/neck skin (then tone-matched by the skin
    transfer pass), preserving the identity's jaw and texture instead of a
    flat patch.
    """
    target_info = beard_analysis(target, box)
    info = {
        "target_coverage": target_info.coverage,
        "removed": False,
        "masked_pixels": 0,
        "fallback_rgb": [round(v, 3) for v in target_info.skin_rgb],
    }
    if not female:
        info["output_before_coverage"] = target_info.coverage
        return output.copy(), info
    b = crop.normalise_box(box)
    # Only clean beard-like pixels that are still visible in the output (plus
    # the target mask where the output itself is still dark); this preserves
    # the swapped face's own chin/lip detail wherever it already replaced the
    # target beard.
    out_info = beard_analysis(output, box)
    mask = set(out_info.pixels)
    if not mask:
        # Fallback: a visible target beard mask that survived as dark pixels.
        for x, y in target_info.pixels:
            idx = (y * output.width + x) * 3
            r = float(output.pixels[idx])
            g = float(output.pixels[idx + 1])
            bb = float(output.pixels[idx + 2])
            if _luma(r, g, bb) < max(8.0, _luma(*out_info.skin_rgb) *
                                      BEARD_DARK_RATIO):
                mask.add((x, y))
    # Expand the beard mask a little so its dark fringe is cleaned too.
    radius = max(1, int(round(min(b["w"], b["h"]) / 200.0)))
    mask = _dilate_coords(sorted(mask), radius, output.width, output.height)
    # Restrict the expanded mask to the lower-face/jaw zone (no forehead).
    cx, cy, rx, ry = crop.box_ellipse(b)

    def in_beard_zone(x: int, y: int) -> bool:
        nx = (x + 0.5 - cx) / rx
        ny = (y + 0.5 - cy) / ry
        if _in_mouth(nx, ny):
            return False
        if nx * nx + ny * ny <= 1.06 * 1.06 and ny >= 0.02:
            return True
        if ny >= 0.45 and ny <= 1.0 and abs(nx) <= 0.92:
            return True
        if ny > 1.0 and abs(nx) <= 0.55 and y <= b["y"] + 1.16 * b["h"]:
            return True
        return False

    limited: set[tuple[int, int]] = set()
    for x, y in mask:
        if in_beard_zone(x, y):
            limited.add((x, y))
    # The near-black beard silhouette just below the box bottom is not in
    # the coverage band; pick it up for cleanup too (tight neck strip only).
    for y in range(max(0, int(math.floor(b["y"] + b["h"]))),
                   min(output.height, int(math.ceil(b["y"] + 1.16 * b["h"]))) + 1):
        ny = (y + 0.5 - cy) / ry
        if ny <= 1.0:
            continue
        for x in range(max(0, int(math.floor(cx - rx))),
                       min(output.width, int(math.ceil(cx + rx)) + 1)):
            nx = (x + 0.5 - cx) / rx
            if abs(nx) > 0.55:
                continue
            r, g, bb = output.get_pixel(x, y)
            if _is_background(r, g, bb):
                continue
            if bb > r * 1.25 and bb > g * 1.05:
                continue
            if _luma(r, g, bb) < 18.0:
                limited.add((x, y))
    # Fallback tone from surviving lower-face skin (closer to the jaw/cheek
    # shading than the bright upper forehead).
    out_lower = beard_analysis(output, box)
    skin_luma = _luma(*out_lower.skin_rgb)
    thr = max(8.0, skin_luma * BEARD_DARK_RATIO)
    out_skin_ref = face_skin_reference(output, b)
    out_skin_luma = max(12.0, _luma(*out_skin_ref["rgb"]))
    sr = sg = sb = 0.0
    nskin = 0
    for y in range(max(0, int(cy + 0.15 * ry)),
                   min(output.height, int(cy + ry * 1.05))):
        ny = (y + 0.5 - cy) / ry
        for x in range(max(0, int(cx - rx * 0.85)),
                       min(output.width, int(cx + rx * 0.85) + 1)):
            nx = (x + 0.5 - cx) / rx
            if nx * nx + ny * ny > 0.90 * 0.90 or _in_mouth(nx, ny):
                continue
            idx = (y * output.width + x) * 3
            r = float(output.pixels[idx])
            g = float(output.pixels[idx + 1])
            bb = float(output.pixels[idx + 2])
            if _luma(r, g, bb) < thr:
                continue
            if bb > r * 1.25 and bb > g * 1.05:
                continue
            sr += r
            sg += g
            sb += bb
            nskin += 1
    if nskin:
        fallback = (sr / nskin, sg / nskin, sb / nskin)
    else:
        fallback = tuple(out_skin_ref["rgb"])
    if not any(fallback):
        fallback = tuple(target_info.skin_rgb)
    info["fallback_rgb"] = [round(v, 3) for v in fallback]
    feather = max(1, int(round(min(b["w"], b["h"]) * 0.022)))

    def _clean_skin_pixel(x: int, y: int) -> Optional[tuple[float, float, float]]:
        if x < 0 or y < 0 or x >= output.width or y >= output.height:
            return None
        idx = (y * output.width + x) * 3
        r = float(output.pixels[idx])
        g = float(output.pixels[idx + 1])
        bb = float(output.pixels[idx + 2])
        luma = _luma(r, g, bb)
        mx = max(r, g, bb)
        sat = (mx - min(r, g, bb)) / mx if mx > 0 else 1.0
        if luma < max(18.0, 0.55 * out_skin_luma):
            return None
        if sat > 0.55 or (bb > r * 1.20 and bb > g * 1.05):
            return None
        if not _is_skin_rgb(r, g, bb):
            return None
        return (r, g, bb)

    def reflected_skin_fill(coords: set[tuple[int, int]]
                            ) -> tuple[dict[tuple[int, int],
                                            tuple[float, float, float]], int]:
        """Inpaint beard pixels from clean skin elsewhere on the same face.

        Samples the cheek band beside the nose or the forehead above the
        brows of the already-swapped output, never the mouth/lips or hair.
        """
        if not coords:
            return {}, 0
        fill: dict[tuple[int, int], tuple[float, float, float]] = {}
        used = 0
        y_forehead = int(round(b["y"] + 0.19 * b["h"]))
        y_cheek = int(round(b["y"] + 0.48 * b["h"]))
        for x, y in coords:
            nx = (x + 0.5 - cx) / rx
            candidates: list[tuple[int, int]] = []
            # Side cheeks first, then shifted forehead, then centre forehead.
            side = 1.0 if nx >= 0.0 else -1.0
            candidates.append((int(round(cx + side * 0.60 * rx)), y_cheek))
            candidates.append((int(round(cx + side * 0.35 * rx)), y_cheek))
            candidates.append((int(round(cx + nx * 0.45 * rx)), y_forehead))
            candidates.append((int(round(cx + side * 0.20 * rx)), y_forehead))
            color = None
            for sx, sy in candidates:
                color = _clean_skin_pixel(sx, sy)
                if color is not None:
                    break
            if color is not None:
                fill[(x, y)] = color
                used += 1
        return fill, used

    fill_map, source_used = reflected_skin_fill(limited)
    info["skin_pixels"] = source_used
    cleaned = _inpaint_pixels(output, limited, tuple(fallback),
                              passes=1, feather=feather,
                              fill_pixels=fill_map)
    # Second pass: catch residual dark beard pixels left by the swap.
    residual = beard_analysis(cleaned, box)
    keep_extra = set(residual.pixels)
    if keep_extra:
        keep_extra = {p for p in keep_extra if in_beard_zone(*p)}
        if keep_extra:
            extra_fill, extra_used = reflected_skin_fill(keep_extra)
            info["skin_pixels"] += extra_used
            cleaned = _inpaint_pixels(cleaned, keep_extra,
                                      tuple(fallback), passes=2,
                                      feather=feather,
                                      fill_pixels=extra_fill)
            limited |= keep_extra
    info["masked_pixels"] = len(limited)
    info["removed"] = bool(limited)
    info["output_before_coverage"] = out_info.coverage
    return cleaned, info


@dataclass
class HeadwearAnalysis:
    detected: bool
    coverage: float
    hair_coverage: float
    band_luma_std: float
    non_skin_fraction: float
    zone: tuple[int, int, int, int]  # x0, y0, w, h local mask region
    mask: bytearray
    target_region: tuple[int, int, int, int]  # x0, y0, x1, y1


def headwear_analysis(image: Image, box: Mapping[str, Any]) -> HeadwearAnalysis:
    """Analyse hats/caps/headbands and target hair over forehead/sides."""
    b = crop.normalise_box(box)
    x, y, w, h = b["x"], b["y"], b["w"], b["h"]
    cx, cy, rx, ry = crop.box_ellipse(b)
    skin = face_skin_reference(image, b)
    skin_lab = tuple(skin["lab"])

    # --- headwear band above the face box (smooth solid hat/cap/headband) ---
    bx0 = max(0, int(math.floor(x + 0.15 * w)))
    bx1 = min(image.width, int(math.ceil(x + 0.85 * w)) + 1)
    by0 = max(0, int(math.floor(y - 0.18 * h)))
    by1 = min(image.height, int(math.ceil(y - 0.02 * h)) + 1)
    band_area = max(1, (bx1 - bx0) * (by1 - by0))
    px = image.pixels
    pw = image.width
    non_bg = 0
    non_skin = 0
    luma_vals: list[float] = []
    for yy in range(by0, by1):
        row = yy * pw
        for xx in range(bx0, bx1):
            idx = (row + xx) * 3
            r, g, bb = float(px[idx]), float(px[idx + 1]), float(px[idx + 2])
            if _is_background(r, g, bb):
                continue
            non_bg += 1
            luma = _luma(r, g, bb)
            luma_vals.append(luma)
            if delta_e(rgb_to_lab(r, g, bb), skin_lab) > 15.0:
                non_skin += 1
    non_bg_fraction = non_bg / band_area
    non_skin_fraction = (non_skin / non_bg) if non_bg else 0.0
    if len(luma_vals) > 1:
        mean_l = sum(luma_vals) / len(luma_vals)
        var_l = sum((v - mean_l) ** 2 for v in luma_vals) / len(luma_vals)
        luma_std = math.sqrt(var_l)
    else:
        luma_std = 0.0
    detected = bool(non_bg_fraction >= 0.45 and
                    non_skin_fraction >= 0.50 and
                    luma_std <= HEADWEAR_SMOOTH_STD)
    headwear_coverage = round(non_bg_fraction * non_skin_fraction, 6)

    # --- local head/hair mask region --------------------------------------
    mx0 = max(0, int(math.floor(x - HAIR_MARGIN * w)))
    mx1 = min(image.width, int(math.ceil(x + (1.0 + HAIR_MARGIN) * w)) + 1)
    my0 = max(0, int(math.floor(y - HAIR_TOP_MARGIN * h)))
    my1 = min(image.height, int(math.ceil(y + HAIR_BOTTOM_FRACTION * h)) + 1)
    mw = max(1, mx1 - mx0)
    mh = max(1, my1 - my0)
    mask = bytearray(mw * mh)
    masked = 0
    for yy in range(my0, my1):
        row = yy * pw
        ny = (yy + 0.5 - cy) / ry
        for xx in range(mx0, mx1):
            idx = (row + xx) * 3
            r, g, bb = float(px[idx]), float(px[idx + 1]), float(px[idx + 2])
            if _is_background(r, g, bb):
                continue
            nx = (xx + 0.5 - cx) / rx
            d = math.sqrt(nx * nx + ny * ny)
            de = delta_e(rgb_to_lab(r, g, bb), skin_lab)
            in_top = (yy < y + 0.08 * h and
                      yy >= y - HAIR_TOP_MARGIN * h and
                      xx >= x - 0.10 * w and xx <= x + 1.10 * w and
                      de > 16.0)
            in_side = ((xx < x + 0.02 * w or xx > x + 0.98 * w)
                       and yy >= y - 0.05 * h and
                       yy <= y + HAIR_BOTTOM_FRACTION * h)
            side_non_skin = in_side and d > 0.88 and (
                de > 16.0 or d > 1.08)
            if in_top or side_non_skin:
                mask[(yy - my0) * mw + (xx - mx0)] = 1
                masked += 1
    valid_area = max(1, mw * mh)
    hair_coverage = round(masked / valid_area, 6)
    return HeadwearAnalysis(
        detected=detected,
        coverage=headwear_coverage,
        hair_coverage=hair_coverage,
        band_luma_std=round(luma_std, 3),
        non_skin_fraction=round(non_skin_fraction, 4),
        zone=(mx0, my0, mw, mh),
        mask=mask,
        target_region=(mx0, my0, mx1, my1),
    )


def _box_blur_mask(mask: bytearray, w: int, h: int, radius: int) -> list[float]:
    """Separable box blur of a 0/1 mask using an integral image."""
    if radius <= 0:
        return [float(v) for v in mask]
    # Prefix sums along x then y.
    integ = [0] * ((w + 1) * (h + 1))
    for y in range(h):
        row_sum = 0
        base = y * w
        out_row = (y + 1) * (w + 1)
        prev_row = y * (w + 1)
        for x in range(w):
            row_sum += mask[base + x]
            integ[out_row + x + 1] = integ[prev_row + x + 1] + row_sum
    out = [0.0] * (w * h)
    for y in range(h):
        y0 = max(0, y - radius)
        y1 = min(h, y + radius + 1)
        for x in range(w):
            x0 = max(0, x - radius)
            x1 = min(w, x + radius + 1)
            total = (integ[y1 * (w + 1) + x1] -
                     integ[y0 * (w + 1) + x1] -
                     integ[y1 * (w + 1) + x0] +
                     integ[y0 * (w + 1) + x0])
            area = (x1 - x0) * (y1 - y0)
            out[y * w + x] = total / area if area else 0.0
    return out


def _map_axis(value: float, lo: float, hi: float,
              slo: float, shi: float, source_len: float,
              target_extent: tuple[float, float],
              *, scale_only: bool = False) -> float:
    """Map a target coordinate to source space, piecewise outside the box.

    Inside ``[lo, hi]`` the face box maps linearly to ``[slo, shi]`` (the same
    affine transform the backend used). Outside the box either the remaining
    target margin maps onto the source canvas outside the source face box
    (top/bottom, so the full hair above the head is used) or the same affine
    scale is kept and clamped (sides, keeping the hair beside the face).
    """
    ratio = (shi - slo) / (hi - lo) if hi > lo else 1.0
    if scale_only:
        mapped = slo + (value - lo) * ratio
        return max(0.0, min(source_len - 1.0, mapped))
    if value < lo:
        t_lo, t_hi = target_extent[0], lo
        if t_hi <= t_lo:
            return max(0.0, slo - 0.5)
        f = (value - t_lo) / (t_hi - t_lo)
        return f * slo
    if value > hi:
        t_lo, t_hi = hi, target_extent[1]
        if t_hi <= t_lo:
            return min(source_len - 1.0, shi + 0.5)
        f = (value - t_lo) / (t_hi - t_lo)
        return shi + f * ((source_len - 1.0) - shi)
    return slo + (value - lo) * ratio


def replace_headwear_hair(output: Image, target: Image,
                          source_image: Image,
                          source_box: Mapping[str, Any],
                          box: Mapping[str, Any], *,
                          keep_hat: bool = False) -> tuple[Image, dict]:
    """Replace target hat/hair with the IdentityPack front hair region."""
    analysis = headwear_analysis(target, box)
    info = {
        "detected": analysis.detected,
        "coverage": analysis.coverage,
        "hair_coverage": analysis.hair_coverage,
        "band_luma_std": analysis.band_luma_std,
        "kept": bool(keep_hat and analysis.detected),
        "removed": False,
        "replaced_pixels": 0,
    }
    if keep_hat and analysis.detected:
        return output.copy(), info
    if not any(analysis.mask):
        return output.copy(), info
    b = crop.normalise_box(box)
    sb = crop.normalise_box(source_box)
    mx0, my0, mw, mh = analysis.zone
    radius = max(1, int(round(min(b["w"], b["h"]) * 0.04)))
    weights = _box_blur_mask(analysis.mask, mw, mh, radius)
    out = output.copy()
    opx = out.pixels
    ow = out.width
    changed = 0
    target_x_extent = (float(mx0), float(mx0 + mw))
    target_y_extent = (float(my0), float(my0 + mh))
    for ly in range(mh):
        gy = my0 + ly
        row = gy * ow
        for lx in range(mw):
            weight = weights[ly * mw + lx]
            if weight <= 0.004:
                continue
            gx = mx0 + lx
            sx = _map_axis(gx + 0.5, b["x"], b["x"] + b["w"],
                           sb["x"], sb["x"] + sb["w"],
                           float(source_image.width), target_x_extent,
                           scale_only=True) - 0.5
            sy = _map_axis(gy + 0.5, b["y"], b["y"] + b["h"],
                           sb["y"], sb["y"] + sb["h"],
                           float(source_image.height), target_y_extent) - 0.5
            sr, sg, sbv = _sample_bilinear(source_image, sx, sy)
            # Don't paint the source's black backdrop over target side hair;
            # in the top/headwear zone the hat must still be replaced.
            in_top_zone = gy < b["y"] + 0.08 * b["h"]
            if (not in_top_zone and sr + sg + sbv < 24.0 and
                    _luma(*output.get_pixel(gx, gy)) > 12.0):
                continue
            idx = (row + gx) * 3
            inv = 1.0 - weight
            opx[idx] = _clamp8(weight * sr + inv * opx[idx])
            opx[idx + 1] = _clamp8(weight * sg + inv * opx[idx + 1])
            opx[idx + 2] = _clamp8(weight * sbv + inv * opx[idx + 2])
            changed += 1
    info["removed"] = bool(analysis.detected or changed)
    info["replaced_pixels"] = changed
    return out, info


def hair_seam_score(target: Image, output: Image,
                    box: Mapping[str, Any]) -> dict:
    """Excess luma step across the headwear/hair mask boundary."""
    analysis = headwear_analysis(target, box)
    mx0, my0, mw, mh = analysis.zone
    mask = analysis.mask
    pairs: list[tuple[tuple[int, int], tuple[int, int]]] = []
    directions = ((1, 0), (-1, 0), (0, 1), (0, -1))
    for ly in range(mh):
        base = ly * mw
        gy = my0 + ly
        for lx in range(mw):
            if not mask[base + lx]:
                continue
            for dx, dy in directions:
                nx, ny = lx + dx, ly + dy
                if nx < 0 or ny < 0 or nx >= mw or ny >= mh:
                    continue
                if mask[ny * mw + nx]:
                    continue
                gx = mx0 + lx
                ox, oy = gx + dx, gy + dy
                if 0 <= ox < target.width and 0 <= oy < target.height:
                    pairs.append(((gx, gy), (ox, oy)))
    if not pairs:
        return {"seam": 0.0, "pairs": 0, "masked_pixels": int(sum(mask))}
    if len(pairs) > 360:
        stride = len(pairs) / 360.0
        pairs = [pairs[int(i * stride)] for i in range(360)]
    out_total = 0.0
    nat_total = 0.0
    for (ix, iy), (ox, oy) in pairs:
        out_total += abs(output.luma(ix, iy) - output.luma(ox, oy))
        nat_total += abs(target.luma(ix, iy) - target.luma(ox, oy))
    denom = len(pairs) * 255.0
    boundary = out_total / denom
    natural = nat_total / denom
    return {
        "seam": round(max(0.0, boundary - natural), 6),
        "boundary_delta": round(boundary, 6),
        "natural_delta": round(natural, 6),
        "pairs": len(pairs),
        "masked_pixels": int(sum(mask)),
    }


@dataclass
class JewelleryAnalysis:
    earrings: bool
    necklace: bool
    earring_pixels: int
    necklace_pixels: int
    coords: list[tuple[int, int]]
    zone: tuple[int, int, int, int]


def _jewel_candidate(image: Image, x: int, y: int, skin_luma: float,
                     radius: int = 3) -> bool:
    px = image.pixels
    idx = (y * image.width + x) * 3
    r, g, b = float(px[idx]), float(px[idx + 1]), float(px[idx + 2])
    luma = _luma(r, g, b)
    mx = max(r, g, b)
    if mx <= 0:
        return False
    sat = (mx - min(r, g, b)) / mx
    if sat > JEWEL_SAT_MAX:
        return False
    bright = luma >= max(JEWEL_LUMA_ABS, skin_luma + JEWEL_LUMA_DELTA)
    white = luma >= 232.0 and sat <= 0.22
    if not (bright or white):
        return False
    # Jewellery is a small bright highlight: require local contrast so bright
    # blonde hair highlights and white collars are not flagged.
    x0 = max(0, x - radius)
    x1 = min(image.width, x + radius + 1)
    y0 = max(0, y - radius)
    y1 = min(image.height, y + radius + 1)
    total = 0.0
    count = 0
    for yy in range(y0, y1):
        row = yy * image.width
        for xx in range(x0, x1):
            j = (row + xx) * 3
            total += _luma(float(px[j]), float(px[j + 1]), float(px[j + 2]))
            count += 1
    if count == 0:
        return False
    local_mean = total / count
    return (luma - local_mean) >= 35.0


def jewellery_analysis(image: Image, box: Mapping[str, Any]) -> JewelleryAnalysis:
    """Flag target earrings and necklace in ear/neckline zones."""
    b = crop.normalise_box(box)
    x, y, w, h = b["x"], b["y"], b["w"], b["h"]
    skin = face_skin_reference(image, b)
    skin_luma = _luma(*skin["rgb"])
    local_radius = max(2, int(round(min(w, h) * 0.025)))
    x0 = max(0, int(math.floor(x - 0.14 * w)))
    x1 = min(image.width, int(math.ceil(x + 1.14 * w)) + 1)
    y0 = max(0, int(math.floor(y + 0.38 * h)))
    y1 = min(image.height, int(math.ceil(y + 1.30 * h)) + 1)

    def scan(xa: float, ya: float, xb: float, yb: float,
             ) -> tuple[int, int, list[tuple[int, int]]]:
        xa_i = max(0, int(math.floor(xa)))
        xb_i = min(image.width, int(math.ceil(xb)) + 1)
        ya_i = max(0, int(math.floor(ya)))
        yb_i = min(image.height, int(math.ceil(yb)) + 1)
        area = max(1, (xb_i - xa_i) * (yb_i - ya_i))
        coords: list[tuple[int, int]] = []
        for yy in range(ya_i, yb_i):
            for xx in range(xa_i, xb_i):
                if _jewel_candidate(image, xx, yy, skin_luma,
                                    local_radius):
                    coords.append((xx, yy))
        return len(coords), area, coords

    er_l = scan(x - 0.12 * w, y + 0.42 * h, x + 0.08 * w, y + 0.82 * h)
    er_r = scan(x + 0.92 * w, y + 0.42 * h, x + 1.12 * w, y + 0.82 * h)
    neck = scan(x + 0.22 * w, y + 0.98 * h, x + 0.78 * w, y + 1.28 * h)
    ear_count = er_l[0] + er_r[0]
    ear_area = er_l[1] + er_r[1]
    neck_count, neck_area, neck_coords = neck
    min_ear = max(2, int(math.ceil(ear_area * 0.002)))
    min_neck = max(3, int(math.ceil(neck_area * 0.002)))
    earrings = ear_count >= min_ear
    necklace = neck_count >= min_neck
    coords = (er_l[2] + er_r[2] if earrings else []) + (
        neck_coords if necklace else [])
    return JewelleryAnalysis(
        earrings=earrings, necklace=necklace,
        earring_pixels=ear_count, necklace_pixels=neck_count,
        coords=coords,
        zone=(x0, y0, x1, y1))


def cleanup_jewellery(output: Image, target: Image, box: Mapping[str, Any], *,
                      female: bool, keep_jewellery: bool = False
                      ) -> tuple[Image, dict]:
    """Remove target jewellery for female packs unless ``keep_jewellery``."""
    analysis = jewellery_analysis(target, box)
    kept = bool((not female) or keep_jewellery)
    info = {
        "earrings": analysis.earrings,
        "necklace": analysis.necklace,
        "detected": bool(analysis.earrings or analysis.necklace),
        "kept": kept and bool(analysis.earrings or analysis.necklace),
        "removed": False,
        "earring_pixels": analysis.earring_pixels,
        "necklace_pixels": analysis.necklace_pixels,
    }
    if kept or not analysis.coords:
        return output.copy(), info
    fallback = face_skin_reference(output, box)["rgb"]
    if not any(fallback):
        fallback = sample_target_skin(target, box)["rgb"]
    coords = _dilate_coords(analysis.coords, 1, output.width, output.height)
    b = crop.normalise_box(box)
    cx, cy, rx, ry = crop.box_ellipse(b)
    cleaned_coords: set[tuple[int, int]] = set()
    for x, y in coords:
        nx = (x + 0.5 - cx) / rx
        ny = (y + 0.5 - cy) / ry
        # Keep the cleanup strictly in the earring / necklace zones.
        if -0.20 <= ny <= 1.32:
            cleaned_coords.add((x, y))
    cleaned = _inpaint_pixels(output, cleaned_coords, tuple(fallback), passes=1)
    info["removed"] = bool(cleaned_coords)
    return cleaned, info


def analyse_surface(target: Image, output: Image, box: Mapping[str, Any],
                    *, female: bool, keep_hat: bool = False,
                    keep_jewellery: bool = False) -> dict:
    """Compute the W2.5 surface QA metrics for an output image."""
    skin_ref = sample_target_skin(target, box)
    skin_ref_lab = tuple(skin_ref["lab"])
    valid_skin = bool(skin_ref.get("pixels", 0) > 0 and
                      not skin_ref.get("fallback"))
    if valid_skin:
        ring = skin_ring_de(output, box, skin_ref_lab)
        target_beard = beard_analysis(target, box)
        output_beard = beard_analysis(output, box)
        hair = hair_seam_score(target, output, box)
    else:
        ring = {"de": 0.0, "pixels": 0,
                "reference_lab": [round(v, 3) for v in skin_ref_lab]}
        target_beard = BeardAnalysis(
            coverage=0.0, skin_rgb=(0.0, 0.0, 0.0),
            skin_lab=(0.0, 0.0, 0.0))
        output_beard = target_beard
        hair = {"seam": 0.0, "pairs": 0, "masked_pixels": 0}
    on_target = headwear_analysis(target, box)
    on_output = headwear_analysis(output, box)
    jewellery_target = jewellery_analysis(target, box)
    jewellery_output = jewellery_analysis(output, box)
    beard_removed = bool(
        female and target_beard.coverage > 0.04 and
        output_beard.coverage < target_beard.coverage * 0.5 and
        output_beard.coverage <= 0.15)
    headwear = {
        "detected": on_target.detected,
        "coverage": on_target.coverage,
        "hair_coverage": on_target.hair_coverage,
        "band_luma_std": on_target.band_luma_std,
        "kept": bool(keep_hat and on_target.detected),
        "removed": bool(on_target.detected and not keep_hat),
        "output_detected": on_output.detected,
        "output_coverage": on_output.coverage,
    }
    jewellery = {
        "earrings": jewellery_target.earrings,
        "necklace": jewellery_target.necklace,
        "detected": bool(jewellery_target.earrings or
                         jewellery_target.necklace),
        "kept": bool((not female) or keep_jewellery) and bool(
            jewellery_target.earrings or jewellery_target.necklace),
        "removed": bool(female and not keep_jewellery and (
            jewellery_target.earrings or jewellery_target.necklace)),
        "earring_pixels": jewellery_target.earring_pixels,
        "necklace_pixels": jewellery_target.necklace_pixels,
        "output_earrings": jewellery_output.earrings,
        "output_necklace": jewellery_output.necklace,
    }
    return {
        "skin": {
            "de": ring["de"],
            "pixels": ring["pixels"],
            "reference_lab": skin_ref_lab,
            "reference_source": skin_ref.get("source"),
        },
        "skin_de": ring["de"],
        "beard": {
            "coverage": output_beard.coverage,
            "target_coverage": target_beard.coverage,
            "removed": beard_removed,
            "female_pack": bool(female),
        },
        "beard_coverage": output_beard.coverage,
        "beard_removed": beard_removed,
        "hair": {
            "seam": hair["seam"],
            "pairs": hair.get("pairs", 0),
            "masked_pixels": hair.get("masked_pixels", 0),
        },
        "hair_seam": hair["seam"],
        "headwear": headwear,
        "jewellery": jewellery,
    }


def apply_surface(target: Image, composited: Image, box: Mapping[str, Any], *,
                  source_image: Image, source_box: Mapping[str, Any],
                  female: bool,
                  settings: Optional[Mapping[str, Any]] = None
                  ) -> tuple[Image, dict]:
    """Run the full W2.5 surface stage after composite."""
    settings = dict(settings or {})
    skin_strength = float(settings.get("skin_strength",
                                       DEFAULT_SKIN_STRENGTH))
    keep_hat = bool(settings.get("keep_hat", False))
    keep_jewellery = bool(settings.get("keep_jewellery", False))
    reference = sample_target_skin(target, box)
    if reference.get("fallback") or reference.get("pixels", 0) <= 0:
        return composited.copy(), {
            "skipped": "no_confident_neck_skin_reference",
            "skin": {"skipped": True},
            "beard": {"skipped": True},
            "headwear": {"skipped": True},
            "jewellery": {"skipped": True},
        }
    image, beard_info = cleanup_beard(
        composited, target, box, female=female,
        source_image=source_image, source_box=source_box)
    image, skin_info = transfer_skin(image, target, box,
                                     strength=skin_strength)
    image, hair_info = replace_headwear_hair(
        image, target, source_image, source_box, box, keep_hat=keep_hat)
    image, jewel_info = cleanup_jewellery(
        image, target, box, female=female, keep_jewellery=keep_jewellery)
    return image, {
        "skin": skin_info,
        "beard": beard_info,
        "headwear": hair_info,
        "jewellery": jewel_info,
    }


__all__ = [
    "DEFAULT_SKIN_STRENGTH",
    "HAIR_MARGIN",
    "rgb_to_lab",
    "lab_to_rgb",
    "delta_e",
    "sample_target_skin",
    "face_skin_reference",
    "transfer_skin",
    "skin_ring_de",
    "beard_analysis",
    "cleanup_beard",
    "headwear_analysis",
    "replace_headwear_hair",
    "hair_seam_score",
    "jewellery_analysis",
    "cleanup_jewellery",
    "analyse_surface",
    "apply_surface",
]
