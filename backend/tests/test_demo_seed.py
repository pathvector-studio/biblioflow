"""Tests for scripts/demo-seed.py: synthetic PDF/BibTeX generation, CLI guards, and idempotent API seeding."""

from __future__ import annotations

import asyncio
import importlib.util
import io
import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[2]
SEED_SCRIPT = ROOT / "scripts" / "demo-seed.py"
if not SEED_SCRIPT.exists():  # docker test runs mount only backend/; CI runs from the full checkout
    pytest.skip("scripts/demo-seed.py is not in this checkout", allow_module_level=True)


def _load_module():
    spec = importlib.util.spec_from_file_location("demo_seed", SEED_SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["demo_seed"] = mod
    spec.loader.exec_module(mod)
    return mod


demo_seed = _load_module()


class _AsyncClientBridge:
    """Sync adapter that forwards ``demo_seed.seed_demo`` requests to an async httpx ``AsyncClient``."""

    def __init__(self, async_client, loop: asyncio.AbstractEventLoop, base_url: str = "http://localhost:3195") -> None:
        self._client = async_client
        self._loop = loop
        self.base_url = base_url

    def request(
        self,
        method: str,
        path: str,
        *,
        json_body: Any = None,
        raw_body: bytes | None = None,
        content_type: str | None = None,
    ) -> tuple[int, Any]:
        async def _call():
            headers: dict[str, str] = {}
            kwargs: dict[str, Any] = {}
            if json_body is not None:
                kwargs["json"] = json_body
            elif raw_body is not None:
                kwargs["content"] = raw_body
                if content_type:
                    headers["Content-Type"] = content_type
            if headers:
                kwargs["headers"] = headers
            resp = await self._client.request(method, f"/api/v1{path}", **kwargs)
            try:
                parsed = resp.json() if resp.content else None
            except ValueError:
                parsed = resp.text
            return resp.status_code, parsed

        fut = asyncio.run_coroutine_threadsafe(_call(), self._loop)
        return fut.result(timeout=30)


# ------------------------------------------------------------------ Pure unit tests
def test_build_synthetic_pdf_is_valid_and_extractable() -> None:
    pdf_items = [item for item in demo_seed.DEMO_ITEMS if item.pdf_pages]
    assert len(pdf_items) == 4
    for item in pdf_items:
        raw = demo_seed.build_synthetic_pdf(item.pdf_pages)
        assert raw.startswith(b"%PDF-1.4\n")
        assert raw.endswith(b"%%EOF\n")
        reader = PdfReader(io.BytesIO(raw))
        assert len(reader.pages) == len(item.pdf_pages)
        full_text = "\n".join(page.extract_text() or "" for page in reader.pages)
        assert "Abstract" in full_text
        assert item.title[:20] in full_text


def test_build_demo_bibtex_has_no_external_identifiers_and_excludes_books() -> None:
    raw = demo_seed.build_demo_bibtex(demo_seed.DEMO_ITEMS).decode("utf-8")
    assert "@article{" in raw
    assert "@phdthesis{" in raw
    assert "@incollection{" in raw
    assert "@book{" not in raw
    # No DOI or arXiv IDs so Biblitide never calls upstream metadata APIs
    assert "doi =" not in raw.lower()
    assert "eprint =" not in raw.lower()
    assert "arxiv" not in raw.lower()


def test_default_origin_maps_loopback_to_localhost() -> None:
    assert demo_seed._default_origin("http://127.0.0.1:3195") == "http://localhost:3195"
    assert demo_seed._default_origin("http://localhost:3000") == "http://localhost:3000"
    assert demo_seed._default_origin("https://papers.example.com") == "https://papers.example.com"


def test_cli_rejects_missing_credentials_and_bad_args() -> None:
    env = {k: v for k, v in os.environ.items() if k not in ("BF_DEMO_PASSWORD", "BF_DEMO_PAT")}
    res = subprocess.run(
        [sys.executable, str(SEED_SCRIPT), "--url", "http://127.0.0.1:3195"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 2
    assert "BF_DEMO_PASSWORD" in res.stderr

    res_neg = subprocess.run(
        [sys.executable, str(SEED_SCRIPT), "--wait-index", "-1"],
        env={**env, "BF_DEMO_PASSWORD": "dummy-not-used"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_neg.returncode == 2
    assert "dummy-not-used" not in res_neg.stderr
    assert "dummy-not-used" not in res_neg.stdout


# ------------------------------------------------------------------ Full API integration tests
@pytest.mark.asyncio
async def test_seed_demo_creates_dataset_and_is_idempotent(login, storage, enqueued, tmp_path: Path) -> None:
    _user, client = await login("demo-seed-owner@example.com")
    loop = asyncio.get_running_loop()
    bridge = _AsyncClientBridge(client, loop)
    pat_file = tmp_path / "demo-mcp.env"

    # First run: creates everything cleanly
    r1 = await asyncio.to_thread(
        demo_seed.seed_demo,
        bridge,
        workspace_name="JANOG Demo Lab",
        wait_index_seconds=0,
        create_pat_path=pat_file,
    )
    assert r1.workspace_created is True
    assert r1.collections_created == len(demo_seed.DEMO_COLLECTIONS)
    assert r1.collections_existing == 0
    assert r1.papers_created == len(demo_seed.DEMO_ITEMS)
    assert r1.papers_existing == 0
    assert r1.pdfs_uploaded == 4
    assert r1.pdfs_existing == 0
    assert r1.annotations_created == 4
    assert r1.annotations_existing == 0
    assert r1.relations_linked == len(demo_seed.DEMO_RELATIONS)
    assert r1.saved_searches_created == len(demo_seed.DEMO_SAVED_SEARCHES)
    assert r1.pat_written == str(pat_file)

    # PAT file exists, is mode 0600, and contains a valid read-only PAT
    mode = stat.S_IMODE(pat_file.stat().st_mode)
    assert mode == 0o600
    pat_text = pat_file.read_text(encoding="utf-8")
    assert "BIBLITIDE_URL=" in pat_text
    assert "BIBLITIDE_TOKEN=bf_pat_" in pat_text

    # Verify PDFs were stored on disk and queued for worker indexing
    assert sum(1 for job in enqueued.jobs if job[0] == "process_paper") == 4
    stored_pdfs = list(storage.library.rglob("*.pdf"))
    assert len(stored_pdfs) == 4

    # Second run: 100% idempotent — nothing duplicated
    r2 = await asyncio.to_thread(
        demo_seed.seed_demo,
        bridge,
        workspace_name="JANOG Demo Lab",
        wait_index_seconds=0,
    )
    assert r2.workspace_id == r1.workspace_id
    assert r2.workspace_created is False
    assert r2.collections_created == 0
    assert r2.collections_existing == len(demo_seed.DEMO_COLLECTIONS)
    assert r2.papers_created == 0
    assert r2.papers_existing == len(demo_seed.DEMO_ITEMS)
    assert r2.pdfs_uploaded == 0
    assert r2.pdfs_existing == 4
    assert r2.papers_patched == 0
    assert r2.annotations_created == 0
    assert r2.annotations_existing == 4
    assert r2.saved_searches_created == 0
    assert r2.saved_searches_existing == len(demo_seed.DEMO_SAVED_SEARCHES)

    # Confirm exact counts via public API
    papers = (await client.get(f"/api/v1/papers/light?workspace_id={r1.workspace_id}&limit=50")).json()
    assert len(papers) == len(demo_seed.DEMO_ITEMS)
    item_types = {p["item_type"] for p in papers}
    assert {"paper", "phdthesis", "chapter", "book"}.issubset(item_types)

    # Confirm bibliography export works on the synthetic items
    bib_resp = await client.get(f"/api/v1/bibliography?style=ieee&format=text&workspace_id={r1.workspace_id}")
    assert bib_resp.status_code == 200
    assert "Synthetic Study of BGP EVPN Fabric Convergence" in bib_resp.text


@pytest.mark.asyncio
async def test_seed_demo_with_pat_requires_existing_workspace(login, pat_client, storage, enqueued) -> None:
    _user, session_c = await login("demo-pat-owner@example.com")
    pat_c = await pat_client(session_c, scopes=("read:papers", "write:papers"))
    loop = asyncio.get_running_loop()
    bridge = _AsyncClientBridge(pat_c, loop)

    # Creating a new workspace with a PAT must fail with an actionable error
    with pytest.raises(demo_seed.SeedError, match="Cannot create workspace"):
        await asyncio.to_thread(
            demo_seed.seed_demo,
            bridge,
            workspace_name="New Workspace Via PAT",
            wait_index_seconds=0,
        )

    # Seeding into the existing personal workspace via --workspace-id works
    ws_list = (await pat_c.get("/api/v1/workspaces")).json()
    personal_id = ws_list[0]["id"]
    report = await asyncio.to_thread(
        demo_seed.seed_demo,
        bridge,
        workspace_id=personal_id,
        wait_index_seconds=0,
    )
    assert report.workspace_id == personal_id
    assert report.papers_created == len(demo_seed.DEMO_ITEMS)
    assert report.pdfs_uploaded == 4


@pytest.mark.asyncio
async def test_seed_demo_wait_index_verifies_keyword_search(login, storage, enqueued) -> None:
    from app.workers.tasks import process_paper

    _user, client = await login("demo-index-owner@example.com")
    loop = asyncio.get_running_loop()
    bridge = _AsyncClientBridge(client, loop)

    r1 = await asyncio.to_thread(
        demo_seed.seed_demo,
        bridge,
        workspace_name="JANOG Index Check",
        wait_index_seconds=0,
    )
    for fn, paper_id in enqueued.jobs:
        if fn == "process_paper":
            await process_paper({}, paper_id)

    # Re-run with wait_index_seconds > 0: polls ready status and checks keyword search
    r2 = await asyncio.to_thread(
        demo_seed.seed_demo,
        bridge,
        workspace_name="JANOG Index Check",
        wait_index_seconds=5.0,
        poll_interval=0.1,
    )
    assert r2.workspace_id == r1.workspace_id
    assert r2.indexed_ready == 4
    assert r2.search_hits is not None and r2.search_hits >= 1
