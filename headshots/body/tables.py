"""Weighted body tables and fragment lookup.

The compiler draws only from these tables. Prose lives in ``fragments.json`` so
a censored builder can write code without rewriting the wording.
"""
from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Dict, Iterable, Mapping, Sequence, Tuple

ROOT = Path(__file__).resolve().parent
FRAGMENTS = json.loads((ROOT / "fragments.json").read_text(encoding="utf-8"))

AGE_BANDS = (
    (15, "14-15"),
    (17, "16-17"),
    (24, "18-24"),
    (39, "25-39"),
    (54, "40-54"),
    (80, "55-80"),
)

# Mean stature cm by band, female/male.
HEIGHT_MEAN = {
    "14-15": (158.0, 166.0),
    "16-17": (163.5, 174.0),
    "18-24": (164.0, 177.0),
    "25-39": (164.0, 177.0),
    "40-54": (163.0, 176.0),
    "55-80": (160.0, 173.0),
}
HEIGHT_SD = 7.0
HEIGHT_BOUNDS = (140.0, 215.0)

# Body-fat mean by band, female/male. Curve profile shifts this later.
BODY_FAT_MEAN = {
    "14-15": (23.0, 14.0),
    "16-17": (25.0, 15.0),
    "18-24": (27.0, 16.0),
    "25-39": (28.0, 18.0),
    "40-54": (31.0, 21.0),
    "55-80": (33.0, 22.0),
}
BODY_FAT_SD = 6.5
BODY_FAT_BOUNDS = (8.0, 68.0)

WEIGHTS: Dict[str, Dict[str, Dict[str, int]]] = {
    "female": {
        "frame": {"petite": 14, "small": 26, "medium": 34, "large": 20, "xlarge": 6},
        "silhouette": {"hourglass": 14, "figure8": 6, "pear": 12, "spoon": 7, "apple": 7,
                       "rectangle": 14, "inverted_triangle": 6, "top_heavy": 5,
                       "bottom_heavy": 8, "diamond": 4, "athletic_v": 8, "oval": 5,
                       "stacked": 4},
        "fat_distribution": {"even": 30, "gynoid": 28, "gluteofemoral": 18,
                             "central": 14, "trunk": 5, "peripheral": 5},
        "muscle_mass": {"very_low": 10, "low": 20, "average": 35, "above_average": 20,
                        "high": 10, "very_high": 5},
        "muscle_definition": {"smooth": 25, "slight": 30, "moderate": 22,
                              "high": 15, "extreme": 8},
        "shoulder_width": {"very_narrow": 8, "narrow": 22, "average": 35, "broad": 25,
                           "very_broad": 10},
        "shoulder_shape": {"steep": 12, "sloped": 28, "squared": 30, "rounded": 20,
                           "shelf": 10},
        "ribcage_width": {"narrow": 20, "average": 45, "broad": 35},
        "ribcage_depth": {"shallow": 30, "average": 45, "deep": 25},
        "rib_flare": {"none": 70, "flared": 30},
        "waist_height": {"high": 20, "average": 55, "low": 25},
        "waist_width": {"nano": 2, "micro": 3, "tiny": 5, "very_narrow": 10,
                        "narrow": 22, "average": 30, "wide": 18, "very_wide": 10},
        "waist_depth": {"flat": 25, "average": 45, "deep": 22, "very_deep": 8},
        "waist_shape": {"cinched": 18, "defined": 25, "straight": 22, "soft": 20,
                        "thick": 10, "high": 5},
        "abdomen": {"flat": 20, "faint_abs": 10, "soft_lower": 20, "pooch": 15,
                    "rounded": 15, "protruding": 12, "apron": 5, "sixpack": 3},
        "flanks": {"none": 25, "slight": 30, "moderate": 25, "pronounced": 20},
        "hip_width": {"very_narrow": 8, "narrow": 17, "average": 30, "wide": 25,
                      "very_wide": 15, "huge": 4, "colossal": 1},
        "hip_shape": {"rounded": 25, "square": 18, "heart": 12, "shelf": 10,
                      "diamond": 8, "v": 10, "saddlebag": 17},
        "hip_dips": {"none": 45, "slight": 25, "moderate": 20, "pronounced": 10},
        "saddlebags": {"none": 25, "slight": 25, "moderate": 28, "pronounced": 22},
        "iliac_crest": {"hidden": 40, "palpable": 35, "visible": 18, "bony": 7},
        "glute_size": {"very_small": 6, "small": 14, "moderate": 25, "full": 28,
                       "large": 15, "very_large": 7, "massive": 2, "colossal": 1},
        "glute_projection": {"flat": 8, "slight": 18, "moderate": 28, "strong": 23,
                             "shelf": 12, "extreme": 5, "colossal": 2},
        "glute_shape": {"round": 25, "square": 18, "heart": 15, "v": 10, "a": 12,
                        "shelf": 12, "low_wide": 8},
        "glute_lift": {"high": 25, "natural": 45, "low": 25, "very_low": 5},
        "glute_fold": {"high": 15, "mid": 40, "low": 30, "deep": 10, "shallow": 5},
        "thigh_outer": {"slender": 14, "average": 26, "full": 26, "thick": 18,
                        "very_heavy": 9, "colossal": 2},
        "thigh_inner": {"gap": 15, "just_touching": 24, "touching": 26,
                        "overlapping": 18, "very_full": 9, "colossal": 2},
        "thigh_depth": {"slim": 20, "average": 40, "deep": 25, "heavy": 15},
        "thigh_muscle": {"soft": 25, "light": 30, "athletic": 25, "muscular": 15,
                         "very_muscular": 5},
        "knee": {"bony": 15, "average": 45, "padded": 25, "thick": 15},
        "calf_size": {"very_slim": 12, "slim": 20, "average": 30, "full": 20,
                      "thick": 15, "very_thick": 3},
        "calf_shape": {"straight": 25, "diamond": 20, "high_insertion": 20,
                       "low_insertion": 20, "curved": 10, "defined": 5},
        "ankle": {"slim": 25, "average": 35, "thick": 25, "bony": 10, "very_thick": 5},
        "upper_arm": {"very_slim": 10, "slender": 20, "average": 30, "full": 20,
                      "heavy": 12, "very_heavy": 5, "muscular": 3},
        "arm_softness": {"toned": 20, "soft": 35, "batwing": 20, "hanging": 10,
                         "very_soft": 10, "defined": 5},
        "deltoid": {"small": 20, "rounded": 25, "average": 25, "defined": 20,
                    "capped": 10},
        "forearm": {"slim": 25, "average": 35, "full": 20, "muscular": 15, "thick": 5},
        "wrist": {"delicate": 20, "average": 40, "thick": 30, "bony": 10},
        "neck_length": {"short": 20, "average": 50, "long": 30},
        "neck_thickness": {"slender": 25, "average": 35, "thick": 25, "muscular": 15},
        "trapezius": {"sloped": 30, "average": 40, "straight": 20, "strong": 10},
        "hands": {"small_slender": 15, "small_broad": 10, "average_slender": 25,
                  "average": 25, "long_fingered": 12, "broad": 8, "thick_strong": 5},
        "feet": {"narrow_slim": 20, "average": 35, "wide_slim": 15,
                 "average_thick": 15, "wide_thick": 10, "squared": 5},
        "bust_size": {"AA": 6, "A": 20, "B": 24, "C": 24, "D": 16, "DD": 7,
                      "E": 2.0, "F": 0.6, "G": 0.25, "H": 0.1, "I": 0.03,
                      "J": 0.01, "K": 0.006, "L": 0.003, "M": 0.002, "N": 0.001,
                      "O": 0.02, "P": 0.015, "Q": 0.012, "R": 0.009, "S": 0.007,
                      "T": 0.005, "U": 0.004, "V": 0.003, "W": 0.002,
                      "X": 0.0015, "Y": 0.001, "Z": 0.0008, "ZZ": 0.0005,
                      "ZZZ": 0.0003},
        "bust_shape": {"round": 25, "teardrop": 25, "bell": 12, "conical": 10,
                       "shallow": 10, "pendulous": 8, "tubular": 5, "asymmetric": 5},
        "bust_projection": {"low": 15, "moderate": 35, "high": 35, "very_high": 15},
        "bust_fullness": {"upper": 20, "lower": 35, "even": 25, "wide_set": 10,
                          "close_set": 10},
        "bust_placement": {"high": 15, "natural": 50, "settled": 25, "very_low": 10},
        "leg_ratio": {"very_long": 12, "long": 23, "balanced": 35, "long_torso": 20,
                      "compact": 10, "extreme": 2},
        "arm_length": {"short": 15, "average": 55, "long": 30},
        "posture_lordosis": {"flat": 20, "neutral": 50, "deep": 25, "extreme": 5},
        "shoulder_posture": {"squared": 20, "neutral": 55, "rolled": 25},
        "body_hair": {"smooth": 18, "fine": 27, "natural": 30, "hairy": 18,
                      "very_hairy": 7},
        "skin_laxity": {"firm": 30, "average": 40, "loose": 22, "very_loose": 8},
        "cellulite": {"none": 25, "mild": 30, "moderate": 30, "strong": 15},
        "striae": {"none": 35, "few": 30, "many": 25, "heavy": 10},
        "veins": {"none": 35, "faint": 30, "visible": 25, "varicose": 10},
        "scars": {"none": 55, "few": 25, "visible": 15, "surgical": 5},
        "nevi": {"none": 20, "few": 45, "many": 25, "prominent": 10},
        "freckles": {"none": 55, "shoulders": 20, "arms": 15, "body": 10},
        "asymmetry": {"low": 25, "natural": 50, "notable": 20, "strong": 5},
    },
    "male": {
        "frame": {"petite": 6, "small": 18, "medium": 36, "large": 30, "xlarge": 10},
        "silhouette": {"rectangle": 22, "athletic_v": 26, "top_heavy": 14,
                       "inverted_triangle": 14, "oval": 12, "diamond": 6,
                       "apple": 6},
        "fat_distribution": {"even": 30, "central": 35, "trunk": 15, "peripheral": 10,
                             "gynoid": 6, "gluteofemoral": 4},
        "muscle_mass": {"very_low": 6, "low": 14, "average": 30, "above_average": 26,
                        "high": 18, "very_high": 6},
        "muscle_definition": {"smooth": 20, "slight": 25, "moderate": 25, "high": 20,
                              "extreme": 10},
        "shoulder_width": {"very_narrow": 4, "narrow": 14, "average": 30, "broad": 36,
                           "very_broad": 16},
        "shoulder_shape": {"steep": 8, "sloped": 20, "squared": 38, "rounded": 24,
                           "shelf": 10},
        "ribcage_width": {"narrow": 15, "average": 40, "broad": 45},
        "ribcage_depth": {"shallow": 25, "average": 45, "deep": 30},
        "rib_flare": {"none": 65, "flared": 35},
        "waist_height": {"high": 22, "average": 55, "low": 23},
        "waist_width": {"very_narrow": 8, "narrow": 20, "average": 32, "wide": 28,
                        "very_wide": 12},
        "waist_depth": {"flat": 22, "average": 45, "deep": 25, "very_deep": 8},
        "waist_shape": {"cinched": 8, "defined": 18, "straight": 38, "soft": 20,
                        "thick": 12, "high": 4},
        "abdomen": {"flat": 18, "faint_abs": 16, "soft_lower": 18, "pooch": 12,
                    "rounded": 16, "protruding": 12, "apron": 4, "sixpack": 4},
        "flanks": {"none": 20, "slight": 30, "moderate": 30, "pronounced": 20},
        "hip_width": {"very_narrow": 14, "narrow": 28, "average": 36, "wide": 18,
                      "very_wide": 4},
        "hip_shape": {"rounded": 18, "square": 32, "heart": 8, "shelf": 18,
                      "diamond": 8, "v": 10, "saddlebag": 6},
        "hip_dips": {"none": 55, "slight": 25, "moderate": 15, "pronounced": 5},
        "saddlebags": {"none": 40, "slight": 30, "moderate": 22, "pronounced": 8},
        "iliac_crest": {"hidden": 35, "palpable": 35, "visible": 22, "bony": 8},
        "glute_size": {"very_small": 10, "small": 20, "moderate": 30, "full": 24,
                       "large": 12, "very_large": 3, "massive": 1},
        "glute_projection": {"flat": 14, "slight": 26, "moderate": 32, "strong": 20,
                             "shelf": 7, "extreme": 1},
        "glute_shape": {"round": 22, "square": 26, "heart": 12, "v": 18, "a": 10,
                        "shelf": 8, "low_wide": 4},
        "glute_lift": {"high": 22, "natural": 50, "low": 23, "very_low": 5},
        "glute_fold": {"high": 20, "mid": 40, "low": 28, "deep": 8, "shallow": 4},
        "thigh_outer": {"slender": 18, "average": 32, "full": 26, "thick": 18,
                        "very_heavy": 6},
        "thigh_inner": {"gap": 25, "just_touching": 28, "touching": 24,
                        "overlapping": 18, "very_full": 5},
        "thigh_depth": {"slim": 18, "average": 38, "deep": 28, "heavy": 16},
        "thigh_muscle": {"soft": 18, "light": 24, "athletic": 30, "muscular": 22,
                         "very_muscular": 6},
        "knee": {"bony": 25, "average": 45, "padded": 18, "thick": 12},
        "calf_size": {"very_slim": 10, "slim": 20, "average": 30, "full": 22,
                      "thick": 15, "very_thick": 3},
        "calf_shape": {"straight": 25, "diamond": 18, "high_insertion": 22,
                       "low_insertion": 18, "curved": 10, "defined": 7},
        "ankle": {"slim": 22, "average": 35, "thick": 28, "bony": 10, "very_thick": 5},
        "upper_arm": {"very_slim": 6, "slender": 18, "average": 30, "full": 20,
                      "heavy": 10, "very_heavy": 4, "muscular": 12},
        "arm_softness": {"toned": 28, "soft": 30, "batwing": 12, "hanging": 8,
                         "very_soft": 7, "defined": 15},
        "deltoid": {"small": 6, "rounded": 20, "average": 30, "defined": 30,
                    "capped": 14},
        "forearm": {"slim": 16, "average": 32, "full": 22, "muscular": 24, "thick": 6},
        "wrist": {"delicate": 8, "average": 28, "thick": 38, "bony": 26},
        "neck_length": {"short": 25, "average": 50, "long": 25},
        "neck_thickness": {"slender": 10, "average": 30, "thick": 38, "muscular": 22},
        "trapezius": {"sloped": 18, "average": 32, "straight": 28, "strong": 22},
        "hands": {"small_slender": 8, "small_broad": 10, "average_slender": 18,
                  "average": 28, "long_fingered": 14, "broad": 14, "thick_strong": 8},
        "feet": {"narrow_slim": 10, "average": 32, "wide_slim": 12,
                 "average_thick": 24, "wide_thick": 14, "squared": 8},
        "leg_ratio": {"very_long": 8, "long": 20, "balanced": 37, "long_torso": 24,
                      "compact": 11},
        "arm_length": {"short": 10, "average": 55, "long": 35},
        "posture_lordosis": {"flat": 18, "neutral": 52, "deep": 25, "extreme": 5},
        "shoulder_posture": {"squared": 25, "neutral": 50, "rolled": 25},
        "body_hair": {"smooth": 6, "fine": 18, "natural": 34, "hairy": 28,
                      "very_hairy": 14},
        "skin_laxity": {"firm": 32, "average": 40, "loose": 20, "very_loose": 8},
        "cellulite": {"none": 45, "mild": 30, "moderate": 18, "strong": 7},
        "striae": {"none": 40, "few": 30, "many": 22, "heavy": 8},
        "veins": {"none": 30, "faint": 30, "visible": 30, "varicose": 10},
        "scars": {"none": 50, "few": 25, "visible": 18, "surgical": 7},
        "nevi": {"none": 18, "few": 45, "many": 27, "prominent": 10},
        "freckles": {"none": 60, "shoulders": 15, "arms": 15, "body": 10},
        "asymmetry": {"low": 22, "natural": 50, "notable": 22, "strong": 6},
    },
}

#: chest-underband difference in inches for each cup key
BUST_OFFSET = {
    "AA": 1.0, "A": 2.0, "B": 3.0, "C": 4.0, "D": 5.0, "DD": 6.0,
    "E": 7.0, "F": 8.0, "G": 9.0, "H": 10.0, "I": 11.0, "J": 12.0,
    "K": 13.0, "L": 14.0, "M": 15.0, "N": 16.0, "O": 17.0, "P": 18.0,
    "Q": 19.0, "R": 20.0, "S": 21.0, "T": 22.0, "U": 23.0, "V": 24.0,
    "W": 25.0, "X": 26.0, "Y": 27.0, "Z": 28.0, "ZZ": 32.0, "ZZZ": 36.0,
}

#: representative waist fraction of height by width key, adult female/male
WAIST_FRACTION = {
    "female": {"nano": 0.088, "micro": 0.103, "tiny": 0.118,
               "very_narrow": 0.132, "narrow": 0.152, "average": 0.170,
               "wide": 0.192, "very_wide": 0.220},
    "male": {"very_narrow": 0.160, "narrow": 0.178, "average": 0.196,
             "wide": 0.218, "very_wide": 0.246},
}

#: representative hip fraction of height for female; male hips are narrower
HIP_FRACTION = {"very_narrow": 0.156, "narrow": 0.170, "average": 0.186,
                "wide": 0.204, "very_wide": 0.225, "huge": 0.245,
                "colossal": 0.265}
MALE_HIP_FACTOR = 0.93

FRAME_WRIST = {"petite": 14.0, "small": 15.0, "medium": 16.2, "large": 17.4,
               "xlarge": 18.6}  # cm wrist circumference
FRAME_SHOULDER = {"petite": 0.205, "small": 0.222, "medium": 0.240,
                  "large": 0.257, "xlarge": 0.272}  # bideltoid / height
FRAME_PELVIS = {"petite": 0.150, "small": 0.160, "medium": 0.170,
                "large": 0.180, "xlarge": 0.190}  # bicristal / height

ORDER_AXES = tuple(WEIGHTS["female"])

AXIS_VALUES = {
    sex: {axis: tuple(values) for axis, values in axes.items()}
    for sex, axes in WEIGHTS.items()
}


def age_band(age: int) -> str:
    for top, band in AGE_BANDS:
        if age <= top:
            return band
    return AGE_BANDS[-1][1]


def weighted(rng: random.Random, pairs: Mapping[str, float]) -> str:
    names = list(pairs)
    weights = [max(0.0, float(pairs[name])) for name in names]
    return rng.choices(names, weights=weights, k=1)[0]


def draw(axis: str, sex: str, rng: random.Random) -> str:
    try:
        table = WEIGHTS[sex][axis]
    except KeyError as exc:
        raise KeyError(f"no body table {axis!r} for sex {sex!r}") from exc
    return weighted(rng, table)


def frag(axis: str, value: str) -> str:
    try:
        return FRAGMENTS["axes" if False else axis][value]
    except KeyError:
        try:
            return FRAGMENTS[axis][value]
        except KeyError as exc:
            raise KeyError(f"no fragment for {axis}={value}") from exc


def text(axis: str) -> str:
    return FRAGMENTS[axis]


def allowed(axis: str, sex: str) -> Sequence[str]:
    return AXIS_VALUES[sex].get(axis, ())


def fragment_axes(sex: str) -> Iterable[str]:
    for axis in WEIGHTS[sex]:
        yield axis
