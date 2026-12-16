from __future__ import annotations

from pathlib import Path

import pytest
from reportlab.pdfgen import canvas

from cvscan.pdf import MIN_CHARS_PER_PAGE, PdfDocument, PdfError, discover, find_pdfs, read_pdf


def write_pdf(path: Path, pages: list[str] | None = None, *, blank_pages: int = 0) -> Path:
    pdf = canvas.Canvas(str(path))
    for text in pages or []:
        pdf.drawString(40, 800, text)
        pdf.showPage()
    for _ in range(blank_pages):
        pdf.rect(40, 700, 200, 100)  # ink, but no text layer
        pdf.showPage()
    pdf.save()
    return path


class TestReadPdf:
    def test_reads_text_pages_and_counts_them(self, tmp_path):
        path = write_pdf(tmp_path / "cv.pdf", ["Amina Rahman", "Second page"])
        doc = read_pdf(path)
        assert doc.page_count == 2
        assert "Amina Rahman" in doc.text
        assert "Second page" in doc.text

    def test_hash_is_content_addressed(self, tmp_path):
        first = write_pdf(tmp_path / "a.pdf", ["same bytes"])
        copy = tmp_path / "b.pdf"
        copy.write_bytes(first.read_bytes())
        other = write_pdf(tmp_path / "c.pdf", ["different"])
        assert read_pdf(first).sha256 == read_pdf(copy).sha256
        assert read_pdf(first).sha256 != read_pdf(other).sha256

    def test_a_text_pdf_reports_a_text_layer(self, tmp_path):
        path = write_pdf(tmp_path / "cv.pdf", ["Amina Rahman " * 40])
        assert read_pdf(path).has_text_layer

    def test_an_image_only_pdf_reports_no_text_layer(self, tmp_path):
        path = write_pdf(tmp_path / "scan.pdf", blank_pages=2)
        doc = read_pdf(path)
        assert doc.page_count == 2
        assert not doc.has_text_layer

    def test_a_sparse_pdf_counts_as_scanned(self, tmp_path):
        path = write_pdf(tmp_path / "sparse.pdf", ["hello"])
        assert len("hello") < MIN_CHARS_PER_PAGE
        assert not read_pdf(path).has_text_layer

    def test_base64_round_trips_the_file_bytes(self, tmp_path):
        import base64

        path = write_pdf(tmp_path / "cv.pdf", ["content"])
        assert base64.standard_b64decode(read_pdf(path).as_base64()) == path.read_bytes()

    def test_a_non_pdf_raises_pdf_error(self, tmp_path):
        path = tmp_path / "not.pdf"
        path.write_text("just text")
        with pytest.raises(PdfError):
            read_pdf(path)

    def test_a_missing_file_raises_os_error(self, tmp_path):
        with pytest.raises(OSError):
            read_pdf(tmp_path / "absent.pdf")

    def test_empty_document_has_no_text_layer(self, tmp_path):
        assert not PdfDocument(path=tmp_path / "x.pdf", sha256="0", page_count=0, text="").has_text_layer


class TestEncryptedPdfs:
    """CVs and score reports arrive AES-encrypted with an empty password more often than you would
    think, and pypdf can only decrypt them when the `crypto` extra is installed. Without it the
    file reads as a broken PDF and the CV is lost, so the dependency is pinned by this test."""

    def _encrypted(self, path: Path, algorithm: str) -> Path:
        from pypdf import PdfReader, PdfWriter

        writer = PdfWriter(clone_from=PdfReader(write_pdf(path.with_suffix(".plain.pdf"), ["Amina Rahman CV"])))
        writer.encrypt("", algorithm=algorithm)
        with path.open("wb") as handle:
            writer.write(handle)
        return path

    @pytest.mark.parametrize("algorithm", ["AES-128", "AES-256", "RC4-128"])
    def test_one_encrypted_with_an_empty_password_is_read(self, tmp_path, algorithm):
        doc = read_pdf(self._encrypted(tmp_path / "locked.pdf", algorithm))
        assert "Amina Rahman" in doc.text

    def test_one_needing_a_real_password_fails_as_an_unreadable_pdf(self, tmp_path):
        """Not a traceback: it is one file in a batch, and the batch has to carry on."""
        from pypdf import PdfReader, PdfWriter

        writer = PdfWriter(clone_from=PdfReader(write_pdf(tmp_path / "plain.pdf", ["Secret"])))
        writer.encrypt("hunter2", algorithm="AES-256")
        with (tmp_path / "sealed.pdf").open("wb") as handle:
            writer.write(handle)
        with pytest.raises(PdfError):
            read_pdf(tmp_path / "sealed.pdf")


class TestFindPdfs:
    def test_expands_directories_recursively(self, tmp_path):
        (tmp_path / "nested").mkdir()
        write_pdf(tmp_path / "a.pdf", ["a"])
        write_pdf(tmp_path / "nested" / "b.pdf", ["b"])
        (tmp_path / "notes.txt").write_text("ignored")
        assert [p.name for p in find_pdfs([tmp_path])] == ["a.pdf", "b.pdf"]

    def test_accepts_files_and_ignores_other_extensions(self, tmp_path):
        pdf = write_pdf(tmp_path / "a.pdf", ["a"])
        other = tmp_path / "a.docx"
        other.write_text("x")
        assert find_pdfs([pdf, other]) == [pdf]

    def test_deduplicates_overlapping_arguments(self, tmp_path):
        pdf = write_pdf(tmp_path / "a.pdf", ["a"])
        assert find_pdfs([tmp_path, pdf]) == [pdf]

    def test_is_case_insensitive_about_the_extension(self, tmp_path):
        upper = write_pdf(tmp_path / "a.PDF", ["a"])
        assert find_pdfs([tmp_path]) == [upper]

    def test_no_matches_is_empty(self, tmp_path):
        assert find_pdfs([tmp_path]) == []

    def test_counts_what_it_ignored_so_a_wrong_folder_can_be_told_from_an_empty_one(self, tmp_path):
        write_pdf(tmp_path / "a.pdf", ["a"])
        (tmp_path / "notes.txt").write_text("x")
        (tmp_path / "nested").mkdir()
        (tmp_path / "nested" / "cv.docx").write_text("x")
        found = discover([tmp_path])
        assert [p.name for p in found.pdfs] == ["a.pdf"]
        assert found.ignored == 2
        assert len(found) == 1

    def test_ignores_appledouble_sidecars_that_only_look_like_pdfs(self, tmp_path):
        real = write_pdf(tmp_path / "resume.pdf", ["a"])
        (tmp_path / "._resume.pdf").write_bytes(b"\x00\x05\x16\x07not a pdf")
        found = discover([tmp_path])
        assert found.pdfs == (real,)
        assert found.ignored == 1

    def test_cvscans_own_sidecars_are_not_reported_as_ignored_documents(self, tmp_path):
        """A folder of CVs plus their cached extractions has nothing stray in it to report."""
        write_pdf(tmp_path / "a.pdf", ["a"])
        (tmp_path / "a.pdf.cv.json").write_text("{}")
        found = discover([tmp_path])
        assert [p.name for p in found.pdfs] == ["a.pdf"]
        assert found.ignored == 0

    def test_an_unreadable_folder_is_counted_and_does_not_stop_the_walk(self, tmp_path):
        """A permission-denied subtree is invisible to rglob; silence there loses CVs."""
        write_pdf(tmp_path / "readable.pdf", ["a"])
        blocked = tmp_path / "blocked"
        blocked.mkdir()
        write_pdf(blocked / "hidden.pdf", ["b"])
        blocked.chmod(0o000)
        try:
            found = discover([tmp_path])
        finally:
            blocked.chmod(0o755)
        assert [p.name for p in found.pdfs] == ["readable.pdf"]
        assert found.unreadable == 1

    def test_nothing_unreadable_is_reported_for_an_ordinary_folder(self, tmp_path):
        write_pdf(tmp_path / "a.pdf", ["a"])
        (tmp_path / "nested").mkdir()
        assert discover([tmp_path]).unreadable == 0

    def test_a_directory_itself_is_not_counted_as_an_ignored_file(self, tmp_path):
        (tmp_path / "empty").mkdir()
        assert discover([tmp_path]).ignored == 0
