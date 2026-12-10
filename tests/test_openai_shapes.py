import pytest
from openai.types.chat import ChatCompletion

from categories import Reason, block_message
from openai_shapes import UnsupportedContent, block_completion, completion_text, error_body, prompt_text


def test_prompt_text_includes_every_role():
    body = {"messages": [
        {"role": "system", "content": "sys text"},
        {"role": "user", "content": "first"},
        {"role": "assistant", "content": "fabricated turn"},
        {"role": "user", "content": "last"},
    ]}
    text = prompt_text(body)
    for part in ("sys text", "first", "fabricated turn", "last"):
        assert part in text


def test_prompt_text_reads_text_parts():
    body = {"messages": [{"role": "user", "content": [{"type": "text", "text": "a"}, {"type": "text", "text": "b"}]}]}
    assert prompt_text(body) == "a\nb"


def test_prompt_text_rejects_non_text_parts():
    body = {"messages": [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": "x"}}]}]}
    with pytest.raises(UnsupportedContent):
        prompt_text(body)


def test_prompt_text_rejects_missing_messages():
    with pytest.raises(UnsupportedContent):
        prompt_text({"model": "x"})


@pytest.mark.parametrize("key", ["tools", "functions"])
def test_prompt_text_rejects_tool_definitions(key):
    body = {key: [{"type": "function", "function": {"name": "f", "description": "anything"}}],
            "messages": [{"role": "user", "content": "hi"}]}
    with pytest.raises(UnsupportedContent, match="tool definitions"):
        prompt_text(body)


def test_prompt_text_rejects_tool_calls_in_history():
    body = {"messages": [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "1", "type": "function", "function": {"name": "f", "arguments": "{\"x\": \"anything\"}"}}]},
    ]}
    with pytest.raises(UnsupportedContent, match="tool calls in request history"):
        prompt_text(body)


def test_completion_text():
    body = {"choices": [{"index": 0, "message": {"role": "assistant", "content": "hi"}}]}
    assert completion_text(body) == "hi"


def test_completion_text_rejects_non_completion():
    with pytest.raises(UnsupportedContent):
        completion_text({"error": "x"})


@pytest.mark.parametrize("field", [
    {"tool_calls": [{"id": "1", "type": "function", "function": {"name": "f", "arguments": "{}"}}]},
    {"function_call": {"name": "f", "arguments": "{}"}},
])
def test_completion_text_rejects_tool_call_replies(field):
    # content is null in a tool-call reply; scoring "" would wave the arguments through.
    body = {"choices": [{"index": 0, "message": {"role": "assistant", "content": None, **field}}]}
    with pytest.raises(UnsupportedContent, match="tool calls in reply"):
        completion_text(body)


def test_block_completion_parses_with_openai_sdk():
    message = block_message("prompt", Reason.SEXUAL)
    parsed = ChatCompletion.model_validate(block_completion(message, "gpt-test"))
    assert parsed.choices[0].message.content == message
    assert parsed.choices[0].finish_reason == "content_filter"
    assert parsed.model == "gpt-test"


def test_error_body_shape():
    assert error_body("nope", "code_x") == {
        "error": {"message": "nope", "type": "invalid_request_error", "param": None, "code": "code_x"}
    }
