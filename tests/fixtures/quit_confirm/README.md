# QUIT_CONFIRM fixtures

Real frames kept unedited (PNG plus that frame's Windows OCR):

| file | what it shows |
|---|---|
| `quit_confirm_0003.png/.json` | `QUIT_CONFIRM` on arrival from `2026-11-12_232310_quit`: `YES` reads, the selected `NO` is **absent from Windows OCR**, `border_highlight` returns `None`, and `dialog_button_highlight` reads `NO` from pixel geometry |
| `quit_confirm_0004.png/.json` | the same dialog after moving onto `YES`: `border_highlight` reads `YES` |
| `pshd_0050_QUIT_CONFIRM.png/.json` | PSHD `stop_01-7` (`0050_QUIT_CONFIRM`): OCR drops **both** `YES` and `NO`, `border_highlight` returns `None`, and `dialog_button_highlight` reads `NO` from pixel geometry |

`Pilot.highlight` refuses an unreadable selection on `GAME_PREGAME_READY` (`unreadable_selection: stop`) and stops `Stuck` with zero keys on `QUIT_CONFIRM` when both highlight readers fail and `YES` has no OCR box (`test_highlight_stops_stuck_when_quit_confirm_has_neither_ocr_nor_geometry`). On real `QUIT_CONFIRM` frames where `dialog_button_highlight` reads `NO` (`quit_confirm_0003` and `pshd_0050_QUIT_CONFIRM`), `Pilot.highlight("YES")` presses `up` once onto `YES` (`test_highlight_reads_quit_confirm_no_by_geometry_and_presses_up_onto_yes`, `test_pshd_quit_confirm_reads_no_and_presses_up_onto_yes`). The blind `down` fallback is kept only for the edge where both highlight readers fail while `YES` is still OCR-readable (`test_highlight_quit_confirm_falls_back_to_blind_down_when_both_readers_fail_but_yes_reads`).
