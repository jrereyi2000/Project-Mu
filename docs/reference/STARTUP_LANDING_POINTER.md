# Madden 27 startup landing: what decides where the game lands, and the last-save pointer

Status: DESK + PC READ-ONLY ATTACH, 2026-12-18, session `seamless-boot`
(deepseek-v4.1-flash). Task 3 of the seamless-boot brief: find what the game reads and keeps
at boot to decide where it lands — a startup save, a last-save pointer, a state enum — checking
the `datapath` boot-file mechanism and its neighbours first. External read-only attach only
(Cheat Engine / Windows-Python `ReadProcessMemory` via `VirtualQueryEx`); no injection, no
process attach that writes, no memory write. The only write, if a pointer is found, is the
pointer between launches, with a backup and a browser restore.

Related: [`SEAMLESS_BOOT_PREWARM.md`](SEAMLESS_BOOT_PREWARM.md),
[`MADDEN_PILOT.md`](MADDEN_PILOT.md) §5.10 (`datapath`/`datapath.old` and the landing signal),
[`MADDEN_MEMORY_HOOKS_RESEARCH.md`](MADDEN_MEMORY_HOOKS_RESEARCH.md) §5.4/§5.5/§12.

## 0. Result summary

**A startup pointer exists and was proven between launches.** At boot the game reads two files
that decide where it lands: (a) `<install>\datapath` → consumed to `datapath.old`, which picks
the applied `ModData\<pack>` (already proven by the pilot's `data_path_verified`), and (b)
`PROFILE-MADDEN` in the saves folder, whose decompressed Blaze TDF top-level field `RGGT` holds
the recent-franchise list; **the first `RGGT` entry's strings (`RGNI` save name and `RGST`
pipe-delimited summary) are the `FRANCHISE_LANDING` "LAST PLAYED"/"CONTINUE" card's target**
(the last-save pointer). Editing that first entry's strings to same-length markers between
launches made the landing OCR change from `WEEK 3 VS JAGUARS / CAREER-TUNE-ADVMEM-AUTOSAVE` to
`WEEK 3 VS RAIDERS / CAREER-TUNE-PRWARM-AUTOSAVE`; the game loaded and wrote the edited
profile back preserving the strings; the pre-edit profile backup was restored byte-for-byte
(`sha256 d47ca0a9…`). All memory work was read-only; the only write was that pointer between
launches, restored afterwards. No fixed address is reported: the signature is the `RGGT` list
structure in `PROFILE-MADDEN` (and the same strings resident in the game's heap at landing).

## 1. Mechanism checked first: `datapath` (a proven boot-time file)

- MMC writes `<install>\datapath`; `Madden27.exe`'s `dpapi.dll` reads it during boot and renames
  it to `<install>\datapath.old` (the consumption proof already documented in
  `MADDEN_PILOT.md` §5.10: `data_path_source: datapath_old`, `data_path_verified: true` on
  fresh MMC launches). On the PC-1 install `/mnt/c/Program Files/EA Games/Madden NFL 27/` the
  consumed twin `datapath.old` currently reads
  `C:\Program Files\EA Games\Madden NFL 27\ModData\Mu Test` (55 bytes, mtime 2026-12-17 18:45,
  2026-12-17_184519_launch receipt). That proves the game consumes a boot-time file that picks
  the applied **ModData pack**, not a save.
- Its neighbours in the same directory: `Madden27.exe`, `__Installer/`, `Data/`, `Support/`,
  `shader_cache/`, `x64/`, the DLLs; no other boot-pointer file sits beside it. In the user data
  folder `C:\Users\jrere\Documents\Madden NFL 27\` the files are `UserSettings.dat` (144 bytes,
  mtime 2026-11-01, unchanged across the Dec-17 launches), `filesystemcache/` (empty),
  `twinkle/` (Photon/temp, empty), `save_backups/` (empty), `saves-archive/`, `PC2 Saves/`,
  `CrashDumps/`, and `saves/`. Under `AppData\Local\Madden NFL 27\` only `cache/` exists
  (`6803938.PcDx12`, `cache.manifest`, `gpustats.dat`; gpustats written at boot, a D3D shader
  cache). So the only candidate for a *landing* pointer outside the pack is in `saves/`.

## 2. The landing pointer: `PROFILE-MADDEN` (desk decode)

`C:\Users\jrere\Documents\Madden NFL 27\saves\PROFILE-MADDEN` is an `FBCHUNKS` container with a
zlib stream starting at offset `0x46` (70): `FBCHUNKS`, version/size fields, the 2026-12-17
18:46:23 write time at `0x16` (six `<6H` year, month, day, hour, minute, second), the profile
type string `Madden-27-RL6-9300523` at `0x22`, the uncompressed length `0x2c71` = 11377 at
`0x3e`, then a zlib stream (compressed length 4137 at the 2026-12-17 snapshot) and zero fill to
the file's 87,702-byte slot. The decompressed payload parses with the Blaze TDF reader in
`pipeline/ingame_resume.py` (tag = 3 bytes of four 6-bit characters, type byte, value) as
sequential top-level fields from offset 0:

`AURL` (map, 57), `CPAU`, `CTUI` (168), `DSFS`, `GOPN`, `LATC`, `PCCH`, `PCDH`, `PCOH`,
`PURL` (11), **`RGGT` (list of 11 recent-franchise entries)**, `SOPN`, `TOPN`, `UACT`, `UIFO`,
`UOPN`, `UPSL`, `USTA` — ending exactly at byte 11377.

Each `RGGT` entry is a struct of:

| tag | meaning (measured from the data) |
|---|---|
| `RGDD` | league/franchise id string, e.g. `1287775425` |
| `RGGM` | 1 |
| `RGNI` | the save name, e.g. `CAREER-TUNE-HOTSWP-AUTOSAVE` |
| `RGOR` | order/index: 0, 1, 2 … 10 in list order (the first entry is 0) |
| `RGPP` | 63 |
| `RGST` | pipe-delimited display/status string: `CAREER-TUNE-HOTSWP-AUTOSAVE\|1287775425\|Panthers\|Bears\|Dave\|Canales\|Week\|1\|1\|20\|0\|0\|546308113` |

The 2026-12-17 profile lists 11 stale entries (including `CAREER-TUNE-HOTSWP-AUTOSAVE`, whose
save file has since been removed from `saves/`), all Panthers, in `RGOR` order 0..10. The
`FRANCHISE_LANDING` screen OCR in `data/pilot_runs/2026-12-17_184519_launch/steps/0005_FRANCHISE_LANDING.json`
reads exactly that first entry: `Panthers (0-0)`, `WEEK1VS BEARS`, `Dave Canales`,
`CAREER-TUNE-HOTSWP-AUTOSAVE` under `LAST PLAYED`/`CONTINUE`. That matches `RGGT[0]`'s `RGST`
fields and `RGNI`, and is independent of the saves currently on disk (HOTSWP's file is gone).
`MADDEN_COACH_RECORDS.md` already records that Madden's in-game team switch persists in
`PROFILE-MADDEN` separately from the save. So the landing card's CONTINUE target is a pointer in
this profile blob, not a scan of the saves folder.

Pointer **signature** (not an address): in the decompressed profile TDF, under top-level field
`RGGT`, the struct carrying the lowest `RGOR` (0) — its `RGNI` string (one-byte type 1, varint
length including NUL, ASCII save name) and its `RGST` string (the `|`-delimited summary) are what
the landing draws. A game in memory that has read the profile will hold the same `RGNI`/`RGST`
strings (see §4).

## 3. PC proof between launches (PC-1, 2026-12-18)

1. **Backup.** Copied `saves/PROFILE-MADDEN` to scratch and recorded sha256
   (`fcd2a4a9…` then `d47ca0a9…` after a rehearsal boot's normal timestamp update); no production
   save was touched. Madden not running while editing.
2. **First test — reorder `RGOR` values only (did not change the card).** Swapped the `RGOR`
   bytes 0↔1 in the decompressed payload, re-deflated with a fitting zlib candidate into the
   same `0x46` slot (zero-fill to old stream end, header untouched, round-trip verified). After
   the launch the landing OCR still showed `CAREER-TUNE-ADVMEM-AUTOSAVE` / `WEEK 3 VS JAGUARS`,
   and the game rewrote `PROFILE-MADDEN` at 00:48:05 normalising `RGOR` back to list order
   `0,1,2…`. So `RGOR` is a derived order index, not the selection key; **the pointer is the
   first element of the `RGGT` array and its strings**.
3. **Second test — edit the first `RGGT` entry's strings (proven).** Replaced `ADVMEM` with
   `PRWARM` (6→6 chars) in the first entry's `RGNI` and `RGST`, and its opponent `Jaguars` with
   `Raiders` (7→7); recompressed the TDF payload into the same FBCHUNKS slot (new stream 4138
   bytes ≤ old 4148; zero-filled; round-trip checked; `sha256 d7052cc5…`). Launched through MMC
   (`launch --pack "Mu Base"`, run `data/pilot_runs/2026-12-18_0050_seamless_pointer_markfirst`,
   00:53:38, `status: ok`, `screen: FRANCHISE_LANDING`). `steps/0005_FRANCHISE_LANDING.json`
   OCR now reads:
   `PANTHerSs (0-2)` / **`WEEK 3 VS RAIDERS`** / `Dave Canales` / **`CAREER-TUNE-PRWARM-AUTOSAVE`**
   under `LAST PLAYED` / `CONTINUE` (was `WEEK 3 VS JAGUARS / CAREER-TUNE-ADVMEM-AUTOSAVE`).
   The game rewrote `PROFILE-MADDEN` at 00:54:42 with the edited strings preserved (the first
   entry is still `PRWARM`/`Raiders`, `RGOR 0`). This is the pointer proof, reported as a
   **signature**: top-level TDF field `RGGT` (tag bytes `ca 7b ...` computed by the TDF tag
   encoder; the field is a list of 11 structs) whose first struct carries `RGNI` (tag `ca 7b
   a9`, type 1 string: save name, NUL-terminated) and `RGST` (`ca 7c f4`, type 1 string:
   `save|league|team|opponent|coach|phase|...`), with `RGDD`, `RGGM`, `RGOR`, `RGPP`. No fixed
   address is relied on.
4. **Restore.** Killed `Madden27.exe` (our own process), copied the pre-edit backup back to
   `saves/PROFILE-MADDEN`, verified sha256 `d47ca0a9…` byte-for-byte. The scratch clone
   `CAREER-TUNE-PREWARM` (+ its `-AUTOSAVE`) was removed; `manager_config.json` stayed sha
   `401dec80…`.

## 4. Read-only memory attach at boot (PC-1, 2026-12-18)

**Method.** Windows-Python `ctypes` (no Cheat Engine attach, no injection, no write):
`OpenProcess(PROCESS_VM_READ|PROCESS_QUERY_INFORMATION)`, address-space walk with
`VirtualQueryEx`, resident-page filter with `QueryWorkingSetEx`
(`PSAPI_WORKING_SET_EX_INFORMATION` 16 bytes on x64; Valid = bit 0), then `ReadProcessMemory`
of resident contiguous page runs (1 MiB chunks) and `bytes.find` for ASCII/UTF-16LE patterns.
First attempt without the working-set filter stalled scanning 9.7 GB of committed private
memory (only 2.2 GB resident working set at landing); the resident filter scans 6,231.6 MB in
65.45 s. Scripts are in scratch `C:\Madden27Modding\MuPilot\seamless\` (`mem_scan.py`,
`mem_scan_fast.py`, `mem_loop_fast.py`, `watch_dirs.py`).

**Snapshots during the 00:53:38 launch (`run3/mem/mem_00..02.json`):**

| snapshot | when | MB scanned | `CAREER-` | `PROFILE-MADDEN` | `datapath` | `ModData` | `UserSettings` | `LAST PLAYED` | `PRWARM` |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `mem_00` | t=29.6 s (process not started / first seen) | 0.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| `mem_01` | t=44.6 s (early boot, 36 MB resident) | 36.0 | 0 | 0 | 7 | 36 | 128 | 0 | 0 |
| `mem_02` | t=59.7–125.1 s (landing reached; 6,231.6 MB resident) | 6,231.6 | **111** | **13** | 7 | 49 | 100 | **1** | **7** |

- Early boot already holds the `datapath` strings (7) and `ModData` paths (49 at landing),
  including UTF-16 `...Madden NFL 27\ModData\Mu Base\Data\Win32\globals.toc` and
  `...\ModData\Mu Base\Patch\layout.toc` — the consumed boot-time pack record in memory.
- At landing the process holds the profile path strings
  `/user/profile/saves/PROFILE-MADDEN.ATA_profile` and
  `...Madden NFL 27\saves\PROFILE-MADDEN`, the `LAST PLAYED` word, 111 `CAREER-` strings and 7
  `PRWARM` strings, including the full edited `RGST` value
  `CAREER-TUNE-PRWARM-AUTOSAVE|1287775425|Panthers|Raiders|Dave|Canales|Week|3|2|20|0|2|546308113`
  and the `RGNI` name `CAREER-TUNE-PRWARM-AUTOSAVE` (ASCII, width 1). The sibling recent entries
  (`ADVLOG`, `HOTSWP`, `FATWINDC`, …) are held beside it, so the whole `RGGT` list is resident
  when the landing draws its CONTINUE card.
- **File watch around a boot (`run1/watch.json`, 420 s):** `UserSettings.dat` never changed
  (not the pointer); `saves/PROFILE-MADDEN` was written at landing (+78 s and again +1 s, mtime
  00:43:18/19) and later on exit/next boot; `datapath.old` was rewritten by MMC/consumed at +41 s;
  `cache/gpustats.dat` was touched at +59 s; no save file was changed by merely booting to the
  landing. So the only landing-pointer file written at boot is `PROFILE-MADDEN`, and
  `UserSettings.dat` is just settings.

## 5. What the last mile would cost if no pointer existed (and what is left here)

Not needed: the pointer was proven. For the record, had no pointer existed, the last mile would
have been a per-build memory signature or a launcher shim to force the target save; here the
production path still needs no memory write. The prewarm's own save load uses the existing
CREATE/LOAD tile route (not CONTINUE, which the pilot deliberately never confirms), so the
proven pointer is the landing-card/last-played state a future feature could read or set in
`PROFILE-MADDEN`; any such writer should re-deflate into the same `FBCHUNKS` slot, preserve
the uncompressed length/header, and keep the pointer's `RGGT[0]` strings in sync (and still never
require a fixed memory address).
