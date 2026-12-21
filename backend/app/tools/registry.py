"""Tool registry and executor: the only way the LLM can make the backend do anything.

How it works:
1. Each tool is registered with a name, a description, a Pydantic model for its arguments and a
   Python handler function.
2. The registry sends the LLM a JSON schema of each tool (generated from the Pydantic model).
3. When the LLM asks for a tool, `execute()`:
   - rejects tools that were never registered (no arbitrary code, SQL or shell),
   - parses and validates the arguments with the Pydantic model,
   - runs the handler and returns a ToolResult (success data or a readable error).
4. `execute()` never raises. Every failure becomes a ToolResult(ok=False), which goes back to
   the LLM so it can tell the student honestly or ask for corrected details.

Stage 4 registers the read-only placement/FAQ tools (app/tools/knowledge_tools.py); Stage 5 adds
the ticket tools.
"""

import json
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ValidationError

from app.core.errors import AppError, clean_validation_message
from app.services.llm.base import ToolCall

logger = logging.getLogger("campusconnect.tools")

_TOOL_NAME = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


@dataclass
class ToolContext:
    """Per-turn information a tool may need. Set by the agent, never by the LLM."""

    session: Any  # ConversationSession; typed loosely to avoid an import cycle
    user_message: str = ""  # the student's message in this turn (used to check a confirmation)
    turn: int = 0  # this turn's number in the conversation (1, 2, 3...)
    input_mode: str = "text"  # "voice" when the student's message came from speech recognition


@dataclass
class ToolResult:
    ok: bool
    data: dict[str, Any] | None = None  # the full result: the page builds its cards and Sources from it
    error: str | None = None
    llm_data: dict[str, Any] | None = None  # what the model is shown now, if smaller than `data`
    history_data: dict[str, Any] | None = None  # what later turns keep, if smaller still

    def to_message_content(self) -> str:
        return self._content(self.llm_data)

    def to_history_content(self) -> str:
        """The tool result as stored in the conversation history for later turns."""
        return self._content(self.history_data if self.history_data is not None else self.llm_data)

    def _content(self, view: dict[str, Any] | None) -> str:
        if not self.ok:
            body: dict[str, Any] = {"ok": False, "error": self.error}
        else:
            body = {"ok": True, "data": view if view is not None else self.data}
        return json.dumps(body, ensure_ascii=False, default=str)


ResultView = Callable[[dict[str, Any]], dict[str, Any]]


@dataclass
class Tool:
    name: str
    description: str  # read by the LLM to decide when to call the tool
    args_model: type[BaseModel]
    handler: Callable[[BaseModel, ToolContext], dict[str, Any]]
    prompt_hint: str = ""  # one line added to the system prompt's capability list
    # Optional smaller views of a successful result, to keep requests within the provider's
    # tokens-per-minute limit: what the model sees in this turn, and what later turns keep.
    # Without them the full result is used. Ticket tools have none: their IDs must stay checkable.
    llm_view: ResultView | None = None
    history_view: ResultView | None = None


@dataclass
class ToolRegistry:
    _tools: dict[str, Tool] = field(default_factory=dict)
    _guidance: list[str] = field(default_factory=list)

    def register(self, tool: Tool) -> None:
        if not _TOOL_NAME.match(tool.name):
            raise ValueError(f"Invalid tool name: {tool.name!r}")
        if tool.name in self._tools:
            raise ValueError(f"Tool already registered: {tool.name}")
        self._tools[tool.name] = tool

    def __len__(self) -> int:
        return len(self._tools)

    def names(self) -> list[str]:
        return list(self._tools)

    def schemas(self) -> list[dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": _parameters_schema(tool.args_model),
                },
            }
            for tool in self._tools.values()
        ]

    def capability_text(self) -> str:
        if not self._tools:
            return (
                "You currently have NO tools connected. You cannot look up placement records, FAQs "
                "or existing tickets, and you cannot create support tickets. If a student needs one of "
                "these, say plainly that this feature is not available yet and suggest contacting the "
                "college's Training & Placement cell. For a support issue you may ask what the problem "
                "is and offer general tips, but make clear that no ticket has been created."
            )
        lines = ["You can use only these tools:"]
        lines += [f"- {t.name}: {t.prompt_hint or t.description}" for t in self._tools.values()]
        lines.append(
            "Anything these tools cannot do is not available in this version: say so honestly "
            "instead of pretending."
        )
        text = "\n".join(lines)
        if self._guidance:
            text += "\n\n" + "\n\n".join(self._guidance)
        return text

    def add_guidance(self, text: str) -> None:
        """Add a block of usage rules for the registered tools to the system prompt."""
        if text and text not in self._guidance:
            self._guidance.append(text)

    def execute(self, call: ToolCall, context: ToolContext) -> ToolResult:
        tool = self._tools.get(call.name)
        if tool is None:
            logger.warning("LLM requested unknown tool %r", call.name)
            available = ", ".join(self._tools) or "none"
            return ToolResult(ok=False, error=f"Unknown tool '{call.name}'. Available tools: {available}.")

        try:
            raw_args = json.loads(call.arguments or "{}")
        except json.JSONDecodeError:
            return ToolResult(ok=False, error="Tool arguments were not valid JSON.")
        if raw_args is None:  # some models send "null" for a tool without arguments
            raw_args = {}
        if not isinstance(raw_args, dict):
            return ToolResult(ok=False, error="Tool arguments must be a JSON object.")

        try:
            args = tool.args_model.model_validate(raw_args)
        except ValidationError as exc:
            issues = "; ".join(
                f"{'.'.join(str(p) for p in e['loc']) or 'arguments'}: {clean_validation_message(e['msg'])}"
                for e in exc.errors()
            )
            logger.info("Tool %s rejected invalid arguments", tool.name)
            return ToolResult(ok=False, error=f"Invalid arguments. {issues}")

        try:
            data = tool.handler(args, context)
        except AppError as exc:  # expected, user-facing failures from our services
            logger.info("Tool %s returned an error (code=%s)", tool.name, exc.code)  # code only: messages may hold user data
            return ToolResult(ok=False, error=exc.message)
        except Exception:
            logger.exception("Tool %s failed unexpectedly", tool.name)
            return ToolResult(ok=False, error="The tool failed unexpectedly, so the action was not completed.")

        logger.info("Tool %s succeeded", tool.name)
        return ToolResult(
            ok=True,
            data=data,
            llm_data=_apply_view(tool.llm_view, data, tool.name),
            history_data=_apply_view(tool.history_view, data, tool.name),
        )


def _apply_view(view: ResultView | None, data: dict[str, Any], tool_name: str) -> dict[str, Any] | None:
    """A smaller view of a result, or None (meaning: use the full result) if the view fails."""
    if view is None:
        return None
    try:
        return view(data)
    except Exception:
        logger.exception("Result view for tool %s failed; using the full result", tool_name)
        return None


def _parameters_schema(model: type[BaseModel]) -> dict[str, Any]:
    schema = _clean_schema(_inline_refs(model.model_json_schema()))
    for name, prop in list(schema.get("properties", {}).items()):
        schema["properties"][name] = _plain_optional(prop)
    # The model's class docstring is written for developers ("Used by both the REST API and..."),
    # not for the LLM; the tool description already says what the tool does.
    schema.pop("description", None)
    return schema


def _plain_optional(prop: dict[str, Any]) -> dict[str, Any]:
    """{"anyOf": [{"type": "string"}, {"type": "null"}], "default": null} -> {"type": "string"}.

    An optional field is already optional by not being "required"; the null branch and default
    only add tokens to every LLM call. (The server still validates the arguments in full.)"""
    variants = prop.get("anyOf")
    if isinstance(variants, list) and len(variants) == 2 and {"type": "null"} in variants:
        other = next(v for v in variants if v != {"type": "null"})
        prop = {**other, **{k: v for k, v in prop.items() if k != "anyOf"}}
    if prop.get("default", ...) is None:
        prop = {k: v for k, v in prop.items() if k != "default"}
    return prop


def _inline_refs(schema: dict[str, Any]) -> dict[str, Any]:
    """Replace "$ref": "#/$defs/X" with the definition itself (for example the ticket category enum).
    Several providers' tool-calling APIs reject or ignore $ref, and a flat schema is easier for a
    model to follow."""
    defs = schema.get("$defs", {})

    def resolve(node: Any) -> Any:
        if isinstance(node, dict):
            ref = node.get("$ref")
            if isinstance(ref, str) and ref.startswith("#/$defs/"):
                merged = {**defs[ref.removeprefix("#/$defs/")], **{k: v for k, v in node.items() if k != "$ref"}}
                return resolve(merged)
            return {k: resolve(v) for k, v in node.items() if k != "$defs"}
        if isinstance(node, list):
            return [resolve(v) for v in node]
        return node

    return resolve(schema)


def _clean_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Drop Pydantic's 'title' keys: they only add tokens and can confuse smaller models."""
    if isinstance(schema, dict):
        return {k: _clean_schema(v) for k, v in schema.items() if k != "title"}
    if isinstance(schema, list):
        return [_clean_schema(v) for v in schema]
    return schema
