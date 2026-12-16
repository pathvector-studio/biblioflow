"""Boundary cases of the formatted bibliography that test_bibliography_api.py / test_csl_service.py do not cover:
records with missing fields, Unicode, escaping of names written in Chinese / Japanese characters (their own code
path in ``_prepare``), long author lists, the trash, viewers and former members, citekeys that collide across
workspaces, and the edges of the ``ids`` / ``style`` parameters."""

import re
import uuid

import pytest

from app.db.session import get_sessionmaker
from app.models import IdentifierType, Paper
from app.services.csl import STYLES, BibliographyError, format_entries
from app.services.csl.isolated import format_entries_isolated
from tests.helpers import join_workspace

API = "/api/v1"
FORMATS = ("text", "html")
AUTHOR_DATE = [s for s, info in STYLES.items() if info.kind == "author-date"]


def item(**kw):
    base = {"id": "k0", "type": "article-journal", "title": "Routing paper", "author": [{"family": "Smith", "given": "Jane"}],
            "issued": {"date-parts": [[2020]]}}
    base.update(kw)
    return base


def bare(**kw):
    """What ``export.to_csl_items`` makes of a record that has only a title (no authors, no year, no venue)."""
    return {"id": "k0", "type": "article", "title": "Lonely title", "author": [], **kw}


# ---------------------------------------------------------------- the formatter
@pytest.mark.parametrize("fmt", FORMATS)
@pytest.mark.parametrize("style", list(STYLES))
def test_record_with_only_a_title_formats_in_every_style(style, fmt):
    [out] = format_entries([bare()], style, fmt)
    assert "lonely title" in out.lower()
    assert "None" not in out and "()" not in out and "[]" not in out.replace("[1]", "")
    if style in AUTHOR_DATE:
        assert "n.d." in out  # the year is reported as missing, not left as a blank


@pytest.mark.parametrize("style", list(STYLES))
def test_empty_family_name_and_missing_year_do_not_break_the_entry(style):
    no_year = {k: v for k, v in item(author=[{"family": ""}]).items() if k != "issued"}
    [out] = format_entries([no_year], style, "text")
    assert "routing paper" in out.lower() and "None" not in out


@pytest.mark.parametrize("fmt", FORMATS)
@pytest.mark.parametrize("style", list(STYLES))
def test_unicode_is_kept_as_is(style, fmt):
    title = "Ünïcödé 🚀 経路 שלום"
    [out] = format_entries([item(title=title, author=[{"family": "Ñúñez", "given": "Zoë"}])], style, fmt)
    assert "Ñúñez" in out
    for part in ("🚀", "経路", "שלום", "nïcödé"):  # Chicago title-cases the first letter; the rest is untouched
        assert part in out, (part, out)


@pytest.mark.parametrize("style", list(STYLES))
def test_cjk_names_are_escaped_in_html_and_raw_in_text(style):
    # A name in Chinese / Japanese characters is turned into a literal name, which is escaped on its own path.
    evil = item(author=[{"family": "<山田>", "given": "&太郎<b>"}])
    [html_out] = format_entries([evil], style, "html")
    assert "&lt;山田&gt;&amp;太郎&lt;b&gt;" in html_out and "<b>" not in html_out and "<山田>" not in html_out
    [text_out] = format_entries([evil], style, "text")
    assert "<山田>&太郎<b>" in text_out and "&lt;" not in text_out


@pytest.mark.parametrize("style", list(STYLES))
def test_literal_names_are_escaped_in_html(style):
    [html_out] = format_entries([item(author=[{"literal": "<Lab> & Co"}])], style, "html")
    assert "&lt;Lab&gt; &amp; Co" in html_out and "<Lab>" not in html_out


def test_cjk_names_are_joined_only_when_every_part_is_cjk():
    [out] = format_entries([item(author=[{"family": "山田", "given": "太郎"}])], "apa", "text", "ja-JP")
    assert out.startswith("山田太郎")
    [out] = format_entries([item(author=[{"family": "山田"}])], "apa", "text")  # no given name
    assert out.startswith("山田. (2020)")
    [out] = format_entries([item(author=[{"family": "山田", "given": "Taro"}])], "apa", "text")  # Latin given name
    assert out.startswith("山田, T. (2020)")


@pytest.mark.parametrize("year", [1, 9999])
@pytest.mark.parametrize("style", AUTHOR_DATE)
def test_extreme_years(style, year):
    [out] = format_entries([item(issued={"date-parts": [[year]]})], style, "text")
    assert str(year) in out


@pytest.mark.parametrize("style", ["ieee", "nature", "vancouver", "acm-sig-proceedings", "chicago-author-date"])
def test_long_author_lists_are_shortened(style):
    authors = [{"family": f"Fam{n:02d}", "given": "G"} for n in range(50)]
    [out] = format_entries([item(author=authors)], style, "text")
    assert "et al." in out and "Fam49" not in out and len(out) < 200


def test_apa_lists_the_first_nineteen_authors_and_the_last():
    authors = [{"family": f"Fam{n:02d}", "given": "G"} for n in range(50)]
    [out] = format_entries([item(author=authors)], "apa", "text")
    assert "Fam18" in out and "Fam19" not in out and "Fam48" not in out and "Fam49" in out


@pytest.mark.parametrize("fmt", FORMATS)
def test_control_characters_and_a_very_long_title_do_not_fail(fmt):
    long_title = "x" * 5000
    out = format_entries([item(title="a\x01b\x7fc"), item(id="k1", title=long_title)], "ieee", fmt)
    assert len(out) == 2 and long_title in "".join(out)


@pytest.mark.parametrize("locale", ["ja-jp", "JA-JP", "en", ""])
def test_locale_must_match_exactly(locale):
    with pytest.raises(BibliographyError, match="locale"):
        format_entries([item()], "apa", locale=locale)


@pytest.mark.parametrize("style", ["APA", " apa", "apa ", "../apa", "styles/apa.csl", ""])
def test_style_must_match_exactly(style):
    with pytest.raises(BibliographyError, match="style"):
        format_entries([item()], style)


async def test_isolated_reports_bad_locale_and_format_and_returns_nothing_for_no_items():
    with pytest.raises(BibliographyError, match="locale"):
        await format_entries_isolated([item()], "apa", "text", "fr-FR")
    with pytest.raises(BibliographyError, match="format"):
        await format_entries_isolated([item()], "apa", "docx")  # type: ignore[arg-type]
    with pytest.raises(BibliographyError, match="no id or type"):
        await format_entries_isolated([{"id": "x"}], "apa")
    assert await format_entries_isolated([], "apa") == []


# ---------------------------------------------------------------- the API
async def personal_ws(c) -> str:
    return next(w["id"] for w in (await c.get(f"{API}/workspaces")).json() if w["kind"] == "personal")


async def add(c, title, **kw):
    r = await c.post(f"{API}/papers/metadata-only", json={"title": title, **kw})
    assert r.status_code == 201, r.text
    return r.json()


async def bib(c, **params):
    r = await c.get(f"{API}/bibliography", params={"style": "apa", **params})
    assert r.status_code == 200, r.text
    return r


async def test_papers_in_the_trash_are_left_out_even_by_id(login):
    _, c = await login("a@example.com")
    gone = await add(c, "Trashed routing paper", year=2024, authors=[{"family": "Gone"}])
    kept = await add(c, "Kept routing paper", year=2024, authors=[{"family": "Kept"}])
    assert (await c.delete(f"{API}/papers/{gone['id']}")).status_code == 204
    for params in ({}, {"ids": gone["id"]}, {"ids": f"{gone['id']},{kept['id']}"}, {"q": "Trashed"}, {"format": "html"}):
        r = await bib(c, **params)
        assert "Trashed" not in r.text and "Gone" not in r.text, params
    assert (await bib(c, ids=gone["id"])).headers["x-total-count"] == "0"
    assert (await c.post(f"{API}/papers/{gone['id']}/restore")).status_code == 200
    r = await bib(c, ids=gone["id"])
    assert r.headers["x-total-count"] == "1" and r.text.startswith("Gone")


async def test_viewer_can_format_and_a_removed_member_cannot(login):
    _, owner = await login("a@example.com")
    lab = (await owner.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]
    p = await add(owner, "Lab paper", workspace_id=lab, authors=[{"family": "Labauthor"}], year=2022)
    member_user, member = await login("b@example.com")
    await join_workspace(owner, member, lab, "b@example.com", role="viewer")

    for params in ({}, {"workspace_id": lab}, {"ids": p["id"]}, {"format": "html", "style": "ieee"}):
        r = await bib(member, **params)
        assert r.headers["x-total-count"] == "1" and "Labauthor" in r.text, params

    assert (await owner.delete(f"{API}/workspaces/{lab}/members/{member_user.id}")).status_code == 204
    assert (await member.get(f"{API}/bibliography", params={"workspace_id": lab})).status_code == 404
    for params in ({}, {"ids": p["id"]}):
        r = await bib(member, **params)
        assert r.headers["x-total-count"] == "0" and r.text == "", params


async def test_unknown_workspace_is_404_and_foreign_filters_only_narrow(login):
    _, a = await login("a@example.com")
    _, b = await login("b@example.com")
    theirs = await add(b, "Secret of b", tags=["shared-name"], authors=[{"family": "Secret"}])
    await add(a, "Paper of a", tags=["shared-name"], authors=[{"family": "Mine"}])
    assert (await a.get(f"{API}/bibliography", params={"workspace_id": str(uuid.uuid4())})).status_code == 404
    r = await bib(a, tag="shared-name")
    assert r.headers["x-total-count"] == "1" and "Secret" not in r.text and r.text.startswith("Mine")
    r = await bib(a, ids=theirs["id"], workspace_id=await personal_ws(a))
    assert r.headers["x-total-count"] == "0"


async def test_same_citekey_in_two_visible_workspaces_gives_two_entries(login):
    # Citekeys are unique per workspace only; the formatter needs unique ids or it silently drops an entry.
    _, owner = await login("a@example.com")
    lab = uuid.UUID((await owner.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"])
    mine = uuid.UUID(await personal_ws(owner))
    async with get_sessionmaker()() as db:
        for n, ws in enumerate((mine, lab)):
            db.add(Paper(workspace_id=ws, identifier=f"BF-same{n}", identifier_type=IdentifierType.internal,
                         citekey="same2020key", title="Same title", authors=[{"family": f"Author{n}"}], year=2020))
        await db.commit()
    for style in STYLES:
        for fmt in FORMATS:
            r = await bib(owner, style=style, format=fmt)
            assert r.headers["x-total-count"] == "2", (style, fmt)
            assert "Author0" in r.text and "Author1" in r.text, (style, fmt)
            if fmt == "html":
                assert r.text.count('class="csl-entry"') == 2


async def test_records_with_missing_fields_format_through_the_api(login):
    _, c = await login("a@example.com")
    await add(c, "Only a title")
    await add(c, "Japanese authors", authors=[{"family": "山田", "given": "太郎"}])
    for style in STYLES:
        for locale in ("en-US", "ja-JP"):
            r = await bib(c, style=style, locale=locale)
            assert r.headers["x-total-count"] == "2" and "None" not in r.text, (style, locale)
            assert "only a title" in r.text.lower() and "山田太郎" in r.text, (style, locale)


async def test_the_abstract_never_reaches_the_output(login):
    _, c = await login("a@example.com")
    p = await add(c, "Paper with abstract", authors=[{"family": "Abe"}], year=2021)
    marker = "abstract-marker-" + "q" * 8
    r = await c.patch(f"{API}/papers/{p['id']}", json={"abstract": f"{marker} <b>bold</b>"})
    assert r.status_code == 200, r.text
    for style in STYLES:
        for fmt in FORMATS:
            assert marker not in (await bib(c, style=style, format=fmt)).text, (style, fmt)


async def test_ids_parameter_edges(login):
    _, c = await login("a@example.com")
    p1 = await add(c, "Alpha paper", authors=[{"family": "Abe"}])
    p2 = await add(c, "Beta paper", authors=[{"family": "Baba"}])
    # blanks and spaces around the ids are ignored, a repeated id is formatted once
    r = await bib(c, ids=f" {p1['id']} ,, {p2['id']},{p1['id']},")
    assert r.headers["x-total-count"] == "2" and len(r.text.splitlines()) == 2
    assert (await bib(c, ids=p1["id"].upper())).headers["x-total-count"] == "1"
    # an empty list narrows to nothing; it never widens to the whole library
    for empty in ("", ",", " , "):
        r = await bib(c, ids=empty)
        assert r.headers["x-total-count"] == "0" and r.text == "", repr(empty)
    # exactly 1000 ids (the longest value the parameter accepts) is allowed
    many = [p1["id"]] + [str(uuid.uuid4()) for _ in range(999)]
    r = await bib(c, ids=",".join(many))
    assert r.headers["x-total-count"] == "1"
    assert (await c.get(f"{API}/bibliography", params={"ids": ",".join(many) + ",x"})).status_code == 422  # too long
    for bad in (f"{p1['id']};{p2['id']}", f"{p1['id']}\x00", "{" + p1["id"] + "}x"):
        assert (await c.get(f"{API}/bibliography", params={"ids": bad})).status_code == 422, repr(bad)


async def test_style_and_locale_must_be_exact(login):
    _, c = await login("a@example.com")
    await add(c, "A paper", authors=[{"family": "Abe"}])
    for style in ("APA", "apa ", "../apa", "apa.csl", "a" * 65, "apa\x00", ""):
        r = await c.get(f"{API}/bibliography", params={"style": style})
        assert r.status_code == 422, repr(style)
        assert "A paper" not in r.text
    for locale in ("ja-jp", "en", "", "en-US\x00"):
        assert (await c.get(f"{API}/bibliography", params={"locale": locale})).status_code == 422, repr(locale)


async def test_nul_and_unicode_in_filters(login):
    _, c = await login("a@example.com")
    await add(c, "経路制御の研究 🚀", authors=[{"family": "山田", "given": "太郎"}], tags=["日本語"])
    for params in ({"q": "経路"}, {"q": "🚀"}, {"tag": "日本語"}):
        r = await bib(c, **params)
        assert r.headers["x-total-count"] == "1" and "経路制御の研究 🚀" in r.text, params
    # NUL cannot be stored, so the filters treat it like a space (as /papers/light does) instead of failing with 500
    for params in ({"q": "経路\x00"}, {"tag": "日本語\x00"}):
        r = await bib(c, **params)
        assert r.headers["x-total-count"] == "1", params
    assert (await c.get(f"{API}/bibliography", params={"q": "\x00"})).status_code == 200


async def test_html_entries_match_the_count_and_hold_no_markup_from_the_data(login):
    _, c = await login("a@example.com")
    await add(c, "</div><div class=\"csl-entry\">forged", authors=[{"family": "</div>Abe", "given": "<i>K</i>"}], year=2020)
    await add(c, "Plain paper", authors=[{"family": "Baba"}], year=2021)
    for style in STYLES:
        r = await bib(c, style=style, format="html")
        assert r.headers["x-total-count"] == "2", style
        assert r.text.count('<div class="csl-entry">') == 2 and r.text.count("</div>") == 3, style
        assert set(re.findall(r"</?([a-z]+)", r.text)) <= {"i", "b", "sup", "sub", "span", "div"}, style
        assert "&lt;/div&gt;" in r.text, style
