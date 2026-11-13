# Pregame readiness fixtures (2026-11-12)

Real saved frames and Windows OCR from `p4-03-ebx`'s live `boot-game --to kickoff` run on
`CAREER-TUNE-BOOT26`, copied here so the `border_highlight` regression in
`tests/test_madden_pilot_nav.py` runs without the git-ignored `data/` folders. Each `.json`
keeps the frame's own `lines` and `words` (the OCR boxes matter for the selection reader) and
names its `.png` where pixels are needed. Nothing is re-rendered, re-OCRed or edited; only the
surrounding run metadata was dropped.

Source: `data/pilot_runs/2026-11-12_231400_boot-game/steps/`

| Fixture | Source step | Used for |
|---|---|---|
| `pregame_ready_0039.json/.png` | `0039_GAME_PREGAME_READY` | `READY` has the light fill, but it merges with the bright background behind the menu and the fill's two bands disagree on their left edge (421 vs 531). The reader returned `None` here before the fix. |
| `pregame_ready_0040.json/.png` | `0040_GAME_PREGAME_READY` | `VIEW SUPERSTAR X-FACTORS` selected (one Down), same bleed (592 vs 1110). Returned `None` before the fix. |
| `pregame_ready_0042.json/.png` | `0042_GAME_PREGAME_READY` | `EDIT UNIFORMS` selected; the fill's edges agree, so this frame already read correctly and must keep reading. |
| `pregame_ready_0044.json/.png` | `0044_GAME_PREGAME_READY` | `VIEW SUPERSTAR X-FACTORS` again, with a wider bleed on the top band (567 vs 1109). Returned `None` before the fix. |
| `pregame_ready_0051.json/.png` | `0051_GAME_PREGAME_READY` | `ADVANCED SETTINGS` selected, the row the blind presses left the cursor on. Read correctly before and must keep reading. |
