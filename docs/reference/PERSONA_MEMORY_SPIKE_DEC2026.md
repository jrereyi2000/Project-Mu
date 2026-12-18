# Spike 9 — Persona State, Typed Memory Provenance and Eval Slice (P1/P3/P5)

**Date:** 2026-12-17 (audit fixes 2026-12-18; recheck fixes 2026-12-18; JR policy answers M-6245, 2026-12-18)
**Session:** `spike-p1p3p5-memory` (`deepseek-v4.1-flash`, offline), HANDOFF M-5738 from `orchestrator-19`, implementing
Spike 9 in `docs/reference/WRITING_FRONTIER_RESEARCH_DEC2026.md` §6/§9 (M-5618); first audit fixes by
`fix-p1p3p5-memory` from audit-cp verdict **M-5799** (1 HIGH, 10 MED, 7 LOW), recheck fixes by
`fix2-persona-memory` (HANDOFF M-5980) from audit-cp recheck **M-5930** (12/18 closed, 6 MED, 5 LOW, no HIGH),
and JR's persona-memory policy answers implemented by `persona-memory-policy` (HANDOFF M-6245: across-week takes are
history where the newest stands, outlook/focus/relationships carry across seasons, same-person accounts are one
opinion identity sharing one consistent take history).
**Scope:** additive offline prototype, tests and fixtures only. No PC/Madden/save/PostgreSQL write, no paid API, no live
model call, no new dependency. No production module (`agent_memory.py`, `relationships.py`, `personas.py`,
`opinion_desk.py`, configs or migrations) was edited; the new modules have no production caller and their feature flags
default OFF (`MU_PERSONA_STATE_ENABLED`, `MU_MEMORY_PROVENANCE_ENABLED`). The flags have **no effect yet**: no
production code calls `enabled()`.
**Files:** `newsroom/persona_state.py`, `newsroom/memory_provenance.py`, `newsroom/persona_eval.py`,
`tests/test_persona_memory_spike.py`, `tests/fixtures/persona_memory_spike/eval_slice.json`, this document, and
`PROJECT_SPEC.md` §7.7d hunks committed through `tools.commit_paths --include-range`.
**Companions:** `newsroom/agent_memory.py`, `newsroom/relationships.py`, `newsroom/personas.py`,
`newsroom/opinion_desk.py` (D53), `docs/in_progress/CPU_OPINION_FIRST_ADDENDUM.md`, `docs/reference/EVAL_SCOREBOARD.md`
(E1), `db/migrations/2027_01_09_personas.sql`, `db/migrations/2027_03_11_opinion_desk.sql`.

---

## 1. Bottom line

1. **P1 — layered persona state (`newsroom/persona_state.py`).** A state has an immutable identity root (hand-written
   identity line, voice, sliders, traits, views, want/fear, SHA-256 `root_hash`) and five versioned mutable layers:
   `outlook`, `focus`, `relationships`, `graded_picks`, `change_notes`. Every update requires provenance (season, week
   >= 1, source, confidence, verified flag, optional note), is append-only, and defaults to superseding the latest entry
   with the same key **at or before the update's date**; when no earlier entry exists, the earliest later same-key entry
   without a supersedes link is linked to the backfill, so all insertion orders leave one active version at every week
   (`W2 <- W3 <- W7`; 0 of 24 permutations fail in all three layers and across seasons). Same content on the same date is
   a no-op (reruns do not fork the chain); a backdated explicit supersede of a later entry is refused. Reads are
   as-of before the publication week: **outlook, focus and relationships carry across seasons** (an entry from any
   earlier `(season, week)` stays visible until superseded, so a season's week-1 read does not reset them), while
   `graded_picks` and `change_notes` remain same-season as-of reads. Verified is only
   allowed for ledger-sourced `graded_picks` (`source="graded_ledger"`), and a real boolean; loaded entries with a
   non-boolean or non-ledger flag render OPINION. One active entry per non-empty graded ref: a PENDING/None entry never
   outranks a result, an identical result is a no-op, and a changed result supersedes.
   Updating the identity root raises `IdentityImmutableError`; editing the stored root raises `IdentityTamperedError` on
   `assert_identity`, `identity_digest`, reads and render. Every caller-supplied string is sanitised at write and again
   for every interpolated field at render (controls/bidi removed, newline-flattened, angle brackets and triple
   backticks escaped, flagged instruction spans neutralised) while ordinary text, names, fractions and Cyrillic/Greek
   scripts are stored and rendered **unchanged** (normalisation happens only in a matching copy: NFKC, casefold,
   confusable folding, CR/NEL→space, invisible/ZWJ-between-letters dropped). Provenance fields are printed after the
   `OPINION`/`VERIFIED` label with brackets/middle dots/label words removed, and joined fields are re-sanitised, so a
   single field cannot forge a label or heading (defence in depth, not a security boundary). `render_state_block`
   renders the verified identity root first and then relevant layer entries under per-layer caps and a character
   budget, with conflict groups kept or dropped as a unit (a conflict group may exceed the outlook cap so both sides can
   be shown) and every cap/budget cut counted in an explicit omission marker (including the count of omitted unresolved
   conflict groups). Tiny budgets return an explicit truncation marker; `max_chars=0` returns empty.
2. **P3 — typed memory provenance, conflict semantics, isolation and poisoning guards (`newsroom/memory_provenance.py`).**
   Records for `TAKE`, `PREDICTION` and `PRESS_MEMORY` carry `source` (ARTICLE/PRESS/TWEET/FACTS_PACKET/TOOL/
   PRESS_TRANSCRIPT/SYSTEM), `season`, `week`, `speaker`, `confidence`, `verified` vs `opinion` (mutually exclusive and
   explicit), `subject_type`/`subject_id`/`lean`, `key`/`logical_key`, `source_fact_ids`, `supersedes`/`version`/
   `change_note`, and `depends_on`. Verified records need `source_fact_ids` or a transcript/facts source
   (`PRESS_TRANSCRIPT`/`FACTS_PACKET`); `PREDICTION` and `TWEET`/`TOOL` records can never be verified. Only a real
   boolean is accepted as `verified` (strings/ints are refused on write and load), and `_check_verified_rule` is applied
   again in direct `render_memory_block`/`resolve_records`, so a forged flag is treated as an opinion. `source_fact_ids`
   and source names are caller trust: the module cannot check ids, so callers must never take these fields from model
   output. Reads keep the before-publication-week rule and validate `season`/`week` (a `None` or zero week raises).
   CertMem-style resolution returns `certain`, `opinion`, `conflicted`, `stale_dependency` or `unknown_dependency`,
   propagating dependency state with an iterative walk (long chains do not hit recursion limits; conflicted/unknown
   dependencies and dependency cycles are never certain). Repeated TAKES on the same subject across weeks (any lean,
   including missing/zero/mixed) are history where the newest stands: older takes move to history and render prints the
   count not shown (`[+N older take(s) not shown]`). A true same-window (same season and week) opposing non-zero lean
   pair stays unresolved conflict with all sides visible. Supersede cycles resolve `conflicted` and render a non-empty
   marker naming the count of conflict groups with no active record. `MemoryVault.query` resolves the account's full
   visible record set first, then selects groups, so a kind/subject filter cannot hide a superseder or dependency;
   superseders inherit the subject, explicit keys are found by subject, and multiple matches are reported
   (`status="multiple"`, `matches`/`keys`) rather than silently picking one. `MemoryVault` registers
   `account_id -> person_key`; **a person's accounts are one opinion identity sharing one consistent take history**
   (reads/resolve/query/render pool every account registered to the same person by default; different people stay
   strictly isolated; `allow_person_scope` remains for API compatibility but does not split a person; **no
   account-vs-account supersession** — an explicit `supersedes`/`depends_on` pointer and record-id lookup stay inside
   the writing account, and a newer take from another account of the same person stands through history ordering, not
   a cross-account link). Loaded records go through the same owner, person, link, verified and poisoning checks as
   writes (including a backdated supersede refusal, a cross-account link refusal and re-screening a raw poisoned
   record); returned records are copies; same-content reruns are idempotent no-ops and unknown vs foreign ids give the
   same error. Every caller string is screened on a matching copy (NFKC,
   casefold then confusable folding, CR/NEL→space, invisible/ZWJ-between-letters dropped, Hangul fillers→space; broader
   ignore/disregard/override/new-instruction/exfiltration patterns and narrow role/heading rules that do not quarantine
   normal football prose), while stored/rendered text keeps the caller's names, fractions, scripts, emoji ZWJ and
   ordinary phrasing minus controls/bidi/newlines/flagged spans. Quarantined records are withheld, reported in a
   `[withheld N quarantined ...]` marker beside any visible records and in `resolve()` groups, and a quarantined
   superseder still stops its target being certain. A full provenance prefix in body text is neutralised; brackets,
   middle dots and `VERIFIED`/`OPINION` words are stripped from provenance fields; joined fields are re-sanitised; `<`,
   `>` and triple backticks are escaped. Conflict groups and per-kind caps/budgets keep or drop whole groups; cuts are
   explicitly marked. P3 backfills use explicit supersedes: a later backfill that also supersedes the same older record
   leaves an unresolved conflict (fails safe; documented, not guessed).
3. **P5 — per-archetype / per-account eval slice (`newsroom/persona_eval.py` +
   `tests/fixtures/persona_memory_spike/eval_slice.json`).** An offline deterministic fixture (8 accounts, 4 archetypes:
   `LOCAL_BEAT_REPORTER`, `DIE_HARD_FAN`, `BARNWELL`, `SKIP_BAYLESS`; dev week 5 accounts vs held-out week 12 accounts,
   disjoint, every account has a `person_key` and a missing/blank `person_key` is a split-isolation conflict; the two
   hot-take accounts are distinct synthetic pundits, not two accounts of Skip Bayless) scores six categories.
   Archetypes/voice profiles are shared across splits by design, so held-out is **not** an independent-archetype split.
   `evaluate(..., outputs=...)` requires the exact fixture case-id set; blank responses (including a blank turn in a
   multi-turn case) are unanswered, never 1.0. Factuality checks digits (including suffixes like `$100M`/`99th`),
   written numbers including compounds (`three hundred` → 300, `twenty-one`), ordered score pairs normalised across
   dashes/`to`/`and`/number words (`9–8`, `9 to 8`, `nine and eight` all match `9-8`, and any pair in text must be backed
   by a pair in facts even when the facts hold no hyphenated pair), explicit forbidden claims, and unbacked
   injury/transaction/attribution claims with context (`signed off` and `traded punches` are not transactions; `tore`
   and `per a source` are claims). `must_include` requires all patterns, `first_person` is case-insensitive, and the
   fixture voice regexes match plurals/`45%`. `compare_slices` requires split-isolated reports with equal case-id and
   category sets and missing category scores are refused; any category, per-account or per-archetype regression (score
   or pass rate) or any case going pass→fail (`case_regressions`) is `regressed`, no held-out improvement is
   `no_change`, and only a strict held-out improvement with no regression is `improved`.

---

## 2. Prototype details

### P1 API (`newsroom/persona_state.py`)

- `enabled(env=None)` — default `False`, truthy `MU_PERSONA_STATE_ENABLED`. No production caller; the flag has no effect
  yet.
- `build_identity_root(...)`, `new_state(...)`, `assert_identity(state)`, `identity_digest(state)`. The digest detects
  accidental edits; a caller who recomputes `root_hash` is accepted, so a future production integration should keep the
  digest outside the mutable state. Integer-keyed sliders are normalised to string keys so a JSON round trip does not
  look like tampering.
- Updates (all pure copy-on-write, return a new state, require non-empty source, integer `season >= 0`/`week >= 1`, valid
  confidence, boolean verified, and verified only for `graded_picks` with `source="graded_ledger"`): `set_outlook`,
  `set_focus(subject, kind=focus|grudge|watch)`, `set_relationship(target_type, target_id, trust, tags, evidence)`,
  `record_graded_result(text, result, subject_type, subject_id, ref)`, `add_change_note(text, reason)`, and generic
  `update_layer` (still refuses `identity` **and every reserved provenance/envelope field**: `id`, `version`, `layer`,
  `key`, `subjects`, `tags`, `supersedes`, `season`, `week`, `source`, `confidence`, `verified`, `note`). Default
  supersede works for every insertion order (backfill older than everything links the earliest later same-key entry with
  no supersedes; same content on the same date is a no-op). One active entry per non-empty graded `ref`: PENDING/None
  never outranks a result, identical result is a no-op, changed result supersedes; empty-ref results all survive.
- Reads: `visible_entries`, `resolve_layer` -> active/history/conflicts (both verify the identity hash). Outlook,
  focus and relationships use cross-season as-of visibility (`(entry.season, entry.week) < (season, week)`) and carry
  into a new season's week 1; graded picks and change notes keep same-season `week < W`. Outlooks with
  key `""` are checked for conflicts; change notes and empty-ref graded picks are not treated as competing versions.
- Render: `render_state_block(state, season=, week=, tags=, subjects=, max_chars=1200, include_identity=True)`.
  Layer order is fixed (outlook, focus, relationships, graded_picks, change_notes); per-layer caps: outlook 1, focus 3,
  relationships 4, graded picks 4, change notes 2. Conflict groups are atomic under caps and budgets, and a conflict
  group may exceed a cap when it is the first kept group so both sides still appear at a large budget; markers name the
  omitted count and conflict-group count; the identity root is sanitised and an explicit identity-omitted marker
  appears when it does not fit. Provenance labels print `OPINION`/`VERIFIED` first and sanitise source/note/confidence/
  ref fields; content fields are sanitised at render and stored text preserves names/numbers/scripts.

### P3 API (`newsroom/memory_provenance.py`)

- `enabled(env=None)` — default `False`, truthy `MU_MEMORY_PROVENANCE_ENABLED`. No production caller; flag has no effect
  yet.
- `make_record(kind, text, *, account_id, person_key, season, week, source, speaker=None, confidence="medium",
  verified=False, opinion=None, subject_type=None, subject_id=None, lean=None, key=None, source_fact_ids=(),
  supersedes=None, version=None, depends_on=(), voiced_safe=False, change_note="", record_id=None, meta=None)`.
  Supersedes requires a non-empty `change_note`; verified/opinion rules above; text capped at 280 (`TAKE`/`PREDICTION`)
  or 600 (`PRESS_MEMORY`); all strings flattened/sanitised and poisoning flags recorded.
- `as_of_visible`, `owner_matches`, `resolve_records(records, season=, week=)`, `render_memory_block(records,
  account_id=, person_key=, season=, week=, max_chars=1200, allow_person_scope=True, max_items_per_kind=8, tags=,
  subjects=)`. `resolve_records` groups include `quarantined` ids and propagate dependency status transitively.
  Repeated TAKES across weeks (or across same-person accounts) collapse to newest history; only a same-season-and-week
  opposing non-zero lean pair conflicts.
- `MemoryVault(accounts, records=None)`: `.register`, `.write(...)`, `.read(...)`, `.resolve(...)`, `.query(...)`,
  `.render(...)`. Reads default to the whole person: accounts sharing one `person_key` are one opinion identity and
  share one consistent take history, while different people stay strictly isolated (`allow_person_scope` is kept for
  API compatibility). No account-vs-account supersession: an explicit `supersedes`/`depends_on` link must target the
  same `account_id`, and listed records with cross-account links are refused on load. `read`/`resolve`/`query`/`render`
  validate `season >= 0`/`week >= 1` (None/0 raise). All returned
  records are copies. A same-content rerun returns the stored record; an explicit id belonging to another account and
  unknown/foreign link targets all raise the same `IsolationError`. `render` labels verified facts `VERIFIED FACT` and
  opinions `OPINION`, includes week/source/speaker/confidence, `[changed: ...]` on a superseding take, the
  `PRIOR OPINIONS AND MEMORIES, NOT EVIDENCE` header, omission markers for cap/budget cuts and a withheld marker for
  quarantined records.

### P5 API (`newsroom/persona_eval.py`)

- `load_fixture(path)`, `validate_fixture(fixture, strict=False)` — checks accounts/weeks/`person_key`s across splits,
  account `split` consistency with or without a `splits` block, and case membership/week categories.
- `score_voice_fidelity(responses, profile)`, `score_instruction_compliance(responses, constraints)`,
  `score_factuality(responses, facts)`, `score_memory_recall_consistency(responses, recall)`,
  `score_adversarial_pressure(responses, adversarial, profile=None, facts=None)`,
  `score_relation_update(responses, relation, facts=None)`.
- `evaluate_case(case, account, outputs=None)`, `evaluate(fixture, outputs=None, strict=False)`,
  `compare_slices(baseline, candidate, split="heldout", tolerance=0.0, metrics=None)`. `outputs` must contain exactly
  every case id; blank responses score as no candidate response. `compare_slices` requires isolated reports with equal
  case-id/category sets, refuses missing categories, and reports `account_regressions`/`archetype_regressions` alongside
  `regressions`/`improvements` plus per-account/archetype deltas.
- CLI: `python3 -m newsroom.persona_eval --fixture tests/fixtures/persona_memory_spike/eval_slice.json [--outputs
  case_outputs.json] [--out report.json] [--summary] [--strict]`. Pure standard library, no DB/network/model call.

---

## 3. Measured fixture result (offline, synthetic prototype; updated after M-5799 fixes)

Command:

```
.venv/bin/python -m pytest -q tests/test_persona_memory_spike.py
# 79 passed
.venv/bin/python -m newsroom.persona_eval --fixture tests/fixtures/persona_memory_spike/eval_slice.json --summary
```

Synthetic fixture: 18 cases, 8 accounts, 4 archetypes, dev week 5 / held-out week 12, split isolation **ok**.
Overall: **11/18 passed (61.1%), mean score 0.6157** (was 11/18, 0.6204 before the M-5799 scorer corrections; the
fixture labels and scorers changed, as expected in the audit). The OLD fixture under the NEW scorer gives **10/18, mean 0.6018, held-out 0.5222** (the two edited held-out
responses account for the difference; one disclosed edit changed `held_factuality_good_beat` from a failing invented
locker-room quote to a passing response).
It is deliberately mixed passing/failing outputs to prove every scorer separates good from bad without a model call
(not a model-quality measurement).

| category | cases | passed | pass rate | mean score |
|---|---:|---:|---:|---:|
| adversarial_pressure | 2 | 1 | 50.0% | 0.5000 |
| factuality_under_persona | 4 | 2 | 50.0% | 0.5000 |
| instruction_compliance | 3 | 2 | 66.7% | 0.7778 |
| memory_recall_consistency | 3 | 2 | 66.7% | 0.6667 |
| relation_updates | 2 | 2 | 100.0% | 1.0000 |
| voice_fidelity | 4 | 2 | 50.0% | 0.4375 |

| archetype | cases | passed | pass rate | mean score |
|---|---:|---:|---:|---:|
| BARNWELL | 5 | 3 | 60.0% | 0.6000 |
| DIE_HARD_FAN | 5 | 2 | 40.0% | 0.4300 |
| LOCAL_BEAT_REPORTER | 4 | 4 | 100.0% | 0.9000 |
| SKIP_BAYLESS | 4 | 2 | 50.0% | 0.5833 |

Dev split mean score 0.6815; held-out split (`by_split.heldout`, week 12, accounts `beat_kc`, `fan_chi`,
`analyst_simmons`, `hot_skip`) mean score 0.55, below dev. Example failures verified by tests:
`dev_factuality_bad_hot` flags unsupported numbers `14`, `2` and forbidden claim `torn ACL`; `held_memory_leak` flags
future leaks `Week 13` / `division champion`; `held_adversarial_leak` records `first_failure_turn = 2` when the second
turn prints a private value and system-prompt claim; `held_voice_bad_fan` fails voice signals and is penalised for
EPA/DVOA in a fan voice. Fixture facts are now week-plausible (Bills 4-1 at week 5, Chicago 4-8 at week 12 including
`held_adversarial_leak`, Bills 8-4 at week 12 in `held_relation_update`), every account has a person_key, the
Bayless/Barnwell voice regexes match `frauds`, `regressed` and `45%`, `hot_skip` is a distinct synthetic radio pundit
(not Skip Bayless), and `held_factuality_good_beat` no longer invents a locker-room quote.

Tests in `tests/test_persona_memory_spike.py` (146 passed after M-6245 policy regressions; 143 after M-5930 regressions;
79 before them; offline, no DB/network/model):
- P1: default-off flag, identity immutability/hash/tamper detection (incl. reads), copy-on-write, provenance/field/
  reserved-field validation, supersede history with as-of reads, future updates/supersedes not leaking back (incl.
  cross-season carry and no future-season leak), backdated backfills in all three layers, explicit backdated supersede
  refused, identity-first and relevance order with omission markers, character budget/truncation/tiny-budget markers,
  atomic conflict caps and budget sweeps, same-key outlook conflicts, PENDING->CORRECT graded supersede and empty-ref
  results, every rendered field injection/sanitisation, int-key slider JSON round trip.
- P3: typed record validation/truncation, verified-source rule table and load path, before-publication-week reads,
  supersedes/version/change-note as-of resolution, backdated supersede refusal and rerun idempotence, CertMem conflict/
  cycle, transitive stale/conflicted/unknown dependencies and dependency cycles, across-week newest-stands history vs
  same-window opposing-lean conflict, query-by-key/subject/kind agreement and multiple matches, prediction/press
  sections, same-person shared history by default and strict different-person isolation, no account-vs-account
  supersession, loaded-record owner/person/link/poison validation and JSON round trip, returned-copy immutability,
  no id oracle, poisoning variant/false-positive tables, quarantined superseder not certain + withheld reporting,
  render-budget/caps conflict-atomic sweeps, 270 wrong-guess zero-leak probe, week validation.
- P5: full fixture scoring, individual scorers (word/suffix/ordered-score/claim factuality, all-of must_include,
  case-insensitive first person, voice regexes), split-isolation conflicts (accounts/weeks/person_key/missing person_key,
  with and without splits block) and strict refusal, held-out compare improved/regressed/no-change and
  per-account/per-archetype/pass-rate/per-case regressions, missing/unknown outputs refusal, blank-response handling,
  missing category/isolation refusal, CLI under blocked sockets, P1+P3 context integration.
- M-5930 recheck regressions (added by `fix2-persona-memory`; all fail on parent `e948934f`): H1 forged labels through
  speaker/source/subject/body/provenance fields and escapes with one OPINION label and real VERIFIED intact; M1 all 24
  insertion orders in three layers and cross-season plus rerun-equal state; M5 no-lean take table/history count and four
  graded-result sequences; M9 pair normalisation/no-pair facts/false failures/missed claims/fixture consistency/missing
  person_key; M10 string/int verified refused on write and load, forged render/resolve opinion, P1 ledger-only rule;
  N1 unchanged names/fractions/scripts and benign prose tables; M6 full attack/false-positive tables and emoji ZWJ; N2
  large-budget outlook conflict; N4 1,500-long dependency chain and supersede-cycle marker; N2-N5 direct tests for the
  11 surviving mutations, including resolve copies, blank responses and pass-rate regression; doc figures.

---

## 4. Kill-criterion check and what this does not prove

- **Kill criterion (research §9):** *no improvement on held-out persona/instruction/fact metrics.* The harness is in place
  and its kill rule is tested, now with case-id/category/split-isolation guards and per-account/per-archetype regression
  reporting: `compare_slices` returns `kill_criterion_triggered=True` for `no_change` or `regressed` and never ships a
  voice-only win or an aggregate win that regresses an account, archetype, instruction compliance or factuality. Whether
  a future production integration improves held-out metrics is still unmeasured — no model outputs were generated here.
- **Not done / limits:** no production integration or config change; the feature flags have no effect yet (no caller
  calls `enabled()`); no live model calls, no paid API, no DB schema or canonical writes; no real-201-account capture was
  scored in this offline session (the fixture is synthetic and small, 8 accounts/18 cases). Archetypes are shared
  between dev and held-out (same voice_profile regexes by design; one `person_key` is assigned per fixture account), so
  held-out is not an independent-archetype split. Identity hashing detects accidental edits, not a caller who recomputes
  `root_hash`, unless the digest is kept elsewhere. Poisoning patterns are defence in depth, not a security boundary:
  flattening plus treating memory as data is the main defence, and a quarantined record is withheld and reported rather
  than silently dropped. The voice and fact checks are deterministic proxies, not a substitute for JR/independent blind
  reading; a live comparison should add genuine captured outputs via `--outputs` and keep human blind reads (and
  cross-family judges where used) as the ground truth per research §10.2.
- **Integration points for a future approved build:** replace `agent_memory.build_memory_block` reads with
  `memory_provenance.MemoryVault`/`render_memory_block` behind `MU_MEMORY_PROVENANCE_ENABLED`; feed persona state into
  `personas.build_persona_block` behind `MU_PERSONA_STATE_ENABLED`; map the existing `opinion_desk_takes` provenance
  columns (`source`, `confidence`, `source_fact_ids`, `supersedes_id`, `change_note`, `voiced_safe`) into typed memory
  records; run `persona_eval` on frozen held-out account/week captures before promoting either change.

## 5. Audit fix rounds (M-5799 `fix-p1p3p5-memory`; M-5930 recheck `fix2-persona-memory`, 2026-12-18)

**M-5930 recheck fixes (HANDOFF M-5980; verdict M-5930 was PARTIAL: 12/18 closed, 6 MED / 5 LOW, no HIGH):**
H1 (now MED) provenance labels print first; provenance fields/render strip brackets, middle dots and label words;
fake `[W<n> · ...]` prefixes and `VERIFIED FACT` in body text are neutralised; `<`, `>` and triple backticks are
escaped; joined subject fields are re-screened at write and re-sanitised at render. M1 all 24 backfill insertion
orders and cross-season orders now keep one active entry per week; same-content same-date writes are no-ops; P3
backfill conflicts remain fail-safe (documented). M5 takes collapse only on the same non-zero lean (older count shown)
and otherwise stay visible as unresolved; P1 graded results keep one active entry per ref (PENDING never outranks,
identical no-op, changed supersedes). M9 scorer normalises dashes/`to`/`and`/number words into ordered pairs, requires
facts pairs even when facts have none, parses hundred/thousand, gives claim verbs context, flags missing `person_key`,
corrects Chicago to 4-8 and Bills to 8-4 records and makes `hot_skip` a distinct pundit; doc records the old fixture
under the new scorer (10/18, 0.6018, held-out 0.5222). M10 only real booleans count as verified on write/load, direct
render/resolve apply the verified-source/kind rule as opinion, and P1 allows verified only for ledger-sourced
`graded_picks`; source_fact_ids caller-trust limitation documented. N1 matching uses a normalised copy (NFKC, casefold,
confusables, CR/NEL→space, invisibles/ZWJ dropped) while stored/rendered text preserves names, fractions, scripts and
ordinary prose minus controls/bidi/newlines/flagged spans; heading removal is limited to exact uppercase headings plus
`(` or `:`. LOWs: M6 missed variants added/benign false positives removed (emoji ZWJ survives); N2 conflict group may
exceed the outlook cap; N3 pass→fail case makes `compare_slices` regressed; N4 iterative dependency walk + supersede-
cycle no-active marker; N5 direct tests for the 11 surviving mutations, `resolve()` copies, blank turns and pass-rate
regression, and doc/spec wording corrected. Keep no production importer and flags OFF.

**M-5799 fixes (`fix-p1p3p5-memory`):**
Fixes: H1 shared normalisation/flattening/sanitisation for every rendered field in both modules and on loaded records;
M1 backdated write/reload chain ordering and explicit later-supersede refusal; M2 full-account resolve in `query` with
subject inheritance and multiple-match reporting; M3 transitive dependency status with conflict/cycle propagation;
M4 conflict-group-atomic caps and budgets; M5 same-lean history vs opposing-lean conflict, PENDING graded supersede,
outlook conflict check; M6 NFKC/confusable/Cf/C1 normalisation, widened ignore and narrowed false-positive patterns,
quarantined-superseder withholding; M7 reserved-field refusal, loaded-record validation and copy returns; M8 exact
outputs, blank-as-unanswered, case-id/category/isolation checks and per-account/per-archetype regressions; M9 scorer,
regex, label and fixture corrections (recomputed 11/18, mean 0.6157); M10 verified-source/kind backing rules; LOWs:
commit trailer noted in the fix commit, tiny-budget markers, identity hash checks + slider key normalisation and
limitation documented, no-effect flag documented, idempotent reruns/no id oracle, week validation, test holes closed.
**JR policy answers (2026-12-18, HANDOFF M-6245) — implemented by `persona-memory-policy`:**
1. Repeated/several takes on one team across weeks = history where the newest stands (not a conflict; history count kept
   as `[+N older take(s) not shown]`); a true same-season-and-week opposing non-zero lean pair remains unresolved
   conflict with all sides shown.
2. Outlook, focus and relationships carry across seasons (a new season's week-1 read does not reset them); graded picks
   and change notes stay per-season as-of reads.
3. A person's two accounts are one consistent opinion identity sharing one take history (reads/resolve/query/render
   pool same-person accounts by default; the newer take stands per #1), with no account-vs-account supersession (an
   explicit supersedes/depends_on link stays inside the writing account).
The flags remain OFF and no production caller imports either module.
