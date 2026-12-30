from typing import Annotated

from fastapi import APIRouter, Depends, Request

from resolveops_api.auth import Identity, get_database
from resolveops_api.authorization import require
from resolveops_api.db import Database
from resolveops_api.errors import error_responses
from resolveops_api.models import InvestigationRun
from resolveops_api.permissions import Permission
from resolveops_api.repeats import IdempotencyKey
from resolveops_api.routes.cases import load_case, record_tools
from resolveops_api.schemas import InvestigationOut
from resolveops_api.tickets import latest_run, run_investigation

router = APIRouter(prefix="/api/cases/{case_id}/investigations", tags=["investigations"])


def investigation_out(run: InvestigationRun) -> InvestigationOut:
    return InvestigationOut.model_validate(run, from_attributes=True)


@router.post("", status_code=201, responses=error_responses(401, 403, 404, 409, 422))
def start_investigation(
    request: Request,
    case_id: str,
    identity: Annotated[Identity, Depends(require(Permission.INVESTIGATION_RUN))],
    database: Annotated[Database, Depends(get_database)],
    idempotency_key: IdempotencyKey = None,
) -> InvestigationOut:
    """Read the records, apply the policies in force now, and save the result with its evidence."""
    with database.transaction(
        org_id=identity.org_id, user_id=identity.user_id, role=identity.role
    ) as db:
        load_case(db, identity.org_id, case_id)
        tools = record_tools(request, identity)
        return investigation_out(run_investigation(db, identity, tools, case_id, idempotency_key))


@router.get("/latest", responses=error_responses(401, 403, 404))
def get_latest_investigation(
    case_id: str,
    identity: Annotated[Identity, Depends(require(Permission.CASE_VIEW))],
    database: Annotated[Database, Depends(get_database)],
) -> InvestigationOut | None:
    """Null if this case was never investigated."""
    with database.transaction(org_id=identity.org_id) as db:
        load_case(db, identity.org_id, case_id)
        run = latest_run(db, identity.org_id, case_id)
        return None if run is None else investigation_out(run)
