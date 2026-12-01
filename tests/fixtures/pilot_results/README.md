# `pilot_results` — real pilot `result.json` receipts

`week_16_advance.json` is one **real** `advance` receipt copied from `data/tuning/seasons/`
(git-ignored), with its `source` key naming the original: the `p5loop3` clone's week 16 →
week 17 advance on 2026-11-30, `status: ok`, `to.phase: WEEK`, `to.week: 17`. It is the
shape `tools/madden_pilot/__main__.py` prints on stdout — a run-dir line, the ntfy summary
`jobs._summary(...)` and `json.dumps(result, indent=1)` — which `tests/test_season_loop.py`
rebuilds around it to pin `season_loop._last_json_object`.

Nothing here needs a PC, a save, or a database: the tests read the receipt as text.
