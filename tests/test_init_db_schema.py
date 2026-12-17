"""db/init_db.sql builds a new franchise database (db/seed_clean_db.py), so every table, index and view a
migration creates must also be in it (PROJECT_SPEC §3)."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CREATE = re.compile(
    r"create\s+(table|(?:unique\s+)?index|(?:or\s+replace\s+)?view)\s+(?:if\s+not\s+exists\s+)?([a-z_][a-z0-9_]*)")

# The four history-backfill schema migrations keep their .sql files for existing databases' schema_migrations
# ledger (Q5 conservative, REPO_HYGIENE_PLAN U14), but their dead staging tables/indexes were dropped from
# db/init_db.sql: a fresh build must not create them. The exemption is keyed by (migration file, object name) so
# only those four files' creates are skipped, and 2027_03_09_drop_obsolete_history_staging.sql drops the same
# objects on databases migrated before U14 (JR option (a), audit-cp M-5181 F1).
DROPPED_OBSOLETE_HISTORY_TABLES = {
    "player_career_totals", "history_candidates", "history_team_seasons",
    "history_player_runs", "history_players", "history_player_lines",
}
DROPPED_OBSOLETE_HISTORY_INDEXES = {"player_career_totals_player", "player_career_totals_by_player"}
DROPPED_OBSOLETE_HISTORY_OBJECTS = {
    ("2026_12_26_player_career_totals.sql", "player_career_totals"),
    ("2026_12_26_player_career_totals.sql", "player_career_totals_player"),
    ("2026_12_26_player_career_totals.sql", "player_career_totals_by_player"),
    ("2026_12_28_history_team_arc.sql", "history_candidates"),
    ("2026_12_28_history_team_arc.sql", "history_team_seasons"),
    ("2026_12_29_history_player_lines.sql", "history_player_runs"),
    ("2026_12_29_history_player_lines.sql", "history_players"),
    ("2026_12_29_history_player_lines.sql", "history_player_lines"),
}
DROP_HISTORY_STAGING_MIGRATION = "2027_03_09_drop_obsolete_history_staging.sql"
REMOVED_PY_MIGRATIONS = (
    "2026_10_24_player_id_keys.py", "2026_10_27_name_casing.py",
    "2026_11_21_rename_colliding_players.py", "2026_11_22_rename_colliding_prospects.py",
    "migrate_db.py", "migrate_player_stats.py", "migrate_season_stats.py", "migrate_super_bowl_week.py",
)


def test_every_migration_object_is_in_init_db():
    init = (ROOT / "db" / "init_db.sql").read_text().lower()
    missing = []
    for path in sorted((ROOT / "db" / "migrations").glob("*.sql")):
        for kind, name in CREATE.findall(path.read_text().lower()):
            if (path.name, name) in DROPPED_OBSOLETE_HISTORY_OBJECTS:
                continue
            noun = kind.split()[-1]
            if not re.search(rf"\b{noun}\s+(if\s+not\s+exists\s+)?{name}\b", init):
                missing.append(f"{path.name}: {kind} {name}")
    assert not missing, "not in db/init_db.sql:\n" + "\n".join(missing)


def test_dead_history_tables_and_obsolete_py_migrations_are_removed():
    init = (ROOT / "db" / "init_db.sql").read_text().lower()
    for name in sorted(DROPPED_OBSOLETE_HISTORY_TABLES | DROPPED_OBSOLETE_HISTORY_INDEXES):
        assert not re.search(rf"\b(?:table|index)\s+(?:if\s+not\s+exists\s+)?{name}\b", init), name
    for name in REMOVED_PY_MIGRATIONS:
        assert not (ROOT / "db" / "migrations" / name).exists(), name
    assert (ROOT / "db" / "migrations" / "2027_02_22_backfill_applied_refs.py").exists()


def test_drop_migration_removes_exactly_the_dropped_history_objects():
    text = (ROOT / "db" / "migrations" / DROP_HISTORY_STAGING_MIGRATION).read_text().lower()
    tables = set(re.findall(r"\bdrop\s+table\s+if\s+exists\s+([a-z_][a-z0-9_]*)", text))
    indexes = set(re.findall(r"\bdrop\s+index\s+if\s+exists\s+([a-z_][a-z0-9_]*)", text))
    assert tables == DROPPED_OBSOLETE_HISTORY_TABLES
    assert indexes == DROPPED_OBSOLETE_HISTORY_INDEXES


def test_personality_core_events_carry_the_extension_rule():
    """2027_01_29 replaced the one-change-a-season UNIQUE with a partial index on evolution rows."""
    init = " ".join((ROOT / "db" / "init_db.sql").read_text().split())
    table = init[init.index("CREATE TABLE IF NOT EXISTS persona_core_events"):]
    table = table[:table.index(");")]
    assert "UNIQUE (persona_type, persona_id, season)" not in table
    assert "seq BIGINT GENERATED ALWAYS AS IDENTITY" in table
    assert ("CREATE UNIQUE INDEX IF NOT EXISTS persona_core_events_one_evolution_per_season "
            "ON persona_core_events (persona_type, persona_id, season) WHERE kind = 'evolution'") in init
