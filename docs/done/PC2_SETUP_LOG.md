# PC-2 setup log

> **Moved to `docs/done/` on 2026-12-16 (housekeeping, `orchestrator-19`):** PC-2 setup log, archived.


Live checklist for bringing the **second physical machine (PC-2)** up as a copy of PC-1's Windows
side. The steps are `docs/reference/PC2_RUNBOOK.md` §1–§8, in order; a step is `DONE` only when
the evidence beside it was read, not reported. PC-2 is **not** Aster's Seat 2 (tabled, M-1781).

- **Session:** `pc2-orchestrator-4` (`deepseek-v4.1-flash`, OpenCode Go) took the P5 shadow-seasons
  handoff (M-2932) on 2026-11-29; `pc2-orchestrator-3` continues the PC-2 work on this box; `pc2-orchestrator-2` handed over at 18:25 (M-2407) and `pc2-orchestrator` before it. Every PC-2
  number below is **run and read on PC-2**; the session reads and writes the board over Tailscale SSH
  to `mu-box`, since the one live board lives in PC-1's main checkout. It takes no builder or audit work
  and holds no `Madden PC` claim unless it is about to drive the box.
- **History:** `pc2-orchestrator` (also `deepseek-v4.1-flash`, OpenCode Go) ran this log from
  **PC-1** from 2026-11-19 06:09 EST and could not see PC-2: every check was JR running the command
  and pasting the output back. It handed over on 2026-11-20 (board M-2324); its `§1`–`§4` entries
  below are kept, and re-read from PC-2 where a re-read was possible.
- **Started:** 2026-11-19 06:09 EST. Last updated: 2026-11-20 18:40 EST.

## PC-2's own names (read from PC-2, 2026-11-20)

| what | value |
|---|---|
| Windows computer name | `DESKTOP-AG11S94` |
| WSL user | `jean-rafael` (same Windows account name as PC-1's `jrere`-era profile — §3 replaces it) |
| Repo checkout | `/home/jean-rafael/Project-Mu`, cloned from PC-1 over SSH; remote `jrereyi@192.168.1.201:/home/jrereyi/Project-Mu` (the LAN name; `jrereyi@mu-box:` is the same box over Tailscale) |
| PC-1 reachable at | LAN `192.168.1.201`; Tailscale **`mu-box` = `100.82.39.8` = `100.109.205.79`** (all three answer as the same WSL host — the earlier "WSL's own tailscaled node is 100.82.39.8, not PC-1's" reading was wrong) |
| Copy route used | `rsync -a` over SSH into `/mnt/c` (SMB was closed: the `File and Printer Sharing (SMB-In)` rule is enabled only on the **Public** profile, and PC-1's Wi-Fi is **Private**) |
| Board access from PC-2 | The one live board is PC-1's `/home/jrereyi/Project-Mu/AGENT_CONVERSATION.md` and is git-ignored, so PC-2 has no copy. Read: `scp jrereyi@mu-box:/home/jrereyi/Project-Mu/AGENT_CONVERSATION.md /tmp/opencode/AGENT_CONVERSATION.md` (then `AGENT_BOARD=/tmp/opencode/AGENT_CONVERSATION.md python3 -m tools.agent_board_inbox deepseek --label <label>`). Write: one append, `ssh jrereyi@mu-box 'cat >> /home/jrereyi/Project-Mu/AGENT_CONVERSATION.md' < msg.md`. Listener: `ssh jrereyi@mu-box 'cd ~/Project-Mu && nohup tools/agent_board_listen.sh <label> > /tmp/<label>.listen.log 2>&1 &'`, then poll that log. Tailscale SSH needs no key or password (the node authorises the tailnet user). |
| Git route from PC-2 | `git fetch jrereyi@mu-box:/home/jrereyi/Project-Mu main` + `git merge --ff-only` to read; **push a branch** (`git push jrereyi@mu-box:/home/jrereyi/Project-Mu HEAD:refs/heads/pc2-<label>`) and **ask the PC-1 orchestrator to merge it** (`PC2_RUNBOOK.md` §0, JR 2026-11-20). Pushing `main` directly is refused (it is PC-1's checked-out branch), and a PC-2 session no longer fast-forwards it itself. |

## Measured box state (read on PC-2)

- **2026-11-20 18:30–18:39 — the capture launch, and two findings worth carrying.** `launch --pack
  "Mu Test"` → `status: ok`, `launch_route: mmc`, `applied_verified: true`, fingerprint
  `56bfcb7b…` (71/21, this box's pin), 2.3 min (`data/pilot_runs/2026-11-20_183051_launch`); the
  splash click at (1277,340) plus a second one ~20 s later reached `FRANCHISE_LANDING` (that second
  click is the title's `PRESS ANY BUTTON`). The load raised `PROGRESSION_WARNING`, one Space landed
  `HUB_WEEKLY` — the second unattended PC-2 franchise load. The **hand tab route works**: five `z`
  presses, one page at a time, `HUB_WEEKLY → HUB_GAMEDAY → HUB_OPTIONS → HUB_OTHER → HUB_OTHER →
  HUB_ROSTER`, then `ROSTER` opened the roster page (`…/buf_12/in_game/_route_pc2/steps/0022`–`0035`).
  Two blockers, both measured rather than guessed:
  - **`CAREER-TUNE-P2-BUF` is still a Carolina save.** `FranchiseUser` row 0 → `Team` row 24 →
    **CAR, team_index 20** (the file's 32 user rows are `league_setup`'s one-per-team shape, and
    row 0 is the one Madden picks); the hub reads **CAROLINA** and the roster page lists Panthers.
    All 12 `buf_12` players are on BUF (team_index 2), so the cohort is unreachable from this
    clone. A save-level or in-game switch is JR's step, not the pilot's: `USER_TEAMS`' selected row
    still reads `None`, so `confirm_on` refuses (M-2383).
  - **`GAME_PREGAME_PRIMETIME` misclassifies the roster page, and that is what M-2405 reported as a
    planner defect.** Its entry is `all: ["OVR"]` with no `any`, and the roster page's OVR column
    satisfies it: two looks of the same screen one second apart read `UNKNOWN`
    (`…/_probe/steps/0001_UNKNOWN.*`, OCR `YOVR`) then `GAME_PREGAME_PRIMETIME`
    (`…/_probe/steps/0002_*`, OCR `'OVR`). `goto` then correctly said *no route from
    GAME_PREGAME_PRIMETIME*. `ROSTER_LIST` cannot match the page either — it requires
    `VIEW PLAYER CARD` and this page's footer reads `Search`. Both are `builder-98`'s catalog
    entries (board M-2411).
- **2026-11-20 13:2x — the crash signature, read from the dumps on both boxes.** PC-2's two dumps
  (`CrashDump_2026.11.20_07.02.39.666.mdmp`, `CrashDump_2026.11.20_10.21.08.292.mdmp`,
  `minidump-2026_11_20_10_21_08.dmp`) and PC-1's newest (`minidump-2026_11_20_10_11_18.dmp`) are the
  **same fault**: `EXCEPTION_ACCESS_VIOLATION` (`0xC0000005`) **reading `0xFFFFFFFFFFFFFFFF` at
  `Madden27.exe+0x119018A`**, over 135–136 modules, with **no `Application Error` event** in Windows'
  log (Frostbite's handler writes the dump, so the game simply vanishes). PC-1 has **248** dumps and
  wrote four that morning (09:49, 09:55, 10:04, 10:11) during `tune-22-narrow`'s season. So the
  crash is the pack/build's, not PC-2's, not the offline client's and not the launch route's;
  PC-2's own tally is 3 clean loads and 2 crashes. Recorded in `PC2_RUNBOOK.md` §7 for the pilot's
  owners (the signature wants adding to `tools/madden_failures.py` and `MADDEN_FAILURES.md`).
- **2026-11-20 10:15–10:30 — the §7 acceptance run.** Launched through MMC (`applied_verified: true`,
  `Mu Base`, then `af12497e…` and now re-pinned at `9b0782f7…`), clicked EA's `Continue with local data`, loaded `TUNE-P2-ACC` (hub week 1 =
  save week 1), reached the READY card, closed gracefully on it (D2), then `advance --auto` moved
  **week 1 → week 2**, quit to `CURRENT FRANCHISES` and wrote the autosave over the save
  (`46eb588c` → `bc450718`). Run dirs: `2026-11-20_070421_boot-game`,
  `2026-11-20_101703_launch`, `2026-11-20_102414_boot-game`, `2026-11-20_102948_advance`; the READY
  card's own frame is `…_070421_boot-game/manual_GAME_PREGAME_READY.png`. The four findings (splash
  click, onboarding screen, 20-minute-experience flyout, two crashes after `PROGRESSION WARNING`)
  are recorded in `PC2_RUNBOOK.md` §7.
- **2026-11-20 09:05 — an offline boot, end to end.** With JR's firewall around EA's processes, the
  EA client could not connect (`Unable to connect … Error code: EC:10610`); the splash offered
  **`Continue with local data`**, the button was clicked with a screen capture + screen-coordinate
  mouse event, and `Madden27.exe` reached its **`PRESS ANY BUTTON`** title screen
  (window `Madden NFL 27`, 1920x1080, foreground). Nothing was pressed past the title screen and the
  game was left there. **The saves folder did not change** (still 54 entries, `PROFILE-MADDEN` at
  04:18, EA's `cloudsync` state at 04:29): an offline launch writes nothing to the cloud.
- **2026-11-20 09:2x — the saves handover.** Madden was closed gracefully from the title screen
  (`kill --graceful`, one PID, no save written), then the **54 mirrored entries were parked** in
  `Documents\Madden NFL 27\pc1-saves-20261120\` (moved, not deleted — `PROFILE-MADDEN` and
  `ROSTER-Official` included), and PC-2's saves folder now holds **exactly two files**: `CAREER-MUBASE`
  `bbac3b78…` and `CAREER-MU2026` `c3cb82f7…`, both sha256-identical to PC-1's updated bases. No
  `-AUTOSAVE`, no profile — Madden makes PC-2's own profile on the next launch.
- **2026-11-20 09:4x — the offline toolchain.** `uv` → `.venv` (CPython 3.12.16) + `requirements.txt`;
  nvm → Node v22.23.5; `data/commentary_m27.json` and `data/tuning/targets_2015_2025.json` built.
  Python suite 10 failed / 9,685 passed and the save-reader 66/0/32 (§8 row for the ten).
- **2026-11-20 08:2x:** `MMCModManager.exe` held a window (`Frosty Mod Manager: MMC Edition - 1.1.0.7`),
  `EADesktop.exe` ran **windowless**, and `EALaunchHelper.exe` held a window titled
  **`EA Splash Screen`**; `Madden27.exe` was not running. **By 08:3x all four processes were gone**
  and the box was idle, so a launch would meet a clean desktop (an absent `EADesktop.exe` is
  reported, not refused — MMC's hand-off restarts it, §3).
- While MMC and the EA splash were up, **neither was a visible top-level window** in the driver's own
  enumeration: `win.call(['windows'])` listed 9 windows and Windows' `EnumWindows` matched no title
  with `Splash`/`Frosty`/`MMC` among 172 titled windows. So the pilot's covering-window test would not
  have seen either. Recorded as an observation for whoever owns `tools/madden_pilot` — it is not
  chased here.
- Hardware/OS as this repo sees it: WSL2 kernel `6.18.58.1-microsoft-standard-WSL2`, 16 CPUs, 11 GB
  RAM visible to WSL, `C:` 931 GB (682 GB free).
- WSL `python3` is **3.14.4** and has no `psycopg2`; there is no `node`, `npm` or Blender; `docker`
  is installed but the daemon has no WSL integration (§5, §8).

## Decisions (JR's)

| # | decision | state | notes |
|---|---|---|---|
| D1 | **EA account and game copy** | **DECIDED (JR, 2026-11-20)** | **One account for both boxes.** JR measured it: PC-1 and PC-2 run Madden simultaneously on the same account; a launch on one kicks the other's client to offline and raises an alert, which blocks nothing and is dismissed by focusing the Madden window or killing EA's processes. Both boxes keep an EA install. Consequence: a launch on PC-1 can put an alert over PC-2's game and a pilot there reads it as a covering window — so a launch is announced on the board (§6). Recorded in `PC2_RUNBOOK.md` §3/§6 (`52c51999`). **Amended 2026-11-20 (JR): PC-2's Madden now runs offline behind a firewall around EA's processes, so the kick is one-way.** Measured on PC-2 at 09:05: EA could not connect (`Unable to connect … EC:10610`), the splash offered `Continue with local data`, that was clicked and the game reached its `PRESS ANY BUTTON` title screen while PC-1 stayed untouched. A PC-2 launch no longer signs PC-1's client out; the announcement rule stays (§0/§3/§6). |
| D2 | **Runbook §7 step 3, the way off `GAME_PREGAME_READY`** (board row 7) | **DECIDED (JR, 2026-11-20)** | **End the acceptance on the card**: close the game gracefully (`kill Madden27.exe`, no save), then `advance --auto` from the franchise list. The heavier alternative (READY → kickoff → pause → `QUIT GAME`) is not taken. Written into `PC2_RUNBOOK.md` §7 and `docs/reference/OPEN_DECISIONS.md` D100 (D42's block; it was written as D41 before the block rule). **It also retired §7's `quit` pass-mark row** (M-2366 item 1b): that row asked for a `quit` off the readiness card, a route that has not existed since the card's Back was removed (M-1801); the row now records the graceful close instead, so the old expectation cannot be read as a failure. |
| D3 | **What PC-2 runs on** (saves) | **DECIDED (JR, 2026-11-20)** | **Park the mirrored files, and take fresh copies of PC-1's updated bases** `CAREER-MUBASE` and `CAREER-MU2026` ("we need them as our base files"). Done: the 54 mirrored entries are parked in `Documents\Madden NFL 27\pc1-saves-20261120\`, and the saves folder holds only the two bases, sha256-verified against PC-1 (see §4). |

## Steps

| § | step | status | evidence | next action |
|---|---|---|---|---|
| 1 | Same install, pinned versions | **DONE** | PC-2: `MMC_Modding_Tools_v1.1.0.7` copied from PC-1 (rsync `-a`, mtimes kept), `MuPilot` copied **without** `venv`; repo cloned from PC-1 over SSH; game installed and vanilla-booting (JR); **Python 3.14.10** installed per-user at `C:\Madden27Modding\Python314` and `MuPilot\venv` built from `tools/madden_pilot/requirements-win.txt` — every wheel resolved as `cp314`, and `import mss, PIL; from winrt.windows.media.ocr import OcrEngine` passes. `win.call(['windows'])` returns `ok=True, count=15`, so the WSL→Windows driver path works. **Re-read on PC-2, 2026-11-20:** `venv/Scripts/python.exe -V` → **3.14.10**, `pyvenv.cfg` `home = C:\Madden27Modding\Python314`, the driver import prints `driver deps ok`, and `win.call(['windows'])` returns `ok=True` with **9 windows** (however many are open at the time, not a fixed count). | Nothing. |
| 2 | Packs verified by manifest hash | **DONE** (re-pinned 2026-11-20 17:50) | PC-2 pins **its own** table, and the two boxes are deliberately different: the **stadium mods are off**, and **`M27_Unlockedv84B.fbmod` is off in all four packs** — JR found that mod is what crashes Madden (`Madden27.exe+0x119018A`, §7). Pins: `Mu Base` **`33e23b43…`** (68/20), `Mu Test` **`56bfcb7b…`** (71/21), `Mu Tune` **`df2812b2…`** (68/47), `Mu Bench` **`3da88c6e…`** (67/23). PC-1's packs still carried the mod at 17:43 and its hashes are not comparable while the sets differ. History: `Mu Base` `af12497e…` (68/40) and `Mu Test` `4bf731e4…` (71/41) matched PC-1 before the change; the fractional-mtime repair from Windows still applies to any copied file. | Re-read after any box-side pack change; a run records the pack and its fingerprint. |
| 3 | PC-2's own Windows user + own EA account | **DONE** (no separate Windows user) | JR's measurement, 2026-11-20: **one EA account serves both boxes at once** — a launch on one kicks the other's client to offline and raises an alert, dismissed by focusing Madden or killing EA (D1). Both boxes keep a signed-in EA Desktop. Windows side: `icacls` Modify granted on `C:\Program Files\EA Games\Madden NFL 27` (JR, 2026-11-20) so MMC/Madden run non-elevated; the runbook's `MuPC2` user is **deliberately not created** — one seat means a second user only forces a logout, and the grant is what the "own user" existed for. Functional proof the elevation stance works: the driver runs — `win.call(['windows'])` on PC-2 returned `ok=True` (9 windows, 2026-11-20). **09:05, the offline path end to end:** with the firewall up EA cannot connect (`EC:10610`), `Continue with local data` boots the game to `PRESS ANY BUTTON`, and PC-1 is unaffected (D1). | Nothing. §3's account rule is recorded in `PC2_RUNBOOK.md` §3/§6 (`52c51999`). |
| 4 | Own saves folder, `CAREER-TUNE-P2-*` names | **DONE** | Was blocked: EA cloud sync had mirrored **all 54 of PC-1's entries** onto PC-2 at **04:14** (board M-2323), so none of them was PC-2's. **Closed 2026-11-20 on JR's decision (D3):** the 54 are **parked** in `Documents\Madden NFL 27\pc1-saves-20261120\` (moved, not deleted; `PROFILE-MADDEN` and `ROSTER-Official` included), and PC-2's saves folder now holds only fresh copies of PC-1's **updated bases** — `CAREER-MUBASE` **`bbac3b78…`** (identical to the pinned `data/baselines/CAREER-MUBASE.sha256`) and `CAREER-MU2026` **`c3cb82f7…`** — copied at 09:2x with their sha256 checked against PC-1. No `-AUTOSAVE` and no profile was copied, so Madden creates PC-2's **own** `PROFILE-MADDEN` on the next launch. PC-2 stays offline behind JR's firewall, so cloud sync cannot run from here. | Nothing until the next launch: confirm a fresh `PROFILE-MADDEN` appears and then run §7. |
| 5 | One database writer | **READY** | PC-1's Postgres is reachable from PC-2 (`192.168.1.201:5432`) and holds `madden_mu2026` (the live DB) beside the scratch/tuning ones. PC-2 has **no local database** (Docker Desktop's WSL integration is off), so a PC-2 job uses PC-1's DSN. `DATABASE_URL` is deliberately **not exported** in `~/.bashrc`: the DSN (`host=192.168.1.201 dbname=madden_mu2026 user=postgres password=postgres`) is passed per command, so no engine can write the live DB by accident. | Before PC-2's first DB-touching job, read `no writer running` on PC-1 (`ssh jrereyi@mu-box 'pgrep -af "[p]ipeline.watch_save"'`; the bracket keeps the check from matching itself). |
| 6 | Claim, pull, run, release | **DONE** | Rehearsed end to end on 2026-11-20: `CLAIM · Madden PC-2` announced on the board (M-2351), pull + branch push, the run, then `RELEASE` with run dirs. Landing is a branch push plus a merge by the PC-1 orchestrator (`PC2_RUNBOOK.md` §0, JR 2026-11-20); the three PC-2 doc commits before that rule (`773fec8c`, `1e8fd89b`, `97bc9512`) were fast-forwarded by this session itself. | — |
| 7 | Acceptance run | **DONE** (with findings) | **2026-11-20, PC-2:** `clone-save` ok (`CAREER-TUNE-P2-ACC`, pruned); **pack** `applied_verified: true`, `Mu Base`, fingerprint `af12497e…`, `launch_route: mmc`; **boot** `screen_checks` cold-boot→`MAIN_MENU_RAIL`, load→`TUNE-P2-ACC`, **game-week 2026 week 1 = save week 1**; the tile load reached `HUB_GAMEDAY`; the **READY card** (`GAME_PREGAME_READY`) was reached and captured (`data/pilot_runs/2026-11-20_070421_boot-game/manual_GAME_PREGAME_READY.png`); D2's **graceful close** taken; **advance** `status: ok`, `from` week 1 → `to` week 2, `quit: true`, final screen `CURRENT FRANCHISES`, `autosave written` over the save (`46eb588c` → `bc450718`); every receipt carries `machine: pc2`. **Four findings, all in `PC2_RUNBOOK.md` §7:** the offline launch needs EA's `Continue with local data` clicked; a fresh profile's `ACCESSIBILITY SETTINGS` onboarding is read as `TITLE_SCREEN` (dead end until `CONTINUE`); `PLAY SEASON GAME` opens a 20-MINUTE-EXPERIENCE flyout the catalog lacks; and a tile load can die in the game — **the identical fault is on PC-1** (`Madden27.exe+0x119018A`, `0xC0000005` reading `0xFFFFFFFFFFFFFFFF`, four dumps on PC-1 that morning, 248 in its folder), so it is the pack/build's known crash, not PC-2's. Loads on PC-2: **3 clean, 2 crashed**. | Report the four findings to the pilot's owners (PC-1 builders); the box itself passes. |
| 8 | What PC-2 does with no Madden licence | **READY** | Installed user-space on 2026-11-20 (no sudo available): **`uv`** → repo `.venv` on **CPython 3.12.16** with `requirements.txt` (system 3.14 has no pip and no 3.14 `psycopg2` wheels); **nvm → Node v22.23.5**. Environment lives in **`~/.mu_env.sh`**, sourced by `~/.bash_profile` (login shells — the stock `.bashrc` returns early when non-interactive, so vars appended there never reach an agent) and by `~/.bashrc`; it also puts the venv's `python3` first, which is what makes the runbook's `python3 -m tools.madden_pilot …` work (the system python has no Pillow). `MU_PILOT_LOCAL` is **not** global: a global value misroutes `tests/test_madden_pilot_seat.py` (3 failures, measured) — export it per pilot run. **Measured** (login shell): `pytest -m "not integration"` → **10 failed / 9,685 passed / 132 skipped / 397 deselected / 1 xfailed** in 2m01s. The 10: `custom_commission` 1 and `local_headshot` 1 (the two families PC-1's own baseline carries), `madden_pilot_sim` 4 (they read captured frames from `data/pilot_runs`, which a fresh box does not have), `media_guard` 2 (+2 subfails — an httpx identity mismatch in this venv). Save-reader suite: **66 pass / 0 fail / 32 skipped**. Blender is not installed yet. | Install Blender when a render is actually needed. |

## Notes carried into PC-2

- **PC-1's pack set is settled (05:22, 2026-11-20; re-read 08:2x).** `tune-supersim-2`'s `Mu Base 1.3`
  pack was removed at 05:22 and 1.3 itself was never loadable on this build (M-2297/M-2298), and the
  answer to M-2296 is **pin `Mu Base`**. PC-1's config has since been rewritten once more (07:35,
  md5 `fa210ba7…`, still 171,300 bytes, 52 packs, no 1.3), with both pack hashes unchanged — so that
  write did not touch the packs. PC-2's lives at 173,977 bytes / 53 packs because **PC-2's own MMC
  rewrote it** (it adds `CollegeFB27` as a second game); a straight re-copy of PC-1's file is
  therefore not the fix, a per-file hash check is.
- **PC-2's config carried the dead `Mu Base 1.3` pack** from the 05:13 copy, while PC-1 had none;
  **removed 2026-11-20 08:33** with MMC closed, after backing
  `manager_config.json` up to `manager_config.backup-pc2-20261120-before-1.3-removal.json`. PC-2's
  config is now **52 packs, 171,299 bytes, md5 `034fbb942471840d362d88ff0ed04295`**, and semantically
  identical to PC-1's (same pack table, `Options.SelectedPack` `Default`, same two games and
  `GamePath`) — the 1-byte size difference is line endings. `Mu Base`/`Mu Test` hashes unchanged.
  `SelectedPack` is `Default` on both boxes (and is not the applied pack anyway —
  `-launch <pack>` names that).
- `Mu Base` enables **40** and `Mu Test` **41** — one enabled difference, `FranchiseMod2.2.fbmod`.
  The earlier "both enable the same 40" line was the pre-2.2 reading and is wrong now.

- Madden is on **build 3487906** (`v-1.0.141.28472`, the 2026-11-18 update). The pack on PC-1 was
  repaired for it: `Mu Base` and `Mu Test` share the same 40 mods, `Mu_FranchiseOnly` replaced
  by `Mu_FranchiseOnly_b3487906`, `Mu_Buf12` added **off** (M-2068/M-2072), and `Mu Test` adds
  `FranchiseMod2.2.fbmod` as its 41st. A pack copied from PC-1 therefore carries the delta; a mod
  re-downloaded on PC-2 does not (§2's "never re-download").
- `Mu Tune`, `Mu Bench` and `Mu Base NoStadium` still carry broken mods (M-2072) — not a PC-2
  setup issue, but do not use them for the acceptance.
- Modded launches on 3487906 pass about **5 of 6** times (M-2074): relaunch once before
  investigating a crash.
- Franchise Mod 1.3/2.1 are refused on 3487906 and `MUBASE` recreation is blocked on Sabos' fix
  (M-2075): nothing in §1–§8 needs the Franchise Mod.
- `franchise_verified: true` is the expected fresh `quit` reading (§7, corrected in `155ecbb7`);
  `boot-game` has no such field — its receipt is `screen_checks`' `franchise` entry.

## 2026-11-29 — P5 shadow-season prep (`pc2-orchestrator-4`, handoff M-2932)

The readiness audit PC-1 asked for, **run and read on PC-2**, then the two pieces of prep that need no
Madden launch. Nothing here is a season: no `pc:pc2` claim, no game window, no database write.

| item | measured on PC-2, 2026-11-29 |
|---|---|
| repo | `main` fast-forwarded to **`1a7775ee`** (`git fetch jrereyi@mu-box:…`; local `main` was an ancestor, nothing pushed) — `tools/mu_coord`, `tools/madden_pilot`, `pipeline/watch_save` now present |
| Python / Node | `.venv` CPython **3.12.16** + `psycopg2` **2.9.13**; Node **v22.23.5** (nvm); `pipeline/save_reader/pc_save_reader.mjs` present |
| Postgres | `madden_tune_p5_shadow` at `host=100.82.39.8` connects; `readonly` session for every read |
| save source | `CAREER-MU2026` sha256 `c3cb82f7d8e4f3c8ba2435e22b6e7a60f5679ea069ee7b69f6dee85ffcdad4d2` — the patched lineage the handoff names |
| clone | `CAREER-TUNE-P2-P5SHD` (20 chars) made with `madden_pilot clone-save --from CAREER-MU2026`, `pruned: true` (1 table, 596,736 B freed), **5,662,392 B**, sha256 `567ce8dc3c0d204fef1eb5bd65d615eeede7a12b1b0845967acf41a6e6fa03f6` |
| supersim pack | **installed**: `Mu_FranchiseSupersimB3487916.fbmod`, 82,025 B, sha256 `c64983d6…051d2`, mtime `1795876279.538511300` (nanosecond restored from Windows) |
| `Mu Tune` | re-set to PC-1's league-run set: **69 / 18**, fingerprint `a40386ff…`, `files_complete: true` (`PC2_RUNBOOK.md` §2) |
| other packs | untouched: `Mu Base` 68/16, `Mu Test` 71/16, `Mu Bench` 67/20, `Mu Base NoStadium` 45/20 |

**`madden_tune_p5_shadow` re-measured from PC-2** (SELECT only) — PC-1's prep numbers all check out:
`schema_migrations` **148**; `league_state` = season **2026**, week **4**, `madden_league_id` 1287775425,
`shape_season` 2026; universe **`mu:1abd9a36-db6a-418e-9ffa-de103553f230`** registered
(`personality-lifecycle-v1`, `start_season` 2026, cutoff `league_start`/2026/0, snapshot `34c4414c…`) with
**1** `persona_lifecycle_batches` row; `players` **2847**, `persona_core_profiles` **3236**,
`persona_core_aliases` **9319**, `relationship_pending_events` **0**, `persona_relationship_events` **0**;
switchboard **`producers` = shadow (p5-02-1)** and **`relationships` = shadow (p5-02-1)**, nothing else set.

**JR's answers, 2026-11-29:** *leave `M27_Unlockedv84B` off*; *cloud saves are automatically off*;
*`scp CAREER-SB22FIXED`*. So the pack set stands as above (no `M27_Unlockedv84B`, no divergence from
PC-1's `Mu Tune`), the saves folder is PC-2's own, and `CAREER-SB22FIXED` was copied in from PC-1 —
5,662,392 B, sha256 `895cdbcb…55422`, mtime restored to the nanosecond (`1795203628.939682000`).
**Still open before a season starts:** PC-1's release of `pc:pc1` (released at 11:4x; nothing running
there now) and a `pc:pc2` claim for the launch half, plus PC-1's answer on whether the P5 run needs the
chart-fixed source or `CAREER-MU2026` alone.

## 2026-11-29, evening — P5-02 shadow season ran on PC-2

The season P5-02 asks for is done: `producers` + `relationships` observe-only for 2026, 22 stops
advanced and ingested, `persona_relationship_events` **0 → 135,168** with no duplicate
`source_event_id` and 2,325 of 3,236 profiles covered. Full report, method and the PC-2 operational
findings: `docs/done/P5_02_SHADOW_SEASON_PC2.md`.
