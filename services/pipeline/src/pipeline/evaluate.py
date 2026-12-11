"""Pipeline steps over the database. Temporal activities and the CLI both call these.

Rules every step follows:
- Idempotent: re-running a step after a crash or retry never duplicates work.
- No database transaction is held open during a model call.
- Every model call is recorded in model_calls, successful or not.
- Nothing is silently dropped: anything uncertain becomes a review task.
- Only pseudonymised content reaches the gateway (see images.prepare_page).
"""

import asyncio
import json
import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Literal

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from common.db.models import (
    AnswerMark,
    AnswerRegion,
    AuditEvent,
    Exam,
    GradeAttempt,
    MarkingPolicy,
    ModelCall,
    Page,
    Question,
    ReviewTask,
    Rubric,
    RubricItem,
    Script,
    Transcription,
)
from common.db.session import tenant_session
from common.storage import ObjectStorage
from gateway import Gateway
from pipeline import agents
from pipeline.agents import AgentCall, AgentError
from pipeline.images import prepare_page
from pipeline.policy import Policy, load_policy
from pipeline.routing import decide, decide_after_adjudication, grader_aliases
from pipeline.schemas import GradeResult, QuestionIn, RubricItemIn

GradeOutcome = Literal["auto_final", "adjudicated", "review", "skipped"]
STARTABLE_SCRIPT_STATUSES = ("uploaded", "integrity_failed", "processing")


@dataclass
class Services:
    gateway: Gateway
    storage: ObjectStorage


class NotReadyError(Exception):
    """The exam or script cannot be evaluated yet (e.g. a rubric is not approved)."""


def found[T](row: T | None, what: str) -> T:
    """Rows we just read in the same tenant must exist; fail loudly if not."""
    if row is None:
        raise RuntimeError(f"{what} disappeared during evaluation")
    return row


# --- Shared helpers ---------------------------------------------------------------


async def record_call(
    svc: Services,
    db: AsyncSession,
    tenant_id: uuid.UUID,
    call: AgentCall,
    workflow_run_id: str | None,
) -> uuid.UUID:
    """Write the model_calls row; keep the raw model output in object storage."""
    call_id = uuid.uuid4()
    output_ref = None
    if call.raw_output is not None:
        output_ref = f"{tenant_id}/llm-outputs/{call_id}.json"
        await svc.storage.put(output_ref, call.raw_output.encode(), "application/json")
    spec = svc.gateway.spec_for(call.alias)
    r = call.response
    db.add(
        ModelCall(
            id=call_id,
            tenant_id=tenant_id,
            agent=call.agent,
            model_alias=call.alias,
            provider=r.provider if r else spec.provider,
            model_version=r.model if r else spec.model,
            prompt_template=call.prompt.name,
            prompt_version=call.prompt.version,
            prompt_hash=call.prompt.sha256,
            output_ref=output_ref,
            input_tokens=r.input_tokens if r else 0,
            output_tokens=r.output_tokens if r else 0,
            cached_input_tokens=r.cached_input_tokens if r else 0,
            cost_usd=r.cost_usd if r else Decimal(0),
            latency_ms=r.latency_ms if r else None,
            outcome=call.outcome,
            error_code=call.error_code,
            workflow_run_id=workflow_run_id,
        )
    )
    await db.flush()
    return call_id


def audit(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    action: str,
    entity: str,
    entity_id: uuid.UUID,
    **details: Any,
) -> None:
    db.add(
        AuditEvent(
            tenant_id=tenant_id,
            actor_type="agent",
            actor_id="pipeline",
            action=action,
            entity_type=entity,
            entity_id=entity_id,
            details=json.loads(json.dumps(details, default=str)),
        )
    )


async def open_review(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    script_id: uuid.UUID,
    question_id: uuid.UUID | None,
    reason: str,
) -> None:
    db.add(
        ReviewTask(tenant_id=tenant_id, script_id=script_id, question_id=question_id, reason=reason)
    )
    audit(
        db, tenant_id, "review.opened", "script", script_id, question_id=question_id, reason=reason
    )
    await db.flush()


async def exam_policy(db: AsyncSession, exam: Exam) -> Policy:
    profile = None
    if exam.marking_policy_id is not None:
        policy_row = await db.get(MarkingPolicy, exam.marking_policy_id)
        profile = policy_row.profile if policy_row else None
    return load_policy(profile)


async def gradable_questions(db: AsyncSession, exam_id: uuid.UUID) -> list[Question]:
    """Leaf questions only: a question with sub-questions is marked through its parts."""
    questions = (
        await db.scalars(
            select(Question).where(Question.exam_id == exam_id).order_by(Question.position)
        )
    ).all()
    parents = {q.parent_question_id for q in questions if q.parent_question_id}
    return [q for q in questions if q.id not in parents]


# --- Step 1: check and start -------------------------------------------------------


async def start_script(tenant_id: uuid.UUID, script_id: uuid.UUID) -> list[uuid.UUID]:
    """Check the script can be evaluated; mark it processing; return question ids to grade."""
    async with tenant_session(tenant_id) as db:
        script = await db.get(Script, script_id)
        if script is None:
            raise NotReadyError(f"Script {script_id} not found")
        if script.status not in STARTABLE_SCRIPT_STATUSES:
            raise NotReadyError(f"Script is '{script.status}'; it cannot be evaluated again")
        has_pages = await db.scalar(
            select(exists().where(Page.script_id == script.id, Page.status != "replaced"))
        )
        if not has_pages:
            raise NotReadyError("Script has no pages")
        questions = await gradable_questions(db, script.exam_id)
        missing = [
            q.label
            for q in questions
            if not await db.scalar(
                select(exists().where(Rubric.question_id == q.id, Rubric.status == "approved"))
            )
        ]
        if missing:
            raise NotReadyError(f"Questions without an approved rubric: {', '.join(missing)}")
        script.status = "processing"
        audit(db, tenant_id, "evaluation.started", "script", script.id)
        return [q.id for q in questions]


# --- Step 2: transcription ------------------------------------------------------------


async def transcribe_script(
    svc: Services, tenant_id: uuid.UUID, script_id: uuid.UUID, workflow_run_id: str | None = None
) -> int:
    """Transcribe every live page not yet transcribed. Returns pages processed."""
    async with tenant_session(tenant_id) as db:
        script = await db.get(Script, script_id)
        if script is None:
            raise NotReadyError(f"Script {script_id} not found")
        exam = found(await db.get(Exam, script.exam_id), "Exam")
        policy = await exam_policy(db, exam)
        questions = await gradable_questions(db, exam.id)
        labels = {q.label: (q.prompt_text or "") for q in questions}
        by_label = {q.label: q.id for q in questions}
        pages = (
            await db.scalars(
                select(Page)
                .where(Page.script_id == script_id, Page.status.in_(("received", "ok")))
                .where(~exists().where(AnswerRegion.page_id == Page.id))
                .order_by(Page.page_number)
            )
        ).all()
        todo = [(p.id, p.page_number, p.storage_key) for p in pages]

    for page_id, page_number, storage_key in todo:
        image = prepare_page(await svc.storage.get(storage_key), page_number, policy)
        try:
            result, call = await agents.transcribe_page(svc.gateway, image, labels)
        except AgentError as failure:
            async with tenant_session(tenant_id) as db:
                await record_call(svc, db, tenant_id, failure.call, workflow_run_id)
                await open_review(db, tenant_id, script_id, None, "illegible")
            continue

        async with tenant_session(tenant_id) as db:
            call_id = await record_call(svc, db, tenant_id, call, workflow_run_id)
            page = found(await db.get(Page, page_id), "Page")
            if not result.page_readable:
                page.status = "rescan_requested"
                audit(
                    db, tenant_id, "page.rescan_requested", "page", page_id, page_number=page_number
                )
                continue
            page.status = "ok"
            unknown = []
            for sequence, answer in enumerate(result.answers, start=1):
                question_id = by_label.get(answer.question_label)
                if question_id is None:
                    unknown.append(answer.question_label)
                region = AnswerRegion(
                    tenant_id=tenant_id,
                    script_id=script_id,
                    page_id=page_id,
                    question_id=question_id,
                    sequence=sequence,
                    bbox=answer.bbox.model_dump(),
                    is_struck_out=answer.struck_out,
                    mapped_by="model",
                )
                db.add(region)
                await db.flush()
                db.add(
                    Transcription(
                        tenant_id=tenant_id,
                        region_id=region.id,
                        model_call_id=call_id,
                        transcribed_text=answer.text,
                        confidence=Decimal(str(answer.confidence)).quantize(Decimal("0.001")),
                        illegible_spans=answer.illegible_spans,
                    )
                )
            audit(
                db,
                tenant_id,
                "page.transcribed",
                "page",
                page_id,
                answers=len(result.answers),
                unknown_labels=unknown,
            )
    return len(todo)


# --- Step 3: grading ----------------------------------------------------------------------


async def _load_answer(
    db: AsyncSession, script_id: uuid.UUID, question_id: uuid.UUID
) -> tuple[str, float] | None:
    """The answer text across regions (page order), and the lowest reading confidence."""
    rows = (
        await db.execute(
            select(Transcription.transcribed_text, Transcription.confidence)
            .join(AnswerRegion, AnswerRegion.id == Transcription.region_id)
            .join(Page, Page.id == AnswerRegion.page_id)
            .where(
                AnswerRegion.script_id == script_id,
                AnswerRegion.question_id == question_id,
                AnswerRegion.is_struck_out.is_(False),
                Page.status == "ok",
            )
            .order_by(Page.page_number, AnswerRegion.sequence)
        )
    ).all()
    if not rows:
        return None
    return "\n".join(r.transcribed_text for r in rows), float(min(r.confidence for r in rows))


async def _question_in(db: AsyncSession, question: Question) -> tuple[QuestionIn, uuid.UUID]:
    rubric = await db.scalar(
        select(Rubric).where(Rubric.question_id == question.id, Rubric.status == "approved")
    )
    if rubric is None:
        raise NotReadyError(f"Question {question.label} has no approved rubric")
    items = (
        await db.scalars(
            select(RubricItem)
            .where(RubricItem.rubric_id == rubric.id)
            .order_by(RubricItem.position)
        )
    ).all()
    return (
        QuestionIn(
            label=question.label,
            prompt_text=question.prompt_text,
            max_marks=question.max_marks,
            question_type=question.question_type,
            difficulty_tier=question.difficulty_tier,
            model_answer=rubric.model_answer,
            rubric=[
                RubricItemIn(
                    position=i.position,
                    concept=i.concept,
                    marks=i.marks,
                    acceptable_alternatives=i.acceptable_alternatives,
                    common_misconceptions=i.common_misconceptions,
                )
                for i in items
            ],
        ),
        rubric.id,
    )


def _attempt(
    tenant_id: uuid.UUID,
    script_id: uuid.UUID,
    question_id: uuid.UUID,
    rubric_id: uuid.UUID,
    call_id: uuid.UUID,
    role: str,
    marks: Decimal,
    confidence: float,
    items: list[dict[str, Any]],
    rationale: str,
) -> GradeAttempt:
    return GradeAttempt(
        tenant_id=tenant_id,
        script_id=script_id,
        question_id=question_id,
        rubric_id=rubric_id,
        model_call_id=call_id,
        grader_role=role,
        marks=marks,
        confidence=Decimal(str(confidence)).quantize(Decimal("0.001")),
        item_results=items,
        rationale=rationale,
    )


def _items(result: GradeResult) -> list[dict[str, Any]]:
    return [json.loads(i.model_dump_json()) for i in result.items]


async def grade_question(
    svc: Services,
    tenant_id: uuid.UUID,
    script_id: uuid.UUID,
    question_id: uuid.UUID,
    workflow_run_id: str | None = None,
) -> GradeOutcome:
    async with tenant_session(tenant_id) as db:
        already = await db.scalar(
            select(
                exists().where(
                    AnswerMark.script_id == script_id, AnswerMark.question_id == question_id
                )
                | exists().where(
                    ReviewTask.script_id == script_id,
                    ReviewTask.question_id == question_id,
                    ReviewTask.status.in_(("open", "in_progress")),
                )
            )
        )
        if already:
            return "skipped"
        question = found(await db.get(Question, question_id), "Question")
        script = found(await db.get(Script, script_id), "Script")
        exam = found(await db.get(Exam, script.exam_id), "Exam")
        policy = await exam_policy(db, exam)
        q_in, rubric_id = await _question_in(db, question)
        answer = await _load_answer(db, script_id, question_id)
        if answer is None:
            # Nothing found for this question: maybe unanswered, maybe missed. A teacher checks.
            await open_review(db, tenant_id, script_id, question_id, "illegible")
            return "review"
    answer_text, reading_confidence = answer

    aliases = grader_aliases(q_in)
    results = await asyncio.gather(
        agents.grade_answer(svc.gateway, aliases.a, q_in, answer_text),
        agents.grade_answer(svc.gateway, aliases.b, q_in, answer_text),
        return_exceptions=True,
    )

    async with tenant_session(tenant_id) as db:
        graded: dict[str, tuple[GradeResult, uuid.UUID]] = {}
        failed = False
        for role, outcome in zip(("grader_a", "grader_b"), results, strict=True):
            if isinstance(outcome, AgentError):
                await record_call(svc, db, tenant_id, outcome.call, workflow_run_id)
                failed = True
                continue
            if isinstance(outcome, BaseException):
                raise outcome
            result, call = outcome
            call_id = await record_call(svc, db, tenant_id, call, workflow_run_id)
            attempt = _attempt(
                tenant_id,
                script_id,
                question_id,
                rubric_id,
                call_id,
                role,
                result.total_marks,
                result.confidence,
                _items(result),
                result.rationale,
            )
            db.add(attempt)
            await db.flush()
            graded[role] = (result, attempt.id)
        if failed:
            await open_review(db, tenant_id, script_id, question_id, "low_confidence")
            return "review"

        (a, a_id), (b, b_id) = graded["grader_a"], graded["grader_b"]
        decision = decide(q_in, a, b, reading_confidence, policy)
        if decision.outcome == "auto_final":
            agreed = found(decision.marks, "Agreed marks")
            db.add(
                AnswerMark(
                    tenant_id=tenant_id,
                    script_id=script_id,
                    question_id=question_id,
                    marks=agreed,
                    source="auto_final",
                    grade_attempt_id=a_id if decision.use_attempt == "a" else b_id,
                )
            )
            audit(db, tenant_id, "mark.auto_final", "script", script_id, question_id=question_id)
            return "auto_final"
        if decision.outcome == "review":
            await open_review(
                db, tenant_id, script_id, question_id, decision.reason or "low_confidence"
            )
            return "review"

    # Disagreement: the adjudicator decides, or a teacher does.
    try:
        adjudication, call = await agents.adjudicate(svc.gateway, q_in, answer_text, a, b)
    except AgentError as failure:
        async with tenant_session(tenant_id) as db:
            await record_call(svc, db, tenant_id, failure.call, workflow_run_id)
            await open_review(db, tenant_id, script_id, question_id, "disagreement")
        return "review"

    async with tenant_session(tenant_id) as db:
        call_id = await record_call(svc, db, tenant_id, call, workflow_run_id)
        attempt = _attempt(
            tenant_id,
            script_id,
            question_id,
            rubric_id,
            call_id,
            "adjudicator",
            min(adjudication.marks, q_in.max_marks),
            adjudication.confidence,
            [],
            adjudication.rationale,
        )
        db.add(attempt)
        await db.flush()
        final = decide_after_adjudication(q_in, adjudication, policy)
        if final.outcome == "auto_final":
            adjudicated = found(final.marks, "Adjudicated marks")
            db.add(
                AnswerMark(
                    tenant_id=tenant_id,
                    script_id=script_id,
                    question_id=question_id,
                    marks=adjudicated,
                    source="adjudicated",
                    grade_attempt_id=attempt.id,
                )
            )
            audit(db, tenant_id, "mark.adjudicated", "script", script_id, question_id=question_id)
            return "adjudicated"
        await open_review(db, tenant_id, script_id, question_id, "disagreement")
        return "review"


# --- Step 4: finish -----------------------------------------------------------------------


async def finish_script(tenant_id: uuid.UUID, script_id: uuid.UUID) -> str:
    """'graded' if every question has a mark, otherwise 'in_review'."""
    async with tenant_session(tenant_id) as db:
        script = found(await db.get(Script, script_id), "Script")
        questions = await gradable_questions(db, script.exam_id)
        marked = set(
            (
                await db.scalars(
                    select(AnswerMark.question_id).where(AnswerMark.script_id == script_id)
                )
            ).all()
        )
        script.status = "graded" if all(q.id in marked for q in questions) else "in_review"
        audit(db, tenant_id, "evaluation.finished", "script", script_id, status=script.status)
        return script.status


async def evaluate_script(
    svc: Services, tenant_id: uuid.UUID, script_id: uuid.UUID
) -> dict[str, Any]:
    """Run every step in-process (CLI and tests). Production runs the Temporal workflow."""
    question_ids = await start_script(tenant_id, script_id)
    pages = await transcribe_script(svc, tenant_id, script_id)
    outcomes = [await grade_question(svc, tenant_id, script_id, q) for q in question_ids]
    status = await finish_script(tenant_id, script_id)
    return {"pages": pages, "outcomes": outcomes, "status": status}
