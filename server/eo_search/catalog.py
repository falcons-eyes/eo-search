"""Video catalogue derived from the index at load time: video list, title search, suggestions.

Everything here is metadata (titles, channels, dates). No transcript text.
"""

from __future__ import annotations

import threading
from collections import Counter, OrderedDict

from . import textproc
from .index import CHANNEL_CODES, Filters, date_int


class Catalog:
    def __init__(self, videos: dict[str, dict]):
        rows = []
        for vid, v in videos.items():
            rows.append({
                "video_id": vid,
                "title": v["title"],
                "fold": textproc.fold(v["title"]),
                "channel_code": CHANNEL_CODES.get(v["channel"], "other"),
                "date": date_int(v["upload_date"]),
            })
        # Newest first; ties by title for a stable order.
        rows.sort(key=lambda r: r["title"])
        rows.sort(key=lambda r: -r["date"])
        self.rows = rows
        counts: Counter[str] = Counter()
        display: dict[str, str] = {}
        for r in rows:
            for name in textproc.title_names(r["title"]):
                key = textproc.fold(name)
                if len(key) < 2:
                    continue
                counts[key] += 1
                display.setdefault(key, name)
        self.names = [(key, display[key], c) for key, c in counts.most_common()]
        self._sugg: OrderedDict[tuple[str, int], list[dict]] = OrderedDict()
        self._lock = threading.Lock()

    def list(self, filters: Filters, q: str = "", sort: str = "newest", limit: int = 24, offset: int = 0) -> tuple[int, list[str]]:
        fq = textproc.fold(q) if q else ""
        hits = [
            r["video_id"] for r in self.rows
            if filters.matches(r["channel_code"], r["date"]) and (not fq or fq in r["fold"])
        ]
        if sort == "oldest":
            hits.reverse()
        return len(hits), hits[offset:offset + limit]

    def suggest(self, q: str, limit: int = 8) -> list[dict]:
        fq = textproc.fold(q)
        if not fq:
            return []
        key = (fq, limit)
        with self._lock:
            hit = self._sugg.get(key)
            if hit is not None:
                self._sugg.move_to_end(key)
                return hit
        out = self._suggest(fq, limit)
        with self._lock:
            self._sugg[key] = out
            while len(self._sugg) > 2048:
                self._sugg.popitem(last=False)
        return out

    def _suggest(self, fq: str, limit: int) -> list[dict]:
        prefix = [(d, c) for key, d, c in self.names if key.startswith(fq)]
        inner = [(d, c) for key, d, c in self.names if fq in key and not key.startswith(fq)]
        names = (prefix + inner)[: max(1, limit // 2 - 1)]
        out: list[dict] = [{"type": "name", "text": d, "videos": c} for d, c in names]
        t_prefix = [r for r in self.rows if r["fold"].startswith(fq)]
        t_inner = [r for r in self.rows if fq in r["fold"] and not r["fold"].startswith(fq)]
        for r in t_prefix + t_inner:
            if len(out) >= limit:
                break
            out.append({"type": "video", "text": r["title"], "video_id": r["video_id"]})
        return out[:limit]
