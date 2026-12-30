"""The role table from docs/product-requirements.md, section 3."""

from enum import StrEnum


class Role(StrEnum):
    ADMIN = "admin"
    SUPPORT_AGENT = "support_agent"
    REVIEWER = "reviewer"


class Permission(StrEnum):
    """Only capabilities that exist today. Later milestones add theirs with the feature itself."""

    CASE_VIEW = "case.view"
    CASE_CREATE = "case.create"
    INVESTIGATION_RUN = "investigation.run"
    # Submit a ticket proposal, and withdraw your own.
    PROPOSAL_SUBMIT = "proposal.submit"
    # Reviewers only. Admins do not have it, on purpose (D-007).
    PROPOSAL_DECIDE = "proposal.decide"
    TICKET_CLOSE = "ticket.close"
    CASE_CLOSE = "case.close"
    CASE_REOPEN = "case.reopen"
    REPLY_DRAFT = "reply.draft"
    DOCUMENT_VIEW = "document.view"
    DOCUMENT_MANAGE = "document.manage"
    AUDIT_VIEW_CASE = "audit.view_case"
    AUDIT_VIEW_ORGANIZATION = "audit.view_organization"


_VIEW = frozenset({Permission.CASE_VIEW, Permission.AUDIT_VIEW_CASE, Permission.DOCUMENT_VIEW})

ROLE_PERMISSIONS: dict[Role, frozenset[Permission]] = {
    Role.ADMIN: _VIEW | {Permission.AUDIT_VIEW_ORGANIZATION, Permission.DOCUMENT_MANAGE},
    Role.SUPPORT_AGENT: _VIEW
    | {
        Permission.CASE_CREATE,
        Permission.INVESTIGATION_RUN,
        Permission.PROPOSAL_SUBMIT,
        Permission.TICKET_CLOSE,
        Permission.CASE_CLOSE,
        Permission.CASE_REOPEN,
        Permission.REPLY_DRAFT,
    },
    Role.REVIEWER: _VIEW | {Permission.PROPOSAL_DECIDE},
}


class Audience(StrEnum):
    """Who may read a policy document. Admins manage documents, so they read all of them."""

    ALL_STAFF = "all_staff"
    REVIEWERS = "reviewers"
    ADMINS = "admins"


READABLE_AUDIENCES: dict[Role, frozenset[Audience]] = {
    Role.ADMIN: frozenset(Audience),
    Role.SUPPORT_AGENT: frozenset({Audience.ALL_STAFF}),
    Role.REVIEWER: frozenset({Audience.ALL_STAFF, Audience.REVIEWERS}),
}
