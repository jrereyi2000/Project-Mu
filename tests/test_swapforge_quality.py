"""W2.5 SwapForge surface-quality tests: skin, beard, hair/hat, jewellery, QA gates."""

from __future__ import annotations

import json
import math
from pathlib import Path

from swapforge import cli, crop, identity, image, qa, raster, surface
from swapforge.raster import Image

ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# small synthetic image helpers
# ---------------------------------------------------------------------------

def _blank(width: int = 160, height: int = 160,
           color: tuple[int, int, int] = (0, 0, 0)) -> Image:
    img = Image(width, height)
    r, g, b = color
    px = img.pixels
    for i in range(0, len(px), 3):
        px[i], px[i + 1], px[i + 2] = r, g, b
    return img


def _shade(color: tuple[int, int, int], x: int, y: int,
           amp: int = 9) -> tuple[int, int, int]:
    d = ((x * 5 + y * 7) % (2 * amp + 1)) - amp
    return tuple(max(0, min(255, int(c + d))) for c in color)


def _rect(img: Image, x0: int, y0: int, x1: int, y1: int,
          color: tuple[int, int, int], *, texture: bool = False) -> None:
    r, g, b = color
    for y in range(max(0, int(y0)), min(img.height, int(y1))):
        for x in range(max(0, int(x0)), min(img.width, int(x1))):
            if texture:
                r2, g2, b2 = _shade(color, x, y)
                img.set_pixel(x, y, r2, g2, b2)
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
                    r2, g2, b2 = _shade(color, x, y)
                    img.set_pixel(x, y, r2, g2, b2)
                else:
                    img.set_pixel(x, y, r, g, b)


def _scene_box() -> dict:
    return {"x": 40.0, "y": 25.0, "w": 80.0, "h": 85.0}


def _skin_scene(*, skin=(95, 60, 45), face_skin=None,
                beard: bool = False, hat: bool = False,
                hair: bool = False, jewellery: bool = False,
                size: int = 160) -> Image:
    img = _blank(size, size, (0, 0, 0))
    box = _scene_box()
    x, y, w, h = box["x"], box["y"], box["w"], box["h"]
    cx, cy, rx, ry = crop.box_ellipse(box)
    # neck and upper chest skin below the face box
    _rect(img, int(cx - 0.42 * w), int(y + 0.70 * h),
          int(cx + 0.42 * w), size, skin, texture=True)
    _ellipse(img, cx, cy, rx, ry, face_skin or skin)
    if hair:
        _rect(img, int(x - 0.12 * w), int(y), int(x + 0.04 * w), int(y + 0.9 * h),
              (38, 24, 20))
        _rect(img, int(x + 0.96 * w), int(y), int(x + 1.12 * w), int(y + 0.9 * h),
              (38, 24, 20))
    if hat:
        _rect(img, int(x - 0.08 * w), 0, int(x + 1.08 * w), int(y + 0.07 * h),
              (45, 45, 50))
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
                    # keep inner face details above the lower beard line
                    if yy > cy + 0.28 * ry:
                        img.set_pixel(xx, yy, *beard_color)
    if jewellery:
        for ex in (int(x), int(x + w)):
            for yy in range(int(y + 0.60 * h), int(y + 0.60 * h) + 5):
                for xx in range(ex - 2, ex + 3):
                    img.set_pixel(xx, yy, 250, 250, 250)
        for xx in range(int(cx - 0.20 * w), int(cx + 0.20 * w), 4):
            yy = int(y + 1.10 * h)
            for dy in range(0, 3):
                for dx in range(0, 2):
                    img.set_pixel(xx + dx, yy + dy, 250, 250, 250)
    return img


def _good_qa() -> dict:
    return {
        "version": 1,
        "face_boxes": {
            "front": {"x": 4, "y": 4, "w": 560, "h": 620},
            "three_quarter": {"x": 4, "y": 4, "w": 540, "h": 600},
            "left": {"x": 4, "y": 4, "w": 520, "h": 580},
        },
        "sharpness": {"front": 180.0, "three_quarter": 150.0, "left": 140.0},
        "occlusion": {"front": False, "three_quarter": False, "left": False},
        "self_cosine": 0.84,
        "passed": True,
    }


def _pattern_image(width: int = 64, height: int = 64, seed: int = 1) -> Image:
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


def _write_pack(directory: Path, *, sex: str | None = None,
                persona: str | None = None,
                suffix: str = "plain") -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    manifest = {
        "identity_id": f"quality-test-{suffix}",
        "schema_version": 1,
        "provenance": "generated",
        "renderer": "test",
        "model": "test-model",
        "seed": "seed-01",
        "created_at": "2026-12-18T00:00:00Z",
    }
    (directory / "identity.json").write_text(json.dumps(manifest),
                                             encoding="utf-8")
    (directory / "faces").mkdir(exist_ok=True)
    for seed, view in enumerate(("front", "three_quarter", "left"), start=1):
        raster.write_png(_pattern_image(64, 64, seed),
                         directory / "faces" / f"{view}.png")
    head = {"schema_version": 1, "identity_id": manifest["identity_id"]}
    if sex:
        head["sex"] = sex
    (directory / "head_manifest.json").write_text(json.dumps(head),
                                                  encoding="utf-8")
    (directory / "skin.json").write_text('{"tone": "medium"}', encoding="utf-8")
    (directory / "hair.json").write_text('{"texture": "curly"}', encoding="utf-8")
    if persona:
        (directory / "persona.json").write_text(
            json.dumps({"persona": persona}), encoding="utf-8")
    (directory / "qa.json").write_text(json.dumps(_good_qa()), encoding="utf-8")
    return directory


def _neutral_scores(**updates) -> dict:
    scores = {
        "identity": {"cosine": 0.85},
        "seam": {"score": 0.01},
        "colour": {"face_delta": 0.02, "boundary_delta": 0.02},
        "occlusion": {"occluded": False, "dark_fraction": 0.01,
                      "contrast": 20.0},
        "skin_de": 1.0,
        "beard": {"coverage": 0.01, "female_pack": False},
        "hair_seam": 0.01,
    }
    scores.update(updates)
    return scores


# ---------------------------------------------------------------------------
# skin transfer and skin_de gate
# ---------------------------------------------------------------------------

def test_skin_lab_roundtrip_and_skin_transfer_passes_gate():
    for rgb in ((95, 60, 45), (220, 180, 170), (40, 25, 18), (255, 255, 255)):
        lab = surface.rgb_to_lab(*rgb)
        back = surface.lab_to_rgb(*lab)
        assert max(abs(a - b) for a, b in zip(rgb, back)) <= 1.0
    assert surface.delta_e((50, 10, 10), (50, 10, 10)) == 0.0
    assert surface.delta_e((50, 10, 10), (60, 10, 10)) == pytest_approx(10.0)

    target = _skin_scene(skin=(95, 60, 45), size=160)
    box = _scene_box()
    wrong = target.copy()
    cx, cy, rx, ry = crop.box_ellipse(box)
    _ellipse(wrong, cx, cy, rx, ry, (215, 180, 160))
    before = qa.evaluate_qa(
        target, wrong, box,
        reference_embedding=[1.0, 0.0], output_embedding=[1.0, 0.0],
        female_pack=False)
    assert before["skin_de"] > qa.THRESHOLDS["skin_de_max"]
    assert any("skin_de" in r for r in before["reasons"])

    fixed, info = surface.transfer_skin(wrong, target, box, strength=1.0)
    after = qa.evaluate_qa(
        target, fixed, box,
        reference_embedding=[1.0, 0.0], output_embedding=[1.0, 0.0],
        female_pack=False)
    assert after["skin_de"] <= qa.THRESHOLDS["skin_de_max"]
    assert info["delta_lab"][0] < 0.0
    assert after["passed"] is True, after["reasons"]

    gate = qa.evaluate_scores(_neutral_scores(skin_de=8.5))
    assert gate["passed"] is False
    assert any("skin_de" in r for r in gate["reasons"])


class pytest_approx:
    """Tiny approx helper so the test file stays dependency-free."""
    def __init__(self, value: float, tol: float = 1e-6):
        self.value = value
        self.tol = tol

    def __eq__(self, other):
        return abs(float(other) - self.value) <= self.tol

    def __repr__(self):
        return f"approx({self.value})"


# ---------------------------------------------------------------------------
# beard / jaw cleanup and female-pack gate
# ---------------------------------------------------------------------------

def test_beard_cleanup_for_female_pack_and_gate():
    target = _skin_scene(skin=(180, 140, 120), beard=True, size=160)
    box = _scene_box()
    # Simulate a swapped output whose lower face still carries the target beard.
    output = target.copy()
    target_info = surface.beard_analysis(target, box)
    assert target_info.coverage > 0.15

    before = qa.evaluate_qa(
        target, output, box,
        reference_embedding=[1.0, 0.0], output_embedding=[1.0, 0.0],
        female_pack=True)
    assert before["beard_coverage"] > qa.THRESHOLDS["beard_coverage_max_female"]
    assert any("beard coverage" in r and "female" in r
               for r in before["reasons"])

    cleaned, info = surface.cleanup_beard(output, target, box, female=True)
    assert info["removed"] is True
    metrics = surface.analyse_surface(target, cleaned, box, female=True)
    assert metrics["beard_coverage"] <= qa.THRESHOLDS["beard_coverage_max_female"]
    assert metrics["beard_removed"] is True

    # Male packs keep the beard and the coverage gate does not apply.
    male_out, male_info = surface.cleanup_beard(output, target, box,
                                                female=False)
    assert male_info["removed"] is False
    assert male_out.to_bytes() == output.to_bytes()
    gate_female = qa.evaluate_scores(_neutral_scores(
        beard={"coverage": 0.20, "female_pack": True}))
    assert gate_female["passed"] is False
    assert any("beard coverage" in r for r in gate_female["reasons"])
    gate_male = qa.evaluate_scores(_neutral_scores(
        beard={"coverage": 0.20, "female_pack": False}))
    assert gate_male["passed"] is True


# ---------------------------------------------------------------------------
# headwear / hair replacement and keep-hat flag
# ---------------------------------------------------------------------------

def _textured_source(box: dict, size: int = 160) -> Image:
    img = _blank(size, size, (0, 0, 0))
    hair_patterns = [(205, 120, 55), (120, 70, 35), (230, 170, 90),
                     (65, 40, 25)]
    for y in range(0, min(size, int(box["y"] + 0.10 * box["h"]) + 2)):
        for x in range(0, min(size, int(box["x"] + 1.10 * box["w"]) + 2)):
            img.set_pixel(x, y, *hair_patterns[(x // 2 + y // 3) % 4])
    # hair at the sides too
    for y in range(0, min(size, int(box["y"] + 0.95 * box["h"]))):
        for x in range(0, size):
            if x < box["x"] + 0.05 * box["w"] or x > box["x"] + 0.95 * box["w"]:
                img.set_pixel(x, y, *hair_patterns[(x // 2 + y // 2) % 4])
    return img


def test_headwear_hair_replacement_and_keep_hat():
    box = _scene_box()
    target = _skin_scene(skin=(95, 60, 45), hat=True, hair=True, size=160)
    source = _textured_source(box)
    target_hw = surface.headwear_analysis(target, box)
    assert target_hw.detected is True
    assert any(target_hw.mask)

    # Default: replace hat/hair from the pack; output is hatless and seam passes.
    output = target.copy()
    replaced, info = surface.replace_headwear_hair(
        output, target, source, box, box, keep_hat=False)
    assert info["removed"] is True and info["kept"] is False
    assert replaced.to_bytes() != target.to_bytes()
    out_hw = surface.headwear_analysis(replaced, box)
    assert out_hw.detected is False
    seam = surface.hair_seam_score(target, replaced, box)
    assert seam["seam"] <= qa.THRESHOLDS["hair_seam_max"]
    metrics = qa.evaluate_qa(
        target, replaced, box,
        reference_embedding=[1.0, 0.0], output_embedding=[1.0, 0.0],
        female_pack=False)
    assert metrics["headwear"]["detected"] is True
    assert metrics["headwear"]["removed"] is True
    assert metrics["headwear"]["output_detected"] is False
    assert metrics["hair_seam"] <= qa.THRESHOLDS["hair_seam_max"]
    assert not any("hair seam" in r or "skin_de" in r
                   for r in metrics["reasons"])

    # --keep-hat retains the target hat unchanged.
    kept, kept_info = surface.replace_headwear_hair(
        output, target, source, box, box, keep_hat=True)
    assert kept_info["kept"] is True and kept_info["removed"] is False
    assert kept.to_bytes() == target.to_bytes()
    metrics_keep = qa.evaluate_qa(
        target, kept, box,
        reference_embedding=[1.0, 0.0], output_embedding=[1.0, 0.0],
        female_pack=False, settings={"keep_hat": True})
    assert metrics_keep["headwear"]["kept"] is True
    assert metrics_keep["headwear"]["removed"] is False
    assert metrics_keep["headwear"]["output_detected"] is True
    assert metrics_keep["hair_seam"] <= qa.THRESHOLDS["hair_seam_max"]

    # Hatless target: nothing detected, no hat added to the output.
    hatless = _skin_scene(skin=(95, 60, 45), size=160)
    hw_hatless = surface.headwear_analysis(hatless, box)
    assert hw_hatless.detected is False
    unchanged, unchanged_info = surface.replace_headwear_hair(
        hatless, hatless, source, box, box, keep_hat=False)
    assert unchanged_info["removed"] is False
    assert unchanged.to_bytes() == hatless.to_bytes()
    metrics_hatless = qa.evaluate_qa(
        hatless, unchanged, box,
        reference_embedding=[1.0, 0.0], output_embedding=[1.0, 0.0],
        female_pack=False)
    assert metrics_hatless["headwear"]["output_detected"] is False
    assert metrics_hatless["hair_seam"] <= qa.THRESHOLDS["hair_seam_max"]

    gate = qa.evaluate_scores(_neutral_scores(hair_seam=0.25))
    assert gate["passed"] is False
    assert any("hair seam" in r for r in gate["reasons"])


# ---------------------------------------------------------------------------
# jewellery detection / keep flag
# ---------------------------------------------------------------------------

def test_jewellery_flags_for_men_and_women():
    box = _scene_box()
    target = _skin_scene(skin=(150, 110, 90), jewellery=True, size=160)
    analysis = surface.jewellery_analysis(target, box)
    assert analysis.earrings is True
    assert analysis.necklace is True
    assert analysis.coords

    # Men keep jewellery by default.
    male_out, male_info = surface.cleanup_jewellery(
        target, target, box, female=False, keep_jewellery=False)
    assert male_info["kept"] is True and male_info["removed"] is False
    assert male_out.to_bytes() == target.to_bytes()

    # Women lose jewellery by default.
    removed, removed_info = surface.cleanup_jewellery(
        target, target, box, female=True, keep_jewellery=False)
    assert removed_info["removed"] is True
    assert removed_info["kept"] is False
    after = qa.evaluate_qa(
        target, removed, box,
        reference_embedding=[1.0, 0.0], output_embedding=[1.0, 0.0],
        female_pack=True)
    assert after["jewellery"]["detected"] is True
    assert after["jewellery"]["removed"] is True
    assert after["jewellery"]["output_earrings"] is False
    assert after["jewellery"]["output_necklace"] is False

    # Women keep jewellery with --keep-jewellery.
    kept, kept_info = surface.cleanup_jewellery(
        target, target, box, female=True, keep_jewellery=True)
    assert kept_info["kept"] is True and kept_info["removed"] is False
    assert kept.to_bytes() == target.to_bytes()
    keep_qa = qa.evaluate_qa(
        target, kept, box,
        reference_embedding=[1.0, 0.0], output_embedding=[1.0, 0.0],
        female_pack=True, settings={"keep_jewellery": True})
    assert keep_qa["jewellery"]["kept"] is True
    assert keep_qa["jewellery"]["removed"] is False
    assert keep_qa["jewellery"]["output_earrings"] is True
    assert keep_qa["jewellery"]["output_necklace"] is True


# ---------------------------------------------------------------------------
# pack sex metadata and CLI flags
# ---------------------------------------------------------------------------

def test_pack_female_marker_from_existing_metadata(tmp_path):
    woman = identity.load_pack(_write_pack(tmp_path / "woman", sex="woman",
                                           suffix="woman"))
    man = identity.load_pack(_write_pack(tmp_path / "man", sex="man",
                                         suffix="man"))
    persona = identity.load_pack(_write_pack(tmp_path / "persona",
                                              persona="female",
                                              suffix="persona"))
    plain = identity.load_pack(_write_pack(tmp_path / "plain", suffix="plain"))
    assert woman.is_female is True
    assert man.is_female is False
    assert persona.is_female is True
    assert plain.is_female is False


def test_cli_keep_flags_propagate_and_run_records_surface(tmp_path, capsys):
    pack = _write_pack(tmp_path / "pack", suffix="cli")
    target = tmp_path / "target.png"
    raster.write_png(_pattern_image(64, 64, 7), target)
    out = tmp_path / "out.png"
    code = cli.main(["swap-image", "--pack", str(pack), "--target", str(target),
                     "--out", str(out), "--backend", "mock",
                     "--keep-hat", "--keep-jewellery", "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["settings"]["keep_hat"] is True
    assert payload["settings"]["keep_jewellery"] is True
    for key in ("skin_de", "beard_coverage", "beard_removed", "hair_seam",
                "headwear", "jewellery", "skin", "beard", "hair"):
        assert key in payload["qa"], key
        assert key in payload, key
    assert payload["qa"]["thresholds"]["skin_de_max"] == 8.0
    assert payload["qa"]["thresholds"]["beard_coverage_max_female"] == 0.15
    assert payload["qa"]["thresholds"]["hair_seam_max"] == 0.2
    # default flags are false in a fresh run
    out2 = tmp_path / "out2.png"
    run2 = image.swap_image(pack, target, out2, backend="mock")
    assert run2["settings"]["keep_hat"] is False
    assert run2["settings"]["keep_jewellery"] is False
    qa_code = cli.main(["qa", "--pack", str(pack), "--target", str(target),
                        "--out", str(out), "--backend", "mock"])
    assert qa_code == 0


# ---------------------------------------------------------------------------
# committed quality fixture summary
# ---------------------------------------------------------------------------

def test_quality_fixture_summary_passes_all_surface_acceptance():
    summary_path = (ROOT / "docs" / "reference" /
                    "SWAPFORGE_QUALITY_SUMMARY.json")
    assert summary_path.is_file()
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    assert summary["wave"] == "W2.5 swapforge-quality"
    assert summary["passed"] is True
    acceptance = summary["acceptance"]
    assert acceptance["skin_de_ok"] is True
    assert acceptance["female_beard_ok"] is True
    assert acceptance["hair_seam_ok"] is True
    assert acceptance["hatless_target_has_no_hat"] is True
    assert acceptance["keep_hat_works"] is True
    runs = summary["runs"]
    for label in ("existing_captured", "existing_generated",
                  "existing_generated_keep_hat", "hatless_woman_target",
                  "dark_pack_light_target"):
        assert label in runs
    thresholds = runs["existing_captured"]["qa"]["thresholds"]
    for key in ("skin_de_max", "beard_coverage_max_female", "hair_seam_max"):
        assert key in thresholds
    for label, run in runs.items():
        qa_block = run["qa"]
        assert run["passed"] is True, (label, qa_block["reasons"])
        assert qa_block["skin_de"] <= thresholds["skin_de_max"], label
        assert qa_block["hair_seam"] <= thresholds["hair_seam_max"], label
        for key in ("skin_de", "beard_coverage", "beard_removed", "hair_seam",
                    "headwear", "jewellery"):
            assert key in qa_block, (label, key)
        if run["pack_sex"] == "woman":
            assert (qa_block["beard_coverage"] <=
                    thresholds["beard_coverage_max_female"]), label
    assert runs["existing_captured"]["qa"]["headwear"]["detected"] is True
    keep = runs["existing_generated_keep_hat"]["qa"]["headwear"]
    assert keep["kept"] is True and keep["removed"] is False
    assert keep["output_detected"] is True
    hatless = runs["hatless_woman_target"]["qa"]["headwear"]
    assert hatless["output_detected"] is False
    assert runs["existing_generated"]["qa"]["beard_removed"] is True
    assert runs["dark_pack_light_target"]["pack_sex"] == "man"
    assert runs["dark_pack_light_target"]["qa"]["skin_de"] <= 8.0
    # no local absolute paths embedded in the tracked summary
    text = summary_path.read_text(encoding="utf-8")
    assert "/home/" not in text
