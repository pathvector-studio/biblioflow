"""Boundary tests for the AI endpoints (POST /chat, explain-region, translate, /chat/status, /chat/conversations):
size edges, special characters, model edge cases (empty stream, no usage), papers in the trash, viewers and
foreign workspaces. Real database, scripted ``FakeLLM`` / ``FakeEmbedder``, no network."""

import uuid

import pytest
from pydantic import ValidationError

from app.core.redis import get_redis
from app.services import llm
from app.schemas.chat import ExplainRegionRequest, Rect
from app.services.chat import TITLE_MAX
from app.services.chat_prompt import NO_RESULT_TEXT
from app.services.llm import FakeLLM, StreamEvent, Usage
from tests.helpers import join_workspace
from tests.test_chat_api import CHUNKS, REPLY, URL, ask, ask_all, conversation, parse_sse, use
from tests.test_explain_region import RECT, explain, paper_with_pages
from tests.test_search_api import API, make_paper

NUL = "\x00"


@pytest.fixture
def fake(monkeypatch):
    return use(monkeypatch, FakeLLM(REPLY))


async def trash(c, paper) -> None:
    r = await c.delete(f"{API}/papers/{paper}")
    assert r.status_code in (200, 204), r.text


async def no_conversations(c) -> bool:
    return (await c.get(f"{API}/chat/conversations")).json() == []


# ---------------------------------------------------------------- sizes and characters
async def test_chat_message_of_exactly_4000_characters_is_accepted_and_titled_short(login, resolver, fake):
    _, c = await login("a@example.com")
    paper = await make_paper(c, "Clos fabrics", CHUNKS)
    message = "BGP routing " + "x" * (4000 - len("BGP routing "))
    r = await ask(c, paper, message)
    assert r.status_code == 200, r.text
    detail = await conversation(c, parse_sse(r.text)[0][1]["conversation_id"])
    assert len(detail["title"]) == TITLE_MAX and detail["messages"][0]["content"] == message


@pytest.mark.parametrize("message", [f"BGP {NUL} routing", NUL, f"{NUL}   "])
async def test_chat_message_with_a_nul_is_422_and_nothing_is_saved(login, resolver, fake, message):
    """PostgreSQL text cannot hold U+0000: it must be refused up front, not fail as a 500 after the model call."""
    user, c = await login("a@example.com")
    paper = await make_paper(c, "Clos fabrics", CHUNKS)
    for r in (await ask(c, paper, message), await ask_all(c, message)):
        assert r.status_code == 422, r.text
    assert fake.calls == [] and await no_conversations(c)
    assert await get_redis().get(llm.daily_requests_key(user.id)) is None
    assert await get_redis().get(f"bf:ai:streams:{user.id}") is None


async def test_explain_question_with_a_nul_is_422_and_nothing_is_saved(login, resolver, fake):
    user, c = await login("a@example.com")
    paper = await paper_with_pages(c)
    r = await explain(c, paper, question=f"What {NUL} is this?")
    assert r.status_code == 422, r.text
    assert fake.calls == [] and await no_conversations(c)
    assert await get_redis().get(f"bf:ai:streams:{user.id}") is None


async def test_unicode_emoji_and_markup_in_the_question_round_trip(login, resolver, fake):
    _, c = await login("a@example.com")
    paper = await make_paper(c, "Clos fabrics", CHUNKS)
    message = "BGP routing 🚀 <script>alert(1)</script> «引用» ‮ right-to-left \"quotes\" \\ back"
    r = await ask(c, paper, message)
    assert r.status_code == 200, r.text
    detail = await conversation(c, parse_sse(r.text)[0][1]["conversation_id"])
    assert detail["messages"][0]["content"] == message
    assert fake.calls[0]["messages"][-1]["content"].rstrip().endswith(message)


async def test_one_character_question_is_the_fixed_reply_without_a_model_call(login, resolver, fake):
    user, c = await login("a@example.com")
    paper = await make_paper(c, "Clos fabrics", CHUNKS)
    r = await ask(c, paper, " B ")
    events = parse_sse(r.text)
    assert r.status_code == 200 and [n for n, _ in events] == ["meta", "delta", "done"]
    assert events[-1][1]["content"] == NO_RESULT_TEXT and fake.calls == []
    assert await get_redis().get(llm.daily_tokens_key(user.id)) is None


async def test_paper_without_chunks_is_the_fixed_reply(login, resolver, fake):
    _, c = await login("a@example.com")
    paper = await make_paper(c, "Empty paper", [])
    events = parse_sse((await ask(c, paper)).text)
    assert events[0][1]["sources"] == [] and events[-1][1]["content"] == NO_RESULT_TEXT and fake.calls == []


@pytest.mark.parametrize(
    "body",
    [
        {"message": "hi", "paper_id": "not-a-uuid"},
        {"message": "hi", "workspace_id": "nope"},
        {"message": "hi", "conversation_id": "123"},
        {"message": None},
        {"message": 42},
        {},
    ],
)
async def test_chat_malformed_body_is_422(login, resolver, fake, body):
    _, c = await login("a@example.com")
    assert (await c.post(URL, json=body)).status_code == 422
    assert fake.calls == []


# ---------------------------------------------------------------- what the model returns
class EmptyStream(FakeLLM):
    """A model that answers with nothing at all (no delta, no usage)."""

    async def stream(self, messages, *, vision=False, max_tokens=None):
        self._record(messages, vision, max_tokens)
        return
        yield  # pragma: no cover


async def test_empty_model_stream_is_done_with_empty_content(login, resolver, monkeypatch):
    user, c = await login("a@example.com")
    paper = await make_paper(c, "Clos fabrics", CHUNKS)
    fake = use(monkeypatch, EmptyStream())
    r = await ask(c, paper)
    events = parse_sse(r.text)
    assert r.status_code == 200 and [n for n, _ in events] == ["meta", "done"] and len(fake.calls) == 1
    done = events[-1][1]
    assert done["content"] == "" and done["citations"] == []
    assert done["usage"]["output"] == 0 and done["usage"]["input"] > 0  # the prompt was still sent: estimated
    a = (await conversation(c, events[0][1]["conversation_id"]))["messages"][1]
    assert a["status"] == "complete" and a["content"] == ""
    assert int(await get_redis().get(llm.daily_tokens_key(user.id))) == done["usage"]["input"]
    assert await get_redis().get(f"bf:ai:streams:{user.id}") is None


async def test_zero_usage_report_falls_back_to_an_estimate(login, resolver, monkeypatch):
    """A provider that reports 0/0 tokens must not make answers free against the daily token budget."""
    user, c = await login("a@example.com")
    paper = await make_paper(c, "Clos fabrics", CHUNKS)
    use(monkeypatch, FakeLLM(REPLY, usage=Usage(0, 0)))
    done = parse_sse((await ask(c, paper)).text)[-1][1]
    assert done["usage"]["input"] > 0 and done["usage"]["output"] > 0
    assert int(await get_redis().get(llm.daily_tokens_key(user.id))) == sum(done["usage"].values())


async def test_huge_reported_usage_exhausts_the_daily_token_budget(login, resolver, monkeypatch):
    user, c = await login("a@example.com")
    paper = await make_paper(c, "Clos fabrics", CHUNKS)
    use(monkeypatch, FakeLLM(REPLY, usage=Usage(150_000, 60_000)))
    assert (await ask(c, paper)).status_code == 200
    r = await ask(c, paper)
    assert r.status_code == 429 and r.json()["detail"] == "daily_limit"


async def test_usage_only_stream_without_text(login, resolver, monkeypatch):
    class UsageOnly(FakeLLM):
        async def stream(self, messages, *, vision=False, max_tokens=None):
            self._record(messages, vision, max_tokens)
            yield StreamEvent(usage=Usage(7, 0))

    _, c = await login("a@example.com")
    paper = await make_paper(c, "Clos fabrics", CHUNKS)
    use(monkeypatch, UsageOnly())
    events = parse_sse((await ask(c, paper)).text)
    assert [n for n, _ in events] == ["meta", "done"]
    assert events[-1][1]["usage"] == {"input": 7, "output": 0} and events[-1][1]["content"] == ""


# ---------------------------------------------------------------- /chat/status
async def test_status_never_reports_a_negative_remaining_count(login, monkeypatch):
    user, c = await login("a@example.com")
    monkeypatch.setattr(llm, "get_client", lambda: FakeLLM())
    await get_redis().set(llm.daily_requests_key(user.id), 10_000)  # beyond the limit (e.g. it was lowered)
    assert (await c.get(f"{API}/chat/status")).json()["daily_requests_remaining"] == 0


async def test_status_is_per_user(login, monkeypatch):
    a_user, a = await login("a@example.com")
    _, b = await login("b@example.com")
    monkeypatch.setattr(llm, "get_client", lambda: FakeLLM())
    await get_redis().set(llm.daily_requests_key(a_user.id), 7)
    assert (await a.get(f"{API}/chat/status")).json()["daily_requests_remaining"] == 193
    assert (await b.get(f"{API}/chat/status")).json()["daily_requests_remaining"] == 200


# ---------------------------------------------------------------- papers in the trash
async def test_papers_in_the_trash_are_404_for_every_ai_endpoint(login, resolver, fake):
    user, c = await login("a@example.com")
    paper = await paper_with_pages(c)
    cid = parse_sse((await ask(c, paper)).text)[0][1]["conversation_id"]
    calls = len(fake.calls)
    await trash(c, paper)

    assert (await ask(c, paper)).status_code == 404
    assert (await ask(c, paper, conversation_id=cid)).status_code == 404
    assert (await explain(c, paper)).status_code == 404
    r = await c.post(f"{API}/papers/{paper}/translate", json={"text": "routing", "page": 1})
    assert r.status_code == 404
    assert (await c.get(f"{API}/chat/conversations", params={"paper_id": paper})).status_code == 404
    assert len(fake.calls) == calls
    assert len((await conversation(c, cid))["messages"]) == 2  # nothing appended by the refused ones
    assert int(await get_redis().get(llm.daily_requests_key(user.id))) == 1


async def test_cross_chat_never_cites_papers_in_the_trash(login, resolver, fake):
    _, c = await login("a@example.com")
    kept = await make_paper(c, "Kept", [(1, None, "BGP routing in Clos fabrics.")])
    gone = await make_paper(c, "Gone", [(1, None, "BGP routing BGP routing BGP routing exactly.")])
    await trash(c, gone)
    meta = parse_sse((await ask_all(c)).text)[0][1]
    assert {s["paper_id"] for s in meta["sources"]} == {kept}
    assert gone not in fake.calls[0]["messages"][-1]["content"]


# ---------------------------------------------------------------- viewers and workspaces
async def shared_paper(login, role="viewer"):
    """``owner`` has a paper in their personal workspace and one in a workspace ``member`` joined as ``role``."""
    _, owner = await login("owner@example.com")
    _, member = await login("member@example.com")
    ws = (await owner.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]
    await join_workspace(owner, member, ws, "member@example.com", role)
    private = await paper_with_pages(owner)
    shared = await make_paper(owner, "Shared", CHUNKS, workspace_id=ws)
    return owner, member, ws, private, shared


async def test_viewer_may_explain_a_region_of_a_shared_paper(login, resolver, fake):
    from sqlalchemy import update

    from app.db.session import get_sessionmaker
    from app.models.paper import Paper

    owner, member, ws, private, shared = await shared_paper(login)
    async with get_sessionmaker()() as db:
        await db.execute(update(Paper).where(Paper.id == uuid.UUID(shared)).values(page_count=6))
        await db.commit()
    r = await explain(member, shared)
    assert r.status_code == 200, r.text
    cid = parse_sse(r.text)[0][1]["conversation_id"]
    assert (await conversation(member, cid))["workspace_id"] == ws
    assert (await owner.get(f"{API}/chat/conversations/{cid}")).status_code == 404  # still private to the viewer
    assert (await explain(member, private)).status_code == 404  # the owner's personal paper stays out of reach


async def test_conversation_list_filter_by_a_foreign_paper_is_404(login, resolver, fake):
    owner, member, ws, private, shared = await shared_paper(login)
    assert (await member.get(f"{API}/chat/conversations", params={"paper_id": private})).status_code == 404
    assert (await member.get(f"{API}/chat/conversations", params={"paper_id": str(uuid.uuid4())})).status_code == 404
    assert (await member.get(f"{API}/chat/conversations", params={"paper_id": shared})).json() == []


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 201}, {"offset": -1}, {"paper_id": "x"}])
async def test_conversation_list_paging_bounds_are_422(login, params):
    _, c = await login("a@example.com")
    assert (await c.get(f"{API}/chat/conversations", params=params)).status_code == 422


async def test_explain_cannot_continue_a_library_wide_conversation(login, resolver, fake):
    _, c = await login("a@example.com")
    paper = await paper_with_pages(c)
    cid = parse_sse((await ask_all(c)).text)[0][1]["conversation_id"]
    r = await explain(c, paper, conversation_id=cid)
    assert r.status_code == 422 and len(fake.calls) == 1


# ---------------------------------------------------------------- explain-region edges
async def test_explain_accepts_the_last_page_and_a_full_page_rect(login, resolver, fake):
    _, c = await login("a@example.com")
    paper = await paper_with_pages(c, pages=6)
    full = {"x1": 0.0, "y1": 0.0, "x2": RECT["width"], "y2": RECT["height"], "width": RECT["width"],
            "height": RECT["height"]}
    r = await explain(c, paper, page_number=6, rect=full)
    assert r.status_code == 200, r.text
    assert (await explain(c, paper, page_number=100_001)).status_code == 422  # beyond the schema bound


@pytest.mark.parametrize(
    "rect",
    [
        {**RECT, "width": 100_001},
        {**RECT, "height": -5},
        {**RECT, "x1": "left"},
        {**RECT, "x1": None},
    ],
)
async def test_explain_rect_out_of_schema_bounds_is_422(login, resolver, fake, rect):
    _, c = await login("a@example.com")
    paper = await paper_with_pages(c)
    assert (await explain(c, paper, rect=rect)).status_code == 422 and fake.calls == []


async def test_explain_rect_with_nan_or_infinity_is_422(login, resolver, fake):
    user, c = await login("a@example.com")
    paper = await paper_with_pages(c)
    for value in ("NaN", "Infinity", "-Infinity"):
        raw = (
            '{"page_number": 3, "image": "data:image/png;base64,AAAA", "rect": '
            f'{{"x1": {value}, "y1": 1, "x2": 2, "y2": 3, "width": 612, "height": 792}}}}'
        )
        r = await c.post(f"{API}/papers/{paper}/explain-region", content=raw,
                         headers={"content-type": "application/json"})
        assert r.status_code == 422, (value, r.text)
        detail = r.json()["detail"]
        assert isinstance(detail, list) and detail
        assert detail[0]["loc"] == ["body", "rect", "x1"]
        assert detail[0]["input"] == value
    assert fake.calls == []
    assert await get_redis().get(llm.daily_requests_key(user.id)) is None
    assert await get_redis().get(f"bf:ai:streams:{user.id}") is None


async def test_explain_question_of_exactly_1000_characters_is_accepted(login, resolver, fake):
    _, c = await login("a@example.com")
    paper = await paper_with_pages(c)
    r = await explain(c, paper, question="q" * 1000)
    assert r.status_code == 200
    assert fake.calls[0]["messages"][-1]["content"][0]["text"].rstrip().endswith("q" * 1000)


@pytest.mark.parametrize("bad", ["nan", "inf", "-inf"])
def test_rect_refuses_non_finite_numbers(bad):
    """The schema refuses NaN / infinity before the handler runs, so such a request never reaches the model or the
    daily budget."""
    with pytest.raises(ValidationError):
        Rect(x1=float(bad), y1=1, x2=2, y2=3, width=612, height=792)
    with pytest.raises(ValidationError):
        Rect(x1=0, y1=1, x2=2, y2=3, width=float(bad), height=792)
    with pytest.raises(ValidationError):
        Rect(x1=float("nan"), y1=1, x2=2, y2=3, width=612, height=792)
    with pytest.raises(ValidationError):
        Rect(x1=0, y1=1, x2=float("inf"), y2=3, width=612, height=792)


def test_explain_image_string_length_bound():
    base = {"page_number": 1, "rect": RECT}
    ExplainRegionRequest(**base, image="x" * 2_200_000)
    with pytest.raises(ValidationError):
        ExplainRegionRequest(**base, image="x" * 2_200_001)
    with pytest.raises(ValidationError):
        ExplainRegionRequest(**base, image="")


async def test_explain_oversized_image_is_refused_before_the_budget(login, resolver, fake):
    """Over the schema bound: a 413 from the body limit or a 422 from the schema, never a model call."""
    user, c = await login("a@example.com")
    paper = await paper_with_pages(c)
    r = await explain(c, paper, image="data:image/png;base64," + "A" * 2_200_000)
    assert r.status_code in (413, 422) and fake.calls == []
    assert await get_redis().get(llm.daily_requests_key(user.id)) is None


# ---------------------------------------------------------------- translate edges
async def test_translate_page_without_chunks_sends_only_the_selection(login, resolver, fake):
    _, c = await login("a@example.com")
    paper = await make_paper(c, "Clos fabrics", CHUNKS)
    r = await c.post(f"{API}/papers/{paper}/translate", json={"text": "routing", "page": 99})
    assert r.status_code == 200 and parse_sse(r.text)[-1][0] == "done"
    body = fake.calls[0]["messages"][-1]["content"]
    assert "thousands of switches" not in body and "hash functions" not in body


async def test_translate_selection_with_a_nul_is_not_a_500(login, resolver, fake):
    """Translations are not stored, so a NUL in the selection only goes to the model (no database write)."""
    _, c = await login("a@example.com")
    paper = await make_paper(c, "Clos fabrics", CHUNKS)
    r = await c.post(f"{API}/papers/{paper}/translate", json={"text": f"rou{NUL}ting", "page": 1})
    assert r.status_code == 200 and parse_sse(r.text)[-1][0] == "done"
    assert await no_conversations(c)
