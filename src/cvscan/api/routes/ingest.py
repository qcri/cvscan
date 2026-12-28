"""Getting candidates into the store: uploads, server-side paths, web-sourced profiles, and
the passes that recompute what is derived from stored extractions (review, rescore)."""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, File, HTTPException, Query, Response, UploadFile

from ...chat import ChatUnavailable
from ...extract import (
    Backend,
    ExtractionError,
    build_reviewer,
)
from ...models import Candidate, basename
from ...pdf import Discovery, discover
from ...pipeline import IngestResult, unique_labels
from ...pipeline import ingest as run_ingest
from ...pipeline import rescore as run_rescore
from ...pipeline import review as run_review
from ...scoring import Scorer
from ...services.errors import NotConfigured
from ...services.ingest import Upload, file_under
from ...services.ingest import ingest_uploads as ingest_uploaded
from ...services.profiles import profile_from_description
from ...services.settings import scholar_lookup
from ...sourcing import NothingFound, profile_id
from ...store import Store, UnitRefused
from ...workflow.independence import ExposureSource
from ...workflow.narrowing import Narrowing
from ...workflow.units import RecordHow
from ..access import (
    INSTALL_WIDE_ONLY,
    NarrowingDep,
    Principal,
    PrincipalDep,
    left_out,
    narrowing_now,
    receiving_unit,
    refused_for,
    shown_assessment,
)
from ..deps import (
    ExtractorDep,
    SettingsDep,
    StoreDep,
)
from ..schemas import (
    IngestedFile,
    IngestResponse,
    ProfileRequest,
    RescoreResponse,
)

router = APIRouter()


def _save_within_limit(upload: UploadFile, target: Path, limit: int) -> None:
    """Stream an upload to disk, refusing it past `limit` bytes.

    Copying blind would let one request fill the server's temp space; the partial file is
    removed so a refused upload leaves nothing behind.
    """
    written = 0
    try:
        with target.open("wb") as handle:
            while chunk := upload.file.read(1 << 20):
                written += len(chunk)
                if written > limit:
                    raise HTTPException(
                        status_code=413,
                        detail=f"{target.name} exceeds the {limit // (1024 * 1024)} MB upload limit",
                    )
                handle.write(chunk)
    except OSError as exc:
        raise HTTPException(status_code=507, detail=f"could not store {target.name}: {exc}") from exc
    finally:
        if written > limit:
            target.unlink(missing_ok=True)


def _discovery_note(found: Discovery) -> str:
    """What the walk passed over, as a clause to append to a message about finding nothing."""
    notes = []
    if found.ignored:
        notes.append(f"{found.ignored} file(s) there are not PDFs")
    if found.unreadable:
        notes.append(f"{found.unreadable} folder(s) could not be read")
    return f" ({'; '.join(notes)})" if notes else ""


def _filed(file: Callable[[], object]) -> None:
    """File what was just read into its unit; the unit archived meanwhile is a 409 that says the CVs
    are read but in no unit, rather than an error that leaves the reader guessing."""
    try:
        file()
    except UnitRefused as exc:
        raise HTTPException(
            status_code=409,
            detail=f"Read and stored, but not filed: {exc} In no unit until an admin files it.",
        ) from exc


def _after(store: Store, principal: Principal, narrowing: Narrowing) -> Narrowing:
    """What is hidden from the caller now that new records exist.

    A record just made can be the revised CV of a person the caller may not see, which the
    narrowing worked out before it existed does not know about; and with units on, the unit's new
    records bring candidates into the caller's reach. Only someone already narrowed can be narrowed
    by a new record (it is hidden as another record of a hidden person), so for everyone else this
    costs nothing.
    """
    if not narrowing or principal.user is None:
        return narrowing
    return narrowing_now(store, principal)


def _ingest_response(
    results: list[IngestResult],
    store: Store,
    *,
    ignored: int = 0,
    unreadable: int = 0,
    relative_to: Path | None = None,
    hidden: frozenset[str] = frozenset(),
    principal: Principal | None = None,
    reachable: frozenset[str] | None = None,
) -> IngestResponse:
    """`principal`, when given, is recorded as shown the scores the response carries."""
    # Labels rather than bare basenames: a recursive scan holding `east/resume.pdf` and
    # `west/resume.pdf` would otherwise answer with two rows called "resume.pdf", one of them
    # naming "resume.pdf" as the file it duplicated.
    labels = unique_labels(results, relative_to=relative_to)
    files = []
    for result in results:
        name = labels[result.path]
        if result.error:
            files.append(IngestedFile(filename=name, status="failed", error=result.error))
            continue
        if result.skipped is not None:
            files.append(IngestedFile(filename=name, status="skipped", reason=result.skipped))
            continue
        candidate = result.candidate
        status = "ingested"
        if result.duplicate_of is not None:
            status = "duplicate"
        elif result.unchanged:
            status = "unchanged"
        # A file whose candidate is hidden from the uploader (`cvscan.workflow.narrowing`) is
        # reported without cvscan's scores: re-uploading the PDF a case shows them is not a way
        # round the case's rules.
        scored = candidate is not None and candidate.id not in hidden
        files.append(
            IngestedFile(
                filename=name,
                status=status,
                duplicate_of=labels.get(result.duplicate_of) if result.duplicate_of else None,
                candidate_id=candidate.id if candidate else None,
                name=candidate.display_name if candidate else None,
                education_score=candidate.education_score.total if scored and candidate else None,
                experience_score=candidate.experience_score.total if scored and candidate else None,
            )
        )
    if principal is not None:
        shown = [one.candidate_id for one in files if one.candidate_id and one.education_score is not None]
        shown_assessment(principal, store, shown, ExposureSource.UPLOAD)
    return IngestResponse(
        ingested=sum(1 for f in files if f.status == "ingested"),
        unchanged=sum(1 for f in files if f.status == "unchanged"),
        duplicate=sum(1 for f in files if f.status == "duplicate"),
        skipped=sum(1 for f in files if f.status == "skipped"),
        failed=sum(1 for f in files if f.status == "failed"),
        ignored=ignored,
        unreadable=unreadable,
        total_in_store=store.count() if reachable is None else len(reachable),
        files=files,
    )


@router.post("/ingest", tags=["ingest"], summary="Upload and ingest PDF CVs", status_code=201)
# A plain function, not a coroutine: extraction takes minutes, and FastAPI runs a plain function in
# its worker pool where a coroutine would run on the event loop and stall every other request.
def ingest_uploads(
    store: StoreDep,
    narrowing: NarrowingDep,
    principal: PrincipalDep,
    settings: SettingsDep,
    extractor: ExtractorDep,
    response: Response,
    files: Annotated[list[UploadFile], File(description="One or more PDF CVs.")],
    force: Annotated[bool, Query(description="Re-extract content already in the store.")] = False,
    unit_id: Annotated[
        str | None,
        Query(
            max_length=64,
            description="With units on, the unit these CVs are for. Scoped staff with one unit may leave "
            "it out; install-wide staff and admins who leave it out file the CVs under no unit.",
        ),
    ] = None,
) -> IngestResponse:
    if not files:
        raise HTTPException(status_code=422, detail="no files uploaded")
    unit = receiving_unit(store, narrowing, unit_id)
    if settings.backend is Backend.sidecar:
        # An upload arrives without a sidecar and sidecar-only means never calling the model,
        # so every file would fail. Refuse the request instead, with the reason.
        raise HTTPException(
            status_code=409,
            detail=(
                "uploads require extraction, but this deployment is configured for "
                "pre-extracted sidecars only (CVSCAN_BACKEND=sidecar); use POST /ingest/path"
            ),
        )
    names = [basename(upload.filename or "upload.pdf") for upload in files]
    for name in names:
        if not name.lower().endswith(".pdf"):
            raise HTTPException(status_code=415, detail=f"{name} is not a PDF")
    limit = settings.max_upload_bytes
    results = ingest_uploaded(
        store,
        [
            # Streamed to disk and refused past the limit, rather than read into memory first.
            Upload(name, partial(_save_within_limit, upload, limit=limit))
            for name, upload in zip(names, files, strict=True)
        ],
        extractor=extractor,
        force=force,
        # Nobody rewrites a record hidden from them, or one outside their units: either is reported
        # as unchanged, as a CV already in the store is.
        untouchable=left_out(narrowing, store),
        unit=unit,
    )
    hidden_now = frozenset(_after(store, principal, narrowing).hidden)
    _filed(lambda: file_under(store, results, unit, RecordHow.UPLOAD, actor=principal.actor, skip=hidden_now))
    now = _after(store, principal, narrowing)
    body = _ingest_response(results, store, hidden=now.ids, principal=principal, reachable=now.reachable)
    # 201 claims something was created; a batch of already-known CVs creates nothing.
    response.status_code = 201 if body.ingested else 200
    return body


@router.post("/ingest/path", tags=["ingest"], summary="Ingest PDFs already on the server", status_code=201)
def ingest_path(
    store: StoreDep,
    narrowing: NarrowingDep,
    principal: PrincipalDep,
    extractor: ExtractorDep,
    settings: SettingsDep,
    response: Response,
    # Required, with no default: an accidental call must not ingest the entire tree, which
    # in `auto` mode means paying for extraction of everything under the root.
    path: Annotated[str, Query(min_length=1, description="File or directory inside the server's CV root.")],
    force: Annotated[bool, Query()] = False,
    unit_id: Annotated[
        str | None,
        Query(
            max_length=64,
            description="With units on, the unit these CVs are for. Scoped staff with one unit may leave "
            "it out; install-wide staff and admins who leave it out file the CVs under no unit.",
        ),
    ] = None,
) -> IngestResponse:
    if settings.cv_root is None:
        raise HTTPException(status_code=404, detail="server-side ingest is disabled")
    unit = receiving_unit(store, narrowing, unit_id)
    target = (settings.cv_root / path).resolve()
    # Containment check on the resolved path: without it, `?path=../../etc` would let a
    # caller walk the server's filesystem.
    if target != settings.cv_root and settings.cv_root not in target.parents:
        raise HTTPException(status_code=400, detail=f"{path} is outside the server's CV root")
    if not target.exists():
        raise HTTPException(status_code=404, detail=f"{path} not found")
    # `discover`, not `find_pdfs`: a folder this server cannot read holds CVs that will never be
    # ingested, and a caller told only about the files that worked would believe the corpus is
    # complete. The counts ride along in the response rather than failing the request, because the
    # readable CVs are still worth having.
    found = discover([target])
    if not found.pdfs:
        # Still a 404 -- there is nothing to ingest -- but never a bare one: "no PDFs here",
        # "this folder holds .docx CVs" and "this server may not read that folder" are three
        # different problems with three different fixes, and the walk already knows which it is.
        raise HTTPException(status_code=404, detail=f"no PDFs under {path}{_discovery_note(found)}")
    results = run_ingest(
        list(found.pdfs),
        store=store,
        extractor=extractor,
        scorer=Scorer(),
        force=force,
        untouchable=left_out(narrowing, store),
        unit=unit,
        # A folder on the server is a folder scan, forced or not: erased people stay erased. A
        # deliberate re-application is an upload, or `cvscan ingest --force` by the operator.
        read_erased=False,
        # A research CV is featured on its h-index, so one that does not state it is looked up by
        # its ORCID as it lands, rather than waiting for a backfill nobody has scheduled.
        lookup_scholar=scholar_lookup(),
    )
    hidden_now = frozenset(_after(store, principal, narrowing).hidden)
    _filed(lambda: file_under(store, results, unit, RecordHow.INGEST, actor=principal.actor, skip=hidden_now))
    now = _after(store, principal, narrowing)
    body = _ingest_response(
        results,
        store,
        ignored=found.ignored,
        unreadable=found.unreadable,
        # Relative to the root the caller addresses rather than to the target, so `?path=batch-3`
        # answers with "batch-3/east/cv.pdf" -- a name the next request can be made with.
        relative_to=settings.cv_root,
        hidden=now.ids,
        principal=principal,
        reachable=now.reachable,
    )
    response.status_code = 201 if body.ingested else 200
    return body


@router.post(
    "/review",
    tags=["ingest"],
    dependencies=INSTALL_WIDE_ONLY,
    summary="Write the assessment and interview questions for candidates that lack them",
)
def review(store: StoreDep) -> dict[str, int]:
    """For records ingested before those existed. Extraction is not repeated."""
    finish = build_reviewer()
    if finish is None:
        raise HTTPException(status_code=409, detail="reviews are disabled (CVSCAN_ANALYSIS=0)")
    return {"reviewed": run_review(store, finish)}


@router.post(
    "/profiles",
    tags=["ingest"],
    summary="Build a candidate from a description, by searching the public record",
    status_code=201,
)
def make_profile(
    request: ProfileRequest, store: StoreDep, response: Response, narrowing: NarrowingDep, principal: PrincipalDep
) -> Candidate:
    """Research a person nobody has sent a CV for, and store what the public record supports.

    The result is an ordinary candidate -- scored, filterable, searchable -- carrying `sourced`,
    which says it was assembled from a web search, what it was searched against, every page it
    rests on, how firmly each is tied to this person, and what could not be settled. `from_search`
    on the record is the short form of that, and every client showing a candidate should read it.

    This is one of the routes that spends: it runs an agent over the web and then a model over
    what the agent found. Takes a minute or two, and the connection is held for it. A description
    already profiled is served from the store unless `refresh` is set.
    """
    unit = receiving_unit(store, narrowing, request.unit_id)
    # Before any work: a refresh rewrites the record, and nobody rewrites one hidden from them by a
    # case. A profile outside the caller's units is not refused: they describe the person in their
    # own words, and finding the same person makes it theirs too, as re-sending a CV does. A
    # refresh of it is refused all the same -- the record is not theirs to rewrite yet.
    pid = profile_id(request.description)
    if (hidden := narrowing.hidden.get(pid)) is not None:
        raise refused_for(hidden)
    if request.refresh and narrowing.hides(pid) is not None and store.get(pid) is not None:
        raise HTTPException(status_code=403, detail="Build it without a refresh first: it is not in your units yet.")
    try:
        made = profile_from_description(store, request.description, refresh=request.refresh)
    except NotConfigured as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except NothingFound as exc:
        # 422 rather than 404: the request was understood and nothing is missing from the server --
        # the description itself did not pin down somebody the public record knows about.
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (ChatUnavailable, ExtractionError) as exc:
        raise HTTPException(status_code=502, detail=f"could not build a profile: {exc}") from exc
    # The person found may be someone a case hides from the caller (the same email as a candidate
    # in it): refused before filing, so nothing is filed for a candidate left out.
    if (hidden := _after(store, principal, narrowing).hidden.get(made.candidate.id)) is not None:
        raise refused_for(hidden)
    if unit:
        _filed(lambda: store.add_record(made.candidate.id, unit, RecordHow.SOURCED, actor=principal.actor))
    if (hidden := _after(store, principal, narrowing).hides(made.candidate.id)) is not None:
        raise refused_for(hidden)
    if made.already:
        response.status_code = 200
    shown_assessment(principal, store, [made.candidate.id], ExposureSource.PROFILE)
    return made.candidate


@router.post(
    "/rescore",
    tags=["ingest"],
    dependencies=INSTALL_WIDE_ONLY,
    summary="Recompute rankings and scores from stored extractions",
)
def rescore(store: StoreDep) -> RescoreResponse:
    return RescoreResponse(rescored=run_rescore(store, Scorer()))
