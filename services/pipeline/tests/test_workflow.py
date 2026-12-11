"""Temporal workflow orchestration, with stand-in activities.

Needs Temporal's test server, which is downloaded on first use. In CI this test
must run; locally it is skipped if the download is not possible.
"""

import os
import uuid
from collections.abc import AsyncIterator

import pytest
from temporalio import activity
from temporalio.client import WorkflowFailureError
from temporalio.exceptions import ApplicationError
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from pipeline.workflows import EvaluateScript, QuestionRef, ScriptRef

calls: list[str] = []


@pytest.fixture
async def env() -> AsyncIterator[WorkflowEnvironment]:
    try:
        environment = await WorkflowEnvironment.start_time_skipping()
    except RuntimeError as err:
        if os.environ.get("CI"):
            raise
        pytest.skip(f"Temporal test server unavailable here: {err}")
    calls.clear()
    yield environment
    await environment.shutdown()


@activity.defn(name="start_script")
async def fake_start(ref: ScriptRef) -> list[str]:
    calls.append("start")
    return ["q1", "q2", "q3"]


@activity.defn(name="start_script")
async def fake_start_not_ready(ref: ScriptRef) -> list[str]:
    calls.append("start")
    raise ApplicationError("no rubric", type="NotReadyError", non_retryable=True)


@activity.defn(name="transcribe_script")
async def fake_transcribe(ref: ScriptRef) -> int:
    calls.append("transcribe")
    return 2


@activity.defn(name="grade_question")
async def fake_grade(ref: QuestionRef) -> str:
    calls.append(f"grade:{ref.question_id}")
    return "review" if ref.question_id == "q3" else "auto_final"


@activity.defn(name="finish_script")
async def fake_finish(ref: ScriptRef) -> str:
    calls.append("finish")
    return "in_review"


async def run(env: WorkflowEnvironment, start: object) -> object:
    task_queue = f"test-{uuid.uuid4()}"
    async with Worker(
        env.client,
        task_queue=task_queue,
        workflows=[EvaluateScript],
        activities=[start, fake_transcribe, fake_grade, fake_finish],  # type: ignore[list-item]
    ):
        return await env.client.execute_workflow(
            EvaluateScript.run,
            ScriptRef(tenant_id=str(uuid.uuid4()), script_id=str(uuid.uuid4())),
            id=f"wf-{uuid.uuid4()}",
            task_queue=task_queue,
        )


async def test_workflow_runs_steps_in_order(env: WorkflowEnvironment) -> None:
    summary = await run(env, fake_start)
    assert calls[0:2] == ["start", "transcribe"]
    assert sorted(calls[2:5]) == ["grade:q1", "grade:q2", "grade:q3"]
    assert calls[5] == "finish"
    assert summary.outcomes == ["auto_final", "auto_final", "review"]  # type: ignore[attr-defined]
    assert summary.status == "in_review"  # type: ignore[attr-defined]


async def test_not_ready_stops_without_retries(env: WorkflowEnvironment) -> None:
    with pytest.raises(WorkflowFailureError):
        await run(env, fake_start_not_ready)
    assert calls == ["start"]  # not retried, nothing else ran
