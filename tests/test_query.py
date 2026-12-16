"""Read-only SQL over the store: what it answers, what it refuses, and what it will not print.

The agent used to be handed the corpus as files and told to script over them. These are the
properties that make asking the database better than that -- and the ones that stop the answer
being another way to fill a context window.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from cvscan.query import MOST_IN_A_CELL, ROW_CEILING, QueryError, ask, schema, tabulated
from cvscan.scoring import Scorer
from cvscan.store import Store

from .conftest import TODAY, make_cv


def a_store(tmp_path: Path, *names: str) -> Store:
    """Candidates who carry contact details, because that is what the withholding is about.

    A fixture with no email would let every test here pass with the authorizer deleted -- the value
    would be NULL either way, and the tests would be checking the fixture rather than the code.
    """
    store = Store(tmp_path / "q.db")
    for index, name in enumerate(names or ("Amina Rahman",)):
        store.upsert(
            Scorer(today=TODAY).build(
                candidate_id=f"c{index}",
                source_path=f"/cvs/{index}.pdf",
                cv=make_cv(
                    full_name=name,
                    email=f"{name.split()[0].lower()}@example.com",
                    phone=f"+44 7700 9000{index:02d}",
                ),
            )
        )
    return store


class TestAskingTheStore:
    def test_a_question_about_every_candidate_is_one_statement(self, tmp_path: Path):
        """The point of the whole module: a count that used to mean writing every record to disk."""
        store = a_store(tmp_path, "Amina Rahman", "Chen Wei", "Omar Haddad")
        answer = ask("SELECT COUNT(*) AS n FROM candidates", db=store.path)
        assert answer.rows == (("3",),)

    def test_the_columns_come_back_named(self, tmp_path: Path):
        store = a_store(tmp_path)
        answer = ask("SELECT full_name, best_degree_level FROM candidates", db=store.path)
        assert answer.columns == ("full_name", "best_degree_level")

    def test_null_prints_as_nothing_rather_than_the_word_none(self, tmp_path: Path):
        """`None` in a table reads as a value a candidate has. Empty reads as the absence it is."""
        store = a_store(tmp_path)
        assert ask("SELECT NULL AS missing", db=store.path).rows == (("",),)

    def test_a_query_that_does_not_run_says_why(self, tmp_path: Path):
        store = a_store(tmp_path)
        with pytest.raises(QueryError, match="no such column"):
            ask("SELECT nonesuch FROM candidates", db=store.path)

    def test_a_database_that_is_not_there_says_so(self, tmp_path: Path):
        """Rather than opening an empty one and answering every question "no rows", which is the
        same answer a real store gives to a question nobody matches."""
        with pytest.raises(QueryError, match="no database"):
            ask("SELECT 1", db=tmp_path / "absent.db")


class TestNothingCanBeWritten:
    """Not by reading the statement, which is a thing one `WITH` gets past, but because the
    connection cannot write at all."""

    def test_a_delete_is_refused_by_the_engine(self, tmp_path: Path):
        store = a_store(tmp_path)
        with pytest.raises(QueryError, match="readonly"):
            ask("DELETE FROM candidates", db=store.path)
        assert ask("SELECT COUNT(*) AS n FROM candidates", db=store.path).rows == (("1",),)

    def test_an_update_hidden_behind_a_cte_is_refused_too(self, tmp_path: Path):
        """A rule about how a statement is spelled would let this one through."""
        store = a_store(tmp_path)
        with pytest.raises(QueryError, match="readonly"):
            ask("WITH x AS (SELECT 1) UPDATE candidates SET full_name = 'x'", db=store.path)

    def test_a_new_table_cannot_be_created(self, tmp_path: Path):
        store = a_store(tmp_path)
        with pytest.raises(QueryError, match="readonly"):
            ask("CREATE TABLE mine (a TEXT)", db=store.path)


class TestTheAnswerStaysSmall:
    """An answer that fills the agent's context has cost a turn rather than saved one."""

    def test_more_rows_than_asked_for_are_not_returned_and_are_reported(self, tmp_path: Path):
        store = a_store(tmp_path, "One", "Two", "Three", "Four")
        answer = ask("SELECT full_name FROM candidates", db=store.path, rows=2)
        assert len(answer) == 2
        assert answer.more is True
        assert "more rows" in tabulated(answer)

    def test_a_long_value_is_cut_and_the_cut_is_declared(self, tmp_path: Path):
        """An answer quoting half a value as though it were whole is worse than a short one."""
        store = a_store(tmp_path)
        answer = ask("SELECT hex(zeroblob(400)) AS long_one", db=store.path)
        assert len(answer.rows[0][0]) == MOST_IN_A_CELL + 3
        assert "cut to" in tabulated(answer)

    def test_asking_for_more_than_the_ceiling_does_not_get_it(self, tmp_path: Path):
        store = a_store(tmp_path, *[f"P{index}" for index in range(5)])
        answer = ask("SELECT full_name FROM candidates", db=store.path, rows=ROW_CEILING + 10_000)
        assert len(answer) == 5, "the ceiling bounds the request, not the corpus"

    def test_a_value_holding_a_tab_does_not_become_two_columns(self, tmp_path: Path):
        store = a_store(tmp_path)
        answer = ask("SELECT 'a\tb' AS one, 'c' AS two", db=store.path)
        assert tabulated(answer).splitlines()[1].split("\t") == ["a b", "c"]

    def test_no_rows_says_no_rows_rather_than_printing_a_bare_header(self, tmp_path: Path):
        store = a_store(tmp_path)
        assert "no rows matched" in tabulated(ask("SELECT full_name FROM candidates WHERE 0", db=store.path))

    def test_a_query_that_will_not_finish_is_abandoned(self, tmp_path: Path):
        """A chat turn hanging on a cross join reads to a reviewer as cvscan being broken."""
        store = a_store(tmp_path)
        with pytest.raises(QueryError, match="stopped"):
            ask(
                "WITH RECURSIVE forever(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM forever) "
                "SELECT COUNT(*) FROM forever",
                db=store.path,
                seconds=0.5,
            )


class TestSayingWhatThereIs:
    def test_the_schema_names_the_tables_and_their_columns(self, tmp_path: Path):
        store = a_store(tmp_path)
        text = schema(store.path)
        assert "CREATE TABLE candidates" in text
        assert "holds_doctorate" in text
        assert "CREATE TABLE education" in text

    def test_the_schema_names_the_scoring_columns_and_what_is_refused(self, tmp_path: Path):
        """An agent that does not know `ai_years` is a column concludes cvscan cannot answer for it;
        one that does not know `doc` is refused spends a turn discovering that mid-answer."""
        store = a_store(tmp_path)
        text = schema(store.path)
        assert "ai_years" in text and "effective_h_index" in text
        assert "candidates.doc" in text and "candidates_fts" in text

    def test_one_table_can_be_asked_for(self, tmp_path: Path):
        store = a_store(tmp_path)
        text = schema(store.path, tables=["education"])
        assert "CREATE TABLE education" in text
        assert "CREATE TABLE candidates" not in text

    def test_a_table_that_does_not_exist_lists_the_ones_that_do(self, tmp_path: Path):
        store = a_store(tmp_path)
        with pytest.raises(QueryError, match="candidates"):
            schema(store.path, tables=["nonesuch"])

    def test_an_empty_store_describes_itself_without_a_record_to_read(self, tmp_path: Path):
        """The glossary is sampled from a candidate. There may not be one yet."""
        store = Store(tmp_path / "empty.db")
        assert "CREATE TABLE candidates" in schema(store.path)


class TestWhatTheAgentIsNotGiven:
    """The analyst compares people. It has no use for how to reach them, and a list of every
    address in the corpus is the one thing here worth stealing -- which matters because a CV is
    attacker-controlled text and the agent reads CVs."""

    def test_contact_details_come_back_blank(self, tmp_path: Path):
        store = a_store(tmp_path)
        answer = ask("SELECT full_name, email, phone FROM candidates", db=store.path)
        assert answer.rows[0][0], "the name is still answered"
        assert answer.rows[0][1:] == ("", "")

    def test_an_alias_does_not_reach_around_it(self, tmp_path: Path):
        """Enforced at the read rather than by looking at the SQL, so renaming the column is not a
        way past it -- which is what a rule written against the text of a query would be."""
        store = a_store(tmp_path)
        answer = ask("SELECT email AS how_to_reach_them FROM candidates", db=store.path)
        assert answer.rows == (("",),)

    def test_a_subquery_does_not_either(self, tmp_path: Path):
        store = a_store(tmp_path)
        answer = ask("SELECT (SELECT phone FROM candidates LIMIT 1) AS p", db=store.path)
        assert answer.rows == (("",),)

    def test_the_schema_still_names_the_columns_that_are_withheld(self, tmp_path: Path):
        """Withholding the values, not the fact that cvscan holds them. An agent that cannot see
        the column would answer "cvscan has no contact details", which is false."""
        store = a_store(tmp_path)
        assert "email" in schema(store.path)


class TestOneRowIsEnoughToHurt:
    """The row cap and the cell cap bound what is *printed*. A single enormous value is built in
    memory and handed over before either of them is reached."""

    def test_a_value_too_large_to_build_is_refused(self, tmp_path: Path):
        store = a_store(tmp_path)
        with pytest.raises(QueryError, match="too big"):
            ask("SELECT hex(zeroblob(500000000))", db=store.path)

    def test_another_database_cannot_be_attached(self, tmp_path: Path):
        """`mode=ro` is about this file. ATTACH names another, and could name a writable one."""
        store = a_store(tmp_path)
        other = tmp_path / "other.db"
        other.write_bytes(b"")
        with pytest.raises(QueryError, match="not authorized"):
            ask(f"ATTACH DATABASE '{other}' AS other", db=store.path)


class TestTheRecordItselfIsNotQueryable:
    """Withholding a column is no use when the same values sit inside another one."""

    def test_the_stored_record_is_refused(self, tmp_path: Path):
        """`doc` is the whole candidate as JSON: contact details and the CV's full text included."""
        store = a_store(tmp_path)
        with pytest.raises(QueryError, match="prohibited"):
            ask("SELECT doc FROM candidates", db=store.path)

    def test_reaching_into_it_for_contact_details_is_refused(self, tmp_path: Path):
        """The way around the blanked columns, and the reason the whole column had to go."""
        store = a_store(tmp_path)
        with pytest.raises(QueryError, match="prohibited"):
            ask("SELECT json_extract(doc, '$.cv.email') FROM candidates", db=store.path)

    def test_the_search_index_is_refused(self, tmp_path: Path):
        """It is built from the CV's text, so it is both a way to read that text and, through
        MATCH, a way to ask whether a CV contains a given address."""
        store = a_store(tmp_path)
        with pytest.raises(QueryError):
            ask("SELECT candidate_id FROM candidates_fts WHERE candidates_fts MATCH 'example'", db=store.path)

    def test_what_the_record_was_read_for_is_a_column_instead(self, tmp_path: Path):
        """Refusing `doc` without this would take the feature away rather than secure it."""
        store = a_store(tmp_path)
        answer = ask(
            "SELECT full_name, ai_years, leadership_years, research_years, effective_h_index FROM candidates",
            db=store.path,
        )
        assert answer.columns == ("full_name", "ai_years", "leadership_years", "research_years", "effective_h_index")
        assert answer.rows[0][0] == "Amina Rahman"
