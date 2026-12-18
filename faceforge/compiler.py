"""FaceForge likeness compiler -- draw a person, print a paste-ready headshot prompt.

The player headshot generator answers "what does this player look like?" from
weighted tables, seeded on the name so the same player is always the same
person. This is the same idea for anyone who is not a player: a character, a
parent, a partner, a side character whose face nobody has described yet.

It draws only what a head-and-shoulders studio photograph can show -- skin,
hair, face, eyes, build, age -- and prints:

* a **likeness block** in the shape of ``docs/canonical_profiles/cast/TEMPLATE.md``
  (visual fields, anchors, generation prompt, negative list, references,
  settings), and
* the **prompt** itself, built on the fixed style in ``faceforge/style.py``,
  so the picture is framed, lit and cropped exactly like a player headshot and
  differs only by the garment.

Wardrobe, props and accessories are deliberately **not** drawn and never enter
the prompt: a studio headshot is a face, and a block that carries a lanyard and
a signet ring will fight its own negative list.

The prompt-facing string and weight tables live in ``faceforge/fragments.json``
(and ``faceforge/beauty.py`` for the baddie types), so builders edit code and
data owners edit strings.

Usage:
    python3 -m faceforge.cli draft --slug sadie --persona woman --age 24
    python3 -m faceforge.cli prompt --slug crawford --persona man --age 27 \
        --ref "mother=photo.png" --ref-labels "image 1 is the subject's mother"
    python3 -m faceforge.cli draft --slug tonya --age 43 --variants 3
    python3 -m faceforge.cli draft --slug tonya --age 43 --attr 8 --race black-american
    python3 -m faceforge.cli draft --slug x --persona woman --age 31 --body-fat 34 --height "5'6"
    python3 -m faceforge.cli draft --slug june --age 9 --race black-american,white-american
    python3 -m faceforge.cli dist --n 400 --persona woman --age 30
    python3 -m faceforge.cli draft --slug tonya --reroll jaw=2       # one feature
    python3 -m faceforge.cli draft --slug tonya --reroll hair=2      # hair only
    python3 -m faceforge.cli draft --slug tonya --pin hair_length=long --pin hair_color=auburn
    python3 -m faceforge.cli draft --slug tonya --reroll hair,face=2 --keep eyes
    python3 -m faceforge.cli draft --slug tonya --reroll all=2       # a new person
    python3 -m faceforge.cli suggest --field jaw --race east-asian
    python3 -m faceforge.cli prompt --slug crawford --weights my-tables.json
    python3 -m faceforge.cli check --file block.md

Determinism: seeded on the slug, one stream per axis, so ``--hair-version 2``
re-rolls the hair and nothing else, exactly like the player generator.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from faceforge import style, beauty as beauty_types
from faceforge.hair import BALD_STYLES, styles_for

# ---------------------------------------------------------------------------
# Tables, loaded verbatim from faceforge/fragments.json (hard rule 1).
# ---------------------------------------------------------------------------

_TABLES = json.loads(Path(__file__).with_name("fragments.json").read_text(
    encoding="utf-8"))["compiler"]


def _pair_table(items):
    return [(value, weight) for value, weight in items]


def _tuple_table(items):
    return tuple(items)


TONES = _TABLES["TONES"]
TONE_W = _TABLES["TONE_W"]

#: Race -> the skin-tone mix to sample from, in TONES order.
RACE_TONES = _TABLES["RACE_TONES"]
RACE_TEXTURES = _TABLES["RACE_TEXTURES"]
RACE_LABELS = _TABLES["RACE_LABELS"]
UNDERTONES = _pair_table(_TABLES["UNDERTONES"])
HAIR_TEXTURES = _TABLES["HAIR_TEXTURES"]
TEXTURE_W = _TABLES["TEXTURE_W"]
HAIR_LENGTHS = _tuple_table(_TABLES["HAIR_LENGTHS"])
HAIR_LENGTH_W: Dict[str, Dict[str, int]] = _TABLES["HAIR_LENGTH_W"]
HAIR_LENGTH_HINTS = tuple(
    (hint, length) for hint, length in _TABLES["HAIR_LENGTH_HINTS"])


def style_length(style: str) -> str:
    """Which length bucket a style name belongs to (heuristic, pins win)."""
    text = str(style).lower()
    for hint, length in HAIR_LENGTH_HINTS:
        if hint in text:
            return length
    return "short"


HAIR_COLORS = _TABLES["HAIR_COLORS"]
COLOR_W = _TABLES["COLOR_W"]
DYE_CHANCE = _TABLES["DYE_CHANCE"]
DYE_COLORS_LIGHT = _TABLES["DYE_COLORS_LIGHT"]
DYE_COLORS_DEEP = _TABLES["DYE_COLORS_DEEP"]
RACE_COLORS = _TABLES["RACE_COLORS"]
RACE_DYE = {key: (float(chance), palette)
            for key, (chance, palette) in _TABLES["RACE_DYE"].items()}
FACIAL_MAN = _pair_table(_TABLES["FACIAL_MAN"])
FACE_SHAPES = _pair_table(_TABLES["FACE_SHAPES"])
JAW = _pair_table(_TABLES["JAW"])
NOSE = _pair_table(_TABLES["NOSE"])
MOUTH = _pair_table(_TABLES["MOUTH"])
BROWS = _pair_table(_TABLES["BROWS"])
EYE_SHAPES = _pair_table(_TABLES["EYE_SHAPES"])
RACE_EYES = _TABLES["RACE_EYES"]
RACE_NOSES = _TABLES["RACE_NOSES"]
RACE_MOUTH = _TABLES["RACE_MOUTH"]
EYE_COLOR_W = _TABLES["EYE_COLOR_W"]
EYE_COLORS = _TABLES["EYE_COLORS"]
CHEEKBONES = _pair_table(_TABLES["CHEEKBONES"])
SKIN = _pair_table(_TABLES["SKIN"])
MARKS = _pair_table(_TABLES["MARKS"])
MARK_CHANCE = _TABLES["MARK_CHANCE"]
BUILDS: Dict[str, str] = _TABLES["BUILDS"]
BUILD_PHRASES_WOMAN = _TABLES["BUILD_PHRASES_WOMAN"]
BUILD_WEIGHTS: Dict[str, Dict[str, int]] = _TABLES["BUILD_WEIGHTS"]
BODY_FAT_BANDS: Dict[str, Tuple[float, ...]] = {
    key: tuple(row) for key, row in _TABLES["BODY_FAT_BANDS"].items()
}
BUILD_ORDER = tuple(_TABLES["BUILD_ORDER"])
BODY_FAT_MEAN = _TABLES["BODY_FAT_MEAN"]
BODY_FAT_SD = _TABLES["BODY_FAT_SD"]
LEAN_MASS_INDEX = _TABLES["LEAN_MASS_INDEX"]
CHEEK_BANDS = tuple(_TABLES["CHEEK_BANDS"])
FACE_SHAPE_BY_BF = {
    key: tuple(row) for key, row in _TABLES["FACE_SHAPE_BY_BF"].items()
}
AGE_BANDS: List[Tuple[int, str]] = [
    (int(ceiling), cue) for ceiling, cue in _TABLES["AGE_BANDS"]
]
ATTR_MEAN, ATTR_SD = float(_TABLES["ATTR_MEAN"]), float(_TABLES["ATTR_SD"])
ATTR_ANCHORS = {
    key: tuple(row) for key, row in _TABLES["ATTR_ANCHORS"].items()
}
SYMMETRY = tuple(_TABLES["SYMMETRY"])
PRONOUNS = {key: tuple(row) for key, row in _TABLES["PRONOUNS"].items()}
NEGATIVE = _TABLES["NEGATIVE"]
NEGATIVE_TEE_EXTRA = _TABLES["NEGATIVE_TEE_EXTRA"]
ATTR_WORDS = _TABLES["ATTR_WORDS"]
ATTR_BANDS = tuple(_TABLES["ATTR_BANDS"])

#: Fields a caller may pin; everything else is drawn.
PIN_KEYS = {
    "tone", "hair", "texture", "hair_length", "hair_style", "hair_color",
    "facial", "build", "face_shape", "jaw", "nose", "mouth", "brows",
    "eye_shape", "eye_color", "cheekbones", "skin", "mark", "age_cue",
    "attractiveness", "body_fat", "beauty",
}

#: Every feature that draws from its own stream, so it can be re-rolled alone.
FACE_FIELDS = ("face_shape", "jaw", "nose", "mouth", "brows", "eye_shape",
               "eye_color", "cheekbones", "skin", "mark", "attractiveness")

#: Features `--only` may restrict to a subset of values.
POOL_FIELDS = {
    "tone", "undertone", "texture", "hair_length", "hair_style", "hair_color",
    "facial", "build", "face_shape", "jaw", "nose", "mouth", "brows",
    "eye_shape", "eye_color", "cheekbones", "skin", "mark",
}

#: Pin aliases, so `--pin attr=8` and `--pin attractiveness=8` are the same key.
PIN_ALIASES = {
    "attr": "attractiveness",
    "score": "attractiveness",
    "attr_score": "attractiveness",
}

#: Tables `--weights` may override: name -> the module attribute holding its pairs.
WEIGHT_TABLES = {
    "undertone": "UNDERTONES",
    "face_shape": "FACE_SHAPES",
    "jaw": "JAW",
    "nose": "NOSE",
    "mouth": "MOUTH",
    "brows": "BROWS",
    "eye_shape": "EYE_SHAPES",
    "cheekbones": "CHEEKBONES",
    "skin": "SKIN",
    "marks": "MARKS",
    "facial": "FACIAL_MAN",
}

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def make_rng(slug: str, stream: str, version: int = 1) -> random.Random:
    """Deterministic RNG per axis, so re-rolling one never moves the others."""
    key = f"{slug}|{stream}|{version}"
    return random.Random(int(hashlib.sha256(key.encode()).hexdigest(), 16))


def parse_height(value) -> int:
    """Feet-and-inches or total inches/cm.

    Accepts ``6'1``, ``6'1"``, ``6-1``, ``6 1``, ``6ft1``, ``73``, ``73in`` and
    ``188cm``. Quote the argument in a shell: ``--height "6'1"``.
    """
    text = str(value).strip().lower().replace("\u2019", "'").replace('"', "")
    text = text.replace("feet", "'").replace("foot", "'").replace("ft", "'")
    if text.endswith("cm"):
        return int(round(float(text[:-2].strip()) / 2.54))
    if text.endswith("in"):
        return int(round(float(text[:-2].strip())))
    match = re.match(r"(\d+)\s*'\s*(\d+)", text) or re.match(r"(\d+)[\s-]+(\d+)", text)
    if match:
        return int(match[1]) * 12 + int(match[2])
    return int(float(text))


def age_cue(age: int) -> str:
    for ceiling, cue in AGE_BANDS:
        if age <= ceiling:
            return cue
    return AGE_BANDS[-1][1]


def _weighted(pairs: Sequence[Tuple[str, int]]) -> Tuple[List[str], List[int]]:
    return [p[0] for p in pairs], [p[1] for p in pairs]


def body_fat_band(body_fat: float, persona: str = "man") -> int:
    """Bucket a body-fat percentage (0 thin ... 7 obese) for a frame."""
    for index, edge in enumerate(BODY_FAT_BANDS.get(persona, BODY_FAT_BANDS["man"])):
        if body_fat < edge:
            return index
    return len(BODY_FAT_BANDS.get(persona, BODY_FAT_BANDS["man"]))


def build_from_body_fat(body_fat: float, persona: str = "man") -> str:
    """The build bucket a body fat lands in."""
    return BUILD_ORDER[body_fat_band(body_fat, persona)]


def body_fat_for_build(build_key: str, persona: str = "man") -> float:
    """A representative body fat for a build, so the face can follow it."""
    bands = BODY_FAT_BANDS.get(persona, BODY_FAT_BANDS["man"])
    if build_key in BUILD_ORDER:
        index = BUILD_ORDER.index(build_key)
        low = 3.0 if index == 0 else bands[index - 1]
        high = bands[index] if index < len(bands) else bands[-1] + 8
        return round((low + high) / 2, 1)
    return BODY_FAT_MEAN.get(persona, 20.0)


def body_fat_from_measurements(height_in: int, weight_lb: float, age: int,
                               persona: str = "man") -> float:
    """Deurenberg: BF% = 1.20*BMI + 0.23*age - 10.8*male - 5.4."""
    bmi = 703 * weight_lb / (height_in ** 2)
    male = 1.0 if persona == "man" else 0.0
    return max(3.0, round(1.20 * bmi + 0.23 * int(age) - 10.8 * male - 5.4, 1))


def weight_from_body_fat(height_in: int, body_fat: float,
                         persona: str = "man") -> float:
    """Pounds implied by a body fat at a height (lean mass index)."""
    lean_kg = LEAN_MASS_INDEX.get(persona, 21.5) * (height_in * 0.0254) ** 2
    return round(lean_kg / (1 - body_fat / 100) * 2.20462, 1)


def build_from_measurements(height_in: int, weight_lb: float,
                            persona: str = "man", age: int = 30) -> str:
    """Back-compat: measurements -> body fat -> build."""
    return build_from_body_fat(
        body_fat_from_measurements(height_in, weight_lb, age, persona), persona)


def _weights_for(spec, values: Sequence[str]) -> List[float]:
    """A parallel weight list from ``[w, w, ...]`` or ``{"value": w, ...}``."""
    if isinstance(spec, dict):
        weights = [float(spec.get(value, 0)) for value in values]
    else:
        weights = [float(w) for w in spec]
    if len(weights) != len(values):
        raise ValueError(f"expected {len(values)} weights, got {len(weights)}")
    if sum(weights) <= 0:
        raise ValueError("weights must sum to more than zero")
    return weights


def race_pool(race: str) -> List[Tuple[str, float]]:
    """``"black-american|white-american:2|black-american,white-american@3"``.

    A pipe chooses one entry per draw; an entry is a race key or a comma blend
    (a mixed-race person). Weight an entry with ``:N``; for a blend, a trailing
    ``:N`` after the last key weights the whole blend when no per-key weights
    are given (``black-american,white-american:15``), and ``@N`` always does.
    """
    spec = str(race).strip().lower()
    parts: List[Tuple[str, float]] = []
    for chunk in spec.split("|"):
        chunk = chunk.strip()
        if not chunk:
            continue
        weight = 1.0
        if "@" in chunk:
            chunk, _, raw = chunk.rpartition("@")
            chunk = chunk.strip()
        elif ":" in chunk:
            head, _, tail = chunk.rpartition(":")
            if "," not in chunk:
                chunk, raw = head.strip(), tail
            elif chunk.count(":") == 1:
                # a blend with no per-key weights: `black-american,white-american:15`
                # weights the whole blend 15 in the pool, not the last key
                chunk, raw = head.strip(), tail
            else:
                raw = ""
        else:
            raw = ""
        if raw:
            try:
                weight = float(raw)
            except ValueError as exc:
                raise ValueError(f"bad race weight in {chunk!r}") from exc
            if weight <= 0:
                raise ValueError(f"race weight must be positive, got {chunk!r}")
        race_parts(chunk)  # validates the key(s) and any per-key weights
        parts.append((chunk, weight))
    if not parts:
        raise ValueError("race must name at least one key")
    return parts


def race_parts(race: str) -> List[Tuple[str, float]]:
    """``"black-american:3,white-american:1"`` -> [("black-american", 3.0), ...].

    A bare comma list is an even blend (every part weight 1).
    """
    parts: List[Tuple[str, float]] = []
    for chunk in str(race).split(","):
        chunk = chunk.strip().lower()
        if not chunk:
            continue
        key, _, weight = chunk.partition(":")
        key = key.strip()
        try:
            part_weight = float(weight) if weight else 1.0
        except ValueError as exc:
            raise ValueError(f"bad race weight in {chunk!r}") from exc
        if part_weight <= 0:
            raise ValueError(f"race weight must be positive, got {chunk!r}")
        if key not in RACE_TONES:
            raise ValueError(
                f"unknown race {key!r}; use one of {sorted(RACE_TONES)}")
        parts.append((key, part_weight))
    if not parts:
        raise ValueError("race must name at least one key")
    return parts


def _blend(parts: Sequence[Tuple[str, float]],
           table: Mapping[str, Sequence[float]]) -> List[float]:
    total = sum(weight for _, weight in parts)
    width = len(table[parts[0][0]])
    return [sum(table[key][index] * weight for key, weight in parts) / total
            for index in range(width)]


def race_weights(race: str) -> List[float]:
    """Skin-tone weights for a race key or a weighted blend of several."""
    return _blend(race_parts(race), RACE_TONES)


def race_textures(race: str) -> List[float]:
    """Hair-texture weights, blended the same way as the tone mix."""
    return _blend(race_parts(race), RACE_TEXTURES)


def race_colors(race: str) -> List[float]:
    """Natural hair-colour weights (HAIR_COLORS order)."""
    return _blend(race_parts(race), RACE_COLORS)


def main_race(race: str) -> str:
    """The heaviest part of a race spec -- used for single-choice settings."""
    return max(race_parts(race), key=lambda part: part[1])[0]


def race_field(race: str, general: Sequence[Tuple[str, int]],
               overrides: Mapping[str, Mapping[str, float]],
               ) -> Tuple[List[str], List[float]]:
    """Blend per-race sparse overrides with a general ``(value, weight)`` table."""
    parts = race_parts(race)
    values = [value for value, _ in general]
    for key, _ in parts:
        for value in overrides.get(key, {}):
            if value not in values:
                values.append(value)
    general_map = dict(general)
    weights: List[float] = []
    for value in values:
        weight = 0.0
        for key, part_weight in parts:
            table = overrides.get(key)
            if table is None:
                weight += part_weight * general_map.get(value, 0)
            else:
                weight += part_weight * table.get(value, general_map.get(value, 0))
        weights.append(weight)
    return values, weights


def race_label(race: Optional[str]) -> str:
    """``"black-american,white-american"`` -> ``"Black American and white American"``."""
    if not race:
        return ""
    names = [RACE_LABELS.get(key, key.replace("-", " "))
             for key, _ in race_parts(race)]
    if len(names) == 1:
        return names[0]
    return ", ".join(names[:-1]) + " and " + names[-1]


def _score_value(value) -> float:
    """A pin of ``8``, ``8.5`` or a band word (``plain``…``model``)."""
    text = str(value).strip().lower()
    if text in ATTR_WORDS:
        return ATTR_WORDS[text]
    try:
        return float(text)
    except ValueError as exc:
        raise ValueError(
            f"attractiveness must be 1-10 or one of {sorted(ATTR_WORDS)}, "
            f"got {value!r}") from exc


def _pairs_from(spec, current: Sequence[Tuple[str, int]]) -> List[Tuple[str, int]]:
    """Reorder/weight a ``(value, weight)`` table, keeping the existing order."""
    known = [value for value, _ in current]
    if isinstance(spec, dict):
        pairs = [(value, spec[value]) for value in known if value in spec]
        pairs += [(value, weight) for value, weight in spec.items()
                  if value not in known]
        pairs = [(value, float(weight)) for value, weight in pairs
                 if float(weight) > 0]
    else:
        pairs = [(str(value), 1) for value in spec]
    if not pairs:
        raise ValueError("an override must keep at least one entry")
    return pairs


def apply_weights(path) -> List[str]:
    """Override table weights for this run from a JSON file.

    Accepted keys: ``tone`` and ``eye_color`` (five and seven weights, or a
    ``{value: weight}`` map), ``build`` (``{name: weight}``), and any name in
    ``WEIGHT_TABLES``. A list means uniform weight. Values are never removed
    from a table; a weight of zero drops that value for this run only.
    """
    data = json.loads(Path(path).read_text())
    changed: List[str] = []
    global ATTR_MEAN, ATTR_SD
    for name, spec in data.items():
        if name == "attractiveness":
            if isinstance(spec, dict):
                ATTR_MEAN = float(spec.get("mean", ATTR_MEAN))
                ATTR_SD = float(spec.get("sd", ATTR_SD))
            else:
                ATTR_MEAN = float(spec)
        elif name == "tone":
            TONE_W[:] = _weights_for(spec, TONES)
        elif name == "eye_color":
            row = _weights_for(spec, EYE_COLORS)
            for index in range(len(EYE_COLOR_W)):
                EYE_COLOR_W[index] = list(row)
        elif name == "build":
            if not isinstance(spec, dict):
                raise ValueError("build override must be {name: weight}")
            for key, weight in spec.items():
                if key not in BUILDS:
                    raise ValueError(f"unknown build {key!r}")
                for frame in BUILD_WEIGHTS.values():
                    frame[key] = float(weight)
        elif name in WEIGHT_TABLES:
            attribute = WEIGHT_TABLES[name]
            globals()[attribute] = _pairs_from(spec, globals()[attribute])
        else:
            raise ValueError(f"unknown table {name!r}")
        changed.append(name)
    return changed


# ---------------------------------------------------------------------------
# What a field can be
# ---------------------------------------------------------------------------

_SUGGEST_TABLES = {
    "face_shape": (FACE_SHAPES, None),
    "jaw": (JAW, None),
    "nose": (NOSE, RACE_NOSES),
    "mouth": (MOUTH, RACE_MOUTH),
    "brows": (BROWS, None),
    "eye_shape": (EYE_SHAPES, RACE_EYES),
    "cheekbones": (CHEEKBONES, None),
    "skin": (SKIN, None),
    "mark": (MARKS, None),
    "facial": (FACIAL_MAN, None),
}


def suggest(field: str, race: Optional[str] = None, persona: str = "woman",
            age: int = 30) -> List[Tuple[str, float]]:
    """The values a field can take, with the weights it would be drawn by."""
    name = str(field).strip().lower().replace("-", "_")
    if name == "tone":
        weights = race_weights(race) if race else TONE_W
        return list(zip(TONES, [float(w) for w in weights]))
    if name == "texture":
        if race:
            weights = race_textures(race)
        else:
            weights = [sum(row[i] for row in TEXTURE_W) / len(TEXTURE_W)
                       for i in range(len(HAIR_TEXTURES))]
        return list(zip(HAIR_TEXTURES, [float(w) for w in weights]))
    if name in ("hair_color", "colour", "color"):
        if race:
            weights = race_colors(race)
        else:
            weights = [sum(row[i] for row in COLOR_W) / len(COLOR_W)
                       for i in range(len(HAIR_COLORS))]
        return list(zip(HAIR_COLORS, [float(w) for w in weights]))
    if name == "hair_length":
        return list(HAIR_LENGTH_W.get(persona, HAIR_LENGTH_W["man"]).items())
    if name in ("hair_style", "style"):
        styles: List[str] = []
        for texture in HAIR_TEXTURES:
            for style in styles_for(texture, persona, age):
                if style not in styles:
                    styles.append(style)
        return [(style, 1.0) for style in styles]
    if name == "hair":
        styles: List[str] = []
        for texture in HAIR_TEXTURES:
            styles.extend(styles_for(texture, persona, age))
        return [(style, 1.0) for style in styles]
    if name == "build":
        return list(BUILD_WEIGHTS.get(persona, BUILD_WEIGHTS["man"]).items())
    if name == "eye_color":
        weights = [sum(row[i] for row in EYE_COLOR_W) / len(EYE_COLOR_W)
                   for i in range(len(EYE_COLORS))]
        return list(zip(EYE_COLORS, weights))
    if name not in _SUGGEST_TABLES:
        raise ValueError(f"unknown field {field!r}; try one of "
                         f"{sorted(set(_SUGGEST_TABLES) | {'tone', 'texture', 'hair', 'hair_color', 'build', 'eye_color'})}")
    general, overrides = _SUGGEST_TABLES[name]
    if race and overrides:
        values, weights = race_field(race, general, overrides)
        return list(zip(values, weights))
    return [(value, float(weight)) for value, weight in general]


# ---------------------------------------------------------------------------
# The draw
# ---------------------------------------------------------------------------

def draw(
    slug: str,
    persona: str = "man",
    age: int = 30,
    height_in: Optional[int] = None,
    weight_lb: Optional[float] = None,
    pins: Optional[Mapping[str, str]] = None,
    version: int = 1,
    hair_version: int = 1,
    face_version: int = 1,
    body_version: int = 1,
    race: Optional[str] = None,
    field_versions: Optional[Mapping[str, int]] = None,
    body_fat: Optional[float] = None,
    beauty: Optional[str] = None,
    pools: Optional[Mapping[str, Sequence[str]]] = None,
) -> dict:
    """Sample one person. Pins win over draws; each axis has its own stream."""
    field_versions = {str(k).strip().lower(): int(v)
                      for k, v in (field_versions or {}).items()}
    body_fat_given = body_fat
    persona = str(persona).strip().lower()
    if persona not in PRONOUNS:
        raise ValueError(f"unknown persona {persona!r}; use man or woman")
    pins = {str(k).strip(): str(v).strip() for k, v in (pins or {}).items()}
    pins = {PIN_ALIASES.get(key, key): value for key, value in pins.items()}
    race_spec = str(race).strip().lower() if race else None
    race_key = race_spec
    if race_spec and "|" in race_spec:
        options = race_pool(race_spec)
        race_key = make_rng(
            slug, "race", field_versions.get("race", version)).choices(
                [key for key, _ in options],
                weights=[weight for _, weight in options])[0]
    unknown = sorted(set(pins) - PIN_KEYS)
    if unknown:
        raise ValueError(
            f"unknown pin(s) {', '.join(unknown)}; use one of {sorted(PIN_KEYS)}")
    normalised: Dict[str, List[Tuple[str, Optional[float]]]] = {}
    for key, vals in (pools or {}).items():
        items: List[Tuple[str, Optional[float]]] = []
        for entry in vals:
            if isinstance(entry, (tuple, list)):
                text = str(entry[0]).strip()
                weight = None if len(entry) < 2 or entry[1] is None else float(entry[1])
            else:
                text, weight = str(entry).strip(), None
            if text:
                items.append((text, weight))
        normalised[str(key).strip().lower()] = items
    pools = normalised
    unknown = sorted(set(pools) - POOL_FIELDS)
    if unknown:
        raise ValueError(
            f"unknown --only field(s) {', '.join(unknown)}; use one of "
            f"{sorted(POOL_FIELDS)}")

    def _pool_weights(field: str, pool):
        """Explicit `:N` weights if any entry has one, else None."""
        if any(weight is not None for _, weight in pool):
            return [weight if weight is not None else 1.0 for _, weight in pool]
        return None

    def pick(field: str, rng, values, weights):
        """Draw from the whole table, or from the subset --only named."""
        pool = pools.get(field)
        if not pool:
            return rng.choices(values, weights=weights)[0]
        explicit = _pool_weights(field, pool)
        if explicit is not None:
            return rng.choices([v for v, _ in pool], weights=explicit)[0]
        table = dict(zip(values, weights))
        kept = [(v, table[v]) for v, _ in pool if v in table]
        missing = [v for v, _ in pool if v not in table]
        if missing:
            # a value the table does not carry competes at the subset's mean weight
            default = (sum(w for _, w in kept) / len(kept)) if kept else 1.0
            kept = kept + [(v, default) for v in missing]
        return rng.choices([v for v, _ in kept],
                           weights=[w for _, w in kept])[0]

    # --- tone -------------------------------------------------------------
    tone_rng = make_rng(slug, "tone", field_versions.get("tone", version))
    weights = race_weights(race_key) if race_key else TONE_W
    tone_pool = [(TONES.index(value), weight)
                 for value, weight in pools.get("tone", []) if value in TONES]
    if tone_pool:
        explicit = any(weight is not None for _, weight in tone_pool)
        tone_weights = [
            (weight if weight is not None else 1.0) if explicit else weights[index]
            for index, weight in tone_pool]
        ti = tone_rng.choices([index for index, _ in tone_pool],
                              weights=tone_weights)[0]
    else:
        ti = tone_rng.choices(range(5), weights=weights)[0]
    tone = TONES[ti]
    if "tone" in pins:
        tone = pins["tone"]
        ti = TONES.index(tone) if tone in TONES else ti
    undertone = pick("undertone", tone_rng, *_weighted(UNDERTONES))

    # --- hair: texture, length, style and colour are four choices ---------
    def hair_rng_for(field: str) -> random.Random:
        return make_rng(slug, f"hair:{field}",
                        field_versions.get(field, hair_version))

    texture_weights = race_textures(race_key) if race_key else TEXTURE_W[ti]
    texture = pins.get("texture") or pick(
        "texture", hair_rng_for("texture"), HAIR_TEXTURES, texture_weights)

    length_pairs = list(HAIR_LENGTH_W.get(persona, HAIR_LENGTH_W["man"]).items())
    hair_length = pins.get("hair_length") or pick(
        "hair_length", hair_rng_for("hair_length"),
        [value for value, _ in length_pairs], [weight for _, weight in length_pairs])

    style_rng = hair_rng_for("hair_style")
    allowed = styles_for(texture, persona, age)
    same_length = [style for style in allowed if style_length(style) == hair_length]
    if "hair_style" in pins:
        hair = pins["hair_style"]
    elif pools.get("hair_style"):
        weights_by_name = {value: weight for value, weight in pools["hair_style"]}
        kept = [(style, weights_by_name[style]) for style in (same_length or allowed)
                if style in weights_by_name]
        choices = kept or pools["hair_style"]
        explicit = _pool_weights("hair_style", choices)
        if explicit is not None:
            hair = style_rng.choices([s for s, _ in choices],
                                     weights=explicit)[0]
        else:
            hair = style_rng.choice([s for s, _ in choices])
    else:
        hair = style_rng.choice(same_length or allowed)
    hair_length = style_length(hair)

    colour_rng = hair_rng_for("hair_color")
    colour_weights = race_colors(race_key) if race_key else COLOR_W[ti]
    colour = pick("hair_color", colour_rng, HAIR_COLORS, colour_weights)
    dye_chance = DYE_CHANCE[persona]
    dye_palette = DYE_COLORS_DEEP if ti >= 3 else DYE_COLORS_LIGHT
    if race_key:
        race_chance, race_palette = RACE_DYE[main_race(race_key)]
        dye_chance = race_chance if persona == "woman" else race_chance * 0.3
        dye_palette = race_palette
    if colour_rng.random() < dye_chance:
        dyed = colour_rng.choice(dye_palette)
        pool = pools.get("hair_color")
        if not pool or any(dyed == v for v, _ in pool):
            colour = dyed
    colour = pins.get("hair_color", colour)

    styling = _hair_age(colour_rng, persona, age, hair)
    hair_text = f"{hair} ({colour} hair){styling}"
    if "hair" in pins:
        hair_text = pins["hair"]

    # --- facial hair ------------------------------------------------------
    if persona == "man" and age >= 18:
        facial_values = [value for value, _ in FACIAL_MAN]
        facial_weights = [weight for _, weight in FACIAL_MAN]
        facial = pick("facial", make_rng(
            slug, "facial", field_versions.get("facial", version)),
            facial_values, facial_weights)
    elif persona == "man" and age >= 15:
        facial = pick("facial", make_rng(
            slug, "facial", field_versions.get("facial", version)),
            ["clean-shaven", "light stubble"], [70, 30])
    else:
        facial = "clean-shaven"
    if "facial" in pins:
        facial = pins["facial"]

    # --- body composition -------------------------------------------------
    body_rng = make_rng(slug, "body", field_versions.get("body", body_version))
    if "body_fat" in pins:
        body_fat = float(pins["body_fat"])
    elif body_fat_given is not None:
        body_fat = float(body_fat_given)
    elif height_in and weight_lb:
        body_fat = body_fat_from_measurements(height_in, weight_lb, age, persona)
    else:
        body_fat = None

    if "build" in pins:
        build_key = pins["build"]
        if body_fat is None:
            body_fat = body_fat_for_build(build_key, persona)
    elif body_fat is not None:
        build_key = build_from_body_fat(body_fat, persona)
    else:
        build_pairs = list(BUILD_WEIGHTS.get(persona, BUILD_WEIGHTS["man"]).items())
        build_key = pick("build", body_rng,
                         [key for key, _ in build_pairs],
                         [weight for _, weight in build_pairs])
        body_fat = body_fat_for_build(build_key, persona)
    body_fat = round(float(body_fat), 1)
    bf_band = body_fat_band(body_fat, persona)

    # --- beauty type ------------------------------------------------------
    # A type is a kind of beautiful, not a beauty score. It biases the face so the
    # draws do not all converge on one editorial doll.
    beauty_rng = make_rng(slug, "beauty", field_versions.get("beauty", version))
    beauty_key = (pins.get("beauty") or beauty or beauty_types.draw(beauty_rng)).strip()
    if beauty_key not in beauty_types.TYPES:
        raise ValueError(f"unknown beauty type {beauty_key!r}")
    beauty_spec = beauty_types.TYPES[beauty_key]

    # --- face -------------------------------------------------------------
    # One stream per feature, so re-rolling the jaw cannot move the nose.
    def face_rng_for(field: str) -> random.Random:
        return make_rng(slug, f"face:{field}", field_versions.get(field, face_version))

    shape_values = [value for value, _ in FACE_SHAPES]
    shape_weights = [weight * FACE_SHAPE_BY_BF.get(value, (1,) * 8)[bf_band]
                     * beauty_types.bias(beauty_key, "face_shape", value)
                     for value, weight in FACE_SHAPES]
    face_shape = pick("face_shape", face_rng_for("face_shape"),
                      shape_values, shape_weights)
    jaw_values, jaw_weights = _weighted(JAW)
    jaw_weights = [w * beauty_types.bias(beauty_key, "jaw", v)
                   for v, w in zip(jaw_values, jaw_weights)]
    jaw = pick("jaw", face_rng_for("jaw"), jaw_values, jaw_weights)
    nose_values, nose_weights = (race_field(race_key, NOSE, RACE_NOSES)
                                 if race_key else _weighted(NOSE))
    nose_weights = [w * beauty_types.bias(beauty_key, "nose", v)
                    for v, w in zip(nose_values, nose_weights)]
    nose = pick("nose", face_rng_for("nose"), nose_values, nose_weights)
    mouth_values, mouth_weights = (race_field(race_key, MOUTH, RACE_MOUTH)
                                   if race_key else _weighted(MOUTH))
    mouth_weights = [w * beauty_types.bias(beauty_key, "mouth", v)
                     for v, w in zip(mouth_values, mouth_weights)]
    mouth = pick("mouth", face_rng_for("mouth"), mouth_values, mouth_weights)
    brow_values, brow_weights = _weighted(BROWS)
    brow_weights = [w * beauty_types.bias(beauty_key, "brows", v)
                    for v, w in zip(brow_values, brow_weights)]
    brows = pick("brows", face_rng_for("brows"), brow_values, brow_weights)
    eye_values, eye_weights = (race_field(race_key, EYE_SHAPES, RACE_EYES)
                               if race_key else _weighted(EYE_SHAPES))
    eye_weights = [w * beauty_types.bias(beauty_key, "eye_shape", v)
                   for v, w in zip(eye_values, eye_weights)]
    eye_shape = pick("eye_shape", face_rng_for("eye_shape"),
                     eye_values, eye_weights)
    eye_colour = pick("eye_color", face_rng_for("eye_color"),
                      EYE_COLORS, EYE_COLOR_W[ti])
    # Cheek and jaw fullness is body composition, not a coin flip.
    if "cheekbones" in pins:
        cheekbones = pins["cheekbones"]
    elif pools.get("cheekbones"):
        pool = pools["cheekbones"]
        explicit = _pool_weights("cheekbones", pool)
        if explicit is not None:
            cheekbones = face_rng_for("cheekbones").choices(
                [v for v, _ in pool], weights=explicit)[0]
        else:
            cheekbones = face_rng_for("cheekbones").choice([v for v, _ in pool])
    else:
        cheekbones = CHEEK_BANDS[bf_band]
    skin_values, skin_weights = _weighted(SKIN)
    skin = pick("skin", face_rng_for("skin"), skin_values, skin_weights)
    mark_rng = face_rng_for("mark")
    if pools.get("mark"):
        pool = pools["mark"]
        explicit = _pool_weights("mark", pool)
        if explicit is not None:
            mark = mark_rng.choices([v for v, _ in pool], weights=explicit)[0] or None
        else:
            mark = mark_rng.choice([v for v, _ in pool]) or None
    else:
        mark = (mark_rng.choices(*_weighted(MARKS))[0]
                if mark_rng.random() < MARK_CHANCE else None)
    score = max(1.0, min(10.0,
                         face_rng_for("attractiveness").gauss(ATTR_MEAN, ATTR_SD)))

    face_shape = pins.get("face_shape", face_shape)
    jaw = pins.get("jaw", jaw)
    nose = pins.get("nose", nose)
    mouth = pins.get("mouth", mouth)
    brows = pins.get("brows", brows)
    eye_shape = pins.get("eye_shape", eye_shape)
    eye_colour = pins.get("eye_color", eye_colour)
    skin = pins.get("skin", skin)
    if "mark" in pins:
        mark = pins["mark"] or None
    if "attractiveness" in pins:
        score = max(1.0, min(10.0, _score_value(pins["attractiveness"])))
    beauty_key = pins.get("beauty", beauty_key)

    pronoun, possessive = PRONOUNS[persona]
    band = 0 if score < 4.5 else 1 if score < 7 else 2 if score < 9.5 else 3
    meta = {
        "slug": slug,
        "persona": persona,
        "race": race_key,
        "age": int(age),
        "age_cue": pins.get("age_cue", age_cue(int(age))),
        "pronoun": pronoun,
        "possessive": possessive,
        "tone": tone,
        "undertone": undertone,
        "hair": hair_text,
        "hair_style": hair,
        "hair_length": hair_length,
        "hair_color": colour,
        "texture": texture,
        "facial": facial,
        "face_shape": face_shape,
        "jaw": jaw,
        "nose": nose,
        "mouth": mouth,
        "brows": brows,
        "eye_shape": eye_shape,
        "eye_color": eye_colour,
        "cheekbones": cheekbones,
        "skin": skin,
        "mark": mark,
        "build": (BUILD_PHRASES_WOMAN if persona == "woman" else {}).get(
            build_key, BUILDS.get(build_key, BUILDS["athletic"])),
        "build_key": build_key,
        "body_fat": body_fat,
        "body_fat_band": bf_band,
        "attr_score": round(score, 1),
        "attr_band": ATTR_BANDS[band],
        "attr_anchor": ATTR_ANCHORS[persona][band],
        "beauty": beauty_key,
        "beauty_phrase": beauty_spec["phrase"] if persona == "woman" else "",
        "symmetry": (beauty_spec["symmetry"] if persona == "woman" and band >= 2
                     else SYMMETRY[band]),
        "expression": beauty_spec["expression"],
        "makeup": beauty_spec["makeup"],
    }
    meta["anchors"] = anchors(meta)
    return meta


def _hair_age(rng: random.Random, persona: str, age: int, hair: str) -> str:
    """Greying and hairline, appended to the hair phrase. Never for a bald head."""
    out = ""
    if hair in BALD_STYLES:
        return out

    grey_roll = rng.random()
    if age >= 60 and grey_roll < 0.90:
        out += ", mostly grey"
    elif age >= 50 and grey_roll < 0.60:
        out += ", salt-and-pepper grey"
    elif age >= 42 and grey_roll < 0.30:
        out += ", a few grey hairs at the temples"

    if persona == "man":
        recede_roll = rng.random()
        chance = 0.0
        if age >= 55:
            chance = 0.55
        elif age >= 45:
            chance = 0.30
        elif age >= 27:
            chance = 0.04 * (age - 26)
        if recede_roll < min(0.55, chance):
            out += ", a slightly receding hairline" if age < 45 else ", a receding hairline"
    return out


def dist(n: int = 400, persona: str = "man", age: int = 30,
         seed: str = "sample", race: Optional[str] = None) -> Dict[str, Counter]:
    """Sample ``n`` people and count what came out -- the draw's own audit."""
    counts: Dict[str, Counter] = {
        "tone": Counter(), "texture": Counter(), "hair": Counter(),
        "facial": Counter(), "build": Counter(), "eye_color": Counter(),
        "hair_color": Counter(),
        "face_shape": Counter(), "mark": Counter(), "attractiveness": Counter(),
    }
    for index in range(n):
        meta = draw(f"{seed}-{index}", persona=persona, age=age, race=race)
        for field in counts:
            if field == "mark":
                value = "yes" if meta["mark"] else "no"
            elif field == "attractiveness":
                value = meta["attr_band"]
            else:
                value = meta[field]
            counts[field][value] += 1
    return counts


def anchors(meta: Mapping[str, object]) -> List[str]:
    """The features a headshot has to keep. Facial only -- no props, no clothes."""
    out: List[str] = []
    if meta.get("mark"):
        out.append(str(meta["mark"]))
    out.append(str(meta["hair"]))
    out.append(f"{meta['eye_shape']} {meta['eye_color']} eyes")
    out.append(str(meta["jaw"]))
    out.append(str(meta["nose"]))
    out.append(str(meta["cheekbones"]))
    if meta.get("skin") in ("freckles", "slightly uneven tone"):
        out.append(str(meta["skin"]))
    out.append(f"{meta['face_shape']} face")
    return out[:8]


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------

#: A woman's default is the neck crop: it renders no garment, so nothing below
#: the jaw has to be described, hidden or moderated. One line to change.
DEFAULT_FRAMING_BY_PERSONA = {"woman": "neck", "man": style.DEFAULT_FRAMING}


def default_framing(persona: str) -> str:
    return DEFAULT_FRAMING_BY_PERSONA.get(persona, style.DEFAULT_FRAMING)


#: A man's headshot renders the white tee, which needs a grey field to keep an
#: edge; a woman's neck crop has no garment and goes straight to alpha.
DEFAULT_BACKGROUND_BY_PERSONA = {"woman": "transparent", "man": "grey"}


def default_background(persona: str) -> str:
    return DEFAULT_BACKGROUND_BY_PERSONA.get(persona, style.DEFAULT_BACKGROUND)


def subject(meta: Mapping[str, object], role: Optional[str] = None,
            race_in_prompt: bool = True) -> str:
    """The one variable paragraph of the prompt."""
    beauty = str(meta.get("beauty_phrase") or meta["attr_anchor"])
    face = "; ".join([beauty, str(meta["symmetry"])]) + (
        ", " + ", ".join([str(meta["jaw"]), str(meta["nose"]), str(meta["mouth"]),
                          str(meta["brows"]),
                          f"{meta['eye_shape']} {meta['eye_color']} eyes",
                          str(meta["cheekbones"])]))
    facial = ""
    if meta["facial"] != "clean-shaven":
        facial = f", and {meta['facial']}"
    skin = f"{meta['skin']}, " if meta.get("skin") else ""
    mark = f"{meta['mark']}, " if meta.get("mark") else ""
    noun = str(role or meta["persona"]).strip()
    who = f"a fictional {noun}"
    if race_in_prompt and meta.get("race"):
        who = f"a fictional {race_label(meta['race'])} {noun}"
    return (
        f"Create a photorealistic professional media-day headshot of {who}. "
        f"The subject is {face}. {meta['pronoun']} is {meta['age_cue']}, "
        f"with {meta['tone']} skin and a {meta['undertone']} undertone, "
        f"{skin}{mark}{meta['hair']}{facial}. Makeup: {meta['makeup']}. "
        f"Build: {meta['build']}."
    )


def prompt(meta: Mapping[str, object], garment: str = style.DEFAULT_GARMENT,
           role: Optional[str] = None, slots: Optional[Mapping[str, str]] = None,
           reference_labels: Sequence[str] = (),
           race_in_prompt: bool = True,
           background: Optional[str] = None,
           framing: Optional[str] = None) -> str:
    """The paste-ready prompt: subject + the fixed style."""
    persona = str(meta.get("persona", "man"))
    framing = framing or default_framing(persona)
    background = background or default_background(persona)
    return style.build_prompt(
        subject(meta, role=role, race_in_prompt=race_in_prompt),
        garment=garment,
        slots=slots,
        references=tuple(reference_labels),
        survive=tuple(meta["anchors"]) if reference_labels else (),
        background=background,
        framing=framing,
        expression=str(meta.get("expression") or "") or None,
    )


def negative(garment: str = style.DEFAULT_GARMENT) -> str:
    extra = NEGATIVE_TEE_EXTRA if str(garment).lower() == "tee" else ""
    return NEGATIVE + extra


def block(meta: Mapping[str, object], text: str,
          garment: str = style.DEFAULT_GARMENT,
          references: Sequence[str] = (),
          settings: Optional[Mapping[str, str]] = None) -> str:
    """A likeness block in the shape of docs/canonical_profiles/cast/TEMPLATE.md."""
    face = ", ".join([str(meta["face_shape"]) + " face", str(meta["jaw"]),
                      str(meta["nose"]), str(meta["mouth"]), str(meta["brows"])])
    measured = []
    if meta.get("height"):
        measured.append(str(meta["height"]))
    if meta.get("weight"):
        measured.append(f"{meta['weight']:g} lb")
    measurements = ", ".join(measured) + " · " if measured else ""
    refs = ", ".join(references) if references else "none"
    return "\n".join([
        "## Appearance (proposed — JR may override)",
        "",
        f"- **Height / weight / build:** {measurements}{meta['build']}",
        f"- **Body fat:** ~{meta['body_fat']:g}% ({meta['build_key']})",
        *([f"- **Race:** {race_label(meta['race'])}"] if meta.get("race") else []),
        f"- **Face:** {face}",
        f"- **Skin tone / complexion:** {meta['tone']} skin, {meta['undertone']} "
        f"undertone, {meta['skin']}",
        f"- **Hair:** {meta['hair']}",
        f"- **Eyes:** {meta['eye_shape']} {meta['eye_color']} eyes",
        f"- **Distinguishing features:** {meta['mark'] or 'none drawn'}",
        f"- **Attractiveness:** {meta['attr_score']} / 10 ({meta['attr_band']})",
        f"- **Visual anchors:** {'; '.join(meta['anchors'])}",
        f"- **Generation prompt:** \"{' '.join(text.split())}\"",
        f"- **Negative list:** {negative(garment)}",
        f"- **References:** {refs}",
        f"- **Settings:** {style.settings_line(settings)}",
        "- **Approved reference image:** none yet",
    ])


# ---------------------------------------------------------------------------
# check
# ---------------------------------------------------------------------------

def check(text: str) -> List[str]:
    """Problems in a hand-written or generated likeness block."""
    problems: List[str] = []
    anchors_field = re.search(r"\*\*Visual anchors:\*\*(.*)", text)
    if not anchors_field:
        problems.append("missing **Visual anchors:**")
    else:
        items = [a.strip() for a in anchors_field.group(1).split(";") if a.strip()]
        if not 5 <= len(items) <= 8:
            problems.append(f"visual anchors: {len(items)} (need 5-8)")
    for field in ("Generation prompt", "Negative list", "Approved reference image"):
        if f"**{field}:**" not in text:
            problems.append(f"missing **{field}:**")
    prompt_field = re.search(r"\*\*Generation prompt:\*\*(.*)", text)
    if prompt_field:
        body = prompt_field.group(1)
        for banned in ("landscape", "portrait orientation", "4:3", "3:4"):
            if banned in body.lower():
                problems.append(f"prompt carries an orientation/aspect word: {banned}")
        if not any(frame in body for frame in
                   ("head-and-shoulders crop", "head-and-neck crop",
                    "collarbone reference crop")):
            problems.append("prompt is missing the fixed framing block")
    negatives = re.search(r"\*\*Negative list:\*\*(.*)", text)
    if negatives and "logo" not in negatives.group(1).lower():
        problems.append("negative list does not exclude logos")
    return problems


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _pairs(values: Sequence[str]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for value in values or ():
        if "=" not in value:
            raise SystemExit(f"expected key=value, got {value!r}")
        key, _, val = value.partition("=")
        out[key.strip()] = val.strip()
    return out


HAIR_FIELDS = ("texture", "hair_length", "hair_style", "hair_color")

#: Names that stand for a set of features in --reroll / --keep.
FIELD_GROUPS = {
    "face": FACE_FIELDS,
    "eyes": ("eye_shape", "eye_color"),
    "hair": HAIR_FIELDS,
    "all": ("tone", "race", "body", "facial") + HAIR_FIELDS + FACE_FIELDS,
}
SINGLE_FIELDS = ("tone", "race", "hair", "body", "facial") + HAIR_FIELDS + FACE_FIELDS


def _expand_fields(entry: str, flag: str) -> tuple:
    """``"hair,face"`` -> ("hair", *FACE_FIELDS); an unknown name exits."""
    names: list = []
    for raw in str(entry).split(","):
        name = raw.strip().lower().replace("-", "_")
        if not name:
            continue
        if name in FIELD_GROUPS:
            names.extend(FIELD_GROUPS[name])
        elif name in SINGLE_FIELDS:
            names.append(name)
        else:
            raise SystemExit(f"{flag} {name}: try all, face, eyes, hair, tone, "
                             "body, or one feature: " + ", ".join(SINGLE_FIELDS))
    if not names:
        raise SystemExit(f"{flag}: no field named")
    return tuple(names)


def _field_versions(values: Sequence[str], keep: Sequence[str] = ()) -> Dict[str, int]:
    """``--reroll hair,face=2 --keep eyes`` -> {hair: 2, jaw: 2, …, eyes: 1}."""
    versions: Dict[str, int] = {}
    for value in values or ():
        if "=" not in value:
            raise SystemExit(f"--reroll expects field=N, got {value!r}")
        entry, _, number = value.partition("=")
        try:
            version = int(number)
        except ValueError:
            raise SystemExit(f"--reroll {entry}: {number!r} is not an integer")
        for name in _expand_fields(entry, "--reroll"):
            versions[name] = version
    for entry in keep or ():
        for name in _expand_fields(entry, "--keep"):
            versions[name] = 1
    return versions


def _draw_once(args, slug: str, field_versions: dict) -> dict:
    """One draw from the same flags, with a chosen slug and stream versions."""
    pins = _pairs(args.pin)
    if getattr(args, "attr", None) is not None:
        pins["attractiveness"] = str(args.attr)
    height_in = parse_height(args.height) if args.height else None
    meta = draw(
        slug,
        persona=args.persona,
        age=args.age,
        height_in=height_in,
        weight_lb=args.weight,
        pins=pins,
        version=args.version,
        hair_version=args.hair_version,
        face_version=args.face_version,
        body_version=args.body_version,
        race=getattr(args, "race", None),
        field_versions=field_versions,
        body_fat=getattr(args, "body_fat", None),
        beauty=getattr(args, "beauty", None),
        pools=_pools(getattr(args, "only", [])),
    )
    if args.height:
        meta["height"] = args.height
    if args.weight:
        meta["weight"] = args.weight
    elif args.height and meta.get("body_fat"):
        meta["weight"] = weight_from_body_fat(
            parse_height(args.height), meta["body_fat"], args.persona)
    return meta


def load_pools() -> Dict[str, Dict[str, List]]:
    """Named value pools from ``headshots/likeness_pools.json`` (or $MU_LIKENESS_POOLS)."""
    default_pools = Path(__file__).with_name("likeness_pools.json")
    legacy_pools = (Path(__file__).resolve().parent.parent / "headshots" /
                    "likeness_pools.json")
    path = Path(os.environ.get("MU_LIKENESS_POOLS") or
                (default_pools if default_pools.exists() else legacy_pools))
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise SystemExit(f"cannot read the pools file {path}: {error}")
    return {str(field).strip().lower().replace("-", "_"):
            {str(name): list(entries) for name, entries in groups.items()
             if not str(name).startswith("_")}
            for field, groups in data.items()
            if isinstance(groups, dict)}


def _pools(values: Sequence[str]) -> Dict[str, List[Tuple[str, Optional[float]]]]:
    """``--only eye_shape=hooded:3|deep-set`` -> {"eye_shape": [("hooded", 3.0), ("deep-set", None)]}.

    A value starting with ``@`` is a pool name from the pools file
    (``--only hair_style=@braids:2`` weights every entry in that pool).
    """
    out: Dict[str, List[Tuple[str, Optional[float]]]] = {}
    defined = load_pools()
    for value in values or ():
        if "=" not in value:
            raise SystemExit(f"--only expects field=V1|V2, got {value!r}")
        field, _, raw = value.partition("=")
        key = field.strip().lower().replace("-", "_")
        items: List[Tuple[str, Optional[float]]] = []
        for chunk in raw.split("|"):
            chunk = chunk.strip()
            if not chunk:
                continue
            text, weight = chunk, None
            if ":" in chunk:
                head, _, tail = chunk.rpartition(":")
                try:
                    weight = float(tail)
                except ValueError:
                    weight = None
                else:
                    text = head.strip()
            if text.startswith("@"):
                name = text[1:].strip()
                pool = defined.get(key, {}).get(name)
                if pool is None:
                    names = sorted(defined.get(key, {}))
                    raise SystemExit(
                        f"--only {key}: no pool named {name!r}"
                        + (f"; defined: {', '.join(names)}" if names
                           else "; the pools file defines none for this field"))
                for entry in pool:
                    if isinstance(entry, (list, tuple)):
                        text_value = str(entry[0])
                        text_weight = (float(entry[1]) * weight
                                       if len(entry) > 1 and entry[1] is not None
                                       else weight)
                    else:
                        text_value, text_weight = str(entry), weight
                    items.append((text_value.strip(), text_weight))
                continue
            items.append((text, weight))
        if not items:
            raise SystemExit(f"--only {field}: no values given")
        out.setdefault(key, []).extend(items)
    return out


def _base_versions(args) -> dict:
    return _field_versions(getattr(args, "reroll", []),
                           getattr(args, "keep", []))


def _draw_args(args) -> dict:
    if getattr(args, "weights", None):
        apply_weights(args.weights)
    return _draw_once(args, args.slug, _base_versions(args))


def _pin_summary(args) -> str:
    pairs = [f"{key}={value}" for key, value in _pairs(args.pin).items()]
    if getattr(args, "attr", None) is not None:
        pairs.append(f"attractiveness={args.attr}")
    return " · ".join(pairs)


def _prompt_text(args, meta, references) -> str:
    return prompt(meta, garment=args.garment, role=args.role,
                  reference_labels=references,
                  race_in_prompt=args.race_in_prompt,
                  background=args.background, framing=args.framing)


def _emit(text: str, out: Optional[str]) -> None:
    if out and out != "-":
        Path(out).write_text(text, encoding="utf-8")
        print(f"wrote {text.count('=====') // 2} prompt(s) to {out}",
              file=sys.stderr)
    else:
        print(text, end="")
