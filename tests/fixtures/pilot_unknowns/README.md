# `pilot_unknowns` — the frames behind MADDEN_PILOT.md's known-unknown table

Every frame here is a **saved look** copied from `data/pilot_runs/` (git-ignored), with its own
Windows OCR `words`/`lines` unchanged. They are the evidence for `tests/test_madden_pilot_catalog_coverage.py`
and for the table in `docs/reference/MADDEN_PILOT.md` §3.1 (builder-37, 2026-11-17).

`classify()` and `screens.unknown_signature()` read only the OCR, so only three fixtures keep their
PNG: the title reading (the one frame whose class changes), the MADDEN load art (the frame the
`MADDEN_LOAD_ART` verdict is about, 21 of them in one run) and the launcher console window. The
rest are JSON-only with `png: null`, and each one's `source` key names the frame it came from. A
JSON's `size` is whatever the run recorded (absent on the oldest runs), so nothing here depends on
pixel dimensions.

| Fixture | Source (`data/pilot_runs/…`) | What it is |
|---|---|---|
| `title_sports_0001` (+ PNG) | `2026-11-10_013439_sim-season/steps/0001_TITLE_SCREEN.png` | The title screen whose OCR read the EA SPORTS roundel as `SPORTS` and none of the MADDEN word — the first frame of one of the twelve `unrecognised screen for 21 looks` runs. Now `TITLE_SCREEN` (its `also` reading). |
| `title_sports_press_button_0001` | `2026-11-10_013418_sim-season/steps/0001_TITLE_SCREEN.png` | The same reading with the shorter prompt (`PRESS BUTTON`). |
| `load_art_0011` (+ PNG) | `2026-11-10_014233_sim-season/steps/0011_UNKNOWN.png` | The MADDEN/EA SPORTS load art with no prompt (one of 21 in that run, 73 s, then Unknown). Signature `MADDEN_LOAD_ART`; stays UNKNOWN. |
| `sim_advancing_0023` | `2026-11-10_022212_sim-season/steps/0023_UNKNOWN.png` | The sim progress overlay (`Simulating 2026 Regular Season Week 1` / `ADVANCING TO NEXT WEEK`) — the other frame left in the twelve runs. Signature `SIM_ADVANCING`. |
| `news_load_0008` | `2026-11-10_015728_sim-season/steps/0008_UNKNOWN.png` | The loading screen with the News Center ticker. Signature `NEWS_LOAD`. |
| `launcher_0001` (+ PNG) | `2026-11-11_pilot-menu_capture/steps/0001_UNKNOWN.png` | The launcher's own console window (`Handling LCUs…` / `Launching game now…`), not Madden. Signature `LAUNCHER_CONSOLE`. |
| `preparing_game_0003` | `2026-11-13_150621_launch/steps/0003_UNKNOWN.png` | EA's `PREPARING GAME / COMPLETED` key art with the Frostbite/NFLPA warning. Signature `PREPARING_GAME`. |
| `probe_overlay_0001` | `2026-11-13_halftime-capture-2/drive/steps/0001_UNKNOWN.png` | The `MU CHANNEL STARTUP PROBE` overlay over the live HUD. Signature `PROBE_OVERLAY`. |
| `main_menu_online_0001` | `2026-11-10_195622_quit/steps/0001_UNKNOWN.png` | The main menu's Online H2H panel (`RANKED PLAY A FRIEND`). Signature `MAIN_MENU_OTHER_MODE`. |
| `practice_type_0001` | `2026-11-10_143053_quit/steps/0001_PRACTICE_TYPE.png` | The week's `PRACTICE TYPE` chooser (a staff decision; no job chooses from it). Signature `PRACTICE_TYPE`. |
| `stadium_card_0027` | `2026-11-12_234514_boot-game/steps/0027_UNKNOWN.png` | The opening-graphics stadium card. Signature `OPENING_GRAPHICS` — UNKNOWN on purpose (D29 Q2). |
| `desktop_0005` | `2026-11-10_165906_quit/steps/0005_UNKNOWN.png` | Another window's text (`NEXT BOARD TASK`), captured while Madden was not the window read. Signature `DESKTOP_WINDOW`. |
| `menu_fragment_0005` | `2026-11-10_175542_quit/steps/0005_UNKNOWN.png` | A menu frame whose only readable word is its own `BACK` footer. Signature `MENU_FRAGMENT`. |
| `load_art_ports_0179` | `2026-11-17_2235_tier_t_verdict/steps/0179_UNKNOWN.png` | The load art drawn while the player card re-opens out of `DONE EDITING`, on the frame whose OCR split the roundel into `FAS PORTS` (builder-61, 2026-11-18). Signature `MADDEN_LOAD_ART` through its standalone `PORTS` reading; stays UNKNOWN. |

`BLANK_FRAME` needs no fixture: the tests build a frame with no words and no lines.
