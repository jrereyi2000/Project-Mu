"""W2.7 regressions for transparent full-frame swaps and fitted hair."""

import json
from pathlib import Path

import pytest

from swapforge import body, image, raster, surface
from swapforge.cli import build_parser
from swapforge.detect import FaceDetection
from swapforge.swap import MockBackend
from tests.test_swapforge_composite import _pattern_source_with_alpha, _scene_box, _skin_scene
from tests.test_swapforge_core import _make_pack


def test_full_body_qa_reads_saved_rgba_without_resizing(tmp_path):
    class BodyBackend(MockBackend):
        def __init__(self):
            self.detected_sizes = []

        def detect(self, frame):
            self.detected_sizes.append((frame.width, frame.height))
            return [FaceDetection(box={"x": 62, "y": 18, "w": 42, "h": 50})]

        def embed(self, frame, box=None):
            return [1.0, 0.0]

    backend = BodyBackend()
    pack = _make_pack(tmp_path / "pack")
    target, output = tmp_path / "target.png", tmp_path / "out.png"
    original = raster.Image(164, 360, bytes((165, 118, 90)) * (164 * 360))
    alpha = bytes(255 if 18 < x < 145 else (x * 13) % 127
                  for _ in range(original.height) for x in range(original.width))
    raster.write_png(original, target, alpha=alpha)

    run = image.swap_image(pack, target, output, backend=backend,
                           settings={"head_scale": 1.2})
    saved, saved_alpha = raster.read_png_rgba(output)
    assert (saved.width, saved.height) == (164, 360)
    assert saved_alpha == alpha
    assert all(saved.get_pixel(0, y) == original.get_pixel(0, y) for y in range(360))
    assert run["alpha_preserved"] is True
    assert run["head_scale"]["body_framed"] is True
    assert run["head_scale"]["cap"] == 1.2
    assert run["qa"]["resolution"] == {"target": [164, 360], "output": [164, 360]}
    rescored = image.qa_image(pack, target, output, backend=backend,
                              settings={"head_scale": 1.2})
    assert rescored["qa"] == run["qa"]
    assert set(backend.detected_sizes) == {(164, 360)}

    raster.write_png(saved, output)
    dropped = image.qa_image(pack, target, output, backend=backend)
    assert dropped["alpha_preserved"] is False
    assert "output alpha differs from target alpha" in dropped["qa"]["reasons"]


def test_head_cap_limits_hair_width_and_respects_narrow_shoulders():
    target = raster.Image(180, 500, bytes((169, 109, 86)) * (180 * 500))
    box = {"x": 65, "y": 16, "w": 50, "h": 65}
    alpha = bytes(255 if 61 <= x <= 119 else 0 for _ in range(500) for x in range(180))
    source_box = {"x": 80, "y": 60, "w": 90, "h": 110}
    fit = body.fit_head(target, box, source_box, alpha, 1.35)
    assert fit["shoulder_width"] == 59
    assert fit["width_limit"] == 59
    assert fit["face_fit_x"] == 50 / 90
    source = raster.Image(250, 250, bytes((70, 40, 28)) * (250 * 250))
    # A hair candidate may be rejected for coverage. Any admitted samples
    # must fit the capped envelope, regardless of the pack canvas width.
    matte = surface.pack_hair_matte(target, source, source_box, box,
                                    source_alpha=bytes([255]) * (250 * 250),
                                    head_fit={**fit, "body_framed": False})
    assert any(matte["matte"])
    x0, _, width, _ = matte["zone"]
    assert all(abs(x0 + i % width + 0.5 - 90) + 0.5 <= 59 / 2
               for i, a in enumerate(matte["matte"]) if a)


def test_low_coverage_retains_target_hair_and_names_reason():
    box = _scene_box()
    target = _skin_scene(skin=(120, 85, 65), hair=True, hat=True, size=240)
    source = raster.Image(240, 240, bytes((30, 18, 12)) * (240 * 240))
    output, info = surface.replace_headwear_hair(
        target, target, source, box, box, source_alpha=bytes(240 * 240))
    assert output.to_bytes() == target.to_bytes()
    assert info["hair_transferred"] is False
    assert info["reason"] == "insufficient_hairline_coverage"


def test_soft_matte_never_uses_black_canvas_colour():
    box = _scene_box()
    target = _skin_scene(skin=(120, 85, 65), hair=True, hat=True, size=240)
    source, alpha = _pattern_source_with_alpha(240, 240, box)
    # Even an opaque near-black backdrop in the pack contributes no colour.
    matte = surface.pack_hair_matte(
        target, source, box, box, source_alpha=bytes([255]) * len(alpha))
    assert any(0 < a < 255 for a in matte["matte"])
    assert all(max(matte["rgb"][i * 3:i * 3 + 3]) >= 8
               for i, a in enumerate(matte["matte"]) if a)


def test_head_scale_cli_validation():
    args = ["--pack", "p", "--target", "t", "--out", "o"]
    parser = build_parser()
    for cmd in ("swap-image", "qa"):
        assert parser.parse_args([cmd, *args, "--head-scale", "1.2"]).head_scale == 1.2
        with pytest.raises(SystemExit):
            parser.parse_args([cmd, *args, "--head-scale", "nan"])


def test_committed_body_scale_receipts():
    root = Path(__file__).resolve().parents[1]
    summary = json.loads((root / "docs/reference/SWAPFORGE_BODY_SCALE_SUMMARY.json").read_text())
    assert summary["passed"]
    assert set(summary["runs"]) == {"natural", "anime_max", "short-heavy"}
    for run in summary["runs"].values():
        scores = run["qa"]
        assert run["passed"] and run["body_qa_matches"]
        assert scores["resolution"]["target"] == scores["resolution"]["output"]
        assert scores["alpha_preserved"] and scores["alpha"]["output_has_channel"]
        assert scores["alpha"]["target_sha256"] == scores["alpha"]["output_sha256"]
        head = scores["head_scale"]
        assert head["body_framed"] and head["passed"]
        assert head["head_width"] <= min(head["shoulder_width"], head["width_limit"])
        assert scores["identity"]["cosine"] >= 0.60
        assert max(scores["neck_de_left"], scores["neck_de_right"]) <= 5.0
        assert scores["jaw_seam"] <= 0.010
