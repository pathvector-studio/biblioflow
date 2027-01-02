"""Re-ingesting a paper with the same DOI merges onto the existing paper, filling only missing metadata."""

import uuid

from app.db.session import get_sessionmaker
from app.models.paper import IdentifierType, Paper
from app.schemas.metadata import Author, PaperMetadata
from app.services.ingest import fill_missing_metadata, make_bibtex, meta_from_paper
from tests.pdfgen import make_pdf

API = "/api/v1"
DOI = "10.1145/3651890"


def _paper_obj(**kw) -> Paper:
    defaults = dict(
        id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        identifier="BF-1234567890",
        identifier_type=IdentifierType.internal,
        doi=DOI,
        arxiv_id=None,
        citekey="key2024",
        title="Untitled",
        authors=[],
        year=None,
        venue=None,
        publisher=None,
        abstract=None,
        bibtex=None,
    )
    defaults.update(kw)
    return Paper(**defaults)


def _incoming_meta(**kw) -> PaperMetadata:
    defaults = dict(
        identifier=DOI,
        identifier_type=IdentifierType.doi,
        doi=DOI,
        arxiv_id="2405.12345",
        title="Scalable BGP Routing in Clos Fabrics",
        authors=[Author(family="Smith", given="Alice")],
        year=2024,
        venue="SIGCOMM",
        publisher="ACM",
        abstract="An abstract.",
        source="crossref",
    )
    defaults.update(kw)
    return PaperMetadata(**defaults)


# ------------------------------------------------------------------ unit
def test_fill_missing_metadata_fills_empty_fields_and_updates_generated_bibtex():
    paper = _paper_obj()
    paper.bibtex = make_bibtex(meta_from_paper(paper), paper.citekey)
    meta = _incoming_meta()

    assert fill_missing_metadata(paper, meta) is True
    assert paper.title == "Scalable BGP Routing in Clos Fabrics"
    assert paper.authors == [{"family": "Smith", "given": "Alice"}]
    assert paper.year == 2024
    assert paper.venue == "SIGCOMM"
    assert paper.publisher == "ACM"
    assert paper.abstract == "An abstract."
    assert paper.arxiv_id == "2405.12345"
    assert "Scalable BGP Routing in Clos Fabrics" in paper.bibtex and "2024" in paper.bibtex


def test_fill_missing_metadata_never_overwrites_existing_or_user_edits():
    custom_bib = "@article{key2024,\n  title = {User Custom},\n  note = {keep me}\n}"
    paper = _paper_obj(
        title="My Edited Title",
        authors=[{"family": "Edited", "given": "User"}],
        year=1999,
        venue="My Venue",
        publisher="My Pub",
        abstract="My abstract",
        doi=DOI,
        arxiv_id="1901.00001",
        bibtex=custom_bib,
    )
    assert fill_missing_metadata(paper, _incoming_meta()) is False
    assert paper.title == "My Edited Title"
    assert paper.authors == [{"family": "Edited", "given": "User"}]
    assert paper.year == 1999
    assert paper.venue == "My Venue"
    assert paper.publisher == "My Pub"
    assert paper.abstract == "My abstract"
    assert paper.doi == DOI
    assert paper.arxiv_id == "1901.00001"
    assert paper.bibtex == custom_bib


def test_fill_missing_metadata_preserves_custom_bibtex_when_filling_partial_fields():
    custom_bib = "@article{key2024,\n  title = {User Custom},\n  pages = {1--10}\n}"
    paper = _paper_obj(title="My Edited Title", year=None, authors=[], bibtex=custom_bib)

    assert fill_missing_metadata(paper, _incoming_meta()) is True
    assert paper.title == "My Edited Title"
    assert paper.year == 2024
    assert paper.authors == [{"family": "Smith", "given": "Alice"}]
    assert paper.bibtex == custom_bib


def test_fill_missing_metadata_does_not_replace_untitled_with_untitled():
    paper = _paper_obj(title="Untitled")
    meta = _incoming_meta(title="Untitled", authors=[], year=None, venue=None, publisher=None, abstract=None, arxiv_id=None)
    assert fill_missing_metadata(paper, meta) is False
    assert paper.title == "Untitled"


# ------------------------------------------------------------------ API integration
async def test_bib_reimport_same_doi_fills_only_missing_metadata(login):
    _, c = await login("a@example.com")
    # Existing paper has a user-edited title and year, but no authors/venue/abstract, and a mixed-case DOI.
    created = (
        await c.post(f"{API}/papers/metadata-only", json={"title": "User Edited Title", "year": 2021, "tags": ["mine"]})
    ).json()
    assert (await c.patch(f"{API}/papers/{created['id']}", json={"notes_md": "my note"})).status_code == 200
    async with get_sessionmaker()() as db:
        row = await db.get(Paper, uuid.UUID(created["id"]))
        row.doi = "10.1038/NATURE14539"
        await db.commit()

    bib = (
        b"@article{lecun2015,\n"
        b"  title = {Deep learning},\n"
        b"  author = {LeCun, Yann and Bengio, Yoshua},\n"
        b"  year = {2015},\n"
        b"  journal = {Nature},\n"
        b"  abstract = {Deep learning allows computational models.},\n"
        b"  doi = {10.1038/nature14539},\n"
        b"  keywords = {imported}\n"
        b"}\n"
    )
    r = await c.post(f"{API}/imports", files={"file": ("reimport.bib", bib, "application/octet-stream")})
    assert r.status_code == 200, r.text
    assert r.json()["new"] == 0 and r.json()["matched"] == 1

    rows = (await c.get(f"{API}/papers/light")).json()
    assert len(rows) == 1
    d = (await c.get(f"{API}/papers/{created['id']}")).json()
    # User-edited / existing fields preserved:
    assert d["title"] == "User Edited Title"
    assert d["year"] == 2021
    assert d["notes_md"] == "my note"
    assert sorted(d["tags"]) == ["imported", "mine"]
    # Missing fields filled:
    assert d["authors"] == [{"family": "LeCun", "given": "Yann"}, {"family": "Bengio", "given": "Yoshua"}]
    assert d["venue"] == "Nature"
    assert d["abstract"] == "Deep learning allows computational models."


async def test_bib_reimport_same_doi_fills_placeholder_untitled_title(login):
    _, c = await login("a@example.com")
    created = (await c.post(f"{API}/papers/metadata-only", json={"title": "Untitled"})).json()
    async with get_sessionmaker()() as db:
        row = await db.get(Paper, uuid.UUID(created["id"]))
        row.doi = DOI
        await db.commit()

    bib = (
        f"@article{{k, title={{Resolved Real Title}}, author={{Doe, Jane}}, year={{2023}}, doi={{{DOI}}}}}\n".encode()
    )
    r = await c.post(f"{API}/imports", files={"file": ("fill.bib", bib, "application/octet-stream")})
    assert r.status_code == 200, r.text
    assert r.json()["matched"] == 1

    d = (await c.get(f"{API}/papers/{created['id']}")).json()
    assert d["title"] == "Resolved Real Title"
    assert d["year"] == 2023
    assert d["authors"] == [{"family": "Doe", "given": "Jane"}]


async def test_pdf_upload_same_doi_matches_existing_and_fills_only_missing_metadata(login, resolver, storage, enqueued):
    _, c = await login("a@example.com")
    resolver.add(
        _incoming_meta(
            title="Resolved Paper Title",
            arxiv_id=None,
            abstract="Resolved abstract.",
        )
    )
    # Wishlist paper created manually (internal BF- identifier) with a mixed-case DOI and user-edited title,
    # missing authors, year, venue, and abstract.
    w = (await c.post(f"{API}/papers/metadata-only", json={"title": "My Custom Title", "tags": ["keep"]})).json()
    assert (await c.patch(f"{API}/papers/{w['id']}", json={"notes_md": "user note"})).status_code == 200
    async with get_sessionmaker()() as db:
        row = await db.get(Paper, uuid.UUID(w["id"]))
        row.doi = DOI.upper()
        await db.commit()

    r = await c.post(
        f"{API}/papers/upload",
        files={"file": ("paper.pdf", make_pdf(["Resolved Paper Title", f"DOI: {DOI}"]), "application/pdf")},
        data={"identifier": DOI},
    )
    assert r.status_code == 201, r.text
    p = r.json()
    assert p["id"] == w["id"]
    assert p["has_pdf"] is True
    assert p["status"] == "unread"
    assert (await c.get(f"{API}/papers/light")).headers["X-Total-Count"] == "1"
    # Existing / user-edited fields preserved:
    assert p["title"] == "My Custom Title"
    assert p["notes_md"] == "user note"
    assert p["tags"] == ["keep"]
    # Missing fields filled from resolved metadata:
    assert p["authors"] == [{"family": "Smith", "given": "Alice"}]
    assert p["year"] == 2024
    assert p["venue"] == "SIGCOMM"
    assert p["abstract"] == "Resolved abstract."
    assert p["relative_file_path"].startswith("2024/")
