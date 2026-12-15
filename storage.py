"""SQLite lifecycle, existing database upgrades, and serialized access."""

import json
import os
import sqlite3
import threading
import time
from contextlib import contextmanager


SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT, ts INTEGER);
CREATE TABLE IF NOT EXISTS followers (ts INTEGER PRIMARY KEY, count INTEGER);
CREATE TABLE IF NOT EXISTS works (item_id TEXT PRIMARY KEY, created INTEGER, label TEXT, first_comment INTEGER,
    total INTEGER, polled INTEGER, seen INTEGER DEFAULT 0, ord INTEGER DEFAULT 999);
CREATE TABLE IF NOT EXISTS comment_totals (item_id TEXT, ts INTEGER, total INTEGER, PRIMARY KEY (item_id, ts));
CREATE TABLE IF NOT EXISTS comments (cid TEXT PRIMARY KEY, item_id TEXT, text TEXT, digg INTEGER, ctime INTEGER,
    nick TEXT, avatar TEXT, reply_n INTEGER, first_seen INTEGER, is_me INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS idx_comments_item ON comments(item_id);
CREATE TABLE IF NOT EXISTS my_replies (parent_cid TEXT, text TEXT, ts INTEGER, item_id TEXT, source TEXT,
    PRIMARY KEY (parent_cid, text));
CREATE TABLE IF NOT EXISTS sent (id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER, item_id TEXT, cid TEXT,
    text TEXT, status TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS followups (cid TEXT PRIMARY KEY, item_id TEXT, note TEXT, ts INTEGER, done INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS snippets (id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT UNIQUE, uses INTEGER DEFAULT 0,
    ts INTEGER, last_used INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS ideas (id INTEGER PRIMARY KEY AUTOINCREMENT, vid TEXT UNIQUE, kind TEXT, title TEXT,
    author TEXT, likes INTEGER, duration INTEGER, ctime INTEGER, link TEXT, cover TEXT, note TEXT, keyword TEXT,
    ts INTEGER);
CREATE TABLE IF NOT EXISTS transcripts (vid TEXT PRIMARY KEY, text TEXT, chars INTEGER, ts INTEGER);
CREATE TABLE IF NOT EXISTS searches (id INTEGER PRIMARY KEY AUTOINCREMENT, q TEXT, kind TEXT, sort TEXT, period TEXT,
    n INTEGER, ts INTEGER);
CREATE TABLE IF NOT EXISTS cli_calls (day TEXT, cmd TEXT, n INTEGER DEFAULT 0, fail INTEGER DEFAULT 0,
    secs REAL DEFAULT 0, PRIMARY KEY (day, cmd));
CREATE TABLE IF NOT EXISTS errors (id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER, src TEXT, msg TEXT,
    n INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS vc_snapshots (id INTEGER PRIMARY KEY AUTOINCREMENT, vid TEXT, ts INTEGER, total INTEGER,
    fetched INTEGER, title TEXT, author TEXT, link TEXT, likes INTEGER, note TEXT, data TEXT);
CREATE INDEX IF NOT EXISTS idx_vc_vid ON vc_snapshots(vid, ts);
CREATE TABLE IF NOT EXISTS vc_ai (id INTEGER PRIMARY KEY AUTOINCREMENT, snapshot_id INTEGER, vid TEXT, ts INTEGER,
    model TEXT, prompt_tokens INTEGER, completion_tokens INTEGER, cache_tokens INTEGER, cost REAL, sent INTEGER,
    data TEXT);
CREATE INDEX IF NOT EXISTS idx_vc_ai_snap ON vc_ai(snapshot_id, ts);
CREATE TABLE IF NOT EXISTS an_tasks (id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, params TEXT, state TEXT,
    step INTEGER DEFAULT 0, steps INTEGER DEFAULT 0, label TEXT, cli_calls INTEGER DEFAULT 0, ai_calls INTEGER DEFAULT 0,
    prompt_tokens INTEGER DEFAULT 0, completion_tokens INTEGER DEFAULT 0, cost REAL, err TEXT, report_id INTEGER,
    created INTEGER, started INTEGER, finished INTEGER);
CREATE TABLE IF NOT EXISTS an_reports (id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, key TEXT, title TEXT, ts INTEGER,
    params TEXT, data TEXT, cli_calls INTEGER, ai_calls INTEGER, prompt_tokens INTEGER, completion_tokens INTEGER,
    cost REAL, models TEXT);
CREATE INDEX IF NOT EXISTS idx_an_reports ON an_reports(kind, key, ts);
CREATE TABLE IF NOT EXISTS vid_cache (vid TEXT PRIMARY KEY, title TEXT, author TEXT, likes INTEGER, duration INTEGER,
    ctime INTEGER, link TEXT, cover TEXT, text TEXT, ts INTEGER);
CREATE TABLE IF NOT EXISTS vid_ai (vid TEXT PRIMARY KEY, ts INTEGER, model TEXT, data TEXT);
CREATE TABLE IF NOT EXISTS search_cache (key TEXT PRIMARY KEY, ts INTEGER, data TEXT);
CREATE TABLE IF NOT EXISTS cm_cache (vid TEXT PRIMARY KEY, ts INTEGER, data TEXT);
CREATE TABLE IF NOT EXISTS creation_samples (
    scope TEXT, item TEXT, published INTEGER, hours INTEGER, ts INTEGER,
    plays INTEGER, likes INTEGER, saves INTEGER, shares INTEGER, comments INTEGER, duration INTEGER,
    PRIMARY KEY (scope, item, published, hours));
"""
# 老库升级：只加列，不删不改。启动时自动补上。
ADD_COLUMNS = [("works", "published_at", "INTEGER"), ("works", "publication_state", "TEXT"),
               ("comments", "uid", "TEXT"), ("works", "source_title", "TEXT"),
               ("an_reports", "summary_state", "TEXT NOT NULL DEFAULT ''"), ("an_reports", "radar_input", "TEXT"),
               ("an_tasks", "summary_usage", "TEXT")]
SEED_SNIPPETS = ["[耶]", "[爱心]", "[捂脸]", "[呲牙]", "感谢感谢", "哈哈哈"]


def restrict_mode(path, mode):
    try:
        os.chmod(path, mode)
    except OSError:
        pass


class Store:
    """One SQLite connection shared by the web, collection, and analysis threads."""

    def __init__(self):
        self._lock = threading.RLock()
        self._connection = None

    @property
    def ready(self):
        with self._lock:
            return self._connection is not None

    def open(self, path):
        with self._lock:
            connection = sqlite3.connect(path, check_same_thread=False, timeout=30, isolation_level=None)
            connection.row_factory = sqlite3.Row
            try:
                connection.execute("PRAGMA journal_mode=WAL")
                connection.executescript(SCHEMA)
                with connection:
                    connection.execute("BEGIN")
                    for table, column, kind in ADD_COLUMNS:
                        columns = {row["name"] for row in connection.execute(f"PRAGMA table_info({table})")}
                        if column not in columns:
                            connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
                            if table == "an_reports" and column == "summary_state":
                                for report_id, data in connection.execute("SELECT id, data FROM an_reports WHERE kind='radar'"):
                                    blocks = json.loads(data)["blocks"]
                                    if any(b.get("text", "").startswith("AI 汇总被截断") for b in blocks):
                                        state = "partial"
                                    elif any(b["t"] == "bars" and b.get("ai") for b in blocks):
                                        state = "complete"
                                    else:
                                        continue
                                    connection.execute("UPDATE an_reports SET summary_state=? WHERE id=?", (state, report_id))
                    if not connection.execute("SELECT 1 FROM kv WHERE k='snippets_seeded'").fetchone():
                        now = int(time.time())
                        connection.executemany("INSERT OR IGNORE INTO snippets(text, ts) VALUES(?, ?)",
                                               [(text, now) for text in SEED_SNIPPETS])
                        connection.execute("INSERT INTO kv(k, v, ts) VALUES('snippets_seeded', '1', ?)", (now,))
                try:
                    connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                except sqlite3.Error:
                    pass
            except BaseException:
                connection.close()
                raise
            self.close()
            self._connection = connection
            self._generation = object()
            restrict_mode(path, 0o600)

    def close(self):
        with self._lock:
            if self._connection is not None:
                self._connection.close()
                self._connection = None

    def revision(self):
        """One cache key per open database and write, including commits from other connections."""
        with self._lock:
            conn = self._connection
            if conn is None or conn.in_transaction:
                return None
            return self._generation, conn.total_changes, conn.execute("PRAGMA data_version").fetchone()[0]

    @contextmanager
    def transaction(self):
        """Keep a group of reads and writes on the same lock and roll back on failure."""
        with self._lock:
            connection = self._connection
            connection.execute("BEGIN")
            with connection:
                yield

    def query(self, sql, args=()):
        with self._lock:
            return self._connection.execute(sql, args).fetchall()

    def one(self, sql, args=()):
        with self._lock:
            return self._connection.execute(sql, args).fetchone()

    def execute(self, sql, args=()):
        with self._lock:
            return self._connection.execute(sql, args).lastrowid

    def executemany(self, sql, rows):
        with self._lock:
            if self._connection.in_transaction:
                self._connection.executemany(sql, rows)
            else:
                with self.transaction():
                    self._connection.executemany(sql, rows)

    def get(self, key, default=None):
        row = self.one("SELECT v FROM kv WHERE k=?", (key,))
        return json.loads(row["v"]) if row else default

    def set(self, key, value):
        self.execute("INSERT OR REPLACE INTO kv(k, v, ts) VALUES(?,?,?)",
                     (key, json.dumps(value, ensure_ascii=False), int(time.time())))
