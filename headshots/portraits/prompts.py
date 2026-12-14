"""The portrait pass prompts, as data (DRAFT_CLASS_IMPORT_AND_PORTRAITS_PLAN.md §2.7, §2.8, U6).

Every pass `headshots.portraits.passes` runs takes its text from here, so a prompt is a template plus the
manifest's own values rather than one string buried in the runner. Three kinds:

* **base** — the white-tee look that already works on a generated face: transparent background, no jersey,
  a white t shirt, and nothing else changed. Its text is `docs/canonical_profiles/appearances/prompts/01_base.txt`
  verbatim, which is the string measured on the review sheets; it takes no slots.
* **age** — an edit that adds `DELTA_YEARS` of age to the face and leaves the rest of the image alone. The
  delta comes per pass from `passes.age_plan`, so `8` is two `4`-year edits, not one impossible one.
* **swap** — the jersey/tee swap, the cheap last pass. It uses the team's jersey and colours when the manifest
  (or the caller) knows them, and a plain white tee when it does not; the tee variant carries no team slots,
  so an unknown team never leaves a `{TEAM}` in a prompt.

`build_pass_prompt(kind, manifest, *, delta_years=None, team=None, colors=None)` picks the variant, fills its
slots from the manifest and the caller's values, and **raises** — it never returns a prompt with an unfilled
`{SLOT}`. `render` is the same fill on its own, for a caller that has its own template.

    from headshots.portraits import prompts
    prompts.build_pass_prompt("age", manifest, delta_years=2)
    prompts.build_pass_prompt("swap", manifest, team="LSU", colors=["#461D7C", "#FDD023"])

`PROMPT_VERSION` changes whenever a template's text does, and `prompt_digest` folds it into the
manifest's `prompt_sha256`, so a portrait names the prompt wording that produced it.
"""
from __future__ import annotations

import hashlib
import re

#: Bumped whenever a template's text changes. It is part of every `prompt_sha256`, so two portraits with the
#: same digest were made by the same wording (the run date, not the wording, is `manifest.updated_at`).
PROMPT_VERSION = "2026-12-14"

#: A `{SLOT}` in a template: the only thing `render` fills, and the only thing it will not leave behind.
SLOT_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")

# --- templates ------------------------------------------------------------------------------------
#: The white-tee base look, the text of `docs/canonical_profiles/appearances/prompts/01_base.txt` verbatim.
BASE_TEE_LOOK = (
    "remove the background, make the image transparent, and remove the jersey, put the subject in a white "
    "t shirt. change nothing else, preserve image quality and facial features"
)

#: One age edit: the delta is a whole number of years (§2.8), and identity, clothing and framing stay put.
AGE_TEMPLATE = (
    "make {SUBJECT} look {DELTA_YEARS} years older. add {DELTA_YEARS} years to the face with the natural signs "
    "of growing older — a slightly more mature face and hairline and faint natural lines — while keeping the "
    "same bone structure, hair colour and identity. change nothing else, keep the same expression, clothing, "
    "lighting and background, preserve image quality and facial features"
)

#: The swap when the team is known: the jersey is the last pass, over a rested, aged face.
SWAP_TEAM_TEMPLATE = (
    "dress {SUBJECT} in a {TEAM} football jersey in {COLORS}, with the collar, shoulder seams and fabric mesh "
    "of a real media-day jersey. change nothing else, keep the same face, hair, expression, lighting and "
    "background, preserve image quality and facial features"
)

#: The swap when no team is known: a plain white tee, the base look again, so no slot is left unfilled.
SWAP_TEE_TEMPLATE = (
    "put the subject in a plain white t shirt for a media-day portrait. change nothing else, keep the same "
    "face, hair, expression, lighting and background, preserve image quality and facial features"
)

#: The pass kinds, in the order `passes.run_passes` runs them.
KINDS = ("base", "age", "swap")

#: The template each kind uses when it has one variant.
TEMPLATES: dict[str, str] = {
    "base": BASE_TEE_LOOK,
    "age": AGE_TEMPLATE,
    "swap": SWAP_TEE_TEMPLATE,
}

#: The variant a kind takes when the caller knows more than the default (the swap's known team).
VARIANTS: dict[str, dict[str, str]] = {
    "swap": {"team": SWAP_TEAM_TEMPLATE},
}

#: Spelling variants a later unit or a CLI may hand in; they all mean the swap.
KIND_ALIASES = {"tee": "swap", "jersey": "swap", "white-tee": "swap", "white_tee": "swap"}

#: The key of a subject this unknown, rather than an empty slot.
UNKNOWN_SUBJECT = "the player"


# --- filling --------------------------------------------------------------------------------------
def render(template: str, values: dict) -> str:
    """Fill every `{SLOT}` of `template` from `values`, refusing to leave one unfilled.

    A slot that is missing, `None` or blank raises `ValueError` naming it; so does a slot-looking token that
    survives the fill (a value that itself contains one). There is no silent empty string: an unfilled slot in
    a prompt is a bug in the caller, and the browser route would faithfully act on it.
    """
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


def prompt_digest(prompts) -> str:
    """The sha256 of a run's prompts, under `PROMPT_VERSION`: the manifest's `prompt_sha256`.

    It is over the prompt texts and their order only, so the same plan and the same wording give the same
    digest on any machine, and a changed template or delta changes it.
    """
    digest = hashlib.sha256()
    digest.update(PROMPT_VERSION.encode("utf-8"))
    for prompt in prompts:
        digest.update(b"\n--\n")
        digest.update(str(prompt).encode("utf-8"))
    return digest.hexdigest()


# --- the manifest's own values --------------------------------------------------------------------
def _field(manifest, *names: str):
    """The first non-empty value among `names` in a manifest mapping."""
    for name in names:
        value = manifest.get(name) if hasattr(manifest, "get") else None
        if value not in (None, ""):
            return value
    return None


def subject_of(manifest) -> str:
    """How a prompt names the person: `John Smith (QB)`, then the name alone, then `the player`."""
    name = _field(manifest, "name", "player_name", "full_name")
    position = _field(manifest, "position", "pos")
    if name and position:
        return f"{name} ({position})"
    if name:
        return str(name)
    return UNKNOWN_SUBJECT


def colors_text(colors) -> str:
    """A team's colours as one phrase: a string as given, a list joined with `and`, a mapping by key.

    A mapping prefers `primary`/`secondary` in that order and then its other values, so a manifest's colour
    dict renders the same way whatever its extra keys are. Empty colours raise, never render blank.
    """
    if colors is None:
        raise ValueError("colors_text: the swap needs colours, and none were given")
    if isinstance(colors, str):
        text = colors.strip()
    elif isinstance(colors, dict):
        order = ["primary", "secondary"]
        values = [colors[key] for key in order if colors.get(key) not in (None, "")]
        values += [value for key, value in colors.items() if key not in order and value not in (None, "")]
        text = " and ".join(str(value).strip() for value in values if str(value).strip())
    elif isinstance(colors, (list, tuple, set)):
        text = " and ".join(str(value).strip() for value in colors if str(value).strip())
    else:
        text = str(colors).strip()
    if not text:
        raise ValueError("colors_text: the swap needs colours, and the value given was empty")
    return text


def _kind(kind) -> str:
    """A pass kind with its aliases resolved, refusing one this module has no template for."""
    text = str(kind or "").strip().lower()
    text = KIND_ALIASES.get(text, text)
    if text not in KINDS:
        raise ValueError(f"build_pass_prompt: unknown pass kind {kind!r}; the kinds are {KINDS}")
    return text


# --- the public entry point -----------------------------------------------------------------------
def build_pass_prompt(kind: str, manifest: dict, *, delta_years=None, team=None, colors=None) -> str:
    """The prompt for one pass, filled from the manifest (and the caller's overrides).

    `manifest` is a portrait manifest (§2.6): `name`/`position` name the subject, and `team`/`team_colors`
    (when a later unit has filled them) pick the jersey swap. `team` and `colors` are the caller's overrides.
    The age pass needs a positive `delta_years`; the swap needs either both a team and its colours or
    neither. Any slot that would be left unfilled raises `ValueError` instead of reaching the backend.
    """
    pass_kind = _kind(kind)
    values = {"SUBJECT": subject_of(manifest)}

    if pass_kind == "base":
        return render(TEMPLATES["base"], values)

    if pass_kind == "age":
        if delta_years is None:
            raise ValueError("build_pass_prompt: an age pass needs delta_years")
        years = _years(delta_years)
        values["DELTA_YEARS"] = years
        return render(TEMPLATES["age"], values)

    # The swap: the jersey variant when the team is known, the tee variant otherwise. Half a team (a name
    # with no colours, or colours with no name) is refused rather than guessed at.
    team_text = str(team).strip() if team not in (None, "") else ""
    colors_given = colors is not None and str(colors).strip() not in ("", "{}", "[]")
    if team_text and not colors_given:
        raise ValueError("build_pass_prompt: the jersey swap needs colours, and none were given")
    if colors_given and not team_text:
        raise ValueError("build_pass_prompt: the jersey swap needs a team, and none was given")
    if not team_text:
        return render(TEMPLATES["swap"], values)
    values["TEAM"] = team_text
    values["COLORS"] = colors_text(colors)
    return render(VARIANTS["swap"]["team"], values)


def _years(delta_years) -> int:
    """A pass's delta as a positive whole number of years."""
    try:
        years = int(delta_years)
    except (TypeError, ValueError):
        raise ValueError(f"build_pass_prompt: delta_years {delta_years!r} is not a number") from None
    if years < 1:
        raise ValueError(f"build_pass_prompt: an age pass needs at least one year, not {years}")
    return years


def manifest_team(manifest):
    """The team a manifest names, if a collector or an operator has filled it in."""
    return _field(manifest, "team", "team_name", "team_abbr")


def manifest_colors(manifest):
    """The colours a manifest names, if they were filled in with the team."""
    return _field(manifest, "team_colors", "colors")


__all__ = [
    "PROMPT_VERSION",
    "SLOT_RE",
    "BASE_TEE_LOOK",
    "AGE_TEMPLATE",
    "SWAP_TEAM_TEMPLATE",
    "SWAP_TEE_TEMPLATE",
    "KINDS",
    "TEMPLATES",
    "VARIANTS",
    "KIND_ALIASES",
    "UNKNOWN_SUBJECT",
    "render",
    "prompt_digest",
    "subject_of",
    "colors_text",
    "build_pass_prompt",
    "manifest_team",
    "manifest_colors",
]
