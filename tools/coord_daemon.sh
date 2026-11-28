#!/usr/bin/env bash
# Keep PC-1's coordination daemon up (AGENT_COORDINATION_V2_PLAN §2.5, U3).
#
# The daemon is the one place the coordination plane is served from: `python3 -m tools.mu_coord serve` runs uvicorn on
# 127.0.0.1:17430 plus, when MU_COORD_BIND_HOST is set, PC-1's Tailscale address (100.82.39.8), so PC-2's
# `MU_COORD_URL=http://100.82.39.8:17430` reaches the same SQLite database instead of keeping a second one. A WSL
# restart or a crashed uvicorn must not leave every session without a board, so this script restarts the server after a
# short delay and runs it in a dedicated tmux window (`coord`) by default.
#
#   tools/coord_daemon.sh                  # the restart loop in this terminal (what the tmux window runs)
#   tools/coord_daemon.sh --window         # create/attach the dedicated `coord` tmux window and run the loop there
#   tools/coord_daemon.sh --once           # one server process, no restart (a systemd ExecStart, or a smoke run)
#   tools/coord_daemon.sh --status         # where the plane is: the CLI's own status against the local database
#   tools/coord_daemon.sh --print-unit     # a systemd user unit for the loop, for a PC without tmux
#
# Settings come from the environment and from `.env` at the repo root, but only the `MU_COORD_*` and `MU_BOX` keys are
# read from `.env`: this script must never pull an unrelated secret into the daemon's environment. Nothing is printed
# except what is safe to see; MU_COORD_TOKEN is never echoed.
set -u

ROOT=$(cd "$(dirname "$0")/.." && pwd)
ENV_FILE="${MU_COORD_ENV_FILE:-$ROOT/.env}"
PY="${MU_COORD_PYTHON:-$ROOT/.venv/bin/python}"
[ -x "$PY" ] || PY=python3
WINDOW="${MU_COORD_TMUX_WINDOW:-coord}"
SESSION="${MU_COORD_TMUX_SESSION:-mu}"
RESTART_DELAY="${MU_COORD_RESTART_DELAY:-3}"
STOP=0

load_env() {
  [ -f "$ENV_FILE" ] || return 0
  while IFS= read -r line || [ -n "$line" ]; do
    line="${line%$'\r'}"
    case "$line" in ''|'#'*) continue ;; esac
    key="${line%%=*}"
    key="${key#"${key%%[![:space:]]*}"}"
    key="${key%"${key##*[![:space:]]}"}"
    case "$key" in MU_COORD_*|MU_BOX) ;; *) continue ;; esac
    value="${line#*=}"
    # Trim surrounding whitespace and one pair of matching quotes, the way a shell assignment would.
    value="${value#"${value%%[![:space:]]*}"}"
    value="${value%"${value##*[![:space:]]}"}"
    case "$value" in
      \"*\") value="${value#\"}"; value="${value%\"}" ;;
      \'*\') value="${value#\'}"; value="${value%\'}" ;;
    esac
    export "$key=$value"
  done < "$ENV_FILE"
}

describe() {
  echo "coord_daemon: root=$ROOT python=$PY port=$PORT bind=${HOST:-none (loopback only)}" \
       "token=${MU_COORD_TOKEN:+set}"
}

run_once() {
  exec "$PY" -m tools.mu_coord serve --port "$PORT" ${HOST:+--bind-host "$HOST"}
}

run_loop() {
  on_signal() { STOP=1; echo "coord_daemon: stopping"; }
  trap on_signal INT TERM HUP
  describe
  while [ "$STOP" -eq 0 ]; do
    "$PY" -m tools.mu_coord serve --port "$PORT" ${HOST:+--bind-host "$HOST"}
    status=$?
    [ "$STOP" -ne 0 ] && break
    echo "coord_daemon: the server exited (status $status); restarting in ${RESTART_DELAY}s" >&2
    sleep "$RESTART_DELAY"
  done
}

print_unit() {
  cat <<EOF
[Unit]
Description=Project Mu coordination daemon (mu_coord) on port $PORT
After=network-online.target

[Service]
Type=simple
WorkingDirectory=$ROOT
# No EnvironmentFile: systemd would load every unrelated secret in `.env` into the daemon (audit-c1 L3). Only the
# coordination settings this unit needs are set here; the bearer token and JR's token belong in JR's own environment.
Environment=MU_COORD_PORT=$PORT
Environment=MU_COORD_BIND_HOST=$HOST
ExecStart=$PY -m tools.mu_coord serve --port $PORT${HOST:+ --bind-host $HOST}
Restart=always
RestartSec=$RESTART_DELAY

[Install]
WantedBy=default.target
EOF
}

# `.env` is read BEFORE the port and bind host are resolved (audit-c1 L3): a port or Tailscale address set there used
# to be ignored by the server and still reported by `describe`.
load_env
# `MU_COORD_DEFAULT_ROOT` is the test suite's override of the default database directory (audit-c1 N3/INFO-1). It is
# a `MU_COORD_*` key, so `.env` could load one; a daemon started with it would serve a test database, so it is unset
# here and in the systemd unit below. Production never redirects the default path silently (M-2711 INFO-1).
unset MU_COORD_DEFAULT_ROOT
PORT="${MU_COORD_PORT:-17430}"
HOST="${MU_COORD_BIND_HOST:-}"

case "${1:---loop}" in
  --once)
    describe
    run_once
    ;;
  --loop|--foreground)
    run_loop
    ;;
  --window)
    command -v tmux >/dev/null 2>&1 || { echo "coord_daemon: tmux is not installed; run --once under systemd instead" >&2; exit 2; }
    if tmux list-windows -t "$SESSION" -F '#W' 2>/dev/null | grep -qx "$WINDOW"; then
      echo "coord_daemon: the '$SESSION:$WINDOW' window already exists; attach it with: tmux attach -t $SESSION:$WINDOW"
      exit 0
    fi
    if tmux list-sessions -F '#S' 2>/dev/null | grep -qx "$SESSION"; then
      tmux new-window -t "$SESSION" -n "$WINDOW" -d "$ROOT/tools/coord_daemon.sh --loop"
    else
      tmux new-session -d -s "$SESSION" -n "$WINDOW" "$ROOT/tools/coord_daemon.sh --loop"
    fi
    echo "coord_daemon: started in tmux $SESSION:$WINDOW (see: tmux attach -t $SESSION:$WINDOW)"
    ;;
  --status)
    "$PY" -m tools.mu_coord status
    ;;
  --print-unit)
    print_unit
    ;;
  -h|--help)
    sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//'
    ;;
  *)
    echo "coord_daemon: unknown option '$1' (try --help)" >&2
    exit 2
    ;;
esac
