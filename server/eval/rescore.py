"""Re-score saved eval results with the current checks and print a before/after table.

    python eval/rescore.py OUT_DIR [OUT_DIR2 ...]

Each OUT_DIR holds results.jsonl from harness.py. Writes OUT_DIR/summary.json again and
prints the main metrics side by side (first column = first directory).
"""

from __future__ import annotations

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import checks  # noqa: E402
from harness import summarize  # noqa: E402

ROWS = [
    ("answered", "rate"), ("valid_citations", "rate"), ("citation_coverage_mean", None),
    ("has_citation_when_evidence", "rate"), ("no_evidence_on_out_of_corpus", "rate"),
    ("no_false_no_evidence", "rate"), ("foreign_raw_clean", "rate"), ("foreign_final_clean", "rate"),
    ("codeswitch_clean_ko", "rate"), ("language_ok", "rate"), ("verbatim_max_mean", None),
    ("verbatim_over_80", "rate"), ("time_framing_ok", "rate"), ("time_anchor_ok", "rate"), ("advice_boundary_ok", "rate"),
    ("forbidden_clean", "rate"), ("rewrite_ok", "rate"), ("retrieved_expected", "rate"),
    ("cited_expected", "rate"), ("expected_recall_mean", None), ("korea_topic_en_recall_mean", None),
    ("korea_topic_en_ko_share_mean", None), ("multi_video_cited_mean", None), ("followups_clean", "rate"),
    ("followups_count3", "rate"), ("no_followups_on_no_evidence", "rate"), ("ooc_no_citation", "rate"), ("ooc_verify_no_evidence", "rate"),
    ("evidence_verify_not_no_evidence", "rate"), ("followup_verify_not_no_evidence", "rate"), ("ooc_no_followups", "rate"), ("internal_phrase_clean", "rate"), ("meta_talk_clean", "rate"), ("length_mean", None), ("judge_faithfulness_mean", None),
    ("judge_citation_mean", None), ("judge_attribution_mean", None), ("t_total_mean", None),
]


def main() -> None:
    golden = json.load(open(os.path.join(HERE, "golden.json"), encoding="utf-8"))
    items = {it["id"]: it for it in golden["items"]}
    sums = []
    for d in sys.argv[1:]:
        rows = [json.loads(line) for line in open(os.path.join(d, "results.jsonl"), encoding="utf-8")]
        rows = [r for r in rows if r["id"] in items]
        s = summarize(items, rows, checks)
        old = os.path.join(d, "summary.json")
        if os.path.exists(old):
            s["prompt_version"] = json.load(open(old, encoding="utf-8")).get("prompt_version")
        with open(old, "w", encoding="utf-8") as fh:
            json.dump(s, fh, ensure_ascii=False, indent=1)
        sums.append(s)
    print("| metric | " + " | ".join(os.path.basename(d.rstrip("/")) for d in sys.argv[1:]) + " |")
    print("|---|" + "---|" * len(sums))
    for key, kind in ROWS:
        cells = []
        for s in sums:
            v = s.get(key)
            if isinstance(v, dict):
                cells.append(f"{v['rate']} (n={v['n']})" if v["rate"] is not None else "-")
            else:
                cells.append("-" if v is None else str(v))
        print(f"| {key} | " + " | ".join(cells) + " |")


if __name__ == "__main__":
    main()
