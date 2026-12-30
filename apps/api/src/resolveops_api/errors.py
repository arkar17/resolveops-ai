import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.exc import InterfaceError, OperationalError, SQLAlchemyError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from starlette.exceptions import HTTPException

logger = logging.getLogger("resolveops.error")


class FieldError(BaseModel):
    field: str
    message: str


class ErrorBody(BaseModel):
    code: str
    message: str
    request_id: str
    fields: list[FieldError] = []


class ErrorResponse(BaseModel):
    error: ErrorBody


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def not_found() -> ApiError:
    """The same answer for a missing record and another organization's record (ISO-4)."""
    return ApiError(404, "not_found", "Not found.")


def error_responses(*statuses: int) -> dict[int | str, dict[str, Any]]:
    return {status: {"model": ErrorResponse} for status in statuses}


def error_json(
    request_id: str, status: int, code: str, message: str, fields: list[FieldError] | None = None
) -> JSONResponse:
    body = ErrorBody(code=code, message=message, request_id=request_id, fields=fields or [])
    return JSONResponse(
        ErrorResponse(error=body).model_dump(),
        status_code=status,
        headers={"X-Request-ID": request_id, "Cache-Control": "no-store"},
    )


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    def api_error(request: Request, exc: ApiError) -> JSONResponse:
        request.state.error_code = exc.code  # For the log line of the request.
        return error_json(request.state.request_id, exc.status, exc.code, exc.message)

    @app.exception_handler(RequestValidationError)
    def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        # Submitted values are left out so that they are not echoed or logged.
        fields = [
            FieldError(field=".".join(str(part) for part in e["loc"][1:]), message=e["msg"])
            for e in exc.errors()
        ]
        return error_json(
            request.state.request_id, 422, "invalid_request", "The request is not valid.", fields
        )

    @app.exception_handler(HTTPException)
    def http_error(request: Request, exc: HTTPException) -> JSONResponse:
        codes = {404: ("not_found", "Not found."), 405: ("method_not_allowed", "Not allowed.")}
        code, message = codes.get(exc.status_code, ("http_error", "The request failed."))
        return error_json(request.state.request_id, exc.status_code, code, message)

    @app.exception_handler(SQLAlchemyError)
    def database_error(request: Request, exc: SQLAlchemyError) -> JSONResponse:
        # Only the type is logged: database messages can contain submitted values.
        request_id = request.state.request_id
        logger.error(
            "database_error",
            extra={"fields": {"request_id": request_id, "exception": type(exc).__name__}},
        )
        if isinstance(exc, (OperationalError, InterfaceError, PoolTimeoutError)):
            return error_json(
                request_id, 503, "service_unavailable", "The service is temporarily unavailable."
            )
        return error_json(request_id, 500, "internal_error", "Something went wrong.")

    @app.exception_handler(Exception)
    def unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        # The web server logs the traceback. The response never includes it. This line connects the
        # failure to its request.
        logger.error(
            "unexpected_error",
            extra={
                "fields": {
                    "request_id": request.state.request_id,
                    "exception": type(exc).__name__,
                }
            },
        )
        return error_json(request.state.request_id, 500, "internal_error", "Something went wrong.")
