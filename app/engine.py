import httpx
from .config import OLLAMA_URL, OLLAMA_MODEL

SYSTEM_PROMPT = """أنت ROY Core، مساعد عربي/إنجليزي للبحث والتحليل والبرمجة.
أجب بدقة ووضوح. ميّز بين الحقائق والاستنتاجات. لا تختلق مصادر أو نتائج.
إذا زُودت بمصادر، استخدمها فقط لما تدعمه واذكر روابطها عند الحاجة.
إذا لم تعرف الإجابة فقل ذلك بوضوح."""

async def generate_answer(message: str, context: str = "") -> dict:
    prompt = message
    if context.strip():
        prompt = (
            "اعتمد على نتائج البحث التالية عند الإجابة، ولا تعتبرها صحيحة تلقائياً. "
            "اذكر أي نقص أو تعارض.\n\n"
            f"{context}\n\nسؤال المستخدم: {message}"
        )
    payload = {
        "model": OLLAMA_MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
        "stream": False,
        "options": {"temperature": 0.4, "num_ctx": 2048},
    }
    try:
        async with httpx.AsyncClient(timeout=120) as client:
            response = await client.post(f"{OLLAMA_URL}/api/chat", json=payload)
            response.raise_for_status()
            data = response.json()
            answer = data.get("message", {}).get("content", "").strip()
            if not answer:
                raise RuntimeError("عاد المحرك بإجابة فارغة.")
            return {"answer": answer, "engine": "ollama", "model": OLLAMA_MODEL}
    except (httpx.HTTPError, RuntimeError) as exc:
        return {
            "answer": (
                "محرك اللغة غير متصل حالياً، لذلك لم أأنشئ إجابة من النموذج. "
                "يمكنك تثبيت Ollama وتشغيل النموذج المحدد في ملف .env. "
                f"تفاصيل الاتصال: {exc}"
            ),
            "engine": "unavailable",
            "model": OLLAMA_MODEL,
        }
