# Trained-model opportunities in Project Mu

**Handoff:** M-5105 (`trained-model-research`, JR 2026-12-16) — *research only; no code, no PC, no database writes.*
**Status:** research report and a draft learning pilot (not an approved plan; JR decides what, if anything, is built).
**Author:** `deepseek-v4.1-flash (trained-model-research)` · **Date:** 2026-12-16 · **Main read at:** `8e0538aa`.
**Update (2026-12-16, Gemini Developer API retirement `OPEN_DECISIONS` D49):** the paid Gemini Developer API was retired
on 2026-12-16. Current-route statements below that still name Gemini vision/embeddings/TTS/fallback are historical as of
this report's snapshot: `newsroom/league_memory.py` now defaults to local Ollama `qwen3-embedding:0.6b` (keyless, fails
closed; no model download or live re-index yet), headshots/vision are local ComfyUI or Codex-subscription/Antigravity
subscription tools (never paid APIs), `tools/voice_cast/` is retired (local Kokoro remains the future route), and
`gemini_loop.py`/`router.py` are deleted. The local-embedding recommendation and all research facts/numbers are preserved.
**Question:** where in Project Mu's pipeline or development workflow could a trained / fine-tuned local model
improve performance, and what are the current (December 2026) fine-tuning options and open local models?

**How this was made.** Read the repo's docs, plans, and code on `main` (offline), counted the datasets on disk,
and did fresh web research on 2026-12-16. **Nothing here was trained, benchmarked or measured on the PC.**
Every VRAM figure, throughput and price is either a citation to a dated source or arithmetic on one, labelled
`[cited]` or `[derived]`. Repo numbers are `[on disk]` or `[doc]` with the file named. Web pages conflict on model
names, release dates and speeds; where they do, the conflicting source is named and the claim is marked unverified.

---

## 0. Bottom line — ranked short list

Ranked by *expected improvement × how well Mu's data fits × local 16 GB feasibility ÷ risk*, with learning value
for JR's first fine-tune called out separately (it favours small, clean, fast-iterating tasks).

| Rank | Opportunity | What happens today | Training data Mu already has | Candidate model and VRAM | Cost / latency | Main risk | Verdict |
|---|---|---|---|---|---|---|---|
| **1** | **Madden pilot state reader** — screen kind, options, selected row, UNKNOWN triage, scorebug layout | Rule catalog (`tools/madden_pilot/catalog.json`: 65 screens + 14 unknown signatures), OCR + geometric `border_highlight`; optional VLM only in spike (`vision.py`) | `data/pilot_runs`: **228 runs, 9,183 step PNGs + matching JSON, 14 GB** `[on disk]`; 202-frame bench manifest; 88-frame small; catalog labels are silver, not gold | **Qwen3.5-4B** bf16 LoRA **10 GB** — fits the 16 GB card `[cited Unsloth]`; 2B is 5 GB; serve as GGUF Q4 | Fine-tune = GPU-hours, ~$0 local or a few $ rented (RTX 4090 median **$0.44/hr**, 2026-12-16 `[cited]`); inference sub-second to ~1.5 s warm is the measured target class | Safety: a model must **never** authorise a key; labels are self-labelled from the catalog and leak catalog mistakes; game patches drift | **Do first — best learning project, real advisory/fallback value.** Keep catalog as authority |
| **2** | **Local fact-gate / claim-triage assistant** (small text model over claim + evidence pairs) | `newsroom/fact_gate.py`: whole-evidence judge on **DeepSeek V4.1 Flash** (Go), 3 verdicts, ≤ 60 claims, 400k-char evidence window; rewrite loop. Week-2: 50→8 contradictions (84% removed) but 6/14 flagged and real false positives | `fact_gate` payloads stored per article in the league DB; triage doc with 8 hand-verified residual claims (`FACT_GATE_FLAG_TRIAGE_2026-11-13.md`); audit repros (`data/audit_reports/`) | **Qwen3.5-0.8B/2B** bf16 LoRA **3–5 GB** for classification, or 4B (10 GB) for short reasoning; CPU/GPU serving is cheap | Local $0; short calls 1–3 s class; saves Go calls/latency if used as prefilter/triager — **not** as sole gate | False negatives would let fabrications through; evidence is long and needs retrieval, so a small model must see structured snippets, not the raw 400k | **High value, bounded scope:** classify/triage claims or rank suspicious ones; gate stays authoritative until recall is proven |
| **3** | **Local embedding model** for league memory and repo search | `newsroom/league_memory.py` now uses the local Ollama embedder, default **`qwen3-embedding:0.6b`** (1024-dim, keyless, fails closed with `LocalEmbeddingError`; `newsroom/local_embeddings.py`); the paid `gemini-embedding-001` API was retired 2026-12-16 (no model downloaded or live re-index run yet). Local `_LOCAL_EMBEDDER` hook exists; PostgreSQL `REAL[]` brute-force cosine | Article/tweet/record corpus embedded through `search_league_memory`; query results; board/archive text for other search | **EmbeddingGemma-300M** (308M, < 200 MB RAM claimed, Matryoshka 768→128) or **Qwen3-Embedding-0.6B**; QLoRA **3 GB** / LoRA **6 GB** per Unsloth `[cited]` | CPU or GPU, near-free, ~no allowance; offline | Retrieval quality gap vs the legacy Gemini embeddings must be measured before/after re-indexing; legacy rows are dimension-filtered until re-embedded | **Low-risk, immediate win and a gentle first embedding fine-tune** |
| **4** | **Short-form voice LoRA** — Agent Wire tweets, press lines, GM rationales, memory takes | All on **`glm-5.3-flash`** via OpenCode Go (allowance decision, D3): ~112–126 tweets/week, ~80 articles/month; GLM trailed Gemini on JR's blind tweet read (46 vs 35); short sites ≈ $45/mo list | `backup_latest.sql` archive **2,467 posts (104k words)** + **413 articles (764k words)**; `docs/sample_articles` 19/161k words; persona configs (40 archetypes/61 traits/201 accounts); validators (`check_line`, `validate_rationale`); eval harnesses (`social_quality_report`, `social_model_compare`, `llm_compare`); **but archive text is model output, not human-approved gold** | **Qwen3.5-4B** bf16 LoRA **10 GB** local; 9B is 22 GB (rent 24 GB; Unsloth advises against QLoRA on Qwen3.5) or rent a 24 GB card for **Qwen3.8-27B QLoRA** `[cited]` | Local $0; nightly GPU queue or idle GPU; short prompts fit context easily | Style collapse from training on flawed outputs; fact drift (validators must stay); data provenance/ToS for synthetic text | **Worth a bounded experiment** (e.g. tweets or GM lines), not a replacement for cloud article writing |
| **5** | **Kokoro accent / voice adaptation** and local TTS | Kokoro-82M blends on CPU measured (`VOICE_EXPERIMENTS`); Gemini 3.8 TTS voice cast in `tools/voice_cast/` (retired 2026-12-16, package deleted; local Kokoro remains the future local voice route); regional-accent plan already drafted, **paused awaiting JR** | 36-voice frozen run; 2,144-voice catalogue audit; corpus-prep scripts; 4,352 learnable style floats in a `(510,1,256)` pack | **Kokoro-82M** style-vector training: expected **< 4 GB VRAM** on the local 5070 Ti `[doc]`; Qwen3-TTS / VoxCPM2 as external comparisons | Minutes on local GPU; CPU render 0.18–0.33 s first audio, 5–6× real-time idle | `misaki` G2P stays General American (approach ceiling); likeness rules (no cloning, aggregate speakers only); product priority | **Cheap learning exercise already planned**; do only if JR wants accent/voice work |
| — | **Do not start with:** GM/trade/draft decision policies, progression/retirement learned policy, full local article writing, pipeline screen-OCR replacement, dev-workflow code review models, face/portrait re-rankers | Deterministic fitted policies and cloud agents already work or are retiring; labels are thin, or locality doesn't matter | See §3.7–§3.8, §4.3 | — | — | Tautology (learning the engine's own output), weak labels, data scarce | Listed with "what would change it" |

---

## 1. Hardware, VRAM and cost envelope

### 1.1 Machines and the GPU queue

| Box | Spec | Role for training/inference | Source |
|---|---|---|---|
| **PC-1** (`mu-box`) | Ryzen 7 9700X, **RTX 5070 Ti 16 GB** (16,303 MiB total; ~13.8 GB free measured 2026-11-19), 24–32 GB DDR5, 1 TB NVMe; Windows 11 + WSL2 | The only realistic local training box. `.venv` already runs `torch 2.15.0+cu132` with CUDA on Py 3.14 | `docs/reference/PC_HARDWARE.md`; `docs/not_started/REGIONAL_ACCENT_POC_PLAN.md` S5 |
| **Mac** (`jrs-macbook-pro`) | M1, 16 GB unified | Ollama host measured for pilot vision: warm **6.2 s** a frame for `qwen2.5vl:7b`, vs **2.2 s** on the PC with Madden running; not adopted | `docs/reference/LOCAL_VISION_HOST.md` |
| **Madden** | Shares the same 16 GB GPU. A resident 7B VLM took the GPU to **14,064 / 16,303 MiB (86 %)**, first call after eviction **13.4 s** (9.9 s load), warm 2.2 s | Live pilot inference competes with Madden; training should **not** run while Madden is playing; the pilot wants warm/lightweight models, the nightly queue can take heavier ones | `docs/reference/LOCAL_VISION_HOST.md` §5.1 |
| **GPU queue** | `pipeline/gpu_queue/` — sequential VRAM model residency, pauses when `Madden27.exe` runs, tiers Text → Image → Audio, SQLite `data/gpu_queue.db`; handlers still mostly scaffolding | Already the designed place for a batch/offline local model; no fine-tune code exists yet | `pipeline/gpu_queue/README.md`, subagent survey |

There is **no fine-tune script anywhere in the repo today** (only provider/router seams, Ollama probes and bench tools,
a Diffusers image backend, and docs/plans that mention LoRA experiments). `needs-review` on any "we already do X" claim:
`docs/done/V3_STUDIO_PLAN.md` lists writer/player LoRA experiments as planned/unverified.

### 1.2 What fits 16 GB **for training** (Dec 2026 sources)

Unsloth's Qwen3.5 fine-tuning guide gives bf16 LoRA VRAM (their 1.5× faster / ~50 % less-VRAM claims vs FA2 are
vendor claims):

| Model | bf16 LoRA VRAM `[cited Unsloth]` | 4-bit QLoRA note | Fits local 16 GB training? |
|---|---:|---|---|
| Qwen3.5-0.8B | **3 GB** | — | Yes, easily (classifiers, embeddings-adjacent text) |
| Qwen3.5-2B | **5 GB** | — | Yes, comfortably |
| Qwen3.5-4B (unified vision-language) | **10 GB** | QLoRA possible but Unsloth **does not recommend QLoRA on Qwen3.5** "due to higher than normal quantization differences" | **Yes — the sweet spot for a local vision LoRA** |
| Qwen3.5-9B | 22 GB | Same QLoRA warning | Training not on 16 GB (inference Q4 ~6 GB fits) |
| Qwen3.5-27B / 35B-A3B | 56 GB / 74 GB | — | No (rent or skip) |
| Qwen3.8-27B (dense VLM, 262k ctx) | > 36 GB | **QLoRA works with 24 GB** `[cited Unsloth]` | Rent a 24 GB card; tight at 24 GB |

Other datapoints:

- A DataCamp tutorial (2026-08-14) fine-tuned **Qwen3.5-4B Vision** with 4-bit QLoRA on a rented RTX 3090 (24 GB):
  300 samples, 30 steps, max VRAM **~14 GB**, average **~9 GB**; format/template correctness mattered more than steps,
  and setup was fiddly `[cited: datacamp.com/tutorial/gradient-checkpointing]`. This corroborates ~10–14 GB for 4B; it
  also shows why an RTX 4090/3090 24 GB rental is the safe fallback for QLoRA when 16 GB is tight.
- EmbeddingGemma-300M: Unsloth reports **QLoRA 3 GB / LoRA 6 GB** `[cited: unsloth.ai/docs/basics/embedding-finetuning]`.
- GRPO/RL is much heavier than SFT: Unsloth's memory-efficient RL docs report e.g. 54.3 GB VRAM for Llama 3.1 8B at
  20K context with 8 generations (vs 510.8 GB TRL+FA2) `[cited]`; Unsloth ships a **Qwen3.5-4B Vision GRPO** notebook
  and 0.8B–4B Colab SFT notebooks. RL is a later step, not a first project.
- Qwen3.5-0.8B QLoRA news-classification tutorial exists (DataCamp, 2026) — small-model task adaptation works, but
  remember small models' factuality on open-ended generation is weak: Artificial Analysis (2026-03-05) reports high
  hallucination rates for Qwen3.5-4B/9B on AA-Omniscience `[secondary]`. Fine-tune small models for **classification /
  extraction / structured bounded tasks**, not open-ended fact recall.

### 1.3 Cost arithmetic

- **Local:** $0 cash; electricity and time. The 5070 Ti is idle much of the day; a 4B LoRA for a few thousand frames
  is an afternoon-scale experiment to measure (DataCamp's 30-step smoke test is minutes; a proper 2–3 epoch run on
  2–4k images is GPU-hours). Do not promise exact wall time before Phase 1 measures it.
- **Rented 24 GB:** GetDeploying's live page (updated **2026-12-16**) gives RTX 4090 median on-demand **$0.44/GPU-hr**
  across 18–21 providers, cheapest in-stock **$0.19/hr** (Packet.ai), spot from **$0.16/hr**; RunPod Community **$0.34/hr**,
  Secure **$0.89/hr** `[cited: getdeploying.com/reference/cloud-gpu/nvidia-rtx-4090]`. A 4–10 hour fine-tune is
  therefore **roughly $1–5** rented. Free options from Unsloth: Colab notebooks for Qwen3.5 0.8B/2B/4B Vision; Kaggle
  gives 30 h of 2×T4 per the Qwen3.8 guide `[cited Unsloth]`.
- **Serving:** local inference costs $0 marginal; the cost is GPU contention and latency, not dollars. Cloud comparisons
  in the repo: the whole newsroom desk was ~$125/mo on Gemini 3.8 Flash, ~$29/mo on `glm-5.3-flash` at list rates;
  short sites (tweets + memory + scouting + GM) ≈ $45/mo total, with the articles ~73 % of the bill
  (`MODEL_ROUTING_EVALUATION.md`, `GLM_UNIFICATION_MEASUREMENTS.md`, 2026-11-12). **A local model cannot take the
  article bill** (25–184k-token tool loops don't fit beside weights and quality is below frontier cloud); it could
  take some short calls, and the fact-gate/embedding calls, if quality holds.

---

## 2. Map — where Project Mu makes decisions today

A compact inventory. File:line references are from `main` at `8e0538aa`; exact counts are `[on disk]` on 2026-12-16.

### 2.1 Madden pilot (`tools/madden_pilot/`)

- **Catalog + rules, not a learned classifier.** `catalog.json` holds **65 screens** and **14 `unknowns` signatures**
  `[on disk]`. `screens.py:classify(frame)` returns the first catalog screen whose OCR words match its `all/any/none/line_is`
  tests, else `UNKNOWN`; `unknown_signature()` names known non-screens (loads, sim overlay, foreign window, blank capture).
- **Selected row is geometric.** `screens.border_highlight(Frame, options)` reads the filled selection band or outline around
  option text from the screenshot's pixels — the model never authorises a key. `navigate.Pilot` confirms Space only through
  `confirm_on`, checks the highlighted label, and stops on unreadable selection, forbidden keys, or unknown frames. Recovery:
  known-unknown `policy: handback|wait`; frozen UNKNOWN (15 s and 3 looks) gets one Back only where `unknown_back` allows;
  `recovering()` tracks it.
- **Two OCR backends.** Windows OCR through the Windows driver (`win_agent.py look --ocr`; labels/headings exact, stylised
  numbers garble: `OVR→WR`, `$10.9M→SIO.9M`), and a **CPU-only RapidOCR PP-OCRv5 mobile** backend (`cpu_ocr.py`,
  ONNX Runtime, zero VRAM), which the pilot now defaults to (`MU_PILOT_OCR=cpu`, docs 2026-12-09). Looks are hash/digest-first
  (`screens.py`, `navigate.look`), so most idle polls cost no OCR.
- **No VLM runs in the production pilot loop.** `vision.py`/`vision_bench.py` are used only by the spike agent
  (`spike.py`: `spike-look --describe`, `spike-analyze`), `ollama:<tag>` (provisional live pick `qwen3.5:4b`, 3.3 GB;
  heavy `qwen2.5vl:7b`) or DeepSeek fallback, compact prompt because a long JSON-key prompt made `qwen3.5:4b` return empties;
  `data/spikes/vision_choice.json` does not exist at the root (the bench wrote `data/spikes/bench_sample/vision_choice.json`),
  so a fresh checkout falls back to `ollama:qwen3.5:4b`. Vision never authorises a key; a disagreeing selection refuses.
- **Measured baseline** (`data/spikes/bench_sample/bench.md`, 2026-11-12, 202 frames): `qwen2.5vl:7b` — kind **0.490**,
  options recall **0.593**, selected exact **0.169**, median **1.48 s**, p95 **2.29 s**, 6.51 GB VRAM; tool verdict:
  **live pick: none** under its 5 GB budget; heavy pick `qwen2.5vl:7b`. `docs/reference/LOCAL_VISION_LATENCY.md` already
  concluded the promising route is **fine-tuning a small VLM on the pilot's own labelled frames**, not a bigger download.
- **Speed is already good.** Across 4,385 step JSONs carrying `timing_ms`: capture median **71.6 ms**, OCR **126.3 ms**
  (p90 892 ms), save 181 ms, classify **0.5 ms** — the pilot's own rules are fast and zero-VRAM; a VLM adds 0.5–2 s and GPU
  contention. A learned model's case is **accuracy/coverage**, not speed.
- **Data** `[on disk]`: `data/pilot_runs` has **228 run dirs, 9,183 `steps/*.png` (+ 9,183 `.json` sidecars), 9,222 PNGs total,
  14 GB**, plus 6,900 unlabelled recorded `.jpg` bursts (960 px/5 fps) and 133 fixture PNGs. Of the 9,182 files matching
  `NNNN_<screen>.png`, **1,944 are `UNKNOWN` (21.2 % of named files)**; ~52–53 distinct screen/unknown names. `catalog.json`
  labels are the **catalog's own past classifications** (silver labels — misclassifications are inherited); the 202-frame
  sample is 24 screens, kinds `hub 67 / dialog 64 / menu 61 / loading 10`, with 71 having a `selected` value derived by
  `border_highlight`, not human annotation. `vision_bench.build_labels()` currently maps only **34 screens** in
  `KIND_BY_SCREEN`: ~**4,074** depth-2 frames are buildable today while **4,475** are unmapped (incl. `ROSTER_LIST` 1,706,
  `UNKNOWN` 1,665, `PLAYER_CARD` 422); 16 catalog screens have zero frames on disk. **There is no large human-gold label
  set on disk.** Older docs quote 2,467 labelled frames and 8,944 looks; disk now holds 9,183 looks — the docs are stale.
- **Observed failure modes:** unknown/un-catalogued screens (the older corpus snapshot counted **2,005 UNKNOWN frames in 247
  of 415 runs** — `data/pilot_corpus/unknowns.md`, stale vs 228 current runs); CPU RapidOCR's proportional word-box
  reconstruction (`cpu_ocr._split_line_words`) gives weaker boxes for `border_highlight` than winrt boxes; unreadable selection
  (`QUIT_CONFIRM` NO on 110 of 159 quit frames), tile-name misreads (`TUNE-NF1`, `TUNE-UA`), header week/year branch logic
  (the pixel template reader is good: header-band corpus 3,984 frames, 3,972 correct / 133 `None` / **0 confident-wrong**,
  but 469 real frames have an unprovable drawn year and stop; 153 year fixes), clock misses (`O:18`), and hand-rule
  recovery/back-out choices.

### 2.2 Newsroom long-form articles

- **Model:** `newsroom/model_default.DEFAULT_WRITER_MODEL` = **`muse-ember-1.1`** through OpenCode Go (JR 2026-12-18, D55,
  after the model-cast blind test; `glm-5.3-flash` from JR 2026-11-13, D3, was the previous default),
  same autonomous ReAct tool loop (50-call cap, `newsroom/tool_loop/{go_transport,openai_loop}.py`; `gemini_loop.py` and
  `router.py` were deleted 2026-12-16). The default is OpenCode Go `muse-ember-1.1`; local Ollama is explicit and there
  is no paid Gemini fallback (the Gemini Developer API was retired 2026-12-16). National, Mu Fantasy, local and custom
  commissions share it.
- **Volume/cost** `[doc]`: 10 national + 9 fantasy slots/week ⇒ **19 articles/week, ~80 articles/month**, 10,200 calls/month;
  newsroom is ~73 % of the LLM bill; article prompts carry a 28–32k-char system prompt, 43–49k-char assignment, 49 research
  tools and 50-call cap; context 25–184k tokens (45k median / 72k p90), ~86 % cache hits. The loop's directives, 68 configured
  article types (41 national + 27 fantasy), personas, fact tools and curatorial rules are in `PROJECT_SPEC.md` §7 and
  `newsroom/config/`. Measured live Gemini week 3: 1,351 s total media, 19 articles + Agent Wire $3.97; Go retime: 673 s,
  19/19 saved (3 clean/9 rewritten/7 flagged), 112/112 Agent Wire, 0 failed; stitched week ~1,000 s (~17 min). Archive model
  comparison (6 slots): Gemini $0.427/article, GLM $0.053/article, Muse $0.030/article; JR blind read GLM 10 > Gemini 9 ≈ Muse 9.
- **Fact gate** (`newsroom/fact_gate.py`, `swarm_dispatcher.py:1591+`): after writing, **`deepseek-v4.1-flash` on Go**
  judges each claim against the whole evidence window (`EVIDENCE_LIMIT=400,000` chars, `MAX_CLAIMS=60`, low thinking, temp 0;
  ~$0.006 and 60–150 s per article) into SUPPORTED / CONTRADICTED / UNSUPPORTED; contradictions trigger a rewrite prompt;
  malformed answers get JSON repair + one retry; a gate outage returns `skipped` and never fails the write. Measured week-2
  slate (`FACT_GATE_FLAG_TRIAGE…2026-11-13`): 14 articles, 50 contradicted claims on drafts → 8 on published (84 % removed),
  **6/14 "flagged" (43 %)** but only 8 residual claims; 2 of those were **checker false positives** (Dan Quinn/WAS true fact
  "not in evidence"; a per-game average used against a one-game claim) and one writer team swap was real. Week 3: 19 articles
  15 clean/4 rewritten/0 flagged; week 4 Go: 3/9/7. The triage lists the eight claim-by-claim; an invented player
  (Isaiah Carson) in one GLM article escaped a 40-claim capped check — evidence windows 100–200k still miss names (~1.7 %).
- **Invalidators/validators:** `validate_rationale`, `check_style`, press `check_line`, fact gate, `media_guard`, `run_context`
  week cutoffs, `verify_newsroom.py`. They are deterministic or regex/LLM-checks, not learned models.

### 2.3 Agent Wire (tweets), memory takes, persona voices

- `newsroom/social_desk.py` / `social_writer.py` / `social_publish.py`: **`glm-5.3-flash`** (`SOCIAL_MODEL`); full week
  **~112–126 posts incl. ~15 replies** (clamped 80–130), 23 post kinds, structured JSON output, week mix by news, writer
  biases (`persona_relationships`), picks/calls graded; 201 accounts, 40 writer archetypes/61 traits, 32 GM voice cards.
  Prompt is short (~3.7k-char system, ~2k-char user) — one call, no tools, so a local model is technically trivial to serve.
- **Quality baseline** (`docs/reference/P8_02_SOCIAL_MEASURE.md`, 2026-11-13): archived baseline DB holds **2,467 posts**
  (2036 slice 1,876); the season-2036 slice had **60.6 % distinct two-word openers, 24.9 % forward-looking, 61.8 % citing
  3+ numbers**, median 45 words. The 15 live local posts were clean on repetition (100 % distinct openers, 0 % 3+ numbers) but
  only **13.3 % forward** (gate 30 % FAIL at n=15) and the national weekly social slate had **0 rows** (run stopped early — a
  pipeline bug, not a model result). GLM's blind tweet read by JR vs Gemini: **Gemini 46 pts, GLM 35, Muse 39** (GLM last on
  11 of 20, `GLM_UNIFICATION_MEASUREMENTS.md` §8) — the D3 move was for allowance, and the quality work is still owed.
- **Archive is not gold.** The 2,467 posts are model output from the old Gemini era with known repetition/box-score habits;
  fine-tuning on them raw would imitate the flaws the plan is trying to remove.

### 2.4 Press conferences

- `newsroom/press_room.py` / `press_agents.py` / `press_facts.py` (`PRESS_MODEL = glm-5.3-flash`; user subjects pause for JR);
  coach openings, reporter turns, `coach_pick` fallback, question/answer validation (`_validate_coach_reply`),
  `press_facts.check_line`, patience budget, post-presser `reporter_judgment`, relationship envelopes, history memory
  (`counterpart_memory`). Calls are short prompts (~1–2.5k chars), 6 workers, 20–25 questions max, one session per team-week.
- **Reference corpus** (`docs/reference/PRESS_CONFERENCE_CORPUS.md`, `tools/press_corpus.py`): **175 real head-coach postgame
  transcripts, 2,092 parsed questions (~258k words)**, 30 of 32 teams, 2023–2025, from ASAP Sports; 28 MB directory with 175
  `.txt` plus 1,789 raw HTML captures `[on disk]`. **Rules:** ASAP Sports copyright — used locally for research/testing only;
  raw transcripts stay git-ignored; **"no transcript is redistributed, committed, or fed to a model"** (D8; corpus doc
  §Sources). Using it as training data would require JR's explicit decision and a fresh terms review, not just a script.
- **Measured press cost/latency:** one Gemini presser = **83 calls, 278,679 input tokens, 111.1 s, $0.0474** (P1-10; after
  the prompt-sheet fix from 133 KB raw/49k-token calls down to ~14 KB); 32 pressers/week ≈ 2,650 calls / ~$1.52 on Gemini;
  Go retime: 29 executed, 0 failed, 223 s. **Local spike:** one warm 5-call round on installed Ollama `gemma4:12b` **5.3 s**
  ⇒ ~74 s / 64 calls per presser extrapolated; cloud half not measured. A local presser is technically fast enough to matter
  if quality held; per-turn validation and fact sheets already exist to gate it.

### 2.5 GM agents, trades, free agency, contracts, scouting, draft

- **Policy decides; the LLM mostly speaks.** `engines/gm_direction.py`: `direction_score` = z(proj_wins) + 0.5 z(team_ovr) +
  0.25 z(opp_adj_credit_recent) + 4·(trajectory_multiplier−1) − 0.3·max(0, starter_age−27.5), persona tilt, bands top-10
  CONTEND / bottom-8 REBUILD, hysteresis 0.3, overrides; `positional_needs` slot gaps weighted by trade position weight and
  expiry. `engines/trade_value.py`: log-linear market worth `ln(cap_hit)=a_group+b·(OVR−75)` fitted on live contracts with a
  1.20 market premium, empirical age ΔOVR bands shrunk toward generic, dev premiums (+1/+2/+2 to age 26, 60 % visible to other
  teams), discounted surplus over 5 years by direction, `u_T` need multipliers, pick curve from the latest completed draft
  (2036: 224 actual picks; priors `PRIOR_PICK_OVR`/`PRIOR_PICK_HIT_SHARE`, PAVA smoothing, pick scarcity). `gm_trade_engine.py`
  (3,307 lines): acceptance threshold `theta_T = base·(1−aggressiveness)` (THETA $1.5M in season / $300k shaped, urgent
  overpay), seeded softmax on joint surplus (`SOFTMAX_TEMP=$1M`), exhaustive or constructed package search, legality
  (cap/roster/NTC/fairness `FAIRNESS_SHARE=.25`, pick depth, division taxes), pacing (targets 30 in-season looks / 15–20
  offseason proposals, `OFFSEASON_PASSES=6`), trade shapes RENTAL/SWAP/BLOCKBUSTER 80/15/5, draft-day premium 1.35.
  Free agency `free_agency_engine.py` scores offers by `U = .45 fin + .25 role + .20 team + .10 scheme` with acceptance bar
  `.68+.005·(OVR−75)` clamped [.55,.80], −.15 in season, seeded mood/choice noise ±.03 and wave cooling. Transactions
  `plan_resign`/`plan_offers`/cutdown are deterministic surplus/need rules; contracts/CBA values are scaled estimates.
- **LLM seams here:** `gm_llm.py` default `glm-5.3-flash` for bios/rationale/negotiations/scouting prose; `gm_writer`
  builds one line with fact sheet + card + history + `SPOKEN_RULE`, validated by `validate_rationale` (regex money/numbers/
  players/teams/status) and `check_style`, retry once then template. **Exception:** `engines/agent_loops/*` can let a model
  choose among engine-legal options on budgeted marquee cases (`MARQUEE_PER_WEEK=4`, off/shadow by default; seeded
  `policy_choice` otherwise) — never the trade engine or negotiation action. `custom_commission.classify_prompt` and
  `draft_interview_classify` are short LLM classification calls (local-plausible).
- **Measured gap** (`A4_OFFSEASON_GENERATION.md`, 2026-12-11): Mu makes **8/9/12 offseason trades vs real NFL 45–84
  (median 74)**; causes are funnel-level (only 17–25 proposals/offseason; cap/fairness filters dominate; ~6 of 29 initiators
  find any legal+acceptable candidate; exhaustive-search legality ~0.6–2.4 %), not a text problem. Scouting
  (`scouting_value.py`): hidden `V = OVR + PV[group] + AGE[age]`, weekly consensus decaying error from 3.0→1.5, 32 team
  boards `T=V+e_team`, `q_team` bootstrapped from one 2036 draft (54 linked R1–R2 picks); 2037 class **388 prospects**,
  2036 class **389 with 224 actual picks**; dev traits hidden until 500 snaps; 3 imported classes 450 prospects × 55 hidden
  ratings (`data/draft/`); real NFL history loaded in DB 24,873 players / 61,537 season lines / 7,276 games / 7,154 draft picks
  (cache 142 files, 1999–2025).
- **LLM cost here is tiny** (< $2/mo for `gm_*`, scouting, press, inbox; `MODEL_ROUTING_EVALUATION.md`).

### 2.6 Progression, retirement, the tuning loop

- `engines/progression.py` (2,180 lines) is a **parametric** OVR-delta engine: age/OVR/dev-trait/games/injury/league-shape
  terms plus ceilings and exits (`EXIT_BASE .05`, per-year .06 after 29, cut hazard .6 below the CUT_QUANTILE .10 cut line,
  forced retirement 37 / K,P 41, bisection `_exit_factor` to match reference class size). `progression_fit.py` replays a
  snapshot league and coordinate-searches **22 tunables** (plus `progression_long.py`, `progression_long_fit.py` with
  **7 exit constants**), calibrated against real nflverse 2015–2025 targets (`data/tuning/decision_targets.json`).
- **Mu does contain two fitted statistical models already:** `engines/dev_quality.py` is a **ridge least-squares** model of
  within-season ΔOVR on age/OVR band/dev/rookie (RIDGE=1.0, residual-sd bands, team shrinkage `n/(n+20)`, narrative only,
  from 2036 windows); `retirement_policy.py` is a **logistic** model with hand-calibrated spline curves per position and
  health/ability/opportunity terms (review/active policies, off/shadow/active by default off). Neither is a neural net;
  they show the codebase is comfortable with small honest statistical fits.
- Measured 2026-12-11: replay **0.30 s/season** on the idle box (fast path), 20-season×60-eval search on 14 workers **147 s**;
  long run combined 0.9269→0.8827 at the search seed but the only accepted move was **seed-fragile (2 of 4 seeds)** and
  downgraded to "no constant recommended". Targets get A1–A7 gates; `progression_fit` backtest MAE ~1.134 vs ≤1.15 gate;
  the performance term correlates 0.03 with Madden backtest and worsens MAE 1.13→1.19; A1/A2 gates fail for several
  positions; `data/tuning` is ~30 GB/39k files `[on disk]`.
- This is a **fitted simulation**, not a learned policy. Replacing it with a neural net risks tautology and explainability;
  the only plausible learned helpers are surrogate/optimisation aids or a survival model from real careers, and the loop
  already runs fast enough (see §3.7).

### 2.7 Pipeline capture/extraction and save reader

- **Two OCR stacks** (subagent inventory, docs): Apple Vision (`extract_*_ocr.py`, guarded by `HAS_APPLE_VISION`) for prospects,
  injuries, team overalls, transactions, draft results; **Gemini vision (`gemini-3.8-flash`) structured JSON** — the
  `extract.py` / `pipeline/ocr_extractor.py` path at this report's snapshot, retired 2026-12-16 (the Gemini Developer API is
  retired and those files are no longer present; current extraction uses the save reader and local OCR). Historical notes:
  Pydantic models for box scores, schedule, roster, team stats; 8 parallel workers;
  merge/voting/misread re-read; roster card cross-check vs Vision. Classical fallbacks: `pipeline/template_classifier.py`
  (10 templates, `PRUNE_FILE`), `pipeline/attribute_digits.json` (10 averaged 28×16 digit glyphs), `extract_prospects_ocr.py`
  glyph reader for HT/WT (`assets/prospect_htwt_digits.png`), x-band extractors.
- **Known errors:** Vision digit flips `1↔7`, `3↔8`, `5'11"→5'1"` (`NOTES.md`), reasoning-in-cell corruption, duplicate rows across
  page overlaps, dropped narrow `I`; all patched with regex homoglyph tables, vote/re-read, or save-reader switch.
- **Direction:** `pipeline/save_reader/pc_save_reader.mjs` and the V3 plan retire most screen OCR (`extract` source ~$2/day
  projected to go away). So pipeline OCR is **not** where a new model should start, except where the pilot or a surviving
  capture path needs numeric reading. `captures/` currently has **0 PNG files** (29 files, 132 MB: JSON/logs); only 133 fixture
  PNGs in `tests/fixtures/` and the 9,222 pilot PNGs are real image data.

### 2.8 Commentary, spoken register and voice

- **Madden commentary is pre-recorded clips**; Project Mu only maps names: `pipeline/commentary_names.py` resolves a surname to
  a Madden `PLYR_COMMENT` audio ID, with 7,865 community entries (`data/commentary_m27.json`) + **1,811 save-harvested
  entries** (`data/commentary_save_m27.json`) `[on disk]`; suffix/accent normalization, Double Metaphone + Levenshtein candidate
  ranking for renames, review CSV. 93.5 % active-player coverage was reported; remaining errors are phonetic candidates
  on new/rare surnames (once the `commentary * _names` exact match fails). Small ML opportunity, not a big one.
- **Spoken register** (`engines/spoken.py`: `spoken_name`, `spoken_pick`, `SPOKEN_RULE`) is deterministic text normalization
  for prompts/TTS, used by GM writers, press agents, inbox voice, voice cast.
- **Voice cast** (`tools/voice_cast/`, 2026-11-19): Gemini 3.8 TTS voice design/stock; 125 cast rows (59 designed + 66 stock),
  200-voice cap, spend ledger, JR approval, cached WAV render (`0.0025–0.0069` per preview measured; `voice_cast/` data 47.8 MB).
  **Retired 2026-12-16 (D49):** the Gemini Developer API and the package are gone; local Kokoro remains the future route.
- **Local TTS experiments already exist on paper/CPU** (`VOICE_AGENTS_FEASIBILITY.md`, `VOICE_EXPERIMENT_KOKORO*.md`):
  Kokoro-82M blends on CPU — 36 voices, MFCC verifier EER 11.4 %, d′ 2.45; 12 of 1,260 directed trials closer than same-person
  repeats; first audio 0.18–0.33 s idle, 5–6× realtime; near-twin scaling limit ~28 twins/player at 2,847 players and a
  10 % twin-share capacity of ~36 voices with 9 male bases; pitch/rate widening added only 4 % spread. JR's ear said voices
  skew too high/light; a deepening dose system followed. **Regional accent PoC plan**
  (`docs/not_started/REGIONAL_ACCENT_POC_PLAN.md`, D31): train a Kokoro-native `(510,1,256)` style pack (`delta_global` +
  16 knots = 4,352 learnable floats) on aggregate Southern speakers, local RTX 5070 Ti, < 4 GB expected, **paused awaiting JR**
  between $0 local Kokoro PoC and paid ElevenLabs Voice Design; explicitly not full Kokoro weight fine-tuning unless JR decides
  after listening. `misaki` G2P stays General American (accent is prosody/formants, not phoneme substitution).
- **Live color-commentary layer** (V3 §6 / `ART_AND_AUDIO_FEASIBILITY.md`): Madden's play-by-play stays; Mu adds colour on
  top from what it knows. Latency budget is **~1–2.5 s per play** between plays; it needs structured play-by-play data
  (save writer or RAM hook research — separate HANDOFF) + fact-checked script + TTS. Cloud TTS is ~$0.012–0.017/1k chars;
  local Kokoro is $0. No trained commentary model exists yet; the first deliverable is the script/fact pipeline, TTS second.

### 2.9 Validation, development workflow, faces/headshots

- **Deterministic checks:** `tools/offseason_check`, `pipeline/drift_check.py`, `load_capture` transactional checks,
  `validate_rationale`, press `check_line`, `verify_newsroom`, `verify_session.sh`, 548 test files. No learned test selection
  or regression predictor.
- **Workflow corpora on disk:** `data/audit_reports/` **284 `report.md` / 6,493 files / 2.1 GB** (findings, repros, verdicts);
  `data/commit_audits/` **1,362 reports**; coord plane `data/coord/mu_coord.db` ~2,428 messages, 287 sessions, 0 open tasks
  at inspection (board traffic, claims, handoffs). Good text corpus for retrieval/classification experiments, weak as
  gold labels for code-review decisions.
- **Faces/portraits:** `headshots/facescan/` uses InsightFace ArcFace embeddings + 68 landmarks + calibration floors (0.35
  real-photo, 0.32 AI-target) to build Tier T cyberfaces from a 601-file base-head library (`data/facescan` 1.1 GB); local
  headshot generation uses Diffusers SDXL/SD3.5/Flux with IP-Adapter/ControlNet via `headshots/local/backends.py` and a mock
  backend; `data/headshots` 771 MB (321 donor files, 741 college-women files). Event/photo classification or a learned
  quality/identity re-ranker could help production (P8-15 / dynamic presentation work is active), but it is a separate
  product track and not the strongest first fine-tune for this brief.
- **Commentary-name matching** and **tuning surrogate** are two small extra ideas with clear labels (see §3.8).

---

## 3. Opportunity catalogue (detailed)

Each entry: current approach → why a learned model could (or could not) beat it → data Mu has → candidate model/VRAM →
latency/cost → risks → expected impact.

### 3.1 Madden pilot state reader — **Rank 1**

**Current.** A deterministic text catalog over OCR + pixel-geometry `border_highlight`. This is strong where it exists
(it cannot hallucinate a key, is ~0.2 s CPU OCR + 0 VRAM, and its pixel digit reader has **0 confident-wrong** reads in
3,984 header frames). Its weakness is **coverage and garbling**: new/unknown screens cost a catalog entry and a replay
study (~1,950 saved UNKNOWN looks); CPU RapidOCR’s proportional word boxes weaken `border_highlight`; some selection rows,
tile names and clocks don’t read; a 202-frame A/B gave `qwen2.5vl:7b` only 0.490 kind / 0.169 selected — a general VLM is
**worse** than the catalog today. A fine-tuned 2–4B VLM is not a replacement for the live catalog driver; it is a candidate
for (a) **advisory triage** on UNKNOWN/frozen frames ("what does this look like? is it a load or a new dialog?"),
(b) **reading the selected row / options** when geometry fails, (c) **new-screen recognition** for the catalog's manual
mining loop, and (d) **scorebug layout/network checks** (the spike agent's presentation audit).

**Why training can beat the VLM baseline.** The 9,183 frames are in-distribution (same game, UI font, resolutions) and the
GUI literature shows small VLMs fine-tuned on tens of thousands of screenshots reach strong grounding
(ZonUI-3B 3B trained on one RTX 4090; GoClick 230M; ScreenSpot/GUI papers via web search §5). A 4B model with LoRA can learn
Mu's exact 53+ screen classes and output schema far better than a zero-shot 7B. Expect large gains over the **untrained VLM**
on kind/options; the honest question is whether it beats the **existing catalog** enough on hard cases to justify wiring it in.

**Data.** `data/pilot_runs`: 228 run dirs, 9,183 `steps/*.png` + JSON sidecars, 9,222 PNGs, 14 GB; ~53 names, UNKNOWN 1,944
(21 %); `bench_labels_sample.json` 202 frames / 24 screens / 4 kinds / 71 with selected; `bench_labels_small.json` 88.
`catalog.json` supplies options and rule definitions; `vision_bench.build_labels()` can rebuild labels for any run, but it
maps only **34 screens** and yields **~4,074 buildable depth-2 labels**, leaving **4,475 frames unmapped** (`ROSTER_LIST` 1,706,
`UNKNOWN` 1,665, `PLAYER_CARD` 422, `PLAYER_EDIT_APPEARANCE` 129, etc.) — extend the kind map before thinking "9k labeled".
Also `data/pilot_runs` holds **6,900 unlabelled recorded JPGs** (960 px/5 fps) for any temporal/event task later.
**Critical caveats to design around:**
1. Labels are **catalog-derived (silver)** — a misclassified frame is labelled with the wrong screen, and UNKNOWN frames are
   excluded from `build_labels` (so a model trained only on that set never sees the negative class). The 202-frame sample's
   kind mapping and selection are also rule-derived; only the 10 presentation frames were hand-labelled by the orchestrator.
2. Frames from the same run are near-duplicates; **split by run, not by frame**, or the held-out score is meaningless.
3. `selected` labels come from `border_highlight` itself (circular). For a highlight reader, gold labels must be human/spot-reviewed
   or come from a different signal.
**Mitigation:** spend Phase 0 building a **human-audited gold evaluation set** (300–500 frames stratified by screen and by
UNKNOWN, including hard/new frames, double-checked against what was actually on screen; keep the rest as silver training
data). This is the most valuable one-off cost of the whole project, and it also improves the catalog.

**Model/VRAM.** Qwen3.5-4B unified vision-language, **bf16 LoRA 10 GB** fits the 16 GB 5070 Ti (`[cited Unsloth]`; Unsloth
vision notebook/DataCamp 2026-08-14 recipe, vision+language layers, `UnslothVisionDataCollator`, `r=16`). Qwen3.5-2B (5 GB)
is the lighter alternative; 0.8B (3 GB) for a pure classifier-style experiment. QLoRA on Qwen3.5 is not recommended by Unsloth
(use a 24 GB rental if you need 9B/27B or 4-bit training). Export adapter/merged model to GGUF Q4 for Ollama/llama.cpp.
**Note on thinking:** Qwen3.5 thinks by default; either train/ask for direct answers (compact output, `enable_thinking=False`
in templates/parameters) or mix reasoning examples — the pilot's own S-A finding was that a long prompt made 4B emit empty
answers, so target output must be short and strict (a JSON schema or fixed label set), and tolerant parsing stays.
**Data format:** image + compact instruction + target JSON (screen/kind, options, selected, or a fixed label);
train on assistant responses only (`train_on_responses_only=True` / completion-only loss).
**Latency/cost.** Training local $0 or ~$1–5 rented 4090/3090; measure hours in Phase 1. Inference: publish a measured
p50/p95 on a held-out run at 1280 px; expect warm 4B VLM in the ~0.5–2 s class (measured baselines: qwen2.5vl:7b 1.48 s
median/2.29 p95; gemma4:e4b 0.6–0.7 s/frame; qwen3.5:4b ~0.7 s warm on one frame but empties on long prompt) `[doc]`.
**Risk & guardrails.**
- **Never let a model authorise a key.** The model is advisory: it may name a screen or a selected option, but a key
  press still passes `confirm_on`, `confirm_ok`, `forbidden_keys`, highlight geometry or a human, unchanged.
- Distribution drift: game update, new mod pack, resolution change; monitor confidence and fall back to catalog/UNKNOWN.
- 21 % UNKNOWN + silver-label noise means metrics must separate "agrees with catalog" from "correct on gold".
- **Expected impact:** medium-high on *robustness/coverage* (fewer unknown hand-backs, faster catalog growth, new-screen
  triage, optional read when geometry fails), low on *speed* (catalog is already fast, no VRAM); high on *learning value*:
  a clean, bounded, local vision fine-tune with a real evaluation roster and reuse for screenshot/numeric tasks.

### 3.2 Pilot/pipeline numeric & structured reading (adjacent to 3.1)

**Current (2026-12-16).** The old Apple Vision OCR + Gemini structured extraction path (`extract.py`, `ocr_extractor.py`
Pydantic schemas at this report's snapshot) was retired with the Gemini Developer API on 2026-12-16 and those files are no
longer present; current extraction uses the save reader and local OCR. Classical digit templates and glyph readers handle HT/WT and attribute digits; pilot relies on OCR for labels,
selected rows, tile names and some header words, while its header week/year digits already use a **pixel template reader**
(`header_band.py` from `pipeline/attribute_digits.json`) with **0 confident-wrong in 3,984 frames** (3,972 correct, 133
`None`, 153 year fixes, 469 unprovable-year stops). Most pipeline screen OCR is being retired by the save reader
(`pc_save_reader.mjs`); check whether the remaining `extract_*_ocr.py` paths still run before investing.
**Where the remaining headroom actually is:**
1. **Pilot highlight/selection & word-box weakness:** RapidOCR on CPU reconstructs word boxes proportionally from line
   boxes when it has no exact boxes (`cpu_ocr._split_line_words`), and `border_highlight` depends on exact boxes; unreadable
   rows/tile names (`TUNE-UA`, `QUIT_CONFIRM` NO), clock misses (`O:18`) and unknown frames are the live residual. A model
   can read highlight/options/clock from pixels independent of OCR box geometry (the 0.169 selected exact of the zero-shot
   VLM is the floor to beat, not the target).
2. **Test existing open OCR/VLM models first** — DeepSeek-OCR 2 (2026-01-28, weights public), PaddleOCR-VL-1.5 (0.9B,
   claimed 94.5 % OmniDocBench v1.5, 2026-01-29/04-03), Qwen3.5-2B/4B zero-shot on cropped Madden panels vs Apple Vision/
   RapidOCR. Document benchmarks are **not** game-UI benchmarks; measure on 50–100 real crops.
3. **Fine-tune a small crop reader** (Qwen3.5-2B vision LoRA 5 GB, or a ViT/CNN digit head on fixed crops) for any fields
   that still misread badly in surviving capture paths (HT/WT, draft pick/transaction rows if still used; streaming-era
   `extract_*_ocr.py` is `PRUNE_FILE`/save-reader-retired). Fixed crop classification is cheap, fast (<100 ms), learns from
   few hundred labels, and can mix real crops with synthetic glyphs from `pipeline/attribute_digits.json`. Do **not** rebuild
   the pixel header digit reader that already has 0 confident-wrong reads; extend or leave it.
**Data:** pilot PNG+JSON give screen regions and OCR word boxes (crops), tests fixtures 133 PNGs, `pipeline/attribute_digits.json`
for glyph shapes, `pipeline/assets/prospect_htwt_digits.png`; ground truth for extracted values comes from the loaded DB/save.
**Risk:** labelled crops are scarce; OCR ground truth must be verified (never trust the current reader as truth on its own
failures); a crop reader must return abstain/confidence for the pilot; document benchmarks don't transfer automatically.
**Verdict:** fold the pilot **selected-row/clock/unknown** read into the same Phase 1 vision fine-tune as auxiliary tasks;
test off-the-shelf OCR-VL models before training a bespoke one; skip replacement of retiring pipeline OCR unless a use survives.

### 3.3 Local fact-gate / claim-triage assistant — **Rank 2**

**Current.** Every article gets a whole-evidence claim-level check by DeepSeek V4.1 Flash (Go): 3 verdicts, up to 60 claims,
400k-char evidence window, 1 retry on malformed JSON, rewrite prompt on CONTRADICTED. The week-2 measure: 546 claims judged
on drafts, 50 contradicted → 8 on published (84 % removed); headline "43 % flagged" means 6/14 articles still had ≥1 claim.
Two of the eight residuals were **checker false positives** (true fact absent from evidence, e.g. Dan Quinn coaching WAS;
a per-game average used against a one-game claim). The triage also shows what a model must NOT do: invent contradictions from
missing evidence.
**Why a trained local model fits.** The task is fundamentally **classification over structured (claim, evidence snippet)
pairs**, not open-ended writing. Small models are good at bounded classification/entailment; a fine-tuned 0.8B–4B can run on CPU/GPU
in $0, freeing Go calls and enabling cheap **first-pass triage** (mark claims for the cloud gate; or a second opinion on
residual flags; or per-game/retrieval suspicion). **It should not replace the gate's recall** until measured on labeled articles.
**Data / label plan.** Stored `fact_gate` JSON payloads per article in the league DB (claims + evidence + verdicts; the
migration landed 2026-11-12, so `backup_latest.sql` 2026-10-29 predates it — use the live DB read-only); the triage doc's 8
residual claims with ground truth (6 TP, 2 FP); audit repros and `fact_gate` plan §3.1/§3.2 (18 compared articles, false-positive
classes); week 2–4 runs add ~50 articles' claims. Labels from the cloud gate are **silver** (its false positives are inherited),
so build a small gold set of claims (e.g. 200–400) labelled by JR/auditor on the triage rubric, including tricky per-game and
not-in-evidence cases. The structured evidence already exists in the prompt (fetched tool results); to fit a small model,
encode claims with the relevant evidence snippets (retrieval/structured table) rather than 400k raw chars.
**Model/VRAM.** Qwen3.5-0.8B bf16 LoRA 3 GB (classification head/generative JSON) or 2B 5 GB; 4B 10 GB if reasoning helps;
could run on CPU in the queue, leaving GPU for other work. Alternative classical NLI/cross-encoder (e.g. small BERT/ModernBERT
fine-tune) is even cheaper if the task is binary contradiction; start with a small generative classifier for flexibility.
**Latency/cost.** Local $0; <1–3 s per claim batch on GPU (CPU slower). Cloud gate today: ~**$0.006 and 60–150 s per article**
(DeepSeek V4.1 Flash on Go; ~$0.12 a 19-article slate), and a rewrite round adds another writer pass; if a local prefilter
catches clear contradictions early it could cut rewrite time and Go usage — measure. Embedding/memory search is separate.
**Risk.** **Catastrophic false negatives** (letting a fabrication pass) are worse than false positives; keep the cloud gate
authoritative, or require a calibrated high-confidence local "SUPPORTED" subset only with measured recall on gold. Evidence
cutoff/week rules, rookie rule, per-game guard must remain deterministic code (they already are). Gate outage semantics
(`skipped`, never fail article write) must stay.
**Expected impact.** Medium-high: fewer false flags/rewrites, cheaper and faster triage, a concrete, well-bounded fine-tune
on real Mu data; **do not** try to fine-tune a small model to write articles here.

### 3.4 Local embeddings for league memory / retrieval — **Rank 3**

**Current (2026-12-16 after D49).** `newsroom/league_memory.py` embeds `news_feed`, `agent_memory_entries`,
`franchise_records`, `league_record_entries` through the **local Ollama embedder** in `newsroom/local_embeddings.py`,
default **`qwen3-embedding:0.6b`** (1024-dim, keyless, fails closed with `LocalEmbeddingError` when Ollama or the model is
unavailable) — the paid `gemini-embedding-001` path was retired 2026-12-16. No model download or live re-index has been
run yet: legacy Gemini rows (3072-dim) are filtered out by the query-dimension check until re-embedded. It stores `REAL[]`
in Postgres, brute-force numpy cosine, enforces cutoffs (`is_visible_week`), metered as `memory_index`. It already has
`set_local_embedder(fn)` and local hooks; the re-index CLI/ops runbook is documented in `PROJECT_SPEC.md` §3.3o (a live
re-index still needs backup/JR approval and an eval).
**Candidate models (Dec 2026).** **EmbeddingGemma-300M** (308M, 2k context, >100 languages, Matryoshka truncation
768→512/256/128, under ~200 MB RAM claimed; QLoRA 3 GB / LoRA 6 GB `[cited Unsloth/HF blog]`) or **Qwen3-Embedding-0.6B**
(0.6B, local CPU/GPU; an 8B variant exists but is heavy; a vendor case study reports +39 % nDCG@100 on legal retrieval by
fine-tuning 8B — vendor, not independent). For Mu's corpus a **0.3–0.6B embedding model** is the right size; run on CPU or
GPU overnight.
**Data and fine-tune.** Build a retrieval eval from real queries the tool receives (writer tool calls `search_league_memory`
in articles) plus held-out article/record pairs: measure Recall@k / MRR of the legacy Gemini embeddings vs the local base
vs a **fine-tuned embedding model** on pairs (query, relevant snippet) mined from articles and memories. Fine-tune (Matryoshka-aware contrastive) only
after the base eval shows a gap; tiny data and a few minutes on GPU.
**Latency/cost.** Public 300M embeddings on CPU are tens of ms–hundreds of ms per query; batch indexing of the DB is minutes;
local is $0 and offline, replacing the retired per-call Gemini embedding charges and 30 s timeout/retry fragility (`media_guard`
notes a 429 used to lose a memory search). **Risk:** low; dimension mismatch/normalization in existing DB rows, re-index cost,
and stale cutoffs (cutoff filter is applied in Python; keep). Quality may be slightly lower than the legacy Gemini embeddings
on prose; measure before/after the local re-index (there is no paid Gemini fallback).
**Expected impact.** Medium-low but **very high ease/low risk**: $0, offline, resilient retrieval, and a friendly first
embedding fine-tune with clear metrics. Also useful for the dev workflow (search 284 audit reports / commit audits / board
messages) and for deduplication; not a headline product win by itself.

### 3.5 Short-form voice LoRA — Agent Wire / press / GM lines — **Rank 4**

**Current.** All short text sites moved to **`glm-5.3-flash`** on OpenCode Go by D3 (allowance, not a measured quality win).
GLM's measured standing: Agent Wire JR blind read **Gemini 46 / Muse 39 / GLM 35** (GLM last on 11/20); inbox voice 5–4 to GLM
(a wash, p95 3.06 s vs 4.0 s budget); memory/scouting/GM/press quality reads **not taken** (`GLM_UNIFICATION_MEASUREMENTS.md`
§1). Newsroom articles stay cloud (context/tool loop/quality), but tweets (~100/wk, ~5,100 calls/mo), memory takes
(~2,500/mo), scouting notes (~500/mo) and GM lines (<300 calls/mo) are short prompts and tiny outputs; the old analysis put all
short sites at ~$45/mo and ~$2/day before capping thinking. A local 4B/9B can run on the nightly GPU queue or idle GPU, has
fixed output schemas, and gives **offline/No-allowance** capacity (useful when Go hits a weekly limit — a call currently
raises and a site writes nothing/falls to template).
**Why fine-tuning could help.** Persona voices (199 accounts, writer archetypes, GM voice cards, beat reporters) are a
**style/consistency task**; LoRA on curated accepted examples plus a preference objective (DPO/GRPO) can beat prompt-only
for consistent tone if the data is good. But the existing archive is **model-generated** (old Gemini era) with measured
flaws: 60.6 % distinct openers, 61.8 % citing 3+ numbers, repetitive reaction templates, and live forward-looking failed
(13 % vs 30 % gate). Training on raw archive posts would teach those habits. The plan must be: curate/judge examples (JR or a
rubric + validators), pair with negatives from failed posts/inbox tests, and hold out a blind JR read.
**Data** `[on disk/acceptance guide]`: archive snapshot `backup_latest.sql` (2026-10-29) has **413 articles (763,525 words,
mean 1,848)** and **2,467 tweets (104,471 words, mean 42)** in `news_feed` — 2035: 93 articles + 591 tweets; 2036: 320
articles + 1,876 tweets; plus `agent_memories` 218, `agent_memory_entries` 3,362, `llm_usage` 14,846 rows. `docs/sample_articles/`
adds 19 curated sample articles (160,880 words) and `docs/writers/` 6 style docs (19,944 words). Config: 40 archetypes / 61
traits / 201 accounts / 68 article types / 32 GM voice cards; `newsroom/config/social_desk.json`. Validators: `check_line`,
`validate_rationale`, `social_quality_report` gates (opener distinctness, forward rate, 3+ number share, length). Eval harnesses:
`tools/social_model_compare.py`, `tools/llm_compare.py` (9 short tasks, Ollama supported), `tools/persona_side_by_side.py`,
`tools/liveliness_experiment/`, `tools/article_model_compare.py` + `article_factcheck.py`; blind-read results in docs. Archive
caveats: 2036 facts are **discarded fictional league data** — V3 explicitly says it is a benchmark corpus, *not* automatically
human-approved training data, and the snapshot predates fact-gate labels. **Real human transcripts** (175 pressers) are
**not** releasable into prompts/training: the corpus rule says no transcript is "fed to a model" — they can only be used as
reference/test evaluation unless JR changes the corpus rule and terms review.
**Model/VRAM.** Start with **Qwen3.5-4B** bf16 LoRA **10 GB** (text + can share the vision base, though separate adapters are
cleaner), or **Qwen3.5-9B** trained QLoRA on a rented 24 GB card / Qwen3.8-27B QLoRA 24 GB if quality demands; **Gemma 4 E4B**
(4B effective, 3–5 GB inference, Apache 2.0, strong on-device agentic tuning) or **Nemotron 3 Nano 4B** (hybrid Mamba-Transformer,
tool/instruction focus; ~5 GB via Unsloth) as alternative bases. Serve Q4 GGUF via `engines/llm_provider.py`'s existing `ollama`
provider or the `newsroom/tool_loop/router.py` OpenAI-compatible path (`vllm`/`ollama`).
**Latency/cost.** Local $0; short prompts ~1–3 s class; obvious candidate for nightly GPU queue (`pipeline/gpu_queue/`) as
text tier. Renting a 4090 for a full SFT/DPO run is dollars.
**Risk.** Fact errors in a persona's mouth are gated by existing validators but those validators are regex/heuristic and
can be fooled (Isaiah Carson escaped a capped gate); the model must never invent numbers, players, or moves (keep fact sheet +
validators). Style collapse/overfitting to a few phrasings; persona count is large (201 accounts, 40 archetypes + per-person
relationships) — a single LoRA may blur voices; per-archetype adapters or prompt+adapter hybrid need measurement. Data
provenance: synthetic data from cloud models has ToS/training-rights questions (Go models' terms differ; check before bulk
generating training text, and do not bulk-hammer the Go allowance for distillation). Press transcripts are external copyright
and corpus rules forbid feeding them to a model. The exercise is optional relative to article quality; **scope it to one site
(e.g. Agent Wire or GM rationale) and one eval (blind read + gate metrics)**. Already-wired seam: `engines/gm_llm.make_llm`
and `social_writer.write_post` accept `ollama:<tag>`, `press_room` goes through `generate_text`, `llm_compare` accepts Ollama
specs — the article tool loop (`SwarmDispatcher._execute_agent`) builds OpenCode Go clients only (the Gemini Developer API was
retired 2026-12-16) and is **not** wired for local (and shouldn't be, at 16 GB).
**Expected impact.** Medium if it works: a measurable quality lift for tweets/press/GM voices (the current GLM baseline is known
to trail), lower reliance on Go allowance and pressure on weekly limits, offline resilience. Low on the main article bill, which
stays cloud.

### 3.6 Voice / commentary TTS adaptation — **Rank 5**

**Current.** Kokoro-82M on CPU for local voice blends (measured above); Gemini 3.8 TTS voice cast in `tools/voice_cast/`
(cloud, paid previews, 200-voice cap — retired 2026-12-16, package deleted; local Kokoro remains the future local voice
route); regional accent PoC plan paused awaiting JR. Madden commentary is pre-recorded clips;
our only lever is `commentary_names` surname→ID matching plus optional colour layer script/TTS.
**Trained-model options.**
1. **Kokoro style-vector fine-tune (already planned, cheapest).** Optimize `(510,1,256)` style pack (`delta_global` + 16
   knots = 4,352 floats) through a frozen 82M model: expected **< 4 GB VRAM** on local 5070 Ti, minutes to hours; corpus of 4–8
   aggregate speakers (~15–20 clean min, Whisper transcription + VAD + LUFS), no cloning. Run the drafted Stage-1 `saban_sec`
   spike (`SPIKE_ONLY`) only if JR approves downloading corpus audio and installing ffmpeg/faster-whisper. If the style-vector
   ceiling is too subtle (G2P stays GA), JR decides whether to test decoder/predictor adaptation or a phoneme-capable model
   (Qwen3-TTS Jan 2026, VoxCPM2 2B Apache 2.0, Kyutai Pocket TTS ~100M CPU; web search) — external options need their own
   license/review and voice-agents feasibility already chose local Kokoro blends for per-person uniqueness.
2. **Commentary name matching model.** `commentary_names.py` currently ranks candidates by Double Metaphone + Levenshtein +
   same-letter/first-name/team heuristics over 7,865 community + 1,811 save entries. A small character/phonetic model
   (gradient-boosted or a tiny transformer/embedding trained on the known surname→ID pairs and on held-out known matches) could
   rank top-5 for unrecorded/odd surnames, predict 0/unrecorded confidence, and cut manual review CSV work. Data: the two
   lookup files (9,676 unique entries), aliases in saves, review CSVs; labels are noisy (same-surname different-people collisions
   exist, team constraints). Model size tiny, CPU, $0. Expected impact **low** (rename tool only), learning value high for a
   first classification/NLP project; guard against same-team duplicates and false "recorded" claims.
3. **Live colour layer (not a model first).** The latency budget (1–2.5 s per play) and the need for structured play-by-play
   plus fact-checked lines mean the bottleneck is data + script + TTS pipeline, not a fine-tune. If a local tiny generator
   is wanted later, LFM3-1.7B / Qwen3.5-0.8B/2B are candidates, but facts and latency must come first; treat as research.
**Risk.** Voice likeness rules: no cloning real people; aggregate speakers only, as D31; corpus source terms (YouTube/CORAAL)
and local-only data handling; misaki phoneme ceiling; product priority (JR hasn't chosen local Kokoro vs paid voice design).
**Expected impact.** Medium if voice/commentary is on the roadmap (it gives every character a distinct cheap voice and
completes an approved-pending PoC); **low as a bet compared with pilot/fact-gate**, and already partly scoped — do not start
without JR's go on the paused PoC.

### 3.7 GM / draft / progression learned models — **not ranked first**

Let's be specific about why the obvious "learn the GM decisions" idea is weaker than it looks:

| Area | Current mechanism | Could a trained model beat it? | Data reality | Verdict |
|---|---|---|---|---|
| Trade proposals / acceptance / valuations | Hand-shaped formulas fitted to live contracts (`trade_value.py` log-linear worth, age/dev curves, discounted surplus, need multipliers), package search, threshold `theta_T`, seeded softmax; LLM only speaks | A learned trade-acceptance ranker could predict acceptance or pace offers; but the league is one simulated world whose ground truth is the engine's own accepted/rejected proposals, and negotiation `reserve_for` is a seeded draw + simple markup | Logged `gm_trade_proposals` and `gm_trade_negotiation_turns` (options, choice, surplus, mood, legality) exist but only a few seasons: 17–25 proposals/offseason, 8–12 executed, 2036 draft 224 picks; real NFL trade history is small and not same-valued | Not to replace policy; a tiny logistic model on **negotiation/proposal logs** is a plausible decision-support experiment for the A4 pacing gap (offline ranking only) |
| Draft value / scouting | Hidden `V = OVR + PV + AGE` formula; synthetic consensus noise; team boards with `q_team`; 3 imported classes × 450 prospects × 55 hidden ratings; OVR reproduction 446/450 ±1 | Predict busts/dev traits from college/ratings data? Dev trait is hidden until 500 snaps; only one prior draft with outcomes; hidden `V` is not an empirical label | 389 + 388 prospects, ~2 seasons outcomes, 224 actual picks, 1,740 awards/7,154 real picks in real history; but real NFL draft mapping to Mu ratings/progression absent | Not viable; wait for 3–5 drafts with outcomes; interpretability matters |
| Progression / retirement | Parametric OVR delta + exit hazard, coordinate search over 29 constants vs real nflverse 2015–2025 targets; replay 0.30 s/season. **Two small statistical fits already exist:** `dev_quality.py` ridge regression (ΔOVR on age/OVR band/dev/rookie) and `retirement_policy.py` logistic spline curves | Replacing the engine with a learned policy risks tautology, explainability loss and breaking the tunable contract; a **surrogate** on logged candidate→score pairs could cut search cost; a survival model on real unsigned 2015–2025 careers could suggest exit constants (note exits are currently pinned to reference class size) | Real nflverse 2015–2025 is rich (DB: 24,873 players, 61,537 season lines, 862 team seasons, 1,740 awards; cache 142 files), 30 GB `data/tuning`, 20-season replays; but fit/A1–A2 gates fail on several positions and accepted gains are seed-fragile | Low priority; note `dev_quality`/`retirement_policy` prove small statistical models fit the codebase — extend those rather than replace the engine |
| GM/FA/contract decisions (free agency waves, cuts) | Deterministic policies + constants (`free_agency_engine` utility weights .45/.25/.20/.10, accept bar + mood noise; transactions plan_resign/plan_offers; owner policy); A4 explains funnel causes (cap/fairness, cohort sizes), not a model deficiency | Learning tactics from real NFL transaction history (1999–2025 in `nfl_history`) could in principle rank behaviours, but policy outcomes are simulated by Mu's own engine and JR controls user teams | Real transaction/history tables exist (24,873 players, 61,537 lines, 7,276 games, 7,154 picks; transaction rows) but mapping to Mu cap/pick mechanics is a project itself | Research question later, not a first fine-tune |
| GM/persona lines, negotiations, agent loops | `glm-5.3-flash` short calls with sheet + validator; `agent_loops/*` optional model choices among legal options on ≤4 marquee/week (off/shadow by default) | Same as §3.5 short-form voice; bounded structured output is plausible for a local 4B fine-tune; a model choosing among engine-legal options is a tiny ranking task | Small volume, few logs relative to tweets; validators exist; `gm_trade_negotiation_turns` logs options/choices | Fold into §3.5, or a tiny option-rank experiment on agent-loop logs; not the priority |
| Napper/fantasy projections | Deterministic shrunk PPR projections + matchup factor; league sim/draft/waiver/lineup heuristics; no LLM | A learned projection/matchup model could in principle improve K/DEF early-season errors (MAE 3.25–3.29 PPR; K/DEF worse than league average early), but history is tiny (29/285 2035 games with defensive lines) | Few seasons, sparse defensive/kicking lines | Not now; wait for 3+ seasons of complete lines |

Also note the **GM decision problem is mostly a data/calibration problem already measured** (`A4_OFFSEASON_GENERATION.md`):
the cap/fairness funnel and expiring-contract cohort explain the trade shortfall, and adding proposal volume barely moves
movers. A neural net on top of the current labels would mostly learn the engine's own quirks.

### 3.8 Dev workflow, validation and small extras

- **Audit/commit triage and duplicate-finding** (284 audit reports, 1,362 commit audits, 548 test files, 2,428 board messages):
  a local embedding model (same as §3.4) could power semantic search/dedup across reports/commits/board; a classifier predicting
  finding severity/owner or flaky tests could be tried, but labels are noisy, historical outcomes are confounded, and the cost of
  wrong triage is high. **Retrieval, not classification, is the low-risk win.** A small local model for "is this a duplicate of an
  archived finding" is plausible once reports are embedded.
- **Rationale/press validation second opinion:** `validate_rationale` and `press_facts.check_line` are reinforcement; a small
  local entailment classifier trained on validated/rejected lines could flag likely numeric/entity errors before the template
  fallback, but hard rules must stay authoritative (same pattern as §3.3).
- **Tuning surrogate:** only if the 20-season search gets much bigger; currently 147 s.
- **Commentary-name ranker:** see §3.6 item 2; tiny, CPU, measurable.
- **Headshot/face quality re-ranker:** ArcFace + calibration already works; a quality classifier would need human labels and a
  product owner; not this brief's priority.
- **Article fact-check CLI** and `tools/article_factcheck.py` share `fact_gate` functions; any §3.3 model plugs into one seam.
- **No-code path for JR to learn:** Unsloth Desktop / Studio (Mar 2026 beta) runs locally with a web UI, exports GGUF, and
  supports Qwen3.5/Gemma 4/Qwen3.8, TTS/audio/embeddings; Colab/Kaggle notebooks for Qwen3.5 0.8/2/4B Vision are free
  (`[cited Unsloth]`). For the very first run, a small text classification/embedding task on CPU-friendly 0.8B/300M is a
  gentler start than a 4B vision LoRA; for product value, the pilot vision LoRA is the best first real project.

---

## 4. Ranked recommendation and scoring

### 4.1 Score matrix (1 = weak, 5 = strong; judgement, not measurement)

| Rank | Opportunity | Data readiness | Headroom today | 16 GB fit / latency | Risk (5 = low risk) | Expected impact | Learning value | Overall |
|---:|---|---:|---:|---:|---:|---:|---:|---|
| 1 | Pilot state reader (4B vision LoRA, advisory) | 4 (9,183 frames; gold set needed) | 4 (unknowns, OCR garble, VLM 0.49/0.17) | 4 (10 GB LoRA; ≤~1.5 s warm) | 4 if advisory-only | 4 robustness | 5 | **A** |
| 2 | Fact-gate claim triage (0.8–4B text) | 3 (payloads + triage; needs gold claims) | 3 (84 % caught, residual FPs/rewrites) | 5 (3–10 GB; CPU possible) | 3 (false negatives; keep gate) | 3–4 cost/quality | 4 | **A−** |
| 3 | Local embeddings (EmbeddingGemma-300M / Qwen3-0.6B) | 4 (existing hook, corpus, queries) | 3 (cost/429/offline) | 5 (CPU/GPU tiny) | 5 | 3 | 4 | **B+** |
| 4 | Short-form voice LoRA (tweets/GM/press) | 3 (archive flawed; validators; 175 real pressers unusable without rule change) | 4 (GLM trails on tweets; want offline) | 4 (4B 10 GB; 27B rent) | 2 (fact/style drift; provenance) | 3–4 if scoped | 4 | **B** |
| 5 | Kokoro style/accent + local TTS | 4 (frozen run + plan) | 3 (voices too generic; product uncommitted) | 5 (<4 GB; CPU serve) | 3 (likeness, G2P ceiling) | 2–3 | 4 | **B−** (gated by JR) |
| — | GM/draft/progression learned decisions | 2 | 2 (engine needs calibration not capacity) | 4 | 2 (tautology/interpretability) | 1–2 | 2 | **C** |
| — | Pipeline OCR replacement | 2 (captures empty; save reader retiring) | 2 | 4 | 3 | 1–2 | 2 | **C** |
| — | Full local articles / code review | 2 | 1 (local capacity/quality vs cloud) | 1 (context, quality) | 2 | 1 | 2 | **D** |

### 4.2 What to do first, and why

1. **Build the gold eval set and run the pilot vision LoRA** — it is the best combination of a large real dataset, a clear
   metric, local 16 GB feasibility, safety containment (advisory only), and a reusable pipeline (same recipe transfers to
   numeric crops, scorebug layout, press/social vision tasks). It answers the repo's own open recommendation
   (`LOCAL_VISION_LATENCY.md` §4.4) with a real measurement instead of another zero-shot model.
2. **In parallel or next, the local embedding model** — near-zero risk, existing local hook, immediate $0/offline benefit,
   and teaches the embedding fine-tune loop with retrieval metrics before touching generation.
3. **Fact-gate triage** is the highest-value bounded text ML task; start with a data audit of stored `fact_gate` payloads and
   a 200–400 claim gold set before choosing 0.8B vs 2B vs 4B.
4. **Short-form voice** is a medium-term, judge-it-blind experiment; pick one site and one base (Qwen3.5-4B vs Gemma 4 E4B);
   curate accepted examples and preference pairs; never train on the raw flawed archive alone.
5. **Voice/Kokoro** only on JR's product call; the plan is already written and paused.

### 4.3 What not to spend time on now (and what would change that)

- **Replacing GM/trade/draft/progression policy with neural nets:** insufficient ground truth, tautology risk, explainability loss;
  the measured trade shortfall is a funnel/calibration issue. Revisit after 3–5 real simulated drafts/seasons and if a
  proposal-acceptance ranker shows signal on logged proposals.
- **Replacing article writing with a local model:** 25–184k-token tool loops, article quality/voicing and fact gating are
  better served by cloud models; local is for bounded short calls.
- **Pipeline screen OCR replacement:** the save reader is retiring it; spend effort on pilot live numbers if anywhere.
- **Fine-tuning on real press transcripts without changing D8/terms:** the corpus is reference/test only and raw transcripts
  stay local; using 175 transcripts for training would require JR's explicit approval and a fresh terms review.
- **Training on synthetic cloud outputs without filtering/rights check:** distillation works when teacher data is filtered by validators
  and mixed with high-quality examples; noisy synthetic samples dilute supervision (`Understanding KD in Post-Training`, arXiv
  2606.22942, 2026; PerSyn, arXiv 2510.10925, ACL 2026). Also respect Go/AI provider terms on generated data and do not bulk-generate
  training data through metered allowances without JR's decision.

---

## 5. December 2026 fine-tuning and local-model landscape (web research)

All URLs accessed **2026-12-16**. Vendor claims are marked; conflicting/undated pages are flagged. This is the "what's
current" section, not a knowledge-cutoff summary.

### 5.1 Open local model families that matter to Mu

| Model family | Release / date | Size / license | Vision / modality | Why it matters for Mu | Sources `[cited]` |
|---|---|---|---|---|---|
| **Qwen3.5 small dense** | Family blog Feb 2026; small models completed **2026-03-02** (0.8B, 2B, 4B, 9B; Base + Instruct); Apache 2.0; 262,144 ctx native, extensible ~1M | 0.8B–9B dense; unified VLM (vision encoder + LM; early-fusion multimodal); 201 languages | All native text/image/video; **Qwen3.5-9B vendor benchmarks**: MMMU-Pro 70.1, OCRBench 89.2, ScreenSpot Pro 65.2, OSWorld-Verified 41.8; 4B MMMU-Pro 66.3, OCRBench 85.0, ScreenSpot Pro 60.3 | **Primary candidates** for local vision (4B fits 10 GB LoRA; 2B/0.8B lighter) and text; Base checkpoints make fine-tuning first-class; Unsloth guides + free Colab vision notebooks for 0.8/2/4B | HF card `huggingface.co/Qwen/Qwen3.5-9B`; RIT summary 2026-03-02; Artificial Analysis 2026-03-05; Unsloth Qwen3.5 guide |
| **Qwen3.8-27B** | Qwen3.8 line 2026 (Unsloth guide; local 2026-10-28 doc dates 27B 2026-08-14); Apache 2.0; earlier Qwen3.6-35B-A3B dated 2026-04-16 in local doc | 27B dense unified VLM, 262K ctx, thinking controls | Text/image/video | Stronger local-quality option **if renting 24 GB** for QLoRA (Unsloth: QLoRA 24 GB; LoRA > 36 GB); not a 16 GB training target | Unsloth Qwen3.8 train guide; `docs/OPEN_MODEL_RESEARCH.md` |
| **Gemma 4** | **2026-04-02** Google blog (local doc lists 2026-03-31; blog is the primary date); Apache 2.0 | E2B, E4B, **26B-A4B MoE** (3.8B active), 31B dense; 128K (edge) / 256K (larger) | All models natively process images and video, variable resolutions, OCR/chart understanding; **E2B/E4B native audio input** for speech; native function calling, JSON, system instructions | E2B/E4B (~3–5 GB inference) can sit resident beside Madden and tune on 16 GB; 26B-A4B is tight inference (~14–16 GB Q4) and not a 16 GB fine-tune; 31B on bigger GPUs. Day-one TRL/Unsloth/vLLM/llama.cpp/Ollama/LM Studio support | Google blog 2026-04-02; `OPEN_MODEL_RESEARCH.md` |
| **Nemotron 3 Nano 4B** | **2026-03-17** NVIDIA HF blog; NVIDIA open model license | 4B hybrid Mamba-Transformer, distilled/pruned from Nano 9B v2; BF16, FP8, Q4_K_M GGUF; ~5 GB via Unsloth per search summary | Text (edge/on-device agentic, personas, tool use, instruction following, hallucination-avoidance focus) | A strong small **text** base for structured GM/short-call/persona tasks; fits easily; local NVIDIA blog says designed for local conversational agents/personas | `huggingface.co/blog/nvidia/nemotron-3-nano-4b` |
| **gpt-oss-20b** | 2025-08 (local doc) | 21B MoE / 3.6B active, Apache 2.0, ~13 GB Q4 | Text | Fits 16 GB inference and is fast; flat prose; useful as a baseline, not a vision/fine-tune pick for Mu | `OPEN_MODEL_RESEARCH.md`; NVIDIA NeMo docs (secondary) |
| **Liquid LFM3 / LFM2.5** | LFM3-1.7B **2026-10-27**, LFM2.5-24B-A2B **2026-10-13** (local research doc); LFM Open License v1.0 | 1.7B text/VL/Audio/Omni + decision variants; 24B-A2B MoE | 1.7B VL/Audio/Omni; ~1 GB resident | 1.7B is a candidate for **classification/structured JSON or live tiny tasks beside Madden** (not prose/voice copying); worth a baseline | `docs/OPEN_MODEL_RESEARCH.md` |
| **OCR specialists**: DeepSeek-OCR 2; PaddleOCR-VL-1.5 | **DeepSeek-OCR 2: 2026-01-28**; **PaddleOCR-VL-1.5: 2026-01-29, v2 2026-04-03** | DeepSeek-OCR 2: 3B-class VLM (`DeepEncoder V2`, causal visual token reordering), weights public; PaddleOCR-VL-1.5: **0.9B** ultra-compact VLM, 109 languages | Document parsing/OCR; Paddle claims **94.5% OmniDocBench v1.5**, Real5 robustness; DeepSeek video benchmarks are vendor-reported/secondary | Test off-the-shelf on Mu's table/card crops before training a bespoke OCR model; both are base candidates for fine-tuning table/numeric reading | arXiv 2601.20552; arXiv 2601.21957; search summary 2026 |
| **Small GUI grounding**: GoClick 230M; ZonUI-3B | **GoClick 2026-04-27**; ZonUI-3B arXiv 2025-06-30 rev 2025-07-18, WACV 2026 | GoClick 230M encoder-decoder; ZonUI-3B 3B | GUI element grounding; GoClick claims on par with larger VLMs from a refined 3.8M core set (of 10.8M); ZonUI-3B 84.9% ScreenSpot / 86.4% ScreenSpot-v2, **fully trained on one RTX 4090** with a 24K curated dataset | Evidence that **2–4B models learn GUI tasks on a single consumer GPU** and that curated/diverse data beats raw volume; not drop-in for Madden (need own labels + safety) | arXiv 2604.23941; arXiv 2506.23491 |
| **TTS/ASR**: Kokoro-82M (existing), Qwen3-TTS, VoxCPM2, Kyutai Pocket TTS; Parakeet TDT / Whisper | Qwen3-TTS **Jan 2026**; VoxCPM2 2026 guide; Pocket TTS ~100M CPU; Ming-3.0-tts Oct 2026 (secondary); Parakeet TDT 0.6B v2 / Whisper | Open TTS with cloning/design/fine-tuning; ASR small | Speech | Local TTS for cast/commentary; a Baseten blog found fine-tuning Qwen3-TTS on ~1.5 h LJ Speech did **not** materially beat zero-shot on similarity/MOS-style quality (vendor blog, treat cautiously) — supports trying style-vector/zero-shot first; ASR for voice agents/corpus prep | BetterStack guide; Baseten blog; Open ASR leaderboard arXiv 2510.06961; NVIDIA Parakeet card |
| **Embeddings**: EmbeddingGemma-300M; Qwen3-Embedding-0.6B/8B; ModernBERT | Hugging Face blog (EmbeddingGemma) + Unsloth embedding guide; Qwen3-Embedding card; ModernBERT | 300M; 0.6B/4B/8B; BERT-family | Text encoder | Local league-memory/search; **QLoRA 3 GB / LoRA 6 GB**, <200 MB RAM claimed, Matryoshka dims; vendor case study fine-tuned Qwen3-Embedding-8B +39 % nDCG@100 (8B too heavy locally) | `huggingface.co/blog/embeddinggemma`; `unsloth.ai/docs/basics/embedding-finetuning`; Fireworks blog (vendor) |

**Practical shortlist for Mu's 16 GB PC:** Qwen3.5-4B (unified VLM, best vision+text local training fit), Qwen3.5-2B/0.8B
(lighter tasks), Gemma 4 E4B/E2B (resident/light alternative; different family, may be useful for a second opinion), Nemotron 3
Nano 4B (small text agent/tool tasks), EmbeddingGemma-300M/Qwen3-Embedding-0.6B (retrieval), Kokoro-82M (TTS already present).
Qwen3.8-27B (rent 24 GB), Qwen3.5-9B (inference Q4 ~6 GB; training 22 GB) are the "quality step-up" options, not first runs.

### 5.2 Fine-tuning tools and recipes (Dec 2026)

- **Unsloth (core Apache 2.0; Studio UI AGPL-3.0)** — main low-VRAM training framework in every 2026 guide found. Qwen3.5
  fine-tune guide (2026 docs): 1.5× faster / 50% less VRAM claims vs FA2, bf16 LoRA VRAM table (0.8B 3 GB, 2B 5 GB, 4B 10 GB,
  9B 22 GB, 27B 56 GB), SFT via TRL `SFTTrainer`, `FastVisionModel`/`FastModel`, `UnslothVisionDataCollator`,
  vision/language-layer toggles, `train_on_responses_only`/`completion_only_loss`, GRPO/GSPO notebooks (Qwen3.5-4B Vision GRPO
  free notebook), free Colab notebooks 0.8B/2B/4B Vision, export to GGUF/merged 16-bit/vLLM/Ollama; **warns against QLoRA on
  Qwen3.5**; vLLM support requires a newer/nightly version (`0.16.0` lacks it per docs). **Unsloth Studio / Desktop**: open-source
  no-code local web UI (launched **2026-03-17**, beta) — train 500+ models text/vision/TTS/embeddings, data recipes from
  PDF/CSV/JSON/DOCX, 2× faster / 70% less VRAM vendor claims, offline, run GGUF/MLX/safetensors, export, OpenAI-compatible API,
  Windows/WSL/Linux/macOS. Good for JR learning; Apache core, AGPL optional UI.
- **TRL / Axolotl / LLaMA-Factory** — TRL supplies SFT/DPO/GRPO/KTO/reward trainers; Axolotl wraps it with vision-language
  LoRA support (Qwen-VL/Pixtral/LLaVA/GLM-4.6V/InternVL/PaddleOCR-VL etc. per its README and a 2026 comparison) and MoE expert
  LoRA; LLaMA-Factory is a broad unified fine-tuning UI/CLI with VLM examples. Sources conflict on current TRL version numbers,
  so check GitHub releases before pinning; a 2026-07-22 MarkTechPost comparison covered Unsloth vs Axolotl vs TRL vs LLaMA-Factory.
- **A verified beginner VLM recipe** (DataCamp, **2026-08-14**, Qwen3.5-4B Vision medical OCR): Unsloth + 4-bit QLoRA,
  300 samples, 30 steps, fixed 768×1024 image canvas (avoids Dynamo recompiles), vision+language LoRA `r=16`, max VRAM ~14 GB
  on RTX 3090, adapter saved; observed: base model could already read but followed structure poorly; fine-tune learned the
  format; still made drug-name OCR errors on a second sample. Lessons: correct chat/vision-conversation template is critical,
  data quality/diversity beats steps, setup (CUDA/venv/Docker) was the biggest friction; not an independent speed benchmark.
  This is the closest published recipe to a pilot vision fine-tune (images + structured text output).
- **RL / preference tuning (DPO, GRPO)**: useful only after SFT + good preference pairs/reward. Unsloth has GRPO/GSPO for
  Qwen3.5 text and vision; memory-efficient RL docs (8B example 54.3 GB vs 510.8 GB standard; LoRA/QLoRA GRPO now supported;
  small models local feasible; 4B vision GRPO notebook). Style GRPO paper (arXiv 2512.05747, CoNLL 2026) fine-tunes an 8B
  story model with an authorship-style reward and reports higher style scores than larger baselines, but notes narrative
  completeness remains a challenge — a caution for "teach voices with RL": style gains don't guarantee coherence/facts.
- **Distillation / synthetic data**: 2026 papers describe teacher-LLM synthetic data → filter with validators → fine-tune
  compact students matching 70–120B teachers at 20–30× smaller size (vendor-linked; treat cautiously); ACL 2026 PerSyn
  routes prompts across teachers for learnability (+8.7 % IFEval, +7.5 % MATH reported); "Understanding Knowledge Distillation
  in Post-Training" (arXiv 2606.22942, 2026) warns noisy synthetic samples dilute high-quality supervision and suggests warm-up
  with synthetic then high-quality final data. For Mu: cloud teacher + Mu validators as filter + mixed high-quality gold; **do
  not** dump unfiltered GLM-5.3/Gemini outputs into a fine-tune.
- **Small-model classification LoRA**: DataCamp tutorial (2026) fine-tunes Qwen3.5-0.8B with QLoRA on AG News 4-class news
  classification; reports strong adaptation vs base (snippet showed base accuracy 0.52/F1 0.459 before; post numbers not in
  snippet, so unverified). Supports 0.8B classifiers for fact-gate triage/name matching.
- **Embedding fine-tunes**: Unsloth embedding guide covers SentenceTransformers-compatible models (EmbeddingGemma, Qwen3-Embedding,
  BERT/ModernBERT) with QLoRA 3 GB for EmbeddingGemma-300M; Fireworks vendor blog fine-tuned Qwen3-Embedding-8B (+39 % nDCG@100
  on legal citation retrieval — vendor, 8B heavy locally).
- **Serving/quantisation**: llama.cpp GGUF Q4_K_M/Q8, Ollama (recent v0.30.x uses llama.cpp's llama-server as GGUF engine per
  community thread, not verified official), vLLM/SGLang for batch; LM Studio for local discovery; Unsloth exports GGUF/SafeTensors
  directly. Mu already has an Ollama provider (`engines/llm_provider.py` default `qwen2.5:14b`), an OpenAI-compatible router
  (`ollama`, `vllm`, `opencode-go`), a pilot Ollama vision seam, a GPU queue and a league-memory local hook.

### 5.3 Costs, data-efficiency and caveats from the web

- **Rent vs local:** RTX 4090 24 GB median **$0.44/hr** on-demand, cheapest in-stock **$0.19/hr**, spot from **$0.16/hr**
  (GetDeploying, updated 2026-12-16; 21 providers, 172 price points); RunPod Community **$0.34/hr**, Secure **$0.89/hr**.
  The same page notes 1× RTX 4090 (24 GB) runs ~28B at 4-bit or ~6B at 16-bit (est. at 32K context) — enough for a Qwen3.8-27B
  QLoRA or Qwen3.5-9B/4B experiments. A few hours' rent is single-digit dollars; 24 GB is the safe fallback when the 16 GB
  card is tight or busy with Madden.
- **Data efficiency:** ZonUI-3B's v3 abstract stresses data **diversity/curated sampling** over volume (24K curated examples
  beat far larger random sets per its ablation/report summary); GoClick refined 3.8M of 10.8M samples. For Mu's 9k pilot frames,
  **curate stratified gold + train splits**; don't assume 9k uncurated frames all help.
- **Recipe/model mismatch matters:** a May 2026 PiSAR benchmark (screen-conditioned action prediction, ~13.8k traces) reports
  Qwen3-VL-8B LoRA 0.783 vs Gemma-4-26B-A4B-IT 0.441 with the same recipe — the authors attribute the gap to recipe-model
  mismatch (secondary summary of arXiv 2602.14276). Pick a base whose tuning recipe is well supported; compare 2–3 bases on a
  small pilot before committing to a full run.
- **Small models hallucinate:** Artificial Analysis (2026-03-05) reports high hallucination rates for Qwen3.5-4B and 9B on
  AA-Omniscience and high output-token usage; Qwen3.5 models think by default. Use short, structured outputs and direct-answer
  training/parameters where facts matter; never rely on a 4B for open-ended claims without a gate.
- **Conflicting/undated sources:** the web has third-party pages naming Qwen3.6/3.8/4B variants, "Qwen 4", and unverified
  speed tables; many guides are undated or vendor blogs. Where this report cites a vendor/aggregator number, it is labelled;
  verify exact checkpoint names, licenses, and current repo docs before downloading/spending. No public source found that
  directly benchmarks ~1,000 labelled screenshots on both Qwen and Gemma for a Madden-like UI — that measurement would be Mu's
  own Phase 1.
- **Licenses/provenance to check before training/shipping:** Qwen3.5/Qwen3.8/Gemma 4/gpt-oss are Apache 2.0 (per cards/blogs;
  verify each checkpoint); Nemotron open model license; LFM Open License v1.0 (revenue terms); DeepSeek-OCR/ PaddleOCR code &
  weights licenses (check repo); Kokoro-82M Apache 2.0 (verify); ModernBERT/EmbeddingGemma terms; **training on outputs of
  paid cloud models** (OpenCode Go / historical Gemini-era outputs; Gemini API retired 2026-12-16) may be restricted by provider terms and by Mu's own D3/privacy decisions.

---

## 6. Draft learning pilot plan (proposal for JR — not approved, not started)

This is intentionally an **in-document plan**, because M-5105 is research-only and no plan doc was claimed. If JR approves
any part, the normal `/propose` → `/execute-plan` route applies (or a new HANDOFF), with offline-only steps first and no PC
time required for Phase 0/1 if training runs locally/rented with JR's word; nothing here edits code or the DB now.

### 6.1 Recommended first project: pilot state-reader LoRA (Phase 0–2)

**Goal.** Measure whether a locally fine-tuned small VLM beats the untrained VLM baseline and adds value beside the catalog on
heterogeneous/hard pilot frames — without ever authorising a key.

- **Phase 0 — data & gold eval (offline, no GPU, ~1–2 days of agent/CPU work; JR 1–2 h spot-check):**
  1. Export a manifest from `data/pilot_runs` (`NNNN_<screen>.png` + `.json`), keeping run and screen names; count by run; exclude
     or label UNKNOWN explicitly. **First extend `vision_bench.KIND_BY_SCREEN` beyond its current 34 screens** (it leaves
     `ROSTER_LIST`, `PLAYER_CARD`, `UNKNOWN` etc. unmapped — ~4,475 depth-2 frames) or build a separate label map for the
     fine-tune. Build a **frame/digest dedupe** so near-duplicate frames don't cross splits. Split **by run** (e.g. ~80/10/10)
     with stratification by screen; hold out entire screen(s) as a "new screen" test if possible.
  2. Select **300–500 frames** for human-audited gold evaluation, stratified across screens + UNKNOWN/hard cases + the 202 bench
     + the 10 presentation frames; annotate true screen/kind, options, selected (or "no highlight"), plus an "advisory okay?" flag.
     Keep the existing 202 label manifest untouched as a comparison set.
  3. Define metrics: kind accuracy, screen top-1, UNKNOWN precision/recall on gold, options recall, selected exact, JSON valid
     rate, p50/p95 latency, VRAM; a **safety metric: 0 key-authorisation uses in replay harness** (model is not in the press path).
     Measure candidate targets against the existing baselines: pixel header reader **0 confident-wrong / 3,984**, catalog CPU
     look ~0.2 s + 0.5 ms classify, zero-shot VLM kind 0.490 / selected 0.169.
  4. Prepare JSONL conversations with a compact instruction + strict short JSON output (and a direct-answer variant without
     long reasoning), plus a text-only ablation if using a screenshot classifier baseline.
  5. Output: scripts/JSONL in an experiments directory (git-ignored or `data/experiments` per repo conventions), a short method
     note, and a baseline report of current catalog vs gold (how many gold frames the catalog gets right / UNKNOWN rate).
- **Phase 1 — fine-tune and evaluate (local 16 GB 5070 Ti, or rent a 24 GB card if needed; no PC/Madden):**
  1. Base: `Qwen/Qwen3.5-4B` (bf16 LoRA, ~10 GB per Unsloth; optionally 2B first as a smoke test). Use Unsloth vision notebook/
     `FastVisionModel`/`UnslothVisionDataCollator`, `r=16`, completion-only loss, short max length, fixed image resize
     (e.g. 1280-wide or 768×432/960×540 — pick from pilot frames; Unsloth recommends 300–1000 px training images); mix some
     general screenshots/instructions to reduce forgetting if outputs degrade outside JSON.
  2. Train 2–3 epochs / until eval plateaus; save adapter. Log VRAM peak, wall time, loss. No claim about speed/quality until
     the gold eval runs.
  3. Evaluate base vs fine-tuned vs catalog on gold + 202 bench; also evaluate a held-out screen/UNKNOWN slice to see if it
     learned to say "unknown/new screen" or just memorised the catalog (train an explicit `unknown`/`other` class on some
     gold UNKNOWN frames if the goal includes triage).
  4. Export GGUF Q4 and time warm inference with Ollama/llama.cpp (disable thinking or constrain output); record p50/p95 and
     VRAM beside Madden running (read-only measurement, with JR's PC permission per PC rules).
  5. Go/no-go gates (proposal): e.g. **≥ 15 points over the untrained VLM on gold kind**, and **catalog parity or better on
     catalog-covered hard frames** with no safety issues; if the catalog wins outright everywhere, report that honestly and keep
     the model as an advisory triage aid only — that is still a successful learning outcome.
- **Phase 2 — optional integration design (research-only; separate HANDOFF):**
  Wire an `ollama:<fine-tune>` backend behind `tools/madden_pilot/vision.py` for the spike/recovery path only; a small
  `advisory` block on UNKNOWN/frozen stops (screen guess + confidence + top options), never consulted by `confirm_on`. Consider
  joint training with a numeric/digit sub-task on crops once gold crops exist. Evaluate on new pilot runs over time.

**Budget estimate:** local $0 + electricity; optional 4–10 GPU-hours rented at ~$0.19–0.44/hr ≈ **$1–5**; JR time 1–2 h to
audit gold labels + listen/read results.

### 6.2 Second project (low-risk): local embedding swap for league memory (Phase 0–1, small)

- Measure current `search_league_memory` queries on a held-out query set (or a synthetic set built from existing articles/records),
  recall@k/MRR of the legacy Gemini embeddings vs the current local base (default `qwen3-embedding:0.6b`,
  `newsroom/local_embeddings.py`).
- Prototype EmbeddingGemma-300M / Qwen3-Embedding-0.6B via the existing local embedder hook on CPU/GPU, re-embed a scratch/read-only
  copy of the corpus, compare; only then consider fine-tuning on mined (query, relevant snippet) pairs with Unsloth/SentenceTransformers
  (300M, 3–6 GB; minutes). No model download or live re-index yet (Q2): do this after the PC switch/backup.
- Gate: local base matches or beats the legacy Gemini baseline on the eval at $0/offline; fine-tune only if base falls short; keep
  cutoff logic and the re-index procedure documented in `PROJECT_SPEC.md` §3.3o (no paid Gemini fallback).

### 6.3 Third project (bounded text): fact-gate triage classifier

- Audit stored `fact_gate` payloads/counts in the DB (read-only), build a 200–400 claim gold set with the triage rubric
  (SUPPORTED/CONTRADICTED/UNSUPPORTED + false-positive classes: per-game, true-not-in-evidence, team swap, fabricated person).
- Fine-tune Qwen3.5-0.8B/2B on structured `(claim, evidence snippet, deterministic guards)` → verdict; measure **false negative
  rate on CONTRADICTED** first (gate stays authoritative; use only as triage/prefilter/second opinion). Any integration later
  must keep the existing gate, rubric, guards, retry, and fail-open-on-outage semantics.

### 6.4 Optional fourth project: short-form voice LoRA (only after 6.1–6.3 or if JR prioritises)

- Pick one site (e.g. Agent Wire tweets or GM rationales). Build a curated SFT set of accepted examples (accepted by JR/gates,
  factual, style-gated) plus preference pairs (accepted vs rejected/failed drafts/gate rewrites). Fine-tune Qwen3.5-4B bf16 LoRA
  (10 GB) or Gemma 4 E4B; evaluate with `social_quality_report` gates + blind JR read vs GLM-5.3-Flash; keep validators
  authoritative. Do not use raw archive or released press transcripts without JR's data decision.

### 6.5 Optional fifth: Kokoro accent PoC — already drafted

`docs/not_started/REGIONAL_ACCENT_POC_PLAN.md` is paused awaiting JR (local $0 vs paid ElevenLabs; corpus download/ffmpeg/
faster-whisper install and `saban_sec` spike gates). It is the cheapest existing training plan; resume only on JR's word.

---

## 7. Risks, rules and open questions for JR

1. **Safety:** pilot models are advisory only — no trained model authorises a key press, Space confirm, save write, trade/deal,
   contract, or fact-gate verdict without the deterministic guard. This is the project's strongest existing invariant; keep it.
2. **Gold labels vs silver:** the pilot archive is catalog-labelled and the newsroom archive is old-model output. Any "fine-tune
   on what we have" plan needs a small independent gold eval; otherwise you measure agreement with your own past rules/models.
   Proposed first gold budget: 300–500 pilot frames, 200–400 fact-gate claims, maybe 100 curated tweets/press lines.
3. **Terms/privacy:** press transcripts are reference/test only — the corpus rule is that no transcript is redistributed,
   committed, or **fed to a model** (D8); no training use without a fresh decision/terms review (ASAP Sports copyright).
   Cloud-model outputs (Go/Gemini/DeepSeek) may have training/provenance terms; check licenses of each base model and corpus
   before a real run; keep personal data/real-person likeness rules (no cloning; aggregate voices). The 2036 archive is
   discarded fictional league data and not automatically human-approved training text (`V3_STUDIO_PLAN` §5).
4. **GPU contention:** training must not run while Madden is live on the shared 16 GB GPU; use the GPU queue or idle time;
   rents only if a 16 GB run is too tight (4B is 10 GB bf16 LoRA per Unsloth; QLoRA on Qwen3.5 discouraged).
5. **Maintenance drift:** game patches change screens; catalog rules/prompts/tool schemas change. Fine-tunes are adapters, not
   facts; keep eval sets and re-run when the pipeline changes; prefer a model that says "unknown" over one that guesses.
6. **No silver bullet on the article bill:** local training is for bounded, high-volume, structured tasks (vision reading,
   claim triage, embeddings, short voices); the 25–184k-token article tool loops remain cloud (or a future hosted open model).
7. **Open questions for JR:** (a) approve the pilot gold-set + vision LoRA experiment (Phase 0/1)? (b) approve a 24 GB rental
   budget (a few dollars) or keep strictly local? (c) which second project — local embeddings, fact-gate triage, or voice?
   (d) any objection to using cloud-generated text as filtered SFT data (terms/provenance)? (e) resume the paused Kokoro accent
   PoC now or later? (f) whether an agent may create git-ignored experiment manifests/datasets under `data/` in a follow-up
   builder session.

---

## 8. Sources

### 8.1 Local Project Mu docs and code (main `8e0538aa`)

- `PROJECT_SPEC.md` §2.5–2.18, §7 (model standard, tool loop, fact gate, social desk, press room, voice cast), §3.3f/g/p, §7.14–7.16;
  §1.1 Repository Layout.
- `docs/reference/PC_HARDWARE.md`; `LOCAL_VISION_HOST.md`; `LOCAL_VISION_LATENCY.md`; `MADDEN_PILOT.md`; `PRESS_CONFERENCE_CORPUS.md`;
  `P8_02_SOCIAL_MEASURE.md`; `MODEL_ROUTING_EVALUATION.md`; `GLM_UNIFICATION_MEASUREMENTS.md`; `GEMINI_4_HYDROGEN_EVALUATION.md`;
  `FACT_GATE_FLAG_TRIAGE_2026-11-13.md`; `A4_OFFSEASON_GENERATION.md`; `PROGRESSION_FIT_2026-11-12.md`; `DRAFT_CLASS_2027_FIT.md`;
  `VOICE_AGENTS_FEASIBILITY.md`; `VOICE_EXPERIMENT_KOKORO_2026-11-13.md`; `VOICE_EXPERIMENT_KOKORO_DEEPENING_2026-11-13.md`;
  `VOICE_LIBRARY_AUDIT_2026-11-19.md`; `ART_AND_AUDIO_FEASIBILITY.md`; `OPEN_DECISIONS.md`; `REPO_HYGIENE_AUDIT.md`.
- Plan/research docs: `docs/OPEN_MODEL_RESEARCH.md` (2026-10-28); `docs/done/V3_STUDIO_PLAN.md` §5–6, §10; `docs/done/team_management/03_GM_AGENTS_PLAN.md`,
  `04_SCOUTING_AND_DRAFT_PLAN.md`; `docs/not_started/REGIONAL_ACCENT_POC_PLAN.md`; `docs/done/AGENT_WIRE_VOICE_PLAN.md`;
  `docs/done/PC_MIGRATION_PLAN.md` §5/§9; `NOTES.md`.
- Code read: `tools/madden_pilot/{catalog.json,screens.py,navigate.py,vision.py,vision_bench.py,cpu_ocr.py,win_agent.py,step_advance.py,header_band.py}`;
  `newsroom/{fact_gate.py,social_writer.py,social_desk.py,social_publish.py,press_agents.py,press_facts.py,press_room.py,league_memory.py,tool_loop/*,swarm_dispatcher.py,model_default.py,personas.py}`;
  `engines/{gm_llm.py,llm_provider.py,gm_trade_engine.py,gm_negotiation.py,free_agency_engine.py,trade_value.py,gm_direction.py,transactions_engine.py,scouting_engine.py,scouting_value.py,mock_draft_engine.py,draft_room.py,progression.py,dev_quality.py,retirement_policy.py,agent_loops/,spoken.py}`;
  `pipeline/{ocr_extractor.py,extract_*_ocr.py,template_classifier.py,attribute_reader.py,commentary_names.py,gpu_queue/,save_reader/}`;
  `tools/voice_cast/`, `tools/social_quality_report.py`, `tools/social_model_compare.py`, `tools/llm_compare.py`, `tools/article_model_compare.py`, `tools/article_factcheck.py`, `tools/madden_failures.py`.
- On-disk counts (2026-12-16): `data/pilot_runs` 228 run dirs / 25,684 files / 14.5 GB / 9,183 steps PNG + 9,183 JSON / 9,222 PNG
  (+ 6,900 recorded JPG bursts, 133 fixture PNGs); ~53 named classes; UNKNOWN 1,944 of 9,182 named; `catalog.json` 65 screens +
  14 unknowns; `bench_labels_sample.json` 202 (24 screens, kinds hub 67/dialog 64/menu 61/loading 10, 71 selected),
  `bench_labels_small.json` 88; `backup_latest.sql` snapshot (2026-10-29): `news_feed` 2,880 rows = 413 ARTICLE (763,525 words)
  + 2,467 TWEET (104,471 words), `agent_memories` 218, `agent_memory_entries` 3,362, `llm_usage` 14,846; `docs/sample_articles`
  19 files/160,880 words, `docs/writers` 6/19,944 words; `press_corpus` 175 `.txt` (1,965 files, 25 MB, ~258k words);
  `commentary_m27.json` 7,865 entries, `commentary_save_m27.json` 1,811; `audit_reports` 284 `report.md` / 6,493 files / 2.1 GB;
  `commit_audits` 1,362 md; `tests` 548 `test_*.py`; `voice_cast` 227 files / 47.8 MB; `facescan` 1,242 files / 1.1 GB;
  `headshots` 1,064 files / 771 MB; `data/tuning` 39,236 files / 30 GB; `data/history` 149 files / 86 MB.

### 8.2 Web sources (all accessed 2026-12-16; publication dates as shown/found)

1. Google DeepMind, **"Gemma 4: Byte for byte, the most capable open models"**, 2026-04-02 —
   https://blog.google/innovation-and-ai/technology/developers-tools/gemma-4/ (E2B/E4B/26B-A4B/31B, Apache 2.0, vision/audio, tools, OCR).
2. Qwen, **Qwen3.5-9B model card** (Hugging Face) — https://huggingface.co/Qwen/Qwen3.5-9B (unified vision-language, 262K ctx,
   vendor benchmarks incl. MMMU-Pro 70.1, OCRBench 89.2, ScreenSpot Pro 65.2, OSWorld-Verified 41.8; cites Feb 2026 Qwen blog
   https://qwen.ai/blog?id=qwen3.5).
3. RIT Shanghai, **"Qwen 3.5 Small Models: 9B Parameters That Beat 120B"** (secondary; says small 0.8B/2B/4B/9B completed
   2026-03-02, Apache 2.0) — https://rits.shanghai.nyu.edu/ai/qwen-3-5-small-models-9b-parameters-that-beat-120b/; and
   Artificial Analysis, **Qwen3.5 small models**, 2026-03-05 — https://artificialanalysis.ai/articles/qwen3-5-small-models
   (intelligence scores, high hallucination note, 4-bit memory estimates).
4. Unsloth, **Qwen3.5 Fine-tuning Guide** — https://unsloth.ai/docs/models/qwen3.5/fine-tune.md (VRAM table, no-QLoRA advice,
   Colab/vision/GRPO notebooks, export); **Vision Fine-tuning** — https://unsloth.ai/docs/basics/vision-fine-tuning.md;
   **Introducing Unsloth (Studio)** — https://unsloth.ai/docs/new/studio.md (beta local UI, 500+ models, 2× / 70 % VRAM claims,
   export/API/offline; core Apache 2.0, UI AGPL-3.0); **Qwen3.8 Fine-tuning Guide** —
   https://unsloth.ai/docs/models/qwen3.8/train.md (27B dense unified VLM, QLoRA 24 GB / LoRA > 36 GB, Kaggle 30 h 2×T4);
   **Embedding finetuning** — https://unsloth.ai/docs/basics/embedding-finetuning.md (EmbeddingGemma-300M QLoRA 3 GB / LoRA 6 GB);
   **Memory-efficient RL** — https://unsloth.ai/docs/get-started/reinforcement-learning-rl-guide/memory-efficient-rl.md.
5. DataCamp, A. A. Awan, **"Gradient Checkpointing: Efficient Fine-Tuning with Unsloth"**, published 2026-08-14 —
   https://www.datacamp.com/tutorial/gradient-checkpointing (Qwen3.5 4B Vision QLoRA on RTX 3090, ~14 GB max / ~9 GB avg,
   300 samples/30 steps, template/setup lessons, later Amoxicillin/Amlodipine OCR error); **"Fine-Tuning Qwen3.5 Small with QLoRA
   for News Classification"** — https://www.datacamp.com/tutorial/fine-tuning-qwen3-5-small (2026; base accuracy 0.52/F1 0.459
   shown in search snippet; fine-tuned numbers unverified).
6. RIT Shanghai (secondary), **"Unsloth Studio: Open-Source No-Code UI for Local LLM Training and Inference"** (launch date
   2026-03-17) — https://rits.shanghai.nyu.edu/ai/unsloth-studio-open-source-no-code-ui-for-local-llm-training-and-inference/.
7. NVIDIA / V. Raman et al., **"Nemotron 3 Nano 4B: A Compact Hybrid Model for Efficient Local AI"**, HF blog 2026-03-17 —
   https://huggingface.co/blog/nvidia/nemotron-3-nano-4b (4B hybrid Mamba-Transformer, edge/personas/tool use, BF16/FP8/Q4_K_M).
8. DeepSeek, **"DeepSeek-OCR 2: Visual Causal Flow"**, arXiv 2601.20552, submitted 2026-01-28 —
   https://arxiv.org/abs/2601.20552 (DeepEncoder V2, weights public; 3B/OmmiDoc numbers from secondary sources).
9. PaddleOCR team, **"PaddleOCR-VL-1.5: Towards a Multi-Task 0.9B VLM for Robust In-the-Wild Document Parsing"**, arXiv 2601.21957,
   v1 2026-01-29, v2 2026-04-03 — https://arxiv.org/abs/2601.21957 (0.9B, 94.5 % OmniDocBench v1.5, Real5-OmniDocBench).
10. H. Li et al., **"GoClick: Lightweight Element Grounding Model for Autonomous GUI Interaction"**, arXiv 2604.23941, 2026-04-27 —
    https://arxiv.org/abs/2604.23941 (230M encoder-decoder, 3.8M core set from 10.8M, on-device GUI grounding).
11. Z. Hsieh et al., **"ZonUI-3B: A Lightweight Vision-Language Model for Cross-Resolution GUI Grounding"**, arXiv 2506.23491,
    v1 2025-06-30, v3 2025-07-18; WACV 2026 poster —
    https://arxiv.org/abs/2506.23491 (3B, fully trained on one RTX 4090, 24K cross-platform dataset, 84.9 % ScreenSpot / 86.4 % v2).
12. GetDeploying, **"Nvidia RTX 4090"** cloud pricing, page updated 2026-12-16 —
    https://getdeploying.com/reference/cloud-gpu/nvidia-rtx4090 (median $0.44/GPU-hr on-demand, cheapest in-stock $0.19/hr
    Packet.ai, spot from $0.16/hr, 21 providers/172 points; RunPod Comm. $0.34/hr, Secure $0.89/hr; 24 GB fit estimates).
13. J. Liu et al., **"Capturing Classic Authorial Style in Long-Form Story Generation with GRPO Fine-Tuning"**, arXiv 2512.05747;
    CoNLL 2026 — https://arxiv.org/abs/2512.05747 (8B GRPO style reward; higher style scores; narrative completeness remains an issue).
14. PerSyn / **"Find Your Optimal Teacher: Personalized Data Synthesis via Router-Guided Multi-Teacher Distillation"**, arXiv
    2510.10925 (ACL 2026) — https://arxiv.org/html/2510.10925v1; **"Understanding Knowledge Distillation in Post-Training: When It
    Helps and When It Fails"**, arXiv 2606.22942 (2026) — https://arxiv.org/pdf/2606.22942 (synthetic-data noise cautions).
15. PiSAR benchmark (secondary summary via search), arXiv 2602.14276 (May 2026) —
    https://arxiv.org/html/2602.14276 (Qwen3-VL-8B LoRA 0.783 vs Gemma-4-26B-A4B-IT 0.441 on ~13.8k traces; recipe-model mismatch).
16. Baseten blog, **"Fine-tuning Qwen3-TTS for high quality voice cloning"** — accessed 2026-12-16,
    https://www.baseten.co/blog/fine-tuning-qwen3-tts-for-high-quality-voice-cloning/ (Qwen3-TTS Jan 2026; ~1.5 h LJ Speech
    fine-tune not materially better than zero-shot on similarity/MOS-style quality — vendor blog, verify); BetterStack guide
    **"VoxCPM2 local TTS"** — https://betterstack.com/community/guides/ai/voxcpm2-local-tts/ (VoxCPM2 2B Apache 2.0, Qwen3-TTS,
    Ming-3.0-tts etc., dated/conflicting aggregator); Open ASR Leaderboard arXiv 2510.06961 —
    https://arxiv.org/html/2510.06961v1 (ASR landscape); NVIDIA Parakeet TDT 0.6B v2 card —
    https://build.nvidia.com/nvidia/parakeet-tdt-0_6b-v2/modelcard.
17. Hugging Face blog, **"Welcome EmbeddingGemma, Google's new efficient embedding model"** —
    https://huggingface.co/blog/embeddinggemma (308M, 2K context, >100 languages, <200 MB RAM, Matryoshka); Fireworks blog,
    **"Fine-tune your own embedding model"** — https://fireworks.ai/blog/fine-tune-embedding-model (vendor case study; Qwen3-Embedding-8B
    +39 % nDCG@100 legal retrieval).
18. Axolotl docs/README — https://docs.axolotl.ai/ and
    https://raw.githubusercontent.com/axolotl-ai-cloud/axolotl/main/README.md (VLM LoRA list, MoE expert LoRA); MarkTechPost,
    **"Unsloth vs Axolotl vs TRL vs LLaMA-Factory: A Fine-Tuning Framework Comparison on Speed, VRAM, and Multi-GPU"**, 2026-07-22 —
    https://www.marktechpost.com/2026/07/22/unsloth-vs-axolotl-vs-trl-vs-llama-factory-a-fine-tuning-framework-comparison-on-speed-vram-and-multi-gpu/
    (secondary; versions/claims unverified).
19. Community notes (secondary, unverified): Unsloth Qwen3.5-9B GGUF / RTX 5070 Ti speed estimates and Ollama v0.30.x llama.cpp
    engine discussions surfaced in search results (e.g. huggingface.co/unsloth/Qwen3.5-9B-GGUF discussions; dev.to community
    posts) — treat all throughput estimates as unmeasured until tested on the PC.
