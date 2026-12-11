"""The signed-in user's profile and roles."""

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select

from app.auth import DB, Auth
from app.schemas import MeOut, RoleOut
from common.db.models import User

router = APIRouter(tags=["me"])


@router.get("/me")
async def me(auth: Auth, db: DB) -> MeOut:
    user = await db.scalar(select(User).where(User.id == auth.user_id))
    if user is None:  # get_auth already checked; guards a race with deactivation
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Unknown user")
    return MeOut(
        user_id=user.id,
        tenant_id=auth.tenant_id,
        full_name=user.full_name,
        email=user.email,
        roles=[
            RoleOut(role=g.role, scope_type=g.scope_type, scope_id=g.scope_id) for g in auth.grants
        ],
    )
