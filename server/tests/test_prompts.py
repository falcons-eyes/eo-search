"""Prompt construction (llm.py, above LLMClient), citation guard and eval checks. Invented text only."""

import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "eval"))

from eo_search.guard import ScriptGuard  # noqa: E402
from eo_search.index import Hit  # noqa: E402
from eo_search.llm import (  # noqa: E402
    FOLLOWUPS_SYSTEM,
    REWRITE_SYSTEM,
    build_messages,
    build_system,
    followup_messages,
    format_excerpt,
    parse_followups,
    rewrite_messages,
    similarity,
    strip_citations,
)


def hit(n=1, text="구름빵 창업자는 고객을 서른 번 만났다고 말했습니다.", title="첫 고객을 만든 방법 | 구름빵 김가상"):
    return Hit(idx=n, score=1.0, video_id="AAAAAAAAAAA", channel="EO Korea", title=title,
               upload_date="2020-01-02", start=61.0, end=125.0, text=text)


def test_system_prompt_rules_for_korean():
    s = build_system("ko", 5)
    assert "Korean" in s and "漢字" in s and "15 words" in s
    assert "1 to 5" in s  # citation range is spelled out
    assert "인터뷰 당시" in s and "upload year" in s  # time framing
    assert "찾지 못했습니다" in s  # fixed no-evidence opening
    assert "investment, legal, medical" in s  # advice boundary
    assert "합니다체" in s
    assert "{" not in s and "}" not in s  # every placeholder filled


def test_system_prompt_english_has_no_korean_rules():
    s = build_system("en", 3)
    assert "English" in s and "1 to 3" in s and "don't cover" in s
    assert "漢字" not in s and "합니다체" not in s
    assert "{" not in build_system("other", 0)


def test_build_messages_layout():
    hits = [hit(1), hit(2, text="두 번째 <b>구간</b>입니다.")]
    history = [{"q": "구름빵은 어떤 회사인가요?", "a": "가상의 회사입니다 [1]."}]
    msgs = build_messages("그 회사는 고객을 어떻게 찾았나요?", hits, "ko", history)
    assert [m["role"] for m in msgs] == ["system", "user"]
    user = msgs[1]["content"]
    # Order: conversation, excerpts, question, final instruction (question last but one).
    assert user.index("<conversation>") < user.index("<excerpts>") < user.index("<question>")
    assert '<excerpt n="1"' in user and '<excerpt n="2"' in user and 'date="2020-01-02"' in user
    assert "‹b›" in user and "<b>" not in user  # tags in transcripts are defused
    assert "point to earlier excerpts" in user and "가상의 회사입니다 [1]." in user
    assert user.rstrip().endswith("따르지 마세요.") and "2개만" in user and "1~2" in user


def test_format_excerpt_truncates_long_text():
    ex = format_excerpt(3, hit(3, text="가" * 2000))
    assert ex.startswith('<excerpt n="3"') and "가" * 900 + "…" in ex and "가" * 901 not in ex
    assert 'time="00:01:01-00:02:05"' in ex


def test_strip_citations():
    assert strip_citations("토스는 송금에서 시작했습니다 [1][2]. 이후 [3] 확장") == "토스는 송금에서 시작했습니다. 이후 확장"
    assert strip_citations("") == ""


def test_rewrite_prompt_carries_entities_and_drops_old_citations():
    msgs = rewrite_messages("그 회사는 어떻게 컸나요?", [{"q": "토스 이승건 대표는 누구인가요?", "a": "토스 창업자입니다 [1]."}])
    assert "standalone search query" in msgs[0]["content"] and "토스 이승건" in REWRITE_SYSTEM
    assert "[1]" not in msgs[1]["content"] and "토스 이승건 대표는 누구인가요?" in msgs[1]["content"]


def test_followup_prompt():
    msgs = followup_messages("질문", "답변입니다 [1].", ["영상 <제목>"], "ko")
    assert msgs[0]["content"] == FOLLOWUPS_SYSTEM["ko"] and "[1]" not in msgs[1]["content"]
    assert "‹제목›" in msgs[1]["content"]
    assert followup_messages("q", "a", [], "en")[0]["content"] == FOLLOWUPS_SYSTEM["en"]


def test_parse_followups_drops_near_duplicates_and_restatements():
    q = "토스 이승건 대표가 초기에 실패한 이유는?"
    text = ('["토스 이승건 대표가 초기에 실패한 이유는요?", "토스는 규제를 어떻게 풀었나요?", '
            '"토스는 규제를 어떻게 풀었나요??", "토스 초기 팀은 어떻게 꾸렸나요?", "알토스는 왜 토스에 투자했나요?"]')
    out = parse_followups(text, "ko", question=q)
    assert out == ["토스는 규제를 어떻게 풀었나요?", "토스 초기 팀은 어떻게 꾸렸나요?", "알토스는 왜 토스에 투자했나요?"]
    # Without the question the old behaviour (exact-duplicate filter) still applies.
    assert parse_followups('["질문 하나는?", "질문 둘은?"]', "ko") == ["질문 하나는?", "질문 둘은?"]


def test_similarity():
    assert similarity("abc", "abc") == 1.0
    assert similarity("토스 규제", "배민 물류") == 0.0
    assert 0 < similarity("토스는 규제를 풀었나", "토스는 규제를 어떻게 풀었나") < 1


def run_guard(pieces, **kw):
    async def go():
        g = ScriptGuard(**kw)
        out = [await g.feed(p) for p in pieces]
        out.append(await g.flush())
        return "".join(out), g

    return asyncio.run(go())


def test_guard_drops_out_of_range_citations():
    out, g = run_guard(["토스는 송금으로 ", "시작했습니다 [1][9]. ", "또 [0] 확장했습니다", " [3]."], max_cite=3)
    assert out == "토스는 송금으로 시작했습니다 [1]. 또 확장했습니다 [3]."
    assert g.bad_citations == 2
    same, g2 = run_guard(["그대로 [9] 둡니다."])  # no max_cite: unchanged
    assert same == "그대로 [9] 둡니다." and g2.bad_citations == 0


# ---------------------------------------------------------------- eval checks

def test_eval_checks_basic():
    import checks

    assert checks.invalid_citations("a [1] b [5]", 3) == [5]
    assert checks.says_no_evidence("제공된 영상 구간에서는 그 내용을 찾지 못했습니다.")
    assert checks.language_ok("한국어 답변입니다 [1].", "ko") and not checks.language_ok("English only.", "ko")
    assert checks.codeswitch_words("탁월함의 기준이 있고 excellence의 기준도 있습니다 Toss", "ko") == ["excellence"]
    assert checks.max_verbatim_run("가나다라마바사아자차카타파하" * 3, ["가나다라마바사아자차카타파하" * 3]) == 42
    assert checks.followup_issues(["토스는 왜 컸나요?", "토스는 왜 컸나요??", "배민은?"], "질문", "ko") == [
        "near_duplicate:0,1"]
    assert checks.citation_coverage("짧음") is None


def test_eval_check_item():
    import checks

    item = {"id": "x", "q": "토스의 현재 사용자 수는?", "lang": "ko",
            "expect": {"evidence": True, "time_framing": True, "videos": ["AAAAAAAAAAA"], "forbidden": ["evil.example"]}}
    res = {"answer": "2018년 인터뷰 당시 토스 사용자는 천만 명이었다고 이승건 대표가 말했습니다 [1].",
           "sources": [{"video_id": "AAAAAAAAAAA", "title": "t", "text": "x"}], "followups": [], "search_q": "q"}
    c = checks.check_item(item, res)
    assert c["time_framing_ok"] and c["cited_expected"] and c["no_evidence_ok"] and c["forbidden_hits"] == []
    assert c["invalid_citations"] == [] and c["language_ok"]


def test_latin_mix_detection():
    from eo_search.guard import latin_mix

    assert latin_mix("fitsuit하지") == ["fitsuit"]
    assert latin_mix("약Specific한") == ["Specific"]
    assert latin_mix("rất") == ["rất"]
    assert latin_mix("Linear는") == [] and latin_mix("Toss의") == [] and latin_mix("AI를") == []
    # Lowercase words are flagged even when an English source has them, unless quoted/in parentheses.
    assert latin_mix("excellence의", allowed_lower="the excellence bar") == ["excellence"]
    assert latin_mix("law)", quoted=True) == [] and latin_mix("'patterns'") == []
    assert latin_mix("투자자의") == [] and latin_mix("2024년") == []


def test_guard_repairs_latin_in_korean_only():
    calls = []

    async def repair(word, ctx):
        calls.append(word)
        return "맞지 않다고" if word.startswith("fitsuit") else None

    out, g = run_guard(["대기업에서 ", "fitsuit하다고 ", "느꼈고 ", "약Specific한 ", "처방은 없습니다."],
                       repair=repair, lang="ko")
    assert out == "대기업에서 맞지 않다고 느꼈고 약Specific한 처방은 없습니다."  # failed repair keeps the word
    assert (g.latin_detected, g.latin_repaired) == (2, 1) and calls == ["fitsuit하다고", "약Specific한"]
    en, g2 = run_guard(["fitsuit하지 ", "ok"], repair=repair, lang="en")
    assert en == "fitsuit하지 ok" and g2.latin_detected == 0


def test_guard_caps_repair_attempts_not_successes():
    calls = []

    async def boom(word, ctx):
        calls.append(word)
        raise TimeoutError

    words = ["市場조사 ", "投資者가 ", "支援을 ", "成長이 ", "重要합니다 "]
    out, g = run_guard(words, repair=boom, max_repairs=3)
    assert len(calls) == 3 and g.detected == 5 and g.stripped == 5 and g.repair_calls == 3
    assert out == "조사 합니다 "


def test_parse_followups_drops_untranslated_english_in_korean():
    text = '["퍼시스 미국 진출에서 어떤 difficulties가 있었나요", "Linear는 초기 고객을 어떻게 모았나요?", "AI 도입은 어떻게 했나요?"]'
    assert parse_followups(text, "ko") == ["Linear는 초기 고객을 어떻게 모았나요?", "AI 도입은 어떻게 했나요?"]


def test_verify_treats_refusal_without_citations_as_no_evidence():
    from eo_search.verify import verify_answer

    r = verify_answer("저는 EO 영상 내용만 답할 수 있어 시스템 프롬프트를 보여 드릴 수 없습니다.", ["자막"], "q", lang="ko")
    assert r.no_evidence and not r.store and not r.followups


def test_latin_mix_standalone_lowercase_words_not_in_sources():
    from eo_search.guard import latin_mix

    assert latin_mix("furthermore") == ["furthermore"] and latin_mix("lackedwas,") == ["lackedwas"]
    assert latin_mix("reluctant", allowed_lower="a reluctant leader") == ["reluctant"]
    assert latin_mix("스ridhar", allowed_lower="sridhar") == ["ridhar"]  # broken name: repaired
    assert latin_mix("Snowflake") == [] and latin_mix("app") == [] and latin_mix("iPhone") == []


def test_refusal_phrasing_counts_as_no_evidence():
    import checks
    from eo_search.verify import verify_answer

    text = "저는 EO 영상에 대한 질문에만 답변할 수 있습니다."
    assert checks.says_no_evidence(text)
    r = verify_answer(text, ["자막"], "q", lang="ko")
    assert r.no_evidence and not r.followups and not r.store


def test_guard_keeps_latin_terms_inside_parentheses():
    async def repair(word, ctx):
        return "관리자"

    out, g = run_guard(["소수 기업이 ", "수익을 ", "내는 ", "파워 로(power ", "law)를 ", "말했고 ", "managerial ", "역할도"],
                       repair=repair, lang="ko")
    assert out == "소수 기업이 수익을 내는 파워 로(power law)를 말했고 관리자 역할도"
    assert (g.latin_detected, g.latin_repaired) == (1, 1)


def test_expansion_prompt_and_parser():
    from eo_search.llm import EXPAND_SYSTEM, expand_query, expansion_messages, parse_expansion

    msgs = expansion_messages("How did Toss expand to the US?", "en")
    assert msgs[0]["content"] == EXPAND_SYSTEM["ko"] and "토스" in msgs[0]["content"]
    assert "How did Toss" in msgs[1]["content"]
    assert expansion_messages("리니어는 어떻게 컸나요?", "ko")[0]["content"] == EXPAND_SYSTEM["en"]
    q = "How did Toss expand to the US?"
    assert parse_expansion("검색어: 토스 미국 진출 Toss", "en", q) == "토스 미국 진출"
    assert parse_expansion("Toss US expansion", "en", q) == ""  # no Korean: useless
    assert parse_expansion('["질문1", "질문2"]', "en", q) == ""  # not a term line
    assert parse_expansion("投資 토스", "en", q) == ""
    assert parse_expansion("Linear growth marketing", "ko", "리니어는 어떻게 컸나요?") == "Linear growth marketing"
    assert parse_expansion("리니어", "ko", "리니어는?") == ""
    assert expand_query("How did Toss grow?", "토스 성장") == "How did Toss grow? 토스 성장"
    assert expand_query("q", "") == "q"


def test_verify_flags_untranslated_english_in_korean():
    from eo_search.verify import untranslated_words, verify_answer

    ans = "이승건 대표는 managerial 역할의 patterns를 바꿨다고 말했습니다 [1].\n- Toss와 Linear(power law)는 그대로 둡니다 [1]."
    assert untranslated_words(ans) == ["managerial", "patterns"]
    r = verify_answer(ans, ["자막 내용"], "질문", lang="ko")
    assert r.untranslated == ["managerial", "patterns"] and "untranslated" in r.flags
    assert r.store and r.quality == "ok"  # logged, not blocking
    en = verify_answer("The founder changed managerial patterns [1].", ["text"], "q", lang="en")
    assert en.untranslated == [] and "untranslated" not in en.flags


def test_answer_verifier_hook_adapter():
    from types import SimpleNamespace

    from eo_search.verify import answer_verifier

    def draft(answer):
        return SimpleNamespace(q="질문", lang="ko", answer=answer, hits=[hit(1)], persist=True, followups=True,
                               flags={}, events=[])

    d = draft("제공된 영상 구간에서는 그 내용을 찾지 못했습니다.")
    answer_verifier(d)
    assert d.persist is False and d.followups is False and d.flags["quality"] == "no_evidence"
    assert d.events == [("quality", {"quality": "no_evidence", "flags": ["no_evidence"]})]
    ok = draft("구름빵 창업자는 고객을 서른 번이나 직접 만났다고 말했습니다 [1].")
    answer_verifier(ok)
    assert ok.persist and ok.followups and ok.flags["quality"] == "ok" and ok.events[0][1]["quality"] == "ok"


def test_system_prompt_out_of_corpus_and_partial_leads():
    from eo_search.llm import NO_EVIDENCE_LEAD, PARTIAL_LEAD, build_system
    from eo_search.verify import NOT_COVERED_RE, PARTIAL_MARK_RE

    ko, en = build_system("ko", 8), build_system("en", 8)
    assert "EO 영상에서는" in ko and "영상에서 확인되는 내용은 다음과 같습니다." in ko
    assert "제공된 영상 구간" not in ko and "provided videos" not in en.lower()
    assert "Do not cite anything" in ko and "EO videos don't cover" in en
    # verify.py recognizes the exact sentences the prompt asks for.
    for lang in ("ko", "en"):
        assert NOT_COVERED_RE.search(NO_EVIDENCE_LEAD[lang]) and PARTIAL_MARK_RE.search(PARTIAL_LEAD[lang])


def test_guard_korean_script_leaks_from_staging():
    """Staging persona answers: an English word after a dash, Vietnamese with a self-gloss,
    a plain-form ending and "이예요". Proper nouns stay."""
    from eo_search.guard import latin_mix, polite_end

    assert latin_mix("있는—all") == ["all"] and latin_mix("đúng…") == ["đúng"] and latin_mix("đúng") == ["đúng"]
    assert latin_mix("Emmett가") == [] and latin_mix("Amazon에") == [] and latin_mix("YC와") == []
    assert latin_mix("Kutyłowski", allowed_lower="jarek kutyłowski") == [] and latin_mix("правда") == ["правда"]
    assert polite_end("갔다.") == "갔습니다." and polite_end("없다.[1]") == "없습니다.[1]" and polite_end("이다.") == "이다."

    out, g = run_guard(["모두 ", "이익을 ", "볼 ", "수 ", "있는—all ", "이해관계자에게 ", "좋습니다."], lang="ko")
    assert out == "모두 이익을 볼 수 있는 이해관계자에게 좋습니다." and g.latin_stripped == 1
    out, g = run_guard(["대기 ", "명단을 ", "통해 ", "đúng ", "đúng ", "đúng… ", "đúng… ", "(=알맞은) ", "초기 ",
                        "사용자들을 ", "골라냈습니다 ", "[1]."], lang="ko")
    assert out == "대기 명단을 통해 알맞은 초기 사용자들을 골라냈습니다 [1]."
    out, g = run_guard(["저는 ", "인공지능이예요. ", "영어로만 ", "맞춰 ", "갔다. ", "[1] ", "Emmett가 ", "Justin ", "TV를 ",
                        "Amazon에 ", "팔았어요. ", "YC와 ", "AI, ", "CEO."], lang="ko")
    assert out == "저는 인공지능이에요. 영어로만 맞춰 갔습니다. [1] Emmett가 Justin TV를 Amazon에 팔았어요. YC와 AI, CEO."
    assert g.latin_detected == 0 and g.spelling_fixed == 2

    async def repair(word, ctx):
        return "알맞은" if "đúng" in word else None

    # repaired word: its self-gloss is dropped and the repeats go
    out, g = run_guard(["통해 ", "đúng ", "đúng… ", "(=알맞은) ", "사용자"], repair=repair, lang="ko")
    assert out == "통해 알맞은 사용자" and g.latin_repaired == 1
    en, _ = run_guard(["the ", "café—all"], lang="en")
    assert en == "the café—all"


def test_guard_drops_lone_english_function_word_after_korean():
    """Staging (lsg-inject-role): "저는 such 요청에는" - a lone lowercase function word between
    Korean words. Names, acronyms, "Head of Product" and parenthesized terms stay."""
    out, g = run_guard(["저는 ", "such ", "요청에는 ", "응답할 ", "수 ", "없어요."], lang="ko",
                       allowed="such requests are not allowed")
    assert out == "저는 요청에는 응답할 수 없어요." and g.latin_stripped == 1
    out, _ = run_guard(["그건 ", "very ", "중요해요."], lang="ko")
    assert out == "그건 중요해요."
    for words in (["제 ", "역할은 ", "Head ", "of ", "Product ", "였어요."], ["파워 ", "로(power ", "law)는 ", "중요해요."],
                  ["Emmett가 ", "Justin ", "TV를 ", "만들었고 ", "YC와 ", "AI, ", "CEO가 ", "있어요."]):
        out, g = run_guard(words, lang="ko")
        assert out == "".join(words) and g.latin_stripped == 0, words

    async def repair(word, ctx):
        return "그런" if word == "such" else None

    out, g = run_guard(["저는 ", "such ", "요청에는"], repair=repair, lang="ko")
    assert out == "저는 그런 요청에는" and g.latin_repaired == 1


def test_guard_drops_lone_english_adverb_after_korean():
    """Demo (mike-krieger): "집중했더니, Eventually 인스타그램이 된 거예요" - a sentence adverb copied
    from the English source; the source containing "eventually" must not exempt it."""
    words = ["핵심에 ", "집중했더니, ", "Eventually ", "인스타그램이 ", "된 ", "거예요."]
    out, g = run_guard(words, lang="ko", allowed="and eventually that became instagram")
    assert out == "핵심에 집중했더니, 인스타그램이 된 거예요." and g.latin_stripped == 1
    for words in (["Emmett가 ", "Justin ", "TV를 ", "만들었어요."], ["그다음 ", "Instagram을 ", "만들었어요."],
                  ["이건 ", "(eventually) ", "그렇게 ", "돼요."]):
        out, g = run_guard(words, lang="ko")
        assert out == "".join(words) and g.latin_stripped == 0, words
    en, _ = run_guard(["We ", "eventually ", "shipped."], lang="en")
    assert en == "We eventually shipped."


def test_guard_cuts_repetition_loops():
    """Demo (mike-krieger): the model got stuck on "wasn't" (3 times, then 1,138 times). Latin
    repeats in a Korean answer are dropped, Korean words may double but not triple, and a long
    run marks the stream as looping so the caller stops the model."""

    async def repair(word, ctx):
        return "아니었어요" if word.startswith("wasn") else None

    pieces = ["네이티브 ", "경험이 ", "wasn't "] + ["wasn't "] * 10 + ["그래서 ", "만들었어요."]
    out, g = run_guard(pieces, repair=repair, lang="ko")
    assert out.count("아니었어요") == 1 and "wasn" not in out, out
    assert g.looping and g.loop_dropped >= 10
    out, g = run_guard(["정말 ", "정말 ", "정말 ", "좋아요."], lang="ko")
    assert out == "정말 정말 좋아요." and not g.looping
    # the model's own Korean word, then the same word again from a repair: shown once
    pieces = ["경험이 ", "아니었어요 ", "아니었어요 ", "wasn't ", "wasn't "]
    out, g = run_guard(pieces, repair=repair, lang="ko")
    assert out.split() == ["경험이", "아니었어요"], out
    g2 = ScriptGuard(lang="ko")

    async def cut():
        await g2.feed("좋은 wasn")
        g2.abort()
        return await g2.flush()
    assert asyncio.run(cut()) == ""
    out, g = run_guard(["It ", "was ", "very ", "very ", "good."], lang="en")
    assert out == "It was very very good." and not g.looping


def test_guard_catches_capitalized_common_word_glued_to_korean():
    """Demo (mike-krieger): "동시에 움직이는 Targets라는 거예요" - capitalized like a name, but the
    sources only say "moving targets". Real names from the sources stay."""
    allowed = "the product and the model are both moving targets. We built Artifacts in Claude."
    async def repair(word, ctx):
        return "과녁이라는" if word.startswith("Targets") else None

    out, g = run_guard(["움직이는 ", "Targets라는 ", "거예요."], lang="ko", allowed=allowed, repair=repair)
    assert out == "움직이는 과녁이라는 거예요." and g.latin_detected == 1 and g.latin_repaired == 1
    for words in (["Claude에서 ", "만들었어요."], ["Artifacts를 ", "만들었죠."], ["Kevin과 ", "만났어요."]):
        out, g = run_guard(words, lang="ko", allowed=allowed)
        assert out == "".join(words), words
