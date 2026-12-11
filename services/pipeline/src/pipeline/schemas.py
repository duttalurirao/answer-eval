"""Typed contracts for agent inputs and outputs (CLAUDE.md: no free-form text between agents).

Model output is parsed into these models; anything that does not fit is treated
as a failed call and the answer goes to a human.
"""

from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Unit = Annotated[float, Field(ge=0, le=1)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)


# --- Transcription ----------------------------------------------------------


class BBox(Strict):
    """Normalised to the page: 0-1 from the top-left corner."""

    x: Unit
    y: Unit
    w: Unit
    h: Unit


class TranscribedAnswer(Strict):
    question_label: str
    text: str
    confidence: Unit
    illegible_spans: list[str] = []
    bbox: BBox
    struck_out: bool = False


class TranscriptionResult(Strict):
    page_readable: bool
    answers: list[TranscribedAnswer]


# --- Grading -------------------------------------------------------------------


class ItemResult(Strict):
    position: int = Field(ge=1)
    status: Literal["met", "partial", "missing"]
    marks: Decimal = Field(ge=0)
    evidence: str


class GradeResult(Strict):
    items: list[ItemResult]
    total_marks: Decimal = Field(ge=0)
    confidence: Unit
    out_of_rubric: bool = False
    rationale: str

    @field_validator("total_marks", mode="after")
    @classmethod
    def _two_places(cls, value: Decimal) -> Decimal:
        return value.quantize(Decimal("0.01"))


class AdjudicationResult(Strict):
    decision: Literal["decided", "uncertain"]
    marks: Decimal = Field(ge=0)
    confidence: Unit
    rationale: str


# --- Pipeline inputs (what agents receive; never student identity) ------------------


class RubricItemIn(Strict):
    position: int
    concept: str
    marks: Decimal
    acceptable_alternatives: list[str] = []
    common_misconceptions: list[str] = []


class QuestionIn(Strict):
    label: str
    prompt_text: str | None
    max_marks: Decimal
    question_type: str
    difficulty_tier: Literal["easy", "medium", "hard"]
    model_answer: str | None
    rubric: list[RubricItemIn]


class InvalidModelOutputError(Exception):
    """The model answered, but not in a form we can trust."""
