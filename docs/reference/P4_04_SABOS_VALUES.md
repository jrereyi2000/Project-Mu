# Reading an applied mod's real values — P4-04 and the supersim assets

**What this records.** The installed `Mu Base` pack applies Sabos FranchiseMod 1.3, which replaces most of
Madden 27's supersim data, so `MmcHarness ebx-dump` (which reads the game's own `Data\`) returns **vanilla**
values that are not running (`M-1000`, `p4-03-ebx`). This document is the read-only flow that gets the
**applied** values out of the pack without opening the editor, and the receipt that it was done on
2026-11-13: **157 of the 190 `Football/Attribsys/data/supersim*` assets differ from vanilla and 33 are
byte-identical**, measured by decoding both sides and comparing bytes.

The values are in `data/p4/` (git-ignored): `sabos_supersim_read.json` (all 190 assets, every field that
differs, Sabos beside vanilla), `P4-04_SABOS_VALUE_TABLE.md` (the readable table) and `space.json`
(P4-04's proposed starting values, `start` = Sabos). The harness source and scripts that produced them are
copied there too.

## 1. Why the obvious attempts fail, and what is true of the pack

- `ebx-dump` against `C:\Program Files\EA Games\Madden NFL 27\Data\` is vanilla: the pack is applied at
  runtime from `…\Madden NFL 27\ModData\Mu Base\Data` (4.3 GB), which the game reads because
  `datapath.old` names it.
- Pointing the harness at `…\ModData\Mu Base` with `MU_MADDEN_GAME_DIR` does load its file system, then
  fails `NullReferenceException` in `AssetManager.Initialize`: that step loads the **editor's**
  `Caches\madden27.cache`, an index of the vanilla layout, against a pack whose `layout.toc` has 597 more
  EBX entries. The cache is the mismatch, not the pack.
- The pack's `Data\win32\*.toc` are rewritten; 17 files are symlinks back to the vanilla install, and
  `win32\superbundlelayout\football_installpackage_lcu\cas_02.cas` is a **real 100,888-byte pack file**
  (2026-11-12 05:26) where vanilla has its own. That is where the replaced supersim records live.
- All 400 FranchiseMod1.3 payloads inside the `.fbmod` are `FMENC001` ciphertext. **None of it is
  decrypted here, and nothing in this flow touches the `.fbmod`.** The pack was already applied by MMC Mod
  Manager (JR, 2026-11-12 05:28); this flow only reads the result, exactly as
  `MOD_APPLIED_ASSET_RECOVERY.md` §3–§4 describes.

## 2. The flow, with every command and its output

The private harness is a copy of `tools/mmc_harness/MmcHarness.cs` plus the metadata-only boot from
`MOD_APPLIED_ASSET_RECOVERY.md`'s applied-asset research (`MmcHarness.cs` at
`verify_output/dynamic_presentation/2026-11-01/r4/applied_assets/AppliedAssetHarness.cs`) and four commands.
It is built outside the repo with the same `csc.exe` the repo harness uses:

```bash
# data/p4/build.sh — output C:\Madden27Modding\MuPilot\p4_04\MmcHarness.exe, nothing in the repo
bash data/p4/build.sh          # "build: built C:\Madden27Modding\MuPilot\p4_04\MmcHarness.exe"
```

Extra commands over the repo harness (all read-only):

| command | does |
|---|---|
| `applied-list <pattern> <out.json>` | the file system's EBX entries with `sha1`, `size`, `original_size`, `cas_path`, `data_offset`, `super_bundle_id` |
| `capture-batch <names.txt> <outdir>` | copies each named asset's **stored** CAS record out of the pack, hashes it against the metadata's `sha1`, writes `capture_manifest.json` |
| `parse-batch <name\tfile.tsv> <outdir>` | parses already-decoded EBX bytes with MMC's own `EbxReader` (`EbxReader.CreateReader(stream, fs, true)`) and dumps the fields |
| `applied-dump <asset> <out.json>` | direct `AssetManager.GetEbx` after the metadata loader (kept as the probe; the capture route is used instead) |

Environment notes that cost time to find: WSL→Windows environment variables only cross with `WSLENV`, and every
`MU_*` variable a step sets has to be listed in it — `WSLENV=MU_MADDEN_GAME_DIR:MU_HARNESS_METADATA_ONLY:MU_HARNESS_NO_INDEX`
covers steps 1–2 and step 4's `MU_HARNESS_NO_INDEX` below — and `MU_HARNESS_METADATA_ONLY` is read **inside**
`Boot.Start()` because touching a static field of `Boot` runs its static constructor before the harness's
`AssemblyResolve` handler exists and `FrostySdk` cannot be found.

```bash
# 1. the applied pack's index (8-14 min: it walks 20 catalogs, 1,452,091 EBX entries)
MU_MADDEN_GAME_DIR='C:\Program Files\EA Games\Madden NFL 27\ModData\Mu Base' MU_HARNESS_METADATA_ONLY=1 \
  MmcHarness.exe applied-list supersim applied_supersim_index.json
# {"ok":true,...,"count":236}   — 190 of them under football/attribsys/data/supersim*
#   stderr: "harness: metadata-only loader; full EBX indexing skipped"
#           "harness: asset manager ebx=1452091"          (vanilla: 1451494)

# 2. capture the stored records of all 190, both sides
MU_MADDEN_GAME_DIR='C:\Program Files\EA Games\Madden NFL 27\ModData\Mu Base' MU_HARNESS_METADATA_ONLY=1 \
  MmcHarness.exe capture-batch names_190.txt applied
MU_MADDEN_GAME_DIR='C:\Program Files\EA Games\Madden NFL 27' MU_HARNESS_METADATA_ONLY=1 \
  MmcHarness.exe capture-batch names_190.txt vanilla
# {"ok":true,...,"count":190,"captured":190}   both runs; every record's sha1 equals its metadata sha1

# 3. decode (Windows Python: oo2core_9_win64.dll and libzstd are Windows DLLs)
"C:\Program Files\Python314\python.exe" decode_records.py <capture_dir> <decoded_dir>
# {"total": 190, "decoded": 190, "failures": []}   both sides
#   every block is Oodle (type 0x11); decoded length equals the metadata's original_size, every asset

# 4. parse through MMC's EbxReader (6 s; MU_HARNESS_NO_INDEX skips the index the parse does not need)
WSLENV=MU_MADDEN_GAME_DIR:MU_HARNESS_NO_INDEX \
MU_MADDEN_GAME_DIR='C:\Program Files\EA Games\Madden NFL 27' MU_HARNESS_NO_INDEX=1 \
  MmcHarness.exe parse-batch applied_decoded.tsv applied_parsed
# {"ok":true,...,"count":190,"parsed":190}   both sides
```

**The control that makes the result trustworthy.** The same capture→decode→parse run against the vanilla
install reproduces all 14 assets that `ebx-dump` had already dumped in `/tmp/opencode/p4-03/ebx/`
**exactly** (14/14, every leaf equal). So the applied numbers are read by a flow that provably returns the
game's own values where the game's own values are known.

**The comparison** (`data/p4/analyse_supersim.py`): applied vs vanilla decoded `sha256`, then field-by-field
for every asset. 157 differ, 33 are identical, and no asset was byte-identical with differing fields. The
157 match `PROJECT_SPEC.md`'s existing "157 supersim_* assets" note; the mod's header inventory says 159
records, so two records either repeat or carry content identical to vanilla.

## 3. What this flow does not do

- It never decrypts a `.fbmod` payload, never calls `FrostyModCryptor`/`FrostyModKeyProvider`/
  `FrostyModReader`, and never reads the Sabos `.fbmod` at all.
- It writes nothing into `Mu Base` (opens the pack's files read-only; the only writes are the capture,
  decoded and parsed folders outside it).
- It applies no pack, builds no `.fbproject`, launches no game, opens no editor window and makes no model
  call.
- It uses MMC's built-in game key in memory, exactly as the repo harness does, to read the initfs type
  descriptors; it is never written or printed.

## 4. The constraint this establishes for tuning

A Mu tuning mod that writes any of the **157** replaced assets replaces Sabos's version of that asset
wholesale (top pack wins), so the mod must carry the whole Sabos asset with one field changed — which is
why `space.json`'s `start` values are the Sabos ones, and why it also carries every **untuned** Sabos diff in the
four assets it touches (81 of them) as fixed `base_ops`: `supersim_loop.write_recipe` emits those first, so a
recipe is 89 `ebx-set` ops (81 fixed + 8 tuned) and iteration 0 is Sabos plus its start values, not vanilla.
For the **33** byte-identical assets the vanilla dump is safe to write: Sabos does not carry them.

## 5. Repeat it

The exact files are in `data/p4/`: `AppliedHarness.cs` (the private harness source), `build.sh`,
`decode_records.py`, `analyse_supersim.py`, `applied_supersim_index.json` (the pack's supersim index),
and both `capture_manifest.json` receipts (190/190 with sha1 verification, applied and vanilla). Re-running
needs only the PC, the applied pack and about 30 minutes, almost all of it the two index loads.
