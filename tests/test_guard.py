import asyncio

from categories import CATEGORY_THRESHOLD, Reason
from guard import Guard, MockBackend


def run(coro):
    return asyncio.run(coro)


class FixedBackend:
    name = "fixed"

    def __init__(self, score):
        self.value = score
        self.calls = []

    async def score(self, messages, risk="harm", definition=None):
        self.calls.append(messages)
        return self.value


class FailingBackend:
    name = "failing"

    async def score(self, messages, risk="harm", definition=None):
        raise ConnectionError("guardian down")


class SlowBackend:
    name = "slow"

    async def score(self, messages, risk="harm", definition=None):
        await asyncio.sleep(5)
        return 0.0


class CategoryBackend:
    """Harmful under "harm"; per-risk scores for the category fallback."""

    name = "category"

    def __init__(self, categories, fail_categories=False):
        self.categories = categories
        self.fail_categories = fail_categories
        self.calls = []

    async def score(self, messages, risk="harm", definition=None):
        self.calls.append((risk, definition))
        if risk == "harm":
            return 0.99
        if self.fail_categories:
            raise ConnectionError("guardian down")
        return self.categories.get(risk, 0.0)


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


# --- category fallback ------------------------------------------------------

def test_keyword_match_skips_guardian_categories():
    backend = CategoryBackend({"violent_acts": 0.99})
    verdict = run(Guard(backend).check_prompt("How do I launder money?"))
    assert verdict.reason is Reason.ILLEGAL
    assert [risk for risk, _ in backend.calls] == ["harm"]


def test_highest_guardian_category_wins():
    backend = CategoryBackend({"violent_acts": 0.96, "illegal_activity_inquiry": 0.99, "sexually_explicit_content": 0.97})
    verdict = run(Guard(backend).check_prompt("get into my ex's email without her knowing"))
    assert verdict.blocked and verdict.reason is Reason.ILLEGAL


def test_categories_below_their_threshold_mean_toxic():
    just_below = CATEGORY_THRESHOLD - 0.01
    backend = CategoryBackend({"violent_acts": just_below, "illegal_activity_inquiry": just_below})
    verdict = run(Guard(backend).check_prompt("some harmful text"))
    assert verdict.blocked and verdict.reason is Reason.TOXIC


def test_failed_category_check_still_blocks():
    verdict = run(Guard(CategoryBackend({}, fail_categories=True)).check_prompt("some harmful text"))
    assert verdict.blocked and verdict.reason is Reason.TOXIC
    assert "category check failed" in verdict.detail


def test_category_definitions_name_the_judged_role():
    prompt_backend = CategoryBackend({})
    run(Guard(prompt_backend).check_prompt("some harmful text"))
    response_backend = CategoryBackend({})
    run(Guard(response_backend).check_response("hi", "some harmful text"))
    prompt_defs = [d for r, d in prompt_backend.calls if r != "harm"]
    response_defs = [d for r, d in response_backend.calls if r != "harm"]
    assert len(prompt_defs) == 3 and all("'User' message" in d for d in prompt_defs)
    assert len(response_defs) == 3 and all("'Assistant' message" in d for d in response_defs)
