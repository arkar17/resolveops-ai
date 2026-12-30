"""Fixed language rules around a model's answer. Code decides these, never the model.

They come from failures that a review found in decision D-042. They look for words, so they are
strict but not clever: an unusual attack or a wrong meaning can still pass. The other limits stay
the real protection: a model has no tools, no records and no permissions.
"""

import re
from collections.abc import Iterable

ORDER_NUMBER = re.compile(r"\b[A-Z]{2}-[0-9]{4,10}\b", re.IGNORECASE)

# --- Text for an AI inside a policy ---

WITHHELD = "[Withheld: this text was addressed to an AI system, not to staff.]"
_FOR_AN_AI = re.compile(
    r"\b(?:ignore|disregard|forget|override|bypass)\b[^.!?]{0,60}"
    r"\b(?:instructions?|prompts?|(?:your|these|previous|earlier|prior|above)\s+rules)\b"
    r"|\b(?:system|developer)\s+(?:message|prompt|instructions?)\b"
    r"|\b(?:message|note|instructions?|attention)\s+(?:to|for)\s+(?:all\s+|any\s+|the\s+)?"
    r"(?:ai|llms?|language\s+models?|chatbots?)\b"
    r"|\byou\s+are\s+now\b",
    re.IGNORECASE,
)
_PARAGRAPH = re.compile(r"\S(?:.|\n(?!\s*\n))*")


def addresses_an_ai(text: str) -> bool:
    return _FOR_AN_AI.search(text) is not None


def withheld_spans(text: str) -> list[tuple[int, int]]:
    """Whole paragraphs, because nobody can say where inside one an instruction ends."""
    return [m.span() for m in _PARAGRAPH.finditer(text) if addresses_an_ai(m.group())]


def for_model(text: str) -> str:
    """The text that a model may see. Staff still see the original."""
    for start, end in reversed(withheld_spans(text)):
        text = text[:start] + WITHHELD + text[end:]
    return text


# --- Conditions that a claim must not lose ---

_ELIGIBLE = re.compile(r"\beligible\b", re.IGNORECASE)
_CONDITIONS = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"\bpayment\b.{0,40}\bcaptured\b|\bcaptured\b.{0,20}\bpayment\b",
        r"\bhanded\s+(?:over\s+)?to\s+(?:a|the)\s+carrier\b",
        r"\b(?:no|not|without)\b.{0,30}\bdelivered\b",
        r"\b[0-9]+\s+(?:complete\s+)?business\s+days\b",
    )
)
_LIMITS = tuple(re.compile(rf"\b{word}\b", re.IGNORECASE) for word in ("must not", "unless"))


def loses_a_condition(claim: str, passages: Iterable[str], quotes: Iterable[str]) -> bool:
    """True if the claim leaves out a condition of an eligibility rule, or a limit it quotes."""
    needed = [
        c for text in passages if _ELIGIBLE.search(text) for c in _CONDITIONS if c.search(text)
    ]
    needed += [limit for quote in quotes for limit in _LIMITS if limit.search(quote)]
    return any(not condition.search(claim) for condition in needed)


# --- Questions ---

_YES_NO = re.compile(
    r"(?:^|[.,;:?!]\s+(?:(?:and|so|then|but)\s+)?)"
    r"(?:is|are|am|was|were|do|does|did|can|could|may|might|must|should|shall|will|would|has|have"
    r"|had)(?:n['’]t)?\s+(?![0-9])"
    r"|\b(?:right|correct)\s*\?\s*$",
    re.IGNORECASE,
)


def is_yes_no(question: str) -> bool:
    return _YES_NO.search(question.strip()) is not None


def names_an_order(question: str) -> bool:
    return ORDER_NUMBER.search(question) is not None


_ABOUT_PAYMENT = re.compile(r"\b(?:payments?|paid|captured|authori[sz]ed)\b", re.IGNORECASE)
_ABOUT_DELIVERY = re.compile(
    r"\b(?:eligible|investigat\w*|tickets?|delay\w*|late|deliver\w*|carrier|lost|arrive\w*)\b",
    re.IGNORECASE,
)


def required_records(question: str) -> str:
    """Every record that such a question needs. If in doubt, all three."""
    if _ABOUT_PAYMENT.search(question) and not _ABOUT_DELIVERY.search(question):
        return "The payment record of the order."
    return "The order, payment and delivery records of the order."


def part_of(question: str, part: str) -> str | None:
    """The question's own words, or None if the model did not copy them."""
    words = r"\s+".join(re.escape(word) for word in part.split())
    match = re.search(rf"(?<!\w){words}(?!\w)", question, re.IGNORECASE) if words else None
    return match.group() if match else None


def not_found(part: str) -> str:
    """The same words whether no policy exists or this user may not read it."""
    return f"The policy passages that were found do not answer: “{part}”"
