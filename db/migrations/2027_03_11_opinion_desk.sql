-- Separate weekly opinion desk ledger (JR D53, docs/in_progress/CPU_OPINION_FIRST_ADDENDUM.md §4/§7;
-- newsroom/opinion_desk.py; PROJECT_SPEC §7.7b).
--
-- The desk runs one short structured call per active account per publication week from a frozen as-of-week
-- facts packet and stores typed, provenance-tagged takes/picks/season calls/relationship signals. It never
-- touches the article slate or article evidence, and it is feature-flagged off by default.
--
-- Two additive tables, no existing row or column is read, changed or backfilled:
--   opinion_desk_cards  one provenance row per account-week card: the frozen facts packet's sha256 hash, the
--                       model and prompt version, the validation status (validated / empty / rejected) and
--                       whether every stored take on the card is voiced-safe. It holds no raw rejected model
--                       text: unvalidated text is never stored.
--   opinion_desk_takes  one typed stance per validated take: text <= 280 chars, subject type/id/name, lean,
--                       confidence, source_fact_ids, source (FACTS_PACKET / ARTICLE / PRESS), facts packet hash,
--                       model/prompt version, validation status, voiced_safe, supersedes/change note, plus the
--                       `agent_memory_entries.id` TAKE row it was written to so existing memory reads and the
--                       6+3+3+summary cap are unchanged. Take text is an opinion and is never article evidence.
--
-- Picks are stored in the existing agent_predictions (article_id NULL, WINNER/SCORE) and graded by existing code;
-- season calls are stored in the existing agent_season_calls (article_id NULL) and graded by grade_season_calls.
-- Idempotent thanks to IF NOT EXISTS. Apply with:
--   docker exec -i madden-db psql -U postgres -d madden -v ON_ERROR_STOP=1 < db/migrations/2027_03_11_opinion_desk.sql

BEGIN;

CREATE TABLE IF NOT EXISTS opinion_desk_cards (
    id SERIAL PRIMARY KEY,
    agent_id VARCHAR(100) NOT NULL,
    person_key VARCHAR(100) NOT NULL,
    archetype VARCHAR(50),
    season INT NOT NULL,
    week INT NOT NULL,
    model VARCHAR(64),
    prompt_version VARCHAR(32) NOT NULL,
    facts_packet_hash VARCHAR(64) NOT NULL,
    validation_status VARCHAR(16) NOT NULL DEFAULT 'validated'
        CHECK (validation_status IN ('validated', 'empty', 'rejected')),
    voiced_safe BOOLEAN NOT NULL DEFAULT TRUE,
    validation JSONB DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (agent_id, season, week)
);
CREATE INDEX IF NOT EXISTS idx_opinion_desk_cards_week ON opinion_desk_cards (season, week);

CREATE TABLE IF NOT EXISTS opinion_desk_takes (
    id SERIAL PRIMARY KEY,
    card_id INT NOT NULL REFERENCES opinion_desk_cards(id) ON DELETE CASCADE,
    agent_id VARCHAR(100) NOT NULL,
    person_key VARCHAR(100) NOT NULL,
    season INT NOT NULL,
    week INT NOT NULL,
    ordinal INT NOT NULL DEFAULT 1,
    memory_entry_id INT REFERENCES agent_memory_entries(id) ON DELETE SET NULL,
    text TEXT NOT NULL,
    subject_type VARCHAR(16) NOT NULL,
    subject_id INT,
    subject_name VARCHAR(160),
    lean SMALLINT NOT NULL DEFAULT 0 CHECK (lean BETWEEN -1 AND 1),
    confidence VARCHAR(16),
    source_fact_ids JSONB DEFAULT '[]'::jsonb,
    source VARCHAR(16) NOT NULL DEFAULT 'FACTS_PACKET'
        CHECK (source IN ('FACTS_PACKET', 'ARTICLE', 'PRESS')),
    facts_packet_hash VARCHAR(64) NOT NULL,
    model VARCHAR(64),
    prompt_version VARCHAR(32) NOT NULL,
    validation_status VARCHAR(16) NOT NULL DEFAULT 'validated' CHECK (validation_status = 'validated'),
    voiced_safe BOOLEAN NOT NULL DEFAULT TRUE,
    supersedes_id INT REFERENCES opinion_desk_takes(id) ON DELETE SET NULL,
    change_note TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (agent_id, season, week, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_opinion_desk_takes_agent ON opinion_desk_takes (agent_id, season, week);
CREATE INDEX IF NOT EXISTS idx_opinion_desk_takes_person ON opinion_desk_takes (person_key, season, week);
CREATE INDEX IF NOT EXISTS idx_opinion_desk_takes_week ON opinion_desk_takes (season, week);

COMMIT;
