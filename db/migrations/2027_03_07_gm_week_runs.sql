-- GM weekly run receipt (`pipeline/weekly_capture.step_gm`; M-4451, M-4479 F1).
--
-- The weekly GM engine pass left no receipt of its own: `step_gm` swallows every exception and returns 0, and the
-- week's fantasy projections are written before it runs, so a week whose GM pass raised or was killed still had
-- projections and A4 read it as complete (RPLY 2028 week 6, audit-c1 M-4446 (b)). `gm_week_runs` is that receipt:
-- one row per (season, week) the weekly GM pass ran, written in its own transaction after `step_gm` commits (so a
-- later failure cannot take it back) or with status FAILED when the pass raised.
--
-- Contract:
--   season      the league year the pass ran for (the caller's season, not the league's current one)
--   week        the engine week it ran at (`gm_trade_engine.league_window`; 24 for an offseason stage)
--   proposals   new proposals the pass stored (0 for a failed pass, and for a leg run that found nothing legal)
--   status      WRITTEN  the pass ran to its commit; the receipt is what A4 accepts as weekly-engine evidence
--               FAILED   the pass raised; the week is named by A4, never counted as evidence
--               SKIPPED  the pass declined on purpose (migration absent, an NFL mirror week, an offseason stage
--                        that already ran); not evidence either
--   detail      the error text of a FAILED pass, or the reason a SKIPPED one was skipped (NULL otherwise)
--   updated_at  when the row was last written; a re-run of the same week replaces the row in place
--
-- Readers: `engines/tuning/decision_compare.read_trade_window_evidence` (A4.in_season) reads status = 'WRITTEN'.
-- Additive only, idempotent: no existing row or table is read or changed. Run ./db/backup_db.sh first. Apply with:
--   docker exec -i madden-db psql -U postgres -d madden -v ON_ERROR_STOP=1 < db/migrations/2027_03_07_gm_week_runs.sql

BEGIN;

CREATE TABLE IF NOT EXISTS gm_week_runs (
    season     INT NOT NULL,
    week       INT NOT NULL,
    proposals  INT NOT NULL DEFAULT 0 CHECK (proposals >= 0),
    status     TEXT NOT NULL CHECK (status IN ('WRITTEN', 'FAILED', 'SKIPPED')),
    detail     TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (season, week)
);

COMMIT;
