-- Coach hot seat: the mid-season phase (engines/coach_hot_seat.py `midseason_seat`; PROJECT_SPEC §2.19, JR's rule of
-- 2026-11-17). `2026_12_23_coaching_carousel.sql` admitted only BLACK_MONDAY and PLAYOFF_EXIT in the phase CHECK, so
-- a mid-season firing (phase = 'MIDSEASON') could not be stored; the table's one-row-per-team-and-season shape
-- already holds it (a team fired mid-season is not decided again at Black Monday).
-- Needs 2026_12_22_coach_hot_seat.sql and 2026_12_23_coaching_carousel.sql.
--
-- Run ./db/backup_db.sh first. Idempotent. Apply with:
--   docker exec -i madden-db psql -U postgres -d madden -v ON_ERROR_STOP=1 < db/migrations/2027_03_02_coach_hot_seat_midseason.sql

BEGIN;

ALTER TABLE coach_hot_seat DROP CONSTRAINT IF EXISTS coach_hot_seat_phase_check;
ALTER TABLE coach_hot_seat ADD CONSTRAINT coach_hot_seat_phase_check
    CHECK (phase IN ('BLACK_MONDAY', 'MIDSEASON', 'PLAYOFF_EXIT'));

COMMIT;
