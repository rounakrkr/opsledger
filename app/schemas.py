"""Strict Pydantic v2 schemas for the 3 LLM tools, internal policy decisions, and frozen API contracts."""

from __future__ import annotations

from typing import Annotated, Any, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


# ---------------------------------------------------------------------------
# Frozen Domain Enums
# ---------------------------------------------------------------------------

OrderId = Annotated[str, Field(pattern=r"^ORD-\d{4}$")]

ReasonCode = Literal[
    "CHANGE_OF_MIND",
    "DEFECTIVE",
    "TRANSIT_DAMAGE",
    "CANCELLATION",
    "LATE_OR_LOST",
]

DecisionType = Literal["ELIGIBLE", "DENIED", "ESCALATE"]

AnswerType = Literal[
    "ANSWER",
    "CLARIFICATION",
    "APPROVAL_REQUIRED",
    "DENIED",
    "ABSTAIN",
    "PROCESSING",
    "SUCCESS",
    "ESCALATED",
    "ERROR",
]

ProposalStatus = Literal[
    "PENDING",
    "EXECUTING",
    "SUCCEEDED",
    "REJECTED",
    "SUPERSEDED",
    "EXPIRED",
    "ESCALATED",
    "FAILED",
]

ExecutionPhase = Literal[
    "NOT_STARTED",
    "APPROVED",
    "SHIPMENT_CANCELLED",
    "REFUND_IN_PROGRESS",
    "RECONCILING",
    "FINISHED",
]


# ---------------------------------------------------------------------------
# Exactly 3 Strictly Typed LLM Tool Argument Schemas
# (NO amount, NO tier, NO approved flag, NO idempotency_key from the model!)
# ---------------------------------------------------------------------------


class OrderLookupArgs(StrictModel):
    order_id: OrderId = Field(
        description="The order ID explicitly provided by the user, e.g. ORD-1003."
    )


class EligibilityEngineArgs(StrictModel):
    order_id: OrderId = Field(
        description="The active order ID to evaluate against deterministic backend policies."
    )
    reason: ReasonCode = Field(
        description=(
            "Closed reason code requested by the customer: CHANGE_OF_MIND, DEFECTIVE, "
            "TRANSIT_DAMAGE, CANCELLATION, or LATE_OR_LOST."
        )
    )


class RefundExecutorArgs(StrictModel):
    order_id: OrderId = Field(
        description="The active eligible order ID to stage for human approval."
    )
    reason: ReasonCode = Field(
        description="Closed reason code matching the evaluated eligibility."
    )


# ---------------------------------------------------------------------------
# Policy Evaluation & Execution Models
# ---------------------------------------------------------------------------


class PolicyDecision(BaseModel):
    order_id: str
    reason_requested: ReasonCode
    decision: DecisionType
    outcome_code: str
    policy_version: str
    addendum_applied: bool
    currency: str = "INR"
    merchandise_paise: int = 0
    shipping_paise: int = 0
    fee_bps: int = 0
    fee_paise: int = 0
    shipping_refund_paise: int = 0
    refund_paise: int = 0
    window_days: Optional[int] = None
    days_since_delivery: Optional[int] = None
    planned_actions: list[str] = Field(default_factory=list)
    applied_rules: list[str] = Field(default_factory=list)
    overridden_rules: list[str] = Field(default_factory=list)
    summary: str
    requires_human_approval: bool = False
    escalation_reason_code: Optional[str] = None


class CitationItem(BaseModel):
    doc_id: str
    section_id: str
    title: str
    excerpt: str
    score: Optional[float] = None


class ProposalSummary(BaseModel):
    id: str
    order_id: str
    reason: ReasonCode
    status: ProposalStatus
    execution_phase: ExecutionPhase = "NOT_STARTED"
    outcome_code: Optional[str] = None
    currency: str = "INR"
    gross_paise: int
    fee_paise: int
    shipping_refund_paise: int
    refund_paise: int
    idempotency_key: str
    actions: list[str]
    applied_rules: list[str]
    overridden_rules: list[str]
    requires_approval: bool
    chaos_mode: bool
    created_at: str
    expires_at: str


class TurnMetrics(BaseModel):
    latency_ms: int
    input_tokens: int = 0
    output_tokens: int = 0
    estimated_cost_usd: float = 0.0
    estimated_cost_inr: float = 0.0
    model: str = ""
    retrieval_mode: str = "hybrid"
    tool_calls: int = 0
    model_rounds: int = 0


# ---------------------------------------------------------------------------
# Frozen HTTP API Request & Response Contracts (Ready for UI Integration!)
# ---------------------------------------------------------------------------


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=1500)
    chaos_mode: bool = False
    client_message_id: Optional[str] = Field(default=None, max_length=128)
    preset_id: Optional[str] = Field(default=None, max_length=64)


class ChatResponse(BaseModel):
    request_id: str
    trace_id: str
    state_version: int
    answer_type: AnswerType
    message: str
    active_order_id: Optional[str] = None
    citations: list[CitationItem] = Field(default_factory=list)
    decision: Optional[PolicyDecision] = None
    proposal: Optional[ProposalSummary] = None
    escalation_required: bool = False
    proposed_escalation_topic: Optional[str] = None
    warnings: list[str] = Field(default_factory=list)
    grounding_blocked: bool = False
    metrics: TurnMetrics


class ApprovalResponse(BaseModel):
    proposal_id: str
    order_id: str
    status: ProposalStatus
    execution_phase: ExecutionPhase
    outcome_code: str
    message: str
    shipment_status: Optional[str] = None
    refund_status: str
    refund_id: Optional[str] = None
    gateway_txn_id: Optional[str] = None
    refund_paise: int = 0
    idempotency_key: str
    escalation_id: Optional[str] = None
    attempts: int = 0
    replayed: bool = False
    trace_id: str
    state_version: int


class EscalateRequest(BaseModel):
    topic: str = Field(min_length=3, max_length=500)
    order_id: Optional[str] = None


class TraceEvent(BaseModel):
    sequence: int
    event_type: str
    component: str
    status: str
    attempt: int = 0
    elapsed_ms: int = 0
    duration_ms: int = 0
    details: dict[str, Any] = Field(default_factory=dict)
    created_at: str


class PresetScenario(BaseModel):
    id: str
    label: str
    category: Literal["conflict", "chaos", "injection", "abstain"]
    chaos_mode: bool
    prompt: str
    description: str
