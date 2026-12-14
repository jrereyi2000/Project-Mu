"""Build a throwaway local viewer for the appearance sheets.

Creates ``appearances/_viewer/`` (git-ignored): an ``index.html`` grouped by
character, copied 512px thumbnails, and symlinks to the full-resolution PNGs.
Delete the folder when done.

    python3 -m tools.appearance_viewer
    python3 -m http.server 8000 --directory docs/canonical_profiles/appearances/_viewer
"""

from __future__ import annotations

import html
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import tools.character_sheets as cs  # noqa: E402

VIEW = ROOT / "docs" / "canonical_profiles" / "appearances" / "_viewer"
STAGE_RANK = {
    "base": 0,
    "full_body": 1,
    "college_portrait": 2,
    "nfl_portrait": 3,
    "uniform": 4,
}


def rank(name: str) -> tuple[int, str]:
    for prefix, order in STAGE_RANK.items():
        if name.startswith(prefix):
            return order, name
    return 9, name


def preview_for(out: Path) -> Path:
    preview = out.parent.parent / "previews" / (out.stem + ".webp")
    if not preview.exists():
        from PIL import Image
        image = Image.open(out).convert("RGBA")
        image.thumbnail((512, 512), Image.LANCZOS)
        preview.parent.mkdir(exist_ok=True)
        image.save(preview, "WEBP", quality=84, method=6)
    return preview


def build() -> int:
    if VIEW.exists():
        shutil.rmtree(VIEW)
    (VIEW / "thumbs").mkdir(parents=True)
    (VIEW / "full").mkdir()

    sections = []
    total = 0
    for manifest in cs.manifests():
        slug = manifest["slug"]
        (VIEW / "thumbs" / slug).mkdir()
        (VIEW / "full" / slug).mkdir()
        cards = []
        for job in cs.jobs_for(manifest):
            out = Path(job["output"])
            if not out.exists():
                continue
            name = job["id"].split("/", 1)[1]
            thumb = preview_for(out)
            shutil.copy2(thumb, VIEW / "thumbs" / slug / thumb.name)
            link = VIEW / "full" / slug / out.name
            try:
                os.link(out, link)  # hardlink: a real file, no duplicated bytes
            except OSError:
                shutil.copy2(out, link)
            cards.append((rank(name), out.name))
        cards.sort()
        sections.append((manifest["display_name"], slug, cards))
        total += len(cards)

    parts = [
        "<!doctype html><html><head><meta charset='utf-8'>",
        "<title>Appearance sheets</title><style>",
        "body{background:#101114;color:#ddd;font:15px/1.4 system-ui,sans-serif;margin:24px}",
        "h1{margin:0 0 4px;font-size:22px}h2{margin:28px 0 10px;font-size:18px;",
        "border-bottom:1px solid #2a2d33;padding-bottom:6px}",
        "small{color:#888;font-weight:400}",
        "input{background:#1b1e24;border:1px solid #333;color:#ddd;border-radius:6px;",
        "padding:8px 10px;width:280px;margin:12px 0}",
        "nav a{color:#8ab4f8;margin-right:14px;text-decoration:none;font-size:13px}",
        ".grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(170px,1fr));",
        "gap:12px}.card{background:#181b21;border:1px solid #23262d;border-radius:8px;",
        "padding:6px;text-decoration:none;color:#bbb;display:block}",
        ".card:hover{border-color:#3b6fb6}",
        ".card img{width:100%;height:240px;object-fit:contain;background:#0c0d10;",
        "border-radius:5px;display:block}",
        ".card span{display:block;font-size:11px;margin-top:5px;color:#9aa0a6;",
        "word-break:break-all}",
        ".hide{display:none}",
        "</style></head><body>",
        f"<h1>Appearance sheets <small>{total} images</small></h1>",
        "<small>Thumbnails are 512px previews. Click a card for the full PNG. "
        "Delete <code>_viewer/</code> when done.</small><br>",
        "<input id='q' placeholder='filter by name, e.g. panthers or 10s'>",
        "<nav>",
    ]
    for name, slug, cards in sections:
        parts.append(f"<a href='#{slug}'>{html.escape(name)} ({len(cards)})</a>")
    parts.append("</nav>")
    for name, slug, cards in sections:
        parts.append(f"<section id='{slug}'><h2>{html.escape(name)} "
                     f"<small>{len(cards)}</small></h2><div class='grid'>")
        for _, filename in cards:
            parts.append(
                f"<a class='card' href='full/{slug}/{filename}' target='_blank'>"
                f"<img src='thumbs/{slug}/{Path(filename).stem}.webp' loading='lazy' "
                f"alt='{html.escape(filename)}'>"
                f"<span>{html.escape(filename)}</span></a>"
            )
        parts.append("</div></section>")
    parts.append(
        "<script>const q=document.getElementById('q');"
        "q.addEventListener('input',()=>{const v=q.value.toLowerCase();"
        "document.querySelectorAll('.card').forEach(c=>{"
        "c.classList.toggle('hide',!c.textContent.toLowerCase().includes(v));});});"
        "</script></body></html>"
    )
    (VIEW / "index.html").write_text("\n".join(parts))
    return total


if __name__ == "__main__":
    count = build()
    print(f"{count} images in {VIEW}")
    print("serve: python3 -m http.server 8000 --directory "
          f"{VIEW.relative_to(ROOT)}")
