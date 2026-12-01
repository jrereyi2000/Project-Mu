# `pilot_advance_locked` — the free-agency live-event banner, page and modal

Every frame here is a **saved look** copied from `data/pilot_runs/` or `data/tuning/seasons/`
(git-ignored), with its own Windows OCR `words`/`lines` unchanged and `png: null`; each one's
`source` key names the file it came from. They are the evidence for
`tests/test_madden_pilot_catalog_coverage.py` and for the `ADVANCE_LOCKED`, `LIVE_EVENT_FRENZY`
and `LIVE_EVENT_FRENZY_MODAL` notes in `tools/madden_pilot/catalog.json`.

`classify()` reads only the OCR, so no PNG is kept. `size` is whatever the run recorded.

| Fixture | Source | What it is |
|---|---|---|
| `advance_locked_p5loop3_0112` | `data/tuning/seasons/p5loop3/stop_02/steps/0112_ADVANCE_LOCKED.json` | 2026 free agency (`CAREER-TUNE-P5LOOP3`): the `ADVANCE WEEK LOCKED` banner over the **LIVE EVENT** page (`NFL COMBINE`, `TOP PROSPECTS`) — the frame the run's own driver cleared five times by hand. |
| `advance_locked_standings_0001` | `data/pilot_runs/2026-11-10_liveevent3/steps/0001_ADVANCE_LOCKED.json` | The same banner over the **STANDINGS** page (`NFC SOUTH`, `VIEW STANDINGS`): one screen, two page backgrounds. |
| `advance_locked_gameday_0022` | `data/tuning/seasons/p5loopd/stop_01-5/steps/0022_ADVANCE_LOCKED.json` | The banner over the **GAMEDAY** page (`MY TEAM RANKINGS`, `ADVANCE WEEK` gone, the tab row above it), where four Escape holds and four tab presses per look cleared nothing (240 frames of it in the same stop). The frame `_clear_pending_live_event` hands back on. |
| `live_event_frenzy_modal_udfa_0002` | `data/pilot_runs/2026-11-10_udfa/steps/0002_LIVE_EVENT_FRENZY_MODAL.json` | The modal Escape opens on the LIVE EVENT tab during the **UDFA** period (`ADVANCE FREE AGENT FRENZY`, `ADVANCE TO NEXT HOUR`, `SIMULATE TO OF FRENZY`, `CANCEL`) — the same modal as free agency. |
| `live_event_frenzy_modal_misread_0101` | `data/tuning/seasons/p5loopd/stop_01-2/steps/0101_LIVE_EVENT_FRENZY.json` | The **open modal with its title misread**: `ADVANCE FRENZY` (no `FREE AGENT`), `Currently on hour 1. Advance to hour 2?`, `ADVANCE TO NEXT HOUR`, `SIMULATE ENO OF FRENZY`, `CANCEL`, over the free-agent board. All 324 frames of `stop_01-2` look like this, and the old `all: ADVANCE FREE AGENT FRENZY` anchor matched none of them (M-3270 HIGH-2). |
| `live_event_frenzy_modal_misread_0166` | `data/tuning/seasons/p5loopd/stop_04/steps/0166_HUB_WEEKLY.json` | The same misread modal, saved under the run's own `HUB_WEEKLY` label — one of the 334 frames of `stop_04` that the wildcard check missed. |
| `live_event_frenzy_board_0019` | `data/tuning/seasons/p5loopd/stop_01-5/steps/0019_LIVE_EVENT_FRENZY.json` | The **live** LIVE EVENT tab: the free-agent board plus `FREE AGENT FRENZY / IO HRS / ADVANCE HOUR / REMAINING` in the header. The live event is on. |
| `live_event_week_hub_other_p5loop3_0035` | `data/tuning/seasons/p5loop3/stop_03/steps/0035_HUB_OTHER.json` | A hub frame mid-ring during the same live event: `FREE AGENT FRENZ` (truncated), **no** `ADVANCE HOUR` and **no** hours count. The `ADVANCE HOUR` gate alone missed it and the run pressed ADVANCE WEEK (M-3282 MED-1). |
| `live_event_week_hub_gameday_p5loop3_0038` | `data/tuning/seasons/p5loop3/stop_03/steps/0038_HUB_GAMEDAY.json` | The GAMEDAY page in that same live week, same evidence: `FREE AGENT FRENZ`, no hours count, `ADVANCE WEEK` still on screen. |
| `live_event_hub_after_event_quit3_0003` | `data/tuning/seasons/p5loopd/quit3/steps/0003_HUB_GAMEDAY.json` | The GAMEDAY page **after** the event: `FREE AGENT FRENZY` with `OHRS` (`0 HRS`) and `REMAINING`. The tab outlives the event, so the hours count — not the tab word — is what says it has ended. |
| `free_agency_ended_112507_0004` | `data/pilot_runs/2026-12-01_112507_quit/steps/0004_FREE_AGENCY_ENDED.json` | `FREE AGENT FRENZY ENDED / … You can no longer negotiate with players` with one `OK`: the one dialog that proves SIMULATE ended the event. |
| `hub_week_3_p5loopd_0030` | `data/tuning/seasons/p5loopd/week_02/steps/0030_HUB_WEEKLY.json` | The hub frame written one second before that stop, reading `2026 WEEK 3` while the header frame before it read WEEK 2: the save moved and the named save did not (M-3276 HIGH-2 / M-3282 HIGH-2). |
