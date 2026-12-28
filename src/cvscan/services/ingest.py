"""Ingesting files that arrived over the wire -- an API upload."""

from __future__ import annotations

import tempfile
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from pathlib import Path

from ..accounts import Actor
from ..extract import Extractor, without_sidecars
from ..models import UPLOAD_SOURCE_PREFIX, basename
from ..pipeline import IngestResult, ingest
from ..scoring import Scorer
from ..store import Store
from ..workflow.units import RecordHow
from .settings import scholar_lookup


@dataclass(frozen=True, slots=True)
class Upload:
    """One uploaded file: the name it was sent under, and how to write its bytes to a path.

    A writer rather than the bytes, so an interface can stream a large upload to disk and refuse it
    past a size limit without holding it in memory first.
    """

    name: str
    save: Callable[[Path], object]

    @classmethod
    def of_bytes(cls, name: str, data: bytes | memoryview) -> Upload:
        return cls(name, lambda target: target.write_bytes(data))


def ingest_uploads(
    store: Store,
    uploads: Sequence[Upload],
    *,
    extractor: Extractor,
    force: bool = False,
    untouchable: frozenset[str] = frozenset(),
    on_result: Callable[[IngestResult], None] | None = None,
    unit: str = "",
) -> list[IngestResult]:
    """Write each upload to a scratch directory, ingest the batch, and remove the directory.

    - One folder per upload: two files can arrive under one name, and writing both to
      `scratch/<name>` would keep only the second and report it twice.
    - Each is recorded as `upload:<name>` rather than a bare filename, which would be
      indistinguishable from a relative path the CLI ingested -- and never as the scratch path,
      which is gone a moment later.
    - The originals are kept (`keep_originals`), because the scratch copy will not survive, and a
      cover letter or reference sent with a CV is kept with it (`attach_others`), as for a folder.
      Two CVs in one batch are ambiguous, exactly as two in one directory are, and their documents
      are reported rather than guessed at.
    - Sidecars are neither read nor written: the scratch directory has none, and one written there
      would be deleted with it.

    The results' paths point into the removed directory; only their names are meant for a report.
    An exception from an `Upload.save` propagates, and the directory is still removed.
    """
    with tempfile.TemporaryDirectory(prefix="cvscan-upload-") as scratch:
        sources: dict[Path, str] = {}
        for index, upload in enumerate(uploads):
            target = Path(scratch) / str(index) / basename(upload.name or "upload.pdf")
            target.parent.mkdir()
            upload.save(target)
            sources[target] = f"{UPLOAD_SOURCE_PREFIX}{target.name}"
        return ingest(
            list(sources),
            store=store,
            extractor=without_sidecars(extractor),
            scorer=Scorer(),
            force=force,
            untouchable=untouchable,
            sources=sources,
            keep_originals=True,
            attach_others=True,
            lookup_scholar=scholar_lookup(),
            on_result=on_result,
            unit=unit,
            # An upload is staff sending a CV on purpose: a new application, even from someone erased.
            read_erased=True,
        )


def file_under(
    store: Store,
    results: Sequence[IngestResult],
    unit: str,
    how: RecordHow,
    *,
    actor: Actor,
    skip: Collection[str] = (),
) -> int:
    """Give `unit` a record of every candidate these results stored or found already stored --
    a re-sent CV is the unit's application too -- and return how many records are new. Nothing
    for install-wide ingest (''), which files under no unit.

    All or none: when the unit was archived while the CVs were being read, nothing is filed and
    `UnitRefused` says so. The CVs stay read, in no unit, for an admin to file.

    `skip`: candidates a case hides from whoever sent them, as narrowing stands after the CVs were
    read -- a new CV of someone already hidden is hidden too, and is not filed for their unit."""
    if not unit:
        return 0
    stored = (result.candidate.id for result in results if result.candidate is not None)
    ids = [candidate_id for candidate_id in stored if candidate_id not in skip]
    return store.add_records(ids, unit, how, actor=actor)
