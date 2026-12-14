"""The fixed photographic style of a Project Mu headshot.

A headshot prompt is two things glued together:

* **the subject** -- who is in the picture (``tools/likeness.py`` or
  ``headshots/headshot_appearance_generator.py`` draws it), and
* **the style** -- framing, crop, lighting, lens, backdrop and finish.

The style is a constant. Only the *garment* varies, so a likeness made for a
character and a player headshot differ by one sentence and nothing else. Keep
them in this one module so the two callers cannot drift apart.

Aspect ratio, orientation, quality and size are **not** in the text. They are
call settings (``CALL_SETTINGS``) recorded beside the prompt, never words the
model reads -- a prompt that says "landscape" while the API asks for 3:4 is a
contradiction, and the browser route has no field to put either into.
"""

from __future__ import annotations

from typing import Iterable, Mapping, Sequence

# ---------------------------------------------------------------------------
# Style blocks (verbatim from the original player prompt)
# ---------------------------------------------------------------------------

EXPRESSION = (
    "Natural skin texture with visible pores and realistic imperfections, not "
    "airbrushed and not beautified. Relaxed, confident expression with a slight "
    "closed-mouth smile, looking straight into the camera, head level, shoulders "
    "squared with a very slight turn."
)

#: How much of the person is in frame. The lighting, lens, backdrop and finish
#: are shared; only the crop, the pose and the lower garment change.
FRAMINGS: dict[str, str] = {
    "headshot": (
        "Framing: head-and-shoulders crop cut off just below the collar, head "
        "filling about 55-60% of the frame height, centered, with a small amount "
        "of headroom."
    ),
    # Head and neck only: no shoulders, no torso, so no garment is rendered and
    # nothing below the jaw can be read wrong or need a plate to cover it.
    "neck": (
        "Framing: head-and-neck crop cut off cleanly at the base of the neck, "
        "with the head filling about 70-75% of the frame height, centered, and a "
        "small amount of headroom. No shoulders, no chest, no arms are in frame."
    ),
    "three-quarter": (
        "Framing: three-quarter-length crop from the head to just below the hips, "
        "the figure filling about 80% of the frame height, centered, standing "
        "straight and facing the camera with the arms relaxed at the sides."
    ),
    "full-body": (
        "Framing: full-length crop from head to feet, the whole figure inside the "
        "frame with a little space above the head and below the shoes, centered, "
        "standing straight and facing the camera with the arms relaxed at the "
        "sides, feet together and weight even."
    ),
}
FRAMING = FRAMINGS["headshot"]
DEFAULT_FRAMING = "headshot"

#: The lower half, added for anything wider than a headshot so nobody turns up
#: in a t-shirt and nothing else.
LOWER_GARMENTS: dict[str, str] = {
    "tee": ("plain dark grey trousers and plain white low-top sneakers"),
    "tee-grey": ("plain dark grey trousers and plain white low-top sneakers"),
    "jersey": ("plain navy trousers and plain white low-top sneakers"),
}

#: The backdrop, kept apart from the crop so it can be swapped. A white shirt on
#: a white (or transparent) field has no silhouette for a cut-out to follow, so
#: the garment and the backdrop have to be chosen together.
BACKGROUNDS: dict[str, str] = {
    "white": (
        "The background is a perfectly seamless pure white (#FFFFFF) studio "
        "backdrop with no gradient, vignette, floor, or wall visible."
    ),
    "grey": (
        "The background is a flat, seamless medium grey (#B4B4B4) studio backdrop "
        "with no gradient, vignette, floor, or wall visible."
    ),
    "transparent": (
        "The background is fully transparent (alpha channel), with no backdrop, "
        "floor, or cast shadow behind the subject."
    ),
}
DEFAULT_BACKGROUND = "white"

LIGHTING = (
    "Lighting: soft two-light studio setup with a large softbox key light from "
    "camera-left at 45 degrees, a fill light from camera-right at about half "
    "power, and a subtle rim light for hair separation from the white background. "
    "Gentle shadow under the chin, no harsh highlights."
)

PHOTOGRAPHIC = (
    "Photographic style: shot on a full-frame camera with an 85mm lens at f/5.6, "
    "sharp focus on the eyes, neutral color grading, accurate skin tones, "
    "commercial sports-media quality."
)

EXCLUSIONS = (
    "Do not include any text, watermark, caption, name overlay, extra logos, "
    "scenery, or hands. It must look like a real photograph, not an "
    "illustration or 3D render."
)

#: A neck crop shows no garment at all, so it says so rather than describing one.
NECK_EXCLUSIONS = (
    "No clothing, collar, shoulders, chest or arms appear in the image."
)

#: Added for the wider crops: clothed, upright, catalogue framing.
POSE_EXCLUSIONS = (
    "Both people and clothing stay fully and modestly dressed: no nudity, no "
    "underwear, no swimwear, no tight or sheer clothing, no suggestive posing. "
    "A neutral, straight-on body shot in the style of a casting or agency "
    "photograph."
)

# ---------------------------------------------------------------------------
# Garments -- the one thing that changes between callers
# ---------------------------------------------------------------------------

GARMENTS: dict[str, str] = {
    # The player headshot: unchanged from headshots/make_headshot.py.
    "jersey": (
        "The subject wears the official {TEAM} home jersey in {PRIMARY} "
        "({PRIMARY_HEX}) with {SECONDARY} ({SECONDARY_HEX}) and white shoulder "
        "stripes and a ribbed v-neck collar, with realistic mesh texture and "
        "natural fabric folds. No helmet, hat, chains, or other accessories."
    ),
    # A likeness: the same picture with the uniform taken out of it, so a team
    # plate, a jersey swap or a story wardrobe can be added afterwards.
    "tee": (
        "The subject wears a plain white crew-neck t-shirt with a simple ribbed "
        "collar, natural cotton texture and a few soft fabric folds. No logos, "
        "graphics, numbers, lettering, helmet, hat, chains, jewelry, or other "
        "accessories."
    ),
    # A mid-toned tee keeps an edge against white and against alpha, for a tool
    # that will not render a white garment on a transparent field.
    "tee-grey": (
        "The subject wears a plain heather-grey crew-neck t-shirt with a simple "
        "ribbed collar, natural cotton texture and a few soft fabric folds. No "
        "logos, graphics, numbers, lettering, helmet, hat, chains, jewelry, or "
        "other accessories."
    ),
}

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
    garment_paragraph = "" if frame == "neck" else garment_text(garment, slots)
    if frame not in ("headshot", "neck"):
        lower = LOWER_GARMENTS.get(str(garment).lower())
        if lower:
            garment_paragraph += (" The subject also wears " + lower + ".")
    parts = [subject]
    if garment_paragraph:
        parts.append(garment_paragraph)
    parts += [FRAMINGS[frame], BACKGROUNDS[key], LIGHTING, PHOTOGRAPHIC,
              EXCLUSIONS]
    if frame not in ("headshot", "neck"):
        parts.append(POSE_EXCLUSIONS)
    if frame == "neck":
        parts.append(NECK_EXCLUSIONS)
    if references:
        parts.append("Reference images: " + " ".join(references))
    if survive:
        parts.append("Must survive every generation: " + "; ".join(survive) + ".")
    return "\n\n".join(parts)


def settings_line(settings: Mapping[str, str] | None = None) -> str:
    """``model=... quality=max size=auto complexity=high`` for the record."""
    merged = {**CALL_SETTINGS, **(settings or {})}
    return " ".join(f"{key}={value}" for key, value in merged.items())
