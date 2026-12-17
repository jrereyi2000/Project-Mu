-- Staff-moves tree-edge/mentor provenance and persisted tree_shadow columns
-- (docs/in_progress/P5_GAPS_CLOSURE_PLAN.md §2 item 1; T-36 / P5_REPORT_READINESS §4 item 8).
--
-- Six additive nullable columns on staff_moves so a hire's coaching-tree edge and its shadow counterfactual are
-- queryable without digging into the inputs JSONB blob. The carousel still writes inputs for compatibility and
-- older databases keep working from inputs.tree_provenance / inputs.tree_shadow; the feature reader prefers the
-- columns when present and falls back to inputs otherwise.
--   tree_edge     JSONB           full provenance record {mentor_coach, mentor_id, edge_kind, tree_bonus,
--                                 followed_from_hc} when a tree edge contributed to an active hire
--   mentor_coach  TEXT            tree_edge.mentor_coach projection
--   mentor_id     TEXT            tree_edge.mentor_id projection (the mentor's person key)
--   edge_kind     VARCHAR(16)     tree_edge.edge_kind (HC->COORD or SHARED_STAFF)
--   tree_bonus    NUMERIC(6,3)    tree_edge.tree_bonus projection
--   tree_shadow   JSONB           shadow counterfactual {evaluated, flip, picked, tree_pick, edge} for the hire
--
-- Additive only: no existing row is read, changed or backfilled. Idempotent thanks to IF NOT EXISTS. Apply with:
--   docker exec -i madden-db psql -U postgres -d madden -v ON_ERROR_STOP=1 < db/migrations/2027_03_10_staff_moves_tree_provenance.sql

BEGIN;

ALTER TABLE staff_moves ADD COLUMN IF NOT EXISTS tree_edge JSONB;
ALTER TABLE staff_moves ADD COLUMN IF NOT EXISTS mentor_coach TEXT;
ALTER TABLE staff_moves ADD COLUMN IF NOT EXISTS mentor_id TEXT;
ALTER TABLE staff_moves ADD COLUMN IF NOT EXISTS edge_kind VARCHAR(16);
ALTER TABLE staff_moves ADD COLUMN IF NOT EXISTS tree_bonus NUMERIC(6,3);
ALTER TABLE staff_moves ADD COLUMN IF NOT EXISTS tree_shadow JSONB;

COMMIT;
