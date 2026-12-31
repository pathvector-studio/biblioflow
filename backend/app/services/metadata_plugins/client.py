"""Calling one metadata plugin (specs/plugin-stage2-metadata.md 2.1-2.4, 4, 5.2, 5.3; stage 2 slice S2).

- ``build_query`` picks what to ask (DOI, else arXiv id, else a specific enough title, else nothing).
- ``call_plugin`` sends ``POST {base_url}/resolve`` and sorts the answer into an ``Outcome``. It never raises
  (except for cancellation): every failure becomes ``invalid`` / ``http_error`` / ``mismatch`` / ``transient``.
- ``matches`` checks that a result describes the paper (2.4).

Nothing here touches the database. The request carries the protocol fields and fixed headers only: no
``Authorization``, Cookie, ``CROSSREF_MAILTO`` or any other setting. The plugin URL is set by the administrator,
so the client is a plain httpx client (not ``safe_client``) with ``trust_env=False`` and no redirects; the response is
streamed and cut at ``MAX_RESPONSE_BYTES``. Logs name the plugin, the outcome, the status and the duration, never the
query or the URL (its path may carry a token), and httpx's own request log is dropped while a call is in flight.
"""

from __future__ import annotations

import asyncio
import logging
import ssl
import time
import uuid
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Literal

import httpx
from pydantic import ValidationError

from app import __version__
from app.core.config import get_settings
from app.schemas.metadata import LookupKind
from app.schemas.metadata_plugin import (
    MAX_QUERY_LEN,
    MetadataPluginRequest,
    MetadataPluginResponse,
    MetadataPluginResult,
)
from app.services.ingest import (
    MIN_TITLE_WORD_LEN,
    TITLE_SEARCH_MAX_LEN,
    TITLE_SEARCH_MIN_WORDS,
    _same_title,
    _words,
)
from app.services.metadata.identifiers import parse_query
from app.services.metadata_plugins.config import MetadataPlugin

logger = logging.getLogger("biblioflow.metadata_plugins")

USER_AGENT = f"BiblioFlow-Plugin/{__version__}"
REQUEST_ID_HEADER = "X-BiblioFlow-Request-Id"
REQUEST_TIMEOUT = httpx.Timeout(5.0, connect=2.0)
# Wall-clock bound of one call, a plugin trickling its response included (webhooks.ATTEMPT_DEADLINE, same reason).
CALL_DEADLINE = 8.0
MAX_RESPONSE_BYTES = 256 * 1024
TRANSIENT_STATUSES = frozenset({408, 425, 429})
MAX_YEAR_GAP = 1  # a preprint and its published version may differ by a year

Outcome = Literal["found", "not_found", "invalid", "http_error", "mismatch", "transient"]

# httpx logs each request with its full URL at INFO. Drop those records while a plugin call is in flight.
_calling: ContextVar[bool] = ContextVar("bf_metadata_plugin_calling", default=False)


class _HidePluginRequests(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        return not _calling.get()


logging.getLogger("httpx").addFilter(_HidePluginRequests())
logging.getLogger("httpcore").addFilter(_HidePluginRequests())


def configured_plugins() -> tuple[MetadataPlugin, ...]:
    """``METADATA_PLUGINS`` in priority order (already checked when the settings loaded)."""
    return get_settings().metadata_plugin_list


# ------------------------------------------------------------------ query (2.1)
@dataclass(frozen=True)
class PaperFacts:
    """What the client may know about the paper: only the fields used to build and check the query."""

    title: str
    doi: str | None = None
    arxiv_id: str | None = None
    year: int | None = None


@dataclass(frozen=True)
class PluginQuery:
    query: str
    kind: LookupKind

    def __repr__(self) -> str:  # titles may come from private documents: keep them out of reprs
        return f"PluginQuery(kind={self.kind!r})"


def _normalized(value: str | None, kind: Literal["doi", "arxiv"]) -> str | None:
    if value is None or not value.strip():
        return None
    parsed = parse_query(value)
    if parsed.kind == kind:
        return parsed.value
    return value.strip().lower() if kind == "doi" else value.strip()


def _specific_title(title: str) -> bool:
    """The title search condition of ``ingest`` (at least 4 words of 3 characters or more)."""
    return len([w for w in _words(title) if len(w) >= MIN_TITLE_WORD_LEN]) >= TITLE_SEARCH_MIN_WORDS


def build_query(paper: PaperFacts) -> PluginQuery | None:
    """The DOI, else the arXiv id, else the first 300 characters of a specific title; ``None`` means no call."""
    doi = _normalized(paper.doi, "doi")
    if doi and len(doi) <= MAX_QUERY_LEN:
        return PluginQuery(doi, "doi")
    arxiv_id = _normalized(paper.arxiv_id, "arxiv")
    if arxiv_id and len(arxiv_id) <= MAX_QUERY_LEN:
        return PluginQuery(arxiv_id, "arxiv")
    title = (paper.title or "").strip()
    if title and _specific_title(title):
        query = title[:TITLE_SEARCH_MAX_LEN].strip()
        if query:
            return PluginQuery(query, "title")
    return None


# ------------------------------------------------------------------ matching (2.4)
def matches(result: MetadataPluginResult, query: PluginQuery, paper: PaperFacts) -> bool:
    """Whether ``result`` (already schema-checked) describes ``paper``. ``False`` is a ``mismatch``."""
    doi = _normalized(paper.doi, "doi")
    arxiv_id = _normalized(paper.arxiv_id, "arxiv")
    if doi and result.doi and result.doi != doi:
        return False
    if arxiv_id and result.arxiv_id and result.arxiv_id != arxiv_id:
        return False
    if query.kind == "doi":
        return result.doi is not None and result.doi == query.query
    if query.kind == "arxiv":
        return result.arxiv_id is not None and result.arxiv_id == query.query
    if not _same_title(result.title, paper.title or ""):
        return False
    return paper.year is None or result.year is None or abs(paper.year - result.year) <= MAX_YEAR_GAP


# ------------------------------------------------------------------ one call (2.2, 2.3)
@dataclass(frozen=True)
class PluginCall:
    plugin: str
    outcome: Outcome
    status_code: int | None = None
    duration_ms: int = 0
    result: MetadataPluginResult | None = None  # set only when ``found``

    @property
    def transient(self) -> bool:
        """A failure worth retrying (408 / 425 / 429 / 5xx / no connection / timeout)."""
        return self.outcome == "transient"


ClientFactory = Callable[[], httpx.AsyncClient]


def default_client_factory() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=REQUEST_TIMEOUT, trust_env=False, follow_redirects=False)


def _is_json(content_type: str | None) -> bool:
    media = (content_type or "").split(";", 1)[0].strip().lower()
    return media == "application/json" or (media.startswith("application/") and media.endswith("+json"))


def _status_outcome(status: int) -> Outcome:
    if status >= 500 or status in TRANSIENT_STATUSES:
        return "transient"
    return "http_error"  # 3xx (redirects are not followed), other 4xx, and 2xx other than 200


async def _exchange(
    client: httpx.AsyncClient, plugin: MetadataPlugin, body: bytes
) -> tuple[Outcome, int | None, MetadataPluginResponse | None]:
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": USER_AGENT,
        REQUEST_ID_HEADER: str(uuid.uuid4()),
    }
    request = client.build_request("POST", plugin.resolve_url, content=body, headers=headers)
    response = await client.send(request, stream=True, follow_redirects=False)
    try:
        status = response.status_code
        if status != 200:
            return _status_outcome(status), status, None
        if not _is_json(response.headers.get("content-type")):
            return "invalid", status, None
        declared = response.headers.get("content-length")
        if declared is not None and declared.strip().isdigit() and int(declared) > MAX_RESPONSE_BYTES:
            return "invalid", status, None
        data = bytearray()
        try:
            async for chunk in response.aiter_bytes():
                data += chunk
                if len(data) > MAX_RESPONSE_BYTES:
                    return "invalid", status, None
        except httpx.DecodingError:
            return "invalid", status, None
        try:
            parsed = MetadataPluginResponse.model_validate_json(bytes(data))
        except (ValidationError, ValueError, RecursionError):
            return "invalid", status, None
        return "found", status, parsed
    finally:
        await response.aclose()


def _certificate_rejected(exc: BaseException) -> bool:
    """Whether the failure (httpx wraps the ssl error) is a certificate the worker does not trust."""
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        if isinstance(current, ssl.SSLCertVerificationError):
            return True
        seen.add(id(current))
        current = current.__cause__ or current.__context__
    return False


async def call_plugin(
    plugin: MetadataPlugin,
    query: PluginQuery,
    paper: PaperFacts,
    *,
    client_factory: ClientFactory = default_client_factory,
    paper_id: str | None = None,
) -> PluginCall:
    """Ask ``plugin`` about ``paper`` once. Never raises (cancellation aside)."""
    started = time.monotonic()
    status: int | None = None
    result: MetadataPluginResult | None = None
    token = _calling.set(True)
    try:
        body = MetadataPluginRequest(query=query.query, kind=query.kind, limit=1).model_dump_json().encode()
        async with asyncio.timeout(CALL_DEADLINE), client_factory() as client:
            outcome, status, parsed = await _exchange(client, plugin, body)
        if parsed is not None:
            if not parsed.results:
                outcome = "not_found"
            elif matches(parsed.results[0], query, paper):
                result = parsed.results[0]
            else:
                outcome = "mismatch"
    except (httpx.TimeoutException, TimeoutError):
        outcome, status = "transient", None  # the deadline may hit after the status line
    except (httpx.HTTPError, OSError) as exc:
        outcome = "transient"
        if _certificate_rejected(exc):
            # Still transient (2.3), but say why: retrying will not help until the certificate is fixed.
            logger.warning(
                "metadata plugin %s: the TLS certificate was not trusted (public CAs only; docs/integrations.md)",
                plugin.name,
            )
    except Exception as exc:  # noqa: BLE001 - a plugin must never break the job; the type alone (no URL, no query)
        logger.warning("metadata plugin %s: unexpected %s", plugin.name, type(exc).__name__)
        outcome = "transient"
    finally:
        _calling.reset(token)
    duration_ms = int((time.monotonic() - started) * 1000)
    logger.info(
        "metadata plugin %s: %s query%s -> %s%s in %d ms",
        plugin.name,
        query.kind,
        f" for paper {paper_id}" if paper_id else "",
        outcome,
        f" ({status})" if status is not None else "",
        duration_ms,
    )
    return PluginCall(plugin.name, outcome, status, duration_ms, result)
