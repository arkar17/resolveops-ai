"""Load fictional data. Running it again changes nothing: existing rows are kept."""

from collections.abc import Sequence
from functools import partial
from importlib.resources import files
from typing import Any

from sqlalchemy import create_engine, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from resolveops_api.config import OwnerSettings
from resolveops_api.documents import (
    NewVersion,
    add_version,
    effective_range,
    publish,
    read_source,
)
from resolveops_api.models import (
    AuditEvent,
    Base,
    Case,
    Membership,
    Organization,
    PolicyDocument,
    PolicyVersion,
    User,
)
from resolveops_api.seed_data import (
    DEV_ACCOUNTS,
    NEW_POLICY_VERSIONS,
    ORGANIZATIONS,
    SEED_CASES,
    SEED_POLICIES,
    SeedPolicy,
)


def seed(
    database_url: str, policies: Sequence[SeedPolicy] = SEED_POLICIES + NEW_POLICY_VERSIONS
) -> None:
    """The recorded evaluations pass SEED_POLICIES only, so that their corpus never changes."""
    rows: list[tuple[type[Base], list[dict[str, Any]]]] = [
        (
            Organization,
            [{"org_id": i, "name": n, "timezone": z} for i, (n, z) in ORGANIZATIONS.items()],
        ),
        (User, [{"user_id": a.user_id, "display_name": a.display_name} for a in DEV_ACCOUNTS]),
        (
            Membership,
            [{"org_id": a.org_id, "user_id": a.user_id, "role": a.role} for a in DEV_ACCOUNTS],
        ),
        (
            Case,
            [
                {
                    "case_id": c.case_id,
                    "org_id": c.org_id,
                    "order_id": c.order_id,
                    "type": "delivery_delay",
                    "status": "open",
                    "customer_question": c.customer_question,
                    # The seed process created these cases, so no person is named.
                    "created_by": None,
                    "assigned_to": c.assigned_to,
                    "created_at": c.created_at,
                }
                for c in SEED_CASES
            ],
        ),
        (
            AuditEvent,
            [
                {
                    "event_id": f"aud_seed_{c.case_id}",
                    "org_id": c.org_id,
                    "occurred_at": c.created_at,
                    # Recorded as the seed process, because no person did this.
                    "actor_type": "system",
                    "actor_id": "seed",
                    "event_type": "case.created",
                    "case_id": c.case_id,
                    "target_type": "case",
                    "target_id": c.case_id,
                    "details": {"order_id": c.order_id, "source": "fictional_seed"},
                }
                for c in SEED_CASES
            ],
        ),
    ]
    engine = create_engine(database_url)
    with Session(engine) as db, db.begin():
        for model, values in rows:
            db.execute(insert(model).values(values).on_conflict_do_nothing())
        seed_policies(db, policies)
    engine.dispose()


def can_follow(db: Session, policy: SeedPolicy) -> bool:
    """A later sample version is added only after an untouched, open-ended sample version."""
    of_policy = (
        PolicyVersion.org_id == policy.org_id,
        PolicyVersion.policy_id == policy.policy_id,
    )
    newest = db.scalar(select(func.max(PolicyVersion.version)).where(*of_policy))
    if newest != policy.version - 1:
        return False
    before = db.scalars(
        select(PolicyVersion).where(*of_policy, PolicyVersion.version == newest)
    ).one()
    return (
        before.status == "published" and before.effective_to is None and before.uploaded_by is None
    )


def sample_rules(policy: SeedPolicy, _: dict[str, str]) -> dict[str, Any] | None:
    """The samples state their own values. Harborlight's policy has none, so it permits nothing."""
    return policy.rules


def seed_policies(db: Session, policies: Sequence[SeedPolicy]) -> None:
    """Load each version the first time only.

    What someone withdrew, replaced or uploaded is left alone.
    """
    existing = {(d.org_id, d.policy_id) for d in db.scalars(select(PolicyDocument))}
    corpus = files("resolveops_api") / "seed_corpus"
    for policy in policies:
        if (policy.org_id, policy.policy_id) in existing and not can_follow(db, policy):
            continue
        source = read_source(
            policy.filename, (corpus / policy.org_id / policy.filename).read_bytes()
        )
        starts, ends = effective_range(policy.first_day, None, ORGANIZATIONS[policy.org_id][1])
        new = NewVersion(policy.policy_id, policy.title, policy.audience, starts, ends, source)
        now = policy.published_at
        version, _ = add_version(db, policy.org_id, new, uploaded_by=None, now=now)
        if version.version != policy.version:
            raise RuntimeError(f"Seed policies are out of order at {policy.filename}")
        publish(
            db,
            policy.org_id,
            policy.policy_id,
            policy.version,
            now=now,
            confirm=partial(sample_rules, policy),
        )
        target = f"{policy.policy_id}@{policy.version}"
        db.add(
            AuditEvent(
                event_id=f"aud_seed_{policy.org_id}_{target}",
                org_id=policy.org_id,
                occurred_at=now,
                actor_type="system",
                actor_id="seed",
                event_type="document.published",
                target_type="policy_version",
                target_id=target,
                details={"source": "fictional_seed", "source_hash": source.hash},
            )
        )


def main() -> None:
    settings = OwnerSettings()
    if settings.env != "development":
        raise SystemExit("Refusing to load fictional data outside development mode.")
    seed(settings.owner_database_url.get_secret_value())
    print("Fictional seed data is ready.")


if __name__ == "__main__":
    main()
