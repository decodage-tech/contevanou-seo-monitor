import json
import os
import sqlite3
import time
from pathlib import Path


def secret(name):
    path = os.getenv(f"{name}_FILE")
    return Path(path).read_text().strip() if path else os.getenv(name, "").strip()


class Store:
    def __init__(self, sqlite_path=None):
        self.sqlite = sqlite_path is not None
        if self.sqlite:
            self.db = sqlite3.connect(sqlite_path, timeout=20, isolation_level=None)
            self.db.execute("PRAGMA journal_mode=WAL")
        else:
            import psycopg

            self.db = psycopg.connect(
                host=os.getenv("PGHOST", "postgres"), port=os.getenv("PGPORT", "5432"), dbname=os.getenv("PGDATABASE", "engine"),
                user=os.getenv("PGUSER", "engine"), password=secret("DB_PASSWORD"),
                connect_timeout=10, autocommit=True,
            )
        if self.sqlite:
            self.init_schema()
        else:
            with self.db.transaction():
                self.sql("SELECT pg_advisory_xact_lock(144038202)")
                self.init_schema()

    def init_schema(self):
        self.sql("""CREATE TABLE IF NOT EXISTS documents (
            kind TEXT NOT NULL, key TEXT NOT NULL, payload TEXT NOT NULL,
            touched BIGINT NOT NULL, PRIMARY KEY (kind, key))""")
        self.sql("""CREATE TABLE IF NOT EXISTS runs (
            task TEXT NOT NULL, slot TEXT NOT NULL, started BIGINT NOT NULL,
            completed BIGINT, status TEXT NOT NULL, result TEXT NOT NULL,
            PRIMARY KEY (task, slot))""")
        self.sql("CREATE INDEX IF NOT EXISTS documents_recency ON documents (kind, touched)")

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.db.close()

    def sql(self, statement, args=()):
        # Every parameter marker is in a fixed statement maintained below.
        return self.db.execute(statement if self.sqlite else statement.replace("?", "%s"), args)

    def put(self, kind, key, payload):
        self.sql("""INSERT INTO documents (kind,key,payload,touched) VALUES (?,?,?,?)
            ON CONFLICT (kind,key) DO UPDATE SET payload=excluded.payload,touched=excluded.touched""",
            (kind, key, json.dumps(payload, ensure_ascii=False), int(time.time())))

    def get(self, kind, key):
        row = self.sql("SELECT payload FROM documents WHERE kind=? AND key=?", (kind, key)).fetchone()
        return json.loads(row[0]) if row else None

    def rows(self, kind, limit=10000, oldest=False):
        order = "ASC" if oldest else "DESC"
        rows = self.sql(f"SELECT key,payload,touched FROM documents WHERE kind=? ORDER BY touched {order},key LIMIT ?",
                        (kind, limit)).fetchall()
        return [(key, json.loads(payload), touched) for key, payload, touched in rows]

    def cleanup(self, kind, seconds):
        self.sql("DELETE FROM documents WHERE kind=? AND touched<?", (kind, int(time.time()) - seconds))

    def claim(self, task, slot):
        now = int(time.time())
        # A dead process can leave a running entry. Reclaim it only after the job's lease.
        row = self.sql("""INSERT INTO runs (task,slot,started,status,result) VALUES (?,?,?,'running','{}')
            ON CONFLICT (task,slot) DO UPDATE SET started=excluded.started
            WHERE runs.status='running' AND runs.started<? RETURNING started""",
            (task, slot, now, now - 6 * 3600)).fetchone()
        return row is not None

    def finish(self, task, slot, status, result):
        self.sql("UPDATE runs SET status=?,result=?,completed=? WHERE task=? AND slot=?",
                 (status, json.dumps(result, ensure_ascii=False), int(time.time()), task, slot))
        self.sql("DELETE FROM runs WHERE started<?", (int(time.time()) - 30 * 86400,))

    def latest_runs(self):
        rows = self.sql("""SELECT r.task,r.slot,r.started,r.completed,r.status,r.result
            FROM runs r WHERE r.slot=(SELECT slot FROM runs WHERE task=r.task ORDER BY started DESC,slot DESC LIMIT 1)
            ORDER BY r.task""").fetchall()
        return [{"task": t, "slot": s, "started": b, "completed": e, "status": state,
                 "result": json.loads(p)} for t, s, b, e, state, p in rows]
