# Unblocked PC Control Plan (Background / Non-Exclusive Madden Pilot)

**Status:** Not Started (Top Priority after `p8-12-boot` finishes)
**Goal:** Allow `tools/madden_pilot` to drive Madden 27 (navigation, tuning, sim, capture) without stealing JR's keyboard/mouse on the main PC.

---

## Phase 1: Quick Spike — `ViGEmBus` Unfocused XInput (~15 min, zero infra)
Madden 27 runs modded (anti-cheat disabled) in Borderless Windowed mode. Unlike keyboard `SendInput`, XInput (`ViGEmBus`) is not tied to Win32 keyboard focus.

1. **Test unfocused XInput:**
   - Launch Madden 27 in Borderless Windowed mode on a menu screen.
   - Focus another window (e.g., terminal/browser) on the main desktop.
   - Send a single `ViGEmBus` D-pad press (e.g., `Down` or `RB`) via `tools/madden_pilot`.
   - **Pass:** Madden's menu cursor moves while the other window keeps focus.
   - **Fail:** Frostbite ignores XInput on `WM_ACTIVATEAPP(FALSE)` / focus loss.
2. **If Phase 1 Passes:**
   - Pair with a transparent/click-through or off-screen/second-monitor Borderless Window (`WS_EX_LAYERED` + `WS_EX_TRANSPARENT`, alpha >= 1 so DWM still composites for WGC/DXGI capture).
   - Add a `--background` / `--vigem-only` mode to `tools/madden_pilot` so it never calls `SetForegroundWindow` or `SendInput`.
   - Done — no VM needed.

---

## Phase 2: Fallback (if Frostbite mutes unfocused XInput) — Hyper-V GPU-P VM
Because anti-cheat is disabled for modded runs, a **Hyper-V Windows 11 VM with GPU Partitioning (GPU-P)** can run Madden 27 with full DX12 acceleration and completely isolated keyboard, mouse, and foreground focus.

1. **Provision Hyper-V GPU-P:**
   - Enable Hyper-V on Windows 11 Pro.
   - Create a lightweight Windows 11 VM and attach a GPU-P partition (`Add-VMGpuPartitionAdapter` + host driver copy).
   - Verify Madden 27 (modded) launches and renders in Borderless Windowed inside the VM.
2. **Wire `madden_pilot` to the VM:**
   - Run `madden_pilot`'s Windows-side driver/capture inside the VM (reachable over local Hyper-V vSwitch / SSH / vsock).
   - Host PC keyboard, mouse, and focus remain 100% free at all times.

---

## Priority & Next Step
- **Queue position:** Phase 3 (ASTER Multiseat) implemented on 2026-11-14 (`aster-multiseat`); Phase 1 (`ViGEmBus` unfocused XInput) failed/superseded, Phase 2 (Hyper-V GPU-P) superseded by ASTER Multiseat.

---

## Phase 3: Implemented — ASTER Multiseat (`MuAgent` Seat 2)
ASTER v2.70.6.1 isolates **Workplace 2 (`MuAgent`)** on its own Windows session with a dedicated virtual display (`VDD by MTT` v25.7.23, `C:\VirtualDisplayDriver\`, `<count>1</count>`), while Seat 1 (`jrere`, `SessionId 1`) keeps the physical `DELL P2723DE` monitor and physical keyboard/mouse.

### Verified Setup & Evidence (`data/aster_multiseat/`)
1. **Seat 2 Session & Display:**
   - `MuAgent` signs into Workplace 2 (`HKLM\SOFTWARE\IBIK\ASTER\01` `DefaultUserName=MuAgent`), running its own `explorer.exe` and `dwm.exe` in a separate session (`SessionId 4` in the 2026-11-14 verification).
   - `Madden27.exe` renders on `MONITOR 1 - VDD BY MTT` (`2558x1409` windowed) via `NVIDIA GeForce RTX 5070 Ti` (`data/aster_multiseat/seat2_look1.png`).
2. **Focus & Input Isolation:**
   - Sending `key --name right` to `Madden NFL 27` inside Seat 2 moved Madden's `WINDOW MODE` from `WINDOW` to `FULLSCREEN` (`data/aster_multiseat/seat2_look2.png`), while Seat 1's foreground window (`['Ubuntu']`) remained unchanged before and after.
3. **Live Audit Viewing (TightVNC Loopback):**
   - TightVNC 2.8.89 (`tvnserver.exe -run` via `C:\Madden27Modding\MuPilot\seat2_vnc.ps1`, default `tvnserver` service stopped/Manual) binds to `127.0.0.1:5902` inside Seat 2's session so JR can inspect Seat 2 live from Seat 1 (`tvnviewer.exe` → `127.0.0.1:5902`).
4. **Pilot Wiring (`MU_PILOT_SEAT_URL=http://127.0.0.1:17420`):**
   - `tools/madden_pilot/seat2_bridge.py` runs inside Seat 2 (`MuPilotSeat2Bridge` scheduled task `AtLogOn` for `MuAgent` via `C:\Madden27Modding\MuPilot\start_seat2_bridge.ps1`) and executes `win_agent.py` commands inside Seat 2's session.
   - `tools/madden_pilot/win.py` routes `win.call(...)` to `MU_PILOT_SEAT_URL` when set (with `refuse_under_test` still enforced first), and `tools/madden_pilot/jobs.py` (`_default_launch_runner`) launches `MMCModManager.exe -launch <pack>` via `win.call(["run", ...])` inside Seat 2 instead of spawning in Session 1.

5. **Modded Launch (`MMCModManager.exe -launch "Mu Tune"`):**
   - Copied `C:\Users\jrere\AppData\Local\MMC\manager_config.json` to `C:\Users\MuAgent\AppData\Local\MMC\manager_config.json` and granted `MuAgent` Modify (`M`) permissions on `C:\Program Files\EA Games\Madden NFL 27` and `ModData` via `icacls` (so `MMCModManager.exe` and `Madden27.exe` run non-elevated inside Seat 2).
   - Verified `MMCModManager.exe -launch "Mu Tune"` via `MU_PILOT_SEAT_URL=http://127.0.0.1:17420` launched `Madden27.exe` (PID `42148`, `SessionId 4`, `elevated: False`) and captured a full `2560x1440` `PRESS ANY BUTTON` frame (`data/aster_multiseat/seat2_modded_look.png`), then closed cleanly via `win.call(["kill", "--name", "Madden27.exe"])`.
