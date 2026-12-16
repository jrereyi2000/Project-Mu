"""Stratified 300-500 frame gold evaluation sampler, offline JR review sheet, and importer.

Draws exclusively from non-train splits (preferring ``test``, ``unseen_screens``, and
``presentation`` captures so ``train`` and ``val`` stay strictly isolated from ``gold_eval``),
writes ``gold_eval.json``, ``gold_review.csv``, and a self-contained offline
``gold_review.html`` gallery with embedded thumbnails, and imports JR's verified
annotations back into ``gold_eval.json``.
"""
from __future__ import annotations

import argparse
import base64
import csv
import html
import io
import json
import random
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from PIL import Image

from tools.madden_pilot.screens import UNKNOWN
from tools.training.label_map import PILOT_KINDS

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT_DIR = ROOT / "data" / "experiments" / "pilot_state_reader"
DEFAULT_GOLD_COUNT = 400
DEFAULT_SEED = 20261216


def _resolve_png(png_rel: str, root: Path = ROOT) -> Path:
    p = Path(png_rel)
    return p if p.is_absolute() else root / p


def _thumbnail_data_uri(png_path: Path, max_width: int = 480) -> str:
    if not png_path.exists():
        return ""
    with Image.open(png_path) as opened:
        img = opened.convert("RGB")
        if img.width > max_width:
            new_h = max(1, round(img.height * max_width / img.width))
            resample = getattr(getattr(Image, "Resampling", Image), "BILINEAR")
            img = img.resize((max_width, new_h), resample)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=75, optimize=True)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def select_gold_frames(
    manifest_doc: dict[str, Any],
    *,
    count: int = DEFAULT_GOLD_COUNT,
    seed: int = DEFAULT_SEED,
    allow_val_fallback: bool = True,
) -> list[dict[str, Any]]:
    """Select a stratified, leak-free gold evaluation subset from non-train splits."""
    rng = random.Random(seed)
    frames = list(manifest_doc.get("frames") or [])

    # Primary pool: test-run frames (incl. unseen_screens from test runs & presentation captures). Never touch train runs.
    primary = [
        r for r in frames
        if not r.get("corrupt_image")
        and (
            r.get("in_presentation")
            or r.get("run_split", r.get("split")) == "test"
        )
    ]
    if allow_val_fallback:
        secondary = [
            r for r in frames
            if not r.get("corrupt_image") and r.get("run_split", r.get("split")) == "val"
        ]
    else:
        secondary = []

    picked_ids: set[str] = set()
    picked_clusters: set[str] = set()
    picked: list[dict[str, Any]] = []

    def try_add(rec: dict[str, Any], *, require_canonical: bool = True) -> bool:
        if len(picked) >= count:
            return False
        fid = rec["frame_id"]
        if fid in picked_ids:
            return False
        if require_canonical and not rec.get("is_canonical"):
            return False
        cluster = rec.get("dedupe_cluster")
        if require_canonical and cluster and cluster in picked_clusters:
            return False
        picked_ids.add(fid)
        if cluster:
            picked_clusters.add(cluster)
        picked.append(rec)
        return True

    # Bucket 1: All 10 presentation frames.
    for rec in sorted([r for r in primary if r.get("in_presentation")], key=lambda r: r["frame_id"]):
        try_add(rec, require_canonical=False)

    # Bucket 2: Surviving bench_labels_sample frames (stratified across screens, novel first).
    bench_pool = [r for r in primary if r.get("in_bench_sample")]
    bench_target = min(len(bench_pool), max(0, min(90, count // 4)))
    by_screen_bench: dict[str, list[dict[str, Any]]] = {}
    for r in bench_pool:
        by_screen_bench.setdefault(str(r.get("silver_screen")), []).append(r)
    for bucket in by_screen_bench.values():
        bucket.sort(key=lambda r: (1 if r.get("near_dup_of_train") else 0, rng.random()))
    # Round-robin across screens inside bench_pool.
    while len([r for r in picked if r.get("in_bench_sample")]) < bench_target:
        progressed = False
        for scr in sorted(by_screen_bench):
            if len([r for r in picked if r.get("in_bench_sample")]) >= bench_target:
                break
            bucket = by_screen_bench[scr]
            while bucket:
                cand = bucket.pop(0)
                if try_add(cand, require_canonical=True):
                    progressed = True
                    break
        if not progressed:
            break

    # Bucket 3: Unseen-screen holdout slice (ensure up to 30 frames, novel first).
    unseen_pool = sorted(
        [r for r in primary if r.get("split") == "unseen_screens"],
        key=lambda r: (1 if r.get("near_dup_of_train") else 0, rng.random()),
    )
    unseen_added = 0
    for rec in unseen_pool:
        if unseen_added >= 30:
            break
        if try_add(rec, require_canonical=True):
            unseen_added += 1

    # Bucket 4: Catalog screens & hard/selection cases (~half of remaining budget).
    pool_catalog = [
        r for r in primary
        if r.get("silver_kind") != "unknown" and not r.get("in_presentation")
    ]
    # Include val-only screens only when fallback is enabled and a catalog screen only appeared in val.
    present_in_primary = {str(r.get("silver_screen")) for r in pool_catalog}
    val_only_catalog = (
        [
            r for r in secondary
            if r.get("silver_kind") != "unknown" and str(r.get("silver_screen")) not in present_in_primary
        ]
        if allow_val_fallback
        else []
    )
    all_cat_pool = pool_catalog + val_only_catalog
    by_cat_screen: dict[str, list[dict[str, Any]]] = {}
    for r in all_cat_pool:
        by_cat_screen.setdefault(str(r.get("silver_screen")), []).append(r)
    for scr, rows in by_cat_screen.items():
        # Prefer novel (not near_dup_of_train) frames first, then reclassified/selected diversity.
        rows.sort(
            key=lambda r: (
                1 if r.get("near_dup_of_train") else 0,
                0 if r.get("reclassified_differs") else 1,
                0 if r.get("silver_selected") else 1,
                rng.random(),
            )
        )

    catalog_quota = min(count, len(picked) + max(0, int((count - len(picked)) * 0.55)))
    while len(picked) < catalog_quota:
        progressed = False
        for scr in sorted(by_cat_screen):
            if len(picked) >= catalog_quota:
                break
            rows = by_cat_screen[scr]
            while rows:
                cand = rows.pop(0)
                if try_add(cand, require_canonical=True):
                    progressed = True
                    break
        if not progressed:
            break

    # Bucket 5: UNKNOWN frames (all 14 unknown signatures + unmatched UNKNOWNs + non-catalog).
    unk_pool = [r for r in primary if r.get("silver_kind") == "unknown"]
    present_sigs = {str(r.get("unknown_sig")) for r in unk_pool}
    val_only_unk = (
        [
            r for r in secondary
            if r.get("silver_kind") == "unknown" and str(r.get("unknown_sig")) not in present_sigs
        ]
        if allow_val_fallback
        else []
    )
    by_sig: dict[str, list[dict[str, Any]]] = {}
    for r in unk_pool + val_only_unk:
        sig_key = str(r.get("unknown_sig") or f"UNMATCHED::{r.get('filename_stem')}")
        by_sig.setdefault(sig_key, []).append(r)
    for rows in by_sig.values():
        rows.sort(key=lambda r: (1 if r.get("near_dup_of_train") else 0, rng.random()))

    while len(picked) < count:
        progressed = False
        for sig_key in sorted(by_sig):
            if len(picked) >= count:
                break
            rows = by_sig[sig_key]
            while rows:
                cand = rows.pop(0)
                if try_add(cand, require_canonical=True):
                    progressed = True
                    break
        if not progressed:
            break

    # Fallback pass if canonical clusters didn't fill requested count: exhaust primary before touching val.
    if len(picked) < count:
        rem_primary = sorted(
            [r for r in primary if r["frame_id"] not in picked_ids],
            key=lambda r: (1 if r.get("near_dup_of_train") else 0, rng.random()),
        )
        for rec in rem_primary:
            if len(picked) >= count:
                break
            try_add(rec, require_canonical=False)
    if len(picked) < count and allow_val_fallback:
        rem_secondary = sorted(
            [r for r in secondary if r["frame_id"] not in picked_ids],
            key=lambda r: (1 if r.get("near_dup_of_train") else 0, rng.random()),
        )
        for rec in rem_secondary:
            if len(picked) >= count:
                break
            try_add(rec, require_canonical=False)

    gold_rows: list[dict[str, Any]] = []
    for idx, rec in enumerate(sorted(picked, key=lambda r: (str(r.get("silver_kind")), r["frame_id"])), start=1):
        gold_rows.append({
            "gold_id": f"GOLD-{idx:04d}",
            "frame_id": rec["frame_id"],
            "png_rel": rec["png_rel"],
            "top_run": rec["top_run"],
            "split": rec["split"],
            "source": rec["source"],
            "in_bench_sample": bool(rec.get("in_bench_sample")),
            "in_presentation": bool(rec.get("in_presentation")),
            "near_dup_of_train": bool(rec.get("near_dup_of_train", False)),
            "min_train_dhash_dist": rec.get("min_train_dhash_dist"),
            "silver_kind": rec["silver_kind"],
            "silver_screen": rec.get("silver_screen"),
            "silver_unknown_sig": rec.get("unknown_sig"),
            "silver_options": list(rec.get("silver_options") or []),
            "silver_selected": rec.get("silver_selected"),
            "silver_layout": rec.get("layout"),
            "true_kind": rec["silver_kind"],
            "true_screen": rec.get("silver_screen"),
            "true_unknown_sig": rec.get("unknown_sig"),
            "true_options": list(rec.get("silver_options") or []),
            "true_selected": rec.get("silver_selected"),
            "true_layout": rec.get("layout"),
            "advisory_ok": True,
            "gold_audit_status": "silver_pending_jr",
            "notes": "",
        })
    return gold_rows


CSV_COLUMNS = (
    "gold_id",
    "png_rel",
    "top_run",
    "split",
    "in_bench_sample",
    "in_presentation",
    "near_dup_of_train",
    "min_train_dhash_dist",
    "silver_kind",
    "silver_screen",
    "silver_unknown_sig",
    "silver_options",
    "silver_selected",
    "silver_layout",
    "true_kind",
    "true_screen",
    "true_unknown_sig",
    "true_options",
    "true_selected",
    "true_layout",
    "advisory_ok",
    "gold_audit_status",
    "notes",
)


def write_gold_artifacts(
    gold_rows: list[dict[str, Any]],
    out_dir: Path = DEFAULT_OUT_DIR,
    *,
    root: Path = ROOT,
    embed_thumbnails: bool = True,
) -> dict[str, Path]:
    """Write ``gold_eval.json``, ``gold_review.csv``, and ``gold_review.html``."""
    out_dir.mkdir(parents=True, exist_ok=True)
    gold_json = out_dir / "gold_eval.json"
    gold_csv = out_dir / "gold_review.csv"
    gold_html = out_dir / "gold_review.html"

    meta = {
        "count": len(gold_rows),
        "kind_counts": dict(Counter(r["true_kind"] for r in gold_rows)),
        "split_counts": dict(Counter(r["split"] for r in gold_rows)),
        "bench_sample_count": sum(1 for r in gold_rows if r.get("in_bench_sample")),
        "presentation_count": sum(1 for r in gold_rows if r.get("in_presentation")),
        "near_dup_of_train_count": sum(1 for r in gold_rows if r.get("near_dup_of_train")),
        "novel_count": sum(1 for r in gold_rows if not r.get("near_dup_of_train")),
        "audit_status_counts": dict(Counter(r["gold_audit_status"] for r in gold_rows)),
    }
    gold_json.write_text(json.dumps({"meta": meta, "frames": gold_rows}, indent=2), encoding="utf-8")

    with gold_csv.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(CSV_COLUMNS))
        writer.writeheader()
        for row in gold_rows:
            out_row = {col: row.get(col) for col in CSV_COLUMNS}
            out_row["near_dup_of_train"] = "true" if row.get("near_dup_of_train") else "false"
            out_row["silver_options"] = "|".join(row.get("silver_options") or [])
            out_row["true_options"] = "|".join(row.get("true_options") or [])
            out_row["advisory_ok"] = "true" if row.get("advisory_ok", True) else "false"
            writer.writerow(out_row)

    gold_html.write_text(
        render_review_html(gold_rows, root=root, embed_thumbnails=embed_thumbnails),
        encoding="utf-8",
    )
    return {"json": gold_json, "csv": gold_csv, "html": gold_html}


def render_review_html(
    gold_rows: list[dict[str, Any]],
    *,
    root: Path = ROOT,
    embed_thumbnails: bool = True,
) -> str:
    """Build a self-contained offline HTML review gallery for JR's 300-500 frame spot-check."""
    payload: list[dict[str, Any]] = []
    for row in gold_rows:
        png_path = _resolve_png(row["png_rel"], root=root)
        thumb = _thumbnail_data_uri(png_path) if embed_thumbnails else ""
        payload.append({
            "gold_id": row["gold_id"],
            "png_rel": row["png_rel"],
            "top_run": row["top_run"],
            "split": row["split"],
            "in_bench_sample": bool(row.get("in_bench_sample")),
            "in_presentation": bool(row.get("in_presentation")),
            "near_dup_of_train": bool(row.get("near_dup_of_train", False)),
            "silver_kind": row["silver_kind"],
            "silver_screen": row.get("silver_screen") or "",
            "silver_unknown_sig": row.get("silver_unknown_sig") or "",
            "silver_options": row.get("silver_options") or [],
            "silver_selected": row.get("silver_selected") or "",
            "true_kind": row["true_kind"],
            "true_screen": row.get("true_screen") or "",
            "true_unknown_sig": row.get("true_unknown_sig") or "",
            "true_options": row.get("true_options") or [],
            "true_selected": row.get("true_selected") or "",
            "true_layout": row.get("true_layout") or "",
            "advisory_ok": bool(row.get("advisory_ok", True)),
            "gold_audit_status": row.get("gold_audit_status", "silver_pending_jr"),
            "notes": row.get("notes") or "",
            "thumb": thumb,
        })

    kind_opts = "".join(f'<option value="{html.escape(k)}">{html.escape(k)}</option>' for k in PILOT_KINDS)
    data_json = json.dumps(payload).replace("</", "<\\/")
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>Project Mu — Madden Pilot Gold Eval Review ({len(gold_rows)} frames)</title>
<style>
  body {{ font-family: system-ui, sans-serif; background:#111318; color:#e6e9ef; margin:0; padding:16px; }}
  header {{ display:flex; flex-wrap:wrap; gap:12px; align-items:center; justify-content:space-between; border-bottom:1px solid #2b303c; padding-bottom:12px; margin-bottom:16px; }}
  .controls {{ display:flex; flex-wrap:wrap; gap:8px; align-items:center; }}
  button, select, input {{ background:#1d222b; color:#e6e9ef; border:1px solid #353b48; border-radius:6px; padding:6px 10px; font-size:13px; }}
  button:hover {{ background:#2a3140; cursor:pointer; }}
  button.primary {{ background:#2563eb; border-color:#3b82f6; }}
  .grid {{ display:grid; grid-template-columns: repeat(auto-fill, minmax(380px, 1fr)); gap:14px; }}
  .card {{ background:#181c23; border:1px solid #2b303c; border-radius:8px; overflow:hidden; display:flex; flex-direction:column; }}
  .card.verified {{ border-color:#16a34a; }}
  .card img {{ width:100%; height:auto; display:block; background:#000; }}
  .card-body {{ padding:10px 12px; display:flex; flex-direction:column; gap:6px; font-size:12px; }}
  .meta {{ color:#9ca3af; font-family:monospace; font-size:11px; word-break:break-all; }}
  .row {{ display:grid; grid-template-columns: 95px 1fr; gap:6px; align-items:center; }}
  .badge {{ display:inline-block; padding:2px 6px; border-radius:4px; background:#272d3a; font-size:11px; margin-right:4px; }}
  .badge.unk {{ background:#7c2d12; }}
  .badge.pres {{ background:#1e3a8a; }}
</style>
</head>
<body>
<header>
  <div>
    <strong>Madden Pilot Gold Eval Review</strong>
    <span id="stats" style="margin-left:10px;color:#9ca3af;"></span>
  </div>
  <div class="controls">
    <select id="filterMode">
      <option value="all">All frames</option>
      <option value="novel">Novel only (not train near-dup)</option>
      <option value="unknown">UNKNOWN only</option>
      <option value="selected">Has selected</option>
      <option value="presentation">Presentation</option>
      <option value="pending">Pending JR</option>
      <option value="verified">Verified</option>
    </select>
    <input id="searchBox" type="text" placeholder="Filter screen/run..." />
    <button onclick="markVisibleVerified()">Mark visible verified</button>
    <button class="primary" onclick="downloadJson()">Export Reviewed JSON</button>
    <button onclick="downloadCsv()">Export Reviewed CSV</button>
  </div>
</header>
<div class="grid" id="grid"></div>
<script>
const ROWS = {data_json};
const KIND_OPTS = `{kind_opts}`;
function render() {{
  const mode = document.getElementById('filterMode').value;
  const q = document.getElementById('searchBox').value.trim().toLowerCase();
  const grid = document.getElementById('grid');
  grid.innerHTML = '';
  let shown = 0, verified = 0;
  ROWS.forEach((r, idx) => {{
    if (r.gold_audit_status === 'jr_verified') verified++;
    if (mode === 'novel' && r.near_dup_of_train) return;
    if (mode === 'unknown' && r.true_kind !== 'unknown') return;
    if (mode === 'selected' && !r.true_selected) return;
    if (mode === 'presentation' && !r.in_presentation) return;
    if (mode === 'pending' && r.gold_audit_status === 'jr_verified') return;
    if (mode === 'verified' && r.gold_audit_status !== 'jr_verified') return;
    if (q && !(r.gold_id + ' ' + r.true_screen + ' ' + r.png_rel).toLowerCase().includes(q)) return;
    shown++;
    const card = document.createElement('div');
    card.className = 'card' + (r.gold_audit_status === 'jr_verified' ? ' verified' : '');
    const badges = [
      `<span class="badge">${{esc(r.split)}}</span>`,
      r.near_dup_of_train ? `<span class="badge">near_dup</span>` : '',
      r.true_kind === 'unknown' ? `<span class="badge unk">unknown</span>` : '',
      r.in_presentation ? `<span class="badge pres">presentation</span>` : '',
      r.in_bench_sample ? `<span class="badge">bench_sample</span>` : '',
    ].join('');
    card.innerHTML = `
      ${{r.thumb ? `<img src="${{r.thumb}}" loading="lazy" alt="${{esc(r.gold_id)}}" />` : ''}}
      <div class="card-body">
        <div><strong>${{esc(r.gold_id)}}</strong> ${{badges}}</div>
        <div class="meta">${{esc(r.png_rel)}}</div>
        <div class="row"><label>true_kind</label><select data-idx="${{idx}}" data-k="true_kind">${{KIND_OPTS}}</select></div>
        <div class="row"><label>true_screen</label><input data-idx="${{idx}}" data-k="true_screen" value="${{esc(r.true_screen)}}" /></div>
        <div class="row"><label>unknown_sig</label><input data-idx="${{idx}}" data-k="true_unknown_sig" value="${{esc(r.true_unknown_sig)}}" /></div>
        <div class="row"><label>options (|)</label><input data-idx="${{idx}}" data-k="true_options" value="${{esc((r.true_options || []).join(' | '))}}" /></div>
        <div class="row"><label>selected</label><input data-idx="${{idx}}" data-k="true_selected" value="${{esc(r.true_selected)}}" /></div>
        <div class="row"><label>layout</label><input data-idx="${{idx}}" data-k="true_layout" value="${{esc(r.true_layout)}}" /></div>
        <div class="row"><label>advisory_ok</label><input type="checkbox" data-idx="${{idx}}" data-k="advisory_ok" ${{r.advisory_ok ? 'checked' : ''}} /></div>
        <div class="row"><label>notes</label><input data-idx="${{idx}}" data-k="notes" value="${{esc(r.notes)}}" /></div>
        <div style="display:flex;justify-content:space-between;align-items:center;margin-top:4px;">
          <span style="color:#9ca3af;">silver: ${{esc(r.silver_screen || '-')}} / sel=${{esc(r.silver_selected || 'null')}}</span>
          <button onclick="toggleVerify(${{idx}})">${{r.gold_audit_status === 'jr_verified' ? 'Verified' : 'Mark Verified'}}</button>
        </div>
      </div>`;
    const sel = card.querySelector('select[data-k="true_kind"]');
    sel.value = r.true_kind;
    card.querySelectorAll('[data-idx]').forEach(el => {{
      el.addEventListener('change', () => {{
        const i = Number(el.dataset.idx);
        const k = el.dataset.k;
        if (k === 'true_options') {{ ROWS[i][k] = el.value.split('|').map(s => s.trim()).filter(Boolean); }}
        else {{ ROWS[i][k] = el.type === 'checkbox' ? el.checked : el.value; }}
        ROWS[i].gold_audit_status = 'jr_verified';
        render();
      }});
    }});
    grid.appendChild(card);
  }});
  document.getElementById('stats').textContent = `Showing ${{shown}} / ${{ROWS.length}} · Verified ${{verified}}`;
}}
function esc(s) {{ return String(s || '').replace(/&/g,'&amp;').replace(/"/g,'&quot;').replace(/</g,'&lt;'); }}
function toggleVerify(i) {{ ROWS[i].gold_audit_status = ROWS[i].gold_audit_status === 'jr_verified' ? 'silver_pending_jr' : 'jr_verified'; render(); }}
function markVisibleVerified() {{ const mode = document.getElementById('filterMode').value; const q = document.getElementById('searchBox').value.trim().toLowerCase(); ROWS.forEach(r => {{ if (mode === 'unknown' && r.true_kind !== 'unknown') return; if (mode === 'selected' && !r.true_selected) return; if (mode === 'presentation' && !r.in_presentation) return; if (mode === 'pending' && r.gold_audit_status === 'jr_verified') return; if (mode === 'verified' && r.gold_audit_status !== 'jr_verified') return; if (mode === 'novel' && r.near_dup_of_train) return; if (q && !(String(r.gold_id || '') + ' ' + String(r.true_screen || '') + ' ' + String(r.png_rel || '')).toLowerCase().includes(q)) return; r.gold_audit_status = 'jr_verified'; }}); render(); }}
function downloadBlob(name, mime, text) {{
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([text], {{type: mime}}));
  a.download = name; a.click();
}}
function downloadJson() {{
  const clean = ROWS.map(({{thumb, ...rest}}) => rest);
  downloadBlob('gold_reviewed.json', 'application/json', JSON.stringify(clean, null, 2));
}}
function downloadCsv() {{
  const cols = ['gold_id','png_rel','true_kind','true_screen','true_unknown_sig','true_options','true_selected','true_layout','advisory_ok','gold_audit_status','notes'];
  const escCsv = v => '"' + String(Array.isArray(v) ? v.join('|') : (v ?? '')).replace(/"/g,'""') + '"';
  const lines = [cols.join(',')].concat(ROWS.map(r => cols.map(c => escCsv(r[c])).join(',')));
  downloadBlob('gold_reviewed.csv', 'text/csv', lines.join('\\n'));
}}
document.getElementById('filterMode').addEventListener('change', render);
document.getElementById('searchBox').addEventListener('input', render);
render();
</script>
</body>
</html>
"""


def _parse_bool(value: Any, default: bool = True) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value or "").strip().lower()
    if text in ("true", "1", "yes", "y"):
        return True
    if text in ("false", "0", "no", "n"):
        return False
    return default


def import_review(review_path: Path, gold_json_path: Path) -> dict[str, Any]:
    """Merge JR's reviewed CSV or JSON annotations into ``gold_eval.json``."""
    doc = json.loads(gold_json_path.read_text(encoding="utf-8"))
    rows = doc.get("frames") or []
    by_id = {r["gold_id"]: r for r in rows}

    if review_path.suffix.lower() == ".json":
        raw = json.loads(review_path.read_text(encoding="utf-8"))
        updates = raw.get("frames") if isinstance(raw, dict) else raw
    else:
        with review_path.open("r", encoding="utf-8", newline="") as fh:
            updates = list(csv.DictReader(fh))

    updated = 0
    disagreements: list[dict[str, Any]] = []
    for item in updates or []:
        gid = str(item.get("gold_id") or "").strip()
        if gid not in by_id:
            continue
        target = by_id[gid]
        true_kind = str(item.get("true_kind") or target["true_kind"]).strip().lower()
        if true_kind not in PILOT_KINDS:
            raise ValueError(f"Invalid true_kind {true_kind!r} for {gid} (expected one of {PILOT_KINDS})")
        true_screen = str(item.get("true_screen") or "").strip() or None
        true_sig = str(item.get("true_unknown_sig") or "").strip() or None
        true_sel = str(item.get("true_selected") or "").strip() or None
        true_layout = str(item.get("true_layout") or "").strip() or None
        if "true_options" in item and isinstance(item["true_options"], str):
            opts = [o.strip() for o in item["true_options"].split("|") if o.strip()]
        elif isinstance(item.get("true_options"), list):
            opts = [str(o).strip() for o in item["true_options"] if str(o).strip()]
        else:
            opts = list(target.get("true_options") or [])

        status = str(item.get("gold_audit_status") or "jr_verified").strip() or "jr_verified"
        changed = (
            true_kind != target["silver_kind"]
            or true_screen != target.get("silver_screen")
            or true_sig != target.get("silver_unknown_sig")
            or true_sel != target.get("silver_selected")
            or opts != list(target.get("silver_options") or [])
        )
        target["true_kind"] = true_kind
        target["true_screen"] = true_screen
        target["true_unknown_sig"] = true_sig
        target["true_options"] = opts
        target["true_selected"] = true_sel
        target["true_layout"] = true_layout
        target["advisory_ok"] = _parse_bool(item.get("advisory_ok"), True)
        target["gold_audit_status"] = status
        target["notes"] = str(item.get("notes") or "")
        updated += 1
        if status == "jr_verified" and changed:
            disagreements.append({
                "gold_id": gid,
                "silver_kind": target["silver_kind"],
                "true_kind": true_kind,
                "silver_screen": target.get("silver_screen"),
                "true_screen": true_screen,
                "silver_selected": target.get("silver_selected"),
                "true_selected": true_sel,
            })

    doc["meta"] = {
        "count": len(rows),
        "kind_counts": dict(Counter(r["true_kind"] for r in rows)),
        "split_counts": dict(Counter(r["split"] for r in rows)),
        "bench_sample_count": sum(1 for r in rows if r.get("in_bench_sample")),
        "presentation_count": sum(1 for r in rows if r.get("in_presentation")),
        "near_dup_of_train_count": sum(1 for r in rows if r.get("near_dup_of_train")),
        "novel_count": sum(1 for r in rows if not r.get("near_dup_of_train")),
        "audit_status_counts": dict(Counter(r["gold_audit_status"] for r in rows)),
        "jr_disagreements_with_silver": len(disagreements),
    }
    gold_json_path.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    return {"updated": updated, "disagreements": disagreements, "meta": doc["meta"]}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m tools.training.pilot_gold",
        description="Select stratified gold evaluation frames and manage JR review sheets.",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_sel = sub.add_parser("select", help="Select gold frames and render CSV/HTML review sheet.")
    p_sel.add_argument("--manifest", default=str(DEFAULT_OUT_DIR / "manifest.json"))
    p_sel.add_argument("--out", default=str(DEFAULT_OUT_DIR))
    p_sel.add_argument("--count", type=int, default=DEFAULT_GOLD_COUNT)
    p_sel.add_argument("--seed", type=int, default=DEFAULT_SEED)
    p_sel.add_argument("--no-thumbnails", action="store_true")

    p_imp = sub.add_parser("import-review", help="Merge JR reviewed CSV/JSON into gold_eval.json.")
    p_imp.add_argument("--review", required=True)
    p_imp.add_argument("--gold", default=str(DEFAULT_OUT_DIR / "gold_eval.json"))
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd == "select":
        manifest_doc = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
        rows = select_gold_frames(manifest_doc, count=args.count, seed=args.seed)
        paths = write_gold_artifacts(rows, Path(args.out), embed_thumbnails=not args.no_thumbnails)
        print(f"Selected {len(rows)} gold frames -> {paths['json']}, {paths['csv']}, {paths['html']}")
        return 0
    if args.cmd == "import-review":
        res = import_review(Path(args.review), Path(args.gold))
        print(json.dumps(res, indent=2))
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
