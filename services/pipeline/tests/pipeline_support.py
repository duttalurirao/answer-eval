"""Pipeline test helpers: build a real exam in the test database and a scripted gateway."""

import hashlib
import io
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal

from PIL import Image
from sqlalchemy import Connection

from common.storage import InMemoryStorage
from common.testing import Tenant, insert, make_tenant
from gateway import FakeProvider, Gateway, LLMRequest
from pipeline.evaluate import Services
from pipeline.fakes import fake_adjudicate, fake_grade, fake_transcribe

STUDENT_NAME = "Student One"  # from common.testing.make_tenant
ROLL_NUMBER = "R1"


@dataclass
class Exam:
    t: Tenant
    questions: dict[str, uuid.UUID]
    pages: list[uuid.UUID] = field(default_factory=list)


def page_png() -> bytes:
    image = Image.new("RGB", (1000, 1400), "white")
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


def approved_rubric(conn: Connection, t: Tenant, question: uuid.UUID, marks: list[str]) -> None:
    rubric = insert(
        conn,
        "rubrics",
        tenant_id=t.org,
        question_id=question,
        version=1,
        status="approved",
        source="teacher",
        approved_by_user_id=t.teacher,
        approved_at="2026-12-11T10:00:00+05:30",
    )
    for position, m in enumerate(marks, start=1):
        insert(
            conn,
            "rubric_items",
            tenant_id=t.org,
            rubric_id=rubric,
            position=position,
            concept=f"Concept {position}",
            marks=Decimal(m),
        )


def build_exam(conn: Connection, storage: InMemoryStorage, *, rubrics: bool = True) -> Exam:
    t = make_tenant(conn, f"Pipeline {uuid.uuid4().hex[:6]}")
    # make_tenant gives question "1": 5 marks, short_answer, easy.
    q2 = insert(
        conn,
        "questions",
        tenant_id=t.org,
        exam_id=t.exam,
        label="2",
        position=2,
        prompt_text="Explain chlorophyll.",
        max_marks=5,
        question_type="long_answer",
        difficulty_tier="medium",
    )
    q3 = insert(
        conn,
        "questions",
        tenant_id=t.org,
        exam_id=t.exam,
        label="3",
        position=3,
        prompt_text="Draw a leaf.",
        max_marks=8,
        question_type="diagram",
        difficulty_tier="hard",
    )
    exam = Exam(t=t, questions={"1": t.question, "2": q2, "3": q3})
    if rubrics:
        approved_rubric(conn, t, t.question, ["2", "3"])
        approved_rubric(conn, t, q2, ["5"])
        approved_rubric(conn, t, q3, ["4", "4"])
    data = page_png()
    key = f"{t.org}/{t.exam}/{t.script}/p001.png"
    storage.objects[key] = (data, "image/png")
    exam.pages.append(
        insert(
            conn,
            "pages",
            tenant_id=t.org,
            script_id=t.script,
            page_number=1,
            storage_key=key,
            sha256=hashlib.sha256(data).hexdigest(),
        )
    )
    return exam


Responder = Callable[[LLMRequest], str]


def make_services(
    storage: InMemoryStorage,
    *,
    transcribe: Responder = fake_transcribe,
    grade_a: Responder = fake_grade,
    grade_b: Responder = fake_grade,
    adjudicate: Responder = fake_adjudicate,
) -> tuple[Services, FakeProvider]:
    def grade(request: LLMRequest) -> str:
        return (grade_a if request.alias.startswith("grader-a") else grade_b)(request)

    fake = FakeProvider({"transcribe": transcribe, "grade": grade, "adjudicate": adjudicate})
    return Services(gateway=Gateway("fake", {"fake": fake}), storage=storage), fake
