"""Off-Madden previews: renders of the painted texture on the base head, and the review sheet.

Tier T's cheapest three review levels are the flat painted PNG, a render of that PNG on the real base
head, and the in-game screenshot (`CYBERFACE_TIER_T_PLAN.md` §2.8). This module owns the middle one
and the page that shows all three: `render_player`/`render_cohort` run Blender headless through an
injectable renderer, and `write_review` writes one self-contained `review.html` beside the images.

Blender is optional by design. It is not installed on this machine yet (checked 2026-11-13), so a
missing `blender` is a per-player failure with the message `blender not installed`: the cohort still
runs, every player keeps his row, and the review sheet still writes with placeholders in the render
column. The renderer is injected for tests; the default one shells out to
`blender -b -P blender_render.py -- <mesh.fbx> <color.png> <out.png> <size> <view>`.

Nothing here touches a database, a save, the harness or a network, and no function raises on a
missing render input: a bad player is a row, not a crashed run.

**A render is not evidence** (plan risk R9): Blender's material and lighting are not Madden's, so a
render can flatter a bad warp or damn a good one. The previews triage; the in-game screenshot accepts.
"""
from __future__ import annotations

import glob
import html
import os
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence
from urllib.parse import quote

from . import cohort as cohort_lib
from .base_heads import FacescanError

#: The three camera angles `blender_render.py` knows, cheapest-first as the review sheet shows them.
VIEWS: tuple[str, ...] = ("front", "three_quarter", "side")
#: Every view `render_player` accepts: the review views plus `front_uv`, the texture-coordinate pass
#: `project.py` back-projects through (not a review image, so it is never in a cohort's views).
RENDER_VIEWS: tuple[str, ...] = VIEWS + ("front_uv",)
VIEW_LABELS = {"front": "Front", "three_quarter": "Three-quarter", "side": "Side"}
#: The script Blender runs; resolved beside this module so a moved checkout still works.
BLENDER_RENDER = Path(__file__).resolve().with_name("blender_render.py")
#: `MU_BLENDER` names the executable when it is not on `PATH` (a Windows Blender install, say).
BLENDER_ENV = "MU_BLENDER"
DEFAULT_BLENDER = "blender"
#: Where a Windows Blender usually is, as WSL paths; tried in order after `MU_BLENDER` and `PATH`.
BLENDER_FALLBACKS = (
    "/mnt/c/Madden27Modding/blender-*/blender.exe",
    "/mnt/c/Program Files/Blender Foundation/Blender */blender.exe",
    "/mnt/c/Program Files/Blender Foundation/Blender/blender.exe",
)
BLENDER_TIMEOUT_S = 900
#: `renderer(mesh_fbx, color_png, out_png, size, view) -> {ok, error}`; injected by tests.
RenderAdapter = Callable[..., Any]


# --- renderer -------------------------------------------------------------------------------------

def _is_windows_path(text: str) -> bool:
    return (len(text) >= 2 and text[1] == ":" and text[0].isalpha()) or text.startswith("\\\\")


def blender_executable() -> str | None:
    """The Blender executable: `MU_BLENDER`, then `PATH`, then the usual Windows installs.

    Blender is a Windows program on this machine, so a WSL run reaches it through `/mnt/c`; the
    search below means an install under `C:\\Madden27Modding` or `Program Files` works with no
    environment at all. Returns None when nothing is found: the render then fails per player.
    """
    env_val = os.environ.get(BLENDER_ENV, "").strip()
    if env_val:
        if _is_windows_path(env_val):
            try:
                out = subprocess.run(["wslpath", "-u", env_val], capture_output=True, text=True, timeout=30)
                if out.returncode == 0 and out.stdout.strip():
                    env_val = out.stdout.strip()
                else:
                    return None
            except (OSError, subprocess.SubprocessError):
                return None
        return shutil.which(env_val)
    found = shutil.which(DEFAULT_BLENDER)
    if found:
        return found
    for pattern in BLENDER_FALLBACKS:
        matches = sorted(glob.glob(pattern))
        if matches:
            return matches[-1]
    return None


def _to_windows(path: Any) -> str:
    """A Windows path for a Windows Blender. WSL paths mean nothing to a `/mnt/c` executable."""
    text = str(path)
    if _is_windows_path(text):
        return text
    try:
        out = subprocess.run(["wslpath", "-w", text], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError(f"wslpath -w failed for {text}: {exc}") from exc
    if out.returncode == 0 and out.stdout.strip():
        return out.stdout.strip()
    detail = (out.stderr or out.stdout or "").strip() or f"exit {out.returncode}"
    raise RuntimeError(f"wslpath -w failed for {text}: {detail}")


def _is_windows_program(executable: str) -> bool:
    lowered = executable.lower()
    return lowered.endswith(".exe") or lowered.startswith("/mnt/")


def blender_renderer(mesh_fbx: Any, color_png: Any, out_png: Any, size: int = 1024,
                     view: str = "front") -> dict:
    """The default adapter: one headless `blender -b -P` call. Never raises.

    Returns `{"ok", "error"}`. A missing executable is exactly `blender not installed`, so the CLI
    summary and the review sheet can name the one thing that would fill the render column.
    """
    executable = blender_executable()
    if not executable:
        return {"ok": False, "error": "blender not installed"}
    if not BLENDER_RENDER.is_file():
        return {"ok": False, "error": f"the Blender render script is missing: {BLENDER_RENDER}"}

    Path(str(out_png)).parent.mkdir(parents=True, exist_ok=True)
    if _is_windows_program(executable):
        try:
            script = _to_windows(BLENDER_RENDER)
            paths = [_to_windows(mesh_fbx), _to_windows(color_png), _to_windows(out_png)]
        except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
            return {"ok": False, "error": str(exc)}
    else:
        script = str(BLENDER_RENDER)
        paths = [str(mesh_fbx), str(color_png), str(out_png)]
    command = [executable, "-b", "-P", script, "--", *paths, str(int(size)), str(view)]
    try:
        proc = subprocess.run(command, capture_output=True, text=True, timeout=BLENDER_TIMEOUT_S)
    except FileNotFoundError:
        return {"ok": False, "error": "blender not installed"}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"blender timed out after {BLENDER_TIMEOUT_S} s"}
    except OSError as exc:
        return {"ok": False, "error": f"blender not installed ({exc})"}
    if proc.returncode != 0:
        detail = _tail(proc.stderr) or _tail(proc.stdout) or "no output"
        return {"ok": False, "error": f"blender exited {proc.returncode}: {detail}"}
    if not Path(str(out_png)).is_file():
        return {"ok": False, "error": f"blender wrote no {out_png}"}
    return {"ok": True, "error": None}


def _tail(text: Any, limit: int = 400) -> str:
    text = str(text or "").strip()
    return text[-limit:]


def render_player(mesh_fbx: Any, color_png: Any, out_png: Any, size: int = 1024,
                  view: str = "front", *, renderer: RenderAdapter | None = None) -> dict:
    """Render one view of one head, returning `{"ok", "out", "view", "error"}`.

    `renderer` is the injectable adapter; when omitted the default is the `blender` subprocess
    above. A missing mesh, painted texture, output path or Blender executable is a failed result
    with the reason and never an exception. `out` is the planned path even on failure, so a caller
    can record what would have been written.
    """
    view = str(view or "").strip()
    result: dict[str, Any] = {"ok": False, "out": None, "view": view, "error": None}

    if not out_png:
        result["error"] = "no output path"
        return result
    out = Path(str(out_png))
    result["out"] = str(out)

    mesh = _path(mesh_fbx)
    color = _path(color_png)
    if mesh is None:
        result["error"] = "no mesh_fbx: the base head's mesh has not been exported (plan R10)"
        return result
    if not mesh.is_file():
        result["error"] = f"mesh not found: {mesh}"
        return result
    if color is None:
        result["error"] = "no painted texture: run paint first"
        return result
    if not color.is_file():
        result["error"] = f"painted texture not found: {color}"
        return result
    if view not in RENDER_VIEWS:
        result["error"] = f"unknown view {view!r}: choose from {', '.join(RENDER_VIEWS)}"
        return result
    try:
        pixels = int(size)
    except (TypeError, ValueError):
        pixels = 0
    if pixels <= 0:
        result["error"] = f"size must be a positive number of pixels, got {size!r}"
        return result

    try:
        out.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        result["error"] = f"cannot create {out.parent}: {exc}"
        return result

    adapter = renderer or blender_renderer
    try:
        report = adapter(mesh, color, out, pixels, view)
    except Exception as exc:  # noqa: BLE001 - one bad render is a row, not a crashed cohort
        result["error"] = f"renderer failed: {type(exc).__name__}: {exc}"
        return result

    if isinstance(report, Mapping) and report.get("ok") is False:
        result["error"] = str(report.get("error") or "renderer reported failure")
        return result
    if report is False:
        result["error"] = "renderer reported failure"
        return result
    if not out.is_file():
        result["error"] = f"renderer reported success but wrote no {out}"
        return result
    result["ok"] = True
    return result


# --- cohort ---------------------------------------------------------------------------------------

def _path(value: Any) -> Path | None:
    if value in (None, ""):
        return None
    text = str(value).strip()
    return Path(text) if text else None


def _first_path(row: Mapping[str, Any], keys: Sequence[str]) -> Path | None:
    for key in keys:
        found = _path(row.get(key))
        if found is not None:
            return found
    return None


def _safe_name(text: Any) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", str(text or "")).strip("_")
    return cleaned or "player"


def _asset_name(row: Mapping[str, Any]) -> str:
    given = row.get("asset_name")
    if given not in (None, ""):
        return _safe_name(given)
    try:
        return _safe_name(cohort_lib.player_asset_name(row))
    except Exception:  # no name and no pgid: still one reviewable row
        player_id = row.get("player_id")
        return _safe_name(f"player_{player_id}" if player_id not in (None, "") else "player")


def _meta(row: Mapping[str, Any]) -> dict:
    """The per-player fields every render row and the review sheet carry."""
    return {
        "player_id": row.get("player_id"),
        "name": str(row.get("name") or ""),
        "asset_name": _asset_name(row),
        "base_asset": row.get("base_asset"),
        "headshot": str(row.get("headshot") or ""),
        "painted": str(_first_path(row, ("color_png", "painted", "painted_png")) or ""),
        "mesh_fbx": str(_first_path(row, ("mesh_fbx", "mesh")) or ""),
        "screenshot": str(row.get("screenshot") or ""),
        "cosine": row.get("cosine"),
    }


def _check_views(views: Sequence[str]) -> tuple[str, ...]:
    if isinstance(views, str):
        views = views.split(",")
    ordered = tuple(dict.fromkeys(str(view).strip() for view in views or () if str(view).strip()))
    if not ordered:
        raise FacescanError("preview needs at least one view")
    unknown = [view for view in ordered if view not in VIEWS]
    if unknown:
        raise FacescanError(
            f"unknown preview view(s) {', '.join(unknown)}: choose from {', '.join(VIEWS)}"
        )
    return ordered


def _targets(rows: Sequence[Mapping[str, Any]], out_dir: Path, views: Sequence[str],
             size: int):
    """`(meta, view, out_path, error, mesh, painted, size)` for every player and view.

    `error` is the named reason this render cannot happen (no mesh, no painted PNG), or None when it
    can. Nothing here writes or renders, so `--dry-run` and a real run plan the identical paths.
    """
    for player in rows or ():
        if not isinstance(player, Mapping):
            continue
        meta = _meta(player)
        mesh = _path(player.get("mesh_fbx")) or _path(player.get("mesh"))
        painted = _first_path(player, ("color_png", "painted", "painted_png"))
        error = None
        if mesh is None:
            error = "no mesh_fbx: the base head's mesh has not been exported (plan R10)"
        elif not mesh.is_file():
            error = f"mesh not found: {mesh}"
        elif painted is None:
            error = "no painted texture: run paint first"
        elif not painted.is_file():
            error = f"painted texture not found: {painted}"
        for view in views:
            out = Path(out_dir) / meta["asset_name"] / f"{view}.png"
            yield meta, view, out, error, mesh, painted, int(size)


def plan_cohort(rows: Sequence[Mapping[str, Any]], out_dir: Any,
                views: Sequence[str] = VIEWS, size: int = 1024) -> list[dict]:
    """The rows `render_cohort` would produce, without running a renderer (`--dry-run`).

    One row per player per view with the planned `out` path, `ok` true when it *would* render, and
    the named `error` otherwise.
    """
    planned = []
    for meta, view, out, error, _mesh, _painted, _size in _targets(rows, Path(out_dir),
                                                                   _check_views(views), size):
        planned.append({**meta, "view": view, "out": str(out), "ok": error is None, "error": error})
    return planned


def render_cohort(rows: Sequence[Mapping[str, Any]], out_dir: Any,
                  views: Sequence[str] = VIEWS, size: int = 1024,
                  renderer: RenderAdapter | None = None) -> list[dict]:
    """Render every player's head from every view; one row per player per view.

    A player with no `mesh_fbx` (the spike has not exported a base mesh yet, plan R10) or no painted
    PNG gets `ok: false` and the named reason, and the other players still render — the run never
    stops on one player. Each row also carries his headshot, painted PNG and any QA screenshot and
    cosine, which is exactly what `write_review` needs.
    """
    pixels = int(size)
    results: list[dict] = []
    for meta, view, out, error, mesh, painted, _size in _targets(rows, Path(out_dir),
                                                                 _check_views(views), pixels):
        row = {**meta, "view": view, "out": str(out), "ok": False, "error": error}
        if error is None:
            rendered = render_player(mesh, painted, out, size=pixels, view=view, renderer=renderer)
            row["ok"] = bool(rendered.get("ok"))
            row["error"] = rendered.get("error")
        results.append(row)
    return results


# --- review sheet ---------------------------------------------------------------------------------

def _relative_url(path: Path, base_dir: Path) -> str:
    """An image `src` relative to the review sheet, percent-encoded but otherwise untouched."""
    try:
        relative = os.path.relpath(str(path), str(base_dir))
    except ValueError:  # a different drive on Windows: an absolute file URL is still openable
        relative = str(path)
    return quote(Path(relative).as_posix(), safe="/._-")


def _placeholder(reason: Any, *, css: str = "") -> str:
    classes = "placeholder" + (f" {css}" if css else "")
    return f'<div class="{classes}">{html.escape(str(reason or "not rendered"))}</div>'


def _figure(path: Path, base_dir: Path, caption: str) -> str:
    src = html.escape(_relative_url(path, base_dir), quote=True)
    label = html.escape(caption or path.name)
    return (f'<figure><img src="{src}" alt="{label}" loading="lazy">'
            f"<figcaption>{label}</figcaption></figure>")


def _image_cell(out_dir: Path, value: Any, caption: str, missing: str) -> str:
    path = _path(value)
    if path is None:
        return _placeholder(missing)
    if not path.is_file():
        return _placeholder(f"{missing}: {path}")
    return _figure(path, out_dir, caption)


def _render_cell(renders: Mapping[str, Mapping[str, Any]], view: str, out_dir: Path) -> str:
    row = renders.get(view)
    if row is None:
        return _placeholder("no render row for this view")
    path = _path(row.get("out"))
    if row.get("ok") and path is not None and path.is_file():
        return _figure(path, out_dir, VIEW_LABELS.get(view, view))
    return _placeholder(row.get("error") or "not rendered")


def _cosine_text(value: Any) -> str:
    if value in (None, ""):
        return ""
    try:
        return f"{float(value):.3f}"
    except (TypeError, ValueError):
        return str(value)


def _in_game_cell(meta: Mapping[str, Any], out_dir: Path) -> str:
    cosine = _cosine_text(meta.get("cosine"))
    screenshot = _path(meta.get("screenshot"))
    if screenshot is not None and screenshot.is_file():
        return _figure(screenshot, out_dir, f"in game · cosine {cosine}" if cosine else "in game")
    if cosine:
        return _placeholder(f"cosine {cosine} (no screenshot)")
    return _placeholder("owed", css="muted")


_REVIEW_META_FIELDS = ("headshot", "painted", "screenshot", "cosine", "asset_name", "name",
                       "base_asset", "mesh_fbx")


def _group_rows(rows: Sequence[Mapping[str, Any]]) -> list[dict]:
    """One group per player, in first-seen order, with his render rows keyed by view.

    Accepts `render_cohort`'s per-view rows and plain player rows alike, so a caller can build the
    sheet from a plan, a manifest or a finished run.
    """
    order: list[Any] = []
    groups: dict[Any, dict] = {}
    for row in rows or ():
        if not isinstance(row, Mapping):
            continue
        player_id = row.get("player_id")
        if player_id not in (None, ""):
            key = ("id", str(player_id))
        else:
            key = ("asset", str(row.get("asset_name") or row.get("name") or ""))
        if key not in groups:
            groups[key] = {"meta": dict(row), "renders": {}}
            order.append(key)
        group = groups[key]
        for field in _REVIEW_META_FIELDS:
            if group["meta"].get(field) in (None, "") and row.get(field) not in (None, ""):
                group["meta"][field] = row.get(field)
        if group["meta"].get("painted") in (None, ""):
            painted = _first_path(row, ("painted", "color_png", "painted_png"))
            if painted is not None:
                group["meta"]["painted"] = str(painted)
        view = row.get("view")
        if view not in (None, ""):
            group["renders"][str(view)] = row
    return [groups[key] for key in order]


def write_review(rows: Sequence[Mapping[str, Any]], out_html: Any, cohort_name: str,
                 *, views: Sequence[str] = VIEWS, generated: str | None = None) -> Path:
    """Write one self-contained `review.html`: a row per player, every image relative to it.

    The table shows the headshot, the painted texture, the three renders (or a placeholder box with
    the failure reason) and, when a QA row exists, the in-game screenshot and cosine. Inline CSS
    only: no server, no JavaScript, no framework — open it with `file://`.
    """
    out = Path(out_html)
    base_dir = out.parent
    views = _check_views(views)
    groups = _group_rows(rows)
    stamp = generated or datetime.now(timezone.utc).isoformat(timespec="seconds")

    all_render_rows = [row for group in groups for row in group["renders"].values()]
    rendered = sum(1 for row in all_render_rows if row.get("ok"))
    failed = sum(1 for row in all_render_rows if not row.get("ok"))
    blender_missing = bool(all_render_rows) and all(
        str(row.get("error") or "") == "blender not installed" for row in all_render_rows
    )

    head = [
        "<!DOCTYPE html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{html.escape(str(cohort_name))} · cyberface preview</title>",
        "<style>",
        ":root { color-scheme: light dark; }",
        "body { margin: 0 auto; padding: 24px; max-width: 1500px;"
        " font: 14px/1.45 system-ui, -apple-system, 'Segoe UI', sans-serif; }",
        "h1 { font-size: 20px; margin: 0 0 4px; }",
        ".sub { margin: 0 0 16px; opacity: 0.75; }",
        ".notice { border-left: 4px solid #c98a00; background: rgba(201, 138, 0, 0.12);"
        " padding: 10px 12px; margin: 12px 0; border-radius: 4px; }",
        "table { border-collapse: collapse; width: 100%; }",
        "th, td { border: 1px solid rgba(128, 128, 128, 0.35); padding: 8px; vertical-align: top; }",
        "th { position: sticky; top: 0; background: Canvas; text-align: left; font-size: 12px;"
        " text-transform: uppercase; letter-spacing: 0.04em; }",
        "td { width: 12%; }",
        "td.who { width: 14%; min-width: 130px; }",
        "figure { margin: 0; }",
        "figure img { display: block; width: 100%; max-width: 200px; height: auto;"
        " border-radius: 4px; background: rgba(128, 128, 128, 0.15); }",
        "figcaption { font-size: 11px; opacity: 0.7; margin-top: 4px; }",
        ".placeholder { display: flex; align-items: center; justify-content: center;"
        " min-height: 96px; max-width: 200px; padding: 8px; border: 1px dashed rgba(128, 128, 128, 0.6);"
        " border-radius: 4px; font-size: 12px; opacity: 0.8; text-align: center; }",
        ".placeholder.muted { opacity: 0.5; }",
        ".dim { opacity: 0.7; font-size: 12px; }",
        "footer { margin-top: 18px; font-size: 12px; opacity: 0.75; }",
        "</style>",
        "</head>",
        "<body>",
        f"<h1>{html.escape(str(cohort_name))} · cyberface preview</h1>",
        f'<p class="sub">{len(groups)} players · {rendered}/{len(all_render_rows)} renders'
        f"{f' · {failed} failed' if failed else ''} · generated {html.escape(stamp)}</p>",
    ]
    if blender_missing:
        head.append(
            '<div class="notice">Blender is not installed, so the render column is empty. '
            "Every player's headshot and painted texture are below; install Blender and re-run "
            "the <code>preview</code> command to fill it.</div>"
        )

    head.extend([
        "<table>",
        "<thead><tr>"
        "<th>Player</th><th>Headshot</th><th>Painted texture</th>"
        + "".join(f"<th>{html.escape(VIEW_LABELS.get(view, view))}</th>" for view in views)
        + "<th>In game</th></tr></thead>",
        "<tbody>",
    ])

    body: list[str] = []
    for group in groups:
        meta = group["meta"]
        name = str(meta.get("name") or meta.get("asset_name") or "unknown player")
        asset = str(meta.get("asset_name") or "")
        who = f"<strong>{html.escape(name)}</strong>"
        if asset:
            who += f'<br><span class="dim">{html.escape(asset)}</span>'
        if meta.get("base_asset"):
            who += f'<br><span class="dim">base {html.escape(str(meta["base_asset"]))}</span>'
        player_id = meta.get("player_id")
        attribute = "" if player_id in (None, "") else f' data-player-id="{html.escape(str(player_id))}"'
        cells = [
            f'<td class="who">{who}</td>',
            f"<td>{_image_cell(base_dir, meta.get('headshot'), 'headshot', 'no headshot')}</td>",
            f"<td>{_image_cell(base_dir, meta.get('painted'), 'painted', 'no painted texture')}</td>",
        ]
        cells.extend(f"<td>{_render_cell(group['renders'], view, base_dir)}</td>" for view in views)
        cells.append(f"<td>{_in_game_cell(meta, base_dir)}</td>")
        body.append(f'<tr class="player"{attribute}>' + "".join(cells) + "</tr>")

    tail = [
        "</tbody>",
        "</table>",
        "<footer>A render is not evidence: Blender's material and lighting differ from Madden's, so a"
        " render can flatter a bad warp or damn a good one. The previews triage; the in-game"
        " screenshot is the pass/fail (plan §3 R9).</footer>",
        "</body>",
        "</html>",
    ]

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(head + body + tail) + "\n", encoding="utf-8")
    return out
