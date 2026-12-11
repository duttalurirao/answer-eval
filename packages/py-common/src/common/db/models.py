"""Operational database tables (Postgres). See docs/data-model.md for the diagram.

Groups:
1. Tenancy and people: organizations, institutions, academic_units, users,
   role_assignments, students, guardian_links, consents
2. Exam setup: subjects, marking_policies, exams, questions, rubrics, rubric_items
3. Scripts: scripts, pages, answer_regions
4. AI and marking: model_calls, transcriptions, grade_attempts, answer_marks
5. Human review: review_tasks, approvals, reevaluation_requests
6. Governance: audit_events
7. AI retrieval: knowledge_chunks

Append-only tables (UPDATE/DELETE blocked by trigger, see ADR 0006): model_calls,
transcriptions, grade_attempts, answer_marks, approvals, audit_events.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Identity,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from common.db import vocab as v
from common.db.base import (
    Base,
    created_at_col,
    one_of,
    ref,
    tenant_fk,
    tenant_id_col,
    tenant_unique,
    updated_at_col,
    uuid_pk,
)

MARKS = Numeric(6, 2)
SCORE = Numeric(4, 3)  # 0.000 - 1.000


# --- 1. Tenancy and people ---------------------------------------------------


class Organization(Base):
    """The tenant. Every other row belongs to exactly one organization."""

    __tablename__ = "organizations"
    __table_args__ = (
        one_of("kind", v.ORGANIZATION_KINDS),
        one_of("status", ("active", "suspended")),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="active")
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()


class Institution(Base):
    __tablename__ = "institutions"
    __table_args__ = (
        tenant_unique("institutions"),
        one_of("kind", v.INSTITUTION_KINDS),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    tenant_id: Mapped[uuid.UUID] = tenant_id_col()
    name: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    board: Mapped[str | None] = mapped_column(Text)
    city: Mapped[str | None] = mapped_column(Text)
    state: Mapped[str | None] = mapped_column(Text)
    timezone: Mapped[str] = mapped_column(Text, nullable=False, server_default="Asia/Kolkata")
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()


class AcademicUnit(Base):
    """Department, program, grade, section or batch; nests via parent_id."""

    __tablename__ = "academic_units"
    __table_args__ = (
        tenant_unique("academic_units"),
        tenant_fk("academic_units", "institution_id", "institutions"),
        tenant_fk("academic_units", "parent_id", "academic_units"),
        one_of("kind", v.UNIT_KINDS),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    tenant_id: Mapped[uuid.UUID] = tenant_id_col()
    institution_id: Mapped[uuid.UUID] = ref()
    parent_id: Mapped[uuid.UUID | None] = ref(nullable=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    code: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()


class User(Base):
    """A person who signs in. Students and parents may also be users."""

    __tablename__ = "users"
    __table_args__ = (
        tenant_unique("users"),
        UniqueConstraint("tenant_id", "email", name="uq_users_tenant_id_email"),
        CheckConstraint("email = lower(email)", name="email_lowercase"),
        one_of("status", v.USER_STATUSES),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    tenant_id: Mapped[uuid.UUID] = tenant_id_col()
    email: Mapped[str] = mapped_column(Text, nullable=False)
    full_name: Mapped[str] = mapped_column(Text, nullable=False)
    phone: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="invited")
    idp_subject: Mapped[str | None] = mapped_column(Text, unique=True)
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()


class RoleAssignment(Base):
    """A role held by a user over a scope (whole organization, institution or unit)."""

    __tablename__ = "role_assignments"
    __table_args__ = (
        tenant_unique("role_assignments"),
        tenant_fk("role_assignments", "user_id", "users"),
        tenant_fk("role_assignments", "granted_by_user_id", "users"),
        one_of("role", v.ROLES),
        one_of("scope_type", v.SCOPE_TYPES),
        Index(
            "uq_role_assignments_active",
            "user_id",
            "role",
            "scope_type",
            "scope_id",
            unique=True,
            postgresql_where=text("revoked_at IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    tenant_id: Mapped[uuid.UUID] = tenant_id_col()
    user_id: Mapped[uuid.UUID] = ref()
    role: Mapped[str] = mapped_column(Text, nullable=False)
    scope_type: Mapped[str] = mapped_column(Text, nullable=False)
    # Polymorphic: organization, institution or unit id. Checked by the API.
    scope_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    granted_by_user_id: Mapped[uuid.UUID | None] = ref(nullable=True)
    granted_at: Mapped[datetime] = created_at_col()
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Student(Base):
    """A student. `pseudonym` is the only identifier that ever leaves for AI processing."""

    __tablename__ = "students"
    __table_args__ = (
        tenant_unique("students"),
        tenant_fk("students", "institution_id", "institutions"),
        tenant_fk("students", "unit_id", "academic_units"),
        tenant_fk("students", "user_id", "users"),
        UniqueConstraint(
            "tenant_id", "institution_id", "roll_number", name="uq_students_roll_number"
        ),
        one_of("status", v.STUDENT_STATUSES),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    tenant_id: Mapped[uuid.UUID] = tenant_id_col()
    institution_id: Mapped[uuid.UUID] = ref()
    unit_id: Mapped[uuid.UUID | None] = ref(nullable=True)
    user_id: Mapped[uuid.UUID | None] = ref(nullable=True)
    roll_number: Mapped[str] = mapped_column(Text, nullable=False)
    full_name: Mapped[str] = mapped_column(Text, nullable=False)
    pseudonym: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False, unique=True, server_default=text("gen_random_uuid()")
    )
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="active")
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()


class GuardianLink(Base):
    __tablename__ = "guardian_links"
    __table_args__ = (
        tenant_unique("guardian_links"),
        tenant_fk("guardian_links", "student_id", "students"),
        tenant_fk("guardian_links", "user_id", "users"),
        UniqueConstraint("student_id", "user_id", name="uq_guardian_links_student_user"),
        one_of("relationship", v.GUARDIAN_RELATIONSHIPS),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    tenant_id: Mapped[uuid.UUID] = tenant_id_col()
    student_id: Mapped[uuid.UUID] = ref()
    user_id: Mapped[uuid.UUID] = ref()
    relationship: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = created_at_col()


class Consent(Base):
    """Verifiable consent for processing a student's data (DPDP)."""

    __tablename__ = "consents"
    __table_args__ = (
        tenant_unique("consents"),
        tenant_fk("consents", "student_id", "students"),
        tenant_fk("consents", "granted_by_user_id", "users"),
        one_of("purpose", v.CONSENT_PURPOSES),
        one_of("method", v.CONSENT_METHODS),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    tenant_id: Mapped[uuid.UUID] = tenant_id_col()
    student_id: Mapped[uuid.UUID] = ref()
    purpose: Mapped[str] = mapped_column(Text, nullable=False)
    method: Mapped[str] = mapped_column(Text, nullable=False)
    granted_by_user_id: Mapped[uuid.UUID | None] = ref(nullable=True)
    granted_by_name: Mapped[str] = mapped_column(Text, nullable=False)
    granted_at: Mapped[datetime] = created_at_col()
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# --- 2. Exam setup ------------------------------------------------------------


class Subject(Base):
    __tablename__ = "subjects"
    __table_args__ = (
        tenant_unique("subjects"),
        tenant_fk("subjects", "institution_id", "institutions"),
        UniqueConstraint("tenant_id", "institution_id", "code", name="uq_subjects_code"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    tenant_id: Mapped[uuid.UUID] = tenant_id_col()
    institution_id: Mapped[uuid.UUID] = ref()
    code: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = created_at_col()


class MarkingPolicy(Base):
    """Versioned marking rules: tolerances, strictness, step marks, auto-release."""

    __tablename__ = "marking_policies"
    __table_args__ = (
        tenant_unique("marking_policies"),
        tenant_fk("marking_policies", "institution_id", "institutions"),
        tenant_fk("marking_policies", "approved_by_user_id", "users"),
        UniqueConstraint("tenant_id", "name", "version", name="uq_marking_policies_version"),
        one_of("status", v.POLICY_STATUSES),
        CheckConstraint(
            "status <> 'approved' OR (approved_by_user_id IS NOT NULL AND approved_at IS NOT NULL)",
            name="approved_has_approver",
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    tenant_id: Mapped[uuid.UUID] = tenant_id_col()
    institution_id: Mapped[uuid.UUID | None] = ref(nullable=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    profile: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="draft")
    approved_by_user_id: Mapped[uuid.UUID | None] = ref(nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created_at_col()


class Exam(Base):
    __tablename__ = "exams"
    __table_args__ = (
        tenant_unique("exams"),
        tenant_fk("exams", "institution_id", "institutions"),
        tenant_fk("exams", "subject_id", "subjects"),
        tenant_fk("exams", "unit_id", "academic_units"),
        tenant_fk("exams", "marking_policy_id", "marking_policies"),
        tenant_fk("exams", "created_by_user_id", "users"),
        one_of("kind", v.EXAM_KINDS),
        one_of("status", v.EXAM_STATUSES),
        CheckConstraint("max_marks > 0", name="max_marks_positive"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    tenant_id: Mapped[uuid.UUID] = tenant_id_col()
    institution_id: Mapped[uuid.UUID] = ref()
    subject_id: Mapped[uuid.UUID] = ref()
    unit_id: Mapped[uuid.UUID | None] = ref(nullable=True)
    marking_policy_id: Mapped[uuid.UUID | None] = ref(nullable=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    held_on: Mapped[date | None] = mapped_column(Date)
    max_marks: Mapped[Decimal] = mapped_column(MARKS, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="draft")
    created_by_user_id: Mapped[uuid.UUID | None] = ref(nullable=True)
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()


class Question(Base):
    """A question or sub-question. `choice_group` models 'answer any 5 of 7'."""

    __tablename__ = "questions"
    __table_args__ = (
        tenant_unique("questions"),
        tenant_fk("questions", "exam_id", "exams"),
        tenant_fk("questions", "parent_question_id", "questions"),
        UniqueConstraint("exam_id", "label", name="uq_questions_exam_label"),
        one_of("question_type", v.QUESTION_TYPES),
        one_of("difficulty_tier", v.DIFFICULTY_TIERS),
        CheckConstraint("max_marks > 0", name="max_marks_positive"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    tenant_id: Mapped[uuid.UUID] = tenant_id_col()
    exam_id: Mapped[uuid.UUID] = ref()
    parent_question_id: Mapped[uuid.UUID | None] = ref(nullable=True)
    label: Mapped[str] = mapped_column(String(20), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    prompt_text: Mapped[str | None] = mapped_column(Text)
    max_marks: Mapped[Decimal] = mapped_column(MARKS, nullable=False)
    question_type: Mapped[str] = mapped_column(Text, nullable=False)
    difficulty_tier: Mapped[str] = mapped_column(Text, nullable=False)
    choice_group: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at_col()


class Rubric(Base):
    """A versioned rubric for one question. Only one version can be approved at a time."""

    __tablename__ = "rubrics"
    __table_args__ = (
        tenant_unique("rubrics"),
        tenant_fk("rubrics", "question_id", "questions"),
        tenant_fk("rubrics", "created_by_user_id", "users"),
        tenant_fk("rubrics", "approved_by_user_id", "users"),
        UniqueConstraint("question_id", "version", name="uq_rubrics_question_version"),
        one_of("status", v.RUBRIC_STATUSES),
        one_of("source", v.RUBRIC_SOURCES),
        CheckConstraint(
            "status <> 'approved' OR (approved_by_user_id IS NOT NULL AND approved_at IS NOT NULL)",
            name="approved_has_approver",
        ),
        Index(
            "uq_rubrics_one_approved",
            "question_id",
            unique=True,
            postgresql_where=text("status = 'approved'"),
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    tenant_id: Mapped[uuid.UUID] = tenant_id_col()
    question_id: Mapped[uuid.UUID] = ref()
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="draft")
    source: Mapped[str] = mapped_column(Text, nullable=False)
    model_answer: Mapped[str | None] = mapped_column(Text)
    created_by_user_id: Mapped[uuid.UUID | None] = ref(nullable=True)
    approved_by_user_id: Mapped[uuid.UUID | None] = ref(nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created_at_col()


class RubricItem(Base):
    """One concept the answer should contain, with its marks."""

    __tablename__ = "rubric_items"
    __table_args__ = (
        tenant_unique("rubric_items"),
        tenant_fk("rubric_items", "rubric_id", "rubrics"),
        UniqueConstraint("rubric_id", "position", name="uq_rubric_items_position"),
        CheckConstraint("marks >= 0", name="marks_non_negative"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    tenant_id: Mapped[uuid.UUID] = tenant_id_col()
    rubric_id: Mapped[uuid.UUID] = ref()
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    concept: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    marks: Mapped[Decimal] = mapped_column(MARKS, nullable=False)
    acceptable_alternatives: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default="{}"
    )
    common_misconceptions: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default="{}"
    )
    is_mandatory: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")


# --- 3. Scripts -----------------------------------------------------------------


class Script(Base):
    """One student's answer booklet for one exam."""

    __tablename__ = "scripts"
    __table_args__ = (
        tenant_unique("scripts"),
        tenant_fk("scripts", "exam_id", "exams"),
        tenant_fk("scripts", "student_id", "students"),
        tenant_fk("scripts", "uploaded_by_user_id", "users"),
        UniqueConstraint("exam_id", "student_id", name="uq_scripts_exam_student"),
        one_of("status", v.SCRIPT_STATUSES),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    tenant_id: Mapped[uuid.UUID] = tenant_id_col()
    exam_id: Mapped[uuid.UUID] = ref()
    student_id: Mapped[uuid.UUID] = ref()
    booklet_code: Mapped[str | None] = mapped_column(Text)
    expected_page_count: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="uploaded")
    uploaded_by_user_id: Mapped[uuid.UUID | None] = ref(nullable=True)
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()


class Page(Base):
    """A scanned page. The image lives in object storage; only its key is stored here."""

    __tablename__ = "pages"
    __table_args__ = (
        tenant_unique("pages"),
        tenant_fk("pages", "script_id", "scripts"),
        tenant_fk("pages", "replaced_by_page_id", "pages"),
        one_of("status", v.PAGE_STATUSES),
        CheckConstraint("page_number > 0", name="page_number_positive"),
        CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="sha256_hex"),
        Index(
            "uq_pages_live_page_number",
            "script_id",
            "page_number",
            unique=True,
            postgresql_where=text("status <> 'replaced'"),
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    tenant_id: Mapped[uuid.UUID] = tenant_id_col()
    script_id: Mapped[uuid.UUID] = ref()
    page_number: Mapped[int] = mapped_column(Integer, nullable=False)
    storage_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    width_px: Mapped[int | None] = mapped_column(Integer)
    height_px: Mapped[int | None] = mapped_column(Integer)
    readability_score: Mapped[Decimal | None] = mapped_column(SCORE)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="received")
    replaced_by_page_id: Mapped[uuid.UUID | None] = ref(nullable=True)
    created_at: Mapped[datetime] = created_at_col()


class AnswerRegion(Base):
    """A region of a page mapped to a question. bbox is normalised 0-1: {x, y, w, h}."""

    __tablename__ = "answer_regions"
    __table_args__ = (
        tenant_unique("answer_regions"),
        tenant_fk("answer_regions", "script_id", "scripts"),
        tenant_fk("answer_regions", "page_id", "pages"),
        tenant_fk("answer_regions", "question_id", "questions"),
        one_of("mapped_by", v.MAPPED_BY),
        Index("ix_answer_regions_script_question", "script_id", "question_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    tenant_id: Mapped[uuid.UUID] = tenant_id_col()
    script_id: Mapped[uuid.UUID] = ref()
    page_id: Mapped[uuid.UUID] = ref()
    question_id: Mapped[uuid.UUID | None] = ref(nullable=True)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    bbox: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    is_struck_out: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    mapped_by: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = created_at_col()


# --- 4. AI and marking (append-only) ---------------------------------------------


class ModelCall(Base):
    """Every LLM/VLM call. Payloads are stored in object storage, never student identity."""

    __tablename__ = "model_calls"
    __table_args__ = (
        tenant_unique("model_calls"),
        one_of("outcome", v.MODEL_CALL_OUTCOMES),
        CheckConstraint("prompt_hash ~ '^[0-9a-f]{64}$'", name="prompt_hash_hex"),
        Index("ix_model_calls_tenant_created", "tenant_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    tenant_id: Mapped[uuid.UUID] = tenant_id_col()
    agent: Mapped[str] = mapped_column(Text, nullable=False)
    model_alias: Mapped[str] = mapped_column(Text, nullable=False)
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    model_version: Mapped[str] = mapped_column(Text, nullable=False)
    prompt_template: Mapped[str] = mapped_column(Text, nullable=False)
    prompt_version: Mapped[str] = mapped_column(Text, nullable=False)
    prompt_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    input_ref: Mapped[str | None] = mapped_column(Text)
    output_ref: Mapped[str | None] = mapped_column(Text)
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    cached_input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False, server_default="0")
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    outcome: Mapped[str] = mapped_column(Text, nullable=False)
    error_code: Mapped[str | None] = mapped_column(Text)
    workflow_run_id: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at_col()


class Transcription(Base):
    """Text read from an answer region. A re-read writes a new row."""

    __tablename__ = "transcriptions"
    __table_args__ = (
        tenant_unique("transcriptions"),
        tenant_fk("transcriptions", "region_id", "answer_regions"),
        tenant_fk("transcriptions", "model_call_id", "model_calls"),
        CheckConstraint("confidence BETWEEN 0 AND 1", name="confidence_range"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    tenant_id: Mapped[uuid.UUID] = tenant_id_col()
    region_id: Mapped[uuid.UUID] = ref()
    model_call_id: Mapped[uuid.UUID | None] = ref(nullable=True)
    transcribed_text: Mapped[str] = mapped_column(Text, nullable=False)
    confidence: Mapped[Decimal] = mapped_column(SCORE, nullable=False)
    illegible_spans: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    created_at: Mapped[datetime] = created_at_col()


class GradeAttempt(Base):
    """One grader's (A, B or adjudicator) assessment of one answer."""

    __tablename__ = "grade_attempts"
    __table_args__ = (
        tenant_unique("grade_attempts"),
        tenant_fk("grade_attempts", "script_id", "scripts"),
        tenant_fk("grade_attempts", "question_id", "questions"),
        tenant_fk("grade_attempts", "rubric_id", "rubrics"),
        tenant_fk("grade_attempts", "model_call_id", "model_calls"),
        one_of("grader_role", v.GRADER_ROLES),
        CheckConstraint("marks >= 0", name="marks_non_negative"),
        CheckConstraint("confidence BETWEEN 0 AND 1", name="confidence_range"),
        Index("ix_grade_attempts_script_question", "script_id", "question_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    tenant_id: Mapped[uuid.UUID] = tenant_id_col()
    script_id: Mapped[uuid.UUID] = ref()
    question_id: Mapped[uuid.UUID] = ref()
    rubric_id: Mapped[uuid.UUID] = ref()
    model_call_id: Mapped[uuid.UUID] = ref()
    grader_role: Mapped[str] = mapped_column(Text, nullable=False)
    marks: Mapped[Decimal] = mapped_column(MARKS, nullable=False)
    confidence: Mapped[Decimal] = mapped_column(SCORE, nullable=False)
    # [{rubric_item_id, status: met|partial|missing, marks, evidence: [{region_id, span}]}]
    item_results: Mapped[list[Any]] = mapped_column(JSONB, nullable=False)
    rationale: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = created_at_col()


class AnswerMark(Base):
    """The mark for one answer. Append-only: a change supersedes, never overwrites.

    The current mark for (script, question) is the row nobody supersedes; see the
    `current_answer_marks` view. Unique constraints keep the history a single chain.
    """

    __tablename__ = "answer_marks"
    __table_args__ = (
        tenant_unique("answer_marks"),
        tenant_fk("answer_marks", "script_id", "scripts"),
        tenant_fk("answer_marks", "question_id", "questions"),
        tenant_fk("answer_marks", "grade_attempt_id", "grade_attempts"),
        tenant_fk("answer_marks", "decided_by_user_id", "users"),
        tenant_fk("answer_marks", "supersedes_mark_id", "answer_marks"),
        one_of("source", v.MARK_SOURCES),
        CheckConstraint("marks >= 0", name="marks_non_negative"),
        CheckConstraint(
            "source NOT IN ('human_review', 're_evaluation', 'teacher_entry') "
            "OR decided_by_user_id IS NOT NULL",
            name="human_source_has_user",
        ),
        CheckConstraint(
            "source NOT IN ('auto_final', 'adjudicated') OR grade_attempt_id IS NOT NULL",
            name="ai_source_has_attempt",
        ),
        CheckConstraint(
            "supersedes_mark_id IS NULL OR reason_code IS NOT NULL",
            name="change_has_reason",
        ),
        UniqueConstraint("supersedes_mark_id", name="uq_answer_marks_supersedes_mark_id"),
        Index(
            "uq_answer_marks_first",
            "script_id",
            "question_id",
            unique=True,
            postgresql_where=text("supersedes_mark_id IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    tenant_id: Mapped[uuid.UUID] = tenant_id_col()
    script_id: Mapped[uuid.UUID] = ref()
    question_id: Mapped[uuid.UUID] = ref()
    marks: Mapped[Decimal] = mapped_column(MARKS, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    grade_attempt_id: Mapped[uuid.UUID | None] = ref(nullable=True)
    decided_by_user_id: Mapped[uuid.UUID | None] = ref(nullable=True)
    supersedes_mark_id: Mapped[uuid.UUID | None] = ref(nullable=True)
    reason_code: Mapped[str | None] = mapped_column(Text)
    comment: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at_col()


# --- 5. Human review --------------------------------------------------------------


class ReviewTask(Base):
    """An answer (or whole script) waiting for a human decision."""

    __tablename__ = "review_tasks"
    __table_args__ = (
        tenant_unique("review_tasks"),
        tenant_fk("review_tasks", "script_id", "scripts"),
        tenant_fk("review_tasks", "question_id", "questions"),
        tenant_fk("review_tasks", "assigned_to_user_id", "users"),
        tenant_fk("review_tasks", "resolved_mark_id", "answer_marks"),
        one_of("reason", v.REVIEW_REASONS),
        one_of("status", v.REVIEW_STATUSES),
        Index("ix_review_tasks_queue", "tenant_id", "status", "assigned_to_user_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    tenant_id: Mapped[uuid.UUID] = tenant_id_col()
    script_id: Mapped[uuid.UUID] = ref()
    question_id: Mapped[uuid.UUID | None] = ref(nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="open")
    assigned_to_user_id: Mapped[uuid.UUID | None] = ref(nullable=True)
    resolved_mark_id: Mapped[uuid.UUID | None] = ref(nullable=True)
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()


class Approval(Base):
    """A sign-off: rubric set approved, batch signed off, results released."""

    __tablename__ = "approvals"
    __table_args__ = (
        tenant_unique("approvals"),
        tenant_fk("approvals", "exam_id", "exams"),
        tenant_fk("approvals", "approved_by_user_id", "users"),
        one_of("kind", v.APPROVAL_KINDS),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    tenant_id: Mapped[uuid.UUID] = tenant_id_col()
    exam_id: Mapped[uuid.UUID] = ref()
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    approved_by_user_id: Mapped[uuid.UUID] = ref()
    comment: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at_col()


class ReevaluationRequest(Base):
    """A student's or parent's request to re-check one answer."""

    __tablename__ = "reevaluation_requests"
    __table_args__ = (
        tenant_unique("reevaluation_requests"),
        tenant_fk("reevaluation_requests", "script_id", "scripts"),
        tenant_fk("reevaluation_requests", "question_id", "questions"),
        tenant_fk("reevaluation_requests", "requested_by_user_id", "users"),
        tenant_fk("reevaluation_requests", "assigned_to_user_id", "users"),
        tenant_fk("reevaluation_requests", "resolution_mark_id", "answer_marks"),
        one_of("status", v.REEVAL_STATUSES),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    tenant_id: Mapped[uuid.UUID] = tenant_id_col()
    script_id: Mapped[uuid.UUID] = ref()
    question_id: Mapped[uuid.UUID] = ref()
    requested_by_user_id: Mapped[uuid.UUID] = ref()
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="submitted")
    assigned_to_user_id: Mapped[uuid.UUID | None] = ref(nullable=True)
    resolution_mark_id: Mapped[uuid.UUID | None] = ref(nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()


# --- 6. Governance ----------------------------------------------------------------


class AuditEvent(Base):
    """Append-only log of who did what. Never store answer text or student names here."""

    __tablename__ = "audit_events"
    __table_args__ = (
        one_of("actor_type", v.ACTOR_TYPES),
        Index("ix_audit_events_tenant_time", "tenant_id", "occurred_at"),
        Index("ix_audit_events_entity", "entity_type", "entity_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = tenant_id_col()
    occurred_at: Mapped[datetime] = created_at_col()
    actor_type: Mapped[str] = mapped_column(Text, nullable=False)
    actor_id: Mapped[str] = mapped_column(Text, nullable=False)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    entity_type: Mapped[str] = mapped_column(Text, nullable=False)
    entity_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    details: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    request_id: Mapped[str | None] = mapped_column(Text)


# --- 7. AI retrieval ---------------------------------------------------------------


class KnowledgeChunk(Base):
    """Syllabus, textbook, notes and resource passages for rubric drafting and remediation."""

    __tablename__ = "knowledge_chunks"
    __table_args__ = (
        tenant_unique("knowledge_chunks"),
        tenant_fk("knowledge_chunks", "subject_id", "subjects"),
        one_of("source_kind", v.KNOWLEDGE_SOURCES),
        Index(
            "ix_knowledge_chunks_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    tenant_id: Mapped[uuid.UUID] = tenant_id_col()
    subject_id: Mapped[uuid.UUID | None] = ref(nullable=True)
    source_kind: Mapped[str] = mapped_column(Text, nullable=False)
    source_ref: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str | None] = mapped_column(Text)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    embedding: Mapped[Any | None] = mapped_column(Vector(v.EMBEDDING_DIMENSIONS), nullable=True)
    metadata_: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = created_at_col()


# Tables that get tenant row-level security (all except the tenant root itself,
# which is protected on its own id).
TENANT_TABLES: tuple[str, ...] = tuple(
    t.name for t in Base.metadata.sorted_tables if "tenant_id" in t.columns
)

APPEND_ONLY_TABLES: tuple[str, ...] = (
    "model_calls",
    "transcriptions",
    "grade_attempts",
    "answer_marks",
    "approvals",
    "audit_events",
)
