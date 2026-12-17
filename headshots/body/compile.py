"""Compile a BodyProfile to a renderer prompt.

Order is fixed and every band carries measurement, ratio, anatomy and fit. All
prose comes from fragments.json.
"""
from __future__ import annotations

import hashlib
from typing import Dict, Iterable, List, Optional

from . import stylize, tables


def _f(axis: str, value: Optional[str]) -> str:
    if not value:
        return ""
    try:
        return tables.frag(axis, value)
    except KeyError:
        return value.replace("_", " ")


def _cap(value: str) -> str:
    value = value.strip()
    return value[:1].upper() + value[1:] if value else value


def _height_words(cm: float) -> str:
    total = cm / 2.54
    feet = int(total // 12)
    inches = total - feet * 12
    return f"{feet} ft {inches:.0f} in"


def _measure_line(p: dict) -> str:
    m = p.get("measurements", {})
    bits: List[str] = []
    if m.get("height_cm"):
        cm = float(m["height_cm"])
        bits.append(_height_words(cm))
    if m.get("weight_kg"):
        bits.append(f"{float(m['weight_kg']) * 2.20462:.0f} lb")
    if p["meta"]["sex"] == "female" and m.get("bust_in"):
        cup = m.get("cup", "")
        band = m.get("band_in", "")
        if cup in HUGE_CUPS:
            bits.append(f"bust {float(m['bust_in']):.1f} in, underbust "
                        f"{float(m['underbust_in']):.1f} in")
        else:
            bra = f"{float(band):.0f}{cup}" if band and cup else cup
            bits.append(f"{bra} (bust {float(m['bust_in']):.1f} in, underbust "
                        f"{float(m['underbust_in']):.1f} in)")
    for key, label in (("waist_in", "waist"), ("hip_in", "hip")):
        if m.get(key):
            bits.append(f"{float(m[key]):.1f} in {label}")
    if m.get("shoulder_in"):
        bits.append(f"{float(m['shoulder_in']):.1f} in shoulder")
    if m.get("inseam_in"):
        bits.append(f"{float(m['inseam_in']):.1f} in inseam")
    return ", ".join(bits)


def _ratio_line(m: dict) -> str:
    ratios = []
    if m.get("whr"):
        ratios.append(f"waist-to-hip {float(m['whr']):.2f}")
    if m.get("bust_waist"):
        ratios.append(f"bust-to-waist {float(m['bust_waist']):.2f}")
    if m.get("waist_underbust"):
        ratios.append(f"waist-to-underbust {float(m['waist_underbust']):.2f}")
    return ", ".join(ratios)


def _age_intro(p: dict) -> str:
    age = int(p["meta"]["age"])
    cue = tables.text("age_band")[p["meta"]["age_band"]]
    sex = p["meta"]["sex"]
    return f"a fictional {age}-year-old {sex}, {cue}"


def _head_block(p: dict, references: bool) -> str:
    head = p.get("head_ref") or {}
    if not head:
        return ""
    parts = ["Same face, identity, skin tone, undertone, skin texture and hair as "
             "the reference head image. Do not change the face or hair."]
    if head.get("skin_tone"):
        parts.append(f"Skin is {head['skin_tone']} with a {head.get('undertone', 'neutral')} undertone.")
    if head.get("hair"):
        parts.append(f"Hair: {head['hair']}.")
    if head.get("ancestry"):
        parts.append(f"Ancestry: {head['ancestry']}.")
    return " ".join(parts)


HUGE_CUPS = ("P", "Q", "R", "S", "T", "U", "V", "W", "X", "Y", "Z", "ZZ", "ZZZ")


def _bust_phrase(p: dict) -> str:
    m = p.get("measurements", {})
    cup = m.get("cup") or p.get("regions", {}).get("bust_size")
    if cup in HUGE_CUPS and m.get("bust_in"):
        return (f"an extremely large chest (bust {float(m['bust_in']):.1f} in, "
                f"underbust {float(m['underbust_in']):.1f} in)")
    return _f("bust_size", cup)


def _body_paragraph(p: dict, detail: str) -> str:
    r = p.get("regions", {})
    comp = p.get("composition", {})
    style = p.get("stylization", {})
    female = p["meta"]["sex"] == "female"
    parts: List[str] = []

    measurements = _measure_line(p)
    ratios = _ratio_line(p.get("measurements", {}))
    if measurements:
        parts.append(f"Body: {measurements}.")
    if ratios:
        parts.append(f"Ratios: {ratios}.")
    distance = float(style.get("distance", 0.0))
    if distance >= 0.30:
        if style.get("profile") == "human_max":
            parts.append("Priority silhouette: a tight human waist, clearly narrower than the "
                         "ribcage, flaring into full hips and glutes, with a long leg line.")
        else:
            parts.append("Priority silhouette: an extreme hourglass; the waist is visibly narrower "
                         "than the ribcage and flares hard into the hips; the legs stay long.")

    frame = _f("frame", p.get("frame", {}).get("robusticity"))
    silhouette = _f("silhouette", r.get("silhouette"))
    if frame or silhouette:
        parts.append(_cap(" ".join(x for x in (frame, silhouette) if x)) + ".")
    if p.get("stature", {}).get("height_cm"):
        parts.append(f"Standing {_height_words(float(p['stature']['height_cm']))} tall.")

    shoulders = " ".join(x for x in (_f("shoulder_width", p["frame"].get("shoulder_width")),
                                     _f("shoulder_shape", p["frame"].get("shoulder_shape")),
                                     _f("ribcage_width", p["frame"].get("ribcage_width")),
                                     _f("ribcage_depth", p["frame"].get("ribcage_depth")),
                                     _f("rib_flare", p["frame"].get("rib_flare"))) if x)
    if shoulders:
        parts.append(_cap(shoulders) + ".")

    fat = _f("body_fat", comp.get("fat_pct_band"))
    dist = _f("fat_distribution", comp.get("fat_distribution"))
    muscle = _f("muscle_mass", comp.get("muscle_mass"))
    definition = _f("muscle_definition", comp.get("muscle_definition"))
    parts.append(_cap(" ".join(x for x in (fat, dist, muscle, definition) if x)) + ".")

    if female:
        bust = " ".join(x for x in (
            _bust_phrase(p),
            _f("bust_shape", r.get("bust_shape")),
            _f("bust_projection", r.get("bust_projection")),
            _f("bust_fullness", r.get("bust_fullness")),
            _f("bust_placement", r.get("bust_placement")),
        ) if x)
        if bust:
            parts.append(_cap(bust) + ".")
    else:
        parts.append("A flat male chest with natural pectoral shape and no visible gynaecomastia.")

    waist = " ".join(x for x in (
        _f("waist_height", p["frame"].get("waist_height")),
        _f("waist_width", r.get("waist_width")),
        _f("waist_depth", r.get("waist_depth")),
        _f("waist_shape", r.get("waist_shape")),
        _f("abdomen", r.get("abdomen")),
        _f("flanks", r.get("flanks")),
    ) if x)
    if waist:
        parts.append(_cap(waist) + ".")

    hips = " ".join(x for x in (
        _f("hip_width", r.get("hip_width")),
        _f("hip_shape", r.get("hip_shape")),
        _f("hip_dips", r.get("hip_dips")),
        _f("saddlebags", r.get("saddlebags")),
        _f("iliac_crest", r.get("iliac_crest")),
        _f("glute_size", r.get("glute_size")),
        _f("glute_projection", r.get("glute_projection")),
        _f("glute_shape", r.get("glute_shape")),
        _f("glute_lift", r.get("glute_lift")),
        _f("glute_fold", r.get("glute_fold")),
    ) if x)
    if hips:
        parts.append(_cap(hips) + ".")

    legs = " ".join(x for x in (
        _f("leg_ratio", r.get("leg_ratio")),
        _f("thigh_outer", r.get("thigh_outer")),
        _f("thigh_inner", r.get("thigh_inner")),
        _f("thigh_depth", r.get("thigh_depth")),
        _f("thigh_muscle", r.get("thigh_muscle")),
        _f("knee", r.get("knee")),
        _f("calf_size", r.get("calf_size")),
        _f("calf_shape", r.get("calf_shape")),
        _f("ankle", r.get("ankle")),
        _f("feet", p.get("frame", {}).get("feet")),
    ) if x)
    if legs:
        parts.append(_cap(legs) + ".")

    arms = " ".join(x for x in (
        _f("arm_length", r.get("arm_length")),
        _f("shoulder_shape", p["frame"].get("shoulder_shape")),
        _f("deltoid", r.get("deltoid")),
        _f("upper_arm", r.get("upper_arm")),
        _f("arm_softness", r.get("arm_softness")),
        _f("forearm", r.get("forearm")),
        _f("wrist", r.get("wrist")),
        _f("hands", p.get("frame", {}).get("hand")),
    ) if x)
    if arms:
        parts.append(_cap(arms) + ".")

    neck = " ".join(x for x in (
        _f("neck_length", r.get("neck_length")),
        _f("neck_thickness", r.get("neck_thickness")),
        _f("trapezius", r.get("trapezius")),
    ) if x)
    if neck:
        parts.append(_cap(neck) + ".")

    if detail in ("full", "clinical"):
        surface = " ".join(x for x in (
            _f("skin_laxity", p.get("surface", {}).get("skin_laxity")),
            _f("cellulite", p.get("surface", {}).get("cellulite")),
            _f("striae", p.get("surface", {}).get("striae")),
            _f("veins", p.get("surface", {}).get("veins")),
            _f("scars", p.get("surface", {}).get("scars")),
            _f("nevi", p.get("surface", {}).get("nevi")),
            _f("freckles", p.get("surface", {}).get("freckles")),
        ) if x)
        if surface:
            parts.append(_cap(surface) + ".")
    parts.append(_cap(_f("body_hair", p.get("body_hair"))) + ".")
    posture = " ".join(x for x in (
        _f("posture_lordosis", p.get("posture", {}).get("posture_lordosis")),
        _f("shoulder_posture", p.get("posture", {}).get("shoulder_posture")),
        _f("asymmetry", p.get("asymmetry", {}).get("level")),
    ) if x)
    if posture:
        parts.append(_cap(posture) + ".")
    if style.get("profile") and style["profile"] != "natural":
        parts.append(f"The proportions are stylized ({style['profile'].replace('_', ' ')}), "
                     "but the body stays photographically real.")
    return " ".join(parts)


def _garment(p: dict) -> str:
    sex = p["meta"]["sex"]
    curve = p.get("stylization", {}).get("profile", "natural")
    key = "snug"
    if curve in ("anime", "anime_max"):
        key = "extreme"
    elif curve in ("bbl", "glam"):
        key = "strained"
    garment = _f("undergarment", sex)
    fit = tables.text("undergarment_fit" if sex == "female" else "undergarment_fit_male")[key]
    return f"Wardrobe: {garment}. {fit}. No jewellery, watches, socks or shoes."


def compile_profile(p: dict, detail: str = "full", references: bool = False) -> str:
    has_head = bool(p.get("head_ref"))
    intro = f"Create a photorealistic professional full-body character reference photograph of {_age_intro(p)}."
    body = _body_paragraph(p, detail)
    head = _head_block(p, references)
    parts = [intro, body]
    if head:
        parts.append(head)
    parts.append(_garment(p))
    parts.extend([
        tables.text("pose"),
        tables.text("framing"),
        tables.text("camera"),
        tables.text("lighting"),
        tables.text("background"),
        tables.text("exclusions"),
        tables.text("realism"),
    ])
    return "\n\n".join(" ".join(part.split()) for part in parts if part)


def prompt_hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def profiles_text(profiles: Iterable[dict], detail: str = "full") -> str:
    rows = list(profiles)
    total = len(rows)
    chunks: List[str] = []
    for pos, p in enumerate(rows, 1):
        slug = p["meta"]["slug"]
        sex = p["meta"]["sex"]
        age = p["meta"]["age"]
        curve = p.get("stylization", {}).get("profile", "natural")
        header = f"===== {slug} · {pos}/{total} · {sex} · {age}y · {curve} ====="
        chunks.append(header + "\n" + compile_profile(p, detail=detail) + "\n")
    return "\n".join(chunks)


def settings(p: Optional[dict] = None) -> dict:
    return {"model": "gpt-image-2.5-sunburst", "quality": "max",
            "size": "1024x1536", "transparent": True, "complexity": "high"}
