"""Temporal workflow: evaluate one script durably (ADR 0003).

The workflow only orchestrates; all work happens in activities that call the
idempotent steps in pipeline.evaluate. Questions are graded in parallel.
"""

import asyncio
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta

from temporalio import activity, workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ApplicationError

with workflow.unsafe.imports_passed_through():
    from pipeline import evaluate
    from pipeline.services import build_services

TASK_QUEUE = "evaluation"


@dataclass
class ScriptRef:
    tenant_id: str
    script_id: str


@dataclass
class QuestionRef:
    tenant_id: str
    script_id: str
    question_id: str


@dataclass
class EvaluationSummary:
    pages: int
    outcomes: list[str]
    status: str


# --- Activities --------------------------------------------------------------------


@activity.defn
async def start_script(ref: ScriptRef) -> list[str]:
    try:
        ids = await evaluate.start_script(uuid.UUID(ref.tenant_id), uuid.UUID(ref.script_id))
    except evaluate.NotReadyError as err:
        raise ApplicationError(str(err), type="NotReadyError", non_retryable=True) from err
    return [str(i) for i in ids]


@activity.defn
async def transcribe_script(ref: ScriptRef) -> int:
    return await evaluate.transcribe_script(
        build_services(),
        uuid.UUID(ref.tenant_id),
        uuid.UUID(ref.script_id),
        workflow_run_id=activity.info().workflow_run_id,
    )


@activity.defn
async def grade_question(ref: QuestionRef) -> str:
    return await evaluate.grade_question(
        build_services(),
        uuid.UUID(ref.tenant_id),
        uuid.UUID(ref.script_id),
        uuid.UUID(ref.question_id),
        workflow_run_id=activity.info().workflow_run_id,
    )


@activity.defn
async def finish_script(ref: ScriptRef) -> str:
    return await evaluate.finish_script(uuid.UUID(ref.tenant_id), uuid.UUID(ref.script_id))


ACTIVITIES: list[Callable[..., object]] = [
    start_script,
    transcribe_script,
    grade_question,
    finish_script,
]


# --- Workflow -------------------------------------------------------------------------

# Steps that call models: generous timeout, a few retries (steps are idempotent).
MODEL_TIMEOUT = timedelta(minutes=10)
MODEL_RETRY = RetryPolicy(
    initial_interval=timedelta(seconds=5),
    backoff_coefficient=2.0,
    maximum_attempts=3,
    non_retryable_error_types=["NotReadyError"],
)


@workflow.defn
class EvaluateScript:
    @workflow.run
    async def run(self, ref: ScriptRef) -> EvaluationSummary:
        question_ids = await workflow.execute_activity(
            start_script,
            ref,
            start_to_close_timeout=timedelta(minutes=1),
            retry_policy=RetryPolicy(
                maximum_attempts=3, non_retryable_error_types=["NotReadyError"]
            ),
        )
        pages = await workflow.execute_activity(
            transcribe_script, ref, start_to_close_timeout=MODEL_TIMEOUT, retry_policy=MODEL_RETRY
        )
        outcomes = await asyncio.gather(
            *(
                workflow.execute_activity(
                    grade_question,
                    QuestionRef(ref.tenant_id, ref.script_id, q),
                    start_to_close_timeout=MODEL_TIMEOUT,
                    retry_policy=MODEL_RETRY,
                )
                for q in question_ids
            )
        )
        status = await workflow.execute_activity(
            finish_script, ref, start_to_close_timeout=timedelta(minutes=1)
        )
        return EvaluationSummary(pages=pages, outcomes=list(outcomes), status=status)


def workflow_id(script_id: str) -> str:
    return f"evaluate-script-{script_id}"
