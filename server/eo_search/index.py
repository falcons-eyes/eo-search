"""Index storage (SQLite FTS5 + dense matrix) and hybrid retrieval."""

from __future__ import annotations

import heapq
import json
import logging
import math
import os
import re
import sqlite3
import threading
import time
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Callable, Iterator

import numpy as np

from . import textproc
from .resilience import LRU, RateLimitedLog

log = logging.getLogger("eo_search.index")

DB_NAME = "eo.sqlite"
EMB_NAME = "emb.npy"
FTS_TOKENIZER = "porter unicode61 remove_diacritics 2"

CHANNEL_CODES = {"EO Korea": "ko", "EO": "en"}

SCHEMA = f"""
CREATE TABLE videos (
  video_id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  channel TEXT NOT NULL,
  upload_date TEXT NOT NULL,
  duration REAL NOT NULL
);
CREATE TABLE chunks (
  id INTEGER PRIMARY KEY,          -- row index into emb.npy
  chunk_id TEXT UNIQUE NOT NULL,
  video_id TEXT NOT NULL REFERENCES videos(video_id),
  seq INTEGER NOT NULL,
  start REAL NOT NULL,
  "end" REAL NOT NULL,
  text TEXT NOT NULL,
  hash TEXT NOT NULL
);
CREATE INDEX chunks_video ON chunks(video_id, seq);
CREATE VIRTUAL TABLE chunks_fts USING fts5(
  title_tok, body_tok, content='', tokenize='{FTS_TOKENIZER}'
);
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


# --------------------------------------------------------------------------- build


def write_index(
    index_dir: str,
    videos: list,
    chunks: list,
    embeddings: np.ndarray,
    meta: dict,
    log: Callable[[str], None] = print,
) -> None:
    """Write a fresh index atomically (tmp files + rename)."""
    os.makedirs(index_dir, exist_ok=True)
    db_tmp = os.path.join(index_dir, DB_NAME + ".tmp")
    emb_tmp = os.path.join(index_dir, "emb.tmp.npy")
    for p in (db_tmp, emb_tmp):
        if os.path.exists(p):
            os.remove(p)

    titles = {v.video_id: v.title for v in videos}
    con = sqlite3.connect(db_tmp)
    try:
        con.executescript(SCHEMA)
        con.executemany(
            "INSERT INTO videos VALUES (?,?,?,?,?)",
            [(v.video_id, v.title, v.channel, v.upload_date, v.duration) for v in videos],
        )
        title_tok_cache: dict[str, str] = {}
        rows, fts_rows = [], []
        for i, c in enumerate(chunks):
            title = titles[c.video_id]
            if c.video_id not in title_tok_cache:
                title_tok_cache[c.video_id] = " ".join(textproc.tokens(title))
            rows.append((i, c.chunk_id, c.video_id, c.seq, c.start, c.end, c.text, c.content_hash(title)))
            body = (c.overlap + " " + c.text) if c.overlap else c.text
            fts_rows.append((i, title_tok_cache[c.video_id], " ".join(textproc.tokens(body))))
            if (i + 1) % 5000 == 0:
                log(f"tokenized {i + 1}/{len(chunks)} chunks")
        con.executemany('INSERT INTO chunks (id, chunk_id, video_id, seq, start, "end", text, hash) VALUES (?,?,?,?,?,?,?,?)', rows)
        con.executemany("INSERT INTO chunks_fts (rowid, title_tok, body_tok) VALUES (?,?,?)", fts_rows)
        con.execute("INSERT INTO chunks_fts(chunks_fts) VALUES('optimize')")
        meta = dict(meta, videos=len(videos), chunks=len(chunks), built_at=int(time.time()))
        con.executemany("INSERT INTO meta VALUES (?,?)", [(k, json.dumps(v)) for k, v in meta.items()])
        con.commit()
    finally:
        con.close()

    np.save(emb_tmp, embeddings.astype(np.float32))
    os.replace(emb_tmp, os.path.join(index_dir, EMB_NAME))
    os.replace(db_tmp, os.path.join(index_dir, DB_NAME))


class EmbeddingCache:
    """hash -> vector cache so that re-running ingest only embeds new/changed chunks.

    Saved periodically during a long run so that a crash can resume.
    """

    def __init__(self, index_dir: str, model_name: str):
        slug = re.sub(r"[^A-Za-z0-9._-]+", "_", model_name)
        d = os.path.join(index_dir, "embcache")
        os.makedirs(d, exist_ok=True)
        self.vec_path = os.path.join(d, f"{slug}.npy")
        self.hash_path = os.path.join(d, f"{slug}.hashes.json")
        self.vectors: dict[str, np.ndarray] = {}
        if os.path.exists(self.vec_path) and os.path.exists(self.hash_path):
            try:
                with open(self.hash_path, encoding="utf-8") as f:
                    hashes = json.load(f)
                mat = np.load(self.vec_path)
                if len(hashes) == len(mat):
                    self.vectors = {h: mat[i] for i, h in enumerate(hashes)}
            except (OSError, ValueError):
                self.vectors = {}

    def __contains__(self, h: str) -> bool:
        return h in self.vectors

    def get(self, h: str) -> np.ndarray:
        return self.vectors[h]

    def put(self, h: str, v: np.ndarray) -> None:
        self.vectors[h] = v.astype(np.float32)

    def save(self, keep: set[str] | None = None) -> None:
        items = [(h, v) for h, v in self.vectors.items() if keep is None or h in keep]
        if not items:
            return
        hashes = [h for h, _ in items]
        mat = np.stack([v for _, v in items])
        tmp_v, tmp_h = self.vec_path + ".tmp.npy", self.hash_path + ".tmp"
        np.save(tmp_v, mat)
        with open(tmp_h, "w", encoding="utf-8") as f:
            json.dump(hashes, f)
        os.replace(tmp_v, self.vec_path)
        os.replace(tmp_h, self.hash_path)


# --------------------------------------------------------------------------- search

DATE_RE = re.compile(r"^(\d{4})(?:-(\d{2})-(\d{2}))?$")
VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
# Candidate pool: every search ranks and de-duplicates this many top results once (cached),
# then pages are slices of it. Date-sorted results are ordered within the same pool, so
# pages stay consistent while paging with `offset`.
POOL = 200
SORT_POOL = POOL  # v2 name
# Ranked depth per retrieval leg (lexical, dense) when building the pool.
POOL_DEPTH = 400
MAX_PER_GROUP = 3
CONN_IDLE = 16  # idle read-only connections kept open (above the search concurrency)

# FTS5 rejects some user queries; that is an empty result, not a database failure.
_FTS_QUERY_ERRORS = ("fts5", "syntax error", "no such column", "unterminated", "unknown special query")


def _fts_syntax_error(e: sqlite3.OperationalError) -> bool:
    msg = str(e).lower()
    return any(m in msg for m in _FTS_QUERY_ERRORS)


def _short(e: BaseException) -> str:
    return str(e).splitlines()[0][:120] if str(e) else ""


def parse_date_bound(value: str | None, end: bool) -> int:
    """`YYYY` or `YYYY-MM-DD` -> YYYYMMDD (inclusive bound); None/"" -> 0. Raises ValueError."""
    if value is None or value == "":
        return 0
    m = DATE_RE.match(value.strip())
    if not m:
        raise ValueError("bad date")
    y = int(m.group(1))
    if not 1900 <= y <= 2999:
        raise ValueError("bad year")
    if m.group(2) is None:
        return y * 10000 + (1231 if end else 101)
    mo, d = int(m.group(2)), int(m.group(3))
    if not (1 <= mo <= 12 and 1 <= d <= 31):
        raise ValueError("bad date")
    return y * 10000 + mo * 100 + d


def date_int(s: str) -> int:
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", s or "")
    return int(m.group(1) + m.group(2) + m.group(3)) if m else 0


@dataclass(frozen=True)
class Filters:
    channel: str = "all"
    date_from: int = 0  # YYYYMMDD inclusive, 0 = open
    date_to: int = 0
    # Restrict to these videos (persona asks: the person's own interviews). None = all.
    videos: frozenset[str] | None = None

    @property
    def active(self) -> bool:
        return (self.channel in ("ko", "en") or bool(self.date_from) or bool(self.date_to)
                or self.videos is not None)

    def matches(self, channel_code: str, date: int, video_id: str | None = None) -> bool:
        """`video_id` is required when the filter restricts videos: without it nothing matches."""
        if self.videos is not None and (video_id is None or video_id not in self.videos):
            return False
        if self.channel in ("ko", "en") and channel_code != self.channel:
            return False
        if (self.date_from or self.date_to) and not date:
            return False
        if self.date_from and date < self.date_from:
            return False
        if self.date_to and date > self.date_to:
            return False
        return True


@dataclass
class Hit:
    idx: int
    score: float
    video_id: str
    channel: str
    title: str
    upload_date: str
    start: float
    end: float
    text: str
    chunk_id: str = ""
    duration: float = 0.0
    seq: int = 0


def make_snippet(text: str, query_toks: list[str], limit: int = 300) -> str:
    """~limit chars of `text`, starting at the sentence with the most query hits."""
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    sents = [s for s in re.split(r"(?<=[.!?。])\s+", text) if s]
    best_i, best_score = 0, 0
    if query_toks:
        for i, s in enumerate(sents):
            low = s.lower()
            score = sum(1 for t in query_toks if t in low)
            if score > best_score:
                best_i, best_score = i, score
    # Include the previous sentence too when it is short, for context.
    if best_i > 0 and len(sents[best_i - 1]) < 80:
        best_i -= 1
    start_pos = len(" ".join(sents[:best_i])) + (1 if best_i else 0)
    # Do not start so late that the snippet comes up short.
    start_pos = max(0, min(start_pos, len(text) - limit))
    if 0 < start_pos:
        sp = text.find(" ", start_pos)
        if sp != -1 and sp - start_pos < 30:
            start_pos = sp + 1
    out = text[start_pos:start_pos + limit]
    if start_pos + limit < len(text):
        cut = out.rfind(" ")
        if cut > limit * 0.7:
            out = out[:cut]
        out = out.rstrip() + "…"
    if start_pos > 0:
        out = "…" + out.lstrip()
    return out


def _rrf(legs: list[list[int]], rrf_k: int = 60) -> dict[int, float]:
    fused: dict[int, float] = {}
    for ranks in legs:
        for r, idx in enumerate(ranks):
            fused[idx] = fused.get(idx, 0.0) + 1.0 / (rrf_k + r + 1)
    return fused


class SearchIndex:
    def __init__(self, index_dir: str, embedder=None, query_cache_size: int = 512, reranker=None, rerank_top_n: int = 30):
        self.index_dir = index_dir
        self.embedder = embedder
        self.reranker = reranker
        self.rerank_top_n = rerank_top_n
        db_path = os.path.join(index_dir, DB_NAME)
        self._db_uri = f"file:{db_path}?mode=ro"
        con = self._connect()
        try:
            self.meta = {k: json.loads(v) for k, v in con.execute("SELECT key, value FROM meta")}
            self.videos = {
                r[0]: {"title": r[1], "channel": r[2], "upload_date": r[3], "duration": r[4]}
                for r in con.execute("SELECT video_id, title, channel, upload_date, duration FROM videos")
            }
            rows = con.execute('SELECT id, video_id, seq, start, "end", text, chunk_id FROM chunks ORDER BY id').fetchall()
        finally:
            con.close()
        n = len(rows)
        if any(r[0] != i for i, r in enumerate(rows)):
            raise RuntimeError("chunk ids are not contiguous")
        self.video_ids = [r[1] for r in rows]
        self.seqs = np.array([r[2] for r in rows], dtype=np.int32)
        self.starts = np.array([r[3] for r in rows], dtype=np.float64)
        self.ends = np.array([r[4] for r in rows], dtype=np.float64)
        self.texts = [r[5] for r in rows]
        self.chunk_ids = [r[6] for r in rows]
        codes = [CHANNEL_CODES.get(self.videos[v]["channel"], "other") for v in self.video_ids]
        self.channel_code = np.array(codes)
        vdate = {vid: date_int(v["upload_date"]) for vid, v in self.videos.items()}
        self.chunk_date = np.array([vdate[v] for v in self.video_ids], dtype=np.int32)
        # Chunk rows of each video, in seq order (derived; no re-ingest needed).
        per_video: dict[str, list[int]] = {}
        for i, vid in enumerate(self.video_ids):
            per_video.setdefault(vid, []).append(i)
        self.video_chunks = {vid: np.array(sorted(ids, key=lambda i: self.seqs[i]), dtype=np.int64) for vid, ids in per_video.items()}
        self.emb = np.load(os.path.join(index_dir, EMB_NAME))
        if self.emb.shape[0] != n:
            raise RuntimeError("embedding matrix does not match chunk table")
        self._qcache: OrderedDict[str, np.ndarray] = OrderedDict()
        self._qcache_size = query_cache_size
        self._qlock = threading.Lock()
        self._rcache: OrderedDict[tuple, list[tuple[int, float]]] = OrderedDict()
        self._rcache_size = 256
        self._pcache: LRU[tuple, list[tuple[int, float]]] = LRU(256)
        self._masks: LRU[Filters, np.ndarray] = LRU(64)
        # Small pool of read-only connections. A connection is checked out for one query
        # and returned, so worker threads that come and go (anyio retires idle threads)
        # never strand one. At most CONN_IDLE stay open while idle.
        self._idle: list[sqlite3.Connection] = []
        self._pool_lock = threading.Lock()
        self._open = 0
        self._closed = False
        # Dense search health for /api/ready only: False after the last dense query failed.
        # Caching decisions use the per-call degraded flag, never this shared attribute.
        self.dense_ok = True
        self.dense_failures = 0
        self._warn = RateLimitedLog(60.0)

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self._db_uri, uri=True, check_same_thread=False)

    @property
    def open_connections(self) -> int:
        return self._open

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        """Check out a connection for one query; it goes back to the pool afterwards."""
        with self._pool_lock:
            if self._closed:
                raise sqlite3.ProgrammingError("index is closed")
            con = self._idle.pop() if self._idle else None
            if con is None:
                self._open += 1
        if con is None:
            try:
                con = self._connect()
            except BaseException:
                with self._pool_lock:
                    self._open -= 1
                raise
        try:
            yield con
        finally:
            with self._pool_lock:
                keep = not self._closed and len(self._idle) < CONN_IDLE
                if keep:
                    self._idle.append(con)
                else:
                    self._open -= 1
            if not keep:
                try:
                    con.close()
                except sqlite3.Error:
                    pass

    def close(self) -> None:
        with self._pool_lock:
            self._closed = True
            idle, self._idle = self._idle, []
            self._open -= len(idle)
        for con in idle:
            try:
                con.close()
            except sqlite3.Error:
                pass

    def ping(self) -> bool:
        try:
            with self._conn() as con:
                con.execute("SELECT 1 FROM meta LIMIT 1").fetchall()
            return True
        except sqlite3.Error:
            return False

    @property
    def n_videos(self) -> int:
        return len(self.videos)

    @property
    def n_chunks(self) -> int:
        return len(self.texts)

    @property
    def rerank_enabled(self) -> bool:
        return self.reranker is not None

    def clear_caches(self) -> None:
        with self._qlock:
            self._qcache.clear()
            self._rcache.clear()
        self._pcache.clear()

    # -- metadata ------------------------------------------------------------------

    def video_obj(self, vid: str) -> dict:
        v = self.videos[vid]
        dur = v.get("duration")
        return {
            "video_id": vid,
            "title": v["title"],
            "channel": v["channel"],
            "upload_date": v["upload_date"],
            "duration": round(float(dur), 1) if isinstance(dur, (int, float)) and dur > 0 else None,
            "url": f"https://www.youtube.com/watch?v={vid}",
        }

    def channel_stats(self) -> list[dict]:
        out = []
        for name, code in CHANNEL_CODES.items():
            dates = sorted(v["upload_date"] for v in self.videos.values() if v["channel"] == name and v["upload_date"])
            n = sum(1 for v in self.videos.values() if v["channel"] == name)
            if n:
                out.append({"code": code, "name": name, "videos": n,
                            "first": dates[0] if dates else None, "last": dates[-1] if dates else None})
        return out

    # -- retrieval legs ----------------------------------------------------------

    def _mask(self, f: Filters) -> np.ndarray | None:
        if not f.active:
            return None
        m = self._masks.get(f)
        if m is None:
            m = np.ones(len(self.texts), dtype=bool)
            if f.channel in ("ko", "en"):
                m &= self.channel_code == f.channel
            if f.date_from or f.date_to:
                m &= self.chunk_date > 0
            if f.date_from:
                m &= self.chunk_date >= f.date_from
            if f.date_to:
                m &= self.chunk_date <= f.date_to
            if f.videos is not None:
                vm = np.zeros(len(self.texts), dtype=bool)
                for vid in f.videos:
                    rows = self.video_chunks.get(vid)
                    if rows is not None:
                        vm[rows] = True
                m &= vm
            self._masks.put(f, m)
        return m

    def lexical(self, q: str, channel_or_filters: "str | Filters" = "all", limit: int = 100,
                rowid_range: tuple[int, int] | None = None) -> list[int]:
        return self._lexical(q, channel_or_filters, limit, rowid_range)[0]

    def _lexical(self, q: str, channel_or_filters: "str | Filters" = "all", limit: int = 100,
                 rowid_range: tuple[int, int] | None = None) -> tuple[list[int], bool]:
        """(ids, ok). ok is False when the database failed (not for a query FTS rejects)."""
        f = channel_or_filters if isinstance(channel_or_filters, Filters) else Filters(channel=channel_or_filters)
        match = textproc.fts_query(q)
        if not match:
            return [], True
        mask = self._mask(f)
        fetch = limit if mask is None else min(limit * 5, 3000)
        sql = "SELECT rowid FROM chunks_fts WHERE chunks_fts MATCH ?"
        args: list = [match]
        if f.videos is not None:
            # A handful of videos among thousands: restrict inside SQLite so that the
            # bm25 top-N is taken over their chunks only (post-filtering would miss them).
            vids = sorted(v for v in f.videos if v in self.video_chunks)
            if not vids:
                return [], True
            sql += f" AND rowid IN (SELECT id FROM chunks WHERE video_id IN ({','.join('?' * len(vids))}))"
            args += vids
        if rowid_range is not None:
            sql += " AND rowid BETWEEN ? AND ?"
            args += [int(rowid_range[0]), int(rowid_range[1])]
        sql += " ORDER BY bm25(chunks_fts, 2.0, 1.0) LIMIT ?"
        args.append(fetch)
        try:
            with self._conn() as con:
                rows = con.execute(sql, args).fetchall()
        except sqlite3.OperationalError as e:
            if _fts_syntax_error(e):
                return [], True
            if self._warn.ok("lexical"):
                log.warning("full-text search failed (%s: %s)", type(e).__name__, _short(e))
            return [], False
        except sqlite3.Error as e:  # e.g. ProgrammingError after close() at shutdown
            if self._warn.ok("lexical"):
                log.warning("full-text search failed (%s)", type(e).__name__)
            return [], False
        ids = [r[0] for r in rows]
        if mask is not None:
            ids = [i for i in ids if mask[i]]
        return ids[:limit], True

    def query_vector(self, q: str) -> np.ndarray:
        key = q.strip()
        with self._qlock:
            if key in self._qcache:
                self._qcache.move_to_end(key)
                return self._qcache[key]
        enc_one = getattr(self.embedder, "encode_query", None)
        v = enc_one(key) if enc_one is not None else self.embedder.encode([key], batch_size=1)[0]
        with self._qlock:
            self._qcache[key] = v
            if len(self._qcache) > self._qcache_size:
                self._qcache.popitem(last=False)
        return v

    def _dense_safe(self, fn: Callable[[], list[int]]) -> tuple[list[int], bool]:
        """Run a dense leg; on any failure fall back to lexical only (logged, not raised)."""
        if self.embedder is None:
            return [], False
        try:
            out = fn()
        except Exception as e:  # noqa: BLE001 - search must keep working without the model
            self.dense_ok = False
            self.dense_failures += 1
            if self._warn.ok("dense"):
                log.warning("dense search failed (%s); using full-text search only", type(e).__name__)
            return [], False
        if not self.dense_ok:
            log.info("dense search recovered")
        self.dense_ok = True
        return out, True

    def dense(self, q: str, channel_or_filters: "str | Filters" = "all", limit: int = 100) -> list[int]:
        if self.embedder is None:
            return []
        f = channel_or_filters if isinstance(channel_or_filters, Filters) else Filters(channel=channel_or_filters)
        qv = self.query_vector(q)
        scores = self.emb @ qv
        mask = self._mask(f)
        if mask is not None:
            scores = np.where(mask, scores, -np.inf)
        limit = min(limit, len(scores))
        if limit <= 0:
            return []
        top = np.argpartition(-scores, limit - 1)[:limit]
        top = top[np.argsort(-scores[top])]
        return [int(i) for i in top if np.isfinite(scores[i])]

    def _rerank(self, q: str, order: list[int], fused: dict[int, float]) -> list[tuple[int, float]]:
        top = order[: self.rerank_top_n]
        docs = [f"{self.videos[self.video_ids[i]]['title']}\n{self.texts[i]}" for i in top]
        logits = self.reranker.score(q, docs)
        # Reranked candidates always come before the rest; 1 + sigmoid keeps scores positive
        # so the same-video discount below behaves as with RRF scores.
        head = [(i, 1.0 + 1.0 / (1.0 + math.exp(-float(s)))) for i, s in zip(top, logits)]
        head.sort(key=lambda t: -t[1])
        return head + [(i, fused[i]) for i in order[self.rerank_top_n:]]

    def ranked(self, q: str, filters: Filters, depth: int = 100) -> list[tuple[int, float]]:
        """Fused (and optionally reranked) candidates, best first. Cached per query/filters."""
        return self.ranked_info(q, filters, depth)[0]

    def ranked_info(self, q: str, filters: Filters, depth: int = 100) -> tuple[list[tuple[int, float]], bool]:
        """(candidates, degraded). degraded is per call: a leg (full-text, dense or rerank)
        failed for this query, so the result is not cached."""
        key = (q.strip(), filters, depth, self.reranker is not None)
        with self._qlock:
            hit = self._rcache.get(key)
            if hit is not None:
                self._rcache.move_to_end(key)
                return hit, False
        lex, lex_ok = self._lexical(q, filters, depth)
        den, dense_ok = self._dense_safe(lambda: self.dense(q, filters, depth))
        if self.embedder is None:
            dense_ok = True  # FTS-only by configuration is not a degradation
        fused = _rrf([den, lex])
        order = sorted(fused, key=lambda i: -fused[i])
        out = [(i, fused[i]) for i in order]
        if self.reranker is not None and order:
            try:
                out = self._rerank(q, order, fused)
            except Exception as e:  # noqa: BLE001 - keep the fused order
                dense_ok = False
                if self._warn.ok("rerank"):
                    log.warning("rerank failed (%s); using fused order", type(e).__name__)
        if not (dense_ok and lex_ok):
            return out, True  # degraded: do not cache, so that recovery shows up at once
        with self._qlock:
            self._rcache[key] = out
            if len(self._rcache) > self._rcache_size:
                self._rcache.popitem(last=False)
        return out, False

    def select(self, ranked: list[tuple[int, float]], n: int, max_per_video: int = 2,
               same_video_discount: float = 0.7) -> list[tuple[int, float]]:
        """Greedy diverse pick: further chunks of an already-chosen video are discounted,
        neighbouring windows of a chosen chunk are dropped, at most max_per_video per video.

        Lazy greedy with a heap: an entry's effective score only goes down as its video
        gets picks, so a popped entry whose pick count is unchanged is the true maximum
        (ties go to the earlier position, as in a linear scan).
        """
        score = dict(ranked)
        heap = [(-sc, pos, idx, 0) for pos, (idx, sc) in enumerate(ranked)]
        heapq.heapify(heap)
        chosen: list[tuple[int, float]] = []
        per_video: dict[str, list[int]] = {}
        while len(chosen) < n and heap:
            neg, pos, idx, seen = heapq.heappop(heap)
            taken = per_video.setdefault(self.video_ids[idx], [])
            if len(taken) != seen:
                eff = score[idx] * (same_video_discount ** len(taken)) if taken else score[idx]
                heapq.heappush(heap, (-eff, pos, idx, len(taken)))
                continue
            if len(taken) >= max_per_video:
                continue
            if any(abs(int(self.seqs[idx]) - int(self.seqs[j])) <= 1 for j in taken):
                continue
            taken.append(idx)
            chosen.append((idx, score[idx]))
        return chosen

    def _hit(self, idx: int, score: float) -> Hit:
        vid = self.video_ids[idx]
        v = self.videos[vid]
        return Hit(
            idx=idx, score=score, video_id=vid, channel=v["channel"], title=v["title"],
            upload_date=v["upload_date"], start=float(self.starts[idx]), end=float(self.ends[idx]),
            text=self.texts[idx], chunk_id=self.chunk_ids[idx], duration=float(v.get("duration") or 0.0),
            seq=int(self.seqs[idx]),
        )

    @staticmethod
    def _depth(need: int) -> int:
        return min(400, max(100, need * 3))

    def _date_sorted(self, items: list, sort: str, idx_of) -> list:
        if sort not in ("newest", "oldest"):
            return items
        sign = -1 if sort == "newest" else 1
        # Stable: ties keep relevance order.
        return sorted(items, key=lambda it: sign * int(self.chunk_date[idx_of(it)]))

    # -- public queries ------------------------------------------------------------

    def pool(self, q: str, filters: Filters) -> list[tuple[int, float]]:
        """Top POOL diverse candidates (relevance order), cached per query and filters."""
        return self.pool_info(q, filters)[0]

    def pool_info(self, q: str, filters: Filters) -> tuple[list[tuple[int, float]], bool]:
        """(pool, degraded). Only a pool built with every leg healthy is cached."""
        key = (q.strip(), filters, self.reranker is not None)
        hit = self._pcache.get(key)
        if hit is not None:
            return hit, False
        ranked, degraded = self.ranked_info(q, filters, POOL_DEPTH)
        out = self.select(ranked, POOL)
        if not degraded:
            self._pcache.put(key, out)
        return out, degraded

    def search(self, q: str, k: int = 10, channel: str = "all", filters: Filters | None = None,
               max_per_video: int = 2) -> list[Hit]:
        return self.search_info(q, k, channel, filters, max_per_video)[0]

    def search_info(self, q: str, k: int = 10, channel: str = "all", filters: Filters | None = None,
                    max_per_video: int = 2) -> tuple[list[Hit], bool]:
        """(hits, degraded)."""
        f = filters or Filters(channel=channel)
        if max_per_video == 2 and k <= POOL:
            chosen, degraded = self.pool_info(q, f)
            chosen = chosen[:k]
        else:
            ranked, degraded = self.ranked_info(q, f, POOL_DEPTH)
            chosen = self.select(ranked, k, max_per_video=max_per_video)
        return [self._hit(i, s) for i, s in chosen], degraded

    def page(self, q: str, filters: Filters, k: int = 10, offset: int = 0,
             sort: str = "relevance") -> tuple[list[Hit], int, bool]:
        """One page of the candidate pool: (hits, total, total_capped)."""
        chosen = self._date_sorted(self.pool(q, filters), sort, lambda it: it[0])
        page = chosen[offset:offset + k]
        return [self._hit(i, s) for i, s in page], len(chosen), len(chosen) >= POOL

    def search_page(self, q: str, filters: Filters, k: int = 10, offset: int = 0,
                    sort: str = "relevance") -> tuple[list[Hit], bool]:
        hits, total, _ = self.page(q, filters, k, offset, sort)
        return hits, total > offset + k

    def group_page(self, q: str, filters: Filters, k: int = 10, offset: int = 0,
                   sort: str = "relevance") -> tuple[list[tuple[str, list[Hit]]], int, bool]:
        """Videos among the top POOL fused candidates, each with up to MAX_PER_GROUP
        non-adjacent moments: (page, total distinct videos, total_capped)."""
        ranked = self.ranked(q, filters, POOL_DEPTH)
        order: list[str] = []
        seen: set[str] = set()
        for idx, _ in ranked[:POOL]:
            vid = self.video_ids[idx]
            if vid not in seen:
                seen.add(vid)
                order.append(vid)
        if sort in ("newest", "oldest"):
            sign = -1 if sort == "newest" else 1
            vdate = {vid: int(self.chunk_date[self.video_chunks[vid][0]]) for vid in order}
            order = sorted(order, key=lambda v: sign * vdate[v])
        page_vids = order[offset:offset + k]
        want = set(page_vids)
        groups: dict[str, list[tuple[int, float]]] = {v: [] for v in page_vids}
        for idx, sc in ranked:
            vid = self.video_ids[idx]
            if vid not in want:
                continue
            g = groups[vid]
            if len(g) >= MAX_PER_GROUP:
                continue
            if any(abs(int(self.seqs[idx]) - int(self.seqs[j])) <= 1 for j, _ in g):
                continue
            g.append((idx, sc))
        page = [(vid, [self._hit(i, s) for i, s in groups[vid]]) for vid in page_vids]
        return page, len(order), len(ranked) > POOL

    def search_groups(self, q: str, filters: Filters, k: int = 10, offset: int = 0,
                      sort: str = "relevance") -> tuple[list[tuple[str, list[Hit]]], bool]:
        page, total, _ = self.group_page(q, filters, k, offset, sort)
        return page, total > offset + k

    def moments(self, video_id: str, q: str, k: int = 5) -> list[Hit]:
        ids = self.video_chunks.get(video_id)
        if ids is None or not len(ids):
            return []
        lo, hi = int(ids.min()), int(ids.max())
        idset = {int(i) for i in ids}
        lex = [i for i in self.lexical(q, Filters(), 50, rowid_range=(lo, hi)) if i in idset]
        def dense_leg() -> list[int]:
            qv = self.query_vector(q)
            sc = self.emb[ids] @ qv
            return [int(ids[j]) for j in np.argsort(-sc)[:50]]

        den, _ = self._dense_safe(dense_leg)
        fused = _rrf([den, lex])
        order = sorted(fused, key=lambda i: -fused[i])
        picked: list[int] = []
        for i in order:
            if any(abs(int(self.seqs[i]) - int(self.seqs[j])) <= 1 for j in picked):
                continue
            picked.append(i)
            if len(picked) >= k:
                break
        return [self._hit(i, fused[i]) for i in picked]


def to_source(n: int, hit: Hit, query_toks: list[str]) -> dict:
    t = int(math.floor(hit.start))
    return {
        "n": n,
        "chunk_id": hit.chunk_id,
        "video_id": hit.video_id,
        "channel": hit.channel,
        "title": hit.title,
        "upload_date": hit.upload_date,
        "duration": round(hit.duration, 1) if hit.duration and hit.duration > 0 else None,
        "start": round(hit.start, 1),
        "end": round(hit.end, 1),
        "url": f"https://www.youtube.com/watch?v={hit.video_id}&t={t}s",
        "snippet": make_snippet(hit.text, query_toks),
    }
