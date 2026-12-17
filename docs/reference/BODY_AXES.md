# Body axes registry

Reference for `headshots/body/tables.py`. Types: **C** continuous (range, mean,
SD), **L** levels (weighted). Values and weights are defaults; `--only` and
`--pin` override. Age and sex gate the tables. No axis has a zero-weight tail.

## Identity, sex, age

| id | type | range / levels |
|---|---|---|
| `sex` | enum | female, male (no intersex branch) |
| `age` | C | 14–80 years |
| `age_band` | enum | 14–15, 16–17, 18–24, 25–39, 40–54, 55–80 |
| `development` | L | Tanner 3–4 (14–15), Tanner 4–5 (16–17), settled adult (18+) |
| `parity_laxity` | L | nulliparous, mild diastasis, postpartum laxity, apron fold |
| `menopause` | L | pre, peri, post |

## Scale and mass

| id | type | range / levels |
|---|---|---|
| `height_cm` | C | 140–210, age/sex mean |
| `weight_kg` | C | derived from volume, 35–250 |
| `bmi` | C | 13–60 |
| `frame` | L | petite, small, medium, large, xlarge |
| `robusticity` | L | gracile … robust |
| `lean_mass` | C | derived |
| `fat_mass` | C | derived |
| `head_body_ratio` | C | 1:6.5–1:8.5 |

## Skeletal geometry

| id | type | range / levels |
|---|---|---|
| `shoulder_width` | L | very narrow, narrow, average, broad, very broad |
| `shoulder_shape` | L | steep, sloped, squared, rounded, shelf |
| `clavicle_prominence` | L | hidden, average, prominent, bony |
| `deltoid` | L | small, rounded, average, defined, capped |
| `scapular_visibility` | L | hidden, soft, visible, winged |
| `lat_flare` | L | none, slight, strong |
| `ribcage_width` | L | narrow, average, broad |
| `ribcage_depth` | L | shallow, average, deep |
| `rib_flare` | L | none, flared |
| `sternum` | L | flat, average, prominent, pectus |
| `waist_height` | L | high, average, low |
| `waist_width` | L | very narrow … very wide |
| `waist_depth` | L | flat … very deep |
| `waist_shape` | L | cinched, defined, straight, soft, thick, high |
| `pelvis_width` | C | bicristal, derived from frame |
| `iliac_crest` | L | hidden, palpable, visible, bony |
| `sacral_dimples` | L | none, shallow, deep |
| `hip_width` | L | very narrow … very wide |
| `hip_shape` | L | rounded, square, heart, shelf, diamond, V, saddlebag |
| `hip_dips` | L | none, slight, moderate, pronounced |
| `saddlebags` | L | none, slight, moderate, pronounced |
| `trunk_length` | C | sitting-height ratio |
| `arm_span` | C | ape index |
| `hand` | L | small slender … thick strong |
| `foot` | L | narrow slim … squared |
| `knee` | L | bony, average, padded, thick |
| `carrying_angle` | C | 5–20° |
| `ankle` | L | slim, average, thick, bony, very thick |
| `neck_length` | L | short, average, long |
| `neck_thickness` | L | slender, average, thick, muscular |
| `trapezius` | L | sloped, average, straight, strong |
| `adam_apple` | L | hidden, average, prominent |

## Composition

| id | type | range / levels |
|---|---|---|
| `fat_pct` | C | female 8–58, male 4–45 |
| `fat_distribution` | L | even, gynoid, gluteofemoral, central, trunk, peripheral |
| `depot.*` | C | abdominal, gluteofemoral, chest, subscapular, flank, arm, thigh, calf, ankle, facial, submental |
| `muscle_mass` | L | very low … very high |
| `muscle_definition` | L | smooth … extreme |
| `muscle.*` | C | deltoid, pectoral, biceps, triceps, forearm, rectus, oblique, erector, glute max/med, quad, hamstring, calf, tibialis |
| `vascularity` | L | none, faint, visible, prominent |
| `striation` | L | none, slight, clear |
| `bone_landmarks` | L | hidden … bony |
| `skin_laxity` | L | firm … very loose |
| `ptosis_breast` | L | none, mild, moderate, severe |
| `ptosis_glute` | L | high, natural, low, very low |
| `fold_depth` | L | shallow … deep |
| `cellulite` | L | none, mild, moderate, strong |
| `striae` | L | none, few, many, heavy |
| `ratios` | C | WHR, waist-bust, hip-shoulder, bust-underbust, thigh-hip, calf-ankle |

## Surface (tone pinned from head)

| id | type | range / levels |
|---|---|---|
| `tone` | pinned | head manifest |
| `undertone` | pinned | head manifest |
| `uv_delta` | L | none, tan lines, freckled tan |
| `freckles` | L | none, shoulders, arms, body |
| `nevi` | L | none, few, many, prominent |
| `birthmarks` | L | none, café-au-lait, port-wine, other |
| `erythema` | L | none, cheeks, chest, diffuse |
| `pores` | L | fine, average, large |
| `roughness` | L | smooth, average, rough |
| `keratosis` | L | none, upper arms, thighs |
| `turgor` | L | firm, average, loose |
| `sheen` | L | matte, natural, dewy, oily |
| `veins` | L | none, faint, visible, varicose |
| `scars` | L | none, few, visible, surgical |
| `nails` | L | short, natural, long, painted |
| `tattoos` | L | none, small, sleeves, body |
| `piercings` | L | none, ears, navel, multiple |

## Hair

| id | type | range / levels |
|---|---|---|
| `scalp` | pinned | density, curl 1–4, diameter, colour, length, style |
| `eyebrows` | L | thin, average, thick, straight, arched |
| `lashes` | L | short, average, long, curled |
| `facial_hair` | L | clean, stubble, moustache, beard, full |
| `body_hair` | L | smooth, fine, natural, hairy, very hairy |
| `body_hair_sites` | L | axillary, arm, leg, abdomen, chest, back, gluteal, pubic |
| `pubic_pattern` | L | bare, triangle, natural, full |
| `grooming` | L | shaved, trimmed, natural, stubble |

## Craniofacial (delegated; held for manifest)

Vault, forehead, brow ridge, orbits, canthi, lids, epicanthus, globe, iris,
pupil, sclera, nasal root/bridge/dorsum/tip/alar/nostril, malar, buccal, maxilla,
midface, philtrum, mouth, lips, vermillion, cupid's bow, commissure, teeth,
bigonial, gonial, ramus, chin, sulcus, ears, thirds, width-height, soft tissue.

## Posture and biomechanics

| id | type | levels |
|---|---|---|
| `stance_width` | L | together, hip-width, wide |
| `foot_turnout` | C | 0–25° |
| `weight_shift` | L | even, left, right |
| `pelvic_tilt` | L | posterior, neutral, anterior, strong anterior |
| `posture_lordosis` | L | flat, neutral, deep, extreme |
| `kyphosis` | L | flat, neutral, rounded |
| `shoulder_posture` | L | squared, neutral, rolled |
| `head_carriage` | L | level, forward, back |
| `knee_alignment` | L | straight, valgus, varus, hyperextended |
| `hand_posture` | L | loose, curled, straight |

## Asymmetry and stochastic

| id | type | range / levels |
|---|---|---|
| `asymmetry` | L | low, natural, notable, strong |
| `asymmetry.*` | C | eyes, ears, chest, labia, testicles, hands, feet |
| `nevi_placement` | C | seeded scatter |
| `whorl_count` | C | 1–3 |
| `darwin_tubercle` | L | none, one, both |
| `lobe_attachment` | L | attached, free, mixed |
| `digit_ratio_jitter` | C | ± |

## External anatomy (nude mode)

| id | type | range / levels |
|---|---|---|
| `phallus_length` | C | 2–20 cm |
| `phallus_girth` | C | 6–16 cm |
| `glans_shape` | L | rounded, tapered, wide |
| `curvature` | L | straight, slight up, slight down, lateral |
| `resting_angle` | C | 0–90° |
| `foreskin` | L | full, partial, retracted, cut |
| `scrotum` | C | volume, hang, rugosity |
| `mons_fat` | L | flat, average, full |
| `labia_majora` | L | flat, average, full |
| `labia_minora` | L | hidden, visible, prominent, asymmetric |
| `clitoral_glans` | L | small, average, large |
| `hood_coverage` | L | full, partial, exposed |
| `perineum` | L | short, average, long |

## Presentation and render

| id | type | levels |
|---|---|---|
| `undergarment` | enum | white bra + black briefs (F), black boxers (M), nude |
| `undergarment_cut` | L | full-coverage, underwire, soft cup, bralette; briefs, boyshorts; boxers, boxer-briefs, trunks |
| `fit` | L | smooth, snug, strained, extreme |
| `pose` | fixed | neutral front, arms at sides, feet hip-width, barefoot |
| `framing` | fixed | head-to-toe, full body, margins, hands/feet visible |
| `camera` | fixed | 50–85 mm, mid-torso height, straight-on |
| `lighting` | fixed | soft two-light studio, rim |
| `background` | fixed | transparent alpha |
| `style_note` | fixed | photograph, stylized proportions, not anime art |

## Curve stylization

`curve`: natural 0.00, fitness 0.20, glam 0.40, bbl 0.65, anime 0.85,
anime_max 1.00. Per-region gains in `stylize.py`; ceilings chest ×2.5, waist
×0.50, hip ×1.9, glute ×3.0, thigh ×1.8, leg +2.5σ, lordosis +2σ. Continuous
continuity checks in `stylize.continuity` and `constraints`.
