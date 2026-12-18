"""`LLM`: one model on one endpoint, asked for text or for an answer in a schema.

The adapters know wire formats; this knows what to do when a request is refused. A provider may
refuse an optional feature (prompt caching, the effort parameter) or refuse to enforce an output
schema. Each refusal is a fact about the endpoint, so it is learned once per endpoint and model and
remembered for the process (`Capabilities`), and the request is sent again without what was refused.
A schema the endpoint will not enforce is stated in the prompt instead, and the reply validated here.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import lru_cache

from pydantic import BaseModel, ValidationError

from .base import (
    OPTIONAL_FEATURES,
    Adapter,
    Call,
    LLMBadReply,
    LLMRefused,
    LLMRejected,
    LLMTruncated,
    Prompt,
    Reply,
    TextPart,
    matches,
)

logger = logging.getLogger(__name__)

#: Attempts per call: the first, one per optional feature given up, and one for the schema.
MAX_ATTEMPTS = len(OPTIONAL_FEATURES) + 2
DEFAULT_MAX_TOKENS = 16000
#: Appended when the provider will not enforce the schema, so it has to be stated in the prompt.
SCHEMA_INSTRUCTION = (
    "Return only a JSON object matching this JSON Schema, with no prose, no code fence and no "
    "trailing commentary. Use null for anything the CV does not state.\n\n{schema}"
)
#: Overrides whether schema enforcement is tried at all: true tries it on an endpoint whose adapter
#: skips it by default, false never tries it. An adapter that cannot enforce a schema ignores it.
SERVER_SIDE_SCHEMA_ENV = "CVSCAN_SERVER_SIDE_SCHEMA"


@dataclass(slots=True)
class Capabilities:
    """What one endpoint and model have been observed to support.

    Held per endpoint and model rather than per caller because it is a fact about the deployment:
    the API builds an extractor per request, and without this every request would re-pay the
    rejection -- on Foundry a schema rejection costs about two minutes before the 400 lands.
    """

    #: Whether to ask this endpoint to enforce schemas at all.
    server_side_schema: bool = True
    #: Schemas this endpoint refused to enforce, by qualified name. Learned per schema: an endpoint
    #: that cannot compile the whole CV schema may still compile a three-field judgement.
    refused_schemas: set[str] = field(default_factory=set)
    #: Optional features this endpoint refused, named as in `OPTIONAL_FEATURES`.
    refused_features: set[str] = field(default_factory=set)
    #: Set once one request to this endpoint has come back, successfully or not.
    proven: bool = False
    #: Schemas a request has come back for. A schema is probed one request at a time until then,
    #: like the endpoint itself: a rejection learned per schema must be paid once per schema.
    proven_schemas: set[str] = field(default_factory=set)
    #: Held by the very first request, so a batch does not rediscover one rejection in every
    #: worker. Never taken again once `proven`.
    probe_lock: threading.Lock = field(default_factory=threading.Lock)

    @property
    def optional_features(self) -> frozenset[str]:
        """The optional features still worth sending to this endpoint."""
        return frozenset(OPTIONAL_FEATURES) - self.refused_features

    def enforces(self, schema: type[BaseModel]) -> bool:
        """Whether to ask this endpoint to enforce `schema`."""
        return self.server_side_schema and _schema_key(schema) not in self.refused_schemas


_CAPABILITIES: dict[str, Capabilities] = {}
_REGISTRY_LOCK = threading.Lock()


def capabilities_for(adapter: Adapter, model: str) -> Capabilities:
    """The shared capability record for one endpoint and model.

    Keyed by model as well as endpoint: two deployments on one resource can differ, and the one
    that does enforce schemas should not lose that because a sibling deployment does not.
    """
    key = f"{adapter.endpoint}:{model}"
    with _REGISTRY_LOCK:
        # Get-or-create under one lock. Two threads that both miss would otherwise learn their
        # rejections into separate objects, and only one of the two would be kept.
        found = _CAPABILITIES.get(key)
        if found is None:
            found = _CAPABILITIES[key] = Capabilities(server_side_schema=_expect_server_side_schema(adapter))
        return found


def reset_capabilities() -> None:
    """Forget what was learned about every endpoint. For tests, and after a config change."""
    with _REGISTRY_LOCK:
        _CAPABILITIES.clear()


def _expect_server_side_schema(adapter: Adapter) -> bool:
    """Whether to try server-side schema enforcement on this endpoint at all.

    The adapter's default, unless `CVSCAN_SERVER_SIDE_SCHEMA` overrides it. Foundry's default is to
    skip it: Foundry rejects the CV schema, and discovering that costs about two minutes of grammar
    compilation before the 400 arrives.
    """
    if adapter.schema_enforcement == "never":
        return False
    override = os.environ.get(SERVER_SIDE_SCHEMA_ENV, "").strip().lower()
    if override in {"1", "true", "yes"}:
        return True
    if override in {"0", "false", "no"}:
        return False
    return adapter.schema_enforcement == "try"


@contextmanager
def _serialized_until_proven(caps: Capabilities, schema: str | None = None) -> Iterator[None]:
    """Let the first request to an endpoint finish before any other starts.

    A batch shares one endpoint, so without this every worker sends the same doomed request
    before the first rejection lands -- on Foundry that is a two-minute grammar compilation
    each. The cost is one request's latency at the head of the first batch; the saving is
    minutes per worker whenever a downgrade turns out to be needed. Only the first request that
    actually comes back is ever serialized: a first attempt that dies on a connection error,
    a 429 or bad credentials has learned nothing, so the next one probes under the lock too
    rather than letting a batch stampede into a rejection none of them has seen.
    """

    def known() -> bool:
        return caps.proven and (schema is None or schema in caps.proven_schemas)

    if known():
        yield
        return
    caps.probe_lock.acquire()
    if known():  # another thread went first while we waited; no reason to hold the lock
        caps.probe_lock.release()
        yield
        return
    try:
        # After the body, not in `finally`: reaching here means a reply came back, which is
        # what makes the endpoint's capabilities known.
        yield
        caps.proven = True
        if schema is not None:
            caps.proven_schemas.add(schema)
    finally:
        caps.probe_lock.release()


#: Finds the candidate answers in a reply's text, best first. See `objects_in`.
Candidates = Callable[[str], Iterable[object]]


@dataclass(slots=True)
class LLM:
    """One model on one endpoint, whatever the provider.

    `text` returns what the model wrote. `structured` returns an instance of a pydantic model:
    enforced by the provider where it can, else stated in the prompt and validated here.
    Both raise only `LLMError` subclasses.
    """

    adapter: Adapter
    model: str
    capabilities: Capabilities = None  # type: ignore[assignment]  # filled in by __post_init__

    def __post_init__(self) -> None:
        if self.capabilities is None:
            self.capabilities = capabilities_for(self.adapter, self.model)

    @property
    def reads_pdf(self) -> bool:
        """Whether a prompt may carry a whole PDF. When not, send its text layer."""
        return self.adapter.reads_pdf

    def text(
        self,
        *,
        system: str,
        prompt: Prompt,
        max_tokens: int = DEFAULT_MAX_TOKENS,
        effort: str | None = None,
        cache: bool = False,
    ) -> str:
        """What the model wrote, whatever its stop reason: a caller of free text decides what to keep."""
        reply, _ = self._exchange(system=system, prompt=prompt, max_tokens=max_tokens, effort=effort, cache=cache)
        return reply.text

    def structured[Model: BaseModel](
        self,
        schema: type[Model],
        *,
        system: str,
        prompt: Prompt,
        max_tokens: int = DEFAULT_MAX_TOKENS,
        effort: str | None = None,
        cache: bool = False,
        candidates: Candidates | None = None,
    ) -> Model:
        """An instance of `schema`.

        `candidates` finds the objects in an unconstrained reply that might be the answer, best
        first; the first that validates is returned. The default tries every JSON object in the
        reply, largest first. Raises `LLMRefused`, `LLMTruncated` or `LLMBadReply` for a reply that
        holds no answer, as well as the request errors.
        """
        reply, enforced = self._exchange(
            system=system, prompt=prompt, max_tokens=max_tokens, effort=effort, cache=cache, schema=schema
        )
        if reply.stop == "refusal":
            raise LLMRefused(f"model declined to answer ({reply.refusal})", detail=reply.refusal)
        if reply.stop == "max_tokens":
            raise LLMTruncated(f"the reply reached the {max_tokens}-token budget before it was finished")
        if enforced and isinstance(reply.parsed, schema):
            return reply.parsed
        if enforced and not reply.text.strip():
            raise LLMBadReply(f"model returned no parseable output ({reply.stop})")
        return validated(schema, reply, candidates or (lambda text: naming_first(schema, objects_in(text))))

    def _exchange(
        self,
        *,
        system: str,
        prompt: Prompt,
        max_tokens: int,
        effort: str | None,
        cache: bool,
        schema: type[BaseModel] | None = None,
    ) -> tuple[Reply, bool]:
        """Send the request, giving up one refused capability per rejection.

        Returns the reply and whether the provider enforced the schema for *this* request. Both
        matter because one `LLM` is shared across worker threads: the shared capabilities can move
        under us, so what this attempt actually sent travels back with the reply.
        """
        wanted = {name for name, on in (("cache_control", cache), ("effort", effort is not None)) if on}
        with _serialized_until_proven(self.capabilities, _schema_key(schema) if schema else None):
            features = self.capabilities.optional_features & wanted
            enforce = schema is not None and self.capabilities.enforces(schema)
            for _ in range(MAX_ATTEMPTS):
                call = Call(
                    model=self.model,
                    system=system,
                    prompt=prompt if schema is None or enforce else stated(prompt, schema),
                    max_tokens=max_tokens,
                    effort=effort if "effort" in features else None,
                    cache="cache_control" in features,
                    schema=schema if enforce else None,
                )
                try:
                    return self.adapter.send(call), enforce
                except LLMRejected as exc:
                    features, enforce = self._downgrade(exc, features=features, enforce=enforce, schema=schema)
        raise LLMRejected("request rejected after exhausting fallbacks")

    def _downgrade(
        self, exc: LLMRejected, *, features: frozenset[str], enforce: bool, schema: type[BaseModel] | None
    ) -> tuple[frozenset[str], bool]:
        """What to try next after a rejection -- or re-raise, if it is not about a capability.

        Endpoint limits go onto the shared `Capabilities` so the rest of the process skips them. A
        malformed-schema rejection is worked around for this call only: it points at a bug here, and
        remembering it would hide that bug behind results that still validate.
        """
        name = type(self.adapter).__name__
        refused = frozenset(feature for feature in features if matches(exc.message, OPTIONAL_FEATURES[feature]))
        if refused:
            logger.warning("%s rejected %s; continuing without: %s", name, ", ".join(sorted(refused)), exc.message)
            self.capabilities.refused_features |= set(refused)
            return features - refused, enforce
        if enforce and schema is not None and exc.reason == "schema-unsupported":
            # The deployment will not enforce the schema, so state it in the prompt and validate
            # the reply here. Same model, same fields, more parsing.
            logger.warning(
                "%s will not enforce %s (%s); stating it in the prompt and validating the reply here",
                name,
                schema.__name__,
                exc.message,
            )
            self.capabilities.refused_schemas.add(_schema_key(schema))
            return features, False
        if enforce and exc.reason == "schema-invalid":
            logger.error(
                "%s rejected the output schema as malformed (%s); validating this reply here "
                "instead, but the schema itself needs fixing",
                name,
                exc.message,
            )
            return features, False
        raise exc


def stated(prompt: Prompt, schema: type[BaseModel]) -> Prompt:
    """`prompt` with the schema written into it, in the same form the prompt came in."""
    instruction = SCHEMA_INSTRUCTION.format(schema=schema_text(schema))
    if isinstance(prompt, str):
        return f"{prompt}\n\n{instruction}"
    return [*prompt, TextPart(instruction)]


@lru_cache(maxsize=64)
def schema_text(schema: type[BaseModel]) -> str:
    return json.dumps(schema.model_json_schema(), indent=2)


def _schema_key(schema: type[BaseModel]) -> str:
    return f"{schema.__module__}.{schema.__qualname__}"


def validated[Model: BaseModel](schema: type[Model], reply: Reply, candidates: Candidates) -> Model:
    """The first candidate in an unconstrained reply that validates as `schema`."""
    failure: ValidationError | None = None
    for payload in candidates(reply.text):
        try:
            return schema.model_validate(payload)
        except ValidationError as exc:
            failure = failure or exc
    if failure is not None:
        raise LLMBadReply(f"reply did not match the schema: {failure}")
    raise LLMBadReply(f"no JSON object naming any field of {schema.__name__} in the reply ({reply.stop})")


def naming_first(schema: type[BaseModel], payloads: Iterable[dict]) -> list[dict]:
    """The objects in `payloads` that name a field of `schema`, in their order; all of them when
    none does.

    A schema whose fields all have defaults validates any object, so order alone decides the
    answer. An object naming none of the fields -- an example the model echoed, a `{"result": ...}`
    envelope, an item of the answer's own list -- would validate as an empty answer ahead of the
    object that holds the answer. Among the objects that do name a field, the given order (the
    outermost first, from `objects_in`) still decides, so an item that repeats its wrapper's field
    names does not displace the wrapper. And when an object naming a field fails validation, an
    unrelated one is not tried after it: a malformed answer is an error, not an empty answer.
    Field names only: no schema read this way uses aliases.
    """
    listed = list(payloads)
    names = set(schema.model_fields)
    return [payload for payload in listed if names & payload.keys()] or listed


def objects_in(text: str) -> list[dict]:
    """Every JSON object in a reply, largest first: the answer is the biggest one that validates.

    Largest by the text it spans, not by how many keys it has. An answer wrapping a list --
    `{"questions": [{...}, {...}]}` -- has one key and items with three; ranked by keys, an item
    would come first, and since the wrapper's list has a default it validates as an empty answer.
    An object always spans more text than anything nested in it, so the outermost is tried first.
    """
    found: list[tuple[int, dict]] = []
    for start, character in enumerate(text):
        if character != "{":
            continue
        for end in range(len(text), start, -1):
            try:
                payload = json.loads(text[start:end])
            except json.JSONDecodeError:
                continue
            if isinstance(payload, dict):
                found.append((end - start, payload))
            break
    return [payload for _, payload in sorted(found, key=lambda pair: pair[0], reverse=True)]
