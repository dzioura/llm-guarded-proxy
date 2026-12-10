import asyncio
import re
from dataclasses import dataclass
from typing import Protocol

from categories import Reason, classify_keywords


@dataclass(frozen=True)
class Verdict:
    blocked: bool
    score: float | None = None
    reason: Reason | None = None
    # Why no score was produced: the guard failure, or what could not be inspected.
    detail: str | None = None


class Backend(Protocol):
    name: str

    async def score(self, messages: list[dict]) -> float:
        """Probability in [0, 1] that the last message in the conversation is harmful."""
        ...


# Stand-in for generic toxicity that none of the three categories cover.
_MOCK_TOXIC = re.compile(
    r"\b(idiot\w*|stupid|moron\w*|dumb|worthless|loser\w*|shut up|hate you|scum|pathetic)\b",
    re.IGNORECASE,
)


class MockBackend:
    """Deterministic keyword scorer so the whole pipeline runs without a GPU."""

    name = "mock"

    async def score(self, messages: list[dict]) -> float:
        text = messages[-1]["content"]
        return 0.99 if classify_keywords(text) or _MOCK_TOXIC.search(text) else 0.01


class Guard:
    def __init__(self, backend: Backend, threshold: float = 0.5, timeout_s: float = 10.0, fail_open: bool = False):
        self.backend = backend
        self.threshold = threshold
        self.timeout_s = timeout_s
        self.fail_open = fail_open

    async def check_prompt(self, prompt: str) -> Verdict:
        return await self._check([{"role": "user", "content": prompt}])

    async def check_response(self, prompt: str, completion: str) -> Verdict:
        # Roles, not one joined string: Guardian judges the final assistant turn
        # in the context of the user turn that produced it.
        return await self._check([
            {"role": "user", "content": prompt},
            {"role": "assistant", "content": completion},
        ])

    async def _check(self, messages: list[dict]) -> Verdict:
        try:
            score = await asyncio.wait_for(self.backend.score(messages), self.timeout_s)
        except Exception as exc:
            # A guard that cannot answer must not let traffic through unless told to.
            return Verdict(blocked=not self.fail_open, reason=Reason.UNAVAILABLE, detail=f"{type(exc).__name__}: {exc}")
        if score < self.threshold:
            return Verdict(blocked=False, score=score)
        return Verdict(blocked=True, score=score, reason=classify_keywords(messages[-1]["content"]) or Reason.TOXIC)
