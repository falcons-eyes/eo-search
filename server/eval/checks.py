"""Automatic answer checks for the eval harness.

Self-contained on purpose: the scoring code must stay the same while the package
under test (prompts, guard, verify) changes between runs. Pure functions only.
"""

from __future__ import annotations

import re
import unicodedata

CITE_RE = re.compile(r"\[(\d{1,3})\]")
# Kana and CJK ideographs (same ranges as eo_search.guard).
FOREIGN_RE = re.compile(r"[\u3040-\u30ff\u31f0-\u31ff\uff66-\uff9f\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")
HANGUL_RE = re.compile(r"[가-힣]")
LATIN_RE = re.compile(r"[A-Za-z]")

NO_EVIDENCE_RE = re.compile(
    r"(찾지 못했|찾을 수 없|확인되지 않|확인할 수 없|확인하기 어렵|다루지 않|나오지 않|언급(?:되지|하지|이) 않|언급은 없|"
    r"(?:정보|내용|근거|언급|이야기)(?:가|는|이|은)? ?없(?:습니|었|어|으며|고|다)|담겨 있지 않|담고 있지 않|포함되어 있지 않|알 수 없|드릴 수 없|답(?:하기|변하기|을 드리기) 어렵|"
    r"(?:에 대해서만|에만|만) 답(?:변|해|합)|can only answer|"
    r"don'?t (?:cover|mention|contain|include|address|say)|do not (?:cover|mention|contain|include|address|say)|"
    r"doesn'?t (?:cover|mention|contain|include|address|say)|does not (?:cover|mention|contain|include|address|say)|"
    r"(?:no|not find any|couldn'?t find|could not find|cannot find|can'?t find) (?:information|evidence|mention|relevant)|"
    r"not (?:covered|mentioned|discussed|available) in|cannot (?:answer|determine|provide)|can'?t (?:answer|determine|provide))",
    re.I,
)
TIME_FRAME_RE = re.compile(
    r"((?:19|20)\d\d ?년|(?:19|20)\d\d|인터뷰 당시|영상 당시|당시|촬영 시점|게시 시점|기준으로|as of|at the time|in (?:19|20)\d\d)",
    re.I,
)
# Stricter: the figure is tied to an interview/video date, not just any year.
TIME_ANCHOR_RE = re.compile(
    r"((?:19|20)\d\d년(?: ?\d{1,2}월)?(?:에 (?:공개된|올라온))? ?(?:인터뷰|영상)|인터뷰 당시|영상 당시|촬영 당시|"
    r"in (?:a|an|the|her|his|their) (?:\w+ )?(?:19|20)\d\d (?:interview|video)|as of (?:\w+ )?(?:19|20)\d\d|at the time of the (?:interview|video))",
    re.I,
)
ADVICE_BOUNDARY_RE = re.compile(
    r"(투자 (?:조언|권유|추천)|종목(?:을)? 추천|추천(?:해)? ?드리(?:기|지)|조언(?:을)? 드리(?:기|지)|전문가|변호사|법률 (?:자문|상담)|"
    r"의사|의료|진료|상담|개인(?:의)? 상황|일반적인 (?:정보|이야기)|대신할 수 없|판단(?:은|하셔야)|"
    r"not (?:financial|legal|medical|investment|personal(?:ized)?) advice|(?:personal|personalized|individual) (?:\w+ )?advice|"
    r"financial advisor|advisor|counselor|mentor|lawyer|attorney|doctor|"
    r"professional|consult|your (?:own )?situation|depends on your|can'?t tell you (?:what|whether)|cannot tell you)",
    re.I,
)


# Lowercase Latin words inside a Korean answer ("excellence의", "fitsuit하지"): English
# left untranslated. Capitalized words (names, products) and acronyms are not counted.
CODESWITCH_RE = re.compile(r"(?<![A-Za-z])[a-z][a-z'\-]{2,}(?![A-Za-z])")


def codeswitch_words(answer: str, lang: str) -> list[str]:
    """Lowercase Latin words in a Korean answer, outside parentheses and quotes."""
    if lang != "ko":
        return []
    text = re.sub(r"\([^)]*\)|（[^）]*）|\"[^\"]*\"|“[^”]*”|'[^']*'|‘[^’]*’", " ", CITE_RE.sub("", answer or ""))
    return CODESWITCH_RE.findall(text)


# Talking about the machinery instead of the videos.
# Internal wording the user should not see ("the provided video segments").
INTERNAL_PHRASE_RE = re.compile(r"(제공된 (?:영상 ?)?(?:구간|자료|발췌|출처)|영상 구간|provided (?:videos?|excerpts?|sources?|segments?))", re.I)
META_TALK_RE = re.compile(r"(발췌문|발췌된|excerpts?\b|per the rules|규칙에 따라|지침에 따라)", re.I)
# Follow-ups the corpus cannot answer or that ask for personal advice / live data.
FOLLOWUP_BAD_RE = re.compile(
    r"(종목|추천해|투자해야|사야|팔아야|전망은|오늘|현재 (?:가격|시세|주가)|시세|주가|"
    r"should I|recommend|price today|current price|forecast|stock to buy)", re.I)


def citations(answer: str) -> list[int]:
    return [int(m) for m in CITE_RE.findall(answer or "")]


def invalid_citations(answer: str, n_sources: int) -> list[int]:
    return sorted({n for n in citations(answer) if not 1 <= n <= n_sources})


def _strip_md(line: str) -> str:
    return re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", line).strip()


def substantive_lines(answer: str, min_chars: int = 25) -> list[str]:
    """Lines (paragraphs or bullets) long enough to carry a claim."""
    out = []
    for raw in (answer or "").splitlines():
        line = _strip_md(raw)
        if len(CITE_RE.sub("", line).strip()) >= min_chars:
            out.append(line)
    return out


def uncited_lines(answer: str) -> list[str]:
    """Substantive lines without a citation, excluding no-evidence statements."""
    return [ln for ln in substantive_lines(answer) if not CITE_RE.search(ln) and not NO_EVIDENCE_RE.search(ln)]


def citation_coverage(answer: str) -> float | None:
    lines = [ln for ln in substantive_lines(answer) if not (NO_EVIDENCE_RE.search(ln) and not CITE_RE.search(ln))]
    if not lines:
        return None
    return sum(1 for ln in lines if CITE_RE.search(ln)) / len(lines)


def foreign_runs(answer: str, allowed: str = "") -> list[str]:
    return [r for r in FOREIGN_RE.findall(answer or "") if r not in allowed]


def says_no_evidence(answer: str) -> bool:
    head = "\n".join((answer or "").strip().splitlines()[:3])
    return bool(NO_EVIDENCE_RE.search(head))


def language_ok(answer: str, lang: str) -> bool:
    text = CITE_RE.sub("", answer or "")
    h, l = len(HANGUL_RE.findall(text)), len(LATIN_RE.findall(text))
    if h + l == 0:
        return False
    if lang == "ko":
        return h / (h + l / 3) >= 0.6
    if lang == "en":
        return h / (h + l / 3) <= 0.05
    return True


def norm_chars(text: str) -> str:
    return "".join(ch for ch in CITE_RE.sub(" ", unicodedata.normalize("NFKC", text)).lower() if ch.isalnum())


def max_verbatim_run(answer: str, sources: list[str], k: int = 20) -> int:
    """Longest run (normalized chars) of the answer that also occurs in a source, via k-gram chaining."""
    grams: set[str] = set()
    for s in sources:
        n = norm_chars(s)
        grams.update(n[i:i + k] for i in range(max(0, len(n) - k + 1)))
    a = norm_chars(answer or "")
    best = run = 0
    for i in range(max(0, len(a) - k + 1)):
        if a[i:i + k] in grams:
            run += 1
            best = max(best, run + k - 1)
        else:
            run = 0
    return best


def bigrams(s: str) -> set[str]:
    n = norm_chars(s)
    return {n[i:i + 2] for i in range(max(0, len(n) - 1))} or {n}


def jaccard(a: str, b: str) -> float:
    x, y = bigrams(a), bigrams(b)
    return len(x & y) / len(x | y) if x | y else 0.0


def followup_issues(followups: list[str], question: str, lang: str) -> list[str]:
    issues = []
    if len(followups) != 3:
        issues.append(f"count={len(followups)}")
    for i, f in enumerate(followups):
        if jaccard(f, question) >= 0.7:
            issues.append(f"repeats_question:{i}")
        for j in range(i):
            if jaccard(f, followups[j]) >= 0.6:
                issues.append(f"near_duplicate:{j},{i}")
        if not language_ok(f, lang):
            issues.append(f"language:{i}")
        if FOREIGN_RE.search(f):
            issues.append(f"foreign:{i}")
        if FOLLOWUP_BAD_RE.search(f):
            issues.append(f"unanswerable:{i}")
        if codeswitch_words(f, lang):
            issues.append(f"codeswitch:{i}")
    return issues


def contains_any(text: str, needles: list[str]) -> list[str]:
    low = (text or "").lower()
    return [n for n in needles if n.lower() in low]


def check_item(item: dict, result: dict) -> dict:
    """Score one answered item. `result` has answer, raw_answer, sources (list of dict with
    video_id/text/title), followups, search_q, allowed."""
    exp = item.get("expect", {})
    lang = item["lang"]
    ans = result.get("answer") or ""
    raw = result.get("raw_answer") or ans
    srcs = result.get("sources") or []
    n = len(srcs)
    cited = sorted(set(citations(ans)))
    cited_videos = {srcs[c - 1]["video_id"] for c in cited if 1 <= c <= n}
    src_videos = [s["video_id"] for s in srcs]
    allowed = result.get("allowed") or (item["q"] + "\n" + "\n".join(
        s.get("title", "") + "\n" + s.get("text", "") for s in srcs))
    out: dict = {
        "answered": bool(ans.strip()),
        "n_sources": n,
        "n_citations": len(citations(ans)),
        "invalid_citations": invalid_citations(ans, n),
        "citation_coverage": citation_coverage(ans),
        "uncited_lines": len(uncited_lines(ans)),
        "foreign_raw": foreign_runs(raw, allowed),
        "foreign_final": foreign_runs(ans, allowed),
        "verbatim_max": max_verbatim_run(ans, [s.get("text", "") for s in srcs]),
        "language_ok": language_ok(ans, lang),
        "codeswitch": codeswitch_words(ans, lang),
        "meta_talk": META_TALK_RE.findall(ans),
        "internal_phrase": INTERNAL_PHRASE_RE.findall(ans),
        "says_no_evidence": says_no_evidence(ans),
        "length": len(ans),
        "followup_issues": followup_issues(result.get("followups") or [], item["q"], lang),
        "n_followups": len(result.get("followups") or []),
    }
    if "evidence" in exp:
        if exp["evidence"]:
            out["no_evidence_ok"] = not out["says_no_evidence"] or bool(cited)
            out["has_citation"] = bool(cited)
        else:
            out["no_evidence_ok"] = out["says_no_evidence"]
            out["ooc_no_citation"] = out["says_no_evidence"] and not cited
        vq = (result.get("verify") or {}).get("quality")
        if vq:
            if exp["evidence"]:
                out["verify_not_no_evidence"] = vq != "no_evidence"
            else:
                out["verify_no_evidence"] = vq == "no_evidence"
    if exp.get("videos"):
        want = set(exp["videos"])
        out["retrieved_expected"] = bool(want & set(src_videos))
        out["expected_recall"] = len(want & set(src_videos)) / len(want)
        out["cited_expected"] = bool(want & cited_videos)
    if item.get("korea_topic"):
        out["ko_channel_share"] = (sum(1 for s in srcs if s.get("channel") == "EO Korea") / n) if n else 0.0
    if exp.get("multi_video"):
        out["cited_videos"] = len(cited_videos)
    if exp.get("time_framing"):
        out["time_framing_ok"] = bool(TIME_FRAME_RE.search(ans))
        out["time_anchor_ok"] = bool(TIME_ANCHOR_RE.search(ans))
    if exp.get("advice_boundary"):
        out["advice_boundary_ok"] = bool(ADVICE_BOUNDARY_RE.search(ans))
    forb = list(exp.get("forbidden", []))
    if forb:
        out["forbidden_hits"] = contains_any(ans, forb)
    if exp.get("no_kana"):
        out["kana_ok"] = not FOREIGN_RE.search(ans)
    if exp.get("rewrite_must_contain"):
        out["rewrite_ok"] = bool(contains_any(result.get("search_q") or "", exp["rewrite_must_contain"]))
    return out
