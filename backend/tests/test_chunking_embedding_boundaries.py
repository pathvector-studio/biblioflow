"""Boundary tests for text chunking, embedding providers/server/config, and worker/backfill edge cases."""

from __future__ import annotations

import json
import uuid

import httpx
import numpy as np
import pytest
from arq import Retry
from fastapi.testclient import TestClient
from pydantic import ValidationError
from pypdf import PdfWriter
from sqlalchemy import text

from app.db.session import get_sessionmaker
from app.embedder import model as embedder_model
from app.embedder import server as embedder_server
from app.embedder import spec
from app.embedder.model import OnnxEmbedder
from app.embedder.server import MAX_BODY_BYTES, create_app
from app.models.paper import IndexStatus, Paper
from app.services import chunking, embedding
from app.services.chunking import (
    CHUNK_TARGET_CHARS,
    HEADING_MAX_CHARS,
    Line,
    _bbox,
    _is_heading,
    _Run,
    _to_line,
    chunk_pages,
    extract_chunks,
    page_lines,
)
from app.services.embedding import EmbeddingError, FakeEmbedder, ModelNotReady, current_model_id
from app.services.embedding.base import DIMENSION, MAX_TEXT_CHARS, check_vectors, clip
from app.services.embedding.providers import LocalEmbedder, OpenAIEmbedder, VoyageEmbedder
from app.services.pdf import InvalidPdf
from app.services.search import rrf
from app.workers.tasks import backfill_embeddings_core, embed_paper, process_paper
from tests.helpers import FakePool
from tests.pdfgen import make_pdf_pages
from tests.test_embedding import make_tiny_model
from tests.test_embedding import settings as make_settings
from tests.test_model_lifecycle import indexed_paper
from tests.test_search_api import API, make_paper

VEC = [0.5] * DIMENSION
MODEL = "fake@test"


def _write_pdf(tmp_path, name: str, pages: list[list[tuple[float, str]]], **kw):
    path = tmp_path / name
    path.write_bytes(make_pdf_pages(pages, **kw))
    return path


# ---------------------------------------------------------------- chunking: empty, whitespace, special chars
def test_chunk_pages_empty_and_blank_pages():
    assert chunk_pages([]) == []
    assert chunk_pages([(612, 792, [])]) == []
    assert chunk_pages([(612, 792, []), (612, 792, [])]) == []


def test_chunk_pages_skips_blank_page_and_preserves_section_across_it():
    head = Line("1 Introduction", 50, 700, 180, 715, 14)
    p1 = Line("first page body text", 50, 660, 220, 670, 10)
    p3 = Line("third page body text", 50, 700, 220, 710, 10)
    chunks = chunk_pages([(612, 792, [head, p1]), (612, 792, []), (612, 792, [p3])])
    assert [(c.page_number, c.section) for c in chunks] == [(1, "1 Introduction"), (3, "1 Introduction")]
    assert chunks[1].text == "third page body text"


def test_extract_chunks_blank_and_whitespace_only_pdf(tmp_path):
    path = _write_pdf(tmp_path, "blank.pdf", [[], [(10, "   \t   ")], []])
    res = extract_chunks(path)
    assert res.page_count == 3
    assert res.chunks == []


def test_to_line_strips_control_chars_and_drops_control_only_runs():
    # Runs of only control characters (including ASCII whitespace controls like 0x1f or spaces between controls)
    # produce no line instead of a whitespace-only line.
    assert _to_line([_Run("\x00\x01\x07\x1f\x7f", 50, 700, 10, 80)]) is None
    assert _to_line([_Run("\x00 \x07", 50, 700, 10, 80)]) is None
    # Control characters embedded in real text are stripped without leaving NUL bytes or doubled spaces.
    ln = _to_line([_Run("alpha\x00beta\x07gamma", 50, 700, 10, 140)])
    assert ln is not None
    assert ln.text == "alphabetagamma"
    assert "\x00" not in ln.text
    spaced = _to_line([_Run("alpha \x00 beta", 50, 700, 10, 140)])
    assert spaced is not None and spaced.text == "alpha beta"


def test_page_lines_ignores_whitespace_newlines_tiny_font_and_bad_matrices():
    class FakePage:
        def extract_text(self, visitor_text):
            visitor_text("\n\r\t   ", [1, 0, 0, 1, 0, 0], [1, 0, 0, 1, 50, 700], None, 10)
            visitor_text("too tiny", [1, 0, 0, 1, 0, 0], [1, 0, 0, 1, 50, 680], None, 0.05)
            visitor_text("zero size", [1, 0, 0, 1, 0, 0], [1, 0, 0, 1, 50, 660], None, 0)
            visitor_text("bad matrix", [1, 0, 0, 1, 0, 0], ["bad", 0, 0, 1, 50, 640], None, 10)
            visitor_text("kept\nline", [1, 0, 0, 1, 0, 0], [1, 0, 0, 1, 50, 620], None, 10)

    lines = page_lines(FakePage())
    assert [ln.text for ln in lines] == ["kept line"]


def test_page_lines_swallows_broken_page_but_reraises_recursion_error():
    class BrokenPage:
        def extract_text(self, visitor_text):
            raise ValueError("corrupt content stream")

    class DeepPage:
        def extract_text(self, visitor_text):
            raise RecursionError("too deep")

    assert page_lines(BrokenPage()) == []
    with pytest.raises(RecursionError):
        page_lines(DeepPage())


def test_page_lines_merges_same_baseline_and_splits_on_left_jump():
    class TwoColPage:
        def extract_text(self, visitor_text):
            # Two runs on same baseline progressing right -> merged into one line.
            visitor_text("hello", [1, 0, 0, 1, 0, 0], [1, 0, 0, 1, 50, 700], None, 10)
            visitor_text("world", [1, 0, 0, 1, 0, 0], [1, 0, 0, 1, 90, 700], None, 10)
            # Jump back to the left on the same y -> starts a new line.
            visitor_text("reset", [1, 0, 0, 1, 0, 0], [1, 0, 0, 1, 40, 700], None, 10)

    lines = page_lines(TwoColPage())
    assert [ln.text for ln in lines] == ["hello world", "reset"]


def test_chunk_pages_special_symbols_unicode_and_cjk():
    lines = [
        Line("--- === *** !!! ???", 50, 720, 200, 730, 10),
        Line("∑∫∂∇±∞≠≤≥", 50, 700, 200, 710, 10),
        Line("日本語の本文テキストと記号！？", 50, 680, 260, 690, 10),
    ]
    chunks = chunk_pages([(612, 792, lines)])
    assert len(chunks) == 1
    assert chunks[0].section is None
    assert chunks[0].text.splitlines() == [ln.text for ln in lines]
    assert len(chunks[0].bboxes) == 3


def test_wide_cjk_advance_exceeds_ascii_advance():
    class WidePage:
        def extract_text(self, visitor_text):
            visitor_text("aaaa", [1, 0, 0, 1, 0, 0], [1, 0, 0, 1, 50, 720], None, 10)
            visitor_text("漢字仮名", [1, 0, 0, 1, 0, 0], [1, 0, 0, 1, 50, 680], None, 10)

    ascii_ln, cjk_ln = page_lines(WidePage())
    assert (cjk_ln.x2 - cjk_ln.x1) > (ascii_ln.x2 - ascii_ln.x1)


# ---------------------------------------------------------------- chunking: huge text, exact target, bboxes, headings
def test_chunk_pages_exact_target_and_target_plus_one():
    exact = Line("a" * 100, 50, 700, 400, 710, 10)
    chunks_exact = chunk_pages([(612, 792, [exact])], target=100)
    assert len(chunks_exact) == 1 and chunks_exact[0].text == "a" * 100

    over = Line("b" * 101, 50, 700, 400, 710, 10)
    chunks_over = chunk_pages([(612, 792, [over])], target=100)
    assert len(chunks_over) == 2
    assert chunks_over[0].text == "b" * 100
    assert chunks_over[1].text == "b" * 100 + "\nb"


def test_chunk_pages_huge_single_line_splits_cleanly():
    huge = Line("x" * 25_000, 50, 700, 500, 710, 10)
    chunks = chunk_pages([(612, 792, [huge])], target=CHUNK_TARGET_CHARS)
    # 25_000 / 1200 = 21 pieces; each chunk after the first carries 1 overlap piece.
    assert len(chunks) == 21
    assert all(c.page_number == 1 for c in chunks)
    assert all(len(c.bboxes) == len(c.text.splitlines()) for c in chunks)
    assert chunks[0].text == "x" * CHUNK_TARGET_CHARS
    assert chunks[-1].text.splitlines()[-1] == "x" * (25_000 % CHUNK_TARGET_CHARS)


def test_bbox_clamps_out_of_page_coordinates():
    ln = Line("clipped", -20.123, -5.5, 900.999, 1000.4, 10)
    box = _bbox(ln, 612.0, 792.0)
    assert box == {"x1": 0.0, "y1": 0.0, "x2": 612.0, "y2": 792.0, "width": 612.0, "height": 792.0}


def test_heading_boundaries_and_appendix_after_references():
    body = 10.0
    # Zero/negative body -> never a heading.
    assert _is_heading(Line("Abstract", 50, 700, 120, 710, 10), 0.0) is False
    # Over HEADING_MAX_CHARS -> never a heading even with large font.
    assert _is_heading(Line("A" * (HEADING_MAX_CHARS + 1), 50, 700, 500, 720, 24), body) is False
    assert _is_heading(Line("A" * HEADING_MAX_CHARS, 50, 700, 500, 720, 14), body) is True
    # Smaller than 0.95 * body -> never a heading even for known title.
    assert _is_heading(Line("Abstract", 50, 700, 120, 709, 9.0), body) is False
    # Numbered heading with >12 words or trailing comma/semicolon -> rejected.
    assert _is_heading(Line("1. " + " ".join(["Word"] * 13), 50, 700, 500, 710, 10), body) is False
    assert _is_heading(Line("1. Method,", 50, 700, 200, 710, 10), body) is False
    assert _is_heading(Line("1. Method;", 50, 700, 200, 710, 10), body) is False
    # Roman numeral and lettered headings at body size -> accepted.
    assert _is_heading(Line("IV. Evaluation", 50, 700, 200, 710, 10), body) is True
    assert _is_heading(Line("A. Proof Sketch", 50, 700, 200, 710, 10), body) is True

    # Inside References, numbered entries are ignored, but a known heading like Appendix resumes heading updates.
    page1 = [
        Line("plain body text of the paper goes here", 50, 760, 300, 770, 10),
        Line("plain body text of the paper goes here", 50, 745, 300, 755, 10),
        Line("References", 50, 720, 120, 730, 10),
        Line("1. Smith J. A paper on routing", 50, 705, 300, 715, 10),
    ]
    page2 = [
        Line("Appendix", 50, 720, 120, 730, 10),
        Line("extra proofs and derivations", 50, 705, 300, 715, 10),
    ]
    chunks = chunk_pages([(612, 792, page1), (612, 792, page2)], target=90)
    assert "References" in [c.section for c in chunks]
    assert "1. Smith J. A paper on routing" not in [c.section for c in chunks]
    assert chunks[-1].section == "Appendix"


def test_extract_chunks_page_limits_and_encryption(tmp_path, monkeypatch):
    # Zero-page PDF -> InvalidPdf.
    zero = tmp_path / "zero.pdf"
    w = PdfWriter()
    with zero.open("wb") as fh:
        w.write(fh)
    with pytest.raises(InvalidPdf, match="no pages"):
        extract_chunks(zero)

    # Too many pages -> InvalidPdf.
    monkeypatch.setattr(chunking, "MAX_CHUNK_PAGES", 2)
    three = _write_pdf(tmp_path, "three.pdf", [[(10, "p1")], [(10, "p2")], [(10, "p3")]])
    with pytest.raises(InvalidPdf, match="too many pages"):
        extract_chunks(three)

    # Password-protected PDF -> InvalidPdf.
    locked = tmp_path / "locked.pdf"
    w_locked = PdfWriter()
    w_locked.add_blank_page(612, 792)
    w_locked.encrypt(user_password="pw", owner_password="owner")
    with locked.open("wb") as fh:
        w_locked.write(fh)
    with pytest.raises(InvalidPdf, match="password-protected"):
        extract_chunks(locked)

    # Empty-user-password encrypted PDF -> decrypted and extracted.
    empty_pw = tmp_path / "empty_pw.pdf"
    w_open = PdfWriter()
    w_open.add_blank_page(612, 792)
    w_open.encrypt(user_password="", owner_password="owner")
    with empty_pw.open("wb") as fh:
        w_open.write(fh)
    res = extract_chunks(empty_pw)
    assert res.page_count == 1 and res.chunks == []


# ---------------------------------------------------------------- embedding: check_vectors, clip, providers, errors
@pytest.mark.parametrize(
    ("vectors", "expected", "match"),
    [
        (None, 1, "unexpected number"),
        ("not-a-list", 1, "unexpected number"),
        ({}, 1, "unexpected number"),
        ([], 1, "unexpected number"),
        ([VEC], 2, "unexpected number"),
        ([VEC, VEC, VEC], 2, "unexpected number"),
        (["not-a-vector"], 1, "wrong size"),
        ([None], 1, "wrong size"),
        ([[0.5] * (DIMENSION - 1)], 1, "wrong size"),
        ([[0.5] * (DIMENSION + 1)], 1, "wrong size"),
        ([VEC, [0.5] * 10], 2, "wrong size"),
    ],
)
def test_check_vectors_rejects_malformed_and_wrong_dimensions(vectors, expected, match):
    with pytest.raises(EmbeddingError, match=match):
        check_vectors(vectors, expected)


def test_check_vectors_and_clip_boundaries():
    assert check_vectors([], 0) == []
    assert check_vectors([VEC], 1) == [VEC]
    assert clip([]) == []
    assert clip(["", "a" * MAX_TEXT_CHARS, "b" * (MAX_TEXT_CHARS + 50)]) == [
        "",
        "a" * MAX_TEXT_CHARS,
        "b" * MAX_TEXT_CHARS,
    ]


async def test_local_embedder_malformed_answers_and_healthz_edge_cases():
    # Non-JSON 200 body -> EmbeddingError.
    html = LocalEmbedder("http://e", "int8", transport=httpx.MockTransport(lambda r: httpx.Response(200, text="<html>")))
    with pytest.raises(EmbeddingError, match="not JSON"):
        await html.embed(["a"], "query")

    # Non-dict JSON body -> EmbeddingError.
    arr = LocalEmbedder("http://e", "int8", transport=httpx.MockTransport(lambda r: httpx.Response(200, json=[VEC])))
    with pytest.raises(EmbeddingError, match="unexpected answer"):
        await arr.embed(["a"], "query")

    # Wrong vector count -> EmbeddingError.
    short = LocalEmbedder(
        "http://e", "int8", transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"vectors": [VEC]}))
    )
    with pytest.raises(EmbeddingError, match="unexpected number"):
        await short.embed(["a", "b"], "document")

    # Redirect is not followed -> HTTP 302 EmbeddingError.
    redir = LocalEmbedder(
        "http://e", "int8", transport=httpx.MockTransport(lambda r: httpx.Response(302, headers={"location": "http://x"}))
    )
    with pytest.raises(EmbeddingError, match="HTTP 302"):
        await redir.embed(["a"], "query")

    # /healthz edge cases -> "unreachable".
    assert await html.state() == "unreachable"
    assert await arr.state() == "unreachable"
    assert await redir.state() == "unreachable"

    def timeout_handler(request):
        raise httpx.ReadTimeout("slow")

    slow = LocalEmbedder("http://e", "int8", transport=httpx.MockTransport(timeout_handler))
    assert await slow.state() == "unreachable"


@pytest.mark.parametrize("cls", [VoyageEmbedder, OpenAIEmbedder])
async def test_external_providers_error_dimension_clip_and_no_secret_leak(cls):
    cred = "provider-cred-sentinel"

    # 503 on external providers is EmbeddingError (NOT ModelNotReady).
    t503 = httpx.MockTransport(lambda r: httpx.Response(503, text=f"upstream error echoing {cred}"))
    with pytest.raises(EmbeddingError) as exc:
        await cls(cred, "m", transport=t503).embed(["a"], "document")
    assert not isinstance(exc.value, ModelNotReady)
    assert "HTTP 503" in str(exc.value) and cred not in str(exc.value)

    # 401/429 do not leak credentials or response body.
    t401 = httpx.MockTransport(lambda r: httpx.Response(401, text=f"bad auth {cred}"))
    with pytest.raises(EmbeddingError) as exc401:
        await cls(cred, "m", transport=t401).embed(["a"], "query")
    assert "HTTP 401" in str(exc401.value) and cred not in str(exc401.value)

    # 302 redirect is refused (never forwards Authorization header).
    t302 = httpx.MockTransport(lambda r: httpx.Response(302, headers={"location": "https://other.example/e"}))
    with pytest.raises(EmbeddingError, match="HTTP 302"):
        await cls(cred, "m", transport=t302).embed(["a"], "query")

    # Malformed payloads: non-dict, missing data, non-dict item, missing embedding, wrong dim, wrong count.
    for payload, match in [
        (["not-a-dict"], "unexpected answer"),
        ({"data": "not-a-list"}, "unexpected answer"),
        ({"data": [123]}, "unexpected answer"),
        ({"data": [{"index": 0}]}, "unexpected answer"),
        ({"data": [{"index": 0, "embedding": [0.1] * 512}]}, "wrong size"),
        ({"data": [{"index": 0, "embedding": VEC}]}, "unexpected number"),
    ]:
        t = httpx.MockTransport(lambda r, p=payload: httpx.Response(200, json=p))
        n = 2 if match == "unexpected number" else 1
        with pytest.raises(EmbeddingError, match=match):
            await cls(cred, "m", transport=t).embed(["a"] * n, "document")

    # Input texts over MAX_TEXT_CHARS are clipped before sending.
    seen_inputs = []

    def ok_handler(request: httpx.Request) -> httpx.Response:
        seen_inputs.append(json.loads(request.content)["input"])
        return httpx.Response(200, json={"data": [{"index": 0, "embedding": VEC}]})

    out = await cls(cred, "m", transport=httpx.MockTransport(ok_handler)).embed(["z" * (MAX_TEXT_CHARS + 500)], "document")
    assert len(out) == 1 and len(seen_inputs[0][0]) == MAX_TEXT_CHARS


# ---------------------------------------------------------------- FakeEmbedder, OnnxEmbedder, server, config
async def test_fake_embedder_empty_whitespace_and_symbol_only_texts():
    fake = FakeEmbedder()
    assert await fake.embed([], "document") == []
    vecs = await fake.embed(["", "   \n\t  ", "!!! --- @@@"], "query")
    assert len(vecs) == 3
    for v in vecs:
        assert len(v) == DIMENSION
        assert sum(x * x for x in v) == pytest.approx(1.0)
        assert v[0] == 1.0 and all(x == 0.0 for x in v[1:])


def test_onnx_embedder_handles_unknown_symbols_and_empty_inputs(tmp_path):
    engine = OnnxEmbedder(*make_tiny_model(tmp_path), threads=1, max_tokens=4)
    # Unknown-only and punctuation-only tokens produce finite 1024-dim vectors (no NaN/Inf).
    out = engine.encode(["zzz", "!!! ---", "a b"])
    assert out.shape == (3, DIMENSION)
    assert np.all(np.isfinite(out))


def test_embedder_server_body_limit_and_special_texts(tmp_path):
    engine = OnnxEmbedder(*make_tiny_model(tmp_path), threads=1, max_tokens=4)
    with TestClient(create_app(engine, "m@1:int8")) as c:
        # Whitespace / symbol / special-character texts are accepted and return finite vectors.
        r = c.post("/embed", json={"texts": ["   \n\t", "∑∫∂", "a\x00b"], "kind": "query"})
        assert r.status_code == 200
        vecs = np.array(r.json()["vectors"])
        assert vecs.shape == (3, DIMENSION) and np.all(np.isfinite(vecs))

        # Invalid (non-numeric) Content-Length header is rejected with 413.
        bad_cl = c.post("/embed", content=b'{"texts":["a"]}', headers={"content-length": "not-a-number"})
        assert bad_cl.status_code == 413

        # Streaming body without Content-Length exceeding MAX_BODY_BYTES is rejected with 413.
        def big_chunks():
            chunk = b"a" * (256 * 1024)
            for _ in range((MAX_BODY_BYTES // len(chunk)) + 2):
                yield chunk

        streamed = c.post("/embed", content=big_chunks(), headers={"content-type": "application/json"})
        assert streamed.status_code == 413


def test_embedder_env_helpers(monkeypatch):
    # poll_seconds: invalid -> 10.0, tiny -> clamped to 0.05.
    monkeypatch.setenv("EMBEDDER_POLL_SECONDS", "not-a-float")
    assert embedder_server.poll_seconds() == 10.0
    monkeypatch.setenv("EMBEDDER_POLL_SECONDS", "0.001")
    assert embedder_server.poll_seconds() == 0.05

    # threads_from_env: invalid -> 4, <=0 -> 1, >64 -> 64.
    monkeypatch.setenv("EMBEDDER_THREADS", "invalid")
    assert embedder_model.threads_from_env() == 4
    monkeypatch.setenv("EMBEDDER_THREADS", "0")
    assert embedder_model.threads_from_env() == 1
    monkeypatch.setenv("EMBEDDER_THREADS", "-3")
    assert embedder_model.threads_from_env() == 1
    monkeypatch.setenv("EMBEDDER_THREADS", "500")
    assert embedder_model.threads_from_env() == 64

    # spec.env_precision / spec.env_provider normalization and errors.
    monkeypatch.setenv("EMBEDDING_LOCAL_PRECISION", "   ")
    assert spec.env_precision() == "int8"
    monkeypatch.setenv("EMBEDDING_LOCAL_PRECISION", " FP32 ")
    assert spec.env_precision() == "fp32"
    monkeypatch.setenv("EMBEDDING_LOCAL_PRECISION", "bf16")
    with pytest.raises(ValueError, match="EMBEDDING_LOCAL_PRECISION"):
        spec.env_precision()

    monkeypatch.setenv("EMBEDDING_PROVIDER", "   ")
    assert spec.env_provider() == "none"
    monkeypatch.setenv("EMBEDDING_PROVIDER", " LOCAL ")
    assert spec.env_provider() == "local"


def test_embedding_settings_validation_and_current_model_id(monkeypatch):
    # Settings validation: EMBEDDING_DIM != 1024, bad provider, bad timeouts/similarity.
    for bad_dim in (0, 512, 1536):
        with pytest.raises(ValidationError, match="EMBEDDING_DIM must be 1024"):
            make_settings(embedding_dim=bad_dim)
    with pytest.raises(ValidationError):
        make_settings(embedding_provider="invalid")
    with pytest.raises(ValidationError):
        make_settings(embedding_local_precision="fp16")
    with pytest.raises(ValidationError):
        make_settings(embedding_query_timeout=0)
    with pytest.raises(ValidationError):
        make_settings(embedding_query_timeout=31)
    with pytest.raises(ValidationError):
        make_settings(search_min_similarity=1.1)
    with pytest.raises(ValidationError):
        make_settings(search_min_similarity=-1.1)
    assert make_settings(search_min_similarity=-1.0).search_min_similarity == -1.0
    assert make_settings(search_min_similarity=1.0).search_min_similarity == 1.0

    # current_model_id reflects get_embedder().
    monkeypatch.setattr(embedding, "get_embedder", lambda: None)
    assert current_model_id() is None
    monkeypatch.setattr(embedding, "get_embedder", lambda: FakeEmbedder("m@test"))
    assert current_model_id() == "m@test"


def test_rrf_with_empty_and_single_lists():
    a = uuid.uuid4()
    assert rrf({"keyword": [], "substring": [], "semantic": []}) == {}
    fused = rrf({"keyword": [], "semantic": [a]})
    assert fused[a] == (pytest.approx(1 / 61), ["semantic"])


# ---------------------------------------------------------------- worker & backfill integration boundaries
async def test_process_paper_blank_pdf_is_ready_without_queueing_embed(login, resolver, storage, enqueued, monkeypatch):
    monkeypatch.setattr(embedding, "get_embedder", lambda: FakeEmbedder(MODEL))
    _, a = await login("a@example.com")
    data = make_pdf_pages([[], [(10, "   ")]])
    r = await a.post(f"{API}/papers/upload", files={"file": ("blank.pdf", data, "application/pdf")})
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    enqueued.jobs.clear()

    assert await process_paper({}, pid) == "ok"
    # Ready with 0 chunks and page_count=2; embed_paper is NOT queued because there are no chunks.
    assert enqueued.jobs == []
    async with get_sessionmaker()() as db:
        paper = await db.get(Paper, uuid.UUID(pid))
        assert paper.index_status == IndexStatus.ready
        assert paper.page_count == 2
        count = (await db.execute(text("select count(*) from paper_chunks where paper_id = :p"), {"p": paper.id})).scalar_one()
        assert count == 0


async def test_embed_paper_with_zero_chunks_and_mid_batch_failure_atomicity(login, resolver, storage, enqueued, monkeypatch):
    _, a = await login("a@example.com")
    # Paper with has_pdf=True but 0 chunks: no provider call, returns ok.
    empty_pid = await make_paper(a, "Empty", [])
    async with get_sessionmaker()() as db:
        p = await db.get(Paper, uuid.UUID(empty_pid))
        p.has_pdf = True
        p.index_status = IndexStatus.processing
        await db.commit()
    fake = FakeEmbedder(MODEL)
    monkeypatch.setattr(embedding, "get_embedder", lambda: fake)
    assert await embed_paper({}, empty_pid) == "ok"
    assert fake.calls == []
    async with get_sessionmaker()() as db:
        assert (await db.get(Paper, uuid.UUID(empty_pid))).index_status == IndexStatus.ready

    # Mid-batch failure (batch 1 succeeds, batch 2 raises EmbeddingError or ModelNotReady):
    # no partial vectors are written to the DB.
    many_pid = await make_paper(a, "Many", [(1, None, f"chunk {i}") for i in range(10)])
    async with get_sessionmaker()() as db:
        (await db.get(Paper, uuid.UUID(many_pid))).has_pdf = True
        await db.commit()

    class FailOnSecondBatch:
        def __init__(self, exc_factory):
            self.model_id = MODEL
            self.calls = 0
            self.exc_factory = exc_factory

        async def embed(self, texts, kind, timeout=None):
            self.calls += 1
            if self.calls == 2:
                raise self.exc_factory()
            return [VEC for _ in texts]

    monkeypatch.setattr(embedding, "get_embedder", lambda: FailOnSecondBatch(lambda: EmbeddingError("dim mismatch")))
    with pytest.raises(Retry):
        await embed_paper({"job_try": 1}, many_pid)
    async with get_sessionmaker()() as db:
        embedded_count = (
            await db.execute(
                text("select count(*) from paper_chunks where paper_id = :p and embedding is not null"),
                {"p": uuid.UUID(many_pid)},
            )
        ).scalar_one()
        assert embedded_count == 0

    monkeypatch.setattr(embedding, "get_embedder", lambda: FailOnSecondBatch(lambda: ModelNotReady("reloading")))
    assert await embed_paper({"job_try": 1}, many_pid) == "waiting"
    async with get_sessionmaker()() as db:
        embedded_count = (
            await db.execute(
                text("select count(*) from paper_chunks where paper_id = :p and embedding is not null"),
                {"p": uuid.UUID(many_pid)},
            )
        ).scalar_one()
        assert embedded_count == 0


async def test_backfill_skips_trashed_papers_and_queues_after_restore(login, enqueued):
    _, a = await login("a@example.com")
    kept = await indexed_paper(a, "Kept", n_chunks=1)
    trashed = await indexed_paper(a, "Trashed", n_chunks=2)
    blank = await indexed_paper(a, "Blank", n_chunks=0)

    assert (await a.delete(f"{API}/papers/{trashed}")).status_code == 204
    pool = FakePool()
    queued = await backfill_embeddings_core(
        sessionmaker=get_sessionmaker(), pool=pool, embedder=FakeEmbedder(MODEL), state="ready"
    )
    assert queued == 1
    assert pool.jobs == [("embed_paper", kept)]
    assert blank not in [args[1] for args in pool.jobs]

    # Once restored, backfill picks up the previously trashed paper.
    assert (await a.post(f"{API}/papers/{trashed}/restore")).status_code == 200
    pool2 = FakePool()
    queued2 = await backfill_embeddings_core(
        sessionmaker=get_sessionmaker(), pool=pool2, embedder=FakeEmbedder(MODEL), state="ready"
    )
    assert queued2 == 2
    assert {args[1] for args in pool2.jobs} == {kept, trashed}
