import json
import logging

from mitmproxy import http

log = logging.getLogger("guard")


def _json_body(message: http.Message) -> dict | None:
    try:
        body = json.loads(message.get_text(strict=False) or "")
    except ValueError:
        return None
    return body if isinstance(body, dict) else None


def request(flow: http.HTTPFlow) -> None:
    body = _json_body(flow.request)
    if not body or "messages" not in body:
        return
    for msg in body["messages"]:
        log.info(f"[{flow.id[:8]}] prompt  {msg.get('role')}: {msg.get('content')}")


def response(flow: http.HTTPFlow) -> None:
    if flow.response is None:
        return
    body = _json_body(flow.response)
    if not body or "choices" not in body:
        return
    for choice in body["choices"]:
        content = (choice.get("message") or {}).get("content")
        log.info(f"[{flow.id[:8]}] reply   {flow.response.status_code}: {content}")
