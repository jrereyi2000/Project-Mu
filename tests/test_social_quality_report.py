"""Unit tests for tools/social_quality_report.py (AGENT_WIRE_VOICE_PLAN §2.6, §2.7 rule 6). No database."""
import json

import pytest

from tools import social_quality_report as q


def post(text, kind="REACTION", persona="DIE_HARD_FAN", agent="A", season=2036, week=1):
    return {"content": text, "post_kind": kind, "persona": persona, "agent_id": agent,
            "season": season, "week": week}


class TestTwoWordOpener:
    def test_first_two_words_lowercased(self):
        assert q.two_word_opener("The Quick brown fox") == "the quick"

    def test_digits_collapse_so_scores_share_an_opener(self):
        assert q.two_word_opener("Up 14 with five left") == "up #"
        assert q.two_word_opener("Up 20 with five left") == "up #"
        assert q.two_word_opener("18 seconds and a timeout") == "# seconds"

    def test_punctuation_and_apostrophes_are_dropped(self):
        assert q.two_word_opener("Can't stop, won't stop!") == "cant stop"
        assert q.two_word_opener("...leading by three") == "leading by"

    def test_empty_and_short_posts(self):
        assert q.two_word_opener("") == ""
        assert q.two_word_opener("   ...   ") == ""
        assert q.two_word_opener("Bills") == "bills"


class TestShapeMetrics:
    def test_word_and_number_counts(self):
        assert q.word_count("Two touchdowns and a pick") == 5
        assert q.number_count("27-24, 4 TDs, 3rd down") == 4
        assert q.number_count("no numbers here") == 0

    def test_closing_punctuation(self):
        assert q.has_closing_punctuation("We lost.")
        assert q.has_closing_punctuation("WHAT A KICK!")
        assert q.has_closing_punctuation("really?")
        assert not q.has_closing_punctuation("we lost")
        assert not q.has_closing_punctuation('he said "go"')

    def test_forward_looking_kind_and_words(self):
        assert q.is_forward_looking({"post_kind": "PICKS", "content": "..."})
        assert q.is_forward_looking({"post_kind": "SEASON_CALL", "content": "..."})
        assert q.is_forward_looking({"post_kind": "PREVIEW", "content": "..."})
        assert q.is_forward_looking({"post_kind": "HOT_TAKE", "content": "..."})
        assert q.is_forward_looking({"post_kind": "REACTION", "content": "Next week will be different"})
        assert q.is_forward_looking({"post_kind": "REACTION", "content": "Calling it now, we win out"})
        assert not q.is_forward_looking({"post_kind": "REACTION", "content": "We lost again"})


class TestTrigram:
    def test_overlap(self):
        assert q.trigram_overlap("the quick brown fox", "the quick brown fox") == 1.0
        assert q.trigram_overlap("the quick brown fox", "we lost the game") < 0.2
        assert q.trigram_overlap("", "anything") == 0.0

    def test_mean_pairwise_overlap_is_within_a_week(self):
        same = [post("the quick brown fox", week=1, agent="A"), post("the quick brown fox", week=1, agent="B")]
        assert q.mean_pairwise_overlap(same) == 1.0
        across = [post("the quick brown fox", week=1), post("the quick brown fox", week=2)]
        assert q.mean_pairwise_overlap(across) is None


class TestMetrics:
    def make_posts(self):
        return [
            post("We lost.", kind="REACTION", agent="A"),
            post("We lost again", kind="REACTION", agent="A"),
            post("Next week will be different, 3 picks, 2 scores, 1 upset", kind="HOT_TAKE", agent="B", persona="PUNDIT"),
            post("2 numbers 4 life", kind="COMPARISON", agent="C", persona="PUNDIT"),
        ]

    def test_overall_metrics(self):
        m = q.metrics(self.make_posts())
        assert m["posts"] == 4
        assert m["distinct_openers"] == 3          # "we lost" twice, then "next week", "2 numbers"
        assert m["opener_ratio"] == pytest.approx(0.75)
        assert m["forward_looking"] == 1           # the HOT_TAKE kind only
        assert m["forward_share"] == pytest.approx(0.25)
        assert m["posts_3plus_numbers"] == 1       # the HOT_TAKE (3, 2, 1)
        assert m["share_3plus_numbers"] == pytest.approx(0.25)
        assert m["numbers_per_post_mean"] == pytest.approx(1.25)
        assert m["words_per_post_median"] == pytest.approx(3.5)
        assert m["no_closing_punctuation_share"] == pytest.approx(0.75)

    def test_kind_mix(self):
        mix = q.kind_mix(self.make_posts())
        assert mix["REACTION"]["posts"] == 2
        assert mix["REACTION"]["share"] == pytest.approx(0.5)
        assert mix["HOT_TAKE"]["posts"] == 1

    def test_account_counts(self):
        acc = q.account_counts(self.make_posts())
        assert acc["distinct_accounts"] == 3
        assert acc["posts_per_account_mean"] == pytest.approx(4 / 3, abs=0.001)
        assert acc["top"][0] == ["A", 2]

    def test_median_words_per_archetype(self):
        arch = q.archetype_metrics(self.make_posts())
        assert arch["DIE_HARD_FAN"]["posts"] == 2
        assert arch["DIE_HARD_FAN"]["words_per_post_median"] == pytest.approx(2.5)
        assert arch["PUNDIT"]["posts"] == 2


class TestReport:
    def test_parse_weeks(self):
        assert q.parse_weeks(None) is None
        assert q.parse_weeks("3-9") == (3, 9)
        assert q.parse_weeks("7") == (7, 7)
        with pytest.raises(ValueError):
            q.parse_weeks("9-3")
        with pytest.raises(ValueError):
            q.parse_weeks("nope-x")

    def test_baseline_check_wiring(self, monkeypatch):
        monkeypatch.setattr(q, "S5_BASELINE", {"REACTION": (2, 2)})
        archive = [post("same opener here", agent="A"), post("another opener there", agent="B")]
        report = q.build_report([], archive_posts=archive, db="x", season=2036)
        check = report["baseline"]["checks"]["REACTION"]
        assert check["posts"] == 2 and check["openers"] == 2
        assert check["match"] is True

    def test_print_report_shows_the_baseline(self, monkeypatch, capsys):
        monkeypatch.setattr(q, "S5_BASELINE", {"REACTION": (2, 2)})
        archive = [post("same opener here", agent="A"), post("another opener there", agent="B")]
        q.print_report(q.build_report([], archive_posts=archive, db="x", season=2036))
        out = capsys.readouterr().out
        assert "REACTION" in out
        assert "2 posts / 2 distinct two-word openers" in out
        assert "PASS" in out

    def test_empty_report_does_not_crash(self):
        report = q.build_report([], archive_posts=[], db="x", season=2036)
        assert report["posts"] == 0
        assert report["overall"]["opener_ratio"] == 0.0
        assert report["overall"]["mean_trigram_overlap"] is None


class TestMissingSchema:
    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def execute(self, sql, params=None):
            raise q.SchemaMissing('relation "news_feed" does not exist')

    class FakeConn:
        def cursor(self):
            return TestMissingSchema.FakeCursor()

    def test_load_posts_raises_schema_missing(self):
        """The caller can print a readable message instead of a traceback; the report still renders."""
        with pytest.raises(q.SchemaMissing):
            q.load_posts(self.FakeConn(), season=2036)
        report = q.build_report([], archive_posts=None, db="x", season=2036)
        report["missing"] = 'relation "news_feed" does not exist'
        q.print_report(report)

    def test_schema_errors_are_classified(self):
        class UndefinedTable(Exception):
            pass

        assert q._is_schema_error(UndefinedTable('relation "news_feed" does not exist'))
        assert not q._is_schema_error(ValueError("bad dsn"))


# ------------------------------------------------------------------ season mode (recorded sample) ---
def sample_posts():
    """A tiny known season: 4 REACTION posts with 3 distinct openers, 2 forward-looking kinds, 1 post
    citing 3+ numbers, over 2 weeks and 2 personas."""
    return [
        post("we lost again", kind="REACTION", persona="DIE_HARD_FAN", agent="A", week=1),
        post("We lost again.", kind="REACTION", persona="DIE_HARD_FAN", agent="B", week=1),
        post("next week will be different", kind="REACTION", persona="PUNDIT", agent="C", week=1),
        post("3 picks, 2 scores, 1 upset", kind="PICKS", persona="PUNDIT", agent="C", week=1),
        post("defense is cooked", kind="REACTION", persona="DIE_HARD_FAN", agent="A", week=2),
        post("bills at chiefs, 27-24", kind="PREVIEW", persona="PUNDIT", agent="C", week=2),
    ]


class TestSeasonGates:
    def test_gates_on_the_known_season(self):
        rows = {g["gate"]: g for g in q.gates(sample_posts(), q.load_thresholds())}
        reaction = rows["distinct two-word openers, REACTION"]
        assert reaction["count"] == 3 and reaction["posts"] == 4
        assert reaction["value"] == pytest.approx(0.75)
        assert reaction["needed"] == 4                     # ceil(0.85 * 4) = 4
        assert reaction["passed"] is False
        forward = rows["forward-looking share"]
        assert forward["count"] == 3 and forward["posts"] == 6     # PICKS, PREVIEW, and "next week ... will"
        assert forward["value"] == pytest.approx(0.5) and forward["passed"] is True
        three = rows["posts citing 3+ numbers"]
        assert three["count"] == 1 and three["posts"] == 6
        assert three["value"] == pytest.approx(0.1667)
        assert three["needed"] == 0                        # floor(0.15 * 6) = 0
        assert three["passed"] is False

    def test_no_posts_reads_na_not_fail(self):
        rows = q.gates([], q.load_thresholds())
        assert all(g["passed"] is None for g in rows)
        assert q.passes_all(rows) is None
        assert q.passes_all(q.gates(sample_posts(), q.load_thresholds())) is False

    def test_a_scope_without_the_gated_kind_is_na(self):
        picks_only = [p for p in sample_posts() if p["post_kind"] == "PICKS"]
        reaction = next(g for g in q.gates(picks_only, q.load_thresholds())
                        if g["gate"].endswith("REACTION"))
        assert reaction["posts"] == 0 and reaction["passed"] is None

    def test_persona_spread(self):
        spread = q.persona_spread(sample_posts(), min_posts=3)
        assert spread["personas"]["DIE_HARD_FAN"]["posts"] == 3
        assert spread["personas"]["DIE_HARD_FAN"]["opener_ratio"] == pytest.approx(2 / 3, abs=0.0001)
        assert spread["personas"]["PUNDIT"]["opener_ratio"] == 1.0
        assert spread["opener_ratio"]["min"] == pytest.approx(2 / 3, abs=0.0001)
        assert spread["opener_ratio"]["max"] == 1.0
        assert spread["thin_personas"] == []

    def test_thresholds_file_overrides_and_adds_gates(self, tmp_path):
        path = tmp_path / "thresholds.json"
        path.write_text(json.dumps({"min_distinct_openers": {"REACTION": 0.5, "OVERALL": 0.8},
                                    "max_share_3plus_numbers": 0.2,
                                    "max_mean_trigram_overlap": 0.9}))
        thresholds = q.load_thresholds(str(path))
        rows = {g["gate"]: g for g in q.gates(sample_posts(), thresholds)}
        assert rows["distinct two-word openers, REACTION"]["passed"] is True
        assert rows["distinct two-word openers, OVERALL"]["passed"] is True
        assert rows["posts citing 3+ numbers"]["passed"] is True
        assert rows["mean pairwise trigram overlap (within a week)"]["passed"] is True
        # the plan's forward gate is untouched by a file that does not name it
        assert rows["forward-looking share"]["target"] == 0.30

    def test_a_bad_thresholds_file_is_refused(self, tmp_path):
        unknown = tmp_path / "unknown.json"
        unknown.write_text(json.dumps({"min_vibes": 0.5}))
        with pytest.raises(ValueError, match="unknown threshold key"):
            q.load_thresholds(str(unknown))
        out_of_range = tmp_path / "range.json"
        out_of_range.write_text(json.dumps({"min_forward_share": 1.5}))
        with pytest.raises(ValueError, match="between 0 and 1"):
            q.load_thresholds(str(out_of_range))

    def test_comparison_set_is_the_archive(self):
        archive = [post("same thing every week", kind="REACTION", agent="A", season=2035),
                   post("nobody can tackle", kind="REACTION", agent="B", season=2035)]
        report = q.build_report(sample_posts(), archive_posts=archive, season=2036)
        comparison = {c["gate"]: c for c in report["comparison"]}
        assert comparison["distinct two-word openers, REACTION"]["season"] == pytest.approx(0.75)
        assert comparison["distinct two-word openers, REACTION"]["archive"] == 1.0
        assert report["baseline"]["checks"]["REACTION"]["posts"] == 2
        assert report["baseline"]["checks"]["REACTION"]["match"] is False    # not the S5 archive


class TestSeasonCli:
    def write_sample(self, tmp_path):
        path = tmp_path / "sample.json"
        path.write_text(json.dumps({"posts": sample_posts()}))
        return path

    def test_sample_run_needs_no_database_and_writes_json(self, tmp_path, capsys):
        sample = self.write_sample(tmp_path)
        out = tmp_path / "report.json"
        code = q.main(["--sample", str(sample), "--season", "2036", "--json", str(out)])
        assert code == 0
        text = capsys.readouterr().out
        assert "gates (AGENT_WIRE_VOICE_PLAN §2.6" in text
        assert "distinct two-word openers, REACTION" in text
        assert "FAIL" in text and "overall: FAIL" in text
        report = json.loads(out.read_text())
        assert report["source"] == str(sample) and report["season"] == 2036
        assert report["posts"] == 6
        assert report["passed"] is False
        assert {g["gate"] for g in report["gates"]} == {
            "distinct two-word openers, REACTION", "forward-looking share", "posts citing 3+ numbers"}

    def test_season_and_weeks_scope_a_sample(self, tmp_path):
        sample = self.write_sample(tmp_path)
        posts = q.scope_posts(q.load_sample(str(sample)), 2036, (1, 1))
        assert len(posts) == 4
        assert q.scope_posts(q.load_sample(str(sample)), 2035) == []

    def test_require_pass_sets_the_exit_code(self, tmp_path):
        sample = self.write_sample(tmp_path)
        assert q.main(["--sample", str(sample), "--season", "2036", "--require-pass"]) == 1
        lenient = tmp_path / "lenient.json"
        lenient.write_text(json.dumps({"min_distinct_openers": {"REACTION": 0.5}, "max_share_3plus_numbers": 0.2}))
        assert q.main(["--sample", str(sample), "--season", "2036", "--thresholds", str(lenient),
                       "--require-pass"]) == 0

    def test_an_empty_selection_passes_with_na_and_the_reason(self, tmp_path, capsys):
        """JR, 2026-11-19: no data is not a failed gate; the report says n/a, says why, and --require-pass exits 0."""
        sample = self.write_sample(tmp_path)
        out = tmp_path / "empty.json"
        assert q.main(["--sample", str(sample), "--season", "2040", "--require-pass", "--json", str(out)]) == 0
        text = capsys.readouterr().out
        assert "overall: n/a — no gate has data" in text
        assert "empty selection is not a failure" in text
        report = json.loads(out.read_text())
        assert report["posts"] == 0 and report["passed"] is None
        assert report["empty_selection"] is True
        assert all(g["passed"] is None for g in report["gates"])

    def test_a_short_gate_still_fails_where_an_empty_selection_passes(self, tmp_path):
        """The other half of the rule: an empty scope passes, a scope with posts that misses a gate still exits 1."""
        sample = self.write_sample(tmp_path)
        empty = q.main(["--sample", str(sample), "--season", "2040", "--require-pass"])
        full = q.main(["--sample", str(sample), "--season", "2036", "--require-pass"])
        assert empty == 0 and full == 1

    def test_source_is_required(self):
        with pytest.raises(SystemExit) as exc:
            q.main(["--season", "2036"])
        assert exc.value.code == 2

    def test_a_sample_holds_posts(self, tmp_path):
        empty = tmp_path / "empty.json"
        empty.write_text(json.dumps({"posts": []}))
        with pytest.raises(ValueError, match="no posts"):
            q.load_sample(str(empty))


# ------------------------------------------- the S5 baseline needs its own source (audit f9d4e6f5, HIGH) ---
DB_COLUMNS = ("season", "week", "post_kind", "content", "persona", "agent_id")
TARGET_DSN = "host=localhost dbname=madden_2036 user=postgres password=hunter2xyz"
ARCHIVE_DSN = "host=localhost dbname=madden_archive user=postgres password=S3cret-arch"


def _letters(n: int) -> str:
    """A distinct all-letter word for an index (digits collapse in two_word_opener, letters do not)."""
    out = ""
    n += 1
    while n:
        n, remainder = divmod(n - 1, 26)
        out += chr(ord("a") + remainder)
    return out


def s5_archive_posts():
    """An archive population whose per-kind counts match S5_BASELINE exactly (801 posts, 317/72/40 openers)."""
    out = []
    for kind, (total, openers) in q.S5_BASELINE.items():
        for i in range(total):
            out.append(post(f"{_letters(i if i < openers else i % openers)} play", kind=kind,
                            agent="ARCHIVE", season=2035, week=1))
    return out


class FakeDescription:
    def __init__(self, name):
        self.name = name


class FakeCursor:
    def __init__(self, rows, fail=False):
        self.rows, self.fail = rows, fail
        self.description = [FakeDescription(c) for c in DB_COLUMNS]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        if self.fail and sql.lstrip().upper().startswith("SELECT"):
            raise q.SchemaMissing('relation "news_feed" does not exist')

    def fetchall(self):
        return [tuple(row.get(c) for c in DB_COLUMNS) for row in self.rows]


class FakeConn:
    """One fake read-only connection: records whether it was closed and what it returned."""

    def __init__(self, rows=None, fail=False):
        self.rows, self.fail = rows or [], fail
        self.autocommit = False
        self.closed = False

    def cursor(self):
        return FakeCursor(self.rows, self.fail)

    def close(self):
        self.closed = True


class TestArchiveSource:
    """The audit's HIGH: a DB run re-read its own database, unfiltered, and called it the archive."""

    def write(self, tmp_path, name, posts):
        path = tmp_path / name
        path.write_text(json.dumps({"posts": posts}))
        return path

    def target_posts(self):
        return [post("we lost again", kind="REACTION", agent="A"),
                post("defense is cooked", kind="REACTION", agent="B")]

    def test_the_baseline_comes_from_the_archive_sample_not_the_target(self, tmp_path):
        target = self.write(tmp_path, "target.json", self.target_posts())
        archive = self.write(tmp_path, "archive.json", s5_archive_posts())
        out = tmp_path / "report.json"
        assert q.main(["--sample", str(target), "--baseline-sample", str(archive), "--season", "2036",
                       "--json", str(out)]) == 0
        report = json.loads(out.read_text())
        assert report["posts"] == 2                                    # the target is the target...
        assert report["baseline"]["available"] is True
        assert report["baseline"]["source"] == str(archive)            # ...the baseline is the archive
        assert report["baseline"]["posts"] == sum(n for n, _ in q.S5_BASELINE.values()) == 801
        assert report["baseline"]["posts"] != report["posts"]
        for kind, (expected_posts, expected_openers) in q.S5_BASELINE.items():
            check = report["baseline"]["checks"][kind]
            assert check["posts"] == expected_posts and check["openers"] == expected_openers
            assert check["match"] is True
        assert report["baseline"]["by_kind"]["REACTION"]["posts"] == 553
        assert report["comparison"]                                     # the per-gate comparison is kept

    def test_a_sample_without_a_baseline_sample_is_explicitly_unavailable(self, tmp_path, capsys):
        target = self.write(tmp_path, "target.json", self.target_posts())
        out = tmp_path / "report.json"
        assert q.main(["--sample", str(target), "--season", "2036", "--json", str(out)]) == 0
        report = json.loads(out.read_text())
        assert report["posts"] == 2
        assert report["baseline"]["available"] is False
        assert "--archive-db" in report["baseline"]["why"] and "--baseline-sample" in report["baseline"]["why"]
        assert "checks" not in report["baseline"] and "comparison" not in report
        assert "S5 baseline was not measured" in capsys.readouterr().out

    def test_a_db_run_reads_the_archive_through_its_own_connection(self, tmp_path, monkeypatch, capsys):
        psycopg = pytest.importorskip("psycopg")
        target_rows = self.target_posts()
        archive_rows = s5_archive_posts()
        conns = []

        def fake_connect(dsn):
            conn = FakeConn(target_rows if not conns else archive_rows)
            conns.append(conn)
            return conn

        monkeypatch.setattr(psycopg, "connect", fake_connect)
        out = tmp_path / "report.json"
        assert q.main(["--db", TARGET_DSN, "--archive-db", ARCHIVE_DSN, "--season", "2036",
                       "--json", str(out)]) == 0
        assert len(conns) == 2 and all(c.closed for c in conns)          # two sources, both closed
        assert conns[1].rows is archive_rows                             # the baseline came from the second
        report = json.loads(out.read_text())
        assert report["posts"] == 2
        assert report["baseline"]["available"] is True
        assert report["baseline"]["source"] == "madden_archive@localhost"
        assert report["baseline"]["posts"] == 801
        assert all(c["match"] for c in report["baseline"]["checks"].values())
        assert report["comparison"]
        text = out.read_text()
        assert "hunter2xyz" not in text and "S3cret-arch" not in text and "password=" not in text
        assert "madden_2036@localhost" in text
        capsys.readouterr()

    def test_a_db_run_without_an_archive_db_never_invents_a_baseline(self, tmp_path, monkeypatch, capsys):
        psycopg = pytest.importorskip("psycopg")
        conns = []

        def fake_connect(dsn):
            conns.append(FakeConn(self.target_posts()))
            return conns[-1]

        monkeypatch.setattr(psycopg, "connect", fake_connect)
        out = tmp_path / "report.json"
        assert q.main(["--db", TARGET_DSN, "--season", "2036", "--json", str(out)]) == 0
        assert len(conns) == 1                                           # its own database is not read twice
        report = json.loads(out.read_text())
        assert report["posts"] == 2
        assert report["baseline"]["available"] is False
        assert "checks" not in report["baseline"] and "comparison" not in report
        printed = capsys.readouterr().out
        assert "S5 baseline was not measured" in printed
        assert "--archive-db" in printed and "--baseline-sample" in printed
        assert "hunter2xyz" not in out.read_text()

    def test_a_missing_schema_is_readable_report_only_and_has_no_fake_baseline(self, tmp_path, monkeypatch, capsys):
        psycopg = pytest.importorskip("psycopg")
        monkeypatch.setattr(psycopg, "connect", lambda dsn: FakeConn(fail=True))
        out = tmp_path / "report.json"
        assert q.main(["--db", TARGET_DSN, "--json", str(out)]) == 0     # report-only, exit 0
        report = json.loads(out.read_text())
        assert report["missing"] and report["posts"] == 0
        assert report["baseline"]["available"] is False
        assert "checks" not in report["baseline"] and "comparison" not in report
        printed = capsys.readouterr().out
        assert "cannot read news_feed" in printed
        assert "hunter2xyz" not in out.read_text() and "password=" not in out.read_text()

    def test_an_archive_db_without_the_schema_is_unavailable_not_the_target(self, tmp_path, monkeypatch):
        psycopg = pytest.importorskip("psycopg")
        calls = []

        def fake_connect(dsn):
            calls.append(dsn)
            return FakeConn(self.target_posts(), fail=len(calls) > 1)

        monkeypatch.setattr(psycopg, "connect", fake_connect)
        out = tmp_path / "report.json"
        assert q.main(["--db", TARGET_DSN, "--archive-db", ARCHIVE_DSN, "--season", "2036",
                       "--json", str(out)]) == 0
        assert len(calls) == 2
        report = json.loads(out.read_text())
        assert report["posts"] == 2
        assert report["baseline"]["available"] is False
        assert "madden_archive@localhost" in report["baseline"]["why"]
        assert "S3cret-arch" not in out.read_text()

    def test_an_archive_db_equal_to_the_target_is_refused(self, monkeypatch, capsys):
        """JR, 2026-11-19: one database may not be both the target and its own archive (M-2058 N4)."""
        psycopg = pytest.importorskip("psycopg")
        calls = []
        monkeypatch.setattr(psycopg, "connect", lambda dsn: calls.append(dsn) or FakeConn(self.target_posts()))
        with pytest.raises(SystemExit) as exc:
            q.main(["--db", TARGET_DSN, "--archive-db", TARGET_DSN, "--season", "2036"])
        assert exc.value.code == 2
        error = capsys.readouterr().err
        assert "same database" in error and "madden_2036@localhost" in error
        assert calls == []                                   # refused before any connection, never a self-comparison

    def test_the_same_database_written_differently_is_still_the_same_database(self):
        """Key order, whitespace, quoting, the user and the password are not part of a database's identity."""
        assert q.same_database(TARGET_DSN, TARGET_DSN)
        assert q.same_database(TARGET_DSN, "  password=other   dbname=madden_2036  user=postgres\n host=localhost ")
        assert q.same_database(TARGET_DSN, "postgresql://postgres:secret@localhost/madden_2036")
        assert q.same_database("host=localhost dbname=x", "dbname=x")
        assert not q.same_database(TARGET_DSN, ARCHIVE_DSN)
        assert not q.same_database("host=other dbname=madden_2036", TARGET_DSN)
        assert not q.same_database(TARGET_DSN, "")

    def test_the_archive_must_name_a_database_other_than_the_targets(self, monkeypatch, capsys):
        """The CLI refusal covers the same DSN written in a different order, before any connection."""
        psycopg = pytest.importorskip("psycopg")
        calls = []
        monkeypatch.setattr(psycopg, "connect", lambda dsn: calls.append(dsn) or FakeConn(self.target_posts()))
        reordered = "dbname=madden_2036   host=localhost user=postgres password=S3cret-arch"
        with pytest.raises(SystemExit) as exc:
            q.main(["--db", TARGET_DSN, "--archive-db", reordered, "--season", "2036"])
        assert exc.value.code == 2 and calls == []
        assert "same database" in capsys.readouterr().err


