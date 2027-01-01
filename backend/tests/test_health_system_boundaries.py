"""Boundaries of /healthz, /readyz and the opt-in update notice (GET /system/update-status, the daily check).

The /healthz and /readyz tests replace the database and Valkey dependencies, so they run without the test
infrastructure. The update-status endpoint tests use the test database (same fixtures as test_update_check.py).
No test contacts the network: GitHub is replaced at the HTTP layer.
"""

import json
import logging
from datetime import UTC, datetime, timedelta, timezone

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import update

from app import __version__
from app.core.config import get_settings
from app.core.redis import get_redis
from app.db.session import get_db, get_sessionmaker
from app.main import app
from app.models import User
from app.schemas.system import UpdateStatus
from app.services import update_check
from app.workers.tasks import check_for_update

API = "/api/v1"
URL = f"{API}/system/update-status"
PW = "correct-horse-battery"
DEFAULTS = {
    "enabled": True, "current": __version__, "latest": None, "update_available": False,
    "security": False, "url": None, "checked_at": None,
}
# Assembled so that no literal in this file looks like a credential.
DB_DETAIL = "postgresql+asyncpg://" + "probe-user" + ":" + "probe-pw" + "@db-internal:5432/biblioflow"
REDIS_DETAIL = "redis://" + ":" + "probe-pw" + "@valkey-internal:6379/0"


# ---------------------------------------------------------------- /healthz and /readyz (no infrastructure)
class _Session:
    def __init__(self, exc: BaseException | None) -> None:
        self.exc = exc
        self.statements: list[str] = []

    async def execute(self, stmt):
        self.statements.append(str(stmt))
        if self.exc is not None:
            raise self.exc


class _Redis:
    def __init__(self, exc: BaseException | None) -> None:
        self.exc = exc
        self.pings = 0

    async def ping(self):
        self.pings += 1
        if self.exc is not None:
            raise self.exc
        return True


@pytest.fixture
def deps():
    """Install fake db/redis dependencies; returns a setter. Overrides are removed afterwards."""
    installed: dict = {}

    def _set(db_exc: BaseException | None = None, redis_exc: BaseException | None = None):
        session, redis = _Session(db_exc), _Redis(redis_exc)

        async def _db():
            yield session

        app.dependency_overrides[get_db] = _db
        app.dependency_overrides[get_redis] = lambda: redis
        installed.update(session=session, redis=redis)
        return session, redis

    yield _set
    app.dependency_overrides.pop(get_db, None)
    app.dependency_overrides.pop(get_redis, None)


@pytest.fixture
async def bare():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://testserver") as c:
        yield c


def _no_version_anywhere(r: httpx.Response) -> None:
    assert __version__ not in r.text
    for name, value in r.headers.items():
        assert __version__ not in value, name


async def test_healthz_is_static_and_touches_no_dependency(deps, bare):
    session, redis = deps(db_exc=RuntimeError(DB_DETAIL), redis_exc=ConnectionError(REDIS_DETAIL))
    r = await bare.get(f"{API}/healthz")
    assert r.status_code == 200 and r.json() == {"status": "ok"}
    assert session.statements == [] and redis.pings == 0  # liveness never depends on db / valkey
    _no_version_anywhere(r)


@pytest.mark.parametrize(
    "headers",
    [
        {"Authorization": "Bearer not-a-token"},
        {"Authorization": "Basic Zm9vOmJhcg=="},
        {"Cookie": "bf_session=garbage"},
        {"Origin": "https://evil.example"},
    ],
)
async def test_health_endpoints_ignore_credentials_and_origin(deps, bare, headers):
    deps()
    for path in ("healthz", "readyz"):
        r = await bare.get(f"{API}/{path}", headers=headers)
        assert r.status_code == 200, (path, r.text)
        assert "set-cookie" not in r.headers
        assert "access-control-allow-origin" not in r.headers  # no CORS grant for an unknown origin


async def test_health_endpoints_ignore_query_strings_with_nul_and_long_values(deps, bare):
    deps()
    for path in ("healthz", "readyz"):
        for query in ("?x=%00", "?verbose=1&debug=true", "?" + "a=" + "b" * 8000):
            r = await bare.get(f"{API}/{path}{query}")
            assert r.status_code == 200, (path, query[:20])
            assert set(r.json()) <= {"status", "checks"}


async def test_health_endpoints_are_get_only(deps, bare):
    deps()
    for path in ("healthz", "readyz"):
        for method in ("POST", "PUT", "DELETE", "PATCH"):
            r = await bare.request(method, f"{API}/{path}")
            assert r.status_code == 405, (method, path)
        # FastAPI 0.170+ answers HEAD for every GET route: same status as GET, no body.
        head = await bare.head(f"{API}/{path}")
        assert head.status_code == 200, path
        assert head.content == b""


async def test_readyz_all_ok_reports_only_check_names(deps, bare):
    session, redis = deps()
    r = await bare.get(f"{API}/readyz")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "checks": {"db": "ok", "redis": "ok"}}
    assert session.statements == ["SELECT 1"] and redis.pings == 1
    _no_version_anywhere(r)


@pytest.mark.parametrize(
    ("db_exc", "redis_exc", "checks"),
    [
        (OSError(DB_DETAIL), None, {"db": "unavailable", "redis": "ok"}),
        (None, ConnectionError(REDIS_DETAIL), {"db": "ok", "redis": "unavailable"}),
        (TimeoutError(DB_DETAIL), TimeoutError(REDIS_DETAIL), {"db": "unavailable", "redis": "unavailable"}),
        (ValueError(DB_DETAIL), RuntimeError(REDIS_DETAIL), {"db": "unavailable", "redis": "unavailable"}),
    ],
)
async def test_readyz_dependency_down_is_503_without_details(deps, bare, caplog, db_exc, redis_exc, checks):
    session, redis = deps(db_exc=db_exc, redis_exc=redis_exc)
    with caplog.at_level(logging.DEBUG):
        r = await bare.get(f"{API}/readyz")
    assert r.status_code == 503
    assert r.json() == {"status": "unavailable", "checks": checks}
    assert redis.pings == 1  # a failed db check does not skip the valkey check
    for leak in ("probe-pw", "probe-user", "db-internal", "valkey-internal", "Error"):
        assert leak not in r.text
        assert leak not in caplog.text  # nor written to the logs
    assert r.headers["x-content-type-options"] == "nosniff"


# ---------------------------------------------------------------- read_status: what Valkey holds (no infrastructure)
class _Store:
    def __init__(self, raw) -> None:
        self.raw = raw
        self.reads = 0

    async def get(self, key):
        assert key == update_check.REDIS_KEY
        self.reads += 1
        return self.raw


def _stored(**over) -> str:
    info = {
        "version": "99.0.0", "url": "https://github.com/storydrift/biblioflow/releases/tag/v99.0.0",
        "published_at": "2026-11-20T00:00:00Z", "security": True, "checked_at": "2026-12-17T04:23:00+00:00",
    }
    info.update(over)
    return json.dumps(info)


async def test_read_status_disabled_does_not_read_valkey():
    store = _Store(_stored())
    assert await update_check.read_status(store, enabled=False) == {**DEFAULTS, "enabled": False}
    assert store.reads == 0


@pytest.mark.parametrize(
    "raw",
    [
        None, "", "not json", "[]", "null", "7", '"99.0.0"', "{}", "\x00",
        json.dumps({"version": None}),
        json.dumps({"version": "99.0.0-rc1"}),
        json.dumps({"version": "v99.0.0\x00"}),
        json.dumps({"version": "99.0.0\n"}),
        json.dumps({"version": "1" * 7 + ".0.0"}),
        json.dumps({"version": 99}),
        json.dumps({"version": ["99.0.0"]}),
        json.dumps({"version": {"major": 99}}),
    ],
)
async def test_read_status_corrupt_value_falls_back_to_defaults(raw):
    """Whatever an older version (or a hand edit) left in Valkey, the endpoint answers with the defaults."""
    assert await update_check.read_status(_Store(raw), enabled=True) == DEFAULTS


@pytest.mark.parametrize("field", ["url", "checked_at"])
@pytest.mark.parametrize("bad", [7, ["x"], {"a": 1}, True])
async def test_read_status_non_string_optional_fields_are_dropped(field, bad):
    status = await update_check.read_status(_Store(_stored(**{field: bad})), enabled=True)
    assert status[field] is None
    assert status["latest"] == "99.0.0" and status["update_available"] is True
    UpdateStatus.model_validate(status)  # the response model accepts it (no 500)


@pytest.mark.parametrize(
    "url", ["https://evil.example/phish", "javascript:alert(1)", "https://github.com/storydrift/biblioflow-evil/x"]
)
async def test_read_status_stored_url_outside_the_project_is_dropped(url):
    """Same rule as when storing: the admin is only ever shown a link into the project's own releases."""
    status = await update_check.read_status(_Store(_stored(url=url)), enabled=True)
    assert status["url"] is None and status["latest"] == "99.0.0"


async def test_read_status_unparsable_current_version_never_offers_an_update(monkeypatch):
    for current in ("0.0.0-dev", "dev", ""):
        monkeypatch.setattr(update_check, "__version__", current)
        status = await update_check.read_status(_Store(_stored(security=True)), enabled=True)
        assert status["current"] == current and status["latest"] == "99.0.0"
        assert status["update_available"] is False and status["security"] is False


async def test_read_status_security_needs_a_newer_release(monkeypatch):
    monkeypatch.setattr(update_check, "__version__", "1.2.3")
    for latest, available in (("1.2.3", False), ("1.2.2", False), ("1.2.4", True), ("1.10.0", True), ("2.0.0", True)):
        status = await update_check.read_status(_Store(_stored(version=latest, security=True)), enabled=True)
        assert status["update_available"] is available and status["security"] is available, latest
    for truthy in (1, "yes", ["x"]):
        status = await update_check.read_status(_Store(_stored(version="2.0.0", security=truthy)), enabled=True)
        assert status["security"] is True
    for falsy in (0, "", None, []):
        status = await update_check.read_status(_Store(_stored(version="2.0.0", security=falsy)), enabled=True)
        assert status["security"] is False


async def test_read_status_passes_through_only_known_fields():
    raw = _stored(extra="x", published_at="2026-11-20T00:00:00Z", body="## Security\n")
    status = await update_check.read_status(_Store(raw), enabled=True)
    assert set(status) == set(DEFAULTS)


# ---------------------------------------------------------------- parse_version / parse_release (pure)
def test_parse_version_digit_limits_and_prefixes():
    assert update_check.parse_version("v999999.999999.999999") == (999999, 999999, 999999)
    assert update_check.parse_version("0.0.0") == (0, 0, 0)
    assert update_check.parse_version("v01.02.03") == (1, 2, 3)
    for bad in ("v1000000.0.0", "vv1.2.3", " v1.2.3", "v1.2.3 ", "V1.2.3", "v1..3", "v-1.2.3", "v1.2.3\x00", "\x00"):
        assert update_check.parse_version(bad) is None, repr(bad)


@pytest.mark.parametrize(
    ("body", "security"),
    [
        ("### Security\n- x", True),
        ("## Security", True),
        ("#### Security\t", True),
        ("## notes\n### security\n- x", True),  # case-insensitive
        ("# Security\n- x", False),  # top-level heading is the release title, not a section
        ("##### Security\n- x", False),
        ("### Security fixes\n- x", False),
        ("###Security\n- x", False),
        ("- ### Security", False),
        ("Security\n========", False),
        ("", False),
        (None, False),
        (7, False),
        (["### Security"], False),
    ],
)
def test_parse_release_security_heading(body, security):
    info = update_check.parse_release({"tag_name": "v1.2.3", "body": body})
    assert info is not None and info["security"] is security


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/storydrift/biblioflow-evil/releases/tag/v1.2.3",
        "https://github.com/storydrift/biblioflow",
        "http://github.com/storydrift/biblioflow/releases/tag/v1.2.3",
        "https://github.com.evil.example/storydrift/biblioflow/releases/tag/v1.2.3",
        "https://evil.example/?https://github.com/storydrift/biblioflow/",
        "javascript:alert(1)//https://github.com/storydrift/biblioflow/",
        " https://github.com/storydrift/biblioflow/releases/tag/v1.2.3",
        7,
        None,
    ],
)
def test_parse_release_drops_urls_outside_the_project(url):
    info = update_check.parse_release({"tag_name": "v1.2.3", "html_url": url})
    assert info is not None and info["url"] is None


def test_parse_release_keeps_only_whitelisted_fields_and_uses_the_given_time():
    now = datetime(2026, 12, 31, 23, 59, 59, tzinfo=UTC)
    payload = {
        "tag_name": "v1.2.3", "published_at": 20261231, "body": "x", "author": {"login": "someone"},
        "assets": [{"browser_download_url": "https://evil.example/x"}], "draft": False,
    }
    info = update_check.parse_release(payload, now=now)
    assert info == {"version": "1.2.3", "url": None, "published_at": None, "security": False, "checked_at": now.isoformat()}
    other_tz = datetime(2027, 1, 1, 8, 59, 59, tzinfo=timezone(timedelta(hours=9)))
    assert update_check.parse_release(payload, now=other_tz)["checked_at"] == "2027-01-01T08:59:59+09:00"
    assert update_check.parse_release({"tag_name": "v1.2.3"})["checked_at"].endswith("+00:00")  # default is UTC


@pytest.mark.parametrize("payload", [None, [], "v1.2.3", 7, {}, {"tag_name": "1.2.3"}, {"tag_name": "v1.2.3\x00"}])
def test_parse_release_rejects_non_releases(payload):
    assert update_check.parse_release(payload) is None


# ---------------------------------------------------------------- the daily check: upstream failures (no network)
class _Upstream:
    """GitHub at the HTTP layer: answers with ``respond(request)``; counts requests."""

    def __init__(self, respond) -> None:
        self.respond = respond
        self.requests: list[httpx.Request] = []

    def client(self, **kw) -> httpx.AsyncClient:
        def handler(req: httpx.Request) -> httpx.Response:
            self.requests.append(req)
            return self.respond(req)

        c = httpx.AsyncClient(transport=httpx.MockTransport(handler), headers=kw.get("headers"))
        c.allowed_hosts = kw.get("allowed_hosts")  # type: ignore[attr-defined]
        return c


class _Sink:
    def __init__(self) -> None:
        self.sets: list[tuple] = []

    async def set(self, key, value, ex=None):
        self.sets.append((key, value, ex))


def _release(tag="v99.0.0") -> dict:
    return {"tag_name": tag, "html_url": f"https://github.com/storydrift/biblioflow/releases/tag/{tag}"}


def _raise(exc):
    def _r(_req):
        raise exc

    return _r


@pytest.mark.parametrize(
    "respond",
    [
        lambda r: httpx.Response(403, json={"message": "API rate limit exceeded"}),
        lambda r: httpx.Response(404, json={"message": "Not Found"}),
        lambda r: httpx.Response(500, text="oops"),
        lambda r: httpx.Response(302, headers={"Location": "https://evil.example/latest.json"}),
        lambda r: httpx.Response(200, content=b"not json"),
        lambda r: httpx.Response(200, content=b"\x00\x01"),
        lambda r: httpx.Response(200, json=["v99.0.0"]),
        lambda r: httpx.Response(200, json=_release("v99.0.0-rc1")),
        lambda r: httpx.Response(200, content=b"{" + b" " * update_check.MAX_BYTES + b"}"),
        lambda r: httpx.Response(200, content=b"x", headers={"Content-Length": str(update_check.MAX_BYTES + 1)}),
        _raise(httpx.ConnectTimeout("probe-detail")),
        _raise(httpx.ReadTimeout("probe-detail")),
        _raise(httpx.ConnectError("probe-detail")),
    ],
)
async def test_failed_check_stores_nothing_and_logs_no_detail(monkeypatch, caplog, respond):
    up = _Upstream(respond)
    monkeypatch.setattr(update_check, "safe_client", up.client)
    sink = _Sink()
    with caplog.at_level(logging.WARNING, logger=update_check.__name__):
        assert await update_check.run_update_check(sink, enabled=True) is False
    assert sink.sets == []
    assert len(up.requests) == 1  # no retry, and a redirect is not followed
    assert str(up.requests[0].url) == update_check.RELEASE_API_URL
    assert "probe-detail" not in caplog.text and "rate limit" not in caplog.text
    assert caplog.records and all(r.levelno == logging.WARNING for r in caplog.records)


async def test_body_at_the_size_limit_is_accepted(monkeypatch):
    doc = json.dumps(_release()).encode()
    body = doc[:-1] + b" " * (update_check.MAX_BYTES - len(doc)) + b"}"
    assert len(body) == update_check.MAX_BYTES
    monkeypatch.setattr(update_check, "safe_client", _Upstream(lambda r: httpx.Response(200, content=body)).client)
    sink = _Sink()
    assert await update_check.run_update_check(sink, enabled=True) is True
    (key, value, ex), = sink.sets
    assert key == update_check.REDIS_KEY and ex == update_check.TTL_SECONDS
    assert json.loads(value)["version"] == "99.0.0"


async def test_storing_failure_is_swallowed(monkeypatch, caplog):
    class _Down:
        async def set(self, *a, **kw):
            raise ConnectionError(REDIS_DETAIL)

    monkeypatch.setattr(update_check, "safe_client", _Upstream(lambda r: httpx.Response(200, json=_release())).client)
    with caplog.at_level(logging.WARNING, logger=update_check.__name__):
        assert await update_check.run_update_check(_Down(), enabled=True) is False
    assert "probe-pw" not in caplog.text and "valkey-internal" not in caplog.text
    assert "ConnectionError" in caplog.text


async def test_request_carries_no_version_or_instance_data(monkeypatch):
    up = _Upstream(lambda r: httpx.Response(200, json=_release()))
    monkeypatch.setattr(update_check, "safe_client", up.client)
    assert await update_check.run_update_check(_Sink(), enabled=True) is True
    (req,) = up.requests
    assert req.url.query == b"" and req.content == b""
    for value in req.headers.values():
        assert __version__ not in value
    assert not {"authorization", "cookie", "x-forwarded-for", "referer"} & set(req.headers)


# ---------------------------------------------------------------- GET /system/update-status (test database)
async def _admin(create_user, make_client, email="root@example.com"):
    await create_user(email, admin=True)
    c = make_client()
    r = await c.post(f"{API}/auth/login", json={"email": email, "password": PW})
    assert r.status_code == 200, r.text
    return c


async def test_unauthenticated_update_status_reveals_no_version(make_client, monkeypatch):
    monkeypatch.setattr(get_settings(), "update_check", True)
    await get_redis().set(update_check.REDIS_KEY, _stored())
    for headers in ({}, {"Cookie": "bf_session=garbage"}, {"Authorization": "Bearer not-a-token"}):
        r = await make_client(origin=None).get(URL, headers=headers)
        assert r.status_code == 401, headers
        assert __version__ not in r.text and "99.0.0" not in r.text


async def test_admin_demoted_mid_session_loses_access(create_user, make_client, monkeypatch):
    monkeypatch.setattr(get_settings(), "update_check", True)
    c = await _admin(create_user, make_client)
    assert (await c.get(URL)).status_code == 200
    async with get_sessionmaker()() as db:
        await db.execute(update(User).where(User.email == "root@example.com").values(is_admin=False))
        await db.commit()
    r = await c.get(URL)
    assert r.status_code == 403 and __version__ not in r.text


async def test_update_status_endpoint_never_contacts_upstream(create_user, make_client, monkeypatch):
    monkeypatch.setattr(get_settings(), "update_check", True)

    def _forbidden(**kw):
        raise AssertionError("the API must not contact GitHub")

    monkeypatch.setattr(update_check, "safe_client", _forbidden)
    c = await _admin(create_user, make_client)
    assert (await c.get(URL)).json() == DEFAULTS  # nothing stored yet: defaults, no fetch
    await get_redis().set(update_check.REDIS_KEY, _stored(url=7, checked_at=["x"]))
    r = await c.get(URL)
    assert r.status_code == 200
    assert r.json()["url"] is None and r.json()["checked_at"] is None and r.json()["latest"] == "99.0.0"


async def test_update_status_corrupt_value_is_not_a_500(create_user, make_client, monkeypatch):
    monkeypatch.setattr(get_settings(), "update_check", True)
    c = await _admin(create_user, make_client)
    for raw in ("not json", json.dumps({"version": 99}), json.dumps({"version": ["x"]}), "[]"):
        await get_redis().set(update_check.REDIS_KEY, raw)
        r = await c.get(URL)
        assert r.status_code == 200 and r.json() == DEFAULTS, raw


async def test_expired_value_falls_back_and_next_check_restores_it(create_user, make_client, monkeypatch):
    monkeypatch.setattr(get_settings(), "update_check", True)
    up = _Upstream(lambda r: httpx.Response(200, json=_release()))
    monkeypatch.setattr(update_check, "safe_client", up.client)
    assert await check_for_update({}) is True
    c = await _admin(create_user, make_client)
    assert (await c.get(URL)).json()["latest"] == "99.0.0"
    await get_redis().delete(update_check.REDIS_KEY)  # what the TTL does after 4 days without a successful check
    assert (await c.get(URL)).json() == DEFAULTS
    await get_redis().set(update_check.REDIS_KEY, "stale", ex=5)
    assert await check_for_update({}) is True  # a later check overwrites and re-arms the full TTL
    assert await get_redis().ttl(update_check.REDIS_KEY) > update_check.TTL_SECONDS - 60
    assert (await c.get(URL)).json()["latest"] == "99.0.0"
