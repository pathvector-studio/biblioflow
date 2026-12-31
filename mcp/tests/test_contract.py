"""The MCP tools against the shared API contract (backend/tests/fixtures/mcp_contract.json).

Each tool must send exactly the contract's requests, in order, with the PAT and no cookie, and must work when the API
answers with only the contract's response fields. backend/tests/test_mcp_contract.py replays the same requests against
the real API with a PAT, so a change on either side that breaks the other fails one of the two suites.
"""

import json
import uuid
from pathlib import Path

import httpx
import pytest

from biblitide_mcp.client import BiblioflowClient, Config
from biblitide_mcp.server import build_server

CONTRACT = json.loads(
    (Path(__file__).resolve().parents[2] / "backend" / "tests" / "fixtures" / "mcp_contract.json").read_text()
)
PID = str(uuid.uuid4())
TOKEN = "bf_pat_contract"


def fill(value):
    """Replace the "{paper_id}" placeholder everywhere in a contract value."""
    return json.loads(json.dumps(value).replace("{paper_id}", PID))


def make(expected):
    pending = list(expected)

    def handler(request: httpx.Request) -> httpx.Response:
        assert pending, f"unexpected extra request {request.method} {request.url}"
        want = pending.pop(0)
        assert request.method == want["method"]
        assert request.url.path == "/api/v1" + want["path"]
        assert dict(request.url.params) == want["params"]
        assert request.headers["authorization"] == f"Bearer {TOKEN}"
        for name, value in CONTRACT["headers"].items():
            assert request.headers[name] == value
        assert "cookie" not in request.headers and "origin" not in request.headers
        if "json" in want:
            assert json.loads(request.content) == want["json"]
        else:
            assert not request.content
        headers = want.get("response_headers", {})
        if "response_text" in want:
            return httpx.Response(
                200, text=want["response_text"], headers={**headers, "content-type": "text/plain; charset=utf-8"}
            )
        return httpx.Response(200, json=want["response"], headers=headers)

    client = BiblioflowClient(
        Config(url="https://bf.example.com", token=TOKEN), transport=httpx.MockTransport(handler)
    )
    return build_server(client), pending


async def test_every_tool_is_in_the_contract():
    server, _ = make([])
    assert {t.name for t in await server.list_tools()} == {c["tool"] for c in CONTRACT["calls"]}


@pytest.mark.parametrize(
    "call", CONTRACT["calls"], ids=[f"{c['tool']}-{i}" for i, c in enumerate(CONTRACT["calls"])]
)
async def test_tool_sends_the_contract_requests(call):
    call = fill(call)
    server, pending = make(call["requests"])
    result = await server.call_tool(call["tool"], call["args"])
    content = result[0] if isinstance(result, tuple) else result
    text = "\n".join(c.text for c in content)
    assert pending == [], "the tool did not send every contract request"
    assert text and "Error" not in text.split("\n", 1)[0]
