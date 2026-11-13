# Live-league checks: P8-16, P8-17, P8-02 (and why P8-03/P8-07 are still open)

**Run:** 2026-11-12 21:2x–22:4x EST, `check-d`, on JR's word to write the franchise database and take control of one
user team. Team: **CAR** (`data/franchises.json` `user_teams: ["CAR"]`, the team the in-game hub opened).
No save was deleted; the canonical save was written only by the managed week sim and by the league office, both
by design.

## 1. P8-17 — a full week's pipeline wall time

| Stage | Time | Result |
|---|---|---|
| `sim-season --managed --to "week 2"` (the week has to be played before it can be ingested) | 3 min 20 s | week 1 completed, saved, franchise quit |
| `watch_save <CAREER-MU2026> --once`: load + bios + engines + inbox/scouting/archive + league office | **8 min 10 s** | 272 games loaded, `league_state` 2026/2, league office **wrote** the save (run 1) |
| the newsroom (media) step | **≥ 12 min, never finished** | cut off at 21 min 28 s total |

**Verdict: not acceptable, and the media step is the reason.** Ingest → engines → league office is a workable
8 minutes; the newsroom step then ran 12 minutes without finishing and without a single log line after
`Step 8: newsroom articles`. `llm_usage` stopped growing at 21:58 (272 rows) while the process was still alive,
and after the parent exited the `--ingest` child was left **sleeping on a socket** with no children and no
further model calls — so the step neither completes nor fails on its own inside 12 minutes. My own environment
interrupted the background process at 21:58 (a tool-call abort killed its process group), which is why the run
ended there rather than being allowed to finish; the honest statement is **"a full week was not completed in
21 minutes, and the media stage was still running"**, not a wall-time figure for the finished pipeline.

What the DB holds from the run: 272 games with real scores (`COMPLETED`), the 2026 week-2 engines output, the
league office's verified save write (`league_office_runs` run 1 `WRITTEN`), 8 `news_feed` rows and 272
`llm_usage` rows. The log is `/tmp/opencode/p817-weekly.log`.

To finish this row: re-run the media step alone (or the whole `--once` again on the same save, which classifies
as the same week) with nothing else on the machine, and time it; if it still exceeds a few minutes, the step
needs the same treatment the newsroom's own plans give slow producers (a per-call timeout, and a per-section
budget) before P8-17 can pass.

## 2. P8-16 — inbox / press / GM-negotiation feel, with the live model

**Inbox (live model, `POST /draft` + `/reply` on thread 4, "2026 team vision"):**
- The GM's opening line was usable: *"where is CAR headed? The numbers point to REBUILD. I can sign off on
  CONTEND, RETOOL, REBUILD."*
- The draft parser read a free-text instruction into the structured options correctly
  (`RETOOL / OFFENSE / YOUTH` from "retool around the young core … merit-based playing time").
- The reply came back in 1.9 s and closed the thread: *"I agree with that approach. Retooling with a balanced
  emphasis and merit-based playing time sets the right foundation …"* — coherent, in character, a little
  generic, and it does not re-state numbers. **Feel: good; not obviously templated.**

**Press conference (conference 47, CAR 27–30 CHI, a real overtime loss):** the whole walk works —
`start` → `pick` → `answer` → `pick` (a follow-up attendee) → `end` → `approve` (status `CLOSED`) → `history`.
The generated questions use the game's real numbers:
- *"Dave, Bryce Young ran for 138 yards today, but you turned the ball over three times. How much did those
  turnovers hurt in an overtime loss like this?"*
- *"Coach, Devin Lloyd had 12 tackles and a sack to lead a five-sack day for the defense. How would you evaluate
  the front seven's effort out there today?"*

**Feel: very good** — one question each, factual, tied to the reported result, and the follow-up flag moved to
the reporter who had asked. Not exercised: **no-comment**, the **edit** of a turn, and the **GM negotiation**
offer path (contract offers write `franchise_pending_moves` and I did not want to leave a live offer behind);
they are the same endpoints' other branches and are worth one pass in the next live session.

**One artifact worth fixing (server-side, not UI):** a presser scheduled *before* its games are played carries
the stale `0-0 / T` facts forever — `schedule_week` is idempotent and keeps the first cast. I hit it by
scheduling week 1 before the week was played; the normal pipeline schedules after the week, so it is an operator
hazard rather than a live bug, but a "facts are older than the game's status" re-cast would make the check honest.

## 3. P8-02 — measure against the 2036 baseline

**Baseline half: PASS, reproduced exactly.** `tools.social_quality_report --db "…dbname=madden_2036…" --season 2036`:

```
S5 baseline (whole database, all seasons; 2467 posts, measured 2026-10-31):
  REACTION    553 posts / 317 distinct two-word openers (expected 553/317)  PASS
  PLAYER      160 posts /  72 distinct two-word openers (expected 160/72)   PASS
  BEAT_INJURY  88 posts /  40 distinct two-word openers (expected 88/40)    PASS
```

**Live half: still open.** It needs one live week of Agent Wire posts, which is the media step of §1 that did
not finish; `news_feed` holds 8 rows for 2026 week 2 so far. The gates to apply are the row's own (distinct
openers ≥ 85%, forward-looking ≥ 30%, posts citing 3+ numbers ≤ 15%) plus the baseline comparison — run
`social_quality_report` against `madden_mu2026` once a week has been published.

## 4. P8-03 and P8-07 — not measurable yet

Both are blind reads of a **live week of posts** (P8-03 the Agent Wire, P8-07 the article slate) with JR's
verdict. That week does not exist: the media step has not completed once, so there is nothing to read that JR
has not already seen from 2036. Nothing was faked or inferred.
