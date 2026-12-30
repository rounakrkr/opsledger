"""Shared pytest fixtures for OpsLedger backend invariant tests."""

from __future__ import annotations

from datetime import date
from pathlib import Path
import pytest

from app.config import Settings
from app.seed import seed_database


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    base = Settings.from_env()
    return Settings(
        llm_base_url=base.llm_base_url,
        llm_api_key=base.llm_api_key,
        llm_model=base.llm_model,
        llm_ablation_model=base.llm_ablation_model,
        llm_temperature=0.0,
        llm_max_tokens=700,
        llm_timeout_seconds=30.0,
        embedding_base_url=base.embedding_base_url,
        embedding_api_key=base.embedding_api_key,
        embedding_model=base.embedding_model,
        app_today=date(2026, 12, 31),
        policy_version="2026-12-v1",
        retrieval_mode="bm25",
        max_agent_rounds=5,
        max_tool_calls_per_turn=8,
        max_gateway_attempts=3,
        gateway_backoff_ms=(1, 1),  # fast backoff in unit tests
        proposal_ttl_seconds=1800,
        execution_lease_seconds=60,
        rate_limit_per_min=100,
        daily_llm_call_cap=1000,
        max_input_chars=1500,
        session_ttl_seconds=3600,
        kb_dir=base.kb_dir,
        data_dir=tmp_path,
        sessions_dir=tmp_path / "sessions",
    )


@pytest.fixture
def seeded_db(tmp_path: Path) -> Path:
    db_path = tmp_path / "test_sandbox.db"
    seed_database(db_path)
    return db_path
