"""Looking up a publication record: only ever by an identifier, never by a name."""

from __future__ import annotations

import io
import json
import urllib.error
from datetime import UTC, datetime

import pytest

from cvscan.scholar import (
    ScholarRecord,
    ScholarUnavailable,
    by_orcid,
    for_text,
    names_agree,
    orcids_in,
    valid_orcid,
    works_of,
)

#: A real ORCID's shape, and the shape of what OpenAlex answers with.
ORCID = "0000-0001-8657-1282"


def author_payload(**overrides):
    author = {
        "display_name": "Abdul Jabbar",
        "works_count": 57,
        "cited_by_count": 1879,
        "summary_stats": {"h_index": 21},
        "last_known_institutions": [{"display_name": "Pakistan Institute of Nuclear Science and Technology"}],
    }
    return {"results": [author | overrides]}


class TestOrcidChecksum:
    """The last digit is a checksum, which is what makes a match a fact rather than a guess."""

    @pytest.mark.parametrize("identifier", [ORCID, "0000-0002-1825-0097", "0000-0002-1694-233X"])
    def test_a_real_orcid_passes(self, identifier):
        assert valid_orcid(identifier)

    @pytest.mark.parametrize(
        "identifier",
        [
            "0000-0001-8657-1283",  # one digit out
            "0000-0001-8657-128",  # too short
            "1234-5678-9012-3456",  # right shape, wrong checksum
            "",
            "not-an-orcid-at-all",
        ],
    )
    def test_anything_else_fails(self, identifier):
        assert not valid_orcid(identifier)


class TestFindingOrcids:
    def test_it_reads_them_bare_and_from_urls(self):
        text = f"ORCID: {ORCID}\nProfile: https://orcid.org/0000-0002-1825-0097"
        assert orcids_in(text) == [ORCID, "0000-0002-1825-0097"]

    def test_a_phone_number_of_the_same_shape_is_not_an_orcid(self):
        """A CV is full of sixteen-digit strings; the checksum is what separates them."""
        assert orcids_in("tel 0300-1234-5678-9012, fax 0300-1234-5678-9013") == []

    def test_the_same_orcid_twice_is_one(self):
        assert orcids_in(f"{ORCID} ... and again {ORCID}") == [ORCID]

    def test_no_text_is_no_orcids(self):
        assert orcids_in("") == []
        assert orcids_in(None) == []


class TestTheOrcidHasToBeTheirs:
    """A CV carries other people's ORCIDs: coauthors in the publication list, a supervisor in the
    references. Taking one of those would put a stranger's h-index on this candidate's shortlist."""

    def test_a_coauthors_orcid_is_not_the_candidates(self):
        asked = []

        def fetch(url):
            asked.append(url)
            return author_payload(display_name="Someone Else Entirely")

        assert by_orcid(ORCID, fetch=fetch) is not None  # the identifier resolves...
        assert for_text(f"ORCID {ORCID}", "Abdul Jabbar", fetch=fetch) is None  # ...to another person

    def test_the_candidates_own_orcid_is_taken(self):
        record = for_text(f"ORCID: {ORCID}", "Abdul Jabbar", fetch=lambda url: author_payload())
        assert record is not None and record.h_index == 21

    def test_two_orcids_that_could_both_be_theirs_settle_nothing(self):
        """On a common name a coauthor can pass the name check too, and taking the first would let
        the order they appear in decide whose h-index goes on the shortlist."""
        namesake = "0000-0002-1825-0097"
        record = for_text(
            f"{ORCID} and {namesake}", "Abdul Jabbar", fetch=lambda url: author_payload(display_name="Abdul Jabbar")
        )
        assert record is None

    def test_it_walks_past_the_wrong_person_to_the_right_one(self):
        """The publication list comes first on many CVs; the candidate's own line comes later."""
        theirs = "0000-0002-1825-0097"

        def fetch(url):
            name = "Abdul Jabbar" if theirs in url else "A Coauthor"
            return author_payload(display_name=name)

        record = for_text(f"coauthor {ORCID}, and mine {theirs}", "Abdul Jabbar", fetch=fetch)
        assert record is not None and record.name == "Abdul Jabbar"

    @pytest.mark.parametrize(
        ("cv_name", "profile_name"),
        [
            ("Mohammed A. Al-Sayed", "M. Al Sayed"),
            ("Showkat Ahmad Dar", "S. A. Dar"),
            ("José Álvarez", "Jose Alvarez"),
            ("abdul jabbar", "Abdul Jabbar"),
        ],
    )
    def test_a_name_written_differently_still_agrees(self, cv_name, profile_name):
        """One shared word is enough: word order, initials, diacritics and middle names all vary,
        and a false rejection quietly costs a real candidate their label."""
        assert names_agree(cv_name, profile_name)

    @pytest.mark.parametrize(
        ("cv_name", "profile_name"),
        [
            ("D'Arcy Jones", "Darcy Jones"),
            ("O’Brien Smith", "Obrien Smith"),
            ("Mohammed Al-Sayed", "Mohammed Alsayed"),
            ("Jean-Pierre Dubois", "Jean Pierre Dubois"),
            ("Łukasz Kowalski", "Lukasz Kowalski"),
            ("Søren Nielsen", "Soren Nielsen"),
            ("Beatriz Muñoz", "Beatriz Munoz"),
            # Whichever dash or apostrophe the PDF's font happened to carry.
            ("Mohammed Al\u2010Sayed", "Mohammed Alsayed"),
            ("Jean\u2013Pierre Dubois", "Jean Pierre Dubois"),
            ("O\u02bcBrien Smith", "Obrien Smith"),
            # A given name written apart on the CV and joined by the register.
            ("Mi Na Park", "Mi-Na Park"),
            ("Li Wei", "Li-Wei"),
        ],
    )
    def test_a_name_the_register_spells_differently_still_agrees(self, cv_name, profile_name):
        """Apostrophes close up, a hyphenated part counts both ways, and Latin letters that carry no
        combining mark still fold. Getting any of these wrong costs a real candidate their label,
        which on this ladder is their Featured badge."""
        assert names_agree(cv_name, profile_name)

    def test_but_joining_syllables_does_not_join_two_different_people(self):
        assert not names_agree("Mi Na Park", "Ji Su Park")
        assert not names_agree("Li Wei", "Wei Zhang")

    def test_two_letters_in_common_is_not_agreement(self):
        assert not names_agree("Al Farsi", "Di Marco")

    def test_a_shared_surname_alone_is_not_enough(self):
        """Khan, Ali and Ahmed are the commonest surnames there are, and a coauthor's ORCID sitting
        in a publication list would otherwise take one of them as proof."""
        assert not names_agree("Sara Khan", "Imran Khan")
        assert not names_agree("John Smith", "Alice Smith")

    @pytest.mark.parametrize(("cv_name", "profile_name"), [("Li He", "Li He"), ("Ng An", "An Ng"), ("李明", "李明")])
    def test_a_name_made_only_of_short_words_is_still_matchable(self, cv_name, profile_name):
        """Otherwise a scientist called Li He is unmatchable however exactly the profile agrees, and
        a real candidate is denied a label by a heuristic meant to stop "Al" matching "Al"."""
        assert names_agree(cv_name, profile_name)

    def test_but_short_words_still_have_to_agree(self):
        assert not names_agree("Li He", "Xu Wu")
        assert not names_agree("Li He", "Li Wang")

    @pytest.mark.parametrize(
        ("cv_name", "profile_name", "same"),
        [
            ("Li Wei", "Li Wei", True),
            ("Li Wei", "Wei Zhang", False),  # the surname is dropped as too short; one word is left
            ("Ng Jun", "Jun Tan", False),
            ("Mohammed Al-Sayed", "Mohammed Sayed", True),  # a register dropping a particle
        ],
    )
    def test_a_two_letter_name_part_is_a_name_part_not_an_initial(self, cv_name, profile_name, same):
        """ "Li" and "Ng" are surnames. They are too short to be evidence on their own, and dropping
        them would leave a single shared word to carry a match a coauthor could pass."""
        assert names_agree(cv_name, profile_name) is same

    def test_it_stops_asking_once_two_could_be_theirs(self):
        """A publication list can hold dozens of identifiers, and two is already no answer."""
        asked = []

        def fetch(url):
            asked.append(url)
            return author_payload(display_name="Abdul Jabbar")

        page = " ".join(["0000-0001-8657-1282", "0000-0002-1825-0097", "0000-0002-1694-233X"])
        assert for_text(page, "Abdul Jabbar", fetch=fetch) is None
        assert len(asked) == 2  # the third was not worth a request

    def test_a_truncated_candidate_name_does_not_take_the_first_namesake(self):
        """The one-word relaxation is for a *register* answering with initials, not for a CV whose
        name came out as "Khan": that would take the first coauthor called Imran Khan."""
        assert not names_agree("Khan", "Imran Khan")
        assert not names_agree("Jabbar", "Abdul Jabbar")
        # A one-word name on both sides is a whole name matching a whole name.
        assert names_agree("Sukarno", "Sukarno")

    def test_a_short_name_against_a_longer_one_is_not_a_match(self):
        """A CV whose name came out as "Li" must not take the first coauthor called Wei Li: one short
        fragment is the weakest evidence there is, and the harm is a stranger's h-index."""
        assert not names_agree("Li", "Wei Li")
        assert not names_agree("Wei Li", "Li")

    def test_with_no_name_to_compare_the_lookup_fails_closed(self):
        """An ORCID from a publication list would otherwise be accepted on trust -- and the rule
        this feeds says an h-index that cannot be established is no h-index at all."""
        assert not names_agree(None, "Abdul Jabbar")
        assert not names_agree("", "Abdul Jabbar")
        assert not names_agree("Abdul Jabbar", "")
        assert for_text(f"ORCID {ORCID}", None, fetch=lambda url: author_payload()) is None


class TestLookup:
    def test_it_asks_about_the_identifier_and_nothing_else(self):
        """Filtered on the ORCID rather than searched by name: the answer is the right person or
        nobody. Twenty-five profiles carry one candidate's name."""
        asked = []

        def fetch(url):
            asked.append(url)
            return author_payload()

        record = by_orcid(ORCID, fetch=fetch, mailto="me@example.org")
        assert f"orcid%3A{ORCID}" in asked[0] or f"orcid:{ORCID}" in asked[0]
        assert "search=" not in asked[0]
        assert "me%40example.org" in asked[0]
        assert record == ScholarRecord(
            orcid=ORCID,
            name="Abdul Jabbar",
            h_index=21,
            works=57,
            citations=1879,
            affiliation="Pakistan Institute of Nuclear Science and Technology",
            source="OpenAlex",
        )

    def test_an_orcid_the_register_does_not_know_is_no_record(self):
        assert by_orcid(ORCID, fetch=lambda url: {"results": []}) is None

    def test_an_invalid_orcid_is_never_sent(self):
        """Nothing to gain from asking, and the checksum already says it is not an identifier."""

        def fetch(url):
            raise AssertionError("should not have been called")

        assert by_orcid("1234-5678-9012-3456", fetch=fetch) is None

    def test_a_register_that_cannot_be_reached_is_not_a_person_without_papers(self):
        """The two answers look identical in a tally and mean opposite things: "OpenAlex has never
        heard of them" is about the candidate, and "OpenAlex is down" is about the afternoon. What
        to do about the second belongs to the caller -- an ingest carries on, a backfill stops --
        and it cannot decide if this hands back the same None for both."""

        def fetch(url):
            raise urllib.error.URLError("network down")

        with pytest.raises(ScholarUnavailable):
            by_orcid(ORCID, fetch=fetch)

    def test_a_reply_that_will_not_parse_is_the_same_kind_of_failure(self):
        def fetch(url):
            raise json.JSONDecodeError("nope", "", 0)

        with pytest.raises(ScholarUnavailable):
            by_orcid(ORCID, fetch=fetch)

    def test_a_register_that_simply_does_not_know_them_is_no_record(self):
        assert by_orcid(ORCID, fetch=lambda url: {"results": []}) is None

    def test_missing_statistics_read_as_zero_rather_than_crashing(self):
        record = by_orcid(ORCID, fetch=lambda url: author_payload(summary_stats={}, last_known_institutions=[]))
        assert record is not None
        assert record.h_index == 0
        assert record.affiliation is None


def author_page(orcid=ORCID, name="Doctor Candidate", h_index=11, works=36, citations=254, counts=None, topics=None):
    return {
        "results": [
            {
                "display_name": name,
                "orcid": f"https://orcid.org/{orcid}",
                "summary_stats": {"h_index": h_index},
                "works_count": works,
                "cited_by_count": citations,
                "last_known_institutions": [{"display_name": "A University"}],
                "counts_by_year": (
                    counts if counts is not None else [{"year": 2025, "works_count": 3, "cited_by_count": 40}]
                ),
                "topics": [{"display_name": one} for one in (topics or ["Combustion and Detonation Processes"])],
            }
        ]
    }


def work_page(*works, total=None):
    return {"meta": {"count": len(works) if total is None else total}, "results": list(works)}


def a_work(title="A paper", year=2024, cites=35, kind="article", venue="Building and Environment", authors=3, mine=0):
    return {
        "title": title,
        "publication_year": year,
        "cited_by_count": cites,
        "type": kind,
        "doi": "https://doi.org/10.1/x",
        "primary_location": {"source": {"display_name": venue}},
        "authorships": [
            {
                "author_position": ["first", "middle", "last"][min(position, 2)] if position == mine else "middle",
                "author": {"orcid": f"https://orcid.org/{ORCID}" if position == mine else None},
            }
            for position in range(authors)
        ],
        "abstract_inverted_index": {"We": [0], "measured": [1], "things": [2]},
        "topics": [{"display_name": "Combustion"}],
    }


class TestTheWorkItself:
    """The three publications a reviewer will actually read, and how they were chosen."""

    def test_the_most_cited_come_first(self):
        asked = []

        def fetch(url):
            asked.append(url)
            return work_page(a_work(title="Cited", cites=35), a_work(title="Less", cites=21))

        from cvscan.scholar import BY_CITATIONS, works_for

        top, how = works_for(ORCID, fetch=fetch)
        assert how == BY_CITATIONS
        assert [one.title for one in top] == ["Cited", "Less"]
        assert "sort=cited_by_count%3Adesc" in asked[0]
        assert len(asked) == 1, "the register was asked twice for a record that was already cited"

    def test_a_record_nobody_has_cited_falls_back_to_the_newest(self):
        """An early career, or a year of preprints. Ordering by a column that is entirely zero
        returns whatever the register happened to store, which is not "their best work"."""
        from cvscan.scholar import BY_RECENCY, works_for

        asked = []

        def fetch(url):
            asked.append(url)
            return work_page(a_work(title="Newest", cites=0, year=2026, kind="preprint"))

        top, how = works_for(ORCID, fetch=fetch)
        assert how == BY_RECENCY
        # And re-ordered in hand rather than asked for again. Against a register that meters a
        # daily allowance, a second request to rearrange three rows already fetched is a request
        # that some later candidate in the batch does not get to make.
        assert len(asked) == 1
        assert [one.title for one in top] == ["Newest"]

    def test_a_work_carries_what_it_takes_to_judge_it(self):
        """A citation count on its own says nothing: the year, the venue, the kind of work and
        where the candidate stands in the author list are what make it mean something."""
        from cvscan.scholar import works_for

        top, _ = works_for(ORCID, fetch=lambda url: work_page(a_work(authors=6, mine=0)))
        (one,) = top
        assert (one.year, one.citations, one.kind) == (2024, 35, "article")
        assert (one.venue, one.authors, one.position) == ("Building and Environment", 6, "first")
        assert one.abstract == "We measured things"
        assert one.age == max(datetime.now(UTC).year - 2024, 0)

    def test_an_abstract_nobody_licensed_is_absent_rather_than_guessed(self):
        from cvscan.scholar import works_for

        page = a_work()
        page["abstract_inverted_index"] = None
        top, _ = works_for(ORCID, fetch=lambda url: work_page(page))
        assert top[0].abstract == ""

    def test_nothing_is_looked_up_without_a_real_identifier(self):
        """The rule the whole module rests on: an ORCID that fails its own checksum is a number
        somebody typed, and no request is made about it."""
        from cvscan.scholar import published_for, works_for

        def refuse(url):
            raise AssertionError("the register was asked about an identifier that is not one")

        assert works_for("0000-0000-0000-0000", fetch=refuse) == ((), "citations")
        assert published_for("no identifiers on this CV at all", "A Name", fetch=refuse) is None

    def test_papers_are_not_attributed_on_a_matching_name(self):
        """`published_for` inherits the h-index rule rather than restating it: the ORCID is on the
        CV, and the profile behind it has to be named like the candidate. Attributing somebody
        else's papers would be a worse mistake than attributing their h-index."""
        from cvscan.scholar import published_for

        def fetch(url):
            if "/authors" in url:
                return author_page(name="Somebody Else Entirely")
            raise AssertionError("works were fetched for a profile that is not this candidate")

        assert published_for(f"ORCID {ORCID}", "Doctor Candidate", fetch=fetch) is None


class TestTheShapeOfACareer:
    """A citation count cannot tell a record that is accelerating from one that stopped in 2019."""

    def test_output_by_year_says_which(self):
        from cvscan.scholar import trajectory_for

        counts = [
            {"year": 2019, "works_count": 7, "cited_by_count": 81},
            {"year": 2026, "works_count": 1, "cited_by_count": 1},
            {"year": 2025, "works_count": 7, "cited_by_count": 8},
        ]

        def fetch(url):
            return {"meta": {"count": 0}, "results": []} if "is_retracted" in url else author_page(counts=counts)

        run = trajectory_for(ORCID, fetch=fetch)
        assert run.by_year[0][0] == 2026, "newest first, whatever order the register answered in"
        assert run.last_year == 2026
        assert run.quiet_years == max(datetime.now(UTC).year - 2026, 0)
        assert run.topics == ("Combustion and Detonation Processes",)

    def test_a_record_that_stopped_is_visible(self):
        from cvscan.scholar import trajectory_for

        def fetch(url):
            if "is_retracted" in url:
                return {"meta": {"count": 0}, "results": []}
            return author_page(counts=[{"year": 2019, "works_count": 7, "cited_by_count": 81}])

        run = trajectory_for(ORCID, fetch=fetch)
        assert run.last_year == 2019
        assert run.quiet_years >= 6
        assert run.recent_works == 0, "nothing in the last three years, which is the whole point"

    def test_a_retraction_is_counted_even_when_it_is_not_their_best_work(self):
        """It will never be among somebody's three most-cited papers, and it is the one thing here
        a reviewer must not miss because it happened to rank fourth."""
        from cvscan.scholar import trajectory_for

        def fetch(url):
            return {"meta": {"count": 2}} if "is_retracted" in url else author_page()

        assert trajectory_for(ORCID, fetch=fetch).retracted == 2


class TestTwoPeopleWhoShareFamilyNames:
    """Counting shared words is not enough once names run to three. On this corpus that is not a
    corner case: Khan, Ali, Ahmed, Hassan and Mohammed are the commonest name parts there are, and
    two people sharing two of them is the ordinary shape of a name rather than a coincidence."""

    def test_a_different_first_name_is_a_different_person(self):
        assert names_agree("Sara Ali Khan", "Imran Ali Khan") is False
        assert names_agree("Mohammed Ali Hassan", "Ahmed Ali Hassan") is False
        assert names_agree("Mohammed Hassan Ali", "Mohammed Hassan Ibrahim") is False

    def test_a_name_the_register_spells_more_fully_is_still_them(self):
        """The word one side lacks has to be a word, not an absence: a middle name the register
        carries and the CV does not is the same person written at greater length."""
        assert names_agree("Noor Alam", "Noor Alam Ansari") is True
        assert names_agree("Mohammed Hassan", "Mohammed Hassan Ali") is True
        assert names_agree("Lina Marouf", "Lina J. Marouf") is True

    def test_the_abbreviated_register_still_works(self):
        """ "S. A. Dar" has no second long word to share, and holding it to two would deny a real
        candidate their record. It is a subset of the fuller name, which is what makes it safe."""
        assert names_agree("Shabir Ahmad Dar", "S. A. Dar") is True

    def test_and_an_abbreviated_candidate_is_still_held_to_two(self):
        """The other direction is not symmetrical: a CV whose name came out as "Khan" must not take
        the first coauthor of that surname, however much of a subset it is."""
        assert names_agree("Khan", "Imran Khan") is False

    def test_the_ways_one_name_is_really_written_still_agree(self):
        """The rule had to be tightened without costing real people their record. These are the
        variants a register and a CV genuinely disagree on for the same person."""
        assert names_agree("Mohammed Al-Sayed", "Mohammed Al Sayed") is True
        assert names_agree("Jose Garcia", "José García") is True, "diacritics are spelling, not identity"
        assert names_agree("Li Wei", "Wei Li") is True, "family name first is still the same name"
        assert names_agree("Jean-Pierre Dupont", "Jean Pierre Dupont") is True
        assert names_agree("Maria Rodriguez Lopez", "Maria Rodriguez") is True, "one of two surnames dropped"
        assert names_agree("Sarah Smith", "Sarah Smith-Jones") is True, "a name added since the CV was written"

    def test_papers_are_not_fetched_for_a_name_that_disagrees(self):
        """The whole point: this is what stands between a candidate and somebody else's papers."""
        from cvscan.scholar import published_for

        def fetch(url):
            if "/authors" in url:
                return author_page(name="Imran Ali Khan")
            raise AssertionError("works were fetched for a namesake")

        assert published_for(f"ORCID {ORCID}", "Sara Ali Khan", fetch=fetch) is None


class TestOneNameWrittenTwoWays:
    """Which order a CV happened to carry must not decide whether somebody gets their record."""

    def test_the_same_words_in_either_order_are_the_same_person(self):
        assert names_agree("Wei Li", "Li Wei") is True
        assert names_agree("Li Wei", "Wei Li") is True, "the rule was asymmetric, and only for CJK names"

    def test_it_does_not_open_the_abbreviated_candidate_back_up(self):
        """The exact-set rule is strong evidence *because* it is exact: a name with a word missing
        is not the same set, so it still falls through to the count that refuses it."""
        assert names_agree("Khan", "Imran Khan") is False
        assert names_agree("Sara Ali Khan", "Imran Ali Khan") is False

    def test_a_surname_replaced_outright_is_still_refused(self):
        """Two given names shared and the family name changed is either one person who married or
        two siblings, and a name cannot tell them apart. The register may be wrong about a person's
        publications either way, so this stays refused -- a missing record beats somebody else's."""
        assert names_agree("Jane Alice Smith", "Jane Alice Jones") is False


class TestAFollowUpThatFailed:
    def test_only_the_retraction_question_is_lost_when_only_it_fails(self):
        """The shape of the career is already in hand by then, and it is what tells a reviewer
        whether the record is accelerating or stopped four years ago."""
        from cvscan.scholar import ScholarUnavailable, trajectory_for

        def fetch(url):
            if "is_retracted" in url:
                raise ScholarUnavailable("the register stopped answering")
            return author_page(counts=[{"year": 2025, "works_count": 4, "cited_by_count": 9}])

        run = trajectory_for(ORCID, fetch=fetch)
        assert run.retracted is None, "unchecked, not clean"
        assert run.by_year == ((2025, 4, 9),), "the career was thrown away over the follow-up"
        assert run.topics, "and so was the field"


def test_undated_works_are_not_called_the_newest():
    """Nothing cited and nothing dated. The works came back ordered by a citation count that is
    entirely zero, so which the register put first means nothing -- and calling them "most recent"
    would invent a fact about an early-career candidate who has none to spare."""
    from cvscan.scholar import UNORDERED, works_for

    def fetch(url):
        undated = a_work(title="An uncited preprint", cites=0, kind="preprint")
        undated["publication_year"] = None
        undated["publication_date"] = None
        return work_page(undated)

    top, how = works_for(ORCID, fetch=fetch)
    assert [one.title for one in top] == ["An uncited preprint"]
    assert how == UNORDERED, "an arbitrary slice of zeros was presented as their latest work"


def test_a_page_of_works_survives_a_second_page_that_fails():
    """Paging is how a long list is read, and a list read half way is still evidence. Losing the
    first two hundred works because the second page timed out would report a prolific candidate as
    an unpublished one -- and marking the half-list complete would report the rest as retraction-free
    on the strength of works nobody read."""
    from cvscan.scholar import ScholarUnavailable, works_of

    pages = []

    def fetch(url):
        pages.append(url)
        if len(pages) > 1:
            raise ScholarUnavailable("the register stopped answering")
        page = work_page(a_work(title="The first page"), total=900)
        page["meta"]["next_cursor"] = "keep-going"
        return page

    output = works_of(ORCID, fetch=fetch, most=400)
    assert [one.title for one in output.works] == ["The first page"]
    assert output.complete is False, "a list read half way was reported as the whole career"


class TestARowWithNoTitle:
    """A register row without a title is still a work the register holds. Dropping it is a display
    decision quietly changing two factual ones: whether anything of theirs is cited, and which of
    their retractions are the most recent."""

    def _untitled(self, **kwargs):
        page = a_work(**kwargs)
        page["title"] = None
        return page

    def test_their_cited_work_still_counts_when_it_has_no_title(self):
        from cvscan.scholar import BY_CITATIONS, UNTITLED_WORK, works_for

        def fetch(url):
            return work_page(self._untitled(cites=90, year=2020), a_work(title="A titled one", cites=0, year=2026))

        top, how = works_for(ORCID, fetch=fetch)
        assert how == BY_CITATIONS, "an author with cited work was reported as having none cited"
        assert top[0].title == UNTITLED_WORK
        assert top[0].citations == 90

    def test_the_newest_retraction_still_counts_when_it_has_no_title(self):
        """`the 2 most recent are 2022` would be false if the 2023 one were dropped for having
        nothing to print -- and that sentence exists to keep a reviewer from inferring a pattern."""
        from cvscan.scholar import trajectory_for

        def fetch(url):
            if "is_retracted" in url:
                return work_page(self._untitled(year=2023), a_work(title="Named", year=2022))
            return author_page()

        run = trajectory_for(ORCID, fetch=fetch)
        assert [one.year for one in run.retracted_works] == [2023, 2022]


def test_undated_works_are_not_called_the_most_recent_either():
    """Being handed undated rows in reply to "give me the newest" is not being handed the newest.
    The register answered; it just did not answer the question, and only the label would say it did."""
    from cvscan.scholar import BY_RECENCY, UNORDERED, works_for

    undated = a_work(title="No date on it", cites=0)
    undated["publication_year"] = None

    top, how = works_for(ORCID, fetch=lambda url: work_page(undated))
    assert [one.title for one in top] == ["No date on it"], "the works themselves are still worth showing"
    assert how == UNORDERED

    dated = a_work(title="Dated", cites=0, year=2026)
    assert works_for(ORCID, fetch=lambda url: work_page(dated))[1] == BY_RECENCY


class TestCheckingWhatACVClaims:
    """Verifying a title a candidate listed is a different operation from searching by name, and it
    is what reaches the 126 candidates in the sample corpus who claim publications and give no
    ORCID. Two gates: the register must hold the paper, and they must be in its author list."""

    def _page(self, *works):
        return {"meta": {"count": len(works)}, "results": list(works)}

    def _work(self, title, authors):
        return {
            "title": title,
            "publication_year": 2020,
            "cited_by_count": 12,
            "type": "article",
            "primary_location": {"source": {"display_name": "A Journal"}},
            "authorships": [
                {
                    "author_position": ["first", "middle", "last"][min(n, 2)],
                    "author": {"display_name": who, "id": f"https://openalex.org/A{n}", "orcid": None},
                }
                for n, who in enumerate(authors)
            ],
        }

    def test_a_claim_the_register_confirms(self):
        from cvscan.scholar import Claimed, verify_claim

        page = self._page(self._work("An improved Urdu stemming algorithm", ["Abdul Jabbar", "Someone Else"]))
        claim = verify_claim("An improved Urdu stemming algorithm", "Abdul Jabbar", fetch=lambda url: page)
        assert claim.outcome is Claimed.verified
        assert claim.author_id == "A0"
        assert claim.work.position == "first", "the position must be theirs, not the first author's"

    def test_their_position_is_theirs_and_not_the_first_authors(self):
        from cvscan.scholar import verify_claim

        title = "A comparative review of Urdu stemmers"
        page = self._page(self._work(title, ["Somebody Else", "Another", "Abdul Jabbar"]))
        claim = verify_claim(title, "Abdul Jabbar", fetch=lambda url: page)
        assert claim.work.position == "last"

    def test_no_identifier_means_no_position_rather_than_first_author(self):
        """Every string ends with the empty string, so comparing ORCID suffixes made a work looked
        up without an identifier report its *first* author as the candidate -- which is the
        difference between "led this work" and "was one of nine names on it"."""
        from cvscan.scholar import _publication

        work = self._work("A comparative review of Urdu stemmers", ["Somebody Else", "Abdul Jabbar"])
        assert _publication(work, "").position == ""
        assert _publication(work, "A1").position == "middle"

    def test_an_unmatched_byline_is_unconfirmed_and_never_an_accusation(self):
        from cvscan.scholar import Claimed, verify_claim

        exact = self._page(self._work("An improved Urdu stemming algorithm", ["Someone Entirely Different"]))
        claim = verify_claim("An improved Urdu stemming algorithm", "Abdul Jabbar", fetch=lambda url: exact)
        assert claim.outcome is Claimed.unconfirmed
        assert "Someone Entirely Different" in claim.authors, "who wrote it is kept, for `settle` to read"

    def test_a_near_miss_on_the_title_is_not_even_that(self):
        """ "Edge computing: A survey" sits wholly inside "Mobile Edge Computing: A Survey", which is
        a different paper by different people -- so a loose title match must not report on a byline
        at all."""
        from cvscan.scholar import Claimed, verify_claim

        loose = self._page(self._work("Mobile Edge Computing: A Survey", ["Nasir Abbas"]))
        near = verify_claim("Edge computing: A survey", "Wazir Zada Khan", fetch=lambda url: loose)
        assert near.outcome is Claimed.not_found

    def test_a_cv_whose_name_did_not_extract_accuses_nobody(self):
        """`names_agree` fails closed on a missing name, so every author comparison fails -- and
        without this the outcome would be "claimed somebody else's paper" for a CV whose header
        simply did not parse."""
        from cvscan.scholar import Claimed, verify_claim

        def refuse(url):
            raise AssertionError("the register was asked about a claim that cannot be checked")

        claim = verify_claim("A real paper title here", None, fetch=refuse)
        assert claim.outcome is Claimed.not_found

    def test_nothing_by_that_name_is_a_fact_about_the_register(self):
        from cvscan.scholar import Claimed, verify_claim

        claim = verify_claim("A paper that nobody anywhere ever wrote", "Someone", fetch=lambda url: self._page())
        assert claim.outcome is Claimed.not_found


class TestFetchingAPaper:
    """cvscan reads only what a register says is free, and only from the public internet."""

    def test_nothing_is_fetched_when_the_register_already_described_it(self):
        from cvscan.scholar import Publication, read_paper

        assert read_paper(Publication(title="x", abstract="described", pdf_url="https://ok/x.pdf")) == ""

    def test_a_private_address_is_refused(self):
        from cvscan.scholar import _public_host

        for where in ("https://127.0.0.1/x.pdf", "https://10.0.0.1/x.pdf", "https://169.254.169.254/x"):
            assert _public_host(where) is False, f"{where} was treated as public"

    def test_plain_http_is_refused(self):
        from cvscan.scholar import _public_host

        assert _public_host("http://arxiv.org/pdf/x") is False


class TestANameTheJournalPrintsDifferently:
    """A byline is not a CV header. People publish under a middle name, a maiden name, an initial,
    a transliteration, or the other half of a two-part family name. On the live corpus a CV reading
    "Ahmed Ammar" listed ten papers, six of which name "Ahmed Kubba" -- and reporting those as
    "credited to somebody else" told a reviewer he had claimed other people's work."""

    def _unconfirmed(self, title, authors):
        from cvscan.scholar import Claim, Claimed

        return Claim(
            title=title,
            outcome=Claimed.unconfirmed,
            authors=tuple(authors),
            author_ids=tuple(f"A{n}" for n in range(len(authors))),
        )

    def test_one_person_across_several_of_their_own_claims_is_them(self):
        from cvscan.scholar import Claimed, settle

        claims = [
            self._unconfirmed("Scalability of federated learning frameworks", ["Bassel Soudan", "Ahmed Kubba"]),
            self._unconfirmed("Approximate computing for satellite search", ["Ali Alsalama", "Ahmed Kubba"]),
            self._unconfirmed("Stormwater drainage optimization using graphs", ["Mohammed Eljack", "Ahmed Kubba"]),
        ]
        assert [one.outcome for one in settle(claims, "Ahmed Ammar")] == [Claimed.probably] * 3

    def test_and_their_position_on_it_is_worked_out_too(self):
        from cvscan.scholar import Publication, settle

        claims = [
            self._unconfirmed("A first paper about something", ["Ahmed Kubba", "Other"]),
            self._unconfirmed("A second paper about something", ["Other", "Ahmed Kubba"]),
        ]
        from dataclasses import replace as _replace

        claims = [_replace(one, work=Publication(title=one.title)) for one in claims]
        settled = settle(claims, "Ahmed Ammar")
        assert [one.work.position for one in settled] == ["first", "last"]

    def test_one_claim_is_not_enough_to_rename_anybody(self):
        from cvscan.scholar import Claimed, settle

        one = [self._unconfirmed("A paper about something else", ["Ahmed Kubba", "Someone"])]
        assert settle(one, "Ahmed Ammar")[0].outcome is Claimed.unconfirmed

    def test_a_recurring_stranger_who_shares_no_name_is_not_them(self):
        """The weak half is sharing a word with the candidate's name; the strong half is recurring
        across their own claims. Neither alone attributes anything."""
        from cvscan.scholar import Claimed, settle

        claims = [
            self._unconfirmed("The first paper title", ["Zhang Wei", "Li Ming"]),
            self._unconfirmed("The second paper title", ["Zhang Wei", "Chen Hui"]),
        ]
        assert all(one.outcome is Claimed.unconfirmed for one in settle(claims, "Ahmed Ammar"))

    def test_nothing_cvscan_reports_says_a_candidate_claimed_somebody_elses_work(self):
        """The whole point. cvscan can confirm authorship and cannot refute it: an unmatched byline
        is a fact about names, not about honesty, and every outcome is worded accordingly."""
        from cvscan.scholar import Claimed

        assert not hasattr(Claimed, "someone_elses")
        assert {one.value for one in Claimed} == {"verified", "probably", "unconfirmed", "not-found", "unchecked"}


class TestAnAllowanceThatRanOut:
    """OpenAlex meters a free daily allowance and answers 429 for two different reasons. One is
    "slow down", which passes in seconds. The other is "that is all for today", which passes at
    midnight UTC and arrives as a Retry-After of eleven hours. Sleeping on the second wastes the
    batch's time to arrive at the same failure."""

    def _refusal(self, seconds, message="Insufficient budget."):
        import email.message
        import io
        import urllib.error

        headers = email.message.Message()
        headers["Retry-After"] = str(seconds)
        body = io.BytesIO(json.dumps({"message": message}).encode())
        return urllib.error.HTTPError("https://api.openalex.org/works", 429, "Too Many Requests", headers, body)

    def test_a_long_refusal_is_raised_at_once_rather_than_waited_out(self, monkeypatch):
        from cvscan.scholar import BudgetSpent, fetch_json

        slept = []
        monkeypatch.setattr("cvscan.scholar.register.time.sleep", lambda seconds: slept.append(seconds))
        monkeypatch.setattr("cvscan.scholar.register.urllib.request.urlopen", self._raiser(self._refusal(43070)))
        with pytest.raises(BudgetSpent) as raised:
            fetch_json("https://api.openalex.org/works?filter=x")
        assert not slept, "eleven hours away, and the run waited for it anyway"
        assert "12h" in str(raised.value), "a reviewer cannot act on this without knowing when it comes back"
        assert "Insufficient budget" in str(raised.value), "the register's own explanation was dropped"

    def test_a_short_refusal_is_still_waited_out(self, monkeypatch):
        """The other kind. A burst of requests about one candidate draws these, and treating one as
        an answer used to throw away every claim checked before it."""
        from cvscan.scholar import fetch_json

        slept = []
        monkeypatch.setattr("cvscan.scholar.register.time.sleep", lambda seconds: slept.append(seconds))
        answers = [self._refusal(2), {"results": [], "meta": {"count": 0}}]

        class Once:
            def __init__(self, payload):
                self.payload = payload

            def __enter__(self):
                return io.BytesIO(json.dumps(self.payload).encode())

            def __exit__(self, *args):
                return False

        def urlopen(request, timeout=None):
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return Once(answer)

        monkeypatch.setattr("cvscan.scholar.register.urllib.request.urlopen", urlopen)
        assert fetch_json("https://api.openalex.org/works?filter=x") == {"results": [], "meta": {"count": 0}}
        assert slept == [2.0]

    def _raiser(self, error):
        def urlopen(request, timeout=None):
            raise error

        return urlopen


class TestReadingTheListOnce:
    """A candidate claiming twelve papers used to cost twelve requests on top of the four the
    dossier already spent. Against an allowance of a few hundred a day that is six candidates."""

    def test_a_claimed_title_in_their_own_works_costs_nothing(self):
        from cvscan.scholar import Claimed, Output, claimed_in

        output = works_of(ORCID, fetch=lambda url: work_page(a_work(title="Edge computing for smart grids")))
        found = claimed_in("Edge Computing for Smart Grids", output, "A5000")
        assert found is not None, "a paper in their own list still went to the register"
        assert found.outcome is Claimed.verified
        assert found.author_id == "A5000", "verified against nobody, so no author was earned"
        assert claimed_in("Something else entirely about fish", output, "A5000") is None
        assert claimed_in("A paper", Output()) is None, "matched against a list nobody fetched"

    def test_one_reading_serves_the_works_the_retractions_and_the_claims(self):
        """The four requests a dossier used to make, and the twelve after it, are one page."""
        from cvscan.research import ClaimedWork, check_claims
        from cvscan.scholar import Claimed, published_for

        from .test_research import a_candidate

        asked = []
        withdrawn = a_work(title="A withdrawn paper", cites=0, year=2021)
        withdrawn["is_retracted"] = True

        def fetch(url):
            asked.append(url)
            if "/authors" in url:
                return author_page()
            return work_page(a_work(title="Edge computing for smart grids"), withdrawn)

        published = published_for(f"ORCID {ORCID}", "Doctor Candidate", fetch=fetch)
        assert published is not None
        assert len(asked) == 2, f"a profile and a page of works is all this needs: {asked}"
        assert published.trajectory.retracted == 1, "the retraction was not read off the list"
        assert [one.title for one in published.trajectory.retracted_works] == ["A withdrawn paper"]

        claimed = [ClaimedWork(title="Edge Computing for Smart Grids"), ClaimedWork(title="A withdrawn paper")]
        checked = check_claims(a_candidate(), claimed, published).claims
        assert len(asked) == 2, f"the claims were checked one request at a time after all: {asked}"
        assert [one.outcome for one in checked] == [Claimed.verified, Claimed.verified]

    def test_claims_stop_being_searched_once_they_have_named_an_author(self, monkeypatch):
        """The 126 candidates in the sample corpus who claim papers and give no ORCID. Two claims
        naming the same person identify them to the register as firmly as an identifier would --
        and from there their works are a list to read, not ten more searches to run."""
        import cvscan.research.claims as claims
        from cvscan.research import ClaimedWork, check_claims
        from cvscan.scholar import Claim, Claimed, Output, Publication

        from .test_research import a_candidate

        titles = ["Paper one", "Paper two", "Paper three", "Paper four", "Paper five"]
        searched = []

        def verify(title, name, **kwargs):
            searched.append(title)
            return Claim(title=title, outcome=Claimed.verified, author_id="A77")

        monkeypatch.setattr(claims, "verify_claim", verify)
        monkeypatch.setattr(
            claims,
            "works_of",
            lambda author: Output(works=tuple(Publication(title=one) for one in titles), total=5),
        )
        checked = check_claims(a_candidate(), [ClaimedWork(title=one) for one in titles]).claims
        assert searched == ["Paper one", "Paper two"], f"kept searching after they were identified: {searched}"
        assert [one.outcome for one in checked] == [Claimed.verified] * 5

    def test_a_spent_allowance_stops_the_list_instead_of_grinding_through_it(self, monkeypatch):
        """Every remaining title would fail the same way and each failure costs the full backoff.
        They are marked unchecked without asking, which is exactly what they are."""
        import cvscan.research.claims as claims
        from cvscan.research import ClaimedWork, check_claims
        from cvscan.scholar import BudgetSpent, Claimed

        from .test_research import a_candidate

        searched = []

        def verify(title, name, **kwargs):
            searched.append(title)
            raise BudgetSpent(43070, "Insufficient budget.")

        monkeypatch.setattr(claims, "verify_claim", verify)
        checked = check_claims(a_candidate(), [ClaimedWork(title=f"Paper {n}") for n in range(6)]).claims
        assert len(searched) == 1, "asked six times for the same refusal"
        assert [one.outcome for one in checked] == [Claimed.unchecked] * 6


class TestAskingForOneAuthorByName:
    """The register prices a filtered list at ten credits and one entity by its identifier at one.
    Every author this module looks up is known by identifier, so the list form was paying ten times
    over for the same profile."""

    def test_the_profile_is_asked_for_directly_rather_than_searched_for(self):
        asked = []

        def fetch(url):
            asked.append(url)
            return author_page()

        by_orcid(ORCID, fetch=fetch)
        assert f"/authors/orcid:{ORCID}" in asked[0], f"asked as a search: {asked[0]}"
        assert "filter=" not in asked[0], "ten credits for a one-credit question"

    def test_an_author_answered_without_a_page_around_it_is_read(self):
        """A direct lookup answers with the author. The filtered form answers with a page holding
        the author. Both spellings reach this code."""
        bare = author_page()["results"][0] | {"id": "https://openalex.org/A5000"}
        record = by_orcid(ORCID, fetch=lambda url: bare)
        assert record is not None and record.h_index == 11 and record.author_id == "A5000"

    def test_an_identifier_the_register_does_not_know_is_nobody_not_a_failure(self):
        """404 to "tell me about this ORCID" is an answer about the ORCID. Raising here would put
        "could not reach OpenAlex" on the dossier of everyone who mistyped one."""

        def fetch(url):
            raise urllib.error.HTTPError(url, 404, "Not Found", None, None)

        assert by_orcid(ORCID, fetch=fetch) is None

    def test_a_register_that_is_down_is_still_a_failure(self):
        def fetch(url):
            raise urllib.error.HTTPError(url, 503, "Service Unavailable", None, None)

        with pytest.raises(ScholarUnavailable):
            by_orcid(ORCID, fetch=fetch)


class TestTheKeyRidesOnTheRequest:
    """OpenAlex has metered its API since February 2026: no key is 1000 credits a day, a free key
    is 100,000. The key is attached where the request is made rather than threaded through every
    caller, so it is added exactly once and appears in none of the URLs this module builds."""

    def test_the_key_is_added_at_the_wire_and_nowhere_else(self, monkeypatch):
        from cvscan.scholar import author_url, fetch_json

        monkeypatch.setenv("CVSCAN_OPENALEX_KEY", "secret-key")
        assert "api_key" not in author_url(ORCID, "someone@example.org"), "the key leaked into a built URL"

        sent = []

        class Answer:
            def __enter__(self):
                return io.BytesIO(b'{"results": []}')

            def __exit__(self, *args):
                return False

        def urlopen(request, timeout=None):
            sent.append(request.full_url)
            return Answer()

        monkeypatch.setattr("cvscan.scholar.register.urllib.request.urlopen", urlopen)
        fetch_json("https://api.openalex.org/works?filter=x")
        assert sent == ["https://api.openalex.org/works?filter=x&api_key=secret-key"]

    def test_no_key_configured_sends_no_key(self, monkeypatch):
        from cvscan.scholar import fetch_json

        monkeypatch.delenv("CVSCAN_OPENALEX_KEY", raising=False)
        sent = []

        class Answer:
            def __enter__(self):
                return io.BytesIO(b'{"results": []}')

            def __exit__(self, *args):
                return False

        def urlopen(request, timeout=None):
            sent.append(request.full_url)
            return Answer()

        monkeypatch.setattr("cvscan.scholar.register.urllib.request.urlopen", urlopen)
        fetch_json("https://api.openalex.org/works?filter=x")
        assert sent == ["https://api.openalex.org/works?filter=x"]

    def test_a_shortened_claim_matches_the_paper_it_meant_not_the_first_that_contains_it(self):
        """`titles_agree` is containment, and containment was only ever half a gate -- the author
        list was the other half. Every work in this list is already theirs, so this is deciding
        *which* of their papers the CV meant, and a CV that drops a subtitle sits inside several."""
        from cvscan.scholar import Output, Publication, claimed_in

        theirs = Output(
            works=(
                Publication(title="Edge computing: A survey of scheduling in vehicular networks"),
                Publication(title="Edge computing: A survey"),
                Publication(title="Edge computing: A survey of security and privacy"),
            )
        )
        found = claimed_in("Edge computing: a survey", theirs, "A77")
        assert found is not None and found.work is not None
        assert found.work.title == "Edge computing: A survey", "matched the first of theirs it touched"

    def test_a_spent_allowance_while_reading_the_works_is_not_a_thin_dossier(self):
        """Silently returning the profile without the works would put "90 works, no publications
        listed" on a real researcher -- and a re-run would write that over the dossier that had
        them. The caller is told, so a batch stops instead of overwriting the rest."""
        from cvscan.scholar import BudgetSpent, published_for

        def fetch(url):
            if "/authors" in url:
                return author_page()
            raise BudgetSpent(43070, "Insufficient budget.")

        with pytest.raises(BudgetSpent):
            published_for(f"ORCID {ORCID}", "Doctor Candidate", fetch=fetch)

    def test_a_claim_that_is_merely_near_one_of_their_papers_is_asked_about_rather_than_guessed(self):
        """Containment was only ever half a gate, and here nothing is left to be the other half.
        "Confirmed" is a statement to a reviewer about a person's honesty, so a claim that has words
        their paper does not -- analysis against segmentation -- goes to the register like any
        other, rather than being shown confirmed against the wrong year, venue and citation count."""
        from cvscan.scholar import Output, Publication, claimed_in

        theirs = Output(
            works=(
                Publication(title="Deep learning for medical image segmentation of the liver"),
                Publication(title="Deep learning for medical image registration in theatre"),
            )
        )
        assert claimed_in("Deep learning for medical image analysis", theirs, "A77") is None
        # And one near paper is no better than two: the claim still says something theirs does not.
        one_paper = Output(works=(Publication(title="Deep learning for medical image segmentation"),))
        assert claimed_in("Deep learning for medical image analysis", one_paper, "A77") is None

    def test_a_cv_that_dropped_a_subtitle_is_still_matched_for_free(self):
        """The common case, and the whole saving: every word of the claim is in their paper and the
        only thing missing is what the CV left off. Sending that to the register would spend ten
        credits to be told what the list already says."""
        from cvscan.scholar import Claimed, Output, Publication, claimed_in

        theirs = Output(works=(Publication(title="Edge computing: A survey of the state of the art"),))
        found = claimed_in("Edge computing: a survey", theirs, "A77")
        assert found is not None and found.outcome is Claimed.verified

    def test_a_truncated_list_does_not_name_anybody_s_most_recent_work(self):
        """The list is cut short by citation count, so for an author with more works than were read
        the newest of all may be in the part nobody looked at."""
        from cvscan.scholar import UNORDERED, Output, Publication, chosen_from

        cut_short = Output(
            works=(Publication(title="An uncited paper", year=2024, date="2024-01-01", citations=0),),
            total=900,
            complete=False,
        )
        top, how = chosen_from(cut_short, 3)
        assert [one.title for one in top] == ["An uncited paper"]
        assert how == UNORDERED, "a slice of a citation-sorted list was called their latest work"

    def test_a_spent_allowance_found_while_reading_their_works_is_not_asked_again(self, monkeypatch):
        """The request that discovered it is the last one. Leaving the works unread would send
        every remaining claim back to the same refused lookup on its way to being marked
        unchecked -- a batch spending requests to be told the same thing eleven more times."""
        import cvscan.research.claims as claims
        from cvscan.research import ClaimedWork, check_claims
        from cvscan.scholar import BudgetSpent, Claim, Claimed

        from .test_research import a_candidate

        reads, searches = [], []

        def works(author):
            reads.append(author)
            raise BudgetSpent(43070, "Insufficient budget.")

        def verify(title, name, **kwargs):
            searches.append(title)
            return Claim(title=title, outcome=Claimed.verified, author_id="A77")

        monkeypatch.setattr(claims, "works_of", works)
        monkeypatch.setattr(claims, "verify_claim", verify)
        checked = check_claims(a_candidate(), [ClaimedWork(title=f"Paper {n}") for n in range(8)]).claims
        assert len(reads) == 1, f"asked the register for the same works after it refused: {len(reads)}"
        assert len(searches) == 2, "kept searching titles after the allowance was gone"
        assert [one.outcome for one in checked[2:]] == [Claimed.unchecked] * 6


class TestRecognisingANameWithoutInventingOne:
    """`settle` turns "your name is not on seven of these" into "you publish as Ahmed Kubba". The
    evidence is weak by construction -- sharing one word with the candidate's name -- so what keeps
    it honest is how much of their own list the person appears on."""

    def _claim(self, title, *authors, ids=()):
        from cvscan.scholar import Claim, Claimed, Publication

        return Claim(
            title=title,
            outcome=Claimed.unconfirmed,
            work=Publication(title=title),
            authors=tuple(authors),
            author_ids=tuple(ids) or tuple(f"A{n}" for n in range(len(authors))),
        )

    def test_a_frequent_coauthor_sharing_a_common_name_is_not_the_candidate(self):
        """ "Mohamed" is not an identification on a corpus where half the CVs carry it. A coauthor
        on two of ten papers is a coauthor; telling a reviewer they are the candidate under another
        name is a false statement about two real people at once."""
        from cvscan.scholar import Claimed, settle

        claims = [self._claim(f"Paper {n}", "Yusuf Barakat", "Somebody Else") for n in range(8)]
        claims += [self._claim(f"Shared {n}", "Mohamed Farouk", "Yusuf Barakat") for n in range(2)]
        settled = settle(claims, "Mohamed Al-Sayed")
        assert all(one.outcome is Claimed.unconfirmed for one in settled), "a coauthor was named as the candidate"

    def test_somebody_on_most_of_their_papers_still_is_the_candidate(self):
        """The live case this exists for: a CV reading "Ahmed Ammar" listing ten papers, six of
        which name "Ahmed Kubba". Six papers by one stranger is not a publication list."""
        from cvscan.scholar import Claimed, settle

        claims = [self._claim(f"Paper {n}", "Ahmed Kubba", "A Coauthor") for n in range(6)]
        claims += [self._claim(f"Other {n}", "Nobody Known", "A Coauthor") for n in range(2)]
        settled = settle(claims, "Ahmed Ammar")
        theirs = [one for one in settled if one.outcome is Claimed.probably]
        assert len(theirs) == 6, "the candidate's own papers were left reading as somebody else's"
        assert {one.author_id for one in theirs} == {"A0"}

    def test_one_name_held_by_two_authors_earns_neither(self):
        """A display name is not an identifier. Stamping the commoner of two ids onto every claim
        would manufacture the agreement `earned_author` reads as proof, and hand a reviewer a
        stranger's publication record."""
        from cvscan.scholar import Claimed, earned_author, settle

        claims = [self._claim(f"Paper {n}", "Ahmed Kubba", "A Coauthor", ids=("A1", "A9")) for n in range(3)]
        claims += [self._claim(f"Paper {n}", "Ahmed Kubba", "A Coauthor", ids=("A2", "A9")) for n in range(3, 6)]
        settled = settle(claims, "Ahmed Ammar")
        assert all(one.outcome is Claimed.probably for one in settled), "the name evidence was thrown away too"
        assert {one.author_id for one in settled} == {""}, "one of two authors was picked as the candidate"
        assert earned_author(settled) == "", "a publication record would have been fetched for a guess"

    def test_a_person_the_register_split_in_two_is_not_shown_as_the_smaller_half(self):
        """OpenAlex splits one person across several author records, which is why this module
        counts by name before it counts by id. Taking the larger shard would put "20 works, 300
        citations" under somebody who has forty and six hundred -- and a reviewer reads a low
        number as a fact about the candidate, not about the register's bookkeeping."""
        from cvscan.scholar import Claim, Claimed, earned_author

        split = [Claim(title=f"Paper {n}", outcome=Claimed.verified, author_id="A1") for n in range(3)]
        split += [Claim(title=f"Other {n}", outcome=Claimed.verified, author_id="A2") for n in range(2)]
        assert earned_author(split) == "", "one half of a split record was presented as the whole"

    def test_one_author_across_their_claims_is_still_earned(self):
        """The ordinary case, and the one that makes 126 CVs without an ORCID reachable at all."""
        from cvscan.scholar import Claim, Claimed, earned_author

        theirs = [Claim(title=f"Paper {n}", outcome=Claimed.verified, author_id="A1") for n in range(4)]
        theirs += [Claim(title="One more", outcome=Claimed.verified, author_id="A9")]
        assert earned_author(theirs) == "A1"

    def test_a_claims_earned_author_does_not_read_the_cv_again(self):
        """`about()` calls back with the author their claims earned and the works already in hand.
        Reading the ORCID off the CV and weighing it a second time reaches the same conclusion the
        first pass reached, at the price of the first pass."""
        from cvscan.scholar import Output, Publication, published_for

        asked = []

        def fetch(url):
            asked.append(url)
            return author_page(name="Ahmed Kubba")

        theirs = Output(works=(Publication(title="A paper", citations=9),), author="A5057", total=1)
        published = published_for("no orcid here", "Ahmed Kubba", author="A5057", known=theirs, fetch=fetch)
        assert published is not None and published.record.orcid == "A5057"
        assert len(asked) == 1, f"the whole first pass ran again: {asked}"
        assert [one.title for one in published.top] == ["A paper"], "the works in hand were fetched again"

    def test_the_byline_their_claims_recognised_is_what_the_profile_is_checked_against(self):
        """The whole point of recognising a second name, and it was being thrown away one step
        later. `settle` establishes that this candidate publishes as Ahmed Kubba; the profile
        lookup then held that author to the name on the CV -- Ahmed Ammar -- and rejected them, so
        a candidate whose own six papers had just identified them ended with no record at all."""
        from cvscan.scholar import Output, Publication, published_for

        theirs = Output(works=(Publication(title="A paper", citations=40),), author="A5057", total=1)
        published = published_for(
            "no orcid on this cv",
            "Ahmed Ammar",
            author="A5057",
            also_known_as="Ahmed Kubba",
            known=theirs,
            fetch=lambda url: author_page(name="Ahmed Kubba"),
        )
        assert published is not None, "the author their own claims identified was rejected by name"
        assert published.record.name == "Ahmed Kubba"

    def test_a_profile_named_like_nobody_on_the_cv_is_still_rejected(self):
        """The check is relaxed to a name the claims themselves established, not removed."""
        from cvscan.scholar import Output, Publication, published_for

        theirs = Output(works=(Publication(title="A paper"),), author="A5057", total=1)
        published = published_for(
            "no orcid on this cv",
            "Ahmed Ammar",
            author="A5057",
            also_known_as="Ahmed Kubba",
            known=theirs,
            fetch=lambda url: author_page(name="Henrietta Villanueva"),
        )
        assert published is None, "a stranger's profile was accepted for this candidate"

    def test_the_recognised_byline_travels_with_the_claims(self):
        from cvscan.scholar import Claim, Claimed, Publication, earned_name, settle

        claims = [
            Claim(
                title=f"Paper {n}",
                outcome=Claimed.unconfirmed,
                work=Publication(title=f"Paper {n}"),
                authors=("Ahmed Kubba", "A Coauthor"),
                author_ids=("A5057", "A9"),
            )
            for n in range(4)
        ]
        settled = settle(claims, "Ahmed Ammar")
        assert earned_name(settled, "A5057") == "Ahmed Kubba"
        assert earned_name(settled, "A9") == "", "a coauthor was reported as the candidate's byline"
