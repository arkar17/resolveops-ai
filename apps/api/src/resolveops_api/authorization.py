from collections.abc import Callable
from typing import Annotated

from fastapi import Depends

from resolveops_api.audit import record_event
from resolveops_api.auth import Identity, current_identity, get_database
from resolveops_api.db import Database
from resolveops_api.errors import ApiError
from resolveops_api.permissions import Permission


def require(permission: Permission) -> Callable[..., Identity]:
    def check(
        identity: Annotated[Identity, Depends(current_identity)],
        database: Annotated[Database, Depends(get_database)],
    ) -> Identity:
        if permission not in identity.permissions:
            with database.transaction(org_id=identity.org_id) as db:
                record_event(
                    db,
                    identity,
                    "access.denied",
                    target_type="permission",
                    target_id=permission.value,
                )
            raise ApiError(403, "permission_denied", "Your role does not allow this.")
        return identity

    return check
