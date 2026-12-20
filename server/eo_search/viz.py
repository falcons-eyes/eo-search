"""Visual views over the archive (v5): keyword trends and the map of people.

Trends: for each curated keyword, how many videos published in each half-year mention it,
counted straight from the transcripts (no LLM). A visitor can open the moments behind
any point; each is a ~300-char snippet, like search results.

Map: 2-D positions of the people in "CEO와 대화", computed offline by viz_build.py from
the index's own chunk embeddings and written to {persona_dir}/map.json. This module only
reads and validates that file and joins it with the live persona registry.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
from dataclasses import dataclass, field

from .index import CHANNEL_CODES, make_snippet

log = logging.getLogger("eo_search.viz")


@dataclass(frozen=True)
class Term:
    id: str
    ko: str
    en: str
    pattern: str
    flags: int = re.I

    @property
    def needles(self) -> tuple[str, ...]:
        """Lower-case literals one of which must appear for the pattern to match: a cheap
        substring pre-check before the regex (16k chunks x 17 terms on a small CPU)."""
        out = []
        for alt in _split_alternatives(self.pattern):
            lit = re.sub(r"\(\?<?[!=][^)]*\)", "", alt)       # drop look-arounds
            lit = re.sub(r"\(\?:[^)]*\)\??", " ", lit)        # groups break the literal
            lit = re.sub(r"\[[^\]]*\]", " ", lit)              # a class is not a literal
            lit = re.sub(r"(\\.|[^\\()])[?*]", " ", lit)        # an optional character is not required
            lit = re.sub(r"\\.|[()?*+.{}^$|]", " ", lit)        # escapes and meta characters
            parts = [w for w in lit.lower().split() if w]
            if not parts:
                return ()  # an alternative with no literal: always run the regex
            out.append(max(parts, key=len))
        return tuple(dict.fromkeys(out))

    @property
    def rx(self) -> re.Pattern:
        return re.compile(self.pattern, self.flags)


# Curated keywords. A pattern matches Korean and English transcripts alike; English words
# are bounded so "said" never counts as "AI". Order is the default display order.
TERMS: tuple[Term, ...] = (
    Term("ai", "AI", "AI", r"(?<![A-Za-z])A\.?I(?![A-Za-z])|인공지능|에이아이|(?<![A-Za-z])LLMs?(?![A-Za-z])|(?<![A-Za-z])GPT|지피티|생성형", 0),
    Term("agents", "AI 에이전트", "AI agents", r"에이전트|AI agents?|agentic"),
    Term("covid", "코로나·팬데믹", "COVID", r"코로나|covid|팬데믹|pandemic"),
    Term("metaverse", "메타버스", "Metaverse", r"메타버스|metaverse"),
    Term("crypto", "크립토·NFT", "Crypto & NFT", r"(?<![A-Za-z])NFTs?(?![A-Za-z])|블록체인|blockchain|crypto|크립토|가상화폐|암호화폐|비트코인|bitcoin|web ?3|웹 ?3"),
    Term("winter", "혹한기·구조조정", "Downturn & layoffs", r"혹한기|빙하기|구조조정|레이오프|layoffs?|감원|정리해고|funding winter|downturn"),
    Term("global", "해외 진출", "Going global", r"해외 ?진출|글로벌 ?진출|미국 ?진출|일본 ?진출|해외 ?시장|글로벌 ?시장|go(?:ing)? global"),
    Term("pmf", "PMF", "PMF", r"(?<![A-Za-z])PMF(?![A-Za-z])|product[- ]market fit|프로덕트 ?마켓 ?핏|제품 ?시장 ?적합"),
    Term("pivot", "피벗", "Pivot", r"피벗|pivot"),
    Term("ipo", "상장·IPO", "IPO", r"(?<![A-Za-z])IPO(?![A-Za-z])|기업 ?공개|상장(?!률)|go(?:ing)? public", 0),
    Term("remote", "원격 근무", "Remote work", r"원격 ?근무|재택 ?근무|리모트 ?워크|remote work|work from home|(?<![A-Za-z])WFH(?![A-Za-z])"),
    Term("creator", "크리에이터", "Creators", r"크리에이터|유튜버|인플루언서|creators?(?![A-Za-z])|influencers?|youtubers?"),
    Term("robot", "로봇", "Robotics", r"로봇|로보틱스|휴머노이드|robots?(?![A-Za-z])|robotics|humanoid"),
    Term("chips", "반도체·GPU", "Chips & GPUs", r"반도체|semiconductor|(?<![A-Za-z])GPUs?(?![A-Za-z])|엔비디아|nvidia"),
    Term("climate", "기후·탄소", "Climate", r"기후|탄소|climate|carbon|(?<![A-Za-z])ESG(?![A-Za-z])|넷 ?제로|net zero"),
    Term("bio", "바이오·헬스케어", "Bio & health", r"바이오|헬스케어|biotech|healthcare|디지털 ?헬스|digital health"),
    Term("burnout", "번아웃·멘탈", "Burnout", r"번아웃|burn ?out|멘탈|우울|mental health|depression"),
)
TERMS_BY_ID = {t.id: t for t in TERMS}


def _split_alternatives(pattern: str) -> list[str]:
    """Top-level `|` alternatives (not inside groups or classes)."""
    out, depth, cls, cur, i = [], 0, False, "", 0
    while i < len(pattern):
        c = pattern[i]
        if c == "\\" and i + 1 < len(pattern):
            cur += pattern[i:i + 2]
            i += 2
            continue
        if cls:
            cls = c != "]"
        elif c == "[":
            cls = True
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
        elif c == "|" and depth == 0:
            out.append(cur)
            cur = ""
            i += 1
            continue
        cur += c
        i += 1
    out.append(cur)
    return out
DEFAULT_TERMS = ("ai", "covid", "metaverse", "crypto", "winter", "agents")
MIN_PERIOD_VIDEOS = 8  # leading half-years with fewer videos are left out (too noisy)
MAX_MOMENTS = 20
PERIOD_RE = re.compile(r"^(\d{4})-H([12])$")


def period_of(date: str) -> str | None:
    m = re.match(r"^(\d{4})-(\d{2})", date or "")
    if not m:
        return None
    return f"{m.group(1)}-H{1 if int(m.group(2)) <= 6 else 2}"


def period_bounds(pid: str) -> tuple[str, str]:
    y, h = PERIOD_RE.match(pid).groups()
    return (f"{y}-01-01", f"{y}-06-30") if h == "1" else (f"{y}-07-01", f"{y}-12-31")


def _next_period(pid: str) -> str:
    y, h = PERIOD_RE.match(pid).groups()
    return f"{y}-H2" if h == "1" else f"{int(y) + 1}-H1"


@dataclass
class Trends:
    """Keyword mentions per half-year, built once per index (about a second for 16k chunks)."""

    periods: list[str]
    # scope ("all" | "ko" | "en") -> period -> number of videos published
    videos: dict[str, dict[str, int]]
    # term id -> video id -> chunk rows that match, in video order
    matches: dict[str, dict[str, list[int]]]
    video_period: dict[str, str]
    video_scope: dict[str, str]
    _series: dict[str, dict] = field(default_factory=dict)

    @classmethod
    def build(cls, index) -> Trends:
        video_period: dict[str, str] = {}
        video_scope: dict[str, str] = {}
        for vid, v in index.videos.items():
            p = period_of(v.get("upload_date") or "")
            if p:
                video_period[vid] = p
                video_scope[vid] = CHANNEL_CODES.get(v.get("channel"), "other")
        counts: dict[str, dict[str, int]] = {"all": {}, "ko": {}, "en": {}}
        for vid, p in video_period.items():
            counts["all"][p] = counts["all"].get(p, 0) + 1
            sc = video_scope[vid]
            if sc in counts:
                counts[sc][p] = counts[sc].get(p, 0) + 1
        periods: list[str] = []
        if counts["all"]:
            first = min(counts["all"])
            last = max(counts["all"])
            # Skip the thin early half-years; keep every half-year after the first full one.
            while first != last and counts["all"].get(first, 0) < MIN_PERIOD_VIDEOS:
                first = _next_period(first)
            p = first
            while True:
                periods.append(p)
                if p == last:
                    break
                p = _next_period(p)
        compiled = [(t.id, t.rx, t.needles) for t in TERMS]
        matches: dict[str, dict[str, list[int]]] = {t.id: {} for t in TERMS}
        for i, (vid, text) in enumerate(zip(index.video_ids, index.texts)):
            if vid not in video_period:
                continue
            low = text.lower()
            for tid, rx, needles in compiled:
                if needles and not any(n in low for n in needles):
                    continue
                if rx.search(text):
                    matches[tid].setdefault(vid, []).append(i)
        for rows in (r for m in matches.values() for r in m.values()):
            rows.sort(key=lambda i: index.seqs[i])
        return cls(periods, counts, matches, video_period, video_scope)

    def series(self, scope: str = "all") -> dict:
        if scope not in self._series:
            in_scope = (lambda v: True) if scope == "all" else (lambda v: self.video_scope.get(v) == scope)
            pos = {p: i for i, p in enumerate(self.periods)}
            terms = []
            for t in TERMS:
                hits = [0] * len(self.periods)
                total = 0
                for vid in self.matches[t.id]:
                    if not in_scope(vid):
                        continue
                    i = pos.get(self.video_period[vid])
                    if i is not None:
                        hits[i] += 1
                        total += 1
                terms.append({"id": t.id, "label": {"ko": t.ko, "en": t.en}, "videos": hits, "total": total})
            per = self.videos.get(scope, {})
            self._series[scope] = {
                "basis": "videos",
                "periods": [{"id": p, "from": period_bounds(p)[0], "to": period_bounds(p)[1],
                             "videos": per.get(p, 0)} for p in self.periods],
                "terms": terms,
                "default": list(DEFAULT_TERMS),
            }
        return self._series[scope]

    def moments(self, index, term_id: str, period: str, scope: str = "all", limit: int = 12) -> tuple[int, list]:
        """(number of videos, up to `limit` moments): one per video, the chunk with the most
        mentions, newest video first."""
        term = TERMS_BY_ID[term_id]
        rx = term.rx
        picked = []
        for vid, rows in self.matches[term_id].items():
            if self.video_period.get(vid) != period or (scope != "all" and self.video_scope.get(vid) != scope):
                continue
            best = max(rows, key=lambda i: (len(rx.findall(index.texts[i])), -int(index.seqs[i])))
            picked.append((index.videos[vid].get("upload_date") or "", vid, best))
        picked.sort(key=lambda x: (x[0], x[1]), reverse=True)
        out = []
        for n, (_, _, row) in enumerate(picked[:limit], 1):
            hit = index._hit(row, 0.0)
            toks = sorted({m.lower() for m in rx.findall(hit.text) if isinstance(m, str) and m.strip()})
            t = int(math.floor(hit.start))
            out.append({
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
                "snippet": snippet_around(hit.text, rx),
                "match": toks[:4],
            })
        return len(picked), out


def snippet_around(text: str, rx: re.Pattern, limit: int = 300) -> str:
    """~limit chars of `text` with the first keyword match about a third of the way in.
    ASR text often has no sentence marks, so this cuts at spaces, not sentences."""
    text = " ".join(text.split())
    m = rx.search(text)
    if m is None or len(text) <= limit:
        return make_snippet(text, [], limit)
    start = max(0, min(m.start() - limit // 3, len(text) - limit))
    if start:
        sp = text.find(" ", start)
        if sp != -1 and sp < m.start():
            start = sp + 1
    end = min(len(text), start + limit)
    if end < len(text):
        sp = text.rfind(" ", start, end)
        if sp > m.end():
            end = sp
    out = text[start:end].strip()
    return ("…" if start else "") + out + ("…" if end < len(text) else "")


# ---------------------------------------------------------------------------- map

MAX_MAP_BYTES = 4 * 1024 * 1024
MAX_LABEL = 40


def _label(v) -> dict | None:
    if not isinstance(v, dict):
        return None
    ko = str(v.get("ko") or "").strip()[:MAX_LABEL]
    en = str(v.get("en") or "").strip()[:MAX_LABEL]
    return {"ko": ko or en, "en": en or ko} if (ko or en) else None


@dataclass
class PeopleMap:
    built_at: str | None
    points: dict[str, tuple[float, float, int]]  # persona id -> (x, y, cluster)
    clusters: list[dict]

    @classmethod
    def load(cls, persona_dir: str) -> PeopleMap | None:
        path = os.path.join(persona_dir or "", "map.json")
        try:
            if not persona_dir or not os.path.isfile(path) or os.path.getsize(path) > MAX_MAP_BYTES:
                return None
            with open(path, encoding="utf-8") as f:
                raw = json.load(f)
        except (OSError, ValueError) as e:
            log.warning("map.json unreadable: %s", type(e).__name__)
            return None
        if not isinstance(raw, dict):
            return None
        clusters = []
        for c in raw.get("clusters") or []:
            if not isinstance(c, dict) or not isinstance(c.get("id"), int):
                continue
            label = _label(c.get("label"))
            terms = [str(t)[:24] for t in (c.get("terms") or []) if isinstance(t, str)][:5]
            clusters.append({"id": c["id"], "label": label or {"ko": " · ".join(terms[:2]), "en": ""},
                             "terms": terms, "auto": bool(c.get("auto", True))})
        ids = {c["id"] for c in clusters}
        points = {}
        for p in raw.get("points") or []:
            try:
                pid, x, y, c = str(p["id"]), float(p["x"]), float(p["y"]), int(p.get("c", -1))
            except (KeyError, TypeError, ValueError):
                continue
            if math.isfinite(x) and math.isfinite(y) and re.match(r"^[a-z0-9-]{2,48}$", pid):
                points[pid] = (x, y, c if c in ids else -1)
        if not points:
            return None
        built = raw.get("built_at")
        return cls(built if isinstance(built, str) else None, points, clusters)

    def payload(self, registry) -> dict:
        """Points for the personas that are live now, scaled to [0, 1]; cluster centres
        from those points (a cluster with fewer than 3 live people gets no label)."""
        live = [(registry.get(pid), xyc) for pid, xyc in self.points.items()]
        live = [(p, xyc) for p, xyc in live if p is not None]
        if not live:
            return {"built_at": self.built_at, "points": [], "clusters": []}
        xs = [xyc[0] for _, xyc in live]
        ys = [xyc[1] for _, xyc in live]
        x0, y0 = min(xs), min(ys)
        span = max(max(xs) - x0, max(ys) - y0) or 1.0
        pts, members = [], {}
        for p, (x, y, c) in sorted(live, key=lambda t: t[0].id):
            nx, ny = (x - x0) / span, (y - y0) / span
            card = p.card()
            pts.append({
                "id": p.id, "x": round(nx, 4), "y": round(ny, 4), "c": c,
                "name": card["name"], "company": card["company"], "kind": card["kind"],
                "channel": card["channel"], "tagline": card["tagline"], "n_videos": card["n_videos"],
                "thumb_video_id": card["thumb_video_id"], "featured": card["featured"],
            })
            members.setdefault(c, []).append((nx, ny))
        clusters = []
        for c in self.clusters:
            m = members.get(c["id"], [])
            if len(m) < 3:
                continue
            clusters.append({**c, "n": len(m),
                             "x": round(sum(x for x, _ in m) / len(m), 4),
                             "y": round(sum(y for _, y in m) / len(m), 4)})
        return {"built_at": self.built_at, "points": pts, "clusters": clusters}
