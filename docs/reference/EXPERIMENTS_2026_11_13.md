# Experiment results — 2026-11-13

Three of the "cheapest decisive experiments" in the feasibility docs were run on JR's machine on
2026-11-13 (board M-1429): **voice distinctness** (`VOICE_AGENTS_FEASIBILITY.md` §7),
**portrait aging** (`PORTRAIT_AGING_EXPLORATION.md`, "The cheapest experiment"), and **article
illustrations** (`ART_AND_AUDIO_FEASIBILITY.md` A9). This note writes up the first two from the
artifacts on disk; the art experiment has its own note — see §3.

**Provenance and rules of this note.** Nothing here was re-run. Every number is read from a file
under `data/reference/` (git-ignored, so not in git history) and is attributed to the file it came
from. The artifacts were read at **17:06–17:10 EST on 2026-11-13**; that is the cutoff. Two things
about that cutoff matter:

- The voice directory was **regenerated at 17:04** (the 16:33 set was 5 voices and 14 blind pairs;
  it was deleted and replaced). Only the 17:04 set exists now and only its numbers are reported.
- The portrait directory contains **no aged image and no score of any kind**. It holds the
  headshot-selection survey and the 15-player sample, and one single-player smoke test was running
  when this was written. The aging questions therefore have no answers, and §2 says exactly what is
  missing rather than filling the table with guesses.

---

## 1. Voice distinctness — Kokoro-82M blended voices

### 1.1 What was generated

| | Plan (`VOICE_AGENTS_FEASIBILITY.md` §7) | Delivered |
|---|---|---|
| Voices | 36 (30 players + 6 GMs) | **7** (5 players + 2 GMs) |
| Passages per voice | 1 sentence each | **2** (`voices/` passage A, `voices_b/` passage B, different text) |
| Blind set | shuffled pairs | **24 pairs** (20 different people + 4 same-voice controls), 48 wavs |
| Distinctness measure | "pairs that sound like the same person" | MFCC distance + EER/d′, plus the blind set (unanswered) |

All 7 voices are 24 kHz mono 16-bit wavs, rendered from recipes of **two bases each** (the doc
allows 2–3), pitch −0.85 to +0.59 semitones, rate 0.948–1.039, **one attempt each** (no recipe was
redrawn). Engine: kokoro 0.9.4, torch 2.15.0+cpu, **4 CPU threads, no GPU**. Wall time for all 14
renders: **56.8 s** (`manifest.json` → `runtime_s`).

| Person | Kind | Bases | Pitch | Rate |
|---|---|---|---|---|
| Michael Mayer (TE, LV, 25) | player | am_fenrir 0.487 + am_liam 0.513 | +0.41 | 1.031 |
| Quenton Nelson (LG, IND, 30) | player | am_eric 0.404 + am_onyx 0.596 | −0.27 | 0.988 |
| John Michael Schmitz Jr (C, NYG, 27) | player | am_puck 0.441 + am_santa 0.559 | +0.34 | 0.995 |
| Ar'maj Reed-Adams (RG, BUF, 24) | player | am_liam 0.613 + am_michael 0.387 | +0.59 | 1.015 |
| Moro Ojomo (DT, PHI, 25) | player | am_fenrir 0.387 + am_puck 0.613 | +0.30 | 1.039 |
| Hollis Lockhart (GM, AZ, 49) | gm | am_eric 0.433 + am_liam 0.567 | −0.46 | 0.957 |
| Xavier Crenshaw (GM, CHI, 63) | gm | am_adam 0.291 + am_echo 0.709 | −0.85 | 0.948 |

That is **9 distinct bases across the 7 voices**: am_liam appears in three voices, am_eric,
am_fenrir and am_puck in two each, and am_onyx, am_santa, am_michael, am_adam and am_echo in one.
That matters for §1.4.

### 1.2 The measure and its spread

The measure is **MFCC distance between rendered wavs** (`measurement/distances.csv`,
`measurement/summary.json` → `mfcc`). Two distributions are compared:

- **same voice, different text** — passage A vs passage B of one person: this is the noise floor
  (how far one voice drifts across content);
- **different voices** — every cross-person combination, across passages.

| Distribution | n | min | p5 | median | p95 | max |
|---|---|---|---|---|---|---|
| Same voice, A vs B | 7 | 0.877 | 0.877 | **1.047** | 1.227 | 1.227 |
| Different voices, cross-passage | 42 | **0.961** | 1.162 | **1.610** | 1.979 | 2.011 |
| Different voices, same text | 21 | 1.002 | 1.005 | 1.399 | 1.772 | 1.805 |
| Recipe distance (weight space, 0–2) | 21 | 0.644 | 0.754 | 1.067 | 1.329 | 1.344 |

- **EER 14.3 %** at a threshold of 1.272; **d′ 2.76**; false-accept rate at 10 % false-reject
  **4.8 %** (threshold 1.157). With only 7 same-voice trials, each trial is worth 14.3 percentage
  points, so the EER is a coarse estimate. (The same-voice row's p5 and p95 are its min and max,
  for the same reason.)
- Recipe distance and MFCC distance correlate only **moderately: Spearman 0.52** — a bigger recipe
  difference does not reliably mean a more distinct voice.
- **Short-chunk cross-check is at chance: EER 52.4 %, d′ −0.07.** The separation above exists only
  over whole ~8 s utterances; a short line or a clipped reply carries much less voice identity.

**Near twins.** One pair falls below the same-voice median on the per-voice nearest-neighbour
computation (`voices.csv`: Ar'maj Reed-Adams → Hollis Lockhart, **0.961**), i.e. **1 near-twin pair
of 42 passage pairs = 2.4 %**. Three same-text pairs also sit below 1.047 (Mayer↔Lockhart 1.002,
Mayer↔Reed-Adams 1.005, Schmitz↔Ojomo 1.038), which is why the summary says **5 of 7 voices have a
near twin**. Note an **internal inconsistency** in the artifacts: `distances.csv` gives Reed-Adams
vs Lockhart a cross-text distance of **1.157**, above the same-voice median, so that table alone
shows **zero** near twins while the per-voice table shows one. The generator/scoring script was not
kept (it lived in `/tmp/opencode`, wiped by the 17:00 harness restart), so which computation is
authoritative cannot be settled from the artifacts — the conservative reading is that the closest
pair is roughly at the same-voice noise floor.

### 1.3 Can a listener tell them apart?

**Not measured.** The blind set exists (`blind/index.html`, `blind/key.json`, 48 pair wavs) and is
well formed: 20 different-person pairs with the **same sentence** on both sides, plus 4
same-voice controls where the same person reads **different sentences**, so the controls test
following a voice across content. Pair files and key agree (e.g. the 4 "same" pairs share the voice
and differ only by sentence).

But **no listener has answered it and there is no response artifact**: no answers file, no export,
and `index.html` stores the checkboxes only in browser `localStorage` (`mu-voice-marks`), so even if
JR marked pairs the marks could not be recovered into the repository. The page also cannot be
scored by a third party. Two earlier defects are gone in the 17:04 rebuild (the page now says 24
pairs and "Pairs 01–20 are different people", matching the key; the 16:33 page said 24 pairs but
held 14).

So the only evidence on human distinctness is indirect: **2.4 % of passage pairs (1 of 42) fall
inside the same-voice noise floor, and 5 of 7 voices have their nearest same-text neighbour at or
below it.** That is consistent with "7 voices are mostly tellable apart", but it is a machine
measure of the audio, not a listener verdict, and the doc's pass criterion is JR's ear.

### 1.4 Speed on CPU (the doc's second gate)

| | Result (`summary.json` → `speech`) | Gate |
|---|---|---|
| Time to first **sentence** | median **2.60 s**, max 3.51 s | < 0.3 s → **fail** |
| Time to first audio (short text) | median **0.69 s**, max 1.04 s | < 0.3 s → **fail** |
| Real-time factor, wall | median **1.58** | < 1.0 → **fail** |
| Real-time factor, CPU | median 1.25, max 1.55 | — |
| Audio rendered | 110.6 s | — |

The engine yields per sentence, so the 2.60 s figure is "time to the first whole sentence", not the
model's first frame — the honest comparison to the 300 ms budget is still a fail. **The measurement
was taken under heavy contention: load average 19.6 / 22.1 / 10.7 at the end**, with other sessions
running diffusion models and a test suite. RTF 1.25 on 4 threads is the more portable number, and it
is still **slower than real time**, so live speech on this CPU is not viable. A quiet machine and
more threads would improve both figures; whether they reach 0.3 s TTFA is untested.

### 1.5 Scaling to 2,847 players

The manifest projects the recipe space analytically (`summary.json` → `scaling`): it samples
random recipes at each population size and maps nearest-neighbour recipe distance to expected MFCC
distance. The clash threshold is the **same-voice median, 1.047**, and the recipe distance needed
to clear it is **0.300**.

| Population | Nearest-neighbour recipe distance (median) | Projected nearest MFCC (median) | Voices with a same-sounding neighbour |
|---|---|---|---|
| 36 | 0.434 | 1.138 | **11.1 %** (~4 voices) |
| 100 | 0.326 | 1.065 | **43 %** |
| 500 | 0.200 | 0.978 | **79.2 %** |
| 2,847 | **0.104** | 0.912 | **97.7 %** (~2,781 voices) |

At 2,847 the median nearest neighbour is **2.9× closer than the distance that clears the threshold**
(0.104 vs 0.300). In other words: **this 2-base blend space, at these pitch/rate bounds, cannot give
2,847 globally distinct voices** — almost every player would have someone who sounds like him. The
projection rests on a weak fit (Spearman 0.52), so treat the percentages as orders of magnitude, not
precision; the direction is not in doubt, because the recipe space itself is finite and the draws
crowd as N grows.

**Same-conversation distinctness is the criterion the doc actually cares about**, and it survives
much longer: sampling 400 groups of 6 (5 players + a GM), only **22 groups (5.5 %)** violated the
minimum-distance constraint before a redraw, with a median group minimum distance of 0.551 and at
most 2 extra draws. That is a promising result for team-sized casts — but it was measured at group
size 6 and 36 voices, not at 2,847 with 53-man rosters plus staff, and no group size above 6 was
tested.

**Cost of rendering the full league** (one 8 s passage each, from the measured medians):

- 7.89 s audio × RTF 1.58 wall = **12.5 s a voice** → 2,847 voices = **~9.9 h** wall; using CPU time
  (RTF 1.25) **~7.8 h**. Two passages each doubles that; pre-rendering is not required if synthesis
  is on demand.
- Storage if pre-rendered: ~0.76 MB a voice (two passages) → **~2.2 GB** for the league.
- On demand, one 8 s line costs ~10–12 s of CPU, i.e. **cannot keep up with real time** — a live
  conversation would need a faster machine, a GPU, a smaller model, or asynchronous voice memos.

### 1.6 Verdict against the doc's gates

- **Distinct voices:** *partial.* The machine proxy is well inside the doc's < 10 % gate at this
  size (2.4 % of passage pairs sit at the same-voice noise floor), and the same-team constraint is
  cheap at group size 6. But only JR's ear decides that gate, **and it is unmeasured** (no
  responses), so §7's "pass" cannot be declared. Global distinctness **fails by 36–100 voices** and
  is hopeless at 2,847 without a wider base corpus or a different model.
- **Speed:** *fail as measured* (TTFA 2.6 s, RTF 1.58) on a loaded CPU; needs a re-measure on a
  quiet machine before it is treated as a property of Kokoro rather than of this box.
- **Reply latency (§7.3) and hard names (§7.4):** **not run** — no artifact exists.

### 1.7 What is missing (exact)

1. `blind/answers.json` (or any export) — the blind listen has **no recorded responses**; the page
   writes marks to `localStorage` only and has no export control.
2. The **generator/scoring script** — not on disk, so the MFCC parameters (coefficient count,
   windowing, chunking) cannot be audited; numbers are as `summary.json` reports them.
3. `ablate/` — the manifest advertises "same blends, pitch 0 / rate 1" but the directory is absent
   and `blend_only_ablation` is **null**, so the ablation ("does the blend or the pitch/rate do the
   work?") was never computed.
4. **The 36-voice arm**: 30 players + 6 GMs were planned, 7 voices were rendered. The scaling
   numbers at 36/100/500 are **projections, not renders**.
5. `§7.3` reply-latency and `§7.4` name-pronunciation runs.

---

## 2. Portrait aging — two routes, +4/+8/+12 years

### 2.1 The requested answers

| Question | Answer from the artifacts |
|---|---|
| Route 1 ArcFace cosine at +4/+8/+12 | **No data.** Zero aged images exist. |
| Route 2 ArcFace cosine at +4/+8/+12 | **No data.** Zero aged images exist; route 2 could not run (see §2.3). |
| How many passed the ≥ 0.6 gate at +12 | **Not measurable.** 0 images were scored — this is *not* "0 of 15 failed". |
| Which route won | **No contest held.** |
| Is it shippable | **No, not today**: no image has been produced, so the gate is unmet — not failed. |

`data/reference/portrait_aging/` holds **no generated image**: `route1/` and `route2/` are empty,
`crops/route1/` and `crops/route2/` are empty, `crops/` contains two throwaway smoke-test crops
(`130.png`, `370.png`), and **`scores.csv` and the two `contact_sheet_route*.png` files do not
exist**. The scoring code is written (`scripts/run_experiment.py`: ArcFace cosine via insightface
buffalo_l, cheek-patch CIE76/CIEDE2000 ΔE, buffalo_l age estimate, head-only re-splice through a
feathered ellipse) but it has never had an image to score.

### 2.2 What does exist, and it is real work

The **input selection** is complete and usable:

- `measurements.jsonl` — **1,202 candidate headshots scanned, 1,201 usable** (one face failed),
  detection score median 0.906, ITA (individual typology angle) from −48.6 to +49.7, median −0.2.
  Survey brackets: deep brown 711, medium tan 250, medium-deep brown 156, light-olive 84.
- `sample.json` — **the 15 headshots the experiment would use**, 3 per ITA quintile (quintile edges
  −29.9 / −6.3 / 11.4 / 33.5 over the 1,201-face pool): 5 QBs (Hurts, Burrow, Darnold, Jackson,
  Herbert), 3 HBs, and one each of RT, MIKE, CB, LEDG, WR, C, SS; ages 22–29. That matches the
  doc's sample design (3 per tone bracket, QBs and specialists, veterans and young players). The
  quintile labels reuse the survey's names plus a fifth, `light` (ITA above 33.5), which is why
  three sampled players are labelled `light` although the survey's own bracket field has no such
  bucket; the stratification itself is finer than the doc asked for, not coarser.

So the *selection* half of the experiment is done; the *aging and scoring* half has produced
nothing.

### 2.3 Why nothing was scored

- **Route 1 (SDXL img2img + IP-Adapter FaceID)** is the one route with its weights in place
  (`~/.cache/mu_portrait_aging/models/ip-adapter-faceid-plusv2_sdxl.bin`, 1.49 GB). A
  **single-player smoke test** (`--route 1 --players 370 --years 4`, 20-minute timeout) was started
  at **17:05:32**, produced its crop but no aged image, and was relaunched at **17:08:02**; at the
  cutoff it had produced **no aged image**. The GPU was held by the article-illustration run
  (M-1470: local SDXL, ~15 GB peak), and the aging session's own rule is not to start SDXL under
  ~4 GB free (M-1468).
- **Route 2 (HRFAE first pass + SDXL cleanup)** is **blocked on a missing source tree**: the
  weights file `hrface_checkpoint.pth` (51.6 MB) is present, but the HRFAE repository archive
  `~/.cache/mu_portrait_aging/hrface.tar.gz` (2.55 MB) was **never extracted**, so
  `~/.cache/mu_portrait_aging/HRFAE-master/` does not exist and `HRFAEAger` cannot import `trainer`
  or read `configs/001.yaml`. Route 2 has never executed.

### 2.4 Is it shippable?

**Unknown, and the artifacts give no basis to say yes.** The doc's decision rule is "all three
criteria pass in at least 13 of 15 → write the plan; failures concentrated in one tone bracket →
stop". None of the three criteria (ArcFace cosine ≥ 0.6 at +12, cheek ΔE < 5, JR's blind "same man,
older?" contact sheet) has been measured on a single image. The licensing constraint also stands
unchanged: this is local, offline, personal use only, and the doc's §5.3 likeness rule applies to
anything published.

### 2.5 What is missing (exact)

1. `route1/{id}_{04,08,12}.png` — **45 images** for the 15 sampled players (+4/+8/+12).
2. `route2/{id}_{04,08,12}.png` — **45 images**, after extracting HRFAE into
   `~/.cache/mu_portrait_aging/HRFAE-master/`.
3. `scores.csv` — one row per route/offset with `cosine`, `de76`, `de2000`, `age_est`, `det`
   (`run_experiment.py --score-only` writes it; it needs the images first).
4. `contact_sheet_route1.png`, `contact_sheet_route2.png` — the material for JR's blind read.
5. A **GPU window** large enough for SDXL (~4–15 GB free, depending on offload), i.e. not while
   another diffusion run holds the card.

### 2.6 Correction to the board record

M-1433 (orchestrator-3) reads the portrait artifact as "**766 rows measured, both routes**". That is
wrong, and it matters because it is the line a reader would trust: the rows in `measurements.jsonl`
are the **input survey** (face box, yaw, ITA, cheek RGB) of 1,202 candidate headshots — 1,201
usable — and the file has since finished at that count. No row contains a route, an age offset or a
cosine. The aging session itself posted the same correction (M-1468).

---

## 3. Article illustrations

Written up separately by `exp-article-art-2` in **`docs/reference/ARTICLE_ART_EXPERIMENT.md`**
(local SDXL, no cloud key). It is not duplicated here.

---

## 4. What would finish these two

- **Voice:** render the planned 36 voices, fix the blind page to **export answers to a file**, have
  JR listen once, and re-measure speed on a quiet machine. Only then can §7's voice pass/fail be
  called. For scale, the decision the numbers already force is whether per-conversation
  distinctness (cheap, and holds at team size) is enough, or whether the base corpus must be widened
  (Parler-made bases, a second model) before 2,847 is attempted.
- **Portrait:** extract HRFAE, get a GPU window after the art run, render 45 + 45 images, run
  `--score-only`, read the contact sheets with JR. Until then the gate has no numerator and no
  denominator.

## 5. Artifact index

| Path | What it is |
|---|---|
| `data/reference/voice_experiment/manifest.json` | run record + summary (counts, MFCC, speed, scaling, blind) |
| `data/reference/voice_experiment/measurement/{summary.json,voices.csv,distances.csv}` | the distinctness numbers per pair and per voice |
| `data/reference/voice_experiment/blind/{index.html,key.json,pair_NN_{A,B}.wav}` | the un-answered blind set (24 pairs) |
| `data/reference/voice_experiment/{voices,voices_b}/*.wav` | 7 voices × 2 passages |
| `data/reference/voice_experiment/{recipes.json,people.json}` | the recipes and the people they belong to |
| `data/reference/portrait_aging/measurements.jsonl` | the 1,202-headshot input survey (not results) |
| `data/reference/portrait_aging/sample.json` | the 15 sampled headshots, 3 per ITA quintile |
| `data/reference/portrait_aging/scripts/{select_sample.py,run_experiment.py}` | selection and the two-route aging/scoring runner |
| `data/reference/portrait_aging/{route1,route2}/` | **empty** — no aged images |
