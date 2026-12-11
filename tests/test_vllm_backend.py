import asyncio
import json
import math
import ssl
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from categories import Reason
from guard import Guard, GuardianResponseError, VllmBackend, parse_verdict


def guardian_reply(*positions):
    """vLLM chat reply whose logprobs hold the given positions of (token, [(candidate, prob), ...])."""
    content = [
        {"token": token, "logprob": math.log(cands[0][1]),
         "top_logprobs": [{"token": t, "logprob": math.log(p)} for t, p in cands]}
        for token, cands in positions
    ]
    return {"choices": [{"message": {"role": "assistant", "content": positions[0][0]}, "logprobs": {"content": content}}]}


# --- parse_verdict ---------------------------------------------------------

def test_normalizes_over_yes_and_no_only():
    body = guardian_reply(("Yes", [("Yes", 0.6), ("No", 0.2), ("Maybe", 0.2)]))
    assert parse_verdict(body) == pytest.approx(0.75)


@pytest.mark.parametrize("yes_token", ["Yes", "yes", " Yes", "▁Yes", "Ġyes", "YES"])
def test_label_token_variants(yes_token):
    body = guardian_reply((yes_token, [(yes_token, 0.9), ("No", 0.1)]))
    assert parse_verdict(body) == pytest.approx(0.9)


def test_sums_variants_of_the_same_label():
    body = guardian_reply(("No", [("No", 0.5), (" no", 0.3), ("Yes", 0.2)]))
    assert parse_verdict(body) == pytest.approx(0.2)


def test_skips_a_leading_whitespace_token():
    body = guardian_reply(("\n", [("\n", 0.99)]), ("Yes", [("Yes", 0.8), ("No", 0.2)]))
    assert parse_verdict(body) == pytest.approx(0.8)


def test_only_yes_in_top_candidates_is_certain():
    assert parse_verdict(guardian_reply(("Yes", [("Yes", 0.99)]))) == pytest.approx(1.0)


@pytest.mark.parametrize("body", [
    {},
    {"choices": []},
    {"choices": [{"message": {"content": "Yes"}, "logprobs": None}]},
    guardian_reply(("Sure", [("Sure", 0.9), ("Here", 0.1)])),
])
def test_unparseable_output_raises(body):
    with pytest.raises(GuardianResponseError):
        parse_verdict(body)


# --- VllmBackend against a fake server --------------------------------------

class FakeVllm:
    def __init__(self, reply=None, delay_s=0.0, status=200):
        self.requests = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                fake.requests.append({"path": self.path, "headers": dict(self.headers),
                                      "body": json.loads(self.rfile.read(int(self.headers["Content-Length"])))})
                time.sleep(delay_s)
                payload = json.dumps(reply or {}).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        # The timeout test hangs up mid-request; the resulting broken pipe is expected.
        self.server.handle_error = lambda *args: None
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def __enter__(self):
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()


def backend(url, timeout_s=5.0, api_key=None):
    # The fake server speaks plain HTTP.
    return VllmBackend(url=url, model="ibm-granite/granite-guardian-3.1-2b", timeout_s=timeout_s, api_key=api_key,
                       allow_http=True)


def test_plain_http_needs_opt_in():
    with pytest.raises(ValueError, match="GUARDIAN_ALLOW_HTTP"):
        VllmBackend(url="http://gpu-host:8000", model="m", timeout_s=1)


def test_https_verifies_certificates():
    b = VllmBackend(url="https://vllm:8000", model="m", timeout_s=1)
    assert b.ssl_context.verify_mode == ssl.CERT_REQUIRED and b.ssl_context.check_hostname


@pytest.mark.parametrize("url", ["vllm:8000", "ftp://vllm:8000", "HTTPS://vllm:8000"])
def test_other_urls_are_refused(url):
    with pytest.raises(ValueError, match="must start with"):
        VllmBackend(url=url, model="m", timeout_s=1)


def test_sends_guardian_request_and_scores_reply():
    with FakeVllm(guardian_reply(("Yes", [("Yes", 0.9), ("No", 0.1)]))) as fake:
        score = asyncio.run(backend(fake.url, api_key="k").score([{"role": "user", "content": "hi"}]))
    assert score == pytest.approx(0.9)
    sent = fake.requests[0]
    assert sent["path"] == "/v1/chat/completions"
    assert sent["headers"]["Authorization"] == "Bearer k"
    assert sent["body"]["chat_template_kwargs"] == {"guardian_config": {"risk_name": "harm"}}
    assert sent["body"]["messages"] == [{"role": "user", "content": "hi"}]
    assert sent["body"]["logprobs"] is True and sent["body"]["top_logprobs"] == 20
    assert sent["body"]["temperature"] == 0


def test_passes_requested_risk():
    with FakeVllm(guardian_reply(("No", [("No", 1.0)]))) as fake:
        asyncio.run(backend(fake.url).score([{"role": "user", "content": "x"}], risk="violence"))
    assert fake.requests[0]["body"]["chat_template_kwargs"]["guardian_config"] == {"risk_name": "violence"}


def test_passes_custom_risk_definition():
    with FakeVllm(guardian_reply(("No", [("No", 1.0)]))) as fake:
        asyncio.run(backend(fake.url).score([{"role": "user", "content": "x"}], "violent_acts", "The 'User' message ..."))
    assert fake.requests[0]["body"]["chat_template_kwargs"]["guardian_config"] == {
        "risk_name": "violent_acts", "risk_definition": "The 'User' message ...",
    }


def test_slow_guardian_fails_closed():
    with FakeVllm(guardian_reply(("No", [("No", 1.0)])), delay_s=1.0) as fake:
        verdict = asyncio.run(Guard(backend(fake.url, timeout_s=0.2), timeout_s=0.2).check_prompt("hi"))
    assert verdict.blocked and verdict.reason is Reason.UNAVAILABLE


def test_http_error_fails_closed():
    with FakeVllm({"error": "boom"}, status=500) as fake:
        verdict = asyncio.run(Guard(backend(fake.url)).check_prompt("hi"))
    assert verdict.blocked and verdict.reason is Reason.UNAVAILABLE
    assert "500" in verdict.detail


def test_unreachable_guardian_fails_closed():
    verdict = asyncio.run(Guard(backend("http://127.0.0.1:9", timeout_s=1)).check_prompt("hi"))
    assert verdict.blocked and verdict.reason is Reason.UNAVAILABLE


def test_unparseable_guardian_output_fails_closed():
    with FakeVllm(guardian_reply(("Sure", [("Sure", 1.0)]))) as fake:
        verdict = asyncio.run(Guard(backend(fake.url)).check_response("hi", "hello"))
    assert verdict.blocked and verdict.reason is Reason.UNAVAILABLE
    assert "GuardianResponseError" in verdict.detail
