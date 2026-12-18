"""Answer cache (in memory) and share-link store (SQLite in STATE_DIR).

The store keeps only what a share page needs: question, filters, answer text,
sources (with ~300-char snippets) and follow-up questions. No IP addresses or
other request data are stored. Rows expire after SHARE_DAYS days.
"""

from __future__ import annotations

import hashlib
import hmac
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
THREAD_ID_RE = re.compile(r"^[A-Za-z0-9_-]{12,16}$")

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

# (column, definition) added by migrate() to databases created by earlier versions.
# v3: follow-up answers point at the answer they continue (threads).
# v4: the verifier's quality label (ok | partial | unverified), so that a share link
#     keeps the warning the live answer showed. NULL for rows written before v4.
V3_COLUMNS = (
    ("parent_id", "TEXT"),
    ("turn", "INTEGER NOT NULL DEFAULT 1"),
    ("quality", "TEXT"),
    # v6: sha256 of the asking browser's owner key (never the key). Only the owner can
    #     share a conversation, and a shared thread stops at the first turn of another owner.
    ("owner_hash", "TEXT"),
    # v7: id of the persona ("CEO와 대화") that answered; NULL for normal answers.
    ("persona_id", "TEXT"),
)
SCHEMA_VERSION = 7
# v5: share ids for whole conversations. An answer id shows only that answer; the earlier
#     turns are reachable only through a thread_id minted when the user shares the thread.
THREAD_SHARES = """
CREATE TABLE IF NOT EXISTS thread_shares (
  thread_id TEXT PRIMARY KEY,
  answer_id TEXT NOT NULL,
  created_at INTEGER NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS thread_shares_answer ON thread_shares(answer_id);
CREATE INDEX IF NOT EXISTS thread_shares_created ON thread_shares(created_at);
"""
QUALITY_LABELS = frozenset({"ok", "partial", "unverified", "no_evidence"})
MAX_THREAD_TURNS = 10

_COLS = ("id, created_at, q, channel, date_from, date_to, answer, sources, followups, parent_id, turn, quality, "
         "owner_hash, persona_id")


def new_answer_id() -> str:
    return secrets.token_urlsafe(8)  # 11 chars of [A-Za-z0-9_-]


OWNER_KEY_RE = re.compile(r"^[A-Za-z0-9_-]{22,64}$")


def owner_hash(owner_key: str | None, pepper: str = "") -> str | None:
    """sha256 of a valid owner key (with an optional server-side pepper); None otherwise.
    The raw key is never stored or logged."""
    if not isinstance(owner_key, str) or not OWNER_KEY_RE.match(owner_key):
        return None
    data = (pepper + "\x00" + owner_key) if pepper else owner_key
    return hashlib.sha256(data.encode()).hexdigest()


def same_owner(a: str | None, b: str | None) -> bool:
    """NULL never matches anything, not even NULL."""
    return bool(a) and bool(b) and hmac.compare_digest(a, b)


def new_thread_id() -> str:
    return secrets.token_urlsafe(9)  # 12 chars of [A-Za-z0-9_-]


def iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def migrate(con: sqlite3.Connection) -> list[str]:
    """Bring an answers database to the current schema. Idempotent; keeps all rows.

    Only adds nullable/defaulted columns (ALTER TABLE ... ADD COLUMN), inside one
    IMMEDIATE transaction so that two processes cannot both add the same column.
    Returns the names of the columns that were added.
    """
    added: list[str] = []
    con.executescript(SCHEMA)
    con.execute("BEGIN IMMEDIATE")
    try:
        have = {r[1] for r in con.execute("PRAGMA table_info(answers)")}
        for name, decl in V3_COLUMNS:
            if name not in have:
                con.execute(f"ALTER TABLE answers ADD COLUMN {name} {decl}")
                added.append(name)
        for stmt in THREAD_SHARES.split(";"):
            if stmt.strip():
                con.execute(stmt)  # IF NOT EXISTS: no-op on a current database
        if con.execute("PRAGMA user_version").fetchone()[0] < SCHEMA_VERSION:
            con.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        con.execute("COMMIT")
    except BaseException:
        try:
            con.execute("ROLLBACK")
        except sqlite3.Error:
            pass  # no transaction left to roll back; the original error matters
        raise
    return added


def quality_label(value) -> str | None:
    """The stored label from a quality value or `quality` event payload; None if unknown."""
    if isinstance(value, dict):
        value = value.get("quality")
    return value if isinstance(value, str) and value in QUALITY_LABELS else None


class AnswerStore:
    """Shared answers in SQLite (WAL). One connection guarded by a lock: callers run in
    worker threads (run_in_threadpool), never on the event loop."""

    def __init__(self, state_dir: str, days: int = 30, max_rows: int = 200000, busy_timeout_ms: int = 5000):
        os.makedirs(state_dir, exist_ok=True)
        self.path = os.path.join(state_dir, "answers.sqlite")
        self.ttl = days * 86400
        self.max_rows = max_rows
        self._lock = threading.Lock()
        self._con = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None, timeout=busy_timeout_ms / 1000)
        self._con.execute(f"PRAGMA busy_timeout = {int(busy_timeout_ms)}")
        self._con.execute("PRAGMA journal_mode=WAL")
        self._con.execute("PRAGMA synchronous=NORMAL")
        added = migrate(self._con)
        if added:
            log.info("answer store migrated: added columns %s", ",".join(added))
        self._writes = 0
        self.purge()

    def purge(self) -> int:
        """Delete expired rows (and the oldest beyond max_rows). Returns rows deleted."""
        with self._lock:
            cutoff = int(time.time() - self.ttl)
            cur = self._con.execute("DELETE FROM answers WHERE created_at < ?", (cutoff,))
            deleted = max(0, cur.rowcount)
            self._con.execute("DELETE FROM thread_shares WHERE created_at < ?", (cutoff,))
            n = self._con.execute("SELECT COUNT(*) FROM answers").fetchone()[0]
            if n > self.max_rows:
                cur = self._con.execute(
                    "DELETE FROM answers WHERE id IN (SELECT id FROM answers ORDER BY created_at LIMIT ?)",
                    (n - self.max_rows,),
                )
                deleted += max(0, cur.rowcount)
        return deleted

    def put(self, rec: dict) -> None:
        with self._lock:
            self._con.execute(
                f"INSERT OR REPLACE INTO answers ({_COLS}) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    rec["answer_id"], int(rec["created_ts"]), rec["q"], rec["channel"], rec["from"], rec["to"],
                    rec["answer"], json.dumps(rec["sources"], ensure_ascii=False),
                    json.dumps(rec["followups"], ensure_ascii=False),
                    rec.get("parent_id"), int(rec.get("turn") or 1), quality_label(rec.get("quality")),
                    rec.get("owner_hash"), rec.get("persona_id"),
                ),
            )
            self._writes += 1
            due = self._writes % 200 == 0
        if due:
            self.purge()

    def _get_locked(self, answer_id: str) -> dict | None:
        row = self._con.execute(
            f"SELECT {_COLS} FROM answers WHERE id = ? AND created_at >= ?",
            (answer_id, int(time.time() - self.ttl)),
        ).fetchone()
        if row is None:
            return None
        return {
            "answer_id": row[0], "q": row[2], "channel": row[3], "from": row[4], "to": row[5],
            "created_at": iso(row[1]), "answer": row[6], "sources": json.loads(row[7]),
            "followups": json.loads(row[8]), "parent_id": row[9], "turn": int(row[10] or 1),
            "quality": row[11], "owner_hash": row[12], "persona_id": row[13],
        }

    def get(self, answer_id: str) -> dict | None:
        if not ANSWER_ID_RE.match(answer_id or ""):
            return None
        with self._lock:
            return self._get_locked(answer_id)

    def share_thread(self, answer_id: str, owner: str | None,
                     max_turns: int = MAX_THREAD_TURNS) -> dict | None:
        """Mint (or return the existing) share id for the conversation ending at answer_id:
        {"thread_id", "turns"}. Only for the answer's owner (`owner` is the owner hash);
        None if the answer is unknown, expired or not theirs. Idempotent."""
        if not ANSWER_ID_RE.match(answer_id or ""):
            return None
        with self._lock:
            chain = self._chain_locked(answer_id, max_turns)
            if chain is None or not same_owner(chain[0][-1].get("owner_hash"), owner):
                return None
            cutoff = int(time.time() - self.ttl)
            row = self._con.execute(
                "SELECT thread_id FROM thread_shares WHERE answer_id = ? AND created_at >= ?",
                (answer_id, cutoff)).fetchone()
            if row is None:
                tid = new_thread_id()
                # REPLACE also clears an expired share of the same answer (unique answer_id).
                self._con.execute("INSERT OR REPLACE INTO thread_shares (thread_id, answer_id, created_at) "
                                  "VALUES (?,?,?)", (tid, answer_id, int(time.time())))
            else:
                tid = row[0]
        return {"thread_id": tid, "turns": len(chain[0])}

    def shared_thread(self, thread_id: str, max_turns: int = MAX_THREAD_TURNS) -> dict | None:
        """The conversation behind a share id (see share_thread). Plain answer ids are not
        accepted. None if unknown or expired."""
        if not THREAD_ID_RE.match(thread_id or ""):
            return None
        with self._lock:
            row = self._con.execute(
                "SELECT answer_id FROM thread_shares WHERE thread_id = ? AND created_at >= ?",
                (thread_id, int(time.time() - self.ttl))).fetchone()
            chain = self._chain_locked(row[0], max_turns) if row is not None else None
        if chain is None:
            return None
        turns, truncated = chain
        return {"thread_id": thread_id, "truncated": truncated, "turns": turns}

    def _chain_locked(self, answer_id: str, max_turns: int) -> tuple[list[dict], bool] | None:
        cur = self._get_locked(answer_id)
        if cur is None:
            return None
        owner = cur.get("owner_hash")
        chain, seen, truncated = [cur], {cur["answer_id"]}, False
        while cur["parent_id"]:
            if len(chain) >= max_turns:
                truncated = True
                break
            pid = cur["parent_id"]
            parent = self._get_locked(pid) if pid not in seen and ANSWER_ID_RE.match(pid) else None
            # Only the leaf owner's own earlier turns: a follow-up on someone else's answer
            # must not open that person's conversation.
            if parent is None or not same_owner(parent.get("owner_hash"), owner):
                truncated = True
                break
            seen.add(pid)
            chain.append(parent)
            cur = parent
        chain.reverse()
        return chain, truncated

    def thread(self, answer_id: str, max_turns: int = MAX_THREAD_TURNS) -> dict | None:
        """Internal: the conversation that ends at `answer_id`, oldest turn first, at most
        max_turns. Not served by the API (see shared_thread).

        `truncated` is true when an earlier turn has expired or the chain is longer than
        max_turns. None if `answer_id` itself is unknown or expired.
        """
        if not ANSWER_ID_RE.match(answer_id or ""):
            return None
        with self._lock:
            res = self._chain_locked(answer_id, max_turns)
        if res is None:
            return None
        chain, truncated = res
        return {"thread_id": chain[0]["answer_id"], "truncated": truncated, "turns": chain}

    def ping(self) -> bool:
        try:
            with self._lock:
                self._con.execute("SELECT 1 FROM answers LIMIT 1").fetchall()
            return True
        except sqlite3.Error:
            return False

    def close(self) -> None:
        with self._lock:
            try:
                self._con.execute("PRAGMA optimize")
            except sqlite3.Error:
                pass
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
