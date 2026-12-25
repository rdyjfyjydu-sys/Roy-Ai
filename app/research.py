from .config import MAX_SEARCH_RESULTS

def web_search(query: str, max_results: int | None = None) -> list[dict]:
    limit = max_results or MAX_SEARCH_RESULTS
    limit = max(1, min(limit, 10))
    results = []
    try:
        from ddgs import DDGS
        with DDGS() as ddgs:
            for item in ddgs.text(query, max_results=limit):
                results.append({
                    "title": (item.get("title") or "بدون عنوان")[:300],
                    "url": item.get("href") or item.get("url") or "",
                    "snippet": (item.get("body") or "")[:1200],
                })
    except Exception as exc:
        raise RuntimeError(f"تعذر تنفيذ البحث حالياً: {exc}") from exc
    return results
