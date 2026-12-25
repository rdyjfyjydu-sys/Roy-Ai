"""LLM providers. The UI never talks to a model: swap models by changing env vars only.

Providers are tried in order. Any OpenAI-compatible chat-completions API works.

  1. custom  - LLM_API_KEY (+ LLM_BASE_URL, LLM_MODEL). OpenAI, Groq, OpenRouter, Together...
  2. neon    - NEON_AI_GATEWAY_TOKEN + NEON_AI_GATEWAY_BASE_URL (+ NEON_AI_MODEL)
  3. vercel  - AI_GATEWAY_API_KEY or VERCEL_OIDC_TOKEN (+ VERCEL_AI_MODEL)
  4. ollama  - OLLAMA_URL (+ OLLAMA_MODEL), only when explicitly set
  5. free    - keyless public fallback (FREE_LLM_BASE_URL / FREE_LLM_MODEL). Prompts leave
               this deployment for a third party, so set ROY_FREE_FALLBACK=0 to disable it.

Set LLM_PROVIDER=<name> to force exactly one provider.
"""

from __future__ import annotations

import asyncio
import os
import re
import time
from dataclasses import dataclass

import httpx

from .logging_setup import get_logger

log = get_logger("providers")

COOLDOWN_SECONDS = 60
FREE_RETRIES = 2
FREE_RETRY_DELAY = 2.0
FREE_MAX_WAIT = 8.0
_cooldown_until: dict[str, float] = {}


class ProviderError(Exception):
    def __init__(self, provider: str, detail: str, status: int | None = None):
        super().__init__(f"{provider}: {detail}")
        self.provider = provider
        self.detail = detail
        self.status = status
        self.retry_after: float | None = None


@dataclass(frozen=True)
class Provider:
    name: str
    base_url: str
    api_key: str | None
    model: str

    @property
    def public(self) -> dict:
        return {"name": self.name, "model": self.model}


def build_providers() -> list[Provider]:
    env = os.environ.get
    providers: list[Provider] = []

    if env("LLM_API_KEY"):
        providers.append(
            Provider(
                "custom",
                (env("LLM_BASE_URL") or "https://api.openai.com/v1").rstrip("/"),
                env("LLM_API_KEY"),
                env("LLM_MODEL") or "gpt-4o-mini",
            )
        )
    if env("NEON_AI_GATEWAY_TOKEN") and env("NEON_AI_GATEWAY_BASE_URL"):
        providers.append(
            Provider(
                "neon",
                env("NEON_AI_GATEWAY_BASE_URL", "").rstrip("/") + "/v1",
                env("NEON_AI_GATEWAY_TOKEN"),
                env("NEON_AI_MODEL") or "gpt-oss-120b",
            )
        )
    vercel_key = env("AI_GATEWAY_API_KEY") or env("VERCEL_OIDC_TOKEN")
    if vercel_key:
        providers.append(
            Provider(
                "vercel",
                "https://ai-gateway.vercel.sh/v1",
                vercel_key,
                env("VERCEL_AI_MODEL") or "openai/gpt-oss-120b",
            )
        )
    if env("OLLAMA_URL"):
        providers.append(
            Provider(
                "ollama",
                env("OLLAMA_URL", "").rstrip("/") + "/v1",
                None,
                env("OLLAMA_MODEL") or "qwen2.5:1.5b",
            )
        )

    if (env("ROY_FREE_FALLBACK") or "1").strip().lower() not in ("0", "false", "no", "off"):
        providers.append(
            Provider(
                "free",
                (env("FREE_LLM_BASE_URL") or "https://text.pollinations.ai/openai").rstrip("/"),
                None,
                env("FREE_LLM_MODEL") or "openai",
            )
        )

    forced = (env("LLM_PROVIDER") or "").strip().lower()
    if forced:
        providers = [p for p in providers if p.name == forced]
    return providers


def _in_cooldown(name: str) -> bool:
    return _cooldown_until.get(name, 0) > time.monotonic()


def reset_cooldowns() -> None:
    _cooldown_until.clear()


def _friendly_error(status: int, body: str) -> str:
    low = body.lower()
    if "paid_plan_required" in low or "paid plan" in low:
        return "الخدمة تتطلب خطة مدفوعة"
    if "free_limit" in low or "free limit" in low:
        return "تجاوزت المحرك المجاني المؤقت حدّه (رد واحد كل 45 ثانية)، أعد المحاولة بعد لحظات"
    if "customer_verification_required" in low or "credit card" in low:
        return "الخدمة تتطلب إضافة بطاقة دفع"
    if status in (401, 403):
        return "رفض المزود مفتاح الاتصال أو الصلاحية"
    if status == 429:
        return "تجاوز حد الاستخدام لدى المزود"
    return f"خطأ من المزود (HTTP {status})"


async def complete(
    provider: Provider,
    messages: list[dict],
    client: httpx.AsyncClient,
    temperature: float = 0.4,
    max_tokens: int = 2000,
) -> str:
    headers = {"Content-Type": "application/json"}
    if provider.api_key:
        headers["Authorization"] = f"Bearer {provider.api_key}"
    payload = {
        "model": provider.model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": False,
    }
    try:
        response = await client.post(
            f"{provider.base_url}/chat/completions", json=payload, headers=headers
        )
    except httpx.HTTPError as exc:
        raise ProviderError(provider.name, f"تعذر الاتصال: {type(exc).__name__}") from exc

    if response.status_code >= 400:
        body = response.text[:500]
        error = ProviderError(
            provider.name, _friendly_error(response.status_code, body), response.status_code
        )
        match = re.search(r"retry after (\d+)\s*s", body, re.IGNORECASE)
        if match:
            error.retry_after = float(match.group(1))
        raise error
    try:
        text = (response.json()["choices"][0]["message"].get("content") or "").strip()
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise ProviderError(provider.name, "استجابة غير متوقعة من المزود") from exc
    if not text:
        raise ProviderError(provider.name, "عاد النموذج بإجابة فارغة")
    return text


async def complete_with_fallback(
    messages: list[dict], client: httpx.AsyncClient
) -> tuple[str, Provider]:
    providers = build_providers()
    if not providers:
        raise ProviderError("none", "لم يتم ضبط أي مزود نماذج لغوية")

    available = [p for p in providers if not _in_cooldown(p.name)]
    # Never fail just because every provider is cooling down: retry them all instead.
    candidates = available or providers

    errors: list[ProviderError] = []
    for provider in candidates:
        attempts = FREE_RETRIES + 1 if provider.name == "free" else 1
        for attempt in range(attempts):
            try:
                text = await complete(provider, messages, client)
                return text, provider
            except ProviderError as exc:
                log.warning(
                    "provider failed",
                    extra={
                        "ctx": {
                            "provider": exc.provider,
                            "status": exc.status,
                            "detail": exc.detail,
                            "attempt": attempt + 1,
                        }
                    },
                )
                # The keyless public endpoint rate-limits bursts; wait briefly and retry.
                if provider.name == "free" and attempt < attempts - 1:
                    wait = exc.retry_after + 0.5 if exc.retry_after else FREE_RETRY_DELAY
                    await asyncio.sleep(min(wait, FREE_MAX_WAIT))
                    continue
                errors.append(exc)
                if provider.name != "free" and exc.status in (401, 402, 403):
                    _cooldown_until[provider.name] = time.monotonic() + COOLDOWN_SECONDS

    if not errors:
        raise ProviderError("all", "كل المزودين في فترة انتظار مؤقتة بعد أخطاء سابقة")
    raise ProviderError("all", "؛ ".join(f"{e.provider}: {e.detail}" for e in errors))
