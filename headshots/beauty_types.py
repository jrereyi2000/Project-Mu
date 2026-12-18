"""Baddie types: distinct kinds of beautiful, not one beauty average.

Each type carries a spoken descriptor, a symmetry line, expression/makeup cues
and per-feature weights. The likeness compiler multiplies its normal table
weights by the type's biases, so every draw stays beautiful but lands on a
recognisably different face instead of the same editorial doll.
"""
from __future__ import annotations

from typing import Dict, List

TYPES: Dict[str, dict] = {
    "soft_pretty": {
        "weight": 12,
        "phrase": "breathtakingly pretty in a soft, girl-next-door way",
        "symmetry": "a very symmetrical, gentle face",
        "expression": "a warm, easy half-smile",
        "makeup": "soft natural makeup, dewy skin, glossy nude lips",
        "bias": {
            "face_shape": {"oval": 2, "round": 3, "heart-shaped": 1.5},
            "jaw": {"soft rounded": 3, "ordinary": 1.5},
            "nose": {"button": 3, "upturned": 2, "narrow": 1.2},
            "mouth": {"full lips": 2, "small": 2},
            "brows": {"straight": 1.5, "thick": 1.5},
            "eye_shape": {"round": 2, "doe": 3},
            "cheekbones": {"soft": 2, "prominent": 1.5},
        },
    },
    "editorial": {
        "weight": 10,
        "phrase": "striking, high-fashion editorial beauty",
        "symmetry": "near-perfect facial symmetry with a cool, closed expression",
        "expression": "a cool, unsmiling editorial stare",
        "makeup": "matte editorial makeup, sculpted contour, bare lips",
        "bias": {
            "face_shape": {"long": 3, "oval": 2, "rectangular": 2},
            "jaw": {"tapered": 2, "wide": 2},
            "nose": {"narrow": 3, "straight": 2},
            "mouth": {"thin": 2, "even, medium": 2},
            "brows": {"straight": 3, "heavy": 1.5},
            "eye_shape": {"hooded": 3, "siren": 2},
            "cheekbones": {"high": 3, "sculpted": 2},
        },
    },
    "sultry": {
        "weight": 9,
        "phrase": "sultry, feline beauty",
        "symmetry": "a slightly asymmetric, knowing face",
        "expression": "a slow, knowing half-smile",
        "makeup": "smoked liner, glossy full lips, warm bronzed skin",
        "bias": {
            "face_shape": {"oval": 2, "heart-shaped": 2, "diamond": 1.5},
            "jaw": {"tapered": 2, "ordinary": 1.5},
            "nose": {"narrow": 2, "upturned": 2},
            "mouth": {"full lips": 3, "wide": 1.5},
            "brows": {"arched": 3, "thick": 1.5},
            "eye_shape": {"siren": 4, "almond-shaped": 2},
            "cheekbones": {"prominent": 2, "high": 2},
        },
    },
    "doll": {
        "weight": 7,
        "phrase": "sweet, doll-like beauty",
        "symmetry": "near-perfect symmetry with a soft, rounded face",
        "expression": "a small, sweet closed-mouth smile",
        "makeup": "dewy blush, high-shine lips, soft lashes",
        "bias": {
            "face_shape": {"round": 3, "heart-shaped": 2},
            "jaw": {"soft rounded": 3},
            "nose": {"button": 4, "upturned": 2},
            "mouth": {"full lips": 2, "small": 2},
            "brows": {"straight": 1.5, "arched": 1.5},
            "eye_shape": {"doe": 4, "round": 3},
            "cheekbones": {"soft": 3, "prominent": 1.2},
        },
    },
    "clean_girl": {
        "weight": 8,
        "phrase": "fresh, clean-girl beauty",
        "symmetry": "a very symmetrical, calm face",
        "expression": "a relaxed, faint smile",
        "makeup": "bare skin, brushed brows, clear gloss",
        "bias": {
            "face_shape": {"oval": 3, "rectangular": 1.2},
            "jaw": {"ordinary": 2, "soft rounded": 1.5},
            "nose": {"straight": 2, "narrow": 1.5},
            "mouth": {"even, medium": 2, "full lips": 1.5},
            "brows": {"straight": 2},
            "eye_shape": {"almond-shaped": 2, "doe": 1.5},
            "cheekbones": {"soft": 1.5, "prominent": 1.5},
        },
    },
    "bombshell": {
        "weight": 7,
        "phrase": "classic bombshell glamour",
        "symmetry": "a very symmetrical, camera-ready face",
        "expression": "a confident, glossy smile",
        "makeup": "red lip, winged liner, voluminous hair",
        "bias": {
            "face_shape": {"heart-shaped": 3, "oval": 2},
            "jaw": {"soft rounded": 1.5, "ordinary": 1.5},
            "nose": {"narrow": 2, "straight": 1.5},
            "mouth": {"full lips": 3, "wide": 1.5},
            "brows": {"arched": 3, "thick": 1.5},
            "eye_shape": {"almond-shaped": 2, "siren": 2, "round": 1.5},
            "cheekbones": {"sculpted": 2, "prominent": 2},
        },
    },
    "runway": {
        "weight": 6,
        "phrase": "cool, sharp runway beauty",
        "symmetry": "a strong, asymmetric face",
        "expression": "a flat, appraising stare",
        "makeup": "graphic liner, matte skin, nude lip",
        "bias": {
            "face_shape": {"long": 3, "rectangular": 3, "square": 2},
            "jaw": {"wide": 3, "tapered": 1.5},
            "nose": {"narrow": 2, "straight": 2, "slightly broad": 1.5},
            "mouth": {"wide": 2, "thin": 2},
            "brows": {"heavy": 2, "straight": 2},
            "eye_shape": {"hooded": 3, "siren": 2},
            "cheekbones": {"high": 2, "flat": 1.5},
        },
    },
    "sunlit": {
        "weight": 7,
        "phrase": "sunlit, freckled California beauty",
        "symmetry": "a natural, slightly uneven smile",
        "expression": "a broad, sunlit smile",
        "makeup": "bare freckled skin, tinted balm, sun-kissed cheeks",
        "bias": {
            "face_shape": {"oval": 2, "round": 2},
            "jaw": {"ordinary": 2, "soft rounded": 2},
            "nose": {"upturned": 3, "button": 2},
            "mouth": {"wide": 3, "full lips": 1.5},
            "brows": {"straight": 2, "light": 1.5},
            "eye_shape": {"round": 3, "doe": 2},
            "cheekbones": {"prominent": 2, "soft": 1.5},
            "mark": {"freckles across the nose and cheekbones": 4},
        },
    },
    "mediterranean": {
        "weight": 6,
        "phrase": "smoldering Mediterranean beauty",
        "symmetry": "a strong, subtly asymmetric face",
        "expression": "a heavy-lidded, confident look",
        "makeup": "olive-toned skin, strong brows, nude lip",
        "bias": {
            "face_shape": {"oval": 3, "diamond": 2},
            "jaw": {"ordinary": 2, "wide": 1.5},
            "nose": {"straight": 1.5, "slightly broad": 1.5, "narrow": 2},
            "mouth": {"full lips": 2.5, "wide": 1.5},
            "brows": {"heavy": 3, "thick": 2},
            "eye_shape": {"siren": 2, "almond-shaped": 2, "hooded": 1.5},
            "cheekbones": {"prominent": 3, "high": 2},
        },
    },
    "nordic": {
        "weight": 5,
        "phrase": "cool Nordic ice-queen beauty",
        "symmetry": "near-perfect symmetry, pale and cool",
        "expression": "a cool, level gaze",
        "makeup": "matte pale skin, minimal liner, bare lip",
        "bias": {
            "face_shape": {"long": 2, "oval": 2, "rectangular": 2},
            "jaw": {"tapered": 2, "ordinary": 1.5},
            "nose": {"narrow": 3, "straight": 2},
            "mouth": {"thin": 2, "even, medium": 1.5},
            "brows": {"straight": 2, "light": 1.5},
            "eye_shape": {"hooded": 2, "almond-shaped": 1.5},
            "cheekbones": {"high": 3, "flat": 1.5},
        },
    },
    "black_american": {
        "weight": 7,
        "phrase": "magnetic Black American beauty",
        "symmetry": "a striking, slightly asymmetric face",
        "expression": "a warm but self-possessed look",
        "makeup": "glossy skin, bold liner, deep nude lip",
        "bias": {
            "face_shape": {"oval": 2, "round": 2, "diamond": 1.5},
            "jaw": {"ordinary": 2, "wide": 1.5, "soft rounded": 1.5},
            "nose": {"slightly broad": 2, "upturned": 2, "narrow": 1.5},
            "mouth": {"full lips": 3, "wide": 1.5},
            "brows": {"thick": 3, "heavy": 1.5},
            "eye_shape": {"hooded": 2, "almond-shaped": 2, "siren": 1.5},
            "cheekbones": {"prominent": 3, "high": 2},
        },
    },
    "east_asian": {
        "weight": 6,
        "phrase": "delicate East Asian beauty",
        "symmetry": "a soft, very symmetrical face",
        "expression": "a quiet, soft smile",
        "makeup": "porcelain skin, straight brows, peach lip",
        "bias": {
            "face_shape": {"oval": 3, "round": 2},
            "jaw": {"soft rounded": 3, "ordinary": 1.5},
            "nose": {"small isn't a nose": 0, "straight": 2, "button": 2},
            "mouth": {"small": 2.5, "full lips": 1.5},
            "brows": {"straight": 3},
            "eye_shape": {"almond-shaped": 3, "round": 1.5, "hooded": 1.5},
            "cheekbones": {"soft": 2, "prominent": 1.5},
        },
    },
    "south_asian": {
        "weight": 5,
        "phrase": "regal South Asian beauty",
        "symmetry": "a strong, symmetrical face",
        "expression": "a calm, regal gaze",
        "makeup": "warm skin, kohl liner, full lip",
        "bias": {
            "face_shape": {"oval": 3, "heart-shaped": 2},
            "jaw": {"ordinary": 2, "tapered": 1.5},
            "nose": {"narrow": 2, "straight": 2, "upturned": 1.5},
            "mouth": {"full lips": 3, "wide": 1.5},
            "brows": {"heavy": 2, "thick": 2},
            "eye_shape": {"almond-shaped": 4, "doe": 1.5},
            "cheekbones": {"high": 2, "prominent": 2},
        },
    },
    "latina": {
        "weight": 6,
        "phrase": "warm, magnetic Latina beauty",
        "symmetry": "a natural, lively asymmetry",
        "expression": "a bright, confident smile",
        "makeup": "warm bronzer, glossed lips, soft liner",
        "bias": {
            "face_shape": {"oval": 2, "round": 2},
            "jaw": {"ordinary": 2, "soft rounded": 1.5},
            "nose": {"upturned": 2, "narrow": 1.5, "straight": 1.5},
            "mouth": {"full lips": 3, "wide": 1.5},
            "brows": {"arched": 3, "thick": 1.5},
            "eye_shape": {"almond-shaped": 3, "doe": 1.5},
            "cheekbones": {"prominent": 2, "sculpted": 1.5},
        },
    },
    "quirky": {
        "weight": 5,
        "phrase": "striking, offbeat beauty with a gap-toothed smile",
        "symmetry": "a charmingly uneven face",
        "expression": "a wide, gap-toothed grin",
        "makeup": "bare skin, freckles, tinted lip",
        "bias": {
            "face_shape": {"round": 3, "oval": 2},
            "jaw": {"soft rounded": 2, "ordinary": 1.5},
            "nose": {"upturned": 3, "slightly broad": 2},
            "mouth": {"wide": 4, "full lips": 1.5},
            "brows": {"thick": 2, "straight": 1.5},
            "eye_shape": {"round": 3, "doe": 2},
            "cheekbones": {"prominent": 2, "soft": 1.5},
            "mark": {"freckles across the nose and cheekbones": 3},
        },
    },
    "strong_boned": {
        "weight": 5,
        "phrase": "sculptural, strong-boned beauty",
        "symmetry": "a bold, asymmetric face",
        "expression": "a direct, unsmiling look",
        "makeup": "contoured matte skin, strong brow, bare lip",
        "bias": {
            "face_shape": {"square": 3, "diamond": 3, "rectangular": 2},
            "jaw": {"wide": 4},
            "nose": {"straight": 2, "slightly broad": 1.5, "narrow": 1.5},
            "mouth": {"wide": 2.5, "thin": 1.5},
            "brows": {"heavy": 2, "straight": 2},
            "eye_shape": {"hooded": 2, "siren": 1.5},
            "cheekbones": {"sculpted": 3, "high": 2, "flat": 1.5},
        },
    },
    "regal": {
        "weight": 5,
        "phrase": "regal, classic beauty",
        "symmetry": "a very symmetrical, composed face",
        "expression": "a composed, level look",
        "makeup": "satin skin, defined brow, muted lip",
        "bias": {
            "face_shape": {"oval": 4, "long": 1.5},
            "jaw": {"ordinary": 2, "soft rounded": 1.5},
            "nose": {"straight": 3, "narrow": 2},
            "mouth": {"even, medium": 2, "full lips": 1.5},
            "brows": {"arched": 2, "straight": 1.5},
            "eye_shape": {"almond-shaped": 2, "hooded": 1.5},
            "cheekbones": {"high": 2, "prominent": 1.5},
        },
    },
    "tomboy_pretty": {
        "weight": 4,
        "phrase": "easy, tomboy-pretty beauty",
        "symmetry": "a natural, unaffected face",
        "expression": "a lopsided grin",
        "makeup": "bare skin, brushed brows, no visible makeup",
        "bias": {
            "face_shape": {"square": 2, "rectangular": 2, "oval": 1.5},
            "jaw": {"wide": 2, "ordinary": 2},
            "nose": {"straight": 2, "slightly broad": 1.5},
            "mouth": {"wide": 3, "even, medium": 1.5},
            "brows": {"straight": 3, "thick": 1.5},
            "eye_shape": {"almond-shaped": 2, "hooded": 1.5},
            "cheekbones": {"prominent": 2, "flat": 1.5},
        },
    },
}

VALUES = tuple(TYPES)


def draw(rng) -> str:
    names = list(TYPES)
    return rng.choices(names, weights=[TYPES[n]["weight"] for n in names], k=1)[0]


def phrase(kind: str) -> str:
    return TYPES[kind]["phrase"]


def bias(kind: str, axis: str, value: str) -> float:
    return float(TYPES.get(kind, {}).get("bias", {}).get(axis, {}).get(value, 1.0))


def symmetries() -> List[str]:
    return sorted({item["symmetry"] for item in TYPES.values()})
