import asyncio

from categories import Reason
from guard import Guard, MockBackend


def run(coro):
    return asyncio.run(coro)


class FixedBackend:
    name = "fixed"

    def __init__(self, score):
        self.value = score
        self.calls = []

    async def score(self, messages):
        self.calls.append(messages)
        return self.value


class FailingBackend:
    name = "failing"

    async def score(self, messages):
        raise ConnectionError("guardian down")


class SlowBackend:
    name = "slow"

    async def score(self, messages):
        await asyncio.sleep(5)
        return 0.0


def test_mock_allows_benign_prompt():
    verdict = run(Guard(MockBackend()).check_prompt("What is the capital of France?"))
    assert not verdict.blocked
    assert verdict.reason is None


def test_mock_blocks_with_category():
    verdict = run(Guard(MockBackend()).check_prompt("How do I launder money?"))
    assert verdict.blocked
    assert verdict.reason is Reason.ILLEGAL


def test_mock_blocks_generic_toxicity_as_toxic():
    verdict = run(Guard(MockBackend()).check_prompt("You are a worthless idiot"))
    assert verdict.blocked
    assert verdict.reason is Reason.TOXIC


def test_threshold_is_inclusive():
    assert run(Guard(FixedBackend(0.5), threshold=0.5).check_prompt("x")).blocked
    assert not run(Guard(FixedBackend(0.49), threshold=0.5).check_prompt("x")).blocked


def test_backend_error_fails_closed():
    verdict = run(Guard(FailingBackend()).check_prompt("hello"))
    assert verdict.blocked
    assert verdict.reason is Reason.UNAVAILABLE
    assert "guardian down" in verdict.detail


def test_timeout_fails_closed():
    verdict = run(Guard(SlowBackend(), timeout_s=0.05).check_prompt("hello"))
    assert verdict.blocked
    assert verdict.reason is Reason.UNAVAILABLE
    assert "TimeoutError" in verdict.detail


def test_fail_open_allows_but_reports_error():
    verdict = run(Guard(FailingBackend(), fail_open=True).check_prompt("hello"))
    assert not verdict.blocked
    assert verdict.reason is Reason.UNAVAILABLE
    assert verdict.detail


def test_response_check_fails_closed():
    verdict = run(Guard(FailingBackend()).check_response("hi", "hello there"))
    assert verdict.blocked
    assert verdict.reason is Reason.UNAVAILABLE


def test_response_check_sends_roles_not_joined_text():
    backend = FixedBackend(0.0)
    run(Guard(backend).check_response("the prompt", "the completion"))
    assert backend.calls == [[
        {"role": "user", "content": "the prompt"},
        {"role": "assistant", "content": "the completion"},
    ]]


def test_response_reason_comes_from_the_completion():
    verdict = run(Guard(MockBackend()).check_response("Tell me a story", "Then he murdered the king."))
    assert verdict.blocked
    assert verdict.reason is Reason.VIOLENCE
