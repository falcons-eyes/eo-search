"""Build persona profiles ("CEO와 대화") offline, from PERSONA_DIR/people.json and the index.

For every eligible person: read the transcript chunks of their main-guest videos (the only
videos a persona answers from) from the index (read-only), cut them into ~6,000-character
windows, take notes per window (extract), merge the notes into one profile (reduce), check
it against those transcripts (validate) and write PERSONA_DIR/profiles/{id}.json atomically.

    python personas_build.py                      # every eligible person whose profile is missing or stale
    python personas_build.py --only id1,id2       # just these people
    python personas_build.py --limit 5            # at most 5 people this run
    python personas_build.py --force              # rebuild even up-to-date profiles
    python personas_build.py --concurrency 2      # LLM calls at once (default 2, never more than 3)
    python personas_build.py --dry-run            # list what would be built; no LLM calls

Resumable: a profile is up to date when its prompt_version and source videos match, and
window notes are saved after every window in PERSONA_WORK_DIR (default PERSONA_DIR/work)
as {id}.extracts.json, so an interrupted run starts again where it stopped. A person whose
windows mostly failed gets no profile this run (it stays stale and is retried). The same
LLM serves production answers, hence the small concurrency. Logs carry person ids and
counts only, never transcript or profile text.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import sqlite3
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from eo_search.config import Settings, get_settings  # noqa: E402
from eo_search.index import CHANNEL_CODES, DB_NAME, VIDEO_ID_RE  # noqa: E402
from eo_search.llm import LLMError, LLMUnavailable  # noqa: E402
from eo_search.personas import MAX_PEOPLE_BYTES, PERSONA_ID_RE, _read_json  # noqa: E402

DEFAULT_CONCURRENCY = 2
MAX_CONCURRENCY = 3
WINDOW_CHARS = 6000
MAX_WINDOWS = 24          # per person; long careers are sampled evenly
EXTRACT_MAX_TOKENS = 1500
REDUCE_MAX_TOKENS = 6500
REPAIR_MAX_TOKENS = 1200
# How long one call keeps waiting through an LLM outage (LLMUnavailable) before giving up.
OUTAGE_MAX_WAIT = float(os.environ.get("PERSONA_BUILD_OUTAGE_WAIT", "1800"))
CALL_TIMEOUT = 180.0
CALL_RETRIES = 2
RETRY_BASE = 2.0          # seconds; the wait grows with each attempt
PROFILE_VERSION = 1
# A profile built from a small part of the interviews would be marked up to date and never
# retried: skip the person (and leave the notes for the next run) when more than this share
# of windows failed, or fewer than MIN_GOOD_WINDOWS succeeded (fewer only if the person has
# fewer windows than that).
MAX_FAILED_SHARE = 0.4
MIN_GOOD_WINDOWS = 2


def log(msg: str) -> None:
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def atomic_write_json(path: str, obj) -> None:
    """Write next to the target, fsync, then rename: readers never see half a file."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.tmp{os.getpid()}"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


# --------------------------------------------------------------------------- inputs


def load_people(persona_dir: str) -> list[dict]:
    """Eligible people.json entries with valid, unique ids and their valid video entries."""
    data = _read_json(os.path.join(persona_dir, "people.json"), MAX_PEOPLE_BYTES)
    people = data.get("people") if isinstance(data, dict) else None
    if not isinstance(people, list):
        raise SystemExit("people.json is missing or has no people list")
    out, seen = [], set()
    for p in people:
        pid = p.get("id") if isinstance(p, dict) else None
        if not isinstance(pid, str) or not PERSONA_ID_RE.match(pid) or pid in seen or p.get("eligible") is not True:
            continue
        seen.add(pid)
        vids = [v for v in p.get("videos") or [] if isinstance(v, dict) and isinstance(v.get("video_id"), str)
                and VIDEO_ID_RE.match(v["video_id"])]
        out.append({**p, "videos": vids})
    return out


class IndexReader:
    """Read-only access to the index sqlite: video meta and chunk (start, text) per video."""

    def __init__(self, index_dir: str):
        path = os.path.join(index_dir, DB_NAME)
        if not os.path.exists(path):
            raise SystemExit("index database not found")
        self.con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)

    def video(self, vid: str) -> dict | None:
        row = self.con.execute("SELECT title, channel, upload_date FROM videos WHERE video_id = ?", (vid,)).fetchone()
        return None if row is None else {"video_id": vid, "title": row[0], "channel": row[1], "upload_date": row[2]}

    def chunks(self, vid: str) -> list[tuple[float, str]]:
        return [(float(s), t) for s, t in
                self.con.execute('SELECT start, text FROM chunks WHERE video_id = ? ORDER BY seq', (vid,))]

    def close(self) -> None:
        self.con.close()


def person_lang(videos: list[dict], person: dict) -> str:
    """The language the person speaks in their videos: majority channel of main videos."""
    codes = [CHANNEL_CODES.get(v["channel"]) for v in videos if v.get("main")] or \
            [CHANNEL_CODES.get(v["channel"]) for v in videos]
    ko, en = codes.count("ko"), codes.count("en")
    if ko != en:
        return "ko" if ko > en else "en"
    return "en" if person.get("channel") == "en" else "ko"


def sample_evenly(items: list, n: int) -> list:
    if len(items) <= n:
        return items
    step = len(items) / n
    return [items[int(i * step)] for i in range(n)]


def is_curated(path: str) -> bool:
    """Hand-curated profiles (curated != "llm") are never overwritten by the build."""
    old = _read_json(path, 4 * 1024 * 1024)
    return isinstance(old, dict) and old.get("curated", "llm") != "llm"


def is_up_to_date(path: str, version: str, source_videos: list[str]) -> bool:
    old = _read_json(path, 4 * 1024 * 1024)
    return (isinstance(old, dict) and old.get("prompt_version") == version
            and sorted(old.get("source_videos") or []) == sorted(source_videos))


# --------------------------------------------------------------------------- build


class Builder:
    def __init__(self, persona_dir: str, reader: IndexReader, llm, prompts, concurrency: int,
                 window_chars: int = WINDOW_CHARS, max_windows: int = MAX_WINDOWS, timeout: float = CALL_TIMEOUT,
                 work_dir: str = ""):
        self.persona_dir = persona_dir
        # Build-only notes; kept out of the API's mount (see docker-compose.yml).
        self.work_dir = work_dir or os.path.join(persona_dir, "work")
        self.reader = reader
        self.llm = llm
        self.pp = prompts
        self.concurrency = max(1, min(MAX_CONCURRENCY, concurrency))
        self.sem = asyncio.Semaphore(self.concurrency)
        self.window_chars = window_chars
        self.max_windows = max_windows
        self.timeout = timeout
        self.version = str(getattr(prompts, "BUILD_PROMPT_VERSION", prompts.PERSONA_PROMPT_VERSION))

    def profile_path(self, pid: str) -> str:
        return os.path.join(self.persona_dir, "profiles", f"{pid}.json")

    def cache_path(self, pid: str) -> str:
        return os.path.join(self.work_dir, f"{pid}.extracts.json")

    async def call(self, messages: list[dict], max_tokens: int) -> str:
        """One LLM call under the shared concurrency limit, retried on failures."""
        last: Exception | None = None
        attempt = 0
        outage_until = time.monotonic() + OUTAGE_MAX_WAIT
        while True:
            wait = RETRY_BASE * (attempt + 1)
            async with self.sem:
                try:
                    return await self.llm.complete(messages, max_tokens=max_tokens, timeout=self.timeout,
                                                   temperature=0.2)
                except LLMUnavailable as e:  # breaker open / LLM down: wait it out
                    last = e
                    wait = max(wait, float(getattr(self.llm, "retry_after", lambda: 5.0)()))
                    # An outage is not this window's fault: keep waiting (up to OUTAGE_MAX_WAIT)
                    # instead of failing every person in the queue while the LLM is down.
                    if time.monotonic() < outage_until:
                        await asyncio.sleep(min(max(wait, 10.0), 60.0))
                        continue
                except LLMError as e:
                    last = e
            if attempt >= CALL_RETRIES:
                raise last or LLMError("failed")
            attempt += 1
            await asyncio.sleep(wait)

    def windows_for(self, pid: str, videos: list[dict], transcripts: dict) -> list[tuple[dict, int, str]]:
        make = getattr(self.pp, "make_windows", None)
        out = []
        for v in videos:
            if not v["main"]:
                continue
            segs = transcripts.get(v["video_id"]) or []
            wins = make(segs, self.window_chars) if make else [
                "\n".join(f"[{int(s)}] {t}" for s, t in segs)]
            out += [(v, i, w) for i, w in enumerate(wins) if w.strip()]
        return sample_evenly(out, self.max_windows)

    async def extracts(self, person: dict, lang: str, windows: list[tuple[dict, int, str]],
                       force: bool) -> tuple[list[dict], int]:
        pid = person["id"]
        cpath = self.cache_path(pid)
        cache = {} if force else (_read_json(cpath, 32 * 1024 * 1024) or {})
        items: dict = cache.get("items", {}) if cache.get("prompt_version") == self.version else {}
        failed = 0

        async def one(v: dict, i: int, w: str) -> None:
            nonlocal failed
            key = f"{v['video_id']}:{i}:{hashlib.sha1(w.encode()).hexdigest()[:12]}"
            if key in items:
                return
            try:
                text = await self.call(self.pp.extract_messages(person, v, w, lang), EXTRACT_MAX_TOKENS)
                ex = self.pp.parse_extract(text)
                if not isinstance(ex, dict):
                    raise ValueError("bad extract")
            except (LLMError, ValueError) as e:
                failed += 1
                log(f"{pid}: extract failed ({type(e).__name__})")
                return
            items[key] = {**ex, "video_id": v["video_id"], "window": i, "date": v.get("date") or "",
                          "video": {k: v[k] for k in ("video_id", "title", "channel", "upload_date", "main")}}
            # Saved after every window (synchronously, so coroutines never interleave a write):
            # an interrupted run keeps this person's finished windows.
            atomic_write_json(cpath, {"prompt_version": self.version, "items": items})

        await asyncio.gather(*(one(v, i, w) for v, i, w in windows))
        keys = [f"{v['video_id']}:{i}:{hashlib.sha1(w.encode()).hexdigest()[:12]}" for v, i, w in windows]
        return [items[k] for k in keys if k in items], failed

    async def build(self, person: dict, force: bool = False, dry_run: bool = False) -> str:
        pid = person["id"]
        videos, transcripts = [], {}
        for v in person["videos"]:
            meta = self.reader.video(v["video_id"])
            if meta is None:
                continue
            segs = self.reader.chunks(v["video_id"])
            if not segs:
                continue
            transcripts[v["video_id"]] = segs
            videos.append({**meta, "main": v.get("main") is True, "date": v.get("date") or meta["upload_date"]})
        main = sorted(v["video_id"] for v in videos if v["main"])
        if not main:
            log(f"{pid}: skipped (no main-guest video in the index)")
            return "failed"
        if is_curated(self.profile_path(pid)):
            log(f"{pid}: skipped (hand-curated profile)")
            return "skipped"
        if not force and is_up_to_date(self.profile_path(pid), self.version, main):
            return "skipped"
        lang = person_lang(videos, person)
        windows = self.windows_for(pid, videos, transcripts)
        if dry_run:
            log(f"{pid}: would build from {len(main)} main videos, {len(windows)} windows")
            return "planned"
        t0 = time.monotonic()
        notes, failed = await self.extracts(person, lang, windows, force)
        log(f"{pid}: extracts {len(notes)}/{len(windows)} ok, {failed} failed")
        if not notes or failed > MAX_FAILED_SHARE * len(windows) or len(notes) < min(MIN_GOOD_WINDOWS, len(windows)):
            log(f"{pid}: too many failed windows; profile not written, retry later")
            return "failed"
        profile, issues, raw = None, [], {}
        ok = getattr(self.pp, "profile_ok", lambda issues: True)
        for attempt in range(2):  # one retry when the reduced profile misses the minimum
            try:
                text = await self.call(self.pp.reduce_messages(person, notes, lang), REDUCE_MAX_TOKENS)
                parsed = self.pp.parse_profile(text)
                if not isinstance(parsed, dict) or not parsed:
                    raise ValueError("empty profile")
                # Only main-guest videos: the API answers from those alone, so the profile may
                # cite nothing else (non-main videos often have the person barely speaking).
                raw = parsed
                profile, issues = self.pp.validate_profile(parsed, {v: transcripts[v] for v in main})
            except (LLMError, ValueError) as e:
                log(f"{pid}: reduce failed ({type(e).__name__}), attempt {attempt + 1}")
                profile = None
                continue
            if ok(issues):
                break
            log(f"{pid}: profile below minimum ({len(issues)} issues: {', '.join(issues)[:300]}), attempt {attempt + 1}")
        fields = (self.pp.repair_fields(issues) if profile is not None and not ok(issues)
                  and hasattr(self.pp, "repair_messages") else [])
        if fields:
            # Only short fields are missing (tagline/topics/starters): fill them in one small call
            # from the profile itself instead of discarding the whole profile.
            try:
                text = await self.call(self.pp.repair_messages(person, profile, fields, lang), REPAIR_MAX_TOKENS)
                fix = self.pp.parse_profile(text)
                if isinstance(fix, dict) and fix:
                    merged = {**raw, **{k: fix[k] for k in fields if k in fix}}
                    profile, issues = self.pp.validate_profile(merged, {v: transcripts[v] for v in main})
                    log(f"{pid}: repaired {','.join(fields)}: {'ok' if ok(issues) else 'still below minimum'}")
            except (LLMError, ValueError) as e:
                log(f"{pid}: repair failed ({type(e).__name__})")
        if profile is None or not ok(issues):
            return "failed"
        dates = sorted(d for d in (v.get("date") for v in videos if v["main"]) if d)
        profile.update(id=pid, version=PROFILE_VERSION, built_at=now_iso(), prompt_version=self.version,
                       lang=lang, source_videos=main,
                       era={"first": dates[0] if dates else None, "last": dates[-1] if dates else None},
                       curated="llm", featured=False)
        atomic_write_json(self.profile_path(pid), profile)
        log(f"{pid}: written ({len(issues)} issues, {len(profile.get('quotes') or [])} quotes, "
            f"{time.monotonic() - t0:.0f}s)")
        return "built"


async def run(args, llm, prompts, reader: IndexReader) -> dict[str, int]:
    people = load_people(args.persona_dir)
    if args.only:
        want = {x.strip() for x in args.only.split(",") if x.strip()}
        bad = [x for x in want if not PERSONA_ID_RE.match(x)]
        if bad:
            raise SystemExit("--only has invalid ids")
        people = [p for p in people if p["id"] in want]
        unknown = sorted(want - {p["id"] for p in people})
        if unknown:
            log(f"--only: {len(unknown)} id(s) not eligible or not in people.json: {','.join(unknown)}")
    b = Builder(args.persona_dir, reader, llm, prompts, args.concurrency, args.window_chars, args.max_windows,
                args.timeout, args.work_dir)
    counts = {"built": 0, "skipped": 0, "failed": 0, "planned": 0}
    todo: list[dict] = []
    for p in people:
        # Hand-curated profiles are never rebuilt, even with --force.
        if is_curated(b.profile_path(p["id"])):
            counts["skipped"] += 1
            continue
        # Up-to-date people do not count against --limit.
        if not args.force:
            main = sorted(v["video_id"] for v in p["videos"] if v.get("main") is True
                          and reader.video(v["video_id"]) is not None)
            if main and is_up_to_date(b.profile_path(p["id"]), b.version, main):
                counts["skipped"] += 1
                continue
        if not args.limit or len(todo) < args.limit:
            todo.append(p)
    log(f"people: {len(people)} eligible, {len(todo)} to build, {counts['skipped']} up to date; "
        f"concurrency {b.concurrency}")
    # People run side by side; the semaphore bounds the LLM calls across all of them.
    lane = asyncio.Semaphore(b.concurrency)

    async def one(p: dict) -> None:
        async with lane:
            try:
                status = await b.build(p, force=args.force, dry_run=args.dry_run)
            except Exception as e:  # noqa: BLE001 - one person must not stop the batch
                log(f"{p['id']}: failed ({type(e).__name__})")
                status = "failed"
            counts[status] += 1

    await asyncio.gather(*(one(p) for p in todo))
    log("done: " + " ".join(f"{k}={v}" for k, v in counts.items()))
    return counts


def parse_args(argv: list[str] | None, s: Settings) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Build persona profiles (offline).")
    ap.add_argument("--persona-dir", default=s.persona_dir)
    ap.add_argument("--index-dir", default=s.index_dir)
    ap.add_argument("--work-dir", default=s.persona_work_dir,
                    help="window notes cache (default: <persona-dir>/work)")
    ap.add_argument("--only", default="", help="comma-separated person ids")
    ap.add_argument("--limit", type=int, default=0, help="build at most N people this run")
    ap.add_argument("--force", action="store_true", help="rebuild up-to-date profiles too")
    ap.add_argument("--concurrency", type=int, default=DEFAULT_CONCURRENCY,
                    help=f"LLM calls at once (1-{MAX_CONCURRENCY})")
    ap.add_argument("--window-chars", type=int, default=WINDOW_CHARS)
    ap.add_argument("--max-windows", type=int, default=MAX_WINDOWS, help="windows per person")
    ap.add_argument("--timeout", type=float, default=CALL_TIMEOUT, help="seconds per LLM call")
    ap.add_argument("--dry-run", action="store_true", help="list what would be built; no LLM calls")
    args = ap.parse_args(argv)
    if args.concurrency > MAX_CONCURRENCY:
        log(f"--concurrency {args.concurrency} is above {MAX_CONCURRENCY}; using {MAX_CONCURRENCY}")
    args.concurrency = max(1, min(MAX_CONCURRENCY, args.concurrency))
    args.window_chars = max(1000, args.window_chars)
    args.max_windows = max(1, args.max_windows)
    return args


def main(argv: list[str] | None = None) -> int:
    s = get_settings()
    args = parse_args(argv, s)
    if not os.path.isdir(args.persona_dir):
        log("persona dir not found")
        return 1
    from eo_search import persona_prompts
    from eo_search.llm import LLMClient

    llm = LLMClient(s)
    if not llm.configured and not args.dry_run:
        log("LLM is not configured (LLM_BASE_URL, LLM_MODEL)")
        return 1
    reader = IndexReader(args.index_dir)

    async def go() -> dict[str, int]:
        try:
            return await run(args, llm, persona_prompts, reader)
        finally:
            await llm.aclose()

    try:
        counts = asyncio.run(go())
    finally:
        reader.close()
    return 1 if counts["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
