# Project Mu: Retire-Active Plan

**Status:** built and on main (2026-12-07). (Approved by JR 2026-12-07.)

**As built:**
- **U1 (`retire.mjs`):** `pipeline/save_reader/retire.mjs` imports shared helpers from `release.mjs`, `sign.mjs`, and `trade.mjs` to avoid duplication; sets `PrevTeamIndex` for rostered players (`Signed`, `PracticeSquad`, `Expiring`) and leaves `PrevTeamIndex` intact for `FreeAgent` (`TeamIndex === 32`); refuses `Draft`, already-`Retired`, duplicates, franchise-tagged, depth-locked, and conflicting `players`/move edits.
- **U2 (`retirement_policy.py`, `retirement_replay.py`):** shares `_evaluate_decision` between `evaluate_annual` and `evaluate_active_retirement`; adds `calibrated_active_policy` (`p3-05-retire-active-v1`) alongside `calibrated_policy` so `RetirementPolicy` fields and existing callers remain backwards-compatible; extends `tools/retirement_replay.py` with `--include-active`, `score_combined_pool`, and `replay_combined_offline`.
- **U3 (`league_office.py`, `league_office_personality.py`, `personality/features.py`):** adds `'active_policy'` to `DEFAULT_CONFIGS['retirement']` and `_validate_feature_config` (optional for backwards compatibility with `'policy'`-only configs); wires `LiveFeatures.active_retirement` (delegating if `self.retirement` is monkeypatched in tests) and `PersonalityDeps.active_retirement_decision`; adds `Plan.retire_player`, `MOVE_FIELDS['retire']`, `prepare_progression(..., retired=...)`, `verify_read_back` check for `"retire"`, `madden_retired=False` persistence in `record_written`, and `decided[str(g)]` recording in `step_retirements`.
**Builds on:** `PROJECT_SPEC.md` §1.1, §2.17, §7.11; [`PERSONALITY_RETIREMENT_PLAN.md`](../done/PERSONALITY_RETIREMENT_PLAN.md); [`RETIREMENT_AUTHORITY.md`](../reference/RETIREMENT_AUTHORITY.md); [`RETIREMENT_WINDOW_PLAN.md`](../done/RETIREMENT_WINDOW_PLAN.md).

**Goal:** Let Project Mu retire native-active NFL players (`FreeAgent`, `Signed`, `PracticeSquad`) at the `RETIREMENT` offseason stage through a verified `save_writer.mjs` path, and calibrate the combined retirement pool toward `P3-03` real-NFL retirement ages and career lengths.

**Delivers:**
- `save_writer.mjs` `"retire": [pgid, ...]` block (`pipeline/save_reader/retire.mjs`) with read-back verification
- `engines/retirement_policy.py` active-player retirement evaluation + `P3-03`-calibrated curves
- `tools/retirement_replay.py` combined-pool scoring (`Madden retired - kept + Mu retire-active`) against `P3-03` quantiles
- `pipeline/league_office.py` (`step_retirements`) + `pipeline/league_office_personality.py` (`LiveFeatures.retirement`) wiring in `shadow` and `active`

**JR's answers (2026-12-07):**
- **D1:** `RETIRE_ACTIVE` runs at the **`RETIREMENT` offseason stage** inside `step_retirements` (same pass as un-retiring Madden retirees, before `RE-SIGN` / `FREE_AGENCY` / `DRAFT`).
- **D2:** Covers **`FreeAgent` and `Signed`/`PracticeSquad` players** (excluding `Draft` prospects and players below `min_review_age`), gated by a **disposable-save PC spike first** verifying `ContractStatus = Retired` cap/dead-money/Advance-Week survival.
- **D3:** Replaces the keep-only distortion cap with a **combined-pool target** (Madden native retirements − kept + Mu `retire-active`) calibrated toward `P3-03` drafted retirement-age quantiles (`data/tuning/decision_targets.json`, fixture `tests/fixtures/retirement_decision_targets.json`), extending `tools/retirement_replay.py`.

---

## 0. Survey (code facts that set the scope)

| # | Fact (file:line) | Consequence |
|---|---|---|
| S1 | `pipeline/league_office_personality.py:801-802` returns `True` immediately whenever `player.get("status") != "Retired"`. | Native-active players are never passed to `LiveFeatures.retirement` or `retirement_policy`. |
| S2 | `pipeline/league_office.py:2246-2293` (`step_retirements`) iterates only `p.get("status") == "Retired"`, deciding `keep_retired` or `deps.retirement_decision` and planning only `KEEP_ACTION` restores. | `step_retirements` has no active-player loop and no `"retire"` edit emission. |
| S3 | `pipeline/save_reader/save_writer.mjs:1-67` supports `players`, `records`, `staff`, `release`, `sign`, `trade`, `lists`, `depthCharts`, `userTeam`; `RETIREMENT_AUTHORITY.md` A7 confirms no writer sets `ContractStatus = Retired` for an active player. | A new `"retire"` move block (`retire.mjs`) is required, mutually exclusive with `release`/`sign`/`trade`/`lists`. |
| S4 | `pipeline/save_reader/release.mjs:21-41` shows how rostered players tie to `Team.Roster`/`PracticeSquad`, `Team.DepthChart`, `TEAM_LISTS`, `ROSTER_COUNTS`, and `League.FreeAgents`. | Retiring a `Signed`/`PracticeSquad` player must perform the same team-list/depth-chart/count cleanup as `release`, then set `ContractStatus = "Retired"`, `TeamIndex = 32`, `Contract = NO_REF`, and remove from `League.FreeAgents`. |
| S5 | `engines/retirement_policy.py:304-327` (`calibrated_policy`) was calibrated under the keep-only cap (keeping ~1/50 of Madden's already-old retirees, e.g. QB mean `37.8` vs `P3-03` `29.1`). | Keep-only cannot shorten careers; `RETIRE_ACTIVE` needs age/OVR/position curves targeting `P3-03` on the combined pool. |
| S6 | `tools/retirement_replay.py:1-54` only replays `feature='retirement'` receipts for Madden retirees under `--max-keep-share` / `--max-mean-shift`. | Must be extended to evaluate active-roster players too and score the combined pool against `P3-03`. |

---

## 1. Scope

**In:**
- Disposable-save PC spike proving `ContractStatus = Retired` on 1 `FreeAgent` and 1 `Signed` player survives load, `TEAM_SALARY`, and `Advance Week` into `RE-SIGN` / `FREE_AGENCY`.
- `save_writer.mjs` `"retire": [pgid, ...]` block (`pipeline/save_reader/retire.mjs`) with conflict checks, schema validation, and read-back verification.
- `engines/retirement_policy.py` active-player evaluation + `P3-03`-calibrated curves for the combined pool.
- `tools/retirement_replay.py` combined-pool replay and `P3-03` age-distribution check.
- `pipeline/league_office.py` (`step_retirements`) and `pipeline/league_office_personality.py` (`LiveFeatures.retirement`) wiring in `shadow` (counterfactual receipt) and `active` (writes `"retire"` edits).

**Out (non-goals):**
- Retiring `Draft`-status prospects or players below `min_review_age` (excluded per D2).
- Mid-season or post-`RETIREMENT`-stage active retirements (D1: `RETIREMENT` stage only).
- `RELEASE` as a stand-in for retirement (`RETIREMENT_AUTHORITY.md` §2 forbids this).
- Rewriting the `RETIREMENT_WINDOW_PLAN` restore authority (`KEEP_NATIVE_RETIREE` remains separate).

---

## 2. Design

### 2.1 `save_writer.mjs` `"retire"` block (`pipeline/save_reader/retire.mjs`)
- **Input:** `"retire": [pgid, ...]` (list of integer `PresentationId` values).
- **Pre-checks (`planRetire`):**
  - Reject any `pgid` also present in `release`, `sign`, `trade`, or `lists`, or with conflicting `players` field edits (`TeamIndex`, `ContractStatus`, `Contract`).
  - Reject `Draft` or already-`Retired` players (idempotent or explicit error: refuse `Draft`, skip/error on already-`Retired`).
- **Mutations (`applyRetire`):**
  - If `Signed`, `PracticeSquad`, or `Expiring`: remove from `TEAM_LISTS` (`Roster`, `PracticeSquad`, etc.), `Team.DepthChart` slots, and decrement `ActiveRosterSize` / `SalCapRosterSize` / `SalCapNextYearRosterSize` (same cleanup as `release.mjs`).
  - Remove from `League.FreeAgents` if present (free agents and practice-squad players are listed there).
  - Set `ContractStatus = "Retired"`, `TeamIndex = 32`, `Contract = NO_REF`, `PLYR_ISCAPTAIN = false`, `IsInjuredReserve = false`, `TradeStatus = "None"`, `WeeksWithTeam = 0` (plus any field required by the PC spike).
- **Verification (`verifyRetire`):** re-open written save and verify `ContractStatus === "Retired"`, `TeamIndex === 32`, `Contract === NO_REF`, and absence from `League.FreeAgents` and team `Roster`/`PracticeSquad`/`DepthChart`.

### 2.2 Policy & combined-pool calibration (`engines/retirement_policy.py`, `tools/retirement_replay.py`)
- Add `evaluate_active_retirement(ctx, policy, *, features_enabled=False, production=False)` (or extend `evaluate_annual` with `native_status: 'Retired' | 'Active'`) using deterministic `annual_draw(universe_id, person_key, earned_season, seed_version)`.
- Separate or parameterize `retire_active` curves by position group (`QB`, `RB`, `WR`, `TE`, `OL`, `DL`, `LB`, `DB`, `K`, `P`) with `min_review_age` floor (e.g. `24`) and OVR/opportunity sensitivity so aging backups/marginal veterans retire at NFL-like rates while elite starters stay active longer.
- Extend `tools/retirement_replay.py` with `--include-active` (or default combined mode when active snapshots/rosters exist in the DB) to compute `(native_retired - kept + active_retired)` per position group and compare `mean` / `median` / `p25` / `p75` against `P3-03` `retirement_age.drafted` in `decision_targets.json` (`tests/fixtures/retirement_decision_targets.json`).

### 2.3 League office wiring (`pipeline/league_office.py`, `pipeline/league_office_personality.py`)
- In `step_retirements`: after evaluating `status == "Retired"`, iterate active eligible players (`Signed`, `PracticeSquad`, `FreeAgent`, `Expiring`; skip `Draft` and `< min_review_age`) via `deps.active_retirement_decision(cur, p, plan.season, seed)` (off/plain `Deps` returns `(False, "native active; retire-active off")`).
- In `shadow`: record counterfactual `feature='retirement'` receipt (`what='active:<pgid>'`) without adding to `"retire"` edits.
- In `active`: append `pgid` to `plan.edits["retire"]` (and `plan.db["retirements"]` / `plan.counts["retired_by_mu"]`), and update `plan.view[g] = ("Retired", None)`.
- Update `personality/features.py` (`DEFAULT_CONFIGS['retirement']`, `_validate_feature_config`) if new curve/weight keys are added, keeping switchboard version tying (`Q4`).

---

## 3. Risks and unknowns

| # | Risk or unknown | How we find out | If it goes wrong |
|---|---|---|---|
| R1 | Setting `ContractStatus = "Retired"` on a `Signed` player may leave stale cap hit or trigger a crash on `Advance Week` in Madden. | Run the PC spike on a disposable `CAREER-TUNE-*` save before Wave 1/2 wiring. | Restrict `RETIRE_ACTIVE` to `FreeAgent`/`Expiring` or add dead-cap/contract-row handling per spike findings. |
| R2 | `Player` table may require another field (e.g. `PrevTeamIndex`, `RetiredSeason`, or `Mindset`) for Madden's Retired screen / Hall of Fame / purge. | Compare a native-retired `Player` row vs our edited row in the PC spike. | Add the missing field to `retire.mjs` and document in `RETIREMENT_AUTHORITY.md`. |
| R3 | Over-retiring active players could deplete team rosters below minimum positional counts before `RE-SIGN` / `DRAFT`. | Check post-`RETIRE_ACTIVE` team roster counts and `season_loop` survival on a scratch season. | Enforce per-team/position safety floor or tighten `retire_active` curves. |

**Spike first:** **PASSED 2026-12-07** (`CAREER-TUNE-RETSPIKE`, cloned from `CAREER-MU2026-W1`, `data/pilot_runs/2026-12-07_020716_advance`): retired `FreeAgent` `2402` (Ameer Abdullah) and `Signed` `10823` (Davante Adams, LAR; released from `Team.Roster`/`DepthChart`/`ROSTER_COUNTS` then set `ContractStatus="Retired"`, `TeamIndex=32`, `Contract=NO_REF`, `PrevTeamIndex=23`, `PLYR_ISCAPTAIN=false`, `IsInjuredReserve=false`, `TradeStatus="None"`, `WeeksWithTeam=0`). Madden loaded the save, advanced cleanly `2026 W1 -> W2` (`status: ok`, `quit: true`), and read-back confirmed `{2402: ('Retired', 32, None), 10823: ('Retired', 32, None)}`. (Note: `CAREER-TUNE-RETSPIKE*` deleted afterwards.)

---

## 4. Tests (synthetic, no live DB)

- `pipeline/save_reader/test/retire.test.mjs` → `"retire"` clears team lists/depth charts/counts and `League.FreeAgents`, sets `ContractStatus="Retired"`, `TeamIndex=32`, `Contract=NO_REF`, verifies read-back, refuses `Draft` and move-overlap conflicts.
- `tests/test_retirement_policy.py` → `evaluate_active_retirement` respects `min_review_age`, deterministic draw, OVR/age sensitivity, and combined-pool `tools.retirement_replay` scores against `tests/fixtures/retirement_decision_targets.json`.
- `tests/test_retirement_edits.py` & `tests/test_league_office_personality.py` → `step_retirements` in `off` (no active retirements), `shadow` (receipts recorded, no `"retire"` edits), and `active` (`"retire"` edits emitted, `Draft` excluded).

Run with `node --test pipeline/save_reader/test/retire.test.mjs` and `pytest -m "not integration" tests/test_retirement_policy.py tests/test_retirement_edits.py tests/test_league_office_personality.py`.

---

## 5. Work breakdown

Shared files (orchestrator only, never owned by a unit): `PROJECT_SPEC.md`, this plan, `CLAUDE.md`.

### U1: `save_writer` `"retire"` block (`retire.mjs`)
- **Owns:** `pipeline/save_reader/retire.mjs` (new), `pipeline/save_reader/save_writer.mjs`, `pipeline/save_reader/test/retire.test.mjs` (new)
- **Reads:** `pipeline/save_reader/release.mjs`, `pipeline/save_reader/lib.mjs`, `docs/reference/RETIREMENT_AUTHORITY.md`
- **Depends on:** none (gated on PC spike results)
- **Done when:** `save_writer.mjs` accepts `"retire": [pgid, ...]`, verifies read-back, and passes unit tests.
- **Verify:** `node --test pipeline/save_reader/test/*.test.mjs` (0 fail).

### U2: Active-retirement policy & `retirement_replay` combined scoring
- **Owns:** `engines/retirement_policy.py`, `tools/retirement_replay.py`, `tests/test_retirement_policy.py`
- **Reads:** `tests/fixtures/retirement_decision_targets.json`, `docs/done/PERSONALITY_RETIREMENT_PLAN.md`
- **Depends on:** none
- **Done when:** active-retirement evaluation and combined-pool `P3-03` replay scoring pass unit tests.
- **Verify:** `.venv/bin/python3 -m pytest -m "not integration" tests/test_retirement_policy.py` (all pass).

### U3: `step_retirements` & `LiveFeatures` `RETIRE_ACTIVE` wiring
- **Owns:** `pipeline/league_office.py`, `pipeline/league_office_personality.py`, `personality/features.py`, `tests/test_retirement_edits.py`, `tests/test_league_office_personality.py`, `tests/test_personality_features.py`
- **Reads:** `pipeline/save_reader/retire.mjs`, `engines/retirement_policy.py`
- **Depends on:** U1, U2
- **Done when:** `step_retirements` emits shadow receipts and active `"retire"` edits cleanly with unit + scratch-PG tests passing.
- **Verify:** `.venv/bin/python3 -m pytest -m "not integration" tests/test_retirement_edits.py tests/test_league_office_personality.py tests/test_personality_features.py` (all pass).

---

## 6. Waves

| Wave | Units | Needs merged first | Why together |
|---|---|---|---|
| 1 | U1, U2 | — | Disjoint JS writer vs Python policy/replay; no shared files |
| 2 | U3 | U1, U2 | Wires U1's `"retire"` edit block and U2's active-retirement policy into league office |

**File ownership check:**

| File | Unit |
|---|---|
| `engines/retirement_policy.py` | U2 |
| `personality/features.py` | U3 |
| `pipeline/league_office.py` | U3 |
| `pipeline/league_office_personality.py` | U3 |
| `pipeline/save_reader/retire.mjs` | U1 |
| `pipeline/save_reader/save_writer.mjs` | U1 |
| `pipeline/save_reader/test/retire.test.mjs` | U1 |
| `tests/test_league_office_personality.py` | U3 |
| `tests/test_personality_features.py` | U3 |
| `tests/test_retirement_edits.py` | U3 |
| `tests/test_retirement_policy.py` | U2 |
| `tools/retirement_replay.py` | U2 |

---

## 7. Spec changes when built

- §1.1 Repository Layout: add `pipeline/save_reader/retire.mjs`; update `save_writer.mjs` (`"retire"` block), `engines/retirement_policy.py`, `tools/retirement_replay.py`, `pipeline/league_office.py` (`step_retirements`), and `pipeline/league_office_personality.py` (`RETIRE_ACTIVE`).
- §2.17 / §7.11: document `RETIRE_ACTIVE` at the `RETIREMENT` stage and combined-pool `P3-05` calibration against `P3-03`.

---

## 8. Decisions for JR

None open (`D1`–`D3` answered 2026-12-07). Only the **PC spike** (`R1`/`R2`) runs before Wave 1's `retire.mjs` build.

---

## 9. Build log

| Unit | Wave | Branch | Worktree | Result | Merge |
|---|---|---|---|---|---|
| U1 | 1 | `subagent-U1-save-writer-retire-self-c9f7b17d` | `/home/jrereyi/.gemini/antigravity-cli/worktrees/1699aa39-c5a3-42da-8ce3-f1246ea22482/subagent-U1-save-writer-retire-self-c9f7b17d` | merged | `7b9334f3` |
| U2 | 1 | `subagent-U2-retirement-policy-replay-self-9b8fa4ec` | `/home/jrereyi/.gemini/antigravity-cli/worktrees/1699aa39-c5a3-42da-8ce3-f1246ea22482/subagent-U2-retirement-policy-replay-self-9b8fa4ec` | merged | `7183aa2b` |
| U3 | 2 | `subagent-U3-league-office-RETIRE-ACTIVE-wiring-self-5d1b45e5` | `/home/jrereyi/.gemini/antigravity-cli/worktrees/1699aa39-c5a3-42da-8ce3-f1246ea22482/subagent-U3-league-office-RETIRE-ACTIVE-wiring-self-5d1b45e5` | merged | `a051b01e` |
