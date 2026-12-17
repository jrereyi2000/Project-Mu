"""Seasonal portrait pass prompt templates, as data (SEASONAL_PORTRAIT_PLAN.md
§2.3, §2.6, U3).

The pure seasonal planner (``season_policy.py``) describes *what* changes for a
player-season; this module turns each planned pass into the exact edit prompt
handed to a generation backend. Every template carries the strict preserve and
negative language required by the plan:

* preserve the face, skin tone, expression, and background/transparent alpha;
* never change the jersey, collar, NFL shield, or donor plate unless the pass
  explicitly changes the jersey (and the donor plate stays bit-exact);
* no logos, brand names, trademarks, extra jewelry, unrequested hair or
  facial-hair changes, face replacement, text, or watermarks.

Public entry points:

``template_for(kind)``
    The raw template text for a pass kind (or template name), aliases resolved.

``prompt_sha256(text)``
    The hex SHA-256 of a rendered prompt.

``build_pass_prompt(pass_entry, *, context=None, plan=None, before=None, after=None, config=None)``
    Renders one pass prompt. ``pass_entry`` is either a planner prompt/pass
    spec dict (as produced by ``season_policy._prompt_spec`` / stored in
    ``plan["prompts"]`` / ``plan["passes"]``) or a pass kind string with the
    explicit values supplied through ``context``/``before``/``after``/``extra``
    keyword arguments. Missing required from/to/age slots raise ``ValueError``,
    and a prompt is never returned with an unfilled ``{SLOT}``.

``render_pass_prompts(plan, *, context=None, config=None)``
    Builds one prompt dict per pass of a player-season plan:
    ``{"kind", "template", "prompt", "prompt_sha256"}``.

No pass generates a stranger's face: ``age_up`` edits from the immutable base
using the canonical ``03_age_face.txt`` semantics with ``{TARGET_AGE}`` and the
total delta from the base age, and a canonical-sheet age-up receives the
approved ``30s`` sheet bytes as its Image 1 reference (and names its path)
instead of generating a new face.
"""
from __future__ import annotations

import hashlib
import re
from typing import Any, Mapping

#: Bumped whenever template text or slot semantics change.
TEMPLATE_VERSION = "season-portrait-prompts-v2"

#: A ``{SLOT}`` in a template. Every slot must be filled; a leftover raises.
SLOT_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")

#: The canonical negative list shared by every pass. Never put brand names in a
#: template or in this data.
NEGATIVE_LIST: tuple[str, ...] = (
    "no logos, brand names, trademarks, or brand marks anywhere in the image",
    "no extra jewelry unless explicitly requested by this pass",
    "no hair change unless explicitly requested by this pass",
    "no facial-hair change unless explicitly requested by this pass",
    "no face change, face replacement, or facial-structure change",
    "no skin tone change",
    "no text, letters, captions, or watermarks",
    "no change to the background or transparent alpha channel",
    "no change to the jersey, collar, NFL shield, or donor plate pixels unless this pass explicitly changes the jersey",
)

#: Pass kinds in scheduler order (base generation first, age-up last).
KINDS: tuple[str, ...] = ("base", "jersey", "hair", "facial_hair", "jewelry", "age_up")

#: Template names as recorded in planner prompt specs / prompt provenance.
TEMPLATE_NAMES: dict[str, str] = {
    "base": "base",
    "jersey": "jersey_splice",
    "hair": "hair_edit",
    "facial_hair": "facial_hair_edit",
    "jewelry": "jewelry_edit",
    "age_up": "03_age_face.txt",
    "canonical_sheet": "canonical_sheet_stage",
}

# --- templates ------------------------------------------------------------------------------------
#: Base headshot look. The profile is optional; when absent the slot says so.
BASE_TEMPLATE = (
    "Create a clean media-day NFL player headshot portrait of {SUBJECT} on a "
    "transparent RGBA background, framed from the shoulders up and facing forward "
    "with natural studio lighting and natural skin texture. "
    "Appearance: {APPEARANCE}. "
    "Profile notes: {PROFILE}. "
    "Preserve the face, skin tone, expression, and transparent background/alpha "
    "exactly when a reference image is supplied; never invent a different identity "
    "or alter facial structure, hair texture, or skin tone. "
    "Negative prompt: {NEGATIVE}."
)

#: Q5 direction: base head swapped head-only onto the donor jersey plate/collar
#: aperture, plate pixels bit-exact, team colors and number from context only.
JERSEY_TEMPLATE = (
    "Head-only jersey splice, donor-plate method. Image 1 is the current head portrait (starting from the base head); "
    "Image 2 is the donor jersey plate with its collar aperture. "
    "Take ONLY the head from Image 1 and place it head-only onto the donor jersey "
    "plate/collar aperture from Image 2, inpainting the neck inside the collar mask. "
    "The donor plate pixels must stay bit-exact: do not redraw, recolor, rescale, "
    "crop, or alter any pixel of the donor jersey plate or collar aperture, and keep "
    "the collar and NFL shield untouched. "
    "Explicit change: from jersey {FROM_TEAM} number {FROM_NUMBER} to jersey "
    "{TO_TEAM} number {TO_NUMBER}. "
    "Use team colors {TEAM_COLORS} and jersey number {NUMBER} from the season "
    "context; never guess, invent, or substitute different team colors or a "
    "different jersey number. The number {NUMBER} must read clearly on the chest "
    "and shoulders with no other digits. "
    "Preserve the face, skin tone, expression, and transparent background/alpha "
    "exactly; keep hair, facial hair, and existing jewelry unchanged. "
    "Negative prompt: {NEGATIVE}."
)

#: Identity-preserving hair edit inside the head region; texture invariant and
#: explicit from -> to state.
HAIR_TEMPLATE = (
    "Hair edit only. Edit only the hair inside the head region of the person in "
    "Image 1 (the current working portrait), keeping the same identity. "
    "Explicit change: from {FROM_HAIR} "
    "to {TO_HAIR}. "
    "Keep the hair texture invariant at {HAIR_TEXTURE}; never change the hair "
    "texture type. "
    "Preserve the face, skin tone, expression, and transparent background/alpha "
    "exactly; keep facial structure, facial hair, jewelry, jersey, collar, NFL "
    "shield, and donor plate pixels unchanged. "
    "Negative prompt: {NEGATIVE}."
)

#: Facial-hair edit: explicit from -> to; preserve face; greying only via age-up.
FACIAL_HAIR_TEMPLATE = (
    "Facial-hair edit only. Edit only the facial hair of the person in "
    "Image 1 (the current working portrait), keeping the same identity. Explicit change: from "
    "{FROM_FACIAL_HAIR} to {TO_FACIAL_HAIR}. Do not add or remove facial hair "
    "beyond this explicit change. "
    "Do not add grey colour or change hair colour in this pass; any greying belongs "
    "only to the age-up pass. "
    "Preserve the face, skin tone, expression, and transparent background/alpha "
    "exactly; keep hair, jewelry, jersey, collar, NFL shield, and donor plate "
    "pixels unchanged. "
    "Negative prompt: {NEGATIVE}."
)

#: Jewelry edit by size/complexity/quality tier 0-3 (silver and gold same tier),
#: plain descriptions only, collar/NFL shield untouched.
JEWELRY_TEMPLATE = (
    "Jewelry edit only, tier {TIER} ({TIER_GUIDANCE}). Edit only the jewelry of "
    "the person in Image 1 (the current working portrait). Explicit change: from {FROM_JEWELRY} to "
    "{TO_JEWELRY}. Add only the exact jewelry pieces listed in the 'to' state and "
    "no other pieces; remove listed 'from' pieces that are not in the 'to' state. "
    "Use plain descriptions only: no brand names, logos, trademarks, or designer "
    "marks. Silver and gold are the same tier — metal is not a tier, so use the "
    "metal named in each piece description. Do not place jewelry over or covering "
    "the face. "
    "Preserve the face, skin tone, expression, and transparent background/alpha "
    "exactly; keep the collar, NFL shield, and donor plate pixels untouched. "
    "Negative prompt: {NEGATIVE}."
)

#: Full age-up from the immutable base using the canonical 03_age_face.txt
#: semantics; {TARGET_AGE} is the current age and {TOTAL_DELTA} is age - base_age,
#: never chained incremental aging.
AGE_UP_TEMPLATE = (
    "Using Image 1 (the immutable base portrait at age {BASE_AGE}) as the exact "
    "reference, show how this person would look at approximately {TARGET_AGE} years "
    "old. Apply a total age delta of {TOTAL_DELTA} years from the immutable base in "
    "one pass — never chain or stack incremental aging from a previous aged image. "
    "Preserve their exact facial structure, eye shape and spacing, nose, jawline, "
    "expression, and skin tone without morphing or replacing features. Apply "
    "realistic age markers for {TARGET_AGE}, such as forehead lines, crow's feet, "
    "nasolabial folds, subtle facial fat shifts, and greying (graying) or thinning "
    "hair. Keep natural photographic skin texture, lighting, pose, and background "
    "consistent with the original photo, avoiding plastic smoothing or caricature. "
    "Preserve the face, skin tone, expression, and transparent background/alpha "
    "exactly; keep the jersey, collar, NFL shield, and donor plate pixels unchanged. "
    "Negative prompt: {NEGATIVE}."
)

#: Canonical cast age-up: stage the approved 30s sheet path instead of generating
#: a new face.
CANONICAL_SHEET_TEMPLATE = (
    "Canonical 30s sheet stage — do not generate a new face. Image 1 is the "
    "approved canonical appearance sheet at {SHEET} (label {SHEET_LABEL}). Use "
    "this approved canonical appearance sheet as the approved aged reference for "
    "this player at approximately {TARGET_AGE} years old, replacing the prior "
    "base portrait. "
    "Do not create, redraw, or morph a new face; stage the approved sheet image "
    "as-is with its transparent RGBA background preserved. "
    "Preserve the face identity, skin tone, expression, and transparent "
    "background/alpha exactly; keep the jersey, collar, NFL shield, and donor plate "
    "pixels unchanged. "
    "Negative prompt: {NEGATIVE}."
)

#: Raw template lookup by canonical template name.
TEMPLATES: dict[str, str] = {
    "base": BASE_TEMPLATE,
    "jersey_splice": JERSEY_TEMPLATE,
    "hair_edit": HAIR_TEMPLATE,
    "facial_hair_edit": FACIAL_HAIR_TEMPLATE,
    "jewelry_edit": JEWELRY_TEMPLATE,
    "03_age_face.txt": AGE_UP_TEMPLATE,
    "canonical_sheet_stage": CANONICAL_SHEET_TEMPLATE,
}

#: Planner template names accepted per kind -> canonical template name.
_TEMPLATE_ALIASES: dict[str, dict[str, str]] = {
    "base": {
        "base": "base",
        "base_profile": "base",
        "base_tee": "base",
    },
    "jersey": {
        "jersey_splice": "jersey_splice",
        "jersey-splice": "jersey_splice",
        "jersey": "jersey_splice",
        "donor_plate_splice": "jersey_splice",
    },
    "hair": {
        "hair_edit": "hair_edit",
        "hair-edit": "hair_edit",
        "hair": "hair_edit",
    },
    "facial_hair": {
        "facial_hair_edit": "facial_hair_edit",
        "facial-hair-edit": "facial_hair_edit",
        "facial_hair": "facial_hair_edit",
        "facial": "facial_hair_edit",
    },
    "jewelry": {
        "jewelry_edit": "jewelry_edit",
        "jewelry-edit": "jewelry_edit",
        "jewelry": "jewelry_edit",
        "jewellery": "jewelry_edit",
    },
    "age_up": {
        "03_age_face.txt": "03_age_face.txt",
        "03_age_face": "03_age_face.txt",
        "age_face": "03_age_face.txt",
        "age_up": "03_age_face.txt",
        "age-up": "03_age_face.txt",
        "age_up_edit": "03_age_face.txt",
        "canonical_sheet_stage": "canonical_sheet_stage",
        "canonical_sheet": "canonical_sheet_stage",
        "canonical-sheet": "canonical_sheet_stage",
    },
}

#: Pass kind aliases.
_KIND_ALIASES: dict[str, str] = {
    "base": "base",
    "base_profile": "base",
    "base_tee": "base",
    "jersey": "jersey",
    "jersey_splice": "jersey",
    "jersey-splice": "jersey",
    "hair": "hair",
    "hair_edit": "hair",
    "facial_hair": "facial_hair",
    "facial-hair": "facial_hair",
    "facialhair": "facial_hair",
    "facial": "facial_hair",
    "facial_hair_edit": "facial_hair",
    "jewelry": "jewelry",
    "jewellery": "jewelry",
    "jewelry_edit": "jewelry",
    "age_up": "age_up",
    "age-up": "age_up",
    "ageup": "age_up",
    "age": "age_up",
    "03_age_face.txt": "age_up",
    "canonical_sheet": "age_up",
    "canonical_sheet_stage": "age_up",
    "canonical-sheet": "age_up",
}

#: Tier guidance for jewelry (size / complexity / quality; metal is not a tier).
JEWELRY_TIER_GUIDANCE: dict[int, str] = {
    0: "no jewelry",
    1: "subtle basic accessory: a thin chain or simple wristband/wrist tape",
    2: "visible medium-presence piece: a chain with a small pendant, medium chain, wristband, or arm sleeve",
    3: "statement piece with the highest size, complexity, and quality: thick chain, layered chains, medallion, or custom pendant piece",
}


class _Missing(dict):
    """Lookup wrapper that never fills a slot silently."""


def _resolve_kind(value: Any) -> str:
    text = str(value or "").strip().lower().replace(" ", "_")
    kind = _KIND_ALIASES.get(text)
    if kind is None:
        raise ValueError(
            f"build_pass_prompt: unknown pass kind {value!r}; the kinds are {KINDS}"
        )
    return kind


def _resolve_template(kind: str, requested: Any = None) -> str:
    aliases = _TEMPLATE_ALIASES[kind]
    if requested is None or str(requested).strip() == "":
        if kind == "age_up":
            return "03_age_face.txt"
        return TEMPLATE_NAMES[kind]
    text = str(requested).strip().lower()
    name = aliases.get(text)
    if name is None:
        raise ValueError(
            f"build_pass_prompt: unknown template {requested!r} for pass kind {kind!r}; "
            f"accepted templates are {sorted(aliases)}"
        )
    return name


def template_for(kind: str) -> str:
    """Return the raw template text for a pass kind or template name.

    Known kinds: ``base``, ``jersey``, ``hair``, ``facial_hair``, ``jewelry``,
    ``age_up`` (plus the canonical-sheet template via ``canonical_sheet`` /
    ``canonical_sheet_stage``). Unknown names raise ``ValueError``.
    """
    text = str(kind or "").strip().lower().replace(" ", "_")
    # A raw template name is accepted directly, e.g. "canonical_sheet_stage".
    for kind_name, aliases in _TEMPLATE_ALIASES.items():
        if text in aliases:
            return TEMPLATES[aliases[text]]
    raise ValueError(
        f"template_for: unknown pass kind {kind!r}; the kinds are {KINDS}"
    )


def prompt_sha256(text: str) -> str:
    """Hex SHA-256 of the UTF-8 rendered prompt text."""
    return hashlib.sha256(str(text).encode("utf-8")).hexdigest()


def _render(template: str, values: Mapping[str, Any]) -> str:
    """Fill every ``{SLOT}`` in ``template``; refuse missing/blank/leftover slots."""
    if not isinstance(template, str) or not template.strip():
        raise ValueError("render: the template is not text")

    def substitute(match: re.Match) -> str:
        slot = match.group(1)
        if slot not in values:
            raise ValueError(f"render: the template needs {{{slot}}}, which was not given")
        value = values[slot]
        text = "" if value is None else str(value).strip()
        if not text:
            raise ValueError(f"render: the template needs {{{slot}}}, which is empty")
        return text

    rendered = SLOT_RE.sub(substitute, template)
    leftover = SLOT_RE.search(rendered)
    if leftover:
        raise ValueError(f"render: the prompt still contains an unfilled {{{leftover.group(1)}}}")
    return rendered


# --- value helpers --------------------------------------------------------------------------------
def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _first(*values: Any) -> Any:
    """The first value that is not None and not a blank string."""
    for value in values:
        if value is None:
            continue
        if isinstance(value, str) and not value.strip():
            continue
        return value
    return None


def _require_text(value: Any, *, what: str, kind: str) -> str:
    if value is None or (isinstance(value, str) and not value.strip()):
        raise ValueError(f"build_pass_prompt: {kind} pass needs {what}")
    if isinstance(value, bool):
        raise ValueError(f"build_pass_prompt: {kind} pass {what} must be text, not a bool")
    text = str(value).strip()
    if not text:
        raise ValueError(f"build_pass_prompt: {kind} pass needs {what}")
    return text


def _require_int(value: Any, *, what: str, kind: str, minimum: int = 0) -> int:
    if value is None or isinstance(value, bool):
        raise ValueError(f"build_pass_prompt: {kind} pass needs {what}")
    try:
        number = int(value)
        if isinstance(value, float) and value != number:
            raise ValueError
    except (TypeError, ValueError):
        raise ValueError(f"build_pass_prompt: {kind} pass {what} must be a whole number") from None
    if number < minimum:
        raise ValueError(
            f"build_pass_prompt: {kind} pass {what} must be >= {minimum}, got {number}"
        )
    return number


def _subject(context: Mapping[str, Any], plan: Mapping[str, Any]) -> str:
    name = _first(context.get("name"), context.get("player_name"), context.get("full_name"))
    position = _first(context.get("position"), context.get("pos"))
    if name and position:
        return f"{name} ({position})"
    if name:
        return str(name)
    return "the player"


def _colors_text(colors: Any) -> str:
    if isinstance(colors, str):
        text = colors.strip()
    elif isinstance(colors, Mapping):
        order = ["primary", "secondary"]
        values = [colors[key] for key in order if colors.get(key) not in (None, "")]
        values += [
            value for key, value in colors.items()
            if key not in order and value not in (None, "")
        ]
        text = " and ".join(str(value).strip() for value in values if str(value).strip())
    elif isinstance(colors, (list, tuple, set)):
        text = " and ".join(str(value).strip() for value in colors if str(value).strip())
    else:
        text = str(colors or "").strip()
    if not text:
        raise ValueError("build_pass_prompt: jersey pass team colors were empty")
    return text


def _negative_text(entry: Mapping[str, Any], extra: Mapping[str, Any]) -> str:
    phrases: list[str] = list(NEGATIVE_LIST)
    seen = {phrase.lower() for phrase in phrases}
    for source in (entry.get("negative"), extra.get("negative")):
        if isinstance(source, str):
            source = [source]
        if isinstance(source, (list, tuple)):
            for item in source:
                text = str(item).strip()
                if text and text.lower() not in seen:
                    phrases.append(text)
                    seen.add(text.lower())
    return "; ".join(phrases)


def _appearance_state(*sources: Any) -> dict[str, Any]:
    """Pull appearance fields from the first mapping that carries them."""
    for source in sources:
        if isinstance(source, Mapping):
            if any(key in source for key in (
                "hair_texture", "hair_length", "hair_style", "hair_color",
                "facial_hair", "jewelry", "age",
            )):
                return dict(source)
    return {}


def _describe_appearance(state: Mapping[str, Any]) -> str:
    parts: list[str] = []
    if state.get("hair_texture") or state.get("hair_length") or state.get("hair_style"):
        hair_bits = []
        if state.get("hair_length"):
            hair_bits.append(str(state["hair_length"]))
        if state.get("hair_style"):
            hair_bits.append(str(state["hair_style"]))
        if state.get("hair_texture"):
            hair_bits.append(f"{state['hair_texture']} texture")
        if state.get("hair_color"):
            hair_bits.append(f"{state['hair_color']} colour")
        parts.append("hair: " + ", ".join(hair_bits))
    if state.get("facial_hair"):
        parts.append(f"facial hair: {state['facial_hair']}")
    jewelry = state.get("jewelry")
    if isinstance(jewelry, (list, tuple)):
        parts.append("jewelry: " + (", ".join(str(x) for x in jewelry) if jewelry else "none"))
    elif jewelry:
        parts.append(f"jewelry: {jewelry}")
    if state.get("age") is not None:
        parts.append(f"age: {state['age']}")
    return "; ".join(parts) if parts else "natural appearance consistent with the reference"


def _profile_text(profile: Any) -> str:
    if profile is None:
        return "none provided"
    if isinstance(profile, Mapping):
        bits = []
        for key, value in profile.items():
            if value is None or str(value).strip() == "":
                continue
            bits.append(f"{key}: {value}")
        return "; ".join(bits) if bits else "none provided"
    if isinstance(profile, (list, tuple)):
        bits = [str(item).strip() for item in profile if str(item).strip()]
        return "; ".join(bits) if bits else "none provided"
    text = str(profile).strip()
    return text if text else "none provided"


def _hair_state(value: Any) -> Any:
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, Mapping):
        if any(key in value for key in ("hair_texture", "hair_length", "hair_style", "hair_color")):
            return dict(value)
        nested = value.get("appearance") or value.get("hair")
        if isinstance(nested, Mapping):
            return _hair_state(nested)
    return None


def _describe_hair(value: Any) -> str:
    if isinstance(value, Mapping):
        labels = (
            ("hair_texture", "texture"),
            ("hair_length", "length"),
            ("hair_style", "style"),
            ("hair_color", "color"),
        )
        bits = [
            f"{label}: {value[key]}"
            for key, label in labels
            if value.get(key) not in (None, "")
        ]
        if not bits:
            raise ValueError("build_pass_prompt: hair pass from/to state is empty")
        return "; ".join(bits)
    text = str(value).strip()
    if not text:
        raise ValueError("build_pass_prompt: hair pass from/to state is empty")
    return text


def _hair_texture(from_hair: Any, to_hair: Any, *fallbacks: Any) -> str:
    from_tex = from_hair.get("hair_texture") if isinstance(from_hair, Mapping) else None
    to_tex = to_hair.get("hair_texture") if isinstance(to_hair, Mapping) else None
    if from_tex and to_tex and str(from_tex).strip().lower() != str(to_tex).strip().lower():
        raise ValueError(
            "build_pass_prompt: hair texture is invariant; from/to disagree "
            f"({from_tex!r} vs {to_tex!r})"
        )
    texture = _first(from_tex, to_tex)
    if not texture:
        for source in fallbacks:
            state = _appearance_state(source)
            texture = _first(state.get("hair_texture"))
            if texture:
                break
    return _require_text(texture, what="an invariant hair_texture", kind="hair")


def _items_from(value: Any, *, kind: str, side: str) -> list[str]:
    if value is None:
        raise ValueError(f"build_pass_prompt: {kind} pass needs explicit {side}")
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        return [text]
    if isinstance(value, (list, tuple)):
        out = []
        for item in value:
            text = str(item).strip()
            if text:
                out.append(text)
        return out
    raise ValueError(f"build_pass_prompt: {kind} pass {side} must be a list of items")


def _jewelry_from_sources(entry: Mapping[str, Any], key: str, chain: tuple[Any, ...], *,
                          kind: str) -> list[str]:
    if key in entry and entry[key] is not None:
        return _items_from(entry[key], kind=kind, side=key)
    for value in chain:
        if isinstance(value, (list, tuple)):
            return _items_from(list(value), kind=kind, side=key)
        if isinstance(value, Mapping) and "jewelry" in value and value["jewelry"] is not None:
            return _items_from(value["jewelry"], kind=kind, side=key)
    raise ValueError(f"build_pass_prompt: {kind} pass needs explicit {key}")


def _facial_from_sources(entry: Mapping[str, Any], key: str, chain: tuple[Any, ...]) -> str | None:
    value = entry.get(key)
    if value is not None:
        if isinstance(value, Mapping):
            value = value.get("facial_hair")
        if value is not None and str(value).strip():
            return str(value).strip()
    for source in chain:
        if isinstance(source, str) and source.strip():
            return source.strip()
        if isinstance(source, Mapping) and source.get("facial_hair") not in (None, ""):
            return str(source["facial_hair"]).strip()
    return None


def _hair_from_sources(entry: Mapping[str, Any], key: str, chain: tuple[Any, ...]) -> Any:
    value = _hair_state(entry.get(key))
    if value is not None:
        return value
    for source in chain:
        value = _hair_state(source)
        if value is not None:
            return value
    return None


# --- public build ---------------------------------------------------------------------------------
def build_pass_prompt(pass_entry: Any, *, context: Any = None, plan: Any = None,
                      before: Any = None, after: Any = None, config: Any = None,
                      **extra: Any) -> str:
    """Render the prompt for one seasonal pass.

    ``pass_entry`` may be:

    * a planner prompt spec dict or pass dict (``season_policy._prompt_spec`` /
      ``plan["prompts"]`` / ``plan["passes"]``), or
    * a pass kind string (``"base"``, ``"jersey"``, ``"hair"``,
      ``"facial_hair"``, ``"jewelry"``, ``"age_up"``), with the explicit values
      for its slots supplied by ``context``/``before``/``after`` and keyword
      arguments (e.g. ``team=...``, ``team_colors=...``, ``number=...``,
      ``tier=...``, ``target_age=...``, ``total_delta=...``, ``base_age=...``,
      ``sheet=...``, ``sheet_label=...``, ``profile=...``).

    Missing required from/to/age slots raise ``ValueError``; no unfilled
    ``{SLOT}`` ever reaches a backend.
    """
    entry: Mapping[str, Any] = pass_entry if isinstance(pass_entry, Mapping) else {}
    raw_kind = entry.get("kind") if isinstance(pass_entry, Mapping) else pass_entry
    kind = _resolve_kind(raw_kind)

    ctx = _mapping(context)
    plan_m = _mapping(plan)
    cfg = _mapping(config)
    before_state = _appearance_state(before)
    after_state = _appearance_state(after, plan_m.get("appearance_after"))
    before_m = _mapping(before)
    after_m = _mapping(after)
    plan_plan = _mapping(plan_m.get("plan"))
    plan_kind = _mapping(plan_plan.get(kind))

    # Resolve template name: explicit spec template, or derived for age_up.
    requested_template = _first(entry.get("template"), extra.get("template"))
    if requested_template is not None:
        template_name = _resolve_template(kind, requested_template)
    elif kind == "age_up":
        age_plan = _mapping(plan_plan.get("age_up"))
        canonical = (
            str(entry.get("rule") or "").upper() == "AGE_UP_CANONICAL_SHEET"
            or str(entry.get("action") or "").lower() == "canonical_sheet"
            or str(age_plan.get("action") or "").lower() == "canonical_sheet"
            or _first(entry.get("sheet"), extra.get("sheet"), age_plan.get("sheet")) is not None
        )
        template_name = "canonical_sheet_stage" if canonical else "03_age_face.txt"
    else:
        template_name = _resolve_template(kind, None)

    template = TEMPLATES[template_name]
    common: dict[str, Any] = {
        "NEGATIVE": _negative_text(entry, extra),
        "SUBJECT": _subject(ctx, plan_m),
    }

    if kind == "base":
        profile = _first(
            extra.get("profile"),
            entry.get("profile"),
            cfg.get("base_profile"),
            ctx.get("profile"),
        )
        appearance = _describe_appearance(
            _appearance_state(after, before, ctx, plan_m.get("appearance_before"))
        )
        common.update({
            "APPEARANCE": appearance,
            "PROFILE": _profile_text(profile),
        })
        return _render(template, common)

    if kind == "jersey":
        lock = _mapping(entry.get("lock_jersey"))
        plan_jersey = _mapping(plan_plan.get("jersey"))
        team = _first(
            entry.get("to_team"), entry.get("team"),
            extra.get("to_team"), extra.get("team"),
            lock.get("team"),
            after_state.get("team"), after_m.get("team"),
            ctx.get("team"),
            plan_jersey.get("to_team"),
            plan_jersey.get("team"),
        )
        to_team = _require_text(team, what="a target team", kind="jersey")
        number_raw = _first(
            entry.get("to_number"), entry.get("number"),
            extra.get("to_number"), extra.get("number"),
            lock.get("number"),
            ctx.get("jersey_number"),
            plan_jersey.get("number"),
        )
        number = _require_int(number_raw, what="a jersey number", kind="jersey", minimum=0)
        colors = _first(
            entry.get("team_colors"), entry.get("to_team_colors"), entry.get("colors"),
            extra.get("team_colors"), extra.get("to_team_colors"), extra.get("colors"),
            ctx.get("team_colors"), ctx.get("to_team_colors"), ctx.get("colors"),
            ctx.get("team_color"), plan_jersey.get("team_colors"),
        )
        if colors is None:
            # Never guess colors: use the donor plate reference's own colors.
            team_colors = (
                "the exact team colors shown on the donor jersey plate reference "
                "(never guessed, invented, or recolored)"
            )
        else:
            team_colors = _colors_text(colors)
        from_team = _first(
            entry.get("from_team"), extra.get("from_team"), plan_jersey.get("from_team"),
            ctx.get("base_team"), before_state.get("team"), before_m.get("team"),
        )
        from_number = _first(
            entry.get("from_number"), extra.get("from_number"),
            plan_jersey.get("from_number"), ctx.get("base_jersey_number"),
            before_state.get("jersey_number"), before_m.get("jersey_number"),
        )
        common.update({
            "FROM_TEAM": _require_text(from_team, what="an explicit from_team", kind="jersey")
            if from_team is not None else "unspecified",
            "FROM_NUMBER": str(from_number) if from_number is not None else "unspecified",
            "TO_TEAM": to_team,
            "TO_NUMBER": str(number),
            "NUMBER": str(number),
            "TEAM_COLORS": team_colors,
        })
        return _render(template, common)

    if kind == "hair":
        plan_hair = _mapping(plan_kind or plan_plan.get("hair"))
        from_hair = _hair_from_sources(
            entry, "from",
            (extra.get("from"), extra.get("from_hair"), before, before_m.get("appearance_before"),
             plan_hair.get("from"), plan_m.get("appearance_before")),
        )
        to_hair = _hair_from_sources(
            entry, "to",
            (extra.get("to"), extra.get("to_hair"), after, after_m.get("appearance_after"),
             plan_hair.get("to"), plan_m.get("appearance_after")),
        )
        if from_hair is None or to_hair is None:
            raise ValueError("build_pass_prompt: hair pass needs explicit from and to hair state")
        if str(entry.get("rule") or "").upper() == "PLAYER_OVERRIDE":
            # Explicit per-player style override may pin the hair texture too; it is not the
            # accidental random drift the texture-invariant guard protects against.
            raw_texture = (
                to_hair.get("hair_texture") if isinstance(to_hair, Mapping) else None
            ) or (after_state.get("hair_texture") if isinstance(after_state, Mapping) else None) \
                or (from_hair.get("hair_texture") if isinstance(from_hair, Mapping) else None)
            texture = _require_text(raw_texture, what="a hair_texture", kind="hair")
        else:
            texture = _hair_texture(from_hair, to_hair, after_state, before_state, ctx)
        common.update({
            "FROM_HAIR": _describe_hair(from_hair),
            "TO_HAIR": _describe_hair(to_hair),
            "HAIR_TEXTURE": texture,
        })
        return _render(template, common)

    if kind == "facial_hair":
        plan_facial = _mapping(plan_kind or plan_plan.get("facial_hair"))
        from_facial = _facial_from_sources(
            entry, "from",
            (extra.get("from"), extra.get("from_facial_hair"),
             before if isinstance(before, str) else before_m,
             plan_facial.get("from"), before_m.get("appearance_before"),
             plan_m.get("appearance_before")),
        )
        to_facial = _facial_from_sources(
            entry, "to",
            (extra.get("to"), extra.get("to_facial_hair"),
             after if isinstance(after, str) else after_m,
             plan_facial.get("to"), after_m.get("appearance_after"),
             plan_m.get("appearance_after")),
        )
        if from_facial is None or to_facial is None:
            raise ValueError(
                "build_pass_prompt: facial_hair pass needs explicit from and to states"
            )
        common.update({
            "FROM_FACIAL_HAIR": from_facial,
            "TO_FACIAL_HAIR": to_facial,
        })
        return _render(template, common)

    if kind == "jewelry":
        plan_jewelry = _mapping(plan_kind or plan_plan.get("jewelry"))
        from_items = _jewelry_from_sources(
            entry, "from",
            (extra.get("from"), before, before_m.get("appearance_before"),
             plan_jewelry.get("from"), plan_m.get("appearance_before")),
            kind="jewelry",
        )
        to_items = _jewelry_from_sources(
            entry, "to",
            (extra.get("to"), after, after_m.get("appearance_after"),
             plan_jewelry.get("to"), plan_m.get("appearance_after")),
            kind="jewelry",
        )
        tier_raw = _first(
            entry.get("tier"), extra.get("tier"), plan_jewelry.get("tier"),
        )
        if tier_raw is None:
            try:
                from headshots.portraits.season_policy import jewelry_tier_of_items
                tier = int(jewelry_tier_of_items(to_items))
            except Exception:
                tier = 0 if not to_items else 1
        else:
            tier = _require_int(tier_raw, what="a jewelry tier (0-3)", kind="jewelry", minimum=0)
        if tier not in JEWELRY_TIER_GUIDANCE:
            raise ValueError(
                f"build_pass_prompt: jewelry tier must be 0-3, got {tier}"
            )
        common.update({
            "TIER": str(tier),
            "TIER_GUIDANCE": JEWELRY_TIER_GUIDANCE[tier],
            "FROM_JEWELRY": ", ".join(from_items) if from_items else "none",
            "TO_JEWELRY": ", ".join(to_items) if to_items else "none",
        })
        return _render(template, common)

    # age_up
    age_plan = _mapping(plan_plan.get("age_up"))
    if template_name == "canonical_sheet_stage":
        sheet = _require_text(
            _first(entry.get("sheet"), extra.get("sheet"), age_plan.get("sheet")),
            what="an approved canonical sheet path",
            kind="age_up",
        )
        sheet_label = _first(
            entry.get("sheet_label"), extra.get("sheet_label"), age_plan.get("sheet_label"),
        )
        sheet_label_text = (
            _require_text(sheet_label, what="a sheet label", kind="age_up")
            if sheet_label is not None else "approved aged"
        )
        target_age = _first(
            entry.get("target_age"), extra.get("target_age"), age_plan.get("target_age"),
            after_m.get("age"), ctx.get("age"),
        )
        target_text = (
            str(_require_int(target_age, what="target_age", kind="age_up", minimum=1))
            if target_age is not None else "the approved aged age"
        )
        common.update({
            "SHEET": sheet,
            "SHEET_LABEL": sheet_label_text,
            "TARGET_AGE": target_text,
        })
        return _render(template, common)

    target_age_raw = _first(
        entry.get("target_age"), entry.get("to_age"), extra.get("target_age"),
        extra.get("to_age"), age_plan.get("target_age"),
        after_m.get("age"), ctx.get("age"),
    )
    base_age_raw = _first(
        entry.get("base_age"), extra.get("base_age"), age_plan.get("base_age"),
        before_m.get("base_age"), ctx.get("base_age"),
        _mapping(plan_m.get("appearance_before")).get("base_age"),
    )
    total_delta_raw = _first(
        entry.get("total_delta"), extra.get("total_delta"), age_plan.get("total_delta"),
    )

    target_age = (
        _require_int(target_age_raw, what="target_age", kind="age_up", minimum=1)
        if target_age_raw is not None else None
    )
    base_age = (
        _require_int(base_age_raw, what="base_age", kind="age_up", minimum=0)
        if base_age_raw is not None else None
    )
    total_delta = (
        _require_int(total_delta_raw, what="total_delta", kind="age_up", minimum=0)
        if total_delta_raw is not None else None
    )
    if target_age is None and base_age is not None and total_delta is not None:
        target_age = base_age + total_delta
    if base_age is None and target_age is not None and total_delta is not None:
        base_age = target_age - total_delta
        if base_age < 0:
            raise ValueError(
                "build_pass_prompt: age_up total_delta exceeds target_age; base_age would be negative"
            )
    if total_delta is None and target_age is not None and base_age is not None:
        total_delta = target_age - base_age
        if total_delta < 0:
            raise ValueError(
                "build_pass_prompt: age_up target_age is younger than base_age"
            )
    if target_age is None or base_age is None or total_delta is None:
        raise ValueError(
            "build_pass_prompt: age_up pass needs target_age, total_delta, and base_age "
            "(or any two of them)"
        )
    if target_age - base_age != total_delta:
        raise ValueError(
            "build_pass_prompt: age_up total_delta must equal target_age - base_age "
            f"({total_delta} != {target_age} - {base_age})"
        )
    common.update({
        "TARGET_AGE": str(target_age),
        "TOTAL_DELTA": str(total_delta),
        "BASE_AGE": str(base_age),
    })
    return _render(template, common)


# --- plan-level rendering -------------------------------------------------------------------------
def render_pass_prompts(plan: Any, *, context: Any = None, config: Any = None) -> list[dict[str, str]]:
    """Render every pass prompt of a player-season plan.

    Returns one dict per pass with ``kind``, ``template``, ``prompt`` and
    ``prompt_sha256``. Uses ``plan["prompts"]`` when present, otherwise
    ``plan["passes"]``; pass metadata is merged under the prompt spec so
    values split between the two (e.g. the canonical sheet path) resolve.
    """
    if not isinstance(plan, Mapping):
        raise ValueError("render_pass_prompts: plan must be a mapping")
    prompts = plan.get("prompts")
    passes = plan.get("passes")
    prompt_list = list(prompts) if isinstance(prompts, (list, tuple)) else []
    pass_list = list(passes) if isinstance(passes, (list, tuple)) else []
    if not prompt_list and not pass_list:
        return []
    entries: list[Any] = []
    if prompt_list:
        for index, prompt_entry in enumerate(prompt_list):
            if not isinstance(prompt_entry, Mapping):
                raise ValueError("render_pass_prompts: each prompt spec must be a mapping")
            merged: dict[str, Any] = {}
            if index < len(pass_list) and isinstance(pass_list[index], Mapping):
                merged.update(pass_list[index])
            merged.update(prompt_entry)
            entries.append(merged)
    else:
        entries = pass_list

    before = plan.get("appearance_before")
    after = plan.get("appearance_after")
    rendered: list[dict[str, str]] = []
    for entry in entries:
        if not isinstance(entry, Mapping):
            raise ValueError("render_pass_prompts: each pass entry must be a mapping")
        kind = _resolve_kind(entry.get("kind"))
        requested = entry.get("template")
        if requested is not None:
            template_name = _resolve_template(kind, requested)
        elif kind == "age_up":
            age_plan = _mapping(_mapping(plan.get("plan")).get("age_up"))
            canonical = (
                str(entry.get("rule") or "").upper() == "AGE_UP_CANONICAL_SHEET"
                or str(entry.get("action") or "").lower() == "canonical_sheet"
                or str(age_plan.get("action") or "").lower() == "canonical_sheet"
                or age_plan.get("sheet") is not None
            )
            template_name = "canonical_sheet_stage" if canonical else "03_age_face.txt"
        else:
            template_name = _resolve_template(kind, None)
        prompt = build_pass_prompt(
            entry, context=context, plan=plan, before=before, after=after, config=config,
        )
        rendered.append({
            "kind": kind,
            "template": template_name,
            "prompt": prompt,
            "prompt_sha256": prompt_sha256(prompt),
        })
    return rendered


__all__ = [
    "TEMPLATE_VERSION",
    "NEGATIVE_LIST",
    "SLOT_RE",
    "KINDS",
    "TEMPLATE_NAMES",
    "TEMPLATES",
    "BASE_TEMPLATE",
    "JERSEY_TEMPLATE",
    "HAIR_TEMPLATE",
    "FACIAL_HAIR_TEMPLATE",
    "JEWELRY_TEMPLATE",
    "AGE_UP_TEMPLATE",
    "CANONICAL_SHEET_TEMPLATE",
    "JEWELRY_TIER_GUIDANCE",
    "template_for",
    "prompt_sha256",
    "build_pass_prompt",
    "render_pass_prompts",
]
