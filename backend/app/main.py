from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import analysis, analysis_jobs, health, repositories, semantic
from app.core.config import get_settings
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging

configure_logging()

app = FastAPI(
    title="RepoMind API",
    version="0.1.0",
    description="Phase 1: repository ingestion. Semantic analysis, the "
    "knowledge graph, and Q&A are not implemented yet.",
)

_settings = get_settings()

app.add_middleware(
    CORSMiddleware,
    allow_origins=list(_settings.cors_allow_origins),
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

register_exception_handlers(app)

app.include_router(health.router)
app.include_router(repositories.router)
app.include_router(analysis_jobs.router)
app.include_router(analysis.router)
app.include_router(semantic.router)
