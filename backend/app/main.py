"""
RepoPulse FastAPI application.

Entry point: app/main.py
Run locally: uvicorn app.main:app --reload  (from backend/ with .venv active)
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.auth.csrf import frontend_origin
from app.auth.routes import router as auth_router
from app.config import settings  # noqa: F401 -- imported to trigger fail-fast validation
from app.database.run_lifecycle import reconcile_interrupted_runs
from app.github.workspace import prepare_temp_root, sweep_orphaned_runs
from app.logging import configure_logging
from app.repositories.analysis_routes import router as analysis_router
from app.repositories.results_routes import router as results_router
from app.repositories.routes import router as repositories_router

configure_logging()


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    reconcile_interrupted_runs()
    temp_root = prepare_temp_root(settings.TEMP_CLONE_DIR)
    sweep_orphaned_runs(temp_root)
    yield


app = FastAPI(
    title="RepoPulse API",
    description="Software-engineering intelligence for public GitHub repositories.",
    version="0.1.0",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[frontend_origin(settings.FRONTEND_URL)],
    allow_credentials=True,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)
app.include_router(auth_router)
app.include_router(repositories_router)
app.include_router(analysis_router)
app.include_router(results_router)


@app.get("/health", tags=["ops"])
def health() -> dict[str, str]:
    """Liveness check. Returns 200 when the process is up."""
    return {"status": "ok"}
