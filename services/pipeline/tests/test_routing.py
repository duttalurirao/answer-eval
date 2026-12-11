"""The routing rules, case by case. These ARE the marking policy."""

from decimal import Decimal

import pytest

from pipeline.policy import load_policy
from pipeline.routing import decide, decide_after_adjudication, grader_aliases
from pipeline.schemas import AdjudicationResult, GradeResult, QuestionIn, RubricItemIn

POLICY = load_policy()


def question(max_marks: str = "5", qtype: str = "short_answer", tier: str = "easy") -> QuestionIn:
    return QuestionIn(
        label="1",
        prompt_text="Q",
        max_marks=Decimal(max_marks),
        question_type=qtype,
        difficulty_tier=tier,  # type: ignore[arg-type]
        model_answer=None,
        rubric=[RubricItemIn(position=1, concept="c", marks=Decimal(max_marks))],
    )


def grade(marks: str, confidence: float = 0.9, out_of_rubric: bool = False) -> GradeResult:
    return GradeResult(
        items=[],
        total_marks=Decimal(marks),
        confidence=confidence,
        out_of_rubric=out_of_rubric,
        rationale="r",
    )


def test_aliases_follow_difficulty() -> None:
    assert grader_aliases(question(tier="hard")).a == "grader-a-hard"
    assert grader_aliases(question(tier="easy")).b == "grader-b-easy"


def test_agreement_gives_the_lower_mark() -> None:
    d = decide(question(), grade("3"), grade("3.5"), 0.95, POLICY)
    assert (d.outcome, d.marks, d.use_attempt) == ("auto_final", Decimal("3"), "a")


def test_agreement_mean_when_policy_says_so() -> None:
    policy = load_policy({"agreed_mark": "mean"})
    d = decide(question(), grade("3"), grade("3.5"), 0.95, policy)
    assert d.marks == Decimal("3.25")


@pytest.mark.parametrize(
    ("max_marks", "a", "b", "outcome"),
    [
        ("5", "3", "3.5", "auto_final"),  # 0.5 apart: within tolerance for <= 5 marks
        ("5", "3", "4", "adjudicate"),  # 1.0 apart: too far
        ("8", "5", "6", "auto_final"),  # 1.0 apart: within tolerance above 5 marks
        ("8", "5", "6.5", "adjudicate"),
    ],
)
def test_tolerance_depends_on_question_size(max_marks: str, a: str, b: str, outcome: str) -> None:
    assert decide(question(max_marks), grade(a), grade(b), 0.95, POLICY).outcome == outcome


def test_rules_apply_in_order() -> None:
    # Diagram beats everything else.
    d = decide(question(qtype="diagram"), grade("1"), grade("5"), 0.1, POLICY)
    assert (d.outcome, d.reason) == ("review", "diagram")
    # Poor reading beats disagreement.
    d = decide(question(), grade("1"), grade("5"), 0.5, POLICY)
    assert (d.outcome, d.reason) == ("review", "illegible")
    # Out-of-rubric beats disagreement.
    d = decide(question(), grade("1", out_of_rubric=True), grade("5"), 0.95, POLICY)
    assert (d.outcome, d.reason) == ("review", "out_of_rubric")
    # Agreement but low confidence.
    d = decide(question(), grade("3", 0.6), grade("3"), 0.95, POLICY)
    assert (d.outcome, d.reason) == ("review", "low_confidence")


def test_exam_policy_overrides_defaults() -> None:
    strict = load_policy({"agreement_tolerance": {"up_to_5_marks": 0, "above_5_marks": 0}})
    assert decide(question(), grade("3"), grade("3.5"), 0.95, strict).outcome == "adjudicate"


@pytest.mark.parametrize(
    ("decision", "marks", "confidence", "outcome"),
    [
        ("decided", "4", 0.9, "auto_final"),
        ("decided", "4", 0.5, "review"),  # not confident enough
        ("uncertain", "4", 0.95, "review"),
        ("decided", "9", 0.95, "review"),  # above the question's marks
    ],
)
def test_after_adjudication(decision: str, marks: str, confidence: float, outcome: str) -> None:
    result = AdjudicationResult(
        decision=decision,  # type: ignore[arg-type]
        marks=Decimal(marks),
        confidence=confidence,
        rationale="r",
    )
    assert decide_after_adjudication(question(), result, POLICY).outcome == outcome
