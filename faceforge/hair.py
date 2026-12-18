"""Hair looks for the FaceForge likeness compiler.

Hair is the field that carries the most of a person, so it gets its own module:
four textures, two personas, and per-style age gates so a 12-year-old does not
come back with a corporate bob and a 55-year-old does not come back with a
military high-and-tight.

Selection is ``texture`` (weighted by skin tone in the compiler) -> ``persona``
-> one style, uniform among the styles the age allows. Age gates default to
every age; only the styles that clearly belong to one end of life are pinned.

The style names and age gates are prompt-facing string tables and live in
``faceforge/fragments.json``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List, Tuple

_HAIR = json.loads(Path(__file__).with_name("fragments.json").read_text(
    encoding="utf-8"))["hair"]

#: texture -> persona -> styles
HAIR_STYLES: Dict[str, Dict[str, List[str]]] = _HAIR["HAIR_STYLES"]

#: style -> (youngest, oldest) it is drawn for. Unlisted means every age.
HAIR_AGE_GATE: Dict[str, Tuple[int, int]] = {
    style: tuple(gate) for style, gate in _HAIR["HAIR_AGE_GATE"].items()
}

#: Drawn hair that reads as "no hair left to grey or recede".
BALD_STYLES = set(_HAIR["BALD_STYLES"])


def styles_for(texture: str, persona: str, age: int) -> List[str]:
    """The styles a person of this age can be drawn with."""
    styles = HAIR_STYLES[texture][persona]
    allowed = [
        style for style in styles
        if style not in HAIR_AGE_GATE
        or HAIR_AGE_GATE[style][0] <= age <= HAIR_AGE_GATE[style][1]
    ]
    return allowed or styles
