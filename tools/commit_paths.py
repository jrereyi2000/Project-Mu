"""Commit only the hunks you claim, from a tree that holds another session's work.

`git commit --only <path>` commits the **working-tree version of the whole file**. When two
sessions edit different hunks of one shared file (`PROJECT_SPEC.md` is the usual one), the first
session to commit sweeps the other's uncommitted hunks into its own commit: the content lands,
the attribution is wrong, and the other session's `git diff --numstat` can no longer prove what
it changed. That happened twice in one wave -- `7773aec9` swept `builder-46`'s spec hunks and
`057715c1` swept `builder-26`'s (rebuilt by `builder-25` from a temp index).

This helper commits exactly the hunks you name and nothing else, and leaves the working tree
exactly as it found it, so the other session's hunks are still uncommitted afterwards.

    # every hunk of files only you touched (new files are committed whole)
    python3 -m tools.commit_paths --paths tools/foo.py tests/test_foo.py -m "..." 

    # one path, only the hunks in the lines you edited (1-based lines of the file you see)
    python3 -m tools.commit_paths --paths PROJECT_SPEC.md \
        --include-range PROJECT_SPEC.md:660-664 --message-file /tmp/msg.txt

    # see what would be claimed, and change nothing
    python3 -m tools.commit_paths --paths PROJECT_SPEC.md --list

    # a deletion, or both halves of a `git mv` (the old path is the deletion, the new one a file)
    python3 -m tools.commit_paths --paths docs/not_started/PLAN.md docs/in_progress/PLAN.md -m "..."

    # was a commit clean, or did it sweep someone else's hunks?
    python3 -m tools.commit_paths --check 7773aec9

How hunks are named. `--include-range PATH:START-END` uses the **working-tree** line numbers of
the file you are looking at -- the `+` side of `git diff`, what your editor shows. Every hunk
the range touches must be wholly inside the range; a hunk that straddles a boundary is refused
rather than guessed at, because that is the hunk where your edit and the other session's meet.
A path named only by `--paths` claims every hunk in it (the right thing when nobody else is in
that file). A hunk cannot be split: if your line and another session's are adjacent with no
unchanged line between them, git reports one hunk and this tool will claim both -- it prints
every staged hunk first, so run `--list` and look.

How it is built. The tool reads the **base** commit (`HEAD` at the start of the run) for each
path, splices only the claimed hunks onto that base's version, writes the result into a
**temporary index** (`GIT_INDEX_FILE`), verifies that the diff between the base and the staged
tree is exactly the claim, and commits that index. Nothing is read against the live `HEAD` after
the base is taken: a session that commits while this one is being built would otherwise move every
hunk's line numbers and land the claim in the wrong place (the plan/build race, H2). A **tracked
path that is gone from disk is a deletion**, claimed as a deletion and staged with
`update-index --force-remove` -- staging it as a modification used to commit an empty file over
it, and that is what a `git mv` did to its old path (H1); a `git mv` therefore lands as a
deletion plus a new file when both paths are named. A **range naming a path that is gone from
disk is refused**: the file cannot change in the lines you claimed, and committing the deletion
instead would take the whole file out of the next commit (N2).

The real index and the working tree are never written, so another session's staged entries and
uncommitted hunks survive; afterwards the tool refreshes the real index entry for each committed
path when that entry was still the base's own (nothing had staged it), which is what keeps
`git status` showing just the other session's work. A deletion's entry is removed from the index
the same way. An entry that is an **older version of the path** rather than someone's staged edit
is healed as well: a `git mv` stages the source's blob at the destination (N3), and a refresh an
`index.lock` blocked leaves the pre-commit blob behind for ever, which the next run would read as
a staged revert and a later `git commit` would land (H3). Anything below the branch move is
tidy-up only -- it warns and never raises, because the commit has landed by then and a failure
there must not be reported as "nothing was committed".

It refuses, committing nothing, when a claimed hunk does not apply cleanly to the base (its
removed lines are not the base's lines at that position), when a range covers no changed line or
cuts through a hunk, when a range names a path that is not on disk, when the path is binary,
unmerged, a symlink or a submodule, and when the commit message has no `Model:` trailer. The
branch moves with a compare-and-swap
(`update-ref HEAD <new> <old>`), so a commit another session lands while this one is being built
makes it re-read the diff and rebuild rather than write a tree built on the old base -- which a
plain `git commit` from a staged temp index would do, silently reverting that session's commit.
`--check` is best effort: a commit this helper made leaves a claim receipt under
`<git-common-dir>/mu_commit_paths/<sha>.json`, and `--check` compares the commit with it; a
commit made with plain `git commit` has no receipt, so `--check` can only warn that a shared
file was committed without a claim (that is the sweep shape) and show the hunks and numstat for
a human to compare with the author's own.

Exit codes: 0 committed / listed / check clean, 1 refused or check warned, 2 usage error.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field

SHARED_DEFAULT = ("PROJECT_SPEC.md",)
HUNK_RE = re.compile(rb"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
NO_EOL = b"\\ No newline at end of file"
TRAILER_RE = re.compile(r"^Model: \S+", re.MULTILINE)
RECEIPT_DIR = "mu_commit_paths"
ZERO_SHA = "0" * 40
# How far back an index entry is compared with the path's own history when deciding whether it is
# a stale version (heal it) or another session's staged edit (leave it alone).
HEAL_DEPTH = 20
# The sha of the commit this run landed, for `main` to report the truth if anything still escapes
# after the branch moved (H3). A one-item list, so it can be written from a function.
LAST_COMMITTED = [""]


class Refused(Exception):
    """A claim this tool will not commit."""


# --------------------------------------------------------------------------- git helpers


def git(*args, check=True, input=None):
    """Run git in the current working directory and return (returncode, stdout, stderr)."""
    proc = subprocess.run(
        ["git", *args],
        input=input,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if check and proc.returncode != 0:
        raise Refused(
            "git %s failed: %s"
            % (" ".join(args), proc.stderr.decode("utf-8", "replace").strip())
        )
    return proc


def git_out(*args):
    return git(*args).stdout.decode("utf-8", "replace").strip()


def head_sha():
    return git_out("rev-parse", "HEAD")


def common_git_dir():
    return os.path.abspath(git_out("rev-parse", "--git-common-dir"))


@dataclass
class Hunk:
    old_start: int
    old_count: int
    new_start: int
    new_count: int
    removed: list = field(default_factory=list)
    added: list = field(default_factory=list)
    removed_no_eol: bool = False
    added_no_eol: bool = False

    @property
    def new_span(self):
        """The hunk's footprint in working-tree line numbers (a point for a pure deletion)."""
        if self.new_count == 0:
            return (self.new_start, self.new_start)
        return (self.new_start, self.new_start + self.new_count - 1)

    def text(self):
        return b"\n".join(self.removed + self.added)


def parse_hunks(diff):
    """Parse `git diff -U0` bytes into Hunk records. Returns (hunks, binary)."""
    hunks = []
    current = None
    last = None
    for line in diff.split(b"\n"):
        if line.startswith(b"Binary files ") or line.startswith(b"GIT binary patch"):
            return [], True
        match = HUNK_RE.match(line)
        if match:
            current = Hunk(
                old_start=int(match.group(1)),
                old_count=int(match.group(2)) if match.group(2) is not None else 1,
                new_start=int(match.group(3)),
                new_count=int(match.group(4)) if match.group(4) is not None else 1,
            )
            hunks.append(current)
            last = None
            continue
        if current is None:
            continue  # file header, index line and mode lines
        if line == NO_EOL:
            if last == "removed":
                current.removed_no_eol = True
            elif last == "added":
                current.added_no_eol = True
            last = None
            continue
        if line.startswith(b"-"):
            current.removed.append(line[1:])
            last = "removed"
        elif line.startswith(b"+"):
            current.added.append(line[1:])
            last = "added"
        elif line.startswith(b" "):
            # -U0 carries no context lines, but a blank context line is a single space.
            last = None
    return hunks, False


def path_hunks(path, base="HEAD"):
    """The uncommitted hunks of `path`, read against `base` (never the moving `HEAD`).

    `base` is the commit the whole claim is built on, read once before the diff (H2); comparing
    against `HEAD` let another session's commit land between the plan and the build and moved
    every hunk's line numbers without the plan noticing."""
    proc = git("diff", "--no-color", "--no-ext-diff", "-U0", base, "--", path, check=False)
    if proc.returncode != 0:
        raise Refused(
            "cannot diff %s against %s: %s"
            % (path, base, proc.stderr.decode("utf-8", "replace").strip())
        )
    hunks, binary = parse_hunks(proc.stdout)
    if binary:
        raise Refused(
            "%s is binary; a binary file has no hunks to claim -- commit it whole by hand"
            % path
        )
    return hunks


# --------------------------------------------------------------------------- claiming


def parse_range(spec):
    """`PATH:START-END` -> (path, start, end); START-END may also be a single line."""
    if ":" not in spec:
        raise Refused("--include-range wants PATH:START-END, got %r" % spec)
    path, _, span = spec.rpartition(":")
    if not path:
        raise Refused("--include-range wants PATH:START-END, got %r" % spec)
    try:
        if "-" in span:
            start, _, end = span.partition("-")
            start, end = int(start), int(end)
        else:
            start = end = int(span)
    except ValueError:
        raise Refused("--include-range wants PATH:START-END, got %r" % spec)
    if start < 1 or end < start:
        raise Refused("--include-range %s is not a 1-based line span" % spec)
    return path, start, end


def select_hunks(path, hunks, span):
    """The hunks a working-tree line span claims; refuses a span that straddles one."""
    start, end = span
    chosen = []
    for index, hunk in enumerate(hunks, 1):
        low, high = hunk.new_span
        if high < start or low > end:
            continue
        if low < start or high > end:
            raise Refused(
                "%s: hunk %d spans working-tree lines %d-%d, which crosses the claimed range "
                "%d-%d. A boundary is where two edits meet, so name the whole hunk (lines "
                "%d-%d) or a smaller edit of your own."
                % (path, index, low, high, start, end, low, high)
            )
        chosen.append((index, hunk))
    if not chosen:
        raise Refused(
            "%s: nothing changed in lines %d-%d, so there is no hunk to claim there. Run "
            "--paths %s --list to see the changed lines." % (path, start, end, path)
        )
    return chosen


@dataclass
class PathPlan:
    path: str
    hunks: list = field(default_factory=list)  # list[(index, Hunk)]
    new_file: bool = False
    deleted: bool = False
    mode: str = "100644"
    lines: int = 0
    added: int = 0
    removed: int = 0
    base: str = ""


def plan_paths(args):
    """Work out exactly what each path will commit, refusing anything ambiguous.

    The commit the claim is read against is taken **once, at the top** (H2): `git diff`, the
    `ls-tree` entry and the base blob all use that same commit, so a commit another session lands
    while the claim is being built cannot move a hunk to a different line without the compare-
    and-swap seeing it and rebuilding. A tracked path that is gone from disk is planned as a
    **deletion** and staged with `update-index --force-remove` (H1): staging it as a
    modification would commit an empty file over it."""
    base = head_sha()
    ranges = {}
    order = []
    for spec in args.paths or []:
        if spec not in ranges:
            ranges[spec] = []
            order.append(spec)
    for spec in args.include_range or []:
        path, start, end = parse_range(spec)
        if path not in ranges:
            ranges[path] = []
            order.append(path)
        ranges[path].append((start, end))
    if not order:
        raise Refused("name at least one --paths path or --include-range PATH:START-END")

    unmerged = set()
    for line in git_out("ls-files", "-u", "--", *order).splitlines():
        unmerged.add(line.split("\t", 1)[1])
    if unmerged:
        raise Refused(
            "%s is unmerged in the index; finish or abort the merge first"
            % ", ".join(sorted(unmerged))
        )

    plans = []
    for path in order:
        if "," in path:
            raise Refused("%s: a path with a comma cannot be staged safely here" % path)
        entry = git_out("ls-tree", base, "--", path)
        plan = PathPlan(path=path, base=base)
        if not entry:
            if not os.path.exists(path):
                raise Refused("%s is not in HEAD and not on disk" % path)
            if os.path.isdir(path):
                raise Refused("%s is a directory" % path)
            plan.new_file = True
            plan.mode = "100755" if os.access(path, os.X_OK) else "100644"
            with open(path, "rb") as handle:
                content = handle.read()
            plan.lines = content.count(b"\n") + (0 if content.endswith(b"\n") or not content else 1)
            plan.added = plan.lines
            if ranges.get(path):
                print("note: %s is new, so the whole file is claimed (ranges ignored)" % path,
                      file=sys.stderr)
            plans.append(plan)
            continue
        mode = entry.split()[0]
        if mode not in ("100644", "100755"):
            raise Refused(
                "%s is mode %s (%s); this tool commits plain files only"
                % (path, mode, "symlink" if mode == "120000" else "submodule or special")
            )
        plan.mode = mode
        if not os.path.lexists(path):
            # A tracked path gone from disk is a deletion, not an edit: staging it as a
            # modification would write an empty blob over the file (H1). `git mv` is this plus a
            # new file at the destination, so both halves land when both paths are named.
            if ranges.get(path):
                # A range names lines of a file you are looking at; the file is not there. The
                # old behaviour printed a note and committed the whole deletion instead, so a
                # spec that was momentarily missing (an editor rewrite, half a checkout) left
                # `main` without it (N2).
                raise Refused(
                    "%s is not on disk, so a range in it cannot be what you meant -- and "
                    "committing it as a deletion would take the whole file out of HEAD. If the "
                    "file is really gone, name it with --paths and no --include-range to commit "
                    "the deletion; otherwise restore it and run again" % path
                )
            plan.deleted = True
            plan.removed = len(base_blob(path, plan)[0])
            plans.append(plan)
            continue
        hunks = path_hunks(path, base)
        spans = ranges.get(path) or []
        if not hunks:
            if spans:
                raise Refused(
                    "%s: nothing is changed against HEAD, so the claimed range cannot be what "
                    "you meant" % path
                )
            print("note: %s has no uncommitted changes; skipped" % path, file=sys.stderr)
            continue
        if spans:
            chosen = {}
            for start, end in spans:
                for index, hunk in select_hunks(path, hunks, (start, end)):
                    chosen[index] = hunk
            plan.hunks = sorted(chosen.items())
        else:
            plan.hunks = list(enumerate(hunks, 1))
        for _, hunk in plan.hunks:
            plan.added += hunk.new_count
            plan.removed += hunk.old_count
        plans.append(plan)
    if not plans:
        raise Refused("none of the named paths has anything to commit")
    return plans


# --------------------------------------------------------------------------- blobs


def base_blob(path, plan):
    """The claim's base commit's bytes for a path, as (content lines, ends with newline).

    `plan.base` is the commit read once when the claim was planned, not the live `HEAD`: a commit
    that landed since then would otherwise change the lines a hunk is spliced onto (H2)."""
    sha = git_out("rev-parse", "%s:%s" % (plan.base or "HEAD", path))
    raw = git("cat-file", "blob", sha).stdout
    if not raw:
        return [], True
    ends_nl = raw.endswith(b"\n")
    body = raw[:-1] if ends_nl else raw
    return body.split(b"\n"), ends_nl


def splice(path, plan):
    """Apply only the claimed hunks to HEAD's content and return the new blob bytes."""
    lines, ends_nl = base_blob(path, plan)
    out = []
    pos = 0
    tail_eol = ends_nl
    for index, hunk in plan.hunks:
        insert = hunk.old_start if hunk.old_count == 0 else hunk.old_start - 1
        if insert < pos:
            raise Refused("%s: hunk %d starts before the previous one" % (path, index))
        if insert > len(lines) or insert + hunk.old_count > len(lines):
            raise Refused(
                "%s: hunk %d claims HEAD lines %d-%d, but HEAD has %d lines; the claim does "
                "not apply cleanly to HEAD"
                % (path, index, hunk.old_start, hunk.old_start + hunk.old_count - 1, len(lines))
            )
        actual = lines[insert : insert + hunk.old_count]
        if actual != hunk.removed:
            raise Refused(
                "%s: hunk %d does not apply cleanly to HEAD -- HEAD's lines %d-%d are not the "
                "lines the claim removes (HEAD may have changed since you read the diff)"
                % (path, index, hunk.old_start, hunk.old_start + hunk.old_count - 1)
            )
        out.extend(lines[pos:insert])
        pos = insert + hunk.old_count
        if hunk.added:
            out.extend(hunk.added)
            tail_eol = not hunk.added_no_eol
    out.extend(lines[pos:])
    if not out:
        return b""
    return b"\n".join(out) + (b"\n" if tail_eol else b"")


def verify_blob(path, plan, blob):
    """Refuse unless the new blob differs from HEAD in exactly the claimed hunks."""
    lines, ends_nl = base_blob(path, plan)
    base = b"\n".join(lines) + (b"\n" if ends_nl else b"")
    with tempfile.TemporaryDirectory(prefix="mu_commit_paths_") as tmp:
        old = os.path.join(tmp, "head")
        new = os.path.join(tmp, "new")
        with open(old, "wb") as handle:
            handle.write(base)
        with open(new, "wb") as handle:
            handle.write(blob)
        proc = subprocess.run(
            ["git", "diff", "--no-index", "--no-color", "-U0", "--", old, new],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    if proc.returncode not in (0, 1):
        raise Refused(
            "could not verify the staged blob of %s: %s"
            % (path, proc.stderr.decode("utf-8", "replace").strip())
        )
    actual, binary = parse_hunks(proc.stdout)
    if binary:
        raise Refused("%s: the rebuilt blob reads as binary; refusing" % path)
    claimed = [(h.old_start, h.old_count, h.removed, h.added) for _, h in plan.hunks]
    built = [(h.old_start, h.old_count, h.removed, h.added) for h in actual]
    if claimed != built:
        raise Refused(
            "%s: the staged blob differs from HEAD in %d hunk(s), the claim named %d; "
            "nothing was committed" % (path, len(built), len(claimed))
        )


# --------------------------------------------------------------------------- receipts


def receipt_path(sha):
    return os.path.join(common_git_dir(), RECEIPT_DIR, "%s.json" % sha)


def write_receipt(sha, plans):
    try:
        folder = os.path.join(common_git_dir(), RECEIPT_DIR)
        os.makedirs(folder, exist_ok=True)
        paths = {}
        for plan in plans:
            paths[plan.path] = {
                "new_file": plan.new_file,
                "deleted": plan.deleted,
                "numstat": [plan.added, plan.removed],
                "hunks": [
                    {
                        "index": index,
                        "old_start": hunk.old_start,
                        "old_count": hunk.old_count,
                        "new_start": hunk.new_start,
                        "new_count": hunk.new_count,
                        "added": [line.decode("utf-8", "replace") for line in hunk.added],
                        "removed": [line.decode("utf-8", "replace") for line in hunk.removed],
                    }
                    for index, hunk in plan.hunks
                ],
            }
        data = {"sha": sha, "paths": paths}
        with open(receipt_path(sha), "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=1, sort_keys=True)
    except (OSError, Refused) as error:  # a receipt is a convenience; never fail a landed commit on it
        print("note: could not write the claim receipt (%s)" % error, file=sys.stderr)


def load_receipt(sha):
    try:
        with open(receipt_path(sha), encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


# --------------------------------------------------------------------------- printing


def describe(plans, out=None):
    out = out or sys.stdout
    total = 0
    for plan in plans:
        if plan.new_file:
            print("  %s  new file, committed whole" % plan.path, file=out)
            total += 1
            continue
        if plan.deleted:
            print("  %s  deleted (+0 -%d)" % (plan.path, plan.removed), file=out)
            total += 1
            continue
        print(
            "  %s  %d hunk(s) claimed (+%d -%d)"
            % (plan.path, len(plan.hunks), plan.added, plan.removed),
            file=out,
        )
        total += len(plan.hunks)
    return total


def print_hunks(plan, out=None):
    out = out or sys.stdout
    if plan.new_file:
        print("  %s: new file (every line is yours)" % plan.path, file=out)
        return
    if plan.deleted:
        print("  %s: deleted (committed as a deletion, not an empty file)" % plan.path, file=out)
        return
    for index, hunk in plan.hunks:
        low, high = hunk.new_span
        print(
            "  %s hunk %d  working tree %d-%d  HEAD %d-%d  +%d -%d"
            % (
                plan.path,
                index,
                low,
                high,
                hunk.old_start,
                hunk.old_start + max(hunk.old_count, 1) - 1,
                hunk.new_count,
                hunk.old_count,
            ),
            file=out,
        )
        for line in hunk.removed[:4]:
            print("    - %s" % line.decode("utf-8", "replace")[:100], file=out)
        if len(hunk.removed) > 4:
            print("    - ... %d more removed line(s)" % (len(hunk.removed) - 4), file=out)
        for line in hunk.added[:4]:
            print("    + %s" % line.decode("utf-8", "replace")[:100], file=out)
        if len(hunk.added) > 4:
            print("    + ... %d more added line(s)" % (len(hunk.added) - 4), file=out)


def list_mode(args):
    plans = plan_paths(args)
    print("claim, with nothing committed:")
    for plan in plans:
        print_hunks(plan)
    print("")
    print("%d hunk(s) in %d path(s) would be staged." % (describe(plans), len(plans)))
    return 0


# --------------------------------------------------------------------------- the commit


def commit(args):
    if os.environ.get("GIT_INDEX_FILE"):
        raise Refused(
            "GIT_INDEX_FILE is set in this environment; this tool stages in its own temporary "
            "index and would otherwise touch that one. Unset it and run again"
        )

    # Another session may commit while this one is being built; a plain `git commit` would then
    # land a tree built on the old HEAD and silently revert the other commit. So **the base is
    # read first** and the claim is planned against it (H2: the diff, the `ls-tree` entry and the
    # base blobs all use that one commit -- planning against the moving `HEAD` and reading
    # `before` afterwards let a raced commit shift every hunk's line numbers), and the branch is
    # moved with a compare-and-swap (`update-ref HEAD new old`), so a commit that lands in the
    # window makes this rebuild from the new base rather than write a stale tree.
    for attempt in range(1, 4):
        before = head_sha()
        plans = plan_paths(args)
        if attempt == 1:  # a retry has already printed the claim and read the message
            if args.dry_run:
                print("dry run -- nothing staged, nothing committed:")
                for plan in plans:
                    print_hunks(plan)
                describe(plans)
                return 0
            message = read_message(args)
            if not TRAILER_RE.search(message) and not args.allow_missing_trailer:
                raise Refused(
                    "the commit message has no `Model: <id>` trailer (CLAUDE.md requires one). "
                    "Add it, or pass --allow-missing-trailer if this is not a project commit"
                )
            print("staging only the claimed hunks:")
            for plan in plans:
                print_hunks(plan)
        sha = build_and_move(plans, message, before)
        if sha:
            break
        print(
            "note: HEAD moved from %s while the claim was built; re-reading the diff (attempt "
            "%d of 3)" % (before[:8], attempt),
            file=sys.stderr,
        )
    else:
        raise Refused(
            "HEAD kept moving while the claim was built (another session is committing); "
            "nothing was committed -- run again"
        )

    # Everything below runs **after** the branch moved. It is tidy-up -- the receipt, the report
    # and the real index -- and none of it may turn a landed commit into a failure: a failure here
    # used to raise through `main`'s handler and print "nothing was committed." over a commit that
    # had landed, with the real index left staging a revert of it (H3).
    print("")
    print("committed %s" % sha)
    for plan in plans:
        print("  %s  +%d -%d%s" % (plan.path, plan.added, plan.removed,
                                   " (new file)" if plan.new_file else
                                   " (deleted)" if plan.deleted else ""))
    LAST_COMMITTED[0] = sha
    try:
        write_receipt(sha, plans)
        refresh_real_index(plans, before, sha)
        print("")
        print("The working tree was not written; the hunks you did not claim are still uncommitted.")
    except Exception as error:  # noqa: BLE001 -- a landed commit is never reported as a failure
        print(
            "warning: the commit landed as %s, but the tidy-up after it failed (%s). A later run "
            "heals the real index; until then `git status` may show this claim as a staged revert."
            % (sha, error),
            file=sys.stderr,
        )
    return 0


def build_and_move(plans, message, before):
    """Stage the claim onto `before` and move the branch; None when HEAD had moved."""
    base = (plans[0].base if plans else "") or before
    if base != before:
        # The claim was read against a different commit than the one this build would extend
        # (another session committed between the two reads). Never build on one base and CAS on
        # another: report the move so the caller re-plans.
        return None
    tmp_index = os.path.join(tempfile.mkdtemp(prefix="mu_commit_paths_"), "index")
    env = dict(os.environ)
    env["GIT_INDEX_FILE"] = tmp_index
    try:
        subprocess.run(["git", "read-tree", before], env=env, check=True,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        for plan in plans:
            if plan.deleted:
                # Remove the entry outright: caching an empty blob for the old path would commit
                # an empty file over it (H1).
                proc = subprocess.run(
                    ["git", "update-index", "--force-remove", "--", plan.path],
                    env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                )
                if proc.returncode != 0:
                    raise Refused(
                        "could not stage the deletion of %s: %s"
                        % (plan.path, proc.stderr.decode("utf-8", "replace").strip())
                    )
                continue
            if plan.new_file:
                blob = git_out("hash-object", "-w", "--path=%s" % plan.path, plan.path)
            else:
                content = splice(plan.path, plan)
                verify_blob(plan.path, plan, content)
                proc = subprocess.run(
                    ["git", "hash-object", "-w", "--stdin"],
                    input=content,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                )
                if proc.returncode != 0:
                    raise Refused(
                        "could not write the blob for %s: %s"
                        % (plan.path, proc.stderr.decode("utf-8", "replace").strip())
                    )
                blob = proc.stdout.decode().strip()
            proc = subprocess.run(
                ["git", "update-index", "--add", "--cacheinfo",
                 "%s,%s,%s" % (plan.mode, blob, plan.path)],
                env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )
            if proc.returncode != 0:
                raise Refused(
                    "could not stage %s: %s"
                    % (plan.path, proc.stderr.decode("utf-8", "replace").strip())
                )
        tree = subprocess.run(
            ["git", "write-tree"], env=env,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        if tree.returncode != 0:
            raise Refused(
                "could not write the tree: %s"
                % tree.stderr.decode("utf-8", "replace").strip()
            )
        tree_sha = tree.stdout.decode().strip()
    finally:
        shutil.rmtree(os.path.dirname(tmp_index), ignore_errors=True)

    made = subprocess.run(
        ["git", "commit-tree", tree_sha, "-p", before, "-F", "-"],
        input=message.encode("utf-8"),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if made.returncode != 0:
        raise Refused(
            "could not create the commit: %s"
            % made.stderr.decode("utf-8", "replace").strip()
        )
    sha = made.stdout.decode().strip()
    moved = subprocess.run(
        ["git", "update-ref", "-m", "commit_paths: %s" % message.splitlines()[0][:60],
         "HEAD", sha, before],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    if moved.returncode != 0:
        return None
    # `commit-tree` writes the commit but runs no hooks; run the repository's own post-commit
    # hook (tools/git-hooks/post-commit, the commit auditor) the way `git commit` would.
    subprocess.run(["git", "hook", "run", "--ignore-missing", "post-commit"],
                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return sha


def read_message(args):
    if args.message_file:
        try:
            with open(args.message_file, encoding="utf-8") as handle:
                text = handle.read()
        except OSError as error:
            raise Refused("cannot read --message-file %s: %s" % (args.message_file, error))
    elif args.message:
        text = args.message
    else:
        raise Refused("a commit needs -m TEXT or --message-file FILE")
    text = text.rstrip("\n") + "\n"
    if not text.strip():
        raise Refused("the commit message is empty")
    return text


def older_blobs(path, before, limit=HEAL_DEPTH):
    """The blobs `path` held at the commits before `before`, nearest first.

    Used to tell a stale index entry from another session's staged edit: an entry whose blob is
    a version this path already had is left behind by a refresh that could not write the index,
    not staged by hand."""
    shas = []
    for commit in git_out("log", "--format=%H", "--max-count=%d" % limit,
                          before, "--", path).splitlines():
        if commit == before:
            continue
        found = git("rev-parse", "--verify", "--quiet", "%s:%s" % (commit, path), check=False)
        if found.returncode == 0:
            shas.append(found.stdout.decode().strip())
    return shas


def stale_entry(path, current_sha, before, moved_blobs):
    """True when the real index's entry for `path` is an older version, not a staged edit.

    Two shapes leave one behind. A `git mv` stages the **source's blob** at the destination, so
    committing the destination after an edit left the pre-edit blob staged as a revert of the
    edit, and the next bare `git commit` landed it (N3). And a refresh an `index.lock` blocked
    leaves the pre-commit blob in place; the next run reads it as someone's staged revert and
    leaves it there for ever (H3). Both are blobs the path already had, so only those are
    healed -- an entry that is a genuinely new staged edit is still left alone."""
    if current_sha in moved_blobs:
        return True
    return current_sha in older_blobs(path, before)


def write_real_index(lines):
    """Apply the index entries in one `--index-info` call, retrying while another git holds it.

    Returns True when the index was written. Never raises: the commit has landed by the time this
    runs, so a locked index is a warning (the next run heals it) and not a failed commit (H3)."""
    if not lines:
        return True
    payload = ("\n".join(lines) + "\n").encode("utf-8")
    error = ""
    for attempt in range(5):
        proc = git("update-index", "--index-info", check=False, input=payload)
        if proc.returncode == 0:
            return True
        error = proc.stderr.decode("utf-8", "replace").strip()
        if "index.lock" not in error and "Unable to create" not in error:
            break
        time.sleep(0.1 * (attempt + 1))
    print(
        "warning: the commit landed, but the real index could not be refreshed (%s). A later run "
        "heals it; until then `git status` shows this claim as a staged revert."
        % " ".join(error.split()),
        file=sys.stderr,
    )
    return False


def refresh_real_index(plans, before, sha):
    """Point the real index at the new HEAD for every path this claim owns.

    Without this, the real index keeps the old entry and `git status` shows the hunk we just
    committed as a staged revert -- which the next bare `git commit` by any session would land.
    Only an entry that is still the base's own (nothing had staged it), a `git mv`'s copy of the
    source (N3), or an older version left by a refresh that failed (H3) is touched; another
    session's staged work is never overwritten. Entries are written in **one** `--index-info`
    call, so one lock either blocks all of them or none, and a failure warns instead of raising.
    """
    before_entries = {}
    for plan in plans:
        before_entries[plan.path] = "" if plan.new_file else git_out("ls-tree", before, "--",
                                                                    plan.path)
    moved_blobs = set()
    for plan in plans:
        if plan.deleted:
            entry = before_entries.get(plan.path) or ""
            if entry:
                moved_blobs.add(entry.split()[2])

    lines = []
    for plan in plans:
        before_entry = before_entries.get(plan.path) or ""
        before_sha = before_entry.split()[2] if before_entry else ""
        current = git_out("ls-files", "-s", "--", plan.path)
        current_sha = current.split()[1] if current else ""
        now = git_out("ls-tree", sha, "--", plan.path)
        now_sha = now.split()[2] if now else ""

        if plan.deleted:
            # The commit removed the path; the real index still holds the old blob, which
            # `git status` would show as a staged deletion (the same shape as a staged revert).
            if not current:
                continue  # the entry is already gone (a `git rm`, or another run's refresh)
            if current_sha == before_sha:
                lines.append("0 %s\t%s" % (ZERO_SHA, plan.path))
            else:
                print(
                    "  note: %s had something staged in the real index; left it alone (git "
                    "status still shows it)" % plan.path,
                    file=sys.stderr,
                )
            continue

        if current_sha == now_sha:
            continue  # already consistent: nothing reads as uncommitted for this path
        if current_sha and current_sha != before_sha:
            if not stale_entry(plan.path, current_sha, before, moved_blobs):
                print(
                    "  note: %s had something staged in the real index; left it alone (git "
                    "status still shows it)" % plan.path,
                    file=sys.stderr,
                )
                continue
            print(
                "  note: %s: the real index still held an older version of the file; refreshed "
                "it to %s (it would otherwise have staged a revert of this commit)"
                % (plan.path, sha[:8]),
                file=sys.stderr,
            )
        lines.append("%s %s 0\t%s" % (plan.mode, now_sha, plan.path))
    return write_real_index(lines)


# --------------------------------------------------------------------------- check mode


def clusters(hunks, gap):
    """Split hunks into groups separated by more than `gap` untouched lines."""
    groups = []
    for hunk in sorted(hunks, key=lambda h: h.old_start):
        low = hunk.old_start
        high = hunk.old_start + max(hunk.old_count, 1) - 1
        if groups and low - groups[-1][1] <= gap:
            groups[-1][1] = max(groups[-1][1], high)
        else:
            groups.append([low, high])
    return groups


def check(args):
    sha = args.check
    full = git_out("rev-parse", "--verify", "%s^{commit}" % sha)
    subject = git_out("log", "-1", "--format=%s", full)
    receipt = load_receipt(full)
    warnings = []

    numstat = {}
    for line in git_out("show", "--format=", "--numstat", "--no-renames", full).splitlines():
        added, removed, path = line.split("\t", 2)
        numstat[path] = (added, removed)

    diff = git("show", "--format=", "--no-color", "--no-ext-diff", "-U0", "--no-renames",
               full, check=False)
    per_path = {}
    buffers = []
    for line in diff.stdout.split(b"\n"):
        if line.startswith(b"diff --git "):
            buffers.append([None, []])
            continue
        if not buffers:
            continue
        if line.startswith(b"+++ b/") and buffers[-1][0] is None:
            buffers[-1][0] = line[len(b"+++ b/"):].decode("utf-8", "replace")
        buffers[-1][1].append(line)
    for path, lines in buffers:
        if path is None:
            continue
        hunks, _ = parse_hunks(b"\n".join(lines))
        per_path.setdefault(path, []).extend(hunks)

    print("check %s  %s" % (full[:8], subject))
    if receipt:
        print("  claim receipt: %s" % os.path.relpath(receipt_path(full)))
        claimed = set(receipt.get("paths", {}))
        committed = set(numstat)
        if claimed != committed:
            warnings.append(
                "the claim named %s, the commit touched %s"
                % (", ".join(sorted(claimed)) or "nothing",
                   ", ".join(sorted(committed)) or "nothing")
            )
        for path in sorted(committed & claimed):
            want = receipt["paths"][path]
            if want.get("deleted"):
                # A claimed deletion: the commit must remove the path and drop exactly the lines
                # the claim counted, not commit an empty file (H1).
                added, removed = numstat[path]
                if removed != str(want["numstat"][1]) and removed != "-":
                    warnings.append(
                        "%s: a deletion the claim named removed %s line(s), the claim counted %d"
                        % (path, removed, want["numstat"][1])
                    )
                present = git("cat-file", "-e", "%s:%s" % (full, path), check=False)
                if present.returncode == 0:
                    warnings.append(
                        "%s: the claim names a deletion, but the commit still carries the path"
                        % path
                    )
                continue
            if want.get("new_file"):
                # a new file has no hunks to claim: compare its size instead
                added = numstat[path][0]
                if added != str(want["numstat"][0]):
                    warnings.append(
                        "%s: a new file the claim named is not the new file the commit added "
                        "(claimed +%d, commit +%s)" % (path, want["numstat"][0], added)
                    )
                continue
            got = [
                {
                    "old_start": h.old_start,
                    "old_count": h.old_count,
                    "added": [ln.decode("utf-8", "replace") for ln in h.added],
                    "removed": [ln.decode("utf-8", "replace") for ln in h.removed],
                }
                for h in per_path.get(path, [])
            ]
            have = [
                {
                    "old_start": h["old_start"],
                    "old_count": h["old_count"],
                    "added": h["added"],
                    "removed": h["removed"],
                }
                for h in want["hunks"]
            ]
            if got != have:
                warnings.append(
                    "%s: the commit carries %d hunk(s) the claim did not name (claimed %d) -- "
                    "look for another session's work here" % (path, len(got), len(have))
                )
    else:
        print("  claim receipt: none (made before this helper, or with plain git commit)")

    for path in sorted(numstat):
        added, removed = numstat[path]
        hunks = per_path.get(path, [])
        kind = ""
        if receipt and (receipt.get("paths", {}).get(path) or {}).get("deleted"):
            kind = "  deleted"
        elif receipt and (receipt.get("paths", {}).get(path) or {}).get("new_file"):
            kind = "  new file"
        print("  %s  +%s -%s  %d hunk(s)%s" % (path, added, removed, len(hunks), kind))
        for group in clusters(hunks, args.cluster_gap):
            print("    HEAD lines %d-%d" % (group[0], group[1]))
        if not receipt and path in set(args.shared):
            warnings.append(
                "%s is a shared file and this commit has no claim receipt -- that is exactly "
                "the `git commit --only` sweep shape; compare these hunks with the author's own "
                "numstat" % path
            )
        if len(clusters(hunks, args.cluster_gap)) > 1 and path in set(args.shared):
            warnings.append(
                "%s: the commit's hunks sit in %d widely separated places in a shared file -- "
                "one session's row edit is usually one place; check none of them is another "
                "session's" % (path, len(clusters(hunks, args.cluster_gap)))
            )
        remaining = path_hunks(path) if os.path.exists(path) else []
        if remaining:
            done_high = [h.old_start + max(h.old_count, 1) - 1 for h in hunks]
            for hunk in remaining:
                gap = min(
                    abs(hunk.new_start - high) for high in done_high
                )
                if gap <= args.near:
                    warnings.append(
                        "%s: an uncommitted hunk starts at working-tree line %d, %d line(s) "
                        "from one this commit changed -- one edit may be split across the "
                        "commit boundary" % (path, hunk.new_start, gap)
                    )

    if warnings:
        print("")
        for warning in warnings:
            print("WARN: %s" % warning)
        print("")
        print("check: cannot be proven clean (%d warning(s))" % len(warnings))
        return 1
    if receipt:
        print("")
        print("check: the commit is exactly its claim")
    else:
        print("")
        print("check: no evidence either way -- no shared file and no receipt to compare")
    return 0


# --------------------------------------------------------------------------- CLI


def build_parser():
    parser = argparse.ArgumentParser(
        prog="python3 -m tools.commit_paths",
        description="Commit only the hunks you claim, leaving another session's hunks "
                    "uncommitted.",
        epilog="A hunk is named `PATH:START-END` with the working-tree line numbers of the file "
               "you are looking at (the `+` side of `git diff`). A path named only by --paths "
               "claims every hunk in it. A new (untracked) file is committed whole.",
    )
    parser.add_argument("--paths", nargs="+", metavar="PATH",
                        help="paths to commit; each commits every hunk unless --include-range "
                             "narrows it")
    parser.add_argument("--include-range", action="append", metavar="PATH:START-END",
                        help="claim only the hunks inside these 1-based working-tree lines "
                             "(repeatable)")
    parser.add_argument("-m", "--message", help="commit message")
    parser.add_argument("--message-file", help="read the commit message from this file")
    parser.add_argument("--dry-run", action="store_true",
                        help="show the hunks that would be staged; change nothing")
    parser.add_argument("--list", action="store_true",
                        help="with --paths, print the hunks and their line ranges")
    parser.add_argument("--allow-missing-trailer", action="store_true",
                        help="accept a message with no `Model: <id>` trailer")
    parser.add_argument("--check", metavar="SHA",
                        help="report whether this commit swept hunks that were not claimed")
    parser.add_argument("--shared", nargs="+", metavar="PATH", default=list(SHARED_DEFAULT),
                        help="files several sessions edit (--check warns on these without a "
                             "receipt); default %s" % " ".join(SHARED_DEFAULT))
    parser.add_argument("--cluster-gap", type=int, default=40, metavar="N",
                        help="--check: hunks further apart than N untouched lines are separate "
                             "clusters (default 40)")
    parser.add_argument("--near", type=int, default=1, metavar="N",
                        help="--check: warn when an uncommitted hunk is within N lines of the "
                             "commit's (default 1)")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    LAST_COMMITTED[0] = ""
    try:
        if args.check:
            return check(args)
        if args.list:
            return list_mode(args)
        return commit(args)
    except Refused as error:
        print("refused: %s" % error, file=sys.stderr)
        if LAST_COMMITTED[0]:
            # The branch moved before this was raised: the claim landed, so say so. Printing
            # "nothing was committed." here is what made a landed commit look like a refusal
            # and left the real index staging a revert (H3).
            print(
                "note: the commit itself landed as %s; only the tidy-up after it failed, so "
                "there is nothing to re-run" % LAST_COMMITTED[0],
                file=sys.stderr,
            )
            return 0
        print("nothing was committed.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
