# MAIN_MENU / FRANCHISE_LANDING card-bar fixtures

Real frames kept unedited (PNG plus that frame's Windows OCR):

| file | what it shows |
|---|---|
| `protorunc_0106_MAIN_MENU.png/.json` | `PROTORUNC` `week_01` (`0106_MAIN_MENU`, M-3940): the 3-card Franchise landing panel (`CONTINUE` selected, `CREATE / LOAD`, `SEARCH`) at `1922x997` where Windows OCR dropped all three card labels so `classify()` returned `MAIN_MENU`. `screens.landing_card_highlight` reads `CONTINUE` from the card bar below `FRANCHISE`, `Pilot.confirm_on("MAIN_MENU", "FRANCHISE")` refuses `Space` on `CONTINUE`, and `Pilot.goto("FRANCHISE_LIST")` presses `right` onto `CREATE / LOAD`. |
| `protorunc_0051_MAIN_MENU.png/.json` | `PROTORUNC` `week_01-2` (`0051_MAIN_MENU`): real 3-card `CREATE / LOAD` selected on `MAIN_MENU` at `1922x997`. |
| `p5sh3_0009_MAIN_MENU.png/.json` | `P5SH3` `week_06` (`0009_MAIN_MENU`): real 3-card `CREATE / LOAD` selected on `MAIN_MENU` at `1279x718`. |
| `p5sh3_0049_MAIN_MENU.png/.json` | `P5SH3` `week_01` (`0049_MAIN_MENU`): real 3-card `SEARCH` selected on `MAIN_MENU` at `1920x1080`. |
| `boot_game_0003_FRANCHISE_LANDING.png/.json` | `2026-11-17_045353_boot-game` (`0003_FRANCHISE_LANDING`, M-3947 M1): real 2-card `GAME IN PROGRESS` landing (`CREATE / LOAD` in slot 1, `SEARCH` in slot 2, empty slot 3) at `1920x1080`. |
| `p5sh2_0004_MAIN_MENU.png/.json` | `p5sh2` `week_14` (`0004_MAIN_MENU`, M-3947 L1): real card-less transitional `MAIN_MENU` frame before the cards finish drawing (`goto` idles and re-looks instead of failing on look 1). |
| `halftime_0021_FRANCHISE_LANDING.png/.json` | `2026-11-13_halftime-v043` `sim-season` (`0021_FRANCHISE_LANDING`, M-3947 L3): real rail-expanded frame whose condensed `FRANCHISE` headline (`[142, 523, 413, 73]`, aspect ratio `5.66`) must be rejected by `landing_card_highlight`. |
