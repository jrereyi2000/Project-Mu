# The parallel newsroom's first real week (2026 week 4): recipe, expected number, cost

**Status: NOT RUN.** This is the acceptance recipe for `NEWSROOM_PARALLELIZATION_PLAN` §6 — "time one real
week on `CAREER-MU2026` with the new defaults, the same way P8-17 did, and record the media time next to
M-1348's 1,250.7 s". It was written by `newsroom-timing` (deepseek-v4.1-flash) on 2026-11-13 as an
investigation: nothing was run, no media budget was spent, no PC was taken and `madden_mu2026` was read only.
It needs JR's word on the PC and on the budget (and on the route, §3) before any of it happens.

The baseline it is measured against is `docs/reference/P8_17_WEEK3_TIMING.md` (2026 week 3: 1,351 s wall,
media 1,250.7 s of which 203 s was week 2's Agent Wire debt).

## 1. Which week can be measured — 2026 week 4, and no other

Read on 2026-11-13 (read-only):

| Fact | Value |
|---|---|
| `CAREER-MU2026` save header (`pc_save_reader.mjs`) | 2026 RegularSeason `week_index` 2 → **WEEK 3**, 3,238 players / 320 games, LeagueID 1287775425 |
| `madden_mu2026.league_state` | 2026 / **3** |
| `games` | weeks 1–2 complete (16 + 16), week 3 scheduled and unplayed |
| `news_feed` | week 2: 14 articles / 129 tweets · week 3: 19 articles / 126 tweets · **week 4: 0 rows** |
| Agent Wire slate state (`slot='Agent Wire'`, posts/replies) | week 2 **114 / 14** · week 3 **126 / 15** — both *finished* |
| `league_office_runs` | run 1 (week 2) and run 2 (week 3), both `WRITTEN` |
| freezes | `2026_w01`, `2026_w03` (no `2026_w02`) |
| `news_feed` sequence | 288 rows, max id 754 |

So the week to measure is **2026 week 4**:

- **Why not week 3:** its slate exists, so a run would log `skipped_exists` and publish nothing. Only
  `--force` could write it again, and that would put a second slate of 19 articles into the live league's
  week 3 — never as an acceptance test.
- **Why a sim is needed:** `watch_save` passes the *save's own* week to `weekly_run`, and the save reads
  week 3. Week 4 exists only after week 3's games are played. That is one `sim-season --managed --to "week 4"`,
  the same JR-only managed sim P8-17 used (board M-1229/M-1318). `CAREER-MUBASE` is never opened.
- **What "a clean week" means now:** (a) zero `news_feed` rows for the week; (b) **no Agent Wire debt owed from
  an earlier week** — week 2's back-fill is spent and week 3 finished (posts *and* replies, which is what
  `slate_finished` checks), so `unfinished_social_week` returns None and the ~203 s back-fill cannot recur;
  (c) a normal in-season fantasy week (week 4 ≤ 18), so the slate is the 10 national + 9 Mu Fantasy articles
  week 3 planned, and the wire is the usual ~111 posts + 15 replies. The honest comparison is therefore
  P8-17's **clean-week** figure (media ~1,047 s, whole week ~1,147 s), with the 1,351 s headline quoted
  separately because it carried week 2's 203 s.
- **Not fixed by this run:** week 2's Mu Fantasy slate is still missing (~9 articles) and stays lost unless
  `python3 -m newsroom.weekly_run --week 2 --fantasy-only` is run by hand. It does not affect week 4's timing.

## 2. What the new defaults actually are (the thing being timed)

Landed today on `main`, no env needed:

| Knob | Default | Where |
|---|---|---|
| Article pool | **20** (`MU_MEDIA_ARTICLE_WORKERS`) | `newsroom/weekly_run.py:45` |
| One pool for national **and** Mu Fantasy, one reserved id block, national ids first | on | `newsroom/weekly_run.py:350-376`, `newsroom/article_jobs.py` |
| Agent Wire workers | **15** (`MU_MEDIA_SOCIAL_WORKERS`) | `newsroom/weekly_run.py:46` |
| HTTP retry on the media clients | **4 attempts**, 429/500/502/503/504, exp-jitter 2 s → 60 s (`MU_MEDIA_RETRY_ATTEMPTS`) | `newsroom/media_guard.py:61,107` |
| Article requeue on a transient rate limit | one pass, 2 workers, keeps the reserved `feed_id` | `newsroom/article_jobs.py:99-105` |
| Agent Wire retry on a transient rate limit | one pass at `max_workers//3`, results replaced in place | `newsroom/social_publish.py:767-778` |
| A slate whose every article failed | `failed_no_articles`, the week is **not** recorded as published and `watch_save` raises `WeekStopped` (exit 1) | `newsroom/weekly_run.py:380-401,459`, `pipeline/watch_save.py:1565` |
| P8-17 guards (still on) | line-buffered stdout, `stage:` line + 60 s heartbeat, 300 s per-request timeout, bounded DB connect/lock | `newsroom/media_guard.py` |

Nothing in the recipe overrides any of these: **the point of the run is the defaults**, so the worker and retry
env vars must be *unset*, and the log has to show the pool in one stage.

## 3. The model route — and the blocker

Production defaults today are **`glm-5.3-flash` through OpenCode Go** for articles, Agent Wire, memories,
press and inbox (D3, JR 2026-11-13), and **`deepseek-v4.1-flash`** (also Go) for the fact gate.

**OpenCode Go's weekly allowance is at 100 %: it resets 2026-11-16T00:00Z = Sun Nov 15, 19:00 EST**
(`python3 -m tools.go_usage`). 5-hour window 0 % (resets Nov 14 00:43Z), month 50 % (resets Dec 12).
The article writer and Agent Wire have **no Go fallback** (M-1241 F2), and the fact gate's default model is a
Go id, so a run before that reset writes **zero articles**, leaves week 4 unpublished, and — because of the new
`failed_no_articles` guard — fails loudly. It also burns a sim week for nothing.

Two routes, and the choice is JR's:

**(A) Production route — GLM-5.3-Flash + DeepSeek gate. Only after the Nov 15 19:00 EST reset.**
Unmodified command; no model env at all. This is the only route that measures what production will do, and the
only one that exercises the Go transport's new retry policy and 20-wide Go concurrency.

- Cost: **$0 cash.** The Go allowance pays. Measured equivalent on `data/usage/go_allowance.jsonl`, the
  02:46–03:03 EST run of **14 national articles on this exact route** (glm writer + deepseek gate):
  **$0.6188 of allowance for 185 calls** — writer `swarm_dispatcher` $0.2683, **fact gate $0.3460 (56 %)**,
  memories $0.0045. Scaled to week 4's 19 articles: **≈ $0.7–0.9 of allowance**, about **1 % of the $100
  monthly** (currently 50 % used) and most of one week's window.
- The detached press week adds ~$0.4–0.5 of allowance if the window still has room, else it answers through
  Gemini once and costs ~$2.49 cash (§7.6).

**(B) P8-17's forced Gemini route. Available today.**
`NEWSROOM_MODEL`, `SOCIAL_MODEL`, `AGENT_MEMORY_MODEL`, `PRESS_MODEL`, `INBOX_MODEL`, `FACT_GATE_MODEL` =
`gemini-3.8-flash` (all six; `FACT_GATE_MODEL` is the one that gets forgotten — its default is a Go id, so a
missed override stores articles with no verdict).

- Cost, measured from `llm_usage` for P8-17's own window (`madden_mu2026`, 16:00–17:00 UTC = 11:00–12:00 EST),
  at the **correct** Gemini list price (0.75 in / 0.075 cached / 3.75 out — `tools/article_model_compare.py:48`;
  `engines/llm_provider.py:747` still carries a 5×-too-low table, audit F2):

  | source | rows | cash |
  |---|---|---|
  | `newsroom` (19 articles + 19 gate calls) | 291 | **$2.98** |
  | `agent_wire` | 240 | **$0.99** |
  | `agent_memory` | 31 | $0.06 |
  | `scouting_notes`, `gm_talks` | 12 | $0.01 |
  | **media total** | | **≈ $4.04 cash** |
  | press (detached, same hour, 30/32 failed) | 63 | $2.49 cash |

  So route B is **≈ $4.0 for the timed media** and **≈ $6.5 including the press stage**. The same token
  volumes on GLM list at **$0.90** (articles $0.73, wire $0.15, memories $0.01) — **4.5× cheaper, and covered
  by the allowance rather than the card**.
- Its value: same model as the 1,351 s baseline, so the delta isolates *parallelization only*. Its cost: it does
  not test the Go path, and it spends ~$6.5 of paid Gemini budget — and if JR later wants the production
  number too, that is a second sim week.

**Recommendation:** one run, **route A after the Nov 15 19:00 EST reset**, because the row exists to prove the
production default and it costs no cash. Route B only if JR wants a number today or wants the
parallelization-only delta first; if he wants both, run B on week 4 and A on week 5 (two sims, ~35 min of PC
between them, ~$4 more cash for B's media).

## 4. The exact commands

Pre-flight (no PC, read-only):
```bash
cd /home/jrereyi/Project-Mu
git rev-parse --short HEAD                 # record it; the number is reported against this commit
.venv/bin/python3 -m tools.go_usage         # route A: weekly must NOT be over 99%
pgrep -af "pipeline.watch_save" || echo "watcher stopped"     # sim-season refuses while it runs
.venv/bin/python3 -m newsroom.weekly_run --week 4 --dry-run   # prints the plan/prompts; no model call, no write,
                                                             # reserves no ids (skip if JR wants zero DB touching)
```

Step 1 — one managed week (PC, `CLAIM · Madden PC` first; P8-17 took 0.58 min for the same step):
```bash
PATH=/mnt/c/Windows/System32:/mnt/c/Windows:$PATH \
  .venv/bin/python3 -m tools.madden_pilot sim-season --managed --save CAREER-MU2026 \
    --to "week 4" --auto
```
Expect `result.json`: `start_week 3 → end_week 4`, `weeks_simmed 1`,
`saved "autosave (copied to the named save)"`, `quit true`, both files written.
No `--franchise` this time: the pilot loads the `MU2026` tile itself, and P8-17's `Stuck: couldn't find the
MU2026 tile` (its §6 defect 1) was fixed in `1f4fc744` (the approach keeps pressing one tile at a time). If it
still stops on the tile, JR loads it by hand and the run is repeated with `--franchise MU2026` (which now
verifies the loaded tile against `--save`, P8-12 F3, `522e5258`).
Then confirm the save moved: `node pipeline/save_reader/pc_save_reader.mjs "<saves>/CAREER-MU2026" --out
/tmp/opencode/mu2026_w4.json` → `week_index 3` (0-based) = WEEK 4, 16 games added.

Step 2 — the timed week, detached (no PC):
```bash
cat > /tmp/opencode/newsroom-week4-timed.sh <<'EOF'
#!/bin/sh
# The parallel newsroom's first real week: one timed `pipeline.watch_save --once` on the live CAREER-MU2026 save.
# Detached like P8-17's: the week-2 run was lost when its parent got SIGTERM.
# Media on, freeze on, league office on, and NO overrides of MU_MEDIA_ARTICLE_WORKERS / MU_MEDIA_SOCIAL_WORKERS /
# MU_MEDIA_RETRY_ATTEMPTS / NEWSROOM_MODEL / SOCIAL_MODEL / AGENT_MEMORY_MODEL / PRESS_MODEL / INBOX_MODEL /
# FACT_GATE_MODEL: this measures the new defaults on the production route.
set -u
cd /home/jrereyi/Project-Mu || exit 1
LOG=/tmp/opencode/newsroom-week4-timed.log
: > "$LOG"
LEAGUE_OFFICE_FRANCHISE_CLOSED=1
PYTHONUNBUFFERED=1
export LEAGUE_OFFICE_FRANCHISE_CLOSED PYTHONUNBUFFERED
unset MU_NO_LLM
echo "[week4] start $(date '+%F %T %Z')  epoch $(date +%s)  HEAD $(git rev-parse --short HEAD)" >>"$LOG"
start=$(date +%s)
.venv/bin/python3 -m pipeline.watch_save \
  "/mnt/c/Users/jrere/Documents/Madden NFL 27/saves/CAREER-MU2026" --once >>"$LOG" 2>&1
rc=$?
end=$(date +%s)
echo "[week4] exit $rc after $((end - start))s  end $(date '+%F %T %Z')  epoch $(date +%s)" >>"$LOG"
EOF
setsid nohup sh /tmp/opencode/newsroom-week4-timed.sh
```
(Route B, today only: add the six `=gemini-3.8-flash` exports above the `unset`, exactly as P8-17's script does.)

Step 3 — read the number out of the log and the DB:
```bash
grep -E "^\[week4\]|stage:|heartbeat:|Articles: newsroom|Fact gate:|Agent Wire|Retrying|retried after" \
  /tmp/opencode/newsroom-week4-timed.log
# DB deltas (read-only):
#   news_feed week 4: 19 articles (ids ascending in slot order, national block first) + ~126 tweets
#   llm_usage rows in the window, by source and model (glm-5.3-flash + deepseek-v4.1-flash on route A)
#   fact_gate_status on all 19 articles (expect 19/19 verdicts)
#   league_office_runs run 3 = WRITTEN; freeze captures/freezes/madden_mu2026/2026_w04
```
The stage split comes from the `stage:` lines plus the 60 s heartbeat (as P8-17 reconstructed it, ±60 s per
stage except the last, which the run's own elapsed pins exactly).

## 5. Settings that must be exactly this way

| Setting | Value | Why |
|---|---|---|
| `watch_save` flags | `--once` only | no `--no-articles` (media is the measurement), no `--no-engines`, no `--no-league-office`, **no `--no-freeze`** (the freeze is part of a real week) |
| `LEAGUE_OFFICE_FRANCHISE_CLOSED` | `1` | the sim quits to the franchise list, so the franchise is closed and the league office may replace the save (P8-17's form) |
| `MU_NO_LLM` | unset | set means every model seam falls back to templates — a fake, zero-cost week |
| `MU_MEDIA_ARTICLE_WORKERS` / `MU_MEDIA_SOCIAL_WORKERS` / `MU_MEDIA_RETRY_ATTEMPTS` | unset | 20 / 15 / 4 are the defaults under test |
| model envs | unset (route A) | GLM-5.3-Flash + DeepSeek gate is production |
| `PYTHONUNBUFFERED` | `1` | the parent's own lines must not sit in a buffer if the run is killed |
| watcher | stopped | `sim-season` refuses while `pipeline.watch_save` runs, and two ingests would race the advisory lock |
| pack | whatever is applied, recorded, **nothing installed or reordered** | same as P8-17 |
| freeze | on → `captures/freezes/madden_mu2026/2026_w04` (~6 MB dump + the save) | free disk is 768 G |

## 6. Expected wall time and where the delta comes from

Old = P8-17, measured. New = this run, estimated (the plan's §2.6 figures with P8-17's measured split, and the
one live GLM data point below).

| Stage | P8-17 (week 3) | New, Gemini route (B) | New, GLM route (A) |
|---|---|---|---|
| Snapshot + route | 2 s | ~2 s | ~2 s |
| `load_save` (16 new games) | 16 s | ~16 s | ~16 s |
| Engines (7, 7b, 7c, 7d) | 34 s | ~34 s | ~34 s |
| League office (run 3, writes the save) | 46 s | ~46 s | ~46 s |
| **Media** | **1,250.7 s** (of which 203 s back-fill) | **~300–370 s** | **~360–480 s** |
| — connect/plan/lock/dispatcher/memories/relationships | 11 s | 11 s | 11 s |
| — national + fantasy articles | 408 + 403 s **in series**, 5 workers each | one pool of 19 at 20 workers ≈ **200–260 s** | ≈ **260–350 s** |
| — week 2 Agent Wire back-fill | 203 s | **0 s** (nothing owed) | **0 s** |
| — Agent Wire, this week | 226 s at 5 workers | **~80–110 s** at 15 | **~80–110 s** at 15 |
| Freeze + tail | 2 s | ~2 s | ~2 s |
| **Whole week** | **1,351 s = 22 m 31 s** | **~400–470 s ≈ 6.7–7.8 min** | **~460–580 s ≈ 7.7–9.7 min** |

**Delta:** against the 1,351 s headline, **−780 to −950 s (13–16 min)**; against P8-17's clean week (1,147 s,
19.1 min), **−570 to −750 s (9.5–12.5 min)**. Media recorded next to the 1,250.7 s: **~300–480 s**.

**Where it comes from, honestly attributed:**
1. **The fantasy slate no longer queues behind the national one** — up to **403 s** of stage time disappears.
   This is the largest single item, and it is the plan's S13 fix.
2. **Larger pool, one wave instead of two** — 10 national articles at 5 workers were two waves (~204 s each);
   19 at 20 workers is one wave, so the article stage collapses toward the slowest single article.
3. **Agent Wire at 15 workers instead of 5** — 226 s → ~80–110 s. The serial floor is now prompt building
   (`social_publish._Writer.write` builds every prompt one at a time before any call, plan R6): ~25–40 s of
   the remaining wire time is that, not the model.
4. **The 203 s back-fill** does not recur — but that is week 2's debt being paid, **not** the parallelization.
   It must be reported separately, exactly as P8-17 did.

**The uncertainty that matters:** GLM is slower per article than Gemini on the only live comparison available.
The 02:46 run wrote 14 national articles at 5 workers in 13.8 min (insert times 02:49:36 → 03:03:24), i.e.
~3 waves of ~275 s; P8-17's Gemini national slate was 10 at 5 workers in 408 s, i.e. ~2 waves of ~204 s. So
expect the GLM column to sit at the top of its range, and do not be surprised by 9–10 min rather than the
plan's 7.8 min. Conversely, route B should land close to the plan's estimate.

## 7. Risks

1. **429s at 20-wide on Go are unmeasured.** R1's 2,000 RPM evidence is the *Gemini key*, not the Go
   transport; Go meters dollars over a 5-hour, a weekly and a monthly window, and what it does with 20
   simultaneous article threads is unknown. The new retry absorbs a throttle at 2–60 s each (an absorbed 429
   costs 2–35 s, plan R3), and a requeued article adds up to one article length (~250–350 s) to the week.
   Mitigation without a code change: `MU_MEDIA_ARTICLE_WORKERS=10` — but that would no longer be the default,
   so it is a fallback for a second run, not for this one.
2. **The 5-hour Go window can trip mid-run.** Its dollar limit is not published; a 19-article burst plus the
   gate is ~$0.85 in ~5 min. If it trips, the new `failed_no_articles` guard fails the week loudly (good) but
   the sim week is spent. Route A's window must start at ~0 % (check `tools/go_usage` first).
3. **The pre-reset trap:** a route-A run before Nov 15 19:00 EST costs ~15 s of retry backoff *per call* and
   publishes nothing, because the writer and wire have no Go fallback. That is the one way to waste the week.
4. **DB connections.** `max_connections` is **100**. 20 article threads each open their own connection for
   every tool call (plan R4), and the wire adds 15. Expected peak ~30–45; watch
   `SELECT count(*) FROM pg_stat_activity WHERE datname='madden_mu2026'` during the run (a live run cannot be
   watched yet — read it right after). A climb toward 100 means cap the pool on a re-run.
5. **Shared dispatcher state (plan R5).** `_fact_gate_missing_notice` is still an unlocked flag (a duplicate
   notice at worst) and `entity_tagger` is now shared by 19 threads instead of 5-per-slate. Both were reviewed
   in U1; this run is the first real test of it.
6. **The press stage.** It starts detached after the ingest and is **not** in the timed number (P8-17 excluded
   it too), but it spends real money: on route A ~$0.4–0.5 of allowance, on route B ~$2.49 cash, and it
   currently fails **30/32** pressers (audit F1, `fix-p8-17-findings` has it). Budget it; decide whether it
   belongs inside "a full week" (P8-17 Q3, still open).
7. **Determinism.** The article *shape* is now deterministic: one plan, ids reserved in slot order, national
   block first, so a week's articles sort by slot regardless of finish order. What is **not** reproducible:
   article text (temperature 0.7), tool traces, gate verdicts, and — new — **ids**: a `--force` re-run reserves
   a *fresh* block, and a failed article leaves a gap in the block it had (harmless, `SERIAL` gaps anyway).
   Per-stage timing must come from the `stage:`/heartbeat lines, not `llm_usage` row order, because the pool
   interleaves rows across slates. The wire's stored order is still assignment order (retries replaced in
   place).
8. **The week is spent.** CPU sims are not reproducible: once week 3 is played, P8-17's week-3 baseline cannot
   be re-measured, and a failed media run cannot be re-timed on the same week without a `--force` that
   duplicates articles. That is the argument for getting the route right *before* the sim.
9. **P8-17's own two defects** are worth one line: the `_walk_to_tile` miss (fixed, §4) and the false
   `published` (fixed by `f23edc41`, and this run is its first live proof — a dead route must end `exit 1`,
   not a clean week).

## 8. What is not in the number

The detached press week (once), the PC-side sim (reported separately as ~0.6 min, as P8-17 did), the week-24
offseason package, and week 2's still-missing Mu Fantasy slate.

## 9. What JR has to decide

1. **The PC** — one `CLAIM · Madden PC` for ~10 minutes: one managed sim (`--to "week 4"`, ~0.6 min measured)
   plus the pre-flight. Madden is not running now; the last PC holder (`p4-06-tune`) is dead.
2. **The route and the budget** — (A) production GLM after Nov 15 19:00 EST, **$0 cash**, ~$0.7–0.9 of the
   weekly allowance (recommended); or (B) P8-17's Gemini route today, **~$4.0 media + ~$2.5 press ≈ $6.5 cash**;
   or both (B on week 4, A on week 5).
3. **The press stage** — accepted as a known $0.5–2.5 spend outside the number (which is what P8-17 did), or
   dropped from the acceptance week. It cannot be skipped from `watch_save` without a code change.
