"""Hair looks for the likeness compiler.

Hair is the field that carries the most of a person, so it gets its own module:
four textures, two personas, and per-style age gates so a 12-year-old does not
come back with a corporate bob and a 55-year-old does not come back with a
military high-and-tight.

Selection is ``texture`` (weighted by skin tone in the compiler) -> ``persona``
-> one style, uniform among the styles the age allows. Age gates default to
every age; only the styles that clearly belong to one end of life are pinned.
"""

from __future__ import annotations

from typing import Dict, List, Tuple

#: texture -> persona -> styles
HAIR_STYLES: Dict[str, Dict[str, List[str]]] = {
    "straight": {
        "man": [
            "a buzz cut", "closely cropped hair", "a short crew cut",
            "a military high-and-tight", "an ivy league cut", "a short side part",
            "a short textured crop", "short slicked-back hair",
            "medium-length swept-back hair",
            "an undercut with a longer top swept to the side", "a flat top",
            "messy short hair with a forward fringe", "short spiky hair",
            "a shaved bald head", "a low fade", "a taper fade", "a comb-over",
            "a man bun",
        ],
        "woman": [
            "ear-length hair tucked behind the ears",
            "shoulder-length straight hair worn loose",
            "shoulder-length hair pulled into a low bun", "a blunt chin-length bob",
            "a long centre-parted style", "a sleek low ponytail", "a high ponytail",
            "a French braid over one shoulder", "long hair in a loose braid",
            "a short pixie cut", "a chin-length bob with side-swept bangs",
            "hair pulled back into a low twist",
            "a middle part with face-framing layers",
            "curtain bangs with long hair", "a claw-clip updo",
            "a sleek bob with a middle part",
            "long hair with a side part and soft layers",
            "a wrapped headscarf over shoulder-length hair",
            "a half-up half-down style", "a shoulder-length blowout",
        ],
    },
    "wavy": {
        "man": [
            "short wavy hair", "tapered sides with a wavy top",
            "a low fade with a wavy top", "a short wavy side part",
            "medium-length wavy hair swept back", "messy medium-length waves",
            "slicked-back waves", "wavy hair pushed off the forehead",
            "shoulder-length wavy hair", "a buzz cut", "a shaved bald head",
            "a textured taper fade", "a side part with loose waves",
            "a wavy undercut", "a wavy mullet", "a wavy man bun",
        ],
        "woman": [
            "short wavy hair tucked behind the ears",
            "a shoulder-length wavy bob", "loose beachy waves worn long",
            "wavy hair in a low ponytail", "wavy hair in a messy bun",
            "a deep side part with soft waves",
            "long waves with a few face-framing strands",
            "shoulder-length waves pulled back with a clip", "a wavy lob",
            "a wavy high ponytail", "half-up with a wavy top",
            "long waves in a loose braid",
            "a claw-clip updo with face-framing waves",
            "wavy bangs with the rest pulled back",
            "a wavy ponytail with a scarf", "a tousled pixie",
            "a wavy shoulder-length cut with layers",
            "a wavy updo for a formal night",
        ],
    },
    "curly": {
        "man": [
            "short tight curls", "a low fade with defined curls on top",
            "a curly undercut", "a medium-length curly top with faded sides",
            "a curly mop", "loose curls swept back", "a short curly crop",
            "a buzz cut", "a clean-shaved bald head", "a curly high-top fade",
            "a taper fade with curls", "a curly side part",
            "shoulder-length curls", "curly twists", "a curly man bun",
        ],
        "woman": [
            "short curls worn loose", "a shoulder-length curly bob",
            "a curly high ponytail", "curls defined and worn long", "a curly puff",
            "curls piled into a loose updo",
            "a curly undercut with a longer top", "ringlets framing the face",
            "a curly lob", "wash-and-go curls", "a curly half-up style",
            "twists worn long", "a curly bun with a middle part",
            "a curly pixie", "finger-coiled curls",
            "a curly weave with a side part", "long curls in a loose braid",
            "a curly bob with bangs",
            "box braids to the shoulder", "long box braids",
            "jumbo box braids", "knotless braids",
            "knotless braids into a bun", "tribal braids", "stitch braids",
            "lemonade braids", "goddess braids", "fulani braids",
            "two-strand twists", "passion twists", "chunky twists",
            "a twist-out", "a defined twist-out",
            "a twist-out with a middle part", "a twist-out puff",
            "flat twists into a bun", "flat twists into a high ponytail",
            "cornrows into a high ponytail", "a bantu knot-out",
        ],
    },
    "coily": {
        "man": [
            "a low fade with short curls", "a short natural afro",
            "a high-top fade", "a tapered afro", "low-cut waves", "short twists",
            "faded sides with a twisted top", "short locs", "locs pulled back",
            "freeform locs", "cornrows", "a buzz cut", "a clean-shaved bald head",
            "a skin fade with a sponge-twist top", "starter locs",
            "braids into a bun",
        ],
        "woman": [
            "a short natural afro", "a medium afro", "a tapered afro", "cornrows",
            "box braids to the shoulder", "long box braids", "shoulder-length locs",
            "locs pulled back into a bun", "a high puff", "twists worn long",
            "a twist-out", "finger waves", "a low bun of braids",
            "knotless braids", "a sew-in with a side part",
            "a wig with a middle part", "a TWA", "flat twists into a bun",
            "a braided updo", "a wrapped headwrap", "a bantu knot-out",
            "a silk press", "a short bob with a lace front",
            "cornrows into a high ponytail",
            "jumbo box braids", "waist-length box braids",
            "knotless braids into a bun", "tribal braids", "stitch braids",
            "lemonade braids", "goddess braids", "fulani braids",
            "two-strand twists", "passion twists", "chunky twists",
            "twists pulled back into a low bun", "a defined twist-out",
            "a twist-out with a middle part", "a twist-out puff",
            "a twist-out updo", "flat twists into a high ponytail",
            "short locs", "freeform locs", "starter locs",
            "locs pulled back", "locs into a high bun",
        ],
    },
}

#: style -> (youngest, oldest) it is drawn for. Unlisted means every age.
HAIR_AGE_GATE: Dict[str, Tuple[int, int]] = {
    # Men
    "a military high-and-tight": (17, 60),
    "an ivy league cut": (16, 90),
    "a flat top": (10, 60),
    "short spiky hair": (8, 45),
    "a comb-over": (45, 95),
    "a man bun": (18, 60),
    "a wavy mullet": (16, 45),
    "a wavy man bun": (18, 60),
    "a curly man bun": (18, 60),
    "a low fade": (10, 80),
    "a taper fade": (10, 80),
    "a textured taper fade": (14, 80),
    "a skin fade with a sponge-twist top": (14, 60),
    "a curly high-top fade": (12, 60),
    "starter locs": (14, 70),
    # Women
    "a blunt chin-length bob": (14, 90),
    "a sleek bob with a middle part": (16, 90),
    "a shoulder-length blowout": (18, 95),
    "a claw-clip updo": (16, 95),
    "a wrapped headscarf over shoulder-length hair": (5, 100),
    "curtain bangs with long hair": (12, 60),
    "a middle part with face-framing layers": (12, 90),
    "a wavy updo for a formal night": (14, 100),
    "a tousled pixie": (16, 80),
    "a curly pixie": (16, 80),
    "a short pixie cut": (12, 80),
    "a TWA": (3, 90),
    "a sew-in with a side part": (14, 90),
    "a silk press": (12, 90),
    "a short bob with a lace front": (16, 90),
    "a wig with a middle part": (14, 95),
    "a braided updo": (10, 100),
    "a bantu knot-out": (8, 90),
    "a high puff": (4, 90),
    "a wrapped headwrap": (5, 100),
}

#: Drawn hair that reads as "no hair left to grey or recede".
BALD_STYLES = {"a buzz cut", "a shaved bald head", "a clean-shaved bald head",
               "closely cropped hair"}


def styles_for(texture: str, persona: str, age: int) -> List[str]:
    """The styles a person of this age can be drawn with."""
    styles = HAIR_STYLES[texture][persona]
    allowed = [
        style for style in styles
        if style not in HAIR_AGE_GATE
        or HAIR_AGE_GATE[style][0] <= age <= HAIR_AGE_GATE[style][1]
    ]
    return allowed or styles
