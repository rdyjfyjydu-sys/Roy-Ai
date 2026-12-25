import asyncio
import hashlib
import re
import time
import uuid
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from . import config
from .engine import EngineUnavailable, generate_answer
from .logging_setup import get_logger, setup_logging
from .providers import build_providers
from .research import web_search
from .store import Store, StoreUnavailable, get_store

setup_logging()
log = get_logger("api")

app = FastAPI(
    title="ROY Core API",
    version=config.APP_VERSION,
    description="Backend مستقل لمساعد ROY Core. الواجهة منفصلة عن محرك الاستدلال.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=config.allowed_origins(),
    allow_credentials=False,
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Content-Type"],
)

COOKIE_NAME = "roy_cid"
UUID_RE = re.compile(r"^[0-9a-fA-F-]{36}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=6000)
    use_search: bool = False
    conversation_id: str | None = None

    @field_validator("message")
    @classmethod
    def not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("الرسالة فارغة")
        return v.strip()

    @field_validator("conversation_id")
    @classmethod
    def valid_uuid(cls, v: str | None) -> str | None:
        if v is not None and not UUID_RE.match(v):
            raise ValueError("معرف المحادثة غير صالح")
        return v


class SearchRequest(BaseModel):
    query: str = Field(min_length=2, max_length=500)
    max_results: int = Field(default=5, ge=1, le=10)


class ContactRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    email: str = Field(min_length=5, max_length=200)
    message: str = Field(min_length=5, max_length=3000)
    website: str = Field(default="", max_length=200)  # honeypot: real users leave it empty

    @field_validator("email")
    @classmethod
    def valid_email(cls, v: str) -> str:
        if not EMAIL_RE.match(v.strip()):
            raise ValueError("البريد الإلكتروني غير صالح")
        return v.strip()


def error_body(request: Request, detail: str, code: str) -> dict:
    return {"detail": detail, "code": code, "request_id": getattr(request.state, "request_id", None)}


@app.middleware("http")
async def request_logging(request: Request, call_next):
    request.state.request_id = uuid.uuid4().hex[:12]
    started = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        log.exception(
            "unhandled error",
            extra={"ctx": {"request_id": request.state.request_id, "path": request.url.path}},
        )
        return JSONResponse(
            status_code=500,
            content=error_body(request, "حدث خطأ داخلي غير متوقع.", "internal_error"),
        )
    response.headers["X-Request-ID"] = request.state.request_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    if request.url.path.startswith("/api/"):
        log.info(
            "request",
            extra={
                "ctx": {
                    "request_id": request.state.request_id,
                    "method": request.method,
                    "path": request.url.path,
                    "status": response.status_code,
                    "ms": round((time.perf_counter() - started) * 1000),
                }
            },
        )
    return response


@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException):
    code = exc.headers.get("X-Error-Code", "http_error") if exc.headers else "http_error"
    return JSONResponse(status_code=exc.status_code, content=error_body(request, str(exc.detail), code))


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    first = exc.errors()[0] if exc.errors() else {}
    field = ".".join(str(p) for p in first.get("loc", [])[1:]) or "request"
    return JSONResponse(
        status_code=422,
        content=error_body(request, f"مدخلات غير صالحة ({field}): {first.get('msg', '')}", "validation_error"),
    )


def fail(status: int, detail: str, code: str) -> HTTPException:
    return HTTPException(status_code=status, detail=detail, headers={"X-Error-Code": code})


def owner_id(request: Request, response: Response) -> str:
    """Anonymous visitor identity held in an HttpOnly cookie; scopes all stored chats."""
    cid = request.cookies.get(COOKIE_NAME)
    if cid and UUID_RE.match(cid):
        return cid
    cid = str(uuid.uuid4())
    response.set_cookie(
        COOKIE_NAME,
        cid,
        max_age=60 * 60 * 24 * 365,
        httponly=True,
        samesite="lax",
        secure=request.url.scheme == "https",
        path="/",
    )
    request.state.new_owner = cid
    return cid


def client_hash(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    ip = forwarded.split(",")[0].strip() or (request.client.host if request.client else "unknown")
    return hashlib.sha256(f"{config.hash_salt()}:{ip}".encode()).hexdigest()


@app.get("/", include_in_schema=False)
async def home():
    return RedirectResponse(url="/web/index.html")


@app.get("/about", include_in_schema=False)
async def about():
    return RedirectResponse(url="/web/about.html")


@app.get("/api/health")
async def health():
    return {"status": "ok", "service": "ROY Core API", "version": config.APP_VERSION}


@app.get("/api/status")
async def status(store: Store | None = Depends(get_store)):
    providers = [p.public for p in build_providers()]
    memory = "disabled"
    if store is not None:
        try:
            memory = "ok" if await store.ping() else "error"
        except StoreUnavailable:
            memory = "error"
    return {
        "engine": {"configured": bool(providers), "providers": providers},
        "memory": memory,
        "version": config.APP_VERSION,
    }


@app.post("/api/search")
async def search(req: SearchRequest):
    try:
        results = await asyncio.to_thread(web_search, req.query, req.max_results)
    except RuntimeError as exc:
        log.warning("search failed", extra={"ctx": {"detail": str(exc)}})
        raise fail(502, str(exc), "search_failed")
    return {"query": req.query, "count": len(results), "results": results}


async def safe_store(coro, default=None):
    """Memory is optional: a database failure must not break chatting."""
    try:
        return await coro
    except StoreUnavailable as exc:
        log.warning("store unavailable", extra={"ctx": {"detail": str(exc)}})
        return default
    except Exception:
        log.exception("store error")
        return default


@app.post("/api/chat")
async def chat(
    req: ChatRequest,
    request: Request,
    response: Response,
    store: Store | None = Depends(get_store),
):
    owner = owner_id(request, response)
    conv_id = req.conversation_id
    history: list[dict] = []

    if store is not None:
        recent = await safe_store(
            store.recent_user_messages(owner, 60), default=0
        )
        if recent >= config.CHAT_RATE_LIMIT_PER_MINUTE:
            raise fail(429, "عدد الرسائل كبير خلال دقيقة، حاول بعد قليل.", "rate_limited")
        if conv_id:
            owned = await safe_store(store.owns_conversation(owner, conv_id), default=False)
            if not owned:
                raise fail(404, "المحادثة غير موجودة.", "conversation_not_found")
            history = await safe_store(
                store.history(owner, conv_id, config.HISTORY_LIMIT), default=[]
            )

    sources: list[dict] = []
    search_ok: bool | None = None
    if req.use_search:
        try:
            sources = await asyncio.to_thread(web_search, req.message, config.MAX_SEARCH_RESULTS)
            search_ok = True
        except RuntimeError as exc:
            search_ok = False
            log.warning("search failed", extra={"ctx": {"detail": str(exc)}})

    try:
        result = await generate_answer(req.message, history, sources)
    except EngineUnavailable as exc:
        raise fail(
            503,
            "محرك النموذج اللغوي غير متاح حالياً. تحقق من ضبط مزود النموذج في Environment Variables. "
            f"التفاصيل: {exc.detail}",
            "engine_unavailable",
        )

    shown_sources = sources if result["engine"] != "builtin" else []

    if store is not None:
        if not conv_id:
            conv_id = await safe_store(store.create_conversation(owner, req.message))
        if conv_id:
            await safe_store(store.add_message(conv_id, "user", req.message))
            await safe_store(
                store.add_message(
                    conv_id,
                    "assistant",
                    result["answer"],
                    shown_sources,
                    result["engine"],
                    result["model"],
                )
            )

    return {
        **result,
        "sources": shown_sources,
        "search": {"requested": req.use_search, "ok": search_ok},
        "conversation_id": conv_id,
    }


def require_store(store: Store | None) -> Store:
    if store is None:
        raise fail(503, "ذاكرة المحادثات غير مفعلة (DATABASE_URL غير مضبوط).", "memory_disabled")
    return store


def check_uuid(value: str) -> str:
    if not UUID_RE.match(value):
        raise fail(422, "معرف المحادثة غير صالح.", "validation_error")
    return value


@app.get("/api/conversations")
async def list_conversations(
    request: Request, response: Response, store: Store | None = Depends(get_store)
):
    owner = owner_id(request, response)
    if store is None:
        return {"enabled": False, "conversations": []}
    items = await safe_store(store.list_conversations(owner), default=None)
    if items is None:
        raise fail(503, "تعذر الوصول إلى سجل المحادثات حالياً.", "memory_unavailable")
    return {"enabled": True, "conversations": items}


@app.get("/api/conversations/{conv_id}")
async def get_conversation(
    conv_id: str, request: Request, response: Response, store: Store | None = Depends(get_store)
):
    owner = owner_id(request, response)
    found = await require_store(store).get_conversation(owner, check_uuid(conv_id))
    if found is None:
        raise fail(404, "المحادثة غير موجودة.", "conversation_not_found")
    return found


@app.delete("/api/conversations/{conv_id}")
async def delete_conversation(
    conv_id: str, request: Request, response: Response, store: Store | None = Depends(get_store)
):
    owner = owner_id(request, response)
    deleted = await require_store(store).delete_conversation(owner, check_uuid(conv_id))
    if not deleted:
        raise fail(404, "المحادثة غير موجودة.", "conversation_not_found")
    return {"deleted": True}


@app.post("/api/contact")
async def contact(req: ContactRequest, request: Request, store: Store | None = Depends(get_store)):
    if req.website:
        # Honeypot filled: pretend success so bots learn nothing.
        return {"ok": True}
    store = require_store(store)
    ip_hash = client_hash(request)
    recent = await safe_store(store.recent_contacts(ip_hash, 3600), default=0)
    if recent >= config.CONTACT_RATE_LIMIT_PER_HOUR:
        raise fail(429, "تم إرسال رسائل كثيرة، حاول لاحقاً.", "rate_limited")
    try:
        await store.add_contact(req.name.strip(), req.email, req.message.strip(), ip_hash)
    except StoreUnavailable:
        raise fail(503, "تعذر حفظ الرسالة حالياً، حاول لاحقاً.", "memory_unavailable")
    log.info("contact received", extra={"ctx": {"request_id": request.state.request_id}})
    return {"ok": True}


WEB_DIR = Path(__file__).resolve().parent.parent / "web"
if WEB_DIR.is_dir():
    app.mount("/web", StaticFiles(directory=str(WEB_DIR), html=True), name="web")

if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:app", host=config.HOST, port=config.PORT, reload=False)
