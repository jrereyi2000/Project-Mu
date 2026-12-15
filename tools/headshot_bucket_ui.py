#!/usr/bin/env python3
"""Tiny local web picker for bucketing a folder of headshots.

Run:
    python3 tools/headshot_bucket_ui.py [--dir data/headshots/college_women]
                                        [--host 127.0.0.1] [--port 8765]

Opens a grid of every PNG in the folder; click one to open it full size, then
press a bucket's number key (or click its button) to move the file into that
subfolder. Buckets are the subdirectories of the folder (any new folder name
can be added from the header). `0` / the Unsorted button moves a file back to
the root. Arrow keys step through the current view, click the image to toggle
1:1 zoom, Ctrl+Z undoes the last move. State is the filesystem itself.
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import os
import re
import shutil
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

BASE_DIR = Path(".")
BUCKET_ORDER: list[str] = []
IGNORE_DIRS = {"prompts", ".thumbs"}


def bucket_dirs(base: Path) -> list[str]:
    found = [p.name for p in base.iterdir()
             if p.is_dir() and not p.name.startswith(".") and p.name not in IGNORE_DIRS]
    return sorted(found, key=lambda n: (BUCKET_ORDER.index(n) if n in BUCKET_ORDER else 999, n))


def valid_name(name: str) -> bool:
    return bool(name) and "/" not in name and "\\" not in name and name.endswith(".png") and not name.startswith(".")


def find_file(base: Path, name: str, bucket: str) -> Path | None:
    if not valid_name(name):
        return None
    if bucket:
        if "/" in bucket or bucket in (".", "..") or bucket in IGNORE_DIRS:
            return None
        p = (base / bucket / name).resolve()
    else:
        p = (base / name).resolve()
    base_r = base.resolve()
    if base_r not in p.parents and p.parent != base_r:
        return None
    return p if p.is_file() else None


def state(base: Path) -> dict:
    buckets = bucket_dirs(base)
    items = []
    for p in sorted(base.glob("*.png"), key=lambda x: x.name):
        items.append({"name": p.name, "bucket": "", "key": p.name})
    for b in buckets:
        for p in sorted((base / b).glob("*.png"), key=lambda x: x.name):
            items.append({"name": p.name, "bucket": b, "key": f"{b}/{p.name}"})
    counts = {"": sum(1 for i in items if i["bucket"] == "")}
    for b in buckets:
        counts[b] = sum(1 for i in items if i["bucket"] == b)
    return {"buckets": buckets, "items": items, "counts": counts}


HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>College women — headshot picker</title>
<style>
  :root { --bg:#121316; --panel:#1b1d22; --line:#2c2f37; --ink:#e9ecf1; --muted:#9aa1ad; --accent:#5b8def; }
  * { box-sizing: border-box; }
  body { margin:0; background:var(--bg); color:var(--ink); font:14px/1.4 system-ui, -apple-system, "Segoe UI", sans-serif; }
  header { position:sticky; top:0; z-index:5; background:var(--panel); border-bottom:1px solid var(--line); padding:10px 16px; display:flex; flex-wrap:wrap; gap:8px; align-items:center; }
  header h1 { font-size:15px; margin:0 12px 0 0; font-weight:600; }
  .tabs { display:flex; flex-wrap:wrap; gap:6px; }
  .tab { background:#232631; color:var(--ink); border:1px solid var(--line); border-radius:999px; padding:5px 11px; cursor:pointer; font-size:13px; }
  .tab.active { background:var(--accent); border-color:var(--accent); color:#fff; }
  .tab .count { opacity:.75; margin-left:5px; font-variant-numeric:tabular-nums; }
  .newbucket { margin-left:auto; display:flex; gap:6px; }
  .newbucket input { background:#232631; color:var(--ink); border:1px solid var(--line); border-radius:6px; padding:5px 8px; width:120px; }
  .newbucket button { background:#232631; color:var(--ink); border:1px solid var(--line); border-radius:6px; padding:5px 10px; cursor:pointer; }
  main { padding:14px 16px 60px; }
  .grid { display:grid; grid-template-columns:repeat(auto-fill, minmax(170px, 1fr)); gap:12px; }
  .card { background:var(--panel); border:1px solid var(--line); border-radius:10px; overflow:hidden; cursor:pointer; position:relative; }
  .card:hover { border-color:var(--accent); }
  .thumb { aspect-ratio:1; display:flex; align-items:center; justify-content:center; background:
      repeating-conic-gradient(#2a2d35 0% 25%, #22252c 0% 50%) 50% / 20px 20px; }
  .thumb img { max-width:100%; max-height:100%; display:block; }
  .meta { padding:6px 8px; font-size:12px; display:flex; justify-content:space-between; gap:6px; align-items:center; }
  .name { color:var(--muted); }
  .chip { background:#2b3550; color:#b9c8ff; border-radius:999px; padding:1px 7px; font-size:11px; white-space:nowrap; }
  .empty { color:var(--muted); padding:40px 0; text-align:center; }
  /* lightbox */
  .overlay { position:fixed; inset:0; background:rgba(8,9,12,.96); z-index:20; display:none; flex-direction:column; }
  .overlay.open { display:flex; }
  .bar { display:flex; flex-wrap:wrap; align-items:center; gap:8px; padding:10px 14px; border-bottom:1px solid var(--line); background:var(--panel); }
  .bar .title { font-weight:600; margin-right:auto; }
  .bar .dim { color:var(--muted); font-weight:400; margin-left:8px; }
  .btn { background:#232631; color:var(--ink); border:1px solid var(--line); border-radius:7px; padding:6px 10px; cursor:pointer; font-size:13px; }
  .btn:hover { border-color:var(--accent); }
  .btn.bucket { border-color:#3b4250; }
  .btn.bucket b { color:#9db6ff; margin-right:5px; }
  .btn.unsorted { border-color:#4a4030; }
  .btn.close { margin-left:8px; }
  .stage { flex:1; overflow:auto; display:flex; align-items:center; justify-content:center; padding:10px; min-height:0; }
  .stage img { max-width:100%; max-height:100%; cursor:zoom-in; box-shadow:0 10px 40px rgba(0,0,0,.6);
      background:repeating-conic-gradient(#2a2d35 0% 25%, #22252c 0% 50%) 50% / 20px 20px; }
  .overlay.zoomed .stage { align-items:flex-start; justify-content:flex-start; }
  .overlay.zoomed .stage img { max-width:none; max-height:none; cursor:zoom-out; }
  .footer { padding:8px 14px; border-top:1px solid var(--line); background:var(--panel); display:flex; gap:12px; align-items:flex-start; }
  .footer details { flex:1; color:var(--muted); font-size:12px; }
  .footer pre { white-space:pre-wrap; margin:6px 0 0; color:#c6ccd6; font:12px/1.45 ui-monospace, SFMono-Regular, Menlo, monospace; }
  .hint { color:var(--muted); font-size:12px; }
  .toast { position:fixed; right:16px; bottom:16px; background:#2b3550; color:#fff; padding:8px 12px; border-radius:8px; z-index:40; display:none; }
</style>
</head>
<body>
<header>
  <h1>College women — headshots</h1>
  <div class="tabs" id="tabs"></div>
  <div class="newbucket">
    <input id="newbucket" placeholder="new bucket…" />
    <button onclick="addBucket()">Add</button>
  </div>
</header>
<main><div id="grid" class="grid"></div><div id="empty" class="empty" style="display:none">Nothing here.</div></main>

<div class="overlay" id="overlay">
  <div class="bar">
    <div class="title"><span id="lbName"></span><span class="dim" id="lbWhere"></span></div>
    <span id="lbBuckets"></span>
    <button class="btn" id="lbPrev" onclick="step(-1)">←</button>
    <button class="btn" id="lbNext" onclick="step(1)">→</button>
    <button class="btn" id="lbUndo" onclick="undo()" title="Ctrl+Z">Undo</button>
    <button class="btn close" onclick="closeLB()">Close ✕</button>
  </div>
  <div class="stage" id="stage" onclick="toggleZoom(event)">
    <img id="lbImg" alt="">
  </div>
  <div class="footer">
    <details id="promptBox"><summary>Prompt (press P to toggle)</summary><pre id="promptText"></pre></details>
    <span class="hint">← → step · 1–9 bucket · 0 unsorted · Z zoom · Ctrl+Z undo · Esc close</span>
  </div>
</div>
<div class="toast" id="toast"></div>

<script>
let S = { buckets: [], items: [], counts: {} };
let stateSig = '';
let filter = "";           // "" = unsorted, "all" = everything, else bucket name
let current = null;        // item object in the lightbox
let list = [];             // filtered items currently shown
let lastMove = null;       // {name, from, to}
let toastTimer = null;

function toast(msg) {
  const t = document.getElementById('toast');
  t.textContent = msg; t.style.display = 'block';
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { t.style.display = 'none'; }, 1800);
}
async function api(path, opts) {
  const r = await fetch(path, opts || {});
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || r.statusText);
  return j;
}
function imgUrl(item) {
  return '/img?bucket=' + encodeURIComponent(item.bucket) + '&name=' + encodeURIComponent(item.name);
}
async function refresh(keepKey) {
  S = await api('/api/state');
  stateSig = JSON.stringify(S);
  renderTabs();
  renderGrid();
  if (current) {
    const k = keepKey || (current.bucket ? current.bucket + '/' + current.name : current.name);
    const found = S.items.find(i => i.key === k);
    if (found) { current = found; renderLB(); }
    else { closeLB(); }
  }
}
function currentList() {
  if (filter === 'all') return S.items;
  if (filter === '') return S.items.filter(i => i.bucket === '');
  return S.items.filter(i => i.bucket === filter);
}
function renderTabs() {
  const tabs = document.getElementById('tabs');
  const defs = [['', 'Unsorted'], ['all', 'All']].concat(S.buckets.map(b => [b, b]));
  tabs.innerHTML = '';
  for (const [val, label] of defs) {
    const el = document.createElement('button');
    el.className = 'tab' + (filter === val ? ' active' : '');
    const count = val === 'all' ? S.items.length : (S.counts[val] ?? 0);
    el.innerHTML = label + '<span class="count">' + count + '</span>';
    el.onclick = () => { filter = val; renderTabs(); renderGrid(); };
    tabs.appendChild(el);
  }
}
function renderGrid() {
  list = currentList();
  const grid = document.getElementById('grid');
  grid.innerHTML = '';
  document.getElementById('empty').style.display = list.length ? 'none' : 'block';
  for (const item of list) {
    const card = document.createElement('div');
    card.className = 'card';
    const chip = item.bucket ? '<span class="chip">' + item.bucket + '</span>' : '';
    card.innerHTML = '<div class="thumb"><img loading="lazy" src="' + imgUrl(item) + '" alt=""></div>' +
      '<div class="meta"><span class="name">' + item.name + '</span>' + chip + '</div>';
    card.onclick = () => openLB(item);
    grid.appendChild(card);
  }
}
function openLB(item) {
  current = item;
  const overlay = document.getElementById('overlay');
  overlay.classList.add('open');
  overlay.classList.remove('zoomed');
  renderLB();
}
function closeLB() { document.getElementById('overlay').classList.remove('open'); current = null; }
function renderLB() {
  if (!current) return;
  const listNow = currentList();
  document.getElementById('lbName').textContent = current.name;
  document.getElementById('lbWhere').textContent = current.bucket ? ('· ' + current.bucket) : '· unsorted';
  const img = document.getElementById('lbImg');
  img.src = imgUrl(current);
  // bucket buttons
  const wrap = document.getElementById('lbBuckets');
  wrap.innerHTML = '';
  S.buckets.forEach((b, i) => {
    const btn = document.createElement('button');
    btn.className = 'btn bucket';
    btn.innerHTML = '<b>' + (i + 1) + '</b>' + b;
    btn.onclick = () => moveTo(b);
    wrap.appendChild(btn);
  });
  const un = document.createElement('button');
  un.className = 'btn unsorted';
  un.innerHTML = '<b>0</b>Unsorted';
  un.onclick = () => moveTo('');
  wrap.appendChild(un);
  // prompt text
  const num = current.name.match(/_(\d+)\.png$/);
  document.getElementById('promptText').textContent = '';
  if (num) {
    fetch('/prompt?name=' + encodeURIComponent(current.name))
      .then(r => r.ok ? r.text() : '').then(t => {
        if (current && current.name === document.getElementById('lbName').textContent)
          document.getElementById('promptText').textContent = t;
      }).catch(() => {});
  }
}
function step(delta) {
  if (!current) return;
  const listNow = currentList();
  let idx = listNow.findIndex(i => i.key === current.key);
  if (idx < 0) idx = 0;
  const next = listNow[(idx + delta + listNow.length) % listNow.length];
  if (next) { current = next; document.getElementById('overlay').classList.remove('zoomed'); renderLB(); }
}
async function moveTo(bucket) {
  if (!current) return;
  if (current.bucket === bucket) { step(1); return; }
  const oldIndex = Math.max(0, currentList().findIndex(i => i.key === current.key));
  const newKey = bucket ? bucket + '/' + current.name : current.name;
  const body = { name: current.name, from: current.bucket, to: bucket };
  try {
    await api('/move', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    lastMove = { name: current.name, from: current.bucket, to: bucket };
    toast('Moved ' + current.name + ' → ' + (bucket || 'unsorted'));
    S = await api('/api/state');
    stateSig = JSON.stringify(S);
    renderTabs(); renderGrid();
    const listNow = currentList();
    const movedIdx = listNow.findIndex(i => i.key === newKey);
    if (movedIdx >= 0 && listNow.length > 1) {
      current = listNow[(movedIdx + 1) % listNow.length];
    } else if (movedIdx >= 0) {
      current = listNow[movedIdx];
    } else if (!listNow.length) {
      closeLB(); return;
    } else {
      current = listNow[Math.min(oldIndex, listNow.length - 1)];
    }
    document.getElementById('overlay').classList.remove('zoomed');
    renderLB();
  } catch (e) { toast(e.message); }
}
async function undo() {
  if (!lastMove) { toast('Nothing to undo'); return; }
  const lm = lastMove; lastMove = null;
  try {
    await api('/move', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: lm.name, from: lm.to, to: lm.from }) });
    toast('Undid move of ' + lm.name);
    await refresh();
  } catch (e) { lastMove = lm; toast(e.message); }
}
function toggleZoom(ev) {
  if (ev.target.id !== 'lbImg') return;
  document.getElementById('overlay').classList.toggle('zoomed');
}
async function addBucket() {
  const inp = document.getElementById('newbucket');
  const name = inp.value.trim();
  if (!name) return;
  try {
    await api('/bucket', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name }) });
    inp.value = '';
    await refresh();
  } catch (e) { toast(e.message); }
}
document.addEventListener('keydown', (ev) => {
  if (ev.target.tagName === 'INPUT') return;
  const overlay = document.getElementById('overlay');
  if (overlay.classList.contains('open')) {
    if (ev.key === 'Escape') { closeLB(); return; }
    if (ev.key === 'ArrowLeft') { step(-1); return; }
    if (ev.key === 'ArrowRight') { step(1); return; }
    if (ev.key === 'z' || ev.key === 'Z') { overlay.classList.toggle('zoomed'); return; }
    if (ev.key === 'p' || ev.key === 'P') { document.getElementById('promptBox').open = !document.getElementById('promptBox').open; return; }
    if ((ev.ctrlKey || ev.metaKey) && (ev.key === 'z' || ev.key === 'Z')) { ev.preventDefault(); undo(); return; }
    if (ev.key === '0' || ev.key === 'u' || ev.key === 'U') { moveTo(''); return; }
    const n = parseInt(ev.key, 10);
    if (n >= 1 && n <= S.buckets.length) { moveTo(S.buckets[n - 1]); return; }
  }
});
refresh();
// Poll for new images landing in the folder while viewing; re-render only on
// an actual change, and never disturb an open lightbox unless its image left.
let pollBusy = false;
async function poll() {
  if (document.hidden || pollBusy) return;
  pollBusy = true;
  try {
    const s = await api('/api/state');
    const sig = JSON.stringify(s);
    if (sig !== stateSig) {
      const grew = s.items.length > S.items.length;
      S = s; stateSig = sig;
      renderTabs(); renderGrid();
      if (current) {
        const still = S.items.find(i => i.key === current.key);
        if (still) { current = still; }
        else { closeLB(); }
      }
      if (grew) toast('New images loaded');
    }
  } catch (e) { /* ignore transient errors */ }
  finally { pollBusy = false; }
}
setInterval(poll, 2500);
</script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    base_dir: Path = BASE_DIR

    def log_message(self, fmt, *args):  # quieter
        pass

    def send(self, code: int, body: bytes, ctype: str = "application/json"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, code: int, obj):
        self.send(code, json.dumps(obj).encode("utf-8"))

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/" or u.path == "/index.html":
            self.send(200, HTML.encode("utf-8"), "text/html; charset=utf-8")
            return
        if u.path == "/api/state":
            self.send_json(200, state(self.base_dir))
            return
        if u.path == "/img":
            q = parse_qs(u.query)
            name = (q.get("name") or [""])[0]
            bucket = (q.get("bucket") or [""])[0]
            p = find_file(self.base_dir, name, bucket)
            if not p:
                self.send_json(404, {"error": "not found"})
                return
            ctype = mimetypes.guess_type(p.name)[0] or "image/png"
            self.send(200, p.read_bytes(), ctype)
            return
        if u.path == "/prompt":
            q = parse_qs(u.query)
            name = (q.get("name") or [""])[0]
            if not name.endswith(".png") or "/" in name or "\\" in name:
                self.send_json(404, {"error": "no prompt"})
                return
            stem = name[:-4]
            candidates = [self.base_dir / "prompts" / f"{stem}.txt"]
            m = re.search(r"_(\d+)$", stem)
            if m:
                candidates.append(self.base_dir / "prompts" / f"{int(m.group(1)):02d}.txt")
            for pf in candidates:
                if pf.is_file():
                    self.send(200, pf.read_bytes(), "text/plain; charset=utf-8")
                    return
            self.send_json(404, {"error": "no prompt"})
            return
        self.send_json(404, {"error": "not found"})

    def do_POST(self):
        u = urlparse(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            body = {}
        if u.path == "/move":
            name = str(body.get("name", ""))
            src_bucket = str(body.get("from", "") or "")
            dst_bucket = str(body.get("to", "") or "")
            src = find_file(self.base_dir, name, src_bucket)
            if not src:
                self.send_json(404, {"error": "source not found"})
                return
            if dst_bucket and (dst_bucket in IGNORE_DIRS or "/" in dst_bucket or dst_bucket.startswith(".")):
                self.send_json(400, {"error": "bad bucket"})
                return
            dst_dir = self.base_dir / dst_bucket if dst_bucket else self.base_dir
            if not dst_dir.is_dir():
                self.send_json(400, {"error": f"no bucket {dst_bucket!r}"})
                return
            dst = dst_dir / name
            if dst.exists() and dst.resolve() != src.resolve():
                self.send_json(409, {"error": f"{name} already exists in {dst_bucket or 'unsorted'}"})
                return
            if dst.resolve() != src.resolve():
                shutil.move(str(src), str(dst))
            self.send_json(200, {"ok": True, "state": state(self.base_dir)})
            return
        if u.path == "/bucket":
            name = str(body.get("name", "")).strip()
            if not name or "/" in name or "\\" in name or name in (".", "..") or name.startswith(".") or name in IGNORE_DIRS:
                self.send_json(400, {"error": "invalid bucket name"})
                return
            (self.base_dir / name).mkdir(exist_ok=True)
            self.send_json(200, {"ok": True, "state": state(self.base_dir)})
            return
        self.send_json(404, {"error": "not found"})


def main(argv=None) -> int:
    global BUCKET_ORDER
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", default="data/headshots/college_women", help="headshot folder")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--bucket-order", default="smoove,mids,tuff,very tuff,wife_material",
                    help="comma list used to order the bucket tabs and number keys")
    args = ap.parse_args(argv)
    base = Path(args.dir).resolve()
    if not base.is_dir():
        print(f"not a directory: {base}", file=sys.stderr)
        return 2
    BUCKET_ORDER = [b.strip() for b in args.bucket_order.split(",") if b.strip()]
    Handler.base_dir = base
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"pick a headshot: http://{args.host}:{args.port}/  (folder {base})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
