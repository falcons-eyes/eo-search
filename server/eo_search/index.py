"""Index storage (SQLite FTS5 + dense matrix) and hybrid retrieval."""

from __future__ import annotations

import json
import math
import os
import re
import sqlite3
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Callable

import numpy as np

from . import textproc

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


class SearchIndex:
    def __init__(self, index_dir: str, embedder=None, query_cache_size: int = 512):
        self.index_dir = index_dir
        self.embedder = embedder
        db_path = os.path.join(index_dir, DB_NAME)
        self._db_uri = f"file:{db_path}?mode=ro"
        con = self._connect()
        try:
            self.meta = {k: json.loads(v) for k, v in con.execute("SELECT key, value FROM meta")}
            self.videos = {
                r[0]: {"title": r[1], "channel": r[2], "upload_date": r[3], "duration": r[4]}
                for r in con.execute("SELECT video_id, title, channel, upload_date, duration FROM videos")
            }
            rows = con.execute('SELECT id, video_id, seq, start, "end", text FROM chunks ORDER BY id').fetchall()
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
        codes = [CHANNEL_CODES.get(self.videos[v]["channel"], "other") for v in self.video_ids]
        self.channel_code = np.array(codes)
        self.emb = np.load(os.path.join(index_dir, EMB_NAME))
        if self.emb.shape[0] != n:
            raise RuntimeError("embedding matrix does not match chunk table")
        self._qcache: OrderedDict[str, np.ndarray] = OrderedDict()
        self._qcache_size = query_cache_size
        self._qlock = threading.Lock()

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self._db_uri, uri=True, check_same_thread=False)

    @property
    def n_videos(self) -> int:
        return len(self.videos)

    @property
    def n_chunks(self) -> int:
        return len(self.texts)

    # -- retrieval legs ----------------------------------------------------------

    def _mask(self, channel: str) -> np.ndarray | None:
        if channel in ("ko", "en"):
            return self.channel_code == channel
        return None

    def lexical(self, q: str, channel: str, limit: int = 100) -> list[int]:
        match = textproc.fts_query(q)
        if not match:
            return []
        con = self._connect()
        try:
            rows = con.execute(
                "SELECT rowid FROM chunks_fts WHERE chunks_fts MATCH ? ORDER BY bm25(chunks_fts, 2.0, 1.0) LIMIT ?",
                (match, limit * 3 if channel in ("ko", "en") else limit),
            ).fetchall()
        except sqlite3.OperationalError:
            return []
        finally:
            con.close()
        ids = [r[0] for r in rows]
        if channel in ("ko", "en"):
            ids = [i for i in ids if self.channel_code[i] == channel]
        return ids[:limit]

    def query_vector(self, q: str) -> np.ndarray:
        key = q.strip()
        with self._qlock:
            if key in self._qcache:
                self._qcache.move_to_end(key)
                return self._qcache[key]
        v = self.embedder.encode([key], batch_size=1)[0]
        with self._qlock:
            self._qcache[key] = v
            if len(self._qcache) > self._qcache_size:
                self._qcache.popitem(last=False)
        return v

    def dense(self, q: str, channel: str, limit: int = 100) -> list[int]:
        if self.embedder is None:
            return []
        qv = self.query_vector(q)
        scores = self.emb @ qv
        mask = self._mask(channel)
        if mask is not None:
            scores = np.where(mask, scores, -np.inf)
        limit = min(limit, len(scores))
        top = np.argpartition(-scores, limit - 1)[:limit]
        top = top[np.argsort(-scores[top])]
        return [int(i) for i in top if np.isfinite(scores[i])]

    # -- fusion ---------------------------------------------------------------------

    def search(
        self,
        q: str,
        k: int = 10,
        channel: str = "all",
        max_per_video: int = 2,
        rrf_k: int = 60,
        depth: int = 100,
        same_video_discount: float = 0.7,
    ) -> list[Hit]:
        lex = self.lexical(q, channel, depth)
        den = self.dense(q, channel, depth)
        fused: dict[int, float] = {}
        for ranks, weight in ((den, 1.0), (lex, 1.0)):
            for r, idx in enumerate(ranks):
                fused[idx] = fused.get(idx, 0.0) + weight / (rrf_k + r + 1)
        order = sorted(fused, key=lambda i: -fused[i])

        # Greedy selection: each further chunk from an already-chosen video is
        # discounted (diversity across videos); neighbouring windows of a chosen
        # chunk are dropped (dedupe), and a video contributes at most max_per_video.
        chosen: list[int] = []
        per_video: dict[str, list[int]] = {}
        pool = order[: max(depth, k * 10)]
        while len(chosen) < k and pool:
            best, best_eff = None, -1.0
            for idx in pool:
                taken = per_video.get(self.video_ids[idx], [])
                eff = fused[idx] * (same_video_discount ** len(taken))
                if eff > best_eff:
                    best, best_eff = idx, eff
            pool.remove(best)
            vid = self.video_ids[best]
            taken = per_video.setdefault(vid, [])
            if len(taken) >= max_per_video:
                continue
            if any(abs(int(self.seqs[best]) - int(self.seqs[j])) <= 1 for j in taken):
                continue
            taken.append(best)
            chosen.append(best)


        hits = []
        for idx in chosen:
            vid = self.video_ids[idx]
            v = self.videos[vid]
            hits.append(
                Hit(
                    idx=idx,
                    score=fused[idx],
                    video_id=vid,
                    channel=v["channel"],
                    title=v["title"],
                    upload_date=v["upload_date"],
                    start=float(self.starts[idx]),
                    end=float(self.ends[idx]),
                    text=self.texts[idx],
                )
            )
        return hits


def to_source(n: int, hit: Hit, query_toks: list[str]) -> dict:
    t = int(math.floor(hit.start))
    return {
        "n": n,
        "video_id": hit.video_id,
        "channel": hit.channel,
        "title": hit.title,
        "upload_date": hit.upload_date,
        "start": round(hit.start, 1),
        "end": round(hit.end, 1),
        "url": f"https://www.youtube.com/watch?v={hit.video_id}&t={t}s",
        "snippet": make_snippet(hit.text, query_toks),
    }
