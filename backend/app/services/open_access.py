"""Open-access PDF fetch via Unpaywall (``specs/oa-pdf-fetch.md``).

Ask Unpaywall where an open-access copy of a DOI lives, download the first location that serves a PDF through
the SSRF-safe ``remote_pdf.fetch_pdf`` and attach it with ``ingest.ingest_pdf`` (isolated parser, usual path rules).
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.net import BlockedDestination, UpstreamHTTPError, safe_get_json
from app.models.paper import Paper
from app.models.workspace import Workspace
from app.schemas.metadata import MetadataResolver, UpstreamError
from app.schemas.open_access import OaReason, OaSource, OpenAccessResult
from app.services import ingest, remote_pdf
from app.services.ingest import IngestError
from app.services.pdf import has_pdf_magic
from app.services.storage.files import StagedFile, TooLarge, discard

logger = logging.getLogger("biblioflow.open_access")

UNPAYWALL_HOST = "api.unpaywall.org"
UNPAYWALL_BASE = f"https://{UNPAYWALL_HOST}/v2/"
MAX_LOOKUP_BYTES = 2 * 1024 * 1024
MAX_LOCATIONS = 3
MAX_URL_LEN = 2000
TOTAL_TIMEOUT = 120.0  # lookup + downloads, like import-url


class LookupFailed(Exception):
    pass


class FetchFailed(Exception):
    def __init__(self, reason: OaReason, attempts: int) -> None:
        super().__init__(reason)
        self.reason: OaReason = reason
        self.attempts = attempts


@dataclass(frozen=True)
class Location:
    url: str
    host_type: str | None
    version: str | None
    license: str | None

    def as_source(self) -> OaSource:
        return OaSource(url=self.url, host_type=self.host_type, version=self.version, license=self.license)


def unpaywall_url(doi: str) -> str:
    return UNPAYWALL_BASE + quote(doi.strip(), safe="/()._-;:")


async def lookup(client: httpx.AsyncClient, doi: str, email: str) -> dict[str, Any] | None:
    """Unpaywall's record for ``doi``, or None when Unpaywall does not know the DOI. Raises ``LookupFailed``."""
    try:
        data = await safe_get_json(
            client, unpaywall_url(doi), max_bytes=MAX_LOOKUP_BYTES, allowed_hosts={UNPAYWALL_HOST},
            params={"email": email},
        )
    except UpstreamHTTPError as exc:
        if exc.status_code == 404:
            return None
        raise LookupFailed(f"HTTP {exc.status_code}") from None
    except (UpstreamError, BlockedDestination) as exc:
        raise LookupFailed(type(exc).__name__) from None
    if not isinstance(data, dict):
        raise LookupFailed("unexpected response")
    return data


def _str(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value if value and len(value) <= MAX_URL_LEN else None


def _url(value: Any) -> str | None:
    value = _str(value)
    return value if value and value.lower().startswith(("https://", "http://")) else None


def candidates(record: dict[str, Any] | None) -> list[Location]:
    """PDF URLs (best location first), then landing pages of locations without one; at most ``MAX_LOCATIONS``."""
    if not record or record.get("is_oa") is not True:
        return []
    raw: list[dict[str, Any]] = []
    if isinstance(record.get("best_oa_location"), dict):
        raw.append(record["best_oa_location"])
    locations = record.get("oa_locations")
    if isinstance(locations, list):
        raw.extend(loc for loc in locations if isinstance(loc, dict))
    pdfs: list[Location] = []
    landings: list[Location] = []
    seen: set[str] = set()
    for loc in raw:
        pdf, landing = _url(loc.get("url_for_pdf")), _url(loc.get("url"))
        url = pdf or landing
        if url is None or url in seen:
            continue
        seen.add(url)
        (pdfs if pdf else landings).append(
            Location(url=url, host_type=_str(loc.get("host_type")), version=_str(loc.get("version")),
                     license=_str(loc.get("license")))
        )
    return (pdfs + landings)[:MAX_LOCATIONS]


async def download_first(
    client_factory: Callable[[], httpx.AsyncClient], locations: list[Location], *, root: Any, max_bytes: int
) -> tuple[StagedFile, str, Location, int]:
    """Try ``locations`` in order; return the first staged PDF. Raises ``FetchFailed`` with the last reason."""
    reason: OaReason = "download_failed"
    for attempt, loc in enumerate(locations, start=1):
        try:
            staged, filename = await remote_pdf.fetch_pdf(client_factory, loc.url, root=root, max_bytes=max_bytes)
        except BlockedDestination:
            reason = "blocked"
            continue
        except TooLarge:
            reason = "too_large"
            continue
        except (remote_pdf.RemoteFetchError, httpx.HTTPError):
            reason = "download_failed"
            continue
        if not has_pdf_magic(staged.head):
            discard(staged)
            reason = "download_failed"
            continue
        return staged, filename, loc, attempt
    raise FetchFailed(reason, len(locations))


async def fetch_for_paper(
    db: AsyncSession,
    *,
    paper_id: uuid.UUID,
    doi: str,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    resolver: MetadataResolver,
    settings: Settings,
    lookup_client_factory: Callable[[], httpx.AsyncClient],
    download_client_factory: Callable[[], httpx.AsyncClient],
) -> tuple[OpenAccessResult, Paper | None]:
    """Look ``doi`` up and attach the first open-access PDF. The caller has checked access, has_pdf and doi,
    and ended any read transaction so no DB connection is held during network I/O.

    Returns the result (without ``paper``) and the updated paper when attached. ``IngestError`` other than an
    unreadable PDF (e.g. a concurrent upload: 409) propagates.
    """
    assert doi

    async def find() -> tuple[StagedFile, str, Location, int] | OpenAccessResult:
        async with lookup_client_factory() as client:
            try:
                record = await lookup(client, doi, (settings.unpaywall_email or "").strip())
            except LookupFailed:
                return OpenAccessResult(outcome="failed", reason="lookup_failed")
        if record is None:
            return OpenAccessResult(outcome="not_found", reason="unknown_doi")
        locations = candidates(record)
        if not locations:
            return OpenAccessResult(outcome="not_found", reason="not_open_access")
        try:
            return await download_first(
                download_client_factory, locations, root=settings.library_root, max_bytes=settings.max_upload_bytes
            )
        except FetchFailed as exc:
            return OpenAccessResult(outcome="failed", reason=exc.reason, attempts=exc.attempts)

    try:
        found = await asyncio.wait_for(find(), TOTAL_TIMEOUT)
    except TimeoutError:
        found = OpenAccessResult(outcome="failed", reason="timeout")
    if isinstance(found, OpenAccessResult):
        logger.info("open-access fetch paper=%s outcome=%s reason=%s", paper_id, found.outcome, found.reason)
        return found, None

    staged, filename, loc, attempts = found
    host = httpx.URL(loc.url).host
    workspace = await db.get(Workspace, workspace_id)
    if workspace is None:
        discard(staged)
        raise IngestError(404, "Not found")
    try:
        updated = await ingest.ingest_pdf(
            db,
            staged=staged,
            workspace=workspace,
            user_id=user_id,
            resolver=resolver,
            original_filename=ingest.safe_original_name(filename),
            paper_id=paper_id,
        )
    except IngestError as exc:
        if exc.status_code in (415, 422):
            logger.info("open-access fetch paper=%s outcome=failed reason=invalid_pdf host=%s", paper_id, host)
            return OpenAccessResult(outcome="failed", reason="invalid_pdf", attempts=attempts), None
        raise
    logger.info("open-access fetch paper=%s outcome=attached host=%s", paper_id, host)
    return OpenAccessResult(outcome="attached", attempts=attempts, source=loc.as_source()), updated
