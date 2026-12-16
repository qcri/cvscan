"""Candidates like this one: what gets embedded, what gets scored, and why."""

from __future__ import annotations

import json
import urllib.error

import pytest

from cvscan.models import Discipline, Sector
from cvscan.similar import (
    BATCH,
    WEIGHTS,
    Embedder,
    EmbeddingUnavailable,
    Match,
    Vector,
    card_hash,
    commonplace_skills,
    cosine,
    pack,
    profile_card,
    rank,
    shared_skills,
    unpack,
    vectors_for,
)
from cvscan.store import Store

from .conftest import TODAY, make_cv, make_education, make_role


def a_candidate(candidate_id: str = "a1", **cv: object):
    """One scored candidate, built from the fields a profile card is made of."""
    from cvscan.scoring import Scorer

    built = make_cv(
        full_name=cv.pop("full_name", "Amina Rahman"),
        education=cv.pop("education", [make_education(institution="MIT", discipline=Discipline.computing)]),
        experience=cv.pop("experience", [make_role(employer="Northwind", title="Research Scientist")]),
        **cv,
    )
    return Scorer(today=TODAY).build(candidate_id=candidate_id, source_path=f"/cvs/{candidate_id}.pdf", cv=built)


class TestWhatGetsEmbedded:
    """Not the CV. Two CVs written from one Word template look more alike than two careers do."""

    def test_the_card_describes_the_professional_not_the_document(self):
        candidate = a_candidate(
            skills=["PyTorch", "Arabic NLP", "Kubernetes"],
            languages=["Arabic", "English"],
            analysis="An NLP researcher working on Arabic language models.",
        )
        card = profile_card(candidate)
        assert "Research Scientist" in card
        assert "computing" in card
        assert "PyTorch, Arabic NLP, Kubernetes" in card
        assert "An NLP researcher" in card
        assert "Stage:" in card and "doctorate" not in card.split("Stage:")[1].split("\n")[0].replace("degree ", "")

    def test_years_go_in_as_words_because_a_number_means_nothing_to_an_embedding(self):
        """8 and 9 are close, 8 and 18 are not, and a vector has no idea. The arithmetic is scored
        separately; the card says what a person would say."""
        junior = a_candidate(experience=[make_role(employer="X", start="2025-01", is_current=True)])
        senior = a_candidate(experience=[make_role(employer="X", start="2006-01", is_current=True)])
        assert "just starting out" in profile_card(junior)
        assert "fifteen years or more" in profile_card(senior)

    def test_the_employer_is_described_by_what_it_does_not_by_its_name(self):
        """For "another one like this", where somebody worked is mostly incidental; what the place
        does is the signal. The name is kept for the explanation instead."""
        candidate = a_candidate(experience=[make_role(employer="Some Obscure GmbH", sector=Sector.academia)])
        card = profile_card(candidate)
        assert "academia" in card
        assert "Some Obscure GmbH" not in card

    def test_a_thin_record_still_makes_a_card(self):
        """A CV with almost nothing extracted must not produce an empty vector input."""
        card = profile_card(a_candidate(education=[], experience=[], skills=[], analysis=None))
        assert card.strip()
        assert "Role: not stated" in card

    def test_the_hash_changes_with_the_record_the_model_and_the_service(self):
        """A model upgraded in place behind one URL is a different space wearing the old name."""
        card = profile_card(a_candidate())
        assert card_hash(card, "model-a", "http://one") == card_hash(card, "model-a", "http://one")
        assert card_hash(card, "model-a", "http://one") != card_hash(card, "model-b", "http://one")
        assert card_hash(card, "model-a", "http://one") != card_hash(card, "model-a", "http://two")
        assert card_hash(card, "model-a", "http://one") != card_hash(card + " more", "model-a", "http://one")


class TestScoring:
    def _pair(self, **other: object):
        return a_candidate("a1"), a_candidate("b2", **other)

    def test_shared_skills_are_reported_in_the_subject_s_own_words(self):
        one, other = self._pair(skills=["pytorch", "Docker"])
        one = a_candidate("a1", skills=["PyTorch", "Kubernetes", "Docker"])
        assert shared_skills(one, other) == ["PyTorch", "Docker"]

    def test_a_skill_everybody_claims_is_not_evidence(self):
        """A shared "Microsoft Office" where four in five CVs claim it says nothing about either."""
        crowd = [a_candidate(f"c{index}", skills=["Microsoft Office", "Email"]) for index in range(20)]
        crowd.append(a_candidate("rare", skills=["Microsoft Office", "Kubernetes"]))
        everyday = commonplace_skills(crowd)
        assert "microsoft office" in everyday
        assert "kubernetes" not in everyday

    def test_a_small_store_has_no_commonplace_skills(self):
        """With nine candidates there is no telling a common skill from a coincidence."""
        assert commonplace_skills([a_candidate(f"c{index}", skills=["Python"]) for index in range(9)]) == frozenset()

    def test_the_score_is_the_three_parts_and_nothing_else(self):
        one = a_candidate("a1", skills=["PyTorch"])
        other = a_candidate("b2", skills=["PyTorch"])
        vectors = {"a1": [1.0, 0.0], "b2": [1.0, 0.0]}
        match = rank(one, [other], vectors)[0]
        assert match.meaning == 1.0
        # 0.6 * 1.0 meaning + 0.25 * (1 shared skill / 8) + 0.15 * shape
        assert 0.6 < match.score <= sum(WEIGHTS.values())

    def test_a_missing_vector_does_not_stop_an_answer(self):
        """A store part-way through embedding should still answer, with the toolkit and the shape of
        the career carrying the weight."""
        one, other = self._pair(skills=["PyTorch", "NLP"])
        one = a_candidate("a1", skills=["PyTorch", "NLP"])
        matches = rank(one, [other], {})
        assert matches and matches[0].meaning == 0.0
        assert matches[0].score > 0, "shared skills and shape still count"

    def test_two_ladders_do_not_share_their_rungs(self):
        """Flattening both tracks into one numbering put the first rung of each at position zero, so
        a Research Assistant and a Scientist read as the same rung. They are the first step of two
        different careers, not one. `_rung_distance` reads nothing but `fits_roles`."""
        from types import SimpleNamespace

        from cvscan.models import Role
        from cvscan.similar import INCOMPARABLE, _rung_distance

        def standing(*roles: Role):
            return SimpleNamespace(fits_roles=list(roles))

        assert _rung_distance(standing(Role.scientist), standing(Role.research_assistant)) == INCOMPARABLE
        assert _rung_distance(standing(Role.scientist), standing(Role.scientist)) == 0
        assert _rung_distance(standing(Role.scientist), standing(Role.senior_scientist)) == 1
        assert _rung_distance(standing(Role.research_assistant), standing(Role.software_engineer)) == 1
        assert _rung_distance(standing(), standing(Role.scientist)) == INCOMPARABLE

    def test_a_rung_is_only_shared_when_it_really_is(self):
        """The reason named the subject's own rung whatever the other candidate fit."""
        from cvscan.models import ROLE_LABELS
        from cvscan.similar import _shape

        one, other = a_candidate("a1"), a_candidate("b2")
        _, reasons = _shape(one, other)
        rung = next((reason for reason in reasons if reason.kind == "rung"), None)
        if rung is not None and rung.detail.startswith("both fit "):
            named = rung.detail.replace("both fit ", "")
            assert named in {ROLE_LABELS[role] for role in one.fits_roles}
            assert named in {ROLE_LABELS[role] for role in other.fits_roles}

    def test_a_career_apart_is_held_against_a_match(self):
        """A graduate of three years and a professor of twenty-four share a field and a toolkit.
        Rewarding closeness without penalising distance made seniority invisible between them."""
        from cvscan.similar import _shape

        graduate = a_candidate("a1", experience=[make_role(employer="X", start="2024-01", is_current=True)])
        professor = a_candidate("b2", experience=[make_role(employer="Y", start="2003-01", is_current=True)])
        peer = a_candidate("c3", experience=[make_role(employer="Z", start="2023-06", is_current=True)])
        far, reasons = _shape(graduate, professor)
        near, _ = _shape(graduate, peer)
        assert near > far, "the peer is the better match"
        assert any(reason.weight < 0 for reason in reasons), "and the gap is one of the reasons why"
        assert any("against" in reason.detail for reason in reasons)

    def test_a_candidate_is_never_similar_to_themselves(self):
        one = a_candidate("a1")
        assert rank(one, [one, a_candidate("b2")], {"a1": [1.0], "b2": [1.0]})[0].candidate.id == "b2"

    def test_the_reasons_name_what_agreed(self):
        one = a_candidate("a1", skills=["PyTorch", "NLP", "CUDA"])
        other = a_candidate("b2", skills=["PyTorch", "NLP", "CUDA"])
        match = rank(one, [other], {})[0]
        kinds = {reason.kind for reason in match.reasons}
        assert "skills" in kinds and "field" in kinds
        assert "3 shared skills" in match.why
        assert "PyTorch" in match.why

    def test_results_come_back_best_first_and_capped(self):
        one = a_candidate("a1", skills=["PyTorch"])
        others = [a_candidate(f"b{index}", skills=["PyTorch"] if index < 3 else ["Welding"]) for index in range(6)]
        matches = rank(one, others, {}, limit=3)
        assert len(matches) == 3
        assert [match.score for match in matches] == sorted((m.score for m in matches), reverse=True)


class TestWhenNothingIsReallySimilar:
    """A ranked list always has a first row, and saying "these are similar" about a corpus that holds
    nobody similar is how a reviewer ends up reading four engineers because they asked about one
    linguist."""

    def test_a_weak_best_match_is_marked_as_one(self):
        from cvscan.similar import WEAK_MATCH

        one = a_candidate("a1", skills=["Arabic NLP"])
        stranger = a_candidate("b2", skills=["Welding"], education=[], experience=[])
        match = rank(one, [stranger], {})[0]
        assert match.score < WEAK_MATCH
        assert match.weak

    def test_a_real_match_is_not(self):
        one = a_candidate("a1", skills=["PyTorch", "NLP", "CUDA", "Transformers"])
        other = a_candidate("b2", skills=["PyTorch", "NLP", "CUDA", "Transformers"])
        match = rank(one, [other], {"a1": [1.0, 0.0], "b2": [1.0, 0.0]})[0]
        assert not match.weak


class TestVectorsFromTwoSpaces:
    """A store part-way through a change of model holds two spaces at once."""

    def test_only_vectors_of_the_subject_s_width_are_compared(self):
        """A cosine across two spaces is not a small number, it is a meaningless one."""
        one = a_candidate("a1")
        old_space = a_candidate("b2")
        same_space = a_candidate("c3")
        vectors = {"a1": [1.0, 0.0], "b2": [1.0, 0.0, 0.0], "c3": [0.0, 1.0]}
        by_id = {match.candidate.id: match for match in rank(one, [old_space, same_space], vectors)}
        assert by_id["b2"].meaning == 0.0, "a different width takes no part"
        assert by_id["c3"].meaning == 0.0, "orthogonal, but genuinely compared"

    def test_a_service_that_answers_two_widths_at_once_is_refused(self, monkeypatch):
        import json as jsonlib

        class Reply:
            def read(self):
                return jsonlib.dumps(
                    {
                        "data": [
                            {"index": 0, "object": "embedding", "embedding": [1.0, 2.0]},
                            {"index": 1, "object": "embedding", "embedding": [1.0]},
                        ]
                    }
                ).encode()

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

        monkeypatch.setattr("urllib.request.urlopen", lambda request, timeout=0: Reply())
        with pytest.raises(EmbeddingUnavailable, match="dimensions"):
            Embedder(endpoint="http://x/v1/embeddings", model="m")(["one", "two"])


class TestCosine:
    def test_identical_vectors_are_one(self):
        assert cosine([1.0, 2.0, 3.0], [1.0, 2.0, 3.0]) == pytest.approx(1.0)

    def test_orthogonal_vectors_are_zero(self):
        assert cosine([1.0, 0.0], [0.0, 1.0]) == pytest.approx(0.0)

    def test_a_length_mismatch_is_not_a_similarity(self):
        """Two models' vectors do not live in the same space; comparing them is confident nonsense."""
        assert cosine([1.0, 2.0], [1.0, 2.0, 3.0]) == 0.0

    def test_an_empty_vector_does_not_divide_by_zero(self):
        assert cosine([0.0, 0.0], [1.0, 1.0]) == 0.0


class TestPacking:
    def test_a_vector_survives_the_round_trip(self):
        values = [0.1, -0.25, 3.5, 0.0]
        restored = unpack(pack(values))
        assert restored == pytest.approx(values, abs=1e-6)

    def test_a_realistic_vector_is_ten_kilobytes(self):
        """float32 is precision enough for a cosine, and a corpus of these has to fit in a page."""
        assert len(pack([0.01] * 2560)) == 2560 * 4


class TestAskingForVectors:
    def _service(self, answered: dict, status: int = 200):
        class Reply:
            def __init__(self):
                self._payload = json.dumps(answered).encode()

            def read(self):
                return self._payload

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

        def opened(request, timeout=0):
            if status != 200:
                raise urllib.error.HTTPError(request.full_url, status, "no", {}, None)
            return Reply()

        return opened

    def test_the_vector_field_is_read_the_way_the_service_names_it(self, monkeypatch):
        """vLLM answers OpenAI-shaped but names the field after the object it says it is."""
        monkeypatch.setattr(
            "urllib.request.urlopen",
            self._service({"data": [{"object": "embedding", "embedding": [0.5, 0.5]}]}),
        )
        assert Embedder(endpoint="http://x/v1/embeddings", model="m")(["one"]) == [[0.5, 0.5]]

    def test_answers_are_reassembled_by_index_not_by_arrival(self):
        """An OpenAI-shaped reply may come back out of order. Reassembled by position, one candidate
        would get another's vector -- silently, and wrongly, for good."""
        import json as jsonlib

        class Reply:
            def read(self):
                return jsonlib.dumps(
                    {
                        "data": [
                            {"index": 1, "object": "embedding", "embedding": [2.0]},
                            {"index": 0, "object": "embedding", "embedding": [1.0]},
                        ]
                    }
                ).encode()

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

        import urllib.request

        original = urllib.request.urlopen
        urllib.request.urlopen = lambda request, timeout=0: Reply()
        try:
            assert Embedder(endpoint="http://x/v1/embeddings", model="m")(["first", "second"]) == [[1.0], [2.0]]
        finally:
            urllib.request.urlopen = original

    def test_a_service_that_refuses_says_so(self, monkeypatch):
        monkeypatch.setattr("urllib.request.urlopen", self._service({}, status=503))
        with pytest.raises(EmbeddingUnavailable, match="503"):
            Embedder(endpoint="http://x/v1/embeddings", model="m")(["one"])

    def test_a_short_answer_is_refused_rather_than_misaligned(self, monkeypatch):
        """Two texts and one vector back would silently give the second candidate the first's."""
        monkeypatch.setattr(
            "urllib.request.urlopen", self._service({"data": [{"object": "embedding", "embedding": [1.0]}]})
        )
        with pytest.raises(EmbeddingUnavailable, match="1 vectors for 2"):
            Embedder(endpoint="http://x/v1/embeddings", model="m")(["one", "two"])

    def test_nothing_is_asked_for_nothing(self, monkeypatch):
        def refuse(*args, **kwargs):
            raise AssertionError("the service was called for an empty list")

        monkeypatch.setattr("urllib.request.urlopen", refuse)
        assert Embedder()([]) == []

    @pytest.mark.parametrize("settings", [{}, {"endpoint": "http://x/v1/embeddings"}, {"model": "m"}])
    def test_an_unconfigured_service_says_what_to_set(self, monkeypatch, settings):
        """No default service: a vector is only comparable with ones from the same model."""
        monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: pytest.fail("no service is configured"))
        embedder = Embedder(**settings)
        assert not embedder.configured
        with pytest.raises(EmbeddingUnavailable, match="CVSCAN_EMBED_URL and CVSCAN_EMBED_MODEL"):
            embedder(["one"])


class TestWhoNeedsAVector:
    def _embed(self, seen: list[list[str]]):
        def embed(texts):
            seen.append(list(texts))
            return [[float(len(text))] for text in texts]

        return embed

    def test_only_what_is_missing_is_computed(self):
        seen: list[list[str]] = []
        people = [a_candidate("a1"), a_candidate("b2")]
        held = {
            "a1": Vector("a1", "m", card_hash(profile_card(people[0]), "m"), [1.0], "then"),
        }
        fresh = vectors_for(people, held, self._embed(seen), model="m")
        assert [one.candidate_id for one in fresh] == ["b2"]
        assert len(seen[0]) == 1, "the one that already had a current vector was not sent"

    def test_a_changed_record_is_recomputed(self):
        seen: list[list[str]] = []
        person = a_candidate("a1", skills=["PyTorch"])
        held = {"a1": Vector("a1", "m", "a-hash-from-an-older-record", [1.0], "then")}
        assert [one.candidate_id for one in vectors_for([person], held, self._embed(seen), model="m")] == ["a1"]

    def test_a_change_of_model_invalidates_everything(self):
        """Vectors from two models do not live in the same space, so mixing them would rank nonsense
        confidently."""
        seen: list[list[str]] = []
        person = a_candidate("a1")
        held = {"a1": Vector("a1", "old-model", card_hash(profile_card(person), "old-model"), [1.0], "then")}
        assert vectors_for([person], held, self._embed(seen), model="new-model")

    def test_nothing_to_do_asks_for_nothing(self):
        seen: list[list[str]] = []
        person = a_candidate("a1")
        held = {"a1": Vector("a1", "m", card_hash(profile_card(person), "m"), [1.0], "then")}
        assert vectors_for([person], held, self._embed(seen), model="m") == []
        assert seen == [], "the service was not called at all"

    def test_a_corpus_is_sent_in_batches(self):
        seen: list[list[str]] = []
        people = [a_candidate(f"c{index}") for index in range(BATCH + 3)]
        vectors_for(people, {}, self._embed(seen), model="m")
        assert [len(batch) for batch in seen] == [BATCH, 3]

    def test_progress_is_reported_per_batch(self):
        told: list[tuple[int, int]] = []
        people = [a_candidate(f"c{index}") for index in range(BATCH + 1)]
        vectors_for(people, {}, self._embed([]), model="m", on_progress=lambda done, total: told.append((done, total)))
        assert told[-1] == (BATCH + 1, BATCH + 1)


class TestKeepingVectors:
    def _stored(self, store: Store, candidate_id: str = "a1") -> None:
        store.upsert(a_candidate(candidate_id))

    def test_a_vector_survives_the_round_trip_through_the_store(self, tmp_path):
        store = Store(tmp_path / "s.db")
        self._stored(store)
        store.remember_vectors([Vector("a1", "m", "hash", [0.25, -0.5], "now")])
        held = store.vectors()["a1"]
        assert held.model == "m" and held.text_hash == "hash"
        assert held.values == pytest.approx([0.25, -0.5])
        assert held.dimensions == 2

    def test_a_second_vector_replaces_the_first(self):
        """One vector per candidate: an old one beside a new one would be two of the same person."""
        import tempfile
        from pathlib import Path

        store = Store(Path(tempfile.mkdtemp()) / "s.db")
        self._stored(store)
        store.remember_vectors([Vector("a1", "m", "one", [1.0], "then")])
        store.remember_vectors([Vector("a1", "m", "two", [2.0], "now")])
        assert store.vectors()["a1"].text_hash == "two"
        assert len(store.vectors()) == 1

    def test_a_rescore_does_not_throw_the_corpus_of_vectors_away(self, tmp_path):
        """Every candidate rewrite is a delete and a reinsert; a cascade would cost the whole corpus
        half a minute of embedding for a change that may not have touched the profile at all."""
        store = Store(tmp_path / "s.db")
        person = a_candidate("a1")
        store.upsert(person)
        store.remember_vectors([Vector("a1", "m", "hash", [1.0], "now")])
        store.upsert(person)
        assert "a1" in store.vectors()

    def test_deleting_a_candidate_takes_their_vector(self, tmp_path):
        store = Store(tmp_path / "s.db")
        self._stored(store)
        store.remember_vectors([Vector("a1", "m", "hash", [1.0], "now")])
        store.delete("a1")
        assert store.vectors() == {}

    def test_vectors_can_be_asked_for_by_id(self, tmp_path):
        store = Store(tmp_path / "s.db")
        for candidate_id in ("a1", "b2", "c3"):
            self._stored(store, candidate_id)
            store.remember_vectors([Vector(candidate_id, "m", "hash", [1.0], "now")])
        assert sorted(store.vectors(["a1", "c3"])) == ["a1", "c3"]

    def test_a_change_of_model_can_be_wiped_in_one_go(self, tmp_path):
        store = Store(tmp_path / "s.db")
        self._stored(store)
        store.remember_vectors([Vector("a1", "m", "hash", [1.0], "now")])
        assert store.forget_vectors() == 1
        assert store.vectors() == {}

    def test_storing_nothing_is_not_an_error(self, tmp_path):
        assert Store(tmp_path / "s.db").remember_vectors([]) == 0


def test_a_match_describes_itself_even_with_no_reasons():
    """A neighbour with nothing nameable in common still has to render."""
    assert Match(a_candidate(), 0.4, 0.4, []).why == "similar profile"
