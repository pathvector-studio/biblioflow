"""Tests for the app-wide 422 RequestValidationError handler: non-finite floats (NaN / ±Infinity)
must serialize cleanly as 422 without changing the shape of ordinary validation errors."""

import json

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.errors import _sanitize_non_finite, register_exception_handlers
from app.main import app as biblioflow_app
from app.schemas.chat import ExplainRegionRequest


class _SamplePayload(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    name: str = Field(min_length=1)
    score: float = Field(ge=0.0, le=100.0)
    items: list[float] = Field(default_factory=list)

    @field_validator("name")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("name must not be blank")
        return v


def _make_pair() -> tuple[FastAPI, FastAPI]:
    """Return (default FastAPI app, app with register_exception_handlers) sharing the same route."""
    default_app = FastAPI()
    handled_app = FastAPI()
    register_exception_handlers(handled_app)

    for target in (default_app, handled_app):
        @target.post("/check")
        async def _check(body: _SamplePayload):
            return body.model_dump()

        @target.post("/explain")
        async def _explain(body: ExplainRegionRequest):
            return body.model_dump()

    return default_app, handled_app


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"name": "ok", "score": -1.5},
        {"name": "ok", "score": "not-a-number"},
        {"name": "   ", "score": 10.0},
        {"name": "ok", "score": 0.0, "items": ["bad"]},
    ],
)
async def test_ordinary_422_response_matches_fastapi_default_exactly(payload):
    default_app, handled_app = _make_pair()
    async with (
        AsyncClient(transport=ASGITransport(app=default_app), base_url="http://test") as c_def,
        AsyncClient(transport=ASGITransport(app=handled_app), base_url="http://test") as c_our,
    ):
        r_def = await c_def.post("/check", json=payload)
        r_our = await c_our.post("/check", json=payload)
    assert r_def.status_code == 422
    assert r_our.status_code == 422
    assert r_our.json() == r_def.json()


@pytest.mark.parametrize("token", ["NaN", "Infinity", "-Infinity"])
async def test_non_finite_floats_in_body_return_422_with_standard_detail_shape(token):
    _, handled_app = _make_pair()
    async with AsyncClient(transport=ASGITransport(app=handled_app), base_url="http://test") as c:
        # Top-level float field
        raw_top = f'{{"name": "ok", "score": {token}}}'
        r_top = await c.post("/check", content=raw_top, headers={"content-type": "application/json"})
        assert r_top.status_code == 422, r_top.text
        detail_top = r_top.json()["detail"]
        assert isinstance(detail_top, list) and len(detail_top) == 1
        assert detail_top[0]["loc"] == ["body", "score"]
        assert detail_top[0]["type"] == "finite_number"
        assert detail_top[0]["input"] == token

        # Nested list element alongside a finite float
        raw_nested = f'{{"name": "ok", "score": 1.5, "items": [2.5, {token}]}}'
        r_nested = await c.post("/check", content=raw_nested, headers={"content-type": "application/json"})
        assert r_nested.status_code == 422, r_nested.text
        detail_nested = r_nested.json()["detail"]
        assert detail_nested[0]["loc"] == ["body", "items", 1]
        assert detail_nested[0]["input"] == token

        # Non-finite number passed to a string field (echoed as input even without allow_inf_nan=False)
        raw_str = f'{{"name": {token}, "score": 1.5}}'
        r_str = await c.post("/check", content=raw_str, headers={"content-type": "application/json"})
        assert r_str.status_code == 422, r_str.text
        detail_str = r_str.json()["detail"]
        assert detail_str[0]["loc"] == ["body", "name"]
        assert detail_str[0]["type"] == "string_type"
        assert detail_str[0]["input"] == token


@pytest.mark.parametrize("token", ["NaN", "Infinity", "-Infinity"])
async def test_explain_region_schema_with_non_finite_rect_returns_422(token):
    _, handled_app = _make_pair()
    raw = (
        '{"page_number": 3, "image": "data:image/png;base64,AAAA", "rect": '
        f'{{"x1": {token}, "y1": 1, "x2": 2, "y2": 3, "width": 612, "height": 792}}}}'
    )
    async with AsyncClient(transport=ASGITransport(app=handled_app), base_url="http://test") as c:
        r = await c.post("/explain", content=raw, headers={"content-type": "application/json"})
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert isinstance(detail, list) and len(detail) == 1
    assert detail[0]["loc"] == ["body", "rect", "x1"]
    assert detail[0]["type"] == "finite_number"
    assert detail[0]["input"] == token


@pytest.mark.parametrize("token", ["NaN", "Infinity", "-Infinity"])
async def test_biblioflow_app_returns_422_for_non_finite_input_on_non_ai_route(token):
    """App-wide check on a real BiblioFlow route whose schema fails before touching the database."""
    raw = f'{{"email": {token}, "password": "sample-input-value"}}'
    async with AsyncClient(transport=ASGITransport(app=biblioflow_app), base_url="https://testserver") as c:
        r = await c.post("/api/v1/auth/login", content=raw, headers={"content-type": "application/json"})
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert isinstance(detail, list) and detail
    assert detail[0]["loc"] == ["body", "email"]
    assert detail[0]["input"] == token


async def test_biblioflow_app_ordinary_422_keeps_detail_shape():
    async with AsyncClient(transport=ASGITransport(app=biblioflow_app), base_url="https://testserver") as c:
        r = await c.post("/api/v1/auth/login", json={"email": "not-an-email"})
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert isinstance(detail, list) and len(detail) == 2
    assert {tuple(item["loc"]) for item in detail} == {("body", "email"), ("body", "password")}


def test_sanitize_non_finite_preserves_finite_numbers_and_encodes_strict_json():
    data = {
        "finite": [0.0, -0.0, 1.5, -42.25, 7, True, False, None, "text"],
        "nested": {"nan": float("nan"), "pos": float("inf"), "neg": float("-inf")},
    }
    cleaned = _sanitize_non_finite(data)
    assert cleaned["finite"] == [0.0, -0.0, 1.5, -42.25, 7, True, False, None, "text"]
    assert cleaned["nested"] == {"nan": "NaN", "pos": "Infinity", "neg": "-Infinity"}
    # Must serialize under Python's strict JSON mode (allow_nan=False).
    json.dumps(cleaned, allow_nan=False)
