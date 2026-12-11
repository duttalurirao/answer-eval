"""Integration tests: the database itself enforces tenancy, append-only marks and
mark history. These rules must hold even if application code has a bug."""

import uuid

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from common.testing import Tenant, as_tenant, insert


def sqlstate(err: pytest.ExceptionInfo[DBAPIError]) -> str:
    return str(getattr(err.value.orig, "sqlstate", ""))


UNIQUE_VIOLATION = "23505"
FK_VIOLATION = "23503"
CHECK_VIOLATION = "23514"
RESTRICT_VIOLATION = "23001"
RLS_VIOLATION = "42501"  # also insufficient_privilege


def test_migrations_match_models(alembic_cfg: Config) -> None:
    command.check(alembic_cfg)  # raises if models and migrations have drifted


def test_migrations_downgrade_and_upgrade_cleanly(alembic_cfg: Config) -> None:
    command.downgrade(alembic_cfg, "base")
    command.upgrade(alembic_cfg, "head")


# --- Tenancy ---------------------------------------------------------------


def test_app_sees_only_its_own_tenant(
    app_engine: Engine, two_tenants: tuple[Tenant, Tenant]
) -> None:
    a, _ = two_tenants
    with app_engine.begin() as conn:
        as_tenant(conn, a.org)
        ids = set(conn.execute(text("SELECT id FROM institutions")).scalars())
        orgs = set(conn.execute(text("SELECT id FROM organizations")).scalars())
    assert ids == {a.institution}
    assert orgs == {a.org}


def test_app_sees_nothing_without_tenant(
    app_engine: Engine, two_tenants: tuple[Tenant, Tenant]
) -> None:
    with app_engine.begin() as conn:
        assert conn.execute(text("SELECT count(*) FROM institutions")).scalar_one() == 0
        assert conn.execute(text("SELECT count(*) FROM students")).scalar_one() == 0


def test_app_cannot_write_into_another_tenant(
    app_engine: Engine, two_tenants: tuple[Tenant, Tenant]
) -> None:
    a, b = two_tenants
    with pytest.raises(DBAPIError) as err, app_engine.begin() as conn:
        as_tenant(conn, a.org)
        insert(conn, "institutions", tenant_id=b.org, name="Sneaky", kind="school")
    assert sqlstate(err) == RLS_VIOLATION


def test_cross_tenant_reference_is_rejected(
    owner_engine: Engine, two_tenants: tuple[Tenant, Tenant]
) -> None:
    """FK checks bypass RLS, so composite (tenant_id, id) keys must block this."""
    a, b = two_tenants
    with pytest.raises(DBAPIError) as err, owner_engine.begin() as conn:
        insert(
            conn,
            "academic_units",
            tenant_id=b.org,
            institution_id=a.institution,  # belongs to tenant A
            kind="grade",
            name="Grade 8",
        )
    assert sqlstate(err) == FK_VIOLATION


# --- Marks: append-only history ----------------------------------------------


def first_mark(conn: object, t: Tenant, marks: float = 3.0) -> uuid.UUID:
    return insert(
        conn,  # type: ignore[arg-type]
        "answer_marks",
        tenant_id=t.org,
        script_id=t.script,
        question_id=t.question,
        marks=marks,
        source="teacher_entry",
        decided_by_user_id=t.teacher,
    )


def test_marks_cannot_be_updated_or_deleted(
    owner_engine: Engine, app_engine: Engine, two_tenants: tuple[Tenant, Tenant]
) -> None:
    a, _ = two_tenants
    with app_engine.begin() as conn:
        as_tenant(conn, a.org)
        mark = first_mark(conn, a)

    # The app role has no UPDATE/DELETE privilege on marks.
    with pytest.raises(DBAPIError) as err, app_engine.begin() as conn:
        as_tenant(conn, a.org)
        conn.execute(text("UPDATE answer_marks SET marks = 5 WHERE id = :id"), {"id": mark})
    assert sqlstate(err) == RLS_VIOLATION

    # Even the table owner is stopped by the trigger.
    for statement in (
        "UPDATE answer_marks SET marks = 5 WHERE id = :id",
        "DELETE FROM answer_marks WHERE id = :id",
    ):
        with pytest.raises(DBAPIError) as err, owner_engine.begin() as conn:
            conn.execute(text(statement), {"id": mark})
        assert sqlstate(err) == RESTRICT_VIOLATION


def test_mark_history_is_a_single_chain(
    app_engine: Engine, two_tenants: tuple[Tenant, Tenant]
) -> None:
    a, _ = two_tenants
    with app_engine.begin() as conn:
        as_tenant(conn, a.org)
        original = first_mark(conn, a, marks=3)

    # A second "first" mark for the same answer is rejected.
    with pytest.raises(DBAPIError) as err, app_engine.begin() as conn:
        as_tenant(conn, a.org)
        first_mark(conn, a, marks=4)
    assert sqlstate(err) == UNIQUE_VIOLATION

    # A change must supersede the current mark and give a reason.
    with app_engine.begin() as conn:
        as_tenant(conn, a.org)
        revised = insert(
            conn,
            "answer_marks",
            tenant_id=a.org,
            script_id=a.script,
            question_id=a.question,
            marks=4,
            source="re_evaluation",
            decided_by_user_id=a.teacher,
            supersedes_mark_id=original,
            reason_code="missed_step_credit",
        )

    # The same mark cannot be superseded twice (no forks in history).
    with pytest.raises(DBAPIError) as err, app_engine.begin() as conn:
        as_tenant(conn, a.org)
        insert(
            conn,
            "answer_marks",
            tenant_id=a.org,
            script_id=a.script,
            question_id=a.question,
            marks=2,
            source="human_review",
            decided_by_user_id=a.teacher,
            supersedes_mark_id=original,
            reason_code="other",
        )
    assert sqlstate(err) == UNIQUE_VIOLATION

    with app_engine.begin() as conn:
        as_tenant(conn, a.org)
        current = conn.execute(
            text(
                "SELECT id, marks FROM current_answer_marks "
                "WHERE script_id = :s AND question_id = :q"
            ),
            {"s": a.script, "q": a.question},
        ).all()
        history = conn.execute(text("SELECT count(*) FROM answer_marks")).scalar_one()
    assert [(row.id, float(row.marks)) for row in current] == [(revised, 4.0)]
    assert history == 2


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ({"source": "human_review"}, CHECK_VIOLATION),  # human mark without a person
        (
            {"source": "auto_final", "decided_by_user_id": None},
            CHECK_VIOLATION,
        ),  # AI mark, no attempt
        ({"source": "teacher_entry", "marks": -1}, CHECK_VIOLATION),
    ],
)
def test_mark_rules(
    app_engine: Engine,
    two_tenants: tuple[Tenant, Tenant],
    values: dict[str, object],
    expected: str,
) -> None:
    a, _ = two_tenants
    row: dict[str, object] = {
        "tenant_id": a.org,
        "script_id": a.script,
        "question_id": a.question,
        "marks": 3,
        "decided_by_user_id": a.teacher if values.get("source") != "human_review" else None,
        **values,
    }
    with pytest.raises(DBAPIError) as err, app_engine.begin() as conn:
        as_tenant(conn, a.org)
        insert(conn, "answer_marks", **row)
    assert sqlstate(err) == expected


# --- Rubrics ---------------------------------------------------------------------


def test_only_one_approved_rubric_per_question(
    app_engine: Engine, two_tenants: tuple[Tenant, Tenant]
) -> None:
    a, _ = two_tenants

    def approved_rubric(conn: object, version: int) -> uuid.UUID:
        return insert(
            conn,  # type: ignore[arg-type]
            "rubrics",
            tenant_id=a.org,
            question_id=a.question,
            version=version,
            status="approved",
            source="teacher",
            approved_by_user_id=a.teacher,
            approved_at="2026-12-11T10:00:00+05:30",
        )

    with app_engine.begin() as conn:
        as_tenant(conn, a.org)
        approved_rubric(conn, 1)
    with pytest.raises(DBAPIError) as err, app_engine.begin() as conn:
        as_tenant(conn, a.org)
        approved_rubric(conn, 2)
    assert sqlstate(err) == UNIQUE_VIOLATION


def test_approved_rubric_needs_an_approver(
    app_engine: Engine, two_tenants: tuple[Tenant, Tenant]
) -> None:
    a, _ = two_tenants
    with pytest.raises(DBAPIError) as err, app_engine.begin() as conn:
        as_tenant(conn, a.org)
        insert(
            conn,
            "rubrics",
            tenant_id=a.org,
            question_id=a.question,
            version=1,
            status="approved",
            source="ai_generated",
        )
    assert sqlstate(err) == CHECK_VIOLATION
