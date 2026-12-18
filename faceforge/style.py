"""The fixed photographic style of a FaceForge headshot.

A headshot prompt is two things glued together:

* **the subject** -- who is in the picture (``faceforge/compiler.py`` draws it), and
* **the style** -- framing, crop, lighting, lens, backdrop and finish.

The style is a constant. Only the *garment* varies, so a likeness made for a
character and a player headshot differ by one sentence and nothing else. Keep
them in this one module so the two callers cannot drift apart. The prompt-facing
strings live in ``faceforge/fragments.json`` (hard rule 1 of
``docs/in_progress/FORGEFORGE_SWAPFORGE_SPLIT_PLAN.md``).

Aspect ratio, orientation, quality and size are **not** in the text. They are
call settings (``CALL_SETTINGS``) recorded beside the prompt, never words the
model reads -- a prompt that says "landscape" while the API asks for 3:4 is a
contradiction, and the browser route has no field to put either into.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable, Mapping, Sequence

_FRAGMENTS_PATH = Path(__file__).with_name("fragments.json")
_STYLE = json.loads(_FRAGMENTS_PATH.read_text(encoding="utf-8"))["style"]

# ---------------------------------------------------------------------------
# Style blocks (verbatim from the original player prompt)
# ---------------------------------------------------------------------------

EXPRESSION = _STYLE["EXPRESSION"]

#: How much of the person is in frame: a head with shoulders, or a head and neck
#: with no garment at all. A body -- three-quarter or full -- belongs to the
#: character-profile pipeline (appearances/prompts/04_physique.txt), not here.
FRAMINGS: dict[str, str] = dict(_STYLE["FRAMINGS"])
FRAMING = FRAMINGS["headshot"]
DEFAULT_FRAMING = "headshot"


#: The backdrop, kept apart from the crop so it can be swapped. A white shirt on
#: a white (or transparent) field has no silhouette for a cut-out to follow, so
#: the garment and the backdrop have to be chosen together.
BACKGROUNDS: dict[str, str] = dict(_STYLE["BACKGROUNDS"])
DEFAULT_BACKGROUND = "transparent"

LIGHTING = _STYLE["LIGHTING"]

PHOTOGRAPHIC = _STYLE["PHOTOGRAPHIC"]

EXCLUSIONS = _STYLE["EXCLUSIONS"]

#: The last line of every prompt, on purpose: the models answer it.
REALISM = _STYLE["REALISM"]

#: A neck crop shows no garment at all, so it says so rather than describing one.
NECK_EXCLUSIONS = _STYLE["NECK_EXCLUSIONS"]

COLLARBONE_EXCLUSIONS = _STYLE["COLLARBONE_EXCLUSIONS"]


# ---------------------------------------------------------------------------
# Garments -- the one thing that changes between callers
# ---------------------------------------------------------------------------

GARMENTS: dict[str, str] = dict(_STYLE["GARMENTS"])

DEFAULT_GARMENT = "tee"

#: Settings recorded beside a prompt. They belong to the call, not the words.
CALL_SETTINGS: dict[str, str] = {
    "model": "gpt-image-2.5-sunburst",
    "quality": "max",
    "size": "auto",
    "complexity": "high",
}


# ---------------------------------------------------------------------------
# Assembly
# ---------------------------------------------------------------------------

def garment_text(garment: str = DEFAULT_GARMENT,
                 slots: Mapping[str, str] | None = None) -> str:
    """The garment paragraph, with team/colour slots filled when it needs them."""
    key = str(garment or DEFAULT_GARMENT).strip().lower()
    if key not in GARMENTS:
        raise ValueError(f"unknown garment {garment!r}; use one of {sorted(GARMENTS)}")
    text = GARMENTS[key]
    for name, value in (slots or {}).items():
        text = text.replace("{" + name + "}", str(value))
    missing = [part for part in _slots_in(text)]
    if missing:
        raise ValueError(
            f"garment {key!r} needs {', '.join(sorted(missing))} in slots")
    return text


def _slots_in(text: str) -> Iterable[str]:
    start = 0
    while True:
        left = text.find("{", start)
        if left < 0:
            return
        right = text.find("}", left)
        if right < 0:
            return
        yield text[left + 1:right]
        start = right + 1


def build_prompt(
    subject: str,
    garment: str = DEFAULT_GARMENT,
    slots: Mapping[str, str] | None = None,
    references: Sequence[str] = (),
    survive: Sequence[str] = (),
    background: str = DEFAULT_BACKGROUND,
    framing: str = DEFAULT_FRAMING,
    expression: str | None = None,
) -> str:
    """Glue a rendered subject onto the fixed style.

    ``subject`` is one short paragraph: who the person is, their age cue, skin,
    hair, facial hair and build. ``references`` are labelled sentences about
    attached images ("image 1 is the subject's mother"); ``survive`` is the list
    of features that must not change between generations.
    """
    subject = " ".join(str(subject).split())
    if not subject:
        raise ValueError("subject must not be empty")

    key = str(background or DEFAULT_BACKGROUND).strip().lower()
    if key not in BACKGROUNDS:
        raise ValueError(f"unknown background {background!r}; use one of "
                         f"{sorted(BACKGROUNDS)}")
    frame = str(framing or DEFAULT_FRAMING).strip().lower()
    if frame not in FRAMINGS:
        raise ValueError(f"unknown framing {framing!r}; use one of "
                         f"{sorted(FRAMINGS)}")
    parts = [subject]
    if frame not in ("neck", "collarbone"):
        parts.append(garment_text(garment, slots))
    parts += [FRAMINGS[frame], BACKGROUNDS[key], LIGHTING, PHOTOGRAPHIC,
              EXCLUSIONS]
    if expression:
        parts.insert(0, f"Expression: {expression}, looking straight into the camera, head "
                        "level, shoulders squared with a very slight turn.")
    if frame == "neck":
        parts.append(NECK_EXCLUSIONS)
    elif frame == "collarbone":
        parts.append(COLLARBONE_EXCLUSIONS)
    if references:
        parts.append("Reference images: " + " ".join(references))
    if survive:
        parts.append("Must survive every generation: " + "; ".join(survive) + ".")
    parts.append(REALISM)
    return "\n\n".join(parts)


def settings_line(settings: Mapping[str, str] | None = None) -> str:
    """``model=... quality=max size=auto complexity=high`` for the record."""
    merged = {**CALL_SETTINGS, **(settings or {})}
    return " ".join(f"{key}={value}" for key, value in merged.items())
