"""Hiring templates: admins write them in YAML and publish numbered versions; staff pick one to start
a case. A case keeps the version it started with."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ...store import UnitRefused
from ...workflow.templates import STARTERS, TemplateDoc, TemplateProblem, parse_template, starter_source
from ..access import NarrowingDep, PrincipalDep
from ..deps import StoreDep

router = APIRouter(tags=["templates"])

#: Big enough for any real procedure, small enough that a pasted file cannot fill the store.
MAX_SOURCE = 100_000


class TemplateSource(BaseModel):
    source: str = Field(max_length=MAX_SOURCE, description="The template, in YAML.")


class NewTemplate(BaseModel):
    source: str = Field(max_length=MAX_SOURCE)
    name: str | None = Field(default=None, max_length=120, description="Defaults to the template's own name.")
    unit_id: str | None = Field(
        default=None,
        max_length=64,
        description="With units on, the unit whose cases may follow it; none (the default) for every unit. "
        "Fixed once made.",
    )


class Checked(BaseModel):
    ok: bool
    problems: list[str] = Field(default_factory=list)
    doc: TemplateDoc | None = None


class PublishedVersion(BaseModel):
    id: str
    number: int
    published_at: str


class TemplateSummary(BaseModel):
    id: str
    name: str
    unit_id: str = Field("", description="The unit whose cases may follow it; '' for every unit.")
    updated_at: str
    latest: int | None = Field(None, description="The newest published version's number; none if never published.")
    published_at: str | None = None
    versions: list[PublishedVersion] = Field(default_factory=list, description="Published versions, newest first.")


class TemplateVersionInfo(BaseModel):
    id: str
    number: int
    published_at: str
    published_by: str | None = None
    published_by_name: str | None = None
    source: str


class TemplateDetail(BaseModel):
    id: str
    name: str
    unit_id: str = ""
    draft: str
    created_at: str
    updated_at: str
    versions: list[TemplateVersionInfo]
    cases: int = Field(0, description="Cases that follow one of its versions, open or closed.")
    open_cases: int = Field(0, description="Of those, the ones still open.")


class TemplateDeleted(BaseModel):
    removed: bool = Field(
        description="True: deleted entirely, with its draft and versions. False: cases follow it, so its "
        "versions stay for them; it is gone from the list and no new case can follow it."
    )
    cases: int = Field(description="Cases that follow it and keep their version.")


class TemplateVersion(BaseModel):
    id: str
    template_id: str
    template_name: str
    unit_id: str = ""
    number: int
    published_at: str
    doc: TemplateDoc


class Starter(BaseModel):
    name: str
    title: str
    source: str


def _check(source: str) -> Checked:
    try:
        return Checked(ok=True, doc=parse_template(source))
    except TemplateProblem as exc:
        return Checked(ok=False, problems=exc.problems)


def _draft_name(source: str) -> str:
    """The name a draft goes by before it validates: its own `name:` if that much parses."""
    checked = _check(source)
    return checked.doc.name if checked.doc else "Untitled template"


@router.get("/templates", summary="Hiring templates, with their latest published version")
def list_templates(store: StoreDep, narrowing: NarrowingDep) -> list[TemplateSummary]:
    """With units on, the shared templates and your units' (all of them for install-wide staff)."""
    versions = store.published_versions()
    seen = narrowing.reach.seen
    return [
        TemplateSummary.model_validate({**one, "versions": versions.get(one["id"], [])})
        for one in store.templates()
        if not one["archived"] and (seen is None or one["unit_id"] in seen)
    ]


@router.get("/templates/starters", summary="Ready-made templates to start from")
def list_starters() -> list[Starter]:
    return [
        Starter(name=name, title=parse_template(source).name, source=source)
        for name in STARTERS
        if (source := starter_source(name))
    ]


@router.post("/templates/validate", summary="Check a template without saving it")
def validate_template(body: TemplateSource) -> Checked:
    return _check(body.source)


@router.post("/templates", status_code=201, summary="Make a template from YAML (saved as a draft)")
def create_template(body: NewTemplate, principal: PrincipalDep, store: StoreDep) -> TemplateDetail:
    if body.unit_id and not store.units_on():
        raise HTTPException(status_code=409, detail="Units are off on this install.")
    try:
        template_id = store.add_template(
            body.name or _draft_name(body.source), body.source, actor=principal.actor, unit_id=body.unit_id or ""
        )
    except UnitRefused as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return TemplateDetail.model_validate(store.template(template_id))


@router.get("/templates/{template_id}", summary="A template's draft and published versions")
def get_template(template_id: str, store: StoreDep) -> TemplateDetail:
    found = store.template(template_id)
    if found is None:
        raise HTTPException(status_code=404, detail="No such template.")
    return TemplateDetail.model_validate(found)


@router.put("/templates/{template_id}", summary="Save a template's draft (it need not validate yet)")
def save_template(template_id: str, body: TemplateSource, store: StoreDep) -> TemplateDetail:
    checked = _check(body.source)
    if not store.save_template_draft(template_id, body.source, checked.doc.name if checked.doc else None):
        raise HTTPException(status_code=404, detail="No such template.")
    return TemplateDetail.model_validate(store.template(template_id))


@router.post("/templates/{template_id}/publish", status_code=201, summary="Publish the given YAML as the next version")
def publish_template(
    template_id: str, body: TemplateSource, principal: PrincipalDep, store: StoreDep
) -> TemplateVersion:
    try:
        doc = parse_template(body.source)
    except TemplateProblem as exc:
        raise HTTPException(status_code=422, detail=exc.problems) from exc
    made = store.publish_template(template_id, body.source, doc, actor=principal.actor)
    if made is None:
        raise HTTPException(status_code=404, detail="No such template.")
    return _version(store, made["id"])


@router.delete("/templates/{template_id}", summary="Delete a template")
def delete_template(template_id: str, store: StoreDep) -> TemplateDeleted:
    """A template no case followed is deleted entirely. One that cases follow keeps its versions for
    them, since a case reads its stages and rules from its version for as long as it is kept: it
    leaves the list, new cases cannot follow it, and it can no longer be edited."""
    done = store.delete_template(template_id)
    if done is None:
        raise HTTPException(status_code=404, detail="No such template.")
    return TemplateDeleted.model_validate(done)


@router.get("/template-versions/{version_id}", summary="One published version of a template")
def get_template_version(
    version_id: str, store: StoreDep, principal: PrincipalDep, narrowing: NarrowingDep
) -> TemplateVersion:
    """A version of a template you may see (your units' or a shared one), or one a case you take part
    in follows. Any other answers as missing, as a version that does not exist does."""
    found = store.template_version(version_id)
    seen = narrowing.reach.seen
    if found is not None and seen is not None and found[0]["unit_id"] not in seen:
        user = principal.user
        if user is None or not store.takes_part_in_version(user.id, version_id):
            found = None
    if found is None:
        raise HTTPException(status_code=404, detail="No such template version.")
    info, doc = found
    return TemplateVersion(**info, doc=doc)


def _version(store: Any, version_id: str) -> TemplateVersion:
    found = store.template_version(version_id)
    if found is None:
        raise HTTPException(status_code=404, detail="No such template version.")
    info, doc = found
    return TemplateVersion(**info, doc=doc)
