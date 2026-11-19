# `pilot_playeredit` fixtures (builder-39, 2026-11-17)

The frames behind the guarded Tier T acceptance route: `HUB_OPTIONS → USER_TEAMS → ACTIONS`,
`HUB_ROSTER → INJURY_LIST → PLAYER_CARD → PLAYER_EDIT → APPEARANCE → HEAD`, the `DONE EDITING`
dialog that defaults to **SAVE CHANGES**, and the two OCR anchors from M-1865.

Every frame is a **saved** capture, not a drawing: tier-t-live-3's `_nav` frames, this batch's
live run on Seat 1 (`CAREER-TUNE-PTUNE-FACES`), or a look from `data/pilot_runs`.

| Fixture | Frame | What it proves |
|---|---|---|
| `user_teams` | `data/facescan/cohorts/buf_12/in_game/_nav/0031.png` | the 32-user list, first row (`A. Reid`) outlined |
| `user_teams_live` | `data/pilot_runs/2026-11-17_playeredit_teams/steps/0011_USER_TEAMS.json` | the same list reached live through `HUB_OPTIONS` |
| `user_team_actions` | `…/_nav/0032.png` | the ACTIONS menu with **SWITCH TO THIS CHARACTER** selected |
| `hub_options_user_settings` | `…/_nav/0029.png` | the OPTIONS tab, `USER SETTINGS` selected |
| `hub_options_user_teams` | `…/_nav/0030.png` | the same page with `USER TEAMS` selected |
| `hub_options_live` | `…/2026-11-17_playeredit_teams/steps/0005_HUB_OPTIONS.json` | the OPTIONS page reached live |
| `hub_options_corpus_0010` | `data/pilot_runs/2026-11-10_130335_advance/steps/0010_HUB_OTHER.json` | the same page, recorded as `HUB_OTHER` by an older run |
| `hub_roster` | `data/pilot_runs/2026-11-17_playeredit_ring/steps/0003_HUB_OTHER.json` | the MANAGE ROSTER page (tab row `MANAGEROSTER`) |
| `hub_roster_roster_row` | `…/2026-11-17_playeredit_list/steps/0013_HUB_ROSTER.json` | the same page **while ROSTER is selected** — its own word is gone from OCR; the selection rectangle is one 58-px band wholly between `ADJUST LINEUP` and `CONTRACTS`, which is how its confirm is read (builder-44) |
| `hub_roster_adjust_row` | `…/2026-11-17_playeredit_list/steps/0012_HUB_ROSTER.json` | the row **above** selected (`ADJUST LINEUP`) with `ROSTER` readable: the gap holds only an 18-px sliver of that row's outline, so the ROSTER row is **not** credited (builder-44) |
| `hub_roster_contracts_row` | `…/2026-11-17_playeredit_list/steps/0014_HUB_ROSTER.json` | the row **below** selected (`CONTRACTS`) with `ROSTER` readable: the gap holds only a 19-px sliver of that row's fill, so the ROSTER row is **not** credited (builder-44) |
| `injury_list` | `…/2026-11-17_playeredit_try/steps/0005_GAME_PREGAME_PIVOT.json` | the injury report's player list, which read as `GAME_PREGAME_PIVOT` on the parent |
| `player_card_edit_selected` | `…/_nav/0023.png` | the player card with the rail's `EDIT PLAYER` selected |
| `player_card_release_hover` | `…/_nav/0028.png` | the same card with a dim hover on `RELEASE` (nothing confirmable) |
| `player_edit_info` | `…/_nav/0024.png` | EDIT PLAYER on its PLAYER INFO tab (a form: nothing pressed) |
| `player_edit_appearance_head` | `…/_nav/0025.png` | APPEARANCE → the lit 3D head (`HEAD` selected) |
| `player_edit_exit_default` | `…/_nav/0026.png` | `DONE EDITING` with **SAVE CHANGES** highlighted |
| `player_edit_exit_discard` | `…/_nav/0027.png` | the same dialog after one Down: **DISCARD CHANGES** highlighted |
| `hub_manage_rosier_0115` | `data/pilot_runs/2026-11-10_024158_sim-season/steps/0115_UNKNOWN.json` | a hub whose tab row OCR read `MANAGE ROSIER` |
| `profile_load_0026`, `profile_load_0025`, `profile_load_0015` | `data/pilot_runs/2026-11-12_210534_boot-game/steps/0026_UNKNOWN.json`, `…/2026-11-12_231400_boot-game/steps/0025_UNKNOWN.json`, `…/2026-11-16_135843_boot-game/steps/0015_UNKNOWN.json` | the MADDEN 27 boot art with only the EA profile bar readable |
| `hub_footer_0017` | `data/pilot_runs/2026-11-10_122848_sim-season/steps/0017_UNKNOWN.json` | a **hub** whose anchors all failed (`PROFILE UNAVAILABLE` footer only) — must not be named the load |
| `choose_team_0075` | `data/pilot_runs/2026-11-17_2235_tier_t_verdict/steps/0075_CHOOSE_TEAM.json` | `CHOOSE_TEAM`, the create-character team grid a `USER_TEAMS` overshoot opened; the next saved look (`0076`) is the Weekly Hub, which is the Back edge builder-61 catalogued (2026-11-18) |
| `hub_weekly_clean_ring` | `data/pilot_runs/2026-11-17_2235_tier_t_verdict/steps/0148_HUB_WEEKLY.json` | the fresh-load Weekly Hub one `C` was pressed on to reach `0149_HUB_ROSTER` — the measured clean-ring edge `HUB_WEEKLY → HUB_ROSTER` |
| `player_card_goals_selected_0158` (+ PNG) | `data/pilot_runs/2026-11-17_2235_tier_t_verdict/steps/0158_PLAYER_CARD.json` | the card that stopped on `highlight on PLAYER_CARD is 'GOALS', not 'EDIT PLAYER'` (M-1954 §5): a real `PLAYER_CARD` whose rail selection sits on `GOALS`, proved on its own pixels — builder-61, 2026-11-18 |
| `player_card_rail_row2_0161` … `player_card_rail_row7_0166` (+ PNGs) | `data/pilot_runs/2026-11-17_2235_tier_t_verdict/steps/0161…0166_PLAYER_CARD.json` | the card walk's own steps 2-7: each frame's rail outline is on that card and no other (`VIEW IN DEPTH CHART`, `STATS & CONTRACTS`, `REMOVE AS CAPTAIN`, `ADD TO TRADE BLOCK`, `TRADE AWAY`, `RELEASE`). Rows 2, 4 and 5 are the ones `border_highlight` cannot name — their labels wrap onto two OCR lines — so the outline is their only read (builder-64, 2026-11-18) |
| `player_card_rail_row8_0167` (+ PNG) | `…/0167_PLAYER_CARD.json` | the walk's landing frame: rail outline on the eighth card, `EDIT PLAYER` — the card the capture chain then opened with Space (`0168_PLAYER_EDIT`) |
| `roster_list_0155` (+ PNG) | `…/0155_ROSTER_LIST.json` | **`ROSTER_LIST`'s first live look** (`proof/09_roster_list_first_live_look.png`): the Panthers' roster with the roster's own columns, the card preview and `SELECT / VIEW PLAYER CARD / SORT / BACK`, and none of the injury table's words — the frame that takes the entry out of `todo` (builder-64, 2026-11-18) |

Each `.json` is Windows OCR of that exact frame (`win_agent.ocr`: lines plus words with their
boxes), with `size` and, where a **border read** is proved, the frame's own pixels in a
`png` beside it. The PNGs are the same pixels converted to 8-bit greyscale — the only form
`screens.border_highlight` reads (`Image.convert("L")`) — which keeps the fixture at 6 MB
instead of 14 MB. Nothing here is a synthetic frame: a hand-drawn box would prove nothing about
Madden's own selection rectangle.
