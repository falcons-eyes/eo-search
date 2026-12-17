"""Answer cache (in memory) and share-link store (SQLite in STATE_DIR).

The store keeps only what a share page needs: question, filters, answer text,
sources (with ~300-char snippets) and follow-up questions. No IP addresses or
other request data are stored. Rows expire after SHARE_DAYS days.
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import sqlite3
import threading
import time
from collections import OrderedDict
from datetime import datetime, timezone

log = logging.getLogger("eo_search.store")

ANSWER_ID_RE = re.compile(r"^[A-Za-z0-9_-]{10,16}$")

SCHEMA = """
CREATE TABLE IF NOT EXISTS answers (
  id TEXT PRIMARY KEY,
  created_at INTEGER NOT NULL,
  q TEXT NOT NULL,
  channel TEXT NOT NULL,
  date_from TEXT,
  date_to TEXT,
  answer TEXT NOT NULL,
  sources TEXT NOT NULL,
  followups TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS answers_created ON answers(created_at);
"""


def new_answer_id() -> str:
    return secrets.token_urlsafe(8)  # 11 chars of [A-Za-z0-9_-]


def iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class AnswerStore:
    def __init__(self, state_dir: str, days: int = 30, max_rows: int = 200000):
        os.makedirs(state_dir, exist_ok=True)
        self.path = os.path.join(state_dir, "answers.sqlite")
        self.ttl = days * 86400
        self.max_rows = max_rows
        self._lock = threading.Lock()
        self._con = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._con.execute("PRAGMA journal_mode=WAL")
        self._con.execute("PRAGMA synchronous=NORMAL")
        self._con.executescript(SCHEMA)
        self._writes = 0
        self.purge()

    def purge(self) -> None:
        with self._lock:
            self._con.execute("DELETE FROM answers WHERE created_at < ?", (int(time.time() - self.ttl),))
            n = self._con.execute("SELECT COUNT(*) FROM answers").fetchone()[0]
            if n > self.max_rows:
                self._con.execute(
                    "DELETE FROM answers WHERE id IN (SELECT id FROM answers ORDER BY created_at LIMIT ?)",
                    (n - self.max_rows,),
                )

    def put(self, rec: dict) -> None:
        with self._lock:
            self._con.execute(
                "INSERT OR REPLACE INTO answers VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    rec["answer_id"], int(rec["created_ts"]), rec["q"], rec["channel"], rec["from"], rec["to"],
                    rec["answer"], json.dumps(rec["sources"], ensure_ascii=False),
                    json.dumps(rec["followups"], ensure_ascii=False),
                ),
            )
            self._writes += 1
            due = self._writes % 200 == 0
        if due:
            self.purge()

    def get(self, answer_id: str) -> dict | None:
        if not ANSWER_ID_RE.match(answer_id or ""):
            return None
        with self._lock:
            row = self._con.execute(
                "SELECT id, created_at, q, channel, date_from, date_to, answer, sources, followups "
                "FROM answers WHERE id = ? AND created_at >= ?",
                (answer_id, int(time.time() - self.ttl)),
            ).fetchone()
        if row is None:
            return None
        return {
            "answer_id": row[0], "q": row[2], "channel": row[3], "from": row[4], "to": row[5],
            "created_at": iso(row[1]), "answer": row[6], "sources": json.loads(row[7]),
            "followups": json.loads(row[8]),
        }

    def close(self) -> None:
        with self._lock:
            self._con.close()


class AnswerCache:
    """Small TTL + LRU cache of finished answers for identical questions (no history)."""

    def __init__(self, ttl: float = 900.0, size: int = 256):
        self.ttl = ttl
        self.size = size
        self._d: OrderedDict[tuple, tuple[float, dict]] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: tuple) -> dict | None:
        if self.ttl <= 0:
            return None
        with self._lock:
            item = self._d.get(key)
            if item is None:
                return None
            ts, rec = item
            if time.monotonic() - ts > self.ttl:
                del self._d[key]
                return None
            self._d.move_to_end(key)
            return rec

    def put(self, key: tuple, rec: dict) -> None:
        if self.ttl <= 0:
            return
        with self._lock:
            self._d[key] = (time.monotonic(), rec)
            self._d.move_to_end(key)
            while len(self._d) > self.size:
                self._d.popitem(last=False)
