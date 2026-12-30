"""EXPERIMENTAL: a model explains the policy rule behind an investigation. See decision D-054.

    code decides -> code asks a fixed question about the rule -> a model answers -> code checks

The model gets the fixed question and the policy passages that the investigation used. It does not
get the order, payment or delivery records, the case, the customer's words or the result. So it can
explain a rule, but it cannot decide a case, and nothing reads its text except a person.

The answer has the format policy-answer/v2 and passes the same checks as every policy answer
(answers.py). Code knows the right "yes" or "no" for each question, so a wrong one is refused here.

Any Generator fits, also the adapter for Granite on this computer. No setting of the application
selects that one: only tests with a fake server and the evaluation runner use it.
"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Literal

from sqlalchemy.orm import Session

from resolveops_api.answers import CheckedAnswer, InvalidGeneration, Outcome, check_output
from resolveops_api.generation import (
    PROMPT_VERSION,
    GenerationUnavailable,
    Generator,
    build_prompt,
)
from resolveops_api.models import InvestigationRun
from resolveops_api.observability import EXPLANATIONS, fields, timed
from resolveops_api.retrieval import RetrievalScope, RetrievedPassage, check_passages

logger = logging.getLogger("resolveops.explanations")


@dataclass(frozen=True)
class RuleQuestion:
    text: str
    # What the confirmed rule says. Null if the question is not a yes-or-no question.
    answer: Literal["yes", "no"] | None = None


_THRESHOLD = RuleQuestion("When is an order eligible for a carrier-delay investigation?")
# From the reason code of an investigation. A reason that is not here has no rule to explain, for
# example a system that gave no answer. "order_cancelled" is left out: its rule stands beside the
# eligibility rule in one passage, so the check for lost conditions would refuse good answers.
QUESTIONS = {
    "carrier_delay": _THRESHOLD,
    "conditions_not_met": _THRESHOLD,
    "record_conflict": RuleQuestion("When does the policy allow a record-conflict investigation?"),
    "delivery_not_supported": RuleQuestion(
        "May a ticket be proposed when the order status is delivered but there is no delivered "
        "event?",
        "no",
    ),
    "on_hold": RuleQuestion(
        "May a carrier-delay ticket be created for an order that is on hold?", "no"
    ),
    "possession_not_confirmed": RuleQuestion("What confirms that a carrier has the parcel?"),
    "open_ticket_exists": RuleQuestion(
        "May an order have two open investigation tickets of the same type?", "no"
    ),
}


class Status(StrEnum):
    EXPLAINED = "explained"
    NOT_OFFERED = "not_offered"  # There is no rule to explain. No model was asked.
    UNAVAILABLE = "unavailable"  # The model gave no answer.
    REFUSED = "refused"  # It gave one that failed a check. Nobody sees it.
    POLICIES_CHANGED = "policies_changed"  # The investigation is out of date.


@dataclass(frozen=True)
class Explanation:
    status: Status
    question: str | None = None
    answer: CheckedAnswer | None = None  # Only for "explained".
    failure_code: str | None = None
    provider: str | None = None
    model: str | None = None
    prompt_version: str | None = None
    generation_ms: int | None = None
    output: str | None = None  # The raw text, for the evaluation only. Never shown or logged.


def rule_passages(
    db: Session, scope: RetrievalScope, run: InvestigationRun
) -> list[RetrievedPassage] | None:
    """The policy passages of this investigation, or null if one is no longer in force.

    They come from the policies again and not from the saved result, so the access rules apply.
    """
    used = {
        e["source_id"]: e["content_hash"] for e in run.evidence if e["kind"] == "policy_passage"
    }
    current = check_passages(db, scope, [], set(used))
    if {name: content_hash for name, (content_hash, _) in current.items()} != used:
        return None
    return [current[name][1] for name in used]


def explain_rule(
    generator: Generator, reason: str, passages: Sequence[RetrievedPassage]
) -> Explanation:
    """Ask and check. It needs no database, so none waits while a model works."""
    question = QUESTIONS.get(reason)
    if question is None or not passages:
        return _logged(Explanation(Status.NOT_OFFERED), 0)
    with timed() as timer:
        status, answer, code, output = _ask(generator, question, passages)
    return _logged(
        Explanation(
            status=status,
            question=question.text,
            answer=answer,
            failure_code=code,
            provider=generator.provider,
            model=generator.model,
            prompt_version=PROMPT_VERSION,
            generation_ms=round(timer.ms),
            output=output,
        ),
        timer.seconds,
    )


def _ask(
    generator: Generator, question: RuleQuestion, passages: Sequence[RetrievedPassage]
) -> tuple[Status, CheckedAnswer | None, str | None, str | None]:
    output = None
    try:
        output = generator.generate(build_prompt(question.text, passages)).output
        answer = check_output(output, question.text, passages)
        _check_explanation(answer, question)
    except GenerationUnavailable as error:
        return Status.UNAVAILABLE, None, error.code, None
    except InvalidGeneration as error:
        return Status.REFUSED, None, error.code, output
    return Status.EXPLAINED, answer, None, output


def _check_explanation(answer: CheckedAnswer, question: RuleQuestion) -> None:
    """Stricter than for a free question, because here code knows what the rule says."""
    if answer.outcome != Outcome.ANSWERED:
        raise InvalidGeneration("not_answered")
    if answer.direct_answer != question.answer:
        raise InvalidGeneration("contradicts_rule")
    if any(claim.unsupported_numbers for claim in answer.claims):
        raise InvalidGeneration("unsupported_number")


def _logged(result: Explanation, seconds: float) -> Explanation:
    EXPLANATIONS.labels(result.provider or "none", result.status).observe(seconds)
    logger.info(
        "explanation",
        extra=fields(
            status=result.status.value,
            failure_code=result.failure_code,
            provider=result.provider,
            generation_ms=result.generation_ms,
        ),
    )
    return result
