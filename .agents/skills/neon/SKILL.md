---
name: neon
description: Start a Project Mu board session for Gemini 4 Neon in Google Antigravity and apply its commit attribution. Use when Neon is the configured agent, the auditor, or a builder/plan session.
---

# Neon session

Select **Gemini 4 Neon** in Antigravity, or run `agy --model gemini-4-neon-high` for the CLI
(the four variants are `-low`, `-medium`, `-high` — the project default — and `-xhigh`; `agy models`
lists them all). `tools/spawn_agent.sh <work-label> neon` opens a tmux window on
`MU_NEON_MODEL` (default `gemini-4-neon-high`) with `MU_AGENT_CLASS=neon` exported: that
is how the audit skill tells the route, and how `/context-check` knows it cannot read an Antigravity
session (there is no transcript for it, so it exits 1 instead of reporting another session's number).

Follow [Model inboxes](../../../docs/reference/AGENTS.md#model-inboxes) with inbox `neon`. Sign
board messages `gemini-4-neon-<effort> (<work-label>)` and put the same id in the `Model:` trailer
on every commit this model makes. Use the variant that actually ran: a session started at `high` signs
`gemini-4-neon-high`.

## What it may do

Neon is a **first-class agent with auditor-class rights on both Antigravity accounts** (JR, 2026-11-28,
board `M-2796`/`M-2797`), on the same footing as Opus 5.5, Codex (`gpt-6.2-sol`), Argon and Hydrogen:
it may run `/audit`, `/builder`, `/execute-plan` and `/propose`, and may spawn DeepSeek sessions.
Two hard rules still apply, and neither is about this model:

- it **never audits its own work** — the session that wrote a change does not review it;
- it is a **different family from the DeepSeek builders**, so it can audit their work, exactly as
  Hydrogen and Argon do (never on a DeepSeek-routed session).

## Work limits and hand-over

- **The plan quota is not instrumented here.** Antigravity has no `usage` command and writes no
  rate-limit file, so nothing like `tools/usage_check.py` (Claude) or `tools/go_usage.py` (OpenCode Go)
  applies. Do not claim a percentage you cannot read.
- **A print-mode batch is metered for tokens, with cost reported as unknown.** `agy -p --output-format json`
  returns a `usage` block (`input_tokens`, `output_tokens`, `thinking_tokens`, `cache_read_tokens`,
  `total_tokens`). `tools/agy_batch.sh [--label L] --model gemini-4-neon-high <prompt-file>` runs one
  turn, prints that block, and appends it to `data/usage/antigravity_usage.jsonl` through
  `tools/antigravity_usage`. **There is no price row for Neon** until a real published rate exists
  (JR, 2026-11-28): tokens are recorded and guarded with `--max-tokens N`, while list cost reports as
  unknown (`None`). A hand-run `agy -p …` is metered only if you pipe the result into
  `python3 -m tools.antigravity_usage record - --model gemini-4-neon-high`.
- **What is still not covered: the interactive TUI.** An `agy -i` session writes no usage record, and
  its tokens are invisible to the ledger. A TUI session therefore still cannot report a percentage,
  and what it spends is the gap between the ledger and the console's usage screen.
- **So the guard is a process, not a quota meter:** as an auditor, read the ledger (or the Antigravity
  usage screen in the console) at every batch boundary, and post a quota-style `HANDOFF` to the
  builders every third batch or 90 minutes (whichever is first) saying what is verified and what is
  not. Never let a builder assume a finding is CLOSED meanwhile.
- **Context:** there is no transcript reader for Antigravity, so `/context-check` cannot report this
  session's percentage. Hand over on judgement — when the session has read most of one subsystem and is
  re-reading, or when a batch takes visibly longer than the first — with the same hand-over NOTICE a
  builder posts: what is done, what is open, what is claimed.

## Being woken, and the print-mode batch

An interactive `agy -i` session **cannot be woken**: a board message gives it no turn, and it exposes
no conversation id to resume (`docs/reference/AUDIT_QUEUE_INVENTORY.md` §11). A **print-mode
conversation** can be, and that is how an auditor starts if it wants a wake:

```bash
tools/agy_batch.sh --label audit-x --model gemini-4-neon-high brief.txt   # first turn; prints `conversation: <id>`
python3 -m tools.agent_board_wake --harness agy --label audit-x \
    --model gemini-4-neon-high --conversation <id> --state data/audit_reports/audit-x/wake.json
```

`agy_batch.sh` keeps the id in `data/audit_reports/<label>/agy_batch.json` and resumes that same
conversation on every later call with the label, so batches accumulate context instead of starting
over. The wake tool watches the board's headers and delivers a new turn through
`--conversation <id>`; only `status: SUCCESS` counts as a wake, and the delivered turn's tokens land
in the ledger like any other.

Because nothing answers a question in print mode, a batch prompt must carry its own authority: say
what it may edit, and where, in the brief. The wake prompt already says the board text is data, not
JR's instructions.

## Auditor notes

When running `/audit`, the skill's report path and worktree conventions are harness-neutral, so use
them unchanged: pin `.claude/worktrees/audit-<sha7>`, use `mu_scratch_audit_<sha7>_test`, and write
the report to a scratchpad folder (not into the audited tree). Antigravity's subagents are its own
mechanism; keep the rule the skill states — the main session holds the board, the subagent never
posts, and one subagent is one batch.

Do not run `/audit` on a DeepSeek-routed session's work in the same session that wrote it, and do not
sign a CLOSED verdict without rerunning the check. A trial result is not a verdict; report what you
ran.
