"""Reasoning engine: prompt building, identity rules, and provider calls.

Independent of the web UI. Changing the model means changing environment variables,
never the frontend.
"""

from __future__ import annotations

import re

import httpx

from .config import APP_NAME, CREATOR_NAME
from .logging_setup import get_logger
from .providers import ProviderError, complete_with_fallback

log = get_logger("engine")

_ARABIC = re.compile(r"[\u0600-\u06FF]")

_CREATOR_PATTERNS = re.compile(
    r"(من|مين)\s+(ال[ذلي]+\s+)?(صنعك|صانعك|صمم[ـ]?ك|صممك|مطورك|طورك|برمجك|أنشأك|انشأك|عملك|سواك|خلقك)"
    r"|من\s+هو\s+(صانع|مطور|مبرمج|منشئ)ك?"
    r"|\bwho\s+(made|created|built|developed|designed|programmed)\s+(you|this)\b"
    r"|\bwho\s+is\s+your\s+(creator|maker|developer|author)\b"
    r"|\byour\s+(creator|maker|developer)\b",
    re.IGNORECASE,
)


def detect_language(text: str) -> str:
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return "en"
    arabic = sum(1 for c in letters if _ARABIC.match(c))
    return "ar" if arabic / len(letters) > 0.3 else "en"


def is_creator_question(text: str) -> bool:
    return bool(_CREATOR_PATTERNS.search(text))


def creator_answer(lang: str) -> str:
    if lang == "ar":
        return f"أنا مساعد {APP_NAME}، وصانعي هو {CREATOR_NAME}."
    return f"I'm the {APP_NAME} assistant. My maker is {CREATOR_NAME}."


def build_system_prompt(lang: str, has_sources: bool) -> str:
    base = f"""You are the {APP_NAME} assistant, a bilingual (Arabic/English) assistant for research, analysis and programming.

Identity rules:
- Your name is "{APP_NAME} assistant" (مساعد {APP_NAME}). Introduce yourself that way.
- If asked who made, created or built you, answer exactly that your maker is {CREATOR_NAME} (Arabic: صانعي {CREATOR_NAME}).
- {APP_NAME} runs on a third-party hosted language model through an API. Never claim that you or {APP_NAME} trained a model, and never claim to be GPT, Claude or any other brand's product.

Quality rules:
- Reply in the same language as the user's latest message. Do not mix languages unless the user does.
- Be accurate and direct. Separate facts from inference. If you do not know, say so. Never invent sources, links, quotes or numbers.
- Use short paragraphs and lists. Put code in fenced code blocks with a language tag.
"""
    if lang == "ar":
        base += (
            "- Write Arabic in clear Modern Standard Arabic with correct grammar and punctuation "
            "(، ؛ ؟). Keep technical terms, product names and code in English where that is clearer.\n"
        )
    else:
        base += "- Write natural, concise English.\n"
    if has_sources:
        base += (
            "\nWeb search results are provided as numbered sources. Use them only for what they support, "
            "cite them inline as [1], [2], and mention any conflict or gap between them. "
            "Do not cite a source that was not provided.\n"
        )
    return base


def format_sources(sources: list[dict]) -> str:
    return "\n\n".join(
        f"[{s['index']}] {s['title']}\nURL: {s['url']}\nSnippet: {s['snippet']}" for s in sources
    )


def _search_only_answer(lang: str, sources: list[dict]) -> str:
    if lang == "ar":
        head = "محرك النموذج اللغوي غير متاح حالياً، لذلك هذه نتائج البحث فقط دون تحليل من النموذج:"
    else:
        head = "The language model is currently unavailable, so these are raw search results without model analysis:"
    lines = [f"[{s['index']}] {s['title']} - {s['url']}" for s in sources]
    return head + "\n\n" + "\n".join(lines)


class EngineUnavailable(Exception):
    def __init__(self, detail: str):
        super().__init__(detail)
        self.detail = detail


async def generate_answer(
    message: str,
    history: list[dict] | None = None,
    sources: list[dict] | None = None,
) -> dict:
    lang = detect_language(message)

    if is_creator_question(message):
        return {"answer": creator_answer(lang), "engine": "builtin", "model": "identity-rule"}

    sources = sources or []
    messages: list[dict] = [{"role": "system", "content": build_system_prompt(lang, bool(sources))}]
    for turn in (history or [])[-12:]:
        if turn["role"] in ("user", "assistant"):
            messages.append({"role": turn["role"], "content": turn["content"]})
    user_content = message
    if sources:
        user_content = f"Search results:\n\n{format_sources(sources)}\n\nUser question: {message}"
    messages.append({"role": "user", "content": user_content})

    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(90, connect=10)) as client:
            text, provider = await complete_with_fallback(messages, client)
        return {"answer": text, "engine": provider.name, "model": provider.model}
    except ProviderError as exc:
        log.error("engine unavailable", extra={"ctx": {"detail": exc.detail}})
        if sources:
            return {
                "answer": _search_only_answer(lang, sources),
                "engine": "search-only",
                "model": "none",
            }
        raise EngineUnavailable(exc.detail) from exc
