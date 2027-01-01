"""biblitide-mcp's requests replayed against the real API with a PAT.

mcp/tests/test_contract.py checks that every MCP tool sends exactly the requests in fixtures/mcp_contract.json and
works with exactly the response fields listed there. This file is the other half: the same requests, with a
read:papers + write:papers PAT and no cookie or Origin (as the MCP server sends them), get a 2xx answer from the real
API whose fields have the types the tools read. If an endpoint or a field the MCP server uses changes, this fails.
"""

import json
import uuid
from pathlib import Path

from app.db.session import get_sessionmaker
from app.models.chunk import PaperChunk

API = "/api/v1"
CONTRACT = json.loads((Path(__file__).parent / "fixtures" / "mcp_contract.json").read_text())
BBOX = [{"x1": 50, "y1": 738, "x2": 200, "y2": 758, "width": 612, "height": 792}]
RECT = {"x1": 1, "y1": 1, "x2": 10, "y2": 10, "width": 100, "height": 100, "pageNumber": 1}


def check_shape(real, sample, where="response"):
    """``real`` has every field of ``sample`` with the same JSON type (null in the sample: any type)."""
    if sample is None:
        return
    if isinstance(sample, bool):
        assert isinstance(real, bool), f"{where}: {real!r} is not a boolean"
    elif isinstance(sample, int):
        assert isinstance(real, int) and not isinstance(real, bool), f"{where}: {real!r} is not an integer"
    elif isinstance(sample, float):
        assert isinstance(real, int | float) and not isinstance(real, bool), f"{where}: {real!r} is not a number"
    elif isinstance(sample, str):
        assert isinstance(real, str), f"{where}: {real!r} is not a string"
    elif isinstance(sample, list):
        assert isinstance(real, list) and real, f"{where}: expected a non-empty list, got {real!r}"
        for i, item in enumerate(real):
            check_shape(item, sample[0], f"{where}[{i}]")
    elif isinstance(sample, dict):
        assert isinstance(real, dict), f"{where}: {real!r} is not an object"
        for key, value in sample.items():
            assert key in real, f"{where}: no field {key!r}"
            check_shape(real[key], value, f"{where}.{key}")


async def contract_paper(session):
    """A paper with every field the tools read: authors, tag, status, one indexed passage and one annotation."""
    r = await session.post(f"{API}/papers/metadata-only", json={"title": "Contract paper"})
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    r = await session.patch(
        f"{API}/papers/{pid}",
        json={"status": "unread", "tags": ["mcp"], "authors": [{"given": "Ada", "family": "Lovelace"}]},
    )
    assert r.status_code == 200, r.text
    async with get_sessionmaker()() as db:
        db.add(
            PaperChunk(
                paper_id=uuid.UUID(pid), chunk_index=0, page_number=1, section="1 Intro",
                text="A passage about the zebrafinch for the MCP contract.", bboxes=BBOX,
            )
        )
        await db.commit()
    r = await session.post(
        f"{API}/papers/{pid}/annotations",
        json={"kind": "highlight", "page_number": 1, "position": {"boundingRect": RECT, "rects": []},
              "content_text": "zebrafinch", "comment": "check this"},
    )
    assert r.status_code == 201, r.text
    return pid


def fill(value, pid):
    return json.loads(json.dumps(value).replace("{paper_id}", pid))


async def test_mcp_requests_work_against_the_real_api(login, pat_client, resolver):
    _, session = await login("mcp@example.com")
    mcp = await pat_client(session, ("read:papers", "write:papers"))
    mcp.headers.update(CONTRACT["headers"])
    assert "Origin" not in mcp.headers and not mcp.cookies
    pid = await contract_paper(session)

    assert {c["tool"] for c in CONTRACT["calls"]} >= {
        "search_library", "list_papers", "get_paper", "read_pages", "list_annotations", "format_bibliography",
        "add_note",
    }
    for call in CONTRACT["calls"]:
        for want in fill(call["requests"], pid):
            label = f"{call['tool']}: {want['method']} {want['path']}"
            r = await mcp.request(
                want["method"], API + want["path"], params=want["params"] or None, json=want.get("json")
            )
            assert r.status_code == 200, f"{label} -> {r.status_code} {r.text}"
            if "response_text" in want:
                assert r.headers["content-type"].startswith("text/plain"), label
                assert r.text.strip(), f"{label}: empty bibliography"
                for name in want.get("response_headers", {}):
                    assert name in r.headers, f"{label}: no {name} header"
                continue
            assert "json" in r.headers["content-type"], label
            check_shape(r.json(), want["response"], label)

    # The answers are about the contract paper (not just well-typed): search finds its passage, the note was appended.
    hits = (await mcp.get(f"{API}/search", params={"q": "zebrafinch", "mode": "keyword"})).json()
    assert [h["paper_id"] for h in hits] == [pid] and hits[0]["page_number"] == 1
    detail = (await session.get(f"{API}/papers/{pid}")).json()
    assert detail["notes_md"].endswith("Read via MCP.")
