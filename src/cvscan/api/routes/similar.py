"""Candidates like a given one, and the embedding store that ranking rests on."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query

from ...pipeline import embed_corpus
from ...pipeline import similar_to as run_similar
from ...similar import EmbeddingUnavailable, Match, needs_embedding
from ...workflow.independence import ExposureSource
from ..access import INSTALL_WIDE_ONLY, NarrowingDep, PrincipalDep, left_out, shown_assessment
from ..deps import (
    EmbedderDep,
    StoreDep,
    require_candidate,
)
from ..schemas import (
    EmbeddingRun,
    EmbeddingsForgotten,
    EmbeddingStatus,
    SimilarMatch,
    SimilarReason,
    SimilarResponse,
)

router = APIRouter()


#: The neighbours' full CV text is no more wanted in a list than a search result's is.
SIMILAR_WITHOUT_TEXT = {"matches": {"__all__": {"candidate": {"raw_text"}}}}


def _similar_match(match: Match) -> SimilarMatch:
    return SimilarMatch(
        candidate=match.candidate,
        score=match.score,
        meaning=match.meaning,
        weak=match.weak,
        why=match.why,
        shared_skills=match.shared_skills,
        reasons=[SimilarReason(kind=one.kind, detail=one.detail, weight=one.weight) for one in match.reasons],
    )


@router.get(
    "/candidates/{candidate_id}/similar",
    tags=["similar"],
    summary="Candidates like this one",
    response_model=SimilarResponse,
    response_model_exclude=SIMILAR_WITHOUT_TEXT,
)
def similar_candidates(
    candidate_id: str,
    store: StoreDep,
    embed: EmbedderDep,
    narrowing: NarrowingDep,
    principal: PrincipalDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 8,
) -> SimilarResponse:
    """Matched on what they do rather than on how the CV reads.

    Ranks on the vectors the store already holds, and computes none: a GET that spends money and
    writes to the store is not a GET, and a prefetching browser or a retrying proxy would make it
    do exactly that. `POST /embeddings` is how a corpus gets embedded.

    Candidates with no vector are still ranked -- their shared skills and the shape of their career
    carry it -- and counted in `pending`, so a caller can tell "nobody here is much like them" from
    "this corpus has not been embedded yet".
    """
    candidate = require_candidate(store, candidate_id)
    try:
        found = run_similar(
            store, candidate, limit=limit, embed=embed, compute=False, exclude=left_out(narrowing, store)
        )
    except EmbeddingUnavailable as exc:  # pragma: no cover - nothing is computed, so nothing can fail
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    shown_assessment(principal, store, [one.candidate.id for one in found.matches], ExposureSource.SIMILAR)
    return SimilarResponse(
        candidate_id=candidate_id,
        limit=limit,
        matches=[_similar_match(one) for one in found.matches],
        pending=found.pending,
    )


# ---------------------------------------------------------------------- embeddings
@router.get(
    "/embeddings", tags=["similar"], dependencies=INSTALL_WIDE_ONLY, summary="How much of the corpus is embedded"
)
def embedding_status(store: StoreDep, embed: EmbedderDep) -> EmbeddingStatus:
    """Asks exactly what the embedder asks, so it cannot report a corpus current that is not."""
    model = getattr(embed, "model", "") or ""
    endpoint = getattr(embed, "endpoint", "") or ""
    everyone = list(store.iter_candidates())
    stored = store.vectors()
    owed = needs_embedding(everyone, stored, model=model, endpoint=endpoint)
    missing = sum(1 for candidate, _, _ in owed if candidate.id not in stored)
    return EmbeddingStatus(
        candidates=len(everyone),
        embedded=len(everyone) - len(owed),
        stale=len(owed) - missing,
        missing=missing,
        model=model,
        endpoint=endpoint,
        dimensions=next((one.dimensions for one in stored.values() if one.model == model), None),
    )


@router.post(
    "/embeddings", tags=["similar"], dependencies=INSTALL_WIDE_ONLY, summary="Embed whoever still owes a vector"
)
def make_embeddings(store: StoreDep, embed: EmbedderDep) -> EmbeddingRun:
    """Warm the corpus in one deliberate call, rather than making whoever searches first pay for it."""
    try:
        embedded = embed_corpus(store, embed=embed)
    except EmbeddingUnavailable as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return EmbeddingRun(computed=embedded.computed, candidates=len(embedded.candidates), model=embedded.model)


@router.delete("/embeddings", tags=["similar"], dependencies=INSTALL_WIDE_ONLY, summary="Forget every stored vector")
def delete_embeddings(store: StoreDep) -> EmbeddingsForgotten:
    """For a change of embedding model. Searching still answers afterwards -- on shared skills and
    the shape of the career -- and reports everybody as `pending` until `POST /embeddings` runs."""
    return EmbeddingsForgotten(forgotten=store.forget_vectors())
