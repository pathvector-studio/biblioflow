"""Unit tests for the Atom 1.0 / RSS 2.0 feed renderer (no DB or network)."""

from __future__ import annotations

import uuid
import xml.etree.ElementTree as ET
from datetime import UTC, datetime, timedelta, timezone

import defusedxml.ElementTree as DET

from app.services.feed import ATOM_NS, FeedItem, format_authors, render_feed, sanitize_xml_text

NS = {"atom": ATOM_NS}


def _sample_item(**overrides) -> FeedItem:
    base = dict(
        id=uuid.UUID("11111111-1111-4111-8111-111111111111"),
        title="Scalable BGP Routing",
        authors=("Zoë Müller", "Alice Smith"),
        year=2024,
        venue="SIGCOMM",
        identifier="2405.12345",
        abstract="An empirical study of routing in Clos fabrics.",
        tags=("bgp", "networking"),
        created_at=datetime(2026, 5, 1, 12, 0, 0, tzinfo=UTC),
        updated_at=datetime(2026, 5, 2, 15, 30, 0, tzinfo=UTC),
    )
    base.update(overrides)
    return FeedItem(**base)


def test_render_atom_structure_and_fields():
    ws_id = uuid.UUID("22222222-2222-4222-8222-222222222222")
    item = _sample_item()
    raw = render_feed(
        "atom",
        workspace_id=ws_id,
        workspace_name="Research Lab",
        workspace_updated_at=datetime(2026, 1, 1, 0, 0, 0, tzinfo=UTC),
        items=[item],
        base_url="https://papers.example.com/",
        self_url="https://papers.example.com/api/v1/workspaces/22222222-2222-4222-8222-222222222222/feed",
    )

    root = DET.fromstring(raw)
    assert root.tag == f"{{{ATOM_NS}}}feed"
    assert root.findtext("atom:id", namespaces=NS) == f"urn:uuid:{ws_id}"
    assert root.findtext("atom:title", namespaces=NS) == "BiblioFlow — Research Lab"
    assert root.findtext("atom:updated", namespaces=NS) == "2026-05-02T15:30:00Z"
    assert root.findtext("atom:generator", namespaces=NS) == "BiblioFlow"

    links = {el.attrib["rel"]: el.attrib for el in root.findall("atom:link", NS)}
    assert links["self"]["type"] == "application/atom+xml"
    assert links["alternate"]["href"] == "https://papers.example.com/"

    entries = root.findall("atom:entry", NS)
    assert len(entries) == 1
    entry = entries[0]
    assert entry.findtext("atom:id", namespaces=NS) == f"urn:uuid:{item.id}"
    assert entry.findtext("atom:title", namespaces=NS) == "Scalable BGP Routing"
    assert entry.find("atom:link", NS).attrib["href"] == f"https://papers.example.com/papers/{item.id}"
    assert entry.findtext("atom:published", namespaces=NS) == "2026-05-01T12:00:00Z"
    assert entry.findtext("atom:updated", namespaces=NS) == "2026-05-02T15:30:00Z"
    assert [el.text for el in entry.findall("atom:author/atom:name", NS)] == ["Zoë Müller", "Alice Smith"]
    assert [el.attrib["term"] for el in entry.findall("atom:category", NS)] == ["bgp", "networking"]
    summary = entry.find("atom:summary", NS)
    assert summary is not None and summary.attrib["type"] == "text"
    assert "SIGCOMM" in (summary.text or "") and "Clos fabrics" in (summary.text or "")


def test_render_rss_structure_and_fields():
    ws_id = uuid.UUID("22222222-2222-4222-8222-222222222222")
    jst = timezone(timedelta(hours=9))
    item = _sample_item(
        created_at=datetime(2026, 5, 1, 21, 0, 0, tzinfo=jst),
        updated_at=datetime(2026, 5, 2, 0, 30, 0, tzinfo=jst),
    )
    raw = render_feed(
        "rss",
        workspace_id=ws_id,
        workspace_name="Research Lab",
        workspace_updated_at=datetime(2026, 1, 1, 0, 0, 0, tzinfo=UTC),
        items=[item],
        base_url="https://papers.example.com",
        self_url="https://papers.example.com/api/v1/workspaces/22222222-2222-4222-8222-222222222222/feed?format=rss",
    )

    root = DET.fromstring(raw)
    assert root.tag == "rss" and root.attrib["version"] == "2.0"
    channel = root.find("channel")
    assert channel is not None
    assert channel.findtext("title") == "BiblioFlow — Research Lab"
    assert channel.findtext("link") == "https://papers.example.com/"
    assert channel.findtext("lastBuildDate") == "Fri, 01 May 2026 15:30:00 GMT"
    atom_link = channel.find("atom:link", NS)
    assert atom_link is not None and atom_link.attrib["rel"] == "self" and atom_link.attrib["type"] == "application/rss+xml"

    items = channel.findall("item")
    assert len(items) == 1
    el = items[0]
    assert el.findtext("title") == "Scalable BGP Routing"
    assert el.findtext("link") == f"https://papers.example.com/papers/{item.id}"
    guid = el.find("guid")
    assert guid is not None and guid.attrib["isPermaLink"] == "false" and guid.text == f"urn:uuid:{item.id}"
    assert el.findtext("pubDate") == "Fri, 01 May 2026 12:00:00 GMT"
    assert [c.text for c in el.findall("category")] == ["bgp", "networking"]
    assert "Clos fabrics" in (el.findtext("description") or "")


def test_render_empty_feeds():
    ws_id = uuid.uuid4()
    ws_updated = datetime(2026, 3, 15, 8, 0, 0, tzinfo=UTC)
    for fmt in ("atom", "rss"):
        raw = render_feed(
            fmt,
            workspace_id=ws_id,
            workspace_name="Empty",
            workspace_updated_at=ws_updated,
            items=[],
            base_url="https://papers.example.com",
            self_url=f"https://papers.example.com/api/v1/workspaces/{ws_id}/feed?format={fmt}",
        )
        root = DET.fromstring(raw)
        if fmt == "atom":
            assert root.findtext("atom:updated", namespaces=NS) == "2026-03-15T08:00:00Z"
            assert root.findall("atom:entry", NS) == []
        else:
            channel = root.find("channel")
            assert channel is not None and channel.findall("item") == []
            assert channel.findtext("lastBuildDate") == "Sun, 15 Mar 2026 08:00:00 GMT"


def test_xml_escaping_and_control_char_sanitization():
    tricky = '<script>alert("xss")</script> & \'quotes\' ]]> 日本語'
    with_controls = "Clean\x00Null\x0bVT\x1fUS\tTab\nNewline"
    item = _sample_item(
        title=f"{tricky} {with_controls}",
        authors=(f"O'Brien & <Co>\x00",),
        venue='Proc. "A & B" <2026>',
        abstract=f"Abstract {tricky} \x08\x0c\ufffe\uffff",
        tags=(f"tag&<>\"'\x00",),
    )
    ws_id = uuid.uuid4()

    for fmt in ("atom", "rss"):
        raw = render_feed(
            fmt,
            workspace_id=ws_id,
            workspace_name=f'Lab <A & "B">\x00',
            workspace_updated_at=datetime(2026, 5, 1, 0, 0, 0, tzinfo=UTC),
            items=[item],
            base_url="https://papers.example.com",
            self_url=f"https://papers.example.com/api/v1/workspaces/{ws_id}/feed?format={fmt}&limit=10",
        )
        text = raw.decode("utf-8")
        # Raw unescaped markup must never appear in the XML output.
        assert "<script>" not in text
        assert "\x00" not in text and "\x0b" not in text and "\x1f" not in text

        # Must parse cleanly with both stdlib ET and defusedxml.
        root = ET.fromstring(raw)
        DET.fromstring(raw)

        if fmt == "atom":
            assert root.findtext("atom:title", namespaces=NS) == 'BiblioFlow — Lab <A & "B">'
            entry = root.find("atom:entry", NS)
            assert entry is not None
            assert entry.findtext("atom:title", namespaces=NS) == f"{tricky} CleanNullVTUS\tTab\nNewline"
            assert entry.findtext("atom:author/atom:name", namespaces=NS) == "O'Brien & <Co>"
            assert entry.find("atom:category", NS).attrib["term"] == "tag&<>\"'"
            assert tricky in (entry.findtext("atom:summary", namespaces=NS) or "")
        else:
            channel = root.find("channel")
            assert channel is not None
            assert channel.findtext("title") == 'BiblioFlow — Lab <A & "B">'
            el = channel.find("item")
            assert el is not None
            assert el.findtext("title") == f"{tricky} CleanNullVTUS\tTab\nNewline"
            assert el.findtext("category") == "tag&<>\"'"
            assert tricky in (el.findtext("description") or "")


def test_format_authors_and_sanitize_xml_text():
    assert format_authors([{"family": "Turing", "given": "Alan"}, {"family": "WHO"}, {"family": ""}]) == (
        "Alan Turing",
        "WHO",
    )
    assert sanitize_xml_text("a\x00b\tc\nd\re\x1ff") == "ab\tc\nd\ref"


def test_render_minimal_item_and_naive_datetimes():
    ws_id = uuid.uuid4()
    naive_created = datetime(2026, 6, 1, 9, 0, 0)  # no tzinfo
    naive_updated = datetime(2026, 6, 2, 10, 0, 0)
    item = FeedItem(
        id=uuid.uuid4(),
        title="Minimal Title",
        authors=(),
        year=None,
        venue=None,
        identifier="",
        abstract=None,
        tags=(),
        created_at=naive_created,
        updated_at=naive_updated,
    )
    for fmt in ("atom", "rss"):
        raw = render_feed(
            fmt,
            workspace_id=ws_id,
            workspace_name="Minimal",
            workspace_updated_at=naive_created,
            items=[item],
            base_url="https://papers.example.com",
            self_url=f"https://papers.example.com/api/v1/workspaces/{ws_id}/feed?format={fmt}",
        )
        root = DET.fromstring(raw)
        if fmt == "atom":
            entry = root.find("atom:entry", NS)
            assert entry is not None
            assert entry.findtext("atom:title", namespaces=NS) == "Minimal Title"
            assert entry.findall("atom:author", NS) == []
            assert entry.findall("atom:category", NS) == []
            assert entry.find("atom:summary", NS) is None
            assert entry.findtext("atom:updated", namespaces=NS) == "2026-06-02T10:00:00Z"
        else:
            el = root.find("channel/item")
            assert el is not None
            assert el.findtext("title") == "Minimal Title"
            assert el.findall("category") == []
            assert el.findtext("pubDate") == "Mon, 01 Jun 2026 09:00:00 GMT"
