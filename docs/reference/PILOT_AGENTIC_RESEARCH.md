# Madden Pilot: Agentic Architecture Research (Dec 2026)

> **Retired-API note (2026-12-16, `OPEN_DECISIONS` D49).** The paid Gemini Developer API was retired on 2026-12-16.
> References below to Gemini 3.8 Flash pricing/cloud VLM options or a `gemini:` backend are historical; the cloud/Go VLM
> option is OpenCode Go DeepSeek V4.1 Flash 1214 (`deepseek:deepseek-flash`) or explicit local Ollama, and the companion
> plan now has no `gemini:` provider or paid Gemini arm.

**Status:** research report (no code, no PC). Companion plan: [`PILOT_AGENTIC_PLAN.md`](../not_started/PILOT_AGENTIC_PLAN.md).
**Author:** deepseek-v4.1-flash (`pilot-agentic-research`), 2026-12-16, for HANDOFF M-5103 / JR's 2026-12-16 direction ("refactor Madden pilot to be more agentic so it is faster and misses fewer pitfalls").
**Scope:** the deterministic pilot in `tools/madden_pilot/` (`/madden`, `/steer`, the guarded `/madden-spike` loop), its recurring failure modes, a design for a more agentic pilot, and Dec-2026 research on GUI-agent models, local VLMs, latency and cost.

---

## 1. Summary and recommendation

The pilot is not short of safety or effort; it is short of **generalisation and exception handling**. It is an extremely careful deterministic state machine keyed on exact OCR words and pixel-template proofs. When a frame matches the catalogued shape, it is fast (~0.4 s a look; median capture 71 ms, CPU OCR 124 ms, PNG save 185 ms on 1,836 saved looks in `data/pilot_runs`, measured 2026-12-16). When a frame does not match, it stops or waits out a timer, then a builder adds a new exact rule for that frame. That produced a patch treadmill: roughly 25 pilot parsing/classification fix commits between 2026-12-10 and 2026-12-15 alone, each with its own fixture, and the 2026-11-17 failure review found failures consumed **more time than successes** (164.5 min failed vs 98.4 min succeeded). A 2026-12-01..16 re-scan on the 228 run dirs in `data/pilot_runs` still shows 14 failures in 8 signatures across 37 run dirs (4 logo-only title screens after the 2026-12-08 splash update, 4 killed runs, 1 dropped MMC→EA launch, 1 full-screen terminal cover, 1 rail highlight miss, 1 missing game window, 1 goto timeout, 1 unclassified player-card rail).

**Recommendation: a guarded two-speed agent, not an LLM-per-frame pilot.**

1. **Keep the deterministic executor as the fast path and the safety authority.** The existing guards (Space only through `confirm_on`, catalog `confirm_ok` + highlight read-back, TUNE save policy, sha guard, watcher refusal, Madden-window-only input, abort gestures, test refusal) stay in code in the executor. Nothing a model says can bypass them.
2. **Add an explicit, evidence-scored state layer and a closed-vocabulary perception ladder.** `look` should return a typed observation: screen candidate(s) with confidence and evidence, header read with proof status, window/cover state, expected-next screens for the last action, and whether the frame is mid-transition/dim. Navigation decisions use confidence + settle; only identity-changing actions (load, advance, quit, save) keep hard pixel/save proof.
3. **Engage a model only on uncertainty and planning, not on every step.** The inner loop stays OCR + catalog + focused pixel readers. A local small VLM (on the always-on 16 GB M1 Mac already set up as the vision host, with a 4B-class model) and, where JR allows it, a cheap cloud VLM (DeepSeek V4.1 Flash 1214 has vision and is already the repo's model route) are called for: novel/UNKNOWN screens, classifier/OCR conflicts, dim/clipped/mid-transition frames after a bounded settle, post-action mismatches, and recovery proposals. The model returns structured JSON (candidate screen, options/boxes, selected, hazards, proposed policy/tool); the **executor re-reads the frame and validates every action** before a key is sent.
4. **Make recovery a first-class bounded policy library, not a per-bug patch.** Settle-and-relook, wait-for-known, refocus/restore, name partial occluders, dismiss EA splash, re-read save/disk, back-one (only where catalogued), retry-once with new evidence, restart-game (human-gated), and handback-with-evidence are named policies with preconditions, budgets and audit records. A VLM/LLM supervisor can choose among them; it cannot invent a key, a click, or a new target.
5. **Build telemetry and a shadow mode before granting any authority.** Log every look, decision, expected vs observed effect, tool call, model call, tokens/latency/cost. Benchmark the local and cloud models on the existing labelled 202-frame set (`vision_bench`) plus new unknown frames; run VLM-advice-only shadow on a few live runs; then gate fallback on UNKNOWN; measure false-stop rate and minutes per run before enabling anything wider.
6. **Do not replace the pilot with a generic computer-use agent.** Dec-2026 frontier agents score 76–82% on OSWorld 2.1 (partial credit, vendor harnesses) at $8–9/task on OSWorld 2.0 (Opus 5.5, GPT-6 Astra), and agents complete <21% of multi-application tasks on WindowsWorld; a full VLM-per-step loop would be slower (1–3 s/step cloud; 6+ s warm on the Mac for the old 7B model), cost more, and lose the guard proof that has kept the pilot safe. The pilot's domain is narrow, known-app, fixed routes: deterministic skills + model-supervised exceptions is the right fit.

The companion plan proposes a measured, staged build with offline tests, a shadow gate, and a decision for JR on cloud-frame privacy and local host.

---

## 2. How this report was produced

- **Code read (read-only):** `tools/madden_pilot/{win_agent,win,navigate,screens,header_band,jobs,step_advance,capture,cpu_ocr,vision,vision_bench,spike}.py`, `catalog.json`, plus docs `MADDEN_PILOT.md`, `MADDEN_FAILURES.md`, `MADDEN_SPIKE_AGENT.md`, `LOCAL_VISION_HOST.md`, `LOCAL_VISION_LATENCY.md`, `PC_HARDWARE.md`. Line numbers are from the checkout read on 2026-12-16 (HEAD `8e0538aa`).
- **Corpus evidence:** `data/pilot_runs` (228 dirs, 14 GB on this checkout), `python3 -m tools.madden_failures --since 2026-12-01 --root data/pilot_runs`, and timing fields from the last 3,000 saved `steps/*.json`. Recent fix history from `git log -- tools/madden_pilot`.
- **Internet research:** web searches and page fetches run 2026-12-16 (not model memory). Where a number is vendor-reported, self-reported, or from a third-party tracker, it is labelled. All cited URLs and their publication/last-updated dates are listed in §9.

Caveat on public benchmarks: computer-use leaderboards mix harnesses, task releases (OSWorld 2.0 vs 2.1, offline subsets), partial vs strict scoring, and vendor-run vs independent rows. ScreenSpot-Pro measures static grounding, not end-to-end task success. Treat the numbers as ranges and signals, not as predictions for a fixed-route Madden screen.

---

## 3. The pilot today: mechanics, speed, and guards

### 3.1 The loop and what it actually costs

One `Pilot.look()` (`navigate.py:815-934`) optionally runs a hash-first cheap look (`_cheap_look`, `navigate.py:954-967`: driver capture + digest, no OCR, no PNG), reuses the previous frame if the 160×90 digest is identical (`_reuse_ready`, `936-952`, up to `OCR_REUSE_MAX = 3`), else captures + OCRs + hashes in one Windows call (`_capture`, `969-991`), classifies (`screens.classify`, `screens.py:337-345`, first catalog match wins), runs the cover probe on an UNKNOWN or changed frame (`navigate.py:882-886`), saves `steps/NNNN_<screen>.png`, and runs the UNKNOWN/known-unknown rules (`_unknown_look`, `1017-1069`).

Measured on disk (1,836 saved looks with a `timing_ms` block; 2026-12-16 extraction; `ocr_backend` recorded on the recent CPU-OCR looks):

| stage | median | p90 | p99 | notes |
|---|---:|---:|---:|---|
| capture (mss, Windows) | **70.8 ms** | 94.3 ms | 177.8 ms | `win_agent.cmd_look` / `capture` (`win_agent.py:857-900, 662-677`) |
| OCR (CPU RapidOCR default) | **124.0 ms** | 309.8 ms | 1,547.2 ms | `win_agent.py:145-147, 712-731`; `cpu_ocr.py`; legacy Windows OCR also still supported |
| PNG save over WSL share | **184.7 ms** | 255.7 ms | 666.6 ms | `cmd_look` `image.save(a.out)` (`win_agent.py:875-878`) |
| classify | **0.2 ms** | 1.1 ms | 4.3 ms | `screens.py:337-345` |
| **full saved look (sum)** | **~380 ms** | ~660 ms | ~2.4 s | plus driver transport and `ensure_foreground` |

The driver forces the game to the foreground before every capture, key and wait (`cmd_look:863`, `cmd_key:964`, `cmd_wait_change:916`, `ensure_foreground:527-558`), and a press holds 0.08 s (menu) or 0.4 s (in-game) (`navigate.py:59-60, 1243-1249`), then sleeps `wait` (`press:1274-1323`). A menu hop is therefore roughly **1–1.5 s**, dominated by the look + press settle, not by OCR.

The scripted waits are generous and fixed: `LOAD_TIMEOUT = 120 s`, `LAUNCH_TIMEOUT = 300 s`, `MANAGER_EXIT_GRACE = 60 s`, `LAUNCH_STALL = 240 s`, `LOAD_STALL = 120 s`, `BOOT_HOLD_LOOKS = 3 × 2 s`, `UNKNOWN_FROZEN_S = 15 s`, `HUB_SETTLE_LOOKS = 4 × 0.75 s` (`jobs.py:147-189, 422-423`; `navigate.py:88-89`). Those are safety nets, but a single false stop or wrong branch also burns seconds-to-minutes.

The existing **spike agent** (`MADDEN_SPIKE_AGENT.md`) is already an agentic loop: a session calls `spike-look --describe`, decides, sends one guarded action per call, with a code guard (`spike.py`) and an optional vision description (`vision.py:63-68, 344-362`). It is the right *exploration* pattern but too slow and too open-ended for the hot path (a model call every action, no fast route, no state cache).

### 3.2 Guards that must survive any refactor (hard constraints)

These are the reasons the pilot has not done damage. An agentic layer must sit **above** them and cannot weaken them:

| Guard | Where | What it enforces |
|---|---|---|
| Space only via confirm | `navigate.py:1274-1323` (`press`), `1760-1938` (`confirm_on`), `step_advance.py:642-698` | `Space` outside `_confirm` is Forbidden; `confirm_on` requires the screen, `confirm_ok`/policy, `confirm_needs` prompt words, rail band deny/allow-lists, and highlight read-back |
| Selection must be proven | `screens.py:683-846` (`border_highlight`), `navigate.py:1342-1396` (`highlighted`), `1439-1586` (row geometry, rail walk), `1616-1680` (`highlight`) | A press onto a guessed row is refused; unreadable selection stops where catalogued |
| `never_select`, `forbidden`, `forbidden_keys`, `quit_guard`, `no_route` | `catalog.json` flags; `navigate.py:1287-1292, 1782-1808, 1892-1928`; `step_advance.py:642-698` | Quit confirmation, roster transactions, create/delete, online/store, and exit-to-desktop cannot be pressed |
| Save policy | `jobs.py:1177-1203` (`save_name_refusal`), `99` (`CAREER-MUBASE`), `513-521` (`watcher_running`) | Only `CAREER-TUNE-*` (plus explicit `--managed` `CAREER-MU*` rules) may be driven; `CAREER-MUBASE` never; never while `pipeline.watch_save` runs |
| Clone sha guard | `jobs.py:1217-1551` | A TUNE clone that changed since its last run is refused unless `--allow-changed-save`; fail-closed registry |
| Save-identity proof | `jobs.py:6357-6489` (`_verify_loaded`), `6492-6513` (`_verify_loaded_tile`) | Hub header year/week vs the save file's own header; wrong-save safety stop; tile record vs `--franchise` |
| Window and input scope | `win_agent.py:325-353` (`find_window`), `527-558` (`ensure_foreground`), `941-987` (`cmd_key`), `1090-1323` (click) | Only `Madden27.exe`'s window (elevated refused), foreground required, scan-code SendInput only to it; click only on an EA splash root with the measured title/exe (`root_refusal:390-407`) |
| Abort gestures | `win_agent.py:626-648, 668-669` | Mouse in top-left corner or right mouse button held aborts before any key/capture |
| Test/world separation | `win.py:90-93, 165-183`; `tests/conftest.py` | No real driver call from tests without `MU_ALLOW_WIN_IN_TESTS=1`; `kill`/`run` refused in tests |
| EA splash dismissal | `jobs.py:312-335, 2441-2845, 2978-2995`; `win_agent.py:390-407` | Kill only known helper/app names after refusals pass; offline `Continue with local data` click is opt-in (PC-2 only) and root/title/anchors verified |

Any agentic design that asks the model for raw mouse coordinates or raw key names in the inner loop breaks these guarantees. The design in §5 keeps the model at the level of **labels, options, and named recovery policies**; the executor does the geometry, focus and guard checks.

---

## 4. Failure taxonomy

The index in `MADDEN_FAILURES.md` (seeded 2026-11-17 from 383 run dirs: 193 ok in 98.4 min vs 106 not-ok in 164.5 min) is the historical base. Below is the current taxonomy, grouped by mechanism, with file:line evidence and recent incidents. "Recent" evidence is from git history and `data/pilot_runs` (2026-12-01..16), plus board messages cited in the commits.

A note on `python3 -m tools.madden_failures --since 2026-12-01 --root data/pilot_runs` run for this report: 37 dirs, 29 with `result.json` (22 ok in 31.4 min, 7 not-ok in 14.6 min), 3 stop/handback-only, 4 killed with no record, 1 non-run dir, 14 failures in 8 signatures. One signature is unclassified (`the rail's row 2 is outlined at 222-316 but reads 'GOALS'…`, a player card whose rail differed).

### 4.1 F1 — Visual/OCR/screen-classification misses (hard boolean catalog on one frame)

**Mechanism.** `screens.classify()` (`screens.py:337-345`) returns the first catalog entry whose `all`/`any` words match and whose `none`/`line_is` hold (`matches`, `322-334`; word normalisation and glyph folds `86-143`). Catalog entries are exact whole-word matches plus hand-added `also` readings and `aliases` (`catalog.json` doc lines 1-28). There is no confidence, no near-miss acceptance, no notion of "the screen I expected", and one missing/garble word → `UNKNOWN`; `nearest_screens()` (`screens.py:348-395`) is explicitly diagnostic only and never authorises a press. Known-unknowns (`unknown_signature`, `398-419`; `catalog.json` `unknowns`) only name a frame; they do not classify it.

Evidence of the consequences, by sub-type:

**F1a — Splash / cold-boot / title / modal variants.** The screen vocabulary itself shifts with game builds and mod packs. The catalog has `ACCOUNT_ERROR`, `BOOT_SPLASH`, `TITLE_SCREEN` (with an `also` reading for the `SPORTS / PRESS ANY BUTTON` OCR split), `MAIN_MENU`, `MAIN_MENU_RAIL`, `FRANCHISE_LANDING`, `FRANCHISE_PATCHING_SUCCESS`, `FRANCHISE_PATCHING_PROGRESS`, `EA_PROFILE_LOAD`, `MADDEN_LOAD_ART`, `PROGRESSION_WARNING`, etc. (`MADDEN_PILOT.md` §3-3.1). After the 2026-12-08 game update the splash drew the MADDEN 27 logo **with no PRESS ANY BUTTON line**, classified `TITLE_SCREEN`, and `confirm_on` refused forever under `confirm_needs`. `wait_menu` now allows one bounded blind Space on a cold start the job itself launched (`jobs.py:2356-2375`, `BOOT_BLIND_PRESSES = 2` at `jobs.py:137`; commit `7d944c77`, 2026-12-14). The four `Forbidden · TITLE_SCREEN does not carry its own prompt` failures in `data/pilot_runs/2026-12-08_18*_launch` are that incident. The 2026-12-08 launch/first-boot period also had `EA_PROFILE_LOAD` frames (profile bar only) and a `FRANCHISE_PATCHING_SUCCESS` modal whose OK was unreadable (`MADDEN_PILOT.md` §3).
*Design implication:* treat the boot/title/splash family as a small state machine with transition variants and expectations, not a set of independent exact string matches; when a cold-start title frame lacks its prompt, a bounded "progress press" is reasonable because it is the job's own new process, while a frame from a loaded franchise must keep refusing. A VLM can name the variant and whether it is a boot/logo-only title vs a menu; the executor still needs an explicit boot-phase policy.

**F1b — Week/year header band crops and OCR digit errors (the biggest patch treadmill).** The hub header is the pilot's identity proof. OCR drops/garbles the lone week digit and year often, especially with CPU RapidOCR (32 px token boxes, glued words, `2027:WEEK6` for drawn 5, `2027: WEEK 11` read as `1]`, `WEK`, `2028:` for 2026, etc.). `jobs.read_header` (`jobs.py:679-864`) and `header_band.py` now contain a long cascade: `drawn_year` pixel read (`header_band.py:1041-1063`), `reread_week_digits` (`1066-1092`), `reread_week_digits_measured` (`1108-1128`), glued-token reads (`read_glued_header`, `704`), carried `WEEK<digits>` reads (`read_carried_header`, `672`), `_anchor_words` (`1149-1216`), `read_band_header` (`1235-1282`), `year_from_band` (`874-968`), plus `jobs._weekless_header_year` (`538-605`) and `_yearless_week_header` (`608-676`). The proof rules are hyper-specific: two upscales must agree; a two-digit week is never settled by a band disagreement; a one-digit discrepancy settles only on a proved tile and a one-glyph OCR token; `_verify_loaded` (`jobs.py:6357-6489`) turns any unproven header into a safety stop. Recent fixes: `44654d8b` (2026-12-14, `WEK` and year-row merge, M-4878), `b957ebbb` (Week 4 year past bright left graphic, M-4948), `81a6eda5` (mixed glued `YYYY:WEEK` + digit word, M-4985/M-4984), `bb90bd0c` (2026-12-15, dim fade-in header, M-5014), and on 2026-12-10 alone: `3e869844`, `f54a1d42`, `ab45b818`, `dee9f8ee`, `c36ad9c4`, `aa44b8a7`, `7659df2c`, `efc6da86`, `2a9f427e`, `ee429a02`, `3d318e5e`, `45388c6d`, `0c7f2869` (13 commits in one day).
*Design implication:* the *safety* proof (never advance a different save/season) must stay. But the *perception* should stop being a growing set of string/template special cases. Add a header reader interface that returns `{year, week, phase, confidence, ink, source, proof}`; when OCR and pixel reads disagree or are absent, use a bounded crop/zoom + VLM read as a third signal for **diagnosis/refusal wording**, while preserving the "unproved → stop" rule for identity-changing actions until JR accepts a risk change. Also reduce the need to read the header on every frame: the save file is the source of truth for starts/advances (`jobs._save_header`), and screen state can be tracked as an explicit expected transition instead of re-proving the header from pixels each time (see §5.5).

**F1c — Dim frames / mid-transition captures.** The hub can be captured during a fade-in. `header_band.INK = 150` and `header_ink`/`header_dim` (`header_band.py:53, 990-1038`) detect a dim header line; `jobs._settle_hub_look` (`jobs.py:7135-7167`, `HUB_SETTLE_LOOKS = 4`, `HUB_SETTLE_POLL = 0.75`) re-looks a bounded number of times before `_verify_loaded`, and stops with "the header stayed dim… never finished fading in" if it stays dark. That landed 2026-12-15 (`bb90bd0c`, M-5014: FATWINDOW6 2028 WEEK 16, max grey 123). Elsewhere a dim transition is just `UNKNOWN`: known-unknown `wait` policies (`catalog.json` `unknowns.*.max_s`) or the frozen rule (15 s and 3 looks, `navigate.py:88-89, 1054-1069, 1104-1132`) wait it out, but the waits are blind (fixed 30/120 s) and a fade can end in a different bright frame that still fails a strict anchor.
*Design implication:* detect transition/settle generally (luma variance, frame-to-frame change, digest, brightness of the expected region) and **wait for the expected region to brighten/settle** in a bounded loop rather than waiting for an entire frame to match or sleeping a fixed max. This is how `_settle_hub_look` works for one screen; generalise it.

**F1d — Clipped labels, rails, and highlight geometry.** `border_highlight` (`screens.py:683-846`) decides containment from a bright filled row or outline geometry, including a tall-card fallback with side-column checks (`422-541`) and fuzzy label similarity (`_fuzzy_option_box`, `544-580`, only for `fuzzy_options` entries). Player cards use a measured white-outline rail grid (`catalog.json` `rail` block; `screens.rail_band` `1132-1212`; `Pilot.rail_selected` `1465-1497`, `rail_walk` `1517-1586`, `rail_layout_refusal` `244-296`). On 2026-12-08 a CPU-OCR run stopped twice on the player card: `"couldn't highlight ROSTER on HUB_ROSTER"` and `"the rail's row 2 is outlined at 222-316 but reads 'GOALS', not 'VIEW IN DEPTH CHART'"` (the second is the unclassified signature in `data/pilot_runs/2026-12-08_cpu_ocr_item7_*`). A rail row whose label OCRs wrong or wraps is a hard stop.
*Design implication:* `rail_layout_refusal`/deny-list is safety (a roster transaction must never be pressed) and stays. For non-transaction navigation/selection, a VLM or zoom crop can confirm what is inside the outline band; the executor still requires the deny-list and label-in-band check. More generally, separations of "what is highlighted" from "is it safe to press" let the pilot progress on unreadable labels where the action is reversible/navigation-only.

**F1e — Mode rail clipped/covered (the M-4900/M-4901 case).** On 2026-12-14 a frame read `AUTHE` / `FRA` (FRANCHISE/AUTHENTIC clipped by a floating `MmcHarness.exe` console at x≈312 of 1920). `c9f27a1f` added prefix matching for clipped rail words; `c5323a9c` (audit-cp M-4901) reverted it because the root cause was not the capture edge but another window over the menu: accepting prefixes would let the pilot press arrows/Space on a menu with a foreign window over it. The frame now stays UNKNOWN/`MAIN_MENU_OTHER_MODE` and hands back safely. But the stop does not name the covering window: the cover probe requires ≥ `COVER_MIN_FRACTION = 0.5` of the client area (`navigate.py:298`), and the floating console covered only part of the middle. The same commit added a test guard so `tests/test_mmc_harness_presentation.py` refuses to compile/launch its Windows harness while `Madden27.exe` is running (`M-4901`).
*Design implication:* keep the refusal (never classify/press under partial occlusion), but make partial occlusion visible: intersect the topmost windows with OCR word boxes/rail area and report "the rail's words are cut by `<window>` over x=...; close it" in the stop/handback. This is a pure diagnostic improvement plus optional waiting for it to close.

### 4.2 F2 — Window and focus faults

**Mechanism.** Madden minimizes when it loses focus (`MADDEN_PILOT.md` §1). `win_agent.cmd_look`/`cmd_key`/`cmd_wait_change` call `ensure_foreground` (`win_agent.py:527-558`), which re-enumerates the window, tries `focus_window` (`490-524`: Alt tap, `AttachThreadInput`, `BringWindowToTop`, `SetForegroundWindow`, `FOCUS_SETTLE_S = 1.5`), loops up to 20 s, and raises if it cannot own the foreground. `cmd_key` retries only an unsent missing-window press, up to 3 times within its 40 s deadline (`win_agent.py:141, 941-987`). A `window_retries` result invalidates the pilot's cached screen/cursor and forces a look (`navigate.py:1310-1315`).

Recurring presentations:
- **Focus theft by another window** slows every look/key (each refocus attempt costs up to ~2 s: Alt tap + 1.5 s settle + 0.5 s sleep), can make `ensure_foreground` raise after 20 s, and can cause the pilot's cached screen/highlight to be stale. There is no focus-theft telemetry (who owned the foreground, how many attempts) in `steps/*.json`.
- **Stray/external input:** M-4891 (2026-12-14) had the tile Space return to `FRANCHISE_LANDING` then `EXIT MADDEN?` with no pilot key between; root cause was not established. The pilot now logs every key it sends with timestamps to `keys.jsonl` and the next step JSON (`navigate.py:685-690, 1008-1013, 1251-1272`; commit `b53bb75b`) and stops if a confirmed tile does not start a load (`jobs._await_load_start`, `jobs.py:7103-7132`).
- **Full-screen cover:** a foreign window drawn over Madden's client area is detected by `covering_window` (`navigate.py:298-400`) and stops as `COVERED` with the window title/exe/fraction (`_covered`, `773-813`). On 2026-12-08 a `watch-game` run was blocked by a 100% `WindowsTerminal.exe` (`data/pilot_runs/2026-12-08_142951_watch-game`, 2.89 min). Earlier it was `EA Splash Screen`/`NVIDIA Overlay.exe` (`MADDEN_FAILURES.md` covered-window; `MADDEN_PILOT.md` §5.8). Click-through overlays are filtered by style (`WS_DISABLED`/`WS_EX_TRANSPARENT`, `navigate.py:342-350`; `win_agent.py:289-293`), not by exe name.
- **Small/partial covers** (<50% of client area) are invisible to the cover probe, as in F1e; they can corrupt a word or a menu row while the frame still classifies as something else. `covering_window` only returns a window covering ≥0.5; `look` only calls the probe on an UNKNOWN or changed frame (`navigate.py:882-886`). A partial window that covers a row and causes a *wrong highlight read* could in principle survive `border_highlight` if the bright geometry still reads; the catalog/confirm guards reduce but do not eliminate that.
- **External harness/test windows** (M-4901) opened a real `MmcHarness.exe` window over the game from a test run on the same box. The pilot rightly refused; the source was the test.

*Design implication:* window/focus state should be first-class observation (foreground owner, attempt count, z-order list, intersecting visible windows with OCR boxes), and the launch/run state machine should have a **window supervisor**: name partial occluders, wait for them to close where configured, avoid repeated 1.5 s focus settle thrash (check foreground first; fast path when already foreground), and never press while a foreign window overlaps the expected input region. An agent can diagnose "a terminal window is over the frame" from structured window data without needing a VLM at all.

### 4.3 F3 — EA launch-helper splash and hand-off

**Mechanism.** `EALaunchHelper.exe` opens its shared-RTP `EA Splash Screen` on every launch, sometimes as a full-screen layered window over Madden. `_SplashWatch` (`jobs.py:2755-2845`) rides the window-wait poll and kills `EALaunchHelper.exe`, `EALauncher.exe` and `EADesktop.exe` the moment `Madden27.exe` exists (`_wait_window`, `jobs.py:2998-3092`, `splash.poll(game_window=bool(game))` at `3051-3055`). Before the start, after all refusals pass, `clear_splash_before_start` (`jobs.py:2631-2752`) kills stale helpers (older than their own 60 s watchdog) or one held behind an unanswered EA `This game requires permissions` dialog (`ea_permissions_dialog`, `2571-2628`). On PC-2 (firewalled) the offline splash shows `Continue with local data`; `_OfflineContinue` (`2847-2976`) is opt-in (`MU_PILOT_OFFLINE_CONTINUE=1` and `MU_BOX=pc2`, `2978-2995`) and clicks the phrase only after checking the root window is an EA-owned `EA Splash Screen` (`win_agent.py:390-407, 1090-1323`).

Failure modes still seen:
- The splash can cover Madden for a long time if EA Desktop is stuck/queued, or if the helper is elevated and cannot be killed — then the frame is `COVERED` (a refusal naming EA helper) or the launch waits to `--load-stall`/`--launch-grace`; the 2026-11-17/18 incidents made the pilot report `MADDEN_LOAD_ART` false stalls until the cover probe and `_SplashWatch` landed (`MADDEN_FAILURES.md` load-stall/covered-window).
- `launch` can fail after the manager exits with no game window (2026-12-08 14:39 launch: "MMC Mod Manager exited 62s ago and no 'Madden NFL 27' window appeared"; 1.5 min) — the stop is clean but a retry or diagnosis is human work.
- A splash that OCRs like a title/menu was the original safety hazard (pre-cover-probe); the cover probe + refusal is the right guard. Any agentic layer must not "solve" a covered frame by guessing/pressing through it.

*Design implication:* keep the splash kill and cover refusal. Make launch a **process/window state machine** (helper alive/age, dialog state, manager progress, window appears, splash gone) whose transition graph is explicit and observable; an agent can choose a bounded recovery (clear stale helper, retry once, hand back with a named cause) from structured state rather than string parsing. The agent must never click outside the narrow EA-splash root policy.

### 4.4 F4 — Load/launch stalls and frozen screens

**Mechanism.** `wait_menu` (`jobs.py:2306-2392`) watches the boot frames and presses through `ACCOUNT_ERROR`, `BOOT_SPLASH`, `TITLE_SCREEN`, `EA_MUSIC`; its `_frame_sample` (`2394-2411`) is `(screen, signature, OCR lines)` and `_load_stall_stop` (`2414-2438`) stops when that sample is constant for `LOAD_STALL = 120 s` (the frame hash is deliberately excluded so an animation can't reset the clock, `2398-2402`). `_wait_window` (`2998-3092`) watches the manager: `manager_progress` samples ModData file count/newest mtime and window titles (`_stall_sample`, `3095-3109`), stops after `LAUNCH_STALL = 240 s` if nothing changes, names dependency windows (`_manager_stall_stop`, `3112-3171`), and stops after `MANAGER_EXIT_GRACE = 60 s` if MMC exited with no Madden window. In `_load_franchise` (`7170-7231`), after the tile is confirmed `_await_load_start` (`7103-7132`) waits for a load screen; `PROGRESSION_WARNING`/`FRANCHISE_PATCHING_SUCCESS` are pressed; then `wait_known(..., LOAD_TIMEOUT=120)`; then `_settle_hub_look` + `_verify_loaded`. `StepRunner` (`step_advance.py:2199`) and `Pilot.wait_for` (`navigate.py:1325-1335`) use similar fixed timeouts; a screen that stays readable but does nothing increments the `same` counter (`stuck_limit=3`) and stops (`goto` / `idle-timeout` in `MADDEN_FAILURES.md`).

Recent stall-shaped incidents: 4 killed runs with no record (`data/pilot_runs` Dec 8 — process/harness deaths), 1 `MMC exited` launch, 1 `no window matches` driver stop, the Dec-14 load-not-started regression (`b53bb75b`), and the Dec-15 dim header false stop (`bb90bd0c`). The old corpus recorded `launch-no-window` (four causes: criticalOffline EA, unapproved MMC elevation, pack copy, dead EA session), `load-stall` (EA splash over Madden), `mmc-moddata-leftover`, `advance-week-missing`, `screen-wait-timeout`, etc. (`MADDEN_FAILURES.md` §2-3, §6-7).

*Design implication:* most "stalls" are really **waiting with the wrong model**: either a false frame (cover/dim/clip) or an external process state (EA/MCC/elevation) that the wait samples poorly or names too late. The agentic design should make waits predicate-based ("wait until expected screen set or deadline, while sampling external state and emitting progress"), and on deadline pick a diagnosis/recovery from a registry (clear helper, retry once, hand back with the exact blocking window/process/log line), not just return `Stuck`.

### 4.5 F5 — Rigid proofs, brittle contracts, and false stops

This is the cross-cutting failure amplifier.

- **Exact-word screen matching and ordered catalog:** every new OCR variant is a new entry/reading; first match wins; ambiguity is handled by ordering (`catalog.json` doc; `screens.py:322-345`). There are `also` readings and `aliases`, but no scoring, and a frame with a missing word is UNKNOWN even when `nearest_screens` would score high (`screens.py:348-395`, diagnostic only, intentionally no-press).
- **All-or-nothing proofs at the wrong layer:** `_verify_loaded` refuses any unproven header/week/year (`jobs.py:6357-6489`) — correct as a safety stop, but the same rigid posture leaks into navigation: tile name one-slip rules (`_ocr_slips` `6655`, `_tile_resolved` `6735`), `rail_layout_refusal` exact rail rows (`navigate.py:244-296`), `unreadable_selection: stop` (`navigate.py:1640-1656`), `confirm_on` requiring `confirm_needs` and exact highlighter (`navigate.py:1782-1938`), header two-upscale agreement (`header_band.py`). Each is individually defensible; together they turn ordinary OCR noise into "a person must look", and the fix is always another narrow branch + fixture. The Dec-10..15 history (`git log`: ~25 pilot commits, mostly header/tile/rail/title parsing) is the signature of this treadmill.
- **No expected-next model:** after a press the pilot does not carry "I expect `ADVANCE_MENU` or `HUB_GAMEDAY` next, within N seconds"; it calls `wait_known` or `goto` with a list and a timeout, and on timeout stops or spends a bounded Back. It can wait 120 s on a frame that is visibly wrong, or stop at 15 s on a fade.
- **Handback quality:** stops carry `stop.json`, frames and OCR lines, sometimes `nearest` (`navigate.py:1130-1132`), sometimes a cover block. But they often do not tell the operator which window to close, which external state is blocking (EA dialog, MMC prompt — `launch_stall.dependency_windows` is one good example), or what safe action to take next. `_next_commands` (`step_advance.py:941-1030`) is a fixed per-screen suggestion table; anything not in the table gets only `look`/`finish`.
- **Spike/catalog loop is manual:** an unknown is diagnosed offline by a spike session, then a builder edits `catalog.json` and tests. The pilot itself cannot propose a catalog entry from a frame; there is no automatic "this looks like a new screen, here are its OCR lines and boxes, here is a VLM hypothesis" artifact.

*Design implication:* separate **proof of identity/safety** (hard, keep) from **navigation/perception** (probabilistic, recoverable). Make the state graph explicit with expected outcomes and bounded recovery; add a scoring/perception layer and a model supervisor for unresolved frames; and turn catalog growth into a routine generated by the pilot's own evidence, not a fresh coding task per frame.

### 4.6 Taxonomy summary table

| ID | Signature family | Immediate cause | Where (file:line) | Typical cost / outcome | Direction |
|---|---|---|---|---|---|
| F1a | boot/title/splash/modal variant | exact catalog words on one frame; prompt/OCR changes | `screens.py:322-345`; `jobs.py:2306-2392`; `catalog.json` | wait to timeout; Forbidden; or handback (4 title failures Dec 8) | explicit boot phase + bounded progress press + VLM variant naming |
| F1b | header week/year misread | OCR digit loss/garble, glued boxes, dim/ink | `jobs.py:538-864, 6357-6489`; `header_band.py:874-1282` | safety stop wide; ~25 fix commits Dec 10-15 | evidence-scored reader + crop/zoom/VLM third signal; fewer per-frame proofs |
| F1c | dim/fade frame | mid-transition capture | `header_band.py:990-1038`; `jobs.py:7135-7167`; `navigate.py:88-89, 1017-1069` | false stop or fixed 30/120 s wait | settle-on-region predicate, not whole-frame exact match |
| F1d | clipped rail / unreadable highlight | small text, outline geometry, wrong label | `screens.py:683-846, 1132-1212`; `navigate.py:244-296, 1465-1586, 1640-1680` | Stuck, no key (safe but stuck) | keep deny-list; VLM/zoom verifies label inside outline |
| F1e | partial window cuts words | floating window <50% not named | `navigate.py:298-400, 882-886`; `c5323a9c` | UNKNOWN/handback; lost cause | partial-occlusion audit + name window in stop |
| F2 | focus theft / stray key / full cover | Madden minimizes on focus loss; other window top; external input | `win_agent.py:325-558, 941-987`; `navigate.py:298-400, 754-813` | seconds per look, timeout, or 2.9 min handback | window/focus state as observation; fast foreground path; fast cover name |
| F3 | EA splash / handoff drop | helper splash; MMC exit; EA queue/auth | `jobs.py:2441-2995, 2998-3092`; `win_agent.py:390-407` | 1.5-10 min launch fail or `COVERED` | process/window state machine + bounded recovery |
| F4 | launch/load stall | no window; frozen frame; startup state | `jobs.py:2306-2438, 2998-3171, 7103-7231` | 60-300 s burns, handback | predicate waits + deadline diagnosis + retry policy |
| F5 | rigid proof / brittle contract | boolean catalog, exact proofs leak into navigation, handback not actionable | `screens.py:322-345`; `jobs.py:6357-6489`; `step_advance.py:941-1030` | false stops, patch treadmill, human handbacks | safety/proof split; supervisor; auto-catalog proposals; measured recovery |

---

## 5. Design: a guarded two-speed agentic pilot

### 5.1 Principles

1. **Fast deterministic kernel stays.** Known screen + expected outcome → no model call. This preserves the ~0.4 s look and the exact safety guards, and keeps the existing 2,000+ tests meaningful.
2. **Observe → act → verify, always.** Every action carries the state it was chosen on (frame id, screen, expected next states, deadline). Verification compares the next observation against the expectation; a mismatch is a first-class event, not a timeout.
3. **Model proposes, executor validates.** The VLM/LLM sees structured observation + crops and returns closed-vocabulary JSON or a named tool/policy call. The executor re-reads the frame/state and applies the existing guard checks (`confirm_on`, highlight, cover, save policy). No raw coordinates, no raw key names, no unregistered action from a model.
4. **Safety proof and navigation evidence are separate.** Loading the wrong save, advancing the wrong week/season, writing a save, quitting, deleting/trading/releasing, and pressing under occlusion stay hard-proven. On reversible navigation (moving a highlight, going back on a catalogued edge, opening a menu), confidence + bounded recovery is enough; a wrong move is caught by the next observation.
5. **Recovery is a registered policy, not code per incident.** Each policy has a trigger, preconditions, action set (through the tool gateway), budget, evidence logged, and side-effect class.
6. **Every unknown is training/eval data.** Unknown frames, mismatches and handbacks are recorded with full window/OCR/state evidence and a model hypothesis, so catalog growth and VLM benchmarks come from the pilot's own runs.
7. **Model tiers degrade cleanly.** Local VLM down → OCR/catalog fast path + handback as today; cloud down/over budget → local/fallback or handback; no model in the hot path for known screens.

### 5.2 Components

```
                    ┌──────────────────────────────────────────────────────────┐
  Mission (job) ──▶ │  Supervisor (agent loop; LLM/VLM only on exceptions)     │
                    │  state: mission, skill, phase, expected effect, budgets │
                    │  chooses: next skill step | recovery policy | ask human  │
                    └───────────────▲───────────────────────┬──────────────────┘
                                    │ Observation           │ typed tool call
                                    │ (JSON, evidence)      ▼
   ┌────────────────────────┐   ┌──────────────────────────────────────────────┐
   │ Perception ladder      │   │  Tool gateway (validates against executor)   │
   │ T0 digest/change       │   │  observe / zoom / wait_until / move / confirm │
   │ T1 OCR + catalog       │◀──│  dismiss / back(policy) / launch / read_save  │
   │ T2 pixel readers       │   │  read_windows / vlm_describe / record / finish│
   │ T3 VLM adapter (local/ │   └───────────────────────┬──────────────────────┘
   │    cloud, on demand)   │                           ▼
   └───────────┬────────────┘   ┌──────────────────────────────────────────────┐
               │                │  Deterministic executor (existing guards)    │
               ▼                │  Pilot.look/press/confirm_on, win_agent driver│
   ┌────────────────────────┐   │  window/focus/cover/splash/abort/test guards  │
   │ Telemetry / evidence   │◀──┤  save policy, watcher, sha, _verify_loaded    │
   │ trace.jsonl, keys.jsonl│   └──────────────────────────────────────────────┘
   │ frames, model calls    │
   └────────────────────────┘
```

- **Observer** wraps `Pilot.look()` and returns an `Observation` object (new, pure data):
  `frame_id`, `digest`, `luma`/`dim` hints, `screen_candidates: [{screen, score, matched, missing, source}]`, `screen` (accepted name or `UNKNOWN`), `known_unknown` signature, `highlight`, `header_read {year, week, phase, proof, ink, raw}`, `game_clock`, `cover` (full + partial overlaps), `foreground_owner`, `expected_next` (from the last action), `timing_ms`, `transport`.
- **State store** is an explicit JSON document (`state.json` in the run dir, versioned) updated every step. It carries `mode/mission/skill`, `phase`, `save`, `expected` (set of screens/effects with deadline), `header`, `tile_verified`, `loaded_franchise`, `recoveries_used` (per policy and per screen), `model_budget` (calls/tokens/USD), and `evidence` pointers. It replaces the implicit state spread across locals, `Pilot` fields and per-job variables, and survives process restarts (extending `step_state.json`).
- **Tool gateway** is the only way the supervisor (or a skill) acts. It exposes the typed tools in §5.4 and enforces the same guard code as `Pilot`/`StepGuard`: the model cannot call `win_agent` directly.
- **Skill library** is the deterministic jobs (`load_save`, `advance_once`, `sim_to_week`, `sim_season`, `quit_save`, `boot_game`, `watch_game`, `launch_pack`) refactored as parameterised steps over the gateway with pre/post-conditions and verifiers. In the first waves the existing `jobs.py` functions remain and call the new observation/trace hooks; skills are extracted only after the fallback path is proven (plan waves).
- **Recovery engine** holds registered `RecoveryPolicy` definitions (§5.6), picks the applicable policy from the observation/state (or lets the supervisor choose among applicable ones), enforces per-run/per-screen budgets, and records evidence.
- **VLM adapter** (new module, extending `vision.py`): provider-agnostic (`local` Ollama/vLLM, `cloud` DeepSeek/Gemini/Claude as configured), JSON-schema-constrained prompts, crop support, image downscale cap, timeouts, retry/fallback, cost/usage logging. It returns a typed proposal, never an action that bypasses the gateway.

### 5.3 Perception ladder and confidence

| tier | what | cost (measured/expected) | when |
|---|---|---|---|
| T0 | capture + 160×90 digest + `wait_change` | capture ~71 ms measured; digest sub-ms; no OCR/PNG | change detection, idle waits, hash-first reuse (`navigate.py:954-967, 1213-1231`) |
| T1 | CPU OCR (RapidOCR) + catalog match | OCR median 124 ms measured + PNG save 185 ms measured (optimise later) | every real observation |
| T2 | focused pixel readers: header band, border highlight, rail, clock, landing cards | ms; no model | when T1 matches a known screen needing a guard/proof |
| T3 | crop/zoom + VLM (local small model or cloud) | local target p50 ≤1.5 s on Mac (to measure); cloud ~1–3 s network-dependent; cost below | UNKNOWN/novel, low confidence, dim/clipped after bounded settle, expectation mismatch, recovery choice, new screen hypothesis |
| T4 | LLM supervisor planning (rare) | cloud <1–2 s for short JSON; no image or one small image | mission planning, repeated failure, complex recovery choice |

**Confidence model.** `classify` becomes two functions: `classify_exact` (existing, for guards) and `observe_screen` returning candidates with a score from matched required words ÷ required + penalties for `none` hits/ambiguous geometry. Candidate sets:
- **high**: exact catalog match and expected/observed consistency → deterministic path.
- **medium**: known-unknown signature, dim/clipped hint, or best candidate ≥ threshold with missing word(s) that are known OCR-noise-prone (e.g. `WEEK`, `ROSTER`) → bounded settle/relook/zoom-OCR, then exact; VLM only if still medium.
- **low/novel**: UNKNOWN with no signature or conflicting evidence → VLM describe/classify → either match an allow-listed screen with a guard re-check, or run a recovery/handback and record a catalog-proposal artifact.

Do not let medium confidence authorise a confirm/advance/load. Confirm still needs the existing (`confirm_on`) exact checks; the new layer helps *navigation and diagnosis* first.

### 5.4 Tool API (the agent's entire action surface)

All tools are called with the current `frame_id`/`state_version`; the gateway rejects stale references. Return shape: `{ok, observation | error, guard, timing_ms, cost?}`.

| Tool | Input | What it does / guards |
|---|---|---|
| `observe` | `{fresh?: bool, save_png?: bool}` | one look via `Pilot.look`; returns `Observation`; never presses |
| `wait_change` / `wait_until` | `{timeout_s, until?: predicate-id, args}` | driver `wait_change` or loop `look` until an allow-listed predicate (screen set, header proved, brightness settled, window up) or deadline; no key |
| `zoom_ocr` | `{region: [x,y,w,h] or semantic: header/rail/footer, scale}` | crop + OCR at 2–4× (pure read) |
| `vlm_describe` | `{question_id, region?}` | T3 model call with closed schema; budget-checked; returns proposal + evidence |
| `move` | `{direction: up|down|left|right, count}` | arrows only; requires current known screen and not `forbidden_keys`; after press, `observe`; highlight must read where needed |
| `confirm` | `{screen, label}` | only through `Pilot.confirm_on` (all existing guards); returns after-effect observation |
| `dismiss` | `{screen}` | only catalog `dismiss` exits (e.g. `ACCOUNT_ERROR`) |
| `back` | `{policy_id, from_screen}` | only from a registered recovery policy whose precondition allows this screen/context; still passes `press` forbidden keys |
| `goto` | `{target}` | existing catalog path planner; stops if no route |
| `launch` | `{pack}` | existing preflight/splash/manager/window wait, with structured progress |
| `click_ea_splash` | `{phrase, anchors}` | only the existing PC-2 opt-in root/title/anchors policy; off by default |
| `read_save` | `{save}` | read save header/week; read-only |
| `read_windows` | `{}` | window list, foreground owner, cover/partial overlap info |
| `record` | `{seconds, fps}` | existing `capture.capture` |
| `handback` / `finish` | `{reason, evidence, next}` | ends the run with structured next actions; never presses after |

The model-facing prompt lists these tools and the current allowed labels/options; it never receives a free-form "press any key" or coordinate-click tool. (A coordinate/click tool is unnecessary for this app: Madden is keyboard-driven except the single EA offline splash click; every menu is navigable by arrows/Space/Back.)

### 5.5 State model, expectations and the safety/proof split

Represent the pilot as an explicit graph whose nodes are *screens/substates* and whose edges are *actions with expected outcomes*:

```
Action{ id, screen, label/key, expected_next: [screen...] | effect, deadline_s, proof_level: "nav"|"safety", guard }
Observation{ frame_id, candidates, accepted_screen?, header?, cover?, window?, ... }
Transition{ action_id, observed, matched_expected, settle_ms, recovered_by? }
```

- After every press, record the expectation from the catalog/policy (e.g. `confirm_on("ADVANCE_MENU","FORCE ADVANCE")` → next ∈ {`HUB_GAMEDAY`, `HUB_WEEKLY`, `HUB_BYE`, `ADVANCE_MENU` (if lost)} within ~30 s, or effect = advance week). `verify_action()` consumes the next `Observation` and returns `landed | progress | stalled | wrong | covered` without sleeping a flat timeout.
- **Safety proofs** (keep deterministic/hard): save identity on load/advance/quit (`_verify_loaded`, tile proof, sha copy, slam the "wrong save" stop if not proven); forbidden screens/keys/labels; press-under-cover; no-space-outside-confirm; input to non-Madden window; splash/click scope. These can use VLM only as a *diagnostic* to explain a refusal, never as a substitute for the proof without JR's decision.
- **Navigation evidence** (may be confidence-based): moving highlights, opening/closing menus, scrolling, waiting for fades, recovering from an unexpected screen, choosing a recovery policy. Here the next observation is the verifier; a wrong hop is recoverable as long as the action was catalog-allowed and reversible.
- **Expectation mismatch** is a structured event with the action, expected set, observed candidates, window/cover state, and (optional) VLM explanation. Recovery engine handles it; if no policy applies, handback names exactly what was expected vs seen and next safe step.

This also reduces header reads: instead of proving year/week from the hub header on every frame, the state machine knows the save header (disk), the expected transition from the action (advance +1 stop), and uses the header read as a *confirmation* with a settle-and-retry on dim/OCR noise; a persistent disagreement still stops (safety), but a transient misread during a fade becomes a settle, and a non-identity navigation frame no longer needs the header at all.

### 5.6 Recovery policy registry

| Policy | Trigger | Action (through gateway) | Bound / guards | Evidence |
|---|---|---|---|---|
| `settle_region` | expected screen/header is UNKNOWN or unproven *and* region is dim/transition (ink < threshold, luma unstable) | wait change/poll, re-observe, up to N looks | no key; N=4-6, ~0.75 s; stops if bright unreadable (keep R1-b) | brightness, OCR before/after |
| `wait_expected` | after action, expected set not yet seen; frame changing (digest changes) | `wait_change`/observe until expected or deadline | deadline from action type (e.g. 30 s advance, 120 s load, 90 s intro) | frames timeline, expected set |
| `known_unknown_wait` | `unknown_signature` policy `wait` (load/sim/loading/probe) | wait its `max_s` with progress sampling (file mtime/window/process), not just screen text | existing `max_s`; `back_on_timeout` only where catalogued (`PRACTICE_TYPE`) | signature, elapsed, external state |
| `refocus` | foreground owner is not Madden, or minimize | `ensure_foreground`/restore once, re-observe; record attempts | existing 20 s; if fails, name foreground owner | window list/owner |
| `occlusion_audit` | OCR words missing/clipped or candidate mismatch, or cover probe finds ≥0.5; also check partial windows intersecting OCR/rail boxes | name overlapping foreign windows; if configured and safe, wait until gone; else handback with window title/exe/rect | never press while overlap covers the target region; no blind wait beyond deadline | overlap geometry, window list |
| `modal_interrupt` | known modal interrupts expected path (e.g. `PROGRESSION_WARNING`, `FRANCHISE_PATCHING_SUCCESS`, `ADVANCE_MENU` stuck flyout, `COACH_PROGRESS`, `ACCOUNT_ERROR`) | existing catalogued dismiss/confirm/Back policy | only catalog allow-listed; one Back/retry per screen (`BACK_RECOVERY_KEEP`, `navigate.py:1166-1210`) | modal screen, policy, result |
| `launch_recover` | launch wait: manager exited/grace, stale helper, EA dialog/offline, no window | clear stale helper (existing safe path), retry launch once if policy permits, or handback with dependency window/log tail | only after refusals pass; no user-input clicking; never click non-EA; dry-run no-op | process ages, dialog id, log tail |
| `game_restart` (human-gated) | game window gone after crash/hang (no window, driver no-window) | stop and hand back; opt-in auto-relaunch only on a TUNE save with JR's policy | requires `kill` allow-list and save-sha re-check; default handback | crash dumps, window/process list, last frame |
| `handback_evidence` | budgets exhausted / novel hazard / safety refusal | write `stop.json`/`handback.json` with expected vs observed, window/cover, model hypothesis, suggested next actions | never presses; first `next` is the specific action (close named window, answer EA dialog, etc.) | full observation + frames |
| `catalog_propose` (offline/async) | novel screen after handback or in spike | extract OCR lines/boxes/candidate matches + VLM description/frames into a proposal file for review/spike | no key in the live run; no automatic catalog write | proposal JSON/MD, frames |

The model supervisor may **choose** among applicable policies when more than one fits (e.g. wait vs hand back vs ask for a longer settle), using the structured state and budget. It cannot execute a policy whose preconditions aren't met.

### 5.7 VLM/LLM integration

**What the model is good for (use here):**
- Naming an UNKNOWN frame from a closed candidate list + a free-form "novel screen" description (labels, menu layout, modal/loading/gameplay/transition), with OCR text supplied as context.
- Reading a dim/clipped/glitched region's semantics (e.g. "this is the Weekly Hub mid-fade", "this is a confirmation warning, do not confirm") and proposing a safe recovery policy.
- Grounding a named target to a region/box when OCR fails (zoom crop + point), which the executor can cross-check with a fresh OCR crop and the highlight reader before any press.
- Explaining a mismatch (expected vs observed) for handback/step-next.

**What it must not do:** send keys/clicks, choose raw coordinates, approve a confirm without the executor's highlight/confirm_ok checks, decide a save identity proof, click on non-EA windows, or authorise a forbidden screen/label.

**Prompt/schema shape (compact, JSON only, time-boxed):**
```json
{
  "task": "classify_frame | propose_recovery | ground_option | explain_mismatch",
  "known_screens": ["HUB_WEEKLY", "PROGRESSION_WARNING", "..."],
  "expected_next": ["HUB_WEEKLY"],
  "ocr_lines": ["..."],
  "context": {"mode": "sim-season", "last_action": "...", "window": {...}, "budget_left": 4},
  "crops": ["header", "rail"]
}
```
Response (validated; reject/repair otherwise):
```json
{
  "screen": "HUB_WEEKLY | UNKNOWN",
  "novel": {"summary": "...", "kind": "loading|transition|menu|dialog|gameplay|other", "hazards": ["..."]},
  "confidence": 0.0,
  "options": [{"label": "...", "box": [x,y,w,h]}],
  "selected": "...",
  "recovery": "settle_region | wait_expected | occlusion_audit | handback_evidence ...",
  "reason": "...",
  "evidence": ["ocr-line-indexes or crop ids"]
}
```
- The model never gets the ability to choose a label not in `known_screens`/candidate options or a policy not in the registry.
- **Local first:** Mac M1 (`100.87.79.110:11434`, existing LaunchAgent, `LOCAL_VISION_HOST.md`) as the resident host so PC VRAM stays with Madden; model candidates in §6.4. The PC can run a 4B-class model in a burst after/around the game if a tight latency test proves no in-game stutter, but the measured 7B model took 86% of the 16 GB GPU (14,064/16,303 MiB) with Madden running (`LOCAL_VISION_HOST.md` §5.1) — do not park a 7B-9B model on the PC while driving.
- **Cloud second (opt-in):** DeepSeek V4.1 Flash 1214 (vision ✓, 1M context, 1,024 image tokens max, ~$0.0004/fallback call at sticker rates), Gemini 3.8 Flash (`$0.75/$3.75` per M tokens intro through 2026-12-31) or Claude Haiku 5.5/Sonnet 5.5 with prompt caching. Frames reveal save/player names; default to local frames only, with an explicit JR/config allow for cloud.
- **Thinking/reasoning models:** disable reasoning for the frame-reader call where the API allows it (Qwen3.5 thinks by default; `gemma4:12b` and `qwen3.5:4b` measured 5–80 s/frame in thinking mode, `LOCAL_VISION_LATENCY.md:35`, `LOCAL_VISION_HOST.md:239`). Use a non-thinking small VLM or a non-thinking mode; keep any heavy reasoning for the rare supervisor calls.

### 5.8 Launch/window/splash as a state machine

Launch is where the wait times and external-state ambiguity hurt most. Make it a small explicit state machine observed by a **window/process observer** each poll, instead of two loose wait loops:

States: `UNKNOWN → PREFLIGHT_OK → CLEARED(no queue) | QUEUED(old helper/dialog) → STARTING(manager/cmd) → MANAGER_WORKING | MANAGER_EXITED → GAME_PROCESS_SEEN → GAME_WINDOW_SEEN → SPLASH_DISMISSED | SPLASH_REMAINS → BOOT_SCREEN(ACCOUNT_ERROR/BOOT/TITLE/…) → MENU → FAILED(reason with evidence)`.

Observables each poll (all read-only through the driver): window list (topmost, exe, rect, foreground, visible, styles), process table with ages, ModData progress, EA log tail (dialog id/answer, FSM, failure code), splash window + whether it overlaps Madden. The transition policy:
- `CLEARED` passes if no stale holder; a stale helper > 60 s or an unanswered recent permissions dialog justifies the existing clear (kept in `clear_splash_before_start`); never kill during an in-flight launch (youngest helper < 60 s, manager running, game running).
- `GAME_PROCESS_SEEN` triggers `_SplashWatch` kill of helpers + app as today (`jobs.py:2800-2844`).
- `MANAGER_EXITED` with no game → grace 60 s; then `launch_recover`: one retry allowed only if the state is a known transient (no stale helper/elevated helper/EA dialog), else `handback_evidence` with the process/log evidence.
- `SPLASH_REMAINS` after game seen/kill: if overlay is ≥0.5 or overlaps the target region, do not read it as a screen; run `occlusion_audit` (name window; wait for close up to deadline; PC-2 offline click only under its opt-in policy).
- `BOOT_SCREEN`: press through catalogued `ACCOUNT_ERROR`/`BOOT_SPLASH`/`TITLE_SCREEN`; on a cold-start logo-only title use the bounded progress press already added (`jobs.py:2356-2375`); on a warm game frame from a loaded franchise it stays refused. `EA_MUSIC` Back as today.
- `FAILED`: handback carries `state`, `observables` (window/dialog/log/process), `last_frames`, and `next` (specific: "answer EA permissions dialog in the EA app", "close `WindowsTerminal.exe` over the game", "approve MMC elevation").

This simplifies `_wait_window`/`wait_menu` into state transitions + predicates, removes the ambiguity of "no window after 600s — four causes, one string" (`MADDEN_FAILURES.md` §3), and gives the supervisor a structured state on which to choose a bounded recovery. The hard guards around clicking/killing remain the same allow-lists.

### 5.9 Latency and cost budget

**Fast path (target: unchanged or faster).**
- Keep look ~0.38 s median; async or skip the 185 ms PNG write on the happy path (keep a ring buffer of recent frames; persist frames on state change/unknown/stop) — saves ~180 ms per look (~1/3 of look time, ~10–15% of a hop including settle). This needs a test + evidence policy decision; the steps corpus is valuable, so keep every state-changing frame/stop and compress/skip only unchanged repeats (hash-first already reuses frames).
- In-game loops (play-by-play/steer) keep the digest-only `wait_change` (no OCR/PNG) and only OCR on clock checks; do not put a VLM in gameplay.

**Exception path (budgeted).**
- Local VLM (4B-class, non-thinking, 720p/1280px crop, JSON ≤200 tokens): measure on PC and Mac. Existing anchors: qwen2.5vl:7b warm 2.23 s on PC with Madden running (GPU 86% used), 6.49 s on M1 Mac; a 4B Q4 (~3.3 GB) on the Mac should be faster (~1–3 s expected, to measure) and a 2-4B model doesn't fit in the PC's remaining VRAM comfortably; benchmark before committing. Call only on exception events, cap e.g. 10 calls/run for fallback and 2–3 for supervisor planning; cache by frame digest + prompt id.
- Cloud VLM (if enabled): allow 1 image ≤ ~1,024–1,600 tokens + compact OCR context; with a 1–3 s network round trip, call only on exception events or non-real-time planning, never inside the 1 Hz menu loop. Example sticker costs (2026-12-16):
  - DeepSeek V4.1 Flash 1214: $0.15/M input off-peak, $0.60/M output off-peak; image ≤1,024 tokens; a ~2K-input/200-output call ≈ **$0.0004** (peak 2× ≈ $0.0008). At 10 calls/run ≈ **$0.004–0.008/run**.
  - Gemini 3.8 Flash: $0.75/M in, $3.75/M out (intro through 2026-12-31): ~2K+200 ≈ **$0.0023/call** → ~$0.02/run at 10 calls. Doubles from 2027-01-01.
  - Claude Sonnet 5.5: $2/M in, $10/M out (cache hit $0.10/M): ~2K+200 ≈ **$0.006/call** → ~$0.06/run at 10 calls; do not declare the 4,500-token computer-use toolset unless using Anthropic's computer tool (we would not; we use a text/vision JSON call through our own gateway). Opus 5.5: $4/$20 ($0.012/call) — reserve for deep diagnosis if ever.
  - Compare: a generic OSWorld 2.0 task costs **$8.48** on Claude Opus 5.5 and **$9.07** on GPT-6 Astra (H Company, 2026-09-28); Holo4 27B reports **$1.22/task**. Our run is dozens of looks, not hundreds of long-context steps, so the fallback model is a small add-on, while a VLM-per-step loop would erase the speed advantage and add cost/latency variance.
- **Budget guard:** a per-run `model_budget` (calls, tokens, USD, wall time) and a circuit breaker: if the model is unavailable/slow, fall back to deterministic + handback; never block a run waiting on a model beyond its timeout.

### 5.10 Evaluation and learning loop

1. **Offline corpus replay** (fast, no PC): classify/observe every saved look in `data/pilot_runs` and `tests/fixtures/pilot_lv`; compare old vs new (`screen`, `known_unknown`, header read, highlight). New logic must not change classifications outside the intended set (the existing corpus tests already enforce diffs: e.g. `tests/test_madden_pilot_catalog_coverage.py`). Add metrics: UNKNOWN rate, false-stop signatures, per-screen accuracy.
2. **VLM bench on pilot frames:** extend `vision_bench.py` labels to include `screen`, `kind`, `selected`, `options`, `novel/hazard`, and "safe recovery" for the last unknown frames; measure accuracy, p50/p95 latency, VRAM, tokens, cost on Mac and PC; acceptance threshold before enabling: e.g. ≥95% screen identification on known screens + 100% hazard recall on a held-out set, p95 latency ≤3 s local; anything less stays suggest-only/diagnosis.
3. **Trace replay / dry-run:** a `FakeDriver` scenario runner drives the new state/supervisor loop through recorded frame sequences (including dim, covered, clipped, boot variants) and asserts the chosen tools/policies and no forbidden presses; unit tests per policy.
4. **Shadow mode on live runs:** VLM runs off-line against logged exception frames (or on a copy of the frame after the run, not in-loop) and records what it would have said; compare to what the deterministic pilot did and to the human fix. Zero authority, zero latency impact. Gate: agreement on ≥N known exceptions and no unsafe proposals.
5. **Gated fallback:** enable model only on UNKNOWN/low-confidence after bounded settle, on a configured subset of jobs (e.g. `boot-game --to pregame` and `advance`), with budget + handback. Measure minutes/run, false stops/run, handbacks/100 runs, model calls/run, cost/run against the last 30 days baseline.
6. **Full supervisor (optional):** after fallback is proven, let the supervisor plan multi-step recovery/mission decomposition (e.g. "sim to week 12 then quit", "clear launch and reach a hub"), still through the tool gateway; keep deterministic skills as the default plan.
7. **Catalog growth:** every `catalog_propose` artifact has OCR words/boxes, candidate scores, two or three frames, window list, and the VLM's description; the existing spike flow can take that as a brief. This converts a manual bug-fix cycle into a review queue.

---

## 6. Internet research: GUI agents, computer-use models, local VLMs, latency (December 2026)

All links and dates are in §9. "Vendor" marks a lab-reported benchmark.

### 6.1 Cloud computer-use models and tools (December 2026)

| Model / tool | What it is (Dec 2026) | Public evidence | Cost / notes |
|---|---|---|---|
| **Claude Opus 5.5 / Sonnet 5.5 / Haiku 5.5 / Fable 5.2 / Fable 5.1** | Anthropic models; computer use via `computer_toolset_20260801`: 17 member tools (`screenshot`, `zoom`, `left_click`, `left_click_drag`, `type`, `key` with repeat, `hold_key`, scroll, wait, …), batch actions supported; Claude can return several tool calls per turn; `zoom` for small text | OSWorld 2.1 partial: Opus 5.5 **81.8%** (#1), Fable 5.1 80.7%, Sonnet 5.5 80.1% (as of 2026-12-15; 14 models, lab-reported, harnesses vary). OSWorld 2.0 cost/task from H Company: Opus 5.5 **$8.48** | Official pricing: Opus 5.5 $4/$20 per M in/out, cache hit $0.20/M; Sonnet 5.5 $2/$10, cache $0.10/M; Haiku 5.5 $0.10/$0.50 (≤100k prompt); computer toolset definition adds ~4,500 input tokens; batch 50% off. Prompt advice: screenshot after each step, prefer keyboard shortcuts, zoom small text |
| **OpenAI GPT-6 Astra** | OpenAI flagship with computer-use tool (Responses API); 1.05M token context; released around Sept 2026 | OSWorld 2.1: 75.8% (lab-reported via another publisher, 2026-12-15); OSWorld 2.0 offline subset: **72.6%** at ~40 min/task (OpenAI simulation, vs GPT-5.6 Sol 65.7% at ~75 min); ScreenSpot-Pro **92.7%** | ~$10/$50 per M tokens standard (third-party tracker), Fast mode ~$20/$100 for ~2× speed; computer use billed per tool call + tokens; OSWorld 2.0 ~$9.07/task per H Company comparison. Pricey; frontier latency |
| **Gemini 4 Carbon / 4 Argon / 3.8 Flash / 3.5 Flash-Lite** | Google computer use in Gemini API/Interactions API; `environment: browser|mobile|desktop`; GA since ~Oct 2026 per coverage; docs list Gemini 4 Carbon (most capable), Gemini 4 Argon (efficient frontier), 3.5 Flash-Lite (low latency/cost); a model "recommended for computer use" is **Gemini 3.8 Flash** | Gemini 3.7 Flash 47.9% OSWorld 2.0 (vendor, protocol unclear, per benchlm); Gemini 3 Flash was best in WindowsWorld hybrid setup (<21% multi-app tasks); Gemini 3.1 Pro ScreenSpot-Pro 84.4% | Gemini 3.8 Flash $0.75/$3.75 per M tokens intro through 2026-12-31, doubling 2027-01-01 per Google pricing coverage; computer use bills the model's ordinary token prices (no separate fee). Good cost/latency candidate for fallback |
| **DeepSeek V4.1 Flash 1214** | DeepSeek update released **2026-12-14**: agent/computer-use improvements, parallel tool calls, 1M context, **vision ✓** (images accepted, auto-resized ~1300×1300, ≤1,024 tokens/image), computer-use guide exists; weights MIT on HF; OpenCode Go route used by this repo | DeepSeek self-reports **83.3% OSWorld 2.1** (own run; partial/binary not stated — not placed on the main board); "shorter end-to-end task time" claim on coding/terminal tasks, not an independent benchmark | Official pricing: $0.15/M in (cache miss), $0.60/M out off-peak; $0.30/$1.20 peak; cache hit $0.003/M off-peak. Already our session route; cheapest cloud fallback by far (~$0.0004/2K-in call). Latency for a frame call is not publicly benchmarked — measure |
| **Holo4 27B / 35B-A3B** (H Company, 2026-09-28) | Action models for desktop/web/mobile + code/MCP; 27B dense, 35B-A3B MoE (3B active); 256K input context; weights on HF in BF16/FP8/NVFP4/4-bit GGUF (35B-A3B Apache-2.0); API | OSWorld 85.2% (27B) / 80.8% (35B-A3B); OSWorld 2.0 partial 61.7% / 30.9%; cost/task **$1.22 / $0.61** (H Company harness); AndroidWorld 85.1%/77.6% | API $0.40/$3.00 (27B), $0.30/$2.00 (35B-A3B) per M tokens; 27B is too large for 16 GB VRAM at BF16, 35B-A3B Q4 is ~20 GB+ (not a comfortable fit); Holo4 27B ~2.4× cheaper per task than Qwen3.8 27B on their harness. Relevant as "best open-weight computer-use models need >16 GB" and as a strong small-model family (Holo2-8B/4B below) |
| **MiniMax M4 / Kimi K3.1 Pro / Hy4 / Muse Wonder/Ember** | Other frontier models on OSWorld 2.1 leaderboard, scores 68–80% (lab-reported) | OSWorld 2.1 2026-12-15 table | Not our routes; context for "frontier is ~80% partial on long-horizon OSWorld, not 100%" |
| **Agent S / Agent S4** (Simular) | Open-source CUA framework (Apache-2.0), Windows/macOS/Linux; S4 (2026-10-20) evolves interfaces/tools; **Agent S v0.3.3 (2026-11-24)** adds notarized installer and fully private on-device mode with local Ollama | Agent S4 with Qwen3.8-27B: 21.3% **strict binary** OSWorld V2, $1.10/task (300 steps); Agent S3: 56.6% WindowsAgentArena, 71.6% AndroidWorld (100 steps); S4 paper says exceeds GPT-5.5 13.0% and Opus 4.8 20.6% under same strict setup | Useful architecture reference: harness + local Ollama; strong open framework, but OSWorld V2 strict scores show generic agents remain far from reliable; our fixed-domain problem is narrower |
| **OpenCUA** (xlang-ai) | Open framework (model/data/tools, MIT) for CUAs; OpenCUA-7B/32B/72B | Grounding: OpenCUA-7B ScreenSpot-Pro 50.0, 32B 55.3, 72B 60.8; OSWorld-Verified 45.0% (72B, 100 steps) | Fully open; 7B weights are a local candidate; task success ~45% on general desktop |
| **UFO² / UFO³ Galaxy** (Microsoft, MIT) | Windows AgentOS: hybrid UIA metadata + visual grounding, Win32/WinCOM, speculative multi-action (batch predictions, 51% fewer LLM calls claimed), RAG; UFO³ adds cross-device DAG orchestration | UFO² paper (Apr 2025); UFO³ repo update (Nov 2025); WAA/LTS status; OmniParser v2 parsing adds ~1 s/step per UFO² efficiency analysis | The right conceptual pattern for Windows: **hybrid UIA/API + vision**, not pure vision. For Madden (a game with no UIA tree), the equivalent hybrid is OCR/known screen detectors + pixel readers + selective VLM. Multi-device Galaxy is overkill for one PC |
| **OmniParser v2** (Microsoft, HF) | Screen parsing (icons + text boxes) so any LLM can act | V2: ~0.6 s/frame on A100, ~0.8 s on single RTX 4090 (60% faster than V1); ScreenSpot ~39.6 (one report); UFO² adds ~1 s/step | Extra parser on every frame is unnecessary when CPU OCR (124 ms) + catalog/pixel readers already work; OmniParser-style element enumeration is useful only for a novel-screen supervisor on exception frames |
| **OpenGCUA** (Alibaba Tongyi-MAI, research preview ~Oct 2026) | Generalist CUA stack: model chooses observations/actions across GUI clicks, accessibility calls, API calls, shell; "harness-to-model decision transfer"; macOS menu-bar harness + cross-device SDK; Apache-2.0 | Reports +19.6 points across 8 frontier models on OSWorld-v2 offline partial (45.3→64.9) and −53% steps vs batched GUI-only baseline; caveats: secondary coverage, small samples, cost 19× reasoning tokens for Qwen3.8 in one comparison | Validates our direction: **let the model choose observation mode/tool and plan, while keeping tools/harness structured**; but don't give a model shell/API access to the Madden PC — our gateway is deliberately narrow |
| **OSWorld / OSWorld 2.0 / 2.1** | Benchmarks: 369 tasks OSWorld 1.0; OSWorld 2.0 108 long-horizon workflows, ~318 tool calls per workflow, partial credit; 2.1 fixes evaluators/assets | OSWorld 2.1 leader 81.8% Opus 5.5; OSWorld 2.0 ~61–82% partial for frontier; OSWorld-Human shows top agents take **1.4–2.7× more steps** than necessary and planning/reflection is **75–94% of total latency** | Benchmark scores are partial credit, harness-dependent. The efficiency paper's finding is key: most agent latency is model planning/reflection, not acting; a fixed-route pilot with few model calls should be far faster than generic CUAs |
| **WindowsWorld** | ACL Findings 2026 benchmark, 181 tasks, 17 Windows apps, 78% multi-app, process-centric scoring | All CUA agents <21% success on multi-app Windows tasks; best was Gemini 3 Flash in a hybrid setup; bottlenecks: context switching, cross-app state | Confirms generic Windows agents are weak on long cross-app tasks — and Madden is a single fixed app where deterministic scripting is strong. Hybrid is the lesson |

### 6.2 Open-weight and local models (what can actually run here)

**Local hardware constraints (from `PC_HARDWARE.md` / `LOCAL_VISION_HOST.md` / `LOCAL_VISION_LATENCY.md`):**
- PC: AMD Ryzen 7 9700X, **RTX 5070 Ti 16 GB**, 24–32 GB DDR5, Windows 11 for Madden; WSL2 for Project Mu. While the game is paused mid-play, `Madden27.exe` used ~7.4 GB of 16.3 GB VRAM (`LOCAL_VISION_HOST.md` §5.1). A warm `qwen2.5vl:7b` on the PC brought total to **14,064/16,303 MiB (86%)**; first call 13.39 s (9.94 s load), warm 2.23–2.26 s. So the PC has ~8–9 GB free at most while the game runs; a 7B in FP16 will not co-reside; a 4B Q4 (~3.3 GB + KV/vision overhead) may, with risk of in-game stutter; any model unload/reload costs ~10 s.
- Mac: 2021 M1 MacBook Pro, 16 GB unified, always on, Ollama bound to Tailscale (`100.87.79.110:11434`) with keep-alive (`LOCAL_VISION_HOST.md` uses `qwen2.5vl:7b` 5.97 GB resident). Warm 6.49 s median for that 7B model (6.0–6.8 s), network only ~0.09 s — model time is the cost. A 4B-class model should be roughly 2× faster; measure.
- The old local benchmark (`LOCAL_VISION_LATENCY.md`, 2026-11-12): `qwen2.5vl:7b` on 202 real frames, median 1.48 s, p95 2.29 s, VRAM 6.51 GB; **screen kind correct 0.490, option recall 0.593, highlighted item exact 0.169**; a stress test let it pick actions behind catalog guards and it failed to press PRESS ANY BUTTON across 30 actions. `gemma4:e4b` and `qwen3.5:4b` (thinking) were 5–10 s/frame and returned empty or failed; `gemma4:12b` 38–80 s. **Verdict: no measured local model was accurate enough to authorise a key; use them as fallback/supervisor, not the sole press authority.**

**Candidate local models (public Dec 2026 data):**

| Model (size) | License / availability | Grounding / task scores | VRAM / notes (third-party unless marked) |
|---|---|---|---|
| **Qwen3.5-4B** (released ~Mar 2026 with 0.8/2/4/9B small dense family) | Apache-2.0, HF; Qwen blog Feb/Mar 2026; thinking by default (disable with `enable_thinking: False`) | ScreenSpot-Pro **60.3**, OSWorld-Verified **35.6**, AndroidWorld 58.6 (official model card, Qwen-reported) | 4B: ~3.3 GB at Q4_K_M, ~9.8 GB BF16 (third-party estimate); fits Mac/PC Q4; strong grounding for size; non-thinking needed for latency |
| **Qwen3.5-9B** | Apache-2.0, HF | ScreenSpot-Pro **65.2**, OSWorld-Verified **41.8**, AndroidWorld 57.8 (official) | 9B: ~5.1–6.4 GB Q4, ~18.5–19.9 GB BF16; RTX 4090 ~126 tok/s Q5 (one run), RTX 4060 8 GB ~23 tok/s, TTFT 8.3 s (estimate/one run). On Mac 16 GB Q4 fits; on PC 16 GB + Madden tight |
| **Qwen3-VL-4B / 8B-Instruct** (Oct 2025) | Apache-2.0, HF | ScreenSpot-Pro: Qwen3-VL-8B-Instruct **55.0** vanilla; MVP (multi-view crop) boosts to **65.3**; 32B 74.0 with MVP; Qwen3-VL-8B OSWorld 33.9 per one tracker; KV-Ground fine-tunes 8B base GUI-Owl1.5 to 73.2 / 4B to 67–70 on ScreenSpot-Pro | 8B FP16 ~16 GB, FP8 ~8 GB, INT4 ~4 GB (third-party guide); 4B even smaller; zoom/crop test-time scaling matters a lot (MVP +10–14 pts; KV-Ground/AdaZoom 70.6 with 4B) |
| **Qwen3-VL-2B** | Apache-2.0 | weaker; suitable only after fine-tune | ~2 GB Q4; may fit PC alongside game |
| **UI-TARS-1.5-7B** (open 7B, Apr 2025) | Apache-2.0; repo **archived 2026-11-09** | ScreenSpot-Pro **49.6** (official; users report ~40 reproduction); OSWorld 27.5; UI-TARS-1.5 full (closed) 61.6/42.5 | 7B; same VRAM issue as qwen2.5vl:7b; UI-TARS-2 (Sep 2025) is stronger (OSWorld 47.5, WAA 50.6, Online-Mind2Web 88.2) but is a MoE ~23B active/230B total and no open 7B weights found — not locally viable |
| **Holo2-8B / Holo2-4B / Holo2-30B-A3B / Holo2-235B** (H Company) | Open weights; ScreenSpot-Pro official leaderboard ran them independently | ScreenSpot-Pro **58.9** (8B), **57.2** (4B), 66.1 (30B-A3B), 70.6 (235B-A22B) | 4B/8B fit Mac/PC Q4; Holo4 (2026-09-28) is newer 27B dense / 35B-A3B (weights in 4-bit GGUF; 35B-A3B ~20 GB Q4 doesn't fit 16 GB well) |
| **OpenCUA-7B** | MIT; xlang-ai | ScreenSpot-Pro **50.0**, OSWorld-G 55.3, ScreenSpot-V2 92.3; OSWorld-Verified 45.0% is 72B at 100 steps | 7B Q4 ~4–5 GB; local candidate for full agent, weaker grounding than Qwen3.5-4B/9B |
| **Ferret-UI Lite 3B** (Apple, 2025/2026) | Research model/report | ScreenSpot-Pro **53.3**, ScreenSpot-V2 91.6, OSWorld-G 61.2; navigation success 28.0% AndroidWorld, 19.8% OSWorld (limited) | 3B on-device design; no public latency numbers found; good grounding-per-size signal |
| **ZonUI-3B** (WACV 2026) | Research | ScreenSpot 84.9, ScreenSpot-V2 86.4; no ScreenSpot-Pro in snippets | 3B trained on one consumer GPU; grounding only |
| **Holo4 27B / 35B-A3B** | 35B-A3B Apache-2.0; weights BF16/FP8/NVFP4/4-bit GGUF | OSWorld 85.2/80.8; OSWorld 2.0 61.7/30.9 | 27B dense too big for 16 GB at useful quant for live use; 35B-A3B MoE 3B active but ~20 GB Q4; best on a bigger GPU/cloud; watch for smaller Holo family / Holo2-4B/8B fine-tunes |
| **Gemma 3/4 (4B/e4b/12b), Qwen2.5-VL-7B** | Open | Qwen2.5-VL-7B measured old pilot benchmark 0.49 screen kind / 0.17 highlight; Gemma 4 thinking models 5–80 s/frame | Existing Mac/PC installs; not good enough for fallback without fine-tune; thinking modes must be disabled |
| **Fine-tune option** | Pilot has thousands of labelled frames (`data/pilot_runs`, 202-frame bench; repo already suggests fine-tuning in `LOCAL_VISION_LATENCY.md` §4) | A 4B QLoRA classifier/grounder on pilot frames could lift screen-name/option accuracy well above generic models | Cost: one consumer GPU fine-tune (PC 5070 Ti or rented) + eval harness; data licensing is ours; a separate plan (`TRAINED_MODEL_OPPORTUNITIES` research is another session) — mention as phase 2 if generic 4B fallback fails accuracy gates |

Other 2026 grounding methods worth noting: **GUI-Q** (Nov 2026) reports packed **4-bit** UI-TARS with a **2.80× OSWorld-G speedup** and peak allocation **16.62 → 8.32 GiB**; **MVP** (CVPR 2026) multiple-view/crop prediction boosts 7B/8B models ~10–14 points on ScreenSpot-Pro; **KV-Ground** 4B/8B and **AdaZoom-GUI-4B** sit in the 67–73% range on the official ScreenSpot-Pro board (Nov 10, 2026) — small models with smart zoom are closing on bigger ones for grounding, which is why a crop-then-classify fallback is attractive. But grounding ≠ end-to-end control (see OSWorld-Human, WindowsWorld).

### 6.3 Frameworks and patterns worth borrowing

- **Claude's toolset (2026-12-16 docs):** model gets screenshot + `zoom` + keyboard/mouse members; batch actions let it propose click→type→screenshot in one turn and the harness stops at the first failure; official prompting advice: after each step screenshot and verify, prefer keyboard shortcuts, put the instruction before the image, zoom small text, end every batch with a screenshot. → Borrow: explicit post-action verification and zoom/crop for small text (our header/rail), but expose only our guarded semantic tools.
- **Gemini Computer Use:** model proposes structured function calls; client executes and returns a screenshot; supports browser/mobile/desktop environments. → Borrow: the clean "propose → client executes → screenshot back" loop; our client is the guarded gateway.
- **DeepSeek V4.1 Flash 1214:** same pattern, plus vision at low cost and 1M context; the official docs include Vision and Computer Use guides (as of 2026-12-16). → Best fit for our cloud fallback/route cost; use text+image JSON calls, not raw coordinate computer-use.
- **UFO² / UFO³ (Microsoft):** hybrid UIA/API + vision, speculative multi-action, template/MCP device agents; enters LTS for UFO² and adds multi-device Galaxy. → Borrow: hybrid structured signals first + vision second; batch/speculative actions only where the executor can verify each; don't import a whole agent OS.
- **Agent-S / S4:** open framework, Windows/macOS/Linux, on-device local Ollama mode; S4 evolves tools/interfaces from trajectories. → Borrow: tool library + learned/refined skills, and the idea of a meta-loop turning failure traces into tool/policy improvements; keep our own narrow tool surface and no general shell on the game PC.
- **OpenCUA / OpenGCUA:** open data/trajectory ecosystems and "let the model choose observation/action interface across GUI/API/code"; OpenGCUA reports large gains and fewer steps on OSWorld-v2, but cost/token caveats. → Borrow: observation-mode choice (OCR vs crop vs VLM) as a model decision only on exception; keep the deterministic default.
- **OmniParser v2 / UFO²:** parsing/OmniParser gives element boxes from screenshots at ~0.6–0.8 s/frame on high-end GPUs; too heavy per frame here and redundant with CPU OCR + catalog. → Use only on novel frames if VLM grounding needs boxes, or skip because our OCR already gives word boxes.
- **OSWorld-Human (MLSys 2026):** agents take 1.4–2.7× required steps and spend 75–94% of latency on planning/reflection calls. → Our design minimizes model calls per action and avoids a think-loop in the hot path; measure steps and latency explicitly.
- **WindowsWorld (ACL Findings 2026):** <21% success on multi-app Windows tasks; hybrid setups best. → Strong evidence against expecting a generic Windows agent to beat hand-built skills for a known app; combine them.
- **Spike agent (this repo):** the existing guarded exploration loop is the right pattern for unknown screens; it can be the slow path fed by catalog proposals from the fast path.

### 6.4 Latency and efficiency benchmarks

- **Local measured baselines in this repo:** qwen2.5vl:7b on PC warm 2.23–2.26 s/frame with Madden running (86% VRAM), 1.48 s median / 2.29 s p95 on the 202-frame bench when no game; Mac resident 6.2–6.5 s/frame; CPU RapidOCR look heavy parts: capture 71 ms, OCR 124 ms, PNG save 185 ms (median). Windows OCR path previously "reads labels and headings exactly" but garbles stylised numbers; CPU RapidOCR changed token box shapes and caused several Dec-2026 header/tile fixes (M-4878, M-4985, M-4948, etc.).
- **Cloud round trips:** not measured in this repo. Treat 1–3 s per VLM call as a planning estimate and measure with the provider call; DeepSeek's 1214 notes claim shorter end-to-end task times for agent tasks but don't publish frame-level latency. Gemini's 2.5 computer-use launch (Oct 2025) advertised lower latency than competitors for browser control; current 2026 models don't publish per-step latency on the docs I fetched.
- **OSWorld-Human efficiency:** leading agents use 1.4–2.7× more steps than human minimum; planning/reflection model calls are 75–94% of total latency. Implication: fewer model calls and fewer unnecessary steps beats a faster model; our fast path (hash-first, CPU OCR, no per-step model) targets that.
- **OSWorld 2.0 scale:** ~318 tool calls/workflow on average (steel.dev leaderboard description), 108 tasks, 31 web environments; GPT-6 Astra ~40 min/task for 72.6% (OpenAI simulation, offline subset); Opus 5.5 81.8% partial on 2.1; H Company cost per task $8.48 (Opus 5.5), $9.07 (GPT-6 Astra), $1.22 (Holo4 27B), $0.61 (Holo4 35B-A3B). Our Madden jobs have tens-to-low-hundreds of actions and can use a fixed skill plan, so even a few hundred cloud calls would be far cheaper; but latency per step still matters for focus/race safety.
- **Grounding speed/crops:** MVP and KV-Ground/AdaZoom show crop/multi-view costs extra calls but adds 10–14 points; use only on exception frames. GUI-Q's 4-bit packing gives ~2.8× speed and ~50% memory reduction on UI-TARS; if a local 7–9B is used, 4-bit is the realistic PC format.

### 6.5 OCR vs VLM

- **Deterministic OCR + catalog + pixel readers are fast and auditable:** ~0.3–0.4 s a look; word boxes are coordinates that feed highlight/outline/rail geometry; exact words give guardable proofs; CPU RapidOCR is local, private, no VRAM. Weaknesses observed here: garbled/missing words on stylised numerals/glued tokens (week/year, tile names), dropouts (Windows OCR empty reads handled by retries, `navigate.py:969-991`), cannot read semantics/hazards or recover from a missing anchor.
- **VLMs are better at semantics/novel screens, worse as exact readers:** the old 7B model got 49% screen kind / 17% highlight on 202 pilot frames; newer small models are much better at grounding (Qwen3.5-4B 60.3, Qwen3.5-9B 65.2, Holo2-4B 57.2, Ferret-UI Lite 3B 53.3 ScreenSpot-Pro) but still report percentages, not guarantees, and have latency (1–6 s local), thinking-mode traps, and non-deterministic phrasing. Static ScreenSpot-Pro accuracy does not measure state tracking or successful task completion (benchlm FAQ).
- **Hybrid is the evidence-backed choice:** OCR first with boxes + pixels; VLM only for what OCR cannot resolve (dim, clipped, novel, semantic hazard, recovery choice); zoom/crop then re-OCR (OCR on a 2–4× crop is still cheap and deterministic) before or alongside VLM; every VLM proposal is validated by the executor's existing pixel/guard checks. In the 12-2026 web evidence, the strongest Windows/desktop systems are hybrid (UFO² UIA+vision; WindowsWorld best Gemini hybrid; OpenGCUA mixing interfaces), and pure-vision parsers (OmniParser v2) cost ~0.6–0.8 s/frame on high-end GPUs without solving state/focus/window failures.
- **OCR benchmarking caveat:** public OCR comparisons are narrow (one invoice test: RapidOCR 0.212 s vs Tesseract 0.162 s vs PaddleOCR 4.85 s; RapidOCR 75% vs PaddleOCR 100% accuracy there; a PII paper found PaddleOCR high precision/low recall). For our screen domain the only reliable benchmark is the pilot's own 202/n saved frames (`vision_bench`) — keep building that set.

### 6.6 What the research implies for this pilot (decisions and non-goals)

**Recommended:**
- Keep CPU OCR + catalog/pixel readers as the default (speed, privacy, guardable boxes).
- Add a local 4B-class VLM fallback on the Mac (Qwen3.5-4B/9B or Holo2-4B/8B, non-thinking, quantized as needed; benchmark first) and DeepSeek V4.1 Flash 1214 as the opt-in cheap cloud fallback/supervisor; do not put a 7B+ model on the PC while Madden runs.
- Use Claude/Gemini/OpenAI APIs only if a specific capability (e.g. Claude's zoom/toolset, Gemini's computer use) is needed and JR approves cloud frames; otherwise our own gateway + JSON prompt on the cheap vision model is enough.
- Adopt the "hybrid structured-first, vision-second; model chooses observation/tool, executor enforces guards; verify every action" pattern (UFO²/OpenGCUA/Agent-S/Claude guidance/OSWorld-Human data).
- Treat grounding accuracy as eligibility for *advice*, not authority: even 65% ScreenSpot-Pro is far from guard-grade.

**Do not:**
- Replace the pilot with a generic OSWorld-style VLM-per-step loop (cost/latency, low reliability on long-horizon tasks, loses guard proofs; WindowsWorld <21%).
- Let any model click/type raw coordinates or send unregistered keys/clicks.
- Put a 7B–27B model on the 16 GB PC GPU alongside Madden (measured 86% VRAM for 7B; 27B BF16 ~54 GB; 35B-A3B Q4 ~20 GB).
- Use thinking-mode VLMs in the hot/fallback path without disabling reasoning (5–80 s/frame measured in repo).
- Trust vendor benchmark tables as apples-to-apples (OSWorld 2.0 vs 2.1, partial vs strict, harness; ScreenSpot-Pro static; many rows lab-reported).

---

## 7. Risks, safety, privacy

| Risk | Why it matters here | Mitigation in the design |
|---|---|---|
| Prompt injection / untrusted text in frames | Screen text is data, but a malicious mod/pack banner could try to look like an instruction; model could propose a dangerous action | Model returns closed candidate/tool labels; executor never accepts free-form actions; existing forbidden screens/words/keys; model has no shell/network; log every model suggestion and guard decision |
| Model hallucination on screen/selected | Old local model was 49%/17% accurate; a wrong confirm could alter a roster/save | VLM never authorises Space; executor re-reads highlight + `confirm_ok` + rail band; VLM only for navigation/diagnosis initially; gates on the 202-frame bench |
| Privacy of frames | Frames show save names, players, maybe desktop in covered/error frames; cloud sends data off-box | Local Mac Ollama (tailnet only) default; cloud fallback explicit opt-in in `.env`/config; cap images to client rect only (mss grabs Madden rect), never whole desktop unless EA splash click needs it; document DeepSeek/Gemini/Claude data handling for JR |
| GPU contention / stutter | Madden shares 16 GB with any PC model; a model load causes ~10 s stall and can cause in-game stutter | Mac host for resident VLM; PC model only burst/after game or ≤4B int4 with measured no-stutter gate; unload after exception call if on PC |
| Latency regression | Cloud round trip inside the loop could make hops slower than today; thinking models add seconds | Model calls only on exception/planning events; budgets/circuit breaker; timeouts; local first; never in gameplay steering |
| Cost creep | A per-step cloud agent on a long season walk could cost real money; OSWorld tasks cost $8–9 on frontier models | Per-run call/token/USD budget; log cost per call; cheap model default; fallback only; local cost = 0 API |
| Guard drift / weakened safety | Agent code could bypass `confirm_on`/save policy/tests | Tool gateway is the only input path; all guard tests retained + new tests assert model cannot trigger raw keys/coords; dry-run fake driver for agent tests; test refusal retained |
| Input isolation | Focus theft or stray keys from other windows/agents on the same PC (M-4891, M-4901 harness) | Keep foreground/abort checks; log keys with timestamps; detect external key events (key log gaps) and stop; run tests that launch real Windows exes only when Madden is not running; PC claim discipline |
| Overfitting to benchmarks / model churn | Web numbers change monthly; model versions drift | Keep evaluation on our own frames; pin model versions; record provider/model in traces; re-bench on upgrade |
| Catalog/model feedback loop | Auto-proposed catalog entries could encode a VLM mistake as a rule | Catalog proposals are reviewed (existing spike flow); classifier diffs replayed across the full corpus; safety guards are never generated by the model |

---

## 8. Decisions for JR / open questions

1. **Cloud frames:** May fallback frames go to DeepSeek's API (cheap; our current route) and/or Gemini/Claude? Or local Mac only? (Recommendation: local first; DeepSeek cloud opt-in for UNKNOWN frames only; no Adobe/other provider without a later decision.)
2. **Local host/model:** Approve benchmarking and hosting a 4B-class non-thinking VLM on the M1 Mac (Tailscale Ollama) for fallback, vs trying a 4B on the PC around Madden? (Recommendation: Mac; measure Qwen3.5-4B and Holo2-4B/8B on the 202-frame bench + 50 hard frames.)
3. **Model authority:** Keep VLM strictly suggest-only (navigation/diagnosis) and keep hard proofs for load/advance/quit/save? (Recommendation: yes, at least through the fallback/shadow gate; revisit only with measured false-accept data.)
4. **Scope of plan:** Does the refactor cover `/madden-spike`/`/steer` the same way, or only the `/madden` jobs first? (Recommendation: shared observation/trace/gateway first; supervisor planning last; `/steer` remains deterministic except launch/recovery.)
5. **Whether to pursue a fine-tuned 4B screen-reader** on pilot frames if generic 4B fails the accuracy gate (ties to the separate trained-model research; no code in this plan).

---

## 9. Sources (URLs and dates)

All pages accessed 2026-12-16. "Updated/dated" is the publication or last-updated date shown by the source.

### Code/repo evidence (local, read-only 2026-12-16, HEAD `8e0538aa`)
- `tools/madden_pilot/navigate.py`, `win_agent.py`, `win.py`, `screens.py`, `header_band.py`, `jobs.py`, `step_advance.py`, `cpu_ocr.py`, `capture.py`, `vision.py`, `vision_bench.py`, `catalog.json`.
- `docs/reference/MADDEN_PILOT.md`, `MADDEN_FAILURES.md`, `MADDEN_SPIKE_AGENT.md`, `LOCAL_VISION_HOST.md`, `LOCAL_VISION_LATENCY.md`, `PC_HARDWARE.md`.
- `data/pilot_runs` corpus (228 dirs) and `python3 -m tools.madden_failures --since 2026-12-01 --root data/pilot_runs` run 2026-12-16.
- Recent commits: `bb90bd0c` (2026-12-15, dim hub header, M-5014), `81a6eda5` (mixed glued header, M-4985/M-4984), `b957ebbb` (Week 4 year, M-4948), `c5323a9c` (covered-rail refusal + harness guard, M-4901), `c9f27a1f` (clipped mode rail, reverted), `b53bb75b` (tile Space load proof + key log, M-4891), `44654d8b` (WEK/clipped header, M-4878), `7d944c77` (logo-only cold boot blind press), `bb90bd0c`/`efc6da86`/`7659df2c`/`ab45b818`/`dee9f8ee`/`3e869844`/`f54a1d42`/`c36ad9c4`/`aa44b8a7`/`2a9f427e`/`ee429a02`/`3d318e5e`/`45388c6d`/`0c7f2869` (header/season proof series, 2026-12-10..15).

### Web sources
1. OSWorld 2.1 leaderboard, BenchLM — https://benchlm.ai/benchmarks/osworld-2-1 — last updated **2026-12-15**. (Scores: Opus 5.5 81.8%, Fable 5.1 80.7%, Sonnet 5.5 80.1%, MiniMax M4 80.0%, Kimi K3.1 Pro 79.6%, Hy4 78.9%, Muse Wonder Full 78.4%, GPT-6 Astra 75.8%, Muse Ember 1.1 75.7%, Claude Opus 5 74.0%, Muse Wonder 72.6%, Muse Ember 69.5%, Hy4 flash 68.1%, Claude Sonnet 5 57.0%; DeepSeek V4.1 Flash 1214 self-reported 83.3% unplaced; source links include Anthropic, DeepSeek API changelog 2026-12-14.)
2. OSWorld leaderboard 2026, Steel — https://leaderboard.steel.dev/leaderboards/osworld/ — accessed 2026-12-16 (Claude Sonnet 4.5 61.4%, checked 2026-10-10); OSWorld 2.0 leaderboard — https://leaderboard.steel.dev/leaderboards/osworld-2/ (updated 2026-09-30; 108 tasks averaging ~318 tool calls).
3. OSWorld 2.0: Benchmarking Computer Use Agents on Long-Horizon Real-World Tasks, arXiv — https://arxiv.org/html/2606.29537v1 (2026).
4. ScreenSpot-Pro Leaderboard, gui-agent.github.io — https://gui-agent.github.io/grounding-leaderboard/ — last updated **2026-11-10** (MVP_Qwen3VL-32B 74.1%, KV-Ground-GuiOwl1.5-0315-8B 73.2%, AdaZoom-GUI-4B 70.6%, KV-Ground-Qwen3VL-4B-ZoomIn 70.3%, KV-Ground-GuiOwl1.5-0228-4B 67.0%, MVP_Qwen3VL-8B 65.0%, KV-Ground-Qwen3VL-4B 63.2%, GTA1-Qwen2.5VL-32B 53.6%, GUI-Actor-2.5VL-3B 42.2%, Qwen2.5-VL-3B 16.1%, OS-Atlas-4B 3.7%; MAI-UI-32B (MVP) 77.5% appears in search snippet).
5. ScreenSpot Pro leaderboard, BenchLM — https://benchlm.ai/benchmarks/screenspot-pro — last updated **2026-12-15** (GPT-6 Astra 92.7%, Claude Opus 4.8 87.9%, GPT-5.4 85.4%, Qwen3.8 Max 84.5%, Gemini 3.1 Pro 84.4%, Muse Spark 84.1%, Inkling 2 Small 83.8%, Claude Opus 4.6 83.1%, Qwen3.7 Plus 79.0%, Inkling 2 Mini 76.5%, Muse Glimmer 30B 75.4%, Gemini 3 Pro 72.7%; official-run: Holo2-235B-A22B 70.6%, Holo2-30B-A3B 66.1%, Holo2-8B 58.9%, Holo2-4B 57.2%; Qwen3.5 397B 65.6%; LFM3-VL-2B 55.5%).
6. Qwen3-VL Technical Report — https://arxiv.org/html/2511.21631v1 (2025-11-27); Qwen3-VL GitHub — https://github.com/QwenLM/Qwen3-VL (4B/8B release 2025-10-15); Qwen3-VL-8B-Instruct HF — https://huggingface.co/Qwen/Qwen3-VL-8B-Instruct.
7. Qwen3.5-9B model card, Hugging Face — https://huggingface.co/Qwen/Qwen3.5-9B (Qwen3.5 blog Feb 2026; card lists ScreenSpot Pro 65.2, OSWorld-Verified 41.8, AndroidWorld 57.8; 4B: 60.3/35.6/58.6; thinking by default, `enable_thinking: False` for non-thinking; context 262K natively/1.01M with YaRN). Qwen3.5-4B card: https://huggingface.co/Qwen/Qwen3.5-4B.
8. Qwen3.5 blog — https://qwen.ai/blog?id=qwen3.5 (Feb 2026; vision-language table shows Qwen3.5-397B-A17B ScreenSpot Pro 65.6, OSWorld-Verified 62.2, etc.).
9. Qwen3.5 small-model coverage — NYU RITS blog, 2026-03-02: https://rits.shanghai.nyu.edu/ai/qwen-3-5-small-models-9b-parameters-that-beat-120b/ (small dense 0.8B/2B/4B/9B release, Apache-2.0; Qwen3.5-9B 65.2 ScreenSpot-Pro, 41.8 OSWorld-Verified; caveat self-reported).
10. Qwen3-VL/3.5 hardware and throughput coverage — https://binaryverseai.com/qwen3-vl-benchmarks-local-installation-guide-use/ (Qwen3-VL-8B ~16 GB FP16/~8 GB FP8/~4 GB INT4), https://llmrun.dev/model/qwen-qwen3-5-9b?hw=g.rtx-4060 and https://llmrun.dev/model/qwen-qwen3-5-4b?hw=g.rtx-5060 (Qwen3.5 9B ~18.5 GB FP16, ~5–6.4 GB Q4; 4B ~3.3 GB Q4; 4090 ~126 tok/s Q5; 4060 8 GB ~23 tok/s, TTFT 8.3 s — third-party estimates), https://llamaperf.com/model/qwen3-vl (RTX 5070 Ti Qwen3-VL 8B report 127 tok/s via stable-diffusion.cpp, unverified).
11. UI-TARS GitHub — https://github.com/bytedance/UI-TARS — archived **2026-11-09** (read-only); release notes: UI-TARS-1.5-7B open-sourced 2025-04-16; UI-TARS-2 announced 2025-09-04. UI-TARS-1.5 7B: OSWorld 27.5, ScreenSpot-Pro 49.6. UI-TARS-2 report — https://arxiv.org/html/2509.02544v1 (OSWorld 47.5, WAA 50.6, Online-Mind2Web 88.2, AndroidWorld 73.3; 23B-active/230B-total MoE).
12. UI-TARS ScreenSpot-Pro issues — https://github.com/bytedance/UI-TARS/issues/215 (reproduction ~40 vs reported 48/49.6) and https://seed.bytedance.com/en/ui-tars (UI-TARS-1.5 full 61.6).
13. Holo4 blog, H Company — https://hcompany.ai/blog/holo4 — **2026-09-28** (Holo4 27B dense / 35B-A3B MoE; OSWorld 85.2/80.8; OSWorld 2.0 partial 61.7/30.9; cost/task $1.22/$0.61; weights BF16/FP8/NVFP4/4-bit GGUF; API prices; comparison Opus 5.5 $8.48, GPT-6 Astra $9.07 on OSWorld 2.0).
14. OpenCUA GitHub — https://github.com/xlang-ai/OpenCUA (NeurIPS 2025 Spotlight; 7B ScreenSpot-Pro 50.0, 32B 55.3, 72B 60.8; OSWorld-Verified 45.0% 72B 100 steps); OpenCUA paper — https://arxiv.org/html/2508.09123v3.
15. Agent S GitHub — https://github.com/simular-ai/Agent-S (v0.3.3 2026-11-24, local Ollama/on-device mode; Agent S4 2026-10-20; OSWorld V2 strict 21.3% with Qwen3.8-27B, $1.10/task; S3 56.6% WAA, 71.6% AndroidWorld); comparison page — https://platform.simular.ai/compare/open-source-computer-use-agents (2026); S4 paper — https://arxiv.org/abs/2610.28601.
16. UFO³ Galaxy GitHub — https://github.com/microsoft/UFO (UFO³ Nov 2025; UFO² LTS; hybrid UIA/Win32/WinCOM + vision, speculative multi-action 51% fewer LLM calls; MIT); UFO² paper — https://arxiv.org/html/2504.14603v2 (OmniParser-v2 adds ~1 s/step).
17. OmniParser V2 — https://www.microsoft.com/en-us/research/articles/omniparser-v2-turning-any-llm-into-a-computer-use-agent/ and https://huggingface.co/microsoft/OmniParser-v2.0 (avg latency 0.6 s/frame A100, 0.8 s single 4090; 60% faster than V1).
18. OpenGCUA coverage — https://hyper.ai/en/papers/2610.22200 and https://aiweekly.co/alerts/alibabas-opengcua-lifts-8-models-by-196-points-on-osworld-v2 (research preview ~2026-10-15; Tongyi-MAI; +19.6 points offline OSWorld-v2 partial, −53% steps; Apache-2.0; caveats secondary coverage/token cost).
19. Claude computer use docs — https://platform.claude.com/docs/en/agents-and-tools/tool-use/computer-use-tool (updated 2026; `computer_toolset_20260801`, 17 members incl. `zoom`, batch actions; supported models incl. Opus 5.5/Sonnet 5.5/Haiku 5.5/Fable 5.2; prompting advice).
20. Anthropic pricing — https://platform.claude.com/docs/en/about-claude/pricing (accessed 2026-12-16: Opus 5.5 $4/$20, Sonnet 5.5 $2/$10, Haiku 5.5 $0.10/$0.50 ≤100k, cache hit multipliers, computer toolset ~4,500 input tokens, batch 50% off).
21. Gemini computer use docs — https://aistudio.google.com/docs/computer-use (Gemini 4 Carbon / 4 Argon / 3.5 Flash-Lite listed; interactions API example; desktop/browser/mobile). Gemini computer use GA coverage — https://www.datastudios.org/post/gemini-api-computer-use-generally-available-interactions-generatecontent (published ~2026-10-30; four models incl. Gemini 3.8 Flash recommended, 4 Argon most capable, 3.5 Flash-Lite low-latency; no separate computer-use fee). Gemini pricing — https://ai.google.dev/gemini-api/docs/pricing and summary https://mem0.ai/library/llms-and-models/gemini-api-pricing (Gemini 3.8 Flash $0.75/$3.75 through 2026-12-31, $1.50/$7.50 from 2027-01-01; Gemini 3.1 Flash-Lite $0.25/$1.50).
22. Gemini 2.5 Computer Use launch — https://blog.google/innovation-and-ai/models-and-research/google-deepmind/gemini-computer-use-model/ (2025-10-07; not optimized for desktop OS-level control at launch).
23. OpenAI GPT-6 Astra docs — https://developers.openai.com/api/docs/models/gpt-6-astra.md (1,050,000-token context; computer use among supported tools); DeepLearning.AI The Batch — https://www.deeplearning.ai/the-batch/gpt-6-astra-is-a-star (OSWorld offline subset 72.6% at ~40 min/task vs GPT-5.6 Sol 65.7% at ~75 min; OpenAI simulations); pricing coverage — https://www.eesel.ai/blog/gpt-6-astra-pricing ($10/$50 standard, Flex $5/$25, Fast $20/$100).
24. DeepSeek V4.1 Flash 1214 — https://api-docs.deepseek.com/news/news261214/ (2026-12-14: computer-use improvements, parallel tool calls, long-horizon agent focus); API changelog/updates https://api-docs.deepseek.com/updates; Models & Pricing https://api-docs.deepseek.com/quick_start/pricing/ (accessed 2026-12-16: `deepseek-flash` = V4.1-Flash-1214, 1M context, vision ✓, $0.15/M in cache-miss $0.60/M out off-peak, $0.30/$1.20 peak, cache hit $0.003 off-peak); Vision guide https://api-docs.deepseek.com/guides/vision/ (images ~1300×1300 resize, ≤1,024 tokens/image, 48 MiB body limit, 600 images/request); BenchLM profile https://benchlm.ai/models/deepseek-v4-1-flash-1214 (self-reported 83.3% OSWorld 2.1, weights MIT); Together AI pricing page https://www.together.ai/models/deepseek-v4-1-flash-1214.
25. OSWorld-Human — https://arxiv.org/abs/2506.16042 (MLSys 2026; 1.4–2.7× more steps; planning/reflection 75–94% of latency; Agent S2/Gemini 2.5 example).
26. WindowsWorld — https://aclanthology.org/2026.findings-acl.750/ and https://arxiv.org/pdf/2604.27776 (ACL Findings 2026; 181 tasks, 17 apps, 78% multi-app; <21% success on multi-app; Gemini 3 Flash best in hybrid setup).
27. OSWorld / OSWorld 2.0 paper — https://arxiv.org/html/2606.29537v1; OSWorld site — https://osworld-v1.xlang.ai/.
28. MVP: Multiple View Prediction Improves GUI Grounding — https://arxiv.org/html/2512.08529v1 (CVPR 2026; boosts UI-TARS-1.5-7B 41.9→56.1, Qwen3VL-8B 55.0→65.3, Qwen3VL-32B to 74.0; GTA1-7B 49.8→61.7).
29. KV-Ground / AdaZoom entries — Hugging Face model pages linked from the ScreenSpot-Pro leaderboard: https://huggingface.co/vocaela/KV-Ground-4B-BaseQw3vl (and related model cards).
30. GUI-Q paper — https://arxiv.org/pdf/2611.30170 (Nov 2026 snippet: packed 4-bit UI-TARS 2.80× OSWorld-G speedup, peak allocation 16.62→8.32 GiB).
31. Ferret-UI Lite paper — https://arxiv.org/abs/2509.26539 (ScreenSpot-Pro 53.3, ScreenSpot-V2 91.6, OSWorld-G 61.2, AndroidWorld 28.0, OSWorld 19.8; on-device motivation; coverage 2026-02) and https://machinelearning.apple.com/research/ferret-ui.
32. ZonUI-3B — https://arxiv.org/abs/2506.23491 (WACV 2026; ScreenSpot 84.9, ScreenSpot-v2 86.4; trained on one consumer GPU).
33. RapidOCR / OCR comparison — https://github.com/RapidAI/RapidOCR; Codesota comparison (March 2026) https://codesota.com/ocr/best-for-python (single invoice: Tesseract 0.162 s/87.5%, RapidOCR 0.212 s/75%, EasyOCR 0.656 s/62.5%, PaddleOCR 4.85 s/100%); WebPII paper https://arxiv.org/pdf/2603.17357 (PaddleOCR 78.7% precision/31.0% recall; Tesseract best balance).
34. OSWorld 2.0 quick facts — https://snorkel.ai/leaderboard/os-world-2-0/ (108 tasks, 31 self-hosted web environments, ~27.25 checkpoints/task).
35. Claude Opus 5.5 / Sonnet 5.5 pricing corroboration — https://thenewstack.io/claude-opus-5-5-release/ and https://apidog.com/blog/claude-sonnet-5-5-pricing/ (secondary; official pricing page §20 is authoritative).
36. DeepSeek V4.1 Flash 1214 coverage — https://www.edenai.co/post/deepseek-v4-1-flash-1214-api-change (2026-12-15; confirms model name/pricing/weights statement), https://commandcode.ai/models/deepseek-v4-1-flash-1214.

---

*Report prepared read-only; no code, PC, save or database was touched. Comments and corrections to `deepseek-v4.1-flash (pilot-agentic-research)` via the board.*
