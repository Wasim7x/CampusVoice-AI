"""OpenAI-compatible provider: request building, response parsing, error mapping, retries.

Uses httpx.MockTransport, so the real HTTP code path runs without network access or an API key.
"""

import json
import logging

import httpx
import pytest

from app.services.llm.base import (
    ChatMessage,
    LLMAuthError,
    LLMBadResponseError,
    LLMConfigError,
    LLMNotConfiguredError,
    LLMRateLimitError,
    LLMUnavailableError,
    ToolCall,
)
from app.services.llm.factory import create_llm_provider
from app.services.llm.mock import MockLLMProvider, UnconfiguredLLMProvider
from app.services.llm.openai_compatible import PROVIDER_BASE_URLS, OpenAICompatibleProvider
from tests.conftest import make_settings

KEY = "gsk_TEST_KEY_must_never_leak_42"
MESSAGES = [ChatMessage(role="system", content="You are a test."), ChatMessage(role="user", content="Hi")]
TOOLS = [{"type": "function", "function": {"name": "demo", "description": "d", "parameters": {"type": "object"}}}]


def ok_body(content="Hello!", tool_calls=None, finish="stop"):
    message = {"role": "assistant", "content": content}
    if tool_calls is not None:
        message["tool_calls"] = tool_calls
    return {"choices": [{"index": 0, "message": message, "finish_reason": finish}]}


def make_provider(handler):
    requests: list[httpx.Request] = []
    sleeps: list[float] = []

    def recording_handler(request):
        requests.append(request)
        return handler(request)

    provider = OpenAICompatibleProvider(
        name="groq", base_url="https://api.test/openai/v1/", api_key=KEY, model="test-model",
        transport=httpx.MockTransport(recording_handler), sleep=sleeps.append,
    )
    return provider, requests, sleeps


# ---------- request + parsing ----------

def test_request_shape_without_tools():
    provider, requests, _ = make_provider(lambda r: httpx.Response(200, json=ok_body()))
    response = provider.complete(MESSAGES)

    assert response.content == "Hello!"
    request = requests[0]
    assert str(request.url) == "https://api.test/openai/v1/chat/completions"
    assert request.headers["authorization"] == f"Bearer {KEY}"
    body = json.loads(request.content)
    assert body["model"] == "test-model"
    assert body["messages"] == [{"role": "system", "content": "You are a test."}, {"role": "user", "content": "Hi"}]
    assert body["temperature"] == 0.2
    assert "tools" not in body and "tool_choice" not in body


def test_tools_and_tool_choice_are_sent():
    provider, requests, _ = make_provider(lambda r: httpx.Response(200, json=ok_body()))
    provider.complete(MESSAGES, tools=TOOLS, tool_choice="none")
    body = json.loads(requests[0].content)
    assert body["tools"] == TOOLS
    assert body["tool_choice"] == "none"


def test_parses_tool_calls_in_both_argument_formats():
    calls = [
        {"id": "call_a", "type": "function", "function": {"name": "search", "arguments": '{"q": "AI"}'}},
        {"type": "function", "function": {"name": "lookup", "arguments": {"id": "CC-7K4M2Q"}}},  # dict + no id
    ]
    provider, _, _ = make_provider(lambda r: httpx.Response(200, json=ok_body(content=None, tool_calls=calls, finish="tool_calls")))
    response = provider.complete(MESSAGES, tools=TOOLS)
    assert response.content is None
    assert response.finish_reason == "tool_calls"
    assert response.tool_calls[0] == ToolCall(id="call_a", name="search", arguments='{"q": "AI"}')
    assert response.tool_calls[1].name == "lookup"
    assert json.loads(response.tool_calls[1].arguments) == {"id": "CC-7K4M2Q"}
    assert response.tool_calls[1].id == "call_1"


def test_tool_messages_serialize_in_openai_format():
    assistant = ChatMessage(role="assistant", content=None, tool_calls=[ToolCall("c1", "search", "{}")])
    tool = ChatMessage(role="tool", content='{"ok": true}', tool_call_id="c1")
    assert assistant.to_openai() == {
        "role": "assistant", "content": None,
        "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "search", "arguments": "{}"}}],
    }
    assert tool.to_openai() == {"role": "tool", "content": '{"ok": true}', "tool_call_id": "c1"}


# ---------- errors (never retried) ----------

@pytest.mark.parametrize(
    ("status", "body", "error_class"),
    [
        (401, {"error": {"type": "invalid_request_error", "code": "invalid_api_key"}}, LLMAuthError),
        (403, {"error": {"type": "permission_denied"}}, LLMAuthError),
        (404, {"error": {"code": "model_not_found"}}, LLMConfigError),
        (400, {"error": {"code": "model_decommissioned"}}, LLMConfigError),
        (400, {"error": {"code": "invalid_request_error"}}, LLMBadResponseError),
    ],
)
def test_permanent_errors_are_not_retried(status, body, error_class):
    provider, requests, sleeps = make_provider(lambda r: httpx.Response(status, json=body))
    with pytest.raises(error_class) as exc_info:
        provider.complete(MESSAGES)
    assert len(requests) == 1 and sleeps == []
    error = exc_info.value
    assert error.status_code == 503
    assert KEY not in str(error) and KEY not in error.message and KEY not in error.detail


def test_a_broken_tool_call_is_asked_for_once_more_at_once():
    # Was in the "never retried" list above. A live run (19 Dec 2026) showed it is a slip in one
    # generated answer: the same request failed once with tool_use_failed, then worked.
    answers = iter([httpx.Response(400, json={"error": {"code": "tool_use_failed"}}),
                    httpx.Response(200, json=ok_body())])
    provider, requests, sleeps = make_provider(lambda r: next(answers))
    assert provider.complete(MESSAGES).content == "Hello!"
    assert len(requests) == 2 and sleeps == []


def test_a_second_broken_tool_call_fails_with_the_usual_message():
    provider, requests, sleeps = make_provider(
        lambda r: httpx.Response(400, json={"error": {"code": "tool_use_failed"}}))
    with pytest.raises(LLMBadResponseError) as exc_info:
        provider.complete(MESSAGES)
    assert len(requests) == 2 and sleeps == []
    assert exc_info.value.status_code == 503


def test_bad_200_responses():
    for body in [b"not json", b'{"no_choices": true}', b'{"choices": []}']:
        provider, _, _ = make_provider(lambda r, b=body: httpx.Response(200, content=b))
        with pytest.raises(LLMBadResponseError):
            provider.complete(MESSAGES)


# ---------- temporary errors (retried with backoff) ----------

def test_rate_limit_then_success_honors_retry_after():
    responses = iter([httpx.Response(429, headers={"retry-after": "2"}, json={}), httpx.Response(200, json=ok_body("Second try"))])
    provider, requests, sleeps = make_provider(lambda r: next(responses))
    assert provider.complete(MESSAGES).content == "Second try"
    assert len(requests) == 2
    assert sleeps == [2.0]


def test_waits_as_long_as_groq_asks_after_a_busy_minute():
    # Groq's free plan (8,000 tokens/minute) asks for about 30 s after a busy minute. Retrying any
    # sooner (the old 15 s cap) is refused again, which is how a conversation used to fail.
    responses = iter([httpx.Response(429, headers={"retry-after": "31"}), httpx.Response(200, json=ok_body("ok"))])
    provider, requests, sleeps = make_provider(lambda r: next(responses))
    assert provider.complete(MESSAGES).content == "ok"
    assert sleeps == [31.0] and len(requests) == 2


def test_a_wait_too_long_to_hold_the_student_fails_at_once_with_a_friendly_time():
    provider, requests, sleeps = make_provider(lambda r: httpx.Response(429, headers={"retry-after": "3600"}, json={}))
    with pytest.raises(LLMRateLimitError) as caught:
        provider.complete(MESSAGES)
    assert len(requests) == 1 and sleeps == []  # no pointless retry
    assert caught.value.retry_after == 3600
    assert "Please try again in about 60 minutes" in caught.value.message


@pytest.mark.parametrize(
    ("seconds", "text"),
    [(None, "about a minute"), (3, "about 5 seconds"), (42, "about 45 seconds"), (200, "about 4 minutes"),
     (7200, "about 2 hours")],
)
def test_rate_limit_message_says_roughly_when_to_try_again(seconds, text):
    assert text in LLMRateLimitError("detail", retry_after=seconds).message


@pytest.mark.parametrize(
    ("make_failure", "error_class"),
    [
        (lambda r: httpx.Response(429, json={}), LLMRateLimitError),
        (lambda r: httpx.Response(503, json={}), LLMUnavailableError),
        (lambda r: (_ for _ in ()).throw(httpx.ReadTimeout("timed out", request=r)), LLMUnavailableError),
        (lambda r: (_ for _ in ()).throw(httpx.ConnectError("no route", request=r)), LLMUnavailableError),
    ],
)
def test_temporary_errors_fail_after_two_retries_with_exponential_backoff(make_failure, error_class):
    provider, requests, sleeps = make_provider(make_failure)
    with pytest.raises(error_class):
        provider.complete(MESSAGES)
    assert len(requests) == 3
    assert sleeps == [1.0, 2.0]


def test_retries_stop_when_the_call_has_taken_too_long():
    # Two slow timeouts already used most of the call's time budget: no third attempt.
    now = [0.0]

    def slow_timeout(request):
        now[0] += 22.0
        raise httpx.ReadTimeout("timed out", request=request)

    requests: list[httpx.Request] = []
    provider = OpenAICompatibleProvider(
        name="groq", base_url="https://api.test/v1", api_key=KEY, model="m",
        transport=httpx.MockTransport(lambda r: requests.append(r) or slow_timeout(r)),
        sleep=lambda s: now.__setitem__(0, now[0] + s), clock=lambda: now[0],
    )
    with pytest.raises(LLMUnavailableError):
        provider.complete(MESSAGES)
    assert len(requests) == 2


def test_each_wait_is_announced_to_the_turn_that_is_waiting():
    from app.services.llm.base import wait_listener

    responses = iter([httpx.Response(429, headers={"retry-after": "12"}), httpx.Response(200, json=ok_body())])
    provider, _, _ = make_provider(lambda r: next(responses))
    heard: list[float] = []
    token = wait_listener.set(heard.append)
    try:
        provider.complete(MESSAGES)
    finally:
        wait_listener.reset(token)
    assert heard == [12.0]


def test_usage_is_logged_as_token_counts_only(caplog):
    body = {**ok_body("private reply text"), "usage": {"prompt_tokens": 1234, "completion_tokens": 56}}
    provider, _, _ = make_provider(lambda r: httpx.Response(200, json=body))
    with caplog.at_level(logging.INFO):
        provider.complete(MESSAGES)
    assert "tokens in=1234 out=56" in caplog.text
    assert "private reply text" not in caplog.text


def test_provider_error_text_and_student_messages_are_not_logged(caplog):
    leaked = "student wrote: my email is private@example.com"
    provider, _, _ = make_provider(lambda r: httpx.Response(400, json={"error": {"message": leaked, "code": "bad"}}))
    with caplog.at_level(logging.DEBUG), pytest.raises(LLMBadResponseError):
        provider.complete([ChatMessage(role="user", content=leaked)])
    assert "HTTP 400" in caplog.text
    assert "private@example.com" not in caplog.text
    assert KEY not in caplog.text


def test_repr_hides_key():
    provider, _, _ = make_provider(lambda r: httpx.Response(200, json=ok_body()))
    assert KEY not in repr(provider)


# ---------- factory ----------

def test_factory_mock():
    provider = create_llm_provider(make_settings(llm_provider="mock"))
    assert isinstance(provider, MockLLMProvider)
    assert provider.complete([ChatMessage(role="user", content="hello")]).content.startswith("[Mock mode]")


@pytest.mark.parametrize("name", ["groq", "gemini"])
def test_factory_real_providers(name):
    settings = make_settings(llm_provider=name, llm_model="some-model", **{f"{name}_api_key": KEY})
    provider = create_llm_provider(settings)
    assert isinstance(provider, OpenAICompatibleProvider)
    assert provider._url == PROVIDER_BASE_URLS[name] + "/chat/completions"
    assert provider.model == "some-model"


def test_factory_base_url_override():
    settings = make_settings(llm_provider="groq", llm_model="m", groq_api_key=KEY, llm_base_url="http://localhost:9999/v1")
    assert create_llm_provider(settings)._url == "http://localhost:9999/v1/chat/completions"


def test_factory_missing_key_gives_unconfigured_provider():
    provider = create_llm_provider(make_settings(llm_provider="groq", llm_model="m"))
    assert isinstance(provider, UnconfiguredLLMProvider)
    with pytest.raises(LLMNotConfiguredError) as exc_info:
        provider.complete(MESSAGES)
    assert "GROQ_API_KEY" in exc_info.value.detail
