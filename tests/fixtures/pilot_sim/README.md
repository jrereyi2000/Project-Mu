# Pilot sim-frame fixtures

OCR captures from the 2026-11-13 v0.43 halftime run (`data/pilot_runs/2026-11-13_halftime-v043/`),
one JSON per `win_agent look --ocr` result, exactly as Windows OCR produced it — overlay garbage and
misreads included, because that is what the readers have to survive.

| File | Captured on | What it is |
|---|---|---|
| `sim_menu.json` | the super-sim screen, Q2 | `CUSTOM PLAY OPTIONS` / `JUMP TO NEXT PLAY` / `JUMP FORWARD`, speed FAST |
| `sim_live.json` | the animating sim view, Q2 | the `JUMPTONEXTPLAY` footer and `SPEED:` (OCR drops the space) |
| `pause_with_super_sim.json` | the pause menu between plays | `RESUME` … `SUPER SIM` … `QUIT GAME` |
| `game_frame_with_marker.json` | the scorebug with the `1ST & xx` marker | possession reading |

The mid-play pause menu (no SUPER SIM row) has **no surviving capture**: each `drive.py`
invocation restarts its step numbering, so that frame was overwritten by the next step. Its case
is a hand-built frame in `tests/test_madden_pilot_sim.py`, from the words read on screen.
