"""Tests for thesis (phdthesis / mastersthesis) and book chapter (chapter) item types."""

from __future__ import annotations

import json
import uuid

import pytest
from pydantic import ValidationError

from app.models.paper import IdentifierType, Paper, PaperStatus
from app.schemas.metadata import Author, PaperMetadata
from app.schemas.paper import MetadataOnlyIn, PaperPatch
from app.services import export as ex
from app.services import ingest
from app.services.csl import LOCALES, STYLES, format_entries
from app.services.import_apply import to_metadata
from app.services.importers import bibtex as bibtex_imp
from app.services.importers import csljson as csljson_imp
from app.services.importers import ris as ris_imp
from app.services.importers import zotero_rdf as zotero_imp
from app.services.metadata import crossref
from app.services.metadata.bibtex import make_bibtex
from app.services.metadata.item_types import item_type_from_bibtex, normalize_item_type

API = "/api/v1"


# ------------------------------------------------------------------ normalization & inference
@pytest.mark.parametrize(
    ("raw", "hint", "expected"),
    [
        ("incollection", None, "chapter"),
        ("inbook", None, "chapter"),
        ("book-chapter", None, "chapter"),
        ("book-section", None, "chapter"),
        ("book-part", None, "chapter"),
        ("bookSection", None, "chapter"),
        ("CHAP", None, "chapter"),
        ("SECT", None, "chapter"),
        ("chapter", None, "chapter"),
        ("phdthesis", None, "phdthesis"),
        ("dissertation", None, "phdthesis"),
        ("thesis", None, "phdthesis"),
        ("THES", None, "phdthesis"),
        ("thesis", "Doctoral dissertation", "phdthesis"),
        ("mastersthesis", None, "mastersthesis"),
        ("thesis", "Master's thesis", "mastersthesis"),
        ("thesis", "mathesis", "mastersthesis"),
        ("THES", "M.Sc. Thesis", "mastersthesis"),
        ("thesis", "修士論文", "mastersthesis"),
        ("article", None, "paper"),
        ("inproceedings", None, "paper"),
        ("book", None, "paper"),
        (None, None, "paper"),
        ("", None, "paper"),
    ],
)
def test_normalize_item_type(raw: str | None, hint: str | None, expected: str) -> None:
    assert normalize_item_type(raw, hint=hint) == expected


def test_item_type_from_bibtex() -> None:
    assert item_type_from_bibtex(None) == "paper"
    assert item_type_from_bibtex("") == "paper"
    assert item_type_from_bibtex("@article{k,\n  title={T}\n}") == "paper"
    assert item_type_from_bibtex("@incollection{k,\n  title={T}\n}") == "chapter"
    assert item_type_from_bibtex("@INBOOK{k,\n  title={T}\n}") == "chapter"
    assert item_type_from_bibtex("@phdthesis{k,\n  title={T}\n}") == "phdthesis"
    assert item_type_from_bibtex("@mastersthesis{k,\n  title={T}\n}") == "mastersthesis"
    assert item_type_from_bibtex("@thesis{k,\n  title={T},\n  type={Master's thesis}\n}") == "mastersthesis"
    assert item_type_from_bibtex("@thesis{k,\n  title={T},\n  type={PhD thesis}\n}") == "phdthesis"
    # Leading @string definitions are skipped
    with_string = '@string{mit = "MIT"}\n@phdthesis{k,\n  title={T},\n  school=mit\n}\n'
    assert item_type_from_bibtex(with_string) == "phdthesis"


# ------------------------------------------------------------------ BibTeX generation
def _meta(**kw) -> PaperMetadata:
    base = dict(
        identifier="10.1007/978-3-030-58452-8_13",
        identifier_type=IdentifierType.doi,
        doi="10.1007/978-3-030-58452-8_13",
        title="Scalable Routing in Data Centers",
        authors=[Author(family="Turing", given="Alan")],
        year=2024,
        venue="Handbook of Networking",
        source="manual",
    )
    base.update(kw)
    return PaperMetadata(**base)


def test_make_bibtex_chapter_and_theses() -> None:
    chap = make_bibtex(_meta(item_type="chapter"), "turing2024scalable")
    assert chap.startswith("@incollection{turing2024scalable,")
    assert "booktitle = {Handbook of Networking}" in chap
    assert "journal =" not in chap
    assert "doi = {10.1007/978-3-030-58452-8_13}" in chap
    assert item_type_from_bibtex(chap) == "chapter"

    phd = make_bibtex(
        _meta(identifier="BF-1", identifier_type=IdentifierType.internal, doi=None, venue="MIT", item_type="phdthesis"),
        "turing2024phd",
    )
    assert phd.startswith("@phdthesis{turing2024phd,")
    assert "school = {MIT}" in phd
    assert "journal =" not in phd
    assert item_type_from_bibtex(phd) == "phdthesis"

    ms = make_bibtex(
        _meta(
            identifier="BF-2",
            identifier_type=IdentifierType.internal,
            doi=None,
            venue="University of Tokyo",
            item_type="mastersthesis",
        ),
        "turing2024ms",
    )
    assert ms.startswith("@mastersthesis{turing2024ms,")
    assert "school = {University of Tokyo}" in ms
    assert item_type_from_bibtex(ms) == "mastersthesis"


# ------------------------------------------------------------------ Export (BibTeX / RIS / CSL JSON)
def _rec(**kw) -> ex.ExportRecord:
    base = dict(
        identifier="BF-1",
        identifier_type=IdentifierType.internal,
        title="Formal Methods in Networks",
        authors=[Author(family="Hopper", given="Grace")],
        citekey="hopper2024formal",
        year=2024,
        venue="Systems Handbook",
    )
    base.update(kw)
    return ex.ExportRecord(**base)


def test_export_chapter_ris_and_csl() -> None:
    rec = _rec(item_type="chapter", doi="10.1007/978-1-2_3")
    bib = ex.to_bibtex([rec])
    assert bib.startswith("@incollection{hopper2024formal,")
    assert "booktitle = {Systems Handbook}" in bib

    ris = ex.to_ris([rec]).splitlines()
    assert ris[0] == "TY  - CHAP"
    assert "T2  - Systems Handbook" in ris
    assert not any(line.startswith("JO  -") for line in ris)

    [csl] = json.loads(ex.to_csl_json([rec]))
    assert csl["type"] == "chapter"
    assert csl["container-title"] == "Systems Handbook"
    assert "publisher" not in csl


def test_export_theses_ris_and_csl() -> None:
    phd = _rec(item_type="phdthesis", venue="ETH Zurich")
    ms = _rec(item_type="mastersthesis", venue="Kyoto University", citekey="hopper2024ms")

    phd_ris = ex.to_ris([phd]).splitlines()
    assert phd_ris[0] == "TY  - THES"
    assert "PB  - ETH Zurich" in phd_ris
    assert not any(line.startswith("JO  -") for line in phd_ris)

    phd_csl, ms_csl = json.loads(ex.to_csl_json([phd, ms]))
    assert phd_csl["type"] == "thesis"
    assert phd_csl["publisher"] == "ETH Zurich"
    assert phd_csl["genre"] == "Doctoral dissertation"
    assert "container-title" not in phd_csl

    assert ms_csl["type"] == "thesis"
    assert ms_csl["publisher"] == "Kyoto University"
    assert ms_csl["genre"] == "Master's thesis"


def test_export_infers_item_type_from_stored_bibtex() -> None:
    stored = "@phdthesis{k,\n  title = {Formal Methods in Networks},\n  school = {MIT},\n  year = {2024}\n}\n"
    rec = _rec(venue="MIT", bibtex=stored)  # item_type left as None
    assert ex.to_ris([rec]).startswith("TY  - THES\r\n")
    [csl] = ex.to_csl_items([rec])
    assert csl["type"] == "thesis" and csl["publisher"] == "MIT"


# ------------------------------------------------------------------ CSL formatting (all styles & locales)
@pytest.mark.parametrize("style", list(STYLES))
@pytest.mark.parametrize("locale", list(LOCALES))
def test_csl_formats_chapter_and_theses(style: str, locale: str) -> None:
    records = [
        _rec(citekey="chap1", item_type="chapter", venue="Modern Networking Book", doi="10.1007/978-1-2_3"),
        _rec(citekey="phd1", item_type="phdthesis", venue="MIT"),
        _rec(citekey="ms1", item_type="mastersthesis", venue="Stanford University"),
    ]
    csl_items = ex.to_csl_items(records)
    text_out = format_entries(csl_items, style, "text", locale)
    html_out = format_entries(csl_items, style, "html", locale)
    assert len(text_out) == 3 and all(s.strip() for s in text_out)
    assert len(html_out) == 3 and all(s.strip() for s in html_out)


# ------------------------------------------------------------------ Importers
def test_bibtex_importer_thesis_school_and_chapter() -> None:
    src = """
@phdthesis{smith2023phd,
  title = {Verified Routing},
  author = {Smith, Alice},
  school = {MIT},
  year = {2023}
}
@mastersthesis{tanaka2024ms,
  title = {Fast Packet Parsing},
  author = {Tanaka, Ken},
  school = {University of Tokyo},
  year = {2024}
}
@incollection{lee2022chap,
  title = {Optical Switching},
  author = {Lee, Min},
  booktitle = {Handbook of Optics},
  year = {2022}
}
"""
    parsed = bibtex_imp.parse(src)
    assert len(parsed.items) == 3
    phd, ms, chap = parsed.items
    assert phd.venue == "MIT" and to_metadata(phd).item_type == "phdthesis"
    assert ms.venue == "University of Tokyo" and to_metadata(ms).item_type == "mastersthesis"
    assert chap.venue == "Handbook of Optics" and to_metadata(chap).item_type == "chapter"


def test_ris_importer_chapter_and_theses() -> None:
    src = (
        "TY  - CHAP\nTI  - Chapter One\nAU  - Doe, Jane\nPY  - 2022\nT2  - Collected Essays\nER  - \n\n"
        "TY  - THES\nTI  - Doctoral Work\nAU  - Roe, John\nPY  - 2023\nPB  - Oxford University\nER  - \n\n"
        "TY  - THES\nTI  - Master Work\nAU  - Sato, Yumi\nPY  - 2024\nPB  - Osaka University\nM3  - Master's thesis\nER  - \n"
    )
    parsed = ris_imp.parse(src)
    assert len(parsed.items) == 3
    chap, phd, ms = parsed.items
    assert chap.venue == "Collected Essays" and to_metadata(chap).item_type == "chapter"
    assert phd.venue == "Oxford University" and to_metadata(phd).item_type == "phdthesis"
    assert ms.venue == "Osaka University" and to_metadata(ms).item_type == "mastersthesis"


def test_csljson_importer_chapter_and_theses() -> None:
    payload = json.dumps([
        {
            "id": "c1",
            "type": "chapter",
            "title": "Routing Chapter",
            "container-title": "Network Book",
            "issued": {"date-parts": [[2021]]},
        },
        {
            "id": "t1",
            "type": "thesis",
            "title": "My Dissertation",
            "publisher": "Cambridge University",
            "genre": "Doctoral dissertation",
            "issued": {"date-parts": [[2022]]},
        },
        {
            "id": "t2",
            "type": "thesis",
            "title": "My Master Thesis",
            "publisher": "Waseda University",
            "genre": "Master's thesis",
            "issued": {"date-parts": [[2023]]},
        },
    ])
    parsed = csljson_imp.parse(payload)
    assert len(parsed.items) == 3
    chap, phd, ms = parsed.items
    assert chap.venue == "Network Book" and to_metadata(chap).item_type == "chapter"
    assert phd.venue == "Cambridge University" and to_metadata(phd).item_type == "phdthesis"
    assert ms.venue == "Waseda University" and to_metadata(ms).item_type == "mastersthesis"


def test_zotero_rdf_importer_book_section_and_thesis() -> None:
    rdf = """<?xml version="1.0" encoding="utf-8"?>
<rdf:RDF
 xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
 xmlns:z="http://www.zotero.org/namespaces/export#"
 xmlns:dc="http://purl.org/dc/elements/1.1/"
 xmlns:dcterms="http://purl.org/dc/terms/"
 xmlns:bib="http://purl.org/net/biblio#"
 xmlns:foaf="http://xmlns.com/foaf/0.1/">
  <bib:BookSection rdf:about="#item_1">
    <z:itemType>bookSection</z:itemType>
    <dc:title>A Book Chapter</dc:title>
    <dc:date>2021</dc:date>
    <dcterms:isPartOf>
      <bib:Book>
        <dc:title>Edited Volume</dc:title>
      </bib:Book>
    </dcterms:isPartOf>
  </bib:BookSection>
  <bib:Thesis rdf:about="#item_2">
    <z:itemType>thesis</z:itemType>
    <z:type>Master's thesis</z:type>
    <dc:title>A Master Thesis</dc:title>
    <dc:date>2024</dc:date>
    <dc:publisher>
      <foaf:Organization>
        <foaf:name>Kyoto University</foaf:name>
      </foaf:Organization>
    </dc:publisher>
  </bib:Thesis>
</rdf:RDF>
"""
    parsed = zotero_imp.parse(rdf)
    assert len(parsed.items) == 2
    chap, ms = parsed.items
    assert chap.venue == "Edited Volume" and to_metadata(chap).item_type == "chapter"
    assert ms.venue == "Kyoto University" and to_metadata(ms).item_type == "mastersthesis"


# ------------------------------------------------------------------ Crossref
def test_crossref_book_chapter_and_dissertation() -> None:
    chap = crossref.to_metadata({
        "DOI": "10.1007/978-3-030-58452-8_13",
        "type": "book-chapter",
        "title": ["Deep Routing"],
        "container-title": ["Computer Networks"],
        "issued": {"date-parts": [[2020]]},
    })
    assert chap is not None and chap.item_type == "chapter" and chap.venue == "Computer Networks"

    diss = crossref.to_metadata({
        "DOI": "10.1234/diss.1",
        "type": "dissertation",
        "title": ["A Doctoral Thesis"],
        "institution": [{"name": "MIT"}],
        "issued": {"date-parts": [[2023]]},
    })
    assert diss is not None and diss.item_type == "phdthesis" and diss.venue == "MIT"

    diss_pub = crossref.to_metadata({
        "DOI": "10.1234/diss.2",
        "type": "dissertation",
        "title": ["Another Thesis"],
        "publisher": "Stanford University",
        "issued": {"date-parts": [[2024]]},
    })
    assert diss_pub is not None and diss_pub.item_type == "phdthesis" and diss_pub.venue == "Stanford University"


# ------------------------------------------------------------------ ingest.regenerate_bibtex & schema validation
def test_regenerate_bibtex_preserves_and_switches_item_type() -> None:
    paper = Paper(
        id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        identifier="BF-1",
        identifier_type=IdentifierType.internal,
        citekey="smith2024thesis",
        title="Original Title",
        authors=[{"family": "Smith", "given": "Alice"}],
        year=2024,
        venue="MIT",
        bibtex="@phdthesis{smith2024thesis,\n  title = {Original Title},\n  school = {MIT}\n}\n",
        status=PaperStatus.wishlist,
        has_pdf=False,
    )
    paper.title = "Updated Title"
    ingest.regenerate_bibtex(paper)
    assert paper.bibtex is not None
    assert paper.bibtex.startswith("@phdthesis{smith2024thesis,")
    assert "school = {MIT}" in paper.bibtex

    ingest.regenerate_bibtex(paper, item_type="chapter")
    assert paper.bibtex.startswith("@incollection{smith2024thesis,")
    assert "booktitle = {MIT}" in paper.bibtex

    ingest.regenerate_bibtex(paper, item_type="mastersthesis")
    assert paper.bibtex.startswith("@mastersthesis{smith2024thesis,")
    assert "school = {MIT}" in paper.bibtex


def test_schema_validation() -> None:
    assert PaperPatch(item_type="chapter").item_type == "chapter"
    assert MetadataOnlyIn(title="T", item_type="phdthesis").item_type == "phdthesis"
    with pytest.raises(ValidationError):
        PaperPatch(item_type=None)
    with pytest.raises(ValidationError):
        PaperPatch(item_type="unknown")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        MetadataOnlyIn(title="T", item_type="book")  # type: ignore[arg-type]


# ------------------------------------------------------------------ API end-to-end (requires Postgres in CI)
async def test_api_thesis_and_chapter_lifecycle(login) -> None:
    _, c = await login("thesis@example.com")

    # Create a PhD thesis manually
    r = await c.post(
        f"{API}/papers/metadata-only",
        json={
            "title": "Scalable Verification",
            "authors": [{"family": "Ada", "given": "Lovelace"}],
            "year": 2024,
            "venue": "MIT",
            "item_type": "phdthesis",
        },
    )
    assert r.status_code == 201, r.text
    paper = r.json()
    assert paper["item_type"] == "phdthesis"
    assert paper["bibtex"].startswith("@phdthesis{")
    assert "school = {MIT}" in paper["bibtex"]

    # Light list returns item_type
    light = (await c.get(f"{API}/papers/light")).json()
    assert len(light) == 1 and light[0]["item_type"] == "phdthesis"

    # PATCH title preserves phdthesis
    patched = (await c.patch(f"{API}/papers/{paper['id']}", json={"title": "Scalable Verification v2"})).json()
    assert patched["item_type"] == "phdthesis"
    assert patched["bibtex"].startswith("@phdthesis{")

    # PATCH item_type switches to chapter (@incollection + booktitle)
    switched = (
        await c.patch(
            f"{API}/papers/{paper['id']}",
            json={"item_type": "chapter", "venue": "Handbook of Verification"},
        )
    ).json()
    assert switched["item_type"] == "chapter"
    assert switched["bibtex"].startswith("@incollection{")
    assert "booktitle = {Handbook of Verification}" in switched["bibtex"]

    # Export RIS and CSL JSON reflect chapter
    ris = (await c.get(f"{API}/export", params={"format": "ris"})).text
    assert ris.startswith("TY  - CHAP") and "T2  - Handbook of Verification" in ris
    csl = (await c.get(f"{API}/export", params={"format": "csljson"})).json()
    assert len(csl) == 1 and csl[0]["type"] == "chapter" and csl[0]["container-title"] == "Handbook of Verification"


# ------------------------------------------------------------------ boundaries (#151)
async def test_api_item_type_switch_back_to_paper_and_all_exports(login) -> None:
    _, c = await login("thesis-switch@example.com")
    r = await c.post(
        f"{API}/papers/metadata-only",
        json={"title": "Packet Parsing", "authors": [{"family": "Sato", "given": "Yumi"}], "year": 2024,
              "venue": "Osaka University", "item_type": "mastersthesis"},
    )
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    url = f"{API}/papers/{pid}"

    bib = (await c.get(f"{API}/export", params={"format": "bibtex"})).text
    assert bib.startswith("@mastersthesis{") and "school = {Osaka University}" in bib
    ris = (await c.get(f"{API}/export", params={"format": "ris"})).text
    assert ris.startswith("TY  - THES") and "PB  - Osaka University" in ris
    (csl,) = (await c.get(f"{API}/export", params={"format": "csljson"})).json()
    assert csl["type"] == "thesis" and csl["genre"] == "Master's thesis"

    # a PATCH that does not touch bibliographic fields keeps the stored type
    kept = (await c.patch(url, json={"tags": ["thesis"], "status": "reading"})).json()
    assert kept["item_type"] == "mastersthesis" and kept["bibtex"].startswith("@mastersthesis{")
    # same value again is a no-op on the type
    same = (await c.patch(url, json={"item_type": "mastersthesis"})).json()
    assert same["item_type"] == "mastersthesis" and same["bibtex"].startswith("@mastersthesis{")

    # back to a plain paper: every export format follows (no leftover THES / thesis / school)
    back = (await c.patch(url, json={"item_type": "paper"})).json()
    assert back["item_type"] == "paper"
    assert back["bibtex"].startswith("@article{") and "school =" not in back["bibtex"]
    bib = (await c.get(f"{API}/export", params={"format": "bibtex"})).text
    assert bib.startswith("@article{") and "journal = {Osaka University}" in bib and "school" not in bib
    ris = (await c.get(f"{API}/export", params={"format": "ris"})).text
    assert ris.startswith("TY  - JOUR") and "JO  - Osaka University" in ris
    (csl,) = (await c.get(f"{API}/export", params={"format": "csljson"})).json()
    assert csl["type"] == "article-journal" and "genre" not in csl
    # and a later unrelated bibliographic PATCH does not resurrect the old type
    again = (await c.patch(url, json={"title": "Packet Parsing Revisited"})).json()
    assert again["item_type"] == "paper" and again["bibtex"].startswith("@article{")

    # invalid values are rejected and leave the paper alone
    for value in ("book", "thesis", "incollection", None, ""):
        assert (await c.patch(url, json={"item_type": value})).status_code == 422, value
    assert (await c.get(url)).json()["item_type"] == "paper"
    for value in ("book", "thesis", ""):
        r = await c.post(f"{API}/papers/metadata-only", json={"title": "Bad", "item_type": value})
        assert r.status_code == 422, value


async def test_api_chapter_without_venue_and_item_type_permissions(login) -> None:
    from tests.helpers import join_workspace

    _, owner = await login("chap-owner@example.com")
    viewer_user, viewer = await login("chap-viewer@example.com")
    _, outsider = await login("chap-outsider@example.com")
    ws = (await owner.post(f"{API}/workspaces", json={"name": "Chapter Lab"})).json()
    await join_workspace(owner, viewer, ws["id"], viewer_user.email, "viewer")

    r = await owner.post(
        f"{API}/papers/metadata-only",
        json={"title": "Lonely Chapter", "item_type": "chapter", "workspace_id": ws["id"]},
    )
    assert r.status_code == 201, r.text
    chap = r.json()
    assert chap["item_type"] == "chapter" and chap["bibtex"].startswith("@incollection{")
    assert "booktitle" not in chap["bibtex"]
    ris = (await owner.get(f"{API}/export", params={"format": "ris", "workspace_id": ws["id"]})).text
    assert ris.startswith("TY  - CHAP") and "T2  -" not in ris
    (csl,) = (await owner.get(f"{API}/export", params={"format": "csljson", "workspace_id": ws["id"]})).json()
    assert csl["type"] == "chapter" and "container-title" not in csl

    url = f"{API}/papers/{chap['id']}"
    assert (await viewer.patch(url, json={"item_type": "phdthesis"})).status_code == 404
    assert (await outsider.patch(url, json={"item_type": "phdthesis"})).status_code == 404
    assert (await owner.get(url)).json()["item_type"] == "chapter"

    # trashed: item_type cannot be switched, export skips it; restore keeps the type
    assert (await owner.delete(url)).status_code == 204
    assert (await owner.patch(url, json={"item_type": "phdthesis"})).status_code == 404
    assert (await owner.get(f"{API}/export", params={"format": "csljson", "workspace_id": ws["id"]})).json() == []
    restored = await owner.post(f"{url}/restore")
    assert restored.status_code == 200 and restored.json()["item_type"] == "chapter"
    assert restored.json()["bibtex"].startswith("@incollection{")
