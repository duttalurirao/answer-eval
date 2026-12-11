"""API tests: authentication, roles, tenant isolation, exams, questions, rubrics."""

import uuid
from typing import Any

from httpx import AsyncClient
from sqlalchemy import Engine, text

from api_support import School


def exam_body(s: School, **overrides: Any) -> dict[str, Any]:
    return {
        "institution_id": str(s.t.institution),
        "subject_id": str(s.t.subject),
        "name": "Unit Test 4",
        "kind": "unit_test",
        "max_marks": "25",
        **overrides,
    }


# --- Authentication ----------------------------------------------------------


async def test_requests_without_identity_are_rejected(client: AsyncClient) -> None:
    assert (await client.get("/me")).status_code == 401


async def test_unknown_user_is_rejected(client: AsyncClient, school: School) -> None:
    response = await client.get("/me", headers=school.as_(uuid.uuid4()))
    assert response.status_code == 401


async def test_user_cannot_claim_another_tenant(client: AsyncClient, school: School) -> None:
    # A real user id, presented with the other tenant's id: RLS hides the user.
    response = await client.get("/me", headers=school.as_(school.coordinator, school.other))
    assert response.status_code == 401


async def test_me_returns_roles(client: AsyncClient, school: School) -> None:
    response = await client.get("/me", headers=school.as_(school.coordinator))
    assert response.status_code == 200
    assert [r["role"] for r in response.json()["roles"]] == ["exam_coordinator"]


# --- Exams -----------------------------------------------------------------


async def test_coordinator_creates_exam(client: AsyncClient, school: School) -> None:
    response = await client.post(
        "/exams", json=exam_body(school), headers=school.as_(school.coordinator)
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["status"] == "draft"
    assert body["max_marks"] == "25.00"


async def test_evaluator_cannot_create_exam(client: AsyncClient, school: School) -> None:
    response = await client.post(
        "/exams", json=exam_body(school), headers=school.as_(school.evaluator)
    )
    assert response.status_code == 403


async def test_exam_rejects_subject_from_elsewhere(client: AsyncClient, school: School) -> None:
    body = exam_body(school, subject_id=str(school.other.subject))
    response = await client.post("/exams", json=body, headers=school.as_(school.coordinator))
    assert response.status_code == 422


async def test_exam_list_and_get_stay_inside_tenant(client: AsyncClient, school: School) -> None:
    headers = school.as_(school.coordinator)
    listed = {e["id"] for e in (await client.get("/exams", headers=headers)).json()}
    assert str(school.t.exam) in listed
    assert str(school.other.exam) not in listed
    other = await client.get(f"/exams/{school.other.exam}", headers=headers)
    assert other.status_code == 404


# --- Questions -----------------------------------------------------------------


def question_body(**overrides: Any) -> dict[str, Any]:
    return {
        "label": "2",
        "position": 2,
        "max_marks": "5",
        "question_type": "long_answer",
        "difficulty_tier": "medium",
        **overrides,
    }


async def test_question_rules(client: AsyncClient, school: School, owner_engine: Engine) -> None:
    url = f"/exams/{school.t.exam}/questions"
    headers = school.as_(school.coordinator)

    assert (await client.post(url, json=question_body(), headers=headers)).status_code == 201
    duplicate = await client.post(url, json=question_body(), headers=headers)
    assert duplicate.status_code == 409
    too_big = await client.post(url, json=question_body(label="3", max_marks="50"), headers=headers)
    assert too_big.status_code == 422

    with owner_engine.begin() as conn:
        conn.execute(
            text("UPDATE exams SET status = 'evaluating' WHERE id = :id"), {"id": school.t.exam}
        )
    locked = await client.post(url, json=question_body(label="4"), headers=headers)
    assert locked.status_code == 409

    listed = (await client.get(url, headers=headers)).json()
    assert [q["label"] for q in listed] == ["1", "2"]


# --- Rubrics ---------------------------------------------------------------------


def rubric_body(*marks: str) -> dict[str, Any]:
    return {"items": [{"concept": f"Point {i}", "marks": m} for i, m in enumerate(marks, 1)]}


async def test_rubric_versioning_and_approval(
    client: AsyncClient, school: School, owner_engine: Engine
) -> None:
    url = f"/questions/{school.t.question}/rubrics"  # question is worth 5 marks
    author = school.as_(school.rubric_owner)

    wrong = (await client.post(url, json=rubric_body("1", "1"), headers=author)).json()
    assert wrong["version"] == 1 and wrong["status"] == "draft"
    rejected = await client.post(f"/rubrics/{wrong['id']}/approve", headers=author)
    assert rejected.status_code == 422
    assert "add up to 2" in rejected.json()["detail"]

    v2 = (await client.post(url, json=rubric_body("2", "3"), headers=author)).json()
    assert v2["version"] == 2
    approved = await client.post(f"/rubrics/{v2['id']}/approve", headers=author)
    assert approved.status_code == 200
    assert approved.json()["approved_by_user_id"] == str(school.rubric_owner)

    # The governance lead (organization-wide) approves v3; v2 is retired.
    v3 = (await client.post(url, json=rubric_body("1", "4"), headers=author)).json()
    by_governance = await client.post(
        f"/rubrics/{v3['id']}/approve", headers=school.as_(school.governance)
    )
    assert by_governance.status_code == 200

    statuses = {r["version"]: r["status"] for r in (await client.get(url, headers=author)).json()}
    assert statuses == {1: "draft", 2: "superseded", 3: "approved"}

    again = await client.post(f"/rubrics/{v3['id']}/approve", headers=author)
    assert again.status_code == 409

    with owner_engine.connect() as conn:
        actions = (
            conn.execute(
                text("SELECT action FROM audit_events WHERE tenant_id = :t ORDER BY id"),
                {"t": school.t.org},
            )
            .scalars()
            .all()
        )
    assert actions.count("rubric.approved") == 2
    assert actions.count("rubric.created") == 3


async def test_evaluator_cannot_write_rubrics(client: AsyncClient, school: School) -> None:
    url = f"/questions/{school.t.question}/rubrics"
    response = await client.post(url, json=rubric_body("5"), headers=school.as_(school.evaluator))
    assert response.status_code == 403
