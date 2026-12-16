"""Offline tests for the Tier T build runner, manifest and QA (`CYBERFACE_TIER_T_PLAN.md` U4 / §2.6).

Covered:
- `load_cohort` rejects every malformed shape with the field named, and resolves a relative
  headshot against the cohort file's folder;
- the asset name is the `LastFirst_<pgid>` format (the retired teleport appearance step; see headshots/facescan);
- `plan_matches` fills a missing base deterministically, keeps a reviewed pick and never mutates
  the input;
- `paint` records a failed player and carries on, and writes the successful PNG + hash;
- `build` with a fake harness records the duplicate's resource list in the manifest, uses the
  `_color` resource for the import and exports one mod;
- a bad `new_asset`/folder is a failed row, not a crash;
- `build --dry-run` prints a plan, writes no manifest and calls no harness;
- a harness error naming an unknown command becomes `FacescanHarnessMissing` mentioning U1;
- `save` refuses a non-`CAREER-TUNE-*` save and writes exactly one `PLYR_ASSETNAME` per player;
- `check` scores the screenshots it has and lists the players still owed one;
- the manifest round-trips and keeps a failed player with his error.

No network, no database, no PC, no real save, no model. The painter runs on synthetic 256²
images (the warp test's fixtures at a smaller size) so the whole file stays fast.
"""

from __future__ import annotations

import csv
import inspect
import json
import struct
import subprocess
import sys
import zlib
from pathlib import Path

import numpy as np
import pytest

from headshots.facescan import cohort as cohort_lib
from headshots.facescan import manifest as manifest_lib
from headshots.facescan.base_heads import FacescanError, FacescanHarnessMissing
from tools import facescan_build as build_cli

ROOT = Path(__file__).resolve().parents[1]
TEXTURE = 256
HEADSHOT = 256


# --- fixtures -------------------------------------------------------------------------------------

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


HEAD_FRAME_FIXTURE = ROOT / "tests" / "fixtures" / "facescan_appearance_head.png"


def _head_frame(path: Path) -> Path:
    """Write the real `APPEARANCE -> HEAD` frame fixture at `path`, in that path's own format.

    A `check` screenshot is only scored when `headshots.facescan.ingame.head_crop` can find the
    head in it (plan §2.7), so the check tests use the crop-tested fixture rather than a flat PNG.
    """
    from PIL import Image  # noqa: PLC0415 - only the frame fixture needs it

    path.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(HEAD_FRAME_FIXTURE) as image:
        image.convert("RGB").save(path)
    return path


def _png_size(path: Path) -> tuple[int, int]:
    head = path.read_bytes()[:24]
    assert head[:8] == b"\x89PNG\r\n\x1a\n" and head[12:16] == b"IHDR"
    width, height = struct.unpack(">II", head[16:24])
    return width, height


def _ibiug68(cx: float, cy: float, width: float, height: float) -> np.ndarray:
    """A plausible 68-point iBUG layout (the shape `tests/test_facescan_warp.py` uses)."""
    points = np.zeros((68, 2), dtype=np.float64)
    for i in range(17):
        t = (i - 8) / 8.0
        points[i] = (cx + 0.5 * width * t, cy - 0.15 * height + 0.60 * height * (1.0 - t * t))
    for i in range(5):
        u = i / 4.0
        points[17 + i] = (cx - (0.34 - 0.20 * u) * width, cy - (0.30 + 0.05 * np.sin(np.pi * u)) * height)
        points[22 + i] = (cx + (0.14 + 0.20 * u) * width, cy - (0.35 - 0.05 * np.sin(np.pi * u)) * height)
    for i in range(4):
        u = i / 3.0
        points[27 + i] = (cx, cy - (0.22 - 0.32 * u) * height)
    points[31] = (cx - 0.10 * width, cy + 0.12 * height)
    points[32] = (cx - 0.05 * width, cy + 0.14 * height)
    points[33] = (cx, cy + 0.15 * height)
    points[34] = (cx + 0.05 * width, cy + 0.14 * height)
    points[35] = (cx + 0.10 * width, cy + 0.12 * height)
    shape = np.array([[-1.0, 0.0], [-0.5, -1.0], [0.5, -1.0], [1.0, 0.0], [0.5, 1.0], [-0.5, 1.0]])
    for side, centre_x in ((-1.0, cx - 0.22 * width), (1.0, cx + 0.22 * width)):
        for i, (dx, dy) in enumerate(shape):
            index = 36 + i if side < 0 else 42 + i
            points[index] = (centre_x + dx * 0.08 * width, cy - 0.06 * height + dy * 0.04 * height)
    for i in range(12):
        angle = np.pi + 2.0 * np.pi * i / 12.0
        points[48 + i] = (cx + np.cos(angle) * 0.16 * width, cy + 0.30 * height + np.sin(angle) * 0.09 * height)
    for i in range(8):
        angle = np.pi + 2.0 * np.pi * i / 8.0
        points[60 + i] = (cx + np.cos(angle) * 0.10 * width, cy + 0.30 * height + np.sin(angle) * 0.05 * height)
    return points


def _base_landmarks(size: int = TEXTURE) -> dict:
    """The canonical UV layout: 68 points plus the ears the point set cannot carry."""
    return {
        "size": size,
        "points": _ibiug68(0.5 * size, 0.37 * size, 0.49 * size, 0.73 * size).tolist(),
        "regions": {
            "left_ear": [[0.205 * size, 0.34 * size], [0.264 * size, 0.34 * size],
                         [0.264 * size, 0.48 * size], [0.205 * size, 0.48 * size]],
            "right_ear": [[0.736 * size, 0.34 * size], [0.795 * size, 0.34 * size],
                          [0.795 * size, 0.48 * size], [0.736 * size, 0.48 * size]],
        },
        "neck_band": [0.82, 1.0],
    }


def _headshot_landmarks(size: int = HEADSHOT) -> dict:
    return {"size": size, "points": _ibiug68(0.5 * size, 0.47 * size, 0.55 * size, 0.68 * size).tolist()}


def _headshot(path: Path, with_landmarks: bool = True, rgb=(212, 168, 140)) -> Path:
    _png(path, HEADSHOT, HEADSHOT, rgb)
    if with_landmarks:
        path.with_name(path.stem + ".landmarks.json").write_text(
            json.dumps(_headshot_landmarks()), encoding="utf-8"
        )
    return path


def _library(root: Path, assets=("gen_2_N_N_001",), size: int = TEXTURE) -> dict:
    heads = []
    for asset in assets:
        folder = root / asset
        folder.mkdir(parents=True, exist_ok=True)
        _png(folder / "color.png", size, size, (150, 108, 86))
        (folder / "landmarks.json").write_text(json.dumps(_base_landmarks(size)), encoding="utf-8")
        heads.append({
            "asset": asset,
            "folder": f"content/characters/player/players/{asset[0].lower()}/{asset}",
            "letter": asset[0].lower(),
            "tone": 2,
            "hair": "B",
            "facial_hair": "N",
            "color_png": f"{asset}/color.png",
            "width": size,
            "height": size,
            "has_normal": False,
            "mesh_fbx": None,
        })
    index = {"version": 1, "root": str(root), "count": len(heads), "heads": heads}
    (root / "index.json").write_text(json.dumps(index), encoding="utf-8")
    return index


def _cohort(tmp_path: Path, players, save="CAREER-TUNE-TEST", name="pilot") -> Path:
    path = tmp_path / "cohorts" / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"save": save, "players": players}), encoding="utf-8")
    return path


def _player(player_id: int, name: str, headshot: Path, base_asset: str | None = None) -> dict:
    row = {"player_id": player_id, "name": name, "headshot": str(headshot)}
    if base_asset:
        row["base_asset"] = base_asset
    return row


def _painted_row(player_id: int, asset: str, base: str, png: Path, ok: bool = True,
                 error: str | None = None) -> dict:
    return {
        "player_id": player_id,
        "asset_name": asset,
        "base_asset": base,
        "color_png": str(png),
        "png_sha256": "a" * 64,
        "mod": None,
        "resources": None,
        "ok": ok,
        "error": error,
    }


# --- cohort ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("payload, needle", [
    ({}, "'save'"),
    ({"save": "CAREER-TUNE-T", "players": {}}, "'players' must be a list"),
    ({"save": "CAREER-TUNE-T", "players": []}, "no players"),
    ({"save": "CAREER-TUNE-T", "players": [{"name": "A B", "headshot": "x.png"}]}, "player_id"),
    ({"save": "CAREER-TUNE-T", "players": [{"player_id": 1, "headshot": "x.png"}]}, "name"),
    ({"save": "CAREER-TUNE-T", "players": [{"player_id": 1, "name": "A B"}]}, "headshot"),
    ({"save": "CAREER-TUNE-T", "players": [
        {"player_id": 1, "name": "A B", "headshot": "x.png"},
        {"player_id": 1, "name": "C D", "headshot": "y.png"},
    ]}, "twice"),
    ({"save": "CAREER-TUNE-T", "players": [
        {"player_id": 1, "pgid": 9, "name": "A B", "headshot": "x.png"},
        {"player_id": 2, "pgid": 9, "name": "C D", "headshot": "y.png"},
    ]}, "pgid 9 appears twice"),
])
def test_load_cohort_rejects_bad_shapes(tmp_path, payload, needle):
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(cohort_lib.CohortError) as info:
        cohort_lib.load_cohort(path)
    assert needle in str(info.value)


def test_load_cohort_rejects_bad_json_and_missing_file(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(cohort_lib.CohortError):
        cohort_lib.load_cohort(bad)
    with pytest.raises(cohort_lib.CohortError):
        cohort_lib.load_cohort(tmp_path / "absent.json")


def test_load_cohort_resolves_a_relative_headshot(tmp_path):
    path = _cohort(tmp_path, [{"player_id": 7, "name": "A B", "headshot": "heads/7.png"}])
    cohort = cohort_lib.load_cohort(path)
    assert cohort["save"] == "CAREER-TUNE-TEST"
    assert cohort["players"][0]["headshot"] == str(path.parent / "heads" / "7.png")
    assert cohort["players"][0]["base_asset"] is None


def test_asset_name_is_the_teleport_convention():
    assert cohort_lib.teleport_asset_name("Keith", "Abney", "16233") == "AbneyKeith_16233"
    assert cohort_lib.teleport_asset_name("Keith", "Abney II", "16233") == "AbneyIIKeith_16233"
    assert cohort_lib.teleport_asset_name("Jean-Luc", "O'Neil", 7) == "ONeilJeanLuc_7"
    assert len(cohort_lib.teleport_asset_name("A" * 20, "B" * 20, 1).split("_")[0]) == 30
    assert cohort_lib.split_player_name("Keith Abney II") == ("Keith", "Abney II")
    assert cohort_lib.player_asset_name({"player_id": 5, "name": "Dante Moore"}) == "MooreDante_5"
    assert cohort_lib.player_asset_name(
        {"player_id": 5, "name": "Dante Moore", "asset_name": "HandMade_5"}
    ) == "HandMade_5"


def test_plan_matches_fills_the_base_deterministically(tmp_path):
    headshot = _png(tmp_path / "hs.png")
    index = {"heads": [{"asset": "gen_2_N_N_001", "tone": 2}]}
    calls: list[str] = []

    def choose(player, headshot_path, library):
        calls.append(player["name"])
        assert Path(headshot_path).is_file()
        return {"asset": "gen_2_N_N_001", "score": 0.9, "reasons": ["tone 2"]}

    cohort = {"save": "CAREER-TUNE-T", "players": [
        {"player_id": 101, "name": "Keith Abney", "headshot": str(headshot)},
        {"player_id": 102, "name": "Dante Moore", "headshot": str(headshot),
         "base_asset": "gen_1_N_N_009"},
    ]}
    first = cohort_lib.plan_matches(cohort, index, choose)
    second = cohort_lib.plan_matches(cohort, index, choose)

    assert first == second
    assert [player["base_asset"] for player in first["players"]] == [
        "gen_2_N_N_001", "gen_1_N_N_009",
    ]
    assert [player["asset_name"] for player in first["players"]] == [
        "AbneyKeith_101", "MooreDante_102",
    ]
    assert first["players"][0]["match"]["reasons"] == ["tone 2"]
    assert "base_asset" not in cohort["players"][0], "plan_matches must not mutate its input"
    assert calls == ["Keith Abney", "Keith Abney"], "a reviewed base pick is not re-chosen"
    # The matcher's record is copied through, including the F1 likeness fields when it has none.
    assert first["players"][0]["match"]["likeness"] is None
    assert first["players"][0]["match"]["likeness_reason"] is None


def test_plan_matches_carries_an_unmeasured_likeness_and_its_reason(tmp_path):
    headshot = _png(tmp_path / "hs.png")
    index = {"heads": [{"asset": "gen_2_N_N_001", "tone": 2}]}

    def choose(player, headshot_path, library):
        return {"asset": "gen_2_N_N_001", "score": 0.9, "likeness": None,
                "likeness_measure": None, "likeness_reason": "no_face_detected",
                "reasons": ["likeness: unknown for gen_2_N_N_001 (no_face_detected)"]}

    cohort = {"save": "CAREER-TUNE-T", "players": [
        {"player_id": 101, "name": "Keith Abney", "headshot": str(headshot)},
    ]}
    match = cohort_lib.plan_matches(cohort, index, choose)["players"][0]["match"]

    assert match["likeness"] is None
    assert match["likeness_measure"] is None
    assert match["likeness_reason"] == "no_face_detected"
    assert match["score"] == 0.9


def test_ensure_save_is_tuning():
    assert cohort_lib.ensure_save_is_tuning("CAREER-TUNE-P2A") == "CAREER-TUNE-P2A"
    assert cohort_lib.ensure_save_is_tuning("/saves/CAREER-TUNE-P2A") == "CAREER-TUNE-P2A"
    for bad in ("CAREER-MU2026", "CAREER-MUBASE", "TUNE-P2A", ""):
        with pytest.raises(cohort_lib.CohortError):
            cohort_lib.ensure_save_is_tuning(bad)


# --- manifest -------------------------------------------------------------------------------------

def test_manifest_round_trips_and_keeps_a_failed_player(tmp_path):
    cohort = {"save": "CAREER-TUNE-T", "players": [
        {"player_id": 101, "name": "Keith Abney", "headshot": "/h/101.png", "base_asset": "gen_2_N_N_001"},
        {"player_id": 102, "name": "Dante Moore", "headshot": "/h/102.png", "base_asset": "gen_3_N_N_002"},
    ]}
    results = [
        {**_painted_row(101, "AbneyKeith_101", "gen_2_N_N_001", Path("/painted/101.png")),
         "mod": "/mods/Mu_Pilot.fbmod",
         "resources": [{"type": "Texture", "name": "abneykeith_101_color"},
                       {"type": "MeshSet", "name": "abneykeith_101_mesh"}]},
        {**_painted_row(102, "MooreDante_102", "gen_3_N_N_002", Path("/painted/102.png"),
                        ok=False, error="import-texture failed: boom"),
         "color_png": None, "png_sha256": None},
    ]
    path = tmp_path / "manifest.json"
    written = manifest_lib.write_manifest(path, cohort, results)
    read = manifest_lib.read_manifest(path)

    assert read == written
    assert read["count"] == 2 and read["built"] == 1 and read["failed"] == 1
    assert read["results"][1]["ok"] is False
    assert read["results"][1]["error"] == "import-texture failed: boom"
    assert read["results"][0]["resources"][0] == {"type": "Texture", "name": "abneykeith_101_color"}


def test_manifest_rejects_a_result_without_a_player_id(tmp_path):
    cohort = {"save": "CAREER-TUNE-T", "players": [{"player_id": 1, "name": "A B", "headshot": "x"}]}
    with pytest.raises(manifest_lib.ManifestError):
        manifest_lib.write_manifest(tmp_path / "m.json", cohort, [{"ok": True}])


# --- paint ----------------------------------------------------------------------------------------

def test_paint_records_a_failure_and_continues(tmp_path):
    library = tmp_path / "library"
    _library(library)
    headshots = tmp_path / "headshots"
    good = _headshot(headshots / "101.png")
    no_landmarks = _headshot(headshots / "103.png", with_landmarks=False)

    cohort_path = _cohort(tmp_path, [
        _player(101, "Keith Abney", good, "gen_2_N_N_001"),
        _player(102, "Dante Moore", tmp_path / "nowhere.png"),                 # no base asset
        _player(103, "Arch Manning", no_landmarks, "gen_2_N_N_001"),           # no landmarks
    ])
    manifest_path = tmp_path / "manifest.json"
    summary = build_cli.paint_cohort(
        cohort_path,
        out_dir=tmp_path / "painted",
        library=library,
        manifest_path=manifest_path,
        out_size=TEXTURE,
        painter="uv",
    )

    assert summary["count"] == 3
    assert summary["painted"] == 1 and summary["failed"] == 2
    painted = tmp_path / "painted" / "AbneyKeith_101.png"
    assert painted.is_file() and _png_size(painted) == (TEXTURE, TEXTURE)

    manifest = manifest_lib.read_manifest(manifest_path)
    rows = {row["player_id"]: row for row in manifest["results"]}
    assert rows[101]["ok"] is True
    assert rows[101]["png_sha256"] == build_cli._sha256(painted)
    assert rows[101]["color_png"] == str(painted.resolve())
    assert rows[102]["ok"] is False and "base_asset" in rows[102]["error"]
    assert rows[103]["ok"] is False and "landmarks" in rows[103]["error"]
    assert manifest["failed"] == 2, "a failed player keeps his row, never dropped"


# --- build ----------------------------------------------------------------------------------------

def _fake_harness(calls: list, *, wrong_asset: str | None = None):
    def run(cmd):
        calls.append(list(cmd))
        if cmd[0] == "duplicate-face":
            _, project, source, name = cmd
            if wrong_asset and name == wrong_asset:
                return {"ok": True, "source": source, "new_asset": "Mismatch_1",
                        "folder": "content/characters/player/players/m/mismatch_1",
                        "resources": [{"type": "Texture", "name": "mismatch_1_color"}],
                        "brt_updated": True, "pointers_rewritten": 4}
            folder = f"content/characters/player/players/{name[0].lower()}/{name.lower()}"
            return {
                "ok": True,
                "source": source,
                "new_asset": name,
                "folder": folder,
                "resources": [
                    {"type": "MeshSet", "name": f"{name.lower()}_mesh"},
                    {"type": "Texture", "name": f"{name.lower()}_color"},
                ],
                "brt_updated": True,
                "brt_head_added": True,
                "pointers_rewritten": 4,
            }
        if cmd[0] == "import-texture":
            return {"ok": True, "project": cmd[1], "asset": cmd[2], "input": cmd[3]}
        if cmd[0] == "export-mod":
            return {"ok": True, "mod": cmd[2]}
        raise AssertionError(f"unexpected harness command: {cmd}")

    return run


def test_build_records_the_resource_list_and_survives_one_bad_player(tmp_path):
    painted = tmp_path / "painted"
    png_one = _png(painted / "AbneyKeith_101.png", 64, 64)
    png_two = _png(painted / "MooreDante_102.png", 64, 64)
    cohort_path = _cohort(tmp_path, [
        _player(101, "Keith Abney", tmp_path / "101.png", "gen_2_N_N_001"),
        _player(102, "Dante Moore", tmp_path / "102.png", "gen_3_N_N_002"),
    ])
    cohort = cohort_lib.load_cohort(cohort_path)
    manifest_path = tmp_path / "manifest.json"
    manifest_lib.write_manifest(manifest_path, cohort, [
        _painted_row(101, "AbneyKeith_101", "gen_2_N_N_001", png_one),
        _painted_row(102, "MooreDante_102", "gen_3_N_N_002", png_two),
    ])
    project = tmp_path / "pilot.fbproject"
    mod = tmp_path / "Mu_Pilot.fbmod"
    calls: list = []

    summary = build_cli.build_cohort(
        cohort_path,
        painted_dir=painted,
        manifest_path=manifest_path,
        project=project,
        mod=mod,
        title="Mu Pilot",
        harness=_fake_harness(calls, wrong_asset="MooreDante_102"),
    )

    assert summary["count"] == 2 and summary["built"] == 1 and summary["failed"] == 1
    assert summary["ok"] is False, "a failed player is not a pass"
    assert [command[0] for command in calls] == [
        "duplicate-face", "import-texture", "duplicate-face", "export-mod",
    ]
    assert calls[0] == ["duplicate-face", str(project), "gen_2_N_N_001", "AbneyKeith_101"]
    assert calls[1][2] == "abneykeith_101_color", "the import goes over the duplicate's _color res"
    assert calls[-1][0] == "export-mod" and calls[-1][2] == str(mod)

    manifest = manifest_lib.read_manifest(manifest_path)
    rows = {row["player_id"]: row for row in manifest["results"]}
    assert rows[101]["ok"] is True
    assert rows[101]["mod"] == str(mod.resolve())
    assert rows[101]["resources"] == [
        {"type": "MeshSet", "name": "abneykeith_101_mesh"},
        {"type": "Texture", "name": "abneykeith_101_color"},
    ]
    assert rows[102]["ok"] is False
    assert "expected" in rows[102]["error"] and "MooreDante_102" in rows[102]["error"]


def test_build_dry_run_prints_a_plan_and_calls_no_harness(tmp_path):
    painted = tmp_path / "painted"
    _png(painted / "AbneyKeith_101.png", 64, 64)
    cohort_path = _cohort(tmp_path, [
        _player(101, "Keith Abney", tmp_path / "101.png", "gen_2_N_N_001"),
    ])

    def boom(cmd):  # a dry run must never reach the harness
        raise AssertionError(f"harness called during --dry-run: {cmd}")

    summary = build_cli.build_cohort(
        cohort_path,
        dry_run=True,
        painted_dir=painted,
        manifest_path=tmp_path / "manifest.json",
        project=tmp_path / "pilot.fbproject",
        mod=tmp_path / "Mu_Pilot.fbmod",
        harness=boom,
    )

    assert summary["dry_run"] is True
    assert summary["count"] == 1 and summary["built"] == 1 and summary["failed"] == 0
    assert not (tmp_path / "manifest.json").exists(), "a dry run writes no manifest"
    assert not (tmp_path / "pilot.fbproject").exists()
    assert summary["players"][0]["commands"][0][0] == "duplicate-face"
    assert summary["players"][-1]["commands"][0][0] == "export-mod"


def test_build_dry_run_cli_prints_the_harness_commands(tmp_path):
    painted = tmp_path / "painted"
    _png(painted / "AbneyKeith_101.png", 64, 64)
    cohort_path = _cohort(tmp_path, [
        _player(101, "Keith Abney", tmp_path / "101.png", "gen_2_N_N_001"),
    ])
    proc = subprocess.run(
        [sys.executable, "-m", "tools.facescan_build", "build", "--cohort", str(cohort_path),
         "--dry-run", "--painted-dir", str(painted), "--manifest", str(tmp_path / "manifest.json"),
         "--project", str(tmp_path / "pilot.fbproject"), "--mod", str(tmp_path / "Mu_Pilot.fbmod")],
        cwd=ROOT, capture_output=True, text=True,
    )
    assert proc.returncode == 0, proc.stderr
    assert "duplicate-face" in proc.stdout and "import-texture" in proc.stdout
    assert "export-mod" in proc.stdout
    summary = json.loads(proc.stdout[proc.stdout.rindex("\n{"):])
    assert summary["command"] == "build" and summary["dry_run"] is True
    assert not (tmp_path / "manifest.json").exists()


def test_unknown_command_becomes_facescan_harness_missing():
    class HarnessError(Exception):
        def __init__(self, message, result=None):
            super().__init__(message)
            self.result = result

    def run(cmd):
        raise HarnessError(
            "MmcHarness duplicate-face failed: unknown command 'duplicate-face'",
            {"ok": False, "error": "unknown command 'duplicate-face'"},
        )

    with pytest.raises(FacescanHarnessMissing) as info:
        build_cli.duplicate_face("/tmp/x.fbproject", "gen_2_N_N_001", "AbneyKeith_101", harness=run)
    message = str(info.value)
    assert "U1" in message and "duplicate-face" in message and "not built" in message


# --- save -----------------------------------------------------------------------------------------

def test_save_refuses_a_non_tuning_save_and_writes_one_name_per_player(tmp_path):
    cohort_path = _cohort(tmp_path, [
        _player(101, "Keith Abney", tmp_path / "101.png"),
        _player(102, "Dante Moore", tmp_path / "102.png"),
    ])
    saves = tmp_path / "saves"
    saves.mkdir()
    (saves / "CAREER-TUNE-TEST").write_bytes(b"not a real save; the writer never runs here")
    edits_path = tmp_path / "save_edits.json"

    with pytest.raises(cohort_lib.CohortError):
        build_cli.save_cohort(cohort_path, saves_dir=saves, save="CAREER-MU2026",
                              edits_path=edits_path, dry_run=True)
    assert not edits_path.exists(), "a refused save writes no edits"

    summary = build_cli.save_cohort(
        cohort_path, saves_dir=saves, save="CAREER-TUNE-TEST",
        edits_path=edits_path, dry_run=True,
    )
    assert summary["dry_run"] is True and summary["applied"] is False
    assert summary["players"] == 2
    edits = json.loads(edits_path.read_text(encoding="utf-8"))
    assert edits["players"] == [
        {"pgid": 101, "set": {"PLYR_ASSETNAME": "AbneyKeith_101"}},
        {"pgid": 102, "set": {"PLYR_ASSETNAME": "MooreDante_102"}},
    ]
    for entry in edits["players"]:
        assert list(entry["set"]) == ["PLYR_ASSETNAME"], "one field, one set per player"


# --- check ----------------------------------------------------------------------------------------

def test_check_lists_owed_screenshots_then_scores_what_it_has(tmp_path):
    cohort_path = _cohort(tmp_path, [
        _player(101, "Keith Abney", tmp_path / "101.png", "gen_2_N_N_001"),
        _player(102, "Dante Moore", tmp_path / "102.png", "gen_3_N_N_002"),
    ])
    manifest_path = tmp_path / "manifest.json"
    qa_csv = tmp_path / "qa.csv"

    summary = build_cli.check_cohort(cohort_path, out=qa_csv, manifest_path=manifest_path)
    rows = list(csv.DictReader(qa_csv.open(encoding="utf-8")))
    assert [row["status"] for row in rows] == ["OWED", "OWED"]
    assert all(row["screenshot"] == "" and row["failed"] == "no" for row in rows)
    assert summary["owed"] == ["Keith Abney", "Dante Moore"]

    in_game = tmp_path / "in_game"
    _png(in_game / "101.png", 64, 64)
    _png(in_game / "102.png", 64, 64)
    (in_game / "qa.csv").write_text("player_id,cosine\n101,0.62\n102,0.20\n", encoding="utf-8")

    summary = build_cli.check_cohort(cohort_path, in_game=in_game, out=qa_csv,
                                     manifest_path=manifest_path)
    rows = {row["player_id"]: row for row in csv.DictReader(qa_csv.open(encoding="utf-8"))}
    assert rows["101"]["status"] == "OK" and rows["101"]["failed"] == "no"
    assert rows["101"]["cosine"] == "0.6200"
    assert rows["102"]["status"] == "FAILED" and rows["102"]["failed"] == "yes"
    assert "below" in rows["102"]["note"]
    assert summary["passed"] == 1 and summary["failed"] == 1 and summary["owed"] == []


def test_check_reports_a_failed_build(tmp_path):
    cohort_path = _cohort(tmp_path, [
        _player(101, "Keith Abney", tmp_path / "101.png", "gen_2_N_N_001"),
    ])
    cohort = cohort_lib.load_cohort(cohort_path)
    manifest_path = tmp_path / "manifest.json"
    manifest_lib.write_manifest(manifest_path, cohort, [
        _painted_row(101, "AbneyKeith_101", "gen_2_N_N_001", tmp_path / "101.png",
                     ok=False, error="duplicate-face failed: plugin refused"),
    ])
    qa_csv = tmp_path / "qa.csv"
    build_cli.check_cohort(cohort_path, out=qa_csv, manifest_path=manifest_path)
    row = next(csv.DictReader(qa_csv.open(encoding="utf-8")))
    assert row["status"] == "FAILED" and row["failed"] == "yes"
    assert "build failed" in row["note"] and "plugin refused" in row["note"]


# --- exit codes -----------------------------------------------------------------------------------

def test_cli_exits_2_on_a_bad_cohort(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"players": []}), encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, "-m", "tools.facescan_build", "build", "--cohort", str(bad), "--dry-run"],
        cwd=ROOT, capture_output=True, text=True,
    )
    assert proc.returncode == 2, proc.stderr
    summary = json.loads(proc.stdout)
    assert summary["ok"] is False and summary["bad_cohort"] is True
    assert "save" in summary["error"]


# --- duplicate resource selection -----------------------------------------------------------------

def test_validate_duplicate_ignores_hair_and_earrings_colors():
    payload = {
        "ok": True,
        "source": "gen_2_N_N_001",
        "new_asset": "PlayerTest_1",
        "folder": "content/characters/player/players/p/playertest_1",
        "resources": [
            {"type": "TextureAsset", "name": "content/.../playertest_1_hair_color"},
            {"type": "TextureAsset", "name": "content/.../playertest_1_earrings_color"},
            {"type": "MeshSet", "name": "playertest_1_mesh"},
            {"type": "TextureAsset", "name": "content/.../playertest_1_color"},
        ],
        "brt_head_added": True,
        "pointers_rewritten": 4,
    }
    contract = build_cli._validate_duplicate(payload, "PlayerTest_1")
    assert contract["color_resource"] == "content/.../playertest_1_color"


def test_validate_duplicate_rejects_when_only_accessory_colors_exist():
    from headshots.facescan.base_heads import FacescanError

    payload = {
        "ok": True,
        "source": "gen_2_N_N_001",
        "new_asset": "PlayerTest_1",
        "folder": "content/characters/player/players/p/playertest_1",
        "resources": [
            {"type": "Texture", "name": "playertest_1_hair_color"},
            {"type": "Texture", "name": "playertest_1_earrings_color"},
            {"type": "Texture", "name": "playertest_1_eyelashes_color"},
        ],
    }
    with pytest.raises(FacescanError) as info:
        build_cli._validate_duplicate(payload, "PlayerTest_1")
    assert "no _color resource" in str(info.value)


# --- library & match CLI --------------------------------------------------------------------------

def test_library_cli_builds_index_via_harness(tmp_path, monkeypatch, capsys):
    calls = []

    def fake_run(cmd):
        calls.append(list(cmd))
        if cmd[0] == "find":
            return {
                "ok": True,
                "truncated": False,
                "matches": [
                    {"name": "content/characters/player/players/g/gen_2_N_N_001/gen_2_N_N_001_color",
                     "type": "Texture"},
                    {"name": "content/characters/player/players/g/gen_2_N_N_001/gen_2_N_N_001_mesh",
                     "type": "MeshSet"},
                ],
            }
        if cmd[0] == "export-texture":
            _png(Path(cmd[2]), 16, 16)
            return {"ok": True, "texture": {"width": 16, "height": 16}}
        raise AssertionError(f"unexpected cmd: {cmd}")

    import types
    fake_harness_mod = types.SimpleNamespace(run=fake_run, HarnessError=RuntimeError)
    monkeypatch.setitem(sys.modules, "tools.mod_builder.harness", fake_harness_mod)

    out_dir = tmp_path / "base_heads"
    rc = build_cli.main([
        "library", "--limit", "1", "--refresh", "--out-dir", str(out_dir), "--pattern", "playerhead",
        "--roster", str(tmp_path / "none.json"),
    ])
    assert rc == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["command"] == "library" and summary["ok"] is True
    assert summary["count"] == 1 and summary["exported"] == 1
    assert (out_dir / "index.json").is_file()
    assert calls[0][1] == "playerhead"


def test_match_cli_updates_cohort_for_paint_and_respects_json_out(tmp_path, capsys):
    lib = tmp_path / "library"
    _library(lib, assets=("gen_2_B_N_001", "gen_2_B_B_002"))
    # Set distinct hair/facial_hair on the library rows so match chooses deterministically.
    index = json.loads((lib / "index.json").read_text(encoding="utf-8"))
    index["heads"][0]["facial_hair"] = "N"
    index["heads"][1]["facial_hair"] = "B"
    (lib / "index.json").write_text(json.dumps(index), encoding="utf-8")

    hs = _headshot(tmp_path / "heads" / "101.png")
    cohort_path = _cohort(tmp_path, [
        {"player_id": 101, "name": "Keith Abney", "headshot": "heads/101.png",
         "tone": "light", "facial_hair": "clean-shaven"},
    ])
    # Place headshot relative to cohort_path.parent
    rel_hs = cohort_path.parent / "heads" / "101.png"
    _headshot(rel_hs)

    # First test --json OUT leaves original cohort untouched
    alt_out = tmp_path / "other" / "matched.json"
    rc = build_cli.main([
        "match", "--cohort", str(cohort_path), "--library", str(lib),
        "--json", str(alt_out), "--no-embed",
    ])
    assert rc == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["command"] == "match" and summary["embed"] is False
    assert summary["players"][0]["base_asset"] == "gen_2_B_N_001"
    # No front views in this library: the chosen head was never judged, and the match report says so.
    assert summary["players"][0]["likeness"] is None
    assert summary["players"][0]["likeness_reason"] == "no_front_views"
    assert summary["likeness_unknown"] == [
        {"name": "Keith Abney", "base_asset": "gen_2_B_N_001", "reason": "no_front_views"}
    ]
    assert "base_asset" not in json.loads(cohort_path.read_text(encoding="utf-8"))["players"][0]
    assert json.loads(alt_out.read_text(encoding="utf-8"))["players"][0]["base_asset"] == "gen_2_B_N_001"

    # Now update cohort in place and verify paint immediately works on it
    rc2 = build_cli.main([
        "match", "--cohort", str(cohort_path), "--library", str(lib), "--no-embed",
    ])
    assert rc2 == 0
    _ = capsys.readouterr()
    updated = json.loads(cohort_path.read_text(encoding="utf-8"))
    assert updated["players"][0]["base_asset"] == "gen_2_B_N_001"
    assert updated["players"][0]["asset_name"] == "AbneyKeith_101"
    assert "match" in updated["players"][0]

    paint_summary = build_cli.paint_cohort(
        cohort_path, out_dir=tmp_path / "painted", library=lib,
        manifest_path=tmp_path / "manifest.json", out_size=TEXTURE, painter="uv",
    )
    assert paint_summary["ok"] is True and paint_summary["painted"] == 1


def test_match_cohort_uses_injected_embedder(tmp_path):
    lib = tmp_path / "library"
    _library(lib, assets=("gen_2_N_N_001", "gen_2_N_N_002"))
    _png(lib / "gen_2_N_N_001" / "color.png", 64, 64, rgb=(10, 10, 200))
    _png(lib / "gen_2_N_N_002" / "color.png", 64, 64, rgb=(200, 10, 10))

    hs = _png(tmp_path / "hs.png", 64, 64, rgb=(200, 10, 10))
    cohort_path = _cohort(tmp_path, [
        {"player_id": 101, "name": "Keith Abney", "headshot": str(hs), "tone": "light"},
    ])

    def fake_embed(path):
        from PIL import Image
        with Image.open(path) as im:
            px = np.asarray(im.convert("RGB"), dtype=float).mean(axis=(0, 1))
        return px

    summary = build_cli.match_cohort(cohort_path, library=lib, embed=fake_embed)
    assert summary["embed"] is True
    assert summary["players"][0]["base_asset"] == "gen_2_N_N_002"


def test_match_cohort_prefers_duplicable_heads_and_falls_back_to_generic(tmp_path, capsys):
    assert build_cli._is_duplicable_head("FolesNick_11214") is True
    assert build_cli._is_duplicable_head("gen_2_N_N_001") is False
    assert build_cli._is_duplicable_head("") is False
    assert build_cli._is_duplicable_head(None) is False

    # Mixed library: `gen_2_N_N_001` sorts alphabetically before `ZebraGuy_999`,
    # yet match_cohort must filter down to duplicable LastFirst_<digits> heads by default.
    mixed_lib = tmp_path / "mixed_library"
    _library(mixed_lib, assets=("gen_2_N_N_001", "ZebraGuy_999"))
    hs = _png(tmp_path / "hs.png", 64, 64)
    cohort_path = _cohort(tmp_path, [
        {"player_id": 101, "name": "Keith Abney", "headshot": str(hs), "tone": "light"},
    ])

    summary = build_cli.match_cohort(
        cohort_path, library=mixed_lib, out=tmp_path / "duplicable_only.json", no_embed=True,
    )
    assert summary["players"][0]["base_asset"] == "ZebraGuy_999"

    # With allow_generic=True (and CLI --allow-generic), gen_* heads stay eligible.
    alt_out = tmp_path / "allow_generic.json"
    rc = build_cli.main([
        "match", "--cohort", str(cohort_path), "--library", str(mixed_lib),
        "--json", str(alt_out), "--no-embed", "--allow-generic",
    ])
    assert rc == 0
    cli_summary = json.loads(capsys.readouterr().out)
    assert cli_summary["players"][0]["base_asset"] == "gen_2_N_N_001"

    # Generic-only library: falls back to gen_* when no duplicable heads exist — and the fallback
    # is RECORDED, not silent (D33 Q4/F6, option (b)).
    gen_lib = tmp_path / "generic_library"
    _library(gen_lib, assets=("gen_2_N_N_001",))
    fallback_out = tmp_path / "fallback.json"
    fallback_summary = build_cli.match_cohort(
        cohort_path, library=gen_lib, out=fallback_out, no_embed=True,
    )
    assert fallback_summary["players"][0]["base_asset"] == "gen_2_N_N_001"
    assert fallback_summary["gen_fallback"]["count"] == 1
    reason = fallback_summary["gen_fallback"]["reason"]
    assert "no duplicable LastFirst_<digits> head" in reason
    assert "generated (gen_*) bases used" in reason
    assert "WARNING:" in capsys.readouterr().err
    recorded = json.loads(fallback_out.read_text(encoding="utf-8"))["players"][0]
    assert recorded["match"]["gen_fallback"] == reason
    # A mixed library is not a fallback at all.
    assert "gen_fallback" not in (summary.get("gen_fallback") or {}) or summary["gen_fallback"]["count"] == 0
    assert json.loads((tmp_path / "duplicable_only.json").read_text(encoding="utf-8"))[
        "players"][0].get("match", {}).get("gen_fallback") is None
    # An explicit --allow-generic pick is recorded with its own reason.
    allowed = json.loads(alt_out.read_text(encoding="utf-8"))["players"][0]
    assert "--allow-generic" in allowed["match"]["gen_fallback"]


# --- check live scoring ---------------------------------------------------------------------------

def test_check_cohort_live_scoring_with_injected_scorer_and_qa_precedence(tmp_path):
    hs1 = _png(tmp_path / "heads" / "101.png", 32, 32)
    hs2 = _png(tmp_path / "heads" / "102.png", 32, 32)
    hs3 = _png(tmp_path / "heads" / "103.png", 32, 32)
    hs4 = _png(tmp_path / "heads" / "104.png", 32, 32)

    in_game = tmp_path / "in_game"
    _head_frame(in_game / "101.png")                      # qa.csv overrides scorer
    _head_frame(in_game / "MooreDante_102.webp")          # found by <asset_name>.webp
    _head_frame(in_game / "903.jpg")                      # found by <pgid>.jpg
    explicit_shot = _head_frame(tmp_path / "custom" / "104.png")

    (in_game / "qa.csv").write_text("player_id,cosine\n101,0.55\n", encoding="utf-8")

    cohort_path = _cohort(tmp_path, [
        {"player_id": 101, "name": "Keith Abney", "headshot": str(hs1), "base_asset": "gen_2_N_N_001"},
        {"player_id": 102, "name": "Dante Moore", "headshot": str(hs2), "base_asset": "gen_2_N_N_001"},
        {"player_id": 103, "pgid": 903, "name": "Arch Manning", "headshot": str(hs3),
         "base_asset": "gen_2_N_N_001"},
        {"player_id": 104, "name": "Carson Beck", "headshot": str(hs4),
         "base_asset": "gen_2_N_N_001", "screenshot": str(explicit_shot)},
    ])

    scorer_calls = []

    def fake_scorer(headshot: Path, screenshot: Path):
        scorer_calls.append((headshot.name, screenshot.name))
        if headshot.name == "102.png":
            return 0.42
        if headshot.name == "103.png":
            return 0.18
        if headshot.name == "104.png":
            return None  # no face detected
        raise AssertionError(f"qa.csv should take precedence for {headshot}")

    qa_csv = tmp_path / "out_qa.csv"
    summary = build_cli.check_cohort(
        cohort_path, in_game=in_game, out=qa_csv,
        manifest_path=tmp_path / "manifest.json", scorer=fake_scorer,
    )

    assert [c[0] for c in scorer_calls] == ["102.png", "103.png", "104.png"]
    rows = {row["player_id"]: row for row in csv.DictReader(qa_csv.open(encoding="utf-8"))}
    assert rows["101"]["status"] == "OK" and rows["101"]["cosine"] == "0.5500"
    assert rows["102"]["status"] == "OK" and rows["102"]["cosine"] == "0.4200"
    assert rows["103"]["status"] == "FAILED" and rows["103"]["failed"] == "yes"
    assert rows["103"]["cosine"] == "0.1800"
    assert rows["104"]["status"] == "OWED" and rows["104"]["failed"] == "no"
    assert "no face detected" in rows["104"]["note"]
    assert summary["passed"] == 2 and summary["failed"] == 1 and summary["owed"] == ["Carson Beck"]


def test_check_cohort_skips_self_match_and_handles_missing_insightface(tmp_path, capsys):
    """F3 & F4: headshot in in_game is OWED without calling scorer; missing insightface writes qa.csv all OWED."""
    in_game = tmp_path / "in_game"
    in_game.mkdir()
    hs = in_game / "101.webp"
    hs.write_bytes(b"fake-webp")

    cohort_path = tmp_path / "cohort.json"
    cohort_path.write_text(json.dumps({
        "save": "CAREER-TUNE-X",
        "players": [{"player_id": 101, "name": "Self Match", "headshot": str(hs), "base_asset": "gen_2_N_N_001"}],
    }), encoding="utf-8")

    calls = []
    qa_csv = tmp_path / "qa_self.csv"
    summary = build_cli.check_cohort(
        cohort_path, in_game=in_game, out=qa_csv,
        manifest_path=tmp_path / "manifest.json",
        scorer=lambda h, s: calls.append((h, s)) or 0.99,
    )
    assert calls == []
    assert summary["owed"] == ["Self Match"]

    # F4: missing insightface
    shot = in_game / "101.png"
    _head_frame(shot)
    qa_csv2 = tmp_path / "qa_no_if.csv"

    def raise_missing(h, s):
        raise ModuleNotFoundError("No module named 'insightface'")

    summary2 = build_cli.check_cohort(
        cohort_path, in_game=in_game, out=qa_csv2,
        manifest_path=tmp_path / "manifest.json",
        scorer=raise_missing,
    )
    assert summary2["owed"] == ["Self Match"]
    assert qa_csv2.is_file()
    rows = list(csv.DictReader(qa_csv2.open(encoding="utf-8")))
    assert rows[0]["status"] == "OWED"
    assert "insightface unavailable" in rows[0]["note"]
    assert "WARNING: insightface unavailable" in capsys.readouterr().err


def test_match_cli_roster_flag_fills_null_tone_rows(tmp_path, capsys):
    lib = tmp_path / "library"
    _library(lib, assets=("FolesNick_11214", "SmithJohn_22334"))
    index = json.loads((lib / "index.json").read_text(encoding="utf-8"))
    for row in index["heads"]:
        row["tone"] = None
        row["hair"] = None
        row["facial_hair"] = None
    (lib / "index.json").write_text(json.dumps(index), encoding="utf-8")

    roster = tmp_path / "snapshot.json"
    roster.write_text(json.dumps({
        "players": [
            {"appearance": {"asset_name": "FolesNick_11214", "generic_head": "gen_2_B_N_001"}},
            {"appearance": {"asset_name": "SmithJohn_22334", "generic_head": "gen_6_B_B_002"}},
        ]
    }), encoding="utf-8")

    hs = _png(tmp_path / "hs.png", 64, 64)
    cohort_path = _cohort(tmp_path, [
        {"player_id": 101, "name": "Test Player", "headshot": str(hs), "tone": 6},
    ])
    out_path = tmp_path / "matched.json"
    rc = build_cli.main([
        "match", "--cohort", str(cohort_path), "--library", str(lib),
        "--json", str(out_path), "--no-embed", "--roster", str(roster),
    ])
    assert rc == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["roster_tones"] == 2
    assert summary["warnings"] == []
    assert summary["players"][0]["base_asset"] == "SmithJohn_22334"


def test_real_cohort12_replan_never_crosses_a_tone_bucket(tmp_path):
    from headshots.facescan import base_heads, match as match_lib

    cohort_dir = ROOT / "data" / "facescan" / "cohorts" / "cohort_12"
    lib_dir = ROOT / "data" / "facescan" / "base_heads"
    snap_path = ROOT / "data" / "tuning" / "seasons" / "p2e" / "snapshot.json"
    if not ((cohort_dir / "cohort.json").is_file() and (lib_dir / "index.json").is_file() and snap_path.is_file()):
        pytest.skip("real cohort_12, base_heads library, or p2e snapshot not present")

    raw = json.loads((cohort_dir / "cohort.json").read_text(encoding="utf-8"))
    stripped_players = []
    for p in raw["players"]:
        entry = {k: v for k, v in p.items() if k not in ("base_asset", "match", "asset_name")}
        stripped_players.append(entry)
        hs_name = Path(str(entry["headshot"])).name
        hs_src = cohort_dir / hs_name
        hs_dst = tmp_path / hs_name
        if hs_src.is_file() and not hs_dst.exists():
            hs_dst.symlink_to(hs_src)
        lm_src = cohort_dir / (hs_src.stem + ".landmarks.json")
        lm_dst = tmp_path / lm_src.name
        if lm_src.is_file() and not lm_dst.exists():
            lm_dst.symlink_to(lm_src)

    cohort_copy = tmp_path / "cohort.json"
    cohort_copy.write_text(json.dumps({"save": raw["save"], "players": stripped_players}), encoding="utf-8")
    out_cohort = tmp_path / "replanned.json"

    summary = build_cli.match_cohort(
        cohort_copy, library=lib_dir, out=out_cohort, no_embed=True, roster_path=snap_path,
    )
    assert summary["warnings"] == []

    annotated, _ = base_heads.apply_roster_tones(base_heads.load_index(lib_dir), snap_path)
    owned = base_heads._load_roster_head_tones(snap_path)
    roster_toned = sum(1 for row in annotated["heads"] if row.get("tone_source") == "roster")
    # Invariant, not a count: the library grows (25 -> 117 heads on 2026-11-24, M-2557).
    assert roster_toned == sum(1 for row in annotated["heads"] if row["asset"].lower() in owned)
    assert roster_toned >= 23
    by_asset = {row["asset"]: row for row in annotated["heads"]}

    def bucket_for(digit: int) -> str:
        for bucket, digits in match_lib.TONE_DIGITS.items():
            if digit in digits:
                return bucket
        raise AssertionError(f"unexpected tone digit {digit}")

    replanned = json.loads(out_cohort.read_text(encoding="utf-8"))
    assert len(replanned["players"]) == 12
    for player in replanned["players"]:
        picked = player["base_asset"]
        row = by_asset[picked]
        # D33 Q1a: no invented tone, so every pick for a toned player carries a ROSTER tone.
        assert row["tone"] is not None, f"{picked} has no roster tone"
        assert bucket_for(row["tone"]) == bucket_for(int(player["tone"]))
    # The two heads no roster player owns stay null and are named, never picked here.
    assert len(summary["unowned_tones"]) == 2, summary["unowned_tones"]
    assert not set(summary["unowned_tones"]) & {player["base_asset"] for player in replanned["players"]}
    assert summary["gen_fallback"]["count"] == 0


# --- D33 Q4/F6b and Q1a: the QA CSV records a gen fallback and a base with no roster tone ----------

def _index_with_unowned_head(lib: Path) -> dict:
    """`_library` plus one shipped head no roster player owns (`tone: null`)."""
    index = _library(lib, assets=("gen_2_N_N_001",))
    folder = lib / "AbramJohnathan_20459"
    folder.mkdir(parents=True, exist_ok=True)
    _png(folder / "color.png", 32, 32, (150, 108, 86))
    index["heads"].append({
        "asset": "AbramJohnathan_20459",
        "folder": "content/characters/player/players/a/abramjohnathan_20459",
        "letter": "a",
        "tone": None,
        "hair": None,
        "facial_hair": None,
        "color_png": "AbramJohnathan_20459/color.png",
        "width": 32,
        "height": 32,
        "has_normal": True,
        "mesh_fbx": None,
    })
    index["count"] = len(index["heads"])
    (lib / "index.json").write_text(json.dumps(index), encoding="utf-8")
    return index


def test_check_records_a_gen_fallback_and_a_base_with_no_roster_tone(tmp_path):
    hs1 = _png(tmp_path / "heads" / "101.png", 32, 32)
    hs2 = _png(tmp_path / "heads" / "102.png", 32, 32)
    lib = tmp_path / "lib"
    _index_with_unowned_head(lib)
    reason = ("no duplicable LastFirst_<digits> head in the library (2 heads, all generic); "
              "generated (gen_*) bases used")
    cohort_path = _cohort(tmp_path, [
        {"player_id": 101, "name": "Keith Abney", "headshot": str(hs1),
         "base_asset": "gen_2_N_N_001", "match": {"score": 0.8123, "gen_fallback": reason}},
        {"player_id": 102, "name": "Johnathan Abram", "headshot": str(hs2),
         "base_asset": "AbramJohnathan_20459", "match": {"score": 0.5}},
    ])

    summary = build_cli.check_cohort(
        cohort_path, out=tmp_path / "qa.csv", manifest_path=tmp_path / "manifest.json",
        library=lib, roster_path=tmp_path / "none.json",
    )

    rows = {row["player_id"]: row for row in csv.DictReader((tmp_path / "qa.csv").open(encoding="utf-8"))}
    assert set(rows) == {"101", "102"}
    assert rows["101"]["base_source"] == build_cli.BASE_SOURCE_GEN_FALLBACK
    assert rows["101"]["base_tone"] == "2"
    assert rows["101"]["match_score"] == "0.8123"
    assert rows["101"]["note"].startswith("owed: no in-game screenshot; ")
    assert f"gen_fallback: {reason}" in rows["101"]["note"]
    # A head no roster player owns: the tone cell stays empty and the row says why, never a guess.
    assert rows["102"]["base_source"] == build_cli.BASE_SOURCE_MATCHED
    assert rows["102"]["base_tone"] == ""
    assert "no roster tone (null), unknown and not inferred" in rows["102"]["note"]
    assert rows["102"]["match_score"] == "0.5000"
    assert summary["gen_fallback"] == ["Keith Abney"]
    assert summary["tone_unknown"] == ["Johnathan Abram"]


def test_check_names_a_base_head_that_was_never_judged(tmp_path):
    """M-2542 F1: `likeness: null` carries its reason into qa.csv and the summary."""
    hs1 = _png(tmp_path / "heads" / "101.png", 32, 32)
    hs2 = _png(tmp_path / "heads" / "102.png", 32, 32)
    lib = tmp_path / "lib"
    _index_with_unowned_head(lib)
    cohort_path = _cohort(tmp_path, [
        {"player_id": 101, "name": "Keith Abney", "headshot": str(hs1),
         "base_asset": "gen_2_N_N_001",
         "match": {"score": 0.5, "likeness": None, "likeness_measure": None,
                   "likeness_reason": "no_face_detected", "reasons": []}},
        {"player_id": 102, "name": "Johnathan Abram", "headshot": str(hs2),
         "base_asset": "AbramJohnathan_20459",
         "match": {"score": 0.5, "likeness": 0.4123, "likeness_measure": "render+shape",
                   "likeness_reason": None, "reasons": []}},
    ])

    summary = build_cli.check_cohort(
        cohort_path, out=tmp_path / "qa.csv", manifest_path=tmp_path / "manifest.json",
        library=lib, roster_path=tmp_path / "none.json",
    )

    rows = {row["player_id"]: row for row in csv.DictReader((tmp_path / "qa.csv").open(encoding="utf-8"))}
    assert rows["101"]["likeness"] == ""
    assert rows["101"]["likeness_reason"] == "no_face_detected"
    assert "likeness: unknown (no_face_detected)" in rows["101"]["note"]
    assert rows["102"]["likeness"] == "0.4123"
    assert rows["102"]["likeness_reason"] == ""
    assert summary["likeness_unknown"] == [{"name": "Keith Abney", "reason": "no_face_detected"}]


def test_paint_defaults_to_the_projection_painter(tmp_path):
    library = tmp_path / "library"
    _library(library)
    good = _headshot(tmp_path / "headshots" / "101.png")
    cohort_path = _cohort(tmp_path, [_player(101, "Keith Abney", good, "gen_2_N_N_001")])
    calls = []

    def fake_project(base_png, photo, photo_landmarks, head_dir, out_png):
        calls.append((Path(base_png).name, Path(photo_landmarks).name, Path(head_dir).name))
        _png(Path(out_png), TEXTURE, TEXTURE)
        return {"ok": True, "warnings": []}

    summary = build_cli.paint_cohort(cohort_path, out_dir=tmp_path / "painted", library=library,
                                     manifest_path=tmp_path / "manifest.json", paint=fake_project)

    assert summary["painted"] == 1
    assert calls == [("color.png", "101.landmarks.json", "gen_2_N_N_001")]


def test_paint_refuses_an_unknown_painter(tmp_path):
    library = tmp_path / "library"
    _library(library)
    good = _headshot(tmp_path / "headshots" / "101.png")
    cohort_path = _cohort(tmp_path, [_player(101, "Keith Abney", good, "gen_2_N_N_001")])
    with pytest.raises(FacescanError, match="unknown painter"):
        build_cli.paint_cohort(cohort_path, library=library, painter="oil")


def test_views_skips_a_head_without_a_mesh_and_prepares_the_rest(tmp_path):
    library = tmp_path / "library"
    _library(library, assets=("gen_2_N_N_001", "gen_2_N_N_002"))
    (library / "gen_2_N_N_002" / "mesh.fbx").write_bytes(b"fbx")
    seen = []

    def prepare(head_dir, mesh, texture, refresh=False):
        seen.append(Path(head_dir).name)
        return {"ok": True, "rendered": ["front", "front_uv", "landmarks"]}

    summary = build_cli.views_library(library=library, prepare=prepare)

    assert seen == ["gen_2_N_N_002"]
    assert summary["ready"] == 1 and summary["failed"][0]["asset"] == "gen_2_N_N_001"
    assert "no mesh.fbx" in summary["failed"][0]["error"]


def test_calibrate_cli_scores_the_library_front_renders(tmp_path):
    library = tmp_path / "library"
    _library(library, assets=("gen_2_N_N_001", "gen_2_N_N_002"))
    colours = {"gen_2_N_N_001": (200, 10, 10), "gen_2_N_N_002": (10, 10, 200)}
    for asset, rgb in colours.items():
        _png(library / asset / "front.png", 16, 16, rgb=rgb)
        _png(tmp_path / f"{asset}.png", 16, 16, rgb=rgb)
    photos = tmp_path / "photos.json"
    photos.write_text(json.dumps({asset: f"{asset}.png" for asset in colours} | {"nobody_1": "x.png"}))

    def embed(path):
        from PIL import Image
        with Image.open(path) as image:
            return np.asarray(image.convert("RGB"), dtype=float).reshape(-1, 3).mean(axis=0) - 100

    summary = build_cli.calibrate_library(photos, library=library, out=tmp_path / "cal.json", embed=embed)

    assert summary["rank1"] == 2 and summary["genuine"]["n"] == 2
    # The real-photo control keeps the 0.35 anchor (D46 gave Tier T its own 0.32; this is not it).
    assert summary["floor"] == build_cli.COSINE_FLOOR == pytest.approx(0.35)
    assert summary["missing"] == [{"asset": "nobody_1", "error": "not in the library index"}]
    assert json.loads((tmp_path / "cal.json").read_text())["per_head"][0]["rank"] == 1


def test_calibrate_cohort_scores_painted_renders_against_their_own_ai_headshots(tmp_path):
    colours = {101: (200, 10, 10), 102: (10, 200, 10), 103: (10, 10, 200)}
    players = []
    for pid, rgb in colours.items():
        headshot = _png(tmp_path / "headshots" / f"{pid}.png", 16, 16, rgb=rgb)
        players.append(_player(pid, f"Gen Player{pid}", headshot, "gen_2_N_N_001"))
    cohort_path = _cohort(tmp_path, players)
    cohort = cohort_lib.load_cohort(cohort_path)
    for player in cohort["players"]:
        asset = cohort_lib.player_asset_name(player)
        _png(tmp_path / "renders" / asset / "front.png", 16, 16, rgb=colours[player["player_id"]])

    def embed(path):
        from PIL import Image
        with Image.open(path) as image:
            return np.asarray(image.convert("RGB"), dtype=float).reshape(-1, 3).mean(axis=0) - 100

    summary = build_cli.calibrate_cohort(cohort_path, preview_dir=tmp_path / "renders",
                                         out=tmp_path / "cal.json", embed=embed)
    assert summary["mode"] == "cohort" and summary["rank1"] == 3
    assert summary["genuine"]["n"] == 3 and summary["impostor"]["n"] == 6
    # D46: the AI-target (Tier T) calibration reports Tier T's own floor, not the real-photo 0.35.
    assert summary["floor"] == build_cli.TIER_T_FLOOR == pytest.approx(0.32)
    assert json.loads((tmp_path / "cal.json").read_text(encoding="utf-8"))["floor"] == pytest.approx(0.32)


# --- D46: Tier T's own 0.32 floor ----------------------------------------------------------------

def test_tier_t_floor_is_its_own_032_and_the_real_photo_anchor_stays_035():
    """D46: Tier T takes its own 0.32; the shared 0.35 stays as the real-photo control's anchor."""
    assert build_cli.TIER_T_FLOOR == pytest.approx(0.32)
    assert build_cli.COSINE_FLOOR == pytest.approx(0.35)
    # The Tier T in-game check reads TIER_T_FLOOR as its default, not the shared 0.35.
    assert inspect.signature(build_cli.check_cohort).parameters["threshold"].default == build_cli.TIER_T_FLOOR


def test_check_passes_a_cosine_between_032_and_035_at_the_tier_t_floor(tmp_path):
    """0.330 is under the retired 0.35 and over D46's 0.32, so Tier T passes it; 0.319 fails."""
    hs101 = _png(tmp_path / "heads" / "101.png", 32, 32)
    hs102 = _png(tmp_path / "heads" / "102.png", 32, 32)
    in_game = tmp_path / "in_game"
    _head_frame(in_game / "101.png")
    _head_frame(in_game / "102.png")
    cohort_path = _cohort(tmp_path, [
        {"player_id": 101, "name": "Above Floor", "headshot": str(hs101), "base_asset": "gen_2_N_N_001"},
        {"player_id": 102, "name": "Below Floor", "headshot": str(hs102), "base_asset": "gen_2_N_N_001"},
    ])
    scores = {"101.png": 0.330, "102.png": 0.319}
    qa_csv = tmp_path / "qa.csv"
    summary = build_cli.check_cohort(
        cohort_path, in_game=in_game, out=qa_csv, manifest_path=tmp_path / "manifest.json",
        scorer=lambda headshot, screenshot: scores[Path(headshot).name],
    )

    rows = {row["player_id"]: row for row in csv.DictReader(qa_csv.open(encoding="utf-8"))}
    assert rows["101"]["status"] == "OK" and rows["101"]["cosine"] == "0.3300"
    assert rows["102"]["status"] == "FAILED" and rows["102"]["failed"] == "yes"
    assert "0.32 floor" in rows["102"]["note"]
    assert summary["passed"] == 1 and summary["failed"] == 1


def test_check_cli_defaults_its_threshold_to_the_tier_t_floor(tmp_path, capsys):
    """The `check` command's own `--threshold` default is TIER_T_FLOOR, so a 0.33 qa.csv row passes."""
    headshot = _png(tmp_path / "heads" / "101.png", 32, 32)
    in_game = tmp_path / "in_game"
    _head_frame(in_game / "101.png")
    (in_game / "qa.csv").write_text("player_id,cosine\n101,0.33\n", encoding="utf-8")
    cohort_path = _cohort(tmp_path, [
        {"player_id": 101, "name": "Cli Floor", "headshot": str(headshot), "base_asset": "gen_2_N_N_001"},
    ])

    rc = build_cli.main([
        "check", "--cohort", str(cohort_path), "--in-game", str(in_game),
        "--out", str(tmp_path / "out.csv"), "--manifest", str(tmp_path / "manifest.json"),
    ])

    assert rc == 0
    summary = json.loads(capsys.readouterr().out)
    rows = list(csv.DictReader((tmp_path / "out.csv").open(encoding="utf-8")))
    assert rows[0]["status"] == "OK" and rows[0]["cosine"] == "0.3300"
    assert summary["passed"] == 1 and summary["failed"] == 0


# --- M-2750 / M-2712 F4 & F7: duplicate resolution flags, Windows --mod path, provenance --------

def test_validate_duplicate_preserves_and_enforces_resolution_flags():
    base_payload = {
        "ok": True,
        "source": "anzalonealex_12613",
        "new_asset": "BassTyler_21170",
        "folder": "content/characters/player/players/b/basstyler_21170",
        "resources": [
            {"type": "MeshSet", "name": "basstyler_21170_mesh"},
            {"type": "Texture", "name": "basstyler_21170_color"},
        ],
        "brt_updated": True,
        "brt_head_added": True,
        "sbd_updated": True,
        "references_rewritten": 4,
        "pointers_rewritten": 4,
    }
    contract = build_cli._validate_duplicate(base_payload, "BassTyler_21170")
    assert contract["duplicate"] == {
        "brt_updated": True,
        "brt_head_added": True,
        "sbd_updated": True,
        "sbd_note": None,
        "references_rewritten": 4,
        "pointers_rewritten": 4,
    }
    assert contract["brt_updated"] is True
    assert contract["brt_head_added"] is True
    assert contract["sbd_updated"] is True
    assert contract["references_rewritten"] == 4
    assert contract["pointers_rewritten"] == 4

    for bad_fields, needle in [
        ({"brt_updated": False}, "playerhead_brt"),
        ({"brt_head_added": False}, "brt_head_added"),
        ({"sbd_updated": False, "sbd_note": "no mesh"}, "ShaderBlockDepot"),
        ({"sbd_note": "UpdateSBDTextures threw"}, "ShaderBlockDepot"),
        ({"references_rewritten": 0}, "references_rewritten"),
    ]:
        payload = {**base_payload, **bad_fields}
        with pytest.raises(FacescanError) as info:
            build_cli._validate_duplicate(payload, "BassTyler_21170")
        assert needle in str(info.value)


def test_build_cohort_records_duplicate_flags_and_surfaces_zero_rewritten_refs(tmp_path):
    painted = tmp_path / "painted"
    png_one = _png(painted / "BassTyler_21170.png", 64, 64)
    png_two = _png(painted / "HancockJordan_15316.png", 64, 64)
    cohort_path = _cohort(tmp_path, [
        {**_player(152, "Tyler Bass", tmp_path / "152.png", "anzalonealex_12613"), "pgid": 21170},
        {**_player(974, "Jordan Hancock", tmp_path / "974.png", "baileyjake_20480"), "pgid": 15316},
    ])
    cohort = cohort_lib.load_cohort(cohort_path)
    manifest_path = tmp_path / "manifest.json"
    manifest_lib.write_manifest(manifest_path, cohort, [
        _painted_row(152, "BassTyler_21170", "anzalonealex_12613", png_one),
        _painted_row(974, "HancockJordan_15316", "baileyjake_20480", png_two),
    ])

    def harness(cmd):
        if cmd[0] == "duplicate-face":
            name = cmd[3]
            return {
                "ok": True,
                "source": cmd[2],
                "new_asset": name,
                "folder": f"content/characters/player/players/{name[0].lower()}/{name.lower()}",
                "resources": [
                    {"type": "MeshSet", "name": f"{name.lower()}_mesh"},
                    {"type": "Texture", "name": f"{name.lower()}_color"},
                ],
                "brt_updated": True,
                "brt_head_added": True,
                "sbd_updated": True,
                "references_rewritten": 5 if name == "BassTyler_21170" else 0,
                "pointers_rewritten": 5 if name == "BassTyler_21170" else 0,
            }
        if cmd[0] in ("import-texture", "export-mod"):
            return {"ok": True}
        raise AssertionError(cmd)

    summary = build_cli.build_cohort(
        cohort_path,
        painted_dir=painted,
        manifest_path=manifest_path,
        project=tmp_path / "p.fbproject",
        mod=tmp_path / "Mu_Pilot.fbmod",
        harness=harness,
    )
    assert summary["built"] == 1 and summary["failed"] == 1
    manifest = manifest_lib.read_manifest(manifest_path)
    rows = {row["player_id"]: row for row in manifest["results"]}
    assert rows[152]["ok"] is True
    assert rows[152]["duplicate"] == {
        "brt_updated": True,
        "brt_head_added": True,
        "sbd_updated": True,
        "sbd_note": None,
        "references_rewritten": 5,
        "pointers_rewritten": 5,
    }
    assert rows[974]["ok"] is False
    assert "references_rewritten" in rows[974]["error"]
    assert rows[974]["duplicate"]["references_rewritten"] == 0


def test_build_cohort_keeps_windows_mod_path_intact(tmp_path):
    painted = tmp_path / "painted"
    png_one = _png(painted / "BassTyler_21170.png", 64, 64)
    cohort_path = _cohort(tmp_path, [
        {**_player(152, "Tyler Bass", tmp_path / "152.png", "anzalonealex_12613"), "pgid": 21170},
    ])
    win_mod = r"C:\Madden27Modding\MuCyberfaces\Mu_Pilot.fbmod"
    manifest_path = tmp_path / "manifest.json"
    calls: list = []

    summary = build_cli.build_cohort(
        cohort_path,
        painted_dir=painted,
        manifest_path=manifest_path,
        project=r"C:\Madden27Modding\MuCyberfaces\pilot.fbproject",
        mod=win_mod,
        harness=_fake_harness(calls),
    )

    assert summary["ok"] is True
    assert summary["mod"] == win_mod
    manifest = manifest_lib.read_manifest(manifest_path)
    assert manifest["results"][0]["mod"] == win_mod


def test_validate_duplicate_preserves_and_enforces_pointers_rewritten():
    base_payload = {
        "ok": True,
        "source": "anzalonealex_12613",
        "new_asset": "BassTyler_21170",
        "folder": "content/characters/player/players/b/basstyler_21170",
        "resources": [
            {"type": "MeshSet", "name": "basstyler_21170_mesh"},
            {"type": "Texture", "name": "basstyler_21170_color"},
        ],
        "brt_updated": True,
        "brt_head_added": True,
        "sbd_updated": True,
        "references_rewritten": 5,
        "pointers_rewritten": 4,
        "strings_rewritten": 1,
    }
    contract = build_cli._validate_duplicate(base_payload, "BassTyler_21170")
    assert contract["duplicate"] == {
        "brt_updated": True,
        "brt_head_added": True,
        "sbd_updated": True,
        "sbd_note": None,
        "references_rewritten": 5,
        "pointers_rewritten": 4,
        "strings_rewritten": 1,
    }
    assert contract["pointers_rewritten"] == 4
    assert contract["strings_rewritten"] == 1

    # String-only rewrites (references_rewritten > 0, pointers_rewritten == 0) must be rejected.
    with pytest.raises(FacescanError, match="pointers_rewritten"):
        build_cli._validate_duplicate({**base_payload, "pointers_rewritten": 0, "strings_rewritten": 5}, "BassTyler_21170")

    with pytest.raises(FacescanError, match="pointers_rewritten"):
        build_cli._validate_duplicate({**base_payload, "pointers_rewritten": "bad"}, "BassTyler_21170")


def test_build_cohort_rejects_string_only_rewrites_when_pointers_rewritten_is_zero(tmp_path):
    painted = tmp_path / "painted"
    png_one = _png(painted / "BassTyler_21170.png", 64, 64)
    png_two = _png(painted / "HancockJordan_15316.png", 64, 64)
    cohort_path = _cohort(tmp_path, [
        {**_player(152, "Tyler Bass", tmp_path / "152.png", "anzalonealex_12613"), "pgid": 21170},
        {**_player(974, "Jordan Hancock", tmp_path / "974.png", "baileyjake_20480"), "pgid": 15316},
    ])
    cohort = cohort_lib.load_cohort(cohort_path)
    manifest_path = tmp_path / "manifest.json"
    manifest_lib.write_manifest(manifest_path, cohort, [
        _painted_row(152, "BassTyler_21170", "anzalonealex_12613", png_one),
        _painted_row(974, "HancockJordan_15316", "baileyjake_20480", png_two),
    ])
    imported: list[str] = []

    def harness(cmd):
        if cmd[0] == "duplicate-face":
            name = cmd[3]
            ptrs = 4 if name == "BassTyler_21170" else 0
            strs = 1 if name == "BassTyler_21170" else 5
            return {
                "ok": True,
                "source": cmd[2],
                "new_asset": name,
                "folder": f"content/characters/player/players/{name[0].lower()}/{name.lower()}",
                "resources": [
                    {"type": "MeshSet", "name": f"{name.lower()}_mesh"},
                    {"type": "Texture", "name": f"{name.lower()}_color"},
                ],
                "brt_updated": True,
                "brt_head_added": True,
                "sbd_updated": True,
                "references_rewritten": ptrs + strs,
                "pointers_rewritten": ptrs,
                "strings_rewritten": strs,
            }
        if cmd[0] == "import-texture":
            imported.append(cmd[2])
            return {"ok": True}
        if cmd[0] == "export-mod":
            return {"ok": True}
        raise AssertionError(cmd)

    summary = build_cli.build_cohort(
        cohort_path,
        painted_dir=painted,
        manifest_path=manifest_path,
        project=tmp_path / "p.fbproject",
        mod=tmp_path / "Mu_Pilot.fbmod",
        harness=harness,
    )
    assert summary["built"] == 1 and summary["failed"] == 1
    assert imported == ["basstyler_21170_color"]
    manifest = manifest_lib.read_manifest(manifest_path)
    rows = {row["player_id"]: row for row in manifest["results"]}
    assert rows[152]["ok"] is True
    assert rows[152]["duplicate"]["pointers_rewritten"] == 4
    assert rows[152]["duplicate"]["strings_rewritten"] == 1
    assert rows[974]["ok"] is False
    assert "pointers_rewritten" in rows[974]["error"]
    assert rows[974]["duplicate"]["pointers_rewritten"] == 0


def test_validate_duplicate_rejects_missing_pointers_rewritten():
    """audit-cp M-2793 L1: missing or None pointers_rewritten (stale pre-fix MmcHarness.exe)
    must fail the gate and instruct rebuilding MmcHarness.exe.
    """
    stale_payload = {
        "ok": True,
        "source": "anzalonealex_12613",
        "new_asset": "BassTyler_21170",
        "folder": "content/characters/player/players/b/basstyler_21170",
        "resources": [
            {"type": "MeshSet", "name": "basstyler_21170_mesh"},
            {"type": "Texture", "name": "basstyler_21170_color"},
        ],
        "brt_updated": True,
        "brt_head_added": True,
        "sbd_updated": True,
        "references_rewritten": 3,
    }
    for payload in (stale_payload, {**stale_payload, "pointers_rewritten": None}):
        with pytest.raises(FacescanError) as info:
            build_cli._validate_duplicate(payload, "BassTyler_21170")
        msg = str(info.value)
        assert "pointers_rewritten" in msg
        assert "rebuild MmcHarness.exe (tools/mmc_harness/build.sh)" in msg


def test_validate_duplicate_rejects_non_int_pointers_rewritten():
    """audit-cp M-2804 N1: only a real int is accepted for pointers_rewritten.

    ``int()`` used to coerce a float (``1.5`` -> ``1``), a numeric string (``"3"``)
    and a whole-valued float (``3.0``); each is now refused instead of counted.
    """
    base_payload = {
        "ok": True,
        "source": "anzalonealex_12613",
        "new_asset": "BassTyler_21170",
        "folder": "content/characters/player/players/b/basstyler_21170",
        "resources": [
            {"type": "MeshSet", "name": "basstyler_21170_mesh"},
            {"type": "Texture", "name": "basstyler_21170_color"},
        ],
        "brt_updated": True,
        "brt_head_added": True,
        "sbd_updated": True,
        "references_rewritten": 3,
        "pointers_rewritten": 10,
    }
    contract = build_cli._validate_duplicate(base_payload, "BassTyler_21170")
    assert contract["pointers_rewritten"] == 10

    for value in (1.5, "3", 3.0):
        with pytest.raises(FacescanError, match="non-numeric pointers_rewritten"):
            build_cli._validate_duplicate(
                {**base_payload, "pointers_rewritten": value}, "BassTyler_21170"
            )


def test_build_cohort_rejects_missing_pointers_rewritten_without_importing_texture(tmp_path):
    """audit-cp M-2793 L1: a fake harness reply omitting pointers_rewritten (or returning None)
    returns ok: False for that row and never calls import-texture.
    """
    painted = tmp_path / "painted"
    png_one = _png(painted / "BassTyler_21170.png", 64, 64)
    png_two = _png(painted / "HancockJordan_15316.png", 64, 64)
    cohort_path = _cohort(tmp_path, [
        {**_player(152, "Tyler Bass", tmp_path / "152.png", "anzalonealex_12613"), "pgid": 21170},
        {**_player(974, "Jordan Hancock", tmp_path / "974.png", "baileyjake_20480"), "pgid": 15316},
    ])
    cohort = cohort_lib.load_cohort(cohort_path)
    manifest_path = tmp_path / "manifest.json"
    manifest_lib.write_manifest(manifest_path, cohort, [
        _painted_row(152, "BassTyler_21170", "anzalonealex_12613", png_one),
        _painted_row(974, "HancockJordan_15316", "baileyjake_20480", png_two),
    ])
    calls: list[list[str]] = []

    def stale_harness(cmd):
        calls.append(list(cmd))
        if cmd[0] == "duplicate-face":
            name = cmd[3]
            reply = {
                "ok": True,
                "source": cmd[2],
                "new_asset": name,
                "folder": f"content/characters/player/players/{name[0].lower()}/{name.lower()}",
                "resources": [
                    {"type": "MeshSet", "name": f"{name.lower()}_mesh"},
                    {"type": "Texture", "name": f"{name.lower()}_color"},
                ],
                "brt_updated": True,
                "brt_head_added": True,
                "sbd_updated": True,
                "references_rewritten": 3,
            }
            if name == "HancockJordan_15316":
                reply["pointers_rewritten"] = None
            return reply
        raise AssertionError(f"harness should not have run {cmd[0]} after missing pointers_rewritten")

    summary = build_cli.build_cohort(
        cohort_path,
        painted_dir=painted,
        manifest_path=manifest_path,
        project=tmp_path / "p.fbproject",
        mod=tmp_path / "Mu_Pilot.fbmod",
        harness=stale_harness,
    )
    assert summary["ok"] is False
    assert summary["built"] == 0 and summary["failed"] == 2
    assert [c[0] for c in calls] == ["duplicate-face", "duplicate-face"]
    assert all(c[0] != "import-texture" for c in calls)
    manifest = manifest_lib.read_manifest(manifest_path)
    rows = {row["player_id"]: row for row in manifest["results"]}
    for pid in (152, 974):
        assert rows[pid]["ok"] is False
        assert "rebuild MmcHarness.exe (tools/mmc_harness/build.sh)" in rows[pid]["error"]


def test_saved_t2_after_duplicate_face_validates_with_pointers_rewritten_gate():
    after_path = ROOT / "data" / "facescan" / "cohorts" / "buf_12_v2" / "t2_diag" / "after" / "duplicate_face.json"
    if not after_path.is_file():
        pytest.skip("saved git-ignored t2_diag/after/duplicate_face.json not present")
    payload = json.loads(after_path.read_text(encoding="utf-8"))
    with pytest.raises(FacescanError, match="brt_head_added"):
        build_cli._validate_duplicate(payload, "BassTyler_21170")
    contract = build_cli._validate_duplicate({**payload, "brt_head_added": True}, "BassTyler_21170")
    assert contract["pointers_rewritten"] == 10
    assert contract["color_resource"].endswith("/basstyler_21170_color")


def test_calibrate_writes_score_provenance(tmp_path):
    colours = {101: (200, 10, 10), 102: (10, 200, 10)}
    players = []
    for pid, rgb in colours.items():
        headshot = _png(tmp_path / "headshots" / f"{pid}.png", 16, 16, rgb=rgb)
        players.append(_player(pid, f"Gen Player{pid}", headshot, "gen_2_N_N_001"))
    cohort_path = _cohort(tmp_path, players)
    cohort = cohort_lib.load_cohort(cohort_path)
    for player in cohort["players"]:
        asset = cohort_lib.player_asset_name(player)
        _png(tmp_path / "renders" / asset / "front.png", 16, 16, rgb=colours[player["player_id"]])

    def custom_embed(path):
        from PIL import Image
        with Image.open(path) as image:
            return np.asarray(image.convert("RGB"), dtype=float).reshape(-1, 3).mean(axis=0) - 100

    out_json = tmp_path / "cal.json"
    summary = build_cli.calibrate_cohort(
        cohort_path, preview_dir=tmp_path / "renders", out=out_json, embed=custom_embed,
    )
    payload = json.loads(out_json.read_text(encoding="utf-8"))
    for holder in (summary, payload):
        prov = holder["provenance"]
        assert prov["embedder"] == "custom_embed"
        assert prov["target_set"] == "ai_headshots:pilot"
        assert isinstance(prov["commit"], str) and len(prov["commit"]) >= 7


def test_validate_duplicate_rejects_missing_or_false_brt_head_added():
    """B3 (L2.5): _validate_duplicate must require brt_head_added is True."""
    base_payload = {
        "ok": True,
        "source": "anzalonealex_12613",
        "new_asset": "BassTyler_21170",
        "folder": "content/characters/player/players/b/basstyler_21170",
        "resources": [
            {"type": "MeshSet", "name": "basstyler_21170_mesh"},
            {"type": "Texture", "name": "basstyler_21170_color"},
        ],
        "brt_updated": True,
        "brt_head_added": True,
        "sbd_updated": True,
        "references_rewritten": 4,
        "pointers_rewritten": 4,
    }
    for bad in (
        {k: v for k, v in base_payload.items() if k != "brt_head_added"},
        {**base_payload, "brt_head_added": None},
    ):
        with pytest.raises(FacescanError) as info:
            build_cli._validate_duplicate(bad, "BassTyler_21170")
        msg = str(info.value)
        assert "brt_head_added" in msg
        assert "rebuild MmcHarness.exe (tools/mmc_harness/build.sh)" in msg

    for bad_val in (False, 0, "true", "yes"):
        with pytest.raises(FacescanError) as info:
            build_cli._validate_duplicate({**base_payload, "brt_head_added": bad_val}, "BassTyler_21170")
        msg = str(info.value)
        assert "brt_head_added" in msg
        assert "playerhead_brt" in msg


def test_validate_duplicate_propagates_brt_head_added_and_counts(tmp_path):
    """B3 (L2.5): brt_head_added, brt_added_count, and skipped_unwanted_count are preserved
    in _validate_duplicate and survive manifest write/read round-trips.
    """
    payload = {
        "ok": True,
        "source": "anzalonealex_12613",
        "new_asset": "BassTyler_21170",
        "folder": "content/characters/player/players/b/basstyler_21170",
        "resources": [
            {"type": "MeshSet", "name": "basstyler_21170_mesh"},
            {"type": "Texture", "name": "basstyler_21170_color"},
        ],
        "brt_updated": True,
        "brt_head_added": True,
        "brt_added_count": 4,
        "skipped_unwanted_count": 17,
        "sbd_updated": True,
        "references_rewritten": 4,
        "pointers_rewritten": 4,
        "strings_rewritten": 0,
    }
    contract = build_cli._validate_duplicate(payload, "BassTyler_21170")
    assert contract["brt_head_added"] is True
    assert contract["brt_added_count"] == 4
    assert contract["skipped_unwanted_count"] == 17
    assert contract["duplicate"]["brt_head_added"] is True
    assert contract["duplicate"]["brt_added_count"] == 4
    assert contract["duplicate"]["skipped_unwanted_count"] == 17

    cohort_path = _cohort(tmp_path, [
        {**_player(152, "Tyler Bass", tmp_path / "152.png", "anzalonealex_12613"), "pgid": 21170},
    ])
    cohort = cohort_lib.load_cohort(cohort_path)
    manifest_path = tmp_path / "manifest.json"
    row = _painted_row(152, "BassTyler_21170", "anzalonealex_12613", tmp_path / "152.png")
    row["duplicate"] = contract["duplicate"]
    manifest_lib.write_manifest(manifest_path, cohort, [row])
    read_back = manifest_lib.read_manifest(manifest_path)
    dup = read_back["results"][0]["duplicate"]
    assert dup["brt_head_added"] is True
    assert dup["brt_added_count"] == 4
    assert dup["skipped_unwanted_count"] == 17


