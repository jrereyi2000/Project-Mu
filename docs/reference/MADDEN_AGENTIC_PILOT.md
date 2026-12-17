# Madden Agentic Pilot — Offline Module Notes (T-20)

**Status (2026-12-17):** Waves 1–2 offline pure modules landed by `t20-agentic-pilot`
(`deepseek-v4.1-flash`) under the plan `docs/not_started/PILOT_AGENTIC_PLAN.md` (HANDOFF M-5406,
JR's approved direction from M-5103). **Default `MU_PILOT_AGENT=off`:** no live pilot behaviour
changed, no live PC runs were made, no paid API was called, and the hard guards are unchanged
(save classes, watcher, clone sha, `EXIT_MADDEN`/quit guard, `confirm_on`/highlight, cover
refusal, never-press-blind).

This page describes what exists now in `tools/madden_pilot/` and what is deliberately deferred to
Waves 3–5 (integration) and to JR's answers on Q1–Q3. The follow-up `fix-t20-endpoint` batch for
audit M-5641 binds the validated structured endpoint explicitly to SDK client construction (caller
`env` authoritative, process-env disagreement refused, Go override validated, paid default never
used); awaiting re-audit.

## 1. Modules added

| Module | Role |
|---|---|
| `tools/madden_pilot/trace.py` | Versioned per-run JSONL trace (`<run_dir>/trace.jsonl`, `TRACE_VERSION=1`). `TraceWriter.event(kind, **data)` appends `{"v", "t", "mono", "step", "kind", "data"}` and never raises on `OSError` (records `failed`/`failure` once and keeps returning events). `model_call`, `action`, `timing` helpers; credential-looking keys redacted; `estimate_cost_usd(provider, in, out)` (local 0.0; DeepSeek off-peak 0.15/0.60 per M; unknown for unbilled OpenAI-compatible). |
| `tools/madden_pilot/observe.py` | `Candidate(screen, score, matched, missing, source)`, `HeaderRead(year, week, phase, proof, ink, dim, source)`, `Observation(step, frame_id, png, screen, candidates, known_unknown, highlight, header, cover, partial_covers, expected, timing_ms, model)`. `header_report(frame)` wraps the unchanged deterministic `jobs.read_header` plus `header_band.header_ink`/`header_dim` (proof `proved` only when the hard rules proved year/week, `unproven` on a WEEK header lacking a digit/year, `none` when no header; source `ocr`/`band`/`glued`/`carried`/`none`). `build(pilot, frame, screen, ...)` is a pure read (no press) that also records partial covers from the driver window list. `candidate_for_unknown(...)` is diagnostic only and floors at 0.85. |
| `tools/madden_pilot/screens.py` | Additive `match_report(frame, catalog) -> list[Candidate]` beside `classify`/`matches` (which are unchanged and remain the sole guard decision). Scores every screen by its best reading (primary or `also`), `none`-word hit zeroes the score, matched known-unknown signatures carry `source="unknown_signature"`. |
| `tools/madden_pilot/occlusion.py` | Pure overlap geometry: `Overlap`, `foreign_overlaps(windows, game_rect, *, regions, min_px, ignore_styles)`, `ocr_box_overlaps(windows, words, frame_size, game_rect)`, `partial_covers(...)`. Topmost-first (only windows before the game), skips the game's own process/minimised/`WS_DISABLED`/`WS_EX_TRANSPARENT` windows exactly as `navigate.covering_window`; `hits` names `client`/`ocr`/`rail`. Diagnostics only — it never authorises a press; the ≥0.5 full-cover refusal stays `navigate.covering_window`. |
| `tools/madden_pilot/recovery.py` | Closed registry `IDS` (`settle_region`, `wait_expected`, `known_unknown_wait`, `refocus`, `occlusion_audit`, `modal_interrupt`, `launch_recover`, `game_restart`, `handback_evidence`, `catalog_propose`), `RecoveryPolicy`, `by_id`, `RecoveryBudget` (run/screen/cooldown counters + `snapshot()`), `applicable(observation, state)` (duck-typed), `FALLBACK_MODEL_POLICIES = ("settle_region", "wait_expected", "occlusion_audit", "handback_evidence")`; `modal_interrupt` is model-selectable only when it names a catalogued modal (`model_allowed(..., catalogued_modal=True)`) and the gateway re-validates it. `game_restart` defaults to 0 uses (handback). Key/dismiss policies never execute except through the existing pilot guard paths. |
| `tools/madden_pilot/vlm_schema.py` | `FrameQuery` (task, known screens, expected next, OCR lines, context, up to 2 crops, output cap 220 tokens), `FrameProposal`, `VLMResult`, `validate_proposal(raw, query, allowed_recoveries=IDS)` (fenced/prose JSON tolerated, unknown screen/recovery neutralised and recorded in `validation_errors`, never raises; malformed answer → confidence 0), and `VLMAdapter` with one `RunLedger` call/cost budget, timeout, cloud gate, cloud preflight (32k worst-case input + output cap must fit remaining budget; unpriced paid routes such as `openai:` refused with zero dispatch; missing cloud usage charged conservatively), and one `model_call` trace event per call/skip carrying bounded, redacted proposal/reply evidence (valid, rejected, skip and error rows). |
| `tools/madden_pilot/vision.py` | Additive structured adapter beside the unchanged `describe`/`request_text`/`parse_answer`: `structured_backend()` (`MU_PILOT_VLM`, default `ollama:qwen3.5:4b`; `none` disables), `cloud_allowed()` (`MU_PILOT_VLM_CLOUD`, default off), `structured_call_usage`/`structured_call` for `ollama:` (non-thinking `think: false`, capped `num_predict`), and approved cloud routes only: `deepseek:` through the OpenCode Go route (direct `DEEPSEEK_BASE_URL` paid override refused; `OPENCODE_GO_BASE_URL` override validated as an `https://opencode.ai` or local/private endpoint and bound; `deepseek-flash` translated to `deepseek-v4.1-flash`) and `openai:` only with an explicit local/private `OPENAI_BASE_URL` (the paid OpenAI SDK default refused); caller `env` is authoritative, the validated `base_url`/`api_key` are passed explicitly to `openai_loop.build_default_client(base_url=..., api_key=...)`, a disagreeing process/dotenv URL override is refused before client construction, and `openai:` disables Qwen thinking via `chat_template_kwargs`. Up to 2 images per call, timeout and usage. No `gemini:` provider (paid Gemini Developer API retired 2026-12-16). |
| `tools/madden_pilot/vision_bench.py` | Additive `--task screen|recovery` (default `screen` keeps the existing measure), structured labels fields (`screen`, `kind`, `options`, `selected`, `recovery`, `novel`, `hazards`) plus input-only fields preserved by `load_labels` (`known_screens`, `expected_next`, `ocr_lines`, `context`, `crops`, candidates), `score_structured_frames` (screen/recovery/hazard/kind/options/selected accuracy, p50/p95 latency, token averages, cost), `bench_structured` sharing one run ledger across labels/models, gold fields kept in scoring only (common catalog, opaque frame IDs; query invariant to label/filename), gate requiring screen acc ≥ 0.95, recovery acc = 1.0 (recovery task), hazard recall = 1.0, p95 ≤ 3 s, no failed frames and complete evidence; only gate-passed models whose backend the legacy parser accepts are promoted, and failed/incompatible recovery runs preserve the existing canonical `vision_choice.json`. Markdown table + `choice_document` task/gate fields. Existing flags/scores unchanged. |
| `tools/madden_pilot/agent.py` | `ToolGateway(pilot, trace, *, recovery_budget, vlm, budget, mode, state)` is the supervisor's whole action surface (`observe`, `wait_change`, `wait_until`, `zoom_ocr`, `vlm_describe`, `move`, `confirm`, `dismiss`, `back`, `goto`, `launch`, `click_ea_splash`, `read_save`, `read_windows`, `record`, `handback`, `finish`) returning `ToolResult(ok, observation, error, guard, timing_ms, cost, data)`. `Supervisor(gateway, *, state, trace)` makes one decision + at most one action per `step()` and `run_until(predicate, max_steps)`; state is JSON-serialisable and cannot elevate the gateway's mode. `vlm_describe` is only dispatched by the supervisor's checked model branch (never from deterministic `next_action`/`plan`/policy) and gateway checks mode, forbidden/safety, cover, game screens, terminal state and uncertainty. Press actions refuse stale/no-observation, unknown, covered, forbidden/safety and (for `dismiss`) non-catalogued-dismiss exits before dispatch; a failed post-action look is a failed guard that clears authorization; model `Back` requires the proposal to name the exact catalogued modal observed, routes through `Pilot.back_recover` (honouring its refusal, pilot ledger and `back_to`), and spends both the gateway recovery budget and the pilot ledger once. `agent_mode(env)` reads `MU_PILOT_AGENT` (`off` default). |

## 2. Flags, budgets and defaults

| Flag | Values / default | Meaning |
|---|---|---|
| `MU_PILOT_AGENT` | `off` (default), `shadow`, `fallback` | `off`: no model calls, deterministic layer only. `shadow`: budgeted model proposals logged, never acted on. `fallback`: model may propose only the read-only recovery subset or a ≥0.9-confidence known screen candidate; every action still runs the existing guard paths. |
| `MU_PILOT_VLM` | default `ollama:qwen3.5:4b`, or `deepseek:<model>`, `openai:<model>`, `none` | Structured exception-frame backend. |
| `MU_PILOT_VLM_CLOUD` | default `0` | Must be set truthy (`1/true/yes/on`) before `deepseek:`/`openai:` may be called; otherwise the call is skipped with `cloud_disabled: MU_PILOT_VLM_CLOUD=0`. |
| `MU_PILOT_VLM_BUDGET_USD` | default `0.25` | Per-run USD ceiling in `VLMAdapter` (local calls cost 0.0; DeepSeek estimated from tokens and preflighted against a 32k worst-case input bound before dispatch; unpriced paid routes refused; missing usage charged conservatively). |
| `MU_PILOT_VLM_MAX_CALLS` | default `20` | Per-run call ceiling (shared across labels/models by one `RunLedger` in a structured bench). |
| `MU_PILOT_VLM_TIMEOUT_S` | default `20` local / `15` cloud | One structured call timeout; failure becomes `VLMResult(error=...)`, never an exception to the supervisor. |

## 3. Safety rules encoded and tested

- **Hard guards unchanged:** no edit to `header_band.py`, `jobs.py` header reading, save classes,
  watcher, clone sha, quit guard, `confirm_on`/highlight, cover refusal, never-press-blind, or the
  existing `vision.describe` path. All existing pilot/vision/nav/cover tests stay green.
- **Model proposes, gateway validates:** `ToolGateway` is the only caller of `Pilot.press`/
  `confirm_on`/`dismiss`/`back_recover`/`goto` and `jobs` launch/save read. The supervisor refuses
  raw key/coordinate tools and raw-input arguments before any call, and never dispatches
  `vlm_describe` as a deterministic action: only the supervisor's checked model branch calls it.
  Press tools (`move`/`confirm`/`dismiss`/`back`/`goto`/`launch`/`click_ea_splash`) are refused
  before dispatch on forbidden/safety-refusal state or a covered frame.
- **Stale observation refused:** `confirm`/`dismiss`/`back`/`move` refuse `stale_observation` (or
  no observation) if the observed screen no longer matches the pilot's current screen, and require
  a known, uncovered screen; `confirm` delegates to `Pilot.confirm_on` and returns its refusal
  (disallowed label, highlight guard, confirm_needs, rail deny-list) as a typed `Forbidden`/`Stuck`
  guard with no press. `dismiss` additionally requires a catalogued `dismiss` exit (not
  `PLAYER_EDIT_EXIT`'s save default); a failed post-action observation makes the action result
  `ok=False` with guard `post_action_observation_failed` and clears the stored observation so no
  later press can reuse the lost frame's authorization.
- **Model authority subset:** under `fallback` the model may pick only
  `FALLBACK_MODEL_POLICIES` (read-only/terminal) or a validated `modal_interrupt` when the
  proposal names the exact catalogued modal currently observed and fresh deterministic evidence
  agrees, or record a ≥0.9-confidence known screen candidate for navigation. `Back` always routes
  through `Pilot.back_recover`, honouring its refusal (screen not a Back recovery exit,
  `no_back_recovery`, confirm block, pilot per-screen/per-run ledger) and `back_to`; the gateway
  spend and the pilot spend each happen once. A dismiss/confirm-only exit is never translated to
  Back. It cannot satisfy a load/advance/quit/save proof; `_verify_loaded` and save policy stay
  deterministic (integration in Wave 3/4 wires the flag into `Pilot.look`/`jobs`).
- **No model on forbidden/covered/game-state/known/terminal frames:** `forbidden`/safety state, a
  full cover, `GAME_STATE_SCREENS`, a known certain screen, and a finished/terminal gateway
  suppress both the supervisor's model branch and direct `ToolGateway.vlm_describe` calls with
  zero transport calls and no model action; the supervisor hands back with evidence.
- **Budget/timeout behaves as off:** exhausted budget/max calls/cloud gate/preflight/timeout
  produces `VLMResult(error=...)` with one `model_call` skip trace, no transport call and no model
  action (handback under fallback); shadow logs only. Cloud routes are approved routes only:
  OpenCode Go for `deepseek:` (direct paid override refused, resolved Go override validated and
  bound, alias translated) and explicit local `OPENAI_BASE_URL` for `openai:` (paid SDK default
  and public endpoints refused); the validated endpoint is bound explicitly to the SDK client
  constructor, and a disagreeing process/dotenv `OPENAI_BASE_URL` or `OPENCODE_GO_BASE_URL` is
  refused rather than reconstructed by the client builder; unpriced paid routes are never
  dispatched.
- **Bench honesty:** structured bench input uses the common catalog and opaque frame IDs with
  gold `screen`/`recovery`/filename kept in scoring only; the gate requires identification
  (screen ≥ 0.95), recovery 1.0 on recovery labels, hazard recall 1.0, p95 ≤ 3 s and complete
  non-failed evidence; one shared run ledger enforces call/budget limits across labels and models;
  failed/incompatible recovery runs preserve the prior canonical live choice, and only a
  gate-passed backend the legacy parser accepts can be promoted.
- **Diagnostics cannot press:** `occlusion.foreign_overlaps`/`ocr_box_overlaps` and
  `observe.candidate_for_unknown` have no press path and are used for display/handback only.

## 4. Tests (offline, fake driver/VLM; no network, no PC)

- `tests/test_madden_pilot_trace.py` — schema, append order, fail-soft write failure, JSON safety,
  redaction, cost/timing helpers.
- `tests/test_madden_pilot_vlm_schema.py` — query caps, proposal validation (fences, unknown
  screen/recovery neutralised, malformed → confidence 0), structured backends (ollama non-thinking,
  cloud gate, approved Go/local routes, paid-default/direct-override refusals, model alias, stub
  SDK constructor receives the exact validated local URL, process-env URL disagreement/tampering
  and unapproved Go overrides refused before construction), adapter budget/max-calls/timeout/error/cloud skip trace, cloud preflight/unpriced refusals,
  shared run ledger, conservative missing-usage charge, bounded redacted proposal/reply trace
  evidence (valid, rejected, skip/error rows).
- `tests/test_madden_pilot_vlm_bench.py` — structured scoring math, recovery/screen/hazard/
  evidence gates, picks, probe error → no vision, parser `--task`, label/input fields, gold
  isolation and query invariance, shared cap across labels/models, CLI canonical-choice
  preservation on failure/incompatible wins and promotion of a valid winner.
- `tests/test_madden_pilot_occlusion.py` — full/partial overlap math, topmost-first, own
  process/minimised/click-through skipped, OCR/rail hits, `rail_clip_0007` named partial occluder.
- `tests/test_madden_pilot_recovery.py` — closed ids, budgets/cooldowns/snapshot, `applicable`
  triggers (dim/unproven, UNKNOWN, expected mismatch, cover, focus, modal, launch, crash,
  offline), model-allowed subset, exhausted budget → handback.
- `tests/test_madden_pilot_observe.py` — `match_report` scores/`also`/known-unknown/none-conflict
  and unchanged `classify` on every pilot fixture, header proof/ink/dim/source on real fixtures
  (settled/dim/glued/carried/WEK/disagree/no-header), candidate floor, `build` with partial covers.
- `tests/test_madden_pilot_agent.py` — fake driver/VLM and real `Pilot` guard seams:
  deterministic path zero model calls, shadow logs only, fallback settle/occlusion/handback,
  high-confidence screen candidate, modal-interrupt exact-screen + `Pilot.back_recover` routing
  (both ledgers, `back_to`, exhausted ledger, catalog opt-out, covered/stale), budget exhaustion
  as off, off mode no model, confirm guard delegation and stale refusal, catalog-authorized
  `dismiss` (UNKNOWN/`PLAYER_EDIT_EXIT`/covered/forbidden/stale refused, one permitted dismiss),
  post-look failure as failed guard with no further input, raw tool/coords refusal, explicit
  model action sources and direct gateway calls suppressed with zero transport calls, serialized
  mode cannot elevate off, forbidden/cover suppress model, read_save refusal, click EA splash off
  by default, `run_until`/state JSON, wait_until.

Run: `.venv/bin/python -m pytest -m "not integration" tests/test_madden_pilot_{trace,vlm_schema,vlm_bench,occlusion,recovery,observe,agent}.py`
plus the existing `tests/test_madden_pilot_vision.py`, `_lv_fixes`, `_classify_gaps`, `_unknowns`,
`_catalog_coverage`, `_nav`, `_cover`, `tests/test_builder_230_rail_clip.py`.

## 5. Deferred (Waves 3–5 / JR decisions)

- **U6 win/focus telemetry** (additive `foreground_owner`/`focus_attempts`/`focus_ms` in
  `win_agent.py`) — not landed in this batch; no `win_agent.py` edit.
- **U7 `Pilot.look` integration** (`MU_PILOT_AGENT` wiring, observation/trace emission, bounded
  `settle_region`, partial-cover naming, shadow/fallback behaviour in `navigate.py`) — deferred;
  default stays `off` and existing behaviour is byte-identical.
- **U8 jobs/stepped-engine integration + CLI flags** (`jobs.py`, `step_advance.py`,
  `__main__.py`, launch/load FSM, failure-class rows) — deferred.
- **U9 docs/failure taxonomy polish** (`MADDEN_PILOT.md` §5.x, `MADDEN_FAILURES.md`, roll-out
  gates) — the orchestrator/U9 owns the shared reference docs; this note is the unit's own record.
- **JR decisions Q1–Q3 (asked in the NOTICE / board):** Q1 cloud/Go frames for exceptions
  (default cloud off), Q2 local VLM host/model (Mac vs PC, pending Spike S1), Q3 model authority
  (recommended: start shadow; fallback on unknown/dim/partial cover only; hard proofs stay
  deterministic). No cloud path is enabled until JR answers Q1.
