"""Answer stream guards.

ScriptGuard keeps Japanese kana and CJK ideographs out of streamed answers, and
cuts long verbatim copies of the source transcripts.

Some models drift into Japanese/Chinese mid-answer (e.g. "投資者의バックング").
The guard works on the token stream: it holds back only the word currently being
written (text after the last whitespace), so streaming stays smooth. When a
finished word contains foreign script that does not also appear in the sources or
the question (names, quoted titles), the word is repaired with a short LLM call
(bounded number of calls and time); if that fails it is stripped.

Transcripts are copyrighted, so answers must paraphrase. VerbatimTracker follows
the answer word by word; once a run of consecutive text that also occurs in the
sources grows past `limit` characters (letters/digits only), further words of that
run are dropped and a single "…" is shown instead. Such an answer is flagged so it
is not stored or cached.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Awaitable, Callable

log = logging.getLogger("eo_search.guard")

# Hiragana, Katakana (+ phonetic ext., half-width), CJK ideographs (+ ext. A, compatibility).
FOREIGN_RE = re.compile(r"[぀-ヿㇰ-ㇿｦ-ﾟ㐀-䶿一-鿿豈-﫿]+")
# Japanese/Chinese punctuation that sometimes comes with the drift.
PUNCT_MAP = str.maketrans({"。": ".", "、": ",", "「": "'", "」": "'", "『": "'", "』": "'", "・": "·", "：": ":", "（": "(", "）": ")"})
_WS_RE = re.compile(r"\s")
# A word with no whitespace for this long is flushed anyway (e.g. a long URL).
MAX_HOLD = 64
_CITE_RE = re.compile(r"\[\d+\]")

# Verbatim detection, on normalized text (letters and digits only, lowercased).
SHINGLE = 20
VERBATIM_LIMIT = 80  # ≈ 100 raw characters with spaces and punctuation

Repair = Callable[[str, str], Awaitable[str | None]]


def has_foreign(text: str) -> bool:
    return bool(FOREIGN_RE.search(text))


def contamination(text: str, allowed: str = "") -> list[str]:
    """Foreign-script runs in `text` that do not appear in `allowed`."""
    return [r for r in FOREIGN_RE.findall(text) if r not in allowed]


def strip_foreign(word: str) -> str:
    rest = FOREIGN_RE.sub("", word)
    if re.search(r"[가-힣]{2}|[A-Za-z0-9]", rest):
        return rest
    # Only a particle (e.g. "의") or punctuation is left: drop the word.
    return ""


def norm_chars(text: str) -> str:
    return "".join(ch for ch in _CITE_RE.sub(" ", text).lower() if ch.isalnum())


class VerbatimTracker:
    def __init__(self, sources: list[str], limit: int = VERBATIM_LIMIT, k: int = SHINGLE):
        self.k = k
        self.limit = limit
        self.grams: set[str] = set()
        for s in sources:
            n = norm_chars(s)
            self.grams.update(n[i:i + k] for i in range(0, max(0, len(n) - k + 1)))
        self.tail = ""  # last k-1 normalized chars of the model output
        self.run = 0  # consecutive matching windows ending at the current position
        self.max_chars = 0
        self.cut = False

    def _advance(self, word: str) -> tuple[int, bool, str]:
        """Simulate adding `word`; return (new run, whether the run broke inside it, new tail)."""
        tail, run, broke = self.tail, self.run, False
        for ch in norm_chars(word):
            tail += ch
            if len(tail) >= self.k:
                if tail[-self.k:] in self.grams:
                    run += 1
                else:
                    run, broke = 0, True
            tail = tail[-(self.k - 1):] if self.k > 1 else ""
        return run, broke, tail

    def check(self, word: str) -> bool:
        """Feed a finished word; False if it should be dropped (part of a long verbatim run)."""
        if not self.grams:
            return True
        run, broke, tail = self._advance(word)
        self.tail, self.run = tail, run
        chars = run + self.k - 1 if run else 0
        self.max_chars = max(self.max_chars, chars)
        if chars > self.limit and not broke:
            self.cut = True
            return False
        return True


class ScriptGuard:
    def __init__(self, allowed: str = "", repair: Repair | None = None, max_repairs: int = 3,
                 verbatim: VerbatimTracker | None = None):
        self.allowed = allowed
        self.repair = repair
        self.max_repairs = max_repairs
        self.verbatim = verbatim
        self.buf = ""
        self.out_tail = ""  # recent emitted text, context for repairs
        self.detected = 0
        self.repaired = 0
        self.stripped = 0
        self._suppressing = False

    @property
    def verbatim_cut(self) -> bool:
        return bool(self.verbatim and self.verbatim.cut)

    async def _clean_word(self, word: str) -> str:
        bad = contamination(word, self.allowed)
        if not bad:
            return word
        self.detected += 1
        if self.repair is not None and self.repaired < self.max_repairs:
            try:
                fixed = await self.repair(word, self.out_tail[-200:])
            except Exception:  # noqa: BLE001 - repair is best effort
                fixed = None
            if fixed and not contamination(fixed, self.allowed) and len(fixed) <= len(word) * 4 + 20 and "\n" not in fixed:
                self.repaired += 1
                return fixed
        self.stripped += 1
        return strip_foreign(word)

    def _keep(self, word: str) -> str:
        """Apply the verbatim cut to a finished (already cleaned) word."""
        if self.verbatim is None or not word:
            return word
        if self.verbatim.check(word):
            self._suppressing = False
            return word
        if self._suppressing:
            return ""
        self._suppressing = True
        return "…"

    async def _process(self, text: str) -> str:
        """Clean a run of complete words (ending in whitespace)."""
        if not FOREIGN_RE.search(text) and self.verbatim is None:
            return text
        out: list[str] = []
        for part in re.split(r"(\s+)", text):
            if not part or _WS_RE.match(part):
                if part and out and out[-1] == "" and " " in part and "\n" not in part:
                    continue  # word was dropped: do not leave a double space
                out.append(part)
                continue
            word = await self._clean_word(part) if FOREIGN_RE.search(part) else part
            out.append(self._keep(word))
        return "".join(out)

    async def feed(self, piece: str) -> str:
        """Add streamed text; return the part that is safe to show now."""
        self.buf += piece.translate(PUNCT_MAP)
        cut = max(self.buf.rfind(" "), self.buf.rfind("\n"), self.buf.rfind("\t"))
        if cut < 0:
            if len(self.buf) < MAX_HOLD:
                return ""
            cut = len(self.buf) - 1
        ready, self.buf = self.buf[: cut + 1], self.buf[cut + 1:]
        out = await self._process(ready)
        self.out_tail = (self.out_tail + out)[-400:]
        return out

    async def flush(self) -> str:
        rest, self.buf = self.buf, ""
        if not rest:
            return ""
        out = await self._process(rest)
        self.out_tail = (self.out_tail + out)[-400:]
        return out
