from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from .database import init_db
from .api import router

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


# File-serving route lives under /api in the router
app.include_router(router, prefix="/api")
