"""Per-server command rules and outstanding native polls."""
import json
import sqlite3
import time


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path, timeout=1)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS rules (
                guild INTEGER, command TEXT, targets TEXT NOT NULL,
                PRIMARY KEY(guild, command)
            );
            CREATE TABLE IF NOT EXISTS polls (
                guild INTEGER, message INTEGER, channel INTEGER NOT NULL,
                question TEXT NOT NULL, expires REAL NOT NULL,
                destination INTEGER, publisher INTEGER NOT NULL,
                PRIMARY KEY(guild, message)
            );
            CREATE INDEX IF NOT EXISTS poll_expiry ON polls(expires);
        """)

    def close(self):
        self.db.close()

    def rule(self, guild, command):
        row = self.db.execute("SELECT targets FROM rules WHERE guild=? AND command=?",
                              (guild, command)).fetchone()
        # Missing rule uses defaults. An explicitly empty rule denies everyone.
        return set(json.loads(row[0])) if row else None

    def set_rule(self, guild, command, targets):
        with self.db:
            if targets is None:
                self.db.execute("DELETE FROM rules WHERE guild=? AND command=?", (guild, command))
            else:
                self.db.execute("INSERT OR REPLACE INTO rules VALUES(?,?,?)",
                                (guild, command, json.dumps(sorted(targets))))

    def remember(self, guild, message, channel, question, expires, destination, publisher):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO polls VALUES (?,?,?,?,?,?,?)",
                            (guild, message, channel, question, expires, destination, publisher))

    def poll(self, guild, message):
        return self.db.execute("SELECT * FROM polls WHERE guild=? AND message=?",
                               (guild, message)).fetchone()

    def active(self, guild):
        return self.db.execute("SELECT * FROM polls WHERE guild=? AND expires>? ORDER BY message DESC",
                               (guild, time.time())).fetchall()

    def due(self):
        return self.db.execute("SELECT * FROM polls WHERE expires<=? ORDER BY expires",
                               (time.time(),)).fetchall()

    def forget(self, guild, message):
        with self.db:
            self.db.execute("DELETE FROM polls WHERE guild=? AND message=?", (guild, message))
