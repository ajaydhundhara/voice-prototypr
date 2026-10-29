"""The API's error shape, as docs/specs/crm-api.md describes it."""

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

STATUS = {
    "UNAUTHENTICATED": 401,
    "FORBIDDEN": 403,
    "NOT_FOUND": 404,
    "VALIDATION_FAILED": 422,
    "STALE_REVISION": 409,
    "IDEMPOTENCY_CONFLICT": 409,
    "POLICY_BLOCKED": 409,
    "RATE_LIMITED": 429,
}


class ApiError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        retryable: bool = False,
        details: object = None,
        current_revision: int | None = None,
        headers: dict[str, str] | None = None,
    ):
        super().__init__(message)
        self.code, self.message, self.retryable = code, message, retryable
        self.details, self.current_revision, self.headers = details, current_revision, headers


def not_found(what: str) -> ApiError:
    return ApiError("NOT_FOUND", f"no such {what} in this workspace")


def unauthenticated() -> ApiError:
    return ApiError("UNAUTHENTICATED", "sign in first")


def forbidden(message: str = "your role does not allow this") -> ApiError:
    return ApiError("FORBIDDEN", message)


def invalid(field: str, problem: str) -> ApiError:
    return ApiError("VALIDATION_FAILED", problem, details=[{"field": field, "problem": problem}])


def stale(current_revision: int) -> ApiError:
    return ApiError(
        "STALE_REVISION",
        "the record changed since it was read",
        current_revision=current_revision,
    )


def check_revision(current: int, expected: int) -> None:
    if current != expected:
        raise stale(current)


def body(request: Request, code: str, message: str, **extra) -> dict:
    payload = {
        "code": code,
        "message": message,
        "retryable": extra.pop("retryable", False),
        "request_id": getattr(request.state, "request_id", None),
    }
    payload.update({k: v for k, v in extra.items() if v is not None})
    return payload


def install(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def api_error(request: Request, error: ApiError):
        return JSONResponse(
            body(
                request,
                error.code,
                error.message,
                retryable=error.retryable,
                details=error.details,
                current_revision=error.current_revision,
            ),
            status_code=STATUS.get(error.code, 409),
            headers=error.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def validation(request: Request, error: RequestValidationError):
        details = [
            {
                "field": ".".join(str(part) for part in item["loc"][1:]) or str(item["loc"][0]),
                "problem": item["msg"],
            }
            for item in error.errors()
        ]
        return JSONResponse(
            body(request, "VALIDATION_FAILED", "the request is not valid", details=details),
            status_code=422,
        )
