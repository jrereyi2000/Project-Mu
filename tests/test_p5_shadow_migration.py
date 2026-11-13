"""P5 shadow-observability migration (docs/in_progress/P5_FEATURE_REPORTS_PLAN.md §2.2a, §2.3 items 1-2, U0).

Offline: the two SQL files are text-parsed and driven through a fake cursor; nothing connects to Postgres.
The migration is additive only, `db/init_db.sql` mirrors it column for column, and the generated ledger block
in `db/init_db.sql` records the migration's real sha256.
"""
import hashlib
import pathlib
import re

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "db" / "migrations" / "2027_02_31_p5_shadow_observability.sql"
INIT_DB = ROOT / "db" / "init_db.sql"

VERSION = "2027_02_31_p5_shadow_observability"
FILENAME = "2027_02_31_p5_shadow_observability.sql"
LEDGER = "schema_migrations"


# ------------------------------------------------------------------------------------------------ parsing ---

def _strip_comments(sql):
    """Drop `--` line comments so a header sentence about not using DROP never looks like a DROP."""
    return re.sub(r"--[^\n]*", "", sql)


def _split_top_level(text, sep=","):
    """Split on `sep` only at paren depth 0, so a CHECK (scope IN (...)) keeps its commas."""
    parts, depth, start = [], 0, 0
    for i, ch in enumerate(text):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif ch == sep and depth == 0:
            parts.append(text[start:i])
            start = i + 1
    parts.append(text[start:])
    return parts


def _statements(sql):
    return [s.strip() for s in _strip_comments(sql).split(";") if s.strip()]


def _table_body(sql, table):
    """The text between `CREATE TABLE [IF NOT EXISTS] <table> (` and its matching `);`."""
    pattern = re.compile(rf"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?{re.escape(table)}\s*\(", re.IGNORECASE)
    match = pattern.search(sql)
    assert match, f"no CREATE TABLE for {table}"
    depth, i = 1, match.end()
    while depth and i < len(sql):
        if sql[i] == "(":
            depth += 1
        elif sql[i] == ")":
            depth -= 1
        i += 1
    return sql[match.end():i - 1]


def _columns(sql, table):
    """Ordered [(name, normalized definition)] for a table, plus its constraint clauses."""
    body = _strip_comments(_table_body(sql, table))
    columns, constraints = [], []
    for part in _split_top_level(body):
        part = " ".join(part.split())
        if not part:
            continue
        if re.match(r"(PRIMARY\s+KEY|UNIQUE|CHECK|CONSTRAINT|FOREIGN\s+KEY)\b", part, re.IGNORECASE):
            constraints.append(part)
            continue
        name, _, definition = part.partition(" ")
        columns.append((name, definition))
    return columns, constraints


def _norm(text):
    return " ".join(text.lower().split())


class FakeCursor:
    """A cursor that only remembers the DDL it was handed - no connection, no server."""

    def __init__(self, existing=()):
        self.tables = {name: 0 for name in existing}
        self.statements = []
        self.create_attempts = []

    def execute(self, sql, params=None):
        self.statements.append(" ".join(sql.split()))
        for statement in _statements(sql):
            head = statement.split(None, 3)
            if head and head[0].upper() == "CREATE":
                created = re.search(
                    r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?([a-z_][a-z0-9_]*)", statement, re.IGNORECASE)
                if created:
                    self.create_attempts.append(created.group(1))
                    self.tables.setdefault(created.group(1), 0)
                    self.tables[created.group(1)] += 1

    def fetchone(self):
        return (None,)


def _read(path):
    assert path.exists(), f"missing {path.relative_to(ROOT)}"
    return path.read_text()


def _sha256(path):
    """The ledger's checksum: sha256 over the file with newlines normalized (db/migrate.checksum)."""
    data = path.read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    return hashlib.sha256(data).hexdigest()


# ------------------------------------------------------------------------------ the migration defines them ---

EXPECTED = {
    "personality_shadow_summaries": ["feature", "universe_id", "season", "mode", "summary",
                                     "report_path", "schema_version", "updated_at"],
    "award_ballot_shadows": ["season", "scope", "award_key", "winner_id", "winner_name", "team_id",
                             "position", "points", "votes", "baseline_winner_id", "differs", "tally",
                             "ballot_version", "created_at"],
    "scout_director_shadows": ["draft_season", "step", "team_id", "max_abs_rank_shift",
                               "mean_abs_rank_shift", "top_32_turnover", "top_100_turnover",
                               "report_grade_shifts", "max_abs_bias", "mean_abs_bias", "lens",
                               "created_at"],
}

PRIMARY_KEYS = {
    "personality_shadow_summaries": "PRIMARY KEY (feature, universe_id, season)",
    "award_ballot_shadows": "PRIMARY KEY (season, scope, award_key)",
    "scout_director_shadows": "PRIMARY KEY (draft_season, step, team_id)",
}


def test_migration_file_exists_with_the_plan_name():
    assert MIGRATION.exists(), f"{FILENAME} is the next free migration name for U0"
    assert MIGRATION.name == FILENAME


@pytest.mark.parametrize("table", sorted(EXPECTED))
def test_migration_defines_the_table_and_its_columns_in_spec_order(table):
    sql = _read(MIGRATION)
    columns, constraints = _columns(sql, table)
    assert [name for name, _ in columns] == EXPECTED[table]
    assert _norm(PRIMARY_KEYS[table]) in [_norm(c) for c in constraints]


def test_personality_shadow_summaries_is_counts_only_with_defaults():
    sql = _read(MIGRATION)
    definitions = dict(_columns(sql, "personality_shadow_summaries")[0])
    assert _norm(definitions["feature"]) == "text not null"
    assert _norm(definitions["universe_id"]) == "text not null"
    assert _norm(definitions["season"]) == "int not null"
    assert _norm(definitions["mode"]) == "text not null"
    assert _norm(definitions["summary"]) == "jsonb not null"
    assert _norm(definitions["report_path"]) == "text"
    assert _norm(definitions["schema_version"]) == "int not null default 1"
    assert _norm(definitions["updated_at"]) == "timestamptz not null default now()"


def test_award_ballot_shadows_scope_check_and_nullable_diff_columns():
    sql = _read(MIGRATION)
    definitions = dict(_columns(sql, "award_ballot_shadows")[0])
    assert _norm(definitions["scope"]) == "text not null check (scope in ('awards','all_pro'))"
    for nullable in ("winner_id", "winner_name", "team_id", "position", "points", "votes",
                     "baseline_winner_id", "differs", "tally", "ballot_version"):
        assert "not null" not in _norm(definitions[nullable]), nullable
    assert _norm(definitions["season"]) == "int not null"
    assert _norm(definitions["award_key"]) == "text not null"


def test_scout_director_shadows_keeps_the_diff_columns():
    sql = _read(MIGRATION)
    definitions = dict(_columns(sql, "scout_director_shadows")[0])
    assert _norm(definitions["draft_season"]) == "int not null"
    assert _norm(definitions["step"]) == "int not null"
    assert _norm(definitions["team_id"]) == "int not null"
    assert _norm(definitions["max_abs_rank_shift"]) == "int"
    assert _norm(definitions["mean_abs_rank_shift"]) == "numeric"
    assert _norm(definitions["top_32_turnover"]) == "int"
    assert _norm(definitions["top_100_turnover"]) == "int"
    assert _norm(definitions["report_grade_shifts"]) == "int"
    assert _norm(definitions["max_abs_bias"]) == "numeric"
    assert _norm(definitions["mean_abs_bias"]) == "numeric"
    assert _norm(definitions["lens"]) == "text"
    assert _norm(definitions["created_at"]) == "timestamptz not null default now()"


def test_only_the_three_new_tables_are_created():
    sql = _read(MIGRATION)
    created = re.findall(r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?([a-z_][a-z0-9_]*)", sql, re.IGNORECASE)
    assert sorted(created) == sorted(EXPECTED)


# -------------------------------------------------------------------------------------------------- additive ---

def test_migration_never_drops_or_alters_an_existing_table():
    statements = _statements(_read(MIGRATION))
    offenders = [s for s in statements
                 if re.match(r"(DROP|ALTER|TRUNCATE|UPDATE|DELETE|INSERT)\b", s, re.IGNORECASE)]
    assert not offenders, offenders


def test_migration_is_one_idempotent_transaction():
    sql = _read(MIGRATION)
    statements = _statements(sql)
    assert statements[0].upper() == "BEGIN"
    assert statements[-1].upper() == "COMMIT"
    creates = [s for s in statements if s.upper().startswith("CREATE")]
    assert len(creates) == 3
    assert all("IF NOT EXISTS" in " ".join(s.split()).upper() for s in creates)

    cursor = FakeCursor()
    cursor.execute(sql)
    cursor.execute(sql)               # a replay: IF NOT EXISTS makes it a no-op, and it never errors
    assert all(cursor.tables[name] == 2 for name in EXPECTED)   # attempted twice, created once on the server
    assert set(cursor.tables) == set(EXPECTED)


def test_header_comment_says_report_only_counts():
    sql = _read(MIGRATION)
    header = _norm(sql[:sql.index("BEGIN;")])
    assert "report-only" in header
    assert "counts only" in header
    assert "never decision state" in header, "a report-only table must say it is not decision state"
    for section in ("§2.2a", "§2.3 item 1", "§2.3 item 2"):
        assert section.lower() in header
    assert "report readers" in header


# ------------------------------------------------------------------------------------ mirrored in init_db ---

@pytest.mark.parametrize("table", sorted(EXPECTED))
def test_init_db_defines_the_same_table_and_columns(table):
    migration_columns, migration_constraints = _columns(_read(MIGRATION), table)
    init_columns, init_constraints = _columns(_read(INIT_DB), table)
    assert init_columns == migration_columns
    assert [_norm(c) for c in init_constraints] == [_norm(c) for c in migration_constraints]


def test_init_db_creates_the_tables_with_if_not_exists():
    init = _read(INIT_DB)
    for table in EXPECTED:
        assert re.search(rf"CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+{re.escape(table)}\s*\(", init, re.IGNORECASE)


# ---------------------------------------------------------------------------------------------- ledger row ---

def test_ledger_block_records_the_migration_with_its_real_checksum():
    init = _read(INIT_DB)
    start = init.index("-- >>> MIGRATION LEDGER")
    block = init[start:]
    assert LEDGER in block

    checksum = _sha256(MIGRATION)
    assert re.fullmatch(r"[0-9a-f]{64}", checksum)
    row = f"('{VERSION}', '{FILENAME}', '{checksum}', 'init_db.sql')"
    assert row in block, f"ledger row missing or checksum drifted: {row}"

    # The row's shape is exactly the generated one: version, filename, 64-hex sha256, source.
    pattern = re.compile(
        rf"\('{re.escape(VERSION)}', '{re.escape(FILENAME)}', '([0-9a-f]{{64}})', 'init_db\.sql'\)")
    match = pattern.search(block)
    assert match and match.group(1) == checksum
    assert _sha256(MIGRATION) != "0" * 64
