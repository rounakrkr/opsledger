"""Central configuration, frozen business clock, pricing table, and guardrails."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[1]
load_dotenv(PROJECT_ROOT / ".env")

# Verified pricing from AICredits.in /v1/models (2026-12-30, USD per 1M tokens)
MODEL_PRICING_USD_PER_1M: dict[str, tuple[float, float]] = {
    "qwen/qwen3-235b-a22b-2507": (0.14, 0.80),
    "qwen/qwen4-max": (1.50, 4.50),
    "qwen/qwen3-30b-a3b-instruct-2507": (0.10, 0.30),
    "qwen/qwen3-coder-next": (0.12, 0.80),
    "qwen/qwen3-embedding-8b": (0.01, 0.00),
}
USD_TO_INR = 93.63


@dataclass(frozen=True)
class Settings:
    llm_base_url: str
    llm_api_key: str = field(repr=False)
    llm_model: str
    llm_ablation_model: str
    llm_temperature: float
    llm_max_tokens: int
    llm_timeout_seconds: float

    embedding_base_url: str
    embedding_api_key: str = field(repr=False)
    embedding_model: str

    app_today: date
    policy_version: str
    retrieval_mode: str

    # Hard caps (owned by Python, never by the LLM)
    max_agent_rounds: int
    max_tool_calls_per_turn: int
    max_gateway_attempts: int
    gateway_backoff_ms: tuple[int, ...]
    proposal_ttl_seconds: int
    execution_lease_seconds: int

    # Public demo protection
    rate_limit_per_min: int
    daily_llm_call_cap: int
    max_input_chars: int
    session_ttl_seconds: int

    # Paths
    kb_dir: Path
    data_dir: Path
    sessions_dir: Path

    @classmethod
    def from_env(cls) -> "Settings":
        llm_key = os.getenv("LLM_API_KEY", "").strip()
        emb_key = os.getenv("EMBEDDING_API_KEY", "").strip() or llm_key
        today_raw = os.getenv("APP_TODAY", "2026-12-31").strip()
        data_dir = Path(os.getenv("OPSLEDGER_DATA_DIR", str(PROJECT_ROOT / "data")))
        return cls(
            llm_base_url=os.getenv("LLM_BASE_URL", "https://api.aicredits.in/v1").rstrip("/"),
            llm_api_key=llm_key,
            llm_model=os.getenv("LLM_MODEL", "qwen/qwen3-235b-a22b-2507").strip(),
            llm_ablation_model=os.getenv("LLM_ABLATION_MODEL", "qwen/qwen4-max").strip(),
            llm_temperature=float(os.getenv("LLM_TEMPERATURE", "0.0")),
            llm_max_tokens=int(os.getenv("LLM_MAX_TOKENS", "700")),
            llm_timeout_seconds=float(os.getenv("LLM_TIMEOUT_SECONDS", "35.0")),
            embedding_base_url=os.getenv(
                "EMBEDDING_BASE_URL", "https://api.aicredits.in/v1"
            ).rstrip("/"),
            embedding_api_key=emb_key,
            embedding_model=os.getenv(
                "EMBEDDING_MODEL", "qwen/qwen3-embedding-8b"
            ).strip(),
            app_today=date.fromisoformat(today_raw),
            policy_version="2026-12-v1",
            retrieval_mode=os.getenv("RETRIEVAL_MODE", "hybrid").strip().lower(),
            max_agent_rounds=5,
            max_tool_calls_per_turn=8,
            max_gateway_attempts=3,
            gateway_backoff_ms=(250, 500),
            proposal_ttl_seconds=1800,
            execution_lease_seconds=60,
            rate_limit_per_min=int(os.getenv("RATE_LIMIT_PER_MIN", "25")),
            daily_llm_call_cap=int(os.getenv("DAILY_LLM_CALL_CAP", "400")),
            max_input_chars=int(os.getenv("MAX_INPUT_CHARS", "1500")),
            session_ttl_seconds=86400,
            kb_dir=PROJECT_ROOT / "kb",
            data_dir=data_dir,
            sessions_dir=data_dir / "sessions",
        )


def estimate_cost(model: str, input_tokens: int, output_tokens: int) -> tuple[float, float]:
    """Return (cost_usd, cost_inr) rounded cleanly for telemetry."""
    in_rate, out_rate = MODEL_PRICING_USD_PER_1M.get(model, (0.20, 0.80))
    cost_usd = (input_tokens * in_rate + output_tokens * out_rate) / 1_000_000.0
    cost_inr = cost_usd * USD_TO_INR
    return round(cost_usd, 6), round(cost_inr, 4)


def format_inr(paise: int) -> str:
    """Format integer paise as Indian Rupee display string (e.g. 900000 -> '₹9,000.00')."""
    rupees = paise / 100.0
    return f"₹{rupees:,.2f}"
