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
