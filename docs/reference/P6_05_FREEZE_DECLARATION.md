# P6-05 freeze declaration (2026-12-13)

The committed statement of P6-05: **which tuning versions are frozen, what evidence the declaration rests on,
and what a change after the freeze requires.** It exists next to
[`data/tuning/frozen.json`](../../data/tuning/frozen.json) because the reports the freeze cites live in
git-ignored folders (`data/tuning/seasons/RPLY/`, `data/tuning/progression_long_fit.md`): the JSON carries the
declaration mechanically (one `freezes` entry per version) and this page carries the reasoning in the repository.
The machinery, the tables and the commands are in [`TUNING_LEDGER.md`](TUNING_LEDGER.md) and `PROJECT_SPEC.md`
§3.3ab.

**Declared by JR on 2026-12-13** (recorded by `orchestrator-19`, first committed in `cbe55573`; the tooling
defects audit-cp found in it — M-4772 F1/F2 — are fixed in the builder-221 batch, see *How the declaration is
kept* below). **13 versions are frozen**, plus `genscale-1` by follow-up declaration on 2026-12-13 (below), all with `frozen_by: JR`, `run_label: P6-05`, and
`report_path: data/tuning/seasons/RPLY/decisions_2028.md`:

`protorunc-1`, `p4-final`, `p5-12`, `p3-04a`, `m-3766`, `m-4718`, `p4-05`, `p7-01`, `signed_ovr_75`, `v3`,
`v1`, `p8-10`, `p1-10`

The declaration **changes no constant**: `frozen.json` held 2,528 constants at P6-05 — the 2,520
P6-03/P6-03-extension rows plus the 8 `genscale-1` offseason-generation rows recorded on 2026-12-13 — and every
one of them is byte-identical to the pre-freeze value. `genscale-1` was **frozen by JR follow-up declaration on
2026-12-13** (report_path: this document, run_label `P6-05`, values unchanged) — a builder never freezes a version
itself, so it was recorded unfrozen on 2026-12-13 morning and declared by JR later the same day.
**Post-freeze version `fatrot-1` (2026-12-14, M-4911) adds two constants** (below), so the committed snapshot now
holds **2,530 constants across 15 versions** and **15 declarations**; the 14 P6-05 versions are untouched.

## What the declaration rests on

### P6-04 — the RPLY dress-rehearsal window (2026–2028, `madden_tune_rply`)

Report: `data/tuning/seasons/RPLY/decisions_2028.md` (git-ignored; the same run's JSON, features and driver log
sit beside it). Headline: **12 pass, 7 fail, 0 incomplete, 15 not measured** — the window is P6-04 evidence, not
a clean sheet, and JR's call was to freeze the **incumbent** constants rather than tune against a window this
short.

| Gate | Observed | Verdict | Freeze note |
|---|---|---|---|
| A3.between_seasons | 6 (2026 6, 2027 7, 2028 5) | PASS | — |
| A4.in_season | 19.67 mean (22 / 21 / 16) | **PASS (accepted exception, M-4449)** | 2028 week 6's weekly engines were killed mid-week, so the completeness rule reads INCOMPLETE; JR accepted the count with the shortfall on record — a FAIL would need 5+ trades in week 6 alone and the busiest 2028 week had 4. The exception is exact (`data/tuning/acceptance_exceptions.json`, entry `rply-window-2028-week-6`); it changes no threshold and no other gate. |
| A4.offseason | 12 executed | REPORT ONLY (reference band 45–84) | **Accepted exception, not a pass.** The 12 is the *old* engine's output; JR accepted scratch replay evidence instead of a new dress-rehearsal walk before the freeze (M-4752). The A4.offseason tuning landed afterwards (`OFFSEASON_TUNE_RANGE` 95–110, M-4695/M-4705; `OFFSEASON_PASSES` 6, `TUNE_MAX_DRAFT_DAY_PROPOSALS` 16) and measured **55–67 executed** by the moved method on fresh 2029 clones behind the `madden_tune_*` gate. Those constants are now declared under `genscale-1` (below) rather than left unprotected, and the gate itself stays a reference row — no threshold moved. |
| A5 | 2026→2027 21.8%, 2027→2028 14.1% | **FAILED_SHORT, accepted at freeze (M-4764)** | The first pair is in band; the second is not. Cause measured 2026-12-13 (M-4761, `A4_OFFSEASON_GENERATION.md` §6a): the **expiring-contract cohort** falls 619 → 338 and its movers 225 → 137 while the signed group moves 30 → 37 — that is the whole −81 net drop, and the rate inside each group barely moved (expiring 95.3% → 93.8%, signed 3.2% → 3.4%). The CUTDOWN practice-squad promotion collapse is a consequence of full rosters (49 → 6 movers). Current-main replay projects the pair at 17.3–18.4%. **Revisit only if a longer window sustains the 3-season mean below ~19.9%**; the first lever then is the RE-SIGN extension bar, measured on scratch offseasons — not a constant moved blind. **JR ruling 2026-12-14: leave it; reevaluate when the canonical franchise reaches 2030, and again at 2034.** |
| A1 / A2 | career length and retirement age: 7 fails (A1.QB/WR/DL/LB/DB, A2.QB) | FAIL | The long-horizon fit below is the standing answer to these, and it recommends no change. |

### The long-horizon progression fit — Run B (incumbent kept)

Plan: [`docs/done/LONG_HORIZON_PROGRESSION_FIT_PLAN.md`](../done/LONG_HORIZON_PROGRESSION_FIT_PLAN.md) (approved by
JR 2026-12-11, Run B approved as M-4550); report `data/tuning/progression_long_fit.md` (`applied: false`).
`python3 -m engines.tuning.long_progression_fit … --seasons 20 --budget 60 --seeds 0,1,2,3,4 --workers 14` at
`28d1660f`: **130.3 s wall**, combined 0.9694 → 0.9287 at the search seed, long error 1.2668 → 1.1907, all 29
tunables searched. **No finalist beats the incumbent on every seed**: the search-seed winner's mean long error is
1.2682 against the incumbent's 1.2661 (mean combined gain −0.0085, improving on 2 of 5 seeds), the three runners-up
0.0028–0.0060 mean gain each (3–4 of 5 seeds), and none of the 7 exit constants was accepted. **Verdict: keep
the incumbent constants.** That is the reason the freeze changes nothing: the only fits available on this data
are seed-fragile, and a frozen constant is worth more than a searched one that does not survive revalidation.

## The `genscale-1` version (recorded and frozen 2026-12-13)

Audit-cp's M-4772 F3 found the offseason generation constants outside the ledger, so the P6-05 freeze did not
protect the values the A4.offseason tuning actually ships. Recorded 2026-12-13 (`builder-221`, receipt
`A4_OFFSEASON_GENERATION.md`, run label `M-4773`) at the values **main ships today**, tuning databases only:

| Constant | Value | Engine |
|---|---:|---|
| `OFFSEASON_TUNE_RANGE[0]` | 95 | `engines/gm_trade_engine.py` |
| `OFFSEASON_TUNE_RANGE[1]` | 110 | `engines/gm_trade_engine.py` |
| `OFFSEASON_TUNE_MAX_NEW` | 12 | `engines/gm_trade_engine.py` |
| `OFFSEASON_TUNE_MAX_OPEN` | 24 | `engines/gm_trade_engine.py` |
| `OFFSEASON_PASSES` | 6 | `engines/gm_trade_engine.py` |
| `OFFSEASON_TUNE_THETA_SCALE` | 0.0 | `engines/gm_trade_engine.py` |
| `draft_room.MAX_DRAFT_DAY_PROPOSALS` | 3 | `engines/draft_room.py` |
| `draft_room.TUNE_MAX_DRAFT_DAY_PROPOSALS` | 16 | `engines/draft_room.py` |

Still outside the ledger and named as candidates, not changed and not declared here: `trade_value.PRIOR_PICK_OVR`
/ `PRIOR_PICK_HIT_SHARE` and the construction pool constants (`CONSTRUCT_SALARY_POOL` 10, `CONSTRUCT_VALUE_POOL`
6, `CONSTRUCT_COMBOS` 3, `PER_CORE_KEEP` 4) — `A4_OFFSEASON_GENERATION.md` §7. They need their own record and,
if JR freezes them, their own declaration.

The **live** counterparts are separate constants and are not part of `genscale-1`: `OFFSEASON_LIVE_RANGE` (15, 20),
`OFFSEASON_LIVE_MAX_NEW` (= `MAX_NEW_PER_WEEK` 6) and `OFFSEASON_LIVE_MAX_OPEN` (= `MAX_OPEN` 9), read for every
database that is not `madden_tune_*`. The 6 and the 9 are already frozen under `m-3766`; the live 15–20 target
is the parent's behaviour and is not recorded. `draft_room.MAX_DRAFT_DAY_PROPOSALS` (3) is recorded too, so both
sides of the draft-day gate are in the ledger.

## The post-freeze version `fatrot-1` (recorded and frozen 2026-12-14)

JR's acceptance of the supersim fatigue axis **P7** (HBSubstitutionFatigueThreshold `0.4`, MultiplierRb `2.3`) is
recorded in M-4911 on 2026-12-14 (`orchestrator-19`, from JR's chat word; receipt
[`FATIGUE_ROTATION_PROBE.md`](FATIGUE_ROTATION_PROBE.md)) after the six-point rotation probe (3 repeats/point,
P4-06 loop, 32 team-seasons/point). The probe's own report records the reporter's strict guard-3 verdict on P7
(`redistribution_only`, from the 5.0-carry team-total spread; the report names the mismatch with M-4911's summary).
**JR reconfirmed P7 on 2026-12-14 knowing guard 3 failed on a +5.0 against 5.0 tie and RB2 inside the spread** (M-4913/M-4919 resolved 2026-12-14); the acceptance is JR's judgement on the measured rotation. This is a new post-freeze version, not an edit: `p4-final` and the 14 P6-05 versions stay
byte-identical (`data/tuning/frozen.json` sha256
`a08fda1a0b6d485d81a04c4989e1c41ad1cec4b715bdfdbb48dce30a91ccecf0`, 2,530 constants, 15 declarations).

**`diff p4-final fatrot-1` — the two changed rows:**

| Constant | `p4-final` | `fatrot-1` | Unit / scope / season | Report | Run label | Set by |
|---|---:|---:|---|---|---|---|
| `supersim_fatigue.HBSubstitutionFatigueThreshold` | 0.5 | **0.4** | null / `supersim` / 2026 | `docs/reference/FATIGUE_ROTATION_PROBE.md` | `fatigue-rotation-1` | `builder-231` |
| `supersim_fatigue.MultiplierRb` | 2.1 | **2.3** | null / `supersim` / 2026 | `docs/reference/FATIGUE_ROTATION_PROBE.md` | `fatigue-rotation-1` | `builder-231` |

The two versions share only these two constant names: `tools.tuning_ledger diff p4-final fatrot-1` reports those
two as `changed` and the other 2,182 `p4-final` rows as `removed`, because `fatrot-1` is a two-row overlay
version (the same shape as `p4-05` or `m-3766`). The `fatrot-1` freeze is `frozen_by: JR`, report
`docs/reference/FATIGUE_ROTATION_PROBE.md`, run label `fatigue-rotation-1`, note citing M-4911.

The accepted values ship as the 13-op overlay **`Mu_FatigueRotation1.fbmod`** (the 11 other Sabos fatigue diffs
carried as base ops plus the two accepted fields; fbmod sha256
`3dd1ac75107151d95cfad54b6c9500c262a4414cd2d910b5a9c005f5b7386aeb`, built and project-read-back 13/13), installed
into **`Mu Tune`** and verified there; `Mu Base` was not touched (JR's own step after a short A4/A7 window). The
ledger scratch database (`mu_scratch_fatrot231`) was dropped after export. Rollback: declare `fatrot-2` with the
incumbent 0.5/2.1 values and untick the overlay, per the report's rollback section.

## How the declaration is kept

- **`populate` restores the declarations.** A rebuild from `data/tuning/frozen.json` writes the constants and
  then re-instates the file's own `freezes` rows verbatim (`frozen_by` included), so `populate` → `export` is
  byte-identical to the committed file and a rebuild cannot silently erase P6-05 (M-4772 F1/F2).
- **A frozen version is immutable, including through a rebuild.** A snapshot may re-state a frozen version's
  constants only when the stored row already says the same value; a changed value under a frozen version is
  refused (`FrozenVersion`, exit 1), and `add --replace` on a frozen version is refused the moment `populate`
  restores the declaration.
- **A change after the freeze needs a new version** with its own receipt (`add --constant … --version <new>
  --report <path> --run <label>`), a `diff <previous> <new>` in this document or `TUNING_LEDGER.md`, and JR's
  word. Nothing in the 14 P6-05 versions or `fatrot-1` is ever edited in place.
- **The scratch ledger is reproducible** from the committed file: `populate` alone (no manual `freeze` calls
  anymore) on a `mu_scratch_*` database reproduces the 15 declarations (including `fatrot-1`), and `export --dsn`
  returns this file.
- **A rebuild is not a freeze** (M-4787 F2): `populate` refuses a snapshot whose declarations name a different
  declarer (with or without `--replace`), so it cannot rewrite who froze a version; only `freeze --replace` is an
  explicit re-declaration.
