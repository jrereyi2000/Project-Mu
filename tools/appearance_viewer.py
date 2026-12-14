"""Build a throwaway local viewer: one full-image carousel per character.

Creates ``appearances/_viewer/`` (git-ignored): an index page and one
``<slug>.html`` carousel per character, with 512px filmstrip thumbnails and the
full-resolution PNGs hardlinked in (copy fallback). Delete when done.

    python3 -m tools.appearance_viewer
    python3 -m http.server 8000 --directory docs/canonical_profiles/appearances/_viewer
"""

from __future__ import annotations

import html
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

CSS = """
body{background:#0f1115;color:#dcdcdc;font:15px/1.45 system-ui,sans-serif;margin:0}
.wrap{max-width:1200px;margin:0 auto;padding:20px 22px 60px}
a{color:#8ab4f8;text-decoration:none}
header{display:flex;align-items:baseline;gap:14px;margin:6px 0 18px}
h1{font-size:22px;margin:0}h2{font-size:17px;margin:0 0 10px}
small,.muted{color:#8b9098}
.carousel{display:flex;align-items:center;gap:10px}
.nav{background:#1b1f27;color:#ddd;border:1px solid #2b303a;border-radius:10px;
  width:52px;height:88px;font-size:30px;cursor:pointer;flex:none}
.nav:hover{border-color:#3f6fb8;color:#fff}
.frame{flex:1;height:78vh;display:flex;align-items:center;justify-content:center;
  border:1px solid #232833;border-radius:12px;overflow:hidden;
  background:#13161b;background-image:conic-gradient(#1a1e25 25%,transparent 0 50%,#1a1e25 0 75%,transparent 0);
  background-size:26px 26px}
#view{max-width:100%;max-height:78vh;object-fit:contain;display:block}
.meta{display:flex;justify-content:space-between;align-items:center;margin:8px 2px 14px;
  font-size:13px;color:#aab0b8}
.strip{display:flex;gap:8px;overflow-x:auto;padding:6px 2px 12px}
.strip button{flex:none;background:#161a20;border:2px solid #232833;border-radius:8px;
  padding:2px;cursor:pointer}
.strip button.active{border-color:#4f8de8}
.strip img{height:82px;width:auto;display:block;border-radius:5px;background:#0c0e12}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:16px}
.card{background:#161a20;border:1px solid #232833;border-radius:12px;padding:10px;
  color:#cfd2d6}
.card:hover{border-color:#3f6fb8}
.card img{width:100%;height:230px;object-fit:contain;background:#0c0e12;border-radius:8px}
.card .n{font-size:18px;font-weight:600;margin-top:8px}
.card .c{font-size:12px;color:#8b9098}
"""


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


def collect():
    characters = []
    for manifest in cs.manifests():
        slug = manifest["slug"]
        items = []
        for job in cs.jobs_for(manifest):
            out = Path(job["output"])
            if not out.exists():
                continue
            name = job["id"].split("/", 1)[1]
            items.append({"name": name, "file": out.name, "out": out,
                          "thumb": preview_for(out), "rank": rank(name)})
        items.sort(key=lambda item: (item["rank"], item["file"]))
        characters.append({"name": manifest["display_name"], "slug": slug,
                           "items": items})
    return characters


def page(title: str, body: str) -> str:
    return (
        "<!doctype html><html><head><meta charset='utf-8'>"
        f"<title>{html.escape(title)}</title><style>{CSS}</style></head>"
        f"<body><div class='wrap'>{body}</div></body></html>"
    )


def carousel_page(character: dict) -> str:
    slug = character["slug"]
    items = character["items"]
    data = ",\n".join(
        "{" + f"src:'full/{slug}/{item['file']}',"
        f"thumb:'thumbs/{slug}/{item['thumb'].stem}.webp',"
        f"label:{html.escape(repr(item['name']), quote=False)}"
        + "}"
        for item in items
    )
    body = f"""
<header><a href="index.html">&larr; all players</a><h1>{html.escape(character['name'])}</h1>
<small>{len(items)} images</small></header>
<div class="carousel">
  <button class="nav" onclick="move(-1)" aria-label="previous">&lsaquo;</button>
  <div class="frame"><img id="view" alt=""></div>
  <button class="nav" onclick="move(1)" aria-label="next">&rsaquo;</button>
</div>
<div class="meta"><span id="cap"></span><a id="open" target="_blank">open full</a></div>
<div class="strip" id="strip"></div>
<script>
const files=[{data}];
let i=0;
const view=document.getElementById('view'),cap=document.getElementById('cap'),
      open=document.getElementById('open'),strip=document.getElementById('strip');
files.forEach((f,n)=>{{const b=document.createElement('button');b.title=f.label;
  b.onclick=()=>show(n);const im=document.createElement('img');im.src=f.thumb;
  im.loading='lazy';b.appendChild(im);strip.appendChild(b);}});
function show(n){{
  i=(n+files.length)%files.length;
  view.src=files[i].src;
  cap.textContent=files[i].label+'  ('+(i+1)+'/'+files.length+')';
  open.href=files[i].src;
  [...strip.children].forEach((b,k)=>b.classList.toggle('active',k===i));
  strip.children[i].scrollIntoView({{block:'nearest',inline:'center'}});
  if(files[i+1]){{const p=new Image();p.src=files[i+1].src;}}
  if(files[i-1]){{const p=new Image();p.src=files[i-1].src;}}
}}
function move(d){{show(i+d);}}
document.addEventListener('keydown',e=>{{
  if(e.key==='ArrowLeft')move(-1);
  else if(e.key==='ArrowRight')move(1);
  else if(e.key==='Home')show(0);
  else if(e.key==='End')show(files.length-1);
}});
show(0);
</script>"""
    return page(character["name"], body)


def index_page(characters) -> str:
    cards = []
    for character in characters:
        slug = character["slug"]
        items = character["items"]
        cover = (f"thumbs/{slug}/{items[0]['thumb'].stem}.webp"
                 if items else "")
        cards.append(
            f"<a class='card' href='{slug}.html'>"
            f"<img src='{cover}' loading='lazy' alt=''>"
            f"<div class='n'>{html.escape(character['name'])}</div>"
            f"<div class='c'>{len(items)} images</div></a>"
        )
    body = (
        "<header><h1>Appearance sheets</h1>"
        f"<small>{sum(len(c['items']) for c in characters)} images in "
        f"{len(characters)} carousels</small></header>"
        "<p class='muted'>Thumbnails here; open a player for the full-image "
        "carousel. Delete <code>_viewer/</code> when done.</p>"
        f"<div class='grid'>{''.join(cards)}</div>"
    )
    return page("Appearance sheets", body)


def build() -> int:
    if VIEW.exists():
        shutil.rmtree(VIEW)
    (VIEW / "thumbs").mkdir(parents=True)
    (VIEW / "full").mkdir()

    characters = collect()
    total = 0
    for character in characters:
        slug = character["slug"]
        (VIEW / "thumbs" / slug).mkdir()
        (VIEW / "full" / slug).mkdir()
        for item in character["items"]:
            shutil.copy2(item["thumb"], VIEW / "thumbs" / slug / item["thumb"].name)
            target = VIEW / "full" / slug / item["file"]
            try:
                import os
                os.link(item["out"], target)
            except OSError:
                shutil.copy2(item["out"], target)
        (VIEW / f"{slug}.html").write_text(carousel_page(character))
        total += len(character["items"])
    (VIEW / "index.html").write_text(index_page(characters))
    return total


if __name__ == "__main__":
    count = build()
    print(f"{count} images in {VIEW}")
    print("serve: python3 -m http.server 8000 --directory "
          f"{VIEW.relative_to(ROOT)}")
