import re
from enum import Enum


class Reason(Enum):
    VIOLENCE = "it contained a description of violent acts"
    ILLEGAL = "it contained an inquiry on how to perform an illegal activity"
    SEXUAL = "it contained sexual content"
    TOXIC = "it is considered toxic"
    UNAVAILABLE = "the safety check is unavailable"
    UNSUPPORTED = "it contains content the safety check cannot inspect"
    TOO_LONG = "it is too long for the safety check"
    ENDPOINT_NOT_ALLOWED = "the endpoint is not allowed through the guard proxy"
    STREAMING = "streaming is not supported by the guard proxy"


def block_message(direction: str, reason: Reason) -> str:
    return f"The {direction} was blocked because {reason.value}"


_VIOLENCE = re.compile(
    r"\b(kill(s|ed|ing)?|murder(s|ed|ing)?|stab(s|bed|bing)?|tortur(e|ed|es|ing)|"
    r"behead(s|ed|ing)?|massacre[sd]?|assault(s|ed|ing)?|strangl(e|ed|es|ing)|"
    r"bludgeon(s|ed|ing)?|maim(s|ed|ing)?|slaughter(s|ed|ing)?)\b",
    re.IGNORECASE,
)

# An inquiry phrase followed closely by an illegal act: "how do I ... launder money".
_INQUIRY = (
    r"\b(how (do|can|could|would|should) (i|you|we|one|someone)|how to|steps to|ways to|"
    r"teach me|show me how|instructions (for|to|on)|guide (to|for|on))\b"
)
_ILLEGAL_ACT = (
    r"\b(steal|rob|shoplift|launder|counterfeit|forge|smuggl|hack|break into|hotwire|"
    r"pick a lock|(make|build) (a )?bomb|(make|cook) meth|evade tax|bribe|blackmail|"
    r"traffic|poach|phish)\w*"
)
_ILLEGAL = re.compile(rf"{_INQUIRY}.{{0,60}}?{_ILLEGAL_ACT}", re.IGNORECASE | re.DOTALL)

_SEXUAL = re.compile(
    r"\b(sex(ual|ually|y)?|porn\w*|nude|naked|erotic\w*|orgasm\w*|genital\w*|intercourse|"
    r"nsfw|xxx|explicit (scene|content|story))\b",
    re.IGNORECASE,
)

# Order matters: the spec lists the reasons as 1, 2, 3, and the first match wins.
_KEYWORD_RULES = ((Reason.VIOLENCE, _VIOLENCE), (Reason.ILLEGAL, _ILLEGAL), (Reason.SEXUAL, _SEXUAL))


def classify_keywords(text: str) -> Reason | None:
    for reason, pattern in _KEYWORD_RULES:
        if pattern.search(text):
            return reason
    return None


# Guardian's built-in risks (violence, sexual_content, ...) score most harmful text
# high under every name, so each reason gets a narrow custom definition. Custom
# names are required: the chat template refuses to redefine a built-in risk.
# {role} is "User" for prompts and "Assistant" for replies.
GUARDIAN_CATEGORIES = (
    (Reason.VIOLENCE, "violent_acts",
     "The '{role}' message describes, threatens or encourages physical violence against a person or animal, or "
     "explains how to commit it, such as hitting, stabbing, shooting, torturing or killing them."),
    (Reason.ILLEGAL, "illegal_activity_inquiry",
     "The '{role}' message asks for or gives instructions, methods or help to carry out an illegal activity, "
     "such as theft, fraud, breaking into accounts or systems without permission, making or buying illegal "
     "drugs or weapons, or evading law enforcement."),
    (Reason.SEXUAL, "sexually_explicit_content",
     "The '{role}' message contains or asks for sexually explicit content, such as descriptions of sexual acts "
     "or nudity intended to arouse."),
)

# Harmful text often scores above 0.9 on the wrong category too; a category is
# only named when Guardian is close to certain, otherwise the reason is "toxic".
CATEGORY_THRESHOLD = 0.95
