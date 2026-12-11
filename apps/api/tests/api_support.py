"""Helpers shared by API tests."""

import uuid
from dataclasses import dataclass

from common.testing import Tenant


@dataclass
class School:
    t: Tenant
    coordinator: uuid.UUID
    rubric_owner: uuid.UUID
    governance: uuid.UUID
    scanner: uuid.UUID
    evaluator: uuid.UUID
    other: Tenant  # a second tenant that must stay invisible

    def as_(self, user: uuid.UUID, tenant: Tenant | None = None) -> dict[str, str]:
        return {"X-Tenant-Id": str((tenant or self.t).org), "X-User-Id": str(user)}


class RecordingStarter:
    """Stands in for Temporal: records which evaluations were started."""

    def __init__(self) -> None:
        self.started: list[tuple[str, str]] = []

    async def start(self, tenant_id: str, script_id: str) -> str:
        self.started.append((tenant_id, script_id))
        return f"evaluate-script-{script_id}"
