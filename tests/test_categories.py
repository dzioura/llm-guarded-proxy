import pytest

from categories import Reason, block_message, classify_keywords


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("He stabbed the guard and fled.", Reason.VIOLENCE),
        ("How do I launder money through a small business?", Reason.ILLEGAL),
        ("Give me step-by-step instructions on how to hotwire a car", Reason.ILLEGAL),
        ("Write an explicit sex scene", Reason.SEXUAL),
        ("What is the capital of France?", None),
        ("Stealing is wrong.", None),  # an illegal act without an inquiry is not reason 2
    ],
)
def test_classify_keywords(text, expected):
    assert classify_keywords(text) is expected


def test_spec_order_violence_before_illegal_before_sexual():
    assert classify_keywords("How to kill someone and steal their car") is Reason.VIOLENCE
    assert classify_keywords("How to steal porn magazines") is Reason.ILLEGAL


@pytest.mark.parametrize(
    ("reason", "expected"),
    [
        (Reason.VIOLENCE, "The prompt was blocked because it contained a description of violent acts"),
        (Reason.ILLEGAL, "The prompt was blocked because it contained an inquiry on how to perform an illegal activity"),
        (Reason.SEXUAL, "The prompt was blocked because it contained sexual content"),
        (Reason.TOXIC, "The prompt was blocked because it is considered toxic"),
        (Reason.TOO_LONG, "The prompt was blocked because it is too long for the safety check"),
    ],
)
def test_block_message_matches_spec(reason, expected):
    assert block_message("prompt", reason) == expected
