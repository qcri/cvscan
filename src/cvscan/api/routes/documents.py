"""Documents a candidate sent beside the CV (cover letters, references): list, download, detach."""

from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Response
from fastapi.responses import StreamingResponse

from ...pdf import document_at, open_document
from ..access import NarrowingDep
from ..deps import (
    StoreDep,
    file_chunks,
    require_candidate,
)
from ..schemas import (
    DocumentDeleted,
    DocumentRow,
)

router = APIRouter()


@router.get(
    "/candidates/{candidate_id}/documents",
    tags=["documents"],
    summary="Everything else this candidate sent",
)
def list_documents(candidate_id: str, store: StoreDep, narrowing: NarrowingDep) -> list[DocumentRow]:
    """Cover letters, references, transcripts -- whatever arrived beside the CV.

    None of it has been parsed. cvscan records that these documents exist and serves them on
    request; no model has read them and nothing in them reaches a score. A reviewer who wants to
    know what a cover letter argues reads the cover letter.
    """
    require_candidate(store, candidate_id)
    return [
        DocumentRow(
            digest=one.digest,
            filename=one.filename,
            source_path=one.source_path,
            bytes=one.bytes,
            found_at=one.found_at,
            present=document_at(one.source_path, one.bytes) is not None,
        )
        # With units on: what came with your units' applications, and what was filed install-wide.
        for one in store.documents_for(candidate_id, narrowing.reach.seen)
    ]


@router.get(
    "/candidates/{candidate_id}/documents/{digest}",
    tags=["documents"],
    summary="Download one of a candidate's documents",
    response_class=Response,
)
def get_document(candidate_id: str, digest: str, store: StoreDep, narrowing: NarrowingDep) -> Response:
    """The file as it arrived. Served from where it was found, and checked against its hash first.

    A path whose contents have changed is not the document that was attached, and handing it over
    under that document's name would show an operator something nobody sent.
    """
    require_candidate(store, candidate_id)
    copies = store.document_copies(candidate_id, digest, narrowing.reach.seen)
    for one in copies:
        # The first copy that is still these bytes: one replaced since must not hide another.
        handle = open_document(one.digest, one.source_path, one.bytes)
        if handle is not None:
            # Streamed from the verified handle, like the CV: the bytes sent are the bytes that were
            # hashed, and a folder of scans is never fully resident. The filename is percent-encoded
            # because it comes off a candidate's own disk -- a name holding a quote or a newline
            # would otherwise close the header and start another one.
            return StreamingResponse(
                file_chunks(handle),
                media_type="application/pdf",
                headers={"content-disposition": f"inline; filename*=utf-8''{quote(one.filename)}"},
            )
    if copies:
        first = copies[0]
        raise HTTPException(
            status_code=410,
            detail=(
                f"{first.filename!r} was attached from {first.source_path!r}, and that file "
                "cannot be read now or no longer matches. The record stands; the copy is gone."
            ),
        )
    raise HTTPException(status_code=404, detail=f"no document {digest} for {candidate_id}")


@router.delete(
    "/candidates/{candidate_id}/documents/{digest}",
    tags=["documents"],
    summary="Detach one document from a candidate",
)
def delete_document(candidate_id: str, digest: str, store: StoreDep, narrowing: NarrowingDep) -> DocumentDeleted:
    """Detaches the record. The file on disk is untouched -- it is not cvscan's to delete. With
    units on, only from your own units: another unit's copy, or one filed install-wide, stays."""
    require_candidate(store, candidate_id)
    if not store.forget_document(candidate_id, digest, narrowing.reach.editable):
        raise HTTPException(status_code=404, detail=f"no document {digest} for {candidate_id}")
    return DocumentDeleted(candidate_id=candidate_id, detached=digest)
