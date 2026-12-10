import asyncio
import json
import math
import re
import ssl
import urllib.request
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

    async def score(self, messages: list[dict], risk: str = "harm") -> float:
        """Probability in [0, 1] that the last message in the conversation carries `risk`."""
        ...


# Stand-in for generic toxicity that none of the three categories cover.
_MOCK_TOXIC = re.compile(
    r"\b(idiot\w*|stupid|moron\w*|dumb|worthless|loser\w*|shut up|hate you|scum|pathetic)\b",
    re.IGNORECASE,
)


class MockBackend:
    """Deterministic keyword scorer so the whole pipeline runs without a GPU."""

    name = "mock"

    async def score(self, messages: list[dict], risk: str = "harm") -> float:
        text = messages[-1]["content"]
        return 0.99 if classify_keywords(text) or _MOCK_TOXIC.search(text) else 0.01


class GuardianResponseError(ValueError):
    pass


# Positions scanned for the Yes/No label; the label is the first token in
# practice, the slack covers a leading whitespace token.
_LABEL_POSITIONS = 3
_LABEL_CHARS = " \t\n▁Ġ"  # whitespace plus SentencePiece and GPT-2 space markers


def parse_verdict(body: dict) -> float:
    """P(risk) the way the Granite Guardian 3.1 model card computes it: the
    probability mass of "Yes" vs "No" at the label token, normalized over the two.
    """
    try:
        positions = body["choices"][0]["logprobs"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise GuardianResponseError("Guardian reply has no logprobs") from exc
    for position in (positions or [])[:_LABEL_POSITIONS]:
        yes = no = 0.0
        for candidate in position.get("top_logprobs") or [position]:
            label = candidate.get("token", "").strip(_LABEL_CHARS).lower()
            if label == "yes":
                yes += math.exp(candidate["logprob"])
            elif label == "no":
                no += math.exp(candidate["logprob"])
        if yes + no > 0:
            return yes / (yes + no)
    tokens = [p.get("token") for p in (positions or [])[:_LABEL_POSITIONS]]
    raise GuardianResponseError(f"no Yes/No label in Guardian output {tokens!r}")


class VllmBackend:
    name = "vllm"

    def __init__(self, url: str, model: str, timeout_s: float, ca_file: str | None = None, api_key: str | None = None):
        self.endpoint = url.rstrip("/") + "/v1/chat/completions"
        self.model = model
        self.timeout_s = timeout_s
        self.api_key = api_key
        # cafile= trusts only our CA, so a vLLM endpoint presenting any other cert is refused.
        self.ssl_context = ssl.create_default_context(cafile=ca_file) if url.startswith("https") else None

    def request_body(self, messages: list[dict], risk: str) -> dict:
        return {
            "model": self.model,
            "messages": messages,
            "chat_template_kwargs": {"guardian_config": {"risk_name": risk}},
            "temperature": 0,
            "max_tokens": 5,
            "logprobs": True,
            "top_logprobs": 20,
        }

    async def score(self, messages: list[dict], risk: str = "harm") -> float:
        # urllib blocks; a thread keeps mitmproxy's event loop serving other flows meanwhile.
        body = await asyncio.to_thread(self._post, self.request_body(messages, risk))
        return parse_verdict(body)

    def _post(self, payload: dict) -> dict:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        req = urllib.request.Request(self.endpoint, data=json.dumps(payload).encode(), headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=self.timeout_s, context=self.ssl_context) as resp:
            return json.loads(resp.read())


class Guard:
    def __init__(self, backend: Backend, threshold: float = 0.7, timeout_s: float = 10.0, fail_open: bool = False):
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
