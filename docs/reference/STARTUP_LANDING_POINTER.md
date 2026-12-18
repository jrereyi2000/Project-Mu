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

_(final verdict and evidence are filled in after the PC run; desk findings below.)_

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

## 3. PC proof between launches

_(filled in from the PC run: backup, surgical `RGOR` swap / label edit, recompress, launch OCR,
restore and verify.)_

## 4. Read-only memory attach at boot

_(filled in from the PC run: method, snapshots at landing, strings found.)_

## 5. If no pointer had existed: the last mile

_(filled in: negative result and what the last mile would cost; the PC verdict is in §0.)_
