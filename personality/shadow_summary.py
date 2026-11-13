"""One report-only summary row per feature-season for the shadow steps that roll back (P5 §2.2a).

`evolution`, `focus_refresh` and `trade_requests` roll their season back in shadow, leaving only a markdown or JSON
file under verify_output/ (git-ignored, overwritten each season, invisible from another machine). This module keeps
the counts in the tuning database so a report can read a season later from the database alone.

  record(conn, feature, universe_id, season, mode, summary, report_path=None, tick=None) -> True | False

The row is counts only, never decision state to replay: no engine imports this module, `summary` carries what the
feature's own report counted (`evolution`/`focus_refresh` the report's `counts`; `trade_requests` a `{tick: counts}`
map), and the table carries the `mode` it was written in. The `.md`/JSON files stay the detailed fallback.

Requires U0's P5 shadow-observability migration (`personality_shadow_summaries`). The caller passes a
connection; record opens its own short transaction on it, commits on success, and never raises: an unmigrated table
is skipped silently, any other error is rolled back and printed as a one-line warning. `tick` is for per-tick
features: the counts go under `{"ticks": {"<tick>": counts}}` and a later tick merges into the same row, so a season
keeps one row per feature.
"""
from __future__ import annotations

TABLE = 'personality_shadow_summaries'

UPSERT = f'''
INSERT INTO {TABLE} (feature, universe_id, season, mode, summary, report_path)
VALUES (%s, %s, %s, %s, %s, %s)
ON CONFLICT (feature, universe_id, season) DO UPDATE SET
  mode = EXCLUDED.mode,
  summary = EXCLUDED.summary,
  report_path = EXCLUDED.report_path,
  updated_at = now()
'''

# A per-tick row keeps every earlier tick: the incoming map is merged into the stored one under `ticks`, and a row
# written before the tick map existed (or with another shape) starts from `{}`.
UPSERT_TICK = f'''
INSERT INTO {TABLE} (feature, universe_id, season, mode, summary, report_path)
VALUES (%s, %s, %s, %s, %s, %s)
ON CONFLICT (feature, universe_id, season) DO UPDATE SET
  mode = EXCLUDED.mode,
  summary = jsonb_set(
    {TABLE}.summary,
    '{{ticks}}',
    (COALESCE({TABLE}.summary -> 'ticks', '{{}}'::jsonb)) || (EXCLUDED.summary -> 'ticks'),
    true),
  report_path = EXCLUDED.report_path,
  updated_at = now()
'''


def _jsonb(value):
    from psycopg.types.json import Jsonb
    return Jsonb(value)


def record(conn, feature, universe_id, season, mode, summary, report_path=None, tick=None):
    """Upsert this season's report-only counts for `feature`. True when written, False when skipped or failed.

    `tick` wraps `summary` as the counts for that tick and merges it with the season's earlier ticks; without it the
    row's summary is replaced (re-running a season overwrites). Never raises and never leaves the caller's connection
    in a failed transaction.
    """
    summary = {} if summary is None else summary
    payload = summary if tick is None else {'ticks': {str(tick): summary}}
    sql = UPSERT if tick is None else UPSERT_TICK
    try:
        with conn.cursor() as cur:
            cur.execute(f"SELECT to_regclass('{TABLE}') IS NULL")
            row = cur.fetchone()
            if row and row[0]:
                conn.rollback()
                return False
            cur.execute(sql, (feature, universe_id, season, mode, _jsonb(payload), report_path))
        conn.commit()
        return True
    except Exception as e:  # noqa: BLE001 - the shadow summary never fails the caller's step
        try:
            conn.rollback()
        except Exception:  # noqa: BLE001
            pass
        print(f'shadow summary not recorded for {feature} {universe_id} season {season}: {e}')
        return False
