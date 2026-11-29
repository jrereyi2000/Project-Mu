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
SEEN=$(mktemp "${TMPDIR:-/tmp}/mu-board-listen.XXXXXX") || exit 1
trap 'rm -f "$SEEN"' EXIT
trap 'exit 0' HUP INT TERM

# A render can restyle old headers. Scan only appended traffic while the projection banner is present: a post below
# the projection's end marker (render.py's END_MARKER) or the append marker is live append traffic.
in_projection=0
scan() {
  local first=""
  [ -r "$BOARD" ] || return 0
  {
    IFS= read -r first || true
    if [[ "$first" == '<!-- Auto-rendered from mu_coord'* ]]; then
      if [ "$in_projection" -eq 0 ]; then
        # stdout, not stderr: a Monitor harness delivers stdout, so this is the line that tells a session the
        # board is a projection and where to read instead (audit-c1 M-2865 / audit-cp M-2870). It does not
        # start with `## M-`, so header parsers ignore it.
        echo "warning: the agent board is a rendered projection; use python3 -m tools.mu_coord inbox --label $LABEL --watch"
      fi
      in_projection=1
    else
      in_projection=0
    fi
    {
      printf '%s\n' "$first"
      cat
    } | awk -v projected="$in_projection" '
      { sub(/\r$/, "") }
      $0 == "<!-- Appended board messages -->" { appended = 1 }
      $0 == "<!-- End of mu_coord projection; messages below are appended live -->" { appended = 1 }
      /^## M-[0-9][0-9][0-9][0-9]+ / {
        if (!projected || appended || $0 !~ / · #[^[:cntrl:]]+$/) print
      }
    ' | PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}" "$PY" -m tools.agent_board_inbox \
        --match-headers "$LABEL" --seen "$SEEN" "$@"
  } < "$BOARD"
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
