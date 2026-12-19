"""The CI test plugin (``.github/plugin-stub/stub.py``) answers the stage 2 protocol (specs/plugin-stage2-metadata.md
2.2-2.4) when the real client calls it over a real socket.

The compose job only checks the stub through the whole stack with a title query (found). Here its request handler is
served on 127.0.0.1 (a thread in this process, an ephemeral port; the stub's own ``__main__`` binds 0.0.0.0:8080 and is
not used) and called with ``call_plugin`` and the protocol models, so a stub that drifts from the protocol fails here
rather than as "nothing filled" in the compose job:
- found (title query) and not_found (DOI and arXiv queries, which the stub answers with an empty ``results``), each
  reply validating against ``MetadataPluginResponse``;
- requests that break the protocol (credentials, unknown / missing keys, another version, not JSON, no body, another
  path) get 400 / 404, which the client classifies as ``http_error``.
Nothing leaves the machine. No database. Not an official plugin (Q5 is open).
"""

from __future__ import annotations

import importlib.util
import json
import threading
from collections.abc import Iterator
from http.server import ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest

from app.schemas.metadata_plugin import MetadataPluginRequest, MetadataPluginResponse
from app.services.metadata_plugins.client import PaperFacts, build_query, call_plugin
from app.services.metadata_plugins.config import MetadataPlugin

ROOT = Path(__file__).resolve().parents[2]
STUB = ROOT / ".github" / "plugin-stub" / "stub.py"
if not STUB.exists():  # the docker test run mounts only backend/; CI runs from the checkout
    pytest.skip(".github/plugin-stub/stub.py is not in this checkout", allow_module_level=True)

_spec = importlib.util.spec_from_file_location("plugin_stub", STUB)
assert _spec and _spec.loader
stub = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(stub)

TITLE = "Scalable Routing Experiments for Plugin Smoke Tests"  # the title in .github/plugin-stub/paper.json


@pytest.fixture
def base_url(monkeypatch) -> Iterator[str]:
    # Keep pytest output quiet; the stub's request log is not under test.
    monkeypatch.setattr(stub.Handler, "log_message", lambda *a, **k: None)
    server = ThreadingHTTPServer(("127.0.0.1", 0), stub.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[:2]
    try:
        yield f"http://{host}:{port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


async def _call(base_url: str, paper: PaperFacts):
    query = build_query(paper)
    assert query is not None
    return query, await call_plugin(MetadataPlugin(name="stub", base_url=base_url), query, paper)


def _post(base_url: str, body: bytes, headers: dict[str, str] | None = None, path: str = "/resolve") -> httpx.Response:
    with httpx.Client(trust_env=False, timeout=5) as c:
        return c.post(base_url + path, content=body, headers={"Content-Type": "application/json", **(headers or {})})


def _request(query: str, kind: str) -> dict:
    return MetadataPluginRequest(query=query, kind=kind).model_dump()


def test_healthz(base_url):
    with httpx.Client(trust_env=False, timeout=5) as c:
        r = c.get(base_url + "/healthz")
    assert r.status_code == 200 and r.json() == {"status": "ok"}


async def test_title_query_is_found_and_fills_only_what_the_stub_offers(base_url):
    query, result = await _call(base_url, PaperFacts(title=TITLE, year=2024))
    assert query.kind == "title"
    assert result.outcome == "found" and result.status_code == 200
    assert result.result is not None
    assert result.result.title == TITLE
    assert result.result.venue == "Proceedings of the Stub Plugin Workshop"
    assert result.result.publisher == "Stub Plugin Press"
    assert result.result.year == 2025  # one off: still a match (2.4), the worker keeps the paper's own year


@pytest.mark.parametrize(
    ("paper", "kind"),
    [
        (PaperFacts(title=TITLE, doi="10.1145/3651890"), "doi"),
        (PaperFacts(title=TITLE, arxiv_id="2405.12345"), "arxiv"),
    ],
)
async def test_identifier_queries_are_not_found(base_url, paper, kind):
    query, result = await _call(base_url, paper)
    assert query.kind == kind
    assert result.outcome == "not_found" and result.status_code == 200 and result.result is None


@pytest.mark.parametrize(("query", "kind"), [(TITLE, "title"), ("10.1145/3651890", "doi"), ("2405.12345", "arxiv")])
def test_replies_to_protocol_requests_validate_against_the_response_model(base_url, query, kind):
    r = _post(base_url, json.dumps(_request(query, kind)).encode())
    assert r.status_code == 200 and r.headers["content-type"] == "application/json"
    parsed = MetadataPluginResponse.model_validate(r.json())
    assert len(parsed.results) == (1 if kind == "title" else 0)


def test_requests_that_break_the_protocol_are_refused(base_url):
    good = _request(TITLE, "title")
    cases: list[tuple[str, bytes, dict[str, str], str, int]] = [
        ("authorization", json.dumps(good).encode(), {"Authorization": "Bearer plain-sentinel-value"}, "/resolve", 400),
        ("cookie", json.dumps(good).encode(), {"Cookie": "bf_session=plain-sentinel-value"}, "/resolve", 400),
        ("unknown key", json.dumps({**good, "workspace_id": "w"}).encode(), {}, "/resolve", 400),
        ("missing key", json.dumps({k: v for k, v in good.items() if k != "limit"}).encode(), {}, "/resolve", 400),
        ("other version", json.dumps({**good, "version": "2"}).encode(), {}, "/resolve", 400),
        ("not an object", b"[]", {}, "/resolve", 400),
        ("not json", b"{broken", {}, "/resolve", 400),
        ("empty body", b"", {}, "/resolve", 400),
        ("other path", json.dumps(good).encode(), {}, "/lookup", 404),
    ]
    for name, body, headers, path, status in cases:
        r = _post(base_url, body, headers, path)
        assert r.status_code == status, name
        assert "results" not in r.json(), name


async def test_client_classifies_a_refused_request_as_http_error(base_url):
    # A plugin base URL whose /resolve does not exist (another path on the stub) -> 404 -> http_error, not retried.
    paper = PaperFacts(title=TITLE)
    query = build_query(paper)
    assert query is not None
    result = await call_plugin(MetadataPlugin(name="stub", base_url=base_url + "/elsewhere"), query, paper)
    assert result.outcome == "http_error" and result.status_code == 404 and not result.transient
