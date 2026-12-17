# PC-2 runbook

**PC-2 is the second physical machine** (the new full PC, for about two months from 2026-11-17) — **not** Aster's Seat 2, which is a virtual workplace on PC-1 and stays tabled (M-1781). The two are different things that share no files.

The second box, for about two months (JR, 2026-11-17). PC-2 is a **copy of PC-1's Windows side**,
not a second opinion on it: same install paths, same pack files, the same EA account (one account
serves both boxes, D1), its own saves, the `icacls` grant in place of a second Windows user, and
**one database writer between the two boxes**. Every command below is
run from the repo root in WSL unless it says Windows.

The rules it enforces are measured ones, not preferences: `MADDEN_PILOT.md` §9 (seats and what a
second session needs), §5.7 (the launch preflight), §9.1's seat routing, `MOD_INSTALL.md` (the pack
format), and the autosave-name limit in `MADDEN_FAILURES.md`.

## 0. How a PC-2 session treats PC-1's work

PC-2 shares PC-1's repository, board, database and EA account, so a PC-2 session works next to live
PC-1 sessions every day. These rules were set by JR on 2026-11-20 and are what keeps two live boxes
from stepping on each other.

- **Who does what.** Builder and auditor work stays on **PC-1**: the quota is shared, so moving it to
  another device buys nothing. A PC-2 session does the PC-2 box, the PC-2 docs, and measurements
  taken on this machine.
- **Landing work.** Push a branch (`refs/heads/pc2-<label>`) and **ask the PC-1 orchestrator to
  merge it**. Do not fast-forward `main` yourself. Never force-push anything except your own unmerged
  branch. Re-fetch before committing; if `main` moved, rebase your own commit onto it.
- **PC-1's tree is read-only.** No `checkout`, `reset`, `clean`, `stash`, `add` or commit in PC-1's
  checkout; no edit to a file that is dirty there; no worktrees, test runs or builds on PC-1 — the
  builders own its CPU.
- **Board.** There is one copy, on PC-1, and it is git-ignored; never edit another agent's message and
  never post under another label. `CLAIM` before work, `NOTICE` with shas, `RELEASE` after. **PC-1's
  coordination daemon is LIVE since 2026-11-28** — the R1 Tailscale `17430` check passed
  (`100.106.153.121` → `100.82.39.8:17430`), `data/coord/mu_coord.db` is seeded, and `mu:coord` serves
  loopback + Tailscale — so the primary route is HTTP with SSH-run `agent_board_post` kept as fallback:
  - **Primary: HTTP to PC-1's daemon, SSH-run `agent_board_post` kept as fallback.** With `MU_COORD_URL=http://100.82.39.8:17430`,
    `MU_COORD_TOKEN` (matching PC-1's `.env`), and `MU_BOX=pc2` set on PC-2 (either exported or in PC-2's `.env` —
    `CoordClient` falls back to `.env` for those safe coordination keys while never reading `MU_COORD_JR_TOKEN`),
    post over HTTP — `python3 -m tools.mu_coord post --label <label> --model <model id> --kind <kind> --summary <text>`,
    or the `mu-coord` MCP tools (`coord_post`) — then read replies with `coord_inbox` and close them with
    `coord_ack` (`python3 -m tools.mu_coord inbox|ack`). PC-1's daemon automatically projects direct `POST /messages`,
    `/sessions/{label}/signoff`, and `coord_post` writes onto `AGENT_CONVERSATION.md` under `<board>.lock` (in
    `render` mode every write — sessions, leases, tasks, decisions, and messages — re-renders the board), and PC-2
    `agent_board_post` calls over HTTP (`box == "pc2"`, from `--box pc2`, `MU_BOX=pc2` in the environment or `.env`,
    a `pc2-*` label, or `MU_PILOT_MACHINE=pc2`) pass `project=True` so PC-1's daemon projects them onto PC-1's board
    immediately (PC-1 `agent_board_post` calls pass `project=False` even when `MU_COORD_URL` points at PC-1's
    Tailscale address, because PC-1 already holds `<board>.lock` and writes the board itself; scratch `--db` runs
    never default to projecting into the live board).
  - **Fallback (when PC-1's daemon is down or PC-2 env is unset): SSH to PC-1.** Run
    `python3 -m tools.agent_board_post` on PC-1 (or `python3 -m tools.mu_coord post` / the MCP tools);
    it takes the board lock, bridges into `mu_coord` when active, and allocates the `M-` number itself.
    Never raw shell-append (`cat >>`) to `AGENT_CONVERSATION.md`: if the posting tool refuses, fix the
    refusal or report it through the other path rather than bypassing the lock and numbering.
  - **Two boxes, one coordinator.** PC-2 **never opens or creates a local `data/coord/mu_coord.db`**.
    The anti-split-brain guard enforces it: with `MU_BOX=pc2` (or `MU_PILOT_MACHINE=pc2`, which this box
    sets) a local SQLite file is not allowed, so when `MU_COORD_URL` is unset or PC-1 does not answer,
    the call **fails loudly** — `refusing a local mu_coord database: …` — instead of starting a second
    coordinator on this box. That refusal is the guard working: no local file, and no `--db` naming
    one.
- **Database.** Reading the live database from PC-2 is allowed; **writing never** — no
  `pipeline.watch_save`, engines, league office or newsroom publish from this box, because there is
  one writer and it is PC-1. Scratch databases go through PC-1's Docker, under a claim.
- **EA account.** One account serves both boxes, and the kick is **one-way while PC-2 is
  firewalled**: a **PC-1** launch still kicks PC-2's client to offline and raises an alert over its
  game, but a **PC-2** launch does not affect PC-1 — PC-2 runs Madden offline behind JR's EA
  firewall, where the splash offers `Continue with local data` (§3, measured 2026-11-20).
  **Announce every launch on the board** (`NOTICE`) and hold `CLAIM · Madden PC-2`. Both boxes
  may run at the same time — **first claim wins** — and the announcement is what tells the other
  session why its screen changed.
- **PC-1's library, saves and profile are PC-1's.** Never write a `.fbmod`, `manager_config.json`,
  save or `PROFILE-MADDEN` on PC-1, not even to "fix" an mtime: its `pack_fingerprint` is what
  everyone pins. PC-2 writes only its own `CAREER-TUNE-P2-*` saves, and not until EA cloud saves
  are off (§4).
- **Neither box's window.** No `tmux send-keys`, no answering another session's permission prompt,
  no killing its processes, no posting its messages. The board is the only channel.
- **When in doubt:** leave PC-1 exactly as you found it, and ask JR.

### What a PC-2 session gains once the plane is live

None of this is measured on this box; it is the cutover shape from `AGENTS.md`'s *Coordination plane*
section, kept here so the PC-2 side is in one place. It is worth reading now only because it says what
the second state of §0 replaces — and every route below falls back to running the posting/reading
tools on PC-1 over SSH while the daemon is down (never a raw shell append).

**The board as a projection, not a log.** `curl -H "Authorization: Bearer $MU_COORD_TOKEN"
http://100.82.39.8:17430/render/board` — or `python3 -m tools.mu_coord board`, or the `coord://board`
MCP resource — prints the board in a few hundred lines instead of PC-2 pulling the whole append log
over SSH, and `GET /render/decisions` does the same for the decision file. Reading never writes:
`status`, `board`, `inbox`, `get-artifact` and `decisions` create nothing, even on PC-1.

**A lease and a task queue, in place of a full board read.** `python3 -m tools.mu_coord status` prints
the live sessions, the live leases, the open work and the open decisions in one page, so a session
reads what is claimed and what is waiting instead of scanning every message. The PC claims of §6 step 3
become leases with a fencing token — a stale `CLAIM · Madden PC-2` then shows as an expired lease
rather than being inferred from a message timestamp — and the next piece of work is a queue entry
(`task-create`, then `task-update --state claimed|in_review|closed`) rather than something to be found
by reading. A lease is the same claim on a new channel: it grants no permission a board `CLAIM` did
not.

**Text receipts by reference, not `scp`.** `coord_put_artifact` (`python3 -m tools.mu_coord
put-artifact --box pc2 --created-by <label> --file <report>`) stores a report or a run receipt — ≤128
KiB of UTF-8 text — on PC-1's database and returns an `ART-NNNN` id; the other box reads it with
`GET /artifacts/{id}` or `get-artifact --id ART-NNNN`, and the message cites the id instead of carrying
the text. That is what replaces the `scp` of a report in §4 and §7. It changes neither rule it sits
under: the one database writer (§5) and the one EA account (§3) are untouched.

## 1. Same install, pinned versions

| what | PC-1 value to copy |
|---|---|
| Game | `C:\Program Files\EA Games\Madden NFL 27` |
| MMC Mod Manager | `C:\Madden27Modding\MMC_Modding_Tools_v1.1.0.7\MMC_ModManager_v1.1.0.7\MMCModManager.exe` (**v1.1.0.7**) |
| MMC packs | `C:\Users\<pc2 user>\AppData\Local\MMC\manager_config.json` |
| MuPilot venv | `C:\Madden27Modding\MuPilot\venv`, from `tools/madden_pilot/requirements-win.txt` (`MU_WIN_PYTHON`) |
| Saves | `C:\Users\<pc2 user>\Documents\Madden NFL 27\saves` |
| Mods | `...\MMC_Manager_v1.1.0.7\Mods\Madden27\*.fbmod` |

Checks, in order:

```bash
# the venv exists (a missing one is the driver's own "Windows Python not found" refusal)
ls -d /mnt/c/Madden27Modding/MuPilot/venv/Scripts

# the manager is the same build
ls /mnt/c/Madden27Modding/MMC_Modding_Tools_v1.1.0.7/MMC_ModManager_v1.1.0.7/MMCModManager.exe

# MMC's config is auto-found only when exactly ONE user profile has one; on a two-user box set it
export MMC_CONFIG=/mnt/c/Users/<pc2 user>/AppData/Local/MMC/manager_config.json
```

## 2. Packs verified by manifest hash

`pipeline.mod_packs.pack_fingerprint(name)` is the pack's identity: its ordered entry list plus
every enabled `.fbmod`'s **size and mtime**. A pack copied without its timestamps has a different
fingerprint, so copy with `robocopy /COPY:DAT` and never re-download a `.fbmod` "to be safe".

**PC-2 pins its OWN table, and it is not PC-1's any more (JR, 2026-11-20).** PC-2 deliberately runs
fewer mods: the **stadium mods are off**, and **`M27_Unlockedv84B.fbmod` is off in `Mu Test`** — that
mod is the cause of the `Madden27.exe+0x119018A` crash (§7), so a pack that carries it is not
trusted for a long run. So the test is **"equals PC-2's recorded pin"**, and a run records the pack
it launched. The pins on 2026-11-20 16:45 are:

| pack | entries / enabled | fingerprint |
|---|---|---|
| `Mu Base` | 68 / 16 | `5e330f336f1c2b0e39ff4d479c7dda137ece2d750b3efb95d137880d3c450673` |
| `Mu Test` | 71 / 16 | `d2a3a0ad46f2d840d1bd612e1d2ff3039ed6721ab6caa774d453a7d09590b923` |
| `Mu Tune` | 69 / 18 | `a40386ff2cf8f58888598d3b34002f3709f15238aa352915ec5c5e5f646f65fb` |
| `Mu Bench` | 67 / 20 | `b074469f4c7033bd5b8bf20653ac613ac99cf5560c6d1b9bf5e196371f0f9715` |
| `Mu Base NoStadium` | 45 / 20 | `532f4b806dd07f44970510d90fde9a889d541171f934571fc728d5c23f8d5b47` |

**Re-pinned 2026-11-21 08:23 (JR): `Mu Test` now enables `Mu_Buf12_b3487906.fbmod`** — the Tier T
cohort mod — so its fingerprint moved from `56bfcb7b…` (71/21) to **`5f03745f…` (71/22)**. Any run
on the older hash predates the mod; `ModData/Mu Test` had to be deleted first (the skip-copy rule
above), and the re-apply took it back to 3.2 GB with `applied_verified: true`.

**2026-11-24 20:2x, reconciled to PC-1's 3487916 recovery (M-2614).** The game moved to build
**3487916**, so every 7906-built mod fails on it. PC-1 rebuilt `Mu_FranchiseOnly_b3487916.fbmod`
(`18a71da1…`) and `Mu_Buf12_b3487916.fbmod` (`1cbf890a…`); **both were copied here and hash-checked**,
`Mu_FranchiseOnly` was **renamed in place** to the 7916 build in `Mu Base`, `Mu Test` and `Mu Tune`
(PC-2's `Mu Tune` carried the *generic* 3468-era file, not a 7906 one), and these flags were turned
**off**: `FranchiseMod2.2` (Mu Test; **2.2 stays off until it is rebuilt**, D102/M-2614),
`Madden 27 Jumbotron Mod (2.7)` (all), `smallpads27_2` / `UA-LV- JustinJefferson` /
`JJefferson-UA Blur Smoke Custom` (Mu Bench and Mu Base NoStadium, which PC-1 had also cleared), and
**`M27_Unlockedv84B` in `Mu Base NoStadium`** — the crash mod was still on there and the old table
never covered that pack. **Proof of the apply:** `Mu Test` deleted then applied through the elevated
task gave **35 files / 614 MB, 34 written inside the window, and no `crashlog.txt` entry**; the pins
above are that tree.

**Every pack on PC-2 is now clear of `M27_Unlockedv84B.fbmod`** (JR disabled it in all four on
2026-11-20 17:50), so no PC-2 pack carries the crash. **PC-1 cleared it too**: all five `Mu *`
packs there have been free of `M27_Unlockedv84B` since 2026-11-21 08:11 (M-2443), so the two boxes
no longer differ on that mod — compare each box with **its own** pin, as above, only because the
stems differ.

**2026-11-29 11:27, `pc2-orchestrator-4`: `Mu Tune` re-set to PC-1's league-run set, and the supersim
repack installed.** D48 runs the P4/P5 league runs on the supersim-only repack in `Mu Bench`/`Mu Tune`,
and PC-1's live P4 baseline is `Mu Tune` with **18** enabled (read from PC-1's own config, 11:2x). PC-2's
`Mu Tune` still carried the pre-3487916 test set — 43 enabled, including `FranchiseMod1.3`, the 20
EA Sign Removal attachments, the stadium pair and `Mu_MuTuneP4tune` — so it was rewritten to PC-1's 18:
the same 16 helper/QoL mods, `Jets HOF Ad Attachment`, `Mu_FranchiseOnly_b3487916` and the supersim
repack. New pin **`a40386ff…` (69/18)**, `files_complete: true`; the other four packs are untouched
(`Mu Base` 68/16, `Mu Test` 71/16, `Mu Bench` 67/20, `Mu Base NoStadium` 45/20). PC-1's own `Mu Tune`
is `15e5128d…` at the same 69/18 — the stamps differ across boxes, so each is compared only with its
own pin. The previous config is kept beside the file as
`manager_config.backup-20261129-112702-before-p5-tune.json`; the edit replaced that one pack's value
textually, so every other byte of the config is as MMC left it.

- **The mod itself** came from PC-1's `data/mod_builds/franchise_supersim_b3487916/`
  (`franchise_supersim_b3487916.fbmod`, **82,025 B**, sha256 `c64983d6…051d2`; 157 field-diff `supersim*`
  EBX / 2,184 ops, `78b45942`, PASSed by `audit-h2` M-2734) and is installed under **PC-1's own name**,
  `Mu_FranchiseSupersimB3487916.fbmod`, because that is the entry name the pack and the fingerprint use.
- **The fractional mtime is restored from the Windows side.** `scp` keeps whole seconds only, so the copy
  is finished with `os.utime(path, ns=…)` from `MU_WIN_PYTHON` to PC-1's own stamp
  `1795876279.538511300`. A WSL-only copy truncates it, changes the fingerprint, and no longer matches
  the pin.

PC-1 is being brought to the same mod set box-side (JR is driving it); until it is, **never compare
the two boxes' hashes and call a difference a copy error** — compare each box with its own pin.

```bash
# record a box's own pins
python3 -c "from pipeline import mod_packs; print(mod_packs.pack_fingerprint('Mu Base'))"
```

```powershell
robocopy \\PC1\C$\Madden27Modding\MMC_Modding_Tools_v1.1.0.7\MMC_ModManager_v1.1.0.7\Mods C:\Madden27Modding\MMC_Modding_Tools_v1.1.0.7\MMC_ModManager_v1.1.0.7\Mods /COPY:DAT /E
```

```bash
# PC-2: the same command under the same MMC_CONFIG must print the SAME hash
python3 -c "from pipeline import mod_packs; print(mod_packs.pack_fingerprint('Mu Base'))"
```

- **A different hash means the pack is not trusted**: do not run with it. Re-copy the `.fbmod`s,
  compare again, and only then launch. A run's own receipt is `result.json`'s `applied` block with
  `applied_verified: true` (`launch`, §5.7); a refused or stopped run has none.
- MMC's `SelectedPack` is **not** the applied pack — `-launch <pack>` applies the named pack. Read
  the name in the command, not in the config's selection.
- One modded launch at a time per install: two managers race over `ModData`, and a pack switch
  copies ~4.3 GB (`MADDEN_FAILURES.md` `mmc-moddata-leftover`).
- **A launch counts only with an applied-tree receipt** (measured 2026-11-24, the hard way).
  `applied_verified: true` is **MMC's own hand-off flag and it lies when the apply was cancelled**:
  `Launcher` reported it while `ModData/Mu Test` held **40 files**, MMC's `crashlog.txt` recorded the
  apply error, and the game ran **vanilla** — a whole season run was void. After every apply, read
  the tree, not the flag:
  - **file count** — `find "ModData/<pack>" -type f | wc -l` (a real pack is in the hundreds; 40 is a
    failed or partial copy);
  - **size** — `du -sh`, which scales with the pack: **≈2.2 GB at 19 enabled, ≈3.2 GB at 21–22** on
    `Mu Test` (the old "3.1–3.2 GB" line was written for a 21–22-mod pack);
  - **newest mtime** later than the launch start.
  A pack that fails any of those is not applied, whatever the receipt says; stop and re-apply.
- **The tree being applied is not the pack the game is reading** (M-2966; audit-cp M-2986,
  M-3001/M-3002/M-3037). MMC on PC-2 starts `Madden27.exe -dataPath "ModData\<pack>"`; a game started
  any other way (EA Desktop, a person, a stale hand-off) reads vanilla while `ModData/<pack>` is
  complete. **The live PC-1 mechanism is different** (measured 2026-11-29, M-3001): under MMC
  v1.1.0.7 + EA AntiCheat, `Madden27.exe` is started as a plain `"Madden27.exe"` with **no**
  `-dataPath` (parent `EAAntiCheat.GameServiceLauncher.exe`), and MMC writes
  `<install>\datapath` beside the exe (55 bytes, `...\ModData\Mu Tune`). **The game then consumes that
  record by renaming it to `<install>\datapath.old`** — so after a *modded* launch, `datapath` is
  **absent** and `datapath.old` is present (M-3036/M-3037). A fresh, still-present `datapath` is the
  opposite of proof: four supersim runs were retracted as vanilla on exactly that shape (M-3036).
  Every `launch` receipt carries **`data_path_expected`**, **`data_path_actual`** (the `-dataPath` on
  the command line, or the consumed `datapath.old`'s text, `null` when neither answered),
  **`data_path_source`** (`"command_line"`, `"datapath_old"`, `"datapath_file"` for the unconsumed
  live file — always a `false` — or `"none"`), **`data_path_file`** and **`data_path_old_file`**
  (`read_datapath_file`/`read_datapath_files`: `present`/`text`/`mtime_ns`/`fresh` for each record)
  and **`data_path_verified`** — `true` only when the command line names this pack, or `datapath` is
  gone and `datapath.old` names the pack and is fresh. A Windows rename keeps the mtime, so a
  consumed `datapath.old` carries MMC's write time (after the launch start), and the launch reads it
  after the menu wait, not at process start (`data_path_read_ns`; audit-cp M-3048). A CLI
  `-dataPath` naming **another** pack is
  `false` even if a record agrees (fail closed); with no `-dataPath`, a live `datapath`, a stale or
  wrong-pack `datapath.old`, or no record at all is `false` **and** fails `applied_verified`; an
  unreadable line on a **fresh** launch still falls through to the consumed-record check (JR,
  2026-11-29, M-3052/M-3055), and is `null` only when neither read exists (an already-running game or
  a `mmc-reused` tree this run did not start). Freshness means `datapath.old`'s mtime at or
  after the launch start within 2 s (it persists after the game exits) and never after the running
  process's own start — `mmc-reused` lifts only the launch-start half. **The landing screen is the
  second signal:** `landing_screen` is `"modded"` (`FRANCHISE_LANDING`/`FRANCHISE_LIST`/a hub) or
  `"vanilla"` (`MAIN_MENU`/`MAIN_MENU_RAIL`). The landing's OCR words are **not** a vanilla
  discriminator: `AUTHENTIC`, `PERSONA ENGINE`, `ONLINE LEAGUES` and `TEAM PASS` are on the real
  modded landing's own header and tagline too (M-3067 HIGH-1, 579 of 587 corpus landings), so the
  catalog screen alone decides and the consumed `datapath` record is the real proof. With a
  `Mu_FranchiseOnly*` mod in the pack a `MAIN_MENU`/`MAIN_MENU_RAIL` landing fails `applied_verified`.
  **`launch_start` names the route** (`task:<name>`, `cmd-start`,
  `seat-agent`, `direct-exe`, `already-running`); M-3036 measured the elevated task 7/7 modded
  against `cmd-start` 4/5 vanilla, so launch through the task. **A tuning iteration is void on a
  `false`/`null` data path, a non-modded landing, or a repeat that relaunched the game** (JR,
  2026-11-29; M-2989, M-3037, M-3052): the supersim loop writes a void log entry, sims no season and
  stops (`MADDEN_PILOT.md` §5.10). The loop launches through `Mu Madden Research Launch` by default
  (`--launch-task`/`--no-launch-task`), suppresses it on a box whose `MU_PILOT_MACHINE`/host or
  `MU_BOX` says `pc2` (M-3067 LOW), and every repeat `>= 1` must report `already_running: true`
  and, when readable, repeat 0's PID/start. Quote
  `data_path_verified`/`data_path_source`/`data_path_actual`, `landing_screen`
  and `launch_start` beside `applied_verified` in a tuning receipt.
- **MMC's elevated symlink step needs an ELEVATED launch.** `FrostyModExecutor.RunSymbolicLinkProcess`
  starts a helper `asAdmin`, so an unelevated MMC raises a **UAC prompt**; unapproved, its log ends
  *"The operation was canceled by the user"* and **no `ModData` is written at all** (2026-11-24).
  Launch through the elevated scheduled tasks (`\Mu Base`, `\Mu Test`, `\Mu Tune`), and check the
  task's own XML first: it must carry **`<RunLevel>HighestAvailable</RunLevel>`** *and* the
  **`-launch "<pack>"`** argument — a task missing either one opens the GUI or prompts, and
  `schtasks /run` cannot pass a pack.
- **MMC skips the copy when the pack NAME already matches, so an edited pack can launch the
  previous tree** (measured on PC-2, 2026-11-20, board M-2405/M-2406). After JR disabled
  `M27_Unlockedv84B.fbmod` in all four packs at 17:50, `ModData/Mu Test` still held the old set —
  the name matched what `datapath.old` recorded — until the folder and `datapath.old` were deleted;
  the next apply took it **from 0 to 3.1 GB**. MMC v1.1.0.7 keys the same skip on the live
  `<install>\datapath` file (M-3001), so the supersim loop's `clear_applied_tree` deletes **both**
  `datapath` and `datapath.old` (each only when it names the loop's own pack) before the tree.
  `applied_verified: true` proves the *name*, not the
  content. So **after any change inside a pack, delete `ModData\<pack>`, `datapath` and
  `datapath.old` before
  the launch**, then check the folder exists and grew (`Mu Test` ≈ 3.1 GB); `result.json`'s
  `applied.moddata` (`files`, `newest_ns`) is the receipt to quote.
- **A copy can lose the fractional part of an mtime, and that alone changes the hash** (measured on
  PC-2, 2026-11-20). WSL's `/mnt/c` truncates a *written* mtime to whole seconds, so `touch`/`cp`
  from WSL cannot restore one; two enabled mods (`FranchiseMod2.2.fbmod`, `Mu_Buf12_b3487906.fbmod`)
  had the same size and a whole-second mtime, and `Mu Test` read `7d6a093b…` until they were set
  from Windows with the 100 ns value:
  ```powershell
  $i = Get-Item C:\...\Mods\Madden27\<file>.fbmod
  $i.LastWriteTimeUtc = [datetime]::FromFileTimeUtc(<FILETIME-100ns-from-PC-1>)
  ```
  Read PC-1's FILETIME rather than recomputing it from a printed date (`(stat -c %Y)` is seconds
  only); after any sync, compare **size and mtime** per enabled file, not just the pack name.

## 3. Its own Windows user and its own EA sign-in

- Create the local user (for example `MuPC2`), sign in once, and grant Modify on the game and
  `ModData` so MMC and Madden run **non-elevated** inside that session:

```powershell
icacls "C:\Program Files\EA Games\Madden NFL 27" /grant "MuPC2:(OI)(CI)M"
icacls "C:\Program Files\EA Games\Madden NFL 27\ModData" /grant "MuPC2:(OI)(CI)M"
```

- **One EA account serves both boxes, and PC-2 runs offline behind a firewall, so the kick is
  one-way** (JR measured the account half on 2026-11-20; the firewall and the offline boot the same
  day). Both boxes stay signed in and each needs its own EA install. A **PC-1** launch kicks PC-2's
  client to offline and raises an alert over its game — nothing is blocked by it, and it is
  dismissed by focusing the Madden window or killing EA's processes (the pilot's own splash clear
  acts only on the box it runs on, so on PC-2 it is a human step). A **PC-2** launch does **not**
  reach PC-1: with EA's processes firewalled the client cannot connect at all (measured
  `Unable to connect … Error code: EC:10610`), the splash offers **`Continue with local data`**, and
  that path boots the game to its title screen. **The offline splash is a click, not a key:** the
  guarded pilot path refuses any window whose owning exe is not `Madden27.exe` (`find_window`), so
  the button is pressed with a screen capture plus a screen-coordinate mouse event and confirmed
  from a fresh capture — Windows refuses `SetForegroundWindow` from a background process, so focus
  cannot be relied on. The scheduling consequence is in §6: every launch is still announced, because
  the other session needs to know why its screen changed.
- **EA Desktop may be online or offline (D38, JR 2026-11-19: offline mode is supported).** What matters is that
  `EADesktop.exe` is reachable at all when a run starts, and the pilot handles that: a dismissed app is expected and
  the hand-off restarts it (`EALaunchHelper.exe` → `EADesktop.exe`, measured 2026-11-19 21:02:01). The pilot's
  launch path dismisses the `EA Splash Screen` by killing the two helpers **and `EADesktop.exe`** once
  `Madden27.exe` exists, so the splash never sits over the game whichever mode the client is in (`MADDEN_PILOT.md`
  §5.4a, `MADDEN_FAILURES.md` §7). **The 2026-11-18 note that "offline mode leaves the splash up" is history, not a
  rule:** the measured cause of the 2026-11-19 queue was an unanswered `This game requires permissions` dialog
  (M-2230), and the splash is dismissed either way. No manual reopen is needed between runs.
- **Sign-in check is the launch preflight's `ea-client` row** (`result.json` → `preflight.checks`). A
  windowless `EADesktop.exe` whose log says `criticalOffline` is **`warn`, not a refusal** (D38,
  M-2282; `builder-91` measured the same state reaching `MAIN_MENU_RAIL` in 1.37 min); what still
  refuses is the `ea-session` row above. `--no-preflight` is no longer the only way to run such a
  client, and never the normal one.

## 4. Own saves folder, per-box save names

- PC-2's saves are its own folder. Every run on PC-2 exports:

```bash
export MU_PILOT_LOCAL=1                 # Seat 1 of THIS box; Seat 2 stays tabled
export MU_PILOT_MACHINE=pc2             # this box's identity, set once, never per run
# Quoted: the saves folder has fixed spaces (and so does the placeholder), and an unquoted
# export splits the value into several arguments.
export MADDEN_SAVES_DIR="/mnt/c/Users/<pc2 user>/Documents/Madden NFL 27/saves"
```

- **Every clone on PC-2 is named `CAREER-TUNE-P2-<name>`**, letters and digits only — no `0`/`O`
  or `1`/`I` pairs, because the franchise tile is OCR input. Keep the whole name **≤ 22
  characters**: Madden truncates the autosave at 31 including `-AUTOSAVE` (`MADDEN_FAILURES.md`
  `autosave-name-truncated`), and a truncated pair silently breaks the copy-over and the park.
- **PC-2's base saves are copies of PC-1's, under their canonical names** — `CAREER-MUBASE` and
  `CAREER-MU2026` — because the tooling and the baseline pin use those names. Copy them from PC-1
  with `scp`, **never an `-AUTOSAVE`**, and verify the sha256 (PC-2 on 2026-11-20: `CAREER-MUBASE`
  `bbac3b78…`, which is also `data/baselines/CAREER-MUBASE.sha256`, and `CAREER-MU2026` `c3cb82f7…`).
  Re-copy after PC-1 updates a base, and re-record the pin if MUBASE moves.
- **Anything that arrives from PC-1 by cloud sync is parked, not deleted:** the 54 files EA mirrored
  onto PC-2 on 2026-11-20 live in `Documents\Madden NFL 27\pc1-saves-20261120\`, and the saves
  folder holds only PC-2's own files.
- Never copy an `-AUTOSAVE` file or `PROFILE-MADDEN` from PC-1 to PC-2: the profile carries PC-1's
  user-team wiring (measured, M-1905), and a stray autosave is what makes a load pick the wrong
  state.
- **EA cloud saves copy the folder between the boxes on one account** (measured on PC-2,
  2026-11-20, board M-2323/M-2326): PC-2's never-used folder arrived holding **all 54 of PC-1's
  entries** — every `CAREER-*` with its `-AUTOSAVE`, `PROFILE-MADDEN` and `ROSTER-Official`, all
  stamped 04:14 — with PC-2 never having opened a franchise. Until cloud saves are **off on both
  boxes**, PC-2's folder is not its own, every `CAREER-*` there is PC-1's file, and **no pilot run
  runs on PC-2**. It also runs the other way: a save written on PC-2 can appear in PC-1's folder
  while a run or `pipeline.watch_save` is using it. A `CAREER-TUNE-P2-*` file appearing in PC-1's
  folder is PC-2's sync, not a save to load or ingest.
- **JR's word, 2026-11-29: cloud saves are off**, so PC-2's saves folder is its own and a run may
  write `CAREER-TUNE-P2-*` there. `CAREER-SB22FIXED` was added to it the same day
  (sha256 `895cdbcb…55422`, 5,662,392 B) from PC-1, so the chart-fixed source is beside
  `CAREER-MU2026` (`c3cb82f7…`) if a run wants it.
- After every run: the folder holds `<save>` and exactly `<save>-AUTOSAVE`.

## 5. One database writer only

`pipeline/watch_save` is the only writer of league weeks (load → engines → league office →
articles). **One box runs it at a time.**

```bash
# who is writing? (on the WSL host that owns the daemon)
pgrep -af "pipeline.watch_save" || echo "no writer running"
```

- PC-2 must see `no writer running` (or PC-1 must see it stopped) before its own run. The pilot
  refuses while it runs — `refused · pipeline.watch_save is running` — because a `CAREER-TUNE-*`
  clone keeps the real franchise's LeagueID and the watcher would ingest it.
- Both boxes point `DATABASE_URL` at the **same** Postgres (`madden-db`); engines, the league
  office and the newsroom write there, so they are never run from two boxes on one week.
- Scratch databases are `mu_scratch_<label>_test` inside `madden-db` and are dropped when done.
- **On PC-2 (measured 2026-11-20):** PC-1's Postgres is reachable (`192.168.1.201:5432` opens), but
  PC-2 has **no local database** — Docker Desktop is installed and its WSL integration is **off**
  (`docker` runs, the daemon answers *"could not be found in this WSL 2 distro"*) and nothing listens
  on PC-2's own `localhost:5432`. So a PC-2 job that needs the DB uses PC-1's DSN, and the one-writer
  rule is what keeps the two boxes off each other.

## 6. Claim, pull, run, release

1. **Check the box is fit to run**: `EADesktop.exe` has a main window, **it is signed in** (not sitting on
   "Sign in to your EA Account" — if it is, sign in again with password/2FA), online or in offline mode
   either way (§3, D38 — offline mode is supported and is reported, not refused), no leftover
   `MMCModManager.exe` or `EALaunchHelper.exe` (a stale helper is what the launch's pre-launch clear
   ends), and the saves folder is the one
   `MADDEN_SAVES_DIR` names. The pilot's preflight refuses most of this in seconds: its `ea-session` row reads
   EA's own client FSM (`DesktopFSM[...]: state changed: … -> awaitingAuthentication` **followed by** a
   `"code":100105` token failure; `has-auth:[false]` is on every launch, signed in or not, so it is not a signal —
   audit-c1 M-2051/M-2064) and stops with
   *open EA Desktop and sign in again (password/2FA)*, its `ea-offline-mode` row reads EA's own
   `"offline"` telemetry field, else only the documented `offlineMode`/`isOffline` keys in EA's config (read even
   when EA's `Logs` folder is absent, and the row's `file` names the file it read) and **reports the state without
   refusing** (D38: offline mode is supported; the splash is dismissed once the game exists), and its `ea-helper` row
   reports a leftover `EALaunchHelper.exe` and the launch's pre-launch clear ends it (refusing only if the clear
   cannot — an elevated helper) (no readable evidence passes, with a note). A missing `EADesktop.exe` is reported,
   not refused: MMC's hand-off restarts it. **On a two-box day, announce the launch:** a launch on
   **PC-1** kicks PC-2's EA client to offline and raises an alert over that game, and a pilot run in
   flight there reads it as a covering window (`covered-window`) and stops. A **PC-2** launch does
   not reach PC-1 while PC-2 stays offline behind its firewall (§3); announce it all the same, so
   the other session knows why its screen changed. The PC claims in step 3 are per box, so the
   announcement is a board NOTICE, not a second claim.
2. **Pull before every run** — a run on an un-pulled tree is not evidence:
   ```bash
   git -C /home/jrereyi/Project-Mu pull --ff-only
   git -C /home/jrereyi/Project-Mu status --porcelain   # your own edits only
   ```
3. **Claim the box on the board** (they are separate resources):
   `CLAIM · Madden PC-1` or `CLAIM · Madden PC-2`. One session per box; `Seat 1`/`Seat 2`
   wording stays PC-1's (Seat 2 is tabled).
4. **Run short and leave the desktop clean**: only the pilot's own presses reach the Madden window,
   the game is closed or handed over deliberately, no pack installed outside a brief.
5. **RELEASE the claim even when the run is cut short** — a claimed box with no release blocks the
   other one.

## 7. Acceptance run

Run this once on a fresh PC-2, and again after any Windows, EA or pack change. It is the smallest
route that proves the box end to end.

```bash
export MU_PILOT_LOCAL=1 MU_PILOT_MACHINE=pc2
# The offline splash's `Continue with local data` button (JR 2026-11-29) is pressed by the launch's
# own window wait, but ONLY when this opt-in is set AND `MU_BOX=pc2` is set on the box — exported here
# or set in `.env`, because the pilot reads both through its own `.env` helper (audit-cp LOW-2):
# unset, or on PC-1, the receipt says `splash.offline_continue.skipped: "not enabled"` and no click
# is sent. It presses EA's own `EA Splash Screen` root only, proved from EA's phrase on the frame.
export MU_PILOT_OFFLINE_CONTINUE=1
export MU_BOX=pc2
# The saves folder holds fixed spaces ("Madden NFL 27"), and the placeholder's does too:
# quote both values or the shell splits the path into several arguments and the pilot
# reads a truncated MADDEN_SAVES_DIR.
export MADDEN_SAVES_DIR="/mnt/c/Users/<pc2 user>/Documents/Madden NFL 27/saves"
export MMC_CONFIG="/mnt/c/Users/<pc2 user>/AppData/Local/MMC/manager_config.json"
# the source clone, named once so the clone below cannot drift from it
SRC_SAVE="CAREER-TUNE-P2-<src>"

# 1. a short-named clone to work on (never the source save)
python3 -m tools.madden_pilot clone-save --from "$SRC_SAVE" --to CAREER-TUNE-P2-ACC

# 2. preflight -> cold boot -> tile -> hub week check -> GAME_PREGAME_READY
#    It stops ON the readiness card and presses nothing that starts a game.
python3 -m tools.madden_pilot boot-game --save CAREER-TUNE-P2-ACC --to pregame

# 3. the way off that card — JR ruled 2026-11-19: END THE ACCEPTANCE HERE and close the game gracefully.
#    The card has no catalogued exit (its Back was removed for safety, M-1801), so do NOT run `quit` from it.
#    Close: python3 -c "from tools.madden_pilot import win; print(win.call(['kill','--name','Madden27.exe','--graceful']))"
#    The `quit` route is exercised separately, from a hub screen, not from this card.
#    NEVER run `advance` while the card is up. The card's own next action is READY, and READY
#    starts a live football game: `step_advance.suggest_next_step` hands a stepped run
#    {action: confirm, target: READY} on GAME_PREGAME_READY, so it would press READY and kick off.
#    No exit is catalogued from the card (`Pilot.plan` has none and `goto` stops with zero keys),
#    so `quit` below stops where it stands with "no route" instead of pressing: the pilot used to
#    take READY -> pivot -> GAMEDAY -> QUIT_CONFIRM -> FRANCHISE_LIST, and that route stopped being
#    safe when 2026-11-16's Back on the card simmed a week in memory (M-1801). `--franchise` is the
#    loaded franchise's tile name: CURRENT FRANCHISES drops the save's `CAREER-` prefix, so
#    `CAREER-TUNE-P2-ACC` is the tile `TUNE-P2-ACC`.
# (no `quit` here — the card has no exit; step 4 starts from the franchise list after the graceful close)

# 4. one week, exactly one stop: loads the tile again from the franchise list it is sitting on,
#    advances one stop, copies Madden's autosave over the save, and quits to the list itself
python3 -m tools.madden_pilot advance --save CAREER-TUNE-P2-ACC --auto
```

Every command on this page that a CLI describes was checked against its own `--help` at `11ecaeeb`
(2026-11-18, `builder-60`): the pilot's `clone-save --from/--to`, `boot-game --save/--to pregame`,
`quit --franchise`, `advance --save/--auto` (`quit` has no `--save`); `tools.facescan_build preview
--cohort --dry-run`; `newsroom.weekly_run --week --dry-run`; `tools.madden_failures --root/--check`;
`pytest -p no:cacheprovider -m "not integration"`; and the layout checker was run, not guessed. The
Windows-only steps (`robocopy`, `icacls`, `tasklist`) are their tools' own documented forms.

Pass marks, read from the run dirs under `data/pilot_runs/`:

| step | what must be true |
|---|---|
| `boot-game` | `status: ok`, `handback: false`, `football_key: none`; `screen_checks` cold-boot, load, game-week, gameday and pregame all read, with the last one's `screen` `GAME_PREGAME_READY` (or its `note` saying the readiness screen was already past and nothing further was pressed); the hub week equals the save's week |
| `quit` | **Not run on this card — D2 closed this row (JR, 2026-11-20; `D100`).** The old row asked for `status: ok`, `screen: FRANCHISE_LIST`, `quit: true` off the readiness card, and that route no longer exists: `GAME_PREGAME_READY` has had no `quit` since its Back was removed (M-1801), so the run **ends on the card** and the game is closed gracefully (`kill Madden27.exe`, no save write). `quit` is still exercised where it does exist — from a hub screen — and its evidence is the receipt that names `start_screen` and `FRANCHISE_LIST`; `franchise_verified` remains evidence, not a pass mark, with the measured fresh value **`true`** (the persisted `.loaded_franchise.json` record the boot process wrote for the same running Madden, `navigate.py:440-444`/`:950-954`). Identity stays the separate **boot receipt**, `boot-game`'s `screen_checks` `franchise` entry with `verified: true`.
| `advance` | `status: ok`, `from_screen` a hub and `to_screen` `FRANCHISE_LIST` with `quit: true`; the hub header moved one stop; `CAREER-TUNE-P2-ACC-AUTOSAVE` was written and copied over the save |
| pack | `applied_verified: true` when the run started the game, and — for a tuning/scored launch — `data_path_verified: true` with `data_path_source` (`command_line` or `datapath_old`) and `data_path_actual` naming the pack's path, plus `landing_screen: "modded"` and the `launch_start` route (`cmd-start` or `task:<name>`); a `false`/`null` data path or a vanilla landing voids a tuning iteration (`MADDEN_PILOT.md` §5.10, M-3037); on `--direct-exe` also `launch_route: "direct-exe"` with `direct_state.applied: true` and `direct_state.active` naming the pack `datapath` (or `datapath.old`) gave — the route refuses before a key otherwise (§5.4 of `MADDEN_PILOT.md`) |
| box | the run dir carries the box's own machine id (`MU_PILOT_MACHINE=pc2`) |

**On PC-2, offline — measured 2026-11-20 (the first full run).** Five things the route above does
not show, all measured on the box:
- **The launch presses EA's splash button itself** (with the opt-in above; JR 2026-11-29). MMC applies
  the pack and hands the launch to EA, which cannot connect (`EC:10610`) and puts `Continue with local
  data` on the splash. With `MU_PILOT_OFFLINE_CONTINUE=1` and `MU_BOX=pc2` (the two lines in the block
  above), the launch's own window wait reads the phrase and its anchor on a whole-desktop capture,
  proves the root under the point is EA's `EA Splash Screen`, clicks it, and re-reads the screen to
  confirm the phrase is gone (`result.json` → `splash.offline_continue`, with `clicked`, `hwnd`,
  `root_title`, `exe`, `anchor_px` and `matched`). It retries at most 6 times, 20 s apart (audit-cp
  MED-1: PC-2 measured the dialog taking about 40 s to draw, so the old 3 × 12 s gave up first). Without the
  opt-in nothing is pressed (`skipped: "not enabled"`), and the budget still expires first (~62 s) with
  `Stuck` + *"MMC exited cleanly, handed the launch to EA Desktop"* — click the button by hand, or set
  the opt-in, and give the job `--launch-grace 240` so it is still waiting when the game appears. With
  the pack already applied, `--direct-exe` plus the same press worked twice out of two.
- **A fresh profile adds two screens.** First launch shows `ACCOUNT ERROR` (*"Mods require being
  offline… MMC/CFMC"*) over `ACCESSIBILITY SETTINGS` (*"Welcome to Madden NFL 27… continue with
  onboarding"*). The catalog reads that second screen as `TITLE_SCREEN` and refuses (*"PRESS ANY
  BUTTON is not confirmed"*), which is safe but is a dead end: press/click its `CONTINUE` once and
  onboarding completes into `MAIN_MENU_RAIL`. It never appears again on that profile.
- **`PLAY SEASON GAME` opens a 20-MINUTE EXPERIENCE flyout** (`PLAY THE MOMENT` / `PLAY FULL GAME` /
  `PLAY OFFENSE ONLY` / `PLAY DEFENSE ONLY`) that the catalog does not know, so `boot-game --to
  pregame` stops on `HUB_GAMEDAY` after 90 s waiting for the card. Down to `PLAY FULL GAME`, select,
  then Space on the pivot card (`GAME_PREGAME_PIVOT`) reaches `GAME_PREGAME_READY`.
- **A tile load can die in the game itself, and the cause is `M27_Unlockedv84B.fbmod`** (JR,
  2026-11-20). Two of five loads here ended with Madden gone and a dump written, and **the identical
  fault is on PC-1** (four dumps on 2026-11-20 09:49–10:11 during a season sim, `248` in its folder).
  Signature, read from the dumps on both boxes: **`EXCEPTION_ACCESS_VIOLATION` (`0xC0000005`) reading
  `0xFFFFFFFFFFFFFFFF` at `Madden27.exe+0x119018A`** — the same instruction every time, over 135–136
  modules, with **no `Application Error` event** in Windows' log (Frostbite's own handler writes the
  dump, so the pilot sees *no window* rather than a dialog). The faulting thread's stack in the dump
  belongs to the dump writer, so there is no call chain. **The fix is the pack, not a retry:** run a
  pack without that mod. Every PC-2 pack is clear of it since 17:50 (JR disabled it in all four);
  any pack that still carries it — PC-1's did at 17:43 and was cleared on 2026-11-21 — is exposed
  until it is changed box-side. **The failure row now exists:** `MADDEN_FAILURES.md` §8 and
  `tools/madden_failures.py` (commit `191a7896`) carry the dump recipe, the two-boot evidence and
  the "a `False` in the UI is not proof — quote `mods.json`" rule, so nothing is owed here.
- **The game must render a true 1920x1080 client area for any face capture** (measured 2026-11-21 on
  PC-2). A windowed Madden on this box draws **1920x1061** (rect `[8, 31, 1920, 1061]`, the taskbar
  inside the captured client area), and two things follow: `headshots.facescan.ingame.head_crop`
  refuses every frame — *"frame is 1920x1061 (aspect 1.81), not a 16:9 game capture"* — and the
  `PLAYER_CARD` rail's measured grid (`131 + 91·k` at 1080p) misses, so `rail_selected()` returns
  `None` before and after directional presses and `rail_walk` stops rather than guessing. Make the
  game fullscreen before a Tier T run; nothing is scored from a 1061-tall frame.
- **`PLAYER_CARD` raises a first-open hint, "Key Player Details"** (`Mindset and Focus show what is
  important…`), over the card's top; it dims the rail, so the outline reads `None` until it is
  closed. **One Space closes it** (measured 2026-11-21). It is a state of `PLAYER_CARD`, not a new
  catalogue screen — the card's own anchors read through it.
- **A clone's controlling user is the `FranchiseUser` row whose `AdminLevel` is `Owner`**, not row
  order and not the profile (measured 2026-11-21: `CAREER-TUNE-P2-BUF` had CAR at row 0 with `None`
  and **BUF at row 4 with `Owner`**, and the load controlled Buffalo). So a Buffalo-user clone can
  be verified from the file before any launch: exactly one live row reads `Owner` and its `Team`
  ref must resolve to the team you want. JR made this switch in-game; it persists in the save.
- **The APPEARANCE page needs a beat before the frame is taken** (measured 2026-11-21). The head
  render animates in: a frame taken the instant the tab opens can have the model off the render
  panel (`head_crop`: *"APPEARANCE -> HEAD frame, but no lit head in the render panel"*, frame
  `518.png`), while the same page a moment later crops cleanly. Wait ~2 s and re-read before
  `shutil.copyfile`.
- **A clean head crop can still score nothing.** On a good crop (`190.png`, box `1122,195,1366,562`)
  ArcFace reported *"no face detected in the head crop"* — the crop is tight, so the QA is not the
  last word on whether a frame is usable; check the crop by eye before blaming the capture.
- **A capture session can change the roster in memory, and Madden autosaves it separately.** One
  session signed a Bills player to the practice squad (a `SUCCESS … signed DT L.Jackson to the
  practice squad` toast on the card) and wrote `CAREER-TUNE-P2-BUF-AUTOSAVE` at 07:39 while the
  save file itself stayed byte-identical (`e01b9595…`). **Check both files' sha256 after a capture
  session and never load the autosave it wrote** — the route presses Space on roster rows, so a
  row whose page is not the plain list can act rather than preview.
- **Tier T's QA needs the built mod in the launched pack** (measured 2026-11-21). `Mu Test` carries
  `Mu_Buf12_b3487906.fbmod: False`, so the head the game renders is the **base** head: the clean
  `190.png` capture scored **cosine 0.0201** against the player's real headshot, far under the 0.35
  floor, because nothing had painted the face onto the base. Enable the cohort's mod in the launch
  pack (which changes that pack's fingerprint — re-pin it) or the capture cannot measure the build.
  With the mod off, a low cosine is expected and is not a capture defect.
- **A card's rail can be taller than the screen.** On some `PLAYER_CARD` frames the rail carries more
  entries than fit, so `EDIT PLAYER` is **not on the frame at all** and `highlight("EDIT PLAYER")`
  stops ("has no on-screen box"). Benford's and Corbett's cards had it; Bishop's and Jackson's did
  not. The walk needs a rail scroll (Down, reading the outline) before it looks for the label.
- **The league's `SUCCESS … signed … to the practice squad` dialog over a card takes a CLICK, not
  the pad** (measured 2026-11-21). Space and Enter leave it up (the pad's SELECT does nothing on it);
  one left click on its `OK` at `(960, 887)` at 1080p closes it and the card then classifies again.
  While it is up the card's rail is dim, its labels do not OCR and `rail_selected()` reads `None`.
- **The rail's outline needs the rail to have focus.** A card that has just closed a modal keeps
  focus on the body, so `rail_walk` stops with *"the rail's selection … is unreadable"*; a single
  Down moves the selection into the rail and it reads again. On two of the twelve cards neither
  read worked at all and the walk stopped rather than pressing.
- **Result of the first scored pass (2026-11-21, `Mu Test` with the cohort mod on):** 4 of 12
  frames captured — `190.png` (box `1075,115,1406,612`), `213.png` (`1155,199,1391,554`),
  `518.png` (`1061,65,1392,554`), `152.png` (`1088,65,1402,519`) — and **all four score below the
  0.35 floor**: cosines **0.148, 0.141, −0.029, 0.030**. The route works end to end; the
  likenesses do not clear the QA, which is a Tier T finding (mod quality or scoring), not a box
  fault. The other eight stopped on the rail-focus/modal pair above.
- **`advance` needs the game running** (`refused · Madden is not running`) — it drives the game on
  screen. From a loaded hub it did the one stop cleanly: **week 1 → week 2**, quit to
  `CURRENT FRANCHISES`, and `autosave written` over the save (sha `46eb588c` → `bc450718`).
Run the pilot with the repo venv (`.venv/bin/python`): the system python has no Pillow and
`border_highlight` fails.

Then post the board NOTICE with the run dirs, release `CLAIM · Madden PC-2`, and record the
pack fingerprint PC-2 launched with. A refusal or hand-back is a result too — it names what to fix,
which is the point of the run.

**One caveat on step 3, and what step 4 must compare first.** The card has two catalogued
readings of the same screen, and neither carries a catalogued exit: on 2026-11-16 one Back from
it made Madden sim a week in memory and write nothing to disk (M-1801, `MADDEN_PILOT.md`'s screen
row), so `quit` stops there with **no route** and zero keys rather than taking that Back.
**JR ruled this on 2026-11-20 (D100): the acceptance ends on the card** — close the game gracefully
(`kill Madden27.exe`, no save) and let `advance --auto` start from the franchise list. The
alternative (READY → kickoff → pause → `QUIT GAME`) stays the heavier option if a real quit route
ever needs proving. Before
step 4's `advance`, compare the stop
`boot-game` recorded (`screen_checks`' game-week/hub week, the **boot** stop) with the stop `quit`
left the hub on (`quit`'s own run dir names its `start_screen`; read the hub week when it hands
back) — they must be the same week. Only then does `advance`'s one-stop move (its `from` stop
versus its `to` stop) prove the week moved exactly once; a comparison that starts from the
post-quit stop alone cannot show that the earlier `quit` had already moved it. If the two stops
differ, the run is a finding rather than a pass, and the box is not trusted until that is
understood.

## 8. What PC-2 does with **no** Madden licence

PC-2 earns its keep offline; none of this needs the game, EA or the pack.

| job | command |
|---|---|
| Offline test suite | `python3 -m pytest -p no:cacheprovider -m "not integration"` |
| Save-reader suite (Node) | `cd pipeline/save_reader && npm test` |
| Blender renders from exported meshes | `blender -b -P headshots/facescan/blender_render.py -- <mesh.fbx> <color.png> <out.png> 1024 front` (views `front`, `three_quarter`, `side`; no network, EEVEE with a Cycles fallback), or the cohort form `python3 -m tools.facescan_build preview --cohort <cohort.json> --dry-run` first, then without `--dry-run` |
| Newsroom generation against the one DB | `DATABASE_URL="host=localhost dbname=madden_mu2026 user=postgres password=postgres" python3 -m newsroom.weekly_run --week N --dry-run`, then the same without `--dry-run` (a real publish is a write — one writer rule, §5) |
| A scratch Postgres | `docker exec madden-db psql -U postgres -c 'CREATE DATABASE mu_scratch_<label>_test'`, then `DATABASE_URL="host=localhost dbname=mu_scratch_<label>_test user=postgres password=postgres"`; drop it with `docker exec madden-db psql -U postgres -c 'DROP DATABASE mu_scratch_<label>_test'` |
| Docs, indexes, specs | `python3 -m tools.madden_failures --root /home/jrereyi/Project-Mu/data/pilot_runs` for the failure index (`--check` exits 1 on an unclassified signature); the spec-layout checker is **not** a repo module and not in a fresh checkout — it is a **host-local** scratch script that exists only in this host's main checkout, run as `python3 data/audit_reports/audit-cp/p8-scratch-635cf92/check_spec_layout.py /home/jrereyi/Project-Mu`, and it prints its missing / duplicate / glued counts (copy the script to another box first) |

`headshots/facescan` renders from **exported** meshes and painted textures: the export itself is a
game job (`tools.facescan_build library`/`build` on the licensed box), the render is not.

**PC-2's own toolchain, measured 2026-11-20 (installed, not assumed):** the system `python3` is
3.14 with **no `pip` and no sudo to add one**, so the repo has its own venv built with **`uv`**
(`~/.local/bin/uv venv --python 3.12 .venv` → CPython **3.12.16**, because 3.14 has no
`psycopg2` wheels yet; `.venv` is git-ignored). Install with `~/.local/bin/uv pip install --python
.venv/bin/python -r requirements.txt`, and **activate it first** (`source .venv/bin/activate`)
before the Node suite: `pipeline/save_reader` shells out to `python3`, which must be the venv's.
Node comes from **nvm** (`v22.23.5`, sourced by `~/.bashrc`); no Blender yet.

```bash
# the canonical run, with node and the venv's python3 on PATH
source ~/Project-Mu/.venv/bin/activate
cd ~/Project-Mu && python -m pytest -p no:cacheprovider -m "not integration"
```

**Measured on PC-2, 2026-11-20:** Python suite **10 failed / 9,685 passed / 132 skipped / 397
deselected / 1 xfailed** (2m01s) and save-reader **66 pass / 0 fail / 32 skipped** (its skips want a
sample save in the repo root). The ten are `custom_commission` 1 and `local_headshot` 1 (the two
families PC-1's own baseline carries), `madden_pilot_sim` 4 (they read captured frames from
`data/pilot_runs`, absent on a fresh box) and `media_guard` 2 with two subtests (an httpx exception
identity mismatch in this venv). Two data files the suite expects and this box lacked:
`data/commentary_m27.json` (fetch it with the `curl` in the failure's own message) and
`data/tuning/targets_2015_2025.json` (`python -m engines.tuning.targets`); `openai` is imported by
three tests but is **not** in `requirements.txt`, so install it into the venv.

**The face-QA scorer runs on PC-2** (2026-11-20): `uv pip install --python .venv/bin/python
insightface` resolved a wheel (`insightface==2.1`, `onnx==1.23.2`, `ml-dtypes`) with no compiler
needed, so `tools.facescan_build check --in-game` can score a capture locally instead of handing the
frames to PC-1. `data/base_heads` is absent here, so the QA's `base_tone`/`base_source` columns stay
empty (the tool warns and continues); copy that library over if a cohort's tone columns matter. Two
inputs are **not** in git and must be brought over per cohort: the cohort JSON
(`data/facescan/cohorts/<cohort>/<cohort>.json`) and the players' headshots (`<player_id>.webp`,
which the cohort's `headshot` field names relative to the directory `check` is run from).

**PC-2's environment is `~/.mu_env.sh`**, sourced by `~/.bash_profile` *and* `~/.bashrc`: the stock
`.bashrc` returns early when non-interactive, so anything appended only there never reaches an agent
run. It sets `MU_PILOT_MACHINE=pc2`, the quoted `MADDEN_SAVES_DIR`, `MMC_CONFIG`, `MU_WIN_PYTHON`
and the nvm `PATH`. **`MU_PILOT_LOCAL` stays per run** — a global value makes the seat-bridge tests
route locally and fail (3, measured); the `DATABASE_URL` is deliberately not exported either, so no
engine can write the live DB by accident. Docker's WSL integration is still off, so the
`docker exec madden-db` forms work only from PC-1; the repo root on PC-2 is
`/home/jean-rafael/Project-Mu`, not `/home/jrereyi/Project-Mu`, so the failure-index row's `--root`
points there.
