"""Seasonal portrait review sheet and human verdict command
(SEASONAL_PORTRAIT_PLAN.md §2.7, §4, U4).

Each season gets one standalone static HTML sheet (no server, no network) with one card per planned
or approved player: the previous approved portrait (or the immutable base reference) beside the latest
candidate attempt (or the approved season image), the player context and appearance before/after, the
planned change reasons/rule ids, the jewelry gate numbers (personality primary + secondary weights),
the pass provenance (route/backend/model/prompt sha/seed) and the exact ``mark`` command with the
attempt ID. Images are inlined as base64 JPEG data URIs, like ``headshots/portraits/review.py``;
missing images are labelled, and every value is HTML-escaped.

``mark_attempt(season, key, verdict, note=None, *, attempt=None)`` is the only path that approves a
seasonal portrait: ``ok`` promotes one successful attempt through
``season_store.promote_approved``; ``reject`` records ``qa.eyeball = "reject"`` on that attempt only
via ``season_store.reject_attempt`` and leaves any prior approved season manifest and image
byte-identical. An unknown key/attempt or invalid verdict raises before anything is written.

Env: MU_PORTRAIT_DIR (the portrait tree, read through ``store``/``season_store``).
"""
from __future__ import annotations

import base64
import html
import io
import json
import os
import tempfile as tempfile_mod
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Mapping

from PIL import Image

from headshots.portraits import season_store
from headshots.portraits import store

VERDICTS = ("ok", "reject")
EMBED_MAX_EDGE = 640
EMBED_QUALITY = 88
SHEET_NAME = "review.html"

CSS = """
:root { --bg:#0f1216; --card:#171c22; --border:#2a323c; --fg:#e6ebf1; --muted:#93a1b1;
        --ok:#34d399; --reject:#fb7185; --accent:#60a5fa; --warn:#fbbf24; }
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
            grid-template-columns: repeat(auto-fill, minmax(420px, 1fr)); }
.card { position:relative; background:var(--card); border:1px solid var(--border); border-radius:12px;
        padding:14px; display:flex; flex-direction:column; gap:10px; }
.card.state-approved, .card.state-carry_forward { border-color: rgba(52,211,153,.45); }
.card.state-rejected { border-color: rgba(251,113,133,.5); }
.badge { position:absolute; top:10px; right:12px; font-size:11px; font-weight:700; letter-spacing:.04em;
         text-transform:uppercase; padding:2px 7px; border-radius:999px; border:1px solid var(--border);
         color:var(--muted); }
.state-approved .badge, .state-carry_forward .badge { color:var(--ok); border-color: rgba(52,211,153,.45); }
.state-rejected .badge { color:var(--reject); border-color: rgba(251,113,133,.5); }
.pair { display:grid; grid-template-columns:1fr 1fr; gap:8px; }
figure { margin:0; }
figure img { width:100%; aspect-ratio: 896 / 1152; object-fit:cover; background:#fff; border-radius:8px;
             border:1px solid var(--border); display:block; }
figcaption { font-size:11px; color:var(--muted); margin-top:4px; text-align:center; }
.missing { width:100%; aspect-ratio:896/1152; border-radius:8px; border:1px dashed var(--border);
           display:flex; align-items:center; justify-content:center; color:var(--warn); font-size:12px;
           padding:8px; text-align:center; }
h2 { font-size:15px; margin:2px 0 0; }
h3 { font-size:12px; margin:8px 0 3px; color:var(--muted); text-transform:uppercase; letter-spacing:.05em; }
dl { display:grid; grid-template-columns:auto 1fr; gap:2px 10px; margin:0; font-size:12px; }
dt { color:var(--muted); }
dd { margin:0; overflow-wrap:anywhere; }
pre { margin:0; background:rgba(255,255,255,.03); border:1px solid var(--border); border-radius:6px;
      padding:7px; font-size:11px; white-space:pre-wrap; overflow-wrap:anywhere; }
.marks { margin-top:auto; padding-top:10px; border-top:1px solid var(--border); display:grid; gap:5px; }
.marks code { display:block; font-size:11px; color:var(--accent); background:rgba(96,165,250,.08);
              border:1px solid rgba(96,165,250,.18); border-radius:6px; padding:5px 7px; overflow-wrap:anywhere; }
.empty { max-width:1500px; margin:40px auto; text-align:center; color:var(--muted); font-size:15px; }
"""


@contextmanager
def _rooted(root: Path | str | None) -> Iterator[None]:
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


def _resolve_path(path_value: Any) -> Path | None:
    if path_value in (None, ""):
        return None
    path = Path(str(path_value))
    candidates = [path]
    if not path.is_absolute():
        candidates.append(store.REPO_ROOT / path)
    for candidate in candidates:
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            continue
    return None


def _data_uri(path: Path | None, max_edge: int = EMBED_MAX_EDGE) -> str | None:
    """One image as an inline base64 JPEG data URI, or None when it cannot be read."""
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


def _figure(uri: str | None, label: str, missing: str = "no image") -> str:
    if uri is None:
        return (f'<figure><div class="missing">{html.escape(missing)}</div>'
                f'<figcaption>{html.escape(label)}</figcaption></figure>')
    return (f'<figure><img src="{html.escape(uri, quote=True)}" alt="{html.escape(label, quote=True)}" '
            f'loading="lazy"><figcaption>{html.escape(label)}</figcaption></figure>')


def _json_pre(value: Any) -> str:
    return f"<pre>{html.escape(json.dumps(value, indent=2, sort_keys=True, default=str))}</pre>"


def _latest_candidate_attempt(key: str, season: int) -> dict[str, Any] | None:
    """Newest attempt (highest number) with no error and an existing image; rejected ones included."""
    for attempt in reversed(season_store.list_attempts(key, season)):
        if attempt.get("error"):
            continue
        number = attempt.get("attempt")
        try:
            image_path = season_store.attempt_dir(key, season, number) / season_store.ATTEMPT_IMAGE_NAME
        except ValueError:
            continue
        if image_path.is_file():
            return attempt
    return None


def _attempt_label(attempt: Mapping[str, Any]) -> str:
    qa = attempt.get("qa") if isinstance(attempt.get("qa"), Mapping) else {}
    verdict = qa.get("eyeball")
    label = f"attempt {attempt.get('attempt')}"
    if verdict == "reject":
        label += " (rejected)"
    elif verdict == "ok":
        label += " (ok)"
    else:
        label += " (candidate)"
    return label


def _mark_commands(season: int, key: str, attempt_number: Any) -> tuple[str, str]:
    base = f"python3 -m tools.portrait_season mark --season {season} --key {key}"
    if attempt_number is not None:
        base += f" --attempt {attempt_number}"
    return f"{base} --ok", f'{base} --reject --note "<why>"'


def _card(key: str, record: Mapping[str, Any] | None, manifest: Mapping[str, Any] | None,
          season: int) -> str:
    prior_manifest = season_store.prior_approved(key, season)
    prior_path = None
    prior_label = "prior approved"
    if prior_manifest is not None:
        try:
            prior_season = season_store.validate_season(prior_manifest.get("season"))
            if season_store.season_portrait_path(key, prior_season).is_file():
                prior_path = season_store.season_portrait_path(key, prior_season)
                prior_label = f"prior approved {prior_season}"
        except ValueError:
            prior_path = None
    if prior_path is None:
        base_ref = season_store.base_reference(key)
        if base_ref.get("available"):
            prior_path = _resolve_path(base_ref.get("path"))
            prior_label = "base reference"
        else:
            prior_label = "base reference (missing base)"
    prior_uri = _data_uri(prior_path)

    candidate_attempt = _latest_candidate_attempt(key, season)
    candidate_path = None
    candidate_label = "candidate"
    if candidate_attempt is not None:
        candidate_path = season_store.attempt_dir(
            key, season, candidate_attempt.get("attempt")) / season_store.ATTEMPT_IMAGE_NAME
        candidate_label = _attempt_label(candidate_attempt)
    elif manifest is not None and season_store.season_portrait_path(key, season).is_file():
        candidate_path = season_store.season_portrait_path(key, season)
        candidate_label = "approved season image"
    else:
        candidate_label = "latest candidate attempt"
    candidate_uri = _data_uri(candidate_path)

    ctx = record.get("context") if isinstance(record, Mapping) and isinstance(record.get("context"), Mapping) else {}
    name = (record.get("name") if isinstance(record, Mapping) else None) \
        or (manifest.get("name") if isinstance(manifest, Mapping) else None) \
        or ctx.get("name") or key
    position = (record.get("position") if isinstance(record, Mapping) else None) \
        or (manifest.get("position") if isinstance(manifest, Mapping) else None) \
        or ctx.get("position") or "—"
    team_abbr = ctx.get("team") or (record.get("team") if isinstance(record, Mapping) else None)
    if isinstance(team_abbr, Mapping):
        team_abbr = team_abbr.get("abbr")
    if not team_abbr and isinstance(manifest, Mapping) and isinstance(manifest.get("team"), Mapping):
        team_abbr = manifest["team"].get("abbr")
    jersey = ctx.get("jersey_number")
    if jersey is None and isinstance(manifest, Mapping) and isinstance(manifest.get("team"), Mapping):
        jersey = manifest["team"].get("jersey_number")
    age = ctx.get("age")
    if age is None and isinstance(manifest, Mapping):
        age = manifest.get("age")
    person_kind = (record.get("person_kind") if isinstance(record, Mapping) else None) \
        or (manifest.get("person_kind") if isinstance(manifest, Mapping) else None)
    release_eligible = (record.get("release_eligible") if isinstance(record, Mapping) else None)
    if release_eligible is None and isinstance(manifest, Mapping):
        release_eligible = manifest.get("release_eligible")
    portrait_id = ctx.get("portrait_id")
    if portrait_id is None and isinstance(manifest, Mapping):
        portrait_id = manifest.get("portrait_id")

    plan_plan = None
    passes = None
    reasons = None
    before = None
    after = None
    if isinstance(record, Mapping):
        plan_plan = record.get("plan")
        passes = record.get("passes")
        reasons = record.get("reasons")
        before = record.get("appearance_before")
        after = record.get("appearance_after")
    if isinstance(manifest, Mapping):
        if plan_plan is None:
            plan_plan = manifest.get("plan")
        if passes is None:
            passes = manifest.get("passes")
        if before is None:
            before = manifest.get("appearance_before")
        if after is None:
            after = manifest.get("appearance_after")

    gate = None
    if isinstance(plan_plan, Mapping) and isinstance(plan_plan.get("jewelry"), Mapping):
        gate = plan_plan["jewelry"].get("gate")

    provenance_source: Mapping[str, Any] = candidate_attempt if candidate_attempt is not None else (
        manifest if isinstance(manifest, Mapping) else {})
    approved_line = "yes" if manifest is not None else "no"
    if isinstance(manifest, Mapping):
        approval = manifest.get("approval") if isinstance(manifest.get("approval"), Mapping) else {}
        approved_line += (
            f" (attempt {manifest.get('attempt')}, carry_forward={bool(manifest.get('carry_forward'))},"
            f" eyeball={approval.get('eyeball')})"
        )

    if isinstance(record, Mapping) and record.get("needs_base"):
        state = "missing_base"
    elif manifest is not None:
        state = "carry_forward" if manifest.get("carry_forward") else "approved"
    elif candidate_attempt is not None:
        qa = candidate_attempt.get("qa") if isinstance(candidate_attempt.get("qa"), Mapping) else {}
        state = "rejected" if qa.get("eyeball") == "reject" else "attempted"
    elif isinstance(record, Mapping) and record.get("blocked"):
        state = "blocked"
    else:
        state = "planned"

    attempt_number = candidate_attempt.get("attempt") if candidate_attempt is not None else (
        provenance_source.get("attempt"))
    ok_cmd, reject_cmd = _mark_commands(season, key, attempt_number)

    fields = [
        ("position", html.escape(str(position or "—"))),
        ("player_key", f"<code>{html.escape(key)}</code>"),
        ("season", html.escape(str(season))),
        ("team", html.escape(str(team_abbr or "—"))),
        ("jersey", html.escape(str(jersey if jersey is not None else "—"))),
        ("age", html.escape(str(age if age is not None else "—"))),
        ("person_kind", html.escape(str(person_kind or "—"))),
        ("release_eligible", html.escape(str(release_eligible))),
        ("portrait_id", html.escape(str(portrait_id if portrait_id is not None else "—"))),
        ("approved", html.escape(approved_line)),
        ("route / backend", html.escape(
            f"{provenance_source.get('route') or '—'} / {provenance_source.get('backend') or '—'}")),
        ("model", html.escape(str(provenance_source.get("model") or "—"))),
        ("prompt_sha256", html.escape(str(provenance_source.get("prompt_sha256") or "—"))),
        ("seed", html.escape(str(provenance_source.get("seed")) if provenance_source.get("seed") is not None else "—")),
        ("attempt", html.escape(str(attempt_number if attempt_number is not None else "—"))),
    ]
    detail = "".join(f"<dt>{html.escape(name_)}</dt><dd>{value}</dd>" for name_, value in fields)

    before_html = _json_pre(before if before is not None else {})
    after_html = _json_pre(after if after is not None else {})
    reasons_block = f"<h3>Planned reasons</h3>{_json_pre(reasons if reasons is not None else [])}"
    rules_block = f"<h3>Planned changes / rule ids</h3>{_json_pre(plan_plan if plan_plan is not None else {})}"
    passes_block = f"<h3>Passes</h3>{_json_pre(passes if passes is not None else [])}"
    gate_block = f"<h3>Jewelry gate (personality primary + secondary)</h3>{_json_pre(gate if gate is not None else {})}"
    candidate_passes = provenance_source.get("passes")
    provenance_block = (
        "<h3>Pass provenance</h3>"
        f"{_json_pre(candidate_passes if candidate_passes is not None else [])}"
    )
    return (
        f'<article class="card state-{html.escape(state)}" id="{html.escape(key, quote=True)}">'
        f'<span class="badge">{html.escape(state)}</span>'
        f'<div class="pair">'
        f'{_figure(prior_uri, prior_label, "no prior approved or base image (missing base)")}'
        f'{_figure(candidate_uri, candidate_label, "no candidate image yet")}'
        f'</div>'
        f'<h2>{html.escape(str(name))}</h2>'
        f'<dl>{detail}</dl>'
        f'<h3>Appearance before</h3>{before_html}'
        f'<h3>Appearance after</h3>{after_html}'
        f'{reasons_block}{rules_block}{gate_block}{passes_block}{provenance_block}'
        f'<div class="marks"><code>{html.escape(ok_cmd)}</code>'
        f'<code>{html.escape(reject_cmd)}</code></div>'
        f'</article>'
    )


def build_review_sheet(
    season: Any,
    *,
    out_path: Path | str | None = None,
    plan: Mapping[str, Any] | None = None,
    root: Path | str | None = None,
) -> Path:
    """Write the static HTML review sheet for one season and return its path."""
    number = season_store.validate_season(season)
    with _rooted(root):
        if plan is None:
            if season_store.plan_path(number).is_file():
                plan = season_store.load_plan(number)
            else:
                plan = None
        plan_records = list(plan.get("players") or []) if isinstance(plan, Mapping) else []
        approved_rows: dict[str, dict[str, Any]] = {}
        for manifest in season_store.iter_season(number):
            key = manifest.get("player_key")
            if key:
                approved_rows[str(key)] = manifest

        cards: list[str] = []
        seen: set[str] = set()
        approved_count = 0
        rejected_count = 0
        missing_base_count = 0
        for record in plan_records:
            key = record.get("player_key") if isinstance(record, Mapping) else None
            if not key:
                continue
            key_text = str(key)
            try:
                key_text = season_store.validate_key(key_text)
            except ValueError:
                continue
            if key_text in seen:
                continue
            seen.add(key_text)
            manifest = approved_rows.get(key_text)
            if manifest is None:
                manifest = season_store.latest_approved(key_text, number)
            card = _card(key_text, record, manifest, number)
            if manifest is not None:
                approved_count += 1
            attempt = _latest_candidate_attempt(key_text, number)
            if attempt is not None:
                qa = attempt.get("qa") if isinstance(attempt.get("qa"), Mapping) else {}
                if qa.get("eyeball") == "reject":
                    rejected_count += 1
            if isinstance(record, Mapping) and record.get("needs_base"):
                missing_base_count += 1
            cards.append(card)
        for key in sorted(approved_rows):
            if key in seen:
                continue
            try:
                key_text = season_store.validate_key(key)
            except ValueError:
                continue
            seen.add(key_text)
            manifest = approved_rows.get(key)
            approved_count += 1
            cards.append(_card(key_text, None, manifest, number))

        target = Path(out_path).expanduser() if out_path is not None else \
            season_store.season_dir(number) / SHEET_NAME
        target = target.resolve()

    counts_html = (
        f'<p class="counts"><b>{len(cards)}</b> player{"s" if len(cards) != 1 else ""} · '
        f'<b>{approved_count}</b> approved · <b>{rejected_count}</b> rejected candidate · '
        f'<b>{missing_base_count}</b> missing base</p>'
    )
    if cards:
        body = '<main class="grid">' + "".join(cards) + "</main>"
    else:
        body = (f'<main><p class="empty">No seasonal plan or approved portraits for season {number} '
                'yet — run <code>python3 -m tools.portrait_season plan</code> first.</p></main>')
    document = (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>Seasonal portrait review — {number}</title>\n"
        f"<style>{CSS}</style>\n</head>\n<body>\n"
        "<header>\n"
        f"<h1>Seasonal portrait review — {number}</h1>\n"
        f"{counts_html}\n"
        '<p class="howto">Review stays human: record a verdict from a terminal with '
        f"<code>python3 -m tools.portrait_season mark --season {number} --key &lt;KEY&gt; "
        '[--attempt NN] --ok|--reject [--note "&lt;why&gt;"]</code>, then rebuild this sheet. '
        "The runner never approves anything automatically.</p>\n</header>\n"
        f"{body}\n</body>\n</html>\n"
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile_mod.mkstemp(prefix=target.name + ".", suffix=".tmp", dir=str(target.parent))
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(document)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, target)
    except BaseException:
        try:
            temp.unlink()
        except OSError:
            pass
        raise
    return target


# --- human mark -----------------------------------------------------------------------------------
def mark_attempt(
    season: Any,
    key: str,
    verdict: str,
    note: str | None = None,
    *,
    attempt: int | str | None = None,
    replace_approved: bool = False,
) -> dict[str, Any]:
    """Promote one attempt (``ok``) or reject one attempt (``reject``); invalid input changes nothing.

    ``replace_approved=True`` is the explicit deliberate re-promotion of an already approved year
    (archives the old approved files under ``superseded/`` and refuses if a later season depends on it).
    """
    if verdict not in VERDICTS:
        raise ValueError(f"mark_attempt: verdict must be 'ok' or 'reject', not {verdict!r}")
    number = season_store.validate_season(season)
    valid_key = season_store.validate_key(key)
    attempt_number: int | None = None
    if attempt is not None:
        attempt_number = season_store.validate_attempt_number(attempt)
    if verdict == "ok":
        if attempt_number is None:
            candidate = season_store.latest_successful_attempt(valid_key, number)
            if candidate is None:
                raise FileNotFoundError(
                    f"no successful attempt to approve for {valid_key} season {number}")
            attempt_number = candidate.get("attempt")
        approval = {"eyeball": "ok", "note": "" if note is None else str(note),
                    "approved": True}
        return season_store.promote_approved(
            valid_key, number, attempt_number, approval=approval,
            replace_approved=bool(replace_approved))
    # reject: record qa.eyeball on that attempt only; approved season files stay untouched.
    if attempt_number is None:
        attempts = season_store.list_attempts(valid_key, number)
        if not attempts:
            raise FileNotFoundError(f"no attempt to reject for {valid_key} season {number}")
        attempt_number = attempts[-1].get("attempt")
    season_store.load_attempt(valid_key, number, attempt_number)
    return season_store.reject_attempt(
        valid_key, number, attempt_number, "" if note is None else str(note))


__all__ = [
    "VERDICTS",
    "EMBED_MAX_EDGE",
    "SHEET_NAME",
    "build_review_sheet",
    "mark_attempt",
]
