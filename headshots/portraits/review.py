"""The portrait review sheet: one static HTML file per draft class, plus the verdict command
(DRAFT_CLASS_IMPORT_AND_PORTRAITS_PLAN.md §2.9, U7).

Each card in the sheet is one portrait of a class, from `store.iter_class(season)`: the source
photo beside the reviewed result, with the name, position, key, route, every recorded pass and the
current `qa`, and the exact command that records a verdict for that row. The images are inlined as
base64 JPEG data URIs, so the sheet is one self-contained file: it works when it is moved, mailed
or opened straight off a `file://` path, and it needs no server and no network.

Approving and rejecting are a CLI write, not a browser post:

    python3 -m headshots.portraits.review sheet --class-season 2030 [--out sheet.html]
    python3 -m headshots.portraits.review mark  --key pg12345 --ok
    python3 -m headshots.portraits.review mark  --key pg12345 --reject --note "too old"

`mark(key, verdict, note)` writes `qa.eyeball`/`qa.note` through `store.set_qa`, so the manifest
is the only record and the sheet is always rebuilt from it. That is deliberate: a static sheet has
no route to the filesystem, and a wrong verdict is corrected by one more `mark`, never by a hidden
browser request.

Env: MU_PORTRAIT_DIR (the portrait tree; default `<repo>/data/portraits`), read through `store`.
"""
from __future__ import annotations

import argparse
import base64
import html
import io
import json
import os
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from PIL import Image

from headshots.portraits import store

#: The verdicts a reviewer may record; `store.set_qa` accepts exactly these two.
VERDICTS = ("ok", "reject")
#: The long edge an embedded image is scaled to. The 896x1152 source is bigger than a review needs,
#: and a class of 300 portraits at full size would be a several-hundred-megabyte file.
EMBED_MAX_EDGE = 640
#: JPEG quality of the inlined images: high enough to judge a face, small enough for a whole class.
EMBED_QUALITY = 88
#: Where a sheet goes when `out_path` is not given: inside the portrait tree, which `iter_class`
#: ignores (the folder has no manifest), so a sheet never looks like a portrait.
SHEET_DIR = "review"

CSS = """
:root { --bg:#0f1216; --card:#171c22; --border:#2a323c; --fg:#e6ebf1; --muted:#93a1b1;
        --ok:#34d399; --reject:#fb7185; --accent:#60a5fa; }
* { box-sizing: border-box; }
body { margin:0; padding:24px; background:var(--bg); color:var(--fg);
       font:14px/1.45 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif; }
header { max-width:1500px; margin:0 auto 20px; border-bottom:1px solid var(--border); padding-bottom:16px; }
h1 { margin:0 0 6px; font-size:22px; letter-spacing:-0.01em; }
.counts { color:var(--muted); font-size:13px; }
.counts b { color:var(--fg); }
.howto { color:var(--muted); font-size:12px; margin:10px 0 0; }
.howto code, .marks code { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }
main.grid { max-width:1500px; margin:0 auto; display:grid; gap:16px;
            grid-template-columns: repeat(auto-fill, minmax(340px, 1fr)); }
.card { position:relative; background:var(--card); border:1px solid var(--border); border-radius:12px;
        padding:14px; display:flex; flex-direction:column; gap:10px; }
.card.verdict-ok { border-color: rgba(52,211,153,.45); }
.card.verdict-reject { border-color: rgba(251,113,133,.5); }
.badge { position:absolute; top:10px; right:12px; font-size:11px; font-weight:700; letter-spacing:.04em;
         text-transform:uppercase; padding:2px 7px; border-radius:999px; border:1px solid var(--border);
         color:var(--muted); }
.verdict-ok .badge { color:var(--ok); border-color: rgba(52,211,153,.45); }
.verdict-reject .badge { color:var(--reject); border-color: rgba(251,113,133,.5); }
.pair { display:grid; grid-template-columns:1fr 1fr; gap:8px; }
figure { margin:0; }
figure img { width:100%; aspect-ratio: 896 / 1152; object-fit:cover; background:#fff; border-radius:8px;
             border:1px solid var(--border); display:block; }
figcaption { font-size:11px; color:var(--muted); margin-top:4px; text-align:center; }
.missing { width:100%; aspect-ratio:896/1152; border-radius:8px; border:1px dashed var(--border);
           display:flex; align-items:center; justify-content:center; color:var(--muted); font-size:12px; }
h2 { font-size:15px; margin:2px 0 0; }
dl { display:grid; grid-template-columns:auto 1fr; gap:2px 10px; margin:0; font-size:12px; }
dt { color:var(--muted); }
dd { margin:0; overflow-wrap:anywhere; }
.marks { margin-top:auto; padding-top:10px; border-top:1px solid var(--border); display:grid; gap:5px; }
.marks code { display:block; font-size:11px; color:var(--accent); background:rgba(96,165,250,.08);
              border:1px solid rgba(96,165,250,.18); border-radius:6px; padding:5px 7px; overflow-wrap:anywhere; }
.empty { max-width:1500px; margin:40px auto; text-align:center; color:var(--muted); font-size:15px; }
"""


# --- root and images ------------------------------------------------------------------------------
@contextmanager
def _rooted(root: Path | str | None) -> Iterator[None]:
    """Point `store` at `root` for the duration of the block, restoring the environment after it.

    The store reads `MU_PORTRAIT_DIR` on every call (`store.portrait_root`), so an explicit root is
    one environment variable rather than a second copy of the iteration rules.
    """
    if root is None:
        yield
        return
    previous = os.environ.get(store.ENV_ROOT)
    os.environ[store.ENV_ROOT] = str(root)
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop(store.ENV_ROOT, None)
        else:
            os.environ[store.ENV_ROOT] = previous


def _season(season: Any) -> int:
    """The class season as an integer, refusing anything that is not one."""
    try:
        return int(season)
    except (TypeError, ValueError):
        raise ValueError(f"review: class season {season!r} is not a number") from None


def _portrait_files(key: str) -> tuple[Path | None, Path | None, Path | None]:
    """The source, the canonical crop and the result of one portrait, each if it exists.

    `source.*` is the collected photo or the generated base, `normalized.png` the canonical crop and
    `portrait.png` the result of the passes (plan §2.6). A missing file is `None`, never an error:
    a class can be reviewed while a pass is still running.
    """
    folder = store.portrait_dir(key)
    source = next((path for path in sorted(folder.glob("source.*")) if path.is_file()), None)
    normalized = folder / "normalized.png"
    result = folder / "portrait.png"
    return source, (normalized if normalized.is_file() else None), (result if result.is_file() else None)


def _data_uri(path: Path | None, max_edge: int = EMBED_MAX_EDGE) -> str | None:
    """One image as an inline base64 JPEG data URI, or `None` when it cannot be read.

    Transparency is flattened onto white, the way the media-day portraits are shot, so a cutout
    reads as a portrait rather than a black square. The image is scaled to `max_edge` first: the
    sheet is a review aid, not the master copy.
    """
    if path is None:
        return None
    try:
        with Image.open(path) as opened:
            opened.load()
            rgba = opened.convert("RGBA")
    except (OSError, ValueError):
        return None
    flat = Image.new("RGB", rgba.size, (255, 255, 255))
    flat.paste(rgba, mask=rgba.split()[3])
    flat.thumbnail((max_edge, max_edge))
    buffer = io.BytesIO()
    flat.save(buffer, format="JPEG", quality=EMBED_QUALITY)
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def _figure(uri: str | None, label: str) -> str:
    """One labelled image frame; a missing image says so instead of leaving a broken tag."""
    if uri is None:
        return f'<figure><div class="missing">no image</div><figcaption>{html.escape(label)}</figcaption></figure>'
    return (f'<figure><img src="{uri}" alt="{html.escape(label)}" loading="lazy">'
            f'<figcaption>{html.escape(label)}</figcaption></figure>')


# --- card content ---------------------------------------------------------------------------------
def _passes_text(passes: Any) -> str:
    """The recorded passes as one line: `2 → 4`, or `none`."""
    if not passes:
        return "none"
    if isinstance(passes, (str, bytes)):
        return str(passes)
    parts = []
    for item in passes:
        parts.append(item if isinstance(item, (str, int, float)) else json.dumps(item, sort_keys=True))
    return " → ".join(str(part) for part in parts)


def _verdict(row: dict) -> str:
    qa = row.get("qa") if isinstance(row.get("qa"), dict) else {}
    verdict = qa.get("eyeball")
    return verdict if verdict in VERDICTS else "none"


def _source_text(row: dict) -> str:
    kind = row.get("source_kind") or "unknown"
    year = row.get("photo_year")
    return f"{kind} {year}" if year not in (None, "") else str(kind)


def _mark_commands(key: str) -> tuple[str, str]:
    """The exact two commands that record a verdict for one key (plan §2.9)."""
    prefix = f"python3 -m headshots.portraits.review mark --key {key}"
    return f"{prefix} --ok", f'{prefix} --reject --note "<why>"'


def _card(row: dict) -> str:
    """One portrait's card: source beside result, the manifest row, then its two mark commands."""
    key = str(row.get("player_key") or "")
    verdict = _verdict(row)
    qa = row.get("qa") if isinstance(row.get("qa"), dict) else {}
    note = str(qa.get("note") or "")
    source_path, normalized_path, result_path = _portrait_files(key)
    source_uri = _data_uri(source_path or normalized_path)
    result_uri = _data_uri(result_path or normalized_path)
    ok_command, reject_command = _mark_commands(key)

    fields = [
        ("position", html.escape(str(row.get("position") or "—"))),
        ("player_key", f"<code>{html.escape(key)}</code>"),
        ("route", html.escape(str(row.get("route") or "none"))),
        ("passes", html.escape(_passes_text(row.get("passes")))),
        ("qa", html.escape(verdict + (f" — {note}" if note else ""))),
        ("source", html.escape(_source_text(row))),
        ("approved", "yes" if row.get("approved") else "no"),
    ]
    detail = "".join(f"<dt>{html.escape(name)}</dt><dd>{value}</dd>" for name, value in fields)
    return (
        f'<article class="card verdict-{verdict}" id="{html.escape(key)}">'
        f'<span class="badge">{html.escape(verdict)}</span>'
        f'<div class="pair">{_figure(source_uri, "source")}{_figure(result_uri, "result")}</div>'
        f'<h2>{html.escape(str(row.get("name") or key))}</h2>'
        f"<dl>{detail}</dl>"
        f'<div class="marks"><code>{html.escape(ok_command)}</code>'
        f"<code>{html.escape(reject_command)}</code></div>"
        f"</article>"
    )


def _counts(rows: list[dict]) -> str:
    """The header line: how many portraits, their verdicts and the routes that produced them."""
    verdicts = {"ok": 0, "reject": 0, "none": 0}
    routes: dict[str, int] = {}
    for row in rows:
        verdicts[_verdict(row)] += 1
        route = str(row.get("route") or "none")
        routes[route] = routes.get(route, 0) + 1
    route_text = " · ".join(f"{route} {count}" for route, count in sorted(routes.items())) or "no route"
    return (f'<p class="counts"><b>{len(rows)}</b> portrait{"s" if len(rows) != 1 else ""} · '
            f'<b>{verdicts["ok"]}</b> ok · <b>{verdicts["reject"]}</b> rejected · '
            f'<b>{verdicts["none"]}</b> unreviewed · {html.escape(route_text)}</p>')


# --- sheet ----------------------------------------------------------------------------------------
def _default_out(season: int) -> Path:
    return store.portrait_root() / SHEET_DIR / f"class_{season}.html"


def build_sheet(season: Any, out_path: Path | str | None = None, *, root: Path | str | None = None) -> Path:
    """Write the review sheet for one class and return its path.

    One card per portrait in `store.iter_class(season)`, in that order (sorted by `player_key`).
    A class with no portraits is not an error: the sheet says so, because an empty class is a normal
    state between the collect step and the pass step. `root` overrides the portrait tree for this
    call (the environment is restored afterwards); `out_path` defaults to
    `<portrait root>/review/class_<season>.html`.
    """
    number = _season(season)
    with _rooted(root):
        rows = store.iter_class(number)
        target = Path(out_path) if out_path is not None else _default_out(number)
        target = target.expanduser().resolve()

    if rows:
        body = '<main class="grid">' + "".join(_card(row) for row in rows) + "</main>"
    else:
        body = (f'<main><p class="empty">No portraits in the {number} class yet — nothing to review. '
                f"Collect or generate the class first, then rebuild this sheet.</p></main>")

    document = (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>Portrait review — {number} class</title>\n"
        f"<style>{CSS}</style>\n</head>\n<body>\n"
        "<header>\n"
        f"<h1>Portrait review — {number} class</h1>\n"
        f"{_counts(rows)}\n"
        '<p class="howto">Record a verdict from a terminal, then reload this sheet — the manifest is the '
        f'only record. Regenerate with <code>python3 -m headshots.portraits.review sheet --class-season '
        f"{number}</code>.</p>\n</header>\n"
        f"{body}\n</body>\n</html>\n"
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(document, encoding="utf-8")
    return target


# --- verdict --------------------------------------------------------------------------------------
def mark(key: str, verdict: str, note: str | None = None) -> dict:
    """Record one review verdict in the manifest and return the updated manifest.

    `verdict` is `"ok"` or `"reject"` and nothing else: an unknown key raises `FileNotFoundError`
    from the store and an unknown verdict raises `ValueError`, both before anything is written.
    """
    if verdict not in VERDICTS:
        raise ValueError(f"mark: verdict must be 'ok' or 'reject', not {verdict!r}")
    return store.set_qa(key, verdict, "" if note is None else str(note))


# --- CLI ------------------------------------------------------------------------------------------
def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m headshots.portraits.review",
        description="Portrait review: build the static HTML sheet for a draft class, or record a "
                    "verdict in one portrait's manifest.",
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="{sheet,mark}")

    sheet = commands.add_parser("sheet", help="write the standalone review sheet for one class")
    sheet.add_argument("--class-season", type=int, required=True, metavar="N",
                       help="the draft class season, e.g. 2030")
    sheet.add_argument("--out", type=Path, default=None, metavar="FILE",
                       help="where to write the HTML (default: <portrait root>/review/class_<N>.html)")

    verdict = commands.add_parser("mark", help="record ok or reject for one portrait")
    verdict.add_argument("--key", required=True, help="the portrait's player_key, e.g. pg12345")
    choice = verdict.add_mutually_exclusive_group(required=True)
    choice.add_argument("--ok", dest="verdict", action="store_const", const="ok",
                        help="the portrait passes review")
    choice.add_argument("--reject", dest="verdict", action="store_const", const="reject",
                        help="the portrait fails review")
    verdict.add_argument("--note", default=None, help="why, kept in qa.note (usually with --reject)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "sheet":
        print(f"wrote {build_sheet(args.class_season, args.out)}")
        return 0
    manifest = mark(args.key, args.verdict, args.note)
    qa = manifest.get("qa") or {}
    print(f"{manifest.get('player_key')}: qa.eyeball={qa.get('eyeball')!r} qa.note={qa.get('note')!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = ["VERDICTS", "EMBED_MAX_EDGE", "build_sheet", "mark", "main"]
