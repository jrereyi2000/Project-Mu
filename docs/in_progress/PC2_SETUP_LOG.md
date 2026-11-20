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
| D1 | **EA account and game copy** | **DECIDED (JR, 2026-11-20)** | **One account for both boxes.** JR measured it: PC-1 and PC-2 run Madden simultaneously on the same account; a launch on one kicks the other's client to offline and raises an alert, which blocks nothing and is dismissed by focusing the Madden window or killing EA's processes. Both boxes keep an EA install. Consequence: a launch on one box can put an alert over the other box's game and a pilot there reads it as a covering window — so a launch is announced on the board (§6). Recorded in `PC2_RUNBOOK.md` §3/§6 (`52c51999`). |
| D2 | **Runbook §7 step 3, the way off `GAME_PREGAME_READY`** (board row 7) | **OPEN** | The card has no catalogued exit since its Back was removed (M-1801), so `quit` stops "no route". Recommended: end the acceptance with a **graceful close** (`kill Madden27.exe`, no save) and run `advance` from the franchise list. Alternative: READY → kickoff → pause → `QUIT GAME` (heavier run, proves a real quit route). JR's call; recorded here and in the runbook when made. |

## Steps

| § | step | status | evidence | next action |
|---|---|---|---|---|
| 1 | Same install, pinned versions | **DONE** | PC-2: `MMC_Modding_Tools_v1.1.0.7` copied from PC-1 (rsync `-a`, mtimes kept), `MuPilot` copied **without** `venv`; repo cloned from PC-1 over SSH; game installed and vanilla-booting (JR); **Python 3.14.10** installed per-user at `C:\Madden27Modding\Python314` and `MuPilot\venv` built from `tools/madden_pilot/requirements-win.txt` — every wheel resolved as `cp314`, and `import mss, PIL; from winrt.windows.media.ocr import OcrEngine` passes. `win.call(['windows'])` returns `ok=True, count=15`, so the WSL→Windows driver path works. | Nothing. |
| 2 | Packs verified by manifest hash | **DONE** | PC-2 `Mu Base` now prints **`af12497eb5cf9a9d51931a4a5cdfbc92fb111f648c4c54080daed25b25419167`**, identical to PC-1 (68 entries, 40 enabled, `files_complete: true`). Path there: sizes matched 40/40 from the start; one file (`Mu_FranchiseOnly_b3487906.fbmod`) had lost its fractional mtime, and WSL's `/mnt/c` on PC-2 **truncates a written mtime to whole seconds** (WSL2, `6.18.58.1-microsoft-standard-WSL2`), so it was set from Windows with `LastWriteTimeUtc = [datetime]::FromFileTimeUtc(134395247594202310)`. | Re-check the hash after any later sync (PC-1's set is still moving — M-2295/M-2296), and repair any single off file the same way, from Windows. |
| 3 | PC-2's own Windows user + own EA account | **DONE** (no separate Windows user) | JR's measurement, 2026-11-20: **one EA account serves both boxes at once** — a launch on one kicks the other's client to offline and raises an alert, dismissed by focusing Madden or killing EA (D1). Both boxes keep a signed-in EA Desktop. Windows side: `icacls` Modify granted on `C:\Program Files\EA Games\Madden NFL 27` (JR, 2026-11-20) so MMC/Madden run non-elevated; the runbook's `MuPC2` user is **deliberately not created** — one seat means a second user only forces a logout, and the grant is what the "own user" existed for. Functional proof the elevation stance works: the driver runs — `win.call(['windows'])` on PC-2 returned `ok=True, count=15`. | Nothing. §3's account rule is recorded in `PC2_RUNBOOK.md` §3/§6 (`52c51999`). |
| 4 | Own saves folder, `CAREER-TUNE-P2-*` names | **BLOCKED — EA cloud sync** | PC-2's saves folder was never used and arrived holding **all 54 of PC-1's entries** (every `CAREER-*` with its `-AUTOSAVE`, `PROFILE-MADDEN`, `ROSTER-Official`) at **04:14**: EA's cloud saves mirror the folder between boxes on one account. Nothing on PC-2 has run a franchise. Board NOTICE M-2323. | JR turns cloud saves **off** (PC-1 first, then PC-2) and reports the toggle he finds. Then: delete PC-1's entries from PC-2 (or keep them parked), let Madden create PC-2's **own** `PROFILE-MADDEN`, and copy one source save in as `CAREER-TUNE-P2-SRC` (`CAREER-TUNE-FM22`, the last save that reached `GAME_PREGAME_READY`, `2026-11-19_224125_boot-game`). **No pilot run on PC-2 until this is closed.** |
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
