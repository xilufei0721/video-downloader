"""Local history for finished downloads. Records keep the options needed to retry."""

import json
import sqlite3
from contextlib import contextmanager


SCHEMA = """
CREATE TABLE IF NOT EXISTS downloads (
    id TEXT PRIMARY KEY,
    ended REAL NOT NULL,
    status TEXT NOT NULL,
    task TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS downloads_order ON downloads(ended DESC, id DESC);
"""


class DownloadHistory:
    def __init__(self, path):
        self.path = path

    @contextmanager
    def connect(self):
        connection = sqlite3.connect(self.path, timeout=5)
        try:
            connection.executescript(SCHEMA)
            with connection:
                yield connection
        finally:
            connection.close()

    def add(self, record):
        with self.connect() as connection:
            connection.execute(
                "INSERT OR IGNORE INTO downloads VALUES (?, ?, ?, ?)",
                (record["historyId"], record["ended"], record["status"],
                 json.dumps(record, ensure_ascii=False)),
            )

    def list(self, status, limit, offset):
        where = " WHERE status = ?" if status else ""
        params = (status,) if status else ()
        with self.connect() as connection:
            connection.execute("BEGIN")
            total = connection.execute("SELECT count(*) FROM downloads").fetchone()[0]
            count = connection.execute(
                "SELECT count(*) FROM downloads" + where, params
            ).fetchone()[0] if status else total
            rows = connection.execute(
                "SELECT task FROM downloads" + where +
                " ORDER BY ended DESC, id DESC LIMIT ? OFFSET ?",
                params + (limit, offset),
            )
            return [json.loads(row[0]) for row in rows], count, total

    def get(self, record_id):
        with self.connect() as connection:
            row = connection.execute(
                "SELECT task FROM downloads WHERE id = ?", (record_id,)
            ).fetchone()
            return json.loads(row[0]) if row else None

    def remove(self, record_id):
        with self.connect() as connection:
            if record_id is None:
                return connection.execute("DELETE FROM downloads").rowcount
            return connection.execute("DELETE FROM downloads WHERE id = ?", (record_id,)).rowcount
