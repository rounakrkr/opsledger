"""OpenAI-compatible async LLM client with retry, usage/USD telemetry, and cassette replay."""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional, Protocol

import httpx

from app.config import Settings, estimate_cost


@dataclass
class LLMResult:
    content: str
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    finish_reason: str = "stop"
    input_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    latency_ms: int = 0
    cost_usd: float = 0.0
    cost_inr: float = 0.0
    model: str = ""


class LLMClientProtocol(Protocol):
    model: str

    async def complete(
        self,
        messages: list[dict[str, Any]],
        tools: Optional[list[dict[str, Any]]] = None,
    ) -> LLMResult: ...


class OpenAICompatibleLLMClient:
    """Calls AICredits.in or any OpenAI-compatible /chat/completions endpoint."""

    def __init__(
        self,
        settings: Settings,
        *,
        model_override: Optional[str] = None,
        max_retries: int = 3,
        reserve_call: Optional[Callable[[], None]] = None,
    ) -> None:
        self.base_url = settings.llm_base_url.rstrip("/")
        self.api_key = settings.llm_api_key
        self.model = model_override or settings.llm_model
        self.temperature = settings.llm_temperature
        self.max_tokens = settings.llm_max_tokens
        self.timeout = settings.llm_timeout_seconds
        self.reserve_call = reserve_call
        self.max_retries = max_retries

    async def complete(
        self,
        messages: list[dict[str, Any]],
        tools: Optional[list[dict[str, Any]]] = None,
    ) -> LLMResult:
        if not self.api_key or self.api_key.startswith("your_"):
            raise RuntimeError("LLM_API_KEY is not configured in environment.")

        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
            payload["parallel_tool_calls"] = False

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        url = f"{self.base_url}/chat/completions"

        last_err: Optional[Exception] = None
        for attempt in range(1, self.max_retries + 1):
            t0 = time.perf_counter()
            try:
                async with httpx.AsyncClient(timeout=self.timeout) as client:
                    if self.reserve_call:
                        self.reserve_call()
                    resp = await client.post(url, headers=headers, json=payload)
                ms = int((time.perf_counter() - t0) * 1000)
                if resp.status_code == 200:
                    body = resp.json()
                    choice = body["choices"][0]
                    msg = choice["message"]
                    usage = body.get("usage") or {}
                    pt = int(usage.get("prompt_tokens") or 0)
                    ct = int(usage.get("completion_tokens") or 0)
                    rt = int((usage.get("completion_tokens_details") or {}).get("reasoning_tokens") or 0)
                    cost_usd, cost_inr = estimate_cost(self.model, pt, ct)
                    return LLMResult(
                        content=(msg.get("content") or "").strip(),
                        tool_calls=msg.get("tool_calls") or [],
                        finish_reason=choice.get("finish_reason") or "stop",
                        input_tokens=pt,
                        output_tokens=ct,
                        reasoning_tokens=rt,
                        latency_ms=ms,
                        cost_usd=cost_usd,
                        cost_inr=cost_inr,
                        model=self.model,
                    )
                if resp.status_code in (429, 500, 502, 503, 504):
                    last_err = RuntimeError(f"LLM HTTP {resp.status_code}: {resp.text[:200]}")
                    if attempt < self.max_retries:
                        await asyncio.sleep(min(4.0, 0.5 * (2 ** (attempt - 1))))
                        continue
                raise RuntimeError(f"LLM HTTP {resp.status_code}: {resp.text[:250]}")
            except httpx.HTTPError as exc:
                last_err = exc
                if attempt < self.max_retries:
                    await asyncio.sleep(min(4.0, 0.5 * (2 ** (attempt - 1))))
                    continue
        raise RuntimeError(f"LLM failed after {self.max_retries} attempts: {last_err}")


class RecordingLLMClient:
    """Wraps a live LLM client and records every turn's response for offline --replay evals."""

    def __init__(self, inner: LLMClientProtocol) -> None:
        self.inner = inner
        self.model = inner.model
        self.recorded: list[dict[str, Any]] = []

    async def complete(
        self,
        messages: list[dict[str, Any]],
        tools: Optional[list[dict[str, Any]]] = None,
    ) -> LLMResult:
        res = await self.inner.complete(messages, tools=tools)
        self.recorded.append(
            {
                "content": res.content,
                "tool_calls": res.tool_calls,
                "finish_reason": res.finish_reason,
                "input_tokens": res.input_tokens,
                "output_tokens": res.output_tokens,
                "reasoning_tokens": res.reasoning_tokens,
                "latency_ms": res.latency_ms,
                "cost_usd": res.cost_usd,
                "cost_inr": res.cost_inr,
                "model": res.model,
            }
        )
        return res

    def save_cassette(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.recorded, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


class ReplayLLMClient:
    """Replays pre-recorded LLM responses sequentially so evals run with zero API key."""

    def __init__(self, steps: list[dict[str, Any]], model: str = "replay-cassette") -> None:
        self.steps = list(steps)
        self.index = 0
        self.model = steps[0].get("model", model) if steps else model

    @classmethod
    def from_file(cls, path: Path) -> "ReplayLLMClient":
        return cls(json.loads(path.read_text(encoding="utf-8")))

    async def complete(
        self,
        messages: list[dict[str, Any]],
        tools: Optional[list[dict[str, Any]]] = None,
    ) -> LLMResult:
        if self.index >= len(self.steps):
            return LLMResult(content="I don't know.", finish_reason="stop", model=self.model)
        step = self.steps[self.index]
        self.index += 1
        return LLMResult(
            content=step.get("content", ""),
            tool_calls=step.get("tool_calls") or [],
            finish_reason=step.get("finish_reason", "stop"),
            input_tokens=int(step.get("input_tokens", 0)),
            output_tokens=int(step.get("output_tokens", 0)),
            reasoning_tokens=int(step.get("reasoning_tokens", 0)),
            latency_ms=int(step.get("latency_ms", 1)),
            cost_usd=float(step.get("cost_usd", 0.0)),
            cost_inr=float(step.get("cost_inr", 0.0)),
            model=step.get("model", self.model),
        )
