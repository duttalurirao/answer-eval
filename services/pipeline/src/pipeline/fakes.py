"""Scripted model responses for LLM_MODE=fake: exercise the whole pipeline at zero cost.

The fake transcriber 'reads' a plausible answer for every question on page 1; the
fake graders award most of each rubric item, so marks are agreed and auto-finalised.
Tests build their own fakes to force disagreements, failures and low confidence.
"""

import json
import re
from decimal import Decimal

from gateway import FakeProvider, LLMRequest

_LABEL_LINE = re.compile(r"^(\S+): ", re.MULTILINE)
_RUBRIC_LINE = re.compile(r"^(\d+)\. .*\[(\d+(?:\.\d+)?)\]", re.MULTILINE)


def fake_transcribe(request: LLMRequest) -> str:
    questions_block = request.text.split("Transcribe every answer")[0]
    labels = _LABEL_LINE.findall(questions_block)
    answers = [
        {
            "question_label": label,
            "text": f"(fake transcription for question {label})",
            "confidence": 0.95,
            "illegible_spans": [],
            "bbox": {"x": 0.05, "y": 0.2 + 0.1 * i, "w": 0.9, "h": 0.08},
            "struck_out": False,
        }
        for i, label in enumerate(labels)
    ]
    return json.dumps({"page_readable": True, "answers": answers})


def fake_grade(request: LLMRequest, fraction: Decimal = Decimal("1")) -> str:
    items = []
    for position, marks in _RUBRIC_LINE.findall(request.text):
        given = (Decimal(marks) * fraction).quantize(Decimal("0.5"))
        items.append(
            {
                "position": int(position),
                "status": "met" if given == Decimal(marks) else "partial",
                "marks": str(given),
                "evidence": "(fake)",
            }
        )
    total = sum((Decimal(i["marks"]) for i in items), Decimal(0))
    return json.dumps(
        {
            "items": items,
            "total_marks": str(total),
            "confidence": 0.9,
            "out_of_rubric": False,
            "rationale": "(fake grader)",
        }
    )


def fake_adjudicate(request: LLMRequest) -> str:
    return json.dumps(
        {"decision": "uncertain", "marks": 0, "confidence": 0.5, "rationale": "(fake adjudicator)"}
    )


def demo_fake_provider() -> FakeProvider:
    return FakeProvider(
        {"transcribe": fake_transcribe, "grade": fake_grade, "adjudicate": fake_adjudicate}
    )
