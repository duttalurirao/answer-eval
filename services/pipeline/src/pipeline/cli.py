"""Run the pipeline in-process, without Temporal. Useful for development and demos.

uv run python -m pipeline.cli evaluate <tenant_id> <script_id>
uv run python -m pipeline.cli report <tenant_id> <script_id>
"""

import asyncio
import sys
import uuid

from sqlalchemy import create_engine, text

from common.db.session import tenant_session
from common.settings import get_settings
from pipeline.evaluate import NotReadyError, evaluate_script
from pipeline.services import build_services


async def report(tenant_id: uuid.UUID, script_id: uuid.UUID) -> None:
    async with tenant_session(tenant_id) as db:
        marks = (
            await db.execute(
                text(
                    "SELECT q.label, q.max_marks, m.marks, m.source FROM questions q "
                    "JOIN scripts s ON s.exam_id = q.exam_id AND s.id = :s "
                    "LEFT JOIN current_answer_marks m "
                    "  ON m.question_id = q.id AND m.script_id = s.id "
                    "ORDER BY q.position"
                ),
                {"s": script_id},
            )
        ).all()
        reviews = (
            await db.execute(
                text(
                    "SELECT q.label, r.reason FROM review_tasks r "
                    "LEFT JOIN questions q ON q.id = r.question_id "
                    "WHERE r.script_id = :s AND r.status IN ('open', 'in_progress')"
                ),
                {"s": script_id},
            )
        ).all()
        cost = (
            await db.execute(
                text(
                    "SELECT count(*), coalesce(sum(cost_usd), 0) FROM model_calls WHERE id IN ("
                    "  SELECT model_call_id FROM grade_attempts WHERE script_id = :s"
                    "  UNION SELECT t.model_call_id FROM transcriptions t"
                    "  JOIN answer_regions r ON r.id = t.region_id WHERE r.script_id = :s)"
                ),
                {"s": script_id},
            )
        ).one()
    print("\nQuestion  Marks        Source")
    for label, max_marks, given, source in marks:
        shown = f"{given}/{max_marks}" if given is not None else f"-/{max_marks}"
        print(f"  {label:<7} {shown:<12} {source or 'needs teacher review'}")
    for label, reason in reviews:
        print(f"  review: question {label or '(whole script)'} - {reason}")
    print(f"\nModel calls for this script: {cost[0]}, cost ${cost[1]:.4f} (successful calls)")


def find_tenant(script_id: uuid.UUID) -> uuid.UUID | None:
    """Developer convenience: look up the script's tenant as the table owner."""
    engine = create_engine(get_settings().migration_database_url)
    with engine.connect() as conn:
        tenant: uuid.UUID | None = conn.execute(
            text("SELECT tenant_id FROM scripts WHERE id = :s"), {"s": script_id}
        ).scalar()
    engine.dispose()
    return tenant


async def main(argv: list[str]) -> int:
    if len(argv) != 3 or argv[1] not in ("evaluate", "report"):
        print(__doc__)
        return 2
    script_id = uuid.UUID(argv[2])
    tenant_id = find_tenant(script_id)
    if tenant_id is None:
        print(f"No script with id {script_id}")
        return 1
    if argv[1] == "evaluate":
        print(f"Evaluating script {script_id} with LLM_MODE={get_settings().llm_mode} ...")
        try:
            summary = await evaluate_script(build_services(), tenant_id, script_id)
        except NotReadyError as err:
            print(f"Not ready: {err}")
            return 1
        print(f"Pages transcribed: {summary['pages']}, script status: {summary['status']}")
    await report(tenant_id, script_id)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv)))
