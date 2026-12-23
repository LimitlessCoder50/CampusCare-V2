from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import Any, AsyncGenerator

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.config import FRONTEND_DIR, UPLOADS_DIR, settings
from backend.database import close_database, init_database
from backend.routers import admin, personnel, public
from backend.seed import seed_initial_data
from backend.services.events import admin_event_bus

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    init_database()
    seed_initial_data()
    admin_event_bus.bind_loop()
    try:
        yield
    finally:
        admin_event_bus.close_all()
        close_database()


class NoStaleAssetCacheMiddleware:
    """Pure ASGI middleware (zero SSE buffering overhead) preventing stale browser JS/CSS/HTML cache."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        is_asset = path.startswith("/assets/")

        async def send_wrapper(message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                is_html = any(
                    k.lower() == b"content-type" and v.lower().startswith(b"text/html")
                    for k, v in headers
                )
                if is_asset or is_html:
                    headers = [(k, v) for k, v in headers if k.lower() != b"cache-control"]
                    headers.append((b"cache-control", b"no-cache, must-revalidate"))
                    message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_wrapper)


app = FastAPI(
    title="CampusCare V2 — EVSU-OC MESO Work Request System",
    version="2.0.0",
    lifespan=lifespan,
)
app.add_middleware(NoStaleAssetCacheMiddleware)

# API Routers
app.include_router(public.router)
app.include_router(admin.router)
app.include_router(personnel.router)


@app.get("/health", tags=["System"])
def health_check() -> dict[str, Any]:
    return {
        "status": "ok",
        "app": "CampusCare V2",
        "env": settings.APP_ENV,
        "db_mode": "supabase_postgres" if settings.is_postgres else "local_sqlite_demo",
        "storage_mode": "supabase_storage" if settings.uses_supabase_storage else "local_uploads",
        "email_mode": settings.email_mode,
        "sms_mode": settings.sms_mode,
        "sms_sim_number": settings.SMS_SIM_NUMBER,
    }


# Static Frontend Assets & Local Fallback Photo Uploads
UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
(FRONTEND_DIR / "assets").mkdir(parents=True, exist_ok=True)

app.mount("/assets", StaticFiles(directory=str(FRONTEND_DIR / "assets")), name="assets")
app.mount("/uploads", StaticFiles(directory=str(UPLOADS_DIR)), name="uploads")


# Frontend Page Routes
@app.get("/", include_in_schema=False)
def serve_public_form() -> FileResponse:
    return FileResponse(FRONTEND_DIR / "index.html")


@app.get("/track", include_in_schema=False)
@app.get("/track.html", include_in_schema=False)
def serve_public_tracker() -> FileResponse:
    return FileResponse(FRONTEND_DIR / "track.html")


@app.get("/admin", include_in_schema=False)
@app.get("/admin/", include_in_schema=False)
@app.get("/admin.html", include_in_schema=False)
def serve_admin_dashboard() -> FileResponse:
    return FileResponse(FRONTEND_DIR / "admin.html")


@app.get("/admin/print-form.html", include_in_schema=False)
def serve_print_official_form() -> FileResponse:
    return FileResponse(FRONTEND_DIR / "print-form.html")


@app.get("/admin/print-summary.html", include_in_schema=False)
def serve_print_summary() -> FileResponse:
    return FileResponse(FRONTEND_DIR / "print-summary.html")


@app.get("/personnel", include_in_schema=False)
@app.get("/personnel/", include_in_schema=False)
@app.get("/personnel.html", include_in_schema=False)
def serve_personnel_portal() -> FileResponse:
    return FileResponse(FRONTEND_DIR / "personnel.html")


if __name__ == "__main__":
    uvicorn.run(
        "backend.main:app",
        host=settings.APP_HOST,
        port=settings.APP_PORT,
        reload=not settings.is_production,
        proxy_headers=True,
        forwarded_allow_ips="*",
    )
