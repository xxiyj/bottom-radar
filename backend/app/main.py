from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from .service import (
    asset_detail,
    bootstrap,
    configured_sources,
    get_refresh_status,
    list_assets,
    list_signals,
    refresh_all,
    source_health,
    start_auto_refresh_scheduler,
    start_background_refresh,
)


app = FastAPI(title="多资产低估与暴跌监控")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5174", "http://127.0.0.1:5174", "http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def on_startup() -> None:
    config = bootstrap()
    if not list_assets():
        refresh_all(config)
    elif not list_signals():
        refresh_all(config)
    start_auto_refresh_scheduler(config)


@app.get("/api/assets")
def api_assets():
    return {"assets": list_assets(), "health": source_health(), "configured_sources": configured_sources()}


@app.get("/api/signals")
def api_signals():
    return {"signals": list_signals()}


@app.get("/api/assets/{asset_id}")
def api_asset_detail(asset_id: str):
    detail = asset_detail(asset_id)
    if not detail:
        raise HTTPException(status_code=404, detail="Asset not found")
    return detail


@app.post("/api/refresh")
def api_refresh():
    return start_background_refresh()


@app.get("/api/refresh/status")
def api_refresh_status():
    return get_refresh_status()


@app.get("/api/health")
def api_health():
    return {"status": "ok", "sources": source_health(), "configured_sources": configured_sources()}
