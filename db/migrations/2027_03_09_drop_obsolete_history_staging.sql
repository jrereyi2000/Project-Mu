-- Drop the dead history-backfill staging tables and their named indexes (REPO_HYGIENE_PLAN U14; JR Q5
-- conservative follow-up, option (a) on audit-cp M-5181 F1, 2026-12-16).
--
-- U14 removed the table and index creation statements for these six tables and two indexes from
-- db/init_db.sql while keeping the four 2026_12_* .sql migration files and their schema_migrations ledger rows
-- intact. Every database migrated before U14 still has the objects, and `apply` could never close the gap because
-- those migrations are already recorded as applied. This migration drops them on those databases, so a migrated
-- database and a fresh db/init_db.sql build are schema-identical again (P1-03). Nothing in code reads them; the
-- frozen madden_2036 archive is refused by db/migrate.py and keeps its tables.
--
-- Idempotent: IF EXISTS drops nothing on a fresh init_db.sql build or on a replay. Seeds nothing; transactional.
-- Needs 2026_12_26_player_career_totals.sql, 2026_12_28_history_team_arc.sql, 2026_12_29_history_player_lines.sql.
-- Run ./db/backup_db.sh first. Apply with:
--   docker exec -i madden-db psql -U postgres -d madden -v ON_ERROR_STOP=1 < db/migrations/2027_03_09_drop_obsolete_history_staging.sql

BEGIN;

DROP INDEX IF EXISTS player_career_totals_player;
DROP INDEX IF EXISTS player_career_totals_by_player;
DROP TABLE IF EXISTS history_player_lines;
DROP TABLE IF EXISTS history_players;
DROP TABLE IF EXISTS history_player_runs;
DROP TABLE IF EXISTS history_team_seasons;
DROP TABLE IF EXISTS history_candidates;
DROP TABLE IF EXISTS player_career_totals;

COMMIT;
