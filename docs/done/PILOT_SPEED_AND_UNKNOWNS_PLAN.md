# Project Mu: Pilot Speed and Unknown Screens Plan

**Status:** approved by JR (2026-11-21), as written: §8 Q1–Q4 take their recommendations (15 s frozen timeout, per-hop budgets reported only, Seat 2 bridge token required, spikes S-A/S-B before wave 1); **built and on main (2026-11-21)** — deepseek-v4.1-flash, `build-pilot-speed`; S-A and the PC acceptance run are still owed (§9, Open).
**Builds on:** PROJECT_SPEC Repository Layout (`tools/madden_pilot/` lines 700–710) and the Madden pilot paragraph (line 1006); [`WSL_VSOCK_INTEROP.md`](../reference/WSL_VSOCK_INTEROP.md) §5.4; [`MADDEN_PILOT.md`](../reference/MADDEN_PILOT.md) §1, §3.1, §5.7; [`MADDEN_FAILURES.md`](../reference/MADDEN_FAILURES.md).

**Goal:** Make the Madden pilot about twice as fast per look, and stop it from spending whole timeouts on screens it will never recognise. Today every look starts a new Windows Python process, OCRs a PNG it just wrote across the WSL share, and saves that PNG whether or not anything changed. A screen the catalog doesn't know costs 20 looks of about 2.5 s each before the run stops. After this plan, one long-lived agent serves every command, an unchanged frame skips OCR and the PNG write, and a frozen unknown screen hands back in about 15 s, or takes one opt-in Back first.

**Delivers:**
- `win_agent.py serve`: one long-lived loopback agent per seat that runs commands in process, keeps the OCR engine warm and OCRs from memory. `seat2_bridge.py` becomes a thin wrapper around it.
- A new driver verb `wait_change` (block until the picture changes, or a timeout) and a `digest` field on `look` (an exact fingerprint of a 160×90 greyscale downsample).
- `win.call` sends commands to the daemon. It starts the daemon when nothing answers, restarts it when `win_agent.py` has changed, and falls back to one process per command. `MU_PILOT_DAEMON=0` forces the old path.
- `Pilot.look` skips OCR and the PNG write on a frame whose `digest` matches the last one, within limits. The step JSON gains `t` and `timing_ms`.
- `Pilot.idle(poll)`: a wait that ends as soon as the picture changes, used by `_settle`, `wait_for`, `goto`, `jobs.wait_known` and `jobs.wait_menu`.
- Frozen-unknown handling. An UNKNOWN frame whose picture and text have not changed for `UNKNOWN_FROZEN_S` (15 s) hands back right away, or takes one Back if the last known screen opts in with `unknown_back: true`.
- A `policy` (`wait` | `handback`) and `max_s` for each catalogued known-unknown.
- OCR misread folding in `screens.py`: `OCR_WORD_ALIASES` and `fold_glyphs` for tile names. `nearest_screens(frame, catalog)` scores the closest screens, for diagnosis only.
- `python3 -m tools.madden_pilot.corpus`: offline mining of the 626 saved runs. It groups UNKNOWN frames into proposed catalog entries and reports per-hop transition times and per-look timing.

**JR's answers (2026-11-21):**
- **D1:** The persistent agent is a **loopback daemon** reused across CLI calls, so jobs, stepped sessions and spikes all gain. It is not a stdio child per process.
- **D2:** On a frozen unknown, the pilot may press **one Back**, and only when the last known screen opts in (`unknown_back: true`). Otherwise it hands back. Known-unknowns get `wait`/`handback` policies and never a dismiss key.
- **D3:** Classification uses **deterministic OCR folding**. Nearest-screen scoring names the stop and feeds the miner; it never allows a key press.
- **D4:** **A PNG is saved when the picture changed, on every UNKNOWN frame, and for the frame a stop reads.** A look that repeats the previous picture writes JSON only, pointing at the PNG it repeats.

---

## 0. Survey (code facts that set the scope)

| # | Fact (file:line) | Consequence |
|---|---|---|
| S1 | `win.call` runs `python.exe win_agent.py <verb>` once per command over WSL interop (`tools/madden_pilot/win.py:360`, `_run_local` `:330`). `WSL_VSOCK_INTEROP.md:112` measures about 1.1 s of start-up per command and recommends a long-lived agent (§5.4). That step was never built. | Half of every look is process start-up. The daemon removes it and the per-call vsock exposure behind `driver-vsock` (16 runs in `MADDEN_FAILURES.md`). |
| S2 | Across 88 live runs in `data/pilot_runs/`, measured from step-file mtimes on 2026-11-21: the median gap between looks is **2.19 s** (per-run medians 1.9–3.4 s, p90 3–4.8 s), and **25%** of all looks are UNKNOWN. `tier-t-unblock-launch{,2,3}` were 100% UNKNOWN over 44–82 looks, and `2026-11-20_083743_sim-season` was 78%. | Speed and unknown handling are the two levers. These numbers are the baseline the acceptance check compares against. |
| S3 | `seat_url()` defaults to the Seat 2 bridge at `127.0.0.1:17420` whenever it answers (`win.py:150-167`). The bridge also spawns `win_agent.py` once per call (`seat2_bridge.py`, `do_POST`, `subprocess.run`). WSL reaches Windows loopback, so mirrored networking is already in use. | Both seats pay the start-up cost. The daemon has to serve both: Seat 1 on a new port, Seat 2 by turning the bridge into the same daemon. The `/call` JSON protocol already exists and is reused unchanged. |
| S4 | `cmd_look` saves the PNG to the path it is given (a WSL path, so the write crosses the `\\wsl$` share), then `ocr()` reopens that file with `StorageFile` and builds a new `OcrEngine` on every call (`win_agent.py:521-534`, `_ocr`). | The daemon OCRs the in-memory image with a cached engine, and writes the PNG only when asked. |
| S5 | `look` already returns `hash`, the 8×8 aHash (`win_agent.frame_hash`, `framediff.CHANGED_THRESHOLD = 6` at `framediff.py:19`). It is far too coarse to show a changed week digit or clock. | OCR may be skipped only on an exact match of a finer digest (160×90), never on the aHash. |
| S6 | `jobs._frame_sample` (`jobs.py:1711`) deliberately leaves the hash out of the load-stall sample, because load art animates while the load goes nowhere. `wait_menu` uses that sample for its 120 s `LOAD_STALL` (`jobs.py:1642`). | "Frozen" here means pixel-static **and** text-static, which is stricter than the load-stall test. A moving load is never frozen and stays under the existing load-stall rule, which is unchanged. |
| S7 | `Pilot.look` counts UNKNOWN looks against `unknown_limit = 20` (`navigate.py:595-597`) whatever the frame shows. `jobs.patience` raises that limit to the whole wait (`jobs.py:563-570`), and `wait_known` runs inside `patience` (`jobs.py:1630`). | A static unknown screen inside a `wait_known` waits out the full timeout. The frozen rule fixes that in `look`, so every loop gets it. |
| S8 | `catalog["unknowns"]` has 13 known-unknowns (`LAUNCHER_CONSOLE`, `DESKTOP_WINDOW`, `MADDEN_LOAD_ART`, `SIM_ADVANCING`, …). `unknown_signature` only names them in the stop reason (`screens.py:214`, `navigate.py:1308`). | Policies let `LAUNCHER_CONSOLE`/`DESKTOP_WINDOW` hand back on sight, and let loads wait under their own `max_s`. |
| S9 | `screens.norm` only upper-cases and strips punctuation (`screens.py:38`). Measured misreads that cause stops: `MANAGE ROSIER` (`manage-rosier-hub`), `RANCHISE`, and tile names `TUNE-NF1`→`TUNE-NFI` and `TUNE-P4A`→`TUNE-UA` (`tile-not-found`, 3 runs). | Folding a short, measured list of word aliases, plus glyph folding for tile names, removes these. A blanket character fold would risk classifying a frame as the wrong screen, so none is planned. |
| S10 | `MADDEN_FAILURES.md` row `idle-timeout` still lists `MENU_SCREENS` lacking `MAIN_MENU_RAIL` as OPEN. The code already has it (`jobs.py:121`, M-2246/M-2247). | That fix is out of scope. U5 corrects the stale row. |
| S11 | `goto` and `_settle` sleep a fixed `poll` (1.0 s) between looks, and `press` sleeps `wait` (0.6 s) (`navigate.py:623-664`, `:1200-1281`). `step_advance` calls `goto(..., hop_timeout=30, poll=1.0)` (`step_advance.py:1362`). | Once looks are cheap, the fixed sleeps are the main cost. `idle` ends a sleep as soon as the picture changes. |
| S12 | Tests reach Windows only through an injected `driver.call` (`refuse_under_test`, `win.py:90`), and `tests/conftest.py` sets the guard. Tests exist for `win_agent`/`win.call` (`test_madden_pilot_win.py`), the bridge (`test_madden_pilot_seat.py`), navigation (`test_madden_pilot_nav.py`) and classification (`test_madden_pilot_catalog_coverage.py`, `test_madden_pilot_classify_gaps.py`). | Each unit extends its own area's test file. The daemon's spawn must also respect `refuse_under_test`. |
| S13 | Border and rail highlight reads open `frame.png` for pixels (`screens.border_highlight`, `rail_band`). | A look that skips the PNG write must point `frame.png` at the identical earlier PNG, never leave it empty. |

## 1. Scope

**In:**
- The loopback daemon for Seat 1 and Seat 2, the `wait_change` verb, the `digest` field, OCR from memory with a cached engine.
- The `win.call` client: discovery, auto-start, version check, fallback, `MU_PILOT_DAEMON`.
- Hash-first looks (OCR reuse and PNG reuse), timing fields in the step JSON, `Pilot.idle`.
- Frozen-unknown detection, opt-in `unknown_back`, and known-unknown `policy`/`max_s`.
- OCR word aliases, tile glyph folding, `nearest_screens` for diagnosis.
- The offline corpus miner: UNKNOWN clusters, per-hop transition times, look timing.
- Doc updates: `WSL_VSOCK_INTEROP.md` §5.4 status, `MADDEN_PILOT.md`, and the stale `MADDEN_FAILURES.md` row.

**Out (non-goals):**
- **Applying per-hop time budgets to the catalog.** The miner reports them; whether `goto` adopts them is a follow-up decision once the numbers are seen (§8 Q2).
- **Adding the screens the miner finds.** Its output is a candidate list. Each new screen still goes through `MADDEN_PILOT.md` §7, with a person or a spike confirming it.
- **Dismiss keys on known-unknowns, and any key on a "probable" screen** (D2, D3).
- Any change to safety rules: forbidden screens, `confirm_on`, the quit guard, the cover probe, abort gestures. Each keeps its current trigger.
- `record` and `run` stay one process per command (§2.1). `spike.py` and `step_advance.py` are not edited; they gain speed through `win.call` and `Pilot`.
- WSL machine settings (`WSL_VSOCK_INTEROP.md` §6 is JR's).

## 2. Design

### 2.1 The daemon (`win_agent.py serve`)

`python.exe win_agent.py serve [--port N] [--state-file PATH]`:

- Binds `127.0.0.1` only. The default port is `17421` for Seat 1 (`DAEMON_PORT`, overridable with `MU_PILOT_DAEMON_PORT`). The Seat 2 bridge keeps `17420`.
- On start it writes the state file, default `%LOCALAPPDATA%\MuPilot\agent-<session_id>.json`:
  `{"port": 17421, "token": "<32 hex>", "pid": 1234, "session_id": 1, "agent_sha256": "<sha of win_agent.py>", "started": "<iso>"}`.
- `GET /health` → `{"ok": true, "pid", "session_id", "agent_sha256", "user", "python"}`. The same shape as the bridge's, plus `agent_sha256`.
- `POST /call` with header `X-Mu-Token: <token>` and body `{"args": [...], "timeout": s}`. This is the bridge's body unchanged. The answer is the same dict the one-shot `main()` prints. A missing or wrong token → 403 `{"ok": false, "error": "bad token"}`.
- `POST /shutdown` (token required) → `{"ok": true}`, then the process exits.
- One `threading.Lock` runs commands one at a time, as today's one-shot calls already do.
- Verbs served in process: `windows`, `focus`, `look`, `key`, `processes`, `kill`, `wait_change`. `run` and `record` answer 409 `{"ok": false, "error": "one-shot verb", "one_shot": true}`. `win.call` then runs them the old way: a launched Madden must not be the daemon's child, and a 600 s `record` must not hold the lock.
- Dispatch refactor: `run_command(argv) -> dict` is what `main()` already does between parse and print. `main()` and `serve` both call it, so a one-shot call and a daemon call answer identically.
- `abort_requested()` keeps running inside `capture` and `cmd_key` on every command, as today.

New in `look` (one-shot and daemon alike):
- `--digest` adds `"digest": "<sha1 hex of the 160×90 greyscale downsample bytes>"` (`DIGEST_SIZE = (160, 90)`).
- `--no-save` skips writing `--out` and returns `"png": null`. OCR then runs on the in-memory image. `ocr_image(image)` encodes to an `InMemoryRandomAccessStream`, and the `OcrEngine` is cached in a module global.
- `"timing_ms": {"capture": n, "ocr": n, "save": n}` is always returned.

New verb `wait_change --title RE --digest HEX --timeout S [--interval 0.1]`. It captures every `interval` seconds, without OCR or a save, until the digest differs from `HEX` or `timeout` passes. It returns `{"ok": true, "changed": bool, "digest": "<last>", "waited_ms": n}` and respects the abort gestures. `timeout` is capped at `WAIT_CHANGE_MAX_S = 10`.

`seat2_bridge.py` becomes a wrapper: it imports `win_agent` by path and calls `win_agent.serve(port=17420, state_file=...)`. It keeps its current file name, start command and `/health` fields, so Seat 2's setup (`MADDEN_PILOT.md` §9.2) does not change. The bridge has no token today. It gains the same token check, with the token read from the Seat 2 state file. `win.py` reads that file through `MU_SEAT2_STATE` (default `/mnt/c/Users/MuAgent/AppData/Local/MuPilot/agent-<sid>.json`; R4).

### 2.2 The client (`win.call`)

Order of transports in `call(cmd, timeout)`:
1. `refuse_under_test(cmd)`, unchanged and still first.
2. Seat 2 bridge if `seat_url()` answers (unchanged rule). Requests now carry the token.
3. Otherwise, if `MU_PILOT_DAEMON` is not `"0"`: `daemon_url()`.
   - Read the Seat 1 state file (`DAEMON_STATE`, WSL path via `wslpath`), then `GET /health` with a 0.5 s timeout.
   - If `agent_sha256` differs from the local `win_agent.py`'s sha, `POST /shutdown` and start a new daemon.
   - If nothing answers, start one with `subprocess.Popen([pythonw.exe, win_agent.py, "serve"], start_new_session=True, stdin/stdout/stderr=DEVNULL)` and poll `/health` for up to `DAEMON_START_S = 8`.
   - The start is guarded by `refuse_under_test(["serve"])` (`serve` joins `TEST_FORBIDDEN_VERBS`).
4. If the daemon answers 409 `one_shot`, or no daemon could be reached: today's `_run_local` path, with its read-only retry rule unchanged.

Retry rule: a `key` sent to the daemon is **never** re-sent after a connection failure, the same as today. A read verb (`RETRYABLE_VERBS` plus `wait_change`) may go once to the fallback path after a daemon connection failure. Each daemon start or fallback prints one `[pilot] daemon: …` line, so runs show which transport they used.

`win.transport_info() -> {"transport": "daemon"|"bridge"|"spawn", "url", "agent_sha256"}` lets `Pilot` record the transport in `stop.json`.

### 2.3 Hash-first looks (`Pilot.look`)

`look` always asks for `--hash --digest --ocr`. When the previous look's frame is *reusable*, it asks for `--no-save` and no `--ocr` first, then decides:

- A frame is **reusable** when all hold:
  - the previous look recorded a `digest`;
  - the previous screen is not in `GAME_STATE_SCREENS`, and is not UNKNOWN with `last_known` in `GAME_STATE_SCREENS` (clocks and scorebugs always get fresh OCR);
  - fewer than `OCR_REUSE_MAX = 3` looks in a row have reused;
  - the caller did not pass `look(fresh=True)`.
- If the new `digest` equals the previous one, the frame reuses the previous `lines`/`words`/classification, and `frame.png` points at the previous PNG. The step JSON is written with `"repeat_of": <step>` and no new PNG (D4).
- If the digest differs, a second, full call (`--ocr`, saved) runs. A hit costs one cheap call. A miss costs one cheap and one full call, which is worse than today only on a miss. U2's timings and the spike (R1) measure the hit rate, and `MU_PILOT_HASH_FIRST=0` turns this off.
- The cover probe, forbidden-screen stop and `_CLEAR_LOADED_SCREENS` handling run on reused frames exactly as on fresh ones. A reused frame has the same classification as the frame it repeats, so none of their inputs change.

Every step JSON gains `"t": <unix seconds>`, `"timing_ms": {...}` (driver plus `"classify"`), and `"transport"`.

### 2.4 Change-driven waits (`Pilot.idle`)

`Pilot.idle(poll)`:
- If the last frame has a digest and the transport is the daemon or bridge, call `wait_change --digest D --timeout poll`.
- Otherwise call `self.sleep(poll)`.

It never raises on a driver error: it falls back to `sleep`. It replaces `self.sleep(poll)` in `wait_for`, `_settle`, and `goto`'s UNKNOWN branch, and `pilot.sleep(poll)` in `jobs.wait_known` and `jobs.wait_menu`. `press`'s `wait` stays a plain sleep, because a press needs its settle time even when the first frame after it changes.

### 2.5 Unknown screens

New constants in `navigate.py`: `UNKNOWN_FROZEN_S = 15.0`, `UNKNOWN_FROZEN_MIN_LOOKS = 3`.

In `look`, for an UNKNOWN frame:
1. `name, entry = unknown_signature(frame, catalog)`.
2. **Known-unknown with `policy: "handback"`:** stop `Unknown` right away, with `info["unknown_policy"] = "handback"`.
3. **Known-unknown with `policy: "wait"`:** the look does not count toward the frozen rule. A separate clock stops `Unknown` after the entry's `max_s` (default: today's `unknown_limit` behaviour).
4. **No signature:** track `(digest, normalised lines)`. When both are unchanged for at least `UNKNOWN_FROZEN_MIN_LOOKS` looks **and** `UNKNOWN_FROZEN_S` seconds, the frame is **frozen**.
   - If `self.spec(self.last_known).get("unknown_back")` is true, `self.recovery_ok` is true, and no Back has been tried for this frozen frame: set `self.recover_back = True` and return. The calling loop presses `back` once and looks again.
   - Otherwise: stop `Unknown` with reason `frozen unrecognised screen for {s:.0f}s (no change in picture or text)`. `info["frozen"] = true`, `info["nearest"] = nearest_screens(frame, catalog)[:3]`.
5. A changing UNKNOWN frame keeps today's `unknown_limit`/`patience` behaviour, unchanged.

`recovery_ok` is set only inside `goto`, `jobs.wait_known` and `jobs.wait_menu`, through `with pilot.recovering():`. Those three loops check `pilot.recover_back` after each look, press `back` once (normal `press`, so `forbidden_keys` still applies) and clear it. `confirm_on`, `highlight` and every other look never act on it.

Catalog additions (U4):
- `unknown_back: true` on a short list of screens where Back has been measured as safe and as leaving to a known parent. The first list comes from `MADDEN_PILOT.md` §4 routes whose exit is `back`, excluding every hub, `FRANCHISE_LANDING` (Back opens EXIT MADDEN) and every `GAME_STATE_SCREENS` entry. U4 lists the screens it marks in its report. **No screen carries it unless its `back` exit is already in the catalog.**
- `policy` and `max_s` on each of the 13 unknowns:
  - `handback`: `LAUNCHER_CONSOLE`, `DESKTOP_WINDOW`, `MAIN_MENU_OTHER_MODE`.
  - `wait`, with `max_s` from the miner's measured durations (U5 runs after U4, so U4 uses 120 s for loads and 30 s for `MENU_FRAGMENT`/`BLANK_FRAME`/`PROBE_OVERLAY`). U4 lists each choice in `MADDEN_PILOT.md` §3.1.

### 2.6 OCR folding and nearest screens (`screens.py`)

- `OCR_WORD_ALIASES = {"ROSIER": "ROSTER", "RANCHISE": "FRANCHISE", "ADVANCEWEEK": "ADVANCE WEEK", "COACHCENTRAL": "COACH CENTRAL"}`. It holds measured misreads only, each with its run in a comment. `Frame.__init__` applies it to each OCR word and line, whole words only, and keeps the raw text in `frame.raw_lines`.
- `fold_glyphs(s)` maps `I→1`, `O→0`, `S→5`, `B→8`, `Z→2` and is applied to both sides. `label_match` uses it only when the pattern carries a digit and a `-` (tile names such as `TUNE-NF1`). No other label changes.
- `nearest_screens(frame, catalog, top=3) -> list[{"screen", "score", "matched", "missing"}]` scores each screen as matched required words ÷ required words (the `all` words plus 1 if `any` is satisfied), with any `none` hit setting the score to 0. **No caller may use it to authorize a key** (D3). The docstring says so, and a test asserts `navigate.py` uses it only inside `stop`'s `info`.
- Guard: `test_madden_pilot_catalog_coverage.py` re-classifies every saved reference frame. Folding must leave each one's screen unchanged, except frames that were UNKNOWN because of a listed misread.

### 2.7 The corpus miner (`tools/madden_pilot/corpus.py`)

`python3 -m tools.madden_pilot.corpus {unknowns|edges|timing} [--runs data/pilot_runs] [--out data/pilot_corpus] [--since YYYY-MM-DD]`:
- **unknowns:**
  - Reads every `steps/*_UNKNOWN.json`, normalises its OCR to a token set (`screens.norm`, words of 3+ characters, minus digits-only tokens), and groups frames greedily by Jaccard ≥ 0.6.
  - Per group: count, runs, the most common tokens, two example PNG paths, the known-unknown signature it already matches (if any) and the top `nearest_screens` entry.
  - Writes `unknowns.json` plus `unknowns.md`, sorted by count. Groups already covered by a signature are listed last.
- **edges:** consecutive step files with different screens → `(from, to, seconds)` from mtimes (and from `t` once U4 lands). Reports p50/p90/p99/n per edge as `edges.json`/`.md`.
- **timing:** per-run median and p90 look gap and UNKNOWN share (the S2 table), plus `timing_ms` breakdowns where present. Its output is the before/after comparison for the acceptance check.

It reads files only, never imports `win`, and runs under the test guard.

## 3. Risks and unknowns

| # | Risk or unknown | How we find out | If it goes wrong |
|---|---|---|---|
| R1 | Madden menus may animate (backgrounds, tickers), so consecutive frames are rarely byte-identical at 160×90 and hash-first looks rarely hit. | Spike S-A measures the hit rate on a hub, a list and a load. | Keep the daemon, `idle` and the unknown work, set `MU_PILOT_HASH_FIRST` off by default, and try a digest of the UI band (`header_band.py`) in a follow-up. |
| R2 | A `pythonw.exe` started from WSL may die when the WSL process that started it exits. | Spike S-B starts `serve` from a short-lived WSL shell, exits, then hits `/health`. | Start it through `cmd.exe /c start "" /b pythonw.exe …`. If that also dies, a logon Scheduled Task starts it (JR's step, documented), and `win.call` only connects. |
| R3 | A Madden menu that is truly static could be called frozen and hand back where waiting would have worked (for example a slow modal). | The miner's `unknowns` groups, plus 15 s being well above every measured settle time in `edges`. | Raise `UNKNOWN_FROZEN_S`, or give the screen a known-unknown entry with `policy: wait`. The fallback is a hand-back with nothing pressed, so it is safe. |
| R4 | Seat 2 runs as user `MuAgent`. The WSL user may not be able to read its `%LOCALAPPDATA%` for the token. | U1 tests the path rule with a fake. U2 checks the path on the box during the S-B spike. | Seat 2's state file goes to `C:\Madden27Modding\MuPilot\state\` (world-readable, loopback-only token), via `--state-file`. |
| R5 | A stale daemon could keep serving old `win_agent.py` code after a commit. | `agent_sha256` is checked on every connect (§2.2). | It is shut down and restarted automatically. `MU_PILOT_DAEMON=0` is the manual escape. |
| R6 | OCR from an in-memory stream could read differently from OCR of the saved PNG. | U1 test: the same synthetic image through both paths gives identical words. Spike S-A compares 20 live frames both ways. | Keep the PNG round-trip for OCR. The speed gain from S1 and S5's cached engine remains. |
| R7 | Folding (`OCR_WORD_ALIASES`, `fold_glyphs`) could make two screens or two tiles match the same frame. | The catalog coverage test (§2.6), plus a test that no two existing `TUNE-*` saves fold to the same name. | Drop the offending alias. The list is short and each entry is measured. |

**Spike first** (before wave 1, about 30 minutes on the PC, by the `/madden` agent under `CLAIM · Madden PC`, with nothing pressed in game):
- **S-A:** with Madden on a hub, a list screen and a load, run a throwaway script that grabs 30 frames at 0.5 s and reports how many consecutive pairs have identical 160×90 digests. It also compares in-memory OCR with PNG OCR on 20 frames, and times start-up vs capture vs OCR for one `look`. This answers R1 and R6, and confirms S1's 1.1 s.
- **S-B:** start a minimal loopback server with `pythonw.exe` from a short-lived WSL shell, exit the shell, and check that `/health` still answers. Also check that `/mnt/c/Users/MuAgent/AppData/Local` is readable from WSL. This answers R2 and R4.

If S-A finds a hit rate under 20%, the hash-first part of U4 ships switched off (R1). The rest of the plan does not change.

## 4. Tests (synthetic, no live DB)

- `tests/test_madden_pilot_agent_serve.py` (new, U1):
  - `run_command` gives the same dict as one-shot `main()` for each verb, against fake win32/mss modules.
  - `/call` without the token → 403.
  - `run`/`record` → 409 `one_shot`.
  - The lock serialises two concurrent calls.
  - `/shutdown` exits.
  - The state file holds port, token, pid and sha.
  - `wait_change` returns `changed` on the first differing digest and times out at `--timeout`, capped at 10 s.
  - `look --digest` is stable for identical images and differs on a 1-pixel change in a 160×90 cell.
  - `look --no-save` writes no file.
  - In-memory OCR and PNG OCR return identical words (with a fake OCR engine that records its input bytes).
- `tests/test_madden_pilot_seat.py` (extend, U1): the bridge serves through `win_agent.serve` and requires the token. `/health` keeps its old fields.
- `tests/test_madden_pilot_win.py` (extend, U2):
  - `call` prefers the bridge, then the daemon, then spawn.
  - A sha mismatch triggers `/shutdown` and a restart.
  - No answer within `DAEMON_START_S` falls back to spawn.
  - `MU_PILOT_DAEMON=0` skips the daemon.
  - `key` is never re-sent after a daemon connection failure; `look` is sent once to the fallback.
  - 409 `one_shot` goes to spawn.
  - The daemon spawn is refused under test without the allow flag.
  - `transport_info` reports the transport used.
- `tests/test_madden_pilot_ocr_fold.py` (new, U3):
  - Each alias folds whole words only (`ROSIERS` is not folded), and `raw_lines` keeps the original.
  - `TUNE-NFI` matches the pattern `TUNE-NF1`, and `TUNE-UA` matches `TUNE-U4`, but not `TUNE-P4A`.
  - Non-tile labels are unaffected.
  - `nearest_screens` ranks the true screen first on frames with one missing word, and scores a `none` hit 0.
- `tests/test_madden_pilot_catalog_coverage.py` (extend, U3): every saved reference frame keeps its screen after folding. The `MANAGE ROSIER` hub frame now classifies as its hub.
- `tests/test_madden_pilot_hash_first.py` (new, U4):
  - With a fake driver, an identical digest reuses OCR and the PNG (`repeat_of` set, `frame.png` the earlier file).
  - A differing digest makes the full call.
  - `GAME_STATE_SCREENS` never reuse.
  - The reuse cap forces fresh OCR on the 4th look.
  - `fresh=True` forces OCR.
  - `MU_PILOT_HASH_FIRST=0` disables reuse.
  - The step JSON carries `t`, `timing_ms` and `transport`.
  - `idle` calls `wait_change` with the last digest and falls back to `sleep` on a driver error.
- `tests/test_madden_pilot_unknowns.py` (new, U4):
  - A static unknown with no signature stops `Unknown` after 15 s **and** 3 looks, with `frozen` and `nearest` in `info`.
  - A changing unknown keeps today's `unknown_limit`.
  - `unknown_back` causes exactly one Back, only inside `recovering()`, then a stop if still frozen.
  - No Back happens outside `goto`/`wait_known`/`wait_menu`.
  - A `handback` signature stops on the first look.
  - A `wait` signature stops after `max_s`, not after `unknown_limit`.
  - A frozen frame under `confirm_on` never presses.
  - Every catalog screen with `unknown_back` has a `back` exit and is not a hub, `FRANCHISE_LANDING` or a game screen.
- `tests/test_madden_pilot_corpus.py` (new, U5), on a synthetic `pilot_runs` tree in `tmp_path`:
  - Grouping by Jaccard, and signature-covered groups sorted last.
  - Edge durations from mtimes and `t`.
  - Timing medians and the UNKNOWN share.
  - The tool never imports `tools.madden_pilot.win`.

Run with `pytest -m "not integration" tests/test_madden_pilot_agent_serve.py tests/test_madden_pilot_seat.py tests/test_madden_pilot_win.py tests/test_madden_pilot_ocr_fold.py tests/test_madden_pilot_catalog_coverage.py tests/test_madden_pilot_hash_first.py tests/test_madden_pilot_unknowns.py tests/test_madden_pilot_corpus.py`, plus the existing `tests/test_madden_pilot_nav.py tests/test_madden_pilot_jobs.py tests/test_madden_pilot_step_advance.py tests/test_madden_pilot_spike.py` as regression checks. There are no integration tests: nothing touches a database.

**Acceptance on the PC (after wave 2, by the `/madden` agent, recorded in the plan):**
- A `sim-season --to "week 2"` on a `CAREER-TUNE-*` clone, with the same job run with `MU_PILOT_DAEMON=0 MU_PILOT_HASH_FIRST=0` before it.
- `corpus timing` compares the two runs.
- The target is a median look gap of 1.2 s or less, against 2.2 s today (an estimate from S1 and S5).

## 5. Work breakdown

Shared files (orchestrator only, never owned by a unit): `PROJECT_SPEC.md`, this plan, `CLAUDE.md`.

### U1: The daemon (Windows side)

- **Owns:**
  - `tools/madden_pilot/win_agent.py`
  - `tools/madden_pilot/seat2_bridge.py`
  - `tests/test_madden_pilot_agent_serve.py` (new)
  - `tests/test_madden_pilot_seat.py`
- **Reads:**
  - `WSL_VSOCK_INTEROP.md` §5.4
  - `tools/madden_pilot/win.py` (`_call_seat`, `convert_args`)
  - `MADDEN_PILOT.md` §9.2
  - this plan §2.1
- **Depends on:** none
- **Done when:** `serve`, `run_command`, `wait_change`, `look --digest/--no-save` with `timing_ms`, in-memory OCR with a cached engine, and token, state-file and `/shutdown` handling exist exactly as in §2.1. The bridge wraps `serve` and keeps its start command and `/health` fields.
- **Verify:** `pytest -m "not integration" tests/test_madden_pilot_agent_serve.py tests/test_madden_pilot_seat.py tests/test_madden_pilot_win.py` passes.

### U2: The client (WSL side)

- **Owns:**
  - `tools/madden_pilot/win.py`
  - `tests/test_madden_pilot_win.py`
  - `docs/reference/WSL_VSOCK_INTEROP.md`
- **Reads:**
  - this plan §2.1–2.2
  - `tools/madden_pilot/win_agent.py` (current one-shot behaviour)
  - `tests/conftest.py`
- **Depends on:** none (builds against §2.1's protocol)
- **Done when:**
  - `call` routes bridge → daemon → spawn as in §2.2, with auto-start, sha check, `MU_PILOT_DAEMON`, the token header, the retry rule, `serve` in `TEST_FORBIDDEN_VERBS`, and `transport_info()`.
  - `WSL_VSOCK_INTEROP.md` §5.4 says it is built and how to turn it off.
- **Verify:** `pytest -m "not integration" tests/test_madden_pilot_win.py tests/test_madden_pilot_seat.py tests/test_madden_pilot_machine.py` passes.

### U3: OCR folding and nearest screens

- **Owns:**
  - `tools/madden_pilot/screens.py`
  - `tests/test_madden_pilot_ocr_fold.py` (new)
  - `tests/test_madden_pilot_catalog_coverage.py`
- **Reads:**
  - `MADDEN_FAILURES.md` rows `manage-rosier-hub`, `tile-not-found`
  - `tests/test_madden_pilot_classify_gaps.py`
  - this plan §2.6
- **Depends on:** none
- **Done when:** `OCR_WORD_ALIASES`, `Frame.raw_lines`, `fold_glyphs` (tile labels only) and `nearest_screens` exist as in §2.6, and every reference frame's classification is unchanged apart from the listed misreads.
- **Verify:** `pytest -m "not integration" tests/test_madden_pilot_ocr_fold.py tests/test_madden_pilot_catalog_coverage.py tests/test_madden_pilot_classify_gaps.py tests/test_madden_pilot_nav.py` passes.

### U4: Hash-first looks, change-driven waits, unknown screens

- **Owns:**
  - `tools/madden_pilot/navigate.py`
  - `tools/madden_pilot/jobs.py` (only `wait_known`, `wait_menu`, `patience`)
  - `tools/madden_pilot/catalog.json`
  - `docs/reference/MADDEN_PILOT.md`
  - `tests/test_madden_pilot_hash_first.py` (new)
  - `tests/test_madden_pilot_unknowns.py` (new)
- **Reads:**
  - this plan §2.3–2.5
  - `tools/madden_pilot/screens.py` (`unknown_signature`, `nearest_screens` from U3)
  - `tools/madden_pilot/win.py` (`transport_info` from U2)
  - `tests/test_madden_pilot_nav.py`
  - `tests/test_madden_pilot_jobs.py`
- **Depends on:** U1, U2, U3 (uses `digest`/`wait_change`, `transport_info`, `nearest_screens`)
- **Done when:**
  - `look` does hash-first reuse with `repeat_of`, `t`, `timing_ms` and `transport`.
  - `idle` replaces the fixed polls named in §2.4.
  - The frozen-unknown rule, `recovering()`/`recover_back`, and known-unknown `policy`/`max_s` work as in §2.5.
  - The catalog carries `policy`/`max_s` on all 13 unknowns and `unknown_back` on the listed screens.
  - `MADDEN_PILOT.md` §1, §3.1 and §5.7 describe all of it.
- **Verify:** `pytest -m "not integration" tests/test_madden_pilot_hash_first.py tests/test_madden_pilot_unknowns.py tests/test_madden_pilot_nav.py tests/test_madden_pilot_jobs.py tests/test_madden_pilot_step_advance.py tests/test_madden_pilot_step_jobs.py tests/test_madden_pilot_spike.py tests/test_madden_pilot_cover.py tests/test_madden_pilot_splash.py` passes, and `python3 -m tools.madden_pilot sim-season --help` still runs.

### U5: Corpus miner

- **Owns:**
  - `tools/madden_pilot/corpus.py` (new)
  - `tests/test_madden_pilot_corpus.py` (new)
  - `docs/reference/MADDEN_FAILURES.md`
- **Reads:**
  - this plan §2.7, S2, S10
  - `tools/madden_failures.py` (how it walks `data/pilot_runs`)
  - `tools/madden_pilot/screens.py` (`norm`, `unknown_signature`, `nearest_screens`)
- **Depends on:** U3 (`nearest_screens`)
- **Done when:**
  - The three subcommands write their JSON and Markdown as in §2.7.
  - A real run over `data/pilot_runs` produces `data/pilot_corpus/unknowns.md`, `edges.md` and `timing.md`; its top five UNKNOWN groups are pasted into the unit report.
  - The stale `MAIN_MENU_RAIL` text in `MADDEN_FAILURES.md`'s `idle-timeout` row is marked FIXED (`jobs.py:121`).
- **Verify:** `pytest -m "not integration" tests/test_madden_pilot_corpus.py` passes, and `python3 -m tools.madden_pilot.corpus timing --runs data/pilot_runs` prints a median look gap near 2.2 s.

## 6. Waves

| Wave | Units | Needs merged first | Why together |
|---|---|---|---|
| 1 | U1, U2, U3 | — (spikes S-A/S-B first) | Separate files. U1 and U2 meet only at §2.1's fixed HTTP protocol, and U3 is independent. |
| 2 | U4, U5 | U1, U2, U3 | U4 uses the digest, `wait_change`, `transport_info` and `nearest_screens`. U5 uses `nearest_screens`. They share no file. |

**File ownership check:**

| File | Unit |
|---|---|
| `docs/reference/MADDEN_FAILURES.md` | U5 |
| `docs/reference/MADDEN_PILOT.md` | U4 |
| `docs/reference/WSL_VSOCK_INTEROP.md` | U2 |
| `tests/test_madden_pilot_agent_serve.py` | U1 |
| `tests/test_madden_pilot_catalog_coverage.py` | U3 |
| `tests/test_madden_pilot_corpus.py` | U5 |
| `tests/test_madden_pilot_hash_first.py` | U4 |
| `tests/test_madden_pilot_ocr_fold.py` | U3 |
| `tests/test_madden_pilot_seat.py` | U1 |
| `tests/test_madden_pilot_unknowns.py` | U4 |
| `tests/test_madden_pilot_win.py` | U2 |
| `tools/madden_pilot/catalog.json` | U4 |
| `tools/madden_pilot/corpus.py` | U5 |
| `tools/madden_pilot/jobs.py` | U4 |
| `tools/madden_pilot/navigate.py` | U4 |
| `tools/madden_pilot/screens.py` | U3 |
| `tools/madden_pilot/seat2_bridge.py` | U1 |
| `tools/madden_pilot/win.py` | U2 |
| `tools/madden_pilot/win_agent.py` | U1 |

No path appears twice.

## 7. Spec changes when built

- Repository Layout, `tools/madden_pilot/`:
  - `win_agent.py`: the `serve` daemon, `wait_change`, `look --digest/--no-save`, `timing_ms`, `run_command`.
  - `win.py`: bridge → daemon → spawn, `MU_PILOT_DAEMON`, `MU_PILOT_DAEMON_PORT`, `transport_info`.
  - `seat2_bridge.py`: now wraps `win_agent.serve`, token required.
  - `navigate.py`: hash-first looks, `idle`, the frozen-unknown rule, `recovering`, `UNKNOWN_FROZEN_S`, `OCR_REUSE_MAX`, step JSON `t`/`timing_ms`/`transport`/`repeat_of`.
  - `screens.py`: `OCR_WORD_ALIASES`, `fold_glyphs`, `nearest_screens`, `Frame.raw_lines`.
  - `catalog.json`: `unknowns[*].policy`/`max_s`, `screens[*].unknown_back`.
  - New `corpus.py`.
- Repository Layout, `tests/`: the four new test files.
- Repository Layout, `data/`: `data/pilot_corpus/` (miner output, git-ignored if `data/pilot_runs/` is).
- The Madden pilot paragraph (line 1006): the transport order and the unknown-screen rules, in one or two sentences each.

## 8. Decisions for JR

| # | Question | Recommendation |
|---|---|---|
| Q1 | `UNKNOWN_FROZEN_S = 15` s before a frozen unknown hands back. Shorter is faster but more likely to hand back on a slow static modal. | 15 s. It is about 5× today's measured settle time per hop. The miner's `edges` report can tighten it later. |
| Q2 | Should `goto` adopt per-hop budgets from the miner now, or after JR has seen the `edges` report? | After. This plan only reports them; a follow-up applies them. |
| Q3 | The Seat 2 bridge gains a token check, so a caller that hits `127.0.0.1:17420` without the token stops working. Only `win.py` calls it today (`tools/mod_check` goes through `win.call`). | Accept. It is loopback-only, but the daemon can press keys, so it should not answer any local process. |
| Q4 | Run the two spikes (about 30 min of PC time) before wave 1, or build wave 1 first and spike before wave 2? | Spike first. S-B can change how U2 starts the daemon. |

## 9. Build log

| Unit | Wave | Branch | Worktree | Result | Merge |
|---|---|---|---|---|---|
| U1 | 1 | `pilot-u1-daemon` | `~/.local/share/opencode/worktree/404d9f/u1-daemon` | merged (`9cc2e350`, fix `f9c7287a`); verify 131 passed, 1 skipped | `3b115112`, fix `b8eff9fd` |
| U2 | 1 | `pilot-u2-client` | `~/.local/share/opencode/worktree/404d9f/u2-client` | merged (`aaf52ab7`); verify 129 passed, 1 skipped | `0f042474` |
| U3 | 1 | `pilot-u3-ocr-fold` | `~/.local/share/opencode/worktree/404d9f/u3-ocr-fold` | merged (`5539bda2`, fix `ec2494db`); verify 286 passed | `c8728daf` |
| U5 | 2 | `pilot-u5-corpus` | `~/.local/share/opencode/worktree/404d9f/u5-corpus` | merged (`d6176677`); verify 11 passed; real corpus median look gap 2.27 s | `787c1f73` |
| U4 | 2 | `pilot-u4-hash-first` | `~/.local/share/opencode/worktree/404d9f/u4-hash-first` | merged (`3e2262b5`, fix `70e2c79b`); verify 699 passed | `af2459d0` |
| W2-F1 (audit fixes) | 2 | `w2f1-daemon-fixes` | `~/.local/share/opencode/worktree/404d9f/w2f1-daemon-fixes` | merged (`3695d5e2`, de-flake `56f1187d`); verify 174 passed, 1 skipped | `12728051`, `6f2b7686` |

**As built / deviations.** *(orchestrator, `build-pilot-speed`, 2026-11-21)*
- **S-B run before wave 1, on the box; S-A deferred to before wave 2.** S-B (both halves) answered from WSL with nothing pressed in game: a `pythonw.exe` started as `cmd.exe /c start "" /b <pythonw> <script>` **outlives the WSL shell that started it** (the shell was killed and `/health` still answered), so R2's fallback (a logon Scheduled Task) is not needed and U2 starts the daemon exactly as §2.2 says. `/mnt/c/Users/MuAgent/AppData/Local` is **Permission denied** from the WSL user, so R4's fallback holds: **Seat 2's state file goes to `C:\Madden27Modding\MuPilot\state\`**, not `%LOCALAPPDATA%` (U1 uses that path for Seat 2's default; Seat 1 keeps `%LOCALAPPDATA%\MuPilot`).
- **S-A (digest hit rate, in-memory vs PNG OCR, one-look timing split) needs Madden on a hub, a list and a load, and `Madden PC-1` was still formally claimed by `unlock-mod-verify` (M-2418/M-2443) with its r3 tuning run's files stopped at 08:43.** It therefore runs between wave 1 and wave 2, before U4, which is the only unit its result can change (R1: hash-first ships switched off if the hit rate is under 20%). U1–U3 do not read it.

**Wave 1 as built.**
- **U1** (`win_agent.py`, `seat2_bridge.py`): §2.1 as written. `look --no-save` still requires `--out` (the client always passes it); `/call` answers 504 if the body's `timeout` passes but the command keeps its lock and is not killed, because a press cannot be interrupted; the state file also honours `MU_PILOT_STATE_DIR`. **Fix after U2's review (`f9c7287a`):** a thin `serve` wrapper broke Seat 2's `run`/`record` (409 `one_shot`, and re-running them in Seat 1 would launch Madden on the wrong desktop), so the bridge runs those two as its own child inside Seat 2, exactly as the pre-daemon bridge did, and hands every other request to `win_agent`'s handler.
- **U2** (`win.py`): §2.2 as written. `serve` joins `TEST_FORBIDDEN_VERBS` with a `MU_ALLOW_WIN_IN_TESTS=1` opt-in so the auto-start is testable against a fake interpreter; under test the daemon is used only when `MU_PILOT_DAEMON=1`, so no existing test can start a real agent just because the variable is unset; a daemon restart waits briefly for the port (`DAEMON_STOP_WAIT_S = 2`) so it is not raced by the old agent; `MU_PILOT_DAEMON_STATE` repoints the Seat 1 state file (PC2).
- **U3** (`screens.py`): folded into the catalog's own guards as above. **Two deviations, both recorded in code.** `RANCHISE→FRANCHISE` is measured but **dropped** under R7: replaying all 11,560 saved corpus frames showed it turns `MAIN_MENU_OTHER_MODE`'s frame into a `MAIN_MENU` screen whose exit is `confirm FRANCHISE` — a press on a panel the catalog says is not the Franchise page. And `A→4` was added to `fold_glyphs`, because §4's own required example (`TUNE-UA` matches `TUNE-U4`) cannot be expressed by §2.6's five pairs; no existing clone name merges with another (tested). With those, the replay changes **no** frame's class. Its two follow-ups fixed `tests/test_madden_pilot_playeredit.py`, which asserted the raw misread, and replaced `test_madden_pilot_catalog_coverage.py`'s hard `PORTS` count (already failing on main when the wave started) with the property it meant.

**Wave 2 as built.**
- **U4** (`navigate.py`, `jobs.py`, `catalog.json`, `MADDEN_PILOT.md`): §2.3–§2.5. A cheap look that the driver refuses falls through to the full one (an optimisation never ends a run); `repeat_of` names the step that owns the PNG, not always `step-1`; the cover probe **copies** a reused frame's PNG instead of moving it; `idle` never adopts the changed digest (the next look must take the full path); a frame with no digest is never frozen. The catalog carries **14** known-unknowns with a `policy`/`max_s` and **10** `unknown_back` screens — the extra entries beyond §2.5's list are `FRANCHISE_PATCHING_PROGRESS` (the `FAS PORTS` progress load U3 pinned, `MADDEN_LOAD_ART` cannot take it because its `none` carries `FRANCHISE`) and `PRACTICE_TYPE` (a staff-decision menu nobody presses, given the 30 s bucket rather than a load's 120 s). `jobs.wait_menu` gained `defer_unknown_wait()` so its own `--load-stall` timer and `load_stall` evidence still win over a catalogued `max_s` (S6 keeps the stall rule unchanged); `wait_known`/`wait_menu` tolerate a stand-in pilot without the new methods. Four lines of `tests/test_madden_pilot_catalog_coverage.py` (not the one foreseen) were needed and are reviewed above.
- **U5** (`corpus.py`, `MADDEN_FAILURES.md`): §2.7. `--dry-run` sessions are **skipped by default** (their steps are written in one burst: no look gap and synthetic UNKNOWN frames), with `--include-dry-runs` to mine them; including them would read 1.88 s / 22.1 % UNKNOWN, excluding them reproduces S2 exactly (2.27 s / 24.0 %, per-run medians 1.96–3.51 s). Gaps ≥ `MAX_GAP_S` 600 s are counted apart. The `idle-timeout` row is marked FIXED with the line numbers verified in this tree (`MENU_SCREENS` at `jobs.py:120`, not the cited `:112`), and `tile-not-found` now states what the fold fixes and why `TUNE-P4A`→`TUNE-UA` cannot be folded.
- **W2-F1** (the auditor's wave-1 review, `audit-c1` M-2459): **F1** the listening socket is exclusive (`SO_EXCLUSIVEADDRUSE`; a bind failure is one JSON line and exit 1) and the client never starts a second daemon on a held port; **F2** `/health` reports `busy_s`, and a daemon busy past `2 × (wait + 5)` s is shut down and the call runs one-shot; **F3** `/shutdown` takes `COMMAND_LOCK` for up to 10 s and answers 409 `busy` instead of severing a `key --hold`; **F5** the state file and default port carry a digest of `win_agent.py`'s **path**, so two checkouts get one daemon each (this is the one place the built code differs from §2.1's fixed `17421`/`agent-<sid>.json`: both still hold for a single checkout, and `MU_PILOT_DAEMON_PORT`/`--port`/`--state-file` still win); **F4** a stale Seat 2 bridge is logged once and never restarted; **L1** a non-loopback `Host` is refused; **L2** a bad `Content-Length` is 400. A follow-up made the F2/F3 tests load-independent after one full-suite flake (675 test executions under load, 0 failures).

**Open after the build (both need the PC, and neither was run: `Madden PC-1` stayed claimed by `unlock-mod-verify`, so no frame was captured and nothing was pressed).**
- **S-A** — the digest hit rate, in-memory vs PNG OCR and the one-look timing split. A throwaway script is ready (`/tmp/opencode/spike_sa.py`; it takes Madden's current screen as its input and never presses a key). **R1's 20 % floor is therefore unmeasured**: hash-first ships with `MU_PILOT_HASH_FIRST` defaulting **on**, which is safe regardless (a reuse requires a byte-identical 160×90 digest, and `OCR_REUSE_MAX` 3 forces a fresh read), but whether it *pays* is unproven until S-A or the acceptance run measures it. Flipping the default is one constant (`navigate.HASH_FIRST`).
- **The acceptance run** (§4): `sim-season --to "week 2"` on a `CAREER-TUNE-*` clone, once with `MU_PILOT_DAEMON=0 MU_PILOT_HASH_FIRST=0` and once with the new path, compared by `corpus timing`; target a median look gap ≤ 1.2 s against the measured 2.27 s baseline. Owner: whoever next takes `CLAIM · Madden PC-1` (a `/madden` session).
- **Proved live instead, with no key pressed and no frame read:** `win.call(["processes", …])` auto-started the daemon, answered through it, and after the audit fixes correctly detected the old agent as stale, shut it down and started the per-checkout one on 17424 — so the spawn path, the state file, the sha check and the WSL↔Windows path digest all work on the real box.
