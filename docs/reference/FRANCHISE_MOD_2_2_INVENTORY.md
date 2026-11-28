# Sabos Franchise Mod 2.2 — Full Payload Inventory & Port Gap

Read-only header inventory of `PC_MODS/MMC SABOS M27 Franchise Mod/FranchiseMod2.2.fbmod`
produced by `python3 -m tools.franchise_mod_inventory --with-defaults` (via `tools/fbmod_inspect.py`,
never decrypting any payload) and cross-checked against `data/p4/read22/sb22_supersim_read.json`,
`data/mod_builds/franchise_supersim_b3487916/recipe.json`, and `data/mod_builds/_index/madden27_assets.sqlite`.

This answers **D47** (*"completely ported"* stops being an unknown quantity) and closes the
uninventoried-scope gap noted in `M-2663` (F1) and `M-2715`.

## 1. Archive header & encryption status

| Field | Value |
|---|---|
| File | `PC_MODS/MMC SABOS M27 Franchise Mod/FranchiseMod2.2.fbmod` (`8,446,667` B) |
| Format / Profile | Frosty `.fbmod` v9, `Madden27` |
| Title / Author / Version | `Franchise Mod` / `MMC SABOS` / `2.2` (`Franchise`) |
| Target game build | `3487906` (`header_hash`: `ea4ac90ba4ada460f8e9837e0b5d757a39e359a6`) — **refused on build `3487916`** (`docs/MOD_INSTALL.md` §4) |
| Resource records / Data entries | `442` records, `403` distinct payloads over `403` data-table entries (the 264 playbook XML records share 229 distinct payloads) |
| Encryption | **`438` records (`403` distinct non-empty payloads) start with `FMENC001`** (`4` empty `Screenshot0..3` slots have `index = -1`, `0` unencrypted) |

## 2. Summary by payload kind — bytes and how much the write path is proven

Size columns are kept apart on purpose (`audit-c1` M-2729): **logical, summed over records** adds every record's
declared size, **distinct logical** and **stored** count each data entry once (a shared payload is stored once), and
**stored** is the compressed `FMENC001` blob in the file, read from the header without decrypting. The
`144,739,082` / `150,700,115` figures are summed-over-records numbers, which is why they sit beside `3.68 MB` of
actual XML bytes.

"Harness write capability" is evidence, not capability in the abstract: **proven** means an asset of that kind has
been built, applied and read back; **mechanism exists, not yet exercised** means `import-legacy` +
`export-mod --legacy` is present and byte-opaque but no asset of that kind has ever been through it — the only legacy
replace ever built is **one `.ast` with a `Presentation_Common` collector** (`franchise_only_b3487916`).

| Kind | Records | Distinct payloads | Logical B (summed over records) | Distinct logical B | Stored B (distinct) | Covered by `78b45942` | In `madden27_assets.sqlite` | Harness write capability | Writer / gate |
|---|---:|---:|---:|---:|---:|---:|---:|---|---|
| **EBX** (`supersim*`) | **159** | 159 | 130,324 | 130,324 | 55,256 | **157** (2,184 ops) + 2 zero-diff at vanilla | 159 / 159 | **Proven** | `ebx-set` / `ebx-set-batch` + `export-mod`; none hit `EbxWriterRiff.GetClass`. |
| **Legacy XML** (`playbook_off-*`, `playbook_def-*`) | **264** | 229 | 144,739,082 | 124,809,987 | 3,679,784 | **0** | 264 / 264 | **Mechanism exists, not yet exercised** | `import-legacy` + `export-mod --legacy` (`op: legacy-replace`); no XML has been through it. Gate: `FMENC001` plaintext, then a one-file probe. |
| **Legacy FTC** (`franchise-*.ftc`) | **4** | 4 | 5,533,398 | 5,533,398 | 4,582,336 | **0** | 4 / 4 | **Mechanism exists, not yet exercised** | `import-legacy` + `export-mod --legacy`; no `.ftc` has been through it. Gate: plaintext, then a one-file probe. |
| **Legacy Lua** (`common/luascripts/*.lua`) | **7** | 7 | 280,574 | 280,574 | 32,488 | **0** | 7 / 7 | **Mechanism exists, not yet exercised** | `import-legacy` + `export-mod --legacy`; no `.lua` has been through it. Gate: plaintext, then a one-file probe. |
| **Legacy Collectors** (`Collector (...)`, `0xBD9BFB65`) | **3** | 3 | 14,664 | 14,664 | 14,856 | n/a | n/a | **Proven in part** | Build-generated merge tables from `export-mod --legacy` for `3487916`; the `Presentation_Common` collector of the one `.ast` proof was produced, `Gamemode_Common`/`Gameplay_Common` never. |
| **Legacy other** (`.ast`, `.json`) | **0** | 0 | 0 | 0 | 0 | n/a | n/a | **Proven in part** | `import-legacy` takes them; one `.ast` (`corenode`) is the one proven legacy replace. Not in `FranchiseMod2.2.fbmod`. |
| **RES** | **0** | 0 | 0 | 0 | 0 | 0 | n/a | **No mechanism** | Not present in `FranchiseMod2.2.fbmod`. |
| **RIFF-blocked EBX** | **0** | 0 | 0 | 0 | 0 | 0 | n/a | **No mechanism** (`EbxWriterRiff.GetClass`) | Blocks 3487906+ HUD/scorebug EBX with unknown boxed-interface GUIDs (`packaging_probe_REPORT.md` §2); **0** such assets here. |
| **Bundle / Fsfile / Non-legacy chunk** | **0** | 0 | 0 | 0 | 0 | 0 | n/a | **No mechanism** | Not present in `FranchiseMod2.2.fbmod`. |
| **Embedded** (`Icon`, `Screenshot0..3`) | **5** | 1 | 2,073 | 2,073 | 2,136 | n/a | n/a | **No mechanism** (UI slot only) | `Icon` (`2,073 B`) + 4 unused slots (`index = -1`). Not game payloads. |
| **Total** | **442** | **403** | **150,700,115** | **130,771,020** | **8,366,856** | **157 / 434** authored payloads | **434 / 434** | | **159 EBX proven; the 275 legacy files are unexercised and gated on plaintext, then a one-file probe per kind.** |

### Correction to prior docs (`FRANCHISE_REPACK_SPIKE.md`, `MOD_REVERSE_ENGINEERING.md`)

Both `docs/reference/FRANCHISE_REPACK_SPIKE.md` (line 161) and `docs/reference/MOD_REVERSE_ENGINEERING.md` (line 158)
previously described the 264 playbook XMLs as `264 offensive playbook XMLs`. In fact, **both** `FranchiseMod1.3.fbmod`
and `FranchiseMod2.2.fbmod` carry **`156` offensive playbooks (`playbook_off-*.xml`, 156 distinct payloads, `100,028,682 B` logical)**
and **`108` defensive playbooks (`playbook_def-*.xml`, 73 distinct payloads across 31 shared payload groups,
`44,710,400 B` logical summed over records and `24,781,305 B` distinct)**.

## 3. What the harness can prove today — and what actually blocks completion

1. **Supersim EBX (`159` assets — DONE / writable):** `MmcHarness.exe` (`ebx-set` / `ebx-set-batch` + `export-mod`) writes
   all `supersim*` EBX cleanly with **zero** `EbxWriterRiff.GetClass` failures. `franchise_supersim_b3487916` (`78b45942`)
   already carries all **157** field-diff assets (`2,184` ops, `128,388` decoded bytes) at Sabos 2.2 values, verified in
   `Mu Bench` with `2,184/2,184` CAS read-back. The remaining **2** `supersim*` EBX (`supersim_kickoff_maxinitialreturn_yardage`,
   `supersim_punt_goodpunt_chance`) have `diff_count: 0` across all `161` fields in `data/p4/read22/sb22_supersim_read.json`
   and stay at vanilla.
2. **RES & RIFF-blocked EBX (`0` assets in 2.2):** Although `EbxWriterRiff.GetClass` blocks 3487906+ scorebug/HUD EBX
   writes and `MmcHarness` has no general `RES` writer (only `texture-clone` and `res-clone`), **neither kind appears in
   `FranchiseMod2.2.fbmod`**.
3. **Legacy XML (`264`), Legacy FTC (`4`), Legacy Lua (`7`) — (`275` assets — WRITE MECHANISM EXISTS, NOT YET
   EXERCISED; BLOCKED ON PLAINTEXT FIRST):**
   - **Harness mechanism (not a proof):** `MmcHarness.exe` implements `import-legacy <project> <path> <in.bin>`
     (`AssetManager.ModifyCustomAsset`) and `export-mod ... --legacy`, and `tools/mod_builder` supports
     `"op": "legacy-replace"` (`recipe.py`, `__main__.py`, `install.py`). All **275 / 275** paths exist in the vanilla
     legacy table (`madden27_assets.sqlite`). **No XML, FTC, Lua, `Gamemode_Common` or `Gameplay_Common` collector has
     ever gone through it, and nothing near 145 MB logical:** the only legacy replace ever built is **one `.ast` with a
     `Presentation_Common` collector** (`franchise_only_b3487916`, `MOD_BUILDING.md:294`). So the port's first gate,
     even once plaintext exists, is **a one-file probe per kind** — one XML, one FTC, one Lua, applied and read back —
     before any bulk port is planned.
     *(Operational note: `tools/mod_builder` currently shells one `import-legacy` boot per file at ~15–20 s each; porting
     all 275 files cleanly would benefit from a single-boot `legacy-import-batch` command like `ebx-set-batch`.)*
   - **Why no legacy layer can be built today (`FMENC001` plaintext gate, `M-2701` / `M-2716`):**
     - Every payload in `FranchiseMod2.2.fbmod` is `FMENC001`-encrypted (`438/438`), and project rules (`MmcHarness.cs`,
       `tests/test_mmc_harness.py`, `MOD_BUILDING.md`) forbid calling `FrostyModCryptor` / `FrostyModKeyProvider` /
       `FrostyModReader.GetResourceData` or decrypting another author's `.fbmod`.
     - `data/p4/read22/` captured only the `190` `supersim*` EBX assets (`sb22_supersim_read.json`) when `2.2` was applied
       on build `3487906`; no legacy XML, FTC, or Lua bytes were captured, and no `3487906` `ModData` tree survives on disk.
     - `FranchiseMod2.2.fbmod` is refused by MMC Mod Manager on build `3487916` (`MOD_INSTALL.md` §4), so it cannot be
       applied on PC-1 to capture `ModData`.
     - `MMCEditor.exe` has no `.fbmod` reader/importer UI (`0` `FrostyModReader` / `ImportMod` / `LoadMod` references
       in its own code), but the **bundled `FrostyCore.dll` does expose `FrostyModReader` / `FrostyModCryptor` /
       `LoadMod`** — the reader exists and is **ruled out by Project Mu's no-third-party-decryption boundary**, not
       absent.
     - `SabosFranchiseModPatch.zip` holds an opaque `89,716,224 B` executable (`SabosFranchiseModPatch.exe`). The
       `2026-10-31` date is the **zip entry's mtime**, while the exe's own PE timestamp is **`2026-03-24`**; both are
       weak evidence that it predates `FranchiseMod2.2.fbmod` (`2026-11-19`), so "it predates 2.2" is not proof —
       running it stays JR's explicit decision.

### What unblocking the remaining 275 payloads needs

To port the remaining **264 XML + 4 FTC + 7 Lua** (`275` files, `240` distinct payloads, **`150,553,054 B` logical,
summed over records** — `130,623,959 B` distinct logical — `8,294,608 B` stored) into our own `3487916+` `.fbmod`, we need
**plaintext bytes** from one of:
1. **An applied `ModData` capture on a build/release that MMC Mod Manager accepts** (either an updated `3487916+` Sabos release
   or an isolated `3487906` apply) paired with a legacy-capture command in `AppliedHarness` (analogous to `P4_04` for EBX).
2. **Authoring our own changes from vanilla** via `MmcHarness.exe export-legacy` (which can read all 275 vanilla files today),
   if JR decides to replace Sabos's playbook/Lua/FTC edits with Mu-authored rules rather than mirroring 2.2's exact bytes.
3. **JR's call on `SabosFranchiseModPatch.exe`** (`M-2701` option 3); its zip-entry date (`2026-10-31`) and PE timestamp (`2026-03-24`) are weak evidence that it predates `2.2`, not proof.

---

## 4. Complete EBX inventory (`159` records, `159` distinct payloads, `130,324 B` logical, `55,256 B` stored)

All `159` EBX assets live under `football/attribsys/data/supersim_*/supersim_*/supersim_*`.

| EBX root type | Assets | Covered (`78b45942`) | Zero-diff (vanilla) | Ops (`ebx-set`) | Uncompressed B |
|---|---:|---:|---:|---:|---:|
| `supersim_compound_ability` | 116 | 114 | 2 | 1796 | 112,432 |
| `supersim_defensive_tackle_chances` | 34 | 34 | 0 | 233 | 13,642 |
| `supersim_fatigue` | 1 | 1 | 0 | 13 | 484 |
| `supersim_fieldgoal_play` | 1 | 1 | 0 | 5 | 360 |
| `supersim_injury` | 1 | 1 | 0 | 9 | 448 |
| `supersim_pass_play` | 1 | 1 | 0 | 20 | 458 |
| `supersim_play_time` | 1 | 1 | 0 | 33 | 458 |
| `supersim_punt_play` | 1 | 1 | 0 | 10 | 378 |
| `supersim_receiver_routes` | 1 | 1 | 0 | 31 | 812 |
| `supersim_run_play` | 1 | 1 | 0 | 8 | 358 |
| `supersim_trait_conversion` | 1 | 1 | 0 | 26 | 494 |
| **Total** | **159** | **157** | **2** | **2,184** | **130,324** |

<details>
<summary>All 159 EBX assets (name, type, size, diff fields, ops, status)</summary>

| # | Asset (`football/attribsys/data/...`) | Type | Bytes | Diffs | Ops | Status |
|---|---|---|---:|---:|---:|---|
| 1 | `supersim_compound_ability/supersim_compound_ability/supersim_breaktackle_def_chance` | `supersim_compound_ability` | 964 | 23 | 22 | covered (`franchise_supersim_b3487916`) |
| 2 | `supersim_compound_ability/supersim_compound_ability/supersim_breaktackle_kr_chance` | `supersim_compound_ability` | 964 | 11 | 11 | covered (`franchise_supersim_b3487916`) |
| 3 | `supersim_compound_ability/supersim_compound_ability/supersim_breaktackle_pr_chance` | `supersim_compound_ability` | 964 | 22 | 22 | covered (`franchise_supersim_b3487916`) |
| 4 | `supersim_compound_ability/supersim_compound_ability/supersim_breaktackle_qb_chance` | `supersim_compound_ability` | 964 | 47 | 46 | covered (`franchise_supersim_b3487916`) |
| 5 | `supersim_compound_ability/supersim_compound_ability/supersim_breaktackle_wr_chance` | `supersim_compound_ability` | 964 | 48 | 47 | covered (`franchise_supersim_b3487916`) |
| 6 | `supersim_compound_ability/supersim_compound_ability/supersim_breaktdrun_chance` | `supersim_compound_ability` | 960 | 19 | 19 | covered (`franchise_supersim_b3487916`) |
| 7 | `supersim_compound_ability/supersim_compound_ability/supersim_breaktdrun_def_chance` | `supersim_compound_ability` | 964 | 4 | 4 | covered (`franchise_supersim_b3487916`) |
| 8 | `supersim_compound_ability/supersim_compound_ability/supersim_breaktdrun_kr_chance` | `supersim_compound_ability` | 962 | 11 | 11 | covered (`franchise_supersim_b3487916`) |
| 9 | `supersim_compound_ability/supersim_compound_ability/supersim_breaktdrun_pr_chance` | `supersim_compound_ability` | 962 | 11 | 11 | covered (`franchise_supersim_b3487916`) |
| 10 | `supersim_compound_ability/supersim_compound_ability/supersim_breaktdrun_qb_chance` | `supersim_compound_ability` | 962 | 30 | 30 | covered (`franchise_supersim_b3487916`) |
| 11 | `supersim_compound_ability/supersim_compound_ability/supersim_breaktdrun_rb_chance` | `supersim_compound_ability` | 962 | 52 | 52 | covered (`franchise_supersim_b3487916`) |
| 12 | `supersim_compound_ability/supersim_compound_ability/supersim_breaktdrun_wr_chance` | `supersim_compound_ability` | 962 | 47 | 47 | covered (`franchise_supersim_b3487916`) |
| 13 | `supersim_compound_ability/supersim_compound_ability/supersim_elusivebreaktackle_chance` | `supersim_compound_ability` | 968 | 48 | 47 | covered (`franchise_supersim_b3487916`) |
| 14 | `supersim_compound_ability/supersim_compound_ability/supersim_fieldgoal_block_chance` | `supersim_compound_ability` | 964 | 2 | 2 | covered (`franchise_supersim_b3487916`) |
| 15 | `supersim_compound_ability/supersim_compound_ability/supersim_fieldgoal_make_chance` | `supersim_compound_ability` | 964 | 9 | 8 | covered (`franchise_supersim_b3487916`) |
| 16 | `supersim_compound_ability/supersim_compound_ability/supersim_fieldgoal_maxkick_yardage` | `supersim_compound_ability` | 968 | 6 | 5 | covered (`franchise_supersim_b3487916`) |
| 17 | `supersim_compound_ability/supersim_compound_ability/supersim_fieldgoal_minkick_yardage` | `supersim_compound_ability` | 968 | 6 | 5 | covered (`franchise_supersim_b3487916`) |
| 18 | `supersim_compound_ability/supersim_compound_ability/supersim_fumble_forcefumble_chance` | `supersim_compound_ability` | 968 | 28 | 27 | covered (`franchise_supersim_b3487916`) |
| 19 | `supersim_compound_ability/supersim_compound_ability/supersim_fumble_offenserecover_chance` | `supersim_compound_ability` | 970 | 2 | 2 | covered (`franchise_supersim_b3487916`) |
| 20 | `supersim_compound_ability/supersim_compound_ability/supersim_injury_chance_def_cover` | `supersim_compound_ability` | 966 | 1 | 1 | covered (`franchise_supersim_b3487916`) |
| 21 | `supersim_compound_ability/supersim_compound_ability/supersim_injury_chance_def_tackle` | `supersim_compound_ability` | 966 | 1 | 1 | covered (`franchise_supersim_b3487916`) |
| 22 | `supersim_compound_ability/supersim_compound_ability/supersim_injury_chance_dline` | `supersim_compound_ability` | 962 | 1 | 1 | covered (`franchise_supersim_b3487916`) |
| 23 | `supersim_compound_ability/supersim_compound_ability/supersim_injury_chance_fumb_int_returner` | `supersim_compound_ability` | 974 | 1 | 1 | covered (`franchise_supersim_b3487916`) |
| 24 | `supersim_compound_ability/supersim_compound_ability/supersim_injury_chance_kick_returner` | `supersim_compound_ability` | 970 | 1 | 1 | covered (`franchise_supersim_b3487916`) |
| 25 | `supersim_compound_ability/supersim_compound_ability/supersim_injury_chance_kicker_fg_punt_blocked` | `supersim_compound_ability` | 978 | 1 | 1 | covered (`franchise_supersim_b3487916`) |
| 26 | `supersim_compound_ability/supersim_compound_ability/supersim_injury_chance_kicker_returner_fumble_td` | `supersim_compound_ability` | 982 | 1 | 1 | covered (`franchise_supersim_b3487916`) |
| 27 | `supersim_compound_ability/supersim_compound_ability/supersim_injury_chance_knockdown` | `supersim_compound_ability` | 966 | 1 | 1 | covered (`franchise_supersim_b3487916`) |
| 28 | `supersim_compound_ability/supersim_compound_ability/supersim_injury_chance_off_catch` | `supersim_compound_ability` | 966 | 2 | 2 | covered (`franchise_supersim_b3487916`) |
| 29 | `supersim_compound_ability/supersim_compound_ability/supersim_injury_chance_off_run` | `supersim_compound_ability` | 964 | 1 | 1 | covered (`franchise_supersim_b3487916`) |
| 30 | `supersim_compound_ability/supersim_compound_ability/supersim_injury_chance_off_tackle` | `supersim_compound_ability` | 966 | 1 | 1 | covered (`franchise_supersim_b3487916`) |
| 31 | `supersim_compound_ability/supersim_compound_ability/supersim_injury_chance_oline` | `supersim_compound_ability` | 962 | 1 | 1 | covered (`franchise_supersim_b3487916`) |
| 32 | `supersim_compound_ability/supersim_compound_ability/supersim_injury_chance_qb_sack` | `supersim_compound_ability` | 964 | 1 | 1 | covered (`franchise_supersim_b3487916`) |
| 33 | `supersim_compound_ability/supersim_compound_ability/supersim_kickoff_maxadditionalreturn_yardage` | `supersim_compound_ability` | 978 | 1 | 1 | covered (`franchise_supersim_b3487916`) |
| 34 | `supersim_compound_ability/supersim_compound_ability/supersim_kickoff_maxinitialreturn_yardage` | `supersim_compound_ability` | 974 | 0 | 0 | zero-diff (left at vanilla) |
| 35 | `supersim_compound_ability/supersim_compound_ability/supersim_kickoff_maxkick_yardage` | `supersim_compound_ability` | 966 | 3 | 3 | covered (`franchise_supersim_b3487916`) |
| 36 | `supersim_compound_ability/supersim_compound_ability/supersim_kickoff_minadditionalreturn_yardage` | `supersim_compound_ability` | 978 | 4 | 4 | covered (`franchise_supersim_b3487916`) |
| 37 | `supersim_compound_ability/supersim_compound_ability/supersim_kickoff_mininitialreturn_yardage` | `supersim_compound_ability` | 974 | 2 | 2 | covered (`franchise_supersim_b3487916`) |
| 38 | `supersim_compound_ability/supersim_compound_ability/supersim_kickoff_minkick_yardage` | `supersim_compound_ability` | 966 | 1 | 1 | covered (`franchise_supersim_b3487916`) |
| 39 | `supersim_compound_ability/supersim_compound_ability/supersim_pancakeblock_chance` | `supersim_compound_ability` | 962 | 18 | 18 | covered (`franchise_supersim_b3487916`) |
| 40 | `supersim_compound_ability/supersim_compound_ability/supersim_pass_avoidbrokenplayon1missedblock_chance` | `supersim_compound_ability` | 984 | 23 | 22 | covered (`franchise_supersim_b3487916`) |
| 41 | `supersim_compound_ability/supersim_compound_ability/supersim_pass_avoidbrokenplayon2missedblocks_chance` | `supersim_compound_ability` | 984 | 15 | 15 | covered (`franchise_supersim_b3487916`) |
| 42 | `supersim_compound_ability/supersim_compound_ability/supersim_pass_avoidbrokenplayon3plusmissedblocks_chance` | `supersim_compound_ability` | 988 | 12 | 12 | covered (`franchise_supersim_b3487916`) |
| 43 | `supersim_compound_ability/supersim_compound_ability/supersim_pass_avoidsack_chance` | `supersim_compound_ability` | 964 | 52 | 51 | covered (`franchise_supersim_b3487916`) |
| 44 | `supersim_compound_ability/supersim_compound_ability/supersim_pass_c_rushblocked_chance` | `supersim_compound_ability` | 968 | 39 | 38 | covered (`franchise_supersim_b3487916`) |
| 45 | `supersim_compound_ability/supersim_compound_ability/supersim_pass_catch_chance` | `supersim_compound_ability` | 960 | 36 | 35 | covered (`franchise_supersim_b3487916`) |
| 46 | `supersim_compound_ability/supersim_compound_ability/supersim_pass_deep_catch_chance` | `supersim_compound_ability` | 964 | 29 | 28 | covered (`franchise_supersim_b3487916`) |
| 47 | `supersim_compound_ability/supersim_compound_ability/supersim_pass_deflected_chance` | `supersim_compound_ability` | 964 | 32 | 31 | covered (`franchise_supersim_b3487916`) |
| 48 | `supersim_compound_ability/supersim_compound_ability/supersim_pass_intercepted_chance` | `supersim_compound_ability` | 966 | 33 | 32 | covered (`franchise_supersim_b3487916`) |
| 49 | `supersim_compound_ability/supersim_compound_ability/supersim_pass_lg_rushblocked_chance` | `supersim_compound_ability` | 968 | 40 | 39 | covered (`franchise_supersim_b3487916`) |
| 50 | `supersim_compound_ability/supersim_compound_ability/supersim_pass_lt_rushblocked_chance` | `supersim_compound_ability` | 968 | 37 | 36 | covered (`franchise_supersim_b3487916`) |
| 51 | `supersim_compound_ability/supersim_compound_ability/supersim_pass_maxrunaftercatch_yardage` | `supersim_compound_ability` | 972 | 63 | 63 | covered (`franchise_supersim_b3487916`) |
| 52 | `supersim_compound_ability/supersim_compound_ability/supersim_pass_maxrunafterinterception_yardage` | `supersim_compound_ability` | 978 | 3 | 3 | covered (`franchise_supersim_b3487916`) |
| 53 | `supersim_compound_ability/supersim_compound_ability/supersim_pass_minrunaftercatch_yardage` | `supersim_compound_ability` | 972 | 4 | 4 | covered (`franchise_supersim_b3487916`) |
| 54 | `supersim_compound_ability/supersim_compound_ability/supersim_pass_minrunafterinterception_yardage` | `supersim_compound_ability` | 978 | 2 | 2 | covered (`franchise_supersim_b3487916`) |
| 55 | `supersim_compound_ability/supersim_compound_ability/supersim_pass_missedblockthrowtouncoveredreceiver_chance` | `supersim_compound_ability` | 990 | 12 | 11 | covered (`franchise_supersim_b3487916`) |
| 56 | `supersim_compound_ability/supersim_compound_ability/supersim_pass_ontarget_chance` | `supersim_compound_ability` | 962 | 22 | 22 | covered (`franchise_supersim_b3487916`) |
| 57 | `supersim_compound_ability/supersim_compound_ability/supersim_pass_receiveropen_mancoverage_chance` | `supersim_compound_ability` | 978 | 45 | 45 | covered (`franchise_supersim_b3487916`) |
| 58 | `supersim_compound_ability/supersim_compound_ability/supersim_pass_receiveropen_zonecoverage_chance` | `supersim_compound_ability` | 980 | 43 | 43 | covered (`franchise_supersim_b3487916`) |
| 59 | `supersim_compound_ability/supersim_compound_ability/supersim_pass_receiverthrowto_chance` | `supersim_compound_ability` | 970 | 38 | 38 | covered (`franchise_supersim_b3487916`) |
| 60 | `supersim_compound_ability/supersim_compound_ability/supersim_pass_rg_rushblocked_chance` | `supersim_compound_ability` | 968 | 43 | 42 | covered (`franchise_supersim_b3487916`) |
| 61 | `supersim_compound_ability/supersim_compound_ability/supersim_pass_rt_rushblocked_chance` | `supersim_compound_ability` | 968 | 37 | 36 | covered (`franchise_supersim_b3487916`) |
| 62 | `supersim_compound_ability/supersim_compound_ability/supersim_pass_rushblocked_chance` | `supersim_compound_ability` | 966 | 38 | 37 | covered (`franchise_supersim_b3487916`) |
| 63 | `supersim_compound_ability/supersim_compound_ability/supersim_pass_scramble_chance` | `supersim_compound_ability` | 962 | 11 | 10 | covered (`franchise_supersim_b3487916`) |
| 64 | `supersim_compound_ability/supersim_compound_ability/supersim_pass_short_catch_chance` | `supersim_compound_ability` | 966 | 41 | 40 | covered (`franchise_supersim_b3487916`) |
| 65 | `supersim_compound_ability/supersim_compound_ability/supersim_pass_te_rushblocked_chance` | `supersim_compound_ability` | 968 | 32 | 31 | covered (`franchise_supersim_b3487916`) |
| 66 | `supersim_compound_ability/supersim_compound_ability/supersim_pass_throwtocoverreceiver_chance` | `supersim_compound_ability` | 974 | 58 | 58 | covered (`franchise_supersim_b3487916`) |
| 67 | `supersim_compound_ability/supersim_compound_ability/supersim_pat_block_chance` | `supersim_compound_ability` | 958 | 2 | 2 | covered (`franchise_supersim_b3487916`) |
| 68 | `supersim_compound_ability/supersim_compound_ability/supersim_pat_make_chance` | `supersim_compound_ability` | 958 | 4 | 4 | covered (`franchise_supersim_b3487916`) |
| 69 | `supersim_compound_ability/supersim_compound_ability/supersim_penalty_downfield_offholding_chance` | `supersim_compound_ability` | 978 | 2 | 2 | covered (`franchise_supersim_b3487916`) |
| 70 | `supersim_compound_ability/supersim_compound_ability/supersim_penalty_kick_catchinterference_chance` | `supersim_compound_ability` | 980 | 2 | 2 | covered (`franchise_supersim_b3487916`) |
| 71 | `supersim_compound_ability/supersim_compound_ability/supersim_penalty_kick_roughkicker_chance` | `supersim_compound_ability` | 974 | 2 | 2 | covered (`franchise_supersim_b3487916`) |
| 72 | `supersim_compound_ability/supersim_compound_ability/supersim_penalty_kick_runintokicker_chance` | `supersim_compound_ability` | 976 | 2 | 2 | covered (`franchise_supersim_b3487916`) |
| 73 | `supersim_compound_ability/supersim_compound_ability/supersim_penalty_pass_defholding_chance` | `supersim_compound_ability` | 972 | 4 | 4 | covered (`franchise_supersim_b3487916`) |
| 74 | `supersim_compound_ability/supersim_compound_ability/supersim_penalty_pass_defpassinterference_man_chance` | `supersim_compound_ability` | 986 | 4 | 4 | covered (`franchise_supersim_b3487916`) |
| 75 | `supersim_compound_ability/supersim_compound_ability/supersim_penalty_pass_defpassinterference_zone_chance` | `supersim_compound_ability` | 986 | 4 | 4 | covered (`franchise_supersim_b3487916`) |
| 76 | `supersim_compound_ability/supersim_compound_ability/supersim_penalty_pass_intentionalgrounding_chance` | `supersim_compound_ability` | 982 | 2 | 2 | covered (`franchise_supersim_b3487916`) |
| 77 | `supersim_compound_ability/supersim_compound_ability/supersim_penalty_pass_offholding_chance` | `supersim_compound_ability` | 972 | 3 | 3 | covered (`franchise_supersim_b3487916`) |
| 78 | `supersim_compound_ability/supersim_compound_ability/supersim_penalty_pass_offpassinterference_man_chance` | `supersim_compound_ability` | 986 | 4 | 4 | covered (`franchise_supersim_b3487916`) |
| 79 | `supersim_compound_ability/supersim_compound_ability/supersim_penalty_pass_offpassinterference_zone_chance` | `supersim_compound_ability` | 986 | 4 | 4 | covered (`franchise_supersim_b3487916`) |
| 80 | `supersim_compound_ability/supersim_compound_ability/supersim_penalty_pass_roughpasser_chance` | `supersim_compound_ability` | 974 | 2 | 2 | covered (`franchise_supersim_b3487916`) |
| 81 | `supersim_compound_ability/supersim_compound_ability/supersim_penalty_playstart_offside_chance` | `supersim_compound_ability` | 974 | 4 | 4 | covered (`franchise_supersim_b3487916`) |
| 82 | `supersim_compound_ability/supersim_compound_ability/supersim_penalty_preplay_encroachment_chance` | `supersim_compound_ability` | 978 | 2 | 2 | covered (`franchise_supersim_b3487916`) |
| 83 | `supersim_compound_ability/supersim_compound_ability/supersim_penalty_preplay_falsestart_chance` | `supersim_compound_ability` | 976 | 3 | 3 | covered (`franchise_supersim_b3487916`) |
| 84 | `supersim_compound_ability/supersim_compound_ability/supersim_penalty_return_offholding_chance` | `supersim_compound_ability` | 974 | 2 | 2 | covered (`franchise_supersim_b3487916`) |
| 85 | `supersim_compound_ability/supersim_compound_ability/supersim_penalty_rush_offholding_chance` | `supersim_compound_ability` | 972 | 4 | 4 | covered (`franchise_supersim_b3487916`) |
| 86 | `supersim_compound_ability/supersim_compound_ability/supersim_penalty_tackle_facemask15yd_chance` | `supersim_compound_ability` | 976 | 1 | 1 | covered (`franchise_supersim_b3487916`) |
| 87 | `supersim_compound_ability/supersim_compound_ability/supersim_penalty_tackle_roughness_chance` | `supersim_compound_ability` | 974 | 2 | 2 | covered (`franchise_supersim_b3487916`) |
| 88 | `supersim_compound_ability/supersim_compound_ability/supersim_powerbreaktackle_chance` | `supersim_compound_ability` | 966 | 46 | 45 | covered (`franchise_supersim_b3487916`) |
| 89 | `supersim_compound_ability/supersim_compound_ability/supersim_punt_block_chance` | `supersim_compound_ability` | 960 | 2 | 2 | covered (`franchise_supersim_b3487916`) |
| 90 | `supersim_compound_ability/supersim_compound_ability/supersim_punt_downed_chance` | `supersim_compound_ability` | 960 | 2 | 2 | covered (`franchise_supersim_b3487916`) |
| 91 | `supersim_compound_ability/supersim_compound_ability/supersim_punt_faircatch_chance` | `supersim_compound_ability` | 964 | 5 | 5 | covered (`franchise_supersim_b3487916`) |
| 92 | `supersim_compound_ability/supersim_compound_ability/supersim_punt_goodpunt_chance` | `supersim_compound_ability` | 962 | 0 | 0 | zero-diff (left at vanilla) |
| 93 | `supersim_compound_ability/supersim_compound_ability/supersim_punt_maxadditionalreturn_yardage` | `supersim_compound_ability` | 974 | 7 | 7 | covered (`franchise_supersim_b3487916`) |
| 94 | `supersim_compound_ability/supersim_compound_ability/supersim_punt_maxbounce_yardage` | `supersim_compound_ability` | 964 | 1 | 1 | covered (`franchise_supersim_b3487916`) |
| 95 | `supersim_compound_ability/supersim_compound_ability/supersim_punt_maxinitialreturn_yardage` | `supersim_compound_ability` | 972 | 6 | 6 | covered (`franchise_supersim_b3487916`) |
| 96 | `supersim_compound_ability/supersim_compound_ability/supersim_punt_maxpunt_yardage` | `supersim_compound_ability` | 962 | 5 | 5 | covered (`franchise_supersim_b3487916`) |
| 97 | `supersim_compound_ability/supersim_compound_ability/supersim_punt_minbounce_yardage` | `supersim_compound_ability` | 964 | 1 | 1 | covered (`franchise_supersim_b3487916`) |
| 98 | `supersim_compound_ability/supersim_compound_ability/supersim_punt_minpunt_yardage` | `supersim_compound_ability` | 962 | 5 | 5 | covered (`franchise_supersim_b3487916`) |
| 99 | `supersim_compound_ability/supersim_compound_ability/supersim_run_c_rushblocked_chance` | `supersim_compound_ability` | 966 | 6 | 6 | covered (`franchise_supersim_b3487916`) |
| 100 | `supersim_compound_ability/supersim_compound_ability/supersim_run_lg_rushblocked_chance` | `supersim_compound_ability` | 968 | 5 | 5 | covered (`franchise_supersim_b3487916`) |
| 101 | `supersim_compound_ability/supersim_compound_ability/supersim_run_lt_rushblocked_chance` | `supersim_compound_ability` | 968 | 5 | 5 | covered (`franchise_supersim_b3487916`) |
| 102 | `supersim_compound_ability/supersim_compound_ability/supersim_run_maketheline_chance` | `supersim_compound_ability` | 964 | 57 | 57 | covered (`franchise_supersim_b3487916`) |
| 103 | `supersim_compound_ability/supersim_compound_ability/supersim_run_maxadditional_yardage` | `supersim_compound_ability` | 968 | 2 | 2 | covered (`franchise_supersim_b3487916`) |
| 104 | `supersim_compound_ability/supersim_compound_ability/supersim_run_maxhorizontal_yardage` | `supersim_compound_ability` | 968 | 35 | 35 | covered (`franchise_supersim_b3487916`) |
| 105 | `supersim_compound_ability/supersim_compound_ability/supersim_run_maxinitial_yardage` | `supersim_compound_ability` | 964 | 55 | 55 | covered (`franchise_supersim_b3487916`) |
| 106 | `supersim_compound_ability/supersim_compound_ability/supersim_run_maxrunafter_yardage` | `supersim_compound_ability` | 966 | 47 | 47 | covered (`franchise_supersim_b3487916`) |
| 107 | `supersim_compound_ability/supersim_compound_ability/supersim_run_minadditional_yardage` | `supersim_compound_ability` | 968 | 3 | 2 | covered (`franchise_supersim_b3487916`) |
| 108 | `supersim_compound_ability/supersim_compound_ability/supersim_run_minhorizontal_yardage` | `supersim_compound_ability` | 968 | 2 | 2 | covered (`franchise_supersim_b3487916`) |
| 109 | `supersim_compound_ability/supersim_compound_ability/supersim_run_mininitial_yardage` | `supersim_compound_ability` | 964 | 53 | 52 | covered (`franchise_supersim_b3487916`) |
| 110 | `supersim_compound_ability/supersim_compound_ability/supersim_run_minrunafter_yardage` | `supersim_compound_ability` | 966 | 39 | 38 | covered (`franchise_supersim_b3487916`) |
| 111 | `supersim_compound_ability/supersim_compound_ability/supersim_run_rg_rushblocked_chance` | `supersim_compound_ability` | 968 | 5 | 5 | covered (`franchise_supersim_b3487916`) |
| 112 | `supersim_compound_ability/supersim_compound_ability/supersim_run_rt_rushblocked_chance` | `supersim_compound_ability` | 968 | 5 | 5 | covered (`franchise_supersim_b3487916`) |
| 113 | `supersim_compound_ability/supersim_compound_ability/supersim_run_rushblocked_chance` | `supersim_compound_ability` | 964 | 4 | 4 | covered (`franchise_supersim_b3487916`) |
| 114 | `supersim_compound_ability/supersim_compound_ability/supersim_run_te_rushblocked_chance` | `supersim_compound_ability` | 968 | 4 | 4 | covered (`franchise_supersim_b3487916`) |
| 115 | `supersim_compound_ability/supersim_compound_ability/supersim_strongimpact_chance` | `supersim_compound_ability` | 962 | 17 | 17 | covered (`franchise_supersim_b3487916`) |
| 116 | `supersim_compound_ability/supersim_compound_ability/supersim_tackle_chance_modifier` | `supersim_compound_ability` | 964 | 32 | 32 | covered (`franchise_supersim_b3487916`) |
| 117 | `supersim_defensive_tackle_chances/supersim_defensive_tackle_chances/supersim_blitz_left` | `supersim_defensive_tackle_chances` | 392 | 8 | 7 | covered (`franchise_supersim_b3487916`) |
| 118 | `supersim_defensive_tackle_chances/supersim_defensive_tackle_chances/supersim_blitz_middle` | `supersim_defensive_tackle_chances` | 394 | 8 | 7 | covered (`franchise_supersim_b3487916`) |
| 119 | `supersim_defensive_tackle_chances/supersim_defensive_tackle_chances/supersim_blitz_right` | `supersim_defensive_tackle_chances` | 394 | 8 | 7 | covered (`franchise_supersim_b3487916`) |
| 120 | `supersim_defensive_tackle_chances/supersim_defensive_tackle_chances/supersim_man_coverage_deep_middle` | `supersim_defensive_tackle_chances` | 406 | 5 | 5 | covered (`franchise_supersim_b3487916`) |
| 121 | `supersim_defensive_tackle_chances/supersim_defensive_tackle_chances/supersim_man_coverage_medium_left` | `supersim_defensive_tackle_chances` | 406 | 7 | 7 | covered (`franchise_supersim_b3487916`) |
| 122 | `supersim_defensive_tackle_chances/supersim_defensive_tackle_chances/supersim_man_coverage_medium_middle` | `supersim_defensive_tackle_chances` | 408 | 9 | 8 | covered (`franchise_supersim_b3487916`) |
| 123 | `supersim_defensive_tackle_chances/supersim_defensive_tackle_chances/supersim_man_coverage_medium_right` | `supersim_defensive_tackle_chances` | 408 | 7 | 6 | covered (`franchise_supersim_b3487916`) |
| 124 | `supersim_defensive_tackle_chances/supersim_defensive_tackle_chances/supersim_man_coverage_short_middle` | `supersim_defensive_tackle_chances` | 408 | 10 | 9 | covered (`franchise_supersim_b3487916`) |
| 125 | `supersim_defensive_tackle_chances/supersim_defensive_tackle_chances/supersim_man_coverage_short_right` | `supersim_defensive_tackle_chances` | 406 | 2 | 1 | covered (`franchise_supersim_b3487916`) |
| 126 | `supersim_defensive_tackle_chances/supersim_defensive_tackle_chances/supersim_pass_rush_left` | `supersim_defensive_tackle_chances` | 396 | 7 | 6 | covered (`franchise_supersim_b3487916`) |
| 127 | `supersim_defensive_tackle_chances/supersim_defensive_tackle_chances/supersim_pass_rush_middle` | `supersim_defensive_tackle_chances` | 398 | 7 | 6 | covered (`franchise_supersim_b3487916`) |
| 128 | `supersim_defensive_tackle_chances/supersim_defensive_tackle_chances/supersim_pass_rush_right` | `supersim_defensive_tackle_chances` | 398 | 7 | 6 | covered (`franchise_supersim_b3487916`) |
| 129 | `supersim_defensive_tackle_chances/supersim_defensive_tackle_chances/supersim_zone_curl_flat_left` | `supersim_defensive_tackle_chances` | 402 | 9 | 8 | covered (`franchise_supersim_b3487916`) |
| 130 | `supersim_defensive_tackle_chances/supersim_defensive_tackle_chances/supersim_zone_curl_flat_right` | `supersim_defensive_tackle_chances` | 402 | 9 | 8 | covered (`franchise_supersim_b3487916`) |
| 131 | `supersim_defensive_tackle_chances/supersim_defensive_tackle_chances/supersim_zone_deep2_left` | `supersim_defensive_tackle_chances` | 398 | 7 | 6 | covered (`franchise_supersim_b3487916`) |
| 132 | `supersim_defensive_tackle_chances/supersim_defensive_tackle_chances/supersim_zone_deep2_right` | `supersim_defensive_tackle_chances` | 398 | 7 | 6 | covered (`franchise_supersim_b3487916`) |
| 133 | `supersim_defensive_tackle_chances/supersim_defensive_tackle_chances/supersim_zone_deep3_left` | `supersim_defensive_tackle_chances` | 398 | 10 | 9 | covered (`franchise_supersim_b3487916`) |
| 134 | `supersim_defensive_tackle_chances/supersim_defensive_tackle_chances/supersim_zone_deep3_middle` | `supersim_defensive_tackle_chances` | 400 | 10 | 9 | covered (`franchise_supersim_b3487916`) |
| 135 | `supersim_defensive_tackle_chances/supersim_defensive_tackle_chances/supersim_zone_deep3_right` | `supersim_defensive_tackle_chances` | 398 | 10 | 9 | covered (`franchise_supersim_b3487916`) |
| 136 | `supersim_defensive_tackle_chances/supersim_defensive_tackle_chances/supersim_zone_deep4_in_left` | `supersim_defensive_tackle_chances` | 400 | 9 | 8 | covered (`franchise_supersim_b3487916`) |
| 137 | `supersim_defensive_tackle_chances/supersim_defensive_tackle_chances/supersim_zone_deep4_in_right` | `supersim_defensive_tackle_chances` | 402 | 9 | 8 | covered (`franchise_supersim_b3487916`) |
| 138 | `supersim_defensive_tackle_chances/supersim_defensive_tackle_chances/supersim_zone_deep4_out_left` | `supersim_defensive_tackle_chances` | 402 | 7 | 6 | covered (`franchise_supersim_b3487916`) |
| 139 | `supersim_defensive_tackle_chances/supersim_defensive_tackle_chances/supersim_zone_deep4_out_right` | `supersim_defensive_tackle_chances` | 402 | 7 | 6 | covered (`franchise_supersim_b3487916`) |
| 140 | `supersim_defensive_tackle_chances/supersim_defensive_tackle_chances/supersim_zone_flat_left` | `supersim_defensive_tackle_chances` | 396 | 7 | 6 | covered (`franchise_supersim_b3487916`) |
| 141 | `supersim_defensive_tackle_chances/supersim_defensive_tackle_chances/supersim_zone_flat_right` | `supersim_defensive_tackle_chances` | 398 | 7 | 6 | covered (`franchise_supersim_b3487916`) |
| 142 | `supersim_defensive_tackle_chances/supersim_defensive_tackle_chances/supersim_zone_hook_deep_left` | `supersim_defensive_tackle_chances` | 402 | 6 | 5 | covered (`franchise_supersim_b3487916`) |
| 143 | `supersim_defensive_tackle_chances/supersim_defensive_tackle_chances/supersim_zone_hook_deep_middle` | `supersim_defensive_tackle_chances` | 404 | 10 | 9 | covered (`franchise_supersim_b3487916`) |
| 144 | `supersim_defensive_tackle_chances/supersim_defensive_tackle_chances/supersim_zone_hook_deep_right` | `supersim_defensive_tackle_chances` | 402 | 7 | 6 | covered (`franchise_supersim_b3487916`) |
| 145 | `supersim_defensive_tackle_chances/supersim_defensive_tackle_chances/supersim_zone_hook_medium_left` | `supersim_defensive_tackle_chances` | 404 | 7 | 6 | covered (`franchise_supersim_b3487916`) |
| 146 | `supersim_defensive_tackle_chances/supersim_defensive_tackle_chances/supersim_zone_hook_medium_middle` | `supersim_defensive_tackle_chances` | 406 | 10 | 9 | covered (`franchise_supersim_b3487916`) |
| 147 | `supersim_defensive_tackle_chances/supersim_defensive_tackle_chances/supersim_zone_hook_medium_right` | `supersim_defensive_tackle_chances` | 404 | 7 | 6 | covered (`franchise_supersim_b3487916`) |
| 148 | `supersim_defensive_tackle_chances/supersim_defensive_tackle_chances/supersim_zone_hook_short_left` | `supersim_defensive_tackle_chances` | 402 | 8 | 7 | covered (`franchise_supersim_b3487916`) |
| 149 | `supersim_defensive_tackle_chances/supersim_defensive_tackle_chances/supersim_zone_hook_short_middle` | `supersim_defensive_tackle_chances` | 404 | 9 | 8 | covered (`franchise_supersim_b3487916`) |
| 150 | `supersim_defensive_tackle_chances/supersim_defensive_tackle_chances/supersim_zone_hook_short_right` | `supersim_defensive_tackle_chances` | 404 | 8 | 7 | covered (`franchise_supersim_b3487916`) |
| 151 | `supersim_fatigue/supersim_fatigue/supersim_fatigue` | `supersim_fatigue` | 484 | 14 | 13 | covered (`franchise_supersim_b3487916`) |
| 152 | `supersim_fieldgoal_play/supersim_fieldgoal_play/supersim_fieldgoal_play` | `supersim_fieldgoal_play` | 360 | 6 | 5 | covered (`franchise_supersim_b3487916`) |
| 153 | `supersim_injury/supersim_injury/supersim_injury` | `supersim_injury` | 448 | 9 | 9 | covered (`franchise_supersim_b3487916`) |
| 154 | `supersim_pass_play/supersim_pass_play/supersim_pass_play` | `supersim_pass_play` | 458 | 21 | 20 | covered (`franchise_supersim_b3487916`) |
| 155 | `supersim_play_time/supersim_play_time/supersim_play_time` | `supersim_play_time` | 458 | 34 | 33 | covered (`franchise_supersim_b3487916`) |
| 156 | `supersim_punt_play/supersim_punt_play/supersim_punt_play` | `supersim_punt_play` | 378 | 10 | 10 | covered (`franchise_supersim_b3487916`) |
| 157 | `supersim_receiver_routes/supersim_receiver_routes/supersim_receiver_routes` | `supersim_receiver_routes` | 812 | 31 | 31 | covered (`franchise_supersim_b3487916`) |
| 158 | `supersim_run_play/supersim_run_play/supersim_run_play` | `supersim_run_play` | 358 | 9 | 8 | covered (`franchise_supersim_b3487916`) |
| 159 | `supersim_trait_conversion/supersim_trait_conversion/supersim_trait_conversion` | `supersim_trait_conversion` | 494 | 26 | 26 | covered (`franchise_supersim_b3487916`) |

</details>

## 5. Legacy FTC binaries (`4` records, `4` distinct payloads, `5,533,398 B` logical, `4,582,336 B` stored)

All 4 paths exist in `madden27_assets.sqlite`; **0 / 4** are ported (`FMENC001`, no plaintext on disk). Note that
`FranchiseMod1.3.fbmod` only carried `franchise-tuning-binary.ftc`; `2.2` added the other three.

| # | Legacy path | Logical B | SHA1 (header) | Flags | In `1.3`? | Status |
|---|---|---:|---|---|---|---|
| 1 | `common/franchise/frantkdata/0/franchise-expression-binary.ftc` | 255,599 | `11941bc88188e733…` | `0x8` | no (added in 2.2) | unported (missing plaintext) |
| 2 | `common/franchise/frantkdata/0/franchise-franchise-binary.ftc` | 2,786,497 | `f7ac4051ab3ef5e5…` | `0x8` | no (added in 2.2) | unported (missing plaintext) |
| 3 | `common/franchise/frantkdata/0/franchise-league-binary.ftc` | 150,861 | `89b8a1af53f91292…` | `0x8` | no (added in 2.2) | unported (missing plaintext) |
| 4 | `common/franchise/frantkdata/0/franchise-tuning-binary.ftc` | 2,340,441 | `abee94880b6e212e…` | `0x8` | yes | unported (missing plaintext) |

## 6. Legacy AI Lua scripts (`7` records, `7` distinct payloads, `280,574 B` logical, `32,488 B` stored)

All 7 paths exist in `madden27_assets.sqlite`; **0 / 7** are ported (`FMENC001`, no plaintext on disk). Cross-checking
headers against `SabosMaddenGameplayMod1.2.1.fbmod` shows `defense_timeout.lua` and `libfile_common.lua` share the same
header SHA1 as Gameplay 1.2.1, while the other 5 differ.

| # | Legacy path | Logical B | SHA1 (header) | Flags | Matches Gameplay 1.2.1 SHA1? | Status |
|---|---|---:|---|---|---|---|
| 1 | `common/luascripts/defense.lua` | 39,837 | `4077c24ac88da29c…` | `0x8` | no (differs) | unported (missing plaintext) |
| 2 | `common/luascripts/defense_timeout.lua` | 7,989 | `de1e1a991265274e…` | `0x8` | yes | unported (missing plaintext) |
| 3 | `common/luascripts/libfile_common.lua` | 2,363 | `ba65db1131802e7c…` | `0x8` | yes | unported (missing plaintext) |
| 4 | `common/luascripts/offense.lua` | 174,820 | `ebd19df51fbcb384…` | `0x8` | no (differs) | unported (missing plaintext) |
| 5 | `common/luascripts/offense_audible.lua` | 15,532 | `22242c0a5a170389…` | `0x8` | no (differs) | unported (missing plaintext) |
| 6 | `common/luascripts/offense_kicktypes.lua` | 2,460 | `e6bc3add7a6e0d98…` | `0x8` | no (differs) | unported (missing plaintext) |
| 7 | `common/luascripts/offense_timeout.lua` | 37,573 | `11ae7774bbc4a95d…` | `0x8` | no (differs) | unported (missing plaintext) |

## 7. Legacy Playbook XMLs (`264` records, `229` distinct payloads, `144,739,082 B` logical summed over records, `124,809,987 B` distinct logical, `3,679,784 B` stored)

- **Offensive playbooks (`playbook_off-*.xml`):** **156** records, **156** distinct payloads, **`100,028,682 B` logical (summed over records; equal to distinct because every record is its own payload)**.
- **Defensive playbooks (`playbook_def-*.xml`):** **108** records, **73** distinct payloads (**31** shared-payload groups across **66** records), **`44,710,400 B` logical summed over records, `24,781,305 B` distinct**.
- All **264 / 264** paths exist in `madden27_assets.sqlite`; **0 / 264** are ported (`FMENC001`, no plaintext on disk).

<details>
<summary>All 264 playbook XML records (path, logical bytes, data index, SHA1 prefix)</summary>

| # | Legacy path | Logical B | Data index | SHA1 (header) | Status |
|---|---|---:|---:|---|---|
| 1 | `common/franchise/playbooks/playbook_def-000.xml` | 563,080 | 166 | `e023cecf8301cdff…` | unported (missing plaintext) |
| 2 | `common/franchise/playbooks/playbook_def-001.xml` | 542,699 | 169 | `03fb62bc7b26951a…` | unported (missing plaintext) |
| 3 | `common/franchise/playbooks/playbook_def-002.xml` | 492,110 | 168 | `30055279dff86cda…` | unported (missing plaintext) |
| 4 | `common/franchise/playbooks/playbook_def-003.xml` | 492,110 | 168 | `30055279dff86cda…` | unported (missing plaintext) |
| 5 | `common/franchise/playbooks/playbook_def-004.xml` | 538,658 | 171 | `2223fa9fd7222da1…` | unported (missing plaintext) |
| 6 | `common/franchise/playbooks/playbook_def-005.xml` | 502,232 | 173 | `6529638e1209811f…` | unported (missing plaintext) |
| 7 | `common/franchise/playbooks/playbook_def-006.xml` | 556,089 | 174 | `b8d4e8f0a1551a68…` | unported (missing plaintext) |
| 8 | `common/franchise/playbooks/playbook_def-007.xml` | 586,987 | 175 | `667b628244752e56…` | unported (missing plaintext) |
| 9 | `common/franchise/playbooks/playbook_def-008.xml` | 557,099 | 176 | `efea6a06cb747305…` | unported (missing plaintext) |
| 10 | `common/franchise/playbooks/playbook_def-009.xml` | 598,055 | 177 | `0d766bfe542fab81…` | unported (missing plaintext) |
| 11 | `common/franchise/playbooks/playbook_def-010.xml` | 599,443 | 178 | `6deb433d306d2e2e…` | unported (missing plaintext) |
| 12 | `common/franchise/playbooks/playbook_def-011.xml` | 646,841 | 179 | `b38e3d3c8479ac0e…` | unported (missing plaintext) |
| 13 | `common/franchise/playbooks/playbook_def-012.xml` | 599,443 | 180 | `3a5b701eb88ada23…` | unported (missing plaintext) |
| 14 | `common/franchise/playbooks/playbook_def-013.xml` | 542,894 | 181 | `7616f34921ad9847…` | unported (missing plaintext) |
| 15 | `common/franchise/playbooks/playbook_def-014.xml` | 523,234 | 182 | `93e79a9a280b0d8e…` | unported (missing plaintext) |
| 16 | `common/franchise/playbooks/playbook_def-015.xml` | 558,743 | 183 | `ac9956deed74277c…` | unported (missing plaintext) |
| 17 | `common/franchise/playbooks/playbook_def-016.xml` | 594,024 | 184 | `b161d5102a699df1…` | unported (missing plaintext) |
| 18 | `common/franchise/playbooks/playbook_def-017.xml` | 505,440 | 185 | `d7682319317469d6…` | unported (missing plaintext) |
| 19 | `common/franchise/playbooks/playbook_def-018.xml` | 540,377 | 186 | `0331764adb020d8c…` | unported (missing plaintext) |
| 20 | `common/franchise/playbooks/playbook_def-019.xml` | 556,089 | 174 | `b8d4e8f0a1551a68…` | unported (missing plaintext) |
| 21 | `common/franchise/playbooks/playbook_def-020.xml` | 518,168 | 187 | `45d71e3f332052e5…` | unported (missing plaintext) |
| 22 | `common/franchise/playbooks/playbook_def-021.xml` | 622,015 | 188 | `6481ca8c71259aea…` | unported (missing plaintext) |
| 23 | `common/franchise/playbooks/playbook_def-022.xml` | 597,400 | 189 | `d3e0b58795952f00…` | unported (missing plaintext) |
| 24 | `common/franchise/playbooks/playbook_def-023.xml` | 594,986 | 190 | `cd5ae256c12e26c7…` | unported (missing plaintext) |
| 25 | `common/franchise/playbooks/playbook_def-024.xml` | 647,004 | 191 | `be6e943a0af933c1…` | unported (missing plaintext) |
| 26 | `common/franchise/playbooks/playbook_def-025.xml` | 673,326 | 192 | `0b15a820f73fa82b…` | unported (missing plaintext) |
| 27 | `common/franchise/playbooks/playbook_def-026.xml` | 657,224 | 193 | `75d436629bdb4340…` | unported (missing plaintext) |
| 28 | `common/franchise/playbooks/playbook_def-027.xml` | 696,504 | 194 | `3ad681a3fd81f2f9…` | unported (missing plaintext) |
| 29 | `common/franchise/playbooks/playbook_def-028.xml` | 591,418 | 195 | `0cfc0c33252d745e…` | unported (missing plaintext) |
| 30 | `common/franchise/playbooks/playbook_def-029.xml` | 480,853 | 196 | `573535ad3d4a4170…` | unported (missing plaintext) |
| 31 | `common/franchise/playbooks/playbook_def-030.xml` | 673,326 | 197 | `d4d1f10717dd35a2…` | unported (missing plaintext) |
| 32 | `common/franchise/playbooks/playbook_def-031.xml` | 575,086 | 198 | `e6b733f55a5602f0…` | unported (missing plaintext) |
| 33 | `common/franchise/playbooks/playbook_def-032.xml` | 466,221 | 199 | `053c1c7afccda4d4…` | unported (missing plaintext) |
| 34 | `common/franchise/playbooks/playbook_def-033.xml` | 456,049 | 200 | `33059865e59c9611…` | unported (missing plaintext) |
| 35 | `common/franchise/playbooks/playbook_def-034.xml` | 465,879 | 201 | `60425c8521ff13cd…` | unported (missing plaintext) |
| 36 | `common/franchise/playbooks/playbook_def-035.xml` | 367,530 | 204 | `99e508b35df7fb7c…` | unported (missing plaintext) |
| 37 | `common/franchise/playbooks/playbook_def-036.xml` | 452,633 | 205 | `8fc0b0b5a59ae815…` | unported (missing plaintext) |
| 38 | `common/franchise/playbooks/playbook_def-100.xml` | 563,080 | 166 | `e023cecf8301cdff…` | unported (missing plaintext) |
| 39 | `common/franchise/playbooks/playbook_def-101.xml` | 542,699 | 169 | `03fb62bc7b26951a…` | unported (missing plaintext) |
| 40 | `common/franchise/playbooks/playbook_def-102.xml` | 492,110 | 168 | `30055279dff86cda…` | unported (missing plaintext) |
| 41 | `common/franchise/playbooks/playbook_def-103.xml` | 492,110 | 168 | `30055279dff86cda…` | unported (missing plaintext) |
| 42 | `common/franchise/playbooks/playbook_def-104.xml` | 538,658 | 171 | `2223fa9fd7222da1…` | unported (missing plaintext) |
| 43 | `common/franchise/playbooks/playbook_def-105.xml` | 502,232 | 173 | `6529638e1209811f…` | unported (missing plaintext) |
| 44 | `common/franchise/playbooks/playbook_def-106.xml` | 556,089 | 174 | `b8d4e8f0a1551a68…` | unported (missing plaintext) |
| 45 | `common/franchise/playbooks/playbook_def-107.xml` | 586,987 | 175 | `667b628244752e56…` | unported (missing plaintext) |
| 46 | `common/franchise/playbooks/playbook_def-108.xml` | 557,099 | 176 | `efea6a06cb747305…` | unported (missing plaintext) |
| 47 | `common/franchise/playbooks/playbook_def-109.xml` | 598,055 | 177 | `0d766bfe542fab81…` | unported (missing plaintext) |
| 48 | `common/franchise/playbooks/playbook_def-110.xml` | 599,443 | 178 | `6deb433d306d2e2e…` | unported (missing plaintext) |
| 49 | `common/franchise/playbooks/playbook_def-111.xml` | 646,841 | 179 | `b38e3d3c8479ac0e…` | unported (missing plaintext) |
| 50 | `common/franchise/playbooks/playbook_def-112.xml` | 599,443 | 180 | `3a5b701eb88ada23…` | unported (missing plaintext) |
| 51 | `common/franchise/playbooks/playbook_def-113.xml` | 542,894 | 181 | `7616f34921ad9847…` | unported (missing plaintext) |
| 52 | `common/franchise/playbooks/playbook_def-114.xml` | 523,234 | 182 | `93e79a9a280b0d8e…` | unported (missing plaintext) |
| 53 | `common/franchise/playbooks/playbook_def-115.xml` | 558,743 | 183 | `ac9956deed74277c…` | unported (missing plaintext) |
| 54 | `common/franchise/playbooks/playbook_def-116.xml` | 594,024 | 184 | `b161d5102a699df1…` | unported (missing plaintext) |
| 55 | `common/franchise/playbooks/playbook_def-117.xml` | 505,440 | 185 | `d7682319317469d6…` | unported (missing plaintext) |
| 56 | `common/franchise/playbooks/playbook_def-118.xml` | 540,377 | 186 | `0331764adb020d8c…` | unported (missing plaintext) |
| 57 | `common/franchise/playbooks/playbook_def-119.xml` | 556,089 | 174 | `b8d4e8f0a1551a68…` | unported (missing plaintext) |
| 58 | `common/franchise/playbooks/playbook_def-120.xml` | 518,168 | 187 | `45d71e3f332052e5…` | unported (missing plaintext) |
| 59 | `common/franchise/playbooks/playbook_def-121.xml` | 622,015 | 188 | `6481ca8c71259aea…` | unported (missing plaintext) |
| 60 | `common/franchise/playbooks/playbook_def-122.xml` | 597,400 | 189 | `d3e0b58795952f00…` | unported (missing plaintext) |
| 61 | `common/franchise/playbooks/playbook_def-123.xml` | 594,986 | 190 | `cd5ae256c12e26c7…` | unported (missing plaintext) |
| 62 | `common/franchise/playbooks/playbook_def-124.xml` | 647,004 | 191 | `be6e943a0af933c1…` | unported (missing plaintext) |
| 63 | `common/franchise/playbooks/playbook_def-125.xml` | 673,326 | 192 | `0b15a820f73fa82b…` | unported (missing plaintext) |
| 64 | `common/franchise/playbooks/playbook_def-126.xml` | 657,224 | 193 | `75d436629bdb4340…` | unported (missing plaintext) |
| 65 | `common/franchise/playbooks/playbook_def-127.xml` | 696,504 | 194 | `3ad681a3fd81f2f9…` | unported (missing plaintext) |
| 66 | `common/franchise/playbooks/playbook_def-128.xml` | 591,418 | 195 | `0cfc0c33252d745e…` | unported (missing plaintext) |
| 67 | `common/franchise/playbooks/playbook_def-129.xml` | 480,853 | 196 | `573535ad3d4a4170…` | unported (missing plaintext) |
| 68 | `common/franchise/playbooks/playbook_def-130.xml` | 673,326 | 197 | `d4d1f10717dd35a2…` | unported (missing plaintext) |
| 69 | `common/franchise/playbooks/playbook_def-131.xml` | 575,086 | 198 | `e6b733f55a5602f0…` | unported (missing plaintext) |
| 70 | `common/franchise/playbooks/playbook_def-141.xml` | 448,909 | 208 | `7e4e0699b5823552…` | unported (missing plaintext) |
| 71 | `common/franchise/playbooks/playbook_def-142.xml` | 457,939 | 209 | `333d234e866c96b2…` | unported (missing plaintext) |
| 72 | `common/franchise/playbooks/playbook_def-143.xml` | 457,939 | 209 | `333d234e866c96b2…` | unported (missing plaintext) |
| 73 | `common/franchise/playbooks/playbook_def-153.xml` | 77,676 | 210 | `0dafc0d65742e380…` | unported (missing plaintext) |
| 74 | `common/franchise/playbooks/playbook_def-154.xml` | 69,536 | 211 | `8c469e0333f36182…` | unported (missing plaintext) |
| 75 | `common/franchise/playbooks/playbook_def-155.xml` | 76,366 | 212 | `5904c0808619dfdb…` | unported (missing plaintext) |
| 76 | `common/franchise/playbooks/playbook_def-156.xml` | 49,102 | 213 | `541d8783e1a1b910…` | unported (missing plaintext) |
| 77 | `common/franchise/playbooks/playbook_def-157.xml` | 46,257 | 214 | `39272c00f0f69538…` | unported (missing plaintext) |
| 78 | `common/franchise/playbooks/playbook_def-158.xml` | 67,148 | 215 | `73c2eae37422d545…` | unported (missing plaintext) |
| 79 | `common/franchise/playbooks/playbook_def-159.xml` | 79,771 | 216 | `a0bc628a3061e80b…` | unported (missing plaintext) |
| 80 | `common/franchise/playbooks/playbook_def-160.xml` | 77,796 | 217 | `10ceedfe0135fb3d…` | unported (missing plaintext) |
| 81 | `common/franchise/playbooks/playbook_def-161.xml` | 54,221 | 218 | `f1143da1669f005e…` | unported (missing plaintext) |
| 82 | `common/franchise/playbooks/playbook_def-162.xml` | 82,842 | 219 | `21549a5ba1490bbc…` | unported (missing plaintext) |
| 83 | `common/franchise/playbooks/playbook_def-163.xml` | 63,948 | 220 | `8627dec666d0d24a…` | unported (missing plaintext) |
| 84 | `common/franchise/playbooks/playbook_def-164.xml` | 54,125 | 221 | `86be55a8945b596a…` | unported (missing plaintext) |
| 85 | `common/franchise/playbooks/playbook_def-192.xml` | 52,306 | 222 | `21fd803a0340cd00…` | unported (missing plaintext) |
| 86 | `common/franchise/playbooks/playbook_def-194.xml` | 287,549 | 223 | `937bf94817b49ad5…` | unported (missing plaintext) |
| 87 | `common/franchise/playbooks/playbook_def-197.xml` | 56,831 | 224 | `05db688f322553d7…` | unported (missing plaintext) |
| 88 | `common/franchise/playbooks/playbook_def-336.xml` | 454,373 | 225 | `c52cf39a1f6dca92…` | unported (missing plaintext) |
| 89 | `common/franchise/playbooks/playbook_def-337.xml` | 464,444 | 226 | `9fd42031aca4520b…` | unported (missing plaintext) |
| 90 | `common/franchise/playbooks/playbook_def-338.xml` | 464,102 | 227 | `ba2adadb6784e6ee…` | unported (missing plaintext) |
| 91 | `common/franchise/playbooks/playbook_def-343.xml` | 367,041 | 228 | `b617a95549a5ac9b…` | unported (missing plaintext) |
| 92 | `common/franchise/playbooks/playbook_def-344.xml` | 452,570 | 229 | `a670da5318bba944…` | unported (missing plaintext) |
| 93 | `common/franchise/playbooks/playbook_def-368.xml` | 41,937 | 230 | `f84d61b193c74594…` | unported (missing plaintext) |
| 94 | `common/franchise/playbooks/playbook_def-369.xml` | 56,798 | 231 | `df7bb98fd87fa24f…` | unported (missing plaintext) |
| 95 | `common/franchise/playbooks/playbook_def-370.xml` | 52,010 | 232 | `20c1022b2bf75082…` | unported (missing plaintext) |
| 96 | `common/franchise/playbooks/playbook_def-371.xml` | 39,756 | 233 | `f5e72e280bcf3455…` | unported (missing plaintext) |
| 97 | `common/franchise/playbooks/playbook_def-372.xml` | 58,286 | 234 | `43aba2c40dfe655e…` | unported (missing plaintext) |
| 98 | `common/franchise/playbooks/playbook_def-373.xml` | 52,116 | 235 | `c60fbf337bbdfedb…` | unported (missing plaintext) |
| 99 | `common/franchise/playbooks/playbook_def-374.xml` | 56,779 | 236 | `20ec5f05a71e2a44…` | unported (missing plaintext) |
| 100 | `common/franchise/playbooks/playbook_def-375.xml` | 61,454 | 237 | `00c3ee23fa8b983b…` | unported (missing plaintext) |
| 101 | `common/franchise/playbooks/playbook_def-376.xml` | 66,441 | 238 | `61422db4812ec238…` | unported (missing plaintext) |
| 102 | `common/franchise/playbooks/playbook_def-377.xml` | 75,083 | 239 | `1d21a0ee001da915…` | unported (missing plaintext) |
| 103 | `common/franchise/playbooks/playbook_def-378.xml` | 75,625 | 240 | `ecf3545f5552e8de…` | unported (missing plaintext) |
| 104 | `common/franchise/playbooks/playbook_def-379.xml` | 75,339 | 241 | `3502ea7b198fd74e…` | unported (missing plaintext) |
| 105 | `common/franchise/playbooks/playbook_def-381.xml` | 36,346 | 242 | `75089735e6d104dc…` | unported (missing plaintext) |
| 106 | `common/franchise/playbooks/playbook_def-451.xml` | 52,089 | 243 | `0b10ec990c62a602…` | unported (missing plaintext) |
| 107 | `common/franchise/playbooks/playbook_def-452.xml` | 41,395 | 244 | `d04cd56959c16c31…` | unported (missing plaintext) |
| 108 | `common/franchise/playbooks/playbook_def-453.xml` | 51,929 | 245 | `df9b0ea33d1d3eee…` | unported (missing plaintext) |
| 109 | `common/franchise/playbooks/playbook_off-000.xml` | 1,272,957 | 246 | `8900b853cd3b07f9…` | unported (missing plaintext) |
| 110 | `common/franchise/playbooks/playbook_off-001.xml` | 1,234,371 | 247 | `08af6faccb73fbfd…` | unported (missing plaintext) |
| 111 | `common/franchise/playbooks/playbook_off-002.xml` | 1,259,591 | 248 | `0de57fac3a3c00d9…` | unported (missing plaintext) |
| 112 | `common/franchise/playbooks/playbook_off-003.xml` | 1,191,448 | 249 | `6ff188034554b040…` | unported (missing plaintext) |
| 113 | `common/franchise/playbooks/playbook_off-004.xml` | 1,011,368 | 250 | `214216922479c249…` | unported (missing plaintext) |
| 114 | `common/franchise/playbooks/playbook_off-005.xml` | 1,019,264 | 251 | `325f3b12f5b1f43e…` | unported (missing plaintext) |
| 115 | `common/franchise/playbooks/playbook_off-006.xml` | 1,270,265 | 252 | `8a3ddf115bb28934…` | unported (missing plaintext) |
| 116 | `common/franchise/playbooks/playbook_off-007.xml` | 1,295,876 | 253 | `ac2b3ec44c687f1f…` | unported (missing plaintext) |
| 117 | `common/franchise/playbooks/playbook_off-008.xml` | 1,019,642 | 254 | `2e182706f8ffe9f1…` | unported (missing plaintext) |
| 118 | `common/franchise/playbooks/playbook_off-009.xml` | 999,878 | 255 | `5229026a34894c1e…` | unported (missing plaintext) |
| 119 | `common/franchise/playbooks/playbook_off-010.xml` | 1,005,258 | 256 | `8ace8ad03ca8a15b…` | unported (missing plaintext) |
| 120 | `common/franchise/playbooks/playbook_off-011.xml` | 1,266,208 | 257 | `14eb2552c9ea84c1…` | unported (missing plaintext) |
| 121 | `common/franchise/playbooks/playbook_off-012.xml` | 1,006,356 | 258 | `02cb9da179604d0f…` | unported (missing plaintext) |
| 122 | `common/franchise/playbooks/playbook_off-013.xml` | 1,017,087 | 259 | `700a1aa0a6e88b55…` | unported (missing plaintext) |
| 123 | `common/franchise/playbooks/playbook_off-014.xml` | 1,231,328 | 260 | `edb6c590890bc733…` | unported (missing plaintext) |
| 124 | `common/franchise/playbooks/playbook_off-015.xml` | 1,013,240 | 261 | `6f7c653ecd400fae…` | unported (missing plaintext) |
| 125 | `common/franchise/playbooks/playbook_off-016.xml` | 963,060 | 262 | `b4a25593f139a849…` | unported (missing plaintext) |
| 126 | `common/franchise/playbooks/playbook_off-017.xml` | 1,251,493 | 263 | `624c057bfdef101e…` | unported (missing plaintext) |
| 127 | `common/franchise/playbooks/playbook_off-018.xml` | 1,241,160 | 264 | `d134bd583cdf5650…` | unported (missing plaintext) |
| 128 | `common/franchise/playbooks/playbook_off-019.xml` | 1,283,145 | 265 | `bc607734a3a749be…` | unported (missing plaintext) |
| 129 | `common/franchise/playbooks/playbook_off-020.xml` | 995,556 | 266 | `3752531be1ff7625…` | unported (missing plaintext) |
| 130 | `common/franchise/playbooks/playbook_off-021.xml` | 1,242,028 | 267 | `f0025cd7ff278e6b…` | unported (missing plaintext) |
| 131 | `common/franchise/playbooks/playbook_off-022.xml` | 1,274,592 | 268 | `d0be3a251fe482a1…` | unported (missing plaintext) |
| 132 | `common/franchise/playbooks/playbook_off-023.xml` | 1,221,767 | 269 | `24b5130a1b73b94c…` | unported (missing plaintext) |
| 133 | `common/franchise/playbooks/playbook_off-024.xml` | 992,218 | 270 | `fc3940e6aeffe9f6…` | unported (missing plaintext) |
| 134 | `common/franchise/playbooks/playbook_off-025.xml` | 1,000,528 | 271 | `5292b472da6cbadf…` | unported (missing plaintext) |
| 135 | `common/franchise/playbooks/playbook_off-026.xml` | 971,428 | 272 | `8a3cad2ca231635d…` | unported (missing plaintext) |
| 136 | `common/franchise/playbooks/playbook_off-027.xml` | 1,237,743 | 273 | `51ceb4758141f734…` | unported (missing plaintext) |
| 137 | `common/franchise/playbooks/playbook_off-028.xml` | 990,389 | 274 | `c679f8b7d64bfd86…` | unported (missing plaintext) |
| 138 | `common/franchise/playbooks/playbook_off-029.xml` | 973,617 | 275 | `9b329073ce0defd0…` | unported (missing plaintext) |
| 139 | `common/franchise/playbooks/playbook_off-030.xml` | 1,299,950 | 276 | `a0cbef2b9827fcd9…` | unported (missing plaintext) |
| 140 | `common/franchise/playbooks/playbook_off-031.xml` | 1,009,733 | 277 | `7879b8fd73e6a62f…` | unported (missing plaintext) |
| 141 | `common/franchise/playbooks/playbook_off-032.xml` | 831,720 | 278 | `e0bb0c047dfbc250…` | unported (missing plaintext) |
| 142 | `common/franchise/playbooks/playbook_off-033.xml` | 1,211,880 | 279 | `f929af13c07583c7…` | unported (missing plaintext) |
| 143 | `common/franchise/playbooks/playbook_off-034.xml` | 951,398 | 280 | `293f7252c9ca8c93…` | unported (missing plaintext) |
| 144 | `common/franchise/playbooks/playbook_off-035.xml` | 793,935 | 281 | `e30cb9185a1efb7e…` | unported (missing plaintext) |
| 145 | `common/franchise/playbooks/playbook_off-036.xml` | 950,314 | 282 | `d26f3fb273c24063…` | unported (missing plaintext) |
| 146 | `common/franchise/playbooks/playbook_off-037.xml` | 902,054 | 283 | `2e071346d74f6529…` | unported (missing plaintext) |
| 147 | `common/franchise/playbooks/playbook_off-038.xml` | 1,102,394 | 284 | `0bcaf10abb2a862a…` | unported (missing plaintext) |
| 148 | `common/franchise/playbooks/playbook_off-039.xml` | 805,088 | 285 | `ebe445f003de66bb…` | unported (missing plaintext) |
| 149 | `common/franchise/playbooks/playbook_off-040.xml` | 130 | 286 | `c91ad19b9df38fdd…` | unported (missing plaintext) |
| 150 | `common/franchise/playbooks/playbook_off-048.xml` | 829,699 | 287 | `c179022112160e3f…` | unported (missing plaintext) |
| 151 | `common/franchise/playbooks/playbook_off-049.xml` | 561,965 | 288 | `55c7fe0cf3efb3c3…` | unported (missing plaintext) |
| 152 | `common/franchise/playbooks/playbook_off-080.xml` | 509,811 | 289 | `a4ec271304a9c70b…` | unported (missing plaintext) |
| 153 | `common/franchise/playbooks/playbook_off-081.xml` | 549,803 | 290 | `f680aaa92935c429…` | unported (missing plaintext) |
| 154 | `common/franchise/playbooks/playbook_off-082.xml` | 282,563 | 291 | `d1b4328e88904d36…` | unported (missing plaintext) |
| 155 | `common/franchise/playbooks/playbook_off-083.xml` | 271,858 | 292 | `d5c0f34447950991…` | unported (missing plaintext) |
| 156 | `common/franchise/playbooks/playbook_off-090.xml` | 784,447 | 293 | `f8e3fa17fbdda043…` | unported (missing plaintext) |
| 157 | `common/franchise/playbooks/playbook_off-100.xml` | 948,898 | 294 | `7943f645beac0822…` | unported (missing plaintext) |
| 158 | `common/franchise/playbooks/playbook_off-101.xml` | 961,136 | 295 | `7ee576fac5974bec…` | unported (missing plaintext) |
| 159 | `common/franchise/playbooks/playbook_off-102.xml` | 974,373 | 296 | `6e23c300da4a76ec…` | unported (missing plaintext) |
| 160 | `common/franchise/playbooks/playbook_off-103.xml` | 937,881 | 297 | `e660dc87bb9c35a5…` | unported (missing plaintext) |
| 161 | `common/franchise/playbooks/playbook_off-104.xml` | 954,117 | 298 | `48d549c14e4ac3a9…` | unported (missing plaintext) |
| 162 | `common/franchise/playbooks/playbook_off-105.xml` | 957,906 | 299 | `14e00c52f97b8f59…` | unported (missing plaintext) |
| 163 | `common/franchise/playbooks/playbook_off-106.xml` | 948,349 | 300 | `21653c1664bc47e9…` | unported (missing plaintext) |
| 164 | `common/franchise/playbooks/playbook_off-107.xml` | 912,327 | 301 | `5467485a9cd7404f…` | unported (missing plaintext) |
| 165 | `common/franchise/playbooks/playbook_off-108.xml` | 990,784 | 302 | `9ec57b63df450e05…` | unported (missing plaintext) |
| 166 | `common/franchise/playbooks/playbook_off-109.xml` | 899,141 | 303 | `0799189943cbcf4c…` | unported (missing plaintext) |
| 167 | `common/franchise/playbooks/playbook_off-110.xml` | 958,337 | 304 | `aa8b21c23f6caa31…` | unported (missing plaintext) |
| 168 | `common/franchise/playbooks/playbook_off-111.xml` | 916,282 | 305 | `71e68ccce60abb24…` | unported (missing plaintext) |
| 169 | `common/franchise/playbooks/playbook_off-112.xml` | 948,947 | 306 | `30c7a5e1ac618e38…` | unported (missing plaintext) |
| 170 | `common/franchise/playbooks/playbook_off-113.xml` | 966,489 | 307 | `819865fb196a4503…` | unported (missing plaintext) |
| 171 | `common/franchise/playbooks/playbook_off-114.xml` | 923,723 | 308 | `dabaa5d6e82dca9d…` | unported (missing plaintext) |
| 172 | `common/franchise/playbooks/playbook_off-115.xml` | 965,628 | 309 | `cad19a8173519d7b…` | unported (missing plaintext) |
| 173 | `common/franchise/playbooks/playbook_off-116.xml` | 904,859 | 310 | `ba29b6ebb2ef8381…` | unported (missing plaintext) |
| 174 | `common/franchise/playbooks/playbook_off-117.xml` | 916,159 | 311 | `14b74e679cc0db49…` | unported (missing plaintext) |
| 175 | `common/franchise/playbooks/playbook_off-118.xml` | 921,445 | 312 | `38018d3e724d7999…` | unported (missing plaintext) |
| 176 | `common/franchise/playbooks/playbook_off-119.xml` | 915,325 | 313 | `26a95eb28c09e363…` | unported (missing plaintext) |
| 177 | `common/franchise/playbooks/playbook_off-120.xml` | 922,207 | 314 | `19999beeb5f6595c…` | unported (missing plaintext) |
| 178 | `common/franchise/playbooks/playbook_off-121.xml` | 948,589 | 315 | `fb027a0f8eeee8db…` | unported (missing plaintext) |
| 179 | `common/franchise/playbooks/playbook_off-122.xml` | 898,757 | 316 | `667033fc854cea40…` | unported (missing plaintext) |
| 180 | `common/franchise/playbooks/playbook_off-123.xml` | 929,258 | 317 | `b7473be8cd6660d5…` | unported (missing plaintext) |
| 181 | `common/franchise/playbooks/playbook_off-124.xml` | 934,228 | 318 | `94b5da8b83887609…` | unported (missing plaintext) |
| 182 | `common/franchise/playbooks/playbook_off-125.xml` | 929,655 | 319 | `30c62ec74878512e…` | unported (missing plaintext) |
| 183 | `common/franchise/playbooks/playbook_off-126.xml` | 925,220 | 320 | `d8008e1449d4f166…` | unported (missing plaintext) |
| 184 | `common/franchise/playbooks/playbook_off-127.xml` | 923,150 | 321 | `b0404c896fabbb0d…` | unported (missing plaintext) |
| 185 | `common/franchise/playbooks/playbook_off-128.xml` | 914,331 | 322 | `1278670238142b62…` | unported (missing plaintext) |
| 186 | `common/franchise/playbooks/playbook_off-129.xml` | 908,089 | 323 | `e24b696c6ce46575…` | unported (missing plaintext) |
| 187 | `common/franchise/playbooks/playbook_off-130.xml` | 972,132 | 324 | `783bfba327ba17d6…` | unported (missing plaintext) |
| 188 | `common/franchise/playbooks/playbook_off-131.xml` | 925,839 | 325 | `49377fe7a04ae9a5…` | unported (missing plaintext) |
| 189 | `common/franchise/playbooks/playbook_off-132.xml` | 534,712 | 326 | `a5f1db932389f86d…` | unported (missing plaintext) |
| 190 | `common/franchise/playbooks/playbook_off-133.xml` | 542,981 | 327 | `5ba4393e231b7c31…` | unported (missing plaintext) |
| 191 | `common/franchise/playbooks/playbook_off-134.xml` | 494,739 | 328 | `172581af3226d239…` | unported (missing plaintext) |
| 192 | `common/franchise/playbooks/playbook_off-135.xml` | 497,024 | 329 | `adab3119653da5ee…` | unported (missing plaintext) |
| 193 | `common/franchise/playbooks/playbook_off-136.xml` | 571,806 | 330 | `07391504ba34e692…` | unported (missing plaintext) |
| 194 | `common/franchise/playbooks/playbook_off-137.xml` | 475,613 | 331 | `7e31ae4cc02476e2…` | unported (missing plaintext) |
| 195 | `common/franchise/playbooks/playbook_off-138.xml` | 472,738 | 332 | `666cdb1129b04422…` | unported (missing plaintext) |
| 196 | `common/franchise/playbooks/playbook_off-139.xml` | 564,364 | 333 | `fc6a13710fde9184…` | unported (missing plaintext) |
| 197 | `common/franchise/playbooks/playbook_off-140.xml` | 562,547 | 334 | `d302b6f760372f0e…` | unported (missing plaintext) |
| 198 | `common/franchise/playbooks/playbook_off-165.xml` | 62,505 | 335 | `e5e34437ede7e8ab…` | unported (missing plaintext) |
| 199 | `common/franchise/playbooks/playbook_off-166.xml` | 61,974 | 336 | `c846cdaeeab29c2a…` | unported (missing plaintext) |
| 200 | `common/franchise/playbooks/playbook_off-167.xml` | 54,656 | 337 | `cfbc13eead98d1e0…` | unported (missing plaintext) |
| 201 | `common/franchise/playbooks/playbook_off-168.xml` | 56,179 | 338 | `d41f8decf85598ba…` | unported (missing plaintext) |
| 202 | `common/franchise/playbooks/playbook_off-169.xml` | 57,710 | 339 | `71638149d3f9edea…` | unported (missing plaintext) |
| 203 | `common/franchise/playbooks/playbook_off-170.xml` | 61,388 | 340 | `9cfaa0f4a3c1c493…` | unported (missing plaintext) |
| 204 | `common/franchise/playbooks/playbook_off-171.xml` | 66,422 | 341 | `05dc7fb3623bd80f…` | unported (missing plaintext) |
| 205 | `common/franchise/playbooks/playbook_off-172.xml` | 62,431 | 342 | `0e2e59581d4cbbcd…` | unported (missing plaintext) |
| 206 | `common/franchise/playbooks/playbook_off-173.xml` | 47,666 | 343 | `b4f23fd546958536…` | unported (missing plaintext) |
| 207 | `common/franchise/playbooks/playbook_off-174.xml` | 57,856 | 344 | `8f045e1820688b38…` | unported (missing plaintext) |
| 208 | `common/franchise/playbooks/playbook_off-175.xml` | 57,758 | 345 | `94ae03a96f98c916…` | unported (missing plaintext) |
| 209 | `common/franchise/playbooks/playbook_off-176.xml` | 26,991 | 346 | `3d7bb731e6168486…` | unported (missing plaintext) |
| 210 | `common/franchise/playbooks/playbook_off-179.xml` | 720,490 | 347 | `cc6ca011ce20779a…` | unported (missing plaintext) |
| 211 | `common/franchise/playbooks/playbook_off-180.xml` | 890,362 | 348 | `10ede5eb833557dd…` | unported (missing plaintext) |
| 212 | `common/franchise/playbooks/playbook_off-181.xml` | 890,259 | 349 | `e86273e677d2226f…` | unported (missing plaintext) |
| 213 | `common/franchise/playbooks/playbook_off-183.xml` | 991,295 | 350 | `b406350807185bb6…` | unported (missing plaintext) |
| 214 | `common/franchise/playbooks/playbook_off-184.xml` | 55,058 | 351 | `34670ad87650fed5…` | unported (missing plaintext) |
| 215 | `common/franchise/playbooks/playbook_off-185.xml` | 65,024 | 352 | `8f0dcb19f1f671bf…` | unported (missing plaintext) |
| 216 | `common/franchise/playbooks/playbook_off-186.xml` | 56,977 | 353 | `948f54484b9eaaf3…` | unported (missing plaintext) |
| 217 | `common/franchise/playbooks/playbook_off-187.xml` | 51,351 | 354 | `f34c5ad931682a00…` | unported (missing plaintext) |
| 218 | `common/franchise/playbooks/playbook_off-188.xml` | 53,669 | 355 | `30bdbaf293b11a2c…` | unported (missing plaintext) |
| 219 | `common/franchise/playbooks/playbook_off-189.xml` | 57,017 | 356 | `82cc39c99d095623…` | unported (missing plaintext) |
| 220 | `common/franchise/playbooks/playbook_off-190.xml` | 52,193 | 357 | `6e5f545b2306ab2c…` | unported (missing plaintext) |
| 221 | `common/franchise/playbooks/playbook_off-191.xml` | 59,010 | 360 | `a57373ed9b680732…` | unported (missing plaintext) |
| 222 | `common/franchise/playbooks/playbook_off-193.xml` | 60,159 | 361 | `b219ca71568be728…` | unported (missing plaintext) |
| 223 | `common/franchise/playbooks/playbook_off-195.xml` | 504,719 | 362 | `30db82c62a199a56…` | unported (missing plaintext) |
| 224 | `common/franchise/playbooks/playbook_off-196.xml` | 60,176 | 363 | `46013ccf3d39a58a…` | unported (missing plaintext) |
| 225 | `common/franchise/playbooks/playbook_off-198.xml` | 486,072 | 366 | `7ab3822d1ad04bd2…` | unported (missing plaintext) |
| 226 | `common/franchise/playbooks/playbook_off-339.xml` | 530,377 | 367 | `abe8ec10992b13af…` | unported (missing plaintext) |
| 227 | `common/franchise/playbooks/playbook_off-340.xml` | 529,515 | 368 | `7b2442f8e18c9be1…` | unported (missing plaintext) |
| 228 | `common/franchise/playbooks/playbook_off-341.xml` | 530,702 | 369 | `de595a66429340c6…` | unported (missing plaintext) |
| 229 | `common/franchise/playbooks/playbook_off-342.xml` | 731,426 | 370 | `34dbbfda7717f0c0…` | unported (missing plaintext) |
| 230 | `common/franchise/playbooks/playbook_off-343.xml` | 716,861 | 371 | `3d6be329c3b19b0e…` | unported (missing plaintext) |
| 231 | `common/franchise/playbooks/playbook_off-344.xml` | 712,595 | 372 | `ca21a365b24e789c…` | unported (missing plaintext) |
| 232 | `common/franchise/playbooks/playbook_off-345.xml` | 540,472 | 373 | `de90d7a8875580a5…` | unported (missing plaintext) |
| 233 | `common/franchise/playbooks/playbook_off-346.xml` | 478,487 | 374 | `681544ac7d9e9255…` | unported (missing plaintext) |
| 234 | `common/franchise/playbooks/playbook_off-347.xml` | 522,231 | 375 | `907e1889c8f645d7…` | unported (missing plaintext) |
| 235 | `common/franchise/playbooks/playbook_off-348.xml` | 417,565 | 376 | `ef463212ce0797e8…` | unported (missing plaintext) |
| 236 | `common/franchise/playbooks/playbook_off-349.xml` | 407,549 | 377 | `ce1f33f0ea9d5b71…` | unported (missing plaintext) |
| 237 | `common/franchise/playbooks/playbook_off-350.xml` | 412,878 | 378 | `7e793286b22d775f…` | unported (missing plaintext) |
| 238 | `common/franchise/playbooks/playbook_off-351.xml` | 539,330 | 379 | `0bfcecad1769220d…` | unported (missing plaintext) |
| 239 | `common/franchise/playbooks/playbook_off-352.xml` | 536,539 | 380 | `7a0eab741b4f483e…` | unported (missing plaintext) |
| 240 | `common/franchise/playbooks/playbook_off-353.xml` | 536,817 | 381 | `5d6f67a97b314ea2…` | unported (missing plaintext) |
| 241 | `common/franchise/playbooks/playbook_off-354.xml` | 77,210 | 382 | `c9f01eea17b783be…` | unported (missing plaintext) |
| 242 | `common/franchise/playbooks/playbook_off-355.xml` | 63,645 | 383 | `78adc9edf264abbd…` | unported (missing plaintext) |
| 243 | `common/franchise/playbooks/playbook_off-356.xml` | 78,240 | 384 | `f381624db8f334bb…` | unported (missing plaintext) |
| 244 | `common/franchise/playbooks/playbook_off-357.xml` | 78,248 | 385 | `eef22c3c471d8912…` | unported (missing plaintext) |
| 245 | `common/franchise/playbooks/playbook_off-358.xml` | 76,870 | 386 | `1b9f8f833cac9c83…` | unported (missing plaintext) |
| 246 | `common/franchise/playbooks/playbook_off-359.xml` | 73,931 | 387 | `35ad40b9845d9aac…` | unported (missing plaintext) |
| 247 | `common/franchise/playbooks/playbook_off-360.xml` | 57,759 | 388 | `c6e2e7dd730d304c…` | unported (missing plaintext) |
| 248 | `common/franchise/playbooks/playbook_off-361.xml` | 65,039 | 389 | `eb09d6335acf5554…` | unported (missing plaintext) |
| 249 | `common/franchise/playbooks/playbook_off-362.xml` | 74,664 | 390 | `6bcd28f24f38cf82…` | unported (missing plaintext) |
| 250 | `common/franchise/playbooks/playbook_off-363.xml` | 67,512 | 391 | `91395e498c215a50…` | unported (missing plaintext) |
| 251 | `common/franchise/playbooks/playbook_off-364.xml` | 77,419 | 392 | `3ec6b0373bb2fd85…` | unported (missing plaintext) |
| 252 | `common/franchise/playbooks/playbook_off-365.xml` | 79,805 | 393 | `ca0e007e4fa6e344…` | unported (missing plaintext) |
| 253 | `common/franchise/playbooks/playbook_off-366.xml` | 65,222 | 394 | `6ec7994ebd0e5720…` | unported (missing plaintext) |
| 254 | `common/franchise/playbooks/playbook_off-367.xml` | 77,225 | 395 | `5830623138d2a10e…` | unported (missing plaintext) |
| 255 | `common/franchise/playbooks/playbook_off-380.xml` | 62,866 | 203 | `5673fcfb27a4a0bf…` | unported (missing plaintext) |
| 256 | `common/franchise/playbooks/playbook_off-382.xml` | 41,293 | 202 | `3de8a587d8161976…` | unported (missing plaintext) |
| 257 | `common/franchise/playbooks/playbook_off-383.xml` | 63,448 | 396 | `adc9ed896376d759…` | unported (missing plaintext) |
| 258 | `common/franchise/playbooks/playbook_off-384.xml` | 53,362 | 397 | `f09ce75781e916fd…` | unported (missing plaintext) |
| 259 | `common/franchise/playbooks/playbook_off-385.xml` | 56,546 | 167 | `72f774836093c7c0…` | unported (missing plaintext) |
| 260 | `common/franchise/playbooks/playbook_off-388.xml` | 81,992 | 359 | `3d5eddb2b6d25229…` | unported (missing plaintext) |
| 261 | `common/franchise/playbooks/playbook_off-450.xml` | 60,423 | 207 | `ae479d05d0bd3488…` | unported (missing plaintext) |
| 262 | `common/franchise/playbooks/playbook_off-454.xml` | 951,931 | 206 | `97e8c21309302444…` | unported (missing plaintext) |
| 263 | `common/franchise/playbooks/playbook_off-455.xml` | 852,235 | 358 | `d96606e98241be7f…` | unported (missing plaintext) |
| 264 | `common/franchise/playbooks/playbook_off-456.xml` | 849,398 | 172 | `54a6169c4b6b5ad7…` | unported (missing plaintext) |

</details>

## 8. Legacy Collectors & Embedded UI records (`3` collectors + `5` embedded)

### Legacy Collectors (`3` chunk records, handler `0xBD9BFB65`)

These are build-pinned merge manifests (`3487906`), **never** source payloads to copy:

| # | Chunk GUID | Collector user_data | Stored size | Header size | Note |
|---|---|---|---:|---:|---|
| 1 | `a6a740e5-779d-5fec-07d6-3743ecb46ab9` | `Collector (ContentShared/global/RtamStorages/Gamemode_Common)` | 14,008 | 13,936 | regenerated for `3487916` by `export-mod --legacy` |
| 2 | `f568fc7e-2c73-be06-fe45-632b2dc63ee5` | `Collector (ContentShared/global/RtamStorages/Gameplay_Common)` | 424 | 364 | regenerated for `3487916` by `export-mod --legacy` |
| 3 | `c20aadae-deae-e8d0-83b3-2397586161b9` | `Collector (UISharedData/global/RtamStorages/UIPreload/uipreload_blackbox)` | 424 | 364 | regenerated for `3487916` by `export-mod --legacy` |

**Stored size** is the compressed `FMENC001` blob (`data_size` in the `.fbmod` header); **header size** is the record's
declared `size` field, which is what this table used to report.

### Embedded slots (`5` records)

| # | Name | Data index | Size B | Encrypted? |
|---|---|---:|---:|---|
| 1 | `Icon` | 0 | 2,073 | FMENC001 |
| 2 | `Screenshot0` | -1 | 0 | empty (`index = -1`) |
| 3 | `Screenshot1` | -1 | 0 | empty (`index = -1`) |
| 4 | `Screenshot2` | -1 | 0 | empty (`index = -1`) |
| 5 | `Screenshot3` | -1 | 0 | empty (`index = -1`) |
