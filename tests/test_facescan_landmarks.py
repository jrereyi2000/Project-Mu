"""Landmark detection for the Tier T painter (CYBERFACE_TIER_T_PLAN U6).

The detector itself is injected everywhere, so these tests never load InsightFace or a model:
what is pinned is the JSON contract `compose.paint` reads, the region derivation, the
canonical-set agreement check, and the CLI's behaviour on a bad input.
"""
import json
import sys

import numpy as np
import pytest

from headshots.facescan import landmarks as lm


class Face:
    def __init__(self, points, score=0.9, box=(10, 10, 110, 110)):
        self.landmark_3d_68 = np.asarray(points, dtype=np.float64)
        self.det_score = score
        self.bbox = np.asarray(box, dtype=np.float64)


def standard_points(width=200, height=200):
    """A front-facing 68-point set inside a width x height image."""
    points = np.zeros((68, 2), dtype=np.float64)
    points[0] = [0.30 * width, 0.45 * height]          # jaw left
    points[16] = [0.70 * width, 0.45 * height]         # jaw right
    points[27] = [0.50 * width, 0.35 * height]         # nose bridge
    points[8] = [0.50 * width, 0.70 * height]          # chin
    for i in range(36, 42):
        points[i] = [0.40 * width + (i - 36) * 0.012 * width, 0.40 * height]
    for i in range(42, 48):
        points[i] = [0.55 * width + (i - 42) * 0.012 * width, 0.40 * height]
    for i in range(48, 60):
        points[i] = [0.42 * width + (i - 48) * 0.012 * width, 0.58 * height]
    for i in (1, 2, 3, 4, 5):
        points[i] = [0.30 * width + i * 0.02 * width, 0.48 * height]
    for i in (11, 12, 13, 14, 15):
        points[i] = [0.70 * width - (16 - i) * 0.02 * width, 0.48 * height]
    return points


def write_image(path, width=200, height=200):
    cv2 = pytest.importorskip("cv2")
    image = np.full((height, width, 3), 120, dtype=np.uint8)
    cv2.imwrite(str(path), image)
    return path


def detector_returning(points):
    def detector(_image):
        return [Face(points)]
    return detector


def test_detect_returns_the_contract_the_painter_reads(tmp_path):
    image = write_image(tmp_path / "player.webp", 700, 508)
    points = standard_points(700, 508)

    payload = lm.detect(image, detector=detector_returning(points))

    assert payload["image_size"] == [700, 508]
    assert payload["size"] == 700
    assert len(payload["points"]) == 68
    assert len(payload["points"][0]) == 2
    for key in ("left_eye", "right_eye", "lips", "mouth_corners", "left_ear", "right_ear"):
        assert key in payload["regions"]
    assert len(payload["regions"]["mouth_corners"]) == 4       # bbox; `compose` refuses 2 points
    assert len(payload["neck_band"]) == 4
    assert payload["neck_band"][2][1] == pytest.approx(508, abs=1)   # to the image bottom


def test_eyes_and_lips_come_from_the_ibug_indices(tmp_path):
    image = write_image(tmp_path / "p.webp")
    points = standard_points()
    payload = lm.detect(image, detector=detector_returning(points))

    assert np.allclose(payload["regions"]["left_eye"], points[36:42])
    assert np.allclose(payload["regions"]["right_eye"], points[42:48])
    assert np.allclose(payload["regions"]["lips"], points[48:60])
    corners = payload["regions"]["mouth_corners"]
    assert len(corners) == 4                                   # a bbox, not two points
    assert corners[0] < points[48, 0] < corners[2]             # spans both corners
    assert corners[0] < points[54, 0] < corners[2]
    assert corners[1] < points[48, 1] < corners[3]


def test_ears_are_estimated_outwards_and_below_the_brow(tmp_path):
    image = write_image(tmp_path / "p.webp")
    points = standard_points()
    regions = lm.regions_from_68(points)

    left = np.asarray(regions["left_ear"])
    right = np.asarray(regions["right_ear"])
    assert left[:, 0].min() < points[2, 0]        # reaches outside the jaw
    assert right[:, 0].max() > points[14, 0]
    assert left[:, 1].max() > points[2, 1]        # and down past the jaw line


def test_no_face_is_an_error_not_a_blank_set(tmp_path):
    image = write_image(tmp_path / "p.webp")
    with pytest.raises(lm.LandmarkError):
        lm.detect(image, detector=lambda _image: [])


def test_a_low_score_face_is_ignored(tmp_path):
    image = write_image(tmp_path / "p.webp")
    with pytest.raises(lm.LandmarkError):
        lm.detect(image, detector=lambda _image: [Face(standard_points(), score=0.1)])


def test_the_larger_face_wins_when_two_are_found(tmp_path):
    image = write_image(tmp_path / "p.webp")
    small = standard_points() * 0.5
    big = standard_points()

    def detector(_image):
        return [Face(small, box=(0, 0, 40, 40)), Face(big, box=(0, 0, 400, 400))]

    payload = lm.detect(image, detector=detector)
    assert np.allclose(payload["regions"]["left_eye"], big[36:42])


def test_a_wrong_point_count_is_refused():
    with pytest.raises(lm.LandmarkError):
        lm.regions_from_68(np.zeros((106, 2)))


def test_canonical_takes_the_median_and_reports_agreement(tmp_path):
    cv2 = pytest.importorskip("cv2")
    paths = []
    for index, tone in enumerate((10, 40, 70)):
        image = np.full((200, 200, 3), tone, dtype=np.uint8)
        path = tmp_path / f"head{index}.png"
        cv2.imwrite(str(path), image)
        paths.append(path)

    shifts = {10: 0.0, 40: 2.0, 70: 4.0}

    def detector(image):
        return [Face(standard_points() + np.array([shifts[int(image[0, 0, 0])], 0.0]))]

    payload = lm.canonical(paths, detector=detector)

    assert len(payload["points"]) == 68
    assert payload["sources"] and payload["warnings"] == []
    # the median of 0/2/4 is 2 px, and the worst offset from it is 2 px
    assert payload["worst_offset_px"] == pytest.approx(2.0, abs=0.6)
    assert payload["agreement_share"] < lm.MAX_AGREEMENT_SHARE


def test_canonical_warns_when_the_heads_disagree(tmp_path):
    paths = [write_image(tmp_path / "a.png"), write_image(tmp_path / "b.png")]
    states = {"n": 0}

    def detector(_image):
        shift = 0.0 if states["n"] == 0 else 80.0      # 40% of the face width apart
        states["n"] += 1
        return [Face(standard_points() + np.array([shift, 0.0]))]

    payload = lm.canonical(paths, detector=detector)

    assert payload["agreement_share"] > lm.MAX_AGREEMENT_SHARE
    assert any("may not suit every head" in warning for warning in payload["warnings"])


def test_canonical_skips_an_unreadable_head_and_still_returns(tmp_path):
    good = write_image(tmp_path / "good.png")
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"not an image")
    payload = lm.canonical([good, bad], detector=detector_returning(standard_points()))
    assert len(payload["sources"]) == 1
    assert any("skipped bad.png" in warning for warning in payload["warnings"])


def test_cli_writes_a_landmark_file_beside_the_image(tmp_path):
    image = write_image(tmp_path / "1.webp")
    points = standard_points()
    lm._DETECTOR = detector_returning(points)
    try:
        code = lm._main(["headshots", str(image)])
    finally:
        lm._DETECTOR = None
    target = image.with_name("1.landmarks.json")
    assert code == 0 and target.is_file()
    payload = json.loads(target.read_text())
    assert payload["image_size"] == [200, 200] and len(payload["points"]) == 68


def test_cli_reports_a_missing_face_per_image(tmp_path, capsys):
    image = write_image(tmp_path / "2.webp")
    lm._DETECTOR = lambda _image: []
    try:
        code = lm._main(["headshots", str(image)])
    finally:
        lm._DETECTOR = None
    out = capsys.readouterr().out.strip().splitlines()[-1]
    assert code == 1 and json.loads(out)["ok"] is False


def test_cli_needs_a_command():
    assert lm._main([]) == 2
