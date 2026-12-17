"""Tests for the Mantle LLM client and its fake. Everything runs on a mock transport: no network."""

import json

import httpx2
import pytest

from tmutcd_navigator.llm import FakeClient, MantleClient, Reply, ToolCall, Usage
from tmutcd_navigator.llm.client import MANTLE_URL, MODEL

TEST_KEY = "test-key-do-not-leak"


def _completion(
    content: str | None,
    tool_calls: tuple[tuple[str, str, str], ...] = (),
    finish_reason: str = "stop",
    prompt_tokens: int = 10,
    completion_tokens: int = 5,
) -> dict:
    message: dict = {"role": "assistant", "content": content}
    if tool_calls:
        message["tool_calls"] = [
            {"id": call_id, "type": "function", "function": {"name": name, "arguments": args}}
            for call_id, name, args in tool_calls
        ]
    return {
        "id": "chatcmpl-1",
        "object": "chat.completion",
        "created": 0,
        "model": MODEL,
        "choices": [{"index": 0, "finish_reason": finish_reason, "message": message}],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        },
    }


def _mock_client(captured: dict, payload: dict) -> MantleClient:
    def handler(request: httpx2.Request) -> httpx2.Response:
        captured["url"] = str(request.url)
        captured["authorization"] = request.headers.get("authorization")
        captured["body"] = json.loads(request.content)
        return httpx2.Response(200, json=payload)

    transport = httpx2.MockTransport(handler)
    return MantleClient(TEST_KEY, http_client=httpx2.Client(transport=transport))


def test_completion_goes_to_mantle_with_locked_sampling():
    captured: dict = {}
    client = _mock_client(captured, _completion("a stop bar keeps you out"))

    reply = client.complete([{"role": "user", "content": "what is a work zone?"}])

    assert captured["url"] == f"{MANTLE_URL}/chat/completions"
    assert captured["authorization"] == f"Bearer {TEST_KEY}"
    body = captured["body"]
    assert body["model"] == MODEL
    assert body["temperature"] == 1.0
    assert body["top_p"] == 0.95
    assert body["top_k"] == 64
    assert body["max_tokens"] == 1024
    assert body["messages"] == [{"role": "user", "content": "what is a work zone?"}]
    assert "tools" not in body
    assert "response_format" not in body
    assert reply.text == "a stop bar keeps you out"
    assert reply.tool_calls == []
    assert reply.finish_reason == "stop"
    assert reply.usage == Usage(10, 5, 10 * 0.14 / 1e6 + 5 * 0.40 / 1e6)


def test_cost_scales_with_usage():
    captured: dict = {}
    client = _mock_client(
        captured,
        _completion("ok", prompt_tokens=1_000_000, completion_tokens=1_000_000),
    )

    reply = client.complete([{"role": "user", "content": "q"}])

    assert reply.usage.input_tokens == 1_000_000
    assert reply.usage.output_tokens == 1_000_000
    assert reply.usage.cost_usd == pytest.approx(0.54)


def test_tool_calls_are_parsed():
    captured: dict = {}
    client = _mock_client(
        captured,
        _completion(
            None,
            tool_calls=(
                ("call_1", "lookup_section", '{"section": "2B"}'),
                ("call_2", "lookup_section", '{"section": "3A"}'),
            ),
            finish_reason="tool_calls",
        ),
    )

    reply = client.complete(
        [{"role": "user", "content": "q"}],
        tools=[{"type": "function", "function": {"name": "lookup_section"}}],
    )

    assert captured["body"]["tools"] == [
        {"type": "function", "function": {"name": "lookup_section"}}
    ]
    assert [tc.id for tc in reply.tool_calls] == ["call_1", "call_2"]
    assert [tc.name for tc in reply.tool_calls] == ["lookup_section", "lookup_section"]
    assert reply.tool_calls[0].arguments == {"section": "2B"}
    assert reply.tool_calls[1].arguments == {"section": "3A"}
    assert reply.text is None
    assert reply.finish_reason == "tool_calls"


def test_unparsable_tool_arguments_are_kept_as_raw():
    captured: dict = {}
    client = _mock_client(
        captured,
        _completion(
            None,
            tool_calls=(("call_1", "lookup_section", "{not valid json"),),
            finish_reason="tool_calls",
        ),
    )

    reply = client.complete([{"role": "user", "content": "q"}])

    assert reply.tool_calls[0].arguments == {"_raw": "{not valid json"}


def test_trailing_eos_tokens_are_stripped():
    captured: dict = {}
    client = _mock_client(captured, _completion("Section 2B applies.<eos>"))
    assert client.complete([{"role": "user", "content": "q"}]).text == "Section 2B applies."

    captured: dict = {}
    client = _mock_client(captured, _completion("done<end_of_turn>"))
    assert client.complete([{"role": "user", "content": "q"}]).text == "done"


def test_eos_only_text_becomes_none_with_tool_calls():
    captured: dict = {}
    client = _mock_client(
        captured,
        _completion(
            "<eos>",
            tool_calls=(("call_1", "lookup_section", "{}"),),
            finish_reason="tool_calls",
        ),
    )

    reply = client.complete([{"role": "user", "content": "q"}])

    assert reply.text is None
    assert len(reply.tool_calls) == 1


def test_response_format_is_forwarded():
    captured: dict = {}
    client = _mock_client(captured, _completion("ok"))

    client.complete([{"role": "user", "content": "q"}], response_format={"type": "json_object"})

    assert captured["body"]["response_format"] == {"type": "json_object"}


def test_from_env_raises_when_key_missing(monkeypatch):
    monkeypatch.delenv("AWS_BEARER_TOKEN_BEDROCK", raising=False)

    with pytest.raises(RuntimeError, match="AWS_BEARER_TOKEN_BEDROCK is not set"):
        MantleClient.from_env()


def test_from_env_raises_when_key_empty(monkeypatch):
    monkeypatch.setenv("AWS_BEARER_TOKEN_BEDROCK", "")

    with pytest.raises(RuntimeError, match="AWS_BEARER_TOKEN_BEDROCK is not set"):
        MantleClient.from_env()


def test_from_env_builds_client_when_key_is_set(monkeypatch):
    monkeypatch.setenv("AWS_BEARER_TOKEN_BEDROCK", TEST_KEY)

    client = MantleClient.from_env()

    assert "do-not-leak" not in repr(client)


def test_key_value_never_appears_in_repr():
    client = MantleClient(TEST_KEY)

    assert TEST_KEY not in repr(client)
    assert TEST_KEY not in str(client)
    assert MODEL in repr(client)


def test_fake_client_returns_replies_in_order_and_records_calls():
    first = Reply("one", [], Usage(1, 2, 0.0), "stop")
    second = Reply(None, [ToolCall("c", "f", {"x": 1})], Usage(3, 4, 0.0), "tool_calls")
    fake = FakeClient([first, second])

    assert fake.complete([{"role": "user", "content": "1"}]).text == "one"
    got = fake.complete(
        [{"role": "user", "content": "2"}],
        tools=[{"type": "function"}],
        response_format={"type": "json_object"},
        max_tokens=7,
    )

    assert got is second
    assert fake.calls == [
        {
            "messages": [{"role": "user", "content": "1"}],
            "tools": None,
            "response_format": None,
            "max_tokens": 1024,
        },
        {
            "messages": [{"role": "user", "content": "2"}],
            "tools": [{"type": "function"}],
            "response_format": {"type": "json_object"},
            "max_tokens": 7,
        },
    ]


def test_fake_client_raises_when_script_is_exhausted():
    fake = FakeClient([Reply("one", [], Usage(1, 1, 0.0), "stop")])
    fake.complete([{"role": "user", "content": "1"}])

    with pytest.raises(RuntimeError, match="out of scripted replies"):
        fake.complete([{"role": "user", "content": "2"}])
