"""Temporal worker for the evaluation workflow. Run with: make worker"""

import asyncio

from temporalio.client import Client
from temporalio.worker import Worker

from common.logging import configure_logging, get_logger
from common.settings import get_settings
from pipeline.workflows import ACTIVITIES, TASK_QUEUE, EvaluateScript


async def run() -> None:
    settings = get_settings()
    configure_logging(settings.log_level, json=settings.app_env != "local")
    client = await Client.connect(settings.temporal_host, namespace=settings.temporal_namespace)
    get_logger("worker").info("worker.started", task_queue=TASK_QUEUE, llm_mode=settings.llm_mode)
    worker = Worker(
        client, task_queue=TASK_QUEUE, workflows=[EvaluateScript], activities=ACTIVITIES
    )
    await worker.run()


def main() -> None:
    asyncio.run(run())


if __name__ == "__main__":
    main()
