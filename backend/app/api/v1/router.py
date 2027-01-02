from fastapi import APIRouter

from app.api.v1 import (
    annotations,
    auth,
    auto_exports,
    bibliography,
    books,
    chat,
    citations,
    collections,
    duplicates,
    epubs,
    export,
    feed,
    health,
    import_jobs,
    imports,
    invitations,
    open_access,
    papers,
    related,
    retraction,
    saved_searches,
    search,
    snapshots,
    system,
    tokens,
    webhooks,
    workspaces,
)

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(tokens.router)
api_router.include_router(workspaces.router)
api_router.include_router(webhooks.router)
api_router.include_router(invitations.router)
api_router.include_router(duplicates.router)  # before papers: /papers/duplicates vs /papers/{paper_id}
api_router.include_router(open_access.router)  # before papers, like duplicates
api_router.include_router(retraction.router)
api_router.include_router(snapshots.router)
api_router.include_router(epubs.router)
api_router.include_router(papers.router)
api_router.include_router(related.router)
api_router.include_router(citations.router)
api_router.include_router(books.router)
api_router.include_router(export.router)
api_router.include_router(feed.router)
api_router.include_router(bibliography.router)
api_router.include_router(imports.router)
api_router.include_router(import_jobs.router)
api_router.include_router(auto_exports.router)
api_router.include_router(collections.router)
api_router.include_router(saved_searches.router)
api_router.include_router(annotations.router)
api_router.include_router(search.router)
api_router.include_router(chat.router)
api_router.include_router(chat.explain_router)
api_router.include_router(system.router)
