"""API tests: scripts and page uploads."""

import hashlib

import pytest
from httpx import AsyncClient
from sqlalchemy import Engine, text

from api_support import RecordingStarter, School
from common.settings import get_settings
from common.storage import InMemoryStorage

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64


def page(data: bytes, name: str = "page.png") -> dict[str, tuple[str, bytes, str]]:
    return {"file": (name, data, "application/octet-stream")}


async def test_create_script_rules(
    client: AsyncClient, school: School, owner_engine: Engine
) -> None:
    with owner_engine.begin() as conn:
        student = conn.execute(
            text(
                "INSERT INTO students (tenant_id, institution_id, roll_number, full_name) "
                "VALUES (:t, :i, 'R2', 'Second Student') RETURNING id"
            ),
            {"t": school.t.org, "i": school.t.institution},
        ).scalar_one()
    url = f"/exams/{school.t.exam}/scripts"
    scanner = school.as_(school.scanner)

    created = await client.post(url, json={"student_id": str(student)}, headers=scanner)
    assert created.status_code == 201, created.text
    assert created.json()["status"] == "uploaded"

    duplicate = await client.post(url, json={"student_id": str(student)}, headers=scanner)
    assert duplicate.status_code == 409

    foreign = await client.post(
        url, json={"student_id": str(school.other.student)}, headers=scanner
    )
    assert foreign.status_code == 422

    evaluator = await client.post(
        url, json={"student_id": str(student)}, headers=school.as_(school.evaluator)
    )
    assert evaluator.status_code == 403


async def test_upload_pages(client: AsyncClient, school: School, storage: InMemoryStorage) -> None:
    url = f"/scripts/{school.t.script}/pages"
    scanner = school.as_(school.scanner)

    first = await client.post(url, files=page(PNG), headers=scanner)
    assert first.status_code == 201, first.text
    second = await client.post(url, files=page(JPEG, "p2.jpg"), headers=scanner)
    assert second.json()["page_number"] == 2

    stored = first.json()
    assert stored["sha256"] == hashlib.sha256(PNG).hexdigest()
    assert storage.objects[stored["storage_key"]] == (PNG, "image/png")
    assert stored["storage_key"].startswith(
        f"{school.t.org}/{school.t.exam}/{school.t.script}/p001-"
    )

    clash = await client.post(url, files=page(PNG), data={"page_number": "1"}, headers=scanner)
    assert clash.status_code == 409

    replaced = await client.post(
        url, files=page(JPEG), data={"page_number": "1", "replace": "true"}, headers=scanner
    )
    assert replaced.status_code == 201

    script = (await client.get(f"/scripts/{school.t.script}", headers=scanner)).json()
    by_status = sorted((p["page_number"], p["status"]) for p in script["pages"])
    assert by_status == [(1, "received"), (1, "replaced"), (2, "received")]


async def test_upload_rejects_non_images(client: AsyncClient, school: School) -> None:
    response = await client.post(
        f"/scripts/{school.t.script}/pages",
        files=page(b"%PDF-1.7 not an image", "scan.png"),  # the name lies; the bytes don't
        headers=school.as_(school.scanner),
    )
    assert response.status_code == 415


async def test_upload_rejects_oversized_pages(
    client: AsyncClient, school: School, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MAX_UPLOAD_BYTES", "32")
    get_settings.cache_clear()
    response = await client.post(
        f"/scripts/{school.t.script}/pages", files=page(PNG), headers=school.as_(school.scanner)
    )
    assert response.status_code == 413


async def test_upload_needs_intake_role(client: AsyncClient, school: School) -> None:
    response = await client.post(
        f"/scripts/{school.t.script}/pages", files=page(PNG), headers=school.as_(school.evaluator)
    )
    assert response.status_code == 403


async def test_cannot_upload_to_another_tenants_script(client: AsyncClient, school: School) -> None:
    response = await client.post(
        f"/scripts/{school.other.script}/pages", files=page(PNG), headers=school.as_(school.scanner)
    )
    assert response.status_code == 404


# --- Starting evaluation ---------------------------------------------------------


async def test_start_evaluation(
    client: AsyncClient, school: School, starter: RecordingStarter
) -> None:
    url = f"/scripts/{school.t.script}/evaluate"

    no_pages = await client.post(url, headers=school.as_(school.coordinator))
    assert no_pages.status_code == 409 and "pages" in no_pages.json()["detail"]

    await client.post(
        f"/scripts/{school.t.script}/pages", files=page(PNG), headers=school.as_(school.scanner)
    )
    scanner = await client.post(url, headers=school.as_(school.scanner))
    assert scanner.status_code == 403

    started = await client.post(url, headers=school.as_(school.coordinator))
    assert started.status_code == 202, started.text
    assert started.json()["workflow_id"] == f"evaluate-script-{school.t.script}"
    assert starter.started == [(str(school.t.org), str(school.t.script))]
