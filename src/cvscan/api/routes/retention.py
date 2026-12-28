"""Retention periods and the sweep, for admins (docs/retention.md).

Counts only, never names: the preview says how many of each kind are due in each unit and why the
rest stay, so it shows an admin nothing their role would not. Running from the page carries the
policy revision the preview was computed under, and is refused if an admin has changed it since.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, StrictInt

from ...store.retention import (
    KIND_LABELS,
    SETTING_HELP,
    SETTINGS,
    Policy,
    PolicyChanged,
    Preview,
    RetentionRefused,
    RunRecord,
)
from ..access import PrincipalDep
from ..deps import StoreDep

router = APIRouter(tags=["retention"])

# Strict: JSON `true` is not one day, nor "30" thirty.
PeriodValue = StrictInt | Literal["keep"] | None


class SettingView(BaseModel):
    name: str
    period: PeriodValue = Field(description="Days, 'keep', or null when not set (nothing goes under it).")
    covers: str


class PolicyView(BaseModel):
    revision: int
    set_up: bool = Field(description="False until a period is set: retention removes nothing.")
    settings: list[SettingView]


class PolicyBody(BaseModel):
    periods: dict[str, PeriodValue] = Field(description="Every setting; one left out is not set.")
    revision: int | None = Field(
        default=None, description="The revision the change was made from: refused (409) if another admin saved since."
    )


class GroupView(BaseModel):
    kind: str
    label: str
    unit_id: str | None
    unit_name: str | None
    due: int
    protected: dict[str, int] = Field(description="Due, but staying: how many, by why.")


class PreviewView(BaseModel):
    at: str
    policy: PolicyView
    groups: list[GroupView]


class RunBody(BaseModel):
    revision: int = Field(description="The policy revision of the preview the run is confirming.")


class RunView(BaseModel):
    id: str
    started_at: str
    finished_at: str | None
    trigger: str
    by: str
    revision: int
    counts: dict[str, int]
    labels: dict[str, str]
    error: str | None


def _policy(policy: Policy) -> PolicyView:
    return PolicyView(
        revision=policy.revision,
        set_up=policy.set_up,
        settings=[
            SettingView(name=name, period=policy.periods.get(name), covers=SETTING_HELP[name]) for name in SETTINGS
        ],
    )


def _run(record: RunRecord, names: dict[str, str]) -> RunView:
    by = names.get(record.actor_id or "", "") or {
        "cli": "the command line",
        "daily": "the daily run",
        "api": "the API token",
    }.get(record.trigger, record.trigger)
    return RunView(
        id=record.id,
        started_at=record.started_at,
        finished_at=record.finished_at,
        trigger=record.trigger,
        by=by,
        revision=record.revision,
        counts=record.counts,
        labels={name: KIND_LABELS.get(name, name) for name in record.counts},
        error=record.error,
    )


@router.get("/retention", summary="The retention periods")
def get_policy(store: StoreDep) -> PolicyView:
    return _policy(store.retention_policy())


@router.put(
    "/retention",
    summary="Set the retention periods (all of them)",
    responses={
        409: {"description": "Another admin saved since `revision`."},
        422: {"description": "Not a valid policy."},
    },
)
def put_policy(body: PolicyBody, store: StoreDep, principal: PrincipalDep) -> PolicyView:
    try:
        return _policy(store.set_retention_policy(dict(body.periods), actor=principal.actor, revision=body.revision))
    except PolicyChanged as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RetentionRefused as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/retention/preview", summary="What a run now would remove, and what stays and why (counts)")
def preview(store: StoreDep) -> PreviewView:
    return _preview(store, store.retention_preview())


class ProposalBody(BaseModel):
    periods: dict[str, PeriodValue] = Field(description="Every setting, as a save would send them.")


@router.post(
    "/retention/preview",
    summary="What these periods would remove if saved (counts); nothing is saved",
    responses={422: {"description": "Not a valid policy."}},
)
def propose(body: ProposalBody, store: StoreDep) -> PreviewView:
    try:
        return _preview(store, store.retention_preview(dict(body.periods)))
    except RetentionRefused as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _preview(store: StoreDep, found: Preview) -> PreviewView:
    units = {unit.id: unit.name for unit in store.units(archived=True)}
    return PreviewView(
        at=found.at,
        policy=_policy(found.policy),
        groups=[
            GroupView(
                kind=group.kind,
                label=KIND_LABELS.get(group.kind, group.kind),
                unit_id=group.unit_id,
                unit_name=units.get(group.unit_id) if group.unit_id else None,
                due=group.due,
                protected=group.protected,
            )
            for group in found.groups
        ],
    )


@router.post(
    "/retention/run",
    summary="Run the sweep now",
    responses={409: {"description": "The policy changed since the preview: look at it again."}},
)
def run(body: RunBody, store: StoreDep, principal: PrincipalDep) -> RunView:
    try:
        record = store.run_retention(actor=principal.actor, trigger="api", revision=body.revision)
    except RetentionRefused as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    assert not isinstance(record, Preview)  # only a dry run returns a preview
    return _run(record, {user.id: user.name for user in store.users()})


@router.get("/retention/runs", summary="Past runs, newest first (counts only)")
def runs(store: StoreDep) -> list[RunView]:
    names = {user.id: user.name for user in store.users()}
    return [_run(one, names) for one in store.retention_runs()]
