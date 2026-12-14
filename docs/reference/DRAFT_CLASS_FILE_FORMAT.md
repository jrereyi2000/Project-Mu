# The CFB 27 draft class file — what is measured, what is open

First read of `data/draft/classes/CAREERDRAFT-CFB2027` (2,673,650 bytes), 2026-12-14. Enough to say the
classes are readable offline; **not** enough to run the shape gate on them yet, because the rating block's
order is not established. Everything under "measured" was checked against the bytes; everything under
"open" is a question a reader has to answer before anyone claims a class "fits".

## Measured

- **Container.** `FBCHUNKS` magic, then `01 00`, a little-endian length, and the build string
  `Madden-27-RL1-9074430` — the same container family as a franchise save (`CAREER-MUBASE` is
  `FBCHUNKS … Madden-27-RL5-9269048`), but the class payload is **plain JSON**, not deflated.
- **450 prospects.** The bytes contain 450 `"genericHeadName"` occurrences, and the game's own import
  banner said **`Importing 450 players`**. That is the number the manifest's `prospects` field wants.
- **Per-prospect records.** Each record begins with a JSON appearance blob — `genericHeadName` (e.g.
  `gen_7_M_G_004`), sometimes `bodyType` (`Muscular`, `Heavy`), and two `loadouts` of gear asset names
  (`GearFaceMask_SpeedflexRobotJagged`, `GearFootwear_shoe_low_NikeVaporSpeed3`, …) — then zero padding, then
  a small data block near the end of the slot. Records are variable length (the loadout list varies);
  a slot is roughly 5.9 KB.
- **Names and hometown are plain strings** in the data block: `Jeremiah`, `Smith`, `Miami Gardens` for the
  first record; `Ahmad`/`Hardy`/`Oma…`, `Cayden`/`Green`/`Lee's Summit`, `David`/`Stone`/`Del City`
  for others.
- **A byte-per-value block of about 61 bytes** follows a `01` marker, with values in the 20–127 range —
  the shape of a rating array, not a name or a coordinate.
- **The game's board agrees the class carries age and position.** After this same import the board showed
  `JEREMIAH SMITH / WR / 223 LBS / 6'3" / OHIO STATE`, `AGE 21`, projected `TOP 5`, and the other nine
  names in the Top 10 with their positions, colleges and projections.

## The rating block, solved (2026-12-14)

With the 2027 class imported once (`CAREER-DEC14-05h45m11a-AUTOSAVE`), the file and the save are a Rosetta
stone: each record's **first-name string is the anchor**, and the 55 ratings start at **anchor + 86**, in this
fixed order (61 bytes; offsets 26, 39 and 57–60 hold non-rating fields):

| off | rating | off | rating | off | rating |
|---|---|---|---|---|---|
| 0 | Acceleration | 19 | KickReturn | 38 | RunBlock |
| 1 | Agility | 20 | LeadBlock | 40 | SpectacularCatch |
| 2 | Awareness | 21 | *(not a rating)* | 41 | Speed |
| 3 | BCVision | 22 | ManCoverage | 42 | SpinMove |
| 4 | BlockShedding | 23 | PassBlockFinesse | 43 | Stamina |
| 5 | BreakSack | 24 | PassBlockPower | 44 | StiffArm |
| 6 | BreakTackle | 25 | PassBlock | 45 | Strength |
| 7 | Carrying | 26 | *(not a rating)* | 46 | Tackle |
| 8 | Catching | 27 | PlayAction | 47 | ThrowAccuracyDeep |
| 9 | CatchInTraffic | 28 | PlayRecognition | 48 | ThrowAccuracyMid |
| 10 | ChangeOfDirection | 29 | PowerMoves | 49 | ThrowAccuracy |
| 11 | FinesseMoves | 30 | Press | 50 | ThrowAccuracyShort |
| 12 | HitPower | 31 | Pursuit | 51 | ThrowOnTheRun |
| 13 | ImpactBlocking | 32 | Release | 52 | ThrowPower |
| 14 | Injury | 33 | DeepRouteRunning | 53 | ThrowUnderPressure |
| 15 | JukeMove | 34 | MediumRouteRunning | 54 | Toughness |
| 16 | Jumping | 35 | ShortRouteRunning | 55 | Trucking |
| 17 | KickAccuracy | 36 | RunBlockFinesse | 56 | ZoneCoverage |
| 18 | KickPower | 37 | RunBlockPower | 57–60 | *(not ratings)* |

Validated across all 450 prospects: **99.8% of the 24,750 fields are byte-identical** to the save's ratings.
Record order is the board order (the first record is board rank 1). `LongSnap` is not in the block (offset 21 is
0% match and is a different field), so a reader takes it as 0, which is right for every position but long snapper.

## Still open

| # | Question | Why it matters |
|---|---|---|
| Q1 | ~~Which of the ~61 bytes is which rating?~~ **Solved** — see the table above. | — |
| Q2 | Where are position, college, height, weight, age and dev trait stored? | The board shows them, so they are in the record; the fit report needs them as columns. Not in the 61-byte block and not within 200 bytes of the name, so a reader still has to find them. |
| Q3 | Is the block a *CFB* rating scale or already Madden's? | Decides whether a translation is applied at all, and whether "too good/too bad" is a mapping question or a level question. |
| Q4 | Does the file carry an OVR, or only ratings? | `PRIOR_PICK_OVR` is an OVR curve; ratings reproduce an OVR through `ovr_weights`, so either works, but the check differs. |

## How to settle it

Two routes, and they can check each other:

1. **Read the file** (`tools/draft_class_read.py`, a small unit): decode one record at a time, print the
   strings and the byte block, then align a known prospect against the in-game board (position, college,
   height, weight, age are visible there) until the offsets are pinned. Cheap, offline, repeatable, and it
   makes the fit gate usable on every future class before it is ever imported.
2. **Import and read back** (the recorded flow, `DRAFT_CLASS_IMPORT_FLOW.md`): import 2027 into a
   `CAREER-TUNE-*` clone, save, snapshot, `load_save`, then `tools.draft_class_fit --draft-season 2027`.
   Costs a PC run but uses only the existing pipeline.

Route 1 is the recommendation: it is what makes "does this class fit" answerable the day the class is
generated, rather than after a save run.
