from __future__ import annotations

import itertools

import pytest

from cvscan.models import DegreeLevel
from cvscan.search import (
    ROLE_PRESETS,
    SORT_DESCRIPTIONS,
    Role,
    SearchQuery,
    SkillsMatch,
    Sort,
    build_sql,
    for_role,
    for_roles,
    fts_match_expression,
)

#: The shipped profiles' two ladders, lowest rung first.
ENGINEERING = (
    Role.research_assistant,
    Role.software_engineer,
    Role.senior_software_engineer,
    Role.principal_software_engineer,
)
SCIENCE = (Role.scientist, Role.senior_scientist, Role.principal_scientist)


class TestFtsExpression:
    def test_words_become_anded_prefix_terms(self):
        assert fts_match_expression("arabic nlp") == '"arabic"* AND "nlp"*'

    def test_quoted_text_stays_a_phrase(self):
        assert fts_match_expression('"machine learning" python') == '"machine learning" AND "python"*'

    def test_punctuation_inside_skill_names_survives(self):
        assert fts_match_expression("node.js c++ C#") == '"node.js"* AND "c++"* AND "C#"*'

    def test_fts_operators_are_neutralized_into_search_terms(self):
        assert fts_match_expression("AND OR NOT *") == '"AND"* AND "OR"* AND "NOT"*'

    def test_unbalanced_quote_degrades_to_words(self):
        assert fts_match_expression('foo "bar') == '"foo"* AND "bar"*'

    @pytest.mark.parametrize("value", ["", "   ", "***", '"'])
    def test_empty_input_produces_no_expression(self, value):
        assert fts_match_expression(value) == ""


class TestBuildSql:
    def test_empty_query_selects_everything_ordered(self):
        sql, params = build_sql(SearchQuery())
        assert "WHERE" not in sql
        assert "ORDER BY" in sql
        assert params == []

    def test_every_value_is_bound_not_interpolated(self):
        query = SearchQuery(
            q="drop table",
            institutions=["'; DROP TABLE candidates; --"],
            skills=["python"],
            employer="100% Acme_Corp",
            title="lead",
            gpa_min=0.5,
            years_min=2,
            max_world_rank=100,
            degree_levels=[DegreeLevel.masters],
            languages=["arabic"],
        )
        sql, params = build_sql(query)
        assert "DROP TABLE candidates" not in sql
        assert "'; DROP TABLE candidates; --" in params

    def test_like_wildcards_in_user_input_are_escaped(self):
        _, params = build_sql(SearchQuery(employer="100% Acme_Corp"))
        assert params == ["%100\\% acme\\_corp%"]  # casefolded: the SQL folds the column too

    def test_skills_all_requires_every_skill(self):
        sql, params = build_sql(SearchQuery(skills=["python", "go"], skills_match=SkillsMatch.all))
        assert sql.count("FROM skills") == 2
        assert params == ["python", "go"]

    @pytest.mark.parametrize("skills", [[], ["   "], ["", "  "]])
    @pytest.mark.parametrize("match", list(SkillsMatch))
    def test_a_blank_skill_list_is_no_filter_at_all(self, skills, match):
        """An empty IN () is a syntax error, not a match-everything."""
        sql, params = build_sql(SearchQuery(skills=skills, skills_match=match))
        assert "FROM skills" not in sql
        assert params == []

    @pytest.mark.parametrize("field", ["institutions", "countries", "skills", "languages"])
    def test_no_list_filter_breaks_on_blank_entries(self, field):
        """Every list filter that becomes an IN clause must treat blanks as absent."""
        sql, params = build_sql(SearchQuery(**{field: ["  ", ""]}))
        assert "IN ()" not in sql
        assert params == []

    @pytest.mark.parametrize("field", ["employer", "title", "q"])
    @pytest.mark.parametrize("value", ["", "   "])
    def test_a_blank_text_filter_is_no_filter(self, field, value):
        """A whitespace-only substring would become LIKE '%%', i.e. everyone with a job."""
        sql, params = build_sql(SearchQuery(**{field: value}))
        assert "LIKE" not in sql
        assert "MATCH" not in sql
        assert params == []

    def test_surrounding_whitespace_is_ignored_in_text_filters(self):
        _, params = build_sql(SearchQuery(employer="  Peninsula Telecom  "))
        assert params == ["%peninsula telecom%"]

    def test_surrounding_whitespace_is_ignored_in_list_filters(self):
        _, params = build_sql(SearchQuery(institutions=["  Imperial College London  "]))
        assert params == ["Imperial College London"]

    def test_skills_any_requires_one_of_them(self):
        sql, params = build_sql(SearchQuery(skills=["Python", "Go"], skills_match=SkillsMatch.any))
        assert sql.count("FROM skills") == 1
        assert params == ["python", "go"]

    def test_rank_filter_can_include_or_exclude_unranked(self):
        with_unranked, _ = build_sql(SearchQuery(max_world_rank=50, include_unranked=True))
        without, _ = build_sql(SearchQuery(max_world_rank=50, include_unranked=False))
        assert "IS NULL" in with_unranked
        assert "IS NULL" not in without

    def test_excluding_unranked_works_without_a_rank_ceiling(self):
        """The option has to mean something on its own, not only beside --max-rank."""
        sql, params = build_sql(SearchQuery(include_unranked=False))
        assert "c.best_world_rank IS NOT NULL" in sql
        assert params == []

    def test_including_unranked_alone_adds_no_clause(self):
        sql, _ = build_sql(SearchQuery(include_unranked=True))
        assert "best_world_rank" not in sql

    @pytest.mark.parametrize(("field", "value"), [("limit", -1), ("offset", -1), ("limit", -100)])
    def test_negative_paging_is_rejected(self, field, value):
        """SQLite reads a negative LIMIT as no limit, so accepting one would invert intent."""
        with pytest.raises(ValueError, match="zero or more"):
            SearchQuery(**{field: value})

    def test_zero_limit_is_allowed_and_means_no_rows(self):
        sql, params = build_sql(SearchQuery(limit=0))
        assert "LIMIT ? OFFSET ?" in sql
        assert params[-2:] == [0, 0]

    def test_free_text_joins_the_fts_table(self):
        sql, params = build_sql(SearchQuery(q="kubernetes"))
        assert "candidates_fts MATCH ?" in sql
        assert params[0] == '"kubernetes"*'

    def test_relevance_sort_without_text_falls_back_to_combined_score(self):
        sql, _ = build_sql(SearchQuery(sort=Sort.relevance))
        assert "bm25" not in sql
        assert "education_score + c.experience_score" in sql

    def test_relevance_sort_with_text_uses_bm25(self):
        sql, _ = build_sql(SearchQuery(q="python", sort=Sort.relevance))
        assert "bm25(candidates_fts" in sql

    @pytest.mark.parametrize("sort", list(Sort))
    def test_every_sort_option_compiles(self, sort):
        sql, _ = build_sql(SearchQuery(q="python", sort=sort))
        assert "ORDER BY" in sql

    def test_ordering_always_has_a_stable_tie_break(self):
        sql, _ = build_sql(SearchQuery())
        assert sql.rstrip().endswith("c.id ASC")

    def test_limit_and_offset_are_bound_last(self):
        _, params = build_sql(SearchQuery(skills=["python"], limit=10, offset=20))
        assert params[-2:] == [10, 20]

    def test_offset_without_limit_still_applies(self):
        """SQLite ignores OFFSET without LIMIT, which would silently return the wrong page."""
        sql, params = build_sql(SearchQuery(offset=20))
        assert "LIMIT ? OFFSET ?" in sql
        assert params[-2:] == [-1, 20]

    def test_no_paging_clause_when_neither_is_set(self):
        sql, _ = build_sql(SearchQuery())
        assert "LIMIT" not in sql

    def test_any_tag_is_one_clause_over_the_lot(self):
        """ "Show me everything I marked" is a union, which is why tags default to any-of."""
        sql, params = build_sql(SearchQuery(tags=["shortlist", "phone screen"]))
        assert sql.count("FROM tags") == 1
        assert "t.tag_norm IN (?, ?)" in sql
        assert params[:2] == ["shortlist", "phone screen"]

    def test_all_tags_is_a_clause_each(self):
        sql, _ = build_sql(SearchQuery(tags=["shortlist", "phone screen"], tags_match=SkillsMatch.all))
        assert sql.count("FROM tags") == 2

    def test_tags_are_matched_case_insensitively(self):
        _, params = build_sql(SearchQuery(tags=["Shortlist"]))
        assert params[:1] == ["shortlist"]

    def test_blank_tags_are_not_a_filter(self):
        """An empty multiselect must not become "has a tag that is the empty string"."""
        sql, _ = build_sql(SearchQuery(tags=["", "  "]))
        assert "FROM tags" not in sql

    def test_untagged_only_asks_for_the_absence(self):
        sql, _ = build_sql(SearchQuery(untagged_only=True))
        assert "NOT EXISTS (SELECT 1 FROM tags" in sql

    def test_the_default_query_does_not_mention_tags(self):
        sql, _ = build_sql(SearchQuery())
        assert "tags" not in sql

    def test_featured_only_filters_rather_than_reorders(self):
        sql, _ = build_sql(SearchQuery(featured_only=True))
        assert "c.featured = 1" in sql

    def test_featured_first_leads_the_order_and_leaves_the_sort_behind_it(self):
        sql, _ = build_sql(SearchQuery(featured_first=True, sort=Sort.experience_then_education))
        assert "ORDER BY c.featured DESC, c.experience_score DESC, c.education_score DESC" in sql

    def test_featured_first_is_off_by_default(self):
        sql, _ = build_sql(SearchQuery())
        assert "c.featured" not in sql

    def test_featured_first_still_leads_a_relevance_search(self):
        """Relevance contributes no ORDER BY term of its own; the label must survive that."""
        sql, _ = build_sql(SearchQuery(q="python", sort=Sort.relevance, featured_first=True))
        assert "ORDER BY c.featured DESC" in sql


class TestRolePresets:
    """A position is a requirement plus what to rank the candidates meeting it by."""

    def test_every_position_has_a_rule(self):
        assert set(ROLE_PRESETS) == set(Role)

    def test_the_engineering_bands_do_not_overlap_and_leave_no_gap(self):
        """A candidate belongs to exactly one engineering band, whatever their years."""
        ladder = [ROLE_PRESETS[role].band for role in ENGINEERING]
        assert [upper for _, upper in ladder] == [4.0, 10.0, 15.0, None]
        for (_, lower_top), (upper_bottom, _) in itertools.pairwise(ladder):
            assert upper_bottom == lower_top  # they meet, and the lower bound is exclusive

    def test_a_research_position_filters_on_the_rung_rather_than_on_years(self):
        """A rung is decided on AI years and years spent leading, so a band of total experience
        cannot express it -- and one applied here would silently disagree with the stored rung."""
        for rung in SCIENCE:
            preset = ROLE_PRESETS[rung]
            assert preset.band is None
            applied = for_role(SearchQuery(), rung)
            assert (applied.positions, applied.years_min, applied.years_max) == ([rung], None, None)
            sql, params = build_sql(applied)
            assert "instr(c.positions, ?) > 0" in sql
            assert f",{rung.value}," in params
            assert "c.years_experience" not in sql

    def test_every_engineering_position_rules_a_doctorate_out(self):
        """The two ladders are exclusive: a doctorate is read on one of them, not both."""
        for role in ENGINEERING:
            applied = for_role(SearchQuery(), role)
            assert applied.exclude_doctorate and applied.positions == []
            sql, _ = build_sql(applied)
            # On the finished-doctorate flag: someone part-way through a PhD has not got one, and
            # the shortlist has to agree with the position tag their card carries.
            assert "c.holds_doctorate = 0" in sql

    def test_no_position_both_requires_and_excludes_a_doctorate(self):
        """A research rung asks for one by asking for the rung; nothing may do both."""
        for role in Role:
            applied = for_role(SearchQuery(), role)
            assert not (applied.exclude_doctorate and (applied.positions or applied.doctorate_only))

    def test_a_rung_is_asked_for_only_by_the_science_positions(self):
        asking = {role for role in Role if for_role(SearchQuery(), role).positions}
        assert asking == set(SCIENCE)

    def test_a_research_assistant_is_ranked_by_education_first(self):
        assert ROLE_PRESETS[Role.research_assistant].sort is Sort.education_then_experience

    def test_the_engineering_ladder_is_ranked_by_experience_first(self):
        for role in (Role.software_engineer, Role.senior_software_engineer, Role.principal_software_engineer):
            assert ROLE_PRESETS[role].sort is Sort.experience_then_education, role

    def test_applying_one_replaces_the_years_and_the_order(self):
        query = SearchQuery(years_min=1.0, years_max=2.0, sort=Sort.name, skills=["python"])
        applied = for_role(query, Role.senior_software_engineer)
        assert (applied.years_min, applied.years_min_exclusive, applied.years_max) == (10.0, True, 15.0)
        assert applied.sort is Sort.experience_then_education
        assert applied.skills == ["python"]  # the caller's other filters survive

    def test_an_exclusive_lower_bound_compiles_to_a_strict_comparison(self):
        """Otherwise a candidate with exactly ten years appears under two positions."""
        sql, _ = build_sql(for_role(SearchQuery(), Role.senior_software_engineer))
        assert "c.years_experience > ?" in sql
        inclusive, _ = build_sql(SearchQuery(years_min=10.0))
        assert "c.years_experience >= ?" in inclusive

    def test_shortlisting_for_a_position_reads_featured_candidates_first(self):
        for role in Role:
            applied = for_role(SearchQuery(), role)
            assert applied.featured_first, role
            sql, _ = build_sql(applied)
            assert "ORDER BY c.featured DESC" in sql

    def test_a_position_does_not_hide_anyone_who_is_not_featured(self):
        """Featured is an order, not a filter: the rest of the band must still be listed."""
        assert for_role(SearchQuery(), Role.software_engineer).featured_only is False

    def test_the_two_level_orders_break_ties_the_other_way_round(self):
        education_first, _ = build_sql(SearchQuery(sort=Sort.education_then_experience))
        experience_first, _ = build_sql(SearchQuery(sort=Sort.experience_then_education))
        assert "c.education_score DESC, c.experience_score DESC" in education_first
        assert "c.experience_score DESC, c.education_score DESC" in experience_first

    def test_each_position_can_say_what_it_applied(self):
        assert ROLE_PRESETS[Role.research_assistant].describe() == (
            "no doctorate, net experience up to 4 years, featured first, then education score, then experience score"
        )
        assert ROLE_PRESETS[Role.software_engineer].describe() == (
            "no doctorate, net experience over 4 up to 10 years, featured first, then experience score, "
            "then education score"
        )
        assert ROLE_PRESETS[Role.senior_scientist].describe() == (
            "a computing or mathematics doctorate and over 7 years of AI work, featured first, "
            "then education score, then experience score"
        )
        assert ROLE_PRESETS[Role.principal_scientist].describe() == (
            "a computing or mathematics doctorate, over 10 years of AI work and over 5 years leading, "
            "featured first, then education score, then experience score"
        )

    def test_every_position_can_say_what_it_applied(self):
        """A position with no description would print an empty rule to the reviewer."""
        for role in Role:
            assert ROLE_PRESETS[role].describe().endswith(SORT_DESCRIPTIONS[ROLE_PRESETS[role].sort])

    def test_every_order_has_a_description(self):
        """A surface explains the order it used; a missing one would print a raw enum value."""
        assert set(SORT_DESCRIPTIONS) == set(Sort)


class TestSeveralRungsAtOnce:
    """ "A software or senior software engineer" is a real request. One band cannot express it; an
    OR over the rungs can, and the rungs named need not be adjacent or even on the same ladder."""

    def test_one_rung_still_narrows_the_band_itself(self):
        """So the sidebar can show the reviewer the years it narrowed to."""
        applied = for_roles(SearchQuery(), [Role.senior_software_engineer])
        assert (applied.years_min, applied.years_max) == (10.0, 15.0)
        assert applied.positions == []

    def test_several_rungs_become_a_predicate_rather_than_a_band(self):
        applied = for_roles(SearchQuery(), [Role.software_engineer, Role.senior_software_engineer])
        assert applied.positions == [Role.software_engineer, Role.senior_software_engineer]
        assert (applied.years_min, applied.years_max) == (None, None)

    def test_the_same_rung_twice_is_one_rung(self):
        applied = for_roles(SearchQuery(), [Role.scientist, Role.scientist])
        assert applied.positions == [Role.scientist]

    def test_no_rung_leaves_the_query_alone(self):
        already = SearchQuery(skills=["python"])
        assert for_roles(already, []) == already

    def test_the_sql_asks_for_either_rung(self):
        """Several rungs are the stored placements ORed."""
        sql, params = build_sql(for_roles(SearchQuery(), [Role.software_engineer, Role.principal_software_engineer]))
        assert " OR " in sql
        assert ",software-engineer," in params and ",principal-software-engineer," in params

    def test_a_mixed_pair_does_not_veto_the_other_ladder(self):
        """Engineering rungs exclude finished doctorates and science rungs require one. Asking for
        both must not apply either veto, or the pair matches nobody."""
        applied = for_roles(SearchQuery(), [Role.principal_software_engineer, Role.scientist])
        assert applied.exclude_doctorate is False
        assert applied.doctorate_only is False
        sql, _ = build_sql(applied)
        assert "instr(c.positions, ?) > 0" in sql
