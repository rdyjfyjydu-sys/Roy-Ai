from urllib.parse import urlparse

from .config import MAX_SEARCH_RESULTS


def _is_http_url(url: str) -> bool:
    parsed = urlparse(url)
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def web_search(query: str, max_results: int | None = None) -> list[dict]:
    """Search the web and return numbered, de-duplicated sources (blocking call)."""
    limit = max(1, min(max_results or MAX_SEARCH_RESULTS, 10))
    results: list[dict] = []
    seen: set[str] = set()
    try:
        from ddgs import DDGS

        with DDGS() as ddgs:
            for item in ddgs.text(query, max_results=limit):
                url = item.get("href") or item.get("url") or ""
                if not _is_http_url(url) or url in seen:
                    continue
                seen.add(url)
                results.append(
                    {
                        "index": len(results) + 1,
                        "title": (item.get("title") or "بدون عنوان")[:300],
                        "url": url,
                        "snippet": (item.get("body") or "")[:1200],
                        "domain": urlparse(url).netloc.removeprefix("www."),
                    }
                )
    except Exception as exc:
        raise RuntimeError(f"تعذر تنفيذ البحث حالياً: {type(exc).__name__}") from exc
    return results
