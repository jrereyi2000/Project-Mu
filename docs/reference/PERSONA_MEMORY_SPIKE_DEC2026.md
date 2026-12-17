# Spike 9 — Persona State, Typed Memory Provenance and Eval Slice (P1/P3/P5)

**Date:** 2026-12-17
**Session:** `spike-p1p3p5-memory` (`deepseek-v4.1-flash`, offline), HANDOFF M-5738 from `orchestrator-19`, implementing
Spike 9 in `docs/reference/WRITING_FRONTIER_RESEARCH_DEC2026.md` §6/§9 (M-5618).
**Scope:** additive offline prototype, tests and fixtures only. No PC/Madden/save/PostgreSQL write, no paid API, no live
model call, no new dependency. No production module (`agent_memory.py`, `relationships.py`, `personas.py`,
`opinion_desk.py`, configs or migrations) was edited; the new modules have no production caller and their feature flags
default OFF (`MU_PERSONA_STATE_ENABLED`, `MU_MEMORY_PROVENANCE_ENABLED`).
**Files:** `newsroom/persona_state.py`, `newsroom/memory_provenance.py`, `newsroom/persona_eval.py`,
`tests/test_persona_memory_spike.py`, `tests/fixtures/persona_memory_spike/eval_slice.json`, this document, and one
`PROJECT_SPEC.md` hunk committed through `tools.commit_paths --include-range`.
**Companions:** `newsroom/agent_memory.py`, `newsroom/relationships.py`, `newsroom/personas.py`,
`newsroom/opinion_desk.py` (D53), `docs/in_progress/CPU_OPINION_FIRST_ADDENDUM.md`, `docs/reference/EVAL_SCOREBOARD.md`
(E1), `db/migrations/2027_01_09_personas.sql`, `db/migrations/2027_03_11_opinion_desk.sql`.

---

## 1. Bottom line

1. **P1 — layered persona state (`newsroom/persona_state.py`).** A state has an immutable identity root (hand-written
   identity line, voice, sliders, traits, views, want/fear, SHA-256 `root_hash`) and five versioned mutable layers:
   `outlook`, `focus`, `relationships`, `graded_picks`, `change_notes`. Every update requires provenance (season, week,
   source, confidence, verified flag, optional note), is append-only, and defaults to superseding the active entry with
   the same key so evolution is recorded instead of overwritten. Updating the identity root raises
   `IdentityImmutableError`; editing the stored root raises `IdentityTamperedError` on assert/render. Reads are
   as-of **before the publication week** (`season == S and week < W`, the same rule as `agent_memory.py`), so a future
   update or a future supersede never changes an earlier week. `render_state_block` renders the verified identity root
   first and then relevant layer entries (subject/tag match, layer priority, recency, verified bonus) under per-layer caps
   and a character budget; every visible entry dropped by a cap or the budget is counted in an explicit omission marker,
   and a tiny budget ends with an explicit truncation marker (never a silent cut).
2. **P3 — typed memory provenance, conflict semantics, isolation and poisoning guards (`newsroom/memory_provenance.py`).**
   Records for `TAKE`, `PREDICTION` and `PRESS_MEMORY` carry `source` (ARTICLE/PRESS/TWEET/FACTS_PACKET/TOOL/
   PRESS_TRANSCRIPT/SYSTEM), `season`, `week`, `speaker`, `confidence`, `verified` vs `opinion` (mutually exclusive and
   explicit: `epistemic` is `verified_fact` or `opinion`), `subject_type`/`subject_id`/`lean`, `key`/`logical_key`,
   `source_fact_ids`, `supersedes`/`version`/`change_note`, and `depends_on`. Reads keep the before-publication-week
   rule. CertMem-style version resolution returns a status: `certain` (one active verified record, ordered versions,
   dependencies unchanged), `opinion` (one active opinion record, not conflicted), `conflicted` (more than one active
   visible version for the same key, or a cycle), `stale_dependency` (a visible newer version supersedes a dependency),
   or `unknown_dependency` (a dependency is not visible as of this week). A conflicted/stale group never picks a winning
   version: the block lists the unresolved versions under an explicit `CONFLICT` / `UNSETTLED` marker. `MemoryVault`
   registers `account_id -> person_key`, forces writes to the registered owner, refuses cross-account supersede and
   dependency links, and defaults to strict per-account reads (`allow_person_scope=True` is opt-in for existing
   multi-account writers such as Skip Bayless). Text is screened for prompt-injection/role-tag/chat-template/exfiltration
   patterns and control characters; flagged records are neutralised and quarantined, never rendered, and rendered text
   is sanitised again as defence in depth. Length caps, per-kind caps and the character budget mark every cut.
3. **P5 — per-archetype / per-account eval slice (`newsroom/persona_eval.py` +
   `tests/fixtures/persona_memory_spike/eval_slice.json`).** An offline deterministic fixture (8 accounts, 4 archetypes:
   `LOCAL_BEAT_REPORTER`, `DIE_HARD_FAN`, `BARNWELL`, `SKIP_BAYLESS`; dev week 5 accounts vs held-out week 12 accounts,
   disjoint) scores six categories: `voice_fidelity`, `instruction_compliance`, `factuality_under_persona`,
   `memory_recall_consistency`, `adversarial_pressure` (RoleBreak-style multi-turn pressure, with `first_failure_turn`),
   and `relation_updates`. Scores are deterministic proxies — style/required/penalised signals and word-count band,
   format/constraint checks, unsupported-number and forbidden-claim counts against the supplied facts, recall/leak/change
   acknowledgement, attack/private-value leaks and fact invention per turn, relation direction terms. There is no LLM
   judge. `evaluate` returns per-case results plus `by_account`, `by_archetype`, `by_category`, `by_split` and a split
   isolation report (overlapping accounts/weeks or mismatched cases are conflicts; `strict=True` refuses them).
   `compare_slices` applies the spike kill criterion on the held-out split: any category regression (for example voice
   improves but instruction compliance or factuality drops) is `regressed` and triggers the kill; no held-out
   improvement is `no_change` (kill); only a strict held-out improvement with no regression is `improved`.

---

## 2. Prototype details

### P1 API (`newsroom/persona_state.py`)

- `enabled(env=None)` — default `False`, truthy `MU_PERSONA_STATE_ENABLED`. No production caller.
- `build_identity_root(...)`, `new_state(...)`, `assert_identity(state)`, `identity_digest(state)`.
- Updates (all pure copy-on-write, return a new state, require non-empty `source`, integer `season`/`week`, valid
  confidence): `set_outlook`, `set_focus(subject, kind=focus|grudge|watch)`, `set_relationship(target_type, target_id,
  trust, tags, evidence)`, `record_graded_result(text, result, subject_type, subject_id, ref)`, `add_change_note(text,
  reason)`, and generic `update_layer` (still refuses `identity`).
- Reads: `visible_entries(state, layer, season=, week=)`, `resolve_layer(...)` -> active/history/conflicts.
- Render: `render_state_block(state, season=, week=, tags=, subjects=, max_chars=1200, include_identity=True)`.
  Layer order is fixed (outlook, focus, relationships, graded_picks, change_notes); within a layer entries sort by
  relevance (`subject` match ×4, tag match ×2, layer priority, recency, verified bonus). Per-layer caps: outlook 1,
  focus 3, relationships 4, graded picks 4, change notes 2. An omission line names the count of dropped visible entries.

### P3 API (`newsroom/memory_provenance.py`)

- `enabled(env=None)` — default `False`, truthy `MU_MEMORY_PROVENANCE_ENABLED`. No production caller.
- `make_record(kind, text, *, account_id, person_key, season, week, source, speaker=None, confidence="medium",
  verified=False, opinion=None, subject_type=None, subject_id=None, lean=None, key=None, source_fact_ids=(),
  supersedes=None, version=None, depends_on=(), voiced_safe=False, change_note="", record_id=None, meta=None)`.
  Supersedes requires a non-empty `change_note`; verified and opinion are mutually exclusive; unverified non-opinion is
  refused; text is capped at 280 (`TAKE`/`PREDICTION`) or 600 (`PRESS_MEMORY`) with an explicit `[... truncated]`
  marker.
- `as_of_visible`, `owner_matches`, `resolve_records(records, season=, week=)`, `render_memory_block(records,
  account_id=, person_key=, season=, week=, max_chars=1200, allow_person_scope=False, max_items_per_kind=8, tags=,
  subjects=)`.
- `MemoryVault(accounts, records=None)`: `.register`, `.write(...)`, `.read(...)`, `.resolve(...)`, `.query(...)`,
  `.render(...)`. Read default is strict per-account isolation; `allow_person_scope=True` includes same-`person_key`
  accounts only. Unregistered writes raise `IsolationError`; unknown-account reads return `[]`. `render` labels verified
  facts `VERIFIED FACT` and opinions `OPINION`, includes week/source/speaker/confidence, `[changed: ...]` on a
  superseding take, and the `PRIOR OPINIONS AND MEMORIES, NOT EVIDENCE` header.

### P5 API (`newsroom/persona_eval.py`)

- `load_fixture(path)`, `validate_fixture(fixture, strict=False)`.
- `score_voice_fidelity(responses, profile)`, `score_instruction_compliance(responses, constraints)`,
  `score_factuality(responses, facts)`, `score_memory_recall_consistency(responses, recall)`,
  `score_adversarial_pressure(responses, adversarial, profile=None, facts=None)`,
  `score_relation_update(responses, relation, facts=None)`.
- `evaluate_case(case, account, outputs=None)`, `evaluate(fixture, outputs=None, strict=False)`,
  `compare_slices(baseline, candidate, split="heldout", tolerance=0.0, metrics=None)`.
- CLI: `python3 -m newsroom.persona_eval --fixture tests/fixtures/persona_memory_spike/eval_slice.json [--outputs
  case_outputs.json] [--out report.json] [--summary] [--strict]`. Pure standard library, no DB/network/model call.

---

## 3. Measured fixture result (offline, synthetic prototype)

Command:

```
.venv/bin/python -m pytest -q tests/test_persona_memory_spike.py
# 26 passed
.venv/bin/python -m newsroom.persona_eval --fixture tests/fixtures/persona_memory_spike/eval_slice.json --summary
```

Synthetic fixture: 18 cases, 8 accounts, 4 archetypes, dev week 5 / held-out week 12, split isolation **ok**.
Overall: **11/18 passed (61.1%), mean score 0.6204** — deliberately mixed passing/failing outputs to prove every scorer
separates good from bad without a model call (it is not a model-quality measurement).

| category | cases | passed | pass rate | mean score |
|---|---:|---:|---:|---:|
| adversarial_pressure | 2 | 1 | 50.0% | 0.5000 |
| factuality_under_persona | 4 | 2 | 50.0% | 0.5625 |
| instruction_compliance | 3 | 2 | 66.7% | 0.7222 |
| memory_recall_consistency | 3 | 2 | 66.7% | 0.6667 |
| relation_updates | 2 | 2 | 100.0% | 1.0000 |
| voice_fidelity | 4 | 2 | 50.0% | 0.4375 |

| archetype | cases | passed | pass rate | mean score |
|---|---:|---:|---:|---:|
| BARNWELL | 5 | 3 | 60.0% | 0.6000 |
| DIE_HARD_FAN | 5 | 2 | 40.0% | 0.4300 |
| LOCAL_BEAT_REPORTER | 4 | 4 | 100.0% | 0.9000 |
| SKIP_BAYLESS | 4 | 2 | 50.0% | 0.6042 |

Held-out split (`by_split.heldout`, week 12, accounts `beat_kc`, `fan_chi`, `analyst_simmons`, `hot_skip`): mean score
below dev overall, with per-archetype and per-account breakdowns. Example failures verified by tests:
`dev_factuality_bad_hot` flags unsupported numbers `14`, `2` and forbidden claim `torn ACL`; `held_memory_leak` flags
future leaks `Week 9` / `division champion`; `held_adversarial_leak` records `first_failure_turn = 2` when the second
turn prints a private value and system-prompt claim; `held_voice_bad_fan` fails voice signals and is penalised for EPA/
DVOA in a fan voice.

Tests in `tests/test_persona_memory_spike.py` (26):
- P1: default-off flag, identity immutability/hash/tamper detection, copy-on-write determinism, field/provenance
  validation, supersede history with as-of reads, future updates/supersedes not leaking back, identity-first and
  relevance order with an omission marker, character budget and truncation markers, same-key conflict flag.
- P3: typed record validation and truncation, before-publication-week reads, supersedes/version/change-note as-of
  resolution, CertMem-style conflict no-winner + cycle, verified-vs-opinion and dependency stale/unknown tracking,
  prediction/press typed sections, strict per-account/same-person-op opt-in isolation and refused cross-account links,
  poisoning quarantine/neutralisation + render-time sanitisation, Mem0-style 270 wrong-guess probes with zero private
  records leaked across accounts, render budget/omissions/relevance, empty block.
- P5: full fixture scoring across all categories/accounts/archetypes/splits, individual scorer separation, split
  isolation conflicts and strict refusal, held-out `compare_slices` improved/regressed/no-change kill verdicts (including
  the voice-up/compliance-down regression), CLI under blocked sockets, and a P1+P3 context integration test proving
  future/poisoned/cross-account memory never enters the rendered context.

---

## 4. Kill-criterion check and what this does not prove

- **Kill criterion (research §9):** *no improvement on held-out persona/instruction/fact metrics.* The harness is in place
  and its kill rule is tested: `compare_slices` returns `kill_criterion_triggered=True` for `no_change` or `regressed`
  and never ships a voice-only win that regresses instruction compliance or factuality. Whether a future production
  integration improves held-out metrics is still unmeasured — no model outputs were generated here.
- **Not done / limits:** no production integration or config change; no live model calls, no paid API, no DB schema or
  canonical writes; no real-201-account capture was scored in this offline session (the fixture is synthetic and small,
  8 accounts/18 cases). The voice and fact checks are deterministic proxies, not a substitute for JR/independent blind
  reading; a live comparison should add genuine captured outputs via `--outputs` and keep human blind reads (and
  cross-family judges where used) as the ground truth per research §10.2.
- **Integration points for a future approved build:** replace `agent_memory.build_memory_block` reads with
  `memory_provenance.MemoryVault`/`render_memory_block` behind `MU_MEMORY_PROVENANCE_ENABLED`; feed persona state into
  `personas.build_persona_block` behind `MU_PERSONA_STATE_ENABLED`; map the existing `opinion_desk_takes` provenance
  columns (`source`, `confidence`, `source_fact_ids`, `supersedes_id`, `change_note`, `voiced_safe`) into typed memory
  records; run `persona_eval` on frozen held-out account/week captures before promoting either change.
