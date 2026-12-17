# Project Mu: More Agentic Madden Pilot Plan

**Status:** proposal, awaiting JR's approval (2026-12-16). **Gemini note (2026-12-16):** the paid Gemini Developer API is
retired (`OPEN_DECISIONS` D49); cloud VLM options in this plan are OpenCode Go (`deepseek:deepseek-flash`, the Go route)
or explicit local Ollama only — no `gemini:` provider and no paid Gemini arm.
**Builds on:** HANDOFF M-5103 (JR, 2026-12-16: "refactor Madden pilot to be more agentic so it is faster and misses fewer pitfalls"), [`PILOT_AGENTIC_RESEARCH.md`](../reference/PILOT_AGENTIC_RESEARCH.md), existing pilot docs [`MADDEN_PILOT.md`](../reference/MADDEN_PILOT.md), [`MADDEN_FAILURES.md`](../reference/MADDEN_FAILURES.md), [`MADDEN_SPIKE_AGENT.md`](../reference/MADDEN_SPIKE_AGENT.md), [`LOCAL_VISION_HOST.md`](../reference/LOCAL_VISION_HOST.md), [`LOCAL_VISION_LATENCY.md`](../reference/LOCAL_VISION_LATENCY.md).

**Goal:** make the Madden pilot faster and less brittle without losing its safety: keep the deterministic OCR/catalog/pixel kernel as the fast path and safety authority, and add an evidence-scored observation layer, explicit expected-next state, registered recovery policies, and a model supervisor (local small VLM first, optional cheap cloud) that is called only on uncertainty, mismatch, planning, or novel screens. Every key and click still goes through the existing guards.

**Delivers:**
- `tools/madden_pilot/trace.py` — structured per-run trace (`run_dir/trace.jsonl`) with looks, decisions, actions, expected vs observed outcomes, recoveries, model calls/tokens/latency/cost.
- `tools/madden_pilot/observe.py` + extensions to `screens.py` / `header_band.py` — scored observation (`Observation`, `Candidate`, `HeaderRead`), bounded settle-on-region, partial-occlusion audit.
- `tools/madden_pilot/vlm_schema.py` + `vision.py` extensions — typed frame-query/proposal schema, local/cloud adapter, crop/zoom, budget, benchmark hook.
- `tools/madden_pilot/recovery.py` — bounded recovery policy registry (+ `occlusion.py` pure overlap helpers).
- `tools/madden_pilot/agent.py` — typed `ToolGateway` and `Supervisor` loop over the public `Pilot` API (no direct driver access from the model).
- Flags: `MU_PILOT_AGENT=off|shadow|fallback` (default `off` until the gate), `MU_PILOT_VLM`, `MU_PILOT_VLM_TIMEOUT_S`, `MU_PILOT_VLM_BUDGET_USD`, `MU_PILOT_VLM_CLOUD` (default off).
- Tests for every layer, offline fake-driver supervisor scenarios, VLM bench labels/metrics, corpus replay gates.

**JR's answers (2026-12-16):** not yet asked — see §8. The plan below is written so Waves 1–2 (pure modules, no live behavior change) can proceed before any answer; Wave 3+ depends on Q1–Q3.

---

## 0. Survey (code facts that set the scope)

| # | Fact (file:line) | Consequence |
|---|---|---|
| S1 | `Pilot.look` (`navigate.py:815-934`) does hash-first cheap look (`954-967`), one full capture+OCR+PNG+hash (`969-991`), first-match catalog classification (`337-345`), cover probe only on UNKNOWN/changed frame (`882-886`), saves `steps/NNNN_<screen>.png`, runs UNKNOWN rules (`1017-1136`). | Fast path is good (~0.4 s); all exceptions are coarse (UNKNOWN, fixed waits, stop). The observation returned has no confidence, expectation or partial-occlusion state. |
| S2 | Catalog match is boolean exact words with `also`/`aliases`/`none`/`line_is` (`screens.py:322-345`; `catalog.json` doc lines 1-28); `nearest_screens` is diagnostic only (`348-395`); known-unknown signatures only name a frame (`398-419`). | Every OCR/visual variant is a new rule; no model/supervisor input; no automatic catalog proposal. |
| S3 | Header reading is a long exact cascade: `jobs.read_header` (`jobs.py:679-864`), `header_band._anchor_words`/`read_band_header`/glued/carried (`header_band.py:672-1282`), pixel proofs (`drawn_year` `1041-1063`, `reread_week_digits_measured` `1108-1128`, `header_ink`/`header_dim` `990-1038`), `_verify_loaded` safety stop (`jobs.py:6357-6489`), `_settle_hub_look` (`7135-7167`). | Identity safety is strong but heavily special-cased; recent commits (Dec 10–15: ~25 pilot fixes) are this treadmill. Keep proof for load/advance/quit; stop making every mid-transition frame a stop. |
| S4 | Guard surface: `confirm_on` (`navigate.py:1760-1938`), `press` (`1274-1323`), `border_highlight` (`screens.py:683-846`), rail walk/deny-list (`navigate.py:147-296, 1465-1586`), save policy/sha/watcher (`jobs.py:1177-1203, 1217-1551, 513-521`), window/foreground/click scope (`win_agent.py:325-558, 941-987, 390-407`), abort/test refusal (`win_agent.py:626-648`, `win.py:90-93,165-183`), `StepGuard` (`step_advance.py:559-715`). | The agentic layer must call tools over these; model gets labels/policies only, never raw keys/coords/clicks; existing tests must stay green unchanged. |
| S5 | Window waits: `_wait_window` (`jobs.py:2998-3092`) with manager progress/grace/stall (`3095-3171`), splash clear/kill (`2631-2845`), offline splash opt-in click (`2847-2995`), `wait_menu` (`2306-2392`) with `_frame_sample`/`_load_stall_stop` (`2394-2438`), `_await_load_start` (`7103-7132`). Fixed constants at `jobs.py:147-189, 422-423`. | Stalls are a state-observation gap: waits sample text or files, not a unified window/process/dialog/pack state; handbacks often don't name the blocker. |
| S6 | Cover probe: `covering_window`/`rect_covered` (`navigate.py:298-400`) only ≥ `COVER_MIN_FRACTION=0.5`; styles skip `WS_DISABLED`/`WS_EX_TRANSPARENT` (`342-350`); `_covered` (`754-813`) names full cover. | Partial covers (e.g. M-4901 `MmcHarness` console cutting the mode rail) stay UNKNOWN and the stop does not name the window; today's refusal is safe but unhelpful. |
| S7 | Focus: Madden minimizes on focus loss; `ensure_foreground` (`win_agent.py:527-558`) retries up to 20 s; `cmd_key` has a 40 s deadline (`941-987`); `window_retries` invalidates Pilot state (`navigate.py:1310-1315`). | Focus theft slows every look/key and is invisible (no owner/attempt telemetry); stray external keys were suspected in M-4891; `keys.jsonl` logging landed (`navigate.py:1251-1272`, commit `b53bb75b`). |
| S8 | Vision path today: `vision.py` sends one prompt to `ollama:` or `deepseek:` (`53-69, 103-129, 164-179, 344-362`), default `ollama:qwen3.5:4b`; `vision_bench.py` measured 202 frames; old 7B had 49% kind / 17% highlight accuracy (`LOCAL_VISION_LATENCY.md`); Mac host is resident Ollama over Tailnet (`LOCAL_VISION_HOST.md`); PC warm 7B used 86% of 16.3 GB VRAM with Madden running. | A structured, budgeted adapter is needed; do not put a 7B+ on the PC while Madden runs; never let vision authorise a key. |
| S9 | Measured look timing (1,836 saved steps, extracted 2026-12-16): capture median 70.8 ms, OCR (CPU RapidOCR) 124.0 ms, PNG save 184.7 ms, classify 0.2 ms. `data/pilot_runs` has 228 dirs / 14 GB; `madden_failures --since 2026-12-01` shows 14 failures in 8 signatures across 37 dirs, one unclassified. | Fast path budget is known; PNG save is the largest optimisable component; the corpus is the offline evaluation set. |
| S10 | `step_advance.py` has a session state/guard and `_next_commands` (`941-1030`) with a per-screen suggestion table; `StepRunner` (`2199`). | The stepped engine can adopt the same `Observation`/`RecoveryPolicy` later; don't fork a second architecture. |

---

## 1. Scope

**In:**
- New pure modules (`trace.py`, `observe.py`, `occlusion.py`, `vlm_schema.py`, `recovery.py`, `agent.py`) with unit tests and offline replay.
- Scored screen/header observation and bounded settle/occlusion diagnostics in the existing perception modules, preserving all existing public functions and catalog semantics.
- Window/focus telemetry and driver look/key results extended (additive fields only) for the trace/supervisor.
- VLM adapter (local Ollama or vLLM/OpenAI-compatible, OpenCode Go `deepseek:` as the opt-in cloud/Go route), crop/zoom, JSON schema validation, budgets, and a bench on pilot frames.
- `MU_PILOT_AGENT=shadow|fallback` integration into `Pilot.look` / jobs waits with budget + handback; default `off`.
- Launch/load wait diagnostics: structured blocker naming (window/dialog/process) and bounded recovery policies.
- Docs: `MADDEN_PILOT.md` §5.x agentic section, `MADDEN_FAILURES.md` new classes/rows, `PROJECT_SPEC.md` §1 / repository layout; no behavior change on `MU_PILOT_AGENT=off`.

**Out (non-goals):**
- No raw click/type coordinate tools, no general shell/API access for the model to the Madden PC; the only click remains the existing PC-2 EA offline splash opt-in policy.
- No change to save classes (`CAREER-TUNE-*`, managed `CAREER-MU*` rules, `CAREER-MUBASE` refusal), watcher refusal, clone sha guard, `EXIT_MADDEN`/quit guards, `never_select`/forbidden screens/words, or test refusal.
- No automatic catalog writes from model output (proposals are reviewed via the existing spike/catalog flow).
- No VLM in the in-game `watch-game`/`/steer` play-by-play loop; no model call inside the 1 Hz menu hop for known screens.
- No fine-tuning in this plan (separate `TRAINED_MODEL_OPPORTUNITIES` research; revisit only if generic 4B fails the accuracy gate; Q5).
- No live PC runs in the build waves (all unit/offline/replay first; live shadow/fallback is a JR-gated rollout, Q3/Q4).

---

## 2. Design

Interfaces below are exact contracts for the units; the rationale and measurements are in [`PILOT_AGENTIC_RESEARCH.md`](../reference/PILOT_AGENTIC_RESEARCH.md) §5.

### 2.1 Trace schema (`tools/madden_pilot/trace.py`, new)

```python
TRACE_VERSION = 1
class TraceWriter:
    def __init__(self, run_dir: Path): ...
    def event(self, kind: str, **data) -> dict: ...
    # appends one JSON object per line to <run_dir>/trace.jsonl:
    # {"v":1, "t":<unix>, "mono":<float>, "step":<int|None>, "kind":<kind>, "data":{...}}
    # kinds: "run_start","look","classify","decision","action","observation",
    #        "expectation","guard","recovery","model_call","handback","finish"
```
Rules: trace writes never raise (on OSError, record once and continue); every event is JSON-serialisable; no secrets; model calls record `provider`, `model`, `prompt_id`, `seconds`, `input_tokens`, `output_tokens`, `cost_usd` (nullable), `frame_id`, `crop`; every action records the decision source (`deterministic|vlm|supervisor|recovery`) and `expected` list. `TraceWriter.event` returns the event dict; `trace_path(run_dir)` helper. Existing `steps/`, `keys.jsonl`, `result.json`, `stop.json`, `handback.json` are unchanged.

### 2.2 Observation types (`tools/madden_pilot/observe.py`, new; uses `screens.py`/`header_band.py`)

```python
@dataclass(frozen=True)
class Candidate:
    screen: str
    score: float                 # 0..1
    matched: tuple[str, ...]
    missing: tuple[str, ...]
    source: str                  # "primary" | "also" | "unknown_signature"
@dataclass(frozen=True)
class HeaderRead:
    year: int | None
    week: int | None
    phase: str | None
    proof: str                   # "proved" | "unproven" | "none"
    ink: int | None
    dim: bool
    source: str                  # "ocr" | "band" | "glued" | "carried" | "none"
@dataclass(frozen=True)
class Observation:
    step: int
    frame_id: str                # e.g. "run_dir:step:digest[:8]"
    png: str | None
    screen: str                  # accepted name or "UNKNOWN"
    candidates: tuple[Candidate, ...]
    known_unknown: str | None
    highlight: str | None
    header: HeaderRead
    cover: dict | None           # existing cover block, plus partial overlaps
    partial_covers: tuple[dict, ...]  # [{"title","exe","pid","rect","overlap_fraction","hits":["ocr","rail"]}]
    expected: tuple[str, ...]    # expected next screens/effects from the last action
    timing_ms: dict
    model: dict | None
```
Functions:
- `screens.match_report(frame, catalog) -> list[Candidate]` (new; existing `classify`/`matches` behavior unchanged and still used for guards).
- `observe.header_report(frame) -> HeaderRead` (wraps `jobs.read_header`-equivalent logic without changing it; `proof="proved"` only when the existing hard rules proved year/week, `unproven` when a WEEK header lacks a digit/year, `none` when no header).
- `observe.build(pilot, frame, screen, ...) -> Observation` (reads pilot state; pure read, no press).
- `observe.candidate_for_unknown(frame, catalog, allowed_screens, min_score)` only returns candidates for display/diagnosis; a candidate with `score < 0.85` or any `none`-word conflict must not authorize a confirm.

`MU_PILOT_AGENT=off` keeps `classify` as the sole screen decision; `shadow` computes `Observation` and logs, never changes a decision; `fallback` may use `Observation` for non-guard navigation/recovery as specified in §2.6.

### 2.3 Occlusion (`tools/madden_pilot/occlusion.py`, new)

```python
@dataclass(frozen=True)
class Overlap:
    title: str; exe: str | None; pid: int | None
    rect: tuple[int,int,int,int]; overlap_px: int; fraction: float
    hits: tuple[str, ...]   # subset of ("ocr","rail","client")
def foreign_overlaps(windows, game_rect, *, regions=None, min_px=400,
                     ignore_styles=True) -> list[Overlap]
def ocr_box_overlaps(windows, words, frame_size, game_rect) -> list[Overlap]
```
Rules: window order topmost-first as supplied by `win_agent.list_windows`; skip Madden's own process and windows with `WS_DISABLED`/`WS_EX_TRANSPARENT` exactly as `navigate.covering_window`; `regions` supports `{"ocr": [boxes], "rail": [x0,y0,x1,y1]}`; results are diagnostics only — `foreign_overlaps`/`ocr_box_overlaps` never authorize a press. Existing `covering_window` remains the full-cover refusal; new code adds partial naming to `Observation.partial_covers` and stop text.

### 2.4 Recovery registry (`tools/madden_pilot/recovery.py`, new)

```python
@dataclass(frozen=True)
class RecoveryPolicy:
    id: str                       # closed set in IDS
    trigger: str                  # documentation key; matching is code, not the string
    effect: str                   # "none" | "wait" | "read" | "key" | "dismiss" | "launch" | "stop"
    max_per_run: int
    max_per_screen: int
    cooldown_s: float
    tool: str                     # gateway tool name only (or "none")
    params: dict

IDS = ("settle_region","wait_expected","known_unknown_wait","refocus",
       "occlusion_audit","modal_interrupt","launch_recover","game_restart",
       "handback_evidence","catalog_propose")
class RecoveryBudget:
    def allowed(self, policy_id: str, screen: str | None, *, now: float) -> tuple[bool, str]: ...
    def spend(self, policy_id: str, screen: str | None, *, now: float) -> None: ...
    def snapshot(self) -> dict: ...
def by_id(policy_id) -> RecoveryPolicy
def applicable(observation: Observation, state: dict) -> list[RecoveryPolicy]
```
Policy budgets default: `settle_region` 4 looks per event / 1 s × N; `wait_expected` 1 per action with the action's deadline; `known_unknown_wait` catalog `max_s`; `refocus` 1 per observation; `occlusion_audit` 2 per event (read-only); `modal_interrupt` existing catalog allow-lists and `BACK_RECOVERY_KEEP=2`; `launch_recover` 1 retry per run; `game_restart` 0 unless explicitly configured (default handback); `handback_evidence` 1 (terminal); `catalog_propose` offline only. `effect="key"`/`"dismiss"` policies must pass the existing guard paths and are only chosen by deterministic skills unless `MU_PILOT_AGENT=fallback` and the policy is in the model-allowed subset `FALLBACK_MODEL_POLICIES = ("settle_region","wait_expected","occlusion_audit","handback_evidence")` (plus `modal_interrupt` only when the model names the catalogued modal and the gateway re-validates).

### 2.5 VLM adapter and schema (`tools/madden_pilot/vlm_schema.py`, new; `vision.py` extensions)

```python
@dataclass(frozen=True)
class FrameQuery:
    task: str                     # "classify_frame" | "propose_recovery" | "explain_mismatch"
    known_screens: tuple[str, ...]
    expected_next: tuple[str, ...]
    ocr_lines: tuple[str, ...]
    context: dict                 # mode, last_action, window, budget_left, screen_candidates
    crops: tuple[dict, ...]       # [{"name":"header","region":[x,y,w,h],"scale":2}]
    max_output_tokens: int = 220
@dataclass(frozen=True)
class FrameProposal:
    screen: str | None            # must be in known_screens or None
    novel: dict | None            # {"summary","kind","hazards":[...]}
    confidence: float             # 0..1
    options: tuple[dict, ...]     # [{"label","box":[x,y,w,h]}]
    selected: str | None
    recovery: str | None          # must be in recovery.IDS
    reason: str
    evidence: tuple[str, ...]
@dataclass(frozen=True)
class VLMResult:
    proposal: FrameProposal | None
    model: str
    seconds: float
    input_tokens: int | None
    output_tokens: int | None
    cost_usd: float | None
    error: str | None
```
- `validate_proposal(raw: str|dict, query: FrameQuery, allowed_recoveries=recovery.IDS) -> FrameProposal`: accepts JSON inside fences, requires a dict, rejects unknown `screen`/`recovery` by mapping to `None`/dropping and records a validation error; never raises to the caller (returns a `FrameProposal` with `confidence=0` and reason on failure).
- `FrameQuery` image assembly: crops resized by `vision.image_bytes` (max width 1280 default; crop scale 2–4× for header/rail); cap total images per call to 2; cap `max_output_tokens`; no thinking mode (`options`/`chat_template_kwargs` per provider, documented in adapter).
- `vision.py`: keep existing `describe()`/`request_text()`/`parse_answer()` behavior and tests. Add `structured_backend()` resolving `MU_PILOT_VLM` (default `ollama:qwen3.5:4b`, overridable), `structured_call(query, png, crop_pngs, timeout)` supporting `ollama:` (existing `_ollama_text`), the OpenCode Go OpenAI-compatible `deepseek:`/`openai:` routes via `requests`/existing client (the Gemini Developer API is retired 2026-12-16 — no `gemini:` provider), and `none`; `vision.VLMAdapter` wrapper in `vlm_schema.py` or `vision.py` with a per-run budget (`MU_PILOT_VLM_BUDGET_USD`, default 0.25; `MU_PILOT_VLM_CLOUD=0` refuses non-local providers with a clear skip reason). Record every call in `TraceWriter` (`model_call`).
- `vision_bench.py`: add `--task screen|recovery` and a labels sample that includes `screen`, `kind`, `selected`, `options`, `novel`/`hazard`, `recovery`; report accuracy, latency p50/p95, VRAM if local, token/cost estimate; write `bench.md`/`vision_choice.json` as today (do not break existing flags).

### 2.6 Supervisor and tool gateway (`tools/madden_pilot/agent.py`, new)

```python
class ToolGateway:
    def __init__(self, pilot, trace, *, recovery_budget=None, vlm=None,
                 budget: dict | None = None, mode="off"): ...
    # methods: observe, wait_change, wait_until, zoom_ocr, vlm_describe,
    #          move, confirm, dismiss, back, goto, launch, click_ea_splash,
    #          read_save, read_windows, record, handback, finish
    # Each returns ToolResult{ok, observation|error, guard, timing_ms, cost}
class Supervisor:
    def __init__(self, gateway: ToolGateway, *, state: dict, trace): ...
    def step(self) -> SupervisorResult   # one decision + (optional) one action
    def run_until(self, predicate, max_steps=50) -> SupervisorResult
```
Rules enforced in `agent.py` (tests must assert each):
- `ToolGateway` is the only caller of `Pilot.press/confirm_on/dismiss/goto` and `jobs` launch/save read; it has no other driver access. `confirm` calls `pilot.confirm_on(screen,label)`; if the screen changed since the observation, it refuses (`stale_observation`).
- `Supervisor.step` first checks deterministic skill/policy precedence (no model call on high-confidence known screen with a valid deterministic next action); calls `vlm_describe` only when `mode in ("shadow","fallback")` and the observation is UNKNOWN/low-confidence/mismatch, budget allows, and `query.task` is allowed; in `shadow` it logs the proposal and never acts on it; in `fallback` it may only apply a `FALLBACK_MODEL_POLICIES` recovery or accept a candidate screen for navigation, never bypass `confirm_on`/guard paths.
- Every `Supervisor.step` emits `decision`, `action`/`expectation` trace events; model proposals are logged verbatim in `model_call` (capped length) and as `observation.model`.
- `Supervisor` state is JSON-serialisable (`state.json` compatible with `step_state.json` extension later); no hidden globals; deterministic given fake gateway/VLM.

### 2.7 Integration flags and behavior (Waves 3–4)

- `MU_PILOT_AGENT` (default `off`; read through `jobs.env`/os.environ):
  - `off`: existing behavior byte-for-byte; only additive `Observation` fields on steps JSON when cheap; no model calls.
  - `shadow`: all `off` behavior; on UNKNOWN/low-confidence/mismatch events, call the adapter (budgeted) and record `model_call` + `handback`/diagnostic suggestion; never use the proposal to press or classify.
  - `fallback`: shadow behavior plus: (1) bounded `settle_region` before a header/UNKNOWN stop (reuse/extend `_settle_hub_look`), (2) `occlusion_audit` names partial coverers in the UNKNOWN stop, (3) on UNKNOWN/no-signature or a low-confidence candidate where a safe read-only wait/settle is not enough, a validated `FrameProposal` may (a) select a known screen candidate for navigation only if `confidence >= 0.9` and the screen's `confirm_ok`/guard paths still run unchanged before any Space, or (b) select a read-only recovery from `FALLBACK_MODEL_POLICIES`, (4) hard safety proofs (`_verify_loaded` year/week, save identity, sha, put/quit policy, forbidden screens) are **never** satisfied by a model proposal; the run still stops if the proof fails.
- Budget: `MU_PILOT_VLM_BUDGET_USD` (default 0.25), `MU_PILOT_VLM_MAX_CALLS` (default 20), timeout `MU_PILOT_VLM_TIMEOUT_S` (default 20 local / 15 cloud); on budget/timeout, behave as `off` and record the skip reason.
- No model call for `GAME_STATE_SCREENS`/in-play frames (`navigate.py:62`), or when a forbidden/cover stop is active.

---

## 3. Risks and unknowns

| # | Risk or unknown | How we find out | If it goes wrong |
|---|---|---|---|
| R1 | New local 4B-class VLM may not beat the old 7B on pilot frames or may be too slow on the Mac | **Spike S1** (below): bench Qwen3.5-4B/9B, Holo2-4B/8B, Qwen3-VL-4B/8B (Q4) on 202-frame set + 50 hard frames, Mac and PC; measure accuracy/p50/p95/VRAM/cost | Keep VLM suggest-only/shadow; stay deterministic + handback; consider fine-tune separately (Q5) |
| R2 | Cloud frames leak save/player names; provider terms/retention not acceptable | JR answer Q1; review OpenCode Go/DeepSeek terms or avoid cloud (no paid Gemini API — retired 2026-12-16) | Default local only (`MU_PILOT_VLM_CLOUD=0`); no cloud path enabled without explicit config |
| R3 | VLM hallucination leads to a wrong classification/recovery/confirm | Offline truth set + shadow agreement + guard tests; fallback candidate only ≥0.9 and guards re-run; never authorizes safety proof/Space | Disable fallback, revert to `off`; tighten thresholds or restrict proposals to diagnostics |
| R4 | Refactor breaks existing guard behavior or tests | All existing pilot tests must pass unchanged; new tests assert model cannot press raw keys/coords or bypass `confirm_on`/save policy; corpus replay diff | Stop integration, revert unit; `MU_PILOT_AGENT=off` keeps old path |
| R5 | GPU contention/stutter if local model runs on PC with Madden | Measured spike (PC: VRAM, latency, game stutter check) with JR's PC approval; default Mac host | Use Mac only; PC burst only if spike passes; never >4B on PC while game runs |
| R6 | PNG-save optimisation breaks evidence or tests | Leave out of Wave 1; measure separately; tests that assert `steps/NNNN_*.png` exist are the gate | Keep current save; only optimise trace/cheap path |
| R7 | Latency/cost creep from model calls | Trace `model_call` tokens/seconds/cost per run; bench reports; budget env defaults | Circuit breaker + budget; disable model tier; `off` mode |
| R8 | Launch/load state machine changes race conditions (EA splash, MMC) | Fake-driver scenario tests for every transition (helper age, dialog, manager exit, window, splash) + existing splash tests; live proof is JR-gated | Keep existing `_wait_window`/`wait_menu` as fallback path behind a flag until proven |
| R9 | Catalog/proposal feedback loop encodes model mistakes | Proposals never auto-write; corpus replay required; human/spike review | Reject proposal; keep manual catalog fix |

**Spike first:** **S1 — Vision bench & host decision (2–3 h, offline except a tiny live latency check; needs JR's PC/Mac permission only for the live part):**
- Owned by a research/bench session (read-only on code except `data/spikes/` labels; no production change).
- Build `labels` from `vision_bench` + 50 hard frames from `data/pilot_runs` (dim header, clipped rail, unknown signature, title variants, partial cover).
- Run candidate local models on the Mac (Tailscale Ollama) and, if JR agrees, on the PC while Madden is not running: Qwen3.5-4B, Qwen3.5-9B, Holo2-4B/8B, Qwen3-VL-4B/8B (Q4/Q8 as fits), non-thinking mode.
- Report: screen identification accuracy vs catalog ground truth, option/hazard/novel accuracy, p50/p95 seconds, VRAM, any thinking-mode/tooling failures.
- Answers R1, R5 and feeds Q2. If no local model meets the gate (screen accuracy on known screens ≥95% in the bench, hazard recall 100% on held-out, p95 ≤3 s Mac), fallback stays shadow-only or is dropped; no dependency on it for Waves 2+.

**Spike S2 — Cloud/Go adapter dry call (optional, 30 min, needs Q1):** one schema-valid call to DeepSeek V4.1 Flash 1214 (`deepseek:deepseek-flash`, the OpenCode Go route) on 20 saved frames; measure latency/token/allowance cost, no live game. This only confirms the adapter and cost model. (No paid Gemini API arm — retired 2026-12-16.)

---

## 4. Tests (synthetic, no live DB, no PC)

Run with `pytest -m "not integration" tests/test_madden_pilot_*.py` (plus the new files below). All existing pilot tests remain the baseline.

- `tests/test_madden_pilot_trace.py` — event ordering/schema, JSONL append, non-fatal write failure, model-call cost/tokens fields, trace path under run dir, redaction/no secrets.
- `tests/test_madden_pilot_vlm_schema.py` — schema validation accepts valid proposals, rejects/neutralises unknown screen/recovery/fields, code-fenced JSON tolerance, max tokens/crops, budget refusal for cloud when `MU_PILOT_VLM_CLOUD=0`, timeout/error → `VLMResult(error=...)` without raising, trace event emitted.
- `tests/test_madden_pilot_observe.py` — `match_report` returns expected scores/candidates on fixtures (`tests/fixtures/pilot_lv/*`), existing `classify` results unchanged for every fixture/corpus sample, `header_report` proof/ink/dim classification on `hub_fade_2028_week_16_0016`/`hub_settled_*`, `glued`/`carried`/`WEK` frames, no-PNG synthetic frames remain compatible.
- `tests/test_madden_pilot_occlusion.py` — full cover vs partial overlap math, topmost-first order, click-through overlay ignored (NVIDIA style), own-window ignored, OCR-box hits name the window and rect, never authorises a press; `rail_clip_0007` fixture yields a named partial occluder (M-4901 case).
- `tests/test_madden_pilot_recovery.py` — closed registry IDs, budgets per run/screen/cooldown, `applicable()` for dim header/UNKNOWN/cover/focus/mismatch, model-allowed subset, exhausted budget returns handback; no policy sends a key unless its `tool` is a guard path.
- `tests/test_madden_pilot_agent.py` — fake driver + fake VLM: deterministic known-screen path makes 0 model calls; UNKNOWN calls VLM once with budget; shadow never acts on proposal; fallback `settle_region`/`occlusion_audit` only; model cannot call `confirm` on a disallowed label / stale observation / raw key; confirm delegates to `Pilot.confirm_on` and is refused if highlight guard fails; trace has decision/action/model events; budget exhaustion behaves as off; forbidden/cover stop never calls model.
- `tests/test_madden_pilot_agent_integration.py` — `MU_PILOT_AGENT=off|shadow|fallback` on recorded frame sequences (dim header, title variant, partial cover, ROSTER rail stop): off unchanged; shadow logs only; fallback settles/named occluder/handback; `_verify_loaded` still stops on unproven header regardless of model; existing `confirm_on`/save-policy/cover tests unchanged.
- `tests/test_madden_pilot_win_telemetry.py` — driver look/key payload additive fields (`foreground_owner`, `focus_attempts`, `focus_ms`) with fake win32; no behavior change when fields absent.
- `tests/test_madden_pilot_vlm_bench.py` — bench labels/metrics math, p50/p95, cost arithmetic, `--task recovery` gate computation; no network.
- `tests/test_madden_pilot_launch_fsm.py` — fake process/window/log scenarios construct the launch state sequence and choose the right recovery/handback text (helper age, dialog, manager exit, splash over game, no window); no real taskkill/launch.

---

## 5. Work breakdown

Shared files (orchestrator only, never owned by a unit): `PROJECT_SPEC.md`, this plan, `CLAUDE.md`. `docs/reference/MADDEN_PILOT.md`, `MADDEN_FAILURES.md`, `MADDEN_SPIKE_AGENT.md` are updated by the orchestrator (or by a docs unit in a later wave after code merges) from unit notes; units may add/update their own new reference notes under `docs/reference/` only if the plan says so.

### U1: Trace schema and writer

- **Owns:** `tools/madden_pilot/trace.py` (new), `tests/test_madden_pilot_trace.py` (new)
- **Reads:** `navigate.py` (`_write_step`, `look`), `jobs.py` (`@job`, result/stop writers), `win_agent.py` (`timing_ms`), `PILOT_AGENTIC_RESEARCH.md` §2.1/§5
- **Depends on:** none
- **Done when:** `TraceWriter` writes versioned JSONL events with the stated kinds, never raises on write failure, has cost/timing helpers and unit tests; nothing imports it yet, no behavior change.
- **Verify:** `pytest -m "not integration" tests/test_madden_pilot_trace.py`

### U2: VLM schema, adapter and bench extension

- **Owns:** `tools/madden_pilot/vlm_schema.py` (new), `tools/madden_pilot/vision.py`, `tools/madden_pilot/vision_bench.py`, `tests/test_madden_pilot_vlm_schema.py` (new), `tests/test_madden_pilot_vlm_bench.py` (new)
- **Reads:** `vision.py`, `vision_bench.py`, `LOCAL_VISION_HOST.md`, `LOCAL_VISION_LATENCY.md`, `MADDEN_SPIKE_AGENT.md`, research §2.5/§6.4–6.5
- **Depends on:** none (uses `TraceWriter` only through an optional callback/duck type to stay parallel; U1's import path is fixed above)
- **Done when:** `validate_proposal` and `FrameQuery`/`FrameProposal`/`VLMResult` exist; `vision.structured_call`/`VLMAdapter` supports `ollama:` and the OpenAI-compatible OpenCode Go `deepseek:`/`openai:` routes behind `MU_PILOT_VLM_CLOUD` (no `gemini:` provider; Gemini Developer API retired 2026-12-16), with timeouts, no-thinking options, crop support, budgets; existing `describe`/`request_text` tests pass unchanged; `vision_bench` has `--task screen|recovery` and reports accuracy/latency/cost; tests use fakes only (no network).
- **Verify:** `pytest -m "not integration" tests/test_madden_pilot_vlm_schema.py tests/test_madden_pilot_vlm_bench.py tests/test_madden_pilot_vision*.py` (existing vision tests included)

### U3: Occlusion helpers and recovery policy registry

- **Owns:** `tools/madden_pilot/occlusion.py` (new), `tools/madden_pilot/recovery.py` (new), `tests/test_madden_pilot_occlusion.py` (new), `tests/test_madden_pilot_recovery.py` (new)
- **Reads:** `navigate.py` (`covering_window`, `rect_covered`, style constants, `rail` region), `jobs.py` constants/recovery limits, research §2.3–2.4/§5.6
- **Depends on:** none (Observation duck-typed/dict accepted in `applicable` until U4 merges; exact `Observation` import guarded behind `TYPE_CHECKING`)
- **Done when:** overlap math/tests pass on real window lists/fixtures; recovery registry/budgets/applicable tests pass; no existing file edited.
- **Verify:** `pytest -m "not integration" tests/test_madden_pilot_occlusion.py tests/test_madden_pilot_recovery.py`

### U4: Scored perception and header report

- **Owns:** `tools/madden_pilot/screens.py`, `tools/madden_pilot/header_band.py`, `tools/madden_pilot/observe.py` (new), `tests/test_madden_pilot_observe.py` (new)
- **Reads:** `screens.py`, `header_band.py`, `jobs.py:538-864` (`read_header` rules), `catalog.json`, `tests/fixtures/pilot_lv`, `data/pilot_runs` (read-only replay), research §5.3/§5.5
- **Depends on:** U1 (uses `trace` optional), U3 (`occlusion` types; duck-typed)
- **Done when:** `screens.match_report` and `observe.header_report`/`observe.build` exist; existing `classify`/`matches`/`border_highlight`/`header_band` public behavior unchanged (all existing tests pass); replay of fixtures/corpus shows no classification diff for existing calls; new tests cover dim/glued/WEK/carried/no-PNG cases and candidate scores.
- **Verify:** `pytest -m "not integration" tests/test_madden_pilot_screens*.py tests/test_madden_pilot_header*.py tests/test_builder_23*.py tests/test_madden_pilot_observe.py` (or the full `tests/test_madden_pilot_*.py` subset)

### U5: Supervisor and tool gateway (offline)

- **Owns:** `tools/madden_pilot/agent.py` (new), `tests/test_madden_pilot_agent.py` (new)
- **Reads:** `navigate.Pilot` public API, `jobs.save_name_refusal`/`launch`/`read_save`, `StepGuard` patterns, research §2.6/§5.4/§5.7
- **Depends on:** U1, U2, U3
- **Done when:** `ToolGateway` and `Supervisor` implement the listed tools/decisions over a fake pilot and real `Pilot` in dry-run; guard delegation tests pass (no raw keys/coords, stale observation refused, shadow/fallback modes, budgets, trace events); no existing file edited.
- **Verify:** `pytest -m "not integration" tests/test_madden_pilot_agent.py`

### U6: Window/focus telemetry (additive)

- **Owns:** `tools/madden_pilot/win_agent.py`, `tests/test_madden_pilot_win_telemetry.py` (new)
- **Reads:** `win_agent.py` (`ensure_foreground`, `focus_window`, `cmd_look`, `cmd_key`, `cmd_wait_change`, `_window_info`), `win.py`, `tests/test_madden_pilot_win*.py`, research §5.8/§6
- **Depends on:** none
- **Done when:** look/key/wait_change results add optional `foreground_owner`, `focus_attempts`, `focus_ms` (and window `rect`/`style`/`exstyle` already exist); behavior/timeouts/guards unchanged; fake-win32 tests cover fields and fallback when unavailable; no `jobs.py` edit.
- **Verify:** `pytest -m "not integration" tests/test_madden_pilot_win_telemetry.py tests/test_madden_pilot_win*.py tests/test_madden_pilot_focus*.py` (existing names)

### U7: Pilot integration (`MU_PILOT_AGENT=off|shadow|fallback`, settle, occlusion)

- **Owns:** `tools/madden_pilot/navigate.py`, `tests/test_madden_pilot_agent_integration.py` (new)
- **Reads:** `navigate.py` (`look`, `_capture`, `_write_step`, `_unknown_look`, `_covered`, `covering_window`), U1/U2/U3/U4/U5 modules, `diagnostics` tests
- **Depends on:** U1, U2, U3, U4, U5, U6
- **Done when:** `Pilot.look` records `Observation`/trace when agent mode is on, adds `partial_covers`/`occlusion_audit` naming to stops, bounded `settle_region` for dim/transition (no key), and `shadow|fallback` behavior of §2.7; `off` mode leaves all existing tests and classifications unchanged; a model proposal can never satisfy a safety proof or call a raw key; new integration tests pass on recorded fixtures.
- **Verify:** `pytest -m "not integration" tests/test_madden_pilot_*.py` (all pilot tests; new integration file)

### U8: Jobs and stepped-engine integration + CLI flags

- **Owns:** `tools/madden_pilot/jobs.py`, `tools/madden_pilot/step_advance.py`, `tools/madden_pilot/__main__.py`, `tests/test_madden_pilot_launch_fsm.py` (new), `tests/test_madden_pilot_agent_jobs.py` (new)
- **Reads:** `jobs.py` (`wait_menu`, `_wait_window`, `_load_franchise`, `_settle_hub_look`, `_verify_loaded`, `_sim_one_week`, `advance`, `boot_game`, `launch`), `step_advance.py` (`StepGuard`, `_next_commands`, `suggest_next_step`), U1–U7 modules, `__main__.py`
- **Depends on:** U7 (and U1–U6 transitively)
- **Done when:** `jobs` waits use `Observation`/predicate deadlines where safe, `_settle_hub_look` generalised/reused, launch/load handbacks name the blocking window/dialog/process from `occlusion`/dependency probe, `MU_PILOT_AGENT` budget/timeout/handback wired for launch/boot/advance; `StepGuard`/`_next_commands` read the same flags and can suggest the new read-only recoveries; CLI `launch`/`boot-game`/`advance` accept/print agent mode (env or `--agent-mode`); existing jobs/step tests pass unchanged (including splash, launch, save-sha, back-recovery suites); fake-driver FSM tests cover all launch states.
- **Verify:** `pytest -m "not integration" tests/test_madden_pilot_*.py tests/test_builder_23*.py` (plus the existing splash/sha/step suites)

### U9: Docs, failure taxonomy rows, and rollout gates

- **Owns:** `docs/reference/MADDEN_PILOT.md`, `docs/reference/MADDEN_FAILURES.md`, `docs/reference/MADDEN_AGENTIC_PILOT.md` (new; or fold into MADDEN_PILOT §5.x), `tools/madden_failures.py` (only if a new class key is needed), `tests/test_madden_failures.py` (row/key parity)
- **Reads:** research report, all unit reports, `data/pilot_runs` measurements
- **Depends on:** U8
- **Done when:** docs describe the observation/agent/recovery modes, flags, budgets and gates; every new stop/recovery gets a failure-index row or is explicitly noted as no-class; `PROJECT_SPEC.md` updated by the orchestrator (not this unit); `pytest -m "not integration" tests/test_madden_failures.py`
- **Verify:** `pytest -m "not integration" tests/test_madden_failures.py`

---

## 6. Waves

| Wave | Units | Needs merged first | Why together |
|---|---|---|---|
| 1 | U1, U2, U3 | — | Independent new modules + additive `vision`/`vision_bench`; no shared existing files |
| 2 | U4, U5, U6 | U1, U2, U3 for U5; U1/U3 for U4; none for U6 | U4 edits screens/header; U5 new agent; U6 win_agent only; no file overlap |
| 3 | U7 (+ live Spike S1 result before enabling fallback) | U4, U5, U6 | One integration unit owns `navigate.py`; uses the wave 2 interfaces; Spike S1 can run alongside Wave 1–2 (JR-gated) |
| 4 | U8 | U7 | `jobs.py`/`step_advance.py`/`__main__.py` integration depends on `Pilot` observation/trace hooks |
| 5 | U9 | U8 | Docs/failure-index after behavior is final |

**Rollout gates after code waves (not additional units; JR decisions):**
1. **Offline gate:** all pilot tests + corpus replay diff; `MU_PILOT_AGENT=off` identical behavior.
2. **Shadow gate:** run 2–3 live pilot jobs with `MU_PILOT_AGENT=shadow` (JR's PC permission as usual under `CLAIM · Madden PC`), inspect trace/model calls/cost/latency; zero behavior change expected.
3. **Fallback gate:** only for the safe subset (unknown/dim/partial cover/settle; read-only recoveries) on `boot-game`/`advance`; compare minutes/run, false stops/100 runs, handbacks, model calls/run, cost/run against the pre-change baseline (last 30 days, `tools.madden_failures`).
4. **Wider authority** (model selects a navigation screen candidate or `modal_interrupt`): only after fallback data and JR's answer to Q3.

**File ownership check:**

| File | Unit |
|---|---|
| `tools/madden_pilot/trace.py` | U1 |
| `tools/madden_pilot/vlm_schema.py`, `vision.py`, `vision_bench.py` | U2 |
| `tools/madden_pilot/occlusion.py`, `recovery.py` | U3 |
| `tools/madden_pilot/screens.py`, `header_band.py`, `observe.py` | U4 |
| `tools/madden_pilot/agent.py` | U5 |
| `tools/madden_pilot/win_agent.py` | U6 |
| `tools/madden_pilot/navigate.py` | U7 |
| `tools/madden_pilot/jobs.py`, `step_advance.py`, `__main__.py` | U8 |
| `docs/reference/MADDEN_PILOT.md`, `MADDEN_FAILURES.md`, `MADDEN_AGENTIC_PILOT.md`, `tools/madden_failures.py` | U9 |
| `PROJECT_SPEC.md` | orchestrator (shared, never a unit) |

Note: U2 edits `vision.py`/`vision_bench.py`; U6 edits `win_agent.py`; U4 edits `screens.py`/`header_band.py`; U7/U8 edit the large runtime files. No two units in one wave touch the same file; `tests/test_madden_pilot_*.py` are global test filenames but each unit owns only the new files named above and must not edit another unit's tests.

---

## 7. Spec changes when built

- `PROJECT_SPEC.md` §1 table / §1.1 Repository Layout: add `trace.py`, `observe.py`, `occlusion.py`, `recovery.py`, `vlm_schema.py`, `agent.py` under `tools/madden_pilot/` with one-line roles; update the `win_agent.py` row (additive telemetry fields) and the `jobs.py`/`navigate.py` rows (agent modes/flags, observation/expected/recovery behavior).
- `docs/reference/MADDEN_PILOT.md`: new subsection (e.g. §5.11 "Agentic modes, observation, recovery and VLM budget") with flags, modes, gates, budget defaults, and what stays guarded; update §5.7/§5.8/§5.4 pointers where settle/occlusion/launch state change.
- `docs/reference/MADDEN_FAILURES.md`: add rows for any new stop/handback/class generated by the new recovery/occlusion/agent paths; keep `tools/madden_failures.py` `CLASSES` in sync (`tests/test_madden_failures.py`).
- `docs/reference/MADDEN_SPIKE_AGENT.md`: note the structured VLM adapter and `vision_bench --task` addition; the spike loop remains exploration-only.
- `.claude/skills/madden/SKILL.md` / `docs/reference/AGENTS.md` only if a user-facing flag/behavior is added to `/madden` (orchestrator decides at merge; mention in U9 report).
- No database, API, engine or frontend changes.

---

## 8. Decisions for JR

| # | Question | Recommendation |
|---|---|---|
| Q1 | May fallback frames (sent only on UNKNOWN/mismatch events, cropped to the game client) go to a cloud/Go model? Which: DeepSeek V4.1 Flash 1214 (OpenCode Go allowance, already the repo's route; image ≤1,024 tokens), or local Mac only? (No paid Gemini API route — retired 2026-12-16.) | Local Mac first; DeepSeek V4.1 Flash on OpenCode Go opt-in only for exception frames; no other cloud provider by default. Keep frames off cloud until you say yes |
| Q2 | Host/model for the local VLM: benchmark/host a 4B-class non-thinking model on the M1 Mac (Tailnet Ollama, already set up) vs a 4B on the PC around Madden? | Mac as the resident host; PC burst only if a live latency/stutter test passes; candidates Qwen3.5-4B/9B, Holo2-4B/8B, Qwen3-VL-4B/8B (Q4); decide from Spike S1 |
| Q3 | How much authority may the model have? (a) suggest-only/diagnosis; (b) read-only recoveries + navigation-only screen candidate when confidence high; (c) also catalogued modal interrupts; (d) full supervisor planning | Start (a) shadow; gate to (b) on unknown/dim/partial-cover only, with existing guards re-run; keep hard safety proofs (load/advance/quit/save identity) deterministic; revisit (c)/(d) after data |
| Q4 | Do the build waves include `/madden-spike` and `/steer` integration, or `/madden` jobs first? | Shared modules first; wire `/madden` launch/boot/advance first; `/steer` stays deterministic except launch/recovery; spike gets the adapter/bench but no authority |
| Q5 | If generic 4B accuracy/latency fails the gate, pursue a small fine-tuned screen-reader on pilot frames (separate plan/research) or stay deterministic + handback? | Decide after Spike S1 + fallback data; coordinate with the `TRAINED_MODEL_OPPORTUNITIES` research before committing compute |

---

*Plan written read-only on 2026-12-16 by `deepseek-v4.1-flash (pilot-agentic-research)`; no code, PC or database was touched.*
