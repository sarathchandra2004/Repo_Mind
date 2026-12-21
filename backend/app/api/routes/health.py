from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.database import get_db

router = APIRouter(tags=["health"])


@router.get("/health")
def health() -> dict:
    """Liveness check: the process is up. Does not touch the database."""
    return {"status": "ok"}


@router.get("/health/ready")
def health_ready(db: Session = Depends(get_db)) -> dict:
    """Readiness check: the process is up *and* can reach PostgreSQL."""
    db.execute(text("SELECT 1"))
    return {"status": "ok", "database": "ok"}
