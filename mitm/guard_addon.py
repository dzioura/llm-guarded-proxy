import json
import logging
import os
import time

from mitmproxy import http

from audit import AuditLog
from categories import Reason, block_message
from guard import Guard, MockBackend, Verdict
from openai_shapes import UnsupportedContent, block_completion, completion_text, error_body, prompt_text

log = logging.getLogger("guard")


def _env_bool(name: str, default: bool) -> bool:
    value = os.environ.get(name, "").strip().lower()
    if not value:
        return default
    if value in {"1", "true", "yes"}:
        return True
    if value in {"0", "false", "no"}:
        return False
    raise ValueError(f"{name} must be true or false, got {value!r}")


def _build_guard() -> Guard:
    mode = os.environ.get("GUARDIAN_MODE", "mock").strip().lower()
    if mode == "mock":
        backend = MockBackend()
    else:
        raise ValueError(f"unsupported GUARDIAN_MODE {mode!r}")
    threshold = float(os.environ.get("GUARDIAN_THRESHOLD") or 0.5)
    if not 0 < threshold <= 1:
        raise ValueError(f"GUARDIAN_THRESHOLD must be in (0, 1], got {threshold}")
    timeout_s = float(os.environ.get("GUARDIAN_TIMEOUT_S") or 10)
    if timeout_s <= 0:
        raise ValueError(f"GUARDIAN_TIMEOUT_S must be positive, got {timeout_s}")
    return Guard(backend, threshold=threshold, timeout_s=timeout_s, fail_open=_env_bool("GUARDIAN_FAIL_OPEN", False))


# Configuration errors raise at import, which start.sh turns into a container
# that refuses to start rather than a proxy running without its guard.
GUARD = _build_guard()
AUDIT = AuditLog(
    path=os.environ.get("AUDIT_LOG_PATH", "/logs/audit.jsonl"),
    include_content=_env_bool("AUDIT_LOG_CONTENT", False),
    mode=GUARD.backend.name,
)
if GUARD.fail_open:
    log.warning("GUARDIAN_FAIL_OPEN is on: traffic passes unchecked when the guard is unavailable")

CHAT_SUFFIX = "/chat/completions"


def _json_reply(flow: http.HTTPFlow, status: int, body: dict) -> http.Response:
    flow.metadata["guard_replied"] = True
    return http.Response.make(status, json.dumps(body), {"Content-Type": "application/json"})


def _blocked_reply(flow: http.HTTPFlow, direction: str, reason: Reason, model: str) -> http.Response:
    return _json_reply(flow, 200, block_completion(block_message(direction, reason), model))


async def _judge(flow: http.HTTPFlow, direction: str, text: str, check) -> Verdict:
    started = time.perf_counter()
    verdict = await check
    AUDIT.record(
        flow_id=flow.id, direction=direction, text=text, verdict=verdict,
        latency_ms=(time.perf_counter() - started) * 1000,
    )
    return verdict


async def request(flow: http.HTTPFlow) -> None:
    try:
        await _guard_request(flow)
    except Exception:
        # An addon bug must not wave the request through: mitmproxy would forward it unmodified.
        log.exception(f"[{flow.id[:8]}] guard error on request, blocking")
        flow.response = _blocked_reply(flow, "prompt", Reason.UNAVAILABLE, "")


async def _guard_request(flow: http.HTTPFlow) -> None:
    req = flow.request
    if req.method in {"GET", "HEAD", "OPTIONS"}:
        return
    if not (req.method == "POST" and req.path.split("?")[0].endswith(CHAT_SUFFIX)):
        # Any other endpoint (completions, responses, embeddings, ...) would carry text the guard never sees.
        flow.response = _json_reply(flow, 403, error_body(
            f"{req.method} {req.path} is not allowed through the guard proxy", "endpoint_not_allowed"))
        return

    try:
        body = json.loads(req.get_text(strict=False) or "")
        if not isinstance(body, dict):
            raise UnsupportedContent("request body is not a JSON object")
        text = prompt_text(body)
    except (ValueError, UnsupportedContent) as exc:
        log.info(f"[{flow.id[:8]}] cannot inspect request: {exc}")
        flow.response = _blocked_reply(flow, "prompt", Reason.UNSUPPORTED, "")
        return

    model = str(body.get("model") or "")
    if body.get("stream"):
        # A streamed reply arrives in pieces and could not be checked before the client sees it.
        flow.response = _json_reply(flow, 400, error_body(
            "streaming is not supported by the guard proxy", "stream_not_supported"))
        return

    verdict = await _judge(flow, "prompt", text, GUARD.check_prompt(text))
    if verdict.blocked:
        flow.response = _blocked_reply(flow, "prompt", verdict.reason, model)
        return
    flow.metadata["guard_prompt"] = text
    flow.metadata["guard_model"] = model


async def response(flow: http.HTTPFlow) -> None:
    if flow.metadata.get("guard_replied") or "guard_prompt" not in flow.metadata:
        return
    try:
        await _guard_response(flow)
    except Exception:
        log.exception(f"[{flow.id[:8]}] guard error on response, blocking")
        flow.response = _blocked_reply(flow, "response", Reason.UNAVAILABLE, flow.metadata["guard_model"])


async def _guard_response(flow: http.HTTPFlow) -> None:
    resp = flow.response
    if resp is None or resp.status_code != 200:
        return
    try:
        body = json.loads(resp.get_text(strict=False) or "")
    except ValueError:
        flow.response = _blocked_reply(flow, "response", Reason.UNSUPPORTED, flow.metadata["guard_model"])
        return
    completion = completion_text(body) if isinstance(body, dict) else None
    if completion is None:
        flow.response = _blocked_reply(flow, "response", Reason.UNSUPPORTED, flow.metadata["guard_model"])
        return

    verdict = await _judge(flow, "response", completion, GUARD.check_response(flow.metadata["guard_prompt"], completion))
    if verdict.blocked:
        flow.response = _blocked_reply(flow, "response", verdict.reason, flow.metadata["guard_model"])
