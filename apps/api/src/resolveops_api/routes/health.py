from typing import Annotated

from fastapi import APIRouter, Depends, Response
from prometheus_client import CONTENT_TYPE_LATEST
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from resolveops_api.auth import get_database
from resolveops_api.db import Database
from resolveops_api.errors import ApiError, error_responses
from resolveops_api.observability import metrics_text
from resolveops_api.schemas import HealthOut

router = APIRouter(prefix="/health", tags=["health"])

# The migration this code needs. A test checks that it matches the newest migration.
REQUIRED_REVISION = "0011"


@router.get("/live")
def live() -> HealthOut:
    """The process is running."""
    return HealthOut(status="ok")


@router.get("/ready", responses=error_responses(503))
def ready(database: Annotated[Database, Depends(get_database)]) -> HealthOut:
    """The database is reachable and has the schema this version needs."""
    not_ready = ApiError(503, "not_ready", "The database is not ready.")
    try:
        with database.transaction() as db:
            revision = db.scalar(text("SELECT version_num FROM alembic_version"))
    except SQLAlchemyError as error:
        raise not_ready from error
    if revision != REQUIRED_REVISION:
        raise not_ready
    return HealthOut(status="ok")


# Only with RESOLVEOPS_METRICS_ENABLED. It is not under /api, so the web application does not pass
# it on to the browser.
metrics_router = APIRouter(include_in_schema=False)


@metrics_router.get("/metrics")
def metrics() -> Response:
    """Counts and times since the API started, in the Prometheus text format."""
    return Response(metrics_text(), headers={"Content-Type": CONTENT_TYPE_LATEST})
