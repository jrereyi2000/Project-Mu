-- A player's first league season, stamped once (NEW-1 Option 1, M-4237; engines/rookie_rule.py).
--
-- `player_seasons.years_of_experience` is a capture-time snapshot and an offseason load used to overwrite a
-- finished season's row with the coming year's value, so no stored number decided "rookie" once two rollovers had
-- passed (M-4222 NEW-1, M-4235 NEW-A). The loaders now freeze a finished season's team, age and experience
-- (engines/season_state.py) and the first load that records a player in a season with experience 0 stamps that
-- season here, once and never restamped; the rule reads the stamp and falls back to the neighbouring season's row
-- for players recorded before this column existed. There is no backfill: an existing database keeps the fallback
-- until its seasons are loaded again.
--
-- Apply with:
--   python3 -m db.migrate apply --file 2027_03_06_player_rookie_season.sql

BEGIN;

ALTER TABLE players ADD COLUMN IF NOT EXISTS rookie_season INT;

COMMENT ON COLUMN players.rookie_season IS
    'The player''s first league season, stamped once by the first in-season load that records him at experience 0 '
    '(engines/rookie_rule.py). NULL for a player recorded before the stamp existed: the rule falls back to the '
    'neighbouring season''s row for him.';

COMMIT;
