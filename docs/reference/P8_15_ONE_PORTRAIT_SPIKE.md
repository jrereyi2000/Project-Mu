# P8-15: One-Portrait Spike (D8 Option a)

**Run 2026-12-07 by `portrait-spike` (`gemini-4-hydrogen-high`), per `HANDOFF` M-3889 and JR's D8 decision (2026-11-13: option a; Q2/Q3 held; portrait pipeline stays post-2034).**

---

## 1. Summary & Verdict

| Item | Result | Evidence |
|---|---|---|
| **Route 1: MFT custom-portrait import** | **MFT-UI-only (does not reach Madden)** | Installed MFT v2.0.1 (`MyFranchise/resources/app.asar`) `fs:setCustomPortrait` copies `.png`/`.webp`/`.jpg`/`.jpeg` solely to `%APPDATA%\MyFranchise 2.0\M27\<franchiseId>\portraits\<id>.<ext>` (or `coachportraits\`). `0` references to `.fbmod`, `ModData`, `Madden27`, or `PortraitManager`. |
| **Route 2: MMC texture replace (`portrait_converter` → `mod_builder` → `Mu Test`)** | **PASS in-game (`ROSTER_LIST` & `PLAYER_CARD`)** | `Mu_PortraitSpikeCoker.fbmod` (`74,041` B, build `3487916`) replaced `plpo_CokerJalen` (`PLYR_PORTRAIT=10036`) on CAR WR **Jalen Coker** (`pgid=1325`). Applied in `Mu Test` (19/70 enabled, `ModData\Mu Test\Data\mods.json` 19/19 verified, `crashlog.txt` untouched) and captured live on `CAREER-TUNE-PORT1` (`2026-12-07_032650_portrait_spike_coker`). |
| **R4: New / unindexed portrait IDs** | **Deferred to post-2034 (documented from game assets & plugin)** | `assetlibrary_playerportraits_brt` (`ImageLibraryRefTable`) maps `AssetId -> AssetName` across `5,365` existing entries (`0..14597`). Adding a brand-new ID requires duplicating an `ImageLibraryTexture` + `ImageLibraryRefTableBlueprint`/`Bundle` and appending `{AssetName, AssetId}` to `AssetMetaList` (as `PortraitManagerPlugin.dll` does); `MmcHarness.exe` only replaces existing textures today. |

---

## 2. Measured Game Texture & Library Layout

Inspected via `MmcHarness.exe` (`info` game build `3487916`) and `data/mod_builds/_index/madden27_assets.sqlite`:

- **Library BRT:** `content/ui/ImageAssetLibraries/global/Portraits/PlayerPortraits/assetlibrary_playerportraits_brt` (`ImageLibraryRefTable`) contains `AssetMetaList` with **5,365** entries (`AssetId` `0..14597`; `AssetId: 0` is `plpo_Blank`).
  - Note: Save files still report `library_icons_brt` on coach `Portrait_Swappable_Library_Path` (`MADDEN_COACH_RECORDS.md` §1.2), while player portrait assets live under `PlayerPortraits/assets/` (`5,068` `ImageLibraryTexture` / `Texture` assets).
  - Overlap check against `COACH_PORTRAIT_RANGE` (`5324–5484`): **1 collision** in `PlayerPortraits` (`5355` = `plpo_McQuaideJake`).
- **Texture format (exported `plpo_generic_1_001_morphed` and `plpo_CokerJalen`):**
  - Dimensions: **512×512** (`TT_2d`, depth `1`)
  - Mips: **`mips=1`**, **`first_mip=0`**
  - Pixel format: **`BC7_UNORM`**, `flags=1` (`262,292`-byte DX10 DDS on export)

---

## 3. Route 1: MyFranchise Tool (MFT) Finding

Inspected installed MFT v2.0.1 at `C:\Users\jrere\AppData\Local\Programs\MyFranchise\resources\app.asar`:

- `ipcMain.handle("fs:setCustomPortrait", ...)` opens a file picker for `["png", "webp", "jpg", "jpeg"]` and copies the chosen file into `%APPDATA%\MyFranchise 2.0\M27\<franchiseId>\portraits\<id>.<ext>` (or `coachportraits\`).
- `fs:hasCustomPortrait` / `fs:removeCustomPortrait` read and unlink from that same folder.
- Binary string scan across `app.asar`: `fbmod`: `0`, `ModData`: `0`, `Madden27`: `0`, `PortraitManager`: `0`.
- **Conclusion:** MFT custom portraits are strictly for MFT's own desktop UI and never modify Frosty/MMC assets or appear inside Madden 27.

---

## 4. Route 2: MMC Texture Replace (`portrait_spike_coker`)

1. **Converter input:** Generated a visually distinct `512×512` `DDS_BC3` (`262,272` B) via `headshots/portrait_converter/converter.py::to_portrait` from `static/players/1325.webp` (light-skinned player in green Jets jersey, unmistakable against vanilla Jalen Coker's Black Panthers portrait `plpo_CokerJalen`).
2. **Mod build (`data/mod_builds/portrait_spike_coker/`):**
   - `python3 -m tools.mod_builder build portrait_spike_coker` ran `MmcHarness.exe import-texture` (re-encoding `DDS_BC3` → `BC7_UNORM` `512×512` `mips=1` via `dxtex.dll`) and `export-mod` → `portrait_spike_coker.fbmod` (`74,041` B, build `3487916`, 2 encrypted payloads, 0 conflicts against `Mods/Madden27`).
   - `export-texture --project` read-back confirmed `512×512` `BC7_UNORM` `mips=1` with transparent alpha intact.
3. **Install & launch:**
   - `python3 -m tools.mod_builder install portrait_spike_coker` copied `Mu_PortraitSpikeCoker.fbmod` and wrote `Mu Test` (`19` of `70` mods enabled on top of `Mu Base`).
   - Cleared stale `ModData\Mu Test`, launched via `\Mu Madden Launch Mu Test`, and verified `ModData\Mu Test\Data\mods.json` listed all 19 mods ending in `Mu_PortraitSpikeCoker.fbmod` v1.0 (`crashlog.txt` untouched since `2026-11-30`).
4. **In-game capture (`CAREER-TUNE-PORT1`, cloned from `CAREER-MU2026`):**
   - Run `data/pilot_runs/2026-12-07_032650_portrait_spike_coker/`:
     - **`ROSTER_LIST`** (`steps/0019_ROSTER_LIST.png`, `proof/coker_roster_list.png`): Jalen Coker (`#18 WR`, `77 OVR`) selected on Panthers roster; the circular portrait medallion on the right card preview displays the Mu portrait with clean alpha cutout.
     - **`PLAYER_CARD`** (`steps/0020_PLAYER_CARD.png`, `proof/coker_player_card.png`): full Player Card displays the Mu portrait cleanly.
     - **Presentation note:** Jalen Coker is injured in `CAREER-MU2026` Week 4 (`Dislocated Elbow - Out 1 - 3 Weeks`), so on-field presentation was not entered; both roster preview and player card read the same `assetlibrary_playerportraits_brt` resource.
5. **Framing observation (for post-2034 pipeline tuning):**
   - `headshots/portrait_converter` defaults (`headroom_ratio=0.05`, `side_margin_ratio=0.03`) scale a wide `700×508` cutout by width first (`y=145..512` on the 512×512 canvas), whereas vanilla `plpo_CokerJalen` spans `y=88..512` (~17% headroom) with slightly larger head scale inside the circular medallion.

---

## 5. Clean-up Left on PC-1

- `CAREER-TUNE-PORT1` quit cleanly to `FRANCHISE_LIST` (`data/pilot_runs/2026-12-07_032843_quit`); all 14 parked saves restored.
- `SelectedPack` in `manager_config.json` restored to `Mu Base` (backup `manager_config.backup-20261207-032951-before-restore-mubase.json`).
- `pc:pc1` lease released (`M-3908` released).
