# Supersim fatigue rotation probe

**The committed receipt for ledger version `fatrot-1`** (M-4911/M-4912, `FATIGUE_ROTATION_PROBE_PLAN` U4–U6,
2026-12-14, `builder-231` / `deepseek-v4.1-flash`). It records the six-point supersim fatigue probe, the
decision-rule verdict the probe's own reporter gives, **JR's recorded acceptance of P7** (HBSubstitutionFatigueThreshold
`0.4`, MultiplierRb `2.3`, M-4911, in chat 2026-12-14, recorded by `orchestrator-19`; **JR reconfirmed P7 knowing
guard 3 failed on 2026-12-14**, M-4913/M-4919), and the 13-op overlay
`Mu_FatigueRotation1.fbmod` installed into `Mu Tune`.

The machine-readable report is `data/tuning/runs/fatigue-base/rotation_report.json` (with `.md` beside it),
written by `engines.tuning.rotation_probe report` over the six run folders. Every number below is from that file.

## Goal

The shipped sim gives RB1 a normal workload but fields two-back rooms: `RB_ROTATION_MEASURE.md` §4 measured
RB1 214.5 carries (real 208), RB2 78 (93), RB3+ 14.5 (49), team RB 310.5 (360) on the P6-04 RPLY window,
with the top two backs taking 94.4% of RB carries against 86.6% real. This probe measured whether the two
`supersim_fatigue` fields that govern in-sim back substitution close that gap — **without moving RB1 off its
already-normal workload** — on the P4-06 scoring loop.

## Method

- **Loop:** `engines.tuning.supersim_loop --rotation`, the P4-06 method unchanged: one 13-op `ebx-set` build of
  `supersim_fatigue`, **3 fresh clones** and 3 complete regular seasons per point, scored with
  `engines.tuning.compare` over **398 stats** against `data/tuning/targets_2015_2025.json` (2015–2025). The mean
  over the three repeats is the point's score.
- **Gate (unchanged):** **A** mean score ≤ **0.210** (the D48 bar); **B** no stat beyond **2.0 band widths** in any
  repeat (re-scored per snapshot by the reporter); **C** report-only at the loop's **0.03** `NOISE_FLOOR`.
- **Rotation:** after each season the repeat's save is loaded into its own scratch database
  (`madden_tune_<run>_r<k>`, `--reseed`, `--no-engines`, `--no-league-office`) and measured read-only by
  `engines.tuning.rotation_probe.measure` through `tools.rotation_measure`: RB1/RB2/RB3+/team RB carries, HB chart
  depth, shares (including the **WR1 receiving-yards share control**) and the QB/WR carry leak, each the **median
  over 32 team-seasons per repeat** (one 2026 season, 32 teams; a point's value is the median of its three repeat
  medians). `restored_gap` is 0 on every repeat (`ok: true`), so the raw and restored carries are identical.
- **Points** (save names letters-only to avoid OCR confusion; `CAREER-MU2026` base at **2026 week 2**, so every
  clone inherits the same 16 week-1 games — absolute levels carry a constant offset and are not compared with
  P4-01's week-1 season):

| Point | Run folder | Save | Threshold | MultiplierRb | Purpose |
|---|---|---|---:|---:|---|
| P0 | `fatigue-base` | `CAREER-TUNE-FATBASE` | 0.5 | 2.1 | incumbent baseline |
| P1 | `fatigue-thr-a` | `CAREER-TUNE-FATTHRA` | 0.4 | 2.1 | threshold down |
| P2 | `fatigue-thr-b` | `CAREER-TUNE-FATTHRB` | 0.6 | 2.1 | threshold to vanilla |
| P3 | `fatigue-mrb-a` | `CAREER-TUNE-FATMRBA` | 0.5 | 1.9 | multiplier to vanilla |
| P4 | `fatigue-mrb-b` | `CAREER-TUNE-FATMRBB` | 0.5 | 2.3 | multiplier up |
| P7 | `fatigue-comb` | `CAREER-TUNE-FATCOMB` | 0.4 | 2.3 | combined P1 + P4 |

  P5/P6 (conditional extra steps) were not run: the first steps already moved the targets.

## The six-point table

Real-NFL medians (2015–2025, 352 team-seasons, the measurement's own nflverse cache): **RB1 208, RB2 93,
RB3+ 49, team RB 360** carries; RB1 rush share 57.5%, RB2 25.9%, top-2 86.6%; WR1 receiving-yards share 40.2%.

| Point | Run | Thr / Mult | Mean score (3 repeats) | Gate A ≤0.210 | Gate B: max width per repeat (≤2.0) | Gate C vs P0 |
|---|---|---|---:|---|---|---|
| P0 | `fatigue-base` | 0.5 / 2.1 | **0.1853** (0.183, 0.162, 0.211) | pass | pass — 1.46, 1.43, 1.50 | — |
| P1 | `fatigue-thr-a` | 0.4 / 2.1 | **0.1817** (0.184, 0.180, 0.181) | pass | pass — 1.60, 1.33, 1.71 | ok (−0.004) |
| P2 | `fatigue-thr-b` | 0.6 / 2.1 | **0.1730** (0.167, 0.184, 0.168) | pass | pass — 1.62, 1.38, 1.18 | ok (−0.012) |
| P3 | `fatigue-mrb-a` | 0.5 / 1.9 | **0.1753** (0.164, 0.177, 0.185) | pass | pass — 1.37, 1.29, 1.66 | ok (−0.010) |
| P4 | `fatigue-mrb-b` | 0.5 / 2.3 | **0.1640** (0.167, 0.166, 0.159) | pass | pass — 1.19, 1.47, 1.50 | ok (−0.021) |
| P7 | `fatigue-comb` | 0.4 / 2.3 | **0.1880** (0.190, 0.199, 0.175) | pass | pass — 1.46, 1.71, 1.77 | ok (+0.003) |
| real | — | — | — | — | — | — |

All six points pass gates A and B (no stat beyond 2.0 band widths in any repeat) and none is a regression on C.

| Point | RB1 | RB2 | RB3+ | Team RB | HB/team-week | One-HB team-weeks | RB1 rush share | RB2 rush share | Top-2 rush | RB1 rec share | RB2 rec share | Top-2 rec | RB1 downs | **WR1 rec yds (control)** | QB carries (leak mean) | WR carries (leak mean) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| P0 | **234.0** | **81.5** | **15.5** | **330.5** | 3.81 | 0 | 70.3% | 23.3% | 95.1% | 65.0% | 24.5% | 89.4% | 51.5% | **42.2%** | 78.7 | 7.2 |
| P1 | 216.0 | 94.5 | 27.5 | 329.0 | 3.81 | 0 | 65.3% | 26.9% | 91.8% | 60.8% | 25.8% | 86.0% | 46.0% | 42.7% | 78.3 | 7.1 |
| P2 | 241.5 | 71.0 | 13.5 | 333.0 | 3.75 | 0 | 72.9% | 21.5% | 95.7% | 69.8% | 22.4% | 89.6% | 52.5% | 41.0% | 77.3 | 7.2 |
| P3 | 240.5 | 75.5 | 13.5 | 333.5 | 3.81 | 0 | 73.2% | 23.4% | 96.0% | 64.9% | 23.1% | 89.9% | 53.6% | 42.1% | 78.4 | 7.1 |
| P4 | 225.5 | 87.5 | 20.0 | 337.5 | 3.78 | 0 | 67.3% | 26.0% | 93.9% | 61.6% | 26.2% | 88.9% | 48.4% | 42.2% | 79.7 | 7.3 |
| P7 | **204.0** | **96.0** | **31.0** | **335.5** | 3.72 | 0 | 62.6% | 28.8% | 91.3% | 57.9% | 27.9% | 84.7% | 47.3% | **42.9%** | 78.0 | 7.0 |
| real | 208.0 | 93.0 | 49.0 | 360.0 | — | — | 57.5% | 25.9% | 86.6% | 54.2% | 26.3% | 82.2% | — | 40.2% | — | — |

`restored` carries equal the raw medians at every point (no carries to restore on these fresh saves after the F1
loader fix; `restored_gap.ok: true`). The WR1 control stays inside P0's own repeat spread of 1.05 points at P7
(42.9% vs 42.2%, +0.7 points).

### Baseline error bar (P0's own per-repeat spread, max − min)

| metric | P0 repeat medians | spread |
|---|---|---:|
| RB1 carries | 234.0 / 234.0 / 238.5 | 4.5 |
| RB2 carries | 81.5 / 87.0 / 68.0 | **19.0** |
| RB3+ carries | 19.0 / 13.5 / 15.5 | 5.5 |
| team RB carries | 327.5 / 330.5 / 332.5 | **5.0** |
| WR1 receiving-yards share | 42.18% / 42.46% / 41.41% | 1.05 pts |
| HB per team-week | — | 0.06 |

## Decision-rule verdict (§2.6, as the reporter computes it)

The reporter's `decision()` compares each point's median with P0's and calls a metric **moved** only when the
difference is **strictly greater** than P0's own per-repeat range; guard 3 needs RB2 or RB3+ **and** the team RB
total each to rise beyond that spread. Its verdicts on the six points:

| Point | Verdict | Failed guard(s) | `redistribution_only` |
|---|---|---|---|
| P0 | baseline | — | no |
| P1 | moved, not worth considering | 3 (RB3+ rose, team total did not rise beyond spread) | **yes** |
| P2 | moved, not worth considering | 3, 4 (RB1 241.5 outside 190–230), 5 (WR1 41.0%) | no |
| P3 | moved, not worth considering | 3, 4 (RB1 240.5 outside 190–230) | no |
| P4 | moved, not worth considering | 3 (RB3+ +4.5 < 5.5 spread; team +7 > 5 but RB2 +6 < 19) | no |
| P7 | moved, not worth considering | 3 (team total +5.0 equals the 5.0 spread, not beyond it; RB2 +14.5 is inside the 19.0 spread) | **yes** |

**P7 against the five clauses:**

1. **Gate A and B pass:** mean 0.1880 ≤ 0.210; no repeat has a stat beyond 2.0 band widths (max 1.77).
2. **Not a regression:** mean is +0.0027 over P0, well inside the 0.03 noise floor.
3. **Guard 3 — the strict reporter fails it.** RB3+ rose from 15.5 to 31.0 (+15.5 > 5.5 spread) and the team RB
   total rose from 330.5 to 335.5 (+5.0), but +5.0 **equals** P0's spread of 5.0 rather than exceeding it, and
   RB2 rose +14.5 against a 19.0 spread. The reporter therefore labels P7 `redistribution_only: true` and
   *moved, not worth considering*.
4. **RB1 guard passes:** median 204.0 is inside 190–230 (real 208).
5. **WR1 control passes:** 42.9% vs 42.2%, a +0.7-point move inside the 1.05-point spread.

**Discrepancy on record.** M-4911's summary said P7 "meets every decision-rule clause" and that "RB2/RB3+ and
team carries all beyond the baseline spread". The report's own numbers do not support that reading: RB2 +14.5 is
inside the 19.0 spread and the team total +5.0 equals the 5.0 spread. This report records the reporter's actual
verdict (P7 failed guard 3 under the strict `>` rule and carries the `redistribution_only` label) and flags the
mismatch for `audit-cp`/JR rather than repeating the summary. **JR's acceptance of P7 is recorded in M-4911
(2026-12-14)**, relayed with a summary that said P7 met every clause. `audit-cp` asked JR to reconfirm P7 knowing
it fails guard 3 (M-4913); **JR reconfirmed P7 on 2026-12-14 knowing guard 3 failed on a +5.0 against 5.0 tie and
RB2 inside spread** (M-4919 resolved 2026-12-14). The rollback section does not apply. P4 has the
better score (0.1640 vs 0.1880) but leaves RB1 heavy at 225.5 (vs real 208) with weaker rotation
(RB2 87.5, RB3+ 20.0, team 337.5); P7 is the best rotation of the six (RB1 204 at real, RB2 96 at real, RB3+
31.0 doubled, team 335.5) with the WR1 control flat and score within noise of P0.

## JR's acceptance of P7 (M-4911, 2026-12-14)

**Accepted:** `supersim_fatigue.HBSubstitutionFatigueThreshold = 0.4` and `supersim_fatigue.MultiplierRb = 2.3`
as ledger version **`fatrot-1`** (run label `fatigue-rotation-1`), shipped as the 13-op overlay
`Mu_FatigueRotation1.fbmod`: the 11 other Sabos fatigue diffs carried as base ops, the two accepted fields set,
installed into `Mu Tune` and verified there. `Mu Base` is **not** touched by any agent; it is JR's own step after
a short A4/A7 window in `Mu Tune` (plan Q2).

## Ledger receipt (`fatrot-1`)

Recorded in `mu_scratch_fatrot231` (migrated, populated from the 2,528-constant / 14-freeze `frozen.json`, then
two `add`s, `freeze --set-by JR`, `export`, scratch DB dropped). `data/tuning/frozen.json` now holds **2,530
constants across 15 versions**, **15 freezes**; the other 14 versions, their 14 freeze declarations and the
`sources` block are byte-identical to before (sha256 `a08fda1a0b6d485d81a04c4989e1c41ad1cec4b715bdfdbb48dce30a91ccecf0`).

| Constant | `p4-final` | `fatrot-1` | Unit / scope / season | Receipt | Run label | Set by |
|---|---:|---:|---|---|---|---|
| `supersim_fatigue.HBSubstitutionFatigueThreshold` | 0.5 | **0.4** | null / `supersim` / 2026 | `docs/reference/FATIGUE_ROTATION_PROBE.md` | `fatigue-rotation-1` | `builder-231` |
| `supersim_fatigue.MultiplierRb` | 2.1 | **2.3** | null / `supersim` / 2026 | `docs/reference/FATIGUE_ROTATION_PROBE.md` | `fatigue-rotation-1` | `builder-231` |

The version is frozen `frozen_by: JR`, report `docs/reference/FATIGUE_ROTATION_PROBE.md`, run label
`fatigue-rotation-1`, note citing M-4911. `python3 -m tools.tuning_ledger diff p4-final fatrot-1` reports the
two rows as `changed` (0.5→0.4 and 2.1→2.3); because `fatrot-1` is a two-row overlay version, the same diff also
lists the other 2,182 `p4-final` rows as `removed` (the same shape as any point version such as `p4-05` or
`m-3766`). `TUNING_LEDGER.md` carries the `fatrot-1` domain row and `P6_05_FREEZE_DECLARATION.md` the
post-freeze section with the two-row diff.

## Mod build, install and read-back

- **Build:** `data/mod_builds/fatigue_rotation_1/` (git-ignored): `recipe.json` is the 11 `base_ops` from
  `data/p4/fatigue_comb_space.json` plus the two tuned fields as `ebx-set` ops (13 ops total; `Name` excluded),
  title `Mu Fatigue Rotation 1`, version `fatrot-1`, category Gameplay, route `harness`.
  Built with `python3 -m tools.mod_builder build fatigue_rotation_1` (MmcHarness.exe, game build 3491796):
  `info` → one `ebx-set-batch` of 13 ops → `export-mod`, ending in check.
  - **fbmod:** `data/mod_builds/fatigue_rotation_1/fatigue_rotation_1.fbmod`, **1,006 bytes**, sha256
    `3dd1ac75107151d95cfad54b6c9500c262a4414cd2d910b5a9c005f5b7386aeb`.
  - **`check.json`:** `"ok": true`, 6 resources (5 embedded icon/screenshot records + **1 ebx payload**, the
    `supersim_fatigue` asset, all `FMENC001`), `missing`/`extra`/`details_mismatch`/`unencrypted` empty; version
    `fatrot-1`, game build 3491796.
  - **Project read-back** (`MmcHarness ebx-dump --project` on the built project, saved in
    `data/mod_builds/fatigue_rotation_1/project_readback.json`): **13/13** ops at the exact values
    (`HBSubstitutionFatigueThreshold` 0.4, `MultiplierRb` 2.3, and all 11 base ops: `InsideRunFatigue` 0.05,
    `MultiplierDefensiveCover` 3, `MultiplierDefensiveRush` 3.3, `MultiplierWr` 1,
    `OLSubstitutionFatigueThreshold` 1, `PlayRunFatiguePerYard` 0.0022, `PlayerTackleFatigue` 0.05,
    `QBSubstitutionFatigueThreshold` 1, `RunBreakTackleFatigue` 0.04, `TESubstitutionFatigueThreshold` 0.04,
    `WRSubstitutionFatigueThreshold` 0.2).
- **Install:** `python3 -m tools.mod_builder install fatigue_rotation_1 --pack "Mu Tune"` (PC-1 lease held for
  the pack edit only; Madden, MMC Manager and EA untouched / not running). Copied to
  `.../Mods/Madden27/Mu_FatigueRotation1.fbmod` (same sha256), `Mu Tune` rebuilt as `Mu Base` + this mod on top:
  **19 of 70 mods on**, this one last and enabled, `SelectedPack = Mu Tune`; config backup
  `manager_config.backup-20261214-153653-before-mu-tune.json`. **`Mu Base` was not written** (still 69 entries,
  18 enabled, last `Mu_MuSupersimP4Final.fbmod`).
- **Not done here (by handoff):** no Madden launch and no applied-pack read-back (P4-04 method); the applied
  13/13 verification happens on JR's launch of `Mu Tune` during the short A4/A7 window before he adds the overlay
  to `Mu Base`.

## Limits

- **Team RB total is still 335.5 against 360 real** (24.5 carries a team-season short): the substitution fields
  redistributed the backfield without fixing the overall rushing pie — the possession-model gap remains. QB
  carries are still ~78.0 a team-season (61.8 real in `RB_ROTATION_MEASURE.md` §4) and WR carries 7.0, so the
  missing carries are not fully recovered by the backs.
- **32 team-seasons per point, 3 repeats:** one 2026 season on the cloned `CAREER-MU2026` week-2 base (so the 16
  week-1 games are shared and absolute levels carry a constant offset), one franchise, 3 independent seasons. No
  league-wide sample.
- **Baseline spread is wide on two of the three targets:** RB2 19.0 carries and team RB 5.0 at P0; P7's RB2
  +14.5 and team +5.0 do not clear that bar under the strict decision rule (hence the `redistribution_only`
  label). RB3+ +15.5 clears its 5.5 spread.
- **Only 6 points run:** P5/P6 extensions were not run; the probe is the two first steps and the combined point.
- **HB depth stays 3.72–3.81 a team-week** (season-end chart, week 19), zero one-HB team-weeks: a third back is
  available on the chart, and roster construction remains a separate lever for RB3+ beyond 31 carries.
- **WR1 control:** 42.2% → 42.9% (inside P0's 1.05-point spread); the change is RB-specific, not a general
  substitution shift.
- **No A4/A7 re-read:** the probe is a sim-season walk with no weekly league office and no offseason. A short
  A4/A7 window in `Mu Tune` precedes JR's `Mu Base` step (plan Q2/R5).
- **Restored gap:** zero on every repeat (`ok: true`); `line_gap_carries` reports 1 across the ingest and no
  restored carries.

## Provenance

- **Run folders** (git-ignored): `data/tuning/runs/fatigue-base`, `fatigue-thr-a`, `fatigue-thr-b`,
  `fatigue-mrb-a`, `fatigue-mrb-b`, `fatigue-comb`; each has `config.json`, `log.jsonl`, `iter_000/snapshot_*.json`
  and `iter_000/rotation_*.json`. The reporter wrote `rotation_report.json` and `rotation_report.md` into
  `data/tuning/runs/fatigue-base/`.
- **Scratch databases:** the 18 rotation-measurement databases `madden_tune_fatigue_{base,thr_a,thr_b,mrb_a,mrb_b,comb}_r{0,1,2}`
  on `madden-db` (PC-1) are kept read-only for audit, not dropped by U5/U6. The ledger scratch database
  `mu_scratch_fatrot231` was dropped after export.
- **Void run folders** from the PC blocks (`fatigue-base.void-*`, `fatigue-thr-a.void-*`, `fatigue-thr-b.void-*`)
  are not read by the report.
- **Committed artifacts (U6):** `data/tuning/frozen.json` (2,530 constants, 15 freezes), `docs/reference/TUNING_LEDGER.md`,
  `docs/reference/P6_05_FREEZE_DECLARATION.md`, `PROJECT_SPEC.md`, `tests/test_tuning_ledger.py`,
  `engines/tuning/tuning_ledger.py` (canonical entries for `fatrot-1`), and the plan moved to `docs/done/`.
- **Mod build folder** (git-ignored): `data/mod_builds/fatigue_rotation_1/` (`recipe.json`, `build.log`,
  `check.json`, `project_readback.json`, `.fbproject`, `.fbmod`, `work/`).

## A4/A7 acceptance window (2026–2028) — one miss (A4.offseason 2026), A7 PASS on corrected baseline (2026-12-15, corrected 2026-12-15)

The plan's Q2 acceptance step: with `Mu_FatigueRotation1.fbmod` (`fatrot-1`) active in the **Mu Tune** pack (19
mods, `Mu_MuSupersimP4Final` beside it), walked the 2026–2028 seasons on the fresh clone `CAREER-TUNE-FATWINDC` /
scratch database `madden_tune_fatwindc` and re-read A4 (trades) and A7 (rookie usage) with
`engines.tuning.decision_compare`. Evidence reports: `data/tuning/seasons/FATWINDOW/` … `FATWINDOW7/` (git-ignored).

| gate | band | measured | verdict |
|---|---|---|---|
| A4.in_season | 3–25 each; mean 5–21 | 2026 **16**, 2027 **20**, 2028 **19** — mean **18.33** | **PASS** |
| A4.offseason | ≥45 each; mean 45–84 | 2026 **43** (63 stalled, 4 expired); 2027 **81** (5-stage receipt); 2028 unmeasured | **FAIL** — 2026 under the per-season floor |
| A7, corrected target (2027 class n=200) | median 13±2; 8+ 69.1%±10; 12+ 54.4%±10 | median **13** ✓; 8+ **63.5%** ✓; 12+ **55.0%** ✓ | **PASS** |
| A7, corrected target (pooled 2027–28 n=390) | same | median **13** ✓; 8+ **60.8%** ✓; 12+ **52.1%** ✓ | **PASS** |

**A7 baseline corrected 2026-12-15 (`b5220d1f`, `7900d101`):** the window originally scored A7 against
`decision_targets`' nflfastR **stat-week** count (`stats_player_reg.games`), which undercounts real games
appeared in for 58% of the real cohort (`docs/reference/A7_SNAP_BASELINE.md`, `275f2ab6`). Rebuilt from the
cached PFR snap-count games (n=2,326: median **13.0**, 8+ **69.1%**, 12+ **54.4%**; source `pfr_snap_counts`),
A7 reads **PASS** on both the 2027 class and the pooled cohort. Meaningful usage (≥10 snaps/downs) agrees (real
8+ 45.8%, 12+ 31.9%, mean 7.10 vs Mu 40.5% / 34.6% / 6.51); Mu rookies are if anything a little lighter than
real. The original A7-FAIL readings were against the old target and are superseded.

**Window verdict (corrected): A4.in_season PASS; A4.offseason FAIL on 2026's 43; A7 PASS** — one miss left
(two trades in one season, no attribution to the overlay; no no-overlay control run has been made). The 2028
offseason stopped at RESIGN (`SEA` roster 75 → 83 > 80, save-writer refusal; evidence
`data/tuning/seasons/FATWINDOW7/evidence/defect_2028_resign.json`), so the 2028 offseason is unmeasured and the
3-season A4.offseason mean not reached; the RESIGN roster-limit defect was fixed afterwards (`d3af9ba9`,
offseason engine trades that would overflow the roster are refused) but the window was not resumed.

**JR's decision (2026-12-15):** `fatrot-1` stays frozen and `Mu_FatigueRotation1.fbmod` is **promoted to Mu
Base** — JR ruled "generating RB rooms is way more important to me than offseason trades": the one remaining
miss (A4.offseason 2026 = 43) is a single-season, two-trade shortfall with no mechanism to blame the overlay,
and the rotation gain was the point. See the promotion section below.
Engine/pilot defects met and fixed while walking the window: open-negotiation trade revert (`384e0f73`), COMBINE
tryouts (`d253a5f9`, `bfedcb25`), active-negotiation type filter (`976fc511`), draft-class dev trait (`3940c67f`),
week-band and header-read fixes (`44654d8b`, `b957ebbb`, `81a6eda5`, `bb90bd0c`), UDFA/redraft roster trim
(`fe02e9d3`), RESIGN roster-limit refusal (`d3af9ba9`), cold-boot splash (`7d944c77`) and covered-rail refusal
(`c5323a9c`).

## Promotion to Mu Base (2026-12-15, JR)

**JR's ruling:** promote `fatrot-1` into `Mu Base` — the RB-room gain outweighs the single-season A4.offseason
miss. While promoting, JR also ruled that the `mod_builder` guard that refused `Mu Base` ("JR keeps that pack by
hand") was not his rule: agents may install to `Mu Base` **when the change is versioned**, and must notify him
(builder-243 changes the guard; tracked in M-5075).

**What was done (orchestrator-19, PC-1 lease held for the pack edit):**
- Backup `manager_config.backup-20261215-213815-before-mu-base-fatrot1.json` (the MMC config as it was with
  `SelectedPack = Mu Tune`).
- `Mu Base` rewritten with `pipeline.mod_packs.write_pack` as its 69 entries + `Mu_FatigueRotation1.fbmod`
  **last and enabled** — 70 entries, 19 enabled — and `SelectedPack = Mu Base`. The overlay's sha256 is
  `3dd1ac75107151d95cfad54b6c9500c262a4414cd2d910b5a9c005f5b7386aeb` (the built `fatigue_rotation_1.fbmod`).
- Launch on `Mu Base` (`data/pilot_runs/fatrot1_mu_base_verify/`): MMC applied the pack; the applied
  `ModData/Mu Base/Data/mods.json` (19 entries, written 21:43) includes `Mu Fatigue Rotation 1`; Madden started
  and was stopped after the EA launch-helper splash covered it (the pilot refused to press through the splash).
- Version: `fatrot-1` in `data/tuning/frozen.json` (2,530 constants, 15 freezes; `HBSubstitutionFatigueThreshold`
  0.4, `MultiplierRb` 2.3) — no frozen row edited.

**Rollback:** untick `Mu_FatigueRotation1.fbmod` in `Mu Base` (or restore the backup config with MMC closed), or
the `fatrot-2` ledger route in the Rollback section.

## Rollback

1. Declare ledger version **`fatrot-2`** recording the incumbent values (`supersim_fatigue.HBSubstitutionFatigueThreshold`
   = 0.5, `supersim_fatigue.MultiplierRb` = 2.1) with a rollback reason in the note, report to this receipt or
   the reason, run label; freeze `fatrot-2` by JR and re-export `data/tuning/frozen.json`. No frozen row is
   edited and `p4-final` stays untouched.
2. Untick (or remove) `Mu_FatigueRotation1.fbmod` in `Mu Tune` — or in `Mu Base` if JR has added it — with the Mod
   Manager closed; to restore the pack config as it was before the U6 install, copy
   `manager_config.backup-20261214-153653-before-mu-tune.json` back to `manager_config.json` with the Manager
   closed.
3. Runtime effect is the pack selection, not an engine code path: no save migration and no engine change is
   involved.
