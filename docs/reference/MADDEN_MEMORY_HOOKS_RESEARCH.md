# Madden 27 memory reading, runtime hooks and live save edits — research

**Status:** RESEARCH ONLY, 2026-12-16, session `ram-hook-research` (deepseek-v4.1-flash), brief HANDOFF M-5104. Nothing in this document was executed on the PC: no memory reader, no Cheat Engine, no DLL injection, no game launch, no mod change. It is a desk study of public sources (web pages fetched 2026-12-16) plus the repository's own measurements.

**Questions from the brief:**
1. Is a **live commentator** reading Madden 27 state from memory feasible?
2. What is the real state of **C# plugins / memory readers / mod loaders** on Madden 27 (and 25/26, Frostbite)?
3. Could Mu **write its save edits straight into RAM**, skipping the round trip to the Franchise List?
4. Could we **hook or inject audio** for live commentary?
5. What are the **anti-cheat / ToS / ban risks**, and what **safe experiments on a throwaway profile/save** are worth running?

Web citations are numbered in §11 with the source's own date where it gives one and **accessed 2026-12-16** always. Source conflicts (for example Denuvo vs Arxan disclosures) are reported as unresolved, not flattened.

---

## 0. Bottom line

| Goal | Verdict | Why | Recommendation |
|---|---|---|---|
| **Live commentator** from Madden state | **Workable today without memory tools.** | Madden rewrites `INGAME-RESUMEDATA` after every play; `pipeline/ingame_resume.py` already decodes score, clock, down, every play (passer/runner/receiver/yards/points), events, drives and player stat lines [R1][R2]. | Use the file poll + external TTS mixed over the game. The one open question is still the repository's existing gate: whether `INGAME-RESUMEDATA` updates per snap in CPU-vs-CPU / `SPEED: SLOW` watch mode [R2][R3]. Do **not** start with a memory hook. |
| **Read-only RAM reader** for game state | **Technically plausible on the offline-modded game; unproven for the specific franchise/play structures.** | Community trainers and Cheat Engine threads show memory scanning and live value edits work on Madden 27 once EA Javelin's launcher is replaced (offline only) [W7][W8]; FC Live Editor (native C++ DLL) does real-time career edits across FC 24–27 on the same Frostbite/EAAC stack [W9][W10]. No public map of Madden 27's live franchise or play-state memory exists. | At most a **bounded read-only spike** on a throwaway save/profile, only if the `INGAME-RESUMEDATA` latency gate fails and JR accepts the offline-modded ToS exposure. Never production. |
| **C# plugin / mod loader** | **No drop-in C# runtime plugin route exists for Madden 27.** | MMC/Frosty `.fbmod` mods are data-only files applied to a staged `ModData` folder, loaded by the game via a `-dataPath` launch setup [W3][W4][W5][W6]; C# in FMT/Frosty is tool-side (editor/plugins) [W4][W12]. BepInEx is Unity/XNA only [W13]. Reloaded-II injects C# into native games but has no known Frostbite/Madden profile [W14]. The proven runtime route on EA Frostbite sports titles is a **native C++ injected DLL** (FC Live Editor) or external Cheat Engine [W7][W9]. | C# is a good fit for an **external, read-only process companion** (P/Invoke `ReadProcessMemory` / `VirtualQueryEx`) and for tooling. Do not inject a C# loader into Madden on the strength of what exists today. |
| **Direct RAM save edits** (skip the Franchise List round trip) | **Conceivable, but high effort, high risk, publicly unproven for Madden franchise tables.** | Madden keeps a loaded franchise in RAM, ignores external file edits, and overwrites `<save>-AUTOSAVE` on exit to the Franchise List [R4]. So a live edit must reach the engine's authoritative in-memory state and then be serialised correctly by the game's own save. No public tool, table or write-up does this for Madden 25/26/27 franchise data. | **Do not build for production.** If JR wants the answer, run the ladder in §8 on a disposable `CAREER-TUNE-*` clone: read-only scan first, then one-field write + in-game save proof. Keep the existing batched file-edit flow as production. |
| **Audio hooking / injection into the game** | **Not needed; unproven and the highest-risk path.** | In-game commentary is pre-recorded clips triggered by the engine; a mod can only swap clips statically [R5]. Madden has commentary volume sliders / audio mix presets [W20][W21], and external mixing (Voicemeeter/VB-Cable) or per-app audio session control can duck and overlay TTS without touching the game [W22]. No public hook of Madden 27's audio event bus was found. | Mute or lower in-game commentary, play Mu's TTS through an external mixer with ducking (Voicemeeter API or Windows audio-session control). Skip audio hooking. |

**One-line answer to the "another model said it may be possible" remark:** yes, memory work on modded offline Madden 27 is *technically demonstrated at the level of generic game values* (clock/score/down, player highlight) and a mature C++ Live Editor exists for EA's FC games on the same engine and anti-cheat; but **nothing public shows Madden 27 franchise tables or a play-by-play feed being read or written live**, and every such route needs the offline-only EA Javelin bypass, is against EA's User Agreement, and breaks on title updates.

---

## 1. Baseline facts on this PC and this repository

| Item | State | Source |
|---|---|---|
| PC | Windows 11, Ryzen 7 9700X, RTX 5070 Ti 16 GB, 24–32 GB DDR5, WSL2 for Project Mu | [R6] |
| Game | Madden NFL 27 PC, released **2026-08-13**; game build on the PC **3491796** after the **2026-12-08** title update (was 3487916) | [W1][R7] |
| Anti-cheat | **EA Javelin** (EA's kernel-level anti-cheat/anti-tamper, often called EAAC). EA's help page: "Madden NFL on PC uses EA Javelin anticheat. EA Javelin anticheat is a PC anti-cheat and anti-tamper solution designed to ensure fair play in our games." | [W2][W15] |
| Other DRM | Confirmed: EA app online activation/authentication. Disputed secondary claims: Steam page lists Denuvo Anti-tamper (and an EA forum report calls that disclosure incorrect); PCGamingWiki says Arxan Anti-Tamper and "does not appear to use Denuvo". Treat as unresolved; Javelin + EA app are certain. | [W1][W16][W17] |
| Modding stack | MMC Modding Tools **v1.1.0.7** (a Frosty Toolsuite fork), packages `Mu Base`/`Mu Test`/etc., applied to a `ModData` tree, launched via MMC Mod Manager or scheduled task | [R7][W3] |
| Current mod friction | The 2026-11-24 and 2026-12-08 updates refused older `.fbmod` builds; mods had to be rebuilt (`Mu_FranchiseOnly_b3491796.fbmod`, etc.) | [R7] |
| Save editing stack | `pipeline/save_reader/pc_save_reader.mjs` (reader v12) + `pc_save_reader` schema from the game; `pipeline/save_reader/save_writer.mjs` with blocks staff, redraft, release, retire, sign, trade, lists, depthCharts, contract, records, visuals, redraft | [R8] |
| Live boundary (proven 2026-11-02) | Loading an edited `CAREER-WEEK1-AUTOSAVE` while Madden had the franchise open succeeded at the OS level (no lock, no crash, clean re-parse), but Madden **ignored the file changes in RAM and overwrote `<save>-AUTOSAVE` from RAM on exit to the Franchise List**. To load external edits JR must back out to the Franchise List (about 30 s) and reload the tile; a full Madden restart (about 2 min) is only needed for mod-pack changes. | [R4] |
| Resume feed | `INGAME-RESUMEDATA` is a `FBCHUNKS` header + EA Blaze TDF tree (score, clock, down, plays, events, drives, team/player stats, personnel). Confirmed rewritten after every play on **one played game (2026-10-30)**; never yet checked in CPU-vs-CPU/watch or `SPEED: SLOW`. | [R1][R2] |
| Commentary model | Madden's commentators are pre-recorded clips selected by fields such as `PLYR_COMMENT` (the same surname ID for every Smith etc.), triggered by the engine; a mod swaps clips, it cannot synthesise live speech inside the engine | [R5][R9] |

---

## 2. What is publicly proven for Madden 27 (and 25/26, Frostbite)

### 2.1 Save-file editing is mature — and it is file editing, not memory editing

- **`madden-franchise` (bep713)** is a Node.js parser/writer for PC Madden franchise files. Its README lists **Full support for Madden 19–27 and College Football 27**. It exposes tables, records, fields, `table2` string pools and `table3` blobs, `save()` repacking, schema override and empty-record linked-list mechanics (`nextRecordToUse`). Schemas come from the game's own files (e.g. `franchise-schemas.ftx` seen through Frosty) [W18][W19]. Repository pushes through 2026-11-16 [W18].
- **`madden-franchise-editor` (bep713)** is the desktop UI on top: schedule editor, raw table editor, schema viewer; it unpacks the save with ZLIB, edits records and re-inflates the file. It still targets Madden 19/20 offsets in its README but the repo was active in December 2026 [W19].
- **`madden-franchise-utils` (Sinthros)** contains dozens of save-side utilities including `commentaryIdFix`, progression tools and the MyFranchise Tool setup — all operate on franchise files, not running memory [W34]. A community MyFranchise-type release for Madden 27 is announced via the MMC Discord [W35].
- **`madden27-roster-builder`** (Kingston5390, by ywkrlerche) documents the container for rosters/draft classes (`FBCHUNKS` + zlib + EA TDB2 tables, 3-byte tags packing four 6-bit chars, varints, CRC-32/BZIP2 header checksum on roster files) and uses `madden-franchise` for franchise saves (beta), always writing a **new** file and reading it back [W36].
- **CFB 27 dynasty reverse engineering** (`eric-levinson/cfb27-dynasty-modding`, docs last verified 2026-07-09) documents `FBCHUNKS` → zlib `FrTk` table database: 2,269 tables, table markers `SPBF`/`BSFT`, packed references `(tableId << 17) | rowIndex`, table2 string pools, zstd `CharacterVisuals` chunk 2; **no checksum found** in the CFB dynasty save, and safe writing means **libdeflate level 12** because Node zlib output can overflow the reserved slot [W37]. Note the checksum difference from the roster container above — do not generalise one container's integrity check to all saves. [W36][W37]
- **This repository** already does production-grade save editing: full reader/snapshot, save writer with reference/invariant checks (`roster_integrity.mjs` I1–I6, contract/roster/cap count checks, identity guards), and a verified process that **requires backing out to the Franchise List** because Madden holds the loaded franchise in RAM [R4][R8]. Save edits are batched per write and verified by read-back.

**Consequence:** the community and Mu both know the *file* format in detail. Nothing in that ecosystem is a live-memory editor.

### 2.2 How mods actually load, and the anti-tamper bypass they require

- **MMC/Frosty mod application is data-folder staging, not a runtime plugin API.** Frosty's `FrostyModExecutor.cs` generates a ModData directory containing modded game data (Ebx/Res/Chunk entries merged from `.fbmod` files) [W3][W4]; the game is started by the Mod Manager and pointed at the staged tree. EAACDummyStub's documentation shows the Frostbite launch argument `-dataPath ModData\Editor` used to load such a staged tree [W6]. There is no C# plugin hook inside `Madden27.exe` from Frosty/MMC; the C# lives in the tool (`FrostyModSupport`, FrostyEditor, FMT) [W3][W4][W12].
- **Madden 27's EA Javelin launcher is replaced to run mods.** The MMC tool package's `AC_` folder contains a replacement `EAAntiCheat.GameServiceLauncher.exe` and a `CryptBase.dll`; a July 2026 write-up of the MMC v1.1.0.0 CFB 27 package states the DLL "DLL-search-order-hijacks `BCryptVerifySignature` (returns success so modified files pass integrity checks)" and that restoring original files means swapping the launcher back and deleting `CryptBase.dll` [W37][W5]. The MMC install guide states the same flow and that **mods are forbidden in online play** and the modified launcher must be removed to play online [W5].
- **FMT (Frostbite Modding Tool)** is a C# Frostbite tool that supports **Madden 27 at 50%** (same as Madden 26/CFB 27; FC 26/27 at 100%) [W12]. Its Madden plugin README says: "Uses Madden Modding Community anti tampering module (dpapi.dll and EAAntiCheat.exe) to be able to mod. BE AWARE: This module may trigger antivirus software due to its nature of bypassing anti tampering mechanisms" [W4]. FMT's own README warns Defender flags its libraries because of "the application's ability to alter memory within active processes to enable modding for certain games" [W12]. That is a tool-side claim, not a description of a supported in-game plugin interface.
- **EAACDummyStub** (shoushou1106, MIT, updated 2026-12-07) is an open stub that replaces the launcher and skips the Javelin service entirely for offline Frosty development. Its README explains the launch chain: game exe → `EAAntiCheat.GameServiceLauncher.exe` → Javelin service (`C:\Program Files\EA\AC\EAAntiCheat.GameService.exe`) → game. Its test table (2026-11-01) records **Madden NFL 25, 26 and 27 all terminating within seconds** with the stub, unlike PvZ:Garden Warfare 2 — i.e. current Madden builds check the handshake hard enough that a naive stub is not enough [W6]. Its README also states that Frosty's Type SDK can be generated by suspending the game and **reading its memory** while the game process is alive [W6].
- **Title updates break mods and will break memory offsets too.** The repository's own build history shows two forced mod rebuilds in two weeks (3487906 → 3487916 on 2026-11-24; 3487916 → 3491796 on 2026-12-08), with the old `.fbmod` refused by `crashlog.txt` [R7]. Any memory address, pointer chain or pattern signature is at least as fragile.

### 2.3 Runtime memory editing on EA Frostbite sports titles — what is actually proven

| Evidence | What it proves | What it does not prove |
|---|---|---|
| **FC 26 Live Editor** (xAranaktu): "DLL written in C++ injects into the game process and allows to edit memory in real time to quickly modify key aspects of the gameplay." Includes **EAAC/EA Javelin Anticheat Bypass — runs the game without the anticheat, offline use only**, Players/Teams/Managers editors, transfer/budget/league-table edits, a custom Lua API, speedhack, legacy-file replace [W9]. Repos exist for FC 24, 25, 26 and **FC 27** (v27.1.0, repo pushed 2026-12-10) [W10][W11]. | A native injected DLL can find, read and write live career-mode state in a Frostbite EA Sports title protected by EA Javelin, online only by first bypassing the anticheat and staying offline. A third-party community has sustained this across yearly builds. | Nothing about Madden: FC career data lives in its own engine structures; FC Live Editor's offsets/signatures are FC-specific. It does not show a C# path or a data-only `.fbmod` path. |
| **Madden 27 Playerlock**, Cheat Engine forum, 2026-08-17: player playing a **modded (permanently offline)** Madden 27; "I can find a memory address in the game for the UI under the player and get it to lock onto any player on offense, but I cannot figure out how to switch the user control to that player" [W7]. | Cheat Engine scanning and pointer work on modded offline Madden 27; some gameplay/visual state is identifiable in RAM. | One address found, no franchise table map, no persistence to save. |
| **Cheat Happens Madden NFL 27 trainer** (posted 2026-08-11): options include unlimited play clock / decision clock, force Team 1/2 on offense, always first/fourth down, scores editor, current down, team with ball, stamina, game speed, mini-game clock [W8]. Notes say the user must back up and **replace `EAAntiCheat.GameServiceLauncher.exe`** with the trainer's copy to run single-player, and "because you are using a MOD or TRAINER you will NOT be able to play ONLINE or log ONLINE stats or rewards"; in some cases Javelin tries to start in the background and the pop-up goes away. | Generic live game values on Madden 27 are reachable and writable with a substituted launcher; the same offline-only trade-off appears in commercial trainers. | Trainer options are mostly match/gameplay clock and score values, not franchise tables. Paid third-party tool; not audited or used here. |
| **FearlessRevolution Madden 21 table** (xAranaktu, archived 2020) and community threads for CFB 27: "For Franchise Mode you need to use an Offline Save, otherwise some features may not work"; CFB 27 posts report 2-byte searches for coach points / skill points across menu transitions [W39]. | Live scalar currencies and player values have been edited with Cheat Engine across Madden/Frostbite football titles for years; offline save is the consistent requirement. | Not Madden 27 entitlement tables; forum recipes are unreproducible without the same build. |
| **InitfsTools** "Console Injector — hooks into a game's console, unlocks all commands, and executes them remotely/in-game"; the tool editor covers Frostbite InitFs files across games [W38]. | Frostbite games have an in-process console/command subsystem that community tools can hook in some titles. | The author's TODO says command unlocking is still broken on newer 2022+ games; no Madden 27 console command for franchise edits is documented; the tool itself warns about EAAC account suspensions. |

**What was searched and not found (as of 2026-12-16):**
- No public "Madden 27 Live Editor", "Madden Live Editor" or franchise-memory editor (GitHub repository search, web search, Cheat Engine, FearlessRevolution, MMC, Operations Sports).
- No published Cheat Engine table or pointer chain for Madden 27 franchise tables (players, contracts, draft, progression) or a live play-by-play feed.
- No C# in-game plugin or Reloaded-II/BepInEx profile for Frostbite Madden/FC; FC Live Editor is C++.
- No documentation of Madden 27 calling convention/save function, entity pool layout, or audio event bus.

---

## 3. How franchise data lives in memory, and what a RAM save-edit would really take

### 3.1 On disk (proven)

- Madden franchise saves are a compressed table database inside an `FBCHUNKS`-style container. `madden-franchise` reads the schema from the game and exposes tables (Player, Team, SeasonGame, DraftPick, PlayerContract, DraftPlayer, League, etc.), fixed-width bit-field records, a table2 string pool, and table3 blobs [W18][W19][R8].
- Records reference other tables with packed 32-bit references `(tableId << 17) | rowIndex`; lists (Roster, depth chart, League.FreeAgents, DraftPick tables) are arrays of those references; empty records form a linked list through `nextRecordToUse` [W18][W37].
- Our writer already has to respect many derived/invariant fields, which tells us how much of a player's "state" is duplicated: OVR/grades/PlayerType are dual-written with ratings; `ActiveRosterSize` and `SalCap*` counters must agree with list membership; `PlayerContract` salary/bonus years; coach staff rows; table2 string offsets; reference types that may only point at existing rows; `CharacterVisuals` blobs [R8].
- Roster containers carry a CRC-32/BZIP2 check; the CFB 27 dynasty save had **no checksum** found and accepted edited chunk bytes with an updated size field [W36][W37]. Each save family has to be validated separately.

### 3.2 While loaded (proven by Mu, not documented by EA)

- A loaded franchise is **held entirely in RAM**: external file edits are ignored and the RAM copy overwrites `<save>-AUTOSAVE` on exit to the Franchise List [R4]. The franchise file is therefore a serialisation of live engine state, not a file the engine mirrors.
- This means the only way to "write directly without returning to the main menu" is one of:
  1. **Find the engine's authoritative objects** for the fields Mu changes, patch them in place, keep the engine consistent, and let a normal exit/save serialise them.
  2. **Find the engine's serialisation/save routine** (or its file-write call) and invoke it after patching whatever staging structure it reads.
  3. **Patch the parsed flat table copy** (if the engine retains the decompressed table database in memory) and trigger a save that serialises from that copy.

### 3.3 What is not known (speculative, must be tested)

- **Which of those three models is true for Madden 27.** Frostbite is an entity/component engine; Frostbite sports titles typically deserialise save data into engine objects and gameplay managers, and EBX assets are separate typed runtime objects [W12][W37]. But whether the franchise editor's table records remain as one contiguous decompressed buffer, become C++ objects, or both (with caches), is not publicly documented. A reasonable first hypothesis is that some decompressed copy exists transiently and that long-lived player/team objects are separate allocations — both worth searching for; neither is proven.
- **Where the fields live and how stable the addresses are.** No public pattern/scanner signatures, no pointer chains, no entity-pool map. Cheat Engine's single Madden 27 player-lock thread only shows that scanning works [W7].
- **Whether a write is honoured everywhere.** Engine caches (overall rating, UI lists, depth-chart views, cap totals, team ratings) may be computed at load and not recomputed; writing one rating could leave derived displays stale, or be overwritten by the game's own recompute at the next advance.
- **Whether the game will serialise an edited RAM object.** It should if the engine reads the same object when saving, but a single-field write test is the only proof; the save's own invariants (reference integrity, roster/cap counts, empty-record lists) can still crash the load or later sim if broken.
- **Hooking the save function.** Even if a save function is found, calling it at the right time, on the right thread, and with the engine in a consistent state is reverse-engineering work on an unpacked 64-bit C++ binary with no symbols. Title updates shift everything.
- **Frostbite console.** A hooked Frostbite console exists in some titles [W38], but no Madden 27 franchise commands are documented; do not count on it.

### 3.4 Cost/benefit vs the existing file flow

- Current production flow: back out to Franchise List (about 30 s), apply the batched save write with `save_writer.mjs` behind a receipt protocol, reload the tile (no Madden restart unless the mod pack changed) [R4][R8].
- A RAM bridge would save about 30 s per write batch, but only if it handled **every** block Mu writes (ratings/OVR dual-write, contracts, trades, sign/cut/release, draft, staff, depth charts, lists, cap counters, visuals) — a second implementation of `save_writer.mjs` against a memory layout that changes every title update, on an engine EA actively anti-tamper-protects.
- **Recommendation:** keep the file editor as the production path; treat RAM writing as an optional proof-of-concept on a throwaway clone. If the proof succeeds and JR still wants it, the realistic product is a **small, narrowly scoped companion** for one high-value flow (for example, editing a handful of player ratings while the franchise is loaded), never a replacement for the weekly writer.

---

## 4. C# plugins, memory readers and mod loaders in 2026

| Route | What it is | Runs inside Madden? | State for Madden 27 | Verdict |
|---|---|---|---|---|
| **MMC/Frosty `.fbmod`** | Data-only mod packs applied to `ModData`, loaded via the MMC launcher / `-dataPath` setup [W3][W4][W6] | No code execution inside the game; data assets | Working (with rebuilt mods per build), offline-only; anti-tamper launcher replacement [R7][W5] | Keep for assets/data; not a memory hook. |
| **FMT (C#)** | Frostbite authoring tool; C# plugins in `FMT/Plugins` (e.g. `Madden26Plugin` edits rosters/saves/faces) [W4][W12] | No — plugin runs in FMT.exe while authoring | Madden 27 support 50%; plugin bundles MMC anti-tamper module for booting/editing | Useful tool-side C#; not runtime. |
| **Frosty Toolsuite (C#/.NET 8 rewrite)** | Editor/manager/SDK; `FrostyModSupport` merges mods into ModData; `FrostyTypeSdkGenerator` dumps type SDKs from the game's memory [W3] | No in-game plugin; memory used for SDK generation/research | MMC is a Frosty fork and is what the PC uses; upstream rewrite still early | Good C# reference for Frostbite formats; not a live hook. |
| **Reloaded-II** | "Universal DLL injection based Mod Loader... C# based... works with anything X86, X64" [W14] | Yes, injects .NET loader + mods into native processes | No Frostbite/Madden profile found; would need a custom game definition, injection strategy, and bypassing Javelin/anti-tamper; untested | Theoretically possible C# injection route; not a supported path. Research-only if ever attempted. |
| **BepInEx** | Unity Mono, IL2CPP and .NET/XNA/FNA/MonoGame plugin framework [W13] | Only those runtimes | Not applicable — Madden is native C++ Frostbite, not Unity/.NET | Rule out. |
| **Native C++ injected DLL** (FC Live Editor pattern) | Inject DLL, pattern-scan memory, hook functions, ImGui overlay/companion, optional Lua API [W9] | Yes | Proven concept only on FC career mode; no Madden build exists publicly | The realistic engine-hook route if ever truly needed — highest risk/effort. |
| **External C# process reader** (no injection) | C# app opens `Madden27.exe` handle (`OpenProcess`), reads with `ReadProcessMemory` / `VirtualQueryEx`, optionally writes with `WriteProcessMemory` | No injection; still touches game memory | No public Madden tool; technically the simplest prototype; still requires modded offline launch because EAAC/Javelin runs in the protected launch | **Recommended first memory prototype** if a spike is run: read-only, external, C#. |
| **Cheat Engine / Lua AA scripts** | Scanner, pointer scan, Lua scripting, existing community tables [W7][W8][W39] | External debugger-style process access | Works on modded offline Madden 27 for generic values [W7][W8]; no franchise table known | Best rapid research tool for locating data; not production. |

**What a C# reader would need for the live commentator:** an external process with `PROCESS_QUERY_INFORMATION | PROCESS_VM_READ` (plus `PROCESS_VM_WRITE` only if the write spike is approved), scanning the heap for known patterns/strings (from a decompressed save snapshot in memory, or player names in UTF-16/UTF-8), following pointers defensively with exception handling, reading on a 0.2–0.5 s cadence, and treating all offsets as **build-pinned configuration** (build 3491796 today; verify after each title update). It never writes unless the separate write gate is opened.

---

## 5. Live commentary: sources, audio and the recommended shape

### 5.1 Event source — file feed first, memory last

The repository's own feasibility study (2026-11-13) already compared sources and recommended polling `INGAME-RESUMEDATA`; nothing found on the web in December 2026 changes that [R2][R3].

| Source | Latency/coverage | Risk | Notes |
|---|---|---|---|
| **`INGAME-RESUMEDATA` poll** | Unknown in CPU-vs-CPU / `SPEED: SLOW` until the existing gate is run; exact structured data (plays with passer/runner/receiver/yards/points, events, drives, score, clock, quarter, personnel, player lines) [R1] | Zero extra risk; read-only file | `pipeline/ingame_resume.py` exists. Gate: slow-sim a whole game, log mtime vs recording, confirm one new play per snap arrives with ≥ generation budget before next snap [R2]. |
| Scorebug OCR / Windows OCR (pilot) | ~1–2 fps, screen capture | Low | Fallback if file feed is late; loses who did what. |
| Vision LLM | Poor accuracy/cost for gameplay; local VLM measured weak on menus [R3] | Low | Not the source. |
| **Read-only RAM hook** | Unknown; could be faster or richer (down/distance before the file writes, live stats, injuries) | Needs offline-modded launch + Javelin bypass; ToS; breaks on updates | Only worth a spike if the file-feed gate fails or JR wants sub-play granularity (e.g., pre-snap, in-play events for a live call). |

**Screen-side context (desk survey, 2026-12-17):** what the pre-game and pre-snap screens can actually supply without a hook — the `GAME_PLAY_CALL` grid is the only screen carrying a play call, formation, personnel hint or coverage, and it is gone at the snap; no existing job parses it — is surveyed in [`PREGAME_CONTEXT_READING.md`](PREGAME_CONTEXT_READING.md).

### 5.2 Audio path — external is enough

- **In-game commentary can be turned down or muted** through Madden's audio settings (commentary volume / audio mix; community guides exist for Madden 23/26/27) [W20][W21]. Madden's own lines cannot be stopped mid-sentence and commentary clips cannot be replaced live; a `.fbmod` audio mod is a static swap [R5][R9].
- **External mixer (recommended):** route game audio into a virtual mixer and mix TTS as a second input. VB-Audio **Voicemeeter** (v3.1.3.0, September 2026) mixes multiple hardware/application inputs to outputs and exposes a control API; VB-CABLE is its single-cable sibling [W22]. This gives Windows-level ducking/mixing without any game process hook.
- **Lighter alternative:** Windows per-application audio session control (Core Audio `IAudioSessionManager2` / volume APIs) to lower Madden's session while Mu's TTS plays, or simply leave Madden commentary low and play TTS from a separate output. No game hook.
- **Cloud vs local TTS (Dec 2026 snapshot):**
  - **ElevenLabs Flash v2.5**: vendor quotes about 75 ms model latency (independent measurements around 190–200 ms first audio), about $40–50 per 1 M characters depending on source/plan [W23][W24][W25].
  - **OpenAI gpt-4o-mini-tts**: token-priced, roughly $0.60 per 1 M text input tokens and about $10–12 per 1 M audio output tokens depending on the December 2026 source (~$0.015/min of speech) [W26][W27][W28]. (Check live pricing; sources disagree slightly and the repo's November note about a possible deprecation should be re-checked before relying on it.)
  - **Local Kokoro-82M** (Apache-2.0, 82 M params): the repository already measured **0.18–0.33 s first audio on this PC's CPU** for Kokoro and 5–6× real time (VOICE_EXPERIMENT_KOKORO_2026-11-13, [R10]); 2026 benchmarks put Kokoro at ~0.25–0.34 s first latency [W29]. CPU TTS avoids the GPU conflict with Madden.
  - **Pattern precedent:** sim-racing's Crew Chief V4 is a free race engineer/spotter that reads telemetry (iRacing shared memory, UDP in F1 games) and speaks via voice packs/synthetic speech, with custom voice options [W30]; it confirms the architecture (telemetry → event rules → speech) and that external voice is accepted in a live sports-sim setting.
- **Do not hook the game's audio engine.** No public Frostbite/Madden audio event hook exists; the engine's audio is internal (Frostbite sound assets/chunks are edited offline via `.fbmod`) [R5][W3]. The only "audio injection" that is proven is replacing audio assets in a mod, which is static and per-build, not live TTS.

### 5.3 Recommended live commentator pipeline (no memory tools)

1. **Poll `INGAME-RESUMEDATA`** at 0.25–0.5 s while Madden is on screen; decode with `pipeline.ingame_resume.py`, diff new `PLRS` plays and `EVTS`.
2. **Event triggers** (score change, turnover, red zone, 3rd/4th down, two-minute, quarter end, big play) with Mu's context (records, rivalries, storylines) — already in the V3 plan [R5].
3. **Line generation** (cloud flash model, cached context; ~0.4–1.5 s first token) and **TTS** (cloud low-latency or Kokoro on CPU), with a short stock-reaction cache for instant reactions [R2].
4. **Playback** through an external mixer with Madden's commentary turned down; drop stale lines if a newer play arrives; never talk over the next snap.
5. **Gate first:** the existing `SPEED: SLOW` CPU-vs-CPU latency test [R2][R3]. If it passes, commentary needs no memory reading at all. If it fails, a read-only RAM spike (§8) is the next option, not a commitment.

### 5.4 What an `INGAME-RESUMEDATA` play record actually contains — measured from code (desk, 2026-12-17)

**Measured from code, not executed on the PC.** This desk session (`resume-record-fields`, D1 item 2, M-5708) read `pipeline/ingame_resume.py` and decoded the 13 local snapshots in `verify_output/save_snapshots/*_INGAME-RESUMEDATA` (2026-10-30 01:31–01:41, build `Madden-27-RL4-9244223`, 12 `Ultimate Career` + 1 `Exhibition`; `verify_output/` is git-ignored, so there are **no committed sample records** — the only committed sample is the synthetic fixture in `tests/test_ingame_resume.py:58-73`). Counts below are across the 159 `PLRS` record instances in those snapshots (up to 24 plays in the last snapshot; 2 early snapshots have no `PLRS`/`EVTS`/`DRIV` at all).

**Record shape.** A `PLRS` record is a flat struct keyed by 4-char Blaze tags (`pipeline/ingame_resume.py:103-120`); every value in the 159 instances is an integer except `TIME` (float) — no strings and no nested structs. The decoder maps only 12 tags (`PLRS` loop `pipeline/ingame_resume.py:217-227`, `PLAY_FIELDS` `pipeline/ingame_resume.py:169-174`; `PLNM` is read as `play` at `pipeline/ingame_resume.py:219`), drops `255`/`NO_ID` as "not involved" (`pipeline/ingame_resume.py:170,222`), and resolves player IDs to names via `HOME`/`AWAY` `ROST.PINF` (`pipeline/ingame_resume.py:189-196,224`).

**Decoded today (12 tags):**

| tag | decoder key | present in 159 records | code |
|---|---|---|---|
| `PLNM` | `play` (sequence number, not a call) | 148 | `pipeline/ingame_resume.py:219` |
| `QRTR` | `quarter` | 159 | `pipeline/ingame_resume.py:171` |
| `CSEC` | `clock` (seconds → `m:ss`) | 159 | `pipeline/ingame_resume.py:171,225-226` |
| `DOWN` | `down` | 138 | `pipeline/ingame_resume.py:171` |
| `YDFS` | `to_go` | 159 | `pipeline/ingame_resume.py:171` |
| `LOSY` | `line` | 159 | `pipeline/ingame_resume.py:171` |
| `YARD` | `yards` | 111 | `pipeline/ingame_resume.py:171` |
| `PSKI` | `passer_or_kicker` | 159 | `pipeline/ingame_resume.py:172,224` |
| `RNID` | `runner` | 159 | `pipeline/ingame_resume.py:172,224` |
| `RCID` | `receiver` | 159 | `pipeline/ingame_resume.py:172,224` |
| `PTSC` | `points` | 15 | `pipeline/ingame_resume.py:173` |
| `DRNM` | `drive` | 104 | `pipeline/ingame_resume.py:173` |

Game state is decoded separately from `PROG` (`pipeline/ingame_resume.py:198-215`): quarter `QRTR`, clock `GMCL`, down `DOWN`, and `to_go` computed as `abs(FDLN - BLSY)` (`pipeline/ingame_resume.py:201-204`); score/timeouts/challenges from `TGPI`/`TJFH` `PTSC`/`TIME`/`CHAL` (`pipeline/ingame_resume.py:207-215`); plus `DRIV`, `EVTS` and `HSTT`/`ASTT` `PLST` player lines (`pipeline/ingame_resume.py:229-244`).

**Present in `PLRS` but ignored by `summarize()` (29 tags, all numeric, not in `PLAY_FIELDS`):** `CMTP` (64), `CPSX` (68), `CPSY` (82), `DFID` (144), `DFTM` (96), `DPID` (156), `DRPT` (21), `DSID` (138), `EPSX` (119), `EPSY` (159), `FFPL` (159; always `NO_ID` 1048575), `GSCD` (35), `GSCO` (34), `KIEV` (21), `KKTP` (35), `NEDP` (55), `OFID` (140), `OFTM` (63), `OPID` (159), `OSID` (159), `PLTP` (108), `RZST` (12), `SCRM` (27), `SCTM` (153), `SCTP` (159; always 255), `TIME` (159; float, equals `CSEC` in all 159 instances), `TKID` (159; always `NO_ID`), `WSSK` (9), `WSTO` (18). The repo does not label these tags; semantics are unverified. `--tree` exposes them raw (`pipeline/ingame_resume.py:279-280`).

**Confirm/deny for the fields asked about:**

| asked field | verdict | evidence |
|---|---|---|
| play name / call | **Absent** | `PLNM` is a play sequence number (`pipeline/ingame_resume.py:219`), all `PLRS` values are numeric, no string or call tag exists. `PLTP` exists (108/159) but is numeric and ignored. |
| formation | **No readable formation; unlabelled numeric ID tags only** | `OFID`/`DFID`/`OSID`/`DSID` are present numeric IDs (140/144/159/138; value 255 common) and ignored, `pipeline/ingame_resume.py:170-174,220-224`; not labelled in the repo. |
| personnel package | **Absent** | no personnel/package tag in the 41 `PLRS` tags; roster `PINF` has players only (`pipeline/ingame_resume.py:191-193`). |
| defensive call / coverage | **Absent as a call or coverage; unlabelled numeric IDs only** | no coverage/call tag; `DFID`/`DSID`/`DPID` are ignored numeric IDs (`pipeline/ingame_resume.py:170-174,220-224`). |
| down | **Present, decoded** | `PLRS.DOWN` (138/159) `pipeline/ingame_resume.py:171`; state `PROG.DOWN` `pipeline/ingame_resume.py:203`. |
| distance | **Present, decoded** | `PLRS.YDFS` (159/159) `pipeline/ingame_resume.py:171`; state `to_go` from `BLSY`/`FDLN` `pipeline/ingame_resume.py:204`. |
| score | **Present at game level, decoded; not a per-play team score** | `PROG.TGPI`/`TJFH.PTSC` `pipeline/ingame_resume.py:207-215`; per-play `PTSC` is `points` `pipeline/ingame_resume.py:173`; `GSCD`/`GSCO` ignored. |
| clock | **Present, decoded** | `PLRS.CSEC` `pipeline/ingame_resume.py:171,225-226`; state `PROG.GMCL` `pipeline/ingame_resume.py:202`; `TIME` is an ignored duplicate (`159/159` equal to `CSEC`). |
| quarter | **Present, decoded** | `PLRS.QRTR` `pipeline/ingame_resume.py:171`; state `PROG.QRTR` `pipeline/ingame_resume.py:201`. |
| yards gained | **Present, decoded** | `PLRS.YARD` `pipeline/ingame_resume.py:171` (111/159; negative values occur). |
| turnover flags | **Absent in `PLRS`; event code only** | `EVTS.EVTP` maps only 1 interception and 2 sack (`pipeline/ingame_resume.py:175,231`); other values in the snapshots (7, 8, 9, 11, 15, 21) pass through raw. |
| phase / segment / broadcast / network ID | **Absent** (see flag below) | no such tag among 369 unique tags in the snapshots; `read_header` returns only `written`, `build`, `mode` (`pipeline/ingame_resume.py:127-137`). |

**Flag for `resume-intro-probe`: there is no phase, segment, broadcast or network identifier field in `INGAME-RESUMEDATA`.** The only header discriminator is `mode` (`0x42–0x82`, read at `pipeline/ingame_resume.py:132`; in the 13 snapshots `Ultimate Career` ×12 and `Exhibition` ×1), with `written` (`0x16`) and `build` (`0x22`) the only other header fields (`pipeline/ingame_resume.py:130-137`); bytes `0x0–0x142` contain no other strings. `PRES` carries presentation strings (e.g. `No Show`, `Not In Booth`, `Pass`) and `SCOR` carries scoring-summary strings, but neither is a game-phase/segment/broadcast/network identifier and neither is decoded by `summarize()`. The resume record therefore cannot itself say whether it was written during the intro, pregame or live play; the earliest 2 snapshots have no `PLRS`/`EVTS`/`DRIV` maps while the later 11 do, and `ADIO`/`FDGS` are empty in all 13.

### 5.5 `INGAME-RESUMEDATA` vs network pre-game intro timing probe — BLOCKED (no network-intro pack on build 3495249, PC-1, 2026-12-17)

**Outcome: Task 1 blocked before any timing test, per the brief's own rule ("if no pack on this build carries network intros, say so plainly and report it as a blocker rather than guessing").** No `INGAME-RESUMEDATA` timeline was measured and no Task 2 frozen-record relaunch was run. Task 3 (portrait hot-swap Experiment A) was executed independently and is recorded in `PORTRAIT_HOTSWAP_RESEARCH.md` §4.1.

**What was checked, read-only, on PC-1 at build 3495249** (`MmcHarness.exe info`: `game_build = cache_build = 3495249`, fingerprint `343073c30899681b4b3abb55820c6d7968178361`):

| check | finding |
|---|---|
| Live MMC selection (`/mnt/c/Users/jrere/AppData/Local/MMC/manager_config.json`, SHA-256 `401dec80…891dc` before and after the session) | `Games.Madden27.Options.SelectedPack = "Mu Base"`. |
| `Mu Base` pack | 70 entries / 19 enabled; none matches `^m27_(fox|cbs|snf|mnf|tnf)_presentation` (all five upstream presentation mods are `False`), no network-intro mod enabled. |
| `Mu Test` pack | 71 entries / 20 enabled (Mu Base + `Mu_PortraitSpikeCoker.fbmod`); no presentation/intro mod enabled. |
| Research packs in the config | `Mu Research Dynamic CBS FOX v41`, `Mu CBS Presentation Source`, `Mu Fox Presentation Source` and similar names list old `m27_*_presentation_mod_2.3*` / `Mu_DynamicCbsFoxScorebugsResearch` entries, but none has an applied `ModData` tree, and those upstream mods are build-3468304 artifacts that the owned-presentation plan records as broken/refused since 3487906 (`OWNED_PRESENTATION_MOD_PLAN.md` S1–S2; `DYNAMIC_PRESENTATION_PRODUCTION.md` §3). Launching them on 3495249 was not attempted and would be guessing. |
| Applied `ModData` trees on disk | only `Default`, `HudFranchiseNative`, `Mu Base`, `Mu Bench`, `Mu Faces`, `Mu Test`, `Mu Tune`. `HudFranchiseNative` holds four Dec-7 research overlays (`Mu_PrimetimeGraphicsBrandedResearch`, `Mu_PrimetimeBrandingQuarterResearch`, `Mu_Halftime_One_Shot_Probe` v0.41, `Mu_HalftimeOutroMarker` v0.43) from the prior build, not a five-network pre-game intro stack. |
| Owned production presentation mod | `data/presentation/production.json` is `mode: "packs"`; `Mu_Presentation.fbmod` does not exist; `data/mod_builds/mu_presentation/build_receipt.json` is `status: "refused"` (P1 live build/first acceptance still owed per `DYNAMIC_PRESENTATION_PRODUCTION.md` §3/§5). The owned manifest is the one that carries the network-specific opening stack (5-network opens, `prg_sizzle_flow_p` pregame flow). |
| Desk finding relevant to Task 2 if unblocked | §5.4 above: `INGAME-RESUMEDATA` has no phase, segment, broadcast or network identifier field; the only header discriminator is `mode` (`Ultimate Career` / `Exhibition`). |

**Blocker for JR:** there is no pack installed on build 3495249 that carries network-specific pre-game intros, so the intro frames cannot be produced for a before/at-kickoff correlation. Unblock by first having a network-intro pack built/installed on 3495249 (the owned P1 `Mu_Presentation.fbmod` live build + P2 Seat-1 acceptance, or a rebuilt/verified research intro stack on 3495249), then re-running this probe unchanged: clone `CAREER-TUNE-*`, start a game, record the pre-game, poll `INGAME-RESUMEDATA` tightly with timestamps, correlate.

---

## 6. Anti-cheat, ToS and ban risk

### 6.1 EA's contract terms (User Agreement, last updated 2026-05-14) [W31]

Key clauses, quoted in part:
- **§2 License:** "You may not access, copy, modify or distribute any EA Service, Content or Entitlements... unless expressly authorized by EA or permitted by law. You may not reverse engineer or attempt to extract or otherwise use source code or other data from EA Services, unless expressly authorized by EA or permitted by law."
- **§6 Rules of Conduct — Play Fair:** "Do not engage or assist in cheating, collusion, unfair play, or using exploits." Enforcement can include warnings, content removal, suspension or banning accounts.
- **§7A Technical and Content Protection Measures:** "Attempting to circumvent, disable or tamper with these measures shall terminate this license."
- **§7C Monitoring and Anti-Cheat Measures:** when an online-capable game launches, EA anti-cheat "may activate using kernel, admin or user privileges, and monitor and collect from your gameplay and device's RAM or other memory, processes, visuals, communications, and file storage..." An **Unauthorized Third-Party Program** is "a third-party program or file (such as an 'add-on', 'mod', 'hack', 'trainer', or 'cheat') that EA believes (i) enables or facilitates cheating of any type; (ii) allows users to bypass, modify or hack the game interface, environment, protections and/or experience in any way not expressly authorized by EA; or (iii) intercepts, 'mines', or otherwise collects information from or through the game." EA "may terminate your License and your EA Account if we determine you have been cheating."
- **§8 Termination and Sanctions:** account and/or **device** bans, cumulative actions, no refunds.
- **§9 Use of Data:** "If you play an EA Service offline, this data will be stored on your device and transmitted to EA when your device connects to the Internet."

By the letter of the agreement, **every** route in this brief — memory reading, trainers, injected DLLs, and the MMC anti-tamper launcher replacement used for ordinary mods — falls under Unauthorized Third-Party Programs and/or tampering with protection measures. The community's offline-only norm is a practical accommodation, not a license.

### 6.2 EA Javelin in 2026 [W32]

EA's 2026-09-10 progress report: **20 titles** protected, **57.1 million players**, **26.7 million cheat attempts prevented**, 99%+ detection accuracy, <1% stability error; the anti-cheat operates at **kernel level**, only while a protected game runs and shuts down with it; new detections cover **anti-DMA**, **input manipulation**, Secure Boot/TPM requirements in other titles; **CFB 27** joined the protected list this year. EA's help page calls Javelin a "PC anti-cheat and anti-tamper solution" [W2]. The kernel component sees process memory, loaded modules, handles and files while an online-capable game runs; a launch with the real Javelin active is exactly the environment where injected DLLs, debuggers and external process handles are visible.

### 6.3 Practical risk by activity

| Activity | EA Javelin/online exposure | ToS/account risk | Save/data risk | Stability/update risk |
|---|---|---|---|---|
| Normal file editing (`save_writer.mjs`) with Madden closed | None | Low by community practice (file is local; still a mod/tool in the UA's broad wording) | Low — existing writer has receipts and invariants; keep backups | Low (schema changes retested each build) |
| MMC modded launch (already in production use: `Mu Base`/`Mu Test`) | Javelin replaced/disabled; game **cannot** play online until original launcher restored and `CryptBase.dll` deleted [W5] | **High by UA §7A/§7C wording** (anti-tamper launcher replacement); community has used it offline for years without reported bans found here | Low for saves if packs unchanged | High — mods refused on builds 3487916 and 3491796 [R7] |
| External read-only memory reader / Cheat Engine read | Needs modded/offline launch to avoid real Javelin; if Javelin launches (vanilla), process access is detectable | High by UA (§7C unauthorized program; even pure reads fall under "intercepts/mines") | None if read-only and no writes | High — offsets/patterns change every build |
| External memory **writer** / trainer | Same as above; offline only | High | **High** — can corrupt the loaded franchise; autosave writes RAM state on exit [R4] | Very high |
| Injected DLL / audio hook | Same; more visible to kernel AC if ever launched with real Javelin | Very high | Very high | Very high |
| Going online after any of the above | Restoring originals removes the modified files, but EA stores offline data and transmits it on reconnect [W31 §9] | Unknown; EA reserves enforcement | n/a | n/a |

**Community facts (not guarantees):** MMC's install guide states mods are offline-only, that online play (including Online Dynasty) is forbidden and will not sign in, and gives restore steps [W5]. Cheat Happens' Madden 27 trainer notes the same for trainers [W8]. Reddit r/Madden modding threads repeat that ban risk exists if done "wrong" (e.g., taking modified files online) and that the mod manager forces offline mode [W33]. **No verified report of an offline-only Madden 27 PC modder being banned was found in this search**, but EA's agreement makes that outcome discretionary, and nothing here should be read as a guarantee.

**Security risk:** all of these tools are unsigned community binaries, commonly distributed through Discord/Patreon, that replace an anti-cheat launcher and/or inject into the game. The MMC/FMT docs themselves note antivirus false positives [W4][W12] and commercial trainers bundle a replacement `EAAntiCheat.GameServiceLauncher.exe` [W8]. Running them is also a malware/supply-chain decision, not only an EA-account decision.

---

## 7. Safe experiment ladder on a throwaway profile / save

**Non-negotiable rules for any memory experiment here:**
- Never on the production franchise (`CAREER-MU*`), the live database, or a save JR cares about. Use a disposable `CAREER-TUNE-*` clone and keep the original hash recorded [R8].
- Use a **separate Windows user profile** (so the desktop, saves folder, and EA session are isolated) and do not sign in to JR's main EA account while any modified launcher is installed. Prefer a fresh throwaway EA account if an EA sign-in is required to launch; never share credentials between experiments and the main account.
- **Offline only.** Never launch a modified game while online services are signed in; never take a modded/trainer/memory session online. When finished, restore the original `EAAntiCheat.GameServiceLauncher.exe`, delete `CryptBase.dll` (MMC's own cleanup guidance [W5][W37]), and verify the game folder against the pre-experiment hashes.
- Before each phase: kill Mod Manager/Madden cleanly, stop the save watcher (`pipeline.watch_save`), snapshot the saves folder (SHA-256 manifest), and record the build (`3491796`) and mod pack.
- Do not use the experiment save for anything Mu's database ingests; keep it out of the watched live flow.
- Every write phase is preceded by a full copy of the save and a verified restore path.

### Phase 0 — zero-game work (today, no PC)
1. **Run the existing `INGAME-RESUMEDATA` slow-sim gate** (from ART_AND_AUDIO_FEASIBILITY B4): one CPU-vs-CPU game at `SPEED: SLOW` with the pilot recorder and `tools/save_write_logger` on the file; check one new play per snap, timing margin, score/clock agreement. This decides whether commentary needs any memory work at all.
2. **Audio mix dry run:** play a recorded game clip, run Kokoro locally (no GPU conflict) or cloud TTS, mix via Voicemeeter/VB-Cable or per-app Windows volume, and measure how ducking and timing sound. No game changes.
3. **Static desk study:** for each Mu field block (ratings, contract, roster move, draft), list what the writer edits and which derived fields exist [R8] — that list is the exact requirement any RAM bridge would have to match.

### Phase 1 — read-only in-memory reconnaissance (offline modded, disposable save)
*Only if JR approves the offline-modded ToS exposure.*
- Launch with the existing MMC offline setup (already used on this PC) into a disposable `CAREER-TUNE-*` clone.
- Snapshot the save, decompress it (same code as the reader) and compute unique byte patterns: a 32-byte sequence from the Player table header/pool, a unique player's full name plus rating sequence, a unique contract or draft-pick pattern.
- In Cheat Engine (or a tiny read-only C# scanner using `ReadProcessMemory` + `VirtualQueryEx`), search `Madden27.exe`'s committed readable memory for those patterns: first **byte arrays** (decompressed database copy hypothesis), then **UTF-16/ASCII names** (object/string hypothesis), then the rating values near matching names.
- Record every hit as `(module, region type, address, build, screen)`. Do **not** write. Reload the franchise, enter/leave Franchise List, open player card, advance a screen; note which addresses survive and which move (indicates heap allocations vs static/global pointers).
- Pass gate: a reproducible, re-findable address or pointer chain whose value changes with the game state and survives a reload. If nothing is found in one day, stop: the ROI for a write bridge is too poor.

### Phase 2 — read-only external C# companion prototype (no injection)
- A .NET console app: `OpenProcess`, `VirtualQueryEx` region walk, safe `ReadProcessMemory` with page-fault handling, pattern/pointer-scan config pinned to build 3491796.
- Test: read a known player's rating/name while in the franchise hub and while in a game; read live score/clock/down during a played game; compare against `INGAME-RESUMEDATA` and the scorebug.
- Measure: scan time, read latency, false-positive rate, address stability across 30 minutes and one reload; behaviour while the game loads a save (avoid reading during transitions or use structured exception handling).
- **If the goal is only commentary:** stop here if the reads are stable enough and the file feed was insufficient; never open a write handle.

### Phase 3 — single-field write proof on a clone (only if Phase 1/2 pass and JR approves the write risk)
- Backup the clone; record SHA-256.
- Pick the least connected visible field first (e.g. one player's `SpeedRating` or a non-derived scalar) and change it in RAM by exactly one step. Check the player card / depth chart updates. Do **not** touch contracts, roster membership, draft or cap.
- Trigger the game's own save path (the same action that normally writes the autosave; confirm via file mtime/`save_write_logger`), exit to Franchise List, copy the resulting autosave, decompress and diff against the pre-experiment save with Mu's reader. Expected diff: exactly the edited field plus the expected derived fields (if any) and metadata. Then reload the save and verify in-game.
- If the game reverts the edit, crashes, or writes an inconsistent file, stop: that is the answer for that field class.
- Only after single scalar success, test one derived/connected field (e.g. rating + OVR/grades/PlayerType dual-write, or a contract year) to see whether the engine recomputes or serialises stale caches. This is where most of the `save_writer` complexity lives [R8].

### Phase 4 — hooking a save function or injecting (not recommended; only with explicit JR sign-off)
- Requires a native C++ DLL (FC Live Editor-style) or debugger: locate the save routine via strings/XREF (`AUTOSAVE`, save path, zlib/FrTk writer), or wrap `WriteFile` to find the write point; test calling/forcing a save while loaded.
- Accept that this is the highest detection/anti-cheat surface and the most fragile across builds. Do not do this on a machine/profile holding anything JR values; never with the real Javelin launcher active.

**Success/fail signals to record:** whether the franchise exists in RAM as flat decompressed tables, objects, or both; whether writes survive a game-driven save; which fields are derived/cached; how long the layout survives a reload/title update. Even a negative result is useful: it closes the "skip the Franchise List" question for this title.

---

## 8. Recommended plan

| Priority | Action | Why |
|---|---|---|
| **P1** | Proceed with the **live commentator on the file feed** (`INGAME-RESUMEDATA` + external TTS + mixer/ducking), after running the existing SLOW-sim latency gate. | It is the only route that needs no new anti-cheat/ToS exposure, already has a decoder [R1], and the repository's V3 plan explicitly says "No memory reading or engine hooks" [R5]. |
| **P2** | Keep **all franchise writes on `save_editor`/`save_writer.mjs`**. Batch writes and accept the ~30 s Franchise List step; no RAM writer in production. | Loaded RAM state is the authority [R4]; a RAM writer would duplicate `save_writer`'s invariant work on a layout that changes each title update [R7][R8]. |
| **P3** | If and only if JR wants the memory question settled, run **Phase 1–2 read-only spike** in a throwaway Windows profile and `CAREER-TUNE-*` clone, offline, with a written stop rule. Publish findings in this doc; no production code. | Cheap, bounded, answers "does Madden 27 keep franchise data in RAM in a findable form" without write risk. |
| **P4** | Treat **Phase 3 write proof** and **Phase 4 hooking** as separate JR decisions after P3 results. If approved, keep them to a clone and never ship a memory writer that is not build-pinned and receipt-verified. | ToS/account/security risk; risk of save corruption; title updates break offsets. |
| **P5** | Do **not** pursue C# in-game injection, Reloaded-II, BepInEx or audio hooking for Madden 27. C# is used only for external tooling/readers; audio is handled outside the game. | MMC/Frosty is data-only [W3][W4]; C# injection has no Frostbite/Madden precedent [W13][W14]; external mixing works [W22]. |
| **P6** | Before any memory work, record the EA/ToS risk decision with JR and keep the offline-only hygiene checklist (§7) in the experiment brief. | EA's UA explicitly treats mods/trainers/memory interception as unauthorized third-party programs and anti-tamper circumvention as license termination [W31]. |

**What to tell JR plainly:** "Another model is right that memory tools *work* on modded offline Madden 27 at the level of generic game values, and there is a real C++ Live Editor for EA's FC games on the same engine and anti-cheat stack. But nobody public has mapped Madden 27's franchise tables or live play feed in memory, and doing it needs the offline-only anti-cheat bypass, is against EA's terms and breaks on title updates. The live commentator doesn't need it: the game already writes a structured play file after every snap. Live save edits via RAM are a research project, not a shortcut I would put on the production franchise."

---

## 9. Open questions for JR
1. Is the live commentator worth a memory spike at all if the `INGAME-RESUMEDATA` slow-sim gate passes?
2. Is JR willing to accept any EA-account/ToS exposure (offline-modded launch) for a read-only reconnaissance, or is this desk research only?
3. If a write proof is ever authorised: which single field class would be worth testing first, and which throwaway save/profile is designated?
4. Should the documentation of the EAAC launcher replacement and `CryptBase.dll` cleanup live in a dedicated runbook before any experiment? (This doc deliberately records the mechanism at the public-documentation level only; no tool or binary is provided.)

---

## 10. What was verified, inferred and not found

- **Verified (public source or repository evidence):** release date/build/anti-cheat name; EA Javelin is kernel anti-cheat/anti-tamper; EA UA clauses; save format and save-editor ecosystem; MMC/Frosty data staging and anti-tamper launcher replacement; EAACDummyStub result table; FC Live Editor capability list; Cheat Engine / Cheat Happens reports of generic memory access on Madden 27; Mu's own RAM boundary proof; `INGAME-RESUMEDATA` decoder; INGAME feed is structured per play on a played game; audio sliders; Voicemeeter; current TTS latency/price figures (approximate, vendor/aggregator-dependent).
- **Inferred/analysis:** likely memory representations of franchise data (flat tables vs objects vs both); how a RAM write would propagate to save; which invariants would break; the relative risk ordering in §6.3.
- **Not found (as of 2026-12-16):** any public Madden 27 (or 25/26) live franchise-memory editor, franchise Cheat Engine table, memory map of franchise tables, in-game save function documentation, C# Frostbite game plugin, Madden 27 audio event hook, or documented offline-only ban cases.

---

## 11. Sources (all web URLs accessed 2026-12-16)

**Repository sources**
- [R1] `PROJECT_SPEC.md` line 162 (`pipeline/ingame_resume.py` description; FBCHUNKS header + Blaze TDF tree; sections PROG/PLRS/EVTS/DRIV/HSTT/HOME/AWAY/SETU).
- [R2] `docs/reference/ART_AND_AUDIO_FEASIBILITY.md` Part B (2026-11-13; live commentary source comparison, latency budget, B4 gate).
- [R3] `docs/reference/ART_AND_AUDIO_FEASIBILITY.md` B1–B5; `docs/reference/LOCAL_VISION_LATENCY.md` (qwen2.5vl:7b 0.49 screen-kind accuracy).
- [R4] `docs/_archive/DYNAMIC_PRESENTATION_MOD_PLAN.md` §1, "Confirmed weekly boundary split (2026-11-02 live save-edit check)"; `DYNAMIC_PRESENTATION_RESEARCH.md` (same evidence).
- [R5] `docs/done/V3_STUDIO_PLAN.md` "Live Color Layer and Game-Day Audio" (2026-10-30 text; "No memory reading or engine hooks: those need the anti-tamper module, work offline only and break with patches"; commentary pre-recorded clips; build order).
- [R6] `docs/reference/PC_HARDWARE.md` (PC spec, WSL2/Windows 11).
- [R7] `docs/reference/MOD_BUILDING.md` ("Re-measured on the 2026-11-24 update" and "2026-12-08 update (3487916 → 3491796)"; MMC v1.1.0.7 in repository docs).
- [R8] `PROJECT_SPEC.md` lines 205–216 (`pc_save_reader.mjs`, `save_writer.mjs`, `roster_integrity.mjs`, `record_edits.mjs`, etc.).
- [R9] `PROJECT_SPEC.md` line 146 (`pipeline/commentary_names.py`); `docs/done/PC_MIGRATION_ARCHIVE.md` "Commentary IDs".
- [R10] `docs/reference/VOICE_EXPERIMENT_KOKORO_2026-11-13.md` (Kokoro CPU timing: 0.18–0.33 s first audio, 5–6× real time).

**Web sources**
- [W1] PCGamingWiki, *Madden NFL 27* (page edited 2026-08-28; release 2026-08-13; EA Javelin middleware; Arxan Anti-Tamper claim; "Contrary to what's indicated on Steam's store page, the game does not appear to use Denuvo"). https://www.pcgamingwiki.com/wiki/Madden_NFL_27
- [W2] EA Help, *Play issues and errors / Madden NFL server status* (no page date shown; "Madden NFL on PC uses EA Javelin anticheat. EA Javelin anticheat is a PC anti-cheat and anti-tamper solution designed to ensure fair play in our games."). https://help.ea.com/en/articles/madden-nfl/madden-nfl-server-status
- [W3] FrostyToolsuite, *FrostyToolsuite* README (repo active 2026-12-12; .NET 8 rewrite, FrostyModSupport, FrostyTypeSdkGenerator "dumped from the games memory"). https://github.com/FrostyToolsuite/FrostyToolsuite ; `FrostyModSupport/FrostyModExecutor.cs` (GenerateMods writes ModData). https://github.com/FrostyToolsuite/FrostyToolsuite/blob/master/FrostyModSupport/FrostyModExecutor.cs
- [W4] FMTDev, *FMT.Madden26Plugin* README (Anti Tamper Module uses MMC anti-tampering module `dpapi.dll` and `EAAntiCheat.exe`; plugin supports Madden 26/27 and CFB 27; FMT/Plugins deployment). https://github.com/FMTDev/FMT.Madden26Plugin
- [W5] bphit4, *MMC-Frosty-Modding-Tools* README (CFB 27 install guide: rename original `EAAntiCheat.GameServiceLauncher.exe`, copy MMC replacement, mods offline only; restore steps). https://github.com/bphit4/MMC-Frosty-Modding-Tools
- [W6] shoushou1106, *EAACDummyStub* README (repo updated 2026-12-07; launch chain; 2026-11-01 test results: Madden NFL 25/26/27 terminate quickly; `-dataPath ModData\Editor` example; Type SDK generation by suspending game and reading memory). https://github.com/shoushou1106/EAACDummyStub
- [W7] Cheat Engine forum, topic 624090, *Madden 27 Playerlock*, post 2026-08-17. https://forum.cheatengine.org/viewtopic.php?t=624090
- [W8] Cheat Happens, *Madden NFL 27 Trainer* message board (options list and launcher-replacement notes; first post 2026-08-11; launch troubleshooting 2026-08-11/12). https://cheathappens.com/show_board2.asp?headID=1009990947&onPage=1&titleID=83249
- [W9] xAranaktu, *FC-26-Live-Editor* README (C++ DLL injects into game process and edits memory in real time; EAAC/Javelin bypass, offline use only; LUA API; repo pushed 2026-08-10). https://github.com/xAranaktu/FC-26-Live-Editor
- [W10] xAranaktu, *FC-27-Live-Editor* repo (pushed 2026-12-10; changelog/version; v27.1.0 on Patreon). https://github.com/xAranaktu/FC-27-Live-Editor
- [W11] xAranaktu GitHub repositories list (FC 24/25/26/27 Live Editors; Madden-NFL-21-Cheat-Table archived 2020). https://github.com/xAranaktu ; https://github.com/xAranaktu/Madden-NFL-21-Cheat-Table
- [W12] FMTDev, *FMT.Releases* README (supported games table: Madden 27 50%, Madden 26 50%, CFB 27 50%, FC 26/27 100%; Defender warning about altering memory within active processes). https://github.com/FMTDev/FMT.Releases
- [W13] BepInEx, *BepInEx* README (Unity Mono, IL2CPP, .NET/XNA/FNA/MonoGame). https://github.com/BepInEx/BepInEx
- [W14] Reloaded-Project, *Reloaded-II* README ("Universal .NET Core Powered Modding Framework for any Native Game X86, X64"; universal DLL injection based mod loader). https://github.com/Reloaded-Project/Reloaded-II
- [W15] EA Help, *How do I install, update, and fix EA Javelin anticheat on PC?* (page says updated "2 weeks ago" as read 2026-12-16; auto-install, troubleshooting). https://help.ea.com/en/articles/platforms/pc-ea-anticheat/
- [W16] EA Forums, *Incorrect Denuvo Anti-Tamper disclosure on the Madden NFL 27 Steam page* (search snippet read 2026-12-16; page returned 403 to direct fetch; says released build has no Denuvo, only EA app activation + EA Javelin). https://forums.ea.com/idea/madden-nfl-27-bug-reports-en/incorrect-denuvo-anti-tamper-disclosure-on-the-madden-nfl-27-steam-page/13692686
- [W17] Steam store page snippet for Madden NFL 27 (read 2026-12-16; lists Denuvo Anti-tamper and kernel anti-cheat; contradicts [W1][W16]). https://store.steampowered.com/app/3940610/EA_SPORTS_Madden_NFL_27
- [W18] bep713, *madden-franchise* README (supported games incl. Madden 27 Full, CFB 27 Full; table/record/table2/table3/empty-record model; repo pushed 2026-11-16). https://github.com/bep713/madden-franchise
- [W19] bep713, *madden-franchise-editor* README (ZLIB unpack, tables, schema `franchise-schemas.ftx` via Frosty, schedule/table editor; repo updated 2026-12-12). https://github.com/bep713/madden-franchise-editor
- [W20] Reddit r/Madden, *Does anybody else mute the commentators on the game* and settings/audio-mix threads (search snippets read 2026-12-16; commentary volume control and audio mix). https://www.reddit.com/r/Madden/comments/1oz4das/does_anybody_else_mute_the_commentators_on_the/
- [W21] YouTube, *Madden 26: How to Adjust Audio Settings (Commentary, Stadium...)* and *These are the BEST audio settings for Madden 27* (titles/descriptions seen in search 2026-12-16). https://www.youtube.com/watch?v=IlLyjMacfGo&vl=en-US ; https://www.youtube.com/watch?v=SGK6Yuz65n4
- [W22] VB-Audio, *Voicemeeter* (version 3.1.3.0, September 2026; virtual audio mixer; VB-CABLE). https://vb-audio.com/Voicemeeter/ ; https://voicemeeter.com/
- [W23] ElevenLabs Docs, *Models* (Eleven Flash v2.5 low-latency, ~75 ms vendor figure). https://elevenlabs.io/docs/overview/models
- [W24] Humanness Index, *ElevenLabs Flash v2.5* (measured 197 ms first audio; $50 / 1M chars; released 2024-12-18) and OpenRouter listing ($40 / 1M chars). https://humannessindex.vapi.ai/models/elevenlabs-flash-v2-5 ; https://openrouter.ai/elevenlabs/eleven-flash-v2.5
- [W25] Forasoft, *Streaming TTS 2026: Kokoro vs ElevenLabs, Cartesia, OpenAI* (Flash v2.5 ~188 ms median). https://forasoft.com/learn/ai-for-video-engineering/articles-ai/streaming-tts-kokoro-elevenlabs-turbo-openai-tts
- [W26] OpenAI, *GPT-4o mini TTS model* docs (pricing token-based). https://platform.openai.com/docs/models/gpt-4o-mini-tts
- [W27] Bifrost pricing page for GPT-4o mini TTS (as of 2026-12-14: $0.60 / 1M input, $10 / 1M output tokens). https://getmaxim.ai/bifrost/llm-cost-calculator/provider/openai/model/gpt-4o-mini-tts
- [W28] Vynaris, *OpenAI TTS Pricing: tts-1, tts-1-hd, gpt-4o-mini-tts* (audio output ~$12 / 1M tokens; ~$0.015/min). https://vynaris.com/blog/openai-tts-pricing
- [W29] `tts-bench` results (Kokoro-82M: 335 ms / 245 ms figures, 13×) and Hugging Face `hexgrad/Kokoro-82M` (Apache-2.0 weights, 82 M). https://github.com/5uck1ess/tts-bench/blob/master/docs/results.md ; https://huggingface.co/hexgrad/Kokoro-82M
- [W30] Crew Chief V4 documentation / RaceData blog (spotter/race engineer reading sim telemetry, synthetic voice; F1 games via UDP, iRacing full support). https://www.racedata.ai/blogposts/crew-chief-iracing-setup-guide ; https://mr_belowski.gitlab.io/CrewChiefV4/index.html
- [W31] Electronic Arts, *User Agreement*, last updated 2026-05-14 (Sections 2, 6, 7A, 7C, 8, 9). https://www.ea.com/legal/user-agreement
- [W32] EA News, *Raising the Bar: A Year of Progress for EA Javelin Anticheat*, 2026-09-10. https://www.ea.com/en/news/ea-javelin-anticheat-2026-update
- [W33] Reddit r/Madden, *Madden On Pc (With Mods)* and *Is it easy to mod the game?* (search snippets read 2026-12-16; mod manager forces offline; account-ban risk statements). https://www.reddit.com/r/Madden/comments/1tbtp68/madden_on_pc_with_mods/ ; https://www.reddit.com/r/Madden/comments/1t6mjdi/is_it_easy_to_mod_the_game/
- [W34] Sinthros, *madden-franchise-utils* README (utilities using `madden-franchise`; `commentaryIdFix`, etc.; repo pushed 2026-11-28). https://github.com/Sinthros/madden-franchise-utils
- [W35] Reddit r/Madden, *Get the Madden 27 franchise mode you deserve with MyFranchiseTool* (search snippet read 2026-12-16; points to MMC Discord). https://www.reddit.com/r/Madden/comments/1x6q9e3/get_the_madden_27_franchise_mode_you_deserve_with/
- [W36] Kingston5390, *madden27-roster-builder* README ("How it works": FBCHUNKS + zlib + TDB2, 3-byte tags, varints, CRC-32/BZIP2 header check; franchise save edits through madden-franchise; writes new files and reads back). https://github.com/Kingston5390/madden27-roster-builder
- [W37] eric-levinson, *cfb27-dynasty-modding* `docs/save-format.md` (verified 2026-07-09: FBCHUNKS header, FrTk DB, 2,269 tables, packed refs, no checksum found, libdeflate writer) and `docs/engine-modding.md` (MMC v1.1.0.0 toolchain: replacement anti-cheat launcher + CryptBase.dll hijacking `BCryptVerifySignature`; offline-only; EBX vs FTC layers). https://github.com/eric-levinson/cfb27-dynasty-modding/blob/main/docs/save-format.md ; https://github.com/eric-levinson/cfb27-dynasty-modding/blob/main/docs/engine-modding.md
- [W38] pookatv, *InitfsTools* README (Frostbite InitFs editor; Console Injector hooks game console, unlocks commands, executes in-game; TODO notes newer 2022+ games; disclaimer re EAAC suspensions). https://github.com/pookatv/InitfsTools
- [W39] FearlessRevolution forum, *Madden NFL 21* table thread (offline save requirement) and *[REQUEST] EA SPORTS College Football 27* thread pages (search snippets read 2026-12-16; skill/coach points 2-byte search). https://fearlessrevolution.com/viewtopic.php?t=13518 ; https://fearlessrevolution.com/viewtopic.php?t=39976

---

## 12. Related runnable briefs (2026-12-18)

- [`SAVE_WRITE_SPIKE_BRIEF.md`](SAVE_WRITE_SPIKE_BRIEF.md) — offline enumeration of Madden 27's autosave trigger surface (code/docs/corpus), the choice among in-RAM object write, repair loop, and timed write (the **repair loop is the production default**), and the clone-only one-field spike brief with the exact `save_writer.mjs` → guarded `league_office.replace_save` path and its Madden-started-mid-run guard.
- [`RESUME_INTRO_TIMING_PROBE_BRIEF.md`](RESUME_INTRO_TIMING_PROBE_BRIEF.md) — the T1 probe brief ready for the moment a network-intro pack is healthy (rebuild/re-enable the old 3468304/3464873 `HudFranchiseNative` opening mods for 3495249, or use a vanilla intro since its identity does not change the timing): poll `INGAME-RESUMEDATA` creation and every write with timestamps, record the pre-game, correlate; the record has no phase field, so the recording is the only clock.
