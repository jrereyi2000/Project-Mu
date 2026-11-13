"""Frame fingerprints: the cheap "has the screen changed?" test, and why it is not OCR.

A steering loop spends most of its looks on one question — is this the same picture as a moment
ago? — to know whether a play ended, a menu opened or a cut-scene is still running. OCR answers it
in about a second a frame and sometimes returns nothing at all (two empty OCR frames stopped
`watch-game --to halftime` on 2026-11-13); a 64-bit average hash answers it in a resize.

These tests fail on the parent: `tools/madden_pilot/framediff` does not exist there.
"""
from __future__ import annotations

import pytest
from PIL import Image, ImageDraw

from tools.madden_pilot import framediff


def still(colour=(30, 30, 30), size=(320, 180)) -> Image.Image:
    return Image.new("RGB", size, colour)


def with_bar(box, colour=(240, 240, 240), size=(320, 180)) -> Image.Image:
    image = still((30, 30, 30), size)
    ImageDraw.Draw(image).rectangle(box, fill=colour)
    return image


def test_one_picture_hashes_the_same_every_time():
    a = framediff.average_hash(still())
    b = framediff.average_hash(still())
    assert a == b
    assert len(a) == 16                                   # 8x8 bits as hex
    assert framediff.distance(a, b) == 0


def test_a_flat_frame_and_a_split_frame_differ_a_lot():
    flat = framediff.average_hash(still())
    split = framediff.average_hash(with_bar((0, 0, 160, 180)))     # left half bright
    assert framediff.distance(flat, split) >= framediff.CHANGED_THRESHOLD + 1
    assert framediff.changed(flat, split) is True


def test_a_small_change_is_not_a_new_screen():
    """The threshold exists so a ticking clock or compression noise does not read as a new screen."""
    before = with_bar((10, 10, 40, 20))
    after = with_bar((11, 10, 41, 20))                     # a couple of pixels wider
    a, b = framediff.average_hash(before), framediff.average_hash(after)
    assert framediff.distance(a, b) <= framediff.CHANGED_THRESHOLD
    assert framediff.changed(a, b) is False


def test_stable_needs_two_looks():
    h = framediff.average_hash(still())
    assert framediff.stable([h, h, h]) is True
    assert framediff.stable([h]) is True                   # one picture is trivially still
    assert framediff.stable([h, framediff.average_hash(with_bar((0, 0, 160, 180)))]) is False
    assert framediff.stable([h, None, h]) is True          # a missing hash is not a change


def test_distance_refuses_an_empty_hash():
    with pytest.raises(ValueError):
        framediff.distance("", "0f0f")
    with pytest.raises(ValueError):
        framediff.distance("0f0f", "")


def test_change_threshold_is_configurable():
    a = framediff.average_hash(still())
    b = framediff.average_hash(with_bar((0, 0, 160, 180)))
    assert framediff.changed(a, b, threshold=64) is False
    assert framediff.changed(a, b, threshold=0) is True
