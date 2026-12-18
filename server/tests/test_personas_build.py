"""Offline persona build CLI (personas_build.py) with a stub prompt module and a fake LLM.
Fixture people and texts are invented."""

import asyncio
import json
import os
import shutil
import sys
import types

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import personas_build as pb  # noqa: E402
from eo_search.config import Settings  # noqa: E402
from eo_search.llm import LLMError  # noqa: E402

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "personas")
TRANSCRIPT_BITS = ("구름빵 창업자는", "통장 잔고", "Moonbeam was weeks", "별빛상회 대표는", "투자자는 팀을")


class BuildLLM:
    configured = True

    def __init__(self, fail_extract_for=()):
        self.calls = []
        self.active = 0
        self.max_active = 0
        self.fail_extract_for = set(fail_extract_for)

    async def complete(self, messages, max_tokens=200, timeout=4.0, temperature=0.2):
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            await asyncio.sleep(0.005)
            kind = messages[0]["content"].split()[0]
            self.calls.append((kind, messages[0]["content"].split()[1], max_tokens))
            if kind == "EXTRACT" and messages[0]["content"].split()[1] in self.fail_extract_for:
                raise LLMError("timeout")
            return kind
        finally:
            self.active -= 1

    def retry_after(self):
        return 0

    async def aclose(self):
        pass


def stub_prompts():
    seen = {"validate": [], "windows": [], "reduce_extracts": []}

    def make_windows(segs, max_chars):
        seen["windows"].append(len(segs))
        return ["\n".join(f"[{int(s)}] {t}" for s, t in segs)]

    def extract_messages(person, video, window, lang):
        return [{"role": "system", "content": f"EXTRACT {person['id']} {video['video_id']} {lang}"},
                {"role": "user", "content": window}]

    def parse_extract(text):
        return {"speaker_found": True, "beliefs": [{"text": "가상의 믿음", "start": 0}]}

    def reduce_messages(person, extracts, lang):
        seen["reduce_extracts"].append((person["id"], [(e["video_id"], e["window"]) for e in extracts]))
        return [{"role": "system", "content": f"REDUCE {person['id']} {lang}"}, {"role": "user", "content": "notes"}]

    def parse_profile(text):
        return {"bio": {"ko": "가상의 약력", "en": "fake bio"}, "id": "wrong-id", "prompt_version": "llm-made-up",
                "quotes": [], "beliefs": [{"text": {"ko": "가상", "en": "fake"}}]}

    def validate_profile(profile, transcripts):
        seen["validate"].append(sorted(transcripts))
        return dict(profile), []

    return types.SimpleNamespace(PERSONA_PROMPT_VERSION="build-stub-1", make_windows=make_windows,
                                 extract_messages=extract_messages, parse_extract=parse_extract,
                                 reduce_messages=reduce_messages, parse_profile=parse_profile,
                                 validate_profile=validate_profile, seen=seen)


@pytest.fixture()
def pdir(tmp_path):
    d = tmp_path / "personas"
    d.mkdir()
    shutil.copy(os.path.join(FIXTURE, "people.json"), d / "people.json")
    return d


def _run(pdir, index_dir, argv=(), llm=None, prompts=None):
    llm = llm or BuildLLM()
    prompts = prompts or stub_prompts()
    args = pb.parse_args(list(argv), Settings(persona_dir=str(pdir), index_dir=index_dir))
    reader = pb.IndexReader(index_dir)
    try:
        counts = asyncio.run(pb.run(args, llm, prompts, reader))
    finally:
        reader.close()
    return counts, llm, prompts


def test_build_writes_profiles_for_eligible_people(pdir, index_dir, capsys):
    counts, llm, pp = _run(pdir, index_dir, ["--concurrency", "3"])
    assert counts == {"built": 4, "skipped": 0, "failed": 1, "planned": 0}  # ghost-investor: no video in the index
    built = sorted(os.listdir(pdir / "profiles"))
    assert built == ["byeol-park.json", "gureum-kim.json", "jane-doe.json", "no-profile.json"]
    g = json.loads((pdir / "profiles" / "gureum-kim.json").read_text(encoding="utf-8"))
    assert g["id"] == "gureum-kim" and g["prompt_version"] == "build-stub-1" and g["version"] == 1
    assert g["source_videos"] == ["AAAAAAAAAAA"] and g["lang"] == "ko" and g["curated"] == "llm"
    assert g["era"] == {"first": "2021-03-04", "last": "2021-03-04"} and g["built_at"].endswith("Z")
    assert json.loads((pdir / "profiles" / "jane-doe.json").read_text())["lang"] == "en"
    # Windows and validation use main-guest videos only.
    extracts = [c for c in llm.calls if c[0] == "EXTRACT"]
    assert {c[1] for c in extracts} == {"gureum-kim", "jane-doe", "byeol-park", "no-profile"}
    assert ["AAAAAAAAAAA"] in pp.seen["validate"] and ["AAAAAAAAAAA", "CCCCCCCCCCC"] not in pp.seen["validate"]
    assert ("gureum-kim", [("AAAAAAAAAAA", 0)]) in pp.seen["reduce_extracts"]
    assert all(c[2] == pb.EXTRACT_MAX_TOKENS for c in extracts)
    assert llm.max_active <= 3
    assert not [f for f in os.listdir(pdir / "profiles") if ".tmp" in f]
    out = capsys.readouterr().out
    assert "gureum-kim" in out and not any(t in out for t in TRANSCRIPT_BITS) and "가상의" not in out


def test_rerun_skips_up_to_date_and_resumes_from_cached_notes(pdir, index_dir):
    _run(pdir, index_dir)
    counts, llm, _ = _run(pdir, index_dir)
    assert counts["built"] == 0 and counts["skipped"] == 4 and llm.calls == []
    os.remove(pdir / "profiles" / "jane-doe.json")
    counts, llm, _ = _run(pdir, index_dir)
    assert counts["built"] == 1 and [c[0] for c in llm.calls] == ["REDUCE"]  # notes came from work/
    counts, llm, _ = _run(pdir, index_dir, ["--force", "--only", "jane-doe"])
    assert counts["built"] == 1 and [c[0] for c in llm.calls] == ["EXTRACT", "REDUCE"]


def test_new_prompt_version_makes_profiles_stale(pdir, index_dir):
    _run(pdir, index_dir)
    pp = stub_prompts()
    pp.PERSONA_PROMPT_VERSION = "build-stub-2"
    counts, llm, _ = _run(pdir, index_dir, prompts=pp)
    assert counts["built"] == 4 and any(c[0] == "EXTRACT" for c in llm.calls)


def test_only_limit_and_dry_run(pdir, index_dir):
    counts, llm, _ = _run(pdir, index_dir, ["--dry-run"])
    assert counts["planned"] == 4 and llm.calls == [] and not (pdir / "profiles").exists()
    counts, _, _ = _run(pdir, index_dir, ["--only", "jane-doe,byeol-park"])
    assert counts["built"] == 2
    counts, _, _ = _run(pdir, index_dir, ["--limit", "1"])
    assert counts["built"] == 1 and counts["skipped"] == 2  # skipped people do not use up the limit
    with pytest.raises(SystemExit):
        _run(pdir, index_dir, ["--only", "../etc"])


def test_concurrency_is_capped_at_three():
    s = Settings(persona_dir="/x", index_dir="/y")
    assert pb.parse_args(["--concurrency", "8"], s).concurrency == 3
    assert pb.parse_args(["--concurrency", "0"], s).concurrency == 1
    assert pb.parse_args([], s).concurrency == 2


def test_failed_extracts_are_counted_and_a_person_without_notes_fails(pdir, index_dir, capsys, monkeypatch):
    monkeypatch.setattr(pb, "RETRY_BASE", 0.0)
    llm = BuildLLM(fail_extract_for={"jane-doe"})
    counts, _, _ = _run(pdir, index_dir, ["--only", "jane-doe,byeol-park"], llm=llm)
    assert counts["built"] == 1 and counts["failed"] == 1
    assert not (pdir / "profiles" / "jane-doe.json").exists()
    out = capsys.readouterr().out
    assert "jane-doe: extract failed (LLMError)" in out


def test_windows_with_the_real_prompt_module(index_dir):
    pp = pytest.importorskip("eo_search.persona_prompts")
    reader = pb.IndexReader(index_dir)
    try:
        b = pb.Builder("/nonexistent", reader, BuildLLM(), pp, 2, window_chars=1000)
        vids = [{**reader.video("AAAAAAAAAAA"), "main": True, "date": "2021-03-04"},
                {**reader.video("CCCCCCCCCCC"), "main": False, "date": "2019-11-20"}]
        tr = {v["video_id"]: reader.chunks(v["video_id"]) for v in vids}
        wins = b.windows_for("gureum-kim", vids, tr)
    finally:
        reader.close()
    assert wins and {v["video_id"] for v, _, _ in wins} == {"AAAAAAAAAAA"}
    assert all(len(w) <= 1000 or w.count("\n") == 0 for _, _, w in wins)


def test_person_lang_and_sampling():
    vids = [{"channel": "EO", "main": True}, {"channel": "EO Korea", "main": False}]
    assert pb.person_lang(vids, {"channel": "both"}) == "en"
    assert pb.person_lang([{"channel": "EO Korea", "main": True}, {"channel": "EO", "main": True}],
                          {"channel": "en"}) == "en"
    assert pb.sample_evenly(list(range(10)), 3) == [0, 3, 6]


def test_profile_below_minimum_is_retried_once_then_not_written(pdir, index_dir):
    pp = stub_prompts()
    pp.profile_ok = lambda issues: False
    counts, llm, _ = _run(pdir, index_dir, ["--only", "byeol-park"], prompts=pp)
    assert counts["failed"] == 1 and [c[0] for c in llm.calls] == ["EXTRACT", "REDUCE", "REDUCE"]
    assert not (pdir / "profiles" / "byeol-park.json").exists()


# ---------------------------------------------------------------- review fixes


class WindowLLM(BuildLLM):
    """Fails extracts of the listed windows ("w0".."w4"); can look at the notes cache mid-run."""

    def __init__(self, fail_windows=(), on_extract=None):
        super().__init__()
        self.fail_windows = set(fail_windows)
        self.on_extract = on_extract

    async def complete(self, messages, max_tokens=200, timeout=4.0, temperature=0.2):
        kind = messages[0]["content"].split()[0]
        if kind == "EXTRACT":
            self.calls.append(("EXTRACT", messages[1]["content"], max_tokens))
            if self.on_extract:
                self.on_extract(messages[1]["content"])
            if messages[1]["content"] in self.fail_windows:
                raise LLMError("timeout")
            return kind
        return await super().complete(messages, max_tokens, timeout, temperature)


def five_window_prompts():
    pp = stub_prompts()
    pp.make_windows = lambda segs, max_chars: [f"w{i}" for i in range(5)]
    return pp


@pytest.mark.parametrize("fail,built", [({"w0", "w1", "w2"}, False), ({"w0", "w1"}, True)])
def test_profile_is_not_written_when_too_many_windows_failed(pdir, index_dir, monkeypatch, capsys, fail, built):
    monkeypatch.setattr(pb, "RETRY_BASE", 0.0)
    llm = WindowLLM(fail)
    counts, _, _ = _run(pdir, index_dir, ["--only", "byeol-park"], llm=llm, prompts=five_window_prompts())
    assert (pdir / "profiles" / "byeol-park.json").exists() is built
    assert counts["failed"] == (0 if built else 1)
    if not built:
        assert "byeol-park: too many failed windows" in capsys.readouterr().out
        # The next run reuses the 2 saved windows and asks only for the 3 that failed.
        counts, llm, _ = _run(pdir, index_dir, ["--only", "byeol-park"], llm=WindowLLM(),
                              prompts=five_window_prompts())
        assert counts["built"] == 1
        assert sorted(c[1] for c in llm.calls if c[0] == "EXTRACT") == ["w0", "w1", "w2"]


def test_single_window_person_needs_that_window(pdir, index_dir, monkeypatch):
    monkeypatch.setattr(pb, "RETRY_BASE", 0.0)
    pp = stub_prompts()
    pp.make_windows = lambda segs, max_chars: ["w0", "w1"]
    counts, _, _ = _run(pdir, index_dir, ["--only", "byeol-park"], llm=WindowLLM({"w1"}), prompts=pp)
    assert counts["failed"] == 1  # 1 of 2 windows is not enough (50% failed, < 2 good)


def test_window_notes_are_saved_after_every_window(pdir, index_dir):
    cache = pdir / "work" / "byeol-park.extracts.json"
    seen = []

    def on_extract(window):
        seen.append(len(json.loads(cache.read_text())["items"]) if cache.exists() else 0)

    _run(pdir, index_dir, ["--only", "byeol-park", "--concurrency", "1"], llm=WindowLLM(on_extract=on_extract),
         prompts=five_window_prompts())
    assert seen == [0, 1, 2, 3, 4]  # an interrupted run keeps what was finished
    assert not [f for f in os.listdir(pdir / "work") if ".tmp" in f]


def test_only_reports_unknown_ids(pdir, index_dir, capsys):
    counts, _, _ = _run(pdir, index_dir, ["--only", "byeol-park,no-such-person,hidden-person"])
    assert counts["built"] == 1
    assert "--only: 2 id(s) not eligible or not in people.json: hidden-person,no-such-person" in capsys.readouterr().out


def test_work_dir_can_live_outside_the_persona_dir(pdir, index_dir, tmp_path):
    work = tmp_path / "build-work"
    _run(pdir, index_dir, ["--only", "byeol-park", "--work-dir", str(work)])
    assert (work / "byeol-park.extracts.json").exists() and not (pdir / "work").exists()


def test_curated_profiles_are_never_rebuilt(tmp_path):
    import json as _json
    import personas_build as pb
    path = tmp_path / "x.json"
    path.write_text(_json.dumps({"id": "x", "curated": "claude", "prompt_version": "old", "source_videos": []}))
    assert pb.is_curated(str(path)) is True
    path.write_text(_json.dumps({"id": "x", "curated": "llm"}))
    assert pb.is_curated(str(path)) is False
    path.write_text(_json.dumps({"id": "x"}))
    assert pb.is_curated(str(path)) is False
    assert pb.is_curated(str(tmp_path / "missing.json")) is False


def test_build_version_ignores_answer_prompt_version():
    import types
    import personas_build as pb
    from eo_search import persona_prompts as real
    assert real.BUILD_PROMPT_VERSION
    stub = types.SimpleNamespace(PERSONA_PROMPT_VERSION="answer-9", BUILD_PROMPT_VERSION="build-1")
    b = pb.Builder.__new__(pb.Builder)
    b.version = str(getattr(stub, "BUILD_PROMPT_VERSION", stub.PERSONA_PROMPT_VERSION))
    assert b.version == "build-1"


def test_call_waits_through_llm_outage(monkeypatch):
    import asyncio as _asyncio
    import personas_build as pb

    async def no_sleep(_s):
        return None
    monkeypatch.setattr(pb.asyncio, "sleep", no_sleep)

    class Flaky:
        def __init__(self, fails):
            self.fails, self.calls = fails, 0

        def retry_after(self):
            return 1.0

        async def complete(self, messages, **kw):
            self.calls += 1
            if self.calls <= self.fails:
                raise pb.LLMUnavailable("down")
            return "ok"

    b = pb.Builder.__new__(pb.Builder)
    b.sem, b.timeout = _asyncio.Semaphore(1), 5
    b.llm = Flaky(pb.CALL_RETRIES + 5)  # more outages than ordinary retries allow
    assert _asyncio.run(b.call([], 10)) == "ok"

    monkeypatch.setattr(pb, "OUTAGE_MAX_WAIT", 0.0)
    b.llm = Flaky(10 ** 6)
    try:
        _asyncio.run(b.call([], 10))
        raise AssertionError("expected failure")
    except pb.LLMUnavailable:
        pass
