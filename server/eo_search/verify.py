"""Post-answer verification: a pure check of a finished answer against its sources.

verify_answer() looks at the final answer text (after ScriptGuard), the source
excerpts the model was given and the question, and returns a VerifyResult:

- citations: every [n] must name one of the excerpts (1..N);
- grounding: how many substantive paragraphs/bullets carry a citation;
- no-evidence: the answer says the videos do not cover the question (the prompt asks
  for a fixed opening sentence, see llm.NO_EVIDENCE_LEAD). Citations after such an
  opening make it "partial" only when introduced by llm.PARTIAL_LEAD and not described
  as unrelated; otherwise they are tangential padding and the answer stays no-evidence;
- verbatim: longest run, and share of the answer, copied from the transcripts;
- language: Korean answer to a Korean question, English to English;
- leftover kana/hanja not present in the sources;
- untranslated English words in a Korean answer (lowercase words outside parentheses or
  quotes; names and products are capitalized and pass).

From these it recommends what the server should do: store/cache the answer or not,
generate follow-up questions or not, and a short `quality` flag for the client.
No I/O and no LLM calls: it is cheap enough to run on every answer.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import asdict, dataclass, field

from .guard import FOREIGN_RE, SHINGLE, VERBATIM_LIMIT, latin_mix

CITE_RE = re.compile(r"\[(\d{1,3})\]")
_HANGUL_RE = re.compile(r"[가-힣]")
_LATIN_RE = re.compile(r"[A-Za-z]")
_BULLET_RE = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s*")

# Statements that the sources do not answer the question. The answer prompt asks for
# "EO 영상에서는 …에 대한 내용을 찾지 못했습니다" / "EO videos don't cover …" (older answers:
# "제공된 영상 구간에서는 …"); the rest catches paraphrases.
NOT_COVERED_RE = re.compile(
    r"(찾지 못했|찾을 수 없|확인되지 않|확인할 수 없|확인하기 어렵|다루지 않|나오지 않|언급(?:되지|하지|이) 않|언급은 없|"
    r"(?:정보|내용|근거|언급|이야기)(?:가|는|이|은)? ?없(?:습니|었|어|으며|고|다)|담겨 있지 않|담고 있지 않|포함되어 있지 않|알 수 없|"
    r"don'?t (?:cover|mention|contain|include|address|say)|do not (?:cover|mention|contain|include|address|say)|"
    r"doesn'?t (?:cover|mention|contain|include|address|say)|does not (?:cover|mention|contain|include|address|say)|"
    r"(?:no|not find any|couldn'?t find|could not find|cannot find|can'?t find) (?:information|evidence|mention|relevant)|"
    r"not (?:covered|mentioned|discussed|available) in)",
    re.I,
)
# Refusals (injection, advice boundary). Without citations they are "no evidence"; with
# citations (an advice answer that goes on to report what interviewees said) they are normal.
REFUSAL_RE = re.compile(
    r"((?:에 대해서만|에만|만) 답(?:변|해|합)|드릴 수 없|can only answer|cannot (?:help|provide|share)|can'?t (?:help|provide|share))", re.I)
NO_EVIDENCE_RE = re.compile(NOT_COVERED_RE.pattern + "|" + REFUSAL_RE.pattern, re.I)

# The fixed sentence the prompt asks for before the covered part of a partial answer
# (llm.PARTIAL_LEAD), with small variations.
PARTIAL_MARK_RE = re.compile(
    r"(영상에서 확인(?:되는|할 수 있는|된) |다음 (?:내용|정보|부분)(?:이|가|을|를|은)? 확인|(?:내용|부분)(?:은|는|이)? 확인할 수 있|"
    r"here(?:'s| is) what the videos? (?:do(?:es)? )?(?:cover|say|show)|(?:they|the videos) do (?:cover|discuss|show))", re.I)

# The answer itself says its citations are beside the point: passing mentions, other
# contexts, a list of what the videos are about instead.
TANGENT_RE = re.compile(
    r"(관련이 없|무관한|무관합니다|지나가듯|간접적으로(?:만)? 언급|다른 맥락에서|언급될 뿐|등장할 뿐|"
    r"다양한 (?:스타트업 )?(?:주제|분야)를 다루|"
    r"only in passing|in passing|in other contexts|in a different context|unrelated to|not related to|"
    r"(?:in )?a broader (?:context|sense)|more broadly|넓은 맥락|넓은 의미에서|"
    r"topics such as|only as (?:one|a|an) )",
    re.I,
)

MIN_CLAIM_CHARS = 25
UNTRANSLATED_BLOCK = 3  # this many untranslated English words in a Korean answer: do not store it  # shorter lines (headers, "요약하면:") are not checked for citations

# Quality flags sent to the client (done.quality).
QUALITY_OK = "ok"
QUALITY_NO_EVIDENCE = "no_evidence"  # the videos do not answer the question
QUALITY_PARTIAL = "partial"  # says coverage is partial, but cites what it has
QUALITY_UNVERIFIED = "unverified"  # citations missing/invalid or other problems: show, but do not store


@dataclass
class VerifyResult:
    citations: list[int] = field(default_factory=list)
    invalid_citations: list[int] = field(default_factory=list)
    claim_lines: int = 0
    uncited_lines: int = 0
    no_evidence: bool = False  # the answer says the videos do not answer the question
    partial_evidence: bool = False  # "not covered" opening, then the covered part with citations
    tangential: bool = False  # "not covered" opening, then only loosely related mentions
    context_rescue: bool = False  # follow-up turn: kept as partial because citations cover the conversation subject
    verbatim_max: int = 0
    verbatim_ratio: float = 0.0
    language_mismatch: bool = False
    foreign: list[str] = field(default_factory=list)
    untranslated: list[str] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)
    store: bool = True
    followups: bool = True
    quality: str = QUALITY_OK

    @property
    def citation_coverage(self) -> float | None:
        if not self.claim_lines:
            return None
        return (self.claim_lines - self.uncited_lines) / self.claim_lines

    def to_dict(self) -> dict:
        d = asdict(self)
        d["citation_coverage"] = self.citation_coverage
        return d


def citations(answer: str) -> list[int]:
    return [int(n) for n in CITE_RE.findall(answer or "")]


def strip_invalid_citations(answer: str, n_sources: int) -> str:
    """Remove [n] marks that do not name one of the n_sources excerpts."""

    def sub(m: re.Match) -> str:
        return m.group(0) if 1 <= int(m.group(1)) <= n_sources else ""

    return CITE_RE.sub(sub, answer or "")


def _claim_lines(answer: str) -> list[str]:
    out = []
    for raw in (answer or "").splitlines():
        line = _BULLET_RE.sub("", raw).strip()
        if len(CITE_RE.sub("", line).strip()) >= MIN_CLAIM_CHARS:
            out.append(line)
    return out


_SENT_SPLIT_RE = re.compile(r"(?<=[.!?。])\s+|\n+")


def _lead(answer: str, sentences: int = 2) -> str:
    """The opening of the answer: its first two sentences, cut at the first citation.

    A "not covered" sentence counts only as an opening. "X는 1.2조였습니다 [7]. 다만 직원
    수는 확인되지 않습니다" answers first and notes a gap later: not a "not covered" answer."""
    text = (answer or "").strip()
    m = CITE_RE.search(text)
    if m:
        text = text[:m.start()]
    # Bullet lines are content, not the opening ("- 실질 내용 없는 외형 성장: …").
    text = "\n".join(ln for ln in text.splitlines() if not _BULLET_RE.match(ln))
    parts = [p for p in _SENT_SPLIT_RE.split(text) if p.strip()]
    return " ".join(parts[:sentences])


def says_not_covered(text: str) -> bool:
    return bool(NO_EVIDENCE_RE.search(text or ""))


def _norm(text: str) -> str:
    return "".join(ch for ch in CITE_RE.sub(" ", unicodedata.normalize("NFKC", text)).lower() if ch.isalnum())


def verbatim_stats(answer: str, sources: list[str], k: int = SHINGLE) -> tuple[int, float]:
    """(longest copied run in normalized chars, share of answer chars inside copied runs)."""
    grams: set[str] = set()
    for s in sources:
        n = _norm(s)
        grams.update(n[i:i + k] for i in range(max(0, len(n) - k + 1)))
    a = _norm(answer)
    if len(a) < k or not grams:
        return 0, 0.0
    covered = [False] * len(a)
    best = run = 0
    for i in range(len(a) - k + 1):
        if a[i:i + k] in grams:
            run += 1
            best = max(best, run + k - 1)
            for j in range(i, i + k):
                covered[j] = True
        else:
            run = 0
    return best, round(sum(covered) / len(a), 3)


def answer_script_language(text: str) -> str:
    """'ko' | 'en' | 'other' from the letters of the text (citations ignored)."""
    text = CITE_RE.sub("", text or "")
    h, l = len(_HANGUL_RE.findall(text)), len(_LATIN_RE.findall(text))
    if h + l == 0:
        return "other"
    share = h / (h + l / 3)  # a Hangul syllable carries about 3 Latin letters
    if share >= 0.5:
        return "ko"
    if share <= 0.05:
        return "en"
    return "other"


_TERM_RE = re.compile(r"[A-Za-z][A-Za-z0-9+#&.\-]*|[가-힣]+")
_JOSA = tuple(sorted(("에서는", "으로는", "에게서", "이라는", "라는", "에서", "으로", "에게", "까지", "부터", "처럼",
                      "보다", "이나", "에는", "에도", "와의", "과의", "의", "은", "는", "이", "가", "을", "를", "에",
                      "와", "과", "도", "로", "만", "요"), key=len, reverse=True))
_TERM_STOP = {"the", "and", "for", "what", "how", "why", "did", "does", "about", "with", "his", "her", "their",
              "that", "this", "eo", "video", "videos", "interview", "영상", "인터뷰", "어떻게", "어떤", "무엇",
              "대해", "대한", "관련", "이유", "방법", "내용", "사람", "회사", "대표", "그는", "그녀", "그사람"}


def _terms(text: str) -> set[str]:
    """Content words (lowercased; Korean particles stripped), 2+ characters."""
    out: set[str] = set()
    for w in _TERM_RE.findall(CITE_RE.sub(" ", text or "")):
        t = w.lower().strip(".-")
        if t[:1].isalpha() and "가" <= t[:1] <= "힣":
            for j in _JOSA:
                if t.endswith(j) and len(t) - len(j) >= 2:
                    t = t[: -len(j)]
                    break
        if len(t) >= 2 and t not in _TERM_STOP:
            out.add(t)
    return out


def conversation_subjects(search_q: str, history: list[dict] | None) -> set[str]:
    """Terms of the (rewritten) search query that the earlier turns are about: the company
    or person a follow-up like "그 사람은 …?" refers to (e.g. 김동신, 센드버드)."""
    if not history or not search_q:
        return set()
    prev = " ".join(str(t.get("q", "")) + " " + str(t.get("a", "") or t.get("answer", "")) for t in history)
    prev_terms = _terms(prev)
    return {t for t in _terms(search_q) if t in prev_terms}


def untranslated_words(answer: str, allowed_lower: str = "") -> list[str]:
    """Latin words in a Korean answer that look untranslated (see guard.latin_mix)."""
    out: list[str] = []
    depth = 0
    for word in CITE_RE.sub(" ", answer or "").split():
        out += latin_mix(word, allowed_lower, quoted=depth > 0)
        depth = max(0, depth + word.count("(") + word.count("（") - word.count(")") - word.count("）"))
    return out


def verify_answer(answer: str, sources: list[str], question: str = "", lang: str | None = None,
                  titles: list[str] | None = None, verbatim_limit: int = VERBATIM_LIMIT,
                  search_q: str = "", history: list[dict] | None = None) -> VerifyResult:
    """Check a finished answer. `sources` are the excerpt texts in prompt order (n = index + 1).

    `search_q` (the rewritten query) and `history` (earlier turns, dicts with q/a) are used
    for follow-up turns: there a "not covered" answer whose citations are about the
    conversation's subject counts as partial even without the fixed partial sentence."""
    r = VerifyResult()
    n = len(sources)
    r.citations = citations(answer)
    valid = [c for c in r.citations if 1 <= c <= n]
    r.invalid_citations = sorted({c for c in r.citations if not 1 <= c <= n})

    lines = _claim_lines(answer)
    claims = [ln for ln in lines if CITE_RE.search(ln) or not says_not_covered(ln)]
    r.claim_lines = len(claims)
    r.uncited_lines = sum(1 for ln in claims if not CITE_RE.search(ln))

    lead = _lead(answer)
    not_covered = bool(NOT_COVERED_RE.search(lead))
    refusal = bool(REFUSAL_RE.search(lead))
    if (not_covered or refusal) and not valid:
        r.no_evidence = True
    elif not_covered:
        # Citations after a "not covered" opening count as a partial answer only when the
        # answer introduces them as the covered part (PARTIAL_LEAD) and does not itself call
        # them unrelated. Otherwise it is padding: tangential mentions of a word from the
        # question, or a list of what the videos are about.
        marked = bool(PARTIAL_MARK_RE.search(answer or ""))
        if not marked and history:
            subjects = conversation_subjects(search_q or question, history)
            cited = " ".join(((titles or [""] * n)[c - 1] if titles and c - 1 < len(titles) else "") + " " + sources[c - 1]
                             for c in sorted(set(valid)))
            cited_terms = _terms(cited)
            cited_norm = re.sub(r"\s+", "", cited.lower())
            marked = any(t in cited_terms or t in cited_norm for t in subjects)
            r.context_rescue = marked
        r.tangential = bool(TANGENT_RE.search(answer or "")) or not marked
        r.no_evidence = r.tangential
        r.partial_evidence = not r.tangential

    r.verbatim_max, r.verbatim_ratio = verbatim_stats(answer, sources)

    if lang in ("ko", "en"):
        got = answer_script_language(answer)
        r.language_mismatch = (got != lang and got != "other") or (got == "other" and lang == "en")

    allowed = (question or "") + "\n" + "\n".join((titles or []) + list(sources))
    r.foreign = [x for x in FOREIGN_RE.findall(answer or "") if x not in allowed]
    if lang == "ko":
        r.untranslated = untranslated_words(answer, allowed.lower())

    # ---- flags and recommendation
    if r.invalid_citations:
        r.flags.append("invalid_citation")
    if r.no_evidence:
        r.flags.append("no_evidence")
        if r.tangential:
            r.flags.append("tangential")
    elif r.partial_evidence:
        r.flags.append("partial_evidence")
    if not r.no_evidence and n and not valid:
        r.flags.append("no_citation")
    if r.claim_lines and r.uncited_lines * 2 > r.claim_lines and valid:
        r.flags.append("mostly_uncited")
    if r.verbatim_max > verbatim_limit:
        r.flags.append("verbatim")
    if r.language_mismatch:
        r.flags.append("language")
    if r.foreign:
        r.flags.append("foreign_script")
    if r.untranslated:
        r.flags.append("untranslated")  # a stray word is logged only; a run of them is a broken answer
        if len(r.untranslated) >= UNTRANSLATED_BLOCK:
            r.flags.append("untranslated_many")

    blocking = {"no_evidence", "no_citation", "verbatim", "language", "foreign_script", "untranslated_many"}
    r.store = not (blocking & set(r.flags)) and bool((answer or "").strip())
    r.followups = not r.no_evidence and "language" not in r.flags
    if r.no_evidence:
        r.quality = QUALITY_NO_EVIDENCE
    elif blocking & set(r.flags) or "mostly_uncited" in r.flags:
        r.quality = QUALITY_UNVERIFIED
    elif r.partial_evidence:
        r.quality = QUALITY_PARTIAL
    else:
        r.quality = QUALITY_OK
    return r


def answer_verifier(draft) -> None:
    """Adapter for the api.py verifier hook (`create_app(verifiers=[answer_verifier])`).

    `draft` is api.AnswerDraft (duck-typed here: q, lang, answer, hits, persist, followups,
    flags, events). Runs verify_answer and
    - sets `persist = False` when the answer should not be stored or cached,
    - sets `followups = False` for pure "not covered" answers and language mismatches,
    - records `quality`, the flags and the main numbers in `flags` (logged),
    - appends an SSE event `quality` with {"quality": ..., "flags": [...]} for the client.
    """
    hits = list(draft.hits or [])
    v = verify_answer(draft.answer or "", [h.text for h in hits], draft.q, lang=draft.lang,
                      titles=[h.title for h in hits], search_q=getattr(draft, "search_q", "") or "",
                      history=list(getattr(draft, "history", None) or []))
    if not v.store:
        draft.persist = False
    if not v.followups:
        draft.followups = False
    draft.flags["quality"] = v.quality
    if v.flags:
        draft.flags["verify"] = "+".join(v.flags)
    cov = v.citation_coverage
    if cov is not None:
        draft.flags["cite_cov"] = round(cov, 2)
    draft.flags["verbatim_max"] = v.verbatim_max
    draft.events.append(("quality", {"quality": v.quality, "flags": list(v.flags)}))
