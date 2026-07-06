"""FastAPI entry point. Run with: uvicorn app.main:app --reload (from backend/)."""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .config import DB_PATH
from .db import init_db
from .export import router as export_router
from .scan import router as scan_router

app = FastAPI(title="Pokemon Card Scanner")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)

init_db()
app.include_router(scan_router)
app.include_router(export_router)


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok", "db": str(DB_PATH)}
