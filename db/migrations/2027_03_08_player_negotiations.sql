-- Open Madden contract negotiations per player (PersonaNegotiation rows with Status Active), written by
-- pipeline/load_save.py from the save reader's `open_negotiation` (reader_version 12). The GM trade engine reads
-- it so a player in an open contract talk is never offered, accepted or planned in a trade: Madden finishes the
-- talk on the week advance and sets Player.TeamIndex back to the old team while the Roster lists stay moved
-- (FATWINDOW week-2 block, M-4932 / M-4933). One open talk per player and season; additive, seeds nothing.
CREATE TABLE IF NOT EXISTS player_negotiations (
    player_id INT NOT NULL REFERENCES players(id) ON DELETE CASCADE,
    season INT NOT NULL,
    team_id INT REFERENCES teams(id) ON DELETE SET NULL,
    team_index INT,
    status VARCHAR(16) NOT NULL DEFAULT 'Active',
    negotiation_type VARCHAR(48),
    observed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (player_id, season)
);
CREATE INDEX IF NOT EXISTS player_negotiations_season ON player_negotiations (season);
