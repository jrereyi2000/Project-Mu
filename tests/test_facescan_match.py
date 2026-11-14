"""Unit tests for base-head matching (CYBERFACE_TIER_T_PLAN.md §2.3, §4).

Synthetic library rows and tiny PNGs; the embedder is a stub that reads the crop's mean colour, so
no model, no network and no GPU is involved. The tone bucket is the hard rule, the tie-break must be
deterministic, and a clean-shaven player must never be given a bearded base.
"""
import json
import struct
import zlib
from pathlib import Path

import numpy as np
import pytest

from headshots.facescan import match


def _png(path: Path, width: int = 32, height: int = 32, rgb=(200, 40, 40)) -> Path:
    raw = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )
    return path


def _row(asset, tone, hair=None, facial_hair=None):
    return {
        "asset": asset,
        "folder": f"content/characters/player/players/{asset[0].lower()}/{asset}",
        "letter": asset[0].lower(),
        "tone": tone,
        "hair": hair,
        "facial_hair": facial_hair,
        "color_png": f"{asset}/color.png",
        "width": 32,
        "height": 32,
        "has_normal": False,
        "mesh_fbx": None,
    }


def _index(tmp_path: Path, rows) -> dict:
    return {"version": 1, "root": str(tmp_path), "count": len(rows), "heads": list(rows)}


def test_tone_bucket_is_never_crossed(tmp_path):
    headshot = _png(tmp_path / "headshot.png")
    index = _index(tmp_path, [_row("gen_2_N_N_001", 2), _row("gen_1_N_N_002", 1), _row("gen_5_N_N_003", 5)])

    choice = match.choose_base({"tone": "light"}, headshot, index)

    assert choice["asset"] in {"gen_1_N_N_002", "gen_2_N_N_001"}
    text = "\n".join(choice["reasons"])
    assert "rejected gen_5_N_N_003: tone digit 5 outside bucket (1, 2)" in text
    assert set(choice) == {"asset", "score", "reasons"}


def test_body_skin_tone_8_maps_to_head_digit_7(tmp_path):
    headshot = _png(tmp_path / "headshot.png")
    index = _index(tmp_path, [_row("gen_6_N_N_001", 6), _row("gen_7_N_N_002", 7)])

    choice = match.choose_base({"skin_tone": 8}, headshot, index)

    assert choice["asset"] == "gen_7_N_N_002"
    assert "body skinTone 8 -> head digit 7" in "\n".join(choice["reasons"])


def test_empty_tone_bucket_is_an_error_naming_the_rejections(tmp_path):
    headshot = _png(tmp_path / "headshot.png")
    index = _index(tmp_path, [_row("gen_5_N_N_001", 5), _row("gen_6_N_N_002", 6)])

    with pytest.raises(match.FacescanMatchError) as caught:
        match.choose_base({"tone": "light"}, headshot, index)

    assert any("outside bucket" in reason for reason in caught.value.reasons)


def test_tie_break_is_deterministic_on_asset_name(tmp_path):
    headshot = _png(tmp_path / "headshot.png")
    rows = [_row("gen_2_N_N_009", 2), _row("gen_2_N_N_003", 2)]
    index = _index(tmp_path, rows)

    first = match.choose_base({"tone": "light"}, headshot, index)
    second = match.choose_base({"tone": "light"}, headshot, index)

    assert first == second
    assert first["asset"] == "gen_2_N_N_003"
    assert "tie-break" in "\n".join(first["reasons"])


def test_bearded_base_is_rejected_for_a_clean_shaven_player(tmp_path):
    headshot = _png(tmp_path / "headshot.png")
    rows = [_row("gen_2_B_B_001", 2, hair="B", facial_hair="B"),
            _row("gen_2_B_N_002", 2, hair="B", facial_hair="N")]
    index = _index(tmp_path, rows)

    choice = match.choose_base({"tone": "light", "facial_hair": "clean-shaven"}, headshot, index)

    assert choice["asset"] == "gen_2_B_N_002"
    assert "rejected gen_2_B_B_001" in "\n".join(choice["reasons"])
    assert "clean-shaven" in "\n".join(choice["reasons"])


def test_only_a_bearded_base_in_bucket_is_an_error(tmp_path):
    headshot = _png(tmp_path / "headshot.png")
    index = _index(tmp_path, [_row("gen_2_B_B_001", 2, hair="B", facial_hair="B")])

    with pytest.raises(match.FacescanMatchError):
        match.choose_base({"tone": "light", "facial_hair": "clean-shaven"}, headshot, index)


def test_missing_headshot_is_an_error_not_a_crash(tmp_path):
    index = _index(tmp_path, [_row("gen_2_N_N_001", 2)])
    with pytest.raises(match.FacescanMatchError) as caught:
        match.choose_base({"tone": "light"}, tmp_path / "nope.png", index)
    assert "not found" in str(caught.value)


def test_empty_library_is_an_error(tmp_path):
    headshot = _png(tmp_path / "headshot.png")
    with pytest.raises(match.FacescanMatchError):
        match.choose_base({"tone": "light"}, headshot, {"root": str(tmp_path), "heads": []})


def test_without_an_embedder_the_choice_is_tone_and_hair_only(tmp_path):
    headshot = _png(tmp_path / "headshot.png")
    # No PNGs on disk at all: the tone-only path must not touch the textures.
    rows = [_row("gen_2_N_N_001", 2, hair="B"), _row("gen_2_N_N_002", 2, hair="B", facial_hair="N")]
    index = _index(tmp_path, rows)

    choice = match.choose_base({"tone": "light", "hair": "short", "facial_hair": "clean-shaven"}, headshot, index)

    assert choice["asset"] == "gen_2_N_N_002"
    text = "\n".join(choice["reasons"])
    assert "no embedder" in text
    assert "tone + hair only" in text


def test_identity_uses_a_frontal_crop_when_an_embedder_is_injected(tmp_path):
    headshot = _png(tmp_path / "headshot.png", 256, 256, rgb=(255, 0, 0))
    red = _png(tmp_path / "gen_2_N_N_001" / "color.png", 256, 256, rgb=(255, 0, 0))
    _png(tmp_path / "gen_2_N_N_002" / "color.png", 256, 256, rgb=(0, 0, 255))
    # Landmarks on the red base, so the crop is the face box rather than the whole sheet.
    points = [[512 + (i % 8) * 128, 512 + (i // 8) * 80] for i in range(68)]
    (tmp_path / "gen_2_N_N_001" / "landmarks.json").write_text(
        json.dumps({"asset": "gen_2_N_N_001", "size": [2048, 2048], "count": 68, "points": points})
    )
    index = _index(tmp_path, [_row("gen_2_N_N_001", 2), _row("gen_2_N_N_002", 2)])

    def embed(path):
        from PIL import Image

        with Image.open(path) as image:
            return np.asarray(image.convert("RGB"), dtype=float).reshape(-1, 3).mean(axis=0)

    choice = match.choose_base({"tone": "light"}, headshot, index, embed=embed)

    assert choice["asset"] == "gen_2_N_N_001"
    text = "\n".join(choice["reasons"])
    assert "identity: cosine" in text
    assert "landmarks crop" in text
    assert red.is_file()


def test_a_missing_texture_does_not_crash_the_identity_step(tmp_path):
    headshot = _png(tmp_path / "headshot.png")
    _png(tmp_path / "gen_2_N_N_002" / "color.png", rgb=(255, 0, 0))
    index = _index(tmp_path, [_row("gen_2_N_N_001", 2), _row("gen_2_N_N_002", 2)])

    def embed(path):
        return np.array([1.0, 0.0, 0.0])

    choice = match.choose_base({"tone": "light"}, headshot, index, embed=embed)

    assert choice["asset"] == "gen_2_N_N_002"
    assert "texture missing" in "\n".join(choice["reasons"])


def test_arcface_cosine_and_embedder_pick_largest_face_and_return_none_when_missing(tmp_path):
    from types import SimpleNamespace

    a = _png(tmp_path / "a.png", 32, 32, rgb=(255, 0, 0))
    b = _png(tmp_path / "b.png", 32, 32, rgb=(0, 0, 255))
    empty = _png(tmp_path / "empty.png", 32, 32, rgb=(0, 0, 0))

    def fake_recognizer(image_bgr):
        # `_read_bgr` loads BGR; (255, 0, 0) RGB is (0, 0, 255) BGR
        mean = image_bgr.mean(axis=(0, 1))
        if mean[2] > 200:
            small = SimpleNamespace(det_score=0.95, bbox=[0, 0, 5, 5], normed_embedding=[0.0, 1.0])
            large = SimpleNamespace(det_score=0.90, bbox=[0, 0, 20, 20], normed_embedding=[1.0, 0.0])
            return [small, large]
        if mean[0] > 200:
            return [SimpleNamespace(det_score=0.90, bbox=[0, 0, 20, 20], normed_embedding=[0.8, 0.6])]
        return []

    assert match.arcface_cosine(a, b, recognizer=fake_recognizer) == pytest.approx(0.8)
    assert match.arcface_cosine(a, empty, recognizer=fake_recognizer) is None

    embed = match.insightface_embedder(recognizer=fake_recognizer)
    assert embed(a).tolist() == pytest.approx([1.0, 0.0])
    assert embed(empty).size == 0


def _textured_png(path: Path, width: int = 64, height: int = 64, rgb=(220, 190, 170)) -> Path:
    """Write a >=1KB 64x64 PNG with small deterministic noise so zlib does not shrink it <1KB."""
    rng = np.random.default_rng(7)
    base = np.array(rgb, dtype=np.int16).reshape(1, 1, 3)
    arr = np.clip(base + rng.integers(-4, 5, size=(height, width, 3)), 0, 255).astype(np.uint8)
    raw = b"".join(b"\x00" + arr[r].tobytes() for r in range(height))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )
    return path


def test_infer_texture_tone_and_choose_base_on_named_heads(tmp_path):
    headshot = _png(tmp_path / "headshot.png")
    light_tex = _textured_png(tmp_path / "FolesNick_11214" / "color.png", 64, 64, rgb=(220, 190, 170))
    dark_tex = _textured_png(tmp_path / "SmithJohn_22334" / "color.png", 64, 64, rgb=(60, 42, 32))
    tiny_tex = _png(tmp_path / "TinyStub_33445" / "color.png", 32, 32, rgb=(220, 190, 170))
    assert light_tex.stat().st_size >= 1024
    assert dark_tex.stat().st_size >= 1024
    assert tiny_tex.stat().st_size < 1024

    assert match.infer_texture_tone(light_tex) == 1
    assert match.infer_texture_tone(dark_tex) == 7
    assert match.infer_texture_tone(tiny_tex) is None
    assert match.infer_texture_tone(tmp_path / "missing.png") is None

    index = _index(tmp_path, [
        _row("FolesNick_11214", None),
        _row("SmithJohn_22334", None),
    ])

    light_choice = match.choose_base({"tone": "light"}, headshot, index)
    assert light_choice["asset"] == "FolesNick_11214"
    light_reasons = "\n".join(light_choice["reasons"])
    assert "inferred tone 1" in light_reasons
    assert "rejected SmithJohn_22334: inferred tone 7 outside bucket (1, 2)" in light_reasons

    dark_choice = match.choose_base({"tone": "deep brown"}, headshot, index)
    assert dark_choice["asset"] == "SmithJohn_22334"
    dark_reasons = "\n".join(dark_choice["reasons"])
    assert "inferred tone 7" in dark_reasons
    assert "rejected FolesNick_11214: inferred tone 1 outside bucket (7,)" in dark_reasons

    tiny_index = _index(tmp_path, [_row("TinyStub_33445", None)])
    with pytest.raises(match.FacescanMatchError) as caught:
        match.choose_base({"tone": "light"}, headshot, tiny_index)
    assert "rejected TinyStub_33445: tone unknown, cannot sit in bucket (1, 2)" in caught.value.reasons


def test_choose_base_falls_back_to_full_texture_when_crop_has_no_embedding(tmp_path):
    headshot = _png(tmp_path / "headshot.png")
    tex_a = _png(tmp_path / "AlphaOne_10001" / "color.png", 64, 64, rgb=(210, 180, 160))
    tex_b = _png(tmp_path / "BetaTwo_10002" / "color.png", 64, 64, rgb=(215, 185, 165))
    index = _index(tmp_path, [_row("AlphaOne_10001", 1), _row("BetaTwo_10002", 1)])

    def embed(path: Path):
        p = Path(path)
        if p == headshot:
            return [1.0, 0.0]
        if p.name == "color.png":
            return [0.2, 0.98] if p.parent.name == "AlphaOne_10001" else [0.95, 0.31]
        return np.array([], dtype=np.float32)

    choice = match.choose_base({"tone": "light"}, headshot, index, embed=embed)

    assert choice["asset"] == "BetaTwo_10002"
    assert "on the full-texture crop" in "\n".join(choice["reasons"])
    assert tex_a.is_file() and tex_b.is_file()



def test_choose_base_rejects_bright_texture_when_library_tone_is_4(tmp_path):
    """F1: library tone (from roster) overrides bright texture; tone-4 head is rejected for tone-2 player."""
    from PIL import Image
    from headshots.facescan import match as match_lib

    tex = tmp_path / "bright_tone4" / "color.png"
    tex.parent.mkdir(parents=True)
    Image.new("RGB", (64, 64), (245, 225, 210)).save(tex, format="PNG")
    index = {
        "root": str(tmp_path),
        "heads": [
            {"asset": "bright_tone4", "tone": 4, "tone_source": "roster", "color_png": "bright_tone4/color.png"},
            {"asset": "gen_2_N_N_001", "tone": 2, "tone_source": "asset_name", "color_png": "gen_2_N_N_001/color.png"},
        ],
    }
    hs = tmp_path / "hs.png"
    hs.write_bytes(b"fake")
    res = match_lib.choose_base({"name": "Player", "skin_tone": 2}, hs, index)
    assert res["asset"] == "gen_2_N_N_001"
    assert any("bright_tone4" in r and "rejected" in r for r in res["reasons"])


def test_frontal_crop_pads_canvas_and_handles_list_landmarks(tmp_path):
    """F2 & F8: frontal_crop pads to 2*size so faces don't touch the border, and ignores list landmarks."""
    from PIL import Image
    from headshots.facescan import match as match_lib

    tex = tmp_path / "head" / "color.png"
    tex.parent.mkdir(parents=True)
    Image.new("RGB", (128, 128), (180, 140, 120)).save(tex, format="PNG")
    lm = tex.with_name("landmarks.json")
    lm.write_text(json.dumps({"image_size": [128, 128], "points": [[40, 40], [88, 40], [64, 88]]}), encoding="utf-8")

    out = tmp_path / "crop.png"
    how, _ = match_lib.frontal_crop(tex, out, size=64)
    assert how == "landmarks"
    with Image.open(out) as im:
        assert im.size == (128, 128)

    # F8: list-valued landmarks.json must not raise AttributeError
    lm.write_text(json.dumps([1, 2, 3]), encoding="utf-8")
    how2, _ = match_lib.frontal_crop(tex, out, size=64)
    assert how2 == "whole-sheet"


def test_choose_base_full_texture_fallback_adds_visible_note(tmp_path):
    """F2: when crop yields no face and full-texture fallback runs, the reason line notes it visibly."""
    from PIL import Image
    from headshots.facescan import match as match_lib

    tex = tmp_path / "gen_2_N_N_001" / "color.png"
    tex.parent.mkdir(parents=True)
    Image.new("RGB", (64, 64), (180, 140, 120)).save(tex, format="PNG")
    index = {
        "root": str(tmp_path),
        "heads": [{"asset": "gen_2_N_N_001", "tone": 2, "color_png": "gen_2_N_N_001/color.png"}],
    }
    hs = tmp_path / "hs.png"
    Image.new("RGB", (64, 64), (180, 140, 120)).save(hs, format="PNG")

    def fake_embed(path):
        if Path(path).name == "color.png" or Path(path).name == "hs.png":
            return [1.0, 0.0]
        return [0.0, 0.0]

    res = match_lib.choose_base({"name": "P", "skin_tone": "light"}, hs, index, embed=fake_embed)
    assert any("full-sheet fallback" in r for r in res["reasons"])
