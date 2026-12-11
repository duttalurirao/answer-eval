"""Health endpoints used by Docker, Kubernetes and uptime monitors.

/health  - liveness: the process is running. Never touches dependencies.
/ready   - readiness: the process can serve traffic (database reachable).
"""

from fastapi import APIRouter, Response, status
from pydantic import BaseModel

from app.db import database_is_reachable

router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    status: str


class ReadyResponse(BaseModel):
    status: str
    database: bool


@router.get("/health")
async def health() -> HealthResponse:
    return HealthResponse(status="ok")


@router.get("/ready")
async def ready(response: Response) -> ReadyResponse:
    db_ok = await database_is_reachable()
    if not db_ok:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return ReadyResponse(status="ok" if db_ok else "unavailable", database=db_ok)
