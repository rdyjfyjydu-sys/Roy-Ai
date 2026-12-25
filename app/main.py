from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from fastapi.staticfiles import StaticFiles
from pathlib import Path
from .research import web_search
from .engine import generate_answer
from fastapi.responses import RedirectResponse

app = FastAPI(
    title="ROY Core API",
    version="3.0.0",
    description="Backend مستقل لمساعد ROY Core، جاهز للربط بواجهة موقع."
)

# Local development only. Before public deployment, restrict this to your website domain.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:8000", "http://localhost:8000"],
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)

class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=6000)
    use_search: bool = False

class SearchRequest(BaseModel):
    query: str = Field(min_length=2, max_length=500)
    max_results: int = Field(default=5, ge=1, le=10)

@app.get("/", include_in_schema=False)
async def home():
    return RedirectResponse(url="/web/index.html")

@app.get("/api/health")
async def health():
    return {"status": "ok", "service": "ROY Core API", "version": "3.0.0"}

@app.post("/api/search")
async def search(req: SearchRequest):
    try:
        results = web_search(req.query, req.max_results)
        return {"query": req.query, "count": len(results), "results": results}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))

@app.post("/api/chat")
async def chat(req: ChatRequest):
    context = ""
    sources = []
    if req.use_search:
        try:
            sources = web_search(req.message, 5)
            context = "\n\n".join(
                f"العنوان: {x['title']}\nالرابط: {x['url']}\nالملخص: {x['snippet']}"
                for x in sources
            )
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"فشل البحث: {exc}")
    result = await generate_answer(req.message, context)
    return {**result, "sources": sources}

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
if WEB_DIR.is_dir():
    app.mount("/web", StaticFiles(directory=str(WEB_DIR), html=True), name="web")

if __name__ == "__main__":
    import uvicorn
    from .config import HOST, PORT
    uvicorn.run("app.main:app", host=HOST, port=PORT, reload=False)
