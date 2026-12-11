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
