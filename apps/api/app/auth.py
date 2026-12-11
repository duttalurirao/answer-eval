"""Who is calling, for which tenant, with which roles.

Dev mode (AUTH_MODE=dev, local and test only): the caller sends
  X-Tenant-Id: <organization uuid>
  X-User-Id:   <user uuid>
Real sign-in (OIDC) will replace `resolve_identity` only; everything downstream
works from the same AuthContext.
"""

import uuid
from collections.abc import AsyncIterator, Set
from dataclasses import dataclass, field
from typing import Annotated

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from common.db.models import AcademicUnit, RoleAssignment, User
from common.db.session import tenant_session
from common.settings import get_settings


@dataclass(frozen=True)
class Identity:
    tenant_id: uuid.UUID
    user_id: uuid.UUID


@dataclass(frozen=True)
class RoleGrant:
    role: str
    scope_type: str  # organization | institution | unit
    scope_id: uuid.UUID
    institution_id: uuid.UUID | None  # resolved for unit scopes


@dataclass(frozen=True)
class AuthContext:
    tenant_id: uuid.UUID
    user_id: uuid.UUID
    grants: tuple[RoleGrant, ...] = field(default_factory=tuple)

    @property
    def roles(self) -> set[str]:
        return {g.role for g in self.grants}

    def can(self, roles: Set[str], institution_id: uuid.UUID | None = None) -> bool:
        """True if the user holds any of `roles` covering `institution_id`.

        Organization-scoped grants cover every institution. With no institution
        given, any grant of the role counts (used for listing endpoints).
        """
        for g in self.grants:
            if g.role not in roles:
                continue
            if g.scope_type == "organization" or institution_id is None:
                return True
            if g.institution_id == institution_id:
                return True
        return False


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=detail)


async def resolve_identity(
    x_tenant_id: Annotated[str | None, Header()] = None,
    x_user_id: Annotated[str | None, Header()] = None,
) -> Identity:
    if get_settings().auth_mode != "dev":
        raise _unauthorized("Sign-in is not configured yet")
    if not x_tenant_id or not x_user_id:
        raise _unauthorized("Missing X-Tenant-Id or X-User-Id header")
    try:
        return Identity(tenant_id=uuid.UUID(x_tenant_id), user_id=uuid.UUID(x_user_id))
    except ValueError:
        raise _unauthorized("X-Tenant-Id and X-User-Id must be UUIDs") from None


async def get_db(
    identity: Annotated[Identity, Depends(resolve_identity)],
) -> AsyncIterator[AsyncSession]:
    """One transaction per request, scoped to the caller's tenant by RLS."""
    async with tenant_session(identity.tenant_id) as session:
        yield session


DB = Annotated[AsyncSession, Depends(get_db)]


async def get_auth(identity: Annotated[Identity, Depends(resolve_identity)], db: DB) -> AuthContext:
    user = await db.scalar(select(User).where(User.id == identity.user_id, User.status == "active"))
    if user is None:  # unknown, disabled, or in another tenant (RLS hides it)
        raise _unauthorized("Unknown or inactive user for this tenant")

    rows = await db.execute(
        select(RoleAssignment, AcademicUnit.institution_id)
        .outerjoin(
            AcademicUnit,
            (RoleAssignment.scope_type == "unit") & (AcademicUnit.id == RoleAssignment.scope_id),
        )
        .where(RoleAssignment.user_id == user.id, RoleAssignment.revoked_at.is_(None))
    )
    grants = tuple(
        RoleGrant(
            role=ra.role,
            scope_type=ra.scope_type,
            scope_id=ra.scope_id,
            institution_id=ra.scope_id if ra.scope_type == "institution" else unit_inst,
        )
        for ra, unit_inst in rows.all()
    )
    return AuthContext(tenant_id=identity.tenant_id, user_id=user.id, grants=grants)


Auth = Annotated[AuthContext, Depends(get_auth)]


def require(auth: AuthContext, roles: Set[str], institution_id: uuid.UUID | None = None) -> None:
    """Raise 403 unless the caller holds one of `roles` for this institution."""
    if not auth.can(roles, institution_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Requires one of: {', '.join(sorted(roles))}",
        )
