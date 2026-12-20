"""Trends and the people map (v5). All text is invented."""

import json
import shutil

import pytest
from conftest import FakeEmbedder, _video, make_client

from eo_search.index import SearchIndex, write_index
from eo_search.parse import chunk_video
from eo_search.viz import TERMS_BY_ID, PeopleMap, Trends, period_of

FIXTURE = "tests/fixtures/personas"


def _vids():
    # Eight videos per half-year from 2020-H1 so no period is dropped as thin; two in 2019-H2 (dropped).
    out = []
    n = 0
    for date, texts, ch in [
        ("2019-08-01", ["코로나 이전 이야기입니다."], "EO Korea"),
        ("2019-09-01", ["평범한 이야기입니다."], "EO Korea"),
    ]:
        out.append(_video(f"V{n:010d}", ch, f"영상 {n}", texts, date=date))
        n += 1
    plan = {
        "2020-03-01": ["코로나 때문에 매출이 줄었습니다.", "팬데믹이 끝나길 기다렸습니다."],
        "2021-02-01": ["메타버스가 다음 시장이라고 봤습니다."],
        "2024-04-01": ["AI 에이전트가 일을 대신합니다.", "인공지능 이야기를 더 했습니다."],
        "2024-05-01": ["We said the AI wave is real.", "Agentic tools changed sales."],
    }
    for date, texts in plan.items():
        out.append(_video(f"V{n:010d}", "EO" if texts[0].startswith("We") else "EO Korea", f"영상 {n}", texts, date=date))
        n += 1
    # Fillers so every half-year from 2020-H1 to 2024-H1 has >= 8 videos.
    for y in range(2020, 2025):
        for m in ("02", "08"):
            if y == 2024 and m == "08":
                continue
            for _ in range(8):
                out.append(_video(f"V{n:010d}", "EO Korea", f"영상 {n}", ["said nothing special here."], date=f"{y}-{m}-10"))
                n += 1
    return out


@pytest.fixture(scope="module")
def viz_index_dir(tmp_path_factory):
    d = str(tmp_path_factory.mktemp("vizindex"))
    videos = _vids()
    chunks = [c for v in videos for c in chunk_video(v)]
    titles = {v.video_id: v.title for v in videos}
    emb = FakeEmbedder().encode([c.embed_text(titles[c.video_id]) for c in chunks])
    write_index(d, videos, chunks, emb, {"embed_model": "fake"}, log=lambda m: None)
    return d


def test_period_of():
    assert period_of("2024-06-30") == "2024-H1"
    assert period_of("2024-07-01") == "2024-H2"
    assert period_of("") is None


def test_ai_pattern_is_bounded():
    rx = TERMS_BY_ID["ai"].rx
    assert rx.search("AI 에이전트")
    assert rx.search("We said the AI wave")
    assert not rx.search("We said it plainly")  # "said" is not "AI"
    assert not rx.search("aim high")


def test_trends_count_videos_per_half_year(viz_index_dir):
    tr = Trends.build(SearchIndex(viz_index_dir, FakeEmbedder()))
    assert tr.periods[0] == "2020-H1"  # thin 2019-H2 left out
    assert tr.periods[-1] == "2024-H1"
    s = tr.series("all")
    by = {t["id"]: t for t in s["terms"]}
    i20, i24 = tr.periods.index("2020-H1"), tr.periods.index("2024-H1")
    assert by["covid"]["videos"][i20] == 1  # one video, two matching chunks
    assert by["ai"]["videos"][i24] == 2
    assert by["agents"]["videos"][i24] == 2
    assert by["ai"]["videos"][i20] == 0
    assert sum(by["metaverse"]["videos"]) == 1
    assert s["periods"][i20]["videos"] == 9
    en = {t["id"]: t for t in tr.series("en")["terms"]}
    assert en["ai"]["videos"][i24] == 1


def test_trend_moments_one_per_video_with_snippet(viz_index_dir):
    idx = SearchIndex(viz_index_dir, FakeEmbedder())
    tr = Trends.build(idx)
    total, res = tr.moments(idx, "ai", "2024-H1")
    assert total == 2 and len(res) == 2
    assert {r["video_id"] for r in res} == {"V0000000004", "V0000000005"}
    assert all(len(r["snippet"]) <= 302 and r["url"].startswith("https://www.youtube.com/watch?v=") for r in res)


def test_trends_api(viz_index_dir, tmp_path):
    with make_client(viz_index_dir, tmp_path) as c:
        r = c.get("/api/viz/trends")
        assert r.status_code == 200
        body = r.json()
        assert body["basis"] == "videos" and body["default"]
        assert len(body["periods"]) == len(body["terms"][0]["videos"])
        r = c.get("/api/viz/trends/covid/moments", params={"period": "2020-H1"})
        assert r.status_code == 200 and r.json()["total"] == 1
        for bad in ({"period": "2020"}, {"period": "1990-H1"}, {"period": "2020-H1", "limit": 99},
                    {"period": "2020-H1", "channel": "jp"}):
            assert c.get("/api/viz/trends/covid/moments", params=bad).status_code == 400
        assert c.get("/api/viz/trends/nope/moments", params={"period": "2020-H1"}).status_code == 400
        assert c.get("/api/viz/trends", params={"channel": "x"}).status_code == 400
        assert c.get("/api/meta").json()["viz"] == {"trends": True, "map": False, "heat": True, "debates": False, "journeys": False, "network": False}
        r = c.get("/api/viz/heat", params={"q": "코로나", "v": "V0000000002,V0000000006"})
        assert r.status_code == 200 and set(r.json()["videos"]) == {"V0000000002", "V0000000006"}
        many = ",".join(f"V{i:010d}" for i in range(13))
        for bad in ({"q": "", "v": "V0000000002"}, {"q": "x", "v": ""}, {"q": "x", "v": many},
                    {"q": "x", "v": "V0000000002,V0000000002"}, {"q": "x", "v": "bad id!"}):
            assert c.get("/api/viz/heat", params=bad).status_code == 400


def _map_dir(tmp_path, points, clusters):
    d = tmp_path / "personas"
    shutil.copytree(FIXTURE, d)
    (d / "map.json").write_text(json.dumps({"built_at": "2026-12-20T00:00:00Z", "points": points, "clusters": clusters}))
    return str(d)


def test_map_joins_live_personas_and_scales(index_dir, tmp_path):
    pts = [{"id": "gureum-kim", "x": 10, "y": 0, "c": 0}, {"id": "byeol-park", "x": 0, "y": 5, "c": 0},
           {"id": "jane-doe", "x": 5, "y": 5, "c": 0}, {"id": "hidden-person", "x": 99, "y": 99, "c": 0},
           {"id": "../etc", "x": 1, "y": 1}, {"id": "nan-guy", "x": "nan", "y": 1}]
    d = _map_dir(tmp_path, pts, [{"id": 0, "label": {"ko": "커머스", "en": "Commerce"}, "terms": ["커머스"]},
                                 {"id": 1, "label": {"ko": "빈 섬"}}])
    with make_client(index_dir, tmp_path, persona_dir=d) as c:
        assert c.get("/api/meta").json()["viz"]["map"] is True
        body = c.get("/api/viz/map").json()
        ids = {p["id"] for p in body["points"]}
        assert ids == {"gureum-kim", "byeol-park", "jane-doe"}  # unpublished and bad ids dropped
        assert all(0 <= p["x"] <= 1 and 0 <= p["y"] <= 1 for p in body["points"])
        assert [cl["id"] for cl in body["clusters"]] == [0]  # a cluster with < 3 live people gets no label
        assert body["clusters"][0]["n"] == 3
        assert "voice" not in json.dumps(body)  # cards only, never prompt guidance


def test_map_missing_or_broken_is_404(index_dir, tmp_path):
    with make_client(index_dir, tmp_path, persona_dir=FIXTURE) as c:
        assert c.get("/api/viz/map").status_code == 404
        assert c.get("/api/meta").json()["viz"]["map"] is False
    d = tmp_path / "p2"
    shutil.copytree(FIXTURE, d)
    (d / "map.json").write_text("{not json")
    assert PeopleMap.load(str(d)) is None


def test_snippet_centres_on_the_keyword():
    from eo_search.viz import snippet_around
    text = " ".join(["앞부분"] * 200) + " 메타버스가 다음 시장 " + " ".join(["뒷부분"] * 200)
    out = snippet_around(text, TERMS_BY_ID["metaverse"].rx)
    assert "메타버스" in out and out.startswith("…") and out.endswith("…") and len(out) <= 302
    assert snippet_around("짧은 글 메타버스", TERMS_BY_ID["metaverse"].rx) == "짧은 글 메타버스"


def test_needles_are_required_literals():
    from eo_search.viz import TERMS
    by = {t.id: t.needles for t in TERMS}
    assert "nft" in by["crypto"] and "nfts" not in by["crypto"]
    assert "agent" in by["agents"] or "ai agent" in by["agents"] or "에이전트" in by["agents"]
    assert not any(n.endswith("s") and n[:-1] in ("llm", "gpu", "robot", "creator") for v in by.values() for n in v)
    # Every term still finds what its regex finds.
    samples = {"crypto": "NFT 붐", "agents": "AI agent workflows", "chips": "GPU shortage", "robot": "a robot arm",
               "ai": "LLM 이야기", "pmf": "product-market fit", "remote": "work from home", "ipo": "going public"}
    for tid, text in samples.items():
        t = TERMS_BY_ID[tid]
        assert t.rx.search(text), tid
        assert not t.needles or any(n in text.lower() for n in t.needles), (tid, t.needles)


def test_heat_scores_every_chunk_on_one_scale(viz_index_dir):
    from eo_search.viz import heat
    idx = SearchIndex(viz_index_dir, FakeEmbedder())
    covid = "V0000000002"   # 2020-03-01: two chunks, both about the pandemic
    plain = "V0000000006"   # first filler: "said nothing special here."
    out = heat(idx, "코로나", [covid, plain, "Vnotthere00"])
    assert out["dense"] is True and set(out["videos"]) == {covid, plain}
    segs = out["videos"][covid]["segs"]
    assert len(segs) == len(idx.video_chunks[covid])
    assert all(0.0 <= s[2] <= 1.0 and s[0] <= s[1] for s in segs)
    assert max(s[2] for s in segs) > max(s[2] for s in out["videos"][plain]["segs"])
    assert all(isinstance(s[3], str) for s in segs)


def test_heat_without_dense_uses_full_text_only(viz_index_dir):
    from eo_search.viz import heat
    out = heat(SearchIndex(viz_index_dir, None), "코로나", ["V0000000002"])
    assert out["dense"] is False
    assert {s[2] for s in out["videos"]["V0000000002"]["segs"]} <= {0.0, 0.5}
    assert max(s[2] for s in out["videos"]["V0000000002"]["segs"]) == 0.5


def _insights_dir(tmp_path, people):
    d = tmp_path / "personas"
    shutil.copytree(FIXTURE, d)
    (d / "insights.json").write_text(json.dumps({"built_at": "2026-12-20T00:00:00Z", "people": people}, ensure_ascii=False))
    return str(d)


def test_insights_debates_journeys_network(index_dir, tmp_path):
    people = {
        "gureum-kim": {"stances": {"speed": {"pos": -2, "ref": "b:0"}, "funding": {"pos": 1, "ref": "b:99"},
                                   "nope": {"pos": 1, "ref": "b:0"}, "focus": {"pos": 7, "ref": "b:0"}},
                       "stories": [{"ref": "s:0", "stage": "crisis", "year": 2019}, {"ref": "s:0", "stage": "party", "year": 1},
                                   {"ref": "b:0", "stage": "growth", "year": None}],
                       "orgs": [{"ko": "구름상회", "en": "Gureum Co.", "rel": "founded"},
                                {"ko": "가상캐피탈", "en": "Fictional Capital", "rel": "backed"}]},
        "byeol-park": {"stances": {}, "stories": [], "orgs": [{"ko": "", "en": "fictional capital", "rel": "worked"},
                                                              {"ko": "구름상회", "en": "", "rel": "invested"},
                                                              {"ko": "별회사", "en": "", "rel": "boss"}]},
        "hidden-person": {"stances": {}, "stories": [], "orgs": [{"ko": "가상캐피탈", "en": "Fictional Capital", "rel": "worked"}]},
        "../etc": {"stances": {}, "stories": [], "orgs": []},
    }
    d = _insights_dir(tmp_path, people)
    with make_client(index_dir, tmp_path, persona_dir=d) as c:
        v = c.get("/api/meta").json()["viz"]
        assert v["debates"] and v["journeys"] and v["network"]
        deb = c.get("/api/viz/debates").json()
        by = {a["id"]: a for a in deb["axes"]}
        assert [p["id"] for p in by["speed"]["people"]] == ["gureum-kim"]
        ev = by["speed"]["people"][0]["evidence"]
        assert ev["video_id"] == "AAAAAAAAAAA" and ev["start"] == 66 and ev["text"]["ko"] == "고객 인터뷰에 답이 있다"
        assert by["funding"]["people"] == [] and by["focus"]["people"] == []  # bad ref / bad pos dropped
        assert "nope" not in by
        jr = c.get("/api/viz/journeys").json()
        assert [p["id"] for p in jr["people"]] == ["gureum-kim"]
        assert [(e["stage"], e["year"]) for e in jr["people"][0]["events"]] == [("crisis", 2019)]
        assert [e["kind"] for e in jr["people"][0]["events"]] == ["story"] and ev["kind"] == "belief"
        net = c.get("/api/viz/network").json()
        # two live people each; the hidden one is ignored; ko-only 구름상회 joins ko+en 구름상회 / Gureum Co.
        assert [(o["name"]["ko"], o["name"]["en"], o["n"]) for o in net["orgs"]] == [
            ("가상캐피탈", "Fictional Capital", 2), ("구름상회", "Gureum Co.", 2)]
        assert {p["id"] for p in net["people"]} == {"gureum-kim", "byeol-park"}
        assert {(l["org"], l["person"], tuple(l["rel"])) for l in net["links"]} == {
            ("o-fictionalcapital", "gureum-kim", ("backed",)), ("o-fictionalcapital", "byeol-park", ("worked",)),
            ("o-gureum", "gureum-kim", ("founded",)), ("o-gureum", "byeol-park", ("invested",))}
        assert "voice" not in json.dumps([deb, jr, net])


def test_insights_missing_is_404(index_dir, tmp_path):
    with make_client(index_dir, tmp_path, persona_dir=FIXTURE) as c:
        for path in ("/api/viz/debates", "/api/viz/journeys", "/api/viz/network"):
            assert c.get(path).status_code == 404


def test_insights_build_checks_its_evidence():
    import insights_build as ib
    items = {
        "B0": {"ref": "b:0", "kind": "b", "b": {"text": {"ko": "빨리 내놓고 고객 반응을 보며 고친다", "en": "Ship fast"}}},
        "S0": {"ref": "s:0", "kind": "s", "s": {"title": {"ko": "2015년의 피벗"}, "summary": {"ko": "제품을 바꿨다"}},
               "scene": "그때가 2015년이었는데요"},
        "S1": {"ref": "s:1", "kind": "s", "s": {"title": {"ko": "첫 투자"}, "summary": {"ko": "투자를 받았다"}}, "scene": ""},
    }
    obj = {
        "stances": [{"axis": "speed", "side": "left", "strength": 2, "item": "B0", "phrase": "빨리 내놓고 고객 반응을 보며"},
                    {"axis": "focus", "side": "left", "strength": 2, "item": "B0", "phrase": "하나에만 집중한다"},  # not in the item
                    {"axis": "market", "side": "up", "strength": 2, "item": "B0", "phrase": "빨리 내놓고 고객"},
                    {"axis": "funding", "side": "left", "strength": 1, "item": "S1", "phrase": "투자를 받았다"}],  # a story is no opinion
        "stories": [{"item": "S0", "stage": "pivot", "year": 2015}, {"item": "S1", "stage": "funding", "year": 2018},
                    {"item": "B0", "stage": "growth", "year": None}],
        "orgs": [{"ko": "구름상회", "en": "", "rel": "founded"}, {"ko": "", "en": "Nowhere Inc", "rel": "worked"}],
    }
    rec, dropped = ib.check(obj, items, "구름상회 대표")
    assert rec["stances"] == {"speed": {"pos": -2, "ref": "b:0"}}
    assert rec["stories"] == [{"ref": "s:0", "stage": "pivot", "year": 2015}, {"ref": "s:1", "stage": "funding", "year": None}]
    assert rec["orgs"] == [{"ko": "구름상회", "en": "", "rel": "founded"}]
    assert dropped["stance"] == 3 and dropped["story_year"] == 1 and dropped["org"] == 1


def test_insights_build_blanks_org_spellings_no_profile_uses():
    import insights_build as ib
    people = {"a": {"orgs": [{"ko": "구름상회", "en": "Gureumo", "rel": "founded"},
                             {"ko": "가짜", "en": "Fakeco", "rel": "worked"},
                             {"ko": "구글", "en": "Google", "rel": "worked"}]}}
    gone = ib.attest_orgs(people, "구름상회 대표. Worked at Google, then 구글 코리아")
    assert gone == 3
    assert people["a"]["orgs"] == [{"ko": "구름상회", "en": "", "rel": "founded"},
                                   {"ko": "구글", "en": "Google", "rel": "worked"}]
