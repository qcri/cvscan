from __future__ import annotations

from importlib import resources

import pytest
from rapidfuzz import fuzz

from cvscan.rankings import (
    GLOBAL_CUTOFF,
    RankingTable,
    University,
    agrees,
    bundled_aliases,
    distinctive,
    load_table,
    merge_aliases,
    normalize,
    parse_published_rank,
    parse_table,
    render_table,
)


def test_normalize_folds_case_diacritics_and_punctuation():
    assert normalize("Université de Montréal") == "universite de montreal"
    assert normalize("Texas A&M University") == "texas a and m university"
    assert normalize("  King's  College   London ") == "kings college london"


def test_the_bundled_table_is_the_open_leiden_ranking(monkeypatch):
    """The only bundled ranking is one that may be redistributed: Leiden's Open Edition, CC0."""
    monkeypatch.delenv("CVSCAN_RANKINGS")
    table = load_table()
    assert len(table.universities) > 3000
    assert all(uni.world_rank > 0 and uni.name and uni.country for uni in table.universities)
    assert table.lookup("MIT").world_rank is not None
    assert table.lookup("Austin Community College").world_rank is None
    header = resources.files("cvscan.data").joinpath("university_ranks.tsv").read_text(encoding="utf-8")
    assert "CWTS Leiden Ranking Open Edition" in header and "CC0" in header


def test_the_test_table_parses_and_is_consistent():
    table = load_table()
    assert len(table.universities) > 30
    assert all(uni.world_rank > 0 for uni in table.universities)
    assert all(uni.name and uni.country for uni in table.universities)
    names = [uni.name for uni in table.universities]
    assert len(names) == len(set(names)), "duplicate institution names in the ranking table"


def test_the_bundled_aliases_parse_and_name_each_institution_once():
    rows = bundled_aliases()
    assert len(rows) > 300
    assert all(uni.name and uni.country and uni.aliases and uni.world_rank == 0 for uni in rows)
    names = [normalize(uni.name) for uni in rows]
    assert len(names) == len(set(names))


def test_an_import_picks_up_the_bundled_aliases():
    """A freshly published row has no short forms; the curated ones are attached on import."""
    published = [University("Massachusetts Institute of Technology", "United States", 1)]
    [merged] = merge_aliases(published, bundled_aliases())
    assert "MIT" in merged.aliases


@pytest.mark.parametrize(
    ("query", "country", "expected"),
    [
        ("MIT", None, "Massachusetts Institute of Technology"),
        ("massachusetts institute of technology", None, "Massachusetts Institute of Technology"),
        ("IIT-Bombay", None, "Indian Institute of Technology Bombay"),
        # QS names this row by its acronym, so that is what a match reports.
        ("KFUPM", None, "KFUPM"),
        ("King Fahd University of Petroleum and Minerals", "Saudi Arabia", "KFUPM"),
        ("Univeristy of Oxford", None, "University of Oxford"),  # typo tolerated
        # An abbreviated name clears the lower same-country bar but not the global one.
        ("Hamad bin Khalifa Univ", "Qatar", "Hamad Bin Khalifa University"),
    ],
)
def test_lookup_resolves_real_names(query, country, expected):
    assert load_table().lookup(query, country).matched_name == expected


def test_country_lowers_the_bar_for_an_abbreviated_name():
    table = load_table()
    assert not table.lookup("Hamad bin Khalifa Univ").matched
    assert table.lookup("Hamad bin Khalifa Univ", "Qatar").matched


@pytest.mark.parametrize("query", ["Some Local Polytechnic", "", "   "])
def test_lookup_declines_rather_than_guessing(query):
    match = load_table().lookup(query)
    assert not match.matched
    assert match.world_rank is None


def test_country_disambiguates_between_similar_names():
    table = RankingTable.from_rows(
        [
            University(name="Victoria University", country="Australia", world_rank=400),
            University(name="Victoria University of Wellington", country="New Zealand", world_rank=250),
        ]
    )
    assert table.lookup("Victoria University", "New Zealand").matched_name == "Victoria University"
    assert table.lookup("Victoria Univ of Wellington", "New Zealand").matched_name == (
        "Victoria University of Wellington"
    )


def test_exact_match_is_full_confidence_and_fuzzy_is_not():
    table = load_table()
    assert table.lookup("University of Oxford").confidence == 1.0
    assert 0.85 < table.lookup("Univeristy of Oxford").confidence < 1.0


def test_parse_table_rejects_malformed_rows():
    with pytest.raises(ValueError, match="line 1"):
        parse_table("1\tOnly Two Fields")


def test_parse_table_skips_comments_and_blanks():
    rows = parse_table("# header\n\n7\tImperial College London\tUnited Kingdom\tImperial\n")
    assert len(rows) == 1
    assert rows[0].aliases == ("Imperial",)


class TestWrongMatchTraps:
    """Names that are nearly identical as strings and name different institutions."""

    @pytest.fixture
    def table(self):
        return load_table()

    def test_a_different_city_in_a_different_country_is_not_matched(self, table):
        """The reported bug: University of Trento (Italy) resolved to the University of Toronto.

        Both are in the ranking, so the fix is not that Trento fails to resolve -- it is that it
        resolves to *itself*.
        """
        assert table.lookup("University of Trento", "Italy").matched_name == "University of Trento"
        # Also without the country, because an extraction can leave it out.
        assert table.lookup("University of Trento").matched_name == "University of Trento"

    def test_a_name_that_contains_another_institution_resolves_to_itself(self, table):
        """ "Washington University in St. Louis" must never come back as "University of Washington"."""
        found = table.lookup("Washington University in St. Louis", "United States")
        assert found.matched_name == "Washington University in St. Louis"

    def test_the_boilerplate_is_what_made_them_look_alike(self, table):
        """93% identical as strings, and the only word that says which one differs."""
        assert fuzz.token_sort_ratio("university of trento", "university of toronto") > GLOBAL_CUTOFF
        assert not agrees("university of trento", "university of toronto")

    def test_a_spelling_variant_of_the_distinctive_word_still_matches(self, table):
        assert agrees("university of milano", "university of milan")
        # Written without the accents a CV usually drops, and without "de".
        assert "Lausanne" in table.lookup("Ecole Polytechnique Federale Lausanne", "Switzerland").matched_name

    def test_a_country_the_table_knows_confines_the_fuzzy_search(self, table):
        """Told the country, a *guessed* answer from elsewhere contradicts the CV.

        An exact name is stronger evidence than the country beside it -- a CV that says
        "University of Toronto, Ontario" has the institution right and the country field wrong --
        so only the fuzzy pass is confined.
        """
        toronto = table.lookup("University of Toronto", "Canada").world_rank
        assert toronto is not None
        assert table.lookup("University of Toronto", "Ontario").world_rank == toronto
        # "Universty of Toronto" is a typo away from a real entry, but not in Italy.
        assert table.lookup("Universty of Toronto", "Italy").matched_name is None
        assert table.lookup("Universty of Toronto", "Canada").matched_name == "University of Toronto"

    def test_a_country_the_table_does_not_know_still_allows_a_global_match(self, table):
        """Countries are free text on a CV; an unfamiliar one must not block the lookup."""
        assert table.lookup("Massachusetts Institute of Technology", "U.S.A.").world_rank == 2

    def test_an_abbreviation_shared_by_two_countries_follows_the_cv(self, table):
        """UVA is Virginia and UvA is Amsterdam; only the country separates them."""
        assert table.lookup("UVA", "United States").matched_name == "University of Virginia"
        assert table.lookup("UVA", "Netherlands").matched_name == "University of Amsterdam"

    def test_every_name_and_alias_in_the_table_still_resolves_to_itself(self, table):
        """The guards must not cost the table its own entries."""
        wrong = [
            (name, uni.name, table.lookup(name, uni.country).matched_name)
            for uni in table.universities
            for name in (uni.name, *uni.aliases)
            if table.lookup(name, uni.country).matched_name != uni.name
        ]
        assert wrong == []


class TestIncompleteNames:
    """An incomplete name must not resolve to a more specific entry: that invents a fact."""

    @pytest.fixture
    def table(self):
        return load_table()

    @pytest.mark.parametrize(
        ("name", "country"),
        [
            # Huazhong, USTC and several others; answering "USTC, #103" picks one at random.
            ("University of Science and Technology", "China"),
            # Berkeley, Davis, Los Angeles, San Diego, ...
            ("University of California", "United States"),
            # Boilerplate all the way down; this one used to resolve to Georgia Tech's #47.
            ("Institute of Technology", "United States"),
            ("University of Technology", None),
        ],
    )
    def test_an_ambiguous_stem_is_unmatched(self, table, name, country):
        assert table.lookup(name, country).matched_name is None

    def test_the_full_name_of_the_same_institution_still_resolves(self, table):
        """The stem is refused for being ambiguous, not because the institution is unknown."""
        assert table.lookup("University of Science and Technology of China", "China").matched_name == (
            "University of Science and Technology of China"
        )
        assert table.lookup("University of California, Davis", "United States").world_rank is not None

    def test_a_shorthand_that_drops_only_boilerplate_still_resolves(self, table):
        """ "Imperial College" leaves nothing out that says which institution it is."""
        assert table.lookup("Imperial College", "United Kingdom").matched_name == "Imperial College London"
        assert table.lookup("Hamad bin Khalifa Univ", "Qatar").matched_name == "Hamad Bin Khalifa University"

    def test_a_typo_in_a_generic_word_is_not_treated_as_a_distinctive_one(self, table):
        """ "Univeristy of Oxford" is a thing CVs say; the guard must not read it as a new word."""
        assert distinctive(normalize("Univeristy of Oxford")) == ("oxford",)
        assert table.lookup("Univeristy of Oxford").matched_name == "University of Oxford"
        assert table.lookup("Universty of Toronto", "Canada").matched_name == "University of Toronto"


class TestDistinctiveWords:
    def test_generic_words_are_dropped(self):
        assert distinctive(normalize("The National University of Science and Technology")) == ()
        assert distinctive(normalize("University of Trento")) == ("trento",)
        assert distinctive(normalize("Massachusetts Institute of Technology")) == ("massachusetts",)

    def test_two_entirely_generic_names_fall_back_to_the_string_score(self):
        """Nothing distinctive to compare, so the guard cannot be the thing that decides."""
        assert agrees(normalize("National Institute of Technology"), normalize("National Institute of Science"))


class TestImportingAPublishedTable:
    """Bringing a real ranking in: the ranks come from the source, the aliases stay ours."""

    @pytest.mark.parametrize(
        ("published", "expected"),
        [
            ("1", 1),
            ("=12", 12),  # a tie is still that position
            ("501-510", 501),  # a band takes its lower bound
            ("601–610", 601),  # including the en-dash the exports actually contain
            ("1201+", 1201),
            ("  =7 ", 7),
        ],
    )
    def test_published_rank_strings_are_read(self, published, expected):
        assert parse_published_rank(published) == expected

    @pytest.mark.parametrize("published", ["", "   ", "Reporter", "unranked", None])
    def test_a_cell_with_no_number_is_not_guessed_at(self, published):
        """The caller skips and reports these rather than inventing a rank."""
        assert parse_published_rank(published) is None

    def test_curated_aliases_survive_an_import(self):
        """A published table gives a name and a country, never "MIT" -- and CVs say "MIT"."""
        existing = [
            University(
                name="Massachusetts Institute of Technology",
                country="United States",
                world_rank=1,
                aliases=("MIT", "MIT USA"),
            )
        ]
        fresh = [University(name="Massachusetts Institute of Technology", country="United States", world_rank=2)]
        merged = merge_aliases(fresh, existing)
        assert merged[0].aliases == ("MIT", "MIT USA")
        assert merged[0].world_rank == 2  # the rank comes from the import, not the old file

    def test_aliases_are_matched_past_punctuation_and_case(self):
        existing = [University(name="ETH Zurich", country="Switzerland", world_rank=8, aliases=("ETH",))]
        fresh = [University(name="ETH  ZURICH", country="Switzerland", world_rank=7)]
        assert merge_aliases(fresh, existing)[0].aliases == ("ETH",)

    def test_an_institution_not_in_the_old_table_simply_has_none(self):
        fresh = [University(name="Somewhere New", country="Qatar", world_rank=400)]
        assert merge_aliases(fresh, [])[0].aliases == ()

    def test_the_rendered_table_parses_back_identically(self):
        """The format is the contract between the importer and the scorer."""
        rows = [
            University(name="Second Place", country="France", world_rank=2, aliases=("SP", "Second")),
            University(name="First Place", country="Qatar", world_rank=1),
        ]
        text = render_table(rows, source="Test Rankings 2026")
        assert "# Source: Test Rankings 2026" in text
        parsed = parse_table(text)
        assert [(u.world_rank, u.name, u.country, u.aliases) for u in parsed] == [
            (1, "First Place", "Qatar", ()),
            (2, "Second Place", "France", ("SP", "Second")),
        ]

    def test_the_rendered_table_states_where_the_ranks_came_from(self):
        """The table it replaces said "approximate blended" and nobody noticed for a long time."""
        text = render_table([University(name="A", country="B", world_rank=1)], source="QS 2026")
        assert "QS 2026" in text.splitlines()[4]


class TestRankingSource:
    """`CVSCAN_RANKINGS` replaces the bundled table."""

    TSV = "1\tPolytechnique Universelle\tFrance\tPU\n2\tSecond Place\tFrance\n"

    def test_a_later_override_is_not_masked_by_the_bundled_table(self, tmp_path, monkeypatch):
        """Keyed on the argument, a first no-argument call pinned the bundle for the process."""
        assert load_table().lookup("Polytechnique Universelle").world_rank is None

        custom = tmp_path / "ranks.tsv"
        custom.write_text(self.TSV, encoding="utf-8")
        monkeypatch.setenv("CVSCAN_RANKINGS", str(custom))
        assert load_table().lookup("Polytechnique Universelle").world_rank == 1

    def test_removing_the_override_returns_to_the_bundled_table(self, tmp_path, monkeypatch):
        custom = tmp_path / "ranks.tsv"
        custom.write_text(self.TSV, encoding="utf-8")
        monkeypatch.setenv("CVSCAN_RANKINGS", str(custom))
        assert load_table().lookup("MIT").world_rank is None
        monkeypatch.delenv("CVSCAN_RANKINGS")
        assert load_table().lookup("Polytechnique Universelle").world_rank is None
        assert load_table().lookup("MIT").world_rank is not None
