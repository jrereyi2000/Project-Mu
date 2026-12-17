# Madden 27 Mod Install (PC)

Set up 2026-10-29 from `PC_MODS/` (untracked downloads; see [`MMC_MOD_SURVEY.md`](MMC_MOD_SURVEY.md) for what each mod is and where it came from). Install steps follow the MMC Modding Tools v1.1.0.7 ReadMe. The MMC Discord thread JR linked (`1221157058447933530`, *TBRs MyFranchise Tool*) could not be re-read during setup because Discord was logged out; the survey's notes on it still apply. Conflicts were checked by reading every mod's asset list with `python3 -m tools.fbmod_conflicts <folder>` (counts re-run 2026-10-30 after the reader moved to the full parser in `tools/fbmod_inspect.py`, which also sees resources that reuse another resource's payload; the groups below didn't change). What each mod's assets are is in [`reference/MOD_REVERSE_ENGINEERING.md`](reference/MOD_REVERSE_ENGINEERING.md).

## 1. Where things are

| What | Windows path |
|---|---|
| MMC Modding Tools (Mod Manager + Editor) | `C:\Madden27Modding\MMC_Modding_Tools_v1.1.0.7\` |
| All 71 mods, pre-imported | `C:\Madden27Modding\MMC_Modding_Tools_v1.1.0.7\MMC_ModManager_v1.1.0.7\Mods\Madden27\` |
| Franchise tools and installers (not run) | `C:\Madden27Modding\Tools\` |
| Madden 27 | `C:\Program Files\EA Games\Madden NFL 27\` |
| Mod Manager config (packs) | `C:\Users\jrere\AppData\Local\MMC\manager_config.json` |

The tools have to be on the same drive as the game. Sabos Gameplay Mod 1.0–1.2 (`Old/`) were left out; 1.2.1 replaces them. Fox Scorebug 3.0 was deleted by JR in favour of SimLeagueTV's NFLScorebugs FOX v3.

## 2. Steps JR does by hand

These replace an EA anti-cheat file and run unsigned downloads as Administrator, so they are not automated. **Install done and verified 2026-10-29:** JR loaded into a game with the full `Default` pack, no breakages. Steps 1–2 done 2026-10-29: the MMC launcher is in place (EA's original kept as `_EAAntiCheat.GameServiceLauncher.exe`), and the first modded launch ran with a `Default` pack holding only No VRAM Warning; the Mod Manager then wrote `CryptBase.dll` and `ModData\` into the game folder.

1. **Swap the anti-cheat launcher** (ReadMe step 2–3). In `C:\Program Files\EA Games\Madden NFL 27\`, rename `EAAntiCheat.GameServiceLauncher.exe` to `_EAAntiCheat.GameServiceLauncher.exe`, then copy in the one from `C:\Madden27Modding\MMC_Modding_Tools_v1.1.0.7\AC_(PUT IN CFB27 or M27 FOLDER)\`. The game folder's existing `*_b` files are EA's own backups; leave them.
2. **Original setup used Mod Manager as Administrator:** right-click `MMCModManager.exe` → Properties → Compatibility → *Run this program as administrator*. Update 2026-11-02: JR removed this forced-elevation setting and verified that the manager opens unelevated. The account already has Modify access to the game folder; full mod application/game launch without elevation is still unverified. On first launch pick Madden 27; the 71 mods should already be listed (if not, *Add Mod* and select them from the `Mods\Madden27` folder).
3. **Enable the mods for a pack** in the order of §3, *Apply*, then *Launch*. Offline only: mods are not allowed in online modes. To play online again, put the original launcher back and delete `CryptBase.dll` if the game folder has one (ReadMe §4).
4. **Installers** in `Tools\` (MyFranchise Tool 2.0.1, Madden Franchise Editor 4.6.0, RHI, Pipeline 0.5.0) and the franchise utilities (`seasonYearSetup`, `trimFreeAgents`, `draftPickReset`, `clearTeamStaffAbilities`, `CreateCoachM27`, Contract Retirement Arbitrator, `SabosAutoSubSliderImport`) are run when needed, per the migration plan section that uses them.

## 3. Load order and what can't be on together

In the Mod Manager's applied list, a mod with higher priority wins any asset it shares with a lower one. The table below runs from highest priority to lowest. Groups marked **one at a time** replace the same assets wholesale; JR toggles between them per game.

| # | Group | Mods | Notes |
|---|---|---|---|
| 1 | Stadium attachments | the 21 `<Team> EA Sign Removal / Stadium Attachment` mods, Jets HOF Ad Attachment | Built to sit above the base Stadium Experience mod. They share generic ad textures (mostly identical files), so their order among themselves doesn't matter |
| 2 | Stadium | Madden 27 Stadium Experience Mod 2.3, Madden 27 Jumbotron Mod 2.7 | Share one Cardinals ribbon board; same author |
| 3 | Crowd | Dynamic Crowd Density Tier 1–4 | **One at a time** (README: overlapping crowd assets) |
| 4 | Kick meter | Shifted Kick Meter 1.0 | Must sit above the scorebug: both scorebug packs also edit the kick meter widgets |
| 5 | Scorebug | M27_NFLScorebugs_CBS_v3 / _FOX_v3 | **One at a time** (325 shared assets) |
| 6 | Broadcast music | Real Broadcast Music CBS / FOX Primetime 1.4 | **One at a time** (161 shared). Sits above the presentation mods so its primetime cues win (60+ shared music assets) |
| 7 | Presentation | m27 MNF, SNF, TNF 2.3; m27 CBS 2.3.1 / FOX 2.3 | CBS and FOX are **one at a time** (78 shared assets, intro/replay videos among them). MNF/SNF/TNF can stay on with either; they only share end-of-game and Super Bowl music |
| 8 | Logos | CBS / FOX NFL Team Logos 1.4 | **One at a time** (446 shared) |
| 9 | Cutscenes / camera | DOF Enabler, More Gameday Cutscenes | Share 10 camera presets; DOF Enabler above keeps its depth-of-field settings. Same author; check in game |
| 10 | Visuals | BetterGrass Medium, No Film Grain+, lighting overhual, Noblurry, M27 yellow first down marker | Noblurry shares the field grass/turf settings with BetterGrass and the global visual environment with No Film Grain+; keep it at the bottom of this group so the others win |
| 11 | Ball | Mudded Wilson NFL Ball / BCA Pink Oct | **One at a time** (football texture). BCA Pink is October only |
| 12 | Players | M27 Unlocked 0.84B, Hair Fix and Faces, Cyberface Arch Manning, Cyberface Dante Moore, UA-LV Justin Jefferson, JJefferson UA Blur Smoke, smallpads27_2 | Share only the player-head bundle table, which the Mod Manager merges. M27 Unlocked is required by several of these |
| 13 | Audio | Immersive Audio Overhaul, Realistic Stadium Sounds 0.4, Realistic Entrance Music 2.0, Normalized Holding Audio 1.0 | No overlaps |
| 14 | Sim / franchise | Sabos Franchise Mod 1.3, Sabos Gameplay Mod 1.2.1, Roster Size Limit increase 1.1, Special Teams Formations | Franchise and Gameplay share 8 identical tuning chunks and one merged database chunk with the roster mod: no conflict. Roster size only takes effect in a new franchise (PC_MIGRATION_PLAN §4.2) |
| 15 | Gameplay alt | autoplaycall (EJ) | Shares one chunk with Sabos Gameplay, and Sabos says not to combine gameplay mods: **one at a time** with Sabos Gameplay |
| 16 | Menus / UI | Madden120FPSMenus / 60FPSMenu 1.1, NO Bootflow Video 1.6, MUT Remover 1.6, No Offline Warning 1.0.2, No VRAM Warning, Halftime Off 1.4 | The two FPS menu mods are **one at a time**; 120 matches the NVIDIA 120 FPS cap (plan §3). MUT Remover's one shared chunk is merged; NO Bootflow Video (18 `content/fmv/fe/bootflow` EBX assets, build 3468304) has no overlaps |

## 3a. The `Default` pack (matches Shady Mike's list)

Written 2026-10-29 into `manager_config.json` to match the applied list in Shady Mike Gaming's *My COMPLETE Madden 27 Mod List!* (YouTube `pG2SaNC1r30`, the scroll at ~0:56–1:08; MMC Edition 1.1.0.6). His list numbers mods 64 (lowest priority, top) to 1 (highest, bottom) in folders: Miscellaneous, Presentation / Broadcast, Field, Player Likeness, Accessories & Equipment, Jerseys, High Priority. The pack keeps his order and his on/off state for every mod we have; the frame shows his setup for a Prime TNF game. 21 of the 71 mods are on:

- **On:** MUT Remover, Mudded ball, No VRAM Warning, yellow first down marker, lighting overhual, Noblurry, Shifted Kick Meter, Immersive Audio Overhaul, Prime TNF presentation, NFLScorebugs FOX v3 and CBS v3, More Gameday Cutscenes, DOF Enabler, BetterGrass, Stadium Experience, Jumbotron, Hair Fix and Faces, M27 Unlocked, smallpads27_2, Special Teams Formations, autoplaycall.
- **Off, as in his list:** Halftime Off, SNF/MNF/FOX/CBS presentations, both Real Broadcast Music mods, Sabos Franchise Mod and Sabos Gameplay Mod. He uses autoplaycall instead of Sabos Gameplay and keeps it above any gameplay mod.
- **Off, not in his list** (placed in the matching folder's spot so turning one on needs no reordering): BCA Pink Oct, both FPS menu mods, No Offline Warning, No Film Grain+ (above Noblurry), Realistic Stadium Sounds, Realistic Entrance Music, Normalized Holding Audio, CBS/FOX team logos (next to their scorebug), the 22 stadium attachments (above Stadium Experience), the 4 crowd tiers, both cyberfaces, both Justin Jefferson cleats, Roster Size Limit increase.
- **His mods we don't have:** Old Style Portraits, Brandon Gaudin/Charles Davis Only, Modern UI, No Music in Practice, CM Clean Screen Base and its three CMCS add-ons (player indicator, passing meter, ball landing), CalebWilliamsMustache, RFM Tattoos, NoWeatherVisorRemoval, Modern Practice Attire, Speedflexchinstrap, Turtlenecks and Turtleneck_Replacement, 16 jersey/rebrand mods (all but Updated Mascots Jerseys off), 2017-18 Companion (off), HurtsSplashScreen. (`NO Bootflow Video 1.6` added 2026-11-02.)
- **Version gaps:** he runs Stadium Experience 2.0, Jumbotron 2.5, Halftime Off 1.3, Sabos Gameplay 1.1 and **autoplaycall v4**; ours are 2.3, 2.7, 1.4, 1.2.1 and an autoplaycall whose header says version 1, so ours is probably older.

How he switches networks (transcript ~15:30–16:45): for a FOX game turn on FOX presentation, FOX Real Broadcast Music and the FOX scorebug and turn off everything CBS; the reverse for CBS. The two scorebugs only replace the main bug, so one can stay on for SNF/MNF/TNF games, but the network music and presentation go off and the primetime presentation goes on. The pack has **both** scorebugs on because that's what the frame shows; CBS (higher) wins where they differ, so untick one.

Where his order differs from §3: the scorebugs sit above Shifted Kick Meter, so the scorebugs' copies of the two kick meter widgets win. Move Shifted Kick Meter above the scorebugs if the shifted meter doesn't show.

His UI folders aren't part of the pack string; they would have to be recreated in the UI.

## 4. Per-game packs (`pipeline/mod_packs.py`)

**Pack format.** Packs live in `C:\Users\jrere\AppData\Local\MMC\manager_config.json` under `Games.Madden27.Packs`, one string per pack: `"<file>.fbmod:True|<file>.fbmod:False|..."` (`True` = enabled), listed from **lowest priority to highest**, so the last mod in the string wins a shared asset (checked 2026-10-29: a pack with MUT Remover lowest and More Gameday Cutscenes highest was saved as `MUTRemover1.6.fbmod:True|No VRAM Warning.fbmod:True|More Gameday Cutscenes.fbmod:True`). `Games.Madden27.Options.SelectedPack` names the active pack. The UI reads the file fresh on every start (checked 2026-10-29: a scripted `MuTest` pack with one mod disabled opened selected, with the same mods, order and on/off states), but while it is open it keeps its own copy and can save it over the file, so the file is only edited while `MMCModManager.exe` is closed. `MMCModManager.exe -launch <pack name>` starts the game with a saved pack. To skip the game picker, set `GlobalOptions.UseDefaultProfile` to `true` and `GlobalOptions.DefaultProfile` to `"Madden27"` in the backed-up config while the manager is closed. Verified 2026-11-02 with the isolated research pack: the existing CLI helper reached Madden without another picker handoff. Windows administrator consent is separate and may still require user input. Mods apply at launch, so a switch happens between games, not mid-game. To write a pack from the table in §3, reverse it: the table's last row goes first in the string.

**What a game's pack is.** The hand-kept **`Mu Base`** pack (JR plays from `Default`, so it can't be the base) with three groups switched for the game:

| Group | Rule |
|---|---|
| Broadcast window (`games.game_time`) | Thu from 6 PM → TNF; Mon → MNF; Sat/Sun from 6 PM → SNF (also playoff evening games and the Super Bowl); anything else → **CBS** when the road team is AFC, **FOX** when it's NFC (the NFL's afternoon rule). CBS/FOX: that network's presentation, Real Broadcast Music, scorebug and team logos. Primetime: its own presentation, the **FOX** scorebug and logos (the FOX pack has primetime bugs; JR, 2026-10-29), no network music |
| Ball | BCA Pink when the game's date (`newsroom.social_publish.kickoff`: week 1 opens the Thursday after Labor Day) is in October, Mudded ball otherwise |
| Crowd | Playoff games: **Full** (no crowd mod, Madden's sold-out stands). Regular season: score = 100 × (0.50 home popularity + 0.30 home form + 0.20 opponent popularity) + 8 division game + 6 primetime + 6 week 15+ with the home team at .500 or better. Popularity is the team's rank among the 32 by `team_seasons.popularity_index` (0–1; last season's until this one has values); form is the home team's win share in completed regular-season games before the week, blended with last season's until 4 games are played. Full ≥ 80, Tier 1 (80%) ≥ 54, Tier 2 (70%) ≥ 40, Tier 3 (60%) ≥ 25, Tier 4 (40%) below. Calibrated on 2036 (regular season: Full 12%, Tier 1 38%, Tier 2 24%, Tier 3 18%, Tier 4 8%); 2035 comes out 11 / 42 / 21 / 17 / 9% |

Every other mod keeps the state and position it has in `Mu Base`. **`Mu Base` (JR, 2026-10-29; updated 2026-11-02)** keeps the §3a order with Shifted Kick Meter moved just above both scorebugs (every pack now has a scorebug on, and both scorebug packs edit the kick meter widgets). Always on (47): NO Bootflow Video 1.6, Sabos Gameplay Mod 1.2.1, Sabos Franchise Mod 1.3, Roster Size Limit increase, Special Teams Formations; attire (M27 Unlocked, which the cyberfaces and gear mods need, smallpads27_2, both Justin Jefferson cleats); Stadium Experience, all 22 stadium attachments, Jumbotron; BetterGrass, DOF Enabler, More Gameday Cutscenes; Normalized Holding Audio, Realistic Entrance Music, Realistic Stadium Sounds, Immersive Audio Overhaul; Shifted Kick Meter, No Film Grain+, Noblurry, lighting overhual, yellow first down marker; No VRAM Warning, 120 FPS Menu (the 2 cyberfaces and No Offline Warning are currently omitted from `Mu Base`). Off: MUT Remover, Halftime Off. **Hair Fix and Faces is broken**: on 2026-10-29 Madden crashed when loading into a game with it on (found by splitting the video's mods into debug packs: the current-build half loaded, the older-build half crashed, then Hair Fix alone), so JR moved it to `C:\Madden27Modding\Broken\`. It was made for game build 3235055; Madden is on 3468304 (the Mod Manager's `madden27.cache`, 10/21 patch). 24 other mods were made for older builds; whether each of them loads cleanly wasn't recorded beyond Hair Fix being the one that crashed. 60FPSMenu 1.1 was moved out of the Mods folder to `C:\Madden27Modding\Removed\` (JR: not needed next to the 120 FPS menu), and autoplaycall was removed by JR. Mods are matched by file-name pattern (e.g. `^M27_NFLScorebugs_(CBS|FOX)`), so a newer version of a switched mod keeps working. Each combination gets its own named pack, e.g. `Mu FOX Tier2 Mudded`, `Mu MNF Tier1 BCA`, `Mu SNF Full Mudded`, created only when a game needs it, so the dropdown shows which combination ran.

**2026-11-24, temporarily off: `M27 Unlocked` and its dependants (JR).** `M27_Unlockedv84B.fbmod` is what made a franchise load
die at the offline `PROGRESSION_WARNING` (`MADDEN_FAILURES.md` §8) and it was also skewing the sim numbers, so it is off — and with
it, the mods that require it: `smallpads27_2`, `UA-LV- JustinJefferson` and `JJefferson-UA Blur Smoke Custom`. They are disabled in
`Mu Base`, `Mu Test` and `Mu Tune` (config backup
`manager_config.backup-<timestamp>-before-unlock-dependents.json`), which costs the unlocked face and gear content **until updated
builds exist** — JR's read is that they may not yet. **Enabling any of them again requires a working `M27_Unlocked` first**, and a
franchise-load test, because nothing else changed. The pack fingerprints moved with this edit, so a second box must re-copy and
re-verify rather than trust the number it had.

**2026-11-24 evening: the second update that day (game build 3487916) and the restored packs.** EA updated Madden again at
**18:55–18:56 EST** (`GamesManagerProxy::initiateUpdateV3 … slug[madden-27-base-game]` 23:55:10Z, `installedStatus=[Installed]`
23:56:12Z) from the **already-running** client — no sign-in was needed; `Madden27.exe` stayed 254,252,944 bytes. `MmcHarness.exe
info` reads `game_build`/`cache_build` **3487916** (file system head), while EA's own `game_installed_version` stayed
**`v-1.0.141.28472`**, so that string is not a build marker (`MADDEN_FAILURES.md` §6). JR: **`FranchiseMod2.2.fbmod` and the
Jumbotron mod are refused on this build.**
- **The packs were restored from `manager_config.backup-20261124-140910-before-unlock-dependents.json`** (52 packs) with the
  current config copied first to `manager_config.backup-20261124-191906-before-restore.json`. Only the six names below were
  turned **off** — 21 enabled flags — and nothing else moved: every pack's entry list and order is the backup's.
  - `FranchiseMod2.2.fbmod` — Mu Test, Mu Tune.
  - `Madden 27 Jumbotron Mod (2.7).fbmod` — Mu Base, Mu Test, Mu Tune, Mu Base NoStadium.
  - `smallpads27_2`, `UA-LV- JustinJefferson`, `JJefferson-UA Blur Smoke Custom` — Mu Base, Mu Test, Mu Tune, Mu Bench, Mu Base
    NoStadium (the 14:09 backup predates the 14:09+ edit; `M27_Unlockedv84B.fbmod` itself was already off in every pack).
- **Enabled counts now:** `Mu Base` 68/17, `Mu Test` 71/17, `Mu Tune` 71/18, `Mu Bench` 67/19, `Mu Base NoStadium` 45/19.
  `SelectedPack` stays `Mu Tune`. Fingerprints (the restore and the rebuild below): `Mu Base`
  `5037224a21b6ae663b310674b6bcef8ac17deaad508570141624c745faebde71`, `Mu Test`
  `bcde9400d37f8d0902323bc63564e3a0cdb493358c9992d46fbdbc13e25fbbf2`, `Mu Tune`
  `69e370c5d422f207924018d88affb1e3190b288a0b3efb15487d8d8cf801e9ea` — a second box re-copies and re-verifies rather than
  trusting the numbers it had.
- **Our own legacy mod was rebuilt for the new head and swapped in place** (same entry, same position, name only):
  `Mu_FranchiseOnly_b3487906.fbmod` → **`Mu_FranchiseOnly_b3487916.fbmod`** (51,907 bytes, sha256 `18a71da1…6010b6`; 7 resources,
  `check.json` game_version 3487916) in `Mu Base`, `Mu Test` and `Mu Tune`. The vanilla `common/ui/node_fe/mainmenu/corenode.ast`
  is **byte-identical** on 3487916 (54,255 bytes, sha256 `4cf0a1c6…48de1`, `export-legacy` + `cmp` against the 3487906 copy), so
  only the merged `ContentShared/global/RtamStorages/Presentation_Common` collector chunk was re-issued; build slug
  `franchise_only_b3487916`. Backup before the swap: `manager_config.backup-20261124-192350-before-franchise-only-3487916.json`.
- **The face pack was rebuilt but is off and unnamed:** `Mu_Buf12_b3487916.fbmod` (73,515,494 bytes, sha256 `1cbf890a…2126f9d0`,
  1,071 payloads, 12/12 faces) is in the PC-1 `Mods/Madden27` folder (in the repo tree `data/mod_builds/buf_12_b3487916/` holds `manifest.json` only, without `.fbmod`, `build.log`, or `check.json`); the packs still carry `Mu_Buf12_b3487906.fbmod`, **off**, as restored, and
  its 2026-11-18 apply-NRE is still open (`MOD_BUILDING.md` §8).
- **The launch is proven on `Mu Tune`, through JR's elevated Task Scheduler task.** JR updated MMC's SDK at 19:57
  (`TmpProfiles/MADDEN27SDK.dll`, 25,131,008 B; `madden27.cache` rebuilt 20:06), which cleared the *Update Profile SDK*
  window. The pilot's own launch then stopped **twice** at `mmc-moddata-leftover`: MMC's **elevated symlink step** cannot be
  approved by the pilot's unelevated `cmd.exe /c start` — the UAC prompt goes unanswered and `crashlog.txt` reads `The
  operation was canceled by the user` in `FrostyModExecutor.RunSymbolicLinkProcess` (20:08 and 20:20), leaving
  `ModData\<pack>` a skeleton each time. The route that needs no click is JR's Task Scheduler task
  `\Mu Madden Research Launch` (RunLevel **Highest**, Interactive), which runs `MMCModManager.exe -launch "<pack>"`
  elevated. Its stored action is `-launch "Mu Tune"`, and a COM `Run("Mu Test")` parameter is ignored (the action has no
  `$(Arg0)`), so **the pack applied and launched was `Mu Tune`** — fingerprint
  `69e370c5d422f207924018d88affb1e3190b288a0b3efb15487d8d8cf801e9ea` (71 entries / 18 enabled).
- **The proof is the applied tree's own receipt.** `ModData\Mu Tune\Data\mods.json` (written 20:33) holds **18** mods:
  exactly the pack's 18 enabled, **in its order**, none extra, each with a version — including
  **`Mu_FranchiseOnly_b3487916.fbmod` v1.0-b3487916**, our rebuilt mod accepted on 3487916. `crashlog.txt` was last
  written 20:20, before this apply, so nothing was refused.
- **Catalog check on the new build, with the pilot's own classifier:** `ACCOUNT_ERROR` (MMC's notice, ×3) → **`FRANCHISE_LANDING`**; four looks (`0001_ACCOUNT_ERROR`–`0004_FRANCHISE_LANDING`, no `TITLE_SCREEN` look in that receipt), no UNKNOWN frame and no anchor
  failure (`data/pilot_runs/2026-11-24_2036_new_build_catalog_check/`). The boot path and the Mu Franchise Only panel
  still read on 3487916 (`TITLE_SCREEN` was verified later in `2247`/`2249`).
- **`Mu Test` is proven on 3487916 too, through JR's own task (2026-11-24 22:40, `mu-test-launch`).** JR created one
  task per pack, so the elevation wall needs no click for any of them: `\Mu Madden Launch Mu Test` holds
  `-launch "Mu Test"` at **RunLevel `HighestAvailable`** (`Mu Base`, `Mu Bench` and `Mu Tune` have the same shape). With
  `MU_LAUNCH_TASK="Mu Madden Launch Mu Test"` the pilot read that task's **own XML**, confirmed it names `Mu Test`, and
  started it with `schtasks /run` — no UAC, no click, `status: ok` in **3.7 min**
  (`data/pilot_runs/2026-11-24_2240_mu_test_b3487916_launch/`).
  - **The proof is the applied tree, not the config.** `ModData\Mu Test\Data\mods.json`, written **22:43:03**, holds **17**
    mods: exactly the pack's 17 enabled, **in its order**, none extra, every one versioned — **`Mu_FranchiseOnly_b3487916.fbmod`
    v1.0-b3487916** among them, so the rebuilt legacy mod is accepted on 3487916 in `Mu Test` as well as `Mu Tune`. No
    `Mu_Buf12*` entry appears in the tree (the packs still carry the old `Mu_Buf12_b3487906.fbmod`, **off**; the 3487916
    build is in the Mods folder and unnamed). The tree is **35 files / 615 MB**, newest write 22:43:03, and `crashlog.txt`
    is untouched since **21:03** — nothing was refused.
  - **Catalog check with the pilot's own classifier, from a cold boot in the same run:** `BOOT_SPLASH` (`PRESS ANY BUTTON`)
    → `ACCOUNT_ERROR` (MMC's notice) → **`FRANCHISE_LANDING`** (22:43:57), then a steady read with no `UNKNOWN` frame and
    no anchor failure (`data/pilot_runs/2026-11-24_2249_mu_test_catalog_walk/`: the title's own `PRESS ANY BUTTON`, one
    Space, lands and holds). The 16 frames before `BOOT_SPLASH` read `UNKNOWN` by design — the EA legal/load cards
    (no OCR words, `SPORTS`, `ELECTRONIC ARTS`, `It's in the game`) — and the boot press-through walked them with no
    stop. On this pack the title frame reads `TITLE_SCREEN` through `*MADDEN*` (the `OMADDEN±27` glyph-folded reading)
    plus `PROFILE UNAVAILABLE`.
  - **A game with no EA profile leaves the landing page by itself:** `FRANCHISE_LANDING` returned to `TITLE_SCREEN` after
    **~50–58 s** (`49.89–58.25 s`, `0002_FRANCHISE_LANDING` → `0008`/`0009`; `67.64 s` counts from `0001_TITLE_SCREEN`) with no input in one measured return (`data/pilot_runs/2026-11-24_2253_mu_test_idle_bound/`; `2026-11-24_2251_mu_test_landing_hold/` held `FRANCHISE_LANDING` 40 s without returning). A run that
    reaches the page and then pauses a minute finds the title again; it is the game's own idle return, not the pack.
- **Still not proven:** the face pack `Mu_Buf12_b3487916` — named by no pack as restored (the packs carry the old
  `Mu_Buf12_b3487906.fbmod`, **off**), and its 2026-11-18 apply NRE is still unmeasured. 2026-11-28: the face work has a
  pack of its own, **`Mu Faces`**, which now names a fresh rebuild (`Mu_Buf12v2_b3487916`, § below); the next launch
  through that pack is the measurement, and the NRE question is still open until it lands.
- **One leftover worth knowing about:** `ModData\Mu Base` is an **empty skeleton** (0 files, 21:01) and `crashlog.txt`'s
  21:03 entry is *"The operation was canceled by the user"* in `FrostyModExecutor.RunSymbolicLinkProcess` — the
  unanswered-UAC shape of §6 item 3, from an **unelevated** attempt at a `Mu Base` apply, not from the task route. No
  session deleted it; a `Mu Base` launch rebuilds it, but a skeleton can draw the `mmc-moddata-leftover` errors, so
  delete `ModData\Mu Base` before the next `Mu Base` run.

**2026-12-08 update recovery (3487916 → 3491796, `hydrogen2-mod-update-dec8`):** EA's Dec 8 Madden 27 patch (`3491796`) broke `Mu_FranchiseOnly_b3487916.fbmod` at apply time (*"Please ensure that this mod is up to date or compatible with the latest game version."*). `common/ui/node_fe/mainmenu/corenode.ast` stayed byte-identical (`54,255` B, sha256 `4cf0a1c6…48de1`), while the `Presentation_Common` collector moved to `955b4f17-2cdb-6e10-b0d3-56ff65ebdf41`. Rebuilt `franchise_only_b3491796` as `Mods/Madden27/Mu_FranchiseOnlyB3491796.fbmod` (`51,889` B, sha256 `aa508b11…ac607`, `check.json` OK) and swapped it **in place** across `Mu Base`, `Mu Tune`, `Mu Bench`, `Mu Faces`, and `Mu Test` (restoring `Mu_PortraitSpikeCoker.fbmod` on `Mu Test`; backups `manager_config.backup-20261208-182121-before-mu-test.json` and `manager_config.backup-20261208-183723-before-franchise-only-3491796.json`), leaving `SelectedPack` on `Mu Base` for `P6-04`. Updated pack fingerprints (`pipeline.mod_packs.pack_fingerprint`, `files_complete: true`):
- `Mu Base`: `1526c2b919e015c20c184ea2100475ff7baa27daafa26ed56f4e3ad1b9518cef` (`69` / `18`)
- `Mu Tune`: `9a395a40b31ca7e933b0253fb5825fc7f0748024ecfdad5f1149306f70fc2393` (`70` / `19`)
- `Mu Bench`: `8c825b09a21a19f944b45795031a2f3ada5e9a2f4a8bc1d8eadcd17395d0bfa9` (`69` / `18`)
- `Mu Faces`: `26ea6bf42eaa3d570805e34dfbdcc06dc16c10f98753ffae33704d47209051c1` (`69` / `18`)
- `Mu Test`: `652dbbd3502624714ddd6de07a9d153f1bbe103fee33611ad1a99558c7036482` (`70` / `19`)

Cleared stale pre-Dec-8 `ModData/{Mu Test,Mu Tune,Mu Bench,Mu Faces}` and verified clean launches (`applied_verified: true`, `data_path_verified: true`, `landing_screen: "modded"` → `FRANCHISE_LANDING`, `crashlog.txt` untouched) on `Mu Test` (`2026-12-08_182313_launch` / `2026-12-08_182852_launch`), `Mu Tune` (`2026-12-08_183808_launch` / `2026-12-08_184038_launch`), and `Mu Base` (`2026-12-08_184124_launch` / `2026-12-08_184339_launch`). Note `Mu Bench` and `Mu Faces` were updated in `manager_config.json` and had their stale `ModData` cleared, without separate live launches (`Mu_Buf12v2_b3487916_r5` and all non-legacy `Mu_*` assets were verified present in the `3491796` index/harness).

**2026-12-17 update recovery (3491796 → 3495249, `new-build-recovery-dec17`):** EA's Dec 17 Madden 27 patch (`3495249`) left `common/ui/node_fe/mainmenu/corenode.ast` byte-identical (`54,255` B, sha256 `4cf0a1c6…48de1`) and the `Presentation_Common` collector chunk unchanged (`955b4f17-2cdb-6e10-b0d3-56ff65ebdf41`), so the legacy mod was not broken at apply; it was rebuilt under the new stamp as `franchise_only_b3495249` → `Mods/Madden27/Mu_FranchiseOnlyB3495249.fbmod` (`51,948` B, sha256 `75902817…f038500`, `check.json` OK) and swapped **in place** across `Mu Base`, `Mu Tune`, `Mu Test`, `Mu Bench`, `Mu Faces` (backup `manager_config.backup-20261217-075338-before-franchise-only-3495249.json`; old `Mu_FranchiseOnlyB3491796.fbmod` left on disk). `Mu Test` was restored to the `Mu Base` + one mod invariant (`Mu_PortraitSpikeCoker.fbmod` last, 71 entries / 20 enabled — the 2026-12-15 `fatrot-1` promotion had landed in `Mu Base` only); `SelectedPack` was put back to `Mu Base` after the launches (backup `manager_config.backup-20261217-083204-before-selectedpack-restore.json`). Updated pack fingerprints (`pipeline.mod_packs.pack_fingerprint`, `files_complete: true`):
- `Mu Base`: `e1978953823b84c54905e33da5a716e4e2d16f6d90047b366c7922de09fb184a` (`70` / `19`)
- `Mu Tune`: `aac63990871f7e2d423c6a6b2d2747432d081e8bcd8258086e23996344e68d65` (`70` / `19`)
- `Mu Test`: `ab19b0a4bd2b7e2ddb3341be5fffef0b75318de0d88ab14d5654266307f99473` (`71` / `20`)
- `Mu Bench`: `49963abf2bd7d0a62d0675b14dc8069bf477bc33ec9e629f34627de2e096d2b1` (`69` / `18`)
- `Mu Faces`: `5f59b6f244277a7c86cb44ee9424d8b720f4d60612d9f7d4e866464413a0600f` (`69` / `18`)

JR updated the MMC SDK at 07:39 (`TmpProfiles/MADDEN27SDK.dll`, 25,131,520 B, sha256 `af57f7e2…b2733f`); the manager consumed it into `Profiles/` and rebuilt its cache at 08:05 (97,478,050 B, ~8 min first start). Set `MMC_CONFIG=/mnt/c/Users/jrere/AppData/Local/MMC/manager_config.json` for every pilot call on PC-1: a second `manager_config.json` under `C:\Users\MuAgent\AppData\Local\MMC` makes `pipeline.mod_packs.config_path()` refuse the ambiguous glob, so `config_fingerprint` is null and `applied_verified` false. With the pre-update `ModData/{Mu Base,Mu Test,Mu Tune}` trees cleared (`Mu Bench` / `Mu Faces` had none), all five packs reached `FRANCHISE_LANDING` (`landing_screen: "modded"`, `applied_verified: true`, `data_path_verified: true`, `crashlog.txt` untouched at 2026-12-14 05:02:55) on `3495249` via the scheduled tasks: `Mu Base` `data/pilot_runs/2026-12-17_080949_launch`, `Mu Test` `2026-12-17_081420_launch`, `Mu Tune` `2026-12-17_082147_launch`, `Mu Bench` `2026-12-17_082311_launch`, `Mu Faces` `2026-12-17_083042_launch`, every applied `mods.json` naming `Mu_FranchiseOnlyB3495249.fbmod` v1.0-b3495249. A pack launched straight after a splash dismissal (EADesktop had been killed) exited MMC with no Madden window; rerunning the same launch once EADesktop was back reached the landing (`Mu Tune`, `Mu Faces` each needed that one retry).

**`Mu Base` carries Mu Franchise Only (2026-11-11).** At JR's request `Mu_FranchiseOnly.fbmod` is enabled on top of `Mu Base` (highest priority, last in the pack string): it replaces `common/ui/node_fe/mainmenu/corenode.ast` so the main menu is only FRANCHISE, with the Franchise panel (CONTINUE / CREATE LOAD / SEARCH) drawn on it. `MUTRemover1.6` is off in that pack and `Mu_FranchiseMenu` is not in it, because all three touch that file. `Mu Base` therefore has no main-menu Settings route, so the pilot's `set-setting` needs vanilla or `Mu Base` with `Mu_FranchiseMenu` on (audit-2 L2, M-0447). Written 2026-11-11 with the Mod Manager closed; backup `manager_config.backup-20261111-052856-before-mu-base-franchise-only.json`; every other entry and `SelectedPack` (`Mu Test`) unchanged, and read back. Each pack `pipeline/mod_packs` builds from `Mu Base` inherits the mod; `Mu Test` already carried it.

```
python3 -m pipeline.mod_packs seed-base --from Default          # once: copy a pack into Mu Base (never overwrites)
python3 -m pipeline.mod_packs plan [--season S] [--week W] [--team ABBR]
python3 -m pipeline.mod_packs write --team NYG [--week W] [--dry-run] [--launch]   # or --game <games.id>
```

`plan` lists each game's window, crowd score and pack. `write` builds the game's pack, refuses while the Mod Manager is open (`tasklist.exe`), writes it and selects it; `--launch` then runs `MMCModManager.exe -launch "<pack>"` through `cmd.exe start` (the exe runs as Administrator, so Windows can ask for consent; CLI launch verified 2026-11-02 with the default-game preference above). Reads `DATABASE_URL` (default: the active franchise, `db.franchises`), `MMC_CONFIG` (default: the one `manager_config.json` under `C:\Users\*\AppData\Local\MMC`) and `MMC_MANAGER_DIR`. Tests: `tests/test_mod_packs.py`.

Example, 2036 Giants: week 6 MIN @ NYG Mon 8:30 PM → `Mu MNF Tier1 BCA` (score 77.0); week 7 CLE @ NYG Sun 1:00 PM → `Mu CBS Tier1 BCA`; week 17 NYG @ ATL → `Mu FOX Tier3 Mudded` (28.6); wild card NYG @ AZ → `Mu FOX Full Mudded`.

Not built: pink gear on only some players (the BCA mod replaces shared textures, so it is all-or-nothing as shipped; per-player would mean editing it in MMC Editor), and wiring `write` into the weekly run so the next game's pack is ready after each week (planned: PC_MIGRATION_PLAN §5.2).

**2026-11-28: the `Mu Faces` pack — the face build gets a pack of its own (JR's brief, `builder-105`, board M-2678).** JR
approved a dedicated pack so the three proven packs stay untouched. Written with **MMC closed** (`MMCModManager.exe` absent
from `tasklist`; `mmc.exe` is the Microsoft Management Console, not the manager) after
`manager_config.backup-20261128-092520-before-mu-faces.json` (byte-identical to the config it copied, sha256 `94cb38ea…`).
- **`Mu Faces` = `Mu Base` entry for entry, plus one:** all **68** entries in `Mu Base`'s exact order with its exact enabled
  flags (**17** on), then one face build appended last (highest priority) — **69 entries / 18 enabled**. `Mu Base`'s own
  `Mu_FranchiseOnly_b3487916.fbmod:True` (index 67) comes with the copy, so `Mu Faces` carries Mu Franchise Only on too; it
  is the copy, not an assumption.
- **The two stale face builds are not in it** (`Mu_Buf12.fbmod`, `Mu_Buf12_b3487906.fbmod`); `Mu Test` and `Mu Tune` are
  untouched, and so is `SelectedPack` at the time of the write — `-launch <pack>` applies the named pack without reselecting
  it, so nothing in JR's dropdown moved.
- **Fingerprint: `ee62b2a0efa3d4a22c1a321ef604a33d0183f0e67a2d4c5303837dfc2e7a36f4`** (`pipeline.mod_packs.pack_fingerprint`,
  `files_complete: true`; the enabled face build resolves to `Mods/Madden27/Mu_Buf12v2_b3487916.fbmod`, 67,299,600 B). The
  three proven packs' fingerprints are **unchanged** by both writes and still match the 2026-11-24 record: `Mu Base`
  `5037224a…de71` (68/17), `Mu Test` `bcde9400…bbf2` (71/17), `Mu Tune` `69e370c5…e9ea` (71/18). Packs **52 → 53**; the only
  key that ever differs from a backup is `Mu Faces`, and `CollegeFB27` is byte-identical.
  **The entry was the v1 build for an hour** (fingerprint `a7b6f323…88c7`, `Mu_Buf12_b3487916.fbmod` at 73,515,494 B) until
  the finding below replaced it; backup `manager_config.backup-20261128-100752-before-mu-faces-v2.json`, both writes with
  MMC closed.
- **The launch route is owed and is JR's one action:** the pilot can only launch a pack whose **scheduled task XML names
  it** (`jobs.task_launch_command`), and `Register-ScheduledTask` refuses unelevated (`Access is denied`, measured). The
  missing task is `\Mu Madden Launch Mu Faces`, cloned from `Mu Bench`'s XML at `RunLevel HighestAvailable` — see the board
  NOTICE for the exact PowerShell. No existing task's action is edited.
- **The applied tree is the only proof, and it is still owed:** `ModData\Mu Faces\Data\mods.json` after the first launch
  must hold exactly the 18 enabled entries in order, with `Mu_Buf12v2_b3487916.fbmod` v1.0-b3487916 among them and no
  `Mu_Buf12.fbmod`/`Mu_Buf12_b3487906.fbmod`/`Mu_Buf12_b3487916.fbmod` line. A config name is not evidence (§ above,
  M-2584).
- **What the first entry carried, and why it was replaced (measured 2026-11-28).** The original `Mu_Buf12_b3487916.fbmod`
  holds the **`buf_12` (v1) textures**: `data/mod_builds/buf_12_b3487916/manifest.json`'s `png_sha256` values equal
  `data/facescan/cohorts/buf_12/painted/*.png` (drawn 2026-11-14), not `buf_12_v2`'s, and `buf_12_v2`'s own manifest had
  `mod: null` on every row — painted, never built. Scored the same way as v2 (ArcFace `buffalo_l`, front render vs the
  player's AI headshot, rank among 12): the **built v1 faces are mean 0.0764, rank 1 for 3 of 12, 0/12 at or above 0.32**
  (`data/facescan/cohorts/buf_12/render_scores_v1_built.json`), so an in-game pass through the pack as first written would
  have measured the old UV painter — the −11.4% conversion itself came from one v1 face (Benford 0.1670 → 0.148 in game).
- **The rebuild the pack now names (2026-11-28, `builder-105`, board M-2687).** Re-painted with the **current painter**
  (`facescan_build paint --painter project`, `headshots/facescan/project.py`, the default) at `main` **`d8235de1`** with no
  dirty file in `headshots/facescan` or `tools/facescan_build.py`, into `buf_12_v2/painted_r2/` (all 12 PNGs differ from the
  11-24 set, `551d02c4…` → `5bd8d055…` for Bass — the 11-24 set was not the current painter's output). **Blender likeness of
  the new painted set: mean 0.3198, rank 1 for 10/12, 6/12 at or above 0.32** (`buf_12_v2/render_scores_r2.json`; note per D101 this real-player cohort is a relative **Blender-to-in-game conversion check**, not a Tier T pass rate, and its `r2` bases reused the 2026-11-24 match from before `9890cf87` compatibility-first ordering). Built with
  the harness (`facescan_build build`, 12/12, failed 0) as **`Mu_Buf12v2_b3487916.fbmod`** — title `Mu Cyberfaces buf_12
  v2`, version `1.0-b3487916`, **955 payloads**, sha256 `619124ac…4e82`, project `buf_12_v2_b3487916.fbproject` (98 MB), all
  12 asset families present in the parse. Manifest `data/mod_builds/buf_12_v2_b3487916/manifest.json`. The v1 file **stays
  on disk, unnamed** (`Mu_Buf12_b3487916.fbmod`), so the dated build is never silently overwritten; the two share all 12
  asset names, so only one may ever be on.

**2026-11-28: the in-game Tier T pass has a PC-1 save that opens as the Buffalo — `CAREER-TUNE-BUFV1`.** The roster page the
capture route needs is the **user team's** roster, and `CAREER-TUNE-BUFV1` (MD5 `00979be7…`, sha256 `db079313…`, 5,662,392 B, 2026-11-18 19:19, a copy
of `PTUNE-FACES`) is the one `CAREER-TUNE-*` clone on PC-1 whose `FranchiseUser` Owner row is the **Bills**
(`save_writer.mjs` `userTeam` reports `BUF already the user team (no change)`; every other TUNE clone reports `re-pointed
CAR -> BUF`, i.e. opens as the Panthers). All **12** `buf_12` cohort players are on team index 2 (BUF) in it — 11 `Signed`,
`Keleki Latu` on the Practice Squad — and **all 12 already carry the asset name our mod adds** as `PLYR_ASSETNAME`
(`BassTyler_21170` … `BellSkyler_1853`, read from `pc_save_reader.mjs`), so **the face mod alone changes the face and no save
write is needed** for the pass (the 2026-11-17 read-back found the same on `PTUNE`). `CAREER-TUNE-BUFV1` and every other save
are untouched: the check above ran the writer on copies with `--out` outside the saves folder.
**The pass's own commands (2026-11-28, updated after F1–F3).** `CAREER-TUNE-FC06` is the working
clone (from `CAREER-TUNE-BUFV1`, sha256 `db079313…`; `CAREER-TUNE-FC06` sha256 is `4ded5fc3…a5ca4d` — `FC05`/`FC06` differ from `BUFV1` because `clone_save` prunes). When `\Mu Madden Launch Mu Faces` exists:
```bash
export MU_PILOT_LOCAL=1 MADDEN_SAVES_DIR="/mnt/c/Users/jrere/Documents/Madden NFL 27/saves"
export MU_LAUNCH_TASK="Mu Madden Launch Mu Faces"
.venv/bin/python -m tools.madden_pilot launch --pack "Mu Faces" --timeout 900 --launch-grace 240
.venv/bin/python data/facescan/cohorts/buf_12/capture_buf12_pc1.py \
    --run-dir data/pilot_runs/$(date +%Y-%m-%d_%H%M%S)_capture_buf12_v2 \
    --cohort data/facescan/cohorts/buf_12_v2/buf_12_v2.json \
    --out-dir data/facescan/cohorts/buf_12_v2/in_game --load CAREER-TUNE-FC06
python3 -m tools.facescan_build check --cohort data/facescan/cohorts/buf_12_v2/buf_12_v2.json \
    --in-game data/facescan/cohorts/buf_12_v2/in_game \
    --manifest data/facescan/cohorts/buf_12_v2/manifest_r2.json
```
`capture_buf12_pc1.py` (git-ignored, beside `buf_12`, sha256 `2a59df30445152b266acedce9084587940b3ba811f7eb7f5226f11ae4f30cc45`) drives HUB_ROSTER → ROSTER (the geometry confirm) → ROSTER_LIST →
the **outlined** player row (`row_matches_player` + `selected_name`) → PLAYER_CARD (proves target first name and surname on the card before opening the editor, returning `card_mismatch` and backing out if unproved) → EDIT PLAYER (rail walk) → `tab_prev` (`Z`) → `PLAYER_EDIT_APPEARANCE`; it
validates each frame with `head_crop` and writes the **whole** 16:9 frame to `buf_12_v2/in_game/<player_id>.png` (never overwriting a passing frame with a refused one, and skipping `leave_card` when `not_on_roster`), then leaves through Back → DISCARD CHANGES → the card →
the list, so no appearance edit is written. `Keleki Latu` is on the practise squad, which the roster page does not list, so
he is expected to come back `not_on_roster`.

### Verified scheduled launch (2026-11-02)

JR-created Task Scheduler task `\Mu Madden Research Launch` runs the fixed MMC executable with highest privileges in the logged-in session. Arguments `-launch "$(Arg0)"` accept one pack-name parameter through Task Scheduler’s COM `Schedule.Service` / registered-task `Run` API. Explicit test with `Mu Research Away Conference Probe` returned task result0 and reached Madden’s title screen without a UAC/game-picker handoff. Ordinary Task Scheduler Run or `schtasks /run` does not supply that parameter. Only this pack has been exercised; no fresh mod rebuild was forced. The existing project launch helper still uses direct executable launch and has not been integrated with this task. Evidence: `verify_output/dynamic_presentation/2026-11-01/r3/away_spike/v051/scheduled_launch_receipt.json`.

**2026-11-28: the first in-game Tier T measurement — the pack applied, the faces did not score (`facescan-ingame-capture`).**
The run the runbook above was written for, executed on PC-1 through JR's task. Every command, and what it gave:

- **Launch (the open question):** `MU_LAUNCH_TASK="Mu Madden Launch Mu Faces"` + `madden_pilot launch --pack "Mu Faces"` → `status: ok` in **4.02 min** (`data/pilot_runs/2026-11-28_104358_launch/`), `launch_route: mmc`, game at `FRANCHISE_LANDING`. The task's own XML names `-launch "Mu Faces"` at `RunLevel HighestAvailable`.
- **The applied tree is the proof and it is clean.** `ModData\Mu Faces\Data\mods.json` (written 10:46) holds **18** entries: exactly the pack's 18 enabled, in its order, ending **`Mu_Buf12v2_b3487916.fbmod` v1.0-b3487916** ("Mu Cyberfaces buf_12 v2"), and **no** `Mu_Buf12.fbmod` / `Mu_Buf12_b3487906` / `Mu_Buf12_b3487916` line. `crashlog.txt` is untouched since **2026-11-24 21:03** — **the 2026-11-18 apply NRE did not recur**, so the build applies on 3487916.
- **Capture on `CAREER-TUNE-FC05`** (9 of the 12 frames; `data/facescan/cohorts/buf_12/in_game/<id>.png`): `Keleki Latu` came back `not_on_roster` (practice squad) **as the runbook expected**, and **`Tommy Doman Jr` and `Zane Durant` were refused by `head_crop`** — their renders are dim and backlit, the lit region merges head into jersey (329×155 and 625×269, aspect ~2.1–2.3), so the head-shaped test finds nothing. Two independent crop defects also showed: Skyler Bell's crop cut the chin off (no face detected), and `check` must be pointed at the **v2** manifest (`--manifest data/mod_builds/buf_12_v2_b3487916/manifest.json`) — its default is the cohort's stale v1 manifest, which still records Corbett and Bell as build failures.
- **Scores (`check --in-game`, floor 0.32, D46; AI targets, D101):** 8 scored, **mean 0.0434, 0 of 8 at or above 0.32**.

  | player | in-game | Blender (`render_scores_r2`) | delta |
  |---|---|---|---|
  | Tyler Bass | 0.0341 | 0.2614 | −0.2273 |
  | Jordan Hancock | 0.1048 | 0.3005 | −0.1957 |
  | Cole Bishop | 0.0656 | 0.4150 | −0.3494 |
  | Joe Andreessen | 0.0258 | 0.2971 | −0.2713 |
  | Christian Benford | 0.0673 | 0.3872 | −0.3199 |
  | Landon Jackson | 0.0863 | 0.3552 | −0.2689 |
  | Travis Clayton | −0.0758 | 0.3303 | −0.4061 |
  | Austin Corbett | 0.0393 | 0.3962 | −0.3569 |
  | Keleki Latu | — | 0.2755 | `not_on_roster` |
  | Skyler Bell | — | 0.4147 | crop cut the chin (`no_face_detected`) |
  | Tommy Doman Jr | — | 0.2774 | crop refused (head merged with jersey) |
  | Zane Durant | — | 0.1266 | crop refused (head merged with jersey) |
- **What the delta means (superseded by the `buf_12_v2` pass below).** The **−11.4% Blender→in-game conversion** did not hold on this preliminary pass (the `0.18–0.37` band listed in the earlier note was measured against **v1** donors; against the actual **v2** donors the clean `buf_12_v2` captures sit at `0.3715–0.7070`).
- **Verdict (superseded):** the preliminary `"Tier T does not ship"` line predated the `buf_12_v2` driver fixes, the `Mu Base` control, and offline T2 diagnosis; per D101, `buf_12_v2` is a real-player **conversion check**, not a Tier T pass rate.
- **The diagnosis, and the guide for the next agent:** [`reference/FACESCAN_IN_GAME_DIAGNOSIS.md`](reference/FACESCAN_IN_GAME_DIAGNOSIS.md) — stage by stage, what is proven vs unknown, the `Mu Base` control proof (`PLYR_ASSETNAME` resolves; painted texture does not render) and offline T2 + `.fbmod` BRT diagnosis (`references_rewritten: 0` at `MmcHarness.cs:3277`), the tests, and the traps.
- **Runbook corrections the live run needed (all in the git-ignored `capture_buf12_pc1.py`, fixed at sha256 `2a59df30445152b266acedce9084587940b3ba811f7eb7f5226f11ae4f30cc45`).** The driver as written could not complete a single player; each item is a catalog-read step, not a guessed key: (1) MANAGE ROSTER opens with **ADJUST LINEUP** selected — `highlight("ROSTER")` first (the catalog's own `ROSTER_LIST` exit); (2) the roster scan must match the **selected** row, not any visible surname (the list shows rows below the cursor — `T.Bass` was found while `R.Davis` was outlined), and `PLAYER_CARD` must prove the target player's first name and surname before opening the editor (M-2712 F2); (3) `confirm_on("ROSTER_LIST", "VIEW PLAYER CARD")` cannot work — that label is the footer legend — pass the **outlined row's own OCR name**; (4) the player card queues **several** first-open tips ("Key Player Details", "Status Bar", … four in a row) and only `dismiss()` may take them, and `leave_card` must run only when `card_opened` is true (`not_on_roster` never opened a card; M-2712 F1); (5) the card rail is **not fixed per player** (`SET`/`REMOVE AS CAPTAIN`, `REMOVE FROM TRADE BLOCK`, an extra `MOVE TO PRACTICE SQUAD` before EDIT PLAYER, a trailing `RESTRUCTURE CONTRACT`), so `rail_walk` refuses it — walk by the outlined card's **own words**; (6) EDIT PLAYER **loads** the editor (wait for `PLAYER_EDIT`), and APPEARANCE is **one `Z`** from PLAYER INFO (five C presses get swallowed and leave a `MENU_FRAGMENT`).

**2026-11-28 (`builder-h3` + `builder-h4` T2 + `builder-h6` fix): clean `buf_12_v2` pass + `Mu Base` faces-off control proves the duplicate resolves while the painted texture does not render (H1-class); offline T2 pins and fixes `references_rewritten: 0` (`MmcHarness.cs:3277`).**
After fixing F1/F2/F3 in `capture_buf12_pc1.py` (`2a59df30…cc45`), `Mu Faces` launched cleanly via `\Mu Madden Launch Mu Faces` (`1.78 min`, `2026-11-28_1253_launch_mu_faces`; `ModData\Mu Faces\Data\mods.json` `18/18` ending `Mu_Buf12v2_b3487916.fbmod v1.0-b3487916`; `crashlog.txt` untouched since 2026-11-24 21:03), and a fresh clone `CAREER-TUNE-FC06` captured 9/12 into `data/facescan/cohorts/buf_12_v2/in_game/` (`2026-11-28_1256_capture_buf12_v2`). Scored against `buf_12_v2/buf_12_v2.json` + `manifest_r2.json` (AI targets per **D101**, floor **0.32** per **D46**; note per D101 this real-player cohort is a **Blender-to-in-game conversion check**, not a Tier T pass rate; `buf_12_v2/qa.csv` re-scored under the `0.04` neck cap, with `fc06_cohort_read.json` and `t2_diag/{before,after}/` saved beside the cohort): **8 scored, mean 0.0518, 0/8 ≥ 0.32** (same-8 Blender mean `0.3429`, 12-player mean `0.3198`), 4 `OWED` (`1454` Latu `not_on_roster` on Practice Squad; `184` Bell `no face detected in the head crop`; `644` Doman Jr & `676` Durant `crop_refused` on dark-skin renders below `lit_threshold`).

| player | base (`buf_12_v2`) | in-game | Blender (`r2`) | delta | vs painted | vs v2 donor | note |
|---|---|---|---|---|---|---|---|
| Tyler Bass (`152`) | `anzalonealex_12613` | 0.0228 | 0.2614 | −0.2386 (−91.3%) | 0.2948 | 0.4645 | `FAILED` |
| Jordan Hancock (`974`) | `baileyjake_20480` | 0.1034 | 0.3005 | −0.1971 (−65.6%) | 0.2267 | 0.3715 | `FAILED` |
| Cole Bishop (`213`) | `baileyjake_20480` | 0.1055 | 0.4150 | −0.3095 (−74.6%) | 0.2740\* | 0.3939\* | `FAILED` |
| Joe Andreessen (`66`) | `bostondenzel_1833` | 0.0286 | 0.2971 | −0.2685 (−90.4%) | 0.4344 | 0.7059 | `FAILED` |
| Christian Benford (`190`) | `bostondenzel_1833` | 0.0996 | 0.3872 | −0.2876 (−74.3%) | 0.4333 | 0.7070 | `FAILED` |
| Landon Jackson (`1199`) | `allgeiertyler_22315` | 0.0757 | 0.3552 | −0.2795 (−78.7%) | 0.2891 | 0.6286 | `FAILED` |
| Travis Clayton (`461`) | `bynumcamryn_21447` | −0.0390 | 0.3303 | −0.3693 (−111.8%) | 0.2968 | 0.5954 | `FAILED` |
| Keleki Latu (`1454`) | `bynumcamryn_21447` | — | 0.2755 | — | — | — | `OWED` (`not_on_roster`, Practice Squad) |
| Austin Corbett (`518`) | `brownderrick_21286` | 0.0176 | 0.3962 | −0.3786 (−95.6%) | 0.4486 | 0.6980 | `FAILED` |
| Skyler Bell (`184`) | `tatecarnell_16186` | — | 0.4147 | — | — | — | `OWED` (`no face detected in the head crop`) |
| Tommy Doman Jr (`644`) | `addisonjordan_22693` | — | 0.2774 | — | — | — | `OWED` (`crop_refused`, dark-skin dim render) |
| Zane Durant (`676`) | `addisonjordan_22693` | — | 0.1266 | — | — | — | `OWED` (`crop_refused`, dark-skin dim render) |

> \* **Cole Bishop (`213`) crop provenance:** `in-game` (`0.1055`) and `delta` come from `buf_12_v2/qa.csv` on the `0.04`-cap crop `[1122,118,1414,554]`; `vs painted` (`0.2740`) and `vs v2 donor` (`0.3939`) come from `buf_12_v2/rescore_h3.json` on the pre-cap crop `[873,232,1422,1015]` (where `in-game` was `0.1150`) and have not been re-scored on the `0.04`-cap crop.

- **Decisive `Mu Base` faces-off control (`2026-11-28_1511_launch_mu_base` + `2026-11-28_1514_control_mubase`, `ModData\Mu Base\Data\mods.json` 17/17 with no `buf` mod):** captured `152`, `66`, and `518` on `CAREER-TUNE-FC06` with faces off. Comparing `Mu Faces` vs `Mu Base` head crops: Bass **`0.0710`**, Andreessen **`0.2724`**, Corbett **`−0.0223`**. Under `Mu Base`, Corbett renders his white generic head (`gen_1_H_N_015`), Andreessen renders `gen_2_M_S_011`, and Bass renders `gen_1_B_N_01`; under `Mu Faces`, all three switch to their v2 donor head meshes (`brownderrick_21286` at `0.6980`, `bostondenzel_1833` at `0.7059`, `anzalonealex_12613` at `0.4645`) — **proving the duplicate resolves (`PLYR_ASSETNAME` loads our `ObjectBlueprint`, disproving R6), while the painted texture does not render (H1-class).** Offline T2 + `.fbmod` BRT diagnosis (`builder-h4`, `FACESCAN_IN_GAME_DIAGNOSIS.md` §5/§7 T2, `data/facescan/cohorts/buf_12_v2/t2_diag/before/`) then proved `brt_updated: true` and `sbd_updated: true` (the duplicated `ShaderBlockDepot` binds `basstyler_21170_color`), but **`references_rewritten: 0`** (`MmcHarness.cs:3277`, where `StringReferences.Changed` compares the old `ClassGuid` to the newly generated `asset.RootInstanceGuid`), leaving `basstyler_21170` (`ObjectBlueprint`) `.Object.Mesh` pointing at `anzalonealex_12613_mesh`. SelectedPack restored to `Mu Test` with MMC closed (`manager_config.backup-20261128-153300-before-selectedpack-restore.json`).
- **`r3` rebuild, `ModData\Mu Faces` apply-NRE root cause, Tyler Bass crash (`0xC0000005`), and plugin alignment (`2026-11-28` evening):** Rebuilding with the `OldRootGuid` fix produced **`Mu_Buf12v2_b3487916_r3.fbmod`** (`67,302,323` B, sha256 `4410546c…6137`, v`1.1-b3487916`, 12/12 built, `pointers_rewritten` 8–38, 1,267 resources, 0 unencrypted) with saved L3 SBD proof in `data/mod_builds/buf_12_v2_b3487916_r3/sbd_proof/sbd_verify.json` + `shaderblockdepot_33619955386171382695.res.bin` (2,709 B: `basstyler_21170_color` FileGuid/RootGuid 1/1 LE hits, donor 0/0, `object_mesh_matches_basstyler_mesh: true`).
  - **Stale `ModData\Mu Faces` causes the 2026-11-18 Mod Manager apply-time NRE:** The first launch over the existing `ModData\Mu Faces` tree hit the exact 1,150-byte `FrostyModExecutor.Run` NRE (`data/mod_builds/buf_12_v2_b3487916_r3/crashlog_20261128_202743.txt`, a **Mod Manager apply-time** error, not the in-game crash) despite 0 header/chunk/bundle diffs vs `r2`. Deleting `ModData\Mu Faces` cleared it cleanly: `\Mu Madden Launch Mu Faces` succeeded in **4.92 min** (`applied_mods.json` 18/18 ending `Mu_Buf12v2_b3487916_r3.fbmod` v`1.1-b3487916`). **Rule:** delete `ModData\Mu Faces` before launching a revised face build.
  - **In-game crash, `r4` Bass smoke, subtree MVDB suspicion, and `M-2871` fixes:** Entering `EDIT PLAYER` → `APPEARANCE` on Tyler Bass (`152`) on `CAREER-TUNE-FC06` rendered **no head** (`data/pilot_runs/2026-11-28_2151_capture_buf12_v2_r3/steps/0050_PLAYER_EDIT_APPEARANCE.png`) and crashed Madden (`0xC0000005` read at offset `0x20`, `Madden27.exe+0x556ac99`; 3 minidumps in `data/mod_builds/buf_12_v2_b3487916_r3/crash_dumps/` — **suspected**, not proven, without symbols). `dnfile` IL inspection of `DuplicationPlugin.dll::DuplicatePlayerFaceMenuExtension` identified five divergences in `MmcHarness.cs::FaceDuplicate` (missing 9-type `unwantedTypes` + `rootcolor`/`tipcolor` skip — which had created **7–23 `*_brt` bundles per player, 8 on Bass**, 201 `BundleRefTableBlueprintBundle` and 165 `BundleRefTableBlueprint` duplicates across the cohort — fallback `DuplicateRes`, `DuplicationTool.DuplicateAsset`/`AddToBRT`, over-broad pointer/string rewrites, and unfiltered `UpdateSBDTextures`). Testing that alignment in the `r4` Bass smoke (`Mu_Buf12v2_b3487916_r4_bass.fbmod`) **still hit `0x14556ac99`** with an empty `0090_PLAYER_EDIT.png`, exposing a strong suspect — **suspected, not proven, until `r5` showed a head**: `IsChild` (`IndexOf('/', folder.Length + 1) < 0`) had skipped both subfolder `MeshVariationDb_Win32` EBX assets under `anzalonealex_12613` (`<head>_playerhead_brt/MeshVariationDb_Win32` and `<head>_haircap_playerhead_brt/MeshVariationDb_Win32`). `FaceDuplicate` now uses subtree collection (`IsUnder`) plus JR's `M-2871` cleanup (`B1` `UpdateSBDTextures` parity, `B2` field-scoped OB/MVDB pointer rewrites with zero substring string rewrites, `B3` `brt_head_added` gate; `FACESCAN_IN_GAME_DIAGNOSIS.md` §5.1–§5.2). **`r5` then PASSED (`M-2885`, 2026-11-29):** `Mu_Buf12v2_b3487916_r5_bass.fbmod` on `CAREER-TUNE-FC06` rendered Bass's painted `BassTyler_21170` face with **zero crash** and scored ArcFace `0.2789` (vs `r2`'s `0.0228`; above Bass's own Blender render `0.2614`), the evidence that the subtree miss was the cause, while the symbol-less `0x556ac99` address itself remains unexplained. The post-`r5` `M-2881` cleanup also made the MVDB rewrite `Entries[0]`-only and throw on an unmapped mesh (literally the plugin), and closed the `N1`–`N3` nits.
  - **Full 12-player `Mu_Buf12v2` `r5` cohort capture (`M-2899`, 2026-11-29) & Tier T bookmark:** `Mu_Buf12v2_b3487916_r5.fbmod` (`v1.3-b3487916`, `52,402,205` B, `12/12` built, `370/370` encrypted payloads, `0` bogus `*_brt` bundles; `data/mod_builds/buf_12_v2_b3487916_r5/build_summary.json`) launched via `\Mu Madden Launch Mu Faces` in `5.57 min` (`data/pilot_runs/2026-11-29_r5_buf12_launch/result.json`, `applied_mods.json` `18/18`, `crashlog.txt` untouched) and captured on `CAREER-TUNE-FC06` with **0 crashes** (`data/pilot_runs/2026-11-29_r5_buf12_capture/capture_report.json`, `data/facescan/cohorts/buf_12_v2/qa_r5.csv`): `9` captured (`2` `OK` ≥ 0.32: Christian Benford `0.3407`, Skyler Bell `0.3809`; `7` `FAILED`), `1` `not_on_roster` (`1454` Keleki Latu, PS), `2` `crop_refused` (`644` Tommy Doman Jr, `676` Zane Durant — both rendered without crash on dark `addisonjordan_22693`). `r5` in-game mean (`n=9`): **`0.2641`** vs `r2` in-game (`n=8`) `0.0518` (paired `n=8` mean Δ **`+0.1977`**; vs Blender `r2` `0.3508` on those 9, Δ `-0.0868`). Audited `87ea97e9` PASS (`audit-c1` M-2898); installed `C:\Madden27Modding\MuHarness\MmcHarness.exe` rebuilt (`161,792` B, `2026-11-29 09:49`). **Tier T tabled by JR (2026-11-29)** at this working end-to-end milestone to resume the close-out checklist (Checkpoint 1).

| ID | Player | Base | r5 Status | r5 Cosine | Blender r2 | r2 In-Game | Δ vs r2 IG | Δ vs Blender |
|---:|---|---|---|---:|---:|---:|---:|---:|
| 152 | Tyler Bass | `anzalonealex_12613` | FAILED | 0.2663 | 0.2614 | 0.0228 | +0.2435 | +0.0049 |
| 974 | Jordan Hancock | `baileyjake_20480` | FAILED | 0.1970 | 0.3005 | 0.1034 | +0.0936 | -0.1035 |
| 213 | Cole Bishop | `baileyjake_20480` | FAILED | 0.2173 | 0.4150 | 0.1055 | +0.1118 | -0.1977 |
| 66 | Joe Andreessen | `bostondenzel_1833` | FAILED | 0.1745 | 0.2971 | 0.0286 | +0.1459 | -0.1226 |
| 190 | Christian Benford | `bostondenzel_1833` | OK | 0.3407 | 0.3872 | 0.0996 | +0.2411 | -0.0465 |
| 1199 | Landon Jackson | `allgeiertyler_22315` | FAILED | 0.3019 | 0.3552 | 0.0757 | +0.2262 | -0.0533 |
| 461 | Travis Clayton | `bynumcamryn_21447` | FAILED | 0.2775 | 0.3303 | -0.0390 | +0.3165 | -0.0528 |
| 1454 | Keleki Latu | `bynumcamryn_21447` | OWED (`not_on_roster`) | — | 0.2755 | — | — | — |
| 518 | Austin Corbett | `brownderrick_21286` | FAILED | 0.2204 | 0.3962 | 0.0176 | +0.2028 | -0.1758 |
| 184 | Skyler Bell | `tatecarnell_16186` | OK | 0.3809 | 0.4147 | — | — | -0.0338 |
| 644 | Tommy Doman Jr | `addisonjordan_22693` | OWED (`crop_refused`) | — | 0.2774 | — | — | — |
| 676 | Zane Durant | `addisonjordan_22693` | OWED (`crop_refused`) | — | 0.1266 | — | — | — |

### Production static presentation mode (`Mu_Presentation.fbmod`)

The per-game pack rules above remain the **`packs`** mode and the committed default. `data/presentation/production.json` selects how production presentation is produced:

- **`mode: "packs"` (default, today's behavior):** `pipeline/mod_packs.py` switches the legacy third-party broadcast groups (`PRESENTATION`, `MUSIC`, `SCOREBUG`, `LOGOS`) per game as described above; pack names are `Mu <window> <tier> <ball>`.
- **`mode: "static"` (only after JR's PC acceptance):** one owned `Mu_Presentation.fbmod` sits **enabled in `Mu Base`** and Madden's native context selects the broadcast package. `pipeline/mod_packs.py` forces the legacy presentation/music/scorebug/logo groups off in every generated pack while `Mu_Presentation.fbmod` (unmatched by those patterns) keeps its enabled `Mu Base` state; crowd density and ball/BCA **stay pack-switched** exactly as in packs mode. Static mode generates fresh pack names **`Mu Static <window> <tier> <ball>`** (so MMC cannot reuse a stale applied `ModData` tree under an old name). The expected-network rule (`broadcast_window`: Thu ≥ 18:00 → TNF, Mon → MNF, Sat/Sun ≥ 18:00 → SNF, otherwise CBS for an AFC away team / FOX for NFC) is recorded in launch results and next-week logs as an audit/diagnostic value only — Madden selects natively; no arbitrary CBS/FOX override channel is claimed. Holiday themes stay native.

Commands and gate (offline verified; see [`reference/DYNAMIC_PRESENTATION_PRODUCTION.md`](reference/DYNAMIC_PRESENTATION_PRODUCTION.md) for the full runbook, owned-build steps, acceptance matrix and P0–P5 PC track):

```bash
python3 -m pipeline.presentation show [--config PATH]
python3 -m pipeline.presentation check [--config PATH] [--mods-dir <manager_dir>/Mods]

python3 -m tools.presentation_builder.release check --mod <built.fbmod> [--config PATH] [--json]
python3 -m tools.presentation_builder.release install --mod <built.fbmod> --config PATH [--apply] [--json] [--receipt PATH]
```

- The config requires `mode: "static"` with the built mod's `sha256` (64 hex), `acceptance_report` (an existing repo-relative file), `accepted_by: "JR"`, `accepted_on`, `game_build` and `version`; `pipeline.presentation check` reports config/base-pack validation errors and exit codes `0` pass / `1` failed check / `2` config error.
- `release install` is a **dry run by default**: it prints the planned `Mu Base` changes (configured `mod.file` enabled, legacy presentation/music/scorebug/logo entries off, other entries/order preserved), backup path patterns, receipt path and rollback instructions. With `--apply` (only after JR's explicit acceptance, with `MMCModManager.exe` closed, after config/SHA/preflight-`MATCH`/MMC/base-pack gates pass) it backs up `manager_config.json` (and any replaced mod), copies the mod to `Mods/Madden27/Mu_Presentation.fbmod`, updates and selects `Mu Base`, writes the static config, and records `data/mod_builds/mu_presentation/release_receipt.json`. `Mu Test` is the first install target; the generic `tools/mod_builder/install.py` still refuses unversioned `Mu Base` writes (the tuning frozen-ledger rule is unchanged).
- **Rollback:** restore the backed-up `manager_config.json`, restore/remove the mod file (remove `Mu_Presentation.fbmod` if it was added), and set `production.json` back to `"mode": "packs"`. The packs fallback is always available.
- **Not yet accepted:** the live PC acceptance matrix has not run; no live acceptance is claimed. Team Logos and Broadcast Music/Audio remain a separate Build-2 follow-up (per [`done/DYNAMIC_PRESENTATION_PRODUCTION_PLAN.md`](done/DYNAMIC_PRESENTATION_PRODUCTION_PLAN.md)).
