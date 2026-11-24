"""Offline tests for the Tier T preview renders and the review sheet (`CYBERFACE_TIER_T_PLAN.md` U5 / §2.8).

Covered:
- one row (and one PNG) per player per view, with the requested size and view passed to the renderer;
- a missing Blender executable is a per-player failure saying `blender not installed`, never a raise;
- a player with no `mesh_fbx` (or no painted PNG) is a named failure and the other players still render;
- `review.html` has exactly one row per player and every `<img src>` it references exists on disk;
- the review shows a failed render's reason as a placeholder and a QA row's screenshot and cosine;
- `--dry-run` renders nothing, writes no review and still prints the plan;
- the CLI exits 2 on a missing cohort.

No Blender, no network, no database, no save, no PC: the renderer is a fake that writes a tiny PNG,
and the `blender` executable is stubbed out of `PATH`.
"""

from __future__ import annotations

import json
import re
import struct
import subprocess
import sys
import zlib
from pathlib import Path
from urllib.parse import unquote

import pytest

from headshots.facescan import manifest as manifest_lib
from headshots.facescan import preview as preview_lib
from tools import facescan_build as build_cli

ROOT = Path(__file__).resolve().parents[1]
VIEW_COUNT = len(preview_lib.VIEWS)


# --- fixtures -------------------------------------------------------------------------------------

def _png(path: Path, width: int = 16, height: int = 16, rgb=(200, 40, 40)) -> Path:
    """A tiny valid RGB PNG, written without Pillow (the same trick as the build tests)."""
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


def _png_size(path: Path) -> tuple[int, int]:
    head = path.read_bytes()[:24]
    assert head[:8] == b"\x89PNG\r\n\x1a\n" and head[12:16] == b"IHDR"
    return struct.unpack(">II", head[16:24])


def _fake_renderer(calls: list, size: int = 16):
    """An adapter that records its arguments and writes a valid PNG where Blender would have."""
    def render(mesh, color, out, pixels, view):
        calls.append({"mesh": Path(mesh), "color": Path(color), "out": Path(out),
                      "size": pixels, "view": view})
        _png(Path(out), size, size, (30, 120, 200))
        return {"ok": True, "out": str(out), "view": view, "error": None}

    return render


def _player(player_id: int, name: str, *, headshot: Path,
            color_png: Path | None = None, mesh_fbx: Path | None = None,
            base_asset: str = "gen_2_N_N_001", asset_name: str | None = None) -> dict:
    row = {
        "player_id": player_id,
        "name": name,
        "headshot": str(headshot),
        "base_asset": base_asset,
        "asset_name": asset_name or f"Person{player_id}_{player_id}",
    }
    if color_png is not None:
        row["color_png"] = str(color_png)
    if mesh_fbx is not None:
        row["mesh_fbx"] = str(mesh_fbx)
    return row


def _mesh(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"a fake FBX; the fake renderer never reads it")
    return path


def _library(root: Path, assets=("gen_2_N_N_001",), *, with_mesh: bool = True,
             size: int = 32) -> dict:
    """A base-head index whose rows carry `mesh_fbx` (relative, as the spike will write it)."""
    heads = []
    for asset in assets:
        folder = root / asset
        folder.mkdir(parents=True, exist_ok=True)
        _png(folder / "color.png", size, size, (150, 108, 86))
        mesh = folder / "mesh.fbx"
        if with_mesh:
            _mesh(mesh)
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
            "mesh_fbx": f"{asset}/mesh.fbx" if with_mesh else None,
        })
    index = {"version": 1, "root": str(root), "count": len(heads), "heads": heads}
    (root / "index.json").write_text(json.dumps(index), encoding="utf-8")
    return index


def _cohort(tmp_path: Path, players, save="CAREER-TUNE-TEST", name="pilot") -> Path:
    path = tmp_path / "cohorts" / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"save": save, "players": players}), encoding="utf-8")
    return path


# --- render_player --------------------------------------------------------------------------------

def test_render_player_returns_the_four_keys_and_writes_the_png(tmp_path):
    calls: list = []
    mesh = _mesh(tmp_path / "base" / "mesh.fbx")
    color = _png(tmp_path / "painted" / "color.png")
    out = tmp_path / "renders" / "front.png"

    result = preview_lib.render_player(mesh, color, out, size=512, view="front",
                                       renderer=_fake_renderer(calls))

    assert set(result) == {"ok", "out", "view", "error"}
    assert result["ok"] is True and result["view"] == "front" and result["error"] is None
    assert result["out"] == str(out)
    assert out.is_file() and _png_size(out) == (16, 16)
    assert calls == [{"mesh": mesh, "color": color, "out": out, "size": 512, "view": "front"}]


def test_render_player_accepts_the_uv_pass_but_reviews_never_ask_for_it(tmp_path):
    calls: list = []
    mesh = _mesh(tmp_path / "base" / "mesh.fbx")
    color = _png(tmp_path / "base" / "color.png")
    result = preview_lib.render_player(mesh, color, tmp_path / "front_uv.png", view="front_uv",
                                       renderer=_fake_renderer(calls))
    assert result["ok"] is True and calls[0]["view"] == "front_uv"
    assert "front_uv" not in preview_lib.VIEWS
    bad = preview_lib.render_player(mesh, color, tmp_path / "x.png", view="top", renderer=_fake_renderer([]))
    assert bad["ok"] is False and "front_uv" in bad["error"]


def test_blender_script_knows_the_uv_pass():
    source = (Path(preview_lib.__file__).with_name("blender_render.py")).read_text(encoding="utf-8")
    assert '"front_uv"' in source and "default_value = 0.5" in source


def test_render_player_reports_a_missing_mesh_without_raising(tmp_path):
    out = tmp_path / "renders" / "front.png"

    def boom(*_args):  # a bad input must be caught before the renderer runs
        raise AssertionError("the renderer must not run for a missing mesh")

    result = preview_lib.render_player(tmp_path / "absent.fbx", _png(tmp_path / "color.png"), out,
                                       renderer=boom)
    assert result["ok"] is False and "mesh not found" in result["error"]
    assert not out.exists()


# --- render_cohort --------------------------------------------------------------------------------

def test_render_cohort_one_row_and_one_png_per_player_per_view(tmp_path):
    calls: list = []
    mesh = _mesh(tmp_path / "base" / "mesh.fbx")
    rows = [
        _player(101, "Keith Abney", headshot=_png(tmp_path / "hs101.png", 64, 64),
                color_png=_png(tmp_path / "painted" / "Person101_101.png"), mesh_fbx=mesh),
        _player(102, "Dante Moore", headshot=_png(tmp_path / "hs102.png", 64, 64),
                color_png=_png(tmp_path / "painted" / "Person102_102.png"), mesh_fbx=mesh),
    ]
    out_dir = tmp_path / "preview"

    results = preview_lib.render_cohort(rows, out_dir, size=768, renderer=_fake_renderer(calls))

    assert len(results) == 2 * VIEW_COUNT
    assert [(row["player_id"], row["view"]) for row in results] == [
        (101, "front"), (101, "three_quarter"), (101, "side"),
        (102, "front"), (102, "three_quarter"), (102, "side"),
    ]
    assert all(row["ok"] is True and row["error"] is None for row in results)
    assert len(calls) == 2 * VIEW_COUNT
    assert {call["size"] for call in calls} == {768}
    assert [call["view"] for call in calls] == [view for _ in rows for view in preview_lib.VIEWS]

    written = [Path(row["out"]) for row in results]
    assert len(set(written)) == len(written), "one output path per player per view"
    for path in written:
        assert path.is_file() and _png_size(path) == (16, 16)
        assert path.parent.name in {"Person101_101", "Person102_102"}


def test_render_cohort_reports_a_missing_blender_per_player_without_raising(tmp_path, monkeypatch):
    monkeypatch.delenv(preview_lib.BLENDER_ENV, raising=False)
    monkeypatch.setattr(preview_lib.shutil, "which", lambda _name: None)
    monkeypatch.setattr(preview_lib, "BLENDER_FALLBACKS", ())  # no Windows install either
    mesh = _mesh(tmp_path / "base" / "mesh.fbx")
    rows = [
        _player(101, "Keith Abney", headshot=_png(tmp_path / "hs101.png"),
                color_png=_png(tmp_path / "painted" / "Person101_101.png"), mesh_fbx=mesh),
        _player(102, "Dante Moore", headshot=_png(tmp_path / "hs102.png"),
                color_png=_png(tmp_path / "painted" / "Person102_102.png"), mesh_fbx=mesh),
    ]
    out_dir = tmp_path / "preview"

    single = preview_lib.render_player(mesh, rows[0]["color_png"], out_dir / "one.png")
    assert single["ok"] is False and single["error"] == "blender not installed"

    results = preview_lib.render_cohort(rows, out_dir)  # default renderer, no Blender
    assert len(results) == 2 * VIEW_COUNT
    assert all(row["ok"] is False for row in results)
    assert all(row["error"] == "blender not installed" for row in results)
    assert not any(Path(row["out"]).exists() for row in results)


def test_render_cohort_names_a_missing_mesh_or_painted_texture_and_continues(tmp_path):
    calls: list = []
    mesh = _mesh(tmp_path / "base" / "mesh.fbx")
    rows = [
        _player(101, "Keith Abney", headshot=_png(tmp_path / "hs101.png"),
                color_png=_png(tmp_path / "painted" / "Person101_101.png"), mesh_fbx=mesh),
        _player(102, "Dante Moore", headshot=_png(tmp_path / "hs102.png"),
                color_png=_png(tmp_path / "painted" / "Person102_102.png")),      # no mesh_fbx
        _player(103, "Arch Manning", headshot=_png(tmp_path / "hs103.png"), mesh_fbx=mesh),  # no paint
    ]

    results = preview_lib.render_cohort(rows, tmp_path / "preview", renderer=_fake_renderer(calls))

    by_player: dict[int, list[dict]] = {}
    for row in results:
        by_player.setdefault(row["player_id"], []).append(row)
    assert len(results) == 3 * VIEW_COUNT
    assert all(row["ok"] for row in by_player[101])
    assert [row["ok"] for row in by_player[102]] == [False] * VIEW_COUNT
    assert all("mesh_fbx" in row["error"] for row in by_player[102])
    assert [row["ok"] for row in by_player[103]] == [False] * VIEW_COUNT
    assert all("painted" in row["error"] for row in by_player[103])
    assert len(calls) == VIEW_COUNT, "only the player with a mesh and a texture is rendered"


# --- review.html ----------------------------------------------------------------------------------

def _srcs(text: str) -> list[str]:
    return re.findall(r'<img [^>]*src="([^"]+)"', text)


def test_review_html_has_one_row_per_player_and_references_every_existing_image(tmp_path):
    calls: list = []
    mesh = _mesh(tmp_path / "base" / "mesh.fbx")
    headshot = _png(tmp_path / "heads" / "101.png", 64, 64, (212, 168, 140))
    screenshot = _png(tmp_path / "in_game" / "101.png", 64, 64, (180, 140, 120))
    rows = [
        _player(101, "Keith Abney", headshot=headshot,
                color_png=_png(tmp_path / "painted" / "Person101_101.png"), mesh_fbx=mesh),
        _player(102, "Dante Moore", headshot=_png(tmp_path / "heads" / "102.png")),  # no mesh
    ]
    rows[0]["screenshot"] = str(screenshot)
    rows[0]["cosine"] = 0.6217
    rendered = preview_lib.render_cohort(rows, tmp_path / "preview", renderer=_fake_renderer(calls))
    out_html = tmp_path / "review.html"

    preview_lib.write_review(rendered, out_html, "pilot")

    text = out_html.read_text(encoding="utf-8")
    assert text.count('data-player-id="') == 2, "exactly one row per player"
    assert text.count('<tr class="player"') == 2
    assert "<script" not in text.lower(), "no JavaScript in the review sheet"

    referenced = {(out_html.parent / unquote(src)).resolve() for src in _srcs(text)}
    for src in _srcs(text):
        resolved = (out_html.parent / unquote(src)).resolve()
        assert resolved.is_file(), f"review references a missing image: {src}"
    written = [Path(row["out"]) for row in rendered if row["ok"]]
    existing = {path.resolve() for path in [headshot, screenshot, *written]}
    assert existing <= referenced, "every image that exists is on the page"
    assert {Path(row["out"]).resolve() for row in rendered if row["ok"]} <= referenced

    assert "0.622" in text or "0.62" in text, "the QA cosine is shown"
    assert "no mesh_fbx" in text, "the failed render's reason is shown as a placeholder"


def test_review_html_reports_a_missing_blender_in_words(tmp_path):
    mesh = _mesh(tmp_path / "base" / "mesh.fbx")
    rows = [_player(101, "Keith Abney", headshot=_png(tmp_path / "hs101.png"),
                    color_png=_png(tmp_path / "painted" / "Person101_101.png"), mesh_fbx=mesh)]
    failed = [{**row, "view": view, "out": str(tmp_path / "preview" / "none.png"),
               "ok": False, "error": "blender not installed"}
              for row in rows for view in preview_lib.VIEWS]
    out_html = tmp_path / "review" / "review.html"

    preview_lib.write_review(failed, out_html, "pilot")

    text = out_html.read_text(encoding="utf-8")
    assert "Blender is not installed" in text
    assert text.count('data-player-id="') == 1
    assert text.count("<img") == 2, "only the headshot and the painted texture are referenced"


# --- CLI ------------------------------------------------------------------------------------------

def _cli_fixture(tmp_path: Path, *, with_mesh: bool = True) -> dict:
    library = tmp_path / "library"
    _library(library, with_mesh=with_mesh)
    painted = tmp_path / "painted"
    _png(painted / "AbneyKeith_101.png")
    headshot = _png(tmp_path / "heads" / "101.png", 64, 64)
    cohort_path = _cohort(tmp_path, [
        {"player_id": 101, "name": "Keith Abney", "headshot": str(headshot),
         "base_asset": "gen_2_N_N_001"},
        {"player_id": 102, "name": "Dante Moore", "headshot": str(headshot),
         "base_asset": "gen_2_N_N_001"},
    ])
    _png(painted / "MooreDante_102.png")
    return {
        "library": library,
        "painted": painted,
        "cohort": cohort_path,
        "out": tmp_path / "preview",
        "review": tmp_path / "review.html",
        "manifest": tmp_path / "manifest.json",
    }


def test_preview_dry_run_plans_every_render_and_writes_nothing(tmp_path):
    fixture = _cli_fixture(tmp_path)

    def boom(*_args):  # a dry run must never reach the renderer
        raise AssertionError("renderer called during --dry-run")

    summary = build_cli.preview_cohort(
        fixture["cohort"], out_dir=fixture["out"], dry_run=True,
        painted_dir=fixture["painted"], library=fixture["library"],
        manifest_path=fixture["manifest"], review_path=fixture["review"], renderer=boom,
    )

    assert summary["dry_run"] is True and summary["review_written"] is False
    assert summary["count"] == 2 and summary["renders"] == 2 * VIEW_COUNT
    assert summary["planned"] == 2 * VIEW_COUNT and summary["failed"] == 0
    assert summary["missing_mesh"] == []
    assert [render["view"] for render in summary["players"][0]["renders"]] == list(preview_lib.VIEWS)
    assert not fixture["out"].exists(), "a dry run writes no renders"
    assert not fixture["review"].exists(), "a dry run writes no review sheet"


def test_preview_dry_run_cli_prints_the_plan(tmp_path):
    fixture = _cli_fixture(tmp_path)
    proc = subprocess.run(
        [sys.executable, "-m", "tools.facescan_build", "preview",
         "--cohort", str(fixture["cohort"]), "--dry-run",
         "--out-dir", str(fixture["out"]), "--review", str(fixture["review"]),
         "--painted-dir", str(fixture["painted"]), "--library", str(fixture["library"]),
         "--manifest", str(fixture["manifest"])],
        cwd=ROOT, capture_output=True, text=True,
    )

    assert proc.returncode == 0, proc.stderr
    assert "facescan preview" in proc.stdout and "three_quarter" in proc.stdout
    assert "review.html" in proc.stdout
    summary = json.loads(proc.stdout[proc.stdout.index("\n{"):])
    assert summary["command"] == "preview" and summary["dry_run"] is True
    assert summary["renders"] == 2 * VIEW_COUNT
    assert not fixture["out"].exists() and not fixture["review"].exists()


def test_preview_cli_writes_a_review_with_one_row_per_player(tmp_path, monkeypatch):
    """The whole CLI path, but with the fake adapter standing in for Blender."""
    fixture = _cli_fixture(tmp_path)
    calls: list = []
    monkeypatch.setattr(preview_lib, "blender_renderer", _fake_renderer(calls))
    monkeypatch.setattr(preview_lib, "blender_executable", lambda: "/fake/blender")

    summary = build_cli.preview_cohort(
        fixture["cohort"], out_dir=fixture["out"], size=256,
        painted_dir=fixture["painted"], library=fixture["library"],
        manifest_path=fixture["manifest"], review_path=fixture["review"],
    )

    assert summary["ok"] is True, summary
    assert summary["rendered"] == 2 * VIEW_COUNT and summary["failed"] == 0
    assert len(calls) == 2 * VIEW_COUNT
    assert fixture["review"].is_file()
    text = fixture["review"].read_text(encoding="utf-8")
    assert text.count('data-player-id="') == 2
    written = sorted(fixture["out"].rglob("*.png"))
    assert len(written) == 2 * VIEW_COUNT
    assert all(_png_size(path) == (16, 16) for path in written)


def test_preview_of_a_cohort_with_no_base_meshes_reports_each_player(tmp_path, monkeypatch):
    fixture = _cli_fixture(tmp_path, with_mesh=False)
    monkeypatch.setattr(preview_lib, "blender_executable", lambda: "/fake/blender")

    def boom(*_args):
        raise AssertionError("no renderer call without a mesh")

    summary = build_cli.preview_cohort(
        fixture["cohort"], dry_run=False, painted_dir=fixture["painted"],
        library=fixture["library"], manifest_path=fixture["manifest"],
        out_dir=fixture["out"], review_path=fixture["review"], renderer=boom,
    )

    assert summary["ok"] is False
    assert summary["failed"] == 2 * VIEW_COUNT
    assert summary["missing_mesh"] == ["Keith Abney", "Dante Moore"]
    assert fixture["review"].is_file(), "the review sheet still writes, with placeholders"
    assert "no mesh_fbx" in fixture["review"].read_text(encoding="utf-8")


def test_preview_cli_exits_2_on_a_missing_cohort(tmp_path):
    proc = subprocess.run(
        [sys.executable, "-m", "tools.facescan_build", "preview",
         "--cohort", str(tmp_path / "absent.json"), "--dry-run"],
        cwd=ROOT, capture_output=True, text=True,
    )

    assert proc.returncode == 2, proc.stderr
    summary = json.loads(proc.stdout)
    assert summary["ok"] is False and summary["bad_cohort"] is True
    assert "cannot read cohort" in summary["error"]


def test_preview_manifest_painted_path_is_used_when_present(tmp_path):
    """A painted PNG recorded in the manifest wins over the default painted folder."""
    fixture = _cli_fixture(tmp_path)
    elsewhere = _png(tmp_path / "elsewhere" / "painted.png")
    cohort = build_cli.cohort_lib.load_cohort(fixture["cohort"])
    manifest_lib.write_manifest(fixture["manifest"], cohort, [
        {"player_id": 101, "asset_name": "AbneyKeith_101", "base_asset": "gen_2_N_N_001",
         "color_png": str(elsewhere), "png_sha256": "a" * 64, "mod": None, "resources": None,
         "ok": True, "error": None},
    ])

    summary = build_cli.preview_cohort(
        fixture["cohort"], dry_run=True, painted_dir=fixture["painted"],
        library=fixture["library"], manifest_path=fixture["manifest"],
        out_dir=fixture["out"], review_path=fixture["review"],
    )

    painted = {player["player_id"]: player["painted"] for player in summary["players"]}
    assert painted[101] == str(elsewhere)
    assert painted[102] == str(fixture["painted"] / "MooreDante_102.png")
    assert summary["missing_painted"] == []


def test_blender_falls_back_to_a_windows_install(tmp_path, monkeypatch):
    """A Blender that is not on PATH is still found where this machine keeps it (WSL -> /mnt/c)."""
    monkeypatch.delenv(preview_lib.BLENDER_ENV, raising=False)
    monkeypatch.setattr(preview_lib.shutil, "which", lambda _name: None)
    fake = tmp_path / "blender-9.9" / "blender.exe"
    fake.parent.mkdir(parents=True)
    fake.write_bytes(b"MZ")
    monkeypatch.setattr(preview_lib, "BLENDER_FALLBACKS", (str(tmp_path / "blender-*" / "blender.exe"),))

    assert preview_lib.blender_executable() == str(fake)

    monkeypatch.setattr(preview_lib, "BLENDER_FALLBACKS", ())
    assert preview_lib.blender_executable() is None


def test_a_windows_blender_gets_windows_paths(tmp_path, monkeypatch):
    """A .exe under /mnt/c cannot open a WSL path: the script and the three files are converted."""
    seen = {}

    class Done:
        returncode = 0

    def fake_run(command, **kwargs):
        seen["command"] = list(command)
        out.write_bytes(b"\x89PNG")   # the adapter then sees a file where it asked for one
        return Done()

    monkeypatch.setenv(preview_lib.BLENDER_ENV, "/mnt/c/fake/blender.exe")
    monkeypatch.setattr(preview_lib.shutil, "which", lambda name: name)
    monkeypatch.setattr(preview_lib, "_to_windows", lambda p: "C:\\mu\\" + str(p).rsplit("/", 1)[-1])
    monkeypatch.setattr(preview_lib.subprocess, "run", fake_run)

    out = tmp_path / "out.png"
    result = preview_lib.blender_renderer(tmp_path / "m.fbx", tmp_path / "c.png", out, 512, "front")

    assert result["ok"] is True
    command = seen["command"]
    assert command[3] == "C:\\mu\\blender_render.py"
    assert command[5] == "C:\\mu\\m.fbx"
    assert command[6] == "C:\\mu\\c.png"
    assert command[7] == "C:\\mu\\out.png"
    assert command[8:] == ["512", "front"]


def test_to_windows_errors_and_passthrough(tmp_path, monkeypatch):
    """_to_windows passes Windows paths through and raises cleanly on wslpath failure."""
    assert preview_lib._to_windows("C:\\mu\\out.png") == "C:\\mu\\out.png"

    def raise_fnf(*args, **kwargs):
        raise FileNotFoundError("wslpath")

    monkeypatch.setattr(preview_lib.subprocess, "run", raise_fnf)
    with pytest.raises(RuntimeError, match="wslpath -w failed"):
        preview_lib._to_windows("/home/user/out.png")

    class FailProc:
        returncode = 1
        stdout = ""
        stderr = "bad path"

    monkeypatch.setattr(preview_lib.subprocess, "run", lambda *a, **kw: FailProc())
    with pytest.raises(RuntimeError, match="bad path"):
        preview_lib._to_windows("/home/user/out.png")

    def raise_timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd="wslpath", timeout=30)

    monkeypatch.setattr(preview_lib.subprocess, "run", raise_timeout)
    with pytest.raises(RuntimeError, match="wslpath -w failed"):
        preview_lib._to_windows("/home/user/out.png")

    monkeypatch.setenv(preview_lib.BLENDER_ENV, "/mnt/c/fake/blender.exe")
    monkeypatch.setattr(preview_lib.shutil, "which", lambda name: name)
    res = preview_lib.blender_renderer(tmp_path / "m.fbx", tmp_path / "c.png", tmp_path / "sub" / "out.png")
    assert res["ok"] is False
    assert "wslpath -w failed" in res["error"]


def test_blender_executable_explicit_env_ignores_fallbacks(tmp_path, monkeypatch):
    """Explicit MU_BLENDER never falls back to BLENDER_FALLBACKS."""
    fallback = tmp_path / "blender.exe"
    fallback.write_bytes(b"")
    monkeypatch.setattr(preview_lib, "BLENDER_FALLBACKS", (str(fallback),))
    monkeypatch.setattr(preview_lib.shutil, "which", lambda name: None)
    monkeypatch.setenv(preview_lib.BLENDER_ENV, "/nonexistent/blender")

    assert preview_lib.blender_executable() is None

    class OkProc:
        returncode = 0
        stdout = "/mnt/c/Blender/blender.exe\n"
        stderr = ""

    monkeypatch.setenv(preview_lib.BLENDER_ENV, "C:\\Blender\\blender.exe")
    monkeypatch.setattr(preview_lib.subprocess, "run", lambda *a, **kw: OkProc())
    monkeypatch.setattr(preview_lib.shutil, "which", lambda name: name if name == "/mnt/c/Blender/blender.exe" else None)
    assert preview_lib.blender_executable() == "/mnt/c/Blender/blender.exe"


# --- blender_render -------------------------------------------------------------------------------

def _install_fake_blender(monkeypatch, scene_objects, out_path: Path):
    """Minimal fake `bpy` + `mathutils` so `blender_render.main()` runs offline without Blender."""
    import types

    class FakeVector:
        def __init__(self, coords=(0.0, 0.0, 0.0)):
            self.x, self.y, self.z = (float(c) for c in coords)

        def __add__(self, other):
            return FakeVector((self.x + other.x, self.y + other.y, self.z + other.z))

        def __sub__(self, other):
            return FakeVector((self.x - other.x, self.y - other.y, self.z - other.z))

        def __truediv__(self, scalar):
            return FakeVector((self.x / scalar, self.y / scalar, self.z / scalar))

        def to_track_quat(self, *_args):
            return types.SimpleNamespace(to_euler=lambda: (0.0, 0.0, 0.0))

    class FakeMatrix:
        def __init__(self, scale=1.0):
            self.scale = scale

        def __matmul__(self, vec):
            return FakeVector((vec.x * self.scale, vec.y * self.scale, vec.z * self.scale))

    class FakeSocket:
        def __init__(self, name):
            self.name = name
            self.default_value = None

    class FakeSockets(dict):
        """Name or index lookup, like bpy's socket collections; a missing name is created."""

        def __getitem__(self, key):
            if isinstance(key, int):
                while len(self) <= key:
                    dict.__setitem__(self, f"#{len(self)}", FakeSocket(f"#{len(self)}"))
                return list(self.values())[key]
            if key not in self:
                dict.__setitem__(self, key, FakeSocket(key))
            return dict.__getitem__(self, key)

    class FakeRampElement:
        def __init__(self, position):
            self.position = position
            self.color = None

    class FakeRampElements(list):
        def new(self, position):
            element = FakeRampElement(position)
            self.append(element)
            return element

    class FakeNode:
        def __init__(self, bl_type):
            self.type = "BSDF_PRINCIPLED" if "Principled" in bl_type else (
                "TEX_IMAGE" if "TexImage" in bl_type else bl_type
            )
            self.image = None
            self.operation = None
            self.inputs = FakeSockets({"Base Color": FakeSocket("Base Color"),
                                       "Roughness": FakeSocket("Roughness"),
                                       "Metallic": FakeSocket("Metallic"),
                                       "Surface": FakeSocket("Surface")})
            self.outputs = FakeSockets({"BSDF": FakeSocket("BSDF"), "Color": FakeSocket("Color")})
            if "ValToRGB" in bl_type:
                self.color_ramp = types.SimpleNamespace(
                    elements=FakeRampElements([FakeRampElement(0.0), FakeRampElement(1.0)]))

    class FakeNodes(list):
        def new(self, bl_type):
            node = FakeNode(bl_type)
            self.append(node)
            return node

        def get(self, name):
            return next((n for n in self if getattr(n, "name", None) == name), None)

    class FakeLinks(list):
        def new(self, src, dst):
            self.append((src, dst))

    class FakeMaterial:
        def __init__(self, name):
            self.name = name
            self.use_nodes = False
            self.node_tree = types.SimpleNamespace(nodes=FakeNodes(), links=FakeLinks())

    class FakeObj:
        def __init__(self, name, obj_type="MESH", bound_box=None, scale=1.0, data=None):
            self.name = name
            self.type = obj_type
            self.bound_box = bound_box or [
                (0, 0, 0), (1, 0, 0), (0, 1, 0), (1, 1, 0),
                (0, 0, 1), (1, 0, 1), (0, 1, 1), (1, 1, 1),
            ]
            self.matrix_world = FakeMatrix(scale=scale)
            self.hide_render = False
            self.location = FakeVector()
            self.rotation_euler = (0.0, 0.0, 0.0)
            self.data = data if data is not None else types.SimpleNamespace(materials=[])

    state = {"view_layer_updates": 0, "cameras": [], "materials": []}
    scene_objs = [FakeObj(**spec) for spec in scene_objects]

    class FakeCollectionObjs:
        def link(self, obj):
            scene_objs.append(obj)

    scene = types.SimpleNamespace(
        objects=scene_objs,
        collection=types.SimpleNamespace(objects=FakeCollectionObjs()),
        camera=None,
        world=None,
        render=types.SimpleNamespace(
            engine="CYCLES", resolution_x=0, resolution_y=0, resolution_percentage=0,
            film_transparent=True, filepath="",
            image_settings=types.SimpleNamespace(file_format="", color_mode=""),
        ),
        cycles=types.SimpleNamespace(device="", samples=0),
        view_settings=types.SimpleNamespace(view_transform=""),
    )

    def new_camera(name):
        cam = types.SimpleNamespace(name=name, lens=0.0, clip_start=0.1, clip_end=100.0)
        state["cameras"].append(cam)
        return cam

    def new_material(name):
        mat = FakeMaterial(name)
        state["materials"].append(mat)
        return mat

    def render_op(write_still=False):
        if write_still:
            _png(out_path, 8, 8)

    def update_view_layer():
        state["view_layer_updates"] += 1

    fake_bpy = types.ModuleType("bpy")
    fake_bpy.context = types.SimpleNamespace(
        scene=scene,
        view_layer=types.SimpleNamespace(update=update_view_layer),
    )
    fake_bpy.ops = types.SimpleNamespace(
        wm=types.SimpleNamespace(read_factory_settings=lambda **_kw: None),
        import_scene=types.SimpleNamespace(fbx=lambda **_kw: None),
        render=types.SimpleNamespace(render=render_op),
    )
    fake_bpy.data = types.SimpleNamespace(
        images=types.SimpleNamespace(load=lambda path, **_kw: types.SimpleNamespace(
            filepath=path, colorspace_settings=types.SimpleNamespace(name="")
        )),
        cameras=types.SimpleNamespace(new=new_camera),
        lights=types.SimpleNamespace(new=lambda name, kind: types.SimpleNamespace(name=name, type=kind, energy=0.0)),
        worlds=types.SimpleNamespace(new=lambda name: FakeMaterial(name)),
        materials=types.SimpleNamespace(new=new_material),
        objects=types.SimpleNamespace(new=lambda name, data: FakeObj(name, obj_type="CAMERA", data=data)),
    )

    fake_mathutils = types.ModuleType("mathutils")
    fake_mathutils.Vector = FakeVector

    monkeypatch.setitem(sys.modules, "bpy", fake_bpy)
    monkeypatch.setitem(sys.modules, "mathutils", fake_mathutils)
    return scene_objs, state


def test_blender_render_handles_frostbite_scale_and_filters_lod0_and_head_meshes(tmp_path, monkeypatch):
    from headshots.facescan import blender_render

    mesh = _mesh(tmp_path / "head.fbx")
    color = _png(tmp_path / "painted.png")
    out = tmp_path / "out.png"

    # Simulate Frostbite export-mesh scale=0.01 (~[0.002, 0.002, 0.004]) plus LOD1 and accessories.
    head_box = [(-0.1, -0.1, 0.0), (0.1, 0.1, 0.4)]
    huge_accessory_box = [(-50.0, -50.0, -50.0), (50.0, 50.0, 50.0)]
    objs, state = _install_fake_blender(
        monkeypatch,
        [
            {"name": "gen_2_head_lod.000", "bound_box": head_box, "scale": 0.01},
            {"name": "gen_2_eyes_lod.000", "bound_box": head_box, "scale": 0.01},
            {"name": "gen_2_earrings_lod.000", "bound_box": huge_accessory_box, "scale": 0.01},
            {"name": "gen_2_head_lod.001", "bound_box": huge_accessory_box, "scale": 0.01},
        ],
        out,
    )
    monkeypatch.setattr(sys, "argv", ["blender", "-b", "-P", "blender_render.py", "--",
                                     str(mesh), str(color), str(out), "128", "front"])

    blender_render.main()

    assert out.is_file()
    assert state["view_layer_updates"] == 1
    by_name = {o.name: o for o in objs}
    assert by_name["gen_2_head_lod.000"].hide_render is False
    assert by_name["gen_2_eyes_lod.000"].hide_render is False
    assert by_name["gen_2_earrings_lod.000"].hide_render is True
    assert by_name["gen_2_head_lod.001"].hide_render is True

    # Painted texture went ONLY to head_objs; eyes got pale neutral cornea material.
    head_mat = by_name["gen_2_head_lod.000"].data.materials[0]
    eye_mat = by_name["gen_2_eyes_lod.000"].data.materials[0]
    assert head_mat.name == "mu_facescan_paint"
    assert eye_mat.name == "mu_facescan_cornea"
    eye_bsdf = next(n for n in eye_mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    assert eye_bsdf.inputs["Base Color"].default_value == blender_render.SCLERA
    # The iris is live (M-2564 F5): a colour ramp keyed on the eye's facing feeds the base colour,
    # with stops sclera -> iris -> pupil at the measured cosines.
    ramp = next(n for n in eye_mat.node_tree.nodes if n.type == "ShaderNodeValToRGB")
    assert (ramp.outputs["Color"], eye_bsdf.inputs["Base Color"]) in eye_mat.node_tree.links
    stops = [(round(e.position, 4), e.color) for e in ramp.color_ramp.elements]
    assert (blender_render.IRIS_COS, blender_render.IRIS) in stops
    assert (blender_render.PUPIL_COS, blender_render.PUPIL) in stops
    facing = next(n for n in eye_mat.node_tree.nodes if n.type == "ShaderNodeVectorMath")
    assert facing.operation == "DOT_PRODUCT" and facing.inputs[1].default_value == blender_render.EYE_FORWARD
    assert eye_bsdf.inputs["Roughness"].default_value == 0.25

    # Camera framed on head_objs (~0.004 height -> distance ~0.0088) and clip_start < 0.001!
    cam = state["cameras"][0]
    assert cam.clip_start == pytest.approx(0.004 * 2.2 * 0.01, rel=1e-4)
    assert cam.clip_start < 0.001
    assert cam.clip_end >= 1000.0


def test_blender_render_falls_back_when_no_lod0_or_head_naming_exists(tmp_path, monkeypatch):
    from headshots.facescan import blender_render

    mesh = _mesh(tmp_path / "synthetic.fbx")
    color = _png(tmp_path / "painted.png")
    out = tmp_path / "out.png"

    objs, state = _install_fake_blender(
        monkeypatch,
        [{"name": "Cube", "scale": 1.0}],
        out,
    )
    monkeypatch.setattr(sys, "argv", ["blender", "-b", "-P", "blender_render.py", "--",
                                     str(mesh), str(color), str(out), "128", "front"])

    blender_render.main()

    assert objs[0].hide_render is False
    assert objs[0].data.materials[0].name == "mu_facescan_paint"
    cam = state["cameras"][0]
    assert cam.clip_start == pytest.approx(0.01)
    assert cam.clip_end == pytest.approx(1000.0)
