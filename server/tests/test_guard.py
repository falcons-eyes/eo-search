"""Script guard: no Japanese kana / CJK ideographs in streamed answers."""

import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from eo_search.guard import ScriptGuard, contamination, has_foreign, strip_foreign  # noqa: E402
from eo_search.llm import parse_followups  # noqa: E402


def run(pieces, **kw):
    async def go():
        g = ScriptGuard(**kw)
        out = []
        for p in pieces:
            out.append(await g.feed(p))
        out.append(await g.flush())
        return "".join(out), g

    return asyncio.run(go())


def test_detects_kana_and_ideographs():
    assert has_foreign("投資者") and has_foreign("バックング") and has_foreign("ひらがな")
    assert not has_foreign("투자자의 지원 [1]. Toss, AI")
    assert contamination("中 문자", allowed="中国 회사") == []
    assert contamination("投資者의", allowed="") == ["投資者"]


def test_clean_stream_is_unchanged_and_holds_only_last_word():
    text = "구름빵 창업자는 첫 고객을 직접 만났습니다 [1].\n- 둘째 줄 [2]"
    pieces = [text[i:i + 3] for i in range(0, len(text), 3)]
    out, g = run(pieces)
    assert out == text and g.detected == 0


def test_streamed_word_is_repaired():
    async def repair(word, ctx):
        assert word == "投資者의バックング를"
        return "투자자의 지원을"

    out, g = run(["초기에는 ", "投資", "者의バック", "ング를 받았습니다."], repair=repair)
    assert out == "초기에는 투자자의 지원을 받았습니다."
    assert (g.detected, g.repaired, g.stripped) == (1, 1, 0)


def test_failed_or_bad_repair_falls_back_to_strip():
    async def bad(word, ctx):
        return "投資者"  # still contaminated

    out, g = run(["초기 ", "投資者의バックング ", "덕분입니다."], repair=bad)
    assert out == "초기 덕분입니다." and g.stripped == 1

    async def boom(word, ctx):
        raise TimeoutError

    out, _ = run(["市場조사가 ", "중요합니다."], repair=boom)
    assert out == "조사가 중요합니다."
    out, _ = run(["설명 [1]は ", "끝"])
    assert out == "설명 [1] 끝"


def test_repairs_are_bounded():
    calls = []

    async def repair(word, ctx):
        calls.append(word)
        return "고침"

    out, g = run(["市場 " * 6], repair=repair, max_repairs=2)
    assert len(calls) == 2 and g.repaired == 2 and g.stripped == 4
    assert not has_foreign(out)


def test_allowed_names_from_sources_pass():
    out, g = run(["회사 ", "中国平安은 ", "보험사입니다."], allowed="中国平安 관련 발췌문")
    assert out == "회사 中国平安은 보험사입니다." and g.detected == 0


def test_japanese_punctuation_normalized():
    out, _ = run(["좋습니다。", "그리고、"])
    assert out == "좋습니다.그리고,"


def test_strip_foreign():
    assert strip_foreign("投資者의") == ""
    assert strip_foreign("投資者[1].") == "[1]."
    assert strip_foreign("시장市場에서") == "시장에서"


def test_parse_followups():
    assert parse_followups('Sure: ["질문 하나는?", "질문 둘은?", "質問 셋?", "질문 넷은?"]', "ko") == ["질문 하나는?", "질문 둘은?", "질문 넷은?"]
    assert parse_followups("1. 첫 질문입니까?\n2) 둘째 질문은?\n", "ko") == ["첫 질문입니까?", "둘째 질문은?"]
    assert parse_followups("not json", "ko") == []
    assert parse_followups('["How did they hire?", "Hm?"]', "en") == ["How did they hire?"]
