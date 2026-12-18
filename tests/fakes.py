"""Test doubles."""

from app.services.llm.base import LLMResponse


class ScriptedLLM:
    """A fake LLM that returns pre-written responses in order and records every call.

    Each step is a reply string, an LLMResponse (e.g. with tool calls), an exception to raise, or a
    function that receives the messages and returns one of those (to reply using a real tool
    result, such as a newly created ticket ID).
    This makes agent tests deterministic: no network, no API key, no randomness.
    """

    def __init__(self, *steps, name: str = "scripted") -> None:
        self.name = name
        self.steps = list(steps)
        self.calls: list[dict] = []

    def complete(self, messages, tools=None, tool_choice="auto"):
        self.calls.append({"messages": list(messages), "tools": tools, "tool_choice": tool_choice})
        if not self.steps:
            raise AssertionError("ScriptedLLM ran out of scripted steps")
        step = self.steps.pop(0)
        if callable(step):
            step = step(list(messages))
        if isinstance(step, Exception):
            raise step
        if isinstance(step, str):
            return LLMResponse(content=step, finish_reason="stop")
        return step

    def roles(self, call_index: int) -> list[str]:
        return [m.role for m in self.calls[call_index]["messages"]]
