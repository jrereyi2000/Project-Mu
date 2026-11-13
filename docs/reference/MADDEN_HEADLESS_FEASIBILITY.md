# Madden Headless / Minimised / Multi-Instance — Feasibility

Study by `madden-headless` (claude-opus-5-5), 2026-11-13, for orchestrator-3's brief (board M-1372, from JR in chat: "evaluate controlling the Madden window when minimized — headless control, ideally multiple instances"). **Offline study.** No PC claim, no Windows process started, no key pressed and no frame captured. The only things read on the PC were files under `/mnt/c`. Nothing was built.

Each claim below is labelled with how sure it is. **Measured** means it was seen on JR's PC, and the source is given. **Windows behaviour** means documented or well-established Windows/DirectX behaviour that has not been tried with Madden. **Unknown** means only a run on the PC can settle it.

## 0. Verdict

| Question | Verdict | One-line reason |
|---|---|---|
| **(1) Drive Madden while it is minimised** | **Not feasible.** | A minimised Madden has no client area, so there are no frames to read. `SendInput` only ever reaches the foreground window. The pilot navigates by OCR of frames, so with no frames it is blind on every screen, not only in `/steer`. One sub-question is worth a 20-minute measurement: does a minimised Madden **keep simulating** a week advance or a super-sim? If it does, the pilot can let go of the focus during long sims. That saves JR's desktop time but makes nothing parallel. |
| **(2) A headless route on this PC** | **Not feasible on the one desktop.** **Possible in principle in a separate VM**, but unproven and heavy, and not worth doing on this PC. | Off-screen rendering, a virtual monitor and DXGI duplication all leave Madden on JR's interactive desktop, where it still needs the foreground for keys. They change **where** the frames go, not **who has the focus**. A second Windows client session cannot run at the same time as the console. Only a Hyper-V VM with a GPU partition gives Madden its own desktop and its own focus while still rendering real GPU frames. |
| **(3) More than one Madden at once** | **Not feasible on one Windows desktop.** **Only via a second Windows machine** (a VM as in (2), or a second physical PC). | Even if a second instance started, the two would fight for the single foreground. The one in the background minimises and has no frames. The mod install (`ModData`, `CryptBase.dll`), the Mod Manager config and the saves folder are each single per install or per user. The EA account is also likely limited to one active session. |

**Bottom line for JR:** on this PC, PC-bound work stays serial. The pilot can become a little less intrusive (S1 below). Real parallelism needs a second Windows machine with its own GPU slice. That is a hardware and licensing decision, best made with the SFF build, because this PC is due to be wiped and returned (`PC_HARDWARE.md`, Day 80).

## 1. What is known about Madden on this PC

| Fact | Source | Grade |
|---|---|---|
| The window is `Madden NFL 27`: a borderless `WS_POPUP` (style `0x14000000`) with a 2560×1440 client area at (0,0). | `docs/done/MADDEN_PILOT_AND_TUNING_PLAN.md:163`, `MADDEN_PILOT.md` §1 | Measured |
| **It minimises whenever it loses focus.** The rect goes to (-32000,-32000) at 0×0. In the spike, the Claude desktop app took the focus. | same, `:163` | Measured |
| Madden can take the focus back itself. "A starting sim or a notification can steal it back once." | `win_agent.py:183-185` (P2-01, 2026-11-10) | Measured |
| The driver sends input as hardware scan codes through `SendInput`. Virtual-key-only events are ignored because "games read raw input". | `win_agent.py:65`, `:253-263` | Design note |
| Capture uses `mss`, a screen-rectangle grab of what the screen shows. It is not a window-surface capture. `_grab_rgb` already raises "is it minimized?" on an empty rect. | `win_agent.py:291-299` | Code |
| Every `look`, `key` and `record` goes through `ensure_foreground`: restore, Alt tap, `AttachThreadInput` and `SetForegroundWindow`, up to three tries with a 1.5 s settle each, refusing after 20 s. | `win_agent.py:179-238` | Code |
| Madden is not elevated, so `SendInput` from the normal user reaches it. | plan `:162` | Measured |
| Install: `C:\Program Files\EA Games\Madden NFL 27\` (EA app, `Electronic Arts\EA Desktop` in LocalAppData). D3D12 renderer (`Engine.Render.Core2.PlatformPcDx12.dll`), DirectStorage (`dstorage.dll`). | directory listing, 2026-11-13 | Read on disk |
| The EA anti-cheat launcher is swapped for MMC's (`_EAAntiCheat.GameServiceLauncher.exe` is the original). The mod manager writes `CryptBase.dll` and `ModData\` **into the game folder**. Mods force offline play ("Mods require being offline", the `ACCOUNT_ERROR` screen). | `docs/MOD_INSTALL.md:19-21`, `MADDEN_PILOT.md` §3 | Measured |
| Saves are in the per-user `Documents\Madden NFL 27\saves\` (44 entries today). The Mod Manager config is per-user too: `%LocalAppData%\MMC\manager_config.json`. | `.env` / `PC_MIGRATION_PLAN.md:78`, `MOD_INSTALL.md` | Read on disk |
| `launch` refuses while another `MMCModManager.exe` is open, because two managers race over `ModData`. | `MADDEN_PILOT.md` §4 `launch` | Code |
| Hardware: Ryzen 7 9700X, RTX 5070 Ti 16 GB, "24GB–32GB" DDR5 (the exact size is not recorded), with WSL2 capped at 12 GB. | `PC_HARDWARE.md`, `PC_MIGRATION_PLAN.md:78` | Recorded |
| **Everything the pilot does reads frames**: screen classification, the selected row, the week header, the scorebug clock, `/steer`'s segment capture. Stats come from the save, but **navigation never does**. | `MADDEN_PILOT.md` §1 | Code |

The last row matters for every question. "Headless" in `V2_MASTER_PLAN.md` §1 ("Madden 27 is a Headless 60-Minute Physics Engine") describes Madden's **role**. It is not a mode the game has. No route that removes frames can keep the pilot working, because the pilot is a frame reader.

## 2. Question 1: driving a minimised Madden

### 2.1 Frames: none

- **Measured:** minimised, the client rect is 0×0 at (-32000,-32000). `mss` grabs a screen rectangle, so it has nothing to grab. Pointed at the old rect, it would capture whatever window is underneath.
- **Windows behaviour:** DWM holds no live surface for a minimised window. `Windows.Graphics.Capture` (window capture) stops delivering new frames while its target is minimised. `PrintWindow`, even with `PW_RENDERFULLCONTENT`, returns black or the last frame for a D3D12 flip-model swapchain. A D3D game that is minimised typically gets `DXGI_STATUS_OCCLUDED` from `Present`, and most stop rendering. No capture API produces new frames from a minimised D3D12 window.

### 2.2 Input: `SendInput` cannot target it

- **Windows behaviour:** `SendInput` injects into the system input stream, which Windows delivers to the **foreground** thread. It has no window argument. A minimised window is never the foreground window, so its keys go to whatever is in front: JR's editor, a terminal, the Claude app. That is why `key` refuses when the focus check fails (`win_agent.py:16-18`). It is a safety rule, not a limitation to work around.
- `PostMessage(hwnd, WM_KEYDOWN, …)` does reach a background window's message queue. Games that read Raw Input or DirectInput ignore those messages, and the driver's own note says the same (`win_agent.py:65`). Not tried with Madden. Expected to fail.
- **A virtual game controller** (a ViGEm-class driver presenting an Xbox pad) is **not** routed by focus. XInput is polled. But many games, and Frostbite titles in particular, drop pad input while unfocused, and a minimised Madden would still have no frames. It needs an admin driver install, and ViGEmBus has been unmaintained since 2023. **Unknown** whether Madden reads a pad in the background. Even if it does, (2.1) still applies.

### 2.3 Simulation: unknown, and the one thing worth measuring

**Unknown:** whether Madden **keeps simulating** while minimised, for example during a FORCE ADVANCE week sim or a super-sim `CHANGE OF POSSESSION`. Some games keep their logic thread running when occluded and only stop presenting. Others pause the whole loop on focus loss. This is the only part of (1) that could change how the pilot works:

- **If it keeps simulating:** the pilot could press ADVANCE, then **stop holding the focus** while the sim runs. Today every `look` in a wait loop refocuses (`ensure_foreground`), so a long wait takes the screen every poll. It could instead read only window state, which costs no focus (`windows`), and refocus once at the end to read the result. JR gets the desktop back for the length of the sim. It is still one Madden doing one thing, so **nothing becomes parallel**.
- **If it pauses:** nothing changes. The pilot must hold the focus for the whole sim, as it does now.

### 2.4 The half-step: not minimised, but not in front

Madden minimising on focus loss is typical of a borderless "fullscreen" mode. If Madden 27 offers a true **Windowed** display mode (most Frostbite PC titles do), the window might stay drawn when unfocused. That would give:

- frames while unfocused, if it keeps presenting, so a `look` could skip the refocus;
- **still no keys without the foreground**, because (2.2) does not change. Every press would still need a refocus, though a cheaper one with no restore.

`UserSettings.dat` holds the 2560×1440 mode (`0x0a00`, `0x05a0` at offsets 8 and 12). The display-mode byte has not been decoded, so whether a windowed mode exists and what it does are **Unknown**. Windowed rendering may also differ from the borderless mode JR plays in (scaling, the `/steer` frame size, catalogue OCR boxes measured at 2560×1440). The catalogue would need to be re-checked at the new size.

**Verdict (1): not feasible as asked.** S1 and S2 below are two cheap measurements that tell whether a focus-light pilot is worth a small build.

## 3. Question 2: a headless route on this PC

The question that matters for every route is **does Madden get its own foreground?** Where the frames go is secondary.

| Route | Frames | Own focus? | Verdict |
|---|---|---|---|
| **Off-screen / no-window rendering** | — | — | **Not feasible.** No headless, null-renderer or off-screen flag is known for retail Frostbite/Madden 27. Making one would mean modding the engine's render path. MMC/Frosty mods change assets, not the executable's presentation, and the crash dumps in `DYNAMIC_PRESENTATION_RESEARCH.md` show how fragile even front-end edits are. With no frames, the pilot is blind anyway (§1). |
| **Virtual display** (an IddCx indirect-display driver such as Parsec's Virtual Display, which JR already uses for couch play, or a generic virtual-display driver) | Yes. Madden renders on the GPU to a monitor nobody looks at, and `mss`/DXGI duplication captures it. | **No.** It is the same desktop and the same single foreground. | **Doesn't solve the problem.** JR's physical screen is no longer covered, but the moment JR clicks his own window, Madden loses the focus and minimises (measured). It helps only together with the S2 windowed mode, and even then keys still need the foreground. |
| **DXGI Desktop Duplication** | Yes, per monitor and GPU-side, cheaper than `mss` at high fps. | **No.** | **Not a headless route.** It is a better capture backend, useful if `/steer` ever wants more than 5–10 fps over 600 s. It needs the window visible on some output, so it changes nothing here. |
| **A second Windows session** (RDP, Fast User Switching) | In an RDP session, frames go through the RDP display adapter. They may fall back to software rendering unless the "hardware graphics adapter for RDP" policy is on, and when the client disconnects the session has no display. A fast-user-switched background session is not presented at all. | Only one session is **active** at a time on Windows 11 client. | **Not feasible on Windows 11 client.** Windows 11 client editions allow one interactive session at a time. RDP to the console user takes over that session, and a second user's RDP login disconnects the console. Running sessions side by side needs Windows Server/RDS licensing or patching `termsrv.dll`, which breaks the licence and is not recommended. The Windows edition on this PC is not recorded (Home has no RDP host at all). |
| **Hyper-V VM with a GPU partition (GPU-P)** | **Real GPU frames** inside the VM (a slice of the 5070 Ti), captured inside the VM by the same driver. | **Yes.** It is a separate machine with its own desktop, foreground, Documents and saves folder. | **Possible in principle, unproven, heavy.** This is the only route that both keeps real rendered frames (so `/steer` and the OCR catalogue still work) and frees JR's desktop. Risks are in §5. |

**What a headless route would lose.** Any route without real presented frames loses **all** pilot navigation (classification, highlight reading, week header, clock), not only `/steer`'s broadcast captures. A sim-only Madden with no frames would also need a different way to drive menus, and none exists. The GPU-P VM loses nothing in principle. In practice: a slice of the GPU (frame pacing and video quality for `/steer` would have to be re-measured), maybe audio, and the catalogue's OCR boxes if the VM's resolution differs from 2560×1440.

**Verdict (2):** not feasible on JR's one desktop. A GPU-P VM is the only real headless route, and it should be treated as an infrastructure project, not a pilot feature.

## 4. Question 3: more than one Madden at once

**On one Windows desktop: not feasible**, for three independent reasons. Any one of them is enough:

1. **Focus.** There is one foreground. With two instances, only the front one takes keys, and the other loses the focus, minimises (measured behaviour for one instance) and has no frames (§2.1). The pilot could time-share them by refocusing each in turn, which is serial again. It would gain anything only if a minimised Madden keeps simulating (S1), and even then only during long sims.
2. **Single install state.** The MMC launch writes `CryptBase.dll` and `ModData\` into the game folder, so one install carries one applied pack at a time. The pilot already refuses a second `MMCModManager.exe` (they race over `ModData`). A second install would need its own folder, its own MMC launcher swap and its own Mod Manager config. MMC keeps one config per user (`%LocalAppData%\MMC\manager_config.json`), and the EA app tracks one install path per game. **Unknown** whether `Madden27.exe` can be started from a second folder outside the EA app at all.
3. **Single-instance guards.** Frostbite titles and the EA app usually refuse a second running copy ("game is already running", often a named mutex). **Unknown** for Madden 27. Tools that isolate named objects (Sandboxie-style) sometimes get past this, but they also hide the GPU and anti-cheat state, and they do nothing about reasons 1 and 2.

The saves folder is per-user Documents, so two instances under one user would share `saves\`. The pilot's park/restore (`MADDEN_PILOT.md` §5.1) and the "no other PC job while saves are parked" rule assume a single Madden.

**A second Windows user on the same PC** gives a separate Documents, saves folder and MMC config, but not a second **active** session (§3). **Not feasible.**

**The only way PC-bound work parallelises is a second Windows machine:** the GPU-P VM from §3, or a second physical PC. Each has its own install, mod pack, saves folder, Windows Python driver and focus. The pilot needs little change: `MU_WIN_PYTHON` and `MADDEN_SAVES_DIR` already pick the driver and the saves path per environment. The `Madden PC` claim would become one claim per machine.

## 5. Risks of the only feasible route (a second Windows machine / GPU-P VM)

| Risk | Grade | Note |
|---|---|---|
| **One EA account, two machines at once.** The EA app may sign out or block one when the other launches. Madden runs offline under mods, but the EA app still licenses the launch. | Unknown, likely a blocker | This could rule out simultaneous play on one account entirely. A second Madden licence on a second EA account would avoid it, at the cost of a second purchase. |
| **Anti-cheat refuses VMs.** EA Javelin is known to refuse VMs. With MMC's launcher swapped in, whether any VM check still runs is **Unknown**. | Unknown | It has to be the first thing tested in a VM, before any other effort. |
| **GPU-P on an RTX 50-series card with the current driver.** GPU-P on Windows 11 client is not officially productised (community scripts set it up). D3D12 and DirectStorage inside a partition usually work, but this is not known for Blackwell or Madden. | Unknown | Driver updates on the host can break the VM. |
| **Resources.** RAM is "24–32 GB" with WSL taking 12 GB. Two Maddens (host + VM), plus Docker Postgres, Ollama `gemma4:12b` and WSL, very likely do not fit at 24 GB, and are tight at 32 GB. Both copies share the 16 GB of VRAM. | Recorded/likely | Two copies running at once may halve frame rate, which `/steer`'s captures would show. |
| **Windows edition and licences.** Full Hyper-V needs Pro or Enterprise. A VM needs its own Windows licence and a second ~100 GB+ install, with mods re-applied inside it. | Edition unknown | `winver` on the PC settles it. |
| **This PC is temporary.** `PC_HARDWARE.md`: Day 80 wipe and return, then the SFF build. A VM, driver or virtual-display install done now is lost. | Recorded | Any infrastructure for this belongs on the SFF build. |
| **Safety rules.** The abort gestures (top-left corner, right button held) are read from the machine the driver runs on. Inside a VM, JR's physical mouse is the VM's only when the VM console has it. | Design | A VM driver needs its own abort, such as a host-side kill of the VM's driver process. |

## 6. Spike plan (only for the parts that are unknown and cheap)

Every step waits for a free PC (`p4-06-tune` holds it for P4-06), **JR's word**, and a `CLAIM · Madden PC` on the board. Each step uses a `CAREER-TUNE-*` clone and only the commands the driver already has. **No step installs anything or changes code.**

**S1: does a minimised Madden keep simulating? (≈20 min, no install, no build)**
1. `clone-save` a letters-only `CAREER-TUNE-HEADLESS` from a regular-season week. `sim-season`'s week path takes it to `FORCE_ADVANCE_CONFIRM`.
2. Confirm SIM AHEAD, then take the focus away **once** with the existing `focus --title <an Explorer or terminal window>`. Read only `windows --title "^Madden NFL 27$"` (no refocus) every 10 s for 90 s, and record `minimized`.
3. Refocus and `look`. Record the hub header week and the save's mtime against the time the focus was taken. **Pass (sim continues):** the week has moved, and the save or autosave was written while minimised. **Fail:** the week moved only after the refocus.
4. Repeat once in-game, using `/steer`'s rules: one super-sim `CHANGE OF POSSESSION`, minimise for 30 s, refocus, and read the scorebug clock.
5. Quit through the normal path. The output is a short table on the board. **Decision:** a pass justifies a small proposed change, a "focus-light wait" in `win_agent`/`navigate` that polls window state instead of refocusing during long sims, through `/propose` and JR's approval. A fail closes question (1) for good.

**S2: does a windowed Madden stay drawn when unfocused? (≈15 min, a settings change, reverted)**
1. JR (or `set-setting`, on a pack with the main-menu settings, not Mu Franchise Only) checks whether DISPLAY MODE offers **Windowed**. If it doesn't, S2 ends there, and that is a result.
2. In windowed mode: take the focus away (as in S1.2) and read `windows`. **Pass:** `minimized` stays false and the rect stays non-zero.
3. Whether it still **presents** while unfocused cannot be measured with today's driver, because `look` and `record` always refocus first. Measuring it needs a `look --no-focus` flag, a small build that waits for JR's approval. Until then, JR can just watch the window for movement on a super-sim play.
4. Revert to the borderless mode and record the settings file's bytes before and after. That also decodes the display-mode byte in `UserSettings.dat` for later.

**S3 and later: not recommended on this PC.** A virtual-controller test (an admin driver install) and the GPU-P VM both belong to the SFF build, if JR wants parallel Madden. They should start with the two cheapest blockers: (a) does the EA app allow the same account to run Madden on two machines at once, and (b) does the modded Madden launch at all inside a VM. Either "no" ends the route before any GPU-P work.

## 7. What this study did not do

- It did not run Madden, start any Windows process, press keys, capture frames or claim the PC.
- It did not check the Windows edition, the exact RAM size or the monitor count. Each is a one-line check on the PC and would firm up §3 and §5.
- It did not decode `UserSettings.dat` beyond the resolution.
- Windows and DirectX behaviour is stated from documentation and common practice. None of it has been tested against Madden 27 here, and the "Unknown" rows are the ones a spike has to settle.
