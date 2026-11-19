"""Voice Design calls, idempotent and capped (VOICE_CAST_SCAFFOLDING_PLAN.md §2.4, U4).

Two paths, and only one of them costs anything:

* :func:`assign_stock` — JR's Q1 path (2026-11-19). A person whose ``voice_source`` is ``"stock"`` (every beat reporter)
  is matched against Gemini's own **catalogue** — ``data/voice_cast/library.json``, the 2,144 records the library audit
  enumerated, or whatever library a caller injects — and recorded as a ``stock: true`` registry row. A catalogue voice
  is **referenced, not stored**: no design call, no slot, no TTL, and the ledger entry is $0.00. The pick is stable for
  a given ``person_key`` (a sha256 rank over ``person_key|voice_id``), so a re-run proposes the same voice rather than
  a new one each time. A filter that matches nothing returns ``{"status": "no_candidate", ...}`` and **never** falls
  back to designing: a gap in the catalogue is reported, not papered over with a slot.

* :func:`design_one` / :func:`design_cast` — the designed voices (GMs, owners, national media, head coaches). One
  ``POST /v1beta/voices`` per person, ``type="prompted"``, from the person's :mod:`tools.voice_cast.brief` text
  (Voice Design call shape: ``VOICE_AGENTS_FEASIBILITY.md`` §10.1). The response carries a persistent ``voice_...``, a
  ``sample_audio`` WAV audition and the 1-year ``expire_time``; all three are kept — the WAV under
  ``data/voice_cast/previews/<voice_id>.wav``, the id and TTL in the registry, and one ``spend`` entry priced from the
  returned ``usage`` at the measured 2026 rate (§10.3: $0.50/1M text in, $6.00/1M audio out on flash-lite, $9.00 on
  flash; thought tokens are billed at the audio rate).

**The guards come first, in this order, all before any call** (§2.4): cast summary, then
``registry.headroom()`` (not just > 0 — enough room for the *batch*), then the **season guard**, then ``--limit``. The
season guard is JR's deferral made mechanical: a design run for a season that is not the league's current one is
refused unless ``force=True``, so the 2034 cast cannot be designed by accident from a 2026 session and a mistyped
season cannot quietly spend 60 slots. The current season is the caller's to state — ``current_season=``, else
``$MU_CURRENT_SEASON`` — because this module never opens a database; with neither available it **fails closed**
(``"unknown_current_season"``) rather than guessing today's calendar year.

``design_cast`` handles **only** ``voice_source == "design"`` rows, so its cost estimate and its cap arithmetic cover
exactly the designed cast and a stock person is never designed, never re-assigned and never charged here. It is
idempotent on ``brief_sha256``: a person with a live voice and the same brief is ``reused``. A live voice whose brief
has changed is re-designed: the new voice is stored, the row is replaced, and the voice it replaced is **deleted** from
the API with a $0 ledger entry, so one person holds one slot however many times his brief changes (H1/F3). The guards
end with plan R4's per-run cap, ``max_usd`` (``--max-usd``, default $2): the batch is refused when its estimate is over
it, and the loop stops before the call that would take the actual spend past it. ``dry_run=True`` prints what it would
do and calls nothing.

    from tools.voice_cast import design
    design.assign_stock(client, person, brief, registry, library=library)
    design.design_cast(client, 2026, registry=registry, cast=rows, briefs=briefs, current_season=2026)
    design.design_one(client, brief, registry)
"""
from __future__ import annotations

import datetime
import hashlib
import json
import math
import os
import re
from pathlib import Path

from tools.voice_cast import brief as brief_module
from tools.voice_cast.cast import summarise
from tools.voice_cast.registry import ACTIVE, CAP, RETIRED

__all__ = [
    "DESIGN_MODEL", "DESIGN_ESTIMATE_USD", "DEFAULT_MAX_USD", "PREVIEW_DIR", "LIBRARY_PATH", "PRICES",
    "LEGACY_REGION_ACCENTS", "CATALOGUE_ACCENTS", "FALLBACK_ACCENT",
    "DesignError", "assign_stock", "design_cast", "design_one", "price", "estimate",
    "league_current_season", "accent_family", "load_library", "format_report",
]

ROOT = Path(__file__).resolve().parents[2]
PREVIEW_DIR = ROOT / "data" / "voice_cast" / "previews"
LIBRARY_PATH = ROOT / "data" / "voice_cast" / "library.json"

DESIGN_MODEL = "gemini-3.8-flash-lite-tts"
LANGUAGE = "en-US"

# §10.3's list price, 2026 (the 2027 column is $1.00 in / $12.00 out; a run in 2027 should update this table). Audio
# tokens are 25.00/s measured, and `thought` tokens are billed at the output rate — that is what reproduces the
# spike's $0.0276 across four design previews from their logged usage.
PRICES = {
    "gemini-3.8-flash-lite-tts": {"text_in": 0.50, "audio_out": 6.00},
    "gemini-3.8-flash-tts": {"text_in": 0.50, "audio_out": 9.00},
}
DEFAULT_PRICE = {"text_in": 0.50, "audio_out": 9.00}     # an unknown model is priced at the dearer measured rate

# S10 / §2.4's dry-run figure, kept as the *estimate*. The audit's 13 real creates came in at a median of $0.00254, so
# this is deliberately conservative: a plan that overshoots is safer than one that undershoots.
DESIGN_ESTIMATE_USD = 0.0069

SPEND_KIND_STOCK = "stock"
SPEND_KIND_DESIGN = "design"
SPEND_KIND_DELETE = "delete"                # a replaced voice's DELETE, always $0
SPEND_KIND_DELETE_FAILED = "delete-failed"  # the DELETE did not go through: the old slot is still spent

# The plan's R4 per-run money cap, wired to `--max-usd` (audit-c1 M2).
DEFAULT_MAX_USD = 2.0

CURRENT_SEASON_ENV = "MU_CURRENT_SEASON"

# `brief.team_accent_target` returns the library audit's measured family for the team's metro plus its market band
# ("Inland Southern, General American (small market)"). The catalogue's own vocabulary is the authority: six regional
# labels plus General American, which is in every one of the 32 families (VOICE_LIBRARY_AUDIT_2026-11-19 §3).
#
# The five region words below are the *pre-audit* vocabulary (northeast/southeast/…). They are kept so a descriptor
# written before the audit's table still resolves, but no team uses them: a five-bucket region got 16 of 32 teams
# wrong, which is what made an Arizona beat reporter come out Inland Southern (audit-c1 M4).
LEGACY_REGION_ACCENTS = {
    "northeast": ("East Coast",),
    "southeast": ("Inland Southern", "Gulf Coast"),
    "southwest": ("Inland Southern", "Gulf Coast"),
    "midwest": ("Midwest",),
    "west": ("West Coast", "Northwest"),
}
FALLBACK_ACCENT = "General American"

# The American-English accent labels the catalogue itself uses (VOICE_LIBRARY_AUDIT_2026-11-19 §1). They are listed
# so a target can be recognised as an accent *name* even when no catalogue is passed; the catalogue's own spelling
# still wins when it is available.
CATALOGUE_ACCENTS = ("General American", "East Coast", "Northwest", "Inland Southern", "Gulf Coast",
                     "West Coast", "Midwest")

# A brief's age band, as the catalogue's pitch vocabulary. "unknown" filters on nothing.
PITCH_BY_AGE = {"older": "low", "mid": "medium", "young": "high"}
STATUSES_BLOCKED = "blocked"
STATUSES_DRY_RUN = "dry_run"
STATUSES_OK = "ok"
STATUSES_PARTIAL = "partial"

NAME_SAFE = re.compile(r"[^a-z0-9]+")


class DesignError(Exception):
    """The catalogue file is unreadable, or a brief is not a brief."""


# time ----------------------------------------------------------------------------------------
def _utcnow():
    return datetime.datetime.now(datetime.timezone.utc)


def _iso(value):
    return value.isoformat(timespec="seconds")


def _api_time(value):
    """The API's `expire_time` as a registry ISO stamp (it hands back a datetime or "2027-11-19 14:16:47+00:00")."""
    if isinstance(value, datetime.datetime):
        stamp = value
    elif isinstance(value, str) and value.strip():
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            stamp = datetime.datetime.fromisoformat(text)
        except ValueError:
            raise DesignError(f"the API returned expire_time {value!r}, which is not an ISO timestamp") from None
    elif value is None:
        return None
    else:
        raise DesignError(f"the API returned expire_time {value!r}, which is not a timestamp")
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=datetime.timezone.utc)
    return _iso(stamp)


def _parse_time(value):
    """A stored ISO stamp as an aware datetime (registry.py has already validated its shape)."""
    if isinstance(value, datetime.datetime):
        stamp = value
    else:
        text = str(value).strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        stamp = datetime.datetime.fromisoformat(text)
    return stamp if stamp.tzinfo is not None else stamp.replace(tzinfo=datetime.timezone.utc)


def _expired(row, now=None):
    """Has this row's voice reached the API's TTL? A row with no stamp is treated as live (it is ours)."""
    stamp = row.get("expire_time")
    if not stamp:
        return False
    return _parse_time(stamp) <= (now or _utcnow())


# pricing -------------------------------------------------------------------------------------
def _model_name(model):
    """`models/gemini-3.8-flash-tts` and `gemini-3.8-flash-tts` are one model."""
    return str(model or "").replace("models/", "", 1)


def _usage_numbers(usage):
    """The token counts out of an SDK usage object or a plain dict, with the audio split kept."""
    out = {"input_tokens": 0, "output_tokens": 0, "thought_tokens": 0, "audio_tokens": 0, "total_tokens": 0}
    if usage is None:
        return out

    def field(name):
        if isinstance(usage, dict):
            return usage.get(name)
        return getattr(usage, name, None)

    def count(value):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return 0
        return int(value)

    out["input_tokens"] = count(field("total_input_tokens"))
    out["output_tokens"] = count(field("total_output_tokens"))
    out["thought_tokens"] = count(field("total_thought_tokens"))
    out["total_tokens"] = count(field("total_tokens"))

    for entry in field("output_tokens_by_modality") or ():
        if isinstance(entry, dict):
            modality, tokens = entry.get("modality"), entry.get("tokens")
        else:
            modality, tokens = getattr(entry, "modality", None), getattr(entry, "tokens", None)
        if str(modality) == "audio":
            out["audio_tokens"] += count(tokens)
    return out


def price(usage, model=DESIGN_MODEL):
    """What this response cost, in USD, at the measured 2026 rates (§10.3). Rounded to 6 places."""
    counts = _usage_numbers(usage)
    rates = PRICES.get(_model_name(model), DEFAULT_PRICE)
    audio = counts["audio_tokens"] or counts["output_tokens"]
    usd = (counts["input_tokens"] / 1e6 * rates["text_in"]
           + (audio + counts["thought_tokens"]) / 1e6 * rates["audio_out"])
    return round(usd, 6)


def estimate(people):
    """The dry-run estimate for a batch: the plan's $0.0069 per designed voice."""
    return round(DESIGN_ESTIMATE_USD * len(list(people or ())), 6)


# the catalogue -------------------------------------------------------------------------------
def load_library(path=LIBRARY_PATH):
    """The catalogue as a list of plain records. A file that cannot be read as one raises — never "no candidates"."""
    path = Path(path)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise DesignError(
            f"no voice catalogue at {path}: run the library audit's enumerate_library.py, or pass library=..."
        ) from None
    except OSError as exc:
        raise DesignError(f"the voice catalogue {path} cannot be read: {exc}") from None
    except ValueError as exc:
        raise DesignError(f"the voice catalogue {path} is not valid JSON: {exc}") from None
    voices = payload.get("voices") if isinstance(payload, dict) else payload
    if not isinstance(voices, list):
        raise DesignError(f"the voice catalogue {path} has no 'voices' list")
    return [_as_record(voice) for voice in voices if voice is not None]


def _as_record(voice):
    """One catalogue record as a dict: the file already holds dicts, `client.voices.list()` hands back SDK objects."""
    if isinstance(voice, dict):
        return voice
    fields = ("id", "display_name", "accent", "gender", "pitch", "language_code", "type", "model")
    return {name: getattr(voice, name, None) for name in fields}


def _catalogue(client=None, library=None):
    """The records to match against: an injected list, else `data/voice_cast/library.json`, else a free listing.

    Listing is measured free (the audit booked three pages at $0.00), so falling back to `client.voices.list()` costs
    nothing; it is the last resort because it needs a network and the on-disk copy is the one a test can hold still.
    """
    if library is not None:
        records = library.get("voices") if isinstance(library, dict) else library
        if not isinstance(records, (list, tuple)):
            raise DesignError("library must be a list of catalogue records (or a dict with a 'voices' list)")
        return [_as_record(voice) for voice in records if voice is not None]
    if Path(LIBRARY_PATH).exists():
        return load_library()
    if client is None or not hasattr(getattr(client, "voices", None), "list"):
        raise DesignError(f"no voice catalogue at {LIBRARY_PATH} and no client to list one")
    return [_as_record(voice) for voice in (client.voices.list(language_code=[LANGUAGE]) or ())
            if voice is not None]


def _text(value):
    """A stripped string, or None."""
    return value.strip() if isinstance(value, str) and value.strip() else None


def _accent_labels(voices):
    """Every accent label the catalogue uses, lower-cased -> its spelling, so a target can be matched by name."""
    labels = {}
    for voice in voices:
        label = _text(voice.get("accent"))
        if label:
            labels.setdefault(label.lower(), label)
    return labels


def accent_family(accent_target, voices=None):
    """The catalogue accents that answer a brief's `accent_target`, most specific first.

    "Inland Southern, General American (small market)" -> ("Inland Southern", "General American"): the descriptor
    carries the audit's own labels in order, and the market band in brackets is not an accent. A target that is one
    catalogue label ("East Coast") is used as itself; "none" and anything unrecognisable fall back to General
    American, which is the one label that means "no regional colour" rather than a region.
    """
    target = _text(accent_target) or ""
    labels = _accent_labels(voices or ())
    known = list(labels.values()) + list(CATALOGUE_ACCENTS)
    head = _accent_head(target)
    if not head or head.lower() == "none":
        return (labels.get(FALLBACK_ACCENT.lower(), FALLBACK_ACCENT),)

    single = _match_label(head, known)
    if single is not None:
        return (single,)                             # already the catalogue's own vocabulary: nothing to add

    wanted = []
    for part in head.split(","):
        for chunk in part.split(" or "):
            matched = _match_label(chunk.strip(), known)
            if matched is not None and matched not in wanted:
                wanted.append(matched)
    if wanted:
        return _with_fallback(wanted, labels)

    family = LEGACY_REGION_ACCENTS.get(head.lower().strip())
    if family:
        return _with_fallback(list(family), labels)
    return (labels.get(FALLBACK_ACCENT.lower(), FALLBACK_ACCENT),)


def _accent_head(target):
    """A descriptor without its trailing "(... market)" band: "West Coast, General American (mid market)" -> the labels."""
    text = str(target or "").strip()
    if text.endswith(")") and "(" in text:
        head, _, _tail = text.rpartition("(")
        return head.strip().rstrip(",").strip()
    return text


def _match_label(value, known):
    """The catalogue's spelling of one accent label, or None."""
    lowered = str(value or "").strip().lower()
    for label in known:
        if lowered == label.lower():
            return label
    return None


def _with_fallback(family, labels):
    """A family with General American last, because it answers every brief and is the cheapest tier to fall to."""
    out = list(family)
    fallback = labels.get(FALLBACK_ACCENT.lower(), FALLBACK_ACCENT)
    if fallback not in out:
        out.append(fallback)
    return tuple(out)


def _pitch(age_band):
    """A brief's age band as the catalogue's pitch word, or None for no filter / an unknown band."""
    return PITCH_BY_AGE.get(str(age_band or "").lower())


def _voices_matching(voices, accents, gender, pitch):
    """Catalogue records whose accent is one of `accents`, and — when given — whose gender and pitch match."""
    wanted_accents = {label.lower() for label in accents}
    out = []
    for voice in voices:
        if str(voice.get("type") or "prebuilt").lower() != "prebuilt":
            continue                                    # a stored custom voice is not a catalogue reference
        if (_text(voice.get("accent")) or "").lower() not in wanted_accents:
            continue
        if (_text(voice.get("language_code")) or LANGUAGE) != LANGUAGE:
            continue
        if gender and (_text(voice.get("gender")) or "").lower() != gender:
            continue
        if pitch and (_text(voice.get("pitch")) or "").lower() != pitch:
            continue
        out.append(voice)
    return out


def _rank(person_key, voice_id):
    """The deterministic sort key for one person and one catalogue voice: sha256("person_key|voice_id")."""
    return hashlib.sha256(f"{person_key}|{voice_id}".encode("utf-8")).hexdigest()


def _pick(brief, voices, family):
    """The catalogue voice for this brief, and how narrowly it had to be filtered to find one.

    The tiers are stated rather than implied, and each one is still a match on the brief: accent first, then the
    gender, then the pitch the age band implies. A pitch is dropped before a gender because a wrong-sounding age is
    audibly cheaper to fix than a wrong-sounding sex; General American is the last accent tier because it is the label
    that means "no regional colour", and every one of the 32 metros sits in it (VOICE_LIBRARY_AUDIT_2026-11-19 §3).
    """
    accents = tuple(family) if isinstance(family, (list, tuple)) else (family,)
    gender = (_text(brief.get("gender")) or "").lower() or None
    pitch = _pitch(brief.get("age_band"))
    primary = accents[:1]
    rest = tuple(label for label in accents[1:])

    groups = [primary] + ([rest] if rest else [])
    for group in groups:
        for want_gender, want_pitch in ((gender, pitch), (gender, None), (None, None)):
            found = _voices_matching(voices, group, want_gender, want_pitch)
            if found:
                label = "+".join(["accent"] + (["gender"] if want_gender else [])
                                 + (["pitch"] if want_pitch else []))
                return found, label
    return [], "none"


# ------------------------------------------------------------------------------------ stock ---
def assign_stock(client, person, brief, registry, *, library=None, run_id=None):
    """Assign a catalogue voice to a stock person. Costs nothing: no design call, no slot, no TTL.

    Returns ``{"status": "assigned", ...}`` with the chosen voice and the row written, ``{"status": "reused", ...}``
    when the registry already holds a live stock row for the same brief, or ``{"status": "no_candidate", "reason":
    ...}`` when the filters match nothing — and in that case **nothing is written and nothing is designed**: a gap is
    JR's to decide about, not something to spend a slot on behind his back.
    """
    person_key = _person_key(person)
    sha = _brief_sha(brief)
    voices = _catalogue(client, library)
    family = accent_family(brief.get("accent_target"), voices)

    existing = registry.get(person_key)
    if _live_stock(existing, sha):
        return {"status": "reused", "person_key": person_key, "voice_id": existing["voice_id"],
                "display_name": existing["display_name"], "brief_sha256": sha, "row": existing,
                "usd": 0.0, "candidates": 0}

    found, tier = _pick(brief, voices, family)
    if not found:
        return {
            "status": "no_candidate",
            "person_key": person_key,
            "brief_sha256": sha,
            "reason": (f"no catalogue voice for accent {brief.get('accent_target')!r} "
                       f"(family {', '.join(family)}), gender {brief.get('gender')!r}, "
                       f"pitch {_pitch(brief.get('age_band')) or 'any'}: "
                       f"assign_stock records the gap and does not design instead"),
            "accent_family": list(family),
        }

    held = _stock_voices_held(registry)
    free = [voice for voice in found if str(voice.get("id")) not in held]
    shared = not free                                # every candidate is already another seat's
    if free:
        # Spread the choice: a voice another seat already holds is passed over while another candidate
        # remains, so two beat seats never sound the same (audit-c1 M5). The catalogue has 22-43
        # candidates per team, so the filter almost never runs out; when it does, a shared voice is
        # better than nothing and `shared` says so.
        found = free
    chosen = min(found, key=lambda voice: (_rank(person_key, str(voice.get("id"))), str(voice.get("id"))))
    row = registry.put(
        {
            "person_key": person_key,
            "brief_sha256": sha,
            "voice_id": str(chosen.get("id")),
            "model": _text(chosen.get("model")),
            "display_name": _text(chosen.get("display_name")) or str(chosen.get("id")),
            "stock": True,
            "accent": _text(chosen.get("accent")),
            "gender": _text(chosen.get("gender")),
            "created_at": _iso(_utcnow()),
            "expire_time": None,                       # a catalogue reference has no TTL of ours
            "last_used_at": None,
            "status": ACTIVE,
            "preview_path": None,
            "approved_by": None,
            "approved_at": None,
        }
    )
    registry.spend(run_id or _run_id("stock"), SPEND_KIND_STOCK, person_key, 0.0)
    return {
        "status": "assigned",
        "person_key": person_key,
        "voice_id": row["voice_id"],
        "display_name": row["display_name"],
        "accent": row["accent"],
        "gender": row["gender"],
        "brief_sha256": sha,
        "candidates": len(found),
        "matched": tier,
        "accent_family": list(family),
        "shared": shared,
        "usd": 0.0,
        "row": row,
    }


def _stock_voices_held(registry):
    """Every catalogue voice an active stock row already holds, so a second seat can pass it over.

    Recorded rows only: an assignment that was never written is not a claim, and this reads the
    registry's active rows rather than the catalogue, so nothing here can spend or list.
    """
    held = set()
    for row in registry.active():
        if row.get("stock") and row.get("voice_id"):
            held.add(str(row["voice_id"]))
    return held


def _live_stock(row, sha):
    """A stock row that is still the answer to this brief: active, catalogue, same hash, not expired."""
    return bool(row and row.get("stock") and row.get("status") == ACTIVE
                and row.get("brief_sha256") == sha and not _expired(row))


# ----------------------------------------------------------------------------------- design ---
def design_one(client, brief, registry, *, model=DESIGN_MODEL, dry_run=False, run_id=None, preview_dir=None):
    """One Voice Design call from one brief: the voice, its preview WAV, its registry row and one ledger entry.

    Exact shape (`VOICE_AGENTS_FEASIBILITY.md` §10.1): ``client.voices.create(voice={"type": "prompted",
    "display_name", "language_code", "prompted": {"input": <brief text>}}, store=True)``. ``store=True`` is what makes
    the voice persistent; without it there is no ``voice_...`` to render with later.

    ``dry_run=True`` returns the estimate and calls nothing. Nothing here checks the cap or the season: those are
    :func:`design_cast`'s guards, and this function is the one call they stand in front of.
    """
    if not isinstance(brief, dict):
        raise DesignError("design_one needs a brief dict")
    person_key = _person_key({"person_key": brief.get("persona_key")})
    sha = _brief_sha(brief)
    text = _text(brief.get("brief_text"))
    if not text:
        raise DesignError(f"brief {person_key!r} has no brief_text: there is nothing to design from")

    if dry_run:
        return {"status": STATUSES_DRY_RUN, "person_key": person_key, "brief_sha256": sha,
                "model": _model_name(model), "estimated_usd": DESIGN_ESTIMATE_USD, "usd": 0.0}

    payload = {
        "type": "prompted",
        "display_name": _display_name(person_key),
        "language_code": LANGUAGE,
        "prompted": {"input": text},
    }
    gender = _text(brief.get("gender"))
    if gender in ("male", "female"):
        payload["gender"] = gender
    accents = accent_family(brief.get("accent_target"))
    if accents[0] != FALLBACK_ACCENT:
        payload["accent"] = accents[0]              # a design *target*, never a clone (D37, §2.2)

    response = client.voices.create(voice=payload, store=True)
    voice_id = _voice_id(response)
    expire_time = _api_time(getattr(response, "expire_time", None))
    usage = getattr(response, "usage", None)
    usd = price(usage, model)
    preview_path = _save_preview(_preview_bytes(response), voice_id, preview_dir)
    previous = registry.get(person_key)

    row = registry.put(
        {
            "person_key": person_key,
            "brief_sha256": sha,
            "voice_id": voice_id,
            "model": f"models/{_model_name(model)}",
            "display_name": payload["display_name"],
            "stock": False,
            "accent": payload.get("accent") or _text(brief.get("accent_target")),
            "gender": payload.get("gender"),
            "created_at": _iso(_utcnow()),
            "expire_time": expire_time,               # the API's 1-year TTL, tracked from day one (§2.3)
            "last_used_at": None,
            "status": ACTIVE,
            "preview_path": preview_path,
            "approved_by": None,
            "approved_at": None,
        }
    )
    counts = _usage_numbers(usage)
    registry.spend(run_id or _run_id("design"), SPEND_KIND_DESIGN, person_key, usd,
                   tokens=counts["total_tokens"] or None)
    replaced = _delete_replaced(client, registry, previous, row, run_id=run_id)
    return {
        "status": "created",
        "person_key": person_key,
        "voice_id": voice_id,
        "brief_sha256": sha,
        "expire_time": expire_time,
        "preview_path": preview_path,
        "usd": usd,
        "tokens": counts,
        "row": row,
        "replaced": replaced.get("voice_id") if replaced else None,
        "deleted": replaced.get("deleted") if replaced else None,
        "delete_error": replaced.get("error") if replaced else None,
    }


def _delete_replaced(client, registry, previous, row, *, run_id=None):
    """Free the slot the old voice held, once the new voice is stored (H1/F3).

    A re-design is one person, one voice: `voices.create` makes a *new* stored voice, so leaving the old
    one on the API orphans a slot that `headroom()` cannot see and the next run may design one voice
    too many. The API's `DELETE /v1beta/voices` does free a slot (measured 2026-11-19: 18 stored to 17,
    gone from the list), so the replaced id is deleted after the new row is stored — never before,
    because a failed create must not cost the voice the person already had — and the delete is
    recorded as a $0 ledger entry.

    A delete that fails leaves the old voice stored, so its row is kept as a **retired** row under a
    separate key: headroom reads one too high otherwise, and the slot is real until its TTL runs out.
    That is bookkeeping, not a refund: the retired sibling counts until `expire_time`.
    """
    if not previous or previous.get("stock") or not previous.get("voice_id"):
        return None                                   # a stock row holds no slot and nothing to delete
    old_id = str(previous["voice_id"])
    if old_id == str(row["voice_id"]):
        return None                                   # the API handed back the same voice: nothing replaced

    delete = getattr(getattr(client, "voices", None), "delete", None)
    if not callable(delete):
        return None                                   # a client that cannot delete: the caller's own fake
    try:
        delete(old_id)
    except Exception as exc:                          # noqa: BLE001 - the new voice is already stored and paid for
        sibling = dict(previous)
        sibling.update({
            "person_key": f'{row["person_key"]}#superseded:{old_id}',
            "status": RETIRED,
            "retired_reason": f"replaced by {row['voice_id']} on a re-design, and DELETE failed: {exc}",
            "retired_at": _iso(_utcnow()),
        })
        registry.put(sibling)
        registry.spend(run_id or _run_id("delete"), SPEND_KIND_DELETE_FAILED, row["person_key"], 0.0)
        return {"voice_id": old_id, "deleted": None, "error": f"{type(exc).__name__}: {exc}"}

    registry.spend(run_id or _run_id("delete"), SPEND_KIND_DELETE, row["person_key"], 0.0)
    return {"voice_id": old_id, "deleted": old_id}


def design_cast(client, season, *, limit=None, dry_run=False, registry, cast, briefs,
                force=False, current_season=None, model=DESIGN_MODEL, preview_dir=None, run_id=None,
                max_usd=None):
    """Design every ``voice_source == "design"`` person whose brief has no live voice yet.

    Guards, in this order and all before any call: the cast summary, then headroom (positive **and** enough for the
    batch), then the season guard, then ``limit``, then the per-run money cap. A guard that refuses returns
    ``{"status": "blocked", "reason": ...}`` and has made no call and written nothing. A stock person is skipped
    entirely — counted, never designed.

    ``current_season`` is the league's own season (the CLI reads ``league_state.current_season``); it is never taken
    from the calendar. Without it — and without ``$MU_CURRENT_SEASON`` — the run is refused rather than guessed.

    ``max_usd`` is plan R4's per-run cap: the batch is refused before the first call when its estimate exceeds it,
    and the loop stops before the call that would take the actual spend past it.
    """
    season = _season(season)
    rows = list(cast or ())
    designed_rows = [row for row in rows if row.get("voice_source") == "design"]
    stock_rows = [row for row in rows if row.get("voice_source") == "stock"]
    unknown = [row for row in rows if row.get("voice_source") not in ("design", "stock")]
    if unknown:
        raise DesignError(f"every cast row needs voice_source 'design' or 'stock'; "
                          f"{len(unknown)} row(s) carry neither (first: {unknown[0].get('person_key')!r})")

    run = run_id or _run_id(f"design-{season}")
    budget = _usd(max_usd) if max_usd is not None else None
    head = {
        "status": None, "reason": None, "message": None,
        "season": season, "current_season": None, "force": bool(force),
        "model": _model_name(model), "dry_run": bool(dry_run), "run_id": run, "limit": limit,
        "summary": None, "reused": [], "planned": [], "skipped_stock": len(stock_rows),
        "designed": [], "failed": [], "estimated_usd": 0.0, "spent_usd": 0.0,
        "max_usd": budget, "stopped_reason": None, "undesigned": [],
        "headroom_before": None, "headroom_after": None,
    }

    # 1. the cast summary (summarise refuses a designed cast larger than CAP)
    try:
        summary = summarise(rows, registry)
    except ValueError as exc:
        return _refuse(head, "over_cap", str(exc))
    head["summary"] = summary

    # 2. headroom: positive, and enough for the batch
    headroom = int(summary["headroom"])
    head["headroom_before"] = headroom
    if headroom <= 0:
        return _refuse(head, "no_headroom",
                       f"headroom is {headroom}: the Gemini project cap of {CAP} stored voices is reached, so no "
                       f"voice can be designed until a slot is freed (client.voices.delete, or the TTL)")

    reused, planned = [], []
    for row in designed_rows:
        person_key = row["person_key"]
        person_brief = _brief_row(briefs, person_key, row)
        sha = person_brief["brief_sha256"]
        existing = registry.get(person_key)
        if _live_design(existing, sha):
            reused.append({"person_key": person_key, "voice_id": existing["voice_id"],
                           "brief_sha256": sha, "status": "reused"})
            continue
        planned.append({"person_key": person_key, "role": row.get("role"), "team": row.get("team"),
                        "display_name": row.get("display_name") or person_brief.get("display_name_hint"),
                        "brief_sha256": sha, "replaces": existing["voice_id"] if existing else None,
                        "estimate_usd": DESIGN_ESTIMATE_USD, "brief": person_brief})
    head["reused"] = reused
    head["planned"] = [_public(item) for item in planned]
    head["estimated_usd"] = estimate(planned)

    additional = sum(1 for item in planned
                     if not _holds_slot(registry.get(item["person_key"])))
    if additional > headroom:
        return _refuse(head, "batch_over_headroom",
                       f"the batch needs {additional} new stored voice(s) and headroom is {headroom}")

    # 3. the season guard: JR's deferral, mechanical
    current = league_current_season(current_season)
    head["current_season"] = current
    if not force:
        if current is None:
            return _refuse(head, "unknown_current_season",
                           "the league's current season is not known: pass current_season= (the CLI reads "
                           "league_state.current_season) or set $MU_CURRENT_SEASON; force=True to design anyway")
        if season != current:
            return _refuse(head, "not_current_season",
                           f"season {season} is not the league's current season ({current}): "
                           f"designing a future cast spends slots a real cast will need; force=True to override")

    # 4. --limit
    if limit is not None:
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise DesignError(f"limit must be an integer, got {limit!r}")
        if limit < 0:
            raise DesignError(f"limit cannot be negative, got {limit}")
        planned = planned[:limit]
        head["planned"] = [_public(item) for item in planned]
        head["estimated_usd"] = estimate(planned)

    # 5. the per-run money cap (R4): refuse before the first call when the estimate is over it
    if budget is not None and head["estimated_usd"] > budget:
        return _refuse(head, "over_budget",
                       f"the estimate ${head['estimated_usd']:.4f} for {len(planned)} voice(s) is over "
                       f"--max-usd ${budget:.4f}: nothing was designed (raise the cap, or --limit the batch)")

    if dry_run:
        head["status"] = STATUSES_DRY_RUN
        head["headroom_after"] = headroom
        return head

    designed, failed = [], []
    spent = 0.0
    for index, item in enumerate(planned):
        if budget is not None and spent + DESIGN_ESTIMATE_USD > budget:
            head["stopped_reason"] = "over_budget"
            head["undesigned"] = [_public(rest)["person_key"] for rest in planned[index:]]
            break
        try:
            result = design_one(client, item["brief"], registry, model=model, run_id=run,
                                preview_dir=preview_dir)
        except Exception as exc:                    # noqa: BLE001 - one bad design must not lose the other 59
            failed.append({"person_key": item["person_key"], "error": f"{type(exc).__name__}: {exc}"})
            continue
        designed.append(result)
        spent += float(result.get("usd") or 0.0)

    head["designed"] = designed
    head["failed"] = failed
    head["spent_usd"] = round(spent, 6)
    head["headroom_after"] = registry.headroom()
    head["status"] = (STATUSES_PARTIAL if (failed or head["stopped_reason"]) else STATUSES_OK)
    return head


def _refuse(head, reason, message):
    """Close the report as a refusal: the reason, the plain sentence, and no call made and nothing written."""
    head = dict(head)
    head.update({"status": STATUSES_BLOCKED, "reason": reason, "message": message,
                 "designed": [], "failed": [], "spent_usd": 0.0})
    return head


def _public(item):
    """A planned item without the brief itself (the report shows the hash, not the prose)."""
    return {key: value for key, value in item.items() if key != "brief"}


def _usd(value):
    """A money cap as a finite non-negative float, or a refusal."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)) \
            or float(value) < 0:
        raise DesignError(f"max_usd must be a finite non-negative number, got {value!r}")
    return float(value)


def format_report(result):
    """A design run's report as plain lines, for the CLI to print — the cast, the counts, the estimate, the spend.

    A dry run prints exactly this and calls nothing; a real run prints the same lines plus what each call created.
    """
    if not isinstance(result, dict) or "status" not in result:
        raise DesignError("format_report needs the dict design_cast returns")
    lines = [f"voice design — season {result.get('season')}"
             + (f" (league season {result.get('current_season')})" if result.get("current_season") else "")
             + (" — dry run" if result.get("dry_run") else "")]
    if result.get("status") == STATUSES_BLOCKED:
        lines.append(f"refused [{result.get('reason')}]: {result.get('message')}")
        return "\n".join(lines)

    summary = result.get("summary") or {}
    lines.append(f"  cast: {summary.get('total', 0)} people — {summary.get('designed', 0)} designed, "
                 f"{summary.get('stock', 0)} stock (no slot, no TTL, $0), "
                 f"{result.get('skipped_stock', 0)} stock row(s) skipped here")
    lines.append(f"  headroom: {result.get('headroom_before')} stored-voice slot(s) free of "
                 f"{CAP}" + (f", {result.get('headroom_after')} after" if result.get("headroom_after") is not None
                             else ""))

    planned = result.get("planned") or []
    if planned:
        lines.append(f"  to design ({len(planned)}, limit {result.get('limit')}):")
        for item in planned:
            lines.append(f"    {str(item.get('person_key')):<22} {str(item.get('display_name') or ''):<24} "
                         f"{str(item.get('brief_sha256') or '')[:12]}")
    reused = result.get("reused") or []
    if reused:
        lines.append(f"  reused ({len(reused)}, same brief, live voice):")
        for item in reused:
            lines.append(f"    {str(item.get('person_key')):<22} {item.get('voice_id')}")
    designed = result.get("designed") or []
    if designed:
        lines.append(f"  designed ({len(designed)}, ${result.get('spent_usd', 0.0):.6f}):")
        for item in designed:
            replaced = f"  replaced {item.get('replaced')}" if item.get("replaced") else ""
            deleted = " (deleted)" if item.get("deleted") else ""
            lines.append(f"    {str(item.get('person_key')):<22} {item.get('voice_id'):<22} "
                         f"${item.get('usd', 0.0):.6f}  {item.get('preview_path') or 'no preview'}"
                         f"{replaced}{deleted}")
            if item.get("delete_error"):
                lines.append(f"      the old voice was NOT deleted ({item['delete_error']}): its slot is still "
                             f"counted, as a retired row")
    for item in result.get("failed") or []:
        lines.append(f"  FAILED {item.get('person_key')}: {item.get('error')}")

    lines.append(f"  estimate: ${result.get('estimated_usd', 0.0):.4f} "
                 f"(${DESIGN_ESTIMATE_USD:.4f} × {len(planned)})")
    if result.get("max_usd") is not None:
        lines.append(f"  budget: spent ${result.get('spent_usd', 0.0):.4f} of --max-usd "
                     f"${result['max_usd']:.4f}")
    if result.get("stopped_reason"):
        lines.append(f"  STOPPED [{result['stopped_reason']}]: "
                     f"{len(result.get('undesigned') or [])} voice(s) were not designed")
    return "\n".join(lines)


def _live_design(row, sha):
    """A designed row that is still the answer to this brief: active, not stock, same hash, not expired."""
    return bool(row and not row.get("stock") and row.get("status") == ACTIVE
                and row.get("brief_sha256") == sha and not _expired(row))


def _holds_slot(row):
    """Does this person's existing row occupy a stored-voice slot? A re-design replaces it, adding none."""
    return bool(row and not row.get("stock") and row.get("status") == ACTIVE)


def league_current_season(explicit=None, environ=None):
    """The season the league is actually in: the caller's word, else `$MU_CURRENT_SEASON`, else None (unknown).

    Never the calendar year — a save at 2027 is *not* the year of the run, and guessing here would defeat the season
    guard it exists to enforce.
    """
    if explicit is not None:
        return _season(explicit)
    value = (environ if environ is not None else os.environ).get(CURRENT_SEASON_ENV)
    if value is None or not str(value).strip():
        return None
    return _season(value)


def _season(value):
    """A year as an int, or a refusal: a season is never read from a half-parsed flag."""
    try:
        year = int(value)
    except (TypeError, ValueError):
        raise DesignError(f"season must be a year, got {value!r}") from None
    if year < 1900 or year > 2200:
        raise DesignError(f"season {year} is not a plausible league year")
    return year


# ------------------------------------------------------------------------------------ shape ---
def _person_key(source):
    key = _text(source.get("person_key"))
    if not key:
        raise DesignError("a person needs a person_key: it is what the registry files the voice under")
    return key


def _brief_sha(brief):
    sha = _text(brief.get("brief_sha256"))
    if not sha:
        raise DesignError(f"brief for {brief.get('persona_key')!r} has no brief_sha256: "
                          f"idempotence depends on it (tools.voice_cast.brief.brief_for)")
    return sha


def _brief_row(briefs, person_key, row):
    """This person's brief: from the caller's mapping/list, else computed from the cast row's own material."""
    found = None
    if isinstance(briefs, dict):
        found = briefs.get(person_key)
        if found is None:
            return brief_module.brief_for(row, row.get("brief_input") or {})
    elif briefs is not None:
        for candidate in briefs:
            if isinstance(candidate, dict) and candidate.get("persona_key") == person_key:
                found = candidate
                break
    else:
        return brief_module.brief_for(row, row.get("brief_input") or {})
    if not isinstance(found, dict):
        return brief_module.brief_for(row, row.get("brief_input") or {})
    if not _text(found.get("brief_sha256")):
        # A brief the caller assembled without its hash is recomputed, so idempotence always has a hash to hold.
        found = dict(found)
        found["brief_sha256"] = brief_module.payload_sha256(found)
    return found


def _display_name(person_key):
    """An API-safe display name for a person key: `gm:4821` -> `mu-gm-4821` (the API allows letters, digits, dashes)."""
    slug = NAME_SAFE.sub("-", person_key.lower()).strip("-")
    return f"mu-{slug}"[:60]


def _voice_id(response):
    """The persistent `voice_...` from a create response (`id`, `name`, or a plain dict's key)."""
    if isinstance(response, dict):
        value = response.get("id") or response.get("name")
    else:
        value = getattr(response, "id", None) or getattr(response, "name", None)
    value = _text(value)
    if not value:
        raise DesignError(f"the Voice Design response carried no voice id: {response!r}")
    return value


def _preview_bytes(response):
    """The `sample_audio` WAV bytes (or base64 text) from a create response, or None when there is none."""
    audio = response.get("sample_audio") if isinstance(response, dict) else getattr(response, "sample_audio", None)
    if audio is None:
        return None
    data = audio.get("data") if isinstance(audio, dict) else getattr(audio, "data", None)
    if data is None:
        data = audio if isinstance(audio, (bytes, bytearray)) else None
    if data is None:
        return None
    if isinstance(data, str):
        import base64
        try:
            data = base64.b64decode(data)
        except (ValueError, TypeError) as exc:
            raise DesignError(f"the preview audio is not base64: {exc}") from None
    return bytes(data) or None


def _save_preview(data, voice_id, preview_dir=None):
    """Write the audition WAV under `data/voice_cast/previews/<voice_id>.wav`; return its path as recorded."""
    if not data:
        return None
    directory = Path(preview_dir) if preview_dir is not None else PREVIEW_DIR
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{voice_id}.wav"
    path.write_bytes(data)
    try:
        return path.resolve().relative_to(ROOT).as_posix()      # a registry path is read from the repo root
    except ValueError:
        return str(path)                                       # a caller's own directory (a test's tmp_path)


def _run_id(prefix):
    """A run id for the ledger when the caller gave none: `design-2026-20261119T141647Z` style."""
    return f"{prefix}-{_utcnow().strftime('%Y%m%dT%H%M%SZ')}"
