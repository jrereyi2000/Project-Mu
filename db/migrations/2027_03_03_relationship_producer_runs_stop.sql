-- A tick is not always one stop (audit-cp MED-2 on M-3029).
--
-- `relationship_producer_runs` was keyed (league_id, season, tick, rules_version), but the free-agency stages tick
-- twice: `league_office.OFFSEASON_STOPS` puts FA prep (wave 1) and free agency (wave 2) both at
-- `STAGE_WEEKS[FREE_AGENCY]` = 26. On the P5-02 shadow season week 26 held two real stops (league_office_runs 22
-- and 23, FREE_AGENCY waves 1 and 2) and the second run overwrote the first's receipt, then retracted and
-- re-emitted 1,491 recognitions as corrections. `stop` (the free-agency wave, 1 everywhere else) joins the key, so
-- each stop owns its receipt. Existing rows are stop 1, which is what they were.
--
-- Apply with:
--   python3 -m db.migrate apply --file 2027_03_03_relationship_producer_runs_stop.sql

BEGIN;

ALTER TABLE relationship_producer_runs ADD COLUMN IF NOT EXISTS stop SMALLINT NOT NULL DEFAULT 1
    CHECK (stop >= 1);

-- The old primary key has to go before the new one can be added; both steps are guarded so a re-run is a no-op.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_constraint
                WHERE conrelid = 'relationship_producer_runs'::regclass
                  AND conname = 'relationship_producer_runs_pkey') THEN
        ALTER TABLE relationship_producer_runs DROP CONSTRAINT relationship_producer_runs_pkey;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                    WHERE conrelid = 'relationship_producer_runs'::regclass
                      AND conname = 'relationship_producer_runs_stop_pkey') THEN
        ALTER TABLE relationship_producer_runs
            ADD CONSTRAINT relationship_producer_runs_stop_pkey
            PRIMARY KEY (league_id, season, tick, stop, rules_version);
    END IF;
END $$;

COMMIT;
