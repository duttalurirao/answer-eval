"""Exams and their questions."""

import uuid

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import audit
from app.auth import DB, Auth, AuthContext, require
from app.roles import EXAM_SETUP, QUESTION_SETUP, STAFF
from app.schemas import ExamCreate, ExamOut, QuestionCreate, QuestionOut
from common.db.models import AcademicUnit, Exam, Institution, MarkingPolicy, Question, Subject

router = APIRouter(prefix="/exams", tags=["exams"])

EDITABLE_EXAM_STATUSES = ("draft", "setup")


def not_found(what: str) -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, f"{what} not found")


def unprocessable(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail)


async def load_exam(db: AsyncSession, auth: AuthContext, exam_id: uuid.UUID) -> Exam:
    """Fetch an exam the caller may see (RLS limits it to the tenant)."""
    exam = await db.get(Exam, exam_id)
    if exam is None or not auth.can(STAFF, exam.institution_id):
        raise not_found("Exam")
    return exam


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_exam(body: ExamCreate, auth: Auth, db: DB) -> ExamOut:
    require(auth, EXAM_SETUP, body.institution_id)

    if await db.get(Institution, body.institution_id) is None:
        raise unprocessable("institution_id does not exist")
    subject = await db.get(Subject, body.subject_id)
    if subject is None or subject.institution_id != body.institution_id:
        raise unprocessable("subject_id does not belong to this institution")
    if body.unit_id is not None:
        unit = await db.get(AcademicUnit, body.unit_id)
        if unit is None or unit.institution_id != body.institution_id:
            raise unprocessable("unit_id does not belong to this institution")
    if body.marking_policy_id is not None:
        policy = await db.get(MarkingPolicy, body.marking_policy_id)
        if policy is None or policy.status != "approved":
            raise unprocessable("marking_policy_id must be an approved policy")

    exam = Exam(
        tenant_id=auth.tenant_id,
        created_by_user_id=auth.user_id,
        **body.model_dump(),
    )
    db.add(exam)
    await db.flush()
    await db.refresh(exam)
    await audit.record(db, auth, "exam.created", "exam", exam.id, {"name": exam.name})
    return ExamOut.model_validate(exam)


@router.get("")
async def list_exams(auth: Auth, db: DB) -> list[ExamOut]:
    require(auth, STAFF)
    exams = (await db.scalars(select(Exam).order_by(Exam.created_at.desc()))).all()
    return [ExamOut.model_validate(e) for e in exams if auth.can(STAFF, e.institution_id)]


@router.get("/{exam_id}")
async def get_exam(exam_id: uuid.UUID, auth: Auth, db: DB) -> ExamOut:
    return ExamOut.model_validate(await load_exam(db, auth, exam_id))


@router.post("/{exam_id}/questions", status_code=status.HTTP_201_CREATED)
async def add_question(exam_id: uuid.UUID, body: QuestionCreate, auth: Auth, db: DB) -> QuestionOut:
    exam = await load_exam(db, auth, exam_id)
    require(auth, QUESTION_SETUP, exam.institution_id)
    if exam.status not in EDITABLE_EXAM_STATUSES:
        raise HTTPException(
            status.HTTP_409_CONFLICT, f"Questions cannot change once the exam is '{exam.status}'"
        )
    if body.max_marks > exam.max_marks:
        raise unprocessable("Question max_marks exceeds the exam's max_marks")
    if body.parent_question_id is not None:
        parent = await db.get(Question, body.parent_question_id)
        if parent is None or parent.exam_id != exam.id:
            raise unprocessable("parent_question_id must be a question in this exam")
    duplicate = await db.scalar(
        select(Question.id).where(Question.exam_id == exam.id, Question.label == body.label)
    )
    if duplicate is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Question '{body.label}' already exists")

    question = Question(tenant_id=auth.tenant_id, exam_id=exam.id, **body.model_dump())
    db.add(question)
    await db.flush()
    await audit.record(
        db, auth, "question.created", "question", question.id, {"exam_id": str(exam.id)}
    )
    return QuestionOut.model_validate(question)


@router.get("/{exam_id}/questions")
async def list_questions(exam_id: uuid.UUID, auth: Auth, db: DB) -> list[QuestionOut]:
    exam = await load_exam(db, auth, exam_id)
    questions = await db.scalars(
        select(Question).where(Question.exam_id == exam.id).order_by(Question.position)
    )
    return [QuestionOut.model_validate(q) for q in questions]
