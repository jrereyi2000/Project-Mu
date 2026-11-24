"""Calibration control (`headshots/facescan/calibrate.py`): genuine vs impostor on injected embeddings."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from headshots.facescan import calibrate


def _rows(tmp_path: Path, names, *, missing_face=()):
    rows, vectors = [], {}
    rng = np.random.default_rng(3)
    for name in names:
        identity = rng.normal(size=16)
        for kind, noise in (("render", 0.6), ("photo", 0.0)):
            path = tmp_path / f"{name}_{kind}.png"
            path.write_bytes(b"x")
            vec = identity + noise * rng.normal(size=16)
            vectors[path] = np.zeros(16) if (name in missing_face and kind == "render") else vec
        rows.append({"asset": name, "render": tmp_path / f"{name}_render.png", "photo": tmp_path / f"{name}_photo.png"})
    return rows, lambda path: vectors[Path(path)]


def test_genuine_pairs_outrank_impostors_and_the_file_is_written(tmp_path):
    rows, embed = _rows(tmp_path, ["a_1", "b_2", "c_3", "d_4"])
    out = tmp_path / "cal.json"
    result = calibrate.calibrate(rows, embed, out, floor=0.35)
    assert out.is_file()
    assert result["genuine"]["n"] == 4 and result["impostor"]["n"] == 12
    assert result["rank1"] == 4
    assert result["genuine"]["mean"] > result["impostor"]["mean"]
    assert all(row["rank"] == 1 for row in result["per_head"])


def test_a_head_with_no_face_is_kept_with_its_error_and_left_out(tmp_path):
    rows, embed = _rows(tmp_path, ["a_1", "b_2", "c_3"], missing_face={"b_2"})
    result = calibrate.calibrate(rows, embed)
    bad = next(row for row in result["per_head"] if row["asset"] == "b_2")
    assert bad["error"] == "no face in the render" and "genuine" not in bad
    assert result["genuine"]["n"] == 2 and result["impostor"]["n"] == 2


def test_fewer_than_two_heads_cannot_calibrate(tmp_path):
    rows, embed = _rows(tmp_path, ["a_1"])
    with pytest.raises(calibrate.CalibrationError):
        calibrate.calibrate(rows, embed)


def test_calibration_never_reads_the_likeness_blend(tmp_path, monkeypatch):
    """M-2542 F1's unknown cannot move the 17-of-17 anchor: `calibrate` scores the render cosine
    directly, so the match-side likeness record is not on its path at all."""
    from headshots.facescan import match as match_module

    def never(*args, **kwargs):
        raise AssertionError("calibrate must not call render_likeness")

    monkeypatch.setattr(match_module, "render_likeness", never)
    rows, embed = _rows(tmp_path, ["a_1", "b_2", "c_3"])
    result = calibrate.calibrate(rows, embed, floor=0.35)
    assert result["rank1"] == 3
    assert all(row["rank"] == 1 for row in result["per_head"])


def test_floor_in_gap_and_the_counts_either_side():
    per_head = [{"genuine": 0.5, "rank": 1}, {"genuine": 0.6, "rank": 1}, {"genuine": 0.25, "rank": 2}]
    summary = calibrate.summarise(per_head, [0.0, 0.1, 0.2, 0.05], floor=0.35)
    assert summary["floor_in_gap"] is True
    assert summary["genuine_below_floor"] == 1 and summary["impostor_above_floor"] == 0
    assert calibrate.summarise(per_head, [0.0, 0.4, 0.45, 0.5], floor=0.35)["floor_in_gap"] is False
