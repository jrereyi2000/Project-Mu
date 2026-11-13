"""The P3-08 replay must not depend on the physical row order in the database (M-0962 F1).

The engine's search seeds its RNGs per week and then walks `b["teams"]` / `b["gm"]` / each team's roster list in
dict order. When those loads had no ORDER BY the order came from the heap, so two databases holding the same rows
could replay to different deals (26 talks / 73.1% vs 20 / 65.0% on identical content). This test proves the contract
on real Postgres: two content-identical clones — one of them with half its `teams` and `gm_profiles` rows physically
moved by `UPDATE … SET id = id` — must produce the same report.

The two clones are supplied, not made: cloning the archive belongs to the operator, not a test run.

    docker exec madden-db dropdb -U postgres --if-exists mu_scratch_replay_order_a
    docker exec madden-db createdb -U postgres mu_scratch_replay_order_a
    docker exec madden-db pg_dump -U postgres madden_2036 > /tmp/clone.dump
    docker exec -i madden-db psql -q -U postgres -d mu_scratch_replay_order_a < /tmp/clone.dump
    # the six migrations docs/reference/TUNING_LEDGER.md names, on each clone:
    #   2027_01_22_trade_talks, 2027_02_05_trade_talk_trigger, 2027_02_06_compensatory_draft_picks,
    #   2027_02_12_trade_talk_flags, 2027_02_13_gm_voice_cards, 2027_02_14_trade_turn_stop
    #   python3 -m db.migrate apply --dsn "<clone dsn>" --file <name>.sql
    docker exec -i madden-db psql -q -U postgres -d mu_scratch_replay_order_b < /tmp/clone.dump
    #   ... same six migrations, then move half the rows of both tables without changing a value:
    docker exec madden-db psql -U postgres -d mu_scratch_replay_order_b -c \
        "UPDATE teams SET id = id WHERE hashtext(id::text) % 2 = 0"
    docker exec madden-db psql -U postgres -d mu_scratch_replay_order_b -c \
        "UPDATE gm_profiles SET id = id WHERE hashtext(id::text) % 2 = 0"

    MU_TRADE_REPLAY_ORDER_DSN_A="host=localhost dbname=mu_scratch_replay_order_a user=postgres password=postgres" \
    MU_TRADE_REPLAY_ORDER_DSN_B="host=localhost dbname=mu_scratch_replay_order_b user=postgres password=postgres" \
    python3 -m pytest -p no:cacheprovider -m integration tests/test_trade_replay_order.py -q

The replay clears each clone's 2036 trade history and writes executions back, so the clones are spent afterwards
(drop them). Nothing named `madden_*` is ever a destination: the tool's own guard refuses it.
"""
import os

import pytest

from tools import trade_flow_measure as tfm

SEASON, FIRST_WEEK, LAST_WEEK = 2036, 4, 8


def _fingerprint(dsn):
    """{table: md5 of its rows as text, sorted} — the content the two clones must share, order-independent."""
    import psycopg
    out = {}
    with psycopg.connect(dsn) as conn:
        cur = conn.cursor()
        for table in ("teams", "gm_profiles", "players", "player_seasons"):
            cur.execute(f"SELECT md5(string_agg(x, E'\\n' ORDER BY x)) FROM (SELECT t::text AS x FROM {table} t) s")
            out[table] = cur.fetchone()[0]
    return out


@pytest.mark.integration
def test_replay_is_independent_of_physical_row_order():
    dsn_a = os.environ.get("MU_TRADE_REPLAY_ORDER_DSN_A")
    dsn_b = os.environ.get("MU_TRADE_REPLAY_ORDER_DSN_B")
    if not (dsn_a and dsn_b):
        pytest.skip("set MU_TRADE_REPLAY_ORDER_DSN_A and MU_TRADE_REPLAY_ORDER_DSN_B to two content-identical "
                    "mu_scratch_* clones (one with half its teams and gm_profiles rows moved by UPDATE … SET id=id); "
                    "the module docstring has the recipe")

    import psycopg
    for dsn in (dsn_a, dsn_b):
        if "dbname=" not in dsn:
            pytest.skip(f"cannot read a dbname out of {dsn!r}; both DSNs must name a mu_scratch_* database")
        dbname = dsn.split("dbname=", 1)[1].split()[0]
        if not dbname.startswith("mu_scratch_"):
            pytest.skip(f"{dbname!r} is not a mu_scratch_* clone; this test writes executions back")

    try:
        fp_a, fp_b = _fingerprint(dsn_a), _fingerprint(dsn_b)
    except psycopg.OperationalError as e:
        pytest.skip(f"Postgres is not reachable: {e}")
    assert fp_a == fp_b, (
        "the two clones do not hold the same rows, so a difference in the replay would not be about row order: "
        f"A={fp_a} B={fp_b}")

    try:
        report_a = tfm.replay(dsn_a, SEASON, FIRST_WEEK, LAST_WEEK, reset_first=True, use_llm=False,
                              log=lambda *a, **k: None)
        report_b = tfm.replay(dsn_b, SEASON, FIRST_WEEK, LAST_WEEK, reset_first=True, use_llm=False,
                              log=lambda *a, **k: None)
    except SystemExit as e:                       # the tool's own scratch guard
        pytest.skip(f"the replay refused a database: {e}")

    def summary(r):
        return (f"talks {r['talks']} {r['outcomes']} share {r['breakdown_share']} openings {r['openings']} "
                f"counters {r['counters']} leaks {r['leaks']} executed {r['executed']}")

    assert report_a == report_b, (
        "the replay changed when rows moved in the heap but not in value:\n"
        f"  A: {summary(report_a)}\n  B: {summary(report_b)}\n"
        f"  weeks A: {[w['talk_outcomes'] for w in report_a['weeks']]}\n"
        f"  weeks B: {[w['talk_outcomes'] for w in report_b['weeks']]}")
