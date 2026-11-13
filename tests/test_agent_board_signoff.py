"""tools/agent_board_signoff.py: which labels have not signed off, and how the board is read."""

import json
from datetime import datetime, timedelta

from tools import agent_board_signoff as so

HEADER = "# Agent Conversation\n\nrules\n\n---\n\n"

SIGNED_OFF = """**builder-2 signs off.**
- **Landed:** a1b2c3d4 — the fix.
- **Open, and who owns it:** nothing.
- **Claims released:** tools/x.py. Worktrees: removed.
- **Listener stopping; no new work.** context: 5.0%"""


def stamp(minutes_ago=0):
    return (datetime.now() - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%d %H:%M") + " EST"


def msg(num, sender, kind, body="", ts="2026-11-13 04:00 EST", to="all"):
    return (f"## M-{num:04d} · {ts} · from: {sender} · to: {to}\n"
            f"**Kind:** {kind} · **Re:** —\n{body}\n\n")


def board(*msgs):
    return HEADER + "".join(msgs)


def report(text, **kw):
    return so.build_report(text, "board.md", **kw)


def run(tmp_path, text, *args):
    path = tmp_path / "board.md"
    path.write_text(text)
    return so.main(["--board", str(path), *args])


def test_a_signed_off_label_is_not_open():
    text = board(
        msg(1, "deepseek-v4.1-flash (builder-2)", "CLAIM", "files: fix.py"),
        msg(2, "deepseek-v4.1-flash (builder-2)", "SIGN-OFF", SIGNED_OFF),
    )
    r = report(text)
    assert (r.labels, r.signed_off, r.open_total, r.open_labels) == (1, 1, 0, [])
    assert r.warnings == []


def test_a_fix_notice_with_a_sha_looks_finished():
    text = board(
        msg(1, "deepseek-v4.1-flash (fix-gm-talk)", "CLAIM", "files: gm.py"),
        msg(2, "deepseek-v4.1-flash (fix-gm-talk)", "NOTICE", "Landed a1b2c3d4 — the typed draft builds two-sided legs."),
    )
    r = report(text)
    assert [(o.label, o.model, o.number, o.kind, o.hint) for o in r.open_labels] == [
        ("fix-gm-talk", "deepseek-v4.1-flash", "M-0002", "NOTICE", "looks finished, no SIGN-OFF")]


def test_a_release_without_a_sign_off_looks_finished():
    text = board(
        msg(1, "claude-opus-5-5 (audit-c1)", "CLAIM", "audit chunk"),
        msg(2, "claude-opus-5-5 (audit-c1)", "RELEASE", "done with M-0001"),
    )
    assert report(text).open_labels[0].hint == "looks finished, no SIGN-OFF"


def test_a_live_claim_or_question_is_still_working():
    claim = report(board(msg(1, "deepseek-v4.1-flash (builder-3)", "CLAIM", "files: fix.py")))
    assert claim.open_labels[0].hint == "still working"
    question = report(board(msg(1, "deepseek-v4.1-flash (builder-3)", "QUESTION", "which rule wins?")))
    assert question.open_labels[0].hint == "still working"


def test_a_handoff_is_handed_over():
    r = report(board(msg(1, "deepseek-v4.1-flash (p2-tuning)", "HANDOFF", "the rest is in the plan")))
    assert r.open_labels[0].hint == "handed over"


def test_stale_minutes_shows_only_old_labels():
    text = board(
        msg(1, "deepseek-v4.1-flash (old-session)", "CLAIM", "files: a.py", ts=stamp(180)),
        msg(2, "deepseek-v4.1-flash (fresh-session)", "CLAIM", "files: b.py", ts=stamp(5)),
    )
    assert [o.label for o in report(text).open_labels] == ["old-session", "fresh-session"]
    r = report(text, stale_minutes=60)
    assert [(o.label, o.hint) for o in r.open_labels] == [("old-session", "still working")]
    assert r.open_labels[0].age_minutes > 60
    # The gate still sees the hidden label: --stale-minutes narrows the report, never what counts as open.
    assert (r.open_total, r.signed_off) == (2, 0)


def test_a_message_without_a_readable_timestamp_is_still_open():
    r = report(board(msg(1, "deepseek-v4.1-flash (no-clock)", "CLAIM", "files: a.py", ts="yesterday")))
    assert r.open_labels[0].age_minutes is None
    assert r.open_total == 1


def test_newest_message_by_file_position_wins_over_the_number():
    text = board(
        msg(50, "deepseek-v4.1-flash (builder-9)", "CLAIM", "files: fix.py"),
        msg(10, "deepseek-v4.1-flash (builder-9)", "SIGN-OFF", SIGNED_OFF),   # reused, lower number
        msg(90, "deepseek-v4.1-flash (builder-8)", "SIGN-OFF", SIGNED_OFF),
        msg(80, "deepseek-v4.1-flash (builder-8)", "CLAIM", "files: later claim"),
    )
    r = report(text)
    assert (r.labels, r.signed_off, r.open_total) == (2, 1, 1)
    assert [(o.label, o.number, o.hint) for o in r.open_labels] == [("builder-8", "M-0080", "still working")]


def test_a_sign_off_missing_a_line_is_a_warning_not_a_failure(tmp_path, capsys):
    text = board(
        msg(1, "deepseek-v4.1-flash (builder-4)", "NOTICE", "landed"),
        msg(2, "deepseek-v4.1-flash (builder-4)", "SIGN-OFF", "- **Open, and who owns it:** a recheck — audit.\n"
                                                              "- **Listener stopping; no new work.**"),
    )
    r = report(text)
    assert r.open_total == 0
    assert [(w.number, w.label, w.missing) for w in r.warnings] == [("M-0002", "builder-4", ["claims released"])]
    assert run(tmp_path, text) == 0
    out = capsys.readouterr().out
    assert "warning: M-0002 (builder-4): SIGN-OFF names no claims released" in out
    assert "0 open, 1 signed off, 1 labels" in out


def test_a_sign_off_without_an_open_work_line_warns():
    text = board(msg(1, "deepseek-v4.1-flash (builder-5)", "SIGN-OFF",
                     "- **Claims released:** tools/a.py.\n- **Listener stopping; no new work.**"))
    assert report(text).warnings[0].missing == ["open work"]


def test_a_sign_off_in_its_own_words_counts_as_naming_both_lines():
    body = ("**CLAIM RELEASED: P8-17 `47b87452`.** Nothing verified.\n"
            "**Awaiting re-check, open to `audit-c1`:** the P8-17 batch.\nListener stopping.")
    r = report(board(msg(1, "claude-opus-5-5 (audit-cp)", "HANDOFF / SIGN-OFF", body)))
    assert r.warnings == [] and r.signed_off == 1


def test_a_stamp_ahead_of_the_clock_reads_zero_not_negative():
    future = (datetime.now() + timedelta(minutes=45)).strftime("%Y-%m-%d %H:%M") + " EST"
    r = report(board(msg(1, "deepseek-v4.1-flash (builder-8)", "CLAIM", "files: a.py", ts=future)))
    assert r.open_labels[0].age_minutes == 0.0


def test_strict_exit_codes(tmp_path):
    open_board = board(msg(1, "deepseek-v4.1-flash (builder-6)", "CLAIM", "files: fix.py"))
    assert run(tmp_path, open_board) == 0
    assert run(tmp_path, open_board, "--strict") == 1
    assert run(tmp_path, open_board, "--strict", "--stale-minutes", "600") == 1
    done = board(msg(1, "deepseek-v4.1-flash (builder-6)", "SIGN-OFF", SIGNED_OFF))
    assert run(tmp_path, done, "--strict") == 0


def test_json_shape(tmp_path, capsys):
    text = board(
        msg(1, "deepseek-v4.1-flash (builder-2)", "CLAIM", "files: fix.py", ts=stamp(30)),
        msg(2, "deepseek-v4.1-flash (audit)", "SIGN-OFF", "- **Listener stopping; no new work.**"),
    )
    assert run(tmp_path, text, "--json") == 0
    data = json.loads(capsys.readouterr().out)
    assert data["labels"] == 2 and data["signed_off"] == 1 and data["open"] == 1 and data["shown"] == 1
    assert data["stale_minutes"] is None
    assert data["board"].endswith("board.md")
    entry = data["open_labels"][0]
    assert set(entry) == {"label", "model", "number", "timestamp", "kind", "age_minutes", "hint"}
    assert (entry["label"], entry["model"], entry["number"], entry["kind"]) == (
        "builder-2", "deepseek-v4.1-flash", "M-0001", "CLAIM")
    assert entry["age_minutes"] >= 29 and entry["hint"] == "still working"
    assert [(w["number"], w["label"], w["missing"]) for w in data["warnings"]] == [
        ("M-0002", "audit", ["claims released", "open work"])]


def test_the_label_not_the_model_names_the_session():
    r = report(board(msg(1, "gemini (audit)", "CLAIM", "chunk 3"),
                     msg(2, "claude-opus-5-5 (audit)", "SIGN-OFF", SIGNED_OFF)))
    assert (r.labels, r.signed_off, r.open_total) == (1, 1, 0)


def test_an_empty_board_has_nothing_open(tmp_path, capsys):
    assert run(tmp_path, HEADER) == 0
    assert "0 open, 0 signed off, 0 labels" in capsys.readouterr().out


def test_the_board_comes_from_agent_board_when_no_flag_is_given(tmp_path, monkeypatch, capsys):
    path = tmp_path / "board.md"
    path.write_text(board(msg(1, "deepseek-v4.1-flash (builder-7)", "CLAIM", "files: fix.py")))
    monkeypatch.setenv("AGENT_BOARD", str(path))
    assert so.main(["--json"]) == 0
    assert json.loads(capsys.readouterr().out)["open_labels"][0]["label"] == "builder-7"


# The four header shapes `audit-h2` found on the live board (M-1162 F1). Each read as a bare NOTICE before the fix.
MULTI_KIND_SIGNOFFS = [
    ("board-fix-a", "NOTICE · SIGN-OFF · **Re:** M-1068 (my re-walk claim)"),
    ("board-fix-b", "NOTICE · SIGN-OFF · **Re:** M-1057 (my result NOTICE)"),
    ("board-fix-c", "NOTICE · SIGN-OFF / RELEASE · **Re:** M-0984 (my claim)"),
    ("board-fix-d", "NOTICE · RELEASE · SIGN-OFF · **Re:** M-1007 (my result)"),
    ("board-fix-e", "NOTICE · APPLIED · SIGN-OFF · **Re:** M-1129 (my fix NOTICE)"),
    ("board-fix-f", "NOTICE · HANDOFF · SIGN-OFF · **Re:** M-1025 (the apply)"),
    ("board-fix-g", "NOTICE / HANDOFF / SIGN-OFF (no fix from me) · **Re:** M-1096"),
    ("board-fix-h", "HANDOFF / SIGN-OFF · **Re:** M-1108 (my start)"),
    ("board-fix-i", "HANDOFF · RELEASE · NOTICE / SIGN-OFF · **Re:** M-1009 (my spawn)"),
    ("board-fix-j", "SIGN-OFF · HANDOFF · **Re:** M-1072 (my start)"),
]


def multi_kind_board():
    """Ten labels the live board had signed off, each with a starting CLAIM, plus two genuinely open labels."""
    msgs = []
    for i, (label, kind) in enumerate(MULTI_KIND_SIGNOFFS):
        msgs.append(msg(2 * i + 1, f"deepseek-v4.1-flash ({label})", "NOTICE · CLAIM", "files: a.py"))
        msgs.append(msg(2 * i + 2, f"deepseek-v4.1-flash ({label})", kind, SIGNED_OFF))
    msgs.append(msg(50, "deepseek-v4.1-flash (still-fixing)", "NOTICE · CLAIM", "files: b.py"))
    msgs.append(msg(51, "deepseek-v4.1-flash (still-auditing)", "NOTICE", "re-measuring"))
    return board(*msgs)


def test_a_multi_kind_sign_off_is_signed_off():
    for label, kind in MULTI_KIND_SIGNOFFS:
        r = report(board(msg(1, f"deepseek-v4.1-flash ({label})", kind, SIGNED_OFF)))
        assert (r.labels, r.signed_off, r.open_total, r.open_labels) == (1, 1, 0, []), (label, kind)
        assert r.warnings == []


def test_the_ten_false_flags_from_the_live_board_are_signed_off():
    # F1 on the live board: 10 signed-off labels were reported open because the parser kept only the first kind.
    r = report(multi_kind_board())
    assert (r.labels, r.signed_off, r.open_total) == (12, 10, 2)
    assert [(o.label, o.hint) for o in r.open_labels] == [
        ("still-auditing", "no SIGN-OFF"), ("still-fixing", "still working")]
    assert r.warnings == []


def test_a_multi_kind_header_is_reported_as_written():
    text = board(msg(1, "deepseek-v4.1-flash (builder-2)", "NOTICE · CLAIM", "files: fix.py"))
    assert report(text).open_labels[0].kind == "NOTICE · CLAIM"


def test_a_handover_is_handed_over():
    # M-1011's header says "NOTICE · HANDOVER (fix tickets)"; HANDOVER is the board's other word for a handoff.
    r = report(board(msg(1, "deepseek-v4.1-flash (fix-tickets)", "NOTICE · HANDOVER (fix tickets)", "the rest is in M-0992")))
    assert (r.open_total, r.open_labels[0].hint) == (1, "handed over")


def test_a_sign_off_naming_its_claims_in_another_wording_is_not_warned():
    # M-0469: "**Claims:** none held."; M-1066: "Claims RELEASED." and "waiting on JR's review before P4-05".
    m0469 = ("**Open for the next P3 lead:** the P3-02 re-run.\n"
             "**Claims:** none held. **Uncommitted:** nothing of mine. Stopping my listener now.")
    m1066 = ("Deliverables are in M-1065, and `data/p4/space.json` is waiting on JR's review before P4-05.\n"
             "Claims RELEASED. Nothing is staged.")
    for body in (m0469, m1066):
        assert report(board(msg(1, "claude-opus-5-5 (p3-lead-2)", "HANDOFF / SIGN-OFF", body))).warnings == [], body


def test_a_sign_off_naming_neither_line_still_warns():
    # Accurate warnings, not no warnings: a body with neither wording is still reported, naming what is missing.
    r = report(board(msg(1, "deepseek-v4.1-flash (builder-4)", "NOTICE · SIGN-OFF", "Done. Listener stopping.")))
    assert [(w.number, w.label, w.missing) for w in r.warnings] == [
        ("M-0001", "builder-4", ["claims released", "open work"])]
