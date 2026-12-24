import logging
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, Request, Response
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from psycopg import DataError

from . import preview
from .api import documents, reconciliations, records
from .api.schemas import SessionIn
from .config import settings
from .db import close_pool, migrate, tx
from .security import COOKIE, Guard, actor, open_session

log = logging.getLogger("uvicorn.error")


@asynccontextmanager
async def lifespan(_: FastAPI):
    if not settings().keyring:
        log.warning("API_KEYS is not set: anyone who can reach this port has full access")
    migrate()
    yield
    preview.close()
    close_pool()


app = FastAPI(
    title="Document Intelligence API",
    version="1.0.0",
    lifespan=lifespan,
    docs_url=None,  # its page loads scripts from a CDN; ours is served from here
    redoc_url=None,
    openapi_url="/api/openapi.json",
)
app.add_middleware(Guard)
for r in (documents.router, records.router, reconciliations.router):
    app.include_router(r)


@app.exception_handler(Exception)
async def unexpected(request: Request, exc: Exception) -> JSONResponse:
    log.error("unhandled error on %s %s", request.method, request.url.path, exc_info=exc)
    return JSONResponse({"detail": "Something went wrong on the server."}, 500)


@app.exception_handler(DataError)
async def unstorable(_: Request, __: DataError) -> JSONResponse:
    return JSONResponse({"detail": "The request holds a character or number that cannot be stored."}, 422)


@app.get("/api/health", tags=["system"])
def health() -> dict:
    with tx() as conn:
        conn.execute("SELECT 1")
    return {"status": "ok"}


@app.get("/api/docs", include_in_schema=False)
def api_docs() -> RedirectResponse:
    return RedirectResponse("/api-docs.html")


@app.post("/api/session", tags=["system"])
def sign_in(body: SessionIn, response: Response) -> dict:
    return {"name": open_session(body.key, response)}


@app.get("/api/session", tags=["system"])
def session(who: Annotated[str, Depends(actor)]) -> dict:
    return {"name": who, "sign_in_required": bool(settings().keyring)}


@app.delete("/api/session", tags=["system"], status_code=204)
def sign_out(response: Response) -> None:
    response.delete_cookie(COOKIE, path="/api")


@app.get("/api/stats", tags=["system"])
def stats(who: Annotated[str, Depends(actor)]) -> dict:
    with tx() as conn:
        out = conn.execute("""
            SELECT (SELECT count(*) FROM documents) AS documents, (SELECT count(*) FROM documents WHERE status = 'failed') AS failed,
                   (SELECT count(*) FROM documents WHERE status IN ('queued','processing')) AS active,
                   (SELECT coalesce(sum(page_count), 0) FROM documents) AS pages, (SELECT count(*) FROM records) AS records,
                   (SELECT count(*) FROM records WHERE status = 'needs_review') AS needs_review,
                   (SELECT count(*) FROM records WHERE status = 'approved') AS approved,
                   (SELECT count(*) FROM jobs WHERE status = 'queued') AS queued_jobs""").fetchone()
        out["issues"] = conn.execute(
            "SELECT code, count(DISTINCT record_id) AS records FROM issues WHERE severity <> 'info' "
            "GROUP BY code ORDER BY 2 DESC LIMIT 12"
        ).fetchall()
    out["ai"] = (
        {"provider": settings().ai_provider, "mode": settings().ai_mode, "model": settings().ai_model}
        if settings().ai_provider != "none"
        else None
    )
    return out


if settings().static_dir.is_dir():
    app.mount("/assets", StaticFiles(directory=settings().static_dir / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def web(path: str) -> Response:
        if path.startswith("api/"):
            return JSONResponse({"detail": "Not found."}, 404)
        root = settings().static_dir.resolve()
        file = (root / path).resolve()  # an absolute or "../" path resolves outside the root and is refused
        known = file.is_relative_to(root) and file.is_file()
        return FileResponse(file if known else root / "index.html")
