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
