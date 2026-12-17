# P8-14 — Full-Year, Offseason and Rollover Check on `Mu Base` (build 3495249)

**Status: PASS (2026-12-17, session `p8-14-full-year-check-2`, `deepseek-v4.1-flash`, HANDOFF M-5441).**
A full 2026 season (regular season + playoffs), all eight 2026→2027 offseason stops, the 2027 preseason and
the 2027 regular-season week-1 stop ran under `Mu Base` on build **3495249** with **no crash, no mod-load
error, no relaunch and a clean save read-back**. The pack fingerprint and applied tree were verified before
the run. No production save, `manager_config.json` or pack was edited; only the disposable clone
`CAREER-TUNE-FULL26` and its `-AUTOSAVE` were written.

## 1. Build and pack verification (read-only, before launch)

- **Build:** `C:\Program Files\EA Games\Madden NFL 27\Madden27.exe`, `247,687,056` B, mtime `2026-12-17 07:33`
  — the recovered **3495249** build recorded in `MOD_BUILDING.md` §8 / `PRE_CANONICAL_WORK.md` §1a.
- **Manager config:** `C:\Users\jrere\AppData\Local\MMC\manager_config.json` (`MMC_CONFIG`), `SelectedPack: Mu Base`.
- **Pack fingerprint** (`pipeline.mod_packs.pack_fingerprint("Mu Base")`):
  `e1978953823b84c54905e33da5a716e4e2d16f6d90047b366c7922de09fb184a` — **70 entries, 19 enabled**,
  `files_complete: true`.
- **Applied tree** (`ModData\Mu Base\Data\mods.json`, read back with `tools.madden_pilot.jobs.applied_receipt`):
  **19/19** enabled mods, in pack order, every entry versioned, no missing/unordered/extra mod
  (`verified: true`, written `2026-12-17 08:07`):
  `Madden120FPSMenus` 1.0.1, `No VRAM Warning` 1.51, `M27 yellow first down marker` 1.0 (8-13 Patch),
  `lighting overhual`, `Noblurry` 1.0, `No Film Grain+` 1.0, `Immersive Audio Overhaul` 1.0.3,
  `RealisticStadiumSounds` 0.4, `RealisticEntranceMusic` 2.0, `NormalizedHoldingAudio` 1.0,
  `ShiftedKickMeter` 1.0, `DOF Enabler` 1.0.1, `BetterGrass_Medium` 1.5 (Medium Detail),
  `Jets HOF Ad Attachment` 1.1, `Special Teams Formations` 1.0, `NO Bootflow Video` 1.6,
  `Mu_FranchiseOnlyB3495249` 1.0-b3495249, `Mu_MuSupersimP4Final` p4-final, `Mu_FatigueRotation1` fatrot-1.
- **MMC crash log:** `crashlog.txt` untouched at `2026-12-14 05:02:55` (1,450 B) before the run and after it.

## 2. Clone

- `CAREER-TUNE-FULL26` (created by the previous session from `CAREER-MU2026`, pruned 1 table / 596,736 B freed),
  `5,662,392` B, sha256 **`5f2a3225428e9d82f3c621b3682c3ab23cd178b62ae3fe7aee85657c36590c99`**, save header
  `2026 WEEK 1` (`pilot_runs/p8_14_clone`). Verified untouched before this run; no `-AUTOSAVE` existed yet.

## 3. Launch

- Run `data/pilot_runs/p8_14_2_launch/` — `status: ok`, started `2026-12-17T08:40:45`, **1.41 min**.
- Route `task:Mu Madden Launch Mu Base` (`MU_LAUNCH_TASK`, `launch_route: mmc`).
- `applied_verified: true` (`basis: "mmc-reused"`, `fresh: false`, 19/19 mods matching the config),
  `data_path_verified: true` (`datapath.old` → `ModData\Mu Base`), landing screen **`FRANCHISE_LANDING`**
  (`landing_screen: "modded"`), process `Madden27.exe` PID **3000**, `process_verified: true`.
- EA splash dismissed by the pilot; no mod-load error, `crashlog.txt` untouched.

## 4. Regular season (2026)

- Run `data/pilot_runs/p8_14_2_sim/` — `sim-season --save CAREER-TUNE-FULL26 --to regular-season-end --auto`,
  started `2026-12-17T08:42:24`, **7.96 min**, `status: ok`.
- **18 weeks** simmed, save header `2026 WEEK 1` → `2026 WEEK 19` (**Wild Card**), savepoint + quit to the
  franchise list; autosave copied to the named save (`written: {"save": true, "autosave": true}`).
- Save sha256 `5f2a3225…` → `9cc65ed7b9e97dad7b38ec1b51d40f7b6ea1466363a8e139ffc6c54489227a58`.
- No stop, no crash, no relaunch; Madden remained PID 3000.

## 5. Postseason, offseason and 2027 rollover (one stop per `advance`)

Each stop was its own `tools.madden_pilot advance --save CAREER-TUNE-FULL26 --auto` run
(`stop_source: "save_first"` on every successful stop; `--year 2026` on adv_01). All successful stops wrote
the named save (`written: {"save": true}`), read the autosave's own header as the after-stop and copied it
over the named save (T-22 save-first rule).

| # | Run dir | From | To | Post-sim screen | min | Save sha256 after |
|---:|---|---|---|---|---:|---|
| 01 | `p8_14_2_adv_01` | 2026 WEEK 19 (Wild Card) | 2026 WEEK 20 (Divisional) | HUB_WEEKLY | 1.69 | `bef4b2bf1300…` |
| 02 | `p8_14_2_adv_02` | 2026 WEEK 20 | 2026 WEEK 21 (Championship) | HUB_WEEKLY | 1.24 | `bc68b2e2847e…` |
| 03 | `p8_14_2_adv_03` | 2026 WEEK 21 | 2026 PRO BOWL | HUB_WEEKLY | 1.29 | `aa2107d4122c…` |
| 04 | `p8_14_2_adv_04` | 2026 PRO BOWL | 2026 WEEK 23 (Super Bowl) | HUB_WEEKLY | 1.24 | `d9f58dc9f6b2…` |
| 05 | `p8_14_2_adv_05` | 2026 WEEK 23 | 2026 OFFSEASON STAFF (stage 0) | HUB_WEEKLY | 1.27 | `5e7a3ab53aa8…` |
| 06 | `p8_14_2_adv_06` | OFFSEASON STAFF (0) | OFFSEASON RE-SIGN (1) | HUB_WEEKLY | 1.30 | `39f1687b475c…` |
| 07 | `p8_14_2_adv_07` | OFFSEASON RE-SIGN (1) | OFFSEASON FA_PREP (2) | HUB_WEEKLY | 1.19 | `6f62b3f7e07e…` |
| 08 | `p8_14_2_adv_08` | OFFSEASON FA_PREP (2) | OFFSEASON FREE_AGENCY (3) | LIVE_EVENT_FRENZY | 1.29 | `1daa47a2aef9…` |
| 09 | `p8_14_2_adv_09` | OFFSEASON FREE_AGENCY (3) | OFFSEASON COMBINE (5) | FREE_AGENCY_ENDED | 1.22 | `0c6f593943be…` |
| 10 | `p8_14_2_adv_10` | OFFSEASON COMBINE (5) | OFFSEASON PRO_DAY (7) | HUB_WEEKLY | 1.09 | `5c69ed846828…` |
| 11 | `p8_14_2_adv_11` | OFFSEASON PRO_DAY (7) | OFFSEASON DRAFT (11) | DRAFT_HUB | 1.05 | `f2f3aea12faf…` |
| 12 | `p8_14_2_adv_12` | OFFSEASON DRAFT (11) | OFFSEASON RECAP_UDFA (15) | LIVE_EVENT_FRENZY | 1.18 | `e9182c0d0c90…` |
| 13 | `p8_14_2_adv_13` | OFFSEASON RECAP_UDFA (15) | **2027 PRESEASON stage 0** | FREE_AGENCY_ENDED | 1.14 | `ef1cf36d5f2a…` |
| 14 | `p8_14_2_adv_14` | 2027 PRESEASON stage 0 | 2027 PRESEASON stage 1 | HUB_WEEKLY | 1.06 | `bb00b0adfc77…` |
| 15 | `p8_14_2_adv_15` | 2027 PRESEASON stage 1 | 2027 PRESEASON stage 2 | HUB_WEEKLY | 1.24 | `ccdf98b829ee…` |
| 16 | `p8_14_2_adv_16` | 2027 PRESEASON stage 2 | 2027 PRESEASON stage 3 | HUB_BYE | 1.11 | `18167fa1c345…` |
| 17 | `p8_14_2_adv_17` | 2027 PRESEASON stage 3 | **2027 WEEK 1** | HUB_WEEKLY_DRAFT_CARD | 1.67 | `8d70241c7325…` |
| 18 | `p8_14_2_adv_18` | 2027 WEEK 1 (attempt) | — **handback (Stuck), no press** | HUB_OTHER → covered | 0.86 | unchanged `8d70241c7325…` |
| 19 | `p8_14_2_adv_19` | 2027 WEEK 1 | **2027 WEEK 2** | HUB_WEEKLY | 1.43 | `b24d7054d98a…` |

- **Rollover reached and playable:** the save rolled from 2026 into **2027 PRESEASON stage 0** at adv_13,
  walked all four preseason stages, reached **2027 WEEK 1** at adv_17, and adv_19 advanced that week to
  **2027 WEEK 2**. Every stop's `from`/`to` came from the save's own header (`stop_source: "save_first"`).
- **Handback at adv_18 (external interference, not a game/mod failure):** while the advance was at
  `ADVANCE_MENU`, a foreign `explorer.exe` window titled `MuPortraits - File Explorer` covered 62% of
  Madden's client area. The pilot's occlusion guard stopped it as a `handback` (kind `Stuck`, exit 2) and
  pressed nothing more (`steps/0023_COVERED.png`); the save stayed at 2027 WEEK 1 and was not rewritten.
  After the window was gone, a fresh run (`adv_19`) completed the same 2027 WEEK 1 → WEEK 2 stop cleanly.
  This was the only non-ok run in the whole check.
- No crash, no mod-load error, no relaunch: Madden stayed on **PID 3000** from launch (`08:40:45`) through
  every stop and was closed gracefully at `09:15:45` after the run; `crashlog.txt` stayed untouched at
  `2026-12-14 05:02:55` throughout.

## 6. Final save read-back

- `CAREER-TUNE-FULL26` and `CAREER-TUNE-FULL26-AUTOSAVE` both `5,662,392` B, identical sha256
  **`b24d7054d98a7425ab3699aa90e201b68946f4ccee845d0f7a742a1fea0aa8c0`**, header
  `{'year': 2027, 'phase': 'WEEK', 'week': 2}`.
- Full `pipeline/save_reader/pc_save_reader.mjs` read-back (rc 0): `season` `calendar_year: 2027`,
  `franchise_year: 1`, `base_calendar_year: 2026`, `week_index: 1`, `week_type: RegularSeason`,
  `stage: NFLSeason`, `offseason_stage: 10`; **2,993 players, 320 games, 35 teams, 32 depth charts,
  389 draft prospects**; generic-schema warning only for one table header, no read error.
- Save remains in the saves folder at 2027 WEEK 2 for any follow-up check; production saves
  `CAREER-MU2026` / `CAREER-MUBASE` were not loaded or written.

## 7. Catalog / screen-anchor check on build 3495249

The run exercised the pilot catalog on the new build end to end with no new screen needed:
cold boot `BOOT_SPLASH` / `ACCOUNT_ERROR` / `FRANCHISE_LANDING` / `FRANCHISE_LIST` /
`PROGRESSION_WARNING`; season hubs `HUB_WEEKLY`, `HUB_GAMEDAY`, `QUIT_CONFIRM`; offseason and rollover
`HUB_OTHER`, `HUB_BYE`, `ADVANCE_MENU`, `DRAFT_HUB`, `HUB_WEEKLY_DRAFT_CARD`, `LIVE_EVENT_FRENZY`,
`FREE_AGENCY_ENDED`. Every advance landed on the expected next save stop; the only stop was the external
window cover at adv_18, which the occlusion guard reported correctly. (The `HUB_OTHER` screen at 2027 WEEK 1
was read by the pilot's own navigation as expected; its frame is `p8_14_2_adv_18/steps/0018_HUB_OTHER.png`.)

## 8. Scope and artifacts

- **Pass criterion met:** `Mu Base` on build 3495249 is crash-free across a full 2026 season, the complete
  2026→2027 offseason and rollover, the 2027 preseason and a 2027 regular-season week-1 stop, with no
  crash, no mod-load error, no relaunch and a clean save read-back.
- **Pack/mod list:** unchanged from the 2026-12-17 recovery audit (`MOD_BUILDING.md` §8 / `MOD_INSTALL.md` §4):
  all 22 unique enabled mods across the five packs checked against 3495249, only the long-known
  `NO Bootflow Video` `madden_bootflow_cameo06` gap (already absent on 3491796); Hair Fix remains broken
  and outside the packs. `Mu_MuSupersimP4Final.fbmod` (p4-final) and `Mu_FatigueRotation1.fbmod`
  (fatrot-1) are in the applied 19/19 tree verified above; P4-05/P4-07 fold-in is already recorded done.
- **Artifacts:** `data/pilot_runs/p8_14_2_launch/`, `p8_14_2_sim/`, `p8_14_2_adv_01/` … `p8_14_2_adv_19/`
  (steps, keys, `result.json`; `p8_14_2_adv_18/handback.json` and `steps/0023_COVERED.png` for the
  external-window handback). Prior-session artifacts remain in `p8_14_clone`, `p8_14_launch`, `p8_14_launch2`.
- No DB writes, no paid API calls, no `manager_config.json`/pack edits, no production-save writes.
