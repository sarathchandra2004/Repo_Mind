"""SQLAlchemy engine/session setup.

Synchronous SQLAlchemy (psycopg v3 driver) is used deliberately for Phase 1:
FastAPI runs sync route functions in a thread pool automatically, which is
sufficient at this phase's scale and avoids layering async SQLAlchemy +
async Alembic complexity on top of a project foundation that doesn't yet
need the throughput. See docs/TECH_STACK.md for the project's general
"simplest thing that correctly works" bias.
"""
from collections.abc import Generator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import get_settings

_settings = get_settings()

engine = create_engine(_settings.database_url, pool_pre_ping=True, future=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)


class Base(DeclarativeBase):
    pass


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
