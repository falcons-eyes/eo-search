import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from eo_search.parse import build_video, chunk_video, video_id_from_filename  # noqa: E402

FIX = os.path.join(os.path.dirname(__file__), "fixtures")
MD = os.path.join(FIX, "2020-01-02_가상의_창업_이야기_Ab_cD-12345.md")


def test_video_id_with_underscore_and_dash():
    assert video_id_from_filename(MD) == "Ab_cD-12345"
    assert video_id_from_filename("2021-05-05_a_b_c_-3E7bvFbns0.md") == "-3E7bvFbns0"


def test_build_video_reads_meta_and_paragraphs():
    v = build_video(MD, FIX)
    assert v.video_id == "Ab_cD-12345"
    assert v.channel == "EO Korea"
    assert v.upload_date == "2020-01-02"
    assert v.duration == 190
    assert [p.start for p in v.paragraphs] == [0, 31, 62, 100, 135, 180]
    assert "이어지는 줄도" in v.paragraphs[2].text
    # Paragraph end = next start, last = duration.
    assert v.paragraphs[0].end == 31
    assert v.paragraphs[-1].end == 190


def test_build_video_without_meta_uses_header():
    v = build_video(MD, os.path.join(FIX, "missing"))
    assert v.title.startswith("가상의 창업 이야기")
    assert v.upload_date == "2020-01-02"
    assert v.duration == 190


def test_chunks_cover_video_in_45_to_90s_windows():
    v = build_video(MD, FIX)
    chunks = chunk_video(v)
    assert chunks[0].start == 0
    assert chunks[-1].end == 190
    for a, b in zip(chunks, chunks[1:]):
        assert a.end == b.start
        assert b.overlap  # light overlap from the previous paragraph
    for c in chunks[:-1]:
        assert 45 <= c.end - c.start <= 90
    assert "실패" in chunks[0].text
