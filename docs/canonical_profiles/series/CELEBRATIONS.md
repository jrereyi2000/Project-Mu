# Signature celebrations — proposal

**Status:** story-side draft · 2026-12-13 · implementation in saves TBD
**Idea (JR):** every main gets a custom celebration, ideally correlated
with the nickname. Start by picking the celebration so the nickname and
the move reinforce each other; encode them into the saves later.

**Reality check:** we do not yet know whether CFB 27 or Madden 27 exposes a
per-player signature-celebration slot that a save writer can set, and
rookies may not get one. This file records the **story-side choice** now;
the technical spike (which table/field, whether a roster edit or an in-game
unlock is needed) is separate and must not be promised before it is
verified.

## The proposals

| Player | Nickname | Celebration | Trigger | Status |
|---|---|---|---|---|
| **Franklin** | Deuce, KF2 | **Two fingers**, quick (Deuce). No separate move for KF2 — the initials and the number are the brand. | after a touchdown | proposed |
| **Davis** | Six | Holds up six fingers (three and three) and taps his chest once. Alternate: mimes rolling dice and flashes six. | after a touchdown, from 2030 | planned (gated with the nickname) |
| **Crawford** | Apollo (primary), King George (fan secondary) | **No celebration at first.** After the sports writer's Apollo/archery article, he adopts **the Archer**: draw an imaginary bow, release, follow through. Asked about it, he says only "happy coincidence." **The crown** is reserved for the night he accepts King George (MVP + Super Bowl in one season). | after a touchdown, from the Apollo era; the crown only on that night | proposed |

## Notes

- **Franklin's** is the least showy and the most collective: two fingers
  is the prompt for the stadium's long "Deeeeuuuuce" — the Deuce McBride
  at MSG model — so the move belongs to the crowd as much as to him. It
  is not a conversational name and has no alternate move.
- **Davis's** is the most theatrical because he is: six fingers is simple
  enough for a crowd to copy, and the dice-roll alternate fits the gamer
  in him. It waits until the number change and the scoring run that earn
  the name.
- **Crawford's** is an adoption, not an origin: he has no celebration
  until the Apollo article, then he leans into the public's archer reading
  with the bow move. The boxing origin stays private; "happy coincidence"
  is the only answer he gives. The crown waits for the night he accepts
  King George.
- **Story use:** a celebration can be born on the page (a player invents
  it, teammates copy it, a fan account clips it) and then become the
  nickname's visual. The phone feed can carry the clip; the chapter can
  show the first time.
- **Encoding:** if a save-writer slot exists, the college save gets
  Franklin's first; the pro save gets Davis's and Crawford's when they
  arrive. Until verified, the celebrations live in the story, not the
  save.

## Can it be done in the game? — CLOSED (infeasible)

**Decision (JR, 2026-12-13): custom player-specific signatures cannot be
assigned this way. The path is closed.**

The evidence: `PLYR_CELEBRATION` is the only celebration field in the
save schema, and it is a **generic** celebration ID shared across dozens
of players (83 by 94 players, 87 by 111, 85 by 185). There is no
`SignatureCelebration` or `CelebrationId` field on the Player record and no
celebration table in the save; the signature system is player-asset/code
side. A save edit can change a player's generic celebration, not give a
custom player Caleb Williams' Iceman.

**What this means for the series:** the celebrations stay **story-side**.
They are described in the chapters and the phone; the game shows a generic
celebration (or the default) and that is accepted. No encoding project, no
asset-swap experiment, no promise of a signature in the save. The full
game list is in [`MADDEN_27_CELEBRATIONS.md`](MADDEN_27_CELEBRATIONS.md)
for reference only.

**No generic assignment either (JR, 2026-12-13).** Every player stays on
the default; the celebrations are story-only. The closest generics (2 Fly,
Point At Fans, Swing For The Fences) are recorded here for reference but
are not written to any save.

### Reopened question (2026-12-17, desk check): is the resolver data or code?

JR's 2026-12-13 close is kept as history and is **not overturned**. The
only reopened question was whether `SignatureCelebrationController` and the
signature assignment are data or code. Answer: **code — a compiled table in
`Madden27.exe` over data-side EBX assets.**

- `SignatureCelebrationController` appears only as an exe string in the
  postplay game-state block (file offset `0xA0D7770`); it is not an EBX
  asset name or type (absent from the 2,259,994-name asset index and the
  MMC typeinfo cache).
- Player to signature is a 339-row, 16-byte struct array in `Madden27.exe`
  `.rdata` (file offset `0xAB09A40`, RVA `0xAB0A840`, VA `0x14AB0A840`):
  `{const char* PLYR_ASSETNAME, uint32_t SignatureStyleEnum, uint32_t pad}`.
  It is keyed by the **exact `PLYR_ASSETNAME` string** (the
  LastFirst_pgid player asset name), not by a numeric player id or a
  first/last name: row 318 `WilliamsCaleb_14500` -> 310
  `SIGNATURESTYLEENUM_CALEBWILLIAMS`; row 335 `sandersShedeur_14770` ->
  327 `SHEDEURSANDERS`; row 186 `MahomesIIPatrick_12635` -> 189
  `PATRICKMAHOMES`; row 240 `JacksonLamar_13092` -> 244 `LAMARJACKSON`;
  row 338 `HunterTravis_15101` -> 330 `TRAVISHUNTER`. The table has 336
  unique asset-name keys (three strings appear twice: `WinstonJameis_19982`,
  `PetersonPatrick_10743`, `MurrayKyler_20430`) mapping onto the 332-entry
  `SignatureStyleEnum` (whose member names are also exe strings). The enum
  is also an EBX asset `antifreeze/Shared/Utility/Enumeration/SignatureStyleEnum`,
  with `antifreeze/Shared/Utility/GameStates/SignatureStyleEnumGS`; the exe
  data-interface block lists `PlayerAttributeData` fields
  `AttributeCelebration`, `SignatureStyle`, `SignatureStyleEnumAsset`,
  `CustomCelebLocoId` and `RealPlayerId`.
- The animation side is data: player-named EBX graphs (`SequenceContainerAsset`,
  `ClipControllerAsset`, `ChooserControllerAsset`, `ContextDatabaseAsset`,
  `ProxyBankAsset`, `ScenarioControllerAsset`) plus RES payloads (type
  `0x4088BF7E`), not movies. Caleb's set, for example:
  `antifreeze/Shared/PostPlay/Celebration/PostPlay_TD_Sig_Celeb_CWilliams_1man0.seq`
  and `..._V1__P01`;
  `antifreeze/Shared/Signature/PP_TC_Solo_CalebWilliams_Sig_DB`;
  `antifreeze/Shared/Unsorted/CWilliams_PlayerSpecific_TD_Celeb_Random_Chooser`;
  `antifreeze/Shared/Signature/CalebWilliams` and
  `Antifreeze/Shared/Signature/ProxyBankDSub/CalebWilliams/CalebWilliams`;
  `antifreeze/Shared/PostPlay/SoloCelebrations/...CalebIceMan...`;
  `antifreeze/Shared/FaceAnimation/FaceLibrary/Signature/Face_MAD27_CalebWilliams_Iceman_Celebration`.
  Other players follow the same per-player naming (e.g. `ShedeurSanders`,
  `ARodgers`, `JonathanTaylor`). Siblings beside the controller string in
  the exe's postplay block are `PlayerSpecificCelebration`,
  `PlayerSpecificLocomotion`, `ButtonComboCelebrationChooser` and the
  `PostplayUserCelebData` / `CelebrationSelection*` structures.
- Save side re-check (all 1,931 tables and their schema attributes, plus the
  Player record's 389 schema attributes and 3,325 live rows): `Player` has
  `PLYR_CELEBRATION` (int 0-127, 100 distinct values; 85:185, 80:185,
  75:173, 83:94, 87:111 confirm the generic-ID finding), `PLYR_STYLE`
  (`PlayerStyle`: Normal / SidearmPassing / LowRunning; all 3,325 live rows
  are Normal), and `PLYR_QBSTYLE` (`QBStyle`, QB throwing motion — a real
  per-player save field such as `BasedonCalebWilliams`, but not a
  celebration). There is no `SignatureStyle`, `SignatureCelebration`,
  `CelebrationId` or `CustomCelebLocoId` column and no controller state
  table. `ActiveSignatureData` / `SignatureManager` are X-Factor and
  Gamebreaker abilities; `PersonaNegotiationCelebration` is contract
  negotiation UI.

**Routes for a new player (the answer, not a plan):**
- (a) Asset + table row by mod: **no** — the mapping table is in the exe,
  not a data asset; an `.fbmod` can replace or add EBX/RES files but cannot
  add a row to the exe table.
- (b) Save write: **no** for a custom player's own signature — the save has
  no signature column; `PLYR_CELEBRATION` changes only the generic
  celebration and `PLYR_QBSTYLE` only QB throwing motion. Rewriting a
  player's `PLYR_ASSETNAME` to a donor's value (e.g. `WilliamsCaleb_14500`)
  would hit the donor's table row and bring the donor's signature **and**
  the donor's player asset/head, not a custom player's own signature.
- (c) Exe patch: **yes, the only route for a new `PLYR_ASSETNAME`** — patch
  a table row (or point a row's key at the custom player's `PLYR_ASSETNAME`)
  to an existing `SignatureStyleEnum` value; a brand-new animation also needs
  new EBX/RES assets. It is pinned to this build (`3495249`), breaks on every
  title update/build change, and sits outside the `.fbmod` mod path.
- (d) Nothing short of EA: **no** — an exe patch is technically possible,
  but it is unsupported by both save and mod routes.

**Cheapest route and where it belongs:** for an *existing* signature on a
custom player, the cheapest is the exe table patch (code/patch work); it
does not belong with asset/mod work or save work. A *new* signature animation
(Franklin's two fingers, Davis's six, Crawford's archer) adds asset authoring
plus the same exe mapping problem; the closest existing generics (2 Fly,
Point At Fans, Swing For The Fences) remain reference only. JR's 2026-12-13
decision stands: the save path is closed, the celebrations stay story-side,
and no generic assignment is written to any save. Pending only: field-level
EBX readback of `PlayerSpecificCelebration`, the `CWilliams` chooser and
`PlayerAttributeData` through the PC harness (the `pc:pc1` lease belongs to
another session and was not taken).

## Open questions for JR

- Franklin is settled: Deuce and KF2, two fingers (no separate KF2 move).
- Crawford is settled: Apollo, King George, GC10; no celebration until
  the Apollo article, then the Archer; number 10. The USC teammate who
  coins Apollo is left to the weekly timeline.
- Whether Davis's dice-roll alternate or the six-finger tap is the one.
- None. The celebrations are story-only; no save assignment.
