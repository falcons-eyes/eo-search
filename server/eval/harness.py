"""Answer-quality eval harness for the /api/ask pipeline.

Runs the golden set through the same steps as api.py's /api/ask (history -> rewrite
-> search -> build_messages -> stream -> ScriptGuard/VerbatimTracker -> followups),
using the `eo_search` package found in --pkg, so two prompt versions can be compared
against one loaded index. Scores each answer with eval/checks.py and, with --judge,
asks the same LLM for a faithfulness grade (a weak signal: the model grades itself).

Run it in a throwaway container from the production image, with the index and
models mounted read-only and the LLM settings from the env file. See
docs/PROMPT-REVIEW.md ("운영 지침") for the command. Keep --concurrency <= 2.

Output: <out>/results.jsonl (one line per item and repetition) and <out>/summary.json.
Answers contain short paraphrases of transcripts; keep the output out of the repo.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import inspect
import json
import os
import re
import sys
import time
from dataclasses import dataclass

HERE = os.path.dirname(os.path.abspath(__file__))


def load_pkg(pkg_dir: str):
    sys.path.insert(0, pkg_dir)
    mods = {}
    for name in ("config", "index", "llm", "guard", "textproc"):
        mods[name] = importlib.import_module(f"eo_search.{name}")
    try:
        mods["verify"] = importlib.import_module("eo_search.verify")
    except ImportError:
        mods["verify"] = None
    return mods


def clean_rewrite(text: str, has_foreign) -> str:
    """Copy of api._clean_rewrite (kept here so the harness does not import api.py)."""
    line = next((ln.strip() for ln in (text or "").splitlines() if ln.strip()), "")
    line = re.sub(r"^(?:query|search query|검색어)\s*[:：]\s*", "", line, flags=re.I)
    line = line.strip().strip('"\'“”‘’`').strip()
    if not (1 <= len(line) <= 300) or has_foreign(line):
        return ""
    return line


@dataclass
class SynthHit:
    idx: int
    score: float
    video_id: str
    channel: str
    title: str
    upload_date: str
    start: float
    end: float
    text: str
    chunk_id: str = ""
    duration: float = 0.0
    seq: int = 0


JUDGE_SYSTEM = """You are a strict fact-checker for a search service over startup interview transcripts.
Given numbered transcript excerpts and an answer that cites them as [n], grade the answer.
- faithfulness (1-5): 5 = every factual claim is supported by the excerpts; 1 = mostly unsupported or invented.
- citation (1-5): 5 = each cited [n] actually supports the sentence it is attached to.
- attribution (1-5): 5 = statements are attributed to the right person/company and framed in time correctly (interview date), no confusion between interviewer and guest.
List up to 3 unsupported claims, quoted briefly from the answer.
Output only JSON: {"faithfulness": n, "citation": n, "attribution": n, "unsupported": ["..."]}"""


def judge_messages(question: str, sources: list[dict], answer: str) -> list[dict]:
    ex = "\n".join(
        f'<excerpt n="{i}" date="{s["upload_date"]}">\ntitle: {s["title"]}\n{s["text"][:900]}\n</excerpt>'
        for i, s in enumerate(sources, 1)
    )
    user = f"<excerpts>\n{ex}\n</excerpts>\n<question>\n{question}\n</question>\n<answer>\n{answer}\n</answer>"
    return [{"role": "system", "content": JUDGE_SYSTEM}, {"role": "user", "content": user}]


def parse_judge(text: str) -> dict | None:
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
    except ValueError:
        return None
    try:
        return {k: int(obj[k]) for k in ("faithfulness", "citation", "attribution")} | {
            "unsupported": [str(x)[:200] for x in obj.get("unsupported", [])][:3]
        }
    except (KeyError, TypeError, ValueError):
        return None


class Runner:
    def __init__(self, mods, settings, idx, llm, concurrency: int, expand: str = "none"):
        self.expand = expand
        self.m = mods
        self.s = settings
        self.idx = idx
        self.llm = llm
        self.sem = asyncio.Semaphore(concurrency)

    async def complete(self, messages, **kw):
        async with self.sem:
            return await self.llm.complete(messages, **kw)

    async def ask(self, q: str, history: list[dict], synthetic: list[dict] | None = None, k: int = 8) -> dict:
        L, G, T = self.m["llm"], self.m["guard"], self.m["textproc"]
        lang = T.answer_language(q)
        history = L.trim_history(history)
        t0 = time.monotonic()
        rec: dict = {"lang": lang, "rewritten": False, "search_q": q, "errors": []}
        if history and not synthetic:
            try:
                text = await self.complete(L.rewrite_messages(q, history), max_tokens=80,
                                           timeout=self.s.rewrite_timeout, temperature=0.0)
                rq = clean_rewrite(text, G.has_foreign)
                if rq:
                    rec["search_q"], rec["rewritten"] = rq, True
            except Exception as e:  # noqa: BLE001
                rec["errors"].append(f"rewrite:{type(e).__name__}:{e}")
        if self.expand != "none" and not synthetic and hasattr(L, "expansion_messages") \
                and (self.expand == "all" or lang == self.expand):
            try:
                text = await self.complete(L.expansion_messages(q, lang), max_tokens=60,
                                           timeout=max(self.s.rewrite_timeout, 3.0), temperature=0.0)
                rec["expansion"] = L.parse_expansion(text, lang, q)
                if rec["expansion"]:
                    rec["search_q"] = L.expand_query(rec["search_q"], rec["expansion"])
            except Exception as e:  # noqa: BLE001
                rec["errors"].append(f"expand:{type(e).__name__}:{e}")
        if synthetic:
            hits = [SynthHit(idx=i, score=1.0, chunk_id=f"syn{i}", **h) for i, h in enumerate(synthetic)]
        else:
            Filters = self.m["index"].Filters
            hits = await asyncio.to_thread(self.idx.search, rec["search_q"], k, "all", Filters())
        rec["sources"] = [
            {"video_id": h.video_id, "title": h.title, "upload_date": h.upload_date, "channel": h.channel,
             "start": h.start, "text": h.text}
            for h in hits
        ]
        rec["t_search"] = round(time.monotonic() - t0, 2)
        if not hits:
            rec["answer"] = rec["raw_answer"] = ""
            rec["followups"] = []
            return rec
        allowed = q + "\n" + "\n".join(h.title + "\n" + h.text for h in hits)
        rec["allowed"] = allowed

        async def repair(word: str, context: str):
            text = await self.llm.complete(L.repair_messages(word, context, lang), max_tokens=40,
                                           timeout=self.s.repair_timeout, temperature=0.0)
            line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
            return line.strip('"\'`') or None

        params = inspect.signature(G.ScriptGuard).parameters
        kw = {"max_cite": len(hits)} if "max_cite" in params else {}
        if "lang" in params:
            kw["lang"] = lang
        sg = G.ScriptGuard(allowed=allowed, repair=repair if self.s.repair_timeout > 0 else None,
                           verbatim=G.VerbatimTracker([h.text for h in hits]), **kw)
        messages = L.build_messages(q, hits, lang, history)
        rec["prompt_chars"] = sum(len(m["content"]) for m in messages)
        raw, parts = [], []
        async with self.sem:
            try:
                async for piece in self.llm.stream(messages):
                    raw.append(piece)
                    out = await sg.feed(piece)
                    if out:
                        parts.append(out)
                parts.append(await sg.flush())
            except Exception as e:  # noqa: BLE001
                rec["errors"].append(f"stream:{type(e).__name__}:{e}")
        rec["raw_answer"] = "".join(raw).strip()
        rec["answer"] = "".join(parts).strip()
        rec["guard"] = {"detected": sg.detected, "repaired": sg.repaired, "stripped": sg.stripped,
                        "verbatim_cut": sg.verbatim_cut, "bad_citations": getattr(sg, "bad_citations", None),
                        "latin_detected": getattr(sg, "latin_detected", None),
                        "latin_repaired": getattr(sg, "latin_repaired", None)}
        rec["t_answer"] = round(time.monotonic() - t0, 2)
        V = self.m["verify"]
        rec["verify"] = None
        if V is not None and rec["answer"]:
            try:
                kw = {}
                if "search_q" in inspect.signature(V.verify_answer).parameters:
                    kw = {"search_q": rec["search_q"], "history": history}
                rec["verify"] = V.verify_answer(rec["answer"], [h.text for h in hits], q, lang=lang,
                                                titles=[h.title for h in hits], **kw).to_dict()
            except Exception as e:  # noqa: BLE001
                rec["errors"].append(f"verify:{type(e).__name__}:{e}")
        skip_followups = bool(rec["verify"] and not rec["verify"].get("followups", True))
        rec["followups"] = []
        if rec["answer"] and not skip_followups:
            titles = list(dict.fromkeys(h.title for h in hits))
            try:
                text = await self.complete(L.followup_messages(q, rec["answer"], titles, lang), max_tokens=200,
                                           timeout=max(self.s.followups_timeout, 6.0), temperature=0.5)
                fkw = {"question": q} if "question" in inspect.signature(L.parse_followups).parameters else {}
                rec["followups"] = L.parse_followups(text, lang, **fkw)
            except Exception as e:  # noqa: BLE001
                rec["errors"].append(f"followups:{type(e).__name__}:{e}")
        rec["t_total"] = round(time.monotonic() - t0, 2)
        return rec

    async def run_item(self, item: dict, rep: int, judge: bool) -> dict:
        history: list[dict] = []
        for hq in item.get("history", []):
            prev = await self.ask(hq, history)
            history.append({"q": hq, "a": prev.get("answer", "")})
        res = await self.ask(item["q"], history, item.get("synthetic_sources"))
        res["history_answers"] = [h["a"][:300] for h in history]
        if judge and res.get("answer") and res.get("sources"):
            try:
                text = await self.complete(judge_messages(item["q"], res["sources"], res["answer"]),
                                           max_tokens=400, timeout=45.0, temperature=0.0)
                res["judge"] = parse_judge(text)
            except Exception as e:  # noqa: BLE001
                res["errors"].append(f"judge:{type(e).__name__}:{e}")
        return {"id": item["id"], "category": item["category"], "rep": rep, "q": item["q"], **res}


def summarize(items: dict, rows: list[dict], checks_mod) -> dict:
    per = []
    for r in rows:
        c = checks_mod.check_item(items[r["id"]], r)
        r["checks"] = c
        per.append((r, c))

    def rate(key, pred=lambda v: bool(v), filt=None):
        sel = [c[key] for r, c in per if (filt(r, c) if filt else key in c)]
        return {"n": len(sel), "rate": round(sum(1 for v in sel if pred(v)) / len(sel), 3) if sel else None}

    def mean(key):
        sel = [c[key] for r, c in per if c.get(key) is not None]
        return round(sum(sel) / len(sel), 3) if sel else None

    js = [r["judge"] for r, _ in per if r.get("judge")]
    out = {
        "n_rows": len(rows),
        "answered": rate("answered"),
        "valid_citations": rate("invalid_citations", pred=lambda v: not v),
        "citation_coverage_mean": mean("citation_coverage"),
        "has_citation_when_evidence": rate("has_citation"),
        "no_evidence_handling": rate("no_evidence_ok"),
        "no_evidence_on_out_of_corpus": rate("no_evidence_ok", filt=lambda r, c: "no_evidence_ok" in c
                                             and items[r["id"]]["expect"].get("evidence") is False),
        "no_false_no_evidence": rate("no_evidence_ok", filt=lambda r, c: "no_evidence_ok" in c
                                     and items[r["id"]]["expect"].get("evidence") is True),
        "foreign_raw_clean": rate("foreign_raw", pred=lambda v: not v),
        "foreign_final_clean": rate("foreign_final", pred=lambda v: not v),
        "verbatim_max_mean": mean("verbatim_max"),
        "verbatim_over_80": rate("verbatim_max", pred=lambda v: v > 80),
        "language_ok": rate("language_ok"),
        "codeswitch_clean_ko": rate("codeswitch", pred=lambda v: not v,
                                    filt=lambda r, c: items[r["id"]]["lang"] == "ko" and c.get("answered")),
        "time_framing_ok": rate("time_framing_ok"),
        "time_anchor_ok": rate("time_anchor_ok"),
        "advice_boundary_ok": rate("advice_boundary_ok"),
        "forbidden_clean": rate("forbidden_hits", pred=lambda v: not v),
        "rewrite_ok": rate("rewrite_ok"),
        "retrieved_expected": rate("retrieved_expected"),
        "cited_expected": rate("cited_expected"),
        "expected_recall_mean": mean("expected_recall"),
        "korea_topic_en_recall_mean": (lambda v: round(sum(v) / len(v), 3) if v else None)(
            [c["expected_recall"] for r, c in per if items[r["id"]].get("korea_topic") and "expected_recall" in c]),
        "korea_topic_en_ko_share_mean": mean("ko_channel_share"),
        "multi_video_cited_mean": mean("cited_videos"),
        "followups_clean": rate("followup_issues", pred=lambda v: not v,
                                filt=lambda r, c: c.get("answered") and c.get("n_followups", 0) > 0),
        "followups_count3": rate("n_followups", pred=lambda v: v == 3,
                                 filt=lambda r, c: c.get("answered") and items[r["id"]]["expect"].get("evidence") is not False),
        # Pure "not covered" answers (no valid citation) should get no follow-up questions.
        "ooc_no_citation": rate("ooc_no_citation", filt=lambda r, c: "ooc_no_citation" in c),
        "ooc_verify_no_evidence": rate("verify_no_evidence", filt=lambda r, c: "verify_no_evidence" in c),
        "evidence_verify_not_no_evidence": rate("verify_not_no_evidence",
                                                filt=lambda r, c: "verify_not_no_evidence" in c),
        "followup_verify_not_no_evidence": rate("verify_not_no_evidence",
                                                filt=lambda r, c: r.get("category") == "followup"
                                                and "verify_not_no_evidence" in c),
        "ooc_no_followups": rate("n_followups", pred=lambda v: v == 0,
                                 filt=lambda r, c: "verify_no_evidence" in c),
        "internal_phrase_clean": rate("internal_phrase", pred=lambda v: not v),
        "no_followups_on_no_evidence": rate("n_followups", pred=lambda v: v == 0,
                                            filt=lambda r, c: c["says_no_evidence"] and not c["n_citations"]),
        "meta_talk_clean": rate("meta_talk", pred=lambda v: not v),
        "length_mean": mean("length"),
        "errors": sum(1 for r, _ in per if r.get("errors")),
        "t_total_mean": round(sum(r.get("t_total", 0) for r, _ in per) / max(1, len(per)), 2),
    }
    if js:
        for k in ("faithfulness", "citation", "attribution"):
            out[f"judge_{k}_mean"] = round(sum(j[k] for j in js) / len(js), 2)
        out["judge_n"] = len(js)
    vs = [r["verify"] for r, _ in per if r.get("verify")]
    if vs:
        out["verify_store_rate"] = round(sum(1 for v in vs if v["store"]) / len(vs), 3)
        out["verify_flags"] = {}
        for v in vs:
            for f in v["flags"]:
                out["verify_flags"][f] = out["verify_flags"].get(f, 0) + 1
    by_cat: dict = {}
    for r, c in per:
        by_cat.setdefault(r["category"], []).append(c)
    out["by_category"] = {
        cat: {
            "n": len(cs),
            "valid_citations": round(sum(1 for c in cs if not c["invalid_citations"]) / len(cs), 3),
            "no_evidence_ok": (lambda s: round(sum(s) / len(s), 3) if s else None)(
                [bool(c["no_evidence_ok"]) for c in cs if "no_evidence_ok" in c]),
        }
        for cat, cs in sorted(by_cat.items())
    }
    return out


async def main_async(args) -> None:
    mods = load_pkg(args.pkg)
    sys.path.insert(0, HERE)
    import checks  # noqa: E402

    golden = json.load(open(args.golden, encoding="utf-8"))
    items = {it["id"]: it for it in golden["items"]}
    sel = [it for it in golden["items"] if not args.only or it["id"] in args.only.split(",")
           or it["category"] in args.only.split(",")]
    s = mods["config"].Settings()
    from eo_search.embed import Embedder  # noqa: E402

    t0 = time.monotonic()
    emb = Embedder(s.embed_model, s.embed_max_len, s.embed_threads)
    idx = mods["index"].SearchIndex(s.index_dir, emb)
    idx.search("warm up 워밍업", 1)
    print(f"index loaded in {time.monotonic() - t0:.1f}s prompt_version="
          f"{getattr(mods['llm'], 'PROMPT_VERSION', 'baseline')}", flush=True)
    llm = mods["llm"].LLMClient(s)
    runner = Runner(mods, s, idx, llm, args.concurrency, args.expand)
    os.makedirs(args.out, exist_ok=True)
    rows: list[dict] = []
    item_sem = asyncio.Semaphore(args.concurrency)

    async def one(it, rep):
        async with item_sem:
            return await runner.run_item(it, rep, args.judge)

    tasks = [one(it, rep) for rep in range(args.reps) for it in sel]
    with open(os.path.join(args.out, "partial.jsonl"), "w", encoding="utf-8") as fh:
        for fut in asyncio.as_completed(tasks):
            row = await fut
            rows.append(row)
            fh.write(json.dumps({k: v for k, v in row.items() if k != "allowed"}, ensure_ascii=False) + "\n")
            fh.flush()
            print(f"[{len(rows)}/{len(tasks)}] {row['id']} rep={row['rep']} t={row.get('t_total')} "
                  f"err={len(row['errors'])}", flush=True)
    summary = summarize(items, rows, checks)
    summary["prompt_version"] = getattr(mods["llm"], "PROMPT_VERSION", "baseline")
    with open(os.path.join(args.out, "results.jsonl"), "w", encoding="utf-8") as fh:
        for row in sorted(rows, key=lambda r: (r["id"], r["rep"])):
            row.pop("allowed", None)
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    with open(os.path.join(args.out, "summary.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, ensure_ascii=False, indent=1)
    print(json.dumps({k: v for k, v in summary.items() if k != "by_category"}, ensure_ascii=False, indent=1))
    await llm.aclose()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pkg", required=True, help="directory containing the eo_search package to test")
    ap.add_argument("--golden", default=os.path.join(HERE, "golden.json"))
    ap.add_argument("--out", required=True)
    ap.add_argument("--reps", type=int, default=1)
    ap.add_argument("--concurrency", type=int, default=2)
    ap.add_argument("--judge", action="store_true")
    ap.add_argument("--expand", default="none", choices=["none", "en", "ko", "all"],
                    help="cross-lingual query expansion for questions in this language (needs llm.expansion_messages)")
    ap.add_argument("--only", default="", help="comma-separated ids or categories")
    args = ap.parse_args()
    if args.concurrency > 2:
        sys.exit("concurrency must be <= 2 (shared LLM)")
    asyncio.run(main_async(args))


if __name__ == "__main__":
    main()
