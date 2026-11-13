# Kokoro voice experiment: are 36 blended voices distinguishable?

**Question (JR, 2026-11-13, via M-1429):** `VOICE_AGENTS_FEASIBILITY.md` §7 asks one thing before any voice build:
can voices blended from Kokoro's small set of male base voices be **told apart**? If they cannot, "talk to any of
2,847 players" shrinks to "everyone sounds like one of a few dozen men".

**Status:** experiment done, 2026-11-13, CPU only, no PC, no product code. The **blind listen is JR's to do** —
this note reports the machine measures and what the ear test needs to confirm. Author:
`deepseek-v4.1-flash (exp-voice-kokoro)`.

**Short answer:**
1. **Yes, they are acoustically distinguishable, with one caveat.** A simple MFCC speaker verifier separates a
   voice from its own second recording against other voices at **EER 11.4 %** (d′ = 2.45). By pair: **12 of 1,260
   pairs (1.0 %)** are closer than two recordings of the same person — the doc's "fewer than 10 % of pairs clash"
   line passes on that reading. On the looser reading (the operating point where 10 % of same-person pairs would
   be missed) **11.7 %** of pairs get called the same person, which is just over the line. JR's ear decides which
   reading is right.
2. **The spread comes from the blend, not from pitch and rate.** Setting pitch to 0 and rate to 1 for the same
   blends keeps **96 %** of the median voice-to-voice distance. Pitch and rate add 4 % — so widening them, the
   obvious lever, buys almost nothing and risks the "sounds processed" failure.
3. **The weight-vector distance is a weak guard.** Recipe distance predicts acoustic distance at only
   **ρ = 0.47** (cross-text), and the six closest-sounding pairs include recipe distances of 0.64–0.70, well
   above the 0.25 redraw threshold. A build should check the **rendered audio**, not the weights.
4. **Scaling to 2,847 works per conversation and does not work globally.** The pair-clash rate is a property of
   the recipe space (≈1 % of random pairs), so expected twins per player grows with the cast: **0.35 at 36
   voices, ~28 at 2,847**. Inside a 6-person conversation the guard removes it at a cost of **0–2 extra draws**.
   A league where every player is globally unique is out of reach with 9 bases; nobody needs that.
5. **CPU speed is fine for asynchronous voice, marginal for live calls.** 5–6× faster than real time on an idle
   16-core CPU; **0.18 s** to first audio for "Yeah.", **0.21 s** for "Here is the thing.", **0.33 s** for a
   full six-word sentence. Only the last misses the doc's 300 ms line, and clause-level chunking plus
   pre-rendered fillers fix it.

---

## 1. What was run

| Item | Value |
|---|---|
| Model | `hexgrad/Kokoro-82M` v1.0, Kokoro python package 0.9.4, torch 2.15.0+cpu |
| Device | CPU only, 16 cores, no GPU, no PC (`torch.set_num_threads(4)` for the batch run) |
| Base pool | **9 American male voices** (`am_adam, am_echo, am_eric, am_fenrir, am_liam, am_michael, am_onyx, am_puck, am_santa`). The 4 British male voices were left out, since NFL players are American; Kokoro v1.0 ships 54 voices, exactly 9 + 4 English male, as §3.3 estimated |
| Cast | **30 players** drawn from the real roster (`madden_mu2026`, 2,847 active players; deterministic draw `md5(id \|\| 'mu-voice-v1')`), ages 22–32, 22 teams; **6 GMs** from `data/gm_voices_2026.json`, teams AZ, CHI, JAX, KC, NYG, TB |
| Recipe | 2–3 bases, weights in [0.20, 0.80]; pitch ±1.0 semitone; rate 0.92–1.08; pitch lowered and rate slowed with age; same-team / same-conversation redraw at recipe distance ≥ 0.25 |
| Pitch applied | resample by `2^(semitones/12)` with the generation speed set to `rate / pitch`, so duration follows `rate` only. Realised pitch matches the recipe to **0.06 semitones median, 0.40 max** (measured F0, `measurement/f0_shift.json`); rendered F0 range 94–157 Hz |
| Text | passage A: "We need to be better on third down. When the pocket gets tight I have to find the check-down, keep the drive alive, and trust the man next to me." passage B (different words, same voice): "You have to earn it every single week. Nobody in this building is going to hand you a job because of what you did last season." |
| Reproduce | scripts and the throwaway venv are in `/home/jrereyi/.cache/mu-voice-exp/` (not committed, per the brief); outputs in `data/reference/voice_experiment/` |

**Environment note for a build:** Python 3.14 has no `spacy`/`blis` wheels, and Kokoro's English G2P needs
`en_core_web_sm`, so this ran on a `uv`-provisioned Python 3.12. Nothing else was tricky.

## 2. What JR has in front of him

`data/reference/voice_experiment/` (git-ignored, 49 MB):

- **`blind/index.html`** — open it in a browser (a **Download answers (JSON)** button saves what you marked). 24 pairs in random order: 20 different people reading the same
  sentence, and 4 controls where **both sides are the same person** on different sentences (to check the voice
  is followable across content). Then **6 "hard pairs"**: the pairs the measure called the closest in the whole
  set — these are the ones worth a verdict. Mark a pair only if it sounds like the same person; note anything
  processed. Marks persist in `localStorage`; the answer key and the recipes are in a collapsed section at the
  bottom and in `blind/key.json`.
- **`voices/*.wav`** — the 36 voices, passage A, named `p_<id>_<name>_<team>.wav` / `gm_<team>_<name>.wav`.
- **`voices_b/*.wav`** — the same 36 on different text (the verification trials).
- **`ablate/*.wav`** — the same blends with pitch 0 / rate 1 (what the blend alone sounds like).
- **`measurement/`** — `summary.json`, `distances.csv` (all 630 pairs), `voices.csv` (per voice), `f0_check.json`,
  `style_space.json`, `timing.json`, `ttfa_short.json`.

**Frozen copy.** The whole run is copied to `data/reference/voice_experiment_run_2026-11-13_36/` with
`SHA256SUMS` (168 wavs) and `FROZEN.txt`, so re-running the generator cannot change the numbers in this
note. Both directories are git-ignored; only this note is committed.

## 3. Are they distinguishable? (the measure)

Same-voice trials are passage A against the same person's passage B; different-voice trials are A against
everyone else's B. Both families speak different words, so content variance is in both — which is what a
listener faces in a conversation. Distances are Euclidean/sqrt(dim) over an MFCC supervector (13 cepstra +
13 deltas, mean and standard deviation over the utterance, globally standardised). Lower is closer.

| | median | p5 | p95 |
|---|---|---|---|
| **same voice** (A vs own B), n = 36 | **0.914** | 0.754 | 1.231 |
| **different voice** (A_i vs B_j), n = 1,260 | **1.489** | 1.050 | — |
| different voice, same text, n = 630 | 1.350 | — | — |

- **EER 11.4 %**, **d′ = 2.45** — a real separation, not a lucky draw (chance is 50 %).
- **Near-twin pairs: 12 of 1,260 (1.0 %)** are closer than a typical same-person pair. **9 of the 36 voices**
  have at least one such twin somewhere in the set.
- **Loose reading:** at the threshold where 10 % of same-person pairs would be rejected, **11.7 %** of
  different-voice pairs are accepted — just over the doc's 10 % line. This is the pessimistic number; the strict
  one is 1.0 %.

**What the spread is.** The distribution is unimodal and wide (0.76–2.21 across pairs), with no cluster of
identical voices — i.e. the blends fill the space rather than repeating a few points. The nearest pair in the
whole set (Quenton Nelson / Danny Pinter, both interior linemen) is a genuine near-twin: their recipes are
different weight vectors that land almost on the same style direction.

**Pitch and rate barely contribute.**

| variant | median same-text distance | vs full |
|---|---|---|
| full recipe | 1.350 | — |
| blend only (pitch 0, rate 1) | 1.301 | **96.4 %** |

So the distinctness is the weighted blend of base style vectors. This also means the "draw pitch by age" idea
(§3.1) is cosmetic rather than a distinctness lever — worth keeping for character, not for separation.

**The guard should not be on the weights.** Correlations with the acoustic distance (Spearman):

| predictor | cross-text | same-text |
|---|---|---|
| recipe distance (9 weights + pitch + rate) | **0.47** | 0.64 |
| blended style-vector distance | 0.52 | 0.64 |

The six closest-sounding pairs carry recipe distances of 0.089, 0.325, 0.422, **0.644, 0.679, 0.695** — five of
the six sit above the 0.25 redraw threshold. A recipe-level guard would have missed them. The reason is visible
in the base corpus itself: the 9 base style vectors are highly correlated, and **90 % of their variance sits in
6 components** (99 % in 8). Nine inputs, six real axes.

## 4. What it would take to scale to 2,847

Because recipes are drawn independently, the **pair**-clash rate is a property of the recipe space, not of the
cast size; what grows is each person's exposure to a twin.

| cast | expected near-twins per player | players with at least one twin |
|---|---|---|
| 36 (measured) | 0.33 | 9 of 36 (25 %) |
| 2,847 (extrapolated) | ~27 | ~100 % |

Inside a conversation of 6 (a GM, a coach, a few players), the chance that one of the 15 pairs clashes is about
**13 %** at the 1 % rate (84 % at the 11.7 % rate) — and the redraw guard removes it. Simulating 400 six-voice
groups from the real generator: **5.5 %** would have had a pair below the 0.25 recipe threshold, and enforcing
the guard cost a **median of 0 extra draws** and at most 2.

So the build is feasible at full scale, and it costs:

1. **Recipes:** 2,847 deterministic recipes, pure Python, under a second. ~1.4 MB of JSON.
2. **A rendered-voice guard, not a weight guard.** Render each new voice (≈2 s of audio), compute the same MFCC
   supervector, reject if it lands below the same-person floor against anyone in the same team or conversation.
   One-off cost: 2,847 × ~1.6 s of audio at RTF 0.2 ≈ **15 CPU-minutes**. This is the change that makes the
   guard correct.
3. **Fillers/tics pre-rendered:** 8 tics × 1.5 s × 2,847 ≈ 9.5 hours of audio, ≈ **2 CPU-hours**, ~137 MB at
   32 kbps — an overnight job, no GPU.
4. **More base voices if global near-uniqueness is ever wanted.** With 9 bases and 6 effective axes, every
   player has a twin somewhere in the league. §3.3's Parler-TTS route (dozens of new bases) is the lever; pitch
   and rate are not (see §3 above). Per-conversation distinctness, which is what a listener experiences, is
   already met.

## 5. Speed on CPU (the doc's second pass criterion)

Measured on this machine once it went idle (load average < 2, 24 kHz mono out):

| threads | synthesise | short 2.4 s line | 8.7 s passage | first audio |
|---|---|---|---|---|
| 4 | 6.4× real time | 0.157 s/audio-s | 0.223 | 0.375 s |
| **8** | **5.1–5.9× real time** | 0.169 | 0.197 | 0.402 s |
| 16 | 3.8× real time | 0.268 | 0.266 | 0.64 s |

Time to first audio, 8 threads, by how much text is in the first chunk: **0.184 s** ("Yeah."), **0.212 s**
("Here is the thing."), **0.328 s** ("We have to be better on third down."). Kokoro's `KPipeline` yields a whole
sentence at a time, so the 0.328 s is the first-sentence cost, not the model's first frame.

- **Faster than real time: yes, comfortably** (5× on 8 threads). 16 threads is worse — oversubscribed, and it
  burns 4 CPU-seconds per audio second.
- **Under 300 ms to first audio: only for short openers.** A build should chunk replies at the clause and open
  with a pre-rendered filler, which is exactly the plan in §2.1 of the feasibility doc.
- These are single-process numbers. Under the heavy load of the other experiment sessions (load average 40+)
  the same code measured 1.2–1.6 s per audio second in wall time, i.e. **slower than real time** — so a machine
  sharing the CPU with other work needs the queue and the cache, not a live-call assumption.

## 6. Limits of this measurement

- **The measure is a crude proxy.** MFCC supervectors are not a speaker-embedding model. The same-voice median
  (0.914) is only 0.61× the different-voice median (1.489); a real embedding (ECAPA/x-vector) would
  separate far better. Read the 11.4 % EER as "the acoustic signal is there and measurable", not as a
  listener's confusion rate. **The blind listen is the verdict.**
- **One sentence pair, one model version, one machine.** No British or non-English bases, no laughing/emotional
  text, no long-form speech.
- **The pitch step is a resample**, which shifts formants along with F0. At ±1 semitone that is mild and part of
  why voices separate; the product should use a formant-preserving shift (PSOLA/phase vocoder) so pitch and
  timbre can be varied independently.
- **Content is a large part of the distance:** the same text read by different people (1.350) sits only
  1.5× away from different text read by the same person (0.914) — so a per-word or per-clause A/B would
  mislead, and any future guard needs at least a full sentence.
- No `PROJECT_SPEC.md` change: this is an experiment note, and the spec describes the product, not one-off
  measurements.

## 7. Verdict against §7

| §7 criterion | Result |
|---|---|
| Fewer than ~10 % of pairs clash | **Pass on the strict reading (1.0 %), marginal fail on the loose one (11.7 %)** — JR's ear decides |
| No voice sounds processed | **Not machine-checkable.** Nothing obvious in the audio (peaks normalised, no clipping, F0 on target); JR's blind test asks for exactly this |
| Time to first audio < 300 ms | **Met for short openers (0.18–0.21 s), not for a full sentence (0.33 s)** |
| Faster than real time on CPU | **Yes: 5–6× on 8 threads** |

If JR's ear agrees with the strict reading, the voice route in `VOICE_AGENTS_FEASIBILITY.md` stands, with two
changes to §9's build outline: **guard on rendered audio**, and **do not widen pitch/rate**.
