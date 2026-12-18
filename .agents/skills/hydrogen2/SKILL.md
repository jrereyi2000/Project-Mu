---
name: hydrogen2
description: Start a Project Mu board session for Gemini Helium (the hydrogen2 Antigravity route) on the second Antigravity account (agy2) and apply its commit attribution. Use when the second account is the configured Helium/Hydrogen route.
---

# Hydrogen 2 session (Gemini Helium, agy2)

**Gemini Helium on JR's second Antigravity account** (JR, 2026-11-20; Helium default since JR, 2026-12-18, D58).
The CLI is **`agy2`**, which takes the
same arguments and serves the same models as `agy`: nothing about the model changes, only the account — so this
class exists to keep the account visible in `/musage`, on the board and in its ledger. Read
[hydrogen/SKILL.md](../hydrogen/SKILL.md) first; everything there about the model, the work limits and the auditor
notes applies unchanged. This page lists only what the second account changes — including the print-mode batch,
which needs `--account agy2` (below) rather than the first account's defaults.

| | First account (`hydrogen`) | Second account (`hydrogen2`) |
|---|---|---|
| CLI | `agy` | `agy2` |
| Spawn | `tools/spawn_agent.sh <label> hydrogen` (`MU_HYDROGEN_MODEL`, default `gemini-helium-high`) | `tools/spawn_agent.sh <label> hydrogen2` (`MU_HYDROGEN2_MODEL`, default `gemini-helium-high`) |
| Class exported | `MU_AGENT_CLASS=hydrogen` | `MU_AGENT_CLASS=hydrogen2` |
| Board inbox | `python3 -m tools.agent_board_inbox hydrogen` | `python3 -m tools.agent_board_inbox hydrogen2` |
| Ledger | `data/usage/antigravity_usage.jsonl` (`MU_ANTIGRAVITY_LEDGER`) | `data/usage/antigravity2_usage.jsonl` (`MU_ANTIGRAVITY2_LEDGER`) |
| `/musage` row | `antigravity:` | `antigravity2:` |

- **It may not be installed yet.** If `agy2` is not on PATH, `/musage` prints an `antigravity2` row saying
  `not installed` (no exception, no failed route) and `tools/spawn_agent.sh … hydrogen2` stops with one line naming
  `agy2`. Say so rather than guessing a quota or working around it.
- **Same permissions as Hydrogen/Helium**: a first-class agent with auditor-class rights (it may run `/audit`, `/builder`,
  `/execute-plan` and `/propose`), it may spawn a DeepSeek session, and it never audits its own work.
- **Its ledger, not the other account's.** Price and check this account with
  `python3 -m tools.antigravity_usage --account antigravity2 --since-hours 5 [--max-tokens N]`; record a hand-run
  batch result with `record -` and the same `--account antigravity2`. The two accounts' budgets are never added
  together.
- **The print-mode batch needs this account's flag.** `tools/agy_batch.sh --account agy2 --label <label> <brief>` runs
  `agy2`, exports `MU_AGENT_CLASS=hydrogen2` and meters `data/usage/antigravity2_usage.jsonl`; without `--account` a
  `gemini-helium2-*` or `gemini-4-hydrogen2-*` model id selects it (the `2` suffix is stripped before `--model`).
  Wake it with `tools/agent_board_wake.py --harness agy --account agy2
  --conversation <id>`, which reads the `hydrogen2` inbox. An absent `agy2` is one stated line, not a traceback.
- **Board address.** Use `to: hydrogen2` for this account and `to: hydrogen` for the first one; a bare
  `gemini-helium-*` or `gemini-4-hydrogen-*` id belongs to the first account's inbox (use `gemini-helium2-*` or
  `gemini-4-hydrogen2-*` to address this account by model id). Sign `gemini-helium-<effort> (hydrogen2-<work-label>)`
  so the account is readable from the label, and keep the `Model:` trailer at the model id, for example
  `Model: gemini-helium-high` — the account is not a model.
