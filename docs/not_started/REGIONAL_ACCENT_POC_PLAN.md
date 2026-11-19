# Regional accent base voices — Southern PoC (Local GPU)

**Status:** rewritten for local RTX 5070 Ti GPU (D31, 2026-11-19) — **awaiting JR confirmation** before running the `saban_sec` spike and full PoC.
**Builds on:** [`OPEN_DECISIONS.md`](../reference/OPEN_DECISIONS.md) D31, [`VOICE_AGENTS_FEASIBILITY.md`](../reference/VOICE_AGENTS_FEASIBILITY.md) §3 "Unique voices at scale" (§3.1 region option, §3.3 thin-corpus gap), the Kokoro experiments ([`VOICE_EXPERIMENT_KOKORO_2026-11-13.md`](../reference/VOICE_EXPERIMENT_KOKORO_2026-11-13.md), [`VOICE_EXPERIMENT_KOKORO_DEEPENING_2026-11-13.md`](../reference/VOICE_EXPERIMENT_KOKORO_DEEPENING_2026-11-13.md)), [`VOICE_ACCENT_SCOUT_2026-11-13.md`](../reference/VOICE_ACCENT_SCOUT_2026-11-13.md), and the existing decision-note stub [`REGIONAL_ACCENT_POC_2026-11-13.md`](../reference/REGIONAL_ACCENT_POC_2026-11-13.md).

**Goal:** JR wants voices with American **regional** accents (Southern, then Boston, NY, Texas). Kokoro has none (9 American + 4 British male bases only). Under **D31** (2026-11-14), the Colab route is retired and Kokoro-native `(510, 1, 256)` style-vector training is accepted for the PoC. This plan runs the PoC locally on JR's WSL box (**NVIDIA GeForce RTX 5070 Ti, 16 GB VRAM**), `$0` spend, no cloud calls:
1. Run a single-speaker `SPIKE_ONLY` sanity check on `saban_sec` (D31 allows it for the spike; D1 still governs production) and report clips kept, clean minutes, peak VRAM, and wall time.
2. Build the aggregate multi-speaker Southern corpus (4–8 speakers, ~15–20 clean minutes, no single person identifiable), train `southern_male.pt`, verify render-back with `KPipeline`, render 3 real players via `render_regional.py` into `data/reference/voice_experiment_regional/index.html`, and update `docs/reference/REGIONAL_ACCENT_POC_2026-11-13.md` for JR's listen verdict.

**Delivers:**
- Local scratch CUDA Python 3.12 environment (`~/.cache/mu-voice-exp/venv312-cuda`) leaving the existing CPU `venv312` intact
- Local corpus-prep run (`corpus_sources_southern.json`, `corpus_download.py`, `corpus_transcribe.py`, `corpus_clean.py`, `corpus_manifest.json`) under `~/.cache/mu-voice-exp/experiment/corpus/`
- Local GPU training CLI (`~/.cache/mu-voice-exp/experiment/train_regional_accent.py`, replacing the retired Colab notebook `train_regional_accent.ipynb`) with `--spike-only` and full-corpus modes, `KPipeline` render-back verification, and JSON metrics receipt (clips kept, minutes, peak VRAM, wall time, SHA256)
- Trained Southern base voice (`~/.cache/mu-voice-exp/experiment/voices/southern_male.pt`) + spike artifact (`southern_male_spike.pt`)
- Listen page (`data/reference/voice_experiment_regional/index.html` + `regional.json` + 6 WAVs) rendering 3 real players (`player|726`, `player|1588`, `player|2220`) on the Southern base vs generic `strong` dose
- Updated decision note (`docs/reference/REGIONAL_ACCENT_POC_2026-11-13.md`) with measured corpus/training numbers, artifact paths, and JR's pending listen verdict

**JR's answers (2026-11-13 + D31 2026-11-14):**
- D1: **Aggregate accent** — many speakers, no single person identifiable for production/full PoC (D31 permits `saban_sec` for the single-speaker sanity spike only).
- D3: **Small PoC, one accent (Southern), listen** before committing to the full multi-region build (Boston, NY, Texas).
- D31: **Do the whole PoC — not parked.** Colab path is **retired**; training and corpus prep move onto the **local RTX 5070 Ti (16 GB)** in WSL; **Kokoro-native `(510, 1, 256)` style-vector training** replaces XTTS-v2-first for the PoC.

---

## What changed from the Colab-era plan and why

| Area | Colab-era plan (2026-11-13) | Local-GPU rewrite (2026-11-19, D31) | Why |
|---|---|---|---|
| **Compute target** | Google Colab (T4/L4, JR uploads `corpus.tar` and runs `train_regional_accent.ipynb`) | **Local WSL + RTX 5070 Ti (16,303 MiB VRAM, CUDA 13.5 driver)** | Colab path is retired across Project Mu (2026-11-13) and D31 explicitly moves spike + training onto the local GPU. |
| **Training artifact** | `train_regional_accent.ipynb` (Colab cells, `files.upload`/`files.download`) | **`train_regional_accent.py`** CLI under `~/.cache/mu-voice-exp/experiment/` (with `--spike-only`, `--steps`, `--selftest`, VRAM/wall-time receipt); `train_regional_accent.ipynb` retired | Local CLI runs non-interactively in WSL, logs peak VRAM and wall time cleanly, and has deterministic offline unit checks. |
| **TTS model choice (Q2)** | XTTS-v2 first (CPML non-commercial), Coqui VITS fallback, or Kokoro-native adapter | **Kokoro-native `(510, 1, 256)` style-vector optimization (Apache-2.0)**; XTTS-v2 comparison arm dropped for PoC | D31 accepts Kokoro-native style-vector training for the PoC; keeps Apache-2.0, zero new TTS weights, and native `voices.Renderer` compatibility without a format adapter. |
| **Corpus fetch & Whisper** | Deferred to Colab (`corpus_download.py` + `corpus_transcribe.py` inside notebook; `corpus.tar` upload) | **Local WSL**: `yt-dlp` (already `2026.10.26` in `.venv`), `ffmpeg` (needs install), Whisper `medium.en` on RTX 5070 Ti (`faster-whisper` or `transformers`/`openai-whisper`); `corpus.tar` optional | No Colab upload step; local RTX 5070 Ti transcribes ~15–20 min in seconds/minutes at `$0`. Needs JR sign-off on local YouTube fetch + package install. |
| **Python runtime** | CPU-only `venv312` (`torch 2.15.0+cpu`) on local box + Colab runtime for GPU | Keep `venv312` intact for CPU render/regression; add **`venv312-cuda`** (`torch 2.15.0+cu132` matching `.venv`, `kokoro 0.9.4`, `misaki[en]`, `espeakng-loader`, `faster-whisper`, `yt-dlp`, `imageio-ffmpeg`/system `ffmpeg`) | Checked on box 2026-11-19: `.venv` (Py 3.14) has `torch 2.15.0+cu132` (`cuda: True`) but no `kokoro`/`misaki`; `venv312` (Py 3.12) has `kokoro`/`misaki`/`espeakng-loader` + cached HF weights but `torch 2.15.0+cpu`. |
| **Gate before full run** | Spike in notebook (~30–40 min Colab) | **Two-stage local gate**: (1) `saban_sec` `SPIKE_ONLY` check reporting clips kept, minutes, peak VRAM, wall time; (2) full 4–8 speaker PoC + `render_regional.py` listen page | Matches D31 + session instructions: verify end-to-end GPU training and audible Southern cadence on one clean clip before fetching/training all 6 sources. |

---

## 0. Survey (facts measured on this box, 2026-11-19)

| # | Fact | Consequence |
|---|---|---|
| S1 | Kokoro ships **9 American + 4 British male** English bases (`VOICE_AGENTS_FEASIBILITY.md` §3.3). No US regional base exists. | Every voice today is a blend of generic-American bases — the "all same accent" gap JR heard. |
| S2 | Feasibility stance: "No source audio is used for anyone, and nobody is cloned" (`VOICE_AGENTS_FEASIBILITY.md` §3). D1 requires multi-speaker aggregation; D31 allows `saban_sec` for the spike only. | The spike uses `saban_sec` strictly as a pipeline/style-vector sanity check (`southern_male_spike.pt`); the PoC output (`southern_male.pt`) is an **aggregate of 4–8 speakers** below the identifiable-individual bar. |
| S3 | The recipe + render harness lives in scratch at `/home/jrereyi/.cache/mu-voice-exp/experiment/` (`voices.py`, `render_strong36.py`, `dose_compare.py`, `render_regional.py`, `corpus/*`). | All corpus data, training scripts, `.pt` style vectors, and WAVs stay in `~/.cache/mu-voice-exp/` and git-ignored `data/reference/voice_experiment_regional/`. Nothing touches product code or the database. |
| S4 | `voices.Renderer` loads `(510, 1, 256) float32` style packs (`Kokoro-82M`), and `Kokoro-82M` weights + `am_onyx`/`am_echo` are already cached offline at `data/reference/voice_experiment_bundle/dependencies/hf-cache` and `~/.cache/huggingface/hub/models--hexgrad--Kokoro-82M` (verified loading offline 2026-11-19). | Optimizing a `(510, 1, 256)` tensor directly against frozen `KModel` drops straight into `render_regional.py` and `voices.Renderer` with zero format conversion and zero model-weight downloads for Kokoro. |
| S5 | Local GPU measured via `nvidia-smi`: **NVIDIA GeForce RTX 5070 Ti** (16,303 MiB total, 2,510 MiB in use, ~13.8 GB free, CUDA 13.5 driver, no compute processes). Repo `.venv` (Py 3.14) confirms `torch 2.15.0+cu132` works on this GPU (`cuda: True`), and has `yt-dlp 2026.10.26` + `transformers 5.22.0`. | Training a `(510, 1, 256)` style vector (4,352 learnable floats = `delta_global` + 16 knots) through frozen 82M `KModel` easily fits inside 16 GB VRAM. |
| S6 | Missing on box right now (checked 2026-11-19): (a) `/usr/bin/ffmpeg` is not installed; (b) `faster-whisper` / `openai-whisper` + Whisper weights are not installed/cached; (c) `venv312` has `torch 2.15.0+cpu` (`cuda: False`); (d) `corpus/raw/`, `corpus/text/`, `corpus/clips/` are empty (734 GB disk free). | Before running the spike, we need JR's confirmation to install the missing local deps (`ffmpeg` / `imageio-ffmpeg`, CUDA PyTorch in `venv312-cuda`, `faster-whisper` + `medium.en` weights) and pull the YouTube audio sources locally (or use CORAAL). |
| S7 | **Architecture ceiling documented in `REGIONAL_ACCENT_POC_2026-11-13.md`:** Kokoro's `misaki` G2P still produces General American IPA phonemes. | Optimizing the `(510, 1, 256)` style vector can shift prosody, cadence, drawl, duration/rhythm, F0 contour, and vowel/formant coloration, **not** hard phonemic substitutions. Listening to the PoC A/B page tests whether style-vector steering is audibly Southern enough. |

---

## 1. Scope

**In:**
- One Southern-accent base voice (`southern_male.pt`), trained locally on the RTX 5070 Ti as an **aggregate** from 4–8 distinct Southern male speakers (~15–20 clean minutes, `-16.0 LUFS`, 24 kHz mono).
- Local corpus prep in `~/.cache/mu-voice-exp/experiment/corpus/`: curated source list (`corpus_sources_southern.json`, 6 sources), `yt-dlp` audio download (`corpus_download.py`), GPU Whisper `medium.en` transcription (`corpus_transcribe.py`), VAD/duration/music filtering + `-16 LUFS` cleaning (`corpus_clean.py`), and `corpus_manifest.json`.
- Stage 1 sanity spike (`--spike-only` on `saban_sec`) producing `southern_male_spike.pt` and reporting clips kept, clean minutes, peak VRAM, and wall time before the full corpus run.
- Stage 2 full aggregate run (`southern_male.pt`) + `KPipeline` render-back verification + `render_regional.py` A/B listen page (`data/reference/voice_experiment_regional/index.html`) comparing `southern_male.pt` against the `CURRENT_DOSE = "strong"` generic American baseline on 3 real players (`player|726`, `player|1588`, `player|2220`).
- Updated decision note `docs/reference/REGIONAL_ACCENT_POC_2026-11-13.md` with measured metrics, SHA256, and artifact paths.

**Out (non-goals):**
- **Not** a full multi-region build (Boston / NY / Texas) — gated on JR's listen verdict on Southern.
- **Not** cloning any single named person in production or the full PoC (`saban_sec` single-speaker is spike-only per D31).
- **Not** Colab, cloud GPUs, cloud APIs, or paid services (`$0` spend, local WSL only).
- **Not** Madden PC, save files, MMC, PostgreSQL, or product code changes.
- **Not** full Kokoro weight fine-tuning or XTTS-v2 inference (unless JR decides after listening that the `(510, 1, 256)` style-vector ceiling is too subtle).

---

## 2. Design

### 2.1 Local GPU runtime (`~/.cache/mu-voice-exp/venv312-cuda`)
- Keep `/home/jrereyi/.cache/mu-voice-exp/venv312` (CPU `torch 2.15.0+cpu`) untouched so `render_regional.py` and the earlier Kokoro scripts keep their exact baseline environment.
- Create `/home/jrereyi/.cache/mu-voice-exp/venv312-cuda` (Python 3.12 via `uv`, matching `venv312`'s `kokoro`/`misaki`/`spacy`/`en_core_web_sm` compatibility) with:
  - `torch==2.15.0` from the `cu132` index (matching `.venv`'s proven RTX 5070 Ti Blackwell build),
  - `kokoro>=0.9.4`, `misaki[en]`, `espeakng-loader`, `soundfile`, `scipy`, `numpy`,
  - `yt-dlp`, `faster-whisper` (CUDA `float16`), and `imageio-ffmpeg` (if system `ffmpeg` is not installed via `apt`).
- Point `HF_HOME` at `~/.cache/huggingface` (or reuse `data/reference/voice_experiment_bundle/dependencies/hf-cache` for `Kokoro-82M` offline).

### 2.2 Corpus prep (local WSL, `~/.cache/mu-voice-exp/experiment/corpus/`)
- `corpus_sources_southern.json` — already defines 6 Southern male speech sources (`saban_sec`, `swinney_acc`, `mountain_talk`, `voices_nc`, `alabama_south`, `alabama_north`), `spike_source_id = "saban_sec"`, target 4–8 speakers and ~18 clean minutes. Update its stale Colab note to reflect local WSL prep.
- `corpus_download.py` — downloads audio-only (`-x --audio-format m4a`, capped by `--max-seconds 900`) into `raw/<id>.m4a` + `raw/download_manifest.json`. Supports `--ids saban_sec` for the spike, `--fallback-search`, and `--cookies` if YouTube challenges WSL IP. If `imageio-ffmpeg` is used instead of system `ffmpeg`, pass `--ffmpeg-location` or prepend its binary dir to `PATH`.
- `corpus_transcribe.py` — transcribes `raw/<id>.m4a` on the RTX 5070 Ti (`--device cuda`, `faster-whisper` `medium.en` `float16` with VAD filter, or `openai-whisper` fallback) into `text/<id>.json`.
- `corpus_clean.py` — filters segments (`0.5–12.0 s`, `no_speech_prob <= 0.60`, rejects `[Music]`/`[Applause]`/SFX tags and `<2` words), trims silence via frame-energy VAD, normalizes to `-16.0 LUFS` (BS.1770, `-1 dBFS` peak ceiling), writes 24 kHz mono PCM_16 WAV + `.txt` under `clips/<speaker>/`, and emits `corpus_manifest.json`. `--check` asserts speaker and minute floors (`min_speakers=1, min_minutes=2.0` for spike; `min_speakers=4, min_minutes=15.0` for full PoC). Update the default idle status string from `awaiting_colab_download` to `awaiting_local_download`.

### 2.3 Local GPU training (`~/.cache/mu-voice-exp/experiment/train_regional_accent.py`)
Replaces `train_regional_accent.ipynb` (Colab retired per D31):
1. Loads `corpus_manifest.json` (in `--spike-only`, filters clips to `source_id == spike_source_id`, writes `voices/southern_male_spike.pt` and `voices/southern_male_spike_receipt.json`; in full mode, requires ≥ 4 speakers / ≥ 15 min unless overridden, writes `voices/southern_male.pt` and `voices/southern_male_receipt.json`).
2. Loads frozen `KPipeline(lang_code='a', repo_id='hexgrad/Kokoro-82M', device='cuda')` (`kmodel.eval()`, `requires_grad_(False)`).
3. Initializes anchor pack `base_pack = 0.65 * am_onyx + 0.35 * am_echo` (`(510, 1, 256) float32`), matching the dark male Kokoro profile, and optimizes learnable `delta_global (1, 1, 256)` + `delta_knots (16, 1, 256)` linearly interpolated across all 510 length slots (`style_reg_weight = 2e-3`).
4. Precomputes frozen `bert`/`bert_encoder`/`text_encoder` states + multi-resolution target log-mels `(512, 128, 64)` and `(1024, 256, 80)` per clip. (Phoneme extraction calls `pipe.g2p` + `pipe.en_tokenize` directly rather than running full TTS inference during prep.)
5. Runs AdamW (`lr = 0.03`, `250` steps for spike, `450–600` steps for full PoC) with `torch.backends.cudnn.flags(enabled=False)` for `kmodel.predictor.lstm` backward, minimizing `loss_mel + 1.5 * loss_env + 0.5 * loss_dur + loss_reg` with gradient clipping (`1.0`).
6. Tracks `torch.cuda.reset_peak_memory_stats()` / `max_memory_allocated()`, wall time, clips kept, and clean minutes; writes the `.pt` tensor (`(510, 1, 256) float32`) + JSON receipt + SHA256.
7. Runs immediate render-back verification via `KPipeline` (`test_text` rendered to `voices/<basename>_verify.wav`, asserting finite `(510, 1, 256)` float32 tensor and non-empty PCM_16 output).

### 2.4 Render + listen (`render_regional.py`, CPU `venv312`)
- Unchanged core path (`voices.Renderer`, `CURRENT_DOSE = "strong"`):
  `KOKORO_THREADS=8 HF_HOME=/home/jrereyi/Project-Mu/data/reference/voice_experiment_bundle/dependencies/hf-cache /home/jrereyi/.cache/mu-voice-exp/venv312/bin/python /home/jrereyi/.cache/mu-voice-exp/experiment/render_regional.py --basename southern_male`
- Renders 3 real players (`player|726` Jack Endries, `player|1588` Michael Mayer, `player|2220` John Michael Schmitz Jr) side-by-side (`southern_male.pt` vs generic `strong` recipe) into `data/reference/voice_experiment_regional/index.html` (6 `<audio>` elements, acoustic metrics F0/centroid/tilt, SHA256). Note: we can also render a `--onyx-mix` comparison or tune `onyx_mix` if `southern_male.pt` alone is too bright/thin, keeping the primary A/B page clean at 6 clips.

### 2.5 Decision note (`docs/reference/REGIONAL_ACCENT_POC_2026-11-13.md`)
- Update §1–§3 to remove Colab wording, record the local RTX 5070 Ti `SPIKE_ONLY` check metrics (`saban_sec`: clips kept, clean minutes, peak VRAM, wall time), record the full Southern PoC metrics (speakers, clips, clean minutes, peak VRAM, wall time, `southern_male.pt` SHA256, `index.html` path), and leave `Status: awaiting JR (A/B listen verdict)` for JR's scaling decision.

---

## 3. Risks and unknowns

| # | Risk or unknown | How we find out | If it goes wrong |
|---|---|---|---|
| R1 | **Kokoro style-vector ceiling** — `misaki` G2P remains General American IPA, so a `(510, 1, 256)` style vector shifts prosody/drawl/formant coloration rather than phoneme substitutions. | JR listens to `data/reference/voice_experiment_regional/index.html` (and the spike verify wav). | Report honestly in the decision note. If the accent is too subtle, JR decides whether to test Kokoro decoder/predictor adaptation or move regional voices to a phoneme-capable local model. |
| R2 | **YouTube download blocks / missing URLs / ToS** on WSL IP (`yt-dlp` 403 / age / bot check, or stale video IDs in `corpus_sources_southern.json`). | Stage 1 spike fetch of `saban_sec` tests `yt-dlp` on this box immediately. | Retry with `--fallback-search` (`ytsearch1:`) or `--cookies` if JR provides one; if YouTube is blocked or JR prefers non-YouTube, switch to **CORAAL** (Valdosta/Atlanta/Princeville open linguistic corpus) and report before proceeding. |
| R3 | **Blackwell RTX 5070 Ti (`sm_120`) + `torch` / `faster-whisper` compatibility** in Python 3.12. | Check `torch 2.15.0+cu132` availability for Python 3.12 (`.venv` already runs `2.15.0+cu132` on Py 3.14) and run a 1-clip forward/backward VRAM check. | If `cu132` wheel or `faster-whisper` hits a Py 3.12 / `ctranslate2` issue, fall back to `transformers` Whisper (`openai/whisper-medium.en`, already `5.22.0` in `.venv`) for transcription and/or run `kokoro` on Py 3.14 if wheels resolve. |
| R4 | **Whisper hallucination / multi-speaker bleed** in documentary sources (`mountain_talk`, `voices_nc`, `alabama_*`) or `saban_sec` reporter questions. | Inspect `corpus_manifest.json` per-speaker counts, rejected reasons, and sample transcripts/clips after cleaning. | Tighten `no_speech_prob` / energy thresholds or swap noisy documentary clips for cleaner solo Southern interviews. |
| R5 | **Style-vector drift / metallic artifacts** at high step counts or `lr = 0.03`. | Monitor `mel`/`env`/`dur` losses and listen to `southern_male_spike_verify.wav` before running the full PoC. | Tune `STYLE_REG_WEIGHT` (`2e-3` -> `5e-3` / `1e-2`) or step count / `lr` (`0.015–0.03`). |
| R6 | **Disk / VRAM contention** with desktop or other sessions. | Check `nvidia-smi` (currently 2,510 / 16,303 MiB used) and hold `CLAIM: CUDA card` during runs. | Batch or shorten `max_clips` / clip duration (`<= 12s`) if VRAM nears limit (expected < 4 GB peak for single-clip forward/backward on 82M `KModel`). |

**Spike first (Stage 1 gate):** Before downloading or training the 6-source corpus, run `--spike-only` on `saban_sec` (download `saban_sec` -> Whisper transcribe -> `corpus_clean.py --min-speakers 1 --min-minutes 2.0` -> `train_regional_accent.py --spike-only` -> `KPipeline` render-back). Report **clips kept, clean minutes, peak VRAM (MB), and wall time (s)** to JR and on the board before starting the full PoC.

---

## 4. Tests (synthetic, offline; no live DB)

Run with `/home/jrereyi/.cache/mu-voice-exp/venv312/bin/python` (and `venv312-cuda` once created), not repo `pytest`:
1. `corpus_clean.py --selftest` — synthetic 4-speaker audio + bad segments (`<0.5s`, `>12s`, `[Music]`, silence), verifies filtering, VAD, `-16 LUFS` normalization, manifest shape, and `corpus.tar` packing (already verified PASS 2026-11-19).
2. `render_regional.py --selftest` — dummy `(510, 1, 256)` tensor via `_StubRenderer`, verifies 6 `<audio>` elements and 6 valid 24 kHz WAVs (already verified PASS 2026-11-19).
3. `train_regional_accent.py --selftest` (new) — synthetic 2-clip offline check (with stub/mocked `KModel` or tiny CPU forward/backward check if cached weights available) verifying CLI flags (`--spike-only`), `(510, 1, 256) float32` output, non-empty JSON receipt schema (`clips_kept`, `clean_minutes`, `peak_vram_mb`, `wall_s`, `sha256`), and `KPipeline` render-back contract.

---

## 5. Work breakdown

This is a **voice experiment in scratch** (S3), not product code and not a `/execute-plan`-handed build — executed inline by the `accent-rewrite` session in order, gated on JR's confirmation.

### U1: Local CUDA runtime & local script adaptation
- **Owns:** `~/.cache/mu-voice-exp/venv312-cuda/`, `~/.cache/mu-voice-exp/experiment/train_regional_accent.py`, edits to `corpus_sources_southern.json` / `corpus_download.py` / `corpus_transcribe.py` / `corpus_clean.py` (for local WSL paths/ffmpeg handling; Colab `train_regional_accent.ipynb` marked retired/superseded).
- **Reads:** `voices.py`, `render_regional.py`, `train_regional_accent.ipynb`.
- **Depends on:** JR confirmation of plan + network/package install approval.
- **Done when:** `venv312-cuda` sees the RTX 5070 Ti (`torch.cuda.is_available() == True`), `ffmpeg` + `yt-dlp` + Whisper + `kokoro` work, and `corpus_clean.py --selftest`, `render_regional.py --selftest`, and `train_regional_accent.py --selftest` all pass.

### U2: Single-speaker `SPIKE_ONLY` sanity check (`saban_sec`)
- **Owns:** `~/.cache/mu-voice-exp/experiment/corpus/raw/saban_sec.*`, `text/saban_sec.json`, `clips/spk_saban_al/`, `voices/southern_male_spike.pt`, `voices/southern_male_spike_verify.wav`, `voices/southern_male_spike_receipt.json`.
- **Reads:** `corpus_sources_southern.json` (`spike_source_id = "saban_sec"`).
- **Depends on:** U1.
- **Done when:** `saban_sec` is fetched, transcribed, cleaned (`--min-speakers 1 --min-minutes 2.0`), trained on GPU (`--spike-only`), and verified with `KPipeline` render-back; clips kept, clean minutes, peak VRAM, and wall time are reported to JR and posted as a board `NOTICE`.

### U3: Full aggregate Southern PoC + listen page + decision note
- **Owns:** remaining `corpus/raw/`, `corpus/text/`, `corpus/clips/`, `corpus_manifest.json`, `voices/southern_male.pt`, `voices/southern_male_verify.wav`, `voices/southern_male_receipt.json`, `data/reference/voice_experiment_regional/{index.html,regional.json,voices/*.wav}`, `docs/reference/REGIONAL_ACCENT_POC_2026-11-13.md`, `PROJECT_SPEC.md` (hunk-only update if needed).
- **Reads:** U2 outputs, `render_regional.py`.
- **Depends on:** U2 + gate report.
- **Done when:** `corpus_clean.py --check` passes (`>= 4` speakers, `>= 15.0` clean minutes), `southern_male.pt` trains on RTX 5070 Ti and passes `KPipeline` render-back, `render_regional.py --basename southern_male` writes `data/reference/voice_experiment_regional/index.html` (6 `<audio>` clips), `docs/reference/REGIONAL_ACCENT_POC_2026-11-13.md` is updated with numbers + paths, CUDA claim is released, and board `NOTICE` + `SIGN-OFF` are posted.

---

## 6. Waves

| Wave | Units | Needs first | Why together |
|---|---|---|---|
| 0 (gate) | Plan review | — | **Stop here until JR confirms the rewrite and local YouTube/package installs.** |
| 1 | U1 | JR confirmation | Sets up `venv312-cuda` + `train_regional_accent.py` and verifies offline selftests. |
| 2 | U2 | U1 | Single-speaker `saban_sec` spike; reports clips, minutes, peak VRAM, wall time before full run. |
| 3 | U3 | U2 | Full 4–8 speaker corpus, `southern_male.pt`, `render_regional.py` listen page, decision note update, commit plan + decision note. |

**File ownership check:**

| File | Unit |
|---|---|
| `~/.cache/mu-voice-exp/venv312-cuda/` | U1 |
| `~/.cache/mu-voice-exp/experiment/train_regional_accent.py` | U1 |
| `~/.cache/mu-voice-exp/experiment/corpus/corpus_{sources_southern.json,download.py,transcribe.py,clean.py}` | U1 |
| `~/.cache/mu-voice-exp/experiment/voices/southern_male_spike.*` | U2 |
| `~/.cache/mu-voice-exp/experiment/corpus/{raw,text,clips,corpus_manifest.json}` | U2 (saban) -> U3 (full) |
| `~/.cache/mu-voice-exp/experiment/voices/southern_male.{pt,wav,json}` | U3 |
| `data/reference/voice_experiment_regional/` | U3 |
| `docs/reference/REGIONAL_ACCENT_POC_2026-11-13.md` | U3 |

`PROJECT_SPEC.md` and `docs/not_started/REGIONAL_ACCENT_POC_PLAN.md` are orchestrator/session-owned; commit only the plan, decision note, and matching `PROJECT_SPEC.md` hunks (`tools.commit_paths`, `Model: gemini-4-hydrogen-high`, no push).

---

## 7. Spec changes when built

This PoC is a voice experiment in scratch and does not change product code or the database. Spec updates in `PROJECT_SPEC.md` when landed:
- Update the `docs/not_started/REGIONAL_ACCENT_POC_PLAN.md` layout note once committed (no longer untracked WIP; local RTX 5070 Ti route per D31).
- Update the `docs/reference/REGIONAL_ACCENT_POC_2026-11-13.md` layout note to summarize the local RTX 5070 Ti spike + full PoC numbers and `data/reference/voice_experiment_regional/index.html` readiness (`awaiting JR` listen verdict).
- After JR's listen verdict (outside this PoC run), update `VOICE_AGENTS_FEASIBILITY.md` §3.3 as originally scoped.

---

## 8. Decisions for JR (confirm before Stage 1 starts)

| # | Question | Recommendation / What needs JR's yes |
|---|---|---|
| Q1 | **Approve this rewritten local-GPU plan** (`saban_sec` `SPIKE_ONLY` first, then full Southern PoC + `render_regional.py` listen page, using Kokoro-native `(510, 1, 256)` style-vector training on RTX 5070 Ti)? | **Yes (recommended)** — matches D31 directly. |
| Q2 | **Local YouTube fetch + package installs (`BypassSandbox` / network):** May this session (a) install `ffmpeg` (via `imageio-ffmpeg` wheel or `apt install ffmpeg`), `faster-whisper` + Whisper `medium.en` (~1.5 GB HF cache), and CUDA `torch` into `~/.cache/mu-voice-exp/venv312-cuda`, and (b) run `yt-dlp` from this WSL box against the 6 YouTube URLs in `corpus_sources_southern.json` (falling back to `ytsearch1:` or CORAAL if a URL fails/blocks)? | **Confirm YouTube from WSL vs CORAAL-only** (734 GB disk free; audio-only downloads capped at 900 s/source). If YouTube requires cookies or you prefer an open linguistic corpus instead of YouTube, say so before Wave 1 starts. |
