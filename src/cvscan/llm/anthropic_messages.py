"""Anthropic's Messages API: Claude on api.anthropic.com, or on Microsoft Foundry (Azure).

Foundry is the same API behind a different base URL and credential, so it is this adapter with an
`anthropic.AnthropicFoundry` client rather than an adapter of its own. Reads PDFs natively, as
`document` blocks, and enforces output schemas through `messages.parse` -- except that Foundry does
not compile a schema as large as the CV's, so there it is skipped by default (see `core`).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

import anthropic
from pydantic import ValidationError

from .base import (
    Call,
    LLMBadReply,
    LLMError,
    LLMRateLimited,
    LLMRejected,
    LLMUnavailable,
    PdfPart,
    Prompt,
    Reply,
    schema_rejection,
    usage_of,
)

FIRST_PARTY_HINT = "Set ANTHROPIC_API_KEY, or run `ant auth login`."
FOUNDRY_HINT = "Set ANTHROPIC_FOUNDRY_API_KEY and CVSCAN_FOUNDRY_ENDPOINT."


@dataclass(slots=True)
class AnthropicAdapter:
    """The Messages API through the Anthropic SDK. `client` is an `anthropic.Anthropic` or a
    platform client such as `anthropic.AnthropicFoundry`; anything with the same `messages.parse`
    and `messages.create` will do, which is how the tests run it."""

    client: Any
    #: Whether to try enforcing schemas: yes on the first-party API, not by default on Foundry.
    schema_enforcement: Literal["try", "skip", "never"] = "try"
    credential_hint: str = FIRST_PARTY_HINT

    @property
    def endpoint(self) -> str:
        return f"{type(self.client).__name__}:{getattr(self.client, 'base_url', '')}"

    @property
    def reads_pdf(self) -> bool:
        return True

    def send(self, call: Call) -> Reply:
        system: list[dict[str, Any]] = [{"type": "text", "text": call.system}]
        extra: dict[str, Any] = {}
        if call.cache:
            # Static prefix, cached so a batch pays for it once.
            system[0]["cache_control"] = {"type": "ephemeral"}
        if call.effort is not None:
            extra["output_config"] = {"effort": call.effort}
        messages = [{"role": "user", "content": _content(call.prompt)}]
        try:
            if call.schema is not None:
                response = self.client.messages.parse(
                    model=call.model,
                    max_tokens=call.max_tokens,
                    system=system,
                    output_format=call.schema,
                    messages=messages,
                    **extra,
                )
            else:
                response = self.client.messages.create(
                    model=call.model, max_tokens=call.max_tokens, system=system, messages=messages, **extra
                )
        except anthropic.BadRequestError as exc:
            raise LLMRejected(exc.message, reason=schema_rejection(exc.message)) from exc
        except anthropic.AuthenticationError as exc:
            raise LLMUnavailable(
                f"no credentials accepted ({exc.message}). {self.credential_hint}", status_code=401, credentials=True
            ) from exc
        except anthropic.RateLimitError as exc:
            raise LLMRateLimited(exc.message, status_code=exc.status_code) from exc
        except anthropic.APIStatusError as exc:
            raise LLMError(exc.message, status_code=exc.status_code) from exc
        except anthropic.APIConnectionError as exc:
            raise LLMUnavailable(f"could not reach the API: {exc}") from exc
        except ValidationError as exc:
            # The SDK validates a parsed reply itself; a reply it cannot validate is a bad answer.
            raise LLMBadReply(f"reply did not match the schema: {exc}") from exc
        except TypeError as exc:
            # The SDK raises TypeError when it cannot resolve any credential. Unmapped, that
            # reaches the caller as "unexpected TypeError", which says nothing about the fix.
            if "auth" not in str(exc).lower() and "api_key" not in str(exc).lower():
                raise
            raise LLMUnavailable(f"no credentials available. {self.credential_hint} ({exc})", credentials=True) from exc
        return _reply(response)


def _content(prompt: Prompt) -> str | list[dict[str, Any]]:
    if isinstance(prompt, str):
        return prompt
    blocks: list[dict[str, Any]] = []
    for part in prompt:
        if isinstance(part, PdfPart):
            source = {"type": "base64", "media_type": part.media_type, "data": part.data}
            blocks.append({"type": "document", "source": source})
        else:
            blocks.append({"type": "text", "text": part.text})
    return blocks


def _reply(response: Any) -> Reply:
    text = "".join(block.text for block in getattr(response, "content", None) or [] if block.type == "text")
    stop = getattr(response, "stop_reason", None) or "end"
    refusal = getattr(getattr(response, "stop_details", None), "category", None) if stop == "refusal" else None
    counted = getattr(response, "usage", None)
    usage = usage_of(getattr(counted, "input_tokens", None), getattr(counted, "output_tokens", None))
    return Reply(text=text, stop=stop, refusal=refusal, parsed=getattr(response, "parsed_output", None), usage=usage)


def foundry_base_url(raw: str) -> str:
    """Normalize a Foundry endpoint to the `/anthropic/` root the SDK expects.

    The SDK appends `v1/messages` itself, but the URL a portal or another tool gives is often the
    full `.../anthropic/v1/messages`. Accepting either form avoids a 404 that reads only as
    "api_not_supported".
    """
    url = raw.strip().rstrip("/")
    for suffix in ("/v1/messages", "/messages", "/v1"):
        if url.endswith(suffix):
            url = url[: -len(suffix)]
            break
    if not url.endswith("/anthropic"):
        url += "/anthropic"
    return url + "/"
