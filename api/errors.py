import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException

log = logging.getLogger(__name__)

CODES = {
    400: "bad_request",
    401: "unauthorized",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
}


class ErrorDetail(BaseModel):
    code: str
    message: str
    details: list[dict[str, Any]] = []


class ErrorOut(BaseModel):
    error: ErrorDetail


class InvalidInput(Exception):
    def __init__(self, problems: list[dict[str, Any]]) -> None:
        super().__init__("invalid input")
        self.problems = problems


def respond(status: int, error: ErrorDetail, headers: Any = None) -> JSONResponse:
    return JSONResponse(ErrorOut(error=error).model_dump(), status, headers)


def invalid(problems: list[dict[str, Any]]) -> JSONResponse:
    # Only where and what, without the rejected value, which could be private.
    details = [
        {"field": ".".join(map(str, problem["loc"])), "message": problem["msg"]}
        for problem in problems
    ]
    return respond(
        422, ErrorDetail(code="invalid_request", message="the request isn't valid", details=details)
    )


def install(app: FastAPI) -> None:
    @app.exception_handler(HTTPException)
    async def refused(request: Request, error: HTTPException) -> JSONResponse:
        detail = ErrorDetail(code=CODES.get(error.status_code, "error"), message=str(error.detail))
        return respond(error.status_code, detail, error.headers)

    @app.exception_handler(RequestValidationError)
    async def malformed(request: Request, error: RequestValidationError) -> JSONResponse:
        return invalid(list(error.errors()))

    @app.exception_handler(InvalidInput)
    async def wrong_input(request: Request, error: InvalidInput) -> JSONResponse:
        return invalid(error.problems)

    @app.exception_handler(Exception)
    async def crashed(request: Request, error: Exception) -> JSONResponse:
        return respond(
            500, ErrorDetail(code="internal", message="something went wrong on our side")
        )
