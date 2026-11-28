"""Calibration control for the Tier T likeness check: what does a scan score? (M-2466 item 1)

This module is the shared scorer behind two calibrations, and they answer **different questions**:

- `facescan_build calibrate --photos` — the **real-photo control**: shipped EA scans' unpainted front
  renders against real photos of the players who own them. Its anchor is
  `tools/facescan_build.COSINE_FLOOR` = 0.35, and it stays there: it is what proved render + ArcFace
  sees identity at all. **D101 (2026-11-24) retired real photos as the Tier T target.**
- `facescan_build calibrate --cohort` — **Tier T's own AI-target calibration**: a generated player's
  painted render against the **AI headshot** it was built from. Its floor is
  `tools/facescan_build.TIER_T_FLOOR` = 0.32 (**D46**, JR 2026-11-24: "It should take its own 0.32"),
  and the Tier T in-game `check` passes a face at that floor, not 0.35. On 28 AI-target pairs the
  painted mean is 0.389 and the unpainted donor 0.126; the Blender→in-game conversion is −11.4%, so
  the in-game floor is still owed one measurement on the build that ships and may be restated then.

Either way a floor needs an anchor. Until this module, nothing said what a head that *is* the person
scores through the same renderer and embedder, so the 0.35 floor had no anchor and the 0.435 "texture
vs photo" number (a photo against its own warped pixels) was taken as evidence of likeness it could
not give.

The real-photo control: render shipped EA scans (`LastFirst_<pgid>` donor heads, unpainted, own
texture) from the front, exactly as `preview` renders a painted head, and score each render against
**real photos** of the players: the head's own player (genuine) and every other player (impostor).
Real photos, because the league's `static/players` headshots are AI-generated faces and are not
likenesses of the real players (measured: AI photo vs real photo of the same player, mean cosine
0.04).

`calibrate(rows, embed, out_json)` takes one row per head `{asset, render, photo}` and writes
`{genuine: {n, mean, median, min, max}, impostor: {n, mean, p95, max}, rank1, per_head: [...],
floor, floor_in_gap}`. `floor_in_gap` says whether the floor sits between the impostor p95 and the
genuine median: a floor below the impostor p95 passes strangers, one above the genuine median fails
half the real scans.

Measured 2026-11-24 on 17 donors (PC-1, Blender 5.3.0, 2048 front renders, `buffalo_l`, real ESPN
photos; `data/facescan/calibration/calibration.json`): genuine mean 0.49 (median 0.56, min 0.26,
max 0.67), every head rank 1 of 17 against its own photo; impostor mean 0.01, p95 0.13, max 0.20.
The real-photo anchor 0.35 sits in that gap (no stranger reaches it), so the metric can see identity,
but it is strict: 5 of the 17 real scans score under it. The `buf_12` renders' ~0.16 sat at the
impostor p95, i.e. almost nothing of the photo had reached the head. **AI targets do not share that
gap** (D101): on the 28 AI-target pairs of `calibrate --cohort` stranger headshots score up to 0.375
because the AI faces resemble one another, which is why Tier T's floor is its own 0.32 (D46) and why
the proposed gate also asks for rank 1 among the cohort.

Pure scoring: the renders and the photos are made by the caller (`preview.render_player`,
`tools/facescan_build calibrate`), and the embedder is injected (`match.insightface_embedder`).
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

import numpy as np

from .match import cosine

__all__ = ["CalibrationError", "calibrate", "summarise"]


class CalibrationError(ValueError):
    """Too little to calibrate on: fewer than two heads with a face in both the render and the photo."""


def _stats(values: Sequence[float]) -> dict:
    arr = np.asarray(values, dtype=float)
    if arr.size == 0:
        return {"n": 0}
    return {
        "n": int(arr.size),
        "mean": round(float(arr.mean()), 4),
        "median": round(float(np.median(arr)), 4),
        "min": round(float(arr.min()), 4),
        "p95": round(float(np.percentile(arr, 95)), 4),
        "max": round(float(arr.max()), 4),
    }


def summarise(per_head: Sequence[Mapping[str, Any]], impostor: Sequence[float], floor: float) -> dict:
    genuine = [float(row["genuine"]) for row in per_head if row.get("genuine") is not None]
    g, i = _stats(genuine), _stats(impostor)
    rank1 = sum(1 for row in per_head if row.get("rank") == 1)
    in_gap = bool(g.get("n") and i.get("n") and i["p95"] < floor < g["median"])
    return {
        "genuine": g,
        "impostor": i,
        "rank1": rank1,
        "heads": len(per_head),
        "floor": floor,
        "floor_in_gap": in_gap,
        "genuine_below_floor": sum(1 for value in genuine if value < floor),
        "impostor_above_floor": sum(1 for value in impostor if value >= floor),
    }


def calibrate(
    rows: Sequence[Mapping[str, Any]],
    embed: Callable[[Path], Any],
    out_json: Path | str | None = None,
    *,
    floor: float = 0.35,
    provenance: Mapping[str, Any] | None = None,
) -> dict:
    """Score every head's front render against its own photo and every other photo.

    `rows`: `{asset, render, photo}` (paths). A row whose render or photo yields no face is kept in
    `per_head` with `error` and left out of the statistics. Raises `CalibrationError` when fewer than
    two heads remain (no impostor pair exists).

    `floor` is only used to report `floor_in_gap` / `genuine_below_floor` / `impostor_above_floor`;
    it does not fail or pass anything here. It defaults to the **real-photo** anchor 0.35 because
    this scorer is shared, and both callers pass their own: `calibrate --photos` passes
    `COSINE_FLOOR` (0.35) and `calibrate --cohort`, Tier T's, passes `TIER_T_FLOOR` (0.32, D46).
    The default is deliberately left at 0.35 rather than moved to 0.32: it is not a Tier T floor.
    """
    renders: dict[str, np.ndarray] = {}
    photos: dict[str, np.ndarray] = {}
    per_head: list[dict] = []
    for row in rows:
        asset = str(row["asset"])
        entry: dict[str, Any] = {"asset": asset, "render": str(row["render"]), "photo": str(row["photo"])}
        for key, store in (("render", renders), ("photo", photos)):
            path = Path(row[key])
            if not path.is_file():
                entry["error"] = f"{key} missing: {path}"
                break
            vec = np.asarray(embed(path), dtype=float).ravel()
            if vec.size == 0 or not np.any(vec):
                entry["error"] = f"no face in the {key}"
                break
            store[asset] = vec
        per_head.append(entry)
    usable = [a for a in renders if a in photos and not any(e.get("error") for e in per_head if e["asset"] == a)]
    if len(usable) < 2:
        raise CalibrationError(f"need at least two heads with a face in render and photo, got {len(usable)}")

    impostor: list[float] = []
    for entry in per_head:
        asset = entry["asset"]
        if asset not in usable:
            continue
        genuine = cosine(renders[asset], photos[asset])
        others = {other: cosine(renders[asset], photos[other]) for other in usable if other != asset}
        impostor.extend(others.values())
        entry["genuine"] = round(genuine, 4)
        entry["best_impostor"] = round(max(others.values()), 4)
        entry["rank"] = 1 + sum(1 for value in others.values() if value > genuine)
    result: dict[str, Any] = {"version": 1, **summarise(per_head, impostor, floor), "per_head": per_head}
    if provenance is not None:
        result["provenance"] = dict(provenance)
    if out_json is not None:
        out = Path(out_json)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
    return result
