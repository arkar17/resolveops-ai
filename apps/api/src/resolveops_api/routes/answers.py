from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Request
from sqlalchemy import ColumnElement, and_, func, select, text
from sqlalchemy.orm import Session

from resolveops_api.answer_requests import (
    Reservation,
    ReservedGenerator,
    access_changed,
    reserve,
    transaction,
)
from resolveops_api.answering import AnswerRun, answer_question, confirm
from resolveops_api.audit import record_event
from resolveops_api.auth import Identity, current_identity, get_settings
from resolveops_api.config import Settings
from resolveops_api.db import Database
from resolveops_api.demo_provider import QUESTIONS, DemoGenerator
from resolveops_api.errors import error_responses, not_found
from resolveops_api.models import (
    PolicyAnswer,
    PolicyAnswerEvidence,
    PolicyDocument,
    PolicyPassage,
    PolicyVersion,
)
from resolveops_api.permissions import READABLE_AUDIENCES
from resolveops_api.repeats import IdempotencyKey, key_required
from resolveops_api.retrieval import RetrievalScope, SearchMethod, permitted_versions
from resolveops_api.routes.cases import Limit, Offset
from resolveops_api.routes.documents import Db, Viewer
from resolveops_api.routes.search import DEFAULT_METHOD, choose_retriever, search_errors
from resolveops_api.schemas import (
    AnswerIn,
    AnswerListOut,
    AnswerOptionsOut,
    AnswerOut,
    AnswerRunOut,
    AnswerSummaryOut,
    CitationOut,
    ClaimOut,
    EvidenceOut,
)

router = APIRouter(prefix="/api/answers", tags=["answers"])


def scope_now(identity: Identity) -> RetrievalScope:
    return RetrievalScope(identity.org_id, identity.role, datetime.now(UTC))


@router.get("/options", responses=error_responses(401, 403))
def answer_options(
    identity: Viewer, settings: Annotated[Settings, Depends(get_settings)]
) -> AnswerOptionsOut:
    provider = settings.generation_provider
    return AnswerOptionsOut(
        provider=provider,
        demo_questions=QUESTIONS if provider == "demo" else [],
        retention_days=settings.answer_retention_days,
    )


@router.post("", status_code=201, responses=error_responses(400, 401, 403, 409, 422, 503))
def ask(
    request: Request,
    identity: Viewer,
    database: Db,
    body: AnswerIn,
    idempotency_key: IdempotencyKey = None,
) -> AnswerOut:
    """Answer a policy question from the policies in force now.

    The result always says what happened. If the search itself fails, the answer is 503 and
    nothing is saved, because then nothing is known about the evidence.

    A repeated request with the same `Idempotency-Key` never asks the model again. It returns the
    first answer, or 409 `in_progress`, or 409 `outcome_unknown` if the first answer was lost.
    The key is required whenever a provider is configured, because a call can cost money.
    """
    # Every provider, also the free demo. So a new provider cannot be forgotten here.
    if request.app.state.generator is not None and idempotency_key is None:
        raise key_required()
    reservation = reserve(database, identity, idempotency_key, [body.question, body.method])
    if not reservation.finished:
        try:
            answer(request, database, reservation, body)
        except Exception:
            reservation.release()
            raise
    with transaction(database, identity) as db:
        return load(db, identity, reservation.answer_id)


def answer(request: Request, database: Database, reservation: Reservation, body: AnswerIn) -> None:
    settings: Settings = request.app.state.settings
    identity = reservation.identity
    method = body.method or DEFAULT_METHOD
    retriever = choose_retriever(request, method)
    generator = request.app.state.generator
    if generator is not None:
        generator = ReservedGenerator(generator, reservation)
    with search_errors():
        run = answer_question(database, retriever, generator, scope_now(identity), body.question)
    # The user may have signed out or changed role while the answer was being made.
    current = current_identity(request, settings, database)
    if (current.user_id, current.org_id, current.role) != (
        identity.user_id,
        identity.org_id,
        identity.role,
    ):
        reservation.discard()
        raise access_changed()
    with transaction(database, identity) as db:
        db.execute(text("SELECT remove_expired_policy_answers()"))
        reservation.finish(db)
        run = confirm(db, run, scope_now(identity))
        save(db, identity, reservation.answer_id, run, method, settings.answer_retention_days)


@router.get("", responses=error_responses(401, 403))
def my_answers(
    identity: Viewer, database: Db, limit: Limit = 20, offset: Offset = 0
) -> AnswerListOut:
    """The user's own questions, newest first. Nobody can list another person's questions."""
    with database.transaction(
        org_id=identity.org_id, user_id=identity.user_id, role=identity.role
    ) as db:
        rows = db.scalars(
            select(PolicyAnswer)
            .where(readable(identity))
            .order_by(PolicyAnswer.asked_at.desc(), PolicyAnswer.answer_id)
            .limit(limit)
            .offset(offset)
        ).all()
        total = db.scalar(select(func.count()).select_from(PolicyAnswer).where(readable(identity)))
        return AnswerListOut(
            items=[AnswerSummaryOut(**summary(row)) for row in rows], total=total or 0
        )


@router.get("/{answer_id}", responses=error_responses(401, 403, 404))
def get_answer(
    identity: Viewer, database: Db, answer_id: Annotated[str, Path(max_length=64)]
) -> AnswerOut:
    with database.transaction(
        org_id=identity.org_id, user_id=identity.user_id, role=identity.role
    ) as db:
        return load(db, identity, answer_id)


def readable(identity: Identity) -> ColumnElement[bool]:
    """Own answers that have not expired and use nothing that is now closed to this user."""
    closed = (
        select(PolicyAnswerEvidence.position)
        .outerjoin(
            PolicyPassage,
            and_(
                PolicyPassage.org_id == PolicyAnswerEvidence.org_id,
                PolicyPassage.passage_id == PolicyAnswerEvidence.passage_id,
            ),
        )
        .outerjoin(
            PolicyDocument,
            and_(
                PolicyDocument.org_id == PolicyPassage.org_id,
                PolicyDocument.policy_id == PolicyPassage.policy_id,
                PolicyDocument.audience.in_(READABLE_AUDIENCES[identity.role]),
            ),
        )
        .where(
            PolicyAnswerEvidence.org_id == PolicyAnswer.org_id,
            PolicyAnswerEvidence.answer_id == PolicyAnswer.answer_id,
            PolicyDocument.policy_id.is_(None),
        )
        .exists()
    )
    return and_(
        PolicyAnswer.org_id == identity.org_id,
        PolicyAnswer.asked_by == identity.user_id,
        PolicyAnswer.expires_at > func.now(),
        ~closed,
    )


def save(
    db: Session,
    identity: Identity,
    answer_id: str,
    run: AnswerRun,
    method: SearchMethod,
    retention_days: int,
) -> None:
    now, generation = datetime.now(UTC), run.generation
    db.add(
        PolicyAnswer(
            org_id=identity.org_id,
            answer_id=answer_id,
            asked_by=identity.user_id,
            asked_at=now,
            expires_at=now + timedelta(days=retention_days),
            question=run.question,
            outcome=run.outcome.value,
            failure_code=run.failure_code,
            direct_answer=run.answer.direct_answer,
            claims=[asdict(claim) for claim in run.answer.claims],
            limitations=run.answer.limitations,
            missing_information=[m.model_dump() for m in run.answer.missing_information],
            retrieval_method=method.value,
            retrieval_configuration=run.retrieval_configuration,
            retrieval_ms=run.retrieval_ms,
            provider=run.provider,
            model=run.model,
            prompt_version=run.prompt_version,
            provider_request_id=generation.request_id if generation else None,
            generation_ms=run.generation_ms,
            input_tokens=generation.input_tokens if generation else None,
            output_tokens=generation.output_tokens if generation else None,
        )
    )
    db.flush()
    db.add_all(
        PolicyAnswerEvidence(
            org_id=identity.org_id,
            answer_id=answer_id,
            position=position,
            passage_id=passage.passage_id,
        )
        for position, passage in enumerate(run.evidence, start=1)
    )
    # The audit trail is kept longer than the answer, so it holds no question or answer text.
    record_event(
        db,
        identity,
        "answer.recorded",
        target_type="policy_answer",
        target_id=answer_id,
        details={
            "outcome": run.outcome.value,
            "failure_code": run.failure_code,
            "provider": run.provider,
            "model": run.model,
            "prompt_version": run.prompt_version,
            "cited_passages": sorted(
                {c.passage_id for claim in run.answer.claims for c in claim.citations}
            ),
        },
    )
    db.flush()


def summary(answer: PolicyAnswer) -> dict[str, Any]:
    return {
        "answer_id": answer.answer_id,
        "question": answer.question,
        "outcome": answer.outcome,
        "is_demo": answer.provider == DemoGenerator.provider,
        "asked_at": answer.asked_at,
    }


def load(db: Session, identity: Identity, answer_id: str) -> AnswerOut:
    answer = db.scalar(
        select(PolicyAnswer).where(PolicyAnswer.answer_id == answer_id, readable(identity))
    )
    if answer is None:
        raise not_found()
    rows = db.execute(
        select(PolicyPassage, PolicyVersion.title)
        .join(
            PolicyAnswerEvidence,
            and_(
                PolicyAnswerEvidence.org_id == PolicyPassage.org_id,
                PolicyAnswerEvidence.passage_id == PolicyPassage.passage_id,
            ),
        )
        .join(
            PolicyVersion,
            and_(
                PolicyVersion.org_id == PolicyPassage.org_id,
                PolicyVersion.policy_id == PolicyPassage.policy_id,
                PolicyVersion.version == PolicyPassage.version,
            ),
        )
        .where(
            PolicyAnswerEvidence.org_id == identity.org_id,
            PolicyAnswerEvidence.answer_id == answer_id,
        )
        .order_by(PolicyAnswerEvidence.position)
    ).all()
    current = permitted_versions(db, scope_now(identity))
    cited = {c["passage_id"] for claim in answer.claims for c in claim["citations"]}
    source = {
        passage.passage_id: {
            "passage_id": passage.passage_id,
            "policy_id": passage.policy_id,
            "version": passage.version,
            "section": passage.section,
            "title": title,
            "heading": passage.heading,
        }
        for passage, title in rows
    }
    evidence = [
        EvidenceOut(
            **source[passage.passage_id],
            text=passage.text,
            cited=passage.passage_id in cited,
            in_force=(passage.policy_id, passage.version) in current,
        )
        for passage, _ in rows
    ]
    return AnswerOut(
        **summary(answer),
        failure_code=answer.failure_code,
        direct_answer=answer.direct_answer,
        claims=[
            ClaimOut(
                text=claim["text"],
                citations=[
                    CitationOut(
                        **source[c["passage_id"]],
                        quote=c["quote"],
                        start=c["start"],
                        end=c["end"],
                    )
                    for c in claim["citations"]
                ],
                unsupported_numbers=claim["unsupported_numbers"],
            )
            for claim in answer.claims
        ],
        limitations=answer.limitations,
        missing_information=answer.missing_information,
        evidence=evidence,
        evidence_in_force=all(item.in_force for item in evidence),
        expires_at=answer.expires_at,
        run=AnswerRunOut(
            retrieval_method=SearchMethod(answer.retrieval_method),
            retrieval_configuration=answer.retrieval_configuration,
            retrieval_ms=answer.retrieval_ms,
            provider=answer.provider,
            model=answer.model,
            prompt_version=answer.prompt_version,
            generation_ms=answer.generation_ms,
            input_tokens=answer.input_tokens,
            output_tokens=answer.output_tokens,
        ),
    )
