"""A scripted stand-in for MantleClient, for tests that must not touch the network."""

from collections.abc import Sequence

from tmutcd_navigator.llm.client import Reply


class FakeClient:
    """Returns its scripted replies in order and records every call in .calls."""

    def __init__(self, replies: Sequence[Reply]) -> None:
        self._replies = list(replies)
        self._index = 0
        self.calls: list[dict] = []

    def complete(
        self,
        messages: list[dict],
        tools: list[dict] | None = None,
        response_format: dict | None = None,
        max_tokens: int = 1024,
    ) -> Reply:
        self.calls.append(
            {
                "messages": messages,
                "tools": tools,
                "response_format": response_format,
                "max_tokens": max_tokens,
            }
        )
        if self._index >= len(self._replies):
            raise RuntimeError(
                f"FakeClient ran out of scripted replies at call {self._index + 1} "
                f"(scripted {len(self._replies)})"
            )
        reply = self._replies[self._index]
        self._index += 1
        return reply
