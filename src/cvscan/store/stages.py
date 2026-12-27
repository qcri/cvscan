"""Stages at work: opening, evaluations, the reveal, decisions, reopening and the discussion.

Each change takes the write lock, settles any stage whose deadline has passed, re-checks the
stage's rules (`cvscan.workflow.stages`) against what is in the database now, and writes the
change with its event in one transaction. A reveal is written in the transaction of whatever
caused it -- the last submission, a coordinator's close, the first request after a deadline -- so
no request ever sees a stage that should have revealed and has not, or the reverse.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import UTC, datetime
from typing import Any

from ..accounts import Actor
from ..workflow.cases import CaseRecord
from ..workflow.narrowing import NOT_NARROWED, Narrowing, narrowing
from ..workflow.stages import (
    Evaluation,
    EvaluationState,
    RevealHow,
    StageChanged,
    StageComment,
    StageDecision,
    StageFile,
    StageRefused,
    StageState,
    check_amend,
    check_close,
    check_open,
    check_write,
    clean_answers,
    earlier_stages_settled,
    reveal_due,
)
from ..workflow.templates import Reveal
from .base import StoreBase
from .workflow import CaseNotFound, _event, _load

#: Who reveals a stage at its deadline, or when its last evaluation arrives: the rule, not a person.
SYSTEM = Actor("system")


def _now() -> datetime:
    return datetime.now(UTC)


def _file(conn: sqlite3.Connection, record: CaseRecord, idx: int) -> StageFile:
    if not 0 <= idx < len(record.stages):
        raise CaseNotFound(f"{record.case.id} stage {idx}")
    case_id = record.case.id
    evaluations = [
        Evaluation.model_validate({**dict(one), "answers": json.loads(one["answers"])})
        for one in conn.execute(
            "SELECT evaluations.*, users.name AS user_name FROM evaluations "
            "JOIN users ON users.id = evaluations.user_id "
            "WHERE case_id = ? AND stage_idx = ? ORDER BY created_at, version",
            (case_id, idx),
        )
    ]
    decisions = [
        StageDecision.model_validate({**dict(one), "basis": json.loads(one["basis"]) if one["basis"] else None})
        for one in conn.execute(
            "SELECT stage_decisions.*, users.name AS decided_by_name FROM stage_decisions "
            "JOIN users ON users.id = stage_decisions.decided_by WHERE case_id = ? AND stage_idx = ? "
            "ORDER BY decided_at, stage_decisions.id",
            (case_id, idx),
        )
    ]
    comments = [
        StageComment.model_validate(dict(one))
        for one in conn.execute(
            "SELECT stage_comments.*, users.name AS user_name FROM stage_comments "
            "JOIN users ON users.id = stage_comments.user_id WHERE case_id = ? AND stage_idx = ? "
            "ORDER BY created_at, stage_comments.id",
            (case_id, idx),
        )
    ]
    return StageFile(record=record, idx=idx, evaluations=evaluations, decisions=decisions, comments=comments)


def _reveal(
    conn: sqlite3.Connection, file: StageFile, how: RevealHow, actor: Actor, *, reason: str | None = None
) -> None:
    """Reveal (or, sealed, close) the stage. Permanent. A draft not yet submitted stays its
    author's: they can still submit it, reading nobody else's until they do."""
    case_id, idx = file.record.case.id, file.idx
    submitted = len(file.current())
    now = _now().isoformat()
    if not conn.execute(
        "UPDATE case_stages SET state = 'revealed', revealed_at = ?, revealed_how = ?, revealed_submitted = ?, "
        "close_reason = ? WHERE case_id = ? AND idx = ? AND state = 'evaluating'",
        (now, how.value, submitted, reason, case_id, idx),
    ).rowcount:
        raise StageRefused("The stage is no longer being evaluated.")
    _event(
        conn,
        case_id,
        actor,
        "stage.revealed" if file.rules.reveal is not Reveal.SEALED else "stage.closed",
        stage=idx,
        how=how.value,
        submitted=submitted,
        roster=file.stage.roster_size,
    )


def _settle(conn: sqlite3.Connection, case_id: str) -> CaseRecord:
    """Reveal whatever the rules say has revealed by now; the case as it then stands."""
    record = _load(conn, case_id)
    if record is None:
        raise CaseNotFound(case_id)
    if record.case.state != "open":
        return record
    now = _now()
    changed = False
    for stage in record.stages:
        if stage.state != StageState.EVALUATING:
            continue
        file = _file(conn, record, stage.idx)
        if (how := reveal_due(file, now)) is not None:
            _reveal(conn, file, how, SYSTEM)
            changed = True
    if changed:
        record = _load(conn, case_id) or record
    return record


def _locked(conn: sqlite3.Connection, case_id: str, idx: int) -> StageFile:
    """Take the write lock, settle the case, and load the stage as it now stands."""
    conn.execute("BEGIN IMMEDIATE")
    record = _settle(conn, case_id)
    return _file(conn, record, idx)


class StagesMixin(StoreBase):
    """Stages, evaluations, decisions and discussion."""

    def settle(self, case_id: str) -> None:
        """Reveal any stage of the case whose deadline has passed. Cheap when nothing is due."""
        with self.connect() as conn:
            due = conn.execute(
                "SELECT 1 FROM case_stages JOIN cases ON cases.id = case_stages.case_id WHERE case_id = ? "
                "AND case_stages.state = 'evaluating' AND cases.state = 'open' AND deadline IS NOT NULL "
                "AND deadline <= ?",
                (case_id, _now().isoformat()),
            ).fetchone()
            if due is None:
                return
            conn.execute("BEGIN IMMEDIATE")
            _settle(conn, case_id)

    def settle_all(self) -> None:
        """Settle every case with a stage past its deadline (for lists that span cases)."""
        with self.connect() as conn:
            ids = [
                row["case_id"]
                for row in conn.execute(
                    "SELECT DISTINCT case_id FROM case_stages WHERE state = 'evaluating' AND deadline IS NOT NULL "
                    "AND deadline <= ?",
                    (_now().isoformat(),),
                )
            ]
        for case_id in ids:
            self.settle(case_id)

    def narrowing_for(self, user_id: str) -> Narrowing:
        """The candidates the CV database hides from `user_id` because of their part in cases.

        Only the cases they have or had a part in are read -- an assignment or a declaration --
        so this costs nothing for the many people who are in none.
        """
        with self.connect() as conn:
            ids = [
                row["case_id"]
                for row in conn.execute(
                    "SELECT case_id FROM assignments WHERE user_id = ? "
                    "UNION SELECT case_id FROM case_declarations WHERE user_id = ?",
                    (user_id, user_id),
                )
            ]
        if not ids:
            return NOT_NARROWED
        for case_id in ids:
            # A stage past its deadline reveals when anyone looks; looking here counts.
            self.settle(case_id)
        with self.connect() as conn:
            records = [record for case_id in ids if (record := _load(conn, case_id)) is not None]
            submitted: dict[str, set[int]] = {}
            for row in conn.execute(
                "SELECT DISTINCT case_id, stage_idx FROM evaluations WHERE user_id = ? AND state = 'submitted'",
                (user_id,),
            ):
                submitted.setdefault(row["case_id"], set()).add(row["stage_idx"])
        found = narrowing(records, user_id, submitted)
        return found.with_same_person(self.same_person(found.ids)) if found else found

    def stage_file(self, case_id: str, idx: int) -> StageFile:
        with self.connect() as conn:
            record = _load(conn, case_id)
            if record is None:
                raise CaseNotFound(case_id)
            return _file(conn, record, idx)

    def submitted_stages(self, case_id: str, user_id: str) -> set[int]:
        """The stages of a case where `user_id` has submitted an evaluation."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT DISTINCT stage_idx FROM evaluations WHERE case_id = ? AND user_id = ? AND state = 'submitted'",
                (case_id, user_id),
            ).fetchall()
        return {row["stage_idx"] for row in rows}

    # The stage's course

    def open_stage(self, case_id: str, idx: int, *, deadline: datetime | None, actor: Actor) -> None:
        with self.connect() as conn:
            file = _locked(conn, case_id, idx)
            now = _now()
            check_open(file, deadline=deadline, now=now)
            roster = len(file.evaluators())
            conn.execute(
                "UPDATE case_stages SET state = 'evaluating', opened_at = ?, opened_by = ?, roster_size = ?, "
                "deadline = ? WHERE case_id = ? AND idx = ? AND state = 'waiting'",
                (now.isoformat(), actor.id, roster, deadline.isoformat() if deadline else None, case_id, idx),
            )
            # The evidence is fixed in the same transaction, so a stage is never open without it.
            self._take_evidence(conn, case_id, idx, file.record.case.candidate_id, now.isoformat())
            _event(
                conn,
                case_id,
                actor,
                "stage.opened",
                stage=idx,
                roster=roster,
                deadline=deadline.isoformat() if deadline else None,
            )

    def close_stage(self, case_id: str, idx: int, *, reason: str | None, actor: Actor) -> RevealHow:
        with self.connect() as conn:
            file = _locked(conn, case_id, idx)
            how = check_close(file, reason=reason)
            _reveal(conn, file, how, actor, reason=(reason or "").strip() or None)
            return how

    def skip_stage(self, case_id: str, idx: int, *, reason: str, actor: Actor) -> None:
        with self.connect() as conn:
            file = _locked(conn, case_id, idx)
            if file.record.case.state != "open":
                raise StageRefused("The case is closed.")
            if file.state is not StageState.WAITING:
                raise StageRefused("Only a stage that has not opened can be skipped.")
            if not earlier_stages_settled(file.record, idx):
                raise StageRefused("Earlier stages must be decided or skipped first.")
            conn.execute(
                "UPDATE case_stages SET state = 'skipped', skip_reason = ? WHERE case_id = ? AND idx = ?",
                (reason, case_id, idx),
            )
            _event(conn, case_id, actor, "stage.skipped", stage=idx)

    def decide_stage(
        self,
        case_id: str,
        idx: int,
        *,
        user_id: str,
        outcome: str,
        rationale: str,
        basis: str,
        actor: Actor,
    ) -> None:
        """Record the decision. `basis` is the `StageFile.basis_token` of the page the decider
        read; if the evidence has changed since -- an amendment, a late submission, a recusal --
        the decision is refused, so a rationale never stands on evidence its author did not see."""
        with self.connect() as conn:
            file = _locked(conn, case_id, idx)
            if file.record.case.state != "open":
                raise StageRefused("The case is closed.")
            if file.state is not StageState.REVEALED:
                raise StageRefused("A stage is decided after its evaluations are revealed, once.")
            if user_id not in file.eligible_decider_ids():
                raise StageRefused("You do not record this stage's decision.")
            if basis != file.basis_token():
                raise StageChanged(
                    "The evaluations changed while you were reading them. Read them again before deciding."
                )
            if outcome not in file.rules.decision.outcomes:
                raise StageRefused(f"Pick one of: {', '.join(file.rules.decision.outcomes)}.")
            now = _now().isoformat()
            conn.execute(
                "INSERT INTO stage_decisions (id, case_id, stage_idx, round, outcome, rationale, decided_by, "
                "decided_at, basis) VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    uuid.uuid4().hex,
                    case_id,
                    idx,
                    file.stage.round,
                    outcome,
                    rationale,
                    user_id,
                    now,
                    json.dumps(file.basis(), sort_keys=True),
                ),
            )
            conn.execute(
                "UPDATE case_stages SET state = 'decided', decided_at = ? WHERE case_id = ? AND idx = ?",
                (now, case_id, idx),
            )
            # Drafts nobody submitted -- a late evaluation, an amendment -- stop here, kept for their authors.
            conn.execute(
                "UPDATE evaluations SET state = 'lapsed', updated_at = ? WHERE case_id = ? AND stage_idx = ? "
                "AND state = 'draft'",
                (now, case_id, idx),
            )
            _event(conn, case_id, actor, "stage.decided", stage=idx, outcome=outcome, round=file.stage.round)

    def reopen_stage(self, case_id: str, idx: int, *, reason: str, actor: Actor) -> None:
        with self.connect() as conn:
            file = _locked(conn, case_id, idx)
            if file.record.case.state != "open":
                raise StageRefused("The case is closed.")
            if file.state is not StageState.DECIDED:
                raise StageRefused("Only a decided stage can be reopened.")
            if any(one.idx > idx and one.state != StageState.WAITING for one in file.record.stages):
                raise StageRefused("A later stage has already moved on from this decision; it cannot be reopened.")
            now = _now().isoformat()
            conn.execute(
                "UPDATE stage_decisions SET superseded_at = ?, reopen_reason = ? WHERE case_id = ? "
                "AND stage_idx = ? AND superseded_at IS NULL",
                (now, reason, case_id, idx),
            )
            conn.execute(
                "UPDATE case_stages SET state = 'revealed', decided_at = NULL, round = round + 1, reopen_reason = ? "
                "WHERE case_id = ? AND idx = ?",
                (reason, case_id, idx),
            )
            _event(conn, case_id, actor, "stage.reopened", stage=idx, round=file.stage.round + 1)

    # Evaluations

    def save_draft(
        self,
        case_id: str,
        idx: int,
        *,
        user_id: str,
        answers: dict[str, Any],
        recommendation: str | None,
        actor: Actor,
    ) -> Evaluation:
        """Save the evaluator's draft, starting one if they have none: a first draft, a late one
        after the reveal, or nothing if they have submitted (they amend instead)."""
        with self.connect() as conn:
            file = _locked(conn, case_id, idx)
            assignment, draft = check_write(file, user_id)
            kept, recommendation = clean_answers(file.rules, answers, recommendation, complete=False)
            now = _now().isoformat()
            if draft is None:
                version = 1 + max((one.version for one in file.mine(user_id)), default=0)
                draft_id = uuid.uuid4().hex
                conn.execute(
                    "INSERT INTO evaluations (id, case_id, stage_idx, assignment_id, user_id, version, answers, "
                    "recommendation, state, after_reveal, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        draft_id,
                        case_id,
                        idx,
                        assignment.id,
                        user_id,
                        version,
                        json.dumps(kept, sort_keys=True),
                        recommendation,
                        EvaluationState.DRAFT.value,
                        int(file.state is not StageState.EVALUATING),
                        now,
                        now,
                    ),
                )
            else:
                draft_id = draft.id
                conn.execute(
                    "UPDATE evaluations SET answers = ?, recommendation = ?, updated_at = ? "
                    "WHERE id = ? AND state = 'draft'",
                    (json.dumps(kept, sort_keys=True), recommendation, now, draft_id),
                )
            return next(one for one in _file(conn, file.record, idx).evaluations if one.id == draft_id)

    def submit_evaluation(
        self,
        case_id: str,
        idx: int,
        *,
        user_id: str,
        answers: dict[str, Any],
        recommendation: str | None,
        actor: Actor,
    ) -> Evaluation:
        """Submit, for good, exactly the answers the evaluator confirmed -- not whatever autosave
        last reached the database -- in one transaction with their draft. The last submission
        reveals an all-submitted stage."""
        with self.connect() as conn:
            file = _locked(conn, case_id, idx)
            assignment, draft = check_write(file, user_id)
            kept, recommendation = clean_answers(file.rules, answers, recommendation, complete=True)
            now = _now().isoformat()
            after = file.state is not StageState.EVALUATING
            if draft is None:
                version = 1 + max((one.version for one in file.mine(user_id)), default=0)
                draft = Evaluation(
                    id=uuid.uuid4().hex,
                    case_id=case_id,
                    stage_idx=idx,
                    assignment_id=assignment.id,
                    user_id=user_id,
                    user_name="",
                    version=version,
                    answers=kept,
                    recommendation=recommendation,
                    state=EvaluationState.DRAFT,
                    after_reveal=after,
                    created_at=now,
                    updated_at=now,
                )
                conn.execute(
                    "INSERT INTO evaluations (id, case_id, stage_idx, assignment_id, user_id, version, answers, "
                    "recommendation, state, after_reveal, created_at, updated_at) "
                    "VALUES (?,?,?,?,?,?,?,?,'draft',?,?,?)",
                    (draft.id, case_id, idx, assignment.id, user_id, version, "{}", None, int(after), now, now),
                )
            conn.execute(
                "UPDATE evaluations SET answers = ?, recommendation = ?, state = 'submitted', submitted_at = ?, "
                "updated_at = ?, after_reveal = ? WHERE id = ? AND state = 'draft'",
                (
                    json.dumps(kept, sort_keys=True),
                    recommendation,
                    now,
                    now,
                    int(after or draft.after_reveal),
                    draft.id,
                ),
            )
            _event(
                conn,
                case_id,
                actor,
                "evaluation.amended" if draft.version > 1 and file.has_submitted(user_id) else "evaluation.submitted",
                stage=idx,
                user=user_id,
                version=draft.version,
                after_reveal=after or draft.after_reveal,
            )
            refreshed = _file(conn, file.record, idx)
            if (how := reveal_due(refreshed, _now())) is not None:
                _reveal(conn, refreshed, how, SYSTEM)
            return next(one for one in refreshed.evaluations if one.id == draft.id)

    def start_amendment(self, case_id: str, idx: int, *, user_id: str, actor: Actor) -> Evaluation:
        """Start amending: a new draft version, from the latest submitted one, which stays as it was."""
        with self.connect() as conn:
            file = _locked(conn, case_id, idx)
            assignment, latest = check_amend(file, user_id)
            now = _now().isoformat()
            draft_id = uuid.uuid4().hex
            version = 1 + max(one.version for one in file.mine(user_id))
            conn.execute(
                "INSERT INTO evaluations (id, case_id, stage_idx, assignment_id, user_id, version, answers, "
                "recommendation, state, after_reveal, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,'draft',1,?,?)",
                (
                    draft_id,
                    case_id,
                    idx,
                    assignment.id,
                    user_id,
                    version,
                    json.dumps(latest.answers, sort_keys=True),
                    latest.recommendation,
                    now,
                    now,
                ),
            )
            return next(one for one in _file(conn, file.record, idx).evaluations if one.id == draft_id)

    def discard_amendment(self, case_id: str, idx: int, *, user_id: str, actor: Actor) -> None:
        """Drop an amendment not yet submitted. A first draft is never discarded: it is all they have."""
        with self.connect() as conn:
            file = _locked(conn, case_id, idx)
            _, draft = check_write(file, user_id)
            if draft is None or not file.has_submitted(user_id):
                raise StageRefused("There is no amendment in progress.")
            conn.execute("DELETE FROM evaluations WHERE id = ? AND state = 'draft'", (draft.id,))

    # Discussion and reads

    def add_comment(self, case_id: str, idx: int, *, user_id: str, body: str, actor: Actor) -> StageComment:
        """Post to the stage's discussion. The route checks `stage_access`; the state is re-checked here."""
        with self.connect() as conn:
            file = _locked(conn, case_id, idx)
            if file.record.case.state != "open" or file.state is not StageState.REVEALED:
                raise StageRefused("The discussion is open after the reveal and until the decision.")
            if file.rules.reveal is Reveal.SEALED:
                raise StageRefused("A sealed stage has no discussion.")
            comment_id = uuid.uuid4().hex
            now = _now().isoformat()
            conn.execute(
                "INSERT INTO stage_comments (id, case_id, stage_idx, user_id, body, created_at) VALUES (?,?,?,?,?,?)",
                (comment_id, case_id, idx, user_id, body, now),
            )
            _event(conn, case_id, actor, "comment.posted", stage=idx)
            return next(one for one in _file(conn, file.record, idx).comments if one.id == comment_id)

    def log_early_read(self, case_id: str, idx: int, *, count: int, actor: Actor) -> None:
        """Record that someone read a stage's evaluations before its reveal (a chair, as allowed).

        Once for each new number of evaluations they could read: reloading the page adds nothing,
        while a read after another submission arrived is a new read and is recorded."""
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            last = conn.execute(
                "SELECT detail FROM case_events WHERE case_id = ? AND kind = 'evaluations.read_early' "
                "AND actor_id IS ? AND json_extract(detail, '$.stage') = ? ORDER BY id DESC LIMIT 1",
                (case_id, actor.id, idx),
            ).fetchone()
            if last is not None and json.loads(last["detail"]).get("count") == count:
                return
            _event(conn, case_id, actor, "evaluations.read_early", stage=idx, count=count)
