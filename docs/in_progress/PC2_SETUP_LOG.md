# PC-2 setup log

Live checklist for bringing the **second physical machine (PC-2)** up as a copy of PC-1's Windows
side. The steps are `docs/reference/PC2_RUNBOOK.md` §1–§8, in order; a step is `DONE` only when
the evidence beside it was read, not reported. PC-2 is **not** Aster's Seat 2 (tabled, M-1781).

- **Session:** `pc2-orchestrator` (`deepseek-v4.1-flash`, OpenCode Go), running on **PC-1**.
  It cannot see PC-2: every PC-2 check below is JR running the command on PC-2 and pasting the
  output back.
- **Started:** 2026-11-19 06:1x EST. Last updated: 2026-11-19 06:2x EST.

## Decisions (JR's)

| # | decision | state | notes |
|---|---|---|---|
| D1 | **EA account and game copy** | **OPEN** | PC-2 needs its own EA account for a simultaneous session (one active session per account), and a second copy of the game for *simultaneous* play. One account ⇒ sequential use only. Ask JR which he has. |
| D2 | **Runbook §7 step 3, the way off `GAME_PREGAME_READY`** (board row 7) | **OPEN** | The card has no catalogued exit since its Back was removed (M-1801), so `quit` stops "no route". Recommended: end the acceptance with a **graceful close** (`kill Madden27.exe`, no save) and run `advance` from the franchise list. Alternative: READY → kickoff → pause → `QUIT GAME` (heavier run, proves a real quit route). JR's call; recorded here and in the runbook when made. |

## Steps

| § | step | status | evidence | next action |
|---|---|---|---|---|
| 1 | Same install, pinned versions | **NOT STARTED** (PC-1 side verified) | PC-1 reads: `MuPilot/venv/Scripts` present, `MMCModManager.exe` v1.1.0.7 present, config `/mnt/c/Users/jrere/AppData/Local/MMC/manager_config.json`. PC-2: nothing yet. | On PC-2, run the three §1 checks and paste the output. |
| 2 | Packs verified by manifest hash | **NOT STARTED** (PC-1 reference recorded) | PC-1 `pack_fingerprint`: `Mu Base` `af12497eb5cf9a9d51931a4a5cdfbc92fb111f648c4c54080daed25b25419167` (68 entries, 40 enabled); `Mu Test` `88fef6b2280ffdca13c5d6e252d3324df36c0a4326d1bfbf523dc20c03c33f6d`; `Mu Tune` `4d953463…` (48 enabled — still carries the 8 broken mods, M-2072); `Mu Bench` `9f18b624…` (5 broken). | Copy `Mods` with `robocopy /COPY:DAT /E`, set `MMC_CONFIG` on PC-2 (two profiles ⇒ auto-find fails), then print both fingerprints on PC-2 and compare. |
| 3 | PC-2's own Windows user + own EA account | **NOT STARTED** | — | Needs D1 first. Local user (e.g. `MuPC2`) + the two `icacls` grants; EA Desktop **online**, **signed in**, offline mode **off** before any run. |
| 4 | Own saves folder, `CAREER-TUNE-P2-*` names | **NOT STARTED** | — | Set `MU_PILOT_LOCAL=1`, `MU_PILOT_MACHINE=pc2`, quoted `MADDEN_SAVES_DIR`; clone names `CAREER-TUNE-P2-<name>`, letters/digits only, ≤ 22 chars. |
| 5 | One database writer | **NOT STARTED** | — | Both boxes point `DATABASE_URL` at `madden-db`; only one box runs `pipeline/watch_save` at a time. PC-2 must read `no writer running` before its first run. |
| 6 | Claim, pull, run, release | **NOT STARTED** | — | Rehearse on PC-2: `git pull --ff-only`, `CLAIM · Madden PC (PC-2)`, run, `RELEASE`. |
| 7 | Acceptance run | **NOT STARTED** | — | Blocked on D2 (step 3 of the acceptance). |
| 8 | What PC-2 does with no Madden licence | **NOT STARTED** | — | Offline suite, save-reader `npm test`, Blender renders, newsroom `--dry-run`, scratch Postgres. |

## Notes carried into PC-2

- Madden is on **build 3487906** (`v-1.0.141.28472`, the 2026-11-18 update). The pack on PC-1 was
  repaired for it: `Mu Base` and `Mu Test` both enable the same 40 mods, `Mu_FranchiseOnly` replaced
  by `Mu_FranchiseOnly_b3487906`, `Mu_Buf12` added **off** (M-2068/M-2072). A pack copied from
  PC-1 therefore carries the delta; a mod re-downloaded on PC-2 does not (§2's "never re-download").
- `Mu Tune`, `Mu Bench` and `Mu Base NoStadium` still carry broken mods (M-2072) — not a PC-2
  setup issue, but do not use them for the acceptance.
- Modded launches on 3487906 pass about **5 of 6** times (M-2074): relaunch once before
  investigating a crash.
- Franchise Mod 1.3/2.1 are refused on 3487906 and `MUBASE` recreation is blocked on Sabos' fix
  (M-2075): nothing in §1–§8 needs the Franchise Mod.
- `franchise_verified: true` is the expected fresh `quit` reading (§7, corrected in `155ecbb7`);
  `boot-game` has no such field — its receipt is `screen_checks`' `franchise` entry.
