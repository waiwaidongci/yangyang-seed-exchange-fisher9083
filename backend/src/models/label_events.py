from psycopg.types.json import Jsonb


def append(conn, run_id, actor_id, kind, payload):
    return conn.execute(
        """INSERT INTO label_events(run_id,actor_id,kind,payload)
        VALUES (%s,%s,%s,%s) RETURNING id, run_id, kind, payload, confirmed_at""",
        (run_id, actor_id, kind, Jsonb(payload)),
    ).fetchone()


def history(conn, run_id):
    return conn.execute(
        "SELECT id, kind, payload, confirmed_at FROM label_events WHERE run_id=%s ORDER BY id",
        (run_id,),
    ).fetchall()
