"""Rubrics: versioned marking schemes per question, approved by a named person."""

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import audit
from app.auth import DB, Auth, AuthContext, require
from app.roles import RUBRIC_APPROVER, RUBRIC_AUTHOR, STAFF
from app.routers.exams import not_found, unprocessable
from app.schemas import RubricCreate, RubricItemOut, RubricOut
from common.db.models import Exam, Question, Rubric, RubricItem

router = APIRouter(tags=["rubrics"])

# Rubrics can be approved until marking starts.
RUBRIC_EDITABLE_EXAM_STATUSES = ("draft", "setup", "ready")


async def load_question(
    db: AsyncSession, auth: AuthContext, question_id: uuid.UUID
) -> tuple[Question, Exam]:
    question = await db.get(Question, question_id)
    exam = await db.get(Exam, question.exam_id) if question else None
    if question is None or exam is None or not auth.can(STAFF, exam.institution_id):
        raise not_found("Question")
    return question, exam


async def rubric_out(db: AsyncSession, rubric: Rubric) -> RubricOut:
    items = await db.scalars(
        select(RubricItem).where(RubricItem.rubric_id == rubric.id).order_by(RubricItem.position)
    )
    return RubricOut(
        id=rubric.id,
        question_id=rubric.question_id,
        version=rubric.version,
        status=rubric.status,
        source=rubric.source,
        model_answer=rubric.model_answer,
        approved_by_user_id=rubric.approved_by_user_id,
        approved_at=rubric.approved_at,
        items=[RubricItemOut.model_validate(i) for i in items],
    )


@router.post("/questions/{question_id}/rubrics", status_code=status.HTTP_201_CREATED)
async def create_rubric(
    question_id: uuid.UUID, body: RubricCreate, auth: Auth, db: DB
) -> RubricOut:
    """Create a new draft version. Approve it separately."""
    question, exam = await load_question(db, auth, question_id)
    require(auth, RUBRIC_AUTHOR, exam.institution_id)

    latest = await db.scalar(
        select(func.max(Rubric.version)).where(Rubric.question_id == question.id)
    )
    rubric = Rubric(
        tenant_id=auth.tenant_id,
        question_id=question.id,
        version=(latest or 0) + 1,
        status="draft",
        source="teacher",
        model_answer=body.model_answer,
        created_by_user_id=auth.user_id,
    )
    db.add(rubric)
    await db.flush()
    for position, item in enumerate(body.items, start=1):
        db.add(
            RubricItem(
                tenant_id=auth.tenant_id,
                rubric_id=rubric.id,
                position=position,
                **item.model_dump(),
            )
        )
    await db.flush()
    await audit.record(db, auth, "rubric.created", "rubric", rubric.id, {"version": rubric.version})
    return await rubric_out(db, rubric)


@router.get("/questions/{question_id}/rubrics")
async def list_rubrics(question_id: uuid.UUID, auth: Auth, db: DB) -> list[RubricOut]:
    question, _ = await load_question(db, auth, question_id)
    rubrics = await db.scalars(
        select(Rubric).where(Rubric.question_id == question.id).order_by(Rubric.version)
    )
    return [await rubric_out(db, r) for r in rubrics]


@router.post("/rubrics/{rubric_id}/approve")
async def approve_rubric(rubric_id: uuid.UUID, auth: Auth, db: DB) -> RubricOut:
    rubric = await db.get(Rubric, rubric_id)
    if rubric is None:
        raise not_found("Rubric")
    question, exam = await load_question(db, auth, rubric.question_id)
    require(auth, RUBRIC_APPROVER, exam.institution_id)

    if rubric.status not in ("draft", "ai_draft"):
        raise HTTPException(status.HTTP_409_CONFLICT, f"Rubric is already '{rubric.status}'")
    if exam.status not in RUBRIC_EDITABLE_EXAM_STATUSES:
        raise HTTPException(
            status.HTTP_409_CONFLICT, f"Rubrics are locked once the exam is '{exam.status}'"
        )
    total = await db.scalar(
        select(func.coalesce(func.sum(RubricItem.marks), 0)).where(
            RubricItem.rubric_id == rubric.id
        )
    )
    if total != question.max_marks:
        raise unprocessable(
            f"Rubric items add up to {total}, but the question is worth {question.max_marks}"
        )

    # Retire the current approved version first: only one may be approved at a time.
    previous = await db.scalar(
        select(Rubric).where(Rubric.question_id == question.id, Rubric.status == "approved")
    )
    if previous is not None:
        previous.status = "superseded"
        await db.flush()

    rubric.status = "approved"
    rubric.approved_by_user_id = auth.user_id
    rubric.approved_at = datetime.now(UTC)
    await db.flush()
    await audit.record(
        db,
        auth,
        "rubric.approved",
        "rubric",
        rubric.id,
        {"version": rubric.version, "superseded": str(previous.id) if previous else None},
    )
    return await rubric_out(db, rubric)
