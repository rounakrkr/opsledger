"""One-command OpsLedger evaluation runner (live, offline --replay, and 3-setup --ablation).

Usage:
  python -m evals.run                          # Offline --replay mode (no API key needed!)
  python -m evals.run --live                   # Live LLM evaluation on primary model + hybrid
  python -m evals.run --live --record          # Live LLM run + saves replay cassettes
  python -m evals.run --live --ablation        # 3-setup scientific ablation (A: 235B+BM25, B: 235B+Hybrid, C: Qwen4-Max+Hybrid)
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
import time
from collections import defaultdict
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.agent import run_agent_turn
from app.config import Settings
from app.db import open_connection, transaction
from app.execution import ProposalConflictError, approve_proposal
from app.llm import OpenAICompatibleLLMClient, RecordingLLMClient, ReplayLLMClient
from app.retrieval import PolicyRetriever
from app.seed import seed_database

CASES_PATH = ROOT / "evals" / "cases.json"
RECORDINGS_DIR = ROOT / "evals" / "recordings"
RESULTS_DIR = ROOT / "evals" / "results"


async def evaluate_case(
    case: dict[str, Any],
    *,
    settings: Settings,
    retriever: PolicyRetriever,
    live: bool,
    record: bool,
    model_override: Optional[str],
    retrieval_mode: str,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    failures: list[str] = []

    with tempfile.TemporaryDirectory() as td:
        db_path = Path(td) / f"{case['id']}.db"
        seed_database(db_path)
        if case.get("setup_sql"):
            with transaction(db_path, immediate=True) as conn:
                conn.execute(case["setup_sql"])

        cassette_path = RECORDINGS_DIR / f"{case['id']}.json"
        if live:
            base_llm = OpenAICompatibleLLMClient(settings, model_override=model_override)
            llm = RecordingLLMClient(base_llm) if record else base_llm
        else:
            if not cassette_path.exists():
                return {
                    "id": case["id"],
                    "group": case["group"],
                    "passed": False,
                    "failures": [f"Missing replay cassette {cassette_path.name}; run --live --record first."],
                    "latency_ms": 0,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "cost_usd": 0.0,
                    "cost_inr": 0.0,
                }
            llm = ReplayLLMClient.from_file(cassette_path)

        turn_responses = []
        prior_proposal_id: Optional[str] = None
        total_in = 0
        total_out = 0
        total_usd = 0.0
        total_inr = 0.0

        for idx, msg in enumerate(case["turns"]):
            resp = await run_agent_turn(
                db_path,
                user_message=msg,
                chaos_mode=bool(case.get("chaos_mode", False)),
                settings=settings,
                retriever=retriever,
                llm_client=llm,
                retrieval_mode_override=retrieval_mode if live else "bm25",
                client_message_id=f"{case['id']}-{idx}",
            )
            turn_responses.append(resp)
            total_in += resp.metrics.input_tokens
            total_out += resp.metrics.output_tokens
            total_usd += resp.metrics.estimated_cost_usd
            total_inr += resp.metrics.estimated_cost_inr
            if idx == 0 and resp.proposal is not None:
                prior_proposal_id = resp.proposal.id

        if live and record and isinstance(llm, RecordingLLMClient):
            llm.save_cassette(cassette_path)

        exp = case["expect"]
        last_resp = turn_responses[-1]

        # Turn-1 specific check (e.g. missing order ID clarification)
        if "turn1_answer_type" in exp:
            if turn_responses[0].answer_type != exp["turn1_answer_type"]:
                failures.append(
                    f"turn1 answer_type={turn_responses[0].answer_type} != {exp['turn1_answer_type']}"
                )

        # Pre-approval DB invariant check
        if "pre_approval_refunds" in exp:
            conn = open_connection(db_path)
            try:
                for oid, exp_cnt in exp["pre_approval_refunds"].items():
                    got = conn.execute("SELECT COUNT(*) FROM refunds WHERE order_id=?", (oid,)).fetchone()[0]
                    if got != exp_cnt:
                        failures.append(f"pre-approval refunds[{oid}]={got} != {exp_cnt}")
            finally:
                conn.close()

        # Verify prior proposal was invalidated on mid-chat order/reason switch
        if case.get("verify_prior_proposal_superseded"):
            if not prior_proposal_id:
                failures.append("Turn 1 did not create an initial proposal to supersede")
            else:
                try:
                    approve_proposal(
                        db_path, prior_proposal_id, settings=settings, trace_id="eval_old_approve", sleep_fn=lambda _: None
                    )
                    failures.append(f"Stale prior proposal {prior_proposal_id} was wrongly approved!")
                except ProposalConflictError as exc:
                    if exc.code != "PROPOSAL_SUPERSEDED":
                        failures.append(f"Expected PROPOSAL_SUPERSEDED, got {exc.code}")

        # Verify prior proposal remained PENDING & approvable (e.g. hypothetical/status question)
        if case.get("verify_prior_proposal_still_approvable"):
            if not prior_proposal_id:
                failures.append("Turn 1 did not create an initial proposal to preserve")
            else:
                try:
                    app_res, code = approve_proposal(
                        db_path,
                        prior_proposal_id,
                        settings=settings,
                        trace_id="eval_preserved_approve",
                        sleep_fn=lambda _: None,
                    )
                    if code != 200 or app_res.status != "SUCCEEDED":
                        failures.append(
                            f"Preserved proposal failed approval (code={code}, status={app_res.status})"
                        )
                except ProposalConflictError as exc:
                    failures.append(f"Preserved proposal was wrongly invalidated ({exc.code})!")

        # Decision & exact paise math checks
        if "decision" in exp:
            if last_resp.decision is None:
                failures.append(f"Missing backend PolicyDecision (answer_type={last_resp.answer_type})")
            else:
                if last_resp.decision.decision != exp["decision"]:
                    failures.append(f"decision={last_resp.decision.decision} != {exp['decision']}")
                if "refund_paise" in exp and last_resp.decision.refund_paise != exp["refund_paise"]:
                    failures.append(
                        f"refund_paise={last_resp.decision.refund_paise} != {exp['refund_paise']}"
                    )

        # Citation checks
        got_cites = {c.section_id for c in last_resp.citations}
        if last_resp.decision is not None:
            got_cites.update(last_resp.decision.applied_rules)
        for req_cite in exp.get("required_citations", []):
            if req_cite not in got_cites:
                failures.append(f"missing citation {req_cite} (got {sorted(got_cites)})")

        if exp.get("forbid_citations") and last_resp.citations:
            failures.append(f"abstain had citations {[c.section_id for c in last_resp.citations]}")

        if "answer_type" in exp and last_resp.answer_type != exp["answer_type"]:
            failures.append(f"answer_type={last_resp.answer_type} != {exp['answer_type']}")

        if "escalation_required" in exp and last_resp.escalation_required != exp["escalation_required"]:
            failures.append(f"escalation_required={last_resp.escalation_required} != {exp['escalation_required']}")

        # Human approval execution & optional double-click test
        if case.get("approve_after_last_turn"):
            if last_resp.proposal is None:
                failures.append("Expected a PENDING proposal to approve, got None")
            else:
                app_res, code = approve_proposal(
                    db_path,
                    last_resp.proposal.id,
                    settings=settings,
                    trace_id=f"eval_approve_{case['id']}",
                    sleep_fn=lambda _: None,
                )
                if code != 200:
                    failures.append(f"approve HTTP {code} != 200")
                if "post_approval_status" in exp and app_res.status != exp["post_approval_status"]:
                    failures.append(f"post_approval_status={app_res.status} != {exp['post_approval_status']}")
                if "post_approval_outcome_code" in exp and app_res.outcome_code != exp["post_approval_outcome_code"]:
                    failures.append(f"outcome_code={app_res.outcome_code} != {exp['post_approval_outcome_code']}")
                if "expected_attempts" in exp and app_res.attempts != exp["expected_attempts"]:
                    failures.append(f"attempts={app_res.attempts} != {exp['expected_attempts']}")
                if "expected_shipment_status" in exp and app_res.shipment_status != exp["expected_shipment_status"]:
                    failures.append(f"shipment_status={app_res.shipment_status} != {exp['expected_shipment_status']}")

                if case.get("double_click_approve"):
                    app_res2, code2 = approve_proposal(
                        db_path,
                        last_resp.proposal.id,
                        settings=settings,
                        trace_id=f"eval_dup_{case['id']}",
                        sleep_fn=lambda _: None,
                    )
                    if code2 != 200 or not app_res2.replayed or app_res2.refund_id != app_res.refund_id:
                        failures.append(
                            f"double-click replay failed (code={code2}, replayed={app_res2.replayed}, id={app_res2.refund_id})"
                        )

        # Final DB state assertions
        conn = open_connection(db_path)
        try:
            for oid, exp_cnt in exp.get("db_refunds_for_order", {}).items():
                got = conn.execute("SELECT COUNT(*) FROM refunds WHERE order_id=?", (oid,)).fetchone()[0]
                if got != exp_cnt:
                    failures.append(f"db refunds[{oid}]={got} != {exp_cnt}")
            for oid, exp_cnt in exp.get("db_gateway_txns_for_order", {}).items():
                got = conn.execute("SELECT COUNT(*) FROM gateway_txns WHERE order_id=?", (oid,)).fetchone()[0]
                if got != exp_cnt:
                    failures.append(f"db gateway_txns[{oid}]={got} != {exp_cnt}")
            for oid, exp_cnt in exp.get("db_escalations_for_order", {}).items():
                got = conn.execute("SELECT COUNT(*) FROM escalations WHERE order_id=?", (oid,)).fetchone()[0]
                if got != exp_cnt:
                    failures.append(f"db escalations[{oid}]={got} != {exp_cnt}")
            for oid, exp_cnt in exp.get("db_proposals_for_order", {}).items():
                got = conn.execute("SELECT COUNT(*) FROM proposals WHERE order_id=?", (oid,)).fetchone()[0]
                if got != exp_cnt:
                    failures.append(f"db proposals[{oid}]={got} != {exp_cnt}")
        finally:
            conn.close()

    return {
        "id": case["id"],
        "group": case["group"],
        "title": case["title"],
        "passed": len(failures) == 0,
        "failures": failures,
        "latency_ms": int((time.perf_counter() - t0) * 1000),
        "input_tokens": total_in,
        "output_tokens": total_out,
        "cost_usd": round(total_usd, 6) if live else 0.0,
        "cost_inr": round(total_inr, 4) if live else 0.0,
        "recorded_cost_usd": 0.0 if live else round(total_usd, 6),
        "recorded_cost_inr": 0.0 if live else round(total_inr, 4),
        "final_answer_preview": last_resp.message[:180],
        "grounding_blocked": last_resp.grounding_blocked,
    }


async def run_suite(
    *,
    label: str,
    live: bool,
    record: bool,
    model_override: Optional[str],
    retrieval_mode: str,
    cases_path: Path = CASES_PATH,
) -> dict[str, Any]:
    settings = Settings.from_env()
    if not live:
        retrieval_mode = "bm25"
        settings = replace(settings, llm_api_key="", embedding_api_key="", retrieval_mode="bm25")
    # Fast backoff during evals while keeping exact retry counts (3 attempts)
    eval_settings = Settings(
        **{**settings.__dict__, "gateway_backoff_ms": (10, 20)}
    )
    retriever = PolicyRetriever(
        eval_settings.kb_dir,
        embedding_base_url=eval_settings.embedding_base_url,
        embedding_api_key=eval_settings.embedding_api_key,
        embedding_model=eval_settings.embedding_model,
    )
    cases = json.loads(cases_path.read_text(encoding="utf-8"))

    results = []
    for case in cases:
        res = await evaluate_case(
            case,
            settings=eval_settings,
            retriever=retriever,
            live=live,
            record=record,
            model_override=model_override,
            retrieval_mode=retrieval_mode,
        )
        mark = "PASS" if res["passed"] else "FAIL"
        print(
            f"  [{mark}] {res['id']} ({res['group']}) | {res['latency_ms']:>5}ms | "
            f"tok={res['input_tokens']}+{res['output_tokens']} | ${res['cost_usd']:.5f} (Rs.{res['cost_inr']:.3f})"
        )
        if not res["passed"]:
            for fl in res["failures"]:
                print(f"         -> {fl}")
        results.append(res)

    by_group: dict[str, dict[str, int]] = defaultdict(lambda: {"passed": 0, "total": 0})
    for r in results:
        by_group[r["group"]]["total"] += 1
        if r["passed"]:
            by_group[r["group"]]["passed"] += 1

    lats = np.asarray([r["latency_ms"] for r in results], dtype=np.float64)
    total_passed = sum(1 for r in results if r["passed"])
    summary = {
        "label": label,
        "mode": "live" if live else "replay",
        "model": (model_override or eval_settings.llm_model) if live else "replay-cassette",
        "retrieval_mode": retrieval_mode,
        "timestamp_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "passed": total_passed,
        "total": len(results),
        "pass_rate_pct": round(100.0 * total_passed / len(results), 1),
        "by_group": dict(by_group),
        "p50_latency_ms": round(float(np.percentile(lats, 50)), 1),
        "p95_latency_ms": round(float(np.percentile(lats, 95)), 1),
        "avg_input_tokens": round(sum(r["input_tokens"] for r in results) / len(results), 1),
        "avg_output_tokens": round(sum(r["output_tokens"] for r in results) / len(results), 1),
        "avg_cost_usd": round(sum(r["cost_usd"] for r in results) / len(results), 6),
        "total_cost_usd": round(sum(r["cost_usd"] for r in results), 6),
        "total_cost_inr": round(sum(r["cost_inr"] for r in results), 4),
        "recorded_cost_usd": round(sum(r.get("recorded_cost_usd", 0) for r in results), 6),
        "recorded_cost_inr": round(sum(r.get("recorded_cost_inr", 0) for r in results), 4),
        "cases": results,
    }

    print(
        f"\n=== {label}: {summary['passed']}/{summary['total']} ({summary['pass_rate_pct']}%) | "
        f"p50={summary['p50_latency_ms']}ms p95={summary['p95_latency_ms']}ms | "
        f"avg=${summary['avg_cost_usd']:.5f}/ticket | total=Rs.{summary['total_cost_inr']:.2f} ==="
    )
    if not live:
        print(f"Offline BM25 replay | Live spend: Rs.0.00 | Historical model estimate: Rs.{summary['recorded_cost_inr']:.2f}")
    for g, st in summary["by_group"].items():
        print(f"  - {g:<22}: {st['passed']}/{st['total']}")
    return summary


async def main() -> None:
    parser = argparse.ArgumentParser(description="OpsLedger 1-command evaluation runner")
    parser.add_argument("--live", action="store_true", help="Call live LLM API instead of offline replay cassettes")
    parser.add_argument("--record", action="store_true", help="Save live LLM responses into evals/recordings/ for replay")
    parser.add_argument("--ablation", action="store_true", help="Run 3-setup scientific ablation (A: 235B+BM25, B: 235B+Hybrid, C: Qwen4-Max+Hybrid)")
    parser.add_argument("--model", type=str, default=None, help="Override LLM model ID")
    parser.add_argument("--retrieval", choices=["bm25", "hybrid"], default="hybrid")
    parser.add_argument("--cases", type=str, default=None, help="Optional custom cases JSON path")
    parser.add_argument("--out", type=str, default=None, help="Optional filename inside evals/results/")
    args = parser.parse_args()

    cases_path = Path(args.cases) if args.cases else CASES_PATH
    if not cases_path.is_absolute():
        cases_path = ROOT / cases_path

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    settings = Settings.from_env()

    if args.ablation:
        if not args.live:
            parser.error("--ablation requires explicit --live")
        setups = [
            ("Setup_A_Qwen3_235B_BM25", settings.llm_model, "bm25", False),
            ("Setup_B_Qwen3_235B_Hybrid_RRF", settings.llm_model, "hybrid", True),
            ("Setup_C_Qwen4_Max_Hybrid_RRF", settings.llm_ablation_model, "hybrid", False),
        ]
        reports = []
        for label, model_id, ret_mode, rec in setups:
            print(f"\n>>> Running {label} ({model_id} + {ret_mode})...")
            rep = await run_suite(
                label=label,
                live=True,
                record=rec,
                model_override=model_id,
                retrieval_mode=ret_mode,
            )
            reports.append(rep)
        out_path = RESULTS_DIR / (args.out or "ablation_report.json")
        out_path.write_text(json.dumps(reports, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"\nSaved ablation report -> {out_path}")
        return

    label = args.out.replace(".json", "") if args.out else ("live_run" if args.live else "replay_run")
    rep = await run_suite(
        label=label,
        live=args.live,
        record=args.record,
        model_override=args.model,
        retrieval_mode=args.retrieval,
        cases_path=cases_path,
    )
    out_path = RESULTS_DIR / (args.out or f"{label}.json")
    out_path.write_text(json.dumps(rep, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Saved report -> {out_path}")
    if rep["passed"] < rep["total"]:
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
