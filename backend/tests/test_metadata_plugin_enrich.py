"""Applying metadata plugin answers: the worker job ``enrich_paper`` (specs/plugin-stage2-metadata.md 2.5, 2.6, 4; S3).

Integration tests on the test database and Valkey. Every plugin is an ``httpx.MockTransport`` routed by host; a
plugin can run code while "answering" (a PATCH, a trash, a merge) to play the race between the read and the lock.
Each row of the table in spec chapter 4 has a test below (named after it in the comments).
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
import pytest
from sqlalchemy import delete, select, update

from app.core.redis import get_redis
from app.db.session import get_sessionmaker
from app.models.paper import IdentifierType, ItemType, Paper, PaperStatus
from app.models.workspace import Workspace, WorkspaceKind
from app.services.ingest import regenerate_bibtex
from app.services.metadata_plugins import enrich as svc
from app.services.metadata_plugins.config import MetadataPlugin

API = "/api/v1"
TITLE = "Scalable Routing in Example Datacenter Fabrics"
DOI = "10.1145/3651890"
ALPHA = MetadataPlugin(name="alpha", base_url="http://alpha.example:8080")
BETA = MetadataPlugin(name="beta", base_url="http://beta.example:8080")
BOTH = (ALPHA, BETA)
HANDWRITTEN = "@article{handwritten,\n  title = {Kept As Written},\n  note = {plain-sentinel-value}\n}"

Respond = Callable[[httpx.Request], httpx.Response | Awaitable[httpx.Response]]


def record(**fields: Any) -> dict[str, Any]:
    return {"title": TITLE, **fields}


def found(**fields: Any) -> Respond:
    return lambda request: httpx.Response(200, json={"results": [record(**fields)]})


def status(code: int) -> Respond:
    return lambda request: httpx.Response(code, json={"detail": "nope"})


FULL = {
    "doi": DOI,
    "arxiv_id": "2405.12345",
    "year": 2024,
    "venue": "Proceedings of an Example Conference",
    "publisher": "Example Publisher",
    "abstract": "An example abstract.",
    "authors": [{"family": "Example", "given": "Ada"}, {"family": "Sample"}],
}


class Plugins:
    """Plugins by host; ``calls[name]`` counts the requests each received."""

    def __init__(self, **respond: Respond) -> None:
        self.respond = respond
        self.calls: dict[str, int] = {name: 0 for name in respond}

    async def handler(self, request: httpx.Request) -> httpx.Response:
        name = request.url.host.split(".", 1)[0]
        self.calls[name] += 1
        out = self.respond[name](request)
        if asyncio.iscoroutine(out):
            out = await out
        return out

    def factory(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handler), trust_env=False, follow_redirects=False)


async def run(pid: uuid.UUID, plugins: Plugins, *, order=BOTH, attempt: int = 1, redis: Any = "default") -> svc.EnrichResult:
    return await svc.enrich(
        str(pid),
        attempt=attempt,
        sessionmaker=get_sessionmaker(),
        redis=get_redis() if redis == "default" else redis,
        plugins=order,
        client_factory=plugins.factory,
    )


async def personal_ws(user) -> uuid.UUID:
    async with get_sessionmaker()() as db:
        return (
            await db.execute(
                select(Workspace.id).where(Workspace.owner_id == user.id, Workspace.kind == WorkspaceKind.personal)
            )
        ).scalar_one()


async def add_paper(ws: uuid.UUID, *, bibtex: str | None = "auto", **fields: Any) -> uuid.UUID:
    """A paper with only ``title`` (and the fields given) set; its BibTeX is generated unless given."""
    n = uuid.uuid4().hex[:8]
    values: dict[str, Any] = {
        "workspace_id": ws,
        "identifier": f"BF-{n}",
        "identifier_type": IdentifierType.internal,
        "citekey": f"key{n}",
        "title": TITLE,
        "authors": [],
        "status": PaperStatus.unread,
        "has_pdf": True,
        "relative_file_path": f"Unknown/BF-{n}_scalable-routing.pdf",
        "file_sha256": "0" * 64,
        "file_size": 1234,
        **fields,
    }
    async with get_sessionmaker()() as db:
        paper = Paper(**values)
        if bibtex == "auto":
            regenerate_bibtex(paper)
        else:
            paper.bibtex = bibtex
        db.add(paper)
        await db.commit()
        return paper.id


COLUMNS = [c.key for c in Paper.__table__.columns]


async def row(pid: uuid.UUID) -> dict[str, Any] | None:
    async with get_sessionmaker()() as db:
        paper = await db.get(Paper, pid)
        return None if paper is None else {k: getattr(paper, k) for k in COLUMNS}


async def set_fields(pid: uuid.UUID, **values: Any) -> None:
    async with get_sessionmaker()() as db:
        await db.execute(update(Paper).where(Paper.id == pid).values(**values))
        await db.commit()


@pytest.fixture
async def owner(login, enqueued):
    user, client = await login("enrich-owner@example.com")
    return user, client, await personal_ws(user)


# ------------------------------------------------------------------ registration and the task
def test_job_registration():
    from app.workers.settings import WorkerSettings

    job = next(f for f in WorkerSettings.functions if getattr(f, "name", None) == "enrich_paper")
    assert (job.max_tries, job.timeout_s, job.keep_result_s) == (3, 60, 0)
    pid = uuid.uuid4()
    assert svc.enrich_job_id(pid) == f"enrich:{pid}"
    # Every plugin call is bounded (8 s each, 4 at most) and the calls stop before Arq would cut the job.
    from app.services.metadata_plugins.client import CALL_DEADLINE
    from app.services.metadata_plugins.config import MAX_PLUGINS

    assert MAX_PLUGINS * CALL_DEADLINE <= svc.CALLS_BUDGET < svc.ENRICH_TIMEOUT
    assert [svc.retry_delay(1), svc.retry_delay(2)] == [30, 120]


async def test_task_retries_until_the_last_try(monkeypatch):
    from arq import Retry

    from app.workers import tasks

    seen: list[int] = []

    async def fake(paper_id, *, attempt, **kw):
        seen.append(attempt)
        return svc.EnrichResult("retry", retry=attempt < svc.ENRICH_MAX_TRIES)

    monkeypatch.setattr(svc, "enrich", fake)
    pid = str(uuid.uuid4())
    with pytest.raises(Retry) as exc:
        await tasks.enrich_paper({"job_try": 1}, pid)
    assert exc.value.defer_score == 30 * 1000
    with pytest.raises(Retry) as exc:
        await tasks.enrich_paper({"job_try": 2}, pid)
    assert exc.value.defer_score == 120 * 1000
    assert await tasks.enrich_paper({"job_try": 3}, pid) == "retry"
    assert seen == [1, 2, 3]


# ------------------------------------------------------------------ 2.5: only empty fields
async def test_fills_only_empty_fields_and_keeps_the_rest(owner):
    _, _, ws = owner
    pid = await add_paper(ws, doi=DOI, venue="Kept Venue", abstract="   ")
    before = await row(pid)
    plugins = Plugins(alpha=found(**{**FULL, "venue": "Plugin Venue"}))

    result = await run(pid, plugins, order=(ALPHA,))

    assert result.outcome == "filled"
    assert result.filled == ["arxiv_id", "year", "publisher", "abstract", "authors"]
    after = await row(pid)
    assert after["venue"] == "Kept Venue"  # not empty: never overwritten
    assert after["doi"] == DOI
    assert after["arxiv_id"] == "2405.12345"
    assert after["year"] == 2024
    assert after["publisher"] == "Example Publisher"
    assert after["abstract"] == "An example abstract."  # whitespace only counts as empty
    assert after["authors"] == [{"family": "Example", "given": "Ada"}, {"family": "Sample", "given": None}]
    # Never written: identifier, citekey, the file, title, item_type, status, the index.
    for name in (
        "identifier", "identifier_type", "citekey", "title", "item_type", "status", "has_pdf", "relative_file_path",
        "file_sha256", "file_size", "index_status", "notes_md", "deleted_at", "retraction_status", "workspace_id",
    ):
        assert after[name] == before[name], name
    assert after["updated_at"] > before["updated_at"]


async def test_nothing_to_fill_or_to_ask_calls_no_plugin(owner):
    _, _, ws = owner
    full = await add_paper(ws, doi=DOI, **{k: v for k, v in FULL.items() if k != "doi"})
    short = await add_paper(ws, title="Short Title")  # no DOI, no arXiv id, fewer than 4 words: nothing to ask
    plugins = Plugins(alpha=found(**FULL), beta=found(**FULL))

    assert (await run(full, plugins)).outcome == "complete"
    assert (await run(short, plugins)).outcome == "no_query"
    assert (await run(short, plugins, order=())).outcome == "skipped"
    assert plugins.calls == {"alpha": 0, "beta": 0}


# ------------------------------------------------------------------ 4: duplicated requests / worker restart
async def test_running_twice_gives_the_same_result(owner):
    _, _, ws = owner
    pid = await add_paper(ws, doi=DOI)
    plugins = Plugins(alpha=found(**{k: v for k, v in FULL.items() if k != "publisher"}))

    first = await run(pid, plugins, order=(ALPHA,))
    once = await row(pid)
    second = await run(pid, plugins, order=(ALPHA,))  # publisher is still empty, so the plugin is asked again

    assert first.outcome == "filled" and second.outcome == "unchanged"
    assert plugins.calls["alpha"] == 2
    assert await row(pid) == once  # updated_at included: the second run did not write


# ------------------------------------------------------------------ 2.6: priority between plugins
async def test_earlier_plugin_wins_field_by_field(owner, caplog):
    _, _, ws = owner
    pid = await add_paper(ws, doi=DOI)
    plugins = Plugins(
        alpha=found(doi=DOI, venue="Alpha Venue", year=2024),
        beta=found(doi=DOI, venue="Beta Venue", abstract="Beta abstract.", publisher="Beta Publisher", year=2024),
    )
    caplog.set_level("INFO", logger="biblioflow.metadata_plugins")

    result = await run(pid, plugins)

    after = await row(pid)
    assert after["venue"] == "Alpha Venue"
    assert (after["abstract"], after["publisher"]) == ("Beta abstract.", "Beta Publisher")
    assert result.filled == ["year", "venue", "publisher", "abstract"]
    assert "venue of paper" in caplog.text and "Beta Venue" not in caplog.text  # the field name, never the value


async def test_later_plugin_fills_when_the_first_finds_nothing(owner):
    _, _, ws = owner
    pid = await add_paper(ws, doi=DOI)
    plugins = Plugins(alpha=lambda r: httpx.Response(200, json={"results": []}), beta=found(doi=DOI, venue="Beta Venue"))

    result = await run(pid, plugins)

    assert result.calls == {"alpha": "not_found", "beta": "found"}
    assert (await row(pid))["venue"] == "Beta Venue"


async def test_later_answer_about_another_work_is_ignored(owner):
    """Alpha fills the DOI from a title search; beta's record names another DOI, so none of it is used."""
    _, _, ws = owner
    pid = await add_paper(ws)
    plugins = Plugins(
        alpha=found(doi=DOI, year=2024),
        beta=found(doi="10.1000/another-work", venue="Another Venue", year=2024),
    )

    result = await run(pid, plugins)

    after = await row(pid)
    assert (after["doi"], after["year"], after["venue"]) == (DOI, 2024, None)
    assert result.filled == ["doi", "year"]


# ------------------------------------------------------------------ 4: transient failures, retries, partial failure
async def test_transient_failure_retries_then_the_last_try_applies_what_answered(owner):
    _, _, ws = owner
    pid = await add_paper(ws, doi=DOI)
    before = await row(pid)
    plugins = Plugins(alpha=status(503), beta=found(doi=DOI, venue="Beta Venue"))

    for attempt in (1, 2):
        result = await run(pid, plugins, attempt=attempt)
        assert result.retry and result.outcome == "retry"
        assert await row(pid) == before  # nothing applied before the last try
    last = await run(pid, plugins, attempt=svc.ENRICH_MAX_TRIES)

    assert not last.retry and last.outcome == "filled"
    assert last.calls == {"alpha": "transient", "beta": "found"}
    assert (await row(pid))["venue"] == "Beta Venue"
    assert plugins.calls == {"alpha": 3, "beta": 3}  # the whole try is redone: the priority holds across tries


@pytest.mark.parametrize("code", [408, 425, 429, 500, 502])
async def test_transient_statuses_and_no_connection_retry(owner, code):
    _, _, ws = owner
    pid = await add_paper(ws, doi=DOI)

    def unreachable(request):
        raise httpx.ConnectError("refused")

    assert (await run(pid, Plugins(alpha=status(code)), order=(ALPHA,))).retry
    assert (await run(pid, Plugins(alpha=unreachable), order=(ALPHA,))).retry


async def test_retry_succeeds_when_the_plugin_comes_back(owner):
    _, _, ws = owner
    pid = await add_paper(ws, doi=DOI)
    answers = iter([status(503), found(doi=DOI, venue="Alpha Venue")])
    current: dict[str, Respond] = {}

    def alpha(request):
        return current["r"](request)

    plugins = Plugins(alpha=alpha)
    current["r"] = next(answers)
    assert (await run(pid, plugins, order=(ALPHA,), attempt=1)).retry
    current["r"] = next(answers)
    assert (await run(pid, plugins, order=(ALPHA,), attempt=2)).outcome == "filled"
    assert (await row(pid))["venue"] == "Alpha Venue"


@pytest.mark.parametrize(
    "bad",
    [
        pytest.param(lambda r: httpx.Response(200, content=b"not json", headers={"content-type": "application/json"}), id="invalid"),
        pytest.param(found(doi="10.1000/another-work", venue="Wrong"), id="mismatch"),
        pytest.param(status(404), id="http_error"),
        pytest.param(lambda r: httpx.Response(302, headers={"location": "http://elsewhere.example/"}), id="redirect"),
    ],
)
async def test_permanent_failures_are_not_retried_and_others_go_on(owner, bad):
    _, _, ws = owner
    pid = await add_paper(ws, doi=DOI)

    alone = await run(pid, Plugins(alpha=bad), order=(ALPHA,), attempt=1)
    assert not alone.retry and alone.outcome == "no_result"
    assert (await row(pid))["venue"] is None

    with_beta = await run(pid, Plugins(alpha=bad, beta=found(doi=DOI, venue="Beta Venue")), attempt=1)
    assert not with_beta.retry and with_beta.outcome == "filled"
    assert (await row(pid))["venue"] == "Beta Venue"


async def test_calls_stop_before_the_job_timeout(owner, monkeypatch):
    _, _, ws = owner
    pid = await add_paper(ws, doi=DOI)
    monkeypatch.setattr(svc, "CALLS_BUDGET", -1.0)
    plugins = Plugins(alpha=found(doi=DOI, venue="Alpha Venue"))

    result = await run(pid, plugins, order=(ALPHA,))

    assert result.retry and result.calls == {"alpha": "deadline"}
    assert plugins.calls["alpha"] == 0


# ------------------------------------------------------------------ 4: order inversion (changed after the read)
async def test_patch_before_the_lock_wins(owner):
    _, client, ws = owner
    pid = await add_paper(ws, doi=DOI)

    async def alpha(request):
        r = await client.patch(f"{API}/papers/{pid}", json={"venue": "User Venue"})
        assert r.status_code == 200, r.text
        return httpx.Response(200, json={"results": [record(doi=DOI, venue="Plugin Venue", year=2024)]})

    result = await run(pid, Plugins(alpha=alpha), order=(ALPHA,))

    after = await row(pid)
    assert after["venue"] == "User Venue"
    assert after["year"] == 2024  # still empty at the lock: filled
    assert result.filled == ["year"]


async def test_title_changed_after_the_read_is_stale(owner):
    _, client, ws = owner
    pid = await add_paper(ws, doi=DOI)

    async def alpha(request):
        r = await client.patch(f"{API}/papers/{pid}", json={"title": "A Completely Different Example Title"})
        assert r.status_code == 200, r.text
        return httpx.Response(200, json={"results": [record(doi=DOI, venue="Plugin Venue")]})

    result = await run(pid, Plugins(alpha=alpha), order=(ALPHA,))

    assert result.outcome == "stale" and not result.retry
    assert (await row(pid))["venue"] is None


@pytest.mark.parametrize("field,value", [("doi", "10.1000/changed"), ("arxiv_id", "2405.99999")])
async def test_identifier_changed_after_the_read_is_stale(owner, field, value):
    _, _, ws = owner
    pid = await add_paper(ws, doi=DOI)

    async def alpha(request):
        await set_fields(pid, **{field: value})
        return httpx.Response(200, json={"results": [record(doi=DOI, venue="Plugin Venue")]})

    result = await run(pid, Plugins(alpha=alpha), order=(ALPHA,))

    assert result.outcome == "stale"
    assert (await row(pid))["venue"] is None


# ------------------------------------------------------------------ 4: trash, permanent deletion, merge, workspace
async def test_trashed_paper_is_skipped_without_calling(owner):
    _, client, ws = owner
    pid = await add_paper(ws, doi=DOI)
    assert (await client.delete(f"{API}/papers/{pid}")).status_code == 204
    plugins = Plugins(alpha=found(doi=DOI, venue="Plugin Venue"))

    assert (await run(pid, plugins, order=(ALPHA,))).outcome == "skipped"
    assert plugins.calls["alpha"] == 0
    assert (await row(pid))["venue"] is None


async def _gone_during_the_call(pid: uuid.UUID, remove: Callable[[], Awaitable[None]]) -> svc.EnrichResult:
    async def alpha(request):
        await remove()
        return httpx.Response(200, json={"results": [record(doi=DOI, venue="Plugin Venue")]})

    return await run(pid, Plugins(alpha=alpha), order=(ALPHA,))


async def test_trashed_during_the_call_is_skipped(owner):
    _, client, ws = owner
    pid = await add_paper(ws, doi=DOI)

    async def trash():
        assert (await client.delete(f"{API}/papers/{pid}")).status_code == 204

    assert (await _gone_during_the_call(pid, trash)).outcome == "skipped"
    after = await row(pid)
    assert after["deleted_at"] is not None and after["venue"] is None


async def test_deleted_for_good_during_the_call_is_skipped(owner):
    _, client, ws = owner
    pid = await add_paper(ws, doi=DOI)

    async def purge():
        assert (await client.delete(f"{API}/papers/{pid}")).status_code == 204
        assert (await client.delete(f"{API}/papers/{pid}/permanent")).status_code == 204

    assert (await _gone_during_the_call(pid, purge)).outcome == "skipped"
    assert await row(pid) is None


async def test_merged_away_during_the_call_is_skipped(owner):
    _, client, ws = owner
    primary = await add_paper(ws, has_pdf=False, relative_file_path=None, file_sha256=None, file_size=None)
    dup = await add_paper(ws, doi=DOI, has_pdf=False, relative_file_path=None, file_sha256=None, file_size=None)

    async def merge():
        r = await client.post(f"{API}/papers/merge", json={"primary_id": str(primary), "duplicate_id": str(dup)})
        assert r.status_code == 200, r.text

    assert (await _gone_during_the_call(dup, merge)).outcome == "skipped"
    assert await row(dup) is None
    assert (await row(primary))["venue"] is None  # the answer is not moved to the primary either


async def test_workspace_deleted_during_the_call_is_skipped(login, enqueued):
    user, _ = await login("enrich-gone@example.com")
    ws = await personal_ws(user)
    pid = await add_paper(ws, doi=DOI)

    async def drop_workspace():
        async with get_sessionmaker()() as db:
            await db.execute(delete(Workspace).where(Workspace.id == ws))
            await db.commit()

    assert (await _gone_during_the_call(pid, drop_workspace)).outcome == "skipped"
    assert await row(pid) is None


async def test_unknown_paper_is_skipped(owner):
    plugins = Plugins(alpha=found(doi=DOI))
    assert (await run(uuid.uuid4(), plugins, order=(ALPHA,))).outcome == "skipped"
    assert plugins.calls["alpha"] == 0


# ------------------------------------------------------------------ 2.5: BibTeX
async def test_generated_bibtex_is_rebuilt_and_handwritten_bibtex_is_kept(owner):
    _, _, ws = owner
    generated = await add_paper(ws, doi=DOI)
    handwritten = await add_paper(ws, doi=DOI, bibtex=HANDWRITTEN)
    plugins = Plugins(alpha=found(doi=DOI, venue="Proceedings of an Example Conference", year=2024))

    assert (await run(generated, plugins, order=(ALPHA,))).outcome == "filled"
    assert (await run(handwritten, plugins, order=(ALPHA,))).outcome == "filled"

    rebuilt = (await row(generated))["bibtex"]
    assert "Proceedings of an Example Conference" in rebuilt and "2024" in rebuilt
    assert rebuilt.startswith("@") and "{key" in rebuilt  # the citekey is kept
    kept = await row(handwritten)
    assert kept["bibtex"] == HANDWRITTEN
    assert kept["venue"] == "Proceedings of an Example Conference"


async def test_book_bibtex_keeps_its_type(owner):
    _, _, ws = owner
    pid = await add_paper(ws, doi=DOI, item_type=ItemType.book)
    assert (await row(pid))["bibtex"].startswith("@book")

    await run(pid, Plugins(alpha=found(doi=DOI, publisher="Example Publisher")), order=(ALPHA,))

    after = await row(pid)
    assert after["bibtex"].startswith("@book") and "Example Publisher" in after["bibtex"]
    assert after["item_type"] == ItemType.book


# ------------------------------------------------------------------ 5.4: one row only
async def test_other_papers_and_workspaces_are_untouched(owner, login):
    _, _, ws = owner
    other_user, _ = await login("enrich-other@example.com")
    other_ws = await personal_ws(other_user)
    pid = await add_paper(ws, doi=DOI)
    same_ws = await add_paper(ws, doi=DOI)  # same DOI, same workspace: a duplicate, not merged, not filled
    other = await add_paper(other_ws, doi=DOI)
    before = {p: await row(p) for p in (same_ws, other)}

    await run(pid, Plugins(alpha=found(**FULL)), order=(ALPHA,))

    assert (await row(pid))["venue"] == FULL["venue"]
    for p, snapshot in before.items():
        assert await row(p) == snapshot


# ------------------------------------------------------------------ 4: a plugin that keeps failing is paused
async def test_five_transient_failures_pause_the_plugin_and_an_answer_resumes_it(owner):
    _, _, ws = owner
    redis = get_redis()
    pid = await add_paper(ws, doi=DOI)
    plugins = Plugins(alpha=status(503), beta=found(doi=DOI, venue="Beta Venue"))
    open_key = "bf:plugin:alpha:open"

    for _ in range(svc.PAUSE_AFTER - 1):
        await run(pid, plugins, order=(ALPHA,))
    assert not await redis.exists(open_key)
    await run(pid, plugins, order=(ALPHA,))
    assert await redis.exists(open_key)
    assert 0 < await redis.ttl(open_key) <= svc.PAUSE_SECONDS
    assert plugins.calls["alpha"] == svc.PAUSE_AFTER

    # While paused: not called, and that counts as a transient failure of the try (retried, then partial).
    paused = await run(pid, plugins, attempt=1)
    assert paused.retry and paused.calls == {"alpha": "paused", "beta": "found"}
    last = await run(pid, plugins, attempt=svc.ENRICH_MAX_TRIES)
    assert last.outcome == "filled" and (await row(pid))["venue"] == "Beta Venue"
    assert plugins.calls["alpha"] == svc.PAUSE_AFTER
    assert not await redis.exists("bf:plugin:beta:open")  # the pause is per plugin

    # After the pause (the key expires), an answer resets the run of failures.
    await redis.delete(open_key)
    plugins.respond["alpha"] = found(doi=DOI)
    assert (await run(pid, plugins, order=(ALPHA,))).calls == {"alpha": "found"}
    assert not await redis.exists("bf:plugin:alpha:failures")


async def test_an_answer_resets_the_run_of_failures(owner):
    _, _, ws = owner
    redis = get_redis()
    pid = await add_paper(ws, doi=DOI)
    plugins = Plugins(alpha=status(503))

    for _ in range(svc.PAUSE_AFTER - 1):
        await run(pid, plugins, order=(ALPHA,))
    plugins.respond["alpha"] = lambda r: httpx.Response(200, json={"results": []})
    await run(pid, plugins, order=(ALPHA,))
    plugins.respond["alpha"] = status(503)
    for _ in range(svc.PAUSE_AFTER - 1):
        await run(pid, plugins, order=(ALPHA,))

    assert not await redis.exists("bf:plugin:alpha:open")
    assert int(await redis.get("bf:plugin:alpha:failures")) == svc.PAUSE_AFTER - 1


class BrokenValkey:
    def __getattr__(self, name):
        async def fail(*a, **kw):
            raise ConnectionError("valkey is down")

        return fail


@pytest.mark.parametrize("redis", [None, BrokenValkey()], ids=["none", "unreachable"])
async def test_without_valkey_every_try_calls_the_plugin(owner, redis):
    _, _, ws = owner
    pid = await add_paper(ws, doi=DOI)
    plugins = Plugins(alpha=status(503))

    for _ in range(svc.PAUSE_AFTER + 2):
        await run(pid, plugins, order=(ALPHA,), redis=redis)

    assert plugins.calls["alpha"] == svc.PAUSE_AFTER + 2
    plugins.respond["alpha"] = found(doi=DOI, venue="Alpha Venue")
    assert (await run(pid, plugins, order=(ALPHA,), redis=redis)).outcome == "filled"


# ------------------------------------------------------------------ 5.3: logs
async def test_logs_name_fields_but_not_values_or_queries(owner, caplog):
    _, _, ws = owner
    pid = await add_paper(ws, doi=DOI)
    for name in ("biblioflow", "httpx", "httpcore"):
        caplog.set_level("DEBUG", logger=name)

    await run(pid, Plugins(alpha=found(doi=DOI, venue="plain-sentinel-value")), order=(ALPHA,))

    assert (await row(pid))["venue"] == "plain-sentinel-value"
    assert "filled venue of paper" in caplog.text and str(pid) in caplog.text
    assert "plain-sentinel-value" not in caplog.text
    assert DOI not in caplog.text and TITLE not in caplog.text
    assert "alpha.example" not in caplog.text
