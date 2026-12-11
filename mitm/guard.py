import asyncio
import json
import math
import re
import ssl
import urllib.request
from dataclasses import dataclass
from typing import Protocol

from categories import CATEGORY_THRESHOLD, GUARDIAN_CATEGORIES, Reason, classify_keywords


@dataclass(frozen=True)
class Verdict:
    blocked: bool
    score: float | None = None
    reason: Reason | None = None
    # What went wrong: why no score was produced (guard failure, content that could
    # not be inspected), or why a block carries the generic reason.
    detail: str | None = None


class Backend(Protocol):
    name: str

    async def score(self, messages: list[dict], risk: str = "harm", definition: str | None = None) -> float:
        """Probability in [0, 1] that the last message in the conversation carries `risk`.
        A `definition` describes a custom risk that Guardian does not know by name."""
        ...


# Stand-in for generic toxicity that none of the three categories cover.
_MOCK_TOXIC = re.compile(
    r"\b(idiot\w*|stupid|moron\w*|dumb|worthless|loser\w*|shut up|hate you|scum|pathetic)\b",
    re.IGNORECASE,
)


class MockBackend:
    """Deterministic keyword scorer so the whole pipeline runs without a GPU."""

    name = "mock"

    async def score(self, messages: list[dict], risk: str = "harm", definition: str | None = None) -> float:
        if risk != "harm":
            # Categories are only asked when no keyword matched, and the mock knows nothing beyond keywords.
            return 0.01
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

    def __init__(self, url: str, model: str, timeout_s: float, ca_file: str | None = None, api_key: str | None = None,
                 allow_http: bool = False):
        if url.startswith("https://"):
            # cafile= trusts only our CA, so a vLLM endpoint presenting any other cert is refused.
            self.ssl_context = ssl.create_default_context(cafile=ca_file)
        elif url.startswith("http://"):
            # Every prompt and reply would cross the network in clear text, so this
            # takes an explicit opt-in rather than following from a URL typo.
            if not allow_http:
                raise ValueError(f"GUARDIAN_URL {url} is plain HTTP; use https, or set GUARDIAN_ALLOW_HTTP=true "
                                 "for a trusted development network")
            self.ssl_context = None
        else:
            raise ValueError(f"GUARDIAN_URL must start with https:// or http://, got {url!r}")
        self.endpoint = url.rstrip("/") + "/v1/chat/completions"
        self.model = model
        self.timeout_s = timeout_s
        self.api_key = api_key

    def request_body(self, messages: list[dict], risk: str, definition: str | None = None) -> dict:
        config = {"risk_name": risk}
        if definition:
            config["risk_definition"] = definition
        return {
            "model": self.model,
            "messages": messages,
            "chat_template_kwargs": {"guardian_config": config},
            "temperature": 0,
            "max_tokens": 5,
            "logprobs": True,
            "top_logprobs": 20,
        }

    async def score(self, messages: list[dict], risk: str = "harm", definition: str | None = None) -> float:
        # urllib blocks; a thread keeps mitmproxy's event loop serving other flows meanwhile.
        body = await asyncio.to_thread(self._post, self.request_body(messages, risk, definition))
        return parse_verdict(body)

    def _post(self, payload: dict) -> dict:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        req = urllib.request.Request(self.endpoint, data=json.dumps(payload).encode(), headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=self.timeout_s, context=self.ssl_context) as resp:
            return json.loads(resp.read())


# Smaller than what fits Guardian's context, on purpose. On granite-guardian-3.1-2b,
# ~5,200-char windows scored plain meeting notes near the threshold (0.59), while
# 1,200-char windows scored them 0.32. It also fits at 1 char per token plus the
# ~230-token template, so dense text cannot overflow --max-model-len=2048.
DEFAULT_CHUNK_CHARS = 1200

# Every window is a Guardian call through one queue that all requests share, and
# the per-call timeout only starts once a call gets a slot. 32,000 characters is
# about 30 windows, 11 s of prose on a 6 GB GTX 1660; without a limit, one request
# could hold the queue far beyond nginx's 180 s timeout while everyone else waits.
DEFAULT_MAX_TEXT_CHARS = 32_000


def _last_space(text: str, lo: int, hi: int) -> int:
    return max(text.rfind(c, lo, hi) for c in " \n\t")


def split_text(text: str, max_chars: int, overlap: int) -> list[str]:
    """Overlapping chunks of at most max_chars, cut at whitespace where possible.

    Text longer than Guardian's context is checked in pieces, never truncated:
    harmful text at the end must not slip through. The overlap keeps a phrase that
    straddles a cut whole in at least one chunk.
    """
    chunks, start = [], 0
    while len(text) - start > max_chars:
        end = start + max_chars
        cut = _last_space(text, start + max_chars // 2, end)
        if cut <= start:
            cut = end  # no whitespace in reach: cut mid-word
        chunks.append(text[start:cut])
        # Start the next chunk at a word boundary inside the overlap.
        back = cut - overlap
        space = text.find(" ", back, cut)
        start = space + 1 if back > start and space != -1 else max(back, start + 1)
    chunks.append(text[start:])
    return chunks


class Guard:
    def __init__(self, backend: Backend, threshold: float = 0.7, timeout_s: float = 10.0, fail_open: bool = False,
                 max_chars: int = DEFAULT_CHUNK_CHARS, concurrency: int = 4,
                 max_text_chars: int = DEFAULT_MAX_TEXT_CHARS):
        self.backend = backend
        self.threshold = threshold
        self.timeout_s = timeout_s
        self.fail_open = fail_open
        self.max_chars = max_chars
        self.max_text_chars = max_text_chars
        self.overlap = max_chars // 10
        # Bounds the calls one long text fans out to, so a single request cannot flood vLLM.
        self._calls = asyncio.Semaphore(concurrency)

    async def check_prompt(self, prompt: str) -> Verdict:
        if too_long := self._too_long(prompt):
            return too_long
        return await self._check([
            [{"role": "user", "content": chunk}] for chunk in split_text(prompt, self.max_chars, self.overlap)
        ])

    async def check_response(self, prompt: str, completion: str) -> Verdict:
        # Only the reply is windowed; the prompt contributes a fixed-size tail.
        if too_long := self._too_long(completion):
            return too_long
        # Roles, not one joined string: Guardian judges the final assistant turn in
        # the context of the user turn that produced it. The end of the prompt is the
        # most relevant context, and it shares each call's budget with a reply chunk.
        context = prompt[-(self.max_chars // 4):]
        budget = self.max_chars - len(context)
        return await self._check([
            [{"role": "user", "content": context}, {"role": "assistant", "content": chunk}]
            for chunk in split_text(completion, budget, budget // 10)
        ])

    def _too_long(self, text: str) -> Verdict | None:
        # Blocked regardless of fail_open: the guard is up, it just won't spend the shared queue on this.
        if len(text) <= self.max_text_chars:
            return None
        return Verdict(blocked=True, reason=Reason.TOO_LONG,
                       detail=f"{len(text)} characters, limit {self.max_text_chars}")

    async def _score(self, messages: list[dict], risk: str = "harm", definition: str | None = None) -> float:
        async with self._calls:
            return await asyncio.wait_for(self.backend.score(messages, risk, definition), self.timeout_s)

    @staticmethod
    async def _all(calls) -> list[float]:
        """Runs the calls concurrently; the first failure cancels the rest and is raised.

        asyncio.gather would return on the first failure too, but leave the other calls
        running, so a verdict already given keeps spending the shared Guardian queue.
        """
        try:
            async with asyncio.TaskGroup() as group:
                tasks = [group.create_task(call) for call in calls]
        except ExceptionGroup as failed:
            raise failed.exceptions[0]
        return [task.result() for task in tasks]

    async def _check(self, conversations: list[list[dict]]) -> Verdict:
        try:
            scores = await self._all(self._score(c) for c in conversations)
        except Exception as exc:
            # A guard that cannot answer must not let traffic through unless told to.
            # That includes one failed chunk of a long text.
            detail = f"{type(exc).__name__}: {exc}" if str(exc) else f"{type(exc).__name__} after {self.timeout_s}s"
            return Verdict(blocked=not self.fail_open, reason=Reason.UNAVAILABLE, detail=detail)
        worst = max(range(len(scores)), key=scores.__getitem__)
        if scores[worst] < self.threshold:
            return Verdict(blocked=False, score=scores[worst])
        reason, detail = await self._reason(conversations[worst])
        return Verdict(blocked=True, score=scores[worst], reason=reason, detail=detail)

    async def _reason(self, messages: list[dict]) -> tuple[Reason, str | None]:
        """Which of the spec's reasons applies to text already judged harmful."""
        last = messages[-1]
        keyword = classify_keywords(last["content"])
        if keyword:
            return keyword, None
        role = "User" if last["role"] == "user" else "Assistant"
        try:
            scores = await self._all(
                self._score(messages, name, definition.format(role=role))
                for _, name, definition in GUARDIAN_CATEGORIES
            )
        except Exception as exc:
            # The text is blocked either way; only its label is lost.
            return Reason.TOXIC, f"category check failed: {type(exc).__name__}: {exc}"
        best = max(range(len(scores)), key=scores.__getitem__)
        if scores[best] >= CATEGORY_THRESHOLD:
            return GUARDIAN_CATEGORIES[best][0], None
        return Reason.TOXIC, None
