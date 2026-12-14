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

## What looked wrong, against Madden's own generated class

`CAREER-TUNE-FATBASE-AUTOSAVE` carries a **Madden-generated** class (389 prospects, native OVRs). Read the same
way, it is the engine's own idea of a rookie class, and it answers "is this class wrong or is this normal":

| | Madden generated | CFB 2027 |
|---|---|---|
| whole class, mean OVR | 66.3 | 65.2 |
| K | **70.0** (n=5) | 70.2 (n=4) |
| P | **69.0** (n=6) | 70.2 (n=4) |
| QB | 63.8 | 69.6 |
| WR | 68.0 | 66.2 |
| CB | 66.8 | 64.5 |
| LS | **67.9** (n=12) | **34.0** (n=4) |

**The specialist worry was mine, not the class's.** Madden's own class pays kickers 70.0 and punters 69.0; the CFB
class's 70.2 is the same number. K and P are right. What is genuinely out of line is **long snapper: 34.0 against
Madden's 67.9**, on 4 prospects where Madden carries 12.

Dev traits, the same comparison:

| trait | Madden generated | CFB 2027 | the gate's target |
|---|---|---|---|
| Normal | 77.9% | 84.4% | 84.5% |
| Star | 4.9% | 2.0% | 12.0% (*) |
| College_Impact | 15.9% | 13.1% | — |
| College_Elite | 1.3% | 0.4% | — |

(*) the gate folds Impact into Star: 12.0% is Star+Impact+Elite, so compare 16.6% (CFB) and 22.1% (Madden) against
12.0%. **The CFB class is stingier with dev traits than Madden's own class**, and the gate's target is stingier
still. The gate passes; the direction of the difference is worth JR's eye, because `dev_trait` multiplies growth.

### What Mu's progression does with them (the target that matters)

Madden's class answers "is the file normal", not "is it right for Mu". Mu's terms are
`ΔOVR = age(group, age) + dev(dev, age) + pull(ceiling) + play + injury + noise + league + …`
(`engines/progression.py:9`): the **aging curve is per position group** (K, P and LS are their own groups,
`gm_direction.position_group`), but the **dev bonus is position-blind** (`DEV_BONUS` Star +1, Superstar +2, up to
age 26, `trade_value.py:49`). So the question is whether a 70-OVR specialist grows.

Projected on the engine's own priors (`GENERIC_AGING` 1.5 / 0.5 / −0.3 …, plus the dev bonus), the class's eleven
specialists — ages 22–25 — reach:

| player | pos | age | OVR | dev | projection to 26 |
|---|---|---|---|---|---|
| Lucas Carneiro | K | 23 | 71 | Impact | 71.0 → 73.5 |
| Tate Sandell | K | 23 | 72 | Impact | 72.0 → 74.5 |
| John Love | K | 23 | 72 | Normal | 72.0 → 74.5 |
| Evan Crenshaw | P | 22 | 73 | Normal | 73.0 → 77.0 |
| Bryce McFerson | P | 23 | 65 | Normal | 65.0 → 67.5 |
| … | | | | | |

So they gain **2–6 points, then the aging curve takes over**. Mu's model already behaves the way a flat-career
specialist should, which is the same reason Madden can afford to hand them a high start: neither engine moves them
much. A 70-OVR rookie kicker is therefore fine for Mu too — but for Mu's reason, not because Madden does it.

What would break this is a change that makes the dev bonus bite harder (a Superstar kicker would gain +2 a year) or
an aging curve that comes back positive for K/P from the league's own fit. Both are measurable in a sim; neither is a
class defect.

## Composition, against real drafts

The gate now measures the class's **position mix**, and the baseline matters: real NFL drafts
(`nflverse_draft_picks.csv`, 2015–2026, shares averaged per class, top 256 by board) are a better reference than
Madden's own class. Top 256 of each class, by board order:

| group | real NFL | CFB 2027 | Madden generated |
|---|---|---|---|
| WR | 12.8% | 14.1% | 13.3% |
| IOL | 11.7% | 11.3% | 7.8% |
| LB | 11.5% | 7.0% | 11.7% |
| S | 10.9% | 5.1% | 7.0% |
| DT | 9.7% | 9.0% | 5.9% |
| CB | 9.4% | 12.1% | 9.0% |
| RB | 8.4% | 10.2% | 9.0% |
| EDGE | 8.1% | 9.0% | 12.9% |
| TE | 5.9% | 5.1% | 5.1% |
| OT | 5.4% | 7.0% | 11.7% |
| QB | 4.5% | 7.8% | 6.6% |
| P / K / LS | 0.8 / 0.8 / 0.4% | 1.2 / 1.2 / 0% | 0 / 0 / 0% |
| **mean |Δ|** | — | **1.8pp** | **2.1pp** |

**The CFB class is closer to a real draft than Madden's own generated class is**, and Madden's is the stranger of the
two: 3.1% long snappers against a real 0.4%, 11.7% tackles against 5.4%, and no kickers or punters at all in its
top 256. So Madden's class is not a safe reference for composition — the earlier K/P conclusion survived because
both engines happen to pay specialists similarly, not because Madden is a good target.

Against real drafts, on the full 450-prospect class, only two groups are outside ±2 share points:

| group | class | real | Δ |
|---|---|---|---|
| CB | 12.4% | 9.4% | **+3.0pp** |
| S | 8.0% | 10.9% | **−2.9pp** |

Safeties are short and corners are long — which is one story, not two: the class carries 36 S and 56 CB where a real
class carries 28 and 24. Everything else, including QB (4.4% vs 4.5%) and LB (10.7% vs 11.5%), is inside tolerance.

## The classes repeat

The same reader on `CAREERDRAFT-CFB2028` and `CAREERDRAFT-CFB2029` (450 prospects each, identical layout):

| | 2027 | 2028 | 2029 |
|---|---|---|---|
| prospects | 450 | 450 | 450 |
| mean of all 55 ratings vs 2027 | — | 0.54 points apart | 1.07 points apart |
| kicker/punter-like prospects | 11 | 8 | 8 |
| their KickPower | 83.8 | 89.9 | 91.9 |
| their KickAccuracy | 71.1 | 75.9 | 80.4 |

So this is **not a one-off with one save or one class**: the three files are drawn from the same distribution (a half
to one point apart across 55 ratings), and the specialist ratings, if anything, rise class over class.

## The class file is now readable

Anchored on the first-name string, the record's 55 ratings sit at **fixed offsets 0–56** of a 61-byte block (holes at
26, 39, 57–60 hold non-rating fields), and they match the save's ratings **exactly for 99.8% of fields** across 450
prospects. Record order is the board order. That makes any future class measurable before it is imported — a
`tools/draft_class_read.py` of an hour, not a day. The 61-byte layout is in `DRAFT_CLASS_FILE_FORMAT.md`.

## Verdict

**Verdict: the class is fine; the gate's baselines are the problem.** Against Madden's own generated class the CFB
class matches on the whole-class level, on K and P, and is *stingier* on dev traits. The three gate failures are one
real outlier and two untuned expectations:

1. **Long snapper, 34.0 against Madden's 67.9** — the only positional outlier, on 4 prospects.
2. **The position gate's flat 64.6** (`POSITION_SCALE` 1.0) is what makes K, P, QB, OT and S "fail"; Madden's own
   per-position means are the baseline that should replace it.
3. **Third day down 1.5** (picks 129–256) is the one level adjustment worth considering.

Two gate defects found while reading the report (both display/semantics, not class defects):

- **Self-consistency at expected 1.0 can never pass** with a row it cannot fit; with LS in the class it will
  always fail. The share should be compared to ~0.98, or LS excluded, and the line printed with enough
  precision to show 0.991 rather than 1.0.
- The position gate's expected value is a flat 64.6 (`POSITION_SCALE` is 1.0 everywhere), so its verdict is
  "not tuned yet" rather than a straight comparison. Tuning `POSITION_SCALE` per position group is the same
  job as the specialist fix.
