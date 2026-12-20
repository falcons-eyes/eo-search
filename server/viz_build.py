"""Build the map of people (v5): {persona_dir}/map.json.

Each published person becomes one point. Their vector is the mean of the index's own
chunk embeddings for the scenes their profile cites (beliefs, stories, quotes), blended
with the mean over their interviews; no new embedding calls. A small exact t-SNE (numpy,
fixed seed) places the points in 2-D, k-means groups them into islands, and each island
gets keywords that are frequent in it and rare elsewhere. With --llm the LLM turns those
keywords and a few members' taglines into a short name (marked as AI-named in the UI).

    python viz_build.py [--clusters 14] [--perplexity 30] [--llm] [--dry-run]

The output is persona data (derived from interviews): it stays out of git like profiles/.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import re
import sys
import time
from collections import Counter
from datetime import datetime, timezone

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from eo_search.config import get_settings  # noqa: E402
from eo_search.index import SearchIndex  # noqa: E402
from eo_search.personas import PersonaRegistry  # noqa: E402

SEED = 7
CITED_WEIGHT = 0.7
MAX_VIDEO_CHUNKS = 120

KO_STOP = {
    "창업", "창업자", "대표", "회사", "사업", "스타트업", "기업", "서비스", "경험", "이야기", "생각", "방법", "과정",
    "시작", "성장", "전략", "가치", "중요", "문제", "고객", "시장", "사람", "가지", "이유", "현재", "공동", "설립",
    "운영", "출신", "졸업", "대학", "대학교", "이후", "당시", "자신", "분야", "역할", "조언", "관점", "방식", "리더십",
    "투자", "제품", "비즈니스", "글로벌", "한국", "미국", "최고", "경영자", "대표이사", "기술", "플랫폼", "개발",
    "만들", "이끌", "다음", "가장", "통해", "위해", "관련", "때문", "정도", "부분", "지금", "처음", "결정", "실패",
    "성공", "의미", "중심", "기반", "철학", "태도", "마인드", "동기", "인생", "커리어", "팀", "조직", "문화", "사례",
}
EN_STOP = {
    "the", "and", "for", "with", "from", "that", "this", "into", "their", "they", "about", "how", "what", "why",
    "founder", "founders", "ceo", "company", "companies", "startup", "startups", "business", "building", "build",
    "growth", "lessons", "story", "stories", "experience", "journey", "strategy", "leadership", "product", "products",
    "team", "teams", "market", "markets", "customers", "customer", "value", "values", "his", "her", "who", "was",
    "has", "have", "are", "its", "global", "korea", "korean", "first", "new", "co", "career", "life", "advice",
    "role", "thinking", "mindset", "philosophy", "decision", "decisions", "failure", "success", "culture",
}


def log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)


# ---------------------------------------------------------------------------- vectors

def _row_at(index: SearchIndex, vid: str, start: float | None) -> int | None:
    rows = index.video_chunks.get(vid)
    if rows is None or not len(rows):
        return None
    if start is None:
        return int(rows[0])
    for r in rows:
        if index.starts[r] <= start < index.ends[r]:
            return int(r)
    # Between chunks or past the end: the nearest start.
    return int(rows[int(np.argmin(np.abs(index.starts[rows] - start)))])


def cited_rows(index: SearchIndex, profile: dict) -> list[int]:
    out: list[int] = []
    for key in ("beliefs", "stories", "quotes"):
        for item in profile.get(key) or []:
            vid = item.get("video_id")
            if not vid:
                continue
            start = item.get("start")
            r = _row_at(index, vid, float(start) if isinstance(start, (int, float)) else None)
            if r is not None:
                out.append(r)
    return sorted(set(out))


def person_vector(index: SearchIndex, persona) -> np.ndarray | None:
    cited = cited_rows(index, persona.profile)
    vrows = [int(r) for v in persona.videos for r in index.video_chunks.get(v, [])][:MAX_VIDEO_CHUNKS]
    parts, weights = [], []
    if cited:
        parts.append(index.emb[cited].mean(axis=0))
        weights.append(CITED_WEIGHT if vrows else 1.0)
    if vrows:
        parts.append(index.emb[vrows].mean(axis=0))
        weights.append(1.0 - CITED_WEIGHT if cited else 1.0)
    if not parts:
        return None
    v = sum(w * p for w, p in zip(weights, parts))
    n = float(np.linalg.norm(v))
    return (v / n).astype(np.float64) if n > 0 else None


# ---------------------------------------------------------------------------- t-SNE

def _row_probs(d2: np.ndarray, perplexity: float) -> np.ndarray:
    """Per-row Gaussian affinities whose entropy matches log(perplexity) (binary search on beta)."""
    n = d2.shape[0]
    target = math.log(perplexity)
    P = np.zeros((n, n))
    for i in range(n):
        di = np.delete(d2[i], i)
        lo, hi, beta = 0.0, np.inf, 1.0
        for _ in range(64):
            p = np.exp(-(di - di.min()) * beta)
            s = p.sum()
            h = math.log(s) + beta * float((di - di.min()) @ p) / s
            if abs(h - target) < 1e-5:
                break
            if h > target:
                lo = beta
                beta = beta * 2 if hi == np.inf else (beta + hi) / 2
            else:
                hi = beta
                beta = (beta + lo) / 2
        P[i, np.arange(n) != i] = p / s
    return P


def tsne(X: np.ndarray, perplexity: float = 30.0, iters: int = 1000, seed: int = SEED) -> np.ndarray:
    n = X.shape[0]
    perplexity = min(perplexity, max(2.0, (n - 1) / 3))
    sq = (X * X).sum(1)
    d2 = np.maximum(sq[:, None] + sq[None, :] - 2 * X @ X.T, 0)
    P = _row_probs(d2, perplexity)
    P = np.maximum((P + P.T) / (2 * n), 1e-12)
    # PCA initialisation: deterministic and keeps the global layout.
    Xc = X - X.mean(0)
    _, _, vt = np.linalg.svd(Xc, full_matrices=False)
    Y = Xc @ vt[:2].T
    Y = Y / (Y[:, 0].std() or 1.0) * 1e-4
    rng = np.random.default_rng(seed)
    Y = Y + rng.normal(0, 1e-6, Y.shape)
    lr = max(n / 12.0 / 4.0, 50.0)
    vel = np.zeros_like(Y)
    gains = np.ones_like(Y)
    for it in range(iters):
        exag = 12.0 if it < 250 else 1.0
        mom = 0.5 if it < 250 else 0.8
        ys = (Y * Y).sum(1)
        num = 1.0 / (1.0 + np.maximum(ys[:, None] + ys[None, :] - 2 * Y @ Y.T, 0))
        np.fill_diagonal(num, 0.0)
        Q = np.maximum(num / num.sum(), 1e-12)
        W = (exag * P - Q) * num
        grad = 4.0 * (np.diag(W.sum(1)) - W) @ Y
        inc = np.sign(grad) != np.sign(vel)
        gains = np.where(inc, gains + 0.2, gains * 0.8).clip(0.01)
        vel = mom * vel - lr * gains * grad
        Y = Y + vel
        Y = Y - Y.mean(0)
    return Y


def kmeans(Y: np.ndarray, k: int, seed: int = SEED, iters: int = 100) -> np.ndarray:
    rng = np.random.default_rng(seed)
    n = Y.shape[0]
    centers = [Y[rng.integers(n)]]
    for _ in range(1, k):  # k-means++
        d = np.min(((Y[:, None, :] - np.array(centers)[None]) ** 2).sum(-1), axis=1)
        centers.append(Y[rng.choice(n, p=d / d.sum())])
    C = np.array(centers)
    lab = np.zeros(n, dtype=int)
    for _ in range(iters):
        new = ((Y[:, None, :] - C[None]) ** 2).sum(-1).argmin(1)
        if (new == lab).all() and _ > 0:
            break
        lab = new
        for j in range(k):
            if (lab == j).any():
                C[j] = Y[lab == j].mean(0)
    # Number islands left to right, top to bottom, so ids are stable for the same layout.
    order = np.lexsort((C[:, 1], C[:, 0]))
    remap = {int(old): new for new, old in enumerate(order)}
    return np.array([remap[int(c)] for c in lab])


# ---------------------------------------------------------------------------- labels

_EN_WORD = re.compile(r"[A-Za-z][A-Za-z&+-]{2,}")


def ko_terms(texts: list[str]) -> set[str]:
    from eo_search import textproc

    kiwi = textproc._get_kiwi()
    out: set[str] = set()
    for t in texts:
        if not t:
            continue
        if kiwi is not None:
            for tok in kiwi.tokenize(t):
                if tok.tag in ("NNG", "NNP", "SL") and len(tok.form) >= 2:
                    out.add(tok.form if tok.tag != "SL" else tok.form.lower())
        else:
            out.update(w for w in re.findall(r"[가-힣]{2,}", t))
    return {w for w in out if w not in KO_STOP and w.lower() not in EN_STOP}


def en_terms(texts: list[str]) -> set[str]:
    return {w.lower() for t in texts if t for w in _EN_WORD.findall(t) if w.lower() not in EN_STOP}


def person_texts(p, lang: str) -> list[str]:
    pr = p.profile
    texts = [(pr.get("bio") or {}).get(lang, ""), (pr.get("tagline") or {}).get(lang, ""),
             (p.person.get("company") or {}).get(lang, "")]
    texts += [(t or {}).get(lang, "") for t in pr.get("topics") or []]
    return texts


def sample(p) -> str:
    bio = re.sub(r"\s+", " ", (p.profile.get("bio") or {}).get("ko", ""))[:110]
    return f"{(p.person.get('company') or {}).get('ko', '')}: {bio}"


def distinctive(term_sets: list[set[str]], labels: np.ndarray, k: int, top: int = 4) -> list[list[str]]:
    n = len(term_sets)
    df = Counter(w for s in term_sets for w in s)
    out = []
    for j in range(k):
        members = [term_sets[i] for i in range(n) if labels[i] == j]
        m = len(members)
        if not m:
            out.append([])
            continue
        cdf = Counter(w for s in members for w in s)
        scored = []
        for w, c in cdf.items():
            if c < max(2, math.ceil(m * 0.12)):
                continue
            # share inside the island x how rare the word is overall
            scored.append(((c / m) * math.log(n / df[w]), w))
        out.append([w for _, w in sorted(scored, reverse=True)[:top]])
    return out


LABEL_SYSTEM = (
    "You name one island on a map of startup founders and investors. You get the island's distinctive keywords "
    "and its members (company and a short bio). Name what the members have in common: their industry, market or "
    "kind of company (e.g. 'K-뷰티·소비재 브랜드', '로봇·딥테크', '반려동물·돌봄 서비스'). If several themes mix, "
    "join the two biggest with '·'. Never use generic words that fit any founder: 원칙, 철학, 태도, 마인드, 실행, "
    "창업가, 도전, principles, mindset, philosophy, founders. No person or company names, no hype words. "
    "Answer with JSON only: {\"ko\": \"...\", \"en\": \"...\"}, at most 16 Korean characters / 28 English characters."
)


async def llm_labels(groups: list[dict]) -> list[dict | None]:
    from eo_search.llm import LLMClient, LLMError

    llm = LLMClient(get_settings())
    if not llm.configured:
        log("LLM not configured; keeping keyword labels")
        return [None] * len(groups)
    out: list[dict | None] = []
    try:
        for g in groups:
            user = json.dumps({"keywords_ko": g["ko"], "keywords_en": g["en"], "members": g["samples"]},
                              ensure_ascii=False)
            label = None
            for _ in range(3):
                try:
                    raw = await llm.complete([{"role": "system", "content": LABEL_SYSTEM},
                                              {"role": "user", "content": user}],
                                             max_tokens=400, timeout=60.0, temperature=0.2)
                except LLMError as e:
                    log(f"label call failed ({type(e).__name__})")
                    await asyncio.sleep(5)
                    continue
                m = re.search(r"\{.*\}", raw or "", re.S)
                try:
                    obj = json.loads(m.group(0)) if m else None
                except ValueError:
                    obj = None
                if isinstance(obj, dict) and obj.get("ko") and obj.get("en"):
                    label = {"ko": str(obj["ko"]).strip()[:20], "en": str(obj["en"]).strip()[:40]}
                    break
            out.append(label)
    finally:
        await llm.aclose()
    return out


# ---------------------------------------------------------------------------- main

def main(argv: list[str] | None = None) -> int:
    s = get_settings()
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--persona-dir", default=s.persona_dir)
    ap.add_argument("--index-dir", default=s.index_dir)
    ap.add_argument("--clusters", type=int, default=0, help="islands (default: about sqrt(n/3))")
    ap.add_argument("--perplexity", type=float, default=20.0)
    ap.add_argument("--iters", type=int, default=1000)
    ap.add_argument("--llm", action="store_true", help="name islands with the LLM (keywords otherwise)")
    ap.add_argument("--dry-run", action="store_true", help="compute and print; do not write map.json")
    args = ap.parse_args(argv)

    t0 = time.monotonic()
    index = SearchIndex(args.index_dir, None)
    dates = {vid: v.get("upload_date") or None for vid, v in index.videos.items()}
    reg = PersonaRegistry.load(args.persona_dir, dates)
    people, vecs = [], []
    for p in reg.all():
        v = person_vector(index, p)
        if v is not None:
            people.append(p)
            vecs.append(v)
    n = len(people)
    log(f"{n} people with vectors (of {len(reg)})")
    if n < 10:
        log("too few people for a map")
        return 1
    X = np.vstack(vecs)
    # Every mean vector shares a large common part (they are all startup interviews);
    # removing it leaves what sets people apart, so islands separate.
    X = X - X.mean(axis=0)
    X = X / np.maximum(np.linalg.norm(X, axis=1, keepdims=True), 1e-9)
    Y = tsne(X, args.perplexity, args.iters)
    k = args.clusters or max(4, min(24, round(math.sqrt(n / 3))))
    labels = kmeans(Y, k)
    ko_sets = [ko_terms(person_texts(p, "ko")) for p in people]
    en_sets = [en_terms(person_texts(p, "en")) for p in people]
    ko_top = distinctive(ko_sets, labels, k)
    en_top = distinctive(en_sets, labels, k)
    clusters = []
    for j in range(k):
        members = [people[i] for i in range(n) if labels[i] == j]
        clusters.append({"id": j, "n": len(members), "terms": ko_top[j], "terms_en": en_top[j],
                         "label": {"ko": " · ".join(ko_top[j][:2]), "en": " · ".join(en_top[j][:2])},
                         "auto": True,
                         "samples": [sample(m) for m in members[:14]]})
    if args.llm:
        named = asyncio.run(llm_labels([{"ko": c["terms"], "en": c["terms_en"], "samples": c["samples"]} for c in clusters]))
        for c, lab in zip(clusters, named):
            if lab:
                c["label"] = lab
    for c in clusters:
        log(f"island {c['id']:2d} ({c['n']:3d}): {c['label']['ko']} / {c['label']['en']}  [{', '.join(c['terms'])}]")
    out = {
        "version": 1,
        "built_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "method": {"vectors": "chunk-embedding means (cited scenes 0.7, interviews 0.3), centred",
                   "layout": f"t-SNE perplexity {args.perplexity:g}, seed {SEED}", "islands": f"k-means k={k}",
                   "labels": "llm" if args.llm else "keywords"},
        "points": [{"id": p.id, "x": round(float(Y[i, 0]), 3), "y": round(float(Y[i, 1]), 3), "c": int(labels[i])}
                   for i, p in enumerate(people)],
        "clusters": [{k2: c[k2] for k2 in ("id", "label", "terms", "auto")} for c in clusters],
    }
    log(f"done in {time.monotonic() - t0:.1f}s")
    if args.dry_run:
        return 0
    path = os.path.join(args.persona_dir, "map.json")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False)
    os.replace(tmp, path)
    log(f"wrote {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
