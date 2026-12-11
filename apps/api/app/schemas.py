"""Request and response models: the API contract (published at /docs)."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Marks = Annotated[Decimal, Field(ge=0, max_digits=6, decimal_places=2)]
PositiveMarks = Annotated[Decimal, Field(gt=0, max_digits=6, decimal_places=2)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]

ExamKind = Literal["unit_test", "internal", "mid_term", "term_end", "mock", "external"]
QuestionType = Literal[
    "objective", "short_answer", "long_answer", "numerical", "derivation", "diagram", "essay"
]
Tier = Literal["easy", "medium", "hard"]


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# --- Me -------------------------------------------------------------------


class RoleOut(BaseModel):
    role: str
    scope_type: str
    scope_id: uuid.UUID


class MeOut(BaseModel):
    user_id: uuid.UUID
    tenant_id: uuid.UUID
    full_name: str
    email: str
    roles: list[RoleOut]


# --- Exams and questions ----------------------------------------------------


class ExamCreate(BaseModel):
    institution_id: uuid.UUID
    subject_id: uuid.UUID
    unit_id: uuid.UUID | None = None
    marking_policy_id: uuid.UUID | None = None
    name: Name
    kind: ExamKind
    held_on: date | None = None
    max_marks: PositiveMarks


class ExamOut(ORM):
    id: uuid.UUID
    institution_id: uuid.UUID
    subject_id: uuid.UUID
    unit_id: uuid.UUID | None
    marking_policy_id: uuid.UUID | None
    name: str
    kind: str
    held_on: date | None
    max_marks: Decimal
    status: str
    created_at: datetime


class QuestionCreate(BaseModel):
    label: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20)]
    position: Annotated[int, Field(ge=1)]
    prompt_text: str | None = None
    max_marks: PositiveMarks
    question_type: QuestionType
    difficulty_tier: Tier
    choice_group: str | None = None
    parent_question_id: uuid.UUID | None = None


class QuestionOut(ORM):
    id: uuid.UUID
    exam_id: uuid.UUID
    parent_question_id: uuid.UUID | None
    label: str
    position: int
    prompt_text: str | None
    max_marks: Decimal
    question_type: str
    difficulty_tier: str
    choice_group: str | None


# --- Rubrics --------------------------------------------------------------------


class RubricItemIn(BaseModel):
    concept: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    description: str | None = None
    marks: Marks
    acceptable_alternatives: list[str] = []
    common_misconceptions: list[str] = []
    is_mandatory: bool = False


class RubricCreate(BaseModel):
    model_answer: str | None = None
    items: Annotated[list[RubricItemIn], Field(min_length=1)]


class RubricItemOut(ORM):
    id: uuid.UUID
    position: int
    concept: str
    description: str | None
    marks: Decimal
    acceptable_alternatives: list[str]
    common_misconceptions: list[str]
    is_mandatory: bool


class RubricOut(ORM):
    id: uuid.UUID
    question_id: uuid.UUID
    version: int
    status: str
    source: str
    model_answer: str | None
    approved_by_user_id: uuid.UUID | None
    approved_at: datetime | None
    items: list[RubricItemOut]


# --- Scripts and pages ------------------------------------------------------------


class ScriptCreate(BaseModel):
    student_id: uuid.UUID
    booklet_code: str | None = None
    expected_page_count: Annotated[int, Field(ge=1, le=200)] | None = None


class PageOut(ORM):
    id: uuid.UUID
    page_number: int
    storage_key: str
    sha256: str
    status: str
    created_at: datetime


class ScriptOut(ORM):
    id: uuid.UUID
    exam_id: uuid.UUID
    student_id: uuid.UUID
    booklet_code: str | None
    expected_page_count: int | None
    status: str
    pages: list[PageOut] = []

    @model_validator(mode="after")
    def _sort_pages(self) -> "ScriptOut":
        self.pages.sort(key=lambda p: (p.page_number, p.created_at))
        return self


class EvaluationStarted(BaseModel):
    script_id: uuid.UUID
    workflow_id: str
