"""Paraphrased policy retrieval ablation: BM25-only vs Hybrid (BM25 + Qwen3-Embedding-8B RRF).

Measures Hit@1, Hit@3, Hit@5, MRR@5, and latency on 15 paraphrased operational queries
where lexical overlap with section headings is intentionally low.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import Settings
from app.retrieval import PolicyRetriever

RETRIEVAL_QUERIES = [
    ("R01", "Which rule wins when two return clauses contradict each other?", ["POL-01 §1.2"]),
    ("R02", "How are fractional paise handled when deducting a handling charge?", ["POL-02 §1.2"]),
    ("R03", "Do corporate VIP members pay a penalty if they send something back after three weeks?", ["POL-03 §2.1"]),
    ("R04", "Can someone get money back automatically if their account is flagged by risk ops?", ["POL-04 §1.1"]),
    ("R05", "What happens when a single purchase costs more than forty thousand rupees?", ["POL-04 §1.2"]),
    ("R06", "A customer broke open a gadget in Germany ten days after receiving it — allowed?", ["POL-06 §2.1"]),
    ("R07", "Opened laptop in Bangalore five days after delivery, customer changed mind", ["POL-01 §3.2"]),
    ("R08", "Hardware stopped working two months after arrival, QA confirmed factory fault", ["POL-05 §1.1"]),
    ("R09", "Shopper claims item arrived broken in chat but QA hasn't verified it yet", ["POL-07 §1.3"]),
    ("R10", "QA confirmed item was faulty — do we also pay back the delivery charge?", ["POL-07 §1.2"]),
    ("R11", "Warehouse packed the parcel already, carrier hasn't picked it up yet — can we stop it?", ["POL-08 §1.1"]),
    ("R12", "Courier lost the box completely before reaching the doorstep", ["POL-09 §2.1"]),
    ("R13", "Parcel is still moving on the road ten days past the promised arrival date", ["POL-09 §2.2"]),
    ("R14", "Order already got a partial payout in the legacy system — should we refund again?", ["POL-10 §1.1"]),
    ("R15", "New December rule reducing the late return deduction and shrinking gadget window", ["ADD-2026-12 §1.1", "ADD-2026-12 §1.2"]),
]


def evaluate_mode(retriever: PolicyRetriever, mode: str) -> dict:
    r1 = r3 = r5 = 0
    mrr_sum = 0.0
    latencies = []
    details = []
    for qid, query, expected in RETRIEVAL_QUERIES:
        t0 = time.perf_counter()
        out = retriever.search(query, mode=mode, top_k=5)
        ms = round((time.perf_counter() - t0) * 1000, 2)
        latencies.append(ms)
        ranked = [h["section_id"] for h in out["hits"]]
        hit_rank = None
        for idx, sid in enumerate(ranked, start=1):
            if sid in expected:
                hit_rank = idx
                break
        if hit_rank == 1:
            r1 += 1
        if hit_rank is not None and hit_rank <= 3:
            r3 += 1
        if hit_rank is not None and hit_rank <= 5:
            r5 += 1
        if hit_rank is not None:
            mrr_sum += 1.0 / hit_rank
        details.append({
            "id": qid, "expected": expected, "top5": ranked, "hit_rank": hit_rank, "ms": ms,
            "effective_mode": out["effective_mode"], "fallback_used": out["fallback_used"],
            "fallback_reason": out.get("fallback_reason"),
        })

    n = len(RETRIEVAL_QUERIES)
    return {
        "mode": mode,
        "queries": n,
        "fallback_count": sum(d["fallback_used"] for d in details),
        "effective_mode_counts": {m: sum(d["effective_mode"] == m for d in details)
                                  for m in sorted({d["effective_mode"] for d in details})},
        "hit_at_1": round(r1 / n, 4),
        "hit_at_3": round(r3 / n, 4),
        "hit_at_5": round(r5 / n, 4),
        "mrr_at_5": round(mrr_sum / n, 4),
        "avg_latency_ms": round(sum(latencies) / n, 2),
        "details": details,
    }


def main() -> None:
    settings = Settings.from_env()
    retriever = PolicyRetriever(
        settings.kb_dir,
        embedding_base_url=settings.embedding_base_url,
        embedding_api_key=settings.embedding_api_key,
        embedding_model=settings.embedding_model,
    )
    bm25_res = evaluate_mode(retriever, "bm25")
    hybrid_res = evaluate_mode(retriever, "hybrid")
    if hybrid_res["fallback_count"]:
        print(f"Warning: {hybrid_res['fallback_count']} queries fell back. This is not a pure hybrid run.")
    report = {"bm25": bm25_res, "hybrid_rrf": hybrid_res}
    out_path = ROOT / "evals" / "results" / "retrieval_ablation.json"
    out_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for k in ("bm25", "hybrid_rrf"):
        r = report[k]
        print(
            f"{k:<12} | Hit@1={r['hit_at_1']:.4f} | Hit@3={r['hit_at_3']:.4f} | "
            f"Hit@5={r['hit_at_5']:.4f} | MRR@5={r['mrr_at_5']:.4f} | avg={r['avg_latency_ms']}ms"
        )
    print(f"Saved -> {out_path}")


if __name__ == "__main__":
    main()
