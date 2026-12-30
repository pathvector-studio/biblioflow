"""What a user can paste into a bug report: error responses and logs must not carry passwords, tokens or secrets."""

import logging

import pytest
from fastapi import APIRouter
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.errors import REDACTED, redact_validation_errors
from app.db.session import get_sessionmaker

API = "/api/v1"
SENTINEL = "Sentinel-Secret-Value-1234567890"


def test_redact_validation_errors_by_location_and_nested_keys():
    errors = [
        {"loc": ["body", "password"], "input": SENTINEL, "type": "string_too_long"},
        {"loc": ["body", "new_password"], "input": SENTINEL, "type": "value_error"},
        {"loc": ["header", "authorization"], "input": SENTINEL, "type": "missing"},
        {"loc": ["body"], "input": {"email": "a@example.com", "Password": SENTINEL,
                                   "nested": [{"client_secret": SENTINEL, "api-key": SENTINEL, "x": 1}]},
         "type": "model_attributes_type"},
        {"loc": ["body", "title"], "input": "kept", "type": "string_too_long"},
        {"loc": ["query", "limit"], "type": "missing"},
    ]
    out = redact_validation_errors(errors)
    assert SENTINEL not in repr(out)
    assert out[0]["input"] == out[1]["input"] == out[2]["input"] == REDACTED
    assert out[3]["input"]["email"] == "a@example.com" and out[3]["input"]["nested"][0]["x"] == 1
    assert out[4]["input"] == "kept"  # non-secret values stay, they are what makes a 422 debuggable
    assert "input" not in out[5]
    assert errors[0]["input"] == SENTINEL  # the input list is not mutated


async def test_login_422_does_not_echo_the_password(client):
    too_long = SENTINEL * 40  # over the 1024-character limit
    r = await client.post(f"{API}/auth/login", json={"email": "a@example.com", "password": too_long})
    assert r.status_code == 422
    assert SENTINEL not in r.text
    assert r.json()["detail"][0]["loc"] == ["body", "password"]


async def test_login_422_with_bad_email_does_not_echo_the_password(client):
    r = await client.post(f"{API}/auth/login", json={"email": "not-an-email", "password": SENTINEL})
    assert r.status_code == 422 and SENTINEL not in r.text


async def test_login_422_with_wrong_body_type_does_not_echo_the_password(client):
    # A body that fails as a whole echoes the whole object: its secret keys are masked.
    r = await client.post(f"{API}/auth/login", json={"email": ["x"], "password": 5, "secret": SENTINEL, "token": SENTINEL})
    assert r.status_code == 422 and SENTINEL not in r.text


async def test_password_change_422_does_not_echo_either_password(login):
    _, c = await login("a@example.com")
    r = await c.post(f"{API}/auth/password", json={"current_password": SENTINEL, "new_password": "x"})
    assert r.status_code == 422 and SENTINEL not in r.text and '"x"' not in r.text
    r = await c.post(f"{API}/auth/password", json={"current_password": SENTINEL * 40, "new_password": SENTINEL})
    assert r.status_code == 422 and SENTINEL not in r.text


async def test_register_422_does_not_echo_the_password(client):
    r = await client.post(f"{API}/auth/register", json={"email": "bad", "password": SENTINEL})
    assert r.status_code in (403, 404, 422) and SENTINEL not in r.text


async def _db_error() -> DBAPIError:
    async with get_sessionmaker()() as db:
        with pytest.raises(DBAPIError) as info:
            await db.execute(text("SELECT CAST(:v AS integer)"), {"v": SENTINEL})
    return info.value


async def test_db_errors_hide_bound_parameters(clean):
    err = await _db_error()
    assert "[SQL parameters hidden due to hide_parameters=True]" in str(err)


async def test_logged_db_errors_carry_no_values(clean, caplog):
    """asyncpg and Postgres quote values in the message itself; every logged DB error drops it.

    Covers our logger.exception (500 handler, worker tasks), uvicorn's re-raised "Exception in ASGI application"
    and arq's job failures: they all go through the log record factory, whatever the logger or the chaining.
    """
    err = await _db_error()
    assert SENTINEL in str(err)  # the driver message really does quote it: the redaction is what removes it
    with caplog.at_level(logging.ERROR):
        for name in ("biblioflow", "uvicorn.error", "arq.worker", "app.workers.tasks"):
            try:
                raise err
            except DBAPIError:
                logging.getLogger(name).exception("failed")
        try:
            try:
                raise err
            except DBAPIError as inner:
                raise RuntimeError("wrapped") from inner
        except RuntimeError:
            logging.getLogger("biblioflow").exception("wrapped failure")
    text_out = caplog.text
    assert SENTINEL not in text_out
    assert text_out.count("message hidden") == 5
    assert "SELECT CAST($1 AS integer)" in text_out and "Traceback" in text_out  # still useful for a bug report
    assert "RuntimeError wrapping" in text_out


async def test_unhandled_db_error_is_logged_without_values(clean, caplog, monkeypatch):
    from httpx import ASGITransport, AsyncClient

    from app.api.v1 import auth as auth_api
    from app.main import app

    async def boom(*a, **kw):
        await _db_error_raise()

    async def _db_error_raise():
        async with get_sessionmaker()() as db:
            await db.execute(text("SELECT CAST(:v AS integer)"), {"v": SENTINEL})

    monkeypatch.setattr(auth_api, "enforce_rate_limit", boom)
    with caplog.at_level(logging.ERROR):
        async with AsyncClient(
            transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="https://testserver"
        ) as c:
            r = await c.post(f"{API}/auth/login", json={"email": "a@example.com", "password": "x" * 12})
    assert r.status_code == 500 and r.json() == {"detail": "Internal server error"}
    assert "unhandled error on POST /api/v1/auth/login" in caplog.text
    assert "message hidden" in caplog.text and SENTINEL not in caplog.text


async def test_unhandled_error_logs_no_credentials_and_answers_generically(clean, caplog):
    """The 500 handler logs method and path only: no query string, no Authorization header, no exception text."""
    from httpx import ASGITransport, AsyncClient

    from app.main import app

    router = APIRouter()

    @router.get("/__diag_boom")
    async def _boom() -> None:
        raise RuntimeError("boom")

    app.include_router(router, prefix=API)
    try:
        transport = ASGITransport(app=app, raise_app_exceptions=False)
        with caplog.at_level(logging.ERROR, logger="biblioflow"):
            async with AsyncClient(transport=transport, base_url="https://testserver") as c:
                r = await c.get(
                    f"{API}/__diag_boom?token={SENTINEL}", headers={"Authorization": f"Bearer bf_pat_{SENTINEL}"}
                )
        assert r.status_code == 500 and r.json() == {"detail": "Internal server error"}
        assert SENTINEL not in r.text
        logged = "\n".join(rec.getMessage() for rec in caplog.records)
        assert "/__diag_boom" in logged and SENTINEL not in logged
    finally:
        app.router.routes[:] = [rt for rt in app.router.routes if getattr(rt, "path", "") != f"{API}/__diag_boom"]
