import json

from app.models.paper import IdentifierType
from app.schemas.metadata import Author
from app.services import export as ex


def rec(**kw):
    base = dict(
        identifier="2405.12345", identifier_type=IdentifierType.arxiv, title="Scalable BGP & 100% fabrics_v2",
        authors=[Author(family="Müller", given="Zoë"), Author(family="Chan")], citekey="muller2024scalable",
        arxiv_id="2405.12345", year=2024, abstract="An abstract.\nSecond line.",
    )
    base.update(kw)
    return ex.ExportRecord(**base)


def test_bibtex_generated_escapes_latex_and_keeps_unicode():
    out = ex.to_bibtex([rec()])
    assert out.startswith("@misc{muller2024scalable,")
    assert r"Scalable BGP \& 100\% fabrics\_v2" in out
    assert "Müller, Zoë and Chan" in out
    assert "eprint = {2405.12345}" in out


def test_bibtex_stored_entry_gets_current_citekey():
    stored = "@article{oldkey,\n  title = {T},\n  volume = {3}\n}\n"
    out = ex.to_bibtex([rec(bibtex=stored, citekey="newkey")])
    assert out.startswith("@article{newkey,") and "volume = {3}" in out and "oldkey" not in out


def test_citekeys_unique_and_stable():
    recs = [rec(), rec(identifier="x", identifier_type=IdentifierType.internal), rec(bibtex="@misc{muller2024scalable,\n}")]
    keys = ex.unique_keys(recs)
    assert keys == ["muller2024scalable", "muller2024scalablea", "muller2024scalableb"]
    out = ex.to_bibtex(recs)
    for k in keys:
        assert f"{{{k}," in out
    assert len(set(ex.unique_keys([rec(citekey=None)] * 3))) == 3


def test_missing_citekey_falls_back_to_generated():
    assert ex.unique_keys([rec(citekey=None)]) == ["muller2024scalable"]


def test_many_collisions_use_multi_letter_suffix():
    keys = ex.unique_keys([rec() for _ in range(28)])
    assert keys[26] == "muller2024scalablez" and keys[27] == "muller2024scalableaa" and len(set(keys)) == 28


def test_ris():
    out = ex.to_ris([rec(doi="10.1/x", venue="Journal", identifier_type=IdentifierType.doi, arxiv_id=None)])
    lines = out.splitlines()
    assert lines[0] == "TY  - JOUR" and "ID  - muller2024scalable" in lines
    assert "AU  - Müller, Zoë" in lines and "AU  - Chan" in lines
    assert "PY  - 2024" in lines and "JO  - Journal" in lines and "DO  - 10.1/x" in lines
    assert "UR  - https://doi.org/10.1/x" in lines
    assert "AB  - An abstract. Second line." in lines
    assert "ER  - " in lines


def test_ris_arxiv_url():
    assert "UR  - https://arxiv.org/abs/2405.12345" in ex.to_ris([rec()])


def test_csl_json_structure():
    other = rec(year=None, authors=[], identifier_type=IdentifierType.doi, arxiv_id=None, doi="10.1/y", venue="V")
    a, b = json.loads(ex.to_csl_json([rec(), other]))
    assert a["id"] == "muller2024scalable" and a["type"] == "article" and a["title"].startswith("Scalable")
    assert a["author"] == [{"family": "Müller", "given": "Zoë"}, {"family": "Chan"}]
    assert a["issued"] == {"date-parts": [[2024]]}
    assert a["URL"] == "https://arxiv.org/abs/2405.12345" and a["abstract"].startswith("An abstract")
    assert b["type"] == "article-journal" and b["DOI"] == "10.1/y" and b["container-title"] == "V"
    assert "issued" not in b and b["author"] == [] and b["id"] != a["id"]


def test_zotero_rdf_empty():
    from defusedxml.ElementTree import fromstring

    xml = ex.render("zotero_rdf", [])
    assert xml.startswith('<?xml version="1.0" encoding="UTF-8"?>')
    root = fromstring(xml.encode("utf-8"), forbid_dtd=True)
    assert root.tag.endswith("}RDF") and len(list(root)) == 0


def test_zotero_rdf_roundtrip_metadata_tags_collections_notes_attachments():
    from app.models.paper import ItemType
    from app.services.import_apply import to_metadata
    from app.services.importers import parse_file

    article = rec(
        identifier="10.4100/clos",
        identifier_type=IdentifierType.doi,
        doi="10.4100/clos",
        arxiv_id=None,
        venue="SIGCOMM",
        tags=["networking", "bgp"],
        collection_paths=[["Thesis", "Related work"], ["Reading"]],
        notes_md="Key insight: a < b and <tag> stays intact.\n\n- bullet one",
        has_pdf=True,
        relative_file_path="2024/10.4100_clos_scalable-bgp.pdf",
    )
    arxiv = rec(
        title="Attention Is All You Need",
        identifier="1706.03762",
        identifier_type=IdentifierType.arxiv,
        arxiv_id="1706.03762",
        doi=None,
        year=2017,
        authors=[Author(family="Vaswani", given="Ashish")],
        tags=["nlp"],
        collection_paths=[["Thesis", "Related work", "Methods"]],
        notes_md="## Annotations\n\n### p. 1\n\n> self-attention\n\ncore idea",
    )
    chapter = rec(
        title="Routing Chapter",
        identifier="10.4100/chap",
        identifier_type=IdentifierType.doi,
        doi="10.4100/chap",
        arxiv_id=None,
        venue="Handbook of Networking",
        item_type=ItemType.chapter,
    )
    phd = rec(
        title="PhD Thesis Title",
        identifier="BF-PHDTHESIS",
        identifier_type=IdentifierType.internal,
        doi=None,
        arxiv_id=None,
        venue="University of Tokyo",
        item_type=ItemType.phdthesis,
    )
    masters = rec(
        title="Masters Thesis Title",
        identifier="BF-MSTHESIS",
        identifier_type=IdentifierType.internal,
        doi=None,
        arxiv_id=None,
        venue="Kyoto University",
        item_type=ItemType.mastersthesis,
    )

    xml = ex.render("zotero_rdf", [article, arxiv, chapter, phd, masters])
    parsed = parse_file(xml.encode("utf-8"), "biblioflow-export.rdf")
    assert parsed.format == "zotero_rdf" and not parsed.problems and len(parsed.items) == 5

    by_title = {i.title: i for i in parsed.items}
    a = by_title[article.title]
    assert a.doi == "10.4100/clos" and a.year == 2024 and a.venue == "SIGCOMM"
    assert [(x.family, x.given) for x in a.authors] == [("Müller", "Zoë"), ("Chan", None)]
    assert a.tags == ["networking", "bgp"]
    assert sorted(a.collections) == [["Reading"], ["Thesis", "Related work"]]
    assert a.notes == ["Key insight: a < b and <tag> stays intact.\n\n- bullet one"]
    assert a.attachments == ["2024/10.4100_clos_scalable-bgp.pdf"]

    ar = by_title["Attention Is All You Need"]
    assert ar.arxiv_id == "1706.03762" and ar.tags == ["nlp"]
    assert ar.collections == [["Thesis", "Related work", "Methods"]]
    assert ar.notes == ["## Annotations\n\n### p. 1\n\n> self-attention\n\ncore idea"]
    assert ar.attachments == []

    assert to_metadata(by_title["Routing Chapter"]).item_type == ItemType.chapter
    assert to_metadata(by_title["PhD Thesis Title"]).item_type == ItemType.phdthesis
    assert to_metadata(by_title["Masters Thesis Title"]).item_type == ItemType.mastersthesis


def test_zotero_rdf_strips_illegal_xml_control_characters():
    from app.services.importers import parse_file

    r = rec(
        title="Bell\x07and\x00nul",
        tags=["tag\x0bclean"],
        collection_paths=[["Col\x0cOne"]],
        notes_md="Note\x01text",
    )
    xml = ex.to_zotero_rdf([r])
    parsed = parse_file(xml.encode("utf-8"), "clean.rdf")
    assert not parsed.problems and len(parsed.items) == 1
    item = parsed.items[0]
    assert item.title == "Bellandnul" and item.tags == ["tagclean"]
    assert item.collections == [["ColOne"]] and item.notes == ["Notetext"]
