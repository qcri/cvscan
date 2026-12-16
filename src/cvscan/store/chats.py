"""Conversations with the chat agent: sessions, their messages, the per-turn claim, and their files."""

from __future__ import annotations

import json
import shutil
import sqlite3
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from .base import StoreBase
from .errors import StoreError
from .records import UNTITLED, ChatMessage, ChatSession

#: Prefix of the id given to a conversation opened from a candidate's own profile. Derived from the
#: candidate's id so two reviewers opening one profile at once cannot start two conversations.
#:
#: It is not what decides where a conversation belongs. *Any* conversation about exactly one
#: candidate is that candidate's, wherever it was started: a reviewer who picked one person on the
#: Chat page was asking about that person, and the questions belong under their record rather than
#: in a list the reviewer has to search. The prefix only names the ones with nobody to inherit them.
ABOUT_ONE = "about-"

#: A conversation about exactly one candidate, and who it is about. Guarded by `json_valid` because
#: `json_array_length` raises on malformed text, and a row a reviewer or an older build wrote badly
#: must not make every listing fail.
ONE_CANDIDATE = (
    "json_valid(candidate_ids) AND json_array_length(candidate_ids) = 1 AND json_extract(candidate_ids, '$[0]') = ?"
)

#: The conversations a candidate's own profile shows: every one about that candidate alone, while
#: they are still in the store. All of them, not the newest -- the profile lists them, so this is
#: also exactly what the conversation list leaves out, and no conversation is hidden from both.
SHOWN_ON_A_PROFILE = """
    SELECT id FROM chat_sessions
    WHERE json_valid(candidate_ids) AND json_array_length(candidate_ids) = 1
      AND EXISTS (SELECT 1 FROM candidates WHERE id = json_extract(candidate_ids, '$[0]'))
"""


def _chat_session(row: sqlite3.Row, messages: Iterable[sqlite3.Row]) -> ChatSession:
    return ChatSession(
        id=row["id"],
        title=row["title"],
        candidate_ids=json.loads(row["candidate_ids"] or "[]"),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        harness_session_id=row["harness_session_id"],
        messages=[
            ChatMessage(
                role=message["role"],
                text=message["text"],
                created_at=message["created_at"],
                steps=json.loads(message["steps"] or "[]"),
            )
            for message in messages
        ],
    )


class ChatsMixin(StoreBase):
    """Opening, appending to, claiming, listing, renaming and deleting conversations."""

    @property
    def chat_root(self) -> Path:
        """Where a conversation's working files live, beside the database like the kept PDFs.

        Beside it rather than inside it because these are directories an agent reads and writes:
        one workspace per conversation, plus the harness's own session log.
        """
        return self.path.with_name(self.path.name + "-chat")

    def chat_workspace(self, session_id: str) -> Path:
        """The directory the agent works in for this conversation. Written by `chat.write_workspace`.

        Its own directory per conversation, because the harness fixes an agent's working directory
        when its runtime starts: one conversation, one directory, one runtime.
        """
        return self.chat_root / "workspaces" / session_id

    def chat_harness_sessions(self, session_id: str) -> Path:
        """Where the harness keeps its own log of this conversation.

        Outside the workspace, so the agent cannot edit the record of what it did, and per
        conversation rather than shared, so deleting one conversation takes its log with it.
        """
        return self.chat_root / "harness" / session_id

    def start_chat(self, candidate_ids: Sequence[str], title: str, *, session_id: str | None = None) -> ChatSession:
        """Open a conversation about these candidates and return it.

        The id is cvscan's, not the harness's: a conversation exists from the moment a reviewer
        opens it, and the harness only names its side of one once a question has been asked.
        """
        now = datetime.now(UTC).isoformat()
        session = ChatSession(
            id=session_id or uuid4().hex[:16],
            title=title.strip() or UNTITLED,
            # Deduplicated, first mention winning: a conversation about the same person twice would
            # write them into the workspace twice, and an agent asked to compare them would.
            candidate_ids=list(dict.fromkeys(candidate_ids)),
            created_at=now,
            updated_at=now,
        )
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO chat_sessions (id, title, candidate_ids, harness_session_id, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?)",
                (
                    session.id,
                    session.title,
                    json.dumps(session.candidate_ids),
                    None,
                    session.created_at,
                    session.updated_at,
                ),
            )
        return session

    def chat_about(self, candidate_id: str, title: str) -> ChatSession:
        """The conversation about one candidate, opened the first time anybody asks something.

        One per candidate, found by a name derived from their id rather than started afresh, so the
        questions a reviewer asked last week are still under that candidate's record instead of in a
        conversation they would have to go and find. Created and read in one statement because four
        surfaces are four processes, and two reviewers opening the same profile at once must not end
        up with two conversations about one person -- or with an exception in the second.
        """
        if (already := self.chat_only_about(candidate_id)) is not None:
            # Including one started from the Chat page with this candidate picked alone. That was a
            # question about this person, so this is where it belongs -- adopted rather than
            # duplicated, which would leave the reviewer's own earlier questions somewhere else.
            return already
        session_id = f"{ABOUT_ONE}{candidate_id}"
        now = datetime.now(UTC).isoformat()
        with self.connect() as conn:
            # Only for a candidate who is still here. Two reviewers, one deleting while the other
            # has the profile open, would otherwise leave a conversation about nobody -- hidden from
            # every listing, and waiting to be inherited by the next candidate with this id, which
            # is the same PDF ingested again.
            conn.execute(
                "INSERT INTO chat_sessions (id, title, candidate_ids, harness_session_id, created_at, updated_at) "
                "SELECT ?,?,?,?,?,? WHERE EXISTS (SELECT 1 FROM candidates WHERE id = ?) "
                "ON CONFLICT (id) DO NOTHING",
                (
                    session_id,
                    title.strip() or "About this candidate",
                    json.dumps([candidate_id]),
                    None,
                    now,
                    now,
                    candidate_id,
                ),
            )
        session = self.chat_session(session_id)
        if session is None or not self.get(candidate_id):
            # Checked again after the read, not only before the insert: the conversation may have
            # been there already, and a candidate deleted a moment ago would otherwise hand back
            # their old questions under a record that no longer exists.
            raise StoreError(f"there is no candidate {candidate_id} to ask about any more")
        return session

    def chats_about(self, candidate_id: str) -> list[ChatSession]:
        """Every conversation about this candidate and nobody else, most recently spoken to first.

        All of them rather than the latest, because they are shown on that candidate's profile and
        a conversation the profile does not offer is one the reviewer cannot reach: the conversation
        list leaves out exactly this set.
        """
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM chat_sessions WHERE {ONE_CANDIDATE} ORDER BY updated_at DESC, id",
                (candidate_id,),
            ).fetchall()
        return [_chat_session(row, []) for row in rows]

    def chat_only_about(self, candidate_id: str) -> ChatSession | None:
        """The conversation about this candidate that their profile opens on: the latest of them."""
        found = self.chats_about(candidate_id)
        return self.chat_session(found[0].id) if found else None

    def add_chat_message(
        self,
        session_id: str,
        role: str,
        text: str,
        *,
        steps: Sequence[str] = (),
        harness_session_id: str | None = None,
        claim: str | None = None,
    ) -> int | None:
        """Append one message and return its position, keeping the session's clock and thread current.

        One transaction: a transcript that has the question but not the answer, or an answer whose
        session still points at the wrong harness thread, is a conversation that cannot be resumed.

        `claim` writes only while that token still holds the conversation, and returns None when it
        does not. A turn whose claim expired -- paused for longer than the silence window, or caught
        by an upgrade -- is a turn somebody else has since taken over, and its answer belongs to a
        conversation that has moved on: appending it is the interleaving the claim exists to stop.
        Checked by the write itself rather than before it, so there is no moment between the two.
        """
        now = datetime.now(UTC).isoformat()
        with self.connect() as conn:
            # The position is chosen by the same statement that writes the row: a UI tab and a CLI
            # asking about one conversation at the same time would otherwise both read the same
            # "next" and the second would fail on the primary key, losing a real exchange.
            # `WHERE EXISTS` over a bare SELECT rather than `HAVING` over an aggregate one: SQLite
            # only accepted HAVING without GROUP BY from 3.39, and a store is opened by whatever
            # SQLite the machine has -- Debian bullseye and RHEL 8 ship older ones.
            held = " WHERE EXISTS (SELECT 1 FROM chat_claims WHERE session_id = ? AND token = ?)"
            cursor = conn.execute(
                "INSERT INTO chat_messages (session_id, position, role, text, steps, created_at) "
                "SELECT ?, COALESCE((SELECT MAX(position) FROM chat_messages WHERE session_id = ?), -1) + 1, "
                "?, ?, ?, ?" + ("" if claim is None else held),
                (session_id, session_id, role, text, json.dumps(list(steps)) if steps else None, now)
                + (() if claim is None else (session_id, claim)),
            )
            if not cursor.rowcount:
                # Only reachable with a claim: `HAVING` made the aggregate produce no row, so
                # nothing was written and the caller has to be told rather than assume it was.
                return None
            position = int(
                conn.execute("SELECT position FROM chat_messages WHERE rowid = ?", (cursor.lastrowid,)).fetchone()[
                    "position"
                ]
            )
            if harness_session_id is not None:
                conn.execute(
                    "UPDATE chat_sessions SET updated_at = ?, harness_session_id = ? WHERE id = ?",
                    (now, harness_session_id, session_id),
                )
            else:
                conn.execute("UPDATE chat_sessions SET updated_at = ? WHERE id = ?", (now, session_id))
        return position

    def claim_chat(self, session_id: str, *, stale_after: float) -> str | None:
        """Claim a conversation for one turn, and return the token that holds it. None when somebody
        else is already answering it.

        `stale_after` seconds frees a claim nobody will ever release themselves -- a process that
        died mid-turn, a container restarted between the question and the answer. It is not the
        length of a turn: a turn holds its claim by renewing it (`renew_chat`), so a long one stays
        held and only a *silent* one expires. A conversation locked forever by a crash would be
        worse than either.
        """
        now = datetime.now(UTC)
        expired = (now - timedelta(seconds=max(stale_after, 0))).isoformat()
        token = uuid4().hex
        try:
            return self._claim(session_id, token, now.isoformat(), expired)
        except sqlite3.IntegrityError:
            # The conversation was deleted between being read and being claimed. Nothing to claim
            # and nothing to answer; the caller finds out which by looking for it.
            return None

    def _claim(self, session_id: str, token: str, now: str, expired: str) -> str | None:
        with self.connect() as conn:
            # One statement, so two callers arriving together cannot both read "free" and both write:
            # SQLite serialises the writes, and the second one's `WHERE` sees the first one's row. A
            # skipped update returns nothing, which is how a refused claim is told from a taken one.
            taken = conn.execute(
                "INSERT INTO chat_claims (session_id, token, claimed_at) VALUES (?, ?, ?) "
                "ON CONFLICT(session_id) DO UPDATE SET token = excluded.token, claimed_at = excluded.claimed_at "
                "WHERE chat_claims.claimed_at < ? RETURNING token",
                (session_id, token, now, expired),
            ).fetchone()
        return token if taken is not None else None

    def renew_chat(self, session_id: str, token: str) -> bool:
        """Say the turn holding this claim is still running. False once it is somebody else's.

        A turn that has lost its claim -- it went quiet for longer than `stale_after` and another
        took it -- learns it here rather than by writing over the other turn's work.
        """
        with self.connect() as conn:
            kept = conn.execute(
                "UPDATE chat_claims SET claimed_at = ? WHERE session_id = ? AND token = ?",
                (datetime.now(UTC).isoformat(), session_id, token),
            ).rowcount
        return bool(kept)

    def release_chat(self, session_id: str, token: str | None = None) -> None:
        """Give the conversation back. Safe to call when nothing was claimed.

        With a token, only that claim is released -- a turn whose claim expired and was taken must
        not free the turn that took it. Without one, whatever is there is released, which is for an
        operator clearing a conversation by hand rather than for a turn.
        """
        with self.connect() as conn:
            if token is None:
                conn.execute("DELETE FROM chat_claims WHERE session_id = ?", (session_id,))
            else:
                conn.execute("DELETE FROM chat_claims WHERE session_id = ? AND token = ?", (session_id, token))

    def chat_session(self, session_id: str, *, with_messages: bool = True) -> ChatSession | None:
        """One conversation, with its transcript unless the caller says otherwise.

        `with_messages=False` is for the caller that only needs to know what the conversation *is*
        -- which candidates, which harness thread. A long conversation's transcript is the biggest
        thing here and is read on the way to answering every question; not reading it twice is worth
        one keyword.
        """
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM chat_sessions WHERE id = ?", (session_id,)).fetchone()
            if row is None:
                return None
            messages = (
                conn.execute(
                    "SELECT * FROM chat_messages WHERE session_id = ? ORDER BY position", (session_id,)
                ).fetchall()
                if with_messages
                else []
            )
        return _chat_session(row, messages)

    def chat_sessions(self, limit: int = 50, *, on_a_profile: bool = True) -> list[ChatSession]:
        """Conversations, most recently spoken to first. Without their messages: a list is a list.

        Everything by default. `on_a_profile=False` drops the ones that are about exactly one
        candidate *who is still in the store*: those are shown on that candidate's own profile, and
        the conversation picker that offers "everything you have asked" would otherwise fill with
        twenty rows about one person each and push the reviewer's own conversations off the end.

        Decided by how many people a conversation is about, not by how its id was spelled: a
        conversation started from the list with a single candidate picked is as much that
        candidate's as one opened from their profile, and belongs in the same place.

        Only while that candidate is here, though. Deleting them does not delete the conversation --
        it is still a thing that happened -- so it returns to this list rather than becoming a
        conversation with no way into it, which is what a profile that no longer exists would make.

        And only the one the profile actually shows. Ask about the same person three times from this
        list and there are three conversations about them; the profile carries the latest, so hiding
        the other two would leave them reachable from nowhere at all. What is hidden here is exactly
        what is visible there.
        """
        keep = "" if on_a_profile else f"WHERE id NOT IN ({SHOWN_ON_A_PROFILE}) "
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM chat_sessions {keep}ORDER BY updated_at DESC, id LIMIT ?",
                (max(limit, 0),),
            ).fetchall()
        return [_chat_session(row, []) for row in rows]

    def rename_chat(self, session_id: str, title: str) -> bool:
        """Give a conversation a name. False when there was nothing to rename, or no name to give it.

        A blank title is refused rather than stored as the generic name: `UNTITLED` means "nobody has
        named this", which is what lets the first answered question name it, and a conversation reset
        to that word would be renamed again by its next question. The two states look identical in
        the row, so only one of them may be reachable.
        """
        if not title.strip():
            return False
        with self.connect() as conn:
            changed = conn.execute(
                "UPDATE chat_sessions SET title = ? WHERE id = ?", (title.strip(), session_id)
            ).rowcount
        return bool(changed)

    def delete_chat(self, session_id: str) -> bool:
        """Forget a conversation: its messages, its workspace, and the harness's log of it.

        All three, because each holds what the conversation was about -- the workspace holds copies
        of the candidates' records, and the harness log holds the exchange itself. A delete that
        left either behind would not be one.
        """
        with self.connect() as conn:
            changed = conn.execute("DELETE FROM chat_sessions WHERE id = ?", (session_id,)).rowcount
        self.forget_chat_files(session_id)
        return bool(changed)

    def forget_chat_files(self, session_id: str) -> None:
        """The workspace and the harness log of a conversation, without touching its row.

        Its own method because deleting a candidate removes their conversation's row inside the
        transaction that removes them, and the directories have to go afterwards -- a `rmtree` is
        not something a rollback can undo.
        """
        for directory in (self.chat_workspace(session_id), self.chat_harness_sessions(session_id)):
            if directory.exists():
                shutil.rmtree(directory, ignore_errors=True)
