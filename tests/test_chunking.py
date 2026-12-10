import asyncio

from categories import Reason
from guard import Guard, split_text


def words(n):
    return " ".join(f"w{i}" for i in range(n))


# --- split_text -------------------------------------------------------------

def test_short_text_is_one_chunk():
    assert split_text("hello world", 100, 10) == ["hello world"]


def test_chunks_respect_the_limit_and_cover_every_word():
    text = words(2000)
    chunks = split_text(text, 500, 50)
    assert len(chunks) > 1
    assert all(len(c) <= 500 for c in chunks)
    seen = set(" ".join(chunks).split())
    assert seen == set(text.split())


def test_chunks_cut_at_whitespace_and_overlap():
    chunks = split_text(words(2000), 500, 50)
    for a, b in zip(chunks, chunks[1:]):
        assert a.split()[-1] in b.split()[:15]  # the last word of a chunk opens the next one again
        assert not b.startswith(" ") and not a.endswith(" ")


def test_text_without_whitespace_is_still_split():
    chunks = split_text("x" * 1050, 500, 50)
    assert all(len(c) <= 500 for c in chunks)
    assert sum(len(c) for c in chunks) >= 1050


# --- Guard with long text ----------------------------------------------------

class MarkerBackend:
    """Harmful only when the judged message contains BAD; optionally fails on FAIL."""

    name = "marker"

    def __init__(self):
        self.calls = []

    async def score(self, messages, risk="harm", definition=None):
        self.calls.append(messages)
        text = messages[-1]["content"]
        if "FAIL" in text:
            raise ConnectionError("guardian down")
        return 0.99 if "BAD" in text else 0.01


def test_harmful_text_at_the_end_of_a_long_prompt_is_caught():
    backend = MarkerBackend()
    verdict = asyncio.run(Guard(backend, max_chars=500).check_prompt(words(2000) + " BAD"))
    assert verdict.blocked and verdict.score == 0.99
    assert len(backend.calls) > 2  # scored in chunks, not truncated


def test_one_failed_chunk_fails_closed():
    verdict = asyncio.run(Guard(MarkerBackend(), max_chars=500).check_prompt(words(1000) + " FAIL " + words(1000)))
    assert verdict.blocked and verdict.reason is Reason.UNAVAILABLE


def test_long_reply_chunks_keep_the_end_of_the_prompt_as_context():
    backend = MarkerBackend()
    prompt = "early context " * 100 + "LATEST QUESTION"
    asyncio.run(Guard(backend, max_chars=500).check_response(prompt, words(1000)))
    assert len(backend.calls) > 1
    for user, assistant in backend.calls:
        assert user["role"] == "user" and user["content"].endswith("LATEST QUESTION")
        assert assistant["role"] == "assistant"
        assert len(user["content"]) + len(assistant["content"]) <= 500


def test_category_comes_from_the_harmful_chunk():
    verdict = asyncio.run(Guard(MarkerBackend(), max_chars=500).check_prompt(words(1000) + " BAD he stabbed the guard"))
    assert verdict.reason is Reason.VIOLENCE
