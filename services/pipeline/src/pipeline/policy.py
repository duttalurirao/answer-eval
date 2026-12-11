"""Load the marking policy: pipeline defaults overridden by the exam's approved policy."""

from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field

POLICY_PATH = Path(__file__).with_name("policy.yaml")


class Tolerance(BaseModel):
    up_to_5_marks: Decimal = Field(ge=0)
    above_5_marks: Decimal = Field(ge=0)

    def for_question(self, max_marks: Decimal) -> Decimal:
        return self.up_to_5_marks if max_marks <= 5 else self.above_5_marks


class Redact(BaseModel):
    first_page_top_band: float = Field(ge=0, le=0.5)
    other_pages_top_band: float = Field(ge=0, le=0.5)


class Policy(BaseModel):
    agreement_tolerance: Tolerance
    agreed_mark: Literal["lower", "mean"]
    min_grader_confidence: float = Field(ge=0, le=1)
    min_transcription_confidence: float = Field(ge=0, le=1)
    min_adjudicator_confidence: float = Field(ge=0, le=1)
    always_review_types: list[str]
    redact: Redact
    max_image_side_px: int = Field(ge=256)


def load_policy(exam_profile: dict[str, Any] | None = None) -> Policy:
    """Defaults from policy.yaml, with the exam policy's keys laid over them."""
    data: dict[str, Any] = yaml.safe_load(POLICY_PATH.read_text())
    for key, value in (exam_profile or {}).items():
        if key in Policy.model_fields:
            data[key] = value
    return Policy.model_validate(data)
