-- Canonical quote ledger (JR D54, docs/reference/OPEN_DECISIONS.md D54; docs/reference/T13_GROUNDEDNESS_AUDIT.md §6;
-- newsroom/quote_desk.py + newsroom/quote_ledger.py; PROJECT_SPEC §7.3/§7.7c).
--
-- D54 replaces T-13's quote-invention/voiced-media policy: all named quotes in articles, social, beat and voiced media
-- come from this canonical ledger (head-coach press transcripts plus Mu-owned simulated quote cards generated from
-- frozen facts + speaker voice). Feature-flagged OFF by default (newsroom/config/quote_ledger.json ``enabled: false``
-- and MU_QUOTE_LEDGER_ENABLED); while off, no caller generates or gates against the ledger and behavior is unchanged.
--
-- Two additive tables; no existing row or column is read, changed or backfilled:
--   quote_ledger_cards   one provenance row per Mu-owned non-head-coach speaker card for a team-week: the frozen
--                        facts packet's sha256 hash, model/prompt version, validation status (validated / empty /
--                        rejected), whether the card is voiced-safe, and validation issues. No raw rejected model
--                        text is stored.
--   quote_ledger_quotes  one canonical quote record: speaker identity / type / person key / team, season/week/
--                        event/game/topic, exact quote text, source kind (press_transcript / simulated_availability /
--                        quote_card / gm_trade_rationale / player_statement), provenance (facts packet hash,
--                        transcript conference/turn ids, executed-trade id or player-statement key), validation
--                        status (validated only: unvalidated text is never stored), voiced_safe, supersedes/version/
--                        lifecycle. A partial unique index keeps one active row per source_ref; a changed source
--                        text supersedes the old row (lifecycle='superseded') and inserts version+1.
--                        D59 (JR 2026-12-18) adds the canonical GM trade rationale (executed gm_trade_proposals
--                        rationale_a/b) and public player statement (agent_loop_decisions LEAK) sources; the
--                        migration remains UNAPPLIED until JR's live approval (MU_QUOTE_LEDGER_ENABLED off).
--
-- Idempotent thanks to IF NOT EXISTS. Apply with:
--   docker exec -i madden-db psql -U postgres -d madden -v ON_ERROR_STOP=1 < db/migrations/2027_03_12_quote_ledger.sql

BEGIN;

CREATE TABLE IF NOT EXISTS quote_ledger_cards (
    id SERIAL PRIMARY KEY,
    team_id INT REFERENCES teams(id) ON DELETE SET NULL,
    team_abbr VARCHAR(8) NOT NULL,
    season INT NOT NULL,
    week INT NOT NULL,
    speaker_type VARCHAR(16) NOT NULL CHECK (speaker_type IN ('player', 'coordinator', 'gm')),
    speaker_id INT,
    person_key VARCHAR(100) NOT NULL,
    speaker_name VARCHAR(160) NOT NULL,
    topic VARCHAR(160),
    model VARCHAR(64),
    prompt_version VARCHAR(32) NOT NULL,
    facts_packet_hash VARCHAR(64) NOT NULL,
    validation_status VARCHAR(16) NOT NULL DEFAULT 'validated'
        CHECK (validation_status IN ('validated', 'empty', 'rejected')),
    voiced_safe BOOLEAN NOT NULL DEFAULT TRUE,
    validation JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (team_abbr, season, week, speaker_type, person_key)
);
CREATE INDEX IF NOT EXISTS idx_quote_ledger_cards_week ON quote_ledger_cards (season, week);

CREATE TABLE IF NOT EXISTS quote_ledger_quotes (
    id SERIAL PRIMARY KEY,
    card_id INT REFERENCES quote_ledger_cards(id) ON DELETE SET NULL,
    speaker_type VARCHAR(16) NOT NULL
        CHECK (speaker_type IN ('head_coach', 'player', 'coordinator', 'gm', 'other')),
    speaker_id INT,
    person_key VARCHAR(100) NOT NULL,
    speaker_name VARCHAR(160) NOT NULL,
    team_id INT REFERENCES teams(id) ON DELETE SET NULL,
    team_abbr VARCHAR(8),
    season INT NOT NULL,
    week INT NOT NULL,
    event VARCHAR(40) NOT NULL DEFAULT 'postgame_press'
        CHECK (event IN ('postgame_press', 'weekly_availability', 'quote_card', 'trade_rationale',
                         'player_statement', 'other')),
    game_id INT REFERENCES games(id) ON DELETE SET NULL,
    topic VARCHAR(160),
    quote_text TEXT NOT NULL,
    source_kind VARCHAR(24) NOT NULL
        CHECK (source_kind IN ('press_transcript', 'simulated_availability', 'quote_card',
                               'gm_trade_rationale', 'player_statement')),
    source_ref VARCHAR(160) NOT NULL,
    conference_id INT,
    turn_id INT,
    exchange_id VARCHAR(120),
    facts_packet_hash VARCHAR(64),
    source_fact_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
    validation_status VARCHAR(16) NOT NULL DEFAULT 'validated' CHECK (validation_status = 'validated'),
    voiced_safe BOOLEAN NOT NULL DEFAULT TRUE,
    supersedes_id INT REFERENCES quote_ledger_quotes(id) ON DELETE SET NULL,
    version INT NOT NULL DEFAULT 1,
    lifecycle VARCHAR(12) NOT NULL DEFAULT 'active'
        CHECK (lifecycle IN ('active', 'superseded', 'retired')),
    model VARCHAR(64),
    prompt_version VARCHAR(32),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE UNIQUE INDEX IF NOT EXISTS quote_ledger_quotes_active_source
    ON quote_ledger_quotes (source_ref) WHERE lifecycle = 'active';
CREATE INDEX IF NOT EXISTS idx_quote_ledger_quotes_week ON quote_ledger_quotes (season, week, lifecycle);
CREATE INDEX IF NOT EXISTS idx_quote_ledger_quotes_speaker ON quote_ledger_quotes (person_key, season, week);
CREATE INDEX IF NOT EXISTS idx_quote_ledger_quotes_team ON quote_ledger_quotes (team_id, season, week);

COMMIT;
