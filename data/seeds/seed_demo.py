"""Load a demo tenant for local development. Safe to run more than once.

Creates: a school group, one CBSE school, grade 8 with section A, a user for each
role, three students (with consent), a Science subject, a marking policy, and a
unit test with three questions and approved rubrics.

All names are fictional. Run with: make seed
"""

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import Connection, create_engine, text

from common.settings import get_settings

ORG_NAME = "Demo Public School Group"
DOMAIN = "demo.answer-eval.local"


def insert(conn: Connection, table: str, **values: Any) -> Any:
    """Insert one row and return its id (a UUID; audit_events uses a bigint)."""
    cols = ", ".join(values)
    params = ", ".join(f":{k}" for k in values)
    return conn.execute(
        text(f"INSERT INTO {table} ({cols}) VALUES ({params}) RETURNING id"),  # noqa: S608
        values,
    ).scalar_one()


def seed(conn: Connection) -> None:
    # Set the tenant first so this also works when the owner is not a superuser
    # (managed cloud databases), because row-level security is forced on all tables.
    org = uuid.uuid4()
    conn.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(org)})
    insert(conn, "organizations", id=org, name=ORG_NAME, kind="school_group")
    t = {"tenant_id": org}

    school = insert(
        conn,
        "institutions",
        **t,
        name="Demo Public School",
        kind="school",
        board="CBSE",
        city="Hyderabad",
        state="Telangana",
    )
    grade8 = insert(
        conn, "academic_units", **t, institution_id=school, kind="grade", name="Grade 8"
    )
    section_a = insert(
        conn,
        "academic_units",
        **t,
        institution_id=school,
        parent_id=grade8,
        kind="section",
        name="8-A",
    )

    users: dict[str, uuid.UUID] = {}
    for role, name in [
        ("tenant_admin", "Office Admin"),
        ("management", "Principal Rao"),
        ("governance_lead", "Exam Controller"),
        ("exam_coordinator", "Exam Cell"),
        ("rubric_owner", "Science HoD"),
        ("evaluator", "Science Teacher"),
        ("hitl_approver", "Senior Teacher"),
        ("scanning_operator", "Scanning Desk"),
        ("auditor", "Board Inspector"),
    ]:
        uid = insert(
            conn,
            "users",
            **t,
            email=f"{role.replace('_', '.')}@{DOMAIN}",
            full_name=name,
            status="active",
        )
        users[role] = uid
        insert(
            conn,
            "role_assignments",
            **t,
            user_id=uid,
            role=role,
            scope_type="institution",
            scope_id=school,
        )

    students = []
    for n, name in enumerate(["Aarav K", "Diya M", "Ishaan P"], start=1):
        sid = insert(
            conn,
            "students",
            **t,
            institution_id=school,
            unit_id=section_a,
            roll_number=f"8A-{n:02d}",
            full_name=name,
        )
        students.append(sid)
        parent = insert(
            conn,
            "users",
            **t,
            email=f"parent{n}@{DOMAIN}",
            full_name=f"Parent of {name}",
            status="active",
        )
        insert(conn, "guardian_links", **t, student_id=sid, user_id=parent, relationship="guardian")
        insert(
            conn,
            "role_assignments",
            **t,
            user_id=parent,
            role="parent",
            scope_type="unit",
            scope_id=section_a,
        )
        insert(
            conn,
            "consents",
            **t,
            student_id=sid,
            purpose="evaluation",
            method="institution_record",
            granted_by_name=f"Parent of {name}",
        )

    science = insert(conn, "subjects", **t, institution_id=school, code="SCI8", name="Science")
    policy = insert(
        conn,
        "marking_policies",
        **t,
        institution_id=school,
        name="Default internal tests",
        version=1,
        status="approved",
        approved_by_user_id=users["governance_lead"],
        approved_at="2026-12-01T10:00:00+05:30",
        profile='{"strictness": "balanced", "step_marks": true, "benefit_of_doubt": "half_mark", '
        '"agreement_tolerance": {"up_to_5_marks": 0.5, "above_5_marks": 1.0}, '
        '"auto_release": false, "spelling_penalty": false}',
    )
    exam = insert(
        conn,
        "exams",
        **t,
        institution_id=school,
        subject_id=science,
        unit_id=grade8,
        marking_policy_id=policy,
        name="Unit Test 3: Plants",
        kind="unit_test",
        held_on="2026-12-05",
        max_marks=Decimal("15"),
        status="ready",
        created_by_user_id=users["exam_coordinator"],
    )

    questions = [
        (
            "1",
            "Define photosynthesis.",
            2,
            "short_answer",
            "easy",
            [
                ("Process by which green plants make food", 1),
                ("Uses sunlight, water and carbon dioxide; releases oxygen", 1),
            ],
        ),
        (
            "2",
            "Explain the role of chlorophyll in photosynthesis.",
            5,
            "long_answer",
            "medium",
            [
                ("Chlorophyll is the green pigment in chloroplasts", 1),
                ("It absorbs light energy (mainly red and blue light)", 2),
                ("Absorbed energy drives conversion of CO2 and water into glucose", 2),
            ],
        ),
        (
            "3",
            "Draw a labelled diagram of a leaf cross-section.",
            8,
            "diagram",
            "hard",
            [
                ("Upper and lower epidermis labelled", 2),
                ("Palisade and spongy mesophyll labelled", 2),
                ("Stomata and guard cells labelled", 2),
                ("Vascular bundle (xylem and phloem) labelled", 2),
            ],
        ),
    ]
    for pos, (label, prompt, marks, qtype, tier, items) in enumerate(questions, start=1):
        q = insert(
            conn,
            "questions",
            **t,
            exam_id=exam,
            label=label,
            position=pos,
            prompt_text=prompt,
            max_marks=Decimal(marks),
            question_type=qtype,
            difficulty_tier=tier,
        )
        rubric = insert(
            conn,
            "rubrics",
            **t,
            question_id=q,
            version=1,
            status="approved",
            source="teacher",
            created_by_user_id=users["rubric_owner"],
            approved_by_user_id=users["rubric_owner"],
            approved_at="2026-12-04T16:00:00+05:30",
        )
        for item_pos, (concept, item_marks) in enumerate(items, start=1):
            insert(
                conn,
                "rubric_items",
                **t,
                rubric_id=rubric,
                position=item_pos,
                concept=concept,
                marks=Decimal(item_marks),
            )

    for sid in students:
        insert(conn, "scripts", **t, exam_id=exam, student_id=sid, expected_page_count=4)

    insert(
        conn,
        "audit_events",
        **t,
        actor_type="system",
        actor_id="seed_demo",
        action="tenant.seeded",
        entity_type="organization",
        entity_id=org,
    )


def print_summary(conn: Connection, org_id: uuid.UUID) -> None:
    """Print the ids needed to call the API in dev mode (X-Tenant-Id / X-User-Id)."""
    conn.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(org_id)})
    print(f"\nX-Tenant-Id: {org_id}\n")
    print("X-User-Id by role:")
    rows = conn.execute(
        text(
            "SELECT ra.role, u.id FROM role_assignments ra JOIN users u ON u.id = ra.user_id "
            "WHERE ra.role <> 'parent' ORDER BY ra.role"
        )
    ).all()
    for role, user_id in rows:
        print(f"  {role:<18} {user_id}")
    exam = conn.execute(text("SELECT id, name FROM exams ORDER BY created_at LIMIT 1")).one()
    print(f"\nDemo exam: {exam.name}  {exam.id}")
    for script_id, roll in conn.execute(
        text(
            "SELECT s.id, st.roll_number FROM scripts s JOIN students st ON st.id = s.student_id "
            "ORDER BY st.roll_number"
        )
    ).all():
        print(f"  script for {roll}: {script_id}")


def main() -> None:
    engine = create_engine(get_settings().migration_database_url)
    with engine.begin() as conn:
        org_id = conn.execute(
            text("SELECT id FROM organizations WHERE name = :n"), {"n": ORG_NAME}
        ).scalar()
        if org_id:
            print(f"Demo tenant '{ORG_NAME}' already exists.")
        else:
            seed(conn)
            org_id = conn.execute(
                text("SELECT id FROM organizations WHERE name = :n"), {"n": ORG_NAME}
            ).scalar_one()
            print(f"Seeded '{ORG_NAME}'.")
        print_summary(conn, org_id)
    engine.dispose()


if __name__ == "__main__":
    main()
