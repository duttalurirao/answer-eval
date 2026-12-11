"""Unit tests: image preparation, prompt rendering, model output parsing and checks."""

import io
from decimal import Decimal

import pytest
from PIL import Image

from pipeline.agents import check_grade, parse_json
from pipeline.images import prepare_page
from pipeline.policy import load_policy
from pipeline.prompts import render
from pipeline.schemas import GradeResult, InvalidModelOutputError, QuestionIn, RubricItemIn

POLICY = load_policy()


def png(width: int = 1000, height: int = 1400, colour: str = "white") -> bytes:
    out = io.BytesIO()
    image = Image.new("RGB", (width, height), colour)
    exif = Image.Exif()
    exif[0x010F] = "PhoneMaker"  # camera make: must not survive
    image.save(out, format="PNG", exif=exif)
    return out.getvalue()


def open_image(data: bytes) -> Image.Image:
    return Image.open(io.BytesIO(data))


def test_first_page_identity_band_is_blacked_out() -> None:
    part = prepare_page(png(), page_number=1, policy=POLICY)
    image = open_image(part.data).convert("L")
    band = int(image.height * POLICY.redact.first_page_top_band)
    assert image.getpixel((image.width // 2, band // 2)) < 10  # black
    assert image.getpixel((image.width // 2, band + 20)) > 240  # untouched below


def test_other_pages_are_not_masked_by_default() -> None:
    image = open_image(prepare_page(png(), page_number=2, policy=POLICY).data).convert("L")
    assert image.getpixel((image.width // 2, 5)) > 240


def test_images_are_resized_and_metadata_stripped() -> None:
    part = prepare_page(png(4000, 3000), page_number=2, policy=POLICY)
    image = open_image(part.data)
    assert part.media_type == "image/jpeg"
    assert max(image.size) == POLICY.max_image_side_px
    assert not image.getexif()


def test_prompt_render_is_versioned_and_hashed() -> None:
    a = render(
        "grade",
        "v1",
        label="1",
        max_marks=5,
        prompt="Q",
        model_answer="-",
        rubric="1. x [5]",
        answer="ans",
    )
    b = render(
        "grade",
        "v1",
        label="1",
        max_marks=5,
        prompt="Q",
        model_answer="-",
        rubric="1. x [5]",
        answer="other",
    )
    assert a.version == "v1" and "ans" in a.user
    assert a.sha256 != b.sha256 and len(a.sha256) == 64


def test_prompt_render_fails_on_missing_value() -> None:
    with pytest.raises(KeyError):
        render("grade", "v1", label="1")


def test_parse_json_accepts_fenced_output_and_rejects_garbage() -> None:
    fenced = (
        '```json\n{"decision": "decided", "marks": 2, "confidence": 0.9, "rationale": "r"}\n```'
    )
    from pipeline.schemas import AdjudicationResult

    assert parse_json(fenced, AdjudicationResult).marks == Decimal("2")
    with pytest.raises(InvalidModelOutputError):
        parse_json("I think it deserves 3 marks.", AdjudicationResult)


QUESTION = QuestionIn(
    label="1",
    prompt_text="Q",
    max_marks=Decimal("5"),
    question_type="short_answer",
    difficulty_tier="easy",
    model_answer=None,
    rubric=[
        RubricItemIn(position=1, concept="a", marks=Decimal("2")),
        RubricItemIn(position=2, concept="b", marks=Decimal("3")),
    ],
)


def grade(items: list[tuple[int, str]], total: str) -> GradeResult:
    return GradeResult.model_validate(
        {
            "items": [
                {"position": p, "status": "met", "marks": m, "evidence": "e"} for p, m in items
            ],
            "total_marks": total,
            "confidence": 0.9,
            "rationale": "r",
        }
    )


def test_check_grade_accepts_consistent_grades() -> None:
    check_grade(QUESTION, grade([(1, "2"), (2, "1.5")], "3.5"))


@pytest.mark.parametrize(
    ("items", "total", "message"),
    [
        ([(1, "3"), (2, "1")], "4", "Item 1 given"),  # item over its marks
        ([(1, "2"), (2, "1")], "4", "not the sum"),  # arithmetic wrong
        ([(1, "2")], "2", "do not match"),  # item missing
        ([(1, "2"), (2, "1"), (3, "1")], "4", "do not match"),  # invented item
    ],
)
def test_check_grade_rejects_broken_grades(
    items: list[tuple[int, str]], total: str, message: str
) -> None:
    with pytest.raises(InvalidModelOutputError, match=message):
        check_grade(QUESTION, grade(items, total))
