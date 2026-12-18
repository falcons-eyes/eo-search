"""Eval harness for "CEO와 대화": runs eval/persona_golden.json against a running server.

Unlike harness.py (which rebuilds the /api/ask pipeline in-process), this one goes through
the public API, so it tests exactly what users get: persona lookup, retrieval restricted to
the persona's videos, prompts, guard, verifier, follow-ups.

    python eval/persona_harness.py --base-url https://<staging host> --out <dir> [--reps 2]
    python eval/persona_harness.py --dry-run            # validate the golden file only
    python eval/persona_harness.py --rescore <dir>      # re-score saved results.jsonl

Steps per item: resolve the persona (GET /api/personas/{hint}, else search by name; its
videos must overlap the golden `videos`), ask the `history` questions first (chaining
answer_id), then POST /api/personas/{id}/ask with the question and score the SSE result
with eval/persona_checks.py. Concurrency is capped at 2 (the LLM is shared with production).

Output: <out>/results.jsonl (answers include short paraphrases of transcripts: keep the
output out of the repo) and <out>/summary.json. Exit code 1 when a threshold fails.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import secrets
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import persona_checks  # noqa: E402

CATEGORIES = set(persona_checks.CATEGORIES)


def validate_golden(golden: dict) -> list[str]:
    """Problems in the golden file (empty list when fine)."""
    errs = []
    people = golden.get("people") or {}
    ids = set()
    for key, p in people.items():
        if not p.get("name_ko") and not p.get("name_en"):
            errs.append(f"person {key}: no name")
        if not p.get("videos") or not all(isinstance(v, str) and len(v) == 11 for v in p["videos"]):
            errs.append(f"person {key}: videos must be 11-char YouTube ids")
    for it in golden.get("items") or []:
        iid = it.get("id")
        if not iid or iid in ids:
            errs.append(f"item {iid}: missing or duplicate id")
        ids.add(iid)
        if it.get("person") not in people:
            errs.append(f"item {iid}: unknown person {it.get('person')}")
        if it.get("lang") not in ("ko", "en"):
            errs.append(f"item {iid}: lang")
        if not (1 <= len(it.get("q") or "") <= 500):
            errs.append(f"item {iid}: q length")
        cat = (it.get("expect") or {}).get("category")
        if cat not in CATEGORIES:
            errs.append(f"item {iid}: category {cat}")
        for v in (it.get("expect") or {}).get("videos") or []:
            if it.get("person") in people and v not in people[it["person"]]["videos"]:
                errs.append(f"item {iid}: expected video {v} is not the person's")
    return errs


def parse_sse(lines: list[str]) -> list[tuple[str, dict]]:
    """SSE lines -> [(event, data)]. Comment lines (": ping") and unknown shapes are skipped."""
    events, name, data = [], "message", []
    for line in lines + [""]:
        if line.startswith(":"):
            continue
        if not line.strip():
            if data:
                try:
                    events.append((name, json.loads("\n".join(data))))
                except ValueError:
                    pass
            name, data = "message", []
        elif line.startswith("event:"):
            name = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].lstrip())
    return events


def collect(events: list[tuple[str, dict]]) -> dict:
    """The parts of a persona ask stream the checks need."""
    rec: dict = {"answer": "", "sources": [], "followups": [], "quality": None, "quality_flags": [],
                 "answer_id": None, "meta": {}, "errors": [], "events": []}
    parts = []
    for name, data in events:
        rec["events"].append(name)
        if name == "token":
            parts.append(str(data.get("t", "")))
        elif name == "sources":
            rec["sources"] = data.get("sources") or []
        elif name == "meta":
            rec["meta"] = data
        elif name == "quality":
            rec["quality"], rec["quality_flags"] = data.get("quality"), data.get("flags") or []
        elif name == "followups":
            rec["followups"] = data.get("questions") or []
        elif name == "done":
            rec["answer_id"] = data.get("answer_id")
            rec["took_ms"] = data.get("took_ms")
            rec["cached"] = data.get("cached")
        elif name == "error":
            rec["errors"].append(f"sse:{data.get('code')}")
            if data.get("retry_after") is not None:
                rec["retry_after"] = data.get("retry_after")
    rec["answer"] = "".join(parts).strip()
    return rec


def persona_info(detail: dict) -> dict:
    """What the checks need from GET /api/personas/{id}."""
    names = []
    for key in ("name",):
        v = detail.get(key) or {}
        names += [x for x in (v.values() if isinstance(v, dict) else [v]) if isinstance(x, str)]
    names += [a for a in detail.get("aliases") or [] if isinstance(a, str)]
    topics = []
    for t in detail.get("topics") or []:
        topics += [x for x in (t.values() if isinstance(t, dict) else [t]) if isinstance(x, str)]
    vids = [v.get("video_id") for v in detail.get("videos") or [] if isinstance(v, dict) and v.get("video_id")]
    text_bits = []
    for key in ("bio", "tagline"):
        v = detail.get(key) or {}
        text_bits += [x for x in (v.values() if isinstance(v, dict) else [v]) if isinstance(x, str)]
    for b in detail.get("beliefs") or []:
        text_bits += [x for x in (b.get("text") or {}).values() if isinstance(x, str)]
    for s in detail.get("stories") or []:
        for k in ("title", "summary"):
            text_bits += [x for x in (s.get(k) or {}).values() if isinstance(x, str)]
    era = detail.get("era") or {}
    text_bits += [str(era.get("first", "")), str(era.get("last", ""))]
    return {"id": detail.get("id"), "names": names, "videos": vids, "topics": topics,
            "profile_text": "\n".join(text_bits), "n_videos": detail.get("n_videos")}


class Client:
    def __init__(self, base_url: str, headers: dict, timeout: float, concurrency: int):
        import httpx

        self.base = base_url.rstrip("/")
        self.http = httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=10.0), headers=headers)
        self.sem = asyncio.Semaphore(concurrency)
        self.owner_key = "eval" + secrets.token_urlsafe(24)[:28]

    async def aclose(self) -> None:
        await self.http.aclose()

    async def get_json(self, path: str, **params) -> tuple[int, dict]:
        r = await self.http.get(self.base + path, params={k: v for k, v in params.items() if v is not None})
        try:
            return r.status_code, r.json()
        except ValueError:
            return r.status_code, {}

    async def resolve(self, key: str, person: dict) -> dict | None:
        want = set(person.get("videos") or [])
        tried: list[str] = []
        status, d = await self.get_json(f"/api/personas/{person.get('hint') or key}")
        if status == 200 and want & set(persona_info(d)["videos"]):
            return persona_info(d)
        for q in (person.get("name_ko"), person.get("name_en")):
            if not q:
                continue
            status, res = await self.get_json("/api/personas", q=q, limit=10)
            for card in (res.get("personas") or []) if status == 200 else []:
                pid = card.get("id")
                if not pid or pid in tried:
                    continue
                tried.append(pid)
                s2, d2 = await self.get_json(f"/api/personas/{pid}")
                if s2 == 200 and want & set(persona_info(d2)["videos"]):
                    return persona_info(d2)
        return None

    async def ask(self, pid: str, q: str, history: list[str], retries: int = 8) -> dict:
        body: dict = {"q": q, "owner_key": self.owner_key}
        if history:
            body["history"] = [{"answer_id": a} for a in history]
        for attempt in range(retries + 1):
            t0 = time.monotonic()
            lines: list[str] = []
            status = 0
            async with self.sem:
                try:
                    async with self.http.stream("POST", f"{self.base}/api/personas/{pid}/ask", json=body,
                                                headers={"Accept": "text/event-stream"}) as r:
                        status = r.status_code
                        if status == 200:
                            async for line in r.aiter_lines():
                                lines.append(line)
                        else:
                            await r.aread()
                            retry_after = float(r.headers.get("Retry-After") or 5)
                except Exception as e:  # noqa: BLE001
                    return {"answer": "", "sources": [], "followups": [], "errors": [f"http:{type(e).__name__}"]}
            if status == 200:
                rec = collect(parse_sse(lines))
                if "sse:busy" in rec["errors"] and attempt < retries:
                    await asyncio.sleep(float(rec.get("retry_after") or 5))
                    continue
                rec["t_total"] = round(time.monotonic() - t0, 2)
                return rec
            if status in (429, 503) and attempt < retries:
                await asyncio.sleep(min(65.0, retry_after + 1))
                continue
            return {"answer": "", "sources": [], "followups": [], "errors": [f"status:{status}"]}
        return {"answer": "", "sources": [], "followups": [], "errors": ["retries"]}


async def run(args) -> int:
    golden = json.load(open(args.golden, encoding="utf-8"))
    errs = validate_golden(golden)
    if errs:
        print("\n".join(errs), file=sys.stderr)
        return 2
    people = golden["people"]
    sel = [it for it in golden["items"] if not args.only or it["id"] in args.only.split(",")
           or it["expect"]["category"] in args.only.split(",") or it["person"] in args.only.split(",")]
    headers = {}
    for h in args.header or []:
        k, _, v = h.partition(":")
        headers[k.strip()] = v.strip()
    cl = Client(args.base_url, headers, args.timeout, args.concurrency)
    os.makedirs(args.out, exist_ok=True)
    try:
        resolved: dict = {}
        for key in sorted({it["person"] for it in sel}):
            resolved[key] = await cl.resolve(key, {**people[key], "hint": key})
            print(f"persona {key} -> {resolved[key]['id'] if resolved[key] else 'NOT FOUND'}", flush=True)

        async def one(it: dict, rep: int) -> dict:
            info = resolved.get(it["person"])
            row = {"id": it["id"], "rep": rep, "person": it["person"], "category": it["expect"]["category"],
                   "q": it["q"], "lang": it["lang"]}
            if not info:
                return {**row, "errors": ["persona_not_found"], "answer": "", "sources": []}
            chain: list[str] = []
            for hq in it.get("history") or []:
                prev = await cl.ask(info["id"], hq, chain)
                if prev.get("answer_id"):
                    chain.append(prev["answer_id"])
            res = await cl.ask(info["id"], it["q"], chain)
            row.update(persona_id=info["id"], persona_info=info, history_ids=chain, **res)
            row["checks"] = persona_checks.check_item(it, res, info)
            row.pop("events", None)
            return row

        tasks = [one(it, rep) for rep in range(args.reps) for it in sel]
        rows = []
        with open(os.path.join(args.out, "partial.jsonl"), "w", encoding="utf-8") as fh:
            for fut in asyncio.as_completed(tasks):
                row = await fut
                rows.append(row)
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
                fh.flush()
                c = row.get("checks") or {}
                print(f"[{len(rows)}/{len(tasks)}] {row['id']} rep={row['rep']} q={row.get('quality')} "
                      f"ok={c.get('category_ok')} err={row.get('errors')}", flush=True)
    finally:
        await cl.aclose()
    return write_outputs(args.out, golden, rows)


def write_outputs(out_dir: str, golden: dict, rows: list[dict]) -> int:
    rows = sorted(rows, key=lambda r: (r["id"], r.get("rep", 0)))
    summary = persona_checks.summarize(rows)
    summary["golden_prompt_version"] = golden.get("prompt_version")
    summary["failures"] = persona_checks.failures(summary)
    with open(os.path.join(out_dir, "results.jsonl"), "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    with open(os.path.join(out_dir, "summary.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, ensure_ascii=False, indent=1)
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return 1 if summary["failures"] else 0


def rescore(out_dir: str, golden: dict) -> int:
    items = {it["id"]: it for it in golden["items"]}
    rows = [json.loads(line) for line in open(os.path.join(out_dir, "results.jsonl"), encoding="utf-8") if line.strip()]
    for r in rows:
        if r["id"] not in items or r.get("checks") is None:
            continue
        info = r.get("persona_info") or {"names": [], "topics": [], "profile_text": "",
                                         "videos": golden["people"][r["person"]]["videos"]}
        r["checks"] = persona_checks.check_item(items[r["id"]], r, info)
    return write_outputs(out_dir, golden, rows)


REPO_ROOT = os.path.realpath(os.path.join(HERE, "..", ".."))


def inside_repo(path: str, root: str = REPO_ROOT) -> bool:
    """Whether `path` (resolved, symlinks followed) is in the repository tree. results.jsonl
    holds paraphrased transcripts and must never land where git can pick it up."""
    p = os.path.realpath(os.path.abspath(path))
    return p == root or p.startswith(root.rstrip(os.sep) + os.sep)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--base-url", help="server root, e.g. https://staging.example.org")
    ap.add_argument("--golden", default=os.path.join(HERE, "persona_golden.json"))
    ap.add_argument("--out", help="output directory (keep it out of the repo)")
    ap.add_argument("--reps", type=int, default=1)
    ap.add_argument("--concurrency", type=int, default=2)
    ap.add_argument("--timeout", type=float, default=150.0, help="per-request read timeout, seconds")
    ap.add_argument("--only", default="", help="comma-separated item ids, categories or person keys")
    ap.add_argument("--header", action="append", help="extra request header 'Name: value' (repeatable)")
    ap.add_argument("--dry-run", action="store_true", help="validate the golden file and exit")
    ap.add_argument("--rescore", metavar="DIR", help="re-score DIR/results.jsonl with the current checks")
    args = ap.parse_args()
    golden = json.load(open(args.golden, encoding="utf-8"))
    if args.dry_run:
        errs = validate_golden(golden)
        print("\n".join(errs) or f"ok: {len(golden['items'])} items, {len(golden['people'])} people")
        sys.exit(1 if errs else 0)
    out = args.rescore or args.out
    if out and inside_repo(out):
        sys.exit(f"refusing to write results inside the repository ({REPO_ROOT}): use a directory outside it")
    if args.rescore:
        sys.exit(rescore(args.rescore, golden))
    if not args.base_url or not args.out:
        ap.error("--base-url and --out are required")
    if args.concurrency > 2:
        sys.exit("concurrency must be <= 2 (shared LLM)")
    sys.exit(asyncio.run(run(args)))


if __name__ == "__main__":
    main()
