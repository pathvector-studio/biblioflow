"""Boundary tests for retraction checks and open-access PDF fetching.

Covers uncovered edges across both features:
- target not found, invalid/NUL path parameters, whitespace-only DOI and arXiv-only papers
- cross-workspace isolation, viewer read vs write permissions, unauthenticated and revoked/expired PATs
- malformed external responses (NUL bytes in Crossref JSON, non-dict JSON, bad redirects, streamed oversize,
  HTML landing-page chains, multi-reason fallbacks) and overall timeouts
- idempotency on repeat dismiss/restore/check/fetch, state preservation on failure, concurrent upload /
  deleted workspace mid-I/O, shared instance rate limits, and log privacy.

All external HTTP is mocked; no real network connections are made.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import delete, update

from app.api.v1 import open_access as oa_api
from app.api.v1 import retraction as retraction_api
from app.core.config import get_settings
from app.core.net import safe_client
from app.db.session import get_sessionmaker
from app.models import ApiKey, Paper, Workspace
from app.services import open_access, retraction
from tests.helpers import join_workspace, make_meta, pdf_files
from tests.pdfgen import make_pdf

API = "/api/v1"
DOI = "10.1145/3651890"
CROSSREF_URL = f"https://api.crossref.org/works/{DOI}"
UNPAYWALL_URL = f"https://api.unpaywall.org/v2/{DOI}"
EMAIL = "oa-contact@example.org"
MISSING_ID = "00000000-0000-0000-0000-000000000000"
NUL = "\x00"


@pytest.fixture
def crossref(monkeypatch):
    class CrossrefMock:
        def __init__(self) -> None:
            self.routes: dict[str, httpx.Response | Exception] = {}
            self.seen: list[httpx.URL] = []

        def handler(self, request: httpx.Request) -> httpx.Response:
            self.seen.append(request.url)
            key = str(request.url.copy_with(query=None))
            resp = self.routes.get(key)
            if resp is None:
                return httpx.Response(404, content=b"Resource not found.")
            if isinstance(resp, Exception):
                raise resp
            return resp

        def factory(self):
            client = safe_client(allowed_hosts={retraction.CROSSREF_HOST})
            client._transport = httpx.MockTransport(self.handler)
            return client

    mock = CrossrefMock()
    monkeypatch.setattr(retraction_api, "_lookup_client_factory", mock.factory)
    return mock


@pytest.fixture
def oa_on(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "oa_pdf_fetch_enabled", True)
    monkeypatch.setattr(s, "unpaywall_email", EMAIL)
    return s


@pytest.fixture
def web(monkeypatch):
    class WebMock:
        def __init__(self) -> None:
            self.routes: dict[str, httpx.Response | Exception] = {}
            self.seen: list[httpx.URL] = []

        def handler(self, request: httpx.Request) -> httpx.Response:
            self.seen.append(request.url)
            key = str(request.url.copy_with(query=None))
            resp = self.routes.get(key)
            if resp is None:
                return httpx.Response(404, content=b"not here")
            if isinstance(resp, Exception):
                raise resp
            return resp

        def factory(self):
            client = safe_client()
            client._transport = httpx.MockTransport(self.handler)
            return client

    w = WebMock()
    monkeypatch.setattr(oa_api, "_lookup_client_factory", w.factory)
    monkeypatch.setattr(oa_api, "_download_client_factory", w.factory)
    return w


def work_response(message: dict) -> httpx.Response:
    return httpx.Response(200, json={"status": "ok", "message-type": "work", "message": message})


def oa_record(*locations, best=None, is_oa=True):
    locs = list(locations)
    return {
        "doi": DOI,
        "is_oa": is_oa,
        "best_oa_location": best if best is not None else (locs[0] if locs else None),
        "oa_locations": locs,
    }


def oa_loc(url_for_pdf=None, url=None, host_type="repository"):
    return {
        "url_for_pdf": url_for_pdf,
        "url": url or url_for_pdf,
        "host_type": host_type,
        "version": "acceptedVersion",
        "license": "cc-by",
    }


def pdf_response(data: bytes) -> httpx.Response:
    return httpx.Response(200, content=data, headers={"content-type": "application/pdf"})


def no_leftovers(storage) -> bool:
    incoming = storage.library / ".incoming"
    return pdf_files(storage.library) == [] and (not incoming.exists() or not list(incoming.iterdir()))


async def create_doi_paper(c, resolver, doi=DOI, *, workspace_id=None, **kw) -> dict:
    resolver.add(make_meta(doi, **kw))
    body: dict[str, object] = {"identifier": doi}
    if workspace_id is not None:
        body["workspace_id"] = workspace_id
    r = await c.post(f"{API}/papers/metadata-only", json=body)
    assert r.status_code == 201, r.text
    return r.json()


async def make_pat(session_client, make_client, scopes=("read:papers", "write:papers")) -> tuple[str, httpx.AsyncClient]:
    r = await session_client.post(
        f"{API}/tokens", json={"name": "boundary-pat", "scopes": list(scopes), "expires_in_days": 1}
    )
    assert r.status_code == 201, r.text
    token_id, raw = r.json()["id"], r.json()["token"]
    c = make_client(origin=None)
    c.headers["Authorization"] = f"Bearer {raw}"
    return token_id, c


# ------------------------------------------------------------------ retraction: unit boundaries


def test_retraction_parse_strips_nul_and_handles_malformed_dates():
    url = retraction.crossref_work_url(f"10.1000/a{NUL}b?x=1#frag")
    assert NUL not in url
    assert url == "https://api.crossref.org/works/10.1000/a%00b%3Fx%3D1%23frag"

    status, notices = retraction.parse_crossref_message(
        {
            "updated-by": [
                {
                    "DOI": f"10.1/ret{NUL}1",
                    "type": f"retraction{NUL}",
                    "label": f"Retraction{NUL} Notice",
                    "source": f"retraction-watch{NUL}",
                    "updated": "not-a-dict",
                },
                {
                    "DOI": NUL,
                    "type": "correction",
                    "label": "Erratum",
                    "source": NUL,
                    "updated": {"date-parts": [[]], "date-time": "not-a-date"},
                },
                {
                    "DOI": "10.1/str-parts",
                    "type": "correction",
                    "updated": {"date-parts": [["2025"]], "date-time": None},
                },
                {
                    "DOI": "10.1/none-parts",
                    "type": "corrigendum",
                    "updated": {"date-parts": [None]},
                },
            ],
            "relation": {"is-retracted-by": [{"id-type": "doi", "id": f"10.1/rel{NUL}2"}]},
        }
    )
    assert status == "retracted"
    assert len(notices) == 5
    for notice in notices:
        for val in (notice.doi, notice.type, notice.label, notice.source, notice.date):
            if val is not None:
                assert NUL not in val
    first = next(n for n in notices if n.source == "retraction-watch")
    assert first.doi == "10.1/ret1"
    assert first.label == "Retraction Notice"
    assert first.date is None
    nul_only = next(n for n in notices if n.label == "Erratum")
    assert nul_only.doi is None and nul_only.source is None and nul_only.date is None
    rel = next(n for n in notices if n.source == "crossref-relation")
    assert rel.doi == "10.1/rel2"


async def test_retraction_lookup_malformed_and_redirect_boundaries():
    contact = "-".join(["lab", "contact"]) + "@example.org"
    oversize_body = b"{" + b"a" * (retraction.MAX_LOOKUP_BYTES + 32) + b"}"

    cases: list[httpx.Response] = [
        httpx.Response(400, content=b"bad request"),
        httpx.Response(403, content=b"forbidden"),
        httpx.Response(500, content=b"internal error"),
        httpx.Response(200, content=b"null"),
        httpx.Response(200, content=b"123"),
        httpx.Response(200, json={}),
        httpx.Response(200, json={"message": None}),
        httpx.Response(302),  # redirect without Location
        httpx.Response(200, content=oversize_body),  # oversize without explicit content-length check
    ]
    for resp in cases:
        def _handler(req: httpx.Request, r=resp) -> httpx.Response:
            return r

        async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as c:
            with pytest.raises(retraction.LookupFailed) as exc_info:
                await retraction.lookup_crossref(c, DOI, mailto=contact)
        assert contact not in str(exc_info.value)

    # Too many redirects (> max_redirects=3) on the allowed host
    hops = 0

    def _loop_redirect(req: httpx.Request) -> httpx.Response:
        nonlocal hops
        hops += 1
        return httpx.Response(302, headers={"location": f"https://{retraction.CROSSREF_HOST}/works/{DOI}?hop={hops}"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_loop_redirect)) as c:
        with pytest.raises(retraction.LookupFailed):
            await retraction.lookup_crossref(c, DOI, mailto=contact)
    assert hops == 4


# ------------------------------------------------------------------ retraction: API boundaries


async def test_retraction_check_persists_nul_sanitized_notice(login, resolver, crossref):
    _, c = await login("ret-nul@example.com")
    p = await create_doi_paper(c, resolver)
    crossref.routes[CROSSREF_URL] = work_response(
        {
            "DOI": DOI,
            "updated-by": [
                {
                    "DOI": f"10.1145/ret{NUL}99",
                    "type": "retraction",
                    "label": f"Retraction{NUL} Notice",
                    "source": f"retraction-watch{NUL}",
                    "updated": {"date-parts": [[2025, 4, 1]]},
                }
            ],
        }
    )

    r = await c.post(f"{API}/papers/{p['id']}/retraction-check")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["outcome"] == "checked"
    assert body["status"] == "retracted"
    assert body["notices"][0]["doi"] == "10.1145/ret99"
    assert NUL not in body["notices"][0]["label"]

    detail = (await c.get(f"{API}/papers/{p['id']}")).json()
    assert detail["retraction_status"] == "retracted"
    assert detail["retraction_notices"][0]["doi"] == "10.1145/ret99"


async def test_retraction_not_found_invalid_path_and_doi_boundaries(login, make_client, resolver, crossref):
    anon = make_client()
    _, c = await login("ret-bounds@example.com")
    p = await create_doi_paper(c, resolver)

    # Unauthenticated -> 401 on all retraction endpoints
    assert (await anon.post(f"{API}/papers/{p['id']}/retraction-check")).status_code == 401
    assert (await anon.post(f"{API}/papers/{p['id']}/retraction-dismiss")).status_code == 401
    assert (await anon.delete(f"{API}/papers/{p['id']}/retraction-dismiss")).status_code == 401

    # Missing UUID -> 404 on all endpoints
    assert (await c.post(f"{API}/papers/{MISSING_ID}/retraction-check")).status_code == 404
    assert (await c.post(f"{API}/papers/{MISSING_ID}/retraction-dismiss")).status_code == 404
    assert (await c.delete(f"{API}/papers/{MISSING_ID}/retraction-dismiss")).status_code == 404

    # Invalid UUID and NUL-encoded path -> 422 on all endpoints
    for bad_id in ("not-a-uuid", f"{MISSING_ID}%00"):
        assert (await c.post(f"{API}/papers/{bad_id}/retraction-check")).status_code == 422
        assert (await c.post(f"{API}/papers/{bad_id}/retraction-dismiss")).status_code == 422
        assert (await c.delete(f"{API}/papers/{bad_id}/retraction-dismiss")).status_code == 422

    # arXiv-only paper (no DOI) -> 422
    resolver.add(make_meta("2405.12345"))
    arxiv_paper = (await c.post(f"{API}/papers/metadata-only", json={"identifier": "2405.12345"})).json()
    r_arxiv = await c.post(f"{API}/papers/{arxiv_paper['id']}/retraction-check")
    assert r_arxiv.status_code == 422 and r_arxiv.json()["detail"] == "Paper has no DOI"

    # Whitespace-only DOI in DB -> 422
    async with get_sessionmaker()() as db:
        await db.execute(update(Paper).where(Paper.id == uuid.UUID(p["id"])).values(doi="   \t  "))
        await db.commit()
    r_ws_doi = await c.post(f"{API}/papers/{p['id']}/retraction-check")
    assert r_ws_doi.status_code == 422 and r_ws_doi.json()["detail"] == "Paper has no DOI"

    assert crossref.seen == []


async def test_retraction_cross_workspace_viewer_and_pat_boundaries(login, make_client, resolver, crossref):
    _, owner = await login("ret-xws-owner@example.com")
    _, viewer = await login("ret-xws-viewer@example.com")
    _, stranger = await login("ret-xws-stranger@example.com")

    ws = (await owner.post(f"{API}/workspaces", json={"name": "Ret Shared"})).json()
    await join_workspace(owner, viewer, ws["id"], "ret-xws-viewer@example.com", "viewer")
    paper = await create_doi_paper(owner, resolver, workspace_id=ws["id"])
    pid = paper["id"]

    crossref.routes[CROSSREF_URL] = work_response(
        {"DOI": DOI, "updated-by": [{"DOI": "10.1/ret.1", "type": "retraction", "label": "Retraction"}]}
    )

    # write:papers PAT succeeds on check, dismiss, and restore
    rw_id, rw_pat = await make_pat(owner, make_client, scopes=("read:papers", "write:papers"))
    assert (await rw_pat.post(f"{API}/papers/{pid}/retraction-check")).json()["status"] == "retracted"
    assert (await rw_pat.post(f"{API}/papers/{pid}/retraction-dismiss")).json()["retraction_dismissed"] is True
    assert (await rw_pat.delete(f"{API}/papers/{pid}/retraction-dismiss")).json()["retraction_dismissed"] is False

    # Viewer cannot mutate (404), but CAN read the recorded status and notices
    assert (await viewer.post(f"{API}/papers/{pid}/retraction-check")).status_code == 404
    assert (await viewer.post(f"{API}/papers/{pid}/retraction-dismiss")).status_code == 404
    assert (await viewer.delete(f"{API}/papers/{pid}/retraction-dismiss")).status_code == 404
    light = (await viewer.get(f"{API}/papers/light", params={"workspace_id": ws["id"]})).json()
    assert light[0]["retraction_status"] == "retracted" and light[0]["retraction_dismissed"] is False
    detail = (await viewer.get(f"{API}/papers/{pid}")).json()
    assert detail["retraction_status"] == "retracted" and len(detail["retraction_notices"]) == 1

    # Stranger gets 404 on all 3 endpoints
    assert (await stranger.post(f"{API}/papers/{pid}/retraction-check")).status_code == 404
    assert (await stranger.post(f"{API}/papers/{pid}/retraction-dismiss")).status_code == 404
    assert (await stranger.delete(f"{API}/papers/{pid}/retraction-dismiss")).status_code == 404

    # Revoked PAT -> 401
    assert (await owner.delete(f"{API}/tokens/{rw_id}")).status_code == 204
    assert (await rw_pat.post(f"{API}/papers/{pid}/retraction-check")).status_code == 401
    assert (await rw_pat.post(f"{API}/papers/{pid}/retraction-dismiss")).status_code == 401
    assert (await rw_pat.delete(f"{API}/papers/{pid}/retraction-dismiss")).status_code == 401

    # Expired PAT -> 401
    exp_id, exp_pat = await make_pat(owner, make_client, scopes=("read:papers", "write:papers"))
    async with get_sessionmaker()() as db:
        await db.execute(
            update(ApiKey)
            .where(ApiKey.id == uuid.UUID(exp_id))
            .values(expires_at=datetime.now(UTC) - timedelta(minutes=1))
        )
        await db.commit()
    assert (await exp_pat.post(f"{API}/papers/{pid}/retraction-check")).status_code == 401
    assert (await exp_pat.post(f"{API}/papers/{pid}/retraction-dismiss")).status_code == 401
    assert (await exp_pat.delete(f"{API}/papers/{pid}/retraction-dismiss")).status_code == 401


async def test_retraction_timeout_recheck_idempotency_and_state_preservation(login, resolver, crossref, monkeypatch):
    _, c = await login("ret-idem@example.com")
    p = await create_doi_paper(c, resolver)
    pid = p["id"]

    # DELETE /retraction-dismiss on unchecked paper is idempotent 200
    r_del_init = await c.delete(f"{API}/papers/{pid}/retraction-dismiss")
    assert r_del_init.status_code == 200 and r_del_init.json()["retraction_dismissed"] is False

    # Initial check -> retracted
    crossref.routes[CROSSREF_URL] = work_response(
        {"DOI": DOI, "updated-by": [{"DOI": "10.1/ret.idem", "type": "retraction", "label": "Retraction"}]}
    )
    first = (await c.post(f"{API}/papers/{pid}/retraction-check")).json()
    assert first["outcome"] == "checked" and first["status"] == "retracted"
    first_checked_at = first["checked_at"]

    # Double POST /retraction-dismiss is idempotent and preserves original dismissed_at timestamp
    d1 = (await c.post(f"{API}/papers/{pid}/retraction-dismiss")).json()
    d2 = (await c.post(f"{API}/papers/{pid}/retraction-dismiss")).json()
    assert d1["retraction_dismissed"] is True
    assert d2["retraction_dismissed_at"] == d1["retraction_dismissed_at"]
    dismissed_at = d1["retraction_dismissed_at"]

    # Overall timeout -> failed / timeout, preserving retracted status, notices, checked_at, and dismissed_at
    real_lookup = retraction.lookup_crossref

    async def slow_lookup(*args, **kwargs):
        await asyncio.sleep(5)

    monkeypatch.setattr(retraction, "TOTAL_TIMEOUT", 0.05)
    monkeypatch.setattr(retraction, "lookup_crossref", slow_lookup)
    r_to = await c.post(f"{API}/papers/{pid}/retraction-check")
    assert r_to.status_code == 200
    assert r_to.json()["outcome"] == "failed" and r_to.json()["reason"] == "timeout"
    assert r_to.json()["paper"] is None

    # Restore lookup; test 404 and 503 also preserve retracted + dismissed state
    monkeypatch.setattr(retraction, "lookup_crossref", real_lookup)
    monkeypatch.setattr(retraction, "TOTAL_TIMEOUT", 30.0)
    crossref.routes.pop(CROSSREF_URL)
    assert (await c.post(f"{API}/papers/{pid}/retraction-check")).json()["outcome"] == "not_found"
    crossref.routes[CROSSREF_URL] = httpx.Response(503, content=b"unavailable")
    assert (await c.post(f"{API}/papers/{pid}/retraction-check")).json()["outcome"] == "failed"

    preserved = (await c.get(f"{API}/papers/{pid}")).json()
    assert preserved["retraction_status"] == "retracted"
    assert preserved["retraction_checked_at"] == first_checked_at
    assert preserved["retraction_dismissed"] is True
    assert preserved["retraction_dismissed_at"] == dismissed_at
    assert len(preserved["retraction_notices"]) == 1

    # Re-check returning clean clears notices and dismissal
    crossref.routes[CROSSREF_URL] = work_response({"DOI": DOI, "title": ["Now Clean"]})
    cleaned = (await c.post(f"{API}/papers/{pid}/retraction-check")).json()
    assert cleaned["outcome"] == "checked" and cleaned["status"] == "none"
    assert cleaned["notices"] == []
    assert cleaned["paper"]["retraction_dismissed"] is False
    assert cleaned["paper"]["retraction_dismissed_at"] is None


async def test_retraction_instance_rate_limit_and_log_privacy(login, resolver, crossref, monkeypatch, caplog):
    contact = "-".join(["privacy", "mailto"]) + "@example.org"
    title = "Unique Retraction Log Privacy Title"
    monkeypatch.setattr(get_settings(), "crossref_mailto", contact)
    monkeypatch.setattr(retraction_api, "INSTANCE_RATE_LIMIT", 1)

    _, user_a = await login("ret-rl-a@example.com")
    _, user_b = await login("ret-rl-b@example.com")
    pa = await create_doi_paper(user_a, resolver, title=title)
    pb = await create_doi_paper(user_b, resolver, title=title)

    crossref.routes[CROSSREF_URL] = work_response({"DOI": DOI, "title": [title]})
    with caplog.at_level(logging.INFO, logger="biblioflow.retraction"):
        assert (await user_a.post(f"{API}/papers/{pa['id']}/retraction-check")).status_code == 200
        assert (await user_b.post(f"{API}/papers/{pb['id']}/retraction-check")).status_code == 429

    assert len(crossref.seen) == 1
    log_text = "\n".join(rec.getMessage() for rec in caplog.records)
    assert pa["id"] in log_text
    assert DOI not in log_text
    assert title not in log_text
    assert contact not in log_text


# ------------------------------------------------------------------ open-access: unit boundaries


async def test_oa_unit_url_candidates_lookup_and_download_boundaries(tmp_path):
    # unpaywall_url percent-encodes NUL, spaces, query, fragment
    u = open_access.unpaywall_url(f"10.1000/a{NUL}b?q=1#frag")
    assert NUL not in u
    assert u == "https://api.unpaywall.org/v2/10.1000/a%00b%3Fq%3D1%23frag"

    # candidates: uppercase schemes accepted, best_oa_location alone without oa_locations, cap at MAX_LOCATIONS
    best_only = open_access.candidates(
        {"is_oa": True, "best_oa_location": oa_loc("HTTPS://REPO.EXAMPLE.ORG/P.PDF")}
    )
    assert [x.url for x in best_only] == ["HTTPS://REPO.EXAMPLE.ORG/P.PDF"]
    capped = open_access.candidates(
        oa_record(
            oa_loc("HTTP://a.example.org/1.pdf"),
            oa_loc("HTTPS://b.example.org/2.pdf"),
            oa_loc("https://c.example.org/3.pdf"),
            oa_loc("https://d.example.org/4.pdf"),
        )
    )
    assert len(capped) == open_access.MAX_LOCATIONS

    # lookup: additional non-dict JSON, 4xx/5xx, bad redirects, streamed oversize without content-length
    contact = "-".join(["oa", "unit", "contact"]) + "@example.org"
    oversize_body = b"{" + b"a" * (open_access.MAX_LOOKUP_BYTES + 32) + b"}"
    for resp in (
        httpx.Response(400, content=b"bad"),
        httpx.Response(403, content=b"forbidden"),
        httpx.Response(500, content=b"err"),
        httpx.Response(200, content=b"null"),
        httpx.Response(200, content=b"123"),
        httpx.Response(200, content=b"true"),
        httpx.Response(302),  # missing Location
        httpx.Response(200, content=oversize_body),
    ):
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req, r=resp: r)) as c:
            with pytest.raises(open_access.LookupFailed) as exc_info:
                await open_access.lookup(c, DOI, contact)
        assert contact not in str(exc_info.value)

    # Too many redirects on api.unpaywall.org
    hops = 0

    def _loop_redirect(req: httpx.Request) -> httpx.Response:
        nonlocal hops
        hops += 1
        return httpx.Response(302, headers={"location": f"https://{open_access.UNPAYWALL_HOST}/v2/{DOI}?h={hops}"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_loop_redirect)) as c:
        with pytest.raises(open_access.LookupFailed):
            await open_access.lookup(c, DOI, contact)
    assert hops == 4

    # download_first boundaries
    def make_factory(routes: dict[str, httpx.Response]):
        def _factory():
            c = safe_client()
            c._transport = httpx.MockTransport(
                lambda req: routes.get(str(req.url), httpx.Response(404, content=b"missing"))
            )
            return c

        return _factory

    # NUL in location URL -> blocked
    with pytest.raises(open_access.FetchFailed) as exc_nul:
        await open_access.download_first(
            make_factory({}),
            [open_access.Location(url=f"https://repo.example.org/a{NUL}b.pdf", host_type=None, version=None, license=None)],
            root=tmp_path,
            max_bytes=1024,
        )
    assert (exc_nul.value.reason, exc_nul.value.attempts) == ("blocked", 1)

    # Declared content-length > max_bytes -> too_large
    with pytest.raises(open_access.FetchFailed) as exc_len:
        await open_access.download_first(
            make_factory(
                {"https://repo.example.org/big.pdf": httpx.Response(200, headers={"content-length": "9999"}, content=b"%PDF-")}
            ),
            [open_access.Location(url="https://repo.example.org/big.pdf", host_type=None, version=None, license=None)],
            root=tmp_path,
            max_bytes=1024,
        )
    assert (exc_len.value.reason, exc_len.value.attempts) == ("too_large", 1)

    # HTML landing page without citation_pdf_url -> download_failed
    with pytest.raises(open_access.FetchFailed) as exc_no_meta:
        await open_access.download_first(
            make_factory(
                {"https://repo.example.org/no-meta": httpx.Response(200, text="<html><body>no link</body></html>", headers={"content-type": "text/html"})}
            ),
            [open_access.Location(url="https://repo.example.org/no-meta", host_type=None, version=None, license=None)],
            root=tmp_path,
            max_bytes=1024,
        )
    assert (exc_no_meta.value.reason, exc_no_meta.value.attempts) == ("download_failed", 1)

    # HTML landing page pointing to another HTML page (2nd hop HTML) -> download_failed
    with pytest.raises(open_access.FetchFailed) as exc_2hop:
        await open_access.download_first(
            make_factory(
                {
                    "https://repo.example.org/hop1": httpx.Response(
                        200,
                        text='<meta name="citation_pdf_url" content="https://repo.example.org/hop2">',
                        headers={"content-type": "text/html"},
                    ),
                    "https://repo.example.org/hop2": httpx.Response(
                        200, text="<html>still html</html>", headers={"content-type": "text/html"}
                    ),
                }
            ),
            [open_access.Location(url="https://repo.example.org/hop1", host_type=None, version=None, license=None)],
            root=tmp_path,
            max_bytes=1024,
        )
    assert (exc_2hop.value.reason, exc_2hop.value.attempts) == ("download_failed", 1)

    # HTML landing page with javascript: citation_pdf_url -> blocked
    with pytest.raises(open_access.FetchFailed) as exc_js:
        await open_access.download_first(
            make_factory(
                {
                    "https://repo.example.org/js": httpx.Response(
                        200,
                        text='<meta name="citation_pdf_url" content="javascript:alert(1)">',
                        headers={"content-type": "text/html"},
                    )
                }
            ),
            [open_access.Location(url="https://repo.example.org/js", host_type=None, version=None, license=None)],
            root=tmp_path,
            max_bytes=1024,
        )
    assert (exc_js.value.reason, exc_js.value.attempts) == ("blocked", 1)

    # Multi-location fallback with mixed reasons reports last reason and total attempts
    with pytest.raises(open_access.FetchFailed) as exc_mix:
        await open_access.download_first(
            make_factory(
                {
                    "https://repo.example.org/big.pdf": httpx.Response(200, headers={"content-length": "9999"}, content=b"%PDF-"),
                    "https://repo.example.org/err.pdf": httpx.Response(502, content=b"bad gw"),
                }
            ),
            [
                open_access.Location(url="http://127.0.0.1/blocked.pdf", host_type=None, version=None, license=None),
                open_access.Location(url="https://repo.example.org/big.pdf", host_type=None, version=None, license=None),
                open_access.Location(url="https://repo.example.org/err.pdf", host_type=None, version=None, license=None),
            ],
            root=tmp_path,
            max_bytes=1024,
        )
    assert (exc_mix.value.reason, exc_mix.value.attempts) == ("download_failed", 3)


# ------------------------------------------------------------------ open-access: API boundaries


async def test_oa_auth_status_config_and_input_boundaries(login, make_client, resolver, storage, enqueued, oa_on, web, monkeypatch):
    anon = make_client()
    _, owner = await login("oa-auth-owner@example.com")
    _, viewer = await login("oa-auth-viewer@example.com")
    ws = (await owner.post(f"{API}/workspaces", json={"name": "OA Auth Lab"})).json()
    await join_workspace(owner, viewer, ws["id"], "oa-auth-viewer@example.com", "viewer")
    p = await create_doi_paper(owner, resolver, workspace_id=ws["id"])

    # Unauthenticated -> 401
    assert (await anon.get(f"{API}/papers/open-access/status")).status_code == 401
    assert (await anon.post(f"{API}/papers/{p['id']}/open-access-pdf")).status_code == 401

    # Viewer can read status (200) but cannot fetch (404)
    assert (await viewer.get(f"{API}/papers/open-access/status")).status_code == 200
    assert (await viewer.post(f"{API}/papers/{p['id']}/open-access-pdf")).status_code == 404

    # Write-only PAT cannot read status (403)
    _, wo_pat = await make_pat(owner, make_client, scopes=("write:papers",))
    assert (await wo_pat.get(f"{API}/papers/open-access/status")).status_code == 403

    # Revoked and expired PATs -> 401 on both endpoints
    rev_id, rev_pat = await make_pat(owner, make_client, scopes=("read:papers", "write:papers"))
    assert (await owner.delete(f"{API}/tokens/{rev_id}")).status_code == 204
    assert (await rev_pat.get(f"{API}/papers/open-access/status")).status_code == 401
    assert (await rev_pat.post(f"{API}/papers/{p['id']}/open-access-pdf")).status_code == 401

    exp_id, exp_pat = await make_pat(owner, make_client, scopes=("read:papers", "write:papers"))
    async with get_sessionmaker()() as db:
        await db.execute(
            update(ApiKey)
            .where(ApiKey.id == uuid.UUID(exp_id))
            .values(expires_at=datetime.now(UTC) - timedelta(minutes=1))
        )
        await db.commit()
    assert (await exp_pat.get(f"{API}/papers/open-access/status")).status_code == 401
    assert (await exp_pat.post(f"{API}/papers/{p['id']}/open-access-pdf")).status_code == 401

    # Email validation edge cases (problem never leaks configured value)
    for bad_email in ("   ", "@example.org", "user@localhost", "a b@example.org"):
        monkeypatch.setattr(oa_on, "unpaywall_email", bad_email)
        r_st = (await owner.get(f"{API}/papers/open-access/status")).json()
        assert r_st["enabled"] is False
        assert bad_email.strip() not in (r_st["problem"] or "") or not bad_email.strip()
        assert (await owner.post(f"{API}/papers/{p['id']}/open-access-pdf")).status_code == 404

    # Valid email with surrounding spaces is accepted
    monkeypatch.setattr(oa_on, "unpaywall_email", f"  {EMAIL}  ")
    assert (await owner.get(f"{API}/papers/open-access/status")).json() == {"enabled": True, "problem": None}

    # Invalid UUID and NUL-encoded path -> 422
    for bad_id in ("not-a-uuid", f"{MISSING_ID}%00"):
        assert (await owner.post(f"{API}/papers/{bad_id}/open-access-pdf")).status_code == 422

    # arXiv-only paper and whitespace-only DOI -> 422
    resolver.add(make_meta("2405.12345"))
    arxiv_p = (await owner.post(f"{API}/papers/metadata-only", json={"identifier": "2405.12345"})).json()
    assert (await owner.post(f"{API}/papers/{arxiv_p['id']}/open-access-pdf")).status_code == 422

    async with get_sessionmaker()() as db:
        await db.execute(update(Paper).where(Paper.id == uuid.UUID(p["id"])).values(doi="   "))
        await db.commit()
    assert (await owner.post(f"{API}/papers/{p['id']}/open-access-pdf")).status_code == 422

    # Feature disabled returns 404 even for missing UUID or paper without DOI
    monkeypatch.setattr(oa_on, "oa_pdf_fetch_enabled", False)
    assert (await owner.post(f"{API}/papers/{MISSING_ID}/open-access-pdf")).status_code == 404
    assert (await owner.post(f"{API}/papers/{arxiv_p['id']}/open-access-pdf")).status_code == 404

    assert web.seen == []


async def test_oa_download_timeout_concurrent_upload_and_deleted_workspace(
    login, resolver, storage, enqueued, oa_on, web, monkeypatch
):
    data = make_pdf(["Scalable BGP Routing in Clos Fabrics"])
    pdf_url = "https://repo.example.org/files/paper.pdf"
    web.routes[UNPAYWALL_URL] = httpx.Response(200, json=oa_record(oa_loc(pdf_url)))
    web.routes[pdf_url] = pdf_response(data)

    _, c = await login("oa-race@example.com")
    p1 = await create_doi_paper(c, resolver)

    # 1. Timeout during download_first (after lookup succeeds)
    real_download = open_access.download_first

    async def slow_download(*args, **kwargs):
        await asyncio.sleep(5)

    monkeypatch.setattr(open_access, "TOTAL_TIMEOUT", 0.05)
    monkeypatch.setattr(open_access, "download_first", slow_download)
    r_to = await c.post(f"{API}/papers/{p1['id']}/open-access-pdf")
    assert r_to.status_code == 200
    assert (r_to.json()["outcome"], r_to.json()["reason"]) == ("failed", "timeout")
    assert no_leftovers(storage) and enqueued.jobs == []

    # 2. Concurrent upload attaches a PDF during network I/O -> 409 and cleans up staged file
    monkeypatch.setattr(open_access, "TOTAL_TIMEOUT", 120.0)

    async def download_then_mark_has_pdf(*args, **kwargs):
        res = await real_download(*args, **kwargs)
        async with get_sessionmaker()() as db:
            await db.execute(update(Paper).where(Paper.id == uuid.UUID(p1["id"])).values(has_pdf=True))
            await db.commit()
        return res

    monkeypatch.setattr(open_access, "download_first", download_then_mark_has_pdf)
    r_conflict = await c.post(f"{API}/papers/{p1['id']}/open-access-pdf")
    assert r_conflict.status_code == 409
    assert no_leftovers(storage) and enqueued.jobs == []

    # 3. Workspace deleted during network I/O -> 404 and cleans up staged file
    ws = (await c.post(f"{API}/workspaces", json={"name": "Ephemeral OA WS"})).json()
    p2 = await create_doi_paper(c, resolver, workspace_id=ws["id"])

    async def download_then_delete_ws(*args, **kwargs):
        res = await real_download(*args, **kwargs)
        async with get_sessionmaker()() as db:
            await db.execute(delete(Workspace).where(Workspace.id == uuid.UUID(ws["id"])))
            await db.commit()
        return res

    monkeypatch.setattr(open_access, "download_first", download_then_delete_ws)
    r_gone = await c.post(f"{API}/papers/{p2['id']}/open-access-pdf")
    assert r_gone.status_code == 404
    assert no_leftovers(storage) and enqueued.jobs == []


async def test_oa_retry_idempotency_reading_status_instance_limit_and_logs(
    login, resolver, storage, enqueued, oa_on, web, monkeypatch, caplog
):
    contact = "-".join(["oa", "log", "privacy"]) + "@example.org"
    title = "Unique OA Log Privacy Title"
    monkeypatch.setattr(oa_on, "unpaywall_email", contact)

    _, user_a = await login("oa-idem-a@example.com")
    _, user_b = await login("oa-idem-b@example.com")
    p = await create_doi_paper(user_a, resolver, title=title)
    pid = p["id"]

    # Set status to "reading" before fetching OA PDF
    assert (await user_a.patch(f"{API}/papers/{pid}", json={"status": "reading"})).status_code == 200

    # First attempt fails (503) -> stays without PDF and keeps "reading"
    web.routes[UNPAYWALL_URL] = httpx.Response(503, content=b"down")
    with caplog.at_level(logging.INFO, logger="biblioflow.open_access"):
        r1 = await user_a.post(f"{API}/papers/{pid}/open-access-pdf")
        assert r1.status_code == 200 and r1.json()["outcome"] == "failed"

        # Second attempt succeeds -> attaches PDF and preserves "reading" (does not reset to "unread")
        data = make_pdf([title])
        pdf_url = "https://repo.example.org/files/reading.pdf"
        web.routes[UNPAYWALL_URL] = httpx.Response(200, json=oa_record(oa_loc(pdf_url)))
        web.routes[pdf_url] = pdf_response(data)
        r2 = await user_a.post(f"{API}/papers/{pid}/open-access-pdf")
        assert r2.status_code == 200 and r2.json()["outcome"] == "attached"
        assert r2.json()["paper"]["has_pdf"] is True
        assert r2.json()["paper"]["status"] == "reading"

    # Third attempt -> 409 without contacting Unpaywall again
    seen_before = len(web.seen)
    assert (await user_a.post(f"{API}/papers/{pid}/open-access-pdf")).status_code == 409
    assert len(web.seen) == seen_before

    # Log privacy: paper id and host may appear, but never email, DOI, or title
    log_text = "\n".join(rec.getMessage() for rec in caplog.records)
    assert pid in log_text
    assert contact not in log_text
    assert DOI not in log_text
    assert title not in log_text

    # Shared instance rate limit across users -> user B hits 429 without contacting Unpaywall
    monkeypatch.setattr(oa_api, "INSTANCE_RATE_LIMIT", 1)
    pb = await create_doi_paper(user_b, resolver, title=title)
    seen_before_rl = len(web.seen)
    assert (await user_b.post(f"{API}/papers/{pb['id']}/open-access-pdf")).status_code == 429
    assert len(web.seen) == seen_before_rl
