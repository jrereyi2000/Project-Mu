#!/usr/bin/env bash
# Background listener for AGENT_CONVERSATION.md (CLAUDE.md § "Talking to other agents"): prints the header of every new message
# addressed to LABEL or to `all`, except this session's own. One line per message; run it in the background
# (Claude Code: the Monitor tool; elsewhere: `&` or the harness's background-task feature) and re-arm it if the
# harness expires it.
#
# Routing is exact-token, not a substring grep (M-2519/M-2520): the ` · to: ` field is split on commas, each
# token's `(...)` qualifier is stripped, and a message matches only when a token is the label itself or `all`.
# So `builder` never matches `builder-100`, `audit` never matches `audit-cp`, and `all` never matches `install`
# or `fallback`. The filter runs in tools/agent_board_inbox.py (`--match-headers`), which also skips the exact
# self-posts `from: <model> (<label>)`.
#
# Every header it has handled is remembered by SHA-256, so the board may shrink (tools/agent_board_rotate.py
# moved old messages to the archive) without replaying an old message or dropping a same-numbered one that
# appeared after the shrink — the old byte-offset rule (`k > last seen`) both replayed and dropped.#
#   tools/agent_board_listen.sh <label> [interval_seconds]
#   e.g. tools/agent_board_listen.sh coach-save-writes
set -u
LABEL="${1:?usage: agent_board_listen.sh <label> [interval_seconds]}"
INTERVAL="${2:-5}"
BOARD="${AGENT_BOARD:-/home/jrereyi/Project-Mu/AGENT_CONVERSATION.md}"
ROOT=$(cd "$(dirname "$0")/.." && pwd)
PY="${MU_BOARD_PYTHON:-python3}"
HEADER_RE='^## M-[0-9]{4,} '
SEEN=$(mktemp "${TMPDIR:-/tmp}/mu-board-listen.XXXXXX") || exit 1
trap 'rm -f "$SEEN"' EXIT
trap 'exit 0' HUP INT TERM

# Filter the board's headers through the inbox reader: exact tokens, exact self-post exclusion, SHA-256 dedup.
scan() {
  grep -E "$HEADER_RE" "$BOARD" 2>/dev/null \
    | PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}" "$PY" -m tools.agent_board_inbox \
        --match-headers "$LABEL" --seen "$SEEN" "$@"
}

# Baseline: the board as it is now is seen, and none of it is printed. A listener never replays old messages.
scan --quiet
off=$(cksum "$BOARD" 2>/dev/null || echo missing)
while true; do
  n=$(cksum "$BOARD" 2>/dev/null || echo missing)
  # Any change is a post or a rotation; re-read the file and let the hashes decide what is new. cksum, not
  # the size, so a rewrite that happens to keep the byte count is still seen.
  if [ "$n" != "$off" ]; then
    scan
    off=$n
  fi
  sleep "$INTERVAL"
done
