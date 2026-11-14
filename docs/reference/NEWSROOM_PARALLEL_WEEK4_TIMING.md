# The parallel newsroom's first real week (2026 week 4): recipe, expected number, cost

**Status: NOT RUN. The route is decided; only the PC is still needed (§9).**
This is the acceptance recipe for `NEWSROOM_PARALLELIZATION_PLAN` §6 — "time one real week on
`CAREER-MU2026` with the new defaults, the same way P8-17 did, and record the media time next to
M-1348's 1,250.7 s". Written by `newsroom-timing` (deepseek-v4.1-flash) on 2026-11-13 as an
investigation: nothing was run, no media budget was spent, no PC was taken and `madden_mu2026` was read only.

**Revision 2 (2026-11-13 ~21:50 EST) — JR's ruling and 103 commits since.**
1. **The route is decided: the Gemini route** (board M-1413 §3, JR: "time one real week when the PC is free,
   **on the Gemini route**, and the press stage is **part of** 'a full week'"). So §3's route B is the plan,
   the Go reset is no longer a blocker, **the press stage is inside the number**, and the expected spend is
   ~$6.5 cash (§3, §6).
2. **HEAD moved from `5e241e23`'s parent to `003101c6`** — 103 commits. Four change this recipe and are
   folded in below: `20856a37` moved the retry policy to `engines/llm_provider.py` and **fixed the reason the
   retry never fired on this route** (NP-H1: `is_rate_limit_text` returned False for Google's own 429 bodies,
   so neither the article requeue nor the Agent Wire retry pass worked on Gemini); `1862a194` made a week with
   no articles skip its own Agent Wire (`skipped_no_articles`), fixed `--workers` precedence and parsed the
   worker env vars defensively, and gave the article stage a `📊 articles: N saved, M failed, K requeued` line;
   `3802ee3d` retired `MU_LAUNCH_TASK`, so a launch is `cmd.exe /c start` again; and the pilot gained sim-chunk
   and tile-load fixes (`b78ddf13`).
3. **The PC is free now** — `p4-06-watch-3` released it at 21:15 EST with `Madden27.exe` closed gracefully
   (board M-1508), and nothing is running (no watcher, no pilot, no press; load 0.34). **But the applied pack
   is `Mu Tune`, not `Mu Base`** (`datapath.old` → `ModData\Mu Tune`), so the PC step now includes the pack
   switch back (§4 step 1, §9.1) — the live week must never be simmed on the tuning pack.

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

Landed today on `main`, no env needed (at HEAD `003101c6`):

| Knob | Default | Where |
|---|---|---|
| Article pool | **20** (`MU_MEDIA_ARTICLE_WORKERS`, parsed defensively — malformed or < 1 is the default with a warning) | `newsroom/weekly_run.py:68, `_worker_count`` |
| One pool for national **and** Mu Fantasy, one reserved id block, national ids first | on | `newsroom/weekly_run.py:387-413`, `newsroom/article_jobs.py` |
| Agent Wire workers | **15** (`MU_MEDIA_SOCIAL_WORKERS`) | `newsroom/weekly_run.py:69` |
| HTTP retry on every media client, Gemini and Go | **4 attempts** (clamped to `[1, 8]`), 429/500/502/503/504, exp-jitter 2 s → 60 s (`MU_MEDIA_RETRY_ATTEMPTS`) | `engines/llm_provider.py:79-99`, re-exported by `newsroom/media_guard.py`; covers `call_gemini`'s takes client and the league-memory embedder too |
| What counts as a rate limit | Google's real 429 bodies (`RESOURCE_EXHAUSTED`, `PerModelPerMinute` quota ids), a whole `429`; **not** a spent Go allowance | `engines/llm_provider.is_rate_limit_text` (NP-H1, `20856a37`) |
| Article requeue on a transient rate limit | one pass, 2 workers, keeps the reserved `feed_id`; the stage ends `📊 articles: N saved, M failed, K requeued` | `newsroom/article_jobs.py:99-119` |
| Agent Wire retry on a transient rate limit | one pass at `max_workers//3`, results replaced in place | `newsroom/social_publish.py` |
| A desk whose every article failed | `failed_no_articles`; the week's own Agent Wire is skipped (`skipped_no_articles`) and `watch_save` raises `WeekStopped` (exit 1) | `newsroom/weekly_run.py:228-241,480`, `pipeline/watch_save.py` |
| `--workers N` | fills only a pool the specific flag did not name | `newsroom/weekly_run.py` |
| P8-17 guards (still on) | line-buffered stdout, `stage:` line + 60 s heartbeat, 300 s per-request timeout, bounded DB connect/lock | `newsroom/media_guard.py` |

Nothing in the recipe overrides any of these: **the point of the run is the defaults**, so the worker and retry
env vars must be *unset*, and the log has to show the pool in one stage.

## 3. The model route — decided: the Gemini route

**JR's ruling (board M-1413 §3): "time one real week when the PC is free, on the Gemini route", and the press
stage is part of "a full week".** So the run uses route B below, the OpenCode Go reset stops mattering, and the
press stage is inside the number (§6).

Production defaults would otherwise be **`glm-5.3-flash` through OpenCode Go** for articles, Agent Wire,
memories, press and inbox (D3, JR 2026-11-13), with **`deepseek-v4.1-flash`** (also Go) for the fact gate — and
**OpenCode Go's weekly allowance is at 100 % until 2026-11-16T00:00Z = Sun Nov 15, 19:00 EST**
(`python3 -m tools.go_usage`; month 50 %, resetting Dec 12). The article writer and Agent Wire have **no Go
fallback** (M-1241 F2) and the gate's default model is a Go id, so the production route cannot run before that
reset at all — it would write zero articles and spend the sim week. That is why the Gemini route is the run,
not a fallback.

**(B) The run: P8-17's forced Gemini route. Available now.**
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

  So the run is **≈ $4.0 for the timed media** and **≈ $6.5 including the press stage**. (For the record, the
  same token volumes on GLM list at **$0.90** — articles $0.73, wire $0.15, memories $0.01 — 4.5× cheaper and
  paid by the allowance: the measured `data/usage/go_allowance.jsonl` run of 14 national articles on the
  production route spent **$0.6188 of allowance for 185 calls**, of which the **fact gate was 56 %**.)
- Its value now: same model as the 1,351 s baseline, so the delta it produces isolates *parallelization only*,
  which is exactly what the plan's §6 row is for.

## 4. The exact commands

Pre-flight (no PC, read-only):
```bash
cd /home/jrereyi/Project-Mu
git rev-parse --short HEAD                 # record it; the number is reported against this commit
pgrep -af "pipeline.watch_save" || echo "watcher stopped"     # sim-season refuses while it runs
.venv/bin/python3 -m newsroom.weekly_run --week 4 --dry-run   # prints the plan/prompts; no model call, no write,
                                                             # reserves no ids (skip if JR wants zero DB touching)
```

Step 1 — the PC: put `Mu Base` back on, then one managed week (`CLAIM · Madden PC` first).
**The pack must be `Mu Base`, not `Mu Tune`.** The tuning session left `Mu Tune` applied
(`C:\Program Files\EA Games\Madden NFL 27\datapath.old` → `ModData\Mu Tune`), and `Mu Tune` carries the
supersim tuning deltas — simming the **live** franchise's week under it would put tuned games into the real
league and would not be comparable with P8-17 (which ran under `Mu Base`). A pack the game is not running
needs Frosty to re-point `Data`, a ~4–10 minute `ModData` copy, and it can raise a UAC prompt that JR approves
by hand (board M-1376/M-1475).

```bash
# 1a. launch with Mu Base (allow ~10 min for the ModData copy; JR approves the UAC if it appears)
PATH=/mnt/c/Windows/System32:/mnt/c/Windows:$PATH \
  .venv/bin/python3 -m tools.madden_pilot launch --pack "Mu Base" --timeout 600
# 1b. one managed week on the live franchise (sim-season walks the game already running; it does not launch)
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

Step 2 — the timed week, detached (no PC). The Gemini route, the new default worker/retry knobs, **and** a poller
that times the press child (watch_save starts it detached with no log and no timing, and JR's ruling puts it
inside the number):
```bash
cat > /tmp/opencode/newsroom-week4-timed.sh <<'EOF'
#!/bin/sh
# The parallel newsroom's first real week: one timed `pipeline.watch_save --once` on the live CAREER-MU2026 save.
# Detached like P8-17's: the week-2 run was lost when its parent got SIGTERM.
# Media on, freeze on, league office on.
# The MODEL route is JR's (board M-1413 §3): the Gemini route, which is also P8-17's baseline model, so the
# delta isolates the parallelization. The WORKER and RETRY envs are NOT set: 20 / 15 / 4 are the defaults
# under test. FACT_GATE_MODEL is the one override that must not be forgotten (its default is a Go id).
set -u
cd /home/jrereyi/Project-Mu || exit 1
LOG=/tmp/opencode/newsroom-week4-timed.log
PRESS_LOG=/tmp/opencode/newsroom-week4-press.log
: > "$LOG"; : > "$PRESS_LOG"
NEWSROOM_MODEL=gemini-3.8-flash
SOCIAL_MODEL=gemini-3.8-flash
AGENT_MEMORY_MODEL=gemini-3.8-flash
PRESS_MODEL=gemini-3.8-flash
INBOX_MODEL=gemini-3.8-flash
FACT_GATE_MODEL=gemini-3.8-flash
LEAGUE_OFFICE_FRANCHISE_CLOSED=1
PYTHONUNBUFFERED=1
export NEWSROOM_MODEL SOCIAL_MODEL AGENT_MEMORY_MODEL PRESS_MODEL INBOX_MODEL FACT_GATE_MODEL
export LEAGUE_OFFICE_FRANCHISE_CLOSED PYTHONUNBUFFERED
unset MU_NO_LLM MU_MEDIA_ARTICLE_WORKERS MU_MEDIA_SOCIAL_WORKERS MU_MEDIA_RETRY_ATTEMPTS

# The press child is fire-and-forget (stdout DEVNULL, no timing). Poll for it so the "full week" number
# includes it: first and last sighting of `newsroom.press_room run-week`, plus the wait for its exit.
poll_press() {
  first=""; last=""
  while :; do
    if pgrep -f "newsroom.press_room run-week" >/dev/null 2>&1; then
      now=$(date +%s); [ -z "$first" ] && first=$now; last=$now
    elif [ -n "$first" ]; then
      echo "[week4] press first $(date -d @$first '+%F %T') last $(date -d @$last '+%F %T') span $((last-first))s" >>"$PRESS_LOG"
      return
    fi
    [ -n "$first" ] && [ $(( $(date +%s) - first )) -gt 1800 ] && { echo "[week4] press still running after 1800s; stop polling" >>"$PRESS_LOG"; return; }
    sleep 1
  done
}
poll_press &
poll_pid=$!

echo "[week4] start $(date '+%F %T %Z')  epoch $(date +%s)  HEAD $(git rev-parse --short HEAD)" >>"$LOG"
echo "[week4] route: NEWSROOM_MODEL=$NEWSROOM_MODEL SOCIAL_MODEL=$SOCIAL_MODEL AGENT_MEMORY_MODEL=$AGENT_MEMORY_MODEL PRESS_MODEL=$PRESS_MODEL INBOX_MODEL=$INBOX_MODEL FACT_GATE_MODEL=$FACT_GATE_MODEL LEAGUE_OFFICE_FRANCHISE_CLOSED=$LEAGUE_OFFICE_FRANCHISE_CLOSED workers=default(20/15)" >>"$LOG"
start=$(date +%s)
.venv/bin/python3 -m pipeline.watch_save \
  "/mnt/c/Users/jrere/Documents/Madden NFL 27/saves/CAREER-MU2026" --once >>"$LOG" 2>&1
rc=$?
end=$(date +%s)
echo "[week4] exit $rc after $((end - start))s  end $(date '+%F %T %Z')  epoch $(date +%s)" >>"$LOG"
# The ingest returns before the press child finishes: wait for it, bounded, so the full-week total is real.
waited=0
while pgrep -f "newsroom.press_room run-week" >/dev/null 2>&1 && [ "$waited" -lt 1800 ]; do sleep 2; waited=$((waited+2)); done
kill "$poll_pid" 2>/dev/null
if [ "$waited" -gt 0 ]; then
  echo "[week4] press finished; full week $(( $(date +%s) - start ))s (ingest $((end-start))s + press)" >>"$LOG"
fi
EOF
setsid nohup sh /tmp/opencode/newsroom-week4-timed.sh
```

Step 3 — read the numbers out of the log and the DB:
```bash
grep -E "^\[week4\]|stage:|heartbeat:|Articles: newsroom|Fact gate:|Agent Wire|📊 articles:|Retrying|retried after" \
  /tmp/opencode/newsroom-week4-timed.log
cat /tmp/opencode/newsroom-week4-press.log        # the press child's own span
# DB deltas (read-only):
#   news_feed week 4: 19 articles (ids ascending in slot order, national block first) + ~126 tweets
#   llm_usage rows in the window, by source and model (all gemini-3.8-flash on this route); source='press'
#   fact_gate_status on all 19 articles (expect 19/19 verdicts)
#   league_office_runs run 3 = WRITTEN; freeze captures/freezes/madden_mu2026/2026_w04
```
The media split comes from the `stage:` lines plus the 60 s heartbeat (as P8-17 reconstructed it, ±60 s per
stage except the last, which the run's own elapsed pins exactly). **Report two numbers:** ingest→freeze (the
P8-17-comparable one) and **full week = that + the press span** (JR's "press is part of a full week").

## 5. Settings that must be exactly this way

| Setting | Value | Why |
|---|---|---|
| `watch_save` flags | `--once` only | no `--no-articles` (media is the measurement), no `--no-engines`, no `--no-league-office`, **no `--no-freeze`** (the freeze is part of a real week) |
| `LEAGUE_OFFICE_FRANCHISE_CLOSED` | `1` | the sim quits to the franchise list, so the franchise is closed and the league office may replace the save (P8-17's form) |
| `MU_NO_LLM` | unset | set means every model seam falls back to templates — a fake, zero-cost week |
| `MU_MEDIA_ARTICLE_WORKERS` / `MU_MEDIA_SOCIAL_WORKERS` / `MU_MEDIA_RETRY_ATTEMPTS` | unset | 20 / 15 / 4 are the defaults under test |
| model envs | the six `=gemini-3.8-flash` (JR's route) | the Gemini route; `FACT_GATE_MODEL` included, or the gate dies on a Go id |
| `PYTHONUNBUFFERED` | `1` | the parent's own lines must not sit in a buffer if the run is killed |
| watcher | stopped | `sim-season` refuses while `pipeline.watch_save` runs, and two ingests would race the advisory lock |
| pack | whatever is applied, recorded, **nothing installed or reordered** | same as P8-17 |
| freeze | on → `captures/freezes/madden_mu2026/2026_w04` (~6 MB dump + the save) | free disk is 768 G |

## 6. Expected wall time and where the delta comes from

Old = P8-17, measured. New = this run on **the Gemini route** (JR's ruling), estimated from the plan's §2.6
figures and P8-17's measured split. The GLM column is kept only as the record of what the production route
would do after the Nov 15 reset.

| Stage | P8-17 (week 3) | New, Gemini (the run) | (production GLM, later) |
|---|---|---|---|
| Snapshot + route | 2 s | ~2 s | ~2 s |
| `load_save` (16 new games) | 16 s | ~16 s | ~16 s |
| Engines (7, 7b, 7c, 7d) | 34 s | ~34 s | ~34 s |
| League office (run 3, writes the save) | 46 s | ~46 s | ~46 s |
| **Media** | **1,250.7 s** (of which 203 s back-fill) | **~300–370 s** | ~360–480 s |
| — connect/plan/lock/dispatcher/memories/relationships | 11 s | 11 s | 11 s |
| — national + fantasy articles | 408 + 403 s **in series**, 5 workers each | one pool of 19 at 20 workers ≈ **200–260 s** | ≈ 260–350 s |
| — week 2 Agent Wire back-fill | 203 s | **0 s** (nothing owed) | 0 s |
| — Agent Wire, this week | 226 s at 5 workers | **~80–110 s** at 15 | ~80–110 s |
| Freeze + tail | 2 s | ~2 s | ~2 s |
| **Week, ingest → freeze** | **1,351 s = 22 m 31 s** | **~400–470 s ≈ 6.7–7.8 min** | ~460–580 s |
| Press stage (detached child, polled) | not in P8-17's 1,351 s; 63 calls over **25 s** | **~30–120 s** (fails fast, see risk 6) | ~30–120 s |
| **Full week (JR's definition)** | — | **~430–590 s ≈ 7.2–9.8 min** | ~490–700 s |

**Delta:** against the 1,351 s headline, **−880 to −950 s (14.7–15.8 min)** for ingest→freeze, and **−760 to
−920 s** on the full-week definition. Against P8-17's clean week (1,147 s, 19.1 min), **−570 to −750 s
(9.5–12.5 min)**. Media recorded next to the 1,250.7 s: **~300–370 s**.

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

**The uncertainty that matters:** the estimate assumes a Gemini article is ~200–260 s at 20-wide, which is
P8-17's measured per-wave time. If Gemini's automatic function calling serialises on the writer's shared tool
set, or the key throttles, the top of the range wins. (For contrast, the only GLM data point — 14 national
articles at 5 workers in 13.8 min — reads ~275 s per article, why the production route would be slower.)

## 7. Risks

1. **429s at 20-wide.** The plan's D1 says the key allows 2,000 RPM and the pool peaks near 100 requests/min,
   so this should not bite — but it is the first time it is exercised, and NP-H1 (`20856a37`) means the
   requeue and the Agent Wire retry **now actually fire on Google's real 429 bodies** (before that commit they
   never did on this route). Each absorbed 429 costs 2–35 s; a requeued article adds up to one article length
   (~250 s) to the week. Mitigation without a code change: `MU_MEDIA_ARTICLE_WORKERS=10` — a second run only,
   since the default is what is being measured.
2. **A per-request timeout is now up to 4 × 300 s.** U2's retries also cover timeouts, so one stalled request
   can hold a worker ~20 min (audit-cp's note on F3). The heartbeat names the stage; the run is not unbounded
   but it can be slow.
3. **OpenCode Go is irrelevant to this run** (the Gemini route) — but it is why the *production* number cannot
   be taken until the weekly reset on Nov 15 19:00 EST, and why a future Go run must start its window near 0 %.
4. **DB connections.** `max_connections` is **100**. 20 article threads each open their own connection for
   every tool call (plan R4), and the wire adds 15. Expected peak ~30–45; read
   `SELECT count(*) FROM pg_stat_activity WHERE datname='madden_mu2026'` during and after the run. A climb
   toward 100 means cap the pool on a re-run.
5. **Shared dispatcher state (plan R5).** `_fact_gate_missing_notice` is still an unlocked flag (a duplicate
   notice at worst) and `entity_tagger` is shared by 19 threads instead of 5-per-slate. Both were reviewed in
   U1; this run is the first real test.
6. **The press stage is now inside the number, and it is broken.** It starts detached after the ingest with
   stdout to DEVNULL (no log, no timing — hence the poller in §4), spends ~$2.49 of Gemini cash for ~63 calls
   (P8-17 measured 3.28 M input tokens, ~52 k per presser, which is why it dwarfs the media spend per token),
   and currently fails **30/32** pressers (audit F1; the press bugs in audit-cp's M-1539/M-1540 batches are
   still open). Its span in P8-17 was **25 s** because it fails fast — so the full-week number will include a
   stage that mostly does not work. Say that in the report rather than letting a 30 s press stage look healthy.
7. **The pilot's Windows bridge failed under load tonight.** `UtilAcceptVsock:281: accept4 failed 110`
   (ETIMEDOUT) stopped P4-06's launches twice (board M-1440, `debug-vsock` is investigating). The sim is one
   launch and a handful of presses, and the box is quiet now (load 0.34, 6 GB available), but if the bridge
   times out the job hands back and **writes no save** — retry rather than force anything.
8. **Determinism.** The article *shape* is now deterministic: one plan, ids reserved in slot order, national
   block first, so a week's articles sort by slot regardless of finish order. What is **not** reproducible:
   article text (temperature 0.7), tool traces, gate verdicts, and — new — **ids**: a `--force` re-run reserves
   a *fresh* block, and a failed article leaves a gap in the block it had (harmless, `SERIAL` gaps anyway).
   Per-stage timing must come from the `stage:`/heartbeat lines, not `llm_usage` row order, because the pool
   interleaves rows across slates. The wire's stored order is still assignment order (retries replaced in
   place).
9. **The week is spent.** CPU sims are not reproducible: once week 3 is played, P8-17's week-3 baseline cannot
   be re-measured, and a failed media run cannot be re-timed on the same week without a `--force` that
   duplicates articles. Get the route and the pre-flight right *before* the sim.
10. **P8-17's own two defects** are worth one line: the `_walk_to_tile` miss (fixed) and the false `published`
   (fixed by `f23edc41`, and this run is its first live proof — a dead route must end `exit 1`, not a clean
   week; `1862a194` now also stops the wire from running for a week with no articles).

## 8. What is not in the number

The PC-side sim (reported separately, ~0.6 min as P8-17 did), the week-24 offseason package, and week 2's
still-missing Mu Fantasy slate. The press stage **is** in the number now, reported both ways (§6).

## 9. What is still needed

**Yes — the PC, and it is the only thing left.** Route, budget and the press definition are decided
(M-1413 §3): the Gemini route, ~$6.5 cash, press inside a full week. Three things to settle with JR first:

1. **The PC, for ~10–15 minutes, not the 0.6 minutes the sim alone takes.** The tuning session left
   **`Mu Tune` applied** (`datapath.old` → `ModData\Mu Tune`), so the run must first put `Mu Base` back on
   (`launch --pack "Mu Base" --timeout 600`): a Frosty `ModData` copy of ~4–10 minutes, and it can raise a UAC
   prompt JR approves by hand. Then the managed sim (~0.6 min measured) and its quit. **Simming the live
   franchise's week under `Mu Tune` would put tuning-modified games into the real league and would not be
   comparable with P8-17**, which ran under `Mu Base`, so the switch is not optional.
   The PC is free right now: `p4-06-watch-3` released it at 21:15 EST (M-1508), `Madden27.exe` was closed
   gracefully, no watcher/pilot/press is running, and no session holds or has queued a claim. Taking it delays
   a P4-06 restart, so hold it for exactly that window and `RELEASE` immediately.
2. **A confirmation that ~$6.5 of Gemini cash is the budget** for this one run (media ~$4.0 + press ~$2.5),
   and that the press stage should be counted while it is known to fail 30/32 — the alternative is to report
   the press span and flag the failure instead of letting it inflate the headline.
3. **A yes on the `Mu Tune` → `Mu Base` switch itself**, because it changes what the next tuning run has to do
   (the deltas stay in the `Mu Tune` pack per M-1413 §4; only the applied pack changes back).

If JR would rather have the production number, the same recipe with no model env at all runs after the Go
weekly reset on Nov 15 19:00 EST for $0 cash — but it is a *different* number, not a replacement for this one,
and it still needs the same PC window.
