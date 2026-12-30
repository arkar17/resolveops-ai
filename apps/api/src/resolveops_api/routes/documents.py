import re
from collections import defaultdict
from datetime import UTC, date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Path, Response, UploadFile
from pydantic import StringConstraints
from sqlalchemy import ColumnElement, and_, func, select, true
from sqlalchemy.orm import Session

from resolveops_api.audit import record_event
from resolveops_api.auth import Identity, get_database
from resolveops_api.authorization import require
from resolveops_api.db import Database
from resolveops_api.documents import (
    MAX_FILE_BYTES,
    NewVersion,
    add_version,
    effective_range,
    publish,
    read_source,
    withdraw,
)
from resolveops_api.errors import error_responses, not_found
from resolveops_api.models import PolicyDocument, PolicyPassage, PolicyVersion, User
from resolveops_api.permissions import READABLE_AUDIENCES, Audience, Permission, Role
from resolveops_api.policy_rules import RULES, confirm_rules
from resolveops_api.routes.cases import Limit, Offset
from resolveops_api.schemas import (
    DocumentListOut,
    DocumentOut,
    PassageOut,
    PublishIn,
    UploadOut,
    VersionDetailOut,
    VersionSummaryOut,
)

router = APIRouter(prefix="/api/documents", tags=["documents"])

POLICY_ID = r"^[A-Z][A-Z0-9]*(-[A-Z0-9]+)*$"
Viewer = Annotated[Identity, Depends(require(Permission.DOCUMENT_VIEW))]
Manager = Annotated[Identity, Depends(require(Permission.DOCUMENT_MANAGE))]
Db = Annotated[Database, Depends(get_database)]
VersionNumber = Annotated[int, Path(ge=1, le=1_000_000)]


def summary(
    version: PolicyVersion, uploader: str | None, passages: int, now: datetime
) -> VersionSummaryOut:
    in_force = (
        version.status == "published"
        and version.effective_from <= now
        and (version.effective_to is None or now < version.effective_to)
    )
    columns = {c.key: getattr(version, c.key) for c in PolicyVersion.__table__.columns}
    return VersionSummaryOut.model_validate(
        {
            **columns,
            "in_force": in_force,
            "uploaded_by_name": uploader,
            "passage_count": passages,
            "decides_about_tickets": version.policy_id in RULES,
        }
    )


def load_documents(
    db: Session, identity: Identity, documents: list[PolicyDocument]
) -> list[DocumentOut]:
    """Add the versions that this user may see. Documents with none are left out."""
    counts = (
        select(PolicyPassage.policy_id, PolicyPassage.version, func.count().label("passages"))
        .where(PolicyPassage.org_id == identity.org_id)
        .group_by(PolicyPassage.policy_id, PolicyPassage.version)
        .subquery()
    )
    rows = db.execute(
        select(PolicyVersion, User.display_name, func.coalesce(counts.c.passages, 0))
        .outerjoin(User, User.user_id == PolicyVersion.uploaded_by)
        .outerjoin(
            counts,
            and_(
                counts.c.policy_id == PolicyVersion.policy_id,
                counts.c.version == PolicyVersion.version,
            ),
        )
        .where(
            PolicyVersion.org_id == identity.org_id,
            PolicyVersion.policy_id.in_([d.policy_id for d in documents]),
            visible_version(identity),
        )
        .order_by(PolicyVersion.version.desc())
    ).all()
    now = datetime.now(UTC)
    versions: defaultdict[str, list[VersionSummaryOut]] = defaultdict(list)
    for version, uploader, passages in rows:
        versions[version.policy_id].append(summary(version, uploader, passages, now))
    return [
        DocumentOut(
            org_id=d.org_id,
            policy_id=d.policy_id,
            audience=Audience(d.audience),
            versions=versions[d.policy_id],
        )
        for d in documents
    ]


def visible_version(identity: Identity) -> ColumnElement[bool]:
    """Only admins see versions that were never published."""
    return true() if identity.role == Role.ADMIN else PolicyVersion.published_at.is_not(None)


def visible_documents(identity: Identity) -> ColumnElement[bool]:
    return and_(
        PolicyDocument.org_id == identity.org_id,
        PolicyDocument.audience.in_(READABLE_AUDIENCES[identity.role]),
        select(PolicyVersion.version)
        .where(
            PolicyVersion.org_id == PolicyDocument.org_id,
            PolicyVersion.policy_id == PolicyDocument.policy_id,
            visible_version(identity),
        )
        .exists(),
    )


def load_document(db: Session, identity: Identity, policy_id: str) -> DocumentOut:
    document = None
    if len(policy_id) <= 40 and re.fullmatch(POLICY_ID, policy_id):
        document = db.scalar(
            select(PolicyDocument).where(
                visible_documents(identity), PolicyDocument.policy_id == policy_id
            )
        )
    if document is None:
        raise not_found()
    return load_documents(db, identity, [document])[0]


@router.get("", responses=error_responses(401, 403, 422))
def list_documents(
    identity: Viewer, database: Db, limit: Limit = 50, offset: Offset = 0
) -> DocumentListOut:
    """List the policy documents that the signed-in user may read."""
    with database.transaction(org_id=identity.org_id, role=identity.role) as db:
        visible = visible_documents(identity)
        documents = list(
            db.scalars(
                select(PolicyDocument)
                .where(visible)
                .order_by(PolicyDocument.policy_id)
                .limit(limit)
                .offset(offset)
            )
        )
        total = db.scalar(select(func.count()).select_from(PolicyDocument).where(visible)) or 0
        return DocumentListOut(items=load_documents(db, identity, documents), total=total)


@router.post("", status_code=201, responses=error_responses(401, 403, 409, 411, 413, 422))
def upload_document(
    response: Response,
    identity: Manager,
    database: Db,
    file: UploadFile,
    policy_id: Annotated[str, Form(max_length=40, pattern=POLICY_ID, examples=["POL-DELAY"])],
    title: Annotated[
        str,
        Form(),
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=200, pattern=r"^[^\x00-\x1f]*$"
        ),
    ],
    first_day: Annotated[
        date, Form(ge=date(2000, 1, 1), le=date(2100, 1, 1), description="First day in force.")
    ],
    last_day: Annotated[
        date | None,
        Form(ge=date(2000, 1, 1), le=date(2100, 1, 1), description="Last day in force, if any."),
    ] = None,
    audience: Annotated[
        Audience | None, Form(description="Required for a new policy ID. It cannot change later.")
    ] = None,
) -> UploadOut:
    """Upload a UTF-8 Markdown or text file as a draft version.

    Days are calendar days in the organization's timezone. Uploading the same text with the
    same first day again returns the existing version with status 200.
    """
    # One byte more than the limit is enough to know that the file is too large.
    source = read_source(file.filename or "", file.file.read(MAX_FILE_BYTES + 1))
    starts, ends = effective_range(first_day, last_day, identity.timezone)
    new = NewVersion(policy_id, title, audience, starts, ends, source)
    with database.transaction(org_id=identity.org_id, role=identity.role) as db:
        version, already_exists = add_version(
            db, identity.org_id, new, uploaded_by=identity.user_id, now=datetime.now(UTC)
        )
        if not already_exists:
            record_event(
                db,
                identity,
                "document.uploaded",
                target_type="policy_version",
                target_id=f"{policy_id}@{version.version}",
                details={
                    "source_hash": version.source_hash,
                    "ingestion_status": version.ingestion_status,
                },
            )
    if already_exists:
        response.status_code = 200
    return UploadOut.model_validate(
        {
            "policy_id": policy_id,
            "version": version.version,
            "already_exists": already_exists,
            "ingestion_status": version.ingestion_status,
        }
    )


@router.get("/{policy_id}", responses=error_responses(401, 403, 404))
def get_document(policy_id: str, identity: Viewer, database: Db) -> DocumentOut:
    with database.transaction(org_id=identity.org_id, role=identity.role) as db:
        return load_document(db, identity, policy_id)


@router.get("/{policy_id}/versions/{version}", responses=error_responses(401, 403, 404, 422))
def get_document_version(
    policy_id: str, version: VersionNumber, identity: Viewer, database: Db
) -> VersionDetailOut:
    """The unchanged source text of one version, with the position of each passage."""
    with database.transaction(org_id=identity.org_id, role=identity.role) as db:
        document = load_document(db, identity, policy_id)
        found = next((v for v in document.versions if v.version == version), None)
        if found is None:
            raise not_found()
        key = (identity.org_id, policy_id, version)
        source = db.get_one(PolicyVersion, key).source_text
        passages = db.scalars(
            select(PolicyPassage)
            .where(
                PolicyPassage.org_id == identity.org_id,
                PolicyPassage.policy_id == policy_id,
                PolicyPassage.version == version,
            )
            .order_by(PolicyPassage.position)
        ).all()
    return VersionDetailOut(
        **found.model_dump(),
        org_id=document.org_id,
        policy_id=policy_id,
        audience=document.audience,
        source_text=source,
        passages=[PassageOut.model_validate(p, from_attributes=True) for p in passages],
    )


@router.post(
    "/{policy_id}/versions/{version}/publish", responses=error_responses(401, 403, 404, 409, 422)
)
def publish_version(
    policy_id: str,
    version: VersionNumber,
    identity: Manager,
    database: Db,
    body: PublishIn | None = None,
) -> DocumentOut:
    """Publish a draft. An earlier version with no end date ends when this one starts.

    A policy that decides about tickets also needs its rule values, which can never change later.
    """
    values = None if body is None else body.rule_parameters
    with database.transaction(org_id=identity.org_id, role=identity.role) as db:
        load_document(db, identity, policy_id)
        published, ended = publish(
            db,
            identity.org_id,
            policy_id,
            version,
            now=datetime.now(UTC),
            confirm=lambda sections: confirm_rules(policy_id, values, sections),
        )
        record_event(
            db,
            identity,
            "document.published",
            target_type="policy_version",
            target_id=f"{policy_id}@{version}",
            details={"ended_version": ended, "rule_parameters": published.rule_parameters},
        )
        return load_document(db, identity, policy_id)


@router.post(
    "/{policy_id}/versions/{version}/withdraw", responses=error_responses(401, 403, 404, 409, 422)
)
def withdraw_version(
    policy_id: str, version: VersionNumber, identity: Manager, database: Db
) -> DocumentOut:
    """Stop using a version. Nothing replaces it until another version is published."""
    with database.transaction(org_id=identity.org_id, role=identity.role) as db:
        load_document(db, identity, policy_id)
        withdraw(db, identity.org_id, policy_id, version, now=datetime.now(UTC))
        record_event(
            db,
            identity,
            "document.withdrawn",
            target_type="policy_version",
            target_id=f"{policy_id}@{version}",
        )
        return load_document(db, identity, policy_id)
