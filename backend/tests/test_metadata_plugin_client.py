"""Metadata plugin client: settings, query, one call, classification and matching (specs/plugin-stage2-metadata.md S2).

No database: every plugin is an ``httpx.MockTransport``.
"""

from __future__ import annotations

import asyncio
import json
import logging

import httpx
import pytest
from pydantic import ValidationError

from app.core.config import Settings, get_settings
from app.schemas.metadata_plugin import MetadataPluginResult
from app.services.metadata_plugins import client as pc
from app.services.metadata_plugins.client import (
    PaperFacts,
    PluginQuery,
    build_query,
    call_plugin,
    configured_plugins,
    default_client_factory,
    matches,
)
from app.services.metadata_plugins.config import MAX_PLUGINS, MetadataPlugin, parse_metadata_plugins

SENTINEL = "plain-sentinel-value"
TITLE = "Scalable Routing in Example Datacenter Fabrics"
DOI = "10.1145/3651890"
PLUGIN = MetadataPlugin(name="labdb", base_url="http://plugin.example:8080/plain-path-segment")


def _settings(**over: str) -> Settings:
    base = {
        "database_url": "postgresql+asyncpg://u:p@h/d",
        "redis_url": "redis://h:6379/0",
        "jwt_secret": "s" * 40,
    }
    return Settings(**{**base, **over})


def record(**fields):
    return {"title": TITLE, **fields}


def reply(*items, status: int = 200, **kw) -> httpx.Response:
    return httpx.Response(status, json={"results": list(items)}, **kw)


class Recorder:
    """A plugin: records every request and answers with ``respond(request)``."""

    def __init__(self, respond):
        self.respond = respond
        self.requests: list[httpx.Request] = []

    async def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        out = self.respond(request)
        if asyncio.iscoroutine(out):
            out = await out
        return out

    def factory(self, *, follow_redirects: bool = False):
        def make() -> httpx.AsyncClient:
            return httpx.AsyncClient(
                transport=httpx.MockTransport(self.handler), trust_env=False, follow_redirects=follow_redirects
            )

        return make


async def run(respond, paper=None, query=None, **kw):
    paper = paper or PaperFacts(title=TITLE, doi=DOI, year=2024)
    query = query or build_query(paper)
    rec = Recorder(respond)
    call = await call_plugin(PLUGIN, query, paper, client_factory=rec.factory(**kw))
    return call, rec


# ------------------------------------------------------------------ METADATA_PLUGINS


def test_empty_setting_means_no_plugins():
    assert parse_metadata_plugins("") == ()
    assert parse_metadata_plugins(" , ") == ()
    assert _settings().metadata_plugin_list == ()


def test_setting_keeps_order_and_normalizes_the_base_url():
    s = _settings(metadata_plugins="labdb=http://biblioflow-plugin-labdb:8080/, dblp=https://10.20.0.5/api/")
    plugins = s.metadata_plugin_list
    assert [p.name for p in plugins] == ["labdb", "dblp"]
    assert plugins[0].resolve_url == "http://biblioflow-plugin-labdb:8080/resolve"
    assert plugins[1].resolve_url == "https://10.20.0.5/api/resolve"


def test_setting_is_not_shown_in_reprs():
    s = _settings(metadata_plugins="labdb=http://plugin.example/plain-path-segment")
    assert "plain-path-segment" not in repr(s)
    assert "plain-path-segment" not in repr(s.metadata_plugin_list)


def test_setting_from_the_environment(monkeypatch):
    monkeypatch.setenv("METADATA_PLUGINS", "labdb=http://plugin.example:8080")
    get_settings.cache_clear()
    try:
        assert [p.name for p in configured_plugins()] == ["labdb"]
    finally:
        monkeypatch.delenv("METADATA_PLUGINS")
        get_settings.cache_clear()
    assert configured_plugins() == ()


@pytest.mark.parametrize(
    "raw",
    [
        "labdb=http://user:plain-path-segment@plugin.example.com",  # userinfo
        "labdb=http://169.254.169.254/plain-path-segment",  # link-local (metadata service)
        "labdb=http://[fe80::1]/plain-path-segment",
        "labdb=http://127.0.0.1:8080/plain-path-segment",  # loopback
        "labdb=http://[::1]/plain-path-segment",
        "labdb=http://[::ffff:127.0.0.1]/plain-path-segment",
        "labdb=http://0.0.0.0/plain-path-segment",  # unspecified
        "labdb=ftp://plugin.example/plain-path-segment",
        "labdb=plugin.example/plain-path-segment",
        "labdb=http:///plain-path-segment",
        "labdb=http://plugin.example/plain-path-segment?token=x",
        "labdb=http://plugin.example/plain-path-segment#x",
        "labdb=",
        "labdb http://plugin.example/plain-path-segment",
        "Labdb=http://plugin.example/plain-path-segment",  # name: lowercase only
        "1lab=http://plugin.example/plain-path-segment",
        "lab_db=http://plugin.example/plain-path-segment",
        "a" * 33 + "=http://plugin.example/plain-path-segment",
        "labdb=http://a.example/plain-path-segment,labdb=http://b.example/",  # same name twice
        ",".join(f"p{i}=http://p{i}.example/plain-path-segment" for i in range(MAX_PLUGINS + 1)),
    ],
)
def test_bad_setting_stops_startup_without_echoing_it(raw):
    with pytest.raises(ValidationError) as err:
        _settings(metadata_plugins=raw)
    assert "plain-path-segment" not in str(err.value)
    assert "METADATA_PLUGINS" in str(err.value) or "metadata_plugins" in str(err.value)


@pytest.mark.parametrize(
    "raw",
    [
        "labdb=http://plain-path-segment@plugin.example.com/x",  # user name only
        "labdb=http://:plain-path-segment@plugin.example.com/x",  # password only
        # The resolver reads these as loopback / link-local / unspecified addresses without DNS.
        "labdb=http://127.1/plain-path-segment",
        "labdb=http://2130706433/plain-path-segment",
        "labdb=http://0x7f.0.0.1/plain-path-segment",
        "labdb=http://0X7F000001/plain-path-segment",
        "labdb=http://0177.0.0.1/plain-path-segment",
        "labdb=http://127.0.0.1./plain-path-segment",
        "labdb=http://2852039166/plain-path-segment",  # 169.254.169.254
        "labdb=http://169.254.43518/plain-path-segment",
        "labdb=http://0/plain-path-segment",
        "labdb=http://999.0.0.1/plain-path-segment",  # numeric but not an address
        # Encoded control characters in the path: httpx cannot rebuild the URL.
        "labdb=http://plugin.example/plain-path-segment%00",
        "labdb=http://plugin.example/plain-path-segment%0a",
        "labdb=http://plugin.example/plain-path-segment%7f",
        "labdb=http://plugin.example:99999/plain-path-segment",
        "labdb=http://plugin.example:0/plain-path-segment",
    ],
)
def test_more_bad_settings_stop_startup_without_echoing_them(raw):
    with pytest.raises(ValidationError) as err:
        _settings(metadata_plugins=raw)
    text = str(err.value)
    assert "plain-path-segment" not in text
    assert "METADATA_PLUGINS entry 1 (labdb)" in text


def test_setting_error_names_the_entry_by_position_only():
    raw = "labdb=http://a.example/x, dblp=http://169.254.169.254/plain-path-segment"
    with pytest.raises(ValueError) as err:
        parse_metadata_plugins(raw)
    assert str(err.value) == (
        "METADATA_PLUGINS entry 2 (dblp): loopback, link-local and unspecified addresses are not allowed"
    )
    with pytest.raises(ValueError) as err:
        parse_metadata_plugins("labdb=http://a.example/plain-path-segment,labdb=http://b.example/plain-path-segment")
    assert str(err.value) == "METADATA_PLUGINS entry 2: the name 'labdb' is used twice"
    with pytest.raises(ValueError) as err:
        parse_metadata_plugins(",".join(["labdb=http://a.example/plain-path-segment"] * (MAX_PLUGINS + 1)))
    assert str(err.value) == f"METADATA_PLUGINS lists {MAX_PLUGINS + 1} plugins; at most {MAX_PLUGINS} are allowed"


def test_empty_entries_do_not_count_towards_the_limit():
    raw = ",, ".join(f"p{i}=http://p{i}.example" for i in range(MAX_PLUGINS)) + ", ,"
    assert [p.name for p in parse_metadata_plugins(raw)] == [f"p{i}" for i in range(MAX_PLUGINS)]


@pytest.mark.parametrize(
    "host",
    ["10.1", "167772161", "0xa.0.0.1", "192.168.1.10", "1lab.example", "dead.beef.example", "biblioflow-plugin-labdb"],
)
def test_private_numeric_addresses_and_digit_led_hostnames_are_allowed(host):
    (plugin,) = parse_metadata_plugins(f"labdb=http://{host}:8080/api")
    assert plugin.resolve_url == f"http://{host}:8080/api/resolve"


def test_four_plugins_and_private_addresses_are_allowed():
    raw = ",".join(f"p{i}=http://10.0.0.{i + 1}:8080" for i in range(MAX_PLUGINS))
    assert len(parse_metadata_plugins(raw)) == MAX_PLUGINS


def test_other_setting_errors_do_not_echo_values():
    with pytest.raises(ValidationError) as err:
        _settings(jwt_secret=SENTINEL)
    assert SENTINEL not in str(err.value)


# ------------------------------------------------------------------ query (2.1)


def test_query_prefers_doi_then_arxiv_then_title():
    assert build_query(PaperFacts(title=TITLE, doi="https://doi.org/10.1145/3651890", arxiv_id="2405.12345")) == (
        PluginQuery("10.1145/3651890", "doi")
    )
    assert build_query(PaperFacts(title=TITLE, arxiv_id="2405.12345v3")) == PluginQuery("2405.12345", "arxiv")
    assert build_query(PaperFacts(title=TITLE)) == PluginQuery(TITLE, "title")


def test_query_title_must_be_specific_and_is_cut():
    assert build_query(PaperFacts(title="On BGP")) is None
    assert build_query(PaperFacts(title="An AI of the web")) is None  # fewer than 4 words of 3+ characters
    long = "Scalable routing " * 40
    q = build_query(PaperFacts(title=long))
    assert q is not None and q.kind == "title" and len(q.query) <= 300
    assert build_query(PaperFacts(title="", doi="  ", arxiv_id="")) is None


def test_query_repr_hides_the_title():
    assert TITLE not in repr(PluginQuery(TITLE, "title"))


# ------------------------------------------------------------------ the request (2.2, 5.3)

EXPECTED_HEADERS = {
    "host",
    "accept",
    "accept-encoding",
    "connection",
    "user-agent",
    "content-type",
    "content-length",
    "x-biblioflow-request-id",
}


async def test_request_body_and_headers_are_fixed():
    call, rec = await run(lambda r: reply(record(doi=DOI)))
    assert call.outcome == "found"
    (req,) = rec.requests
    assert req.method == "POST"
    assert str(req.url) == "http://plugin.example:8080/plain-path-segment/resolve"
    assert json.loads(req.content) == {"version": "1", "query": DOI, "kind": "doi", "limit": 1}
    assert set(req.headers.keys()) == EXPECTED_HEADERS
    assert req.headers["user-agent"].startswith("BiblioFlow-Plugin/")
    assert req.headers["content-type"] == "application/json"
    for absent in ("authorization", "cookie", "from", "x-biblioflow-signature"):
        assert absent not in req.headers
    assert "mailto" not in req.headers["user-agent"].lower()


async def test_request_id_is_random_per_call():
    paper = PaperFacts(title=TITLE, doi=DOI)
    rec = Recorder(lambda r: reply())
    for _ in range(2):
        await call_plugin(PLUGIN, build_query(paper), paper, client_factory=rec.factory(), paper_id="p-1")
    ids = [r.headers["x-biblioflow-request-id"] for r in rec.requests]
    assert ids[0] != ids[1] and "p-1" not in ids


async def test_settings_and_environment_values_never_reach_the_plugin(monkeypatch):
    for name in (
        "CROSSREF_MAILTO",
        "UNPAYWALL_EMAIL",
        "SEMANTIC_SCHOLAR_API_KEY",
        "LLM_API_KEY",
        "EMBEDDING_API_KEY",
        "WEBHOOK_ALLOWED_PRIVATE_HOSTS",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
    ):
        monkeypatch.setenv(name, SENTINEL if "PROXY" not in name else f"http://{SENTINEL}:3128")
    monkeypatch.setenv("METADATA_PLUGINS", "labdb=http://plugin.example:8080")
    get_settings.cache_clear()
    try:
        (plugin,) = configured_plugins()
        assert get_settings().crossref_mailto == SENTINEL
        paper = PaperFacts(title=TITLE, doi=DOI)
        rec = Recorder(lambda r: reply(record(doi=DOI)))
        call = await call_plugin(plugin, build_query(paper), paper, client_factory=rec.factory())
    finally:
        get_settings.cache_clear()
    assert call.outcome == "found"
    (req,) = rec.requests
    seen = str(req.url) + req.content.decode() + "".join(f"{k}:{v}" for k, v in req.headers.items())
    assert SENTINEL not in seen


def test_default_client_ignores_proxy_environment_and_redirects(monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", f"http://{SENTINEL}:3128")
    c = default_client_factory()
    assert c.trust_env is False
    assert c.follow_redirects is False
    assert c.timeout.connect == 2.0 and c.timeout.read == 5.0


# ------------------------------------------------------------------ classification (2.3)


async def test_found():
    call, _ = await run(lambda r: reply(record(doi=DOI, venue="Example Conf", bibtex="@x{y}", source="z", extra=1)))
    assert call.outcome == "found" and call.status_code == 200 and not call.transient
    assert call.result is not None and call.result.venue == "Example Conf"


async def test_empty_results_is_not_found():
    call, _ = await run(lambda r: reply())
    assert call.outcome == "not_found" and call.result is None and not call.transient


async def test_only_first_result_is_used():
    call, _ = await run(lambda r: reply(record(doi="10.1000/other"), record(doi=DOI)))
    assert call.outcome == "mismatch"


@pytest.mark.parametrize("status", [500, 502, 503, 504, 408, 425, 429])
async def test_retryable_statuses_are_transient(status):
    call, _ = await run(lambda r: httpx.Response(status, json={"results": []}))
    assert call.outcome == "transient" and call.transient and call.status_code == status


@pytest.mark.parametrize("status", [400, 401, 403, 404, 405, 422, 201, 204])
async def test_other_statuses_are_http_errors(status):
    call, _ = await run(lambda r: httpx.Response(status, json={"results": []}))
    assert call.outcome == "http_error" and not call.transient and call.status_code == status


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
async def test_redirects_are_not_followed(status):
    def respond(request):
        if request.url.path.endswith("/resolve"):
            return httpx.Response(status, headers={"location": "http://elsewhere.example/resolve-elsewhere"})
        return reply(record(doi=DOI))

    call, rec = await run(respond, follow_redirects=True)  # even with a client that would follow them
    assert call.outcome == "http_error" and call.status_code == status
    assert len(rec.requests) == 1


async def test_connection_failure_is_transient():
    def respond(request):
        raise httpx.ConnectError("connection refused", request=request)

    call, _ = await run(respond)
    assert call.outcome == "transient" and call.status_code is None


async def test_timeout_from_httpx_is_transient():
    def respond(request):
        raise httpx.ReadTimeout("timed out", request=request)

    call, _ = await run(respond)
    assert call.outcome == "transient"


async def test_slow_plugin_is_cut_at_the_deadline(monkeypatch):
    monkeypatch.setattr(pc, "CALL_DEADLINE", 0.2)

    async def respond(request):
        await asyncio.sleep(5)
        return reply(record(doi=DOI))

    loop = asyncio.get_running_loop()
    started = loop.time()
    call, _ = await run(respond)
    assert call.outcome == "transient"
    assert loop.time() - started < 2


class Trickle(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield b'{"results": ['
        for _ in range(1000):
            await asyncio.sleep(0.02)
            yield b" "


async def test_trickling_response_is_cut_at_the_deadline(monkeypatch):
    monkeypatch.setattr(pc, "CALL_DEADLINE", 0.3)
    loop = asyncio.get_running_loop()
    started = loop.time()
    call, _ = await run(lambda r: httpx.Response(200, headers={"content-type": "application/json"}, stream=Trickle()))
    assert call.outcome == "transient" and call.status_code is None
    assert loop.time() - started < 2


def test_default_deadline_is_eight_seconds():
    assert pc.CALL_DEADLINE == 8.0


class Raw(httpx.AsyncByteStream):
    def __init__(self, data: bytes):
        self.data = data

    async def __aiter__(self):
        yield self.data


def raw(data: bytes, **headers: str) -> httpx.Response:
    return httpx.Response(200, headers=headers, stream=Raw(data))


@pytest.mark.parametrize(
    ("data", "headers"),
    [
        (b"not json", {"content-type": "application/json"}),
        (b"<html></html>", {"content-type": "text/html"}),
        (json.dumps({"results": []}).encode(), {"content-type": "text/plain"}),
        (json.dumps({"results": []}).encode(), {}),
        (b"", {"content-type": "application/json"}),
        (b"\xff\xfe", {"content-type": "application/json"}),
        (b"[" * 100_000, {"content-type": "application/json"}),
        (b"not gzip", {"content-type": "application/json", "content-encoding": "gzip"}),
    ],
    ids=["not-json", "html", "text-plain", "no-content-type", "empty", "bad-utf8", "deep", "bad-gzip"],
)
async def test_non_json_is_invalid(data, headers):
    call, _ = await run(lambda r: raw(data, **headers))
    assert call.outcome == "invalid" and not call.transient


@pytest.mark.parametrize(
    "body",
    [
        {},  # results is required
        {"results": "nope"},
        {"results": [{"doi": DOI}]},  # title is required
        {"results": [record(title="")]},
        {"results": [record(title="x" * 1001)]},
        {"results": [record(year=0)]},
        {"results": [record(year=10000)]},
        {"results": [record(venue="a\x00b")]},
        {"results": [record(abstract="a\x07b")]},
        {"results": [record(authors=[{"family": ""}])]},
        {"results": [record(doi="not-a-doi")]},
        {"results": [record(arxiv_id="not-an-arxiv-id")]},
    ],
)
async def test_schema_violations_are_invalid(body):
    call, _ = await run(lambda r: httpx.Response(200, json=body))
    assert call.outcome == "invalid" and call.result is None


async def test_json_with_charset_and_suffix_is_accepted():
    ok = json.dumps({"results": [record(doi=DOI)]}).encode()
    for ct in ("application/json; charset=utf-8", "application/vnd.example+json"):
        call, _ = await run(lambda r, ct=ct: httpx.Response(200, content=ok, headers={"content-type": ct}))
        assert call.outcome == "found"


async def test_huge_response_is_invalid():
    big = json.dumps({"results": [record(doi=DOI, abstract="a" * 40_000)] * 8}).encode()
    assert len(big) > pc.MAX_RESPONSE_BYTES
    call, _ = await run(lambda r: httpx.Response(200, content=big, headers={"content-type": "application/json"}))
    assert call.outcome == "invalid"


class Endless(httpx.AsyncByteStream):
    def __init__(self):
        self.sent = 0

    async def __aiter__(self):
        yield b'{"results": [], "pad": "'
        while True:
            self.sent += 64 * 1024
            yield b"a" * (64 * 1024)


async def test_huge_streamed_response_is_cut_without_reading_it_all():
    stream = Endless()
    call, _ = await run(lambda r: httpx.Response(200, headers={"content-type": "application/json"}, stream=stream))
    assert call.outcome == "invalid"
    assert stream.sent <= pc.MAX_RESPONSE_BYTES + 64 * 1024


async def test_declared_length_over_the_cap_is_invalid():
    stream = Endless()
    headers = {"content-type": "application/json", "content-length": str(10 * 1024 * 1024)}
    call, _ = await run(lambda r: httpx.Response(200, headers=headers, stream=stream))
    assert call.outcome == "invalid" and stream.sent == 0


async def test_unexpected_error_does_not_escape(monkeypatch):
    def broken():
        raise RuntimeError("plain-sentinel-value")

    paper = PaperFacts(title=TITLE, doi=DOI)
    call = await call_plugin(PLUGIN, build_query(paper), paper, client_factory=broken)
    assert call.outcome == "transient"


# ------------------------------------------------------------------ matching (2.4)


async def test_doi_mismatch():
    call, _ = await run(lambda r: reply(record(doi="10.1000/other")))
    assert call.outcome == "mismatch" and call.result is None and not call.transient


async def test_doi_query_needs_a_doi_in_the_result():
    call, _ = await run(lambda r: reply(record()))
    assert call.outcome == "mismatch"


async def test_doi_is_compared_normalized():
    call, _ = await run(lambda r: reply(record(doi="https://doi.org/10.1145/3651890")))
    assert call.outcome == "found" and call.result.doi == DOI
    paper = PaperFacts(title=TITLE, doi="https://doi.org/10.1145/3651890")
    call, rec = await run(lambda r: reply(record(doi=DOI)), paper=paper)
    assert call.outcome == "found" and json.loads(rec.requests[0].content)["query"] == DOI


async def test_arxiv_match_and_mismatch():
    paper = PaperFacts(title=TITLE, arxiv_id="2405.12345")
    call, _ = await run(lambda r: reply(record(arxiv_id="2405.12345v2")), paper=paper)
    assert call.outcome == "found" and call.result.arxiv_id == "2405.12345"
    call, _ = await run(lambda r: reply(record(arxiv_id="2405.99999")), paper=paper)
    assert call.outcome == "mismatch"
    call, _ = await run(lambda r: reply(record()), paper=paper)
    assert call.outcome == "mismatch"


async def test_arxiv_query_with_conflicting_doi_is_mismatch():
    paper = PaperFacts(title=TITLE, arxiv_id="2405.12345", doi=None)
    q = PluginQuery("2405.12345", "arxiv")
    paper_with_doi = PaperFacts(title=TITLE, arxiv_id="2405.12345", doi=DOI)
    call, _ = await run(lambda r: reply(record(arxiv_id="2405.12345", doi="10.1000/other")), paper=paper_with_doi, query=q)
    assert call.outcome == "mismatch"
    call, _ = await run(lambda r: reply(record(arxiv_id="2405.12345", doi="10.1000/other")), paper=paper, query=q)
    assert call.outcome == "found"


async def test_title_match_and_mismatch():
    paper = PaperFacts(title=TITLE, year=2024)
    call, rec = await run(lambda r: reply(record(title=TITLE.upper() + ".", year=2024)), paper=paper)
    assert json.loads(rec.requests[0].content)["kind"] == "title"
    assert call.outcome == "found"
    call, _ = await run(lambda r: reply(record(title="A Completely Different Paper About Something Else")), paper=paper)
    assert call.outcome == "mismatch"


@pytest.mark.parametrize(("year", "outcome"), [(2023, "found"), (2025, "found"), (2022, "mismatch"), (2026, "mismatch"), (None, "found")])
async def test_title_year_gap(year, outcome):
    paper = PaperFacts(title=TITLE, year=2024)
    call, _ = await run(lambda r: reply(record(year=year)), paper=paper)
    assert call.outcome == outcome


async def test_title_query_without_paper_year_accepts_any_year():
    paper = PaperFacts(title=TITLE)
    call, _ = await run(lambda r: reply(record(year=1990)), paper=paper)
    assert call.outcome == "found"


async def test_title_query_rejects_conflicting_identifier():
    # The paper has a DOI the plugin was not asked about (e.g. too long to send) — it still must not contradict.
    paper = PaperFacts(title=TITLE, doi=DOI)
    q = PluginQuery(TITLE, "title")
    call, _ = await run(lambda r: reply(record(doi="10.1000/other")), paper=paper, query=q)
    assert call.outcome == "mismatch"


def test_matches_directly():
    paper = PaperFacts(title=TITLE, doi=DOI)
    r = MetadataPluginResult(title="Different", doi=DOI)
    assert matches(r, PluginQuery(DOI, "doi"), paper)  # a DOI answer is not checked against the title


# ------------------------------------------------------------------ logs (5.3)


def _capture_all(caplog):
    # Other tests (or the app's logging setup) may raise the httpx loggers' level: lower it so a leak would show.
    for name in (None, "httpx", "httpcore", "biblioflow.metadata_plugins"):
        caplog.set_level(logging.DEBUG, logger=name)


async def test_logs_do_not_show_the_query_or_the_url_path(caplog):
    _capture_all(caplog)
    paper = PaperFacts(title=TITLE)
    rec = Recorder(lambda r: reply(record()))
    call = await call_plugin(PLUGIN, build_query(paper), paper, client_factory=rec.factory(), paper_id="paper-1")
    assert call.outcome == "found"
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert TITLE not in text
    assert "plain-path-segment" not in text
    assert not [r for r in caplog.records if r.name.startswith(("httpx", "httpcore"))]
    ours = [r.getMessage() for r in caplog.records if r.name == "biblioflow.metadata_plugins"]
    assert ours and "labdb" in ours[0] and "found" in ours[0] and "paper-1" in ours[0]


async def test_logs_on_failure_do_not_show_the_url_path(caplog):
    _capture_all(caplog)

    def respond(request):
        raise httpx.ConnectError(f"cannot reach {request.url}", request=request)

    await run(respond)
    assert "plain-path-segment" not in caplog.text
    assert DOI not in caplog.text


async def test_httpx_logs_outside_a_plugin_call_are_untouched(caplog):
    _capture_all(caplog)
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(204))) as c:
        await c.get("http://other.example/visible-path")
    assert "visible-path" in caplog.text
