"""W2.6 SwapForge composite tests: contour mask, Poisson blend, skin/beard/hair QA."""

from __future__ import annotations

import json
import math
from pathlib import Path

from swapforge import cli, composite, contour, crop, qa, raster, surface
from swapforge.raster import Image

ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# small synthetic helpers
# ---------------------------------------------------------------------------

def _blank(width: int = 200, height: int = 240,
           color: tuple[int, int, int] = (0, 0, 0)) -> Image:
    img = Image(width, height)
    r, g, b = color
    px = img.pixels
    for i in range(0, len(px), 3):
        px[i], px[i + 1], px[i + 2] = r, g, b
    return img


def _shade(color: tuple[int, int, int], x: int, y: int,
           amp: int = 11) -> tuple[int, int, int]:
    d = ((x * 7 + y * 5) % (2 * amp + 1)) - amp
    return tuple(max(0, min(255, int(c + d))) for c in color)


def _rect(img: Image, x0: int, y0: int, x1: int, y1: int,
          color: tuple[int, int, int], *, texture: bool = False) -> None:
    r, g, b = color
    for y in range(max(0, int(y0)), min(img.height, int(y1))):
        for x in range(max(0, int(x0)), min(img.width, int(x1))):
            if texture:
                img.set_pixel(x, y, *_shade(color, x, y))
            else:
                img.set_pixel(x, y, r, g, b)


def _ellipse(img: Image, cx: float, cy: float, rx: float, ry: float,
             color: tuple[int, int, int], *, texture: bool = True) -> None:
    r, g, b = color
    for y in range(max(0, int(cy - ry)), min(img.height, int(cy + ry) + 1)):
        for x in range(max(0, int(cx - rx)), min(img.width, int(cx + rx) + 1)):
            dx = (x + 0.5 - cx) / rx
            dy = (y + 0.5 - cy) / ry
            if dx * dx + dy * dy <= 1.0:
                if texture:
                    img.set_pixel(x, y, *_shade(color, x, y))
                else:
                    img.set_pixel(x, y, r, g, b)


def _scene_box() -> dict:
    return {"x": 55.0, "y": 35.0, "w": 90.0, "h": 105.0}


def _skin_scene(*, skin=(95, 60, 45), face_skin=None,
                beard: bool = False, hat: bool = False,
                hair: bool = False, size: int = 240) -> Image:
    img = _blank(size, size, (0, 0, 0))
    box = _scene_box()
    x, y, w, h = box["x"], box["y"], box["w"], box["h"]
    cx, cy, rx, ry = crop.box_ellipse(box)
    _rect(img, int(cx - 0.42 * w), int(y + 0.70 * h),
          int(cx + 0.42 * w), size, skin, texture=True)
    _ellipse(img, cx, cy, rx, ry, face_skin or skin)
    if hair:
        _rect(img, int(x - 0.12 * w), int(y), int(x + 0.04 * w),
              int(y + 0.9 * h), (38, 24, 20), texture=True)
        _rect(img, int(x + 0.96 * w), int(y), int(x + 1.12 * w),
              int(y + 0.9 * h), (38, 24, 20), texture=True)
    if hat:
        _rect(img, int(x - 0.08 * w), 0, int(x + 1.08 * w),
              int(y + 0.07 * h), (45, 45, 50))
    if beard:
        beard_color = (30, 22, 18)
        for yy in range(max(0, int(cy + 0.10 * ry)),
                        min(size, int(y + h))):
            ny = (yy + 0.5 - cy) / ry
            for xx in range(int(cx - rx), min(size, int(cx + rx) + 1)):
                nx = (xx + 0.5 - cx) / rx
                in_ellipse = nx * nx + ny * ny <= 0.95 * 0.95
                in_jaw = ny >= 0.45 and abs(nx) <= 0.85
                if (in_ellipse or in_jaw) and not surface._in_mouth(nx, ny):
                    if yy > cy + 0.28 * ry:
                        img.set_pixel(xx, yy, *beard_color)
    return img


def _pattern_image(width: int = 160, height: int = 180,
                   seed: int = 1) -> Image:
    img = Image(width, height)
    for y in range(height):
        for x in range(width):
            r = 60 + ((x * 5 + seed * 29) % 150)
            g = 70 + ((y * 3 + seed * 17) % 130)
            b = 80 + (((x + y) * 2 + seed * 11) % 120)
            dx = (x - width / 2.0) / (width / 2.0)
            dy = (y - height / 2.0) / (height / 2.0)
            if dx * dx + dy * dy <= 0.65:
                r = min(255, r + 35)
                g = min(255, g + 35)
                b = min(255, b + 35)
            img.set_pixel(x, y, r, g, b)
    return img


def _landmarks_for_box(box: dict) -> list[list[float]]:
    """Synthetic InsightFace-like 106 landmarks around ``box``."""
    b = crop.normalise_box(box)
    x, y, w, h = b["x"], b["y"], b["w"], b["h"]
    cx, cy = x + w / 2.0, y + h / 2.0
    pts = [[cx, cy] for _ in range(106)]

    def put(i: int, nx: float, ny: float) -> None:
        pts[i] = [cx + nx * w / 2.0, cy + ny * h / 2.0]

    # contour chains: 1 left top, 9..16 left upper side, 2..8 left jaw,
    # 0 chin, 18..24 right jaw, 25..32 right side, 17 right top.
    put(1, -1.0, -0.62)
    for k in range(8):
        put(9 + k, -1.0 + 0.02 * k, -0.50 + 0.14 * k)
    for k in range(7):
        put(2 + k, -0.82 + 0.10 * k, 0.70 + 0.04 * k)
    put(0, 0.0, 0.95)
    for k in range(7):
        put(18 + k, 0.82 - 0.10 * k, 0.70 + 0.04 * k)
    for k in range(8):
        put(32 - k, 1.0 - 0.02 * k, 0.50 - 0.14 * k)
    put(17, 1.0, -0.62)
    for i in range(33, 106):
        pts[i] = [cx, cy]
    return pts


def _neutral_scores(**updates) -> dict:
    scores = {
        "identity": {"cosine": 0.85},
        "seam": {"score": 0.01},
        "colour": {"face_delta": 0.02, "boundary_delta": 0.02},
        "occlusion": {"occluded": False, "dark_fraction": 0.01,
                      "contrast": 20.0},
        "skin_de": 1.0,
        "neck_de_left": 1.0,
        "neck_de_right": 1.0,
        "chin_de": 1.0,
        "jaw_seam": 0.002,
        "beard": {"coverage": 0.01, "female_pack": False},
        "hair_seam": 0.01,
        "hair": {"seam": 0.01, "expected": False, "transferred": False},
    }
    scores.update(updates)
    return scores


def _pattern_source_with_alpha(width: int, height: int,
                               box: dict) -> tuple[Image, bytes]:
    img = _blank(width, height, (0, 0, 0))
    alpha = bytearray(width * height)
    b = crop.normalise_box(box)
    # Hair cap above and beside the face box, with real alpha.
    x0 = max(0, int(b["x"] - 0.5 * b["w"]))
    x1 = min(width, int(b["x"] + 1.5 * b["w"]))
    y0 = max(0, int(b["y"] - 0.9 * b["h"]))
    y1 = max(1, int(b["y"] + 0.02 * b["h"]))
    for y in range(y0, y1):
        for x in range(x0, x1):
            img.set_pixel(x, y, *((120 + ((x + y) % 40)) % 255,
                                  70 + ((x * 2 + y) % 30),
                                  35))
            alpha[y * width + x] = 255
    # Face area outside the target contour: no alpha except hair sides.
    for y in range(max(0, int(b["y"] + 0.04 * b["h"])),
                   min(height, int(b["y"] + 0.70 * b["h"]))):
        for x in (max(0, int(b["x"] - 0.30 * b["w"])),
                  min(width - 1, int(b["x"] + 1.20 * b["w"]))):
            img.set_pixel(x, y, 95, 55, 30)
            alpha[y * width + x] = 255
    return img, bytes(alpha)


# ---------------------------------------------------------------------------
# 1. mask shape and distance-transform feather
# ---------------------------------------------------------------------------

def test_contour_mask_is_not_rectangular_and_covers_hairline_to_upper_neck():
    box = _scene_box()
    landmarks = _landmarks_for_box(box)
    width, height = 240, 280
    mask, bbox = contour.face_mask(box, width, height, landmarks)
    polygon = contour.face_mask_polygon(box, landmarks)
    assert len(polygon) > 20
    assert contour.normalise_landmarks(landmarks) is not None
    b = crop.normalise_box(box)
    cx = b["x"] + b["w"] / 2.0
    # hairline top is covered, chin and upper neck are covered, chest is not.
    def inside(x: float, y: float) -> bool:
        return bool(mask[int(y) * width + int(x)])
    assert inside(cx, b["y"] + 0.03 * b["h"]) is True
    assert inside(cx, b["y"] + 0.90 * b["h"]) is True  # chin
    assert inside(cx, b["y"] + 1.10 * b["h"]) is True  # upper neck
    assert inside(cx, b["y"] + 1.30 * b["h"]) is False  # chest
    # four corners of the expanded face box must be outside the contour mask
    ex = crop.expand_box(b)
    x0, y0, ew, eh = crop.clamp_box(ex, width, height)
    for cx0, cy0 in ((x0 + 1, y0 + 1), (x0 + ew - 2, y0 + 1),
                     (x0 + 1, y0 + eh - 2), (x0 + ew - 2, y0 + eh - 2)):
        assert mask[cy0 * width + cx0] == 0
    assert contour.mask_is_rectangular(mask, width, height, box) is False
    # fallback (no landmarks) is also a contour, not a rectangle
    fallback, _ = contour.face_mask(box, width, height, None)
    assert contour.mask_is_rectangular(fallback, width, height, box) is False
    assert any(fallback)

    weights = contour.distance_feather(mask, width, height, feather_px=8.0)
    # outside is zero, deep interior is 1, and the boundary ring ramps up.
    outside_y = int(b["y"] + 1.30 * b["h"])
    inside_y = int(b["y"] + 0.55 * b["h"])
    assert weights[outside_y * width + int(cx)] == 0.0
    assert weights[inside_y * width + int(cx)] > 0.95
    # find a boundary inside pixel and check its feather weight is below 1
    border = None
    for y in range(bbox[1], bbox[3]):
        for x in range(bbox[0], bbox[2]):
            i = y * width + x
            if mask[i] and any(
                    not (0 <= x + dx < width and 0 <= y + dy < height) or
                    not mask[(y + dy) * width + (x + dx)]
                    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))):
                border = i
                break
        if border is not None:
            break
    assert border is not None and weights[border] < 0.5
    # distance feather is monotonic along a row into the mask
    row = int(b["y"] + 0.55 * b["h"]) * width
    xs = [x for x in range(width) if mask[row + x]]
    lo, hi = min(xs), max(xs)
    assert weights[row + lo + 4] >= weights[row + lo]
    assert weights[row + int((lo + hi) / 2)] >= weights[row + lo + 4]


def test_contour_landmarks_change_mask_from_fallback():
    box = _scene_box()
    width, height = 240, 280
    fallback, _ = contour.face_mask(box, width, height, None)
    landmarks = _landmarks_for_box(box)
    driven, _ = contour.face_mask(box, width, height, landmarks)
    assert driven != fallback
    assert sum(driven) > 0


# ---------------------------------------------------------------------------
# 2. blend determinism and contour edge
# ---------------------------------------------------------------------------

def test_composite_poisson_blend_is_deterministic_and_contour_shaped():
    target = _pattern_image(120, 140, seed=3)
    source = _pattern_image(120, 140, seed=8)
    box = {"x": 30.0, "y": 20.0, "w": 60.0, "h": 70.0}
    landmarks = _landmarks_for_box(box)
    out1, info1 = composite.composite_face_detail(
        target, source, box, feather=0.06, colour_strength=0.85,
        landmarks=landmarks)
    out2, info2 = composite.composite_face_detail(
        target, source, box, feather=0.06, colour_strength=0.85,
        landmarks=landmarks)
    assert out1.to_bytes() == out2.to_bytes()
    assert info1 == info2
    assert info1["mask"]["kind"] == "landmark-contour"
    assert info1["mask"]["rectangular"] is False
    assert info1["mask"]["landmark_driven"] is True
    assert info1["mask"]["covers_upper_neck"] is True
    assert info1["blend"] in ("cv2-seamlessClone", "stdlib-poisson")
    assert info1["grain"] > 0.0
    assert info1["mask"]["pixels"] > 0
    # outside the contour (expanded box corner) stays the original target.
    b = crop.normalise_box(box)
    for cx, cy in ((0, 0), (119, 0), (0, 139), (119, 139)):
        assert out1.get_pixel(cx, cy) == target.get_pixel(cx, cy)
    ex = crop.expand_box(b)
    x0, y0, ew, eh = crop.clamp_box(ex, target.width, target.height)
    corner = (x0 + 2, y0 + 2)
    assert out1.get_pixel(*corner) == target.get_pixel(*corner)
    # face interior changed
    centre = (int(b["x"] + b["w"] / 2), int(b["y"] + 0.55 * b["h"]))
    assert out1.get_pixel(*centre) != target.get_pixel(*centre)


# ---------------------------------------------------------------------------
# 3. two-sided skin transfer and neck/chin QA
# ---------------------------------------------------------------------------

def test_two_sided_skin_transfer_and_neck_chin_qa_fields():
    target = _skin_scene(skin=(95, 60, 45), size=240)
    box = _scene_box()
    wrong = target.copy()
    cx, cy, rx, ry = crop.box_ellipse(box)
    _ellipse(wrong, cx, cy, rx, ry, (215, 180, 160))
    fixed, info = surface.transfer_skin(wrong, target, box, strength=1.0)
    assert info["two_sided"] is True
    assert info["vertical_gradient"] is True
    assert info["delta_lab"][0] < 0.0
    metrics = qa.evaluate_qa(
        target, fixed, box,
        reference_embedding=[1.0, 0.0], output_embedding=[1.0, 0.0],
        female_pack=False)
    for key in ("neck_de_left", "neck_de_right", "chin_de", "jaw_seam",
                "hair_transferred"):
        assert key in metrics, key
    assert metrics["neck_de_left"] <= qa.THRESHOLDS["neck_de_max"]
    assert metrics["neck_de_right"] <= qa.THRESHOLDS["neck_de_max"]
    assert metrics["chin_de"] <= qa.THRESHOLDS["chin_de_max"]
    assert metrics["jaw_seam"] <= qa.THRESHOLDS["jaw_seam_max"]
    # QA gate names each new failure.
    gate = qa.evaluate_scores(_neutral_scores(neck_de_left=6.0))
    assert gate["passed"] is False
    assert any("neck_de_left" in r for r in gate["reasons"])
    gate = qa.evaluate_scores(_neutral_scores(neck_de_right=6.0))
    assert any("neck_de_right" in r for r in gate["reasons"])
    gate = qa.evaluate_scores(_neutral_scores(chin_de=6.0))
    assert any("chin_de" in r for r in gate["reasons"])
    gate = qa.evaluate_scores(_neutral_scores(jaw_seam=0.05))
    assert any("jaw seam" in r for r in gate["reasons"])
    assert qa.THRESHOLDS["neck_de_max"] == 5.0
    assert qa.THRESHOLDS["chin_de_max"] == 5.0


# ---------------------------------------------------------------------------
# 4. beard cleanup gate (female pack inpaint + pack jaw)
# ---------------------------------------------------------------------------

def test_female_beard_inpaint_with_pack_jaw_and_male_keeps():
    box = _scene_box()
    target = _skin_scene(skin=(180, 140, 120), beard=True, size=240)
    output = target.copy()
    source = _skin_scene(skin=(165, 125, 105), size=240)
    source_box = _scene_box()
    assert surface.beard_analysis(target, box).coverage > 0.15
    cleaned, info = surface.cleanup_beard(
        output, target, box, female=True, source_image=source,
        source_box=source_box)
    assert info["removed"] is True
    assert info["masked_pixels"] > 0
    assert info["pack_jaw_pixels"] > 0
    metrics = surface.analyse_surface(target, cleaned, box, female=True)
    assert metrics["beard_coverage"] <= qa.THRESHOLDS["beard_coverage_max_female"]
    assert metrics["beard_removed"] is True
    male_out, male_info = surface.cleanup_beard(output, target, box,
                                                female=False)
    assert male_info["removed"] is False
    assert male_out.to_bytes() == output.to_bytes()


# ---------------------------------------------------------------------------
# 5. pack-alpha hair matte and keep flags
# ---------------------------------------------------------------------------

def test_pack_alpha_hair_matte_and_keep_flags():
    box = _scene_box()
    target = _skin_scene(skin=(120, 85, 65), hair=True, hat=True, size=240)
    source, alpha = _pattern_source_with_alpha(240, 240, box)
    source_box = _scene_box()
    matte = surface.pack_hair_matte(target, source, source_box, box,
                                    source_alpha=alpha)
    assert matte["matte_source"] == "pack_alpha"
    assert matte["pixels"] > 0
    assert any(matte["mask"])
    fallback = surface.pack_hair_matte(target, source, source_box, box,
                                       source_alpha=None)
    assert fallback["matte_source"] == "pack-background"

    replaced, info = surface.replace_headwear_hair(
        target, target, source, source_box, box, keep_hat=False,
        source_alpha=alpha)
    assert info["removed"] is True
    assert info["hair_transferred"] is True
    assert info["matte_source"] == "pack_alpha"
    assert replaced.to_bytes() != target.to_bytes()
    seam = surface.hair_seam_score(target, replaced, box,
                                   source_image=source,
                                   source_box=source_box,
                                   source_alpha=alpha)
    assert seam["pairs"] > 0
    assert seam["raw"] > 0.0
    assert seam["seam"] <= qa.THRESHOLDS["hair_seam_max"]
    metrics = qa.evaluate_qa(
        target, replaced, box,
        reference_embedding=[1.0, 0.0], output_embedding=[1.0, 0.0],
        female_pack=False, source_image=source, source_box=source_box,
        source_alpha=alpha)
    assert metrics["hair_transferred"] is True
    assert metrics["hair"]["expected"] is True
    assert metrics["hair"]["transferred"] is True
    assert metrics["headwear"]["hair_transferred"] is True
    assert metrics["headwear"]["output_detected"] is False
    # a hard hair seam raises the real boundary-gradient metric
    hard = replaced.copy()
    mx0, my0, mw, mh = matte["zone"]
    for ly in range(mh):
        gy = my0 + ly
        for lx in range(mw):
            i = ly * mw + lx
            if matte["mask"][i]:
                gx = mx0 + lx
                hard.set_pixel(gx, gy, 250, 250, 250)
    hard_seam = surface.hair_seam_score(target, hard, box,
                                        source_image=source, source_box=source_box,
                                        source_alpha=alpha)
    assert hard_seam["raw"] > seam["raw"]

    # --keep-hat retains the target hat/cap unchanged.
    kept, kept_info = surface.replace_headwear_hair(
        target, target, source, source_box, box, keep_hat=True,
        source_alpha=alpha)
    assert kept_info["kept"] is True
    assert kept_info["removed"] is False
    assert kept_info["hair_transferred"] is False
    assert kept.to_bytes() == target.to_bytes()
    keep_metrics = qa.evaluate_qa(
        target, kept, box,
        reference_embedding=[1.0, 0.0], output_embedding=[1.0, 0.0],
        female_pack=False, settings={"keep_hat": True},
        source_image=source, source_box=source_box, source_alpha=alpha)
    assert keep_metrics["headwear"]["kept"] is True
    assert keep_metrics["headwear"]["removed"] is False
    assert keep_metrics["headwear"]["output_detected"] is True
    assert keep_metrics["hair_transferred"] is False
    assert keep_metrics["hair"]["expected"] is False

    # --keep-target-hair is the escape hatch retaining the target hair.
    hair_kept, hair_info = surface.replace_headwear_hair(
        target, target, source, source_box, box, keep_target_hair=True,
        source_alpha=alpha)
    assert hair_info["kept_target_hair"] is True
    assert hair_info["hair_transferred"] is False
    assert hair_kept.to_bytes() == target.to_bytes()
    hair_metrics = qa.evaluate_qa(
        target, hair_kept, box,
        reference_embedding=[1.0, 0.0], output_embedding=[1.0, 0.0],
        female_pack=False, settings={"keep_target_hair": True},
        source_image=source, source_box=source_box, source_alpha=alpha)
    assert hair_metrics["headwear"]["kept_target_hair"] is True
    assert hair_metrics["headwear"]["removed"] is False
    assert hair_metrics["hair_transferred"] is False
    assert hair_metrics["hair"]["expected"] is False
    # gate fails when hair was expected but not transferred
    gate = qa.evaluate_scores(_neutral_scores(
        hair={"seam": 0.01, "expected": True, "transferred": False}))
    assert gate["passed"] is False
    assert any("hair not transferred" in r for r in gate["reasons"])
    # hair seam gate still names a failure
    gate = qa.evaluate_scores(_neutral_scores(hair_seam=0.25))
    assert gate["passed"] is False
    assert any("hair seam" in r for r in gate["reasons"])


# ---------------------------------------------------------------------------
# 6. CLI flag propagation and QA fields
# ---------------------------------------------------------------------------

def test_cli_keep_target_hair_flag_and_composite_fields(tmp_path, capsys):
    from tests.test_swapforge_quality import _pattern_image as q_pat, _write_pack
    pack = _write_pack(tmp_path / "pack", suffix="composite-cli")
    target = tmp_path / "target.png"
    raster.write_png(q_pat(64, 64, 7), target)
    out = tmp_path / "out.png"
    code = cli.main(["swap-image", "--pack", str(pack), "--target", str(target),
                     "--out", str(out), "--backend", "mock",
                     "--keep-target-hair", "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["settings"]["keep_target_hair"] is True
    assert payload["settings"]["keep_hat"] is False
    for key in ("skin_de", "neck_de_left", "neck_de_right", "chin_de",
                "jaw_seam", "beard_coverage", "beard_removed", "hair_seam",
                "hair_transferred", "headwear", "jewellery", "skin", "beard",
                "hair", "composite"):
        assert key in payload, key
        if key != "composite":
            assert key in payload["qa"], key
    thresholds = payload["qa"]["thresholds"]
    assert thresholds["neck_de_max"] == 5.0
    assert thresholds["chin_de_max"] == 5.0
    assert thresholds["jaw_seam_max"] <= 0.02
    assert payload["composite"]["mask"]["kind"] == "landmark-contour"
    assert payload["composite"]["mask"]["rectangular"] is False
    # qa re-score also knows --keep-target-hair
    qa_code = cli.main(["qa", "--pack", str(pack), "--target", str(target),
                        "--out", str(out), "--backend", "mock",
                        "--keep-target-hair", "--json"])
    qa_payload = json.loads(capsys.readouterr().out)
    assert qa_code == 0
    assert qa_payload["settings"]["keep_target_hair"] is True


# ---------------------------------------------------------------------------
# 7. committed composite fixture summary
# ---------------------------------------------------------------------------

def test_composite_fixture_summary_recorded_and_passes():
    summary_path = (ROOT / "docs" / "reference" /
                    "SWAPFORGE_COMPOSITE_SUMMARY.json")
    assert summary_path.is_file()
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    assert summary["wave"] == "W2.6 swapforge-composite"
    assert summary["passed"] is True
    runs = summary["runs"]
    for label in ("existing_captured", "existing_generated",
                  "existing_generated_keep_hat",
                  "existing_generated_keep_target_hair",
                  "hatless_woman_target", "dark_pack_light_target"):
        assert label in runs, label
        run = runs[label]
        qa_block = run["qa"]
        assert run["passed"] is True, (label, qa_block["reasons"])
        assert run["local_close_crop"]["local_path"].endswith("_close_crop.png")
        assert run["local_close_crop"]["size"][0] > 0
        assert run["composite"]["mask"]["kind"] == "landmark-contour"
        assert run["composite"]["mask"]["rectangular"] is False
        assert run["composite"]["mask"]["covers_upper_neck"] is True
        for key in ("neck_de_left", "neck_de_right", "chin_de", "jaw_seam",
                    "hair_seam", "hair_transferred"):
            assert key in qa_block, (label, key)
        assert qa_block["neck_de_left"] <= 5.0, label
        assert qa_block["neck_de_right"] <= 5.0, label
        assert qa_block["chin_de"] <= 5.0, label
        thresholds = qa_block["thresholds"]
        assert thresholds["neck_de_max"] == 5.0
        assert thresholds["chin_de_max"] == 5.0
        assert qa_block["hair_seam"] <= thresholds["hair_seam_max"]
        assert qa_block["identity"]["cosine"] >= thresholds["identity_min_cosine"]
        if run["pack_sex"] == "woman":
            assert (qa_block["beard_coverage"] <=
                    thresholds["beard_coverage_max_female"]), label
    acceptance = summary["acceptance"]
    for key in ("identity_ok", "skin_de_ok", "neck_de_ok", "chin_de_ok",
                "jaw_seam_ok", "female_beard_ok", "hair_seam_ok",
                "hair_transferred_ok", "hair_kept_with_flags_ok",
                "hatless_target_has_no_hat", "keep_hat_works",
                "keep_target_hair_works", "no_facebox_edge_mask"):
        assert acceptance[key] is True, key
    measured = acceptance["jaw_seam_max_measured"]
    assert measured > 0.0
    assert acceptance["jaw_seam_limit"] == qa.THRESHOLDS["jaw_seam_max"]
    assert acceptance["jaw_seam_limit"] >= measured
    assert acceptance["jaw_seam_limit"] <= 0.02
    assert runs["existing_captured"]["qa"]["hair_transferred"] is True
    assert runs["hatless_woman_target"]["qa"]["hair_transferred"] is True
    assert runs["dark_pack_light_target"]["qa"]["hair_transferred"] is True
    assert runs["existing_generated_keep_hat"]["qa"]["hair_transferred"] is False
    assert (runs["existing_generated_keep_target_hair"]["qa"]["hair_transferred"]
            is False)
    keep_hair = runs["existing_generated_keep_target_hair"]["qa"]["headwear"]
    assert keep_hair["kept_target_hair"] is True
    assert keep_hair["removed"] is False
    assert runs["existing_generated_keep_hat"]["qa"]["headwear"]["kept"] is True
    assert runs["hatless_woman_target"]["qa"]["headwear"]["output_detected"] is False
    text = summary_path.read_text(encoding="utf-8")
    assert "/home/" not in text
