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

With `max_cite` set to the number of sources, citation marks that name no source
(e.g. "[9]" with 8 excerpts, or "[0]") are dropped from the stream and counted.

With `lang="ko"` the guard also catches Latin-script words glued into Korean that
the sources do not contain ("fitsuit하지", "약Specific한", Vietnamese "rất"): the
same repair call rewrites them; if that fails the word is kept as it is (stripping
Latin letters would break names). Repair calls are capped per answer by attempts,
not successes, so a failing repair endpoint cannot stall the stream.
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
_CITE_NUM_RE = re.compile(r"\[(\d{1,4})\]")

# Verbatim detection, on normalized text (letters and digits only, lowercased).
SHINGLE = 20
VERBATIM_LIMIT = 80  # ≈ 100 raw characters with spaces and punctuation

Repair = Callable[[str, str], Awaitable[str | None]]


def has_foreign(text: str) -> bool:
    return bool(FOREIGN_RE.search(text))


def contamination(text: str, allowed: str = "") -> list[str]:
    """Foreign-script runs in `text` that do not appear in `allowed`."""
    return [r for r in FOREIGN_RE.findall(text) if r not in allowed]


# A word repeated this many times in a row means the model is looping: stop generating.
LOOP_ABORT = 6


def strip_foreign(word: str) -> str:
    rest = FOREIGN_RE.sub("", word)
    if re.search(r"[가-힣]{2}|[A-Za-z0-9]", rest):
        return rest
    # Only a particle (e.g. "의") or punctuation is left: drop the word.
    return ""


# Latin text that does not belong in a Korean answer:
# - a lowercase word: glued before Hangul ("fitsuit하지", "excellence의") or standalone with
#   4+ letters ("managerial", "patterns", "lackedwas"). Names and products are capitalized
#   ("Toss", "Linear"), so lowercase words are flagged even when an English source uses
#   them, unless the answer puts them in parentheses or quotes ("파워 로(power law)");
# - a short English function word ("all", "the", "of") glued to Korean by a dash or ellipsis
#   ("있는—all 이해관계자"); other short lowercase words ("app", "vs", "km") and a standalone
#   "Head of Product" pass;
# - a Latin run glued right after Hangul ("약Specific한", "스ridhar"), unless the sources
#   contain it;
# - letters with diacritics (Latin-1/Extended, Vietnamese, combining marks: "rất", "đúng")
#   and other non-Hangul scripts (Cyrillic, Greek, Thai, Arabic, Hebrew, Devanagari),
#   unless the sources contain the word (a name such as "Kutyłowski").
# Words are split at dashes, ellipses and slashes first ("있는—all" -> "있는", "all").
_CAP_GLUED_RE = re.compile(r"(?<![A-Za-z\u00c0-\u024f])[A-Z][a-z]{2,}(?=[가-힣])")
_LOWER_GLUED_RE = re.compile(r"(?<![A-Za-z\u00c0-\u024f])[a-z][a-z\-]{2,}(?=[가-힣])")
_LOWER_WORD_RE = re.compile(r"(?<![A-Za-z\u00c0-\u024f])[a-z][a-z\-]{3,}(?![A-Za-z\u00c0-\u024f])")
_SHORT_WORD_RE = re.compile(r"(?<![A-Za-z\u00c0-\u024f])[a-z]{2,3}(?![A-Za-z\u00c0-\u024f])")
SHORT_ENGLISH = frozenset(
    "all the and but for not you our its any are was can has had who how why one two of to in on at by is it "
    "we so or as be do no an my me us he she his her him they them this that with from".split())
# English function words: meaningless alone in a Korean sentence ("저는 such 요청에는"), so a
# lone one after Korean text is dropped when it cannot be repaired. Content words are kept.
ENGLISH_FUNCTION = SHORT_ENGLISH | frozenset(
    "such very just also into about which those these there their some only even much more most other "
    "then than when what where while because really still again each every both whether being been have "
    "will would could should might must your yours what's it's that's".split())
_LONE_WORD_RE = re.compile(r"^[\"'‘“(]?([a-z][a-z']*)[\"'’”)]?[.,!?:;]?$")
# Sentence adverbs and connectors that slip into Korean text from English sources
# ("…집중했더니, Eventually 인스타그램이 된 거예요"). Matched case-insensitively as a lone word
# after Korean text; the sources' own wording never exempts these (they are not names).
ENGLISH_ADVERBS = frozenset(
    "eventually actually basically honestly obviously finally ultimately literally especially "
    "probably definitely certainly clearly apparently essentially fundamentally initially "
    "originally suddenly quickly slowly simply exactly totally completely absolutely seriously "
    "anyway however therefore meanwhile otherwise instead also so but and or then now later "
    "sometimes often usually always never again already still yet maybe perhaps".split())
_LONE_ANY_RE = re.compile(r"^[\"'‘“(]?([A-Za-z][a-z']*)[\"'’”)]?[.,!?:;]?$")
_HANGUL_TAIL_RE = re.compile(r"[가-힣][^\s가-힣A-Za-z0-9]*$")
_AFTER_HANGUL_RE = re.compile(r"(?<=[가-힣])[A-Za-z]{2,}")
_DIA = "\u00c0-\u00d6\u00d8-\u00f6\u00f8-\u024f\u1e00-\u1eff\u0300-\u036f"
_VIET_RE = re.compile(f"[A-Za-z{_DIA}]*[{_DIA}][A-Za-z{_DIA}]*")
# Greek, Cyrillic, Armenian, Hebrew, Arabic, Syriac, Thaana, Indic scripts, Thai, Lao, Tibetan, Georgian.
OTHER_SCRIPT_RE = re.compile(r"[\u0370-\u03ff\u0400-\u052f\u0530-\u058f\u0590-\u05ff\u0600-\u06ff\u0700-\u07bf"
                             r"\u0900-\u0dff\u0e00-\u0eff\u0f00-\u0fff\u10a0-\u10ff]+")
_SPLIT_RE = re.compile(r"[—–…‥/]+|\.{2,}")
_LATIN_MIX_RE = re.compile(
    r"(?<![A-Za-z])[a-z][a-z\-]{2,}[가-힣]|(?<![A-Za-z])[a-z][a-z\-]{3,}(?![A-Za-z])|[가-힣][A-Za-z]{2,}|"
    r"(?<![A-Za-z])[a-z]{2,3}(?![A-Za-z])|"
    f"[{_DIA}]|" + OTHER_SCRIPT_RE.pattern
)
# From an opening parenthesis or quote to its closing mark (or the end of the word).
_QUOTED_PART_RE = re.compile(r"[(（\"'‘“「][^)）\"'’”」]*[)）\"'’”」]?")


def latin_mix(word: str, allowed_lower: str = "", quoted: bool = False) -> list[str]:
    """Latin runs in a word of a Korean answer that look like untranslated foreign text.

    `allowed_lower` (sources, titles and question, lowercased) exempts names glued after
    Hangul, words with diacritics and other scripts; `quoted` (inside parentheses or quotes)
    exempts lowercase words, which are then deliberate terms."""
    if not _LATIN_MIX_RE.search(word):
        return []
    out: list[str] = []
    glued = bool(re.search(r"[가-힣]", word)) and bool(_SPLIT_RE.search(word) or _AFTER_HANGUL_RE.search(word)
                                                    or _LOWER_GLUED_RE.search(word))
    for part in _SPLIT_RE.split(word):
        if not part:
            continue
        if not quoted:
            bare_part = _QUOTED_PART_RE.sub(" ", part)  # "로(power" -> "로 ": the term inside is deliberate
            for rx in (_LOWER_GLUED_RE, _LOWER_WORD_RE):
                out += [m for m in rx.findall(bare_part) if m not in out]
            if glued:  # "있는—all": a short English word only counts when glued to Korean text
                out += [m for m in _SHORT_WORD_RE.findall(bare_part) if m in SHORT_ENGLISH and m not in out]
        for rx in (_AFTER_HANGUL_RE, _VIET_RE, OTHER_SCRIPT_RE):
            out += [m for m in rx.findall(part) if m and m.lower() not in allowed_lower and m not in out]
    return out


def odd_script(word: str, allowed_lower: str = "") -> list[str]:
    """Runs with diacritics or other scripts (not names from the sources): these are never
    right in a Korean answer, so a word that cannot be repaired loses them."""
    return [m for rx in (_VIET_RE, OTHER_SCRIPT_RE) for m in rx.findall(word) if m and m.lower() not in allowed_lower]


# Korean spelling and register slips that can be fixed without a model call.
_SPELL_FIXES = (("이예요", "이에요"), ("아니예요", "아니에요"), ("이였어요", "이었어요"))
# A plain "-ㅆ다." / "-없다." sentence end in an answer that must be polite: "갔다." -> "갔습니다."
_PLAIN_END_RE = re.compile(r"^(.*[가-힣])다(\.|\.(?:\[\d+\])+|(?:\[\d+\])+\.)$")
_GLOSS_RE = re.compile(r"^\(=[^)）]*[)）]?[.,]?$")


def _jong(ch: str) -> int:
    code = ord(ch) - 0xAC00
    return code % 28 if 0 <= code < 11172 else -1


def polite_end(word: str) -> str:
    """'갔다.' -> '갔습니다.', '없다.[1]' -> '없습니다.[1]' (stem ending in ㅆ/ㅄ only; other plain
    endings are left alone)."""
    m = _PLAIN_END_RE.match(word)
    if not m or _jong(m.group(1)[-1]) not in (18, 20):  # ㅄ, ㅆ
        return word
    return m.group(1) + "습니다" + m.group(2)


def _letters(word: str, runs: list[str]) -> str:
    """Identity of a foreign word for the repeat check: its foreign runs, lowercased."""
    return "".join(runs).lower()


def fix_spelling(word: str) -> str:
    for a, b in _SPELL_FIXES:
        if a in word:
            word = word.replace(a, b)
    return word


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
                 verbatim: VerbatimTracker | None = None, max_cite: int | None = None, lang: str | None = None):
        self.allowed = allowed
        self.lang = lang
        self._allowed_lower = allowed.lower() if lang == "ko" else ""
        self.repair_calls = 0
        self.latin_detected = 0
        self.latin_repaired = 0
        self.latin_stripped = 0
        self.spelling_fixed = 0
        self._last_odd = ""  # letters of the last foreign word handled (repeats are dropped)
        self._odd_dropped = False  # a foreign word was dropped: a following "(=…)" gloss is kept
        self._in_gloss = False
        self._prev = ""  # the last word emitted (a lone English function word after Korean is dropped)
        self._paren = 0  # open parentheses in the emitted text (Latin terms inside are fine)
        self.max_cite = max_cite
        self.bad_citations = 0
        self.repair = repair
        self.max_repairs = max_repairs
        self.verbatim = verbatim
        self.buf = ""
        self.out_tail = ""  # recent emitted text, context for repairs
        self.detected = 0
        self.repaired = 0
        self.stripped = 0
        self._suppressing = False
        self._loop_key = ""  # the last word (normalized) and how many times in a row it came
        self._loop_n = 0
        self.loop_dropped = 0
        self.looping = False  # the model is stuck repeating one word: the caller stops the stream
        self._emit_key = ""

    def _repeat(self, raw: str) -> bool:
        """Whether `raw` repeats the previous word too often to show ("wasn't wasn't wasn't …").
        A Latin word in a Korean answer may not repeat at all; anything else may double
        ("정말 정말") but not triple. LOOP_ABORT repeats in a row mark the stream as looping."""
        key = re.sub(r"[^0-9A-Za-z가-힣']", "", raw).lower()
        if not key:
            return False
        if key == self._loop_key:
            self._loop_n += 1
        else:
            self._loop_key, self._loop_n = key, 1
        if self._loop_n >= LOOP_ABORT:
            self.looping = True
        # Korean: a Latin word or a word of 3+ syllables may not repeat ("아니었어요 아니었어요");
        # short words may double for emphasis ("정말 정말"). Other languages: no triples.
        limit = 2 if (self.lang == "ko" and (re.search(r"[A-Za-z]", key) or len(key) >= 3)) else 3
        if self._loop_n >= limit:
            self.loop_dropped += 1
            return True
        return False

    def _emitted_repeat(self, word: str) -> bool:
        key = re.sub(r"[^0-9A-Za-z가-힣']", "", word).lower()
        if not key:
            return False
        same = key == self._emit_key and len(key) >= 3
        self._emit_key = key
        if same:
            self.loop_dropped += 1
        return same

    def abort(self) -> None:
        """Stop after a loop: whatever is still buffered (often half a repeated word) is dropped."""
        self.buf = ""

    @property
    def verbatim_cut(self) -> bool:
        return bool(self.verbatim and self.verbatim.cut)

    async def _try_repair(self, word: str) -> str | None:
        if self.repair is None or self.repair_calls >= self.max_repairs:
            return None
        self.repair_calls += 1
        try:
            fixed = await self.repair(word, self.out_tail[-200:])
        except Exception:  # noqa: BLE001 - repair is best effort
            return None
        if fixed and len(fixed) <= len(word) * 4 + 20 and "\n" not in fixed:
            return fixed
        return None

    async def _clean_word(self, word: str) -> str:
        bad = contamination(word, self.allowed)
        if not bad:
            return word
        self.detected += 1
        fixed = await self._try_repair(word)
        if fixed and not contamination(fixed, self.allowed):
            self.repaired += 1
            return fixed
        self.stripped += 1
        return strip_foreign(word)

    def _lone_function_word(self, word: str) -> str:
        """The function word if `word` is a lone lowercase English function word right after
        Korean text, outside parentheses ("저는 such 요청에는" -> "such"); else ""."""
        if self._paren or not _HANGUL_TAIL_RE.search(self._prev):
            return ""
        m = _LONE_WORD_RE.match(word)
        if m and m.group(1) in ENGLISH_FUNCTION:
            return m.group(1)
        m = _LONE_ANY_RE.match(word)
        if m and m.group(1).lower() in ENGLISH_ADVERBS and not word.lstrip().startswith(("(", "（")):
            return m.group(1)
        return ""

    def _capitalized_common(self, word: str) -> list[str]:
        """A capitalized word glued to Korean looks like a name ("Toss는"), but if the sources
        only ever use it in lowercase it is an English word ("움직이는 Targets라는")."""
        if self._paren or not self._allowed_lower:
            return []
        out = []
        for m in _CAP_GLUED_RE.findall(word):
            if (re.search(rf"\b{re.escape(m.lower())}\b", self._allowed_lower)
                    and not re.search(rf"\b{re.escape(m)}\b", self.allowed)):
                out.append(m)
        return out

    async def _clean_latin(self, word: str) -> str:
        lone = self._lone_function_word(word)
        bad = (latin_mix(word, self._allowed_lower, quoted=self._paren > 0) or ([lone] if lone else [])
               or self._capitalized_common(word))
        if not bad:
            return word
        self.latin_detected += 1
        odd = odd_script(word, self._allowed_lower)
        if odd and self._last_odd and _letters(word, odd) == self._last_odd:
            self.latin_stripped += 1  # "đúng đúng đúng…": repeats of a word already handled
            return ""
        fixed = await self._try_repair(word)
        if fixed and not latin_mix(fixed, self._allowed_lower) and not contamination(fixed, self.allowed):
            self.latin_repaired += 1
            self._last_odd = _letters(word, odd) if odd else ""
            return fixed
        # Unrepaired: other scripts and diacritics never belong in Korean; a short English
        # function word glued by a dash or standing after Hangul ("있는—all") goes too. Longer
        # words are kept (the verifier flags them as untranslated) so no meaning is lost.
        drop = list(odd)
        short = [m for m in bad if m in SHORT_ENGLISH]
        if short:  # latin_mix only reports them when glued to Korean text
            drop += short
        if lone:
            drop.append(lone)
        if not drop:
            return word
        rest = word
        for m in sorted(set(drop), key=len, reverse=True):
            rest = re.sub(rf"(?<![A-Za-z\u00c0-\u024f]){re.escape(m)}(?![A-Za-z\u00c0-\u024f])", "", rest)
        rest = re.sub(r"^[—–…‥/.\s]+|[—–…‥/\s]+$", "", rest)
        rest = re.sub(r"[—–…‥/]{2,}", "", rest)
        self.latin_stripped += 1
        if odd:
            self._last_odd = _letters(word, odd)
            self._odd_dropped = True
        return rest if re.search(r"[가-힣A-Za-z0-9]", rest) else ""

    def _gloss(self, word: str) -> str | None:
        """A self-gloss "(=알맞은)" after a foreign word: keep the Korean meaning when the foreign
        word was dropped, otherwise drop the gloss (the word was repaired). None: not a gloss."""
        if not (self._in_gloss or word.startswith(("(=", "（=", "(＝"))):
            return None
        start = not self._in_gloss
        closed = bool(re.search(r"[)）]", word))
        self._in_gloss = not closed
        inner = re.sub(r"^[(（][=＝]\s*", "", word) if start else word
        tail = ""
        if closed:
            inner, _, tail = re.split(r"([)）])", inner, maxsplit=1)
        if self._odd_dropped:
            if closed:
                self._odd_dropped = False
            return (inner + tail).strip()
        return tail.strip()

    def _fix_citations(self, word: str) -> str:
        """Drop [n] marks outside 1..max_cite."""
        if not self.max_cite or "[" not in word:
            return word

        def sub(m: re.Match) -> str:
            if 1 <= int(m.group(1)) <= self.max_cite:
                return m.group(0)
            self.bad_citations += 1
            return ""

        return _CITE_NUM_RE.sub(sub, word)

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
        if (not FOREIGN_RE.search(text) and self.verbatim is None and not (self.max_cite and "[" in text)
                and self.lang != "ko"):  # Korean: always walk the words (parenthesis tracking)
            return text
        out: list[str] = []
        for part in re.split(r"(\s+)", text):
            if not part or _WS_RE.match(part):
                if part and out and out[-1] == "" and " " in part and "\n" not in part:
                    continue  # word was dropped: do not leave a double space
                out.append(part)
                continue
            if self._repeat(part):
                out.append("")
                continue
            word = await self._clean_word(part) if FOREIGN_RE.search(part) else part
            if self.lang == "ko":
                gloss = self._gloss(word)
                if gloss is not None:
                    out.append(self._keep(gloss))
                    continue
                if _LATIN_MIX_RE.search(word) or self._lone_function_word(word) or _CAP_GLUED_RE.search(word):
                    word = await self._clean_latin(word)
                elif word:
                    self._last_odd = ""
                    self._odd_dropped = False
                fixed = polite_end(fix_spelling(word))
                if fixed != word:
                    self.spelling_fixed += 1
                    word = fixed
            if self.lang == "ko":
                self._paren = max(0, self._paren + word.count("(") + word.count("（")
                                  - word.count(")") - word.count("）"))
            if self.lang == "ko" and word and self._emitted_repeat(word):
                out.append("")  # a repair produced the word just shown ("wasn't" -> "아니었어요")
                continue
            out.append(self._keep(self._fix_citations(word)))
            if word:
                self._prev = word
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
