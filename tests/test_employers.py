from __future__ import annotations

import pytest

from cvscan.employers import EmployerTable, load_table, parse_table


@pytest.fixture
def table() -> EmployerTable:
    return load_table()


class TestMatching:
    def test_an_exact_name_matches(self, table):
        assert table.match("OpenAI") == "OpenAI"

    def test_case_and_punctuation_are_ignored(self, table):
        assert table.match("  google  ") == "Google"
        assert table.match("Booking.com") == "Booking.com"

    def test_an_alias_resolves_to_its_parent(self, table):
        """A CV names the team, a shortlist wants the company."""
        assert table.match("DeepMind") == "Google"
        assert table.match("Amazon Web Services") == "Amazon"
        assert table.match("Facebook AI Research") == "Meta"

    def test_legal_suffixes_and_divisions_still_match(self, table):
        assert table.match("Apple Inc.") == "Apple"
        assert table.match("Google LLC") == "Google"
        assert table.match("Huawei Technologies Co., Ltd.") == "Huawei"
        assert table.match("Amazon Web Services EMEA SARL") == "Amazon"

    def test_a_leading_word_is_required_so_a_brand_inside_a_name_is_not_a_match(self, table):
        """The prefix rule is the whole reason this is not a substring search."""
        assert table.match("Big Apple Media") is None
        assert table.match("Metaphor Systems") is None
        assert table.match("Seagate Technology") is None

    @pytest.mark.parametrize(
        "employer",
        [
            "Apple Leisure Group",  # a tour operator, not Apple
            "Square Enix",  # games, not Block
            "Fair Isaac Corporation",  # FICO, not Meta's FAIR lab
            "Snap One",  # audio-visual, not Snap
            "Sea World Entertainment",
            "Block Party Games",
            "Wise Owl Consulting",
            "Arm and Hammer",
        ],
    )
    def test_a_one_word_entry_does_not_swallow_a_different_company(self, table, employer):
        """A one-word brand followed by real words is a different company, however it starts."""
        assert table.match(employer) is None

    @pytest.mark.parametrize(
        "employer",
        ["Apple Inc.", "Apple Inc", "NVIDIA Corp", "Samsung Research America", "Intel Labs Europe"],
    )
    def test_a_one_word_entry_still_takes_corporate_noise(self, table, employer):
        assert table.match(employer) is not None

    def test_a_multi_word_entry_accepts_whatever_trails_it(self, table):
        """ "Google Cloud" is distinctive on its own; only the one-word entries need protecting."""
        assert table.match("Google Cloud Platform Ireland") == "Google"
        assert table.match("Two Sigma Investments LP") == "Two Sigma"
        assert table.match("Meta Platforms Ireland Limited") == "Meta"

    def test_the_legal_name_of_a_one_word_brand_matches(self, table):
        """The names that only differ by a legal form are carried as aliases, not by the rule."""
        assert table.match("Meta Platforms") == "Meta"
        assert table.match("Amazon.com, Inc.") == "Amazon"
        assert table.match("Tesla Motors") == "Tesla"

    def test_a_similar_but_different_company_is_not_matched(self, table):
        assert table.match("Sonos") is None
        assert table.match("Micro Focus") is None
        assert table.match("Intellect Design Arena") is None

    def test_an_ordinary_employer_is_not_featured(self, table):
        assert table.match("Northwind Research Institute") is None
        assert table.match("Acme Corp") is None

    def test_a_missing_employer_is_not_a_match(self, table):
        assert table.match("") is None
        assert table.match("   ") is None

    def test_the_longest_matching_prefix_decides(self):
        """Two entries can share a first word; the more specific one must win."""
        table = EmployerTable.from_rows([("Acme", ()), ("Acme Research Labs", ())])
        assert table.match("Acme Research Labs Europe") == "Acme Research Labs"
        assert table.match("Acme Ltd") == "Acme"
        # "Manufacturing" is a word, not a legal form, so this is a different company.
        assert table.match("Acme Manufacturing") is None


class TestTable:
    def test_comments_and_blank_lines_are_skipped(self):
        rows = parse_table("# a table\n\nOpenAI\nGoogle\tDeepMind|Alphabet\n")
        assert rows == [("OpenAI", ()), ("Google", ("DeepMind", "Alphabet"))]

    def test_a_line_without_a_name_is_an_error(self):
        with pytest.raises(ValueError, match="line 1"):
            parse_table("\tonly aliases\n")

    def test_the_bundled_table_has_no_duplicate_canonical_names(self, table):
        names = table.names
        assert len(names) == len(set(names))

    def test_the_bundled_table_covers_the_companies_the_label_is_for(self, table):
        for name in ("Google", "Apple", "Microsoft", "Amazon", "Meta", "OpenAI", "Anthropic", "NVIDIA"):
            assert table.match(name) == name


class TestEmployerSource:
    """`CVSCAN_EMPLOYERS` replaces the bundled table."""

    TSV = "Contoso\tContoso Cloud\n"

    def test_a_later_override_is_not_masked_by_the_bundled_table(self, tmp_path, monkeypatch):
        """Keyed on the argument, a first no-argument call pinned the bundle for the process."""
        assert load_table().match("Contoso") is None

        custom = tmp_path / "employers.tsv"
        custom.write_text(self.TSV, encoding="utf-8")
        monkeypatch.setenv("CVSCAN_EMPLOYERS", str(custom))
        assert load_table().match("Contoso Cloud EMEA") == "Contoso"
        # The override replaces the table rather than adding to it.
        assert load_table().match("Google") is None

    def test_removing_the_override_returns_to_the_bundled_table(self, tmp_path, monkeypatch):
        custom = tmp_path / "employers.tsv"
        custom.write_text(self.TSV, encoding="utf-8")
        monkeypatch.setenv("CVSCAN_EMPLOYERS", str(custom))
        assert load_table().match("Google") is None
        monkeypatch.delenv("CVSCAN_EMPLOYERS")
        assert load_table().match("Google") == "Google"
