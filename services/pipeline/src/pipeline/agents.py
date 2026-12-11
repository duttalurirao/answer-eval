"""Agents: one model call each, typed in and out, checked against the rubric.

An agent returns (parsed result, AgentCall). The AgentCall carries everything
needed for the model_calls audit row, whether the call succeeded or not.
"""

import json
import re
from dataclasses import dataclass
from decimal import Decimal

from pydantic import BaseModel, ValidationError

from gateway import Gateway, ImagePart, LLMRequest, LLMResponse, ProviderError
from pipeline.prompts import RenderedPrompt, render
from pipeline.schemas import (
    AdjudicationResult,
    GradeResult,
    InvalidModelOutputError,
    QuestionIn,
    TranscriptionResult,
)

PROMPT_VERSIONS = {"transcribe": "v1", "grade": "v1", "adjudicate": "v1"}
_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE)


@dataclass
class AgentCall:
    """What happened on one model call, for the model_calls row."""

    agent: str
    alias: str
    prompt: RenderedPrompt
    response: LLMResponse | None
    outcome: str  # success | error | timeout | refused
    error_code: str | None = None
    raw_output: str | None = None


class AgentError(Exception):
    def __init__(self, call: AgentCall, message: str) -> None:
        super().__init__(message)
        self.call = call


def parse_json[T: BaseModel](text: str, model: type[T]) -> T:
    cleaned = _FENCE.sub("", text.strip())
    try:
        return model.model_validate(json.loads(cleaned))
    except (json.JSONDecodeError, ValidationError) as err:
        raise InvalidModelOutputError(f"{model.__name__}: {err}") from err


async def _run[T: BaseModel](
    gateway: Gateway,
    agent: str,
    alias: str,
    prompt: RenderedPrompt,
    images: list[ImagePart],
    model: type[T],
    max_output_tokens: int,
) -> tuple[T, AgentCall]:
    request = LLMRequest(
        alias=alias,
        purpose=agent,
        system=prompt.system,
        text=prompt.user,
        images=images,
        max_output_tokens=max_output_tokens,
    )
    try:
        response = await gateway.complete(request)
    except ProviderError as err:
        outcome = (
            "timeout" if err.code == "timeout" else "refused" if err.code == "refused" else "error"
        )
        raise AgentError(
            AgentCall(agent, alias, prompt, None, outcome, err.code), str(err)
        ) from err
    call = AgentCall(agent, alias, prompt, response, "success", raw_output=response.text)
    try:
        return parse_json(response.text, model), call
    except InvalidModelOutputError as err:
        call.outcome, call.error_code = "error", "invalid_output"
        raise AgentError(call, str(err)) from err


# --- Transcription ----------------------------------------------------------------


async def transcribe_page(
    gateway: Gateway, image: ImagePart, question_labels: dict[str, str], alias: str = "transcriber"
) -> tuple[TranscriptionResult, AgentCall]:
    questions = "\n".join(f"{label}: {text}" for label, text in question_labels.items())
    prompt = render("transcribe", PROMPT_VERSIONS["transcribe"], questions=questions)
    return await _run(gateway, "transcribe", alias, prompt, [image], TranscriptionResult, 8192)


# --- Grading ------------------------------------------------------------------------


def _rubric_lines(question: QuestionIn) -> str:
    lines = []
    for item in question.rubric:
        extra = ""
        if item.acceptable_alternatives:
            extra += f"; also accept: {', '.join(item.acceptable_alternatives)}"
        if item.common_misconceptions:
            extra += f"; watch for: {', '.join(item.common_misconceptions)}"
        lines.append(f"{item.position}. {item.concept} [{item.marks}]{extra}")
    return "\n".join(lines)


def check_grade(question: QuestionIn, result: GradeResult) -> None:
    """Reject grades that break the rubric's arithmetic. Never 'fix' them silently."""
    limits = {item.position: item.marks for item in question.rubric}
    seen = [i.position for i in result.items]
    if sorted(seen) != sorted(limits):
        raise InvalidModelOutputError(
            f"Graded items {seen} do not match rubric items {sorted(limits)}"
        )
    for item in result.items:
        if item.marks > limits[item.position]:
            raise InvalidModelOutputError(
                f"Item {item.position} given {item.marks} > {limits[item.position]}"
            )
    if sum((i.marks for i in result.items), Decimal(0)) != result.total_marks:
        raise InvalidModelOutputError("total_marks is not the sum of item marks")
    if result.total_marks > question.max_marks:
        raise InvalidModelOutputError("total_marks exceeds the question's max_marks")


async def grade_answer(
    gateway: Gateway, alias: str, question: QuestionIn, answer_text: str
) -> tuple[GradeResult, AgentCall]:
    prompt = render(
        "grade",
        PROMPT_VERSIONS["grade"],
        label=question.label,
        max_marks=question.max_marks,
        prompt=question.prompt_text or "(question text not provided)",
        model_answer=question.model_answer or "(none)",
        rubric=_rubric_lines(question),
        answer=answer_text,
    )
    result, call = await _run(gateway, "grade", alias, prompt, [], GradeResult, 4096)
    try:
        check_grade(question, result)
    except InvalidModelOutputError as err:
        call.outcome, call.error_code = "error", "invalid_output"
        raise AgentError(call, str(err)) from err
    return result, call


async def adjudicate(
    gateway: Gateway,
    question: QuestionIn,
    answer_text: str,
    a: GradeResult,
    b: GradeResult,
    alias: str = "adjudicator",
) -> tuple[AdjudicationResult, AgentCall]:
    prompt = render(
        "adjudicate",
        PROMPT_VERSIONS["adjudicate"],
        label=question.label,
        max_marks=question.max_marks,
        prompt=question.prompt_text or "(question text not provided)",
        rubric=_rubric_lines(question),
        answer=answer_text,
        a_marks=a.total_marks,
        a_rationale=a.rationale,
        b_marks=b.total_marks,
        b_rationale=b.rationale,
    )
    return await _run(gateway, "adjudicate", alias, prompt, [], AdjudicationResult, 2048)
