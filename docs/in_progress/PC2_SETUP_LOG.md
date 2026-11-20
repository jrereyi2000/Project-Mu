# PC-2 setup log

Live checklist for bringing the **second physical machine (PC-2)** up as a copy of PC-1's Windows
side. The steps are `docs/reference/PC2_RUNBOOK.md` §1–§8, in order; a step is `DONE` only when
the evidence beside it was read, not reported. PC-2 is **not** Aster's Seat 2 (tabled, M-1781).

- **Session:** `pc2-orchestrator` (`deepseek-v4.1-flash`, OpenCode Go), running on **PC-1**.
  It cannot see PC-2: every PC-2 check below is JR running the command on PC-2 and pasting the
  output back.
- **Started:** 2026-11-19 06:09 EST. Last updated: 2026-11-20 05:30 EST.

## PC-2's own names (read from PC-2, 2026-11-20)

| what | value |
|---|---|
| Windows computer name | `DESKTOP-AG11S94` |
| WSL user | `jean-rafael` (same Windows account name as PC-1's `jrere`-era profile — §3 replaces it) |
| Repo checkout | `/home/jean-rafael/Project-Mu`, cloned from PC-1's checkout over SSH, remote `https://github.com/jrereyi2000/Project-Mu.git` |
| PC-1 reachable at | LAN `192.168.1.201`, Windows Tailscale `100.109.205.79` (WSL's own tailscaled node is `100.82.39.8` — not PC-1's) |
| Copy route used | `rsync -a` over SSH into `/mnt/c` (SMB was closed: the `File and Printer Sharing (SMB-In)` rule is enabled only on the **Public** profile, and PC-1's Wi-Fi is **Private**) |

## Decisions (JR's)

| # | decision | state | notes |
|---|---|---|---|
| D1 | **EA account and game copy** | **OPEN** | PC-2 needs its own EA account for a simultaneous session (one active session per account), and a second copy of the game for *simultaneous* play. One account ⇒ sequential use only. Ask JR which he has. |
| D2 | **Runbook §7 step 3, the way off `GAME_PREGAME_READY`** (board row 7) | **OPEN** | The card has no catalogued exit since its Back was removed (M-1801), so `quit` stops "no route". Recommended: end the acceptance with a **graceful close** (`kill Madden27.exe`, no save) and run `advance` from the franchise list. Alternative: READY → kickoff → pause → `QUIT GAME` (heavier run, proves a real quit route). JR's call; recorded here and in the runbook when made. |

## Steps

| § | step | status | evidence | next action |
|---|---|---|---|---|
| 1 | Same install, pinned versions | **DONE** (Windows side; venv still to build) | PC-2: `MMC_Modding_Tools_v1.1.0.7` copied from PC-1 (rsync `-a`, mtimes kept), `MuPilot` copied **without** `venv`; repo cloned (`git log` run); game installed and vanilla-booting (JR). PC-1 side verified: `MuPilot/venv/Scripts`, `MMCModManager.exe` v1.1.0.7, config found. | Install Python **3.14.10** at `C:\Program Files\Python314` on PC-2, then rebuild `MuPilot\venv` from `tools/madden_pilot/requirements-win.txt` (the copied venv was deliberately not copied: its `pyvenv.cfg` pins that interpreter path). |
| 2 | Packs verified by manifest hash | **BLOCKED** — hash differs on mtimes only | PC-2 `Mu Base`: 68 entries, 40 enabled, `files_complete: true`, hash `6f3c8421547f550516d595389573353579c4e1b23c8e4ad0e4479cfafe0bc922`. PC-1 `Mu Base`: `af12497eb5cf9a9d51931a4a5cdfbc92fb111f648c4c54080daed25b25419167`. Per-file digests: **sizes identical** (40/40, `52694163bd41e891`); **mtimes differ on a subset** (PC-1 `160e8396da0e48a6`, PC-2 `c4ce8e3184cec520`). `manager_config.json` copied to `C:\Users\Jean-Rafael\AppData\Local\MMC\` and `MMC_CONFIG` exported. | Name the differing files (40-line per-file mtime list), then re-copy the ones whose content moved or repair only the timestamps. PC-1's pack set is **moving right now** (M-2295 wrote `Mu Base 1.3` and rewrote the config at 05:13; board question M-2296 asks `orchestrator-4`/`tune-supersim-2` when it settles and which pack to pin). |
| 3 | PC-2's own Windows user + own EA account | **NOT STARTED** | — | Needs D1 first. Local user (e.g. `MuPC2`) + the two `icacls` grants; EA Desktop **online**, **signed in**, offline mode **off** before any run. |
| 4 | Own saves folder, `CAREER-TUNE-P2-*` names | **NOT STARTED** | — | Set `MU_PILOT_LOCAL=1`, `MU_PILOT_MACHINE=pc2`, quoted `MADDEN_SAVES_DIR`; clone names `CAREER-TUNE-P2-<name>`, letters/digits only, ≤ 22 chars. |
| 5 | One database writer | **NOT STARTED** | — | Both boxes point `DATABASE_URL` at `madden-db`; only one box runs `pipeline/watch_save` at a time. PC-2 must read `no writer running` before its first run. |
| 6 | Claim, pull, run, release | **NOT STARTED** | — | Rehearse on PC-2: `git pull --ff-only`, `CLAIM · Madden PC (PC-2)`, run, `RELEASE`. |
| 7 | Acceptance run | **NOT STARTED** | — | Blocked on D2 (step 3 of the acceptance). |
| 8 | What PC-2 does with no Madden licence | **NOT STARTED** | — | Offline suite, save-reader `npm test`, Blender renders, newsroom `--dry-run`, scratch Postgres. |

## Notes carried into PC-2

- **PC-1's pack set is moving (2026-11-20).** `tune-supersim-2` writes `Mu Base 1.3` (today's `Mu Base`
  with `FranchiseMod1.3.fbmod` on) and rewrote `manager_config.json` at **05:13** (M-2295). PC-2 must
  not pin a fingerprint that PC-1 is still changing: board question M-2296 asks when it settles and
  which pack the acceptance should pin.
- PC-2's copied config carries `SelectedPack: Mu Base 1.3` as of the 05:13 copy (PC-1's selection,
  not an applied pack — `-launch <pack>` names the applied one).
- `Mu Test` on PC-1 changed the same morning: 71 entries, **41** enabled, hash `4bf731e4…`
  (it is `Mu Base` + `FranchiseMod2.2.fbmod`). Do not treat an old `Mu Test` number as current.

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
