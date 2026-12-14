# Draft class import — the in-game flow, read from `load_draft.mov`

Measured 2026-12-14 from JR's recording (`load_draft.mov`, 35 s, 2272×1308). Every screen, label and key
below was read off a frame; nothing here is inferred from a menu guess. This is the route the pilot job
`draft-class` (DRAFT_CLASS_IMPORT_AND_PORTRAITS_PLAN U2) must walk.

## Route

| # | Screen | What is on it | Input |
|---|---|---|---|
| 1 | `HUB_WEEKLY` (2026 Week 1) | Row of cards. The first is **WHICH ROOKIES WILL WE SEE IN APRIL'S DRAFT?**, body "Choose the type of draft class you want to use for this season.", a **Delegate** button (shown as `Hold Q`) and an **X** action chip. Other cards: BEARS WEEK, UPGRADES AVAILABLE FOR PANTHERS PLAYERS, BUILD THE BOARD, IS A STAFF SHAKE UP COMING? | controller **X** on the card — the pilot's key is **Space** (`catalog.json` `keys.select`) |
| 2 | `DRAFT_CLASS_MENU` (tab chip reads `DRAFT CLASS`) | Three rows, first row highlighted: `KEEP AUTO GENERATED ROOKIES`, `SELECT FROM THE DOWNLOAD CENTER`, `IMPORT LOCAL FILE`. A description pane on the right explains the highlighted row. Keys: `A` SELECT, `B` BACK, plus `DOWNLOAD` / `INSPECT` hints | D-pad down ×2, **A** on `IMPORT LOCAL FILE` |
| 3 | `DRAFT_CLASS_FILES` (tab chip still `DRAFT CLASS`) | Table with headers `FILE NAME`, `DATE`, `TYPE`. A row reads `CFB2027`, `12/11/2026`, `Draft Class`. Empty list shows centred **NO FILES**. Footer: `X` LOAD FILE, `Y` DELETE FILE, `B` BACK. There is no separate load menu — this table **is** the import step | controller **X** on the row — pilot key **Space** |
| 4 | Import progress | Black screen; bottom banner `DRAFT CLASS IMPORT`, a progress bar, a percentage (`26%` seen), `Importing 450 players. Please wait…`; `CANCEL` (circle) at bottom-left | wait |
| 5 | Draft board (auto-opened by the import) | `FAV \| RANK \| +/- \| NAME \| POS \| AGE \| PROJ \| TALENT \| SCOUTED % \| ARCHETYPE \| AWR \| CAR`. Header shows the selected prospect (`JEREMIAH SMITH`, `WR`, `223 LBS`, `6'3"`, `OHIO STATE`). The imported class is listed with real names, ages, positions and projections, unscouted (`0%`). **The game opens this page itself when the import finishes** — the run does not navigate here. A first-time-franchise tutorial callout can be drawn over it (at t≈15 s: `Reveal Through Scouting / Information like a player's Archetype and talent range will be revealed once the player has a high enough scouted %.`) | dismiss the tutorial if it is up (**Space**, JR 2026-12-14), then **Back** |
| 6 | Scouting board (`HIRE SCOUTS → REGIONAL SCOUTING → NATIONAL SCOUTING → SUPER-FOCUS SCOUTING → PRIVATE WORKOUTS`) | `TOP 10 PROSPECTS` cards with portraits, and team needs on the right. This is where the first **Back** lands from the draft board | **Back** |
| 7 | `HUB_WEEKLY` | The draft-class card is **gone** from the row; BEARS WEEK is first. The gate is resolved for the season | — |

Two Backs leave the import; the first lands on the scouting board, not the hub, so each hop can be checked
rather than blind-pressed. Never repeat Back past the hub: Back on the hub opens the quit dialog.

## Facts that change the design

- **The file list is an in-game table, not an OS dialog.** Columns are fixed and the row is selected by
  D-pad. No file picker, no path typing.
- **The displayed name drops the prefix.** The file on disk is `CAREERDRAFT-CFB2027`; the list shows
  `CFB2027`. So the staged fixed name `CAREERDRAFT-DRAFTCLASS` shows as **`DRAFTCLASS`** — and no year is
  anywhere on screen (D10).
- **The glyphs are controller buttons, not keys.** The footer prints controller glyphs (`A` SELECT, `B` BACK) and one
  keyboard hint (`Q` to delegate). The pilot drives by keyboard scan code: `Space` is `keys.select`, `Backspace` is
  `keys.back` (`catalog.json`), so a controller `X` or `A` is pressed as Space and `B` as Backspace.
- **Leaving the import is part of the flow.** The import ends on the draft board, which the game opens itself; the way
  out is Back to the scouting board and Back again to the hub. A first-time franchise may show a tutorial callout first,
  and **Space dismisses it** (JR, 2026-12-14). Every key this route needs is Space and Backspace — no key outside the
  pilot's `keys.select` / `keys.back`.
- **The import reports a player count** — `Importing 450 players` — which matches the 450 per-prospect
  records in the class file (see `DRAFT_CLASS_FILE_FORMAT.md`). That count is the manifest's `prospects`
  value the store's `verify` wants.
- **There is no overwrite confirmation** in the recorded run: selecting LOAD FILE goes straight to the
  progress banner.
- **The gate is a Week-1 hub card.** Before the import the card is present; after it, the card is gone and
  the hub shows BEARS WEEK first. Holding `Q` on the card was the old way to skip the gate; the import is
  what replaces it.
- **The prospects screen shows portraits**, so the imported class drives the visual identities the
  portrait pipeline is for.
