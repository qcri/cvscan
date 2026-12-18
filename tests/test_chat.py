"""Asking an agent about candidates: the workspace it reads, and what a conversation keeps.

No runtime is started here and nothing reaches the network. The harness is a subprocess and a paid
endpoint; what cvscan owns is the workspace it writes, the transcript it keeps, and the decision
about when a conversation can be continued rather than re-seeded -- all of which are testable
against a fake agent that answers from a script.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from cvscan.chat import (
    INDEX,
    UNTITLED,
    Answer,
    ChatBusy,
    ChatSettings,
    ChatUnavailable,
    HarnessAgent,
    Mentions,
    Progress,
    Step,
    Watch,
    fingerprint,
    mentioned,
    progress_from_event,
    recap,
    steps_from_events,
    title_for,
    workspace_name,
    write_workspace,
)
from cvscan.models import DegreeLevel, Discipline
from cvscan.pipeline import answer as run_chat
from cvscan.scoring import Scorer

from .conftest import make_cv, make_education, make_role


class FakeAgent:
    """An agent that answers from a script and records what it was asked."""

    def __init__(self, replies: list[Answer] | None = None) -> None:
        self.about = ""
        self.replies = replies or []
        self.asked: list[tuple[str, str | None]] = []
        self.closed = False
        self._mine: set[str] = set()

    def knows(self, harness_session_id: str | None) -> bool:
        return bool(harness_session_id) and harness_session_id in self._mine

    def ask(self, question: str, *, harness_session_id: str | None = None, watch: Watch | None = None) -> Answer:
        self.asked.append((question, harness_session_id))
        reply = self.replies.pop(0) if self.replies else Answer(text="I read them.", harness_session_id="dsh-1")
        if watch is not None:
            # As the harness does it: what it ran, then the answer a piece at a time.
            for step in reply.steps:
                watch(Progress(step=step))
            for word in reply.text.split(" "):
                watch(Progress(text=word + " "))
        if reply.harness_session_id:
            self._mine.add(reply.harness_session_id)
        return reply

    def close(self) -> None:
        self.closed = True


def a_candidate(scorer: Scorer, name: str = "Amina Rahman", candidate_id: str = "a1") -> object:
    cv = make_cv(
        full_name=name,
        education=[
            make_education(institution="MIT", degree_level=DegreeLevel.masters, discipline=Discipline.computing)
        ],
        experience=[make_role(employer="Acme", start="2019-01", end="2024-01")],
    )
    return scorer.build(candidate_id=candidate_id, source_path=f"/cvs/{candidate_id}.pdf", cv=cv, raw_text=f"{name} CV")


class TestSettings:
    def test_an_unconfigured_chat_says_which_variable_is_missing(self):
        """A reviewer who sees "chat is unavailable" and nothing else has to read the source."""
        settings = ChatSettings.from_env({})
        assert not settings.ready
        assert "CVSCAN_CHAT_BASE_URL" in settings.why_not_ready()
        assert "CVSCAN_CHAT_API_KEY" in settings.why_not_ready()

    def test_an_endpoint_and_a_key_are_enough(self):
        settings = ChatSettings.from_env({"CVSCAN_CHAT_BASE_URL": "https://x/v1", "CVSCAN_CHAT_API_KEY": "k"})
        assert settings.ready and settings.why_not_ready() == ""

    def test_a_capacity_that_is_not_a_number_does_not_take_the_chat_down(self):
        """It is a hint about the model, not the route: the default is a better answer than a stack
        trace when someone types `128k`."""
        settings = ChatSettings.from_env(
            {"CVSCAN_CHAT_BASE_URL": "https://x/v1", "CVSCAN_CHAT_API_KEY": "k", "CVSCAN_CHAT_CONTEXT_WINDOW": "128k"}
        )
        assert settings.ready and settings.context_window > 0


class TestTheWorkspace:
    def test_it_writes_a_record_and_the_cv_text_for_each_candidate(self, tmp_path, scorer):
        root = write_workspace(tmp_path / "ws", [a_candidate(scorer)])
        stem = workspace_name(a_candidate(scorer))
        record = json.loads((root / "candidates" / f"{stem}.json").read_text())
        assert record["cv"]["full_name"] == "Amina Rahman"
        assert (root / "candidates" / f"{stem}.txt").read_text() == "Amina Rahman CV"
        # The census is the index's job; the README's job is saying how to work here.
        assert "Amina Rahman" in (root / "index.tsv").read_text()

    def test_the_index_is_one_readable_row_per_candidate(self, tmp_path, scorer):
        """The rung between a README of paths and megabytes of records: the fields a shortlist is
        argued from, small enough for the agent to read whole."""
        people = [a_candidate(scorer, "Amina Rahman", "a1"), a_candidate(scorer, "Chen Wei", "c1")]
        root = write_workspace(tmp_path / "ws", people)
        header, *rows = (root / "index.tsv").read_text().splitlines()
        assert header.split("\t")[0] == "name" and header.split("\t")[-1] == "stem"
        assert [row.split("\t")[0] for row in rows] == ["Amina Rahman", "Chen Wei"]
        # Every row has a value for every column, and the stem names a file that exists.
        for row in rows:
            cells = row.split("\t")
            assert len(cells) == len(header.split("\t")), row
            assert (root / "candidates" / f"{cells[-1]}.json").is_file()

    def test_the_index_says_when_no_role_was_judged_rather_than_zero(self, tmp_path, scorer):
        person = a_candidate(scorer)
        assert not person.ai_work_assessed, "the fixture's roles carry no ai_work"
        header, row = (write_workspace(tmp_path / "ws", [person]) / "index.tsv").read_text().splitlines()
        cells = dict(zip(header.split("\t"), row.split("\t"), strict=True))
        assert (cells["ai_years"], cells["leading_years"]) == ("not assessed", "not assessed")

    def test_the_sizes_in_the_readme_are_the_sizes_on_disk(self, tmp_path, scorer):
        """The persona tells the agent to trust these numbers. An Arabic CV is two bytes a character,
        and a size counted in characters would send it into the one file it was told it could read."""
        arabic = "مهندس برمجيات " * 400
        person = a_candidate(scorer)
        people = [person.model_copy(update={"raw_text": arabic})]
        root = write_workspace(tmp_path / "ws", people)
        readme = (root / "README.md").read_text()
        on_disk = (root / "candidates" / f"{workspace_name(person)}.txt").stat().st_size
        assert on_disk > len(arabic), "the text is wider than one byte a character"
        assert f"{-(-on_disk // 1024)} KB" in readme, readme

    def test_an_empty_cv_text_is_not_advertised_as_a_kilobyte(self, tmp_path, scorer):
        """A size hint that invents content wastes a read on a file with nothing in it."""
        people = [a_candidate(scorer).model_copy(update={"raw_text": ""})]
        readme = (write_workspace(tmp_path / "ws", people) / "README.md").read_text()
        assert "largest here: empty" in readme, readme

    def test_the_readme_says_how_to_work_at_scale_rather_than_listing_everyone(self, tmp_path, scorer):
        """Three hundred candidates once put forty kilobytes of filenames in the agent's context and
        called the megabyte-sized jsonl the place to count things. It read it, twice, and had no room
        left to answer in."""
        people = [a_candidate(scorer, f"Person {index}", f"p{index}") for index in range(30)]
        readme = (write_workspace(tmp_path / "ws", people) / "README.md").read_text()
        assert "index.tsv" in readme
        assert "cvquery" in readme, readme
        assert len(readme) < 4_000, f"the README is {len(readme)} characters of context"
        assert "candidates/person-0" not in readme, "the census belongs in the index"

    def test_every_record_is_not_written_out_again_for_every_question(self, tmp_path, scorer):
        """Counting used to mean a megabyte of records rebuilt before each turn. It is a query now,
        and the query reaches the whole corpus rather than only this conversation."""
        people = [a_candidate(scorer, "Amina Rahman", "a1"), a_candidate(scorer, "Chen Wei", "c1")]
        root = write_workspace(tmp_path / "ws", people)
        assert not (root / "candidates.jsonl").exists()
        assert "cvquery" in (root / "README.md").read_text()

    def test_the_readme_explains_the_fields_the_records_use(self, tmp_path, scorer):
        """Left out, the agent guesses what `years_experience` means -- and it is a net figure."""
        text = (write_workspace(tmp_path / "ws", [a_candidate(scorer)]) / "README.md").read_text()
        for field in ("years_experience", "ai_years", "featured_for", "fits_roles", "education_score"):
            assert field in text

    def test_a_candidate_dropped_from_the_conversation_leaves_no_files_behind(self, tmp_path, scorer):
        """Their record and their CV text go, and the index stops naming them. `cvquery` still
        reaches them, deliberately: it answers over the whole store, which is what makes "how does
        this one compare to the rest" a question the agent can answer at all."""
        both = [a_candidate(scorer, "Amina Rahman", "a1"), a_candidate(scorer, "Chen Wei", "c1")]
        root = write_workspace(tmp_path / "ws", both)
        write_workspace(root, both[:1])
        remaining = sorted(path.name for path in (root / "candidates").iterdir())
        assert not any("chen" in name for name in remaining)
        assert "Chen Wei" not in (root / INDEX).read_text()

    def test_the_agents_own_files_survive_the_next_question(self, tmp_path, scorer):
        """A script it wrote in turn one is its working memory, not cvscan's to delete."""
        root = write_workspace(tmp_path / "ws", [a_candidate(scorer)])
        (root / "count.py").write_text("print('mine')")
        (root / "candidates" / "notes.md").write_text("what I found")
        (root / "candidates" / "scratch").mkdir()
        write_workspace(root, [a_candidate(scorer)])
        assert (root / "count.py").read_text() == "print('mine')"
        assert (root / "candidates" / "notes.md").read_text() == "what I found"
        assert (root / "candidates" / "scratch").is_dir()

    def test_a_directory_where_a_record_belongs_does_not_break_the_conversation(self, tmp_path, scorer):
        """The agent may write here, and nothing stops it creating a directory named `README.md`.
        Left alone, every later question fails before the model runs."""
        root = write_workspace(tmp_path / "ws", [a_candidate(scorer)])
        (root / "README.md").unlink()
        (root / "README.md").mkdir()
        (root / INDEX).unlink()
        (root / INDEX).mkdir()
        stem = workspace_name(a_candidate(scorer))
        (root / "candidates" / f"{stem}.json").unlink()
        (root / "candidates" / f"{stem}.json").mkdir()

        write_workspace(root, [a_candidate(scorer)])
        assert (root / "README.md").is_file()
        assert (root / INDEX).is_file()
        assert json.loads((root / "candidates" / f"{stem}.json").read_text())["id"] == "a1"

    def test_a_directory_left_where_a_dropped_candidate_was_is_swept_too(self, tmp_path, scorer):
        both = [a_candidate(scorer, "Amina Rahman", "a1"), a_candidate(scorer, "Chen Wei", "c1")]
        root = write_workspace(tmp_path / "ws", both)
        gone = root / "candidates" / f"{workspace_name(both[1])}.json"
        gone.unlink()
        gone.mkdir()
        write_workspace(root, both[:1])
        assert not gone.exists()

    def test_a_record_the_agent_edited_is_restored_next_turn(self, tmp_path, scorer):
        """cvscan's copy of a candidate is authoritative: the agent may write here, and an answer
        must not come from a record it rewrote."""
        root = write_workspace(tmp_path / "ws", [a_candidate(scorer)])
        stem = workspace_name(a_candidate(scorer))
        (root / "candidates" / f"{stem}.json").write_text("tampered\n")
        write_workspace(root, [a_candidate(scorer)])
        assert json.loads((root / "candidates" / f"{stem}.json").read_text())["id"] == "a1"


class TestReadingTheEventStream:
    def test_tool_calls_become_readable_steps(self):
        events = [
            {"type": "assistant/chunk", "data": {}},
            {"type": "tool/call", "data": {"name": "read", "arguments": '{"file_path": "candidates.jsonl"}'}},
            {"type": "tool/call", "data": {"name": "bash", "arguments": {"command": "python count.py"}}},
            {"type": "tool/result", "data": {}},
        ]
        assert steps_from_events(events) == [
            Step("read", "candidates.jsonl"),
            Step("bash", "python count.py"),
        ]

    def test_an_argument_that_is_not_json_is_still_shown(self):
        steps = steps_from_events([{"type": "tool/call", "data": {"name": "bash", "arguments": "not json"}}])
        assert steps == [Step("bash", "not json")]

    def test_a_call_with_no_arguments_is_just_its_name(self):
        assert steps_from_events([{"type": "tool/call", "data": {"name": "todo_write"}}]) == [Step("todo_write", "")]


class TestWatchingATurn:
    """The events a person watching a turn should see, and the ones they should not.

    The shapes here were read off a live harness run: text arrives as `text-delta` chunks a few
    characters at a time, and a tool call arrives once, already decided.
    """

    def test_a_text_delta_is_the_answer_being_written(self):
        event = {"type": "assistant/chunk", "data": {"chunk": {"type": "text-delta", "index": 0, "text": " sunny"}}}
        assert progress_from_event(event) == Progress(text=" sunny")

    def test_a_tool_call_is_a_step(self):
        event = {"type": "tool/call", "data": {"name": "bash", "arguments": {"command": "ls"}}}
        assert progress_from_event(event) == Progress(step=Step("bash", "ls"))

    def test_the_bookkeeping_in_between_is_not_shown(self):
        """Block boundaries, argument deltas and finished messages are for the model, not a reader:
        showing them would repeat the answer and narrate the shape of the protocol."""
        for event in (
            {"type": "assistant/chunk", "data": {"chunk": {"type": "block-start", "blockType": "text"}}},
            {"type": "assistant/chunk", "data": {"chunk": {"type": "tool-call-delta", "argumentsDelta": '{"f'}}},
            {"type": "assistant/chunk", "data": {"chunk": {"type": "text-delta", "text": ""}}},
            {"type": "assistant/message", "data": {"message": {"content": [{"type": "text", "text": "done"}]}}},
            {"type": "turn/end", "data": {"reason": "completed"}},
            {"type": "assistant/chunk", "data": {}},
        ):
            assert progress_from_event(event) is None, event

    def _relay(self, settings, tmp_path, watch):
        agent = HarnessAgent(settings, tmp_path / "ws", tmp_path / "sessions")
        return agent._relay("session-1", watch)

    def _note(self, session_id, event):
        return SimpleNamespace(method="session.event", payload={"sessionId": session_id, "event": event})

    def test_only_this_conversation_is_relayed(self, tmp_path, monkeypatch):
        """A sub-session's work is not part of the answer the SDK assembles, so showing it would put
        steps in front of a reviewer that the stored transcript then denies happening."""
        monkeypatch.setenv("CVSCAN_CHAT_BASE_URL", "https://example.invalid/v1")
        monkeypatch.setenv("CVSCAN_CHAT_API_KEY", "unused")
        seen: list[Progress] = []
        relay = self._relay(ChatSettings.from_env(), tmp_path, seen.append)
        call = {"type": "tool/call", "data": {"name": "read", "arguments": {"file_path": "cv.txt"}}}
        relay(self._note("session-1", call))
        relay(self._note("session-2", call))
        relay(SimpleNamespace(method="session.status", payload={"sessionId": "session-1", "status": "idle"}))
        relay(SimpleNamespace(method="session.event", payload={"sessionId": "session-1", "event": "not a dict"}))
        assert seen == [Progress(step=Step("read", "cv.txt"))]

    def test_a_watcher_that_fails_does_not_take_the_answer_with_it(self, tmp_path, monkeypatch):
        """The answer is most of the way written by the time anything renders; losing it to a
        display problem would be the worse failure. It stops relaying rather than raising."""
        monkeypatch.setenv("CVSCAN_CHAT_BASE_URL", "https://example.invalid/v1")
        monkeypatch.setenv("CVSCAN_CHAT_API_KEY", "unused")
        calls: list[Progress] = []

        def angry(progress: Progress) -> None:
            calls.append(progress)
            raise RuntimeError("the browser went away")

        relay = self._relay(ChatSettings.from_env(), tmp_path, angry)
        chunk = {"type": "assistant/chunk", "data": {"chunk": {"type": "text-delta", "text": "hi"}}}
        relay(self._note("session-1", chunk))
        relay(self._note("session-1", chunk))
        assert len(calls) == 1

    def test_no_watcher_means_no_relay_at_all(self, tmp_path, monkeypatch):
        """Nothing to show, nothing to subscribe: the harness is not asked for notifications."""
        monkeypatch.setenv("CVSCAN_CHAT_BASE_URL", "https://example.invalid/v1")
        monkeypatch.setenv("CVSCAN_CHAT_API_KEY", "unused")
        assert self._relay(ChatSettings.from_env(), tmp_path, None) is None


class TestNamesInAMessage:
    """A turn's names are a way into the records behind them, so they have to be found reliably."""

    def _people(self, *names: str):
        return [SimpleNamespace(display_name=name, id=name.lower().replace(" ", "-")) for name in names]

    def test_a_full_name_is_a_mention(self):
        people = self._people("Amina Rahman", "Wei Chen")
        assert [p.display_name for p in mentioned("Amina Rahman has more papers.", people)] == ["Amina Rahman"]

    def test_a_surname_on_its_own_counts_when_only_one_person_carries_it(self):
        people = self._people("Amina Rahman", "Wei Chen")
        named = mentioned("Rahman leads on h-index, though Chen has shipped more.", people)
        assert [p.display_name for p in named] == ["Amina Rahman", "Wei Chen"]

    def test_a_shared_surname_needs_the_whole_name(self):
        """Two people called Rahman: a link on the wrong record is worse than no link."""
        people = self._people("Amina Rahman", "Karim Rahman")
        assert mentioned("Rahman leads on h-index.", people) == []
        assert [p.display_name for p in mentioned("Karim Rahman leads.", people)] == ["Karim Rahman"]

    def test_names_are_read_in_the_order_the_sentence_uses_them(self):
        people = self._people("Amina Rahman", "Wei Chen")
        named = mentioned("Wei Chen has more papers than Amina Rahman.", people)
        assert [p.display_name for p in named] == ["Wei Chen", "Amina Rahman"]

    def test_a_name_inside_another_word_is_not_a_mention(self):
        """Whole words only, or "Ali" would light up every sentence about alignment."""
        people = self._people("Ali Hassan", "Sara Ng")
        assert mentioned("Alignment work at an NGO, with Hassanabad in the address.", people) == []

    def test_a_surname_too_short_to_be_distinctive_is_left_alone(self):
        people = self._people("Sara Ng")
        assert mentioned("Ng is not a word boundary away from anything.", people) == []
        assert [p.display_name for p in mentioned("Sara Ng is.", people)] == ["Sara Ng"]

    def test_but_a_short_whole_name_still_counts(self):
        """The guard is about surnames standing in for a person, not about how long a name is: a
        candidate whose whole name is two words of two letters is still that candidate."""
        people = self._people("Li Wu")
        assert [p.display_name for p in mentioned("Li Wu has the higher h-index.", people)] == ["Li Wu"]

    def test_case_and_punctuation_do_not_hide_a_name(self):
        people = self._people("Amina Rahman")
        assert mentioned("(amina rahman), who leads.", people)

    def test_the_longest_name_at_one_place_wins(self):
        """With a Smith and a John Smith on the shortlist, "John Smith leads" named one of them."""
        people = self._people("John", "John Smith")
        assert [p.display_name for p in mentioned("John Smith leads.", people)] == ["John Smith"]

    def test_but_the_shorter_name_still_counts_where_it_stands_alone(self):
        """Every occurrence is considered, not just the first: being swallowed once is not being
        absent from the message."""
        people = self._people("John", "John Smith")
        named = mentioned("John Smith leads, and John alone later.", people)
        assert [p.display_name for p in named] == ["John Smith", "John"]

    def test_a_name_in_a_path_or_a_filename_is_a_citation_not_a_mention(self):
        """The agent quotes the files it read. A button per cited path turns a careful answer into a
        wall of names, and the answer was about people, not about its workspace."""
        people = self._people("Amina Rahman", "MD S. Hussain")
        assert mentioned("See candidates/Amina Rahman.txt for details.", people) == []
        assert mentioned("Read candidates/md-s.-hussain-ee47.json first.", people) == []

    def test_a_name_ending_a_sentence_is_still_a_mention(self):
        """A full stop is glue only when a word follows it, or every name at the end of a sentence
        would read as a filename."""
        people = self._people("Amina Rahman")
        assert [p.display_name for p in mentioned("The strongest is Amina Rahman.", people)] == ["Amina Rahman"]

    def test_a_surname_earlier_than_the_full_name_still_sets_the_order(self):
        """The links read in the order the sentence used them, and the sentence used the surname
        first. Collecting only the full name would put her second."""
        people = self._people("Amina Rahman", "Wei Chen")
        named = mentioned("Rahman beats Wei Chen; Amina Rahman also has more papers.", people)
        assert [p.display_name for p in named] == ["Amina Rahman", "Wei Chen"]

    def test_a_name_the_agent_showed_in_code_is_not_a_mention(self):
        """The agent shows its work. A grep for a surname is a command it ran, not a claim about a
        person, and the blanking keeps the offsets so the rest of the sentence still orders."""
        people = self._people("Amina Rahman", "Wei Chen")
        assert mentioned('I ran `grep "Rahman" candidates/*.txt` and found nothing.', people) == []
        named = mentioned("`grep Rahman` found Wei Chen instead.", people)
        assert [p.display_name for p in named] == ["Wei Chen"]

    def test_an_address_or_a_handle_is_not_a_mention(self):
        people = self._people("Amina Rahman")
        assert mentioned("Contact rahman@example.com for details.", people) == []

    def test_two_cvs_with_one_name_are_both_offered(self):
        """A corpus has two people with one name, and one name with two CVs; dropping either would
        hide a record the turn was talking about."""
        people = [
            SimpleNamespace(display_name="John Smith", id="x"),
            SimpleNamespace(display_name="John Smith", id="y"),
        ]
        assert [p.id for p in mentioned("John Smith leads.", people)] == ["x", "y"]

    def test_the_matcher_is_built_once_for_a_whole_transcript(self):
        """The UI reuses it down forty turns rather than rebuilding per message."""
        people = self._people("Amina Rahman", "Wei Chen")
        matcher = Mentions(people)
        assert [p.display_name for p in matcher.of("Amina Rahman leads.")] == ["Amina Rahman"]
        assert [p.display_name for p in matcher.of("Wei Chen leads.")] == ["Wei Chen"]
        assert matcher.of("Nobody here.") == []

    def test_a_conversation_with_nobody_left_in_it_matches_nothing(self):
        """Every candidate deleted since: an empty pattern would match every position in the text."""
        assert Mentions([]).of("Amina Rahman leads.") == []

    def test_a_message_naming_nobody_gets_no_links(self):
        assert mentioned("None of them has an h-index on record.", self._people("Amina Rahman")) == []


class TestConversations:
    def _session(self, store, scorer, question="Who is stronger?"):
        store.upsert(a_candidate(scorer))
        return store.start_chat(["a1"], title_for(question))

    def test_a_turn_stores_the_question_the_answer_and_the_steps(self, store, scorer):
        session = self._session(store, scorer)
        agent = FakeAgent([Answer(text="Amina.", harness_session_id="dsh-1", steps=[Step("read", "a.json")])])

        run_chat(store, session.id, "Who is stronger?", agent=agent)

        stored = store.chat_session(session.id)
        assert [(m.role, m.text) for m in stored.messages] == [("user", "Who is stronger?"), ("assistant", "Amina.")]
        assert stored.messages[1].steps == ["read: a.json"]
        assert stored.harness_session_id == "dsh-1"

    def test_a_second_question_continues_the_same_harness_session(self, store, scorer):
        """While the runtime lives, the agent keeps its own context and needs no history back."""
        session = self._session(store, scorer)
        agent = FakeAgent(
            [Answer(text="First.", harness_session_id="dsh-1"), Answer(text="Second.", harness_session_id="dsh-1")]
        )

        run_chat(store, session.id, "First question?", agent=agent)
        run_chat(store, session.id, "And the second?", agent=agent)

        assert agent.asked[1] == ("And the second?", "dsh-1")
        assert "Earlier in this conversation" not in agent.asked[1][0]

    def test_a_conversation_reopened_later_carries_its_own_history_back(self, store, scorer):
        """A new runtime cannot adopt the old session -- the harness reads that as a collision -- so
        the transcript cvscan kept is what makes the conversation continuous."""
        session = self._session(store, scorer)
        run_chat(
            store, session.id, "Who is stronger?", agent=FakeAgent([Answer(text="Amina.", harness_session_id="dsh-1")])
        )

        later = FakeAgent([Answer(text="Because of her Go work.", harness_session_id="dsh-2")])
        run_chat(store, session.id, "Why?", agent=later)

        asked, continuing = later.asked[0]
        assert continuing == "dsh-1"  # offered, and refused by a runtime that does not own it
        assert "Earlier in this conversation" in asked
        assert "Who is stronger?" in asked and "Amina." in asked
        assert asked.rstrip().endswith("Why?")
        # And the new question appears once: the recap is read before it is stored.
        assert asked.count("Why?") == 1
        assert store.chat_session(session.id).harness_session_id == "dsh-2"

    def test_a_changed_candidate_set_gets_a_fresh_start_rather_than_the_old_context(self, store, scorer):
        """A live runtime holds the records it has read. Dropping a candidate from the conversation
        has to stop it being answerable, and rewriting the files alone does not do that."""
        store.upsert(a_candidate(scorer, "Chen Wei", "c1"))
        session = self._session(store, scorer)
        store.rename_chat(session.id, "two people")
        with store.connect() as conn:
            conn.execute("UPDATE chat_sessions SET candidate_ids = ? WHERE id = ?", ('["a1", "c1"]', session.id))

        agent = FakeAgent(
            [Answer(text="Both.", harness_session_id="dsh-1"), Answer(text="One.", harness_session_id="dsh-2")]
        )
        run_chat(store, session.id, "Compare them?", agent=agent)

        store.delete("c1")
        run_chat(store, session.id, "And now?", agent=agent)

        asked, continuing = agent.asked[1]
        assert continuing == "dsh-1"  # offered...
        assert "Earlier in this conversation" in asked  # ...and refused: the set is not the same

    def test_the_same_candidates_keep_the_same_runtime(self, store, scorer):
        session = self._session(store, scorer)
        agent = FakeAgent(
            [Answer(text="A.", harness_session_id="dsh-1"), Answer(text="B.", harness_session_id="dsh-1")]
        )
        run_chat(store, session.id, "First?", agent=agent)
        run_chat(store, session.id, "Second?", agent=agent)
        assert "Earlier in this conversation" not in agent.asked[1][0]

    def test_the_records_are_rewritten_before_every_question(self, store, scorer):
        """A rescore between two questions must not leave the second answering from stale scores."""
        session = self._session(store, scorer)
        run_chat(store, session.id, "First?", agent=FakeAgent())
        workspace = store.chat_workspace(session.id)
        record = next((workspace / "candidates").glob("*.json"))
        record.write_text("tampered\n")
        run_chat(store, session.id, "Second?", agent=FakeAgent())
        assert json.loads(record.read_text())["id"] == "a1"

    def test_a_watcher_is_told_what_is_happening_while_it_happens(self, store, scorer):
        """So a surface can show the turn instead of a spinner. The steps arrive before the text
        because that is the order the agent works in: run something, then write about it."""
        session = self._session(store, scorer)
        seen: list[Progress] = []
        reply = Answer(text="Amina is.", harness_session_id="dsh-1", steps=[Step("read", "cv.txt")])
        run_chat(store, session.id, "Who is stronger?", agent=FakeAgent([reply]), watch=seen.append)
        assert seen[0] == Progress(step=Step("read", "cv.txt"))
        assert "".join(progress.text for progress in seen).strip() == "Amina is."

    def test_an_empty_answer_says_why_it_is_empty(self, store, scorer):
        """A turn that ran out of room and a turn that broke both leave nothing to show. "The agent
        returned nothing" left a reviewer with no idea whether to ask again or ask smaller."""
        session = self._session(store, scorer)
        run_chat(
            store,
            session.id,
            "Rank all three hundred.",
            agent=FakeAgent([Answer(text="", harness_session_id="dsh-1", finish_reason="max-tokens")]),
        )
        answer = store.chat_session(session.id).messages[-1].text
        assert "filled the model's context" in answer, answer
        assert "fewer candidates" in answer

    def test_a_provider_s_own_word_for_running_out_of_room_still_explains_itself(self, store, scorer):
        """The route is any OpenAI-compatible endpoint, and "length", "max_tokens" and "max-tokens"
        are the same event to a reviewer."""
        for reason in ("length", "max_tokens", "MAX-TOKENS", "context_length"):
            session = self._session(store, scorer)
            run_chat(
                store,
                session.id,
                "Rank them all.",
                agent=FakeAgent([Answer(text="", harness_session_id="dsh-1", finish_reason=reason)]),
            )
            answer = store.chat_session(session.id).messages[-1].text
            assert "filled the model's context" in answer, (reason, answer)

    def test_an_unfamiliar_reason_is_still_named(self, store, scorer):
        """One word about what happened beats a shrug, even when cvscan has not seen it before."""
        session = self._session(store, scorer)
        run_chat(
            store,
            session.id,
            "Why?",
            agent=FakeAgent([Answer(text="", harness_session_id="dsh-1", finish_reason="quota_exhausted")]),
        )
        assert "ended as quota-exhausted" in store.chat_session(session.id).messages[-1].text

    def test_an_empty_answer_with_no_reason_says_that_much(self, store, scorer):
        session = self._session(store, scorer)
        run_chat(store, session.id, "Why?", agent=FakeAgent([Answer(text="", harness_session_id="dsh-2")]))
        assert store.chat_session(session.id).messages[-1].text == "(the agent returned nothing.)"

    def test_an_agent_that_fails_leaves_the_question_in_the_transcript(self, store, scorer):
        """A reviewer needs to see what they asked and what happened to it."""

        class Broken(FakeAgent):
            def ask(self, question, *, harness_session_id=None, watch=None):
                raise RuntimeError("the endpoint refused")

        session = self._session(store, scorer)
        with pytest.raises(RuntimeError):
            run_chat(store, session.id, "Who is stronger?", agent=Broken())
        roles = [(m.role, m.text) for m in store.chat_session(session.id).messages]
        assert roles[0] == ("user", "Who is stronger?")
        assert "could not answer" in roles[1][1]

    def test_a_runtime_that_cannot_even_start_still_leaves_the_exchange(self, store, scorer):
        """No endpoint configured, or the SDK missing: the reviewer sees an error, and the
        conversation has to show what they asked and what happened to it."""
        session = self._session(store, scorer)
        with pytest.raises(ChatUnavailable):
            run_chat(store, session.id, "Who is stronger?", settings=ChatSettings())
        roles = [(m.role, m.text) for m in store.chat_session(session.id).messages]
        assert roles[0] == ("user", "Who is stronger?")
        assert "could not answer" in roles[1][1]

    def test_a_conversation_about_a_deleted_candidate_still_opens(self, store, scorer):
        """The record is gone; the conversation is still a thing that happened."""
        session = self._session(store, scorer)
        store.delete("a1")
        run_chat(store, session.id, "Who was that?", agent=FakeAgent())
        assert len(store.chat_session(session.id).messages) == 2

    def test_an_unknown_conversation_is_an_error_not_a_new_one(self, store):
        from cvscan.chat import ChatUnavailable

        with pytest.raises(ChatUnavailable):
            run_chat(store, "nope", "Anything?", agent=FakeAgent())


class TestFingerprints:
    def test_the_same_records_are_the_same_conversation(self, scorer):
        """What a turn compares is what the store returned, which does not change between reads."""
        stored = a_candidate(scorer)
        assert fingerprint([stored]) == fingerprint([stored])

    def test_order_does_not_change_it(self, scorer):
        people = [a_candidate(scorer, "Amina Rahman", "a1"), a_candidate(scorer, "Chen Wei", "c1")]
        assert fingerprint(people) == fingerprint(list(reversed(people)))

    def test_dropping_someone_changes_it(self, scorer):
        people = [a_candidate(scorer, "Amina Rahman", "a1"), a_candidate(scorer, "Chen Wei", "c1")]
        assert fingerprint(people) != fingerprint(people[:1])

    def test_and_so_does_anything_that_rewrites_a_record(self, scorer):
        """A runtime holding the old record in its context has to be replaced, not continued -- and
        a rescore or an h-index lookup on the same day changes what a record says without changing
        its id or the date it was scored for."""
        before = a_candidate(scorer)
        assert fingerprint([before]) != fingerprint([before.model_copy(update={"scholar_h_index": 21})])
        assert fingerprint([before]) != fingerprint([before.model_copy(update={"raw_text": "rewritten"})])


class TestStoredSessions:
    def test_the_same_candidate_named_twice_is_one_candidate(self, store, scorer):
        """`--who X --who X` would otherwise have the agent compare somebody to themself."""
        store.upsert(a_candidate(scorer))
        session = store.start_chat(["a1", "a1", "a1"], "Twice")
        assert session.candidate_ids == ["a1"]
        assert store.chat_session(session.id).candidate_ids == ["a1"]

    def test_sessions_list_newest_first(self, store, scorer):
        """Two candidates each, because a conversation about exactly one lives on that candidate's
        profile and is deliberately kept out of this list."""
        store.upsert(a_candidate(scorer, "Amina Rahman", "a1"))
        store.upsert(a_candidate(scorer, "Chen Wei", "c1"))
        first = store.start_chat(["a1", "c1"], "Older")
        second = store.start_chat(["a1", "c1"], "Newer")
        store.add_chat_message(second.id, "user", "hello")
        assert next(s.id for s in store.chat_sessions()) == second.id
        assert {s.id for s in store.chat_sessions()} == {first.id, second.id}

    def test_deleting_one_takes_its_messages_its_workspace_and_the_harness_log(self, store, scorer):
        """All three hold what the conversation was about; a delete that left any would not be one."""
        store.upsert(a_candidate(scorer))
        session = store.start_chat(["a1"], "Doomed")
        run_chat(store, session.id, "Who?", agent=FakeAgent())
        workspace = store.chat_workspace(session.id)
        harness = store.chat_harness_sessions(session.id)
        harness.mkdir(parents=True, exist_ok=True)
        (harness / "session.jsonl").write_text("{}")
        assert workspace.exists()

        assert store.delete_chat(session.id) is True
        assert store.chat_session(session.id) is None
        assert not workspace.exists()
        assert not harness.exists()

    def test_two_writers_on_one_conversation_do_not_collide(self, store, scorer):
        """A UI tab and a CLI asking at once must not lose an exchange to a duplicate position."""
        store.upsert(a_candidate(scorer))
        session = store.start_chat(["a1"], "Busy")
        positions = [store.add_chat_message(session.id, "user", f"q{index}") for index in range(5)]
        assert positions == [0, 1, 2, 3, 4]
        assert [m.text for m in store.chat_session(session.id).messages] == [f"q{index}" for index in range(5)]

    def test_renaming_one_keeps_its_messages(self, store, scorer):
        store.upsert(a_candidate(scorer))
        session = store.start_chat(["a1"], "First question")
        store.add_chat_message(session.id, "user", "hello")
        assert store.rename_chat(session.id, "Backend shortlist") is True
        renamed = store.chat_session(session.id)
        assert renamed.title == "Backend shortlist" and len(renamed.messages) == 1

    def test_a_title_is_the_question_it_started_with(self):
        assert title_for("  Which of these two has more Go?  ") == "Which of these two has more Go?"
        assert title_for("x" * 80).endswith("...")
        assert title_for("") == "New conversation"


class TestRecap:
    def test_it_reads_as_history_rather_than_as_a_question(self):
        text = recap([("user", "Who is stronger?"), ("assistant", "Amina.")])
        assert "The reviewer asked: Who is stronger?" in text
        assert "You answered: Amina." in text
        assert text.rstrip().endswith("The reviewer now asks:")

    def test_a_short_conversation_comes_back_whole(self):
        """Three exchanges cost nothing to carry, and a follow-up may lean on any of them."""
        messages = [(role, f"{role}-{index}") for index in range(3) for role in ("user", "assistant")]
        text = recap(messages)
        assert all(f"{role}-{index}" in text for index in range(3) for role in ("user", "assistant"))
        assert "not shown" not in text

    def test_a_long_one_keeps_what_fits_and_says_what_did_not(self):
        messages = [(role, f"{role}-{index}") for index in range(10) for role in ("user", "assistant")]
        text = recap(messages, budget=60)
        assert "assistant-9" in text and "assistant-0" not in text
        assert "earlier turn(s) are not shown" in text

    def test_a_long_answer_is_trimmed_rather_than_dropped(self):
        text = recap([("assistant", "x" * 5000)], budget=200)
        assert "..." in text and len(text) < 500

    def test_nothing_to_recap_is_nothing(self):
        assert recap([]) == ""
        assert recap([("user", "   ")]) == ""


class TestOneTurnAtATime:
    """A turn is not one write. It reads the transcript, writes the question, spends a minute with
    the agent, then writes the answer and moves the session's pointer at the harness thread. Two of
    them interleaved leave a transcript holding both branches and a pointer following one of them,
    so the next question continues a conversation that never happened. The claim is in the store
    rather than in a process because the four surfaces are four processes."""

    def _session(self, store, scorer, title="Shortlist"):
        store.upsert(a_candidate(scorer))
        return store.start_chat(["a1"], title)

    def test_a_conversation_being_answered_refuses_a_second_question(self, store, scorer):
        session = self._session(store, scorer)
        assert store.claim_chat(session.id, stale_after=600)

        with pytest.raises(ChatBusy):
            run_chat(store, session.id, "Meanwhile?", agent=FakeAgent())
        # Nothing of the refused turn was written: the question belongs to the turn that runs it.
        assert store.chat_session(session.id).messages == []

        store.release_chat(session.id)
        run_chat(store, session.id, "Now?", agent=FakeAgent())
        assert [m.role for m in store.chat_session(session.id).messages] == ["user", "assistant"]

    def test_a_claim_is_released_even_when_the_turn_fails(self, store, scorer):
        session = self._session(store, scorer)

        class Dies(FakeAgent):
            def ask(self, question, *, harness_session_id=None, watch=None):
                raise RuntimeError("the runtime went away")

        with pytest.raises(RuntimeError):
            run_chat(store, session.id, "First?", agent=Dies())
        # A conversation locked by a crashed turn would be a conversation nobody can use again.
        assert store.claim_chat(session.id, stale_after=600)

    def test_a_claim_nobody_will_release_expires(self, store, scorer):
        """A process that died mid-turn, or a container restarted between question and answer. A
        conversation permanently locked by a crash is worse than the rare overlap of an expiry."""
        session = self._session(store, scorer)
        assert store.claim_chat(session.id, stale_after=600)
        assert store.claim_chat(session.id, stale_after=600) is None
        assert store.claim_chat(session.id, stale_after=0), "a claim nobody has renewed is gone"

    def test_a_running_turn_keeps_its_claim_however_long_it_takes(self, store, scorer, monkeypatch):
        """The expiry is for a turn that has *stopped*, not for one that is slow. A turn renews its
        claim while it runs, so an agent that greps a corpus and fetches two pages -- minutes of
        work, many requests, none of them the one `timeout_seconds` bounds -- is never interrupted."""
        from cvscan import pipeline

        # Twenty renewals inside each expiry window, so the assertion holds even if the scheduler
        # starves the keeper for most of a second on a loaded machine.
        monkeypatch.setattr(pipeline, "CLAIM_REFRESH_SECONDS", 0.05)
        monkeypatch.setattr(pipeline, "CLAIM_STALE_SECONDS", 1.0)
        session = self._session(store, scorer)
        stolen: list[str | None] = []

        class Slow(FakeAgent):
            def ask(self, question, *, harness_session_id=None, watch=None):
                time.sleep(2.0)  # twice the window a silent claim survives
                stolen.append(store.claim_chat(session.id, stale_after=1.0))
                return Answer(text="Done.", harness_session_id="dsh-1")

        run_chat(store, session.id, "Take your time?", agent=Slow())
        assert stolen == [None], "a turn still running had its conversation taken away"

    def test_a_turn_that_lost_its_claim_cannot_free_the_turn_that_took_it(self, store, scorer):
        session = self._session(store, scorer)
        lost = store.claim_chat(session.id, stale_after=600)
        theirs = store.claim_chat(session.id, stale_after=0)  # it expired; somebody else took it
        assert theirs and theirs != lost

        store.release_chat(session.id, lost)
        assert store.renew_chat(session.id, theirs) is True, "the claim in force was released by a stranger"
        assert store.renew_chat(session.id, lost) is False
        assert store.claim_chat(session.id, stale_after=600) is None

    def test_only_the_conversation_claimed_is_busy(self, store, scorer):
        store.upsert(a_candidate(scorer))
        one, two = store.start_chat(["a1"], "One"), store.start_chat(["a1"], "Two")
        assert store.claim_chat(one.id, stale_after=600)
        assert store.claim_chat(two.id, stale_after=600)

    def test_deleting_a_conversation_takes_its_claim_with_it(self, store, scorer):
        session = self._session(store, scorer)
        assert store.claim_chat(session.id, stale_after=600)
        store.delete_chat(session.id)
        # Left behind, the row would be an orphan holding a name that can be handed out again.
        again = store.start_chat(["a1"], "Reopened", session_id=session.id)
        assert store.claim_chat(again.id, stale_after=600)

    def test_an_unnamed_conversation_takes_the_name_of_the_question_that_is_answered(self, store, scorer):
        """The CLI and the UI open a conversation with its first question in hand, so they name it
        there. A caller that opens one first -- which over HTTP is all of them -- names it here, and
        only once the turn is the one that will run."""
        session = self._session(store, scorer, title=UNTITLED)
        run_chat(store, session.id, "Who is strongest on Kubernetes?", agent=FakeAgent())
        assert store.chat_session(session.id).title == "Who is strongest on Kubernetes?"

    def test_a_conversation_somebody_named_keeps_its_name(self, store, scorer):
        session = self._session(store, scorer, title="Backend shortlist")
        run_chat(store, session.id, "Who is strongest?", agent=FakeAgent())
        assert store.chat_session(session.id).title == "Backend shortlist"

    def test_a_turn_that_lost_its_place_does_not_write_its_answer(self, store, scorer):
        """The claim stops a second turn from starting. This is the other half: a turn that held it
        at the start and not at the end -- frozen past the silence window, or caught by an upgrade --
        must not append its answer into the middle of the conversation somebody else has since had.
        Losing the turn costs one answer; writing it costs a transcript nobody can trust."""
        session = self._session(store, scorer)

        class TakenOver(FakeAgent):
            def ask(self, question, *, harness_session_id=None, watch=None):
                # As an expiry would: the claim goes to somebody else while this turn is working.
                store.claim_chat(session.id, stale_after=0)
                return Answer(text="An answer nobody is waiting for.", harness_session_id="dsh-1")

        with pytest.raises(ChatBusy):
            run_chat(store, session.id, "Who is strongest?", agent=TakenOver())

        kept = store.chat_session(session.id).messages
        assert [m.role for m in kept] == ["user"], "the answer landed in a conversation that moved on"
        assert store.chat_session(session.id).harness_session_id is None, "and it moved the pointer too"

    def test_a_turn_that_lost_its_place_does_not_record_its_failure_either(self, store, scorer):
        session = self._session(store, scorer)
        store.claim_chat(session.id, stale_after=600)  # somebody else holds it
        token = store.claim_chat(session.id, stale_after=0)  # and this turn takes it by expiry
        assert token

        # A message written with a claim that is no longer in force is refused by the write itself.
        assert store.add_chat_message(session.id, "user", "Anything?", claim="not-the-token") is None
        assert store.chat_session(session.id).messages == []
        assert store.add_chat_message(session.id, "user", "Anything?", claim=token) == 0

    def test_a_conversation_deleted_under_a_turn_is_gone_rather_than_busy(self, store, scorer):
        """Between looking a conversation up and claiming it, another surface can delete it. The
        claim then has nothing to hang from -- which is not the same as somebody else answering,
        and the caller has to be told which it was."""
        session = self._session(store, scorer)
        store.delete_chat(session.id)

        assert store.claim_chat(session.id, stale_after=600) is None
        with pytest.raises(ChatUnavailable) as raised:
            run_chat(store, session.id, "Anything?", agent=FakeAgent())
        assert not isinstance(raised.value, ChatBusy), "a conversation that is gone is not a busy one"


class TestTheConversationUnderACandidate:
    """Asking on a profile opens a conversation that belongs to that candidate rather than one the
    reviewer has to find again."""

    def test_asking_twice_about_one_person_is_one_conversation(self, store, scorer):
        store.upsert(a_candidate(scorer, "Amina Rahman", "a1"))
        first = store.chat_about("a1", "About Amina Rahman")
        second = store.chat_about("a1", "About Amina Rahman")
        assert first.id == second.id
        assert len(store.chat_sessions()) == 1

    def test_it_stays_out_of_the_conversation_picker(self, store, scorer):
        """A reviewer who asked something on twenty profiles would otherwise open the picker to
        twenty rows about one person each, with the conversations they started pushed off the end."""
        store.upsert(a_candidate(scorer, "Amina Rahman", "a1"))
        store.upsert(a_candidate(scorer, "Chen Wei", "c1"))
        store.chat_about("a1", "About Amina Rahman")
        mine = store.start_chat(["a1", "c1"], "Which of these two?")
        assert [one.id for one in store.chat_sessions(on_a_profile=False)] == [mine.id]
        assert len(store.chat_sessions()) == 2

    def test_a_conversation_started_about_one_person_moves_to_their_profile(self, store, scorer):
        """It was a question about that person. Where the reviewer happened to open it is not what
        decides whose it is -- so the Ask tab adopts it rather than starting a second one beside it."""
        store.upsert(a_candidate(scorer, "Amina Rahman", "a1"))
        mine = store.start_chat(["a1"], "In one sentence, what is this candidate strongest at?")
        store.add_chat_message(mine.id, "user", "In one sentence?")
        assert store.chat_sessions(on_a_profile=False) == [], "it belongs on the profile, not in the picker"
        adopted = store.chat_about("a1", "About Amina Rahman")
        assert adopted.id == mine.id
        assert [one.text for one in adopted.messages] == ["In one sentence?"]

    def test_the_latest_one_is_the_one_the_profile_shows(self, store, scorer):
        """Asked about one person twice from the Chat page; the later is the one they mean."""
        store.upsert(a_candidate(scorer, "Amina Rahman", "a1"))
        store.start_chat(["a1"], "Older")
        later = store.start_chat(["a1"], "Newer")
        store.add_chat_message(later.id, "user", "and again")
        assert store.chat_about("a1", "About Amina Rahman").id == later.id

    def test_deleting_the_candidate_returns_their_conversation_to_the_picker(self, store, scorer):
        """The reviewer's own conversation is not deleted with the record -- it is still a thing
        that happened -- so it has to be reachable again, or it is lost without being deleted."""
        store.upsert(a_candidate(scorer, "Amina Rahman", "a1"))
        mine = store.start_chat(["a1"], "What is this candidate strongest at?")
        assert store.chat_sessions(on_a_profile=False) == []
        store.delete("a1")
        assert [one.id for one in store.chat_sessions(on_a_profile=False)] == [mine.id]

    def test_it_goes_when_the_candidate_does(self, store, scorer):
        """Including its workspace, which holds a copy of the record that was just deleted."""
        store.upsert(a_candidate(scorer, "Amina Rahman", "a1"))
        about = store.chat_about("a1", "About Amina Rahman")
        workspace = store.chat_workspace(about.id)
        workspace.mkdir(parents=True, exist_ok=True)
        (workspace / "note.txt").write_text("what the agent found")
        store.delete("a1")
        assert store.chat_session(about.id) is None
        assert not workspace.exists()

    def test_a_conversation_the_reviewer_started_survives_one_of_its_people_going(self, store, scorer):
        """It is theirs, and it was about six people. Only the one held under a record goes."""
        store.upsert(a_candidate(scorer, "Amina Rahman", "a1"))
        store.upsert(a_candidate(scorer, "Chen Wei", "c1"))
        mine = store.start_chat(["a1", "c1"], "Compare these two")
        store.delete("a1")
        assert store.chat_session(mine.id) is not None


class TestAskingAboutSomebodyWhoIsGone:
    def test_a_conversation_is_not_opened_for_a_candidate_that_is_not_there(self, store):
        """Two reviewers, one deleting while the other has the profile open. A conversation about
        nobody is hidden from every listing and waits to be inherited by the next candidate with
        this id -- which is the same PDF ingested again."""
        from cvscan.store import StoreError

        with pytest.raises(StoreError, match="no candidate"):
            store.chat_about("never-existed", "About nobody")
        assert store.chat_sessions() == []


class TestTheRecordsFileFromBefore:
    def test_cvscans_own_records_file_is_cleared_out(self, tmp_path, scorer):
        people = [a_candidate(scorer)]
        root = write_workspace(tmp_path / "ws", people)
        stem = workspace_name(people[0])
        (root / "candidates.jsonl").write_text(json.dumps({"id": "a1", "file": f"candidates/{stem}.json"}) + "\n")
        write_workspace(root, people)
        assert not (root / "candidates.jsonl").exists()

    def test_a_file_the_agent_wrote_under_that_name_is_left_alone(self, tmp_path, scorer):
        """The workspace is the agent's to write in, and a name is not evidence of whose file it
        is -- the same reasoning that decides which supplied documents attach to whom."""
        people = [a_candidate(scorer)]
        root = write_workspace(tmp_path / "ws", people)
        mine = root / "candidates.jsonl"
        mine.write_text('{"note": "counts I worked out last turn"}\n')
        write_workspace(root, people)
        assert mine.read_text() == '{"note": "counts I worked out last turn"}\n'


class TestNothingIsHiddenInBothPlaces:
    """A conversation kept out of the list because a profile shows it, when the profile shows a
    different one, is reachable from nowhere at all."""

    def test_every_conversation_about_one_person_leaves_the_list(self, store, scorer):
        """All of them, because the profile shows all of them. Leaving one behind in the list is
        how it ends up in two places; taking one the profile does not show is how it ends up in
        none."""
        store.upsert(a_candidate(scorer, "Amina Rahman", "a1"))
        older = store.start_chat(["a1"], "Asked last week")
        newer = store.start_chat(["a1"], "Asked today")
        store.add_chat_message(newer.id, "user", "again")
        assert [one.id for one in store.chats_about("a1")] == [newer.id, older.id]
        assert store.chat_only_about("a1").id == newer.id, "the profile opens on the latest"
        assert store.chat_sessions(on_a_profile=False) == []

    def test_every_conversation_is_reachable_from_somewhere(self, store, scorer):
        """The property that matters, stated as itself: the list and the profiles between them
        account for every conversation in the store."""
        store.upsert(a_candidate(scorer, "Amina Rahman", "a1"))
        store.upsert(a_candidate(scorer, "Chen Wei", "c1"))
        store.start_chat(["a1"], "One")
        store.start_chat(["a1"], "Two")
        store.start_chat(["c1"], "Three")
        store.start_chat(["a1", "c1"], "Both of them")
        listed = {one.id for one in store.chat_sessions(limit=100, on_a_profile=False)}
        on_profiles = {one.id for who in ("a1", "c1") for one in store.chats_about(who)}
        assert listed | on_profiles == {one.id for one in store.chat_sessions(limit=100)}
        assert not (listed & on_profiles), "a conversation in both places is listed twice"


class TestTheAgentsCommandsNeedAWritableHome:
    """A container run as the host's UID has no home, and the agent must still start."""

    def test_an_unwritable_home_falls_back_to_a_private_temp_dir(self, tmp_path, monkeypatch):
        import stat

        from cvscan import chat

        monkeypatch.delenv("CVSCAN_CHAT_BIN", raising=False)
        monkeypatch.setattr(chat.Path, "home", classmethod(lambda cls: Path("/proc/no-home-here")))
        monkeypatch.setattr(chat.tempfile, "gettempdir", lambda: str(tmp_path))
        where = chat._command_dir()
        assert where.parent == tmp_path
        assert (where / "websearch").is_file()
        assert not where.stat().st_mode & 0o022
        assert stat.S_IMODE(where.stat().st_mode) == 0o700

    def test_a_shared_dir_somebody_else_could_write_is_not_used(self, tmp_path, monkeypatch):
        from cvscan import chat

        monkeypatch.delenv("CVSCAN_CHAT_BIN", raising=False)
        monkeypatch.setattr(chat.Path, "home", classmethod(lambda cls: Path("/proc/no-home-here")))
        monkeypatch.setattr(chat.tempfile, "gettempdir", lambda: str(tmp_path))
        planted = tmp_path / f"cvscan-bin-{os.getuid()}"
        planted.mkdir()
        planted.chmod(0o777)
        assert chat._command_dir() != planted


class TestWhichProtocolTheModelIsSpokenTo:
    """Some models take tools only on the Responses API, and the deployment has to be able to say so."""

    def test_chat_completions_unless_told_otherwise(self):
        from cvscan.chat import COMPLETIONS, ChatSettings

        assert ChatSettings.from_env({}).api == COMPLETIONS

    def test_the_responses_api_when_asked_for(self):
        from cvscan.chat import RESPONSES, ChatSettings

        assert ChatSettings.from_env({"CVSCAN_CHAT_API": " openai-responses "}).api == RESPONSES

    def test_a_name_cvscan_cannot_speak_falls_back_rather_than_breaking_the_route(self):
        from cvscan.chat import COMPLETIONS, ChatSettings

        assert ChatSettings.from_env({"CVSCAN_CHAT_API": "carrier-pigeon"}).api == COMPLETIONS

    def test_the_runtime_is_told_which_one_and_given_a_home_it_can_write(self, monkeypatch, tmp_path):
        from cvscan import chat
        from cvscan.chat import RESPONSES, ChatSettings, HarnessAgent

        monkeypatch.setattr(chat.Path, "home", classmethod(lambda cls: Path("/")))
        monkeypatch.setattr(chat.tempfile, "gettempdir", lambda: str(tmp_path))
        settings = ChatSettings(base_url="https://model.example/v1", api_key="k", model="m", api=RESPONSES)
        env = HarnessAgent(settings, tmp_path / "work")._environment()
        assert env["CVSCAN_CHAT_API"] == RESPONSES
        assert env["HOME"] != "/"
        assert os.access(env["HOME"], os.W_OK)
