"""Database access for the API. Engine and tenant sessions live in common.db.session."""

from sqlalchemy import text

from common.db.session import get_engine, tenant_session

__all__ = ["database_is_reachable", "get_engine", "tenant_session"]


async def database_is_reachable() -> bool:
    """Return True if the app role can connect and run a trivial query."""
    try:
        async with get_engine().connect() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception:
        return False
    return True
