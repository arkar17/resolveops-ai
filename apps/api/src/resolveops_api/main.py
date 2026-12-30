import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from resolveops_api.commerce import CommerceClient
from resolveops_api.config import Settings
from resolveops_api.db import Database
from resolveops_api.demo_provider import DemoExplainer, DemoGenerator
from resolveops_api.embedding import Embedder, ModelUnavailable
from resolveops_api.errors import install_error_handlers
from resolveops_api.middleware import RequestMiddleware, configure_logging
from resolveops_api.retrieval import IndexRetriever, KeywordRetriever, Retriever, SearchMethod
from resolveops_api.routes import (
    answers,
    cases,
    documents,
    explanations,
    health,
    investigations,
    proposals,
    search,
    session,
    tickets,
)
from resolveops_api.search_index import SearchIndex

logger = logging.getLogger("resolveops.startup")


def build_retrievers(settings: Settings) -> dict[SearchMethod, Retriever]:
    """Only the methods that this configuration can offer. Missing parts do not stop the API."""
    retrievers: dict[SearchMethod, Retriever] = {SearchMethod.FULL_TEXT: KeywordRetriever()}
    if settings.qdrant_url is None:
        return retrievers
    key = settings.qdrant_api_key
    index = SearchIndex(settings.qdrant_url, key.get_secret_value() if key else None)
    retrievers[SearchMethod.BM25] = IndexRetriever(SearchMethod.BM25, index, None)
    if settings.model_dir is None:
        return retrievers
    try:
        embedder = Embedder(settings.model_dir)
    except ModelUnavailable as error:
        logger.error("semantic search is off: %s", error)
        return retrievers
    for method in (SearchMethod.SEMANTIC, SearchMethod.HYBRID):
        retrievers[method] = IndexRetriever(method, index, embedder)
    return retrievers


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    configure_logging()
    database = Database(settings.database_url.get_secret_value())

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        database.engine.dispose()

    app = FastAPI(
        title="ResolveOps AI API",
        version="0.1.0",
        description="Cases, investigations, ticket approval, closing, reply drafts, policy "
        "documents, search, and policy answers with checked citations. All data is fictional. "
        "No AI model is connected.",
        lifespan=lifespan,
        openapi_url="/openapi.json" if settings.is_development else None,
    )
    app.state.settings = settings
    app.state.database = database
    app.state.retrievers = build_retrievers(settings)
    secret = settings.commerce_secret
    app.state.record_tools = CommerceClient(
        settings.commerce_url,
        secret.get_secret_value() if secret else None,
        settings.commerce_timeout_seconds,
    ).for_organization
    app.state.generator = DemoGenerator() if settings.generation_provider == "demo" else None
    app.state.explainer = DemoExplainer() if settings.explanations == "demo" else None
    app.add_middleware(RequestMiddleware, allowed_origins=settings.allowed_origins)
    install_error_handlers(app)
    app.include_router(health.router)
    if settings.metrics_enabled:
        app.include_router(health.metrics_router)
    app.include_router(session.router)
    app.include_router(cases.router)
    app.include_router(investigations.router)
    app.include_router(explanations.router)
    app.include_router(proposals.router)
    app.include_router(tickets.router)
    app.include_router(documents.router)
    app.include_router(search.router)
    app.include_router(answers.router)
    if settings.dev_auth_enabled:
        app.include_router(session.dev_router)
    return app
