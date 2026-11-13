# QUIT_CONFIRM fixtures

Two frames from one measured TUNE quit, `data/pilot_runs/2026-11-12_232310_quit`, kept unedited
(PNG plus that frame's Windows OCR):

| file | what it shows |
|---|---|
| `quit_confirm_0003.png/.json` | `QUIT_CONFIRM` on arrival: `YES` reads, the selected `NO` is **absent from Windows OCR**, and `border_highlight` returns `None` |
| `quit_confirm_0004.png/.json` | the same dialog after one Down: the selected `YES` reads |

They pin the behaviour audit-cp's M-1052 found (2026-11-13): 110 of 159 captured quit frames show
YES with no readable selection, and every TUNE quit depends on one blind Down landing on YES. So
`Pilot.highlight` may only refuse an unreadable selection on a screen whose catalog entry says
`unreadable_selection: stop` (`GAME_PREGAME_READY`); `QUIT_CONFIRM` keeps the blind press, and
`tests/test_madden_pilot_nav.py::test_highlight_keeps_the_measured_blind_press_where_the_selection_never_reads`
holds it there with these two frames.
