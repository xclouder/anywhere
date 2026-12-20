import hashlib
import json
import secrets
import sqlite3
import time
from uuid import uuid4


def digest(token: str):
    return hashlib.sha256(token.encode()).hexdigest()


class Store:
    """A single connection owned by the event loop. Never hold a transaction across await."""

    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            PRAGMA foreign_keys=ON;
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS sources(
                id TEXT PRIMARY KEY, name TEXT NOT NULL, digest TEXT UNIQUE NOT NULL);
            CREATE TABLE IF NOT EXISTS apps(
                id TEXT PRIMARY KEY, name TEXT NOT NULL, url TEXT NOT NULL, secret TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS grants(
                id TEXT PRIMARY KEY,
                source_id TEXT REFERENCES sources ON DELETE CASCADE,
                app_id TEXT REFERENCES apps ON DELETE CASCADE,
                UNIQUE(source_id, app_id));
            CREATE TABLE IF NOT EXISTS deliveries(
                event_id TEXT, grant_id TEXT REFERENCES grants ON DELETE CASCADE,
                body BLOB, attempts INTEGER DEFAULT 0, due REAL,
                status TEXT DEFAULT 'pending', created REAL,
                PRIMARY KEY(event_id, grant_id));
            CREATE INDEX IF NOT EXISTS schedule ON deliveries(status, due);
        """)

    def rows(self, sql, args=()):
        return [dict(r) for r in self.db.execute(sql, args)]

    def state(self):
        return {
            "sources": self.rows("SELECT id,name FROM sources"),
            "apps": self.rows("SELECT id,name,url FROM apps"),
            "grants": self.rows("SELECT source_id,app_id FROM grants"),
            "deliveries": self.rows("""
                SELECT event_id,source_id,app_id,attempts,status,created
                FROM deliveries JOIN grants ON grants.id=grant_id
                ORDER BY created DESC LIMIT 30"""),
        }

    def source(self, token):
        row = self.db.execute("SELECT id FROM sources WHERE digest=?", (digest(token),)).fetchone()
        return row["id"] if row else None

    def add_source(self, name):
        uid, token = uuid4().hex, secrets.token_urlsafe(32)
        with self.db:
            self.db.execute("INSERT INTO sources VALUES (?,?,?)", (uid, name, digest(token)))
        return {"id": uid, "token": token}

    def add_app(self, name, url):
        uid, secret = uuid4().hex, secrets.token_urlsafe(32)
        with self.db:
            self.db.execute("INSERT INTO apps VALUES (?,?,?,?)", (uid, name, url, secret))
        return {"id": uid, "secret": secret}

    def remove(self, kind, uid):
        sql = {"apps": "DELETE FROM apps WHERE id=?", "sources": "DELETE FROM sources WHERE id=?"}
        with self.db:
            self.db.execute(sql[kind], (uid,))

    def authorize(self, source, app, allowed):
        with self.db:
            if allowed:
                self.db.execute(
                    "INSERT OR IGNORE INTO grants VALUES (?,?,?)", (uuid4().hex, source, app)
                )
            else:
                self.db.execute("DELETE FROM grants WHERE source_id=? AND app_id=?", (source, app))

    def recipients(self, source):
        return {r[0] for r in self.db.execute("SELECT id FROM grants WHERE source_id=?", (source,))}

    def enqueue(self, event, initial_grants):
        # A revoked and reissued grant has a new id, so it cannot receive an older recording.
        targets = initial_grants & self.recipients(event["source_id"])
        body = json.dumps(event, ensure_ascii=False, separators=(",", ":")).encode()
        now = time.time()
        with self.db:
            self.db.executemany(
                "INSERT INTO deliveries(event_id,grant_id,body,due,created) VALUES (?,?,?,?,?)",
                [(event["id"], gid, body, now, now) for gid in targets],
            )
        return len(targets)

    def next_delivery(self):
        now = time.time()
        return self.db.execute(
            """
            SELECT event_id,grant_id,body,attempts,url,secret
            FROM deliveries JOIN grants g ON grant_id=g.id JOIN apps a ON app_id=a.id
            WHERE status='pending' AND due<=? AND created>=? ORDER BY due LIMIT 1""",
            (now, now - 86400),
        ).fetchone()

    def finish(self, row, success):
        attempts = row["attempts"] + 1
        status = "sent" if success else ("failed" if attempts >= 5 else "pending")
        with self.db:
            self.db.execute(
                """
                UPDATE deliveries SET attempts=?, status=?, due=?,
                    body=CASE WHEN ?='pending' THEN body ELSE NULL END
                WHERE event_id=? AND grant_id=?""",
                (
                    attempts,
                    status,
                    time.time() + 2**attempts,
                    status,
                    row["event_id"],
                    row["grant_id"],
                ),
            )

    def expire(self):
        with self.db:
            self.db.execute("DELETE FROM deliveries WHERE created < ?", (time.time() - 86400,))
