"""Database engine + session (SQLModel over SQLAlchemy 2.0).

SQLite for local single-user dev (``FLYBASE_DB_URL=sqlite:///...``); swap the URL
for Postgres in a multi-user deployment. ``init_db`` is the dev/test convenience
that creates all tables directly; production schema changes go through the
Alembic migrations under ``migrations/``.
"""

from __future__ import annotations

from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy.engine import Engine
from sqlmodel import Session, SQLModel, create_engine

from .config import Settings, load_settings

# Import registers all tables on SQLModel.metadata (needed by create_all/Alembic).
from .models import db_models  # noqa: F401


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    settings: Settings = load_settings()
    connect_args = {"check_same_thread": False} if settings.db_url.startswith("sqlite") else {}
    return create_engine(settings.db_url, echo=False, connect_args=connect_args)


def init_db(engine: Engine | None = None) -> None:
    """Create all tables (dev/test). Idempotent."""
    SQLModel.metadata.create_all(engine or get_engine())


def get_session() -> Iterator[Session]:
    """FastAPI dependency: yield a session bound to the shared engine."""
    with Session(get_engine()) as session:
        yield session
