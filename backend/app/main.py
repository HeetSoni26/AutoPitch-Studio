from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse

from .database import init_db
from .api import router

# Path to the web UI folder (two levels up from this file: backend/app/ → backend/ → root/ → apps/web/)
_WEB_DIR = Path(__file__).parent.parent.parent / "apps" / "web"

app = FastAPI(
    title="AutoPitch Studio API",
    version="1.0.0",
    description="Open-source AI pitch deck & promo video generator — 100% free stack.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def on_startup() -> None:
    init_db()


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "version": "1.0.0"}


# API routes
app.include_router(router, prefix="/api")

# Serve the frontend UI from /  — must come AFTER the API routes
if _WEB_DIR.exists():
    # Serve static assets (app.js, styles.css, etc.)
    app.mount("/static", StaticFiles(directory=str(_WEB_DIR)), name="static")

    @app.get("/")
    def serve_ui() -> FileResponse:
        return FileResponse(str(_WEB_DIR / "index.html"))

    @app.get("/{full_path:path}")
    def serve_ui_fallback(full_path: str) -> FileResponse:
        """Catch-all so refreshing the page doesn't 404."""
        target = _WEB_DIR / full_path
        if target.exists() and target.is_file():
            return FileResponse(str(target))
        return FileResponse(str(_WEB_DIR / "index.html"))
