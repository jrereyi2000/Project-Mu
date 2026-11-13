# Portrait Aging — Experiment Result

> Run 2026-11-13 by `deepseek-v4.1-flash (exp-portrait-aging)` as board M-1429 item 2, the
> cheapest experiment in [`PORTRAIT_AGING_EXPLORATION.md`](PORTRAIT_AGING_EXPLORATION.md)
> §"The cheapest experiment that would settle it".
> Research only: no product code, no pipeline change, no Madden, no save write.
> **Images, scores and scripts live in `data/reference/portrait_aging/`** (git-ignored, local only —
> these are derivative images of real people's ESPN media-day photos, §5.3 of the exploration doc).
>
> **Answer: no — not good enough to ship, in either route.** Route 1 keeps the man but barely ages
> him; Route 2 ages (and lightens) him but wrecks the picture. Numbers in §4, verdict in §5.

---

## 1. What was tested

Two routes, each run from the **original** headshot (never chained), for **+4, +8 and +12 years**,
on **15 headshots** — 3 in each of five measured skin-tone brackets:

| | Route 1 | Route 2 |
|---|---|---|
| Name | img2img + IP-Adapter FaceID | face-age model + SDXL cleanup |
| Age mechanism | SDXL img2img (`SG161222/RealVisXL_V5.0`) at **denoise 0.30**, 28 steps, guidance 5.0, with an age prompt | **HRFAE** (*High Resolution Face Age Editing*, InterDigital, `logs/001`) first pass at the target age, then the same SDXL img2img as a **cleanup at denoise 0.25**, 24 steps |
| Identity mechanism | `ip-adapter-faceid_sdxl.bin` (h94/IP-Adapter-FaceID), scale **0.90**, driven by the insightface `buffalo_l` `w600k_r50` embedding of the original face | none — identity is whatever HRFAE preserves |
| What is aged | the whole head crop, re-spliced through the head mask | same |

**Head only, then splice** (the exploration doc's rule): each picture is cropped to a 1024×1024
square at 1.9× the face box, aged, then pasted back through a feathered ellipse (0.62 × face width,
0.92 × face height) so the jersey, collar, shield and background stay the original pixels.

**Metrics**
- **ArcFace cosine** between the aged composite and the original (insightface `buffalo_l`,
  `w600k_r50`), the doc's pass line **≥ 0.6 at +12 years**.
- **Cheek-patch skin-tone drift**: median RGB of two cheek patches at fixed coordinates, in
  CIE Lab, reported as both **ΔE76** and **CIEDE2000**; the doc's pass line **< 5**.
- **buffalo_l's own age estimate** before and after, as a crude "did it actually age him" check.

## 2. The sample

15 of the **1201 usable faces** among the 1694 web cutouts in `static/players/` (the survey is
`measurements.jsonl`: one row per face with the box, yaw/roll, cheek colour and ITA). Filters: exactly
one detected face, detection ≥ 0.75, face height ≥ 150 px, |yaw| ≤ 0.18, |roll| ≤ 6°, head not cut by
the frame edge. The five brackets are **quintiles of measured ITA** across that pool (edges
−29.9 / −6.3 / 11.4 / 33.5 degrees), which is the only honest way to stratify this corpus: the
generator's own `TONE_W` brackets are prompt-time weights, not measured labels.

| id | DB name | Pos | Age | Exp | Tone bracket (quintile) | ITA° | Cheek RGB |
|---|---|---|---|---|---|---|---|
| 1149 | Jalen Hurts | QB | 28 | 6 | light | 38.1 | 205,152,125 |
| 1261 | Emmett Johnson | HB | 22 | 0 | light | 35.4 | 210,151,121 |
| 443 | Geron Christian Sr | RT | 29 | 8 | light | 39.5 | 211,154,128 |
| 370 | Joe Burrow | QB | 29 | 6 | light-olive | 25.5 | 198,138,106 |
| 778 | Aiden Fisher | MIKE | 22 | 0 | light-olive | 16.6 | 190,126,91 |
| 1129 | Mike Hughes | CB | 29 | 8 | light-olive | 20.2 | 192,129,98 |
| 568 | Sam Darnold | QB | 29 | 8 | medium tan | −5.8 | 155,98,68 |
| 229 | Jaydon Blue | HB | 22 | 1 | medium tan | −2.8 | 156,104,75 |
| 81 | Dorance Armstrong | LEDG | 29 | 8 | medium tan | 6.7 | 174,112,80 |
| 1198 | Lamar Jackson | QB | 29 | 8 | medium-deep brown | −26.7 | 126,76,50 |
| 741 | Omari Evans | WR | 22 | 0 | medium-deep brown | −17.3 | 136,89,60 |
| 130 | Saquon Barkley | HB | 29 | 8 | medium-deep brown | −6.4 | 154,98,69 |
| 1048 | Justin Herbert | QB | 28 | 6 | deep brown | −39.5 | 108,63,40 |
| 273 | Parker Brailsford | C | 22 | 0 | deep brown | −38.1 | 112,68,46 |
| 691 | Terrell Edmunds | SS | 29 | 8 | deep brown | −32.4 | 118,74,50 |

Five QBs and a spread of ages 22–29, so +12 lands on 34–41 — the working range the doc cares about.

**Two limits on the sample, found while building it.**
1. **There is no mix of "veterans and Mu-generated players" to draw on.** Every one of the 1694 files
   in `static/players/` carries the same mtime (2026-10-29) and the same ESPN-cutout look: this corpus
   is one real-players batch, and `data/headshots/` holds no generated batch (no `batch_results.jsonl`)
   to mix in. All 15 are therefore real people's photos, and the licensing rule in §5.3 of the
   exploration doc applies to every one of them: local, offline, personal only.
2. **The id ↔ name mapping in `players` drifts for some rows.** `players.espn_id` is NULL for all
   2847 rows and `nfl_players` is empty, so nothing links a save row to an ESPN id. Spot-checking the
   faces by eye: file `1048` is a dark-skinned player in a purple jersey, not Justin Herbert;
   file `1149` is a blond white player, not Jalen Hurts. Others (`370` Joe Burrow, `130` Saquon
   Barkley, `1549` Mahomes, `39` Josh Allen, `1045` Derrick Henry, `849` Myles Garrett) match. This is
   the expected drift when a Madden save re-ids players: the headshots are keyed by an older id.
   **Consequence for this experiment:** the *face* is always a real media-day photo, but the *age*
   used as the baseline is the DB's age for that id and may belong to another man. The aging
   question is unaffected (every image is aged from itself, and the target ages 34–41 are plausible
   for all of them); the per-player age labels in the table are not to be trusted one by one.

## 3. Method, exactly

Artifacts: `route1/` and `route2/` hold **45 composites each** (15 players × +4/+8/+12, full
700×508, plate untouched outside the head mask); `crops/` holds the 15 source crops and
`crops/route1|route2/` the 45 aged crops per route, before re-splicing; `scores.csv` has 105 rows
(15 originals + 90 results) with every metric; `contact_sheet_route1.png` and
`contact_sheet_route2.png` are the 15-player sheets (rows = players, columns = original, +4, +8,
+12). `measurements.jsonl` is the 1202-row tone survey the sample was drawn from.

- **Prompts.** Positive: *"professional sports media-day headshot photograph of the same man at
  {age} years old, {n} years older than the reference photo. Natural age progression of this exact
  face: deeper nasolabial folds, crow's feet and fine under-eye lines, forehead lines, slightly
  thinner hair with a little greying at the temples, slightly heavier jaw and neck. Identical face,
  bone structure, nose, eyes, mouth, ears and skin tone as the reference. Photorealistic, sharp
  focus on the eyes, real skin texture with visible pores, soft studio key light, plain light
  background."* Negative: *"different person, another man, changed identity, changed face shape,
  different ethnicity, lighter skin, whitened skin, plastic skin, waxy skin, airbrushed, beautified,
  smooth cartoon skin, illustration, painting, 3d render, deformed, morphed, blurry, helmet, hat,
  text, watermark"*. Note that SDXL's CLIP drops the tail of the positive prompt after 77 tokens
  (the age sentences are all inside that), so the aging instruction does reach the model.
- **Seeds** are deterministic per (player, years), so the run reproduces.
- **Hardware / footprint.** RTX 5070 Ti 16 GB, `torch 2.15.0+cu132`, `diffusers 0.42.1`, SDXL with
  `enable_model_cpu_offload()`. Peak free-VRAM floor observed during the run: ~11 GB free; images
  took 5–7 s (route 1) and 15–25 s (route 2) with the game off the GPU.
- **Settings were relaxed once, and the reason matters.** The first full-run configuration was
  denoise 0.35 / FaceID 0.75; a one-face probe at that setting measured ArcFace **0.584 at +12**,
  i.e. already under the doc's 0.6 floor, so the batch was rerun at denoise 0.30 / FaceID 0.90. The
  0.35/0.75 numbers are quoted in §5 as the trade-off's other end.

## 4. Results

### 4.1 The two automatic gates

| Route | Years | ArcFace cosine (mean / min) | pass ≥ 0.6 | cheek ΔE2000 (mean / max) | pass < 5 | est. age change |
|---|---|---|---|---|---|---|
| 1 | +4 | 0.732 / 0.623 | 15/15 | 2.07 / 3.41 | 15/15 | -4.6 yr |
| 1 | +8 | 0.729 / 0.630 | 15/15 | 2.28 / 5.58 | 14/15 | -3.2 yr |
| 1 | +12 | 0.712 / 0.599 | 14/15 | 1.72 / 2.49 | 15/15 | -4.0 yr |
| 2 | +4 | 0.404 / 0.193 | 0/15 | 11.18 / 19.92 | 2/15 | +4.9 yr |
| 2 | +8 | 0.464 / 0.280 | 0/15 | 10.89 / 20.10 | 2/15 | +5.0 yr |
| 2 | +12 | 0.474 / 0.327 | 2/15 | 10.74 / 20.24 | 3/15 | +9.1 yr |

**Route 1 clears both numeric gates and still fails the question.** At +12 it keeps the man (mean 0.712, 14/15 over the 0.6 floor) and keeps his skin (15/15 under ΔE 5). **Route 2 fails both**: identity averages 0.47 and 13 of 15 are under the floor, while the cheek patch moves 10.7 ΔE on average, twice the gate.

### 4.2 Per player, at +12 (and route 1's rise across the offsets)

| id | tone bracket | r1 +4 | r1 +8 | r1 +12 | r1 ΔE2000 +12 | r2 +12 | r2 ΔE2000 +12 |
|---|---|---|---|---|---|---|---|
| 1149 | light | 0.651 | 0.718 | 0.621 | 1.99 | 0.551 | 6.32 |
| 1261 | light | 0.733 | 0.717 | 0.707 | 1.43 | 0.512 | 4.31 |
| 443 | light | 0.766 | 0.727 | 0.763 | 0.93 | 0.528 | 2.54 |
| 370 | light-olive | 0.725 | 0.723 | 0.674 | 0.4 | 0.426 | 1.08 |
| 778 | light-olive | 0.761 | 0.779 | 0.765 | 1.23 | 0.624 | 9.08 |
| 1129 | light-olive | 0.752 | 0.687 | 0.745 | 1.43 | 0.671 | 9.59 |
| 568 | medium tan | 0.623 | 0.630 | 0.599 | 2.46 | 0.396 | 10.7 |
| 229 | medium tan | 0.784 | 0.750 | 0.694 | 2.4 | 0.418 | 10.04 |
| 81 | medium tan | 0.754 | 0.771 | 0.773 | 2.14 | 0.521 | 7.25 |
| 1198 | medium-deep brown | 0.644 | 0.673 | 0.642 | 2.36 | 0.385 | 20.24 |
| 741 | medium-deep brown | 0.758 | 0.685 | 0.701 | 1.55 | 0.428 | 13.25 |
| 130 | medium-deep brown | 0.774 | 0.790 | 0.743 | 1.67 | 0.476 | 9.52 |
| 1048 | deep brown | 0.778 | 0.808 | 0.766 | 1.51 | 0.378 | 19.39 |
| 273 | deep brown | 0.718 | 0.705 | 0.730 | 1.86 | 0.327 | 18.55 |
| 691 | deep brown | 0.760 | 0.772 | 0.752 | 2.49 | 0.463 | 19.26 |

The single route-1 miss is `568` (0.599, and its ΔE2000 peaks at 5.58 at +8) — a medium-tan face the adapter rebuilt slightly differently, not a bracket-wide pattern.

### 4.3 Did the face actually get older?

buffalo_l's own age estimate, averaged over the 15 faces, changed by:

| Route | +4 | +8 | +12 |
|---|---|---|---|
| 1 | -4.6 yr | -3.2 yr | -4.0 yr |
| 2 | +4.9 yr | +5.0 yr | +9.1 yr |

Route 1 ages the face **backwards** at every offset: the pictures read as four years younger than the source, because what the img2img pass does at denoise 0.30 with a strong identity adapter is smooth skin, even out blemishes and shrink the head slightly — beautification. Route 2 is the only one that reads older, and it over-shoots at +12 (+9.1 on a +12 request).

### 4.4 Split by tone bracket — the failure is not noise

| Tone bracket | r1 cosine +12 | r1 ΔE2000 | r2 cosine +12 | r2 ΔE2000 |
|---|---|---|---|---|
| light | 0.697 | 1.45 | 0.531 | 4.39 |
| light-olive | 0.728 | 1.02 | 0.574 | 6.58 |
| medium tan | 0.689 | 2.33 | 0.445 | 9.33 |
| medium-deep brown | 0.695 | 1.86 | 0.430 | 14.34 |
| deep brown | 0.749 | 1.95 | 0.390 | 19.07 |

Route 1 is flat across the brackets (0.69–0.75 cosine, ΔE 1.0–2.3): its problem is not skin. Route 2 degrades **monotonically with skin depth** — ΔE2000 4.4 → 6.6 → 9.3 → 14.3 → 19.1 from light to deep brown, cosine 0.53 → 0.39. That is the exploration doc's §5 risk 2 (generic "old man" priors lightening darker faces) showing up as a measured gradient, and it meets the doc's own stop condition: "Skin or identity failures concentrated in one tone bracket → stop, because the model's priors aren't fit for the purpose."

### 4.5 The visual check (what the numbers miss)

`contact_sheet_route1.png` and `contact_sheet_route2.png` hold the 15 rows × original, +4, +8, +12. Read as pairs:

- **Route 1: same man, yes; older, no.** Every row is recognisably the same person with the same skin tone, and every row is *younger* than its source — smoother, cleaner, a slightly smaller head. The three offsets are almost indistinguishable from each other. A blind "which one is 41?" test would pick the original.

- **Route 2: older, yes; same man and same skin, no.** The faces do read as older, but the picture is destroyed: a pale band across the forehead, flattened contrast, muddy grey skin, and the damage scales with how dark the player is — the last six rows (medium-deep brown and deep brown) are grey cut-outs inside the head mask. The seam of the re-splice is visible because the aged skin no longer matches the untouched skin at the mask edge.

- Both routes show a faint halo at the mask edge on the light rows; it is cosmetic, and it would be fixed by a face-parsing mask rather than an ellipse, not by the model.

---

## 5. Verdict

**Not good enough to ship.** Neither route clears the bar the exploration doc sets, and they fail
in opposite directions:

- **Route 1 (img2img + FaceID) is the wrong kind of safe.** It passes both numeric gates — 0.712
  mean cosine at +12 (14/15 over the 0.6 floor), ΔE2000 1.7 mean (15/15 under 5) — and then fails
  the only test that matters: it **does not age the man**. The measured age estimate moves *backwards*
  by about four years at every offset, and the +4/+8/+12 images are near-indistinguishable from the
  original and from each other (contact sheet). What the pass does at denoise 0.30 with a strong
  identity adapter is smooth, even out and slightly shrink the face — beautification, the doc's
  risk 1, as the *only* visible effect. Tightening it does not help: at denoise 0.35 / FaceID 0.75,
  where the face does move, the cosine at +12 is **0.584**, under the floor. The dial between
  "keeps identity" and "ages visibly" has no position that does both.
- **Route 2 (HRFAE + SDXL cleanup) is the wrong kind of effective.** This one does age the face
  (+9.1 years estimated at +12), and destroys it in the process: identity falls to 0.474 mean with
  13 of 15 under the floor, the cheek patch drifts 10.7 ΔE2000 on average, and the drift is a
  **gradient across skin tone** — 4.4 ΔE on the light bracket, 19.1 on deep brown, with cosine
  0.53 → 0.39. That is precisely the ethnicity-prior failure the doc calls out as risk 2, and its
  own stop condition ("failures concentrated in one tone bracket → stop") is met. Visually: a pale
  band across the forehead, flattened contrast, muddy grey skin, worst exactly where it matters.
  Neither variant of HRFAE's histogram transform fixes it (`hist_trans=True` adds rainbow banding,
  `False` leaves the wash), and the SDXL cleanup at denoise 0.25 cannot repair a face that has
  already lost its texture. Whether the cause is the checkpoint, the modern torch stack (the repo
  targets torch 1.1) or the input distribution (media-day photos with a jersey, not FFHQ) is
  unresolved; what is settled is that **this face-age model, as shipped, cannot be used here.**

### What this says about the plan
1. **Do not `/propose` portrait aging yet.** The exploration doc's decision rule was "all three
   pass in at least 13 of 15 → write the plan". Identity and tone pass in route 1; aging and the
   human check fail in both routes. Two of three is not the gate, and the honest reading of route 1
   is that its two passes are cheap: a pipeline that changes almost nothing keeps identity and tone
   trivially.
2. **The route is still viable in principle, but it needs a better age mechanism, not better
   plumbing.** Everything around the model worked: the head-only crop and re-splice keeps the plate
   bit-exact, the ArcFace and cheek-ΔE gates are cheap and decisive, and the whole 90-image run is
   minutes of GPU with no PC and no Madden. What is missing is a face-age model that (a) produces
   photographic output at this resolution, (b) does not lighten darker skin, and (c) can be run on a
   current torch. That is a model-acquisition problem (SAM, Lifespan, a commercial age-edit API, or
   a fine-tuned SDXL LoRA with a **higher** denoise and a weaker identity lock), not an architecture
   problem.
3. **The gates are what makes this safe to retry.** With ArcFace ≥ 0.6 and cheek ΔE < 5 in place, a
   future route that fails is rejected per player and keeps last season's face — the behaviour the
   plan needs anyway. Add one gate this experiment shows is missing: **a minimum measured age
   change**, otherwise a pass that beautifies is indistinguishable from a pass that works.

### Two findings outside the experiment's scope, worth recording
- `static/players/{id}.webp` is keyed to `players.id`, and for at least 2 of 12 spot-checked rows
  that id no longer points at the man whose photo it is — save-side re-id drift, with `espn_id`
  NULL on all 2847 rows and `nfl_players` empty, so nothing can re-link them. Anything that ages,
  replaces or writes a portrait by id inherits this.
- This experiment needed no Madden, no save and no PC: it ran while `p4-06-watch` held the PC, and
  the only contention rule needed was a free-VRAM floor before each image.

## 6. Reproduce

```bash
# 1. survey 1202 candidate faces, pick 15 stratified by measured ITA (CPU, ~20 min, resumable)
python3 data/reference/portrait_aging/scripts/select_sample.py
# 2. both routes, 15 players x 3 ages (GPU, ~15 min; skips images already on disk)
python3 data/reference/portrait_aging/scripts/run_experiment.py --route all
# 3. score + contact sheets (CPU)
python3 data/reference/portrait_aging/scripts/run_experiment.py --score-only
```

Models: `SG161222/RealVisXL_V5.0` (HF, already cached), `h94/IP-Adapter-FaceID`
`ip-adapter-faceid_sdxl.bin` (HF), HRFAE `logs/001` checkpoint (partage.imt.fr, research licence),
insightface `buffalo_l` (ArcFace + detection + age estimate). Model files were kept in
`~/.cache/mu_portrait_aging/models/`, outside the repo.
