# Experiment results — 2026-11-13

Three of the "cheapest decisive experiments" in the feasibility docs were run on JR's machine on
2026-11-13 (board M-1429): **voice distinctness** (`VOICE_AGENTS_FEASIBILITY.md` §7),
**portrait aging** (`PORTRAIT_AGING_EXPLORATION.md`, "The cheapest experiment"), and **article
illustrations** (`ART_AND_AUDIO_FEASIBILITY.md` A9). This note writes up the first two from the
artifacts on disk; the art experiment has its own note — see §3.

**Provenance and rules of this note.** Nothing here was re-run. Every number is read from a file
under `data/reference/` (git-ignored, so not in git history) and is attributed to the file it came
from. Two things about the artifacts matter before any number is trusted:

- **The voice directory is not stable.** It was generated at 16:33 (5 voices, 14 blind pairs),
  rewritten at **17:04** (7 voices, 24 pairs) and again at **17:09:26**, and was **emptied again at
  17:10** for a fourth render. This note reports the **17:09:26 revision**, the last complete one
  read, and its numbers are quoted from `measurement/summary.json` as it stood then. The revisions
  move: EER was 14.3 % at 17:04 and 10.7 % at 17:09, the chunk-level cross-check and the pair table
  were dropped in the 17:09 pass, and the scaling block gained a second fit. The run must be
  **frozen and copied before it is treated as a published result**; what follows is what the last
  revision said, not a number that will still hold when the renderer stops. **Done at 18:18 EST:**
  the final 36-voice run is copied to `data/reference/voice_experiment_run_2026-11-13_36/` with
  `SHA256SUMS`; §1 now carries a superseded banner pointing at
  `VOICE_EXPERIMENT_KOKORO_2026-11-13.md`.
- **The portrait directory contains no aged image and no score of any kind.** It holds the
  headshot-selection survey and the 15-player sample; a single-player smoke test was in flight. The
  aging questions therefore have no answers, and §2 says exactly what is missing rather than
  filling the table with guesses.

---

## 1. Voice distinctness — Kokoro-82M blended voices

> **Superseded 2026-11-13 18:20 — the planned 36-voice run is complete.** This section reports the
> intermediate **7-voice** revision (17:09:26), because that was the last complete one when it was
> written. The final run is **30 players + 6 GMs**, two passages each, frozen at
> `data/reference/voice_experiment_run_2026-11-13_36/` (168 wavs, `SHA256SUMS`, `FROZEN.txt`). Its
> results are in **`docs/reference/VOICE_EXPERIMENT_KOKORO_2026-11-13.md`** (`fa540bcb`): EER
> **11.4 %**, d′ 2.45, **12 of 1,260 pairs (1.0 %)** closer than a typical same-person pair, the blend
> carrying **96 %** of the spread, CPU 5–6× real time. The blind set there is 24 shuffled pairs plus
> the 6 machine-detected near-twin pairs, and the page now has an answer export. **Read that note;
> the numbers below are the earlier revision** (the two agree on every trend, and differ in the
> detail a larger cast exposes). **Follow-up 2026-11-13:** JR's ear said the voices "skew too high,
> don't really sound like male voices"; the timbre cause and a deepening-dose A/B set are in
> **`docs/reference/VOICE_EXPERIMENT_KOKORO_DEEPENING_2026-11-13.md`** (listen:
> `data/reference/voice_experiment/dose/index.html`). JR chose the **`strong`** dose; the full 36
> re-rendered under it is `data/reference/voice_experiment_strong36/`. He also flagged that the voices
> still all share one accent — the accent-capable TTS scouting is in
> **`docs/reference/VOICE_ACCENT_SCOUT_2026-11-13.md`**.

### 1.0 The 7-voice revision (kept for provenance)

### 1.1 What was generated

| | Plan (`VOICE_AGENTS_FEASIBILITY.md` §7) | Delivered (17:09 revision) |
|---|---|---|
| Voices | 36 (30 players + 6 GMs) | **7** (5 players + 2 GMs) |
| Passages per voice | 1 sentence each | **2** (`voices/` passage A, `voices_b/` passage B, different text) |
| Blind set | shuffled pairs | **24 pairs** (20 different people + 4 same-voice controls), 48 wavs |
| Distinctness measure | "pairs that sound like the same person" | MFCC distance + EER/d′, plus the blind set (unanswered) |

All 7 voices are 24 kHz mono 16-bit wavs, rendered from recipes of **two bases each** (the doc
allows 2–3), pitch −0.85 to +0.59 semitones, rate 0.948–1.039, **one attempt each** (no recipe was
redrawn). Engine: kokoro 0.9.4, torch 2.15.0+cpu, **4 CPU threads, no GPU**.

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
That matters for §1.5.

### 1.2 The measure and its spread

The measure is **MFCC distance between rendered wavs** (`measurement/summary.json` → `mfcc`). The
comparison is between two distributions:

- **same voice, different text** — passage A vs passage B of one person: the noise floor (how far
  one voice drifts across content);
- **different voices** — every cross-person combination, across passages.

| Distribution | n | min | p5 | median | p95 | max |
|---|---|---|---|---|---|---|
| Same voice, A vs B | 7 | 0.839 | 0.839 | **1.067** | 1.193 | 1.193 |
| Different voices, cross-passage | 42 | **0.929** | 1.155 | **1.625** | — | — |
| Different voices, same text | 21 | 0.875 | — | 1.407 | — | 1.827 |
| Recipe distance (weight space, 0–2) | 21 | 0.644 | 0.754 | 1.067 | 1.329 | 1.344 |

(The last row is from the 17:04 pair table; the recipes are identical in every revision, so their
distances do not move. Dashes are statistics the final summary does not print — the row table that
carried them was dropped in the 17:09 pass.)

- **EER 10.7 %** at a threshold of 1.151; **d′ 2.72**; false-accept rate at 10 % false-reject
  **4.8 %** (threshold 1.138). With only 7 same-voice trials, each trial is worth 14.3 percentage
  points, so the EER is a coarse estimate and sits right at the doc's 10 % line.
- Recipe distance and MFCC distance correlate only **moderately: Spearman 0.53** — a bigger recipe
  difference does not reliably mean a more distinct voice.
- **Short-chunk identity is unmeasured in the final revision.** The 17:04 pass computed a
  chunk-level cross-check (EER 52.4 %, d′ −0.07, i.e. chance); the 17:09 summary sets it to `null`,
  so the question "does a short line still carry the voice?" currently has no answer. If the 17:04
  figure was right, the separation above exists only over whole ~8 s utterances.

**Near twins.** **1 near-twin pair of 42 passage pairs (2.4 %)**, and **5 of 7 voices** have their
nearest same-text neighbour at or below the same-voice median (`mfcc`: `near_twin_pairs` 1,
`voices_with_a_near_twin` 5). The closest pair is at **0.929**, just under the 1.067 floor. In the
17:04 revision the pair table and the per-voice nearest-neighbour figure disagreed about the same
pair (1.157 vs 0.961 — one table computed cross-passage pairs, the other per-voice minima), and the
17:09 pass kept only the per-voice figure, so **which pair is the near twin cannot be re-derived
from the final artifact**. The conservative reading: one pair of 21 sits at the noise floor.

### 1.3 Can a listener tell them apart?

**Not measured.** A blind set was built (`blind/index.html`, `blind/key.json`, 48 pair wavs): 20
different-person pairs with the **same sentence** on both sides, plus 4 same-voice controls where
the same person reads **different sentences**, so the controls test following a voice across
content. It was well formed in the 17:04 and 17:09 revisions (24 pairs, 20 + 4, key and pair files
agreeing), but **the run is being regenerated again at this writing** (only `voices/` and
`voices_b/` were on disk at 17:10, with no manifest), so the set is not durably on disk.

No revision shipped a **response artifact**: no answers file, no export, and `index.html` stored the
checkboxes only in browser `localStorage` (`mu-voice-marks`), so even if JR had marked pairs the
marks could not be recovered into the repository, and nobody else can score the page. One earlier
defect is gone in the rebuilds: the 16:33 page said "24 pairs" while holding 14.

So the only evidence on human distinctness is indirect: **2.4 % of passage pairs (1 of 42) fall
inside the same-voice noise floor, and 5 of 7 voices have their nearest same-text neighbour at or
below it.** That is consistent with "7 voices are mostly tellable apart", but it is a machine
measure of the audio, not a listener verdict, and the doc's pass criterion is JR's ear.

### 1.4 Speed on CPU (the doc's second gate)

| | Result (`summary.json` → `speech`, 17:09) | Gate |
|---|---|---|
| Time to first **sentence** | median **2.93 s**, max 6.24 s | < 0.3 s → **fail** |
| Time to first audio (short text) | median **0.64 s**, max 0.96 s | < 0.3 s → **fail** |
| Real-time factor, wall | median **1.87** | < 1.0 → **fail** |
| Real-time factor, CPU | median 1.48, max 2.48 | — |
| Audio rendered | 110.6 s in 14 wavs | — |

The engine yields per sentence, so the 2.93 s figure is "time to the first whole sentence", not the
model's first frame — the comparison to the 300 ms budget is still a fail. **The measurement was
taken under contention: load average 10.9 / 15.6 / 11.0 at the end**, with other sessions running
diffusion models and a test suite; the 17:04 pass, under load ~20, was slower still (TTFA 2.60 s,
RTF 1.58). RTF 1.48 on 4 threads is the more portable number, and it is **slower than real time**,
so live speech on this CPU is not viable. A quiet machine and more threads would improve both
figures; whether they reach 0.3 s TTFA is untested.

### 1.5 Scaling to 2,847 players

The artifact projects the recipe space (`summary.json` → `scaling`): it samples random recipes at
each population size and maps nearest-neighbour recipe distance to expected MFCC distance. The
**fit-free** part is solid — it is spacing in the recipe space:

| Population | Nearest-neighbour recipe distance, median | Measured recipe distances among the 7 voices |
|---|---|---|
| 7 (measured) | — | 0.644 – 1.344 (min 0.644) |
| 36 | 0.434 | — |
| 100 | 0.326 | — |
| 500 | 0.200 | — |
| 2,847 | **0.104** | — |

At 2,847 the typical nearest neighbour is **0.104 in recipe space — 6× below the smallest separation
measured among the 7 real voices** (0.644). The recipe space closes long before the roster does.

The audio projection depends on a weak linear fit (Spearman 0.53) and the artifact prints **two**,
which disagree sharply:

| Population | Projected nearest MFCC, free fit | Voices below the 1.067 floor | Projected nearest MFCC, through-origin fit | Voices below the floor |
|---|---|---|---|---|
| 36 | 1.134 | **11.1 %** (~4 voices) | 0.638 | **97.2 %** |
| 100 | 1.058 | **51 %** | 0.480 | **100 %** |
| 500 | 0.969 | **90.2 %** | 0.294 | **100 %** |
| 2,847 | 0.901 | **99.4 %** | 0.153 | **100 %** |

The through-origin fit (slope 1.47, no intercept) is **not credible at small N**: it forces MFCC
distance to zero when the recipes are identical, while the measured same-voice floor is ~1.07, and
it predicts that 97 % of 36 voices already sound alike — against 1 pair in 42 measured at 7. It is
the artifact's headline column, which is a presentation defect; the free fit (0.707·d + 0.827) is
the one to read, and even it is extrapolating below the measured recipe distances (the artifact's
own `note` says so). Under the free fit, the recipe distance needed to clear the floor is
**≈0.34**, against a median nearest distance of 0.104 at 2,847.

Either way the conclusion for global distinctness is the same: **this 2-base blend space, at these
pitch/rate bounds, cannot give 2,847 voices a listener could tell apart** — by 100 voices roughly
half of them have a neighbour at the same-voice floor, and by 2,847 essentially all do.

**Same-conversation distinctness is the criterion the doc actually cares about**, and it survives
much longer: sampling 400 groups of 6 (5 players + a GM), only **22 groups (5.5 %)** violated the
minimum-distance constraint before a redraw, with a median group minimum distance of 0.551 and at
most 2 extra draws. That is a promising result for team-sized casts — but it was measured at group
size 6 and 36 voices, not at 2,847 with 53-man rosters plus staff, and no group size above 6 was
tested.

**Cost of rendering the full league** (one 8 s passage each, from the measured medians):

- 7.89 s audio × RTF 1.87 wall = **14.8 s a voice** → 2,847 voices = **~11.7 h** wall; using CPU
  time (RTF 1.48) **~9.2 h**. Two passages each doubles that (~23 h wall); pre-rendering is not
  required if synthesis is on demand.
- Storage if pre-rendered: ~0.76 MB a voice (two passages) → **~2.2 GB** for the league.
- On demand, one 8 s line costs ~12–15 s of CPU, i.e. **cannot keep up with real time** — a live
  conversation would need a faster machine, a GPU, a smaller model, or asynchronous voice memos.

### 1.6 Verdict against the doc's gates

- **Distinct voices:** *partial.* The machine proxy is at the doc's edge at this size (2.4 % of
  passage pairs at the same-voice floor, EER 10.7 %), and the same-team constraint is cheap at
  group size 6. But only JR's ear decides that gate, **and it is unmeasured** (no responses), so
  §7's "pass" cannot be declared. Global distinctness **fails by 36 voices** (~4 of 36 at the floor
  under the free fit) and is hopeless at 2,847 without a wider base corpus or a different model.
- **Speed:** *fail as measured* (TTFA 2.9 s, RTF 1.87) on a loaded CPU; needs a re-measure on a
  quiet machine before it is treated as a property of Kokoro rather than of this box.
- **Reply latency (§7.3) and hard names (§7.4):** **not run** — no artifact exists.

### 1.7 What is missing (exact)

1. A **frozen copy of the run**: the directory was rewritten three times in 37 minutes and is empty
   at this writing, so none of these numbers is currently reproducible from disk.
2. `blind/answers.json` (or any export) — the blind listen has **no recorded responses**; the page
   writes marks to `localStorage` only and has no export control.
3. The **generator/scoring script** — not on disk, so the MFCC parameters (coefficient count,
   windowing, chunking, and why the numbers moved between 17:04 and 17:09) cannot be audited.
4. `ablate/` — the manifest advertises "same blends, pitch 0 / rate 1" but the directory is absent
   and `blend_only_ablation` is **null**, so the ablation ("does the blend or the pitch/rate do the
   work?") was never computed.
5. **The 36-voice arm**: 30 players + 6 GMs were planned, 7 voices were rendered. Every scaling
   figure above 7 is a **projection, not a render**.
6. `§7.3` reply-latency and `§7.4` name-pronunciation runs.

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

**No, not on this evidence — and the evidence is absent, not negative.** The doc's decision rule is
"all three criteria pass in at least 13 of 15 → write the plan; failures concentrated in one tone
bracket → stop". None of the three criteria (ArcFace cosine ≥ 0.6 at +12, cheek ΔE < 5, JR's blind
"same man, older?" contact sheet) has been measured on a single image. The licensing constraint
also stands unchanged: this is local, offline, personal use only, and the doc's §5.3 likeness rule
applies to anything published.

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

- **Voice:** freeze and copy the run, render the planned 36 voices, fix the blind page to **export
  answers to a file**, have JR listen once, and re-measure speed on a quiet machine. Only then can
  §7's voice pass/fail be called. For scale, the decision the numbers already force is whether
  per-conversation distinctness (cheap, and it holds at team size) is enough, or whether the base
  corpus must be widened (Parler-made bases, a second model) before 2,847 is attempted.
- **Portrait:** extract HRFAE, get a GPU window after the art run, render 45 + 45 images, run
  `--score-only`, read the contact sheets with JR. Until then the gate has no numerator and no
  denominator.

## 5. Artifact index

All paths are under `data/reference/`. The voice directory was being regenerated at 17:10 (only
`voices/` and `voices_b/` present, no manifest), so the "17:09 revision" column describes what was
there minutes earlier, not what is there now.

| Path | What it is |
|---|---|
| `voice_experiment/manifest.json` | run record + summary (counts, MFCC, speed, scaling, blind) |
| `voice_experiment/measurement/summary.json` | the distinctness numbers of the 17:09 revision |
| `voice_experiment/measurement/{voices.csv,distances.csv}` | per-voice and per-pair tables (17:04 revision; not re-read after 17:09) |
| `voice_experiment/blind/{index.html,key.json,pair_NN_{A,B}.wav}` | the un-answered blind set (24 pairs), rebuilt at 17:09, deleted at 17:10 |
| `voice_experiment/{voices,voices_b}/*.wav` | 7 voices × 2 passages |
| `voice_experiment/{recipes.json,people.json}` | the recipes and the people they belong to |
| `portrait_aging/measurements.jsonl` | the 1,202-headshot input survey (not results) |
| `portrait_aging/sample.json` | the 15 sampled headshots, 3 per ITA quintile |
| `portrait_aging/scripts/{select_sample.py,run_experiment.py}` | selection and the two-route aging/scoring runner |
| `portrait_aging/{route1,route2}/` | **empty** — no aged images |
