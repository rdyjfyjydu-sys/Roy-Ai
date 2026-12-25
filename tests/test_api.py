import httpx
import pytest
from fastapi.testclient import TestClient

from app import engine, main, providers
from app.store import get_store

PROVIDER_ENV = [
    "LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL", "LLM_PROVIDER",
    "NEON_AI_GATEWAY_TOKEN", "NEON_AI_GATEWAY_BASE_URL",
    "AI_GATEWAY_API_KEY", "VERCEL_OIDC_TOKEN", "OLLAMA_URL",
    "ROY_FREE_FALLBACK", "FREE_LLM_BASE_URL", "FREE_LLM_MODEL",
]


class FakeStore:
    def __init__(self):
        self.conversations: dict[str, dict] = {}
        self.contacts: list[dict] = []
        self.counter = 0

    async def ping(self):
        return True

    async def recent_user_messages(self, owner, seconds):
        return 0

    async def create_conversation(self, owner, title):
        self.counter += 1
        cid = f"00000000-0000-0000-0000-{self.counter:012d}"
        self.conversations[cid] = {"owner": owner, "title": title, "messages": []}
        return cid

    async def owns_conversation(self, owner, cid):
        return cid in self.conversations and self.conversations[cid]["owner"] == owner

    async def history(self, owner, cid, limit):
        if not await self.owns_conversation(owner, cid):
            return []
        return [
            {"role": m["role"], "content": m["content"]}
            for m in self.conversations[cid]["messages"][-limit:]
        ]

    async def add_message(self, cid, role, content, sources=None, engine=None, model=None):
        self.conversations[cid]["messages"].append(
            {"role": role, "content": content, "sources": sources or [], "engine": engine, "model": model, "created_at": "now"}
        )

    async def list_conversations(self, owner, limit=50):
        return [
            {"id": k, "title": v["title"], "updated_at": "now"}
            for k, v in self.conversations.items() if v["owner"] == owner
        ]

    async def get_conversation(self, owner, cid):
        c = self.conversations.get(cid)
        if not c or c["owner"] != owner:
            return None
        return {"id": cid, "title": c["title"], "messages": c["messages"]}

    async def delete_conversation(self, owner, cid):
        if not await self.owns_conversation(owner, cid):
            return False
        del self.conversations[cid]
        return True

    async def add_contact(self, name, email, message, ip_hash):
        self.contacts.append({"name": name, "email": email, "message": message})

    async def recent_contacts(self, ip_hash, seconds):
        return len(self.contacts)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for key in PROVIDER_ENV:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("ROY_FREE_FALLBACK", "0")
    providers.reset_cooldowns()


@pytest.fixture
def store():
    return FakeStore()


@pytest.fixture
def client(store):
    main.app.dependency_overrides[get_store] = lambda: store
    with TestClient(main.app) as c:
        yield c
    main.app.dependency_overrides.clear()


@pytest.fixture
def fake_llm(monkeypatch):
    async def fake_complete(provider, messages, client, **kwargs):
        return f"echo: {messages[-1]['content'][:40]}"

    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_MODEL", "test-model")
    monkeypatch.setattr(providers, "complete", fake_complete)


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"
    assert "X-Request-ID" in r.headers


def test_status_reports_no_engine_when_unconfigured(client):
    body = client.get("/api/status").json()
    assert body["engine"]["configured"] is False
    assert body["memory"] == "ok"


def test_status_never_leaks_keys(client, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "super-secret-value")
    assert "super-secret-value" not in client.get("/api/status").text


def test_root_redirects_to_ui(client):
    r = client.get("/", follow_redirects=False)
    assert r.status_code in (302, 307)
    assert r.headers["location"] == "/web/index.html"


def test_static_pages_are_served(client):
    assert client.get("/web/index.html").status_code == 200
    assert client.get("/web/about.html").status_code == 200


def test_chat_returns_503_with_clear_error_when_no_engine(client):
    r = client.post("/api/chat", json={"message": "hello"})
    assert r.status_code == 503
    assert r.json()["code"] == "engine_unavailable"
    assert r.json()["request_id"]


def test_chat_with_provider_stores_memory(client, fake_llm, store):
    r = client.post("/api/chat", json={"message": "ما هي عاصمة مصر؟"})
    assert r.status_code == 200
    body = r.json()
    assert body["engine"] == "custom"
    assert body["model"] == "test-model"
    cid = body["conversation_id"]
    assert cid in store.conversations

    r2 = client.post("/api/chat", json={"message": "and then?", "conversation_id": cid})
    assert r2.status_code == 200
    assert len(store.conversations[cid]["messages"]) == 4

    listed = client.get("/api/conversations").json()
    assert listed["conversations"][0]["id"] == cid
    assert len(client.get(f"/api/conversations/{cid}").json()["messages"]) == 4


def test_conversations_are_private_between_visitors(client, fake_llm, store):
    cid = client.post("/api/chat", json={"message": "secret"}).json()["conversation_id"]
    with TestClient(main.app) as other:  # new cookie jar = different visitor
        assert other.get(f"/api/conversations/{cid}").status_code == 404
        assert other.delete(f"/api/conversations/{cid}").status_code == 404
        r = other.post("/api/chat", json={"message": "hi", "conversation_id": cid})
        assert r.status_code == 404
    assert cid in store.conversations


def test_delete_conversation(client, fake_llm):
    cid = client.post("/api/chat", json={"message": "hello"}).json()["conversation_id"]
    assert client.delete(f"/api/conversations/{cid}").json() == {"deleted": True}
    assert client.get(f"/api/conversations/{cid}").status_code == 404


@pytest.mark.parametrize(
    "question,expected",
    [
        ("من صنعك؟", "صانعي هو Roy"),
        ("مين صانعك", "صانعي هو Roy"),
        ("Who created you?", "My maker is Roy"),
        ("who is your creator", "My maker is Roy"),
    ],
)
def test_creator_question_answers_roy_without_engine(client, question, expected):
    r = client.post("/api/chat", json={"message": question})
    assert r.status_code == 200
    assert expected in r.json()["answer"]
    assert r.json()["engine"] == "builtin"


def test_normal_question_is_not_treated_as_creator_question():
    assert not engine.is_creator_question("ما هي عاصمة فرنسا؟")
    assert not engine.is_creator_question("Explain how a car is made")


def test_language_detection():
    assert engine.detect_language("كيف حالك اليوم") == "ar"
    assert engine.detect_language("How are you today") == "en"


def test_search_sources_returned_and_used(client, fake_llm, monkeypatch):
    sources = [
        {"index": 1, "title": "T", "url": "https://example.com/a", "snippet": "s", "domain": "example.com"}
    ]
    monkeypatch.setattr(main, "web_search", lambda q, n=None: sources)
    body = client.post("/api/chat", json={"message": "news", "use_search": True}).json()
    assert body["sources"] == sources
    assert body["search"] == {"requested": True, "ok": True}


def test_search_failure_does_not_break_chat(client, fake_llm, monkeypatch):
    def boom(q, n=None):
        raise RuntimeError("down")

    monkeypatch.setattr(main, "web_search", boom)
    body = client.post("/api/chat", json={"message": "news", "use_search": True}).json()
    assert body["sources"] == []
    assert body["search"] == {"requested": True, "ok": False}


def test_search_only_fallback_when_engine_down(client, monkeypatch):
    sources = [
        {"index": 1, "title": "T", "url": "https://example.com/a", "snippet": "s", "domain": "example.com"}
    ]
    monkeypatch.setattr(main, "web_search", lambda q, n=None: sources)
    body = client.post("/api/chat", json={"message": "news", "use_search": True}).json()
    assert body["engine"] == "search-only"
    assert "https://example.com/a" in body["answer"]


def test_search_endpoint_error_is_502(client, monkeypatch):
    def boom(q, n=None):
        raise RuntimeError("down")

    monkeypatch.setattr(main, "web_search", boom)
    r = client.post("/api/search", json={"query": "abc"})
    assert r.status_code == 502
    assert r.json()["code"] == "search_failed"


@pytest.mark.parametrize(
    "payload",
    [{"message": ""}, {"message": "   "}, {"message": "x" * 6001}, {"message": "hi", "conversation_id": "nope"}],
)
def test_chat_validation_errors(client, payload):
    r = client.post("/api/chat", json=payload)
    assert r.status_code == 422
    assert r.json()["code"] == "validation_error"


def test_provider_fallback_skips_failed_provider(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "k1")
    monkeypatch.setenv("NEON_AI_GATEWAY_TOKEN", "k2")
    monkeypatch.setenv("NEON_AI_GATEWAY_BASE_URL", "https://neon.example")

    async def fake_complete(provider, messages, client, **kwargs):
        if provider.name == "custom":
            raise providers.ProviderError("custom", "down", 500)
        return "from neon"

    monkeypatch.setattr(providers, "complete", fake_complete)

    import asyncio

    async def run():
        async with httpx.AsyncClient() as c:
            return await providers.complete_with_fallback([{"role": "user", "content": "x"}], c)

    text, provider = asyncio.run(run())
    assert text == "from neon"
    assert provider.name == "neon"


def test_free_fallback_is_last_and_can_be_disabled(monkeypatch):
    monkeypatch.setenv("NEON_AI_GATEWAY_TOKEN", "k2")
    monkeypatch.setenv("NEON_AI_GATEWAY_BASE_URL", "https://neon.example")
    assert [p.name for p in providers.build_providers()] == ["neon"]

    monkeypatch.setenv("ROY_FREE_FALLBACK", "1")
    assert [p.name for p in providers.build_providers()] == ["neon", "free"]


def test_paid_gateway_failure_falls_back_to_free(monkeypatch):
    monkeypatch.setenv("ROY_FREE_FALLBACK", "1")
    monkeypatch.setenv("NEON_AI_GATEWAY_TOKEN", "k2")
    monkeypatch.setenv("NEON_AI_GATEWAY_BASE_URL", "https://neon.example")

    async def fake_complete(provider, messages, client, **kwargs):
        if provider.name == "neon":
            raise providers.ProviderError("neon", "paid plan", 403)
        return "from free"

    monkeypatch.setattr(providers, "complete", fake_complete)

    import asyncio

    async def run():
        async with httpx.AsyncClient() as c:
            return await providers.complete_with_fallback([{"role": "user", "content": "x"}], c)

    text, provider = asyncio.run(run())
    assert (text, provider.name) == ("from free", "free")
    assert providers._in_cooldown("neon")


def test_all_providers_in_cooldown_are_still_retried(monkeypatch):
    monkeypatch.setenv("NEON_AI_GATEWAY_TOKEN", "k2")
    monkeypatch.setenv("NEON_AI_GATEWAY_BASE_URL", "https://neon.example")
    providers._cooldown_until["neon"] = float("inf")

    async def fake_complete(provider, messages, client, **kwargs):
        return "recovered"

    monkeypatch.setattr(providers, "complete", fake_complete)

    import asyncio

    async def run():
        async with httpx.AsyncClient() as c:
            return await providers.complete_with_fallback([{"role": "user", "content": "x"}], c)

    text, _ = asyncio.run(run())
    assert text == "recovered"


def test_forced_provider(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "k1")
    monkeypatch.setenv("NEON_AI_GATEWAY_TOKEN", "k2")
    monkeypatch.setenv("NEON_AI_GATEWAY_BASE_URL", "https://neon.example")
    monkeypatch.setenv("LLM_PROVIDER", "neon")
    assert [p.name for p in providers.build_providers()] == ["neon"]


def test_contact_saved(client, store):
    r = client.post(
        "/api/contact",
        json={"name": "Sara", "email": "sara@example.com", "message": "مرحبا، أريد التواصل"},
    )
    assert r.status_code == 200
    assert len(store.contacts) == 1


def test_contact_honeypot_is_dropped(client, store):
    r = client.post(
        "/api/contact",
        json={"name": "Bot", "email": "bot@example.com", "message": "spam spam", "website": "http://spam"},
    )
    assert r.status_code == 200
    assert store.contacts == []


def test_contact_rejects_bad_email(client):
    r = client.post("/api/contact", json={"name": "A", "email": "not-an-email", "message": "hello there"})
    assert r.status_code == 422


def test_memory_disabled_without_database(monkeypatch):
    main.app.dependency_overrides[get_store] = lambda: None
    try:
        with TestClient(main.app) as c:
            assert c.get("/api/conversations").json() == {"enabled": False, "conversations": []}
            r = c.post("/api/contact", json={"name": "A", "email": "a@b.co", "message": "hello there"})
            assert r.status_code == 503
            assert r.json()["code"] == "memory_disabled"
    finally:
        main.app.dependency_overrides.clear()
