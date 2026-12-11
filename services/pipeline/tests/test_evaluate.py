"""End-to-end pipeline tests against the real database, with scripted models."""

import io
import json
from decimal import Decimal
from typing import Any

import pytest
from PIL import Image
from sqlalchemy import Engine, text

from common.storage import InMemoryStorage
from gateway import LLMRequest
from pipeline.evaluate import NotReadyError, evaluate_script, grade_question, transcribe_script
from pipeline.fakes import fake_grade
from pipeline_support import ROLL_NUMBER, STUDENT_NAME, Exam, build_exam, make_services


def rows(engine: Engine, sql: str, **params: Any) -> list[Any]:
    with engine.connect() as conn:
        return list(conn.execute(text(sql), params).all())


def marks_by_label(engine: Engine, exam: Exam) -> dict[str, tuple[Decimal, str]]:
    result = rows(
        engine,
        "SELECT q.label, m.marks, m.source FROM current_answer_marks m "
        "JOIN questions q ON q.id = m.question_id WHERE m.script_id = :s",
        s=exam.t.script,
    )
    return {label: (marks, source) for label, marks, source in result}


def reviews_by_label(engine: Engine, exam: Exam) -> dict[str | None, str]:
    result = rows(
        engine,
        "SELECT q.label, r.reason FROM review_tasks r "
        "LEFT JOIN questions q ON q.id = r.question_id WHERE r.script_id = :s",
        s=exam.t.script,
    )
    return {label: reason for label, reason in result}


async def test_happy_path(exam: Exam, storage: InMemoryStorage, owner_engine: Engine) -> None:
    svc, fake = make_services(storage)
    summary = await evaluate_script(svc, exam.t.org, exam.t.script)

    # Graders agree on 1 and 2 (auto-final); 3 is a diagram, so a teacher reviews it.
    assert marks_by_label(owner_engine, exam) == {
        "1": (Decimal("5.00"), "auto_final"),
        "2": (Decimal("5.00"), "auto_final"),
    }
    assert reviews_by_label(owner_engine, exam) == {"3": "diagram"}
    assert summary["status"] == "in_review"

    # 1 transcription + 2 graders x 3 questions, every one audited with its prompt.
    calls = rows(
        owner_engine,
        "SELECT agent, outcome, prompt_version, output_ref FROM model_calls WHERE tenant_id = :t",
        t=exam.t.org,
    )
    assert sorted(c.agent for c in calls) == ["grade"] * 6 + ["transcribe"]
    assert all(c.outcome == "success" and c.prompt_version == "v1" for c in calls)
    assert all(c.output_ref in storage.objects for c in calls)

    # Graders A and B used different aliases for each difficulty.
    aliases = sorted(r.alias for r in fake.requests if r.purpose == "grade")
    assert aliases == sorted(
        [
            "grader-a-easy",
            "grader-b-easy",
            "grader-a-medium",
            "grader-b-medium",
            "grader-a-hard",
            "grader-b-hard",
        ]
    )


async def test_no_student_identity_reaches_the_model(exam: Exam, storage: InMemoryStorage) -> None:
    svc, fake = make_services(storage)
    await evaluate_script(svc, exam.t.org, exam.t.script)
    for request in fake.requests:
        blob = request.system + request.text
        assert STUDENT_NAME not in blob and ROLL_NUMBER not in blob
        assert str(exam.t.student) not in blob
    # The page image sent was masked: the top band of page 1 is black.
    sent = next(r for r in fake.requests if r.purpose == "transcribe").images[0]
    image = Image.open(io.BytesIO(sent.data)).convert("L")
    assert image.getpixel((image.width // 2, 10)) < 10


async def test_steps_are_idempotent(
    exam: Exam, storage: InMemoryStorage, owner_engine: Engine
) -> None:
    svc, fake = make_services(storage)
    await evaluate_script(svc, exam.t.org, exam.t.script)
    calls_before = len(fake.requests)

    # A retried activity must not transcribe or grade again.
    assert await transcribe_script(svc, exam.t.org, exam.t.script) == 0
    for question in exam.questions.values():
        assert await grade_question(svc, exam.t.org, exam.t.script, question) == "skipped"
    assert len(fake.requests) == calls_before
    assert (
        rows(
            owner_engine, "SELECT count(*) FROM answer_marks WHERE script_id = :s", s=exam.t.script
        )[0][0]
        == 2
    )

    # A finished script cannot be started again.
    with pytest.raises(NotReadyError, match="in_review"):
        await evaluate_script(svc, exam.t.org, exam.t.script)


def half_marks(request: LLMRequest) -> str:
    return fake_grade(request, Decimal("0.5"))


def decided(marks: str, confidence: float = 0.9) -> Any:
    return lambda request: json.dumps(
        {"decision": "decided", "marks": marks, "confidence": confidence, "rationale": "r"}
    )


async def test_disagreement_goes_to_adjudicator(
    exam: Exam, storage: InMemoryStorage, owner_engine: Engine
) -> None:
    svc, _ = make_services(storage, grade_b=half_marks, adjudicate=decided("4"))
    await evaluate_script(svc, exam.t.org, exam.t.script)
    marks = marks_by_label(owner_engine, exam)
    assert marks["1"] == (Decimal("4.00"), "adjudicated")
    assert marks["2"] == (Decimal("4.00"), "adjudicated")
    roles = rows(
        owner_engine,
        "SELECT grader_role, count(*) FROM grade_attempts WHERE script_id = :s GROUP BY 1",
        s=exam.t.script,
    )
    assert dict(roles) == {"grader_a": 3, "grader_b": 3, "adjudicator": 2}


async def test_uncertain_adjudicator_sends_to_teacher(
    exam: Exam, storage: InMemoryStorage, owner_engine: Engine
) -> None:
    svc, _ = make_services(storage, grade_b=half_marks)  # default fake adjudicator is uncertain
    summary = await evaluate_script(svc, exam.t.org, exam.t.script)
    assert marks_by_label(owner_engine, exam) == {}
    assert reviews_by_label(owner_engine, exam) == {
        "1": "disagreement",
        "2": "disagreement",
        "3": "diagram",
    }
    assert summary["status"] == "in_review"


async def test_broken_grader_output_is_never_used(
    exam: Exam, storage: InMemoryStorage, owner_engine: Engine
) -> None:
    def over_marks(request: LLMRequest) -> str:
        data = json.loads(fake_grade(request))
        data["items"][0]["marks"] = "99"
        data["total_marks"] = str(sum(Decimal(i["marks"]) for i in data["items"]))
        return json.dumps(data)

    svc, _ = make_services(storage, grade_a=over_marks)
    await evaluate_script(svc, exam.t.org, exam.t.script)
    assert marks_by_label(owner_engine, exam) == {}
    assert reviews_by_label(owner_engine, exam)["1"] == "low_confidence"
    failed = rows(
        owner_engine,
        "SELECT count(*) FROM model_calls WHERE tenant_id = :t AND error_code = 'invalid_output'",
        t=exam.t.org,
    )
    assert failed[0][0] == 3


async def test_unsure_reading_goes_to_teacher(
    exam: Exam, storage: InMemoryStorage, owner_engine: Engine
) -> None:
    def blurry(request: LLMRequest) -> str:
        from pipeline.fakes import fake_transcribe

        data = json.loads(fake_transcribe(request))
        for answer in data["answers"]:
            answer["confidence"] = 0.6
        return json.dumps(data)

    svc, _ = make_services(storage, transcribe=blurry)
    await evaluate_script(svc, exam.t.org, exam.t.script)
    reviews = reviews_by_label(owner_engine, exam)
    assert reviews["1"] == "illegible" and reviews["2"] == "illegible"


async def test_exam_without_approved_rubrics_is_not_started(
    owner_engine: Engine, storage: InMemoryStorage, use_test_database: None
) -> None:
    with owner_engine.begin() as conn:
        exam = build_exam(conn, storage, rubrics=False)
    svc, fake = make_services(storage)
    with pytest.raises(NotReadyError, match="approved rubric"):
        await evaluate_script(svc, exam.t.org, exam.t.script)
    assert fake.requests == []  # no money spent
