# T-13 Groundedness Audit — Invented Quotes, Quote Provenance and the Fact Gate

**Date:** 2026-12-17
**Session:** `t13-groundedness` (`deepseek-v4.1-flash`, builder), HANDOFF M-5367 under JR's 2026-12-16 decision "lets also do T-13".
**Scope:** offline audit, design and implementation. No PC/Madden/save/DB writes, no paid API or live model call.
**Status:** audit and deterministic gate landed; **G1 deterministic expansion (scores/results, stat lines, standings/awards, injury status, transaction terms) landed 2026-12-17 (writing-frontier Spike 1, M-5645, §3.5)**; **one editorial decision for JR remains open** (invented quotes under real names in voiced media, §5).

---

## 1. The rule today: what may be invented and what must be true

Sources: `PROJECT_SPEC.md` §7.3 ("Invented detail vs. data", §7.3 line 2714), `docs/EDITORIAL_MATRIX.md` ("Roster Moves & Contracts"), `docs/done/V3_DOSSIER_EVALUATION.md` (:151, JR's editorial rule), `docs/done/PRESS_CONFERENCE_PLAN.md` (S3, D0, D3, D9), `docs/reference/VOICE_AGENTS_FEASIBILITY.md` §3.4, `TRADEOFF_REGISTER.md` T-13, and the prompt builders in `newsroom/swarm_dispatcher.py`.

**Free to invent (creative texture, JR's rule):**

- Quotes, private reporting access, scenes, dialogue and unrecorded plays wherever canonical data leaves room.
- Snaps between recorded scores, play calls, pressure/coverage in words, blocks, drops, sideline/crowd scenes, and quotes — provided they fit the game script and box score.
- Anonymous colour: an "NFC executive", "rival scout", "league source" or front-office reaction (Sando's signature quote format).
- For roster moves/contracts: negotiation colour, motives, locker-room reaction, unnamed unpriced interest; a reason for a cut that does not contradict data.
- Quotes for coordinators, players and team captains (including invented ones under the current rule).

**Must never be contradicted or invented (canonical data):**

- Scores, quarter scoring sequences, scoring plays and their order, lead changes, game scripts (§2.14).
- Season/game/career stats, records, rankings, standings, awards, awards races, draft facts and prospects.
- Identities: who a player is, his position, team, status (rookie/veteran by the shared season-aware rookie rule), role, and who a team's head coach/GM is.
- Chronology: season, week, year, "last season", what happened in what order; no future facts.
- Injuries, transactions/moves, contract terms, cap figures, trade rumors (a rumor is never reported as done), and legal contract facts (never invented even when untracked: guaranteed money, incentives, option years).
- Madden/OVR ratings in published text; internal metric symbols and formulas.

**Press conferences — transcript-only head-coach quotes (already in force):**

- Every writer prompt carries `HEAD-COACH QUOTING RULE`: a head coach is quoted only from his press conference transcript, word for word (`press_conference` in the brief or `get_press_conference`); if there is none, do not put words in his mouth. Coordinators, players and team captains may be quoted as before.
- `newsroom/press_room.brief_block` gives the beat brief only the settled CLOSED presser strictly before the publication week; `declined_note` says the coach did not take questions; `get_press_conference` includes only on-record answers (off-record turns and their questions are omitted, `newsroom/press_room.py`).
- National writers are not offered `get_press_conference` and write before the week's pressers.
- The press-room line checker (`newsroom/press_facts.py::check_line`) guards the transcript generation itself (numbers, names, streaks, events); it is untouched by this work.

---

## 2. What the old gate caught and what it missed

**What existed before this change:**

1. The format/structural audit (`docs/done/V3_DOSSIER_EVALUATION.md`:45, :71) checks H1/excerpt shape, clichés, internal symbols and counts. **It cannot detect wrong records/scores, misidentified players, invented quotes, unsupported tactics, chronology or award errors.** Its pass means structural compliance only.
2. The write-time LLM fact gate (`newsroom/fact_gate.py`) sends the article, assignment and every writer tool result (up to `EVIDENCE_LIMIT` 400,000 chars, marked if cut) to a Go checker and records SUPPORTED / CONTRADICTED / UNSUPPORTED claims. Its rubric ran three passes before numbers: every named person's team/role, status words via `engines/rookie_rule.py`, and game results as `(winner, loser, score)`. It has a per-game-average guard (`apply_per_game_guard`), one malformed-answer repair retry (`judge`), one fact rewrite (`rewrite_prompt` + re-check, keeping the better version), fail-open skip on any checker outage, and additive payload fields (`claims`, `claims_first`, `guarded`, `attempts`, `truncated`/`truncation`). `tools/article_factcheck.py` imports the same rubric/parser/guard.
3. The head-coach transcript-only rule existed in prompts and in press-tool filtering, but **not as a deterministic gate** on the written article.

**Concrete blind spots found (all synthetic examples; the class is documented from `V3_DOSSIER_EVALUATION.md` and `FACT_GATE_FLAG_TRIAGE_2026-11-13.md`):**

| Class | Example the old gate could miss | Why |
|---|---|---|
| **Invented head-coach quote** | `Head coach Dave Canales said, "We are going to score forty points."` when his transcript says nothing of the sort, or no transcript exists | Rule was prompt-only; the LLM rubric had no transcript-only pass; a fluent invented quote could be judged SUPPORTED/UNSUPPORTED or skipped, and was never recorded as prose provenance |
| **Fabricated quote attributed to a named player/coordinator** | `Bryce Young said, "We are going to win the division."` — legal texture under T-13, but indistinguishable in storage from a verified quote | No structured provenance or voiced-safe marking; if voiced later, invented words under a real name become the risk (VOICE_AGENTS_FEASIBILITY §3.4) |
| **Wrong record value** | `… the single-season receiving touchdown record of 30` when the record book's reconciled value is 29 | No deterministic record claim check; a checker could accept a stale `book_value` 34 or miss the claim among numbers; D2's reconciliation was only in the tool output |
| **Wrong record holder / season** | `Bryce Young's … record` when the holder is Trey Davis; or "set in 2033" when the row's season is 2035 | Chronology and record identity were not rubric passes; the old rubric did not direct the checker at the record book |
| **Misidentified player/coach** | "Chicago Bears quarterback Bryce Young" or "Carolina Panthers head coach Marcus Whitfield" when the tool evidence says CAR QB Bryce Young and CAR head coach Dave Canales | Only the LLM's generic person/role pass; no deterministic check against the identity rows the tools returned; absence/partial evidence also made the LLM heuristic noisy |
| **Chronology** | Record season, "last season", week/year mismatches | Only press-memory D32 had a rule; writer articles relied on the LLM rubric; deterministic checks were only per-game |
| **Quote provenance for voiced media** | No per-quote manifest saying which quotes are verbatim evidence and which are invented texture | T-13 revisit: voice synthesis makes "what is said" the remaining risk; nothing labelled quotes for a voiced path |

`FACT_GATE_FLAG_TRIAGE_2026-11-13.md` also documents real gate errors (wrong swapped team per-game line, invented-person rule false positives, record/metric source conflicts). D2 made the season line own the record; the 2026-12-17 `T-13` work closes the deterministic gap around quotes, explicit records and present-tense identities while leaving the LLM gate to judge free-form claims.

---

## 3. What was built

### 3.1 `newsroom/groundedness.py` — deterministic groundedness layer

Pure, offline, fail-open (malformed evidence or an undecidable claim never raises or becomes a contradiction by absence).

**Quote provenance (`extract_quotes`, `analyze_quotes`)**

- Extracts double-quoted (straight/curly) and single-quoted (curly; bounded straight) speech spans of at least 2 words / 8 chars.
- Resolves a speaker from the touching attribution clause: reporting verbs (`said`, `told`, `added`, …), `according to`, `Name:`, role phrases, `Coach Name`, or a unique surname resolved against evidence people (a surname shared by two people stays ambiguous and unsafe); falls back to anonymous/generic roles or `unattributed` (a title or scare quote is not speech).
- Recognises head coaches from the prompt role phrase (`head coach`, `Coach`, `HC`, `the coach` — not `assistant/defensive/offensive coach`, not `a coach`) **and** from evidence (`head_coach`, press `subject`, `get_coach_profile` `"coach"` rows, press blocks headers, declined notes).
- Keeps each transcript source speaker-attributed: every approved answer/opening from the brief `press_conference.exchanges` or a `get_press_conference` tool block (`A:`/`OPENING:` lines under its block header subject) is stored with its own subject. Reporter questions and header-less (ambiguous) blocks are never transcript evidence.
- Classifies every quote against the writer's evidence:
  - `transcript` — verbatim (normalised for case, curly quotes, apostrophes, punctuation, source punctuation, ellipses as ordered segments, each segment matched at whole-token boundaries in order within ONE answer/opening) in a press-conference transcript attributed to **this** speaker. `verified: true`, `voiced_safe: true`. Another coach's transcript, a truncated word ("bet" for "better"), or an ellipsis spanning two answers/opening never matches.
  - `evidence_backed` — a named non-coach quote found verbatim in speaker-specific supporting evidence: text owned by a JSON object naming that speaker, or an unowned evidence chunk that names the speaker (e.g. a stored GM rationale or supplied quote). Another speaker's transcript/tool text never counts merely because the words occur somewhere. `verified: true`, `voiced_safe: true`.
  - `invented_named` — attributed to a named non-coach and not verbatim in that speaker's supporting evidence. **Allowed texture under T-13**, no contradiction by default; `voiced_safe: false`.
  - `anonymous_texture` — unnamed executive/scout/source/role or generic coordinator/player/captain. Allowed texture; `voiced_safe` true only if it happens to be verbatim in unowned evidence.
  - `invented_head_coach` — attributed to a head coach and **not** verbatim in a transcript attributed to him (unsupported coach, generic "the head coach", declined coach, or wrong speaker's transcript included). **Hard CONTRADICTED finding** (`category: quote_provenance`, `check: head_coach_quote`), one per unsupported coach quote, even if the words appear in some other tool result or another coach's transcript. Triggers the existing fact-gate rewrite/flag path.
  - `unattributed` — no attribution found (titles, rhetorical quotes).
- Optional strict mode for a future editorial ruling: `strict_named=True` or env `GROUNDED_STRICT_NAMED_QUOTES=1` promotes `invented_named` to a CONTRADICTED `named_quote_strict` finding. Default is off so the current T-13 texture rule is unchanged.
- `quote_manifest(article, evidence)` returns `safe` / `unsafe` / `all` / `voiced_media_ok`: only evidence-backed/transcript quotations are safe for synthetic speech by default. It is a helper for a future voiced path; nothing in the article path calls it today, and the manifest is not an authorization for speech (JR's voiced-media call stays open).

**Audit M-5472 fix (2026-12-17, `fix-t13-grounded`):** speaker attribution and whole-token matching: returned forensic JSON subjects/tool blocks/declined-plus-other-presser/reporter-question/wrong-player probes now yield zero safe quotes, unsupported coaches each produce one `head_coach_quote`, a wrong named player is `invented_named` with no default prose contradiction and one `named_quote_strict` only when enabled, and a clean LLM checker still triggers a single rewrite through the fact gate while the saved provenance describes the retained draft.

**Identity checks (`analyze_identity`)**

- Builds an identity index from structured JSON evidence and press text: player `name`/`player_name`/`full_name` + `team`/`team_abbr` + `position`; head coaches from `head_coach`, `get_coach_profile` `"coach"`+`"team"`, press subjects and headers; `press_conference_note`.
- Finds present-tense role/team assertions in prose (`Team quarterback Name`, `role Name of the Team`, `Name, the Team's role`, `Team's head coach Name`, plus role-only `quarterback Name`) and flags a deterministic CONTRADICTED when the evidence positively gives a different position/role, a different team (when the evidence gives one current team), or a different head coach for that team. Historical markers (`former`, `previously`, `last season`, `in 20xx`, `traded`, `played for`, …) skip the check; absence from evidence never contradicts.

**Record checks (`analyze_records`)**

- Parses `get_record_book`-shaped JSON rows (`holder`, `value`, `season`, label/category; ignores ranked top-10 rows `rank > 1`; `value` is the reconciled mark and a stale `book_value` is **not** accepted).
- Checks explicit record sentences (skip modals/predictions/questions): a `record of/with/at N` value, a possessive/`holds`/`held by` holder, and a record season/year. Category tokens are canonicalised (`touchdowns` → `td`, `yards` → `yd`, etc.) with season/game/career scope. A mismatch is CONTRADICTED (`category: record`, checks `record_value`, `record_holder`, `record_season`).

**`analyze(article, evidence, strict_named=None)`** returns `{quotes, issues, summary}`. `summary` has `quotes_total`, `by_provenance`, `voiced_safe_quotes`, `issues`, `issues_by_check`.

### 3.2 Fact-gate integration (`newsroom/fact_gate.py`)

- Rubric now adds three passes after the original three: **quotations** (head coach only verbatim transcript; named non-coach invented quote is texture unless it contradicts a fact; anonymous texture legal), **records** (holder/value/season must match the reconciled record book; stale `book_value` is not the mark), **identity and chronology** (team/position/role/award/season; never infer from absence).
- `check()` runs the deterministic analysis after the LLM answer + `apply_per_game_guard` and merges its findings into `claims` (`merge_grounding_findings`); a finding the checker already caught with the same quote/claim is not double-counted and is tagged `already_claimed` in `grounding.issues`; `counts`/`ok` include deterministic contradictions.
- `check()` result is additive: `quote_provenance` and `grounding` (`issues`, `summary`). Its skipped shape is unchanged (`_skipped` exact shape preserved), and a deterministic-analysis failure is swallowed fail-open.
- `rewrite_prompt()` keeps the generic instruction and adds one quote-specific sentence plus `[quote_provenance]` category tag when the contradicted list includes a quote-provenance finding; existing generic prompts are byte-identical.
- `tools/article_factcheck.py` applies the same deterministic findings and stores `quote_provenance` + `grounding` in `veracity.jsonl` rows (offline audit parity).

### 3.3 Dispatcher, payload and writer prompt

- `SwarmDispatcher._apply_fact_gate` keeps the first and kept versions' `quote_provenance` / `grounding`; an adopted rewrite updates both from the second check; the stored `news_feed.fact_gate` payload gains additive `quote_provenance` and `grounding` fields (never article text; existing fields unchanged). `claims`, `claims_first`, `guarded`, `attempts`, `truncated`/`truncation`, `rewritten`, `rewrite_attempted`, `contradicted_kept`, `contradicted_discarded` are untouched.
- All existing guards stay: one rewrite + one re-check, structured-article validation rejection, preamble stripping, schema-columns probe (log-only/no rewrite when columns absent), `FACT_GATE_REWRITE=0`, `MU_NO_LLM`, `FACT_GATE_ARTICLES=0`, capture-run skip, checker-client isolation, fail-open on any outage.
- Writer prompt `natural_language_rule` gets `QUOTE PROVENANCE & GROUNDEDNESS RULE`: head-coach rule absolute; named player/coordinator/captain/GM quotations may not carry facts contradicting the evidence; anonymous colour free; prefer verbatim transcript/supplied rationale; invented texture welcome where data leaves room. The existing `HEAD-COACH QUOTING RULE` lines are unchanged.
- Press rooms, `press_room`/`press_agents`/`press_facts`, `get_press_conference`, `approved_quotes` and transcript-only prompt behaviour are **not changed**.

### 3.4 Tests

- New `tests/test_quote_provenance.py` (45 tests): transcript/brief/tool parsing, curly quotes, invented head-coach quote, non-transcript evidence still failing for a coach, declined presser, named invented texture vs strict mode/env, evidence-backed quote, anonymous/unnamed/a-coach, title quote, surname resolution, quote manifest, role/team/head-coach identity mismatches, historical/absence pass, record value/stale book_value/holder/season/prediction, malformed evidence fail-open, fact-gate merge/dedup/rewrite prompt/rubric, writer prompt rule; plus the M-5472 regressions: two JSON subjects, two tool blocks, declined coach plus another's closed presser, reporter question versus answer (JSON and tool text), wrong named player and teammate-owned evidence, exact/ordered-ellipsis positives, and truncated/internal/cross-answer whole-token negatives.
- `tests/test_swarm_fact_gate.py` adds three tests: stored payload carries provenance/grounding, a deterministic quote finding triggers the existing rewrite path with the adopted provenance kept, and a clean mock checker still triggers one rewrite while the saved provenance describes the retained draft.
- Targeted run: `tests/test_press_wiring.py`, `tests/test_writer_config.py`, `tests/test_swarm_capture.py`, `tests/test_fact_gate.py`, `tests/test_swarm_fact_gate.py`, `tests/test_article_factcheck.py`, `tests/test_quote_provenance.py` — **211 passed** (offline, `-m "not integration"`).

### 3.5 G1 deterministic groundedness expansion (writing-frontier Spike 1, M-5645, 2026-12-17)

Grounded in `docs/reference/WRITING_FRONTIER_RESEARCH_DEC2026.md` §4.1–4.4 and §9 (spike 1, G1): extend the zero-model-call layer to the residual recap-precision classes while keeping fail-open and explicit sentence-pattern precision. It runs inside the same `groundedness.analyze` call, so `fact_gate.check` merges its findings into `claims` and `grounding.issues`/`summary.issues_by_check` with no fact-gate schema change.

- **Robust evidence extraction.** `_parsed_json_objects` reads the assignment brief and writer tool results from both live evidence (`TOOL name(args):\n<result>` blocks) and captured comparison evidence (concatenated results after the task prompt), without letting unmatched prose braces swallow later tool JSON. Structured facts are read from the brief (`recap_slate`, `preview_slate`, `standout_performances`, `season_landscape.division_standings`, `league_transactions`, `league_trades`, beat `team_*` blocks) and tool results (`get_game_box_score`, `get_weekly_slate`, `get_team_season_schedule`, `get_season_standings`, `get_player_season_stats`, `get_player_career`, `get_team_history`, `get_coach_profile`, `get_team_injury_report`, `get_fantasy_injuries`, `get_league_transactions`, `get_player_contract`, `get_team_cap_sheet`).
- **Explicit scores/results (`category: game_result`, checks `game_score`, `game_winner`).** Two named teams in a sentence with a final-result anchor (beat/lost/won/etc.) and a score are matched to an evidence game between those teams, narrowed by an explicit `Week N` when present; a different winner or score is `CONTRADICTED`. Partial scores (lead/led/trailing/halftime/quarter/second half), W-L records (`3-5 in one-score games`, `(16-0)`), game-result sentences that also mention a record, and games absent from the evidence are never flagged. A historical `back in Week N` claim never borrows a different week's game. Box-score `matchup`, slate games and schedule `outcome` rows all feed the game index.
- **Explicit stat lines (`category: stat_line`, check `stat_value`).** Per-player patterns for passing yards/TDs/interceptions, rushing yards/TDs, receptions/receiving yards/TDs, sacks, TFL, tackles, deflections and forced fumbles/fumble recoveries are matched to the player's evidence stat rows: `get_player_season_stats.season_stats`/`postseason_stats` (scope `season`/`postseason`) and box-score `key_performances`/`defensive_performances`/`kicking` or brief `standout_performances` (scope `game`, with week/opponent when known). A scope hint is strict (`this season`/`has …`/`in N games` vs `last week`/`against Team`/`Week N`/`in the win`): a game claim is never contradicted by a season total (and vice versa), and no scope hint uses only the evidence's sole scope. Hedged/approximate/per-game claims (`under 100`, `nearly`, `about`, `averaged`, `per game`), historical/career/record sentences, and ambiguous surnames are skipped. `tackles for loss` is TFL, never also tackles; `121 INT return yds` is never parsed as 121 interceptions.
- **Explicit standings (`category: standings`, checks `team_record`, `division_leader`, `point_differential`).** Team record claims (`8-8`, `sits at 10-6`, `record to 9-7`, `(16-0)`) compare to the unique standings/schedule record for the named team; conflicting evidence rows or absence skip. Division leader/title claims (`leads the AFC East`, `locked up the NFC South`) compare to the unique standings order; point-differential claims with `plus`/`minus`/`+`/`-` compare to the unique `PF-PA` differential, attributed only to a team named before the claim (a location mention such as `in Cleveland` is not the subject). One-score-game records, game-score sentences and location-only mentions are skipped.
- **Explicit awards (`category: award`, check `award_winner`).** Winner claims for MVP/OPOY/DPOY/OROY/DROY/COTY/SBMVP/First/Second-Team All-Pro with an explicit year (or `reigning`/`defending`/`back-to-back`/`last season` inferred as `article season − 1`) compare to award rows from `career_awards`, player `awards`, team-history season `awards`, and coach-profile `coach_of_the_year`. A known different winner for the same award+season is `CONTRADICTED`; absence of a row, prediction/race/candidate wording, and generic `All-Pro` are skipped. Award/qualifier words are masked before winner-name extraction so `Back-to-back MVP George Crawford` resolves to `George Crawford`.
- **Explicit injury status (`category: injury`, checks `injury_ir`, `injury_weeks`, `injury_duration`).** Player IR claims compare to the latest injury row's `is_ir`; a `miss N weeks/games` claim compares to `weeks_remaining`; `out for the season`/`season-ending` vs `WEEK TO WEEK`, and `week to week` vs `SEASON`/IR are checked against explicit `duration`/`is_ir` fields. No injury row means fail-open.
- **Explicit transaction/contract terms (`category: transaction`, checks `transaction_terms`, `transaction_move`, `transaction_team`, `trade_team`).** Move lines (`SIGNED`/`RELEASED`/`RE_SIGNED`/`EXTENDED`/`RESTRUCTURED`) parse team, player, years, money, dead money and new-deal start; executed trade lines parse each receiver/sender player leg; `get_player_contract`/cap-sheet summaries parse length, total value and team. A claim's years/money compare with the unique applicable term; a single evidence move's type/team and an executed trade's destination/origin are checked. Money allows small prose rounding (≤0.5%), hedged `about`/`roughly` figures and rumor/talks/prediction sentences are skipped. Absence or multiple conflicting rows fail open.
- **Tests and clean-archive replay.** New `tests/test_groundedness_expansion.py` (38 tests): score/winner positives and negatives, partial/record score skips, box score/schedule evidence, week scoping, season vs game stat scope, box-score/standout stat positives, defensive INT-return parsing, hedged/per-game skips, ambiguous surnames, record/one-score/division/differential checks, award/reigning/prediction cases, IR/weeks/duration injury cases, move/contract/trade terms, rumor skips, malformed-evidence fail-open, fact-gate merge/rewrite prompt, unchanged quote/identity checks, and an optional replay test over the 18 archived comparison articles. The clean-archive replay on `verify_output/model_compare/20261112_053537/results.jsonl` (18 articles, 2,535 claim sentences; parsed 240 games, 197 stat players, 480 team-record rows, 217 award rows, 15 injury rows, 75 move lines) produced **0 G1 findings** (and 0 existing quote/identity/record findings after the role-word boundary fix). Existing targeted suites stay green: `tests/test_groundedness_expansion.py`, `tests/test_quote_provenance.py`, `tests/test_fact_gate.py`, `tests/test_article_factcheck.py`, `tests/test_swarm_fact_gate.py` — 181 passed offline.

---

## 4. Limits (what stays with the LLM gate or a human)

- Deterministic quote attribution only reads the touching clause and reporting verbs/`according to`/colon; unusual attribution shapes fall to `unattributed` (no false contradiction). Exact matching is normalized verbatim at whole-token boundaries, per segment, within one speaker-attributed answer/opening; paraphrase, truncated words and cross-answer ellipses are not a quote and remain the LLM checker's job. Ambiguous attribution (generic "the head coach", an unresolved shared surname, a header-less block) stays unsafe and never becomes verified speech; speaker-specific named evidence is limited to text attributed to that speaker or unowned text naming them.
- Identity checks are present-tense patterns over the identity rows actually in the writer's evidence. A player never retrieved is absent, not contradicted; historical references are skipped to avoid false positives. Free-form role/team claims the patterns miss stay with the rubric's passes 1/4/5/6.
- Record checks cover explicit record claims (`record of/with N`, possessive/`holds` holder, record season) and only when the evidence contains `get_record_book`-shaped rows. Other "most in the league" comparisons are LLM-judged.
- G1 score/stat/standings/award/injury/transaction checks are explicit-pattern only: they intentionally skip hedged/approximate/per-game phrasing, partial or record-shaped scores, predictions/races, historical/career comparisons, ambiguous surnames/rows, and any claim whose evidence row was not retrieved. Implicit subjects, free-form comparisons ("leads the league in sacks"), prose-paraphrased diagnose/duration wording and non-executed-trade rumor contradictions stay with the LLM rubric/human; the fail-open contract is unchanged.
- The deterministic checks are additive to the existing LLM gate and share its fail-open contract: no checker/client means the gate still returns the same `skipped` shape and never fails a write.
- Schema is unchanged: `quote_provenance` and `grounding` live inside the existing `news_feed.fact_gate` JSONB payload.

---

## 5. Open editorial decision for JR (voiced media)

**Question:** For synthetic speech or any voiced media under a real person's name, should the rule be:

- **(a) Recommended — evidence-backed only:** a real named person's voice may speak only quotes verified verbatim in the evidence (press-conference transcript for a head coach; stored rationale/supplied evidence for others). Invented quotes remain legal prose texture for unnamed/anonymous sources and non-voiced articles, but are tagged `voiced_safe: false` and never voiced under a real name. This matches `VOICE_AGENTS_FEASIBILITY.md` §3.4 ("the remaining risk is what is said, not the voice… invented quotes under a real name is the risky artefact if it leaves JR's machine").
- **(b) Allow invented named quotes in voiced media if labelled synthetic:** keep the prose texture rule for voice with an explicit synthetic/label notice.

**Implemented meanwhile (safe/clear parts):** deterministic head-coach transcript-only finding (already prompt-only before); per-quote provenance in the gate payload; `voiced_safe` flag; `quote_manifest()` safe/unsafe split; optional `GROUNDED_STRICT_NAMED_QUOTES=1` switch for strict named-quote prose if JR chooses (a) for all output. Default prose behaviour preserves T-13 texture for non-coaches.
