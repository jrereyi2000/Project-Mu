# Regional Accent Base Voice PoC — Southern US (Decision Note)

**Status:** awaiting JR (Colab training run + blind/A-B listen verdict)
**Plan:** [`docs/not_started/REGIONAL_ACCENT_POC_PLAN.md`](../not_started/REGIONAL_ACCENT_POC_PLAN.md)
**Builds on:** [`VOICE_AGENTS_FEASIBILITY.md`](VOICE_AGENTS_FEASIBILITY.md) §3, [`VOICE_EXPERIMENT_KOKORO_DEEPENING_2026-11-13.md`](VOICE_EXPERIMENT_KOKORO_DEEPENING_2026-11-13.md), [`VOICE_ACCENT_SCOUT_2026-11-13.md`](VOICE_ACCENT_SCOUT_2026-11-13.md)

---

## 1. Implementation & Artifacts Ready for JR's Colab Run

- **Corpus prep (scratch, `/home/jrereyi/.cache/mu-voice-exp/experiment/corpus/`):**
  - `corpus_sources_southern.json` — 6 curated Southern US male speech sources (Alabama/SC solo pressers `saban_sec`, `swinney_acc`; Appalachian/NC/Alabama documentaries `mountain_talk`, `voices_nc`, `alabama_south`, `alabama_north`; `spike_source_id = "saban_sec"`).
  - `corpus_download.py`, `corpus_transcribe.py`, `corpus_clean.py` (0.5–12.0 s filter, music/SFX rejection, energy VAD trim, ITU-R BS.1770 `-16.0 LUFS` normalization, 24 kHz mono WAV + manifest + tar).
  - `corpus.tar` — packaged for one-upload to Colab (per plan Q3, YouTube download + Whisper transcription run on Colab GPU rather than the CPU box).
- **Colab training notebook (`/home/jrereyi/.cache/mu-voice-exp/experiment/train_regional_accent.ipynb`):**
  - **Default training path (Kokoro-native `(510, 1, 256)` style vector, Apache-2.0):** Optimizes a smooth 16-knot residual over `am_onyx` (0.65) + `am_echo` (0.35) through frozen `KModel` using multi-resolution log-mel, spectral envelope, and duration losses, then validates `southern_male.pt` via `KPipeline` render-back and prints SHA256.
  - **Architecture caveat documented in audit:** Kokoro's `misaki` G2P remains General American IPA, so a Kokoro-native `.pt` style vector captures Southern cadence, drawl, F0 contour, and vowel/formant coloration rather than phonetic substitutions. An optional Colab-only `RUN_XTTS_COMPARE = False` cell (Coqui Public Model License, non-commercial) is included if JR wants a phonetic comparison wav on Colab; XTTS latents are incompatible with Kokoro's `(510, 1, 256)` `voices.Renderer` loader.
- **CPU render script (`/home/jrereyi/.cache/mu-voice-exp/experiment/render_regional.py`):**
  - Loads `southern_male.pt` into `voices.Renderer` alongside `CURRENT_DOSE = "strong"` generic American recipes for 3 real players (`player|726` Jack Endries, `player|1588` Michael Mayer, `player|2220` John Michael Schmitz Jr) and writes the 6-clip A/B listen page to `data/reference/voice_experiment_regional/index.html`.
- **Listen page path (populated once `southern_male.pt` returns from Colab):** `data/reference/voice_experiment_regional/index.html`

## 2. Corpus & Training Summary *(to be filled after JR's Colab run)*

- **Speakers used:** *pending Colab run* (target: 4–8 distinct Southern speakers; spike: `saban_sec` 1 speaker)
- **Clean corpus duration:** *pending Colab run* (target: ≥ 15.0 min at `-16.0 LUFS`, 24 kHz mono)
- **Trained style vector:** `southern_male.pt` · **SHA256:** *pending Colab run*
- **License accepted:** Kokoro-82M (Apache-2.0) for the `southern_male.pt` CPU-rendered PoC; XTTS-v2 (Coqui Public Model License, non-commercial) disabled by default and restricted to optional Colab preview only.

## 3. JR's Listen Verdict & Scaling Decision *(to be filled after JR listens)*

- **What JR heard (`data/reference/voice_experiment_regional/index.html`):** *pending*
- **Verdict:** *pending (`approved to scale` to Boston / NY / Texas, `adjust training`, or `stop`)*
- **Follow-up if Kokoro style-vector ceiling is too subtle:** *evaluate fine-tuning Kokoro G2P/model weights or switching regional voices to a full pronunciation-capable backend (XTTS-v2 / Piper / StyleTTS2).*
