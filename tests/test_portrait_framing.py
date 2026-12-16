"""Framing profile tests (PORTRAIT_PIPELINE_PLAN §2.6, U5).

Offline and synthetic: pure PIL/NumPy fixtures, no database, no PC, no network. Pins the
`madden_portrait` framing (PROVISIONAL 17% headroom, height-basis scale) against the legacy
5%/3% contain fit on a synthetic 700x508 wide cutout, the BC3 DDS pipeline, the install default,
and the review contact sheet.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from headshots.portrait_converter import framing
from headshots.portrait_converter.converter import frame_headshot, to_portrait
from headshots.portrait_converter.dds import decode_dds_header
from headshots.portrait_converter.framing import (
    FRAMING_PROFILES,
    contact_sheet,
    effective_framing,
    framing_profile,
)
from headshots.portraits import install, store

REPO_ROOT = Path(__file__).resolve().parents[1]
PACK = Path("data") / "headshots" / "dds" / "players" / "pack_2030"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"

# Synthetic wide 700x508 cutout: opaque box x=20..680 (660 wide), y=48..508 (460 tall).
# Legacy contain fit (5% headroom, 3% side) is width-limited: bbox (15, 177, 496, 512).
# madden_portrait (17% headroom, height fit, no side margin) is height-limited: bbox (0, 87, 512, 512).
WIDE_BOX = (20, 48, 680, 508)
LEGACY_WIDE_BBOX = (15, 177, 496, 512)


def wide_cutout() -> Image.Image:
    """Synthetic 700x508 RGBA cutout with an opaque wide subject box."""
    src = Image.new("RGBA", (700, 508), (0, 0, 0, 0))
    box = Image.new("RGBA", (WIDE_BOX[2] - WIDE_BOX[0], WIDE_BOX[3] - WIDE_BOX[1]), (180, 100, 50, 255))
    src.paste(box, (WIDE_BOX[0], WIDE_BOX[1]))
    return src


def narrow_cutout() -> Image.Image:
    """Synthetic 400x460 RGBA cutout with a narrower opaque subject box."""
    src = Image.new("RGBA", (400, 460), (0, 0, 0, 0))
    box = Image.new("RGBA", (300, 460), (60, 120, 200, 255))
    src.paste(box, (50, 0))
    return src


def alpha_bbox(image: Image.Image, threshold: int = 0) -> tuple[int, int, int, int]:
    """Opaque/non-transparent bounding box of an RGBA image's alpha channel."""
    alpha = image.getchannel("A")
    if threshold > 0:
        alpha = alpha.point(lambda value: 255 if value > threshold else 0)
    bbox = alpha.getbbox()
    assert bbox is not None
    return bbox


def png_bytes(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _quiet(*_args, **_kwargs):
    pass


def make_wide_portrait(root: Path, key: str = "pg1", *, season: int = 2030,
                       portrait_id: int | None = 6001) -> Path:
    folder = root / key
    folder.mkdir(parents=True, exist_ok=True)
    wide_cutout().save(folder / "portrait.png")
    store.save(key, store.new_manifest(
        name="Wide Guy", position="WR", class_season=season, pgid=101,
        qa={"eyeball": "ok", "note": ""}, approved=False, portrait_id=portrait_id,
    ))
    return folder


# --- profile registry -----------------------------------------------------------------------------
def test_madden_portrait_profile_is_marked_provisional_pending_wave0():
    profile = framing_profile("madden_portrait")
    assert profile["measured"] is False
    assert profile["provisional"] is True
    assert profile["headroom_ratio"] == pytest.approx(0.17)
    assert profile["bottom_padding_ratio"] == 0.0
    assert profile["side_margin_ratio"] == 0.0
    assert profile["scale_basis"] == "height"
    assert "PROVISIONAL" in profile["source"] and "Wave-0" in profile["source"]
    assert FRAMING_PROFILES["madden_portrait"]["measured"] is False

    legacy = framing_profile("legacy")
    assert legacy["measured"] is True and legacy["provisional"] is False
    assert framing_profile("default")["name"] == "legacy"
    assert framing_profile("none")["name"] == "legacy"
    with pytest.raises(ValueError, match="unknown framing profile"):
        framing_profile("does_not_exist")


def test_effective_framing_profile_values_and_explicit_overrides():
    assert effective_framing(None) == {
        "headroom_ratio": 0.05, "bottom_padding_ratio": 0.0,
        "side_margin_ratio": 0.03, "scale_basis": "contain",
    }
    madden = effective_framing("madden_portrait")
    assert madden["headroom_ratio"] == pytest.approx(0.17)
    assert madden["scale_basis"] == "height"
    # Every explicit keyword overrides, including a ratio equal to the legacy default (audit-cp NIT).
    assert effective_framing("madden_portrait", headroom_ratio=0.25)["headroom_ratio"] == 0.25
    assert effective_framing("madden_portrait", headroom_ratio=0.05)["headroom_ratio"] == 0.05
    assert effective_framing("madden_portrait", side_margin_ratio=0.03)["side_margin_ratio"] == 0.03
    assert effective_framing("madden_portrait", bottom_padding_ratio=0.0)["bottom_padding_ratio"] == 0.0


# --- framing geometry -----------------------------------------------------------------------------
def test_madden_portrait_frames_wide_cutout_at_vanilla_headroom_and_larger_scale():
    src = wide_cutout()
    framed = frame_headshot(src, width=512, height=512, frame_profile="madden_portrait")
    assert framed.size == (512, 512)
    assert framed.mode == "RGBA"

    bbox = alpha_bbox(framed)
    x0, y0, x1, y1 = bbox
    # ~17% headroom: canvas top at round(512 * 0.17) = 87, one pixel from the spike's y=88.
    assert abs(y0 - round(512 * 0.17)) <= 2
    assert abs(y0 - 88) <= 2
    assert y1 == 512
    # Centered horizontally; the wide shoulders/chest run off the sides (clipped at canvas edges).
    assert abs((x0 + x1) / 2.0 - 256) <= 2
    assert (x0, x1) == (0, 512)

    # Larger head scale than the legacy width-limited framing on the same cutout.
    legacy = frame_headshot(src, width=512, height=512)
    legacy_box = alpha_bbox(legacy)
    assert (y1 - y0) > (legacy_box[3] - legacy_box[1])
    assert y0 < legacy_box[1]
    assert (x1 - x0) >= (legacy_box[2] - legacy_box[0])

    # Alpha preserved: transparent background at the top corners, opaque subject in the middle.
    arr = np.array(framed)
    assert arr[0, 0, 3] == 0 and arr[0, 511, 3] == 0
    assert arr[300, 256, 3] == 255
    assert tuple(arr[300, 256, :3]) == (180, 100, 50)

    # A narrow subject stays centered with its wider-than-legacy height scale.
    narrow = narrow_cutout()
    narrow_framed = frame_headshot(narrow, width=512, height=512, frame_profile="madden_portrait")
    nx0, ny0, nx1, ny1 = alpha_bbox(narrow_framed)
    assert abs(ny0 - round(512 * 0.17)) <= 2
    assert abs((nx0 + nx1) / 2.0 - 256) <= 2
    assert nx0 > 0 and nx1 < 512


def test_legacy_profile_is_default_and_byte_identical():
    src = wide_cutout()
    default = frame_headshot(src, width=512, height=512)
    explicit_none = frame_headshot(src, width=512, height=512, frame_profile=None)
    named_legacy = frame_headshot(src, width=512, height=512, frame_profile="legacy")
    default_alias = frame_headshot(src, width=512, height=512, frame_profile="default")
    none_alias = frame_headshot(src, width=512, height=512, frame_profile="none")

    for image in (explicit_none, named_legacy, default_alias, none_alias):
        assert image.tobytes() == default.tobytes()
    assert alpha_bbox(default) == LEGACY_WIDE_BBOX


def r1_wide_cutout() -> Image.Image:
    """The audit repro r1 input: a wide transparent cutout with an ellipse head and shoulders."""
    from PIL import ImageDraw

    image = Image.new("RGBA", (700, 508), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.ellipse((260, 20, 440, 230), fill=(150, 110, 80, 255))
    draw.rectangle((60, 230, 640, 508), fill=(30, 60, 150, 255))
    return image


def r1_opaque() -> Image.Image:
    return Image.new("RGB", (64, 82), (120, 90, 60))


# Pre-U5 golden sha256 values from audit-cp repro r1 (legacy converter = default to_portrait).
PRE_U5_WIDE_SHA256 = "c92b11be88486f6d981f150a4a2c25cc9ac5c38ae9fd0298dfd8bb9cc4ff5808"
PRE_U5_OPAQUE_SHA256 = "fded81f93bb3f0b87bc0bcd6ce6a6360ccd996e18a7b7aee513bb42b6ef9927b"


def test_legacy_output_matches_the_pre_u5_golden_sha256():
    wide = to_portrait(png_bytes(r1_wide_cutout()), width=512, height=512, fmt="DDS_BC3")
    opaque = to_portrait(png_bytes(r1_opaque()), width=512, height=512, fmt="DDS_BC3")
    assert hashlib.sha256(wide).hexdigest() == PRE_U5_WIDE_SHA256
    assert hashlib.sha256(opaque).hexdigest() == PRE_U5_OPAQUE_SHA256
    assert to_portrait(png_bytes(r1_wide_cutout()), width=512, height=512, fmt="DDS_BC3",
                       frame_profile="legacy") == wide


def test_install_range_default_matches_the_pre_u5_golden_until_measured(tmp_path, monkeypatch):
    assert framing.DEFAULT_FRAME_PROFILE == install.DEFAULT_FRAME_PROFILE
    if not framing_profile("madden_portrait")["measured"]:
        assert framing.DEFAULT_FRAME_PROFILE == "legacy"
    portrait_root = tmp_path / "portraits"
    monkeypatch.setenv("MU_PORTRAIT_DIR", str(portrait_root))
    folder = portrait_root / "pg1"
    folder.mkdir(parents=True, exist_ok=True)
    r1_wide_cutout().save(folder / "portrait.png")
    store.save("pg1", store.new_manifest(
        name="Wide", position="WR", class_season=2030, pgid=None,
        qa={"eyeball": "ok", "note": ""}, approved=False, portrait_id=None,
    ))
    dds_root = tmp_path / "dds"
    report = install.install(2030, id_range=(6000, 6010), dds_root=dds_root, log_fn=_quiet)
    assert report["installed"] == 1
    data = (dds_root / PACK / "6000.dds").read_bytes()
    assert hashlib.sha256(data).hexdigest() == PRE_U5_WIDE_SHA256


def test_madden_portrait_does_not_shrink_an_opaque_896x1152_frame():
    opaque = Image.new("RGBA", (896, 1152), (90, 120, 160, 255))
    legacy = frame_headshot(opaque, width=512, height=512, frame_profile="legacy")
    madden = frame_headshot(opaque, width=512, height=512, frame_profile="madden_portrait")
    lx0, ly0, lx1, ly1 = alpha_bbox(legacy)
    mx0, my0, mx1, my1 = alpha_bbox(madden)
    assert (mx1 - mx0) >= (lx1 - lx0)
    assert (my1 - my0) >= (ly1 - ly0)
    assert madden.tobytes() == legacy.tobytes()


def test_unknown_profile_raises_and_mapping_override_is_accepted():
    src = wide_cutout()
    with pytest.raises(ValueError, match="unknown framing profile"):
        frame_headshot(src, frame_profile="bogus")
    with pytest.raises(ValueError, match="unknown framing profile"):
        to_portrait(png_bytes(wide_cutout()), frame_profile="bogus")

    override = frame_headshot(src, frame_profile={
        "headroom_ratio": 0.25, "bottom_padding_ratio": 0.0,
        "side_margin_ratio": 0.0, "scale_basis": "height",
    })
    bbox = alpha_bbox(override)
    assert abs(bbox[1] - round(512 * 0.25)) <= 1
    assert bbox[3] == 512

    named_override = frame_headshot(src, frame_profile={"name": "madden_portrait", "headroom_ratio": 0.10})
    assert abs(alpha_bbox(named_override)[1] - round(512 * 0.10)) <= 2

    with pytest.raises(ValueError, match="unknown key"):
        frame_headshot(src, frame_profile={"nope": 1})
    with pytest.raises(ValueError, match="scale_basis"):
        frame_headshot(src, frame_profile={"scale_basis": "diagonal"})


# --- DDS output -----------------------------------------------------------------------------------
def test_to_portrait_dds_bc3_with_madden_portrait_framing():
    data = png_bytes(wide_cutout())
    dds = to_portrait(data, width=512, height=512, fmt="DDS_BC3", frame_profile="madden_portrait")
    assert dds.startswith(b"DDS ")
    assert len(dds) == 128 + 512 * 512

    header = decode_dds_header(dds)
    assert (header["width"], header["height"]) == (512, 512)
    assert header["format"] == "BC3" and header["fourcc"] == "DXT5"

    decoded = Image.open(io.BytesIO(dds))
    assert decoded.size == (512, 512)
    assert decoded.mode == "RGBA"
    bbox = alpha_bbox(decoded, threshold=128)
    assert abs(bbox[1] - round(512 * 0.17)) <= 2
    assert bbox[3] == 512
    arr = np.array(decoded)
    assert arr[0, 0, 3] == 0
    assert arr[300, 256, 3] >= 250


# --- install default ------------------------------------------------------------------------------
def test_install_defaults_to_legacy_and_madden_portrait_is_explicit(tmp_path, monkeypatch):
    portrait_root = tmp_path / "portraits"
    monkeypatch.setenv("MU_PORTRAIT_DIR", str(portrait_root))
    make_wide_portrait(portrait_root, "pg1", portrait_id=6001)

    dds_root = tmp_path / "dds_default"
    report = install.install(2030, dds_root=dds_root, log_fn=_quiet)
    assert report["installed"] == 1
    dds_path = dds_root / PACK / "6001.dds"
    assert dds_path.is_file()
    header = decode_dds_header(dds_path.read_bytes())
    assert (header["width"], header["height"], header["format"]) == (512, 512, "BC3")

    decoded = Image.open(io.BytesIO(dds_path.read_bytes()))
    default_bbox = alpha_bbox(decoded, threshold=128)
    assert abs(default_bbox[1] - LEGACY_WIDE_BBOX[1]) <= 1
    assert default_bbox[3] == 512

    # Idempotent: a second default run installs nothing new and leaves DDS/CSV byte-identical.
    csv_path = dds_root / PACK / install.MANIFEST_NAME
    csv_before = csv_path.read_bytes()
    dds_before = dds_path.read_bytes()
    again = install.install(2030, dds_root=dds_root, log_fn=_quiet)
    assert again["installed"] == 0
    assert again["allocated"] == []
    assert csv_path.read_bytes() == csv_before
    assert dds_path.read_bytes() == dds_before

    # legacy/"none" match the default bytes; madden_portrait must be requested explicitly.
    legacy_root = tmp_path / "dds_legacy"
    legacy_report = install.install(2030, dds_root=legacy_root, frame_profile="legacy", log_fn=_quiet)
    assert legacy_report["installed"] == 1
    legacy_path = legacy_root / PACK / "6001.dds"
    assert legacy_path.read_bytes() == dds_path.read_bytes()

    none_root = tmp_path / "dds_none"
    none_report = install.install(2030, dds_root=none_root, frame_profile="none", log_fn=_quiet)
    assert none_report["installed"] == 1
    assert (none_root / PACK / "6001.dds").read_bytes() == legacy_path.read_bytes()

    madden_root = tmp_path / "dds_madden"
    madden_report = install.install(2030, dds_root=madden_root, frame_profile="madden_portrait",
                                    log_fn=_quiet)
    assert madden_report["installed"] == 1
    madden_path = madden_root / PACK / "6001.dds"
    assert madden_path.read_bytes() != dds_path.read_bytes()
    madden_bbox = alpha_bbox(Image.open(io.BytesIO(madden_path.read_bytes())), threshold=128)
    assert abs(madden_bbox[1] - round(512 * 0.17)) <= 2
    assert madden_bbox[3] == 512


def test_slots_install_forwards_frame_profile(tmp_path, monkeypatch):
    portrait_root = tmp_path / "portraits"
    monkeypatch.setenv("MU_PORTRAIT_DIR", str(portrait_root))
    make_wide_portrait(portrait_root, "pg1", portrait_id=6001)
    slots = tmp_path / "slots.json"
    slots.write_text(json.dumps({"rows": [{"portrait_id": 6001, "player_key": "pg1"}]}),
                     encoding="utf-8")
    library = tmp_path / "library.json"
    library.write_text(json.dumps({
        "assets": {"6001": "content/ui/ImageAssetLibraries/global/Portraits/PlayerPortraits/"
                           "assets/plpo_AlphaOne"},
        "blocked_ids": [],
    }), encoding="utf-8")
    snapshot = tmp_path / "snapshot.json"
    snapshot.write_text(json.dumps({"players": [], "coaches": [],
                                    "meta": {"reader_version": 9}}), encoding="utf-8")

    dds_root = tmp_path / "dds_slots"
    report = install.install(2030, slots=slots, library=library, snapshot=snapshot,
                             frame_profile="madden_portrait", dds_root=dds_root, log_fn=_quiet)
    assert report["installed"] == 1
    dds_path = dds_root / PACK / "6001.dds"
    assert dds_path.is_file()
    bbox = alpha_bbox(Image.open(io.BytesIO(dds_path.read_bytes())), threshold=128)
    assert abs(bbox[1] - round(512 * 0.17)) <= 2

    legacy_root = tmp_path / "dds_slots_legacy"
    legacy = install.install(2030, slots=slots, library=library, snapshot=snapshot,
                             frame_profile="legacy", dds_root=legacy_root, log_fn=_quiet)
    assert legacy["installed"] == 1
    legacy_bbox = alpha_bbox(Image.open(io.BytesIO((legacy_root / PACK / "6001.dds").read_bytes())),
                             threshold=128)
    assert abs(legacy_bbox[1] - LEGACY_WIDE_BBOX[1]) <= 1


def test_install_refuses_unknown_frame_profile_before_writing(tmp_path, monkeypatch):
    portrait_root = tmp_path / "portraits"
    monkeypatch.setenv("MU_PORTRAIT_DIR", str(portrait_root))
    make_wide_portrait(portrait_root, "pg1", portrait_id=6001)
    manifest_before = (portrait_root / "pg1" / store.MANIFEST_NAME).read_bytes()
    dds_root = tmp_path / "dds_bad"

    with pytest.raises(ValueError, match="unknown framing profile"):
        install.install(2030, dds_root=dds_root, frame_profile="not_a_profile", log_fn=_quiet)

    assert not (dds_root / PACK).exists()
    assert (portrait_root / "pg1" / store.MANIFEST_NAME).read_bytes() == manifest_before


def test_cli_frame_profile_help_default_and_refusal():
    help_result = subprocess.run(
        [sys.executable, "-m", "headshots.portraits.install", "--help"],
        cwd=REPO_ROOT, capture_output=True, text=True,
    )
    assert help_result.returncode == 0, help_result.stderr
    assert "--frame-profile" in help_result.stdout
    assert "madden_portrait" in help_result.stdout
    assert "PROVISIONAL" in help_result.stdout
    assert "legacy" in help_result.stdout
    assert install._parser().parse_args(["--class-season", "2030"]).frame_profile == "legacy"


def test_cli_unknown_frame_profile_exits_two_without_writing(tmp_path, monkeypatch):
    portrait_root = tmp_path / "portraits"
    monkeypatch.setenv("MU_PORTRAIT_DIR", str(portrait_root))
    make_wide_portrait(portrait_root, "pg1", portrait_id=6001)
    dds_root = tmp_path / "dds_cli_bad"
    environment = dict(os.environ, MU_PORTRAIT_DIR=str(portrait_root))

    result = subprocess.run(
        [sys.executable, "-m", "headshots.portraits.install", "--class-season", "2030",
         "--frame-profile", "bogus", "--dds-root", str(dds_root)],
        cwd=REPO_ROOT, capture_output=True, text=True, env=environment,
    )
    assert result.returncode == 2
    assert "unknown framing profile" in result.stderr
    assert not (dds_root / PACK).exists()


# --- contact sheet --------------------------------------------------------------------------------
def test_contact_sheet_writes_png_with_side_by_side_panels(tmp_path):
    src = wide_cutout()
    out = tmp_path / "review" / "framing_contact_sheet.png"
    written = contact_sheet([src, narrow_cutout()], out, panel_size=64)
    assert written == out and out.is_file()
    assert out.read_bytes()[:8] == PNG_MAGIC
    sheet = Image.open(out)
    assert sheet.format == "PNG"
    # legacy + madden_portrait + vanilla placeholder column, side by side.
    assert sheet.width >= 3 * 64

    no_placeholder = tmp_path / "two_panels.png"
    contact_sheet(src, no_placeholder, panel_size=64, include_vanilla_placeholder=False)
    assert no_placeholder.is_file()
    two = Image.open(no_placeholder)
    assert two.width >= 2 * 64
    assert two.width < sheet.width


def test_contact_sheet_cli_writes_png(tmp_path, capsys):
    source = tmp_path / "cutout.png"
    wide_cutout().save(source)
    out = tmp_path / "sheet.png"
    assert framing.main([
        "contact-sheet", "--out", str(out), "--source", str(source), "--panel-size", "48",
    ]) == 0
    assert out.is_file() and out.read_bytes()[:8] == PNG_MAGIC
    assert str(out) in capsys.readouterr().out
    assert framing.main(["contact-sheet", "--out", str(tmp_path / "none.png")]) == 2

    # `python -m headshots.portrait_converter.framing` runs as a module too.
    module_out = tmp_path / "module_sheet.png"
    result = subprocess.run(
        [sys.executable, "-m", "headshots.portrait_converter.framing", "contact-sheet",
         "--out", str(module_out), "--source", str(source), "--panel-size", "48"],
        cwd=REPO_ROOT, capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr
    assert module_out.is_file() and module_out.read_bytes()[:8] == PNG_MAGIC
