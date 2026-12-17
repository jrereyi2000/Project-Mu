"""Hard anatomy limits, continuity couplings and the coherence score.

One module owns every numeric limit so no bound lives in prose and the solver,
the validator and the tests cannot drift apart. Measurements are in inches
(``*_in``), centimetres (``*_cm``) or kilograms; widths are cm.

``validate`` reports human-readable violations (empty list = pass).
``repair`` is the nearest-feasible clamp, returning the repaired profile and the
list of repairs applied. ``coherence`` folds the same violations into 0..1.
"""
from __future__ import annotations

from typing import Dict, List, Tuple

from . import tables

#: absolute measurement bounds. A body outside these is not renderable as one
#: photograph, whatever the curve profile asks for.
HARD_IN = {
    "bust_in": (23.0, 65.0),
    "underbust_in": (21.0, 52.0),
    "waist_in": (14.0, 58.0),
    "high_hip_in": (26.0, 72.0),
    "hip_in": (28.0, 75.0),
    "shoulder_in": (10.5, 22.5),
    "inseam_in": (24.0, 42.0),
}
HARD_KG = {"weight_kg": (35.0, 250.0)}
HARD_BMI = {"bmi": (13.0, 60.0)}

#: width bands in cm, keyed by the narrower part of the pair
WIDTH_CM = {
    "waist_width_cm": (8.0, 38.0),
    "hip_width_cm": (22.0, 52.0),
    "glute_depth_cm": (11.0, 46.0),
    "thigh_width_cm": (9.0, 34.0),
    "knee_width_cm": (7.0, 22.0),
    "calf_width_cm": (6.5, 20.0),
    "ankle_width_cm": (3.2, 10.0),
    "shoulder_cm": (24.0, 58.0),
    "ribcage_cm_width": (15.0, 42.0),
}

#: adjacent-segment continuity, as width ratios (lower..upper)
COUPLING = {
    # waist against hip circumference, and against the bust
    "waist_hip": (0.28, 0.95),
    # shoulder-like vs hip: hips never narrow below most of the shoulders minus
    # the female pelvic allowance, and never swamp the frame
    "hip_shoulder": (0.72, 1.62),  # hip width against shoulder width
    # a rear cannot project more than the hip it sits on, nor hang flat
    "glute_hip": (0.30, 0.72),
    # thighs cannot be wider than the hips they hang from
    "thigh_hip": (0.34, 0.66),
    "knee_thigh": (0.34, 0.72),
    "calf_knee": (0.52, 0.98),
    "ankle_calf": (0.38, 0.80),
    "bust_underbust": (1.02, 2.60),
    "bust_waist": (0.95, 5.00),
    "hip_bust": (0.55, 1.80),
    "shoulder_hip_width": (0.58, 2.40),
}

#: body-mass sanity against stature: BMI by age band, plus the curve allowance
BMI_BY_BAND = {
    "14-15": (14.5, 30.0),
    "16-17": (15.5, 33.0),
    "18-24": (15.0, 38.0),
    "25-39": (15.5, 40.0),
    "40-54": (16.5, 44.0),
    "55-80": (17.0, 46.0),
}

#: coupling of the categorical axes: a pair that cannot coexist coherently
INCOHERENT_PAIRS = (
    ("muscle_mass", "high", "muscle_definition", "smooth", "very muscular build with a smooth surface"),
    ("muscle_mass", "very_high", "muscle_definition", "smooth", "very muscular build with a smooth surface"),
    ("body_fat", None, "abdomen", "sixpack", "high body fat with a six-pack"),
    ("hip_width", "very_narrow", "hip_shape", "saddlebag", "narrow hips with a saddlebag shape"),
    ("bust_size", "A", "bust_projection", "very_high", "an A cup with very high projection"),
    ("stature", "short", "leg_ratio", "very_long", "a short frame with very long legs"),
    ("glute_size", "very_small", "glute_projection", "extreme", "a very small rear with extreme projection"),
)

#: coherence penalty per violation, by the family it comes from
PENALTY = {"hard": 0.20, "coupling": 0.10, "width": 0.10, "coherence": 0.06,
           "age": 0.05}


def _measure(profile: dict) -> dict:
    return profile.get("measurements") or {}


def _widths(profile: dict) -> Dict[str, float]:
    m = _measure(profile)
    return {key: float(m.get(key) or 0.0) for key in
            ("waist_width_cm", "hip_width_cm", "glute_depth_cm", "thigh_width_cm",
             "knee_width_cm", "calf_width_cm", "ankle_width_cm", "shoulder_cm",
             "ribcage_cm_width")}


def age_band_development(age: int) -> str:
    band = tables.age_band(age)
    return {"14-15": "Tanner 3-4", "16-17": "Tanner 4-5"}.get(band, "settled adult")


def age_band_menopause(age: int) -> str:
    if age >= 55:
        return "post"
    if age >= 40:
        return "peri"
    return "pre"


def _age_violations(profile: dict) -> List[str]:
    out: List[str] = []
    meta = profile.get("meta") or {}
    age = meta.get("age")
    band = meta.get("age_band")
    if not isinstance(age, int) or not 14 <= age <= 80:
        out.append(f"age {age!r} outside the 14-80 range")
        return out
    expected = tables.age_band(age)
    if band and band != expected:
        out.append(f"age_band {band!r} does not match age {age} (expected {expected!r})")
    development = meta.get("development")
    want = age_band_development(age)
    if development and development != want:
        out.append(f"development {development!r} does not match age {age} (expected {want!r})")
    menopause = meta.get("menopause")
    want_m = age_band_menopause(age)
    if menopause and menopause != want_m:
        out.append(f"menopause {menopause!r} does not match age {age} (expected {want_m!r})")
    if age <= 17 and meta.get("sex") == "female" and (profile.get("regions") or {}).get("bust_size"):
        if (profile.get("regions") or {}).get("bust_size") in ("N", "P"):
            out.append("an N or P cup on a teenager reads as adult augmentation")
    return out


def _hard(profile: dict) -> List[str]:
    out: List[str] = []
    m = _measure(profile)
    for key, (low, high) in HARD_IN.items():
        value = m.get(key)
        if value is None:
            continue
        value = float(value)
        if not low <= value <= high:
            out.append(f"{key} {value:.1f} outside {low:.0f}-{high:.0f} in")
    for key, (low, high) in HARD_KG.items():
        value = m.get(key)
        if value is not None and not low <= float(value) <= high:
            out.append(f"{key} {float(value):.0f} outside {low:.0f}-{high:.0f} kg")
    for key, (low, high) in HARD_BMI.items():
        value = m.get(key)
        if value is not None and not low <= float(value) <= high:
            out.append(f"bmi {float(value):.1f} outside {low:.0f}-{high:.0f}")
    height = (profile.get("stature") or {}).get("height_cm")
    if height is not None and not 140.0 <= float(height) <= 210.0:
        out.append(f"height {float(height):.0f} cm outside 140-210")
    for name, (low, high) in WIDTH_CM.items():
        value = _widths(profile).get(name)
        if value and not low <= value <= high:
            out.append(f"{name} width {value:.1f} cm outside {low:.0f}-{high:.0f}")
    return out


def _coupling(profile: dict) -> List[str]:
    out: List[str] = []
    w = _widths(profile)
    m = _measure(profile)

    def ratio(name: str, low: float, high: float, num: float, den: float, tolerance: float = 0.005) -> None:
        if not num or not den:
            return
        value = num / den
        if not low - tolerance <= value <= high + tolerance:
            out.append(f"{name} ratio {value:.2f} outside {low:.2f}-{high:.2f}")

    ratio("waist_hip", *COUPLING["waist_hip"], w["waist_width_cm"], w["hip_width_cm"])
    ratio("hip_shoulder", *COUPLING["hip_shoulder"], w["hip_width_cm"], w["shoulder_cm"])
    ratio("glute_hip", *COUPLING["glute_hip"], w["glute_depth_cm"], w["hip_width_cm"])
    ratio("thigh_hip", *COUPLING["thigh_hip"], w["thigh_width_cm"], w["hip_width_cm"])
    ratio("knee_thigh", *COUPLING["knee_thigh"], w["knee_width_cm"], w["thigh_width_cm"])
    ratio("calf_knee", *COUPLING["calf_knee"], w["calf_width_cm"], w["knee_width_cm"])
    ratio("ankle_calf", *COUPLING["ankle_calf"], w["ankle_width_cm"], w["calf_width_cm"])
    ratio("bust_underbust", *COUPLING["bust_underbust"], _f(m.get("bust_in")), _f(m.get("underbust_in")))
    ratio("bust_waist", *COUPLING["bust_waist"], _f(m.get("bust_in")), _f(m.get("waist_in")))
    ratio("hip_bust", *COUPLING["hip_bust"], _f(m.get("hip_in")), _f(m.get("bust_in")))
    ratio("shoulder_hip", *COUPLING["shoulder_hip_width"], w["shoulder_cm"], w["hip_width_cm"])
    return out


def _f(value) -> float:
    try:
        return float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _categorical(profile: dict) -> List[str]:
    out: List[str] = []
    regions = profile.get("regions") or {}
    comp = profile.get("composition") or {}
    kinds = {
        "body_fat": comp.get("fat_pct_band"),
        "stature": (profile.get("stature") or {}).get("band"),
        "hip_width": regions.get("hip_width"),
        "glute_size": regions.get("glute_size"),
        "bust_size": regions.get("bust_size"),
        "muscle_mass": comp.get("muscle_mass"),
    }
    for axis, level, partner, partner_level, message in INCOHERENT_PAIRS:
        current = kinds.get(axis)
        if current == level and regions.get(partner) == partner_level:
            out.append(message)
    band = (profile.get("meta") or {}).get("age_band")
    bmi = _f((profile.get("measurements") or {}).get("bmi"))
    if band and bmi:
        distance = float((profile.get("stylization") or {}).get("distance") or 0.0)
        low, high = BMI_BY_BAND.get(band, (13.0, 60.0))
        high += 34.0 * distance  # a curve profile carries more mass than its band allows
        if not low - 1.0 <= bmi <= high + 1.0:
            out.append(f"bmi {bmi:.1f} outside the {band} band {low:.0f}-{high:.0f}")
    return out


def validate(profile: dict) -> List[str]:
    """Human-readable violations; an empty list means the body is feasible."""
    out: List[str] = []
    out.extend(_age_violations(profile))
    out.extend(_hard(profile))
    out.extend(_coupling(profile))
    out.extend(_categorical(profile))
    return out


def _clamp(value: float, bounds: Tuple[float, float]) -> float:
    return max(bounds[0], min(bounds[1], value))


def repair(profile: dict) -> Tuple[dict, List[str]]:
    """Nearest-feasible clamp, in the widths the girths come from.

    Deterministic and bounded: absolute width and measurement bounds first, then
    three passes over the couplings (of which the last two only touch a width
    that is still out), then the bust ratios. Every change is named.
    """
    repairs: List[str] = []
    m = profile.setdefault("measurements", {})
    from . import allometry

    for key, (low, high) in WIDTH_CM.items():
        value = m.get(key)
        if value is None:
            continue
        fixed = _clamp(float(value), (low, high))
        if abs(fixed - float(value)) > 1e-6:
            repairs.append(f"{key} {float(value):.1f} -> {fixed:.1f} cm (hard width bound)")
            m[key] = round(fixed, 2)

    for _ in range(3):
        changed = False
        for narrow, wide, (low, high) in (
            ("waist_width_cm", "hip_width_cm", COUPLING["waist_hip"]),
            ("hip_width_cm", "shoulder_cm", COUPLING["hip_shoulder"]),
            ("glute_depth_cm", "hip_width_cm", COUPLING["glute_hip"]),
            ("thigh_width_cm", "hip_width_cm", COUPLING["thigh_hip"]),
            ("knee_width_cm", "thigh_width_cm", COUPLING["knee_thigh"]),
            ("calf_width_cm", "knee_width_cm", COUPLING["calf_knee"]),
            ("ankle_width_cm", "calf_width_cm", COUPLING["ankle_calf"]),
        ):
            a, b = m.get(narrow), m.get(wide)
            if not a or not b:
                continue
            value = float(a) / float(b)
            if value < low:
                target = float(b) * (low + 0.005)
            elif value > high:
                target = float(b) * (high - 0.005)
            else:
                continue
            if abs(target - float(a)) > 0.05:
                repairs.append(f"{narrow} {float(a):.1f} -> {target:.1f} cm ({narrow}/{wide} continuity)")
                m[narrow] = round(target, 2)
                changed = True
        if not changed:
            break

    # girth bounds act on the width each girth is built from, and a perimeter
    # is not linear in width, so this repeats until each girth is inside
    for _ in range(6):
        allometry.girths(m)
        moved = False
        for key, width_key, bounds in (
            ("waist_in", "waist_width_cm", HARD_IN["waist_in"]),
            ("hip_in", "hip_width_cm", HARD_IN["hip_in"]),
            ("high_hip_in", "hip_width_cm", HARD_IN["high_hip_in"]),
        ):
            value = float(m.get(key) or 0)
            width = float(m.get(width_key) or 0)
            if not value or not width:
                continue
            if bounds[0] - 1e-6 <= value <= bounds[1] + 1e-6:
                continue
            fixed = _clamp(value, bounds)
            fixed = fixed * (1.004 if fixed <= bounds[0] else 0.996)
            repairs.append(f"{key} {value:.1f} -> {fixed:.1f} in (hard girth bound, {width_key} scaled)")
            m[width_key] = round(width * (1.0 + (fixed - value) / value), 2)
            moved = True
        if not moved:
            break
    allometry.girths(m)
    for key, bounds in HARD_IN.items():
        if key in ("waist_in", "hip_in", "high_hip_in"):
            continue
        value = m.get(key)
        if value is None:
            continue
        fixed = _clamp(float(value), bounds)
        fixed = fixed * (1.004 if fixed <= bounds[0] else 0.996)
        if abs(fixed - float(value)) > 1e-6:
            repairs.append(f"{key} {float(value):.1f} -> {fixed:.1f} in (hard bound)")
            m[key] = round(fixed, 2)

    # the chest against its own underbust and against the hips, in girths
    for _ in range(3):
        allometry.girths(m)
        under = float(m.get("underbust_cm") or 0)
        hip = float(m.get("hip_cm") or 0)
        bust = float(m.get("bust_cm") or 0)
        low_u, high_u = COUPLING["bust_underbust"]
        low_h, high_h = COUPLING["hip_bust"]
        if not under or not bust or not hip:
            break
        waist = float(m.get("waist_cm") or 0)
        low_w, high_w = COUPLING["bust_waist"]
        low = max(under * low_u, hip / high_h, waist * low_w)
        high = min(under * high_u, hip / low_h, waist * high_w if waist else 1e9)
        if low > high:  # underbust and hip disagree; take the underbust's word
            low, high = under * low_u, under * high_u
        low *= 1.005
        high *= 0.995
        target = _clamp(bust, (low, high))
        if abs(target - bust) <= 0.05:
            break
        repairs.append(f"bust_cm {bust:.1f} -> {target:.1f} cm (bust ratio)")
        m["bust_cm"] = round(target, 1)
        m["bust_in"] = round(target / 2.54, 2)

    # age cues are derived, not drawn, so fill them if the caller left them out
    meta = profile.setdefault("meta", {})
    age = meta.get("age")
    if isinstance(age, int):
        meta.setdefault("age_band", tables.age_band(age))
        meta.setdefault("development", age_band_development(age))
        meta.setdefault("menopause", age_band_menopause(age))

    # categorical near-feasible moves
    regions = profile.setdefault("regions", {})
    distance = float((profile.get("stylization") or {}).get("distance") or 0.0)
    if distance >= 0.8 and regions.get("abdomen") == "apron":
        regions["abdomen"] = "rounded"
        repairs.append("abdomen apron -> rounded (a curve profile does not wear an apron)")
    if regions.get("hip_width") in ("very_narrow", "narrow") and regions.get("hip_shape") == "saddlebag":
        regions["hip_width"] = "average"
        repairs.append("hip_width raised for a saddlebag shape")
    cup = regions.get("bust_size")
    if cup in ("AA", "A") and regions.get("bust_projection") in ("high", "very_high"):
        regions["bust_projection"] = "moderate"
        repairs.append("bust_projection lowered for a small cup")

    # stature-relative BMI band, adjusting the weight it is read from
    band = (profile.get("meta") or {}).get("age_band")
    height = float((profile.get("stature") or {}).get("height_cm") or 0)
    weight = float(m.get("weight_kg") or 0)
    if band and height and weight:
        low, high = BMI_BY_BAND.get(band, (13.0, 60.0))
        high += 34.0 * distance
        bmi = weight / (height / 100.0) ** 2
        target_bmi = _clamp(bmi, (low, high))
        if abs(target_bmi - bmi) > 0.01:
            m["weight_kg"] = round(target_bmi * (height / 100.0) ** 2, 1)
            repairs.append(f"weight {weight:.1f} -> {m['weight_kg']:.1f} kg (BMI band)")
            m["bmi"] = round(target_bmi, 1)

    for key, bounds in HARD_KG.items():
        value = m.get(key)
        if value is not None:
            fixed = _clamp(float(value), bounds)
            if abs(fixed - float(value)) > 1e-6:
                repairs.append(f"{key} {float(value):.0f} -> {fixed:.0f} kg (hard bound)")
                m[key] = round(fixed, 1)
    for key, bounds in HARD_BMI.items():
        value = m.get(key)
        if value is not None:
            fixed = _clamp(float(value), bounds)
            if abs(fixed - float(value)) > 1e-6:
                repairs.append(f"{key} {float(value):.1f} -> {fixed:.1f} (hard bound)")
                m[key] = round(fixed, 2)

    allometry.girths(m)
    m["ratios"] = allometry.ratios_for(m)
    m.update({k: m["ratios"][k] for k in ("whr", "bust_waist", "waist_underbust")})
    return profile, repairs


def coherence(profile: dict) -> float:
    """0..1, folded from the same violations the validator reports."""
    score = 1.0
    for problem in validate(profile):
        if "outside" in problem or "hard bound" in problem:
            score -= PENALTY["hard"]
        elif "continuity" in problem or "ratio" in problem:
            score -= PENALTY["width"]
        elif "does not match age" in problem:
            score -= PENALTY["age"]
        elif " with " in problem or " without " in problem or "augmentation" in problem:
            score -= PENALTY["coherence"]
        else:
            score -= 0.04
    return round(max(0.0, min(1.0, score)), 3)
