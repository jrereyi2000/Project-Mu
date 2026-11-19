"""Tests for tools/commit_paths.py on throwaway git repos.

The incident these pin: `git commit --only <path>` commits the working-tree version of the
whole file, so when two sessions edit different hunks of one shared file the first commit
sweeps the other's hunks -- `7773aec9` swept `builder-46`'s spec hunks, `057715c1` swept
`builder-26`'s. The helper here must land only the claimed hunk and leave the rest dirty.
"""
import json
import os
import subprocess

import pytest

import tools.commit_paths as cp

MESSAGE = "fix(spec): my row\n\nModel: deepseek-v4.1-flash\n"


def sh(repo, *args, check=True):
    proc = subprocess.run(
        ["git", *args], cwd=str(repo), check=False, capture_output=True, text=True
    )
    if check and proc.returncode != 0:
        raise AssertionError("git %s failed: %s" % (" ".join(args), proc.stderr))
    return proc


def out(repo, *args):
    return sh(repo, *args).stdout.strip()


def write(path, lines):
    path.write_text("".join(lines))


def numbered(count=40, prefix="line"):
    return ["%s %02d\n" % (prefix, i) for i in range(1, count + 1)]


@pytest.fixture
def repo(tmp_path, monkeypatch):
    for key in list(os.environ):
        if key.startswith("GIT_"):
            monkeypatch.delenv(key)
    root = tmp_path / "repo"
    root.mkdir()
    sh(root, "init", "-q", "-b", "main")
    sh(root, "config", "user.email", "t@example.com")
    sh(root, "config", "user.name", "t")
    write(root / "f.txt", numbered())
    sh(root, "add", ".")
    sh(root, "commit", "-q", "-m", "base")
    monkeypatch.chdir(root)
    return root


def two_sessions_one_file(repo):
    """Session A edits line 5, session B edits line 25, both uncommitted."""
    lines = numbered()
    lines[4] = "MINE A\n"
    lines[24] = "THEIRS B\n"
    write(repo / "f.txt", lines)


def commit_message(tmp_path, text=MESSAGE):
    path = tmp_path / "message.txt"
    path.write_text(text)
    return str(path)


# ------------------------------------------------------------------ the acceptance case


def test_only_my_hunk_lands_and_the_other_session_stays_dirty(repo, tmp_path):
    two_sessions_one_file(repo)
    base = out(repo, "rev-parse", "HEAD")

    code = cp.main(["--paths", "f.txt", "--include-range", "f.txt:5-5",
                    "--message-file", commit_message(tmp_path)])

    assert code == 0
    assert out(repo, "rev-parse", "HEAD") != base
    assert out(repo, "rev-parse", "HEAD^") == base

    # the commit carries my hunk and only my hunk
    committed = sh(repo, "show", "--format=", "--unified=0", "HEAD").stdout
    assert "+MINE A" in committed
    assert "THEIRS B" not in committed
    assert "line 25" not in committed

    # the working tree still holds both edits, and the other session's hunk is still dirty
    assert (repo / "f.txt").read_text().splitlines()[4] == "MINE A"
    assert (repo / "f.txt").read_text().splitlines()[24] == "THEIRS B"
    remaining = sh(repo, "diff", "--unified=0").stdout
    assert "+THEIRS B" in remaining
    assert "+MINE A" not in remaining
    assert out(repo, "diff", "--cached", "--name-only") == ""


def test_the_commit_touches_only_its_own_path(repo, tmp_path):
    two_sessions_one_file(repo)
    (repo / "notes.txt").write_text("someone else's new file\n")
    (repo / "other.txt").write_text("staged by another session\n")
    sh(repo, "add", "other.txt")

    assert cp.main(["--paths", "f.txt", "--include-range", "f.txt:5-5",
                    "--message-file", commit_message(tmp_path)]) == 0

    touched = out(repo, "show", "--format=", "--name-only", "HEAD").splitlines()
    assert touched == ["f.txt"]
    # another session's staged entry is neither committed nor cleared
    assert out(repo, "diff", "--cached", "--name-only") == "other.txt"
    # ... and its untracked file is untouched
    assert (repo / "notes.txt").exists()
    assert sh(repo, "ls-files", "--error-unmatch", "notes.txt", check=False).returncode != 0


def test_paths_alone_claim_every_hunk_in_that_file(repo, tmp_path):
    two_sessions_one_file(repo)
    assert cp.main(["--paths", "f.txt", "--message-file", commit_message(tmp_path)]) == 0
    committed = sh(repo, "show", "--format=", "--unified=0", "HEAD").stdout
    assert "+MINE A" in committed and "+THEIRS B" in committed
    assert out(repo, "diff", "--name-only") == ""


def test_a_new_file_is_committed_whole_and_leaves_a_clean_status(repo, tmp_path):
    (repo / "new.py").write_text("one\ntwo\n")
    assert cp.main(["--paths", "new.py", "--message-file", commit_message(tmp_path)]) == 0
    assert out(repo, "show", "--format=", "--name-only", "HEAD") == "new.py"
    assert out(repo, "status", "--porcelain") == ""
    assert out(repo, "diff", "--cached", "--name-only") == ""


def test_two_ranges_claim_two_hunks_of_one_file(repo, tmp_path):
    lines = numbered()
    lines[1] = "A\n"
    lines[9] = "B\n"
    lines[29] = "C\n"
    write(repo / "f.txt", lines)
    assert cp.main(["--paths", "f.txt",
                    "--include-range", "f.txt:2-2",
                    "--include-range", "f.txt:10-10",
                    "--message-file", commit_message(tmp_path)]) == 0
    committed = sh(repo, "show", "--format=", "--unified=0", "HEAD").stdout
    assert "+A" in committed and "+B" in committed and "+C" not in committed
    assert "+C" in sh(repo, "diff", "--unified=0").stdout


# ------------------------------------------------------------------ refusals


def test_a_range_that_straddles_a_hunk_is_refused(repo, tmp_path):
    lines = numbered(10)
    lines[2:5] = ["X1\n", "X2\n", "X3\n"]
    write(repo / "f.txt", lines)
    base = out(repo, "rev-parse", "HEAD")

    code = cp.main(["--paths", "f.txt", "--include-range", "f.txt:2-3",
                    "--message-file", commit_message(tmp_path)])

    assert code == 1
    assert out(repo, "rev-parse", "HEAD") == base
    assert out(repo, "diff", "--cached", "--name-only") == ""


def test_a_range_with_no_changed_line_is_refused(repo, tmp_path):
    two_sessions_one_file(repo)
    base = out(repo, "rev-parse", "HEAD")
    assert cp.main(["--paths", "f.txt", "--include-range", "f.txt:1-2",
                    "--message-file", commit_message(tmp_path)]) == 1
    assert out(repo, "rev-parse", "HEAD") == base


def test_a_hunk_that_does_not_match_head_is_refused(repo, tmp_path):
    """A claim whose removed lines are not HEAD's lines at that position is not applied."""
    two_sessions_one_file(repo)
    plan = cp.plan_paths(cp.build_parser().parse_args(["--paths", "f.txt"]))[0]
    stale = cp.Hunk(old_start=5, old_count=1, new_start=5, new_count=1,
                    removed=[b"line 99"], added=[b"MINE A"])
    plan.hunks = [(1, stale)]
    with pytest.raises(cp.Refused) as error:
        cp.splice("f.txt", plan)
    assert "does not apply cleanly to HEAD" in str(error.value)


def test_a_message_without_the_model_trailer_is_refused(repo, tmp_path):
    two_sessions_one_file(repo)
    base = out(repo, "rev-parse", "HEAD")
    code = cp.main(["--paths", "f.txt", "--include-range", "f.txt:5-5",
                    "--message-file", commit_message(tmp_path, "fix(spec): no trailer\n")])
    assert code == 1
    assert out(repo, "rev-parse", "HEAD") == base
    # ... and --allow-missing-trailer lets it through for a non-project commit
    assert cp.main(["--paths", "f.txt", "--include-range", "f.txt:5-5",
                    "--message-file", commit_message(tmp_path, "x\n"),
                    "--allow-missing-trailer"]) == 0


def test_a_binary_file_is_refused(repo, tmp_path):
    (repo / "blob.bin").write_bytes(b"\x00\x01\x02")
    sh(repo, "add", "blob.bin")
    sh(repo, "commit", "-q", "-m", "binary")
    (repo / "blob.bin").write_bytes(b"\x00\x01\x03")
    base = out(repo, "rev-parse", "HEAD")
    assert cp.main(["--paths", "blob.bin", "--message-file", commit_message(tmp_path)]) == 1
    assert out(repo, "rev-parse", "HEAD") == base


def test_an_ambient_git_index_file_is_refused(repo, tmp_path, monkeypatch):
    two_sessions_one_file(repo)
    monkeypatch.setenv("GIT_INDEX_FILE", str(tmp_path / "someone_elses_index"))
    base = out(repo, "rev-parse", "HEAD")
    assert cp.main(["--paths", "f.txt", "--message-file", commit_message(tmp_path)]) == 1
    assert out(repo, "rev-parse", "HEAD") == base


def test_a_commit_that_lands_mid_build_is_not_reverted(repo, tmp_path, monkeypatch):
    """Another session committing between the read and the move must not lose its commit."""
    two_sessions_one_file(repo)
    real = cp.build_and_move
    state = {"raced": False}

    def racing(plans, message, before):
        if not state["raced"]:
            state["raced"] = True
            (repo / "theirs.txt").write_text("another session's commit\n")
            sh(repo, "add", "theirs.txt")
            sh(repo, "commit", "-q", "-m", "another session")
            return None  # the branch moved, exactly as update-ref's compare-and-swap says
        return real(plans, message, before)

    monkeypatch.setattr(cp, "build_and_move", racing)
    assert cp.main(["--paths", "f.txt", "--include-range", "f.txt:5-5",
                    "--message-file", commit_message(tmp_path)]) == 0
    assert state["raced"]
    assert out(repo, "ls-tree", "--name-only", "HEAD", "theirs.txt") == "theirs.txt"
    assert "+MINE A" in sh(repo, "show", "--format=", "HEAD").stdout
    assert "+MINE A" not in sh(repo, "show", "--format=", "HEAD^").stdout


# ------------------------------------------------------------------ deletions and moves


def test_a_deleted_file_is_committed_as_a_deletion_not_an_empty_file(repo, tmp_path):
    """H1: a tracked path gone from disk used to commit an empty blob over it, exit 0."""
    (repo / "f.txt").unlink()
    base = out(repo, "rev-parse", "HEAD")

    assert cp.main(["--paths", "f.txt", "--message-file", commit_message(tmp_path)]) == 0

    sha = out(repo, "rev-parse", "HEAD")
    assert sha != base
    assert sh(repo, "cat-file", "-e", "HEAD:f.txt", check=False).returncode != 0
    assert out(repo, "show", "--format=", "--name-status", "HEAD").split() == ["D", "f.txt"]
    # the deletion is a deletion, not a zero-byte file
    numstat = out(repo, "show", "--format=", "--numstat", "HEAD")
    assert numstat.split("\t")[0] == "0" and numstat.split("\t")[1] == "40"
    # the real index was refreshed too, so nothing reads as a staged revert afterwards
    assert out(repo, "status", "--porcelain") == ""
    assert out(repo, "diff", "--cached", "--name-only") == ""
    # and --check reads the receipt's deletion claim
    receipt = json.loads((repo / ".git" / "mu_commit_paths" / ("%s.json" % sha)).read_text())
    assert receipt["paths"]["f.txt"]["deleted"] is True
    assert cp.main(["--check", sha]) == 0


def test_git_mv_commits_both_halves(repo, tmp_path):
    """H1: `git mv` used to commit an empty old path plus the new file."""
    sh(repo, "mv", "f.txt", "g.txt")

    assert cp.main(["--paths", "f.txt", "g.txt", "--message-file", commit_message(tmp_path)]) == 0

    status = out(repo, "show", "--format=", "--name-status", "HEAD").splitlines()
    # one commit carries both halves; git may render the pair as a rename (R100) or as D + A,
    # and either is the deletion + add this helper built
    assert len(status) == 1 and "g.txt" in status[0]
    assert sh(repo, "cat-file", "-e", "HEAD:f.txt", check=False).returncode != 0
    assert out(repo, "show", "HEAD:g.txt") == out(repo, "show", "HEAD^:f.txt")
    assert out(repo, "status", "--porcelain") == ""
    assert out(repo, "diff", "--cached", "--name-only") == ""


def test_a_range_on_a_path_missing_from_disk_is_refused(repo, tmp_path, capsys):
    """N2: `rm PROJECT_SPEC.md` plus `--include-range` used to delete the whole spec, exit 0.

    A range names lines of a file you are looking at. When the file is not there the range cannot
    be what you meant, and the old fallback -- claim the whole file as a deletion -- takes the
    spec out of HEAD. Every session runs this shape when a file is briefly missing."""
    write(repo / "PROJECT_SPEC.md", numbered(40, "spec row"))
    sh(repo, "add", "PROJECT_SPEC.md")
    sh(repo, "commit", "-q", "-m", "spec")
    base = out(repo, "rev-parse", "HEAD")
    (repo / "PROJECT_SPEC.md").unlink()

    code = cp.main(["--paths", "PROJECT_SPEC.md",
                    "--include-range", "PROJECT_SPEC.md:3-4",
                    "--message-file", commit_message(tmp_path)])

    assert code == 1
    assert out(repo, "rev-parse", "HEAD") == base
    assert out(repo, "show", "HEAD:PROJECT_SPEC.md").splitlines()[2:4] == ["spec row 03", "spec row 04"]
    assert "nothing was committed" in capsys.readouterr().err
    # a deletion is still committable -- it just has to be named without a range
    assert cp.main(["--paths", "PROJECT_SPEC.md",
                    "--message-file", commit_message(tmp_path)]) == 0
    assert sh(repo, "cat-file", "-e", "HEAD:PROJECT_SPEC.md", check=False).returncode != 0


def test_git_mv_with_an_edit_leaves_no_staged_revert(repo, tmp_path):
    """N3: the routine plan move -- `git mv` then an edit -- left the pre-edit blob staged.

    The destination is new to HEAD, so the index holds the `git mv` source's blob. The old code
    saw "already in the index" and left it: `git status` showed `MM` and the next bare
    `git commit` by any session landed a revert of the edit."""
    write(repo / "PROJECT_SPEC.md", numbered(40, "spec row"))
    (repo / "docs" / "not_started").mkdir(parents=True)
    (repo / "docs" / "in_progress").mkdir(parents=True)
    write(repo / "docs" / "not_started" / "P.md", numbered(10))
    sh(repo, "add", ".")
    sh(repo, "commit", "-q", "-m", "base with a plan")
    sh(repo, "mv", "docs/not_started/P.md", "docs/in_progress/P.md")
    with open(repo / "docs" / "in_progress" / "P.md", "a") as handle:
        handle.write("status: in progress\n")
    # another session's hunk in the shared file, and mine, which the claim narrows to
    lines = numbered(40, "spec row")
    lines[2] = "THEIRS\n"
    lines[17] = "MINE\n"
    write(repo / "PROJECT_SPEC.md", lines)

    code = cp.main(["--paths", "docs/not_started/P.md", "docs/in_progress/P.md",
                    "PROJECT_SPEC.md", "--include-range", "PROJECT_SPEC.md:18-18",
                    "--message-file", commit_message(tmp_path)])

    assert code == 0
    assert out(repo, "diff", "--cached", "--name-only") == ""
    # only the other session's spec hunk is left, as an unstaged change (`out()` strips the flag)
    assert sh(repo, "status", "--porcelain").stdout.strip("\n") == " M PROJECT_SPEC.md"
    # the move and its edit both landed
    assert sh(repo, "show", "HEAD:docs/in_progress/P.md").stdout.endswith("status: in progress\n")
    assert sh(repo, "cat-file", "-e", "HEAD:docs/not_started/P.md", check=False).returncode != 0
    # a bare commit by any session now lands the other session's hunt, not a revert of mine
    sh(repo, "commit", "-qam", "plain commit", "-a")
    assert sh(repo, "show", "HEAD:docs/in_progress/P.md").stdout.endswith("status: in progress\n")


def test_an_index_lock_after_the_commit_lands_is_not_reported_as_nothing(repo, tmp_path, capsys):
    """H3: an `index.lock` after the branch moved printed "nothing was committed." over a commit
    that had landed, left the real index staging a revert of it, and the next run (which could no
    longer commit anything new) left that revert for the next bare `git commit` to land.

    The commit has landed by the time the index is refreshed, so a failure there is a warning and
    exit 0, and a later run heals the stale entry."""
    write(repo / "f.txt", numbered(40))
    base = out(repo, "rev-parse", "HEAD")
    lines = numbered(40)
    lines[9] = "mine-1\n"
    write(repo / "f.txt", lines)
    hook = repo / ".git" / "hooks" / "post-commit"
    hook.write_text('#!/bin/sh\ntouch "$(git rev-parse --git-dir)/index.lock"\n')
    hook.chmod(0o755)

    code = cp.main(["--paths", "f.txt", "--include-range", "f.txt:10-10",
                    "--message-file", commit_message(tmp_path)])
    printed = capsys.readouterr()

    sha = out(repo, "rev-parse", "HEAD")
    assert code == 0
    assert sha != base                                            # it landed
    assert "committed %s" % sha in printed.out
    assert "nothing was committed" not in printed.err + printed.out
    assert "index" in printed.err.lower()                         # it says why the index is stale

    hook.unlink()
    (repo / ".git" / "index.lock").unlink()
    lines[29] = "mine-2\n"
    write(repo / "f.txt", lines)

    assert cp.main(["--paths", "f.txt", "--include-range", "f.txt:30-30",
                    "--message-file", commit_message(tmp_path)]) == 0
    # the first run's stale entry is healed, not left staging `-mine-1`
    assert "-mine-1" not in out(repo, "diff", "--cached", "-U0")
    assert out(repo, "diff", "--cached", "--name-only") == ""
    assert out(repo, "status", "--porcelain") == ""
    # so the next bare commit lands nothing at all, instead of reverting both hunks
    assert sh(repo, "commit", "-qam", "plain commit", check=False).returncode != 0
    assert out(repo, "show", "HEAD:f.txt").splitlines()[9] == "mine-1"
    assert out(repo, "show", "HEAD:f.txt").splitlines()[29] == "mine-2"


def test_the_plan_and_the_build_use_one_base(repo, tmp_path, monkeypatch):
    """H2: another session's commit between the plan and the build must not move my hunk.

    The race the auditor reproduced: the diff is read against the old HEAD, the other session
    then commits an insertion, and the claim's line numbers shift by one. The result must be a
    correct placement (rebuilt against the new base) or a refusal -- never a misplaced hunk."""
    lines = numbered(20)
    new = lines[:1] + ["THEIRS\n"] + lines[1:15] + ["MINE\n"] + lines[15:]
    write(repo / "f.txt", new)

    def other_commits():
        head = sh(repo, "show", "HEAD:f.txt").stdout.splitlines(True)
        blob = subprocess.run(
            ["git", "hash-object", "-w", "--stdin"], cwd=str(repo), check=True,
            input="".join(head[:1] + ["THEIRS\n"] + head[1:]),
            capture_output=True, text=True,
        ).stdout.strip()
        env = dict(os.environ, GIT_INDEX_FILE=str(repo / ".git" / "other_idx"))
        subprocess.run(["git", "read-tree", "HEAD"], cwd=str(repo), env=env, check=True,
                       capture_output=True)
        subprocess.run(["git", "update-index", "--cacheinfo", "100644,%s,f.txt" % blob],
                       cwd=str(repo), env=env, check=True, capture_output=True)
        tree = subprocess.run(["git", "write-tree"], cwd=str(repo), env=env, check=True,
                              capture_output=True, text=True).stdout.strip()
        c = subprocess.run(["git", "commit-tree", tree, "-p", "HEAD", "-m", "theirs"],
                           cwd=str(repo), check=True, capture_output=True, text=True).stdout.strip()
        sh(repo, "update-ref", "HEAD", c)

    real = cp.plan_paths
    state = {"n": 0}

    def racing(args):
        plans = real(args)
        state["n"] += 1
        if state["n"] == 1:
            other_commits()
        return plans

    monkeypatch.setattr(cp, "plan_paths", racing)
    code = cp.main(["--paths", "f.txt", "--include-range", "f.txt:17-17",
                    "--message-file", commit_message(tmp_path)])

    committed = out(repo, "show", "HEAD:f.txt").splitlines()
    assert committed.count("THEIRS") == 1, committed
    assert committed.count("MINE") == 1, committed
    if code == 0:
        # the rebuilt claim knows THEIRS is now HEAD's line 2: MINE follows line 15
        assert committed.index("MINE") == committed.index("line 15") + 1, committed
        assert state["n"] == 2                         # it re-read the diff and rebuilt
        # the real index here still holds the *other* session's older entry (it committed through
        # its own temp index), so the helper correctly leaves it alone rather than overwriting it
    else:
        assert code == 1
        assert "MINE" not in committed


# ------------------------------------------------------------------ check mode


def test_build_and_move_refuses_when_the_branch_moved_underneath(repo, tmp_path):
    """The compare-and-swap: a tree built on the old HEAD is never written over a newer one."""
    two_sessions_one_file(repo)
    before = out(repo, "rev-parse", "HEAD")
    plans = cp.plan_paths(cp.build_parser().parse_args(["--paths", "f.txt"]))
    (repo / "theirs.txt").write_text("x\n")
    sh(repo, "add", "theirs.txt")
    sh(repo, "commit", "-q", "-m", "another session")
    assert cp.build_and_move(plans, MESSAGE, before) is None
    assert out(repo, "show", "--format=", "--name-only", "HEAD") == "theirs.txt"


def test_check_says_a_helper_commit_is_exactly_its_claim(repo, tmp_path):
    two_sessions_one_file(repo)
    assert cp.main(["--paths", "f.txt", "--include-range", "f.txt:5-5",
                    "--message-file", commit_message(tmp_path)]) == 0
    sha = out(repo, "rev-parse", "HEAD")
    receipt = repo / ".git" / "mu_commit_paths" / ("%s.json" % sha)
    assert receipt.exists()
    assert json.loads(receipt.read_text())["paths"]["f.txt"]["numstat"] == [1, 1]
    assert cp.main(["--check", sha]) == 0


def test_check_is_clean_for_a_new_file_the_claim_named(repo, tmp_path):
    """A new file has no hunks to claim, so --check compares its size, not a hunk list."""
    (repo / "new.py").write_text("one\ntwo\n")
    assert cp.main(["--paths", "new.py", "--message-file", commit_message(tmp_path)]) == 0
    assert cp.main(["--check", out(repo, "rev-parse", "HEAD")]) == 0


def test_check_warns_on_a_plain_only_commit_that_swept_a_shared_file(repo, tmp_path):
    """The incident shape: one commit, two far-apart hunks in a shared file, no claim."""
    write(repo / "PROJECT_SPEC.md", numbered(200, "spec row"))
    sh(repo, "add", "PROJECT_SPEC.md")
    sh(repo, "commit", "-q", "-m", "spec base")
    lines = numbered(200, "spec row")
    lines[19] = "MY SPEC ROW\n"
    lines[119] = "THEIR SPEC ROW\n"
    write(repo / "PROJECT_SPEC.md", lines)
    sh(repo, "commit", "-q", "--only", "-m", "docs: my row\n\nModel: deepseek-v4.1-flash",
       "--", "PROJECT_SPEC.md")

    sha = out(repo, "rev-parse", "HEAD")
    assert "+MY SPEC ROW" in sh(repo, "show", "--format=", sha).stdout
    assert "+THEIR SPEC ROW" in sh(repo, "show", "--format=", sha).stdout
    assert cp.main(["--check", sha]) == 1


def test_check_reports_extra_hunks_a_claim_did_not_name(repo, tmp_path):
    """A receipt that does not match its own commit is the sweep, made visible."""
    two_sessions_one_file(repo)
    assert cp.main(["--paths", "f.txt", "--include-range", "f.txt:5-5",
                    "--message-file", commit_message(tmp_path)]) == 0
    sha = out(repo, "rev-parse", "HEAD")
    receipt = repo / ".git" / "mu_commit_paths" / ("%s.json" % sha)
    data = json.loads(receipt.read_text())
    data["paths"]["f.txt"]["hunks"][0]["added"] = ["NOT WHAT LANDED"]
    receipt.write_text(json.dumps(data))
    assert cp.main(["--check", sha]) == 1


def test_check_notes_an_unclaimed_but_private_file_without_warning(repo, tmp_path):
    two_sessions_one_file(repo)
    sh(repo, "commit", "-q", "--only", "-m", "mine\n\nModel: deepseek-v4.1-flash",
       "--", "f.txt")
    sha = out(repo, "rev-parse", "HEAD")
    # f.txt is not a --shared path, so there is no evidence of a sweep
    assert cp.main(["--check", sha]) == 0


# ------------------------------------------------------------------ the listing


def test_list_prints_every_hunk_and_commits_nothing(repo, capsys):
    two_sessions_one_file(repo)
    base = out(repo, "rev-parse", "HEAD")
    assert cp.main(["--paths", "f.txt", "--list"]) == 0
    printed = capsys.readouterr().out
    assert "hunk 1" in printed and "hunk 2" in printed
    assert "working tree 25-25" in printed
    assert out(repo, "rev-parse", "HEAD") == base
    assert out(repo, "diff", "--cached", "--name-only") == ""
