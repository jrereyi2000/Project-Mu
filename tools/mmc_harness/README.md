# MmcHarness: MMC Editor without the window

`MmcHarness.exe` is a small windowless console-style program that runs MMC Editor's own Frosty
libraries headless. It is compiled as a Windows **GUI-subsystem** exe (`/target:winexe`), so WSL
interop gives each `MmcHarness.exe <command>` no console/terminal window and no focus change, while
its one JSON line on stdout, stderr logs and exit code still work through the redirected pipes
`tools/mod_builder/harness.py` uses (M-5163, 2026-12-16). It is the "console route" of
`docs/done/MOD_BUILDER_PLAN.md` (§2.4): export and import textures, read and set ebx fields, save
`.fbproject` files and export `.fbmod` files through MMC's own `FrostyProject.WriteToMod` (the same
code as the editor's *Export Mod* menu, so payloads come out `FMENC001`-encrypted the way the Mod
Manager wants).

It is for building our own mods only. It never decrypts anyone's mod, and no MMC file is ever copied:
every DLL is loaded at run time from the editor folder.

## Build

```bash
bash tools/mmc_harness/build.sh
```

- Compiler: Windows' own `C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe` (C# 5, `/platform:x64`, **`/target:winexe`**: a GUI-subsystem exe with no console window), run through WSL interop. Nothing to install. `csc.exe` itself is a console exe, so `build.sh` runs it through `tools/mmc_harness/win_hidden.py` (Windows' GUI-subsystem `wscript.exe` starts the compiler with a hidden console while stdout/stderr/exit code are preserved); if `python3` or `win_hidden.py` is unavailable it falls back to a direct `csc.exe` call, which may flash one console window during the build only (a missing or unusable Windows-local temp folder makes the hidden launcher fail and the build exits with its error).
- References, in place: the editor's `FrostySdk.dll`, `FrostyCore.dll`, `FrostyHash.dll`, `Plugins\TexturePlugin.dll`, `ThirdParty\SharpDX*.dll`, plus WPF from the framework folder.
- Output: `C:\Madden27Modding\MuHarness\bin\MmcHarness.exe` and `MmcHarness.exe.config` (outside the repo). Nothing is written into the repo.
- Env: `MU_MMC_EDITOR_DIR` (Windows path, default `C:\Madden27Modding\MMC_Modding_Tools_v1.1.0.7\MMC_Editor_v1.1.0.7`), `MU_MMC_HARNESS_OUT` (output folder; tests always point it at a scratch folder so the installed exe is never written), `MU_MMC_HARNESS_SRC` (alternate `.cs` source, used only by the compile-failure regression test), and optional `MU_WIN_TEMP` / `MU_WIN_HIDDEN_TEMP` (Windows-local temp folder for `win_hidden.py`, Windows form `C:\...` or `/mnt/c/...`; default `C:\Users\Public`; a WSL-native or missing/unusable path is refused).

### No visible window (M-5163)

- `MmcHarness.exe` is a **GUI-subsystem** binary (`/target:winexe`, PE subsystem 2). WSL interop therefore creates no conhost/Windows Terminal window for each harness command and nothing steals focus. Its stdout JSON, stderr logs and exit code still travel over redirected pipes from `subprocess.run(capture_output=True, text=True)`. Keep the `/target:winexe` target: a `/target:exe` console build opens a terminal window per call again.
- The hidden WPF `Application` + 1×1 off-screen `Window` assigned to `Application.Current.MainWindow` stays for editor code that reads `Application.Current`; it is never `Show()`n and creates no window.
- Other Windows console-subsystem tools on the harness path use the same hidden launcher: `tools/mmc_harness/build.sh` for `csc.exe`, `pipeline/mod_packs.manager_running()` for `tasklist.exe`, and `tests/test_mmc_harness_presentation.py` for its `tasklist.exe` read. `win_hidden.py` (also usable as a CLI: `python3 tools/mmc_harness/win_hidden.py [--cwd PATH] -- EXE ARGS...`) writes a temporary `.vbs`/`.cmd` on a Windows-local temp folder and runs it through `wscript.exe` with `WScript.Shell.Run(cmd, 0, True)`, replaying captured stdout/stderr and the exit code.

Run-time env: `MU_MMC_LEGACY_MANAGER` (the legacy file manager `export-legacy` and `find --kind legacy` register; default `LegacyFileManagerV2`: checked 2026-11-10 on Madden27, V3 throws in `Initialize` and the original lists nothing; pass it to Windows with `WSLENV=MU_MMC_LEGACY_MANAGER`), `MU_MMC_EDITOR_DIR` (same default), `MU_MADDEN_GAME_DIR` (default `C:\Program Files\EA Games\Madden NFL 27`), `MU_MMC_KEY_FILE` (the game key file, default `<editor>\madden27.key`; see Known limits).

### Write targets and D35's allow-list

Every write-capable command (`ebx-clone`, `texture-clone`, `res-clone`, `import-res`, `import-cas`, `hud-conference-route`, `presentation-network-route`, `banner-route`, `ebx-set`'s `asset:` pointer form) accepts only a destination under `mu/presentation/` or `mu/research/` — **or** one of the exact paths named in a global `--allow-original-file PATH` list (D35, JR 2026-11-19; M-6194 extra real-EA paths, 2026-12-18). That list is one original EA path per line; comments (`#`) and blank lines are ignored, and a wildcard, empty segment or `.`/`..` makes the run fail before any command executes. It is a set of names, never a prefix rule, and without it nothing outside the owned prefixes can be written. The 17 original-identity entries are the CBS `hud_selective` destinations (5 Font RES, 12 textures), the 25 Build 1B entries are the approved in-place media owner paths, and the 3 M-6194 entries U1R uses are `UI/Screen/InGame/ScoreHud/ScoreHudWrapper`, `global/rime/rimefontconfig` and `Presentation/Banners/RimeBannerWidgetChooser` (45 exact paths total; `content/ui/BottomlineTicker/BottomlineTickerWrapper` is only approved if ticker is routed and is not emitted). `RequireAllowedOriginalIdentity` also refuses an in-place edit when the exact path is off the list: `hud-conference-route` and `presentation-network-route` require the wrapper, `banner-route` pins the chooser to `Presentation/Banners/RimeBannerWidgetChooser` and requires it, and `res-clone --register-font` requires `global/rime/rimefontconfig` before boot (M-6187 N1 / M-6232 M3). `python3 -m tools.presentation_builder build` generates the list from the manifest's `original_identity` / `in_place` specs and `exact_path_overwrites`, passes it to every write step, and records each overwrite in the build's `qa.csv` (`spec,kind,file,original_path,status`; 45 rows). A successful harness command reports `original_identity_overwrite: true` and/or `exact_path_overwrites` for the paths it came from the list. `import-res` gates its resource/destination name and `import-cas` gates its asset name (for `--kind chunk`, the owner asset path before `#chunk:`); both refuse wildcards, leading `/`, empty segments and `.`/`..` segments before checking the allow-list.

## Commands

Each command prints exactly one JSON object on stdout (`{"ok": true, ...}` or `{"ok": false, "error": "..."}`). Logs go to stderr. Exit code 0 means ok. One run takes about 15-45 s, almost all of it loading the asset index. Because the exe is `/target:winexe`, a run opens no console window; launch it with redirected stdio (as `harness.py` and `subprocess.run(capture_output=True, text=True)` do) so the JSON/stdout and stderr pipes are attached.

| Command | Does |
|---|---|
| `info` | Loads the Madden27 profile and the cache. Prints `editor_version`, `game_build` (FileSystem head), `cache_build`, the 20-byte `fingerprint` from the cache header (MOD_REVERSE_ENGINEERING §2.1), `ebx_count`, and `ebx_readable` (whether the game initfs loaded). |
| `export-res <asset-name-or-hex-rid> <out.bin>` | Reads a vanilla resource through AssetManager.GetRes, by name or hexadecimal resource ID, and writes its decompressed bytes. Does not load a project or modify assets. |
| `export-legacy <legacy/file/path> <out.bin>` | Reads a vanilla legacy file (Lua, XML, JSON, `.ast`, `.ftc`, ...) through MMC's legacy file manager and writes its bytes. Does not load a project or modify assets. Returns `path`, `type` (e.g. `AST`), `size`, `legacy_manager`. |
| `import-legacy <project> <legacy/file/path> <in.bin>` | Loads the `.fbproject` if it exists (a new one otherwise), registers the legacy file manager, replaces one **existing** vanilla legacy file with the input's bytes through `AssetManager.ModifyCustomAsset` (what the editor's Legacy Explorer import calls), saves. Never adds a path. Returns `path`, `type`, `size`, `vanilla_size`, `sha256`, `modified_legacy`. |
| `find <pattern> [--kind ebx\|res\|chunk\|legacy] [--limit N]` | Asset names from the loaded asset manager. A pattern with `*`/`?` is a case-insensitive glob over the whole name; otherwise a substring. Returns `count`, `truncated`, `matches[{name, kind, type}]`. `--kind legacy` searches only legacy file paths (and adds `legacy_manager`); the other kinds never list them. |
| `bundles [pattern] [--limit N]` | Bundle names from the asset manager with the id `GetBundleId` resolves and the bundle type, de-duplicated, matched like `find`. Answers "which bundle must a `--bundle` name" before a clone: a mod header numbers bundles itself, but the name is the shared fact. |
| `export-texture <asset> <out.png\|.dds\|.tga\|.hdr> [--project P]` | Through `TexturePlugin.TextureExporter`. With `--project`, exports the texture as the project has it. |
| `import-texture <project> <asset> <in.png\|.tga\|.hdr\|.dds> [--raw]` | Loads the `.fbproject` if it exists (a new one otherwise), imports, saves. The texture keeps its own pixel format: PNG/TGA/HDR are encoded with the editor's `dxtex.dll` (`FrostyTextureEditor.ConvertImageToDDS` with `ResolveImportOptions`, mips generated); a DDS in the same format goes in as is; a DDS in another format is decoded to PNG and re-encoded. `--raw` keeps a DDS's own format instead. 2D textures only. |
| `ebx-dump <asset> <out.json> [--project P]` | The ebx root object as JSON: each object gets `$type` and `$guid`, internal pointers are followed inline (`{"$ref": path}` on repeats), external pointers are `{"$external": name, file_guid, class_guid}`. Also records asset dependencies and bundle IDs, and lists `color_fields` (every Vec3/Vec4, and fields named colour/tint) with their paths. |
| `ebx-diag <asset> [--project P] [--out diag.json]` | Wave-0 `3487906` EBX writer diagnostic: probes `EbxBaseWriter.CreateProjectWriter` / `CreateWriter`, reflects over `FrostySdk.IO.EbxWriterRiff`, `EbxReaderRiff`, `TypeLibrary`, and `SharedTypeDescriptors`, walks every object and `BoxedValueRef` to report missing class GUIDs / failing boxed values, inspects raw RIFF chunks (`EFIX`/`EBXD`), and tests the runtime unblock paths without mutating any project. Returns `verdict` (`WRITABLE`, `UNBLOCKED`, or `WRITER_BLOCKED`); writes the full JSON receipt to `--out` when passed. |
| `hud-away-probe <project> <mu/research/afc-hud> <comma-separated-afc-ids> [--rebuild]` | Fixed research graph for build 3468304: requires an added RimeWidgetBlueprint and exactly 16 unique IDs in 1–32. Adds TeamId splitter/case switch/secondary selector to the native ScoreHudWrapper and replaces only its Standard input binding. Existing night slots stay connected. Unknown IDs use native default. Refuses another game build, incompatible full-HUD interface, unexpected wrapper layout or repeat application. v0.5.1 passed same-stadium AFC → NFC → AFC switching in one Franchise session. |
| `hud-conference-route <project> <mu/presentation/afc-hud> <comma-separated-afc-ids> [--rebuild] [--wrapper-shape-check]` | Generalized conference-routing graph replacing `hud-away-probe`'s build-3468304 lock. Accepts added `RimeWidgetBlueprint` variants under `mu/presentation/` or `mu/research/` and 16 unique presentation IDs in 1–32; validates build `3487906`'s native `ScoreHudWrapper` topology (`25` components, `86` property connections, `130` event connections, `SelectObjectEntityData`, `IntegerSwitchCaseEntityData`, and `ScoreHud_MH` TeamId splitter `FieldInfoHash == 1337071999`), preserving `0x0a000000u` (`ClientEvent\|ClientProperty`) node flags. Requires `UI/Screen/InGame/ScoreHud/ScoreHudWrapper` on the exact allow-list (M-6187 N1) and refuses off-list. `--wrapper-shape-check` validates topology and writer readiness without modifying or saving the project. Kept for research/back-compat; the production U1R plan uses `presentation-network-route`. |
| `presentation-network-route <project> <channel> <cbs-hud> <fox-hud> <tnf-hud> <snf-hud> <mnf-hud> <cbs-watermark> <fox-watermark> <comma-separated-afc-ids>` | U1R single-step `ScoreHudWrapper` editor from the native 25-component / 86-property / 130-event shape (audit-helium 14a97bc H1-H4/M1): validates each scorebug clone is an added `RimeWidgetBlueprint` whose interface pins equal its native source (CBS/FOX `ScoreHud_MH`, TNF/SNF/MNF `ScoreHud_TN/SN/MN`) and each watermark clone a `RimeWidgetBlueprint` matching the vanilla watermark interface; fails closed if `GlobalCameraTrackInteger_Read`, its field `225375086`, or `GlobalCameraTrackInteger_Write` is missing; creates/publishes the owned `SchematicChannelAsset` at `<channel>` (from vanilla `Presentation/Transitions/_Logic/GlobalCameraTrackInteger`, values 0 stock/1 CBS/2 FOX/3 TNF/4 SNF/5 MNF) through a channelWriter (`InputProperties == [0]`, pin `225375086`) fed by an Int32 `networkValueSelect` (constants 0..5; `confNetworkSelect` 0/1/2, night override 3/4/5); rewires the ordinary `ScoreHudMondayNightFootball`/`ScoreHudSundayNightFootball`/`ScoreHudThursdayNightFootball` mainSelect slots to the owned clones; wires the v0.25 night channel cases 93/185/277 (TNF/SNF/MNF) on a compact nightSwitch with exactly one `MuMatchChannelStartup` driver before the away-conference switch (16 AFC IDs -> CBS, other 1..32 -> FOX, unknown/0 -> stock), keeps vanilla `ScoreHud_MH` and `NetworkBugWatermarkBannerWidget_MH` as fallback, and records watermark routing as an explicit gap (`watermark_routing.routed: false`) instead of adding dead nodes. Requires the wrapper on the exact allow-list. Returns `scorebug_clones`, `watermark_clones`, `watermark_routing`, `scorebug_ordinary_slots`, `channel_writer`, `night_switch_cases`, `vanilla_fallback`, `channel_values`, `native_shape`, `exact_path_overwrites`. |
| `banner-route <project> <channel> <chooser> <cbs-banner-clones-csv> <compact-pairs-csv>` | U1R banner-chooser editor for `Presentation/Banners/RimeBannerWidgetChooser` (pins the chooser path before boot and requires it on the exact allow-list; native 23-object baseline, audit-helium 14a97bc H5/M3): creates a channel reader from the native `GlobalCameraTrackInteger_Read` template (`OutputProperties == [0]`) whose output drives a channelSwitch with `TriggerOnStart`/`TriggerOnPropertyChange = true` and cases 0..5 (only channel 1 CBS selects the routed CBS banner type switch; all other values keep native), routes the four CBS banner clones through the six banner enum cases (GenericNFLNameplate/MVP/PlayerCoachBanner/Player Record Broken) using a native chooser RimeWidgetBlueprint interface-field template, returns actual clone `VerticalLayout` offsets (`offset_start`/`offset_end`), and validates the SNF/TNF compact clones while recording them as explicit unrouted gaps (`compact_routing.routed: false`) instead of adding a dead compactSelect node. Wrapper edits stay solely in `presentation-network-route`. |
| `ebx-clone <project> <source> <mu/presentation/dest\|mu/research/dest>` | Owned/research copy of an EBX graph, with a new file GUID and exported object GUIDs, original internal topology and source bundle memberships. External dependencies remain shared; does not copy texture RES/chunks. Refuses existing destinations, missing bundles and self-file external references. On build `3487906`/`3495249` assets where stock `EbxWriterRiff.GetClass` fails (`ScoreHudWrapper`, `ScoreHud_MH`/`_MN`/`_SN`/`_TN`, `ScoreHud_Flag_MH`, `BottomlineTickerController`, banners/watermarks), automatically runs runtime `SharedTypeDescriptors`/`TypeLibrary` reconciliation + missing SDK enum/type descriptor registration (`EbxWriterUnblock`, also invoked before `Projects.Open`/`Projects.Save`), `CreateWriter` fallback, and verified raw RIFF byte-level identity patching (`EFIX` FileGuid + `EFIX`/`EBXD` exported instance GUIDs + `EBXD` in-place Name, `writer_mode`), or fails cleanly with `WRITER_BLOCKED` and `ebx-diag` guidance if an SDK descriptor is strictly missing. |
| `ebx-rewire <project> <asset> <from-asset> <to-asset> [--allow-none]` | Rewrites every external `PointerRef` in `<asset>` that targets the **root** of `<from-asset>` to the root of `<to-asset>` (and says how many were skipped because they target one of its internal objects). Walks internal pointers and boxed values in place, which a dotted `ebx-set` path cannot reach (a boxed `Value` is read-only and element objects sit behind internal pointers). Used to move a cloned consumer onto a cloned texture/style. On build `3487906` assets blocked in `EbxWriterRiff.GetClass`, runs runtime type-table reconciliation and falls back to fixed-size 32-byte `EFIX` import-table patching on raw RIFF EBX bytes verified via `EbxReader` read-back (`writer_mode: "raw_riff_patch"`). Fails when nothing matched unless `--allow-none`. |
| `texture-clone <project> <source-ebx> <mu/presentation/dest\|mu/research/dest> [--res NAME] [--bundle B[,B]]` | Clones a TextureAsset **and its resource**: a new resource name (default: the destination, lower-cased), a new resource id, a new chunk GUID (deterministic from the resource name), the source's chunk payload, chunk H32 = `Fnv1.HashString(name, lowercase)` and H64 = `Utils.HashString64(name, true)` (Frosty's `LinkAsset` recomputes H64 to this profile's name hash, which is also the Texture RES `AssetNameHash`), the RES's embedded chunk GUID and name hash patched, the cloned EBX's `Resource` ref moved to the new id, the source's resource meta, and the source's cut edges (`LogicalOffset`/`LogicalSize`/`FirstMip`). `--bundle` puts the EBX, RES and chunk in those bundles; without it each keeps the source's membership. Read back and verified before the project is saved. |
| `res-clone <project> <source-ebx> <mu/presentation/dest\|mu/research/dest> [--res NAME] [--bundle B[,B]] [--zero-meta] [--register-font] [--in FILE] [--in-sha256 HEX]` | The non-texture half: clones an asset and its single resource under a new name and id (a Font RES, 0x063994C5, requires its payload to start with the SFNT header `00010000` and owns **no chunk**). `--in FILE` supplies the staged payload bytes instead of the source RES (SFNT-validated, read back); `--in-sha256 HEX` requires the payload SHA-256 to match (audit-cp F1). `--zero-meta` writes the 16-byte all-zero resource meta the font chain expects; `--register-font` requires `global/rime/rimefontconfig` on the exact allow-list before boot (M-6187 N1), appends the clone's `PointerRef` to `global/rime/rimefontconfig` `FontBundles[0].Fonts` (refusing a double registration), and reports `exact_path_overwrites`. |
| `import-res <project> <dest-asset-or-res-name> --in FILE --res-type 0x<code> [--bundle B[,B]] [--meta-hex HEX]` | Writes a new or overlaid raw **RES** record from staged bytes. Destination is D35/owned-prefix gated. Metadata defaults to 16 zero bytes for a new RES or preserves the existing RES metadata on overlay unless `--meta-hex` (even-length hex) explicitly replaces it. Existing RES records keep their resource id, require their type to equal `--res-type`, and are overlaid; a new RES is added with the `--bundle` memberships when given (otherwise none). Payload is validated for the known types (`0x063994C5` Font RES: SFNT header `00010000`/`OTTO`/`true`; `0xE113D4B1` PresentationFlow: `IBX1` magic). The written record is read back by id and name (type, metadata, payload length and SHA-256) before saving. Returns `destination`, `res_name`, `res_type` (`"0xXXXXXXXX"`), `res_type_code`, `res_rid`, `bytes`, `sha256`, `res_meta_hex`, `overlaid`/`created`, `bundle_ids`/`bundle_names`, `original_identity_overwrite`. |
| `import-cas <project> <asset> --in FILE [--kind ebx\|chunk\|res] [--bundle B[,B]] [--chunk-guid GUID]` | Imports a staged `.casrecord` payload as an existing asset's **EBX** record (`--kind ebx`, default; decoded payload must be RIFF EBX parsed by `EbxReader`, then `EnsureWritableBeforeSave` + `AssetManager.ModifyEbx` + readback), an existing **RES** record (`--kind res`, preserving its type/meta, read back like `import-res`), or an existing **chunk** (`--kind chunk`, for `<owner>#chunk:<guid>` or `--chunk-guid GUID`; owner asset must exist and gates D35, and the owner EBX graph must reference that chunk GUID before `AssetManager.ModifyChunk` + byte readback; audit-cp F5). Destination/owner is D35/owned-prefix gated. Returns `asset`, `destination`, `kind`, `bytes`/`sha256` (decoded logical payload actually written), `cas_record_bytes`/`cas_record_sha256` (staged `.casrecord` file), `cas_info` (blocks/codecs/sizes), plus `file_guid`/`root_guid`/`object_count`/`writer_mode` for ebx, `chunk_guid`/`owner` for chunk, or `res_name`/`res_type`/`res_rid`/`res_meta_hex` for res, and `original_identity_overwrite`. |
| `ebx-set <project> <asset> <field.path> <value>` | Sets one field (path like `Materials[0].Color.x`, through internal pointers), then `AssetManager.ModifyEbx`, saves the project. `#RRGGBB`/`#RRGGBBAA` is written to the field's own type: Vec3/Vec4 floats 0-1 (Vec4 `w` from `AA`, else kept), or packed ints (alpha byte kept unless given). Other values: number, bool, enum name, string, GUID. Explicit `asset:mu/presentation/...` or `asset:mu/research/...` replaces an existing external pointer with the target root, requiring the same asset type, an original root reference, and updating dependencies. Runs runtime `3487906` writer-unblock check before saving (`writer_mode`). |
| `duplicate-face <project> <source-head-folder> <LastFirst_N>` | Copies one shipped player head subtree into a **new** asset aligned with MMC's `DuplicatePlayerFaceMenuExtension` (below). Returns the duplicate's `resources` (ebx and res), `brt_updated`, `brt_head_added`, `brt_added_count`, `sbd_updated`, `references_rewritten`, `pointers_rewritten`, `strings_rewritten`, `modify_ebx_count`, `raw_riff_count`, and `skipped_unwanted_count`. |
| `export-mesh <mesh-asset> <out.fbx> [--single-lod] [--skeleton NAME] [--version 2012] [--units centimeters]` | `MeshSetPlugin.FBXExporter.ExportFBX` on the asset's MeshSet resource, with `flattenHierarchy: true`, `meshSets: null`, `fileType: binary`, `--version 2012` → `FBX_2012`, `--units centimeters` → `Centimeters`. Errors if the exporter writes no file. |
| `export-mod <project> <out.fbmod> --title T --author A --version V [--category C] [--description D] [--legacy]` | Loads the project, sets `ModSettings` Title/Author/Version/Category/Description by property name and calls `FrostyProject.WriteToMod(out, settings)`. `--legacy` registers the legacy file manager before the project loads, so `import-legacy` edits are read back and exported (the `.ast`/file chunk plus its merged collector); without it they are not. Returns `modified_legacy` too. |

Python: `tools/mod_builder/harness.py` `run(cmd, timeout=600) -> dict` converts path arguments with `wslpath -w` (WSL paths become `\\wsl.localhost\...`, which works), runs the exe directly with redirected pipes (`MU_MMC_HARNESS` overrides `/mnt/c/Madden27Modding/MuHarness/bin/MmcHarness.exe`; GUI-subsystem `/target:winexe` means no console window is created) and raises `HarnessError` on `ok: false`, a nonzero exit, a timeout, no JSON, or a missing exe. It needs no hidden launcher because the harness exe itself has no console subsystem.

```python
from tools.mod_builder.harness import run
run(["import-texture", "data/mod_builds/x/x.fbproject", "contentshared/.../playartlinecolor_firstdownline", "data/mod_builds/x/work/new.png"])
```

### Raw RES/CAS imports and the `.casrecord` format survey

`import-res` and `import-cas` complete the offline owned-mod build for the merged
`prg_sizzle_flow_p` flow resource, the staged CBS TTF/font RES bytes, the 24 in-place movie EBX
records and the 24 movie chunks. Both are write verbs: their destination (for `import-cas --kind
chunk`, the owner asset path before `#chunk:`) must be under `mu/presentation/` or `mu/research/`
or be one exact path in the D35 `--allow-original-file` list. They refuse wildcards, a leading
`/`, empty segments and `.`/`..`, read the written record back before `Projects.Save`, and never
call a mod decryptor. The caller validates the staged receipt: `stage.py` pins the staged file's
SHA-256, and the build compares it with the manifest digest; for `import-res` the staged file is
the payload itself, so its result `sha256` equals the manifest digest, while for `import-cas` the
staged file is the `.casrecord` wrapper, so `cas_record_sha256` (and `cas_record_bytes`) equals the
manifest digest and `sha256`/`bytes` describe the decoded logical payload actually written.

**Offline `.casrecord` survey.** A `.casrecord` is the plain block-compressed record taken from an
applied `ModData` CAS archive: a concatenation of 8-byte big-endian block headers
(`u32 decompressed_size & 0x00FFFFFF`, `u16 code` with the codec in bits 15..8 masked `0x7F` and
the compressed-size high nibble in bits 3..0, `u16` compressed-size low 16 bits) followed by each
body. Decoded block bodies concatenate to the logical payload. The 48 retained
`r5/primetime_pregame/{mnf,snf,tnf}_media_cas/*.casrecord` files split cleanly: 25 movie EBX
records are a single Oodle block (`0x11`) whose decoded payload (534–662 B) is RIFF EBX, and 23
movie chunks are stored blocks (`0x00`) of up to 65,536 B each whose decoded bytes are WebM/EBML
data (starting `1A 45 DF A3`; the decoded length equals the manifest's `logical_size`, e.g.
2,506,944 B). The manifest's 24 movie `ebx_edit` and 24 `movie_chunk` specs reference these
records (some specs share a record). The other retained `r5` records surveyed (CBS/FOX
`cas_records/` and `*_source_graphics/`) use the same container, with stored (`0x00`), Oodle
(`0x11`, including multi-block) and one zstd (`0x0F`) block; stored source-graphics payloads
include 184-byte texture-RES descriptors. The committed fixtures under
`tests/fixtures/dynamic_presentation/` (`merged_primetime_candidate.bin`, `mnf.bin`, `snf.bin`,
`tnf.bin`) are raw `IBX1` payloads, not CAS records: `merged_primetime_candidate.bin` (17,948 B,
SHA-256 `161d7c03b1bed52b9409428452e0b235fea6d183d8420834f58bd94a71905e8d`) is staged directly
for `import-res` as the PresentationFlow RES body (`res_type` `0xE113D4B1` = 3776173233, zero
meta, `res_rid` `e278ecd629eae539`).

`MmcHarness.CasRecord.Decode` implements those bounds (rejecting empty records, truncated headers
or bodies, invalid sizes, stored size mismatches and trailing partial headers) and supports stored
(`0x00`), zlib (`0x02`) and Oodle (`0x11`/`0x15`/`0x19`) blocks. Oodle blocks are decompressed by
the game's own `oo2core_9_win64.dll` (`MU_MADDEN_GAME_DIR`, default
`C:\Program Files\EA Games\Madden NFL 27`) with the validated 14-argument ABI and 64-byte
input/output padding from `MOD_APPLIED_ASSET_RECOVERY.md`; that is block decompression, not
decryption. Other codecs (including zstd `0x0F` and LZ4 `0x09`) fail with a clear unsupported-codec
error rather than hand-writing bytes.

`import-cas` returns `ok`, `project`, `asset`, `destination`, `kind`, `in`, `bytes`, `sha256`,
`cas_record_bytes`, `cas_record_sha256`, `cas_info`, `original_identity_overwrite` and
`modified_assets`, plus kind-specific fields: `file_guid`, `root_guid`, `object_count`,
`dependencies`, `writer_mode` (ebx); `chunk_guid`, `owner` (chunk); `res_name`, `res_type`,
`res_type_code`, `res_rid`, `res_meta_hex`, `bundle_ids`, `bundle_names` (res). `import-res`
returns `ok`, `project`, `destination`, `res_name`, `res_type`, `res_type_code`, `res_rid`,
`bytes`, `sha256`, `res_meta_hex`, `overlaid`, `created`, `bundle_ids`, `bundle_names`,
`original_identity_overwrite` and `modified_assets`.

Limits: `import-cas --kind ebx` overlays an existing EBX asset via `AssetManager.ModifyEbx` (it
does not create a new asset, and a blocked writer class fails instead of writing raw bytes);
`--kind res` overlays an existing RES only (use `import-res --res-type` to add one); `--kind chunk`
overlays an existing chunk via `AssetManager.ModifyChunk` and does not invent chunk metadata for
a new GUID. No third-party `.fbmod` payload encryption/decryption is ever performed.

## Cyberface head duplicate and mesh export

The Tier T cyberface pipeline (`CYBERFACE_TIER_T_PLAN.md` §2.5, §2.8) needs two things the older
commands did not have: a player head duplicated into a **new** asset, and a head's mesh exported for
the off-Madden preview renders.

### `duplicate-face <project> <source-head-folder> <LastFirst_N>`

MMC Editor's Duplication plugin has the exact tool (**Duplicate Player Face**,
`DuplicatePlayerFaceMenuExtension`), which opens `Windows.DuplicateFaceWindow` before running its
duplication routine. The command matches that plugin's IL (verified via `dnfile` on
2026-11-28) with documented intentional choices (`B1` plugin parity, `L2.2`–`L2.4` deviations):

1. Validate before booting: `<new-name>` must be letters + `_` + digits (the `LastFirst_<n>` shape of
   `PLYR_ASSETNAME`), the source head must exist and be a
   `LastFirst_<n>` folder under `content/characters/player/players/`, and the destination must not.
2. Scan the full folder **subtree** (`IsUnder`, matching `StartsWith(folder + "/")`) rather than
   direct children only, so subfolder assets such as `<head>_playerhead_brt/MeshVariationDb_Win32`
   and `<head>_haircap_playerhead_brt/MeshVariationDb_Win32` are collected in `srcEbx`, checked
   against the destination, and read back in `resources`. **Deliberate deviation (`N2`, audit-c1
   `M-2881`):** `folder + "/"` is stricter than the plugin's bare `StartsWith(origBasePath)`, so a
   prefix sibling such as `smithjohn_100` vs `smithjohn_1001` is never collected; it makes no
   difference across the game, because there are 0 prefix siblings among the 1,059 head folders.
3. Load `Frosty.Core.Viewport.MeshVariationDb` (`LoadVariations` with an uninitialized
   `FrostyTaskWindow` if `!IsLoaded`) and load `content/common/logic/bundlereftables/playerhead_brt`
   as `BundleRefTableResourceV2` on Madden 27 / CFB 27, with intentional fallback to
   `BundleRefTableResource` if V2 load fails (`L2.4`).
4. Filter source EBX entries the exact way `DuplicatePlayerFaceMenuExtension` does: skip all 9
   `unwantedTypes` (`BundleRefTableBlueprint`, `BundleRefTableBlueprintBundle`,
   `StrandHairBindAsset`, `StrandHairAsset`, `AppearanceShaderPreset`,
   `AppearanceShaderExpressionPreset`, `ShaderExpressionPreset`, `StrandHairColliderSetAsset`,
   `GpuDeformBaseMeshAsset`) and any entry whose `DisplayName`/leaf contains `rootcolor` or
   `tipcolor` (case-insensitive), counting them in `skipped_unwanted_count`.
5. Duplicate each remaining EBX by discovering every `DuplicateAssetExtension` subclass in
   `DuplicationPlugin` keyed by `AssetType` (plus `"null"` = base `DuplicateAssetExtension`),
   selecting the match via `TypeLibrary.IsSubClassOf(entry.Type, extKey)`, and calling
   `extension.DuplicateAsset(entry, target, false, null)` directly — never `DuplicationTool.DuplicateAsset`
   (which blindly calls `AddToBRT` on every asset/bundle) and never a fallback `DuplicateRes` loop
   (`resources_copied` is always `0`; per-type extensions duplicate their owned `MeshSet`, `Texture`,
   and `ShaderBlockDepot` resources and chunks). The new root is `<new-name>` lowercased under
   `content/characters/player/players/<first letter>/<new-name lowercased>/`, while direct-child
   suffixes preserve their casing and nested subfolder paths (e.g.
   `<donor>_playerhead_brt/MeshVariationDb_Win32`) replace any case-insensitive `prefix`/`baseName`
   segment with `<newBase>` and lowercase the rest (`_playerhead_brt/meshvariationdb_win32`).
   **Intentional naming choice (`L2.2`):** a folder entry's first segment belongs to the folder when
   it starts with the head's letters and an optional `_<digits>` and `_…` suffix — so
   `abanikandaIsrael_22742_earrings_normal` belongs to `abanikandaIsrael_22741/` (M-1838) and renames
   to `<newBase>_earrings_normal` (unlike the plugin, which keeps the accessory's old name). A
   resource named for other letters is still refused as foreign.
6. Scoped BRT update: for each duplicated asset whose type is in `{"ObjectBlueprint", "TextureAsset"}`
   ONLY, call `head_brt.DupeAsset(newName.ToLowerInvariant(), oldName.ToLowerInvariant())`. Track
   `brt_head_added` (`B3`), set `true` ONLY when `DupeAsset` succeeds for the head `ObjectBlueprint`
   itself (`dest + "/" + newBase`, which `_validate_duplicate` enforces). After the duplication loop,
   commit via `AssetManager.ModifyRes(brtEntry.ResRid, head_brt)` only when `brt_added_count > 0`
   (intentional no-op guard `L2.3`, avoiding empty BRT dirty writes), reporting `brt_updated`,
   `brt_head_added`, and `brt_added_count`.
7. Field-scoped pointer rewrites (`B2`, `FacePointerRewriter`): rewrite external `PointerRef`s ONLY
   on the plugin's exact fields (`ObjectBlueprint.Object.Internal.Mesh`, and
   `MeshVariationDatabase.Entries[0]` `.Mesh`, `.Materials[].Material` preserving unmapped `ClassGuid`
   or mapping `OldRootGuid`/`ExportedSubobjects`, and
   `.Materials[].MaterialVariation.Internal.Shader.TextureParameters[].Value`), with **zero**
   substring string rewrites (`strings_rewritten` is always `0`, avoiding dangling `<new>/..._preset`
   strings now that presets are skipped). The MVDB rewrite reads and rewrites **`Entries[0]` only**
   (the plugin's own read, IL_075a-112d) and **throws** when that entry's `Mesh` is not an external
   pointer into the duplicated set, because the plugin indexes its old-to-new map with that
   `FileGuid` and throws on a miss; materials keep the plugin's own unmapped-`ClassGuid`
   preservation. Re-serialises via `ModifyEbx`, falling back to raw-RIFF
   `EFIX` GUID patching (`RawRiffEbx.PatchExternalPointer`) if `EbxWriterRiff.GetClass` blocks an
   asset. Reports `pointers_rewritten`, `strings_rewritten` (`0`), `references_rewritten`,
   `modify_ebx_count`, and `raw_riff_count`.
8. SBD update (`B1`): run `DuplicatePlayerFaceMenuExtension.UpdateSBDTextures` once
   whenever duplicated `SkinnedMeshAsset` entries exist (with the old-to-new asset `Guid` map), so
   each duplicated mesh's `ShaderBlockDepot` binds the duplicated textures (`sbd_updated`, with
   `sbd_note` saying why when it cannot run). This is **behaviourally identical** to the plugin
   (`N1`, audit-c1 `M-2881`): the plugin reaches `UpdateSBDTextures` once per `MeshVariationDatabase`
   in the folder, every shipped head has at least one (all 1,059 checked), and a repeat call rewrites
   the same bindings, so calling it once is not a deviation.
9. Save the `.fbproject` (so on a failed downstream gate, retry against a fresh `.fbproject` path).

`<source-head-folder>` may be the folder (`content/characters/player/players/f/folesnick_11214`), one
of its assets, or the bare head name (`folesnick_11214`); the folder is the one whose leaf name is the
head and which holds `<name>_mesh`. The output is

```json
{"ok": true, "source": "content/characters/player/players/f/folesnick_11214",
 "new_asset": "manningarch_12001", "folder": "content/characters/player/players/m/manningarch_12001",
 "resources": [{"type": "ObjectBlueprint", "name": "content/characters/player/players/m/manningarch_12001/manningarch_12001"},
               {"type": "SkinnedMeshAsset", "name": "content/characters/player/players/m/manningarch_12001/manningarch_12001_mesh"},
               {"type": "TextureAsset", "name": "content/characters/player/players/m/manningarch_12001/manningarch_12001_color"},
               {"type": "MeshSet", "name": "content/characters/player/players/m/manningarch_12001/manningarch_12001_mesh"},
               {"type": "Texture", "name": "content/characters/player/players/m/manningarch_12001/manningarch_12001_color"}],
 "resource_count": 5, "brt_updated": true, "brt_head_added": true, "brt_added_count": 3, "sbd_updated": true,
 "references_rewritten": 2, "pointers_rewritten": 2, "strings_rewritten": 0,
 "modify_ebx_count": 2, "raw_riff_count": 0, "resources_copied": 0, "skipped_unwanted_count": 17,
 "project": "data/mod_builds/x/x.fbproject", "modified_assets": 11}
```

`resources` is read back from the AssetManager after the copy, not predicted, so a duplicate missing
any expected asset shows up there.

### `export-mesh <mesh-asset> <out.fbx> [--single-lod] [--skeleton NAME] [--version 2012] [--units centimeters]`

`MeshSetPlugin.FBXExporter.ExportFBX(meshSet, file, fbxVersion, units, flattenHierarchy: true,
exportSingleLod, skeleton, "binary", meshSets: null)` — the editor's Mesh Export, headless. The
`meshAsset` argument is the ebx's **MeshSet resource** (`AssetManager.GetResAs<MeshSet>`; the
exporter reads `.Lods`, `.Type` and `.Lods[0].PartTransforms`), not the ebx asset object. The
exporter's own strings set the option spelling: `--version` accepts `2012`..`2017` and becomes
`FBX_2012`..`FBX_2017`, `--units` accepts `millimeters`/`centimeters`/`meters`/`kilometers` (or
`mm`/`cm`/`m`/`km`) and becomes the SDK's `Millimeters`/`Centimeters`/`Meters`/`Kilometers`. The
exporter's constructor takes a `FrostyTaskWindow` for progress: the command passes `null` first and an
uninitialized `FrostyTaskWindow` (its `Update` only sets two fields) when that fails. The output is
`{ok, asset, out, bytes, single_lod, version, units, skeleton, file_type, flatten_hierarchy}`; a
missing or empty file is an error, never `ok`.

**Limits (both commands).** They need the game PC: the editor's DLLs, the game index and, for the
duplicate, a real `.fbproject`. The plugin types are reached by reflection because `build.sh`'s
reference list is fixed, so a new MMC build can rename a member — the command then fails naming the
member instead of doing something half-right. `duplicate-face` makes several full passes over the
asset index (the source and destination ebx, then the resources), so it costs more than one `find`.
`sbd_updated` needs the AssetManager to hand out mesh entries of the collection's element type; when
it does not, the note says so and the duplicated resources are kept. Neither command has had its
first live call yet: read `resources` and the FBX file size back as the check.

## Start-up sequence

The order proven by spike S-c (MOD_BUILDER_PLAN §3), in `Boot.Start`:

1. `[STAThread]`; an `AppDomain.AssemblyResolve` handler loads MMC DLLs from the editor folder (`.`, `Plugins`, `ThirdParty`, `Profiles`); `EbxClasses` resolves to `Profiles\MADDEN27SDK.dll` with `Assembly.LoadFile`, cached and guarded against re-entry. A WPF `Application` with a hidden 1×1 off-screen main window exists (editor code reads `Application.Current`); it is never shown. `Environment.CurrentDirectory` = the editor folder. `Config.Load` on a temp file holding `{}`.
2. `ProfilesLibrary.Initialize(new Profile[0])` (embedded profile list), then `ProfilesLibrary.Initialize("Madden27")`.
3. `TypeLibrary.Initialize(true)`.
4. `new FileSystemManager(gameDir)`, `AddSource` for each `ProfilesLibrary.Sources`, `Initialize(key)`. `key` is the first 16 bytes of the editor's game key file when it exists (the editor does the same, `SplashWindow`), else null.
5. `ResourceManager` and `AssetManager`.
6. `Frosty.Core.App` globals: `FileSystemManager`, `ResourceManager`, `AssetManager`, `Logger`, `IsEditor`, `SelectedProfile`, `NotificationManager`, `PluginManager` (`PluginManagerType.Editor`, `Initialize()`).
7. `AssetManager.Initialize(true, new AssetManagerImportResult())` (uses the editor's existing cache).

Native DLLs print to stdout (dxtex: `[Using DirectCompute ...]`), so the harness points the Win32 stdout handle at stderr and keeps its own stream on the real stdout for the JSON.

## Headless replacements for window-bound editor code

- **Texture import.** `TextureImporter.Import`/`ImportDdsBytes` run inside `FrostyTaskWindow.Show` (WPF, fails headless). `TextureImport.Import` repeats its callback (read from MMC's IL; Frosty Toolsuite's importer is the same shape): make a DDS in the texture's format, read the header, `new Texture(type, format, w, h, 1, orig.Version, orig.ResourceMeta)`, copy `FirstMip`/`TextureGroup`, `CalculateMipData`, flags (`SrgbGamma` from the source, other bits from the original), `AddChunk` when `ProfilesLibrary.MustAddChunks` and the chunk has no bundles (else `ModifyChunk`), copy `Unknown3`, `SetData`, `AssetNameHash` (`Utils.HashString64(name, true)` on profile versions 20260605/20260612, else FNV-1), `ModifyRes`, `LinkAsset` res→chunk and ebx→res.
- **Project load.** `FrostyProject.Load` also runs inside `FrostyTaskWindow.Show`. `Projects.Open` repeats `Load`/`InternalLoad`'s header checks (magic, format version, profile) and invokes the private `LoadTaskBody(reader, task)` with an uninitialized `FrostyTaskWindow` (its `Update` only sets two fields). `FrostyProject.Save` and `WriteToMod` work headless as they are.
- **Face duplication and mesh export.** The Duplication plugin's *Duplicate Player Face* is a menu command over `DuplicateFaceWindow`; `duplicate-face` matches `DuplicatePlayerFaceMenuExtension` headless (scanning the folder subtree via `IsUnder` so subfolder `MeshVariationDb_Win32` assets are included, filtering `unwantedTypes` + `rootcolor`/`tipcolor`, loading `MeshVariationDb`, dispatching `DuplicateAssetExtension` subclasses directly, updating `playerhead_brt` via `BundleRefTableResourceV2.DupeAsset` for `ObjectBlueprint`/`TextureAsset` only and emitting `brt_head_added`, running field-scoped `ObjectBlueprint`/`MeshVariationDatabase` external pointer rewrites with zero substring string rewrites, and running `UpdateSBDTextures` unconditionally on duplicated `SkinnedMeshAsset`s — see *Cyberface head duplicate and mesh export*). `MeshSetPlugin.FBXExporter` is given a null or uninitialized `FrostyTaskWindow` for its progress callback.

## Never call

The editor DLLs also hold code that decrypts other authors' mods. The harness must never call:

- `FrostyModCryptor` (any member, including `Decrypt`)
- `FrostyModKeyProvider` (any member)
- `FrostyModReader.GetResourceData`
- anything else that reads or decrypts a `.fbmod`

`tests/test_mmc_harness.py` checks the source names none of them outside comments. To check a built mod, read it back with `python3 -m tools.fbmod_inspect` (headers only, never payloads).

## Known limits

- **ebx needs the game key.** Madden 27's `Data/initfs_Win32` is AES-encrypted (`ProfilesLibrary.RequiresKey`); RIFF ebx needs the initfs's shared type descriptors. MMC ships the key in `FrostyCore.dll`, and its profile window (`FrostyProfileTaskWindow.Window_Loaded`) adds it as `Key1` before loading, so the editor never prompts. `Boot.EditorBuiltInKey()` does the same (JR, 2026-10-31): it reads that method's 16-byte array (found by its `ldtoken`) and adds it in memory only. It's never written, logged or printed. A `madden27.key` file (or `MU_MMC_KEY_FILE`) still overrides it, as in the editor. `info` reports `key_source`. This is the game's content key; MMC's mod-encryption code stays on the never-call list.
- Only 2D textures import headless (cube/array/3D: use the window route).
- Legacy (pre-magic) `.fbproject` files and projects from another editor format version are refused; open and re-save them in MMC Editor.
- `ebx-set` edits through internal objects only. Its explicit `asset:mu/research/...` form can replace a same-type external root pointer, but cannot edit through external references or replace exported subobject pointers.
- Colour import of an uncompressed DDS made by `headshots/portrait_converter/dds.py` works (BGRA masks are read, then re-encoded to the texture's format). The spike's `data/mod_builds/yellow_first_down/work/firstdown_yellow.dds` has its red and blue swapped (its bytes are RGBA under BGRA masks), so it decodes light blue; use the PNG or a fresh `encode_dds(..., "RGBA")`.
- Each call reloads the whole asset index (15-45 s). Batch work into one project and as few calls as you can.
- `duplicate-face` and `export-mesh` reach MMC's plugin DLLs (`Plugins/DuplicationPlugin.dll`, `Plugins/BundleRefTablePlugin.dll`, `Plugins/MeshSetPlugin.dll`) by reflection. Note that `MeshVariationDb.LoadVariations` reads `<BaseDirectory>\Caches\<ProfileVersion>_mvdb.cache`, so with the default `MuHarness\bin\MmcHarness.exe` it looks in `MuHarness\bin\Caches\madden27_mvdb.cache`; `MuHarness\bin\Caches` is a Windows directory junction to `MuHarness\Caches`, whose `madden27_mvdb.cache` must stay in sync with `<editor>\Caches\madden27_mvdb.cache` across game patches.

`ebx-dump` preserves the `$BoxedValueRef` display string and adds a recursively expanded `value` member, including pointer references. Null boxed defaults remain null. It also writes a `resolved` member beside them — `category`, `kind` (`null` / `string` / `meta_reference` / `pointer` / `value` / `struct`), `name` (a meta-reference's `AssetName`, a `CString`'s or `Enum`'s text, or an external `PointerRef`'s target asset), `asset_type` and `value_guid` (an external `PointerRef`'s file GUID) — because the display string is only the box's category (`BoxedValueRef 'Pointer'` for every reference). The nested `value` stays untouched. The kinds are the reader's contract: `tools/mmc_harness/boxed_values.py` derives the same ones from an older dump's nested value (an external pointer's `$external`/`file_guid`, an `Enum`'s text as `string`, a leaf number/bool as `value` with no name), and `tests/test_mmc_harness_boxed.py` pins both sides. Bundle membership is **not** resolved by the dump: a `BundleRefTable` asset carries only a `$ResourceRef` and empty `AssetLookups`/`Assets`, and its payload's name→bundle entries are not decoded. `python3 -m tools.mmc_harness.boxed_values` reads either shape back, and `python3 -m tools.mmc_harness.primetime_merge_check` compares a merged IBX's names against source headers.

## Native presentation research probe

`recipes/dynamic_presentation_native_probe.json` is an isolated two-theme visual probe. Copy it to `data/mod_builds/dynamic_presentation_native_probe/recipe.json`, then run `python -m tools.mod_builder build dynamic_presentation_native_probe`. It marks the native afternoon panel cyan and Sunday-night panel magenta in one mod. It does not add CBS/FOX routing. Build/check do not install or activate it. Research evidence and remaining gates are documented in `docs/in_progress/DYNAMIC_PRESENTATION_RESEARCH.md`.

`recipes/dynamic_presentation_hud_probe.json` (v0.2) targets the persistent gameplay ScoreHud instead: MaddenHero/BeveledEdge_MH and SundayNight/Bg_InnerFrame_Sliced_SN_96. Build as `dynamic_presentation_hud_probe`. The first v0.1 live capture did not expose the presentation-banner marker; do not treat that recipe as a proven persistent scorebug test.

## Dynamic HUD clone research

`recipes/dynamic_presentation_clone_probe.json` describes a narrow clone/link probe, not a standard mod-builder recipe. Reproduce it in a fresh project using `ebx-clone` with its source/destination, `ebx-set` for each marker path on the destination, then `ebx-set` on the parent pointer with `asset:<destination>`. Export with its title/version. The source textures stay shared; only the cloned EBX carries the yellow colour overrides. `ebx-dump --project` checks the clone identities, marker values and parent reference after reload. Check the exported resource list for the added EBX, its bundle membership, and the modified parent. This does not prove live bundle loading or conference selection. The initial project-reader attempt used the wrong format; cloning now detects the SDK writer's RIFF header before selecting the project reader.

`recipes/dynamic_presentation_teamid_probe.json` (v0.4) is a standard builder recipe for a display-only diagnostic: the standard HUD's score-format inputs receive TeamId instead of Score. Its score numerals therefore represent IDs and must not be read as game scores. It tests the native ID namespace before a conference lookup is built. It changes no football state and does not implement network selection.

The v0.4 live display showed CHI=1 and CAR=21, matching `presentation_id` from the baseline snapshot. `research/dynamic_presentation_conference_map.json` retains the derived 32-team map and distinguishes the two live observations from the remaining snapshot-derived IDs.

## Packaging-boundary probes

`python3 -m tools.mmc_harness.packaging_probe --probe a|b|c [--variant primary|fallback]` builds the
three probes of `recipes/dynamic_presentation_packaging_probe.json` offline, one folder each under
`data/mod_builds/packaging_probe_<a|b|c>/`: the project, the `.fbmod`, an `export_receipt.json` (every
harness step, all ids and hashes, the `fbmod_inspect` header and the file's SHA-256) and a `REPORT.md`.
Start each probe from a **fresh** project: a `CombinedV41` project is not a valid baseline at build
3487906 (its stored `ScoreHudWrapper` decodes to 141 property connections and 931 events against the
native 86 and 130, and reports 886 modified assets against the v41 harness's 833).

- **A** clones the shared AssetLibrary icon (`logos_icon_logos_EAS_Madden_NFL_logo_COLOR`) with
  `texture-clone` into `maddengame`, pixels blended 75 % toward `#00FFFF` (TGA round-trip through
  `export-texture`/`import-texture`, no image library). `--variant fallback` adds
  `_assetlibrary_icons_brt`, the recipe's `bundles_fallback_if_blank`.
- **B** does the same for `Logo_EAMaddenNFL_MH` (`_broadcast_banners_brt` in the fallback variant).
- **C** is the whole font chain: `res-clone` of a vanilla TTF (`--zero-meta --register-font`, 0
  chunks), a cloned `RimeFontStyle` pointed at the cloned TTF, and the clock widget's own style pointer
  rewired in place — the clock stays mounted by the untouched HUD, so Quick Play's clock renders the
  cloned face.

A and B are **packaging halves**: at build 3487906 the RIFF writer cannot save their consumers
(`ScoreHud_MH`, `GameScoreSmallBannerWidget_MH`) or the HUD wrapper — `EbxWriterRiff.GetClass` throws
`Nullable object must have a value` on a class GUID the 2026-11-18 update introduced — so the clones
ship with no consumer and the live run answers the startup-safety half only. The AFC-only selector pin
is not built either: `hud-away-probe` is build-locked to 3468304 and the native wrapper shape changed
to 25 components / 86 property connections / 130 events.

The v0.4 live display showed CHI=1 and CAR=21, matching `presentation_id` from the baseline snapshot. `research/dynamic_presentation_conference_map.json` retains the derived 32-team map and distinguishes the two live observations from the remaining snapshot-derived IDs.

The experimental `hud-away-probe` command requires a full added HUD blueprint, not a background-only widget. For a marker build, clone the standard ScoreHud_MH, QuarterAndClock_MH and DiamondGridBg_MH into independent research names, apply cyan bevel values to the cloned background, link the cloned clock to it and the cloned HUD to the clock, then pass that full HUD to `hud-away-probe`. The added selector feeds only the Standard slot. It uses Cases 0–32 with index equal to value, matching the observed native `Case N` event-pin scheme, and retains the observed native default-case event. Inspect saved graph connections and exported bundles before any isolated live test. It is not production routing or a complete branded package.

The first v0.5 live selector test did not initialize the standard HUD. The new nodes had `Flags=0`, omitting client event/property participation. New nodes now receive exported GUID identities, unique GUID-derived masks, and client event/property bits, following the blueprint editor author’s construction/connection metadata scheme. `--rebuild` explicitly restores and regenerates only ScoreHudWrapper in the supplied offline research project; other variant assets remain. The corrected v0.5.1 passed same-stadium AFC → NFC → AFC switching with one unchanged mod, without a Madden restart or franchise reload. See the research log for the fixtures and limits. Source: [FrostyBlueprintEditor EntityNode](https://github.com/MagixGames/FrostyBlueprintEditor/blob/596bfb33d773d3e6d561f3b7eeb708e6622dc511/Editors/BlueprintEditor/Nodes/EntityNode.cs).
