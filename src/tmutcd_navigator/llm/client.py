"""Client for Gemma 4 31B on Bedrock Mantle (OpenAI-compatible endpoint).

The sampling recipe is locked in this module so no caller can drift from it.
The API key never appears in errors, logs or repr.
"""

import json
import os
from dataclasses import dataclass

import httpx2
from openai import OpenAI

MODEL = "google.gemma-4-31b"
MANTLE_URL = "https://bedrock-mantle.us-east-1.api.aws/openai/v1"
TEMPERATURE = 1.0
TOP_P = 0.95
TOP_K = 64
TIMEOUT_S = 60
MAX_RETRIES = 1
PRICE_IN = 0.14  # USD per 1M input tokens
PRICE_OUT = 0.40  # USD per 1M output tokens

# Control tokens Gemma sometimes leaks into the end of its text.
_TRAILING_TOKENS = ("<end_of_turn>", "<eos>")


@dataclass(frozen=True)
class Usage:
    """Tokens and cost of one completion."""

    input_tokens: int
    output_tokens: int
    cost_usd: float


@dataclass(frozen=True)
class ToolCall:
    """One tool call requested by the model."""

    id: str
    name: str
    arguments: dict


@dataclass
class Reply:
    """A completed chat turn: text, tool calls, usage and how the model stopped."""

    text: str | None
    tool_calls: list[ToolCall]
    usage: Usage
    finish_reason: str


def _cost_usd(input_tokens: int, output_tokens: int) -> float:
    return input_tokens * PRICE_IN / 1_000_000 + output_tokens * PRICE_OUT / 1_000_000


def _clean_text(text: str | None) -> str | None:
    """Strip trailing control tokens the model leaks; text left empty is None."""
    if text is None:
        return None
    text = text.rstrip()
    while True:
        for token in _TRAILING_TOKENS:
            if text.endswith(token):
                text = text[: -len(token)].rstrip()
                break
        else:
            return text or None


def _parse_arguments(raw: str) -> dict:
    """Tool arguments arrive as a JSON string; unparsable ones are kept verbatim."""
    try:
        parsed = json.loads(raw)
    except ValueError:
        return {"_raw": raw}
    if not isinstance(parsed, dict):
        return {"_raw": raw}
    return parsed


class MantleClient:
    """Calls Gemma 4 31B through Bedrock Mantle with the locked sampling recipe."""

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = MANTLE_URL,
        model: str = MODEL,
        http_client: httpx2.Client | None = None,
    ) -> None:
        self._base_url = base_url
        self._model = model
        self._client = OpenAI(
            api_key=api_key,
            base_url=base_url,
            timeout=TIMEOUT_S,
            max_retries=MAX_RETRIES,
            http_client=http_client,
        )

    @classmethod
    def from_env(cls, **kwargs) -> "MantleClient":
        """Build a client from AWS_BEARER_TOKEN_BEDROCK; the only place it is read."""
        api_key = os.environ.get("AWS_BEARER_TOKEN_BEDROCK", "")
        if not api_key:
            raise RuntimeError(
                "AWS_BEARER_TOKEN_BEDROCK is not set or is empty; "
                "export the Bedrock API key before building the client"
            )
        return cls(api_key, **kwargs)

    def complete(
        self,
        messages: list[dict],
        tools: list[dict] | None = None,
        response_format: dict | None = None,
        max_tokens: int = 1024,
    ) -> Reply:
        """Run one chat completion; returns text and/or tool calls plus usage."""
        # The SDK would serialize an explicit None as null in the JSON body,
        # so omitted parameters are left out of the call entirely.
        completion = self._client.chat.completions.create(
            model=self._model,
            messages=messages,
            temperature=TEMPERATURE,
            top_p=TOP_P,
            max_tokens=max_tokens,
            extra_body={"top_k": TOP_K},
            **({"tools": tools} if tools is not None else {}),
            **({"response_format": response_format} if response_format is not None else {}),
        )
        choice = completion.choices[0]
        message = choice.message
        tool_calls = [
            ToolCall(tc.id, tc.function.name, _parse_arguments(tc.function.arguments))
            for tc in (message.tool_calls or [])
        ]
        usage = completion.usage
        return Reply(
            text=_clean_text(message.content),
            tool_calls=tool_calls,
            usage=Usage(
                input_tokens=usage.prompt_tokens if usage else 0,
                output_tokens=usage.completion_tokens if usage else 0,
                cost_usd=_cost_usd(
                    usage.prompt_tokens if usage else 0,
                    usage.completion_tokens if usage else 0,
                ),
            ),
            finish_reason=choice.finish_reason,
        )

    def __repr__(self) -> str:
        return f"MantleClient(model={self._model!r}, base_url={self._base_url!r})"
