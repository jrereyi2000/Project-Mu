# Project Mu: Counterpart Memory Plan

**Status:** built and on main (2026-11-13), approved by JR (2026-11-13); three units, two waves.
**As built:** U1's remembered-number rows needed a second fix before they meant anything (one row per
distinct value), and `press_facts.check_line` had to learn them — so U3 took `press_facts.py` and now
accepts a score or stat quoting a remembered number (a score pair only when both are remembered). U2's
pair memory rides a new trailing `pair_history` keyword, because `history` at that layer is already the
thread's last lines. One test outside every unit's files (`tests/test_inbox_api.py`'s fake
`open_negotiation`) needed `pair_history=None`; the orchestrator added it.
**Fixed after audit (audit-cp M-1538, F1–F5, 2026-11-13):** the GM half was inert — `gm_talk.act` called the
engine with no model, so `gm_message` returned its template and the memory block was never built; the kind now
declares `ACT_LLM` and hands the inbox's model through (§2.2's writer prompt is where the block lives). The
checker's remembered numbers kept their kind, so a score cannot answer a stat phrase and neither answers a
record, and only a line pointing back at the earlier presser may quote one: the four false claims the audit
reproduced ("ran for 138 yards today", "threw for 24 touchdowns", "we won 24-17 tonight", "we're 17-1") keep
their issue. The stall sentence names the player the GM would have sent, the walk-away speaks as the GM, and
walk-aways and leaks carry the deals' `week` bound. Both memory reads sit in their own savepoint.
**Builds on:** [`AGENT_LIVELINESS_BRAINSTORM.md`](../reference/AGENT_LIVELINESS_BRAINSTORM.md) §1.2, §4 lever 1 and
§5.1 (E1/E2, both reads), [`VOICE_REGISTER_AND_FACT_GATE_PLAN.md`](../done/VOICE_REGISTER_AND_FACT_GATE_PLAN.md)
(the batch that had to land first), PROJECT_SPEC §7.14 (press), §2.17 (`gm_writer`, `gm_rationale`,
`gm_negotiation`), §2.21b (inbox).

**Goal:** the people JR talks to remember him. A GM who was fleeced in week 4 opens week 9 by naming the deal; a
coach asked about the run defence he promised to fix knows he promised it. The evidence is now measured rather
than assumed: with the history block in the prompt, JR preferred the GM reply **3–0** before the voice batch and
**3–0** again after it, and **0 of 6** explicit callbacks became **1 of 6** (then 4 of 12 across two reads).

**Delivers:**
- `engines/counterpart_memory.py` (new): `gm_history(cur, season, week, user_team, gm_team)`,
  `coach_press_history(cur, conference_id)`, `history_block(lines)` and `history_sheet_keys(kind, facts)`.
- A `memory` block and gate-legal keys in the GM talk sheet (`gm_negotiation.message_sheet`) and the prize line in
  the GM writer prompt (`gm_writer._line_prompt`).
- A `memory` block and matching sheet keys for the coach's **ANSWER** turns (`press_agents._coach_prompt`,
  `_sheet`).
- Tests that prove a callback is gate-legal and that nothing is invented.

**JR's answers:** none asked before writing; §8 lists the three decisions that change the shape, each with a
recommendation. Nothing here touches lever 4 (persistent stakes through `personality.relationships`), which JR
ruled must wait for the policy.

---

## 0. Survey

| # | Fact (file:line) | Consequence |
|---|---|---|
| S1 | The GM writer's prompt carries the card, the scene, the fixed move, the sheet and **the last three lines of the thread** (`gm_writer._line_prompt` :104-152); the inbox passes `_thread_history(limit=3)` (`engines/inbox/kinds/gm_talk.py:56`). | The counterpart sees this thread only. Nothing reads an earlier thread with the same man. |
| S2 | `message_sheet` (`gm_negotiation.py:273-285`) builds the GM's facts from the offer and counter only; `build_fact_sheet` (`gm_rationale.py:110-158`) walks `deal["assets"]`. | An earlier deal's players are not on the sheet, so naming them fails `validate_rationale`'s name check even if the prompt mentions them. |
| S3 | `press_conferences` (`id, season, week, game_id, team_id, subject_type/name, controller, status, …`) and `press_turns` (`conference_id, seq, speaker, kind, text, …`) hold every presser in the franchise database; the coach's own answers are `speaker = 'SUBJECT'`. | The coach's past pressers are queryable per team. Nothing reads them across weeks. |
| S4 | `coach_views` (`press_agents.py:1001-1008`) is the marked empty slot for the coach's own view of reporters and returns `None`; the state passed to `coach_turn` carries `sheet`, `subject`, `transcript`, `mood`. | There is an explicit place for "what this coach knows", but it is about reporters, not his own past. |
| S5 | `voice.prompt(..., rel_lines=())` (`engines/inbox/voice.py:296`) and `relationship_lines` (:257-276) are the relationships policy's slot and return `[]` today. | Counterpart memory must **not** ride in `rel_lines`: lever 4 (the policy) is separately ruled, and mixing them would smuggle it in. |
| S6 | `press_facts.check_line` validates numbers against the sheet's `numbers` list and names against `names` (`:795-815`, `_recorded_scores`, `check_names`). | A remembered score or stat must be on the sheet's `numbers`/`names` in the shape the checker reads; a summary line with a bare number is not enough (this is what E1 arm B measured). |
| S7 | `gm_trade_proposals` + `gm_trade_assets` record every past proposal, and `gm_trade_negotiations` + `gm_trade_negotiation_turns` every talk and counter. | The GM's history with a team is already in the database; the work is the reader, not new storage. |
| S8 | `engines/inbox/store.messages(cur, thread_id)` returns a thread's messages (`store.py:162`). | Past threads with the same counterpart are readable, including walk-aways and leaks. |
| S9 | E1 measured the mechanism twice: the history arm's callback passed the gate only when the earlier assets were on the sheet; in the coach cases a remembered **stat** failed until U5 taught the checker half totals and total yards. | The adapter is the unit that matters; a prompt block alone produces one callback in six. |
| S10 | The 2026-11-13 read put history **3–0 on GM replies** and 0–3 on presser openers; the post-build read put it 3–0 again on GM replies and 2–1 on openers. | Build the GM half and the coach **answer** half; do not spend on openers. |

## 1. Scope

**In:**
- A reader for a GM's history with one club: past executed deals, failed talks, walk-aways, leaks, and the last
  thread's last lines.
- A reader for a coach's own press history: his last 2–3 pressers' answers, the reporter's questions he dodged.
- The two prompt blocks and the sheet keys that make their facts gate-legal.
- One blind read through `tools/liveliness_experiment` at the end.

**Out (non-goals):**
- Owners, players and prospects (`CONTRACT`/`ROLE_TALK` expectations). No evidence either way, and the depth
  doubles; a separate plan if the GM + coach read says yes.
- Presser **openers**: measured, no gain (0–3, 2–1).
- Lever 4 (persistent stakes, grudges, the appraisal fed back). JR's ruling stands: it waits for
  `personality.relationships` with coefficients.
- A stored summary table. The first version reads the live tables; a cache is a later optimisation if the read is
  slow (it will not be: two indexed queries per turn).
- Any write to `madden_2036` (read-only archive) or a presser built from 2036 (none exist; pressers start 2026).

## 2. Design

### 2.1 `engines/counterpart_memory.py` (new, pure reads)

```python
GM_LINE_LIMIT = 3          # what the thread already gives; memory adds earlier meetings, not more of this one
COACH_PRESSERS = 3         # how far back a coach's answer may reach

def gm_history(cur, season, week, user_team, gm_team):
    """{'deals': [...], 'stalls': [...], 'walk_aways': [...], 'leaks': [...], 'lines': [str, ...]} for this pair.
    Reads gm_trade_proposals (+ assets) for EXECUTED/REJECTED/EXPIRED between the two teams before `week`,
    gm_trade_negotiations for this pair, and gm_trade_leaks for a leak by either side. `lines` is the spoken
    summary, at most four short sentences: what was dealt, what went nowhere, whether he ever walked away."""

def coach_press_history(cur, conference_id):
    """{'quotes': [{'week': n, 'text': str}], 'dodged': [str]} — the coach's own last answers from earlier
    conferences of the same team this season, newest first, and up to two questions he refused or dodged."""

def history_block(lines, heading):
    """The prompt section: heading plus one '- ' line each, or '' when there is nothing to say."""

def history_sheet_keys(kind, history, sheet):
    """`sheet` with the history's facts made gate-legal: for a GM, the earlier players appended to `assets` with
    `earlier: True` (so validate_rationale's name check passes) and the history's numbers left to the sheet walker;
    for a coach, the earlier pressers' names merged into `names` and their scores/stat totals appended to
    `numbers` as ["last_presser", "number", v]."""
```

All four functions are read-only, take a cursor, and return plain dicts. No new table, no migration.

### 2.2 Where the blocks go

- **GM talk.** `message_sheet` gains `history=None`; when the inbox passes it, the sheet carries `history` and the
  earlier assets. `gm_writer._line_prompt` renders `WHAT YOU TOLD HIM BEFORE (your history with him)` between the
  card and `SCENE` — the same insertion point E1 used, and the same wording that produced the callback.
- **Coach answer.** `press_agents._coach_prompt` renders `YOUR LAST PRESSERS` for `kind == "ANSWER"` only, after
  the profile and before the guidance; `_sheet(state)` is extended by `history_sheet_keys` when the state carries
  `memory`. The opener never gets it (S10).
- **Inbox kinds** that talk to a person (owner, reporter, contract) are deliberately untouched: out of scope, and
  `voice.prompt`'s `rel_lines` stays the relationships policy's alone (S5).

### 2.3 The readers' sources

| Question | Source | Limit |
|---|---|---|
| Did we deal before? | `gm_trade_proposals` between the pair, `status = 'EXECUTED'` | last 3, newest first |
| Did it go nowhere? | `status IN ('REJECTED','EXPIRED','STALLED')` | last 2 |
| Did he walk away? | `gm_trade_negotiations.status = 'WALKED_AWAY'` | last 1 |
| Did either of us leak it? | `gm_trade_leaks` for the talk | most recent 1 |
| What did he say last week? | `press_turns` of the coach's earlier `press_conferences`, `speaker='SUBJECT'`, `kind='ANSWER'` | 3 quotes, and 2 dodged questions (`kind='NO_COMMENT'` or a `PASS`) |

Nothing is generated or summarised by a model: the block quotes the rows. That keeps it auditable and free.

## 3. Risks and unknowns

| # | Risk | How we find out | If it goes wrong |
|---|---|---|---|
| R1 | A remembered fact is not gate-legal and the callback becomes a template (the E1 failure). | Each reader has a test that feeds a real-shaped row set through the actual prompt and asserts `validate_rationale` / `check_line` accepts a callback naming it. | Extend `history_sheet_keys` for that fact's shape; that is the whole point of the unit. |
| R2 | The block crowds the prompt or the history repeats what the thread already says. | `GM_LINE_LIMIT` and the four-line summary cap; the read measures prompt size. | Cut to two lines, or drop the least useful category (leaks). |
| R3 | The GM's line becomes a chatty recap instead of a negotiation. | The read, plus the existing `check_style` (45 words, banned filler). | Tighten the block's wording to "use it only if it fits". |
| R4 | The coach quotes himself in an opener or in a way that reads like a summary. | Answers only, 3 quotes; the echo rule already stops a repetition inside one presser. | Drop to 2 quotes. |
| R5 | Query cost per turn. | Two indexed queries (proposals by pair/season, turns by conference) on a small table. | Add an index or cache the block per (pair, week). |

**Spike first:** none needed; the 2026-11-13 experiment already ran the exact prompt shape on real 2036 and 2026
data and produced the callback. The only unknown is JR's ear, which the read answers.

## 4. Tests (synthetic, offline)

- `tests/test_counterpart_memory.py` → `gm_history` sees an executed deal, ignores another pair's, stops before the
  current week, caps at three lines, and reports a walk-away; `coach_press_history` returns the coach's own last
  answers and not the reporters' questions, caps at `COACH_PRESSERS`, and returns nothing for the first presser;
  `history_block` is empty when the history is empty.
- `tests/test_gm_negotiation.py` → `message_sheet(history=…)` carries the block and the earlier assets with
  `earlier: True`; `validate_rationale` accepts a line naming an earlier player and rejects one naming a player from
  no deal.
- `tests/test_gm_writer.py` → `_line_prompt` renders the history section when given one and omits it when not.
- `tests/test_press_agents.py` → an ANSWER prompt carries `YOUR LAST PRESSERS`, an OPENING prompt does not;
  `history_sheet_keys` makes last week's score and a quoted stat pass `check_line`, and an invented one still fails.

Run with `pytest -m "not integration" tests/test_counterpart_memory.py tests/test_gm_negotiation.py
tests/test_gm_writer.py tests/test_press_agents.py`.

## 5. Work breakdown

Shared files (orchestrator only): `PROJECT_SPEC.md`, this plan, `CLAUDE.md`.

### U1: The memory readers and their sheet keys

- **Owns:** `engines/counterpart_memory.py` (new), `tests/test_counterpart_memory.py` (new)
- **Reads:** §2 of this plan; `engines/gm_trade_engine.py` (proposal/asset shapes), `engines/inbox/store.py`,
  `newsroom/press_facts.py` (`fact_sheet` shape), the archived `press_turns` rows in any franchise database.
- **Depends on:** none
- **Done when:** the four functions return the shapes in §2.1, every query is read-only, and the tests pass on
  hand-built rows.
- **Verify:** `pytest -m "not integration" tests/test_counterpart_memory.py -q`.

### U2: The GM talk remembers the pair

- **Owns:** `engines/gm_negotiation.py`, `engines/gm_writer.py`, `engines/inbox/kinds/gm_talk.py`,
  `tests/test_gm_negotiation.py`, `tests/test_gm_writer.py`, `tests/test_inbox_kinds_gm_talk.py`
- **Depends on:** U1
- **Done when:** a GM reply prompt carries the history block when the pair has one, the earlier player is on the
  sheet with `earlier: True`, and a callback naming him passes `validate_rationale`; `steps_text` and
  `asset_label` are untouched.
- **Verify:** `pytest -m "not integration" tests/test_gm_negotiation.py tests/test_gm_writer.py
  tests/test_inbox_kinds_gm_talk.py -q`.

### U3: The coach remembers his own pressers

- **Owns:** `newsroom/press_agents.py`, `newsroom/press_room.py`, `newsroom/press_facts.py`,
  `tests/test_press_agents.py`, `tests/test_press_room.py`, `tests/test_press_facts.py`
- **Amended after U1 (orchestrator):** `press_facts.py` joins this unit. U1 found that the `last_presser`
  number rows are inert: `_CheckContext` keys `numbers` by `(stat, subject)` and `check_line` never consults that
  key, so a coach callback quoting an earlier game's score or stat still fails. The unit must collect the
  `last_presser` values into an allowed set and accept a score or stat claim whose number is one of them — the
  numbers the memory block itself gave the model — with a test that an invented number still fails.
- **Depends on:** U1
- **Done when:** an ANSWER turn's prompt carries up to three of the coach's own earlier answers and the dodged
  questions, an OPENING turn carries none, and `history_sheet_keys` makes a quoted score and a quoted stat pass
  `check_line`.
- **Verify:** `pytest -m "not integration" tests/test_press_agents.py tests/test_press_room.py -q`.

## 6. Waves

| Wave | Units | Needs merged first | Why together |
|---|---|---|---|
| 1 | U1 | — | The readers and their shapes; both later units depend on the interfaces in §2.1. |
| 2 | U2, U3 | U1 | No shared files, and each wires one surface to the same reader. |

**After the build:** `python3 -m tools.liveliness_experiment.run e1 --models go:glm-5.3-flash` and the E2 form, then
JR reads the fresh packet. Compare against the recorded baselines: callbacks 1 of 6 (single model, one call an arm),
GM preference 3–0 history, opener 0–3.

**File ownership check:**

| File | Unit |
|---|---|
| `engines/counterpart_memory.py` | U1 |
| `engines/gm_negotiation.py` | U2 |
| `engines/gm_writer.py` | U2 |
| `engines/inbox/kinds/gm_talk.py` | U2 |
| `newsroom/press_agents.py` | U3 |
| `newsroom/press_facts.py` | U3 |
| `newsroom/press_room.py` | U3 |
| `tests/test_counterpart_memory.py` | U1 |
| `tests/test_gm_negotiation.py` | U2 |
| `tests/test_gm_writer.py` | U2 |
| `tests/test_inbox_kinds_gm_talk.py` | U2 |
| `tests/test_press_agents.py` | U3 |
| `tests/test_press_facts.py` | U3 |
| `tests/test_press_room.py` | U3 |

No path appears twice.

## 7. Spec changes when built

- §7.14: the coach's ANSWER prompt carries `YOUR LAST PRESSERS` and its sheet keys; the opener does not.
- §2.17: `message_sheet(history=…)`, the earlier-assets rule for `validate_rationale`, and the history section in
  `_line_prompt`.
- §2.21b: the GM_TALK turn passes the pair's history to the writer.
- Repository Layout: new `engines/counterpart_memory.py` and `tests/test_counterpart_memory.py`.

## 8. Decisions for JR

| # | Question | Recommendation |
|---|---|---|
| Q1 | Scope for v1: GM talks and coach **answers** only, or owners/players too? | **GM + coach answers.** Those are the two the experiment measured (3–0 and 0–3 openers); owner and player expectation memory has no evidence and doubles the work. Add them as a v2 after the read. |
| Q2 | Read live from the tables each turn, or build a stored summary table? | **Read live.** Two indexed queries; no migration, no writer, and the block quotes rows rather than a summary that can drift. A cache only if a live week shows a cost. |
| Q3 | How far back does a GM's history go — last season, or all of it? | **The current season plus the last executed deal ever made between the pair.** A ten-season archive behind him is not how a man talks on the phone. |

## 9. Build log

| Unit | Wave | Branch | Worktree | Result | Merge |
|---|---|---|---|---|---|
| U1 memory readers | 1 | `u1-memory-readers` | `.claude/worktrees/u1-memory-readers` | merged; 19 tests; one follow-up for the per-value number keys | `551092a7` |
| U3 coach memory | 2 | `u3-coach-memory` | `.claude/worktrees/u3-coach-memory` | merged; 157 tests; a score pair needs both numbers remembered, and the streak branch stays out | `5f8ad79d` |
| U2 GM memory | 2 | `u2-gm-memory` | `.claude/worktrees/u2-gm-memory` | merged; 120 tests; pair memory on a trailing `pair_history`, the thread's own lines untouched | `e9315f7d` |

## 10. Acceptance check (2026-11-13, read-only on `madden_mu2026`)

The experiment harness predates the real path — its GM cases splice a hand-built block into the prompt and its
coach cases pass a `state` with no `memory` — so re-running it measures the old shape, not this build. The check
that does exercise the build, on the live franchise database:

| Surface | Result |
|---|---|
| `gm_history(cur, 2026, 4, 12, 15)` (the GB–JAX pair) | 1 stall, assets `Jourdan Lewis` + `2027 R6 (GB)`, line *"Week 3: the deal went nowhere."* |
| `coach_press_history(cur, 68)` (Canales, week 2) | 1 quote from week 1 (*"Three turnovers in a one-possession game…"*) and 1 dodged question |
| ANSWER prompt with that memory | carries `YOUR LAST PRESSERS` |
| OPENING prompt with the same state | does **not** carry it |
| `press_room` read failure | empty memory, presser continues (unit test) |
| `validate_rationale` on a callback naming an earlier player | accepted (unit test, `earlier: True` on the sheet) |
| `check_line` on a callback quoting a remembered number | accepted; an invented number still fails (unit test) |

The data is thin, and that is the finding rather than a fault: only one 2026 coach has two played pressers, and
the 2036 archive has none. A live season fills this in as it runs.
