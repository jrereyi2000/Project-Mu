"""The listen page: every voice in one self-contained page, for JR to hear and pick.

(VOICE_CAST_SCAFFOLDING_PLAN §2.6, U6.) `write_page()` builds one HTML file with **both** halves of the cast in it:

- the **registry's** rows — the voices designed or assigned to a person, with the person key, so a pick can go back
  into the registry against the right person;
- the **catalogue** (`data/voice_cast/library.json`) — every stock voice a beat reporter could be assigned, so the
  same page answers "which of these 2,144 sounds like the man?" without a second tool.

The page has to work from `file://` with no server, so it is one file: inline CSS, inline JS, no fonts, no CDNs and
no `fetch`. Audio is a relative path only — `samples/<voice_id>.wav` (the audition renders), `previews/<voice_id>.wav`
(a designed voice's own preview) or `cache/filler-<sha>.wav` (a person's pre-rendered "one moment" line), whichever
exists on disk beside the page. A row with none of those says "no sample" rather than pretending to play.

Rows are data, not markup: Python hands the page a JSON list and the page builds the table with `textContent`, so a
voice name can never inject anything. Filters (text, accent, gender, type, source, picked-only), a counter and an
**Export picks** button that downloads `picks.json` are all client-side, which is what makes the page portable:

    {"picked_at": "...", "line": "...", "model": "...",
     "picks": [{"voice_id", "display_name", "accent", "gender", "type", "person_key"?}, ...]}

That file is what JR's approval is read from; nothing here writes the registry. `line` is the audition line every
sample on the page was rendered from, so a pick can be re-rendered and compared.

    from tools.voice_cast.listen import write_page
    write_page("data/voice_cast/listen.html", registry=registry, catalogue=catalogue)
"""

import datetime
import html
import json
import os
from pathlib import Path

from tools.voice_cast import render as render_module

__all__ = ["AUDITION_LINE", "DEFAULT_OUT", "catalogue_rows", "page_rows", "write_page"]

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT = "data/voice_cast/listen.html"

# The line every audition is rendered from when one is made, so a pick and a re-render are the same text.
AUDITION_LINE = "Third and six from the 28, and the crowd is on its feet."

# Where a voice's audio might already be on disk beside the page: the audition renders, a designed voice's own
# preview, and the per-person filler line (its key is fixed, so the path can be computed without rendering).
SAMPLE_DIRS = ("samples", "previews")


# ------------------------------------------------------------------------------------- rows ---
def _relative(path, base):
    """`path` as a page-relative POSIX path, or None. A relative `src` is what makes `file://` work.

    The path is not resolved: a `samples/` directory that is a symlink still reads `samples/<id>.wav` from the
    page, which is the path that works wherever the page is opened.
    """
    try:
        target = Path(path)
        if not target.is_absolute():
            target = ROOT / target
        if not target.is_file() or target.stat().st_size == 0:
            return None
        return Path(os.path.relpath(str(target), str(Path(base)))).as_posix()
    except (OSError, ValueError):
        return None


def _sample_for(voice_id, base, person_key=None, preview_path=None):
    """The first of a voice's audio files that exists beside the page, as a relative path, or None.

    The recorded `preview_path` is tried first (it is the audio of the voice that was actually designed), then the
    audition render, then the designed preview, then the person's filler. Nothing is rendered to make a row playable:
    a missing sample is a fact the page shows, not a reason to spend money when the page is built.
    """
    candidates = []
    if preview_path:
        candidates.append(preview_path)
    if voice_id:
        candidates.extend(str(Path(base) / directory / f"{voice_id}.wav") for directory in SAMPLE_DIRS)
    if person_key:
        try:
            candidates.append(str(Path(base) / "cache" / f"{render_module.filler_key(person_key)}.wav"))
        except render_module.RenderError:
            pass
    for candidate in candidates:
        found = _relative(candidate, base)
        if found:
            return found
    return None


def _person_role(person_key):
    """`gm:4821` -> ("gm", ""), `owner:CAR` -> ("owner", "CAR"), `coach:CAR:HC` -> ("coach", "CAR")."""
    head, _, rest = str(person_key or "").partition(":")
    if head not in ("gm", "owner", "media", "coach"):
        return "", ""
    if head == "owner":
        return head, rest
    if head == "coach":
        return head, rest.split(":", 1)[0]
    return head, ""


def _row(voice_id, display_name, accent, gender, kind, source, base, *, person_key=None,
         preview_path=None, detail=None, stock=None):
    role, team = _person_role(person_key)
    return {
        "uid": "|".join([source, str(voice_id or ""), str(person_key or "")]),
        "voice_id": str(voice_id or ""),
        "display_name": str(display_name or voice_id or "unknown"),
        "accent": str(accent or ""),
        "gender": str(gender or ""),
        "type": str(kind or ""),
        "source": source,
        "person_key": person_key or None,
        "role": role,
        "team": team,
        "stock": stock,
        "detail": str(detail or ""),
        "sample": _sample_for(voice_id, base, person_key=person_key, preview_path=preview_path),
    }


def page_rows(registry, base):
    """The registry's voices as page rows, in `person_key` order. A missing registry is an empty list."""
    rows = []
    for row in (registry.rows() if registry is not None else []):
        designed = not row.get("stock")
        detail = []
        if row.get("brief_sha256"):
            detail.append(f"brief {str(row['brief_sha256'])[:12]}")
        if row.get("status") and row["status"] != "active":
            detail.append(str(row["status"]))
        if row.get("approved_by"):
            detail.append(f"approved by {row['approved_by']}")
        rows.append(
            _row(
                row.get("voice_id"),
                row.get("display_name"),
                row.get("accent"),
                row.get("gender"),
                "designed" if designed else "stock",
                "registry",
                base,
                person_key=row.get("person_key"),
                preview_path=row.get("preview_path"),
                detail=" · ".join(detail),
                stock=bool(row.get("stock")),
            )
        )
    return rows


def catalogue_rows(catalogue, base):
    """The catalogue as page rows. `type` is the catalogue's own (`prebuilt`/`prompted`)."""
    rows = []
    for voice in (catalogue or ()):
        if not isinstance(voice, dict) or not voice.get("id"):
            continue
        detail = (voice.get("description") or voice.get("context") or voice.get("persona")
                  or (voice.get("prompted") or {}).get("input") or "")
        rows.append(
            _row(
                voice.get("id"),
                voice.get("display_name"),
                voice.get("accent"),
                voice.get("gender"),
                voice.get("type") or "catalogue",
                "catalogue",
                base,
                detail=detail,
                stock=True,
            )
        )
    return rows


# ------------------------------------------------------------------------------------- page ---
CSS = """
*{box-sizing:border-box}
body{margin:0;font:14px/1.45 -apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif;color:#1b1b1b;background:#f6f6f4}
header{position:sticky;top:0;z-index:20;background:#fff;border-bottom:1px solid #d8d8d8;padding:10px 16px 8px}
h1{font-size:16px;margin:0 0 2px}
.sub{color:#6b6b6b;font-size:12px}
.line{margin:7px 0 0;font-size:12px;color:#6b6b6b}
.line code{background:#f0f0ee;padding:1px 4px;border-radius:3px;color:#333}
.bar{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-top:9px}
input[type=search],select{font:inherit;padding:4px 6px;border:1px solid #d8d8d8;border-radius:4px;background:#fff}
input[type=search]{min-width:220px}
label.tog{display:flex;gap:5px;align-items:center;font-size:13px;cursor:pointer}
.rightgroup{margin-left:auto;display:flex;gap:8px;align-items:center}
.count{font-weight:600;font-variant-numeric:tabular-nums}
button.exp{font:inherit;font-weight:600;padding:5px 10px;border:1px solid #0a6b2f;background:#0a6b2f;color:#fff;border-radius:4px;cursor:pointer}
button.clr{font:inherit;padding:5px 8px;border:1px solid #d8d8d8;background:#fff;border-radius:4px;cursor:pointer}
table{width:100%;border-collapse:collapse;background:#fff}
thead th{position:sticky;top:104px;background:#fafafa;border-bottom:1px solid #d8d8d8;text-align:left;font-size:12px;color:#6b6b6b;padding:6px 8px;z-index:10}
td{border-bottom:1px solid #ececea;padding:4px 8px;vertical-align:middle}
tr:hover td{background:#f4f8f4}
tr.picked td{background:#eef7ee}
tr.nosample td{color:#8d8d88}
td.c{width:26px}
td.p{width:34px}
td.id{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:12px;color:#555}
td.n{font-weight:600}
td.d{color:#6b6b6b;font-size:12px}
button.play{font:inherit;padding:2px 7px;border:1px solid #d8d8d8;background:#fff;border-radius:4px;cursor:pointer}
button.play[disabled]{color:#b5b5b0;cursor:default}
.none{color:#a9a9a4;font-size:12px}
footer{padding:14px 16px;color:#6b6b6b;font-size:12px}
"""

JS = """
const ROWS = __ROWS__;
const LINE = __LINE__;
const MODEL = __MODEL__;
const PICKED_AT = __PICKED_AT__;
const picked = new Set();

const audio = document.getElementById('player');
const els = {
  text: document.getElementById('f-text'),
  accent: document.getElementById('f-accent'),
  gender: document.getElementById('f-gender'),
  type: document.getElementById('f-type'),
  source: document.getElementById('f-source'),
  pickedOnly: document.getElementById('f-picked'),
  count: document.getElementById('count'),
  body: document.getElementById('rows'),
  empty: document.getElementById('empty'),
};

function uniq(key){ return [...new Set(ROWS.map(r => r[key]).filter(Boolean))].sort((a,b)=>a.localeCompare(b)); }
function fill(select, values, all){
  const first = document.createElement('option');
  first.value = ''; first.textContent = all;
  select.appendChild(first);
  for (const value of values){
    const option = document.createElement('option');
    option.value = value; option.textContent = value;
    select.appendChild(option);
  }
}
fill(els.accent, uniq('accent'), 'any accent');
fill(els.gender, uniq('gender'), 'any gender');
fill(els.type, uniq('type'), 'any type');

function matches(row){
  const text = els.text.value.trim().toLowerCase();
  if (text){
    const hay = [row.voice_id, row.display_name, row.accent, row.person_key, row.detail]
      .filter(Boolean).join(' ').toLowerCase();
    if (!hay.includes(text)) return false;
  }
  if (els.accent.value && row.accent !== els.accent.value) return false;
  if (els.gender.value && row.gender !== els.gender.value) return false;
  if (els.type.value && row.type !== els.type.value) return false;
  if (els.source.value && row.source !== els.source.value) return false;
  if (els.pickedOnly.checked && !picked.has(row.uid)) return false;
  return true;
}

function cell(tr, text, className){
  const td = document.createElement('td');
  if (className) td.className = className;
  td.textContent = text;
  tr.appendChild(td);
  return td;
}

function play(row, button){
  if (!row.sample) return;
  audio.src = row.sample;
  audio.play().catch(() => {});
}

function render(){
  els.body.textContent = '';
  const shown = ROWS.filter(matches);
  for (const row of shown){
    const tr = document.createElement('tr');
    if (!row.sample) tr.className = 'nosample';
    if (picked.has(row.uid)) tr.className = (tr.className + ' picked').trim();

    const tick = document.createElement('input');
    tick.type = 'checkbox';
    tick.checked = picked.has(row.uid);
    tick.title = 'pick this voice for the export';
    tick.addEventListener('change', () => {
      if (tick.checked) picked.add(row.uid); else picked.delete(row.uid);
      tr.classList.toggle('picked', tick.checked);
      count();
      if (els.pickedOnly.checked) render();
    });
    const tdTick = document.createElement('td');
    tdTick.className = 'c';
    tdTick.appendChild(tick);
    tr.appendChild(tdTick);

    const tdPlay = document.createElement('td');
    tdPlay.className = 'p';
    if (row.sample){
      const button = document.createElement('button');
      button.className = 'play';
      button.type = 'button';
      button.textContent = '\\u25B6';
      button.title = 'play ' + row.sample;
      button.addEventListener('click', () => play(row, button));
      tdPlay.appendChild(button);
    } else {
      const none = document.createElement('span');
      none.className = 'none';
      none.textContent = '\\u2014';
      tdPlay.appendChild(none);
    }
    tr.appendChild(tdPlay);

    cell(tr, row.display_name, 'n');
    cell(tr, row.voice_id, 'id');
    cell(tr, row.accent || '\\u2014');
    cell(tr, row.gender || '\\u2014');
    cell(tr, row.type || '\\u2014');
    cell(tr, row.source);
    cell(tr, row.person_key || '\\u2014');
    cell(tr, row.sample || 'no sample', 'd');
    cell(tr, row.detail || '', 'd');
    els.body.appendChild(tr);
  }
  els.empty.hidden = shown.length !== 0;
  count(shown.length);
}

function count(shown){
  const total = shown === undefined ? ROWS.filter(matches).length : shown;
  els.count.textContent = `${total} of ${ROWS.length} shown \\u00b7 ${picked.size} picked`;
}

function exportPicks(){
  // One pick per row (uid), never one per voice: two people can share a catalogue voice, and a
  // voice-keyed export silently dropped the second person's approval (audit-c1 L4 under M3).
  const seen = new Set();
  const picks = [];
  for (const row of ROWS){
    if (!picked.has(row.uid) || seen.has(row.uid)) continue;
    seen.add(row.uid);
    const pick = {voice_id: row.voice_id, display_name: row.display_name, accent: row.accent,
                  gender: row.gender, type: row.type};
    if (row.person_key) pick.person_key = row.person_key;
    picks.push(pick);
  }
  const payload = {picked_at: PICKED_AT, line: LINE, model: MODEL, picks: picks};
  const blob = new Blob([JSON.stringify(payload, null, 2) + '\\n'], {type: 'application/json'});
  const href = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = href;
  link.download = 'picks.json';
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(href), 1000);
}

document.getElementById('export').addEventListener('click', exportPicks);
document.getElementById('clear').addEventListener('click', () => {
  els.text.value = ''; els.accent.value = ''; els.gender.value = ''; els.type.value = '';
  els.source.value = ''; els.pickedOnly.checked = false; render();
});
for (const el of [els.text, els.accent, els.gender, els.type, els.source, els.pickedOnly]){
  el.addEventListener('input', render);
  el.addEventListener('change', render);
}
render();
"""


def _embedded(value):
    """JSON that cannot close the `<script>` it sits in (`</script>` inside a name, say)."""
    return json.dumps(value, ensure_ascii=False).replace("</", "<\\/")


def _page(rows, *, line, model, picked_at):
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Voice cast — listen and pick</title>
<style>
{CSS}</style>
</head>
<body>
<header>
  <h1>Voice cast — listen and pick</h1>
  <div class="sub">{len(rows)} voices: the registry and the catalogue. Tick the ones that sound right, then
    <b>Export picks</b> to download <code>picks.json</code>.</div>
  <div class="line">Audition line: <code>{html.escape(line)}</code> · model <code>{html.escape(model)}</code> · page built {html.escape(picked_at)}</div>
  <div class="bar">
    <input type="search" id="f-text" placeholder="search name, id, accent, person">
    <select id="f-accent" aria-label="accent"></select>
    <select id="f-gender" aria-label="gender"></select>
    <select id="f-type" aria-label="type"></select>
    <select id="f-source" aria-label="source">
      <option value="">registry + catalogue</option>
      <option value="registry">registry only</option>
      <option value="catalogue">catalogue only</option>
    </select>
    <label class="tog"><input type="checkbox" id="f-picked"> picked only</label>
    <div class="rightgroup">
      <span class="count" id="count">0 of 0 shown</span>
      <button class="clr" type="button" id="clear">clear filters</button>
      <button class="exp" type="button" id="export">Export picks</button>
    </div>
  </div>
</header>
<audio id="player" preload="none" controls></audio>
<table>
  <thead>
    <tr><th>pick</th><th>play</th><th>name</th><th>voice id</th><th>accent</th><th>gender</th>
      <th>type</th><th>source</th><th>person</th><th>sample</th><th>notes</th></tr>
  </thead>
  <tbody id="rows"></tbody>
</table>
<p class="none" id="empty" hidden>no voice matches these filters</p>
<footer>Rows without a sample say <i>no sample</i>: nothing is rendered to build this page.
  Picks are your approval list; the registry is not changed here.</footer>
<script>
{JS.replace("__ROWS__", _embedded(rows))
    .replace("__LINE__", _embedded(line))
    .replace("__MODEL__", _embedded(model))
    .replace("__PICKED_AT__", _embedded(picked_at))}
</script>
</body>
</html>
"""


# ------------------------------------------------------------------------------------ write ---
def write_page(out=DEFAULT_OUT, *, registry, catalogue, line=AUDITION_LINE,
               model=render_module.DEFAULT_MODEL, picked_at=None):
    """Write the listen page and return its path.

    `registry` is a `Registry` (its `rows()` is read; nothing is written) and `catalogue` the list
    `design.load_library()` returns. Samples are looked for beside the page, which is why `out` is where the
    `samples/`, `previews/` and `cache/` directories live — the default `data/voice_cast/listen.html` sits next to
    all three.
    """
    path = Path(out)
    if not path.is_absolute():
        path = ROOT / path
    path.parent.mkdir(parents=True, exist_ok=True)
    base = path.parent

    rows = page_rows(registry, base) + catalogue_rows(catalogue, base)
    if picked_at is None:
        picked_at = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    text = _page(rows, line=line, model=model, picked_at=picked_at)
    path.write_text(text, encoding="utf-8")
    return path
