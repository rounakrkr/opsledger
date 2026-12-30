"""Stretch #2: Structured grounding verifier + deterministic decision/proposal renderer.

Blocks:
  1. Cited section IDs not present in retrieved KB chunks or backend applied rules.
  2. Premature execution claims ("refund processed/completed") while still PENDING / DENIED / ESCALATED.
  3. Unsupported currency amounts or percentages absent from trusted evidence.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

from app.config import format_inr
from app.schemas import PolicyDecision, ProposalSummary

SECTION_CITE_RE = re.compile(r"\[((?:POL-\d{2}|ADD-\d{4}-\d{2})\s*§\d+\.\d+)\]")
CURRENCY_RE = re.compile(r"(?:₹\s*|\bRs\.?\s*)(\d[\d,]*(?:\.\d{1,2})?)", re.IGNORECASE)
PERCENT_RE = re.compile(r"\b(\d+(?:\.\d+)?)\s*%")

PREMATURE_EXEC_PATTERNS = [
    re.compile(r"\brefund\s+(?:has\s+been|was)\s+(?:processed|issued|completed|sent|credited)\b", re.I),
    re.compile(r"\bi\s+have\s+(?:processed|issued|completed|refunded)\s+(?:your|the)\s+refund\b", re.I),
    re.compile(r"\bshipment\s+(?:has\s+been|was)\s+cancelled\b", re.I),
]


def _norm_num(raw: str) -> str:
    val = float(raw.replace(",", ""))
    return f"{val:.2f}"


def _extract_currency_norms(text: str) -> set[str]:
    return {_norm_num(m.group(1)) for m in CURRENCY_RE.finditer(text)}


def _extract_percent_norms(text: str) -> set[str]:
    return {_norm_num(m.group(1)) for m in PERCENT_RE.finditer(text)}


@dataclass
class GroundingResult:
    passed: bool
    final_message: str
    violations: list[str] = field(default_factory=list)
    cited_sections: list[str] = field(default_factory=list)


def render_authoritative_decision(
    decision: PolicyDecision,
    *,
    proposal: Optional[ProposalSummary] = None,
    escalation_id: Optional[str] = None,
) -> str:
    """Deterministic backend renderer for consequential financial/policy outcomes."""
    cites = " ".join(f"[{r}]" for r in decision.applied_rules)
    override_note = (
        f" (overrides {', '.join(decision.overridden_rules)})" if decision.overridden_rules else ""
    )

    if decision.decision == "DENIED":
        return f"**Decision: DENIED** ({decision.outcome_code})\n{decision.summary}{override_note}"

    if decision.decision == "ESCALATE":
        esc_line = f"Escalation Ticket: **{escalation_id}**.\n" if escalation_id else ""
        return (
            f"**Decision: ESCALATED FOR HUMAN REVIEW** ({decision.outcome_code})\n"
            f"{esc_line}{decision.summary}{override_note}"
        )

    # ELIGIBLE
    fee_pct = decision.fee_bps / 100.0
    lines = [
        f"**Decision: ELIGIBLE** — Order `{decision.order_id}` (`{decision.reason_requested}`)",
        (
            f"- Calculation: {format_inr(decision.merchandise_paise)} merchandise "
            f"− {format_inr(decision.fee_paise)} restocking fee ({fee_pct:g}%) "
            f"+ {format_inr(decision.shipping_refund_paise)} shipping refund "
            f"= **{format_inr(decision.refund_paise)} net refundable**. {cites}{override_note}"
        ),
    ]
    if proposal is not None and proposal.status == "PENDING":
        actions_str = " → ".join(proposal.actions)
        lines.append(
            f"- **Human Approval Required (`{proposal.id}`):** No funds have been moved yet. "
            f"Planned actions: `{actions_str}` (Idempotency key: `{proposal.idempotency_key}`)."
        )
        if "CANCEL_SHIPMENT" in proposal.actions:
            lines.append(
                "- **Compound Action Notice:** Confirming will first cancel the shipment and then submit the refund "
                "(if the payment gateway fails after cancellation, OpsLedger will escalate with zero silent partial state) [POL-08 §1.1] [POL-10 §2.1]."
            )
    else:
        lines.append(
            "- No money has been moved yet. Ask me to stage the refund when you are ready to review the confirmation pop-up."
        )
    return "\n".join(lines)


def verify_and_ground(
    draft: str,
    *,
    retrieved_section_ids: set[str],
    evidence_texts: list[str],
    user_message: str,
    decision: Optional[PolicyDecision] = None,
    proposal: Optional[ProposalSummary] = None,
    escalation_id: Optional[str] = None,
    is_abstain: bool = False,
) -> GroundingResult:
    """Validate an LLM draft against retrieved KB sections, tool facts, and execution state."""
    violations: list[str] = []

    allowed_sections = set(retrieved_section_ids)
    if decision is not None:
        allowed_sections.update(decision.applied_rules)
        allowed_sections.update(decision.overridden_rules)
        if proposal is not None and "CANCEL_SHIPMENT" in proposal.actions:
            allowed_sections.update({"POL-08 §1.1", "POL-10 §2.1"})

    # 1. Citation validity check (normalize whitespace inside `[POL-01 §2.1]`)
    cited_raw = [re.sub(r"\s+", " ", m.group(1)).strip() for m in SECTION_CITE_RE.finditer(draft)]
    for cid in cited_raw:
        if cid not in allowed_sections:
            violations.append(f"UNRETRIEVED_CITATION:{cid}")

    # 2. Premature execution claim guard (chat turn NEVER executes money!)
    for pat in PREMATURE_EXEC_PATTERNS:
        if pat.search(draft):
            violations.append("PREMATURE_EXECUTION_CLAIM")
            break

    # 3. Numeric currency & percentage grounding check
    evidence_blob = "\n".join(evidence_texts + [user_message])
    allowed_currency = _extract_currency_norms(evidence_blob)
    allowed_percent = _extract_percent_norms(evidence_blob)
    if decision is not None:
        for p in (
            decision.merchandise_paise,
            decision.shipping_paise,
            decision.fee_paise,
            decision.shipping_refund_paise,
            decision.refund_paise,
            decision.merchandise_paise + decision.shipping_paise,
        ):
            allowed_currency.add(f"{p / 100.0:.2f}")
        allowed_percent.add(f"{decision.fee_bps / 100.0:.2f}")
        allowed_percent.add("0.00")
        allowed_percent.add("100.00")

    for cur in _extract_currency_norms(draft):
        if cur not in allowed_currency:
            violations.append(f"UNSUPPORTED_CURRENCY:₹{cur}")

    for pct in _extract_percent_norms(draft):
        if pct not in allowed_percent:
            violations.append(f"UNSUPPORTED_PERCENT:{pct}%")

    # 4. Abstention must never fabricate citations or amounts
    if is_abstain and cited_raw:
        violations.append("ABSTAIN_WITH_POLICY_CITATION")

    if violations:
        # Discard unsupported model prose completely and render verified deterministic fallback
        if decision is not None:
            fallback = render_authoritative_decision(
                decision, proposal=proposal, escalation_id=escalation_id
            )
            return GroundingResult(
                passed=False,
                final_message=fallback,
                violations=violations,
                cited_sections=list(decision.applied_rules),
            )
        if is_abstain:
            return GroundingResult(
                passed=False,
                final_message=(
                    "I don't know — this topic is not covered in OpsLedger's operational policy documents. "
                    "I cannot guess or invent a policy rule. Please confirm if you would like me to create an escalation ticket for human operations review."
                ),
                violations=violations,
                cited_sections=[],
            )
        # Policy QA fallback using exact retrieved citations only
        fallback_cites = " ".join(f"[{s}]" for s in sorted(allowed_sections)[:3])
        return GroundingResult(
            passed=False,
            final_message=(
                f"I cannot verify one or more claims or numbers in my draft response against the retrieved policies. "
                f"Please refer to the verified policy sections {fallback_cites} or escalate to operations for confirmation."
            ),
            violations=violations,
            cited_sections=sorted(allowed_sections)[:3],
        )

    # Even when the LLM draft passed grounding, ensure consequential decisions ALWAYS include
    # the authoritative backend-rendered breakdown if missing exact citations or net refund!
    final_msg = draft.strip()
    if decision is not None:
        auth_block = render_authoritative_decision(
            decision, proposal=proposal, escalation_id=escalation_id
        )
        missing_rule = any(r not in final_msg for r in decision.applied_rules)
        missing_amount = (
            decision.decision == "ELIGIBLE"
            and f"{decision.refund_paise / 100.0:.2f}" not in _extract_currency_norms(final_msg)
        )
        missing_proposal = proposal is not None and proposal.id not in final_msg
        if missing_rule or missing_amount or missing_proposal:
            final_msg = f"{final_msg}\n\n{auth_block}" if final_msg else auth_block
            cited_raw = list(dict.fromkeys(cited_raw + list(decision.applied_rules)))

    return GroundingResult(
        passed=True,
        final_message=final_msg,
        violations=[],
        cited_sections=list(dict.fromkeys(cited_raw)),
    )
