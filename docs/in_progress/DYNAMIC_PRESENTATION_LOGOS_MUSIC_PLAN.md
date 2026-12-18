# Dynamic Presentation Build 2 — CBS/FOX Team Logos and Broadcast Music

**Offline feasibility, conflict map and implementation plan (HANDOFF M-6137).**
Label: `dyn-pres-logos-music` · model `deepseek-v4.1-flash` · **offline only**: no PC, Madden launch, DB, paid API or live call. This document is the only file this session wrote. It does not change any pack, build, manifest, code or shared document.

## 0. Bottom line

1. **Both add-ons are missing from the current owned stack.** Build 1 / P1 (`Mu_Presentation.fbmod`, built and installed in `Mu Test` on `3495249`, P2 still owed) explicitly defers Team Logos and Broadcast Music/Audio per D2/Q1; `tools/presentation_builder/manifest.py` exports `DEFERRED_D2_PREFIXES` naming `content/ui/imageassetlibraries/global/teamlogos/` and `sound/`, the default manifest has no logo or music specs, and the validator has no logo/music asset classes or kinds (any unapproved original-path write is refused by the owned-prefix rule). JR's requirement (original transcript msgs 996–998) puts both in the complete dynamic-presentation scope, so P8-13 remains incomplete until Build 2 lands.
2. **Neither add-on can be layered as-is, and neither works by simply copying the source packs into our mod.** Every payload in all six source packs is encrypted `FMENC001` and the packs are stamped for game build `3468304` / header hash `f7fd7b7b82ebb659d33809e907f61fd38a3df855`; the current game target is `3495249`. We also hold **no recovered applied-ModData capture** of either logo pack or either music pack yet (the retained `AfternoonMediaTrace/capture_{cbs,fox}` only captured 23/25 movie CAS records out of 153/152 unique source SHA-1s). The established D1 route — apply a source pack normally on Windows, read the game's own applied `ModData`, never decrypt the `.fbmod` — is therefore a required **Phase 0** before any Build 2 payload can be staged.
3. **Team logos are an afternoon `TeamLogosMH` + 3D-library conflict only, and the native theme is the routing hook.** CBS has 223 Texture RES + 223 chunks; FOX has 225 + 225. Their RES descriptors are metadata-identical and share the same vanilla `ImageLibraryTexture` names; **127 chunk payloads differ** (all of `teamlogosmh` 32, `teamlogos3d` 32, `teamlogos3dleft` 32, `teamlogos3dright` 31 shared teams) while the 96 `teamlogossn`/`teamlogosmn`/`teamlogostn` payloads are identical. Both packs replace the same original library RES paths, so layering or writing one set in place makes one network win every differing afternoon/3D slot. The native game already has per-theme logo libraries (`MH` normal/afternoon, `MN`, `SN`, `TN`) and broadcast widgets point at `ImageLibraryTexture` assets; CBS vs FOX afternoon share `MH`, so the existing validated away-conference context (AFC away = CBS, NFC away = FOX) must be injected into logo consumers (owned clones + rebinding, or a library redirect). A merged single-winner choice cannot satisfy JR's CBS/FOX requirement.
4. **Broadcast music is a five-way conflict plus an SNF-opening conflict, and its only viable route is per-game asset selection through owned clones + flow selection.** CBS music has 105 SoundWave samples + 8 MusicAsset EBX + `bumper_nfl_sn_high`; FOX has 146 samples (49 new `quarterbreakplaylist` samples) + 18 MusicAsset EBX + the same `bumper_nfl_sn_high` and chunk. 97 shared sample identities have **different** payloads across CBS/FOX. The music packs also overlap 36 audio identities with both CBS/FOX Presentation packs (all four pairs differ), overlap 72 audio keys (`36 res + 36 ebx`) with the three night mods' 102 conflicting sound keys, and the Presentation packs touch 90 of those night keys. Both music packs ship the same `bumper_nfl_sn_high` movie (EBX `4e1259f4…`, 516 B; chunk `be2012ca-…`, **148.8 MB**), which conflicts with the night SNF pack's different `bumper_nfl_sn_high` EBX (`b074cb81…`, 608 B). **Recommendation: exclude the music-pack SNF opening movie by default** and keep Build 1/night SNF opening unless JR chooses otherwise; use the Broadcast Music packs as audio owner and preserve night (MNF/SNF/TNF) and generic/holiday scene ownership per a decisions table (see §3.5).
5. **Native music selection is theme-gated in `PresentationFlow` graphs.** The retained vanilla/MNF timeout flows prove the mechanism: vanilla `2min_music_p` (638 B IBX1) uses `MuseChannelBroadcastMusic`, `PresSelectMusic` and `StadiumSpecificType`; the MNF flow (1,231 B) adds `Presentation.ChooserNode`, `Presentation.TimerNode`, `PresentationTheme`, `IS_JOHN_MADDEN_GAME`, `BroadcastMusicType`, `PresBroadcastMusic` and `StopBroadcastMusic`. That proves a native route exists for **primetime theme** music, not yet for CBS vs FOX afternoon. The exact vanilla call sites for pregame, quarterbreak, halftime and end-of-game music, the parameter shape of `PresBroadcastMusic` (asset name vs type/category), and whether the engine caches sound assets per process are **not yet traced offline**; Phase 0 must decode the vanilla flows and MusicAsset/SoundWave structure from a PC capture/export before committing to the flow-edit design.
6. **Same-process switching is unverified for audio** (it has never been tested in this project; earlier audio was treated as out of scope). The safest design is **distinct owned asset names per network** (avoiding same-name payload swaps that could hit process caches) plus a selector in the caller flow using the proven away-conference context; the PC proof plan in §5 sequences CBS→FOX→CBS and CBS→night→CBS in one process and checks the leaked-stale-track failure mode explicitly.

---

## 1. Source packs, method and what is proven offline

### 1.1 Inputs

Offline header inspection (no payload decryption): `python3 -m tools.fbmod_inspect <file> --json` over `PC_MODS/*.fbmod`; comparison rows from `verify_output/dynamic_presentation/2026-11-01/r5/resource_audit/afternoon_addon_comparison.json`; vanilla asset names from `data/mod_builds/_index/madden27_assets.sqlite`; night-mod shared-slot evidence from `tools/mmc_harness/research/primetime_merged_dependency_check.json`; prior facts from `docs/in_progress/DYNAMIC_PRESENTATION_RESOURCE_AUDIT.md`, `DYNAMIC_PRESENTATION_RESEARCH.md`, `DYNAMIC_PRESENTATION_HANDOFF.md`, `docs/reference/DYNAMIC_PRESENTATION_PRODUCTION.md`, `docs/in_progress/OWNED_PRESENTATION_MOD_PLAN.md`.

| Source pack (`PC_MODS/`) | Header title / version | Resources (non-embedded) | Unique stored payload bytes | File bytes | Build stamp |
|---|---|---|---:|---:|---|
| `Cbs NFL Team Logos 1.4.fbmod` | CBS NFL Team Logos v1.4 | 446 = 223 res + 223 chunk | 38,250,464 (145 unique chunk blobs) | 38,320,135 | 3468304 / f7fd…f855 |
| `Fox NFL Team Logos 1.4.fbmod` | FOX NFL Team Logos v1.4 | 450 = 225 res + 225 chunk | 37,231,816 (148 unique chunk blobs) | 37,305,090 | 3468304 / f7fd…f855 |
| `RealBroadcastMusicCBSPrimetime1.4.fbmod` | Real Broadcast Music (CBS/Primetime) v1.4 | 430 = 105 res + 114 ebx + 211 chunk | 209,306,120 (255 unique blobs) | 209,370,267 | 3468304 / f7fd…f855 |
| `RealBroadcastMusicFOXPrimetime1.4.fbmod` | Real Broadcast Music (FOX/Primetime) v1.4 | 698 = 146 res + 165 ebx + 387 chunk | 407,871,680 (398 unique blobs) | 408,004,867 | 3468304 / f7fd…f855 |
| `m27_CBS_presentation_mod_2.3.1.fbmod` (context) | M27_CBS_Presentation_Mod (Default Halftime animations) v2.3.1 | 202 = 65 res + 61 ebx + 76 chunk | 39,816,328 (153 unique blobs) | 39,864,123 | 3468304 / f7fd…f855 |
| `m27_FOX_Presentation_mod_2.3.fbmod` (context) | M27_FOX_Presentation_Mod v2.3 | 199 = 63 res + 61 ebx + 75 chunk | 66,091,152 (152 unique blobs) | 66,159,487 | 3468304 / f7fd…f855 |

All non-embedded payloads in these packs are `FMENC001` (counts equal resource counts above). Embedded mod icons/screenshots (5 per pack) are not part of the game content.

Night-mod context (same header pass): SNF 196 resources / 129,862,075 file bytes / EBX `bumper_nfl_sn_high` `b074cb8116a7…` (608 B); MNF 219 / 52,455,028; TNF 182 / 141,508,264. The source payload hash comparisons in §3 use `afternoon_addon_comparison.json` (source rows and pairwise overlaps) and the installed headers, not decrypted bytes.

### 1.2 Proven vs. open at this checkpoint

| Claim | Status |
|---|---|
| Sizes, resource counts, library/file map, shared vs differing identities, payload-hash conflicts | **Proven offline** from headers + comparison artifact |
| All six add-on packs are stamped 3468304 and fully `FMENC001`; no retained recovered payloads for logos/music | **Proven offline** |
| Vanilla has 18 team-logo image libraries under `content/ui/ImageAssetLibraries/global/TeamLogos/*`, 1,732 `ImageLibraryTexture` EBX + 1,732 `Texture` RES + 18 `ImageLibraryRefTable`/BRT pairs + per-asset BRT bundles | **Proven offline** (index counts) |
| Vanilla MH banner widgets hold direct external pointers to `ImageLibraryTexture` names (`GenericNFLNameplateWidget_MH` → `mhtl_NFL`; `MvpBannerWidget_MH` → `mhtl_RAM`) | **Proven offline** (`r5/resource_audit/vanilla_readback/0010.json`, `0011.json`) |
| Exact runtime path from team ID to the per-team logo (static widget clone vs. dynamic name lookup / Rime data source), and every broadcast consumer of `TeamLogosMH`/3D libraries | **Open**: needs a full EBX reference scan + live readback (Phase 0/1) |
| Vanilla stages broadcast music through `PresentationFlow` nodes (`MuseChannelBroadcastMusic`, `PresSelectMusic`, and (night variant) `PresBroadcastMusic`/`StopBroadcastMusic` + `PresentationTheme`/`BroadcastMusicType`) | **Proven symbolically** from retained vanilla/MNF timeout flows; semantics of `PresBroadcastMusic` args and exact vanilla callers for pregame/quarterbreak/halftime/end-of-game **Open** |
| `PresBroadcastMusic`/`BroadcastMusicType` can express CBS vs. FOX afternoon directly, or whether flow edits are needed | **Open** (Phase 0) |
| Same-process audio switching (distinct asset names or same-name swaps) | **Unverified**, no project test exists; Phase PC proof in §5 |
| SNF opening movie in music packs equals or differs visually from current Build 1/night SNF opening | **Different EBX/chunk hashes** (music packs identical to each other and different from SNF header); actual visual comparison not run — treat as JR decision / PC A-B |

---

## 2. Team logos (`CBS/FOX NFL Team Logos v1.4`)

### 2.1 Complete asset map

Both packs contain only **`Texture` RES + anonymous DDS chunk pairs** at the original global image-library Texture RES paths; they do **not** include the `ImageLibraryTexture` EBX or `ImageLibraryRefTable`/BRT assets. Each RES is 184 B (`size` 184 in header; identical `res_meta` `0c000000010000000000000000000000` across both packs; chunks declare `logical_size = 1,048,576` B for all 223 CBS / 224 FOX entries and 16,384 B for FOX's one `tldlr_fal` low-res entry, with stored sizes 6,680–508,168 B). Vanilla already has the matching `ImageLibraryTexture` EBX + Texture RES at every one of these names (223 CBS / 225 FOX matches in `madden27_assets.sqlite`).

Path shape: `content/ui/imageassetlibraries/global/teamlogos/<library>/assets/<prefix>_<team>` (RES/pixels) paired with vanilla `content/ui/ImageAssetLibraries/global/TeamLogos/<Library>/assets/<PREFIX>_<TEAM>` (`ImageLibraryTexture` EBX; `<prefix>`: `mhtl`, `mntl`, `sntl`, `tntl`, `tld`, `tldl`, `tldr`, `tldlr`).

| Library | Meaning (from asset/user-file names) | CBS RES/chunks | FOX RES/chunks | e.g. stored chunk bytes per pack (CBS / FOX) | Payload verdict |
|---|---|---:|---:|---:|---|
| `teamlogosmh` | Madden Hero / normal afternoon | 32 / 32 | 32 / 32 | 8,452,288 / 7,260,256 | **CONFLICT**: 32/32 chunks differ |
| `teamlogos3d` | 3D team logos | 32 / 32 | 32 / 32 | 10,000,672 / 9,275,072 | **CONFLICT**: 32/32 differ |
| `teamlogos3dleft` | 3D left | 32 / 32 | 32 / 32 | 10,009,392 / 9,275,072 | **CONFLICT**: 32/32 differ |
| `teamlogos3dright` | 3D right | 31 / 31 | 32 / 32 | 9,780,600 / 9,275,072 | **CONFLICT**: all 31 shared differ; FOX adds `tldr_rav` |
| `teamlogos3dlowres` | 3D low-res | — | 1 / 1 (`tldlr_fal`) | — / 6,680 | **FOX-only** extra |
| `teamlogossn` | Sunday night | 32 / 32 | 32 / 32 | 9,829,872 / 9,829,872 | **IDENTICAL** (32/32) |
| `teamlogosmn` | Monday night | 32 / 32 | 32 / 32 | 5,612,688 / 5,612,688 | **IDENTICAL** (32/32) |
| `teamlogostn` | Thursday night | 32 / 32 | 32 / 32 | 8,360,656 / 8,360,656 | **IDENTICAL** (32/32) |
| **Total** | | **223 RES + 223 chunk** | **225 RES + 225 chunk** | | **Shared identities 223, differing chunk payloads 127, RES descriptors all metadata-identical** |

Notes on storage accounting: source packs contain multiple chunk records that share one stored payload blob (e.g. the same team's 2D/3D pixel data referenced by more than one chunk resource), so unique stored bodies are 145/148 blobs = 38.25 MB CBS / 37.23 MB FOX while the un-deduplicated sum of chunk data sizes would be 62.05 MB / 58.90 MB. The differing MH+3D/left/right subset contains 127 (CBS) / 129 (FOX incl. `tldlr_fal`) resources whose unique in-pack blobs total 14,388,376 B / 13,369,200 B; the identical SN/MN/TN 96 resources account for 23,803,216 B (same in both packs). **Build-2 budget:** carrying CBS+FOX variants for the 127 conflicting identities plus one shared owned copy of the 96 identical night identities, with cloned RES + new chunk GUIDs, plus 184 B per RES descriptor and tiny `ImageLibraryTexture` EBX graphs, should land roughly in the **~50–75 MB** texture range (measured exactly by stage/dry-run); carrying both packs wholesale would be ~75 MB with duplicate identical night sets. Do not quote these as final sizes until the Phase 0 recovery confirms payload format/dedup.

### 2.2 How Madden selects team logos — offline trace and gaps

What the retained data proves:

- Vanilla has **18 image libraries** under `content/ui/ImageAssetLibraries/global/TeamLogos/`: `TeamLogos` (2D, 152 textures), `TeamLogos3D` (130), `TeamLogos3DLeft` (127), `TeamLogos3DRight` (127), `TeamLogos3DLowRes` (127), `TeamLogosMH` (87), `TeamLogosMN` (86), `TeamLogosSN` (87), `TeamLogosTN` (86), `TeamLogosBroadcast` (145), `TeamLogosFlags` (37), `TeamLogosGlass` (84), `TeamLogosSNMip` (84), `BwTeamLogos` (85), `WhiteTeamLogos` (85), `OutlineTeamLogos` (84), `OutlineTeamLogosMip` (84), `OutlineTeamText` (35). Each library has one `ImageLibraryRefTable` EBX + `BundleRefTable` RES (`assetlibrary_<lib>_brt`), `ImageLibraryRefTableBlueprint` + `...BlueprintBundle` EBX per asset, `ImageLibraryTexture` EBX + `Texture` RES per asset, and a per-asset bundle named `win32/content/ui/imageassetlibraries/global/teamlogos/<lib>/assets/<id>_assetlibrary_<lib>_brt`.
- Broadcast widgets hold direct external references to a library texture by name, e.g. in vanilla dumps: `Presentation/Banners/Screens/MaddenHero/GenericNFLNameplateWidget_MH` → `content/ui/ImageAssetLibraries/global/TeamLogos/TeamLogosMH/assets/mhtl_NFL` (file GUID `bcbf48d4-…`), and `MvpBannerWidget_MH` → `…/mhtl_RAM`. These are candidate placeholders / bind targets in afternoon (`MH`) widgets. Other helpful vanilla asset names: `ContentShared/common/logic/Schematics/prefabs/general/dynamicMaterials/teamLogoSwap` (`LogicPrefabBlueprint`, the dynamic-material swap prefab for 3D logos), `common/ui/madden/swappables/teamlogos*.ast` legacy swappables, `Presentation/Banners/Screens/MaddenHero/Partition_TeamLogos` (`PartitionTrackRootData`), and `ContentShared/common/shaders/SharedParameters/Texture/texture_team_logo_{array,texture}`.
- **Native theme boundary:** the source packs' night libraries (`SN/MN/TN`) are identical between CBS and FOX, while the afternoon (`MH`) and 3D libraries differ. Madden already selects separate presentation themes for ordinary afternoon (MH), Monday (MN), Sunday night (SN) and Thursday (TN) (`PresentationTheme` 12=TNF, 13=SNF, 14=MNF proven in the night chooser traces; HUD/banner/watermark/opening routing in `DYNAMIC_PRESENTATION_HANDOFF.md`). There is **no native CBS vs FOX afternoon theme/library**: both use `TeamLogosMH` and share `PresentationTheme` normal/holiday values. Therefore the existing away-conference selector (AFC away = CBS, NFC away = FOX, established by HUD v0.5.1 and used for the scorebug/banners/watermark/matchup/replay/halftime) is the correct routing source, but it does not currently drive logo lookups.
- **Layering both source packs would silently pick one winner** for the 127 conflicting MH/3D names (identical to the earlier night shared-logo finding: all 5 header-identical logo RES owned conflicting chunks). Writing one pack's RES+chunks in place at the original paths can only represent one network's afternoon/3D art for the whole process.

What is **not** yet proven offline (do not skip):

1. The dynamic team-logo path from team ID to `mhtl_<TEAM>` / `tld_<TEAM>`. The two vanilla banner dumps we have show direct external refs (static placeholder names), while other widgets (scoreboard, matchup card, ID players/teams, touchdown, halftime) may either use cloned-per-network widgets with static refs or a Rime `TextureSource`/image-library lookup by name. We have not yet run a full cached-EBX scan for references to `TeamLogosMH` and the 3D library names (the prior consumer scan targeted the shared white EA logo only). The next trace must enumerate every vanilla consumer in broadcast/UI/banner/HUD assets, classify each as (a) direct `PointerRef` to a library `ImageLibraryTexture`, (b) name string/boxed meta-reference, or (c) dynamic lookup via data source.
2. The exact `ImageLibraryTexture` EBX → Texture RES binding field(s) and whether `texture-clone` / `ebx-clone` + `import-res` + `import-cas` can produce valid owned clones for an image-library asset. `texture-clone` currently targets `TextureAsset` (0x6BDE20BA) sources; image-library `ImageLibraryTexture` is a different EBX class and per-asset BRT bundle membership (`_assetlibrary_<lib>_brt`) is not in `ALLOWED_BRT_SUFFIXES` today. The pending Probe A (`shared-logo-clone` via `_assetlibrary_icons_brt`) is the closest prior art; the image-library clone must either follow its result or add a dedicated verb/validation.
3. Whether the 3D libraries are actually visible in the target broadcast scenes (team intro / broadcast 3D logo reveal / menus / uniform swapper). `teamLogoSwap` suggests they drive dynamic-material 3D logos; no broadcast scene has been tied to them yet. Treat 3D logo coverage as a separate unit after the 2D MH broadcast path is proven, unless JR wants menu/uniform scenes included too.

### 2.3 Options for the shared-slot conflict

| Option | What it does | Verdict |
|---|---|---|
| **L0 — layer source packs / write both in place** | Keep original global RES names; last writer wins each of 127 chunks | **Rejected**: one network's afternoon/3D art wins for all games; fails both-network completeness; also old build-stamp + encrypted payloads |
| **L1 — merged single winner per team** | Pick one network's image per differing slot, or blend | **Rejected for the requirement**: cannot present CBS and FOX logos per game; acceptable only as a temporary diagnostic fallback |
| **L2 (recommended) — owned per-network clones + consumer rebinding** | For the 127 conflicting libraries (start with 2D `MH`), clone the vanilla `ImageLibraryTexture` EBX + Texture RES + chunk into `mu/presentation/logos/<cbs\|fox>/teamlogosmh/assets/<name>` (and 3D only if proven in scope). Clone/rebind the affected broadcast consumer widgets (or their texture-pointer graph) into CBS/FOX variants whose external pointers target the owned copies; select the variant with the existing away-conference flag/branch (same pattern as v0.29 banner widgets and v0.31 watermark / v0.41–43 halftime selector). Keep any consumer not proven to need network art on the vanilla library or on the owned shared night copy. | **Primary path**, matches D35 owned-prefix rule, keeps both networks in one process, and reuses the validated selector. Adds consumer-clone specs (count known after the Phase 0 consumer scan; likely the MH scorebug/banner/ID/matchup/touchdown/halftime widgets rather than all 87 library textures). |
| **L3 — redirect the library itself** | Clone `ImageLibraryRefTable`/BRT and use switchable library selection or a runtime lookup hook to resolve `<net>/mhtl_<TEAM>` | Fallback if the consumer set is too large or dynamic lookup cannot be intercepted by widget clones; requires proving the lookup path and BRT/redirect mechanics (Probe A-class work), and likely touches global library tables. Not first choice. |
| **L4 — shared night set (identical 96 chunks)** | One owned shared copy of `teamlogossn`/`teamlogosmn`/`teamlogostn` at owned paths, or leave vanilla | Decision for JR: both packs are identical here, so no CBS/FOX conflict; but overwriting vanilla night logos is a visual change visible in night games and may interact with the night mods' own logo work (none of those packs touch team logos). Recommend including only if JR wants the Team Logos packs' night art; otherwise leave vanilla and record the gap. |

Storage/spec notes for L2: cloning Texture RES requires importing the 184-byte-per-RES-spec descriptor and its chunk (staged from recovered applied payloads) and creating an `ImageLibraryTexture` EBX pointing to the owned RES. Expect up to 127 CBS + 129 FOX logo triples (~256) if all 3D+MH variants are carried, or 32 CBS + 32 FOX = 64 triples for the 2D MH afternoon set (first milestone; ~2–4 MB unique payload each in-pack, exact staged bytes from stage receipt). Every clone is a new asset under `mu/presentation/` (never an original-identity overwrite); the D35 17-path allow-list is untouched.

---

## 3. Broadcast music (`Real Broadcast Music CBS/FOX Primetime v1.4`) and Presentation audio

### 3.1 Complete asset map

Both packs replace existing vanilla audio paths and add FOX-only samples. All source paths are in `sound/coreaudio/...` except `content/fmv/ig/high/bumper_nfl_sn_high` and `sound/coreaudio/musicassets/broadcast/...`.

| Group | CBS resources | FOX resources | Path/name shape | Vanilla status |
|---|---:|---:|---|---|
| SoundWave `res` (type `SoundWave`, 488–504 B compressed descriptor payloads) | 105 | 146 (97 existing + 49 new) | `sound/coreaudio/samples/music/broadcast/{primetime,hero,holidays,2006_rendition,endofgame}/<sample>` | 105/105 CBS exist in vanilla; 97/146 FOX exist; FOX adds 49 `hero/quarterbreakplaylist/mx_broadcast_quarterbreak_<song>` |
| Sample EBX (`NewWaveAsset`) paired 1:1 with each `res` | 105 | 146 (97 existing + 49 new) | same names as res (no extension) | same |
| Audio chunks (anonymous) | 210 (2 per sample) | 386 (99 samples ×2 + 47 samples ×4) | `sound/...` owner = sample | all new chunk records |
| `MusicAsset` EBX (`_ma`) | 8 | 18 (8 shared + 10 FOX-only) | `sound/coreaudio/musicassets/broadcast/<name>_ma` | all 18 exist in vanilla |
| SNF opening movie EBX | 1 | 1 | `content/fmv/ig/high/bumper_nfl_sn_high` (516 B, sha1 `4e1259f4eee8…`) | exists in vanilla; differs from night SNF EBX (`b074cb8116a7…`) |
| Movie chunk (anonymous) | 1 | 1 | owner `content/fmv/ig/high/bumper_nfl_sn_high`, chunk `be2012ca-3e43-e984-ef4d-a5d8147ccf3c` (sha1 `3988f8d886b0…`), **148,799,000 B stored / 148,780,765 B logical** | new chunk record; same content in both packs |

Stored bytes after intra-pack payload dedup (header offsets):

| Pack | Total unique blob bytes | Movie chunk bytes | Audio chunk unique bytes | Total resources | File bytes |
|---|---:|---:|---:|---:|---:|
| CBS Music | 209,306,120 | 148,799,000 | 60,394,280 | 430 | 209,370,267 |
| FOX Music | 407,871,680 | 148,799,000 | 258,869,520 | 698 | 408,004,867 |

**Sample group breakdown (RES counts):**

| Folder / role | CBS | FOX | Examples / notes |
|---|---:|---:|---|
| `broadcast/primetime` | 24 | 24 | 8 samples for each of MNF/SNF/TNF: `pregame_primetime_{intro,body,outro}_<net>`, `quarterbreak1st_primetime_{intro,body}_<net>`, `quarterbreak3rd_primetime_{intro,body}_<net>`, `halftime_primetime_<net>` (exact 24: intro/body/outro + 4 quarterbreak + 1 halftime per net) |
| `broadcast/hero/maintheme` | 8 | 8 | `halftime_maintheme_{intro,loop}_nwa`, `pregame_maintheme_{intro,body}_hero_nwa`, `quarterbreak{1st,3rd}_maintheme_{intro,loop}` |
| `broadcast/hero/quarterbreakplaylist` | 0 | 49 | FOX-only new samples `mx_broadcast_quarterbreak_<song>` (e.g. `backinblack`, `icantgetnosatisfaction`, `entersandman`, …) |
| `broadcast/holidays` | 64 | 58 | halloween/christmas/thanksgiving × (hero/snf/mnf/tnf/generic) × (pregame/quarterbreak/halftime/…) × intro/loop/body; CBS adds 6 samples over FOX |
| `broadcast/2006_rendition` | 5 | 3 | CBS-only 2 (`pregame…?`/quarterbreak3rd; exact names listed in comparison rows) |
| `broadcast/endofgame` | 4 | 4 | `m27_bcst_eog_{hitboyxthealchemist_businessmerger,nasxdjpremier_gitready,nipseyhussle_lasttimethaticheccd,sampathegreatxmwanje_cantholdus}_instrumental_nwa` |
| **Total samples** | **105** | **146** | CBS adds 8 sample identities not in FOX; FOX adds 49 sample identities not in CBS; 97 common differ in payload |

**`MusicAsset` (`_ma`) list:** 8 names exist in both packs with **identical** payloads (`playermontage_{snf,tnf,mnf,generic}_ma`, `endofgame_{generic,snf,mnf,tnf}_ma`); FOX adds 10 quarter-break `_ma` assets (`quarterbreak1st_{generic,2006rendition,hero_christmas,hero_halloween,hero_thanksgiving}_ma`, `quarterbreak3rd_{generic,2006rendition,hero_christmas,hero_halloween,hero_thanksgiving}_ma` — exact set in header). The 49 FOX playlist samples are new SoundWave/NewWaveAsset entries under `quarterbreakplaylist`; the recovered FOX MusicAsset payloads should be dumped to confirm which `_ma` playlists reference them (the encrypted header alone cannot show references).

### 3.2 Conflict matrix (offline, payload SHA-1 header evidence)

Pairwise source-pack conflicts (`shared` keys = same `(type,name)`, `diff` = different source SHA-1; chunk GUID rows included):

| Pair | Shared keys | Same | Different | What differs |
|---|---:|---:|---:|---|
| CBS Music × FOX Music | 239 | 37 | **202** | 97 SoundWave res + 97 sample EBX (the shared sample identities) + 8 chunks; same: 8 MusicAsset EBX + bumper EBX + 28 chunks (incl. movie chunk) |
| CBS Presentation × FOX Presentation | 194 | 15 | **179** | diff = 44 audio res + 44 audio EBX + 14 `content` EBX + 8 `content` res + 2 `muse` flow res + 67 chunks; same = 5 `content` res + 2 audio res + 2 audio EBX + 2 `presentation` res + 1 `presentation` EBX + 3 chunks. Each Presentation pack has 46 audio identities: 44 differ and 2 are same (`quarterbreak3rd_primetime_body_mnf`, `mx_broadcast_pregame_superbowl_nwa`) |
| CBS/FOX Presentation × CBS/FOX Music (4 pairs) | 72 each | 0 | **72** each | 36 audio res + 36 audio EBX; the shared identities are exactly 24 `primetime` + 8 `hero/maintheme` + 4 `endofgame` |
| CBS Team Logos × FOX Team Logos | 446 | 319 | **127** | 223 RES identical metadata, 127 of 223 chunk payloads differ (MH 32 + 3D 32 + 3DL 32 + 3DR 31) |
| Logos × Music / Logos × Presentation | 0 | 0 | 0 | disjoint |

Night-mod shared audio conflict context (`primetime_merged_dependency_check.json`): 126 shared names across SNF/MNF/TNF, 121 conflicting; **102 conflicting sound keys = 51 `res` + 51 `ebx`** (plus 10 chunk + 9 named visual RES). Intersections:

| Source audio set | Keys overlapping the night mods' 102 shared conflict sound keys |
|---|---|
| CBS Music audio | 72 keys (36 res + 36 ebx) = 24 primetime + 8 hero/maintheme + 4 endofgame sample identities |
| FOX Music audio | 72 keys (36 res + 36 ebx), same 36 identities |
| CBS Presentation audio | 90 keys (45 res + 45 ebx) = the same 36 identities + 9 endofgame + 4 weeklyrecap |
| FOX Presentation audio | 90 keys (45 res + 45 ebx), same 45 identities |

Presentation pack's 46 audio identities per pack = 24 primetime + 8 hero/maintheme + 9 endofgame + 4 weeklyrecap + 1 `mx_broadcast_pregame_superbowl_nwa`; 36 are shared with Music (24 primetime + 8 hero + 4 endofgame), and 10 are Presentation-only versus Music (5 endofgame + 1 superbowl + 4 weeklyrecap). The night mods' 51 conflicting audio sample identities not covered by Music (36) or Presentation (45) are the **6 Super Bowl end-of-game samples** (`mx_bcst_superbowl_endofgame{defeat,victory}_krisbowers_79bpm_{body,intro,outro}_nwa`) — no CBS/FOX add-on edits them, so leave night mods/Build 1 ownership there.

**SNF opening movie conflict (must be decided, default recommendation = keep Build 1/night opening):**

| Pack | `content/fmv/ig/high/bumper_nfl_sn_high` EBX sha1 / size | Owner chunk observation |
|---|---|---|
| SNF v2.3 | `b074cb8116a7…` / 608 B | SNF's own opening chunk (per night mod inventory) |
| CBS Music | `4e1259f4eee8…` / 516 B | chunk `be2012ca-…` sha1 `3988f8d886b0…`, 148,799,000 B stored / 148,780,765 B logical |
| FOX Music | `4e1259f4eee8…` / 516 B | identical movie chunk to CBS Music |
| CBS/FOX Presentation | no `bumper_nfl_sn_high` record | — |

The music packs' SNF opening is therefore a separate ~148.8 MB visual payload that both music packs share; including it would overwrite the validated SNF opening unless it is proven superior/different by JR. Excluding those 2 records (EBX + chunk) from Build 2 cuts the audio-only budget to ~60.4 MB (CBS) / 258.9 MB (FOX) and keeps the night SNF opening untouched.

**Timeout flows in the Presentation packs (also relevant to music routing):** CBS Presentation has `2min_music_p` (`6e7c72ad6c88…`, 1,231 B, same hash as TNF's night flow), `two_minute_offline_p` (`08abfd16de44…`, 3,663 B, same as TNF), `two_minute_p` (`683a444b7606…`, 2,069 B, same as TNF); FOX Presentation has no `2min_music_p` record and its `two_minute_offline_p` (`677e1a6116e5…`) and `two_minute_p` (`afe2f0a33072…`) match SNF. MNF's three flows differ (`c8053c6081f3…`, `55c0e7613676…`, `d21c7dd0244e…`). These flows are part of the theme-gated music mechanism and must be owned once in the merged selection design, not layered per source pack.

### 3.3 Native selection trace — what we know and what Phase 0 must close

**Retained evidence (offline):**

- `verify_output/dynamic_presentation/2026-11-01/r5/primetime_pregame/shared_timeout_logos/2min_music_p.vanilla.bin` (638 B, `IBX1!`) strings: `ProcessGraph.ProcessGraph`, `SerialNode`, `ParallelNode`, `Audio.AudioChannelOpsNode`, `ChannelName=MuseChannelBroadcastMusic`, `Audio.AudioEventNode/Data/ParamData`, `ExpressionTree.Variable`, `parmName=StadiumSpecificType`, `CsisProjectName=FootballCoreAudio`, `CsisFunctionName=PresSelectMusic`, `CsisInterfaceCrc`, `CsisParameterCount`, `EnumInt`, `timeout`, `priority`, `name=2min_Music_p`.
- `2min_music_p.mnf.bin` (1,231 B, `IBX14`) adds symbols: `Presentation.ChooserNode`, `SelectorCollection`, `DecisionTree.Selector`, `ExpressionTree.Logic/Comparison/Function/Variable`, `enumType=PresentationTheme`, `Muse.FootballAudioGamevar`, `DisplayName=IS_JOHN_MADDEN_GAME[]:int`, `gamevarName=IS_JOHN_MADDEN_GAME`, `Presentation.TimerNode`, `CsisFunctionName=PresBroadcastMusic`, `parmName=BroadcastMusicType` (type `Int`), `parmName=StopBroadcastMusic`, plus `StadiumSpecificType`/`PresSelectMusic`.
- Prior research (`DYNAMIC_PRESENTATION_RESEARCH.md` §"Shared two-minute warning and logo readback"; `shared_asset_readback.json`): all three MNF timeout flows add `PresentationTheme`, `BroadcastMusicType`, `PresBroadcastMusic`, `StopBroadcastMusic`; vanilla `two_minute_offline_p` already contains `WipeReplay_In`. The night chooser traces elsewhere prove `PresentationTheme` values 12=TNF, 13=SNF, 14=MNF; the afternoon theme is normal/holiday, not per-network.
- The source `MusicAsset` names show vanilla has a global `_ma` set for `pregame`, `quarterbreak1st/3rd`, `halftime`, `endofgame`, `playermontage` with network-specific primetime entries only for `mnf/snf/tnf`; there is no native CBS/FOX `_ma` set. All source audio assets are existing vanilla names (except FOX's 49 new playlist samples), so per-game selection requires **name-level or flow-level routing**, not just payload replacement.

**What remains unverified (Phase 0 trace before any Build 2 manifest work):**

1. Decode the **vanilla PresentationFlow** resources that call `PresBroadcastMusic` / `PresSelectMusic` for pregame, quarterbreak, halftime, timeout, end-of-game and postgame (and any other production call sites). The two retained timeout flows are not the full set. Use the local PC `MmcHarness export-res`/decoded applied-ModData flows and an IBX structural read (the project has prior structural decoders in research scripts, but no committed generic IBX decoder; reuse/extend the existing approach rather than splicing bytes).
2. Dump the recovered vanilla/source `MusicAsset` EBX (e.g. `mx_broadcast_endofgame_generic_ma`, `mx_broadcast_quarterbreak1st_generic_ma`, one `hero` and one `primetime` MusicAsset) with `ebx-dump`: confirm how a `MusicAsset` names its playlist/SoundWave samples and whether cloning it + rewiring playlist references to owned SoundWave assets is a simple `ebx-clone` + `ebx-set`/`ebx-rewire` operation.
3. Dump one SoundWave `res` and `NewWaveAsset` pair + its chunks from recovered applied data: confirm the SoundWave `res_type` (`0xB2C465F6`), the descriptor's chunk references, audio chunk compression (NWA?) and whether reusing the staged audio payloads in a cloned SoundWave/NewWaveAsset pair preserves playback. Offline `import-res` validates known types only (`0x063994C5` Font, `0xE113D4B1` PresentationFlow) today, so `sound` support must be added (see §6).
4. Determine precisely how `PresBroadcastMusic` receives its music target: a `MusicAsset` asset name, a `BroadcastMusicType` enum/int, or a channel/event. If it is a static per-flow asset reference, add the away-conference selector around those calls (like the validated HUD/matchup/replay/halftime selectors); if it is a `BroadcastMusicType` that can be fed from a channel, a single hook may cover all flows. Do not assume either until the flow graph is decoded.
5. Check vanilla `find`/`bundles` for SoundWave/MusicAsset/NewWaveAsset membership and whether new owned asset names resolve globally without BRT entries (vs. needing a bundle membership/ref-table entry). Also confirm `MmcHarness` `ebx-clone` and `import-res` support these types on `3495249`.

### 3.4 Routing options for music

| Option | Mechanism | Assessment |
|---|---|---|
| **M0 — layer source packs / original paths** | Both packs write the same 97 sample + 194 EBX+RES keys; fixed load order picks one network for every afternoon game | **Rejected** (fails CBS/FOX completeness; also old build stamp and encrypted payloads) |
| **M1 — owned per-network clones + native partial (night) preservation + flow selector** | Own every needed audio group under `mu/presentation/music/<net>/...` (CBS and FOX SoundWave RES + chunks + sample EBX + `MusicAsset` EBX; include FOX's 49 playlist samples where its `_ma` needs them). In the vanilla flows that play broadcast music, inject/choose the network-specific MusicAsset or sample set using the away-conference selector (AFC=CBS, NFC=FOX) for afternoon/holiday-afternoon games, and keep the night mods'/vanilla theme paths for primetime (`PresentationTheme` 12/13/14) so SNF/MNF/TNF keep their night-specific music. | **Recommended architecture**; requires Phase 0 flow trace. Distinct owned asset names per network avoid same-name cache risk. If flows are too many or cannot be cleanly cloned on 3495249, narrow to the scenes JR needs first (pregame opening, quarterbreak, 2-minute/timeout, halftime, end-of-game) and record the rest explicitly. |
| **M2 — merged single winner per slot** | Pick CBS or FOX globally per differing sample/MusicAsset (or keep night packs for primetime) | **Fallback only** (loses one network's music for differing slots); useful as a diagnostic control to measure the audio subsystem before building selectors |
| **M3 — native `BroadcastMusicType`/channel hook** | If Phase 0 shows `PresBroadcastMusic` takes a runtime `BroadcastMusicType` that selects named assets, wire the away-conference flag into that selector once | **Preferred if proven**; saves per-flow edits. Currently unproven (the `BroadcastNetwork_DBE` enum is not a CBS/FOX selector) |

### 3.5 Ownership decisions for overlapping audio (proposed; confirm with orchestrator/JR)

| Audio group | Example names | Owners among sources | Proposed owned owner |
|---|---|---|---|
| Primetime MNF/SNF/TNF samples (24 names) + their `MusicAsset`s | `mx_broadcast_*_primetime_*_{mnf,snf,tnf}`, `quarterbreak*_primetime_*` | CBS/FOX Music (differ), CBS/FOX Presentation (differ), three night mods (conflict 102 keys) | **Night mods / Build 1 night path** (keep existing night music for TNF/SNF/MNF); do not let an afternoon pack overwrite primetime tracks. If JR wants the music packs' versions for night games too, that is a separate explicit night audio decision and conflicts with the night mods' validated audio. |
| Hero / main-theme samples (8 names) + 8 shared MusicAssets | `mx_broadcast_*maintheme*`, `playermontage_*_ma`, `endofgame_*_ma` | CBS/FOX Music differ; CBS/FOX Presentation differ at 36-key overlap | **Build-2 CBS/FOX owned clones**, selected by away-conference for afternoon/normal games. |
| Holidays samples (CBS 64 / FOX 58, 50 overlap with night set) | `mx_broadcast_*_{halloween,christmas,thanksgiving}_*` | CBS/FOX Music differ where shared; Presentation overlaps partly; night mods conflict on the 16-per-net holiday primetime ones? (night conflict coverage includes 24 primetime + 8 hero + 4 eofgame + holiday primetime per source intersection; night mods' 102 keys include the 24 primetime + hero + endofgame; holiday names with night theme also need same rule: night theme chooses night/vanilla, afternoon holiday chooses CBS/FOX) | Split by actual game theme: night/holiday-night → night path; holiday afternoon → CBS/FOX owned clones. Confirm exact game-day fixture behavior in PC matrix. |
| `2006_rendition` samples (CBS 5 / FOX 3) | `mx_broadcast_*_m27maintheme_*` | CBS-only 2 | CBS/FOX owned clones; decide whether the 2 CBS-only tracks belong to both networks or only CBS (JR decision). |
| End-of-game samples (CBS/FOX Music 4; Presentation 9) | `m27_bcst_eog_*_instrumental_nwa` | Music differs; Presentation overlaps 4 and has 5 extra | CBS/FOX owned clones; include the 5 Presentation-only end-of-game tracks only if JR wants the Presentation pack's full audio (they are not in the music packs). |
| Super Bowl pregame/end-of-game samples | `mx_broadcast_pregame_superbowl_nwa` (Presentation only) and 6 `mx_bcst_superbowl_endofgame*` (night conflicts, not in CBS/FOX add-ons) | Night mods conflict on the 6; Presentation adds 1 | Leave 6 night-owned/vanilla; Presentation's superbowl sample a separate decision. |
| Weekly recap samples (4 names) | `upm_*` under `weeklyrecap/` | Presentation only, differing CBS/FOX | Out of broadcast-game scope unless JR wants it; if included, CBS/FOX owned clones selected by the same context (may not be per-game tied to broadcast — needs call-site trace). |
| FOX 49 `quarterbreakplaylist` samples + 10 FOX-only `_ma` | `mx_broadcast_quarterbreak_<song>`, `mx_broadcast_quarterbreak*_ma` | FOX Music only (new assets) | Owned FOX clones if its `_ma` are used by FOX games; note they have no CBS counterpart. |
| SNF opening movie | `content/fmv/ig/high/bumper_nfl_sn_high` EBX + chunk | CBS/FOX Music identical to each other; different from SNF night/CBS+FOX Presentation (no record) and the current Build-1/night stack | **Default: exclude from Build 2** (saves ~148.8 MB; preserves validated night SNF opening). If JR wants the music-pack opening, it is a single shared asset, not a CBS/FOX conflict, but it would replace the night SNF opening and needs a visual PC A/B. |

**Source ownership of overlapping audio:** the Broadcast Music v1.4 packs should own all music/audio in scope because they carry the superset (105/146 samples + MusicAsset EBX + 49 new FOX playlist samples) and the Presentation packs only carry 46 audio identities each (all overlapping except the 5 endofgame+superbowl+weeklyrecap extras). Excluding the Presentation packs' audio from Build 2 avoids double-owning the same 36 identities and keeps Presentation sources for visual media only (handled in Build 1/1B). If JR wants Presentation-only audio (`weeklyrecap`, superbowl, 5 extra endofgame), own them once from Presentation capture as an explicitly enumerated optional group.

### 3.6 Music storage and spec estimate

| Scope | Approx. stored payload | Notes |
|---|---:|---|
| CBS Music, audio only (no movie) | 60.4 MB | 105 sample RES + 105 NewWaveAsset EBX + 210 audio chunks + 8 MusicAsset EBX |
| FOX Music, audio only (no movie) | 258.9 MB | 146 sample RES + 146 sample EBX + 386 audio chunks + 18 MusicAsset EBX; includes 49 playlist samples |
| Both audio packs wholesale | ~319 MB | before resolving ownership; practical minimum per network is roughly half of each plus both versions of the 97 differing common identities where both networks can appear in afternoon/holiday games → assume ~250–320 MB until staged receipt |
| SNF opening movie (if included) | 148.8 MB | recommended excluded |
| Presentation audio (if included) | CBS 39.8 MB / FOX 66.1 MB full pack includes movies/textures; audio subset is much smaller (46 samples each) — recover only the 10 optional identities if chosen | presentation audio should not be duplicated if music packs cover 36 |

Spec counts (full music coverage, excluding movie): **~211–292 sample/chunk triples + 8–18 MusicAsset + 49 FOX playlist entries** depending on whether we own both versions of all shared identities; exact counts come from a decided ownership matrix (B2-2 dry-run). Each sample triple = 1 SoundWave RES + 1 NewWaveAsset EBX + 1–4 audio chunk specs; each MusicAsset = 1 `ebx_clone`/`ebx_edit` + playlist rewire ops. Storage is dominated by audio payloads; the 49 FOX new playlist samples are the main extra to decide (likely required if FOX's `quarterbreak*_ma` references them).

---

## 4. Proposed Build-2 architecture and integration sequence

No production pack/build/manifest is touched by this plan. Coordination at time of writing: `dyn-pres-media-flow` holds the working claim on `tools/presentation_builder/{manifest,stage,build,__main__,__init__}.py` for Build 1B; `dyn-pres-halftime` owns `docs/in_progress/DYNAMIC_PRESENTATION_HALFTIME_PLAN.md` (and selected timeout/halftime tests); `dyn-pres-complete-plan` owns the complete plan and D57/`DYNAMIC_PRESENTATION_PRODUCTION.md`/`OPEN_DECISIONS.md`. Build 2 manifest work should sit **after Build 1B** and either be handed to the next `tools/presentation_builder` owner or implemented as a separate module to avoid overlapping their in-progress hunks.

### 4.1 Proposed owned layout and naming

- Logos: `mu/presentation/logos/<cbs|fox>/teamlogosmh/assets/<prefix>_<team>` for the cloned `ImageLibraryTexture` EBX + Texture RES + chunk; optional `mu/presentation/logos/shared/...` for the identical night set; bundles follow the vanilla per-asset `_assetlibrary_<lib>_brt` membership (add the `_assetlibrary_<lib>_brt` suffix class to manifest bundle validation only after Probe A/Phase 0 confirms; BRT membership is the current offline limit).
- Music: `mu/presentation/music/<cbs|fox>/samples/<original-relative-path>` for SoundWave RES/sample EBX/audio chunks and `mu/presentation/music/<cbs|fox>/musicassets/<original-name>_ma` for MusicAsset EBX; preserve the original hierarchy under the owned prefix for readability. No `sound/` or `content/ui/.../teamlogos/` original path is written in place; the D35 original-identity allow-list stays at the 17 paths plus whatever JR separately approves for Build 1B media (not ours).
- Flows: the small set of vanilla PresentationFlow resources edited to select network assets (same in-place `flow_res` model as `prg_sizzle_flow_p` if JR's D35 extended allow-list covers them and Build 1B changes that; otherwise clone flows to owned names? Flow RES are referenced by name from pregame/packages — coordinate with `dyn-pres-media-flow`/`dyn-pres-halftime`; Build 1B media flow allow-list is a live question for coordinators).
- Selector: reuse the validated away-conference source (AFC away = CBS, NFC away = FOX) and the v0.43 one-shot / channel-once pattern proven for halftime; do not invent a second selector. For music flow edits, ensure one-shot initialization and no stale network on game 2 in the same process (the v0.39→v0.41 lesson: live input changing playlists mid-segment caused mixed network playback; freeze selection before starting the segment).

### 4.2 Build sequence (concrete next builds for the orchestrator)

**B2-0 — PC recovery + native trace (PC; no production mod):**
- Apply each of the four source packs individually in the normal Mod Manager flow (with Mod Manager/Madden handling per existing PC run rules) and capture the game's applied `ModData` CAS output for **all** source SHA-1s (not just movies): `Cbs NFL Team Logos 1.4`, `Fox NFL Team Logos 1.4`, `RealBroadcastMusicCBSPrimetime1.4`, `RealBroadcastMusicFOXPrimetime1.4`; plus the Presentation packs' audio-only identities if JR keeps the optional groups. Verify every captured record's SHA-1 against `fbmod_inspect --json` and store manifests under a versioned capture directory (mirror `AfternoonMediaTrace/capture_{cbs,fox}` receipt style). If a 3468304-stamped pack refuses to apply on 3495249, stop and report (do not decrypt). Also export read-only vanilla refs with `MmcHarness`: `export-res` for one SoundWave RES and one vanilla MusicAsset EBX, `ebx-dump` for `GenericNFLNameplateWidget_MH`/`MvpBannerWidget_MH` + a scorebug/ID/matchup consumer + one `ImageLibraryTexture` EBX + one vanilla `MusicAsset`, and the vanilla flows that reference broadcast music.
- Outputs: capture receipt JSON + hash manifest per pack; IBX dumps; a consumer list for team logos and a flow/music call-site inventory. This closes every "Open" row in §1.2 and decides M1 vs M3.

**B2-1 — Team-logo manifest + clone prototype (offline, after B2-0 capture):**
- Add logo source specs and fixtures (counts, 127 differing identities, 96 shared night, `tldr_rav`/`tldlr_fal` extras), owned destination layout; implement/prove `ImageLibraryTexture` clone + Texture RES/chunk import (extend `texture-clone` or add `image-library-clone` verb if needed; bundle membership according to Probe A/Phase 0); rebind consumers to owned network copies; manifest validation rejects unnamespaced team-logos writes; stage converts DDS payloads with pinned SHAs; dry-run plans deterministic steps for the 2D MH subset first, then 3D if proven in scope. Acceptance: offline unit tests + dry-run receipt; PC build later.
- If Phase 0 shows dynamic name lookup rather than static pointers, switch to L3 (library redirect) and add that work explicitly.

**B2-2 — Music manifest + clone prototype (offline, after B2-0 capture):**
- Add SoundWave RES + NewWaveAsset EBX + audio chunk import support to the builder (`import-res` SoundWave type validation, chunk import with asset owner, MusicAsset clone/rewire) and fixtures; decide ownership matrix from §3.5 (afternoon vs night; exclude SNF movie default; optional Presentation-only audio); own CBS/FOX audio under `mu/presentation/music/...`; preserve night mods' primetime audio; do not write original `sound/` paths; manifest validation rejects unnamespaced `sound/` writes.
- Flow selector edits (or M3 hook once proven) for the scoped call sites; one-shot/away-conference selection; tests for one-shot behavior, no cross-network writes, and flow selection tables.

**B2-3 — First live PC build + in-game proof (after B2-1/B2-2):**
- Live `MmcHarness` build on 3495249 via `tools.presentation_builder build`, readback (`ebx-dump --project`, header/SHA checks), install into an isolated test pack (not `Mu Base`), run the §5 proof plan; record results in `DYNAMIC_PRESENTATION_PRODUCTION.md` acceptance matrix via the owning coordinator's doc update, not in this plan file.
- Merge into the one mod only after both networks pass same-session switching; then P8-13 can be marked complete for logos/music and the coverage statement in `DYNAMIC_PRESENTATION_PRODUCTION.md` updated by the Build-1/Build-2 owner.

### 4.3 Manifest/build code gaps to budget

Current `tools/presentation_builder` (as observed offline, including concurrent uncommitted Build 1B work) has no `logo`/`music` asset classes or kinds; `VALID_ASSET_CLASSES`/`VALID_KINDS` only cover scorebug/font/watermark/quarter_card/banner/ticker/movie/flow and clone/edit/import/flow_res/movie_chunk. `validate_manifest` rejects writes outside `mu/presentation/`/`mu/research/` unless listed in `ORIGINAL_IDENTITY_OVERWRITES` or `APPROVED_IN_PLACE_MEDIA_PATHS`; `DEFERRED_D2_PREFIXES` names the deferred `teamlogos/` and `sound/` source trees (a marker constant, not a validator rule — the owned-prefix rule plus missing asset classes/kinds are what stop Build-2 specs today). `ALLOWED_BRT_SUFFIXES` is `_broadcast_banners_brt`, `_assetlibrary_icons_brt`, `_high_movies_brt` — add `_assetlibrary_teamlogos*_brt` (and any music bundle suffix discovered) with a pinned allow-list. `stage.py` currently converts texture assets and passes through raw `res`/`flow_res`/movie payloads; add audio payload handling (SoundWave RES descriptor + audio chunks, likely stored/compressed `.casrecord` or raw recovered bytes) and MusicAsset/NewWaveAsset EBX staging; `build.py` will need new steps for `import-res`/`import-cas` sound kinds and MusicAsset/flow rewires. `MmcHarness.import-res` known-type validation and `import-cas --kind chunk` owner-graph check need SoundWave/NewWaveAsset support if the existing generic path is not sufficient. `texture-clone`/`res-clone` only understand TextureAsset and font SFNT paths today; image-library cloning needs the B2-0 readback to pick the right verb path. None of this should be started in `tools/presentation_builder/` while `dyn-pres-media-flow` holds its Build 1B claim.

---

## 5. Tests and PC proof plan

### 5.1 Offline tests (synthetic/no PC)

1. `tests/test_presentation_logos_music.py` (new): pin a small JSON fixture derived from source headers/comparison (counts and conflict sets, not encrypted payloads). Assertions: logo pack identity sets (223/225, 127 differing chunk identities, 96 identical night, `tldr_rav`/`tldlr_fal` classification); music pack counts (105/146 samples, 8/18 MusicAsset, 49 FOX playlist samples, 36-intersection groups with Presentation/night); conflict matrix rows match; manifest validation refuses unnamespaced teamlogos and `sound/` destinations, accepts owned `mu/presentation/logos/<net>/...`/`mu/presentation/music/<net>/...` with allowed bundle suffixes, rejects cross-network duplicate dest/res, and rejects duplicate original-identity paths outside the enumerated allow-list.
2. Extend `tests/test_presentation_manifest.py` / `test_presentation_build.py`: dry-run/build receipt contains only owned destinations for Build 2 specs (zero unapproved original paths), expected step counts/kinds, staged SHA-256 verification for recovered DDS/audio/RES/EBX payloads, negative tests for missing capture files/mismatched SHA, and SoundWave/MusicAsset type validation.
3. `tests/test_mmc_harness_presentation.py`: any new/extended harness verb (`image-library-clone`, SoundWave `import-res`/`import-cas`, MusicAsset/NewWaveAsset clone) gets argument-conversion tests, destination/gate refusal tests, and a real-binary compile/allow-list test where available (skips cleanly outside Windows).
4. Keep the existing `test_presentation_manifest.py`/`build.py` assertions intact; update expected counts only when Build 2 becomes part of the default manifest (coordinate with the Build 1B owner and keep Build 1 and Build 2 manifests separable until merge).
5. Deterministic analysis check: rerun the header inventory script (not committed as a mod builder) and confirm §1.1/§2.1/§3.1 numbers against the pinned fixture before committing Build 2.

### 5.2 PC proof plan — same-session switching (logos + music)

**Preconditions:** Build-2 candidate built on 3495249, `fbmod_inspect` header/records match, installed in an isolated test pack (not `Mu Base`), Mod Manager closed before install. Fixtures use the established afternoon controls `Texans at Browns` (CBS) and `Panthers at Saints` (FOX), plus the same-stadium sequence used in Build 1 (`DEN at CAR` CBS → `CAR at NO` FOX → `BAL at CAR` CBS) if schedule-valid; night regression fixtures `PIT at CIN` (ordinary), `CAR at GB` TNF, `CAR at TB` MNF, `DET at CAR` SNF per handoff matrix.

**Logo matrix (screen captures at each scene, one process):**
1. Afternoon CBS game: capture scorebug team logos at kickoff and first down, matchup card, `ID_Player`/`ID_Team`, touchdown player banner, halftime team matchup widget, quarter-card team marks. Expect CBS artwork in every MH-library consumer identified in B2-0.
2. Exit to franchise/menu and start afternoon FOX game in the same Madden process (no restart): same captures; expect FOX artwork, no CBS stale logos.
3. Start a second CBS game in the same process: expect CBS again (A→B→A cache/leak check).
4. Night regression: TNF/SNF/MNF fixtures show night-appropriate team logos (vanilla or chosen shared night set) and don't get afternoon artwork; if 3D/teamLogoSwap scenes are in scope, capture each (team intro/uniform/logo room) the same way.
5. Verify team-logo consumers in franchise gameday/menu (if source packs' 3D/other libraries affect them) or record them explicitly out of scope.

**Music matrix (audible confirmation by JR + optional debug instrumentation if a safe readout is built):**
1. Same one-process sequence CBS afternoon → FOX afternoon → CBS afternoon: for each game listen at pregame/intro, kickoff, quarterbreak 1st/3rd, two-minute warning/timeout, halftime, end-of-game and postgame (whatever scenes the Phase 0 flow inventory covers). Confirm the correct network track at each scene and that the previous game's music stops / never leaks. Repeat the sequence with a fresh Madden process to catch cold-start/first-play behavior.
2. Within-process cross-broadcast transitions: afternoon CBS → night SNF/MNF/TNF and night → afternoon; confirm night primetime tracks stay on the night/vanilla path (no afternoon override) and afternoon returns to the right network.
3. Negative/control runs: (a) current Build 1 without Build 2 to record native baseline tracks; (b) M2 merged diagnostic if used to isolate audio subsystem behavior; (c) if M3 uses a channel, verify the selector reads at the right time and does not change mid-track (v0.41 lesson).
4. Structural/log evidence: readback of applied mod records and any HUD/flow marker; if a debug HUD value is added, use only an already-validated readout pattern (the earlier HUD channel-writer crash signatures are a caution — prefer audible proof for the first end-to-end run, with instrumentation as a separate diagnostic step).
5. SNF opening decision check: with the music-pack SNF movie excluded, confirm the night SNF opening still plays as in Build 1; if JR chooses to include the music-pack movie, A/B it against Build 1 in one launch and record the verdict.

**Pass criteria:** identical network artwork at every in-scope logo scene for repeated CBS/FOX games in one process; no stale network logo after game switch; correct network track at every in-scope music scene in CBS→FOX→CBS both warm and cold; night games unchanged; no crash beyond the known `Mu Test` noise (require 2 consecutive crashes to blame presentation); documented per-row evidence (captures/receipts) and sign-off from JR/orchestrator before merging into the one mod.

---

## 6. Risks, open questions and decisions for JR / orchestrator

| # | Risk / open question | Mitigation / next step |
|---|---|---|
| R1 | **No retained recovered payloads for logos/music; source packs encrypted `FMENC001` and stamped `3468304`.** Offline builders cannot extract textures/audio. | B2-0 PC recovery capture via normal applied ModData; verify source SHA-1 per record; never decrypt. If 3468304 packs won't apply on 3495249, stop and ask JR/orchestrator for an applied-output capture path. |
| R2 | **Native team-logo binding not fully traced** (static pointers vs dynamic name lookup; all consumers; BRT `_assetlibrary_<lib>_brt` membership + image-library clone unproven; Probe A pending). | B2-0 consumer scan + `ebx-dump` of vanilla ImageLibraryTexture and MH widgets; run/consume Probe A result; prototype one logo clone + readback before scaling. If dynamic lookup blocks widget rebinding, switch to L3. |
| R3 | **Music selection call sites / `PresBroadcastMusic` semantics unproven**, and vanilla flows for pregame/quarterbreak/halftime/endofgame were never decoded offline. | B2-0 flow decode + MusicAsset dump; choose M1 vs M3 from evidence; scope first proof to scenes JR cares about, list unsupported scenes. |
| R4 | **Same-session audio switching unverified; engine audio caching unknown; stale-track risk on repeated games.** | Distinct owned per-network asset names instead of payload swaps; freeze selector before playback (v0.41 lesson); PC matrix CBS→FOX→CBS warm/cold; include stop/leak checks. |
| R5 | **Night-mod and Presentation audio conflicts** (102 night shared sound keys, 72/90 overlaps; 36 identities duplicated across Presentation/Music). | Ownership table §3.5 (music packs own audio, night paths own primetime/night themes, Presentation packs visual-only; optional Presentation-only list enumerated); exclude music-pack SNF movie by default; record any sacrificed coverage. |
| R6 | **Storage**: full audio ~319 MB and SNF movie 148.8 MB; logos ~50–75 MB. | Exclude SNF movie default; decide FOX 49 playlist samples and optional CBS/FOX-only samples; measure exact stage receipts; if P8-13 has no size target, document the choice. |
| R7 | **Logos color-space/format unknown offline**; RES payloads encrypted, only header sizes known. | Recover via B2-0; reuse `texture.py` DDS format-preserving conversion after inspecting RES descriptors; pin source/staged SHA-256. |
| R8 | **Build-2 code touches `tools/presentation_builder` claimed by `dyn-pres-media-flow` for Build 1B; `PROJECT_SPEC.md` and shared docs are being edited by other sessions.** | Sequence Build 2 after Build 1B; coordinate file claims on the board; keep this plan doc as the handoff artifact; no code touched by this session. |

**Decisions for JR/orchestrator (proposed, not assumed):**
- D-B2-a: include both networks' 2D `TeamLogosMH` logos per game (priority) and add 3D libraries only if a broadcast/menu scene is shown to use them? Include the identical night logo set or leave vanilla?
- D-B2-b: audio owner = Broadcast Music v1.4 packs (recommended); exclude Presentation-pack audio except an explicit optional list (5 end-of-game + superbowl + weeklyrecap)? Include the 49 FOX playlist samples and CBS-only 8 samples? 
- D-B2-c: keep night primetime/holiday-night music on the night mods'/vanilla path (recommended) while afternoon/normal/holiday-afternoon uses CBS/FOX owned music? Or should CBS/FOX music replace night music too (conflicts with night mods)?
- D-B2-d: exclude the music-pack `bumper_nfl_sn_high` SNF opening movie (recommended, keeps Build 1/night opening and saves ~148.8 MB), or A/B and adopt it?
- D-B2-e: approve the B2-0 PC recovery capture of the four source packs (normal applied ModData, no decryption) and the follow-up flow/logo trace before any Build-2 manifest code is written.

---

## 7. Evidence index

- Header inspection source files: `PC_MODS/Cbs NFL Team Logos 1.4.fbmod`, `PC_MODS/Fox NFL Team Logos 1.4.fbmod`, `PC_MODS/RealBroadcastMusicCBSPrimetime1.4.fbmod`, `PC_MODS/RealBroadcastMusicFOXPrimetime1.4.fbmod`, `PC_MODS/m27_CBS_presentation_mod_2.3.1.fbmod`, `PC_MODS/m27_FOX_Presentation_mod_2.3.fbmod`, `PC_MODS/m27_SNF_presentation_mod_2.3.fbmod`, `PC_MODS/m27_MNF_Presentation_mod_2.3.fbmod`, `PC_MODS/m27_TNF_presentation_mod_2.3.fbmod` (read with `tools.fbmod_inspect`; no payloads decrypted).
- Comparison: `verify_output/dynamic_presentation/2026-11-01/r5/resource_audit/afternoon_addon_comparison.json` (six-source rows + pair overlaps), `verify_output/dynamic_presentation/2026-11-01/r5/resource_audit/audit_resources.py`, `docs/in_progress/DYNAMIC_PRESENTATION_RESOURCE_AUDIT.md`.
- Vanilla index and logo paths: `data/mod_builds/_index/madden27_assets.sqlite` (team-logo libraries counts, `ImageLibraryTexture`/`ImageLibraryRefTable`/BRT names), `verify_output/dynamic_presentation/2026-11-01/r5/resource_audit/vanilla_readback/0010.json` (`GenericNFLNameplateWidget_MH` → `mhtl_NFL`), `0011.json` (`MvpBannerWidget_MH` → `mhtl_RAM`).
- Night shared-sound conflicts: `tools/mmc_harness/research/primetime_merged_dependency_check.json`; `verify_output/dynamic_presentation/2026-11-01/r5/primetime_pregame/shared_timeout_logos/shared_asset_readback.json`, `logo_consumers.json`.
- Retained timeout-flow bytes and symbols: `verify_output/dynamic_presentation/2026-11-01/r5/primetime_pregame/shared_timeout_logos/2min_music_p.vanilla.bin`, `2min_music_p.mnf.bin`, `two_minute_p.vanilla.bin`, `two_minute_offline_p.vanilla.bin`.
- Prior presentation/media routing and packaging boundary: `docs/in_progress/DYNAMIC_PRESENTATION_RESEARCH.md`, `DYNAMIC_PRESENTATION_HANDOFF.md`, `docs/reference/DYNAMIC_PRESENTATION_PRODUCTION.md`, `docs/in_progress/OWNED_PRESENTATION_MOD_PLAN.md`, `tools/mmc_harness/README.md` (write targets/allow-list/verbs), `tools/presentation_builder/{manifest,stage,build}.py` (read-only; concurrent Build 1B work not modified), `data/mod_builds/mu_presentation/` (P1 receipts/dry-run; no production edits).
- Capture precedent and gaps: `/mnt/c/Madden27Modding/MuHolidayTrace/EventHub/AfternoonMediaTrace/capture_cbs/`, `capture_fox/` (23/25 movie CAS records of 153/152 unique source SHA-1s; no logo/music captures retained).

**Verification notes for this session:** only this document was created; no production packs, builds, manifest, tools, DB, PC/Madden process or shared board docs were modified; existing unrelated dirty files were left untouched. Offline header inspection and count/conflict arithmetic were run against the local files above.
