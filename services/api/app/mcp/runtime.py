"""Shared runtime helpers for MCP server auth and tool execution."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from app.api.dependencies import get_current_time
from app.core.config import Settings
from app.db.session import get_db_session, get_session_factory

SessionOverridesProvider = Callable[[], dict[Any, Callable[..., Any]]]


@contextmanager
def open_request_session(
    settings: Settings,
    dependency_overrides_provider: SessionOverridesProvider | None,
) -> Iterator[Session]:
    """Open a DB session reusing FastAPI's ``get_db_session`` override when present."""
    overrides = dependency_overrides_provider() if dependency_overrides_provider else {}
    override = overrides.get(get_db_session)
    if override is not None:
        generator = override()
        try:
            session = next(generator)
        except StopIteration as exc:
            raise RuntimeError("Database session dependency override yielded no session.") from exc
        try:
            yield session
        except BaseException as exc:
            with suppress(StopIteration):
                generator.throw(exc)
            raise
        else:
            with suppress(StopIteration):
                next(generator)
        return

    session = get_session_factory(settings)()
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def resolve_current_time(
    dependency_overrides_provider: SessionOverridesProvider | None,
) -> datetime:
    """Resolve current UTC time, honoring FastAPI's ``get_current_time`` override in tests."""
    overrides = dependency_overrides_provider() if dependency_overrides_provider else {}
    clock = overrides.get(get_current_time, get_current_time)
    return clock()  # type: ignore[no-any-return]
