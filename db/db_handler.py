import os
import psycopg


class DatabaseHandler:
    def __init__(self, db_conn_info: str = None):
        self.db_conn_info = db_conn_info or os.environ.get("DATABASE_URL", "host=localhost dbname=madden user=postgres password=postgres")

    def _get_or_create_team(self, cur, team_name: str) -> int:
        # First check exact name
        cur.execute("SELECT id FROM teams WHERE name ILIKE %s", (team_name,))
        row = cur.fetchone()
        if row: return row[0]

        # Then check abbreviation
        cur.execute("SELECT id FROM teams WHERE abbreviation ILIKE %s", (team_name,))
        row = cur.fetchone()
        if row: return row[0]

        # Then check substring (e.g. if a model extracts "San Francisco 49ers" and the DB is just "49ers")
        cur.execute("SELECT id FROM teams WHERE name ILIKE %s OR %s ILIKE '%%' || name || '%%'", (f"%{team_name}%", team_name))
        row = cur.fetchone()
        if row: return row[0]

        cur.execute("INSERT INTO teams (name) VALUES (%s) RETURNING id", (team_name,))
        return cur.fetchone()[0]

    def get_current_league_state(self) -> tuple[int, int]:
        """(current_season, current_week) from league_state. The capture loader keeps both current
        (pipeline/load_save.py sets current_week from the captured week label); nothing here
        infers or writes them."""
        with psycopg.connect(self.db_conn_info) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT current_season, current_week FROM league_state WHERE id = 1;")
                res = cur.fetchone()
                if not res:
                    raise RuntimeError("league_state has no row: set current_season and current_week first")
                return res[0], res[1]
