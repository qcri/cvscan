"""The shapes every provider adapter speaks: one request, one reply, one family of errors.

An adapter turns a `Call` into its provider's wire format and the answer back into a `Reply`, and
maps its provider's failures onto the errors below. Nothing above this package imports a provider
SDK: what a request sends, how a schema is enforced and how a failure is reported are the
adapter's business, and the rest of cvscan reads only these types.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

from pydantic import BaseModel

# ----------------------------------------------------------------------------------------- errors


class LLMError(RuntimeError):
    """A model call failed. `status_code` is the HTTP status when there was one."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class LLMUnavailable(LLMError):
    """No model could be asked: missing or refused credentials, or the endpoint is unreachable.

    `credentials` tells the two apart, so a caller can say "set a key" rather than "try again".
    """

    def __init__(self, message: str, *, status_code: int | None = None, credentials: bool = False) -> None:
        super().__init__(message, status_code=status_code)
        self.credentials = credentials


#: What a rejection was about, when the adapter recognised it:
#: - `schema-unsupported`: this endpoint will not enforce an output schema (too large, or not at
#:   all). A fact about the endpoint, so it is remembered.
#: - `schema-invalid`: the schema was refused as malformed. Worked around for one call, never
#:   remembered, because the cause is a bug in this repo.
#: A refused optional feature is recognised from the message itself (see `OPTIONAL_FEATURES`).
Rejection = Literal["schema-unsupported", "schema-invalid"]


class LLMRejected(LLMError):
    """The provider refused the request as malformed (a 400): a parameter, a feature or the schema."""

    def __init__(self, message: str, *, status_code: int | None = 400, reason: Rejection | None = None) -> None:
        super().__init__(message, status_code=status_code)
        self.reason = reason


class LLMRateLimited(LLMError):
    """The provider asked us to slow down (a 429)."""


class LLMRefused(LLMError):
    """The model declined to answer. `detail` is the provider's category, when it gave one."""

    def __init__(self, message: str, *, detail: str | None = None) -> None:
        super().__init__(message)
        self.detail = detail


class LLMTruncated(LLMError):
    """The reply reached its token budget before it was finished."""


class LLMBadReply(LLMError):
    """The reply came back but held no answer in the asked-for schema."""


# --------------------------------------------------------------------------------------- requests

#: Request features a provider may refuse one by one, mapped to the phrases a rejection uses to name
#: them. Tracked one by one so a deployment that refuses caching keeps `effort`, and vice versa.
OPTIONAL_FEATURES: dict[str, tuple[str, ...]] = {
    "cache_control": ("cache_control", "prompt caching"),
    "effort": ("effort", "output_config"),
}


@dataclass(frozen=True, slots=True)
class TextPart:
    """Text in a prompt."""

    text: str


@dataclass(frozen=True, slots=True)
class PdfPart:
    """A whole PDF, base64-encoded, for a provider that reads PDFs natively (`Adapter.reads_pdf`)."""

    data: str
    media_type: str = "application/pdf"


Part = TextPart | PdfPart
#: A prompt is plain text, or a list of parts. The two are sent differently by some providers (the
#: Messages API keeps a string a string), so the caller's choice is carried through as made.
Prompt = str | Sequence[Part]


@dataclass(frozen=True, slots=True)
class Call:
    """One request to a model, in no provider's format."""

    model: str
    system: str
    prompt: Prompt
    max_tokens: int
    #: Reasoning effort; None sends none.
    effort: str | None = None
    #: Mark the system prompt as a cacheable prefix, where the provider supports that.
    cache: bool = False
    #: When set, ask the provider to enforce this output schema server-side.
    schema: type[BaseModel] | None = None


Stop = Literal["end", "max_tokens", "refusal"] | str


@dataclass(frozen=True, slots=True)
class Reply:
    """What came back.

    `stop` is `end`, `max_tokens` or `refusal` for the three cases callers act on, and otherwise the
    provider's own word, which is only ever reported. `parsed` is set when the provider enforced a
    schema and returned a validated instance of it.
    """

    text: str
    stop: Stop = "end"
    refusal: str | None = None
    parsed: BaseModel | None = None
    #: Tokens the provider reported for this request, as (input, output); None when it reported none.
    usage: tuple[int, int] | None = None


def usage_of(input_tokens: object, output_tokens: object) -> tuple[int, int] | None:
    """A provider's token counts as `Reply.usage`, or None unless both are whole numbers."""
    if isinstance(input_tokens, int) and isinstance(output_tokens, int):
        return (input_tokens, output_tokens)
    return None


class Adapter(Protocol):
    """One provider's wire format. See `cvscan.llm` for the bundled ones and how to add another."""

    @property
    def endpoint(self) -> str:
        """Identifies the endpoint, for remembering what it was seen to support."""

    @property
    def reads_pdf(self) -> bool:
        """Whether a `PdfPart` can be sent. When False, callers send the text layer instead."""

    @property
    def schema_enforcement(self) -> Literal["try", "skip", "never"]:
        """Whether to ask for server-side schema enforcement: `try` it (and fall back if refused),
        `skip` it by default (an operator can force a try with CVSCAN_SERVER_SIDE_SCHEMA=true), or
        `never` (the adapter cannot)."""

    @property
    def credential_hint(self) -> str:
        """The sentence that tells an operator which setting supplies this provider's credential."""

    def send(self, call: Call) -> Reply:
        """Send one request. Raises only `LLMError` subclasses for a provider failure."""


#: Phrases meaning the deployment cannot compile a schema this large. That is a fact about the
#: endpoint, so it is remembered. Microsoft Foundry produces both "Schema is too complex." and
#: "Grammar compilation timed out." for the CV schema, depending on how far it gets.
#: "compiled grammar is too large" is the first-party API's wording (seen 2026-11-18, on the sourced
#: profile's schema -- a whole `ExtractedCV` nested beside its sources).
SCHEMA_TOO_COMPLEX = (
    "schema is too complex",
    "schema too complex",
    "grammar compilation",
    "compiled grammar is too large",
)
#: Phrases meaning the schema was rejected as malformed. Worked around the same way -- prompt
#: mode validates the same model here -- but never remembered, and logged as an error, because
#: the cause is a bug in this repo rather than a limit of the deployment.
SCHEMA_INVALID = ("invalid schema", "unsupported schema")


def schema_rejection(message: str) -> Rejection | None:
    """What a 400 from a provider says about the output schema, if anything."""
    if matches(message, SCHEMA_TOO_COMPLEX):
        return "schema-unsupported"
    if matches(message, SCHEMA_INVALID):
        return "schema-invalid"
    return None


def joined(prompt: Prompt) -> str:
    """A prompt as one string, for a provider that takes text only. PDFs are not text, so refused."""
    if isinstance(prompt, str):
        return prompt
    texts: list[str] = []
    for part in prompt:
        if isinstance(part, PdfPart):
            raise LLMRejected("this provider does not read PDFs; send the text layer instead", status_code=None)
        texts.append(part.text)
    return "\n\n".join(texts)


def matches(message: str, phrases: Sequence[str]) -> bool:
    """Whether a provider's error message contains any of `phrases`, ignoring case."""
    lowered = (message or "").lower()
    return any(phrase in lowered for phrase in phrases)
