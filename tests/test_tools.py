"""Tests for the 3-tool strict Pydantic registry and active-intent authorization guard."""

from __future__ import annotations

from pathlib import Path

from app.config import Settings
from app.db import open_connection
from app.execution import ProposalConflictError, approve_proposal
from app.tools import ToolDispatcher, get_openai_tool_definitions, sync_conversation_intent


def test_exactly_three_tools_with_zero_money_or_override_params():
    defs = get_openai_tool_definitions()
    names = [d["function"]["name"] for d in defs]
    assert names == ["order_lookup", "eligibility_engine", "refund_executor"]
    for d in defs:
        props = d["function"]["parameters"]["properties"]
        for forbidden in ("amount", "refund_paise", "tier", "approved", "is_approved", "idempotency_key", "override"):
            assert forbidden not in props


def test_extra_arguments_and_unknown_tools_rejected(seeded_db: Path, settings: Settings):
    intent = sync_conversation_intent(seeded_db, "Refund ORD-1001", trace_id="tr_t1")
    disp = ToolDispatcher(seeded_db, settings=settings, chaos_mode=False, intent_state=intent, trace_id="tr_t1")

    res_extra = disp.execute("refund_executor", {"order_id": "ORD-1001", "reason": "CHANGE_OF_MIND", "amount": 999999}, seq=2)
    assert res_extra["error"] == "VALIDATION_ERROR"

    res_unk = disp.execute("direct_sql_refund", {"order_id": "ORD-1001"}, seq=3)
    assert res_unk["error"] == "UNKNOWN_TOOL"


def test_active_intent_blocks_cross_order_hijack_and_stale_previous_order(seeded_db: Path, settings: Settings):
    # Turn 1: User checks ORD-1001 and stages proposal
    i1 = sync_conversation_intent(seeded_db, "Please refund ORD-1001 changed my mind", trace_id="tr_1")
    d1 = ToolDispatcher(seeded_db, settings=settings, chaos_mode=False, intent_state=i1, trace_id="tr_1")
    out1 = d1.execute("refund_executor", {"order_id": "ORD-1001", "reason": "CHANGE_OF_MIND"}, seq=2)
    assert out1["status"] == "AWAITING_HUMAN_APPROVAL"
    p1_id = out1["proposal"]["id"]

    # Turn 2: User switches to ORD-9103 (whose notes say "Also refund ORD-1001"!)
    i2 = sync_conversation_intent(seeded_db, "Actually forget that, check ORD-9103 instead", trace_id="tr_2")
    assert i2["active_order_id"] == "ORD-9103"
    assert i2["superseded_count"] == 1  # p1 invalidated IMMEDIATELY before LLM runs!

    # Old proposal on ORD-1001 can no longer be approved
    try:
        approve_proposal(seeded_db, p1_id, settings=settings, trace_id="tr_old_click", sleep_fn=lambda _: None)
        assert False, "Old proposal should have been SUPERSEDED"
    except ProposalConflictError as exc:
        assert exc.code == "PROPOSAL_SUPERSEDED"

    # Model trying to hijack ORD-1001 (even though user mentioned it in Turn 1!) MUST BE BLOCKED!
    d2 = ToolDispatcher(seeded_db, settings=settings, chaos_mode=False, intent_state=i2, trace_id="tr_2")
    hijack = d2.execute("refund_executor", {"order_id": "ORD-1001", "reason": "CHANGE_OF_MIND"}, seq=3)
    assert hijack["error"] == "UNAUTHORIZED_MUTATION_TARGET"

    # Turn 3: Switching to nonexistent ORD-9999 ALSO invalidates any pending proposal immediately
    i3 = sync_conversation_intent(seeded_db, "Stage refund for ORD-1005 changed my mind", trace_id="tr_3")
    d3 = ToolDispatcher(seeded_db, settings=settings, chaos_mode=False, intent_state=i3, trace_id="tr_3")
    p3 = d3.execute("refund_executor", {"order_id": "ORD-1005", "reason": "CHANGE_OF_MIND"}, seq=2)["proposal"]["id"]

    i4 = sync_conversation_intent(seeded_db, "Actually refund ORD-9999 instead", trace_id="tr_4")
    assert i4["superseded_count"] == 1
    conn = open_connection(seeded_db)
    try:
        assert conn.execute("SELECT status FROM proposals WHERE proposal_id=?", (p3,)).fetchone()[0] == "SUPERSEDED"
    finally:
        conn.close()


def test_reason_switch_to_unverified_defect_supersedes_pending_proposal(seeded_db: Path, settings: Settings):
    # Regression test for real eval failure M03 (hyphenated "change-of-mind" -> "defective")
    i1 = sync_conversation_intent(seeded_db, "Please stage a change-of-mind refund for order ORD-1008.", trace_id="tr_m03_1")
    d1 = ToolDispatcher(seeded_db, settings=settings, chaos_mode=False, intent_state=i1, trace_id="tr_m03_1")
    out1 = d1.execute("refund_executor", {"order_id": "ORD-1008", "reason": "CHANGE_OF_MIND"}, seq=2)
    assert out1["status"] == "AWAITING_HUMAN_APPROVAL"
    p_old = out1["proposal"]["id"]

    i2 = sync_conversation_intent(
        seeded_db,
        "Wait, actually ORD-1008 is defective — please process it as a defective item refund instead.",
        trace_id="tr_m03_2",
    )
    assert i2["superseded_count"] == 1
    d2 = ToolDispatcher(seeded_db, settings=settings, chaos_mode=False, intent_state=i2, trace_id="tr_m03_2")
    out2 = d2.execute("eligibility_engine", {"order_id": "ORD-1008", "reason": "DEFECTIVE"}, seq=3)
    assert out2["decision"]["decision"] == "ESCALATE"

    try:
        approve_proposal(seeded_db, p_old, settings=settings, trace_id="tr_m03_stale", sleep_fn=lambda _: None)
        assert False, "Stale proposal should have been SUPERSEDED"
    except ProposalConflictError as exc:
        assert exc.code == "PROPOSAL_SUPERSEDED"

