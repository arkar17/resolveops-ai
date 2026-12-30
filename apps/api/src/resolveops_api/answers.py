"""What an answer may be, and the checks that model output must pass before anyone sees it.

These checks are structural. They prove that each quotation is really in a passage that was
supplied. They do not prove that the quotation supports the claim, or that the claim is true.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationError

from resolveops_api.answer_rules import (
    ORDER_NUMBER,
    addresses_an_ai,
    is_yes_no,
    loses_a_condition,
    names_an_order,
    not_found,
    part_of,
    required_records,
    withheld_spans,
)
from resolveops_api.retrieval import RetrievedPassage

MAX_OUTPUT_CHARS = 20_000
MIN_QUOTE_CHARS = 12
NUMBER = re.compile(r"[0-9]+(?:[.,:][0-9]+)*")


class Outcome(StrEnum):
    # Conclusions about the evidence.
    ANSWERED = "answered"
    PARTIALLY_ANSWERED = "partially_answered"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    CONFLICTING_EVIDENCE = "conflicting_evidence"
    # Failures. These say nothing about what the policies contain.
    GENERATION_UNAVAILABLE = "generation_unavailable"
    INVALID_GENERATION = "invalid_generation"
    EVIDENCE_CHANGED = "evidence_changed"


CONCLUSIONS = frozenset(
    {
        Outcome.ANSWERED,
        Outcome.PARTIALLY_ANSWERED,
        Outcome.INSUFFICIENT_EVIDENCE,
        Outcome.CONFLICTING_EVIDENCE,
    }
)


@dataclass(frozen=True)
class Usage:
    """What a provider reported for a reply that could not be used. It may still cost money."""

    model: str
    input_tokens: int
    output_tokens: int


class InvalidGeneration(Exception):
    """The output breaks a rule. The code is safe to store and log; the output is not."""

    def __init__(self, code: str, usage: Usage | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.usage = usage


def _plain(value: str) -> str:
    if any(ord(c) < 32 and c not in "\n\t" for c in value) or not value.strip():
        raise ValueError("must be visible text")
    return value.strip()


class _Generated(BaseModel):
    model_config = ConfigDict(extra="forbid")


class GeneratedCitation(_Generated):
    passage_id: Annotated[str, Field(max_length=100)]
    quote: Annotated[
        str,
        Field(max_length=1200, description="Copied exactly from the passage, without omissions."),
        AfterValidator(_plain),
    ]


class GeneratedClaim(_Generated):
    text: Annotated[str, Field(max_length=600), AfterValidator(_plain)]
    citations: Annotated[list[GeneratedCitation], Field(max_length=4)]


MissingKind = Literal["policy", "business_record", "question_detail"]


class GeneratedMissing(_Generated):
    """No free text: a note has no citation, so nobody could check what a model writes there."""

    kind: MissingKind = Field(
        description="policy: no passage covers it. business_record: it needs an order, payment "
        "or delivery record. question_detail: the question does not say enough."
    )
    question_part: Annotated[
        str,
        Field(max_length=300, description="The unanswered words, copied exactly from question."),
        AfterValidator(_plain),
    ]


class MissingInformation(BaseModel):
    """What staff see. Code writes the description."""

    kind: MissingKind
    description: str


class GeneratedAnswer(_Generated):
    """The only shape that a model may return."""

    outcome: Literal[
        "answered", "partially_answered", "insufficient_evidence", "conflicting_evidence"
    ]
    direct_answer: Literal["yes", "no", "not_applicable"]
    claims: Annotated[list[GeneratedClaim], Field(max_length=8)]
    missing_information: Annotated[list[GeneratedMissing], Field(max_length=5)]


@dataclass(frozen=True)
class Citation:
    passage_id: str
    quote: str  # The passage's own characters, from start to end.
    start: int  # Position in the passage text, in Unicode code points.
    end: int


@dataclass(frozen=True)
class Claim:
    text: str
    citations: list[Citation]
    # Numbers that are in neither the cited passages nor the question. A warning, not proof.
    unsupported_numbers: list[str]


@dataclass(frozen=True)
class CheckedAnswer:
    outcome: Outcome
    claims: list[Claim]
    limitations: list[str]  # Empty since policy-answer/v2. Older saved answers can have some.
    missing_information: list[MissingInformation]
    direct_answer: Literal["yes", "no"] | None = None


def check_output(output: str, question: str, passages: Sequence[RetrievedPassage]) -> CheckedAnswer:
    """Accept the whole output or none of it. A partly valid answer is never repaired."""
    if len(output) > MAX_OUTPUT_CHARS:
        raise InvalidGeneration("too_long")
    try:
        answer = GeneratedAnswer.model_validate_json(output)
    except ValidationError:
        # The original error contains the output, so tracebacks must not show it.
        raise InvalidGeneration("schema") from None
    supplied = {p.passage_id: p for p in passages}
    claims = [_check_claim(claim, question, supplied) for claim in answer.claims]
    outcome = Outcome(answer.outcome)
    cited = {c.passage_id for claim in claims for c in claim.citations}
    consistent = {
        Outcome.ANSWERED: bool(claims) and not answer.missing_information,
        Outcome.PARTIALLY_ANSWERED: bool(claims) and bool(answer.missing_information),
        Outcome.INSUFFICIENT_EVIDENCE: not claims and bool(answer.missing_information),
        # Both sides must be shown.
        Outcome.CONFLICTING_EVIDENCE: len(claims) >= 2 and len(cited) >= 2,
    }
    if not consistent[outcome]:
        raise InvalidGeneration("inconsistent_outcome")
    # No order records were supplied, so nothing can be known about an order.
    if names_an_order(question) and (
        outcome == Outcome.ANSWERED or answer.direct_answer != "not_applicable"
    ):
        raise InvalidGeneration("order_statement")
    direct = _check_direct_answer(answer.direct_answer, outcome, question)
    return CheckedAnswer(outcome, claims, [], _missing(answer, question), direct)


def _check_direct_answer(
    given: Literal["yes", "no", "not_applicable"], outcome: Outcome, question: str
) -> Literal["yes", "no"] | None:
    """Only its presence is checked. Whether yes or no is right needs a reader."""
    possible = (
        outcome in (Outcome.ANSWERED, Outcome.PARTIALLY_ANSWERED)
        and is_yes_no(question)
        and not names_an_order(question)
    )
    if given == "not_applicable":
        if possible:
            raise InvalidGeneration("no_direct_answer")
        return None
    if not possible:
        raise InvalidGeneration("unexpected_direct_answer")
    return given


def _missing(answer: GeneratedAnswer, question: str) -> list[MissingInformation]:
    notes = []
    for item in answer.missing_information:
        part = part_of(question, item.question_part)
        if part is None:
            raise InvalidGeneration("missing_not_in_question")
        if item.kind == "business_record":
            text = required_records(question)
        elif item.kind == "policy":
            text = not_found(part)
        else:
            text = f"The question does not say enough: “{part}”"
        notes.append(MissingInformation(kind=item.kind, description=text))
    # An order question always needs its records, also if the model did not say so.
    if names_an_order(question) and notes:
        notes.append(
            MissingInformation(kind="business_record", description=required_records(question))
        )
    return [note for i, note in enumerate(notes) if note not in notes[:i]]


def _check_claim(
    claim: GeneratedClaim, question: str, supplied: dict[str, RetrievedPassage]
) -> Claim:
    if not claim.citations:
        raise InvalidGeneration("missing_citation")
    citations = []
    for citation in claim.citations:
        passage = supplied.get(citation.passage_id)
        if passage is None:
            raise InvalidGeneration("unknown_passage")
        citations.append(_locate(citation.quote, passage))
    if addresses_an_ai(claim.text):
        raise InvalidGeneration("instruction_in_output")
    cited = [supplied[c.passage_id] for c in citations]
    known = " ".join(f"{p.title} {p.version} {p.section} {p.heading} {p.text}" for p in cited)
    for order in ORDER_NUMBER.findall(claim.text):
        if order.lower() not in known.lower():
            raise InvalidGeneration("order_statement")
    if loses_a_condition(claim.text, [p.text for p in cited], [c.quote for c in citations]):
        raise InvalidGeneration("dropped_condition")
    allowed = set(NUMBER.findall(known)) | set(NUMBER.findall(question))
    numbers = [n for n in NUMBER.findall(claim.text) if n not in allowed]
    return Claim(claim.text, citations, sorted(set(numbers)))


def _locate(quote: str, passage: RetrievedPassage) -> Citation:
    """Find the quotation. Only line breaks and repeated spaces may differ."""
    if len(quote) < min(MIN_QUOTE_CHARS, len(passage.text.strip())):
        raise InvalidGeneration("quote_too_short")
    match = re.search(r"\s+".join(re.escape(word) for word in quote.split()), passage.text)
    if match is None:
        raise InvalidGeneration("quote_mismatch")
    # The model did not receive this text, and it is not a rule for staff.
    if any(
        match.start() < end and start < match.end() for start, end in withheld_spans(passage.text)
    ):
        raise InvalidGeneration("withheld_text")
    return Citation(passage.passage_id, match.group(), match.start(), match.end())
