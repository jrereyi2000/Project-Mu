# Does the 2027 CFB class fit Project Mu? — measured 2026-12-14

JR imported `CAREERDRAFT-CFB2027` into `CAREER-DEC14-05h45m11a-AUTOSAVE`. Read with
`pipeline/save_reader/pc_save_reader.mjs` (3,048 players, **450 draft prospects**, week index 0), the class's
own ratings and OVRs were taken from the save and run through `tools/draft_class_fit`. Reproduce with:

```
node pipeline/save_reader/pc_save_reader.mjs CAREER-DEC14-05h45m11a-AUTOSAVE --out snap.json
python3 -m tools.draft_class_fit --rows rows.json        # rows built from draft_class + players
```

## The level fits, within one band

| band | n | actual | expected (`PRIOR_PICK_OVR`) | gate |
|---|---|---|---|---|
| 1–8 | 8 | 76.0 | 74.8 | pass |
| 9–32 | 24 | 73.9 | 74.0 | pass |
| 33–64 | 32 | 71.1 | 72.2 | pass |
| 65–128 | 64 | 67.7 | 69.0 | pass |
| 129–256 | 128 | 66.5 | 65.0 | **fail (+1.5, tolerance 1.5)** |
| undrafted | 194 | 61.1 | 60.0 | pass |

The top of the class is marginally strong (76.0 vs 74.8) and days 2 and 3 are marginally weak, but only the
third day is outside tolerance. This is a close class, not a broken one.

## Dev shares are almost exactly on target

| trait | actual | expected |
|---|---|---|
| Normal | 84.4% | 84.5% |
| Star | 13.1% | 12.0% |
| Superstar | 2.0% | 3.0% |
| X-Factor | 0.4% | 0.5% |

Because `dev_trait` multiplies growth directly (`engines/progression.py:10`), this is the most important
result: the class will not inflate development.

## Ratings and OVR agree — 446 of 450

`ovr_weights.predict_ovr` reproduces the game's own OVR within ±1 for **446 of the 450** prospects. The four
misses are **all long snappers** (stored 30–36, predicted 35–48), which is the archetype the fitted weights
are weakest on. There is therefore no phantom OVR jump on load and no progression drag.

## What does not fit: the position shape, and it is the specialists

| | mean OVR | n |
|---|---|---|
| K | **70.2** | 4 |
| P | **70.2** | 4 |
| QB | 69.6 | 20 |
| LT | 68.3 | 16 |
| RE | 67.7 | 19 |
| … | | |
| CB | 64.5 | 56 |
| TE | 63.6 | 25 |
| MLB | 63.4 | 28 |
| FS | 62.2 | 15 |
| LS | **34.0** | 4 |

Kickers and punters average **70.2 — better than every quarterback and every skill position**. In a real
class they sit near the bottom. Long snappers read 34 because their ratings are low by design and the
`LS_Accurate`/`LS_Power` archetype weights are poorly fitted.

Position counts are also worth a look in the writer: 57 WR, 56 CB, 42 DT, 39 HB, 20 QB against 4 K, 4 P,
4 LS and 3 FB.

## Verdict

**Verdict: FAIL, on three gates that are one tune each.** The class is already close on the two things that
decide whether it plays fair in Project Mu — the OVR level by pick and the dev-trait shares — and it is
consistent with its own ratings. The tuning that remains is positional:

1. **Specialists down.** K/P at 70 OVR is the clearest defect; LS should not be an archetype the gate scores
   at all until `ovr_weights` fits it properly.
2. **Third day down 1.5.** Picks 129–256 are slightly rich.
3. **Top end up ~1.** Picks 1–8 could carry one more point of headroom.

Two gate defects found while reading the report (both display/semantics, not class defects):

- **Self-consistency at expected 1.0 can never pass** with a row it cannot fit; with LS in the class it will
  always fail. The share should be compared to ~0.98, or LS excluded, and the line printed with enough
  precision to show 0.991 rather than 1.0.
- The position gate's expected value is a flat 64.6 (`POSITION_SCALE` is 1.0 everywhere), so its verdict is
  "not tuned yet" rather than a straight comparison. Tuning `POSITION_SCALE` per position group is the same
  job as the specialist fix.
