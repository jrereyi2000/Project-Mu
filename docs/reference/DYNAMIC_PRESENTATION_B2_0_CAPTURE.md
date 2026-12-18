# Dynamic presentation — B2-0 / D-B2-c(c) / Q1(c) PC capture (2026-12-18)

**Label:** `dyn-pres-pc-capture` · **model:** `deepseek-v4.1-flash` · **HANDOFF:** M-6193.
Evidence and full receipts are in the git-ignored
`verify_output/dynamic_presentation/2026-12-18/b2_0/` tree; this note is the tracked summary.

## Result

All nine source packs were applied normally through MMC Mod Manager (`-launch` via JR's existing
elevated scheduled task, one pack at a time into isolated `ModData/Mu Tune`) and captured from the
game's own applied ModData on game build **3495249** (packs are stamped game_version **3468304**).
The 3468304-stamped packs applied on 3495249 without refusal and with no Windows elevation prompt.
**3,022 / 3,022** source records (`ebx` + `res` + `chunk`) have an exact direct stored-record SHA-1
match to `fbmod_inspect`'s source header SHA-1; **3,022 / 3,022** decoded (`decode_ok`) with stored,
zlib, zstd or Oodle block decompression (the game's own `oo2core_9_win64.dll`). No third-party
`.fbmod` payload was decrypted; only the applied ModData CAS records were read and block-decoded.

Method: back up `manager_config.json` and `ModData/Mu Tune`; set only the existing fixed `Mu Tune`
pack entry to `<source>.fbmod:True`; run the elevated scheduled task; verify `mods.json` names only
that source; read each source record's applied metadata (`Captures` harness `capture-list` on the
applied root); copy `cas_records/<sha1>.casrecord`; decompress and hash. Source headers were read
with `tools.fbmod_inspect.parse_fbmod` only; no mod decryptor or MMC Editor project was used.

| Key | Source pack (Mods/Madden27) | Source SHA-256 (first 16) | Records (ebx/res/chunk) | Direct matches | Unique SHA-1s | Stored bytes | Decoded bytes |
|---|---|---|---:|---:|---:|---:|---:|
| `cbs_logos` | `Cbs NFL Team Logos 1.4.fbmod` | `3647b74604388ee8` | 446 (0/223/223) | 446 | 368 | 38,225,129 | 152,084,552 |
| `fox_logos` | `Fox NFL Team Logos 1.4.fbmod` | `3323927dbb1dd311` | 450 (0/225/225) | 450 | 373 | 37,206,181 | 154,198,456 |
| `cbs_music` | `RealBroadcastMusicCBSPrimetime1.4.fbmod` | `a9935c6bcbef2730` | 430 (114/105/211) | 430 | 255 | 209,289,888 | 209,356,957 |
| `fox_music` | `RealBroadcastMusicFOXPrimetime1.4.fbmod` | `58716db74c7fdf43` | 698 (165/146/387) | 698 | 398 | 407,846,423 | 408,009,071 |
| `tnf_night` | `m27_TNF_Presentation_mod_2.3.fbmod` | `d6ade7c78e95d351` | 182 (53/63/66) | 182 | 138 | 141,451,601 | 148,607,328 |
| `snf_night` | `m27_SNF_presentation_mod_2.3.fbmod` | `efa955e0e5e0e853` | 196 (57/67/72) | 196 | 151 | 129,815,398 | 141,353,720 |
| `mnf_night` | `m27_MNF_Presentation_mod_2.3.fbmod` | `107f63304ff696da` | 219 (61/77/81) | 219 | 172 | 52,393,851 | 58,276,538 |
| `cbs_presentation` | `m27_CBS_presentation_mod_2.3.1.fbmod` | `ca1be79b98ed5111` | 202 (61/65/76) | 202 | 153 | 39,806,455 | 50,679,111 |
| `fox_presentation` | `m27_FOX_Presentation_mod_2.3.fbmod` | `615eb8aea9e2a5a5` | 199 (61/63/75) | 199 | 152 | 66,081,372 | 72,372,215 |

Each pack's `packs/<key>/source_header.json` has the full expected resource inventory and
`file_sha256`; `packs/<key>/capture_receipt.json` records every source record's SHA-1, applied
metadata (`CasPath`, `DataOffset`, `Size`, `OriginalSize`, `Sha1`, `IsAdded`), stored bytes,
decoded bytes/SHA-256/codecs and status; `manifests/<key>_sha1_manifest.json` is the unique-source-SHA1
manifest; `combined_receipt.json` is the aggregate; `trace/` holds the vanilla 3495249 selector and
consumer EBX dumps plus `findings.json`; `restore_receipt.json` proves state restoration.

One corrected test-harness detail: the first `fox_presentation` attempt used a lower-case
`presentation` in the temporary pack name while the file is `m27_FOX_Presentation_mod_2.3.fbmod`;
MMC applied zero mods (`mods.json=[]`) and wrote no payload. The exact file name was then used and
all 199 records matched; the empty attempt receipt is retained as
`packs/fox_presentation/apply_receipt.wrong_case_empty_pack.json`.

## B2-0 conflicts and selector/flow trace

- **Logos (CBS vs FOX):** 446 shared keys out of 446 CBS / 450 FOX records; all 446 RES descriptors
  are identical and **127 chunk payloads differ** (32 `TeamLogosMH`, 32 `TeamLogos3D`, 32
  `TeamLogos3DLeft`, 31 `TeamLogos3DRight`); the 96 shared night `sn/mn/tn` chunks are identical.
  FOX has four extra keys: RES/chunk `teamlogos3dlowres/.../tldlr_fal` and `teamlogos3dright/.../tldr_rav`.
  Full differing chunk list with owner path and both SHA-1s: `logo_conflicts.json`.
- **Music (CBS vs FOX):** 239 shared keys; **202 differing** (97 RES + 97 EBX + 8 chunks).
  CBS has 430 records, FOX 698. Source groups (records / stored bytes / unique SHA-1s) are in
  `music_conflicts.json`; e.g. FOX `quarterbreakplaylist` samples 290 records / 509.8 MB stored,
  CBS holiday samples 256 records / 278.6 MB, and both packs carry `bumper_nfl_sn_high` movie EBX
  and 148.8 MB chunk (D-B2-d excludes it from the owned mod).
- **Night audio D-B2-c(c):** per night pack `sound/` keys are 88 (TNF), 96 (SNF), 104 (MNF) plus
  their audio chunks. **102 keys (51 RES + 51 EBX = 51 sample identities)** are shared by two or
  more night packs and all conflict (`night_audio_conflicts.json` lists every key with each night's
  source SHA-1, sizes, stored/decoded sizes, and owner mapping). 72 audio keys of each music pack
  overlap those night conflict keys, and 90 audio keys of each CBS/FOX presentation pack overlap
  them; audio chunk GUIDs themselves are unique per night pack (0 shared GUIDs), so per-night owned
  clones need new chunk GUIDs from the captured audio chunks.
- **Vanilla 3495249 selector/consumer dumps** (`trace/ebx_dumps/`, 23/23 ok, receipt
  `trace/ebx_dumps_receipt.json`, summary `trace/findings.json`):
  - `Sound/CoreAudio/MusicAssets/Broadcast/MX_BROADCAST_MI` — `MusicInterfaceAsset`, 32 events
    (`Play`, `Stop`, `OutputEvent_00..29`).
  - `Sound/CoreAudio/MusicAssets/Broadcast/MX_BROADCAST_MP` — `MusicPlaylistAsset`, 76 external
    `MusicAsset` references, Shuffle, Interface `MX_BROADCAST_MI`.
  - `Sound/CoreAudio/SoundConfigs/Music/MX_BroadcastRegular_CFG` → `MX_Broadcast_SP`
    (`SoundPatchAsset`); `MX_Broadcast_SP` references `MX_BROADCAST_MP`.
  - `Sound/CoreAudio/Utility/Enums/Music/MX_BroadcastFilter_BroadcastType_ENM` —
    `EnumTypeInfoAsset`, **89 enumerators** (values `0..88`), scene/theme values (`PreGame_*`, `QuarterBreak*`,
    `HalfTime_*`, `PostGame_*`, `QBRunout_*`, `SuperSim`, holiday/MaddenBowl/rendition variants).
    **No CBS or FOX enumerator exists**; primetime is Generic/MNF/SNF/TNF only.
  - `Sound/CoreAudio/Utility/Prefabs/Music/BroadcastMusic/MX_BROADCAST_PFB` — `LogicPrefabBlueprint`
    (439 listed objects): listeners for `PresBroadcastMusic` and `StopBroadcastMusic`, interface for
    `triggerPregameBroadcastMusic`; `IntegerSwitchCaseEntityData` cases `[4]` and
    `[1,2,3,6,9,12,13,14,19,23,25,26,27,30,31]`, `SwitchEnumEntityData`, `IntToEnumEntityData`
    referencing the enum, `LegacySoundEntityData` on `MX_BroadcastRegular_CFG`, and external refs to
    `MX_BROADCAST_MP`, `mx_broadcastdatacontrol_pfb`, `MX_SuperSim_SP`, `UT_DateGating_PFB`.
  - `mx_broadcastdatacontrol_pfb` — `LogicPrefabBlueprint`: references `MX_BROADCAST_MP` and
    `MX_MA_OutputEvents_SC`; its named MusicAsset selectors cover Generic/MNF/SNF/TNF for
    PreGame/HalfTime/PostGame/QBRunout/QuarterBreak1st/3rd only (no CBS/FOX).
  - Recovered MusicAsset structures: `MX_BROADCAST_EndOfGame_Generic_MA` and `_TNF_MA` each
    reference 9 unique `NWA` samples; `PreGame_Generic_MA` 3 (Hero intro/body + PressStart
    cymbal); `QuarterBreak1st_Generic_MA` 2 (Hero intro/loop); `HalfTime_Generic_MA` 2 (Hero
    intro/loop). The `NewWaveAsset` sample readback names its `ChunkId`
    `d1351ff3-ecfe-a6ba-85b9-ee6188bf4d80` (size 1,173,312 B, 2 channels). MusicAsset clones can
    therefore be rewired to owned SoundWave assets; the native selector only chooses scene/theme
    (Generic vs MNF/SNF/TNF), not CBS vs FOX afternoon, so M1/flow-level network routing remains
    the candidate for afternoon and per-night routing for D-B2-c(c).
  - `content/FMV/high_movies_brt` / `low_movies_brt` on 3495249: BundleRefTable root RES refs
    `B391B77C1D3FA46D` / `BE96B3DF3ADDD9F3` (the earlier 3468304 dumps' `5c7e0e7b…`/`a61c6098…`
    RIDs do not describe 3495249). `MovieQuality_Prefab` still references both tables and
    `Movie.MovieQualityLevel`.
  - `content/UI/ImageAssetLibraries/global/TeamLogos/TeamLogosMH/assets/mhtl_BUC`
    (`ImageLibraryTexture`, 1024×1024) binds Resource `C6A0F010D40C0595`, the exact `res_rid` of the
    CBS/FOX `mhtl_buc` Texture RES; the logo packs replace RES+chunk while the EBX binding is vanilla.
    Consumer dumps: `GenericNFLNameplateWidget_MH` (`mhtl_NFL`), `MvpBannerWidget_MH`
    (`CustomRenderImageEntityData`, placeholder `mhtl_RAM`), `L3_PreGame_MatchUp_MH_Widget`,
    `WipeReplay_In/Out_MH_Widget` and `ID_Player_MH_Widget`.
- **Captured source flow paths** (all exact direct matches; decoded payloads in each pack's
  `decoded/<sha1>.res`):
  `muse/broadcastpresentation/assets/packages/pregame/prg_sizzle_flow_p` (TNF/SNF/MNF),
  `.../quarter/halftime_p` and `.../quarter/halftimeshow_p` (TNF — recovered here),
  `.../timeout/2min_music_p` (CBS presentation/TNF/MNF), `.../timeout/two_minute_p` and
  `.../timeout/two_minute_offline_p` (all five presentation/night packs; exact per-pack SHA-1s in
  `q1c_findings.json`). The three timeout flow paths are the music-related flow list for D-B2-g;
  `prg_sizzle_flow_p` is already on the Build 1B approved 25-path list.

## Q1(c) extra capture findings

- **Low-quality movie lookup: ABSENT in all nine source packs.** No `low_movies_brt` table file,
  no `*low*` movie texture/chunk, no `MovieQuality` override; vanilla `content/FMV/low_movies_brt`
  exists (RES `BE96B3DF3ADDD9F3`), but no source payload to import. Record as explicit GAP.
- **Primetime day/dusk variants: ABSENT.** TNF/SNF/MNF v2.3 packs ship only `*_night*` primetime
  halftime clips; CBS/FOX Presentation packs contain high-quality afternoon MH day/dusk clips
  (CBS 3 day + 3 dusk movie clips plus a day wipe; FOX 3 + 3) already captured and included in U2.
  No primetime day/dusk variants exist to recover. Record as explicit GAP.
- **Postgame flows: ABSENT as source flow overrides.** No source pack ships a postgame flow/package
  resource; only end-of-game music samples/MusicAssets exist (CBS/FOX music packs and night audio
  copies). No postgame flow payload exists to import; record as explicit GAP.
- **Recovered items that do exist:** TNF `halftime_p`/`halftimeshow_p` exact payloads
  (`fabf5779…`, `eb145805…`), the shared TNF/afternoon `wipereplay_generic_high` asset path
  (present in TNF and both presentation packs as three distinct 616-byte EBX descriptors, SHA-1
  `d86a67fc…` for TNF, `98974e02…` for CBS presentation and `f7ece0b6…` for FOX presentation;
  scope decision unchanged per Q4), and the afternoon CBS/FOX day/dusk clips.

## State restoration proof (`restore_receipt.json`)

`manager_config.json` pre/post SHA-256 `5d157fbef3558bf3f6241b8db606a07ff6c3784ecf7f1714e1c552e235850315`
(bytes equal); `SelectedPack` `Mu Base`; pack fingerprints identical pre/post:
`Mu Base` `e1978953…199a` 70/19, `Mu Test` `8b3ef286…f4f4` 71/20, `Mu Tune` `aac63990…688d`
70/19, `Mu Bench` `49963abf…e2b1` 69/18, `Mu Faces` `5f59b6f2…600f` 69/18, `Default` `862b55dd…bd9a`
67/0. Original `ModData/Mu Tune` tree restored byte-for-byte (383 files, 644,409,626 bytes) after
deleting the generated capture tree; `datapath.old` restored (SHA-256 `5cacf78a…0809`), no `datapath`
file left, no `MMCModManager.exe`/`Madden27.exe`/`EADesktop.exe` process left, `crashlog.txt`
unchanged. No saves, canonical databases, `production.json`, Mods content, `Mu_Presentation.fbmod`
build/install or P2 run were touched. Unrelated dirty files in the checkout were left untouched.
