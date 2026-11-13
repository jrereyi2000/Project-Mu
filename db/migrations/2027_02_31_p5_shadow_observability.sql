-- Shadow-observability tables for the feature reports
-- (docs/in_progress/P5_FEATURE_REPORTS_PLAN.md §2.2a and §2.3 items 1-2, unit U0).
--
-- Three additive tables record what a shadow run would have decided, so a feature report can be read back
-- from the tuning database alone (verify_output/ files are git-ignored, overwritten each season and invisible
-- from another machine). These are report-only counts and shadow diffs: they are never decision state, no
-- engine reads these tables to make a move, and the only consumers are the report readers
-- (engines/tuning/feature_readers_*.py, read by feature_compare.py).
--
--   personality_shadow_summaries  one row per feature, universe and season. Written by
--                                personality/shadow_summary.py after watch_save.py rolls a shadow step back.
--                                `summary` holds COUNTS ONLY (checked, applied/would-apply, drawn_out, blocked,
--                                kept/replaced, per-tick trade-request counts) - never the decisions, choices or
--                                persona rows needed to replay them. `mode` records which mode produced them.
--                                Spec: §2.2a. Rollback: DROP TABLE.
--   award_ballot_shadows         one row per season, scope (AWARDS/ALL_PRO) and award. Written by
--                                newsroom/award_ballots.run_ballot_shadow through
--                                pipeline/weekly_capture.step_media_voters at Week 19 (All-Pro) and Week 22
--                                (awards) in shadow. `differs` compares the shadow winner with the baseline
--                                winner still written by the active path. `awards` is never touched.
--                                Spec: §2.3 item 1. Rollback: DROP TABLE.
--   scout_director_shadows       one row per draft season, step and team. Written by
--                                engines/scouting_engine.default_extras in directors_mode='shadow', from the
--                                counterfactual director-leaned board and report computed on copies; the live
--                                scout_team_boards and scout_reports rows stay byte-for-byte neutral.
--                                Spec: §2.3 item 2. Rollback: DROP TABLE.
--
-- Additive only: no DROP or ALTER of an existing table, no existing row is read or changed, no backfill.
-- Idempotent: a replay creates nothing and changes nothing. Run ./db/backup_db.sh first. Apply with:
--   docker exec -i madden-db psql -U postgres -d madden -v ON_ERROR_STOP=1 < db/migrations/2027_02_31_p5_shadow_observability.sql

BEGIN;

-- One compact summary row per feature-season, written after the shadow rollback (§2.2a). Counts only.
CREATE TABLE IF NOT EXISTS personality_shadow_summaries (
    feature        TEXT NOT NULL,          -- evolution | focus_refresh | trade_requests (personality feature key)
    universe_id    TEXT NOT NULL,          -- persona_lifecycle_universes.universe_id
    season         INT NOT NULL,
    mode           TEXT NOT NULL,          -- shadow | active, the mode that produced the counts
    summary        JSONB NOT NULL,         -- counts only; trade_requests keeps a per-tick map
    report_path    TEXT,                   -- the .md report beside it, when one was written
    schema_version INT NOT NULL DEFAULT 1,
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (feature, universe_id, season)
);

-- Shadow consensus winners beside the untouched `awards` table (§2.3 item 1).
CREATE TABLE IF NOT EXISTS award_ballot_shadows (
    season             INT NOT NULL,
    scope              TEXT NOT NULL CHECK (scope IN ('AWARDS','ALL_PRO')),
    award_key          TEXT NOT NULL,
    winner_id          TEXT,
    winner_name        TEXT,
    team_id            INT,
    position           TEXT,
    points             NUMERIC,
    votes              INT,
    baseline_winner_id TEXT,               -- the `awards` winner tonight, for the diff
    differs            BOOLEAN,            -- shadow winner != baseline winner
    tally              JSONB,              -- the consensus tally the shadow ballot produced
    ballot_version     TEXT,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (season, scope, award_key)
);

-- Counterfactual director-leaned board/report diffs per team and draft step (§2.3 item 2).
CREATE TABLE IF NOT EXISTS scout_director_shadows (
    draft_season        INT NOT NULL,
    step                INT NOT NULL,
    team_id             INT NOT NULL,
    max_abs_rank_shift  INT,
    mean_abs_rank_shift NUMERIC,
    top_32_turnover     INT,               -- players entering/leaving the leaned top 32
    top_100_turnover    INT,
    report_grade_shifts INT,               -- report grades the director bias would have moved
    max_abs_bias        NUMERIC,
    mean_abs_bias       NUMERIC,
    lens                TEXT,              -- the director lens the counterfactual applied
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (draft_season, step, team_id)
);

COMMIT;
