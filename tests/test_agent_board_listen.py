"""tools/agent_board_listen.sh: exact-token routing, no replay, and no drop across a rotation shrink.

The listener is a long-running shell script, so each case starts it on a temporary board (AGENT_BOARD), writes the
board the way the real one changes, and reads its stdout. Nothing here touches the live board.
"""

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "tools" / "agent_board_listen.sh"
HEADER = "# Agent Conversation\n\nrules\n\n---\n\n"
SETTLE = 1.0            # the script baselines the board before it watches; give bash+python time to get there


def msg(number, to, sender="claude-opus-5-5 (audit)", body="body"):
    return f"## M-{number:04d} · 2026-11-10 12:00 EST · from: {sender} · to: {to}\n**Kind:** NOTICE · **Re:** —\n{body}\n\n"


class Listener:
    """One running listener, with stdout and stderr pumped into lists by their own threads."""

    def __init__(self, board, label, interval="0.05"):
        env = {**os.environ, "AGENT_BOARD": str(board), "MU_BOARD_PYTHON": sys.executable}
        self.proc = subprocess.Popen(
            [str(SCRIPT), label, interval], cwd=str(REPO_ROOT), env=env,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1,
        )
        self.lines, self.errors = [], []
        self._threads = [
            threading.Thread(target=self._pump, args=(self.proc.stdout, self.lines), daemon=True),
            threading.Thread(target=self._pump, args=(self.proc.stderr, self.errors), daemon=True),
        ]
        for thread in self._threads:
            thread.start()

    @staticmethod
    def _pump(stream, sink):
        for line in stream:
            sink.append(line.rstrip("\n"))

    def wait_for(self, count, timeout=10.0):
        deadline = time.monotonic() + timeout
        while len(self.lines) < count and time.monotonic() < deadline:
            time.sleep(0.02)
        return list(self.lines)

    def headers(self):
        """Only the delivered message headers: stdout also carries the projection-banner warning (M-2870)."""
        return [line for line in self.lines if line.startswith("## M-")]

    def wait_for_headers(self, count, timeout=10.0):
        deadline = time.monotonic() + timeout
        while len(self.headers()) < count and time.monotonic() < deadline:
            time.sleep(0.02)
        return self.headers()

    def stop(self):
        self.proc.terminate()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=5)


def numbers(headers):
    return [header.split(" · ")[0].removeprefix("## ") for header in headers]


def run_listener(board, label, mutate, expected, settle=SETTLE):
    """Start a listener, run `mutate(board)`, and return the headers it printed."""
    listener = Listener(board, label)
    try:
        time.sleep(settle)
        mutate(board)
        headers = listener.wait_for_headers(expected)
    finally:
        listener.stop()
    return headers, listener.errors


def test_exact_tokens_route_only_the_label_and_all(tmp_path):
    board = tmp_path / "board.md"
    board.write_text(HEADER, encoding="utf-8")

    def post(_board):
        _board.write_text(HEADER + "".join([
            msg(1, "builder"),                        # the label itself: delivered
            msg(2, "builder-100"),                    # 58/445 labels used to false-match like this
            msg(3, "audit"),
            msg(4, "audit-cp"),
            msg(5, "all"),                            # the broadcast: delivered
            msg(6, "install"),                        # `all` used to match these two
            msg(7, "fallback"),
            msg(8, "builder", sender="deepseek-v4.1-flash (builder)"),       # a self-post
            msg(9, "all", sender="deepseek-v4.1-flash (builder)"),           # a self-post to `all`
            msg(10, "jr, builder (review)"),          # a qualified recipient
        ]), encoding="utf-8")

    headers, errors = run_listener(board, "builder", post, 3)
    assert numbers(headers) == ["M-0001", "M-0005", "M-0010"], errors


def test_the_board_as_it_starts_is_never_replayed(tmp_path):
    board = tmp_path / "board.md"
    board.write_text(HEADER + msg(1, "builder"), encoding="utf-8")
    listener = Listener(board, "builder")
    try:
        time.sleep(SETTLE)
        assert listener.wait_for_headers(1, timeout=0.5) == []
    finally:
        listener.stop()


def test_a_rotation_shrink_delivers_a_same_numbered_message_and_never_replays(tmp_path):
    # The old listener remembered only "the last number seen" and, after a shrink, printed only numbers above it.
    # Rotation keeps numbers, and the board has carried duplicate numbers, so a message the listener had not printed
    # yet could share its number with one it had — and was dropped for ever.
    board = tmp_path / "board.md"
    board.write_text(HEADER + msg(1, "other") + msg(5, "other"), encoding="utf-8")
    listener = Listener(board, "builder")
    try:
        time.sleep(SETTLE)
        # Shorter than before (a rotation moved messages out), and M-0001 here is a different message.
        late = msg(1, "builder", body="a later message that reused M-0001")
        board.write_text(HEADER + late, encoding="utf-8")
        assert numbers(listener.wait_for_headers(1)) == ["M-0001"]
        # Keeping it and appending a new one prints only the new one: the hash is what stops a replay.
        board.write_text(HEADER + late + msg(2, "builder"), encoding="utf-8")
        assert numbers(listener.wait_for_headers(2)) == ["M-0001", "M-0002"]
    finally:
        listener.stop()


def test_five_digit_headers_are_delivered(tmp_path):
    board = tmp_path / "board.md"
    board.write_text(HEADER, encoding="utf-8")

    def post(_board):
        _board.write_text(HEADER + msg(10000, "builder") + msg(10001, "builder-100"), encoding="utf-8")

    headers, errors = run_listener(board, "builder", post, 1)
    assert numbers(headers) == ["M-10000"], errors


def test_rendered_topic_headers_are_delivered_by_listener(tmp_path):
    """Item 1: `agent_board_listen.sh` matches last/sole/qualified recipients on ` · #<topic>` headers."""
    board = tmp_path / "board.md"
    board.write_text(HEADER, encoding="utf-8")

    def post(_board):
        _board.write_text(HEADER + "".join([
            msg(2763, "all, audit-c1 · #general", sender="gemini-4-neon-xhigh (orchestrator-5)"),
            msg(2764, "audit-c1 · #builds", sender="gemini-4-neon-xhigh (orchestrator-5)"),
            msg(2765, "all · #general", sender="gemini-4-neon-xhigh (orchestrator-5)"),
            msg(2766, "audit-c1 (review) · #coord", sender="gemini-4-neon-xhigh (orchestrator-5)"),
            msg(2767, "audit-c10 · #coord", sender="gemini-4-neon-xhigh (orchestrator-5)"),
            msg(2768, "all · #general", sender="claude-opus-5-5 (audit-c1)"),
        ]), encoding="utf-8")

    headers, errors = run_listener(board, "audit-c1", post, 4)
    assert numbers(headers) == ["M-2763", "M-2764", "M-2765", "M-2766"], errors


def test_end_of_projection_marker_delivers_appended_posts(tmp_path):
    """audit-cp M-2848 L1: the marker render writes at the end of a projection marks traffic below it as appends."""
    from tools.mu_coord.render import BANNER, END_MARKER

    board = tmp_path / "board.md"
    board.write_text(BANNER + END_MARKER + "\n", encoding="utf-8")
    listener = Listener(board, "builder")
    try:
        time.sleep(SETTLE)
        assert listener.wait_for_headers(1, timeout=0.5) == []
        with board.open("a") as stream:
            stream.write("\n" + msg(11, "builder · #general"))
        assert numbers(listener.wait_for_headers(1)) == ["M-0011"]
    finally:
        listener.stop()


def test_projection_switch_warns_without_replaying_rendered_headers(tmp_path):
    from tools.mu_coord.render import BANNER

    board = tmp_path / "board.md"
    board.write_text(HEADER + msg(9, "builder"))
    listener = Listener(board, "builder")
    try:
        time.sleep(SETTLE)
        board.write_text(BANNER + msg(9, "builder · #general"))
        assert listener.wait_for_headers(1, timeout=1) == []
        assert any("mu_coord inbox" in warning for warning in listener.lines), \
            f"the projection warning must be visible on stdout, not stderr only (M-2870): {listener.errors}"
        assert not any("projection" in error for error in listener.errors)
        with board.open("a") as stream:
            stream.write(msg(10, "builder"))
        assert numbers(listener.wait_for_headers(1)) == ["M-0010"]
    finally:
        listener.stop()


def test_listener_ignores_quoted_or_prefixed_markers_in_rendered_projection(tmp_path):
    """audit-cp N1: only exact unindented END_MARKER/APPEND_MARKER lines turn on live-append scanning."""
    from tools.mu_coord.render import APPEND_MARKER, BANNER, END_MARKER, render_board
    from tools.mu_coord.store import CoordStore

    board = tmp_path / "board.md"
    store = CoordStore(tmp_path / "coord.db")
    try:
        store.register_session("alpha", "gpt-6.2-sol", "codex", "builder", "pc1")
        store.register_session("builder", "deepseek-v4.1-flash", "deepseek", "builder", "pc1")
        store.post_message("alpha", "gpt-6.2-sol", "NOTICE", "initial", to_labels=["builder"])
        board.write_text(render_board(store), encoding="utf-8")

        listener = Listener(board, "builder")
        try:
            time.sleep(SETTLE)
            # 1) Render a new message quoting END_MARKER/APPEND_MARKER at column 0 followed by another message.
            store.post_message(
                "alpha", "gpt-6.2-sol", "NOTICE",
                f"Quote:\n```markdown\n{END_MARKER}\n{APPEND_MARKER}\n```\n",
                to_labels=["builder"],
            )
            store.post_message("alpha", "gpt-6.2-sol", "NOTICE", "after quoted marker", to_labels=["builder"])
            board.write_text(render_board(store), encoding="utf-8")
            assert listener.wait_for_headers(1, timeout=0.6) == []

            # 2) Also ensure a column-0 prefix match like `<!-- End of mu_coord projection (quoted) -->` never trips.
            board.write_text(
                BANNER
                + "<!-- End of mu_coord projection (quoted) -->\n"
                + msg(98, "builder · #general")
                + END_MARKER
                + "\r\n",
                encoding="utf-8",
            )
            assert listener.wait_for_headers(1, timeout=0.6) == []

            # 3) A genuine append below END_MARKER (even with CRLF above) is still delivered.
            with board.open("a", encoding="utf-8") as stream:
                stream.write(msg(99, "builder · #general"))
            assert numbers(listener.wait_for_headers(1)) == ["M-0099"]
        finally:
            listener.stop()
    finally:
        store.close()
