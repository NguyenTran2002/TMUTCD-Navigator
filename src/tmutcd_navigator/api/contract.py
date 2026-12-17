"""The chat API's wire contract: the event and request models, versioned.

The Pydantic models here are the single source of truth. tools/export_contract.py
renders them into web/src/api/contract.schema.json and web/src/api/contract.ts,
so the frontend is typed from what the API actually emits.
"""

from typing import Literal

from pydantic import BaseModel, TypeAdapter, field_validator

CONTRACT_VERSION = "v0"


class Span(BaseModel):
    """Where a cited chunk sits in the PDF: 1-based page and a box in PDF points."""

    page: int
    bbox: list[float]

    @field_validator("bbox")
    @classmethod
    def _exactly_four(cls, v: list[float]) -> list[float]:
        if len(v) != 4:
            msg = "bbox is [x0, y0, x1, y1]: exactly four numbers"
            raise ValueError(msg)
        return v


class Usage(BaseModel):
    """Token usage and cost of one chat run."""

    input_tokens: int
    output_tokens: int
    cost_usd: float


class RunStarted(BaseModel):
    """One chat run, identified by a fresh id per request."""

    type: Literal["run_started"]
    run_id: str


class Step(BaseModel):
    """One unit of work while the answer is produced.

    Tool calls and subagent lanes both fit here: a subagent lane carries a
    parent_id, plain remarks carry kind="note".
    """

    type: Literal["step"]
    step_id: str
    parent_id: str | None
    kind: Literal["tool", "subagent", "note"]
    title: str
    status: Literal["running", "done", "error"]
    detail: str | None = None


class AnswerDelta(BaseModel):
    """A piece of the answer as it is written; may carry [[id]] citation markers."""

    type: Literal["answer_delta"]
    text: str


class Citation(BaseModel):
    """One citation resolved to real manual content, one per cited id."""

    type: Literal["citation"]
    id: str
    label: str
    ptype: str | None
    page_label: str
    pdf_page: int
    spans: list[Span]
    text: str


class Done(BaseModel):
    """The run finished."""

    type: Literal["done"]
    usage: Usage


class ErrorEvent(BaseModel):
    """The run failed; the stream ends with this event."""

    type: Literal["error"]
    message: str


ChatEvent = RunStarted | Step | AnswerDelta | Citation | Done | ErrorEvent


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str
    image: str | None = None  # base64 JPEG, when the user attached a photo


class ChatRequest(BaseModel):
    messages: list[ChatMessage]
    mode: str | None = None


event_adapter = TypeAdapter(ChatEvent)
request_adapter = TypeAdapter(ChatRequest)
