from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse

from . import __version__, runs
from .api import router
from .config import get_settings
from .db import migrate

CSP = "default-src 'self'; img-src 'self' blob: data:; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"


@asynccontextmanager
async def lifespan(app: FastAPI):
    migrate()
    app.state.recovered = runs.recover()
    yield


def create_app() -> FastAPI:
    app = FastAPI(title="LEDGER API", version=__version__, lifespan=lifespan,
                  description="Reversible close rehearsal. All batches are simulated; nothing is written to a bank or ERP.")

    @app.exception_handler(HTTPException)
    async def http_error(_: Request, exc: HTTPException):
        d = exc.detail if isinstance(exc.detail, dict) else {"code": "error", "message": str(exc.detail)}
        return JSONResponse({"error": d}, status_code=exc.status_code)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError):
        items = [{"loc": ".".join(str(x) for x in e["loc"]), "msg": e["msg"]} for e in exc.errors()][:10]
        return JSONResponse({"error": {"code": "invalid_request", "message": "request did not match the contract", "fields": items}}, status_code=422)

    @app.middleware("http")
    async def headers(request: Request, call_next):
        resp = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        if request.url.path.startswith("/api"):
            resp.headers.setdefault("Cache-Control", "no-store")
        else:
            resp.headers.setdefault("Content-Security-Policy", CSP)
        return resp

    app.include_router(router)
    dist = Path(get_settings().frontend_dist)
    if not dist.is_absolute():
        dist = (Path(__file__).resolve().parent.parent / dist).resolve()

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str):
        if path.startswith("api/"):
            return JSONResponse({"error": {"code": "not_found", "message": "no such endpoint"}}, status_code=404)
        target = (dist / path).resolve()
        if path and dist in target.parents and target.is_file():
            return FileResponse(target)
        index = dist / "index.html"
        if index.is_file():
            return FileResponse(index, headers={"Cache-Control": "no-cache"})
        return JSONResponse({"error": {"code": "frontend_not_built", "message": "API is running; build the frontend with `npm run build` in frontend/"}}, status_code=404)

    return app


app = create_app()
