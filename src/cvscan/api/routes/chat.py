"""Conversations about candidates: open, list, rename, delete, and ask -- waited for, or
streamed as server-sent events from a worker thread.

With accounts, a conversation is private to the person who started it: `_owner` and `_chat` are the
one rule every route here goes through. Somebody else's conversation answers 404, exactly like one
that does not exist, so its existence is not disclosed either. Without accounts there is one shared
login and nobody to tell apart, so every conversation is everyone's, as it always was; the service
token is the operator's and sees them all, as the command line does.
"""

from __future__ import annotations

import json
import queue
import threading
from collections.abc import Iterator
from contextlib import suppress
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse

from ...chat import Agent, Answer, ChatBusy, ChatGone, ChatSettings, ChatUnavailable, Progress, mentioned
from ...models import Candidate
from ...pipeline import answer as run_answer
from ...pipeline import claim_conversation
from ...services.listing import candidate_groups
from ...services.positions import saved_groups
from ...store import EVERYONE, ChatSession, Store
from ..access import Principal, PrincipalDep
from ..deps import (
    AgentDep,
    ChatSettingsDep,
    StoreDep,
)
from ..schemas import (
    AnswerResponse,
    AnswerStep,
    ChatGroup,
    ChatMessageResponse,
    ChatRename,
    ChatSessionResponse,
    ChatStart,
    DeleteResponse,
    Question,
)

router = APIRouter()


#: Events a streamed turn may hold for a reader that is behind. Deep enough that a reader keeping
#: up never loses a word, bounded so one that has stopped reading -- a client that hung up mid-turn
#: -- cannot make the agent's progress accumulate in memory until the turn times out.
WATCHING_BUFFER = 512
#: The events that end a stream. One of these always arrives, even if progress had to be dropped
#: to make room: a caller can lose the commentary and still be told what the turn produced.
TERMINAL_EVENTS = frozenset({"answer", "error"})
#: How long the stream waits on a silent turn before checking whether it is still being answered,
#: and how often it says so. A model thinking is silent for tens of seconds, and a proxy that has
#: not seen a byte in a minute closes the connection.
STREAM_POLL_SECONDS = 5.0
STREAM_HEARTBEAT_SECONDS = 15.0


def _session_response(session: ChatSession, candidates: list[Candidate] | None = None) -> ChatSessionResponse:
    """`candidates` are who the conversation is about, when its answers' mentions are wanted."""
    return ChatSessionResponse(
        id=session.id,
        title=session.title,
        candidate_ids=session.candidate_ids,
        created_at=session.created_at,
        updated_at=session.updated_at,
        messages=[
            ChatMessageResponse(
                role=one.role,
                text=one.text,
                created_at=one.created_at,
                steps=list(one.steps),
                mentions=[found.id for found in mentioned(one.text, candidates)]
                if candidates and one.role == "assistant"
                else [],
            )
            for one in session.messages
        ],
    )


def _owner(principal: Principal) -> str | None:
    """Whose conversations `principal` sees: their own as a person, everyone's otherwise."""
    return principal.user.id if principal.user is not None else EVERYONE


def _chat(store: Store, session_id: str, principal: Principal, *, with_messages: bool = True) -> ChatSession:
    """The conversation, if `principal` may use it; 404 if it is not there or is somebody else's.

    Checked before acting rather than inside each write, which is safe because a conversation's
    owner never changes once it exists: nothing between this check and the write can make it
    somebody else's.
    """
    session = store.chat_session(session_id, with_messages=with_messages)
    owner = _owner(principal)
    if session is None or (owner is not EVERYONE and session.owner_id != owner):
        raise HTTPException(status_code=404, detail=f"no conversation {session_id}")
    return session


def _answer_response(reply: Answer, candidates: list[Candidate]) -> AnswerResponse:
    return AnswerResponse(
        text=reply.text,
        ok=reply.ok,
        finish_reason=reply.finish_reason,
        steps=[AnswerStep(tool=one.tool, detail=one.detail) for one in reply.steps],
        mentions=[one.id for one in mentioned(reply.text, candidates)],
    )


def _about_to_ask(store: Store, session_id: str, chat: ChatSettings, principal: Principal) -> None:
    """What both ask routes check before spending a turn: that there is a conversation, and that a
    question could be answered at all.

    Checks only, and changes nothing. A conversation opened over HTTP has no question to be named
    after yet, and the one that names it is the one that gets answered -- so the naming happens in
    `pipeline.answer`, once a turn holds the conversation. Doing it here would let a request that
    was refused as a duplicate rename a conversation it never spoke to.
    """
    _chat(store, session_id, principal, with_messages=False)
    if not chat.ready:
        raise HTTPException(status_code=409, detail=chat.why_not_ready())


def _spoken_about(store: Store, session_id: str) -> list[Candidate]:
    """The conversation's candidates, read after the turn so the links in an answer name the people
    the turn was actually about rather than the ones it was about when the request arrived."""
    session = store.chat_session(session_id, with_messages=False)
    if session is None:
        return []
    found = store.get_many(session.candidate_ids)
    return [found[one] for one in session.candidate_ids if one in found]


@router.post("/chats", tags=["chat"], summary="Open a conversation about some candidates", status_code=201)
def start_chat(body: ChatStart, store: StoreDep, principal: PrincipalDep) -> ChatSessionResponse:
    """The conversation exists from here, owned by whoever opened it; asking it something is a
    separate call."""
    found = store.get_many(body.candidate_ids)
    if missing := [one for one in body.candidate_ids if one not in found]:
        raise HTTPException(status_code=404, detail=f"no candidate(s) {', '.join(missing)}")
    owner = principal.user.id if principal.user is not None else None
    return _session_response(store.start_chat(body.candidate_ids, body.title or "", owner_id=owner))


@router.get("/chats", tags=["chat"], summary="Conversations, most recently spoken to first")
def list_chats(
    store: StoreDep,
    principal: PrincipalDep,
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
    about: Annotated[
        str | None,
        Query(description="Only the conversations about this candidate and nobody else, all of them."),
    ] = None,
) -> list[ChatSessionResponse]:
    """Every conversation of yours by default. With `about`, your conversations about one candidate,
    for their profile: `Store.chats_about`, the set a conversation list may leave out because the
    profile shows it."""
    owner = _owner(principal)
    found = store.chats_about(about, owner=owner) if about is not None else store.chat_sessions(limit, owner=owner)
    return [_session_response(one) for one in found[:limit]]


@router.get("/chat-groups", tags=["chat"], summary="The groups a conversation can be about")
def chat_groups(store: StoreDep) -> list[ChatGroup]:
    """Everyone, then each position people hold in the ladders' order, then the saved positions
    somebody fits, then Featured and No open position: `services.listing.candidate_groups` over the
    whole store. Only groups with somebody in them; nothing for an empty store."""
    groups = candidate_groups(list(store.iter_candidates()), saved_groups(store))
    return [ChatGroup(name=name, ids=ids) for name, ids in groups.items()]


@router.get("/chats/{session_id}", tags=["chat"], summary="One conversation with its transcript")
def get_chat(session_id: str, store: StoreDep, principal: PrincipalDep) -> ChatSessionResponse:
    return _session_response(_chat(store, session_id, principal), _spoken_about(store, session_id))


@router.patch("/chats/{session_id}", tags=["chat"], summary="Rename a conversation")
def rename_chat(session_id: str, body: ChatRename, store: StoreDep, principal: PrincipalDep) -> ChatSessionResponse:
    _chat(store, session_id, principal, with_messages=False)
    store.rename_chat(session_id, body.title)
    return _session_response(_chat(store, session_id, principal, with_messages=False))


@router.delete("/chats/{session_id}", tags=["chat"], summary="Delete a conversation")
def delete_chat(session_id: str, store: StoreDep, principal: PrincipalDep) -> DeleteResponse:
    """Its messages, its workspace, and the harness's log of it: each holds what was said."""
    _chat(store, session_id, principal, with_messages=False)
    if not store.delete_chat(session_id):
        raise HTTPException(status_code=404, detail=f"no conversation {session_id}")
    return DeleteResponse(deleted=session_id)


@router.post("/chats/{session_id}/messages", tags=["chat"], summary="Ask the conversation a question")
def ask(
    session_id: str,
    body: Question,
    store: StoreDep,
    chat: ChatSettingsDep,
    agent: AgentDep,
    principal: PrincipalDep,
) -> AnswerResponse:
    """One turn, answered when it is finished.

    The agent reads the conversation's records and reaches for a shell, a script or the web when the
    question needs them, so a turn takes tens of seconds. Both messages are recorded whatever
    happens -- including a turn that fails, which a reviewer still needs to see.
    """
    _about_to_ask(store, session_id, chat, principal)
    try:
        reply = run_answer(store, session_id, body.question, settings=chat, agent=agent, watch=None)
    except ChatBusy as exc:
        # Caught before `ChatUnavailable`, which it refines: the conversation is fine and the
        # deployment is fine, so this is a conflict to retry rather than a failure to report.
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ChatGone as exc:
        # Deleted by somebody else between this route checking for it and the turn claiming it.
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ChatUnavailable as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except Exception as exc:  # a runtime that dies, a route that 400s, a timeout
        raise HTTPException(status_code=502, detail=f"the agent could not answer: {exc}") from exc
    return _answer_response(reply, _spoken_about(store, session_id))


def _turn(
    store: Store,
    session_id: str,
    question: str,
    *,
    chat: ChatSettings,
    agent: Agent | None,
    holding: str | None = None,
) -> Iterator[str]:
    """Start one turn and return its events as they happen: what the agent writes and does, then
    the answer.

    The work runs on a thread because `answer` reports progress by calling back on whichever thread
    it is on, and a generator cannot yield from inside a callback -- so the callback fills a queue
    and the returned generator drains it. The turn finishes and is recorded even if the caller hangs
    up mid-stream: both messages belong in the transcript, and a dropped connection is no reason to
    throw away an answer that has already been paid for.

    Not itself a generator, deliberately. A generator body does not run until somebody iterates it,
    and Starlette starts a response before it reads the body -- so a caller that disconnected in
    between would leave `holding` claimed by nobody until it went stale, and the conversation
    unusable for a minute and a half. Starting the thread here makes the claim adopted by the time
    this returns, whatever happens to the response afterwards.
    """
    events: queue.Queue[tuple[str, object] | None] = queue.Queue(maxsize=WATCHING_BUFFER)

    def tell(name: str, payload: object) -> None:
        """Queue an event without ever blocking the agent on a reader that has stopped reading."""
        try:
            events.put_nowait((name, payload))
        except queue.Full:
            # A client that hung up, or one slower than the model. Progress is a courtesy and is
            # dropped; what the turn *produced* is not, so the terminal event takes the oldest
            # slot instead of being lost -- and a reader still attached sees the answer.
            if name in TERMINAL_EVENTS:
                with suppress(queue.Empty):
                    events.get_nowait()
                with suppress(queue.Full):
                    events.put_nowait((name, payload))

    def watch(progress: Progress) -> None:
        if progress.step is not None:
            tell("step", {"tool": progress.step.tool, "detail": progress.step.detail})
        elif progress.text:
            tell("text", {"text": progress.text})

    def work() -> None:
        try:
            reply = run_answer(store, session_id, question, settings=chat, agent=agent, watch=watch, holding=holding)
            tell("answer", _answer_response(reply, _spoken_about(store, session_id)).model_dump())
        except ChatBusy as exc:
            tell("error", {"detail": str(exc)})
        except Exception as exc:  # reported to the caller as an event; the turn is stored either way
            tell("error", {"detail": f"the agent could not answer: {exc}"})
        finally:
            # A courtesy that ends the stream at once rather than after one more poll. Dropped
            # without ceremony if the buffer is full: the loop below ends on the thread either way.
            with suppress(queue.Full):
                events.put_nowait(None)

    worker = threading.Thread(target=work, name=f"cvscan-chat-{session_id}", daemon=True)
    try:
        worker.start()
    except RuntimeError:
        # No thread to run the turn on. The claim was taken for a turn that will not happen, so it
        # goes back now rather than leaving the conversation busy until it goes stale.
        if holding is not None:
            store.release_chat(session_id, holding)
        raise
    return _drain(events, worker)


def _drain(events: queue.Queue[tuple[str, object] | None], worker: threading.Thread) -> Iterator[str]:
    """What the worker queues, as server-sent events, until it has nothing left to say."""
    silent = 0.0
    while True:
        try:
            event = events.get(timeout=STREAM_POLL_SECONDS)
        except queue.Empty:
            # Ending on the worker rather than only on the sentinel: a turn whose last events could
            # not be queued would otherwise leave this waiting on a message nobody will ever send.
            if not worker.is_alive():
                return
            silent += STREAM_POLL_SECONDS
            if silent >= STREAM_HEARTBEAT_SECONDS:
                silent = 0.0
                # An SSE comment: no client sees it, every proxy counts it as traffic.
                yield ": still working\n\n"
            continue
        if event is None:
            return
        silent = 0.0
        name, payload = event
        # `json.dumps` for the data line whatever it holds: an SSE frame ends at a blank line, and a
        # newline inside a payload written raw would end it early and truncate the answer.
        yield f"event: {name}\ndata: {json.dumps(payload)}\n\n"


@router.post(
    "/chats/{session_id}/messages/stream",
    tags=["chat"],
    summary="Ask, and watch the turn as it happens",
    response_class=StreamingResponse,
)
def ask_streaming(
    session_id: str,
    body: Question,
    store: StoreDep,
    chat: ChatSettingsDep,
    agent: AgentDep,
    principal: PrincipalDep,
) -> StreamingResponse:
    """The same turn as `POST /messages`, reported as server-sent events instead of waited for.

    Events are `text` for what the agent is writing, `step` for a tool it just ran, then exactly one
    of `answer` or `error` to end the stream. A client that would rather just wait should use the
    other route; a client showing a turn to somebody should use this one, because a minute of
    silence and a minute of visible work are very different things to sit through.
    """
    _about_to_ask(store, session_id, chat, principal)
    # The claim is taken here rather than inside the turn: once a byte of the stream is on the wire
    # the status is settled, and a conversation that is busy has to say so as a 409 like the other
    # route does -- not as a 200 whose body happens to hold an error event. `answer` adopts it.
    try:
        holding = claim_conversation(store, session_id)
    except ChatBusy as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ChatGone as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return StreamingResponse(
        _turn(store, session_id, body.question, chat=chat, agent=agent, holding=holding),
        media_type="text/event-stream",
        # Neither a proxy nor a browser may buffer this: buffering it delivers the whole turn at the
        # end, which is the thing this route exists not to do.
        headers={"Cache-Control": "private, no-store", "X-Accel-Buffering": "no"},
    )
