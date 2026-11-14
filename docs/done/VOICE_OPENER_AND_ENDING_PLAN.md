# Project Mu: Coach Opener and GM Ending Plan

**Status:** built and on main (2026-11-13), approved by JR (2026-11-13); one unit, built inline.
**As built:** the opener task, the 240-word budget (raised from 220 in `d913e999` and confirmed by D23), the `GAME SCRIPT` section, the box-score check, the card
tic removal and the `check_style` ban are all in (`41aebb7d`). Two harness fixes came with the read: the
experiment's coach gate did not pass the kind, so it judged openers against the 120-word answer limit
(`tools/liveliness_experiment/cases.py`, `run.py`).
**Builds on:** [`VOICE_REGISTER_AND_FACT_GATE_PLAN.md`](../done/VOICE_REGISTER_AND_FACT_GATE_PLAN.md) (built 2026-11-13),
PROJECT_SPEC §7.14 (press conferences), §2.17 (`gm_writer`, `gm_voices`),
[`AGENT_LIVELINESS_BRAINSTORM.md`](../reference/AGENT_LIVELINESS_BRAINSTORM.md) §5.1.

**Goal:** make a coach's opening statement sound like a man telling the room how the game turned, not a
box-score recital — and take the GM's "that is where I am at" ending out of the product.

**Delivers:** `COACH_TASKS["OPENING"]` rewritten; a per-kind word budget (opener 240, answers 120); a
`GAME SCRIPT` prompt section for the opener; a "reads like a box score" check in the coach retry;
the phrase removed from `gm_voices`' template card and banned in `gm_writer.check_style`.

**JR's answers (2026-11-13):** the openers read as key-player stat lines plus the score, which is not what a
coach says; make them longer with more context and detail. Ban "that is where I am at" as an ending.

---

## 0. Survey

| # | Fact (file:line) | Consequence |
|---|---|---|
| S1 | `COACH_TASKS["OPENING"]` (`newsroom/press_agents.py:809-812`) asks for "the result, the players who stood out, and one thing you will look at". | "Players who stood out" is an instruction to recite stat lines; every opener in the 2026-11-13 read did. |
| S2 | `MAX_COACH_WORDS = 120` (`:108`) applies to every kind. | An opener runs 60–90 s spoken; 120 words is a third of that, so there is no room for the story of the game. |
| S3 | `_coach_prompt` (`:902-925`) dumps the whole fact sheet as THE FACTS but never points at `sheet["script"]`, which carries `storyline`, `halftime`, `largest_lead`, `lead_changes`, `key_moments`, `winning_score` (`newsroom/press_facts.py:178`, `_script_block`). | The turning point is in the prompt but not in the task; the model reaches for the stat lines that are also there. |
| S4 | `_validate_coach_reply` (`:927-955`) checks JSON shape, words, facts and (since U2) echo phrases. | A mechanical "this reads like a box score" check has a home; it drives the retry that already exists. |
| S5 | `_TICS["high"]` (`engines/gm_voices.py:110`) carries `"ends calls with 'that is where I am at'"`, and `template_card` uses it whenever a GM has no authored card — which is every 2036 GM. | The ending JR wants banned is taught by the card, not invented by the model. |
| S6 | `STYLE_BANNED` (`engines/gm_writer.py:21-22`) rejects filler phrases on every GM line. | The ban belongs here too, so it holds for authored cards and for a model that reaches for the line on its own. |
| S7 | The authored 2026 file (`data/gm_voices_2026.json`) does not contain the phrase (checked). | Removing the tic and adding the ban does not contradict an authored card. |

## 1. Scope

**In:** the opener task, the opener word budget, the `GAME SCRIPT` section, the stat-line check, the GM
ending (tic + ban).

**Out (non-goals):** the four residual fact-gate defects from the read (bare "84 yards", "Buffalo. Credit",
a record read against the wrong team, "24 points" in a half) — they are a separate unit; counterpart memory;
the coach's full names for *opponents* (deliberate: a coach does name the other team's players).

## 2. Design

1. `COACH_TASKS["OPENING"]` = "Give your opening statement. Tell the room how the game turned: the stretch
   or the sequence that decided it, what it says about your team right now, and the one correction you will
   make this week. Lead with the game, not the stat sheet — do not read out the box score, and use at most
   one number, and only if the point depends on it. Do not take questions yet."
2. `OPENING_MAX_WORDS = 240` (raised from 220 in `d913e999`, pinned by D23); `MAX_COACH_WORDS = 120` keeps answering and closing. `_validate_coach_reply`
   gains `kind=None` and uses `OPENING_MAX_WORDS` when `kind == "OPENING"`; `coach_turn` passes the kind it
   already has.
3. `_coach_prompt` adds a `GAME SCRIPT` section **for OPENING only**, rendered by `_script_lines(sheet)`:
   storyline, halftime, largest lead, lead changes, up to four key moments, the winning score — the sheet's
   own words, no new facts.
4. `_statline_problems(text)`: three or more matches of the stat pattern (`N yards|catches|carries|sacks|
   touchdowns|…`) in one turn is one problem — "that reads like a box score; tell him what happened, not
   what the sheet says" — appended to `problems` after the fact and echo problems. Two numbers still pass.
5. `engines/gm_voices.py`: `_TICS["high"]` loses the "ends calls with …" entry (the remaining tic keeps the
   list valid).
6. `engines/gm_writer.py`: `STYLE_BANNED` gains `that(?:'s| is) where (?:i am|i'm) at`, so any GM line that
   ends there — template, authored card or model — is rejected and retried.

## 3. Risks

| # | Risk | How we find out | If it goes wrong |
|---|---|---|---|
| R1 | 220 words for an opener is too long at the podium. | The re-read: JR hears three openers at the new length. | Drop to 160; it is one constant. |
| R2 | The stat-line check rejects a normal answer that happens to mention three numbers. | A test pins that a two-number answer passes and a four-number recital fails; the re-read counts rejections. | Raise the threshold to four. |
| R3 | Banned endings leave the GM line shorter or blunter. | `check_style` retries once, then the template speaks; the re-read shows whether the template is worse. | Narrow the ban to "ends with" only. |

**Spike first:** none.

## 4. Tests (synthetic, offline)

- `tests/test_press_agents.py` → the opener task no longer says "players who stood out"; an OPENING reply of
  200 words passes while a 200-word ANSWER fails; the OPENING prompt carries `GAME SCRIPT` and an ANSWER
  prompt does not; a four-stat recital gets the box-score problem while a two-number answer does not; the
  echo and fact checks still run.
- `tests/test_gm_writer.py` → `check_style` rejects "That is where I am at." and "That's where I'm at.", and
  still accepts a clean line.
- `tests/test_gm_voices.py` → the template card's tics no longer contain the phrase, and `template_card`
  still validates.

Run with `pytest -m "not integration" tests/test_press_agents.py tests/test_gm_writer.py tests/test_gm_voices.py`.

## 5. Work breakdown

Shared (orchestrator only): `PROJECT_SPEC.md`, this plan, `CLAUDE.md`.

### U1 (single unit, built inline)

- **Owns:** `newsroom/press_agents.py`, `engines/gm_voices.py`, `engines/gm_writer.py`,
  `tests/test_press_agents.py`, `tests/test_gm_voices.py`, `tests/test_gm_writer.py`
- **Done when:** the opener reads as a game story, the ban holds, and the three test files pass.
- **Verify:** `python3 -m pytest -m "not integration" tests/test_press_agents.py tests/test_gm_writer.py tests/test_gm_voices.py -q`.

## 6. Waves

One unit, one wave, built inline. **After the build:** `tools/liveliness_experiment` e1+e2 on
`glm-5.3-flash` (~$0.06) and a fresh blind packet for JR, with opener word counts and the stat-line tally
before and after.

## 7. Spec changes when built

- §7.14: the coach turn's opener task, the per-kind word budget, the `GAME SCRIPT` section, the stat-line
  check; `gm_voices`' template tics; `gm_writer`'s banned endings.

## 8. Decisions for JR

| # | Question | Ruling |
|---|---|---|
| Q1 | Opener length: 220 or 240 words? | Confirmed at **240** (D23, 2026-11-13), matching `d913e999` (`OPENING_MAX_WORDS = 240`). |
| Q2 | Ban "that is where I am at" only as an ending, or anywhere? | Anywhere — it is filler wherever it appears. |

## 9. Result of the read (2026-11-13, `glm-5.3-flash`, E1 + E2)

| Measure | Before | After |
|---|---|---|
| Opener length | 100–120 words | **133–236 words** |
| Stat phrases in an opener | 3–5 | **0 in all six** |
| E1 gate pass | 7/12 | 8/12 (two openers over the new cap would shorten on the production retry; one "Give Buffalo" name-window bug; one GM line over 45 words) |
| E2 gate pass | 10/12 | 11/12 |
| GM replies ending "that is where I am at" | 4 of 6 | **0** |

The two over-length openers (224, 236 words) are the only new rejection class; production retries once with the
limit, which is the same path every over-long answer already takes.

### JR's read of this packet (2026-11-13, after the build)

"These are a lot better." Picks, decoded: opener 1 → as built, 2 → **history**, 3 → as built; GM 4 → **history**,
5 → **history**, 6 → **history**. So **history 4, as built 2**, and 3–0 on the GM replies — the first clean sweep
for the history arm since the build, and it comes back on the side where the callback has something to say.

What the read confirms: the opener redesign landed (JR asked for longer, story-led statements and accepted all
three pairs), and the ban left the GM endings better, not merely different — every reply now closes on the
number instead of a shrug.
