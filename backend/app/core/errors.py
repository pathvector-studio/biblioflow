import logging
import math
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

logger = logging.getLogger("biblioflow")


class RateLimitExceeded(HTTPException):
    def __init__(self, retry_after: int) -> None:
        super().__init__(
            status_code=429,
            detail="Too many requests",
            headers={"Retry-After": str(max(1, retry_after))},
        )


def not_found() -> HTTPException:
    return HTTPException(status_code=404, detail="Not found")


def _sanitize_non_finite(value: Any) -> Any:
    """Replace non-finite floats so JSONResponse (allow_nan=False) can serialize 422 details."""
    if isinstance(value, float):
        if math.isfinite(value):
            return value
        if math.isnan(value):
            return "NaN"
        return "Infinity" if value > 0 else "-Infinity"
    if isinstance(value, dict):
        return {_sanitize_non_finite(k): _sanitize_non_finite(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_sanitize_non_finite(v) for v in value]
    return value


REDACTED = "[redacted]"
_SECRET_KEYS = frozenset({"authorization", "cookie", "api_key", "apikey", "client_secret"})
_SECRET_SUFFIXES = ("password", "secret", "token")


def _is_secret_key(key: object) -> bool:
    if not isinstance(key, str):
        return False
    k = key.lower().replace("-", "_")
    return k in _SECRET_KEYS or k.endswith(_SECRET_SUFFIXES)


def _redact_secrets(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: REDACTED if _is_secret_key(k) else _redact_secrets(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact_secrets(v) for v in value]
    return value


def redact_validation_errors(errors: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """422 details echo the submitted value in `input`; never echo a password, token or secret.

    Users paste these responses into bug reports, and proxies or browser extensions may record them.
    """
    out = []
    for err in errors:
        err = dict(err)
        if "input" in err:
            if any(_is_secret_key(part) for part in err.get("loc", ())):
                err["input"] = REDACTED
            else:
                err["input"] = _redact_secrets(err["input"])
        out.append(err)
    return out


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            {"detail": _sanitize_non_finite(redact_validation_errors(jsonable_encoder(exc.errors())))},
            status_code=422,
        )

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception) -> JSONResponse:
        # Database errors are logged without their message text (app.core.log_redaction).
        logger.exception("unhandled error on %s %s", request.method, request.url.path)
        return JSONResponse({"detail": "Internal server error"}, status_code=500)
