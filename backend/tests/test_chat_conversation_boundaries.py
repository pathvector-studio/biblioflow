"""More boundaries of stored chat conversations, beyond ``test_chat_conversations.py`` / ``test_ai_boundaries.py``:
a conversation deleted while a follow-up is being prepared or while the answer streams, viewers deleting their own
conversations, leaving and rejoining a workspace, the workspace cascade, NUL and malformed ids, paging edges,
token scopes and concurrent deletes. Real database, scripted ``FakeLLM``, no network."""

import asyncio
import uuid

import pytest
from sqlalchemy import delete, func, select, update

from app.core.redis import get_redis
from app.db.session import get_sessionmaker
from app.models import ChatConversation, ChatMessage
from app.models.workspace import Workspace
from app.services.chat_stream import stream_chat
from app.services.llm import FakeLLM
from tests.helpers import join_workspace
from tests.test_chat_api import CHUNKS, REPLY, FakeRequest, ask, ask_all, conversation, make_run, parse_sse, use
from tests.test_chat_conversations import make_conv, personal_ws
from tests.test_explain_region import explain, paper_with_pages
from tests.test_search_api import API, make_paper

URL = f"{API}/chat/conversations"
NUL = "\x00"


@pytest.fixture
def fake(monkeypatch):
    return use(monkeypatch, FakeLLM(REPLY))


async def drop(conversation_id: str) -> None:
    """Delete a conversation from another session, as a concurrent ``DELETE`` by the same user would."""
    async with get_sessionmaker()() as db:
        await db.execute(delete(ChatConversation).where(ChatConversation.id == uuid.UUID(conversation_id)))
        await db.commit()


async def message_count(conversation_id: str) -> int:
    async with get_sessionmaker()() as db:
        q = select(func.count()).select_from(ChatMessage).where(ChatMessage.conversation_id == uuid.UUID(conversation_id))
        return (await db.execute(q)).scalar_one()


class DeletingLLM(FakeLLM):
    """A model whose first token arrives only after the conversation has been deleted elsewhere."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.target: str | None = None

    async def stream(self, messages, *, vision=False, max_tokens=None):
        if self.target is not None:
            await drop(self.target)
        async for event in super().stream(messages, vision=vision, max_tokens=max_tokens):
            yield event


# ---------------------------------------------------------------- deleted while a follow-up is prepared
async def test_chat_follow_up_on_a_conversation_deleted_before_the_start_is_404(login, resolver, monkeypatch):
    model = use(monkeypatch, DeletingLLM(REPLY))
    user, c = await login("a@example.com")
    paper = await make_paper(c, "Clos fabrics", CHUNKS)
    cid = parse_sse((await ask(c, paper)).text)[0][1]["conversation_id"]

    model.target = cid  # the user deletes it in another tab while the follow-up waits for the model
    r = await ask(c, paper, "BGP design", conversation_id=cid)
    assert r.status_code == 404, r.text
    assert (await c.get(f"{URL}/{cid}")).status_code == 404
    assert await message_count(cid) == 0  # nothing re-created or orphaned
    assert await get_redis().get(f"bf:ai:streams:{user.id}") is None  # the slot came back

    model.target = None  # and the user can carry on with a new conversation
    r = await ask(c, paper, "BGP design")
    assert r.status_code == 200 and parse_sse(r.text)[0][1]["conversation_id"] != cid


async def test_explain_follow_up_on_a_conversation_deleted_before_the_start_is_404(login, resolver, monkeypatch):
    model = use(monkeypatch, DeletingLLM(REPLY))
    user, c = await login("a@example.com")
    paper = await paper_with_pages(c)
    cid = parse_sse((await explain(c, paper)).text)[0][1]["conversation_id"]

    model.target = cid
    r = await explain(c, paper, conversation_id=cid)
    assert r.status_code == 404, r.text
    assert await message_count(cid) == 0
    assert await get_redis().get(f"bf:ai:streams:{user.id}") is None


async def test_cross_follow_up_on_a_conversation_deleted_before_the_start_is_404(login, resolver, monkeypatch):
    model = use(monkeypatch, DeletingLLM(REPLY))
    _, c = await login("a@example.com")
    await make_paper(c, "Clos fabrics", CHUNKS)
    cid = parse_sse((await ask_all(c)).text)[0][1]["conversation_id"]

    model.target = cid
    assert (await ask_all(c, "BGP design", conversation_id=cid)).status_code == 404
    assert await message_count(cid) == 0
    assert (await c.get(URL)).json() == []


# ---------------------------------------------------------------- deleted while the answer streams
async def test_conversation_deleted_mid_stream_drops_the_answer_quietly(login, resolver, caplog):
    user, c = await login("a@example.com")
    run, cid = await make_run(user, c, FakeLLM("w1 w2 w3", delay=0.02))
    out: list[str] = []
    async for chunk in stream_chat(run, FakeRequest()):
        out.append(chunk)
        if len(out) == 2:  # after meta and the first delta
            assert (await c.delete(f"{URL}/{cid}")).status_code == 204

    events = [name for name, _ in parse_sse("".join(out))]
    assert events[0] == "meta" and events[-1] == "done" and "error" not in events
    assert await message_count(cid) == 0  # the answer is not attached to a deleted conversation
    async with get_sessionmaker()() as db:
        assert (await db.get(ChatConversation, uuid.UUID(cid))) is None  # and the conversation is not re-created
    assert "saving the chat answer failed" not in caplog.text
    assert await get_redis().get(f"bf:ai:streams:{user.id}") is None


# ---------------------------------------------------------------- viewers and membership
async def test_viewer_deletes_their_own_conversation_but_not_through_the_workspace_owner(login, resolver, fake):
    _, owner = await login("owner@example.com")
    _, viewer = await login("viewer@example.com")
    ws = (await owner.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]
    await join_workspace(owner, viewer, ws, "viewer@example.com", "viewer")
    paper = await make_paper(owner, "Shared", CHUNKS, workspace_id=ws)
    cid = parse_sse((await ask(viewer, paper)).text)[0][1]["conversation_id"]

    assert (await owner.delete(f"{URL}/{cid}")).status_code == 404  # being the workspace owner is not enough
    assert (await conversation(viewer, cid))["workspace_id"] == ws
    assert (await viewer.delete(f"{URL}/{cid}")).status_code == 204  # deleting your own needs no editor role
    assert (await viewer.get(URL)).json() == []


async def test_rejoining_the_workspace_shows_the_conversation_again(login):
    _, a = await login("a@example.com")
    bu, b = await login("b@example.com")
    ws = (await a.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]
    await join_workspace(a, b, ws, "b@example.com", "editor")
    conv = await make_conv(bu, ws)
    assert (await b.delete(f"{API}/workspaces/{ws}/members/{bu.id}")).status_code == 204
    assert (await b.get(f"{URL}/{conv}")).status_code == 404

    await join_workspace(a, b, ws, "b@example.com", "viewer")  # hidden while away, not deleted
    detail = await conversation(b, conv)
    assert detail["id"] == conv and len(detail["messages"]) == 2
    assert [i["id"] for i in (await b.get(URL)).json()] == [conv]


async def test_removing_the_workspace_removes_its_conversations(login):
    me, c = await login("a@example.com")
    ws = (await c.post(f"{API}/workspaces", json={"name": "Lab"})).json()["id"]
    paper = await add_paper_in(c, ws)
    in_lab, on_paper = await make_conv(me, ws), await make_conv(me, ws, paper)
    personal = await make_conv(me, await personal_ws(c))
    async with get_sessionmaker()() as db:
        await db.execute(delete(Workspace).where(Workspace.id == uuid.UUID(ws)))
        await db.commit()
    assert [i["id"] for i in (await c.get(URL)).json()] == [personal]
    for conv in (in_lab, on_paper):
        assert await message_count(conv) == 0
        assert (await c.get(f"{URL}/{conv}")).status_code == 404


async def add_paper_in(c, ws) -> str:
    r = await c.post(f"{API}/papers/metadata-only", json={"title": "Lab paper", "workspace_id": ws})
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def test_conversation_of_a_paper_in_the_trash_can_still_be_read_and_deleted(login):
    me, c = await login("a@example.com")
    ws = await personal_ws(c)
    paper = await add_paper_in(c, ws)
    conv = await make_conv(me, ws, paper)
    assert (await c.delete(f"{API}/papers/{paper}")).status_code == 204
    assert (await c.get(URL, params={"paper_id": paper})).status_code == 404  # the paper filter hides it
    assert [i["id"] for i in (await c.get(URL)).json()] == [conv]
    assert (await c.delete(f"{URL}/{conv}")).status_code == 204  # the user can still clean up
    assert await message_count(conv) == 0


# ---------------------------------------------------------------- malformed input
@pytest.mark.parametrize("bad", ["%00", f"{uuid.uuid4()}%00", "%20", "x" * 300])
async def test_malformed_conversation_id_is_422_not_500(login, bad):
    _, c = await login("a@example.com")
    assert (await c.get(f"{URL}/{bad}")).status_code == 422
    assert (await c.delete(f"{URL}/{bad}")).status_code == 422


@pytest.mark.parametrize("bad", [NUL, f"{uuid.uuid4()}{NUL}", ""])
async def test_conversation_list_paper_id_with_a_nul_is_422(login, bad):
    _, c = await login("a@example.com")
    assert (await c.get(URL, params={"paper_id": bad})).status_code == 422


@pytest.mark.parametrize("field", ["conversation_id", "paper_id", "workspace_id"])
async def test_chat_body_ids_with_a_nul_are_422_and_nothing_is_saved(login, resolver, fake, field):
    _, c = await login("a@example.com")
    r = await c.post(f"{API}/chat", json={"message": "BGP routing", field: f"{uuid.uuid4()}{NUL}"})
    assert r.status_code == 422 and fake.calls == []
    assert (await c.get(URL)).json() == []


# ---------------------------------------------------------------- paging
async def test_paging_edges_and_ties(login):
    me, c = await login("a@example.com")
    ws = await personal_ws(c)
    ids = [await make_conv(me, ws, question=f"q{i}", with_answer=False) for i in range(3)]
    assert len((await c.get(URL, params={"limit": 200})).json()) == 3  # the maximum is accepted
    assert (await c.get(URL, params={"offset": 3})).json() == []
    assert (await c.get(URL, params={"offset": 10_000})).json() == []

    async with get_sessionmaker()() as db:  # equal activity times: the order falls back to the id, stable over pages
        await db.execute(update(ChatConversation).values(updated_at=func.now()))
        await db.commit()
    paged = [(await c.get(URL, params={"limit": 1, "offset": i})).json()[0]["id"] for i in range(3)]
    assert paged == sorted(ids) == [i["id"] for i in (await c.get(URL)).json()]


# ---------------------------------------------------------------- token scopes
async def test_use_ai_alone_cannot_list_or_delete_conversations(login, resolver, fake, pat_client):
    me, c = await login("a@example.com")
    conv = await make_conv(me, await personal_ws(c))
    ai_only = await pat_client(c, ("use:ai",))
    assert (await ai_only.get(URL)).status_code == 403
    assert (await ai_only.delete(f"{URL}/{conv}")).status_code == 403
    assert await message_count(conv) == 2


async def test_continuing_a_conversation_needs_only_use_ai(login, resolver, fake, pat_client):
    _, c = await login("a@example.com")
    paper = await make_paper(c, "Clos fabrics", CHUNKS)
    cid = parse_sse((await ask(c, paper)).text)[0][1]["conversation_id"]
    reader = await pat_client(c, ("read:papers", "write:papers"))
    assert (await ask(reader, paper, conversation_id=cid)).status_code == 403  # no use:ai
    ai_only = await pat_client(c, ("use:ai",))
    r = await ask(ai_only, paper, "BGP design", conversation_id=cid)
    assert r.status_code == 200 and parse_sse(r.text)[0][1]["conversation_id"] == cid
    assert len((await conversation(c, cid))["messages"]) == 4


# ---------------------------------------------------------------- concurrent deletes
async def test_concurrent_deletes_of_one_conversation_never_500(login):
    me, c = await login("a@example.com")
    conv = await make_conv(me, await personal_ws(c))
    codes = sorted(r.status_code for r in await asyncio.gather(*(c.delete(f"{URL}/{conv}") for _ in range(4))))
    assert set(codes) <= {204, 404} and 204 in codes
    assert await message_count(conv) == 0
