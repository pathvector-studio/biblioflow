from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from app.models.paper import IdentifierType
from app.schemas.metadata import UpstreamError
from app.services.metadata.arxiv import ArxivClient
from app.services.metadata.crossref import CrossrefClient
from app.services.metadata.resolver import DefaultResolver
from app.services.metadata.semantic_scholar import SemanticScholarClient

FIX = Path(__file__).parent / "fixtures"


def fx(name: str) -> bytes:
    return (FIX / name).read_bytes()


def client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


class FakeRedis:
    def __init__(self) -> None:
        self.store: dict[str, str] = {}

    async def get(self, k):
        return self.store.get(k)

    async def set(self, k, v, ex=None):
        self.store[k] = v


class BrokenRedis:
    async def get(self, k):
        raise ConnectionError

    async def set(self, k, v, ex=None):
        raise ConnectionError


def router(calls: list[httpx.Request] | None = None):
    def handler(req: httpx.Request) -> httpx.Response:
        if calls is not None:
            calls.append(req)
        host, path = req.url.host, req.url.path
        if host == "export.arxiv.org":
            if req.url.params["id_list"] == "1234.5678":
                return httpx.Response(200, content=fx("arxiv_error.xml"))
            return httpx.Response(200, content=fx("arxiv_2405.xml"))
        if host == "api.crossref.org":
            if path == "/works/10.1145/3651890":
                return httpx.Response(200, content=fx("crossref_work.json"))
            if path.startswith("/works/"):
                return httpx.Response(404)
            if "filter" in req.url.params:
                return httpx.Response(200, content=fx("crossref_pii.json"))
            return httpx.Response(200, content=fx("crossref_search.json"))
        if host == "api.semanticscholar.org":
            return httpx.Response(200, content=fx("s2_match.json"))
        return httpx.Response(404)

    return handler


def resolver(c, redis=None) -> DefaultResolver:
    return DefaultResolver(ArxivClient(c), CrossrefClient(c, "me@example.com"), SemanticScholarClient(c, "k"), redis)


async def test_arxiv_get() -> None:
    m = await ArxivClient(client(router())).get("2405.12345")
    assert m is not None
    assert (m.identifier, m.identifier_type, m.arxiv_id, m.source) == ("2405.12345", IdentifierType.arxiv, "2405.12345", "arxiv")
    assert m.title == "Scalable BGP Routing in Clos Fabrics"
    assert [(a.family, a.given) for a in m.authors] == [("Lovelace", "Ada B."), ("Turing", "Alan")]
    assert m.year == 2024 and m.doi == "10.1145/3651890" and m.venue == "SIGCOMM 2024"
    assert m.abstract == "We study BGP routing in large Clos fabrics."


async def test_arxiv_error_entry_and_failures() -> None:
    assert await ArxivClient(client(router())).get("1234.5678") is None
    with pytest.raises(UpstreamError):
        await ArxivClient(client(lambda r: httpx.Response(500))).get("2405.12345")
    with pytest.raises(UpstreamError):
        await ArxivClient(client(lambda r: httpx.Response(200, content=b"<feed><oops"))).get("2405.12345")


@pytest.mark.parametrize(
    "payload",
    [
        b'<?xml version="1.0"?><!DOCTYPE f [<!ENTITY x SYSTEM "file:///etc/passwd">]><feed xmlns="http://www.w3.org/2005/Atom"><entry><title>&x;</title></entry></feed>',
        b'<?xml version="1.0"?><!DOCTYPE l [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;&a;">]><feed>&b;</feed>',
    ],
)
async def test_arxiv_rejects_xxe_and_entity_bombs(payload: bytes) -> None:
    with pytest.raises(UpstreamError):
        await ArxivClient(client(lambda r: httpx.Response(200, content=payload))).get("2405.12345")


async def test_crossref_get_search_pii() -> None:
    calls: list[httpx.Request] = []
    cr = CrossrefClient(client(router(calls)), "me@example.com")
    m = await cr.get("10.1145/3651890")
    assert m is not None and m.identifier_type == IdentifierType.doi and m.year == 2024
    assert m.venue == "Proceedings of the ACM on Networking"
    assert m.abstract == "We study BGP routing."
    assert [(a.family, a.given) for a in m.authors] == [("Lovelace", "Ada"), ("ACME Consortium", None)]
    assert calls[0].url.params["mailto"] == "me@example.com"
    assert await cr.get("10.9999/missing") is None

    res = await cr.search("scalable bgp", 5)
    assert len(res) == 2
    assert res[1].identifier_type == IdentifierType.arxiv and res[1].arxiv_id == "2405.12345" and res[1].year == 2024
    assert calls[-1].url.params["rows"] == "5"

    p = await cr.get_by_pii("S0142061525003874")
    assert p is not None and p.doi == "10.1016/j.ijepes.2025.110839"
    assert calls[-1].url.params["filter"] == "alternative-id:S0142061525003874"
    empty = CrossrefClient(client(lambda r: httpx.Response(200, json={"message": {"items": []}})))
    assert await empty.get_by_pii("S0142061525003874") is None


async def test_crossref_errors() -> None:
    with pytest.raises(UpstreamError):
        await CrossrefClient(client(lambda r: httpx.Response(500))).get("10.1/x")
    with pytest.raises(UpstreamError):
        await CrossrefClient(client(lambda r: httpx.Response(200, content=b"not json"))).search("x")
    with pytest.raises(UpstreamError):
        await CrossrefClient(client(lambda r: httpx.Response(200, json=[1]))).search("x")


async def test_s2_match() -> None:
    seen: list[httpx.Request] = []
    s2 = SemanticScholarClient(client(router(seen)), "secret")
    m = await s2.match("Scalable BGP Routing in Clos Fabrics")
    assert m is not None and m.identifier == "2405.12345" and m.identifier_type == IdentifierType.arxiv
    assert m.doi == "10.1145/3651890" and m.source == "semantic_scholar" and m.year == 2024
    assert m.authors[0].family == "Lovelace"
    assert "secret" not in str(seen[0].url)
    assert seen[0].headers["x-api-key"] == "secret"
    assert await SemanticScholarClient(client(lambda r: httpx.Response(404))).match("x") is None
    no_ids = {"data": [{"title": "T", "externalIds": {"CorpusId": 1}}]}
    assert await SemanticScholarClient(client(lambda r: httpx.Response(200, json=no_ids))).match("T") is None


async def test_resolver_arxiv_doi_pii() -> None:
    r = resolver(client(router()))
    res = await r.resolve("https://arxiv.org/abs/2405.12345v2")
    assert res.kind == "arxiv" and len(res.results) == 1
    assert res.results[0].bibtex.startswith("@misc{lovelace2024scalable,")
    res = await r.resolve("doi:10.1145/3651890")
    assert res.kind == "doi" and res.results[0].bibtex.startswith("@article{")
    res = await r.resolve("10.9999/missing")
    assert res.results == []
    res = await r.resolve("S0142-0615(25)00387-4")
    assert res.kind == "doi" and res.results[0].doi == "10.1016/j.ijepes.2025.110839"
    res = await r.resolve("10.48550/arXiv.2405.12345")
    assert res.kind == "arxiv"


async def test_resolver_title_merges_dedupes() -> None:
    res = await resolver(client(router())).resolve("Scalable BGP Routing in Clos Fabrics", limit=5)
    assert res.kind == "title"
    assert res.results[0].source == "semantic_scholar"
    # CrossRef hits for the same DOI / arXiv id are dropped as duplicates.
    assert len(res.results) == 1


async def test_resolver_validation_and_errors() -> None:
    r = resolver(client(router()))
    with pytest.raises(ValueError):
        await r.resolve("x" * 501)
    with pytest.raises(ValueError):
        await r.resolve("   ")
    with pytest.raises(UpstreamError):
        await resolver(client(lambda q: httpx.Response(500))).resolve("2405.12345")
    with pytest.raises(UpstreamError):
        await resolver(client(lambda q: httpx.Response(500))).resolve("some title words")


async def test_resolver_s2_failure_tolerated_not_cached() -> None:
    def handler(req):
        if req.url.host == "api.semanticscholar.org":
            return httpx.Response(429)
        return router()(req)

    redis = FakeRedis()
    res = await resolver(client(handler), redis).resolve("Scalable BGP Routing in Clos Fabrics")
    assert len(res.results) == 2
    assert redis.store == {}


async def test_resolver_cache() -> None:
    calls: list[httpx.Request] = []
    redis = FakeRedis()
    r = resolver(client(router(calls)), redis)
    first = await r.resolve("2405.12345")
    n = len(calls)
    assert list(redis.store) and next(iter(redis.store)).startswith("bf:lookup:")
    second = await r.resolve("arXiv:2405.12345v3")
    assert len(calls) == n
    assert second.results == first.results and second.query == "arXiv:2405.12345v3"
    await r.resolve("10.9999/missing")
    n = len(calls)
    await r.resolve("10.9999/missing")
    assert len(calls) == n  # empty results cached too


async def test_resolver_survives_broken_cache() -> None:
    res = await resolver(client(router()), BrokenRedis()).resolve("2405.12345")
    assert len(res.results) == 1


def test_crossref_unescapes_html_entities_and_markup():
    from app.services.metadata.crossref import to_metadata

    meta = to_metadata(
        {
            "DOI": "10.1016/J.IJEPES.2025.110839",
            "title": ["Power &amp; <i>Energy</i> H<sub>2</sub>"],
            "author": [{"family": "M&#252;ller", "given": "Ana"}],
            "container-title": ["International Journal of Electrical Power &amp; Energy Systems"],
            "issued": {"date-parts": [[2025]]},
        }
    )
    assert meta is not None
    assert meta.title == "Power & Energy H2"
    assert meta.authors[0].family == "Müller"
    assert meta.venue == "International Journal of Electrical Power & Energy Systems"


# ------------------------------------------------------------------ boundary tests
def _allowlisted_client(handler) -> httpx.AsyncClient:
    from app.services.metadata.resolver import ALLOWED_HOSTS

    c = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    c.allowed_hosts = set(ALLOWED_HOSTS)  # type: ignore[attr-defined]
    return c


async def test_arxiv_missing_fields_empty_feed_and_fallback_id() -> None:
    empty_feed = b'<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"></feed>'
    assert await ArxivClient(client(lambda r: httpx.Response(200, content=empty_feed))).get("2405.12345") is None

    blank_title = (
        b'<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">'
        b"<entry><id>http://arxiv.org/abs/2405.12345</id><title>   \n\t </title></entry></feed>"
    )
    assert await ArxivClient(client(lambda r: httpx.Response(200, content=blank_title))).get("2405.12345") is None

    err_title = (
        b'<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">'
        b"<entry><id>http://arxiv.org/abs/2405.12345</id><title>ERROR</title></entry></feed>"
    )
    assert await ArxivClient(client(lambda r: httpx.Response(200, content=err_title))).get("2405.12345") is None

    minimal = (
        b'<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">'
        b"<entry><id>urn:arxiv:custom</id><title>  Minimal   Paper </title></entry></feed>"
    )
    m = await ArxivClient(client(lambda r: httpx.Response(200, content=minimal))).get("2405.99999")
    assert m is not None
    assert (m.identifier, m.arxiv_id, m.title) == ("2405.99999", "2405.99999", "Minimal Paper")
    assert (m.authors, m.year, m.venue, m.abstract, m.doi) == ([], None, "arXiv", None, None)

    long_family = "A" * 250
    old_style = (
        '<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">'
        "<entry>"
        "<id>http://arxiv.org/abs/hep-th/9901001v2</id>"
        "<title>Old Style</title>"
        "<published>not-a-year</published>"
        "<author><name>   </name></author>"
        f"<author><name>Ada {long_family}</name></author>"
        "<arxiv:doi>10.1000/UPPER.CASE</arxiv:doi>"
        "</entry></feed>"
    ).encode()
    m2 = await ArxivClient(client(lambda r: httpx.Response(200, content=old_style))).get("hep-th/9901001")
    assert m2 is not None
    assert m2.identifier == "hep-th/9901001" and m2.arxiv_id == "hep-th/9901001"
    assert m2.year is None and m2.doi == "10.1000/upper.case"
    assert len(m2.authors) == 1 and len(m2.authors[0].family) == 200 and m2.authors[0].given == "Ada"


@pytest.mark.parametrize(
    "outcome",
    [
        httpx.Response(404),
        httpx.Response(429),
        httpx.Response(502),
        httpx.Response(503),
        httpx.Response(200, content=b""),
        httpx.Response(200, headers={"content-length": str(3 * 1024 * 1024)}, content=b"x"),
        httpx.ReadTimeout("timed out"),
        httpx.ConnectTimeout("connect timed out"),
    ],
)
async def test_arxiv_http_errors_timeouts_and_oversize(outcome) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    with pytest.raises(UpstreamError):
        await ArxivClient(client(handler)).get("2405.12345")


@pytest.mark.parametrize("location", ["https://evil.example.com/feed", "http://169.254.169.254/latest/meta-data"])
async def test_arxiv_blocks_off_host_and_private_redirect(location: str) -> None:
    seen: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req.url.host)
        return httpx.Response(302, headers={"location": location})

    with pytest.raises(UpstreamError):
        await ArxivClient(_allowlisted_client(handler)).get("2405.12345")
    assert seen == ["export.arxiv.org"]


def test_crossref_to_metadata_boundaries() -> None:
    from app.models.paper import ItemType
    from app.services.metadata.crossref import to_metadata

    assert to_metadata(None) is None
    assert to_metadata("not-a-dict") is None
    assert to_metadata({"title": ["No DOI"]}) is None
    assert to_metadata({"DOI": "10.1/no-title", "title": []}) is None
    assert to_metadata({"DOI": "10.1/blank-title", "title": ["   "]}) is None

    # Year fallback chain skips malformed date-parts and out-of-range years
    meta = to_metadata(
        {
            "DOI": "10.48550/arXiv.2405.12345v3",
            "title": "String Title",
            "issued": {"date-parts": [[]]},
            "published-print": {"date-parts": [[999]]},
            "published-online": {"date-parts": [["2024"]]},
            "published": {"date-parts": [[2023, 5, 1]]},
            "abstract": "<jats:p>   </jats:p>",
            "author": [
                "not-a-dict",
                {"given": "OnlyGiven"},
                {"family": "F" * 250, "given": "G" * 250},
            ],
        }
    )
    assert meta is not None
    assert (meta.identifier, meta.identifier_type, meta.arxiv_id) == ("2405.12345", IdentifierType.arxiv, "2405.12345")
    assert meta.title == "String Title" and meta.year == 2023 and meta.abstract is None
    assert len(meta.authors) == 1
    assert len(meta.authors[0].family) == 200 and len(meta.authors[0].given or "") == 200

    # Non-string abstract and out-of-range year -> None
    m_non_str = to_metadata(
        {"DOI": "10.1/x", "title": ["T"], "abstract": ["not", "str"], "issued": {"date-parts": [[3001]]}}
    )
    assert m_non_str is not None and m_non_str.abstract is None and m_non_str.year is None

    # Book chapter and thesis venue fallbacks (institution list/dict/str -> publisher)
    chap = to_metadata({"DOI": "10.1/ch", "title": ["Ch"], "type": "book-chapter", "container-title": ["Book"]})
    assert chap is not None and chap.item_type == ItemType.chapter and chap.venue == "Book"

    phd_inst = to_metadata(
        {"DOI": "10.1/phd1", "title": ["Thesis"], "type": "dissertation", "institution": [{"name": "MIT"}]}
    )
    assert phd_inst is not None and phd_inst.item_type == ItemType.phdthesis and phd_inst.venue == "MIT"

    phd_pub = to_metadata({"DOI": "10.1/phd2", "title": ["Thesis 2"], "type": "dissertation", "publisher": "ETH"})
    assert phd_pub is not None and phd_pub.item_type == ItemType.phdthesis and phd_pub.venue == "ETH"


async def test_crossref_client_errors_timeouts_encoding_and_redirects() -> None:
    seen: list[httpx.Request] = []

    def ok_handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(200, json={"message": {"DOI": "10.1000/a b?c#d", "title": ["Encoded"]}})

    cr_no_mailto = CrossrefClient(client(ok_handler), mailto=None)
    m = await cr_no_mailto.get("10.1000/a b?c#d")
    assert m is not None and "mailto" not in seen[0].url.params
    assert seen[0].url.raw_path == b"/works/10.1000/a%20b%3Fc%23d"

    # Mixed valid and malformed items in search
    mixed = {
        "message": {
            "items": [
                None,
                "bad",
                {"DOI": "10.1/missing-title"},
                {"DOI": "10.1/ok", "title": ["Valid"]},
            ]
        }
    }
    res = await CrossrefClient(client(lambda r: httpx.Response(200, json=mixed))).search("valid")
    assert [x.doi for x in res] == ["10.1/ok"]

    # get_by_pii treats 404 as UpstreamError (unlike get) and handles malformed items
    with pytest.raises(UpstreamError):
        await CrossrefClient(client(lambda r: httpx.Response(404))).get_by_pii("S0142061525003874")
    assert (
        await CrossrefClient(client(lambda r: httpx.Response(200, json={"message": {"items": [None]}}))).get_by_pii(
            "S0142061525003874"
        )
        is None
    )

    for bad in (
        httpx.Response(429),
        httpx.Response(502),
        httpx.Response(503),
        httpx.Response(200, json={"message": "not-a-dict"}),
        httpx.Response(200, json={}),
        httpx.ReadTimeout("timeout"),
    ):
        def _h(req: httpx.Request, b=bad) -> httpx.Response:
            if isinstance(b, Exception):
                raise b
            return b

        with pytest.raises(UpstreamError):
            await CrossrefClient(client(_h)).get("10.1/x")

    # Off-host / private redirect blocked without following
    hosts: list[str] = []

    def redir(req: httpx.Request) -> httpx.Response:
        hosts.append(req.url.host)
        return httpx.Response(302, headers={"location": "http://127.0.0.1/admin"})

    with pytest.raises(UpstreamError):
        await CrossrefClient(_allowlisted_client(redir)).get("10.1/x")
    assert hosts == ["api.crossref.org"]


async def test_s2_match_boundaries_errors_and_secret_non_leakage(caplog) -> None:
    # No api_key -> header omitted; DOI-only match; non-int year; malformed authors skipped
    seen: list[httpx.Request] = []
    payload = {
        "data": [
            {
                "title": "  DOI Only Paper ",
                "externalIds": {"DOI": "10.1145/UPPER"},
                "year": "2024",
                "venue": "   ",
                "abstract": "",
                "authors": ["bad", {"name": "   "}, {"name": "Ada Lovelace"}],
            }
        ]
    }

    def ok(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(200, json=payload)

    m = await SemanticScholarClient(client(ok), api_key=None).match("DOI Only Paper")
    assert m is not None
    assert "x-api-key" not in seen[0].headers
    assert (m.identifier, m.identifier_type, m.doi, m.arxiv_id) == ("10.1145/upper", IdentifierType.doi, "10.1145/upper", None)
    assert (m.year, m.venue, m.abstract) == (None, None, None)
    assert [(a.family, a.given) for a in m.authors] == [("Lovelace", "Ada")]

    # Empty / missing-title / non-dict row / null externalIds -> None
    for empty_payload in (
        {"data": []},
        {"data": ["not-a-dict"]},
        {"data": [{"title": "   ", "externalIds": {"DOI": "10.1/x"}}]},
        {"data": [{"title": "T", "externalIds": None}]},
    ):
        assert (
            await SemanticScholarClient(client(lambda r, p=empty_payload: httpx.Response(200, json=p))).match("T")
            is None
        )

    # Malformed top-level / data field -> UpstreamError
    for bad_payload in ([1], {"data": "oops"}, {"data": None}):
        with pytest.raises(UpstreamError):
            await SemanticScholarClient(client(lambda r, p=bad_payload: httpx.Response(200, json=p))).match("T")

    # Secret API key must never appear in error messages or logs on 401/429/500/timeout/redirect
    secret = "s2-super-secret-token-999"
    caplog.clear()
    for outcome in (
        httpx.Response(401),
        httpx.Response(429),
        httpx.Response(500),
        httpx.Response(200, content=b"not json"),
        httpx.ReadTimeout("slow"),
        httpx.Response(302, headers={"location": "http://127.0.0.1/steal"}),
    ):
        def _h(req: httpx.Request, o=outcome) -> httpx.Response:
            if isinstance(o, Exception):
                raise o
            return o

        with pytest.raises(UpstreamError) as exc_info:
            await SemanticScholarClient(_allowlisted_client(_h), api_key=secret).match("title")
        assert secret not in str(exc_info.value)
    assert secret not in caplog.text


async def test_resolver_limit_clamping_query_bounds_cache_ttl_and_secrets(caplog) -> None:
    calls: list[httpx.Request] = []
    ttls: list[int | None] = []

    class TrackingRedis(FakeRedis):
        async def set(self, k, v, ex=None):
            ttls.append(ex)
            await super().set(k, v, ex=ex)

    from app.services.metadata.resolver import CACHE_TTL, EMPTY_CACHE_TTL

    # Exact 500-char boundary (with surrounding whitespace) is allowed
    r = resolver(client(router(calls)), TrackingRedis())
    res_500 = await r.resolve("  " + "a" * 500 + "  ", limit=0)
    assert len(res_500.results) <= 1
    cr_rows = [req.url.params["rows"] for req in calls if req.url.host == "api.crossref.org"]
    assert cr_rows[-1] == "1"  # clamped from 0 -> 1

    await r.resolve("another query title", limit=99)
    cr_rows = [req.url.params["rows"] for req in calls if req.url.host == "api.crossref.org"]
    assert cr_rows[-1] == "20"  # clamped from 99 -> 20

    # Non-empty cache uses CACHE_TTL; empty miss uses EMPTY_CACHE_TTL
    ttls.clear()
    await r.resolve("2405.12345")
    await r.resolve("10.9999/missing")
    assert ttls == [CACHE_TTL, EMPTY_CACHE_TTL]

    # Corrupted JSON in Redis cache falls back to live upstream fetch
    corrupt_redis = FakeRedis()
    r2 = resolver(client(router()), corrupt_redis)
    await r2.resolve("2405.12345")
    cache_key = next(iter(corrupt_redis.store))
    corrupt_redis.store[cache_key] = "{not valid json"
    recovered = await r2.resolve("2405.12345")
    assert len(recovered.results) == 1 and recovered.results[0].arxiv_id == "2405.12345"

    # CrossRef unexpected error does not leak internal URL or secret; S2 unexpected error logs class name only
    secret = "internal-secret-abc"
    internal_url = "http://10.0.0.42:8080/internal"

    class BoomCrossref(CrossrefClient):
        async def search(self, title: str, limit: int = 5):
            raise RuntimeError(f"failed talking to {internal_url} with {secret}")

    class BoomS2(SemanticScholarClient):
        async def match(self, title: str):
            raise RuntimeError(f"failed talking to {internal_url} with {secret}")

    with pytest.raises(UpstreamError) as exc_info:
        await DefaultResolver(ArxivClient(client(router())), BoomCrossref(client(router())), SemanticScholarClient(client(router()))).resolve(
            "some title"
        )
    assert str(exc_info.value) == "metadata lookup failed"
    assert secret not in str(exc_info.value) and internal_url not in str(exc_info.value)

    caplog.clear()
    with caplog.at_level("WARNING"):
        r_s2_boom = DefaultResolver(ArxivClient(client(router())), CrossrefClient(client(router())), BoomS2(client(router())), FakeRedis())
        res = await r_s2_boom.resolve("Scalable BGP Routing in Clos Fabrics")
    assert len(res.results) == 2
    assert "RuntimeError" in caplog.text
    assert secret not in caplog.text and internal_url not in caplog.text
