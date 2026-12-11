"""Answer scripts and their scanned pages."""

import hashlib
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import audit
from app.auth import DB, Auth, AuthContext, require
from app.evaluation import AlreadyRunningError, WorkflowStarter, get_workflow_starter
from app.roles import EVALUATION_START, SCRIPT_INTAKE
from app.routers.exams import load_exam, not_found, unprocessable
from app.schemas import EvaluationStarted, PageOut, ScriptCreate, ScriptOut
from common.db.models import Page, Script, Student
from common.settings import get_settings
from common.storage import ObjectStorage, get_scripts_storage

router = APIRouter(tags=["scripts"])

UPLOADABLE_SCRIPT_STATUSES = ("uploaded", "integrity_failed")
# Detect the real file type from its first bytes, never from the file name.
SIGNATURES = {
    b"\x89PNG\r\n\x1a\n": ("png", "image/png"),
    b"\xff\xd8\xff": ("jpg", "image/jpeg"),
}

Storage = Annotated[ObjectStorage, Depends(get_scripts_storage)]
Starter = Annotated[WorkflowStarter, Depends(get_workflow_starter)]
STARTABLE_FOR_EVALUATION = ("uploaded", "integrity_failed")


def detect_image(data: bytes) -> tuple[str, str]:
    for signature, kind in SIGNATURES.items():
        if data.startswith(signature):
            return kind
    raise HTTPException(
        status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "Upload a PNG or JPEG image of the page"
    )


async def load_script(db: AsyncSession, auth: AuthContext, script_id: uuid.UUID) -> Script:
    script = await db.get(Script, script_id)
    if script is None:
        raise not_found("Script")
    await load_exam(db, auth, script.exam_id)  # checks the caller may see this exam
    return script


async def script_out(db: AsyncSession, script: Script) -> ScriptOut:
    pages = await db.scalars(select(Page).where(Page.script_id == script.id))
    return ScriptOut(
        id=script.id,
        exam_id=script.exam_id,
        student_id=script.student_id,
        booklet_code=script.booklet_code,
        expected_page_count=script.expected_page_count,
        status=script.status,
        pages=[PageOut.model_validate(p) for p in pages],
    )


@router.post("/exams/{exam_id}/scripts", status_code=status.HTTP_201_CREATED)
async def create_script(exam_id: uuid.UUID, body: ScriptCreate, auth: Auth, db: DB) -> ScriptOut:
    exam = await load_exam(db, auth, exam_id)
    require(auth, SCRIPT_INTAKE, exam.institution_id)
    student = await db.get(Student, body.student_id)
    if student is None or student.institution_id != exam.institution_id:
        raise unprocessable("student_id does not belong to this exam's institution")
    existing = await db.scalar(
        select(Script.id).where(Script.exam_id == exam.id, Script.student_id == student.id)
    )
    if existing is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT, f"This student already has a script for this exam: {existing}"
        )

    script = Script(
        tenant_id=auth.tenant_id,
        exam_id=exam.id,
        uploaded_by_user_id=auth.user_id,
        **body.model_dump(),
    )
    db.add(script)
    await db.flush()
    await db.refresh(script)
    await audit.record(db, auth, "script.created", "script", script.id, {"exam_id": str(exam.id)})
    return await script_out(db, script)


@router.get("/exams/{exam_id}/scripts")
async def list_scripts(exam_id: uuid.UUID, auth: Auth, db: DB) -> list[ScriptOut]:
    exam = await load_exam(db, auth, exam_id)
    scripts = await db.scalars(
        select(Script).where(Script.exam_id == exam.id).order_by(Script.created_at)
    )
    return [await script_out(db, s) for s in scripts]


@router.get("/scripts/{script_id}")
async def get_script(script_id: uuid.UUID, auth: Auth, db: DB) -> ScriptOut:
    return await script_out(db, await load_script(db, auth, script_id))


@router.post("/scripts/{script_id}/pages", status_code=status.HTTP_201_CREATED)
async def upload_page(
    script_id: uuid.UUID,
    auth: Auth,
    db: DB,
    storage: Storage,
    file: Annotated[UploadFile, File(description="PNG or JPEG scan of one page")],
    page_number: Annotated[int | None, Form(ge=1, le=200)] = None,
    replace: Annotated[bool, Form()] = False,
) -> PageOut:
    script = await load_script(db, auth, script_id)
    exam = await load_exam(db, auth, script.exam_id)
    require(auth, SCRIPT_INTAKE, exam.institution_id)
    if script.status not in UPLOADABLE_SCRIPT_STATUSES:
        raise HTTPException(
            status.HTTP_409_CONFLICT, f"Pages cannot be added once the script is '{script.status}'"
        )

    limit = get_settings().max_upload_bytes
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, f"Page is larger than {limit} bytes")
    ext, content_type = detect_image(data)

    live = select(Page).where(Page.script_id == script.id, Page.status != "replaced")
    if page_number is None:
        highest = await db.scalar(
            select(func.max(Page.page_number)).where(Page.script_id == script.id)
        )
        page_number = (highest or 0) + 1
    current = await db.scalar(live.where(Page.page_number == page_number))
    if current is not None and not replace:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Page {page_number} already exists; send replace=true to replace it",
        )

    # Upload first: if the database insert then fails, we leave an unreferenced
    # object (cleaned up later), never a database row pointing at nothing.
    key = f"{auth.tenant_id}/{exam.id}/{script.id}/p{page_number:03d}-{uuid.uuid4().hex}.{ext}"
    await storage.put(key, data, content_type)

    if current is not None:
        current.status = "replaced"
        await db.flush()
    page = Page(
        tenant_id=auth.tenant_id,
        script_id=script.id,
        page_number=page_number,
        storage_key=key,
        sha256=hashlib.sha256(data).hexdigest(),
    )
    db.add(page)
    await db.flush()
    await db.refresh(page)
    if current is not None:
        current.replaced_by_page_id = page.id
        await db.flush()

    await audit.record(
        db,
        auth,
        "page.replaced" if current else "page.uploaded",
        "page",
        page.id,
        {"script_id": str(script.id), "page_number": page_number, "bytes": len(data)},
    )
    return PageOut.model_validate(page)


@router.post("/scripts/{script_id}/evaluate", status_code=status.HTTP_202_ACCEPTED)
async def start_evaluation(
    script_id: uuid.UUID, auth: Auth, db: DB, starter: Starter
) -> EvaluationStarted:
    """Queue AI evaluation of one script. Returns at once; marking runs in the background."""
    script = await load_script(db, auth, script_id)
    exam = await load_exam(db, auth, script.exam_id)
    require(auth, EVALUATION_START, exam.institution_id)
    if script.status not in STARTABLE_FOR_EVALUATION:
        raise HTTPException(
            status.HTTP_409_CONFLICT, f"Script is '{script.status}' and cannot be evaluated now"
        )
    has_pages = await db.scalar(
        select(func.count()).where(Page.script_id == script.id, Page.status != "replaced")
    )
    if not has_pages:
        raise HTTPException(status.HTTP_409_CONFLICT, "Upload the script's pages first")
    try:
        workflow_id = await starter.start(str(auth.tenant_id), str(script.id))
    except AlreadyRunningError:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "An evaluation of this script is already running"
        ) from None
    await audit.record(
        db, auth, "evaluation.requested", "script", script.id, {"workflow_id": workflow_id}
    )
    return EvaluationStarted(script_id=script.id, workflow_id=workflow_id)
