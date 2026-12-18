# First-down celebrations in Madden 27 — resolution, gate, and repointing

**Status:** desk/read-only reference · 2026-12-18 · installed build `3495249`
**Scope:** why player-specific `_BC_SIG_FIRSTDOWNCELEB_*` assets never fire,
what maps a player to one, what gates the first-down branch, whether the
generic sequences play, and whether a fresh player can be given one.
**Method:** read-only strings/bytes scan of
`/mnt/c/Program Files/EA Games/Madden NFL 27/Madden27.exe`, read-only
`ebx-dump` calls through `tools/mod_builder/harness.py` against the vanilla
Data/cache (`ebx-dump` opens no game, needs no PC lease, and writes only
JSON under `/tmp/opencode`), and queries against the rebuilt asset index at
`data/mod_builds/_index/madden27_assets.sqlite`. No Madden launch, no save
or database writes, no PC lease.

**Short answers**

1. **Resolution:** Madden 27 has **no live player-to-first-down resolver**.
   The first-down branch is picked by celebration type and play context
   (ball carrier, ball hand, play result, yards range, facing angle), not by
   player asset name, player id, or asset suffix. The named first-down clips
   are legacy M20/M23-era assets left in the bundles; no live database
   references them.
2. **Gate:** The only live first-down branch lives in the post-play
   **User celebration** chooser (`User_Celebration_DB` →
   `M23_Celerbration_FirstDown.cdb`). For an ordinary player it requires a
   human-controlled celebration trigger (`Is_HumanControlled[BGS]` default
   false, `Postplay_TriggerCelebration` default false,
   `PostPlay_UserCelebrationIsPossible` default false). A separate star-solo
   state path can accept `FIRSTDOWN` and shares that same database, but only
   selects generic clips. There is no mode, quarter, breakaway, presentation,
   or settings switch in the first-down data; the stop is the missing player
   resolver plus the user/star post-play chooser gate.
3. **Generic sequences:** The generic first-down sequences **are wired** in
   the live data (`User_Celebration_DB` → `M23_Celerbration_FirstDown.cdb` →
   24 generic PTM matches → generic `M23_PostPlay_*FirstDown*` clips). They
   are stopped from firing in a watched CPU-vs-CPU game by the **same**
   post-play celebration gate, not by a different legacy flag.
4. **Repointing:** Because there is no name/id/suffix resolver, no name change,
   save field, or simple MMC Editor animation swap can point a player (and
   certainly not a freshly generated player) at one of the named clips. An
   MMC mod can replace the **shared** generic first-down clip for everyone
   (when the branch fires); it cannot assign a specific named clip to one
   player without adding new data wiring that does not exist here. A save
   write cannot do it. An exe patch would have to add new lookup logic (there
   is no table row to repoint) and is build-pinned.
5. **Verdict:** Treat first-down signature celebrations as legacy/dead data
   in Madden 27, not a feature a custom player can be given. It is not worth
   pursuing ahead of score-signature work, which has a real resolver
   (`PLYR_ASSETNAME` → `SignatureStyleEnum` + per-player `Sig_DB`/ProxyBank
   assets). Any exe patch breaks on the next title update; any mod/CDB edit
   breaks if EA replaces the shared firstdown/user-celebration assets in a
   title update.

---

## 1. What actually exists (and a correction to the first EXE scan)

The first scan's "13 named assets `_BC_SIG_FIRSTDOWNCELEB_<PLAYER>_V`" are
almost entirely **audio callout names** in the exe string table. The exe
contains 23 case-insensitive `FIRSTDOWNCELEB` strings, all prefixed
`AUDIOGENERIC_SEQ_POSTPLAY_20_BC_SIG_FIRSTDOWNCELEB_...`, covering 11
surnames: Antonio Brown, A.J. Green, DeAndre Hopkins, Julio Jones, Rob
Gronkowski, Jarvis Landry, Jimmy Graham, Larry Fitzgerald, Michael Thomas,
Odell Beckham Jr and Travis Kelce. Several have `_GROUND_` variants.
There is no visual asset name, format string or table in the exe for these;
the exe strings are the audio wrapper names. The visual assets use a
different naming convention and live in the asset index (`ebx` + `res`):

- **19 body ClipControllerAssets and their 19 SequenceContainerAssets** under
  `antifreeze/Shared/PTM/Postplay/Signature/`, named
  `Postplay_20_BC_Sig_FirstDownCeleb_<Player>_vN__P01` and
  `SEQ_Postplay_20_BC_Sig_FirstDownCeleb_<Player>_vN__P01`.
  Eleven players:
  - Alvin Kamara (`v1`), Christian McCaffrey (`v1`), Ezekiel Elliott (`v1`)
  - A.J. Green (`v1`)
  - Antonio Brown (`v1`–`v3`)
  - Jarvis Landry (`v1`–`v2`), Jimmy Graham (`v1`–`v2`)
  - Michael Thomas (`v1`)
  - Odell Beckham Jr (`v1`–`v2`)
  - Rob Gronkowski (`v1`, `v3`)
  - Travis Kelce (`v1`–`v3`)
- **3 old face clips** `Face_PostPlay(play)_20_BC_Sig_FirstDownCeleb_*`
  (Alvin Kamara, Christian McCaffrey, Travis Kelce).
- **Newer-generation leftovers:** 11 face clips
  `Face_Postplay_23_BC_Sig_FirstDownCeleb_*` covering Joe Mixon, Alvin
  Kamara, Davante Adams, Darren Waller and Justin Jefferson;
  `Face_Postplay_M25_FirstDown_Celebration_CMC_UnderNose__P01`; and one
  M25 body clip
  `antifreeze/Shared/PostPlay/Postplay_M25_FirstDown_Celebration_CMC_UnderNose__P01`.
- The names DeAndre Hopkins, Julio Jones and Larry Fitzgerald exist only as
  audio callout names; there are no visual first-down body clips for them.
  Conversely Alvin Kamara, Christian McCaffrey and Ezekiel Elliott have
  visual clips but no matching `...FIRSTDOWNCELEB...` audio string.

The generic names from the scan
(`FIRSTDOWN_CELEB_JOG__SEQUENCE_`, `FIRSTDOWN_CELEB_SHAKE_BALL__SEQUENCE_`,
`FIRSTDOWN_CELEB_SIGNAL_CLAP__SEQUENCE_`, `FIRSTDOWN_CELEB__SEQUENCE_`,
`FIRSTDOWN_CELEB_SIGNAL_V`) are likewise exe audio names
(`AUDIOGENERIC_...`) and old/visual counterparts under
`antifreeze/Shared/PTM/Postplay/`, `antifreeze/Shared/PostPlay/Reaction/`
etc. The live Madden 23+ generic branch uses different names; see §3.

## 2. Task 1 — the resolution: what maps a player to a first-down asset?

**There is no mapping in Madden 27.** The live branch does not consume player
identity at all.

The chain from the post-play celebration database:

1. `antifreeze/Shared/PostPlay/Celebration/User_Celebration_DB`
   (`ContextDatabaseAsset`) is the post-play solo-celebration chooser. Its
   fields are `IAmTheBallCarrier`, `PlayResult_EGS_First_Down`,
   `Postplay_CelebrationType`, `PostPlay_UsedSignatureCelebration`.
   Its asset list contains ten assets, including:

   | index | asset |
   |---|---|
   | 6 | `antifreeze/Shared/PostPlay/Reaction/M23_Celerbration_FirstDown.cdb` |
   | 7 | `antifreeze/Shared/PostPlay/Celebration/PlayerSpecificCelebration` (signature proxy) |
   | 0–5, 9 | `UserTDCelebration_Flex/Dance/SpikeBall/Taunt_NonBC/Taunt_BC` and `Custom` `.ptmMC` |
   | 8 | `antifreeze/Shared/Team/TeamPlayerButtonComboCelebProxyAsset` |

   The `Postplay_CelebrationType` value for first down is the enumeration
   item `Postplay_CelebrationType_EGS_FirstDown`, `ItemValue = 8`
   (`POSTPLAY_CELEBRATIONTYPEENUM_FIRSTDOWN`). There is also a
   `PlayResult_EGS_First_Down` bool field.
2. That first-down asset is
   `antifreeze/Shared/PostPlay/Reaction/M23_Celerbration_FirstDown.cdb`
   (note EA's spelling "Celerbration"). Its fields are only:
   - `Ball_Carrier` (bool)
   - `BallHand` (left/right enum)
   - `PlayResult` (play-result enum; first-down)
   - `Yards_Gained` (range field, default span `-99..109`)
   - `FacingDiffToScoringEndzoneAngle` (angle, default `-π..π`)
   There is **no player-name, player-asset-name, player-id, team-id, or
   `SignatureStyleEnumGS` field** in this database.
3. Its 24 entries resolve to 24 generic PTM matches under
   `antifreeze/Shared/PTM/Postplay/Celebrations/`:
   `M23_BC_FirstDown_Ball_LeftHand_D1..D8_PTM_Match`,
   `M23_BC_FirstDown_Ball_RightHand_D1..D8_PTM_Match` (16 ball-carrier
   entries), and `M23_NonBC_FirstDown_D1..D8_PTM_Match` variants (8
   non-ball-carrier entries).
4. A sampled PTM match chain is entirely generic:
   `M23_BC_FirstDown_Ball_LeftHand_D1_PTM_Match` →
   `M23_BC_FirstDown_Ball_LeftHand_D1_PTMDB` →
   `_AF/149350A0-4921-B618/_def` (MotionClip) →
   `antifreeze/Shared/PTM/Postplay/M23_PostPlay_BC_Left_FirstDown_Jog_D1_v01.SEQ`
   → `antifreeze/Shared/PostPlay/Reaction/PostPlay_FirstDown_BC_Left_Jog_D1_v01__P01`.
   A sampled non-BC match (`M23_NonBC_FirstDown_D7_Left_PTMDB`) resolves to
   `antifreeze/Shared/PTM/Postplay/PostPlay_NonBC_15_FirstDown_PointD3_Var1_(Sequence)`.
   None of these paths touches the named `FirstDownCeleb` assets.

The per-player signature assets are a **separate** path and cover **touchdown**
signatures only:

- `antifreeze/Shared/Signature/<Player>_Sig_DB` is a
  `ContextDatabaseAsset` keyed by `IAmTheBallCarrier[BGS]` (and
  `BallHand_EGS` for a few) that points to a
  `<Player>_PlayerSpecific_TD_Celeb_Random_Chooser`, which points to
  `PostPlay_TD_Sig_Celeb_<Player>_...seq` files.
- I dumped six of them — `AlvinKamara_Sig_DB`,
  `ChristianMcCaffrey_Sig_DB`, `TravisKelce_Sig_DB`,
  `MichaelThomas_Sig_DB`, `RobGronkowski_Sig_DB`,
  `EzekielElliott_Sig_DB` — and all six reference only TD choosers or
  `PP_TC_Solo_*` touchdown sequences. None references a
  `FirstDownCeleb` clip.
- The only player-identity key in the celebration system is the exe's
  339-row `.rdata` table `{const char* PLYR_ASSETNAME, uint32_t
  SignatureStyleEnum, uint32_t pad}` (recorded in `CELEBRATIONS.md`), which
  sets `SignatureStyleEnumGS` for the TD signature path. The first-down CDB
  does not reference `SignatureStyleEnumGS`; `IsSigPlayer.bge` only tests
  that enum for preplay/signature logic, not to choose a first-down asset.

**Answer to Task 1:** neither exact name string, id list, nor asset-suffix
lookup maps a player to a first-down asset in Madden 27. The named
`FirstDownCeleb` clips have no live resolver; they are legacy/orphaned data.
Players who happen to share a legacy name (Kamara, McCaffrey, Kelce, etc.)
do not match anything because the first-down branch never asks who the
player is.

## 3. Task 2 — the gate

### Where the branch sits

The post-play stateflow (`[InGame]_PP_TopLevel_SF` / `PostPlay_Celebration`
/ `PostPlay_Celebration_Chooser`) exposes solo celebrations through
`PostPlay_StarPlayer_Solo_Celebrations` and the user-celebration flow
`UserCeleb_FromTrigger` → `Transition_UserCeleb_FromTrigger_to_PostPlay_Celebration_Chooser`.
`antifreeze/Shared/PTM/User_Celebration_DB_GateNode` wraps
`User_Celebration_DB`.

Inputs/defaults that gate entry:

| asset | type | default | role |
|---|---|---|---|
| `antifreeze/Shared/Utility/GameStates/Is_HumanControlled[BGS]` | BoolAsset | `false` | human-control check in user-celebration stateflow |
| `antifreeze/Shared/Utility/GameStates/Postplay_TriggerCelebration` | BoolAsset | `false` | celebration input trigger |
| `antifreeze/Shared/Utility/GameStates/PostPlay_UserCelebrationIsPossible` | BoolAsset | `false` | user-celebration availability |
| `antifreeze/Shared/Utility/GameStates/Postplay_UserCelebrationTime` | FloatAsset | — | celebration window timer |
| `antifreeze/Shared/Utility/DataInterface/PostplayUserCelebData` | data interface | — | binds `CelebrationType`, `TriggerCelebration`, `SignatureCelebrationController` (`PlayerSpecificCelebration`), `IsInSoloCelebration`, timers, button-combo chooser |
| `antifreeze/Shared/Utility/GameStates/M27_Prototype_IsEnabled_BGS` | BoolAsset | `false` | referenced by `PostplayUserCelebData`; not a first-down-specific flag |

The first-down branch is selected inside `User_Celebration_DB` by
`Postplay_CelebrationType` (FIRSTDOWN item value 8) / the first-down play
result; the asset table is the generic `M23_Celerbration_FirstDown.cdb`
above.

### Conditions actually on the first-down branch

- **User vs CPU / mode:** `User_Solo_Celebrations` and
  `UserCeleb_FromTrigger` require `Is_HumanControlled[BGS]` and a celebration
  trigger (`Postplay_TriggerCelebration` / `PostPlay_UserCelebrationIsPossible`).
  A fully CPU league with no user team satisfies neither; there is no
  human-controlled player.
- **Star-player solo path:** a separate state branch,
  `Postplay_StarPlayer_Solo_Celebrations`, also reaches
  `User_Celebration_DB_GateNode`. It is entered from `Postplay_Loco` with
  `PostPlay_Is_StarPlayer`,
  `antifreeze/Shared/PostPlay/Star_Player_Accepted_Celeb_Types.bge` (it
  accepts `Dance`, `Flex`, `Spike`, `Swagger` **and `FirstDown`**) and
  `OneOffWalk_CW_or_Decel.bge`. There is also
  `antifreeze/Shared/PostPlay/StarPlayer_Celebrating_FD.bge`, which tests
  `PostPlay_Is_StarPlayer` and the positive play situation
  `First_Down | Third_Down_Completion | Fourth_Down_Completion`. This path
  still uses the same `User_Celebration_DB` rows, so it can only reach the
  **generic** first-down clips, never a player-named one.
- **Player-side row data:** `M23_Celerbration_FirstDown.cdb` has only ball
  carrier, ball hand, play result, a yards range (`-99..109` default span)
  and facing-angle sectors D1–D8. There is **no breakaway threshold, mode
  flag, quarter filter, presentation flag, settings entry, or legacy/disabled
  flag**. The 24 entries are the BC left/right-hand × D1–D8 and non-BC D1–D8
  matrix. Yards gained is a range field, but the rows do not encode a
  breakaway-only rule; breakaway locomotion celebrations are a separate
  `BC_Celebrate_Loco` / `BC_Celeb_Loco` stateflow path.
- **Runtime code:** `Postplay_CelebrationType` is set at runtime (the exe
  carries `FUNCTIONKEY_GETUSERCELEBRATIONTYPE`,
  `FUNCTIONKEY_ISUSERCELEBRATIONPOSSIBLE`,
  `FUNCTIONKEY_GETCELEBRATIONDECISIONMADE` and
  `POSTPLAY_CELEBRATION_FIRST_DOWN` / `POSTPLAY_CELEBRATION_SIGNATURE`
  enum strings). Static data alone does not show `Postplay_CelebrationType`
  being set to FIRSTDOWN for ordinary CPU players; the user-triggered route
  explicitly does.

**Plainly:** the named per-player first-down feature is **not matched because
no resolver exists** (it is not merely that current players lack an asset —
even the legacy players who have one never match). The generic first-down
branch is **live data but gated on the post-play user/star solo celebration
chooser**; for ordinary players in a watched CPU-vs-CPU game it is gated on
human control/celebration input that the game never satisfies. A CPU star
player has the star-solo path and the `FirstDown` accepted-type/positive-
situation expressions, so if the game sets `Postplay_CelebrationType` to
FIRSTDOWN there, only the **generic** first-down clip can play. No mode,
quarter, presentation or settings flag stops it; it is the missing
player-to-asset resolver and the user/star post-play gate.

## 4. Task 3 — do the generic `FIRSTDOWN_CELEB_*` sequences ever play?

**Yes, the live generic branch is wired, and the same gate limits it.**

- The generic assets referenced by the live first-down branch are the
  `M23_PostPlay_*FirstDown*` / `PostPlay_FirstDown_*` sequences and clips
  reached through `M23_Celerbration_FirstDown.cdb` (verified above). They are
  distinct from the dead, player-named `Postplay_20_BC_Sig_FirstDownCeleb_*`
  clips.
- Because the branch is the `FIRSTDOWN` row of `User_Celebration_DB`, it
  reaches those generic clips only in the same post-play solo celebration
  state as §3: user-celebration path requires `Is_HumanControlled[BGS]` and
  the trigger; star-solo path requires `PostPlay_Is_StarPlayer`, accepted
  celebration type, and the post-play state. In a watched CPU-vs-CPU game
  ordinary players never enter the user path, so the generic clips do not
  fire for them; they are stopped by the **same** gate, not a separate
  legacy flag.
- There are also separate non-celebration first-down reactions in the data,
  e.g. `PostPlay_FirstDown_Reaction_V01_ScenarioController` →
  `PostPlay_FirstDown_Reaction_V01` and
  `M23_Postplay_Reaction_FirstDownSignal_v01__P01`. Those are reaction
  animations, not the `User_Celebration_DB` first-down celebration branch;
  they do not change the player-mapping answer. A live CPU-game observation
  would be needed to measure whether/when the separate reaction scenario
  triggers (none was run here: desk-only, no PC launch).

## 5. Task 4 — repointing a player (including a freshly generated player)

The question presupposes a name- or suffix-based resolver; the evidence says
there is no such resolver in Madden 27. Per route:

| route | can a player be pointed at an existing named first-down asset? |
|---|---|
| **MMC Editor / `.fbmod` asset swap** | **Not per player.** No live asset reads the player to choose a first-down clip, so swapping in `Postplay_20_BC_Sig_FirstDownCeleb_<X>_v1__P01` does not bind it to X. You can replace the **shared generic** first-down clip (e.g. the D1–D8 generic sequence(s)) and every player who reaches the FIRSTDOWN branch would show the replacement; that is a global look, not a player assignment. Making a per-player first-down mapping would require authoring new data wiring (for example extending `M23_Celerbration_FirstDown.cdb` / `User_Celebration_DB` with a player/signature-style field and new rows, or a new per-player chooser); that is not an existing mechanism and was not tested live. Also MMC's writer is build-specific and some EBX writer paths are blocked, so a new CDB graph is not a simple asset swap. |
| **Save write — name field** | **No.** Changing `PLYR_ASSETNAME`, `first_name`/`last_name`, or any name field does not affect the first-down branch; it never reads a name. |
| **Save write — celebration field** | **No.** The only celebration integer on Player is `PLYR_CELEBRATION`, a generic celebration ID (shared across dozens of players; documented in `CELEBRATIONS.md` / `MADDEN_27_CELEBRATIONS.md`). It is not a first-down-signature slot and is not read by `M23_Celerbration_FirstDown.cdb`. `PLYR_STYLE` is PlayerStyle and `PLYR_QBSTYLE` is throwing motion; neither is a first-down celebration field. No save column or controller table maps a player to a first-down asset. |
| **Exe patch** | **No simple row patch exists.** For TD signatures there is a 339-row exe `.rdata` table keyed by exact `PLYR_ASSETNAME` that could be patched to a `SignatureStyleEnum`. For first down there is no corresponding player table in the inspected data or strings; giving a new player a named first-down clip would require adding lookup logic/state (not editing a row). That is build-pinned to `3495249`, outside the `.fbmod` path, and breaks on every title update. |
| **Nothing short of EA** | **Yes, for a freshly generated player.** A created rookie is not in the exe `PLYR_ASSETNAME` signature table and has no first-down mapping; no supported route gives him a first-down celebration. The only mod-level option is the shared generic animation replacement above, which is not player-specific. |

## 6. Task 5 — verdict for JR; title-update risk; priority

**Verdict.** First-down signature celebrations are **legacy leftover content**
in Madden 27, not a live custom-celebration system. The named clips exist for
11 legacy-era players (plus newer face/M25 fragments), but no live
database maps a player to them. The live first-down branch is the generic
`M23_Celerbration_FirstDown.cdb` selected from `User_Celebration_DB` inside
the post-play user/star solo-celebration chooser; in Project Mu's fully CPU
watched games it is gated on human-control/celebration input for ordinary
players, and even the star-solo path can only play the generic clip. A
freshly generated player cannot be given a first-down celebration by mod
asset swap, save write, name change, or simple exe table patch.

**What breaks on a title update.** Any exe patch is pinned to build
`3495249` and breaks immediately. A mod that edits or replaces the shared
`User_Celebration_DB`, `M23_Celerbration_FirstDown.cdb`, its PTM
matches/PTMDBs, or the generic `M23_PostPlay_*FirstDown*` sequences breaks if
EA repackages or renames those assets; asset index names/paths must be
rechecked after every patch. The old player-named clips themselves are also
liable to be dropped or renamed because nothing references them.

**Priority.** Not worth pursuing next to score-signature work. Score
signatures have a real, understood resolver (the 339-row `PLYR_ASSETNAME` →
`SignatureStyleEnum` table plus per-player `Sig_DB`/ProxyBank/chooser assets),
even though adding a new player still requires a build-pinned exe patch and
new assets. First-down celebrations offer no per-player hook in M27; the only
mod-only result would be one shared generic clip for all players, and a
per-player solution would be new data/code work with no existing route. Keep
first-down celebrations in the story-side/phone layer unless JR specifically
wants a single shared generic clip swapped by mod for visual flavour.

## Sources and checked assets

- Installed `Madden27.exe` (`/mnt/c/Program Files/EA Games/Madden NFL 27/Madden27.exe`),
  build `3495249`: ASCII/UTF-16 strings scan; `FIRSTDOWNCELEB` audio names,
  `SignatureStyleEnum`, `FUNCTIONKEY_*` celebration keys.
- Asset index `data/mod_builds/_index/madden27_assets.sqlite` (2,259,994 names):
  queries for `FirstDownCeleb`, `FirstDown`, `Signature`, `PTM`, `Context`.
- Read-only `MmcHarness ebx-dump` dumps in `/tmp/opencode/fd_*.json`, notably
  `fd_cdb_user_celeb.json`, `fd_cdb_m23_firstdown.json`,
  `fd_ptmdb_bc_d1.json`, `fd_ptmdb_sig_d7.json`,
  `fd_def_B51C.json`, `fd_sf_userceleb_trigger.json`,
  `fd_sf_usersolo.json`, `fd_bge_issig.json`,
  `fd_bge_isplayerposs.json`, `fd_bge_shouldwait.json`,
  `fd_sc_firstdownreaction.json`, the `fd_sdb_*` signature dumps and
  `fd_ch_*` chooser dumps.
- Cross-reference: `docs/canonical_profiles/series/CELEBRATIONS.md` and
  `MADDEN_27_CELEBRATIONS.md` (signature resolver and save-field record);
  the pointer sentence there is recorded separately if committed cleanly.

**PROJECT_SPEC:** no change — the spec does not describe celebration
reference docs.

**Note:** `docs/canonical_profiles/series/MADDEN_27_CELEBRATIONS.md` had no
other uncommitted hunks when this doc was written; the short pointer sentence
at the end of its reopened-check section was committed in the same change via
`tools.commit_paths --include-range` (lines 147–152), leaving the existing
content untouched.
