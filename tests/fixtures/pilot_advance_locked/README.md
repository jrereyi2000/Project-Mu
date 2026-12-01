# `pilot_advance_locked` — the free-agency live-event banner and its modal

Every frame here is a **saved look** copied from `data/pilot_runs/` or `data/tuning/seasons/`
(git-ignored), with its own Windows OCR `words`/`lines` unchanged and `png: null`; each one's
`source` key names the file it came from. They are the evidence for
`tests/test_madden_pilot_catalog_coverage.py` and for the `ADVANCE_LOCKED` note in
`tools/madden_pilot/catalog.json` (builder-114, 2026-12-01, M-3245 B).

`classify()` reads only the OCR, so no PNG is kept. `size` is whatever the run recorded.

| Fixture | Source | What it is |
|---|---|---|
| `advance_locked_p5loop3_0112` | `data/tuning/seasons/p5loop3/stop_02/steps/0112_ADVANCE_LOCKED.json` | 2026 free agency (`CAREER-TUNE-P5LOOP3`): the `ADVANCE WEEK LOCKED` banner over the **LIVE EVENT** page (`NFL COMBINE`, `TOP PROSPECTS`) — the frame the run's own driver cleared five times by hand. |
| `advance_locked_standings_0001` | `data/pilot_runs/2026-11-10_liveevent3/steps/0001_ADVANCE_LOCKED.json` | The same banner over the **STANDINGS** page (`NFC SOUTH`, `VIEW STANDINGS`): one screen, two page backgrounds. |
| `live_event_frenzy_modal_udfa_0002` | `data/pilot_runs/2026-11-10_udfa/steps/0002_LIVE_EVENT_FRENZY_MODAL.json` | The modal Escape opens on the LIVE EVENT tab during the **UDFA** period (`ADVANCE FREE AGENT FRENZY`, `ADVANCE TO NEXT HOUR`, `SIMULATE TO OF FRENZY`, `CANCEL`) — the same modal as free agency. |
