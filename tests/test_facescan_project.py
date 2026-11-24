"""Projection painter (`headshots/facescan/project.py`) on a synthetic head: no Blender, no model."""
from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np
import pytest
from PIL import Image

from headshots.facescan import project


def face68(cx: float, cy: float, scale: float, *, mouth_open: float = 0.0) -> np.ndarray:
    """A plausible iBUG-68 layout centred on (cx, cy), `scale` ~ half the face width."""
    pts = [(cx - scale * np.cos(np.pi * i / 16), cy - 0.1 * scale + np.sin(np.pi * i / 16) * 1.1 * scale)
           for i in range(17)]                                       # jaw 0-16, left to right
    for i in range(5):                                               # brows 17-26
        pts.append((cx - 0.75 * scale + i * 0.13 * scale, cy - 0.45 * scale))
    for i in range(5):
        pts.append((cx + 0.23 * scale + i * 0.13 * scale, cy - 0.45 * scale))
    for i in range(4):                                               # nose bridge 27-30
        pts.append((cx, cy - 0.3 * scale + i * 0.13 * scale))
    for i in range(5):                                               # nostrils 31-35
        pts.append((cx - 0.16 * scale + i * 0.08 * scale, cy + 0.25 * scale))
    for side in (-1, 1):                                             # eyes 36-47
        ex = cx + side * 0.4 * scale
        for dx, dy in ((-0.15, 0), (-0.05, -0.06), (0.05, -0.06), (0.15, 0), (0.05, 0.06), (-0.05, 0.06)):
            pts.append((ex + dx * scale, cy - 0.25 * scale + dy * scale))
    mouth_y = cy + 0.55 * scale
    outer = [(-0.3, 0), (-0.2, -0.07), (-0.08, -0.1), (0, -0.08), (0.08, -0.1), (0.2, -0.07),
             (0.3, 0), (0.2, 0.09), (0.08, 0.12), (0, 0.12), (-0.08, 0.12), (-0.2, 0.09)]
    pts += [(cx + dx * scale, mouth_y + dy * scale) for dx, dy in outer]   # 48-59
    gap = mouth_open * 0.6 * scale / 2
    inner = [(-0.25, 0), (-0.08, -0.005 - gap / scale), (0, -0.005 - gap / scale), (0.08, -0.005 - gap / scale),
             (0.25, 0), (0.08, 0.005 + gap / scale), (0, 0.005 + gap / scale), (-0.08, 0.005 + gap / scale)]
    pts += [(cx + dx * scale, mouth_y + dy * scale) for dx, dy in inner]   # 60-67
    arr = np.asarray(pts, dtype=float)
    assert arr.shape == (68, 2)
    return arr


def write_head(tmp: Path, size: int = 256, tex: int = 256, *, srgb: bool = False) -> tuple[Path, Path]:
    """A head whose front view maps straight onto the texture (u = x/size, v = 1 - y/size)."""
    head = tmp / "head"
    head.mkdir()
    ys, xs = np.mgrid[0:size, 0:size].astype(float)
    disc = (xs - size / 2) ** 2 + (ys - size / 2) ** 2 < (0.45 * size) ** 2
    u, v = (xs + 0.5) / size, 1.0 - (ys + 0.5) / size
    probe = np.full_like(u, 0.5)
    if srgb:
        enc = lambda c: np.where(c <= 0.0031308, 12.92 * c, 1.055 * c ** (1 / 2.4) - 0.055)
        u, v, probe = enc(u), enc(v), enc(probe)
    bgra = np.zeros((size, size, 4), dtype=np.uint16)
    bgra[..., 0] = np.rint(probe * 65535)
    bgra[..., 1] = np.rint(v * 65535)
    bgra[..., 2] = np.rint(u * 65535)
    bgra[..., 3] = np.where(disc, 65535, 0)
    cv2.imwrite(str(head / project.FRONT_UV_PNG), bgra)
    Image.fromarray(np.full((size, size, 3), 90, np.uint8)).save(head / project.FRONT_PNG)
    pts = face68(size / 2, size / 2, 0.28 * size)
    (head / project.FRONT_LANDMARKS).write_text(json.dumps({"points": pts.tolist()}))
    base = tmp / "base.png"
    Image.fromarray(np.full((tex, tex, 3), (120, 80, 60), np.uint8)).save(base)
    return head, base


def write_photo(tmp: Path, *, mouth_open: float = 0.0) -> tuple[Path, dict]:
    photo = tmp / "photo.png"
    img = np.zeros((300, 300, 3), np.uint8)
    img[...] = (200, 170, 150)
    img[:, :150] = (180, 150, 130)                     # a left/right split, so detail exists
    Image.fromarray(img).save(photo)
    return photo, {"points": face68(150, 150, 85, mouth_open=mouth_open).tolist()}


def test_projects_the_photo_and_keeps_the_eyes(tmp_path):
    head, base = write_head(tmp_path)
    photo, lm = write_photo(tmp_path)
    out = tmp_path / "out.png"
    result = project.project_paint(base, photo, lm, head, out, delight_sigma=0.0, tone_match=False)
    assert result["ok"] and out.is_file()
    assert result["eye_texels"] > 0
    painted = np.asarray(Image.open(out).convert("RGB")).astype(int)
    original = np.asarray(Image.open(base).convert("RGB")).astype(int)
    # The face centre (nose, texel ~ (128, 128)) took the photo's colour.
    assert abs(painted[140, 128] - np.array([190, 160, 140])).max() < 25
    # Far outside the face (corner) the base is untouched.
    assert (painted[5, 5] == original[5, 5]).all()
    # Eye centres: byte-identical to the base.
    eye = face68(128, 128, 0.28 * 256)[36:42].mean(axis=0).astype(int)
    assert (painted[eye[1], eye[0]] == original[eye[1], eye[0]]).all()


def test_open_mouth_keeps_the_base_lips(tmp_path):
    head, base = write_head(tmp_path)
    photo, lm = write_photo(tmp_path, mouth_open=1.0)
    out = tmp_path / "out.png"
    result = project.project_paint(base, photo, lm, head, out, delight_sigma=0.0, tone_match=False)
    assert result["mouth_open"] > project.MOUTH_OPEN_RATIO
    assert any("mouth is open" in w for w in result["warnings"])
    painted = np.asarray(Image.open(out).convert("RGB")).astype(int)
    lips = face68(128, 128, 0.28 * 256)[48:60].mean(axis=0).astype(int)
    assert (painted[lips[1], lips[0]] == np.array([120, 80, 60])).all()


def test_closed_mouth_paints_the_lips(tmp_path):
    head, base = write_head(tmp_path)
    photo, lm = write_photo(tmp_path)
    result = project.project_paint(base, photo, lm, head, tmp_path / "o.png", delight_sigma=0.0, tone_match=False)
    assert result["mouth_open"] < project.MOUTH_OPEN_RATIO
    assert not any("mouth" in w for w in result["warnings"])


def test_uv_pass_decodes_a_display_curve(tmp_path):
    head, _ = write_head(tmp_path, srgb=True)
    u, v, mask = project.read_uv_pass(head / project.FRONT_UV_PNG)
    assert mask[128, 128]
    assert abs(u[128, 128] - 128.5 / 256) < 2e-3
    assert abs(v[128, 128] - (1 - 128.5 / 256)) < 2e-3


def test_uv_pass_refuses_an_unknown_probe(tmp_path):
    bgra = np.zeros((8, 8, 4), np.uint16)
    bgra[..., 0] = 20000
    bgra[..., 3] = 65535
    path = tmp_path / "uv.png"
    cv2.imwrite(str(path), bgra)
    with pytest.raises(project.ProjectError, match="probe"):
        project.read_uv_pass(path)


def test_missing_views_are_refused(tmp_path):
    photo, lm = write_photo(tmp_path)
    base = tmp_path / "b.png"
    Image.fromarray(np.zeros((64, 64, 3), np.uint8)).save(base)
    with pytest.raises(project.ProjectError, match="prepare_head"):
        project.project_paint(base, photo, lm, tmp_path / "nohead", tmp_path / "o.png")
    assert not (tmp_path / "o.png").exists()


def test_extend_landmarks_is_the_same_rule_on_any_face():
    a = face68(100, 100, 50)
    b = face68(300, 220, 80)
    ea, eb = project.extend_landmarks(a), project.extend_landmarks(b)
    assert ea.shape == eb.shape and ea.shape[0] > 68
    # A similarity transform maps a onto b; the anchors must follow it.
    scale = 80 / 50
    assert np.allclose((ea - [100, 100]) * scale + [300, 220], eb, atol=1e-6)
    # Forehead anchors sit above the brows.
    assert (ea[68:78, 1] < a[17:27, 1]).all()


def test_prepare_head_renders_and_detects_once(tmp_path):
    calls = []

    def render(mesh, color, out, size, view):
        calls.append(view)
        Path(out).write_bytes(b"x")
        return {"ok": True}

    def detect(path):
        calls.append("detect")
        return {"points": [[0, 0]] * 68}

    head = tmp_path / "h"
    head.mkdir()
    first = project.prepare_head(head, tmp_path / "m.fbx", tmp_path / "c.png", render=render, detect=detect)
    assert first["ok"] and calls == ["front", "front_uv", "detect"]
    second = project.prepare_head(head, tmp_path / "m.fbx", tmp_path / "c.png", render=render, detect=detect)
    assert second["ok"] and calls == ["front", "front_uv", "detect"]


def test_prepare_head_reports_a_failed_render(tmp_path):
    result = project.prepare_head(tmp_path, "m", "c", render=lambda *a, **k: {"ok": False, "error": "boom"},
                                  detect=lambda p: {})
    assert not result["ok"] and "boom" in result["error"]


def test_ring_tone_shift_moves_the_tone_and_keeps_the_contrast(tmp_path):
    head, base = write_head(tmp_path)
    photo, lm = write_photo(tmp_path)
    off = project.project_paint(base, photo, lm, head, tmp_path / "off.png", delight_sigma=0.0, tone_match="off")
    ring = project.project_paint(base, photo, lm, head, tmp_path / "ring.png", delight_sigma=0.0, tone_match="ring")
    assert off["ok"] and ring["ok"]
    a = np.asarray(Image.open(tmp_path / "off.png").convert("RGB")).astype(float)
    b = np.asarray(Image.open(tmp_path / "ring.png").convert("RGB")).astype(float)
    # The photo's left/right split survives the shift (contrast kept) ...
    assert abs((a[140, 100] - a[140, 156]).mean() - (b[140, 100] - b[140, 156]).mean()) < 4
    # ... while the face as a whole moved toward the base's darker skin.
    assert b[140, 128].mean() < a[140, 128].mean() - 10


def test_unknown_tone_mode_is_refused(tmp_path):
    head, base = write_head(tmp_path)
    photo, lm = write_photo(tmp_path)
    with pytest.raises(project.ProjectError, match="tone_match"):
        project.project_paint(base, photo, lm, head, tmp_path / "o.png", tone_match="sepia")


def test_no_eye_texels_is_a_refusal_not_a_warning(tmp_path, monkeypatch):
    head, base = write_head(tmp_path)
    photo, lm = write_photo(tmp_path)
    monkeypatch.setattr(project, "_eye_mask", lambda points, shape: np.zeros(shape, np.uint8))
    with pytest.raises(project.ProjectError, match="eye texels"):
        project.project_paint(base, photo, lm, head, tmp_path / "o.png")
    assert not (tmp_path / "o.png").exists()


def test_the_eye_check_catches_a_changed_eye_texel():
    base = np.zeros((8, 8, 3), np.uint8)
    eyes = np.zeros((8, 8), bool)
    eyes[2:4, 2:4] = True
    project.check_eyes(base.copy(), base, eyes)          # identical: passes
    leaked = base.copy()
    leaked[3, 3] = 1
    with pytest.raises(AssertionError, match="eye/lid"):
        project.check_eyes(leaked, base, eyes)
    leaked_outside = base.copy()
    leaked_outside[6, 6] = 9
    project.check_eyes(leaked_outside, base, eyes)       # outside the eyes is the painter's


def test_boolean_tone_match_keeps_its_old_meaning(tmp_path):
    head, base = write_head(tmp_path)
    photo, lm = write_photo(tmp_path)
    kw = {"delight_sigma": 0.0}
    project.project_paint(base, photo, lm, head, tmp_path / "true.png", tone_match=True, **kw)
    project.project_paint(base, photo, lm, head, tmp_path / "full.png", tone_match="full", **kw)
    project.project_paint(base, photo, lm, head, tmp_path / "false.png", tone_match=False, **kw)
    project.project_paint(base, photo, lm, head, tmp_path / "off.png", tone_match="off", **kw)
    read = lambda name: np.asarray(Image.open(tmp_path / name))
    assert np.array_equal(read("true.png"), read("full.png"))
    assert np.array_equal(read("false.png"), read("off.png"))
    with pytest.raises(project.ProjectError, match="tone_match"):
        project.project_paint(base, photo, lm, head, tmp_path / "one.png", tone_match=1, **kw)
