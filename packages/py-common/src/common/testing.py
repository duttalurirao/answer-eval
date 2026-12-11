"""Shared pytest fixtures for database integration tests (loaded via root conftest.py).

A fresh database `answer_eval_test` is created and migrated once per test run,
using the owner credentials from .env. If Postgres is not reachable, the
database tests are skipped (unit tests still run).
"""

import os
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.exc import OperationalError

from common.db.admin import ensure_app_role
from common.settings import Settings

REPO_ROOT = Path(__file__).resolve().parents[4]
TEST_DB = "answer_eval_test"


def _alembic_config(url: str) -> Config:
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "data" / "migrations"))
    cfg.attributes["database_url"] = url
    return cfg


@pytest.fixture(scope="session")
def db_settings() -> Iterator[Settings]:
    settings = Settings(postgres_db=TEST_DB)
    admin = create_engine(settings.admin_url_for("postgres"), isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            conn.execute(text(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)"))
            conn.execute(text(f"CREATE DATABASE {TEST_DB}"))
    except OperationalError:
        if os.environ.get("CI"):
            raise  # in CI a missing database is a failure, never a silent skip
        pytest.skip("Postgres is not reachable; run `make up` to enable database tests")
    finally:
        admin.dispose()

    ensure_app_role(settings)
    command.upgrade(_alembic_config(settings.migration_database_url), "head")
    yield settings


@pytest.fixture
def use_test_database(db_settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Point get_settings() and the async engine at the migrated test database."""
    from common.db.session import reset_engine
    from common.settings import get_settings

    monkeypatch.setenv("POSTGRES_DB", TEST_DB)
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("AUTH_MODE", "dev")
    monkeypatch.setenv("LLM_MODE", "fake")
    get_settings.cache_clear()
    reset_engine()
    yield
    get_settings.cache_clear()
    reset_engine()


@pytest.fixture(scope="session")
def alembic_cfg(db_settings: Settings) -> Config:
    return _alembic_config(db_settings.migration_database_url)


@pytest.fixture(scope="session")
def owner_engine(db_settings: Settings) -> Iterator[Engine]:
    """Table owner (a superuser locally and in CI): bypasses RLS, used to set up data."""
    engine = create_engine(db_settings.migration_database_url)
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def app_engine(db_settings: Settings) -> Iterator[Engine]:
    """The app role: RLS always applies."""
    url = db_settings._url("psycopg", db_settings.app_db_user, db_settings.app_db_password)
    engine = create_engine(url)
    yield engine
    engine.dispose()


def as_tenant(conn: Connection, tenant_id: uuid.UUID) -> None:
    conn.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(tenant_id)})


def insert(conn: Connection, table: str, **values: Any) -> uuid.UUID:
    cols = ", ".join(values)
    params = ", ".join(f":{k}" for k in values)
    row = conn.execute(
        text(f"INSERT INTO {table} ({cols}) VALUES ({params}) RETURNING id"), values
    ).scalar_one()
    assert isinstance(row, uuid.UUID)
    return row


@dataclass
class Tenant:
    """A minimal tenant graph: one of everything needed to record a mark."""

    org: uuid.UUID
    institution: uuid.UUID
    teacher: uuid.UUID
    student: uuid.UUID
    subject: uuid.UUID
    exam: uuid.UUID
    question: uuid.UUID
    script: uuid.UUID


def grant(
    conn: Connection,
    t: Tenant,
    role: str,
    scope_type: str = "institution",
    scope_id: uuid.UUID | None = None,
) -> uuid.UUID:
    """Create an active user holding `role` and return the user id."""
    user = insert(
        conn,
        "users",
        tenant_id=t.org,
        email=f"{role}-{uuid.uuid4().hex[:8]}@example.org",
        full_name=role.replace("_", " ").title(),
        status="active",
    )
    insert(
        conn,
        "role_assignments",
        tenant_id=t.org,
        user_id=user,
        role=role,
        scope_type=scope_type,
        scope_id=scope_id or (t.institution if scope_type == "institution" else t.org),
    )
    return user


def make_tenant(conn: Connection, name: str) -> Tenant:
    org = insert(conn, "organizations", name=name, kind="school_group")
    inst = insert(conn, "institutions", tenant_id=org, name=f"{name} School", kind="school")
    teacher = insert(
        conn,
        "users",
        tenant_id=org,
        email=f"teacher-{uuid.uuid4().hex[:8]}@example.org",
        full_name="Teacher",
    )
    student = insert(
        conn,
        "students",
        tenant_id=org,
        institution_id=inst,
        roll_number="R1",
        full_name="Student One",
    )
    subject = insert(
        conn, "subjects", tenant_id=org, institution_id=inst, code="SCI", name="Science"
    )
    exam = insert(
        conn,
        "exams",
        tenant_id=org,
        institution_id=inst,
        subject_id=subject,
        name="Unit test 1",
        kind="unit_test",
        max_marks=20,
    )
    question = insert(
        conn,
        "questions",
        tenant_id=org,
        exam_id=exam,
        label="1",
        position=1,
        max_marks=5,
        question_type="short_answer",
        difficulty_tier="easy",
    )
    script = insert(conn, "scripts", tenant_id=org, exam_id=exam, student_id=student)
    return Tenant(org, inst, teacher, student, subject, exam, question, script)


@pytest.fixture
def two_tenants(owner_engine: Engine) -> tuple[Tenant, Tenant]:
    with owner_engine.begin() as conn:
        a = make_tenant(conn, f"Tenant A {uuid.uuid4().hex[:6]}")
        b = make_tenant(conn, f"Tenant B {uuid.uuid4().hex[:6]}")
    return a, b
