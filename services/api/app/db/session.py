"""Database engine, session factory, and FastAPI request-scoped session dependency."""

from __future__ import annotations

from collections.abc import Generator
from functools import lru_cache
from typing import Any

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.engine import URL, make_url
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings


class DatabaseConfigurationError(RuntimeError):
    """Raised when a database operation is requested without valid DATABASE_URL configuration."""


def _is_sqlite_url(url: URL) -> bool:
    return url.get_backend_name() == "sqlite"


def create_db_engine(
    database_url: str,
    *,
    pool_size: int = 5,
    max_overflow: int = 10,
    pool_timeout: int = 30,
    pool_recycle: int = 1800,
    echo: bool = False,
) -> Engine:
    """Create a configured SQLAlchemy 2.x Engine for PostgreSQL or SQLite test runs."""
    parsed_url = make_url(database_url)
    kwargs: dict[str, Any] = {
        "echo": echo,
        "pool_pre_ping": True,
    }
    if _is_sqlite_url(parsed_url):
        # SQLite does not support PostgreSQL connection-pool size flags on SingletonThreadPool.
        kwargs["connect_args"] = {"check_same_thread": False}
    else:
        kwargs.update(
            {
                "pool_size": pool_size,
                "max_overflow": max_overflow,
                "pool_timeout": pool_timeout,
                "pool_recycle": pool_recycle,
            }
        )

    engine = create_engine(database_url, **kwargs)

    if _is_sqlite_url(parsed_url):
        # Enforce foreign-key constraints in SQLite to mirror PostgreSQL behavior during tests.
        @event.listens_for(engine, "connect")
        def _enable_sqlite_foreign_keys(dbapi_connection: Any, _connection_record: Any) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    return engine


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Build a session factory with explicit commit control and safe post-commit expiry."""
    return sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
        class_=Session,
    )


_active_engines: list[Engine] = []


@lru_cache
def _get_default_engine_and_factory(
    database_url: str,
    pool_size: int,
    max_overflow: int,
    pool_timeout: int,
    pool_recycle: int,
    echo: bool,
) -> tuple[Engine, sessionmaker[Session]]:
    engine = create_db_engine(
        database_url,
        pool_size=pool_size,
        max_overflow=max_overflow,
        pool_timeout=pool_timeout,
        pool_recycle=pool_recycle,
        echo=echo,
    )
    _active_engines.append(engine)
    return engine, create_session_factory(engine)


def get_engine(settings: Settings | None = None) -> Engine:
    """Return the cached default Engine for configured `DATABASE_URL`."""
    resolved = settings or get_settings()
    if not resolved.database_url:
        raise DatabaseConfigurationError(
            "DATABASE_URL is not configured. Set it in services/api/.env or environment."
        )
    engine, _ = _get_default_engine_and_factory(
        resolved.database_url,
        resolved.db_pool_size,
        resolved.db_max_overflow,
        resolved.db_pool_timeout,
        resolved.db_pool_recycle,
        resolved.db_echo,
    )
    return engine


def get_session_factory(settings: Settings | None = None) -> sessionmaker[Session]:
    """Return the cached session factory for configured `DATABASE_URL`."""
    resolved = settings or get_settings()
    if not resolved.database_url:
        raise DatabaseConfigurationError(
            "DATABASE_URL is not configured. Set it in services/api/.env or environment."
        )
    _, factory = _get_default_engine_and_factory(
        resolved.database_url,
        resolved.db_pool_size,
        resolved.db_max_overflow,
        resolved.db_pool_timeout,
        resolved.db_pool_recycle,
        resolved.db_echo,
    )
    return factory


def dispose_default_engine() -> None:
    """Dispose any cached default engine during application shutdown."""
    for engine in _active_engines:
        engine.dispose()
    _active_engines.clear()
    _get_default_engine_and_factory.cache_clear()


def get_db_session() -> Generator[Session, None, None]:
    """FastAPI dependency providing a request-scoped SQLAlchemy session."""
    factory = get_session_factory()
    session = factory()
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
