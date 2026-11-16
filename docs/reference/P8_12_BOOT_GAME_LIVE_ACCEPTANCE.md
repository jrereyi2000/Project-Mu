# P8-12 — `boot-game` live acceptance

**Check:** `docs/CLOSE_OUT_CHECKLIST.md` P8-12 — the live PC acceptance owed since `p8-boot-game` built the
`boot-game` job at **`7a34c8aa`** (`tools/madden_pilot/jobs.py`, CLI `__main__.py`). Unit tests only existed
before this run; nothing had been driven against Madden.
**Run:** 2026-11-12 21:00–21:22 EST, `check-d`, holding `CLAIM · Madden PC`, `Mu Base` pack.
**Verdict: two of three variants pass live, `--to kickoff` failed reproducibly until the 2026-11-12 READY fix
(now passing, §3), and the stock CLI could not start Madden at all** (a `TypeError` before the first key).

| Acceptance item | Result | Evidence |
|---|---|---|
| `boot-game` on a `CAREER-TUNE-*` clone, `--to pregame` | **PASS** | `data/pilot_runs/2026-11-12_210421_boot-game` |
| the same with `--to kickoff` | **PASS** after the fix (§3 recheck); failed twice before it | `data/pilot_runs/2026-11-13_041352_boot-game` (the current pass, on code that includes the per-screen READY stop), `…_234514_boot-game` (the first pass) |
| `--managed` on `CAREER-MU2026` | **PASS** | `…_212105_boot-game` |
| one forced hand-back, read as a usable `handback.json` | **PASS** | `…_211300_boot-game` (postseason clone), `…_211121_boot-game` (interop flake) |
| stock CLI front door cold-boots Madden | **FAIL — blocking `TypeError`** | `…_210028_boot-game` |

## 1. What passed

**`--to pregame` on `CAREER-TUNE-BOOT26`** (a fresh clone of `CAREER-MU2026`, week 1): `screen_checks` =
cold boot → menu, tile `TUNE-BOOT26` loaded, hub **2026 WEEK 1 matching the save's own week**, GAMEDAY →
PLAY SEASON GAME, landing on **`GAME_PREGAME_READY`**. `handback: false`,
`football_key: "none: boot-game stops before the kickoff"`. The rear camera shows the real pregame card
(CHI at CAR, the readiness rows READY / VIEW SUPERSTAR X-FACTORS / ADVANCED SETTINGS / EDIT UNIFORMS), i.e. the
job left JR exactly where it says it will.

**`--managed` on `CAREER-MU2026`**: cold boot → the save's own tile `MU2026` → hub **2026 WEEK 1 = the
save's week** → GAMEDAY → PLAY SEASON GAME → `GAME_PREGAME_READY`, `handback: false`. The real franchise was
**loaded and never written** — the job does not sim, save or quit, and `CAREER-MU2026`'s mtime is still 20:37,
more than 40 minutes before this run started at 21:16. Madden is **left sitting at that pregame**, which is
P8-12's designed hand-over.

Both runs also blew past the week-1 `HUB_WEEKLY_DRAFT_CARD` (the draft-class card that otherwise refuses an
advance), because `boot-game` never advances — it opens the game.

## 2. Finding 1 (HIGH, blocking): the CLI cannot cold-boot Madden

`python3 -m tools.madden_pilot boot-game --save …` — the documented front door — raises before Madden starts:

```
TypeError: 'NoneType' object is not callable
  tools/madden_pilot/jobs.py:2042  boot_game → _start_madden(pilot, pack, run, …)
  tools/madden_pilot/jobs.py:703   run(argv)
```

`boot_game(..., run=None, …)` passes its `run` straight into `_start_madden`, which calls `run(argv)` whenever
Madden has to be started. The `launch` job fills that default itself
(`if run is None: run = lambda argv: subprocess.run(argv, check=True, cwd=launch_cwd())`, in `launch`);
`boot_game` did not, and `_start_madden` had none either. `__main__._run` only supplies `run` for a `--dry-run`
(line ~604), so **every live `boot-game` that has to start Madden crashed**, and only a run with Madden already
open survived. Reproduced at HEAD (`git show HEAD:tools/madden_pilot/jobs.py:1980-1983` has `run=None`).
Repro: `data/pilot_runs/2026-11-12_210028_boot-game` (exit 1, traceback, no window started).
**Fixed** (M-0963 A1): the default now lives in `_start_madden` itself, so every caller gets one, and unit tests
cover both the job and the CLI front door.

## 3. Finding 2 (MEDIUM): `--to kickoff` cannot press READY, and presses a cursor key instead

Twice, on a fresh cold boot, the job reached `GAME_PREGAME_READY` and then stopped:

```
kind: Stuck · reason: "moving the highlight to READY left GAME_PREGAME_READY for UNKNOWN"
hand-back: screen null-ish / UNKNOWN · next: "the pilot pressed nothing more; take over …"
```

The screenshot from the first failure (`…_210534_boot-game/steps/0042_UNKNOWN.png`) is **still the readiness
screen**, but with the **selection moved off READY onto ADVANCED SETTINGS**. The run's own step JSONs show the OCR
was not the problem: `…_210534_boot-game/steps/0040_GAME_PREGAME_READY.json` and `0041_GAME_PREGAME_READY.json`
both read `READY` — box `[1367,671,145,55]` on `0040_GAME_PREGAME_READY.png`, the visibly highlighted row — plus
`VIEW SUPERSTARX-FACTORS`, `ADVANCEDSETTINGS` and `EDIT UNIFORMS` (Windows OCR joins some words), and
`…_210824_boot-game/steps/0042`–`0053_GAME_PREGAME_READY.json` repeat the same labels on every frame, each with
`highlight: null`. The real cause is the highlight reader: `border_highlight`
(`tools/madden_pilot/screens.py:290`) returned `None` for the highlighted READY row, so `pilot.highlight("READY")`
(`tools/madden_pilot/navigate.py:229`) had no selected row to place and pressed Down blind — twice — onto
ADVANCED SETTINGS. Only after the cursor moved did the frame stop classifying:
`…_210534_boot-game/steps/0042_UNKNOWN.json` reads just `ADVANCED SETTINGS` / `OHIO`, and
`…_210824_boot-game/steps/0054_UNKNOWN.json` just `OH\O` / `owe`.

So the kickoff variant is **not usable on the live screen today**, and worse, it presses a game-setup key
(ADVANCED SETTINGS is one Space from opening the settings menu) on a screen the catalog calls safe.
Two things are worth fixing, independently:
- `pilot.highlight()` should stop rather than press blind arrows when the target label has no box and the
  highlight is unreadable (the catalog already requires proof before Space; the cursor movement has no such rule);
- `border_highlight` should find the READY row's selection (the row is highlighted on the frame the catalog
  matched), and/or the job should re-look until a row is provably selected before moving the cursor. The
  screen's labels need no change: `GAME_PREGAME_READY` matched on every frame while READY was on screen.

**Status: CLOSED, 2026-11-12** (`fix-pregame-ready`; the code fix and this paragraph are one commit,
`Model: deepseek-v4.1-flash`).
Both halves were fixed. `border_highlight` now also reads a row's light fill from its two thick,
text-adjacent bright bands when the fill merges with the bright background behind the menu and the bands'
run edges disagree (0039: 421 vs 531; 0040: 592 vs 1110) — bounded to one row's height, so a light table
panel is still not a selection. On the 13 captured readiness frames it now names the selected row on every
one (7 read `None` before; the rest read the row whose fill was clean). `pilot.highlight()` stops `Stuck`
without pressing when neither the selection nor the target label reads, so a blind arrow can no longer walk
the cursor onto ADVANCED SETTINGS. Five of those frames are pinned in `tests/fixtures/pregame_ready/`, and
the ADVANCE sweep is unchanged (960 frames, 0 differences from `45d1ee1`'s counts).

**The movement guard was then broadened per screen (2026-11-13, `fix-kickoff-ready`, offline only):** that
first rule only stopped when *both* readings failed, and the frames above failed the other way — READY's box
read while the selection did not — so an arrow was still sent with no selection to start from. The catalog
now marks `GAME_PREGAME_READY` `unreadable_selection: stop`: `highlight` re-reads the frame once without
pressing and then stops `Stuck` if the selected row still cannot be read, so `boot-game --to kickoff`
(`jobs.py:2107`) and `watch-game` (`jobs.py:1417`) hand back on the screen instead of walking off it. The
rule is **per screen on purpose**: `QUIT_CONFIRM`'s selected NO never OCRs (110 of 159 captured quit frames)
and every TUNE quit needs its one blind Down onto YES (audit-cp M-1052), so every other screen keeps today's
behaviour. Tested on a captured readiness frame redrawn with no row selected (`0039` with `0042`'s row band:
READY still OCRs, `border_highlight` is `None`) and on both READY callers; the live-quit control is pinned
on the real `2026-11-12_232310_quit` frames 0003→0004 (`tests/fixtures/quit_confirm/`: YES reads, no
selection, one Down makes YES the selection). The known-selection control (READY → two Downs → ADVANCED
SETTINGS) is unchanged. **The live leg is still owed** — no PC was used for this change.

**Re-measured live, same day:** `boot-game --save CAREER-TUNE-BOOT26 --to kickoff` (Mu Base, stock CLI) →
cold boot → tile → hub 2026 WEEK 1 → GAMEDAY → PLAY SEASON GAME → `GAME_PREGAME_READY` (step 0024, READY's
fill read) → READY through `confirm_on` → the intro → **`GAME_KICKOFF_RECEIVE`**,
`status: ok`, `handback: false`, `football_key: none`, 1.83 min (`data/pilot_runs/2026-11-12_234514_boot-game`).
The scorebug OCR on the final frame reads the 0-0 team line but not the quarter/clock, so `result.json`'s
`clock` is `null`; the screen is the catalogued receiving kickoff. `quit --franchise TUNE-BOOT26` from that
kickoff has no route and stops `Stuck` without pressing anything (`…_234915_quit`), so the run is left for JR
to play from, which is the job's designed end state.

**The kickoff pass to read first is `…_041352` (2026-11-13), not the one above** (audit-cp §4.1): it is the
only kickoff pass on code that includes `bd0436ac`'s per-screen `unreadable_selection: stop`. Same route —
`launched: true` with the cold-boot check on `FRANCHISE_LIST`, tile `TUNE-BOOT26`, hub 2026 WEEK 1 = the save's
week, `GAMEDAY` → `PLAY SEASON GAME`, READY read at step 0024, one Space, then `GAME_KICKOFF_RECEIVE` with
`handback: false` and `football_key: none`, 2.0 min. The intro ran **~61 s**, measured from the frames
(`steps/0024_GAME_PREGAME_READY.png` 04:14:51 → `steps/0039_GAME_KICKOFF_RECEIVE.png` 04:15:52; `234514`'s own
frames give ~58 s, 23:46:05 → 23:47:03). The "~40 s intro" this section used to say was therefore low; §7
records the allowance `--to kickoff` now waits under.

## 4. Hand-back: usable

Two natural hand-backs, both read as working:

| Trigger | `handback.json` |
|---|---|
| clone at the postseason (`CAREER-TUNE-BASE26`, Wild Card) | `status: handback`, `screen: HUB_WEEKLY`, `reason: "the franchise is at WILDCARD, not a regular-season game week; there is no game to boot"`, screenshot, and the run **never pressed PLAY SEASON GAME** — the safe refusal works |
| a WSL interop failure mid cold boot | `kind: Stuck`, `screen: BOOT_SPLASH`, screenshot of the splash, `next: "the pilot pressed nothing more; take over from the screen in the screenshot"` |

Two cosmetic flaws:
- a hand-back with **no screen read at all** (the flake hit the very first look) writes `screenshot: null` while
  `next` still says "the screen in the screenshot" (`…_212006_boot-game`); the text should branch on a null
  screen.
- a **driver failure** is handed back like a game-state unknown, so the reason names WSL plumbing rather than
  anything JR can act on. It is safe (nothing pressed), just not the kind of "unknown screen" the guidance is
  written for.

## 5. Environment, and what was wrapped

- **WSL interop flakes dominated this hour:** `UtilAcceptVsock:281: accept4 failed 110` on a look or a key, with
  the machine at load 17–18 on 16 cores from the other agent sessions. Five of the fifteen driver attempts died
  that way; every one is recorded in its run dir. A retry picks up from the menu, so nothing was lost.
- **Two wrappers, both stated rather than hidden:**
  1. `jobs.watcher_running()` false-positives on any command line containing the literal string
     `pipeline.watch_save` — including this session's own prompt — so every job refused; the driver replaces it
     with an honest check (a python interpreter actually running the module, verified empty).
  2. `boot_game(run=None)` is the HIGH finding above; the driver supplies the same default the `launch` job
     uses, so the rest of the job (cold boot, tile walk, week check, GAMEDAY, pivot, hand-back) could be judged
     on the real screen instead of stopping at the bug.
  Everything else is the job's own code: same catalog, same refusals, same hand-back. The stock CLI's crash is
  reported, not hidden.
- `CAREER-TUNE-BOOT26` was cloned at 20:59 and **pruned cleanly** (596,736 B freed); the P4-01 clone made earlier
  could not prune. Two extra `CAREER-TUNE-*` clones exist from this session (`P4A`, `BASE26`, `BOOT26`); none of
  them is a real save and none was deleted.

## 6. Not tested

- The intro and the kickoff view: measured on 2026-11-12 after the READY fix, and again on 2026-11-13 in
  `…_041352` — ~61 s on that run's frames (§3); the intro runs unattended and the job stops on
  `GAME_KICKOFF_RECEIVE`. The kicking view (`GAME_KICKOFF`) has still not been the landing of a run, because
  this clone's game opens on the receiving side.
- Playing from the hand-over: not part of the acceptance and not attempted; the job's last key is a menu one and
  no football key was pressed in any run (`football_key: none` in both passes).
- The managed run was driven in place (`--franchise MU2026`, `--no-launch`) after the first attempt flaked during
  the tile walk; the load path itself is the clone's, verified in the same hour. **That approach is no longer
  available:** D29 Q1 (`88922802`) refuses `--franchise` on a `CAREER-MU*` save, so a managed boot loads the
  franchise from its own tile — §7.

## 7. Current behaviour, and the corrections this record needed (D29, `88922802`)

The runs above are the measurements as they were taken. What the job does now, so a later reader does not read
this page as the code's current contract:
(Both kickoff passes and every line number below are as of `a3d5f0da`; the pilot commits move the lines, so each
one names its symbol too.)

- **`--timeout` caps the pre-READY chain only.** GAMEDAY → READY spends one budget (`_chain_budget`,
  `tools/madden_pilot/jobs.py:2226`), every pre-READY wait takes only what is left of it, and no confirm is sent
  at or after the deadline. The 10 s floor is enforced before anything starts (`jobs.py:3435`).
- **The post-READY intro has its own fixed allowance**, `BOOT_INTRO_TIMEOUT = 120` (`jobs.py:173`), against the
  ~87 s READY → kickoff measured live on 2026-11-14 (`jobs.py:3392`) — so the ~61 s measured here sits inside it.
  `--to kickoff` stops on the first opening-graphics frame once the EA loading wipe clears (an `UNKNOWN` frame,
  `_wait_opening_graphics`, `jobs.py:3318`) or on `GAME_KICKOFF` / `GAME_KICKOFF_RECEIVE` / `GAME_PLAY_CALL` when
  visible graphics are skipped (`_KICKOFF_FALLBACK_SCREENS`, `jobs.py:3272`, used at `:3329`).
- **D29 Q1 refuses `--franchise` on a `CAREER-MU*` save** (`jobs.py:3418-3423`, wording: "`--franchise` cannot
  be used with a managed save … boot-game must load it from the tile instead"), because a same-week managed save
  cannot be verified in place. The `--franchise` path is for a `CAREER-TUNE-*` save's own tile only, and the
  earlier "do not refuse, verify the loaded tile instead" ruling is superseded.
- **N7–N9: the `franchise` check reports `franchise_verified` and `franchise_missing`** on that in-place path —
  `true` only when the persisted confirmed tile, the hub header and the save header were all read and agreed, and
  `franchise_missing` naming any source that could not be read (`boot_game`'s block `jobs.py:3535-3541`, the shared
  read `_franchise_verification` at `:1691`).
- **Both kickoff runs record `launched: true`** with the cold-boot check on `FRANCHISE_LIST`, so this page does
  not call them warm starts (audit-cp §4.1 said they were warm; the run dirs' own `result.json` says otherwise —
  flagged for the auditor rather than repeated here).
