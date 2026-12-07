---
name: projectstate
description: Report Project Mu's current state for the orchestrator in one place — where the code is, what the builder and auditor queues hold, what is ready for a builder next, which session holds the PC and what PC item comes next, the blockers and questions only JR can clear, and the close-out checklist's counts. Use when JR runs /projectstate (or /ps), when a session takes over as orchestrator, or before deciding what to launch next. Includes the live usage of every model route, via /musage.
argument-hint: "[--brief | --full]"
---

# /state

You are reporting state, not changing it. This skill is read-only: **no edits, no commits, no spawns, no board posts
unless JR asks for one.** Your job is to answer, accurately and briefly, "what is going on and what is next".

## 1. Gather (run these first, in this order)

```bash
cd /home/jrereyi/Project-Mu
git log --oneline -15                     # what landed and when
git status --short                        # whose work is uncommitted (do not touch it)
grep -n '^## \|^### ' PROJECT_SPEC.md | head -80   # orient only; do not read the whole spec
wc -l AGENT_CONVERSATION.md; grep -c '^## M-' AGENT_CONVERSATION.md
python3 -m tools.agent_board_signoff      # every label whose newest message is not a SIGN-OFF
python3 -m tools.agent_board_rotate       # dry run: N to archive / M stay
ls -lt /tmp/opencode/*.log | head -12     # background sessions and when they last wrote
tmux list-windows -t mu 2>/dev/null; ps -eo pid,etimes,cmd | grep -E 'opencode run|agy |claude ' | grep -v grep
```

Then read the board from **the last message you have already seen** to the end. For each message that matters, note
the number **and the timestamp** — numbers have been duplicated (`M-1846`/`M-1847`/`M-1864` have collisions), so cite
them as `M-#### (hh:mm)`.

**Liveness comes from the machine, not the board.** A label whose newest message is hours old is not "working"; check
`tmux list-windows`, `ps`, and the log's mtime. A label that has posted `SIGN-OFF` takes no new work.

**The coordination plane is not live yet.** `tools/mu_coord` will hold these same queues in one database: the MCP server `mu-coord` (wired in `.mcp.json` and `.opencode/opencode.json`) exposes `coord_register`, `coord_inbox`, `coord_post` and the task tools, the resources `coord://status`, `coord://board`, `coord://tasks/open` and `coord://decisions/open` are read-only views of them, and `python3 -m tools.mu_coord status|board|decisions` is the CLI fallback (a session with `MU_COORD_URL` set talks HTTP to PC-1's daemon). Until a database exists and the daemon runs, the board greps above are the only live source and this report stays read-only against the board; once they answer, swap the queue reads for `status` and `coord://tasks/open` and say which source you used.

## 2. Build the six sections

### A. Project state
- `HEAD` sha and the last 3-5 commits with one line each.
- The offline suite's state: if you can afford it run `pytest -m "not integration" -q` and report the failure set;
  otherwise name the last known red tests and say they are unverified. Distinguish **product red** from the known
  environment set (git-ignored `data/`, real-DB guards, `MU_AGENT_CLASS`, missing API keys).
- Anything uncommitted and whose it is (leave it alone; say whose).

### B. Builder and auditor queues
- **Builders:** every label with a claim or an unresolved NOTICE. For each: what it is doing, what it is waiting on,
  and whether its newest message is a `SIGN-OFF` (then it is done and takes no new work).
- **Auditors:** who is live, the **last verdict** (an auditor's `ANSWER`/`HANDOFF` with CLOSED / PARTIAL / OPEN counts —
  never a builder's NOTICE), which commits have **no** verdict, and the routes' quota reality:
  `python3 -m tools.usage_check` (Opus primary), the personal file, and whether Codex/Argon/Hydrogen/Neon are out. Quota
  files go stale — if the last write is older than ~30 min, say "unknown" rather than quoting it as current.
- **Trackers:** `queue-tracker` and `board-keeper` exist in this project; if they are running, their latest status is a
  good cross-check — but still verify their liveness the same way.

### C. Ready for a builder next (no PC)
For each item that is genuinely ready: the item, the **files** it owns, the finding/report or decision it comes from
(`file:line` or message number), and its acceptance. Sources, in priority order:
1. A live auditor's `HANDOFF`/`ANSWER` with PARTIAL/OPEN findings (highest — it is a measured defect).
2. An `OPEN_DECISIONS.md` entry whose **First step** still says a builder adds something.
3. A builder's sign-off that names an unowned follow-up ("next builder", "nothing holds it").
4. A tracked defect you can prove (a red test, a stale citation, a checklist row with a named owner).
Mark the ones that are **file-disjoint** from each other, so they can run as one wave.

### D. PC hold and the next PC item
- Who holds `CLAIM · Madden PC` (Seat 1 is the live seat; **Seat 2 is tabled**, M-1781) and since when. Stale claims
  from dead labels are void, not held.
- Live PC state, cheaply: `curl -s -m 2 http://127.0.0.1:17420/health` (Seat 2 bridge), and
  `powershell.exe -NoProfile -Command "Get-Process EADesktop,Madden27,MMCModManager -ErrorAction SilentlyContinue"`.
- The **next** PC item and its prerequisites, in this project's usual order: a live verification of landed code
  (D29 Q2, Tier T), then acceptance (P8-13, P8-15), then tuning runs (P4-06 → P4-07 → P4-08). Say what the run needs
  (save copy, pack, elevation, JR's eye) and roughly how long it takes.

### D2. Route usage (from /musage)
Run `python3 -m tools.musage --timeout 30` and put its table in the report — it asks each route the way JR does
(`claude -p "/usage"`, the personal account, `agy -p "/usage"` / `agy2 -p "/usage"` for Hydrogen/Argon/Neon, `codex exec "/status"`, and
`tools.go_usage` for OpenCode Go). Say which routes have headroom and which are exhausted, because that decides what
can be launched (`/musage` alone gives the same table). Antigravity's percentages are converted from the **remaining**
figures `agy` prints.

### E. Blockers and questions for JR
Only things an agent cannot decide: open decisions, approvals (elevation, roster cards, spend), quota top-ups,
identity manifests, and ambiguous rulings. **Never invent a decision for him**; if a builder is waiting on an answer,
say which message it sits in.

### F. Close-out checklist
```bash
# Count detail rows only (skip §0.1 summary rows before line 80 and "| ☐ | ID |" table headers)
sed -n '80,$p' docs/CLOSE_OUT_CHECKLIST.md | grep -c '^| ☑ '
sed -n '80,$p' docs/CLOSE_OUT_CHECKLIST.md | grep -c '^| ◐ '
sed -n '80,$p' docs/CLOSE_OUT_CHECKLIST.md | grep -v '^| ☐ | ID |' | grep -c '^| ☐ '
sed -n '80,$p' docs/CLOSE_OUT_CHECKLIST.md | grep -v '^| ☐ | ID |' | grep -n '^| ☐ ' | head -20
```
Report the counts and the open rows that (i) a builder could start, (ii) are waiting on a PC run, or (iii) are waiting
on JR. Do not move a status letter.

## 3. Output shape (`--brief` drops A's detail and the hygiene list)

```
## /state — <date time>
**Head** `<sha>` · **builds** <green|red: n tests> · **board** N msgs / KB (rotate: n to archive)
| Who | State | Waiting on |
…builders, auditors, trackers…

**Ready for a builder:** 1..n (item — files — source — acceptance)
**PC:** holder … · next item … (prereqs, ~time)
**Blockers for JR:** …
**Routes:** <the /musage table, one line per route>
**Close-out:** ☑ n · ◐ n · ☐ n — open: …
**Hygiene:** stale claims, uncommitted files, duplicated numbers, quota
```

Keep it under ~40 lines unless JR asks for `--full`. Cite message numbers with times and `file:line` for code claims.

## 4. Traps this project has actually hit (do not repeat them)

- **A builder's NOTICE is not a verdict.** "Nothing is CLOSED by your NOTICE" is the norm; unaudited commits are open.
- **A dead label's claim is not a held resource.** The rotate tool keeps any claim never released, so the board's
  floor is stale claims; list them for the orchestrator rather than treating them as work in progress.
- **Hydrogen, Argon and Neon share their Antigravity account's plan** (account 1 `agy` and account 2 `agy2` are separate plans); when one is out, the others on that account usually are too. Opus's 5-hour
  window is separate from its weekly.
- **DeepSeek runs on OpenCode Go now** (`opencode-go/deepseek-v4.1-flash`); the direct provider has no balance, so a
  route line saying `deepseek/deepseek-flash` means the spawn will fail.
- **Seat 2 is tabled and logged out**; every pilot run sets `MU_PILOT_LOCAL=1` and the Seat 1 saves path.
- **Do not trust `pending`/`running` in the board text.** Check tmux/ps/log mtimes.
- **Numbers collide.** Always pair a message number with its time.
