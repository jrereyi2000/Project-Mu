# `pilot_results` — real pilot `result.json` receipts

`week_16_advance.json` is one **real** `advance` receipt copied from `data/tuning/seasons/`
(git-ignored), with its `source` key naming the original: the `p5loop3` clone's week 16 →
week 17 advance on 2026-11-30, `status: ok`, `to.phase: WEEK`, `to.week: 17`. It is the
shape `tools/madden_pilot/__main__.py` prints on stdout — a run-dir line, the ntfy summary
`jobs._summary(...)` and `json.dumps(result, indent=1)` — which `tests/test_season_loop.py`
rebuilds around it to pin `season_loop._last_json_object`.

`stop_01_5_advance.json` is a second real receipt from the same git-ignored tree, with its
`source` key naming the original: `p5loop3/stop_01-5/result.json`, the 2026-11-30 offseason
advance `PRESEASON_0 → PRESEASON_1`, `status: ok`. Its `save_sha.last_run` is a nested
`{status, job, run_dir, time}` carrying the **previous** run's status, which is why a stdout
killed just after that object used to be read as a result (audit M-3278 NEW-1):
`tests/test_season_loop.py` cuts the dump there and asserts the parser returns None.

Nothing here needs a PC, a save, or a database: the tests read the receipt as text.
