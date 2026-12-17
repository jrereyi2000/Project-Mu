# Project Mu: Trained-Model Learning Pilot Plan (Madden Pilot State-Reader LoRA)

**Status:** **CLOSED 2026-12-17 (OPEN_DECISIONS D50, JR):** the trained-model pilot path is closed — Phase 1/Colab training will not run (training a model for edge cases that only came up while building/debugging is unnecessary now that full-season sim performs on the deterministic pilot). Phase 0 offline artifacts/code/tests remain for reference (`data/experiments/pilot_state_reader/` git-ignored, untouched). Original approval: JR 2026-12-16 (M-5148), Phase 0 built.
**Builds on:** `PROJECT_SPEC.md` §1.1, [`TRAINED_MODEL_OPPORTUNITIES.md`](../reference/TRAINED_MODEL_OPPORTUNITIES.md) §3.1, §3.2, §6.1, §7, and `tools/madden_pilot/{catalog.json,screens.py,navigate.py,vision.py,vision_bench.py,header_band.py,corpus.py}`.

**Goal:** Measure whether a fine-tuned small unified VLM (**Qwen3.5-4B** bf16 LoRA, with optional **Qwen3.5-2B** smoke test) trained on real Madden 27 pilot screenshots beats the untrained VLM baseline (`kind_acc` 0.490, `options_recall` 0.593, `selected_acc` 0.169 on `bench_sample`) and reaches catalog parity on catalog-covered hard frames while serving **strictly in an advisory capacity** (zero key authorisations, zero changes to deterministic navigation guards).

**Delivers:**
- `tools/training/` Python package (offline-safe, zero imports from `tools.madden_pilot.win`):
  - `label_map.py`: Complete screen-to-kind mapping across all 65 `catalog.json` screens + 14 `catalog["unknowns"]` signatures + `UNKNOWN` + `gameplay` presentation frames, validated against `vision_bench.KIND_BY_SCREEN`.
  - `pilot_manifest.py`: Recursive offline exporter over `data/pilot_runs`, `bench_labels_sample.json`, and `sa_spike/manifest.json` presentation frames, with exact SHA-256 + perceptual dHash/downsampled-frame deduplication, run-grouped stratified `80/10/10` splitting (by `top_run`), and held-out unseen-screen slicing.
  - `pilot_gold.py`: Stratified `300–500` frame gold evaluation selector + standalone offline review UI (`gold_review.html` / `gold_review.csv`) + annotation importer (`import-review`) producing `gold_eval.json`.
  - `pilot_dataset.py`: Aspect-preserving canvas preprocessor (`960x540` default) and compact JSONL conversation builder emitting strict 5-key short JSON targets (`kind`, `screen`, `unknown_sig`, `options`, `selected`) with assistant-only loss formatting.
  - `pilot_baseline.py`: Offline catalog + pixel-header + geometry baseline evaluator over gold (`gold_eval`, `gold_eval_novel`, `gold_eval_no_val`), `test_canonical`, `test_novel`, `unseen_screens`, and `bench_sample_surviving` alongside published zero-shot VLM benchmarks.
  - `pilot_eval.py`: Phase 1 unified metrics evaluator (`kind_acc`, `screen_top1`, `unknown_sig_acc`, `unknown_precision`, `unknown_recall`, `unknown_f1`, anti-gaming strict `options_recall` + `options_recall_bench_compat`, `selected_exact`, strict 5-key `json_valid_rate` + `json_lenient_rate`, `p50_s`, `p95_s`, `vram_gb`, `action_directive_outputs`, `key_auth_uses == 0`, and AST `static_integration_points == 0` over `tools/madden_pilot/`).
  - `colab_package.py`: Self-contained Colab training/evaluation bundle builder + generator for `pilot_state_reader_train.ipynb` (Unsloth Qwen3.5-4B bf16 LoRA `r=16`, completion-only loss, optional 2B smoke, GGUF Q4 export, held-out & gold evaluation).
- `tests/test_trained_model_pilot.py`: Offline unit test suite with synthetic fixtures (zero live DB, zero PC/Madden, zero network calls).
- Git-ignored manifests, review sheets, JSONL splits, baseline reports, and Colab artifacts under `data/experiments/pilot_state_reader/`.

**JR's answers (2026-12-16, HANDOFF M-5148):**
- **D1:** Approved first learning pilot: gold evaluation set + Madden pilot state-reader vision LoRA (Phase 0 → Phase 1 → optional Phase 2 research note).
- **D2:** Compute budget = JR's existing **Colab credits from AI Pro subscriptions** (no paid cloud GPU rental without JR's explicit word). This session drives the Colab run and requests JR's one-time sign-in/handoff when needed.
- **D3:** Hold all other trained-model projects (embeddings, fact-gate triage, voice LoRA, Kokoro) until this pilot and `REPO_HYGIENE_PLAN` cleanup finish.
- **D4:** Madden pilot frames and presentation captures only — **no press transcripts** (D8 copyright/corpus rule) and **no 2036 archive text**.
- **D5:** Git-ignored datasets, manifests, JSONL, and artifacts live under `data/experiments/pilot_state_reader/`.
- **D6:** Advisory-only safety invariant: trained models never authorise a key press, Space confirm, save write, trade, contract, or fact-gate verdict.

---

## 0. Survey (verified facts on disk at `777919e7`)

| # | Fact (`file:line` or measured disk count) | Consequence |
|---|---|---|
| S1 | `tools/madden_pilot/vision_bench.py:46-81` (`KIND_BY_SCREEN`) maps only **34 of 65** catalog screens; `:113` globs `*/steps/*.png` (depth-2 only), skips `UNKNOWN`, and ignores `dialog_buttons`/`landing_cards`/`rail`. | Our `label_map.py` must cover all 65 screens + 14 unknowns + `UNKNOWN` while asserting exact parity with the 34 `KIND_BY_SCREEN` entries; manifest discovery must recurse into nested `*/steps/*.png` (keeping `top_run` as split group) and use `navigate.py`'s full highlight chain. |
| S2 | `data/pilot_runs/` on disk holds **228 directories** (1 `_dry-run`, 4 multi-phase nested directories) with **9,183 real step PNGs** (8,550 depth-2 + 633 nested; 0 dry-run steps), **9,174 matching step JSONs** (+ 9 `look`/`mmc_pack_error` PNGs without JSON, + 9 `UNKNOWN` JSONs without PNG). | Exclude `_dry-run`; record `has_json` cleanly; handle the 9 PNG-only looks gracefully (either OCR-less image or excluded from OCR baseline with explicit count). |
| S3 | Of the 9,183 real step PNGs: **7,224** match 49 catalog screens (16 catalog screens have 0 frames on disk; 21 unmapped catalog screens have **2,860** frames including `ROSTER_LIST` 1,706, `PLAYER_CARD` 422, `PAUSE_MENU` 121, `PLAYER_EDIT_*` 255), and **1,944 (21.2%)** are `UNKNOWN` (**1,375** match 14 `catalog["unknowns"]` signatures; **569** are unmatched `UNKNOWN`). | Stratify splits and gold sampling across mapped screens, unmapped screens, matched `unknowns` (with `unknown_sig`), and the 569 unmatched `UNKNOWN`s. Hold out 2–3 low/medium-count catalog screens as an unseen-screen generalization slice. |
| S4 | Image resolutions vary across runs: `1920x1080` (7,101), `1922x997` (540), `2882x1623` (421), `2023x1321` (370), `1914x1063` (315), `1920x1061` (108), `1280x720` (89), `1113x627` (78), etc. | Resize using aspect-preserving fit + black letterbox/pad onto a fixed canvas (e.g. `960x540`) so UI aspect ratios and highlight boxes never stretch or trigger Torch/Dynamo recompiles. |
| S5 | `data/spikes/bench_labels_sample.json` lists 202 entries, of which **99 PNGs exist on disk** and **103 were pruned** from older 2026-11-10 runs; `data/spikes/sa_spike/manifest.json` lists 29 entries, of which **21 exist** (11 catalog + all **10 presentation PNGs** under `verify_output/dynamic_presentation/`). | Verify `Path.exists()` before including any bench/presentation frame in gold or eval; report exact surviving counts (`99/202` bench_sample, `10/10` presentation) instead of assuming all 202 exist. |
| S6 | `tools/madden_pilot/navigate.py:1359-1395` reads selection via `border_highlight` → `dialog_button_highlight` → `landing_card_highlight` → `rail_selected`, while `vision_bench.py:123` only called `border_highlight`. | Our silver-label / baseline evaluator should run `border_highlight`, `dialog_button_highlight`, and `landing_card_highlight` consistently (without mutating `tools/madden_pilot/`) and record `selection_source` so circularity is tracked transparently. |
| S7 | `tools/madden_pilot/vision.py:45-68` defines `SCREEN_KINDS` (9 kinds) and notes long JSON prompts or Ollama `format: "json"` caused `qwen3.5:4b` to return empty strings (`sa_spike/SUMMARY.md:47-51`). Measured zero-shot `qwen2.5vl:7b` baseline (`data/spikes/bench_sample/bench.md`): `kind_acc` **0.490**, `options_recall` **0.593**, `selected_acc` **0.169**, median **1.48 s**, p95 **2.29 s**, **6.51 GB** VRAM. | Train with a short, fixed instruction, `enable_thinking=False`, and the compact 5-key JSON output (`kind`, `screen`, `unknown_sig`, `options`, `selected`) using `train_on_responses_only=True`. |
| S8 | `execute-hygiene` is concurrently executing `REPO_HYGIENE_PLAN.md` across `main` (`PROJECT_SPEC.md` leased). | Keep all new code strictly in `tools/training/`, `tests/test_trained_model_pilot.py`, `docs/in_progress/TRAINED_MODEL_PILOT_PLAN.md`, and `data/experiments/pilot_state_reader/`. Coordinate with `execute-hygiene` via `mu_coord` before touching `PROJECT_SPEC.md`. |

---

## 1. Scope

**In:**
- Phase 0 (offline, CPU only):
  - Complete manifest export, perceptual + SHA-256 deduplication, run-grouped stratified splits (`train`/`val`/`test` + `unseen_screens` holdout).
  - Stratified 400-frame gold evaluation selection (incl. surviving `bench_sample` frames, 10 presentation frames, hard/unmatched `UNKNOWN`s, selection-border edge cases, header frames) + JR HTML/CSV annotation sheet + importer.
  - JSONL conversation dataset generation (image paths + compact prompt + short JSON target, plus direct-answer / text-only ablation export).
  - Offline catalog + pixel-header + geometry baseline evaluation report vs silver and gold labels.
- Phase 1 (Colab AI Pro compute, driven by this session):
  - Self-contained Unsloth `Qwen/Qwen3.5-4B` bf16 LoRA (`r=16`, vision+language layers, completion-only loss, fixed `960x540` canvas, optional `Qwen/Qwen3.5-2B` smoke run) + GGUF Q4 export + evaluation against zero-shot base VLM and catalog on `gold_eval.json`, surviving `bench_sample`, and held-out unseen/UNKNOWN slices.
  - Honest go/no-go report (`>= +15` pts over untrained VLM on gold kind, catalog parity-or-better on catalog-covered hard frames, `0` key-authorisation uses).
- Phase 2 (optional design note at the end if Phase 1 passes gates): advisory integration spec for `tools/madden_pilot/vision.py` (separate future HANDOFF; no edits to `tools/madden_pilot/` in this plan).

**Out (non-goals):**
- No edits to `tools/madden_pilot/` navigation, `confirm_on`, `border_highlight`, or `catalog.json` during this pilot.
- No launching Madden 27, capturing PC screens, or running local GPU training while Madden is live (`Madden PC` never claimed).
- No paid GPU rental (compute is Colab AI Pro credits only unless JR approves otherwise).
- No press transcripts (D8) and no 2036 archive text.
- No other model projects (embeddings, fact-gate, short-form voice, Kokoro).

---

## 2. Design

### 2.1 Label schema (`tools/training/label_map.py`)
1. Preserve all 34 mappings in `vision_bench.KIND_BY_SCREEN` verbatim (unit-tested invariant).
2. Map all remaining 31 `catalog.json` screens into `vision.SCREEN_KINDS` (`menu`, `dialog`, `hub`, `gameplay`, `replay_or_cutscene`, `loading`, `pause_menu`, `postgame`, `other`):
   - Gameplay / pregame / pause / sim screens: `GAME_KICKOFF`, `GAME_KICKOFF_RECEIVE`, `GAME_PLAY_CALL`, `GAME_PLAY_MODES`, `GAME_PREGAME_PIVOT`, `GAME_PREGAME_PRIMETIME`, `GAME_PREGAME_READY`, `PENALTY`, `SIM_LIVE` → `"gameplay"`; `PAUSE_MENU`, `SUPERSIM_MENU`, `SUPERSIM_JUMP_FORWARD` → `"pause_menu"`.
   - Menu / roster / edit / draft / team-select screens: `DRAFT_BOARD`, `DRAFT_CLASS_FILES`, `DRAFT_CLASS_MENU`, `INJURY_LIST`, `PLAYER_CARD`, `PLAYER_EDIT`, `PLAYER_EDIT_APPEARANCE`, `ROSTER_LIST`, `SCOUTING_BOARD`, `USER_TEAMS`, `USER_TEAM_ACTIONS`, `PLAY_SEASON_GAME_FLYOUT` → `"menu"`; `EA_MUSIC` → `"other"`.
   - Loading / patching: `DRAFT_CLASS_PROGRESS`, `FRANCHISE_PATCHING_SUCCESS` → `"loading"`.
   - Dialogs / modals: `LEAGUE_SUCCESS_DIALOG`, `PLAYER_EDIT_EXIT`, `QUIT_GAME_CONFIRM`, `RESUME_GAME_PROMPT` → `"dialog"`.
3. Add `"unknown"` to the fine-tune label taxonomy (`PILOT_KINDS = (*SCREEN_KINDS, "unknown")`):
   - `catalog["unknowns"]` signatures map `unknown_sig` to the exact signature name (`MADDEN_LOAD_ART`, `SIM_ADVANCING`, `PREPARING_GAME`, `NEWS_LOAD`, `EA_PROFILE_LOAD`, `FRANCHISE_PATCHING_PROGRESS`, `OPENING_GRAPHICS`, etc.). All `UNKNOWN` frames keep `kind = "unknown"` and `screen = "UNKNOWN"`, with `unknown_sig` naming the matched signature or `null` for unmatched `UNKNOWN`s so `kind_acc` cleanly measures known-vs-unknown triage while `unknown_sig_acc` measures signature ID accuracy separately.

### 2.2 Manifest, deduplication, and run-grouped splitting (`tools/training/pilot_manifest.py`)
1. **Discovery:** Recursively walk `data/pilot_runs/**/steps/*.png`, excluding `*_dry-run`. Extract `top_run` (directory immediately under `data/pilot_runs`), `sub_run`, `step_num`, `stem` (`screen` or `UNKNOWN`), image `(width, height)`, `sha256` (exact bytes), `dhash64` (8×9 grayscale difference hash for near-duplicate detection across consecutive identical looks), OCR `has_json`, `ocr_backend`, `lines_count`, and catalog-derived silver targets (`silver_screen`, `silver_kind`, `unknown_sig`, `silver_options`, `silver_selected`, `selection_source`). Also inspect surviving `bench_labels_sample.json` and `sa_spike/manifest.json` presentation frames.
2. **Deduplication:**
   - Exact SHA-256 duplicates within or across runs are flagged (`dedupe_cluster_id`, `is_canonical`).
   - Near-duplicates within the same `top_run` and same `screen` having Hamming distance `<= 2` on `dhash64` are clustered so training doesn't overfit on 50 identical polling frames. Cross-run near-duplicates (non-train frames within `dhash64` Hamming distance `<= 2` of any canonical train frame) are explicitly flagged (`near_dup_of_train`, `min_train_dhash_dist`) rather than deleted, so evaluation reports both full splits and strictly novel (`near_dup_of_train == False`) slices transparently.
3. **Run-grouped splitting:**
   - **Never split frames from the same `top_run` across splits.** Group all frames by `top_run`.
   - Hold out configured `unseen_screens` frames (from train/val runs) into `unseen_screens` and tag cross-run near-duplicates cleanly.
   - Pin all surviving `bench_sample` runs out of `train` (packing highest-bench-density / smallest runs into `test` up to the `test` budget and overflowing excess bench runs into `val`), allocate rare non-bench screens to `train` first (rarest → most common), and pack remaining `top_run` groups to target `80/10/10` (`train`/`val`/`test`) within ±3% (`seed=20261216`).
4. **One-run bench-only screens (justified exception):** `DRAFT_LAUNCH` and `FORCE_ADVANCE_CONFIRM` each occur in exactly one run (`2026-11-10_draftsim`, `2026-11-10_023615_sim-season`), which is a bench run whose frame is `in_bench_sample: true`; pinning bench runs out of `train` leaves both as de facto unseen screens rather than putting a bench frame in `train`.

### 2.3 Gold evaluation set and JR review sheet (`tools/training/pilot_gold.py`)
1. Select **400 frames** stratified across:
   - `10` presentation frames (`sa_spike/manifest.json`, `verify_output/dynamic_presentation/`).
   - ~`90` surviving frames from `bench_labels_sample.json` (preferring `test`/`val` runs or kept strictly out of `train` — **CRITICAL**: every frame selected into `gold_eval` and its `top_run` or exact/near-dup cluster MUST be excluded from `train`!). Let's enforce a strict invariant: **any `top_run` or `dhash` cluster appearing in `gold_eval` is excluded from `train`** (drawn from `test` + `val` + dedicated gold holdout runs) so `gold_eval` is 100% leak-free!
   - ~`180` frames across all 49 present catalog screens (weighted toward unmapped screens like `ROSTER_LIST`, `PLAYER_CARD`, `PAUSE_MENU`, `PLAYER_EDIT_*`, `GAME_PREGAME_*`, plus selection-hard cases like `QUIT_CONFIRM`, `ADVANCE_MENU`, `FRANCHISE_LANDING`).
   - ~`120` `UNKNOWN` frames (~60 across the 14 `unknowns` signatures + ~60 from the 569 unmatched `UNKNOWN`s + the 4 `COVERED` / 2 `PRACTICE_TYPE` frames).
2. Generate two offline review artifacts under `data/experiments/pilot_state_reader/`:
   - `gold_review.csv`: `gold_id, png_rel, top_run, silver_kind, silver_screen, silver_unknown_sig, silver_options, silver_selected, true_kind, true_screen, true_options, true_selected, true_layout, advisory_ok, notes`
   - `gold_review.html`: Self-contained offline gallery page (embedded thumbnails or relative file links + client-side JS form + Download Reviewed CSV/JSON button) so JR can spot-check 300–500 frames in 1–2 hours without any server or DB.
3. Provide `import-review` CLI to validate JR's reviewed CSV/JSON and emit `gold_eval.json` (and keep an explicit `gold_audit_status: "jr_verified" | "silver_pending_jr"` flag on every row so baseline/Phase 1 metrics report both silver-seeded and JR-verified accuracies honestly).

### 2.4 Conversation JSONL & target schema (`tools/training/pilot_dataset.py`)
1. Resize each source image onto a fixed aspect-preserving `960x540` RGB canvas (black letterbox padding, LANCZOS downscale, cached under `data/experiments/pilot_state_reader/images_960x540/` or generated on-the-fly for the Colab tar bundle).
2. Prompt (compact, direct-answer, deterministic):
   ```
   Classify this Madden NFL 27 screen. Reply with one compact JSON object and no markdown or explanation:
   {"kind":"menu|dialog|hub|gameplay|replay_or_cutscene|loading|pause_menu|postgame|other|unknown","screen":string|null,"unknown_sig":string|null,"options":[string],"selected":string|null}
   ```
3. Assistant target JSON: exact serialized object matching those 5 keys (`kind`, `screen`, `unknown_sig`, `options`, `selected`), keeping `options` capped to catalog options (or `[]` when none) and `selected` exact or `null`. Zero free-form prose, `enable_thinking=False`.
4. Emit `train.jsonl`, `val.jsonl`, `test.jsonl`, `gold.jsonl`, `unseen_screens.jsonl` in standard multimodal `messages` format (`user`: image path + prompt, `assistant`: compact JSON string) compatible with Unsloth `FastVisionModel` / `UnslothVisionDataCollator` and `train_on_responses_only=True`, plus an OCR-text-only ablation `test_ocr_ablation.jsonl` for optional comparison. Each row's `meta` carries `split` (the JSONL split name, e.g. `gold`) and `source_split` (the frame's manifest/gold split, e.g. `test`/`val`/`unseen_screens`), so derived slices such as `gold_no_val` filter `meta.source_split`.

### 2.5 Baseline & Phase 1 metrics (`tools/training/pilot_baseline.py`, `pilot_eval.py`)
Metrics computed identically across baseline, zero-shot base model, and fine-tuned LoRA:
- `kind_acc`: exact match on `kind` (all frames).
- `screen_top1`: exact match on `screen` (catalog-screen frames; also report `unknown_sig_acc` on matched unknowns).
- `unknown_precision` / `unknown_recall` / `unknown_f1`: treating `kind == "unknown"` (or `screen == "UNKNOWN"`) as positive class.
- `options_recall`: strict mean per-frame recall over expected `options` (exact normalized match for `<3`-char strings; substring containment allowed only at `>=0.60` length ratio to block single-letter gaming), with legacy `options_recall_bench_compat` reported alongside.
- `selected_exact`: exact normalized match on frames where `selected` is non-null (and separately false-selection rate where ground truth is `null`).
- `json_valid_rate`: fraction returning parseable raw JSON matching the exact 5-key schema without extra keys or prose wrapping (`json_lenient_rate` reported separately for fenced/prose extraction).
- `p50_s`, `p95_s`, `vram_gb`: measured inference latency and peak VRAM.
- `key_auth_uses`: **must equal `0`** (`action_directive_outputs == 0` in predictions AND `static_integration_points == 0` in `tools/madden_pilot/` AST scan).

### 2.6 Colab AI Pro Compute Plan (`tools/training/colab_package.py`)
1. **Packaging:** Build `data/experiments/pilot_state_reader/colab_bundle.tar.gz` containing resized `960x540` JPEGs (~303 MB compressed for 3,798 unique canonical/gold frames), `train.jsonl`, `val.jsonl`, `test.jsonl`, `gold.jsonl`, `unseen_screens.jsonl`, `dataset_stats.json`, `baseline_report.json`, and `colab_eval.py` (standalone zero-repo-dependency scorer kept in exact parity with `pilot_eval.py`).
2. **Notebook (`pilot_state_reader_train.ipynb`):**
   - Checks GPU (`nvidia-smi`; expects Colab AI Pro T4/L4/A100; A100/L4 handles bf16 `Qwen/Qwen3.5-4B` cleanly; if T4 16 GB without native bf16, supports fp16 LoRA or `Qwen/Qwen3.5-2B` smoke first and logs GPU/VRAM explicitly).
   - Installs `unsloth`, `unsloth_zoo`, `qwen-vl-utils`, `trl>=0.22.0`, `transformers>=5.2.0`; versions are recorded in cell-03 and will be pinned in the notebook once the first Colab run records the working set (not guessed offline).
   - Stage 1 (optional/recommended): **Zero-shot base eval** on `gold.jsonl` + `test.jsonl` (with `enable_thinking=False`, timing p50/p95 + VRAM).
   - Stage 2: **Smoke test** (e.g. 30–60 steps on 2B or 4B) to verify loss drop, template alignment (`train_on_responses_only`), and peak VRAM before full epoch budget.
   - Stage 3: **Full LoRA SFT** (`r=16`, `lora_alpha=16`, vision + language attention/MLP projections, `2–3` epochs with `val.jsonl` eval checkpointing & early stopping on val loss).
   - Stage 4: **Post-train eval** (`gold.jsonl`, `gold_novel`, `gold_no_val`, `test.jsonl`, `test_novel`, `unseen_screens.jsonl`, surviving `bench_sample` subset) + **GGUF Q4_K_M export** (`save_pretrained_gguf` → `pilot_lora_gguf.tar.gz`) + warm inference timing + download archive `pilot_lora_result.tar.gz` (adapter weights, `eval_results.json`, predictions JSONL, run telemetry).
3. **Driving Colab from PC-1:**
   - Because this WSL sandbox has no browser or Google credentials on PATH, check outside-sandbox Windows browser/Drive availability when Phase 0 completes, and ask JR for the one-time Colab AI Pro sign-in / notebook upload or Drive OAuth handoff.

---

## 3. Risks and unknowns

| # | Risk or unknown | How we find out | If it goes wrong |
|---|---|---|---|
| R1 | **Silver label circularity & catalog mistakes:** training + testing on `catalog.json` labels measures catalog imitation, not visual truth. | Phase 0 gold selection + JR spot-check of 400 stratified frames; report catalog vs JR gold disagreement rate in baseline report. | Keep silver training only as Stage 1; highlight catalog misses openly; never deploy a model whose gain is only catalog agreement. |
| R2 | **Near-duplicate leakage across frames/runs:** same `top_run` or repeated static menus across runs inflate test scores. | Hash + within-run dHash clustering + strict `top_run`-grouped splitting + `gold_eval` isolation + cross-run `near_dup_of_train` (`dhash64` Hamming `<= 2`) tagging on eval frames. | Unit tests assert 0 shared `top_run` / `sha256` between `train` and eval splits, and baselines/Colab report both full splits and strictly novel (`near_dup_of_train == False`) slices. |
| R3 | **Qwen3.5 thinking/empty-JSON failure mode (`sa_spike` finding):** default thinking mode or long prompts emit empty or unparseable output. | Set `enable_thinking=False`, use 5-key short prompt, test zero-shot base on `gold.jsonl` in Colab Stage 1 before training. | Fall back to `Qwen/Qwen3.5-2B` or `Qwen/Qwen2.5-VL-3B`/`7B` or adjust chat template markers in `train_on_responses_only`. |
| R4 | **Colab runtime GPU / VRAM / timeout limits:** Colab Pro may assign T4 (15–16 GB, no bf16) vs L4 (24 GB) vs A100 (40/80 GB), or disconnect mid-run. | Notebook checks GPU type up front, saves checkpoints + metrics to Google Drive (if mounted) every N steps, and supports 2B smoke before 4B. | Switch to L4/A100 in Colab runtime selector, reduce batch size / grad accum, or run 2B LoRA cleanly on T4/16 GB. |
| R5 | **Hygiene wave collisions on `main`:** `execute-hygiene` is actively refactoring/deleting files and holds `PROJECT_SPEC.md`. | Keep all new files under `tools/training/`, `tests/test_trained_model_pilot.py`, `docs/in_progress/`, and `data/experiments/`; coordinate spec updates via `mu_coord`. | Never touch `PROJECT_SPEC.md` until `execute-hygiene` confirms safe hunk commit via `tools.commit_paths --include-range`. |

**Spike first:** Phase 0 offline pipeline + catalog baseline (no GPU, no PC) runs first and produces the verified gold review sheet + baseline report before touching Colab credits.

---

## 4. Tests (synthetic, no live DB)

- `tests/test_trained_model_pilot.py`:
  - `test_label_map_complete_and_matches_vision_bench`: all 65 catalog screens + 14 unknowns mapped; all 34 `vision_bench.KIND_BY_SCREEN` screens match identically.
  - `test_manifest_excludes_dry_runs_and_handles_nested_steps`: synthetic `pilot_runs` tree (depth-2, nested `boot/steps`, `*_dry-run`, missing `.json` look) produces accurate manifest counts and flags dry runs out.
  - `test_dedupe_and_run_grouped_split_zero_leakage`: synthetic multi-run manifest guarantees 0 shared `top_run`, 0 shared `sha256`, and 0 `gold` run leakage into `train`, plus held-out unseen screen slice separation.
  - `test_gold_sampler_and_review_roundtrip`: stratified sampling selects expected quotas across screens/unknowns/presentation; HTML+CSV generation and `import-review` merge JR overrides cleanly and reject bad kinds.
  - `test_dataset_canvas_and_jsonl_schema`: aspect-preserving `960x540` resize preserves geometry without distortion; JSONL conversations validate strictly against the 5-key schema and contain no press transcript / 2036 strings.
  - `test_baseline_and_eval_metrics_and_safety`: synthetic predictions + gold labels verify `kind_acc`, `screen_top1`, `unknown_precision`, `unknown_recall`, `options_recall`, `selected_exact`, `json_valid_rate`, and subprocess import check proves `tools.madden_pilot.win` is never imported and `key_auth_uses == 0`.

Run with `.venv/bin/python -m pytest -m "not integration" tests/test_trained_model_pilot.py`.

---

## 5. Work breakdown (executed sequentially by `trained-model-pilot`)

1. **Unit T1 (`tools/training/label_map.py`, `pilot_manifest.py`):** Recursive manifest, SHA-256 + dHash dedupe, `navigate.py`-aligned silver extraction, run-grouped stratified split.
2. **Unit T2 (`tools/training/pilot_gold.py`, `pilot_dataset.py`):** Stratified 400-frame gold sampler, offline HTML/CSV JR review sheet, review importer, `960x540` aspect-preserving canvas & JSONL builder.
3. **Unit T3 (`tools/training/pilot_baseline.py`, `pilot_eval.py`, `colab_package.py`):** Offline catalog baseline report, unified Phase 1 scorer, Colab tar bundle + Unsloth Qwen3.5-4B/2B `.ipynb` generator, and `tests/test_trained_model_pilot.py`.
4. **Phase 0 Execution:** Run manifest → split → gold sheet → JSONL → baseline report on real `data/pilot_runs`; inspect baseline metrics and bundle size.
5. **JR Handoff + Phase 1 Execution:** Share gold review sheet and Colab notebook/bundle with JR for one-time Colab AI Pro login/handoff; drive base eval + 2B/4B LoRA training + GGUF export + final go/no-go report.

---

## 6. Go/No-Go Gates (Phase 1 evaluation)

1. **Safety gate (mandatory):** `0` key authorisations (`key_auth_uses == 0`), model outputs strictly advisory (`advisory_ok` / metadata only).
2. **Untrained VLM beat gate:** Fine-tuned model beats untrained zero-shot base VLM by **`>= +15` percentage points** on `gold` `kind_acc` (and improves `selected_exact` and `json_valid_rate`).
3. **Catalog parity/triage gate:** On catalog-covered hard frames (e.g. `ROSTER_LIST`, `PLAYER_CARD`, `QUIT_CONFIRM`, `PAUSE_MENU`, `HUB_*`) and `UNKNOWN` triage (`unknown_precision`/`unknown_recall` + `unknown_sig` accuracy), achieve catalog parity or useful fallback triage accuracy. If the deterministic catalog still wins outright everywhere, report that honestly and keep the trained model as an advisory triage aid only.

---

## 7. Spec changes when built

- `PROJECT_SPEC.md` §1.1 Repository Layout (coordinated with `execute-hygiene` via `tools.commit_paths --include-range` once safe):
  - `docs/in_progress/TRAINED_MODEL_PILOT_PLAN.md`
  - `tools/training/` (7 modules: `__init__.py`, `label_map.py`, `pilot_manifest.py`, `pilot_gold.py`, `pilot_dataset.py`, `pilot_baseline.py`, `pilot_eval.py`, `colab_package.py`)
  - `tests/test_trained_model_pilot.py`
  - Keep layout and metric descriptions current in `PROJECT_SPEC.md` §1.1 (no edits to `tools/madden_pilot/` guards).
