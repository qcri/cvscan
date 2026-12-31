"""An admin deleting a hiring case: one opened by mistake, for a test, or twice.

Not a way around the rules that keep cases: a legal hold on the case or its candidate refuses it,
the admin says why, and the account history keeps who deleted which case, when and why -- but not
who the candidate was, since that record outlives the case and the person may later ask to be
forgotten. So the reason is one of a few fixed ones, never free text that could name them.

Retention and erasure, which keep a case's scores and outcome by minimising it, are the way to
dispose of a real case; this removes it entirely.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any, Literal, get_args

from ..accounts import Actor
from .base import StoreBase
from .disposition import _forget_exposures, delete_case_rows, detach_exposures
from .errors import StoreError
from .generation import bump
from .hold_check import refuse_if_held


class CaseDeletionRefused(StoreError):
    """The deletion is refused, with why."""


#: Why a case is deleted. Fixed words rather than free text: the account history outlives the case,
#: and a sentence typed there could name the candidate where no erasure finds it.
DeletionReason = Literal["mistake", "duplicate", "test", "other"]
REASONS: tuple[str, ...] = get_args(DeletionReason)


class CaseDeletionMixin(StoreBase):
    def delete_case(self, case_id: str, *, reason: str, actor: Actor) -> dict[str, Any] | None:
        """Delete a case and everything under it. None if there is no such case.

        Raises `OnHold` while a hold covers the case (a hold on it, or on its candidate), and
        `CaseDeletionRefused` for a reason that is not one of `REASONS`.
        """
        if reason not in REASONS:
            raise CaseDeletionRefused(f"The reason must be one of: {', '.join(REASONS)}.")
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT cases.id, cases.candidate_id, cases.state, cases.outcome, cases.opened_at, "
                "cases.data_state, cases.unit_id, templates.name AS template_name, "
                "template_versions.number AS template_number "
                "FROM cases JOIN template_versions ON template_versions.id = cases.template_version_id "
                "JOIN templates ON templates.id = template_versions.template_id WHERE cases.id = ?",
                (case_id,),
            ).fetchone()
            if row is None:
                return None
            refuse_if_held(conn, case_ids=[case_id])
            digests = [
                str(one["digest"])
                for one in conn.execute(
                    "SELECT DISTINCT digest FROM stage_evidence_documents WHERE case_id = ?", (case_id,)
                )
            ]
            detach_exposures(conn, case_id)
            # Released holds about it keep their dates, not what the case was or why it was held: as
            # minimising does, since the case they named is gone.
            conn.execute(
                "UPDATE holds SET subject_id = '', reason = '', release_reason = '' "
                "WHERE kind = 'case' AND subject_id = ? AND released_at IS NOT NULL",
                (case_id,),
            )
            delete_case_rows(conn, case_id)
            _forget_exposures(conn, row["candidate_id"])
            detail = {
                "case_id": case_id,
                "template": row["template_name"],
                "template_number": row["template_number"],
                "state": row["state"],
                "outcome": row["outcome"],
                "opened_at": row["opened_at"],
                "minimised": row["data_state"] == "minimised",
                "unit_id": row["unit_id"],
                "reason": reason,
            }
            conn.execute(
                "INSERT INTO account_events (at, actor_kind, actor_id, action, target_id, detail) "
                "VALUES (?, ?, ?, 'case.deleted', NULL, ?)",
                (datetime.now(UTC).isoformat(), actor.kind, actor.id, json.dumps(detail, sort_keys=True)),
            )
            bump(conn)
        # After the commit: the stage's document copies nothing else refers to now.
        self._forget_kept_copies(digests)
        return {"deleted": True}
