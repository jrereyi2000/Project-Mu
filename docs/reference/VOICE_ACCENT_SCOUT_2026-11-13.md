# Accent-capable TTS scouting report — regional / cultural accents for voices

**Why this note exists (2026-11-13):** JR listened to the deepened 36 and, though the pitch/timbre fix
worked ("should be medium or strong" → chose **strong**), flagged the real gap: the voices *still* all
sound the same accent. Every voice is a blend of **9 American male** Kokoro bases. Deepening changes
pitch and timbre but **cannot change pronunciation** — blending weights and resampling never alter which
phonemes the model uses. So "all American" is baked into the base pool, not the recipe. This note
scouts what is actually available for accents, CPU-only, open-source-licensed, before any build.

**Constraint honored:** CPU-only, no PC, no product code, open source first. Accent must be a real
pronunciation difference, not a pitch/timbre trick.

**One-line finding:** country-level English accents (British, Indian, Australian) are **cheap and
available now** (MeloTTS, MIT). US *regional* accents (Southern, Boston, NY, Texas) are **not in any
mainstream open-source model** — getting them means voice cloning from a real speaker, a big step.

---

## 1. What "accent" is, and why Kokoro can't do it

An accent is **pronunciation**: which phonemes are used, their rhythm, vowel quality, prosody. Kokoro's
recipe lever (blend weights + pitch resample) changes *timbre and pitch only*, never phonemes. A blend of
`am_*` voices is still generic American pronunciation no matter how deep or rough it is. To get an accent
you must change the **base voice / G2P**, i.e. use a model that has the accent built in. That is the
whole of this scouting problem.

## 2. The candidates (2026 open source, CPU-feasible)

### 2.1 MeloTTS — the cheap, real accent win
- **License:** MIT (MyShell.ai / MIT). Commercial-safe, matches the project's permissive stance.
- **Accents (English):** **American, British, Indian, Australian, Default** — genuine G2P/accent variants,
  the same kind of difference Kokoro has between `lang_code='a'` (US) and `'b'` (GB), but with two more.
- **CPU:** real-time inference on CPU ("fast enough for CPU real-time inference"); RTF ~0.3 on 8 cores.
  Fits the existing CPU-only harness.
- **Fit:** drops straight into the current recipe concept — pick a *language* speaker (EN-US / EN-BR /
  EN_INDIA / EN-AU) instead of blending 9 `am_*` voices. Real, audible accent difference.
- **Limit:** the accents are **country** accents, not **US regional**. A British or Australian or Indian
  player sounds convincingly so; a Southern or Boston or New York player does not — those aren't in it.

### 2.2 Piper — per-voice models, but US regional is thin
- **License:** MIT, maintained by the Open Home Foundation (Home Assistant's voice).
- **Model:** one small VITS/ONNX file **per voice** (21–137 MB), 178 voices / 53 languages, very CPU-fast.
- **Accents:** a few "slightly regional American" voices and British northern/southern packs, but quality is
  uneven and the **US regional catalog is thin**. You can *train* a custom Southern/Boston voice, but
  training needs a GPU and a large corpus — violates the CPU-only constraint for this project.
- **Fit:** good as a *voice* engine, weak as an *accent* engine out of the box.

### 2.3 XTTS-v2 (Coqui) — the "foreign player speaks English" tool
- **License:** Coqui Public Model License — **more restrictive than MIT**, and Coqui (the company) is defunct;
  heavier licensing review needed.
- **Accents:** zero-shot voice cloning **and** a documented **L2-accent trick**: pick a language label
  (e.g. Hindi, Spanish) to get that foreign-accented English — the arXiv paper "Scalable Controllable
  Accented TTS" shows exactly this. This is the only mainstream open model that does a German/Samoan/
  French player speaking accented English convincingly.
- **Cost:** a much bigger model (GPT-style), heavier on CPU than Kokoro/MeloTTS. Not real-time on a mid CPU
  for live calls; fine for pre-rendered audio.
- **Fit:** the right tool for the *one international star*, not the roster-wide accent spread.

### 2.4 Phonon 31M / Chatterbox / NeuTTS Air (noted, not the answer)
- **Phonon 31M** (Apache 2.0): tiny, CPU real-time, but English-only with no accent emphasis — solves
  latency, not accents.
- **Chatterbox** (Resemble, 350M–large): high-fidelity, expressive, but accent coverage is not its pitch.
- **NeuTTS Air** (748M, Apache 2.0): good cloning, but again accent is not the focus and it's heavier.
- These are better *voice* engines, not *accent* engines; none adds US regional.

## 3. The honest bottom line

| accent you want | available open-source? | cost / fit |
|---|---|---|
| **British** | ✅ yes — Kokoro already (`bm_*`), MeloTTS, Piper | trivial; the cheapest real accent |
| **Indian / Australian** | ✅ yes — MeloTTS only | trivial; MeloTTS CPU real-time, MIT |
| **US regional** (Southern, Boston, NY, Texas) | ❌ no mainstream open model | needs voice-cloning a real speaker (recordings, big project) |
| **Foreign player speaks English** (German/Samoan/French) | ⚠️ partial — XTTS-v2 L2 trick | heavier model + stricter license |

**Recommendation (cheap decisive experiment, matching this project's style):**
1. **Test MeloTTS accents on the real cast.** Render a handful of the same 30 players on MeloTTS's
   EN-US / EN-BR / EN_INDIA / EN-AU speakers (MIT, pip-installable, CPU real-time) and let JR hear whether
   the *accent* difference is what he's after. This is a small, bounded test like the dose page — no product
   code, no PC.
2. **If US regional is the real want, say so explicitly now**, because no open model does it out of the box.
   It would be a **voice-cloning** project (record/train a Southern, a Boston, a New York voice) — that is a
   much bigger scope than the deepening we just did, and worth scoping as its own feasibility question.

## 4. Artifacts
- This is a scouting note (research only; nothing was built). The strong-dose render JR chose is in
  `data/reference/voice_experiment_strong36/` (listen: `index.html`). No new model was installed.