# P8-02 — live Agent Wire measured against the 2036 baseline

**Run:** 2026-11-13 06:1x–06:3x EST, session `p8-02-social-measure` (`deepseek-v4.1-flash`, direct DeepSeek API).
**Read-only:** both databases are read through `tools/social_quality_report` (it sets
`default_transaction_read_only`) or through a raw session with the same setting. No row was written, no
generator was changed, no model was called, no PC/save was touched.
**Verdict:** the **baseline half PASSES and reproduces exactly**; the **live half cannot be judged** — the
database holds 15 posts, all of them local team-wakeup posts from 2 of 32 teams, and the national weekly
Agent Wire slate (the ~105 posts a week the gates were written for) has **zero rows** for the week. The three
gates are reported below with their numbers, but two of the three are inside their own margin of error at
n = 15, so nothing here is a pass or a fail of the live league.

## 1. Commands

```bash
# baseline (re-verification)
python3 -m tools.social_quality_report \
  --db "host=localhost dbname=madden_2036 user=postgres password=postgres" \
  --season 2036 --json /tmp/opencode/p8_02_baseline_2036.json

# live league
python3 -m tools.social_quality_report \
  --db "host=localhost dbname=madden_mu2026 user=postgres password=postgres" \
  --season 2026 --json /tmp/opencode/p8_02_live_2026.json
```

The tool needs a **DSN**, not a database name: `--db madden_mu2026` raises `ProgrammingError` (the row already
records this). Both runs exit 0.

## 2. Baseline re-verification — PASS, exact

`madden_2036`, whole database (both seasons stored in it), 06:1x EST 2026-11-13:

```
S5 baseline (whole database, all seasons; 2467 posts, measured 2026-10-31):
  REACTION      553 posts / 317 distinct two-word openers (expected 553/317)  PASS
  PLAYER        160 posts /  72 distinct two-word openers (expected 160/72)   PASS
  BEAT_INJURY    88 posts /  40 distinct two-word openers (expected 88/40)    PASS
```

Identical to the 2026-11-12 `check-d` receipt in the P8-02 row and in
`docs/reference/LIVE_LEAGUE_CHECKS_2026-11-12.md` §3: 2,467 posts, 553/317, 160/72, 88/40. **The row's first
half is re-confirmed on today's `main`, and nothing drifts** — this half is not the open item.

For reference, the same tool on the **season-2036 slice** (1,876 posts) gives the numbers the gates are meant
to beat:

| scope (2036 slice) | posts | openers | forward | 3+ numbers | median words |
|---|---|---|---|---|---|
| all slots | 1,876 | 60.6% | 24.9% | 61.8% | 45 |
| `Agent Wire Local` slot only | 99 | 88.9% | 34.3% | 46.5% | 43 |
| the 5 kinds the live week has | 1,003 | 59.6% | 31.2% | 57.8% | 45 |

So the old archive fails all three gates itself — they are the **post-rewrite target**
(`docs/done/AGENT_WIRE_VOICE_PLAN.md:137`), not a description of 2036.

## 3. What the live league actually holds

`madden_mu2026` (read-only queries, 2026-11-13):

```
league_state: current_season 2026, current_week 2
news_feed:    14 ARTICLE rows (Hero Slot 1, Slot 2–8 7, Local Beat 1–3 × 2) + 15 TWEET rows
TWEET slots:  Agent Wire Local 15         ← every live post
              Agent Wire 0                ← the national weekly slate: none
written:      2026-11-13 03:03:27 → 03:03:47 UTC (22:03:27–22:03:47 EST)
posted_at:    2026-09-13 16:22 → 2026-09-20 09:01 (the in-game week-2 dates)
```

```
post_kind   posts  account(s)
SHARE          6   Dolphins_Beat_1 ×3, Panthers_Beat_1/2/3
BEAT           3   Dolphins_Beat_1, Panthers_Beat_2, Panthers_Beat_3
REACTION       3   @Phins_Dave47, @Carolina_Matt59, @Panthers_Dave26
PREVIEW        2   @Phins_Marcus93, @Carolina_Matt48
BEAT_INJURY    1   Panthers_Beat_1
```

Fifteen posts, nine accounts, two teams (MIA and CAR), one week (2), all of them **`Agent Wire Local`** —
the slot `newsroom/social_publish.py:32` uses for a team wakeup — and **no `Agent Wire` rows**, the slot
`:31` gives the weekly national slate. `llm_usage` agrees: the only `source = 'agent_wire'` rows in the whole
database are the 15 calls behind those two wakeups, at 03:03:46–03:03:47; the national articles wrote their
own `newsroom` rows at 02:49–02:57 with no social calls between them.

**This is two teams' local portfolios, not a week of Agent Wire.** In `madden_2036` a week is 95–125 tweets in
the weeks that ran the national slate (2036 week 13 was local-only with 21, and weeks 10, 12 and 14 have no
Agent Wire posts at all; 81–125 across the archive), and 134 of its 2,467 posts are local; a live week should be
~105 national + local. **The week-2 weekly run stopped after the national slate, so the national weekly social
slate never ran.** The database shows it: `_run_weekly_swarm` runs national, then fantasy, then social
(`newsroom/weekly_run.py:279-314`), and this database has **zero `Fantasy %` rows** and no fantasy-labelled
`llm_usage` row — every newsroom label is a national type or a `LOCAL_*` type — so the run stopped before the
fantasy stage, 90 s before its `watch_save` parent was terminated at 02:59:06 UTC (the last national article is
02:57:35). `--skip-social` cannot explain it: that flag exists only on the `newsroom.weekly_run` CLI, and
`watch_save`'s Step 8 calls `run_weekly_swarm` with `social=True` by default. The 15 tweets and the six
`Local Beat` articles are on-demand team-wakeup output (`dispatch_team_local` / `run_team_social`), not the
weekly run. **That is the single thing that stops the live half being scoreable, and the next action is to
finish the week-2 run, not to read another log.**

## 4. The three gates

Gate arithmetic at n = 15 (the row's own gates; `AGENT_WIRE_VOICE_PLAN.md:137` states gate 1 as
"distinct openers ≥ 85% for REACTION"):

| gate | target | threshold at n=15 | live | verdict |
|---|---|---|---|---|
| distinct two-word openers | ≥ 85% | ≥ 13 of 15 | **15 of 15 = 100.0%** | **PASS** (point estimate) |
| distinct openers, REACTION only | ≥ 85% | 3 of 3 | **3 of 3 = 100.0%** | **PASS** (point estimate) |
| forward-looking | ≥ 30% | ≥ 5 of 15 | **2 of 15 = 13.3%** | **FAIL** (point estimate) |
| posts citing 3+ numbers | ≤ 15% | ≤ 2 of 15 | **0 of 15 = 0.0%** | **PASS** (point estimate) |

The two forward posts are exactly the two `PREVIEW` posts: `is_forward_looking` counts `PICKS`,
`SEASON_CALL`, `PREVIEW` and `HOT_TAKE` by kind, and only `PREVIEW` exists in this week. Every other kind is
at 0%, including `REACTION`, which reads 19.1% forward on the 2036 archive because a few old reaction posts
say "will".

### Per-category breakdown, with the 2036 like-for-like next to it

| kind | live posts | openers | forward | 3+ numbers | words (median) | 2036 same kind: posts / openers / forward / 3+num |
|---|---|---|---|---|---|---|
| SHARE | 6 | 100% | 0.0% | 0.0% | 22 | 260 / 74.2% / 11.9% / 12.3% |
| BEAT | 3 | 100% | 0.0% | 0.0% | 29 | 39 / 84.6% / 12.8% / 53.8% |
| REACTION | 3 | 100% | 0.0% | 0.0% | 14 | 461 / 57.3% / 19.1% / 90.9% |
| PREVIEW | 2 | 100% | 100.0% | 0.0% | 14 | 174 / 58.1% / 100.0% / 51.7% |
| BEAT_INJURY | 1 | 100% | 0.0% | 0.0% | 18 | 69 / 52.2% / 21.7% / 26.1% |
| **OVERALL** | **15** | **100%** | **13.3%** | **0.0%** | **21** | **1,876 / 60.6% / 24.9% / 61.8%** |

The 2036 column is the same tool over the season-2036 slice, so the two rows are directly comparable.

Two things stand out, both short of the gates' sample but consistent across every category:

- **Repetition and number-citing are down hard.** Every live post has its own opener, and no post carries
  three or more digit tokens (mean **0.47 numbers per post**, against 3.35 on the 2036 slice). The posts are
  also much shorter — median 21 words against 45 — and one of them ("three turnovers", 219 yards) shows the
  trade-off the metric cannot see: the number is in prose, not digits.
- **Forward-looking is down on the only comparable class too.** Against 2036's own `Agent Wire Local` slot
  (134 posts: 88.1% openers / 30.6% forward / 48.5% 3+ numbers) the live local week reads 100% / 13.3% / 0.0%.
  Openers up, numbers down, **lookahead down**. Part of the gap is mix — 2036's local weeks carried
  `COMPARISON` (10 posts, 50% forward) and `TEAM_STORY` (4 posts, 75% forward), and the live week has neither —
  and part is `BEAT` (0% forward here against 23%) — but at 15 posts this is a direction, not a measurement.

## 5. Is one week enough to judge? No.

- **Material:** 15 posts, 9 accounts, 2 of 32 teams, one slot class. The gates were written for **the week**
  (`forward-looking ≥ 30% of the week`), which in the archive means ~105 national posts plus the local ones.
- **Statistics:** 95% Wilson intervals at n = 15 — openers **[79.6%, 100%]** (lower bound *below* the 85% gate),
  forward **[3.7%, 37.9%]** (upper bound *above* 30%), 3+ numbers **[0%, 20.4%]** (upper bound *above* 15%).
  **No gate is decided by this week.** Even the two PASS point estimates fail to establish their gate, and the
  forward FAIL cannot exclude 30%.
- **Per 100 posts:** openers 100, forward 13.3, 3+ numbers 0. Rates are scale-free, so per-100 adds no
  information here; the useful form is counts against thresholds, above (≥13 / ≥5 / ≤2 of 15, got 15 / 2 / 0).
- **Root cause of the sample:** the week-2 weekly run stopped after the national slate, so the national weekly
  social slate never ran (§3). Until a week's run completes, the week contains 5 of the archive's 22 kinds and
  40% `SHARE`; the gates compare against a mix it does not have.

**What a second week would add:** a week in which `run_social_week` runs gives ~100 national posts with the
full kind mix (`PICKS`, `SEASON_CALL`, `HOT_TAKE`, `COMPARISON`, `BAD_GAME`, `STANDINGS`, replies, trends) —
the population the gates were written for. At ~105–120 posts a week, one week puts the forward and 3+number
shares inside ±9% and ±7% at 95%; two weeks (~210–240) inside ±6% and ±5%, at which point the ≥30% and ≤15%
lines are actually decided rather than straddled. A second week also exercises the full weekly path, which this
week did not: its zero `Agent Wire` rows are not ambiguous — the run stopped before the social stage (§3).

## 6. Findings (report only — not fixed here)

1. **The live week has no national Agent Wire slate, because the weekly run stopped before it.** Zero
   `news_feed` rows with `slot = 'Agent Wire'` for 2026 week 2, and no `llm_usage` `agent_wire` rows outside
   the two team wakeups. This is not `--skip-social` (that flag exists only on the `newsroom.weekly_run` CLI,
   not on `watch_save`'s Step 8) and not a silent empty write: `_run_weekly_swarm` runs national, then fantasy,
   then social (`newsroom/weekly_run.py:279-314`), and the database has **zero `Fantasy %` rows and no
   fantasy `llm_usage` row**, so the run stopped after the national slate — consistent with the `watch_save`
   parent being terminated at 02:59:06 UTC. The 15 tweets and the six `Local Beat` articles are team-wakeup
   output. **This is what blocks P8-02's live half**, and the next action is to finish the week-2 run
   (`python3 -m newsroom.weekly_run --week 2` skips national as already published and runs fantasy plus social,
   or `--social-only` for the posts alone), then re-measure. That writes `madden_mu2026` and spends budget, so
   it is JR's call.
2. **The gates cannot be read at n = 15** (see §5). The row should not be ticked on this week either way, and
   the forward-looking miss is not yet a generator defect.
3. **Nothing else changed.** No generator, prompt, planner or tuning constant was touched; the only product of
   this session is this document.

## 7. Reproduce

Both JSON reports from this run are at `/tmp/opencode/p8_02_baseline_2036.json` and
`/tmp/opencode/p8_02_live_2026.json` (scratch, not committed). The two commands in §1 reproduce every number
in this doc from `madden_2036` and `madden_mu2026` as they stood at 2026-11-13 06:1x EST; the live numbers move
as the league publishes more weeks.
