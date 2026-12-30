import re
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime
from typing import Annotated

from fastapi import APIRouter, Query, Request
from pydantic import StringConstraints

from resolveops_api.documents import effective_range
from resolveops_api.errors import ApiError, error_responses
from resolveops_api.retrieval import (
    MATCH_END,
    MATCH_START,
    MAX_RESULTS,
    IndexNotReady,
    RetrievalScope,
    RetrievedPassage,
    Retriever,
    SearchMethod,
)
from resolveops_api.routes.documents import Db, Viewer
from resolveops_api.schemas import SearchMethodsOut, SearchOut, SearchResultOut, SnippetPart
from resolveops_api.search_index import SearchUnavailable

router = APIRouter(prefix="/api/search", tags=["search"])

DEFAULT_METHOD = SearchMethod.HYBRID
# Full-text search needs neither Qdrant nor the model, so users can always choose it.
METHODS = [SearchMethod.HYBRID, SearchMethod.FULL_TEXT]


def available_methods(request: Request) -> list[SearchMethod]:
    """Development mode offers every method, so that they can be compared."""
    return list(SearchMethod) if request.app.state.settings.is_development else METHODS


UNAVAILABLE = (503, "search_unavailable", "This search method is not available now.")


def choose_retriever(request: Request, method: SearchMethod) -> Retriever:
    """The chosen method, or an error. Another method is never used in its place."""
    if method not in available_methods(request):
        raise ApiError(422, "method_not_available", "This search method is not available.")
    retriever: Retriever | None = request.app.state.retrievers.get(method)
    if retriever is None:
        raise ApiError(*UNAVAILABLE)
    return retriever


@contextmanager
def search_errors() -> Iterator[None]:
    try:
        yield
    except SearchUnavailable as error:
        raise ApiError(*UNAVAILABLE) from error
    except IndexNotReady as error:
        raise ApiError(
            503, "search_index_updating", "The search index is being updated. Try again soon."
        ) from error


def snippet(passage: RetrievedPassage) -> list[SnippetPart]:
    """Split the extract into plain parts, so that no client needs to render HTML."""
    marked_text = passage.marked_text
    extract = marked_text.replace(MATCH_START, "").replace(MATCH_END, "")
    if not passage.text.startswith(extract):
        marked_text = f"… {marked_text}"
    if not passage.text.endswith(extract):
        marked_text = f"{marked_text} …"
    parts = re.split(f"{MATCH_START}([^{MATCH_END}]*){MATCH_END}", marked_text)
    return [
        SnippetPart(text=part, match=index % 2 == 1) for index, part in enumerate(parts) if part
    ]


@router.get("/methods", responses=error_responses(401, 403))
def search_methods(request: Request, identity: Viewer) -> SearchMethodsOut:
    """The methods that this user may choose from. It does not say whether they work now."""
    return SearchMethodsOut(default=DEFAULT_METHOD, methods=available_methods(request))


@router.get("", responses=error_responses(401, 403, 422, 503))
def search_policies(
    request: Request,
    identity: Viewer,
    database: Db,
    q: Annotated[
        str,
        Query(),
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=300, pattern=r"^[^\x00-\x1f]*$"
        ),
    ],
    as_of_date: Annotated[
        date | None,
        Query(
            ge=date(2000, 1, 1),
            le=date(2100, 1, 1),
            description="Search the policies in force at the start of this day in the "
            "organization's timezone. The default is now.",
        ),
    ] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_RESULTS)] = 10,
    method: Annotated[
        SearchMethod, Query(description="Only development mode accepts every method.")
    ] = DEFAULT_METHOD,
) -> SearchOut:
    """Search the policy passages that this user may read.

    If the chosen method cannot be used, the answer is 503. Another method is never used
    in its place.
    """
    retriever = choose_retriever(request, method)
    as_of = (
        effective_range(as_of_date, None, identity.timezone)[0] if as_of_date else datetime.now(UTC)
    )
    scope = RetrievalScope(org_id=identity.org_id, role=identity.role, as_of=as_of)
    with search_errors(), database.transaction(org_id=identity.org_id, role=identity.role) as db:
        result = retriever.search(db, scope, q, limit)
    return SearchOut(
        as_of=as_of,
        method=method,
        configuration=retriever.name,
        terms=result.terms,
        items=[
            SearchResultOut(
                passage_id=p.passage_id,
                policy_id=p.policy_id,
                version=p.version,
                title=p.title,
                section=p.section,
                heading=p.heading,
                snippet=snippet(p),
                score=p.score,
                effective_from=p.effective_from,
                effective_to=p.effective_to,
            )
            for p in result.passages
        ],
    )
