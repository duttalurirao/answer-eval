"""Tenant-scoped database sessions.

Every query the API or pipeline runs goes through `tenant_session`, which sets
`app.tenant_id` for the transaction. Row-level security policies read that
setting, so a session can only see and write its own tenant's rows. If the
setting is missing, policies match nothing: forgetting it fails closed.
"""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import lru_cache

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from common.settings import get_settings


@lru_cache
def get_engine() -> AsyncEngine:
    """Async engine for the app role, created once per process."""
    settings = get_settings()
    if settings.app_env == "test":
        # Tests run each case on a fresh event loop; pooled asyncpg connections
        # cannot move between loops.
        return create_async_engine(settings.database_url, poolclass=NullPool)
    return create_async_engine(settings.database_url, pool_pre_ping=True)


def reset_engine() -> None:
    """Forget the cached engine (used by tests after changing settings)."""
    get_engine.cache_clear()
    _session_factory.cache_clear()


@lru_cache
def _session_factory() -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(get_engine(), expire_on_commit=False)


@asynccontextmanager
async def tenant_session(tenant_id: uuid.UUID) -> AsyncIterator[AsyncSession]:
    """Open a transaction scoped to one tenant. Commits on success, rolls back on error."""
    async with _session_factory()() as session, session.begin():
        # is_local=true: the setting ends with the transaction, so a pooled
        # connection never carries one tenant's id into another request.
        await session.execute(
            text("SELECT set_config('app.tenant_id', :tenant_id, true)"),
            {"tenant_id": str(tenant_id)},
        )
        yield session
