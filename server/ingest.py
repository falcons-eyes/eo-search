"""Build (or rebuild) the search index from transcripts + meta.

Layout expected under DATA_DIR (one folder per channel source):

    <source>/transcripts_edited/*.md        transcripts (sub-folders such as _changelog are ignored)
    <source>/meta/<VIDEO_ID>.info.json      yt-dlp meta (title, channel, upload_date, duration)

Re-runnable: embeddings are cached by chunk content hash, so a re-run only embeds
new or changed chunks; an interrupted run resumes from the last checkpoint.

    python ingest.py                 # sources from INGEST_SOURCES (default: eo_korea,eo_global)
    python ingest.py --limit 20      # quick smoke run on the first 20 videos per source
"""

from __future__ import annotations

import argparse
import glob
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from eo_search.config import get_settings  # noqa: E402
from eo_search.index import EmbeddingCache, write_index  # noqa: E402
from eo_search.parse import build_video, chunk_video  # noqa: E402


def log(msg: str) -> None:
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def main() -> int:
    s = get_settings()
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default=s.data_dir)
    ap.add_argument("--index-dir", default=s.index_dir)
    ap.add_argument("--sources", default=os.environ.get("INGEST_SOURCES", "eo_korea,eo_global"))
    ap.add_argument("--model", default=s.embed_model)
    ap.add_argument("--batch-size", type=int, default=int(os.environ.get("EMBED_BATCH", "16")))
    ap.add_argument("--checkpoint", type=int, default=1000, help="save embedding cache every N chunks")
    ap.add_argument("--limit", type=int, default=0, help="only the first N videos per source (smoke test)")
    args = ap.parse_args()

    videos, chunks = [], []
    seen: set[str] = set()
    for src in [x.strip() for x in args.sources.split(",") if x.strip()]:
        tdir = os.path.join(args.data_dir, src, "transcripts_edited")
        mdir = os.path.join(args.data_dir, src, "meta")
        files = sorted(glob.glob(os.path.join(tdir, "*.md")))
        if args.limit:
            files = files[: args.limit]
        n_before = len(videos)
        for path in files:
            v = build_video(path, mdir)
            if v is None or v.video_id in seen:
                continue
            seen.add(v.video_id)
            videos.append(v)
            chunks.extend(chunk_video(v))
        log(f"{src}: {len(videos) - n_before} videos from {len(files)} files")
    if not chunks:
        log("no chunks found; check DATA_DIR layout")
        return 1
    spans = np.array([c.end - c.start for c in chunks])
    log(
        f"total: {len(videos)} videos, {len(chunks)} chunks; span p10/p50/p90 = "
        f"{np.percentile(spans, 10):.0f}/{np.percentile(spans, 50):.0f}/{np.percentile(spans, 90):.0f}s"
    )

    titles = {v.video_id: v.title for v in videos}
    texts = [c.embed_text(titles[c.video_id]) for c in chunks]
    hashes = [c.content_hash(titles[c.video_id]) for c in chunks]

    cache = EmbeddingCache(args.index_dir, args.model)
    todo = sorted({i for i, h in enumerate(hashes) if h not in cache}, key=lambda i: len(texts[i]))
    # Unique by hash (identical windows need one embedding).
    uniq, seen_h = [], set()
    for i in todo:
        if hashes[i] not in seen_h:
            seen_h.add(hashes[i])
            uniq.append(i)
    log(f"embeddings: {len(hashes) - len(todo)} cached, {len(uniq)} to compute with {args.model}")

    dim = None
    if uniq:
        from eo_search.embed import Embedder

        embedder = Embedder(args.model, s.embed_max_len, s.embed_threads)
        dim = embedder.dim
        t0 = time.monotonic()
        done_since_ckpt = 0
        step = args.batch_size * 8
        for b in range(0, len(uniq), step):
            batch = uniq[b:b + step]
            vecs = embedder.encode([texts[i] for i in batch], batch_size=args.batch_size)
            for i, v in zip(batch, vecs):
                cache.put(hashes[i], v)
            done = b + len(batch)
            done_since_ckpt += len(batch)
            rate = done / max(1e-6, time.monotonic() - t0)
            log(f"embedded {done}/{len(uniq)} ({rate:.1f}/s, eta {(len(uniq) - done) / max(rate, 1e-6) / 60:.1f} min)")
            if done_since_ckpt >= args.checkpoint:
                cache.save()
                done_since_ckpt = 0
        cache.save()

    emb = np.stack([cache.get(h) for h in hashes]).astype(np.float32)
    dim = dim or emb.shape[1]
    write_index(
        args.index_dir,
        videos,
        chunks,
        emb,
        {"embed_model": args.model, "dim": int(dim), "sources": args.sources},
        log=log,
    )
    # Drop cache entries for chunks that no longer exist.
    cache.save(keep=set(hashes))
    log(f"index written: {len(videos)} videos, {len(chunks)} chunks, dim {dim}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
