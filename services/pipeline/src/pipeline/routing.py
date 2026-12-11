"""Which models grade a question, and what happens to the result.

Pure functions: no I/O, fully unit-tested. The order of the rules matters and is
the policy itself, so it is written out step by step.
"""

from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from pipeline.policy import Policy
from pipeline.schemas import AdjudicationResult, GradeResult, QuestionIn

Outcome = Literal["auto_final", "adjudicate", "review"]
ReviewReason = Literal["disagreement", "low_confidence", "illegible", "out_of_rubric", "diagram"]


@dataclass(frozen=True)
class GraderAliases:
    a: str
    b: str


def grader_aliases(question: QuestionIn) -> GraderAliases:
    tier = question.difficulty_tier
    return GraderAliases(a=f"grader-a-{tier}", b=f"grader-b-{tier}")


@dataclass(frozen=True)
class Decision:
    outcome: Outcome
    reason: ReviewReason | None = None
    marks: Decimal | None = None
    use_attempt: Literal["a", "b"] | None = None  # which grade attempt the mark rests on


def decide(
    question: QuestionIn,
    a: GradeResult,
    b: GradeResult,
    transcription_confidence: float,
    policy: Policy,
) -> Decision:
    # 1. Question types a human always checks (phase 1: diagrams).
    if question.question_type in policy.always_review_types:
        return Decision("review", reason="diagram")
    # 2. We are not sure we read the answer correctly.
    if transcription_confidence < policy.min_transcription_confidence:
        return Decision("review", reason="illegible")
    # 3. A grader saw something the rubric does not cover: a teacher's call.
    if a.out_of_rubric or b.out_of_rubric:
        return Decision("review", reason="out_of_rubric")
    # 4. Graders disagree: ask the adjudicator.
    tolerance = policy.agreement_tolerance.for_question(question.max_marks)
    if abs(a.total_marks - b.total_marks) > tolerance:
        return Decision("adjudicate")
    # 5. They agree, but at least one is unsure.
    if min(a.confidence, b.confidence) < policy.min_grader_confidence:
        return Decision("review", reason="low_confidence")
    # 6. Agreement with confidence.
    if policy.agreed_mark == "mean":
        mean = ((a.total_marks + b.total_marks) / 2).quantize(Decimal("0.01"))
        return Decision("auto_final", marks=mean, use_attempt="a")
    if a.total_marks <= b.total_marks:
        return Decision("auto_final", marks=a.total_marks, use_attempt="a")
    return Decision("auto_final", marks=b.total_marks, use_attempt="b")


def decide_after_adjudication(
    question: QuestionIn, result: AdjudicationResult, policy: Policy
) -> Decision:
    if (
        result.decision == "decided"
        and result.confidence >= policy.min_adjudicator_confidence
        and result.marks <= question.max_marks
    ):
        return Decision("auto_final", marks=result.marks.quantize(Decimal("0.01")))
    return Decision("review", reason="disagreement")
