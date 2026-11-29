# P8-17 · The live timed week (2026 week 3)

**Check:** `docs/CLOSE_OUT_CHECKLIST.md` P8-17 — "confirm a full week's pipeline wall time is acceptable
(ingest → engines → league office → media)".
**Measured:** 2026-11-13 11:17:56 → 11:40:27 EST by `p8-17-week3-timed-2` (deepseek-v4.1-flash).
**Answer: a full week is acceptable — 22 min 31 s wall, exit 0, and 21 of those minutes are model calls.**
Evidence: log `/tmp/opencode/p817-week3-timed.log`, runner `/tmp/opencode/p817-week3-timed.sh`,
baseline `/tmp/opencode/p817-baseline.json`, pilot run `data/pilot_runs/2026-11-13_111708_sim-season`,
capture run `captures/2026-11-13_111756/`.

## 1. What moved, and what did not

| | before | after |
|---|---|---|
| `CAREER-MU2026` (save header) | 2026 WEEK 2 | **2026 WEEK 3** |
| `madden_mu2026.league_state` | 2026 / 2 | **2026 / 3** |
| `games` completed | 16 (week 1) | **32** (weeks 1–2; the other 240 are `SCHEDULED`) |
| `news_feed` | 29 (14 articles + 15 tweets, week 2) | **288** |
| `llm_usage` | 343 | **980** |
| `league_office_runs` | run 1 `WRITTEN` (week 2) | run 2 **`WRITTEN`** (week 3) |

The managed sim was the authorised one week on the live franchise (JR, board M-1229 and M-1318).
`CAREER-MUBASE` was never opened; no tuning save or database was touched.

## 2. The exact commands

```bash
# 1. the week (PC, 6 minutes total; see §6 for why the load was done by hand)
PATH=/mnt/c/Windows/System32:/mnt/c/Windows:$PATH \
  .venv/bin/python3 -m tools.madden_pilot sim-season --managed --save CAREER-MU2026 \
    --franchise MU2026 --to "week 3" --auto
#    start_week 2 -> end_week 3, weeks_simmed 1, "autosave (copied to the named save)",
#    save + autosave both written, quit true, 0.58 min
# 2. the timed week (no PC needed, detached so no parent SIGTERM can cut it short)
setsid nohup sh /tmp/opencode/p817-week3-timed.sh
#    = pipeline.watch_save "<saves>/CAREER-MU2026" --once, media on, freeze on,
#      LEAGUE_OFFICE_FRANCHISE_CLOSED=1, PYTHONUNBUFFERED=1 in the child
```

**Model route — this run only, on JR's word (board M-1323 → answered (a)).** OpenCode Go's weekly allowance
was at 100 % until Nov 16 (`tools/go_usage`; a one-token probe raises `GoUsageLimitError (weekly)`), and the
article writer and Agent Wire have **no** Go fallback (M-1241 F2), so an unmodified run would have published
nothing and still reported `published`. Six env overrides, each of which wins at call time (M-1233), no code
change: `NEWSROOM_MODEL`, `SOCIAL_MODEL`, `AGENT_MEMORY_MODEL`, `PRESS_MODEL`, `INBOX_MODEL`,
`FACT_GATE_MODEL` = `gemini-3.8-flash`. `FACT_GATE_MODEL` matters: its default is `deepseek-v4.1-flash`, a Go
id, so it would have died silently and stored articles with no verdict.

## 3. Per-stage timings

| Stage | Start → end | Time |
|---|---|---|
| Snapshot + franchise route | 11:17:56 → 11:17:58 | 2 s |
| `load_save` (week 2 → 3, 2,847 players, 16 new games) | 11:17:58 → 11:18:14 | **16 s** |
| Engines: Step 7 backfill, 7b GM trade proposals + inbox, 7c scouting, 7d archive / hot seat / carousel / voters | 11:18:14 → 11:18:48 | **34 s** |
| League office (run 2, wrote the save) | 11:18:48 → 11:19:34 | **46 s** |
| Media (newsroom) | 11:19:34 → 11:40:24 | **1,250.7 s** (20 m 51 s) |
| Freeze (`madden_mu2026/2026_w03`, 6.0 MB dump + save) | 11:40:27 | 2 s |
| **Total** | 11:17:56 → 11:40:27 | **1,351 s = 22 m 31 s, exit 0** |

Press conferences for the *previous* week (`run-week`, season 2026 week 2) are started detached at 11:40:25
and are deliberately **not** in the number.

### Media, split by stage

Durations below are reconstructed from the 60 s heartbeat (`[Newsroom] heartbeat: <stage> — still running
after Ns`): a stage's own beats bound it to ±60 s, except the last, which the run's own elapsed total pins
exactly.

| Stage | Time | What it did |
|---|---|---|
| connect, plan, lock, dispatcher, 12 agent season memories, 5 writer relationships, week-3 brief | ~11 s | 31 + 43 calls |
| National slate | ~408 s | **10 articles, 10 fact-gated, 0 flagged** |
| Mu Fantasy slate | ~403 s | 9 articles |
| **Week 2's unfinished Agent Wire slate (back-fill)** | **~203 s** | **114 posts**, 20 trends, $0.4572 |
| Week 3 Agent Wire (national + replies) | 226 s | **126 posts** (111 written + 15 replies), 20 trends, $0.5347 |

**A week on its own is therefore ~19.1 min** (the back-fill's ~203 s removed). The back-fill is inside the
figure only because week 2's slate was killed before its social stage on 2026-11-12; it is reported separately
per M-1238 option (b), and the log marks the boundary itself ("Season 2026 Week 2's Agent Wire slate was left
unfinished … finishing it now").

## 4. What it spent and wrote

- `llm_usage` **+637** rows, all `gemini-3.8-flash`, 18,142,792 input / 108,345 output tokens. Of those, **574**
  fall inside the timed window (newsroom 291, agent_wire 240, agent_memory 31, scouting_notes 8, gm_talks 4);
  the other **63 are `press`**, spent by the detached press week after the timed run ended.
- `news_feed` **+259**: week 3 = **19 articles** (10 national + 9 fantasy) **+ 126 tweets**; week 2 tweets
  15 → **129** (the back-fill).
- **Fact gate: 19 of 19 week-3 articles carry a verdict — 15 clean, 4 rewritten, 0 flagged.**
- Week 2's **Mu Fantasy** slate never ran and this back-fill does not write it: it stays lost unless the week is
  run by hand (`python3 -m newsroom.weekly_run --week 2`). Flagged, not fixed.

## 5. Verdict for the row

**Accept.** A live week costs ~22.5 min end to end, of which ~2 min is the whole data pipeline (load, engines,
league office, freeze) and ~19–21 min is media; nothing stalled, the heartbeat never showed a silent stage, and
the 60 s heartbeat + per-call timeouts added after `d1fe9387` did their job (the longest single stage, the
national slate, beat six times and finished). P8-17's last number is filled.

## 6. Two defects met on the way (reported, not fixed here)

1. **`_walk_to_tile` cannot load a tile that is one position away** (`tools/madden_pilot/jobs.py:1330-1403`).
   With the border on `TUNE-BOOT26-AUTOSAVE` and `MU2026` visible beside it (pilot run
   `2026-11-13_110927_sim-season`, step `0009`), the walk raised `Stuck: couldn't find the MU2026 tile`; the
   `border_highlight` read of that saved frame is correct (`TUNE-BOOT26-AUTOSAVE` at reach 0.06–0.3, `MU2026`
   at `[1429, 670, 74, 22]`), so the selection read was not the problem — the approach step gave up instead
   of continuing. **One tap on CURRENT FRANCHISES moves exactly one tile** (measured: 7 taps `TUNE-P5-02` →
   `MU2026`, border centred at x=718 each time), so an earlier note on the board claiming a 3-tile stride was
   wrong and is corrected here. Handing to `fix-pilot-audit-findings`.
2. **A media week can report `published` with nothing published.** `run_weekly_swarm` sets
   `todo["national"] = done` unconditionally (`newsroom/weekly_run.py:317`), so when every writer call fails
   (the Go allowance, as here) `step_articles` sees `published` and the week stores zero articles. That is how
   a dead model route would have silently cost the league a media week. Reported to `orchestrator-3`.

## 7. 2026-11-29 OpenCode Go re-time & JR Q-17a sign-off

- **Historical doc corrections (`audit-c1` `M-2931`, `audit-cp` `M-2993`):** The original 2026-11-13 `/tmp` week-3
  primary log is gone, and F7 is credited to `ebf693d8` (not `d33e0c84`). `audit-cp` week-3 F1 is closed via the
  persistent press child log at `captures/logs/press_s<season>_w<week>.log` (`7eff7486`/`4daa1400`, PASS `M-2974`).
- **Production OpenCode Go (`glm-5.3-flash`) scratch re-time (`HEAD 886670ba`, `mu_scratch_p817`):** Run with
  production defaults (20 article / 15 social workers, `PRESS_WORKERS = 6`, Gemini fallback removed; `M-2987`,
  `M-2988`, `M-2993`). Durable logs live at `data/audit_reports/audit-cp/p817-closeout/p817-retime-logs/` beside
  the audit report `data/audit_reports/audit-cp/p817-closeout/report.md`:
  - **Newsroom (`newsroom.weekly_run --week 4`):** **673 s** (`671.9 s` internal), **19/19** articles saved
    (`3 clean`, `9 rewritten`, `7 flagged`), **112/112** Agent Wire posts (**≥ 75 s** per log heartbeats), `failed: 0`.
  - **Press (`newsroom.press_room run-week --season 2026 --week 3`):** **223 s** (`221.85 s` internal), **29 pressers
    executed** (3 of 32 were already CLOSED on 2026-11-14; fresh 32-row estimate **~246 s**). This run's share was
    **~1,190 calls / 5.68M input / 137.8k output** (week-wide totals including the 3 prior rows: 1,297 calls /
    10.84M input / 150.9k output), **`failed: 0`** (the SDK retries 429s silently, so `failed: 0` is proven rather
    than zero 429s).
  - **OpenCode Go allowance delta:** `+16%` of the 5-hour window (`1% → 17%`, ~6 weeks per 5h window).
  - **Stitched full-week total:** ~80–100 s non-media (measured in week 3/4) + 673 s media + 223–246 s press ≈
    **1,000 s (~17 min)**.
- **JR Q-17a rulings (2026-11-29):** Acceptable full-week wall time = **20 min**; production route = **OpenCode Go
  (`glm-5.3-flash`)**; **stitched ~17 min (~1,000 s) figure accepted** → **`P8-17 ☑ DONE`**.
