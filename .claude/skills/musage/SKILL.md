---
name: musage
description: Current usage of every model route — Claude (primary and personal), Gemini 4 Hydrogen/Argon/Neon through Antigravity on both accounts, Codex, and the OpenCode Go allowance — in one table. Use when JR runs /musage, or when /projectstate or a routing decision needs to know which route has headroom.
argument-hint: "[--json] [--timeout S] [--codex-timeout S] [--codex-status] [--only claude,personal,antigravity,antigravity2,codex,go]"
---

# /musage

Ask each route its own status, in parallel, and print one table. This is the same data `/projectstate` embeds.

```bash
cd /home/jrereyi/Project-Mu
python3 -m tools.musage --timeout 30          # add --json for tooling; --codex-status spends codex's own turn
```

## Where each number comes from (and what it means)

| Route | How it is asked | Units |
|---|---|---|
| `claude` | `claude -p "/usage" --model claude-opus-5-5` | **used** — session (5 h) and week |
| `claude-personal` | the same with `CLAUDE_CONFIG_DIR=~/.claude-secondary` | **used**, or a **cost row** (`Estimated cost: $X`, no percentages) when that account bills per token |
| `antigravity` | `agy -p "/usage" --model gemini-4-hydrogen-high` | the CLI prints **remaining**; the tool converts to **used** (`100 - remaining`) and says so |
| `antigravity2` | `agy2 -p "/usage" --model gemini-4-hydrogen-high` (the second Antigravity account) | the row's own wording decides: a row that says **used** is as printed, one that says (or omits) remaining is converted; a model that mixes both is labelled per row. An absent `agy2` prints a stated `not installed` row and is not a failed route (exit stays 0); an absent `agy` still fails the run |
| `codex` | `codex login status` by default (instant, no model turn); `--codex-status` adds `codex exec "/status"`, a real model turn on a 60 s timeout (`--codex-timeout`) | signed-in state by default; the status turn gives no percentage, and when exhausted the retry time it printed |
| `opencode-go` | `python3 -m tools.go_usage` | **used** — 5 h, weekly, monthly allowance |

Plus the offline files the guardrails use, when a CLI cannot answer:
`python3 -m tools.usage_check` (primary), `--file data/usage/rate_limits_personal.json` (personal),
`python3 -m tools.antigravity_usage` (ledger, no plan quota), `python3 -m tools.go_usage`.

## How to read it
- **Used, not remaining** — except the Antigravity rows, which are labelled in the note column. A 100% used route is out.
- Claude's session window (5 h) and week are separate: the week can still have room while the session is spent.
- Hydrogen, Argon and Neon share the Antigravity plan; one going to 0% is the signal for all three on that account. **The second account (`agy2`) is a separate plan**: its rows are `antigravity2:` and its 0% does not mean account 1 is out, or the reverse.
- Codex reporting "limit reached; retry <time>" is the whole answer — do not wait on it.
- Codex's default row is its cheap `codex login status` ("signed in; codex reports no percentage"), because `codex exec "/status"` is a model turn (30-60 s, reads the repo); `--codex-status` asks it, and a run that still does not answer reads "no answer in Ns (the client may be starting up)" — never a bare exit code.
- A row reading "estimated cost $0.0000 · reports cost, not plan limits" is a pay-as-you-go account: there is no plan percentage to report, and the figure is the estimate that account answered with.
- `--only` runs and prints exactly the routes it names (aliases `claude-personal`, `opencode-go`, `agy` and `agy2` work; `agy2` is the `antigravity2` route); an unnamed route is absent, never an empty row, and an unknown name is refused.
- `--json` carries every row's `note`, plus `cost_usd` (or `null`) and `limited` (or `null` when codex never answered).
- OpenCode Go is the DeepSeek allowance: builders spawn on it, so a spent Go week stops the builder queue.
- The tool exits 1 if a route timed out or failed; the table still prints, with the reason in the note.

**Cost:** each run spends one status command per route (a few seconds, negligible tokens). Do not loop it; run it when
routing work, or when JR asks. It never posts to the board and never writes a file.
