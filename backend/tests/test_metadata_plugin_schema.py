"""The metadata plugin protocol models (specs/plugin-stage2-metadata.md 2.2-2.4, slice S1)."""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from app.schemas.metadata_plugin import (
    PROTOCOL_VERSION,
    MetadataPluginRequest,
    MetadataPluginResponse,
)

SENTINEL = "plain-sentinel-value"


def item(**fields):
    return {"title": "An Example Paper Title", **fields}


def parse(*items, **extra):
    return MetadataPluginResponse.model_validate_json(json.dumps({"results": list(items), **extra}))


def invalid(*items):
    with pytest.raises(ValidationError):
        parse(*items)


# --- request --------------------------------------------------------------------------------------------------


def test_request_body_has_exactly_the_protocol_keys():
    body = MetadataPluginRequest(query="10.1145/3651890", kind="doi").model_dump(mode="json")
    assert body == {"version": PROTOCOL_VERSION, "query": "10.1145/3651890", "kind": "doi", "limit": 1}


@pytest.mark.parametrize(
    "fields",
    [
        {"query": "", "kind": "doi"},
        {"query": "x" * 501, "kind": "title"},
        {"query": "x", "kind": "pii"},
        {"query": "x", "kind": "doi", "limit": 0},
        {"query": "x", "kind": "doi", "limit": 21},
        {"query": "x", "kind": "doi", "version": "2"},
    ],
)
def test_request_bounds(fields):
    with pytest.raises(ValidationError):
        MetadataPluginRequest(**fields)


def test_request_limits_accepted():
    assert MetadataPluginRequest(query="x" * 500, kind="title", limit=20).limit == 20


# --- response: shape ------------------------------------------------------------------------------------------


def test_minimal_and_empty_results():
    assert parse().results == []
    r = parse(item()).results[0]
    assert r.title == "An Example Paper Title"
    assert (r.doi, r.arxiv_id, r.year, r.venue, r.publisher, r.abstract, r.authors) == (None, None, None, None, None, None, [])


def test_results_is_required_and_title_is_required():
    with pytest.raises(ValidationError):
        MetadataPluginResponse.model_validate_json("{}")
    invalid({"doi": "10.1145/3651890"})


def test_full_lookup_result_is_accepted_and_extras_ignored():
    """A plugin may stream LookupResult as it is: query, kind, bibtex, source, identifier... are ignored."""
    body = {
        "query": "10.1145/3651890",
        "kind": "doi",
        "unknown_top": SENTINEL,
        "results": [
            item(
                doi="10.1145/3651890",
                authors=[{"family": "Example", "given": "Ada", "orcid": SENTINEL}],
                year=2024,
                venue="Proceedings of an Example Conference",
                publisher="Example Publisher",
                bibtex="@article{" + SENTINEL + ", title={Other}}",
                source=SENTINEL,
                identifier=SENTINEL,
                identifier_type="internal",
                item_type="phdthesis",
                unknown=SENTINEL,
            )
        ],
    }
    resp = MetadataPluginResponse.model_validate_json(json.dumps(body))
    dumped = resp.model_dump()
    assert SENTINEL not in json.dumps(dumped)
    assert set(dumped) == {"results"}
    assert set(dumped["results"][0]) == {"title", "doi", "arxiv_id", "authors", "year", "venue", "publisher", "abstract"}
    assert set(dumped["results"][0]["authors"][0]) == {"family", "given"}


def test_source_outside_the_metadata_source_literal_is_not_an_error():
    assert parse(item(source="labdb", bibtex=12)).results[0].title


# --- response: NUL, control characters, lengths, year -----------------------------------------------------------


@pytest.mark.parametrize("field", ["title", "venue", "publisher", "abstract"])
def test_nul_is_rejected(field):
    invalid(item(**{field: "a\x00b"}))


def test_nul_in_author_is_rejected():
    invalid(item(authors=[{"family": "a\x00b"}]))
    invalid(item(authors=[{"family": "Ok", "given": "a\x00b"}]))


@pytest.mark.parametrize("field", ["title", "venue", "publisher"])
@pytest.mark.parametrize("char", ["\x01", "\x07", "\x1b", "\x1f", "\n", "\t", "\r"])
def test_control_characters_are_rejected(field, char):
    invalid(item(**{field: f"a{char}b"}))


@pytest.mark.parametrize("char", ["\x01", "\x0b", "\x0c", "\x1b", "\x1f"])
def test_control_characters_in_abstract_are_rejected(char):
    invalid(item(abstract=f"a{char}b"))


def test_abstract_keeps_line_breaks_and_tabs():
    text = "First paragraph.\n\n\tSecond paragraph.\r\nEnd."
    assert parse(item(abstract=text)).results[0].abstract == text


def test_control_characters_in_author_are_rejected():
    invalid(item(authors=[{"family": "a\nb"}]))


def test_one_bad_result_invalidates_the_whole_response():
    invalid(item(), item(title="a\x00b"))


@pytest.mark.parametrize(
    ("field", "limit"),
    [("title", 1000), ("venue", 500), ("publisher", 500), ("abstract", 50_000)],
)
def test_lengths(field, limit):
    assert getattr(parse(item(**{field: "a" * limit})).results[0], field) == "a" * limit
    invalid(item(**{field: "a" * (limit + 1)}))


def test_empty_title_is_rejected():
    invalid(item(title=""))


def test_author_lengths_and_count():
    ok = parse(item(authors=[{"family": "a" * 200, "given": "b" * 200}] * 500)).results[0]
    assert len(ok.authors) == 500
    invalid(item(authors=[{"family": "a"}] * 501))
    invalid(item(authors=[{"family": "a" * 201}]))
    invalid(item(authors=[{"family": "a", "given": "b" * 201}]))
    invalid(item(authors=[{"family": ""}]))


@pytest.mark.parametrize("year", [1, 2024, 9999])
def test_year_in_range(year):
    assert parse(item(year=year)).results[0].year == year


@pytest.mark.parametrize("year", [0, -1, 10000, 2024.5, "twenty"])
def test_year_out_of_range(year):
    invalid(item(year=year))


# --- response: DOI and arXiv normalization ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "want"),
    [
        ("10.1145/3651890", "10.1145/3651890"),
        ("10.1145/ABC.Def", "10.1145/abc.def"),
        ("https://doi.org/10.1145/3651890", "10.1145/3651890"),
        ("https://dx.doi.org/10.1145/ABC", "10.1145/abc"),
        ("doi:10.1145/3651890", "10.1145/3651890"),
        ("  10.1145/3651890  ", "10.1145/3651890"),
    ],
)
def test_doi_is_normalized(raw, want):
    assert parse(item(doi=raw)).results[0].doi == want


@pytest.mark.parametrize(
    "raw",
    ["", "not a doi", "2405.12345", "10.48550/arXiv.2405.12345", "https://example.com/10.1145/x", "11.1145/x"],
)
def test_doi_that_is_not_a_doi_is_rejected(raw):
    invalid(item(doi=raw))


@pytest.mark.parametrize(
    ("raw", "want"),
    [
        ("2405.12345", "2405.12345"),
        ("2405.12345v3", "2405.12345"),
        ("arXiv:2405.12345v1", "2405.12345"),
        ("https://arxiv.org/abs/2405.12345v2", "2405.12345"),
        ("hep-th/9901001", "hep-th/9901001"),
        ("10.48550/arXiv.2405.12345", "2405.12345"),
    ],
)
def test_arxiv_id_is_normalized(raw, want):
    assert parse(item(arxiv_id=raw)).results[0].arxiv_id == want


@pytest.mark.parametrize("raw", ["", "not an id", "10.1145/3651890", "2405.123"])
def test_arxiv_id_that_is_not_one_is_rejected(raw):
    invalid(item(arxiv_id=raw))


def test_nul_in_identifiers_is_rejected():
    invalid(item(doi="10.1145/36\x0051890"))
    invalid(item(arxiv_id="2405.\x0012345"))
