"""Ingest orchestration: read PDF -> extract -> score -> store.

Extraction is I/O bound on the API, so files are processed concurrently, but every
database write happens on the calling thread. One bad file never aborts a batch: each
failure is captured on its own `IngestResult`.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from .chat import (
    UNTITLED,
    Agent,
    Answer,
    ChatBusy,
    ChatGone,
    ChatSettings,
    ChatUnavailable,
    HarnessAgent,
    Watch,
    fingerprint,
    recap,
    title_for,
    write_workspace,
)
from .extract import ExtractionError, Extractor, Reviewer, sidecar_path
from .focus import Focus, Judge, classify
from .focus import fingerprint as read_from_record
from .integrity import integrity_flags
from .models import UPLOAD_SOURCE_PREFIX, Candidate, DocumentKind, ExtractedCV, SuppliedDocument, written_on
from .pdf import PdfDocument, PdfError, content_hash, discover, document_at, is_pdf, open_document, read_pdf
from .research import stamp
from .scholar import ScholarRecord, ScholarUnavailable, names_agree, orcids_in
from .scoring import Scorer, h_index_bar, needs_an_index
from .similar import Embedder, Match, Vector, Vectorise, needs_embedding, rank, vectors_for
from .store import Attachment, ChatSession, Store
from .store.generation import StaleWork
from .store.suppression import SUPPRESSED, Suppressed

logger = logging.getLogger(__name__)


DEFAULT_WORKERS = 4

#: Copies of one document that may be sent to the *extractor* when a batch holds byte-identical
#: files. Cached copies are read regardless -- that is a file open, not a call -- but an extractor
#: failing for its own reasons must not be asked once per copy, so a batch holding fifty copies of
#: one CV cannot turn one API outage into fifty calls.
MAX_DUPLICATE_ATTEMPTS = 2


@dataclass(frozen=True, slots=True)
class IngestResult:
    path: Path
    candidate: Candidate | None = None
    error: str | None = None
    unchanged: bool = False
    #: Why this file was read but not stored -- it is not a CV. Not an error: a folder of
    #: applications holds cover letters and transcripts, and skipping those is the correct
    #: outcome rather than a failure to report.
    skipped: str | None = None
    #: Set when this file duplicated another file *in the same batch*, rather than content
    #: that was already stored. The two look identical from `unchanged` alone, and telling a
    #: user "already in the store" about a file they just supplied twice is simply wrong.
    duplicate_of: Path | None = None
    #: A publication record looked up for this CV during this run, to be remembered once the
    #: candidate is stored. Already applied to `candidate`.
    scholar: ScholarRecord | None = None

    @property
    def ok(self) -> bool:
        return self.error is None

    @property
    def stored(self) -> bool:
        """Whether this file put a candidate in the store, now or on an earlier run."""
        return self.candidate is not None


def ingest(
    paths: Sequence[Path],
    *,
    store: Store,
    extractor: Extractor,
    scorer: Scorer | None = None,
    workers: int = DEFAULT_WORKERS,
    force: bool = False,
    untouchable: frozenset[str] = frozenset(),
    sources: Mapping[Path, str] | None = None,
    keep_originals: bool = False,
    attach_others: bool = True,
    lookup_scholar: Callable[[str, str | None], ScholarRecord | None] | None = None,
    on_result: Callable[[IngestResult], None] | None = None,
    unit: str = "",
    read_erased: bool = False,
) -> list[IngestResult]:
    """Ingest each PDF in `paths`, returning one result per file in input order.

    `read_erased`: read PDFs that were erased on request (docs/erasure.md). False for a folder scan,
    which must not bring a person back; True for an upload by staff (a deliberate new application)
    and for `--force`. A refused PDF is reported as skipped, with the reason.

    `unit` is the unit the documents sent with these CVs belong to (`cvscan.workflow.units`);
    install-wide ('') by default. The unit's record of each candidate is the caller's to add.

    A file already in the store with identical content is reported as `unchanged` and not
    re-extracted unless `force` is set -- and never if its candidate is in `untouchable`, the ones
    hidden from whoever asked (`cvscan.workflow.narrowing`), who may not rewrite a record they may
    not read. Two paths holding the same bytes are extracted once,
    and the second reports the first's outcome -- including its failure, so a file is never
    announced as ingested when its content is not in the database.

    `on_result` fires as each file settles -- for a duplicate, when the file it duplicates
    settles, and for a success, only once the candidate is durably written, so a reported
    success is never a claim about a row that does not exist. A path listed twice is one
    file: it is announced once and appears twice in the returned list.

    `sources` maps a path to what should be recorded as its origin, for callers that ingest a
    copy: a candidate whose source reads `/tmp/cvscan-upload-ab12/cv.pdf` outlives that
    directory, so storing the path of a copy leaves a dead reference in the database and
    exposes the server's layout for nothing. Errors about those paths name the file alone, since
    that is all the caller sent. `keep_originals` goes with it: the same callers have the only
    copy of the PDF, so the store keeps one, and the record can still be checked against the
    document it came from.

    `extractor` and `scorer` are called from several threads at once and must therefore be
    safe to share. The bundled implementations are: `LLMExtractor` holds one model
    client (thread-safe; its learned capabilities are locked), `SidecarExtractor` writes one file per source path,
    and scoring is pure over an immutable ranking table.

    `lookup_scholar` is asked for a publication record for each CV `scoring.needs_an_index` says one
    could still matter for -- a research candidate whose h-index is missing, or below the bar for
    their rung, since that is the one thing the Featured label on that ladder is decided by, and a
    candidate whose CV omits it should not have to wait for someone to remember a backfill command.
    It is called with the CV's text and the candidate's name, and left out by default: it reaches the
    network, and a library caller decides whether that is allowed. `scholar.for_text` is the
    implementation the CLI, the API and the UI pass.

    Memory is bounded by `workers`, not by the size of the batch.
    """
    scorer = scorer or Scorer()
    known = store.known_ids() if not force else store.known_ids() & untouchable
    # Documents already found not to be CVs. A folder of applications is rescanned as it grows,
    # and its certificates and cover letters do not become CVs in the meantime, so reading them
    # again is a call per document to reach the same answer. `--force` skips this ledger.
    passed_over = store.skipped_ids() if not force else {}
    # The same path listed twice is one file: hash and extract it once, then report it for
    # each position the caller asked about.
    unique_paths = list(dict.fromkeys(paths))

    # Hash first, cheaply and without retaining file contents, so duplicates inside the
    # batch are found before any of them is sent to the extractor.
    hashes: dict[Path, str | Exception] = {}
    owner: dict[str, Path] = {}
    #: Every path holding one document, in the order the caller listed them.
    twins: dict[str, list[Path]] = {}
    for path in unique_paths:
        try:
            hashed = content_hash(path)
        except OSError as exc:
            hashes[path] = exc
            continue
        hashes[path] = hashed
        owner.setdefault(hashed, path)
        twins.setdefault(hashed, []).append(path)

    def attempt(path: Path) -> tuple[PdfDocument, ExtractedCV] | IngestResult:
        """One file read and extracted, or the failure to report for it."""
        try:
            doc = read_pdf(path)
        except (PdfError, OSError) as exc:
            return IngestResult(path=path, error=str(exc))
        try:
            return doc, extractor.extract(doc)
        except ExtractionError as exc:
            return IngestResult(path=path, error=str(exc))
        except Exception as exc:
            # Deliberately broad: one malformed CV must not abort a 500-file batch.
            return IngestResult(path=path, error=f"{path.name}: unexpected {type(exc).__name__}: {exc}")

    def process(path: Path) -> IngestResult:
        digest = hashes[path]
        if isinstance(digest, Exception):
            return IngestResult(path=path, error=str(digest))
        if digest in known and (stored := store.get(digest)) is not None:
            # `known` is a snapshot taken before the batch started; the row is read again here
            # because another process may have deleted it meanwhile. Reporting "already in the
            # store" for a candidate that is no longer there would be a wrong answer *and* would
            # quietly drop the CV, so a deleted one falls through and is ingested properly.
            return IngestResult(path=path, candidate=stored, unchanged=True)
        if (remembered := passed_over.get(digest)) is not None:
            return IngestResult(path=path, skipped=remembered)
        if not read_erased and store.is_suppressed(digest):
            # Before anything is spent reading it; `persist` checks again as it writes.
            return IngestResult(path=path, skipped=SUPPRESSED)
        if owner[digest] != path:
            # A duplicate of another file in this batch: resolved once its primary settles.
            return IngestResult(path=path, unchanged=True)

        # Identical bytes can differ in what sits *beside* them: a `.cv.json` written when one copy
        # was ingested is a valid extraction of the other, and under `--backend sidecar` it is the
        # only extraction available at all. So every copy is a candidate for reading this document,
        # cached ones first -- which rescues a document whose other copies cannot be read, and
        # spares the model a call it does not need.
        failures: dict[Path, str] = {}
        outcome: tuple[PdfDocument, ExtractedCV] | None = None
        for source in _attempt_order(twins[digest], primary=path):
            attempted = attempt(source)
            if not isinstance(attempted, IngestResult):
                outcome = attempted
                break
            failures[source] = attempted.error or ""
        if outcome is None:
            # This path's own failure by preference: it is the one the report is filed under, so a
            # copy's error would read as a problem with a file the user was not told about.
            return IngestResult(path=path, error=failures.get(path) or next(iter(failures.values())))
        doc, cv = outcome

        if (reason := not_a_cv(cv)) is not None:
            # Written before it is announced, for the same reason a candidate is: a report that
            # says "not a CV" should mean the next scan of this folder will not pay to re-read it.
            store.remember_skipped(digest, reason, _recorded(path, sources))
            return IngestResult(path=path, skipped=reason)
        if not cv.education and not cv.experience:
            # Loud, not skipped: this is what a failed extraction of a real CV looks like -- a
            # scan the model could not structure -- and a CV that quietly disappears from the
            # corpus is worse than one that is reported and retried on the next run.
            return IngestResult(
                path=path, error=f"{path.name}: read as a CV, but no education or experience could be extracted"
            )

        # Whether to trust the text layer is the same judgment that decided how to ask for the
        # extraction: a few header scraps are not a searchable copy of the CV, which is why the
        # transcript was requested in the first place.
        raw_text = doc.text if doc.has_text_layer else (cv.transcript or doc.text or "")
        build = partial(
            scorer.build,
            candidate_id=doc.sha256,
            source_path=_recorded(path, sources),
            cv=cv,
            raw_text=raw_text,
            source_pages=doc.page_count,
            extraction_model=extractor.name,
            integrity_flags=integrity_flags(doc, cv),
        )
        # A publication record already looked up for this document survives its re-extraction. It
        # was confirmed against an ORCID rather than read off the CV, so a new extraction is no
        # reason to forget it -- and both the h-index shown beside the candidate's name and the
        # filter that finds them are built from it.
        record = store.scholar_for(doc.sha256)
        if record is not None and not names_agree(cv.full_name, record.name):
            # A record an older build matched by ORCID alone, before the profile had to be named
            # like the candidate. Dropped rather than carried forward, and `needs_an_index` will
            # ask again below: a stranger's h-index is what this whole lookup exists to avoid.
            logger.warning("stored publication record for %s names %r; ignored", path.name, record.name)
            record = None
        candidate = build(scholar=record)
        # Looked up in the worker, so a batch of research CVs looks them up in parallel like
        # everything else. A failed lookup is a None, not an exception; `scholar` says why.
        #
        # Asked even when a record is already stored, if that record still leaves the candidate
        # short of their bar: an h-index only grows, and the register may have caught up with a
        # paper since. `needs_an_index` is the whole condition.
        needed = lookup_scholar is not None and needs_an_index(candidate)
        # Every place an identifier can be written -- the links, the text layer, and the transcript
        # a model read back off a scan. `written_on` is the one definition of that, so an ingest and
        # a backfill cannot disagree about whether a CV names an ORCID.
        identifiers = written_on(cv, raw_text)
        if needed and lookup_scholar is not None:  # `needed` implies it; restated for the checker
            try:
                found = lookup_scholar(identifiers, cv.full_name)
            except ScholarUnavailable as exc:
                # An ingest is about the CV in front of it. A register that is down costs this
                # candidate their h-index until somebody runs the backfill, and costs the ingest
                # nothing -- which is why the backfill exists.
                logger.warning("no publication record for %s: %s", path.name, exc)
                found = None
            if found is not None:
                return IngestResult(path=path, candidate=build(scholar=found), scholar=found)
        return IngestResult(path=path, candidate=candidate)

    settled: dict[Path, IngestResult] = {}
    waiting: dict[str, list[Path]] = {}

    def announce(result: IngestResult) -> None:
        result = _relabelled(result, sources)
        settled[result.path] = result
        if on_result:
            on_result(result)

    def persist(result: IngestResult) -> IngestResult:
        """Write a new candidate, so that announcing success cannot outrun the database.

        One transaction per CV: negligible beside the extraction that produced it, and it
        keeps "ok" meaning "stored". A write failure becomes this file's error rather than
        aborting the batch.
        """
        if result.candidate is None:
            return result
        gone = result.unchanged and not read_erased and store.get(result.candidate.id) is None
        if gone and store.is_suppressed(result.candidate.id):
            # Unchanged when the scan began, erased while it ran: not reported as stored.
            return IngestResult(path=result.path, skipped=SUPPRESSED)
        if not result.unchanged:
            try:
                store.upsert(result.candidate, refuse_erased=not read_erased)
                # This document has now proved it is a CV, so it must not stay in the ledger of
                # things found not to be one: a `--force` run is how a misclassification gets
                # corrected, and the correction has to outlive the record it wrote.
                store.forget_skipped(result.candidate.id)
            except Suppressed:
                return IngestResult(path=result.path, skipped=SUPPRESSED)
            except sqlite3.Error as exc:
                return IngestResult(path=result.path, error=f"{result.path.name}: could not be stored: {exc}")
        # After the record: a copy without a row is litter, a row without a copy only loses the
        # PDF view, and `keep_original` reports its own failures. Runs for an unchanged candidate
        # too, so re-uploading a CV that predates the copies -- or whose copy was lost -- restores
        # it, which is what the UI tells the reviewer to do.
        if keep_originals and store.original(result.candidate.id) is None:
            store.keep_original(result.candidate.id, result.path)
        if result.scholar is not None and not result.unchanged:
            # After the row exists: this rebuilds the candidate with the record, which is the same
            # thing `attempt` already built, so the stored row and the returned object agree.
            store.remember_scholar(result.candidate.id, result.scholar)
        return result

    with ThreadPoolExecutor(max_workers=max(workers, 1)) as pool:
        futures = {pool.submit(process, path): path for path in unique_paths}
        # as_completed, not map: a slow file must not hold back progress on the rest.
        for future in as_completed(futures):
            result = future.result()
            digest = hashes[result.path]
            if isinstance(digest, str) and owner[digest] != result.path:
                # A duplicate can arrive either side of its primary: mirror it now if the
                # primary has already settled, otherwise queue it for when the primary does.
                if primary := settled.get(owner[digest]):
                    announce(_mirror(result.path, primary))
                else:
                    waiting.setdefault(digest, []).append(result.path)
                continue

            result = persist(result)
            announce(result)
            if isinstance(digest, str):
                for path in waiting.pop(digest, []):
                    announce(_mirror(path, result))

    # Duplicates whose primary was skipped as already-known settle against the store.
    for digest, duplicate_paths in waiting.items():
        primary = settled.get(owner[digest]) or IngestResult(path=owner[digest], candidate=store.get(digest))
        for path in duplicate_paths:
            announce(_mirror(path, primary))

    # After every CV in this pass is stored, because attaching is by folder and a cover letter
    # cannot find its candidate before that candidate exists. Free -- no page is read and no model
    # is called -- so it runs on every ingest rather than waiting to be asked for.
    if attach_others:
        attach_documents(
            list(dict.fromkeys(paths)),
            store=store,
            ingested={path: result.candidate.id for path, result in settled.items() if result.candidate is not None},
            # Whoever keeps the CVs keeps what came with them: both are for the caller whose files
            # live somewhere that will not outlast the request.
            keep=keep_originals,
            # `sources` means the caller ingested copies, so the directories these sit in were made
            # by whatever wrote the copies rather than by whoever sent the application.
            as_a_batch=sources is not None,
            unit=unit,
        )

    return [settled[path] for path in paths]


@dataclass(frozen=True, slots=True)
class Attached:
    """What one pass over a folder made of the documents that are not CVs."""

    #: Documents newly attached to a candidate.
    attached: int = 0
    #: Already attached on an earlier pass. A growing folder is rescanned; this is the usual case.
    already: int = 0
    #: In a folder holding more than one CV, so which candidate sent them cannot be told. Counted
    #: and reported rather than guessed at: attaching one applicant's references to another is a
    #: worse outcome than leaving them unattached.
    ambiguous: int = 0
    #: In a folder holding no CV at all -- loose files at the top of a corpus. Same reasoning.
    orphaned: int = 0
    #: Attached before, and found at a new path this pass -- a renamed file, or a tidied folder.
    #: The record now points where the document is instead of reporting it as lost.
    moved: int = 0
    #: Not a plain file with a single name -- a symlink, or a second hard link. Refused because a
    #: document served from such a path need not be a file anybody sent.
    linked: int = 0
    #: The candidate was deleted between their folder being read and the row being written. The
    #: document is on no record; counted rather than reported as already attached, which would say
    #: it was on one.
    vanished: int = 0
    #: Folders the walk could not open. Counted for the reason the CV scan counts them: "no
    #: documents here" and "I was not allowed to look" are different, and only one is good news.
    unreadable_folders: int = 0
    #: Files that could not be read or hashed -- permission denied, a broken mount, an I/O error.
    #: Separate from the folder count because the operator's next move is different: one is a
    #: directory to open up, the other a file. Never silent, since a document nobody can read is
    #: not the same as a document nobody sent.
    unreadable_files: int = 0

    @property
    def unclaimed(self) -> int:
        return self.ambiguous + self.orphaned


def attach_documents(
    paths: Sequence[Path],
    *,
    store: Store,
    ingested: Mapping[Path, str] | None = None,
    keep: bool = False,
    as_a_batch: bool = False,
    unit: str = "",
) -> Attached:
    """Attach every non-CV PDF to the candidate whose CV shares its folder.

    The folder is the only association cvscan will make. A name is not evidence -- two applicants
    called Mohamed put a `cover_letter.pdf` in two folders, and matching on the filename or on a
    name inside the document would eventually file one person's references under another's record.
    A folder holding exactly one CV is a claim the corpus itself makes about who sent what.

    Nothing here reads a document. The files are hashed and measured; no page is parsed and no
    model is called, so this pass is free and can be re-run over a growing folder as often as
    anybody likes.

    Discovery is the same walk the CVs came through, so a document inherits its case-insensitive
    suffix, its AppleDouble filtering and -- the one that matters -- its habit of counting a folder
    it could not open instead of passing over it in silence. A path naming a single file is read as
    the folder it sits in: "attach the documents beside this CV" is the only sensible reading of it,
    and a lone file has no siblings of its own to offer.

    `ingested` names the CVs this pass has just stored, by the path they were read from. An upload
    records a synthetic source (`upload:cv.pdf`) with no folder to be found under, so without this
    the batch a reviewer sent together would claim nobody; with it, the directory the upload landed
    in is that candidate's folder and the same rule decides the rest -- two CVs uploaded together
    are as ambiguous as two in a directory, for the same reason.

    `keep` copies each attached document into the store and records that copy as where it came
    from. For uploads, whose own directory is deleted as the response is written: a record pointing
    into it would be indistinguishable, a minute later, from one whose file somebody moved.

    `as_a_batch` says these paths are one group however they are laid out, which is what an upload
    is: the files were sent together, and the directories they were written into are an artifact of
    saving them -- one per file, so that two arriving under one name do not overwrite each other.
    Read by folder, every one of them would sit alone and belong to nobody. The rule is otherwise
    the same, ambiguity included: two CVs sent in one batch claim it jointly, so nothing attaches.
    """
    known: dict[tuple[int, int] | str, list[str]] = {}
    ids: set[str] = set()
    # The CV's own path as well as its hash. A candidate id *is* the PDF's hash, so the hash check
    # normally settles it -- but "normally" is doing a lot of work in a sentence that decides
    # whether a candidate's CV gets attached to them as one of their own other documents.
    cv_paths: set[Path] = set()
    for candidate_id, source in store.candidate_sources():
        ids.add(candidate_id)
        if source.startswith(UPLOAD_SOURCE_PREFIX):
            # An upload records a synthetic source (`upload:cv.pdf`) whose "parent" resolves to the
            # working directory, so leaving it in would make every loose PDF in whatever folder a
            # surface was started in a document belonging to whoever was uploaded first.
            continue
        cv = Path(source)
        cv_paths.add(cv.resolve())
        known.setdefault(_folder(cv.parent), []).append(candidate_id)
    for read_from, candidate_id in (ingested or {}).items():
        # The CV as it was on disk for this pass, which is the only address an upload ever has.
        ids.add(candidate_id)
        cv_paths.add(read_from.resolve())
        here = known.setdefault(_folder(read_from.parent), [])
        if candidate_id not in here:
            # Only if the record did not already put them here. A candidate ingested from a folder
            # arrives twice -- once from their stored `source_path` and once from this pass -- and
            # counting them twice makes their own folder look like it holds two CVs, so every
            # document beside their CV is reported ambiguous and attached to nobody.
            here.append(candidate_id)

    # Everyone this batch stored, when the batch is the grouping. Deduplicated because one CV sent
    # twice under two names is one candidate, and a folder holding it twice is not ambiguous.
    sent_together = list(dict.fromkeys((ingested or {}).values()))
    attached = already = ambiguous = orphaned = moved = linked = vanished = 0
    beside, folders, unopened = _to_scan(paths)
    found = discover(folders)
    for path in sorted({*found.pdfs, *beside}):
        try:
            size = path.stat().st_size
        except OSError:
            unopened += 1
            continue
        if document_at(str(path), size) is None:
            # Not a plain file with one name: a symlink, or a second hard link to an inode that is
            # also reachable from outside the corpus. Either would let a file nobody sent be served
            # under a candidate's name, so it is counted rather than attached -- and counted rather
            # than dropped in silence, because a corpus deduplicated with hard links would
            # otherwise attach nothing for no visible reason.
            linked += 1
            continue
        try:
            digest = content_hash(path)
        except (OSError, PdfError):
            # The CV beside it was ingested regardless, so this does not fail the pass -- but it is
            # counted, because a document nobody can read is not the same as one nobody sent.
            unopened += 1
            continue
        if digest in ids or path.resolve() in cv_paths:
            # A CV, or a second copy of one. Not an "other document".
            continue
        owners = sent_together if as_a_batch else known.get(_folder(path.parent), [])
        if len(owners) > 1:
            ambiguous += 1
            continue
        if not owners:
            orphaned += 1
            continue
        at = store.keep_document(digest, path) if keep else None
        document = SuppliedDocument(
            digest=digest, filename=path.name, source_path=str(at or path), bytes=size, found_at=stamp()
        )
        match store.remember_document(owners[0], document, unit, original=path if keep else None):
            case Attachment.attached:
                attached += 1
            case Attachment.no_candidate:
                # The candidate went away between the folder being read and the row being written.
                # Not "already attached": this document is on no record at all.
                vanished += 1
            case _ if _has_moved(store, owners[0], document):
                moved += 1
            case _:
                already += 1
    return Attached(
        attached=attached,
        already=already,
        ambiguous=ambiguous,
        orphaned=orphaned,
        moved=moved,
        linked=linked,
        vanished=vanished,
        unreadable_folders=found.unreadable,
        unreadable_files=unopened,
    )


def _folder(directory: Path) -> tuple[int, int] | str:
    """What makes two paths the same folder: the folder itself, where the filesystem can say.

    Device and inode rather than the resolved path, because a corpus reached through a bind mount
    or from inside a container has two absolute paths that both `resolve()` -- to different strings.
    A CV ingested as `/host/applications/A/cv.pdf` and a document pass run over `/data/applications`
    would otherwise be two folders, and every document beside that CV would be counted orphaned.

    A folder that cannot be stat'd falls back to its resolved path, which is what keeps a candidate
    whose CV file has since been deleted claiming its folder: two CVs ingested from one directory
    stay ambiguous even after one of the files goes, because the record is the claim, not the file.
    """
    try:
        status = directory.stat()
    except OSError:
        return str(directory.resolve())
    return (status.st_dev, status.st_ino)


def _to_scan(paths: Sequence[Path]) -> tuple[list[Path], list[Path], int]:
    """The PDFs beside any file named, the directories to walk, and what could not be read.

    A directory is walked recursively, as the CV scan walks it. A path naming a *file* means the
    documents beside that file and nothing deeper: `cvscan ingest ~/Downloads/cv.pdf` is a request
    about one CV, and reading it as "walk ~/Downloads" would sweep an unrelated tree into somebody's
    application. Its own folder is the most that can be meant, and even that is a stretch.
    """
    beside: list[Path] = []
    folders: list[Path] = []
    unreadable = 0
    for path in paths:
        if path.is_dir():
            folders.append(path)
            continue
        try:
            beside.extend(one for one in path.parent.iterdir() if is_pdf(one))
        except OSError:
            # Named a file in a folder that cannot be listed, or named nothing at all. Either way
            # its documents were not seen, and that is the operator's to know rather than to infer.
            unreadable += 1
    return beside, folders, unreadable


def _has_moved(store: Store, candidate_id: str, document: SuppliedDocument) -> bool:
    """Point an attached document at the copy just found, if the recorded one is not there.

    Only when the old path has actually gone. The same document can legitimately sit under two
    names in one folder, and repointing on every pass would flip a record between them -- so the
    displayed name stays put while the file it names still exists.
    """
    for kept in store.documents_for(candidate_id):
        if kept.digest != document.digest:
            continue
        if kept.source_path == document.source_path:
            return False
        # By content, not by size. An unrelated PDF that happens to be the same length can come to
        # sit at the old path, and taking that for the document would leave the record pointing at
        # a stranger's file while the real one sat one rename away, reported lost for good. Reached
        # only when the same document is found at a second path, so the hash is not on the common
        # path of a re-scan.
        old = open_document(kept.digest, kept.source_path, kept.bytes)
        if old is not None:
            old.close()
            return False
        return store.repoint_document(
            candidate_id, document.digest, filename=document.filename, source_path=document.source_path
        )
    return False


#: How each kind of document reads in a sentence, for saying what was skipped and why.
NOT_CV_REASONS: dict[DocumentKind, str] = {
    DocumentKind.cover_letter: "a cover letter",
    DocumentKind.transcript: "a transcript",
    DocumentKind.certificate: "a certificate",
    DocumentKind.other: "not a CV",
}


def not_a_cv(cv: ExtractedCV) -> str | None:
    """Why this document should not become a candidate, or None if it should.

    What the document is, as the model read it -- deliberately not inferred from an empty
    extraction, which says only that nothing could be read and is as likely to mean a CV that
    failed to parse as a letter. Those are reported as failures instead, so that a real CV cannot
    disappear into a count of documents passed over.
    """
    if cv.document_kind is not DocumentKind.cv:
        return NOT_CV_REASONS[cv.document_kind]
    return None


def _attempt_order(paths: list[Path], *, primary: Path) -> list[Path]:
    """Every path holding one document, in the order to try reading it from.

    Cached copies first, and all of them: reading a `.cv.json` costs a file open, so an unusable
    one must not consume the budget that exists to stop a failing *model* from being asked once per
    copy. Only the attempts that could cost a call are capped. `primary` leads each group, so a
    lone file -- the ordinary case -- is read exactly as before, and a corrupt sidecar beside the
    second copy cannot hide a good one beside the third.
    """
    if len(paths) == 1:
        return list(paths)
    cached: list[Path] = []
    uncached: list[Path] = []
    for path in sorted(paths, key=lambda path: path != primary):
        (cached if sidecar_path(path).is_file() else uncached).append(path)
    return cached + uncached[:MAX_DUPLICATE_ATTEMPTS]


def unique_labels(results: Iterable[IngestResult], *, relative_to: Path | None = None) -> dict[Path, str]:
    """A name per file for a report, unambiguous within one batch.

    Two files can arrive as `resume.pdf` -- uploaded together, or sitting in two subfolders of a
    scanned tree -- and a report that groups outcomes by kind rather than listing them in order
    leaves no way to tell which of the two was ingested and which duplicated it. Given a root, the
    path relative to it says which; without one -- uploads, whose real path is a scratch directory
    nobody should see -- the repeats are numbered in the order they were listed.
    """
    paths = [result.path for result in results]
    if relative_to is not None:
        return {path: _relative(path, relative_to) for path in paths}
    counts = Counter(path.name for path in paths)
    seen: Counter[str] = Counter()
    labels: dict[Path, str] = {}
    for path in paths:
        seen[path.name] += 1
        labels[path] = path.name if counts[path.name] == 1 else f"{path.name} ({seen[path.name]})"
    return labels


def _relative(path: Path, root: Path) -> str:
    """`path` as said from `root`, or its bare name if it turns out not to be under one."""
    try:
        return str(path.relative_to(root))
    except ValueError:
        return path.name


def _mirror(path: Path, primary: IngestResult) -> IngestResult:
    """The outcome for a file whose content was handled under another path.

    On failure the message names the file that actually failed: identical content is
    extracted once, so a bare copy of the primary's error would read as this file's own
    problem.
    """
    if primary.candidate is not None:
        return IngestResult(path=path, candidate=primary.candidate, unchanged=True, duplicate_of=primary.path)
    if primary.skipped is not None:
        # Identical content, so the same judgment: two copies of one cover letter are two skips.
        return IngestResult(path=path, skipped=primary.skipped)
    cause = primary.error or "it was not stored"
    return IngestResult(path=path, error=f"{path.name}: identical to {primary.path.name}, and {cause}")


def _recorded(path: Path, sources: Mapping[Path, str] | None) -> str:
    """What to store as a candidate's origin: the caller's label for it, if it gave one."""
    return str(path) if sources is None else sources.get(path, str(path))


def _relabelled(result: IngestResult, sources: Mapping[Path, str] | None) -> IngestResult:
    """The result as the caller should see it, with no path of ours in the error text.

    Most messages already name the file rather than its location, but an OS-level failure
    quotes the whole path, which for a copy is a temporary directory: that tells the caller
    nothing and exposes the server's layout. The bare filename, not the recorded origin: the
    caller uploaded `broken.pdf`, so that is what its error should be about.
    """
    if not sources or not result.error or result.path not in sources:
        return result
    if str(result.path) not in result.error:
        return result
    return IngestResult(
        path=result.path,
        error=result.error.replace(str(result.path), result.path.name),
        unchanged=result.unchanged,
        duplicate_of=result.duplicate_of,
    )


def decide_fields(
    store: Store,
    *,
    judge: Judge | None = None,
    again: bool = False,
    on_result: Callable[[str, Focus | None], None] | None = None,
) -> tuple[int, int]:
    """Decide what kind of work each candidate does. Returns (decided, could not).

    Only the ones nobody has judged, unless `again`: the answer is a reading of a stored record, so
    running it twice over an unchanged record spends a call to arrive where it already was. A
    re-ingest that rewrites the record leaves the old judgement in place, which is why `again`
    exists -- and why it is not the default, since most re-ingests are the same bytes.

    One unreachable call does not end the pass. `classify` returns None and the candidate is simply
    left unjudged, which the filter reads as "keep", so a half-finished pass never hides anybody.
    """
    decided = failed = 0
    if again:
        wanted = [one.id for one in store.iter_candidates()]
    else:
        # Anyone unjudged, and anyone whose judgement was made from a record that has since been
        # re-extracted: a stale answer is treated as no answer, so it neither hides somebody the CV
        # no longer describes nor costs a call on a record that has not moved.
        wanted = store.unjudged_candidates({one.id: read_from_record(one) for one in store.iter_candidates()})
    for candidate_id in wanted:
        # Before the record is read, so the reading and the generation describe the same corpus.
        started = store.removal_generation()
        candidate = store.get(candidate_id)
        if candidate is None:
            continue
        found = classify(candidate, judge=judge)
        # Counted on what was *stored*, not on what came back. A candidate deleted while their call
        # was in flight writes nothing, and reporting that as decided would tell an operator the
        # pass covered somebody it did not -- and leave them out of the retry, since they are gone.
        if found is None or not store.remember_focus(candidate_id, found, read_from_record(candidate), started=started):
            failed += 1
            found = None
        else:
            decided += 1
        if on_result is not None:
            on_result(candidate.display_name, found)
    return decided, failed


def review(store: Store, finish: Reviewer) -> int:
    """Write the reviewer's paragraph and questions for stored candidates that lack them.

    For records ingested before those existed. Nothing is recomputed: extraction is not repeated,
    and neither is scoring -- only `cv` is replaced, so years, scores, `scored_as_of` and the
    date the index was written against all stay as they were. Rescoring here would leave the
    candidates this pass happened to touch measured against a different day and different weights
    from the rest of the store.

    Uses the PDF the store kept, or the file the record was ingested from when that is still
    readable. A candidate whose document is gone is skipped, so the pass is worth running again
    once a missing original is uploaded.
    """
    written = 0
    for candidate in store.iter_candidates():
        if candidate.cv.analysis and candidate.cv.interview_questions:
            continue
        source = store.original(candidate.id) or Path(candidate.source_path)
        if not source.is_file():
            continue
        try:
            # As of the date this record was scored, so the position the questions are written for
            # is the one its tag already claims.
            reviewed_cv = finish(candidate.cv, read_pdf(source), today=candidate.scored_as_of)
        except (PdfError, OSError) as exc:
            logger.warning("could not review %s: %s", candidate.display_name, exc)
            continue
        if reviewed_cv == candidate.cv:
            continue
        store.upsert(candidate.model_copy(update={"cv": reviewed_cv}))
        written += 1
    return written


def rescore(store: Store, scorer: Scorer | None = None) -> int:
    """Re-run ranking lookup and scoring over stored candidates.

    Use after editing the ranking table or the scoring weights: extraction is the expensive
    half, and it is already saved. The rebuild itself lives on the store, which also runs it
    unprompted when it finds rows scored by an older build.
    """
    return store.rescore(scorer or Scorer())


#: How a turn that produced no answer reads in the transcript. One wording, because a reviewer
#: comparing two failed turns should not be working out whether the difference means anything.
FAILED = "The agent could not answer: {}"
#: What a turn leaves in the transcript when its answer was dropped because a record was removed
#: while it was written (`cvscan.store.generation`).
DISCARDED = (
    "This answer was not kept: a candidate's record was removed while it was being written, and it may "
    "have used what was removed. Ask again."
)


#: What an empty answer means, by how the turn ended. A turn that ran out of room and a turn that
#: broke both leave the transcript with nothing to show, and "the agent returned nothing" left a
#: reviewer with no idea whether to ask again, ask smaller, or check the configuration.
#:
#: Grouped by what a reviewer should do about it rather than by the word a provider chose: the route
#: is any OpenAI-compatible endpoint, and running out of room is variously "max-tokens", "length" or
#: "max_tokens" depending on who is answering.
NOTHING_CAME_BACK: tuple[tuple[frozenset[str], str], ...] = (
    (
        frozenset({"max-tokens", "max-token", "length", "max-length", "token-limit", "context-length"}),
        "(no answer: the turn filled the model's context before it finished. Ask about fewer "
        "candidates, or a narrower question.)",
    ),
    (
        frozenset({"error", "failed", "failure", "aborted", "cancelled", "canceled"}),
        "(no answer: the model or one of its tools failed part-way through the turn.)",
    ),
    (
        frozenset({"refusal", "refused", "content-filter", "content-filtered", "safety"}),
        "(no answer: the model declined to answer that.)",
    ),
)


def nothing_came_back(finish_reason: str | None) -> str:
    """Why the transcript has nothing to show, in terms a reviewer can act on."""
    reason = (finish_reason or "").strip().lower().replace("_", "-")
    for names, explanation in NOTHING_CAME_BACK:
        if reason in names:
            return explanation
    # An unfamiliar reason still beats a shrug: it is the one word that says what to look into.
    return f"(the agent returned nothing; the turn ended as {reason}.)" if reason else "(the agent returned nothing.)"


def _record_failure(store: Store, session_id: str, question: str, exc: Exception, token: str) -> None:
    """Keep the question and what happened to it, for a turn that never reached the agent."""
    logger.warning("chat turn failed in %s: %s", session_id, exc)
    if store.add_chat_message(session_id, "user", question, claim=token) is None:
        return  # the conversation is somebody else's now; this exchange is not part of it
    store.add_chat_message(session_id, "assistant", FAILED.format(exc), claim=token)


def answer(
    store: Store,
    session_id: str,
    question: str,
    *,
    settings: ChatSettings | None = None,
    agent: Agent | None = None,
    watch: Watch | None = None,
    holding: str | None = None,
) -> Answer:
    """Put one question to the chat agent about a conversation's candidates, and record both turns.

    The workspace is rewritten first, so the agent reads the records as they stand now rather than
    as they stood when the conversation opened -- a rescore between two questions must not leave
    the second one answering from stale scores.

    `agent` is for a caller holding a runtime open across questions, which is what the UI does; on
    its own this starts one for the question and closes it afterwards. `watch` is told what the
    agent is doing while it does it, for a surface that shows the turn as it happens. Both turns are stored even
    when the answer comes back empty or failed: a reviewer needs to see what they asked and what
    happened, and an unrecorded question looks like one nobody asked.

    One turn at a time per conversation, enforced in the store so it holds across the four surfaces
    and their four processes. A turn is not one write -- it reads the transcript, writes the
    question, spends a minute with the agent, then writes the answer and moves the pointer at the
    harness's thread -- so two at once leave a transcript holding both branches and a pointer
    following one of them, and the next question continues a conversation that never happened.
    `ChatBusy` rather than a wait: the caller is a person who can ask again.
    """
    settings = settings or ChatSettings.from_env()
    # Looked for before anything is claimed, so a mistyped id is a plain "no such conversation"
    # rather than a claim taken on nothing. It is read again below, once the turn holds it.
    if store.chat_session(session_id, with_messages=False) is None:
        raise ChatGone(f"No conversation {session_id!r}.")
    # `holding` is a claim the caller has already taken -- `claim_conversation`, for a surface that
    # has to know it has the turn before it starts answering. Adopted here: renewed while this runs
    # and released when it ends, so ownership is in one place however it was acquired.
    token = holding or _claim(store, session_id)
    with _holding(store, session_id, token):
        # Read again now the conversation is held, not as it was a moment before: between the two,
        # another surface can have deleted it -- or deleted it and opened a new one under the same
        # name -- and the turn belongs to whatever is actually there once nobody else can change it.
        session = store.chat_session(session_id, with_messages=False)
        if session is None:
            raise ChatGone(f"No conversation {session_id!r}.")
        return _answered(store, session, question, settings=settings, agent=agent, watch=watch, token=token)


#: How often a running turn says it is still running, and how long a silent claim survives. The
#: gap between them is what a turn may be paused by -- a stopped container, a long GC -- before the
#: conversation is handed to somebody else. Not `timeout_seconds`: that bounds one *request* to the
#: model, and a turn that greps a corpus and fetches two pages makes many of them.
CLAIM_REFRESH_SECONDS = 20.0
CLAIM_STALE_SECONDS = 90.0
#: What a caller is told when somebody else has the conversation. One sentence, because it reaches
#: a person: the CLI prints it, the UI shows it, the API sends it as the body of a 409.
BUSY = "That conversation is already answering a question. Wait for it to finish."
#: And what they are told when a turn is finished but the conversation moved on without it.
TAKEN_OVER = (
    "This turn lost its place in the conversation -- it was quiet for long enough that another "
    "question took over, and its answer would have landed in the middle of that one. Ask again."
)


def claim_conversation(store: Store, session_id: str) -> str:
    """Take a conversation's claim and return the token, or say why not.

    For a surface that has to know it has the turn *before* it starts answering -- the API, which
    cannot go back and change a 200 into a 409 once bytes are on the wire. Hand the token to
    `answer(holding=...)`, which renews it while the turn runs and gives it back at the end.
    """
    return _claim(store, session_id)


def _claim(store: Store, session_id: str) -> str:
    """`ChatBusy` when somebody else is answering, `ChatUnavailable` when there is nothing to
    answer: a conversation deleted between being looked up and being claimed has not refused the
    turn, it has stopped existing, and the two are different things to be told."""
    token = store.claim_chat(session_id, stale_after=CLAIM_STALE_SECONDS)
    if token is not None:
        return token
    if store.chat_session(session_id, with_messages=False) is None:
        raise ChatGone(f"No conversation {session_id!r}.")
    raise ChatBusy(BUSY)


@contextmanager
def _holding(store: Store, session_id: str, token: str) -> Iterator[None]:
    """Hold a conversation's claim for as long as this turn runs, and give it back afterwards.

    The renewal is what lets the claim expire quickly without cutting a long turn short: a turn that
    is running says so every twenty seconds, so ninety seconds of silence means the process holding
    it is gone rather than busy. Released by token, so a turn that did lose its claim cannot free
    the turn that took it.
    """
    finished = threading.Event()

    def keep() -> None:
        while not finished.wait(CLAIM_REFRESH_SECONDS):
            if not store.renew_chat(session_id, token):
                logger.warning("the claim on conversation %s expired and is now somebody else's", session_id)
                return

    try:
        threading.Thread(target=keep, name=f"cvscan-claim-{session_id}", daemon=True).start()
        yield
    finally:
        # Inside the `try`, so a machine too short of threads to start the keeper gives the
        # conversation straight back rather than leaving it claimed by a turn that never ran.
        finished.set()
        store.release_chat(session_id, token)


def _answered(
    store: Store,
    session: ChatSession,
    question: str,
    *,
    settings: ChatSettings,
    agent: Agent | None,
    watch: Watch | None,
    token: str,
) -> Answer:
    """One turn, with the conversation already claimed. Split out so the claim is released on every
    path out of it, including the ones that raise.

    Every write carries the claim, so a turn that lost it -- paused past the silence window, or
    caught by an upgrade -- writes nothing rather than appending its answer into the middle of the
    conversation somebody else has since had. That is the interleaving the claim exists to stop, and
    holding the claim at the start is not the same as still holding it at the end."""
    session_id = session.id
    # Before anything about the candidates is read: an answer written after a removal may carry the
    # removed person's data, so it is not kept (`cvscan.store.generation`).
    started = store.removal_generation()
    candidates = [candidate for candidate in (store.get(cid) for cid in session.candidate_ids) if candidate]
    workspace = write_workspace(store.chat_workspace(session_id), candidates)

    own = agent is None
    try:
        runtime = agent or HarnessAgent(settings, workspace, store.chat_harness_sessions(session_id), db=store.path)
    except ChatUnavailable as exc:
        # A runtime that cannot even be built -- no endpoint configured, the SDK not installed --
        # fails before anything is stored, and this method promises the exchange is kept either way.
        _record_failure(store, session_id, question, exc, token)
        raise
    # A runtime can only continue a session it started, and only while it is still about the same
    # candidates: it holds the records it has read in its own context, so one deleted or rescored
    # between two questions would otherwise keep being answered from memory. Reopening a
    # conversation in a new process is the same case, and the history cvscan kept goes back in with
    # the question instead -- see `recap`.
    continuing = runtime.knows(session.harness_session_id) and runtime.about == fingerprint(candidates)
    history = ""
    if not continuing and (whole := store.chat_session(session_id)) is not None:
        # Read before the question is stored, or the recap would end with the question the agent is
        # about to be asked and it would arrive twice.
        history = recap((message.role, message.text) for message in whole.messages)
    if store.add_chat_message(session_id, "user", question, claim=token) is None:
        _forget_if_gone(store, session_id)
        raise ChatBusy(TAKEN_OVER)
    # Named after the question, once that question is on file: a conversation opened by a caller
    # that had no question yet -- which over HTTP is all of them -- takes the name of the one that
    # is actually asked of it, never of one that was refused or that lost its place.
    # `title_for` falls back to the generic name for a question with no words in it, and storing
    # that would be storing "nobody has named this" -- which is what the conversation already says.
    if session.title == UNTITLED and (named := title_for(question)) != UNTITLED:
        store.rename_chat(session_id, named)
    try:
        reply = runtime.ask(
            f"{history}\n\n{question}" if history else question,
            # Not continuing means a fresh agent session, even on a runtime that still holds the old
            # one: it holds what was read before, which is the reason not to continue.
            harness_session_id=session.harness_session_id if continuing else None,
            watch=watch,
        )
    except Exception as exc:
        # Deliberately broad: a runtime that dies, a route that 400s, a timeout. The conversation
        # keeps the failure as the answer to that question rather than losing the exchange.
        logger.warning("chat turn failed in %s: %s", session_id, exc)
        store.add_chat_message(session_id, "assistant", FAILED.format(exc), claim=token)
        raise
    finally:
        if own:
            runtime.close()
    try:
        kept = store.add_chat_message(
            session_id,
            "assistant",
            reply.text or nothing_came_back(reply.finish_reason),
            steps=[str(step) for step in reply.steps],
            harness_session_id=reply.harness_session_id,
            claim=token,
            started=started,
        )
    except StaleWork as exc:
        # A record was removed while the agent answered. The answer, and the agent's own log of
        # this conversation (which holds what it read), go; the transcript says why, and the next
        # question starts the agent afresh from the transcript cvscan kept.
        store.forget_chat_files(session_id)
        # A warm runtime (one the caller keeps between turns) read the removed person this turn: it
        # must not be continued from, whatever it last answered about.
        runtime.about = ""
        store.add_chat_message(session_id, "assistant", DISCARDED, claim=token)
        raise ChatUnavailable(str(exc)) from exc
    if kept is None:
        # The answer is thrown away rather than written into somebody else's conversation. It cost
        # a turn, and that is the cheaper of the two losses: the other is a transcript nobody can
        # trust and a harness pointer following a branch that was never asked for.
        logger.warning("a turn on %s finished after losing its claim; its answer was dropped", session_id)
        _forget_if_gone(store, session_id)
        raise ChatBusy(TAKEN_OVER)
    # What this runtime has now read, for the next question to compare against -- only once the
    # answer is kept, so a discarded turn leaves a warm runtime nothing to continue from.
    runtime.about = fingerprint(candidates)
    return reply


def _forget_if_gone(store: Store, session_id: str) -> None:
    """A turn that found its conversation deleted under it (an erasure, a delete) wrote the
    workspace and the harness log after the deletion removed them: they go too, now."""
    if store.chat_session(session_id) is None:
        store.forget_chat_files(session_id)


def similar_to(
    store: Store,
    candidate: Candidate,
    *,
    limit: int = 8,
    embed: Vectorise | None = None,
    compute: bool = True,
    on_progress: Callable[[int, int], None] | None = None,
    exclude: frozenset[str] = frozenset(),
) -> Similar:
    """The candidates most like this one, embedding whatever still needs it first.

    Reads the whole store rather than a page: "who else is like this" is a question about the corpus,
    and a neighbour that happens to be on page three is the same neighbour. Vectors are computed only
    for records that have none or whose profile has changed, so the first call pays for the corpus
    and every later one pays for the difference.

    `compute` False ranks on the vectors already stored and reports the rest as `pending`, for a
    caller that must not have side effects. The ranking still answers -- shared skills and the shape
    of the career carry it -- but the part only a vector can see is missing for those records.

    `exclude`: candidates the asker may not see (`cvscan.workflow.narrowing`), never offered as matches.
    """
    embedded = embed_corpus(store, embed=embed, compute=compute, on_progress=on_progress)
    held = {one.candidate_id: one.values for one in embedded.vectors.values() if one.model == embedded.model}
    pool = [one for one in embedded.candidates if one.id not in exclude] if exclude else embedded.candidates
    return Similar(rank(candidate, pool, held, limit=limit), embedded.pending)


@dataclass(frozen=True, slots=True)
class Similar:
    """The candidates like one candidate, and what the store still owes before that is the whole answer."""

    matches: list[Match]
    #: Candidates with no usable vector yet. Non-zero only when the caller asked not to compute
    #: any: the ranking still answers from skills and the shape of the career, but the part a
    #: keyword search cannot do is missing for those records, and a surface should say so.
    pending: int = 0


@dataclass(frozen=True, slots=True)
class Embedded:
    """What one embedding pass left the store holding."""

    #: Every candidate in the store, read once so a caller that ranks does not read them again.
    candidates: list[Candidate]
    #: Every stored vector afterwards, this pass's included. Keyed by candidate id.
    vectors: dict[str, Vector]
    #: The model they were computed by. Vectors from another model are in here too and are not
    #: comparable with these, so a caller filters on it rather than assuming one model per store.
    model: str
    #: How many were computed this time. Zero means the corpus was already current.
    computed: int
    #: How many still owe one. Always zero after a pass that computed; what is outstanding after
    #: one that was asked not to.
    pending: int = 0


def embed_corpus(
    store: Store,
    *,
    embed: Vectorise | None = None,
    compute: bool = True,
    on_progress: Callable[[int, int], None] | None = None,
) -> Embedded:
    """Bring every candidate's vector up to date, and return what the store now holds.

    Separate from `similar_to` because warming a corpus and searching it are two things a surface
    asks for at different moments -- the API offers the first as its own endpoint so an operator can
    pay for a fresh corpus once, deliberately, rather than making whoever searches first pay for it.

    `compute` False computes nothing and only counts what is outstanding, for a caller that must not
    have side effects -- a GET, which is not allowed to spend money or write to the store however
    convenient that would be.
    """
    # Taken before the corpus is read: a removal after this voids the vectors (`remember_vectors`).
    started = store.removal_generation()
    everyone = list(store.iter_candidates())
    vectorise = embed or Embedder.from_env()
    model = getattr(vectorise, "model", "")
    endpoint = getattr(vectorise, "endpoint", "")
    stored = store.vectors()
    if not compute:
        owed = needs_embedding(everyone, stored, model=model, endpoint=endpoint)
        # What is owed is also *withheld*. A vector whose record has changed under it is not merely
        # out of date, it describes a person the record no longer describes -- ranking with it while
        # reporting that candidate as `pending` would answer confidently from a profile that has
        # been rewritten, which is worse than answering without a vector at all.
        stale = {candidate.id for candidate, _, _ in owed}
        current = {one: vector for one, vector in stored.items() if one not in stale}
        _still_current(store, started)
        return Embedded(candidates=everyone, vectors=current, model=model, computed=0, pending=len(owed))
    fresh = vectors_for(everyone, stored, vectorise, model=model, endpoint=endpoint, on_progress=on_progress)
    if fresh and not store.remember_vectors(fresh, started=started):
        # Something was removed while the vectors were computed: none are kept, and nor is the corpus
        # read before it -- it may hold the person removed. The caller is told to run it again.
        raise StaleWork()
    if fresh:
        stored |= {one.candidate_id: one for one in fresh}
    # Every way out, cached or not: the corpus read at the start must not be handed back if someone
    # in it has been removed since.
    _still_current(store, started)
    return Embedded(candidates=everyone, vectors=stored, model=model, computed=len(fresh))


def _still_current(store: Store, started: int) -> None:
    if store.removal_generation() != started:
        raise StaleWork()


@dataclass(frozen=True, slots=True)
class LookupTally:
    """What a pass of h-index lookups found, for the caller that has to report it."""

    looked_up: int = 0
    #: A CV with no ORCID written on it anywhere. The common case, and not a failure.
    no_orcid: int = 0
    #: No record was applied: an ORCID no register knows, one belonging to somebody else, or a
    #: candidate deleted before it could be written.
    not_found: int = 0
    #: Why the pass stopped early, when it did. A register that cannot be reached says nothing about
    #: any candidate, so the rest are not asked about and none of them is counted as not found --
    #: which would read as three hundred people with no publications.
    unreachable: str = ""
    #: Found, but not kept: a record was removed while the lookup ran (`cvscan.store.generation`).
    #: Not a fact about the candidate -- running the pass again looks them up again.
    discarded: int = 0

    def __add__(self, other: LookupTally) -> LookupTally:
        return LookupTally(
            self.looked_up + other.looked_up,
            self.no_orcid + other.no_orcid,
            self.not_found + other.not_found,
            other.unreachable or self.unreachable,
            self.discarded + other.discarded,
        )


def lookup_indexes(
    store: Store,
    lookup: Callable[[str, str | None], ScholarRecord | None],
    *,
    only_missing: bool = True,
    on_result: Callable[[Candidate, ScholarRecord | None], None] | None = None,
) -> LookupTally:
    """Look up the h-index of every stored candidate whose Featured label still hangs on one.

    The other half of the rule the Featured label applies on the research ladder: ingest asks about
    a CV as it lands, and this asks about the ones already in the store -- after a rule change that
    made the index decide the label, or as registers catch up with papers a CV predates. Which
    candidates are worth asking about is `scoring.needs_an_index`, so the two passes agree.

    `only_missing` False asks about every candidate on the research ladder, including those whose
    own figure already clears their bar, which is how a corpus is re-checked from scratch.
    """
    tally = LookupTally()
    for stored in list(store.iter_candidates()):
        # Judged as this build reads them, not as an older one wrote them: a stored row can be
        # carrying a publication record that is not this candidate's, and skipping them because that
        # record clears their bar would leave exactly the wrong h-index in place.
        candidate = store.rescored(stored)
        if h_index_bar(candidate.fits_roles) is None or (only_missing and not needs_an_index(candidate)):
            continue
        if not orcids_in(candidate.identifying_text):
            tally += LookupTally(no_orcid=1)
            continue
        # Remembering it rebuilds the candidate, so the label and the filters agree with what was
        # just learned. A candidate deleted meanwhile is nobody's success, and the caller is told
        # about the record that was *applied* rather than the one that came back, so a report and a
        # tally cannot say different things about the same candidate.
        # Taken, and the record read again, before the lookup: the list above was read at the start of
        # a pass that can run for minutes, and the lookup must start from the record as it is now.
        started = store.removal_generation()
        current = store.get(candidate.id)
        if current is None:
            continue
        candidate = store.rescored(current)
        try:
            record = lookup(candidate.identifying_text, candidate.cv.full_name)
        except ScholarUnavailable as exc:
            # Stopped, not skipped. Asking the next three hundred candidates would produce three
            # hundred more of the same failure, and a tally that counted them as "not found" would
            # be a report that nobody in the corpus has published anything.
            logger.warning("stopping the h-index pass: %s", exc)
            return tally + LookupTally(unreachable=str(exc))
        applied = store.remember_scholar(candidate.id, record, started=started) if record is not None else None
        if applied:
            tally += LookupTally(looked_up=1)
        elif record is not None and store.removal_generation() != started:
            tally += LookupTally(discarded=1)
        else:
            tally += LookupTally(not_found=1)
        if on_result:
            # The rebuilt candidate, so a caller reporting what happened reports the row that is
            # now in the store rather than the one it read a moment ago.
            on_result(applied or candidate, record if applied else None)
    return tally
