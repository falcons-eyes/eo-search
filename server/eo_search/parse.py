"""Parse transcript markdown + yt-dlp meta JSON and cut them into time-window chunks."""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field

TS_RE = re.compile(r"^\*\*\[(\d{1,2}):(\d{2}):(\d{2})\]\*\*\s*(.*)$")
HEADER_RE = re.compile(r"^-\s*([^:]+):\s*(.*)$")
BODY_MARKER = "## 전사"
VIDEO_ID_LEN = 11

# Chunk window (seconds).
MIN_SPAN = 45.0
MAX_SPAN = 90.0
# A paragraph is never split; a window that already spans this much stops before
# a paragraph that would push it past MAX_SPAN.
STOP_SPAN = 25.0
# Light overlap: tail of the previous paragraph prepended to the indexed text.
OVERLAP_CHARS = 160
# Fallback length of the last paragraph when the video duration is unknown.
FALLBACK_LAST = 30.0


@dataclass
class Paragraph:
    start: float
    text: str
    end: float = 0.0


@dataclass
class Video:
    video_id: str
    title: str
    channel: str
    upload_date: str
    duration: float
    paragraphs: list[Paragraph] = field(default_factory=list)


@dataclass
class Chunk:
    video_id: str
    seq: int
    start: float
    end: float
    text: str  # the window's own paragraphs
    overlap: str  # tail of the previous paragraph (lexical-index context only)

    @property
    def chunk_id(self) -> str:
        return f"{self.video_id}:{self.seq}"

    def embed_text(self, title: str) -> str:
        """Text for the dense index: title + the window's own paragraphs.

        The overlap tail goes to the lexical index only; leaving it out here
        saves ~20% of CPU embedding time.
        """
        return f"{title}\n{self.text}"

    def content_hash(self, title: str) -> str:
        return hashlib.sha1(self.embed_text(title).encode("utf-8")).hexdigest()


def video_id_from_filename(path: str) -> str:
    stem = os.path.basename(path)
    if stem.endswith(".md"):
        stem = stem[:-3]
    return stem[-VIDEO_ID_LEN:]


def _hms(s: str) -> float | None:
    parts = s.strip().split(":")
    try:
        nums = [int(p) for p in parts]
    except ValueError:
        return None
    total = 0
    for n in nums:
        total = total * 60 + n
    return float(total)


def normalize_channel(name: str) -> str:
    n = (name or "").strip()
    if n.lower() in {"eo korea", "eokorea"}:
        return "EO Korea"
    if n.lower() == "eo":
        return "EO"
    return n


def normalize_date(s: str | None) -> str:
    if not s:
        return ""
    s = str(s).strip()
    if re.fullmatch(r"\d{8}", s):
        return f"{s[:4]}-{s[4:6]}-{s[6:]}"
    m = re.match(r"(\d{4}-\d{2}-\d{2})", s)
    return m.group(1) if m else ""


def parse_transcript(md_text: str) -> tuple[dict[str, str], str, list[Paragraph]]:
    """Return (header fields, title line, paragraphs)."""
    head, sep, body = md_text.partition(BODY_MARKER)
    if not sep:
        head, body = "", md_text
    header: dict[str, str] = {}
    title = ""
    for line in head.splitlines():
        line = line.strip()
        if line.startswith("# ") and not title:
            title = line[2:].strip()
            continue
        m = HEADER_RE.match(line)
        if m:
            header[m.group(1).strip()] = m.group(2).strip()

    paras: list[Paragraph] = []
    for raw in body.splitlines():
        line = raw.strip()
        if not line:
            continue
        m = TS_RE.match(line)
        if m:
            start = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))
            paras.append(Paragraph(start=float(start), text=m.group(4).strip()))
        elif paras:
            # Continuation line of the current paragraph.
            paras[-1].text = (paras[-1].text + " " + line).strip()
    paras = [p for p in paras if p.text]
    paras.sort(key=lambda p: p.start)
    return header, title, paras


def load_meta(meta_dir: str, video_id: str) -> dict:
    path = os.path.join(meta_dir, f"{video_id}.info.json")
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def build_video(md_path: str, meta_dir: str) -> Video | None:
    with open(md_path, encoding="utf-8") as f:
        md = f.read()
    header, title_line, paras = parse_transcript(md)
    if not paras:
        return None
    vid = video_id_from_filename(md_path)
    meta = load_meta(meta_dir, vid)

    title = (meta.get("title") or title_line or "").strip()
    channel = normalize_channel(meta.get("channel") or header.get("채널", ""))
    upload = normalize_date(meta.get("upload_date")) or normalize_date(header.get("업로드"))
    duration = meta.get("duration")
    if not isinstance(duration, (int, float)) or duration <= 0:
        duration = _hms(header.get("길이", "")) or 0.0
    duration = float(duration)

    for i, p in enumerate(paras):
        if i + 1 < len(paras):
            p.end = paras[i + 1].start
        elif duration > p.start:
            p.end = duration
        else:
            p.end = p.start + FALLBACK_LAST
        if p.end <= p.start:
            p.end = p.start + 1.0
    return Video(vid, title, channel, upload, duration, paras)


def _tail(text: str, n: int) -> str:
    if len(text) <= n:
        return text
    cut = text[-n:]
    # Start at a sentence or word boundary when possible.
    m = re.search(r"[.!?。]\s+|\s", cut)
    if m and m.end() < len(cut) - 20:
        cut = cut[m.end():]
    return cut.strip()


def chunk_video(video: Video) -> list[Chunk]:
    paras = video.paragraphs
    windows: list[list[Paragraph]] = []
    i = 0
    while i < len(paras):
        win = [paras[i]]
        j = i + 1
        while j < len(paras):
            span = win[-1].end - win[0].start
            if span >= MIN_SPAN:
                break
            new_span = paras[j].end - win[0].start
            if new_span > MAX_SPAN and span >= STOP_SPAN:
                break
            win.append(paras[j])
            j += 1
        windows.append(win)
        i = j

    # Fold a short trailing window into the previous one.
    if len(windows) >= 2:
        last = windows[-1]
        if last[-1].end - last[0].start < STOP_SPAN and last[-1].end - windows[-2][0].start <= MAX_SPAN + 30:
            windows[-2].extend(last)
            windows.pop()

    chunks: list[Chunk] = []
    prev_para: Paragraph | None = None
    for seq, win in enumerate(windows):
        overlap = _tail(prev_para.text, OVERLAP_CHARS) if prev_para else ""
        chunks.append(
            Chunk(
                video_id=video.video_id,
                seq=seq,
                start=win[0].start,
                end=win[-1].end,
                text=" ".join(p.text for p in win),
                overlap=overlap,
            )
        )
        prev_para = win[-1]
    return chunks
