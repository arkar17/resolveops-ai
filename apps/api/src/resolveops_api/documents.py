"""Policy documents: reading files, versions, and which version is in force."""

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from resolveops_api.chunking import CHUNKER, IngestionFailed, SourceFormat, chunk
from resolveops_api.errors import ApiError, not_found
from resolveops_api.models import PolicyDocument, PolicyPassage, PolicyVersion

MAX_FILE_BYTES = 256 * 1024
FORMATS: dict[str, SourceFormat] = {".md": "markdown", ".markdown": "markdown", ".txt": "text"}
CONTROL_CHARACTERS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def sha256(data: bytes) -> str:
    return f"sha256:{hashlib.sha256(data).hexdigest()}"


def rejected(message: str) -> ApiError:
    return ApiError(422, "invalid_document", message)


@dataclass(frozen=True)
class Source:
    text: str
    format: SourceFormat
    hash: str


def read_source(filename: str, data: bytes) -> Source:
    """Check an uploaded file. The hash covers the original bytes."""
    suffix = "." + filename.rpartition(".")[2].lower() if "." in filename else ""
    if suffix not in FORMATS:
        raise rejected("Upload a .md, .markdown or .txt file.")
    if len(data) > MAX_FILE_BYTES:
        raise ApiError(413, "too_large", "The file is larger than 256 KiB.")
    try:
        text = data.decode("utf-8-sig")  # Also drops a byte order mark, if there is one.
    except UnicodeDecodeError:
        raise rejected("The file is not valid UTF-8 text.") from None
    if CONTROL_CHARACTERS.search(text):
        raise rejected("The file contains control characters, so it may not be a text file.")
    if not text.strip():
        raise rejected("The file is empty.")
    return Source(text, FORMATS[suffix], sha256(data))


def effective_range(
    first_day: date, last_day: date | None, timezone: str
) -> tuple[datetime, datetime | None]:
    """Whole days in the organization's timezone. The stored end is exclusive."""
    if last_day is not None and last_day < first_day:
        raise ApiError(422, "invalid_dates", "The last day is before the first day.")
    zone = ZoneInfo(timezone)
    start = datetime.combine(first_day, time.min, zone).astimezone(UTC)
    if last_day is None:
        return start, None
    end = datetime.combine(last_day + timedelta(days=1), time.min, zone).astimezone(UTC)
    return start, end


def lock_document(db: Session, org_id: str, policy_id: str) -> None:
    """Make changes to one document wait for each other until the transaction ends."""
    key = func.hashtextextended(f"{org_id}/{policy_id}", 0)
    db.execute(select(func.pg_advisory_xact_lock(key)))


@dataclass(frozen=True)
class NewVersion:
    policy_id: str
    title: str
    audience: str | None
    effective_from: datetime
    effective_to: datetime | None
    source: Source


def add_version(
    db: Session, org_id: str, new: NewVersion, *, uploaded_by: str | None, now: datetime
) -> tuple[PolicyVersion, bool]:
    """Store a draft and its passages. Returns the version and whether it already existed."""
    lock_document(db, org_id, new.policy_id)
    document = db.get(PolicyDocument, (org_id, new.policy_id))
    if document is None:
        if new.audience is None:
            raise ApiError(422, "audience_required", "Choose who can read this new document.")
        document = PolicyDocument(
            org_id=org_id, policy_id=new.policy_id, audience=new.audience, created_at=now
        )
        db.add(document)
        db.flush()
    elif new.audience not in (None, document.audience):
        raise ApiError(
            409,
            "audience_mismatch",
            "This policy already exists with a different audience, which cannot be changed.",
        )

    in_document = (PolicyVersion.org_id == org_id, PolicyVersion.policy_id == new.policy_id)
    existing = db.scalar(
        select(PolicyVersion).where(
            *in_document,
            PolicyVersion.source_hash == new.source.hash,
            PolicyVersion.effective_from == new.effective_from,
            PolicyVersion.status != "withdrawn",
        )
    )
    if existing is not None:
        return existing, True

    message = None
    try:
        chunks = chunk(new.source.text, new.source.format)
    except IngestionFailed as failure:
        chunks, message = [], str(failure)
    last = db.scalar(select(func.max(PolicyVersion.version)).where(*in_document)) or 0
    version = PolicyVersion(
        org_id=org_id,
        policy_id=new.policy_id,
        version=last + 1,
        title=new.title,
        status="draft",
        effective_from=new.effective_from,
        effective_to=new.effective_to,
        source_format=new.source.format,
        source_text=new.source.text,
        source_hash=new.source.hash,
        ingestion_status="failed" if message else "ready",
        ingestion_message=message,
        chunker=CHUNKER,
        uploaded_by=uploaded_by,
        uploaded_at=now,
    )
    db.add(version)
    db.flush()
    for position, item in enumerate(chunks, start=1):
        text = new.source.text[item.start : item.end]
        db.add(
            PolicyPassage(
                org_id=org_id,
                passage_id=f"{new.policy_id}@{version.version}#{item.section}",
                policy_id=new.policy_id,
                version=version.version,
                position=position,
                section=item.section,
                heading=item.heading,
                text=text,
                start_offset=item.start,
                end_offset=item.end,
                content_hash=sha256(text.encode()),
            )
        )
    db.flush()
    return version, False


def get_version(db: Session, org_id: str, policy_id: str, version: int) -> PolicyVersion:
    found = db.get(PolicyVersion, (org_id, policy_id, version), populate_existing=True)
    if found is None:
        raise not_found()
    return found


def publish(
    db: Session,
    org_id: str,
    policy_id: str,
    version: int,
    *,
    now: datetime,
    confirm: Callable[[dict[str, str]], dict[str, Any] | None] | None = None,
) -> tuple[PolicyVersion, int | None]:
    """Publish a draft. Returns it with the number of the version that it ended, if any.

    "confirm" gets the sections of the draft and returns the rule values to store with it. They
    are stored in the same statement as the new status, and can never change after that.
    Without it there are no values, and the database refuses an uploaded version that needs them.

    An earlier version with no end date is ended when the new one starts. Any other overlap
    is refused, because only a person can say which version should apply.
    """
    lock_document(db, org_id, policy_id)
    draft = get_version(db, org_id, policy_id, version)
    if draft.status != "draft":
        raise ApiError(409, "not_a_draft", "Only a draft can be published.")
    if draft.ingestion_status != "ready":
        raise ApiError(409, "ingestion_failed", "This version has no passages to publish.")

    rules = None
    if confirm:
        passages = db.execute(
            select(PolicyPassage.section, PolicyPassage.text).where(
                PolicyPassage.org_id == org_id,
                PolicyPassage.policy_id == policy_id,
                PolicyPassage.version == version,
            )
        )
        rules = confirm({section: text for section, text in passages})
    values = {} if rules is None else {"rule_parameters": rules}

    overlapping = db.scalars(
        select(PolicyVersion)
        .where(
            PolicyVersion.org_id == org_id,
            PolicyVersion.policy_id == policy_id,
            PolicyVersion.status == "published",
            func.tstzrange(PolicyVersion.effective_from, PolicyVersion.effective_to).op("&&")(
                func.tstzrange(draft.effective_from, draft.effective_to)
            ),
        )
        .order_by(PolicyVersion.effective_from)
    ).all()
    ended = None
    for other in overlapping:
        if other.effective_to is not None or other.effective_from >= draft.effective_from:
            raise ApiError(
                409,
                "effective_dates_overlap",
                f"The dates overlap with published version {other.version}. "
                "Upload this version with different dates, or withdraw the other one.",
            )
        _change(db, other, effective_to=draft.effective_from)
        ended = other.version
    _change(db, draft, status="published", published_at=now, **values)
    return get_version(db, org_id, policy_id, version), ended


def withdraw(
    db: Session, org_id: str, policy_id: str, version: int, *, now: datetime
) -> PolicyVersion:
    """Stop using a version. It stays readable, and no other version takes its place."""
    lock_document(db, org_id, policy_id)
    found = get_version(db, org_id, policy_id, version)
    if found.status == "withdrawn":
        raise ApiError(409, "already_withdrawn", "This version is already withdrawn.")
    _change(db, found, status="withdrawn", withdrawn_at=now)
    return get_version(db, org_id, policy_id, version)


def _change(db: Session, version: PolicyVersion, **values: object) -> None:
    db.execute(
        update(PolicyVersion)
        .where(
            PolicyVersion.org_id == version.org_id,
            PolicyVersion.policy_id == version.policy_id,
            PolicyVersion.version == version.version,
        )
        .values(**values)
        .execution_options(synchronize_session=False)
    )
