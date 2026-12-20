"""Visual views over the archive (v5): keyword trends and the map of people.

Trends: for each curated keyword, how many videos published in each half-year mention it,
counted straight from the transcripts (no LLM). A visitor can open the moments behind
any point; each is a ~300-char snippet, like search results.

Heat: for a query and a few videos, how close every part of each video is to the query
(dense similarity on an absolute, corpus-wide scale, plus full-text hits), so a result
can show where in a long interview to look.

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
from collections import Counter
from dataclasses import dataclass, field

import numpy as np

from .index import CHANNEL_CODES, Filters, make_snippet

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


# ---------------------------------------------------------------------------- heat

MAX_HEAT_VIDEOS = 12
LEX_BONUS = 0.15   # a full-text hit nudges a chunk up; it does not flatten the scale
LEX_ONLY = 0.5     # without the dense model a hit is all there is


def heat(index, q: str, video_ids: list[str]) -> dict:
    """{"dense": bool, "videos": {id: {"duration", "segs": [[start, end, score, chunk_id], ...]}}}.

    score is 0..1 on one scale for every video: the query's similarity to a chunk relative to
    its similarity to the whole archive (median -> 0, top 0.5% -> 1), so a pale video really
    is far from the question. A full-text hit adds LEX_BONUS. Without the dense model the
    score is LEX_ONLY for a full-text hit and 0 otherwise."""
    sims, lo, hi = None, 0.0, 1.0
    if index.embedder is not None:
        def dense() -> list[int]:
            nonlocal sims
            qv = index.query_vector(q)
            sims = index.emb @ qv
            return []
        _, ok = index._dense_safe(dense)
        if ok and sims is not None and len(sims):
            lo, hi = float(np.percentile(sims, 50)), float(np.percentile(sims, 99.5))
            if hi - lo < 1e-6:
                sims = None
        else:
            sims = None
    out: dict[str, dict] = {}
    for vid in video_ids:
        ids = index.video_chunks.get(vid)
        if ids is None or not len(ids):
            continue
        a, b = int(ids.min()), int(ids.max())
        idset = {int(i) for i in ids}
        lex = {i for i in index.lexical(q, Filters(), 200, rowid_range=(a, b)) if i in idset}
        segs = []
        for i in ids:
            i = int(i)
            d = 0.0 if sims is None else min(1.0, max(0.0, (float(sims[i]) - lo) / (hi - lo)))
            if sims is None:
                sc = LEX_ONLY if i in lex else 0.0
            else:
                sc = min(1.0, d + (LEX_BONUS if i in lex else 0.0))
            segs.append([round(float(index.starts[i]), 1), round(float(index.ends[i]), 1), round(sc, 2),
                         index.chunk_ids[i]])
        v = index.videos.get(vid) or {}
        dur = float(v.get("duration") or 0) or (segs[-1][1] if segs else 0.0)
        out[vid] = {"duration": round(dur, 1), "segs": segs}
    return {"dense": sims is not None, "videos": out}


# ---------------------------------------------------------------------------- insights
# Debates, journeys and the company network, read from {persona_dir}/insights.json. That
# file is written offline by insights_build.py (one LLM pass per person over the profile
# the "CEO와 대화" pages already show). Every stance and dated story points at a profile
# item that has a playable scene; every company was named in the person's own bio or
# stories. This module only validates the file and joins it with live personas.

@dataclass(frozen=True)
class Axis:
    id: str
    left: tuple[str, str]   # (ko, en)
    right: tuple[str, str]
    hint: str               # what counts, for the extractor (English)


AXES: tuple[Axis, ...] = (
    Axis("funding", ("투자를 받아 키운다", "Raise and scale"), ("투자 없이 버틴다", "Bootstrap"),
         "raising outside money to grow fast vs growing on revenue / staying lean without investors. "
         "NOT: policy or government funds for an industry, how investors pick startups, one fundraising anecdote"),
    Axis("speed", ("빨리 내고 고친다", "Ship fast"), ("제대로 만들고 낸다", "Get it right first"),
         "launching quickly and iterating vs polishing / perfecting before launch. "
         "NOT: working hard or fast in general, growth speed, failure as a life lesson without a product launch"),
    Axis("market", ("국내에서 먼저 이긴다", "Win at home first"), ("처음부터 해외로", "Global from day one"),
         "proving the home (Korean) market first vs targeting global / US from the start. "
         "NOT: Korea or an industry can lead the world, being an immigrant, overseas work experience"),
    Axis("focus", ("한 가지에 집중", "One thing only"), ("여러 갈래로 넓힌다", "Expand and diversify"),
         "doing one product/market deeply vs expanding into many lines / pivots as options. "
         "NOT: being a serial entrepreneur, time management, personal priorities"),
    Axis("decide", ("데이터와 숫자로", "Data first"), ("직관과 확신으로", "Gut and conviction"),
         "deciding by metrics/experiments vs by intuition, vision, conviction. "
         "NOT: grit, perseverance, dream size or belief in the mission, risk appetite, data as a product or market"),
    Axis("profit", ("성장이 먼저", "Growth first"), ("수익이 먼저", "Profit first"),
         "growing users/revenue fast even while losing money vs being profitable / cash-flow positive early. "
         "NOT: mission over money as a motive, personal wealth, pricing tactics alone"),
    Axis("work", ("몰입해서 갈아 넣는다", "All-in intensity"), ("지속 가능하게 오래", "Sustainable pace"),
         "extreme hours/total commitment vs rest, balance, mental health, long-term pace. "
         "NOT: courage, perseverance, loving your work, going full-time instead of a side project"),
    Axis("solo", ("혼자서라도 시작", "Start alone if needed"), ("공동창업이 기본", "Co-founders are a must"),
         "solo founding is fine vs strong belief in co-founders / founding teams. "
         "NOT: the team matters, hiring, culture, conflicts with a co-founder, working with others in general"),
)
AXES_BY_ID = {a.id: a for a in AXES}

STAGES: tuple[tuple[str, str, str], ...] = (
    ("before", "창업 전", "Before founding"),
    ("founding", "창업", "Founding"),
    ("pivot", "피벗", "Pivot"),
    ("crisis", "위기", "Crisis"),
    ("funding", "투자 유치", "Funding"),
    ("growth", "성장", "Growth"),
    ("exit", "엑시트·상장", "Exit / IPO"),
    ("after", "그 다음", "What came next"),
)
STAGE_IDS = tuple(s[0] for s in STAGES)
ORG_RELS = ("founded", "worked", "invested", "studied", "acquired", "backed")
MAX_INSIGHTS_BYTES = 8 * 1024 * 1024
YEAR_MIN, YEAR_MAX = 1970, 2030


def org_key(name: str) -> str:
    """Fold an organization name for joining: case, spaces, legal suffixes."""
    s = name.casefold()
    s = re.sub(r"\(주\)|주식회사|㈜|\b(inc|corp|co|ltd|llc|corporation|company)\b\.?", " ", s)
    s = re.sub(r"[\s\-_.,·'’\"()]+", "", s)
    return s


class Insights:
    """Validated insights.json joined with the persona registry at request time."""

    def __init__(self, people: dict[str, dict], built_at: str):
        self.people = people
        self.built_at = built_at

    @classmethod
    def load(cls, persona_dir: str | None) -> "Insights | None":
        if not persona_dir:
            return None
        path = os.path.join(persona_dir, "insights.json")
        try:
            if os.path.getsize(path) > MAX_INSIGHTS_BYTES:
                log.warning("insights.json too large; ignored")
                return None
            with open(path, encoding="utf-8") as f:
                raw = json.load(f)
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as e:
            log.warning("insights.json unreadable (%s); ignored", type(e).__name__)
            return None
        if not isinstance(raw, dict) or not isinstance(raw.get("people"), dict):
            log.warning("insights.json malformed; ignored")
            return None
        people: dict[str, dict] = {}
        for pid, rec in raw["people"].items():
            if not isinstance(pid, str) or not _ID_RE.match(pid) or not isinstance(rec, dict):
                continue
            people[pid] = _clean_person(rec)
        return cls(people, str(raw.get("built_at") or "")[:40])

    # Each payload carries only what its view needs; text comes from the live profile.
    def _item(self, p, ref: str) -> dict | None:
        kind, _, n = ref.partition(":")
        key = {"b": "beliefs", "s": "stories", "q": "quotes"}.get(kind)
        if key is None or not n.isdigit():
            return None
        items = p.profile.get(key) or []
        i = int(n)
        if not (0 <= i < len(items)):
            return None
        it = items[i]
        vid = it.get("video_id")
        if vid not in p.video_set:
            return None
        if key == "quotes":
            text = {"ko": it.get("text") or "", "en": it.get("text") or ""}
        elif key == "stories":
            text = dict(it.get("title") or {})
        else:
            text = dict(it.get("text") or {})
        kind = {"beliefs": "belief", "stories": "story", "quotes": "quote"}[key]
        return {"ref": ref, "kind": kind, "text": text, "video_id": vid, "start": float(it.get("start") or 0)}

    @staticmethod
    def _who(p) -> dict:
        return {"id": p.id, "name": dict(p.person["name"]), "company": dict(p.person["company"]),
                "kind": p.person["kind"], "thumb": p.thumb_video_id}

    def debates(self, registry, video_obj) -> dict:
        axes = []
        for a in AXES:
            pts = []
            for pid, rec in self.people.items():
                st = rec["stances"].get(a.id)
                p = registry.get(pid)
                if st is None or p is None:
                    continue
                it = self._item(p, st["ref"])
                if it is None:
                    continue
                v = video_obj(it["video_id"])
                pts.append({**self._who(p), "pos": st["pos"], "evidence": {**it, "title": v["title"] if v else "",
                                                                              "channel": v["channel"] if v else ""}})
            pts.sort(key=lambda x: (x["pos"], x["id"]))
            axes.append({"id": a.id, "left": {"ko": a.left[0], "en": a.left[1]},
                         "right": {"ko": a.right[0], "en": a.right[1]}, "people": pts})
        return {"built_at": self.built_at, "axes": axes}

    def journeys(self, registry, video_obj) -> dict:
        people = []
        for pid, rec in self.people.items():
            p = registry.get(pid)
            if p is None:
                continue
            events = []
            for ev in rec["stories"]:
                it = self._item(p, ev["ref"])
                if it is None:
                    continue
                v = video_obj(it["video_id"])
                events.append({**it, "stage": ev["stage"], "year": ev["year"],
                               "title": v["title"] if v else "", "channel": v["channel"] if v else ""})
            if events:
                people.append({**self._who(p), "events": events})
        return {"built_at": self.built_at, "stages": [{"id": s[0], "label": {"ko": s[1], "en": s[2]}} for s in STAGES],
                "people": people}

    def network(self, registry, min_people: int = 2) -> dict:
        # One organization = every spelling joined by any mention (ko 토스 + en Toss, en Toss + ko 토스).
        parent: dict[str, str] = {}

        def find(x: str) -> str:
            while parent.setdefault(x, x) != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        mentions = []
        for pid, rec in self.people.items():
            if registry.get(pid) is None:
                continue
            for o in rec["orgs"]:
                keys = [k for k in (org_key(o["en"]), org_key(o["ko"])) if k]
                if not keys:
                    continue
                for k in keys[1:]:
                    ra, rb = find(keys[0]), find(k)
                    if ra != rb:
                        parent[max(ra, rb)] = min(ra, rb)
                mentions.append((pid, o, keys[0]))
        groups: dict[str, dict] = {}
        for pid, o, k in mentions:
            g = groups.setdefault(find(k), {"keys": Counter(), "ko": Counter(), "en": Counter(), "links": {}})
            g["keys"][k] += 1
            for lang in ("ko", "en"):
                if o[lang]:
                    g[lang][o[lang]] += 1
            g["links"].setdefault(pid, set()).add(o["rel"])

        def top(c: Counter) -> str:
            return min(c.items(), key=lambda kv: (-kv[1], kv[0]))[0] if c else ""

        orgs = [{"id": f"o-{top(g['keys'])[:40]}", "name": {"ko": top(g["ko"]), "en": top(g["en"])},
                 "links": g["links"]} for g in groups.values()]
        hubs = [o for o in orgs if len(o["links"]) >= min_people]
        hubs.sort(key=lambda o: (-len(o["links"]), o["id"]))
        people_ids = sorted({pid for o in hubs for pid in o["links"]})
        return {
            "built_at": self.built_at,
            "orgs": [{"id": o["id"], "name": o["name"], "n": len(o["links"])} for o in hubs],
            "people": [self._who(registry.get(pid)) for pid in people_ids],
            "links": [{"org": o["id"], "person": pid, "rel": sorted(rels)}
                      for o in hubs for pid, rels in sorted(o["links"].items())],
        }


_ID_RE = re.compile(r"^[a-z0-9-]{2,48}$")
_REF_RE = re.compile(r"^[bsq]:\d{1,2}$")


def _clean_person(rec: dict) -> dict:
    stances = {}
    for aid, st in (rec.get("stances") or {}).items() if isinstance(rec.get("stances"), dict) else []:
        if aid in AXES_BY_ID and isinstance(st, dict) and isinstance(st.get("pos"), int) and -2 <= st["pos"] <= 2 \
                and isinstance(st.get("ref"), str) and _REF_RE.match(st["ref"]):
            stances[aid] = {"pos": st["pos"], "ref": st["ref"]}
    stories = []
    for ev in rec.get("stories") or []:
        if not isinstance(ev, dict) or not isinstance(ev.get("ref"), str) or not _REF_RE.match(ev["ref"]) \
                or not ev["ref"].startswith("s:") or ev.get("stage") not in STAGE_IDS:
            continue
        y = ev.get("year")
        y = y if isinstance(y, int) and YEAR_MIN <= y <= YEAR_MAX else None
        stories.append({"ref": ev["ref"], "stage": ev["stage"], "year": y})
    orgs = []
    for o in rec.get("orgs") or []:
        if not isinstance(o, dict) or o.get("rel") not in ORG_RELS:
            continue
        ko, en = str(o.get("ko") or "")[:40].strip(), str(o.get("en") or "")[:60].strip()
        if ko or en:
            orgs.append({"ko": ko, "en": en, "rel": o["rel"]})
    return {"stances": stances, "stories": stories[:12], "orgs": orgs[:16]}
