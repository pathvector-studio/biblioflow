"""Boundary tests for books (ISBN), chapters, and theses (phdthesis / mastersthesis).

All external HTTP is mocked; no real network calls.
"""

from __future__ import annotations

import json
import logging
import uuid

import httpx
import pytest

from app.api.v1 import books as books_api
from app.core.config import get_settings
from app.models.paper import IdentifierType, ItemType, Paper, PaperStatus
from app.schemas.metadata import Author, PaperMetadata
from app.services import books, export as ex
from app.services.metadata.bibtex import make_bibtex
from app.services.metadata.isbn import isbn10_of, normalize_isbn
from app.services.metadata.item_types import item_type_from_bibtex, normalize_item_type
from tests.helpers import join_workspace, make_meta
from tests.pdfgen import make_pdf

API = "/api/v1"
ISBN13 = "9780262033848"  # Introduction to Algorithms, 3rd ed.
ISBN10 = "0262033844"
ISBN13_CHECK0 = "9780000000200"  # check digit 0 boundary
ISBN13_979_CHECK0 = "9790000000100"  # 979 prefix, check digit 0
ISBN10_CHECK0 = "0000000000"  # ISBN-10 check digit 0 -> 9780000000002
NUL = "\x00"


# ------------------------------------------------------------------ ISBN normalization & conversion
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        # Unicode dashes and whitespace separators
        ("978\t0\n262\u00a003384\u22128", ISBN13),  # tab, newline, NBSP, minus sign
        ("978\u20100\u2011262\u201203384\u20148", ISBN13),  # hyphen, NB-hyphen, figure dash, em dash
        ("978\u20150\u2015262\u201503384\u20158", ISBN13),  # horizontal bar
        # Prefix variations without colon and with mixed case / surrounding whitespace
        ("ISBN-10 0262033844", ISBN13),
        ("ISBN-13 9780262033848", ISBN13),
        ("  IsBn-13 : 978-0-262-03384-8  ", ISBN13),
        ("isbn-10:0-8044-2957-X", "9780804429573"),
        # Check digit == 0 boundaries
        (ISBN13_CHECK0, ISBN13_CHECK0),
        (ISBN13_979_CHECK0, ISBN13_979_CHECK0),
        (ISBN10_CHECK0, "9780000000002"),
    ],
)
def test_normalize_isbn_separator_prefix_and_zero_check_digit_variations(raw: str, expected: str) -> None:
    assert normalize_isbn(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        # Unsupported separators
        "978\uff0d0\uff0d262\uff0d03384\uff0d8",  # full-width hyphen-minus
        "978_0_262_03384_8",
        "978/0/262/03384/8",
        "978.0.262.03384.8",
        # Unsupported prefixes
        "ISBN13: 9780262033848",
        "ISBN10: 0262033844",
        "urn:isbn:9780262033848",
        "ISBN ISBN 9780262033848",
        # Wrong lengths & misplaced X
        "026203384",  # 9 digits
        "02620338440",  # 11 digits
        "97802620338480",  # 14 digits
        "X262033844",  # X not at end
        "02620X3844",
        "978026203384X",  # X in ISBN-13
        # NUL and whitespace-only
        f"978{NUL}0262033848",
        f"026203384{NUL}4",
        NUL,
        "   ",
        "\t\n",
    ],
)
def test_normalize_isbn_rejects_invalid_separators_prefixes_lengths_and_nul(raw: str) -> None:
    assert normalize_isbn(raw) is None


def test_isbn10_of_boundaries() -> None:
    assert isbn10_of("9780000000002") == ISBN10_CHECK0
    assert isbn10_of("9780804429573") == "080442957X"
    assert isbn10_of(ISBN13_979_CHECK0) is None
    for bad in ("", "978026203384", "97802620338480", ISBN10):
        assert isbn10_of(bad) is None


# ------------------------------------------------------------------ Open Library record & logging boundaries
def test_record_to_book_subtitle_cjk_publishers_and_year_boundaries() -> None:
    # Empty title even with subtitle -> None
    assert books._record_to_book(ISBN13, {"title": "   ", "subtitle": "Subtitle"}) is None
    # Non-string subtitle is ignored; None authors/publishers do not raise
    b = books._record_to_book(
        ISBN13,
        {"title": "Core Title", "subtitle": 123, "authors": None, "publishers": None},
    )
    assert b is not None and b.title == "Core Title" and b.authors == [] and b.publisher is None

    # Combined title + subtitle truncated at 1000; CJK author truncated at 200 and kept in family
    long_cjk = "夏目漱石" * 60
    b2 = books._record_to_book(
        ISBN13,
        {
            "title": "A" * 600,
            "subtitle": "B" * 600,
            "authors": [{"name": long_cjk}, {"name": 42}, "bad"],
            "publishers": [{"name": "   "}, "bad", {"name": "  Second Press  "}],
        },
    )
    assert b2 is not None
    assert len(b2.title) == 1000 and b2.title.startswith("A" * 600 + ": B")
    assert len(b2.authors) == 1 and b2.authors[0].given is None and len(b2.authors[0].family) == 200
    assert b2.publisher == "Second Press"

    # publish_date year boundaries: 1000..2999 matched; 3-digit / 5-digit / >=3000 ignored; first match wins
    for raw_date, expected in (
        ("1000", 1000),
        ("2999", 2999),
        ("999", None),
        ("3000", None),
        ("12345", None),
        ("c1985", 1985),
        ("Published 1995, reprinted 2001", 1995),
    ):
        rec = books._record_to_book(ISBN13, {"title": "Year Test", "publish_date": raw_date})
        assert rec is not None and rec.year == expected, raw_date


async def test_lookup_isbn_non_dict_isbn13_falls_back_and_logs_omit_isbn_and_title(caplog) -> None:
    secret_title = "Unusual Reference Manual"
    payload = {
        f"ISBN:{ISBN13}": ["not", "a", "dict"],
        f"ISBN:{ISBN10}": {"title": secret_title, "publish_date": "2001"},
    }

    def factory():
        c = books.lookup_client()
        c._transport = httpx.MockTransport(lambda req: httpx.Response(200, json=payload))
        return c

    with caplog.at_level(logging.INFO, logger="biblioflow.books"):
        res = await books.lookup_isbn(ISBN13, client_factory=factory)
    assert res.outcome == "found" and res.book is not None
    assert res.book.title == secret_title and res.book.year == 2001
    # Spec R9: logs record outcome/reason only, never the ISBN or title
    assert caplog.records
    for record in caplog.records:
        msg = record.getMessage()
        assert ISBN13 not in msg and ISBN10 not in msg and secret_title not in msg


# ------------------------------------------------------------------ Item types, BibTeX & export unit boundaries
@pytest.mark.parametrize(
    ("raw", "hint", "expected"),
    [
        ("  PhD  ", None, ItemType.phdthesis),
        ("doctoral", None, ItemType.phdthesis),
        ("MASTERS", None, ItemType.mastersthesis),
        ("master", None, ItemType.mastersthesis),
        ("mathesis", None, ItemType.mastersthesis),
        ("  InBook  ", None, ItemType.chapter),
        # Generic thesis with masters hints
        ("thesis", "M.A. thesis", ItemType.mastersthesis),
        ("thesis", "M.S. Thesis", ItemType.mastersthesis),
        ("thesis", "M.Eng. Dissertation", ItemType.mastersthesis),
        ("thesis", "M.Phil.", ItemType.mastersthesis),
        ("thesis", "MSc", ItemType.mastersthesis),
        ("thesis", "Master thesis", ItemType.mastersthesis),
        ("thesis", "masters", ItemType.mastersthesis),
        ("THES", "修士", ItemType.mastersthesis),
        # Generic thesis with false-positive-looking hints -> phdthesis
        ("thesis", "Mastery of Algorithms", ItemType.phdthesis),
        ("thesis", "Remastered Edition", ItemType.phdthesis),
        ("thesis", "Ph.D. in Mathematics", ItemType.phdthesis),
        ("thesis", "Diplomarbeit", ItemType.phdthesis),
        ("thesis", "", ItemType.phdthesis),
        ("thesis", None, ItemType.phdthesis),
    ],
)
def test_normalize_item_type_aliases_and_hint_boundaries(raw: str, hint: str | None, expected: ItemType) -> None:
    assert normalize_item_type(raw, hint=hint) == expected


def test_item_type_from_bibtex_comments_preambles_parens_and_thesis_variants() -> None:
    src = '@comment{skip me}\n@preamble{"also skip"}\n@mastersthesis{k,\n  title={T}\n}\n'
    assert item_type_from_bibtex(src) == ItemType.mastersthesis
    assert item_type_from_bibtex("@phdthesis(k,\n  title={T}\n)") == ItemType.phdthesis
    assert item_type_from_bibtex("@incollection(k,\n  title={T}\n)") == ItemType.chapter
    assert item_type_from_bibtex('@thesis{k,\n  title={T},\n  type="M.Sc. thesis"\n}') == ItemType.mastersthesis
    assert item_type_from_bibtex("@thesis{k,\n  title={T},\n  TYPE={修士論文}\n}") == ItemType.mastersthesis
    assert item_type_from_bibtex("@thesis{k,\n  title={T}\n}") == ItemType.phdthesis
    assert item_type_from_bibtex("not bibtex at all") == ItemType.paper
    assert item_type_from_bibtex("@123{k, title={T}}") == ItemType.paper
    assert item_type_from_bibtex("@book{k, title={T}}") == ItemType.paper


def test_bibtex_and_export_chapter_thesis_and_book_edge_cases() -> None:
    # Chapter with arXiv id (no DOI)
    chap_arxiv = PaperMetadata(
        identifier="2405.12345",
        identifier_type=IdentifierType.arxiv,
        arxiv_id="2405.12345",
        title="Chapter on Preprint",
        authors=[Author(family="Knuth", given="Donald")],
        year=2024,
        venue="Handbook {of} CS & Math",
        item_type=ItemType.chapter,
        source="manual",
    )
    bib = make_bibtex(chap_arxiv, "knuth2024chapter")
    assert bib.startswith("@incollection{knuth2024chapter,")
    assert "eprint = {2405.12345}" in bib and "archivePrefix = {arXiv}" in bib
    assert r"booktitle = {Handbook \{of\} CS \& Math}" in bib

    # PhD thesis with arXiv id and without venue
    phd_arxiv = PaperMetadata(
        identifier="2405.99999",
        identifier_type=IdentifierType.arxiv,
        arxiv_id="2405.99999",
        title="Thesis Preprint",
        authors=[Author(family="Lovelace", given="Ada")],
        year=2024,
        venue=None,
        item_type=ItemType.phdthesis,
        source="manual",
    )
    phd_bib = make_bibtex(phd_arxiv, "lovelace2024thesis")
    assert phd_bib.startswith("@phdthesis{lovelace2024thesis,")
    assert "school =" not in phd_bib and "eprint = {2405.99999}" in phd_bib

    # Masters thesis with DOI and without venue -> RIS & CSL JSON
    ms_rec = ex.ExportRecord(
        identifier="10.1234/ms.1",
        identifier_type=IdentifierType.doi,
        doi="10.1234/ms.1",
        title="Masters Work",
        authors=[Author(family="Sato", given="Yumi")],
        citekey="sato2024masters",
        year=2024,
        venue=None,
        item_type=ItemType.mastersthesis,
    )
    ms_bib = ex.to_bibtex([ms_rec])
    assert ms_bib.startswith("@mastersthesis{sato2024masters,")
    assert "doi = {10.1234/ms.1}" in ms_bib and "school =" not in ms_bib
    ms_ris = ex.to_ris([ms_rec]).splitlines()
    assert ms_ris[0] == "TY  - THES" and not any(line.startswith("PB  -") for line in ms_ris)
    [ms_csl] = json.loads(ex.to_csl_json([ms_rec]))
    assert ms_csl["type"] == "thesis" and ms_csl["genre"] == "Master's thesis" and "publisher" not in ms_csl

    # Book with venue (series), no publisher, no year, no authors
    book_rec = ex.ExportRecord(
        identifier=ISBN13,
        identifier_type=IdentifierType.isbn,
        title="Series Volume",
        authors=[],
        citekey="seriesbook",
        year=None,
        venue="Lecture Notes in Computer Science",
        publisher=None,
        item_type=ItemType.book,
    )
    book_bib = ex.to_bibtex([book_rec])
    assert book_bib.startswith("@book{seriesbook,")
    assert "series = {Lecture Notes in Computer Science}" in book_bib
    assert "publisher =" not in book_bib and f"isbn = {{{ISBN13}}}" in book_bib
    book_ris = ex.to_ris([book_rec]).splitlines()
    assert book_ris[0] == "TY  - BOOK" and "T3  - Lecture Notes in Computer Science" in book_ris
    assert f"SN  - {ISBN13}" in book_ris and not any(line.startswith("PB  -") for line in book_ris)
    [book_csl] = json.loads(ex.to_csl_json([book_rec]))
    assert book_csl["type"] == "book" and book_csl["collection-title"] == "Lecture Notes in Computer Science"
    assert book_csl["ISBN"] == ISBN13 and "publisher" not in book_csl

    # Unbalanced brace in chapter venue is escaped cleanly in BibTeX
    unbal = make_bibtex(
        PaperMetadata(
            identifier="BF-1",
            identifier_type=IdentifierType.internal,
            title="Ch",
            venue="Broken } Book",
            item_type=ItemType.chapter,
            source="manual",
        ),
        "ch1",
    )
    assert r"\textbraceright{}" in unbal

    # record_from_paper: Paper(item_type=paper) with @phdthesis bibtex infers phdthesis; book with None bibtex keeps book
    p_thesis = Paper(
        id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        identifier="BF-2",
        identifier_type=IdentifierType.internal,
        title="Legacy Thesis",
        authors=[],
        item_type=ItemType.paper,
        bibtex="@phdthesis{k,\n  title = {Legacy Thesis}\n}\n",
        status=PaperStatus.unread,
        has_pdf=False,
    )
    assert ex.record_from_paper(p_thesis).item_type == ItemType.phdthesis
    p_book = Paper(
        id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        identifier=ISBN13,
        identifier_type=IdentifierType.isbn,
        title="No BibTeX Book",
        authors=[],
        item_type=ItemType.book,
        bibtex=None,
        status=PaperStatus.unread,
        has_pdf=False,
    )
    assert ex.record_from_paper(p_book).item_type == ItemType.book


# ------------------------------------------------------------------ API fixtures
@pytest.fixture
def lookup_on(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "book_lookup_enabled", True)
    return s


@pytest.fixture
def web(monkeypatch):
    class Web:
        def __init__(self) -> None:
            self.response: httpx.Response | Exception | None = None
            self.seen: list[httpx.Request] = []

        def handler(self, request: httpx.Request) -> httpx.Response:
            self.seen.append(request)
            if isinstance(self.response, Exception):
                raise self.response
            return self.response if self.response is not None else httpx.Response(404)

        def factory(self):
            client = books.lookup_client()
            client._transport = httpx.MockTransport(self.handler)
            return client

    w = Web()
    monkeypatch.setattr(books_api, "_lookup_client_factory", w.factory)
    return w


async def add_book(c, isbn: str = ISBN13, **kw):
    body = {
        "isbn": isbn,
        "title": "Introduction to Algorithms",
        "authors": [{"family": "Cormen", "given": "Thomas H."}],
        "year": 2009,
        "publisher": "MIT Press",
        **kw,
    }
    return await c.post(f"{API}/books", json=body)


# ------------------------------------------------------------------ API: Book lookup & creation boundaries
async def test_book_lookup_auth_scopes_nul_limits_and_instance_rate_limit(
    client, login, pat_client, web, monkeypatch
) -> None:
    # Unauthenticated requests -> 401
    assert (await client.get(f"{API}/books/lookup/status")).status_code == 401
    assert (await client.post(f"{API}/books/lookup", json={"isbn": ISBN13})).status_code == 401
    assert (await add_book(client)).status_code == 401

    _, c1 = await login("book-lim1@example.com")
    _, c2 = await login("book-lim2@example.com")

    # PAT with write:papers only (missing read:papers) -> 403
    writer_only = await pat_client(c1, scopes=("write:papers",))
    assert (await writer_only.get(f"{API}/books/lookup/status")).status_code == 403
    assert (await writer_only.post(f"{API}/books/lookup", json={"isbn": ISBN13})).status_code == 403

    # Disabled feature returns 404 even for invalid/NUL ISBN (no network)
    monkeypatch.setattr(get_settings(), "book_lookup_enabled", False)
    assert (await c1.post(f"{API}/books/lookup", json={"isbn": f"978{NUL}0262033848"})).status_code == 404
    assert web.seen == []

    # Enabled: invalid/empty/over-limit/NUL ISBN -> 422 and no upstream call
    monkeypatch.setattr(get_settings(), "book_lookup_enabled", True)
    for bad in ("", "   ", "9" * 65, f"978{NUL}0262033848"):
        assert (await c1.post(f"{API}/books/lookup", json={"isbn": bad})).status_code == 422, repr(bad)
    assert web.seen == []

    # Instance-wide rate limit applies across different users
    web.response = httpx.Response(200, json={})
    monkeypatch.setattr(books_api, "INSTANCE_RATE_LIMIT", 1)
    assert (await c1.post(f"{API}/books/lookup", json={"isbn": ISBN13})).status_code == 200
    assert (await c2.post(f"{API}/books/lookup", json={"isbn": ISBN13})).status_code == 429


async def test_book_create_over_limit_nul_and_whitespace_publisher(login, storage) -> None:
    _, c = await login("book-limits@example.com")

    # Over-limit / NUL inputs rejected with 422
    bad_cases = [
        {"title": "T" * 1001},
        {"publisher": "P" * 501},
        {"authors": [{"family": f"A{i}"} for i in range(501)]},
        {"authors": [{"family": "F" * 201}]},
        {"authors": [{"family": "Ok", "given": "G" * 201}]},
        {"authors": [{"family": ""}]},
        {"authors": [{"family": "Ok", "given": f"a{NUL}b"}]},
        {"tags": [f"t{i}" for i in range(31)]},
        {"tags": ["x" * 101]},
        {"tags": [f"t{NUL}ag"]},
    ]
    for over in bad_cases:
        r = await add_book(c, **over)
        assert r.status_code == 422, (over, r.status_code, r.text)

    # Nonexistent workspace_id -> 404
    assert (await add_book(c, workspace_id=str(uuid.uuid4()))).status_code == 404

    # Exact limits succeed: title=1000, publisher=500, year=1
    r1 = await add_book(c, ISBN13, title="T" * 1000, publisher="P" * 500, year=1)
    assert r1.status_code == 201, r1.text
    assert len(r1.json()["title"]) == 1000 and len(r1.json()["publisher"]) == 500 and r1.json()["year"] == 1

    # Whitespace-only publisher normalizes to None; year=9999 succeeds
    r2 = await add_book(c, ISBN13_CHECK0, title="Whitespace Pub", publisher="   \t  ", year=9999)
    assert r2.status_code == 201, r2.text
    assert r2.json()["publisher"] is None and r2.json()["year"] == 9999


async def test_book_pdf_attach_cross_workspace_viewer_and_duplicate_attach(
    login, resolver, storage, enqueued
) -> None:
    _, owner = await login("book-pdf-owner@example.com")
    viewer_user, viewer = await login("book-pdf-viewer@example.com")
    _, outsider = await login("book-pdf-outsider@example.com")
    shared = (await owner.post(f"{API}/workspaces", json={"name": "Book PDF Lab"})).json()
    await join_workspace(owner, viewer, shared["id"], viewer_user.email, role="viewer")

    book = (await add_book(owner, workspace_id=shared["id"])).json()
    pdf_bytes = make_pdf(["Chapter 1: Foundations"], pages=2)

    async def attach(c, paper_id, workspace_id=None):
        data = {"paper_id": paper_id}
        if workspace_id is not None:
            data["workspace_id"] = workspace_id
        return await c.post(
            f"{API}/papers/upload",
            files={"file": ("scan.pdf", pdf_bytes, "application/pdf")},
            data=data,
        )

    # Viewer and outsider cannot attach a PDF to the book (404)
    assert (await attach(viewer, book["id"], shared["id"])).status_code == 404
    assert (await attach(outsider, book["id"], shared["id"])).status_code == 404
    # Cross-workspace attach (owner's personal workspace pointing at shared workspace's book) -> 404
    assert (await attach(owner, book["id"])).status_code == 404

    # Owner attaches PDF to the book in shared workspace -> 201, stored under {year}/{isbn13}_{slug}.pdf
    r = await attach(owner, book["id"], shared["id"])
    assert r.status_code == 201, r.text
    attached = r.json()
    assert attached["has_pdf"] is True and attached["item_type"] == "book"
    assert attached["identifier_type"] == "isbn" and attached["identifier"] == ISBN13
    assert attached["relative_file_path"].startswith(f"2009/{ISBN13}_")
    assert attached["relative_file_path"].endswith(".pdf")

    # Second PDF attach to the same book -> 409
    assert (await attach(owner, book["id"], shared["id"])).status_code == 409

    # Trashed book cannot have a PDF attached (404)
    book2 = (await add_book(owner, ISBN13_CHECK0, title="Trashed Book", workspace_id=shared["id"])).json()
    assert (await owner.delete(f"{API}/papers/{book2['id']}")).status_code == 204
    assert (await attach(owner, book2["id"], shared["id"])).status_code == 404


async def test_book_venue_series_patch_limits_nul_and_cross_workspace_isolation(login, storage) -> None:
    _, owner = await login("book-iso-owner@example.com")
    viewer_user, viewer = await login("book-iso-viewer@example.com")
    _, other = await login("book-iso-other@example.com")
    shared = (await owner.post(f"{API}/workspaces", json={"name": "Shared Shelf"})).json()
    await join_workspace(owner, viewer, shared["id"], viewer_user.email, role="viewer")

    book = (await add_book(owner, workspace_id=shared["id"])).json()
    url = f"{API}/papers/{book['id']}"

    # Patching venue on a book renders series / T3 / collection-title across exports and bibliography
    r = await owner.patch(url, json={"venue": "LNCS"})
    assert r.status_code == 200, r.text
    assert "series = {LNCS}" in r.json()["bibtex"]
    ris = (await owner.get(f"{API}/export", params={"format": "ris", "workspace_id": shared["id"]})).text
    assert "TY  - BOOK\r\n" in ris and "T3  - LNCS\r\n" in ris
    (csl,) = (await owner.get(f"{API}/export", params={"format": "csljson", "workspace_id": shared["id"]})).json()
    assert csl["type"] == "book" and csl["collection-title"] == "LNCS"
    bib_resp = await owner.get(f"{API}/bibliography", params={"workspace_id": shared["id"]})
    assert bib_resp.status_code == 200 and "Introduction to Algorithms" in bib_resp.text

    # Over-limit & NUL patch inputs on book -> 422
    for bad in (
        {"publisher": f"MIT{NUL}Press"},
        {"venue": f"LN{NUL}CS"},
        {"title": f"Bad{NUL}Title"},
        {"publisher": "P" * 501},
        {"venue": "V" * 501},
        {"title": "T" * 1001},
    ):
        assert (await owner.patch(url, json=bad)).status_code == 422, bad

    # Assigning a collection from another workspace -> 422
    personal_ws = next(w["id"] for w in (await owner.get(f"{API}/workspaces")).json() if w["kind"] == "personal")
    other_col = (await owner.post(f"{API}/collections", json={"workspace_id": personal_ws, "name": "Personal"})).json()
    assert (await owner.patch(url, json={"collection_ids": [other_col["id"]]})).status_code == 422

    # Cross-workspace ISBN search isolation & NUL in q
    assert (await other.get(f"{API}/papers/light", params={"q": ISBN13})).json() == []
    assert (await other.get(f"{API}/papers/light", params={"q": ISBN10})).json() == []
    r_nul_q = await owner.get(f"{API}/papers/light", params={"q": f"978{NUL}0262033848", "workspace_id": shared["id"]})
    assert r_nul_q.status_code == 200 and [p["id"] for p in r_nul_q.json()] == [book["id"]]

    # Viewer can read/search/export/bibliography, cannot mutate/delete/restore/purge
    assert (await viewer.get(url)).status_code == 200
    assert [p["id"] for p in (await viewer.get(f"{API}/papers/light", params={"q": ISBN10, "workspace_id": shared["id"]})).json()] == [book["id"]]
    assert (await viewer.get(f"{API}/export", params={"format": "bibtex", "workspace_id": shared["id"]})).status_code == 200
    assert (await viewer.get(f"{API}/bibliography", params={"workspace_id": shared["id"]})).status_code == 200
    assert (await viewer.patch(url, json={"venue": "Hijack"})).status_code == 404
    assert (await viewer.delete(url)).status_code == 404
    assert (await owner.delete(url)).status_code == 204
    assert (await viewer.post(f"{url}/restore")).status_code == 404
    assert (await viewer.delete(f"{url}/permanent")).status_code == 404


# ------------------------------------------------------------------ API: Chapters & theses boundaries
async def test_metadata_only_identifier_item_type_override_and_permissions(login, resolver, pat_client) -> None:
    doi_paper = "10.1000/plain.1"
    doi_chap = "10.1000/chap.1"
    resolver.add(make_meta(identifier=doi_paper, title="Plain DOI Item", item_type=ItemType.paper))
    resolver.add(make_meta(identifier=doi_chap, title="Chapter DOI Item", item_type=ItemType.chapter))

    _, owner = await login("chap-id-owner@example.com")
    viewer_user, viewer = await login("chap-id-viewer@example.com")
    _, outsider = await login("chap-id-outsider@example.com")
    shared = (await owner.post(f"{API}/workspaces", json={"name": "Thesis Lab"})).json()
    await join_workspace(owner, viewer, shared["id"], viewer_user.email, role="viewer")

    # Override resolver's paper -> chapter
    r = await owner.post(
        f"{API}/papers/metadata-only",
        json={"identifier": doi_paper, "item_type": "chapter", "workspace_id": shared["id"]},
    )
    assert r.status_code == 201, r.text
    assert r.json()["item_type"] == "chapter" and r.json()["bibtex"].startswith("@incollection{")

    # Duplicate DOI chapter in same workspace -> 409
    dup = await owner.post(
        f"{API}/papers/metadata-only",
        json={"identifier": doi_paper, "item_type": "chapter", "workspace_id": shared["id"]},
    )
    assert dup.status_code == 409

    # Resolver returns chapter; omitting item_type keeps chapter
    r_keep = await owner.post(
        f"{API}/papers/metadata-only",
        json={"identifier": doi_chap, "workspace_id": shared["id"]},
    )
    assert r_keep.status_code == 201 and r_keep.json()["item_type"] == "chapter"

    # In another workspace (personal), explicitly overriding resolver's chapter -> paper works
    r_over = await owner.post(
        f"{API}/papers/metadata-only",
        json={"identifier": doi_chap, "item_type": "paper"},
    )
    assert r_over.status_code == 201 and r_over.json()["item_type"] == "paper"

    # item_type="book" via metadata-only is always 422
    assert (await owner.post(f"{API}/papers/metadata-only", json={"identifier": doi_paper, "item_type": "book"})).status_code == 422

    # Viewer and outsider cannot create chapters/theses in shared workspace (404); read-only PAT -> 403
    assert (
        await viewer.post(
            f"{API}/papers/metadata-only",
            json={"title": "Viewer Thesis", "item_type": "phdthesis", "workspace_id": shared["id"]},
        )
    ).status_code == 404
    assert (
        await outsider.post(
            f"{API}/papers/metadata-only",
            json={"title": "Outsider Chapter", "item_type": "chapter", "workspace_id": shared["id"]},
        )
    ).status_code == 404
    reader_pat = await pat_client(owner, scopes=("read:papers",))
    assert (
        await reader_pat.post(f"{API}/papers/metadata-only", json={"title": "PAT Chapter", "item_type": "chapter"})
    ).status_code == 403


async def test_chapter_and_thesis_duplicates_import_limits_nul_and_related_links(login, storage) -> None:
    _, owner = await login("chap-dup-owner@example.com")
    viewer_user, viewer = await login("chap-dup-viewer@example.com")
    _, outsider = await login("chap-dup-outsider@example.com")
    shared = (await owner.post(f"{API}/workspaces", json={"name": "Chapter Dup Lab"})).json()
    await join_workspace(owner, viewer, shared["id"], viewer_user.email, role="viewer")

    # Two manual chapters with identical title/authors/year in same workspace get distinct IDs & citekeys
    body = {
        "title": "Identical Chapter Title",
        "authors": [{"family": "Turing", "given": "Alan"}],
        "year": 2024,
        "venue": "Edited Volume",
        "item_type": "chapter",
        "workspace_id": shared["id"],
    }
    c1 = (await owner.post(f"{API}/papers/metadata-only", json=body)).json()
    c2 = (await owner.post(f"{API}/papers/metadata-only", json=body)).json()
    assert c1["id"] != c2["id"] and c1["identifier"] != c2["identifier"] and c1["citekey"] != c2["citekey"]
    assert c1["item_type"] == "chapter" and c2["item_type"] == "chapter"

    # BibTeX import persists chapter / phdthesis / mastersthesis; re-import matches without duplicating
    bib_payload = (
        "@incollection{imp_chap,\n  title = {Imported Chapter},\n  author = {Lee, Min},\n"
        "  booktitle = {Big Book},\n  year = {2022}\n}\n"
        "@phdthesis{imp_phd,\n  title = {Imported PhD},\n  author = {Smith, Alice},\n"
        "  school = {MIT},\n  year = {2023}\n}\n"
        "@mastersthesis{imp_ms,\n  title = {Imported MS},\n  author = {Sato, Yumi},\n"
        "  school = {Kyoto University},\n  year = {2024}\n}\n"
    ).encode("utf-8")
    r_imp1 = await owner.post(
        f"{API}/imports",
        files={"file": ("refs.bib", bib_payload, "application/x-bibtex")},
        data={"workspace_id": shared["id"]},
    )
    assert r_imp1.status_code == 200, r_imp1.text
    assert r_imp1.json()["new"] == 3 and r_imp1.json()["matched"] == 0
    light = (await owner.get(f"{API}/papers/light", params={"workspace_id": shared["id"]})).json()
    by_title = {p["title"]: p["item_type"] for p in light}
    assert by_title["Imported Chapter"] == "chapter"
    assert by_title["Imported PhD"] == "phdthesis"
    assert by_title["Imported MS"] == "mastersthesis"

    r_imp2 = await owner.post(
        f"{API}/imports",
        files={"file": ("refs.bib", bib_payload, "application/x-bibtex")},
        data={"workspace_id": shared["id"]},
    )
    assert r_imp2.status_code == 200 and r_imp2.json()["new"] == 0 and r_imp2.json()["matched"] == 3

    # Over-limit & NUL inputs for chapter/thesis -> 422
    for bad in (
        {"title": "T" * 1001, "item_type": "chapter"},
        {"title": "Ok", "venue": "V" * 501, "item_type": "phdthesis"},
        {"title": "Ok", "year": 0, "item_type": "mastersthesis"},
        {"title": "Ok", "year": 10000, "item_type": "chapter"},
        {"title": "Ok", "venue": f"Uni{NUL}versity", "item_type": "phdthesis"},
    ):
        assert (await owner.post(f"{API}/papers/metadata-only", json=bad)).status_code == 422, bad

    # Cross-workspace collection assignment on chapter -> 422
    personal_ws = next(w["id"] for w in (await owner.get(f"{API}/workspaces")).json() if w["kind"] == "personal")
    personal_col = (await owner.post(f"{API}/collections", json={"workspace_id": personal_ws, "name": "Mine"})).json()
    assert (await owner.patch(f"{API}/papers/{c1['id']}", json={"collection_ids": [personal_col["id"]]})).status_code == 422

    # Related links between book and chapter: same workspace succeeds; self / cross-workspace / viewer / outsider rejected
    shared_book = (await add_book(owner, workspace_id=shared["id"])).json()
    personal_book = (await add_book(owner, ISBN13_CHECK0, title="Personal Book")).json()
    assert (await owner.put(f"{API}/papers/{shared_book['id']}/related/{c1['id']}")).status_code == 200
    assert (await owner.put(f"{API}/papers/{shared_book['id']}/related/{shared_book['id']}")).status_code == 422
    assert (await owner.put(f"{API}/papers/{shared_book['id']}/related/{personal_book['id']}")).status_code == 422
    assert (await viewer.put(f"{API}/papers/{shared_book['id']}/related/{c2['id']}")).status_code == 404
    assert (await outsider.put(f"{API}/papers/{shared_book['id']}/related/{c2['id']}")).status_code == 404
