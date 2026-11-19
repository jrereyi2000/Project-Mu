"""Deterministic voice design briefs for the speaking cast (VOICE_CAST_SCAFFOLDING_PLAN §2.2, U2).

A brief is the description a Voice Design call is made from. It is derived only from persona material that already
exists, so the same person always produces the same brief and the same ``brief_sha256``: on any machine, at any time,
twice in the same run. Nothing here touches the database, the network or a model; ``tools/voice_cast/cast.py``
gathers the material, and this module is a pure function of it (PROJECT_SPEC §7.x "Voice cast").

    from tools.voice_cast import brief
    brief.brief_for(person, persona) -> {"persona_key", "display_name_hint", "gender", "accent_target",
                                         "age_band", "pace", "register", "style_hint", "brief_text",
                                         "brief_sha256"}

Where a register comes from:

* **GM** — ``gm_profiles.voice_card`` through :func:`engines.gm_voices.parse_card`, verbatim. A missing or invalid card
  falls back to the same trait template :func:`engines.gm_personas._card_for` uses
  (:func:`engines.gm_voices.template_card`), so a GM is never voiceless and the fallback is stable.
* **Owner and coach** — the reviewed profile's ``voice`` block (``personality/owner_profiles.py``,
  ``personality/coach_profiles.py``).
* **Media** — the archetype entry's ``voice`` (``newsroom/config/agent_personas.json``).

``accent_target`` is a designed target, not a clone: the team's region and market size, read from
:mod:`engines.market_constants` (the franchise's ``B``), never a real person's accent. Gender and age are only ever
reported when the persona states them; nothing is guessed from a name.

Keys consumed on ``person`` (a :func:`tools.voice_cast.cast.cast` row):
    ``person_key``, ``role``, ``team``, ``display_name``.

Keys consumed on ``persona`` (cast.py's ``brief_input``), by role:
    every role: ``role``, ``team``, ``display_name`` / ``name``, ``gender``, ``age`` or ``age_band``, ``sliders``,
        ``traits``, ``samples``, ``voice``.
    gm: ``voice_card`` (stored card, JSON text or dict), ``gm_traits`` as {aggressiveness, risk_appetite,
        pick_affinity, youth_bias} (the `gm_profiles` columns cast.py reads; ``traits`` when ``gm_traits`` is
        absent, for a caller that carries only the 0-1 dict), ``template_role`` ("GM" or "COACH_GM").
    owner / coach / media: ``voice`` (a string, or a dict carrying ``register``).
"""
from __future__ import annotations

import hashlib
import json

from engines import gm_voices, market_constants

__all__ = [
    "BRIEF_FIELDS", "brief_for", "payload_sha256", "team_accent_target",
    "GENDERS", "AGE_BANDS", "PACES",
]

# The brief's shape, in the order §2.2 states it.
BRIEF_FIELDS = (
    "persona_key",
    "display_name_hint",
    "gender",
    "accent_target",
    "age_band",
    "pace",
    "register",
    "style_hint",
    "brief_text",
    "brief_sha256",
)

GENDERS = ("male", "female", "neutral", "unknown")
AGE_BANDS = ("young", "mid", "older", "unknown")
PACES = ("brisk", "measured", "slow")
AGE_WORDS = {"young": "young", "mid": "middle-aged", "older": "older"}   # age_band -> the plain word a brief uses

# Tunables, stated once so the brief can be reasoned about.
PACE_BRISK_AT = 0.62      # energy at or above this is brisk
PACE_SLOW_AT = 0.38       # energy at or below this is slow
MARKET_MAJOR_AT = 65.0    # market_constants B at or above this is a major market
MARKET_MID_AT = 50.0      # ... else mid, else small
YOUNG_BELOW = 35          # an age below this is young
OLDER_FROM = 55           # an age at or above this is older

SLIDER_KEYS = ("temperament", "sociability", "confidence", "openness", "warmth", "drive")
GM_TRAIT_KEYS = ("aggressiveness", "risk_appetite", "pick_affinity", "youth_bias")

# Franchise -> (nickname used by market_constants.TEAM_MARKET, the accent family the library audit measured for its
# metro, most specific first). This is the audit's own 32-row table (`data/reference/voice_library_audit/
# coverage.json`, `VOICE_LIBRARY_AUDIT_2026-11-19.md` §3) shipped as data: the catalogue's vocabulary is the authority
# (there is no "New York" or "Boston" label, only East Coast), so 32 metros collapse onto six of its eight labels.
# `market_constants` holds market gravity and no geography at all, which is why the family cannot be derived from it —
# a region word (the pre-audit table's five buckets) got 16 of 32 teams wrong (audit-c1 M4).
TEAM_REGIONS = {
    "ARI": ("Cardinals", ("West Coast", "General American")),               # the audit's row is labelled AZ (Phoenix)
    "ATL": ("Falcons", ("Inland Southern", "General American")),
    "BAL": ("Ravens", ("East Coast", "General American")),
    "BUF": ("Bills", ("East Coast", "General American")),
    "CAR": ("Panthers", ("Inland Southern", "General American")),
    "CHI": ("Bears", ("Midwest", "General American")),
    "CIN": ("Bengals", ("Midwest", "General American")),
    "CLE": ("Browns", ("Midwest", "General American")),
    "DAL": ("Cowboys", ("Inland Southern", "Gulf Coast", "General American")),
    "DEN": ("Broncos", ("General American", "West Coast")),
    "DET": ("Lions", ("Midwest", "General American")),
    "GB": ("Packers", ("Midwest", "General American")),
    "HOU": ("Texans", ("Gulf Coast", "General American")),
    "IND": ("Colts", ("Midwest", "General American")),
    "JAX": ("Jaguars", ("Inland Southern", "Gulf Coast", "General American")),
    "KC": ("Chiefs", ("Midwest", "General American")),
    "LAC": ("Chargers", ("West Coast", "General American")),
    "LAR": ("Rams", ("West Coast", "General American")),
    "LV": ("Raiders", ("West Coast", "General American")),
    "MIA": ("Dolphins", ("Gulf Coast", "General American")),
    "MIN": ("Vikings", ("Northwest", "Midwest", "General American")),
    "NE": ("Patriots", ("East Coast", "General American")),
    "NO": ("Saints", ("Gulf Coast", "Inland Southern", "General American")),
    "NYG": ("Giants", ("East Coast", "General American")),
    "NYJ": ("Jets", ("East Coast", "General American")),
    "PHI": ("Eagles", ("East Coast", "General American")),
    "PIT": ("Steelers", ("Midwest", "East Coast", "General American")),
    "SEA": ("Seahawks", ("Northwest", "General American")),
    "SF": ("49ers", ("West Coast", "General American")),
    "TB": ("Buccaneers", ("Gulf Coast", "Inland Southern", "General American")),
    "TEN": ("Titans", ("Inland Southern", "General American")),
    "WAS": ("Commanders", ("East Coast", "General American")),
}
TEAM_ALIASES = {"WSH": "WAS", "JAC": "JAX", "ARZ": "ARI", "AZ": "ARI", "LVR": "LV"}   # AZ: this league stores Arizona as AZ (engines/coach_save_sync.py:34)

# Persona words that name a role, normalised to the four cast roles plus "profile" (voice-block roles).
ROLE_WORDS = {
    "gm": "gm",
    "owner": "owner",
    "coach": "coach", "hc": "coach", "oc": "coach", "dc": "coach",
    "media": "media", "writer": "media", "pundit": "media", "national": "media", "beat": "media",
    "columnist": "media",
}

GENDER_WORDS = {
    "male": "male", "m": "male", "man": "male",
    "female": "female", "f": "female", "woman": "female",
    "neutral": "neutral", "androgynous": "neutral", "nonbinary": "neutral", "non-binary": "neutral",
}


# ------------------------------------------------------------------ helpers --
def _text(value):
    """A stripped string, or None."""
    return value.strip() if isinstance(value, str) and value.strip() else None


def _number(value):
    """A float, or None; booleans are not numbers here."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _role(person, persona):
    """The cast role: "gm", "owner", "coach", "media", or "profile" (voice block from any reviewed profile)."""
    for source in (person, persona):
        for name in ("role", "persona_type"):
            raw = _text(source.get(name))
            if raw and raw.lower() in ROLE_WORDS:
                return ROLE_WORDS[raw.lower()]
    key = _text(person.get("person_key")) or ""
    if ":" in key:
        head = key.split(":", 1)[0].strip().lower()
        if head in ROLE_WORDS:
            return ROLE_WORDS[head]
    if "voice_card" in persona:
        return "gm"
    return "profile"


def _team_abbr(value):
    """An abbreviation, nickname or "City Nickname" -> the team abbreviation, or None."""
    raw = _text(value)
    if not raw:
        return None
    upper = TEAM_ALIASES.get(raw.upper().replace(".", ""), raw.upper().replace(".", ""))
    if upper in TEAM_REGIONS:
        return upper
    low = raw.lower()
    for abbr, (nickname, _region) in TEAM_REGIONS.items():
        if low == nickname.lower():
            return abbr
    for abbr, (nickname, _region) in TEAM_REGIONS.items():
        if nickname.lower() in low.split():
            return abbr
    return None


def team_accent_target(team):
    """The club's accent target: the audit's family, then its market band.

    "Inland Southern, General American (small market)" for ATL — most specific label first, General American last,
    because that is the one label that means "no regional colour" and every one of the 32 metros sits in it. The band
    is `engines.market_constants`' own `B` (market gravity is the one thing that module does carry); the labels are the
    library audit's measured per-metro row, never a guess from the market. "none" when the team is unknown.
    """
    abbr = _team_abbr(team)
    if abbr is None:
        return "none"
    nickname, accents = TEAM_REGIONS[abbr]
    if nickname not in market_constants.TEAM_MARKET:
        return "none"
    try:
        market_b = float(market_constants.market(nickname)["B"])
    except (KeyError, TypeError, ValueError):
        return "none"
    band = ("major" if market_b >= MARKET_MAJOR_AT
            else "mid" if market_b >= MARKET_MID_AT
            else "small")
    return f"{', '.join(accents)} ({band} market)"


def _gender(persona):
    """A stated gender, normalised; never inferred from a name."""
    for name in ("gender", "sex"):
        raw = _text(persona.get(name))
        if raw and raw.lower() in GENDER_WORDS:
            return GENDER_WORDS[raw.lower()]
    return "unknown"


def _age_band(persona):
    """A stated age band, or a band from a stated age; "unknown" otherwise."""
    raw = _text(persona.get("age_band"))
    if raw and raw.lower() in AGE_BANDS:
        return raw.lower()
    age = _number(persona.get("age"))
    if age is None:
        return "unknown"
    if age < YOUNG_BELOW:
        return "young"
    if age >= OLDER_FROM:
        return "older"
    return "mid"


def _sliders(persona):
    """The reviewed profile's 0-10 sliders, as floats (only the six known keys)."""
    raw = persona.get("sliders")
    out = {}
    if isinstance(raw, dict):
        for name in SLIDER_KEYS:
            value = _number(raw.get(name))
            if value is not None:
                out[name] = value
    return out


def _gm_traits(persona):
    """A GM's 0-1 trait dict, as floats.

    `gm_traits` is the key cast.py fills from `gm_profiles`' own columns; `traits` is the older shape, and it is also
    where the persona *trait codes* arrive as a list. Reading the dict first is what stops a GM's real aggressiveness
    and risk appetite from being dropped on the floor because his persona traits happen to be a list (audit-c1 F9).
    """
    raw = persona.get("gm_traits")
    if not isinstance(raw, dict):
        raw = persona.get("traits")
    out = {}
    if isinstance(raw, dict):
        for name in GM_TRAIT_KEYS:
            value = _number(raw.get(name))
            if value is not None:
                out[name] = value
    return out


def _energy(sliders, traits):
    """A 0-1 energy signal: the profile sliders when present, else the GM's aggressiveness and risk appetite."""
    if sliders:
        keys = [k for k in ("sociability", "confidence", "drive") if k in sliders]
        if keys:
            return sum(sliders[k] for k in keys) / len(keys) / 10.0
    if traits:
        keys = [k for k in ("aggressiveness", "risk_appetite") if k in traits]
        if keys:
            return sum(traits[k] for k in keys) / len(keys)
    return None


def _pace(energy):
    """"brisk" | "measured" | "slow" from the energy signal."""
    if energy is None:
        return "measured"
    if energy >= PACE_BRISK_AT:
        return "brisk"
    if energy <= PACE_SLOW_AT:
        return "slow"
    return "measured"


def _tone(sliders, traits):
    """One plain tone word: from warmth, or from a GM's aggressiveness."""
    if "warmth" in sliders:
        warmth = sliders["warmth"]
        return "warm" if warmth >= 6 else "cool" if warmth <= 3 else "even"
    if "aggressiveness" in traits:
        aggressiveness = traits["aggressiveness"]
        return "blunt" if aggressiveness >= 0.65 else "careful" if aggressiveness <= 0.35 else "even"
    return "even"


def _trait_words(persona, limit=2):
    """Up to `limit` plain words from a profile's trait codes ("HOT_TAKER" -> "hot taker")."""
    raw = persona.get("traits")
    if not isinstance(raw, (list, tuple)):
        return []
    words = []
    for item in raw:
        text = _text(item)
        if not text:
            continue
        words.append(" ".join(text.replace("-", "_").split("_")).strip().lower())
        if len(words) >= limit:
            break
    return words


def _style_hint(tone, pace, persona):
    """A short plain-words line: tone, pacing, and what the persona leans toward."""
    parts = [f"{tone} tone", f"{pace} pace"]
    leans = _trait_words(persona)
    if leans:
        parts.append("leaning " + ", ".join(leans))
    return ", ".join(parts)


def _voice_block_register(voice):
    """The register out of a reviewed profile's voice block: a string, or a dict carrying "register"."""
    if isinstance(voice, dict):
        return _text(voice.get("register"))
    return _text(voice)


def _register_for(role, persona, pace, tone):
    """(register, the card or None) — the authored material when it validates, else the deterministic template."""
    if role == "gm":
        card = gm_voices.parse_card(persona.get("voice_card"))
        if card is not None:
            return card["register"], card
        template_role = _text(persona.get("template_role")) or "GM"
        card = gm_voices.template_card(_gm_traits(persona), role=template_role.upper())
        return card["register"], card
    register = _voice_block_register(persona.get("voice"))
    if register:
        return register, None
    return f"Speaks in {tone}, {pace} terms, with the words of the job and no flourish.", None


def _samples(persona, card, limit=2):
    """Up to `limit` authored lines: the GM card's samples first, else any the persona carries."""
    raw = (card or {}).get("samples")
    if not isinstance(raw, (list, tuple)):
        raw = persona.get("samples")
    if not isinstance(raw, (list, tuple)):
        return []
    out = []
    for item in raw:
        text = _text(item)
        if text:
            out.append(text)
        if len(out) >= limit:
            break
    return out


def _sentence(text):
    """Ensure a fragment reads as a sentence."""
    text = text.strip()
    return text if text[-1:] in ".!?\"'" else text + "."


def _article(word):
    """"a" or "an" for the word that follows."""
    return "an" if word[:1].lower() in "aeiou" else "a"


def _accent_words(accent_target):
    """(labels, band) out of a descriptor like "Inland Southern, General American (small market)"."""
    text = str(accent_target or "").strip()
    band = None
    if text.endswith(")") and "(" in text:
        head, _, tail = text.rpartition("(")
        band = tail.rstrip(")").strip() or None
        text = head.strip()
    labels = [part.strip() for part in text.split(",") if part.strip()]
    return labels, band


def _cast_sentence(gender, age_band, accent_target):
    """The one sentence that states who the voice is for — in words, never a guess dressed as a fact."""
    gender_word = None if gender == "unknown" else gender
    age_word = AGE_WORDS.get(age_band)
    head = age_word or gender_word or "adult"
    article = _article(head)
    if gender_word and age_word:
        subject = f"Cast {article} {age_word} {gender_word} voice"
    elif gender_word:
        subject = f"Cast {article} {gender_word} voice, age unstated"
    elif age_word:
        subject = f"Cast {article} {age_word} voice, gender unstated"
    else:
        subject = "Cast an adult voice, age and gender unstated"
    if accent_target == "none":
        accent = "no fixed accent"
    else:
        labels, band = _accent_words(accent_target)
        joined = " or ".join(labels)
        accent = f"{_article(joined)} {joined} accent" + (f" ({band})" if band else "")
    return f"{subject}, with {accent}."


def _brief_text(register, samples, pace, tone, gender, age_band, accent_target):
    """2-4 sentences in speech terms; never a name."""
    parts = [
        _sentence(register),
        f"Keep the pace {pace} and the tone {tone}.",
    ]
    if samples:
        parts.append(_sentence("Lines in that register: " + " / ".join(f'"{s}"' for s in samples)))
    parts.append(_cast_sentence(gender, age_band, accent_target))
    return " ".join(parts[:4])


def payload_sha256(brief):
    """sha256 of the canonical JSON (sorted keys) of every brief field except ``brief_sha256``."""
    body = {name: brief[name] for name in BRIEF_FIELDS if name != "brief_sha256"}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# -------------------------------------------------------------------- brief --
def brief_for(person, persona):
    """One deterministic design brief for one person. Pure: the same inputs always give the same dict and hash."""
    if not isinstance(person, dict):
        raise TypeError("person must be a dict")
    if not isinstance(persona, dict):
        raise TypeError("persona must be a dict (cast.py's brief_input)")

    role = _role(person, persona)
    abbr = _team_abbr(person.get("team")) or _team_abbr(persona.get("team"))
    accent_target = team_accent_target(abbr) if abbr else "none"

    sliders = _sliders(persona)
    traits = _gm_traits(persona) if role == "gm" else {}
    pace = _pace(_energy(sliders, traits))
    tone = _tone(sliders, traits)

    register, card = _register_for(role, persona, pace, tone)
    samples = _samples(persona, card)
    style_hint = _style_hint(tone, pace, persona)
    gender = _gender(persona)
    age_band = _age_band(persona)

    persona_key = _text(person.get("person_key")) or _text(persona.get("person_key"))
    if not persona_key:
        persona_key = f"{role}:{abbr.lower() if abbr else 'unknown'}"
    display_name_hint = (_text(person.get("display_name"))
                         or _text(persona.get("display_name"))
                         or _text(persona.get("name"))
                         or f"{role} ({abbr or 'unknown'})")

    brief = {
        "persona_key": persona_key,
        "display_name_hint": display_name_hint,
        "gender": gender,
        "accent_target": accent_target,
        "age_band": age_band,
        "pace": pace,
        "register": register,
        "style_hint": style_hint,
        "brief_text": _brief_text(register, samples, pace, tone, gender, age_band, accent_target),
        "brief_sha256": "",
    }
    brief["brief_sha256"] = payload_sha256(brief)
    return brief
