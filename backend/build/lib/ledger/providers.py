"""Optional model providers behind one small interface. Nothing here runs in offline mode.

Supported: Hugging Face Inference router and Groq (OpenAI-compatible chat completions), Ollama, and a replay
provider that reads recorded responses from a file and is always labelled as replay.
"""
from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from .config import Settings

DEFAULT_BASE = {"huggingface": "https://router.huggingface.co/v1", "groq": "https://api.groq.com/openai/v1",
                "ollama": "http://localhost:11434"}
_cooldown_until: dict[str, float] = {}


class ProviderError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


@dataclass
class Budget:
    max_tokens: int
    max_cost: float
    tokens: int = 0
    cost: float | None = 0.0  # None once any call had an unknown price
    calls: int = 0
    log: list = field(default_factory=list)

    def check(self) -> None:
        if self.tokens >= self.max_tokens:
            raise ProviderError("token_ceiling", f"token ceiling of {self.max_tokens} reached")
        if self.cost is not None and self.cost >= self.max_cost:
            raise ProviderError("cost_ceiling", f"cost ceiling of {self.max_cost} reached")


@dataclass
class Completion:
    text: str
    model: str
    tokens_in: int | None
    tokens_out: int | None
    latency_ms: float
    cost: float | None  # None = price unknown, never guessed
    source: str


class Provider:
    name = "none"
    source = "model_live"

    def __init__(self, s: Settings):
        self.s = s
        self.model = s.llm_model
        self.base = (s.llm_base_url or DEFAULT_BASE.get(s.llm_provider, "")).rstrip("/")
        if "test-double" in (s.llm_model or ""):
            self.source = "model_mock"

    def _price(self, tin: int | None, tout: int | None) -> float | None:
        if self.s.llm_price_in_per_mtok is None or self.s.llm_price_out_per_mtok is None or tin is None or tout is None:
            return None
        return (tin * self.s.llm_price_in_per_mtok + tout * self.s.llm_price_out_per_mtok) / 1_000_000

    def _request(self, client: httpx.Client, messages: list[dict], max_tokens: int) -> tuple[str, int | None, int | None]:
        raise NotImplementedError

    def complete(self, messages: list[dict], budget: Budget, max_tokens: int = 500, cancel: threading.Event | None = None) -> Completion:
        budget.check()
        if _cooldown_until.get(self.name, 0) > time.monotonic():
            raise ProviderError("cooldown", f"{self.name} is cooling down after repeated failures")
        last: Exception | None = None
        for attempt in range(self.s.llm_max_retries + 1):
            if cancel is not None and cancel.is_set():
                raise ProviderError("cancelled", "cancelled by the user")
            t0 = time.perf_counter()
            try:
                with httpx.Client(timeout=self.s.llm_timeout_s) as client:
                    text, tin, tout = self._request(client, messages, max_tokens)
                cost = self._price(tin, tout)
                budget.calls += 1
                budget.tokens += (tin or 0) + (tout or 0)
                budget.cost = None if (cost is None or budget.cost is None) else budget.cost + cost
                c = Completion(text, self.model, tin, tout, round((time.perf_counter() - t0) * 1000, 1), cost, self.source)
                budget.log.append({"model": c.model, "tokens_in": tin, "tokens_out": tout, "latency_ms": c.latency_ms,
                                   "cost": cost if cost is not None else "unknown", "attempt": attempt + 1})
                return c
            except httpx.HTTPStatusError as e:
                last = e
                if e.response.status_code not in (408, 429, 500, 502, 503, 504):
                    raise ProviderError("provider_rejected", f"{self.name} returned HTTP {e.response.status_code}") from e
            except (httpx.TimeoutException, httpx.TransportError) as e:
                last = e
            except (KeyError, ValueError, TypeError) as e:
                raise ProviderError("bad_response", f"{self.name} returned an unexpected payload") from e
            time.sleep(min(0.2 * 2**attempt, 2.0))
        _cooldown_until[self.name] = time.monotonic() + self.s.llm_cooldown_s
        raise ProviderError("unavailable", f"{self.name} failed after {self.s.llm_max_retries + 1} attempts ({type(last).__name__})")


class OpenAICompatible(Provider):
    def __init__(self, s: Settings):
        super().__init__(s)
        self.name = s.llm_provider

    def _request(self, client, messages, max_tokens):
        headers = {"Authorization": f"Bearer {self.s.llm_api_key}"} if self.s.llm_api_key else {}
        r = client.post(self.base + "/chat/completions", headers=headers,
                        json={"model": self.model, "messages": messages, "max_tokens": max_tokens, "temperature": 0})
        r.raise_for_status()
        d = r.json()
        u = d.get("usage") or {}
        return d["choices"][0]["message"]["content"], u.get("prompt_tokens"), u.get("completion_tokens")


class Ollama(Provider):
    name = "ollama"

    def _request(self, client, messages, max_tokens):
        r = client.post(self.base + "/api/chat", json={"model": self.model, "messages": messages, "stream": False,
                                                       "options": {"temperature": 0, "num_predict": max_tokens}})
        r.raise_for_status()
        d = r.json()
        return d["message"]["content"], d.get("prompt_eval_count"), d.get("eval_count")


class Replay(Provider):
    """Replays recorded assistant messages in order. Never counted as live evidence."""
    name = "replay"
    source = "replay"

    def __init__(self, s: Settings):
        super().__init__(s)
        self.model = "replay:" + Path(s.llm_replay_file).name
        self.items = [json.loads(line)["content"] for line in Path(s.llm_replay_file).read_text().splitlines() if line.strip()]
        self.i = 0

    def complete(self, messages, budget, max_tokens=500, cancel=None):
        budget.check()
        if self.i >= len(self.items):
            raise ProviderError("replay_exhausted", "no more recorded responses")
        text = self.items[self.i]
        self.i += 1
        budget.calls += 1
        budget.log.append({"model": self.model, "tokens_in": 0, "tokens_out": 0, "latency_ms": 0, "cost": 0, "attempt": 1})
        return Completion(text, self.model, 0, 0, 0.0, 0.0, "replay")


def get_provider(s: Settings) -> Provider | None:
    if s.llm_provider in ("huggingface", "groq"):
        return OpenAICompatible(s) if s.llm_model and (s.llm_api_key or s.llm_base_url) else None
    if s.llm_provider == "ollama":
        return Ollama(s) if s.llm_model else None
    if s.llm_provider == "replay":
        return Replay(s) if s.llm_replay_file and Path(s.llm_replay_file).exists() else None
    return None


def status(s: Settings) -> dict:
    """Honest capability report for the UI and /api/meta. 'live_verified' is never asserted by the server."""
    p = get_provider(s)
    return {
        "provider": s.llm_provider, "model": s.llm_model or None, "configured": p is not None,
        "key_present": bool(s.llm_api_key), "kind": p.source if p else None,
        "cooling_down": bool(p and _cooldown_until.get(p.name, 0) > time.monotonic()),
        "limits": {"timeout_s": s.llm_timeout_s, "max_retries": s.llm_max_retries, "max_tokens_per_run": s.llm_max_tokens_per_run,
                   "max_cost_per_run": s.llm_max_cost_per_run},
        "pricing": "configured" if s.llm_price_in_per_mtok is not None and s.llm_price_out_per_mtok is not None else "unknown",
        "unavailable_reason": None if p else ("no provider configured" if s.llm_provider == "none" else "provider settings are incomplete"),
    }
