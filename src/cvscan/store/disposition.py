"""What removing a candidate, or minimising a case, does to every table (docs/erasure.md).

The contract is data, so a test can hold the schema to it: every table is in exactly one of the
groups below, and every column of a table handled column by column is named. A table or column
added without a line here fails `tests/test_erasure.py`, which is the point -- personal data must be
classified when it is introduced, not discovered after an erasure has missed it.

The two operations run inside the caller's transaction (erasure, and retention in step 5b), which has
already checked holds and taken the write lock. Neither touches a file: managed files are removed by
`DocumentsMixin.collect_files` after the commit.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Literal

from ..workflow.independence import notes
from ..workflow.stages import structured_answers
from .evidence import exposures_in
from .hold_check import Hold, OnHold, _held
from .workflow import _load

#: Rows about the candidate are deleted, whole, when their corpus data is removed.
CORPUS_ROWS: dict[str, str] = {
    "candidates": "the record itself, contact details and the full extraction (`doc`)",
    "education": "child of the record (cascade)",
    "experience": "child of the record (cascade)",
    "skills": "child of the record (cascade)",
    "languages": "child of the record (cascade)",
    "certifications": "child of the record (cascade)",
    "links": "child of the record (cascade)",
    "candidates_fts": "the full-text index: name, CV text, skills",
    "scholar": "publication lookup: ORCID, name, affiliation, metrics",
    "research": "research dossiers, every version",
    "interviews": "virtual interviews, every version",
    "focus": "field of work and its reasons",
    "embeddings": "the similarity vector and the hash of the text it came from",
    "tags": "every unit's tags, and install-wide ones",
    "documents": "every unit's document rows (managed copies go to the collector)",
    "candidate_units": "every unit record, with how it arrived and who added it",
    "record_activity": "when their record outside units was last active",
    "chat_sessions": "conversations whose candidate list includes them",
    "chat_messages": "their messages (cascade)",
    "chat_claims": "a running turn's claim on them (cascade); the turn discards its answer",
}

#: Rows of a minimised case that are deleted outright.
CASE_ROWS: dict[str, str] = {
    "stage_evidence": "the frozen record each stage read",
    "stage_evidence_documents": "the documents each stage read (managed copies go to the collector)",
    "stage_comments": "the discussion; the count is logged",
    "exposures": "what was shown to whom, once its labels are frozen (corpus exposures with the corpus)",
}

Rule = Literal["kept", "cleared", "rebuilt"]

#: Tables a minimised case keeps rows of, column by column: kept as is, cleared (free text, or
#: anything naming the candidate), or rebuilt from an allow-list.
CASE_COLUMNS: dict[str, dict[str, Rule]] = {
    "cases": {
        "id": "kept",
        "candidate_id": "cleared",
        "candidate_name": "cleared",
        "title": "rebuilt",  # the template's name
        "position_ref": "kept",  # a saved position's id: the institution's, not the candidate's
        "template_version_id": "kept",
        "unit_id": "kept",
        "state": "kept",
        "outcome": "kept",  # one of the template's outcome codes, or `erasure`
        "close_reason": "cleared",
        "opened_by": "kept",
        "opened_at": "kept",
        "closed_by": "kept",
        "closed_at": "kept",
        "data_state": "rebuilt",
        "minimised_at": "rebuilt",
        "minimised_how": "rebuilt",
    },
    "case_stages": {
        "case_id": "kept",
        "idx": "kept",
        "name": "kept",  # the template's stage name
        "state": "kept",
        "deadline": "kept",
        "opened_at": "kept",
        "opened_by": "kept",
        "roster_size": "kept",
        "revealed_at": "kept",
        "revealed_how": "kept",
        "revealed_submitted": "kept",
        "decided_at": "kept",
        "round": "kept",
        "close_reason": "cleared",
        "skip_reason": "cleared",
        "reopen_reason": "cleared",
    },
    "assignments": {
        "id": "kept",
        "case_id": "kept",
        "stage_idx": "kept",
        "user_id": "kept",  # staff stay named: they are accountable, not the subject
        "role": "kept",
        "deadline": "kept",
        "assigned_by": "kept",
        "assigned_at": "kept",
        "removed_at": "kept",
        "removed_by": "kept",
        "remove_reason": "cleared",
        "replaces": "kept",
        "replace_reason": "cleared",
        "frozen_independence": "rebuilt",
    },
    "case_declarations": {
        "case_id": "kept",
        "user_id": "kept",
        "conflict": "kept",
        "kind": "kept",
        "note": "cleared",
        "recorded_by": "kept",
        "recorded_at": "kept",
    },
    "evaluations": {  # drafts and lapsed drafts are deleted; submitted versions keep these
        "id": "kept",
        "case_id": "kept",
        "stage_idx": "kept",
        "assignment_id": "kept",
        "user_id": "kept",
        "version": "kept",
        "answers": "rebuilt",  # structured answers valid for the frozen form only
        "recommendation": "rebuilt",  # only one the stage offers
        "state": "kept",
        "after_reveal": "kept",
        "created_at": "kept",
        "updated_at": "kept",
        "submitted_at": "kept",
    },
    "stage_decisions": {
        "id": "kept",
        "case_id": "kept",
        "stage_idx": "kept",
        "round": "kept",
        "outcome": "kept",  # one of the stage's outcome codes
        "rationale": "cleared",  # replaced by a removal marker (the column is NOT NULL)
        "decided_by": "kept",
        "decided_at": "kept",
        "superseded_at": "kept",
        "reopen_reason": "cleared",
        "basis": "rebuilt",  # kept only as evaluation-version references
    },
    "case_events": {
        "id": "kept",
        "at": "kept",
        "case_id": "kept",
        "actor_kind": "kept",
        "actor_id": "kept",
        "kind": "kept",
        "detail": "rebuilt",  # per-kind allow-list: no candidate id
    },
    "unit_events": {  # rewritten when the corpus goes, not with a case
        "id": "kept",
        "at": "kept",
        "actor_kind": "kept",
        "actor_id": "kept",
        "action": "kept",
        "unit_id": "kept",
        "user_id": "kept",
        "candidate_id": "cleared",
        "detail": "rebuilt",
    },
    "holds": {  # only released holds about them (an active hold refuses the erasure)
        "id": "kept",
        "kind": "kept",
        "subject_id": "cleared",
        "reason": "cleared",
        "placed_by": "kept",
        "placed_at": "kept",
        "released_by": "kept",
        "released_at": "kept",
        "release_reason": "cleared",
    },
}

#: Tables holding no candidate's data, or nothing linkable to one, with why.
NOT_CANDIDATE_DATA: dict[str, str] = {
    "meta": "install settings",
    "users": "accounts (staff); retention of accounts is separate",
    "sessions": "sign-in sessions; expired ones are cleaned (5b)",
    "invites": "invitation links; unused expired ones are cleaned (5b)",
    "identities": "staff accounts' single sign-on logins (5c); go when unlinked",
    "sso_flows": "single sign-on attempts in progress: secrets for one sign-in, gone within ten minutes",
    "account_events": "account history",
    "templates": "institution procedure; never rewritten for one person",
    "template_versions": "institution procedure, frozen",
    "saved_positions": "institution positions",
    "units": "the institution's units",
    "unit_members": "who belongs to a unit",
    "unit_grants": "who may see a unit",
    "erasures": "counts only, no identifiers",
    "retention_runs": "counts only, no identifiers",
    "suppressed": "keyed hashes: unreadable without the journal key, which is not in the database",
    "hold_evidence": "an active hold refuses the erasure; a released hold's copies were deleted",
    "hold_evidence_documents": "as hold_evidence",
    "skipped": "documents found not to be CVs, by hash: no link to any candidate; expires (5b)",
}

#: What each kind of case event's detail may keep once its case is minimised: structure and dates
#: only -- who held which role, when, in which stage. A kind not listed keeps nothing, and a value
#: must be a scalar (`_scalar`): free text and nested structures go whatever key they are under.
EVENT_DETAIL_KEPT: dict[str, frozenset[str]] = {
    "case.opened": frozenset({"template_version"}),
    "case.closed": frozenset({"outcome"}),
    "case.ended": frozenset({"how"}),
    "assignment.added": frozenset({"assignment", "user", "role", "stage", "deadline", "replaces", "after_start"}),
    "assignment.replaced": frozenset({"assignment", "user", "role", "stage", "deadline", "replaces", "after_start"}),
    "assignment.removed": frozenset({"assignment", "user", "role", "stage"}),
    "assignment.deadline": frozenset({"assignment", "was", "now"}),
    "declared.no_conflict": frozenset({"user"}),
    "conflict.declared": frozenset({"user"}),
    "conflict.entered": frozenset({"user"}),
    "stage.opened": frozenset({"stage", "roster", "deadline"}),
    "stage.revealed": frozenset({"stage", "how", "submitted", "roster"}),
    "stage.closed": frozenset({"stage", "how", "submitted", "roster"}),
    "stage.skipped": frozenset({"stage"}),
    "stage.decided": frozenset({"stage", "outcome", "round"}),
    "stage.reopened": frozenset({"stage", "round"}),
    "comment.posted": frozenset({"stage"}),
    "evaluations.read_early": frozenset({"stage", "count"}),
    "evaluation.submitted": frozenset({"stage", "user", "version", "after_reveal"}),
    "evaluation.amended": frozenset({"stage", "user", "version", "after_reveal"}),
}
#: What a unit event's detail may keep once its candidate's corpus data is gone, by action.
UNIT_EVENT_DETAIL_KEPT: dict[str, frozenset[str]] = {
    "record.added": frozenset({"how"}),
    "record.restored": frozenset({"how"}),
    "record.archived": frozenset(),
}

#: A kept string value: an id, a code or an ISO date. Anything with a space in it is free text.
_TOKEN = re.compile(r"[A-Za-z0-9_.:+\-]{1,64}")

#: What a removed rationale reads as.
REMOVED = {"request": "Removed on request.", "retention": "Removed under the retention policy."}


def _scalar(value: object) -> bool:
    if value is None or isinstance(value, bool | int):
        return True
    return isinstance(value, str) and _TOKEN.fullmatch(value) is not None


def _allowed(detail: str, kept: frozenset[str]) -> str:
    """The detail with only the keys `kept` allows, and only scalar values under them."""
    try:
        parsed = json.loads(detail)
    except json.JSONDecodeError:
        return "{}"
    if not isinstance(parsed, dict):
        return "{}"
    return json.dumps(
        {key: value for key, value in parsed.items() if key in kept and _scalar(value)},
        sort_keys=True,
    )


def _basis(raw: str | None, recommendations: list[str], evaluations: set[str]) -> str | None:
    """A decision's basis (`StageFile.basis`), kept only as what it is meant to be: the round, the
    ids of submitted evaluations of that stage it counted (`evaluations`: anything else is not a
    reference, whatever it looks like), and the count per recommendation the stage offers."""
    if not raw:
        return raw
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, dict):
        return None
    kept: dict[str, object] = {}
    if isinstance(parsed.get("round"), int) and not isinstance(parsed["round"], bool):
        kept["round"] = parsed["round"]
    if isinstance(parsed.get("evaluations"), list):
        kept["evaluations"] = [one for one in parsed["evaluations"] if isinstance(one, str) and one in evaluations]
    if isinstance(parsed.get("counts"), dict):
        kept["counts"] = {
            key: value
            for key, value in parsed["counts"].items()
            if key in recommendations and isinstance(value, int) and not isinstance(value, bool)
        }
    return json.dumps(kept, sort_keys=True)


@dataclass(frozen=True, slots=True)
class CorpusRemoved:
    #: Conversations deleted with the record (their files are owed).
    sessions: list[str]
    #: Conversations left because another person they list is on hold (`spare_held`).
    spared: list[str] = field(default_factory=list)
    #: Whether anything at all was deleted or rewritten: a replay over data already gone changes
    #: nothing, and must not count a removal (or void work in flight) for it.
    changed: bool = False


def held_conversations(conn: sqlite3.Connection, sessions: Iterable[str]) -> dict[str, list[Hold]]:
    """The conversations among `sessions` that list someone on legal hold, with the holds."""
    found: dict[str, list[Hold]] = {}
    for session in sessions:
        row = conn.execute("SELECT candidate_ids FROM chat_sessions WHERE id = ?", (session,)).fetchone()
        if row is None:
            continue
        try:
            listed = [str(one) for one in json.loads(row["candidate_ids"] or "[]")]
        except json.JSONDecodeError:
            listed = []
        if holds := _held(conn, listed):
            found[session] = holds
    return found


def remove_corpus(conn: sqlite3.Connection, candidate_id: str, *, spare_held: bool = False) -> CorpusRemoved:
    """Delete a candidate's corpus data, with the conversations that list them.

    A conversation that also lists someone on legal hold is that person's evidence too: it refuses
    the removal (`OnHold`), or with `spare_held` is left in place and reported (a re-applied erasure,
    which finishes once the hold is released). Exposures stay while an identified case of theirs
    needs them for its labels.
    """
    listing = [
        str(row["id"])
        for row in conn.execute(
            "SELECT chat_sessions.id FROM chat_sessions, json_each(chat_sessions.candidate_ids) AS listed "
            "WHERE listed.value = ?",
            (candidate_id,),
        )
    ]
    before = conn.total_changes
    held = held_conversations(conn, listing)
    if held and not spare_held:
        raise OnHold(sorted({hold.id: hold for holds in held.values() for hold in holds}.values(), key=_placed))
    sessions = [one for one in listing if one not in held]
    for session in sessions:
        conn.execute("DELETE FROM chat_sessions WHERE id = ?", (session,))
    conn.execute("DELETE FROM candidates WHERE id = ?", (candidate_id,))
    conn.execute("DELETE FROM candidates_fts WHERE candidate_id = ?", (candidate_id,))
    for table in (
        "scholar",
        "research",
        "interviews",
        "focus",
        "embeddings",
        "tags",
        "documents",
        "candidate_units",
        "record_activity",
    ):
        conn.execute(f"DELETE FROM {table} WHERE candidate_id = ?", (candidate_id,))
    for row in conn.execute(
        "SELECT id, action, detail FROM unit_events WHERE candidate_id = ?", (candidate_id,)
    ).fetchall():
        conn.execute(
            "UPDATE unit_events SET candidate_id = '', detail = ? WHERE id = ?",
            (_allowed(row["detail"], UNIT_EVENT_DETAIL_KEPT.get(row["action"], frozenset())), row["id"]),
        )
    _forget_exposures(conn, candidate_id)
    conn.execute(
        "UPDATE holds SET subject_id = '', reason = '', release_reason = '' "
        "WHERE kind = 'candidate' AND subject_id = ? AND released_at IS NOT NULL",
        (candidate_id,),
    )
    conn.execute("DELETE FROM skipped WHERE digest = ?", (candidate_id,))
    return CorpusRemoved(sessions=sessions, spared=sorted(held), changed=conn.total_changes > before)


def _placed(hold: Hold) -> str:
    return hold.placed_at


def _forget_exposures(conn: sqlite3.Connection, candidate_id: str) -> None:
    """A candidate's remaining exposures, once neither their record nor an identified case of theirs
    is left to need them (for that case's independence labels)."""
    if not candidate_id:
        return
    conn.execute(
        "DELETE FROM exposures WHERE candidate_id = ? "
        "AND NOT EXISTS (SELECT 1 FROM candidates WHERE id = ?) "
        "AND NOT EXISTS (SELECT 1 FROM cases WHERE candidate_id = ? AND data_state = 'identified')",
        (candidate_id, candidate_id, candidate_id),
    )


def minimise_cases(
    conn: sqlite3.Connection, case_ids: Iterable[str], how: Literal["request", "retention"], at: str
) -> int:
    """Minimise several closed cases together; how many were minimised.

    Every case's independence labels are frozen before any of them loses an exposure: an evaluator
    who read the candidate through one case must be labelled so in another whichever goes first.
    """
    ids = list(dict.fromkeys(case_ids))
    for case_id in ids:
        _freeze_labels(conn, case_id)
    return sum(minimise_case(conn, case_id, how, at, frozen=True) for case_id in ids)


def _freeze_labels(conn: sqlite3.Connection, case_id: str) -> None:
    record = _load(conn, case_id)
    if record is None or record.case.minimised:
        return
    evaluators = [one for one in record.assignments if one.stage_idx is not None]
    exposures = exposures_in(conn, record.case.candidate_id, [one.user_id for one in evaluators])
    for one in evaluators:
        first = conn.execute(
            "SELECT MIN(submitted_at) AS at FROM evaluations WHERE assignment_id = ? AND state = 'submitted'",
            (one.id,),
        ).fetchone()
        frozen = notes(record, one, exposures, first["at"] if first else None)
        conn.execute(
            "UPDATE assignments SET frozen_independence = ? WHERE id = ?",
            (json.dumps([note.model_dump(mode="json") for note in frozen]), one.id),
        )


def minimise_case(
    conn: sqlite3.Connection, case_id: str, how: Literal["request", "retention"], at: str, *, frozen: bool = False
) -> bool:
    """Minimise one closed case in place. False if there is no such case or it already is.

    Order matters: independence labels are frozen from the exposures before any exposure goes
    (`frozen`: `minimise_cases` already froze them, for every case it minimises, first).
    """
    record = _load(conn, case_id)
    if record is None or record.case.minimised:
        return False
    if record.case.state == "open":
        # Erasure ends an open case first, in the same transaction; retention never takes an open one.
        raise ValueError(f"case {case_id} is open: end it before minimising it")
    candidate_id = record.case.candidate_id
    if not frozen:
        _freeze_labels(conn, case_id)
    conn.execute(
        "UPDATE assignments SET remove_reason = NULL, replace_reason = NULL WHERE case_id = ?",
        (case_id,),
    )
    conn.execute("DELETE FROM evaluations WHERE case_id = ? AND state != 'submitted'", (case_id,))
    for row in conn.execute(
        "SELECT id, stage_idx, answers, recommendation FROM evaluations WHERE case_id = ?", (case_id,)
    ).fetchall():
        stage = record.doc.stages[row["stage_idx"]] if 0 <= row["stage_idx"] < len(record.doc.stages) else None
        try:
            answers = json.loads(row["answers"])
        except json.JSONDecodeError:
            answers = {}
        kept = structured_answers(stage, answers) if stage is not None and isinstance(answers, dict) else {}
        recommendation = (
            row["recommendation"] if stage is not None and row["recommendation"] in stage.recommendation else None
        )
        conn.execute(
            "UPDATE evaluations SET answers = ?, recommendation = ? WHERE id = ?",
            (json.dumps(kept, sort_keys=True), recommendation, row["id"]),
        )
    submitted: dict[int, set[str]] = {}
    for row in conn.execute("SELECT id, stage_idx FROM evaluations WHERE case_id = ?", (case_id,)):
        submitted.setdefault(row["stage_idx"], set()).add(str(row["id"]))
    for row in conn.execute(
        "SELECT id, stage_idx, basis FROM stage_decisions WHERE case_id = ?", (case_id,)
    ).fetchall():
        offered = (
            record.doc.stages[row["stage_idx"]].recommendation if 0 <= row["stage_idx"] < len(record.doc.stages) else []
        )
        conn.execute(
            "UPDATE stage_decisions SET rationale = ?, reopen_reason = NULL, basis = ? WHERE id = ?",
            (REMOVED[how], _basis(row["basis"], list(offered), submitted.get(row["stage_idx"], set())), row["id"]),
        )
    conn.execute(
        "UPDATE case_stages SET close_reason = NULL, skip_reason = NULL, reopen_reason = NULL WHERE case_id = ?",
        (case_id,),
    )
    conn.execute("UPDATE case_declarations SET note = NULL WHERE case_id = ?", (case_id,))
    conn.execute("DELETE FROM stage_comments WHERE case_id = ?", (case_id,))
    conn.execute("DELETE FROM stage_evidence_documents WHERE case_id = ?", (case_id,))
    conn.execute("DELETE FROM stage_evidence WHERE case_id = ?", (case_id,))
    conn.execute("DELETE FROM exposures WHERE case_id = ?", (case_id,))
    for row in conn.execute("SELECT id, kind, detail FROM case_events WHERE case_id = ?", (case_id,)).fetchall():
        conn.execute(
            "UPDATE case_events SET detail = ? WHERE id = ?",
            (_allowed(row["detail"], EVENT_DETAIL_KEPT.get(row["kind"], frozenset())), row["id"]),
        )
    conn.execute(
        "UPDATE cases SET candidate_id = '', candidate_name = '', title = ?, close_reason = NULL, "
        "data_state = 'minimised', minimised_at = ?, minimised_how = ? WHERE id = ?",
        (record.doc.name, at, how, case_id),
    )
    conn.execute(
        "UPDATE holds SET subject_id = '', reason = '', release_reason = '' "
        "WHERE kind = 'case' AND subject_id = ? AND released_at IS NOT NULL",
        (case_id,),
    )
    # Their corpus exposures, if this was the last thing that needed them.
    _forget_exposures(conn, candidate_id)
    return True


def delete_case_rows(conn: sqlite3.Connection, case_id: str) -> None:
    """A case and everything under it, children first (the deletion graph): retention's last step
    for a minimised case, and an admin's deletion of one (`CaseDeletionMixin.delete_case`)."""
    conn.execute("DELETE FROM stage_comments WHERE case_id = ?", (case_id,))
    conn.execute("DELETE FROM stage_decisions WHERE case_id = ?", (case_id,))
    conn.execute("DELETE FROM evaluations WHERE case_id = ?", (case_id,))
    conn.execute("DELETE FROM case_declarations WHERE case_id = ?", (case_id,))
    # Replacements first: an assignment may name the one it replaced.
    while conn.execute(
        "DELETE FROM assignments WHERE case_id = ? AND id NOT IN "
        "(SELECT replaces FROM assignments WHERE case_id = ? AND replaces IS NOT NULL)",
        (case_id, case_id),
    ).rowcount:
        pass
    conn.execute("DELETE FROM stage_evidence_documents WHERE case_id = ?", (case_id,))
    conn.execute("DELETE FROM stage_evidence WHERE case_id = ?", (case_id,))
    conn.execute("DELETE FROM exposures WHERE case_id = ?", (case_id,))
    conn.execute("DELETE FROM case_stages WHERE case_id = ?", (case_id,))
    conn.execute("DELETE FROM case_events WHERE case_id = ?", (case_id,))
    conn.execute("DELETE FROM cases WHERE id = ?", (case_id,))


def detach_exposures(conn: sqlite3.Connection, case_id: str) -> None:
    """Keep what the case's people were shown, without the case.

    That an evaluator read a stage's evaluations or decision stays true when the case goes, and the
    candidate's other cases label their independence from it ("a stage of another case about this
    candidate"). So each exposure is kept with the case and stage cleared, the earliest of any it
    now coincides with; `_forget_exposures` removes them once nothing about the candidate needs them.
    """
    conn.execute(
        "INSERT INTO exposures (user_id, candidate_id, kind, source, case_id, stage_idx, first_at) "
        "SELECT user_id, candidate_id, kind, source, '', -1, MIN(first_at) FROM exposures WHERE case_id = ? "
        "GROUP BY user_id, candidate_id, kind, source "
        "ON CONFLICT (user_id, candidate_id, kind, source, case_id, stage_idx) "
        "DO UPDATE SET first_at = MIN(first_at, excluded.first_at)",
        (case_id,),
    )
    conn.execute("DELETE FROM exposures WHERE case_id = ?", (case_id,))
