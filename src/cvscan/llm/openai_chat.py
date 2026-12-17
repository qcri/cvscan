"""Any OpenAI-compatible Chat Completions endpoint (`CVSCAN_PROVIDER=openai`).

OpenAI itself, Azure OpenAI's `/openai/v1` route, and everything that copies its API: Ollama, vLLM,
LM Studio, llama.cpp's server, OpenRouter, a LiteLLM proxy, and Gemini, Mistral, DeepSeek or Groq
through their compatible endpoints. Spoken over plain HTTP, so no SDK is needed.

How much of the API an endpoint really implements varies, so nothing optional is assumed:

- **Schemas.** `response_format` with a `json_schema` is asked for first. An endpoint that refuses
  it is remembered as one that does not enforce schemas, and from then on the schema is stated in
  the prompt and the reply validated here (`core`). A reply that comes back under `json_schema` but
  does not validate is still searched for an object that does.
- **The token cap.** Sent as `max_completion_tokens`, which current OpenAI models require; an endpoint
  that rejects the name gets `max_tokens` instead, remembered per endpoint.
- **Reasoning effort.** Sent as `reasoning_effort`; an endpoint that rejects it is remembered as one
  that does not take it (`core`'s optional features).
- **PDFs.** Not sent. Chat Completions has no PDF input most of these endpoints share, so a CV goes
  as its text layer, which cvscan extracts anyway; a scanned CV with no text layer cannot be read
  through this adapter.
- **No key** is needed for a local server: the `Authorization` header is sent only when one is set.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any, Literal

import httpx
from pydantic import ValidationError

from .base import (
    SCHEMA_INVALID,
    SCHEMA_TOO_COMPLEX,
    Call,
    LLMBadReply,
    LLMRejected,
    Rejection,
    Reply,
    joined,
    matches,
    usage_of,
)
from .http import status_error, unreachable

#: A long CV read with reasoning on a slow local model takes minutes.
TIMEOUT_SECONDS = 600.0
DEFAULT_BASE_URL = "https://api.openai.com/v1"
CREDENTIAL_HINT = "Set CVSCAN_LLM_API_KEY (or OPENAI_API_KEY) to a key your endpoint accepts."
#: Rejections meaning the endpoint will not take an enforced schema at all, or not this one.
NO_SCHEMA = (
    *SCHEMA_TOO_COMPLEX,
    "response_format",
    "json_schema",
    "structured output",
    "guided_json",
    "guided decoding",
)
TOKEN_FIELDS = ("max_completion_tokens", "max_tokens")

#: The token-cap field each endpoint was found to accept, keyed by base URL and model.
_TOKEN_FIELD: dict[str, str] = {}
_TOKEN_FIELD_LOCK = threading.Lock()


def schema_rejection(message: str) -> Rejection | None:
    """What a 400 from a Chat Completions endpoint says about the output schema, if anything."""
    # Too complex first (a known limit, remembered), then malformed ("Invalid schema for
    # response_format ..." is a bug here, never remembered), then format support missing altogether.
    if matches(message, SCHEMA_TOO_COMPLEX):
        return "schema-unsupported"
    if matches(message, SCHEMA_INVALID):
        return "schema-invalid"
    if matches(message, NO_SCHEMA):
        return "schema-unsupported"
    return None


@dataclass(slots=True)
class OpenAIChatAdapter:
    """Chat Completions at `base_url` (the root that `/chat/completions` hangs off)."""

    base_url: str = DEFAULT_BASE_URL
    api_key: str | None = None
    timeout: float = TIMEOUT_SECONDS
    credential_hint: str = CREDENTIAL_HINT

    def __post_init__(self) -> None:
        self.base_url = self.base_url.strip().rstrip("/").removesuffix("/chat/completions")

    @property
    def endpoint(self) -> str:
        return f"openai-chat:{self.base_url}"

    @property
    def reads_pdf(self) -> bool:
        return False

    @property
    def schema_enforcement(self) -> Literal["try", "skip", "never"]:
        return "try"

    def send(self, call: Call) -> Reply:
        key = f"{self.base_url}:{call.model}"
        with _TOKEN_FIELD_LOCK:
            field = _TOKEN_FIELD.get(key, TOKEN_FIELDS[0])
        try:
            return self._send(call, token_field=field)
        except LLMRejected as exc:
            other = next(name for name in TOKEN_FIELDS if name != field)
            # "Unsupported parameter: 'max_tokens' ... use 'max_completion_tokens' instead" names both,
            # so ask whether the field we sent is the one being complained about.
            if not matches(exc.message, (field,)):
                raise
            with _TOKEN_FIELD_LOCK:
                _TOKEN_FIELD[key] = other
            return self._send(call, token_field=other)

    def _send(self, call: Call, *, token_field: str) -> Reply:
        body: dict[str, Any] = {
            "model": call.model,
            "messages": [
                {"role": "system", "content": call.system},
                {"role": "user", "content": joined(call.prompt)},
            ],
            token_field: call.max_tokens,
        }
        if call.effort is not None:
            body["reasoning_effort"] = call.effort
        if call.schema is not None:
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": call.schema.__name__, "schema": call.schema.model_json_schema()},
            }
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        url = f"{self.base_url}/chat/completions"
        try:
            reply = httpx.post(url, headers=headers, json=body, timeout=self.timeout)
        except httpx.HTTPError as exc:
            raise unreachable(exc) from exc
        if reply.status_code >= 400:
            raise status_error(reply, classify=schema_rejection, credential_hint=self.credential_hint)
        try:
            return _answer(reply.json(), call)
        except (ValueError, TypeError, AttributeError, KeyError, IndexError) as exc:
            raise LLMBadReply(f"the endpoint's answer was not a Chat Completions reply: {reply.text[:200]}") from exc


def _answer(data: dict[str, Any], call: Call) -> Reply:
    """The reply's text and stop reason. Raises TypeError/AttributeError on a shape that is not one."""
    choices = data.get("choices") or [{}]
    message = choices[0].get("message") or {}
    content = message.get("content")
    if isinstance(content, list):  # some servers answer in parts
        content = "".join(str(part.get("text") or "") for part in content if isinstance(part, dict))
    if content is not None and not isinstance(content, str):
        raise TypeError(f"message content is {type(content).__name__}, not text")
    text = content or ""
    finish = choices[0].get("finish_reason") or "end"
    counted = data.get("usage") or {}
    usage = usage_of(counted.get("prompt_tokens"), counted.get("completion_tokens"))
    if message.get("refusal"):
        return Reply(text=text, stop="refusal", refusal=str(message["refusal"]), usage=usage)
    if finish == "length":
        return Reply(text=text, stop="max_tokens", usage=usage)
    if finish == "content_filter":
        return Reply(text=text, stop="refusal", refusal="content_filter", usage=usage)
    parsed = None
    if call.schema is not None and text:
        try:
            parsed = call.schema.model_validate_json(text)
        except ValidationError:
            parsed = None  # `core` searches the text for an object that does validate
    return Reply(text=text, stop="end" if finish == "stop" else finish, parsed=parsed, usage=usage)
