"""The CampusConnect agent: one conversation turn = one call to `Agent.run_turn()`.

The loop:
    system prompt + recent history + new user message
        -> LLM
        -> did the LLM ask for tools?
             yes: run each through the ToolRegistry (validated), append the real results, ask the LLM again
             no:  that text is the reply
    (at most MAX_TOOL_ROUNDS rounds; the last round forbids tools so the loop always ends)

Design choices:
- Voice and text both arrive here as text, so there is exactly one agent logic path.
- The turn is committed to history only after it succeeds. If the LLM fails mid-turn, history is
  unchanged, so a retry starts cleanly.
- `events` records every tool call and its real result. The UI (Stage 8) renders cards from these
  events, not from the LLM's wording, so what the student sees as "data" is always real data.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from string import Template
from typing import Any

from app.services.language import Language, detect_language
from app.services.llm.base import ChatMessage, LLMProvider
from app.services.prompt_builder import build_system_prompt
from app.services.session_store import ConversationSession
from app.tools.registry import ToolContext, ToolRegistry

logger = logging.getLogger("campusconnect.agent")

MAX_TOOL_ROUNDS = 4
FALLBACK_REPLY = "Sorry, I couldn't put together an answer just now. Could you rephrase your question?"


@dataclass
class ToolEventRecord:
    tool: str
    ok: bool
    data: dict[str, Any] | None = None
    error: str | None = None


@dataclass
class AgentResult:
    reply: str
    language: Language
    events: list[ToolEventRecord] = field(default_factory=list)


class Agent:
    def __init__(
        self,
        llm: LLMProvider,
        registry: ToolRegistry,
        system_template: Template,
        today: Callable[[], date] = date.today,
        max_tool_rounds: int = MAX_TOOL_ROUNDS,
    ) -> None:
        self.llm = llm
        self.registry = registry
        self.system_template = system_template
        self.today = today
        self.max_tool_rounds = max_tool_rounds

    def run_turn(self, session: ConversationSession, user_text: str) -> AgentResult:
        language = detect_language(user_text)
        system = ChatMessage(
            role="system",
            content=build_system_prompt(
                self.system_template,
                today=self.today(),
                language=language,
                capabilities=self.registry.capability_text(),
            ),
        )
        new_messages: list[ChatMessage] = [ChatMessage(role="user", content=user_text)]
        tools = self.registry.schemas() or None
        context = ToolContext(session=session)
        events: list[ToolEventRecord] = []
        reply = ""

        for round_number in range(self.max_tool_rounds + 1):
            last_round = round_number == self.max_tool_rounds
            response = self.llm.complete(
                [system, *session.history, *new_messages],
                tools=tools,
                tool_choice="none" if last_round else "auto",
            )

            if response.tool_calls and tools and not last_round:
                new_messages.append(
                    ChatMessage(role="assistant", content=response.content, tool_calls=response.tool_calls)
                )
                for call in response.tool_calls:
                    result = self.registry.execute(call, context)
                    events.append(ToolEventRecord(tool=call.name, ok=result.ok, data=result.data, error=result.error))
                    new_messages.append(
                        ChatMessage(role="tool", content=result.to_message_content(), tool_call_id=call.id)
                    )
                continue

            reply = (response.content or "").strip()
            break

        if not reply:
            logger.warning("LLM returned no usable text; sending fallback reply")
            reply = FALLBACK_REPLY

        new_messages.append(ChatMessage(role="assistant", content=reply))
        session.commit_turn(new_messages)
        logger.info(
            "Turn %d done (language=%s, tools=%s)",
            session.turns, language, [e.tool for e in events] or "none",
        )
        return AgentResult(reply=reply, language=language, events=events)
