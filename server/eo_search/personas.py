"""Persona registry for "CEO와 대화": people.json + profiles/{id}.json (+ optional
{id}.override.json) loaded from PERSONA_DIR, sanitized, searchable for the gallery.

Data files are built offline (personas_build.py) and live outside git. Everything read
here is treated as untrusted input: ids must match PERSONA_ID_RE and come from
people.json only (profile paths are built from validated ids, so no path traversal),
sizes are capped, and the limits the public API promises (quotes <= 6, each <= 120
chars; references only to the person's own videos) are enforced again at load time.

Public serializers (Persona.card / Persona.detail) never include style.voice, style.do
or style.dont: those are prompt guidance only (Persona.prompt_profile).
"""

from __future__ import annotations

import copy
import json
import logging
import os
import re
from collections.abc import Callable, Container
from dataclasses import dataclass, field

from .index import VIDEO_ID_RE
from .textproc import fold

log = logging.getLogger("eo_search.personas")

PERSONA_ID_RE = re.compile(r"^[a-z0-9-]{2,48}$")
KINDS = ("founder", "ceo", "investor")
CHANNELS = ("ko", "en", "both")
SORTS = ("featured", "videos", "name", "recent")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

MAX_PEOPLE_BYTES = 8 * 1024 * 1024
MAX_PROFILE_BYTES = 512 * 1024
MAX_VIDEOS_PER_PERSON = 300

MAX_QUOTES = 6
MAX_QUOTE_CHARS = 120
MAX_BELIEFS = 8
MAX_STORIES = 5
MAX_TOPICS = 8
CARD_TOPICS = 4
MAX_STARTERS = 4
# Text limits (characters) for the public fields; longer values are cut.
LIMITS = {"tagline": {"ko": 40, "en": 60}, "bio": 600, "belief": 300, "story_title": 80, "story_summary": 500,
          "style_summary": 300, "topic": 60, "starter": 100, "name": 60, "company": 80, "role": 60,
          "alias": 40, "voice": 2000, "rule": 200}

DISCLAIMER = {
    "ko": "AI가 {name}님의 EO 인터뷰 {n}편을 바탕으로 재구성한 대화예요. 실제 {name}님의 답변이 아니며, "
          "인터뷰 이후 생각이 바뀌었을 수 있어요.",
    "en": "An AI reconstruction based on {name}'s {n} EO {interviews}. These are not {name}'s own replies, "
          "and their views may have changed since.",
}

# For a stored persona answer whose persona is no longer published.
GENERIC_DISCLAIMER = {
    "ko": "AI가 EO 인터뷰를 바탕으로 재구성한 대화예요. "
          "실제 본인의 답변이 아니며, 인터뷰 이후 생각이 바뀌었을 수 있어요.",
    "en": "An AI reconstruction based on EO interviews. These are not the person's own replies, "
          "and their views may have changed since.",
}


# --------------------------------------------------------------------------- helpers


def deep_merge(base: dict, over: dict) -> dict:
    """`over` merged into a copy of `base`: dicts merge recursively, anything else
    (arrays included) is replaced by the override value."""
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def _cut(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _str(v, limit: int) -> str:
    return _cut(v, limit) if isinstance(v, str) and v.strip() else ""


def _bi(v, limit: int | dict) -> dict:
    """{ko, en} text pair; a plain string counts for both languages."""
    lim = limit if isinstance(limit, dict) else {"ko": limit, "en": limit}
    if isinstance(v, str):
        v = {"ko": v, "en": v}
    if not isinstance(v, dict):
        return {"ko": "", "en": ""}
    return {lang: _str(v.get(lang), lim[lang]) for lang in ("ko", "en")}


def _has_text(pair: dict) -> bool:
    return bool(pair.get("ko") or pair.get("en"))


def _start(v) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return round(float(v), 1) if 0 <= v < 100000 else None


def _date(v) -> str | None:
    return v if isinstance(v, str) and DATE_RE.match(v) else None


def _read_json(path: str, max_bytes: int):
    """Parsed JSON, or None when missing, too big or invalid (logged without content)."""
    try:
        if os.path.getsize(path) > max_bytes:
            log.warning("persona data file too big, skipped: %s", os.path.basename(path))
            return None
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        log.warning("persona data file unreadable (%s): %s", type(e).__name__, os.path.basename(path))
        return None


# --------------------------------------------------------------------------- sanitizing


def _ref(item: dict, videos: Container[str]) -> tuple[str | None, float | None]:
    vid = item.get("video_id")
    if isinstance(vid, str) and vid in videos:
        return vid, _start(item.get("start"))
    return None, None


def sanitize_profile(profile: dict, videos: Container[str]) -> dict:
    """Profile limited to known keys, types and sizes. `videos` are the person's videos:
    quotes must point into them (else dropped); beliefs/stories pointing elsewhere keep
    their text but lose the reference."""
    p: dict = {}
    p["lang"] = profile.get("lang") if profile.get("lang") in ("ko", "en") else "ko"
    p["bio"] = _bi(profile.get("bio"), LIMITS["bio"])
    p["tagline"] = _bi(profile.get("tagline"), LIMITS["tagline"])

    beliefs = []
    for b in profile.get("beliefs") or []:
        if not isinstance(b, dict):
            continue
        text = _bi(b.get("text"), LIMITS["belief"])
        if not _has_text(text):
            continue
        vid, start = _ref(b, videos)
        beliefs.append({"text": text, "video_id": vid, "start": start})
    p["beliefs"] = beliefs[:MAX_BELIEFS]

    stories = []
    for s in profile.get("stories") or []:
        if not isinstance(s, dict):
            continue
        title, summary = _bi(s.get("title"), LIMITS["story_title"]), _bi(s.get("summary"), LIMITS["story_summary"])
        if not (_has_text(title) or _has_text(summary)):
            continue
        vid, start = _ref(s, videos)
        stories.append({"title": title, "summary": summary, "video_id": vid, "start": start})
    p["stories"] = stories[:MAX_STORIES]

    quotes = []
    for q in profile.get("quotes") or []:
        if not isinstance(q, dict) or not isinstance(q.get("text"), str):
            continue
        text = " ".join(q["text"].split())
        vid, start = _ref(q, videos)
        # Verbatim words of a real person: never cut, never unattributed. Drop instead.
        if not text or len(text) > MAX_QUOTE_CHARS or vid is None:
            continue
        quotes.append({"text": text, "video_id": vid, "start": start})
    p["quotes"] = quotes[:MAX_QUOTES]

    style = profile.get("style") if isinstance(profile.get("style"), dict) else {}
    p["style"] = {
        "summary": _bi(style.get("summary"), LIMITS["style_summary"]),
        "voice": _str(style.get("voice"), LIMITS["voice"]),
        "do": [_cut(x, LIMITS["rule"]) for x in style.get("do") or [] if isinstance(x, str) and x.strip()][:12],
        "dont": [_cut(x, LIMITS["rule"]) for x in style.get("dont") or [] if isinstance(x, str) and x.strip()][:12],
    }
    topics = [_bi(t, LIMITS["topic"]) for t in profile.get("topics") or []]
    p["topics"] = [t for t in topics if _has_text(t)][:MAX_TOPICS]
    starters = profile.get("starters") if isinstance(profile.get("starters"), dict) else {}
    p["starters"] = {lang: [_cut(x, LIMITS["starter"]) for x in starters.get(lang) or []
                            if isinstance(x, str) and x.strip()][:MAX_STARTERS] for lang in ("ko", "en")}
    era = profile.get("era") if isinstance(profile.get("era"), dict) else {}
    p["era"] = {"first": _date(era.get("first")), "last": _date(era.get("last"))}
    p["featured"] = profile.get("featured") is True
    p["curated"] = profile.get("curated") if profile.get("curated") in ("llm", "claude") else "llm"
    for key in ("prompt_version", "built_at"):
        p[key] = profile.get(key) if isinstance(profile.get(key), str) else None
    return p


def _person(raw) -> dict | None:
    """A people.json entry with validated fields, or None."""
    if not isinstance(raw, dict):
        return None
    pid = raw.get("id")
    if not isinstance(pid, str) or not PERSONA_ID_RE.match(pid):
        return None
    name = _bi(raw.get("name"), LIMITS["name"])
    if not _has_text(name):
        return None
    name = {"ko": name["ko"] or name["en"], "en": name["en"] or name["ko"]}
    videos: list[dict] = []
    seen: set[str] = set()
    for v in raw.get("videos") or []:
        vid = v.get("video_id") if isinstance(v, dict) else None
        if not isinstance(vid, str) or not VIDEO_ID_RE.match(vid) or vid in seen:
            continue
        seen.add(vid)
        videos.append({"video_id": vid, "main": v.get("main") is True, "date": _date(v.get("date"))})
    return {
        "id": pid,
        "name": name,
        "aliases": [_cut(a, LIMITS["alias"]) for a in raw.get("aliases") or []
                    if isinstance(a, str) and a.strip()][:10],
        "company": _bi(raw.get("company"), LIMITS["company"]),
        "role": _bi(raw.get("role"), LIMITS["role"]),
        "kind": raw.get("kind") if raw.get("kind") in KINDS else "founder",
        "channel": raw.get("channel") if raw.get("channel") in CHANNELS else "ko",
        "videos": videos[:MAX_VIDEOS_PER_PERSON],
        "eligible": raw.get("eligible") is True,
    }


def persona_videos(person: dict, profile: dict, video_dates: dict[str, str | None] | None) -> dict[str, str | None]:
    """{video_id: date} of the videos a persona answers from: the person's main-guest videos
    plus the profile's source_videos, only those listed for the person in people.json (and,
    when `video_dates` is given, present in the index). Non-main videos are left out: in
    multi-guest videos the person may barely speak, and the transcripts have no speaker labels."""
    listed = {v["video_id"]: v for v in person["videos"]}
    extra = profile.get("source_videos") if isinstance(profile.get("source_videos"), list) else []
    want = [vid for vid, v in listed.items() if v["main"]] + [x for x in extra if isinstance(x, str)]
    out: dict[str, str | None] = {}
    for vid in want:
        if vid in out or vid not in listed:
            continue
        if video_dates is not None:
            if vid not in video_dates:
                continue
            out[vid] = video_dates.get(vid) or listed[vid]["date"]
        else:
            out[vid] = listed[vid]["date"]
    return out


# --------------------------------------------------------------------------- model


@dataclass
class Persona:
    id: str
    person: dict           # validated people.json entry
    profile: dict          # merged + sanitized profile (internal: includes style.voice/do/dont)
    videos: tuple[str, ...]  # main-guest videos (+ profile.source_videos) in the index, newest first
    dates: dict[str, str | None] = field(default_factory=dict)
    search_text: str = ""

    @property
    def video_set(self) -> frozenset[str]:
        return frozenset(self.videos)

    @property
    def n_videos(self) -> int:
        return len(self.videos)

    @property
    def featured(self) -> bool:
        return bool(self.profile.get("featured"))

    @property
    def thumb_video_id(self) -> str | None:
        return self.videos[0] if self.videos else None  # newest

    def disclaimer(self) -> dict:
        n = self.n_videos
        return {
            "ko": DISCLAIMER["ko"].format(name=self.person["name"]["ko"], n=n),
            "en": DISCLAIMER["en"].format(name=self.person["name"]["en"], n=n,
                                          interviews="interview" if n == 1 else "interviews"),
        }

    def card(self) -> dict:
        p, pr = self.person, self.profile
        return {
            "id": self.id,
            "name": dict(p["name"]),
            "company": dict(p["company"]),
            "role": dict(p["role"]),
            "kind": p["kind"],
            "channel": p["channel"],
            "n_videos": self.n_videos,
            "featured": self.featured,
            "thumb_video_id": self.thumb_video_id,
            "tagline": dict(pr["tagline"]),
            "topics": [dict(t) for t in pr["topics"][:CARD_TOPICS]],
            "era": dict(pr["era"]),
        }

    def detail(self, video_obj: Callable[[str], dict] | None = None) -> dict:
        pr = self.profile
        return {
            **self.card(),
            "lang": pr["lang"],  # the language the person speaks in their interviews (quotes are in it)
            "bio": dict(pr["bio"]),
            "beliefs": copy.deepcopy(pr["beliefs"]),
            "stories": copy.deepcopy(pr["stories"]),
            "quotes": copy.deepcopy(pr["quotes"][:MAX_QUOTES]),
            "style": {"summary": dict(pr["style"]["summary"])},
            "starters": copy.deepcopy(pr["starters"]),
            "videos": [o for o in (video_obj(v) for v in self.videos) if o] if video_obj is not None else [],
            "disclaimer": self.disclaimer(),
        }

    def prompt_profile(self) -> dict:
        """The full profile for persona_prompts (includes style.voice/do/dont), with the
        identity fields from people.json. A copy: prompt code cannot change the registry."""
        p = copy.deepcopy(self.profile)
        # Every video here is one the persona answers from (main-guest or listed in source_videos),
        # so all of them count as "main" for the prompts, and n_videos matches the Card.
        videos = [{"video_id": v, "main": True, "date": self.dates.get(v)} for v in self.videos]
        p.update(id=self.id, name=dict(self.person["name"]), company=dict(self.person["company"]),
                 role=dict(self.person["role"]), kind=self.person["kind"], aliases=list(self.person["aliases"]),
                 channel=self.person["channel"], videos=videos, source_videos=list(self.videos),
                 n_videos=self.n_videos)
        return p


class PersonaRegistry:
    """Personas that can be listed and asked: eligible people with a profile and at least
    one video in the index. Immutable after load; rebuild it to reload."""

    def __init__(self, personas: list[Persona] | None = None):
        self._by_id: dict[str, Persona] = {p.id: p for p in personas or []}

    def __len__(self) -> int:
        return len(self._by_id)

    def __contains__(self, pid: object) -> bool:
        return isinstance(pid, str) and pid in self._by_id

    def get(self, pid: str) -> Persona | None:
        if not isinstance(pid, str) or not PERSONA_ID_RE.match(pid):
            return None
        return self._by_id.get(pid)

    def all(self) -> list[Persona]:
        return list(self._by_id.values())

    @classmethod
    def load(cls, persona_dir: str, video_dates: dict[str, str | None] | None = None) -> PersonaRegistry:
        """Load from `persona_dir`. `video_dates` maps the index's video ids to their upload
        dates; when given, only videos in it count. A missing or empty folder, or a broken
        people.json, gives an empty registry (logged, never raised)."""
        if not persona_dir or not os.path.isdir(persona_dir):
            return cls()
        data = _read_json(os.path.join(persona_dir, "people.json"), MAX_PEOPLE_BYTES)
        people = data.get("people") if isinstance(data, dict) else None
        if not isinstance(people, list):
            if data is not None:
                log.warning("people.json has no people list; personas off")
            return cls()
        profiles_dir = os.path.join(persona_dir, "profiles")
        out: list[Persona] = []
        seen: set[str] = set()
        skipped = {"invalid": 0, "duplicate": 0, "ineligible": 0, "no_profile": 0, "no_videos": 0}
        for raw in people:
            person = _person(raw)
            if person is None:
                skipped["invalid"] += 1
                continue
            pid = person["id"]
            if pid in seen:
                skipped["duplicate"] += 1
                continue
            seen.add(pid)
            if not person["eligible"]:
                skipped["ineligible"] += 1
                continue
            # pid matched PERSONA_ID_RE: [a-z0-9-] only, so these paths stay inside profiles/.
            prof = _read_json(os.path.join(profiles_dir, f"{pid}.json"), MAX_PROFILE_BYTES)
            if not isinstance(prof, dict):
                skipped["no_profile"] += 1
                continue
            over = _read_json(os.path.join(profiles_dir, f"{pid}.override.json"), MAX_PROFILE_BYTES)
            if isinstance(over, dict):
                prof = deep_merge(prof, over)
            dates = persona_videos(person, prof, video_dates)
            if not dates:
                skipped["no_videos"] += 1
                continue
            profile = sanitize_profile(prof, dates)
            videos = tuple(sorted(dates, key=lambda v: dates[v] or "", reverse=True))
            if not (profile["era"]["first"] and profile["era"]["last"]):
                known = sorted(d for d in dates.values() if d)
                profile["era"] = {"first": profile["era"]["first"] or (known[0] if known else None),
                                  "last": profile["era"]["last"] or (known[-1] if known else None)}
            search = " ".join([*person["name"].values(), *person["aliases"], *person["company"].values()])
            out.append(Persona(pid, person, profile, videos, dates, fold(search)))
        reg = cls(out)
        log.info("personas loaded: %d (skipped %s)", len(reg), ",".join(f"{k}={v}" for k, v in skipped.items()))
        return reg

    def search(self, q: str = "", kind: str = "all", channel: str = "all", sort: str = "featured",
               limit: int = 24, offset: int = 0) -> tuple[int, list[Persona]]:
        """(total, page) for the gallery. q matches name, aliases and company (folded,
        both languages); channel "ko"/"en" also matches people on both channels."""
        items = self.all()
        if kind in KINDS:
            items = [p for p in items if p.person["kind"] == kind]
        if channel in ("ko", "en"):
            items = [p for p in items if p.person["channel"] in (channel, "both")]
        fq = fold(q) if q else ""
        if fq:
            items = [p for p in items if fq in p.search_text]

        def name_key(p: Persona) -> str:
            return fold(p.person["name"]["ko"] or p.person["name"]["en"])

        items.sort(key=name_key)
        if sort == "videos":
            items.sort(key=lambda p: -p.n_videos)
        elif sort == "recent":
            items.sort(key=lambda p: p.profile["era"]["last"] or "", reverse=True)
        elif sort == "featured":
            items.sort(key=lambda p: (not p.featured, -p.n_videos))
        return len(items), items[offset:offset + limit]
