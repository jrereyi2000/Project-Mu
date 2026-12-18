#!/usr/bin/env bash
# Start or resume one Gemini Helium (hydrogen route class) print-mode batch, and record its conversation id.
#
# A board message cannot give an interactive `agy -i` session a turn, and an interactive session
# exposes no id to resume (docs/reference/AUDIT_QUEUE_INVENTORY.md §11). A print-mode conversation
# can be resumed from outside: the first turn returns a `conversation_id`, and later turns reopen it
# with `--conversation <id>`. This launcher is how an Antigravity auditor starts and continues, and
# `tools/agent_board_wake.py --harness agy --conversation <id>` sits behind it to deliver board
# messages as turns. The default model on both accounts is `gemini-helium-high` (JR 2026-12-18, D58:
# Gemini Helium is the go-to Antigravity model, better and cheaper than Hydrogen); the route classes
# stay `hydrogen`/`hydrogen2` and the older `gemini-4-hydrogen-*` ids still work.
#
#   tools/agy_batch.sh [--label L] [--account agy|agy2] [--model M] [--state PATH] [--timeout S] <prompt-file|->
#
# The first call is a normal turn; the id is saved to the label's state file
# (`data/audit_reports/<label>/agy_batch.json` at the checkout root, git-ignored) and printed as
# `conversation: <id>`; every later call with the same label resumes that conversation. Each turn's
# `usage` block is printed and appended to the Antigravity ledger, so a scripted batch is metered.
#
# There are two Antigravity accounts (JR, 2026-11-20; Neon added 2026-11-28): `--account agy` (the default) is the first, with
# `agy` and the Hydrogen/Argon/Neon class; `--account agy2` is the second, running `agy2` and exporting
# `hydrogen2`/`argon2`/`neon2`. The account is stored in the label's state file, so a later call that omits
# `--account` resumes on the account the conversation started on; an explicit `--account` that
# contradicts it exits 2 rather than silently running (and metering) the other account. A model id with
# the second account's suffix (`gemini-4-{argon,hydrogen,neon}2*` or `gemini-helium2*`) selects agy2
# when neither is given, and the suffix is stripped before the id reaches `--model`, because it names
# the account, not a model.
# Each account meters its own ledger: `data/usage/antigravity_usage.jsonl` for the first,
# `data/usage/antigravity2_usage.jsonl` for the second, and account 1's behaviour is unchanged.
#
# MU_AGY_BIN / MU_AGY2_BIN exist for the tests and overrides; MU_HYDROGEN_MODEL / MU_HYDROGEN2_MODEL
# override the model; MU_ANTIGRAVITY_LEDGER / MU_ANTIGRAVITY2_LEDGER move that account's usage ledger;
# MU_AGY_BOARD is the board the wake baseline reads (default: the wake's own default, the main
# checkout's AGENT_CONVERSATION.md).
# Exit: 0 SUCCESS, 1 any other status, 2 usage error (bad option, account, label or prompt, an account
# that contradicts the label's stored one, a busy conversation, or `agy2` not installed), 3 no JSON
# result, 4 agy failed (agy's own exit code is in the message), 5 the turn timed out (it may still have
# run; check the conversation).
set -euo pipefail

usage_line="usage: agy_batch.sh [--label L] [--account agy|agy2] [--model M] [--state PATH] [--timeout S] <prompt-file|->"
label=hydrogen-batch
account=''
model=''
state=''
timeout_s=1800
prompt_file=''
while [ $# -gt 0 ]; do
  case "$1" in
    --label)   label="${2:?--label needs a value}"; shift 2 ;;
    --account) account="${2:?--account needs a value}"; shift 2 ;;
    --model)   model="${2:?--model needs a value}"; shift 2 ;;
    --state)   state="${2:?--state needs a value}"; shift 2 ;;
    --timeout) timeout_s="${2:?--timeout needs a value}"; shift 2 ;;
    -h|--help) printf '%s\n' "$usage_line"; exit 0 ;;
    -)         if [ -n "$prompt_file" ]; then echo "agy_batch: one prompt file only" >&2; exit 2; fi
               prompt_file='-'; shift ;;
    -*)        echo "agy_batch: unknown option $1" >&2; printf '%s\n' "$usage_line" >&2; exit 2 ;;
    *)         if [ -n "$prompt_file" ]; then echo "agy_batch: one prompt file only" >&2; exit 2; fi
               prompt_file="$1"; shift ;;
  esac
done
if [ -z "$prompt_file" ]; then printf '%s\n' "$usage_line" >&2; exit 2; fi
case "$timeout_s" in ''|*[!0-9]*) echo "agy_batch: --timeout must be a whole number of seconds" >&2; exit 2 ;; esac
# The label names the state directory under data/audit_reports, so it is a path component: the same
# kebab-case check as tools/spawn_agent.sh keeps `--label ../x` from writing outside data/.
if ! [[ "$label" =~ ^[a-z0-9][a-z0-9-]*$ ]]; then
  echo "agy_batch: label must be short kebab-case (got '$label')" >&2; exit 2
fi
case "$account" in
  ''|agy|agy2) ;;
  antigravity)  account=agy ;;
  antigravity2) account=agy2 ;;
  *) echo "agy_batch: --account must be agy or agy2 (antigravity/antigravity2 also accepted), got '$account'" >&2; exit 2 ;;
esac

if ! root="$(git rev-parse --show-toplevel 2>/dev/null)"; then
  echo "agy_batch: not inside a git checkout; run it from the Project Mu checkout" >&2
  exit 2
fi
# The usage ledger is the repo's own tool, so import it from this script's checkout, not from
# whatever tree the batch runs in.
source_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [ -z "$state" ]; then state="$root/data/audit_reports/$label/agy_batch.json"; fi

# The account picks the CLI, the class and the ledger (JR, 2026-11-20). It is stored with the
# conversation, so a call that omits `--account` continues on the account the batch started on: the
# first account's CLI is `agy` and the second's is `agy2`, so losing the account on a resume would run
# the conversation on the wrong account and meter the wrong ledger (M-2332 N1). An explicit `--account`
# that contradicts the stored one is refused, one plain line, rather than switching silently. With
# neither, a model id carrying the second account's suffix decides; otherwise the first account, whose
# behaviour is unchanged. The default model follows the account, and `--model` still wins over both.
stored_account=''
stored_model=''
if [ -f "$state" ]; then
  stored_account="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("account") or "")' "$state")"
  stored_model="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("model") or "")' "$state")"
fi
case "$stored_account" in
  ''|agy|agy2) ;;
  *) echo "agy_batch: $state records an unknown account '$stored_account'; ignoring it" >&2; stored_account='' ;;
esac
if [ -n "$account" ] && [ -n "$stored_account" ] && [ "$account" != "$stored_account" ]; then
  echo "agy_batch: label '$label' started on $stored_account; refusing --account $account (omit it to continue on $stored_account)" >&2
  exit 2
fi
if [ -z "$account" ] && [ -n "$stored_account" ]; then
  account="$stored_account"
fi
if [ -z "$account" ]; then
  case "$model" in
    *argon2*|*hydrogen2*|*neon2*|*helium2*) account=agy2 ;;
    *)                                       account=agy ;;
  esac
fi
if [ -z "$model" ] && [ -n "$stored_model" ]; then
  model="$stored_model"
fi
if [ -z "$model" ]; then
  if [ "$account" = agy2 ]; then
    model="${MU_HYDROGEN2_MODEL:-gemini-helium-high}"
  else
    model="${MU_HYDROGEN_MODEL:-gemini-helium-high}"
  fi
fi
# The `2` in a class id marks the account, not the model: agy2 runs the same bare ids as agy
# (`gemini-helium-high`, `gemini-4-hydrogen-high`, `gemini-4-neon-high`), so a suffixed id must be
# stripped before it reaches `--model` or the child's MU_AGENT_MODEL (M-2332 N2).
model="${model//gemini-4-hydrogen2/gemini-4-hydrogen}"
model="${model//gemini-4-argon2/gemini-4-argon}"
model="${model//gemini-4-neon2/gemini-4-neon}"
model="${model//gemini-helium2/gemini-helium}"
if [ "$account" = agy2 ]; then bin="${MU_AGY2_BIN:-agy2}"; else bin="${MU_AGY_BIN:-agy}"; fi
# A missing second-account CLI is a stated line, not a shell traceback (JR, 2026-11-20). Account 1
# keeps its own failure behaviour.
if [ "$account" = agy2 ] && ! command -v "$bin" >/dev/null 2>&1; then
  echo "agy_batch: agy2 is not installed (the second Antigravity account needs the agy2 command on PATH)" >&2
  exit 2
fi
case "$model" in
  *argon*) family=argon ;;
  *neon*)  family=neon ;;
  # Helium runs under the Hydrogen route class (`hydrogen`/`hydrogen2`, D58); the older
  # `gemini-4-hydrogen-*` and `gemini-4-*` ids keep the same default family.
  *helium*|*hydrogen*) family=hydrogen ;;
  *)                   family=hydrogen ;;
esac
if [ "$account" = agy2 ]; then agent_class="${family}2"; else agent_class="$family"; fi

if [ "$prompt_file" = '-' ]; then
  prompt="$(cat)"
else
  if [ ! -f "$prompt_file" ]; then echo "agy_batch: no such prompt file: $prompt_file" >&2; exit 2; fi
  prompt="$(cat "$prompt_file")"
fi
if [ -z "${prompt//[[:space:]]/}" ]; then echo "agy_batch: the prompt is empty" >&2; exit 2; fi
# The prompt is one argv element (`-p=...`), and Linux caps a single argument at 128 KiB (MAX_ARG_STRLEN).
# Refuse before exec so a 140 KB brief cannot fail as `Argument list too long` (exit 126).
prompt_bytes="$(printf '%s' "$prompt" | wc -c)"
if [ "$prompt_bytes" -gt 122880 ]; then
  echo "agy_batch: prompt too large ($prompt_bytes bytes; the limit is 120 KiB because the prompt is one argv element)" >&2
  exit 2
fi

# One conversation, one writer (M-0957 F3). The wake takes the same lock around its delivery, so a
# board message cannot start a second turn while this batch turn is still running.
lock_file="${TMPDIR:-/tmp}/mu-agy-$label.lock"
exec {lock_fd}>"$lock_file"
if ! flock -n "$lock_fd"; then
  echo "agy_batch: conversation busy: another turn is running on label '$label' ($lock_file)" >&2
  exit 2
fi

conversation=''
if [ -f "$state" ]; then
  conversation="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("conversation_id") or "")' "$state")"
fi

# The wake baselines the board on its first start, which usually happens after this turn. Record the
# board as it is before the turn, so a message that arrives during it is not baselined away (M-0957 F7).
wake_state="$(dirname "$state")/wake.json"
if [ -z "$conversation" ] && [ ! -f "$wake_state" ]; then
  baseline=()
  [ -n "${MU_AGY_BOARD:-}" ] && baseline=(--board "$MU_AGY_BOARD")
  if PYTHONPATH="$source_root${PYTHONPATH:+:$PYTHONPATH}" python3 -m tools.agent_board_wake \
       --harness agy --label "$label" --state "$wake_state" --baseline-only \
       --account "$account" --model "$model" "${baseline[@]}" >/dev/null; then
    echo "wake baseline: $wake_state (the board as it was before this turn)" >&2
  else
    echo "agy_batch: could not record the wake baseline; the wake will baseline on its own start" >&2
  fi
fi

# The agy child is its own route: it must not inherit the caller's route markers, which would make it
# look DeepSeek-routed to /audit, /context-check and tools/spawn_agent.sh's guard. Keep this scrub list
# the same as spawn_agent.sh's `scrub` (the sibling) and set the child's own markers instead. An Argon
# model id is stamped Argon, never Hydrogen; an account-2 turn carries the `2` class (`hydrogen2`/
# `argon2`), set above from the account.
scrub=(env -u MU_AGENT_CLASS -u MU_AGENT_HARNESS -u MU_AGENT_MODEL -u MU_OPENCODE_MODEL \
            -u MU_OPENCODE_SESSION -u MU_ALLOW_DEEPSEEK_SPAWN -u MU_COORD_JR_TOKEN \
            -u OPENCODE -u OPENCODE_SESSION_ID -u OPENCODE_TERMINAL
       MU_AGENT_CLASS="$agent_class" MU_AGENT_MODEL="$model")

argv=("${scrub[@]}" "$bin" --model "$model" --output-format json --print-timeout 0)
if [ -n "$conversation" ]; then argv+=(--conversation "$conversation"); fi
argv+=("-p=$prompt")

if [ "$account" = agy2 ]; then account_note=' on agy2'; else account_note=''; fi
if [ -n "$conversation" ]; then
  echo "agy_batch: resuming $label ($model$account_note, conversation $conversation)" >&2
else
  echo "agy_batch: starting $label ($model$account_note, new conversation)" >&2
fi

result_file="$(mktemp "${TMPDIR:-/tmp}/agy_batch.XXXXXX")"
error_file="$(mktemp "${TMPDIR:-/tmp}/agy_batch.XXXXXX")"
trap 'rm -f "$result_file" "$error_file"' EXIT

status=0
if [ "$timeout_s" -gt 0 ]; then
  timeout "$timeout_s" "${argv[@]}" >"$result_file" 2>"$error_file" || status=$?
else
  "${argv[@]}" >"$result_file" 2>"$error_file" || status=$?
fi
# `timeout` reports 124 (TERM) or 137 (KILL) itself; agy's own codes are kept in the message so the
# documented range 0/1/2/3/4/5 is never widened by a pass-through (M-0957 F5).
if [ "$status" -eq 124 ] || [ "$status" -eq 137 ]; then
  echo "agy_batch: agy timed out after ${timeout_s}s; the turn may have run - check the conversation before retrying" >&2
  sed -n '1,20p' "$error_file" >&2
  exit 5
fi
if [ "$status" -ne 0 ]; then
  echo "agy_batch: agy failed (its exit code $status); no turn was recorded" >&2
  sed -n '1,20p' "$error_file" >&2
  exit 4
fi
if [ -s "$error_file" ]; then sed -n '1,20p' "$error_file" >&2; fi

python3 - "$result_file" "$state" "$label" "$model" "$source_root" "$account" <<'PY'
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

result_path, state_path, label, model, source_root, account = sys.argv[1:7]
# One ledger per Antigravity account, so the two plan budgets never mix (JR, 2026-11-20).
LEDGER_ACCOUNT = {"agy": "antigravity", "agy2": "antigravity2"}
raw = Path(result_path).read_text(encoding="utf-8")
try:
    payload = json.loads(raw)
except json.JSONDecodeError:
    print(f"agy_batch: agy printed no JSON result: {raw[:400]!r}", file=sys.stderr)
    raise SystemExit(3)
if not isinstance(payload, dict):
    print(f"agy_batch: agy printed JSON that is not a result object: {raw[:400]!r}", file=sys.stderr)
    raise SystemExit(3)

status = str(payload.get("status") or "UNKNOWN").upper()
response = payload.get("response")
if isinstance(response, str) and response.strip():
    print(response.rstrip())
print(f"status: {status}  turns: {payload.get('num_turns')}  "
      f"duration_seconds: {payload.get('duration_seconds')}")
print("usage: " + json.dumps(payload.get("usage") or {}, sort_keys=True))

conversation = payload.get("conversation_id") or ""
if conversation:
    state = Path(state_path)
    state.parent.mkdir(parents=True, exist_ok=True)
    temporary = state.with_suffix(".tmp")
    temporary.write_text(json.dumps({
        "label": label,
        "model": model,
        "account": account,
        "conversation_id": conversation,
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(state)
    print(f"conversation: {conversation}")
    print(f"state: {state} (account {account})")

# The turn's tokens are the meter this route was missing: record them, but never fail a batch over it.
sys.path.insert(0, source_root)
try:
    from tools.antigravity_usage import BadRecord, append_record, parse_result
except ImportError as exc:
    print(f"usage ledger not updated: {exc}")
else:
    try:
        print(f"usage recorded: {append_record(parse_result(payload, model), account=LEDGER_ACCOUNT[account])}")
    except (BadRecord, OSError, ValueError) as exc:
        print(f"usage ledger not updated: {exc}")

raise SystemExit(0 if status == "SUCCESS" else 1)
PY
