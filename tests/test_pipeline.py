from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from reportlab.pdfgen import canvas

from cvscan.extract import Backend, ExtractionError, SidecarExtractor, build_extractor, sidecar_path
from cvscan.models import DocumentKind, ExtractedCV
from cvscan.pdf import PdfDocument
from cvscan.pipeline import IngestResult, ingest, rescore, review, unique_labels
from cvscan.scoring import Weights
from cvscan.search import SearchQuery
from cvscan.store import Store

from .conftest import make_cv, make_education, make_role


def write_cv_pdf(path: Path, name: str) -> Path:
    """A PDF with a real text layer, i.e. enough text to clear `MIN_CHARS_PER_PAGE`.

    Two short lines would fall below the threshold and be treated as a scan, which would
    quietly route every test through the no-text-layer branch.
    """
    pdf = canvas.Canvas(str(path))
    lines = [
        f"{name} - curriculum vitae",
        "Massachusetts Institute of Technology, BSc Computer Science, 2018",
        "Experience: Software Engineer at Acme, January 2019 to January 2024,",
        "building data pipelines and internal tooling for the platform team.",
        "Skills: Python, SQL, Postgres, Docker, Kubernetes, Terraform, Go.",
        "Languages: English. Certifications: none. References on request.",
    ]
    for offset, line in enumerate(lines):
        pdf.drawString(40, 800 - offset * 18, line)
    pdf.save()
    return path


@dataclass
class ScriptedExtractor:
    """Returns a CV per filename stem, or raises for stems listed in `failures`."""

    by_stem: dict[str, ExtractedCV] = field(default_factory=dict)
    failures: set[str] = field(default_factory=set)
    seen: list[str] = field(default_factory=list)

    @property
    def name(self) -> str:
        return "scripted"

    def extract(self, doc: PdfDocument) -> ExtractedCV:
        stem = doc.path.stem
        self.seen.append(stem)
        if stem in self.failures:
            raise ExtractionError(f"{doc.path.name}: scripted failure")
        return self.by_stem.get(stem, make_cv(full_name=stem))


class TestUniqueLabels:
    """One batch, one name per file: a report that groups by outcome cannot rely on order."""

    def _results(self, paths: list[str]) -> list[IngestResult]:
        return [IngestResult(path=Path(p)) for p in paths]

    def test_a_unique_name_is_left_alone(self):
        results = self._results(["/scratch/0/amina.pdf", "/scratch/1/marcus.pdf"])
        assert list(unique_labels(results).values()) == ["amina.pdf", "marcus.pdf"]

    def test_a_repeated_name_is_numbered_in_the_order_it_was_listed(self):
        results = self._results(["/scratch/0/resume.pdf", "/scratch/1/cv.pdf", "/scratch/2/resume.pdf"])
        assert list(unique_labels(results).values()) == ["resume.pdf (1)", "cv.pdf", "resume.pdf (2)"]

    def test_a_root_names_files_by_where_they_are(self):
        """For a scanned tree the path says which "resume.pdf" this is; numbering it would not."""
        results = self._results(["/cvs/east/resume.pdf", "/cvs/west/resume.pdf"])
        labels = unique_labels(results, relative_to=Path("/cvs"))
        assert list(labels.values()) == ["east/resume.pdf", "west/resume.pdf"]

    def test_a_file_outside_the_root_keeps_its_name(self):
        """Never a traceback, and never the server's absolute layout, if the two disagree."""
        results = self._results(["/elsewhere/resume.pdf"])
        assert list(unique_labels(results, relative_to=Path("/cvs")).values()) == ["resume.pdf"]


class TestIngest:
    def test_ingests_each_pdf_and_stores_it(self, tmp_path, store, scorer):
        files = [write_cv_pdf(tmp_path / f"{n}.pdf", n) for n in ("amina", "daniel")]
        results = ingest(files, store=store, extractor=ScriptedExtractor(), scorer=scorer)
        assert [r.ok for r in results] == [True, True]
        assert store.count() == 2
        assert {c.cv.full_name for c in store.iter_candidates()} == {"amina", "daniel"}

    def test_results_are_returned_in_input_order(self, tmp_path, store, scorer):
        files = [write_cv_pdf(tmp_path / f"{n}.pdf", n) for n in ("c", "a", "b")]
        results = ingest(files, store=store, extractor=ScriptedExtractor(), scorer=scorer, workers=3)
        assert [r.path.stem for r in results] == ["c", "a", "b"]

    def test_a_cover_letter_is_skipped_rather_than_stored(self, tmp_path, store, scorer):
        files = [write_cv_pdf(tmp_path / f"{n}.pdf", n) for n in ("cv", "letter")]
        letter = make_cv(full_name="", education=[], experience=[], document_kind=DocumentKind.cover_letter)
        extractor = ScriptedExtractor(by_stem={"letter": letter})
        results = ingest(files, store=store, extractor=extractor, scorer=scorer)
        skipped = results[1]
        # Not an error: a folder of applications is meant to contain letters.
        assert skipped.ok and skipped.candidate is None and not skipped.stored
        assert skipped.skipped == "a cover letter"
        assert store.count() == 1

    def test_an_empty_extraction_of_a_cv_is_a_failure_not_a_document_passed_over(self, tmp_path, store, scorer):
        """A scan the model could not structure must be reported, not counted as "not a CV"."""
        path = write_cv_pdf(tmp_path / "scan.pdf", "scan")
        empty = make_cv(full_name="Amina Rahman", education=[], experience=[])
        results = ingest([path], store=store, extractor=ScriptedExtractor(by_stem={"scan": empty}), scorer=scorer)
        assert not results[0].ok and results[0].skipped is None
        assert "no education or experience" in results[0].error
        assert store.count() == 0

    def test_a_document_already_found_not_to_be_a_cv_is_not_read_again(self, tmp_path, store, scorer):
        """A folder is rescanned as it grows; its certificates do not become CVs in the meantime."""
        path = write_cv_pdf(tmp_path / "letter.pdf", "letter")
        letter = make_cv(full_name="", education=[], experience=[], document_kind=DocumentKind.cover_letter)
        extractor = ScriptedExtractor(by_stem={"letter": letter})
        first = ingest([path], store=store, extractor=extractor, scorer=scorer)
        assert first[0].skipped == "a cover letter"
        assert extractor.seen == ["letter"]

        again = ingest([path], store=store, extractor=extractor, scorer=scorer)
        assert again[0].skipped == "a cover letter"
        assert extractor.seen == ["letter"]  # not sent a second time

    def test_force_gives_a_document_in_the_ledger_another_look(self, tmp_path, store, scorer):
        """The model can be wrong about what a document is, so the ledger has to be escapable."""
        path = write_cv_pdf(tmp_path / "maybe.pdf", "maybe")
        letter = make_cv(full_name="", education=[], experience=[], document_kind=DocumentKind.cover_letter)
        extractor = ScriptedExtractor(by_stem={"maybe": letter})
        ingest([path], store=store, extractor=extractor, scorer=scorer)

        # Second time it reads as the CV it is, and nothing stops it being stored.
        extractor.by_stem["maybe"] = make_cv(full_name="Amina Rahman")
        results = ingest([path], store=store, extractor=extractor, scorer=scorer, force=True)
        assert results[0].ok and results[0].candidate.display_name == "Amina Rahman"
        assert store.count() == 1

    def test_force_leaves_an_untouchable_record_alone(self, tmp_path, store, scorer):
        """Someone a hiring case hides a candidate from may not rewrite that candidate's record."""
        path = write_cv_pdf(tmp_path / "amina.pdf", "amina")
        extractor = ScriptedExtractor(by_stem={"amina": make_cv(full_name="Amina Rahman")})
        first = ingest([path], store=store, extractor=extractor, scorer=scorer)[0]
        extractor.by_stem["amina"] = make_cv(full_name="Rewritten")
        again = ingest(
            [path],
            store=store,
            extractor=extractor,
            scorer=scorer,
            force=True,
            untouchable=frozenset({first.candidate.id}),
        )[0]
        assert again.unchanged
        assert store.get(first.candidate.id).display_name == "Amina Rahman"

    def _science_pdf(self, tmp_path, name="doctor"):
        """A CV that lands on the research ladder, whose Featured label therefore needs an index."""
        from cvscan.models import DegreeLevel, Discipline

        cv = make_cv(
            full_name="Doctor Candidate",
            education=[
                make_education(institution="MIT", degree_level=DegreeLevel.doctorate, discipline=Discipline.computing)
            ],
            experience=[make_role(employer="A Lab", ai_work=True, leads=True, start="2012-01", end="2025-12")],
        )
        return write_cv_pdf(tmp_path / f"{name}.pdf", name), ScriptedExtractor(by_stem={name: cv})

    def test_a_register_that_is_down_stops_the_pass_rather_than_condemning_the_corpus(self, tmp_path, store, scorer):
        """Asking the next three hundred candidates produces three hundred more of the same failure,
        and a tally counting them as "not found" would report that nobody in this corpus has ever
        published. The pass stops and says why, and an ingest is not held to the same rule: it is
        about the CV in front of it, and carries on without an h-index."""
        from cvscan.pipeline import lookup_indexes
        from cvscan.scholar import ScholarUnavailable

        def dead(text, name):
            raise ScholarUnavailable("could not reach OpenAlex about ORCID 0000-0001-8657-1282")

        path, extractor = self._science_pdf(tmp_path)
        # The ingest still lands, without a publication record.
        result = ingest([path], store=store, extractor=extractor, scorer=scorer, lookup_scholar=dead)[0]
        assert result.ok and result.scholar is None

        doctor = result.candidate
        store.upsert(doctor.model_copy(update={"raw_text": f"{doctor.raw_text}\nORCID 0000-0001-8657-1282"}))
        asked = []

        def counted(text, name):
            asked.append(name)
            return dead(text, name)

        tally = lookup_indexes(store, counted)
        assert tally.unreachable.startswith("could not reach OpenAlex")
        assert (tally.not_found, tally.looked_up) == (0, 0), "an outage was recorded against the candidate"
        assert len(asked) == 1, "the register was asked again after it had already failed"

    def test_a_research_cv_with_no_h_index_is_looked_up_as_it_lands(self, tmp_path, store, scorer):
        """The label on that ladder is decided by the index, so a CV that omits it must not have to
        wait for someone to remember a backfill command."""
        from cvscan.scholar import ScholarRecord

        path, extractor = self._science_pdf(tmp_path)
        asked = []
        record = ScholarRecord(
            orcid="0000-0001-8657-1282", name="Doctor Candidate", h_index=34, works=90, citations=4000, affiliation=None
        )

        def lookup(text, name):
            asked.append(name)
            return record

        result = ingest([path], store=store, extractor=extractor, scorer=scorer, lookup_scholar=lookup)[0]
        # The candidate's name goes with the text: an ORCID on a CV can be a coauthor's.
        assert asked == ["Doctor Candidate"]
        assert result.candidate.effective_h_index == 34
        assert result.candidate.featured_for == [
            "h-index 34 via OpenAlex (Principal Scientist bar: 30)",
            "Massachusetts Institute of Technology (#2)",
        ]
        # And it is remembered, so the next rescore does not lose it.
        assert store.scholar_for(result.candidate.id) == record
        assert store.get(result.candidate.id).effective_h_index == 34

    def test_a_stored_record_still_short_of_the_bar_is_asked_about_again(self, tmp_path, store, scorer):
        """An h-index only grows. A register that was below the bar last year may have passed it, and
        a re-ingest is exactly the moment to find out."""
        from cvscan.scholar import ScholarRecord

        path, extractor = self._science_pdf(tmp_path)
        stale = ScholarRecord(
            orcid="0000-0001-8657-1282", name="Doctor Candidate", h_index=12, works=40, citations=99, affiliation=None
        )
        fresh = ScholarRecord(
            orcid="0000-0001-8657-1282", name="Doctor Candidate", h_index=31, works=90, citations=800, affiliation=None
        )
        first = ingest([path], store=store, extractor=extractor, scorer=scorer, lookup_scholar=lambda t, n: stale)[0]
        assert first.candidate.featured_for == []  # 12 is short of the Principal Scientist bar of 30

        again = ingest(
            [path], store=store, extractor=extractor, scorer=scorer, force=True, lookup_scholar=lambda t, n: fresh
        )[0]
        assert again.candidate.effective_h_index == 31
        assert again.candidate.featured_for[0] == "h-index 31 via OpenAlex (Principal Scientist bar: 30)"

    def test_a_cv_that_states_its_own_index_is_not_looked_up(self, tmp_path, store, scorer):
        path, extractor = self._science_pdf(tmp_path)
        extractor.by_stem["doctor"].h_index = 31
        asked = []
        result = ingest(
            [path],
            store=store,
            extractor=extractor,
            scorer=scorer,
            lookup_scholar=lambda text, name: asked.append(name),
        )[0]
        assert asked == []
        assert result.candidate.featured_for == [
            "h-index 31 (Principal Scientist bar: 30)",
            "Massachusetts Institute of Technology (#2)",
        ]

    def test_an_engineering_cv_is_not_looked_up_either(self, tmp_path, store, scorer):
        """Nothing on that ladder turns on an index, so asking would be a request for nothing."""
        path = write_cv_pdf(tmp_path / "eng.pdf", "eng")
        extractor = ScriptedExtractor(by_stem={"eng": make_cv(full_name="An Engineer")})
        asked = []
        ingest(
            [path],
            store=store,
            extractor=extractor,
            scorer=scorer,
            lookup_scholar=lambda text, name: asked.append(name),
        )
        assert asked == []

    def test_a_lookup_that_finds_nothing_still_stores_the_candidate(self, tmp_path, store, scorer):
        """Most ORCIDs are missing from a CV entirely; the candidate is still a candidate."""
        path, extractor = self._science_pdf(tmp_path)
        result = ingest(
            [path], store=store, extractor=extractor, scorer=scorer, lookup_scholar=lambda text, name: None
        )[0]
        assert result.ok and store.count() == 1
        assert result.candidate.featured_for == []  # no index, so not featured -- deliberately

    def test_a_stored_corpus_can_have_its_indexes_filled_in_afterwards(self, tmp_path, store, scorer):
        """Ingest asks about a CV as it lands; this is the other half -- the candidates already in
        the store when the rule that needs an index arrived. A rescore runs it first, because
        rescoring without it would strip the label from candidates one request would have kept."""
        from cvscan.pipeline import lookup_indexes
        from cvscan.scholar import ScholarRecord

        path, extractor = self._science_pdf(tmp_path)
        ingest([path], store=store, extractor=extractor, scorer=scorer)  # no lookup at all
        engineer = write_cv_pdf(tmp_path / "eng.pdf", "eng")
        ingest(
            [engineer],
            store=store,
            extractor=ScriptedExtractor(by_stem={"eng": make_cv(full_name="An Engineer")}),
            scorer=scorer,
        )
        assert [c.featured_for for c in store.iter_candidates() if c.research_role] == [[]]

        record = ScholarRecord(
            orcid="0000-0001-8657-1282", name="Doctor Candidate", h_index=34, works=90, citations=99, affiliation=None
        )
        asked = []

        def lookup(text, name):
            asked.append(name)
            return record

        # The fixture CV has no ORCID in its text, so nothing is asked and nothing is claimed.
        tally = lookup_indexes(store, lookup)
        assert (tally.looked_up, tally.no_orcid, asked) == (0, 1, [])

        # With one on the page, the label lands -- and the engineer is never asked about.
        (doctor,) = [c for c in store.iter_candidates() if c.research_role]
        store.upsert(doctor.model_copy(update={"raw_text": f"{doctor.raw_text}\nORCID 0000-0001-8657-1282"}))
        tally = lookup_indexes(store, lookup)
        assert (tally.looked_up, asked) == (1, ["Doctor Candidate"])
        assert store.get(doctor.id).featured_for[0].startswith("h-index 34 via OpenAlex")

    def test_a_backfill_reaches_a_candidate_a_stale_record_would_have_hidden(self, tmp_path, store, scorer):
        """A row written by an older build can carry a record that is not this candidate's. Judging
        who still needs an index by that row would skip exactly the candidate whose h-index is
        wrong."""
        from cvscan.pipeline import lookup_indexes
        from cvscan.scholar import ScholarRecord

        path, extractor = self._science_pdf(tmp_path)
        first = ingest([path], store=store, extractor=extractor, scorer=scorer)[0]
        # As an older build would have left it: a stranger's index, high enough to clear the bar,
        # written straight into the stored document.
        store.upsert(
            first.candidate.model_copy(
                update={
                    "scholar_h_index": 44,
                    "scholar_source": "OpenAlex",
                    "raw_text": f"{first.candidate.raw_text}\nORCID 0000-0001-8657-1282",
                }
            )
        )
        theirs = ScholarRecord(
            orcid="0000-0001-8657-1282", name="Doctor Candidate", h_index=31, works=90, citations=9, affiliation=None
        )
        tally = lookup_indexes(store, lambda text, name: theirs)
        assert tally.looked_up == 1
        assert store.get(first.candidate.id).effective_h_index == 31

    def test_a_stored_record_naming_someone_else_is_not_carried_forward(self, tmp_path, store, scorer):
        """Records stored before the profile had to be named like the candidate are exactly the ones
        a stranger's h-index could be hiding in, and a rescore or a forced re-ingest would otherwise
        apply one forever."""
        from cvscan.scholar import ScholarRecord

        path, extractor = self._science_pdf(tmp_path)
        first = ingest([path], store=store, extractor=extractor, scorer=scorer)[0]
        store.remember_scholar(
            first.candidate.id,
            ScholarRecord(
                orcid="0000-0001-8657-1282", name="Somebody Else", h_index=44, works=9, citations=9, affiliation=None
            ),
        )

        # Not on a rescore...
        store.rescore(scorer)
        assert store.get(first.candidate.id).effective_h_index is None
        # ...and not on a forced re-extraction either.
        again = ingest([path], store=store, extractor=extractor, scorer=scorer, force=True)[0]
        assert again.candidate.effective_h_index is None
        assert again.candidate.featured_for == []

    def test_a_looked_up_publication_record_survives_re_extraction(self, tmp_path, store, scorer):
        """It was confirmed against an ORCID, not read off the CV, so a new extraction of the same
        document is no reason to forget it -- and the h-index filter reads what it wrote."""
        from cvscan.scholar import ScholarRecord
        from cvscan.search import SearchQuery

        path = write_cv_pdf(tmp_path / "quiet.pdf", "quiet")
        extractor = ScriptedExtractor(by_stem={"quiet": make_cv(full_name="Quiet Author")})
        first = ingest([path], store=store, extractor=extractor, scorer=scorer)[0]
        store.remember_scholar(
            first.candidate.id,
            ScholarRecord(
                orcid="0000-0001-8657-1282",
                # Named like the candidate, or it is not their record -- see the test below.
                name="Quiet Author",
                h_index=21,
                works=57,
                citations=9,
                affiliation=None,
            ),
        )

        again = ingest([path], store=store, extractor=extractor, scorer=scorer, force=True)[0]
        assert again.candidate.effective_h_index == 21
        assert [c.id for c in store.search(SearchQuery(h_index_min=20))] == [first.candidate.id]

    def test_storing_a_document_clears_it_from_the_not_a_cv_ledger(self, tmp_path, store, scorer):
        """A `--force` run is how a misclassification is corrected; the correction has to stick."""
        path = write_cv_pdf(tmp_path / "maybe.pdf", "maybe")
        letter = make_cv(full_name="", education=[], experience=[], document_kind=DocumentKind.cover_letter)
        extractor = ScriptedExtractor(by_stem={"maybe": letter})
        ingest([path], store=store, extractor=extractor, scorer=scorer)
        assert store.skipped_ids()

        extractor.by_stem["maybe"] = make_cv(full_name="Amina Rahman")
        result = ingest([path], store=store, extractor=extractor, scorer=scorer, force=True)[0]
        assert result.ok
        assert store.skipped_ids() == {}
        # And deleting the candidate does not resurrect the old verdict.
        store.delete(result.candidate.id)
        again = ingest([path], store=store, extractor=extractor, scorer=scorer)[0]
        assert again.ok and again.candidate.display_name == "Amina Rahman"

    def test_a_copy_of_a_skipped_document_is_skipped_too(self, tmp_path, store, scorer):
        first = write_cv_pdf(tmp_path / "letter.pdf", "letter")
        second = tmp_path / "letter-copy.pdf"
        second.write_bytes(first.read_bytes())
        transcript = make_cv(full_name="", education=[], experience=[], document_kind=DocumentKind.transcript)
        extractor = ScriptedExtractor(by_stem={"letter": transcript})
        results = ingest([first, second], store=store, extractor=extractor, scorer=scorer)
        # The copy must not be reported as a failure, which is what a mirrored non-result was.
        assert [r.skipped for r in results] == ["a transcript", "a transcript"]
        assert [r.ok for r in results] == [True, True]
        assert store.count() == 0

    def test_a_skipped_document_is_announced_like_any_other_file(self, tmp_path, store, scorer):
        path = write_cv_pdf(tmp_path / "letter.pdf", "letter")
        letter = make_cv(full_name="", education=[], experience=[], document_kind=DocumentKind.cover_letter)
        seen: list[str | None] = []
        ingest(
            [path],
            store=store,
            extractor=ScriptedExtractor(by_stem={"letter": letter}),
            scorer=scorer,
            on_result=lambda r: seen.append(r.skipped),
        )
        # The progress bar counts announcements, so a silent skip would stall it short of 100%.
        assert seen == ["a cover letter"]

    def test_one_bad_file_does_not_stop_the_batch(self, tmp_path, store, scorer):
        files = [write_cv_pdf(tmp_path / f"{n}.pdf", n) for n in ("good", "bad")]
        extractor = ScriptedExtractor(failures={"bad"})
        results = ingest(files, store=store, extractor=extractor, scorer=scorer)
        assert [r.ok for r in results] == [True, False]
        assert "scripted failure" in results[1].error
        assert store.count() == 1

    def test_an_unreadable_pdf_is_reported_not_raised(self, tmp_path, store, scorer):
        broken = tmp_path / "broken.pdf"
        broken.write_text("not a pdf")
        results = ingest([broken], store=store, extractor=ScriptedExtractor(), scorer=scorer)
        assert not results[0].ok
        assert store.count() == 0

    def test_reingesting_unchanged_content_skips_extraction(self, tmp_path, store, scorer):
        pdf = write_cv_pdf(tmp_path / "amina.pdf", "amina")
        extractor = ScriptedExtractor()
        ingest([pdf], store=store, extractor=extractor, scorer=scorer)
        results = ingest([pdf], store=store, extractor=extractor, scorer=scorer)
        assert results[0].unchanged
        assert results[0].candidate is not None
        assert extractor.seen == ["amina"]  # not extracted twice
        assert store.count() == 1

    def test_force_reextracts_known_content(self, tmp_path, store, scorer):
        pdf = write_cv_pdf(tmp_path / "amina.pdf", "amina")
        extractor = ScriptedExtractor()
        ingest([pdf], store=store, extractor=extractor, scorer=scorer)
        results = ingest([pdf], store=store, extractor=extractor, scorer=scorer, force=True)
        assert not results[0].unchanged
        assert extractor.seen == ["amina", "amina"]

    def test_the_same_content_under_two_names_is_extracted_once(self, tmp_path, store, scorer):
        """Duplicates inside one batch must not each pay for an extraction."""
        first = write_cv_pdf(tmp_path / "a.pdf", "amina")
        second = tmp_path / "a-copy.pdf"
        second.write_bytes(first.read_bytes())
        extractor = ScriptedExtractor()
        results = ingest([first, second], store=store, extractor=extractor, scorer=scorer, workers=4)
        assert store.count() == 1
        assert len(extractor.seen) == 1
        assert results[1].unchanged
        assert results[1].candidate is not None  # the duplicate still resolves to the stored record

    def test_a_duplicate_reports_the_failure_of_the_file_it_duplicated(self, tmp_path, store, scorer):
        """Reporting 'unchanged' when the primary failed would claim a CV was ingested."""
        first = write_cv_pdf(tmp_path / "a.pdf", "amina")
        second = tmp_path / "a-copy.pdf"
        second.write_bytes(first.read_bytes())
        extractor = ScriptedExtractor(failures={"a", "a-copy"})
        results = ingest([first, second], store=store, extractor=extractor, scorer=scorer, workers=2)
        assert store.count() == 0
        assert [r.ok for r in results] == [False, False]
        assert all(not r.unchanged for r in results)

    def _copies(self, tmp_path, names: tuple[str, ...]) -> list[Path]:
        """One CV written under several names: byte-identical, different paths."""
        first = write_cv_pdf(tmp_path / f"{names[0]}.pdf", "amina")
        files = [first]
        for name in names[1:]:
            copy = tmp_path / f"{name}.pdf"
            copy.write_bytes(first.read_bytes())
            files.append(copy)
        return files

    def test_three_copies_all_report_the_failure_when_none_can_be_extracted(self, tmp_path, store, scorer):
        files = self._copies(tmp_path, ("a", "b", "c"))
        extractor = ScriptedExtractor(failures={"a", "b", "c"})
        results = ingest(files, store=store, extractor=extractor, scorer=scorer, workers=3)
        assert store.count() == 0
        assert all(not r.ok for r in results)
        assert all("scripted failure" in r.error for r in results)
        # The duplicates say whose failure they inherited, rather than looking self-inflicted.
        assert all("identical to a.pdf" in r.error for r in results[1:])

    def test_a_copy_that_can_be_extracted_rescues_the_document(self, tmp_path, store, scorer):
        """The copies of one CV differ in what sits beside them: `b.pdf.cv.json` may exist where
        `a.pdf.cv.json` does not, and under `--backend sidecar` that is the only extraction there
        is. Failing both files while a valid one lies next to the second is a lost CV."""
        files = self._copies(tmp_path, ("a", "b"))
        extractor = ScriptedExtractor(failures={"a"})
        results = ingest(files, store=store, extractor=extractor, scorer=scorer, workers=2)
        assert [r.ok for r in results] == [True, True]
        assert store.count() == 1
        # Recorded against the path the batch treats as this document, not the copy that answered.
        assert next(store.iter_candidates()).source_path == str(files[0])
        assert results[1].duplicate_of == files[0]

    def test_the_copy_holding_a_cached_extraction_is_tried_first(self, tmp_path, store, scorer):
        """Three copies, and only the third has a readable `.cv.json` beside it.

        Tried in the order they were listed, the batch would give up before reaching it -- so the
        order is by what is cached, not by filename. Runs through the real sidecar extractor, which
        is the thing that makes one copy readable and the others not.
        """
        files = self._copies(tmp_path, ("a", "b", "c"))
        sidecar_path(files[2]).write_text(make_cv(full_name="Amina Rahman").model_dump_json(), encoding="utf-8")
        extractor = build_extractor(Backend.sidecar)
        results = ingest(files, store=store, extractor=extractor, scorer=scorer, workers=3)
        assert [r.ok for r in results] == [True, True, True]
        assert store.count() == 1
        stored = next(store.iter_candidates())
        assert stored.cv.full_name == "Amina Rahman"
        # Still recorded against the path the batch treats as this document.
        assert stored.source_path == str(files[0])

    def test_an_unusable_cached_copy_does_not_hide_a_usable_one(self, tmp_path, store, scorer):
        """Reading a `.cv.json` costs a file open, so a corrupt one must not spend the budget."""
        files = self._copies(tmp_path, ("a", "b", "c"))
        sidecar_path(files[1]).write_text("{not json", encoding="utf-8")
        sidecar_path(files[2]).write_text(make_cv(full_name="Amina Rahman").model_dump_json(), encoding="utf-8")
        results = ingest(files, store=store, extractor=build_extractor(Backend.sidecar), scorer=scorer, workers=3)
        assert [r.ok for r in results] == [True, True, True]
        assert next(store.iter_candidates()).cv.full_name == "Amina Rahman"

    def test_a_cached_copy_spares_the_extractor_entirely(self, tmp_path, store, scorer):
        """In `auto` mode the point of reading the cache first is the call that is never made."""
        files = self._copies(tmp_path, ("a", "b"))
        sidecar_path(files[1]).write_text(make_cv(full_name="Amina Rahman").model_dump_json(), encoding="utf-8")
        inner = ScriptedExtractor()
        results = ingest(
            files,
            store=store,
            extractor=SidecarExtractor(inner=inner, write=False),
            scorer=scorer,
            workers=2,
        )
        assert [r.ok for r in results] == [True, True]
        assert inner.seen == []  # the cached copy answered; nothing was sent to the model
        assert next(store.iter_candidates()).cv.full_name == "Amina Rahman"

    def test_a_failure_is_reported_against_the_path_the_batch_names(self, tmp_path, store, scorer):
        """A copy's error would read as a problem with a file the user was never told about."""
        files = self._copies(tmp_path, ("a", "b"))
        results = ingest(files, store=store, extractor=ScriptedExtractor(failures={"a", "b"}), scorer=scorer, workers=2)
        assert "a.pdf" in results[0].error and "b.pdf" not in results[0].error

    def test_the_retry_across_copies_is_bounded_when_none_is_cached(self, tmp_path, store, scorer):
        """Otherwise fifty copies of one CV would turn one API outage into fifty calls."""
        files = self._copies(tmp_path, ("a", "b", "c"))
        extractor = ScriptedExtractor(failures={"a", "b"})
        results = ingest(files, store=store, extractor=extractor, scorer=scorer, workers=3)
        assert store.count() == 0
        assert all(not r.ok for r in results)
        assert sorted(extractor.seen) == ["a", "b"]  # "c" was never asked for

    def test_three_copies_of_a_good_file_all_resolve_to_the_stored_record(self, tmp_path, store, scorer):
        first = write_cv_pdf(tmp_path / "a.pdf", "amina")
        for name in ("b", "c"):
            (tmp_path / f"{name}.pdf").write_bytes(first.read_bytes())
        extractor = ScriptedExtractor()
        results = ingest(sorted(tmp_path.glob("*.pdf")), store=store, extractor=extractor, scorer=scorer, workers=3)
        assert store.count() == 1
        assert len(extractor.seen) == 1
        assert all(r.ok and r.candidate is not None for r in results)

    def test_an_unexpected_extractor_failure_is_isolated(self, tmp_path, store, scorer):
        """A malformed CV that raises something unforeseen must not abort a 500-file batch."""

        @dataclass
        class Exploding:
            name: str = "exploding"

            def extract(self, doc: PdfDocument) -> ExtractedCV:
                if doc.path.stem == "bad":
                    raise ZeroDivisionError("something unforeseen")
                return make_cv(full_name=doc.path.stem)

        files = [write_cv_pdf(tmp_path / f"{n}.pdf", n) for n in ("good", "bad")]
        results = ingest(files, store=store, extractor=Exploding(), scorer=scorer)
        assert [r.ok for r in results] == [True, False]
        assert "ZeroDivisionError" in results[1].error
        assert store.count() == 1

    def test_the_raw_text_is_indexed_for_search(self, tmp_path, store, scorer):
        pdf = write_cv_pdf(tmp_path / "amina.pdf", "Amina Rahman")
        ingest([pdf], store=store, extractor=ScriptedExtractor(), scorer=scorer)
        assert len(store.search(SearchQuery(q="curriculum"))) == 1

    def test_the_callback_never_reports_a_duplicate_before_its_primary_settles(self, tmp_path, store, scorer):
        """A console line saying 'unchanged' cannot be retracted, so it must not be printed
        until the file it duplicates has actually succeeded or failed."""
        first = write_cv_pdf(tmp_path / "a.pdf", "amina")
        copy = tmp_path / "b.pdf"
        copy.write_bytes(first.read_bytes())
        seen: list[tuple[str, bool, bool]] = []
        ingest(
            [first, copy],
            store=store,
            extractor=ScriptedExtractor(failures={"a", "b"}),
            scorer=scorer,
            workers=2,
            on_result=lambda r: seen.append((r.path.stem, r.ok, r.unchanged)),
        )
        assert sorted(seen) == [("a", False, False), ("b", False, False)]

    def test_a_duplicate_is_announced_right_after_the_file_it_duplicates(self, tmp_path, store, scorer):
        """Progress output should not hold a duplicate back behind unrelated slow files."""
        first = write_cv_pdf(tmp_path / "a.pdf", "amina")
        copy = tmp_path / "b.pdf"
        copy.write_bytes(first.read_bytes())
        others = [write_cv_pdf(tmp_path / f"z{i}.pdf", f"person {i}") for i in range(4)]
        order: list[str] = []
        ingest(
            [first, copy, *others],
            store=store,
            extractor=ScriptedExtractor(),
            scorer=scorer,
            workers=1,
            on_result=lambda r: order.append(r.path.stem),
        )
        assert order.index("b") == order.index("a") + 1

    def test_every_file_is_announced_exactly_once(self, tmp_path, store, scorer):
        first = write_cv_pdf(tmp_path / "a.pdf", "amina")
        for name in ("b", "c"):
            (tmp_path / f"{name}.pdf").write_bytes(first.read_bytes())
        good = write_cv_pdf(tmp_path / "d.pdf", "other")
        announced: list[str] = []
        paths = [first, tmp_path / "b.pdf", tmp_path / "c.pdf", good]
        results = ingest(
            paths,
            store=store,
            extractor=ScriptedExtractor(),
            scorer=scorer,
            workers=4,
            on_result=lambda r: announced.append(r.path.stem),
        )
        assert sorted(announced) == ["a", "b", "c", "d"]
        assert [r.path.stem for r in results] == ["a", "b", "c", "d"]

    def test_the_same_path_listed_twice_is_extracted_once(self, tmp_path, store, scorer):
        pdf = write_cv_pdf(tmp_path / "a.pdf", "amina")
        extractor = ScriptedExtractor()
        announced: list[str] = []
        results = ingest(
            [pdf, pdf],
            store=store,
            extractor=extractor,
            scorer=scorer,
            on_result=lambda r: announced.append(r.path.stem),
        )
        assert len(extractor.seen) == 1
        assert announced == ["a"]
        assert len(results) == 2 and all(r.ok for r in results)

    def test_a_duplicate_of_an_already_stored_file_resolves_from_the_store(self, tmp_path, store, scorer):
        first = write_cv_pdf(tmp_path / "a.pdf", "amina")
        ingest([first], store=store, extractor=ScriptedExtractor(), scorer=scorer)
        copy = tmp_path / "b.pdf"
        copy.write_bytes(first.read_bytes())
        results = ingest([first, copy], store=store, extractor=ScriptedExtractor(), scorer=scorer, workers=2)
        assert all(r.unchanged and r.candidate is not None for r in results)

    def test_the_callback_sees_every_result(self, tmp_path, store, scorer):
        files = [write_cv_pdf(tmp_path / f"{n}.pdf", n) for n in ("a", "b")]
        seen: list[str] = []
        ingest(
            files,
            store=store,
            extractor=ScriptedExtractor(),
            scorer=scorer,
            on_result=lambda r: seen.append(r.path.stem),
        )
        assert sorted(seen) == ["a", "b"]

    def test_an_unreadable_file_is_reported_without_reading_the_others_twice(self, tmp_path, store, scorer):
        good = write_cv_pdf(tmp_path / "good.pdf", "good")
        missing = tmp_path / "gone.pdf"
        results = ingest([good, missing], store=store, extractor=ScriptedExtractor(), scorer=scorer)
        assert results[0].ok
        assert not results[1].ok
        assert store.count() == 1

    def test_results_stay_in_input_order_despite_unordered_completion(self, tmp_path, store, scorer):
        files = [write_cv_pdf(tmp_path / f"{n}.pdf", n) for n in ("d", "c", "b", "a")]
        results = ingest(files, store=store, extractor=ScriptedExtractor(), scorer=scorer, workers=4)
        assert [r.path.stem for r in results] == ["d", "c", "b", "a"]

    def test_a_success_is_only_announced_once_it_is_stored(self, tmp_path, store, scorer):
        """ "ok" must not outrun the database, or a crash later leaves a false report behind."""
        pdf = write_cv_pdf(tmp_path / "a.pdf", "amina")
        counts: list[int] = []
        ingest(
            [pdf],
            store=store,
            extractor=ScriptedExtractor(),
            scorer=scorer,
            on_result=lambda r: counts.append(store.count()),
        )
        assert counts == [1]

    def test_a_write_failure_becomes_that_files_error_not_a_crash(self, tmp_path, store, scorer):
        import sqlite3

        files = [write_cv_pdf(tmp_path / f"{n}.pdf", n) for n in ("a", "b")]
        calls = {"n": 0}
        real_upsert = store.upsert

        def flaky(candidate, **kw):
            calls["n"] += 1
            if calls["n"] == 1:
                raise sqlite3.OperationalError("database is locked")
            return real_upsert(candidate, **kw)

        store.upsert = flaky
        results = ingest(files, store=store, extractor=ScriptedExtractor(), scorer=scorer, workers=1)
        assert sum(1 for r in results if not r.ok) == 1
        assert any("could not be stored" in (r.error or "") for r in results)
        assert store.count() == 1

    def test_a_large_batch_is_written_as_it_goes(self, tmp_path, store, scorer):
        files = [write_cv_pdf(tmp_path / f"cv{i}.pdf", f"person {i}") for i in range(60)]
        results = ingest(files, store=store, extractor=ScriptedExtractor(), scorer=scorer, workers=8)
        assert all(r.ok for r in results)
        assert store.count() == 60

    def test_a_scanned_pdf_is_indexed_from_the_transcript(self, tmp_path, store, scorer):
        """The PDF has no text layer, so the extractor's transcript is what makes it findable."""
        scanned = tmp_path / "scan.pdf"
        page = canvas.Canvas(str(scanned))
        page.rect(40, 700, 200, 100)  # ink, no text layer
        page.save()
        cv = make_cv(full_name="Scanned Person", transcript="Led the Arabic speech recognition programme")
        ingest(
            [scanned],
            store=store,
            extractor=ScriptedExtractor(by_stem={"scan": cv}),
            scorer=scorer,
        )
        assert len(store.search(SearchQuery(q="speech recognition"))) == 1

    def test_a_sparse_text_layer_does_not_beat_the_transcript(self, tmp_path, store, scorer):
        """A page of header scraps is not a searchable copy of the CV, which is why the
        transcript was requested; indexing the scraps instead would lose the body."""
        sparse = tmp_path / "sparse.pdf"
        page = canvas.Canvas(str(sparse))
        page.drawString(40, 820, "Page 1 of 3")  # a scrap, below MIN_CHARS_PER_PAGE
        page.save()
        cv = make_cv(full_name="Sparse Person", transcript="Led the Arabic speech recognition programme")
        ingest(
            [sparse],
            store=store,
            extractor=ScriptedExtractor(by_stem={"sparse": cv}),
            scorer=scorer,
        )
        assert len(store.search(SearchQuery(q="speech recognition"))) == 1

    def test_a_real_text_layer_is_preferred_over_a_transcript(self, tmp_path, store, scorer):
        """When the PDF has real text, that is the faithful copy; a transcript is a paraphrase risk."""
        pdf = write_cv_pdf(tmp_path / "full.pdf", "Amina Rahman")
        cv = make_cv(full_name="Amina Rahman", transcript="something the model rewrote")
        ingest([pdf], store=store, extractor=ScriptedExtractor(by_stem={"full": cv}), scorer=scorer)
        stored = next(store.iter_candidates())
        assert "curriculum vitae" in stored.raw_text
        assert "rewrote" not in stored.raw_text

    def test_provenance_is_recorded(self, tmp_path, store, scorer):
        pdf = write_cv_pdf(tmp_path / "amina.pdf", "amina")
        ingest([pdf], store=store, extractor=ScriptedExtractor(), scorer=scorer)
        candidate = next(store.iter_candidates())
        assert candidate.extraction_model == "scripted"
        assert candidate.source_path == str(pdf)
        assert candidate.source_pages == 1


class TestUnchangedMeansItIsReallyThere:
    """`known_ids()` is a snapshot; another process can delete a candidate mid-batch."""

    def test_a_candidate_deleted_mid_batch_is_ingested_rather_than_skipped(self, tmp_path, store, scorer, monkeypatch):
        """Otherwise the caller is told "already in the store" and the CV is quietly dropped."""
        pdf = write_cv_pdf(tmp_path / "amina.pdf", "Amina Rahman")
        extractor = ScriptedExtractor(by_stem={"amina": make_cv()})
        first = ingest([pdf], store=store, extractor=extractor, scorer=scorer)
        candidate_id = first[0].candidate.id

        # Another process deletes it after the batch has taken its snapshot of known ids.
        store.delete(candidate_id)
        monkeypatch.setattr(store, "known_ids", lambda: {candidate_id})
        again = ingest([pdf], store=store, extractor=extractor, scorer=scorer)

        assert again[0].ok
        assert again[0].unchanged is False
        assert store.get(candidate_id) is not None

    def test_a_candidate_that_is_still_there_is_reported_unchanged(self, tmp_path, store, scorer):
        pdf = write_cv_pdf(tmp_path / "amina.pdf", "Amina Rahman")
        extractor = ScriptedExtractor(by_stem={"amina": make_cv()})
        ingest([pdf], store=store, extractor=extractor, scorer=scorer)
        again = ingest([pdf], store=store, extractor=extractor, scorer=scorer)

        assert again[0].unchanged is True
        assert again[0].candidate is not None
        assert extractor.seen == ["amina"]  # and it was not extracted twice


class TestKeepingOriginals:
    """Callers that ingest a copy -- uploads -- hold the only PDF, so the store keeps one."""

    def test_the_pdf_is_kept_for_the_candidate(self, tmp_path, store, scorer):
        pdf = write_cv_pdf(tmp_path / "amina.pdf", "Amina Rahman")
        extractor = ScriptedExtractor(by_stem={"amina": make_cv()})
        results = ingest([pdf], store=store, extractor=extractor, scorer=scorer, keep_originals=True)

        kept = store.original(results[0].candidate.id)
        assert kept is not None
        assert kept.read_bytes() == pdf.read_bytes()

    def test_nothing_is_kept_by_default(self, tmp_path, store, scorer):
        """A directory ingest already has the file where it was; a second copy earns nothing."""
        pdf = write_cv_pdf(tmp_path / "amina.pdf", "Amina Rahman")
        extractor = ScriptedExtractor(by_stem={"amina": make_cv()})
        results = ingest([pdf], store=store, extractor=extractor, scorer=scorer)

        assert store.original(results[0].candidate.id) is None

    def test_re_uploading_a_known_cv_restores_a_missing_copy(self, tmp_path, store, scorer):
        """The case a reviewer meets: a CV ingested before the store kept copies, or whose copy
        was lost. Re-uploading it is `unchanged`, and the UI says to do exactly that."""
        pdf = write_cv_pdf(tmp_path / "amina.pdf", "Amina Rahman")
        extractor = ScriptedExtractor(by_stem={"amina": make_cv()})
        first = ingest([pdf], store=store, extractor=extractor, scorer=scorer)
        candidate_id = first[0].candidate.id
        assert store.original(candidate_id) is None

        again = ingest([pdf], store=store, extractor=extractor, scorer=scorer, keep_originals=True)
        assert again[0].unchanged is True
        assert store.original(candidate_id) is not None

    def test_a_copy_that_is_already_there_is_not_rewritten(self, tmp_path, store, scorer):
        pdf = write_cv_pdf(tmp_path / "amina.pdf", "Amina Rahman")
        extractor = ScriptedExtractor(by_stem={"amina": make_cv()})
        results = ingest([pdf], store=store, extractor=extractor, scorer=scorer, keep_originals=True)
        kept = store.original(results[0].candidate.id)
        stamped = kept.stat().st_mtime_ns

        ingest([pdf], store=store, extractor=extractor, scorer=scorer, keep_originals=True)
        assert kept.stat().st_mtime_ns == stamped

    def test_the_kept_copy_is_the_document_the_record_came_from(self, tmp_path, store, scorer):
        """It is named by candidate id, which is the PDF's hash, so this has to hold."""
        import hashlib

        pdf = write_cv_pdf(tmp_path / "amina.pdf", "Amina Rahman")
        extractor = ScriptedExtractor(by_stem={"amina": make_cv()})
        results = ingest([pdf], store=store, extractor=extractor, scorer=scorer, keep_originals=True)

        candidate = results[0].candidate
        assert hashlib.sha256(store.original(candidate.id).read_bytes()).hexdigest() == candidate.id


class TestReviewingStoredCandidates:
    """Records ingested before the assessment and questions existed can gain them in place."""

    def _finish(self, calls: list[str] | None = None):
        def finish(cv, doc, *, today=None):
            if calls is not None:
                calls.append(doc.path.name)
            return cv.model_copy(update={"analysis": "Written later.", "interview_questions": ["Why?"]})

        return finish

    def _stored(self, store, scorer, tmp_path, **cv_overrides):
        pdf = write_cv_pdf(tmp_path / "amina.pdf", "Amina Rahman")
        candidate = scorer.build(candidate_id="a1", source_path=str(pdf), cv=make_cv(**cv_overrides), source_pages=1)
        store.upsert(candidate)
        return candidate

    def test_it_writes_what_is_missing(self, tmp_path, store, scorer):
        self._stored(store, scorer, tmp_path)
        assert review(store, self._finish()) == 1

        reviewed_cv = store.get("a1").cv
        assert reviewed_cv.analysis == "Written later."
        assert reviewed_cv.interview_questions == ["Why?"]

    def test_a_candidate_that_has_both_is_skipped(self, tmp_path, store, scorer):
        self._stored(store, scorer, tmp_path, analysis="Already there.", interview_questions=["Kept?"])
        calls: list[str] = []
        assert review(store, self._finish(calls)) == 0
        assert calls == []

    def test_it_uses_the_kept_original_when_the_path_is_gone(self, tmp_path, store, scorer):
        """An upload: the path it was read from never existed on this machine."""
        pdf = write_cv_pdf(tmp_path / "upload.pdf", "Uploaded Person")
        digest = hashlib.sha256(pdf.read_bytes()).hexdigest()
        candidate = scorer.build(candidate_id=digest, source_path="upload:cv.pdf", cv=make_cv(), source_pages=1)
        store.upsert(candidate)
        store.keep_original(candidate.id, pdf)

        assert review(store, self._finish()) == 1
        assert store.get(digest).cv.analysis == "Written later."

    def test_a_candidate_with_no_document_left_is_skipped(self, store, scorer):
        """Nothing to read, so nothing to write about -- and the pass is worth running again."""
        store.upsert(scorer.build(candidate_id="gone", source_path="upload:missing.pdf", cv=make_cv()))
        assert review(store, self._finish()) == 0
        assert store.count() == 1

    def test_it_does_not_rescore(self, tmp_path, store, scorer):
        """Rescoring here would leave the candidates this pass touched measured against a
        different day and different weights from the rest of the store."""
        original = self._stored(store, scorer, tmp_path)
        review(store, self._finish())

        after = store.get("a1")
        assert after.scored_as_of == original.scored_as_of
        assert after.years_experience == original.years_experience
        assert after.experience_score.total == original.experience_score.total

    def test_the_questions_are_written_for_the_position_the_record_claims(self, tmp_path, store, scorer):
        """Not the one it has grown into since: the tag and the questions must agree."""
        seen: list[date] = []

        def finish(cv, doc, *, today=None):
            seen.append(today)
            return cv.model_copy(update={"analysis": "x", "interview_questions": ["y?"]})

        stored = self._stored(store, scorer, tmp_path)
        review(store, finish)
        assert seen == [stored.scored_as_of]

    def test_the_scores_and_provenance_survive(self, tmp_path, store, scorer):
        original = self._stored(store, scorer, tmp_path)
        review(store, self._finish())

        after = store.get("a1")
        assert after.ingested_at == original.ingested_at
        assert after.education_score.total == original.education_score.total
        assert after.source_path == original.source_path

    def test_a_step_that_changes_nothing_writes_nothing(self, tmp_path, store, scorer):
        self._stored(store, scorer, tmp_path)
        assert review(store, lambda cv, doc, *, today=None: cv) == 0


class TestRescore:
    def test_rescoring_applies_new_weights_without_re_extracting(self, tmp_path, store, scorer):
        pdf = write_cv_pdf(tmp_path / "amina.pdf", "amina")
        extractor = ScriptedExtractor(
            by_stem={"amina": make_cv(education=[make_education(institution="MIT", gpa_value=2.0, gpa_scale=4.0)])}
        )
        ingest([pdf], store=store, extractor=extractor, scorer=scorer)
        before = next(store.iter_candidates()).education_score.total

        from cvscan.scoring import Scorer

        gpa_heavy = Scorer(weights=Weights(institution=0.1, gpa=0.8, degree_level=0.1), today=scorer.today)
        assert rescore(store, gpa_heavy) == 1
        assert next(store.iter_candidates()).education_score.total != before
        assert extractor.seen == ["amina"]  # extraction was not repeated

    def test_rescoring_an_empty_store_is_a_no_op(self, store):
        assert rescore(store) == 0

    def test_rescoring_keeps_the_original_ingestion_time(self, store, scorer, tmp_path):
        """A rescore is not a new ingestion; restamping it would be false provenance."""
        pdf = write_cv_pdf(tmp_path / "amina.pdf", "amina")
        ingest([pdf], store=store, extractor=ScriptedExtractor(by_stem={"amina": make_cv()}), scorer=scorer)
        first = next(store.iter_candidates()).ingested_at

        assert rescore(store) == 1
        assert next(store.iter_candidates()).ingested_at == first

    def test_rescoring_rebuilds_index_rows_a_rule_change_made_stale(self, store, scorer, tmp_path):
        """A row written before `is_current` was normalized still says a finished role is current.

        Reads re-validate, so the stored document itself normalizes; the index columns the
        filters and sorts read do not, and neither do the scores derived from the old reading.
        Rebuilding both is what `rescore` is for -- it is the upgrade step, not a no-op.
        """
        pdf = write_cv_pdf(tmp_path / "stale.pdf", "stale")
        cv = make_cv(experience=[make_role(start="2019-01", end="2024-03")])
        ingest([pdf], store=store, extractor=ScriptedExtractor(by_stem={"stale": cv}), scorer=scorer)

        # Simulate the pre-normalization row: contradictory index column, contradictory document.
        with store.connect() as conn:
            conn.execute("UPDATE experience SET is_current = 1")
            conn.execute("UPDATE candidates SET doc = REPLACE(doc, '\"is_current\":false', '\"is_current\":true')")
        assert len(store.search(SearchQuery(current_role_only=True))) == 1  # the stale filter hit

        assert rescore(store) == 1
        assert store.search(SearchQuery(current_role_only=True)) == []


class TestRescoringAfterRankingChanges:
    def test_a_replacement_ranking_table_changes_scores(self, tmp_path, store, scorer, monkeypatch):
        pdf = write_cv_pdf(tmp_path / "a.pdf", "a")
        extractor = ScriptedExtractor(
            by_stem={"a": make_cv(education=[make_education(institution="Local Tech Institute")])}
        )
        ingest([pdf], store=store, extractor=extractor, scorer=scorer)
        assert next(store.iter_candidates()).best_world_rank is None

        table = tmp_path / "ranks.tsv"
        table.write_text("3\tLocal Tech Institute\tQatar\tLTI\n", encoding="utf-8")
        from cvscan.scoring import Scorer

        assert rescore(store, Scorer(today=scorer.today, rankings_path=str(table))) == 1
        assert next(store.iter_candidates()).best_world_rank == 3


def test_store_is_usable_from_a_fresh_path(tmp_path):
    """The store creates its own file and parent directory."""
    store = Store(tmp_path / "nested" / "dir" / "cvscan.db")
    assert store.count() == 0
    assert store.path.exists()
