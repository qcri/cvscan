"""Deciding what kind of engineer somebody is, so a shortlist can leave out the kinds it is not
hiring. The judgement is the model's; these are the properties that make it safe to filter on."""

from __future__ import annotations

from pathlib import Path

from cvscan.focus import FIELD_LABELS, FIELD_MEANINGS, FieldOfWork, Focus, classify, described
from cvscan.scoring import Scorer
from cvscan.store import Store

from .conftest import TODAY, make_cv, make_role


def a_candidate(**cv_fields):
    return Scorer(today=TODAY).build(candidate_id="a1", source_path="/cvs/a.pdf", cv=make_cv(**cv_fields))


class TestTheVocabulary:
    def test_every_field_has_a_name_and_a_meaning(self):
        """A value the picker cannot label is one a reviewer cannot choose, and a value the prompt
        does not define is one the model has to guess at."""
        assert set(FIELD_LABELS) == set(FieldOfWork)
        assert set(FIELD_MEANINGS) == set(FieldOfWork)


class TestWhatTheModelIsShown:
    def test_the_record_is_what_decides_it_not_the_document(self):
        """No PDF is reopened: the headline, the roles and the skills already say what the work is,
        which is what makes this cheap enough to run over a whole corpus."""
        one = a_candidate(
            headline="RF Engineer & Data Analyst",
            experience=[make_role(title="RF Planning Engineer", employer="Peninsula Telecom")],
            skills=["5G", "Python"],
        )
        shown = described(one)
        assert "RF Engineer & Data Analyst" in shown
        assert "RF Planning Engineer" in shown
        assert "5G" in shown

    def test_contact_details_are_not_sent(self):
        """The judgement does not need them, so they are not handed to a model that has no use for
        them -- the same reasoning that keeps them out of `cvquery`."""
        one = a_candidate(email="someone@example.com", phone="+974 5555 0000")
        shown = described(one)
        assert "someone@example.com" not in shown
        assert "5555" not in shown


class TestClassifying:
    def test_the_judgement_comes_back_with_its_reason(self):
        asked: list[str] = []

        def judge(prompt: str) -> Focus:
            asked.append(prompt)
            return Focus(field=FieldOfWork.networking, because="Every role is RF planning.")

        found = classify(a_candidate(), judge=judge)
        assert found is not None
        assert found.field is FieldOfWork.networking
        assert found.because
        assert asked, "the record was not shown to the judge"

    def test_a_model_that_cannot_be_reached_leaves_the_candidate_unjudged(self):
        """None, not an exception: one bad call must not end a pass over three hundred records, and
        an unjudged candidate is kept by the filter rather than hidden."""

        def judge(prompt: str) -> Focus:
            raise RuntimeError("the endpoint is down")

        assert classify(a_candidate(), judge=judge) is None


class TestKeepingIt:
    def test_a_judgement_is_replaced_rather_than_versioned(self, tmp_path: Path):
        """It is a reading of a record, not a judgement about a moment in the world -- two of them
        would only be two runs of the same question."""
        store = Store(tmp_path / "x.db")
        store.upsert(a_candidate())
        store.remember_focus("a1", Focus(field=FieldOfWork.networking, because="RF."))
        store.remember_focus("a1", Focus(field=FieldOfWork.ai, because="Actually trains models."))
        kept = store.focus_for("a1")
        assert kept is not None and kept.field is FieldOfWork.ai
        assert store.focus_counts() == {"ai": 1}

    def test_a_judgement_about_nobody_is_never_written(self, tmp_path: Path):
        store = Store(tmp_path / "x.db")
        assert store.remember_focus("no-such-candidate", Focus(field=FieldOfWork.ai, because="x")) is False

    def test_a_value_a_later_build_wrote_reads_as_unjudged(self, tmp_path: Path):
        """Unknown is nearer the truth than a wrong label, and it leaves the row for a build that
        understands it rather than discarding it."""
        store = Store(tmp_path / "x.db")
        store.upsert(a_candidate())
        store.remember_focus("a1", Focus(field=FieldOfWork.ai, because="x"))
        with store.connect() as conn:
            conn.execute("UPDATE focus SET field = 'quantum_alchemy' WHERE candidate_id = 'a1'")
        assert store.focus_for("a1") is None

    def test_only_the_unjudged_are_waiting(self, tmp_path: Path):
        store = Store(tmp_path / "x.db")
        store.upsert(a_candidate())
        assert store.unjudged_candidates() == ["a1"]
        store.remember_focus("a1", Focus(field=FieldOfWork.ai, because="x"))
        assert store.unjudged_candidates() == []


class TestThePass:
    def test_it_judges_only_what_nobody_has_judged(self, tmp_path: Path):
        """Running it twice over an unchanged record spends a call to arrive where it already was."""
        from cvscan.pipeline import decide_fields

        store = Store(tmp_path / "x.db")
        store.upsert(a_candidate())
        calls: list[str] = []

        def judge(prompt: str) -> Focus:
            calls.append(prompt)
            return Focus(field=FieldOfWork.ai, because="Trains models.")

        assert decide_fields(store, judge=judge) == (1, 0)
        assert decide_fields(store, judge=judge) == (0, 0)
        assert len(calls) == 1
        assert decide_fields(store, judge=judge, again=True) == (1, 0)
        assert len(calls) == 2

    def test_one_unreachable_call_does_not_end_the_pass(self, tmp_path: Path):
        from cvscan.pipeline import decide_fields

        store = Store(tmp_path / "x.db")
        scorer = Scorer(today=TODAY)
        for cid in ("a1", "b1", "c1"):
            store.upsert(scorer.build(candidate_id=cid, source_path=f"/cvs/{cid}.pdf", cv=make_cv()))
        seen: list[str] = []

        def judge(prompt: str) -> Focus:
            seen.append(prompt)
            if len(seen) == 2:
                raise RuntimeError("the endpoint blinked")
            return Focus(field=FieldOfWork.ai, because="Trains models.")

        decided, failed = decide_fields(store, judge=judge)
        assert (decided, failed) == (2, 1)
        assert len(store.unjudged_candidates()) == 1, "the one that failed is still waiting"


class TestALongReasonIsTrimmedNotRefused:
    """A `max_length` here cost one candidate in ten their judgement: the model wrote a sentence a
    few characters over, pydantic rejected the whole answer, and the candidate stayed unjudged."""

    def test_a_reason_that_runs_long_is_shortened_and_kept(self):
        from cvscan.focus import MOST_OF_A_REASON

        one = Focus(field=FieldOfWork.networking, because="Every role is RF planning. " * 40)
        assert len(one.because) == MOST_OF_A_REASON
        assert one.because.endswith("…")
        assert one.field is FieldOfWork.networking, "the judgement survives its own explanation"

    def test_a_short_reason_is_left_exactly_as_written(self):
        one = Focus(field=FieldOfWork.ai, because="Trains models.")
        assert one.because == "Trains models."


class TestCountingOnlyWhatWasStored:
    def test_a_candidate_deleted_mid_call_is_not_reported_as_decided(self, tmp_path: Path):
        """`remember_focus` writes nothing for a candidate who has gone. Counting it as decided
        tells an operator the pass covered somebody it did not, and drops them from the retry."""
        from cvscan.pipeline import decide_fields

        store = Store(tmp_path / "x.db")
        store.upsert(a_candidate())

        def judge(prompt: str) -> Focus:
            # Exactly the race: the record goes while the model is still thinking about it.
            store.delete("a1")
            return Focus(field=FieldOfWork.ai, because="Trains models.")

        assert decide_fields(store, judge=judge) == (0, 1)
        assert store.focus_counts() == {}


class TestAJudgementThatHasGoneStale:
    """Re-extracting a CV can change what the record says. A judgement made from the old reading
    must not go on excluding somebody the CV no longer describes."""

    def _scored(self, **cv_fields):
        return Scorer(today=TODAY).build(candidate_id="a1", source_path="/cvs/a.pdf", cv=make_cv(**cv_fields))

    def test_a_re_extraction_that_changes_the_record_forgets_the_judgement(self, tmp_path: Path):
        from cvscan.focus import fingerprint

        store = Store(tmp_path / "x.db")
        store.upsert(self._scored(headline="RF Engineer"))
        store.remember_focus("a1", Focus(field=FieldOfWork.networking, because="RF."), fingerprint(store.get("a1")))
        assert store.focus_counts() == {"networking": 1}

        store.upsert(self._scored(headline="AI researcher, computer vision"))
        assert store.focus_counts() == {}, "the old reading is still excluding them"

    def test_a_re_ingest_of_the_same_record_keeps_it(self, tmp_path: Path):
        """Most re-ingests are the same bytes. Throwing the judgement away each time would spend a
        call per candidate to arrive back where it was."""
        from cvscan.focus import fingerprint

        store = Store(tmp_path / "x.db")
        store.upsert(self._scored(headline="RF Engineer"))
        store.remember_focus("a1", Focus(field=FieldOfWork.networking, because="RF."), fingerprint(store.get("a1")))
        store.upsert(self._scored(headline="RF Engineer"))
        assert store.focus_counts() == {"networking": 1}

    def test_the_search_never_sees_a_stale_row(self, tmp_path: Path):
        """Which is why the row is dropped when the record changes rather than filtered at query
        time: the filter would otherwise have to re-read every record to answer one page."""
        from cvscan.focus import fingerprint
        from cvscan.search import SearchQuery

        store = Store(tmp_path / "x.db")
        store.upsert(self._scored(headline="RF Engineer"))
        store.remember_focus("a1", Focus(field=FieldOfWork.networking, because="RF."), fingerprint(store.get("a1")))
        assert store.count_matching(SearchQuery(exclude_fields=[FieldOfWork.networking])) == 0
        store.upsert(self._scored(headline="AI researcher, computer vision"))
        assert store.count_matching(SearchQuery(exclude_fields=[FieldOfWork.networking])) == 1
