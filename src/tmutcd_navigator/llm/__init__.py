"""LLM access: the Bedrock Mantle client with locked sampling, and a scripted fake for tests."""

from tmutcd_navigator.llm.client import MantleClient, Reply, ToolCall, Usage
from tmutcd_navigator.llm.fake import FakeClient

__all__ = ["FakeClient", "MantleClient", "Reply", "ToolCall", "Usage"]
