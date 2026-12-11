"""Write audit events in the same transaction as the change they describe."""

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import AuthContext
from common.db.models import AuditEvent


async def record(
    db: AsyncSession,
    auth: AuthContext,
    action: str,
    entity_type: str,
    entity_id: uuid.UUID | None,
    details: dict[str, Any] | None = None,
) -> None:
    """Never put student names or answer text in `details`."""
    db.add(
        AuditEvent(
            tenant_id=auth.tenant_id,
            actor_type="user",
            actor_id=str(auth.user_id),
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            details=details or {},
        )
    )
    await db.flush()
