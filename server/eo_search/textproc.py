"""Tokenization for the lexical (FTS5) index.

Korean is split into morphemes with Kiwi so that 2-syllable words (e.g. company or
person names) are searchable; English words pass through and are stemmed by the
FTS5 `porter` tokenizer. Without Kiwi (e.g. on a dev laptop) a plain regex
fallback is used, which is good enough for tests.
"""

from __future__ import annotations

import re
import threading
import unicodedata

_KEEP_TAGS = {"NNG", "NNP", "NR", "XR", "SL", "SH", "SN", "VV", "VA", "W_HASHTAG"}
_WORD_RE = re.compile(r"[0-9A-Za-z][0-9A-Za-z'+.#-]*|[가-힣]+|[一-鿿]+")
_HANGUL_RE = re.compile(r"[가-힣]")
_LATIN_RE = re.compile(r"[A-Za-z]")

EN_STOP = {
    "a", "an", "the", "and", "or", "but", "of", "to", "in", "on", "at", "for", "with", "by", "from",
    "is", "are", "was", "were", "be", "been", "being", "do", "does", "did", "how", "what", "why",
    "when", "where", "who", "whom", "which", "that", "this", "these", "those", "it", "its", "as",
    "about", "into", "than", "then", "so", "if", "not", "no", "can", "could", "would", "should",
    "will", "i", "you", "he", "she", "we", "they", "me", "my", "your", "our", "their", "his", "her",
    "s", "t", "say", "said", "tell", "talk", "talked", "story", "stories",
}
KO_STOP = {"이야기", "얘기", "말하", "말", "하", "있", "되", "것", "수", "알려주", "주", "어떻", "무엇", "뭐", "대하"}

_kiwi = None
_kiwi_lock = threading.Lock()
_kiwi_failed = False


def _get_kiwi():
    global _kiwi, _kiwi_failed
    if _kiwi is not None or _kiwi_failed:
        return _kiwi
    with _kiwi_lock:
        if _kiwi is None and not _kiwi_failed:
            try:
                from kiwipiepy import Kiwi  # type: ignore

                _kiwi = Kiwi()
            except Exception:  # pragma: no cover - depends on environment
                _kiwi_failed = True
    return _kiwi


def normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text)


def tokens(text: str) -> list[str]:
    """Content tokens for indexing (lowercased, order kept, duplicates kept)."""
    text = normalize(text)
    kiwi = _get_kiwi()
    out: list[str] = []
    if kiwi is not None:
        for t in kiwi.tokenize(text):
            if t.tag.split("-")[0] in _KEEP_TAGS:
                form = t.form.lower().strip()
                if form:
                    out.append(form)
        return out
    return [w.lower() for w in _WORD_RE.findall(text)]


def query_tokens(text: str) -> list[str]:
    """Distinct content tokens of a query, without stop words."""
    seen: list[str] = []
    for tok in tokens(text):
        if tok in EN_STOP or tok in KO_STOP:
            continue
        if len(tok) == 1 and not _HANGUL_RE.match(tok) and not tok.isdigit():
            continue
        if tok not in seen:
            seen.append(tok)
    return seen[:32]


def fts_query(text: str) -> str:
    """An FTS5 MATCH expression that ORs the quoted query tokens."""
    toks = query_tokens(text)
    return " OR ".join('"' + t.replace('"', '""') + '"' for t in toks)


def answer_language(text: str) -> str:
    hangul = len(_HANGUL_RE.findall(text))
    latin = len(_LATIN_RE.findall(text))
    # Hangul syllables carry ~3x the information of a Latin letter.
    if hangul and hangul * 4 >= latin:
        return "ko"
    if latin:
        return "en"
    return "other"


# --------------------------------------------------------------------------- titles

# Titles usually look like "<hook> | <company> <person>" (or "ㅣ"), sometimes with
# "[person]" in brackets. Names are taken from those parts only.
# NFKC turns the compatibility jamo "ㅣ" (U+3163) into U+1175, so match both.
_SEP_RE = re.compile(r"\s*[|\u3163\u1175]\s*")
_PART_RE = re.compile(r"\s*(?:,|&|·|∙|/|\+|\s+at\s+|\s+x\s+)\s*")
_BRACKET_RE = re.compile(r"\[([^\]]{2,40})\]")
_ROLE_WORDS = {
    # en
    "ceo", "cto", "coo", "cfo", "cpo", "founder", "co-founder", "cofounder", "director", "partner", "president",
    "vp", "head", "of", "the", "eo", "ep", "part", "full", "interview", "ft", "feat", "with", "and",
    # ko
    "대표", "대표님", "공동대표", "창업자", "공동창업자", "의장", "이사", "부사장", "사장", "회장", "교수", "저자", "작가",
    "엔지니어", "디자이너", "개발자", "인터뷰", "해설", "시즌", "리얼밸리", "편", "부", "특집", "강연", "토크", "요약",
}
_STRIP = "\"'“”‘’!?.…:;()[]{}<>~"


def fold(text: str) -> str:
    """Normalization for case- and space-insensitive matching."""
    return re.sub(r"\s+", "", normalize(text).lower())


def title_names(title: str) -> list[str]:
    """Person/company-like names in a video title, best effort (for autocomplete)."""
    title = normalize(title)
    segs = _SEP_RE.split(title)
    parts = segs[1:] + _BRACKET_RE.findall(title)
    out: list[str] = []
    for seg in parts:
        seg = re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", seg)
        for part in _PART_RE.split(seg):
            run: list[str] = []
            words = [w.strip(_STRIP) for w in part.split()]
            if len(words) > 5:
                continue
            for w in words + [""]:
                is_role = not w or w.lower() in _ROLE_WORDS or bool(re.search(r"\d", w))
                if not is_role and _LATIN_RE.match(w) and not _HANGUL_RE.search(w):
                    if w[0].isupper() or any(c.isupper() for c in w[1:]):
                        run.append(w)
                        continue
                    is_role = True
                if run:
                    out.append(" ".join(run))
                    run = []
                if is_role:
                    continue
                if _HANGUL_RE.search(w):
                    if len(w) >= 4 and w.endswith("의"):
                        w = w[:-1]
                    if 2 <= len(w) <= 8:
                        out.append(w)
    seen: list[str] = []
    for n in out:
        if len(n) >= 2 and n not in seen:
            seen.append(n)
    return seen
