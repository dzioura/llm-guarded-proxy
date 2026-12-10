import time
import uuid


class UnsupportedContent(ValueError):
    pass


def _text_of(content) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        texts = []
        for part in content:
            if not (isinstance(part, dict) and part.get("type") == "text"):
                # Images, audio and files can carry instructions a text classifier never sees.
                kind = part.get("type") if isinstance(part, dict) else type(part).__name__
                raise UnsupportedContent(f"content part of type {kind!r}")
            texts.append(part.get("text") or "")
        return "\n".join(texts)
    raise UnsupportedContent(f"content of type {type(content).__name__}")


def prompt_text(body: dict) -> str:
    """All message text in the request, every role included.

    Checking only the last user message would let harmful text ride in an
    earlier turn, a system prompt or a fabricated assistant turn.
    """
    messages = body.get("messages")
    if not isinstance(messages, list):
        raise UnsupportedContent("request has no messages list")
    texts = (_text_of(m.get("content")) if isinstance(m, dict) else "" for m in messages)
    return "\n\n".join(t for t in texts if t)


def completion_text(body: dict) -> str | None:
    choices = body.get("choices")
    if not isinstance(choices, list):
        return None
    texts = [((c.get("message") or {}).get("content") or "") for c in choices if isinstance(c, dict)]
    return "\n\n".join(t for t in texts if t)


def block_completion(message: str, model: str) -> dict:
    """A chat.completion the OpenAI SDK parses like any other reply."""
    return {
        "id": f"chatcmpl-guard-{uuid.uuid4().hex}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model or "unknown",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": message},
                "finish_reason": "content_filter",
            }
        ],
        "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
    }


def error_body(message: str, code: str) -> dict:
    return {"error": {"message": message, "type": "invalid_request_error", "param": None, "code": code}}
