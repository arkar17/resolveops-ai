"""EXPERIMENTAL and off by default. Every address here is "not found" unless it is switched on."""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Request

from resolveops_api.auth import Identity, get_database
from resolveops_api.authorization import require
from resolveops_api.db import Database
from resolveops_api.errors import ApiError, error_responses, not_found
from resolveops_api.explanations import Explanation, Status, explain_rule, rule_passages
from resolveops_api.generation import Generator
from resolveops_api.permissions import Permission
from resolveops_api.retrieval import RetrievalScope
from resolveops_api.routes.cases import load_case
from resolveops_api.schemas import (
    ExplanationCitationOut,
    ExplanationClaimOut,
    ExplanationOptionsOut,
    ExplanationOut,
)
from resolveops_api.tickets import case_closed, latest_run

router = APIRouter(prefix="/api", tags=["explanations (experimental)"])


@router.get("/explanations/options", responses=error_responses(401, 403))
def get_explanation_options(
    request: Request,
    identity: Annotated[Identity, Depends(require(Permission.CASE_VIEW))],
) -> ExplanationOptionsOut:
    explainer: Generator | None = request.app.state.explainer
    return ExplanationOptionsOut(provider="demo" if explainer else "off")


@router.post("/cases/{case_id}/explanation", responses=error_responses(401, 403, 404, 409))
def explain_case_rule(
    request: Request,
    case_id: str,
    identity: Annotated[Identity, Depends(require(Permission.INVESTIGATION_RUN))],
    database: Annotated[Database, Depends(get_database)],
) -> ExplanationOut:
    """Explain the policy rule behind the latest investigation. It changes and saves nothing."""
    explainer: Generator | None = request.app.state.explainer
    if explainer is None:
        raise not_found()
    scope = RetrievalScope(identity.org_id, identity.role, datetime.now(UTC))
    with database.transaction(org_id=identity.org_id, role=identity.role) as db:
        case = load_case(db, identity.org_id, case_id)
        if case.status == "closed":
            raise case_closed()
        run = latest_run(db, identity.org_id, case_id)
        if run is None or case.status == "open":
            raise ApiError(409, "not_investigated", "Investigate this case first.")
        run_id, reason = run.run_id, run.reason
        passages = rule_passages(db, scope, run)
    if passages is None:
        return _out(run_id, Explanation(Status.POLICIES_CHANGED))
    result = explain_rule(explainer, reason, passages)

    # The model can take long. Its text is worthless if a policy or the investigation changed.
    now = RetrievalScope(identity.org_id, identity.role, datetime.now(UTC))
    with database.transaction(org_id=identity.org_id, role=identity.role) as db:
        latest = latest_run(db, identity.org_id, case_id)
        if latest is None or latest.run_id != run_id or rule_passages(db, now, latest) != passages:
            return _out(run_id, Explanation(Status.POLICIES_CHANGED))
    return _out(run_id, result)


def _out(run_id: str, result: Explanation) -> ExplanationOut:
    answer = result.answer
    return ExplanationOut(
        run_id=run_id,
        status=result.status.value,
        question=result.question,
        direct_answer=answer.direct_answer if answer else None,
        claims=[
            ExplanationClaimOut(
                text=claim.text,
                citations=[
                    ExplanationCitationOut(passage_id=c.passage_id, quote=c.quote)
                    for c in claim.citations
                ],
            )
            for claim in (answer.claims if answer else [])
        ],
        failure_code=result.failure_code,
        is_demo=result.provider == "demo",
        provider=result.provider,
        model=result.model,
        prompt_version=result.prompt_version,
        generation_ms=result.generation_ms,
    )
