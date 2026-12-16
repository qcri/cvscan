"""Everything a candidate sent that is not their CV, kept without being read.

Two rules carry the whole feature. The folder is the only association cvscan will make, because a
filename is not evidence of whose document it is -- and nothing here is parsed, so a cover letter
stays a thing the reviewer reads rather than a thing the machine forms an opinion about.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from cvscan.models import SuppliedDocument
from cvscan.pdf import content_hash, document_at, document_bytes, open_document
from cvscan.pipeline import attach_documents
from cvscan.store import Store


def make_pdf(text: str) -> bytes:
    """Bytes that stand in for a PDF. Nothing here parses one -- attaching hashes and measures the
    file and stops, which is the whole point of the feature."""
    return b"%PDF-1.4\n" + text.encode() + b"\n%%EOF\n"


def a_pdf(path: Path, text: str = "a document") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(make_pdf(text))
    return path


class TestTheFolderIsTheOnlyAssociation:
    """Two applicants called Mohamed each put a `cover_letter.pdf` in their folder. Matching on the
    filename, or on a name inside the document, eventually files one person's references under the
    other's record -- which is a worse outcome than leaving them unattached."""

    def _store(self, tmp_path: Path, cv_at: Path) -> tuple[Store, str]:
        from cvscan.models import Candidate

        from .test_research import a_candidate

        store = Store(tmp_path / "x.db")
        # The id is the PDF's hash, as it is in production: that is what lets a second copy of the
        # CV under another name be recognised as the CV rather than attached as a document.
        one = a_candidate().model_copy(update={"id": content_hash(cv_at), "source_path": str(cv_at)})
        assert isinstance(one, Candidate)
        store.upsert(one)
        return store, one.id

    def test_a_document_beside_one_cv_is_attached_to_that_candidate(self, tmp_path: Path):
        folder = tmp_path / "cvs" / "Someone"
        store, candidate_id = self._store(tmp_path, a_pdf(folder / "cv.pdf", "the cv"))
        a_pdf(folder / "Cover Letter.pdf", "dear hiring manager")
        result = attach_documents([tmp_path / "cvs"], store=store)
        assert result.attached == 1
        kept = store.documents_for(candidate_id)
        assert [one.filename for one in kept] == ["Cover Letter.pdf"]
        assert kept[0].bytes > 0

    def test_a_document_in_a_folder_with_two_cvs_is_left_alone(self, tmp_path: Path):
        from .test_research import a_candidate

        folder = tmp_path / "cvs" / "Shared"
        store, _ = self._store(tmp_path, a_pdf(folder / "one.pdf", "cv one"))
        second = a_candidate().model_copy(update={"id": "b" * 64, "source_path": str(folder / "two.pdf")})
        store.upsert(second)
        a_pdf(folder / "cover_letter.pdf", "whose is this?")
        result = attach_documents([tmp_path / "cvs"], store=store)
        assert (result.attached, result.ambiguous) == (0, 1)

    def test_a_document_with_no_cv_beside_it_is_left_alone(self, tmp_path: Path):
        store, _ = self._store(tmp_path, a_pdf(tmp_path / "cvs" / "Someone" / "cv.pdf", "the cv"))
        a_pdf(tmp_path / "cvs" / "loose_reference.pdf", "no owner")
        result = attach_documents([tmp_path / "cvs"], store=store)
        assert (result.attached, result.orphaned) == (0, 1)

    def test_a_cv_is_not_one_of_the_other_documents(self, tmp_path: Path):
        """A second copy of the CV under another name is still the CV."""
        folder = tmp_path / "cvs" / "Someone"
        cv = a_pdf(folder / "cv.pdf", "the cv")
        store, _ = self._store(tmp_path, cv)
        (folder / "cv-copy.pdf").write_bytes(cv.read_bytes())
        assert attach_documents([tmp_path / "cvs"], store=store).attached == 0

    def test_attaching_twice_does_not_duplicate_or_redate(self, tmp_path: Path):
        folder = tmp_path / "cvs" / "Someone"
        store, candidate_id = self._store(tmp_path, a_pdf(folder / "cv.pdf", "the cv"))
        a_pdf(folder / "refs.pdf", "references")
        first = attach_documents([tmp_path / "cvs"], store=store)
        when = store.documents_for(candidate_id)[0].found_at
        second = attach_documents([tmp_path / "cvs"], store=store)
        assert (first.attached, second.attached, second.already) == (1, 0, 1)
        assert store.documents_for(candidate_id)[0].found_at == when

    def test_the_same_document_under_two_names_attaches_once(self, tmp_path: Path):
        folder = tmp_path / "cvs" / "Someone"
        store, candidate_id = self._store(tmp_path, a_pdf(folder / "cv.pdf", "the cv"))
        letter = a_pdf(folder / "cover.pdf", "dear hiring manager")
        (folder / "cover (1).pdf").write_bytes(letter.read_bytes())
        attach_documents([tmp_path / "cvs"], store=store)
        assert len(store.documents_for(candidate_id)) == 1


class TestServingWhatArrived:
    """The record that a document arrived and the copy of it are different facts, and only one of
    them can go missing."""

    def test_a_document_is_served_from_where_it_was_found(self, tmp_path: Path):
        kept = a_pdf(tmp_path / "letter.pdf", "dear hiring manager")
        one = SuppliedDocument(
            digest=content_hash(kept), filename="letter.pdf", source_path=str(kept), bytes=kept.stat().st_size
        )
        assert document_bytes(one.digest, one.source_path, one.bytes) == kept.read_bytes()

    def test_a_document_that_has_moved_is_not_served(self, tmp_path: Path):
        kept = a_pdf(tmp_path / "letter.pdf", "dear hiring manager")
        one = SuppliedDocument(
            digest=content_hash(kept), filename="letter.pdf", source_path=str(kept), bytes=kept.stat().st_size
        )
        kept.unlink()
        assert document_bytes(one.digest, one.source_path, one.bytes) is None

    def test_a_file_replaced_since_it_was_attached_is_not_served_under_its_name(self, tmp_path: Path):
        """Serving it would show a reviewer something nobody sent, under the name of something
        somebody did."""
        kept = a_pdf(tmp_path / "letter.pdf", "dear hiring manager")
        one = SuppliedDocument(
            digest=content_hash(kept), filename="letter.pdf", source_path=str(kept), bytes=kept.stat().st_size
        )
        kept.write_bytes(make_pdf("something else entirely, of a different length"))
        assert document_bytes(one.digest, one.source_path, one.bytes) is None

    def test_the_size_reads_as_a_person_would_say_it(self):
        assert SuppliedDocument(digest="a", filename="x", source_path="/x", bytes=57_000).size == "57 KB"
        assert SuppliedDocument(digest="a", filename="x", source_path="/x", bytes=2_600_000).size == "2.6 MB"


class TestKeepingThem:
    def test_documents_go_when_the_candidate_does(self, tmp_path: Path):
        from .test_research import a_candidate

        folder = tmp_path / "cvs" / "Someone"
        store = Store(tmp_path / "x.db")
        one = a_candidate().model_copy(update={"source_path": str(a_pdf(folder / "cv.pdf", "the cv"))})
        store.upsert(one)
        a_pdf(folder / "refs.pdf", "references")
        attach_documents([tmp_path / "cvs"], store=store)
        assert store.documents_for(one.id)
        store.delete(one.id)
        assert store.documents_for(one.id) == []

    def test_a_document_about_nobody_is_never_written(self, tmp_path: Path):
        """And says so as its own answer: "there is no such candidate" reported as "already
        attached" would tell an operator the document is on a record when it is on nothing."""
        from cvscan.store import Attachment

        store = Store(tmp_path / "x.db")
        nobody = SuppliedDocument(digest="d", filename="x.pdf", source_path="/x.pdf", bytes=1)
        assert store.remember_document("no-such-candidate", nobody) is Attachment.no_candidate

    def test_one_can_be_detached_without_touching_the_file(self, tmp_path: Path):
        from .test_research import a_candidate

        folder = tmp_path / "cvs" / "Someone"
        store = Store(tmp_path / "x.db")
        one = a_candidate().model_copy(update={"source_path": str(a_pdf(folder / "cv.pdf", "the cv"))})
        store.upsert(one)
        letter = a_pdf(folder / "refs.pdf", "references")
        attach_documents([tmp_path / "cvs"], store=store)
        digest = store.documents_for(one.id)[0].digest
        assert store.forget_document(one.id, digest) is True
        assert store.documents_for(one.id) == []
        assert letter.exists(), "cvscan deleted a file that was never its to delete"


class TestWhatAWalkFinds:
    """Discovery is the CV walk, so documents inherit what that walk learned the hard way."""

    def _one_cv(self, tmp_path: Path) -> tuple[Store, str, Path]:
        from cvscan.models import Candidate

        from .test_research import a_candidate

        folder = tmp_path / "cvs" / "Someone"
        cv = a_pdf(folder / "cv.pdf", "the cv")
        store = Store(tmp_path / "x.db")
        one = a_candidate().model_copy(update={"id": content_hash(cv), "source_path": str(cv)})
        assert isinstance(one, Candidate)
        store.upsert(one)
        return store, one.id, folder

    def test_a_shouting_suffix_is_still_a_pdf(self, tmp_path: Path):
        """`Cover Letter.PDF` off a Windows machine is a document, not a file to lose in silence."""
        store, candidate_id, folder = self._one_cv(tmp_path)
        a_pdf(folder / "Cover Letter.PDF", "dear hiring manager")
        assert attach_documents([tmp_path / "cvs"], store=store).attached == 1
        assert [one.filename for one in store.documents_for(candidate_id)] == ["Cover Letter.PDF"]

    def test_an_appledouble_stub_is_not_a_document(self, tmp_path: Path):
        store, _, folder = self._one_cv(tmp_path)
        a_pdf(folder / "._cover.pdf", "zip residue")
        assert attach_documents([tmp_path / "cvs"], store=store).attached == 0

    def test_a_folder_that_cannot_be_read_is_counted(self, tmp_path: Path):
        """ "No documents here" and "I was not allowed to look" are different answers."""
        store, _, _ = self._one_cv(tmp_path)
        shut = tmp_path / "cvs" / "Sealed"
        a_pdf(shut / "reference.pdf", "hidden")
        shut.chmod(0o000)
        try:
            assert attach_documents([tmp_path / "cvs"], store=store).unreadable_folders == 1
        finally:
            shut.chmod(0o755)

    def test_a_symlink_is_not_a_document_somebody_sent(self, tmp_path: Path):
        """Following one would serve any file this process can read under a candidate's name."""
        store, _, folder = self._one_cv(tmp_path)
        secret = a_pdf(tmp_path / "elsewhere" / "payroll.pdf", "not part of any application")
        (folder / "cover_letter.pdf").symlink_to(secret)
        assert attach_documents([tmp_path / "cvs"], store=store).attached == 0

    def test_a_symlink_left_at_an_attached_path_is_not_served(self, tmp_path: Path):
        """The guard has to hold at read time too: a path can become a link after it was attached."""
        real = a_pdf(tmp_path / "letter.pdf", "dear hiring manager")
        one = SuppliedDocument(
            digest=content_hash(real), filename="letter.pdf", source_path=str(real), bytes=real.stat().st_size
        )
        swapped = a_pdf(tmp_path / "swapped.pdf", "dear hiring manager")
        real.unlink()
        real.symlink_to(swapped)
        assert document_bytes(one.digest, one.source_path, one.bytes) is None


class TestADocumentThatMoved:
    """The digest is the document's identity; the path is only where a copy of it sits."""

    def _attached(self, tmp_path: Path) -> tuple[Store, str, Path]:
        from cvscan.models import Candidate

        from .test_research import a_candidate

        folder = tmp_path / "cvs" / "Someone"
        cv = a_pdf(folder / "cv.pdf", "the cv")
        store = Store(tmp_path / "x.db")
        one = a_candidate().model_copy(update={"id": content_hash(cv), "source_path": str(cv)})
        assert isinstance(one, Candidate)
        store.upsert(one)
        a_pdf(folder / "refs.pdf", "references")
        attach_documents([tmp_path / "cvs"], store=store)
        return store, one.id, folder

    def test_a_renamed_file_is_followed_rather_than_reported_lost(self, tmp_path: Path):
        store, candidate_id, folder = self._attached(tmp_path)
        when = store.documents_for(candidate_id)[0].found_at
        (folder / "refs.pdf").rename(folder / "references-final.pdf")
        result = attach_documents([tmp_path / "cvs"], store=store)
        assert (result.moved, result.attached, result.already) == (1, 0, 0)
        kept = store.documents_for(candidate_id)
        assert len(kept) == 1
        assert kept[0].filename == "references-final.pdf"
        assert kept[0].source_path == str(folder / "references-final.pdf")
        assert kept[0].found_at == when, "moving a file does not change when it arrived"

    def test_a_second_copy_does_not_take_the_name_off_the_first(self, tmp_path: Path):
        """The recorded file still exists, so nothing has moved -- and the display stays put."""
        store, candidate_id, folder = self._attached(tmp_path)
        (folder / "refs (1).pdf").write_bytes((folder / "refs.pdf").read_bytes())
        result = attach_documents([tmp_path / "cvs"], store=store)
        # Both copies are that one document, already attached. Neither counts as a move.
        assert (result.moved, result.already) == (0, 2)
        assert store.documents_for(candidate_id)[0].filename == "refs.pdf"


class TestListingIsCheap:
    """A listing that reads every file it names turns a folder of scans into a dead process."""

    def test_asking_whether_a_document_is_there_does_not_read_it(self, tmp_path: Path, monkeypatch):
        kept = a_pdf(tmp_path / "letter.pdf", "dear hiring manager")
        opened: list[str] = []
        original = Path.open

        def watched(self, *args, **kwargs):
            opened.append(str(self))
            return original(self, *args, **kwargs)

        monkeypatch.setattr(Path, "open", watched)
        assert document_at(str(kept), kept.stat().st_size) is not None
        assert opened == [], "a presence check opened the file"

    def test_a_file_of_another_size_is_not_there(self, tmp_path: Path):
        kept = a_pdf(tmp_path / "letter.pdf", "dear hiring manager")
        assert document_at(str(kept), kept.stat().st_size + 1) is None

    def test_a_verified_handle_starts_at_the_beginning(self, tmp_path: Path):
        """Hashing it consumes the handle; serving from a spent one sends an empty document."""
        kept = a_pdf(tmp_path / "letter.pdf", "dear hiring manager")
        handle = open_document(content_hash(kept), str(kept), kept.stat().st_size)
        assert handle is not None
        with handle:
            assert handle.read() == kept.read_bytes()


class TestOnlyAFileSomebodySent:
    """A supplied document is a plain file with one name, and that name is in the application
    folder. Anything else can be a path into a file nobody sent."""

    def _one_cv(self, tmp_path: Path) -> tuple[Store, Path]:
        from cvscan.models import Candidate

        from .test_research import a_candidate

        folder = tmp_path / "cvs" / "Someone"
        cv = a_pdf(folder / "cv.pdf", "the cv")
        store = Store(tmp_path / "x.db")
        one = a_candidate().model_copy(update={"id": content_hash(cv), "source_path": str(cv)})
        assert isinstance(one, Candidate)
        store.upsert(one)
        return store, folder

    def test_a_hard_link_is_refused_and_counted(self, tmp_path: Path):
        """A hard link is the symlink attack without the tell: a real directory entry whose inode
        is also reachable from outside the corpus, and nothing about the path says so."""
        store, folder = self._one_cv(tmp_path)
        outside = a_pdf(tmp_path / "elsewhere" / "payroll.pdf", "not part of any application")
        os.link(outside, folder / "cover_letter.pdf")
        result = attach_documents([tmp_path / "cvs"], store=store)
        assert (result.attached, result.linked) == (0, 1), "counted, so a hard-linked corpus is not silent"

    def test_a_hard_linked_file_is_not_served_either(self, tmp_path: Path):
        """The guard holds at read time: a path can gain a second link after it was attached."""
        kept = a_pdf(tmp_path / "letter.pdf", "dear hiring manager")
        one = SuppliedDocument(
            digest=content_hash(kept), filename="letter.pdf", source_path=str(kept), bytes=kept.stat().st_size
        )
        assert document_bytes(one.digest, one.source_path, one.bytes) is not None
        os.link(kept, tmp_path / "second-name.pdf")
        assert document_bytes(one.digest, one.source_path, one.bytes) is None

    def test_a_fifo_is_not_a_document(self, tmp_path: Path):
        """Reading one would never return, and a queue is not something a candidate sent."""
        os.mkfifo(tmp_path / "pipe.pdf")
        assert document_at(str(tmp_path / "pipe.pdf"), 0) is None


class TestServedBytesAreCheckedBytes:
    def test_the_copy_is_taken_in_the_pass_that_hashed_it(self, tmp_path: Path):
        """A handle survives its file being rewritten underneath it, and then the bytes that were
        checked and the bytes that are sent are two different documents under one name."""
        kept = a_pdf(tmp_path / "letter.pdf", "dear hiring manager")
        one = SuppliedDocument(
            digest=content_hash(kept), filename="letter.pdf", source_path=str(kept), bytes=kept.stat().st_size
        )
        handle = open_document(one.digest, one.source_path, one.bytes)
        assert handle is not None
        with handle:
            # Same inode, rewritten in place, exactly as long -- the worst case for a live handle.
            with kept.open("r+b") as live:
                live.write(make_pdf("dear hiring manager")[:1] + b"X")
            assert handle.read() == make_pdf("dear hiring manager"), "served bytes are the checked bytes"

    def test_a_file_still_growing_while_being_read_is_abandoned(self, tmp_path: Path, monkeypatch):
        """A file being appended to passes any length check made before the read and then does not
        stop. The abort has to be inside the read loop, not in front of it."""
        from cvscan.pdf import verified_copy

        kept = a_pdf(tmp_path / "letter.pdf", "dear hiring manager")
        blocks = 0

        class Endless:
            """Always another megabyte, as a file being written to would be."""

            def read(self, _size: int = 0) -> bytes:
                nonlocal blocks
                blocks += 1
                return b"x" * (1 << 20)

            def __enter__(self):
                return self

            def __exit__(self, *_): ...

        monkeypatch.setattr(Path, "open", lambda *a, **k: Endless())
        assert verified_copy(kept, digest="0" * 64, most=4 << 20) is None
        assert blocks == 5, "it stopped one block past the limit rather than reading forever"

    def test_a_read_that_fails_halfway_closes_what_it_had_written(self, tmp_path: Path, monkeypatch):
        """A flaky mount raising mid-copy would otherwise leak a spool file per attempt, until the
        process ran out of descriptors on a folder nobody could open anyway."""
        import tempfile

        from cvscan.pdf import verified_copy

        kept = a_pdf(tmp_path / "letter.pdf", "dear hiring manager")
        # Hashed before `Path.open` is patched: computing it afterwards would read through the
        # flaky handle and raise in the argument list, never reaching the code under test.
        digest = content_hash(kept)
        spools: list[object] = []
        real = tempfile.SpooledTemporaryFile

        def watched(*args, **kwargs):
            made = real(*args, **kwargs)
            spools.append(made)
            return made

        class Flaky:
            def read(self, _size: int = 0) -> bytes:
                raise OSError("the mount went away")

            def __enter__(self):
                return self

            def __exit__(self, *_): ...

        monkeypatch.setattr("cvscan.pdf.SpooledTemporaryFile", watched)
        monkeypatch.setattr(Path, "open", lambda *a, **k: Flaky())
        assert verified_copy(kept, digest=digest, most=1 << 20) is None
        assert spools and all(one.closed for one in spools), "a failed copy left its spool open"


class TestAMovedDocumentIsFoundByContent:
    def test_a_stranger_of_the_same_length_at_the_old_path_does_not_pin_the_record(self, tmp_path: Path):
        """Size alone would take the stranger for the document and report the real one lost."""
        from cvscan.models import Candidate

        from .test_research import a_candidate

        folder = tmp_path / "cvs" / "Someone"
        cv = a_pdf(folder / "cv.pdf", "the cv")
        store = Store(tmp_path / "x.db")
        one = a_candidate().model_copy(update={"id": content_hash(cv), "source_path": str(cv)})
        assert isinstance(one, Candidate)
        store.upsert(one)
        refs = a_pdf(folder / "refs.pdf", "references")
        attach_documents([tmp_path / "cvs"], store=store)

        refs.rename(folder / "references-final.pdf")
        # An unrelated PDF of exactly the same length comes to sit where the document used to be.
        stranger = make_pdf("references")
        assert len(stranger) == (folder / "references-final.pdf").stat().st_size
        (folder / "refs.pdf").write_bytes(make_pdf("referenceS"))
        result = attach_documents([tmp_path / "cvs"], store=store)
        assert result.moved == 1, "the document moved; the file at the old path is somebody else"
        kept = store.documents_for(one.id)
        assert [x.filename for x in kept if x.digest == content_hash(folder / "references-final.pdf")] == [
            "references-final.pdf"
        ]


class TestWhoseFolderItIs:
    """The folder rule compares folders, so what counts as "the same folder" decides everything."""

    def _stored(self, tmp_path: Path, source: str) -> Store:
        from cvscan.models import Candidate

        from .test_research import a_candidate

        store = Store(tmp_path / "x.db")
        one = a_candidate().model_copy(update={"id": "c" * 64, "source_path": source})
        assert isinstance(one, Candidate)
        store.upsert(one)
        return store

    def test_an_uploaded_candidate_does_not_own_the_working_directory(self, tmp_path: Path, monkeypatch):
        """`upload:cv.pdf` has no folder. Read as one, its parent is wherever a surface was started,
        so every loose PDF there would become the first uploader's document."""
        from cvscan.models import UPLOAD_SOURCE_PREFIX

        store = self._stored(tmp_path, f"{UPLOAD_SOURCE_PREFIX}cv.pdf")
        loose = tmp_path / "loose"
        a_pdf(loose / "someones_cover_letter.pdf", "not theirs")
        monkeypatch.chdir(loose)
        result = attach_documents([Path()], store=store)
        assert (result.attached, result.orphaned) == (0, 1)

    def test_the_same_folder_reached_two_ways_is_one_folder(self, tmp_path: Path, monkeypatch):
        """The CLI records the path it was given, so a CV ingested relatively and a document pass
        run absolutely describe one folder in two strings -- and comparing strings orphans it."""
        folder = tmp_path / "cvs" / "Someone"
        cv = a_pdf(folder / "cv.pdf", "the cv")
        a_pdf(folder / "cover_letter.pdf", "dear hiring manager")
        monkeypatch.chdir(tmp_path)
        store = self._stored(tmp_path, "cvs/Someone/cv.pdf")
        store.upsert(store.get("c" * 64).model_copy(update={"id": content_hash(cv)}))
        store.delete("c" * 64)
        result = attach_documents([tmp_path / "cvs"], store=store)
        assert (result.attached, result.orphaned) == (1, 0)

    def test_a_single_cv_named_directly_still_gets_the_documents_beside_it(self, tmp_path: Path):
        """`cvscan documents --attach path/to/cv.pdf` means the documents in that folder. A lone
        file has no siblings of its own to offer, so reading it as a file attaches nothing at all."""
        from cvscan.models import Candidate

        from .test_research import a_candidate

        folder = tmp_path / "cvs" / "Someone"
        cv = a_pdf(folder / "cv.pdf", "the cv")
        a_pdf(folder / "references.pdf", "references")
        store = Store(tmp_path / "x.db")
        one = a_candidate().model_copy(update={"id": content_hash(cv), "source_path": str(cv)})
        assert isinstance(one, Candidate)
        store.upsert(one)
        assert attach_documents([cv], store=store).attached == 1

    def test_a_document_that_cannot_be_read_is_counted_not_dropped(self, tmp_path: Path):
        """A document nobody can read is not the same as a document nobody sent."""
        from cvscan.models import Candidate

        from .test_research import a_candidate

        folder = tmp_path / "cvs" / "Someone"
        cv = a_pdf(folder / "cv.pdf", "the cv")
        store = Store(tmp_path / "x.db")
        one = a_candidate().model_copy(update={"id": content_hash(cv), "source_path": str(cv)})
        assert isinstance(one, Candidate)
        store.upsert(one)
        shut = a_pdf(folder / "references.pdf", "references")
        shut.chmod(0o000)
        try:
            result = attach_documents([tmp_path / "cvs"], store=store)
            assert (result.attached, result.unreadable_files) == (0, 1)
        finally:
            shut.chmod(0o644)


class TestTheSameFolderReachedAnotherWay:
    def test_a_bind_mounted_corpus_is_not_a_second_folder(self, tmp_path: Path, monkeypatch):
        """A CV ingested on the host and a document pass run inside a container name one folder in
        two absolute paths, both of which `resolve()`. Comparing the strings orphans everything."""
        from cvscan.models import Candidate

        from .test_research import a_candidate

        real = tmp_path / "host" / "applications" / "Someone"
        cv = a_pdf(real / "cv.pdf", "the cv")
        a_pdf(real / "cover_letter.pdf", "dear hiring manager")
        # A second absolute path to the same directory, as a bind mount gives. A symlinked parent
        # is the closest a test can get without root, and it resolves to a different string.
        alias = tmp_path / "data"
        alias.symlink_to(tmp_path / "host", target_is_directory=True)
        store = Store(tmp_path / "x.db")
        one = a_candidate().model_copy(update={"id": content_hash(cv), "source_path": str(cv)})
        assert isinstance(one, Candidate)
        store.upsert(one)
        result = attach_documents([alias / "applications"], store=store)
        assert (result.attached, result.orphaned) == (1, 0)

    def test_a_lone_cv_does_not_drag_in_the_whole_tree_around_it(self, tmp_path: Path):
        """`cvscan ingest ~/Downloads/cv.pdf` is a request about one CV. Reading it as "walk
        ~/Downloads" would file a stranger's tax return as that candidate's supplied document."""
        from cvscan.models import Candidate

        from .test_research import a_candidate

        downloads = tmp_path / "Downloads"
        cv = a_pdf(downloads / "cv.pdf", "the cv")
        a_pdf(downloads / "beside.pdf", "a real sibling")
        a_pdf(downloads / "archive" / "deep.pdf", "nothing to do with anybody")
        store = Store(tmp_path / "x.db")
        one = a_candidate().model_copy(update={"id": content_hash(cv), "source_path": str(cv)})
        assert isinstance(one, Candidate)
        store.upsert(one)
        result = attach_documents([cv], store=store)
        assert result.attached == 1, "the sibling beside the named CV is what was meant"
        assert [x.filename for x in store.documents_for(one.id)] == ["beside.pdf"]

    def test_a_path_that_names_nothing_is_counted(self, tmp_path: Path):
        store = Store(tmp_path / "x.db")
        assert attach_documents([tmp_path / "gone" / "cv.pdf"], store=store).unreadable_files == 1


class TestWhatCameWithAnUpload:
    """An upload has no folder: the files were sent together and written one per directory so two
    arriving under one name do not overwrite each other. The batch is the grouping."""

    def _store_with(self, tmp_path: Path, *names: str) -> tuple[Store, dict[Path, str], Path]:

        scratch = tmp_path / "cvscan-upload-ab12"
        store = Store(tmp_path / "x.db")
        sent: dict[Path, str] = {}
        for index, name in enumerate(names):
            path = a_pdf(scratch / str(index) / name, f"the contents of {name}")
            sent[path] = name
        return store, sent, scratch

    def _candidate(self, store: Store, at: Path, candidate_id: str = "a1"):
        from cvscan.models import Candidate

        from .test_research import a_candidate

        one = a_candidate().model_copy(update={"id": candidate_id, "source_path": f"upload:{at.name}"})
        assert isinstance(one, Candidate)
        store.upsert(one)
        return one

    def test_a_document_sent_with_a_cv_is_attached_to_them(self, tmp_path: Path):
        """Read by folder, each of these sits alone and belongs to nobody."""
        store, sent, _ = self._store_with(tmp_path, "cv.pdf", "cover_letter.pdf")
        cv, _letter = list(sent)
        one = self._candidate(store, cv)
        result = attach_documents(list(sent), store=store, ingested={cv: one.id}, as_a_batch=True)
        assert result.attached == 1
        assert [x.filename for x in store.documents_for(one.id)] == ["cover_letter.pdf"]

    def test_two_cvs_in_one_batch_are_as_ambiguous_as_two_in_a_folder(self, tmp_path: Path):
        store, sent, _ = self._store_with(tmp_path, "one.pdf", "two.pdf", "refs.pdf")
        first, second, _refs = list(sent)
        one = self._candidate(store, first, "a1")
        two = self._candidate(store, second, "b1")
        result = attach_documents(list(sent), store=store, ingested={first: one.id, second: two.id}, as_a_batch=True)
        assert (result.attached, result.ambiguous) == (0, 1)

    def test_the_document_outlives_the_directory_it_arrived_in(self, tmp_path: Path):
        """The scratch directory is deleted as the response is written. Without a kept copy the
        record points at nothing, and reads exactly like a file somebody moved."""
        store, sent, scratch = self._store_with(tmp_path, "cv.pdf", "cover_letter.pdf")
        cv, letter = list(sent)
        one = self._candidate(store, cv)
        attach_documents(list(sent), store=store, ingested={cv: one.id}, keep=True, as_a_batch=True)
        wanted = letter.read_bytes()
        shutil.rmtree(scratch)
        kept = store.documents_for(one.id)[0]
        assert document_bytes(kept.digest, kept.source_path, kept.bytes) == wanted

    def test_without_keeping_it_the_record_would_point_at_nothing(self, tmp_path: Path):
        """The half of the feature that makes the other half necessary, stated on its own."""
        store, sent, scratch = self._store_with(tmp_path, "cv.pdf", "cover_letter.pdf")
        cv, _letter = list(sent)
        one = self._candidate(store, cv)
        attach_documents(list(sent), store=store, ingested={cv: one.id}, as_a_batch=True)
        shutil.rmtree(scratch)
        kept = store.documents_for(one.id)[0]
        assert document_bytes(kept.digest, kept.source_path, kept.bytes) is None

    def test_detaching_a_kept_copy_removes_the_file_cvscan_made(self, tmp_path: Path):
        """A document attached from a folder is somebody else's file. This one is cvscan's, and
        nothing else will ever remove it."""
        store, sent, _ = self._store_with(tmp_path, "cv.pdf", "cover_letter.pdf")
        cv, _letter = list(sent)
        one = self._candidate(store, cv)
        attach_documents(list(sent), store=store, ingested={cv: one.id}, keep=True, as_a_batch=True)
        kept = store.documents_for(one.id)[0]
        assert Path(kept.source_path).is_file()
        store.forget_document(one.id, kept.digest)
        assert not Path(kept.source_path).exists()

    def test_a_copy_two_candidates_share_survives_one_of_them(self, tmp_path: Path):
        """One reference letter sent for two people is one file on disk."""
        store, sent, _ = self._store_with(tmp_path, "cv.pdf", "reference.pdf")
        cv, _reference = list(sent)
        one = self._candidate(store, cv, "a1")
        two = self._candidate(store, cv, "b1")
        attach_documents(list(sent), store=store, ingested={cv: one.id}, keep=True, as_a_batch=True)
        kept = store.documents_for(one.id)[0]
        assert store.remember_document(two.id, kept) is not None
        store.forget_document(one.id, kept.digest)
        assert Path(kept.source_path).is_file(), "the other candidate still has it"
        store.forget_document(two.id, kept.digest)
        assert not Path(kept.source_path).exists()


class TestIngestAttachesWhatItJustStored:
    """The pass that runs at the end of an ingest has to place the documents beside the CVs that
    ingest just created -- which is the whole case a folder of new applications is."""

    def test_a_cover_letter_beside_a_freshly_ingested_cv_is_attached(self, tmp_path: Path):
        """A candidate arrives at `attach_documents` twice: once from their stored source_path and
        once as a CV this pass ingested. Counted twice, their own folder reads as holding two CVs,
        and every document beside them is reported ambiguous and attached to nobody."""
        from cvscan.models import Candidate

        from .test_research import a_candidate

        folder = tmp_path / "cvs" / "Hasan Ahmed"
        cv = a_pdf(folder / "Hasan_Ahmed_Resume.pdf", "the cv")
        a_pdf(folder / "Hasan_Ahmed_Cover_Letter.pdf", "dear hiring manager")
        store = Store(tmp_path / "x.db")
        one = a_candidate().model_copy(update={"id": content_hash(cv), "source_path": str(cv)})
        assert isinstance(one, Candidate)
        store.upsert(one)

        # Exactly what `ingest` passes: the files it walked, and what each produced.
        result = attach_documents([cv, folder / "Hasan_Ahmed_Cover_Letter.pdf"], store=store, ingested={cv: one.id})
        assert (result.attached, result.ambiguous) == (1, 0)
        assert [x.filename for x in store.documents_for(one.id)] == ["Hasan_Ahmed_Cover_Letter.pdf"]

    def test_two_real_cvs_in_a_folder_are_still_ambiguous(self, tmp_path: Path):
        """The deduplication must not paper over the ambiguity it was hiding behind."""
        from cvscan.models import Candidate

        from .test_research import a_candidate

        folder = tmp_path / "cvs" / "Shared"
        first = a_pdf(folder / "one.pdf", "cv one")
        second = a_pdf(folder / "two.pdf", "cv two")
        a_pdf(folder / "cover_letter.pdf", "whose is this?")
        store = Store(tmp_path / "x.db")
        for path in (first, second):
            one = a_candidate().model_copy(update={"id": content_hash(path), "source_path": str(path)})
            assert isinstance(one, Candidate)
            store.upsert(one)
        result = attach_documents(
            [first, second, folder / "cover_letter.pdf"],
            store=store,
            ingested={first: content_hash(first), second: content_hash(second)},
        )
        assert (result.attached, result.ambiguous) == (0, 1)
