"""Open-access PDF fetch via Unpaywall (specs/oa-pdf-fetch.md). All HTTP is mocked; no real network."""

import httpx
import pytest

from app.api.v1 import open_access as oa_api
from app.core.config import get_settings
from app.core.net import safe_client
from app.services import open_access
from tests.helpers import join_workspace, make_meta, pdf_files
from tests.pdfgen import make_pdf

API = "/api/v1"
DOI = "10.1145/3651890"
EMAIL = "you@example.com"
UNPAYWALL = f"https://api.unpaywall.org/v2/{DOI}"


@pytest.fixture
def oa_on(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "oa_pdf_fetch_enabled", True)
    monkeypatch.setattr(s, "unpaywall_email", EMAIL)
    return s


@pytest.fixture
def web(monkeypatch):
    """Route every outgoing request (lookup and download) through ``web.routes``: url-without-query -> response."""

    class Web:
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
            client = safe_client()  # same class/options as production, but no real network
            client._transport = httpx.MockTransport(self.handler)
            return client

    w = Web()
    monkeypatch.setattr(oa_api, "_lookup_client_factory", w.factory)
    monkeypatch.setattr(oa_api, "_download_client_factory", w.factory)
    return w


def record(*locations, best=None, is_oa=True):
    locs = list(locations)
    return {
        "doi": DOI,
        "is_oa": is_oa,
        "best_oa_location": best if best is not None else (locs[0] if locs else None),
        "oa_locations": locs,
    }


def loc(url_for_pdf=None, url=None, host_type="repository"):
    return {"url_for_pdf": url_for_pdf, "url": url or url_for_pdf, "host_type": host_type,
            "version": "acceptedVersion", "license": "cc-by"}


def pdf_response(data: bytes) -> httpx.Response:
    return httpx.Response(200, content=data, headers={"content-type": "application/pdf"})


async def wishlist(c, resolver, doi=DOI, **kw):
    resolver.add(make_meta(doi, **kw))
    r = await c.post(f"{API}/papers/metadata-only", json={"identifier": doi})
    assert r.status_code == 201, r.text
    return r.json()


async def fetch(c, paper_id):
    return await c.post(f"{API}/papers/{paper_id}/open-access-pdf")


def no_leftovers(storage) -> bool:
    d = storage.library / ".incoming"
    return pdf_files(storage.library) == [] and (not d.exists() or not list(d.iterdir()))


# ------------------------------------------------------------------ config / status
def test_disabled_by_default():
    from app.core.config import Settings

    assert Settings.model_fields["oa_pdf_fetch_enabled"].default is False
    assert Settings.model_fields["unpaywall_email"].default is None


async def test_status_and_disabled(login, resolver, storage, enqueued, web, monkeypatch):
    _, c = await login("a@example.com")
    p = await wishlist(c, resolver)
    s = get_settings()
    monkeypatch.setattr(s, "oa_pdf_fetch_enabled", False)
    monkeypatch.setattr(s, "unpaywall_email", EMAIL)
    r = await c.get(f"{API}/papers/open-access/status")
    assert r.status_code == 200 and r.json() == {"enabled": False, "problem": "OA_PDF_FETCH_ENABLED is false"}
    assert (await fetch(c, p["id"])).status_code == 404

    monkeypatch.setattr(s, "oa_pdf_fetch_enabled", True)
    monkeypatch.setattr(s, "unpaywall_email", None)
    r = (await c.get(f"{API}/papers/open-access/status")).json()
    assert r["enabled"] is False and "UNPAYWALL_EMAIL" in r["problem"] and EMAIL not in r["problem"]
    assert (await fetch(c, p["id"])).status_code == 404
    monkeypatch.setattr(s, "unpaywall_email", "not an address")
    assert (await c.get(f"{API}/papers/open-access/status")).json()["enabled"] is False

    monkeypatch.setattr(s, "unpaywall_email", EMAIL)
    assert (await c.get(f"{API}/papers/open-access/status")).json() == {"enabled": True, "problem": None}
    assert web.seen == []  # neither the status nor a disabled fetch contacts anyone


# ------------------------------------------------------------------ success
async def test_attaches_pdf_to_wishlist(login, resolver, storage, enqueued, oa_on, web):
    data = make_pdf(["Scalable BGP Routing in Clos Fabrics"])
    web.routes[UNPAYWALL] = httpx.Response(200, json=record(loc("https://repo.example.org/files/paper.pdf")))
    web.routes["https://repo.example.org/files/paper.pdf"] = pdf_response(data)
    _, c = await login("a@example.com")
    p = await wishlist(c, resolver)
    assert p["status"] == "wishlist" and p["has_pdf"] is False

    r = await fetch(c, p["id"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["outcome"] == "attached" and body["reason"] is None and body["attempts"] == 1
    assert body["source"] == {
        "url": "https://repo.example.org/files/paper.pdf", "host_type": "repository",
        "version": "acceptedVersion", "license": "cc-by",
    }
    paper = body["paper"]
    assert paper["id"] == p["id"] and paper["has_pdf"] is True and paper["status"] == "unread"
    assert paper["identifier"] == DOI and paper["title"] == p["title"]  # bibliography untouched
    assert paper["relative_file_path"].startswith(f"2024/{DOI.replace('/', '_')}_")
    assert (storage.library / paper["relative_file_path"]).read_bytes() == data
    assert enqueued.jobs == [("process_paper", p["id"])]
    lookup = web.seen[0]
    assert lookup.host == "api.unpaywall.org" and lookup.path == f"/v2/{DOI}" and lookup.params["email"] == EMAIL

    # now it has a PDF
    assert (await fetch(c, p["id"])).status_code == 409


async def test_falls_back_to_next_location(login, resolver, storage, enqueued, oa_on, web):
    data = make_pdf(["Scalable BGP Routing in Clos Fabrics"])
    web.routes[UNPAYWALL] = httpx.Response(200, json=record(
        loc("https://publisher.example.com/pdf/1", host_type="publisher"),
        loc("https://html.example.org/fake.pdf"),
        loc(None, url="https://repo.example.org/record/1"),  # landing page only: tried last
        loc("https://repo.example.org/files/paper.pdf"),
    ))
    web.routes["https://publisher.example.com/pdf/1"] = httpx.Response(403, content=b"forbidden")
    web.routes["https://html.example.org/fake.pdf"] = httpx.Response(
        200, content=b"<html>not a pdf</html>", headers={"content-type": "application/pdf"}
    )
    web.routes["https://repo.example.org/files/paper.pdf"] = pdf_response(data)
    _, c = await login("a@example.com")
    p = await wishlist(c, resolver)
    body = (await fetch(c, p["id"])).json()
    assert body["outcome"] == "attached" and body["attempts"] == 3
    assert body["source"]["url"] == "https://repo.example.org/files/paper.pdf"
    assert "https://repo.example.org/record/1" not in [str(u) for u in web.seen]  # only 3 locations
    assert len(pdf_files(storage.library)) == 1


async def test_landing_page_location(login, resolver, storage, enqueued, oa_on, web):
    data = make_pdf(["Scalable BGP Routing in Clos Fabrics"])
    web.routes[UNPAYWALL] = httpx.Response(200, json=record(loc(None, url="https://repo.example.org/record/1")))
    web.routes["https://repo.example.org/record/1"] = httpx.Response(
        200, text='<meta name="citation_pdf_url" content="/record/1/files/p.pdf">',
        headers={"content-type": "text/html"},
    )
    web.routes["https://repo.example.org/record/1/files/p.pdf"] = pdf_response(data)
    _, c = await login("a@example.com")
    p = await wishlist(c, resolver)
    body = (await fetch(c, p["id"])).json()
    assert body["outcome"] == "attached" and body["paper"]["has_pdf"] is True


def test_candidates_order_and_cap():
    r = record(
        loc("https://a.example.org/1.pdf"),
        loc("https://a.example.org/1.pdf"),  # duplicate
        loc(None, url="https://b.example.org/landing"),
        loc("ftp://c.example.org/x.pdf"),  # not http(s): its landing page is used instead
        loc("https://d.example.org/2.pdf"),
        loc("https://e.example.org/3.pdf"),
    )
    urls = [x.url for x in open_access.candidates(r)]
    assert urls == ["https://a.example.org/1.pdf", "https://d.example.org/2.pdf", "https://e.example.org/3.pdf"]
    assert open_access.candidates(record(loc("https://a.example.org/1.pdf"), is_oa=False)) == []
    assert open_access.candidates(None) == []
    assert open_access.candidates({"is_oa": True, "best_oa_location": "x", "oa_locations": "y"}) == []


def test_unpaywall_url_quotes_doi():
    assert open_access.unpaywall_url("10.1000/a b?c#d") == "https://api.unpaywall.org/v2/10.1000/a%20b%3Fc%23d"
    assert open_access.unpaywall_url("10.1002/(SICI)1097-4571") == "https://api.unpaywall.org/v2/10.1002/(SICI)1097-4571"


# ------------------------------------------------------------------ not found / failed
@pytest.mark.parametrize(
    ("lookup", "outcome", "reason"),
    [
        (httpx.Response(404, json={"error": True}), "not_found", "unknown_doi"),
        (httpx.Response(200, json=record(is_oa=False)), "not_found", "not_open_access"),
        (httpx.Response(200, json={"doi": DOI, "is_oa": True, "best_oa_location": None, "oa_locations": []}),
         "not_found", "not_open_access"),
        (httpx.Response(503, content=b"down"), "failed", "lookup_failed"),
        (httpx.Response(200, content=b"not json"), "failed", "lookup_failed"),
        (httpx.Response(200, json=["unexpected"]), "failed", "lookup_failed"),
        (httpx.ConnectError("boom"), "failed", "lookup_failed"),
        (httpx.Response(302, headers={"location": "https://evil.example.com/x"}), "failed", "lookup_failed"),
    ],
)
async def test_lookup_outcomes(login, resolver, storage, enqueued, oa_on, web, lookup, outcome, reason):
    web.routes[UNPAYWALL] = lookup
    _, c = await login("a@example.com")
    p = await wishlist(c, resolver)
    r = await fetch(c, p["id"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["outcome"], body["reason"], body["paper"], body["source"]) == (outcome, reason, None, None)
    assert [u.host for u in web.seen] == ["api.unpaywall.org"]  # an off-host redirect is not followed
    assert no_leftovers(storage) and enqueued.jobs == []
    assert (await c.get(f"{API}/papers/{p['id']}")).json()["status"] == "wishlist"


@pytest.mark.parametrize(
    ("download", "reason"),
    [
        (httpx.Response(302, headers={"location": "http://169.254.169.254/latest/meta-data"}), "blocked"),
        (httpx.Response(302, headers={"location": "http://10.0.0.5/x.pdf"}), "blocked"),
        (httpx.Response(200, content=b"%PDF-1.4\n" + b"z" * 2 * 1024 * 1024), "too_large"),
        (httpx.Response(200, content=b"%PDF-1.4\n" + b"junk" * 40), "invalid_pdf"),
        (httpx.Response(500, content=b"oops"), "download_failed"),
        (httpx.ReadTimeout("slow"), "download_failed"),
    ],
)
async def test_download_failures(login, resolver, storage, enqueued, oa_on, web, download, reason):
    web.routes[UNPAYWALL] = httpx.Response(200, json=record(loc("https://repo.example.org/files/paper.pdf")))
    web.routes["https://repo.example.org/files/paper.pdf"] = download
    _, c = await login("a@example.com")
    p = await wishlist(c, resolver)
    body = (await fetch(c, p["id"])).json()
    assert (body["outcome"], body["reason"], body["attempts"]) == ("failed", reason, 1)
    assert no_leftovers(storage) and enqueued.jobs == []


async def test_private_pdf_url_is_blocked(login, resolver, storage, enqueued, oa_on, web):
    web.routes[UNPAYWALL] = httpx.Response(200, json=record(loc("http://127.0.0.1/x.pdf"), loc("http://[::1]/y.pdf")))
    _, c = await login("a@example.com")
    p = await wishlist(c, resolver)
    body = (await fetch(c, p["id"])).json()
    assert (body["outcome"], body["reason"], body["attempts"]) == ("failed", "blocked", 2)
    assert [u.host for u in web.seen] == ["api.unpaywall.org"]


async def test_overall_timeout(login, resolver, storage, enqueued, oa_on, web, monkeypatch):
    import asyncio

    async def slow(*a, **kw):
        await asyncio.sleep(5)

    monkeypatch.setattr(open_access, "TOTAL_TIMEOUT", 0.05)
    monkeypatch.setattr(open_access, "lookup", slow)
    _, c = await login("a@example.com")
    p = await wishlist(c, resolver)
    body = (await fetch(c, p["id"])).json()
    assert (body["outcome"], body["reason"]) == ("failed", "timeout")


# ------------------------------------------------------------------ request errors / access
async def test_request_errors_and_access(login, pat_client, resolver, storage, enqueued, oa_on, web):
    web.routes[UNPAYWALL] = httpx.Response(404, json={"error": True})
    owner_user, owner = await login("o@example.com")
    _, viewer = await login("v@example.com")
    _, editor = await login("e@example.com")
    _, stranger = await login("s@example.com")
    shared = (await owner.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]
    await join_workspace(owner, viewer, shared, "v@example.com", "viewer")
    await join_workspace(owner, editor, shared, "e@example.com", "editor")
    resolver.add(make_meta(DOI))
    p = (await owner.post(f"{API}/papers/metadata-only", json={"identifier": DOI, "workspace_id": shared})).json()

    assert (await fetch(viewer, p["id"])).status_code == 404
    assert (await fetch(stranger, p["id"])).status_code == 404
    assert (await fetch(owner, "00000000-0000-0000-0000-000000000000")).status_code == 404
    ro = await pat_client(owner, scopes=("read:papers",))
    assert (await fetch(ro, p["id"])).status_code == 403
    assert (await ro.get(f"{API}/papers/open-access/status")).status_code == 200
    rw = await pat_client(owner)
    assert (await fetch(rw, p["id"])).json()["outcome"] == "not_found"
    assert (await fetch(editor, p["id"])).json()["outcome"] == "not_found"

    # no DOI (title-only wishlist entry)
    t = await owner.post(f"{API}/papers/metadata-only", json={"title": "A paper without any identifier"})
    r = await fetch(owner, t.json()["id"])
    assert r.status_code == 422 and r.json()["detail"] == "Paper has no DOI"
    assert len(web.seen) == 2  # 403 / 404 / 422 never reach Unpaywall


async def test_rate_limit(login, resolver, storage, enqueued, oa_on, web):
    web.routes[UNPAYWALL] = httpx.Response(404, json={"error": True})
    _, c = await login("a@example.com")
    p = await wishlist(c, resolver)
    codes = [(await fetch(c, p["id"])).status_code for _ in range(oa_api.USER_RATE_LIMIT + 1)]
    assert codes[:-1] == [200] * oa_api.USER_RATE_LIMIT and codes[-1] == 429
    assert len(web.seen) == oa_api.USER_RATE_LIMIT


async def test_releases_db_connection_during_network_io(login, resolver, storage, enqueued, oa_on, web):
    from app.db.session import get_engine

    data = make_pdf(["Scalable BGP Routing in Clos Fabrics"])
    web.routes[UNPAYWALL] = httpx.Response(200, json=record(loc("https://repo.example.org/files/paper.pdf")))
    web.routes["https://repo.example.org/files/paper.pdf"] = pdf_response(data)
    _, c = await login("a@example.com")
    p = await wishlist(c, resolver)

    checked_out_during_io: list[int] = []
    orig_handler = web.handler

    def spy_handler(request: httpx.Request) -> httpx.Response:
        checked_out_during_io.append(get_engine().pool.checkedout())
        return orig_handler(request)

    web.handler = spy_handler
    r = await fetch(c, p["id"])
    assert r.status_code == 200, r.text
    assert r.json()["outcome"] == "attached"
    assert r.json()["paper"]["has_pdf"] is True
    assert checked_out_during_io == [0, 0]  # both Unpaywall lookup and PDF download held no DB connection


async def test_paper_trashed_during_download_returns_404(login, resolver, storage, enqueued, oa_on, web, monkeypatch):
    from datetime import UTC, datetime
    import uuid
    from sqlalchemy import update
    from app.db.session import get_sessionmaker
    from app.models.paper import Paper

    data = make_pdf(["Scalable BGP Routing in Clos Fabrics"])
    web.routes[UNPAYWALL] = httpx.Response(200, json=record(loc("https://repo.example.org/files/paper.pdf")))
    web.routes["https://repo.example.org/files/paper.pdf"] = pdf_response(data)
    _, c = await login("a@example.com")
    p = await wishlist(c, resolver)

    real_download = open_access.download_first

    async def download_then_trash(*args, **kwargs):
        res = await real_download(*args, **kwargs)
        async with get_sessionmaker()() as db:
            await db.execute(update(Paper).where(Paper.id == uuid.UUID(p["id"])).values(deleted_at=datetime.now(UTC)))
            await db.commit()
        return res

    monkeypatch.setattr(open_access, "download_first", download_then_trash)
    r = await fetch(c, p["id"])
    assert r.status_code == 404
    assert no_leftovers(storage) and enqueued.jobs == []


def test_candidates_strict_bool_url_cap_and_best_dedup():
    long_url = "https://repo.example.org/" + "a" * open_access.MAX_URL_LEN
    best = loc("https://best.example.org/p.pdf")
    rec = record(
        best,
        loc(long_url),
        loc("https://second.example.org/p.pdf"),
        best=best,
    )
    urls = [x.url for x in open_access.candidates(rec)]
    assert urls == ["https://best.example.org/p.pdf", "https://second.example.org/p.pdf"]
    # Non-boolean truthy is_oa must not be treated as open access
    assert open_access.candidates({"is_oa": 1, "best_oa_location": best, "oa_locations": [best]}) == []
    assert open_access.candidates({"is_oa": "true", "best_oa_location": best, "oa_locations": [best]}) == []


async def test_trashed_paper_returns_404_without_network(login, resolver, storage, enqueued, oa_on, web):
    _, c = await login("oa-trash@example.com")
    p = await wishlist(c, resolver)
    assert (await c.delete(f"{API}/papers/{p['id']}")).status_code == 204
    assert (await fetch(c, p["id"])).status_code == 404
    assert web.seen == []


async def test_ssrf_bypass_in_locations_and_landing_page(login, resolver, storage, enqueued, oa_on, web):
    # Direct bypass URLs in Unpaywall locations
    web.routes[UNPAYWALL] = httpx.Response(
        200,
        json=record(
            loc("http://[::ffff:127.0.0.1]/a.pdf"),
            loc("http://0.0.0.0/b.pdf"),
            loc("http://localhost./c.pdf"),
        ),
    )
    _, c = await login("oa-ssrf@example.com")
    p = await wishlist(c, resolver)
    body = (await fetch(c, p["id"])).json()
    assert (body["outcome"], body["reason"], body["attempts"]) == ("failed", "blocked", 3)
    assert [u.host for u in web.seen] == ["api.unpaywall.org"]

    # Landing page citation_pdf_url pointing to metadata IP is blocked
    web.seen.clear()
    web.routes[UNPAYWALL] = httpx.Response(200, json=record(loc(None, url="https://repo.example.org/landing")))
    web.routes["https://repo.example.org/landing"] = httpx.Response(
        200,
        text='<meta name="citation_pdf_url" content="http://169.254.169.254/latest/meta-data">',
        headers={"content-type": "text/html"},
    )
    body2 = (await fetch(c, p["id"])).json()
    assert (body2["outcome"], body2["reason"], body2["attempts"]) == ("failed", "blocked", 1)
    assert [u.host for u in web.seen] == ["api.unpaywall.org", "repo.example.org"]
    assert no_leftovers(storage) and enqueued.jobs == []


async def test_lookup_unit_429_timeout_oversize_redirect_and_email_non_leakage():
    secret_email = "private-contact-secret@example.org"
    seen_hosts: list[str] = []

    for outcome in (
        httpx.Response(429, content=b"rate limited"),
        httpx.Response(502, content=b"bad gateway"),
        httpx.Response(200, headers={"content-length": str(open_access.MAX_LOOKUP_BYTES + 1)}, content=b"{}"),
        httpx.ReadTimeout("slow"),
        httpx.Response(302, headers={"location": "https://evil.example.com/steal"}),
    ):
        seen_hosts.clear()

        def _handler(req: httpx.Request, o=outcome) -> httpx.Response:
            seen_hosts.append(req.url.host)
            if isinstance(o, Exception):
                raise o
            return o

        async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as c:
            with pytest.raises(open_access.LookupFailed) as exc_info:
                await open_access.lookup(c, DOI, secret_email)
        assert secret_email not in str(exc_info.value)
        assert seen_hosts == [open_access.UNPAYWALL_HOST]


def test_candidates_malformed_entries_and_pdf_priority():
    overlong = "x" * (open_access.MAX_URL_LEN + 1)
    rec = {
        "is_oa": True,
        "best_oa_location": {"url_for_pdf": None, "url": "https://landing.example.org/item", "host_type": overlong},
        "oa_locations": [
            "not-a-dict",
            None,
            {"url_for_pdf": 123, "url": "javascript:alert(1)"},
            {"url_for_pdf": "   ", "url": "   "},
            {
                "url_for_pdf": "https://repo.example.org/paper.pdf",
                "url": "https://repo.example.org/page",
                "host_type": 42,
                "version": overlong,
                "license": "cc-by",
            },
        ],
    }
    found = open_access.candidates(rec)
    assert [x.url for x in found] == ["https://repo.example.org/paper.pdf", "https://landing.example.org/item"]
    assert (found[0].host_type, found[0].version, found[0].license) == (None, None, "cc-by")
    assert found[1].host_type is None


async def test_download_first_empty_locations(tmp_path):
    with pytest.raises(open_access.FetchFailed) as exc_info:
        await open_access.download_first(safe_client, [], root=tmp_path, max_bytes=1024)
    assert (exc_info.value.reason, exc_info.value.attempts) == ("download_failed", 0)
