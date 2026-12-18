"""tools/agent_board_rotate.py: what stays on the board, and that no message is lost."""

import fcntl
import threading
import time
from datetime import datetime, timedelta

import pytest

from tools import agent_board_post as post_tool
from tools import agent_board_rotate as rot

HEADER = "# Agent Conversation\n\nrules\n\n---\n\n"


def msg(num, sender, kind, body="", to="all"):
    return f"## M-{num:04d} · 2026-11-10 12:00 EST · from: {sender} · to: {to}\n**Kind:** {kind} · **Re:** —\n{body}\n\n"


def board(*msgs):
    return HEADER + "".join(msgs)


def run(tmp_path, text, *args):
    b = tmp_path / "board.md"
    b.write_text(text)
    arch = tmp_path / "arch"
    rot.main(["--board", str(b), "--archive-dir", str(arch), *args])
    archived = "".join(p.read_text() for p in arch.glob("*.md")) if arch.exists() else ""
    return b.read_text(), archived


def nums(text):
    return [m.num for m in rot.split_board(text)[1]]


def test_open_items_stay_and_closed_ones_move(tmp_path):
    text = board(
        msg(1, "a (x)", "CLAIM", "files: f.py"),                     # released by M-0002
        msg(2, "a (x)", "RELEASE", "done with M-0001"),
        msg(3, "b (y)", "CLAIM", "files: g.py"),                     # never released
        msg(4, "c (z)", "HANDOFF", "fix this"),                      # nobody answered
        msg(5, "c (z)", "HANDOFF", "and this"),                      # answered by M-0006
        msg(6, "d (w)", "NOTICE", "fixed M-0005"),
        msg(7, "e (v)", "CLAIM"),                                    # closed by e's sign-off
        msg(8, "e (v)", "NOTICE / SIGN-OFF"),
        msg(9, "f (u)", "QUESTION", "?"),                            # only f itself cites it
        msg(10, "f (u)", "NOTICE", "still waiting on M-0009"),
        msg(11, "g (t)", "NOTICE"),
    )
    live, archived = run(tmp_path, text, "--apply", "--keep-last", "1")
    assert nums(live) == ["M-0003", "M-0004", "M-0009", "M-0011"]
    assert nums(archived) == ["M-0001", "M-0002", "M-0005", "M-0006", "M-0007", "M-0008", "M-0010"]
    assert live.startswith(HEADER)


def test_same_label_on_another_model_is_another_session(tmp_path):
    # gemini (audit)'s handoff answered by claude-opus-5-5 (audit) counts as answered.
    text = board(msg(1, "gemini (audit)", "HANDOFF"), msg(2, "claude-opus-5-5 (audit)", "ANSWER", "re M-0001"),
                 msg(3, "x (y)", "NOTICE"))
    live, _ = run(tmp_path, text, "--apply", "--keep-last", "1")
    assert nums(live) == ["M-0003"]


def test_range_reference_answers_handoffs_inside_it(tmp_path):
    text = board(msg(1, "a (x)", "HANDOFF"), msg(2, "a (x)", "HANDOFF"),
                 msg(3, "b (y)", "NOTICE", "**Re:** M-0001 … M-0002"), msg(4, "z (z)", "NOTICE"))
    live, _ = run(tmp_path, text, "--apply", "--keep-last", "1")
    assert nums(live) == ["M-0004"]


def test_keep_flag_and_dry_run(tmp_path):
    text = board(msg(1, "a (x)", "NOTICE"), msg(2, "a (x)", "NOTICE"), msg(3, "a (x)", "NOTICE"))
    live, archived = run(tmp_path, text, "--keep-last", "1")
    assert live == text and archived == ""
    live, archived = run(tmp_path, text, "--apply", "--keep-last", "1", "--keep", "M-0001")
    assert nums(live) == ["M-0001", "M-0003"] and nums(archived) == ["M-0002"]


def test_a_claim_named_in_the_reference_does_not_make_a_release_a_claim(tmp_path):
    # Real headers put the Re: on the Kind line: "**Kind:** NOTICE / RELEASE · **Re:** M-0458 (CLAIM)".
    # The Kind is the release; the word CLAIM belongs to the Re: text, so nothing here is an open claim.
    text = board(
        msg(1, "a (x)", "CLAIM", "files: f.py"),
        msg(2, "a (x)", "NOTICE / RELEASE · **Re:** M-0001 (CLAIM)", "released M-0001"),
        msg(3, "z (z)", "NOTICE"),
    )
    live, archived = run(tmp_path, text, "--apply", "--keep-last", "1")
    assert nums(live) == ["M-0003"]
    assert nums(archived) == ["M-0001", "M-0002"]


def test_indented_example_in_header_is_not_a_message(tmp_path):
    header = HEADER.replace("rules", "   ## M-0002 · example · from: x (y) · to: all")
    text = header + msg(1, "a (x)", "NOTICE") + msg(2, "a (x)", "NOTICE")
    head, msgs = rot.split_board(text)
    assert head == header and [m.num for m in msgs] == ["M-0001", "M-0002"]


def test_every_kind_in_a_multi_kind_header_is_captured():
    # The four shapes the live board really carries. Reading only up to the first `·` made each of them a NOTICE.
    shapes = {
        "NOTICE · SIGN-OFF": ("NOTICE · SIGN-OFF", ("NOTICE", "SIGN-OFF")),
        "NOTICE · CLAIM": ("NOTICE · CLAIM", ("NOTICE", "CLAIM")),
        "NOTICE · QUESTION · **RELEASE**": ("NOTICE · QUESTION · RELEASE", ("NOTICE", "QUESTION", "RELEASE")),
        "SIGN-OFF · HANDOFF": ("SIGN-OFF · HANDOFF", ("SIGN-OFF", "HANDOFF")),
    }
    _head, msgs = rot.split_board(board(*[msg(i + 1, "a (x)", k) for i, k in enumerate(shapes)]))
    for m, (display, kinds) in zip(msgs, shapes.values()):
        assert (m.kind, m.kinds) == (display, kinds)


def test_a_kind_after_the_first_one_still_reads_on_its_own():
    # A qualifier is not a kind: "Madden PC" and "(no fix from me)" name the work, and the bold is not a word.
    _head, msgs = rot.split_board(board(
        msg(1, "a (x)", "NOTICE · CLAIM · Madden PC (queued third)"),
        msg(2, "a (x)", "NOTICE / HANDOFF / SIGN-OFF (no fix from me)"),
        msg(3, "a (x)", "NOTICE · **CLAIM · Re:** M-0001 (my spawn)"),
    ))
    assert [m.kinds for m in msgs] == [
        ("NOTICE", "CLAIM", "MADDEN PC"),
        ("NOTICE", "HANDOFF", "SIGN-OFF"),
        ("NOTICE", "CLAIM"),
    ]


def test_a_claim_behind_another_kind_is_still_a_live_claim(tmp_path):
    # Both messages used to read as a bare NOTICE, so the claim and the handoff were archived while still live.
    text = board(
        msg(1, "a (x)", "NOTICE · CLAIM", "files: f.py"),
        msg(2, "b (y)", "SIGN-OFF · HANDOFF", "the rest is on `c`"),
        msg(3, "z (z)", "NOTICE"),
    )
    live, archived = run(tmp_path, text, "--apply", "--keep-last", "1")
    assert nums(live) == ["M-0001", "M-0002", "M-0003"]
    assert archived == ""


def test_a_sign_off_behind_another_kind_still_closes_a_claim(tmp_path):
    # ...and "NOTICE · SIGN-OFF" closes the label's own claim, which the old parser read as a NOTICE that did not.
    # The claim is a plain CLAIM so the test fails on the old parser: it kept M-0001, and the claim in a
    # "NOTICE · CLAIM" first message could not tell this case from the old parser's blind spot (audit N2, M-1189).
    text = board(
        msg(1, "a (x)", "CLAIM", "files: f.py"),
        msg(2, "a (x)", "NOTICE · SIGN-OFF", "claims released"),
        msg(3, "z (z)", "NOTICE"),
    )
    live, _archived = run(tmp_path, text, "--apply", "--keep-last", "1")
    assert nums(live) == ["M-0003"]


def test_a_handover_is_a_handoff(tmp_path):
    # The board has written a hand-off as HANDOVER three times (M-0326, M-0399, M-1011) and every one is the
    # HANDOFF the header defines. parse_kinds normalises it, once, so rotation and the sign-off hint agree.
    assert rot.parse_kinds("NOTICE · HANDOVER (fix tickets)") == ("NOTICE · HANDOVER (fix tickets)",
                                                                  ("NOTICE", "HANDOFF"))
    text = board(
        msg(1, "a (x)", "NOTICE / HANDOVER", "the rest is on b"),       # nobody cites it: stays open as a HANDOFF
        msg(2, "b (y)", "NOTICE / HANDOVER (fix tickets)"),             # cited by M-0003: moves, like a HANDOFF
        msg(3, "c (z)", "ANSWER · **Re:** M-0002"),
        msg(4, "z (z)", "NOTICE"),
    )
    live, archived = run(tmp_path, text, "--apply", "--keep-last", "1")
    assert nums(live) == ["M-0001", "M-0004"]
    assert nums(archived) == ["M-0002", "M-0003"]


def test_a_messages_own_sign_off_closes_its_own_claim(tmp_path):
    # M-0862: "**Kind:** NOTICE / SIGN-OFF / CLAIM", body "Claims RELEASED". By the header a SIGN-OFF is the
    # declaration that the session holds nothing, so the claim in the same message cannot still be live; only a
    # later message released a claim before, so rotation kept this one forever while signoff called it signed off.
    text = board(
        msg(1, "a (x)", "NOTICE / SIGN-OFF / CLAIM", "Claims RELEASED. Nothing staged."),
        msg(2, "z (z)", "NOTICE"),
    )
    live, archived = run(tmp_path, text, "--apply", "--keep-last", "1")
    assert nums(live) == ["M-0002"]
    assert nums(archived) == ["M-0001"]


def test_a_reference_after_a_multi_kind_header_stays_out_of_the_kinds():
    # "**Kind:** NOTICE · CLAIM · **Re:** M-0001 (CLAIM)" must not read the Re: text or its "(CLAIM)" as kinds.
    _head, msgs = rot.split_board(board(msg(1, "a (x)", "NOTICE / RELEASE · **Re:** M-0000 (CLAIM)")))
    assert (msgs[0].kind, msgs[0].kinds, msgs[0].refs) == ("NOTICE / RELEASE", ("NOTICE", "RELEASE"), {"M-0000"})


def stamped(num, sender, kind, stamp, body="", to="all"):
    return f"## M-{num:04d} · {stamp} · from: {sender} · to: {to}\n**Kind:** {kind} · **Re:** —\n{body}\n\n"


def hours_ago(hours):
    return (datetime.now() - timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M EST")


def test_an_orchestrators_release_drops_a_stale_claim(tmp_path):
    # JR, 2026-11-17: the header says "only the owner or the orchestrator releases a claim", but only the owner's
    # release was honoured, so a dead session's claim stayed on the board for ever (the ~84-message floor).
    text = board(
        stamped(1, "deepseek-v4.1-flash (builder-9)", "CLAIM", hours_ago(30), "files: f.py"),
        stamped(2, "deepseek-v4.1-flash (orchestrator-4)", "RELEASE", hours_ago(1),
                "M-0001 released: that session died in the restart, nothing is held."),
        stamped(3, "x (y)", "NOTICE", hours_ago(0.5)),
    )
    live, archived = run(tmp_path, text, "--apply", "--keep-last", "1")
    assert nums(live) == ["M-0003"]
    assert nums(archived) == ["M-0001", "M-0002"]


def test_an_orchestrators_release_keeps_a_claim_its_owner_still_works_from(tmp_path):
    text = board(
        stamped(1, "deepseek-v4.1-flash (builder-9)", "CLAIM", hours_ago(30), "files: f.py"),
        stamped(2, "deepseek-v4.1-flash (builder-9)", "NOTICE", hours_ago(2), "still on it"),
        stamped(3, "deepseek-v4.1-flash (orchestrator-4)", "RELEASE", hours_ago(1), "released M-0001"),
        stamped(4, "x (y)", "NOTICE", hours_ago(0.5)),
    )
    live, _ = run(tmp_path, text, "--apply", "--keep-last", "1")
    assert nums(live) == ["M-0001", "M-0004"]


def test_an_orchestrators_release_keeps_a_claim_younger_than_the_stale_window(tmp_path):
    text = board(
        stamped(1, "deepseek-v4.1-flash (builder-9)", "CLAIM", hours_ago(2), "files: f.py"),
        stamped(2, "deepseek-v4.1-flash (orchestrator-4)", "RELEASE", hours_ago(1), "released M-0001"),
        stamped(3, "x (y)", "NOTICE", hours_ago(0.5)),
    )
    live, _ = run(tmp_path, text, "--apply", "--keep-last", "1")
    assert nums(live) == ["M-0001", "M-0003"]


def test_only_an_orchestrator_can_release_another_labels_claim(tmp_path):
    # A builder releasing a claim it did not take must not clear it, however old the claim is.
    text = board(
        stamped(1, "deepseek-v4.1-flash (builder-9)", "CLAIM", hours_ago(30), "files: f.py"),
        stamped(2, "deepseek-v4.1-flash (builder-3)", "RELEASE", hours_ago(1), "released M-0001"),
        stamped(3, "x (y)", "NOTICE", hours_ago(0.5)),
    )
    live, _ = run(tmp_path, text, "--apply", "--keep-last", "1")
    assert nums(live) == ["M-0001", "M-0003"]


def test_an_unreadable_stamp_proves_no_staleness(tmp_path):
    # The board has "${NOW}" (an unexpanded heredoc) and "2026-11-11 08:0?" stamps; neither is evidence of age.
    text = board(
        stamped(1, "deepseek-v4.1-flash (builder-9)", "CLAIM", "${NOW}", "files: f.py"),
        stamped(2, "deepseek-v4.1-flash (orchestrator-4)", "RELEASE", hours_ago(1), "released M-0001"),
        stamped(3, "x (y)", "NOTICE", hours_ago(0.5)),
    )
    live, _ = run(tmp_path, text, "--apply", "--keep-last", "1")
    assert nums(live) == ["M-0001", "M-0003"]


def test_an_orchestrators_release_clears_every_claim_of_a_label_that_died(tmp_path):
    # A label that dies after several claims leaves every one dead. Silence is the last 24 h, not "since this
    # exact claim": a per-claim rule stranded the older ones for ever (simulated on the live board 2026-11-17).
    text = board(
        stamped(1, "deepseek-v4.1-flash (builder-9)", "CLAIM", hours_ago(70), "files: f.py"),
        stamped(2, "deepseek-v4.1-flash (builder-9)", "CLAIM", hours_ago(40), "files: g.py"),
        stamped(3, "deepseek-v4.1-flash (orchestrator-4)", "RELEASE", hours_ago(1), "released M-0001 M-0002"),
        stamped(4, "x (y)", "NOTICE", hours_ago(0.5)),
    )
    live, archived = run(tmp_path, text, "--apply", "--keep-last", "1")
    assert nums(live) == ["M-0004"]
    assert nums(archived) == ["M-0001", "M-0002", "M-0003"]


# --- Phase 0 (AGENT_COORDINATION_V2 §2.1 item 4): label-level closure, the reaper, the lock, five digits -----------

def test_a_model_variant_switch_on_one_label_closes_its_claim(tmp_path):
    # S4: `aster-multiseat` ran high then medium (and `audit` switched models twice). A CLAIM is held by the
    # `(label)`, not by the model id, so the session's own later SIGN-OFF releases it.
    text = board(
        stamped(1, "gemini-4-hydrogen-high (aster-multiseat)", "CLAIM", hours_ago(30), "files: f.py"),
        stamped(2, "gemini-4-hydrogen-medium (aster-multiseat)", "SIGN-OFF", hours_ago(1), "same session, new variant"),
        stamped(3, "x (y)", "NOTICE", hours_ago(0.5)),
    )
    live, archived = run(tmp_path, text, "--apply", "--keep-last", "1")
    assert nums(live) == ["M-0003"]
    assert nums(archived) == ["M-0001", "M-0002"]


def test_another_label_on_a_new_model_still_does_not_release_a_claim(tmp_path):
    # The bare-label rule must not blur two different labels that happen to run the same model.
    text = board(
        stamped(1, "deepseek-v4.1-flash (builder-9)", "CLAIM", hours_ago(30), "files: f.py"),
        stamped(2, "deepseek-v4.1-flash (builder-10)", "SIGN-OFF", hours_ago(1), "not my claim"),
        stamped(3, "x (y)", "NOTICE", hours_ago(0.5)),
    )
    live, _ = run(tmp_path, text, "--apply", "--keep-last", "1")
    assert nums(live) == ["M-0001", "M-0003"]


def test_an_authors_sign_off_closes_its_own_uncited_question(tmp_path):
    # S4: builder-98 left uncited QUESTIONs behind; the author declaring "I am done" closes them.
    text = board(
        stamped(1, "deepseek-v4.1-flash (builder-98)", "QUESTION", hours_ago(6), "is this right?"),
        stamped(2, "deepseek-v4.1-flash (builder-98)", "SIGN-OFF", hours_ago(1), "handing over"),
        stamped(3, "x (y)", "NOTICE", hours_ago(0.5)),
    )
    live, archived = run(tmp_path, text, "--apply", "--keep-last", "1")
    assert nums(live) == ["M-0003"]
    assert nums(archived) == ["M-0001", "M-0002"]


def test_the_reaper_releases_only_old_silent_items_and_honours_keep(tmp_path):
    text = board(
        stamped(1, "deepseek-v4.1-flash (builder-old)", "CLAIM", hours_ago(30), "files: f.py"),
        stamped(2, "deepseek-v4.1-flash (builder-old)", "CLAIM", hours_ago(28), "files: g.py"),
        stamped(3, "deepseek-v4.1-flash (pc-runner)", "CLAIM", hours_ago(2), "files: h.py"),   # recent
        stamped(4, "deepseek-v4.1-flash (builder-old)", "CLAIM", hours_ago(30), "files: i.py"),  # --keep
        stamped(5, "x (y)", "NOTICE", hours_ago(0.5)),
    )
    live, archived = run(tmp_path, text, "--apply", "--keep-last", "1",
                         "--reap-stale-hours", "24", "--keep", "M-0004")
    assert nums(live) == ["M-0003", "M-0004", "M-0005"]
    assert nums(archived) == ["M-0001", "M-0002"]


def test_the_reaper_is_opt_in_and_the_ordinary_rule_keeps_them(tmp_path):
    text = board(
        stamped(1, "deepseek-v4.1-flash (builder-old)", "CLAIM", hours_ago(30), "files: f.py"),
        stamped(2, "x (y)", "NOTICE", hours_ago(0.5)),
    )
    live, _ = run(tmp_path, text, "--apply", "--keep-last", "1")
    assert nums(live) == ["M-0001", "M-0002"]


def test_the_reaper_protects_an_unreadable_stamp_unless_asked(tmp_path):
    text = board(
        stamped(1, "deepseek-v4.1-flash (builder-9)", "CLAIM", "${NOW}", "files: f.py"),
        stamped(2, "x (y)", "NOTICE", hours_ago(0.5)),
    )
    live, _ = run(tmp_path, text, "--apply", "--keep-last", "1", "--reap-stale-hours", "24")
    assert nums(live) == ["M-0001", "M-0002"]


def test_reap_unreadable_releases_an_unreadable_stamp(tmp_path):
    text = board(
        stamped(1, "deepseek-v4.1-flash (builder-9)", "CLAIM", "${NOW}", "files: f.py"),
        stamped(2, "x (y)", "NOTICE", hours_ago(0.5)),
    )
    live, _ = run(tmp_path, text, "--apply", "--keep-last", "1",
                  "--reap-stale-hours", "24", "--reap-unreadable")
    assert nums(live) == ["M-0002"]


def test_five_digit_numbers_parse_rotate_and_expand_ranges(tmp_path):
    text = board(
        msg(10000, "a (x)", "HANDOFF"),
        msg(10001, "a (x)", "HANDOFF"),
        msg(10002, "b (y)", "NOTICE", "**Re:** M-10000 … M-10001"),
        msg(10003, "z (z)", "NOTICE"),
    )
    assert [m.num for m in rot.split_board(text)[1]] == ["M-10000", "M-10001", "M-10002", "M-10003"]
    assert rot.split_board(text)[1][2].refs == {"M-10000", "M-10001"}
    live, archived = run(tmp_path, text, "--apply", "--keep-last", "1")
    assert nums(live) == ["M-10003"]
    assert nums(archived) == ["M-10000", "M-10001", "M-10002"]


def test_a_dry_run_takes_no_lock_but_apply_does(tmp_path):
    b = tmp_path / "board.md"
    b.write_text(board(msg(1, "a (x)", "NOTICE"), msg(2, "a (x)", "NOTICE")))
    arch = tmp_path / "arch"
    rot.main(["--board", str(b), "--archive-dir", str(arch), "--keep-last", "1"])
    assert not (tmp_path / "board.md.lock").exists()
    rot.main(["--board", str(b), "--archive-dir", str(arch), "--apply", "--keep-last", "1"])
    assert (tmp_path / "board.md.lock").exists()


def test_rotation_gives_up_when_the_posts_lock_is_held(tmp_path):
    b = tmp_path / "board.md"
    b.write_text(board(msg(1, "a (x)", "NOTICE"), msg(2, "a (x)", "NOTICE")))
    with open(str(b) + ".lock", "a+", encoding="utf-8") as held:
        fcntl.flock(held.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            with pytest.raises(SystemExit):
                rot.main(["--board", str(b), "--archive-dir", str(tmp_path / "arch"), "--apply",
                          "--keep-last", "1", "--lock-timeout", "0.1"])
        finally:
            fcntl.flock(held.fileno(), fcntl.LOCK_UN)
    assert nums(b.read_text()) == ["M-0001", "M-0002"]      # nothing was moved


def test_concurrent_posts_and_rotations_lose_no_message(tmp_path):
    # S4: rotate never took the lock post.py takes, so a post could land in the file being replaced. With the lock,
    # 40 posts from 8 writers and 4 rotations archive every message exactly once, none duplicated and none lost.
    b = tmp_path / "board.md"
    b.write_text(HEADER)
    arch = tmp_path / "arch"
    failures = []

    def writer(worker):
        for n in range(5):
            try:
                post_tool.post(str(b), kind="NOTICE", to="all", re_line=None,
                               body=f"worker {worker} message {n}", label=f"w-{worker}",
                               model="deepseek-v4.1-flash", lock_timeout=30)
            except Exception as exc:                        # pragma: no cover - the assertion reports it
                failures.append(exc)

    threads = [threading.Thread(target=writer, args=(w,)) for w in range(8)]
    for thread in threads:
        thread.start()
    for _ in range(4):
        rot.main(["--board", str(b), "--archive-dir", str(arch), "--apply", "--keep-last", "1"])
        time.sleep(0.01)
    for thread in threads:
        thread.join(timeout=60)

    assert failures == []
    archived = "".join(p.read_text() for p in arch.glob("*.md")) if arch.exists() else ""
    found = sorted(nums(b.read_text()) + nums(archived))
    assert found == [f"M-{n:04d}" for n in range(1, 41)]


# --- audit-c1 M-2645 F1: a label can be shared across models, so closure needs the model family too --------------

def test_another_model_under_the_same_label_does_not_release_a_claim(tmp_path):
    # `audit` ran claude then gemini, `audit-c1` claude then gemini, `builder-10..12` several models. A SIGN-OFF
    # from another family is another session; only a variant switch (`-high` -> `-medium`) is the same one.
    text = board(
        stamped(1, "claude-opus-5-5 (audit-2)", "CLAIM", hours_ago(30), "files: f.py"),
        stamped(2, "gpt-6.2-sol (audit-2)", "SIGN-OFF", hours_ago(1), "a different model on the same label"),
        stamped(3, "x (y)", "NOTICE", hours_ago(0.5)),
    )
    live, _ = run(tmp_path, text, "--apply", "--keep-last", "1")
    assert nums(live) == ["M-0001", "M-0003"]


def test_another_model_under_the_same_label_does_not_close_a_question(tmp_path):
    text = board(
        stamped(1, "claude-opus-5-5 (audit-2)", "QUESTION", hours_ago(6), "is this right?"),
        stamped(2, "gemini-4-hydrogen-high (audit-2)", "SIGN-OFF", hours_ago(1), "a different model, same label"),
        stamped(3, "x (y)", "NOTICE", hours_ago(0.5)),
    )
    live, _ = run(tmp_path, text, "--apply", "--keep-last", "1")
    assert nums(live) == ["M-0001", "M-0003"]


def test_a_release_still_closes_a_claim_across_a_model_variant_switch(tmp_path):
    # The D5/aster shape: same label, same family, one variant to another, an explicit RELEASE citing the claim.
    text = board(
        stamped(1, "gemini-4-hydrogen-high (aster-multiseat)", "CLAIM", hours_ago(30), "files: f.py"),
        stamped(2, "gemini-4-hydrogen-medium (aster-multiseat)", "RELEASE", hours_ago(1), "**Re:** M-0001"),
        stamped(3, "x (y)", "NOTICE", hours_ago(0.5)),
    )
    live, archived = run(tmp_path, text, "--apply", "--keep-last", "1")
    assert nums(live) == ["M-0003"]
    assert nums(archived) == ["M-0001", "M-0002"]


def test_a_helium_variant_switch_is_the_same_session(tmp_path):
    """JR 2026-12-18 (D58): gemini-helium-high and gemini-helium-medium on one label are one session."""
    assert rot.sender_family("gemini-helium-high (aster-multiseat)") == (
        "aster-multiseat", "gemini-helium")
    assert rot.sender_family("gemini-helium-medium (aster-multiseat)") == (
        "aster-multiseat", "gemini-helium")
    text = board(
        stamped(1, "gemini-helium-high (helium-work)", "CLAIM", hours_ago(30), "files: f.py"),
        stamped(2, "gemini-helium-medium (helium-work)", "RELEASE", hours_ago(1), "**Re:** M-0001"),
        stamped(3, "x (y)", "NOTICE", hours_ago(0.5)),
    )
    live, archived = run(tmp_path, text, "--apply", "--keep-last", "1")
    assert nums(live) == ["M-0003"]
    assert nums(archived) == ["M-0001", "M-0002"]


def test_iso_utc_timestamps_age_stale_claims_on_rotation(tmp_path):
    """L2 (audit-c1 M-2781): `message_time()` parses ISO UTC stamps (`Z` and `+00:00`) from `mu_coord`."""
    from datetime import timezone

    def utc_ago(hours, fmt="%Y-%m-%dT%H:%M:%SZ"):
        return (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime(fmt)

    text = board(
        stamped(1, "deepseek-v4.1-flash (builder-9)", "CLAIM", utc_ago(30), "files: stale.py"),
        stamped(2, "deepseek-v4.1-flash (orchestrator-4)", "RELEASE", utc_ago(1, "%Y-%m-%dT%H:%M:%S+00:00"),
                "M-0001 released."),
        stamped(3, "deepseek-v4.1-flash (builder-10)", "CLAIM", utc_ago(2), "files: fresh.py"),
        stamped(4, "deepseek-v4.1-flash (orchestrator-4)", "RELEASE", utc_ago(1), "M-0003 released early."),
        stamped(5, "x (y)", "NOTICE", utc_ago(0.5)),
    )
    live, archived = run(tmp_path, text, "--apply", "--keep-last", "1")
    assert nums(live) == ["M-0003", "M-0005"]
    assert nums(archived) == ["M-0001", "M-0002", "M-0004"]
