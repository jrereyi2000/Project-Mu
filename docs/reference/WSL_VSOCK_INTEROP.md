# WSL interop failure `UtilAcceptVsock:281: accept4 failed 110`

**Investigation by `debug-vsock-personal` (claude-opus-5-5), 2026-11-13 21:40–22:10 EST. Report-only: no product code changed, Madden not launched.**
Brief: board M-1440 (orchestrator-3, 21:42) item 2. The failure being diagnosed is in M-1508: P4-06's iteration 3 was stopped twice.

## 1. Diagnosis in one paragraph

This is **not** relay exhaustion, mirrored networking or a stale relay process. Each WSL→Windows interop call (`python.exe win_agent.py …`) opens **four new hvsocket VMBus channels**. For each one, the guest kernel's `hv_sock` driver must allocate a **physically contiguous 512 KiB ring buffer (an order-7 page block)** at the moment Windows offers the channel. When guest memory is **fragmented**, that allocation fails: plenty of RAM is free or reclaimable, but no free 512 KiB runs. Fragmentation comes from about 6 GB of page cache and anonymous memory from the parallel experiment jobs and test suites, with compaction switched off. The channel is never created, Windows' connect-back never arrives, and about 10 s later WSL's interop relay (`/init`) gives up with `accept4` → `ETIMEDOUT` (110). `win.py` sees no JSON and raises, and the pilot hands back `kind: Driver`. The many short-lived calls multiply the exposure (4 order-7 allocations per press or look, thousands per season sim). The underlying cause is memory fragmentation, which is hypothesis (b) in a sharper form.

## 2. Evidence

### 2.1 Environment
| Item | Value |
|---|---|
| Windows | 10.0.26300.9974 |
| WSL | 3.0.5.0, kernel 6.18.58.1-microsoft-standard-WSL2, WSLg 1.0.79 |
| `.wslconfig` (mtime 2026-11-10 20:37) | `memory=12GB`, `networkingMode=mirrored`, `vmIdleTimeout=-1`, `[experimental] hostAddressLoopback=true`, `firewall=false`; **no** `autoMemoryReclaim`, no `swap` (default 3 GB) |
| VM booted | 2026-11-13 18:47:33, so dmesg covers only the failures after that |
| Guest VM sysctls | `vm.compaction_proactiveness=0`, `vm.watermark_boost_factor=0`, `vm.min_free_kbytes=45056`, `net.core.{r,w}mem_default=212992` |
| Compaction since boot | `compact_stall 28187`, `compact_fail 22241` (**79 % of direct compactions failed**), `compact_success 5946` |

### 2.2 dmesg: every failure is an order-7 ring allocation in `hvs_probe`
Since boot, the kernel logged six `page allocation failure`s, plus two more suppressed by `warn_alloc`. Five of the six have the same stack:

```
kworker/0:0: page allocation failure: order:7, mode:0xdc0(GFP_KERNEL|__GFP_ZERO)
Workqueue: hv_pri_chan vmbus_add_channel_work
  __alloc_pages_noprof → vmbus_alloc_ring → vmbus_open → hvs_probe → vmbus_probe → … → vmbus_add_channel_work
```

The sixth (18:54:15, order 4, `claude` process, `GFP_NOFS`) is the memory-exhaustion moment the board already recorded ("10/11 GB, swap nearly full at 18:56"). It is not a vsock failure.

| dmesg order-7 failure | Free in Normal zone | Free blocks ≥ 512 KiB (Normal / DMA32) | Free swap | Pilot / loop failure that followed |
|---|---|---|---|---|
| 19:01:57 | 47 MB | 2×512K,1×1M,1×2M(H) / 0 | 2.38 GB | none recorded. The caller is unknown; an `/tmp/tmp*/…190152` job-runner test burst ran at 19:01:52 |
| **19:17:28** | 43 MB | 1×2M (highatomic, reserved) / 0 | 2.49 GB | **19:17:39**: `iter_000-13/pilot_0` `key` step 89 |
| **20:47:33** | 51 MB | 1×2M (H) / 0 | 2.39 GB | **20:47:43**: `iter_003/pilot_1` `look` step 117 |
| 20:54:05 | 49 MB | 1×2M (H) / 0 | 2.29 GB | none recorded (the loop was already stopped) |
| **21:08:11** | 66 MB | 1×512K,1×1M / 0 | 2.28 GB | **21:08:22**: `iter_003-2/pilot_1` `look` step 42 |

**Every pilot failure after boot sits 10–11 s after a dmesg order-7 `hvs_probe` failure.** That gap is the relay's accept timeout. **Swap was never full** at those moments (2.3–2.5 GB of 3 GB free) and the page cache held 6–8 GB. Memory was available but **fragmented**, with the Normal zone hovering just above its `min`/`low` watermarks (30/38 MB). This also explains why the failure is intermittent and comes in clusters.

### 2.3 Occurrence history
- `/tmp/opencode/p4-06-watch-3.log`: 19 matching lines; `/tmp/opencode/p4tune_loop.log`: 6. Both count the same three loop stops (19:17, 20:47, 21:08), each repeated in the JSON, the handback line and the session prose. Other `/tmp/opencode/*.log` hits are board quotes only.
- `data/pilot_runs` + `data/tuning/runs`: **37 result/handback/stop files** carry the error. 2 are on 11-10, 14 on 11-12 (20:10–21:20, eight clusters) and 21 on 11-13 (04:10, 07:10, 07:24, 10:58, 14:33, 14:36, 16:10, 17:15, 19:17, 20:47, 21:08). Earlier docs record the same pattern under load: `P4_01_SUPERSIM_BASELINE.md` ("machine load ~17 on 16 cores"), `P8_12_BOOT_GAME_LIVE_ACCEPTANCE.md`, `NEWSROOM_PARALLEL_WEEK4_TIMING.md` §7, and the 17:15 failure ("~100 MB free at the worst point", `exp-portrait-aging` + `exp-article-art-2` running). The pre-18:47 dmesg is gone with the VM restart, so those can't be matched to stacks. Their load notes fit the same mechanism.

### 2.4 How the pilot calls Windows
`tools/madden_pilot/win.py:181` `call()` runs **one `subprocess.run([python.exe, win_agent.py, cmd…])` per command**: every `windows`, `focus`, `look`, `key`, `record`, `run` and `kill`. `win_agent.py` is a one-shot argparse script that prints one JSON line and exits. A season sim makes thousands of these calls. Each call:
- costs ~1.1 s just to start the Windows Python (`python.exe -c pass` measured 1.10 s; `cmd.exe /c exit` 0.04 s);
- **opens 4 hvsocket VMBus channels** for the relay's control and stdio sockets. Measured by polling `/sys/bus/vmbus/devices` at 20 ms during one `python.exe` call and one `cmd.exe` call: 8 new devices, peak 88 → 92, all gone afterwards;
- each channel's ring is 208,896 B per direction (`out_/in_{read,write}_bytes_avail` on a live hv_sock device) = `wmem_default` 212,992 − one header page, so send+receive ≈ 416 KiB → `get_order` = **7 (512 KiB contiguous)**.

### 2.5 The other symptoms in the brief
- **"no window matches '^Madden NFL 27$'"** (16 run files, the latest 15:39:47, 16:01:42, 16:04:56): these are **not** vsock failures. That message is JSON returned by a `win_agent` process that started and ran, so the relay worked. The times match the Madden deaths audit-11 traced to test suites killing the game (M-1440 16:02) and the window re-creation `wait_for_window` now absorbs (`win_agent.py` docstring). The vsock fix will not change these.
- **`exit -15` launches**: I found no such record in the logs or run files I searched, so I can't attribute them. A `-15` is SIGTERM to the child, which matches a caller's kill or timeout (for example the duplicate `supersim_loop` another session stopped by signal earlier on 11-13), not an interop timeout, which shows up as `exit 1` with the `<3>WSL … UtilAcceptVsock` text.

## 3. Hypotheses tested

| | Hypothesis | Verdict | Why |
|---|---|---|---|
| (a) | Relay exhaustion from many short-lived calls | **Contributing, not the cause** | Channels are torn down after each call (88 → 92 → 88); nothing leaks. 24 concurrent calls (96 rings) all succeeded on a healthy heap (§4). The call count matters only because each call needs 4 order-7 allocations, so a pilot run is the biggest consumer of them on the box. |
| (b) | Memory pressure evicting the relay | **Yes, as fragmentation, not eviction** | dmesg shows the kernel failing to allocate the ring, with GB of swap and page cache available. The relay process is never killed (there was no OOM kill after boot). |
| (c) | Mirrored networking + vsock | **No** | Interop runs over hvsocket, which doesn't depend on the networking mode. The failing stack has no networking code. The error dates from 11-10, before and after the `.wslconfig` edit (20:37 that day). |
| (d) | Known WSL bug fixed in a newer build | **Not found** | WSL 3.0.5.0 / kernel 6.18.58 is current. Public reports of the same error have different triggers: a Hyper-V VM starting alongside WSL (claudeissues #53250 → microsoft/WSL #13864), and leaked relay sockets from Cursor dev containers. The ring is allocated with a plain `GFP_KERNEL` contiguous allocation and no vmalloc fallback, which is upstream design, not a regression. |

## 4. The experiment that proves it

**Already run (2026-11-13 21:45–21:47, Madden closed, PC free):**
1. *Channel count per call*: polled `/sys/bus/vmbus/devices` during single calls. **4 hvsocket channels per call**, each with a 2 × 208,896 B ring (order 7).
2. *Negative control on a healthy heap*: with 40–75 free order-7+ blocks (`/proc/buddyinfo`), 8 and then 24 concurrent `python.exe -c "time.sleep(4)"` calls, holding 32 and then 96 rings at once. **All rc 0, no new `page allocation failure`**, and 6 new compaction stalls, all successful. The relay is not exhausted by volume on its own.
3. *TCP loopback cost*: 50 fresh TCP connections from WSL to Windows' Ollama on `127.0.0.1:11434` (mirrored mode): **0 new VMBus devices**, 0.28 s total (5.6 ms each).
4. *Positive correlation*: §2.2. All 3 post-boot pilot failures follow an order-7 `hvs_probe` failure by 10–11 s, and every order-7 failure has that stack.

**The reproduction to run if JR wants it caused on demand** (needs the PC free, no Madden, and a few minutes of a slow box. It is deliberately disruptive, so it is not run here):
```bash
cat /proc/buddyinfo                                  # note the order-7+ counts (columns 8+)
# Fragment the heap: fill page cache with a big read, then hold ~9 GB of anon memory in 4 KiB pages
cat /mnt/c/Madden27Modding/**/*.cas > /dev/null      # or any multi-GB file set
stress-ng --vm 4 --vm-bytes 9G --vm-keep --timeout 120s &
sleep 30; cat /proc/buddyinfo                        # order-7+ columns at/near 0 in Normal
for i in $(seq 1 24); do /mnt/c/Madden27Modding/MuPilot/venv/Scripts/python.exe -c "print('ok')" & done; wait
dmesg -T | grep -A3 "page allocation failure: order:7"   # expect vmbus_alloc_ring/hvs_probe
# expected: some calls print '<3>WSL (…) ERROR: UtilAcceptVsock:281: accept4 failed 110' ~10 s after the dmesg line
echo 1 | sudo tee /proc/sys/vm/compact_memory; cat /proc/buddyinfo   # order-7 blocks come back, calls succeed
```
If the burst fails only when the order-7 columns are near zero, and succeeds again after `compact_memory`, the cause is proven.

## 5. Recommended fix

In order of cost. Steps 1–2 are configuration (JR, needs `sudo`/Windows). Steps 3–4 are product changes for a builder.

### 5.1 Config, now: keep order-7 blocks available (low risk)
`/etc/sysctl.d/90-mu-hvsock.conf` (systemd is running in this distro):
```
vm.compaction_proactiveness = 20     # kernel default; WSL ships 0 — background compaction keeps high-order blocks free
vm.watermark_boost_factor = 15000    # kernel default; WSL ships 0 — reclaim harder after fragmentation events
vm.min_free_kbytes = 262144          # 256 MB headroom on a 12 GB VM (was 44 MB) — the Normal zone sat at ~45 MB at every failure
```
And in `.wslconfig` `[experimental]`: `autoMemoryReclaim=dropCache`. The 6–8 GB of page cache is the main thing fragmenting the heap. It takes effect after `wsl --shutdown`.
*Risk:* 256 MB less usable RAM in the VM, and some background compaction CPU. Both are negligible next to the 12 GB VM. None of this touches Windows, Madden or product code. *Verify:* `compact_fail/compact_stall` should fall, and order-7 failures should disappear from dmesg during the next P4-06 run.

Optional, **to test before adopting**: `net.core.wmem_default = net.core.rmem_default = 65536`. That shrinks each hvsocket ring from order 7 to order 5 (128 KiB), because the ring size follows the default socket buffer (§2.4). *Risk:* it is system-wide for sockets that don't set their own buffer sizes (Unix and UDP sockets; TCP uses `tcp_wmem`/`tcp_rmem`), so it could cost throughput elsewhere. Measure before keeping it.

### 5.2 Operations: don't stack fragmenters on a pilot run
Heavy CPU/GPU experiment jobs and full test suites raised memory use and fragmentation at every cluster (17:15, 18:54–19:17). The `Madden PC` claim should also mean no `exp-*` jobs and no `pytest tests/` on the box. Pilot runs already ask this; they should treat it as a rule. *Risk:* none, apart from scheduling.

### 5.3 Product, small: retry the interop signature in `win.call` (builder)
When `proc.stdout` has no JSON and the stderr/stdout contains `UtilAcceptVsock` / `accept4 failed 110`, retry up to 3 times with a 3–5 s backoff, which gives compaction time to work. Retry only **idempotent** commands (`windows`, `focus`, `look`, `kill` by name). **Do not auto-retry `key`, `run` or `record`.** It is not known whether the Windows process ran when the relay timed out, so a retry could double-press or double-launch. For those, hand back as today. *Risk:* low. It masks the symptom without removing it, and the retry has to stay inside the step's own deadline.

**Implemented 2026-11-17 (`builder-34`, board M-1841/M-1838).** `tools/madden_pilot/win.py` now retries exactly that class: no JSON **and** one of the markers `UtilAcceptVsock` / `accept4 failed 110` (a bare no-JSON failure is not retried — a broken agent is not the relay), up to `RETRY_ATTEMPTS` = 3 tries with a `RETRY_BACKOFF_S` = 4 s pause, and every attempt and pause stays inside the call's own `timeout` deadline (`RETRY_MIN_ATTEMPT_S` = 1 s of budget left, else the last error goes back). Which verbs: `win.RETRYABLE_VERBS` is `windows`, `focus`, `look` and `kill` by name — `kill` of a name with no process is a no-op, so a repeat is harmless. `key` is **never** retried (the press may already have happened, so a second one double-presses), and neither are `run` (a second process), `record` (it would overwrite the frames it already wrote) or any verb not listed: a new command opts in deliberately. The Seat 2 HTTP bridge path is not retried — that is HTTP, not a per-call hvsocket relay. Log line per retry: `[pilot] win_agent <verb>: WSL interop relay failed (…); retrying (n/2)`.

What it does **not** cover: it cannot make a `key` that died in the relay safe (that still hands back), it does not shrink the 4 order-7 rings per call, and it does not touch the cause. **The next step, only if this is not enough, is §5.4(A)'s persistent stdio `win_agent`** (4 rings once per session instead of per command, plus ~1.1 s off every press). Applied: nothing on the machine — §6 is JR's.

### 5.4 Architectural: one long-lived win_agent (removes the whole class)
Start the Windows Python **once** per pilot session and send it commands, instead of one interop process per command. That means 4 hvsocket rings allocated once instead of four per call, and it also saves ~1.1 s of `python.exe` start-up on every press and look (a large share of a season's driver time). There are two ways to build it:

- **(A) Persistent stdio agent (recommended first):** `win.py` starts `python.exe win_agent.py serve` once with `subprocess.Popen` and exchanges one JSON line per command over its stdin/stdout. It adds no network surface and no auth problem, it is the same transport as today, and if the process dies the client restarts it on the next call. *Risk:* one long-lived channel set (if it is severed, every in-flight command fails until the restart), a `record` burst blocking the pipe for its length (give `record` its own one-shot call, or a second agent), and test isolation (`refuse_under_test` must guard the spawn as well as each command).
- **(B) TCP loopback server (the brief's option):** a Windows `win_agent serve --port N`, bound to `127.0.0.1` only, which WSL reaches through mirrored networking. Measured cost: **0 VMBus channels per connection and 5.6 ms per connect**. *Risks:* (1) **security**. Any local process on either side could then send keys to, or kill, Madden: `firewall=false` is set, so bind only to loopback and require a token read from a file both sides own. (2) **Lifecycle**: something has to start it non-elevated (a one-shot interop call, or a logon task), restart it, and stop it. (3) **Dependence on mirrored mode**: NAT mode does not reach Windows' `127.0.0.1` from WSL. (4) The same test-isolation guard as (A).

**Recommendation:** apply 5.1 + 5.2 now. They are config and policy only, and they address the actual cause. Have a builder land 5.3 (small and safe) and then 5.4(A), which removes the per-command exposure and speeds up the driver. Keep 5.4(B) for when something other than `win.py` (for example a second tool) needs the agent. Until 5.1 is applied, the error should be expected whenever the box runs heavy jobs during a pilot run.

**Status (built 2026-11-21, `PILOT_SPEED_AND_UNKNOWNS_PLAN` U2): it is option (B), a loopback daemon, and it is on by default.** `win_agent.py serve` binds `127.0.0.1:17421` (Seat 2's bridge keeps 17420) and `win.call` uses it, so a pilot run no longer allocates four hvsocket rings per press or look. It is (B) rather than (A)'s stdio child because the plan's D1 chose a daemon every call, job and spike shares: one warm agent per seat, not one per process. (B)'s two risks are answered in the code, not left to an operator: the server binds loopback only, and every `/call` and `/shutdown` requires `X-Mu-Token`, a 32-hex secret read from the agent's state file (`%LOCALAPPDATA%\MuPilot\agent-<session>.json` for Seat 1, read from WSL as `/mnt/c/Users/<user>/AppData/Local/MuPilot/agent-1.json`; `C:\Madden27Modding\MuPilot\state\` for Seat 2 — the WSL user cannot read `MuAgent`'s `%LOCALAPPDATA%`, measured by spike S-B). Lifecycle:

- `win.call` sends a command to the Seat 2 bridge when `seat_url()` names one, else to the Seat 1 daemon, else to one process per command. It reads the state file for port and token, probes `/health` in 0.5 s, and compares the daemon's `agent_sha256` with the local `win_agent.py`: a difference shuts the stale agent down and starts a fresh one. Nothing answering starts `pythonw.exe win_agent.py serve` (detached, output dropped) and polls `/health` for up to `DAEMON_START_S` (8 s). The spawn is guarded by `refuse_under_test(["serve"])`, so a test never starts one unless it drives a fake interpreter and opts in.
- `run` and `record` answer `409 one_shot` from the daemon and run in their own process, so a launched Madden is not the agent's child and a 600 s `record` does not hold the agent's lock.
- After a daemon **connection** failure a read (`windows`, `focus`, `look`, `kill`, `wait_change`) goes once to the one-shot path; a `key` is never re-sent, because the press may already have happened. Each start or fallback prints one `[pilot] daemon: …` line, and `win.transport_info()` reports the transport used.

**How to turn it off.** Set `MU_PILOT_DAEMON=0` in the shell (or in the run's environment): `win.call` then takes the old one-process-per-command path exactly as §5.3 left it, and the daemon is neither probed nor started. This is the manual escape for a stale agent (R5) and the comparison run for the speed acceptance check. `MU_PILOT_DAEMON_STATE` points the client at a different state file (a second box, PC2), and `MU_SEAT2_STATE` at Seat 2's file when it is not the newest `agent-*.json` in `C:\Madden27Modding\MuPilot\state\`. Killing the daemon is harmless: the next call starts a new one, and a daemon on old code is replaced automatically by the sha check. Spike S-B measured that a `pythonw.exe` started this way outlives the short-lived WSL shell that started it, so no logon Scheduled Task is needed.

## 6. JR's steps on the machine (not applied by the builder)

These are the machine-level half of the fix, and they need `sudo` and a WSL restart, so a builder
does not apply them (`builder-34`, 2026-11-17: code only, `.wslconfig` untouched). The order is the
order of §5.1.

1. **Guest sysctls — keep order-7 blocks available.** Create `/etc/sysctl.d/90-mu-hvsock.conf`:
   ```
   vm.compaction_proactiveness = 20     # kernel default; WSL ships 0 — background compaction keeps high-order blocks free
   vm.watermark_boost_factor = 15000    # kernel default; WSL ships 0 — reclaim harder after fragmentation events
   vm.min_free_kbytes = 262144          # 256 MB headroom on a 12 GB VM (was 44 MB) — the Normal zone sat at ~45 MB at every failure
   ```
   Apply without a reboot: `sudo sysctl --system`, then check `cat /proc/sys/vm/compaction_proactiveness`
   (20), `…/min_free_kbytes` (262144) and `head -3 /proc/buddyinfo` (the order-7+ columns should
   stay populated). *Cost:* 256 MB less usable RAM and some background compaction CPU.

2. **`.wslconfig` — reclaim the page cache that fragments the heap.** In `C:\Users\<you>\.wslconfig`,
   under the existing `[experimental]` section (which already holds `hostAddressLoopback=true`):
   ```
   [experimental]
   autoMemoryReclaim=dropCache
   swap=8GB
   ```
   `autoMemoryReclaim=dropCache` is the one that matters: the 6–8 GB of page cache was the main
   fragmenter. The current file has no `swap` line, so WSL's default 3 GB applies — swap was never
   full at a failure (2.3–2.5 GB of 3 GB free), so a larger swap is optional headroom, not the fix.
   **It takes effect only after `wsl --shutdown`** from Windows, which stops every running WSL
   session (including agent sessions): do it when the box is quiet.

3. **Verify after the next P4-06 run.** `grep -c 'page allocation failure: order:7' <dmesg since boot>`
   should be 0 during the run, `compact_fail`/`compact_stall` in `/proc/vmstat` should fall, and no
   result file should carry `accept4 failed 110`. If a failure still appears, the code-side retry in
   §5.3 has already absorbed the read-side ones; a `key` that dies there still hands back, and the
   next step is §5.4(A)'s persistent agent, not another machine setting.

4. **Operations rule (§5.2), unchanged.** The `Madden PC` claim should also mean no `exp-*` jobs and
   no `pytest tests/` on the box during a pilot run: those are what fragmented the heap at every
   cluster.

## 7. Sources
- Measurements: this session (dmesg, `/proc/buddyinfo`, `/proc/vmstat`, `/sys/bus/vmbus/devices`, timing runs), 2026-11-13.
- Same error, different trigger: <https://claudeissues.com/issue/53250-claude-desktop-cowork-vm-startup-permanently-breaks-wsl2-interop-vsock-accept4-f>, <https://forum.cursor.com/t/cursor-dev-containers-leak-wsl-relay-vsock-sessions-until-wsl-connections-fail/166066>.
- hv_sock ring sizing (ARM64 patch, April 2026, touching how hv_sock sizes its rings; not read in full, cited as a pointer only): <https://lore.kernel.ime.usp.br/netdev/20260428125339.13963-1-hamzamahfooz@linux.microsoft.com/>.
