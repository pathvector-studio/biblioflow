"""Explicit retraction / correction check via Crossref (specs/retraction-warning.md). All HTTP is mocked."""

import httpx
import pytest

from app.api.v1 import retraction as retraction_api
from app.core.config import get_settings
from app.core.net import safe_client
from app.services import retraction
from tests.helpers import join_workspace, make_meta

API = "/api/v1"
DOI = "10.1145/3651890"
CROSSREF_URL = f"https://api.crossref.org/works/{DOI}"


@pytest.fixture
def crossref(monkeypatch):
    """Route every Crossref request through ``crossref.routes``: url-without-query -> Response | Exception."""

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


def work_response(message: dict) -> httpx.Response:
    return httpx.Response(200, json={"status": "ok", "message-type": "work", "message": message})


async def create_doi_paper(c, resolver, doi=DOI, **kw):
    resolver.add(make_meta(doi, **kw))
    r = await c.post(f"{API}/papers/metadata-only", json={"identifier": doi})
    assert r.status_code == 201, r.text
    return r.json()


# ------------------------------------------------------------------ parser unit tests
def test_parse_updated_by_retraction_watch_and_publisher():
    status, notices = retraction.parse_crossref_message(
        {
            "DOI": DOI,
            "updated-by": [
                {
                    "DOI": "10.1145/retraction.1",
                    "type": "retraction",
                    "label": "Retraction",
                    "source": "retraction-watch",
                    "updated": {"date-parts": [[2025, 3, 14]]},
                },
                {
                    "DOI": "10.1145/erratum.1",
                    "type": "correction",
                    "label": "Erratum",
                    "source": "publisher",
                    "updated": {"date-parts": [[2024, 6, 1]]},
                },
            ],
        }
    )
    assert status == "retracted"
    assert len(notices) == 2
    assert notices[0].kind == "retracted"
    assert notices[0].doi == "10.1145/retraction.1"
    assert notices[0].date == "2025-03-14"
    assert notices[0].source == "retraction-watch"
    assert notices[1].kind == "corrected"


def test_parse_withdrawal_and_partial_retraction():
    for raw_type, raw_label in [
        ("withdrawal", "Withdrawal"),
        ("partial_retraction", "Partial retraction"),
        ("removal", "Removal"),
    ]:
        status, notices = retraction.parse_crossref_message(
            {"updated-by": [{"DOI": "10.1/n", "type": raw_type, "label": raw_label}]}
        )
        assert status == "retracted"
        assert notices[0].kind == "retracted"


def test_parse_relation_is_retracted_by():
    status, notices = retraction.parse_crossref_message(
        {"relation": {"is-retracted-by": [{"id-type": "doi", "id": "10.1000/ret.2"}]}}
    )
    assert status == "retracted"
    assert len(notices) == 1
    assert notices[0].doi == "10.1000/ret.2"
    assert notices[0].source == "crossref-relation"


def test_parse_concern_beats_correction():
    status, notices = retraction.parse_crossref_message(
        {
            "updated-by": [
                {"DOI": "10.1/c", "type": "corrigendum", "label": "Corrigendum"},
                {"DOI": "10.1/eoc", "type": "expression_of_concern", "label": "Expression of concern"},
            ]
        }
    )
    assert status == "concern"
    assert [n.kind for n in notices] == ["concern", "corrected"]


def test_parse_update_to_only_is_not_retracted():
    """A paper that is itself a retraction notice carries update-to, not updated-by."""
    status, notices = retraction.parse_crossref_message(
        {
            "DOI": "10.1000/notice.1",
            "title": ["Retraction: Some earlier paper"],
            "update-to": [{"DOI": "10.1000/original.1", "type": "retraction", "label": "Retraction"}],
        }
    )
    assert status == "none"
    assert notices == []


def test_parse_caps_notices_and_deduplicates():
    entries = [
        {"DOI": "10.1/dup", "type": "correction", "label": "Correction"},
        {"DOI": "10.1/dup", "type": "correction", "label": "Correction"},
    ] + [{"DOI": f"10.1/c{i}", "type": "erratum", "label": "Erratum"} for i in range(15)]
    status, notices = retraction.parse_crossref_message({"updated-by": entries})
    assert status == "corrected"
    assert len(notices) == retraction.MAX_NOTICES


# ------------------------------------------------------------------ API tests
async def test_no_automatic_check_on_create_and_explicit_check_flow(login, resolver, crossref, monkeypatch):
    _, c = await login("a@example.com")
    monkeypatch.setattr(get_settings(), "crossref_mailto", "lab@example.org")
    p = await create_doi_paper(c, resolver)
    assert p["retraction_status"] is None
    assert p["retraction_dismissed"] is False
    assert p["retraction_checked_at"] is None
    assert p["retraction_notices"] == []
    assert crossref.seen == []  # never queries Crossref automatically

    crossref.routes[CROSSREF_URL] = work_response(
        {
            "DOI": DOI,
            "updated-by": [
                {
                    "DOI": "10.1145/retraction.99",
                    "type": "retraction",
                    "label": "Retraction",
                    "source": "retraction-watch",
                    "updated": {"date-parts": [[2025, 1, 20]]},
                }
            ],
        }
    )

    r = await c.post(f"{API}/papers/{p['id']}/retraction-check")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["outcome"] == "checked"
    assert body["status"] == "retracted"
    assert body["checked_at"] is not None
    assert len(body["notices"]) == 1
    assert body["notices"][0]["doi"] == "10.1145/retraction.99"
    assert body["paper"]["retraction_status"] == "retracted"
    assert body["paper"]["retraction_dismissed"] is False
    assert len(crossref.seen) == 1
    assert crossref.seen[0].params.get("mailto") == "lab@example.org"

    # Reflected in list and detail endpoints
    light = (await c.get(f"{API}/papers/light")).json()
    assert light[0]["retraction_status"] == "retracted"
    assert light[0]["retraction_dismissed"] is False

    detail = (await c.get(f"{API}/papers/{p['id']}")).json()
    assert detail["retraction_status"] == "retracted"
    assert len(detail["retraction_notices"]) == 1


async def test_check_clean_not_found_and_failed_leave_existing_state(login, resolver, crossref):
    _, c = await login("a@example.com")
    p = await create_doi_paper(c, resolver)

    # Clean paper
    crossref.routes[CROSSREF_URL] = work_response({"DOI": DOI, "title": ["Clean Paper"]})
    r = await c.post(f"{API}/papers/{p['id']}/retraction-check")
    assert r.status_code == 200
    assert r.json()["outcome"] == "checked"
    assert r.json()["status"] == "none"

    # 404 -> not_found, existing status ("none") preserved
    crossref.routes.pop(CROSSREF_URL)
    r = await c.post(f"{API}/papers/{p['id']}/retraction-check")
    assert r.status_code == 200
    assert r.json()["outcome"] == "not_found"
    assert r.json()["reason"] == "unknown_doi"
    assert r.json()["paper"] is None
    assert (await c.get(f"{API}/papers/{p['id']}")).json()["retraction_status"] == "none"

    # 500 -> failed, existing status preserved
    crossref.routes[CROSSREF_URL] = httpx.Response(503, content=b"unavailable")
    r = await c.post(f"{API}/papers/{p['id']}/retraction-check")
    assert r.status_code == 200
    assert r.json()["outcome"] == "failed"
    assert r.json()["reason"] == "lookup_failed"
    assert r.json()["paper"] is None

    # Network error -> failed
    crossref.routes[CROSSREF_URL] = httpx.ConnectError("boom")
    r = await c.post(f"{API}/papers/{p['id']}/retraction-check")
    assert r.status_code == 200
    assert r.json()["outcome"] == "failed"
    assert r.json()["reason"] == "lookup_failed"


async def test_dismiss_restore_and_recheck_clears_dismiss(login, resolver, crossref):
    _, c = await login("a@example.com")
    p = await create_doi_paper(c, resolver)

    # Cannot dismiss before warning exists
    assert (await c.post(f"{API}/papers/{p['id']}/retraction-dismiss")).status_code == 409

    # Check finds a correction
    crossref.routes[CROSSREF_URL] = work_response(
        {"DOI": DOI, "updated-by": [{"DOI": "10.1145/cor.1", "type": "correction", "label": "Correction"}]}
    )
    assert (await c.post(f"{API}/papers/{p['id']}/retraction-check")).status_code == 200

    # Dismiss
    r = await c.post(f"{API}/papers/{p['id']}/retraction-dismiss")
    assert r.status_code == 200
    assert r.json()["retraction_dismissed"] is True
    assert r.json()["retraction_dismissed_at"] is not None
    assert (await c.get(f"{API}/papers/light")).json()[0]["retraction_dismissed"] is True

    # Restore (and idempotent second restore)
    r = await c.delete(f"{API}/papers/{p['id']}/retraction-dismiss")
    assert r.status_code == 200
    assert r.json()["retraction_dismissed"] is False
    assert r.json()["retraction_dismissed_at"] is None
    assert (await c.delete(f"{API}/papers/{p['id']}/retraction-dismiss")).status_code == 200

    # Dismiss again, then explicit re-check clears dismissal
    assert (await c.post(f"{API}/papers/{p['id']}/retraction-dismiss")).json()["retraction_dismissed"] is True
    r = await c.post(f"{API}/papers/{p['id']}/retraction-check")
    assert r.status_code == 200
    assert r.json()["paper"]["retraction_dismissed"] is False
    assert r.json()["paper"]["retraction_dismissed_at"] is None


async def test_validation_permissions_and_scopes(login, resolver, crossref):
    _, c_owner = await login("owner@example.com")
    _, c_viewer = await login("viewer@example.com")
    _, c_other = await login("other@example.com")

    # Paper without DOI -> 422
    no_doi = (await c_owner.post(f"{API}/papers/metadata-only", json={"title": "Manual Paper"})).json()
    assert (await c_owner.post(f"{API}/papers/{no_doi['id']}/retraction-check")).status_code == 422

    # Shared workspace with a viewer
    ws = (await c_owner.post(f"{API}/workspaces", json={"name": "Lab", "slug": "lab-ret"})).json()
    await join_workspace(c_owner, c_viewer, ws["id"], "viewer@example.com", "viewer")
    resolver.add(make_meta(DOI))
    paper = (
        await c_owner.post(f"{API}/papers/metadata-only", json={"identifier": DOI, "workspace_id": ws["id"]})
    ).json()

    # Viewer and outsider get 404
    assert (await c_viewer.post(f"{API}/papers/{paper['id']}/retraction-check")).status_code == 404
    assert (await c_viewer.post(f"{API}/papers/{paper['id']}/retraction-dismiss")).status_code == 404
    assert (await c_viewer.delete(f"{API}/papers/{paper['id']}/retraction-dismiss")).status_code == 404
    assert (await c_other.post(f"{API}/papers/{paper['id']}/retraction-check")).status_code == 404

    # Read-only PAT gets 403
    pat = (
        await c_owner.post(f"{API}/tokens", json={"name": "ro", "scopes": ["read:papers"]})
    ).json()["token"]
    headers = {"Authorization": f"Bearer {pat}"}
    # Clear cookies on a fresh request via c_other (unauthenticated to ws) isn't needed if we pass Bearer on a clean client
    # Use c_owner without cookie by clearing cookies on a temporary header check:
    c_owner.cookies.clear()
    assert (await c_owner.post(f"{API}/papers/{paper['id']}/retraction-check", headers=headers)).status_code == 403
    assert (await c_owner.post(f"{API}/papers/{paper['id']}/retraction-dismiss", headers=headers)).status_code == 403
    assert (await c_owner.delete(f"{API}/papers/{paper['id']}/retraction-dismiss", headers=headers)).status_code == 403
    assert crossref.seen == []


async def test_releases_db_connection_during_crossref_lookup(login, resolver, crossref):
    from app.db.session import get_engine

    _, c = await login("a@example.com")
    p = await create_doi_paper(c, resolver)
    crossref.routes[CROSSREF_URL] = work_response({"DOI": DOI, "title": ["Clean Paper"]})

    checked_out_during_io: list[int] = []
    orig_handler = crossref.handler

    def spy_handler(request: httpx.Request) -> httpx.Response:
        checked_out_during_io.append(get_engine().pool.checkedout())
        return orig_handler(request)

    crossref.handler = spy_handler
    r = await c.post(f"{API}/papers/{p['id']}/retraction-check")
    assert r.status_code == 200, r.text
    assert r.json()["outcome"] == "checked"
    assert checked_out_during_io == [0]


async def test_paper_trashed_during_crossref_lookup_returns_404(login, resolver, crossref, monkeypatch):
    from datetime import UTC, datetime
    import uuid
    from sqlalchemy import update
    from app.db.session import get_sessionmaker
    from app.models.paper import Paper

    _, c = await login("a@example.com")
    p = await create_doi_paper(c, resolver)
    crossref.routes[CROSSREF_URL] = work_response({"DOI": DOI, "title": ["Clean Paper"]})

    real_lookup = retraction.lookup_crossref

    async def lookup_then_trash(*args, **kwargs):
        res = await real_lookup(*args, **kwargs)
        async with get_sessionmaker()() as db:
            await db.execute(update(Paper).where(Paper.id == uuid.UUID(p["id"])).values(deleted_at=datetime.now(UTC)))
            await db.commit()
        return res

    monkeypatch.setattr(retraction, "lookup_crossref", lookup_then_trash)
    r = await c.post(f"{API}/papers/{p['id']}/retraction-check")
    assert r.status_code == 404


def test_parse_dates_unknown_types_non_doi_relation_and_stored_notices():
    status, notices = retraction.parse_crossref_message(
        {
            "updated-by": [
                "not-a-dict",
                {"DOI": "10.1/ign", "type": "new_version", "label": "New version"},
                {"DOI": "10.1/y", "type": "correction", "updated": {"date-parts": [[2025]]}},
                {"DOI": "10.1/ym", "type": "erratum", "updated": {"date-parts": [[2025, 3]]}},
                {"DOI": "10.1/dt", "type": "corrigendum", "updated": {"date-time": "2024-11-05T12:00:00Z"}},
                {"DOI": "10.1/bad", "type": "correction", "updated": {"date-parts": [[999]]}},
            ],
            "relation": {"is-retracted-by": [{"id-type": "uri", "id": "https://example.org/notice"}]},
        }
    )
    assert status == "retracted"
    assert notices[0].kind == "retracted" and notices[0].doi is None
    dates = {n.doi: n.date for n in notices if n.doi}
    assert dates == {"10.1/y": "2025", "10.1/ym": "2025-03", "10.1/dt": "2024-11-05", "10.1/bad": None}

    # parse_stored_notices tolerates malformed/None/corrupt entries
    assert retraction.parse_stored_notices(None) == []
    assert retraction.parse_stored_notices({"notices": "bad"}) == []
    parsed = retraction.parse_stored_notices(
        {"notices": ["bad", {"kind": "invalid"}, {"kind": "retracted", "doi": "10.1/ok"}]}
    )
    assert len(parsed) == 1 and parsed[0].doi == "10.1/ok"


async def test_editor_permissions_trash_dismiss_none_redirect_and_rate_limit(
    login, resolver, crossref, monkeypatch
):
    _, owner = await login("ret-owner@example.com")
    _, editor = await login("ret-editor@example.com")
    ws = (await owner.post(f"{API}/workspaces", json={"name": "Ret Lab"})).json()
    await join_workspace(owner, editor, ws["id"], "ret-editor@example.com", "editor")

    resolver.add(make_meta(DOI))
    paper = (
        await owner.post(f"{API}/papers/metadata-only", json={"identifier": DOI, "workspace_id": ws["id"]})
    ).json()
    pid = paper["id"]

    # Off-host redirect from Crossref is blocked and returns failed without following
    crossref.routes[CROSSREF_URL] = httpx.Response(302, headers={"location": "https://evil.example.com/x"})
    r_redir = await editor.post(f"{API}/papers/{pid}/retraction-check")
    assert r_redir.status_code == 200
    assert r_redir.json()["outcome"] == "failed" and r_redir.json()["reason"] == "lookup_failed"
    assert [u.host for u in crossref.seen] == [retraction.CROSSREF_HOST]

    # Editor can run check -> clean ("none"), dismiss on "none" still returns 409
    crossref.routes[CROSSREF_URL] = work_response({"DOI": DOI, "title": ["Clean"]})
    assert (await editor.post(f"{API}/papers/{pid}/retraction-check")).json()["status"] == "none"
    assert (await editor.post(f"{API}/papers/{pid}/retraction-dismiss")).status_code == 409

    # Editor can dismiss and restore when a warning exists
    crossref.routes[CROSSREF_URL] = work_response(
        {"DOI": DOI, "updated-by": [{"DOI": "10.1/ret", "type": "retraction", "label": "Retraction"}]}
    )
    assert (await editor.post(f"{API}/papers/{pid}/retraction-check")).json()["status"] == "retracted"
    assert (await editor.post(f"{API}/papers/{pid}/retraction-dismiss")).json()["retraction_dismissed"] is True
    assert (await editor.delete(f"{API}/papers/{pid}/retraction-dismiss")).json()["retraction_dismissed"] is False

    # Trashed paper returns 404 on all retraction endpoints and does not contact Crossref
    crossref.seen.clear()
    assert (await owner.delete(f"{API}/papers/{pid}")).status_code == 204
    assert (await editor.post(f"{API}/papers/{pid}/retraction-check")).status_code == 404
    assert (await editor.post(f"{API}/papers/{pid}/retraction-dismiss")).status_code == 404
    assert (await editor.delete(f"{API}/papers/{pid}/retraction-dismiss")).status_code == 404
    assert crossref.seen == []

    # Rate limit returns 429
    assert (await owner.post(f"{API}/papers/{pid}/restore")).status_code == 200
    monkeypatch.setattr(retraction_api, "USER_RATE_LIMIT", 1)
    assert (await owner.post(f"{API}/papers/{pid}/retraction-check")).status_code == 200
    assert (await owner.post(f"{API}/papers/{pid}/retraction-check")).status_code == 429


async def test_lookup_crossref_unit_429_timeout_oversize_malformed_and_mailto():
    assert retraction.crossref_work_url("10.1000/a b?c#d") == "https://api.crossref.org/works/10.1000/a%20b%3Fc%23d"

    seen: list[httpx.Request] = []

    def ok(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return work_response({"DOI": DOI})

    async with httpx.AsyncClient(transport=httpx.MockTransport(ok)) as c:
        await retraction.lookup_crossref(c, DOI, mailto="   ")
        await retraction.lookup_crossref(c, DOI, mailto="  lab@example.org  ")
    assert "mailto" not in seen[0].url.params
    assert seen[1].url.params["mailto"] == "lab@example.org"

    secret_mailto = "secret-mailto@example.org"
    for outcome in (
        httpx.Response(429, content=b"too many requests"),
        httpx.Response(502, content=b"bad gateway"),
        httpx.Response(200, content=b"not json"),
        httpx.Response(200, json=["not-a-dict"]),
        httpx.Response(200, json={"message": "not-a-dict"}),
        httpx.Response(200, headers={"content-length": str(retraction.MAX_LOOKUP_BYTES + 1)}, content=b"{}"),
        httpx.ReadTimeout("slow"),
        httpx.Response(302, headers={"location": "https://evil.example.com/x"}),
    ):
        hosts: list[str] = []

        def _h(req: httpx.Request, o=outcome) -> httpx.Response:
            hosts.append(req.url.host)
            if isinstance(o, Exception):
                raise o
            return o

        async with httpx.AsyncClient(transport=httpx.MockTransport(_h)) as c:
            with pytest.raises(retraction.LookupFailed) as exc_info:
                await retraction.lookup_crossref(c, DOI, mailto=secret_mailto)
        assert secret_mailto not in str(exc_info.value)
        assert hosts == [retraction.CROSSREF_HOST]


def test_parse_crossref_message_malformed_shapes_truncation_and_case_dedup():
    assert retraction.parse_crossref_message({"updated-by": "bad", "relation": "bad"}) == ("none", [])
    assert retraction.parse_crossref_message({"relation": {"is-retracted-by": ["bad", 123]}}) == ("none", [])

    long_label = "Retraction " + ("x" * 300)
    status, notices = retraction.parse_crossref_message(
        {
            "updated-by": [
                {
                    "DOI": "10.1/DUP",
                    "type": "Retraction",
                    "label": f"  {long_label}\n\tmore  ",
                    "updated": {"date-parts": [[3001]], "date-time": "2025-07-08T00:00:00Z"},
                },
                {
                    "DOI": "10.1/dup",
                    "type": "retraction",
                    "label": "Retraction duplicate different case",
                },
            ]
        }
    )
    assert status == "retracted"
    assert len(notices) == 1
    assert len(notices[0].label or "") == retraction.MAX_FIELD_LEN
    assert "\n" not in (notices[0].label or "")
    assert notices[0].date == "2025-07-08"
