# Orchestrator handoff — 2026-11-28, `orchestrator-4` (`deepseek-v4.1-flash`)

> **Moved to `docs/done/` on 2026-12-16 (housekeeping, `orchestrator-19`):** handoff note, archived.


Written at 12:15 EST, HEAD `f0a3b41e`. This is the state a new orchestrator session needs to take over
without re-deriving it: what landed, what is running, what is blocked, and what is waiting on JR.
Read it with `PROJECT_SPEC.md`, the board header, `docs/reference/OPEN_DECISIONS.md` and
`docs/CLOSE_OUT_CHECKLIST.md` — this file does not replace any of them.

**§2 corrected by `builder-106` after `audit-c1` M-2729 (MED) and M-2740:** the harness write path for the legacy
files is a mechanism that has not been exercised (not a proven writer), and the offline vanilla triage must compare
the **header SHA1**, not the payload length.

---

## 1. What landed today (2026-11-28)

| sha | what |
|---|---|
| `f0a3b41e` | **`FranchiseMod2.2` payload inventory** — `docs/reference/FRANCHISE_MOD_2_2_INVENTORY.md`, `tools/franchise_mod_inventory.py`, its tests, and scope corrections in `FRANCHISE_REPACK_SPIKE.md` / `MOD_REVERSE_ENGINEERING.md` / `MOD_BUILDING.md` ("264 offensive" was wrong: 156 offensive + 108 defensive). 100/100 mod tests. |
| `831028b1` | **D47** — league runs stay paused until the franchise mod is ported **completely**. |
| `e91c73dd` | Coordination plane N1–N5 (`/mcp` isolation, token scrub, test override, reserved labels, plan reconciliation). |
| `17d352fa` | Tier T face-capture runbook in `docs/MOD_INSTALL.md` (expected 11/12 — see §3, it is **wrong about which cohort to score**). |
| `78b45942` | **The supersim repack we own**: `franchise_supersim_b3487916`, 157 touched EBX, 2,184 ops, 82,025 B, applied in `Mu Bench` with read-back. |
| `25680346`, `d8235de1`, `67e15756` | `Mu Faces` pack record, what the v1 face build carried, the v2 rebuild. |
| `c5dbe24c` | Coordination go-live fixes (H1, M2, W3, L2, L3). |

---

## 2. The franchise port (this is the gate for every league run)

**D47 (JR, 2026-11-28): no P5 shadow season, no `/tune supersim`, no scored season until the port is complete.**
The box is deliberately free for other work; do not resume a league run opportunistically.

**What the release actually contains** (`f0a3b41e`, `FRANCHISE_MOD_2_2_INVENTORY.md`): 442 resource records over
403 data entries from `FranchiseMod2.2.fbmod` (8,446,667 B, build **3487906**).

| kind | records | distinct | logical B (summed over records) | stored B | ported? |
|---|---|---|---|---|---|
| EBX (`supersim_*`) | 159 | 159 | 130,324 | 55,256 | **157 ported** (`78b45942`); 2 are zero-diff vs vanilla |
| Legacy XML (playbooks) | 264 | 229 | 144,739,082 (124,809,987 distinct) | 3,679,784 | **no** — 156 `playbook_off-*`, 108 `playbook_def-*` |
| Legacy FTC | 4 | 4 | 5,533,398 | 4,582,336 | **no** — `franchise`/`tuning`/`expression`/`league`-binary.ftc |
| Legacy Lua (AI) | 7 | 7 | 280,574 | 32,488 | **no** |
| Collectors | 3 | 3 | 14,664 | 14,856 | not copied by design (build-generated) |
| Embedded | 5 | 1 | 2,073 | 2,136 | 1 `Icon` + 4 empty `Screenshot0..3` |

**The blocker is plaintext first, and the writer is a mechanism, not yet a proof.** `import-legacy` +
`export-mod --legacy` exists and is byte-opaque, and it generates 3487916 collectors — but **the only legacy replace
ever built is one `.ast` with a `Presentation_Common` collector** (`franchise_only_b3487916`). **No XML, FTC or Lua
file, no `Gamemode_Common`/`Gameplay_Common` collector, and nothing near 145 MB logical has gone through it**
(`audit-c1` M-2729 MED / M-2740). So even with plaintext, the port's first gate is **a one-file probe per kind** — one
XML, one FTC, one Lua, applied and read back — before any bulk port is planned.

The plaintext gate remains: **438 records (403 distinct non-empty payloads) are `FMENC001`-encrypted**, so there is
**no plaintext on disk** to copy the values from: `data/p4/read22/` holds only the 190 `supersim*` EBX, no 3487906
`ModData` survives, 2.2 is refused on 3487916, `MMCEditor.exe` has no `.fbmod` reader UI (its bundled `FrostyCore.dll`
does expose `FrostyModReader`/`FrostyModCryptor`/`LoadMod`, ruled out by the no-third-party-decryption boundary, not
absent), `MmcHarness.cs` forbids the `FrostyMod*` classes, and `SabosFranchiseModPatch.exe`'s zip-entry date
(`2026-10-31`; PE timestamp `2026-03-24`) is weak evidence that it predates 2.2, not proof.

**Routes to plaintext — JR's decision, do not pick one unilaterally:**
1. **Applied capture on a compatible build.** Needs a 3487906 install, which does not exist. **One cheap measurement
   first:** does MMC decrypt a payload *before* it refuses on a build mismatch? If it does, the decrypted files can be
   captured without ever launching the game. That single question decides whether this route is open.
2. **Mu-authored values on vanilla playbooks.** The vanilla assets are readable from `madden27_assets.sqlite`, so we
   could author our own changes — but that is *our* mod with *our* intent, not a port of Sabos'. A legitimate answer to
   "what do we want in-game", not to D47.
3. **`SabosFranchiseModPatch.exe`** — already declined (predates 2.2).
4. **Ask the author** for a plaintext export or for a build compiled for 3487916. Author-side dependencies are already
   tracked (Sabos build for 3487916, Jumbotron fix, updated `M27_Unlocked`).

**A cheap triage nobody has run yet, worth doing before route 1 or 2 — compare the HEADER SHA1, not the length.**
A matching `logical_size` is weak evidence: playbook and Lua edits can keep their length (`audit-c1` M-2740). The
`.fbmod` header carries a per-resource **SHA1**, and every legacy path exists in `madden27_assets.sqlite`, so a
**header-SHA1 match with vanilla** is a strong signal a file is unchanged and can be dropped from the port's scope
the way the 2 zero-diff EBX were (it is what showed `defense_timeout.lua`/`libfile_common.lua` equal Gameplay 1.2.1).
A length match alone cannot be dropped. 144 MB of playbooks may still collapse to a handful of genuinely changed
files, which would change the size of decision 1 or 2 substantially. Offline, read-only, no box.

---

## 3. Tier T — the in-game number exists, and it is not admissible yet

**Good news:** the pack proof holds. The applied tree `/mnt/c/Program Files/EA Games/Madden NFL 27/ModData/Mu Faces/Data/mods.json`
was written 10:46 and names **`Mu_Buf12v2_b3487916`** (plus `Mu_FranchiseOnly_b3487916`, inherited from `Mu Base` — expected,
not a bug). The v2 build paints **each player's own head assets**
(`content/characters/player/players/<x>/<name>_<id>_*_playerhead_brt`), so it targets the right asset class.

**Bad news:** the 11:35–11:56 run (`data/pilot_runs/2026-11-28_113532_capture_buf12/`) captured 9/12 and `qa.csv`
(today 12:03) scored 6 of them at **cosine 0.026–0.105, every one FAILED against the 0.32 floor** — against a Blender
mean of **0.3198**. Three are owed: Latu (`not_on_roster`), Doman and Durant (`crop_refused`: "APPEARANCE → HEAD frame,
but no lit head").

**That run cannot be used as the in-game number, for two independent reasons:**
1. **It predates the F2 fix.** Nothing proved the `PLAYER_CARD` showed the target, and a visual check of the captures
   confirms the concern: Joe Andreessen's in-game head is a dark-skinned man with an afro, which is not his target. At
   least one capture is of the **wrong man**.
2. **The heads show no resemblance to their targets at all** — which has two possible causes, and only a post-fix run
   separates them: (a) wrong player captured, or (b) the paint is not reaching the 3D head in game. Do **not** report
   this as "the −11.4% conversion was wrong"; the measurement itself is invalid. Also remember a texture paint cannot
   change hair or head shape, so expectations should be about features, not the whole head.

**Correct scoring recipe** (`audit-c1` M-2712 **F3**; the runbook's `MOD_INSTALL.md:241` is wrong):
`check --cohort data/facescan/cohorts/buf_12_v2/buf_12_v2.json --manifest data/facescan/cohorts/buf_12_v2/manifest_r2.json`,
captures into `buf_12_v2/in_game`, Blender column from `render_scores_r2.json` (mean **0.3198**, 10/12 rank-1, 6/12 at
or over 0.32). The **driver is git-ignored**: record its **sha256** in the result NOTICE so the number is traceable.

**Findings still owed from M-2712 (F4–F8, none fixed yet):** F4 `tools/facescan_build.py:805,844` `.resolve()` mangles a
Windows `--mod` path; F5 `MOD_INSTALL.md:217` reports 6/12 without D101's "relative A/B, not a Tier T pass rate" caveat;
F6 the BUFV1 hash `00979be7…` is an unlabelled MD5; F7 the score files record no embedder, target set or commit; F8 the
r2 bases reuse the pre-`9890cf87` match. F1 (skip a non-roster player instead of carding and leaving), F2 (prove the card
by surname **and** highlighted row) and F3 are with `builder-h3`.

---

## 4. Coordination plane — code PASS, deployment is JR's

`audit-c1` M-2711: **N1–N5 CLOSED, code PASS for go-live**, together with `c5dbe24c`. `.env` is `0600` (done).
Nothing is running: no `coord_daemon`, no `MU_COORD_URL`, no database. **Go-live is JR's call** and needs
`coord_daemon.sh` + `python3 -m tools.mu_coord migrate_board --db`, then **R1**: a Tailscale `17430` reachability spike
from PC-2 (a PC-2 session can run it on JR's word). Until cutover, `AGENT_CONVERSATION.md` remains the board.

---

## 5. Sessions at the time of writing (12:15)

| label | model | doing | box |
|---|---|---|---|
| `builder-h3` | Hydrogen | capture driver F1/F2, then the clean 12/12 run and the v2-cohort score | **wants it** |
| `audit-h2` | Hydrogen | new: recheck `78b45942` then `3adef299` | no |
| `audit-c1` | Opus 5.5 | recheck `f0a3b41e` (claimed M-2722); already delivered the PARTIAL on builder-105's docs (M-2712) | no |
| `facescan-ingame-capture` | DeepSeek | told to stand down and **RELEASE**; has not yet | holds it |
| `builder-h2` | Hydrogen | signed off after `f0a3b41e` (inventory only, 9 min) | released |
| `audit-h` | Hydrogen | **stale**: idle process, last message M-2663 (2026-11-25); superseded by `audit-h2` | — |

`Madden27` was still running at 12:03 from the capture session's last launch. **The first job is to get it closed and
released** (gracefully, D2) so `builder-h3` can claim. Nobody launches into someone else's claim.

---

## 6. Ordered next steps

1. **Box handover** — `facescan-ingame-capture` posts RELEASE; `builder-h3` claims `Madden PC-1`.
2. **`builder-h3`** — fix F1/F2, clone a `CAREER-TUNE-*` save, launch `Mu Faces` through JR's task, **verify the applied
   tree names `Mu_Buf12v2_b3487916`**, run **12/12**, score against the **v2** cohort, report per player
   in-game / Blender / delta, driver sha256, and answer the one question that decides Tier T: **is the paint reaching
   the 3D head at all?** (a single before/after pair on one player answers it — pack on vs the same player with faces
   off, if a second launch is affordable).
3. **`audit-h2`** — `78b45942` (values read from the **applied pack**, not `ebx-dump`; scope must say "supersim half")
   and `3adef299` (F1–F4 one line each; no test may write into `data/`).
4. **`audit-c1`** — `f0a3b41e`.
5. **New builder** (F4–F8 + the doc fix): `MOD_INSTALL.md:241` → the v2 cohort, F5 caveat, F6 hash label, F7 score
   provenance, F4 Windows path, F8 re-run `match` after `9890cf87`. None of these needs the box.
6. **JR** — (a) the franchise plaintext route (§2), (b) coordination go-live + R1, (c) author-side asks.
7. **After the port** — the first league run is a **measurement** against the 0.210 gate, not a tuning pass: our values
   are ours now and the 0.205 reference was Sabos 2.2 on the **old** build.

---

## 7. Traps that already cost this project time

- **The box is the scarce resource, and a claim is the only lock.** Two sessions each believing they were clear, plus an
  orphaned 3.6-day MuPilot driver, produced the morning's hang. **A pilot driver that outlives its session must be
  killed, not inherited.**
- **`ebx-dump` returns vanilla.** Read applied values from the applied pack.
- **The applied directory is the only proof of what launched** — not the config, not the task, not the log.
- **A crash is noise, two in a row is a signal.** The old `b3487906` NRE at face-paint apply was never explained; if it
  recurs, stop and keep the crashlog.
- **Unknown screen → catalog gap, not a guessed key.** Recurring cost; report it as a finding.
- **Scope honesty.** `audit-h`'s F1 was a document claiming wider coverage than the build had. Every new doc about the
  port or the packs gets read for that first.
- **Shared files** (`PROJECT_SPEC.md` above all) are committed through `python3 -m tools.commit_paths`, never
  `git commit --only`.
- **Never type into another session's window.** The board is the only channel.
- **Decision numbering:** PC-1 owns D1–D99 (next free: **D48**), PC-2 owns D100–D199 (D102 is the latest).
