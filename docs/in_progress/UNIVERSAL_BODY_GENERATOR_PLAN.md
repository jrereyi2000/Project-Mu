# Universal body-reference generator — architecture and plan

Status: build started 2026-12-17 at JR's request. Body side only; head side is
delegated to `college-women-headshots`. No image batch until JR tests a compiled
prompt and says go.

## Goal

A deterministic compiler that can describe the full able-bodied adult-and-teen
human range (age 14–80, female and male), and a render loop that produces
head-to-toe front reference photographs with transparent alpha, neutral pose,
bare feet, and fixed undergarments. Body proportions may be pushed past human
feasibility along one axis — pornified-anime curves (huge chest, tiny waist,
huge rear, thick thighs, long legs) — while staying a photograph: no anime
rendering, giant eyes, cel shading or impossible joints.

## Separations

1. **Natural manifold vs stylization tail.** A feasible body is sampled first;
   a separate `curve_profile` transform pushes regional volume and proportions
   with compensating anatomy. Anime curves are a transform, not random numbers.
2. **Head vs body.** The headshot session owns all craniofacial axes, skin tone,
   hair and identity. This compiler pins those from a `HeadManifest`, draws
   everything below the jaw, and renders hair fall from the manifest. It never
   edits the parent's folder.
3. **Fragments vs code.** Every prompt-facing string lives in
   `headshots/body/fragments.json`, owned on this side. Code selects and orders
   fragments. A censored builder can write files without rewriting the wording;
   a test asserts exact fragments survive compilation.

## Layers

### 0. Schema and contracts
- `BodyProfile` dict: meta, sex, age/age_band/development, head_ref, stature,
  frame, composition, regions, measurements, surface, body_hair, posture,
  asymmetry, stylization, presentation, constraints.
- `HeadManifest`: id, png, sha256, face block, skin tone/undertone/texture,
  hair colour/texture/length/style, ancestry, age, identity anchors, light key,
  camera, schema version. Head framing: face, head, neck and collarbone.
- Unknown fields fail closed; migrations are explicit; every profile carries a
  schema version, seed and prompt hash.

### 1. Latents and tables
- Discrete weighted tables in `tables.py`; independent streams seeded on
  `slug:axis`, like `tools/likeness.py`.
- Explicit correlations in `latents.py`: frame ↔ mass/muscle; fat ↔ waist and
  softness; age ↔ development/tissue/posture; androgenization ↔
  shoulders/body hair/muscle; estrogenization ↔ hips/glutes/chest.
- Sampling modes: `natural`, `wide`, `corner`, plus curve profiles.

### 2. Allometry and constraints
- `allometry.py`: stature → limb segments, joint widths, hand/foot size, trunk
  and shoulder/pelvis widths; volume integration chest ↔ ribcage, waist ↔
  ribcage/hips, hips ↔ glute/thigh, calf ↔ ankle, muscle ↔ girth.
- `constraints.py`: hard ranges, silhouette continuity, coupling, garment
  coverage; reject and resample with a logged reason; nearest-feasible fallback;
  coherence score.
- All limits live in one module, not in prose.

### 3. Stylization
`stylize.py` profiles: natural 0.00, fitness 0.20, glam 0.40, bbl 0.65,
anime 0.85, anime_max 1.00.
At `anime_max`: chest ×2.0–2.5, waist ×0.50–0.62, hip width ×1.5–1.9, glute
volume/projection ×2.5–3.0, thigh ×1.5–1.8, calf ×1.0–1.3, leg length +2.5σ,
lordosis +2σ, shoulder width ×0.80–0.92. Real ceilings: chest up to 65 in,
waist 15–20 in, hips 60+ in. Compensating rib depth/underbust bridge, pelvic
width, adductor/upper-thigh support, lumbar arch, raised glute fold, human
head/hands/feet. Continuity rejects abrupt chest–waist steps, floating rears,
and thigh/hip discontinuities.

### 4. Prompt compiler
Fixed order: render intent → pinned head traits → age/sex → anthropometry →
skeletal silhouette → chest → waist/abdomen/flanks → hips/glutes → thighs/
calves/ankles/feet → shoulders/arms/hands → neck → muscle/fat → surface →
undergarment fit → pose → framing/camera/light → background → exclusions →
realism.
Every band gives measurement, ratio, anatomical descriptor and garment fit.
`--detail core|full|clinical` controls axis count; `clinical` adds surface and
external anatomy for a nude mode.
Renderer cue: photorealistic studio photograph, stylized proportions, real
camera.

### 5. Render, QA, coverage
- Codex image_gen first (transparent); ComfyUI adapter later.
- Portrait 2:3, full body head-to-toe, hands and feet visible, camera at
  chest/navel, 50–85 mm, even studio light, neutral pose.
- QA: head-to-toe, alpha, feet/hands, undergarment, extra limbs/fingers,
  symmetry, continuity, head/body scale, skin/hair match, prompt match.
- Coverage: axis ladders low/mid/high, corner probes, archetype anchors,
  per-axis score means, failure tags, tail-hit and rejection report.

### 6. Head handshake
- Parent supplies `head.png` (face/head/neck/collarbone, transparent) and
  `HeadManifest` per subject, on demand.
- Body pins skin/colour/texture/hair/ancestry/age and excludes face axes;
  body prompt renders hair fall from the manifest.
- Composite: face inpaint, neckline/jaw-shadow/light/hair-seam match; validate
  face cosine, skin ΔE, seam mask, duplicate hair; fallback rerender.

## Age bands

14–15 growth spurt, Tanner 3–4, hips/shoulders widening, teen fat distribution;
16–17 Tanner 4–5, near adult height; 18–24 young adult; 25–39 adult; 40–54
perimenopause cues; 55–80 post-menopausal tissue and posture. Age comes from the
head manifest when present.

## Repository

```
headshots/body/{schema,tables,fragments.json,latents,allometry,constraints,
               stylize,compile,manifest,render_codex,batch,qa,coverage}.py
tools/body_likeness.py  body_batch_codex.py  body_composite.py
tests/test_body_*.py
docs/reference/BODY_AXES.md
data/headshots/body_refs/<pilot>/
```

## Waves

0. Schema, axis registry, fragments, head contract.
1. Allometry, volume integration, constraints, stylizer.
2. Compiler and exactness test.
3. Single-image feasibility: average natural, tall lean, short heavy, glam
   hourglass, anime_max, one 14-year-old and one 80-year-old.
4. Head manifest + composite on one subject.
5. Ladder/corner coverage; audit and fix.
6. `college_women_20` profile: female, 20, able-bodied, 5'2"–5'10" core with
   tails, BMI 17–35, white bra + black briefs, transparent, neutral, glam
   default with anime tail, face/hair pinned.
