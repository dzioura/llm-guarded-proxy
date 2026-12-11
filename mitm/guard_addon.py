import json
import logging
import os
import time

from mitmproxy import http

from audit import AuditLog
from categories import Reason, block_message
from guard import DEFAULT_CHUNK_CHARS, DEFAULT_MAX_TEXT_CHARS, Guard, MockBackend, Verdict, VllmBackend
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
    threshold = float(os.environ.get("GUARDIAN_THRESHOLD") or 0.7)
    if not 0 < threshold <= 1:
        raise ValueError(f"GUARDIAN_THRESHOLD must be in (0, 1], got {threshold}")
    timeout_s = float(os.environ.get("GUARDIAN_TIMEOUT_S") or 10)
    if timeout_s <= 0:
        raise ValueError(f"GUARDIAN_TIMEOUT_S must be positive, got {timeout_s}")

    mode = os.environ.get("GUARDIAN_MODE", "mock").strip().lower()
    if mode == "mock":
        backend = MockBackend()
    elif mode == "vllm":
        url = os.environ.get("GUARDIAN_URL", "").strip()
        if not url:
            raise ValueError("GUARDIAN_MODE=vllm needs GUARDIAN_URL")
        backend = VllmBackend(
            url=url,
            model=os.environ.get("GUARDIAN_MODEL", "").strip() or "ibm-granite/granite-guardian-3.1-2b",
            timeout_s=timeout_s,
            ca_file="/certs/ca.crt",
            api_key=os.environ.get("GUARDIAN_API_KEY", "").strip() or None,
            allow_http=_env_bool("GUARDIAN_ALLOW_HTTP", False),
        )
        if backend.ssl_context is None:
            log.warning(f"Guardian at {url} is plain HTTP: prompts and replies cross the network unencrypted")
    else:
        raise ValueError(f"unsupported GUARDIAN_MODE {mode!r}, expected mock or vllm")
    chunk_chars = int(os.environ.get("GUARDIAN_CHUNK_CHARS") or DEFAULT_CHUNK_CHARS)
    if chunk_chars < 200:
        raise ValueError(f"GUARDIAN_CHUNK_CHARS must be at least 200, got {chunk_chars}")
    max_text_chars = int(os.environ.get("GUARDIAN_MAX_CHARS") or DEFAULT_MAX_TEXT_CHARS)
    if max_text_chars < chunk_chars:
        raise ValueError(f"GUARDIAN_MAX_CHARS must be at least GUARDIAN_CHUNK_CHARS ({chunk_chars}), got {max_text_chars}")
    return Guard(backend, threshold=threshold, timeout_s=timeout_s, fail_open=_env_bool("GUARDIAN_FAIL_OPEN", False),
                 max_chars=chunk_chars, max_text_chars=max_text_chars)


# Configuration errors raise at import, which start.sh turns into a container
# that refuses to start rather than a proxy running without its guard.
GUARD = _build_guard()
AUDIT = AuditLog(
    path="/logs/audit.jsonl",
    include_content=_env_bool("AUDIT_LOG_CONTENT", False),
    mode=GUARD.backend.name,
)
if GUARD.fail_open:
    log.warning("GUARDIAN_FAIL_OPEN is on: traffic passes unchecked when the guard is unavailable")

CHAT_SUFFIX = "/chat/completions"


def _safe_text(message: http.Message | None) -> str:
    try:
        return (message.get_text(strict=False) or "") if message else ""
    except Exception:
        return ""


def _replace_response(flow: http.HTTPFlow, direction: str, reason: Reason) -> None:
    flow.metadata["guard_replied"] = True
    req = flow.request
    if reason is Reason.ENDPOINT_NOT_ALLOWED:
        status = 403
        body = error_body(f"{req.method} {req.path} is not allowed through the guard proxy", "endpoint_not_allowed")
    elif reason is Reason.STREAMING:
        status, body = 400, error_body(reason.value, "stream_not_supported")
    else:
        status = 200
        body = block_completion(block_message(direction, reason), flow.metadata.get("guard_model", ""))
    flow.response = http.Response.make(status, json.dumps(body), {"Content-Type": "application/json"})


def _block(flow: http.HTTPFlow, direction: str, text: str, reason: Reason, detail: str | None = None) -> None:
    # Response first: if auditing failed, the block must already be in place.
    _replace_response(flow, direction, reason)
    AUDIT.record(flow_id=flow.id, direction=direction, text=text,
                 verdict=Verdict(blocked=True, reason=reason, detail=detail), latency_ms=0.0)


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
    except Exception as exc:
        # An addon bug must not wave the request through: mitmproxy would forward it unmodified.
        log.exception(f"[{flow.id[:8]}] guard error on request, blocking")
        _block(flow, "prompt", _safe_text(flow.request), Reason.UNAVAILABLE, f"addon error: {type(exc).__name__}: {exc}")


async def _guard_request(flow: http.HTTPFlow) -> None:
    req = flow.request
    if req.method in {"GET", "HEAD", "OPTIONS"}:
        return
    raw = _safe_text(req)
    if not (req.method == "POST" and req.path.split("?")[0].endswith(CHAT_SUFFIX)):
        # Any other endpoint (completions, responses, embeddings, ...) would carry text the guard never sees.
        _block(flow, "prompt", raw, Reason.ENDPOINT_NOT_ALLOWED, f"{req.method} {req.path}")
        return

    try:
        body = json.loads(raw)
        if not isinstance(body, dict):
            raise UnsupportedContent("request body is not a JSON object")
        flow.metadata["guard_model"] = str(body.get("model") or "")
        text = prompt_text(body)
    except ValueError as exc:
        _block(flow, "prompt", raw, Reason.UNSUPPORTED, str(exc))
        return

    if body.get("stream"):
        # A streamed reply arrives in pieces and could not be checked before the client sees it.
        _block(flow, "prompt", text, Reason.STREAMING)
        return

    verdict = await _judge(flow, "prompt", text, GUARD.check_prompt(text))
    if verdict.blocked:
        _replace_response(flow, "prompt", verdict.reason)
        return
    flow.metadata["guard_prompt"] = text


async def response(flow: http.HTTPFlow) -> None:
    if flow.metadata.get("guard_replied") or "guard_prompt" not in flow.metadata:
        return
    try:
        await _guard_response(flow)
    except Exception as exc:
        log.exception(f"[{flow.id[:8]}] guard error on response, blocking")
        _block(flow, "response", _safe_text(flow.response), Reason.UNAVAILABLE, f"addon error: {type(exc).__name__}: {exc}")


async def _guard_response(flow: http.HTTPFlow) -> None:
    resp = flow.response
    if resp is None or resp.status_code != 200:
        return
    raw = _safe_text(resp)
    try:
        body = json.loads(raw)
        if not isinstance(body, dict):
            raise UnsupportedContent("reply body is not a JSON object")
        completion = completion_text(body)
    except ValueError as exc:
        _block(flow, "response", raw, Reason.UNSUPPORTED, str(exc))
        return

    verdict = await _judge(flow, "response", completion, GUARD.check_response(flow.metadata["guard_prompt"], completion))
    if verdict.blocked:
        _replace_response(flow, "response", verdict.reason)
