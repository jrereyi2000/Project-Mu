# Franchise repack spike — can we own Sabos' franchise data?

**The question (M-2651, JR's plan).** Sabos's `FranchiseMod2.2.fbmod` carries **159 `supersim*` EBX assets** (plus 278 legacy chunks: 264 playbook XMLs, 7 AI Lua scripts, 4 `.ftc` binaries and 3 merged collectors; `fbmod_inspect`). If we can repack the `supersim*` running values as **our own `.fbmod`**, a game patch costs us a rebuild instead of a wait for the author. `Mu Tune` already showed the mechanism works on 71 `ebx-set` ops (applied 18/18 on build 3487916, `M-2622`); this spike proves it on franchise assets with **five**, so a wall is found in an hour rather than a night.

**Verdict: PROVEN for five assets, round trip included.** Our own 2,989-byte mod was built from the 2.2 applied
read in **59 s**, applied in `Mu Bench` through JR's Task Scheduler task with no UAC and no click in **2.98 min**,
and read back **out of the applied pack's own CAS records** with **92 of 92 ops carrying the value we wrote** —
including all three fields 2.2 itself changed, at 2.2's values. Nothing at this size is a wall.

## 1. The five assets, and why these

`M-2347`/`M-2355` established that Franchise Mod 2.2 is 1.3 plus exactly three changed fields. The assets were
picked so the read-back can prove 2.2's own values survive the round trip, plus two small tables so the payload
is a real multi-asset build rather than a one-asset trick:

| asset (`football/attribsys/data/…`) | 2.2 diff fields | carried as ops | why |
|---|---|---|---|
| `supersim_fatigue/supersim_fatigue` | 13 (excl. `Name`) | 13 | holds **`MultiplierRb` 2.0 → 2.1**, one of 2.2's three changes |
| `supersim_play_time/supersim_play_time` | 33 | 33 | holds **`pass_thrown_per_yard_time` 0.25 → 0.75**, 2.2's second change |
| `supersim_receiver_routes/…` | 31 | 31 | holds **`max_route_distance_variance_percent` 75 → 60**, 2.2's third (no `Name` diff) |
| `supersim_punt_play/supersim_punt_play` | 10 | 10 | small play table; cargo that proves the build scales past one field |
| `supersim_fieldgoal_play/…` | 5 | 5 | the smallest table, as the cheap end |

All 159 `supersim*` EBX assets 2.2 replaces in `data/p4/read22/sb22_supersim_read.json` have **no** fields that exist
only on one side (`fields_sabos_only`/`fields_vanilla_only` are empty across all 190 `supersim*` EBX assets), so every
diff is a scalar a recipe can carry. Two of those 159 (`supersim_kickoff_maxinitialreturn_yardage` and
`supersim_punt_goodpunt_chance`) have `diff_count: 0` (differing only in EBX bytes/header, zero field diffs from
vanilla), so `build_franchise_spike_recipe.py` emits ops for **157** touched EBX assets. `Name` is excluded, as
`data/tuning/runs/sb22-narrow/build_space.py` does: it is a path, and 2.2 capitalises it differently. Non-supersim
legacy chunks in `FranchiseMod2.2.fbmod` (264 playbook XMLs, 7 Lua scripts, 4 `.ftc` binaries, 3 collectors) are
outside `sb22_supersim_read.json` and unmeasured by this spike.

**One deliberate marker.** `supersim_fatigue.PlayerTackleFatigue` is set to **0.042**, which is neither 2.2's 0.05
nor vanilla's 0.01. A read of 0.042 can only come from this build, so the applied read proves *our* write rather
than a leftover Sabos tree with the same values.

## 2. The rule the recipe follows, and the build

`mod_builder` builds from the game's **vanilla** `Data`, and a mod that writes an asset replaces the whole asset
(top pack wins). So every field 2.2 changes in a touched asset is carried at 2.2's value — the mistake
`P4_04_SABOS_VALUES.md` §4 records (one modified field without the rest reverted 81 Sabos fields to vanilla).

Recipe generator: `data/p4/build_franchise_spike_recipe.py` (reads `data/p4/read22/sb22_supersim_read.json`,
writes `data/mod_builds/franchise_spike_b3487916/recipe.json`). It refuses to build if a chosen asset is not
replaced by 2.2, or if the marker field is not one of 2.2's diffs.

```
python3 data/p4/build_franchise_spike_recipe.py     # 92 ops, 5 assets
python3 -m tools.mod_builder build franchise_spike_b3487916
OK: Mu Franchise Spike b3487916 v1.0-b3487916 by JR (Project Mu), build 3487916, 10 resources
```

| measurement | value |
|---|---|
| ops | **92** `ebx-set` (91 at 2.2's value + 1 marker), `Name` excluded |
| harness calls | 3 — `info`, one `ebx-set-batch` (92 ops, one boot, one save), `export-mod` |
| wall time | **59 s** — 23:41:53 start, `info` 23 s, `ebx-set-batch` 18 s, `export-mod` 18 s |
| harness on 3487916 | `info` 23 s: `game_build` = `cache_build` = 3487916, 1,455,688 ebx, `ebx_readable: true` |
| `.fbmod` | **2,989 B**, sha256 `78adfaf596b2cd52…6323cbe`; 5 ebx payloads (812/360/378/484/458 logical), 10 resources |
| `check.json` | `ok: true`, no missing/extra, nothing unencrypted |

The ops cost nothing beyond the boot: the batch did 92 `ModifyEbx` calls and the project save inside the same
18 s an empty boot takes (~15 s). Every field came back `field_type: Single` (whole-number values on float
fields, as expected), so `ebx-set-batch` writes these tables cleanly.

## 3. Applied, and the applied tree's own receipt

`Mu Bench` is the guinea pig. It was seeded from `Mu Base` (the proven 17-mod set) + this mod on top:

```
python3 -m tools.mod_builder install franchise_spike_b3487916 --pack "Mu Bench"
wrote pack 'Mu Bench' (18 of 69 mods on, this one on top) and selected it;
config backup manager_config.backup-20261124-234314-before-mu-bench.json
```

- `Mu Base`, `Mu Test` and `Mu Tune` entries are **byte-identical** before and after (checked against the backup).
- `Mu Bench`'s previous set (FranchiseMod1.3, the Pre80 salary-cap cheat, the old `Mu_FranchiseOnly`) is
  **replaced** by the Mu Base set — 1.3 refuses to load on 3487906+ anyway (`M-2295`), so leaving it would have
  blocked the apply. The backup restores it in one copy.

Launch: the proven elevated route, no UAC and no click.

```
MU_LAUNCH_TASK="Mu Madden Launch Mu Bench" .venv/bin/python3 -m tools.madden_pilot launch --pack "Mu Bench" --timeout 900
status ok, 2.98 min, screen FRANCHISE_LANDING, launch_route mmc, applied.verified true (fresh, basis mmc)
```

The receipt is the **applied tree**, not the config's name — `ModData\Mu Bench\Data\mods.json`, written 23:45,
lists **18** mods in the pack's order, all versioned, ending
`Mu_FranchiseSpikeB3487916.fbmod v1.0-b3487916` (after `Mu_FranchiseOnly_b3487916.fbmod v1.0-b3487916`), no
extra entry and no `crashlog.txt` line after it. Tree: 615 MB, the same size class as `Mu Test`.

## 4. The read-back (the whole point)

Method is `P4_04_SABOS_VALUES.md`'s: **never** `ebx-dump` (it reads the game's own `Data`, i.e. vanilla). Read the
applied pack's stored CAS records instead.

```
# 1. capture the 5 records out of the applied tree (metadata-only file system), 5/5 sha1-verified
MU_MADDEN_GAME_DIR='C:\Program Files\EA Games\Madden NFL 27\ModData\Mu Bench' MU_HARNESS_METADATA_ONLY=1 \
  MmcHarness.exe capture-batch names_5.txt applied                       # 3 min 43 s
# 2. Oodle decode with Windows Python                                          0.4 s   5/5
"C:\Program Files\Python314\python.exe" decode_records.py applied applied_decoded
# 3. parse through MMC's own EbxReader (vanilla dir + MU_HARNESS_NO_INDEX)      2.1 s   5/5
WSLENV=MU_MADDEN_GAME_DIR:MU_HARNESS_NO_INDEX MU_HARNESS_NO_INDEX=1 \
  MmcHarness.exe parse-batch applied_decoded.tsv applied_parsed
# 4. compare with the recipe and with 2.2
python3 data/p4/verify_franchise_spike_readback.py <parsed dir> --json readback.json
```

| asset | field | applied | 2.2 | vanilla | verdict |
|---|---|---|---|---|---|
| `supersim_fatigue` | `MultiplierRb` | **2.1** | 2.1 | 1.9 | ours, at 2.2's value |
| `supersim_play_time` | `pass_thrown_per_yard_time` | **0.75** | 0.75 | 0.4 | ours, at 2.2's value |
| `supersim_receiver_routes` | `max_route_distance_variance_percent` | **60** | 60 | 0 | ours, at 2.2's value |
| `supersim_fatigue` | `PlayerTackleFatigue` | **0.042** | 0.05 | 0.01 | ours, the marker |

`readback.json`: **92/92 ops match what we wrote**, 91 of them at 2.2's value, 1 the marker, 0 failures — across
all five assets. So the asset applied *and* the values read back as intended: **no wall**.

Receipts (git-ignored): `data/p4/readback_spike/` (capture/decode/parse manifests, `readback.json`, the names
file) and on the box `C:\Madden27Modding\MuPilot\p4_04\run_fs\`.

## 5. What a 159-supersim-asset version costs

Measured, 5 assets → 159 `supersim*` EBX assets (`157` with field diffs, `2` zero-diff left at vanilla, from `data/p4/read22/sb22_supersim_read.json`; excluding `FranchiseMod2.2.fbmod`'s 278 legacy XML/FTC/Lua/collector chunks):

| | 5 assets (measured) | 159 `supersim*` EBX (157 touched, from the read) |
|---|---|---|
| ops (`Name` excluded) | 92 | **2,184** across 157 assets (largest single asset: 63 fields) |
| decoded EBX bytes | 2,492 | **128,388** across the 157 touched assets (130,324 across all 159) |
| `.fbmod` size | 2,989 B | **≈156 KB** (the same ~1.20 file-to-decoded ratio) |
| build | 59 s (3 boots; 92 ops added ~0 s) | **≈2–5 min** — same 3 boots, plus 2,184 `ModifyEbx` at ~0.03 s and a 157-asset project save; worst case under 10 min |
| harness `info` | 23 s | 23 s |
| apply + launch (task route) | 2.98 min | similar — apply time follows payload count, and `Mu Base`/`Mu Test` already carry far bigger mods (615 MB trees) |
| applied read-back | 3 min 47 s (capture 3:43, decode 0.4 s, parse 2.1 s) | **≈4–6 min** — the metadata-only index load dominates and is the same; more records to copy is seconds |
| total per patch | ~8 min | **≈10–15 min of machine time** |

**Nothing measured here scales badly.** The two things a 159-supersim-asset version leans on that five cannot prove are
(a) one `ebx-set-batch` with 2,184 ops across 157 touched assets in a single boot and save — unmeasured, but ops cost
~0.03 s each and the save is one write; and (b) Frosty applying 157 EBX payloads from one mod, which is a payload count
well below what the installed presentation mods already carry. Both are cheap to try at that size, and neither is a new
mechanism.

## 5b. Full 159-supersim-asset repack (measured, 2026-11-28, `builder-h1`)

Scaled to all `supersim*` EBX assets in `data/p4/read22/sb22_supersim_read.json` (`--all-supersim --no-marker`, every
field carried at Sabos 2.2's value with no marker):

```bash
python3 data/p4/build_franchise_spike_recipe.py --all-supersim \
  --slug franchise_supersim_b3487916 --title "Mu Franchise Supersim b3487916" --no-marker
python3 -m tools.mod_builder build franchise_supersim_b3487916
python3 -m tools.mod_builder check franchise_supersim_b3487916
python3 -m tools.mod_builder install franchise_supersim_b3487916 --pack "Mu Bench"
```

- **What it replaces:** the **157** `supersim*` EBX assets that have field diffs from vanilla (`2,184` `ebx-set` ops,
  `Name` excluded, `128,388` decoded EBX bytes). The **2** zero-diff `supersim*` EBX assets (`supersim_kickoff_maxinitialreturn_yardage`,
  `supersim_punt_goodpunt_chance`) carry zero field differences from vanilla and are left at vanilla.
- **What it does NOT replace:** `FranchiseMod2.2.fbmod`'s **278** non-supersim legacy chunks (**264** playbook XMLs: 156 offensive + 108 defensive, **7** AI Lua scripts, **4** `.ftc` binaries, **3** merged collectors; full inventory and plaintext blocker in [`FRANCHISE_MOD_2_2_INVENTORY.md`](FRANCHISE_MOD_2_2_INVENTORY.md)), which are outside `sb22_supersim_read.json` and not written by `ebx-set`.
- **Build & check:** **69 s** total on build `3487916` (`info` 23 s, `ebx-set-batch` 23 s for all 2,184 ops in one boot+save,
  `export-mod` 23 s); `franchise_supersim_b3487916.fbmod` **82,025 B**, sha256
  `c64983d64fef223fbdbd3d0f699101a87e6cdbeba6b6356eb76e9b2b2ff051d2`, **162** resources (`5` embedded + `157`
  `FMENC001`-encrypted `ebx`), `check.json` `ok: true`.
- **Applied tree (`Mu Bench` only):** installed on top of `Mu Base` (18/69 mods on, `Mu Base`/`Mu Test`/`Mu Tune`/`Mu Faces`
  untouched; backup `manager_config.backup-20261128-093119-before-mu-bench.json`; `Options.SelectedPack` restored to
  `Mu Test`). Launched via `MU_LAUNCH_TASK="Mu Madden Launch Mu Bench"`: `ModData\Mu Bench\Data\mods.json` (written
  `2026-11-28 09:38:16`) verified **18/18** in exact order ending `Mu_FranchiseSupersimB3487916.fbmod v1.0-b3487916`
  (`fresh: true`, `verified: true`), and `crashlog.txt` stayed untouched (`2026-11-24 21:03`).
- **CAS read-back (`data/p4/readback_supersim/`):** **157/157** captured out of `ModData\Mu Bench` (`2 min 23 s`,
  `sha1_matches_metadata: true`), **157/157** Oodle-decoded (`128,388 B`), **157/157** parsed (`0.4 s`), and
  `verify_franchise_spike_readback.py` verified **2,184/2,184** ops matching both intended and Sabos 2.2 values
  (`ops_off_2_2_value: 0`, `failures: []`, `ok: true`; `PlayerTackleFatigue` = `0.05` vs vanilla `0.01`).

## 6. What this does not prove, and what stays off

- **No season, no supersim run.** This proves an apply and a read-back; it says nothing about whether 2.2's values
  produce a better league. Franchise Mod 2.2 stays **off** in the league packs, and `Mu Bench` is a spike pack.
- **It does not decrypt anything.** Everything here is our own write through MMC's own `WriteToMod`; Sabos's
  `.fbmod` was never opened, and no installed mod was re-stamped.
- **Non-supersim legacy chunks are outside this repack.** `FranchiseMod2.2.fbmod`'s 264 playbook XMLs, 7 AI Lua scripts,
  4 `.ftc` binaries, and 3 collectors are not part of `sb22_supersim_read.json` or `franchise_supersim_b3487916`.
- **The five-asset spike is not a franchise mod JR wants to play.** `PlayerTackleFatigue` 0.042 is a marker, not a
  tuning decision (`franchise_supersim_b3487916` carries 0.05 at Sabos 2.2's value).

## 7. Repeat it

```bash
python3 data/p4/build_franchise_spike_recipe.py                         # recipe from the read
python3 -m tools.mod_builder build franchise_spike_b3487916            # 59 s; needs ebx_readable
python3 -m tools.mod_builder install franchise_spike_b3487916 --pack "Mu Bench"   # MMC closed
MU_LAUNCH_TASK="Mu Madden Launch Mu Bench" .venv/bin/python3 -m tools.madden_pilot launch --pack "Mu Bench" --timeout 900
# read it back with §4's four commands, then
python3 data/p4/verify_franchise_spike_readback.py <parsed dir>
```

`MU_LAUNCH_TASK` is checked against the task's own XML — it refuses if the task's `-launch` names another pack —
so the pack reported is the pack applied. Restore the config from
`manager_config.backup-20261124-234314-before-mu-bench.json` to put `Mu Bench` back as it was.
