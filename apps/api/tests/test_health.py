import pytest
from httpx import ASGITransport, AsyncClient

from app import routers
from app.main import create_app


@pytest.fixture
def client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://test")


async def test_health_is_ok_without_dependencies(client: AsyncClient) -> None:
    response = await client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_ready_reports_database_down(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def unreachable() -> bool:
        return False

    monkeypatch.setattr(routers.health, "database_is_reachable", unreachable)
    response = await client.get("/ready")
    assert response.status_code == 503
    assert response.json() == {"status": "unavailable", "database": False}


async def test_ready_reports_database_up(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def reachable() -> bool:
        return True

    monkeypatch.setattr(routers.health, "database_is_reachable", reachable)
    response = await client.get("/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": True}
