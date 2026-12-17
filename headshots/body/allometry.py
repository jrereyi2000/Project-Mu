"""Allometry: stature and the categorical axes solve into one measured body.

Every segment is derived from the pelvis and the shoulder girdle outward, so a
change anywhere is answered by the neighbours rather than left as a floating
part: chest volume integrates on the ribcage, the waist on ribcage and hips,
the hips on glute and thigh, the calf on the ankle, the muscle on girth. The
curve profile's gains enter here as multipliers and are clamped by
``constraints``.

Pure: no randomness except the two sampling helpers, which take the caller's rng.
"""
from __future__ import annotations

from typing import Dict

from . import tables

#: multipliers by level, kept here so the solver reads as arithmetic
SHOULDER = {"very_narrow": 0.90, "narrow": 0.95, "average": 1.0, "broad": 1.06,
            "very_broad": 1.12}
HIP = {"very_narrow": 0.92, "narrow": 0.96, "average": 1.0, "wide": 1.06,
       "very_wide": 1.12, "huge": 1.18, "colossal": 1.26}
RIBCAGE = {"narrow": 0.86, "average": 1.0, "broad": 1.12}
RIB_DEPTH = {"shallow": 0.58, "average": 0.68, "deep": 0.78}
WAIST_DEPTH = {"flat": 0.55, "average": 0.62, "deep": 0.70, "very_deep": 0.78}
ABDOMEN = {"sixpack": 0.92, "flat": 0.95, "faint_abs": 0.98, "soft_lower": 1.03,
           "pooch": 1.05, "rounded": 1.08, "protruding": 1.12, "apron": 1.16}
FLANKS = {"none": 1.0, "slight": 1.01, "moderate": 1.03, "pronounced": 1.05}
HIP_SHAPE = {"v": 0.97, "square": 1.0, "diamond": 1.02, "rounded": 1.03,
             "heart": 1.02, "shelf": 1.02, "saddlebag": 1.04}
PROJECTION = {"flat": 0.52, "slight": 0.60, "moderate": 0.66, "strong": 0.72,
              "shelf": 0.78, "extreme": 0.84}
GLUTE = {"very_small": 0.86, "small": 0.92, "moderate": 1.0, "full": 1.06,
         "large": 1.12, "very_large": 1.18, "massive": 1.24, "colossal": 1.32}
THIGH = {"slender": 0.90, "average": 1.0, "full": 1.07, "thick": 1.14,
         "very_heavy": 1.20, "colossal": 1.28}
THIGH_DEPTH = {"slim": 0.82, "average": 0.90, "deep": 0.97, "heavy": 1.02}
THIGH_MUSCLE = {"soft": 0.97, "light": 0.99, "athletic": 1.02, "muscular": 1.05,
                "very_muscular": 1.08}
MUSCLE = {"very_low": 0.92, "low": 0.96, "average": 1.0, "above_average": 1.04,
          "high": 1.08, "very_high": 1.12}
CALF = {"very_slim": 0.86, "slim": 0.92, "average": 1.0, "full": 1.07,
        "thick": 1.13, "very_thick": 1.18}
ANKLE = {"slim": 0.88, "average": 1.0, "thick": 1.10, "bony": 0.94,
         "very_thick": 1.18}
LEG = {"extreme": 0.525, "very_long": 0.505, "long": 0.490, "balanced": 0.470,
       "long_torso": 0.445, "compact": 0.425}
NECK = {"slender": 0.86, "average": 1.0, "thick": 1.10, "muscular": 1.16}
UPPER_ARM = {"very_slim": 0.86, "slender": 0.92, "average": 1.0, "full": 1.07,
             "heavy": 1.13, "very_heavy": 1.18, "muscular": 1.10}
FOREARM = {"slim": 0.88, "average": 1.0, "full": 1.06, "muscular": 1.10, "thick": 1.14}
HAND = {"small_slender": 0.92, "small_broad": 0.98, "average_slender": 0.97,
        "average": 1.0, "long_fingered": 1.06, "broad": 1.08, "thick_strong": 1.10}
FOOT = {"narrow_slim": 0.93, "average": 0.99, "wide_slim": 1.02,
        "average_thick": 1.03, "wide_thick": 1.08, "squared": 1.05}

FEMALE_BONE, MALE_BONE = 0.97, 1.03


def _get(profile: dict, block: str, key: str, default: str) -> str:
    return str((profile.get(block) or {}).get(key) or default)


def _num(profile: dict, block: str, key: str, default: float) -> float:
    try:
        return float((profile.get(block) or {}).get(key))
    except (TypeError, ValueError):
        return default


def height_for(age: int, sex: str, rng) -> float:
    """Stature for an age and sex, sampled around the band mean."""
    band = tables.age_band(age)
    mean = tables.HEIGHT_MEAN[band][0 if sex == "female" else 1]
    value = rng.gauss(mean, tables.HEIGHT_SD)
    return round(max(tables.HEIGHT_BOUNDS[0], min(tables.HEIGHT_BOUNDS[1], value)), 1)


def body_fat_for(age: int, sex: str, rng) -> float:
    """Body-fat percentage for an age and sex, sampled around the band mean."""
    band = tables.age_band(age)
    mean = tables.BODY_FAT_MEAN[band][0 if sex == "female" else 1]
    value = rng.gauss(mean, tables.BODY_FAT_SD)
    return round(max(tables.BODY_FAT_BOUNDS[0], min(tables.BODY_FAT_BOUNDS[1], value)), 1)


def _perimeter(width: float, depth: float) -> float:
    """Ramanujan's ellipse perimeter, cm."""
    a, b = width / 2.0, depth / 2.0
    if a <= 0 or b <= 0:
        return 0.0
    return 3.14159 * (3 * (a + b) - ((3 * a + b) * (a + 3 * b)) ** 0.5)


def _damped(value: float, weight: float) -> float:
    """A gain of >1 applied at `weight` of its distance (2.0 at 0.35 -> 1.35)."""
    return 1.0 + (value - 1.0) * weight


def _eased(value: float, weight: float) -> float:
    """A gain of <1 applied at `weight` of its distance (0.5 at 0.55 -> 0.725)."""
    return 1.0 - (1.0 - value) * weight


def _cup_for(diff_in: float) -> str:
    """The nearest cup letter to a bust-underbust difference in inches."""
    best, best_gap = "AA", 99.0
    for key, offset in tables.BUST_OFFSET.items():
        gap = abs(offset - diff_in)
        if gap < best_gap:
            best, best_gap = key, gap
    return best


#: the human cross-section is not an ellipse; these lift a computed perimeter
#: the human cross-section is not an ellipse; these lift a computed perimeter
#: onto a real girth without faking the breadth
FORM = {"waist": 1.10, "hip": 1.10, "chest": 1.05, "thigh": 1.06, "calf": 1.08}


def girths(m: dict) -> dict:
    """Every girth and its inches, from the stored widths; safe to re-run after a repair."""
    def inches(cm: float) -> float:
        return round(cm / 2.54, 2)

    m["waist_cm"] = round(_perimeter(m["waist_width_cm"], m["waist_depth_cm"]) * FORM["waist"], 1)
    m["hip_cm"] = round(_perimeter(m["hip_width_cm"], m["glute_depth_cm"]) * FORM["hip"], 1)
    m["high_hip_cm"] = round(m["hip_cm"] * 0.94, 1)
    m["thigh_cm"] = round(_perimeter(m["thigh_width_cm"], m["thigh_depth_cm"]) * FORM["thigh"], 1)
    m["knee_cm"] = round(_perimeter(m["knee_width_cm"], m["knee_width_cm"] * 0.86), 1)
    m["calf_cm"] = round(_perimeter(m["calf_width_cm"], m["calf_width_cm"] * 0.86) * FORM["calf"], 1)
    m["ankle_cm"] = round(_perimeter(m["ankle_width_cm"], m["ankle_width_cm"] * 0.90), 1)
    for key in ("waist", "hip", "high_hip", "thigh", "knee", "calf", "ankle"):
        m[f"{key}_in"] = inches(m[f"{key}_cm"])
    return m


def ratios_for(m: dict) -> dict:
    """Girth ratios, recomputed with the girths they belong to."""
    waist, hip = float(m.get("waist_cm") or 0), float(m.get("hip_cm") or 0)
    under, bust = float(m.get("underbust_cm") or 0), float(m.get("bust_cm") or 0)
    shoulder, thigh = float(m.get("shoulder_cm") or 0), float(m.get("thigh_cm") or 0)
    calf, ankle = float(m.get("calf_cm") or 0), float(m.get("ankle_cm") or 0)
    return {
        "whr": round(waist / hip, 3) if hip else 0.0,
        "bust_waist": round(bust / waist, 3) if waist else 0.0,
        "waist_underbust": round(waist / under, 3) if under else 0.0,
        "hip_shoulder": round(hip / shoulder, 3) if shoulder else 0.0,
        "thigh_hip": round(thigh / hip, 3) if hip else 0.0,
        "calf_ankle": round(calf / ankle, 3) if ankle else 0.0,
        "bust_underbust": round(bust / under, 3) if under else 0.0,
    }


def details_for(profile: dict, *, h, weight, bmi, underbust_cm, bust_cm, band_in, cup,
                shoulder_cm, inseam_cm, upper_arm_w, forearm_w, bone, neck_w, hand_cm,
                foot_cm, ribcage_w, ribcage_d, waist_w, waist_d, hip_w_cm, glute_d,
                thigh_w, thigh_d, knee_w, calf_w, ankle_w) -> dict:
    """The measurement block, with its widths first and every girth computed off them."""
    m = {
        "height_cm": round(h, 1),
        "weight_kg": round(weight, 1),
        "bmi": round(bmi, 1),
        "underbust_cm": round(underbust_cm, 1),
        "underbust_in": round(underbust_cm / 2.54, 2),
        "bust_cm": round(bust_cm, 1),
        "bust_in": round(bust_cm / 2.54, 2),
        "band_in": band_in,
        "cup": cup,
        "shoulder_cm": round(shoulder_cm, 1),
        "shoulder_in": round(shoulder_cm / 2.54, 2),
        "inseam_cm": round(inseam_cm, 1),
        "inseam_in": round(inseam_cm / 2.54, 2),
        "upper_arm_cm": round(upper_arm_w * 3.14159 * 0.90, 1),
        "forearm_cm": round(forearm_w * 3.14159 * 0.90, 1),
        "wrist_cm": round(bone, 1),
        "neck_cm": round(neck_w * 3.14159, 1),
        "hand_cm": round(hand_cm, 1),
        "foot_cm": round(foot_cm, 1),
        "ribcage_cm": round(_perimeter(ribcage_w, ribcage_d), 1),
        "waist_width_cm": round(waist_w, 1),
        "waist_depth_cm": round(waist_d, 1),
        "hip_width_cm": round(hip_w_cm, 1),
        "glute_depth_cm": round(glute_d, 1),
        "thigh_width_cm": round(thigh_w, 1),
        "thigh_depth_cm": round(thigh_d, 1),
        "knee_width_cm": round(knee_w, 1),
        "calf_width_cm": round(calf_w, 1),
        "calf_depth_cm": round(calf_w * 0.86, 1),
        "ankle_width_cm": round(ankle_w, 1),
        "ribcage_cm_width": round(ribcage_w, 1),
    }
    girths(m)
    m["ratios"] = ratios_for(m)
    m.update({key: m["ratios"][key] for key in ("whr", "bust_waist", "waist_underbust")})
    return m


def derive(profile: dict) -> dict:
    """Solve the measurements of a drawn profile and clamp the parts to anatomy."""
    sex = (profile.get("meta") or {}).get("sex", "female")
    female = sex == "female"
    gains = ((profile.get("stylization") or {}).get("gains") or {})
    gain = lambda name: float(gains.get(name, 1.0))  # noqa: E731

    h = float(_num(profile, "stature", "height_cm", 164.0))
    frame = profile.get("frame") or {}
    regions = profile.get("regions") or {}
    comp = profile.get("composition") or {}
    robust = str(frame.get("robusticity") or "medium")
    bone = tables.FRAME_WRIST.get(robust, tables.FRAME_WRIST["medium"]) * (h / 164.0) ** 0.5
    sex_bone = 1.0 if female else 1.04

    shoulder_w = (tables.FRAME_SHOULDER.get(robust, tables.FRAME_SHOULDER["medium"]) * h
                  * SHOULDER.get(str(frame.get("shoulder_width") or "average"), 1.0)
                  * sex_bone * _eased(gain("shoulder"), 0.45))
    ribcage_w = shoulder_w * 0.70 * RIBCAGE.get(str(frame.get("ribcage_width") or "average"), 1.0)
    ribcage_d = ribcage_w * RIB_DEPTH.get(str(frame.get("ribcage_depth") or "average"), 0.74)
    underbust_cm = _perimeter(ribcage_w, ribcage_d) * FORM["chest"]

    pelvis_w = (tables.FRAME_PELVIS.get(robust, tables.FRAME_PELVIS["medium"]) * h * 1.22
                * (1.0 if female else tables.MALE_HIP_FACTOR)
                * HIP.get(str(regions.get("hip_width") or "average"), 1.0)
                * HIP_SHAPE.get(str(regions.get("hip_shape") or "rounded"), 1.0)
                * _damped(gain("hip"), 0.40))

    fat_pct = _num(profile, "composition", "fat_pct", 26.0 if female else 17.0)
    band = tables.age_band(int((profile.get("meta") or {}).get("age") or 25))
    fat_mean = tables.BODY_FAT_MEAN[band][0 if female else 1]
    fat_factor = 1.0 + (fat_pct - fat_mean) / 100.0 * 1.15
    abdomen = str(regions.get("abdomen") or "flat")
    flanks = str(regions.get("flanks") or "slight")
    waist_w = (tables.WAIST_FRACTION[sex][str(regions.get("waist_width") or "average")] * h * 0.90
               * _eased(gain("waist"), 0.62) * fat_factor
               * ABDOMEN.get(abdomen, 1.0) * FLANKS.get(flanks, 1.0))
    if not female:
        waist_w *= 0.86
    waist_d = waist_w * WAIST_DEPTH.get(str(regions.get("waist_depth") or "average"), 0.62)

    glute_size = GLUTE.get(str(regions.get("glute_size") or "moderate"), 1.0)
    projection = PROJECTION.get(str(regions.get("glute_projection") or "moderate"), 0.66)
    glute_d = pelvis_w * projection * _damped(glute_size, 0.60) * _damped(gain("glute"), 0.30)

    thigh_w = pelvis_w * 0.46 * THIGH.get(str(regions.get("thigh_outer") or "average"), 1.0) \
        * THIGH_MUSCLE.get(str(regions.get("thigh_muscle") or "light"), 1.0) * _damped(gain("thigh"), 0.30)
    thigh_d = thigh_w * THIGH_DEPTH.get(str(regions.get("thigh_depth") or "average"), 0.90)

    knee_w = thigh_w * 0.62
    calf_w = knee_w * 1.10 * CALF.get(str(regions.get("calf_size") or "average"), 1.0) * _damped(gain("calf"), 0.45)
    ankle_w = calf_w * 0.47 * ANKLE.get(str(regions.get("ankle") or "average"), 1.0)

    muscle = MUSCLE.get(str(comp.get("muscle_mass") or "average"), 1.0)
    upper_arm_w = ribcage_w * 0.135 * UPPER_ARM.get(str(regions.get("upper_arm") or "average"), 1.0) * muscle
    forearm_w = upper_arm_w * 0.80 * FOREARM.get(str(regions.get("forearm") or "average"), 1.0)
    neck_w = shoulder_w * 0.190 * NECK.get(str(regions.get("neck_thickness") or "average"), 1.0) * muscle

    leg_fraction = LEG.get(str(regions.get("leg_ratio") or "balanced"), 0.470)
    leg_fraction += 0.006 * max(0.0, float(gains.get("leg_sigma", 0.0)))
    inseam_cm = h * leg_fraction
    hand_cm = 17.2 * (h / 164.0) * HAND.get(str(frame.get("hand") or "average"), 1.0)
    foot_cm = 24.3 * (h / 164.0) * FOOT.get(str(frame.get("feet") or "average"), 1.0) * (1.0 if female else 1.06)

    cup = "\u2014"
    band_in = 0.0
    if female:
        cup_key = str(regions.get("bust_size") or "B")
        bust_cm = underbust_cm + tables.BUST_OFFSET.get(cup_key, 3.0) * 2.54 * _damped(gain("bust"), 0.72)
        band_in = round((underbust_cm / 2.54 + 4.0) / 2.0) * 2.0
    else:
        bust_cm = underbust_cm * 1.12

    # lean mass from stature/frame/muscle, fat mass at the drawn percentage, plus
    # the extra supported tissue the curve gains add
    lean_index = (17.5 if female else 21.5) * (0.94 + muscle * 0.08)
    lean_index *= 0.94 if robust in ("petite", "small") else 1.06 if robust in ("large", "xlarge") else 1.0
    lean_kg = lean_index * (h / 100.0) ** 2
    weight = lean_kg + lean_kg * fat_pct / max(1.0, 100.0 - fat_pct)
    weight += max(0.0, bust_cm - underbust_cm) * 0.22 + max(0.0, _perimeter(pelvis_w, glute_d) - 100.0) * 0.30
    bmi = weight / (h / 100.0) ** 2

    def clamp(value: float, low: float, high: float) -> float:
        return round(max(low, min(high, value)), 2)

    waist_w = clamp(waist_w, 0.058 * h, 0.30 * h)
    pelvis_w = clamp(pelvis_w, 0.19 * h, 0.38 * h)
    glute_d = clamp(glute_d, 0.10 * h, 0.36 * h)
    thigh_w = clamp(thigh_w, 0.09 * h, 0.22 * h)
    calf_w = clamp(calf_w, 0.038 * h, 0.115 * h)
    ankle_w = clamp(ankle_w, 0.020 * h, 0.065 * h)
    bust_cm = clamp(bust_cm, underbust_cm * 1.0, 165.0)
    underbust_cm = clamp(underbust_cm, 53.0, 132.0)
    weight = clamp(weight, 35.0, 250.0)
    bmi = weight / (h / 100.0) ** 2

    if female:
        cup = _cup_for((bust_cm - underbust_cm) / 2.54)
        band_in = round((underbust_cm / 2.54 + 4.0) / 2.0) * 2.0

    profile["measurements"] = details_for(
        profile, h=h, weight=weight, bmi=bmi, underbust_cm=underbust_cm, bust_cm=bust_cm,
        band_in=band_in, cup=cup, shoulder_cm=shoulder_w, inseam_cm=inseam_cm,
        upper_arm_w=upper_arm_w, forearm_w=forearm_w, bone=bone, neck_w=neck_w,
        hand_cm=hand_cm, foot_cm=foot_cm, ribcage_w=ribcage_w, ribcage_d=ribcage_d,
        waist_w=waist_w, waist_d=waist_d, hip_w_cm=pelvis_w, glute_d=glute_d,
        thigh_w=thigh_w, thigh_d=thigh_d, knee_w=knee_w, calf_w=calf_w, ankle_w=ankle_w)
    return profile
