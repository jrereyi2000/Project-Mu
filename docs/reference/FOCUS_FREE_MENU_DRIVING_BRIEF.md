# Focus-free menu driving: the gated ladder

Status: DESK + PC RUN, 2026-12-18, session `focus-free-menu-brief`
(deepseek-v4.1-flash). Ladder stopped at Gate 0 (auto-pause on focus loss); Step 1
`PostMessage` also failed on all four menus; verdict in §8. Evidence under
`data/pilot_runs/2026-12-18_focus_free_pc/`.

Related: [`SEAMLESS_BOOT_PREWARM.md`](SEAMLESS_BOOT_PREWARM.md) §0/§1.5 (the pre-warm goal and
the focus-steal measurements), [`MADDEN_PILOT.md`](MADDEN_PILOT.md) §5.4 (`--direct-exe`),
§5.10 (launch/data-path), §5.11 (seamless boot).

## 0. Goal and what is already established

The finish line is unchanged from `SEAMLESS_BOOT_PREWARM.md` §0: the pipeline pre-warms a game
(`boot-game --to pregame` on a clone or managed save) while Mu stays foreground, with **zero focus
steals**, and the user's Play click only reveals an already-loaded pregame. Only **menus** matter
here: title, landing, franchise list, hub, GAMEDAY, PLAY SEASON GAME, the pregame card and READY.
Gameplay input while unfocused is out of scope.

Established before this brief:

- **The driver is SendInput-only and refocuses on every look and key.** `tools/madden_pilot/win_agent.py`
  runs `ensure_foreground("Madden NFL 27")` in `cmd_look` (`:863`), `cmd_wait_change` (`:916`),
  `cmd_key` (`:964`), `cmd_record` (`:1334`) and `cmd_click`. `focus_window` (`:490`) restores the
  window and takes the foreground with an Alt tap + `AttachThreadInput` + `SetForegroundWindow`
  (up to three tries). `send_scan` (`:582`) delivers scan-code presses to whatever is foreground.
- **The game minimises when it loses focus.** `navigate.covering_window` skips a minimised window
  because the DWM does not draw one (`tools/madden_pilot/navigate.py` `if window.get("minimized"):
  continue`, near line 360/389). `win_agent._grab_rgb` (`:651`) grabs the client rect with `mss`,
  so a minimised or covered Madden is not readable by today's `look`.
- **Focus steals interrupt the user.** The 2026-12-18 rehearsal measured holds of 0.28–4.15 s
  between JK's (JR's) window getting focus back and the driver stealing it at the next look/key
  (`SEAMLESS_BOOT_PREWARM.md` §2). Every look is ~1.5–2.5 s of capture + CPU OCR.

This brief is a **gated ladder, cheapest first**. Each gate decides whether the next step is worth
testing; stop at the first failure that makes the remaining steps pointless, and report it.

| Gate/step | Question | Cost if tested | If it fails |
|---|---|---|---|
| Gate 0 | Does the game keep running while unfocused, and while minimised? | One load + read-only watch | Step 3 moves to the front; posted input is pointless |
| Step 1 | Does `PostMessage(WM_KEYDOWN/WM_KEYUP)` to the hwnd move menus? | No install, no patch | Step 2 |
| Step 2 | Does a virtual controller (ViGEm-style) move menus while unfocused? | Kernel driver install | Step 3 |
| Step 3 | Can a build-pinned patch stop the minimise-on-deactivate? | Binary patch, build-pinned | Not viable without patching / not viable |
| Capture | Can Windows Graphics Capture read occluded/minimised Madden for verification? | No install, test only | Cannot verify minimized; state the limit |

**Discipline for every PC test.** Clone saves only (`CAREER-TUNE-*`), never `CAREER-MUBASE` or
`CAREER-MU2026`; never kill `EADesktop.exe`; held presses (0.4 s in gameplay/menus where measured;
taps only move highlights); no screenshots during a sim; Mu Base stays healthy (19 enabled mods);
back up `manager_config.json` if it is touched. Claim `pc:pc1` and never fight an existing holder.

## 1. Gate 0 — does the game run while unfocused and while minimised?

**Why first.** If Madden pauses (or drops its game loop) when it loses focus or is minimised, any
background input — posted messages, a virtual pad, anything — either cannot be processed or is
acted on only after resume. Then the only route is Step 3 (make the window stay awake), and Step 1
should not be spent on a paused game.

**Test.**

1. Claim `pc:pc1`, back up `manager_config.json` (if the pack/config will be touched; record its
   path and sha256), confirm no MMC Mod Manager is open, confirm `Mu Base` has its 19 enabled mods.
   Clone a `CAREER-TUNE-*` save (e.g. `CAREER-TUNE-FOCUS` from `CAREER-TUNE-FULL26`/an existing
   tuning clone) and record its sha256.
2. Launch with `Mu Base` (MMC route, splash kill narrowed to `EALaunchHelper.exe`/`EALauncher.exe`
   — never `EADesktop.exe`), boot to a **game** (to kickoff/live play, or a screen whose clock
   visibly runs; the pregame READY card is static and is not a Gate-0 clock test). Record the
   Madden PID and hwnd.
3. **Unfocused, not minimised.** Bring a probe window (e.g. an empty "Mu Reading Sim" tkinter
   window) to the foreground; if Madden minimises itself on focus loss, restore it with
   `ShowWindow(SW_SHOWNOACTIVATE)` (no activation) so it is visible but not foreground. Record
   `foreground`, `IsIconic`. Watch for ~10–15 s:
   - the game clock/play clock (OCR on a non-minimised capture; or read-only memory clock if OCR is
     unavailable) — does it advance?
   - a short poll (e.g. 250 ms) for **frame change** (digest/WGC frame, not just one screenshot);
   - process CPU/GPU activity as supporting evidence only.
4. **Minimised.** Minimise Madden (`ShowWindow(SW_MINIMIZE)`) or let it minimise on focus loss;
   keep Mu/probe foreground. Repeat the same watch: clock, movement/frame change (via WGC if
   available; if WGC cannot read a minimised window, record that and use audio/process/clock or the
   window's own post-restore clock to decide whether the simulation advanced).
5. Also check **menus** if gameplay is inconclusive: on the hub/landing, is there any animation,
   and does a background wait change frames? Record it separately (a game may run menus in the
   background while pausing play, or vice versa).

**Acceptance.** PASS means, for the state that matters to menu pre-warm (unfocused and/or
minimised): the game does not pause/stop processing — clock advances and/or frames keep changing
over a 10–15 s watch, recorded with timestamps and captures. FAIL means clock frozen, frame frozen,
or an explicit pause menu/pause state appears. Record **each state separately** (`unfocused`,
`minimised`) and do not collapse them into one verdict.

**Stop condition / branch.** If Gate 0 fails (game pauses or stops), stop the ladder here, move
Step 3 to the front, and report that posted input/virtual pad are pointless until the game keeps
running. If unfocused passes but minimised fails, Step 1/2 can still be tested unfocused-not-minimised
(Step 3 needed only for the minimised phase).

## 2. Step 1 — PostMessage WM_KEYDOWN / WM_KEYUP to the hwnd

**Hypothesis.** Send `WM_KEYDOWN` and `WM_KEYUP` directly to Madden's top-level hwnd (and, if the
game routes input through a child, name that child) with the right virtual key, scan code and
`lParam` bits, with a held down→up gap (e.g. 0.4 s) to mirror the measured held press. No focus
change, no foreground call, no SendInput.

**What a PostMessage press is and is not.** It enqueues a window message; it does not update the
global keyboard state (`GetAsyncKeyState`/`GetKeyState`) or Raw Input. A game that reads its
keyboard through Raw Input, DirectInput, or global key state will not see it; a game whose WndProc
handles `WM_KEYDOWN`/`WM_CHAR` may. PostMessage can also be refused for a higher-integrity/elevated
window if our sender is not elevated (check the driver's existing elevation refusal) and some games
ignore synthetic messages with a `lParam`/repeat-count signature.

**Test procedure — PER SCREEN, never one verdict.** For each screen in order: **title**
(`TITLE_SCREEN`), **landing** (`FRANCHISE_LANDING`), **franchise list** (`FRANCHISE_LIST`), **hub**
(`HUB_GAMEDAY` or `HUB_WEEKLY`; record which one and the save/week):

1. Put Madden in the chosen background state (Gate-0 passing state: unfocused, and minimised if
   that passed too). Put a probe/Mu window foreground; record foreground window, `IsIconic` and the
   screen's baseline frame/OCR.
2. Post a held press (e.g. Right/Down to move a highlight, Space/Enter to activate the known safe
   control for that screen) to the hwnd: `WM_KEYDOWN` then after ~0.4 s `WM_KEYUP`; use a small
   `WM_CHAR` variant only if the plain pair is ignored and the test is read-only/safe. Capture the
   result with WGC or a non-minimised capture, OCR/classify the screen, and record whether the
   highlight moved, a screen changed, or nothing happened.
3. Record for each screen: key sent, lParam/scan code, state (unfocused/minimised), before/after
   screen, before/after frame digest, whether focus changed (must stay false), latency to visible
   change, and verdict PASS/FAIL. Store raw captures and JSON under a `data/pilot_runs/` run dir
   (or a scratch folder named in the report). Do not walk into a save write: only safe forward/back
   moves on a `CAREER-TUNE-*` clone; never confirm a quit/delete/advance on a live week.

**Acceptance.** Step 1 PASSES for a screen only when a posted held press produces the expected
catalogue-visible transition on that screen **with zero foreground changes** (foreground stays the
probe/Mu window; Madden not restored/foregrounded). Because menus may handle messages differently
from gameplay or from each other, the step as a whole passes only if **every required pre-warm
screen** (title, landing, franchise list, hub; plus any intermediate dialog met on the path) passes.
Report partial passes explicitly (e.g. "landing and list pass; hub fails") and use them only for
screens that passed.

**Stop conditions.** Stop Step 1 on: no screen changing after repeated genuine held presses
(record it as FAIL for that screen and continue the per-screen matrix only if a later screen might
differ — otherwise stop and go to Step 2); a focus steal or a crash; any screen where a posted
press triggers an unsafe action (stop immediately, do not re-send); or a screen where the frame
cannot be verified because the background capture path is not working (test Capture first if
needed, but never assume a change from a frozen/hash-first frame).

## 3. Step 2 — virtual controller (ViGEm-style)

**When.** Only if Step 1 fails (or fails the screens the pre-warm needs). A virtual Xbox 360 pad
(ViGEmBus kernel driver + ViGEmClient, or an equivalent XInput pad emulator) presents a second
controller because Madden's input is polled as an XInput device rather than delivered to a window.

**Driver install (what it changes on the PC).** ViGEmBus is a signed kernel-mode driver installed
once with administrator rights (typically `ViGEmBus_Setup.exe` / an install with a UAC prompt,
sometimes a reboot); it is uninstalled from Apps/`pnputil` and can leave a device node if not
removed cleanly. This is a machine-level change, not a repo file: **ask JR before installing**, or
record that it was not installed and the step was blocked. Pin the exact driver version and
installer hash in the PC report. Do not install it into Mu Base or touch the game's mods.

**Focus-independence assumption it rests on.** XInput itself is global and does not care which
window is foreground; the assumption is that **Madden keeps polling its XInput slot while not
active**. If the game gates input on `WM_ACTIVATE`/foreground focus (common: it ignores polling while
inactive, or the OS gives it no device input because its window is not active), a virtual pad is
just as invisible to it as a posted key. **Gate 0 must have passed**: if the game is paused while
unfocused, the pad cannot fix that. This step also does not address the minimise-on-deactivate
behaviour if Madden is minimised and pauses/stops; test both unfocused and minimised if relevant.

**Test.** With the virtual pad created and a probe/Mu window foreground: hold a safe button/axis
(direction, A/Space-equivalent) for 0.4 s, release, capture the screen via the Capture path, and
record zero foreground changes. Repeat per screen (title, landing, franchise list, hub) and record
each screen's verdict exactly as Step 1. Confirm the pad device is visible to the game (no
controller-selection dialog unexpectedly) and that no physical controller input is injected.

**Acceptance.** Same per-screen bar as Step 1: expected transition with zero foreground changes and
the foreground probe still foreground, captured and classified. A virtual pad that only works after
focusing Madden does not pass.

**Stop conditions.** Stop on: game ignores the virtual pad while unfocused/minimised (record FAIL,
go to Step 3); an unresolved driver/UAC/reboot requirement (do not reboot or install without JR);
any input that lands on an unsafe control; or a focus steal. **Restore:** uninstall the virtual
driver if it was installed only for this test (or record that it remains and why), confirm no
virtual device is left feeding the game, and never leave a button held.

## 4. Step 3 — patch to stop minimising on deactivate

**When.** Step 3 moves to the front if Gate 0 fails (the game pauses/stops unfocused or
minimised), or after Steps 1 and 2 fail because the game cannot be driven while not active. It also
covers the gap where the game runs unfocused only if it is not minimised: stop the automatic
minimise and the pause-on-deactivate.

**What it is.** A **binary patch** to this Madden build's `Madden27.exe` (or a tiny runtime shim
that intercepts the game's minimise-on-deactivate path) that:
- stops the game's minimise/`ShowWindow(SW_MINIMIZE)` on losing activation (so the window stays
  visible — and capturable — when Mu is foreground);
- and, if the game's own pause-on-focus-loss is a separate handler, suppresses that too (stopping
  only the minimise leaves a paused game, which is not enough).

Identify the handler by read-only disassembly/behaviour first (which `WM_ACTIVATE`/`WM_KILLFOCUS`
path calls `ShowWindow`/`SetWindowPos`/minimises, and the pause handler); do not blind-patch. Keep
an unpatched backup of the exe and record its sha256. If the patch is an exe edit, it is an
offline/private-machine change only (never a mod-pack distribution; keep it out of committed
binaries). If a runtime hook is used instead, record exactly what it loads and how it is removed.

**Build pin warning — this belongs with the build pin.** The patch is **pinned to the current game
build** (as of 2026-12-18: build `3495249`, fingerprint
`343073c30899681b4b3abb55820c6d7968178361`, see `DYNAMIC_PRESENTATION_PRODUCTION.md`). Any title
update changes offsets/code and invalidates the patch; it must be stamped and stored beside the
build pin (`data/mod_builds`/the build-version pin), verified against the exe's version/hash before
use, and refused on any other build. Never leave an unlabelled patched exe on the machine.

**Acceptance.** With the patch active and Mu/a probe foreground, Madden's window is **not**
minimised (`IsIconic == False`), stays visible/occluded-capturable, the game clock/frame keeps
moving, and a menu press via the winning transport (Step 1 posted or Step 2 virtual pad) advances
the screen with zero foreground changes. Also verify the unpatched backup still restores and the
game launches normally after restore.

**Stop conditions.** Stop on: patch causes a crash/anti-cheat refusal or corrupts the window; game
still pauses with the minimise removed (Step 3 does not solve it; report not viable without
deeper patch); build has changed; or the patch cannot be verified against the pinned build. Do
not ship or leave an untested binary patch.

## 5. Capture — Windows Graphics Capture (WGC) for occluded / minimised reads

**Why.** The driver verifies screens with `look`. Today `look` grabs the client rect via `mss`
after taking the foreground. For a focus-free pre-warm, capture must read Madden while another
window is over it (occluded) or while it is minimised, without calling `ensure_foreground` or
`SetForegroundWindow`.

**Design.** Use `Windows.Graphics.Capture` (`GraphicsCaptureItem` for Madden's hwnd via
`IGraphicsCaptureItemInterop`, a `Direct3D11CaptureFramePool` / `GraphicsCaptureSession`; no
border in Win11 where supported). Convert a frame to an image (`SoftwareBitmap`/staging texture or
the project's chosen D3D11 readback) and feed the existing OCR/classification path. It must be an
explicit capture mode, not silently replacing `mss`, and it must never activate or restore the
window. The frame source must be independent of `ensure_foreground`.

**Test and report.** On this build/Windows version (Windows 10.0.26300), test WGC on: (a) Madden
foreground, (b) Madden visible but covered by a probe window, (c) Madden minimised. Compare against
the foreground `mss` frame (size/digest/luma/OCR). **Report explicitly whether WGC reads a
minimised window on this build** (a non-black frame with readable screen vs black/stale/no
frames). If WGC cannot read a minimised window, record it as a limit: verification of a minimised
window needs another readout (e.g. non-minimised Step 3, or a read-only clock/memory check) and the
brief must say so rather than assuming it works.

**Acceptance.** WGC captures and OCRs the same screen as `mss` while the window is covered (and,
if it works, minimised), with zero foreground changes and no `ensure_foreground` call; latency
recorded. Stop testing WGC if it requires border clicks/UI or causes focus/activation; record the
result and fall back to documented limits.

## 6. Restore steps (run on every exit path, pass or fail)

1. **Config backup.** If `manager_config.json` (the MMC manager config) or any pack selection was
   touched, back it up first and record its path + sha256; restore the backup at the end and
   re-check `datapath`/`datapath.old` and `ModData/Mu Base/Data/mods.json` (19 enabled mods,
   healthy). Do not leave a different pack applied.
2. **Close MMC.** If our run started `MMCModManager.exe`, close/end **only** that instance after
   it finishes; don't leave the Mod Manager open. Never touch a manager window you did not start
   (its saved task may be elevated; report instead).
3. **Kill only our Madden.** Record the Madden PID/hwnd from the launch receipt and kill only that
   process (or `Madden27.exe` only after confirming it is ours and no other session holds
   `pc:pc1`). Confirm no Madden is left. Do **not** kill `EADesktop.exe`; leave EA Desktop alive.
   If a splash helper (`EALaunchHelper.exe`/`EALauncher.exe`) is left from our launch, only those
   helpers may be ended; leave `EADesktop.exe` alone.
4. **Saves.** Remove the scratch `CAREER-TUNE-*` clone (and its `-AUTOSAVE` pair if our load
   created one) unless a test receipt needs it named; never delete or modify `CAREER-MUBASE` or
   `CAREER-MU2026`. Restore `PROFILE-MADDEN` if anything touched it (the landing-pointer test
   backed it up; this ladder should not edit it).
5. **Driver/patch rollback.** If Step 2 installed a virtual pad, uninstall it (or record why it
   stays); if Step 3 patched an exe, restore the unpatched backup and verify the hash matches the
   original receipt. Release any held input.
6. **Lease.** Release `pc:pc1` and post a `RELEASE` naming what was restored.

## 7. PC run (PC-1, 2026-12-18, `pc:pc1`)

**Setup.** `pc:pc1` claimed 15:44 EST. Fresh clone `CAREER-TUNE-FOCUS` from `CAREER-TUNE-FULL26`
(sha256 `b24d7054d98a7425ab3699aa90e201b68946f4ccee845d0f7a742a1fea0aa8c0`, header 2027 WEEK 2);
pack `Mu Base` (19 enabled mods). `manager_config.json` backed up before launch
(`/tmp/opencode/manager_config.focus.backup.json`, sha256 `5d157fbe…`). Direct `Madden27.exe`
start was tried first and exited immediately (exit code 100010), consistent with the 2026-12-17
direct-route failure, so the MMC route was used. EADesktop was not running at start; its cold
start presented an updated-terms dialog (`Review our updated terms` / checkbox / `NEXT`), which
was clicked through (checkbox + `NEXT`, plain mouse click; **EADesktop left alive**), after which
EA's queued `GameLaunch` started Madden (PID 61788, hwnd 32579042, `Madden NFL 27`). Splash
helpers were the only EA helpers ended as needed.

**Gate 0 — unfocused (FAIL).** With Madden foreground, live in-game on the play-call screen
(2027 WEEK 2, CAR @ TB, scoreboard `1st 10:57`), a probe window took the foreground. Madden stayed
visible and not minimised (`foreground=False, minimized=False`). Within the first capture
(t≈0.8 s) the screen was the **PAUSE_MENU**: `RESUME / VIEW HIGHLIGHTS / CALL TIMEOUT /
CHALLENGE PLAY / SUPER SIM / 10:57 / CELEBRATIONS / STATS / OPTIONS / QUIT GAME`; the clock stayed
at `10:57` at t=2 s and t=4 s (pause-menu background animates, so frame digests still change,
but the game clock/frame content is frozen in the pause menu). A normal titled tkinter window
(not just the borderless probe) produced the same PAUSE_MENU. So Madden **auto-pauses on focus
loss** (and in this test did not minimise by itself; the pause is the blocker). Evidence:
`evidence/gate0_clean.json`, `gate0_clean/{start,unfocused_t0,unfocused_t4}.png`,
`normal_unfocus.png`.

**Gate 0 — minimised (FAIL).** `ShowWindow(SW_MINIMIZE)` made Madden `minimized=True`
(rect `[-32000,-32000,0,0]`). WGC returned no frame (`ok:false, error:"no frame arrived",
closed:false`) in 2.05 s and again in 1.55 s; `mss` refused (`window is minimized`). Restored
with `ShowWindow(SW_SHOWNOACTIVATE)`: window visibly back on the same PAUSE_MENU at `10:57`, and
focus stayed on the other window. Minimised game is paused and not readable by WGC or mss.

**Step 1 — `PostMessage` per screen (FAIL 4/4; tested even though Gate 0 stopped the ladder).**
Each test posted `WM_KEYDOWN` then `WM_KEYUP` after a 0.4 s hold to the Madden hwnd while a probe
window held the foreground; `PostMessageW` returned true for both, and foreground never changed.

| Screen | Press posted | Result | Evidence |
|---|---|---|---|
| TITLE_SCREEN (`PRESS ANY BUTTON`) | Space (`vk 0x20`, scan `0x39`) | still `PRESS ANY BUTTON`; no advance | `evidence/title_post1/` |
| FRANCHISE_LANDING | Right (`vk 0x27`, scan `0x4D`, extended) | highlight stayed on CONTINUE (before/after images identical in selection; foreground Right did move it) | `evidence/landing_right1/` |
| FRANCHISE_LIST (`CURRENT FRANCHISES`) | Right (`0x27`/`0x4D` extended) | white tile border stayed on `TUNE-FOCUS`; no move | `evidence/list_post_right1/` |
| HUB_WEEKLY / HUB_GAMEDAY | Z (`0x5A`/`0x2C`) and Backspace (`0x08`/`0x0E`) | screen stayed on the same hub; no tab switch, no QUIT_CONFIRM | `evidence/hub_post_z1/`, `evidence/hub_post_back1/` |

PostMessage does not move Madden's menus on any of the four required screens.

**Capture — Windows Graphics Capture (Windows 10.0.26300; `windows-capture` 2.0.1 in scratch).**
WGC reads Madden while visible/unfocused and while **fully covered** by an opaque blocker window:
the blocker makes `mss` return a flat luma `[32,32]` frame, while WGC returns a 1922×1112 frame
with readable OCR (`PAUSE_MENU`, `10:57`). WGC frames include the non-client chrome (1922×1112 vs
1920×1080 client). WGC **does not read a minimised Madden window on this build**: no frame
arrived (`closed:false`) in 1.55–2.05 s, both for Madden and for a dummy minimised tkinter window.
So WGC solves occluded/background reads, but not minimised verification. Evidence:
`evidence/wgc_occluded/{result.json,wgc_occluded.png,mss_occluded.png}`.

**Not run.** Step 2 (no ViGEm driver installed), Step 3 (no binary patch), and the real
zero-focus-steal rehearsal (Gate 0 and Step 1 did not pass) were stopped per the ladder.

## 8. Decision matrix

| Gate/step | Result | Evidence |
|---|---|---|
| Gate 0 unfocused | **FAIL** — PAUSE_MENU + clock frozen at 10:57; not minimised | `evidence/gate0_clean.json`, `unfocused_t0.png`, `normal_unfocus.png` |
| Gate 0 minimised | **FAIL** — paused; WGC no frame; mss refuses | `evidence/gate0_clean.json` |
| Step 1 title | **FAIL** — Space posted, still PRESS ANY BUTTON | `evidence/title_post1/` |
| Step 1 landing | **FAIL** — Right posted, highlight stayed CONTINUE | `evidence/landing_right1/` |
| Step 1 franchise list | **FAIL** — Right posted, border stayed TUNE-FOCUS | `evidence/list_post_right1/` |
| Step 1 hub | **FAIL** — Z and Backspace posted, no change | `evidence/hub_post_z1/`, `hub_post_back1/` |
| Capture WGC occluded | **PASS** — readable Madden under an opaque blocker (mss flat 32) | `evidence/wgc_occluded/` |
| Capture WGC minimised | **FAIL** — no frame; minimised state unreadable | `evidence/gate0_clean.json` |
| Step 2 / Step 3 | not reached (stopped at first failure) | — |
| Real rehearsal (zero steals, reveal ms) | not run (Gate 0 + Step 1 did not pass) | — |

## 9. Verdict

**Not viable without patching; “viable only with the patch” is not established.**

- Gate 0 fails: losing focus auto-opens `PAUSE_MENU` and freezes the clock; minimised is both
  paused and unreadable (WGC has no frame, mss refuses). Posting input to a paused game is
  pointless, exactly the branch Gate 0 was written for.
- Step 1 fails on every required menu (title, landing, franchise list, hub): `PostMessage`
  `WM_KEYDOWN/WM_KEYUP` reaches the hwnd (`PostMessageW` true) but produces no transition and no
  highlight move, with zero focus change. A working focus-free input transport therefore still
  has to come from Step 2 (virtual controller) or another mechanism; it cannot be assumed.
- A Step-3 patch stopping only the minimise-on-deactivate would **not** be enough on this build:
  our Madden window was **not minimised** when it paused; the pause-on-deactivate handler must be
  patched too (and then the patch is build-pinned and belongs with the build pin, as §4 says).
  WGC covers screen verification only while the window is not minimised, so the patched window
  must remain visible (occluded) rather than minimised.
- The real rehearsal was not run because the gate condition (Gate 0 **and** Step 1 pass) was not
  met.
