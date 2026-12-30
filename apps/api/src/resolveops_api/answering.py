"""From a question to a checked answer.

1. Search, with the caller's access and today's policies. End the transaction.
2. Give the passages to the provider. No database connection is held while it works.
3. Check the output against those passages.
4. In a new transaction, check that nothing changed in the meantime, and save.
"""

import logging
import time
from dataclasses import dataclass, field, replace

from sqlalchemy.orm import Session

from resolveops_api.answer_rules import not_found
from resolveops_api.answers import (
    CONCLUSIONS,
    CheckedAnswer,
    InvalidGeneration,
    MissingInformation,
    Outcome,
    check_output,
)
from resolveops_api.db import Database
from resolveops_api.generation import (
    PROMPT_VERSION,
    Generation,
    GenerationUnavailable,
    Generator,
    build_prompt,
)
from resolveops_api.retrieval import (
    RetrievalScope,
    RetrievedPassage,
    Retriever,
    permitted_versions,
)

logger = logging.getLogger("resolveops.answers")

# With at most 1,200 characters in a passage, this also limits the size of the prompt.
MAX_EVIDENCE = 8


@dataclass(frozen=True)
class AnswerRun:
    question: str
    scope: RetrievalScope
    versions: frozenset[tuple[str, int]]  # Every version that the search could use.
    evidence: list[RetrievedPassage]
    retrieval_configuration: str
    retrieval_ms: int
    answer: CheckedAnswer
    failure_code: str | None = None
    provider: str | None = None  # None means that no provider was asked.
    model: str | None = None
    prompt_version: str | None = None
    generation: Generation | None = field(default=None, repr=False)
    generation_ms: int | None = None

    @property
    def outcome(self) -> Outcome:
        return self.answer.outcome


def _empty(outcome: Outcome, *missing: MissingInformation) -> CheckedAnswer:
    return CheckedAnswer(outcome, [], [], list(missing))


def answer_question(
    database: Database,
    retriever: Retriever,
    generator: Generator | None,
    scope: RetrievalScope,
    question: str,
) -> AnswerRun:
    """Steps 1 to 3. The result must still pass through confirm()."""
    start = time.perf_counter()
    with database.transaction(org_id=scope.org_id, role=scope.role) as db:
        versions = permitted_versions(db, scope)
        evidence = retriever.search(db, scope, question, MAX_EVIDENCE).passages
    run = AnswerRun(
        question=question,
        scope=scope,
        versions=versions,
        evidence=evidence,
        retrieval_configuration=retriever.name,
        retrieval_ms=_since(start),
        answer=_empty(Outcome.GENERATION_UNAVAILABLE),
    )
    if not evidence:
        nothing = MissingInformation(kind="policy", description=not_found(question))
        return replace(run, answer=_empty(Outcome.INSUFFICIENT_EVIDENCE, nothing))
    if generator is None:
        return replace(run, failure_code="not_configured")

    run = replace(
        run,
        provider=generator.provider,
        model=generator.model,
        prompt_version=PROMPT_VERSION,
    )
    start = time.perf_counter()
    try:
        generation = generator.generate(build_prompt(question, evidence))
    except GenerationUnavailable as error:
        return replace(run, failure_code=error.code, generation_ms=_since(start))
    except InvalidGeneration as error:
        return replace(
            run,
            answer=_empty(Outcome.INVALID_GENERATION),
            failure_code=error.code,
            generation_ms=_since(start),
        )
    run = replace(run, model=generation.model, generation=generation, generation_ms=_since(start))
    try:
        return replace(run, answer=check_output(generation.output, question, evidence))
    except InvalidGeneration as error:
        return replace(run, answer=_empty(Outcome.INVALID_GENERATION), failure_code=error.code)


def confirm(db: Session, run: AnswerRun, scope: RetrievalScope) -> AnswerRun:
    """Step 4. Drop the answer if any policy that this user may read has changed.

    This includes policies that were not used, because a new one might change the answer.
    """
    if (scope.org_id, scope.role) != (run.scope.org_id, run.scope.role):
        raise ValueError("access changed during the answer")
    if run.outcome in CONCLUSIONS and permitted_versions(db, scope) != run.versions:
        run = replace(run, answer=_empty(Outcome.EVIDENCE_CHANGED), failure_code="policies_changed")
    # No question, policy text or model output.
    logger.info(
        "answer",
        extra={
            "fields": {
                "outcome": run.outcome.value,
                "failure_code": run.failure_code,
                "provider": run.provider,
                "retrieval_ms": run.retrieval_ms,
                "generation_ms": run.generation_ms,
            }
        },
    )
    return run


def _since(start: float) -> int:
    return round((time.perf_counter() - start) * 1000)
