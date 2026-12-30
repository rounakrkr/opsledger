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
CURRENCY_RE = re.compile(r"(?:₹\s*|\b(?:Rs\.?|INR)\s*)(\d[\d,]*(?:\.\d{1,2})?)", re.IGNORECASE)
PERCENT_RE = re.compile(r"\b(\d+(?:\.\d+)?)\s*(?:%|per\s?cent\b)", re.IGNORECASE)

DURATION_RE = re.compile(r"\b(\d+)[\s-]*(?:calendar\s+|business\s+)?(days?|hours?|weeks?|months?|years?)\b", re.I)


# Calendar dates next to a "Day" heading are not policy durations.
CALENDAR_DATE_RE = re.compile(
    r"\b(?:\d{4}-\d{2}-\d{2}|(?:0?[1-9]|[12]\d|3[01])\s+"
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|"
    r"Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)(?:,?\s+\d{4})?)\b",
    re.I,
)


def _durations(text: str) -> set[tuple[int, str]]:
    plain = CALENDAR_DATE_RE.sub("DATE", text.replace("**", "").replace("__", ""))
    durations = {(int(n), unit.lower().rstrip("s")) for n, unit in DURATION_RE.findall(plain)}
    durations.update((int(n), "day") for n in re.findall(r"\bday\s+(\d+)\b", plain, re.I))
    return durations


PREMATURE_EXEC_PATTERNS = [
    re.compile(
        r"\b(?:funds|money|refund|payment)\s+"
        r"(?:have\s+been|has\s+been|was|were|(?:is|are)\s+(?:already|now|successfully))\s+"
        r"(?:successfully\s+)?(?:sent|processed|issued|credited|completed)\b",
        re.I,
    ),
    re.compile(r"\b(?:funds|money|refund|payment)\s+(?:is|are|was|were|has\s+been|have\s+been)\s+on\s+(?:its|the)\s+way\b", re.I),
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
            f"**{'Escalated' if escalation_id else 'Human review required'}** ({decision.outcome_code})\n"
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
    passages: Optional[dict[str, str]] = None,
    override_refused: bool = False,
) -> GroundingResult:
    """Validate an LLM draft against retrieved KB sections, tool facts, and execution state."""
    violations: list[str] = []

    allowed_sections = set(retrieved_section_ids)
    if override_refused:
        allowed_sections.add("POL-04 §1.3")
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
        if pat.search(draft.replace("**", "").replace("__", "")):
            violations.append("PREMATURE_EXECUTION_CLAIM")
            break

    # 3. Numeric currency & percentage grounding check
    # Only policy passages and explicit trusted facts enter this list.
    evidence_blob = "\n".join(evidence_texts)
    durations = _durations(evidence_blob)
    if decision:
        durations.update(_durations(decision.summary))
        # Only policy durations are added here. Do not authorize extra amounts
        # or percentages from clauses overridden by the final decision.
        if passages:
            for cid in decision.applied_rules + decision.overridden_rules:
                durations.update(_durations(passages.get(cid, "")))
    elif passages is not None and not is_abstain:
        # Restrict free-form numeric policy answers to the cited passages.
        cited_evidence = "\n".join(passages.get(cid, "") for cid in cited_raw)
        if _durations(draft) or _extract_percent_norms(draft) or _extract_currency_norms(draft):
            evidence_blob = cited_evidence
            durations = _durations(cited_evidence)
            if not cited_raw:
                violations.append("MISSING_NUMERIC_CITATION")
    for n, unit in sorted(_durations(draft) - durations):
        violations.append(f"UNSUPPORTED_DURATION:{n} {unit}")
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
        if decision.outcome_code in {"PRE_DISPATCH_CANCELLATION", "LOST_SHIPMENT_REFUND", "SLA_BREACH_REFUND"}:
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

    # A valid number alone does not establish that the model used it correctly.
    # Replace the entire financial narrative, including otherwise valid model prose.
    if decision is not None:
        return GroundingResult(
            passed=True,
            final_message=render_authoritative_decision(decision, proposal=proposal, escalation_id=escalation_id),
            cited_sections=list(decision.applied_rules),
        )
    return GroundingResult(passed=True, final_message=draft.strip(), cited_sections=list(dict.fromkeys(cited_raw)))
