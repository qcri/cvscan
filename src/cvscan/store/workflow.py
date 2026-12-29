"""Hiring templates, cases, assignments, declarations and the case log.

Every change to a case is checked against the case's rules (`cvscan.workflow.cases`) and written
with its event in one transaction that holds the write lock, so two coordinators acting at once
cannot both pass a check that only one of them should.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import UTC, datetime
from typing import Any

from ..accounts import Actor
from ..workflow.cases import (
    Assignment,
    AssignmentRefused,
    Case,
    CaseRecord,
    CaseRole,
    CaseStage,
    Declaration,
    check_assignment,
    check_removal,
)
from ..workflow.templates import FROZEN, TemplateDoc
from .base import StoreBase
from .records import note_activity
from .units import UnitRefused


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _event(conn: sqlite3.Connection, case_id: str, actor: Actor, kind: str, **detail: object) -> None:
    conn.execute(
        "INSERT INTO case_events (at, case_id, actor_kind, actor_id, kind, detail) VALUES (?,?,?,?,?,?)",
        (_now(), case_id, actor.kind, actor.id, kind, json.dumps(detail, sort_keys=True)),
    )


def _load(conn: sqlite3.Connection, case_id: str) -> CaseRecord | None:
    row = conn.execute(
        "SELECT cases.*, template_versions.doc AS doc, template_versions.number AS template_number FROM cases "
        "JOIN template_versions ON template_versions.id = cases.template_version_id WHERE cases.id = ?",
        (case_id,),
    ).fetchone()
    if row is None:
        return None
    doc = TemplateDoc.model_validate_json(row["doc"], context=FROZEN)
    # The name the version was published under: renaming the template later changes no case.
    case = Case.model_validate(
        {**{key: row[key] for key in Case.model_fields if key != "template_name"}, "template_name": doc.name}
    )
    stages = [
        CaseStage.model_validate({key: value for key, value in dict(one).items() if key != "case_id"})
        for one in conn.execute("SELECT * FROM case_stages WHERE case_id = ? ORDER BY idx", (case_id,))
    ]
    assignments = [
        Assignment.model_validate({**dict(one), "user_name": one["user_name"]})
        for one in conn.execute(
            "SELECT assignments.*, users.name AS user_name FROM assignments "
            "JOIN users ON users.id = assignments.user_id WHERE case_id = ? ORDER BY assigned_at, assignments.id",
            (case_id,),
        )
    ]
    declarations = {
        one["user_id"]: Declaration(
            user_id=one["user_id"],
            user_name=one["user_name"],
            conflict=bool(one["conflict"]),
            kind=one["kind"],
            note=one["note"],
            recorded_by=one["recorded_by"],
            recorded_at=one["recorded_at"],
        )
        for one in conn.execute(
            "SELECT case_declarations.*, users.name AS user_name FROM case_declarations "
            "JOIN users ON users.id = case_declarations.user_id WHERE case_id = ?",
            (case_id,),
        )
    }
    return CaseRecord(case=case, doc=doc, stages=stages, assignments=assignments, declarations=declarations)


class CaseNotFound(LookupError):
    """No such case, or no such assignment."""


class TemplateGone(LookupError):
    """The template was deleted: no new case may follow any of its versions."""


class WorkflowMixin(StoreBase):
    """Templates, cases and the people in them."""

    # Templates

    def templates(self) -> list[dict[str, Any]]:
        """Every template with its latest published version, if any."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT templates.id, templates.name, templates.updated_at, templates.archived, templates.unit_id, "
                "MAX(template_versions.number) AS latest, MAX(template_versions.published_at) AS published_at "
                "FROM templates LEFT JOIN template_versions ON template_versions.template_id = templates.id "
                "WHERE templates.archived = 0 "
                "GROUP BY templates.id ORDER BY templates.name COLLATE NOCASE"
            ).fetchall()
        return [dict(row) for row in rows]

    def template(self, template_id: str) -> dict[str, Any] | None:
        """A template's draft, its published versions, newest first, and how many cases follow it.
        None for a deleted one."""
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM templates WHERE id = ? AND archived = 0", (template_id,)).fetchone()
            if row is None:
                return None
            cases = conn.execute(
                "SELECT COUNT(*) AS n, COALESCE(SUM(cases.state = 'open'), 0) AS open FROM cases "
                "JOIN template_versions ON template_versions.id = cases.template_version_id "
                "WHERE template_versions.template_id = ?",
                (template_id,),
            ).fetchone()
            versions = conn.execute(
                "SELECT template_versions.id, number, published_at, published_by, users.name AS published_by_name, "
                "source FROM template_versions LEFT JOIN users ON users.id = template_versions.published_by "
                "WHERE template_id = ? ORDER BY number DESC",
                (template_id,),
            ).fetchall()
        return {
            **dict(row),
            "versions": [dict(one) for one in versions],
            "cases": cases["n"],
            "open_cases": cases["open"],
        }

    def add_template(self, name: str, draft: str, *, actor: Actor, unit_id: str = "") -> str:
        """A new template, shared ('') or one unit's. The unit is checked live in the same
        transaction: an archived unit gets no new template."""
        template_id = uuid.uuid4().hex
        now = _now()
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if (
                unit_id
                and conn.execute("SELECT 1 FROM units WHERE id = ? AND archived_at IS NULL", (unit_id,)).fetchone()
                is None
            ):
                raise UnitRefused("No such unit, or it is archived.")
            conn.execute(
                "INSERT INTO templates (id, name, draft, created_by, created_at, updated_at, unit_id) "
                "VALUES (?,?,?,?,?,?,?)",
                (template_id, name, draft, actor.id, now, now, unit_id),
            )
        return template_id

    def save_template_draft(self, template_id: str, draft: str, name: str | None) -> bool:
        with self.connect() as conn:
            return bool(
                conn.execute(
                    "UPDATE templates SET draft = ?, name = COALESCE(?, name), updated_at = ? "
                    "WHERE id = ? AND archived = 0",
                    (draft, name, _now(), template_id),
                ).rowcount
            )

    def publish_template(
        self, template_id: str, source: str, doc: TemplateDoc, *, actor: Actor
    ) -> dict[str, Any] | None:
        """Freeze `source` (already validated as `doc`) as the template's next version."""
        version_id = uuid.uuid4().hex
        now = _now()
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute("SELECT 1 FROM templates WHERE id = ? AND archived = 0", (template_id,)).fetchone() is None:
                return None
            number = conn.execute(
                "SELECT COALESCE(MAX(number), 0) + 1 FROM template_versions WHERE template_id = ?", (template_id,)
            ).fetchone()[0]
            conn.execute(
                "INSERT INTO template_versions (id, template_id, number, source, doc, published_by, published_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (version_id, template_id, number, source, doc.model_dump_json(), actor.id, now),
            )
            conn.execute(
                "UPDATE templates SET name = ?, draft = ?, updated_at = ? WHERE id = ?",
                (doc.name, source, now, template_id),
            )
        return {"id": version_id, "template_id": template_id, "number": number, "published_at": now}

    def delete_template(self, template_id: str) -> dict[str, Any] | None:
        """Delete a template. One no case ever followed goes entirely, with its draft and versions.
        One that cases follow cannot: their stages, forms and rules are read from its versions for
        as long as the cases are kept. It is marked deleted instead -- gone from the list, refused
        to new cases, closed to edits -- and the versions those cases follow stay; the rest go. None if there is
        no such template (or it was already deleted)."""
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute("SELECT 1 FROM templates WHERE id = ? AND archived = 0", (template_id,)).fetchone() is None:
                return None
            cases = conn.execute(
                "SELECT COUNT(*) FROM cases JOIN template_versions ON template_versions.id = cases.template_version_id "
                "WHERE template_versions.template_id = ?",
                (template_id,),
            ).fetchone()[0]
            if cases:
                conn.execute("UPDATE templates SET archived = 1, updated_at = ? WHERE id = ?", (_now(), template_id))
                # Only the versions cases follow are kept: one no case used goes, as the template would.
                conn.execute(
                    "DELETE FROM template_versions WHERE template_id = ? "
                    "AND id NOT IN (SELECT template_version_id FROM cases)",
                    (template_id,),
                )
                return {"removed": False, "cases": cases}
            conn.execute("DELETE FROM template_versions WHERE template_id = ?", (template_id,))
            conn.execute("DELETE FROM templates WHERE id = ?", (template_id,))
        return {"removed": True, "cases": 0}

    def takes_part_in_version(self, user_id: str, version_id: str) -> bool:
        """Whether the person has a part (any role, coordinating included) in a case following this
        template version."""
        with self.connect() as conn:
            return (
                conn.execute(
                    "SELECT 1 FROM assignments JOIN cases ON cases.id = assignments.case_id "
                    "WHERE assignments.user_id = ? AND cases.template_version_id = ? LIMIT 1",
                    (user_id, version_id),
                ).fetchone()
                is not None
            )

    def template_version(self, version_id: str) -> tuple[dict[str, Any], TemplateDoc] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT template_versions.id, template_id, number, published_at, templates.unit_id AS unit_id "
                "FROM template_versions JOIN templates ON templates.id = template_versions.template_id "
                "WHERE template_versions.id = ?",
                (version_id,),
            ).fetchone()
            doc = conn.execute("SELECT doc FROM template_versions WHERE id = ?", (version_id,)).fetchone()
        if row is None:
            return None
        parsed = TemplateDoc.model_validate_json(doc["doc"], context=FROZEN)
        return {**dict(row), "template_name": parsed.name}, parsed

    def published_versions(self) -> dict[str, list[dict[str, Any]]]:
        """Each template's published versions, newest first: a hiring round keeps one version."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id, template_id, number, published_at FROM template_versions ORDER BY template_id, number DESC"
            ).fetchall()
        found: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            found.setdefault(row["template_id"], []).append(dict(row))
        return found

    # Cases

    def open_case(
        self,
        *,
        candidate_id: str,
        candidate_name: str,
        title: str,
        position_ref: str | None,
        version_id: str,
        doc: TemplateDoc,
        coordinator_id: str,
        actor: Actor,
        unit_id: str | None = None,
    ) -> str:
        """Open a case on a template version, with `coordinator_id` as its coordinator, for `unit_id`
        (None: install-wide). The unit is checked live in the same transaction as the insert, so a
        unit archived a moment earlier gets no case."""
        case_id = uuid.uuid4().hex
        now = _now()
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            # Checked here, not only by the caller: a template deleted a moment earlier gets no case.
            if (
                conn.execute(
                    "SELECT 1 FROM template_versions JOIN templates ON templates.id = template_versions.template_id "
                    "WHERE template_versions.id = ? AND templates.archived = 0",
                    (version_id,),
                ).fetchone()
                is None
            ):
                raise TemplateGone("That template was deleted: choose another.")
            if unit_id is not None:
                live = conn.execute(
                    "SELECT 1 FROM candidate_units cu JOIN units u ON u.id = cu.unit_id WHERE cu.unit_id = ? "
                    "AND cu.candidate_id = ? AND cu.archived_at IS NULL AND u.archived_at IS NULL",
                    (unit_id, candidate_id),
                ).fetchone()
                if live is None:
                    raise UnitRefused("That unit is archived or no longer holds a record of this candidate.")
            conn.execute(
                "INSERT INTO cases (id, candidate_id, candidate_name, title, position_ref, template_version_id, "
                "opened_by, opened_at, unit_id) VALUES (?,?,?,?,?,?,?,?,?)",
                (case_id, candidate_id, candidate_name, title, position_ref, version_id, coordinator_id, now, unit_id),
            )
            conn.executemany(
                "INSERT INTO case_stages (case_id, idx, name) VALUES (?,?,?)",
                [(case_id, idx, stage.name) for idx, stage in enumerate(doc.stages)],
            )
            assignment_id = uuid.uuid4().hex
            conn.execute(
                "INSERT INTO assignments (id, case_id, stage_idx, user_id, role, assigned_by, assigned_at) "
                "VALUES (?,?,NULL,?,?,?,?)",
                (assignment_id, case_id, coordinator_id, CaseRole.COORDINATOR.value, actor.id, now),
            )
            # Whoever opens a case declares, as they open it, that they have no conflict with the
            # candidate: the dialog asks, and the API refuses a case opened without it.
            conn.execute(
                "INSERT INTO case_declarations (case_id, user_id, conflict, kind, recorded_by, recorded_at) "
                "VALUES (?,?,0,'declared',?,?)",
                (case_id, coordinator_id, actor.id, now),
            )
            _event(conn, case_id, actor, "case.opened", candidate_id=candidate_id, template_version=version_id)
            _event(
                conn,
                case_id,
                actor,
                "assignment.added",
                assignment=assignment_id,
                user=coordinator_id,
                role="coordinator",
            )
            _event(conn, case_id, actor, "declared.no_conflict", user=coordinator_id)
        return case_id

    def case_record(self, case_id: str) -> CaseRecord | None:
        with self.connect() as conn:
            return _load(conn, case_id)

    def case_records(self, *, candidate_id: str | None = None) -> list[CaseRecord]:
        """Every case (of one candidate), newest first. The API filters them by who is asking."""
        with self.connect() as conn:
            ids = conn.execute(
                "SELECT id FROM cases WHERE (? IS NULL OR candidate_id = ?) ORDER BY opened_at DESC",
                (candidate_id, candidate_id),
            ).fetchall()
            return [record for one in ids if (record := _load(conn, one["id"])) is not None]

    def case_of_assignment(self, assignment_id: str) -> str | None:
        with self.connect() as conn:
            row = conn.execute("SELECT case_id FROM assignments WHERE id = ?", (assignment_id,)).fetchone()
        return row["case_id"] if row else None

    def add_assignment(
        self,
        case_id: str,
        *,
        user_id: str,
        user_corpus: bool,
        role: CaseRole,
        stage_idx: int | None,
        deadline: str | None,
        actor: Actor,
        replaces: str | None = None,
        reason: str | None = None,
    ) -> str:
        """Assign someone, if the case's rules allow it (`AssignmentRefused` says why not)."""
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            record = _load(conn, case_id)
            if record is None:
                raise CaseNotFound(case_id)
            if conn.execute("SELECT 1 FROM users WHERE id = ? AND active = 1", (user_id,)).fetchone() is None:
                raise AssignmentRefused("No active account with that id.")
            check_assignment(
                record,
                user_id=user_id,
                user_corpus=user_corpus,
                role=role,
                stage_idx=stage_idx,
                replaces=replaces,
                reason=reason,
            )
            assignment_id = uuid.uuid4().hex
            conn.execute(
                "INSERT INTO assignments (id, case_id, stage_idx, user_id, role, deadline, assigned_by, assigned_at, "
                "replaces, replace_reason, remove_reason) VALUES (?,?,?,?,?,?,?,?,?,?,NULL)",
                (
                    assignment_id,
                    case_id,
                    stage_idx,
                    user_id,
                    role.value,
                    deadline,
                    actor.id,
                    _now(),
                    replaces,
                    (reason or "").strip() or None if replaces else None,
                ),
            )
            started = stage_idx is not None and any(
                one.idx == stage_idx and one.state != "waiting" for one in record.stages
            )
            _event(
                conn,
                case_id,
                actor,
                "assignment.replaced" if replaces else "assignment.added",
                assignment=assignment_id,
                user=user_id,
                role=role.value,
                stage=stage_idx,
                deadline=deadline,
                replaces=replaces,
                after_start=started,
            )
        return assignment_id

    def remove_assignment(self, assignment_id: str, *, reason: str | None, actor: Actor) -> None:
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT case_id FROM assignments WHERE id = ?", (assignment_id,)).fetchone()
            record = _load(conn, row["case_id"]) if row else None
            if record is None:
                raise CaseNotFound(assignment_id)
            assignment = next(one for one in record.assignments if one.id == assignment_id)
            submitted = (
                conn.execute(
                    "SELECT 1 FROM evaluations WHERE assignment_id = ? AND state = 'submitted'", (assignment_id,)
                ).fetchone()
                is not None
            )
            check_removal(record, assignment, submitted=submitted, reason=reason)
            conn.execute(
                "UPDATE assignments SET removed_at = ?, removed_by = ?, remove_reason = ? WHERE id = ?",
                (_now(), actor.id, reason, assignment_id),
            )
            _event(
                conn,
                record.case.id,
                actor,
                "assignment.removed",
                assignment=assignment_id,
                user=assignment.user_id,
                role=assignment.role.value,
                stage=assignment.stage_idx,
                reason=reason,
            )

    def set_deadline(self, assignment_id: str, deadline: str | None, *, actor: Actor) -> None:
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT case_id, deadline, removed_at FROM assignments WHERE id = ?", (assignment_id,)
            ).fetchone()
            record = _load(conn, row["case_id"]) if row else None
            if record is None:
                raise CaseNotFound(assignment_id)
            if record.case.state != "open" or row["removed_at"]:
                raise AssignmentRefused("That assignment can no longer change.")
            conn.execute("UPDATE assignments SET deadline = ? WHERE id = ?", (deadline, assignment_id))
            _event(
                conn,
                record.case.id,
                actor,
                "assignment.deadline",
                assignment=assignment_id,
                was=row["deadline"],
                now=deadline,
            )

    def declare(
        self, case_id: str, user_id: str, *, conflict: bool, note: str | None, entered: bool, actor: Actor
    ) -> None:
        """Record a conflict-of-interest declaration: by the person (`entered` False) or a
        coordinator (`entered` True, conflict only). A conflict is permanent and removes the
        person's assignments in the case; "no conflict" can later become a conflict, never back."""
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            record = _load(conn, case_id)
            if record is None:
                raise CaseNotFound(case_id)
            # A conflict is recordable even once the case is closed -- a relationship can come to
            # light after the decision, and the record should show it. "No conflict" is not.
            if record.case.minimised:
                raise AssignmentRefused(
                    "This case was minimised after an erasure or under retention; it takes no change."
                )
            if record.case.state != "open" and not conflict:
                raise AssignmentRefused("The case is closed.")
            existing = record.declarations.get(user_id)
            if existing and existing.conflict:
                raise AssignmentRefused("A conflict of interest is already recorded; it is permanent.")
            if not conflict and existing:
                raise AssignmentRefused("Already declared.")
            # No guard for the last coordinator: a conflict is always recordable. A case left without
            # a coordinator says so, and an admin appoints one (`CaseRecord.coordinators`).
            now = _now()
            conn.execute(
                "INSERT INTO case_declarations (case_id, user_id, conflict, kind, note, recorded_by, recorded_at) "
                "VALUES (?,?,?,?,?,?,?) ON CONFLICT (case_id, user_id) DO UPDATE SET conflict = excluded.conflict, "
                "kind = excluded.kind, note = excluded.note, recorded_by = excluded.recorded_by, "
                "recorded_at = excluded.recorded_at",
                (case_id, user_id, int(conflict), "entered" if entered else "declared", note, actor.id, now),
            )
            if conflict:
                conn.execute(
                    "UPDATE assignments SET removed_at = ?, removed_by = ?, remove_reason = 'conflict of interest' "
                    "WHERE case_id = ? AND user_id = ? AND removed_at IS NULL",
                    (now, actor.id, case_id, user_id),
                )
            kind = ("conflict.entered" if entered else "conflict.declared") if conflict else "declared.no_conflict"
            # The note stays in its table, for coordinators: the log never carries free text.
            _event(conn, case_id, actor, kind, user=user_id)

    def close_case(self, case_id: str, *, outcome: str, reason: str | None, actor: Actor) -> None:
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if not conn.execute(
                "UPDATE cases SET state = 'closed', outcome = ?, close_reason = ?, closed_by = ?, closed_at = ? "
                "WHERE id = ? AND state = 'open'",
                (outcome, reason, actor.id, _now(), case_id),
            ).rowcount:
                raise AssignmentRefused("The case is already closed.")
            _event(conn, case_id, actor, "case.closed", outcome=outcome)
            # Activity on the candidate's record in the case's unit, or on every record of theirs for
            # a case in no unit, and on their record outside units: retention counts from a case's
            # closing, not from its opening.
            closed = _now()
            conn.execute(
                "UPDATE candidate_units SET active_at = ? WHERE candidate_id = "
                "(SELECT candidate_id FROM cases WHERE id = ?) AND ("
                "(SELECT COALESCE(unit_id, '') FROM cases WHERE id = ?) IN ('', candidate_units.unit_id))",
                (closed, case_id, case_id),
            )
            row = conn.execute("SELECT candidate_id FROM cases WHERE id = ?", (case_id,)).fetchone()
            if row is not None and row["candidate_id"]:
                note_activity(conn, row["candidate_id"], closed)

    def case_events(self, case_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                # The subject (`detail.user`: who was assigned, or declared) by name too: someone a
                # conflict was recorded for may never have been assigned.
                "SELECT case_events.*, actor.name AS actor_name, subject.name AS subject_name FROM case_events "
                "LEFT JOIN users AS actor ON actor.id = case_events.actor_id "
                "LEFT JOIN users AS subject ON subject.id = json_extract(case_events.detail, '$.user') "
                "WHERE case_id = ? ORDER BY case_events.id",
                (case_id,),
            ).fetchall()
        return [{**dict(row), "detail": json.loads(row["detail"])} for row in rows]
