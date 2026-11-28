"""The `check` crop box: the head crop and the frames that must never be scored (plan §2.7).

`check` scores an in-game capture against a player's headshot, and the capture is the **whole**
1080p `APPEARANCE -> HEAD` screen (board M-1892: a portrait-plus-torso render compared with a face
crop). `headshots.facescan.ingame.head_crop` finds the head in that page and crops to it before
anything is scored, and refuses any frame that is not a head render — a menu, a list, a modal, an
unreadable file — so `check` writes `OWED` with the reason instead of a cosine.

Fixtures: `tests/fixtures/facescan_appearance_head.png` is a 480x270 downscale of the route's one
real head frame (`data/facescan/cohorts/buf_12/in_game/_route/08_appearance_head_coker.png`,
1920x1080, tier-t-capture 2026-11-17), and `tests/fixtures/facescan_menu_not_a_head.png` is a
three-pixel-tile synthetic menu that carries the same chrome and no character. No network, no
database, no PC, no model.
"""

from __future__ import annotations

import csv
import json
import struct
import zlib
from pathlib import Path

import pytest
from PIL import Image

from headshots.facescan import ingame
from tools import facescan_build as build_cli

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
HEAD_FRAME = FIXTURES / "facescan_appearance_head.png"
MENU_FRAME = FIXTURES / "facescan_menu_not_a_head.png"

#: The fixture is a quarter-scale 1080p frame; its documented crop (1200x the 1920x1080 box).
HEAD_FRAME_SIZE = (480, 270)
HEAD_FRAME_BOX = (271, 34, 341, 139)
HEAD_FRAME_BLOB = (279, 66, 54, 56)


def _png(path: Path, width: int = 32, height: int = 32, rgb=(180, 120, 90)) -> Path:
    raw = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )
    return path


def _cohort(tmp_path: Path, players: list[dict]) -> Path:
    path = tmp_path / "cohort.json"
    path.write_text(json.dumps({"save": "CAREER-TUNE-CROP", "players": players}), encoding="utf-8")
    return path


def _player(player_id: int, name: str, headshot: Path) -> dict:
    return {"player_id": player_id, "name": name, "headshot": str(headshot),
            "base_asset": "gen_2_N_N_001"}


# --- the crop itself ------------------------------------------------------------------------------

def test_the_real_head_frame_crops_to_its_documented_box(tmp_path):
    """The route's real `APPEARANCE -> HEAD` frame crops to the head, deterministically."""
    out = tmp_path / "crop.png"
    crop = ingame.head_crop(HEAD_FRAME, out_png=out)

    assert crop.ok and crop.reason == ""
    assert crop.frame_size == HEAD_FRAME_SIZE
    assert crop.box == HEAD_FRAME_BOX, "the documented box for the 480x270 fixture"
    assert crop.box_csv == "271,34,341,139"
    assert crop.blob == HEAD_FRAME_BLOB
    # The page's chrome is what identifies the screen: the selected HEAD tile is near-white, the
    # PHYSIQUE row under it dark, the APPEARANCE tab highlighted.
    assert crop.chrome["head_tile"] > 200 and crop.chrome["physique_tile"] < 60
    assert crop.chrome["appearance_tab"] > 120
    # The crop is the head box, not the screen: 70x105 inside 480x270.
    with Image.open(out) as written:
        assert written.size == (70, 105)
    with Image.open(HEAD_FRAME) as frame:
        assert frame.size == HEAD_FRAME_SIZE


def test_the_head_box_is_the_head_not_the_torso():
    """The box holds the face and the hair and stops at the jaw — a torso crop would be wider."""
    crop = ingame.head_crop(HEAD_FRAME)
    x0, y0, x1, y1 = crop.box
    assert y1 - y0 > x1 - x0, "a head is taller than it is wide (the torso would not be)"
    assert y1 - y0 == 105 and x1 - x0 == 70
    # The face blob sits inside the box, with the hair above it and the chin below.
    bx, by, bw, bh = crop.blob
    assert y0 < by < by + bh < y1
    assert x0 < bx and bx + bw < x1


def test_a_menu_frame_that_carries_the_chrome_but_no_head_is_refused(tmp_path):
    """The chrome alone is not evidence: the same three tiles with no character in the panel."""
    out = tmp_path / "crop.png"
    crop = ingame.head_crop(MENU_FRAME, out_png=out)

    assert not crop.ok and crop.box is None
    assert "no lit head in the render panel" in crop.reason
    assert crop.box_csv == ""
    assert not out.exists(), "a refused frame writes no crop"


def test_a_head_frame_whose_selected_tile_is_not_head_is_refused(tmp_path):
    """Paint out the selected HEAD tile and the page is no longer claimed: no crop, no score."""
    from PIL import ImageDraw  # noqa: PLC0415 - only this test paints

    with Image.open(HEAD_FRAME) as frame:
        dimmed = frame.convert("RGB")
    draw = ImageDraw.Draw(dimmed)
    width, height = dimmed.size
    draw.rectangle((0, int(0.09 * height), int(0.30 * width), int(0.24 * height)), fill=(30, 30, 34))
    altered = tmp_path / "not_head_tile.png"
    dimmed.save(altered)

    crop = ingame.head_crop(altered)
    assert not crop.ok and crop.box is None
    assert "not an APPEARANCE -> HEAD frame" in crop.reason
    assert "HEAD tile" in crop.reason


def test_a_missing_or_unreadable_frame_is_refused_with_its_reason(tmp_path):
    missing = ingame.head_crop(tmp_path / "nothing_here.png")
    assert not missing.ok and "no frame at" in missing.reason

    broken = tmp_path / "broken.png"
    broken.write_bytes(b"not a png")
    unreadable = ingame.head_crop(broken)
    assert not unreadable.ok and "unreadable frame" in unreadable.reason

    # A 4:3 or square picture is not a game capture, whatever it holds.
    square = _png(tmp_path / "square.png", 320, 320)
    wrong_shape = ingame.head_crop(square)
    assert not wrong_shape.ok and "not a 16:9 game capture" in wrong_shape.reason


# --- through `check` ------------------------------------------------------------------------------

def test_check_scores_the_head_crop_and_says_what_it_compared(tmp_path):
    headshot = _png(tmp_path / "heads" / "101.png")
    in_game = tmp_path / "in_game"
    in_game.mkdir()
    with Image.open(HEAD_FRAME) as frame:
        frame.convert("RGB").save(in_game / "101.png")

    cohort_path = _cohort(tmp_path, [_player(101, "Keith Abney", headshot)])
    seen: list[tuple[Path, Path]] = []

    def scorer(hs: Path, shot: Path) -> float:
        seen.append((hs, shot))
        return 0.71

    qa_csv = tmp_path / "out" / "qa.csv"
    summary = build_cli.check_cohort(
        cohort_path, in_game=in_game, out=qa_csv,
        manifest_path=tmp_path / "manifest.json", scorer=scorer,
    )

    assert len(seen) == 1 and seen[0][0] == headshot
    scored_image = seen[0][1]
    assert scored_image.parent == qa_csv.parent / "crops", "the scorer reads the crop, not the screen"
    with Image.open(scored_image) as crop:
        assert crop.size == (70, 105), "the head crop, not the 480x270 frame"

    row = next(csv.DictReader(qa_csv.open(encoding="utf-8")))
    assert row["status"] == "OK" and row["cosine"] == "0.7100"
    assert row["crop_box"] == "271,34,341,139"
    assert row["score_kind"] == ingame.SCORE_HEAD_TO_HEADSHOT == "head_to_headshot"
    assert row["screenshot"].endswith("101.png")
    assert summary["players"][0]["crop_box"] == "271,34,341,139"


def test_check_refuses_a_menu_frame_and_never_scores_it(tmp_path):
    headshot = _png(tmp_path / "heads" / "101.png")
    in_game = tmp_path / "in_game"
    in_game.mkdir()
    with Image.open(MENU_FRAME) as frame:
        frame.convert("RGB").save(in_game / "101.png")

    cohort_path = _cohort(tmp_path, [_player(101, "Keith Abney", headshot)])
    calls: list[tuple[Path, Path]] = []
    qa_csv = tmp_path / "qa.csv"
    summary = build_cli.check_cohort(
        cohort_path, in_game=in_game, out=qa_csv,
        manifest_path=tmp_path / "manifest.json",
        scorer=lambda hs, shot: calls.append((hs, shot)) or 0.99,
    )

    assert calls == [], "a frame that is not a head render is never scored"
    row = next(csv.DictReader(qa_csv.open(encoding="utf-8")))
    assert row["status"] == "OWED" and row["failed"] == "no"
    assert row["cosine"] == "" and row["crop_box"] == ""
    assert row["score_kind"] == ingame.SCORE_NONE == "no_score"
    assert "no head crop" in row["note"] and "no lit head" in row["note"]
    assert summary["owed"] == ["Keith Abney"] and summary["no_score"] == ["Keith Abney"]
    assert not (qa_csv.parent / "crops").exists(), "a refused frame writes no crop"


def test_check_records_a_supplied_cosine_as_qa_csv_and_a_missing_frame_as_owed(tmp_path):
    headshot = _png(tmp_path / "heads" / "101.png")
    in_game = tmp_path / "in_game"
    in_game.mkdir()
    with Image.open(HEAD_FRAME) as frame:
        frame.convert("RGB").save(in_game / "101.png")
    (in_game / "qa.csv").write_text("player_id,cosine\n101,0.58\n", encoding="utf-8")

    cohort_path = _cohort(tmp_path, [_player(101, "Keith Abney", headshot)])
    qa_csv = tmp_path / "qa.csv"
    build_cli.check_cohort(
        cohort_path, in_game=in_game, out=qa_csv,
        manifest_path=tmp_path / "manifest.json",
        scorer=lambda hs, shot: pytest.fail("a supplied cosine takes precedence"),
    )
    row = next(csv.DictReader(qa_csv.open(encoding="utf-8")))
    assert row["status"] == "OK" and row["cosine"] == "0.5800"
    assert row["score_kind"] == ingame.SCORE_QA_CSV == "qa_csv"
    assert row["crop_box"] == ""

    # No in-game directory at all: every player is owed a screenshot, and nothing claims a score.
    summary = build_cli.check_cohort(
        cohort_path, out=tmp_path / "no_in_game" / "qa.csv",
        manifest_path=tmp_path / "manifest.json",
    )
    row = next(csv.DictReader((tmp_path / "no_in_game" / "qa.csv").open(encoding="utf-8")))
    assert row["status"] == "OWED" and row["screenshot"] == ""
    assert row["score_kind"] == "no_score" and row["crop_box"] == ""
    assert summary["owed"] == ["Keith Abney"]


def test_an_old_qa_csv_without_the_crop_columns_still_reads(tmp_path):
    """An old row is a supplied cosine: the crop columns are new, so old files stay readable."""
    headshot = _png(tmp_path / "heads" / "101.png")
    in_game = tmp_path / "in_game"
    in_game.mkdir()
    with Image.open(HEAD_FRAME) as frame:
        frame.convert("RGB").save(in_game / "101.png")
    (in_game / "qa.csv").write_text(
        "player_id,name,screenshot,cosine,status,failed,note\n"
        "101,Keith Abney,in_game/101.png,0.44,OK,no,cosine 0.440\n", encoding="utf-8"
    )

    cohort_path = _cohort(tmp_path, [_player(101, "Keith Abney", headshot)])
    qa_csv = tmp_path / "qa.csv"
    build_cli.check_cohort(cohort_path, in_game=in_game, out=qa_csv,
                           manifest_path=tmp_path / "manifest.json")
    row = next(csv.DictReader(qa_csv.open(encoding="utf-8")))
    assert row["status"] == "OK" and row["cosine"] == "0.4400"
    assert row["score_kind"] == "qa_csv"


# --- a head with its neck (PC-1, 2026-11-28) ------------------------------------------------------

def _page_with_block(tmp_path: Path, name: str, box, *, rgb=(200, 160, 140)) -> Path:
    """A 16:9 page carrying the page's chrome and one lit block where `box` says (fractions)."""
    from PIL import ImageDraw  # noqa: PLC0415 - only these tests paint

    width, height = 480, 270
    image = Image.new("RGB", (width, height), (18, 18, 22))
    draw = ImageDraw.Draw(image)
    head = ingame.HEAD_TILE
    draw.rectangle((int(head[0] * width), int(head[1] * height),
                    int(head[2] * width), int(head[3] * height)), fill=(225, 225, 228))
    physique = ingame.PHYSIQUE_TILE
    draw.rectangle((int(physique[0] * width), int(physique[1] * height),
                    int(physique[2] * width), int(physique[3] * height)), fill=(36, 36, 40))
    tab = ingame.APPEARANCE_TAB
    draw.rectangle((int(tab[0] * width), int(tab[1] * height),
                    int(tab[2] * width), int(tab[3] * height)), fill=(230, 230, 232))
    draw.rectangle((int(box[0] * width), int(box[1] * height),
                    int(box[2] * width), int(box[3] * height)), fill=rgb)
    path = tmp_path / name
    image.save(path)
    return path


def test_a_head_that_carries_its_neck_is_still_a_head(tmp_path):
    """The neck can put a real head blob a little past the torso line, and that is not a torso.

    PC-1's first live `APPEARANCE -> HEAD` frame (2026-11-28) had a head-plus-neck blob whose
    bottom was two pixels past `BLOB_BOTTOM_MAX_SHARE`; it was refused while every torso region
    was far below. The allowance needs the blob's top in the upper part of the frame and a
    head-scale height, which a torso cannot have.
    """
    frame = _page_with_block(tmp_path, "head_with_neck.png", (0.44, 0.25, 0.56, 0.65))
    crop = ingame.head_crop(frame)

    assert crop.ok, crop.reason
    bx, by, bw, bh = crop.blob
    assert by + bh > ingame.BLOB_BOTTOM_MAX_SHARE * crop.frame_size[1], "the blob crosses the line"
    assert crop.box[3] > crop.box[1], "the box is the head, not a collapsed strip"


def test_a_torso_that_crosses_the_line_is_still_refused(tmp_path):
    """A bright block whose top is at the shoulders is a torso, however head-wide it is."""
    frame = _page_with_block(tmp_path, "torso.png", (0.44, 0.50, 0.56, 0.95))
    crop = ingame.head_crop(frame)

    assert not crop.ok and crop.box is None
    assert "no lit head in the render panel" in crop.reason


def test_a_high_topped_tall_blob_that_overshoots_the_torso_line_is_refused(tmp_path):
    """Commit audit 121032: a blob starting above 0.45*H and <=0.45*H tall cannot stretch to 0.72*H."""
    frame = _page_with_block(tmp_path, "tall_blob.png", (0.44, 0.30, 0.58, 0.72))
    crop = ingame.head_crop(frame)

    assert not crop.ok and crop.box is None
    assert "no lit head in the render panel" in crop.reason


def test_a_wide_shoulder_blob_starting_above_neck_top_is_refused(tmp_path):
    """Commit audit 121032: a wide merged head+shoulder blob starting at 0.44*H is refused."""
    frame = _page_with_block(tmp_path, "wide_shoulder.png", (0.39, 0.44, 0.61, 0.74))
    crop = ingame.head_crop(frame)

    assert not crop.ok and crop.box is None
    assert "no lit head in the render panel" in crop.reason
