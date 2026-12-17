"""PDF reading: content hash, page count, and the text layer if the PDF has one."""

from __future__ import annotations

import base64
import hashlib
import logging
import os
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field, replace
from io import BytesIO
from pathlib import Path
from stat import S_ISREG
from tempfile import SpooledTemporaryFile
from typing import IO

from pypdf import PdfReader

from .hidden import HiddenText, Visibility, page_pictures, unmarkable, visibility, visible_only
from .integrity import Invisible, normalised

logger = logging.getLogger(__name__)

#: Suffix of the extraction cache written beside a PDF. It lives here because the walk that
#: discovers CVs has to recognise cvscan's own bookkeeping: counting sidecars as ignored
#: documents would report "8 non-PDF files" for a folder holding nothing but CVs and their
#: cached extractions.
SIDECAR_SUFFIX = ".cv.json"

#: Below this average of non-whitespace characters per page we treat the PDF as scanned
#: and hand the file itself to the extractor instead of its (empty) text layer.
MIN_CHARS_PER_PAGE = 120


class PdfError(RuntimeError):
    """The file could not be read as a PDF."""


@dataclass(frozen=True, slots=True)
class PdfDocument:
    path: Path
    sha256: str
    page_count: int
    #: The text layer, with hidden text marked as such (`cvscan.hidden.MARK`) and invisible characters
    #: inside words removed (`cvscan.integrity`). For a PDF with neither -- nearly all of them --
    #: exactly what the text layer holds.
    text: str
    #: What is marked in `text` because nobody reading the page could see it, and worth a flag.
    hidden: tuple[HiddenText, ...] = ()
    #: What is marked in `text` only because a clipping path cuts it off: not flagged on its own.
    clipped: tuple[HiddenText, ...] = ()
    #: What was removed from `text` because it was invisible and splitting words.
    invisible: Invisible = field(default_factory=Invisible)
    #: Pictures of the PDF's pages, when it is scanned and hides text: what it is sent to the model as.
    without_hidden: bytes | None = None
    #: Hidden text was marked in `text`. A scanned CV with some is never sent as the file itself.
    marked: bool = False
    #: Which pages could not be checked for hidden text, and why, if any could not: too many pages,
    #: too much work on one, or a file the renderer cannot open. Those pages are read as they stand,
    #: and the candidate carries a note saying so (`IntegrityKind.not_checked`).
    unchecked: str = ""

    @property
    def has_text_layer(self) -> bool:
        if self.page_count == 0:
            return False
        # Counted on what a reader can see: hidden text does not make a scan into a text layer.
        dense = len("".join(visible_only(self.text).split()))
        return dense / self.page_count >= MIN_CHARS_PER_PAGE

    def as_base64(self) -> str:
        """The PDF, base64 encoded for an API `document` block -- as pictures of its pages, if it hides text."""
        if self.marked and self.without_hidden is None:
            # The file's text layer holds text no reader can see, and the model would read it unmarked.
            raise PdfError(f"{self.path.name}: hides text, and could not be copied without it")
        data = self.without_hidden if self.without_hidden is not None else self.path.read_bytes()
        return base64.standard_b64encode(data).decode("ascii")


#: A verified copy is held in memory up to this size and spooled to disk beyond it, so serving a
#: document is bounded whatever a stored path has come to name.
SPOOL_TO_DISK = 8 * 1024 * 1024


def text_of(data: bytes, limit: int) -> str:
    """The text of a PDF held in memory, capped.

    For a paper fetched from the web rather than a CV read off disk: no page count, no scan
    detection, no sidecar -- just the words, so a model can be told what a paper it has no abstract
    for actually says. A file that will not parse is no text rather than an error, because the
    caller is enriching a description that already stands without it.
    """
    try:
        reader = PdfReader(BytesIO(data), strict=False)
        words = []
        for page in reader.pages:
            words.append(page.extract_text() or "")
            if sum(len(one) for one in words) >= limit:
                break
    except Exception as exc:  # pypdf raises a wide variety on a malformed file
        logger.info("could not read a fetched PDF: %s", exc)
        return ""
    return " ".join(" ".join(words).split())[:limit]


def read_pdf(path: str | Path) -> PdfDocument:
    path = Path(path)
    data = path.read_bytes()
    try:
        # Parse the bytes already in hand rather than reading the file a second time.
        reader = PdfReader(BytesIO(data))
        pages = [unmarkable(page.extract_text() or "") for page in reader.pages]
    except Exception as exc:  # pypdf raises a wide range of parse errors
        raise PdfError(f"{path}: {exc}") from exc
    seen = _visible(path, data, pages)
    text, invisible = normalised("\n".join(seen.pages if seen else pages).strip())
    doc = PdfDocument(
        path=path,
        sha256=hashlib.sha256(data).hexdigest(),
        page_count=len(pages),
        text=text,
        hidden=tuple(seen.hidden) if seen else (),
        clipped=tuple(seen.clipped) if seen else (),
        invisible=invisible,
        marked=bool(seen and seen.marked),
        unchecked=seen.unchecked if seen else "",
    )
    if not doc.marked or doc.has_text_layer:
        return doc
    try:
        return replace(doc, without_hidden=page_pictures(data))
    except Exception as exc:  # `as_base64` refuses to send the original instead
        logger.warning("%s: could not render the pages of a scan that hides text: %s", path.name, exc)
        return doc


def _visible(path: Path, data: bytes, pages: list[str]) -> Visibility | None:
    """What a reader of this PDF cannot see, or None if every page was checked and hides nothing.

    A PDF the renderer cannot open is read as it always was, labelled unchecked: the text layer is
    still the best account of the CV there is, and refusing the CV over a malformed file would lose a
    real candidate -- but nor is it passed as checked.
    """
    try:
        return visibility(data, pages)
    except Exception as exc:  # pypdf, and a hostile file, can fail in more ways than are worth naming
        logger.warning("%s: could not check for hidden text: %s", path.name, exc)
        return Visibility(pages=list(pages), hidden=[], unchecked="the renderer could not open it", marked=False)


@dataclass(frozen=True, slots=True)
class Discovery:
    """What a recursive walk found, and how much of it was not a PDF.

    The count matters when the answer is "nothing": a folder of .docx CVs and an empty folder
    look identical from the PDF list alone, and only one of them is the user's mistake.
    """

    pdfs: tuple[Path, ...]
    ignored: int
    #: Folders the walk could not read -- a permission-denied directory, a broken mount. Counted
    #: because the alternative is silence: `rglob` skips what it cannot open, so a subtree of CVs
    #: nobody can read looks exactly like a subtree that was never there.
    unreadable: int = 0

    def __len__(self) -> int:
        return len(self.pdfs)


def is_pdf(path: Path) -> bool:
    """Whether this path is a PDF worth opening, by name alone.

    AppleDouble sidecars (`._resume.pdf`) travel inside zipped folders of applications and carry
    a .pdf suffix without being PDFs, so they are excluded here rather than failing to parse later.
    """
    return path.suffix.lower() == ".pdf" and not path.name.startswith("._")


def verified_copy(path: Path, *, digest: str, most: int, spool: int = SPOOL_TO_DISK) -> IO[bytes] | None:
    """A copy of `path` taken in the same pass that hashed it, or None if it is not `digest`.

    An open handle alone would not do. It survives the path being replaced, but not the file being
    truncated and rewritten underneath it, and then the bytes that were checked and the bytes that
    are sent are two different documents -- served under one name. So the copy is taken while the
    hash is computed, and what the caller reads is that copy.

    Bounded twice over: spooled to disk past `spool` so a large file is never fully resident, and
    abandoned if it grows past `most` while being read, which a file being appended to would
    otherwise do after passing any check made before the read began.

    The caller closes what comes back.
    """
    # Deliberately outlives the block below: it is what the caller reads and closes. Named out here
    # so a read that fails halfway still has something to close -- a flaky mount that raises mid-copy
    # would otherwise leak a spool file per attempt until the process ran out of descriptors.
    copy: IO[bytes] | None = None
    try:
        with path.open("rb") as source:
            copy = SpooledTemporaryFile(max_size=spool)  # noqa: SIM115
            hashing = hashlib.sha256()
            read = 0
            while block := source.read(1 << 20):
                read += len(block)
                if read > most:
                    logger.warning("%s grew past %d bytes while being read", path, most)
                    break
                hashing.update(block)
                copy.write(block)
    except OSError as exc:
        logger.warning("could not read %s to check it is %s: %s", path, digest, exc)
        if copy is not None:
            copy.close()
        return None
    if hashing.hexdigest() == digest:
        copy.seek(0)
        return copy
    copy.close()
    return None


def document_at(source_path: str, size: int) -> Path | None:
    """The file a supplied document was attached from, if something of that size is still there.

    Deliberately cheap: a `stat`, no read. Listing a candidate's documents asks this question once
    per row, and a listing that reads every file it names turns a folder of scanned certificates
    into a slow request -- or, with one large file, a dead process. What the bytes actually are is
    settled by `open_document` at the moment they are served, which is the only moment it matters.

    A supplied document must be a plain file with exactly one name, and that name is the one inside
    the application folder. A symlink is refused because following one would let a link planted in
    a corpus serve any file this process can read under a candidate's name. A second hard link is
    refused for the same reason and is the same attack without the tell -- a hard link is a real
    directory entry, so nothing about the path says its inode is also reachable from somewhere
    else. The cost is that a corpus deduplicated with hard links attaches nothing, which is why the
    count is reported rather than passed over.
    """
    kept = Path(source_path)
    try:
        if kept.is_symlink():
            return None
        stat = kept.stat()
        if not S_ISREG(stat.st_mode) or stat.st_nlink != 1 or stat.st_size != size:
            return None
    except OSError:
        return None
    return kept


def open_document(digest: str, source_path: str, size: int) -> IO[bytes] | None:
    """One supplied document, verified and ready to read from its start, or None if it is not it.

    A file replaced since it was attached is a different document, and serving it under the
    attached one's name would show a reviewer something nobody sent -- which on a hiring record is
    worse than showing them nothing. `size` bounds the read: the record already vouches for that
    length, so a path that has come to name something enormous costs a stat, not a copy.

    The caller closes what comes back.
    """
    kept = document_at(source_path, size)
    return None if kept is None else verified_copy(kept, digest=digest, most=size)


def document_bytes(digest: str, source_path: str, size: int) -> bytes | None:
    """A verified supplied document read into memory, for the callers that need the bytes.

    Bounded by the size the record already vouches for: `open_document` has confirmed both the
    length and the hash before a byte is returned here.
    """
    handle = open_document(digest, source_path, size)
    if handle is None:
        return None
    with handle:
        return handle.read()


def content_hash(path: Path) -> str:
    """SHA-256 of the file, read in chunks so a large PDF is never fully resident.

    A candidate's id *is* this number, which is what lets any surface check that a file on disk is
    the document a record was extracted from rather than whatever now sits at the same path.
    """
    with path.open("rb") as handle:
        return digest_of(handle)


def digest_of(handle: IO[bytes]) -> str:
    """SHA-256 of what an already-open file holds, from wherever it is positioned.

    Taking it from the handle rather than from the path is what lets a caller hash the very bytes it
    is about to serve: a file replaced at that path afterwards is a different inode, and this one
    still refers to the bytes that were checked.
    """
    digest = hashlib.sha256()
    for block in iter(lambda: handle.read(1 << 20), b""):
        digest.update(block)
    return digest.hexdigest()


def discover(paths: Sequence[str | Path]) -> Discovery:
    """Expand a mix of files and directories into a sorted, de-duplicated PDF list.

    Directories are walked recursively; everything that is not a PDF is counted and ignored, and
    a folder that cannot be read is counted too rather than passed over in silence. One bad
    subtree never stops the walk: the CVs that *can* be read are the point of the scan.
    """
    found: set[Path] = set()
    ignored: set[Path] = set()
    unreadable: set[Path] = set()
    for raw in paths:
        path = Path(raw)
        for candidate in _walk(path, unreadable) if path.is_dir() else (path,):
            if candidate.name.endswith(SIDECAR_SUFFIX):
                continue
            (found if is_pdf(candidate) else ignored).add(candidate)
    return Discovery(pdfs=tuple(sorted(found)), ignored=len(ignored), unreadable=len(unreadable))


def _walk(root: Path, unreadable: set[Path]) -> Iterator[Path]:
    """Every file under `root`, recording the directories that could not be read.

    `os.walk` rather than `Path.rglob`: rglob quietly skips a directory it cannot open, and on a
    mounted share of applications the difference between "no CVs here" and "I was not allowed to
    look" is the difference between a finished shortlist and a lost candidate.
    """
    for directory, _, files in os.walk(root, onerror=lambda error: unreadable.add(Path(error.filename))):
        for name in files:
            yield Path(directory) / name


def find_pdfs(paths: list[str | Path]) -> list[Path]:
    """The PDFs under `paths`, sorted and de-duplicated. See `discover` for what was ignored."""
    return list(discover(paths).pdfs)
