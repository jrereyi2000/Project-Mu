-- The roster observation is per stop, like the run it belongs to (audit-cp M-3046 MED-2 LOW-4, M-3062).
--
-- `relationship_roster_observations` was keyed (league_id, season, tick, player_id), but the free-agency stages
-- tick twice: `league_office.OFFSEASON_STOPS` puts FA prep (wave 1) and free agency (wave 2) both at
-- `STAGE_WEEKS[FREE_AGENCY]` = 26. With the tick alone, wave 2's observations overwrote wave 1's, and
-- `sources.previous_observation` (which filtered `tick < T`) gave wave 2 tick 25 as its baseline instead of wave 1.
-- A player signed to B in wave 1 and traded to C in wave 2 was then seen as A -> C: `move_events` rejected the
-- unexplained change as `cause_unknown`, and both the B departure and the C arrival were lost. `stop` (the
-- free-agency wave, 1 everywhere else) joins the key, so each stop keeps its own observation and wave 2 diffs
-- against wave 1. Existing rows are stop 1, which is what they were.
--
-- Apply with:
--   python3 -m db.migrate apply --file 2027_03_04_relationship_roster_observations_stop.sql

BEGIN;

ALTER TABLE relationship_roster_observations ADD COLUMN IF NOT EXISTS stop SMALLINT NOT NULL DEFAULT 1
    CHECK (stop >= 1);

-- The old primary key has to go before the new one can be added; both steps are guarded so a re-run is a no-op.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_constraint
                WHERE conrelid = 'relationship_roster_observations'::regclass
                  AND conname = 'relationship_roster_observations_pkey') THEN
        ALTER TABLE relationship_roster_observations DROP CONSTRAINT relationship_roster_observations_pkey;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                    WHERE conrelid = 'relationship_roster_observations'::regclass
                      AND conname = 'relationship_roster_observations_stop_pkey') THEN
        ALTER TABLE relationship_roster_observations
            ADD CONSTRAINT relationship_roster_observations_stop_pkey
            PRIMARY KEY (league_id, season, tick, stop, player_id);
    END IF;
END $$;

COMMIT;
