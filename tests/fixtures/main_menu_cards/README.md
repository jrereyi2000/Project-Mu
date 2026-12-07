# MAIN_MENU / FRANCHISE_LANDING card-bar fixtures

Real frames kept unedited (PNG plus that frame's Windows OCR):

| file | what it shows |
|---|---|
| `protorunc_0106_MAIN_MENU.png/.json` | `PROTORUNC` `week_01` (`0106_MAIN_MENU`, M-3940): the Franchise landing panel (`CONTINUE` selected, `CREATE / LOAD`, `SEARCH`) at `1922x997` where Windows OCR dropped all three card labels so `classify()` returned `MAIN_MENU`. `screens.landing_card_highlight` reads `CONTINUE` from the card bar below `FRANCHISE`, `Pilot.confirm_on("MAIN_MENU", "FRANCHISE")` refuses to press `Space` on `CONTINUE`, and `Pilot.goto("FRANCHISE_LIST")` presses `right` onto `CREATE / LOAD` instead of looping `MAIN_MENU -> PROGRESSION_WARNING -> CANCEL -> MAIN_MENU`. |
