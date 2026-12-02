-- Persist CPU free-agency offer refusals (FREE_AGENCY_RESOLUTION_DIAGNOSIS §6 item 3, M-3326).
--
-- A CPU offer whose player ACCEPTs is updated by `pipeline.league_office.record_written`:
-- when `sign_player` (or the pgid lookup) refuses the signing, the offer must not stay `OPEN`
-- and must record why it was refused, so later waves do not re-bid blindly with no trace.
-- Adds nullable `reason TEXT` and extends `contract_offers_status_check` with `REFUSED`.
--
-- Apply with:
--   python3 -m db.migrate apply --file 2027_03_05_contract_offer_refusal.sql

BEGIN;

ALTER TABLE contract_offers ADD COLUMN IF NOT EXISTS reason TEXT;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_constraint
                WHERE conrelid = 'contract_offers'::regclass
                  AND conname = 'contract_offers_status_check') THEN
        ALTER TABLE contract_offers DROP CONSTRAINT contract_offers_status_check;
    END IF;
    ALTER TABLE contract_offers
        ADD CONSTRAINT contract_offers_status_check
        CHECK (status IN ('OPEN','ACCEPTED','REJECTED','COUNTERED','WITHDRAWN','EXPIRED','REFUSED'));
END $$;

COMMIT;
