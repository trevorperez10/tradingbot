"""Read-only web dashboard server: JSON under /api, the built frontend (web/dist) everywhere else.

    .venv/bin/uvicorn webapi.app:app --host 127.0.0.1 --port 8502

Only GET routes exist, every database is opened read-only (webapi.data.connect), and nothing here imports the order
code's write paths. Bind to 127.0.0.1 and view it through the SSH tunnel, like the Streamlit dashboard.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from webapi import data, hedged, research

DIST = Path(__file__).resolve().parents[1] / "web" / "dist"
CACHE_S = 15.0

app = FastAPI(title="Tradingbot dashboard API", docs_url=None, redoc_url=None, openapi_url=None)
_cache: dict[str, tuple[float, dict]] = {}
_lock = threading.Lock()


def cached(key: str, fn, ttl: float = CACHE_S):
    with _lock:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
    val = fn()
    with _lock:
        _cache[key] = (time.time(), val)
    return val


@app.get("/api/overview")
def overview(range: str = Query("30d", pattern="^(today|7d|30d|90d|all)$")) -> JSONResponse:
    try:
        body = cached(f"overview:{range}", lambda: data.overview(data.Paths.from_env(), range))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return JSONResponse(body, headers={"Cache-Control": "no-store"})


@app.get("/api/research/experiments")
def research_experiments() -> JSONResponse:
    body = cached("research:experiments", lambda: research.research_experiments(data.Paths.from_env(), time.time()))
    return JSONResponse(body, headers={"Cache-Control": "no-store"})


@app.get("/api/research/maker")
def research_maker() -> JSONResponse:
    body = cached("research:maker", lambda: research.research_maker(data.Paths.from_env(), time.time()),
                  ttl=300.0)   # the sims rescore hourly; this read takes a few seconds
    return JSONResponse(body, headers={"Cache-Control": "no-store"})


@app.get("/api/hedged")
def hedged_shadow() -> JSONResponse:
    body = cached("hedged", lambda: hedged.page(data.Paths.from_env(), time.time()))
    return JSONResponse(body, headers={"Cache-Control": "no-store"})


@app.get("/api/research/pmus_paper_hold")
def research_paper_hold() -> JSONResponse:
    body = cached("research:pmus_paper_hold", lambda: research.research_paper_hold(data.Paths.from_env(), time.time()))
    if body is None:
        raise HTTPException(404, "no paper account in the configured database")
    return JSONResponse(body, headers={"Cache-Control": "no-store"})


@app.get("/api/health")
def health() -> dict:
    """This API process answers. Says nothing about the trading system: that is `health` in /api/overview."""
    return {"api": "ok", "ts": time.time(), "scope": "api_process_only", "system_health": "/api/overview -> health"}


if (DIST / "assets").exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")


@app.get("/{path:path}", include_in_schema=False)
def spa(path: str):
    if path.startswith("api/"):
        raise HTTPException(404)
    f = DIST / path
    if path and f.is_file() and DIST in f.resolve().parents:
        return FileResponse(f)
    index = DIST / "index.html"
    if not index.exists():
        return JSONResponse({"error": "frontend not built: run `npm run build` in web/"}, status_code=503)
    return FileResponse(index)
