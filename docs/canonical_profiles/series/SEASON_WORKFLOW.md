# Season workflow — live capture, retrospective book

**Status:** draft for JR's approval · 2026-12-13
**Question:** for future seasons, do we write the book from a completed
season, or week by week from the weekly summaries?

**Answer: the book is written after the season, from a season summary
built on the weekly outlines.** The weekly outline is the chapter plan;
the weekly capture summary is the facts record. The phone can run live as
the companion; the book lags the sim.

**Correction (2026-12-13):** the 2028 season summary was drafted before
the weekly outlines; it is provisional. The order is: facts capture
(done) → weekly outlines W1–W17 → season summary → book. The weekly
outline comes first; the summary is the synthesis at the end.

## The two tracks

**1. Live track (during the season).** The sim plays a week; we capture:

- the facts: result, box score, depth chart, injuries/absences, awards;
- the **weekly capture summary** (`series/<year>/weeks/W<nn>.md`): a short
  record of what happened and what it changed in the story (threads, new
  people, open loops);
- the **weekly outline** (`series/<year>/beats/W<nn>.md`): the chapter
  beat sheet and scene cards, written from the facts — the plan for that
  week's chapter;
- optionally, the **phone issue** for that week (`state/phone/...`), as the
  live companion.

The weekly outline is not the chapter prose. It plans the scenes, the
POV, the turn and the phone artifacts; the prose waits for the season.

**2. Retrospective track (after the season).**

- **Season summary** (`series/<year>/season-summary.md`): the whole year in
  one document — record, standings, awards, stats, depth chart, injuries,
  portal/draft, the three strands' actual arcs, the new canon events, and
  the reconciliation of the future-canon register. It synthesizes the
  weekly outlines; it does not replace them.
- JR approves the season summary.
- **The book** is written from the season summary and the weekly outlines,
  with the whole season known; then the chapters (scene drafts →
  continuity editor).
- The book can lag the live sim by a season. That is fine — the series
  catches up when it can.

## Why retrospective

- **Full knowledge.** The writer can plant and pay off, shape a chapter
  around what the season actually became, and avoid contradicting a later
  result.
- **No 3,000-words-a-week pressure.** The chapters are produced in batches
  after the season, not against the sim clock.
- **The phone can still be live.** The companion layer does not need the
  book to be finished; it reacts to the week.
- **The book is a book, not a serial of guesses.** A week-by-week book
  written before the next result is known needs branch beats and constant
  repair; the retrospective model is cleaner.

## How the future-canon register fits

`FUTURE_CANON.md` is the register of gates, tagged **FIXED-JR**,
**PLANNED** or **TBD**. It is not a script:

- **FIXED-JR** events are binding. If the sim cannot produce one (e.g., a
  specific injury), JR forces it in-sim or approves a workaround; the
  register records the mechanism.
- **PLANNED** events are story intent. If the sim diverges (the scoring run
  that earns "Six" never happens, the season goes another way), the event
  is deferred, revised or dropped; the season summary records why.
- **TBD** events wait for JR.
- The **season summary reconciles the register**: what happened, what
  changed, what is new, what is carried forward. A planned event is not
  canon until it happens on the page or JR forces it.

## The weekly capture summary (the facts record)

`series/<year>/weeks/W<nn>.md` — short, not prose:

```
# 2029 W03 — weekly summary

- Result / box: <link to state/facts/weeks/.../box.json>
- Depth chart: <his rank, room changes; note the checkpoint caveat if backfilled>
- Injuries / absences: <recorded as values>
- Awards / notes: <conference/national, milestones>
- Story: what changed this week (threads, new people, open loops)
- Phone: <link to the week's issue, if generated>
```

## The weekly outline (the chapter plan)

`series/<year>/beats/W<nn>.md` — the beat sheet and scene cards in the
shape of `series/2028/beats/W01.md`: POV, setting, cast, goal, conflict,
turn, target length, facts used, phone artifacts, world beat and
continuity notes. It is written from the facts and the bibles; the phone
issue derives from it; the chapter prose waits for the season.

**One week at a time.** The weekly outline is approved by JR before the
next week is written. The 2028 catch-up runs W1 → approval → W2 →
approval, not a batch; the same cadence applies to future seasons.

## The season summary (the shape)

`series/<year>/season-summary.md`:

```
# 2029 — season summary

1. The record: results, standings, awards, stats, depth chart, injuries,
   portal/draft.
2. The three strands: what happened to Franklin, Davis, Crawford (and
   Whitfield if he is on-page), against what the register expected.
3. New canon: people, relationships, promises, feuds, nicknames, objects.
4. Register reconciliation: confirmed / revised / deferred / new.
5. Open loops for the next season.
6. JR approval.
```

Only after approval does the book outline get written.

## The current exception — 2028

The 2028 season is already complete in `DYNASTY-TEMP`, so it is the one
season we can write **now**, retrospectively:

1. Backfill the 2028 weekly **capture summaries** from `DYNASTY-TEMP` (box
   scores per week; the depth chart is the checkpoint's current chart, not
   a weekly one — note the caveat). **Done: `series/2028/weeks/`.**
2. Write the 2028 **weekly outlines** W1–W17. **W1 exists
   (`series/2028/beats/W01.md`); W2 is next.**
3. Write the 2028 season summary **after** the outlines; the current draft
   is provisional ([`2028/season-summary.md`](2028/season-summary.md)).
4. Write Book One from the season summary and the outlines.

The 2029 season and later follow the two-track model: capture live, write
the book after the season.

## What if JR wants a live book?

The alternative is an adaptive weekly model: each chapter written as the
week is played, with branch beats for the unknown future and a canon
ledger to absorb surprises. It is possible, but it is more work, more
repair, and it gives up the retrospective's control. Not recommended until
the retrospective model is proven.

## Decisions (JR, 2026-12-13)

1. **The phone runs live** during future seasons; the companion is current
   with the sim.
2. **The book lags a full season.** A season's book is written after that
   season is complete, from its season summary.
3. **Backfill all 2028 weekly summaries first**, then the 2028 season
   summary, then Book One.
