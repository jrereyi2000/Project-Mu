# Project Mu: Voice Register and Fact Gate Plan

**Status:** built and on main (2026-11-13), approved by JR (2026-11-13); four units in two waves.
**As built (wave 1):** U1 adds two things the plan did not spell out — the person matcher only counts a match
written with a capital letter, so the modal "will" is not a player named Will (R2), and `on_sheet_players`
tolerates an assets-less contract sheet. U2 also replaced `COACH_NON_ANSWER` ("We'll look at the tape on that
one.") with a non-answer carrying no echo phrase, because the fallback line would otherwise have re-taught the
phrase on every model failure.
**Builds on:** PROJECT_SPEC §7.14 (press conferences), §2.17 (`gm_writer`, `gm_rationale`, `gm_negotiation`), §2.21b (front-office inbox), [`AGENT_LIVELINESS_BRAINSTORM.md`](../reference/AGENT_LIVELINESS_BRAINSTORM.md) §5.1 (E1/E2, run 2026-11-13), [`GM_TALK_VOICE_PLAN.md`](../done/GM_TALK_VOICE_PLAN.md), [`PRESS_CONFERENCE_PLAN.md`](../done/PRESS_CONFERENCE_PLAN.md), [`AGENT_WIRE_VOICE_PLAN.md`](../done/AGENT_WIRE_VOICE_PLAN.md) (the stock-phrase method this copies).

**Goal:** make the people JR talks to stop sounding like a database read aloud, and stop the fact gate
deleting true sentences. The experiments of 2026-11-13 found that the biggest remaining lever is not the
model (a flagship lost JR's blind read 3–7 and blew the 10 s budget at 13.2 s) and not memory on its own
(history won 3–0 on GM substance but changed nothing at the gate). What did show up, in 62 texts, was that
the prompts and fact sheets hand the writers four artefacts — stock phrases the guidance itself quotes,
full names, `2027 R2 (CAR)`, and a checker that rejects true facts. This plan fixes those four at the
source and proves it with the same blind read that found them.

**Delivers:**
- `engines/spoken.py` (new): `spoken_name(full, taken=())`, `spoken_pick(pick, whose, origin=None)`,
  `SPOKEN_RULE`.
- `newsroom/press_facts.py`: a name match that does not split `Amon-Ra St. Brown`, half-game scores,
  records read as records without a cue word, and first names resolved as stat subjects.
- `engines/gm_rationale.py`: the expiring check accepts a contract thread's own `years_left`.
- `newsroom/press_agents.py`: `COACH_ECHO_PHRASES` and an echo rule that flags only a phrase the coach has
  already used in this presser; `COACH_GUIDANCE` and `COACH_TASKS` with no sample phrase to copy; a
  first-name and spoken-pick line in the coach prompt.
- `engines/gm_writer.py`, `engines/inbox/voice.py`, `engines/gm_negotiation.py`: the spoken rule in the
  GM and inbox writer prompts, and `message_move` speaking picks instead of `2027 R2 (CAR)`.
- A re-run of `tools/liveliness_experiment` and a fresh blind packet for JR.

**JR's answers (2026-11-13):**
- Madden 2036 stays a **read-only archive**. No plan, test or tool may write to it or expect current
  engines to run against it; a case that needs today's code uses `madden_mu2026` or a `mu_scratch_*` clone.
- **Pressers exist from 2026 onward only.** There is no 2036 presser data and no plan should assume any;
  presser work runs on `madden_mu2026` / `madden_press_scratch` (read-only) or a clone.
- **D1 (Q1): the first-name and spoken-pick rules go in all three writer prompts** — coach, GM talk, inbox.
- **D2 (Q2): a stock phrase is not a hard reject.** A coach may say "that's on me" or "something we all take
  a look at" once; it is the **frequency** that reads false. So: no blacklist, guidance loses the quoted
  samples, and only a phrase the coach has **already used in this presser** is flagged.
- **D3 (Q3): both pick forms**, chosen by whether the year is in play ("your 2028 first" on a first
  mention, "a third" mid-negotiation); never `R2 (CAR)`.
- **D4 (Q4): the acceptance read runs automatically at the end of the build.**

---

## 0. Survey (code facts that set the scope)

| # | Fact (file:line) | Consequence |
|---|---|---|
| S1 | `COACH_GUIDANCE` (`newsroom/press_agents.py:799-806`) quotes the phrase *"that's on me"* as the example for taking blame, and `COACH_TASKS["OPENING"]` (`:809-812`) asks for *"one thing you will look at"*. | The models copy both: "that's on me" in 7 of 9 presser cases, "look at the tape" in 7 of 9, "get back to work" in 7 of 9, "give credit / credit to" in 5 of 9 (§5.1.6 of the brainstorm). The sample is the bug. |
| S2 | The coach path has no style check: `_validate_coach_reply` (`press_agents.py:927-955`) checks JSON shape, `MAX_COACH_WORDS` (`:108`) and `_check_text` facts only; `gm_writer.check_style` (`engines/gm_writer.py:39-80`) is the GM path's banned-phrase and repetition rule. | Nothing removes a stock phrase from a coach turn. The retry (`coach_turn`, `:975-990`) and the sentence-trim (`_passing_sentences`, `:956-961`) already exist and can carry a new `problems` entry for free. |
| S3 | `_capitalised_candidates` (`press_facts.py:1185-1211`) yields **every** 2- and 3-word window of a capitalised run, and `check_names` (`:1135-1159`) flags each window that is not a known name. | `Amon-Ra St. Brown` produces `"Amon-Ra St."` and `"St. Brown"` as extra windows, both flagged; `Give Maxx Crosby` flags `"Give Maxx"`. Measured: 2 NAME issues on one true sentence. |
| S4 | `person_pattern` / `person_map` are built from the sheet's **full** names (`press_facts.py:855-899`), and `_subject_before` (`:915-932`) resolves a stat's subject against them. | A first name is not a subject: *"Tua was efficient, 297 yards"* resolves to the team and records `449` (total yards), so a true line fails. This is the trap that makes the first-name change unsafe until the gate learns first names. |
| S5 | `_recorded_scores` (`press_facts.py:1010-1030`) allows the final score and the sum of the four quarters. | *"we won the second half 24-6"* (true) is rejected against `CAR 15-34 ATL`. There is no half sum. |
| S6 | `check_scores` (`:974-1009`) treats an `N-M` pair as a record only when a cue word (`we're`, `now`, `stand`, `our record`, …) sits within 40 characters before it. `check_records` (`:1095-1114`) needs `record`/`start`. | *"get to 2-0"* misses the cue and is checked as a score, so a true record claim fails. A 2-0 cannot be a football score, so the disambiguation is safe to widen. |
| S7 | `validate_rationale`'s expiring rule (`engines/gm_rationale.py:295-297`) reads `sheet["assets"]`; `voice._sheet` (`engines/inbox/voice.py:281-284`) fills `assets: []` for every kind except `GM_TALK`. | A CONTRACT reply cannot say "final year" — the phrase every offer in that kind is about. Repro: `voice.check("This is the final year of your deal…", {…"years_left": 1…}, "REJECTED", contract)` → `(False, "'final year' but no player in the deal is in his last year")`. |
| S8 | `pick_label` renders `2037 R3 (KC)` and `asset_label` renders `CB Tariq Woolen 86` (`engines/gm_trade_engine.py:1997-2006`); `message_move` (`engines/gm_negotiation.py:348-353`) puts them in the prompt as *"Your side gets: …"*. | The GM repeats the table: 2 of 62 texts carried the raw notation. `steps_text` (`gm_trade_engine.py:2009-2023`) uses the same labels for the **Madden UI instructions** and must keep them. |
| S9 | Nothing in `gm_writer._line_prompt` (`:104-152`), `voice.prompt` (`engines/inbox/voice.py:296-329`) or `_coach_prompt` (`press_agents.py:902-925`) says how to refer to a person, and the sheets carry full names. | 20 of 62 texts used a full name, inconsistently: the same three models wrote both "Maxx Crosby" and "Maxx", "Bijan Robinson" and "Bijan". |
| S10 | A bare first name already passes both checkers: `press_facts.check_line("Maxx won that one-on-one clean.", hafley_sheet, …)` → `[]`; `validate_rationale("Otis is 25 and proven.", …)` → `(True, None)`. | The register change needs no gate change for *names*; it needs S4 fixed for stats attached to a first name. |
| S11 | `tools/liveliness_experiment/` (this workstream) builds both experiments' cases and runs them through `tools/llm_compare` with the production gates, and writes a per-case shuffled packet plus a separate key. | The acceptance test for this plan already exists; it costs about $0.06 to re-run. |

## 1. Scope

**In:**
- The five fact-gate defects measured on 2026-11-13, plus first-name stat subjects (S3–S7, S4).
- The coach prompt losing the phrases it teaches, and a within-presser **echo** rule that flags a
  repeated phrase but never a first use (S1, S2, D2).
- The spoken register: first names and spoken picks in the **writer prompts and move labels** (S8, S9).
- One blind re-read through the existing harness as the acceptance test.

**Out (non-goals):**
- Counterpart memory (lever 1). It is the next plan, and its first unit is the *history → sheet-key
  adapter*, not a prompt block — see `AGENT_LIVELINESS_BRAINSTORM.md` §5.1.8.
- Coach voice cards (E3). Authoring work that follows this plan; it touches `press_agents.py` too, so it
  waits rather than sharing a file.
- Agent Wire prompts. That surface was tuned separately (`AGENT_WIRE_VOICE_PLAN.md`) and no read of it is
  in scope here.
- Model routing, latency work, the frontend. E2 settled the model question: the production model won.
- Changing `pick_label`/`asset_label` themselves, or `steps_text`. The Madden instructions are a UI JR
  follows and keep the precise form.
- Anything in `madden_2036`. It is read-only and cannot run current engines.

## 2. Design

### 2.1 `engines/spoken.py` (new)

```python
SPOKEN_RULE = ("Refer to people by first name only; you both know who you mean. Use the last name only "
               "when two men share a first name. Say a pick the way you would out loud — \"your 2028 "
               "first\", \"a third\" — never a table entry.")

def spoken_name(full, taken=()):
    """'Amon-Ra St. Brown' -> 'Amon-Ra'; 'T.J. Watt' -> 'T.J.'; 'Marvin Harrison Jr.' -> 'Marvin'.
    A first name shared inside `taken` stays first + last ('Josh Allen', 'Josh Jacobs')."""

def spoken_pick(pick, whose, origin=None):
    """pick = (season, round, origin_abbr). whose in {'mine', 'yours', 'theirs'}:
    'my 2028 first' / 'your 2027 third' / 'their 2026 second'.
    round_only=True -> 'my third'. When `origin` differs from whose side, append ' (via NE)'
    — the one place a bracket survives, because a traded pick's origin is a real fact."""
```

Pure functions, no imports beyond `re`. Round names from a module constant
`ROUND_WORDS = {1: "first", 2: "second", 3: "third", 4: "fourth", 5: "fifth", 6: "sixth", 7: "seventh"}`.

### 2.2 The writer prompts

`SPOKEN_RULE` is appended to the instructions of `gm_writer._line_prompt` (after the card, before
`SCENE`), `engines/inbox/voice.prompt` (after `voice_lines`), and — as coach wording, not the constant —
into `COACH_GUIDANCE`, because that block is already the coach's voice instruction and must not repeat the
word "JR":

```
- Name people the way a coach does: first name only (Jared, Amon-Ra, Bijan). Full name only when two men
  share a first name. Say picks out loud if you mention one: "a third", "our 2028 first".
```

`message_move` (`engines/gm_negotiation.py:348`) builds `gets`/`gives` with
`spoken_pick(x["pick"], "yours" if to_team == user else "mine", origin=x["pick"][2])` and
`spoken_name(p["name"], taken=roster_first_names)` for players. `asset_label` and `steps_text` are
untouched.

### 2.3 De-stocking the coach (frequency, not vocabulary)

The phrase is not the problem — the third use of it in one presser is. So the prompt loses what teaches it,
and the only check added is an **echo** check, which fires on a repeat and never on a first use.

- `COACH_GUIDANCE` loses every quoted sample: *"Take the blame once, in a loss, briefly, then move on"*
  (no parenthetical), and the injury and game-plan lines lose theirs for the same reason. This is the
  actual fix — S1 shows the model copying the quoted line in 7 of 9 cases.
- `COACH_TASKS["OPENING"]`: *"one thing you will look at"* → *"the one correction you will make this
  week"*.
- **Echo rule** (`_echo_problems(text, turns)`), applied to four phrases a coach may perfectly well say
  once: `COACH_ECHO_PHRASES = ("that's on me", "get back to work", "look at the tape", "look at the film",
  "give credit to")`. A phrase already spoken in an earlier `SUBJECT` turn of **this** presser becomes one
  `problems` entry — *"you have already said \"<x>\" in this press conference; say this one your own
  way"* — which drives the existing retry and, if the retry still repeats it, `_passing_sentences` drops
  only that sentence. First use is never flagged. No other vocabulary is banned.
- **What this cannot fix, and why it is honest to say so:** the complaint JR is really making is
  frequency *across* pressers ("give credit to" in 5 of 9 cases), and the coach cannot know what he said
  last week, because counterpart memory does not exist yet (`AGENT_LIVELINESS_BRAINSTORM.md` §1.2). This
  plan stops the prompt from teaching the phrase and stops one presser repeating it; the cross-week fix
  belongs to the lever-1 plan.

### 2.4 The fact gate

1. **Name overlap (S3).** `check_names` first collects every candidate whose normalised form is a known
   name or place term, then flags only candidates that do not overlap an accepted span. Kills the
   `Amon-Ra St.` / `St. Brown` / `Give Maxx` false positives.
2. **First names as subjects (S4).** Build `person_by_first` from the sheet's people, keeping a first name
   only when it is unique among the sheet's players. Extend `person_pattern` with those first names, and
   make `_subject_before` prefer a full-name match when both end at the same position. `check_names` is
   unchanged: a first name is never a NAME issue.
3. **Halves (S5).** `_recorded_scores` adds the sums of quarters 1–2 and 3–4, in both orders.
4. **Records without a cue (S6).** Build `self.record_pairs` (`{record_before, record_after}` for every
   team). In `check_scores`, when a pair matches no allowed score but is in `record_pairs` and both
   numbers are ≤ 20, accept it as a record rather than flagging it.
5. **Contract expiry (S7).** `validate_rationale`'s expiring rule also accepts `sheet.get("years_left")`
   when it is ≤ 1. One helper, `_expiring_on_sheet(sheet)`.

## 3. Risks and unknowns

| # | Risk or unknown | How we find out | If it goes wrong |
|---|---|---|---|
| R1 | Loosening the gate (halves, record pairs, first names) lets a **wrong** fact through. | Each change has a negative test: a wrong half (`31-6`), a wrong record (`7-4` that no team holds), a first name attached to the wrong player's stat. | Revert that one rule, keep the others; the tests name which. |
| R2 | A first name is ambiguous (two `Josh` on one roster), so a stat is checked against the wrong man. | The uniqueness rule keeps an ambiguous first name out of `person_by_first`; a test uses a sheet with two Joshes and asserts the last-name fallback. | Fall back to full names for that roster only. |
| R3 | The stock-phrase ban costs words: a coach turn can lose a sentence to the retry and the trim. | Measure the words kept across the re-read (the harness already computes `_passing_sentences`). | Drop the two most common phrases from the list, or move them to guidance-only. |
| R4 | The spoken register reads *worse* in JR's ear (over-familiar, unclear who is meant). | The blind re-read: six coach answers and six GM replies, same method, same packet. | Revert the rule for the surface he dislikes; the constant makes that one line. |
| R5 | Two units need the same two files (`press_agents.py`, `gm_writer.py`). | §6's ownership table; the waves keep them apart. | Merge the units. |

**Spike first:** none. Every fact above is measured in this workstream's own output, and each fix has a
one-line repro. The only unknown is JR's ear (R4), which the acceptance read answers after the build.

## 4. Tests (synthetic, no live DB)

- `tests/test_press_facts.py` → `Amon-Ra St. Brown` and `Give Maxx Crosby` raise no NAME issue; a made-up
  name still raises one; "we won the second half 24-6" passes against a 24-6 half; a wrong half (`31-6`)
  fails; "we're 2-0" and "get to 2-0" both pass against a 2-0 record; a `7-4` no team holds still fails;
  "Tua was efficient, 297 yards" checks the quarterback's 297, not the team's 449; "Bijan had 83 yards
  rushing" checks 83; an ambiguous first name is not used as a subject; and the exact sentences the experiment
  flagged (`Maxx won that one-on-one clean`, `We won the second half 24-6`, `Tua was efficient, 297
  yards`, `Amon-Ra St. Brown battled for 98 yards`, and Hafley's real answer `Malik battled out there…`)
  all return `[]`.
- `tests/test_gm_rationale.py` → "final year" passes with `sheet["years_left"] == 1`, passes with an
  expiring asset, still fails with `years_left == 2` and no expiring asset.
- `tests/test_press_agents.py` → `COACH_GUIDANCE` contains none of `COACH_ECHO_PHRASES` (the prompt cannot
  teach the phrase); a first use of "that's on me" is **accepted** with no problem; a second use in the
  same presser gets exactly one `problems` entry and drives the retry; a retry that still repeats it keeps
  only the passing sentences; a fresh coach phrase is never flagged; the guidance still asks for the
  result, the players who stood out and the correction.
- `tests/test_spoken.py` (new) → first-name extraction with hyphen, initials and `Jr.`; the shared-first-name
  fallback; `spoken_pick` for mine/yours/theirs, round-only, and a traded pick's `(via NE)`.
- `tests/test_gm_writer.py` → the prompt carries `SPOKEN_RULE`; `check_style` still rejects a banned word
  and a repeated run (unchanged behaviour).
- `tests/test_gm_negotiation.py` → `message_move` speaks picks ("your 2027 second") and never emits
  `R2 (`; `steps_text` still shows `2037 R2 (KC)` for the Madden UI.
- `tests/test_inbox_voice.py` → `voice.prompt` carries `SPOKEN_RULE`; a CONTRACT prompt's fact sheet keeps
  `years_left`.

Run with `pytest -m "not integration" tests/test_press_facts.py tests/test_gm_rationale.py
tests/test_press_agents.py tests/test_spoken.py tests/test_gm_writer.py tests/test_gm_negotiation.py
tests/test_inbox_voice.py`. No integration test is needed; nothing here touches a database.

## 5. Work breakdown

Shared files (orchestrator only, never owned by a unit): `PROJECT_SPEC.md`, this plan, `CLAUDE.md`.

### U1: The fact gate accepts true lines

- **Owns:** `newsroom/press_facts.py`, `tests/test_press_facts.py`, `engines/gm_rationale.py`,
  `tests/test_gm_rationale.py`
- **Reads:** `AGENT_LIVELINESS_BRAINSTORM.md` §5.1.5; `docs/done/PRESS_CONFERENCE_PLAN.md` U3
- **Depends on:** none
- **Done when:** the six repros from §5.1.5 and §2.4 pass, each with a negative test, and the five
  sentences named in §4 return `[]`.
- **Verify:** `pytest -m "not integration" tests/test_press_facts.py tests/test_gm_rationale.py` — all
  pass, including the new negative cases.

### U2: De-stock the coach

- **Owns:** `newsroom/press_agents.py`, `tests/test_press_agents.py`
- **Reads:** `AGENT_LIVELINESS_BRAINSTORM.md` §5.1.6; `docs/done/AGENT_WIRE_VOICE_PLAN.md` (the
  stock-phrase method); `press_agents.py:799-812`, `:902-961`
- **Depends on:** none
- **Done when:** `COACH_GUIDANCE` has no quotable sample, a **first** use of an echo phrase passes
  untouched, a **second** use in the same presser is flagged and retried, and the guidance still asks for
  the three things an opener needs.
- **Verify:** `pytest -m "not integration" tests/test_press_agents.py` — all pass, including the
  first-use-passes and guidance-does-not-quote tests.

### U3: The spoken register, GM side

- **Owns:** `engines/spoken.py` (new), `tests/test_spoken.py` (new), `engines/gm_writer.py`,
  `engines/gm_negotiation.py`, `engines/gm_talks.py`, `tests/test_gm_writer.py`,
  `tests/test_gm_negotiation.py`, `tests/test_gm_talks.py`
- **Reads:** §5.1.7 of the brainstorm; `engines/gm_writer.py:104-152`, `engines/gm_negotiation.py:344-353`,
  `engines/gm_talks.py:318-325`, `engines/gm_trade_engine.py:1997-2023`
- **Amended before launch (orchestrator):** `engines/gm_talks.py` joins this unit. CPU-to-CPU talks build
  their own `gets`/`gives` from `asset_label` (`gm_talks.py:323-324`), so leaving them out would keep the
  `2027 R2 (CAR)` tell in the quoted lines of an executed deal's trade line.
- **Depends on:** U1 (the gate must resolve a first name before the prompt starts producing them)
- **Done when:** a GM line says "your 2027 second" and never `R2 (`; `steps_text` is unchanged; the prompt
  carries `SPOKEN_RULE`.
- **Verify:** `pytest -m "not integration" tests/test_spoken.py tests/test_gm_writer.py
  tests/test_gm_negotiation.py` — all pass.

### U4: The spoken register, inbox side

- **Owns:** `engines/inbox/voice.py`, `engines/inbox/kinds/gm_talk.py`, `tests/test_inbox_voice.py`,
  `tests/test_inbox_kinds_gm_talk.py`
- **Amended before launch (orchestrator):** `engines/inbox/kinds/gm_talk.py` joins this unit. Its
  `_asset_labels` still builds the GM_TALK fact sheet from `asset_label` (full names and `2027 R2 (CAR)`),
  which U3 found while doing the writer path.
- **Reads:** `engines/inbox/voice.py:281-329`; `AGENT_LIVELINESS_BRAINSTORM.md` §5.1.7
- **Depends on:** U1, U3 (imports `engines.spoken`)
- **Done when:** `voice.prompt` carries `SPOKEN_RULE` and a CONTRACT thread's sheet keeps `years_left`.
- **Verify:** `pytest -m "not integration" tests/test_inbox_voice.py` — all pass.

## 6. Waves

| Wave | Units | Needs merged first | Why together |
|---|---|---|---|
| 1 | U1, U2 | — | No shared files and no dependency; both are prompt/gate work on different modules. |
| 2 | U3, U4 | U1 (U3, U4), U3 (U4) | U3 imports `engines.spoken` and needs the gate's first-name subjects; U4 imports U3's module. |

**After the build (the acceptance test, one run, ≈ $0.06):**

```
python3 -m tools.liveliness_experiment.run e1 --models go:glm-5.3-flash
python3 -m tools.liveliness_experiment.run e2 --models go:glm-5.3-flash
```

Then JR reads the new `packet_e1.md` and `packet_e2.md` with the keys closed, and we compare: callbacks
and gate pass go in the table, and the four phrases, full names and `R2 (` are counted again in the same
62-text corpus. The numbers in §5.1.3–§5.1.7 are the baseline to beat.

**File ownership check:**

| File | Unit |
|---|---|
| `engines/gm_negotiation.py` | U3 |
| `engines/gm_talks.py` | U3 |
| `engines/gm_rationale.py` | U1 |
| `engines/gm_writer.py` | U3 |
| `engines/inbox/kinds/gm_talk.py` | U4 |
| `engines/inbox/voice.py` | U4 |
| `engines/spoken.py` | U3 |
| `newsroom/press_agents.py` | U2 |
| `newsroom/press_facts.py` | U1 |
| `tests/test_gm_negotiation.py` | U3 |
| `tests/test_gm_talks.py` | U3 |
| `tests/test_gm_rationale.py` | U1 |
| `tests/test_gm_writer.py` | U3 |
| `tests/test_inbox_kinds_gm_talk.py` | U4 |
| `tests/test_inbox_voice.py` | U4 |
| `tests/test_press_agents.py` | U2 |
| `tests/test_press_facts.py` | U1 |
| `tests/test_spoken.py` | U3 |

No path appears twice.

## 7. Spec changes when built

- §7.14 (press conferences): `press_facts`' checker rules — overlap-aware name matching, half-game scores,
  record pairs without a cue, first-name stat subjects; `press_agents`' `COACH_ECHO_PHRASES` and its
  first-use/echo rule in the retry, `COACH_GUIDANCE` with no quoted sample, and the coach prompt's
  first-name and spoken-pick line.
- §2.17 (trade value family): `validate_rationale`'s expiring rule now reads `sheet["years_left"]`;
  `gm_writer._line_prompt` carries `SPOKEN_RULE`; `message_move` speaks picks and names while `steps_text`
  and `pick_label` keep the precise form.
- §2.21b (front-office inbox): `voice.prompt` carries `SPOKEN_RULE`.
- Repository Layout: new `engines/spoken.py` (with its one-line purpose), new `tests/test_spoken.py`.
- §1 overview / §6.0 note: record JR's rulings — **`madden_2036` is a read-only archive and is not a
  runnable input set for current engines** (it lacks `gm_profiles.voice_card` and fails `db.migrate apply`
  on drift); **presser data and presser work exist from 2026 onward only**.

## 8. Decisions for JR

| # | Question | Ruling |
|---|---|---|
| Q1 | **Ruled: D1** — all three writer prompts. | Done: §2.2, §2.3 and U3/U4. |
| Q2 | **Ruled: D2** — a phrase may be said once; only a repeat within the same presser is flagged. The prompt still loses the quoted samples, because that is what taught the phrase. | Done: no blacklist, echo rule only (§2.3). |
| Q3 | **Ruled: D3** — both forms, by whether the year is in play; never `R2 (CAR)`. | Done: `spoken_pick(..., round_only=...)`. |
| Q4 | **Ruled: D4** — run the acceptance read automatically at the end of the build (≈ $0.06). | Done: §6. |

## 9. Build log

| Unit | Wave | Branch | Worktree | Result | Merge |
|---|---|---|---|---|---|
| U2 coach de-stock | 1 | `u2-coach-echo` | `.claude/worktrees/u2-coach-echo` | merged; 62 tests pass; one follow-up asked for and done (`COACH_NON_ANSWER` also carried "look at the tape") | `e189326f` |
| U1 fact gate | 1 | `u1-fact-gate` | `.claude/worktrees/u1-fact-gate` | merged; 57 tests pass; the five positives proved red on the parent; one follow-up for the lowercase-name guard | `839c190d` |
| U3 spoken register (GM) | 2 | `u3-spoken-gm` | `.claude/worktrees/u3-spoken-gm` | merged; 122 tests pass; `whose` computed from the asset's owner, not its receiver (better than §2.2's sketch) | 7ef4916e |
| U4 spoken register (inbox) | 2 | `u4-spoken-inbox` | `.claude/worktrees/u4-spoken-inbox` | merged; 85 tests pass; `whose` is a side or a `{abbr: side}` map for a two-sided package | `740488e8` |
| orchestrator fix | — | — | — | `tests/test_press_room.py` asserted the old fallback said "tape"; now asserts `COACH_NON_ANSWER` and no "tape" — a file no unit owned | `7dd88786` |

**Known open item (not built, outside every unit's files):** `engines/inbox/parse.py:176` (`draft_summary`) still
renders `2027 R4 (CAR)`, and `kinds/gm_talk.draft`'s card summary (`gm_talk.py:635`) mirrors it for JR's
confirmation card. U4 left both alone deliberately: the card is what JR confirms, so the exact form is an
advantage there, and `parse.draft_summary` rebuilds that same form for the stored line. The cost is that a
GM's history quotes JR saying `2027 R2 (CAR)`, so a GM may echo it. Decide with the audit: keep the card exact
and accept the echo, or speak `draft_summary` too.

## 11. U5, the four residuals: built (2026-11-13)

`09623560`, `b27adda5`, `2d3a0a4`-series (all on main). What changed, each with a negative test:

| Residual | Fix |
|---|---|
| A player's bare "84 yards" read `0` | `_value` takes `want` for a player subject and prefers the alias holding the number he said (a player's line carries 0 for every stat he did not record) |
| "111 total yards" | the sum of pass + rush + rec when the sentence says "total" |
| `"Buffalo. Credit"` read as a name | a full stop after a word longer than an abbreviation ends the sentence; `St.` / `Jr.` / `T.J.` still continue |
| `"Give Atlanta"` / `"Credit Bryce"` read as names | a one-word place or person is never its own candidate; a window whose remainder after the first word is a known place or person is a phrase |
| "we're 0-2" read against the opponent's 2-0 | a record is accepted when any team on the sheet holds it |
| "we were down 17-3 at the half" read as a record | a record-like pair no team holds falls through to the score path, which knows the halves |
| "24 points in the second half" | a half's total is accepted only when the sentence names the half or the quarter |
| the opener's fallback trimmed to 120 | `_passing_sentences` takes the turn's own limit |

**Read after U5 (`glm-5.3-flash`, E1, one call an arm): 10/12.** The two remaining failures are openers at
254 and 265 words against the 240 cap — production retries once with the limit, which is the path every
over-long answer already takes.
