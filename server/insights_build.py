"""Build {persona_dir}/insights.json: debate stances, dated journey stories and the companies
each person names, one LLM pass per person over the profile "CEO와 대화" already shows.

Nothing new is said about anyone: a stance must cite one profile item (belief, story or
quote) that has a playable scene; a story's year must be written in that story or in the
transcript at its scene; a company must be named in the person's own bio or stories. Items
that fail a check are dropped, not repaired. Results per person are cached in
{work_dir}/insights/<id>.json, so a rerun only asks about people not done yet (--force redoes).

Heavy-ish (one LLM call per person plus a check per stance): run it on a separate job host,
not on the small serving box.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from eo_search.config import get_settings  # noqa: E402
from eo_search.index import SearchIndex  # noqa: E402
from eo_search.personas import PersonaRegistry  # noqa: E402
from eo_search.viz import AXES, AXES_BY_ID, ORG_RELS, STAGE_IDS, YEAR_MAX, YEAR_MIN, _clean_person  # noqa: E402

PROMPT_VERSION = 5
SCENE_CHARS = 700


def log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)


SYSTEM = (
    "You read the interview profile of one founder/CEO/investor (from EO startup interviews) and "
    "classify what is ALREADY in it. You never add facts and you never stretch.\n"
    "Return JSON only:\n"
    '{"stances": [{"axis": "<axis id>", "side": "left|right|both", "strength": 1|2, "item": "<B or Q id>", '
    '"phrase": "<exact words copied from that item, 4-20 words>"}],\n'
    ' "stories": [{"item": "<S id>", "stage": "<stage>", "year": <int or null>}],\n'
    ' "orgs": [{"ko": "<Korean name or empty>", "en": "<English name or empty>", "rel": "founded|worked|invested|studied|acquired|backed"}]}\n'
    "STANCES: an axis gets a stance ONLY if one B or Q item (an opinion, never an S story) is directly ABOUT that "
    "axis's topic and plainly takes a side. Each axis lists what does NOT count; respect it. "
    "Read the LEFT and RIGHT text of the axis carefully and pick the side the item actually argues for; "
    "'both' only when the item explicitly says both matter. strength 2 = says it strongly, 1 = leans. "
    "Copy 'phrase' verbatim from the item text (same language, same words) so it can be checked. "
    "Related-but-different topics do not count (e.g. being an immigrant is not 'global from day one'; "
    "trusting employees is not 'hire fast'; teamwork culture is not 'co-founders are a must'). "
    "Most people have 0-2 stances. When unsure, leave the axis out.\n"
    "STORIES: for every S item, its stage: before (life/career before founding), founding (starting the company), "
    "pivot (changing product/market), crisis (near-death, layoffs, failure), funding (raising money), growth "
    "(scaling, hiring, expansion), exit (acquisition/IPO), after (what came after an exit or leaving). year = the "
    "4-digit year the story happened ONLY if that year is written in the story or its scene text; else null.\n"
    "ORGS: companies, investors, schools or employers that the BIO or STORY text names, with the person's relation "
    "(founded / worked at / invested in / studied at / acquired = this org bought the person's company; "
    "a company that bought theirs is 'acquired', NOT 'founded'; backed = this org invested in or accelerated "
    "the person's company, e.g. Y Combinator or a VC that funded them, NOT 'worked'). Give the common brand name in both languages when you know "
    "it (e.g. ko 토스, en Toss); copy the name as written for the language of the text. Being interviewed by, "
    "pitching to or competing with an org is not a relation. Max 10.\n"
    "Write nothing outside the JSON."
)


def axes_text() -> str:
    return "\n".join(f"- {a.id}: LEFT = {a.left[1]} / RIGHT = {a.right[1]} ({a.hint})" for a in AXES)


def build_input(index: SearchIndex, p) -> tuple[str, dict[str, dict], str]:
    """(user message, items by id, text the orgs must come from)."""
    pr = p.profile
    lang = pr.get("lang") or "ko"
    items: dict[str, dict] = {}
    lines = [f"PERSON: {p.person['name'].get(lang) or p.person['name']['ko']} "
             f"({p.person['company'].get(lang) or ''}, {p.person['role'].get(lang) or ''})",
             f"BIO: {(pr.get('bio') or {}).get(lang) or ''}", "", "AXES:", axes_text(), "", "ITEMS:"]
    vset = p.video_set
    for i, b in enumerate(pr.get("beliefs") or []):
        if b.get("video_id") in vset:
            items[f"B{i}"] = {"ref": f"b:{i}", "kind": "b", "b": b}
            lines.append(f"B{i}: {(b.get('text') or {}).get(lang) or ''}")
    for i, s in enumerate(pr.get("stories") or []):
        if s.get("video_id") in vset:
            scene = scene_text(index, s.get("video_id"), s.get("start"))
            items[f"S{i}"] = {"ref": f"s:{i}", "kind": "s", "s": s, "scene": scene}
            title = (s.get("title") or {}).get(lang) or ""
            summ = (s.get("summary") or {}).get(lang) or ""
            lines.append(f"S{i}: {title} — {summ}\n    SCENE: {scene}")
    for i, q in enumerate(pr.get("quotes") or []):
        if q.get("video_id") in vset:
            items[f"Q{i}"] = {"ref": f"q:{i}", "kind": "q", "q": q}
            lines.append(f"Q{i}: \"{q.get('text') or ''}\"")
    return "\n".join(lines), items, org_source(p)


def org_source(p) -> str:
    """The person's own text an organization name has to appear in: bio, stories, company."""
    pr = p.profile
    return " ".join([json.dumps(pr.get("bio") or {}, ensure_ascii=False)]
                    + [json.dumps({k: s.get(k) for k in ("title", "summary")}, ensure_ascii=False)
                       for s in pr.get("stories") or []]
                    + [p.person["company"].get("ko") or "", p.person["company"].get("en") or ""])


def attest_orgs(people: dict[str, dict], corpus: str) -> int:
    """Blank any org spelling that no profile anywhere uses (a translated guess such as an invented
    English brand name); drop the org when neither spelling is left. Returns how many spellings went."""
    low = corpus.casefold()
    gone = 0
    for rec in people.values():
        kept = []
        for o in rec["orgs"]:
            for k in ("ko", "en"):
                if o[k] and o[k].casefold() not in low:
                    o[k] = ""
                    gone += 1
            if o["ko"] or o["en"]:
                kept.append(o)
        rec["orgs"] = kept
    return gone


def scene_text(index: SearchIndex, vid: str | None, start) -> str:
    rows = index.video_chunks.get(vid or "")
    if rows is None or not len(rows):
        return ""
    st = float(start or 0)
    inside = [r for r in rows if index.starts[r] <= st < index.ends[r]]
    best = inside[0] if inside else min(rows, key=lambda r: abs(index.starts[r] - st))
    txt = " ".join(index.texts[int(best)].split())
    return txt[:SCENE_CHARS]


def _norm(x: str) -> str:
    return re.sub(r"[\s\"'“”‘’.,!?…·]+", "", x).casefold()


def item_text(it: dict) -> str:
    if it["kind"] == "q":
        return it["q"].get("text") or ""
    if it["kind"] == "b":
        return json.dumps(it["b"].get("text") or {}, ensure_ascii=False)
    return json.dumps({k: it["s"].get(k) for k in ("title", "summary")}, ensure_ascii=False)


def phrase_in(phrase, it: dict) -> bool:
    """The quoted phrase must really be in the cited item (spacing and punctuation aside)."""
    if not isinstance(phrase, str) or len(_norm(phrase)) < 6:
        return False
    return _norm(phrase) in _norm(item_text(it))


def check(obj, items: dict[str, dict], org_text: str) -> tuple[dict, dict]:
    """(clean record for insights.json, counts of dropped things)."""
    dropped = {"stance": 0, "story_year": 0, "story": 0, "org": 0}
    stances = {}
    for st in obj.get("stances") or [] if isinstance(obj, dict) else []:
        if not isinstance(st, dict):
            continue
        aid, item, side = st.get("axis"), st.get("item"), st.get("side")
        try:
            strength = int(st.get("strength"))
        except (TypeError, ValueError):
            strength = 0
        if aid not in AXES_BY_ID or item not in items or item[:1] not in ("B", "Q") \
                or side not in ("left", "right", "both") \
                or strength not in (1, 2) or aid in stances or not phrase_in(st.get("phrase"), items[item]):
            dropped["stance"] += 1
            continue
        pos = 0 if side == "both" else (-strength if side == "left" else strength)
        stances[aid] = {"pos": pos, "ref": items[item]["ref"]}
    stories = []
    seen = set()
    for ev in obj.get("stories") or [] if isinstance(obj, dict) else []:
        if not isinstance(ev, dict):
            continue
        item, stage = ev.get("item"), ev.get("stage")
        if item not in items or not item.startswith("S") or stage not in STAGE_IDS or item in seen:
            dropped["story"] += 1
            continue
        seen.add(item)
        year = ev.get("year")
        if year is not None:
            try:
                year = int(year)
            except (TypeError, ValueError):
                year = None
            it = items[item]
            hay = json.dumps(it["s"].get("title"), ensure_ascii=False) + json.dumps(it["s"].get("summary"), ensure_ascii=False) + it["scene"]
            if year is None or not (YEAR_MIN <= year <= YEAR_MAX) or not re.search(rf"(?<!\d){year}(?!\d)", hay):
                if year is not None:
                    dropped["story_year"] += 1
                year = None
        stories.append({"ref": items[item]["ref"], "stage": stage, "year": year})
    orgs = []
    low = org_text.casefold()
    for o in obj.get("orgs") or [] if isinstance(obj, dict) else []:
        if not isinstance(o, dict) or o.get("rel") not in ORG_RELS:
            dropped["org"] += 1
            continue
        ko, en = str(o.get("ko") or "").strip(), str(o.get("en") or "").strip()
        # At least one spelling must be in the person's own text.
        if not ((ko and ko.casefold() in low) or (en and en.casefold() in low)):
            dropped["org"] += 1
            continue
        orgs.append({"ko": ko, "en": en, "rel": o["rel"]})
    rec = _clean_person({"stances": stances, "stories": stories, "orgs": orgs})
    return rec, dropped


async def ask(llm, user: str) -> dict | None:
    from eo_search.llm import LLMError

    for attempt in range(3):
        try:
            raw = await llm.complete([{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}],
                                     max_tokens=1800, timeout=180.0, temperature=0.1)
        except LLMError as e:
            log(f"  call failed ({type(e).__name__}); retry {attempt + 1}")
            await asyncio.sleep(5 * (attempt + 1))
            continue
        m = re.search(r"\{.*\}", raw or "", re.S)
        try:
            obj = json.loads(m.group(0)) if m else None
        except ValueError:
            obj = None
        if isinstance(obj, dict):
            return obj
        log(f"  unparsable answer; retry {attempt + 1}")
    return None


JUDGE = (
    "You check one classification strictly. Given a debate QUESTION (LEFT vs RIGHT, with what does NOT count) "
    "and a short text from a founder interview, decide whether the TEXT ITSELF gives an opinion on exactly that "
    "question, and if so which side. Answer 'neither' when the text is about a related but different topic "
    "(anything under NOT), describes events without arguing, or when you would have to infer or stretch. "
    "Most texts are 'neither'. Reply with one word: left, right, both or neither."
)


async def judge(llm, axis, text: str) -> str | None:
    from eo_search.llm import LLMError

    user = f"QUESTION: {axis.hint}\nLEFT: {axis.left[1]}\nRIGHT: {axis.right[1]}\n\nTEXT: {text}"
    for attempt in range(3):
        try:
            raw = await llm.complete([{"role": "system", "content": JUDGE}, {"role": "user", "content": user}],
                                     max_tokens=300, timeout=90.0, temperature=0.0)
        except LLMError:
            await asyncio.sleep(3 * (attempt + 1))
            continue
        m = re.search(r"\b(left|right|both|neither)\b", (raw or "").casefold())
        if m:
            return m.group(1)
    return None


async def run(args) -> int:
    from eo_search.llm import LLMClient

    s = get_settings()
    index = SearchIndex(args.index_dir, None)
    dates = {vid: v.get("upload_date") or None for vid, v in index.videos.items()}
    reg = PersonaRegistry.load(args.persona_dir, dates)
    people = reg.all()
    if args.only:
        want = set(args.only.split(","))
        people = [p for p in people if p.id in want]
    if args.limit:
        people = people[: args.limit]
    work = os.path.join(args.work_dir, "insights")
    os.makedirs(work, exist_ok=True)
    llm = LLMClient(s)
    if not llm.configured:
        log("LLM not configured")
        return 1
    sem = asyncio.Semaphore(args.concurrency)
    totals = {"done": 0, "cached": 0, "failed": 0, "stance": 0, "judged": 0, "story_year": 0, "story": 0, "org": 0}

    async def one(p):
        path = os.path.join(work, f"{p.id}.json")
        if not args.force and os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as f:
                    if json.load(f).get("prompt_version") == PROMPT_VERSION:
                        totals["cached"] += 1
                        return
            except (OSError, ValueError):
                pass
        user, items, org_text = build_input(index, p)
        if not items:
            return
        async with sem:
            obj = await ask(llm, user)
        if obj is None:
            totals["failed"] += 1
            log(f"{p.id}: failed")
            return
        rec, dropped = check(obj, items, org_text)
        # Second, independent look at every stance: keep it only when the judge agrees on the side.
        by_ref = {it["ref"]: it for it in items.values()}
        for aid, st in list(rec["stances"].items()):
            side = "both" if st["pos"] == 0 else ("left" if st["pos"] < 0 else "right")
            async with sem:
                verdict = await judge(llm, AXES_BY_ID[aid], item_text(by_ref[st["ref"]]))
            if verdict != side:
                del rec["stances"][aid]
                dropped["judged"] = dropped.get("judged", 0) + 1
        for k, v in dropped.items():
            totals[k] += v
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"prompt_version": PROMPT_VERSION, **rec}, f, ensure_ascii=False)
        os.replace(tmp, path)
        totals["done"] += 1
        if totals["done"] % 25 == 0:
            log(f"{totals['done']} done")

    try:
        await asyncio.gather(*(one(p) for p in people))
    finally:
        await llm.aclose()
    log(f"asked {totals['done']}, cached {totals['cached']}, failed {totals['failed']}; dropped "
        f"stances {totals['stance']} (+{totals['judged']} by the judge), story years {totals['story_year']}, stories {totals['story']}, orgs {totals['org']}")

    # Assemble from every cached record of a live person.
    out = {}
    for p in reg.all():
        path = os.path.join(work, f"{p.id}.json")
        try:
            with open(path, encoding="utf-8") as f:
                rec = json.load(f)
        except (OSError, ValueError):
            continue
        if rec.get("prompt_version") == PROMPT_VERSION:
            out[p.id] = _clean_person(rec)
    gone = attest_orgs(out, " ".join(org_source(p) for p in reg.all()))
    log(f"org spellings found in no profile, blanked: {gone}")
    n_st = sum(len(r["stances"]) for r in out.values())
    n_dated = sum(1 for r in out.values() for e in r["stories"] if e["year"])
    n_org = sum(len(r["orgs"]) for r in out.values())
    log(f"{len(out)} people: {n_st} stances, {n_dated} dated stories, {n_org} org mentions")
    if args.dry_run:
        return 0
    body = {"version": 1, "prompt_version": PROMPT_VERSION,
            "built_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "people": out}
    dst = os.path.join(args.persona_dir, "insights.json")
    tmp = dst + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(body, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, dst)
    log(f"wrote {dst}")
    return 0


def main(argv: list[str] | None = None) -> int:
    s = get_settings()
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--persona-dir", default=s.persona_dir)
    ap.add_argument("--index-dir", default=s.index_dir)
    ap.add_argument("--work-dir", default=os.environ.get("PERSONA_WORK_DIR", "/personas-work"))
    ap.add_argument("--only", default="", help="comma-separated persona ids")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--concurrency", type=int, default=3)
    ap.add_argument("--force", action="store_true", help="ask again even when a cached record exists")
    ap.add_argument("--dry-run", action="store_true", help="ask and cache, but do not write insights.json")
    return asyncio.run(run(ap.parse_args(argv)))


if __name__ == "__main__":
    raise SystemExit(main())
