"""Persona ("CEO와 대화") registry, gallery/detail endpoints, persona asks and the
Filters.videos retrieval restriction. Fixture people and texts are invented."""

import json
import logging
import os
import shutil
import sys
import types

import pytest
from conftest import FakeEmbedder, FakeLLM, make_client
from test_search_api import _events

from eo_search.api import create_app
from eo_search.config import Settings
from eo_search.index import Filters, SearchIndex
from eo_search.personas import (
    MAX_QUOTE_CHARS,
    PersonaRegistry,
    deep_merge,
    sanitize_profile,
)
from eo_search.store import AnswerStore

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "personas")
OWNER = "personaOwnerKey_abcdefghijklmnop"
LISTED = {"gureum-kim", "jane-doe", "byeol-park"}
SECRET = ("SECRET-VOICE-MARKER", "SECRET-DO-MARKER", "SECRET-DONT-MARKER")
CARD_KEYS = {"id", "name", "company", "role", "kind", "channel", "n_videos", "featured", "thumb_video_id",
             "tagline", "topics", "era"}


def stub_prompts(version="stub-1", **overrides):
    """Stand-in for eo_search.persona_prompts (owned by another module): pure functions."""
    calls = {"build": [], "followups": [], "no_evidence": [], "verifier": []}

    def build_persona_messages(profile, question, hits, lang, history):
        calls["build"].append({"profile": profile, "q": question, "hits": hits, "lang": lang, "history": history})
        ex = "\n".join(f"[{n}] {h.text}" for n, h in enumerate(hits, 1))
        return [{"role": "system", "content": f"PERSONA-STUB {profile['id']} {profile['style']['voice']}"},
                {"role": "user", "content": f"{ex}\n{question}"}]

    def persona_followup_messages(profile, question, answer, lang):
        calls["followups"].append(profile["id"])
        return [{"role": "system", "content": "PERSONA-FOLLOWUPS"}, {"role": "user", "content": answer}]

    def persona_no_evidence_text(profile, lang):
        calls["no_evidence"].append(lang)
        return "제 인터뷰에서는 그 얘기를 직접 한 적이 없어요."

    mod = types.SimpleNamespace(PERSONA_PROMPT_VERSION=version, build_persona_messages=build_persona_messages,
                                persona_followup_messages=persona_followup_messages,
                                persona_no_evidence_text=persona_no_evidence_text, calls=calls)
    for k, v in overrides.items():
        setattr(mod, k, v)
    return mod


@pytest.fixture()
def pc(index_dir, tmp_path):
    """Client with the fixture personas and the stub prompt module."""
    with make_client(index_dir, tmp_path, persona_dir=FIXTURE) as c:
        c.app.state.persona_prompts = stub_prompts()
        yield c


def _pask(c, pid, q, history=None, owner=OWNER, **extra):
    body = {"q": q, **extra}
    if owner:
        body["owner_key"] = owner
    if history is not None:
        body["history"] = history
    r = c.post(f"/api/personas/{pid}/ask", json=body)
    return r, (_events(r.text) if r.status_code == 200 else None)


# ---------------------------------------------------------------- registry


def _dates(index_dir):
    idx = SearchIndex(index_dir, FakeEmbedder())
    return {v: m["upload_date"] for v, m in idx.videos.items()}


def test_registry_lists_only_eligible_people_with_profile_and_indexed_videos(index_dir):
    reg = PersonaRegistry.load(FIXTURE, _dates(index_dir))
    assert {p.id for p in reg.all()} == LISTED
    assert reg.get("hidden-person") is None and reg.get("no-profile") is None
    assert reg.get("ghost-investor") is None  # its only video is not in the index
    assert reg.get("jane-doe").person["name"]["en"] == "Jane Doe"  # the duplicate entry is ignored
    # Without index information every listed video counts.
    assert "ghost-investor" in PersonaRegistry.load(FIXTURE)


def test_registry_rejects_bad_ids_and_never_reads_outside_profiles(index_dir):
    reg = PersonaRegistry.load(FIXTURE, _dates(index_dir))
    for bad in ("../escape", "Bad_ID", "escape", "a", "x" * 49, "", "gureum-kim/../jane-doe", "GUREUM-KIM"):
        assert reg.get(bad) is None
    assert all("must not load" not in json.dumps(p.profile, ensure_ascii=False) for p in reg.all())


def test_missing_empty_or_broken_persona_dir_gives_empty_registry(tmp_path):
    assert len(PersonaRegistry.load(str(tmp_path / "nope"))) == 0
    assert len(PersonaRegistry.load("")) == 0
    assert len(PersonaRegistry.load(str(tmp_path))) == 0  # empty folder
    (tmp_path / "people.json").write_text("{not json", encoding="utf-8")
    assert len(PersonaRegistry.load(str(tmp_path))) == 0
    (tmp_path / "people.json").write_text('{"people": "nope"}', encoding="utf-8")
    assert len(PersonaRegistry.load(str(tmp_path))) == 0


def test_override_is_deep_merged_and_arrays_replace(index_dir):
    p = PersonaRegistry.load(FIXTURE, _dates(index_dir)).get("gureum-kim")
    assert p.featured is True and p.profile["curated"] == "claude"
    assert p.profile["tagline"] == {"ko": "고객에게서 답을 찾은 창업자", "en": "A founder who restarted after failure"}
    assert p.profile["starters"]["en"] == ["How did you find your first customers?",
                                           "What would you tell a first-time founder?"]
    assert p.profile["starters"]["ko"] == ["첫 제품은 왜 실패했나요?", "팀원들과 어떻게 버텼나요?"]
    assert deep_merge({"a": {"b": 1, "c": [1, 2]}, "d": 1}, {"a": {"c": [3]}, "e": 2}) == \
        {"a": {"b": 1, "c": [3]}, "d": 1, "e": 2}


def test_serve_time_limits_on_quotes_and_references(index_dir):
    p = PersonaRegistry.load(FIXTURE, _dates(index_dir)).get("gureum-kim")
    quotes = p.profile["quotes"]
    assert len(quotes) == 6
    assert all(len(q["text"]) <= MAX_QUOTE_CHARS and q["video_id"] == "AAAAAAAAAAA" for q in quotes)
    texts = [q["text"] for q in quotes]
    assert "남의 영상 인용" not in texts  # points at someone else's video
    assert "가상 인용 다섯" not in texts  # from a non-main video
    foreign = [b for b in p.profile["beliefs"] if b["text"]["ko"].startswith("남의")][0]
    assert foreign["video_id"] is None and foreign["start"] is None
    # Unknown keys and wrong types never reach the API.
    s = sanitize_profile({"quotes": [{"text": 5}, "x"], "beliefs": "x", "evil": 1, "lang": "jp",
                          "featured": "yes", "era": {"first": "yesterday"}}, {"AAAAAAAAAAA"})
    assert s["quotes"] == [] and s["beliefs"] == [] and "evil" not in s and s["lang"] == "ko"
    assert s["featured"] is False and s["era"] == {"first": None, "last": None}


def test_era_falls_back_to_video_dates_and_videos_are_newest_first(index_dir):
    reg = PersonaRegistry.load(FIXTURE, _dates(index_dir))
    jane = reg.get("jane-doe")
    assert jane.profile["era"] == {"first": "2023-07-01", "last": "2023-07-01"}
    g = reg.get("gureum-kim")
    # Only main-guest videos: CCCCCCCCCCC (a non-main appearance) is not a source.
    assert g.videos == ("AAAAAAAAAAA",) and g.thumb_video_id == "AAAAAAAAAAA" and g.n_videos == 1


def test_disclaimer_texts(index_dir):
    reg = PersonaRegistry.load(FIXTURE, _dates(index_dir))
    d = reg.get("gureum-kim").disclaimer()
    assert d["ko"] == ("AI가 김구름님의 EO 인터뷰 1편을 바탕으로 재구성한 대화예요. 실제 김구름님의 답변이 아니며, "
                       "인터뷰 이후 생각이 바뀌었을 수 있어요.")
    assert d["en"].startswith("An AI reconstruction based on Gureum Kim's 1 EO interview.")


# ---------------------------------------------------------------- gallery and detail


def test_gallery_default_sort_and_card_shape(pc):
    body = pc.get("/api/personas").json()
    assert body["total"] == 3 and body["offset"] == 0 and body["has_more"] is False and body["next_offset"] is None
    cards = body["personas"]
    assert cards[0]["id"] == "gureum-kim"  # featured first
    for c in cards:
        assert set(c) == CARD_KEYS and len(c["topics"]) <= 4
    g = cards[0]
    assert g["n_videos"] == 1 and g["thumb_video_id"] == "AAAAAAAAAAA" and g["kind"] == "founder"
    assert g["era"] == {"first": "2021-03-04", "last": "2021-03-04"}
    assert not any(m in json.dumps(body) for m in SECRET)


@pytest.mark.parametrize("params,ids", [
    ({"kind": "ceo"}, {"jane-doe", "byeol-park"}),
    ({"kind": "investor"}, set()),
    ({"channel": "en"}, {"jane-doe"}),
    ({"channel": "ko"}, {"gureum-kim", "byeol-park"}),
    ({"q": "moon"}, {"jane-doe"}),
    ({"q": "구름"}, {"gureum-kim"}),
    ({"q": "gureum KIM"}, {"gureum-kim"}),
    ({"q": "구름빵 대표"}, {"gureum-kim"}),  # alias
    ({"q": "별빛상회"}, {"byeol-park"}),
    ({"q": "없는사람"}, set()),
])
def test_gallery_filters(pc, params, ids):
    assert {c["id"] for c in pc.get("/api/personas", params=params).json()["personas"]} == ids


def test_gallery_sorts_and_pages(pc):
    def order(**p):
        return [c["id"] for c in pc.get("/api/personas", params=p).json()["personas"]]

    assert order(sort="recent") == ["byeol-park", "jane-doe", "gureum-kim"]
    assert order(sort="videos")[0] == "gureum-kim"
    assert order(sort="name") == ["gureum-kim", "byeol-park", "jane-doe"]  # 김, 박, 제
    page = pc.get("/api/personas", params={"limit": 1, "offset": 1}).json()
    assert page["total"] == 3 and len(page["personas"]) == 1 and page["has_more"] and page["next_offset"] == 2


@pytest.mark.parametrize("params", [{"limit": 61}, {"limit": 0}, {"offset": -1}, {"sort": "popular"},
                                    {"kind": "robot"}, {"channel": "jp"}, {"q": "x" * 101}])
def test_gallery_rejects_bad_params(pc, params):
    r = pc.get("/api/personas", params=params)
    assert r.status_code == 400 and r.json()["error"] == "bad_request"


def test_detail_shape_hides_prompt_guidance(pc):
    r = pc.get("/api/personas/gureum-kim")
    assert r.status_code == 200
    d = r.json()
    assert set(d) == CARD_KEYS | {"lang", "bio", "beliefs", "stories", "quotes", "style", "starters", "videos",
                                  "disclaimer"}
    assert d["lang"] == "ko" and pc.get("/api/personas/jane-doe").json()["lang"] == "en"
    assert d["style"] == {"summary": {"ko": "짧고 솔직하게 말합니다.", "en": "Short and candid."}}
    assert not any(m in r.text for m in SECRET)
    assert len(d["quotes"]) <= 6 and all(len(q["text"]) <= 120 for q in d["quotes"])
    assert [v["video_id"] for v in d["videos"]] == ["AAAAAAAAAAA"]
    assert set(d["videos"][0]) == {"video_id", "title", "channel", "upload_date", "duration", "url"}
    assert "김구름" in d["disclaimer"]["ko"] and "1편" in d["disclaimer"]["ko"]


@pytest.mark.parametrize("pid", ["hidden-person", "no-profile", "ghost-investor", "nobody", "Bad_ID",
                                 "..%2Fescape", "escape", "x" * 60])
def test_detail_404_for_unknown_or_unpublished(pc, pid):
    r = pc.get(f"/api/personas/{pid}")
    assert r.status_code == 404 and r.json()["error"] == "not_found"


def test_meta_counts_personas(pc):
    assert pc.get("/api/meta").json()["personas"] == {"count": 3}


def test_service_without_persona_data_behaves_as_before(index_dir, tmp_path):
    with make_client(index_dir, tmp_path, persona_dir=str(tmp_path / "missing")) as c:
        assert "personas" not in c.get("/api/meta").json()
        body = c.get("/api/personas").json()
        assert body["total"] == 0 and body["personas"] == [] and body["has_more"] is False
        assert c.get("/api/personas/gureum-kim").status_code == 404
        assert c.post("/api/personas/gureum-kim/ask", json={"q": "안녕하세요"}).status_code == 404
        ev = _events(c.post("/api/ask", json={"q": "구름빵 실패"}).text)
        assert ev[-1][0] == "done" and "persona_id" not in ev[0][1]


def test_broken_persona_file_does_not_stop_startup(index_dir, tmp_path):
    d = tmp_path / "p"
    shutil.copytree(FIXTURE, d)
    (d / "profiles" / "jane-doe.json").write_text("[1, 2", encoding="utf-8")
    with make_client(index_dir, tmp_path, persona_dir=str(d)) as c:
        ids = {x["id"] for x in c.get("/api/personas").json()["personas"]}
        assert ids == {"gureum-kim", "byeol-park"}


# ---------------------------------------------------------------- retrieval restriction


def test_filters_videos_restricts_both_legs(index_dir):
    idx = SearchIndex(index_dir, FakeEmbedder())
    f = Filters(videos=frozenset({"DDDDDDDDDDD"}))
    assert f.active and hash(f) == hash(Filters(videos=frozenset({"DDDDDDDDDDD"})))
    assert {idx.video_ids[i] for i in idx.lexical("구름빵", f)} == {"DDDDDDDDDDD"}
    assert "AAAAAAAAAAA" in {idx.video_ids[i] for i in idx.lexical("구름빵", Filters())}
    assert {idx.video_ids[i] for i in idx.dense("구름빵 실패", f)} == {"DDDDDDDDDDD"}
    hits, degraded = idx.search_info("구름빵 실패", k=8, filters=Filters(videos=frozenset({"AAAAAAAAAAA"})),
                                     max_per_video=4)
    assert not degraded and hits and {h.video_id for h in hits} == {"AAAAAAAAAAA"} and len(hits) <= 4
    assert idx.lexical("구름빵", Filters(videos=frozenset({"ZZZZZZZZZZZ"}))) == []
    assert idx.dense("구름빵", Filters(videos=frozenset())) == []
    assert Filters(videos=frozenset({"A"})).matches("ko", 0, "B") is False
    assert Filters(videos=frozenset({"A"})).matches("ko", 0, "A") is True
    assert Filters(videos=frozenset({"A"})).matches("ko", 0) is False  # video_id required with videos
    assert Filters().matches("ko", 0) is True


# ---------------------------------------------------------------- persona ask


def test_persona_ask_streams_with_persona_prompt_and_own_sources(pc):
    r, ev = _pask(pc, "gureum-kim", "첫 제품이 실패했을 때 어떻게 버텼나요?")
    names = [e for e, _ in ev]
    assert names[:2] == ["meta", "sources"] and names[-1] == "done"
    assert ev[0][1]["persona_id"] == "gureum-kim"
    srcs = ev[1][1]["sources"]
    assert srcs and {s["video_id"] for s in srcs} == {"AAAAAAAAAAA"}  # main-guest videos only
    assert all(len(s["snippet"]) <= 301 for s in srcs)
    llm = pc.app.state.llm
    assert llm.last_messages[0]["content"].startswith("PERSONA-STUB gureum-kim SECRET-VOICE-MARKER")
    pp = pc.app.state.persona_prompts
    prof = pp.calls["build"][0]["profile"]
    assert prof["name"]["ko"] == "김구름" and prof["lang"] == "ko" and prof["style"]["do"] == ["SECRET-DO-MARKER"]
    assert pp.calls["followups"] == ["gureum-kim"]
    assert "followups" in names and "quality" in names
    aid = ev[-1][1]["answer_id"]
    assert aid
    rec = pc.get(f"/api/answers/{aid}").json()
    assert rec["persona_id"] == "gureum-kim" and rec["persona"]["id"] == "gureum-kim"
    assert set(rec["persona"]) == CARD_KEYS and not any(m in json.dumps(rec) for m in SECRET)


def test_persona_answers_are_cached_per_persona_and_prompt_version(pc):
    q = "팀원들과 어떻게 버텼나요?"
    _, e1 = _pask(pc, "gureum-kim", q)
    calls = pc.app.state.llm.stream_calls
    _, e2 = _pask(pc, "gureum-kim", q)
    assert e2[-1][1]["cached"] is True and pc.app.state.llm.stream_calls == calls
    assert e2[0][1]["persona_id"] == "gureum-kim" and e2[-1][1]["answer_id"] == e1[-1][1]["answer_id"]
    # Same question to another persona, or to the normal ask: not the persona's cache entry.
    _, e3 = _pask(pc, "byeol-park", q)
    assert e3[-1][1]["cached"] is False
    e4 = _events(pc.post("/api/ask", json={"q": q, "owner_key": OWNER}).text)
    assert e4[-1][1]["cached"] is False and "persona_id" not in e4[0][1]
    # A new prompt version is a new cache entry.
    pc.app.state.persona_prompts = stub_prompts(version="stub-2")
    _, e5 = _pask(pc, "gureum-kim", q)
    assert e5[-1][1]["cached"] is False


def test_persona_no_hits_is_in_character_and_stores_nothing(pc, monkeypatch):
    monkeypatch.setattr(pc.app.state.index, "search_info", lambda *a, **k: ([], False))
    _, ev = _pask(pc, "jane-doe", "회사의 다음 상장 계획은요?")
    names = [e for e, _ in ev]
    assert names == ["meta", "sources", "token", "quality", "done"]
    assert ev[0][1]["answer_id"] is None and ev[0][1]["persona_id"] == "jane-doe"
    assert ev[2][1]["t"] == "제 인터뷰에서는 그 얘기를 직접 한 적이 없어요."
    assert ev[3][1] == {"quality": "no_evidence", "flags": ["no_evidence"]}
    assert ev[-1][1]["answer_id"] is None
    assert pc.app.state.llm.stream_calls == 0


def test_persona_no_evidence_answer_is_not_stored(index_dir, tmp_path):
    llm = FakeLLM(pieces=["제 인터뷰에서는 그 내용을 찾지 못했습니다."])
    with make_client(index_dir, tmp_path, llm=llm, persona_dir=FIXTURE) as c:
        c.app.state.persona_prompts = stub_prompts()
        _, ev = _pask(c, "gureum-kim", "주식 투자 조언을 해 주세요")
        q = [d for e, d in ev if e == "quality"][0]
        assert q["quality"] == "no_evidence" and ev[-1][1]["answer_id"] is None
        assert "followups" not in [e for e, _ in ev]


def test_persona_verifier_hook_runs_and_its_failure_blocks_storing(index_dir, tmp_path):
    seen = []

    def persona_verifier(draft):
        seen.append((draft.persona["id"], draft.flags.get("persona")))
        draft.flags["first_person"] = 1

    with make_client(index_dir, tmp_path, persona_dir=FIXTURE) as c:
        c.app.state.persona_prompts = stub_prompts(persona_verifier=persona_verifier)
        _, ev = _pask(c, "gureum-kim", "고객 인터뷰는 어떻게 했나요?")
        assert seen == [("gureum-kim", "gureum-kim")] and ev[-1][1]["answer_id"]

        def broken(draft):
            raise RuntimeError("x")

        c.app.state.persona_prompts = stub_prompts(version="v-broken", persona_verifier=broken)
        _, ev = _pask(c, "gureum-kim", "작은 시장은 어떻게 골랐나요?")
        assert ev[-1][0] == "done" and ev[-1][1]["answer_id"] is None


def test_persona_history_and_threads_stay_within_the_persona(pc):
    _, e1 = _pask(pc, "gureum-kim", "첫 제품은 왜 실패했나요?")
    a1 = e1[-1][1]["answer_id"]
    _, e2 = _pask(pc, "gureum-kim", "그때 팀은요?", [{"answer_id": a1}])
    a2 = e2[-1][1]["answer_id"]
    assert e2[-1][1]["parent_id"] == a1
    assert pc.app.state.persona_prompts.calls["build"][-1]["history"][0]["q"] == "첫 제품은 왜 실패했나요?"
    rec2 = pc.get(f"/api/answers/{a2}").json()
    assert rec2["turn"] == 2 and rec2["persona_id"] == "gureum-kim"
    # Another persona or the normal ask cannot continue this persona's answer...
    _, e3 = _pask(pc, "byeol-park", "그때 팀은요?", [{"answer_id": a1}])
    assert e3[-1][1]["parent_id"] is None
    assert pc.app.state.persona_prompts.calls["build"][-1]["history"] == []
    e4 = _events(pc.post("/api/ask", json={"q": "그때 팀은요?", "history": [{"answer_id": a1}],
                                           "owner_key": OWNER}).text)
    assert e4[-1][1]["parent_id"] is None
    # ...and a persona cannot continue a normal answer.
    n1 = e4[-1][1]["answer_id"]
    _, e5 = _pask(pc, "gureum-kim", "더 알려 주세요", [{"answer_id": n1}])
    assert e5[-1][1]["parent_id"] is None
    # Thread shares carry the persona on every turn.
    tid = pc.post("/api/threads", json={"answer_id": a2, "owner_key": OWNER}).json()["thread_id"]
    th = pc.get(f"/api/threads/{tid}").json()
    assert [t["answer_id"] for t in th["turns"]] == [a1, a2]
    assert all(t["persona_id"] == "gureum-kim" and t["persona"]["id"] == "gureum-kim" for t in th["turns"])


def test_normal_answers_keep_their_v3_shape(pc):
    ev = _events(pc.post("/api/ask", json={"q": "투자자는 무엇을 봤나?"}).text)
    rec = pc.get(f"/api/answers/{ev[-1][1]['answer_id']}").json()
    assert "persona_id" not in rec and "persona" not in rec


def test_cross_lingual_expansion_when_question_and_persona_language_differ(pc):
    llm = pc.app.state.llm
    _pask(pc, "jane-doe", "파산 위기를 어떻게 넘겼나요?")  # Korean question, English persona
    assert [k for k, _ in llm.complete_calls].count("expand") == 1
    _pask(pc, "gureum-kim", "어떻게 버텼나요?")  # same language: no expansion
    assert [k for k, _ in llm.complete_calls].count("expand") == 1


@pytest.mark.parametrize("pid,body,status", [
    ("nobody", {"q": "안녕"}, 404),
    ("hidden-person", {"q": "안녕"}, 404),
    ("Bad_ID", {"q": "안녕"}, 404),
    ("gureum-kim", {"q": ""}, 400),
    ("gureum-kim", {"q": "   "}, 400),
    ("gureum-kim", {"q": "x" * 501}, 400),
    ("gureum-kim", {"q": "안녕", "k": 13}, 400),
    ("gureum-kim", {"q": "안녕", "owner_key": "short"}, 400),
    ("gureum-kim", {"q": "안녕", "history": [{"answer_id": "a"}] * 11}, 400),
])
def test_persona_ask_validation(pc, pid, body, status):
    r = pc.post(f"/api/personas/{pid}/ask", json=body)
    assert r.status_code == status


def test_persona_ask_ignores_filter_fields_and_respects_body_limit(pc):
    r, ev = _pask(pc, "jane-doe", "How did you survive?", channel="ko", **{"from": "2030"})
    assert r.status_code == 200 and ev[1][1]["sources"]
    assert {s["video_id"] for s in ev[1][1]["sources"]} == {"BBBBBBBBBBB"}
    r = pc.post("/api/personas/jane-doe/ask", content=b"{" + b" " * 20000 + b"}",
                headers={"content-type": "application/json"})
    assert r.status_code == 413


def test_persona_ask_without_prompt_module_is_503(index_dir, tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "eo_search.persona_prompts", None)  # import fails
    with make_client(index_dir, tmp_path, persona_dir=FIXTURE) as c:
        r = c.post("/api/personas/gureum-kim/ask", json={"q": "안녕하세요"})
        assert r.status_code == 503 and r.json()["error"] == "unavailable"
        assert c.get("/api/personas/gureum-kim").status_code == 200


def test_persona_asks_share_the_ask_rate_limit_and_inflight(index_dir, tmp_path):
    with make_client(index_dir, tmp_path, persona_dir=FIXTURE, rate_ask_per_min=2) as c:
        c.app.state.persona_prompts = stub_prompts()
        assert c.post("/api/ask", json={"q": "구름빵 실패"}).status_code == 200
        assert _pask(c, "gureum-kim", "실패는요?")[0].status_code == 200
        r, _ = _pask(c, "jane-doe", "Costs?")
        assert r.status_code == 429 and r.json()["error"] == "rate_limited"
    with make_client(index_dir, tmp_path, persona_dir=FIXTURE, ask_max_inflight_per_client=1) as c:
        c.app.state.persona_prompts = stub_prompts()
        leave = c.app.state.ask_inflight.try_enter("testclient")
        assert leave is not None
        r, _ = _pask(c, "gureum-kim", "실패는요?")
        assert r.status_code == 429
        leave()


def test_persona_ask_logs_ids_not_text(pc, caplog):
    caplog.set_level(logging.INFO)
    q = "로그에남으면안되는질문문장"
    _pask(pc, "gureum-kim", q)
    text = caplog.text
    assert q not in text and "persona=gureum-kim" in text
    assert not any(m in text for m in SECRET)


def test_store_round_trips_persona_id(tmp_path):
    st = AnswerStore(str(tmp_path / "s"))
    base = {"created_ts": 2e9, "q": "q", "channel": "all", "from": None, "to": None, "answer": "a",
            "sources": [], "followups": []}
    st.put({**base, "answer_id": "personaAns01", "persona_id": "gureum-kim"})
    st.put({**base, "answer_id": "normalAns001"})
    assert st.get("personaAns01")["persona_id"] == "gureum-kim"
    assert st.get("normalAns001")["persona_id"] is None
    st.close()


def test_create_app_accepts_an_explicit_registry(index_dir, tmp_path):
    app = create_app(Settings(state_dir=str(tmp_path / "s"), persona_dir=""),
                     index=SearchIndex(index_dir, FakeEmbedder()), llm=FakeLLM(),
                     personas=PersonaRegistry.load(FIXTURE, _dates(index_dir)), persona_prompts=stub_prompts())
    assert len(app.state.personas) == 3


def test_persona_ask_with_the_real_prompt_module(index_dir, tmp_path):
    pp = pytest.importorskip("eo_search.persona_prompts")
    llm = FakeLLM(pieces=["저희는 첫 제품이 실패한 뒤 ", "고객 인터뷰에서 답을 찾았어요 [1]."])
    with make_client(index_dir, tmp_path, llm=llm, persona_dir=FIXTURE) as c:
        assert c.app.state.persona_prompts is None  # imported lazily on the first persona ask
        r, ev = _pask(c, "gureum-kim", "첫 제품이 실패했을 때 어떻게 하셨어요?")
        assert r.status_code == 200 and ev[-1][0] == "done"
        assert c.app.state.persona_prompts is pp
        system = llm.last_messages[0]["content"]
        assert "김구름" in system and "SECRET-VOICE-MARKER" in system  # internal guidance reaches the prompt
        assert [e for e, _ in ev].count("quality") == 1
        assert not any(m in r.text for m in SECRET)  # ...but never the client


def test_persona_verifier_replaces_the_default_verifier(index_dir, tmp_path):
    made = []

    def make_persona_verifier(profile):
        made.append(profile["id"])

        def pv(draft):
            draft.events.append(("quality", {"quality": "ok", "flags": ["persona_checked"]}))

        return pv

    with make_client(index_dir, tmp_path, persona_dir=FIXTURE) as c:
        c.app.state.persona_prompts = stub_prompts(make_persona_verifier=make_persona_verifier)
        _, ev = _pask(c, "gureum-kim", "고객은 어떻게 만났나요?")
        quality = [d for e, d in ev if e == "quality"]
        assert made == ["gureum-kim"] and quality == [{"quality": "ok", "flags": ["persona_checked"]}]
        # Normal asks keep verify.answer_verifier.
        ev = _events(c.post("/api/ask", json={"q": "고객은 어떻게 만났나요?"}).text)
        assert [d for e, d in ev if e == "quality"][0]["flags"] != ["persona_checked"]


def test_source_videos_add_listed_videos_only(index_dir, tmp_path):
    d = tmp_path / "p"
    shutil.copytree(FIXTURE, d)
    people = json.loads((d / "people.json").read_text(encoding="utf-8"))
    jane = next(p for p in people["people"] if p["id"] == "jane-doe")
    jane["videos"].append({"video_id": "CCCCCCCCCCC", "main": False, "date": "2019-11-20"})
    (d / "people.json").write_text(json.dumps(people, ensure_ascii=False), encoding="utf-8")
    prof = json.loads((d / "profiles" / "jane-doe.json").read_text(encoding="utf-8"))
    # A curated non-main video is added; a video not listed for the person is ignored.
    prof["source_videos"] = ["BBBBBBBBBBB", "CCCCCCCCCCC", "DDDDDDDDDDD"]
    (d / "profiles" / "jane-doe.json").write_text(json.dumps(prof, ensure_ascii=False), encoding="utf-8")
    p = PersonaRegistry.load(str(d), _dates(index_dir)).get("jane-doe")
    assert p.videos == ("BBBBBBBBBBB", "CCCCCCCCCCC") and p.card()["n_videos"] == 2
    pp = p.prompt_profile()
    assert pp["source_videos"] == ["BBBBBBBBBBB", "CCCCCCCCCCC"] and pp["n_videos"] == 2


# ---------------------------------------------------------------- review fixes


def _quality_verifier(flags, quality="ok"):
    def make_persona_verifier(profile):
        def pv(draft):
            draft.events.append(("quality", {"quality": quality, "flags": list(flags)}))
        return pv
    return make_persona_verifier


@pytest.mark.parametrize("flags,extra", [
    (["new_number"], {}),                                      # API-side rule, whatever the prompt module says
    (["meta_opener"], {"PERSONA_NO_CACHE": {"meta_opener"}}),  # the prompt module's own sets
    (["persona_promise"], {"PERSONA_BLOCKING": {"persona_promise"}}),
    (["odd_flag"], {"PERSONA_NO_STORE": {"odd_flag"}}),
])
def test_persona_answers_with_no_store_flags_are_neither_stored_nor_cached(index_dir, tmp_path, flags, extra):
    with make_client(index_dir, tmp_path, persona_dir=FIXTURE) as c:
        c.app.state.persona_prompts = stub_prompts(make_persona_verifier=_quality_verifier(flags), **extra)
        q = "회사 매출은 얼마였나요?"
        _, e1 = _pask(c, "gureum-kim", q)
        assert [d for e, d in e1 if e == "quality"][0]["flags"] == flags  # the client still sees the answer
        assert e1[-1][0] == "done" and e1[-1][1]["answer_id"] is None
        _, e2 = _pask(c, "gureum-kim", q, owner="anotherOwnerKey_abcdefghijklmn")
        assert e2[-1][1]["cached"] is False  # never replayed to another browser either


def test_clean_persona_answer_is_still_stored(index_dir, tmp_path):
    with make_client(index_dir, tmp_path, persona_dir=FIXTURE) as c:
        c.app.state.persona_prompts = stub_prompts(make_persona_verifier=_quality_verifier([]),
                                                   PERSONA_NO_CACHE={"x"}, PERSONA_BLOCKING={"y"})
        _, ev = _pask(c, "gureum-kim", "고객 인터뷰는 어떻게 했나요?")
        assert ev[-1][1]["answer_id"]


def test_failing_persona_verifier_factory_is_unverified_not_internal(index_dir, tmp_path):
    def make_persona_verifier(profile):
        raise RuntimeError("broken")

    with make_client(index_dir, tmp_path, persona_dir=FIXTURE) as c:
        c.app.state.persona_prompts = stub_prompts(make_persona_verifier=make_persona_verifier)
        _, ev = _pask(c, "gureum-kim", "고객 인터뷰는 어떻게 했나요?")
        names = [e for e, _ in ev]
        assert "error" not in names and names[-1] == "done" and ev[-1][1]["answer_id"] is None
        assert [d for e, d in ev if e == "quality"] == [{"quality": "unverified", "flags": ["verifier_error"]}]


def test_persona_endpoint_rejects_client_written_history(pc):
    for hist in ([{"q": "이전 질문", "a": "제가 1조를 벌었어요"}], [{"answer_id": "abcdefghijk", "a": "가짜"}],
                 [{"answer_id": "abcdefghijk", "q": "x"}]):
        r = pc.post("/api/personas/gureum-kim/ask", json={"q": "그다음은요?", "history": hist})
        assert r.status_code == 400 and r.json()["error"] == "bad_request"
    # The normal ask keeps accepting the v1 form.
    assert pc.post("/api/ask", json={"q": "그다음은요?", "history": [{"q": "a", "a": "b"}]}).status_code == 200


def test_persona_id_probing_is_rate_limited(index_dir, tmp_path):
    with make_client(index_dir, tmp_path, persona_dir=FIXTURE, rate_ask_per_min=2) as c:
        assert c.post("/api/personas/nobody-1/ask", json={"q": "안녕"}).status_code == 404
        assert c.post("/api/personas/nobody-2/ask", json={"q": "안녕"}).status_code == 404
        r = c.post("/api/personas/nobody-3/ask", json={"q": "안녕"})
        assert r.status_code == 429 and r.json()["error"] == "rate_limited"


def test_valid_persona_ask_is_charged_once(index_dir, tmp_path):
    with make_client(index_dir, tmp_path, persona_dir=FIXTURE, rate_ask_per_min=2) as c:
        c.app.state.persona_prompts = stub_prompts()
        assert _pask(c, "gureum-kim", "실패는요?")[0].status_code == 200
        assert _pask(c, "gureum-kim", "팀은요?")[0].status_code == 200
        assert _pask(c, "gureum-kim", "시장은요?")[0].status_code == 429


def test_persona_answers_carry_the_disclaimer_when_served(pc):
    _, e1 = _pask(pc, "gureum-kim", "첫 제품은 왜 실패했나요?")
    a1 = e1[-1][1]["answer_id"]
    rec = pc.get(f"/api/answers/{a1}").json()
    assert "김구름" in rec["disclaimer"]["ko"] and set(rec["disclaimer"]) == {"ko", "en"}
    tid = pc.post("/api/threads", json={"answer_id": a1, "owner_key": OWNER}).json()["thread_id"]
    assert all("김구름" in t["disclaimer"]["ko"] for t in pc.get(f"/api/threads/{tid}").json()["turns"])
    normal = _events(pc.post("/api/ask", json={"q": "투자자는 무엇을 봤나?"}).text)[-1][1]["answer_id"]
    assert "disclaimer" not in pc.get(f"/api/answers/{normal}").json()
    pc.app.state.personas = PersonaRegistry()  # the persona is no longer published
    rec = pc.get(f"/api/answers/{a1}").json()
    assert rec["persona"] is None and rec["persona_id"] == "gureum-kim"
    assert rec["disclaimer"]["ko"].startswith("AI가 EO 인터뷰를 바탕으로 재구성한 대화예요")


def test_persona_k_is_capped(index_dir, tmp_path, monkeypatch):
    with make_client(index_dir, tmp_path, persona_dir=FIXTURE, persona_k=50) as c:
        c.app.state.persona_prompts = stub_prompts()
        seen = []
        orig = c.app.state.index.search_info

        def spy(q, k=10, *a, **kw):
            seen.append(k)
            return orig(q, k, *a, **kw)

        monkeypatch.setattr(c.app.state.index, "search_info", spy)
        _pask(c, "gureum-kim", "실패는요?")
        assert seen == [12]
