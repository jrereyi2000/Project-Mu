# What makes Mu's agents feel lifelike? A grounded brainstorm

**Date:** 2026-11-13 · **Asked by:** JR (via `orchestrator-3`, board M-1373) · **Session:** `agent-liveliness`
(claude-opus-5-5), finished by `agent-liveliness-2` (board M-1401) · **Status:** design brainstorm only. No code, no plan, no PC, no database.

**Question:** JR asked: *"is it just a better model, or more history/backstories?"* For the GM talks, the
front-office inbox, the postgame pressers, the Agent Wire and the league's other voices, which lever makes them
feel alive: the model, memory and history depth, persona and backstory, conversational mechanics (turn-taking,
callbacks, continuity, stakes, consistency), or latency?

Every claim below cites this repo's evidence. Where the repo has none, the text says **no evidence**.

**Source note:** `LIVE_LEAGUE_CHECKS_2026-11-12.md` has only §1–§4 (§1 the week wall time, §2 P8-16's feel).
The §9–§12 material (the 4.0 s overrun, the presser latency table, the live GM talks) is in
`P8_PAGE_CHECKS_2026-11-12.md` §9–§12, which is what this document cites for it.

---

## 1. Bottom line

1. **The model has not been the deciding lever in this repo's own data.** Two of the clearest wins came from
   changing the prompts and the mechanics while the model stayed the same. Agent Wire's prompt rewrite won
   **15–6** in JR's blind read on the same Gemini model (`docs/done/AGENT_WIRE_VOICE_PLAN.md`, spike
   2026-10-31). GM talks went from JR's "do not read human" to approved transcripts (P1-25) with no model
   change: the unilateral engine made talks stall and walk away instead of all agreeing in two turns, and the
   GM voice cards and fact sheet v2 gave the writer something concrete to say. Where models were compared
   head to head, the inbox came out a **5–4 wash** (GLM vs Gemini). Agent Wire went **Gemini 46 / Muse 39 /
   GLM 35**, but its prompts had been tuned against Gemini output, so that gap is partly about prompt tuning,
   not only the model (`GLM_UNIFICATION_MEASUREMENTS.md` §8, §9.1).
2. **The biggest structural gap is memory on the counterpart's side, not the writer's.** The writers carry a
   deep memory: their takes, graded picks, season calls, a season summary and the pressers they sat in on
   (`newsroom/agent_memory.py:137-175`). The people JR actually talks to carry almost nothing between meetings:
   - **The coach at the podium** sees his profile, mood and *this* presser's transcript. He never sees what he
     said last week (`newsroom/press_agents.py:902-925`), and `coach_views` returns `None`
     (`press_agents.py:1001-1008`).
   - **Inbox counterparts** (GMs, the owner, players, the beat writer) see at most the last 6 messages of
     *this thread* (`HISTORY_MESSAGES = 6`, `engines/inbox/voice.py:46`). `GM_TALK`'s writer sees 3 (`_thread_history(limit=3)`, `kinds/gm_talk.py:55`).
   - **Their relationship to JR never reaches a prompt.** `relationship_lines` calls
     `personality.relationships.inbox_state`, which does not exist, so it always returns `[]`
     (`voice.py:257-276`). Even if it did exist, `relationship_context` stays neutral until a policy is
     `enabled` with coefficients, and the module ships none (`personality/relationships.py:1-25`, `:449-454`).

   So a GM JR fleeced in week 3 opens week 9's talk as a stranger, and a coach who promised to fix the run
   defence is never asked about it. That kind of callback is the most recognisable sign of a real person, and
   the code has no path that could produce it today.
3. **Persona coverage is uneven.** The 32 GMs have hand-authored speech cards, and JR read and approved them
   (`engines/gm_voices.py`, `data/gm_voices_2026.json`). The **32 head coaches** at the podium, the **owners**,
   the **players** in `CONTRACT`/`ROLE_TALK` and the **prospects** get either one shared line of guidance
   (`COACH_GUIDANCE`, `press_agents.py:799-806`) or a slider sentence plus a fixed `VOICE` string per kind
   (`voice.py:242-254`, `kinds/*.py` `VOICE`). All 32 coaches answer from the same instructions.
4. **Latency matters only where it causes a template fallback, and that is already handled.** Live inbox
   replies took 1.6–1.9 s (P8-16; `P8_PAGE_CHECKS_2026-11-12.md` §12 server log). GLM's p95 is 3.06 s (`GLM_UNIFICATION_MEASUREMENTS.md` §2). The one time
   latency hurt how a talk felt was a GM's opening line that ran past the old 4.0 s budget and fell back to its
   template (`P8_PAGE_CHECKS_2026-11-12.md` §9.7). The budget is now 10.0 s (`voice.py:38-42`). Press rounds take about 8 s (start 7,982 ms, answer
   7,911 ms; `P8_PAGE_CHECKS_2026-11-12.md` §11, `CLOSE_OUT_CHECKLIST.md` P8-16). There is **no evidence** on whether JR finds 8 s slow. The real
   latency problem is a week-scale one: the newsroom step never finished in a full weekly run (≥ 12 min,
   `LIVE_LEAGUE_CHECKS_2026-11-12.md` §1). So **no live week of Agent Wire posts exists**, and P8-02/03/07
   cannot be judged at all.
5. **The fact gate shapes what "lifelike" can mean here, and it would block callbacks.** Inbox words are kept
   only if every number, dollar amount, league player and team is on *this turn's* fact sheet
   (`engines/gm_rationale.py:280-320`; `voice.check` validates against `_sheet(facts)`, which holds no
   history, `voice.py:280-286`). Press lines go through `press_facts.check_line` against the one game's sheet,
   and historical claims are out of its scope (`newsroom/press_facts.py:1-12`). Suppose a counterpart says
   "you gave me a 2nd for Njongmeta last spring". If that fact is not on the sheet, the line is rejected and
   the template speaks. Any memory work has to put its history *on the sheet*, or it will mostly raise the
   template share. That share is currently 6–8% for GM talks (P1-25 follow-up, P3-08).

**Plain answer to JR:** it is not mainly "a better model". In this repo's data the levers that moved how things
read were **mechanics** (stakes and outcomes that can go wrong) and **persona specificity** (voice cards, no
menus), on the same model. The most promising lever nobody has pulled yet is **cross-encounter memory for the
people JR talks to**, with that history put on the fact sheet so the fact gate lets callbacks through. Backstory
helps, but only as speech cards ("how he talks"), not biographies. The model is worth one cheap ceiling test on
the **low-volume interactive surfaces**. There, a flagship model's price is pocket change, unlike the newsroom,
where it costs 20–33× the allowance (§4, lever 5).

---

## 2. What each surface gets today

| Surface | Model (D3, 2026-11-13) | Memory across meetings | Persona | Mechanics | Latency (measured) |
|---|---|---|---|---|---|
| **GM talk (inbox `GM_TALK`)** | `glm-5.3-flash` | last 3 lines of the thread; no memory of earlier threads; relationship lines always `[]` | **authored voice card** (register, samples, tics, avoids, wants) | policy decides, model only speaks; counters, stalls and walk-aways (9/9/8 of 26); leaks | 1.6–1.9 s live |
| **Other inbox kinds** (owner, contract, role talk, reporter, prospect, scout, vision) | `glm-5.3-flash` | last 6 messages of the thread only | slider sentence + traits, or a fixed `VOICE` string per kind | engine decides; appraisal of JR's manner is recorded but not fed back | 1.9 s (vision thread) |
| **Presser: reporters** | `glm-5.3-flash` (`PRESS_MODEL`) | **full writer memory** (takes, picks, season summary, past pressers) + relationship block | archetype persona | corpus-shaped: ~12 questions, follow-ups capped at 2 in a row, patience and mood | rounds ≈ 8 s (6 or 3 parallel calls) |
| **Presser: coach** | same | **none**: this presser's transcript only | slider sentence + traits under one shared `COACH_GUIDANCE` | mood (1–5), patience budget, `wants_to_end` | same |
| **Agent Wire** | `glm-5.3-flash` (`SOCIAL_MODEL`) | writer memory + seeded, grown and earned biases (`newsroom/relationships.py`) | 192 accounts' personas, post shapes | weekly mix varies, replies, graded picks | n/a (batch); **no live week published yet** |
| **Articles** | `glm-5.3-flash` | writer memory | archetype personas | ReAct tool loop | batch |

---

## 3. The evidence, lever by lever

### 3.1 Model quality

**For it:**
- EQ-Bench puts several Go models well above `gemini-3.8-flash` on prose: Muse Spark 1.3 at 82.8 longform
  against 76.8, and slop scores about 60% lower for Kimi, GLM-5.3 and Muse (`MODEL_ROUTING_EVALUATION.md` §6).
- Agent Wire's blind read had Gemini ahead of GLM, 46–35 (`GLM_UNIFICATION_MEASUREMENTS.md` §8).

**Against it, or unresolved:**
- The inbox read was a 5–4 wash. JR's one complaint there, a reporter asking a GM to confirm his own practice
  report, showed up under **both** models, and the doc files it as a prompt problem, not a model one (§8).
- The Agent Wire gap is confounded by prompt tuning, as noted in §1.
- EQ-Bench measures prose, not "holds a persona across a conversation without inventing numbers"
  (`MODEL_ROUTING_EVALUATION.md` §6, last bullet).
- In Mu the model never decides anything. The policy picks the move and the model only words it
  (`voice.py` docstring; `GM_TALK_VOICE_PLAN` D1). That caps what a better model can add: better *wording*,
  but no better *behaviour*.

**Cost:**
- The newsroom cannot afford a flagship: 20–33× its allowance (`MODEL_ROUTING_EVALUATION.md` §1, §5).
- The interactive short calls (`gm_*`, inbox, press, classify) were **< 300 calls and ~$2 a month** on Gemini
  (§4 there, a 6-day pre-live sample). Even at 2–4× list prices (the newsroom-wide GLM-5.3 and Kimi ratios)
  that is single-digit dollars. **No evidence** on press volume once every presser runs live, or on flagship
  latency under the 10 s budget.

### 3.2 Memory and history depth

**For it:**
- Writers have the machinery and it is wired into every prompt: "stay consistent with them, or say plainly that
  you've changed your mind", "own your misses" (`agent_memory.py:143-170`).
- The takes extraction parses 3/3 on GLM (`GLM_UNIFICATION_MEASUREMENTS.md` §4).
- P8-16's best-rated surface, the presser ("Feel: very good"), is also the one whose speakers (the reporters)
  carry the most memory. That is suggestive, not causal.

**Gaps:**
- Counterparts carry nothing across meetings, as detailed in §1 point 2.
- **No evidence that memory improves how anything reads:**
  - JR's read of a memory block is not taken (`GLM_UNIFICATION_MEASUREMENTS.md` §1, "Memory summaries … not
    taken").
  - No ablation has ever been run, and nobody has measured how often writers actually call back to their
    takes.
  - The forward-looking share of the 2036 archive was 19% (`AGENT_WIRE_VOICE_PLAN.md` S5), but that measures
    post content, not memory use.

### 3.3 Persona and backstory

**For it:**
- P1-25/GM_TALK_VOICE: JR's complaint was "corporate-analyst filler" because "each GM's voice is a trait template
  in the same register" (`GM_TALK_VOICE_PLAN.md` Goal, S3).
- After the 32 speech cards and fact sheet v2, JR approved the transcripts. The cards are written "in speech
  terms, not adjectives" (`gm_voices.py:4`). That is the useful kind of backstory: how he talks and what he
  wants from the call, not his biography.

**Caveat:** that win is confounded with the mechanics fix and with fact sheet v2, which shipped in the same
fortnight. No card-vs-no-card ablation exists.

**Gaps:**
- Coaches, owners, players and prospects have no cards (§1 point 3).
- **No evidence** on whether longer biographies help. The repo's one data point, the analyst-register `voice`
  strings, is evidence that *adjective* personas pull every speaker into the same register.

### 3.4 Conversational mechanics

**For it:** this lever has the strongest evidence in the repo.
- **Agent Wire** (2026-10-31): replacing menus of moods with situation plus intent won 15–6 on the same model.
  JR still found that the posts "don't read like tweets" and that stock phrases recurred across accounts, so
  shape and repetition are the remaining problems (`AGENT_WIRE_VOICE_PLAN.md` spike).
- **GM talks:** before the unilateral engine, 7/7 talks agreed in 2 turns. After it, talks stalled and walked
  away (65.4% breakdown) and JR approved the transcripts (P1-25).
- **Pressers:** they copy real turn mechanics from a 175-presser corpus:
  - about 12 questions a presser, with longer pressers after losses;
  - follow-ups at about 12%, 5.8% after a blowout loss;
  - patience that binds after bad losses.

  P8-16 rated them "very good" (`PRESS_CONFERENCE_CORPUS.md` §5, §8; `LIVE_LEAGUE_CHECKS` §2).
- **Inbox talk** that decides nothing is guarded both ways (`voice.py:334-345`), so small talk cannot settle a
  deal by accident. That is consistency by construction.

**Gaps:**
- **Stakes that persist.** The inbox records an appraisal of how JR treated the counterpart (`appraisal`), but
  nothing reads it back into a later meeting (the relationship gap in §1 point 2).
- **Initiative.** The inbox *does* reach out (`scan` → triggers: TRADE_INTEREST, owner expectations, reporters),
  but there is **no evidence** on whether how often and when it reaches out feels right.
- **Fact gate versus callbacks:** see §1 point 5.

### 3.5 Latency

**Measured:** inbox 1.6–1.9 s live, p95 3.06 s on GLM; presser rounds ≈ 8 s; the fallback past the budget
(once, at 4.0 s, now 10.0 s). The newsroom step did not finish in ≥ 12 min.

**No evidence** on perceived wait. The only "feel" harm on record is the template fallback, which is a
content problem, not a waiting one. At week scale, latency is currently the *gate on everything else*: with no
live week published, no Agent Wire or article liveliness read can happen (P8-03, P8-07).

---

## 4. Ranked shortlist

Ranked by expected effect on how lifelike things feel, divided by effort and cost. Effect is my estimate from
the evidence above. Where an estimate rests on no evidence, the row says so.

| # | Lever | Expected effect | Effort | Running cost | Evidence strength |
|---|---|---|---|---|---|
| 0 | **Precondition: get one live week published** (P8-17's per-call timeouts and per-section budgets for the newsroom step) | unblocks every Agent Wire and article read | M (already owed) | none | measured blocker |
| 1 | **Cross-encounter memory for counterparts, with history on the sheet.** For the coach: his own last 2–3 presser quotes plus the reporters' questions he dodged. For each GM: a "history with CAR" line (past deals, walk-aways, leaks, rivalry) with the assets as sheet facts. For owners and players: the last expectation set and whether it was met. | **high** (callbacks and continuity; the writers already have it) | M: data exists in `press_conferences`, `gm_trade_proposals`, inbox threads; the work is the readers and the sheet keys | +200–600 tokens a call | structural gap is certain; effect **unmeasured** |
| 2 | **Speech cards for the other speakers**, coaches first (32, same schema as `gm_voices`), then owners | **medium-high** (distinct voices at the podium; the GM precedent) | S–M: authoring + JR's read; the schema, validator and template fallback exist | ~100 tokens a call | GM precedent, confounded |
| 3 | **Model-neutral prompt pass per site** (`GLM_UNIFICATION_MEASUREMENTS.md` §9.1), mainly Agent Wire shapes and stock-phrase bans | **medium** (closes the GLM gap if it is tuning, not the model) | M | none | 15–6 precedent on one model |
| 4 | **Persistent stakes**: feed the inbox appraisal and the deal history into a one-line "how you see them" for that counterpart, without waiting for the full relationships policy | **medium** (grudges and goodwill, consistent over time) | S if it is a plain-language summary from stored appraisals; L if it goes through `personality.relationships` with coefficients and tuning | ~50 tokens | **no evidence**; JR decision on the shortcut vs the policy |
| 5 | **A flagship model on the interactive surfaces only** (inbox, GM talk, coach) | **unknown**, possibly medium | XS (env vars `INBOX_MODEL`/`PRESS_MODEL`) | small dollars at < 300 calls/mo; allowance limit $15–30 | EQ-Bench only; **no Mu read** |
| 6 | **Latency work beyond the budget** (streaming, a typing cue, faster press rounds) | **low** today | M (frontend) | none | **no evidence** that 2–8 s hurts |
| 7 | **Longer biographies and backstories** | **low** on its own | S | tokens | the analyst-register precedent argues against adjective personas |

---

## 5. The cheapest experiments that would settle the ranking

All five are read-only on the archive or a scratch copy. Each is judged by a blind JR read with the key withheld,
the same method as `GLM_UNIFICATION_MEASUREMENTS.md` §8. They are listed in the order I would run them.

**E1. Memory ablation, the test that decides lever 1** (≈ 1 h, < $0.50).
- **What:** take 6 cases from `madden_2036`: 3 pressers by coaches with an earlier presser that season, and
  3 GM threads between two teams that already dealt. Write each prompt twice, once as built and once with a
  hand-assembled history block plus matching sheet keys. Run both on `glm-5.3-flash`.
- **Measure:** JR's blind preference; the count of callbacks; the **fact-gate pass rate** of each arm (does
  history raise the template share?).
- **Settles:** whether memory is worth building, and whether the gate needs history keys.

**E2. Model ceiling on the interactive surfaces, the test that decides lever 5** (≈ 1 h, < $1).
- **What:** the same 9 inbox cases as §8, plus 3 coach answers, on `glm-5.3-flash`, Muse Spark 1.3 and one
  flagship (GLM-5.3 or Kimi K3.1 Pro) through `tools/llm_compare`. Record p95 latency against the 10 s budget.
- **Settles:** whether "just a better model" is true *where JR actually talks*. If the flagship wins by a wide
  margin, it is affordable at this volume. If the result is a wash, as GLM vs Gemini was, the model is not the
  lever.

**E3. Coach voice-card distinctiveness, the test that decides lever 2** (≈ 2 h including authoring 4 cards).
- **What:** write cards for 4 contrasting coaches and generate the same presser for each, with and without the
  card.
- **Measure:** can JR tell which coach is speaking? Score it as a matching test (4 transcripts to 4 card
  summaries), not as a preference.
- **Run the same test on 4 GMs** (card vs `template_card`) to put a number on the existing precedent.

**E4. The prompt × model 2×2 on Agent Wire, the test that decides lever 3** (≈ 2 h, < $1).
- **What:** the Gemini-tuned prompts against a model-neutral pass, on Gemini and GLM, over 20 posts from the
  2035 week 9 capture.
- **Settles:** whether the 46–35 gap is the model or the tuning. This is `GLM_UNIFICATION_MEASUREMENTS.md`
  §9.1 made concrete.

**E5. Wait tolerance, the test that bounds lever 6** (one live presser, about 10 minutes of JR's time).
- **What:** during the next live presser walk, JR notes whether the ≈ 8 s round reads as "thinking" or as
  "broken".
- **Bonus check:** count the `template (…budget…)` log lines over a P3-08 replay, which tells us how often
  latency still costs the model's words.

Taken together, E1 and E2 answer JR's question as posed ("is it a better model, or more history?") in one
afternoon for about $1.50.

### 5.1 Results — the 2026-11-13 run (`liveliness-e1-e2`)

**Both experiments ran on the models §5 names.** The Go allowance was exhausted at first (`429`, weekly
100%); JR turned on Extra Usage and both ran in full: **E1** on `glm-5.3-flash`, **E2** on
`glm-5.3-flash`, `muse-spark-1.3-contributor` and `glm-5.3`. Cost **$0.2196** (E1 $0.059041 including its
two seeds, E2 $0.160535), plus an earlier `$0.0708` calibration pass on `gemini-3.8-flash` while Go was
down — kept below because the callback pattern repeats on both models. **E1's raw file was later overwritten**
(§5.1.3), so its figures are as recorded rather than re-checkable; a fresh, immutable E1 re-run is in §5.1.3b.

**Short answer to JR's question: on these two sites, "a better model" is not a lever you can buy, and
memory does not work through the fact gate as it stands.**

1. **Latency decides E2 before quality does.** Muse Spark's p95 is **33.2 s** and GLM-5.3's **13.2 s**
   against the **10 s** inbox budget; only `glm-5.3-flash` fits (3.75 s). The extra time is thinking tokens
   **mostly on the inbox turns** — Muse 19,681 inbox / 2,987 coach, GLM-5.3 8,465 / 1,532, the flash ~0
   (39) — and the 10 s budget applies to exactly those inbox turns. And it was not close on the read either:
   blind, JR gave the production model **7 of 12 firsts** against the flagship's 3.
2. **On the presser the flagship costs 43× per call** — $0.146 vs $0.0034 for the same twelve prompts —
   mostly because the flash's three coach calls were **30,464 / 29,376 / 2,176 tokens served from cache**
   against **9** for the flagship. The coach prompts themselves measure **30,650, 30,462 and 2,890 tokens**
   (the Macdonald case is small), not "35k each".
3. **Memory moved one thing: callbacks.** Six cases, one call an arm: **0 explicit callbacks as built, 1
   with the history block**. It did not change the template share in any way that survives production's own
   fallback path.

#### 5.1.1 The archive is thinner than §5 assumed

The assumptions in E1's first line do not survive contact with the data:

- **`madden_2036` has no `press_conferences` and no `inbox_threads` table.** It also predates the GM
  voice-card columns: `gm_trade_engine.read_books` fails on `gm_profiles.voice_card`, and `db.migrate apply`
  on a copy of it fails on schema drift (a view depends on a column a later migration drops). **Today's GM
  prompt code cannot be run against the 2036 archive at all**, so the "as built" arm of a 2036 GM case has
  to be assembled from the current writer's own prompt builder over hand-built facts.
- **Presser transcripts exist only from 2026.** `madden_mu2026` holds four completed pressers (weeks 1–2)
  and `madden_press_scratch` one full 18-turn presser. **No coach in any database has two completed
  pressers**, so "3 pressers by coaches with an earlier presser that season" cannot be drawn from real
  transcripts; a week-1 presser has to be produced by the same production prompt from the real week-1 facts.
- **No database has a team pair with an executed deal followed by a later talk.** The only repeated pairs in
  the archive are CAR–KC (weeks 4 and 7, both collapsed) and SF–LAR (twice in week 8, both collapsed).

#### 5.1.2 The six cases and every substitution

Each arm is one production prompt, one model call. The history arm differs from the as-built arm in exactly
two places: one inserted prompt section, and the matching fact-sheet keys (so a callback is gate-legal).

| Case | Source (real data) | As built (arm A) | History arm (arm B) adds |
|---|---|---|---|
| `coach_campbell_w2` | DET's Dan Campbell, week-2 opener, `madden_mu2026` presser 66 | `press_agents._coach_prompt(..., "OPENING")` on the real week-2 sheet | his week-1 words + the week-1 result, plus the week-1 numbers/names on the sheet |
| `coach_stefanski_w2` | ATL's Kevin Stefanski, week-2 opener, presser 67 | same | same |
| `coach_canales_w2` | CAR's Dave Canales, week-2 opener, presser 68 (FAILED status, real facts) | same | his **real** week-1 answers (presser 47) |
| `gm_car_kc_w7` | 2036 proposal 18 (KC→CAR, REJECTED), week 7 | `gm_writer._line_prompt` with a sheet in `build_fact_sheet`'s shape | the week-4 CAR–KC package that went nowhere (proposal 3) |
| `gm_sf_lar_w8` | 2036 proposal 21 (SF–LAR, REJECTED), week 8 | same | the SF–LAR package that collapsed earlier the same week (proposal 24) |
| `gm_phi_lv_w8` | 2036 proposal 22 (PHI–LV, REJECTED), week 8 | same | PHI's two executed deals that fortnight (DEN week 6, BAL week 7) — a **reputation** line, not history with this GM |

The two generated week-1 openers (Campbell, Stefanski) are real production `OPENING` turns over the real
week-1 fact sheets, generated by the same model as the arms; they are stored in `raw_e1_*.json` under
`seeds` so the history block can be audited. The third GM case is the weakest: it is the only "already
dealt" shape the archive supports, and it is not a memory-with-this-counterpart test.

**The GM arm's voices are template cards, and it is audible.** `madden_2036` predates the voice cards, so
every GM in these cases ran on `gm_voices.template_card(traits)` — the 32 authored cards exist only from
2026. The card's tics come through verbatim: the four replies from the two **high**-aggressiveness GMs
(Holt 0.84, Langford 0.70) all end *"that is where I am at"*, the high band's recorded tic, and one borrows
its sample line (*"put a real number on the table"*); the two replies from the **mid**-band GM (Whitfield
0.51) open *"Fair enough"* and close *"what else do you have"*, the mid band's tics. That does not weaken
the ablation — the card is identical in both arms, so JR's preference is a preference about *substance* —
but the arm cannot be read as a voice test, and a voice re-read needs authored cards for these three GMs
(E3's work) or a franchise with both authored cards and a real repeat pair (none has one yet).

#### 5.1.3 E1, measured (`glm-5.3-flash`, one call per arm, 12 calls + 2 seeds)

> **Artifact note (audit-16 F-1).** This run's raw file, packets and keys were **overwritten at 17:27** by a
> VOICE_OPENER rerun, because `tools/liveliness_experiment/run.py` wrote fixed filenames. The figures below are
> as recorded at 15:41 and are **not re-checkable**; only the 14:47 Gemini calibration file survives. A new E1
> run now exists at a timestamped directory (§5.1.3b), and the runner can no longer overwrite an artifact.

| Arm | Strict gate pass | Coach turn once production's sentence filter runs | Explicit callbacks |
|---|---|---|---|
| A — as built | **1/6** | 6/6 keep 62–105 words (no template) | **0/6** |
| B — history + sheet keys | **3/6** | 6/6 keep 62–92 words (no template) | **1/6** |

- **The one callback is the GM case it should be.** `gm_sf_lar_w8` arm B: *"we already danced on this earlier
  in the week and you came back lighter"* — a direct callback to the earlier package, gate-legal because the
  earlier assets were on the sheet. `gm_car_kc_w7` arm B also *used* the history's facts ("Bayless is a young
  edge with two years on his deal") without naming the earlier meeting. Nothing in arm A does either.
- **Read the strict gate column carefully.** Arm A's two GM failures are `style: over 45 words`, which
  production retries once with the reason attached; arm B's replies were shorter. So the 1/6 → 3/6 gap is
  mostly a length effect from having something concrete to say, not the fact gate opening up.
- **On the coach side the gate is not raising the template share — it is editing true statements out.** All
  six coach turns keep their words under `_passing_sentences`; what gets dropped are real sentences the
  checker misreads (§5.1.5). That is the opposite of §1.5's fear and worse in a quieter way: the coach sounds
  vaguer, not more canned.
- Median 4.15 s, p95 **10.45 s**, max 17.75 s on a coach opener — over the 10 s inbox budget even on the
  production model, because these prompts are 59k–64k tokens.

**Post-build reads (2026-11-13, after the voice-register batch).** The prompts changed, so the two E1 reads
below were repeated: the GM arm went **3–0 to the history block** and the presser openers 2–1 to the as-built
arm, i.e. history 4, as built 2 (recorded in `docs/done/VOICE_OPENER_AND_ENDING_PLAN.md` §9). The first read,
taken before the batch, was 3–3. The callback the history block supplies now lands on the side with something
concrete to say, which is the strongest signal for lever 1 in this document.

**On Gemini the same six cases gave 4/6 vs 4/6 and 0 vs 1 callback** in the 14:47 calibration (before the gate
fixes), with the callback on the same case (`gm_sf_lar_w8`). Two models, same shape: memory surfaces once, and
does not move the gate. The post-fix Gemini re-run is §5.1.3b.

**JR's blind read** (six cases, two shuffled versions, key withheld until he had ranked all six):

| Surface | As built | History |
|---|---|---|
| GM replies (3 cases) | 0 | **3** |
| Presser openers (3 cases) | **3** | 0 |

He took the history arm in every GM case and the as-built arm in every presser opener — and his SF–LAR
pick was the version carrying the explicit callback, so the callback read as a man remembering, not as a
device. Two caveats matter more than the score:

- **n = 3 a side, one read, one model.** A clean 3–0 each way is suggestive, not settled; a second read on
  fresh cases costs about $0.06 and would settle it.
- **The coach arm tests memory on the wrong turn.** The archive has no week-2 presser with questions, so
  every coach case is an *opening statement* — and an opener is about the game just played, not about last
  week. A coach's continuity shows in his **answers** ("we said we'd fix the run defence — we did"), which
  this run could not test. The 0–3 on openers is therefore not evidence against presser memory; it is
  evidence that openers are the wrong place to look. The follow-up needs answer turns, which means a live
  week-2 presser or the generated-transcript route (both cheap; see §5.1.8).

#### 5.1.3b The E1 re-run (2026-11-13 19:08, Gemini route), and the immutable artifacts

The Go allowance is capped until 16 Nov, so E1 was re-run on **`gemini-3.8-flash:low`**. It wrote a **new**
directory, `verify_output/liveliness_e1e2/e1_20261113_190813/` — never over the 14:47 files — and the runner
now creates a fresh `$OUT/<exp>_<stamp>/`, opens every artifact exclusively (`open(..., "x")`) and leaves it
read-only (`chmod 0444`), refusing a non-empty `--out`. **The 17:27 overwrite cannot recur.**

This is not a replication of the 15:41 `glm-5.3-flash` run: it ran after the §5.1.5 gate fixes landed, so
the gate it measures is the fixed one.

| Arm | Strict gate pass | Coach words kept | Explicit callbacks |
|---|---|---|---|
| A — as built | **6/6** | 167–189 (no template) | **0/6** |
| B — history + sheet keys | **6/6** | 152–173 (no template) | **2/6** |

- **All twelve calls pass the gate now.** The 14:47 Gemini calibration failed four of twelve on exactly the
  `Amon-Ra St.` and `"2-0"` defects §5.1.5 records as fixed; the re-run does not reproduce them, which is
  evidence the fixes work — and a reason the old 4/6-vs-4/6 figure cannot be compared to 6/6-vs-6/6 as if
  nothing else changed.
- **Memory again surfaces only in the GM cases**, and in two of the three: `gm_car_kc_w7` — *"We couldn't
  close anything back in week four, either"* — and `gm_sf_lar_w8` — *"You offered a fourth earlier this week
  and now you want Otis for a fifth and a seventh?"* The coach arms carry no callback.
- **Latency and cost:** median 3.35 s, p95 4.61 s, max 8.13 s (the Canales opener); 61.7k–63.9k input tokens
  on the coach prompts; **$0.0586** for the twelve calls and **$0.0107** for the two seeds at the runner's
  Gemini price table. No JR blind read was taken on this run.
- **What it settles:** with a fixed gate, memory neither raises nor lowers strict-gate pass (6/6 both arms),
  and it still produces the GM callbacks; the historical "history raises the gate pass" claim
  (1/6 → 3/6) was a style-length effect that the gate fix removed. What it does **not** settle: anything
  about JR's preference, and the coach-answer turn (§5.1.3's second caveat).

#### 5.1.4 E2, measured (12 cases × 3 models; the p95 is the number that matters)

| Model | Inbox gate | Coach gate (strict) | Coach words kept | Median | **p95** | Max | List cost, 12 calls |
|---|---|---|---|---|---|---|---|
| `glm-5.3-flash` (prod) | 8/9 | 3/3 | 71–84 | 2.79 s | **3.75 s** | 4.14 s | **$0.0034** |
| `muse-spark-1.3-contributor` | 9/9 | 3/3 | 62–74 | 15.96 s | **33.16 s** | 34.85 s | $0.0115 |
| `glm-5.3` (flagship) | 8/9 | 0/3 | 45–99 | 8.95 s | **13.23 s** | 26.46 s | **$0.1457** |

- **Against the 10 s inbox budget: Muse fails by 3.3× and the flagship by 1.3×.** The cause is thinking
  tokens on the same prompts, and they sit **mostly on the inbox turns** — Muse 19,681 inbox / 2,987 coach,
  GLM-5.3 8,465 / 1,532, the flash ~0 (39 inbox). That is the surface the 10 s budget applies to. Both fall
  back to the template well before a caller would notice anything but the wait, so the model's words are
  never heard.
- **The press-site cost is the second wall**: $0.1457 of the flagship's $0.146 is the three coach calls, on
  measured prompts of **30,650, 30,462 and 2,890 tokens** (not 35k each). The 43× is mostly **caching**: the
  flash's three calls had 30,464 / 29,376 / 2,176 tokens served from cache against 9 for the flagship. At 32
  pressers a week (12–14 coach turns each, 1,660–1,940 calls a month) that **extrapolates, at list prices
  with the cache each model actually got, to $76–$89/month** for the flagship against **$1.7–$2.0** for the
  flash (or $7.6–$8.9 uncached). §3.1's "single-digit dollars at 2–4× list" assumed ~300 calls a month.
- The inbox prompts stay small (**297–584 tokens**), so the flagship *is* affordable there (~**$0.0053** a
  call) — it just does not fit the clock.
- The one inbox failure the flash and the flagship share (`inbox_lb_reject`) is the contract-gate defect in
  §5.1.5, not the model: Muse passes it because it never used the phrase "final year".

**JR's blind read** (twelve cases, three shuffled versions each, key withheld until he had picked all
twelve):

| Model | Firsts | Points (3 / 1 / 1) |
|---|---|---|
| `glm-5.3-flash` (production) | **7** | **26** |
| `glm-5.3` (flagship) | 3 | 18 |
| `muse-spark-1.3-contributor` | 2 | 16 |

**The production model wins its own comparison.** It took seven of twelve firsts, and the split by surface
is sharper than the total: **inbox 7–2–0 to the flash**, **coach answers 2–1–0 to Muse** (three cases, so
that half is a hint, not a result — and the flash's answers were the shortest of the three).

**Two of his twelve winners are versions the gate would throw away, and both losses are checker defects,
not model errors.** His LB-rejection pick is the flagship's *"I'm in my final year…"* — killed by the
`final year` defect below; his Macdonald pick is the flagship's *"311 in the air but only 91 on the ground"*
— killed by the stat-subject defect. Ten of the twelve picks pass the gate; the two that do not are the two
places where the prose and the checker disagree about a true fact. **The gate and the writer are arguing,
and the gate is winning.**

**What E2 settles:** buying a bigger model for the interactive sites does not work as posed — not on latency,
not on the press site on price, and **not on JR's read either**. **What it does not settle:** the presser
half (three coach answers, where Muse and the flagship both beat the flash and where the sample is too small
to act on).

#### 5.1.5 The gate is now the top lever, and it has five defects

Each of these turns a true line into a template or a vague one. Several were hit by more than one model, though
the surviving files no longer let that be shown for every defect: some appear only in the 14:47 Gemini
calibration, which is a separate run. They matter more than the model or the history block. All five were
traced to code and fixed with tests in the VOICE_REGISTER_AND_FACT_GATE plan; the E1 re-run (§5.1.3b) now
passes the gate on every arm.

1. **CONTRACT replies cannot say "final year".** `validate_rationale` wants the player in `sheet["assets"]`,
   but `voice._sheet` fills `assets: []` for every kind except `GM_TALK`, while `contract` facts carry
   `years_left: 1`. Repro: `voice.check("This is the final year of your deal…", {…"years_left": 1…},
   "REJECTED", contract)` → `(False, "'final year' but no player in the deal is in his last year")`.
2. **Hyphenated and initialed names are split.** `Amon-Ra St. Brown` is reported as `"Amon-Ra St."` and
   `"St. Brown"`, both "not a name in the fact sheet".
3. **A stat is matched to the wrong subject.** "297 yards" (the QB's, correct) is checked against the team's
   449; "311 yards" against 431; "83 yards" recorded as `0`.
4. **A period score is checked against the full-game score.** "we won the second half 24-6" (true) is
   rejected against `CAR 15-34 ATL`.
5. **The coach's own record is not on his sheet**, so "we're 2-0" is always rejected; and `"Give Maxx"` is
   read as a name.

#### 5.1.6 The repetition JR heard is in the prompt, not the models

JR's note after the reads: both sets were broadly good, but the same stock phrases kept coming back —
"give credit to the other team", "that's on me". Measured over the 15 presser texts this run produced
(9 cases × up to 3 models, the Gemini calibration included):

| Phrase | Texts | Cases | Models |
|---|---|---|---|
| "that's on me" | 11 | **7 of 9** | all four |
| "give credit / credit to" | 7 | 5 of 9 | all four |
| "get back to work" | 9 | **7 of 9** | all four |
| "look at the tape/film" | 9 | **7 of 9** | all four |

Same phrases from every model, which points at the input. It is the input:

- **`COACH_GUIDANCE` quotes the phrase.** It literally reads *"Take blame rarely and briefly, usually in a
  loss when the room expects it (\"that's on me\"), then move on"* (`newsroom/press_agents.py:799-806`). The
  model copies the example word for word — the same failure mode the brainstorm already flags for adjective
  personas (§3.3): a sample in the prompt becomes the speaker's tic.
- **`COACH_TASKS["OPENING"]` asks for "one thing you will look at"**, which comes out as "we'll look at the
  tape".
- **The transcript teaches it too.** In the answer cases the presser's own earlier answers are in the prompt,
  and they already contain the phrase (Hafley's transcript has "that's on me" and "look at the tape";
  Macdonald's has "give credit", "get back to work", "look at the tape"), so a coach imitates himself inside
  one presser.
- **Nothing removes it.** `gm_writer.check_style` bans filler and repeats for the GM path; **the coach path
  has no style check at all** — `_validate_coach_reply` checks shape, word count and facts, never phrasing.
  So the only thing standing between the guidance and the podium is the model's taste.

The fix is the Agent Wire pattern, and it plugs into machinery the coach path already has (one retry, then
sentence-trimming):

1. **Stop quoting the sample.** Replace the parenthetical with the behaviour ("take the blame once, in a
   loss, briefly, then move on") — never a phrase the model can lift.
2. **Add a coach stock-phrase list** (`get back to work`, `look at the tape`, `that's on me`, `give credit
   to`, `one game at a time`, `complementary football`) to the existing retry, as a `problems` entry.
3. **Add the within-presser repetition rule** the GM writer already has: if the phrase is already in this
   presser's transcript, reject it. That fixes the self-imitation without touching the prompt.
4. Re-read six coach answers after the fix (one `tools.liveliness_experiment` run, ~$0.01) — the same
   blind method, so the before/after is comparable.

This is worth doing **before** the coach voice cards (E3): cards plus a stock-phrase list is the combination
that made GM talks pass JR's read in P1-25, and cards without it would spend the authoring on tics.

#### 5.1.7 Register: first names, and picks said out loud

JR's second note, after the reads: people around a team refer to each other by **first name** ("Maxx",
"Jaelan", "Bijan" — they know who they mean), and a pick in speech is **"your 2028 first"**, never
`2027 R2 (CAR)`. The parentheses read like a database row, because that is what they are.

Both come from the sheet, and both are measurable in this run's 62 texts:

- **`pick_label` renders `2037 R3 (KC)`** (`engines/gm_trade_engine.py:1997`), and `asset_label` renders
  **`CB Tariq Woolen 86`** (`:2002`). `message_move` puts those strings into the prompt as *"Your side gets:
  … "*, so the GM repeats them: **2 of 62 texts** carry the raw notation ("just the 2027 R2 (CAR) alone").
- **Nothing tells the writer to shorten a name**, and the fact sheet carries `"name": "Tariq Woolen"`, so
  the model copies it — **20 of 62 texts use a full name**, and inconsistently: the same three models wrote
  both "Maxx Crosby" and "Maxx", "Bijan Robinson" and "Bijan".

Neither is a gate problem: a bare first name passes both checkers (verified —
`press_facts.check_line("Maxx won that one-on-one clean.", hafley_sheet, …)` → `[]`, and
`validate_rationale("Otis is 25 and proven.", …)` → `(True, None)`), so the fix is safe to make without
touching the fact gate.

The fix, at the source:

1. **A spoken rendering next to the precise one.** `spoken_pick(b, pick, for_team)` → *"your 2028 first"*,
   *"their 2027 third"*, and *"a 2028 first (via Carolina)"* only when the origin matters; a short *_"a
   third"_* when the round is all that is being said. `spoken_name(full)` → *"Amon-Ra"*, *"T.J."*, *"Maxx"*,
   handling `Jr./Sr./III` and taking the first name only, with the last name kept for the rare collision
   (two players on one roster sharing a first name). **`steps_text` and the Madden instructions keep the
   precise form** — that path is a UI JR follows, not speech.
2. **Two lines in the writer prompts**: *"Refer to people by first name only; you both know who you mean"*,
   and for picks, *"say it the way you would out loud: 'your 2028 first', not a table entry"*. Apply to
   `gm_writer._line_prompt`, `press_agents._coach_prompt`, and the inbox kinds' voice lines.
3. Leave the sheet's own `assets[].name` as the full name: it is the gate's key and the reference. Only the
   *spoken* labels and the instruction change.

Cheap, and it is the kind of tell that makes a blind read say "a person wrote this" without any model
change at all — which is why it belongs in the same batch as the stock phrases, not in a later plan.

#### 5.1.8 What to do next, in order

1. **Fix the five gate defects** (§5.1.5) as one builder batch, before any counterpart-memory or model
   work. Until they are fixed neither lever can show up in output — E1's history block and E2's flagship
   both lost to the checker, and JR's two favourite lines of twelve are lines it would delete.
2. **De-stock the coach prompt** (§5.1.6): stop quoting "that's on me", ban the coach stock phrases in the
   existing retry, and add the within-presser repetition rule the GM writer already has. Cheap, and it has
   to land before E3's cards or the authoring will be spent on tics.
3. **Speak like a person, not a table** (§5.1.7): `spoken_pick`/`spoken_name` for the writer prompts and
   the move labels, plus the two instruction lines. Two of 62 texts leaked `2027 R2 (CAR)` and 20 of 62
   used a full name, so this is a small, safe, high-tell fix — and it asks nothing of the fact gate.
4. **Drop lever 5 as posed.** The flagship lost JR's read (3 firsts to the flash's 7) as well as the clock
   (p95 13.2 s) and the price (~$76–89/month extrapolated at full press volume). The one thread left is the presser:
   Muse and the flagship both beat the flash on three coach answers — worth a proper E3-sized read on
   answer turns, not a routing change.
5. **Lever 1 stays the plan, with a shape change**: the first unit is a *history → sheet-key adapter* (the
   facts the gate actually reads: player lines, asset entries), not a prompt block. The prompt block alone
   produced one callback in six cases — but it won all three GM cases, so the direction is right and the
   plumbing is what is missing.
6. **A voice re-read of the GM arm needs authored cards** (§5.1.2); today those cases speak from
   `template_card` tics. That is E3's work and it is the cheapest way to make any of this measurable as
   voice rather than substance.

#### 5.1.9 Where everything is

- **E1 re-run (the only live E1 evidence):** `verify_output/liveliness_e1e2/e1_20261113_190813/` —
  `raw_e1_gemini-3-8-flash-low.json`, `packet_e1.md` and `KEY_e1.json`, created exclusively and read-only.
  The runner makes a stamped directory per run (`$OUT/<exp>_<stamp>/`) and refuses to overwrite (§5.1.3b).
- Blind packets: `verify_output/liveliness_e1e2/packet_e1.md` (six cases, two shuffled versions) and
  `packet_e2.md` (twelve cases, three shuffled versions); their `KEY_*.json` files. Both reads are done and
  recorded above; the keys are now only provenance. **These are the 15:41 packets**, kept as they are; the
  17:27 files of the same names were the VOICE_OPENER rerun, not this experiment.
- Raw call records (prompts, tokens, latency, gate verdicts, the two generated seeds):
  `raw_e2_glm-5-3-flash-muse-spark-1-3-contributor-glm-5-3.json`, the earlier Gemini calibration pair, and
  the E1 re-run above (all git-ignored). **`raw_e1_glm-5-3-flash.json` is not the 15:41 E1 run** — it was
  overwritten at 17:27, which is why §5.1.3's `glm-5.3-flash` figures are as-recorded only.
- Case set and runner: `tools/liveliness_experiment/cases.py`, `tools/liveliness_experiment/run.py`
  (read-only on the databases; every connection carries `default_transaction_read_only`).
- Cost: **$0.2196** for the run as specified (E1 $0.059041, E2 $0.160535) and **$0.2904** including the
  earlier Gemini calibration, plus one aborted E2 start (a few calls, under $0.02). The E1 re-run (§5.1.3b)
  cost a further **$0.0693** (12 calls $0.0586 + two seeds $0.0107). The $3 cap was never approached.



---

## 6. Recommendation

**JR's rulings (2026-11-13):** run **E1** and **E2**. Lever 4 (persistent stakes) **waits for the full
relationships policy** (`personality/relationships.py` with coefficients); no plain-language shortcut.

1. **Don't upgrade the model across the board.** The evidence doesn't support it, and the newsroom can't afford
   it. Run **E2** before deciding anything about the model on the inbox and press sites. Those are the one place
   where a better model is cheap enough to just buy. **E2 has since run (§5.1.4):** the flagship (p95 13.2 s)
   and Muse (p95 33.2 s) both blow the 10 s inbox budget, and on the presser the flagship costs 43× per call,
   so "just buy a better model" does not survive contact with the two walls.
2. **Run E1 first.** If history wins JR's blind read *and* survives the fact gate, the next `/propose` is
   **counterpart memory**: coach press history plus GM-to-team history plus owner and player expectations,
   with the history facts put on the sheet. That is the lever with the biggest structural gap. **E1 has since
   run (§5.1.3):** history produced 1 callback in 6 cases and no template-share change, and the gate — not the
   prompt — is what eats the difference (§5.1.5). JR's read put history **3–0 on the GM cases** and 0–3
   on presser openers (§5.1.3), so the direction holds and the plumbing is what is missing.
3. **In parallel, author coach speech cards** (E3, then 32 cards for JR's read). It is the cheapest persona win
   and copies a pattern JR has already approved — but do the stock-phrase and register fixes
   (§5.1.6–§5.1.7) first, or the cards will spend their distinctiveness on the same four phrases and the
   same full names every model already reaches for.
4. **Keep latency as a budget, not a project**, until E5 says otherwise. Finish P8-17's newsroom timeouts,
   because without a live week there is nothing to judge.
5. **Decide separately** (JR): whether persistent stakes (lever 4) go through the relationships policy, which
   needs coefficients and tuning, or through a plain "how you see them" line built from stored appraisals and
   deals, which is a shortcut that bypasses that design.

---

## 7. Where there is no evidence (say so before anyone builds)

- Whether memory, any memory, improves JR's read of anything. **Partly answered (§5.1.3):** history won
  all three GM cases and lost all three presser openers, on one read of six cases.
- Whether voice cards alone, without the mechanics fix, improved GM talks (confounded in P1-25).
- How a flagship model *reads* on Mu's interactive prompts. **Answered (§5.1.4):** both are measured — its latency fails the budget
  (p95 13.2 s against 10 s) and JR's blind read put it **behind** `glm-5.3-flash` (3 firsts to 7, §5.1.4).
- Whether ≈ 8 s presser rounds feel slow.
- Live press volume and cost once every presser runs weekly: **extrapolated from 12 calls, cache as observed**
  — at list prices and 1,660–1,940 coach calls a month, $76–89/month for a flagship against $1.7–2.0 for
  `glm-5.3-flash` with the cache it actually got ($7.6–8.9 uncached) (§5.1.4).
- Whether the inbox's initiative (how often and when counterparts reach out) feels right.
- Anything about live Agent Wire or article liveliness: no live week has been published (P8-02 live half,
  P8-03, P8-07).
