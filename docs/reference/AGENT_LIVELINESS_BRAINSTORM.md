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

**Headline: E1 and E2 could not run on the models this section names.** Every OpenCode Go model answered
`429 GoUsageLimitError` — `tools.go_usage` read *weekly 100% (resets Nov 16), month 50%* — so
`glm-5.3-flash`, `muse-spark-1.3-contributor` and `glm-5.3` were all unavailable. What did run is a
**calibration pass on `gemini-3.8-flash` (`:low`, cash)**: it exercises the whole experiment end to end
(cases, arms, production gates, blind packet) but it cannot answer the model question. Total spend
**$0.0708** of the $3 cap. The arms §5 specifies are estimated at **≈ $0.25**, so money is not the
constraint; the Go allowance is. §5.1.5 is the one command that runs them.

#### 5.1.1 The archive is thinner than §5 assumed

Read this before anyone plans lever 1. The assumptions in E1's first line do not survive contact with the
data:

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
week-1 fact sheets; they are stored in `raw_e1_*.json` under `seeds` so the history block can be audited.
The third GM case is the weakest: it is the only "already dealt" shape the archive supports, and it is not
a memory-with-this-counterpart test.

#### 5.1.3 E1, measured (Gemini 3.8 Flash `:low`, one call per arm, 12 calls + 2 seeds)

| Arm | Fact-gate pass | Explicit callbacks | Median / p95 | Cost |
|---|---|---|---|---|
| A — as built | **4/6** (66.7%) | **0/6** | 2.61 s / 3.98 s | $0.0581 (both arms, incl. seeds) |
| B — history + sheet keys | **4/6** (66.7%) | **1/6** | (same run) | — |

- The one callback is the GM arm's best case, `gm_sf_lar_w8`: *"you came down from the four we talked about
  earlier this week to a five and a seven?"* — a real callback to the earlier package, and it passed the
  gate because the earlier assets were on the sheet. Nothing in arm A does this.
- **History did not raise the gate pass rate, and it added two new failures.** Both arm-B failures are the
  callback itself: `"98 yards"` and `"83 yards"` were rejected because `press_facts.check_stat_phrases`
  reads a *player line* for a stat, and a quote from last week's presser is not one. Putting the week-1 score
  and margin on the sheet was not enough; a remembered **stat** needs the week-1 line in the sheet, not the
  number. That is §1.5's prediction confirmed on the one model available.
- Two gate failures are not about memory at all and are worth fixing whatever lever wins: the checker splits
  `Amon-Ra St. Brown` into `"Amon-Ra St."` + `"St. Brown"` and rejects both, and a coach's own **record**
  (`"2-0"`) is not on the sheet, so every record claim is a template.
- **What this settles:** the machinery works and the gates are the binding constraint, not the prose. It does
  **not** settle whether history wins JR's read, because one model and one call per arm is not a preference
  test, and JR's read of the six cases has not happened yet (`packet_e1.md`, key withheld).

#### 5.1.4 E2: the part that does not need Go models

The 12 prompts are built and the harness is wired to the production gates: the nine inbox cases of §8
(reconstructed by name — the originals were never saved) over `voice.prompt()` with each kind's own module,
and three **real** reporter questions from real transcripts (Hafley, Canales, Macdonald).

A single-arm Gemini baseline over that set: **11/12 passed the production gate**, p95 **2.88 s** and max
3.01 s against the 10 s inbox budget, $0.0127. The one failure is a real catch (`"91 yards"` where the sheet
records 311 pass yards).

**The finding that survives without the Go models is the cost side of lever 5.** The presser coach prompt is
not "~+200–600 tokens" (§3.1): measured, it is **33k–64k input tokens a call**, because the sheet carries
every name and number in the league.

| Model (list) | $ per coach turn (35k / 63k) | $ per week, 32 pressers × 12–14 coach turns | $ per month |
|---|---|---|---|
| `glm-5.3-flash` (prod) | $0.0053 / $0.0095 | $2.0–$4.1 | **$9–$18** |
| `muse-spark-1.3-contributor` | $0.0035 / $0.0063 | $1.3–$2.7 | $6–$12 |
| `glm-5.3` (flagship) | $0.049 / $0.088 | $18.9–$37.9 | **$82–$164** |
| `kimi-k3.1-pro` | $0.070 / $0.126 | $27–$54 | $117–$234 |

That is the first number for the gap §7 lists as "live press volume and cost once every presser runs
weekly", and it decides the shape of lever 5: **a flagship is affordable on the inbox and GM talk — those
prompts are ~0.3–1.1k tokens, about $0.0002–$0.0015 a call on `glm-5.3` — and is not affordable on the
presser** at 9–16× the flash. If E2 later shows the flagship reads much better, the shape to buy is
flagship-in-the-inbox-only, not flagship-everywhere.

#### 5.1.5 Running the specified arms

Once Go is back (or Extra Usage is on), from the repo root:

```
python3 -m tools.liveliness_experiment.run e1 --models go:glm-5.3-flash
python3 -m tools.liveliness_experiment.run e2 \
    --models go:glm-5.3-flash go:muse-spark-1.3-contributor go:glm-5.3
```

Estimated ≈ $0.25 together (the flagship coach turns dominate), well inside the $3 cap. Each run writes
`raw_<exp>_<models>.json`, a blinded `packet_<exp>.md` and a separate `KEY_<exp>.json` under
`verify_output/liveliness_e1e2/`. JR reads the packet first and opens the key after.

#### 5.1.6 Where everything is

- Blind packet: `verify_output/liveliness_e1e2/packet_e1.md` (six cases, two versions each, shuffled
  per case), key `KEY_e1.json` — **do not open until the read is done**.
- Raw call records with prompts, tokens, latency, gate verdicts and the two generated seeds:
  `raw_e1_gemini-3-8-flash-low.json`, `raw_e2_gemini-3-8-flash-low.json` (both git-ignored).
- Case set and runner: `tools/liveliness_experiment/cases.py`, `tools/liveliness_experiment/run.py`
  (read-only on the databases; every connection carries `default_transaction_read_only`).


---

## 6. Recommendation

**JR's rulings (2026-11-13):** run **E1** and **E2**. Lever 4 (persistent stakes) **waits for the full
relationships policy** (`personality/relationships.py` with coefficients); no plain-language shortcut.

1. **Don't upgrade the model across the board.** The evidence doesn't support it, and the newsroom can't afford
   it. Run **E2** before deciding anything about the model on the inbox and press sites. Those are the one place
   where a better model is cheap enough to just buy.
2. **Run E1 first.** If history wins JR's blind read *and* survives the fact gate, the next `/propose` is
   **counterpart memory**: coach press history plus GM-to-team history plus owner and player expectations,
   with the history facts put on the sheet. That is the lever with the biggest structural gap.
3. **In parallel, author coach speech cards** (E3, then 32 cards for JR's read). It is the cheapest persona win
   and copies a pattern JR has already approved.
4. **Keep latency as a budget, not a project**, until E5 says otherwise. Finish P8-17's newsroom timeouts,
   because without a live week there is nothing to judge.
5. **Decide separately** (JR): whether persistent stakes (lever 4) go through the relationships policy, which
   needs coefficients and tuning, or through a plain "how you see them" line built from stored appraisals and
   deals, which is a shortcut that bypasses that design.

---

## 7. Where there is no evidence (say so before anyone builds)

- Whether memory, any memory, improves JR's read of anything (memory-block read not taken; no ablation).
- Whether voice cards alone, without the mechanics fix, improved GM talks (confounded in P1-25).
- How a flagship model reads on Mu's interactive prompts, and its latency under the 10 s budget.
- Whether ≈ 8 s presser rounds feel slow.
- Live press volume and cost once every presser runs weekly.
- Whether the inbox's initiative (how often and when counterparts reach out) feels right.
- Anything about live Agent Wire or article liveliness: no live week has been published (P8-02 live half,
  P8-03, P8-07).
