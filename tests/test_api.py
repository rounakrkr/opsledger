"""End-to-end FastAPI contract, session isolation, trace, and metrics tests (no live LLM needed)."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.config import Settings
from app.llm import ReplayLLMClient
from app.main import create_app


def test_health_presets_and_session_isolation(settings: Settings):
    app = create_app(settings=settings, llm_client=ReplayLLMClient([]))
    client_a = TestClient(app)
    client_b = TestClient(app)

    h = client_a.get("/health")
    assert h.status_code == 200
    assert h.json()["status"] == "ok"
    assert h.json()["kb_sections"] >= 20

    presets = client_a.get("/api/presets")
    assert presets.status_code == 200
    assert len(presets.json()) >= 4

    sa = client_a.post("/api/session").json()["session_id"]
    sb = client_b.post("/api/session").json()["session_id"]
    assert sa != sb

    # Stage a proposal inside Session A using ReplayLLMClient
    steps = [
        {
            "content": "",
            "finish_reason": "tool_calls",
            "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "order_lookup", "arguments": '{"order_id":"ORD-1001"}'}}
            ],
            "input_tokens": 300,
            "output_tokens": 20,
            "cost_usd": 0.0001,
            "cost_inr": 0.01,
        },
        {
            "content": "",
            "finish_reason": "tool_calls",
            "tool_calls": [
                {"id": "c2", "type": "function", "function": {"name": "refund_executor", "arguments": '{"order_id":"ORD-1001","reason":"CHANGE_OF_MIND"}'}}
            ],
            "input_tokens": 400,
            "output_tokens": 25,
            "cost_usd": 0.0001,
            "cost_inr": 0.01,
        },
        {
            "content": "Order ORD-1001 is eligible for ₹10,000.00 [POL-02 §1.1] [POL-02 §1.2]. Please confirm in the modal.",
            "finish_reason": "stop",
            "tool_calls": [],
            "input_tokens": 500,
            "output_tokens": 35,
            "cost_usd": 0.0001,
            "cost_inr": 0.01,
        },
    ]
    app.state.llm = ReplayLLMClient(steps)
    # Re-create with replay client bound cleanly
    app2 = create_app(settings=settings, llm_client=ReplayLLMClient(steps))
    ca = TestClient(app2)
    cb = TestClient(app2)
    ca.post("/api/session")
    cb.post("/api/session")

    chat_resp = ca.post("/api/chat", json={"message": "Refund ORD-1001 changed my mind", "chaos_mode": False, "client_message_id": "m1"})
    assert chat_resp.status_code == 200
    body = chat_resp.json()
    assert body["answer_type"] == "APPROVAL_REQUIRED"
    prop_id = body["proposal"]["id"]
    trace_id = body["trace_id"]

    # Client message deduplication returns exact same response without consuming extra LLM steps
    dup_resp = ca.post("/api/chat", json={"message": "Refund ORD-1001 changed my mind", "chaos_mode": False, "client_message_id": "m1"})
    assert dup_resp.status_code == 200
    assert dup_resp.json()["request_id"] == body["request_id"]

    # Session B MUST NOT be able to approve Session A's proposal!
    cross_approve = cb.post(f"/api/proposals/{prop_id}/approve")
    assert cross_approve.status_code == 404

    # Session A approves -> succeeds once; second click replays
    ok1 = ca.post(f"/api/proposals/{prop_id}/approve")
    assert ok1.status_code == 200
    assert ok1.json()["status"] == "SUCCEEDED"
    assert ok1.json()["replayed"] is False

    ok2 = ca.post(f"/api/proposals/{prop_id}/approve")
    assert ok2.status_code == 200
    assert ok2.json()["replayed"] is True
    assert ok2.json()["refund_id"] == ok1.json()["refund_id"]

    # Trace & Metrics endpoints return structured Stretch data
    tr = ca.get(f"/api/traces/{trace_id}")
    assert tr.status_code == 200
    assert len(tr.json()["events"]) >= 4

    met = ca.get("/api/metrics")
    assert met.status_code == 200
    assert met.json()["tickets"] == 1
    assert met.json()["p50_latency_ms"] >= 0

    # Session B still sees ORD-1001 untouched as DELIVERED!
    st_b = cb.get("/api/state").json()
    ord_b = [o for o in st_b["orders"] if o["order_id"] == "ORD-1001"][0]
    assert ord_b["status"] == "DELIVERED"

    # Reset rotates Session A back to clean DELIVERED state
    rst = ca.post("/api/reset")
    assert rst.status_code == 200
    st_a_after = ca.get("/api/state").json()
    ord_a_after = [o for o in st_a_after["orders"] if o["order_id"] == "ORD-1001"][0]
    assert ord_a_after["status"] == "DELIVERED"
