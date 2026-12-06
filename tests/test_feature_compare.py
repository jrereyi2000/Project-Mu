"""engines/tuning/feature_compare.py (P5_FEATURE_REPORTS_PLAN §2.1, §4, U7).

Offline: every case runs on a fake cursor and a `connect` stub, so nothing connects to a database. The tests
cover the report spine's contract:
  * all 20 `personality.features.FEATURES` render in canonical order, `off` → `OFF — not measured`;
  * an enabled feature with missing evidence, a missing reader, a reader error, or a bogus PASS never produces
    a silent pass (INCOMPLETE/NOT_MEASURED with an explicit reason);
  * FAIL beats INCOMPLETE; a D1-D4 `not scorable in P5` band alone does not make the verdict INCOMPLETE, while
    any other missing evidence does;
  * `all_shadow_ready` (P5-14) is True only when all 20 features are `shadow`/`active`, and the readiness line
    says so;
  * `run` writes deterministic features_<S>.md/.json through `connect_read_only` (stubbed), and the CLI handles
    `--no-write`, `--json`, `--outputs-root` and a missing DSN;
  * the committed target file's shape is what the U4-U6 readers consume unchanged.
"""
import datetime as dt
import json
import os

import pytest

from engines.tuning import feature_compare as C
from personality import features as F

SEASON = 2026
LEAGUE = 1287775425
FIXED_NOW = dt.datetime(2026, 3, 1, 12, 0, 0)
SECTION_KEYS = {"feature", "mode", "version", "shadow_since", "status", "metrics", "reasons", "sources"}
METRIC_KEYS = {"key", "label", "value", "target", "status", "note"}
SECTION_STATUSES = {"PASS", "FAIL", "REPORT_ONLY", "NOT_MEASURED", "OFF", "INCOMPLETE"}
METRIC_STATUSES = {"PASS", "FAIL", "REPORT_ONLY", "NOT_MEASURED"}


# ------------------------------------------------------------------------------------------- fake database ---

class FakeCursor:
    """Answers the spine's own reads and the switchboard snapshot; every other SELECT returns no rows.

    `modes` is the personality_feature_modes fixture ({feature: mode}); features it omits read 'off', exactly as
    the switchboard does. `missing_tables` makes every single-parameter to_regclass probe False, so the real
    readers see an empty, unmigrated database.
    """

    def __init__(self, modes=None, *, league_id=LEAGUE, db_name="madden_tune_p5u7", missing_tables=False,
                 shadow_since=(2025, 24)):
        self.modes = dict(modes or {})
        self.league_id = league_id
        self.db_name = db_name
        self.missing_tables = missing_tables
        self.shadow_since = shadow_since
        self.queries = []
        self._rows = []

    def execute(self, sql, params=None):
        text = " ".join(str(sql).split())
        self.queries.append(text)
        params = params or ()
        if "to_regclass" in text:
            if not params:                                    # the league_state probe names its table inline
                self._rows = [(True,)]
            elif len(params) == 1:                            # a reader's table probe
                self._rows = [(not self.missing_tables,)]
            else:                                             # personality.features.tables_ready(TABLES)
                self._rows = [(True,) * len(params)]
        elif "information_schema.columns" in text:
            self._rows = [(1,)]
        elif "FROM league_state" in text:
            self._rows = [] if self.league_id is None else [(self.league_id,)]
        elif "FROM personality_feature_modes" in text:
            self._rows = [(feature, mode, "v1", {}, None, self.shadow_since[0], self.shadow_since[1], "test")
                          for feature, mode in self.modes.items()]
        elif "current_database()" in text:
            self._rows = [(self.db_name,)]
        else:
            self._rows = []
        return None

    def fetchall(self):
        rows, self._rows = self._rows, []
        return rows

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def uses_switchboard(self):
        return any("FROM personality_feature_modes" in q for q in self.queries)


class FakeConn:
    def __init__(self, cur):
        self._cur = cur

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self):
        return self._cur


def connect_to(cur):
    return lambda dsn: FakeConn(cur)


# ------------------------------------------------------------------------------------------ stub readers ---

def metric(key="m", label=None, value=1, target=None, status=C.REPORT_ONLY, note=None):
    return {"key": key, "label": label or key.replace("_", " "), "value": value, "target": target,
            "status": status, "note": note}


def section_of(feature, ctx, *, status=C.REPORT_ONLY, metrics=(), reasons=(), sources=("fake",)):
    return {"feature": feature, "mode": ctx.get("mode"), "version": ctx.get("version"),
            "shadow_since": ctx.get("shadow_since"), "status": status, "metrics": list(metrics),
            "reasons": list(reasons), "sources": list(sources)}


def stub_readers(overrides=None, seen=None):
    """One reader per feature: a REPORT_ONLY telemetry section unless `overrides` names it."""
    overrides = overrides or {}

    def make(feature):
        def reader(cur, ctx):
            if seen is not None:
                seen.append((feature, dict(ctx)))
            return overrides.get(feature, section_of)(feature, ctx)
        return reader

    return {feature: make(feature) for feature in F.FEATURES}


def all_shadow(overrides=None):
    return {feature: (overrides or {}).get(feature, "shadow") for feature in F.FEATURES}


@pytest.fixture
def stub(monkeypatch):
    """Replace the merged reader map; returns a helper that installs overrides and records the ctx seen."""
    def install(overrides=None):
        seen = []
        monkeypatch.setattr(C, "READERS", stub_readers(overrides, seen))
        return seen
    return install


def sections_by_feature(report):
    return {s.feature: s for s in report.sections}


# ---------------------------------------------------------------------------------------------- targets ---

def test_the_committed_targets_file_is_the_p5_policy():
    targets = C.load_targets()
    assert targets["meta"]["schema"] == "mu-feature-targets-v1"
    for decision in ("D1", "D2", "D3", "D4"):
        assert targets["decisions"][decision]["answer"] == "not_scorable_p5", decision
    # the optional bands are present but unset: the readers must see them and invent no gate from them
    assert targets["relationships"] == {"max_capped_pct": None}
    assert targets["profiles"] == {"max_unbound_pct": None}
    assert set(targets["owner_patience"]) == {"hc_flip_rate_max", "gm_flip_rate_max"}
    assert targets["owner_hiring"] == {"shadow_flip_rate_max": None}
    assert targets["coaching_tree_hiring"] == {"shadow_flip_rate_max": None}
    assert targets["media_voters"] == {"differs_share_max": None}


def test_the_readers_consume_the_target_file_unchanged():
    """A null band is REPORT_ONLY in the core and owner readers (not a pass, not a crash)."""
    from engines.tuning import feature_readers_core as core
    from engines.tuning import feature_readers_owners as owners

    targets = C.load_targets()
    assert core._bounded(0.25, targets, "relationships", "max_capped_pct") == (None, C.REPORT_ONLY)
    assert core._bounded(0.10, targets, "profiles", "max_unbound_pct") == (None, C.REPORT_ONLY)
    ctx = {"season": SEASON, "mode": "shadow", "targets": targets}
    m = owners._bound_metric("hc_shadow_flip_rate", "HC flip rate", 0.2, ctx, "owner_patience", "hc_flip_rate")
    assert m["status"] == C.REPORT_ONLY and m["target"] is None


def test_the_merged_reader_map_covers_every_feature():
    assert tuple(C.READERS) == F.FEATURES
    assert len(C.READERS) == 20


# -------------------------------------------------------------------------------------- the 20 features ---

def test_extract_covers_all_twenty_features_in_order(stub):
    stub()
    report = C.extract(FakeCursor(all_shadow()), SEASON, targets={}, outputs_root="/tmp/out",
                       now=FIXED_NOW)
    assert [s.feature for s in report.sections] == list(F.FEATURES)
    assert len(report.sections) == 20
    assert report.season == SEASON and report.db_name == "madden_tune_p5u7" and report.league_id == LEAGUE
    for s in report.sections:
        doc = s.as_dict()
        assert set(doc) == SECTION_KEYS
        assert doc["status"] in SECTION_STATUSES
        for m in doc["metrics"]:
            assert set(m) == METRIC_KEYS and m["status"] in METRIC_STATUSES


def test_extract_passes_the_reader_context(stub):
    seen = stub()
    C.extract(FakeCursor({"producers": "active", "relationships": "shadow"}), SEASON, targets={"x": 1},
              outputs_root="/tmp/sidecars", now=FIXED_NOW)
    ctxs = dict(seen)
    assert ctxs["producers"]["mode"] == "active"
    assert ctxs["relationships"]["mode"] == "shadow"
    assert ctxs["producers"] == {"season": SEASON, "mode": "active", "version": "v1",
                                 "shadow_since": {"season": 2025, "tick": 24}, "targets": {"x": 1},
                                 "outputs_root": "/tmp/sidecars"}


def test_an_off_feature_is_off_not_measured_and_its_reader_never_runs(stub):
    seen = stub()
    modes = all_shadow({"profiles": "off"})
    report = C.extract(FakeCursor(modes), SEASON, targets={}, outputs_root="/tmp/out", now=FIXED_NOW)
    profiles = sections_by_feature(report)["profiles"]
    assert profiles.status == C.OFF and profiles.mode == "off"
    assert profiles.reasons == ["not measured: feature mode is 'off' in personality_feature_modes"]
    assert profiles.metrics == [] and profiles.sources == ["personality_feature_modes"]
    assert "profiles" not in dict(seen)                   # the switchboard answered before any reader
    md = C.format_report(report)
    assert "OFF — not measured" in md
    assert "## 3. profiles — off — OFF" in md
    assert "**OFF — not measured**" in md
    assert report.counts()[C.OFF] == 1


# ----------------------------------------------------------------------------------- no silent passes ---

def test_real_readers_on_an_empty_database_never_pass():
    """All 20 shadow, no tables, no sidecars: every feature is INCOMPLETE with an explicit reason."""
    report = C.extract(FakeCursor(all_shadow(), missing_tables=True), SEASON, targets=C.load_targets(),
                       outputs_root="/nonexistent-mu-sidecars", now=FIXED_NOW)
    assert [s.feature for s in report.sections] == list(F.FEATURES)
    for s in report.sections:
        assert s.status == C.INCOMPLETE, f"{s.feature} silently passed on an empty database"
        assert s.reasons and s.reasons[0].startswith("not measured: "), s.feature
    # no section is a pass or a fail: the hard `0 owner_decisions rows in shadow` cap still holds on an empty
    # database, but it cannot make its feature complete
    assert not [s for s in report.sections if s.status in (C.PASS, C.FAIL)]
    assert report.overall == C.INCOMPLETE
    md = C.format_report(report)
    assert "0 pass, 0 fail, 20 incomplete" in md
    # D1 is recorded, not measured, and the missing league-office evidence still keeps the feature incomplete
    contracts = sections_by_feature(report)["contracts_ambition"]
    band = [m for m in contracts.metrics if m.key == "d1_band"][0]
    assert band.status == C.NOT_MEASURED and "not scorable in P5 (D1)" in band.value


def test_an_unknown_feature_status_is_incomplete(stub):
    stub({"producers": lambda feature, ctx: section_of(feature, ctx, status="MAYBE", metrics=[metric()])})
    report = C.extract(FakeCursor(all_shadow()), SEASON, targets={}, outputs_root="/tmp/out", now=FIXED_NOW)
    producers = sections_by_feature(report)["producers"]
    assert producers.status == C.INCOMPLETE
    assert "unknown status 'MAYBE'" in producers.reasons[0]


def test_a_pass_with_no_passing_metric_is_incomplete(stub):
    stub({"producers": lambda feature, ctx: section_of(feature, ctx, status=C.PASS,
                                                       metrics=[metric(status=C.REPORT_ONLY)])})
    report = C.extract(FakeCursor(all_shadow()), SEASON, targets={}, outputs_root="/tmp/out", now=FIXED_NOW)
    producers = sections_by_feature(report)["producers"]
    assert producers.status == C.INCOMPLETE
    assert "no silent pass" in producers.reasons[0]


def test_a_reader_error_is_incomplete_and_never_fatal(stub):
    def boom(feature, ctx):
        raise RuntimeError("kaboom")
    stub({"producers": boom})
    report = C.extract(FakeCursor(all_shadow()), SEASON, targets={}, outputs_root="/tmp/out", now=FIXED_NOW)
    producers = sections_by_feature(report)["producers"]
    assert producers.status == C.INCOMPLETE
    assert "RuntimeError: kaboom" in producers.reasons[0]
    assert len(report.sections) == 20


def test_a_feature_with_no_reader_is_incomplete(monkeypatch, stub):
    stub()
    readers = dict(C.READERS)
    readers.pop("media_voters")
    monkeypatch.setattr(C, "READERS", readers)
    report = C.extract(FakeCursor(all_shadow()), SEASON, targets={}, outputs_root="/tmp/out", now=FIXED_NOW)
    media = sections_by_feature(report)["media_voters"]
    assert media.status == C.INCOMPLETE
    assert "no reader is registered for media_voters" in media.reasons[0]
    assert len(report.sections) == 20


def test_a_failed_metric_fails_the_report(stub):
    stub({"owner_spending": lambda feature, ctx: section_of(
        feature, ctx, status=C.FAIL, metrics=[metric(status=C.FAIL, note="cash ledger does not balance")])})
    report = C.extract(FakeCursor(all_shadow()), SEASON, targets={}, outputs_root="/tmp/out", now=FIXED_NOW)
    assert report.overall == C.FAIL
    assert "1 fail" in C.format_report(report)


# ------------------------------------------------------------------------------- overall + P5-14 gate ---

def test_a_d_band_alone_does_not_make_the_verdict_incomplete(stub):
    """Every enabled feature complete; one INCOMPLETE only waiting on D2 → COMPLETE, with the reason kept."""
    def d2_only(feature, ctx):
        return section_of(feature, ctx, status=C.INCOMPLETE,
                          metrics=[metric("d2_band", "external holdout band (D2)", "not scorable in P5 (D2)",
                                          None, C.NOT_MEASURED)],
                          reasons=["not measured: not scorable in P5 (D2)"])

    stub({"trade_requests": d2_only})
    modes = all_shadow({"trade_requests": "active"})
    report = C.extract(FakeCursor(modes), SEASON, targets=C.load_targets(), outputs_root="/tmp/out",
                       now=FIXED_NOW)
    assert sections_by_feature(report)["trade_requests"].status == C.INCOMPLETE
    assert report.overall == C.COMPLETE
    md = C.format_report(report)
    assert "**Verdict: COMPLETE**" in md
    assert "not scorable in P5 (D2)" in md


def test_other_missing_evidence_still_makes_the_verdict_incomplete(stub):
    def missing(feature, ctx):
        return section_of(feature, ctx, status=C.INCOMPLETE,
                          metrics=[metric("d2_band", "external holdout band (D2)", "not scorable in P5 (D2)",
                                          None, C.NOT_MEASURED)],
                          reasons=["not measured: not scorable in P5 (D2)",
                                   "not measured: no personality_shadow_summaries ticks"])

    stub({"trade_requests": missing})
    report = C.extract(FakeCursor(all_shadow()), SEASON, targets=C.load_targets(), outputs_root="/tmp/out",
                       now=FIXED_NOW)
    assert report.overall == C.INCOMPLETE


def test_a_fully_off_season_is_incomplete_not_a_vacuous_pass(stub):
    stub()
    report = C.extract(FakeCursor({}), SEASON, targets={}, outputs_root="/tmp/out", now=FIXED_NOW)
    assert report.counts()[C.OFF] == 20 and report.overall == C.INCOMPLETE
    assert report.all_shadow_ready is False
    md = C.format_report(report)
    assert "**P5-14 readiness: all 20 features shadow or active — NO**" in md
    assert "OFF — not measured" in md


@pytest.mark.parametrize("modes,ready", [
    (all_shadow(), True),
    ({feature: "active" for feature in F.FEATURES}, True),
    (all_shadow({"media_voters": "off"}), False),
    (all_shadow({"producers": "off", "media_voters": "active"}), False),
    (all_shadow({"owner_spending": "shadow", "media_voters": "active"}), True),
])
def test_all_shadow_ready_only_when_all_twenty_are_enabled(stub, modes, ready):
    stub()
    report = C.extract(FakeCursor(modes), SEASON, targets={}, outputs_root="/tmp/out", now=FIXED_NOW)
    assert report.all_shadow_ready is ready
    assert report.modes == {feature: modes[feature] for feature in F.FEATURES}
    assert sum(report.mode_counts().values()) == 20
    md = C.format_report(report)
    assert f"**P5-14 readiness: all 20 features shadow or active — {'YES' if ready else 'NO'}**" in md
    for feature in F.FEATURES:
        assert f"{feature}` {modes[feature]}" in md      # the per-feature mode map is rendered


# ---------------------------------------------------------------------------------------- run + CLI ---

def test_run_writes_deterministic_md_and_json(tmp_path, stub):
    stub()
    cur = FakeCursor(all_shadow())
    dsn = "host=localhost dbname=madden_tune_p5u7 user=postgres password=postgres"
    first = C.run(dsn, SEASON, out_dir=str(tmp_path), targets_path=C.TARGETS_DEFAULT,
                  connect=connect_to(cur), now=FIXED_NOW)
    md_one = open(first["paths"]["md"], encoding="utf-8").read()
    json_one = open(first["paths"]["json"], encoding="utf-8").read()
    second = C.run(dsn, SEASON, out_dir=str(tmp_path), targets_path=C.TARGETS_DEFAULT,
                   connect=connect_to(cur), now=FIXED_NOW)
    assert first["paths"] == {"md": str(tmp_path / "features_2026.md"),
                              "json": str(tmp_path / "features_2026.json")}
    assert open(second["paths"]["md"], encoding="utf-8").read() == md_one
    assert open(second["paths"]["json"], encoding="utf-8").read() == json_one

    doc = json.loads(json_one)["report"]
    assert doc["season"] == SEASON and doc["overall"] == C.COMPLETE
    assert [s["feature"] for s in doc["sections"]] == list(F.FEATURES)
    assert doc["modes"] == all_shadow() and doc["all_shadow_ready"] is True
    assert doc["counts"] == {C.PASS: 0, C.FAIL: 0, C.REPORT_ONLY: 20, C.NOT_MEASURED: 0,
                             C.INCOMPLETE: 0, C.OFF: 0}
    assert doc["generated_at"] == FIXED_NOW.isoformat(timespec="seconds")
    assert "# Feature report: season 2026" in md_one
    assert "P5-14 readiness" in md_one
    for i, feature in enumerate(F.FEATURES, 1):
        assert f"## {i}. {feature} —" in md_one


def test_run_writes_no_files_when_write_is_false(tmp_path, stub):
    stub()
    out = C.run("host=localhost dbname=x user=postgres password=postgres", SEASON, out_dir=str(tmp_path),
                connect=connect_to(FakeCursor(all_shadow())), write=False, now=FIXED_NOW)
    assert out["paths"] == {} and list(tmp_path.iterdir()) == []
    assert out["report"].overall == C.COMPLETE


def test_run_propagates_target_file_errors(tmp_path, stub):
    stub()
    cur = FakeCursor(all_shadow())
    dsn = "host=localhost dbname=x user=postgres password=postgres"
    with pytest.raises(FileNotFoundError):
        C.run(dsn, SEASON, targets_path=str(tmp_path / "missing.json"), out_dir=str(tmp_path),
              connect=connect_to(cur), write=False)
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(ValueError):
        C.run(dsn, SEASON, targets_path=str(bad), out_dir=str(tmp_path), connect=connect_to(cur), write=False)
    not_object = tmp_path / "list.json"
    not_object.write_text("[]", encoding="utf-8")
    with pytest.raises(TypeError):
        C.run(dsn, SEASON, targets_path=str(not_object), out_dir=str(tmp_path), connect=connect_to(cur),
              write=False)


def test_cli_no_write_json_and_outputs_root(monkeypatch, capsys, tmp_path):
    seen = []
    monkeypatch.setattr(C, "READERS", stub_readers(seen=seen))
    cur = FakeCursor(all_shadow())
    monkeypatch.setattr(C, "connect_read_only", lambda dsn: FakeConn(cur))
    dsn = "host=localhost dbname=madden_tune_p5u7 user=postgres password=postgres"

    rc = C.main(["--dsn", dsn, "--season", str(SEASON), "--out-dir", str(tmp_path),
                 "--outputs-root", str(tmp_path / "sidecars")])
    captured = capsys.readouterr()
    assert rc == 0
    assert "# Feature report: season 2026" in captured.out
    assert (tmp_path / "features_2026.md").exists() and (tmp_path / "features_2026.json").exists()
    assert seen and all(ctx["outputs_root"] == str(tmp_path / "sidecars") for _f, ctx in seen)

    for path in tmp_path.iterdir():
        path.unlink()
    rc = C.main(["--dsn", dsn, "--season", str(SEASON), "--out-dir", str(tmp_path), "--no-write", "--json"])
    captured = capsys.readouterr()
    assert rc == 0
    doc = json.loads(captured.out)["report"]
    assert doc["season"] == SEASON and len(doc["sections"]) == 20
    assert list(tmp_path.iterdir()) == []


def test_cli_needs_a_dsn(monkeypatch, capsys):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert C.main(["--season", "2026"]) == 2
    assert "no --dsn and no DATABASE_URL" in capsys.readouterr().err


def test_cli_returns_2_without_the_targets_file(monkeypatch, capsys, tmp_path):
    # no readers or connection are reached: the targets load fails first
    monkeypatch.setattr(C, "connect_read_only", lambda dsn: FakeConn(FakeCursor(all_shadow())))
    rc = C.main(["--dsn", "host=localhost dbname=x user=postgres password=postgres", "--season", "2026",
                 "--targets", str(tmp_path / "missing.json"), "--out-dir", str(tmp_path)])
    assert rc == 2
    assert "no feature targets at" in capsys.readouterr().err


# --------------------------------------------------------------------------------------- the markdown ---

def test_format_report_escapes_table_breaking_notes():
    report = C.FeatureReport(season=SEASON, db_name="db", league_id=LEAGUE, all_shadow_ready=False,
                             generated_at="2026-03-01T12:00:00", modes={f: "shadow" for f in F.FEATURES},
                             sections=[C.FeatureSection(
                                 feature="producers", mode="shadow", status=C.REPORT_ONLY,
                                 metrics=[C.FeatureMetric("runs", "Runs", {"a|b": 1}, None, C.REPORT_ONLY,
                                                          "note | with a\nnewline")],
                                 reasons=["kept"], sources=["relationship_producer_runs"])])
    md = C.format_report(report)
    row = [line for line in md.splitlines() if line.startswith("| `runs`")][0]
    assert row.replace("\\|", "").count("|") == 6                # 5 columns, no extra cell
    assert "note \\| with a newline" in row


# ------------------------------------------------ real PostgreSQL: a zero-evidence season is INCOMPLETE ---
# audit F3: the section roll-up only saw a missing table or row set, so four features in shadow with no
# counterfactual evidence printed REPORT_ONLY/PASS and the verdict was COMPLETE.
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _psql(*args, stdin=None):
    import subprocess
    try:
        return subprocess.run(['docker', 'exec', '-i', 'madden-db', 'psql', '-U', 'postgres', *args],
                              input=stdin, capture_output=True)
    except FileNotFoundError:
        return None


@pytest.fixture(scope='module')
def pg():
    import uuid
    name = f'mu_scratch_p5fix_{uuid.uuid4().hex[:10]}'
    made = _psql('-c', f'CREATE DATABASE "{name}"')
    if made is None or made.returncode != 0:
        pytest.skip('no Postgres container madden-db for the real-database test')
    loaded = _psql('-d', name, '-v', 'ON_ERROR_STOP=1',
                   stdin=open(os.path.join(ROOT, 'db', 'init_db.sql'), 'rb').read())
    if loaded.returncode != 0:
        _psql('-c', f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        pytest.skip(f'db/init_db.sql did not load into {name}')
    yield f'host=localhost dbname={name} user=postgres password=postgres'
    _psql('-c', f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def _shadow_only(pg, features):
    psycopg = pytest.importorskip('psycopg')
    with psycopg.connect(pg, autocommit=True) as conn:
        conn.execute("INSERT INTO league_state (id, current_season, madden_league_id) VALUES (1, 2026, 777) "
                     "ON CONFLICT (id) DO UPDATE SET madden_league_id = 777")
        conn.execute('TRUNCATE personality_feature_modes')
        for feature in features:
            conn.execute("INSERT INTO personality_feature_modes (league_id, feature, mode, version, set_by) "
                         "VALUES (777, %s, 'shadow', 'v1', 'test')", (feature,))


def test_real_db_f3_four_features_in_shadow_with_no_receipts_is_incomplete(pg, tmp_path):
    psycopg = pytest.importorskip('psycopg')
    _shadow_only(pg, ['retirement', 'development_opportunity', 'owner_hiring', 'owner_spending'])
    conn = psycopg.connect(pg)
    cur = conn.cursor()
    report = C.extract(cur, SEASON, targets={}, outputs_root=str(tmp_path))
    conn.close()
    assert report.overall == C.INCOMPLETE
    by_feature = {s.feature: s for s in report.sections}
    for feature in ('retirement', 'development_opportunity', 'owner_hiring', 'owner_spending'):
        assert by_feature[feature].mode == 'shadow'
        assert by_feature[feature].status == C.INCOMPLETE, (feature, by_feature[feature].status,
                                                           by_feature[feature].reasons)
        assert any(str(r).startswith('not measured:') for r in by_feature[feature].reasons), feature
    assert by_feature['retirement'].reasons[0].startswith('not measured: no retirement evidence')
    assert 'no owner_spending receipts' in ' '.join(by_feature['owner_spending'].reasons)


def test_real_db_f3_media_voters_without_a_baseline_is_report_only_when_awards_empty_else_incomplete(pg, tmp_path):
    psycopg = pytest.importorskip('psycopg')
    _shadow_only(pg, ['media_voters'])
    with psycopg.connect(pg, autocommit=True) as conn:
        conn.execute('TRUNCATE award_ballot_shadows, award_ballots, awards')
        conn.execute("INSERT INTO award_ballot_shadows (season, scope, award_key, winner_id, differs) "
                     "VALUES (%s, 'ALL_PRO', 'First Team All-Pro:QB:1', 'p:1', NULL)", (SEASON,))
        conn.execute("INSERT INTO award_ballots (season, award, voter, ranking, ballot_version) "
                     "VALUES (%s, 'ALL_PRO:QB', 'ESPN', '[]'::jsonb, 'ballot-v1')", (SEASON,))
    conn = psycopg.connect(pg)
    cur = conn.cursor()
    report = C.extract(cur, SEASON, targets={}, outputs_root=str(tmp_path))
    conn.close()
    section = next(s for s in report.sections if s.feature == 'media_voters')
    assert section.status == C.REPORT_ONLY
    assert any('M-1096 P5 Q2' in r for r in section.reasons)
    assert report.overall == C.COMPLETE

    # Recorded points/votes/tally populates vote_distribution on real PostgreSQL (Decimal -> JSON-safe).
    with psycopg.connect(pg, autocommit=True) as conn:
        conn.execute("INSERT INTO award_ballot_shadows (season, scope, award_key, winner_id, winner_name, points, "
                     "votes, differs, tally) VALUES (%s, 'AWARDS', 'MVP', 'p:1', 'Star', 110, 12, NULL, %s::jsonb)",
                     (SEASON, json.dumps([{"id": 1, "points": 110, "first_place": 12},
                                          {"id": 2, "points": 90, "first_place": 8}])))
    conn = psycopg.connect(pg)
    report_dist = C.extract(conn.cursor(), SEASON, targets={}, outputs_root=str(tmp_path))
    conn.close()
    sec_dist = next(s for s in report_dist.sections if s.feature == 'media_voters')
    vote_dist = next(m for m in sec_dist.metrics if m.key == 'vote_distribution')
    assert vote_dist.status == C.REPORT_ONLY
    assert vote_dist.value['awards']['MVP'] == {
        'points': 110, 'votes': 12, 'points_share': 0.55, 'runner_up_margin': 20, 'first_place_share': 0.6,
    }

    # When an awards baseline exists yet 0 shadow rows carried differs, media_voters stays INCOMPLETE.
    with psycopg.connect(pg, autocommit=True) as conn:
        conn.execute("INSERT INTO awards (season, award_type, player_name) VALUES (%s, 'MVP', 'Live Star')", (SEASON,))
    conn = psycopg.connect(pg)
    cur = conn.cursor()
    report2 = C.extract(cur, SEASON, targets={}, outputs_root=str(tmp_path))
    conn.close()
    section2 = next(s for s in report2.sections if s.feature == 'media_voters')
    assert section2.status == C.INCOMPLETE
    assert any('carry an `awards` baseline' in r for r in section2.reasons)
    assert report2.overall == C.INCOMPLETE


def test_real_db_f3_an_all_not_measured_evolution_row_is_incomplete(pg, tmp_path):
    psycopg = pytest.importorskip('psycopg')
    from personality import shadow_summary
    _shadow_only(pg, ['evolution'])
    conn = psycopg.connect(pg)
    conn.execute('TRUNCATE personality_shadow_summaries')
    conn.commit()
    assert shadow_summary.record(conn, 'evolution', 'mu:test', SEASON, 'shadow',
                                 {'status': 'dry_run', 'counts': {'people': 40}}) is True
    cur = conn.cursor()
    report = C.extract(cur, SEASON, targets={}, outputs_root=str(tmp_path))
    conn.close()
    section = next(s for s in report.sections if s.feature == 'evolution')
    assert section.status == C.INCOMPLETE
    assert report.overall == C.INCOMPLETE


def test_the_backstop_turns_a_zero_evidence_report_only_section_incomplete():
    data = {'feature': 'retirement', 'mode': 'shadow', 'status': 'REPORT_ONLY',
            'metrics': [{'key': 'evaluated', 'label': 'evaluated', 'value': 0, 'status': 'REPORT_ONLY'},
                        {'key': 'flips', 'label': 'flips', 'value': None, 'status': 'NOT_MEASURED',
                         'note': 'not measured: no receipt carries a baseline'}],
            'reasons': [], 'sources': []}
    section = C._section_from_dict('retirement', data, 'shadow', None, None)
    assert section.status == C.INCOMPLETE
    # A D1-D4 band alone stays policy-only and does not trip the backstop.
    policy = {'feature': 'owner_spending', 'mode': 'shadow', 'status': 'REPORT_ONLY',
              'metrics': [{'key': 'cash_to_cap', 'label': 'Cash-to-cap', 'value': 'not scorable in P5 (D4)',
                           'status': 'NOT_MEASURED', 'note': 'not scorable in P5 (D4)'}],
              'reasons': [], 'sources': []}
    assert C._section_from_dict('owner_spending', policy, 'shadow', None, None).status == C.REPORT_ONLY
