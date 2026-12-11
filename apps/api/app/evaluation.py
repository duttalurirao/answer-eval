"""Start evaluation workflows on Temporal.

The API refers to the workflow by name only, so it does not import the pipeline
package (web -> api -> pipeline stays one-directional at deploy time too).
"""

from typing import Protocol

from temporalio.client import Client
from temporalio.common import WorkflowIDReusePolicy
from temporalio.service import RPCError

from common.settings import get_settings

WORKFLOW = "EvaluateScript"
TASK_QUEUE = "evaluation"


class WorkflowStarter(Protocol):
    async def start(self, tenant_id: str, script_id: str) -> str: ...


class AlreadyRunningError(Exception):
    pass


class TemporalStarter:
    async def start(self, tenant_id: str, script_id: str) -> str:
        settings = get_settings()
        client = await Client.connect(settings.temporal_host, namespace=settings.temporal_namespace)
        workflow_id = f"evaluate-script-{script_id}"
        try:
            await client.start_workflow(
                WORKFLOW,
                {"tenant_id": tenant_id, "script_id": script_id},
                id=workflow_id,
                task_queue=TASK_QUEUE,
                # One evaluation per script at a time; a failed run may be started again.
                id_reuse_policy=WorkflowIDReusePolicy.ALLOW_DUPLICATE_FAILED_ONLY,
            )
        except RPCError as err:
            if "already" in str(err).lower():
                raise AlreadyRunningError(workflow_id) from err
            raise
        return workflow_id


def get_workflow_starter() -> WorkflowStarter:
    return TemporalStarter()
