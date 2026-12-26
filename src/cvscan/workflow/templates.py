"""A hiring procedure as data: a template is an ordered list of stages, each with its form and rules.

Admins write templates in YAML. Publishing one freezes it as a numbered version; a case keeps the
version it started with, so editing a template never changes a running case. Validation here is
the only gate: the store keeps the normalised JSON of whatever passed.

The rules a stage carries (reveal, AI visibility, chair access, earlier stages, decision) are
enforced from step 3 on, when evaluations exist; step 2 stores them and shows them to everyone
assigned, so nobody is surprised later about who reads their words when.
"""

from __future__ import annotations

import re
from enum import StrEnum
from importlib import resources
from typing import Annotated, Any, Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, ValidationInfo, model_validator

#: Ids of form fields: short, stable, used as keys in evaluations.
_ID = r"^[a-z][a-z0-9_]{0,39}$"


class Reveal(StrEnum):
    """When a stage's evaluators see each other's evaluations."""

    #: When every assigned evaluator has submitted.
    ALL_SUBMITTED = "all_submitted"
    #: When the coordinator closes the stage, once at least `quorum` have submitted.
    QUORUM_OR_CLOSE = "quorum_or_close"
    #: At the stage's deadline, with whatever is in.
    DEADLINE = "deadline"
    #: Never to evaluators: only the decider and observers read the evaluations.
    SEALED = "sealed"


class AIVisibility(StrEnum):
    """When an evaluator sees cvscan's own assessment of the candidate."""

    AFTER_REVEAL = "after_reveal"
    AFTER_SUBMISSION = "after_submission"
    ALWAYS = "always"
    NEVER = "never"


class ChairAccess(StrEnum):
    """What the chair reads before reveal."""

    #: Who is assigned, who submitted, when.
    STATUS_ONLY = "status_only"
    #: Submitted evaluations, once the chair has submitted their own (which then locks).
    AFTER_OWN_SUBMISSION = "after_own_submission"
    #: Each evaluation as it is submitted; such a chair cannot evaluate in the stage.
    AS_SUBMITTED = "as_submitted"


class EarlierStages(StrEnum):
    """What a stage's evaluators see of the stages before it."""

    NOTHING = "nothing"
    DECISION_ONLY = "decision_only"
    FULL = "full"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ScaleField(_Strict):
    type: Literal["scale"]
    id: Annotated[str, Field(pattern=_ID)]
    label: Annotated[str, Field(min_length=1, max_length=120)]
    help: Annotated[str | None, Field(max_length=500)] = None
    required: bool = True
    #: Points 1..scale.
    scale: Annotated[int, Field(ge=2, le=10)]
    #: Words for some of the points, e.g. {1: weak, 5: outstanding}.
    anchors: dict[int, Annotated[str, Field(min_length=1, max_length=60)]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _anchors_on_the_scale(self) -> Self:
        if bad := [point for point in self.anchors if not 1 <= point <= self.scale]:
            raise ValueError(f"anchors {bad} are not points of a 1-{self.scale} scale")
        return self


class ChoiceField(_Strict):
    type: Literal["choice"]
    id: Annotated[str, Field(pattern=_ID)]
    label: Annotated[str, Field(min_length=1, max_length=120)]
    help: Annotated[str | None, Field(max_length=500)] = None
    required: bool = True
    options: Annotated[list[Annotated[str, Field(min_length=1, max_length=60)]], Field(min_length=2, max_length=12)]

    @model_validator(mode="after")
    def _distinct(self) -> Self:
        if len(set(self.options)) != len(self.options):
            raise ValueError("options must differ")
        return self


class PassFailField(_Strict):
    type: Literal["pass_fail"]
    id: Annotated[str, Field(pattern=_ID)]
    label: Annotated[str, Field(min_length=1, max_length=120)]
    help: Annotated[str | None, Field(max_length=500)] = None
    required: bool = True


class TextField(_Strict):
    type: Literal["text"]
    id: Annotated[str, Field(pattern=_ID)]
    label: Annotated[str, Field(min_length=1, max_length=120)]
    help: Annotated[str | None, Field(max_length=500)] = None
    required: bool = False


FormField = Annotated[ScaleField | ChoiceField | PassFailField | TextField, Field(discriminator="type")]


class Decision(_Strict):
    """How a stage's outcome is reached. The system never decides: a person records it."""

    #: `single`: one person decides (`decider`). `vote`: recommendations are counted for the
    #: decider, who records the outcome. `consensus`: the panel discusses, and the decider records it.
    rule: Literal["single", "vote", "consensus"] = "single"
    #: Who records the outcome: the stage's chair or the case's coordinator.
    decider: Literal["chair", "coordinator"] = "chair"
    #: For `vote`: how many matching recommendations carry it. Omitted: a simple majority.
    at_least: Annotated[int | None, Field(ge=1, le=50)] = None
    #: The outcomes the decider picks from.
    outcomes: Annotated[list[Annotated[str, Field(min_length=1, max_length=40)]], Field(min_length=2, max_length=8)] = (
        Field(default_factory=lambda: ["advance", "reject", "hold"])
    )

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.at_least is not None and self.rule != "vote":
            raise ValueError("at_least applies only to rule: vote")
        if len(set(self.outcomes)) != len(self.outcomes):
            raise ValueError("outcomes must differ")
        return self


class Stage(_Strict):
    name: Annotated[str, Field(min_length=1, max_length=80)]
    description: Annotated[str | None, Field(max_length=1000)] = None
    form: Annotated[list[FormField], Field(min_length=1, max_length=40)]
    #: The overall recommendation each evaluator gives, from these.
    recommendation: Annotated[
        list[Annotated[str, Field(min_length=1, max_length=40)]], Field(min_length=2, max_length=8)
    ] = Field(default_factory=lambda: ["strong yes", "yes", "no", "strong no"])
    reveal: Reveal = Reveal.ALL_SUBMITTED
    ai_visibility: AIVisibility = AIVisibility.AFTER_REVEAL
    chair_access: ChairAccess = ChairAccess.STATUS_ONLY
    earlier_stages: EarlierStages = EarlierStages.DECISION_ONLY
    decision: Decision = Field(default_factory=Decision)
    #: For `quorum_or_close`: how many submissions allow the stage to be closed.
    quorum: Annotated[int | None, Field(ge=1, le=50)] = None

    @model_validator(mode="after")
    def _consistent(self, info: ValidationInfo) -> Self:
        ids = [field.id for field in self.form]
        if duplicated := sorted({one for one in ids if ids.count(one) > 1}):
            raise ValueError(f"form field ids must differ within a stage: {', '.join(duplicated)}")
        if len(set(self.recommendation)) != len(self.recommendation):
            raise ValueError("recommendation options must differ")
        if self.reveal is Reveal.QUORUM_OR_CLOSE and self.quorum is None:
            raise ValueError("reveal: quorum_or_close needs a quorum")
        if self.quorum is not None and self.reveal is not Reveal.QUORUM_OR_CLOSE:
            raise ValueError("quorum applies only to reveal: quorum_or_close")
        if info.context and info.context.get("frozen"):
            # A published version is read back as it was published: a rule added since applies to
            # new publications, never to cases already following that version.
            return self
        if self.decision.rule == "consensus" and self.reveal is Reveal.SEALED:
            # Evaluators who never see each other's evaluations cannot reach a consensus on them.
            raise ValueError("decision rule consensus needs evaluators to see each other: not reveal: sealed")
        if self.chair_access is ChairAccess.AFTER_OWN_SUBMISSION and self.reveal is Reveal.SEALED:
            # A chair who evaluates would then read the other evaluators, whom `sealed` promises
            # that no fellow evaluator ever reads them.
            raise ValueError(
                "chair_access after_own_submission makes the chair read fellow evaluators: not with reveal: sealed"
            )
        return self


#: Validation context for reading back an already-published document:
#: `TemplateDoc.model_validate_json(doc, context=FROZEN)`. Shape rules still apply; publication
#: rules added since do not.
FROZEN = {"frozen": True}


class TemplateDoc(_Strict):
    """A whole procedure, as an admin writes it."""

    name: Annotated[str, Field(min_length=1, max_length=120)]
    description: Annotated[str | None, Field(max_length=2000)] = None
    stages: Annotated[list[Stage], Field(min_length=1, max_length=20)]
    #: How a case can end, besides being withdrawn.
    outcomes: Annotated[
        list[Annotated[str, Field(min_length=1, max_length=40)]], Field(min_length=1, max_length=10)
    ] = Field(default_factory=lambda: ["hired", "not hired"])

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        names = [stage.name for stage in self.stages]
        if duplicated := sorted({one for one in names if names.count(one) > 1}):
            raise ValueError(f"stage names must differ: {', '.join(duplicated)}")
        if "withdrawn" in self.outcomes:
            raise ValueError("'withdrawn' is always available; leave it out of outcomes")
        return self


class TemplateProblem(ValueError):
    """A template that does not parse or validate, with every problem in plain words."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems


def _where(loc: tuple[int | str, ...], doc: object) -> str:
    """Pydantic's `('stages', 1, 'form', 0, 'scale', 'scale')` as the author would say it:
    `stage 2 ("Interview"), field 1 ("research"), scale`."""
    parts: list[str] = []
    node = doc
    previous: str | None = None
    for key in loc:
        if isinstance(key, int) and isinstance(node, dict):
            parts.append(str(key))  # a map keyed by numbers, such as a scale's anchors
            node = node.get(key)
        elif isinstance(key, int):
            item = node[key] if isinstance(node, list) and 0 <= key < len(node) else None
            label = (item.get("name") or item.get("id")) if isinstance(item, dict) else None
            kind = {"stages": "stage", "form": "field"}.get(previous or "", "item")
            text = f"{kind} {key + 1}" + (f' ("{label}")' if label else "")
            # "stages" then "stage 2" reads twice; keep only the second.
            if parts and parts[-1] == previous:
                parts[-1] = text
            else:
                parts.append(text)
            node = item
        elif isinstance(node, dict) and node.get("type") == key and key in {"scale", "choice", "pass_fail", "text"}:
            continue  # the union member pydantic chose, named by the field's own type
        else:
            parts.append(str(key))
            node = node.get(key) if isinstance(node, dict) else None
        previous = str(key)
    return ", ".join(parts) or "the template"


class _Loader(yaml.SafeLoader):
    """Safe YAML, where only `true` and `false` are booleans (as in YAML 1.2).

    PyYAML follows YAML 1.1, which also reads yes, no, on and off as booleans -- so an anchor
    `{2: no}` or a recommendation `[yes, no]` would silently stop being words.

    A key given twice in one mapping is an error, as YAML says it is: PyYAML would keep the last
    and drop the first without a word, so `chair_access` written twice in a stage would quietly
    follow whichever came second.
    """

    def construct_mapping(self, node: yaml.Node, deep: bool = False) -> dict[Any, Any]:
        if isinstance(node, yaml.MappingNode):
            seen: set[Any] = set()
            for key_node, _ in node.value:
                key = self.construct_object(key_node, deep=True)
                if key in seen:
                    raise yaml.constructor.ConstructorError(None, None, f"{key!r} is given twice", key_node.start_mark)
                seen.add(key)
        return super().construct_mapping(node, deep=deep)


_Loader.yaml_implicit_resolvers = {
    first: [(tag, regexp) for tag, regexp in resolvers if tag != "tag:yaml.org,2002:bool"]
    for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
_Loader.add_implicit_resolver(
    "tag:yaml.org,2002:bool", re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$"), list("tTfF")
)


def parse_template(source: str) -> TemplateDoc:
    """Parse and validate a template written in YAML. `TemplateProblem` lists every problem."""
    try:
        raw = yaml.load(source, Loader=_Loader)  # a SafeLoader subclass: safe
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f" at line {mark.line + 1}, column {mark.column + 1}" if mark else ""
        raise TemplateProblem([f"Not valid YAML{where}: {getattr(exc, 'problem', None) or exc}"]) from exc
    if not isinstance(raw, dict):
        raise TemplateProblem(["A template is a mapping with at least `name` and `stages`."])
    try:
        return TemplateDoc.model_validate(raw)
    except ValidationError as exc:
        problems = []
        for error in exc.errors():
            message = error["msg"].removeprefix("Value error, ")
            problems.append(f"{_where(tuple(error['loc']), raw)}: {message}")
        raise TemplateProblem(problems) from exc


#: Ready-made templates an admin can start from, by file stem.
STARTERS = ("faculty-search", "engineering-loop", "fellowship-panel")


def starter_source(name: str) -> str:
    """The YAML of a bundled starter template."""
    if name not in STARTERS:
        raise KeyError(name)
    return resources.files("cvscan").joinpath(f"data/templates/{name}.yaml").read_text(encoding="utf-8")
