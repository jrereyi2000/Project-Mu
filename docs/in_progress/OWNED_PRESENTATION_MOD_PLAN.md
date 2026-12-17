# Project Mu: Owned Presentation Mod Plan

**Status:** built and on main (2026-11-19); **back in `docs/in_progress/` after audit `audit-c1` M-2153 and the U1 fix batch (2026-11-19).**
- **Offline P8-13 P1 D52 Mu-owned replacements (`fix-dyn-pres-owned-50`, M-5644, 2026-12-17; no PC/MMC/fbmod live run):** all **50** D51-unmapped residual specs are now **Mu-owned replacements** (`source_origin: owned`, no recovered-baseline payload staged or imported): **15 owned EBX** structural clones from real vanilla 3495249 templates (13 scorebug: 10 CBS custom HUD sub-widgets, CBS `scorehud_playerstats_mh_home`, TNF/SNF quarter-and-clock; 2 CBS ticker: `BottomlineTicker_SuperSimObserver_Shared` logic + `BottomlineTicker_GameWidget`) and **35 owned textures** with deterministic procedural BC7_UNORM mip-1 DX10 DDS art (12 CBS HUD, 9 FOX HUD, 3 FOX quarter-card, plus **11 reclassified** rows whose recovered payload is a TextureAsset EBX, not a widget: the 10 PlayoffWM2 corner EBX specs and CBS `scorehud_mh_tickerscorebox_cbs`, dims 960x220 / 276x224 preserved). New `tools/presentation_builder/owned.py` holds the recipe tables, deterministic pure-Python BC7 mode-6 encoder and pinned DDS SHAs; `metadata["owned_replacement"]` records template/template_type/rule, recovered provenance, art recipe, dims/format/mips, `asset_sha256` and PC evidence notes. `tests/fixtures/dynamic_presentation/owned_replacements_3495249.json` pins all 50 recipes/templates/pins; D51 fixture summary now mapped 72 / unmapped 0. `stage.py` generates the 35 owned DDS (`owned_generated_count: 35`, `converted_count: 33`, 99 baseline + 35 generated = 134 staged files, `deferred_count: 0`); `build.py` validates owned pins and does not auto-rewire owned recipes into vanilla roots; D35 17-path allow-list, owned-prefix gates, readback and 25 known media gaps unchanged. `build --dry-run --json` is now a **complete offline plan**: 226 specs, **374 harness steps, 0 deferred** (`ok: true`, `complete: true`, `status: "complete"`, CLI exit 0; `source_summary` 176 vanilla / 50 owned / 72 template-mapped; verbs `res-clone` 50, `texture-clone` 69, `import-texture` 69, `ebx-clone` 105, `ebx-set` 53, `ebx-rewire` 18, `ebx-dump` 8, `hud-conference-route` 1, `export-mod` 1). **PC evidence still needed (reported to JR + orchestrator-19):** custom CBS sub-widgets, TNF/SNF quarter-and-clock, ticker logic/widget graphs need live PC MmcHarness `ebx-dump` readback and/or authored root-graph wiring; live P1 export (`Mu Test`) and P2 Seat-1 visual acceptance remain owed; no `Mu_Presentation.fbmod` built/installed, `Mu Base`/`production.json`/packs/saves untouched. Supersedes the D51 "50 deferred" status: **226 specs = 176 vanilla + 50 owned, 0 recovered_mod, 0 deferred**.
- **Offline P8-13 P1 fixes: source model M-5581, texture payloads M-5590, D51 vanilla-template mapping M-5600 (2026-12-17):** `tools/presentation_builder` models `source_origin` (`vanilla` vs `recovered_mod`) + `source_recovered` and never claims a non-existent vanilla asset; JR's **D51 Option 2** maps **72 of 122** recovered specs to proven vanilla 3495249 templates (**60 `font_style`**, **8 scorebug EBX**, **4 CBS ticker EBX**) with `source_origin: vanilla`, canonical real `source_vanilla`, `source_recovered` provenance only, cleared `payload_rel`/`payload_sha256` (no recovered bytes staged or imported) and `metadata["vanilla_template_mapping"]`; **50 remain explicitly deferred** (**26 `ebx_clone` + 24 `texture_clone`**: 10 CBS custom HUD sub-widgets, CBS `scorehud_playerstats_mh_home`, TNF/SNF quarter-and-clock with no vanilla template, 13 PlayoffWM2 quarter-card assets, 3 CBS ticker assets, 21 custom CBS/FOX HUD textures) with exact blockers. The per-key table, index-verified template types and unmapped reasons are pinned in `tests/fixtures/dynamic_presentation/vanilla_template_mapping_3495249.json`; the 50 font rows use `content/ui/Fonts/Nordt-Medium`, all 57 texture payloads stage as deterministic format-preserving DX10 DDS (25 raw + 27 Oodle `.casrecord` + 5 isolated shared-logo MNF chunk/RES pairs; `converted_count: 57`), and `fox.watermark.logo` clones its vanilla template before `import-texture`. `build --dry-run --json` is an honest partial: **339 steps = 289 harness + 50 deferred gaps** (`complete: false`, `status: "partial"`, exit 2); `source_summary` 176 vanilla / 50 recovered_mod / 72 template-mapped; inventory totals **226 specs = 176 vanilla + 50 recovered_mod**; `deferred_count: 50` in staging. D35/owned-prefix gates and readback are unchanged; no PC/MMC/fbmod live run. Before P1 can export an acceptance-ready mod, the 50 D51-unmapped recovered assets need owned authored/generated recipes or JR's explicit raw-payload import ruling (TNF/SNF quarter-clocks also need vanilla HUD graph readback/PC evidence).
- **Audit and fix batch (2026-11-19, `audit-c1` M-2153 + `builder-83`):** **U3 PASS**; **U2 and U4 PASS WITH FINDINGS**; **U1 FAIL** (CS0136 at `MmcHarness.cs:3793`, so the harness did not compile, and the U1 tests asserted a Python fake's prints, so they passed anyway). JR ruled **D35**: the 17 `hud_selective` `original_identity` destinations (5 font RES, 12 CBS textures) are an **explicit, enumerated allow-list** — the harness may write exactly those paths, every other write stays under `mu/presentation/` or `mu/research/`, and each overwrite is recorded in the build's `qa.csv`. `builder-83` fixed the CS0136, implemented the D35 allow-list (`MmcHarness --allow-original-file`, `validate_manifest`'s write-target rule, `run_build` catching `HarnessError` and writing a refusal receipt, `qa.csv`), replaced the fake-based tests with a real `build.sh` compile test, a compile-failure regression and real-binary allow-list tests, and made the 49 deferred movie/flow specs report `deferred` with a `partial` receipt.
- **Still live-only (not met, queued behind `dp-probe-build`'s Probe A/B/C bundle):** the live `ebx-diag` receipt naming `3487906`'s missing class GUIDs on `ScoreHudWrapper`/`ScoreHud_MH`/`ScoreHud_MN`/`GameScoreSmallBannerWidget_MH`, the live `mu_presentation.fbmod` + `build_receipt.json` export, and the Seat-1 acceptance matrix. The live build also still has to prove the 17 name-collision-free clones and the staged font payloads (the `res-clone` verb carries the source RES bytes today; importing the staged TTF is not yet wired).
- **As built (Wave 1):** U1's C# changes (`ebx-diag`, `EbxWriterUnblock`/`RawRiffEbx`, `hud-conference-route`), U2's 275-entry manifest/stager (`tools/presentation_builder/{__init__,manifest,stage}.py`), and U3's `preflight.py` merged cleanly onto `main`; U1's live `bash tools/mmc_harness/build.sh` compile and live `MmcHarness.exe ebx-diag` run against build `3487906` could not execute inside the Linux sandbox (no `/mnt/c` or `wslpath`), so that Windows-interop compile/diagnostic step stays queued on the WSL PC before a live `mu_presentation.fbmod` export runs.
- **As built (Wave 2):** U4 (`tools/presentation_builder/{build,__main__}.py`, `tests/test_presentation_build.py`) landed with `build --dry-run` planning 384 harness steps + 49 explicit `manual_or_deferred_step` entries (`1` `flow_res`, `24` `movie_chunk`, `24` raw `.casrecord` `movie` `ebx_edit` specs lacking direct harness import verbs). U4 also flagged a pre-live-build prefix mismatch to reconcile before full PC export: U2's `manifest.py` keeps `hud_selective`'s 17 `original_identity` specs without a `mu/presentation/` prefix (`content/ui/fonts/cbs*_cbs` and `ui/screen/ingame/scorehud/.../*_cbs`), whereas U1's `MmcHarness.cs` `IsAllowedOwnedPrefix` requires `mu/presentation/` or `mu/research/` on `res-clone`/`texture-clone`. **Resolved 2026-11-19 by D35**: both sides now say the same thing explicitly — the 17 named paths are an enumerated allow-list in the harness, in `validate_manifest`, and in the build's `qa.csv`.
**Builds on:** `PROJECT_SPEC.md` §1.1, [`DYNAMIC_PRESENTATION_MOD_PLAN.md`](../_archive/DYNAMIC_PRESENTATION_MOD_PLAN.md) (predecessor exploration plan), [`DYNAMIC_PRESENTATION_HANDOFF.md`](../in_progress/DYNAMIC_PRESENTATION_HANDOFF.md), [`DYNAMIC_PRESENTATION_RESEARCH.md`](../in_progress/DYNAMIC_PRESENTATION_RESEARCH.md) §"Offline packaging boundary", [`MOD_APPLIED_ASSET_RECOVERY.md`](../reference/MOD_APPLIED_ASSET_RECOVERY.md), [`MOD_BUILDING.md`](../reference/MOD_BUILDING.md), [`MADDEN_FAILURES.md`](../reference/MADDEN_FAILURES.md) §6.

**Goal:** Replace spliced third-party scorebug and presentation mods with one self-maintained Mu presentation package (`Mu_Presentation.fbmod`) built deterministically from vanilla build-`3487906` EBX graphs and our owned visual/font binary payloads, so EA game updates no longer break our presentation stack silently or require manual upstream mod-splicing.

**Delivers:**
- Wave-0 `3487906` `EbxWriterRiff.GetClass` diagnostic and EBX-write fix in `tools/mmc_harness/MmcHarness.cs`, plus generalized `hud-conference-route` for the `3487906` 25-component `ScoreHudWrapper`
- `tools/presentation_builder/` (`manifest.py`, `stage.py`, `preflight.py`, `build.py`, `__main__.py`): manifest-driven staging of our recovered/owned CBS, FOX, TNF, SNF, and MNF assets, pre-run build-stamp/fingerprint verification, and fresh-project export of `data/mod_builds/mu_presentation/mu_presentation.fbmod`
- Synthetic unit tests (`tests/test_mmc_harness_presentation.py`, `tests/test_presentation_manifest.py`, `tests/test_presentation_preflight.py`, `tests/test_presentation_build.py`) and a live-PC acceptance brief reusing the `DYNAMIC_PRESENTATION_HANDOFF.md` Franchise matrix

**JR's answers (2026-11-19):**
- **D1 (Asset provenance):** Option A — keep the DDS textures, TTF fonts, and FMV/media payloads already recovered from normally-applied `ModData` (`verify_output/dynamic_presentation/2026-11-01/r4/applied_assets/` and `r5/`) as Mu's personal baseline (never decrypting `.fbmod` payloads and never redistributing upstream mods), while owning and rebuilding all EBX widget, wrapper, and routing graphs directly from live vanilla build `3487906`. Any texture or font slot remains individually swappable later.
- **D2 (Build 1 scope):** Core visual broadcast stack in Build 1 — 5-network scorebug textures (`CBS`, `FOX`, `TNF`, `SNF`, `MNF`), 5-link font chain (`RimeFontConfiguration → RimeTtfAsset → 0x063994C5 Font RES`), watermarks, quarter cards, banners, and matchup/replay/halftime movies. Team Logos (`CBS/FOX NFL Team Logos`) and Broadcast Music / Audio stay out of Build 1 (deferred to a follow-up after Build 1 passes live acceptance).
- **D3 (3487906 EBX writer blocker):** Include the Wave-0 spike in `tools/mmc_harness/` to diagnose and unblock `M-2110`'s `EbxWriterRiff.GetClass` failure on `ScoreHudWrapper`, `ScoreHud_MH`, `ScoreHud_MN`, and `GameScoreSmallBannerWidget_MH` instead of waiting passively on an external MMC update.

---

## 0. Survey (code facts that set the scope)

This plan is the **asset-ownership successor** to [`DYNAMIC_PRESENTATION_MOD_PLAN.md`](../_archive/DYNAMIC_PRESENTATION_MOD_PLAN.md). That plan investigated whether one static `.fbmod` could drive per-game broadcast switching without pack swaps; the 2026-11-18 EA patch (`3468304 → 3487906`) broke the upstream scorebug mods and invalidated the old `CombinedV41` baseline, forcing the shift to self-maintained builds.

| # | Fact (`file:line`) | Consequence |
|---|---|---|
| S1 | Both shipped scorebug mods (`M27_NFLScorebugs_FOX_v3.fbmod`, `M27_NFLScorebugs_CBS_v3.fbmod`) are stamped build `3468304` / fingerprint `f7fd7b7b82ebb659d33809e907f61fd38a3df855` against live `3487906` / `ea4ac90ba4ada460f8e9837e0b5d757a39e359a6`, with zero legacy collector records (`data/mod_builds/packaging_probe_REPORT.md:149-169`). | Upstream scorebugs failed on `3487906` due to asset re-serialization, not legacy collectors; splicing old `.fbmod` headers cannot survive updates. |
| S2 | At `3487906`, `EbxWriterRiff.GetClass(Guid)` throws `Nullable object must have a value` when writing `ScoreHudWrapper`, `ScoreHud_MH`, `ScoreHud_MN`, or `GameScoreSmallBannerWidget_MH` (`packaging_probe_REPORT.md:17-21,85-115`), while `ScoreHud_QuarterAndClock_MH`, `ScoreHud_TeamScore_MH`, `RimeFontStyle`, `RimeTtfAsset`, and textures still write. | **Hard Wave-0 blocker:** no mod that clones or edits the HUD wrapper, MH/MN HUDs, or banner widgets can be saved with stock MMC `1.1.0.7` until the missing `3487906` class GUID is diagnosed and unblocked. |
| S3 | Saved `CombinedV41.fbproject` from `3468304` decodes `ScoreHudWrapper` to `141` property connections / `931` events against native `3487906`'s `25` components / `86` properties / `130` events (`packaging_probe_REPORT.md:28-31,132-135`), and `HudAwayProbe` refuses non-`3468304` builds (`tools/mmc_harness/MmcHarness.cs:887`). | `CombinedV41` is dead; every owned build must start from a fresh `3487906` project and `hud-conference-route` must replace the `3468304`-locked `hud-away-probe`. |
| S4 | MMC encrypts every `.fbmod` payload with `FMENC001` (`MOD_REVERSE_ENGINEERING.md:13-20`); `tools/fbmod_inspect.py` reads headers only, and our exports must go through `FrostyProject.WriteToMod` (`MOD_BUILDING.md:27`, `MmcHarness.cs:1639`). | All builds emit encrypted `.fbmod` files through `MmcHarness.exe`; payload verification reads back decoded assets from the `.fbproject` before `export-mod` and checks headers via `fbmod_inspect`. |
| S5 | Decoded compiled assets from normally-applied `ModData` at `3468304` already exist on disk under `verify_output/dynamic_presentation/2026-11-01/r4/applied_assets/` and `r5/` (`cbs/decoded/`: 761, `fox/decoded/`: 758, `primetime_pregame/`, `hud_selective_plan.json:1-63`), per `MOD_APPLIED_ASSET_RECOVERY.md`. | Under D1, Build 1 stages DDS/TTF/FMV payloads from these recovered archives via explicit SHA-256 manifests without touching encrypted `.fbmod`s or redrawing ~70+ textures per network. |
| S6 | `M-1956 F2` established that **zero** shared visual textures across primetime mods are safe to layer: 121 of 126 shared names conflict, and all 5 `header_identical` logo `RES` records own conflicting anonymous DDS chunks (`DYNAMIC_PRESENTATION_RESEARCH.md:1113-1135`, `packaging_boundary_inventory.json:6-99`). | Every network must own isolated, namespaced clones (`mu/presentation/<network>/...`) for shared logos/textures; never layer source mods on top of each other. |
| S7 | `MmcHarness.cs:1121-1335` already implements `texture-clone` (patching `AssetNameHash = Utils.HashString64(name, true)` and chunk `H32`/`H64`), `res-clone` (raw SFNT `0x063994C5` Font RES, 16-byte zero meta, 0 chunks, `--register-font`), `ebx-rewire`, and `bundles`. | Binary texture/font cloning and `rimefontconfig` registration are ready; however, `M-2118` C1 flagged that keeping an unchanged TTF family name collides with vanilla, so owned TTFs must be distinguishable. |
| S8 | Full-namespace CBS texture cloning (`66` EBX / `33` RES / `28` chunks) exited before title in `r5` bisection, whereas `hud_selective_plan.json:1-63` (`28` cloned + `17` original-identity EBX, `17` RES, `12` chunks, `833` records) reached title and rendered CBS (`DYNAMIC_PRESENTATION_HANDOFF.md:53`, `packaging_boundary_inventory.json:170-187`). | Build 1 should start from the `hud_selective` closure and expand incrementally rather than cloning all 66 EBX blindly. |
| S9 | `data/mod_builds/packaging_probe_{a,b,c}` (`M-2110`) already isolates whether cloned `_assetlibrary_icons_brt` / `_broadcast_banners_brt` textures load from `maddengame` (`1513049150`) alone or need fallback BRT bundles, and whether cloned TTF fonts render cleanly. | Do not duplicate Probe A/B/C; consume their bundle-placement answers in Build 1's manifest before finalizing BRT-backed textures. |
| S10 | `MADDEN_FAILURES.md:196-262` defines the `3487906` post-patch check (`Madden27.exe` mtime + `EADesktop.log` `game_installed_version` + `MmcHarness info` + MMC `crashlog.txt` + `CrashDumps` + 90 s `FRANCHISE_LANDING`), and `Mu Test` currently has ~1 crash in 6 launches off the 40-mod base (`2026-11-19_051013_mod_update_fix_RECHECK`). | An automated pre-run build-stamp checker can catch EA updates before Madden launches; live testing must run `Mu_Presentation.fbmod` alone first, then in `Mu Test`, treating 1 isolated crash as base noise unless repeated twice in a row. |
| S11 | `pipeline/mod_packs.py:45-52,164-187` switches per-game `PRESENTATION`, `MUSIC`, `SCOREBUG`, `LOGOS`, `CROWD`, `BALL_*` packs; `tools/mod_builder/install.py:54-81` installs `Mu_*.fbmod` into `Mu Test` (`Mu Base` + 1 mod) without modifying `Mu Base`. | Build 1 installs via `Mu Test` (preserving `Mu Base` and `mod_packs.py` as fallback); `mod_packs.py` consolidation waits until Build 1 passes live acceptance. |

---

## 1. Scope

**In:**
- **Wave-0 toolchain unblock:** Diagnose `EbxWriterRiff.GetClass` on `3487906` (`ScoreHudWrapper`, `ScoreHud_MH`, `ScoreHud_MN`, `GameScoreSmallBannerWidget_MH`), land a clean `MmcHarness.cs` fix/workaround, and add `hud-conference-route` for the `3487906` 25-component wrapper.
- **Owned visual broadcast asset manifest & stager (`tools/presentation_builder/`):** Declarative JSON manifest + asset stager covering the Build-1 visual classes (5-network scorebugs, 5-link font chain, watermarks, quarter cards, banners, matchup/replay/halftime movies + `prg_sizzle_flow_p`), with per-asset SHA-256 verification and `swap_override` hooks.
- **Unified presentation mod build:** Offline construction of `data/mod_builds/mu_presentation/mu_presentation.fbmod` from a fresh `3487906` `.fbproject`, verified by `tools/fbmod_inspect.py` and project readback.
- **Update-resilience preflight:** `tools/presentation_builder/preflight.py` checking `Mu_Presentation.fbmod` (`game_version`, `header_hash`) against live `MmcHarness info`, `Madden27.exe` mtime, and `EADesktop.log`.
- **Acceptance specification:** Live PC acceptance checklist reusing the `DYNAMIC_PRESENTATION_HANDOFF.md` Franchise matrix (same-stadium AFC/NFC switching, 5 networks, holiday bypass, full/skipped halftime, replay wipes).

**Out (non-goals):**
- **Team Logos (`CBS/FOX NFL Team Logos`)** and **Broadcast Music / Audio (`RealBroadcastMusic*`, `102` primetime `sound/` conflicts)** — deferred per D2 until Build 1's visual broadcast stack is verified in game.
- **Crowd density (`Dynamic Crowd Density Tier 1–4`) and ball/BCA mods** — separate `Phase 5` tracks in `DYNAMIC_PRESENTATION_MOD_PLAN.md` §5.
- **Modifying `pipeline/mod_packs.py` or `Mu Base`** — pack switching stays untouched as fallback until Build 1 passes live PC acceptance (`DYNAMIC_PRESENTATION_MOD_PLAN.md` §6).
- **Decrypting `.fbmod` payloads or modifying `docs/in_progress/DYNAMIC_PRESENTATION_*.md`** — `FMENC001` decryption remains forbidden; uncommitted research docs owned by other sessions stay untouched.
- **Non-presentation `3487906` fixes (`FranchiseMod 2.1`, `.ftc` roster mod, Tier T captures)** — handled by `mod-update-fix` and capture sessions.
- **Re-running or duplicating Probes A/B/C** — owned by `dp-probe-build` (`M-2110`) and PC follow-up sessions.

---

## 2. Design

### 2.1 Asset Ownership Matrix (what "ours" means per class)

Every asset entering `Mu_Presentation.fbmod` falls into one of two layers:
1. **Structural / Routing layer (100% vanilla-`3487906`-derived EBX, owned by `tools/presentation_builder/`):** Rebuilt directly from live game `Data` on every build/game-patch so EA class GUIDs, pin hashes, and wrapper connections match the running binary.
2. **Visual / Font / Media payload layer (owned DDS, TTF, FMV, IBX1 bytes):** Populated under D1 from our applied-`ModData` decoded baseline (`verify_output/dynamic_presentation/2026-11-01/`), each entry addressable by `asset_key` and replaceable via `swap_override` with custom artwork or open-licensed fonts without editing builder code.

| Asset Class | Build 1 Scope | Ownership & Provenance | Target Namespace / Bundle Placement |
|---|---|---|---|
| **Scorebug HUDs & Textures (`CBS`, `FOX`, `TNF`, `SNF`, `MNF`)** | **In** | EBX graphs cloned/edited from vanilla `3487906`; DDS pixels staged from `r5/fox/decoded/`, `r5/cbs/decoded/` (`hud_selective` closure: 28 cloned + 17 original-identity EBX, 12 texture RES/chunks), and primetime branding triples (`27` dedicated). Conflicting shared icons (`logos_icon_logos_eas_madden_nfl_logo_*`) cloned per network under `mu/presentation/<net>/...`. | `win32/levels/maddengame/maddengame` (`1513049150`); `AssetNameHash` & chunk `H64` = `Utils.HashString64(name, true)`; chunk `H32` = `Fnv1(lower)` (plus `_assetlibrary_icons_brt` if Probe A fallback requires it). |
| **Font Chain (`RimeFontConfiguration → RimeTtfAsset → 0x063994C5 Font RES`)** | **In** | `global/rime/rimefontconfig` edited in place on `3487906` (`FontBundles[0].Fonts`); `RimeTtfAsset` + `0x063994C5` SFNT `RES` (16-byte zero meta, **0 chunks**) staged from `r4/r5` recovered TTFs; `RimeFontStyle` cloned with explicit `FontLookup[0].FontAssetPath` + distinct internal family/style tag (`M-2118` C1). | `rimefontconfig`: `bundles: []` (existing bundles); `RimeTtfAsset` + `Font RES`: `1904190826` (`rimefontconfig_languageformat_english`); `RimeFontStyle`: `1513049150` (`maddengame`). |
| **Watermarks (`NetworkBugWatermarkBannerWidget`)** | **In** | Cloned `RimeWidgetBlueprint` / texture chains per network from `3487906` vanilla + staged DDS from `r5` (`mnp_logo_secondary1`, FOX/CBS/TNF/SNF watermarks). | `1513049150` (`maddengame`) + `948622605` (`networkbugwatermarkbannerwidget_mh_broadcast_banners_brt`) where BRT lookup applies (per Probe B). |
| **Quarter Cards & Corner Widgets** | **In** | `3` compact primetime quarter/banner widgets + CBS omitted playoff corner widgets (`wildcard/divisional/championship_corner_cbs`) + `nordtmedium_uppercase_mh_fs_cbs_{downdistance,quarter}` rebuilt on `3487906`. | `1513049150` (`maddengame`). |
| **Banners & Bottom-Line Ticker** | **In** | `4` CBS banner layout widgets (`v0.29` closure: `genericnflnameplate`, `mvp`, `player`, `playerrecordbroken`), `GameScoreSmallBannerWidget_{MH,MN,SN,TN}` clones with isolated `Logo_EAMaddenNFL` textures, plus the `7` CBS ticker EBX once `3487906` writer unblocks. | `1513049150` (`maddengame`), plus `gamescoresmallbannerwidget_*_broadcast_banners_brt` if Probe B fallback requires it. |
| **Matchup / Replay / Halftime Movies & Flows** | **In** | `prg_sizzle_flow_p` merged pregame chooser (`17,948` B IBX1, `121` entries), `24` FMV/videobg EBX + media chunks, `v0.36`/`v0.37` afternoon CBS/FOX matchup & replay-in/out clips, and `v0.41`/`v0.43` `Bumper_HalftimeReport_Widget` fix (bundle `58170`). Unrecovered TNF `halftime_p`/`halftimeshow_p` stay vanilla fallback in Build 1 unless captured. | Existing `*_high_movies_brt` / stock bundles (`v0.35`/`v0.36` rule; never create new `high_movies_brt` bundles which crashed in `v0.34`). |
| **Team Logos (`CBS/FOX NFL Team Logos`)** | **Out (deferred)** | Global `imageassetlibraries/global/teamlogos/` slots (`446` shared keys, `127` differing). Keep sourced/vanilla in Build 1; add scoped per-network logo clones in Build 2. | — |
| **Broadcast Music / Audio (`RealBroadcastMusic*`, `sound/`)** | **Out (deferred)** | `102` conflicting primetime `sound/` records + `202` CBS/FOX music diffs. Keep sourced/disabled per `DYNAMIC_PRESENTATION_MOD_PLAN.md` §4.2. | — |

### 2.2 Manifest & Staging Layout (`tools/presentation_builder/`)

Create a tracked package `tools/presentation_builder/` with git-ignored working artifacts under `data/mod_builds/mu_presentation/`:

1. **`tools/presentation_builder/manifest.py`**:
   - Defines `AssetSpec` dataclass: `key`, `network` (`cbs|fox|tnf|snf|mnf|shared`), `asset_class` (`scorebug|font_ttf|font_style|watermark|quarter_card|banner|ticker|movie|flow`), `kind` (`ebx_clone|ebx_edit|texture_import|texture_clone|res_clone|flow_res|movie_chunk`), `source_vanilla` (vanilla asset path in `madden27_assets.sqlite`), `dest_asset` (`mu/presentation/...` or in-place target), `bundles` (list of bundle names), `payload_rel` (path relative to `MU_PRESENTATION_ASSETS`, default `verify_output/dynamic_presentation/2026-11-01`), `payload_sha256` (pinned hex), and optional `swap_override` (local path for future custom art/font replacement).
   - `validate_manifest(specs) -> list[str]`: enforces unique `dest_asset` and `res_name` across all networks (zero cross-network collisions), rejects any unnamespaced replacement of the 10 conflicting primetime logos or 3 conflicting `timeout` flows (`packaging_boundary_inventory.json`), and validates bundle names against allowed `1513049150` / `1904190826` / known BRT suffixes.
   - `generate_default_manifest(out_path)` builds the manifest deterministically from `r5/hud_selective_plan.json`, `tools/mmc_harness/research/packaging_boundary_inventory.json`, and `r5/primetime_pregame/*_packaging_inputs.json`.

2. **`tools/presentation_builder/stage.py`**:
   - Resolves each `AssetSpec`'s `swap_override` (if present) or `MU_PRESENTATION_ASSETS / payload_rel`, verifies `sha256` when using pinned baseline payloads (logs explicit `override` source when swapped), and copies/normalizes DDS/TTF/binary inputs into `data/mod_builds/mu_presentation/work/staged/`.
   - Fails fast with the missing file list if `verify_output/dynamic_presentation/2026-11-01/` is absent on a fresh machine without overrides.

### 2.3 Build-`3487906` EBX Reconstruction & `MmcHarness.cs` Additions

1. **Wave-0 `ebx-diag` & `EbxWriterRiff.GetClass` unblock (`tools/mmc_harness/MmcHarness.cs`):**
   - Add `ebx-diag <asset> [--project P]` that dumps the failing class GUID(s) when `EbxBaseWriter.CreateProjectWriter` / `WriteAsset` throws in `EbxWriterRiff.GetClass` (capturing the failing JSON + stderr receipt `M-2118` O6 noted).
   - Evaluate and implement the cleanest `3487906`-compatible fix in `MmcHarness.cs` (tested in the Wave-0 spike before Wave 2):
     - **Primary path:** Inspect `TypeLibrary` / `EbxWriterRiff` in `FrostySdk.dll` via reflection to check whether the missing class GUID is an unregistered SDK type or an `EbxClass` struct lookup missing from `MADDEN27SDK.dll` / `madden27_typeinfo.cache`, and register/map or emit the standard project EBX writer path (`EbxWriteFlags` / non-RIFF or patched class table) if `WriteToMod` accepts it cleanly.
     - **Fallback path:** If `MADDEN27SDK.dll` itself lacks the new `3487906` type descriptor and an updated MMC Editor/SDK is not yet installed, report `WRITER_BLOCKED` cleanly with the exact missing GUIDs and fall back to either (a) MMC Editor / updated SDK drop-in (`MU_MMC_EDITOR_DIR`), or (b) raw EBX byte-level cloning/patching where only `FileGuid`, `RootInstanceGuid`, `Name`, and external `PointerRef` tables change without re-serializing unknown classes through `EbxWriterRiff`.
2. **`hud-conference-route <project> <mu/presentation/afc-hud> <afc-ids> [--wrapper-shape-check]`:**
   - Replaces the `3468304`-locked `hud-away-probe` (`MmcHarness.cs:887`).
   - Validates the live `3487906` `UI/Screen/InGame/ScoreHud/ScoreHudWrapper` topology (`25` components, `SelectObjectEntityData`, `IntegerSwitchCaseEntityData`, `FieldInfoHash == 1337071999`, `86` property connections / `130` event connections baseline) instead of pinning `Boot.Fs.Head == 3468304`, and preserves `0x0a000000u` (`ClientEvent|ClientProperty`) node flags (`MmcHarness.cs:949`).
3. **Distinct cloned font identity (`M-2118` C1 fix):**
   - `res-clone` / `stage.py` must ensure cloned TTF payloads used for owned `RimeTtfAsset` entries do not silently collide in-engine with vanilla font family names (either by renaming the SFNT `name` table family string on cloned fonts during staging or verifying distinct `FontAssetPath` + `RimeTtfAsset.FontFamily` binding in `ebx-dump --project`).
4. **Unified build driver (`tools/presentation_builder/build.py` + `__main__.py`):**
   - CLI: `python3 -m tools.presentation_builder <manifest|stage|build|check-stamp|install-brief>`.
   - `build` runs in order: (1) `preflight` game-build check (`MmcHarness info`), (2) `stage` + `validate_manifest`, (3) fresh `data/mod_builds/mu_presentation/mu_presentation.fbproject` construction (cloning textures/fonts/widgets, importing staged DDS/TTF/flow payloads, applying `ebx-rewire` and `hud-conference-route`, checking `ebx-dump --project` for zero broken external GUIDs), (4) `export-mod` → `mu_presentation.fbmod`, (5) `fbmod_inspect --json` verification (exact bundle IDs, `FMENC001` encryption on all payloads, `game_version == game_build`), writing `build_receipt.json`.
   - `install-brief` invokes `tools.mod_builder.install` **only** when explicitly requested and `MMCModManager.exe` is closed (targeting `Mu Test`, never `Mu Base`), and emits the exact Seat-1 PC acceptance checklist.

### 2.4 Update Resilience & Pre-Run Check

**Why `3487906` broke `1.3` / `2.1` / `Scorebugs_v3`:**
- Legacy-file mods (`FranchiseMod 1.3`, `FranchiseMod 2.1`, `MUT Remover 1.6`, `Mu_Buf12`) carry legacy collector chunks (`Gamemode_Common`, `uipreload_blackbox`, `Presentation_Common`) whose chunk IDs / build stamps changed in `3487906`, causing FrostyModExecutor to refuse them at apply time (`crashlog.txt`, `MADDEN_FAILURES.md:204-208,252-254`).
- Scorebug mods (`M27_NFLScorebugs_{FOX,CBS}_v3`) carry **zero** legacy collector records (`packaging_probe_REPORT.md:162-169`). They broke because EA re-serialized `ScoreHudWrapper`, `ScoreHud_MH`, `ScoreHud_MN`, and `GameScoreSmallBannerWidget_MH` with a new EBX class GUID and changed the wrapper graph (`141/931 → 25/86/130`).

**Build-stamp & asset sensitivity classification:**
- **Always re-derived from live vanilla `Data` on rebuild:** `ScoreHudWrapper`, all cloned `RimeWidgetBlueprint`s, `global/rime/rimefontconfig`, `BundleRefTable` memberships, and `PresentationFlow?` (`prg_sizzle_flow_p` verified against vanilla table).
- **Build-independent binary payloads (re-imported automatically by `build`):** DDS textures, TTF fonts, FMV chunks.

**Pre-run check (`tools/presentation_builder/preflight.py`):**
- Command: `python3 -m tools.presentation_builder.preflight --mod <path/to/mu_presentation.fbmod> [--info-json <cached_info.json>] [--json]`.
- Reads:
  1. Built `.fbmod` header via `tools.fbmod_inspect.parse_fbmod`: `game_version` (`u32` build number) and `header_hash` (20-byte layout fingerprint).
  2. Live game state via `MmcHarness.exe info` (or injected receipt in tests): `game_build`, `fingerprint`, `cache_build`, `ebx_readable`.
  3. Windows install markers (when present): `Madden27.exe` mtime and latest `game_installed_version` in `EADesktop.log` (`MADDEN_FAILURES.md:229-231`).
- Verdicts:
  - `MATCH` (exit `0`): `mod.game_version == game_build == cache_build`, `mod.header_hash == fingerprint`, `ebx_readable == True`.
  - `STALE_MOD` (exit `2`): `game_build` or `fingerprint` moved (e.g. EA auto-updated at sign-in per `MADDEN_FAILURES.md:219-225`) — refuses launch and prints the exact rebuild command (`python3 -m tools.presentation_builder build`) rather than letting Madden crash 30 s into boot.
  - `CACHE_STALE` (exit `2`): `Madden27.exe` / `EADesktop.log` version changed relative to `cache_build` (`MADDEN_FAILURES.md:208`: old `madden27.cache` can mask a patch for one apply) — warns to refresh MMC cache before rebuilding.
  - `WRITER_BLOCKED` / `NO_GAME_DATA` (exit `3` / `1`): `ebx_readable` false or game/editor files unreadable.

### 2.5 Acceptance Matrix (reused from `DYNAMIC_PRESENTATION_HANDOFF.md`)

Do not invent a new test matrix; Build 1 passes live PC acceptance (`CLAIM · Madden PC (Seat 1)`, Mod Manager closed before install) only when all rows below pass in one Madden process without pack changes or restarts:

1. **Cold startup & base stability:** `Mu_Presentation.fbmod` alone reaches `FRANCHISE_LANDING` and holds >90 s; then installed in `Mu Test` passes 2 consecutive launches (`MADDEN_FAILURES.md:235,256-258`).
2. **Same-stadium AFC → NFC → AFC switching (`CAREER-TUNE-PRES-R3CF` / `G0`):** `DEN at CAR` (CBS) → `CAR at NO` (FOX) → `BAL at CAR` (CBS) in one process; verify scorebug, watermark, and fonts switch cleanly with zero stale network leakage. (Keep JR's Quick Play / Advanced Settings `First Choice = Receive` rule on any Quick Play control per `MOD_APPLIED_ASSET_RECOVERY.md:104`.)
3. **5-network coverage:** Verify `CBS`, `FOX`, `TNF`, `SNF`, and `MNF` scorebugs, watermarks, night openings (`prg_sizzle_flow_p`), and AFC-away night precedence (`CBS` away in a night slot still shows `TNF`/`SNF`/`MNF`).
4. **Holiday bypass:** Tested `Halloween` (`CAR at GB`) / `Thanksgiving` (`CAR at TB`) fixtures retain Madden holiday theme while weekday/time predicates route broadcast graphics cleanly, and ordinary afternoon fallback works afterward.
5. **Halftime & replay controls (`DYNAMIC_PRESENTATION_HANDOFF.md:11-17`):** `Texans at Browns` (CBS, full + skipped halftime) and `Panthers at Saints` (FOX, full + skipped halftime) in one process: 1 appropriate intro, clean report + outro on full playback (no mixed CBS/FOX outro), correct wipe on skip, and ordinary replay-in/out wipes (`v0.37` reference).

---

## 3. Risks and unknowns

| # | Risk or unknown | How we find out | If it goes wrong |
|---|---|---|---|
| R1 | `EbxWriterRiff.GetClass` throws `Nullable object must have a value` on `ScoreHudWrapper`, `ScoreHud_MH`, `ScoreHud_MN`, `GameScoreSmallBannerWidget_MH` at `3487906`. | Wave-0 `ebx-diag` spike inspecting the missing class GUID and `FrostySdk.dll` type table / writer paths. | If no in-process `MmcHarness` type-map/writer workaround works, pause Wave 2 until either a raw-EBX patcher or an updated MMC Editor/SDK is ready. |
| R2 | Live Probe A/B/C outcomes (`dp-probe-build` M-2110) on BRT bundle placement and cloned TTF visibility are still pending on PC. | Run Probe C (and A/B once R1 clears) on Seat 1 (`M-2110` next step). | Manifest `bundles` field swaps cleanly from `[1513049150]` to `[1513049150, <brt_bundle>]` with no builder rewrite. |
| R3 | Full-namespace CBS cloning (`66` EBX / `33` RES / `28` chunks) caused silent pre-title exits in `r5` (`HalfA`/`HalfB`/`1_1`/`5_1`), cause unresolved offline. | Start Build 1 from the proven `hud_selective` closure (`28` cloned + `17` original-identity EBX), then bisect any added banner/ticker/corner widget in batches. | Keep the working `hud_selective` subset and omit/quarantine any single widget/texture that triggers a pre-title exit. |
| R4 | v0.41/v0.43 mixed CBS/FOX halftime report outro live verification is pending, and TNF `halftime_p` / `halftimeshow_p` were never recovered. | Check v0.43 runtime behavior on Seat 1; recover TNF halftime flows only if needed. | Keep `v0.41`/`v0.43` single-gate outro routing as Build 1's CBS/FOX baseline and leave TNF halftime on vanilla fallback. |
| R5 | `Mu Test` currently has ~1/6 crash noise at `3487906` (`MADDEN_FAILURES.md:256-258`). | Test `Mu_Presentation.fbmod` alone first, then inside `Mu Test`, requiring 2 consecutive crashes before blaming presentation. | Isolate presentation tests from noisy base mods in a minimal `Mu Presentation Test` pack during verification. |

**Spike first:** Before Wave 2 runs, U1 executes the **Wave-0 `ebx-diag` spike** on the Windows PC (`MmcHarness.exe ebx-diag UI/Screen/InGame/ScoreHud/ScoreHudWrapper` and `...ScoreHud_MH`), saving the exact failing JSON/stderr log and testing whether registering/mapping the new `3487906` class GUID (or writing via an alternate `EbxBaseWriter` / byte-level EBX clone) unblocks saving `ScoreHudWrapper` and `ScoreHud_MH`. Estimated time: 1 focused offline/PC-tool session (no Madden launch or `CLAIM · Madden PC` needed, only read-only game `Data` + `MADDEN27SDK.dll`).

---

## 4. Tests (synthetic, no live DB)

- `tests/test_mmc_harness_presentation.py` → `bash tools/mmc_harness/build.sh` compiles `MmcHarness.cs` cleanly when `csc.exe` + `wslpath` are available (skips cleanly in pure Linux); `harness.convert_args` converts only project/output path slots for `ebx-diag` and `hud-conference-route`; fake-harness CLI tests validate error handling without tautological hardcoded pass-throughs (`M-2118` T1).
- `tests/test_presentation_manifest.py` → validates `AssetSpec` schema, rejects duplicate `dest_asset`/`res_name` across networks, rejects unnamespaced writes to the 10 conflicting primetime logos or 3 `timeout` flows, verifies `hud_selective` closure counts (`28` cloned / `17` original-identity), and tests `swap_override` resolution + SHA-256 mismatch failure in `stage.py`.
- `tests/test_presentation_preflight.py` → tests `preflight.py` against synthetic `.fbmod` bytes (via `tests/test_fbmod_inspect.py` helpers), mocked `MmcHarness info` JSON, and mocked `EADesktop.log`: verifies `MATCH` (`0`), `STALE_MOD` (`2` on `3468304` vs `3487906` or mismatched `header_hash`), `CACHE_STALE` (`2`), and `WRITER_BLOCKED` (`3`).
- `tests/test_presentation_build.py` → exercises `tools/presentation_builder/build.py` dry-run step ordering, `--json` receipt schema, and bundle-ID verification (`1513049150`, `1904190826`) against a temporary `tmp_path` staged folder and mocked harness/inspector.

Run with `.venv/bin/python -m pytest -m "not integration" tests/test_mmc_harness_presentation.py tests/test_presentation_manifest.py tests/test_presentation_preflight.py tests/test_presentation_build.py`. (Note: `test_mmc_harness_presentation.py` WSL interop/build cases skip when `wslpath`/`csc.exe` are absent; all Python logic tests run everywhere.)

---

## 5. Work breakdown

Shared files (orchestrator only, never owned by a unit): `PROJECT_SPEC.md`, this plan, `CLAUDE.md`.

### U1: Wave-0 `3487906` EBX diagnostic, writer unblock, and `hud-conference-route`

- **Owns:** `tools/mmc_harness/MmcHarness.cs`, `tools/mmc_harness/README.md`, `tools/mod_builder/harness.py`, `tests/test_mmc_harness_presentation.py` (new)
- **Reads:** `tools/mmc_harness/MmcHarness.cs`, `data/mod_builds/packaging_probe_REPORT.md`, `tools/mmc_harness/research/packaging_boundary_inventory.json`
- **Depends on:** none
- **Done when:** `ebx-diag` logs the exact `3487906` missing class GUID(s) on `ScoreHudWrapper`/`ScoreHud_MH`/`ScoreHud_MN`/`GameScoreSmallBannerWidget_MH`; the verified `MmcHarness` writer fix or byte-level EBX clone/patch verb unblocks saving/cloning those assets on `3487906` (or halts with exact SDK blocker evidence if an external MMC update is strictly required); `hud-conference-route` replaces the `3468304` build lock for `3487906`'s 25-component wrapper; `build.sh` compiles cleanly and `tests/test_mmc_harness_presentation.py` passes.
- **Verify:** `bash tools/mmc_harness/build.sh` (on WSL PC) and `.venv/bin/python -m pytest -m "not integration" tests/test_mmc_harness_presentation.py`

### U2: Owned presentation asset manifest and stager

- **Owns:** `tools/presentation_builder/__init__.py` (new), `tools/presentation_builder/manifest.py` (new), `tools/presentation_builder/stage.py` (new), `tests/test_presentation_manifest.py` (new)
- **Reads:** `verify_output/dynamic_presentation/2026-11-01/r5/hud_selective_plan.json`, `tools/mmc_harness/research/packaging_boundary_inventory.json`, `docs/reference/MOD_APPLIED_ASSET_RECOVERY.md`
- **Depends on:** none
- **Done when:** `manifest.py` encodes the full Build-1 visual asset table (CBS/FOX/TNF/SNF/MNF scorebugs, 5-link font chain with distinct cloned font IDs, watermarks, quarter cards, banners, matchup/replay/halftime movies + `prg_sizzle_flow_p`), enforces zero conflicting shared visual names, and `stage.py` verifies SHA-256s (or `swap_override`s) into `data/mod_builds/mu_presentation/work/staged/`.
- **Verify:** `.venv/bin/python -m pytest -m "not integration" tests/test_presentation_manifest.py`

### U3: Update-resilience build-stamp and fingerprint preflight

- **Owns:** `tools/presentation_builder/preflight.py` (new), `tests/test_presentation_preflight.py` (new)
- **Reads:** `tools/fbmod_inspect.py`, `tools/madden_failures.py`, `docs/reference/MADDEN_FAILURES.md`, `data/pilot_runs/2026-11-19_050755_mod_update_fix_FM21/`
- **Depends on:** none
- **Done when:** `python3 -m tools.presentation_builder.preflight` compares a built `.fbmod` against `MmcHarness info` (`game_build`, `fingerprint`, `cache_build`, `ebx_readable`) and `Madden27.exe`/`EADesktop.log`, exiting `0` on `MATCH`, `2` on `STALE_MOD`/`CACHE_STALE`, and `3` on `WRITER_BLOCKED`.
- **Verify:** `.venv/bin/python -m pytest -m "not integration" tests/test_presentation_preflight.py`

### U4: Unified presentation builder CLI and offline `Mu_Presentation.fbmod` export

- **Owns:** `tools/presentation_builder/build.py` (new), `tools/presentation_builder/__main__.py` (new), `tests/test_presentation_build.py` (new)
- **Reads:** `tools/mmc_harness/packaging_probe.py`, `tools/mod_builder/install.py`, `tools/presentation_builder/manifest.py`, `tools/presentation_builder/stage.py`, `tools/presentation_builder/preflight.py`
- **Depends on:** U1, U2, U3
- **Done when:** `python3 -m tools.presentation_builder build` drives staging, fresh-`3487906` project assembly, `hud-conference-route` wiring, `export-mod`, `fbmod_inspect` check, and `preflight` verification to emit `data/mod_builds/mu_presentation/mu_presentation.fbmod` + `build_receipt.json` offline, and prints the Seat-1 PC acceptance brief without touching `Mu Base` or launching Madden.
- **Verify:** `.venv/bin/python -m pytest -m "not integration" tests/test_presentation_build.py` (plus offline build on WSL PC: `.venv/bin/python -m tools.presentation_builder build --dry-run` and full `build`)

*(Post-Build Live PC Acceptance — not a worktree unit: once U4's offline `mu_presentation.fbmod` passes `fbmod_inspect` and `preflight`, and Probe A/B/C bundle questions are closed, a `CLAIM · Madden PC (Seat 1)` session installs `Mu_Presentation.fbmod` into `Mu Test` with Mod Manager closed and executes the §2.5 acceptance matrix.)*

---

## 6. Waves

| Wave | Units | Needs merged first | Why together |
|---|---|---|---|
| 1 | U1, U2, U3 | — | Exclusive files across `tools/mmc_harness/`, `tools/presentation_builder/{manifest,stage}`, and `tools/presentation_builder/preflight`; U1 runs the Wave-0 `3487906` spike while U2/U3 build offline Python infrastructure in parallel. |
| 2 | U4 | U1, U2, U3 | Composes U1's `3487906` harness verbs, U2's staged manifest, and U3's preflight gate into the unified `Mu_Presentation.fbmod` build. |

**File ownership check:**

| File | Unit |
|---|---|
| `tests/test_mmc_harness_presentation.py` | U1 |
| `tests/test_presentation_build.py` | U4 |
| `tests/test_presentation_manifest.py` | U2 |
| `tests/test_presentation_preflight.py` | U3 |
| `tools/mmc_harness/MmcHarness.cs` | U1 |
| `tools/mmc_harness/README.md` | U1 |
| `tools/mod_builder/harness.py` | U1 |
| `tools/presentation_builder/__init__.py` | U2 |
| `tools/presentation_builder/__main__.py` | U4 |
| `tools/presentation_builder/build.py` | U4 |
| `tools/presentation_builder/manifest.py` | U2 |
| `tools/presentation_builder/preflight.py` | U3 |
| `tools/presentation_builder/stage.py` | U2 |

---

## 7. Spec changes when built

- §1.1 Repository Layout: add `tools/presentation_builder/` (`__init__.py`, `__main__.py`, `manifest.py`, `stage.py`, `preflight.py`, `build.py`), update `tools/mmc_harness/` (`ebx-diag`, `hud-conference-route`, `3487906` writer fix, D35 `--allow-original-file`) and `tests/` (`test_mmc_harness_presentation.py`, `test_presentation_*.py`).
- §1.2 Running the System: add the `python3 -m tools.presentation_builder build|check-stamp` commands alongside `tools.mod_builder`.
- This plan moved from `docs/not_started/OWNED_PRESENTATION_MOD_PLAN.md` to `docs/in_progress/` via `/execute-plan` (and moves to `docs/done/` when the owned build and acceptance land); the superseded `DYNAMIC_PRESENTATION_MOD_PLAN.md` is archived at `docs/_archive/DYNAMIC_PRESENTATION_MOD_PLAN.md` (superseded by this asset-ownership successor).

---

## 8. Decisions for JR

All design-changing questions were answered before writing (recorded as **D1–D3** above). One operational confirmation at approval time:

| # | Question | Recommendation |
|---|---|---|
| Q1 | Approve `docs/in_progress/OWNED_PRESENTATION_MOD_PLAN.md` to begin Wave 1 (starting with U1's Wave-0 `3487906` `ebx-diag` spike alongside U2/U3 offline)? | **Approve as written** — U1 resolves the `3487906` RIFF writer blocker first while U2/U3 build the manifest, stager, and preflight stamp checker offline. |

---

## 9. Build log

| Unit | Wave | Branch | Worktree | Result | Merge |
|---|---|---|---|---|---|
| U1 | 1 | `swarm-u1-harness-322d9dcf` | removed on `kill` | merged (offline verified; `csc.exe` compile & live `ebx-diag` queued for PC) | `3df07197` |
| U2 | 1 | `swarm-u2-manifest-05e82ecb` | removed on `kill` | merged | `28f0afb9` |
| U3 | 1 | `swarm-u3-preflight-95adf2e9` | removed on `kill` | merged | `fccc4782` |
| U4 | 2 | `swarm-u4-builder-5b75aa67` | removed on `kill` | merged | `b1c8a04b` |
| fix | audit | `audit-c1` M-2153 / D35 | — | U1 FAIL fixed (CS0136, D35 allow-list, real-harness tests); U2/U4 findings + 49 deferred specs made `partial`; live `ebx-diag`/fbmod/Seat-1 still open | see the U1 fix batch NOTICE |
