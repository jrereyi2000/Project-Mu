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
    assert set(choice) == {
        "asset", "score", "likeness", "likeness_measure", "likeness_reason",
        "render_cosine", "reasons",
    }
    assert choice["likeness"] is None  # no front views in this library
    assert choice["likeness_reason"] == "no_front_views"  # a null is named, never silent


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
    assert "tone + compatibility only" in text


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


def test_infer_texture_tone_is_a_measurement_only(tmp_path):
    """D33 Q1a: the CIELAB guess survives as a yardstick, and the matcher never uses it."""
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
    assert "measurement only" in (match.infer_texture_tone.__doc__ or "").lower()
    src = Path(match.__file__).read_text(encoding="utf-8")
    body = src.split("def choose_base(", 1)[1]
    assert "infer_texture_tone(" not in body


def test_a_head_with_no_roster_tone_is_rejected_not_inferred(tmp_path):
    """D33 Q1(a): a head no roster player owns keeps `tone: null` and is never picked for a toned
    player, even when its texture would have been guessed into the player's bucket and its identity
    is the best in the library."""
    headshot = _png(tmp_path / "headshot.png", 256, 256, rgb=(255, 0, 0))
    _textured_png(tmp_path / "FolesNick_11214" / "color.png", 64, 64, rgb=(220, 190, 170))
    _textured_png(tmp_path / "RosterHead_22001" / "color.png", 64, 64, rgb=(140, 120, 100))
    index = _index(tmp_path, [
        _row("FolesNick_11214", None),          # no roster player owns this head
        _row("RosterHead_22001", 2),            # roster tone
    ])

    def embed(path: Path):
        p = Path(path)
        if p == headshot:
            return np.array([1.0, 0.0])
        if p.name == "color.png":
            return np.array([1.0, 0.0]) if p.parent.name == "FolesNick_11214" else np.array([0.0, 1.0])
        return np.array([1.0, 0.0])

    choice = match.choose_base({"tone": "light"}, headshot, index, embed=embed)

    assert choice["asset"] == "RosterHead_22001"
    text = "\n".join(choice["reasons"])
    assert "rejected FolesNick_11214: tone unknown (no roster head owns it, tone not inferred)" in text
    assert "inferred tone" not in text

    unowned_only = _index(tmp_path, [_row("FolesNick_11214", None)])
    with pytest.raises(match.FacescanMatchError) as caught:
        match.choose_base({"tone": "light"}, headshot, unowned_only)
    assert "tone unknown (no roster head owns it, tone not inferred)" in "\n".join(caught.value.reasons)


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


def test_frontal_crop_pads_border_so_border_rejecting_embedder_succeeds(tmp_path):
    """F2: a detector that rejects faces touching the image border fails on an unpadded crop
    but succeeds on `frontal_crop`'s 2*size padded canvas via `landmarks crop`."""
    from PIL import Image

    tex_dir = tmp_path / "gen_2_N_N_001"
    tex_dir.mkdir(parents=True)
    tex = tex_dir / "color.png"
    sheet = np.zeros((256, 256, 3), dtype=np.uint8)
    sheet[80:176, 80:176] = (210, 170, 150)
    Image.fromarray(sheet, mode="RGB").save(tex, format="PNG")

    points = [[96, 96], [160, 96], [128, 160]]
    (tex_dir / "landmarks.json").write_text(
        json.dumps({"image_size": [256, 256], "points": points}), encoding="utf-8",
    )

    hs = tmp_path / "hs.png"
    hs_arr = np.zeros((128, 128, 3), dtype=np.uint8)
    hs_arr[32:96, 32:96] = (210, 170, 150)
    Image.fromarray(hs_arr, mode="RGB").save(hs, format="PNG")

    def border_rejecting_embed(path: Path):
        with Image.open(path) as im:
            arr = np.asarray(im.convert("RGB"))
        h, w = arr.shape[:2]
        ys, xs = np.where(np.any(arr > 0, axis=2))
        if xs.size == 0:
            return np.array([], dtype=float)
        x0, x1 = int(xs.min()), int(xs.max()) + 1
        y0, y1 = int(ys.min()), int(ys.max()) + 1
        if x0 <= 0 or y0 <= 0 or x1 >= w or y1 >= h:
            return np.array([], dtype=float)
        return np.array([1.0, 0.0], dtype=float)

    # An unpadded crop fills the whole image, touching every border -> rejected ([]).
    crop_size = 64
    box = match._crop_box(points, 256, 256)
    assert box is not None
    unpadded = tmp_path / "unpadded.png"
    with Image.open(tex) as im:
        im.convert("RGB").crop(box).resize((crop_size, crop_size), Image.LANCZOS).save(unpadded, format="PNG")
    assert border_rejecting_embed(unpadded).size == 0

    # frontal_crop's 2*size padded canvas keeps the face patch off the borders -> accepted.
    padded = tmp_path / "padded.png"
    how, _ = match.frontal_crop(tex, padded, size=crop_size)
    assert how == "landmarks"
    assert border_rejecting_embed(padded).tolist() == [1.0, 0.0]

    index = _index(tmp_path, [_row("gen_2_N_N_001", 2)])
    choice = match.choose_base({"tone": "light"}, hs, index, embed=border_rejecting_embed, crop_size=crop_size)
    assert choice["asset"] == "gen_2_N_N_001"
    reasons_text = "\n".join(choice["reasons"])
    assert "landmarks crop" in reasons_text
    assert "full-sheet fallback" not in reasons_text


def test_frontal_crop_yields_insightface_embeddings_for_most_real_heads(tmp_path):
    """F2: across the real base_heads library, >=90% of frontal_crop outputs yield embeddings."""
    from headshots.facescan import base_heads

    root = Path(__file__).resolve().parents[1]
    lib_dir = root / "data" / "facescan" / "base_heads"
    index_path = lib_dir / "index.json"
    if not index_path.is_file():
        pytest.skip("real base_heads library not present")
    if not (Path.home() / ".insightface" / "models" / "buffalo_l").is_dir():
        pytest.skip("insightface buffalo_l model cache not present")
    try:
        embed = match.insightface_embedder()
    except ImportError as exc:
        pytest.skip(f"insightface unavailable: {exc}")

    index = base_heads.load_index(index_path)
    heads = index.get("heads") or []
    assert heads
    non_empty = 0
    for row in heads:
        tex = base_heads.color_path(index, row)
        crop = tmp_path / f"{row['asset']}.png"
        match.frontal_crop(tex, crop)
        vec = np.asarray(embed(crop), dtype=float).ravel()
        if vec.size > 0 and np.any(vec):
            non_empty += 1
    assert non_empty / len(heads) >= 0.90


# --- D33 Q2 (option (c)): tone and base compatibility rank; identity only breaks a tie -------------


def _identity_embedder(headshot: Path, cosines: dict[str, float]):
    """An embedder that scores `headshot` against each base's `color.png` at the chosen cosine."""
    from PIL import Image  # noqa: PLC0415 - only these tests need to read the crops

    def embed(path: Path):
        p = Path(path)
        if p == headshot:
            return np.array([1.0, 0.0])
        if p.name != "color.png":
            return np.array([], dtype=float)  # force the full-texture fallback, where the name is known
        given = cosines[p.parent.name]
        return np.array([given, float(np.sqrt(max(0.0, 1.0 - given * given)))])
    return embed


def test_base_compatibility_outranks_the_identity_score(tmp_path):
    """Q2(c): a base whose inherited hair matches wins even when the identity cosine prefers another."""
    headshot = _png(tmp_path / "headshot.png")
    _png(tmp_path / "gen_2_H_N_001" / "color.png", 64, 64)   # long hair: incompatible with 'short'
    _png(tmp_path / "gen_2_B_N_002" / "color.png", 64, 64)   # short hair: compatible
    index = _index(tmp_path, [
        _row("gen_2_H_N_001", 2, hair="H", facial_hair="N"),
        _row("gen_2_B_N_002", 2, hair="B", facial_hair="N"),
    ])
    embed = _identity_embedder(headshot, {"gen_2_H_N_001": 1.0, "gen_2_B_N_002": -1.0})

    choice = match.choose_base(
        {"tone": 2, "hair": "short", "facial_hair": "clean-shaven"}, headshot, index, embed=embed
    )

    assert choice["asset"] == "gen_2_B_N_002"
    text = "\n".join(choice["reasons"])
    assert "base compatibility 1.00" in text
    assert "tie-break only, not ranked" in text
    # The composite that still carries the identity term is recorded for later measurement.
    assert choice["score"] == pytest.approx(0.65, abs=1e-6)


def test_identity_breaks_a_tie_between_equally_compatible_bases(tmp_path):
    """Q2(c): inside one bucket, with compatibility equal, the higher identity cosine still wins."""
    headshot = _png(tmp_path / "headshot.png")
    _png(tmp_path / "gen_2_B_N_003" / "color.png", 64, 64)
    _png(tmp_path / "gen_2_B_N_004" / "color.png", 64, 64)
    index = _index(tmp_path, [
        _row("gen_2_B_N_003", 2, hair="B", facial_hair="N"),
        _row("gen_2_B_N_004", 2, hair="B", facial_hair="N"),
    ])
    embed = _identity_embedder(headshot, {"gen_2_B_N_003": -0.5, "gen_2_B_N_004": 0.9})

    choice = match.choose_base(
        {"tone": 2, "hair": "short", "facial_hair": "clean-shaven"}, headshot, index, embed=embed
    )

    assert choice["asset"] == "gen_2_B_N_004"


def test_another_tone_bucket_is_never_picked_whatever_its_identity(tmp_path):
    """Q2(c): tone is the bucket, so the best-looking base outside it cannot win; identity is
    only ever compared inside one bucket."""
    headshot = _png(tmp_path / "headshot.png")
    _png(tmp_path / "gen_2_B_N_005" / "color.png", 64, 64)
    _png(tmp_path / "gen_4_B_N_006" / "color.png", 64, 64)
    index = _index(tmp_path, [
        _row("gen_2_B_N_005", 2, hair="B", facial_hair="N"),
        _row("gen_4_B_N_006", 4, hair="B", facial_hair="N"),
    ])
    embed = _identity_embedder(headshot, {"gen_2_B_N_005": -1.0, "gen_4_B_N_006": 1.0})

    choice = match.choose_base(
        {"tone": 2, "hair": "short", "facial_hair": "clean-shaven"}, headshot, index, embed=embed
    )

    assert choice["asset"] == "gen_2_B_N_005"
    assert "rejected gen_4_B_N_006: tone digit 4 outside bucket (2,)" in "\n".join(choice["reasons"])


# --- likeness of the head as it renders (M-2466) ----------------------------------------------------

def _face_points(stretch: float = 1.0) -> list[list[float]]:
    """68 points on a rough face; `stretch` lengthens the face vertically (a different shape)."""
    rng = np.random.default_rng(7)
    base = rng.uniform(0, 100, size=(68, 2))
    base[:, 1] *= stretch
    return base.tolist()


def _front_views(tmp_path: Path, asset: str, rgb, points) -> None:
    folder = tmp_path / asset
    _png(folder / "front.png", rgb=rgb)
    (folder / "front.landmarks.json").write_text(json.dumps({"points": points}))


def _colour_embed(path: Path) -> np.ndarray:
    """A fake embedder: the image's mean colour, so 'looks like' means 'same colour'."""
    from PIL import Image

    with Image.open(path) as image:
        return np.asarray(image.convert("RGB"), dtype=float).reshape(-1, 3).mean(axis=0) - 100.0


def test_likeness_of_the_front_render_picks_the_head(tmp_path):
    headshot = _png(tmp_path / "photo.png", rgb=(200, 40, 40))
    for asset in ("alpha_1", "bravo_2"):
        _png(tmp_path / asset / "color.png")
    index = _index(tmp_path, [_row("alpha_1", 2), _row("bravo_2", 2)])
    _front_views(tmp_path, "alpha_1", (40, 200, 40), _face_points())
    _front_views(tmp_path, "bravo_2", (200, 40, 40), _face_points())

    choice = match.choose_base({"tone": 2}, headshot, index, embed=_colour_embed)

    assert choice["asset"] == "bravo_2"          # name order would pick alpha_1
    assert choice["render_cosine"] > 0.99
    assert "front-render cosine" in "\n".join(choice["reasons"])


def test_a_head_without_front_views_ranks_after_one_with_them(tmp_path):
    headshot = _png(tmp_path / "photo.png", rgb=(200, 40, 40))
    for asset in ("alpha_1", "bravo_2"):
        _png(tmp_path / asset / "color.png", rgb=(200, 40, 40))
    index = _index(tmp_path, [_row("alpha_1", 2), _row("bravo_2", 2)])
    _front_views(tmp_path, "bravo_2", (10, 10, 250), _face_points())   # unlike the photo, but measured

    choice = match.choose_base({"tone": 2}, headshot, index, embed=_colour_embed)

    assert choice["asset"] == "bravo_2"
    text = "\n".join(choice["reasons"])
    assert "1 of 2 candidates measured" in text
    assert "alpha_1 (no_front_views)" in text  # the unjudged head is named, not silently skipped


def test_shape_refines_when_there_is_no_embedder(tmp_path):
    """A run with no embedder keeps shape, but as its own labelled measure — never as likeness."""
    headshot = _png(tmp_path / "photo.png")
    (tmp_path / "photo.landmarks.json").write_text(json.dumps({"points": _face_points()}))
    for asset in ("alpha_1", "bravo_2"):
        _png(tmp_path / asset / "color.png")
    index = _index(tmp_path, [_row("alpha_1", 2), _row("bravo_2", 2)])
    _front_views(tmp_path, "alpha_1", (0, 0, 0), _face_points(stretch=1.8))
    _front_views(tmp_path, "bravo_2", (0, 0, 0), (np.asarray(_face_points()) * 3 + 40).tolist())

    choice = match.choose_base({"tone": 2}, headshot, index)

    assert choice["asset"] == "bravo_2"          # same shape at another scale and offset
    assert choice["render_cosine"] is None and choice["likeness"] > 0.99
    assert choice["likeness_measure"] == "shape_only"
    assert choice["likeness_reason"] == "no_embedder"
    text = "\n".join(choice["reasons"])
    assert "shape only" in text and "different measure" in text


# --- F1 (M-2542): an unmeasurable head is unknown, never a shape-only likeness ----------------------


def _likeness_embed(headshot: Path, vectors: dict[str, list[float]], faceless: set[str]):
    """Stub embedder: `[]` for a render in `faceless`, a chosen unit vector for the others."""
    def embed(path: Path):
        p = Path(path)
        if p == headshot:
            return np.array([1.0, 0.0])
        if p.name == "front.png":
            if p.parent.name in faceless:
                return np.array([], dtype=float)  # no detectable face in this render
            return np.asarray(vectors[p.parent.name], dtype=float)
        if p.name == "color.png":
            return np.array([1.0, 0.0])
        return np.array([], dtype=float)
    return embed


def test_a_head_with_no_detectable_face_ranks_after_a_measured_head(tmp_path):
    """The audit's repro (M-2542 F1): the faceless head's perfect shape must not outrank a
    measured head. On the parent it scored shape alone (1.0 here, 0.955 in the report) and won."""
    headshot = _png(tmp_path / "photo.png", rgb=(200, 40, 40))
    (tmp_path / "photo.landmarks.json").write_text(json.dumps({"points": _face_points()}))
    for asset in ("faceless_1", "measured_2"):
        _png(tmp_path / asset / "color.png")
    index = _index(tmp_path, [_row("faceless_1", 2), _row("measured_2", 2)])
    _front_views(tmp_path, "faceless_1", (10, 10, 10), _face_points())
    _front_views(tmp_path, "measured_2", (10, 10, 10), _face_points())
    embed = _likeness_embed(
        headshot, {"measured_2": [0.88, float(np.sqrt(1.0 - 0.88 ** 2))]}, {"faceless_1"}
    )

    choice = match.choose_base({"tone": 2}, headshot, index, embed=embed)

    assert choice["asset"] == "measured_2"  # 0.8 * 0.88 + 0.2 * 1.0 = 0.904, not a shape-only 1.0
    assert choice["likeness"] == pytest.approx(0.904, abs=1e-6)
    assert choice["likeness_measure"] == "render+shape"
    text = "\n".join(choice["reasons"])
    assert "no_face_detected" in text and "faceless_1" in text
    assert "1 of 2 candidates" in text and "measured likeness" in text

    record = match.render_likeness(
        tmp_path / "faceless_1", np.array([1.0, 0.0]), np.asarray(_face_points()), embed
    )
    assert record["likeness"] is None
    assert record["likeness_reason"] == "no_face_detected"
    assert record["likeness_measure"] is None
    # The shape term exists and was deliberately not used: it is a different scale, not a likeness.
    assert record["shape_score"] == pytest.approx(1.0, abs=1e-6)


def test_the_chosen_head_says_why_its_likeness_is_unknown(tmp_path):
    """A null with no reason is the silent failure this fix exists to stop."""
    headshot = _png(tmp_path / "photo.png")
    (tmp_path / "photo.landmarks.json").write_text(json.dumps({"points": _face_points()}))
    _png(tmp_path / "only_1" / "color.png")
    index = _index(tmp_path, [_row("only_1", 2)])
    _front_views(tmp_path, "only_1", (10, 10, 10), _face_points())
    embed = _likeness_embed(headshot, {}, {"only_1"})

    choice = match.choose_base({"tone": 2}, headshot, index, embed=embed)

    assert choice["asset"] == "only_1"
    assert choice["likeness"] is None
    assert choice["likeness_reason"] == "no_face_detected"
    assert choice["likeness_measure"] is None
    text = "\n".join(choice["reasons"])
    assert "likeness: unknown" in text and "no_face_detected" in text


def test_without_an_embedder_and_without_shape_the_likeness_is_unknown(tmp_path):
    """No embedder and no landmarks: nothing measured, and the reason names the capability gap."""
    headshot = _png(tmp_path / "photo.png")  # no photo.landmarks.json
    _png(tmp_path / "only_1" / "color.png")
    index = _index(tmp_path, [_row("only_1", 2)])
    _front_views(tmp_path, "only_1", (10, 10, 10), _face_points())

    choice = match.choose_base({"tone": 2}, headshot, index)

    assert choice["likeness"] is None
    assert choice["likeness_reason"] == "no_embedder"
    assert choice["likeness_measure"] is None


def test_without_photo_landmarks_the_render_cosine_is_used_alone_and_labelled(tmp_path):
    headshot = _png(tmp_path / "photo.png")  # no photo.landmarks.json
    for asset in ("alpha_1", "bravo_2"):
        _png(tmp_path / asset / "color.png")
    index = _index(tmp_path, [_row("alpha_1", 2), _row("bravo_2", 2)])
    _front_views(tmp_path, "alpha_1", (10, 10, 10), _face_points())
    _front_views(tmp_path, "bravo_2", (10, 10, 10), _face_points())
    embed = _likeness_embed(
        headshot, {"alpha_1": [0.2, float(np.sqrt(1.0 - 0.04))], "bravo_2": [0.7, float(np.sqrt(1.0 - 0.49))]},
        set(),
    )

    choice = match.choose_base({"tone": 2}, headshot, index, embed=embed)

    assert choice["asset"] == "bravo_2"
    assert choice["likeness_measure"] == "render_only"
    assert choice["likeness_reason"] == "no_shape"
    assert choice["likeness"] == pytest.approx(choice["render_cosine"], abs=1e-9)


def test_tone_still_outranks_likeness(tmp_path):
    headshot = _png(tmp_path / "photo.png", rgb=(200, 40, 40))
    for asset in ("alpha_1", "bravo_2"):
        _png(tmp_path / asset / "color.png")
    index = _index(tmp_path, [_row("alpha_1", 5), _row("bravo_2", 2)])
    _front_views(tmp_path, "alpha_1", (200, 40, 40), _face_points())   # a perfect likeness, wrong tone
    _front_views(tmp_path, "bravo_2", (40, 40, 200), _face_points())

    choice = match.choose_base({"tone": 2}, headshot, index, embed=_colour_embed)

    assert choice["asset"] == "bravo_2"


def test_shape_distance_ignores_translation_scale_and_rotation():
    points = np.asarray(_face_points())
    angle = 0.3
    rotation = np.array([[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]])
    moved = points @ rotation.T * 2.5 + 17
    assert match.shape_distance(points, moved) < 1e-9
    assert match.shape_distance(points, np.asarray(_face_points(stretch=2.0))) > 0.02


# --- F2 (M-2542) / D33 Q2(c) / D101: compatibility ranks ahead of likeness ---------------------------
#
# JR restated the decision in D101 in his own words — "D33 Q2(c) stands as written: compatibility
# ranks ahead of likeness" — and the withdrawn `0046e637` amendment is not to be re-applied. The
# likeness-first `_rank_key` of `199055b3` is the defect these tests pin. Likeness is still computed
# and recorded (D33's measurement intent); it only decides between heads whose compatibility agrees.


def test_rank_key_orders_tone_compatibility_likeness_identity_then_name():
    """The key itself: a better-compatible head sorts ahead of one that only renders better."""
    compatible = {
        "asset": "zulu_compat_9", "tone_score": 1.0, "compat": 1.0,
        "likeness": 0.05, "identity": 0.0,
    }
    lookalike = {
        "asset": "alpha_lookalike_1", "tone_score": 1.0, "compat": 0.53,
        "likeness": 0.95, "identity": 0.9,
    }

    assert match._rank_key(compatible) < match._rank_key(lookalike)


def test_base_compatibility_outranks_a_better_front_render_likeness(tmp_path):
    """M-2542 F2: the pair that ordered by likeness now orders by compatibility, name and identity
    both preferring the head that must lose."""
    headshot = _png(tmp_path / "photo.png", rgb=(200, 40, 40))
    _png(tmp_path / "alpha_lookalike_1" / "color.png", rgb=(200, 40, 40))   # identity also favours it
    _png(tmp_path / "zulu_compat_9" / "color.png", rgb=(40, 200, 40))
    index = _index(tmp_path, [
        _row("alpha_lookalike_1", 2, hair="H", facial_hair="N"),   # long hair: not the player's short
        _row("zulu_compat_9", 2, hair="B", facial_hair="N"),       # short hair: compatible
    ])
    _front_views(tmp_path, "alpha_lookalike_1", (200, 40, 40), _face_points())  # renders like the photo
    _front_views(tmp_path, "zulu_compat_9", (40, 40, 200), _face_points())      # and this does not

    choice = match.choose_base(
        {"tone": 2, "hair": "short", "facial_hair": "clean-shaven"}, headshot, index, embed=_colour_embed
    )

    assert choice["asset"] == "zulu_compat_9"   # likeness-first picked alpha_lookalike_1 (name and identity too)
    text = "\n".join(choice["reasons"])
    assert "base compatibility 1.00" in text
    assert "compatibility ahead of likeness" in text


def test_likeness_is_still_measured_when_compatibility_decides(tmp_path):
    """D33 asks for the term to be measurable later, so a head that loses on compatibility still has a
    recorded likeness — it just does not order the choice."""
    headshot = _png(tmp_path / "photo.png", rgb=(200, 40, 40))
    _png(tmp_path / "alpha_lookalike_1" / "color.png", rgb=(200, 40, 40))
    _front_views(tmp_path, "alpha_lookalike_1", (200, 40, 40), _face_points())

    record = match.render_likeness(
        tmp_path / "alpha_lookalike_1",
        np.asarray(_colour_embed(headshot)),
        np.asarray(_face_points()),
        _colour_embed,
    )

    assert record["likeness"] is not None and record["likeness"] > 0.99
    assert record["likeness_measure"] == "render+shape"
    assert record["render_cosine"] > 0.99


def test_likeness_breaks_a_compatibility_tie(tmp_path):
    """Inside one compatibility rank the likeness still decides, which is the tie-breaker D33 kept."""
    headshot = _png(tmp_path / "photo.png", rgb=(200, 40, 40))
    for asset in ("alpha_1", "bravo_2"):
        _png(tmp_path / asset / "color.png", rgb=(40, 40, 200))  # identity prefers neither
    index = _index(tmp_path, [
        _row("alpha_1", 2, hair="B", facial_hair="N"),
        _row("bravo_2", 2, hair="B", facial_hair="N"),
    ])
    _front_views(tmp_path, "alpha_1", (40, 40, 200), _face_points())   # unlike the photo
    _front_views(tmp_path, "bravo_2", (200, 40, 40), _face_points())   # like the photo

    choice = match.choose_base(
        {"tone": 2, "hair": "short", "facial_hair": "clean-shaven"}, headshot, index, embed=_colour_embed
    )

    assert choice["asset"] == "bravo_2"          # the name alone would have picked alpha_1
    assert choice["likeness"] > 0.99


def test_an_unmeasured_head_sorts_after_a_measured_one_at_equal_compatibility(tmp_path):
    """M-2542 F1 inside the compatibility rank: a perfect shape is still not a likeness, so the head
    that could not be measured never wins on shape alone, even against a poor measured likeness."""
    headshot = _png(tmp_path / "photo.png", rgb=(200, 40, 40))
    (tmp_path / "photo.landmarks.json").write_text(json.dumps({"points": _face_points()}))
    for asset in ("alpha_faceless_1", "bravo_measured_2"):
        _png(tmp_path / asset / "color.png", rgb=(200, 40, 40))
    index = _index(tmp_path, [
        _row("alpha_faceless_1", 2, hair="B", facial_hair="N"),
        _row("bravo_measured_2", 2, hair="B", facial_hair="N"),
    ])
    _front_views(tmp_path, "alpha_faceless_1", (10, 10, 10), _face_points())  # shape score 1.0, unmeasurable
    _front_views(tmp_path, "bravo_measured_2", (10, 10, 10), _face_points())
    embed = _likeness_embed(
        headshot, {"bravo_measured_2": [0.2, float(np.sqrt(1.0 - 0.04))]}, {"alpha_faceless_1"}
    )

    choice = match.choose_base(
        {"tone": 2, "hair": "short", "facial_hair": "clean-shaven"}, headshot, index, embed=embed
    )

    assert choice["asset"] == "bravo_measured_2"   # equal compatibility; the name would pick alpha
    text = "\n".join(choice["reasons"])
    assert "no_face_detected" in text and "alpha_faceless_1" in text

