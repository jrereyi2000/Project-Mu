# PC-2 setup log

Live checklist for bringing the **second physical machine (PC-2)** up as a copy of PC-1's Windows
side. The steps are `docs/reference/PC2_RUNBOOK.md` §1–§8, in order; a step is `DONE` only when
the evidence beside it was read, not reported. PC-2 is **not** Aster's Seat 2 (tabled, M-1781).

- **Session:** `pc2-orchestrator-2` (`deepseek-v4.1-flash`, OpenCode Go), running **on PC-2 itself**
  (WSL `DESKTOP-AG11S94`). Every PC-2 number below is **run and read on PC-2**; the session reads and
  writes the board over Tailscale SSH to `mu-box`, since the one live board lives in PC-1's main
  checkout. It takes no builder or audit work and holds no `Madden PC` claim unless it is about to
  drive the box.
- **History:** `pc2-orchestrator` (also `deepseek-v4.1-flash`, OpenCode Go) ran this log from
  **PC-1** from 2026-11-19 06:09 EST and could not see PC-2: every check was JR running the command
  and pasting the output back. It handed over on 2026-11-20 (board M-2324); its `§1`–`§4` entries
  below are kept, and re-read from PC-2 where a re-read was possible.
- **Started:** 2026-11-19 06:09 EST. Last updated: 2026-11-20 09:11 EST.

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

- **2026-11-20 09:05 — an offline boot, end to end.** With JR's firewall around EA's processes, the
  EA client could not connect (`Unable to connect … Error code: EC:10610`); the splash offered
  **`Continue with local data`**, the button was clicked with a screen capture + screen-coordinate
  mouse event, and `Madden27.exe` reached its **`PRESS ANY BUTTON`** title screen
  (window `Madden NFL 27`, 1920x1080, foreground). Nothing was pressed past the title screen and the
  game was left there. **The saves folder did not change** (still 54 entries, `PROFILE-MADDEN` at
  04:18, EA's `cloudsync` state at 04:29): an offline launch writes nothing to the cloud.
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
| D2 | **Runbook §7 step 3, the way off `GAME_PREGAME_READY`** (board row 7) | **OPEN** | The card has no catalogued exit since its Back was removed (M-1801), so `quit` stops "no route". Recommended: end the acceptance with a **graceful close** (`kill Madden27.exe`, no save) and run `advance` from the franchise list. Alternative: READY → kickoff → pause → `QUIT GAME` (heavier run, proves a real quit route). JR's call; recorded here and in the runbook when made. |

## Steps

| § | step | status | evidence | next action |
|---|---|---|---|---|
| 1 | Same install, pinned versions | **DONE** | PC-2: `MMC_Modding_Tools_v1.1.0.7` copied from PC-1 (rsync `-a`, mtimes kept), `MuPilot` copied **without** `venv`; repo cloned from PC-1 over SSH; game installed and vanilla-booting (JR); **Python 3.14.10** installed per-user at `C:\Madden27Modding\Python314` and `MuPilot\venv` built from `tools/madden_pilot/requirements-win.txt` — every wheel resolved as `cp314`, and `import mss, PIL; from winrt.windows.media.ocr import OcrEngine` passes. `win.call(['windows'])` returns `ok=True, count=15`, so the WSL→Windows driver path works. **Re-read on PC-2, 2026-11-20:** `venv/Scripts/python.exe -V` → **3.14.10**, `pyvenv.cfg` `home = C:\Madden27Modding\Python314`, the driver import prints `driver deps ok`, and `win.call(['windows'])` returns `ok=True` with **9 windows** (however many are open at the time, not a fixed count). | Nothing. |
| 2 | Packs verified by manifest hash | **DONE** | PC-2 `Mu Base` now prints **`af12497eb5cf9a9d51931a4a5cdfbc92fb111f648c4c54080daed25b25419167`**, identical to PC-1 (68 entries, 40 enabled, `files_complete: true`). Path there: sizes matched 40/40 from the start; one file (`Mu_FranchiseOnly_b3487906.fbmod`) had lost its fractional mtime, and WSL's `/mnt/c` on PC-2 **truncates a written mtime to whole seconds** (WSL2, `6.18.58.1-microsoft-standard-WSL2`), so it was set from Windows with `LastWriteTimeUtc = [datetime]::FromFileTimeUtc(134395247594202310)`. **Re-read on PC-2, 2026-11-20:** `Mu Base` `af12497e…` (68/40) **and `Mu Test` `4bf731e47614a6ed13894f7721df25fab679f43fb0a0c8ab5078418751b7bac4`** (71/**41**) — the same two hashes PC-1 prints and audit-cp re-ran from PC-1 (M-2309). `Mu Test` first read `7d6a093b…`: the only differences were **mtime, not size**, on `FranchiseMod2.2.fbmod` and `Mu_Buf12_b3487906.fbmod`, set back from Windows to FILETIME `134395919119637865` / `134395322058163419` (method in `PC2_RUNBOOK.md` §2). | Re-check both hashes after any later sync, and compare **size and mtime per enabled file**, not just the pack name. |
| 3 | PC-2's own Windows user + own EA account | **DONE** (no separate Windows user) | JR's measurement, 2026-11-20: **one EA account serves both boxes at once** — a launch on one kicks the other's client to offline and raises an alert, dismissed by focusing Madden or killing EA (D1). Both boxes keep a signed-in EA Desktop. Windows side: `icacls` Modify granted on `C:\Program Files\EA Games\Madden NFL 27` (JR, 2026-11-20) so MMC/Madden run non-elevated; the runbook's `MuPC2` user is **deliberately not created** — one seat means a second user only forces a logout, and the grant is what the "own user" existed for. Functional proof the elevation stance works: the driver runs — `win.call(['windows'])` on PC-2 returned `ok=True` (9 windows, 2026-11-20). **09:05, the offline path end to end:** with the firewall up EA cannot connect (`EC:10610`), `Continue with local data` boots the game to `PRESS ANY BUTTON`, and PC-1 is unaffected (D1). | Nothing. §3's account rule is recorded in `PC2_RUNBOOK.md` §3/§6 (`52c51999`). |
| 4 | Own saves folder, `CAREER-TUNE-P2-*` names | **BLOCKED — EA cloud sync** | PC-2's saves folder was never used and arrived holding **all 54 of PC-1's entries** (every `CAREER-*` with its `-AUTOSAVE`, `PROFILE-MADDEN`, `ROSTER-Official`) at **04:14**: EA's cloud saves mirror the folder between boxes on one account. Nothing on PC-2 has run a franchise. Board NOTICE M-2323. **Re-read on PC-2, 2026-11-20 08:2x:** still **54** entries, every one stamped **04:14**, `PROFILE-MADDEN` **04:18** (Madden touched the profile at launch); nothing has been cleaned and no `CAREER-TUNE-P2-*` exists yet. **09:05:** unchanged again after an offline boot — with the firewall up PC-2 cannot sync at all, so nothing crosses while it stays offline; the folder still needs cleaning before PC-2 writes its own saves, because its `CAREER-*` names are PC-1's files. | JR turns cloud saves **off** (PC-1 first, then PC-2) and reports the toggle he finds. Then: delete PC-1's entries from PC-2 (or keep them parked), let Madden create PC-2's **own** `PROFILE-MADDEN`, and copy one source save in as `CAREER-TUNE-P2-SRC` (`CAREER-TUNE-FM22`, the last save that reached `GAME_PREGAME_READY`, `2026-11-19_224125_boot-game`). **No pilot run on PC-2 until this is closed.** |
| 5 | One database writer | **READY, not rehearsed** | PC-1's Postgres is reachable from PC-2 (`192.168.1.201:5432` opens). PC-2 has **no local database**: Docker Desktop's WSL integration is off (the daemon answers *"could not be found in this WSL 2 distro"*) and nothing listens on PC-2's `localhost:5432`. A PC-2 job that needs the DB therefore uses PC-1's DSN, and the one-writer rule is what keeps the boxes apart. | Before PC-2's first DB-touching job, read `no writer running` on PC-1 (`ssh jrereyi@mu-box 'pgrep -af pipeline.watch_save'`). |
| 6 | Claim, pull, run, release | **PARTIAL** | The pull is rehearsed (`git fetch jrereyi@mu-box:/home/jrereyi/Project-Mu` + `merge --ff-only`, 2026-11-20) and a **push over Tailscale SSH works** (a scratch branch was created and deleted on PC-1). Landing is a branch push plus a merge by the PC-1 orchestrator (`PC2_RUNBOOK.md` §0); the three PC-2 doc commits before that rule (`773fec8c`, `1e8fd89b`, `97bc9512`) were fast-forwarded by this session itself. A claim/run/release has not been done, because §4 is blocked. | First real run is step 7, after D2 and §4. |
| 7 | Acceptance run | **NOT STARTED** | — | Blocked on D2 (step 3 of the acceptance) and §4. |
| 8 | What PC-2 does with no Madden licence | **NOT READY** | PC-2's WSL has `python3` 3.14.4 with **no `psycopg2`** (the suite cannot import the DB modules), **no `node`/`npm`**, **no Blender**, and no local Docker. | Install `requirements.txt` into a venv, Node and Blender before claiming any §8 row; `PC2_RUNBOOK.md` §8 carries the gaps. |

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
