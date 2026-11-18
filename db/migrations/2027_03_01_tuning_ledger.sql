-- The tuning ledger (CLOSE_OUT_CHECKLIST P6-03; P6-05 freezes against it).
--
-- Every frozen constant gets one row per version: its value, its declared type and unit, the report or receipt
-- that justifies it and the run that set it. The table is the change-control record, not engine state: no engine
-- reads it to make a move, nothing here changes a constant, and the only writers are the tuning ledger's own
-- store (engines/tuning/tuning_ledger.py) and its CLI (python3 -m tools.tuning_ledger).
--
-- Contract:
--   tuning_ledger          one row per (constant_name, version) - UNIQUE (constant_name, version). Recording the
--                          same pair twice is refused unless the writer replaces it in place (--replace), and a
--                          frozen version can never be replaced. `value` is the canonical text of the number,
--                          flag or enum member (a float is recorded 0.60 -> 0.6); `value_type` is the declared
--                          type the writer validated it against. `report_path` and `run_label` are what the run
--                          passed, never inferred.
--   tuning_ledger_freezes  one row per frozen version (P6-05's declaration). A version is frozen whole, so the
--                          declaration needs no per-constant rows here.
--
-- Latest version of each constant: `tuning_ledger_latest`, indexed on (constant_name, set_at DESC, id DESC).
--
-- Additive only: no DROP or ALTER of an existing table, no existing row is read or changed, no backfill.
-- Idempotent: a replay creates nothing and changes nothing. Seeds nothing - the ledger is empty until a constant
-- is recorded. Run ./db/backup_db.sh first. Apply with:
--   docker exec -i madden-db psql -U postgres -d madden -v ON_ERROR_STOP=1 < db/migrations/2027_03_01_tuning_ledger.sql

BEGIN;

CREATE TABLE IF NOT EXISTS tuning_ledger (
    id            SERIAL PRIMARY KEY,
    constant_name TEXT NOT NULL,
    value         TEXT NOT NULL,
    value_type    TEXT NOT NULL CHECK (value_type IN ('int', 'float', 'bool', 'enum')),
    unit          TEXT,
    version       TEXT NOT NULL,
    season        INT,
    scope         TEXT,
    report_path   TEXT,
    run_label     TEXT,
    set_by        TEXT NOT NULL,
    set_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    note          TEXT,
    CONSTRAINT tuning_ledger_one_row_per_version UNIQUE (constant_name, version)
);

-- The latest row per constant: newest set_at wins, ties broken by id.
CREATE INDEX IF NOT EXISTS tuning_ledger_latest
    ON tuning_ledger (constant_name, set_at DESC, id DESC);

CREATE TABLE IF NOT EXISTS tuning_ledger_freezes (
    version     TEXT PRIMARY KEY,
    frozen_by   TEXT NOT NULL,
    frozen_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    report_path TEXT,
    run_label   TEXT,
    note        TEXT
);

COMMIT;
