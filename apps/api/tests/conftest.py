"""API test fixtures: the real app against the migrated test database,
with in-memory object storage."""

import uuid
from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import Engine

from api_support import RecordingStarter, School
from app.evaluation import get_workflow_starter
from app.main import create_app
from common.storage import InMemoryStorage, get_scripts_storage
from common.testing import grant, make_tenant


@pytest.fixture
def storage() -> InMemoryStorage:
    return InMemoryStorage()


@pytest.fixture
def starter() -> RecordingStarter:
    return RecordingStarter()


@pytest.fixture
async def client(
    use_test_database: None, storage: InMemoryStorage, starter: RecordingStarter
) -> AsyncIterator[AsyncClient]:
    app = create_app()
    app.dependency_overrides[get_scripts_storage] = lambda: storage
    app.dependency_overrides[get_workflow_starter] = lambda: starter
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


@pytest.fixture
def school(owner_engine: Engine) -> School:
    with owner_engine.begin() as conn:
        t = make_tenant(conn, f"School {uuid.uuid4().hex[:6]}")
        other = make_tenant(conn, f"Other {uuid.uuid4().hex[:6]}")
        return School(
            t=t,
            coordinator=grant(conn, t, "exam_coordinator"),
            rubric_owner=grant(conn, t, "rubric_owner"),
            governance=grant(conn, t, "governance_lead", scope_type="organization"),
            scanner=grant(conn, t, "scanning_operator"),
            evaluator=grant(conn, t, "evaluator"),
            other=other,
        )
