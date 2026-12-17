"""GPT on Azure through the Responses API (`CVSCAN_PROVIDER=azure-openai`).

Two facts about the deployment decided how this speaks to it, both measured on `gpt-6.1-sol`
(2026-11-18) rather than assumed:

- **JSON mode is not used.** `text.format = json_object` returned corrupted keys and values on
  four of five trivial requests (`{"word": 10, "count": 22}` for "return word ok, count 3"),
  where plain text with the schema stated in the prompt was clean five times of five. So this
  adapter never enforces a schema: the schema is stated in the prompt and the reply validated here.
- **PDFs go inline.** A scanned CV is sent as an `input_file` data URL, which the model reads
  with vision -- checked against a three-page image-only CV in the corpus.

Any OpenAI-compatible Chat Completions endpoint, Azure's included, can also be reached through
`openai_chat`; this adapter is for a deployment that wants the Responses API's PDF input.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Literal

import httpx

from .base import Call, LLMBadReply, LLMRejected, PdfPart, Prompt, Reply, schema_rejection, usage_of
from .http import status_error, unreachable

logger = logging.getLogger(__name__)

#: Long enough for a long CV read with medium reasoning; a scan with vision takes the longest.
TIMEOUT_SECONDS = 600.0
NO_ENFORCED_SCHEMA = "schema is too complex for this client: it states the schema in the prompt instead"
CREDENTIAL_HINT = "Set CVSCAN_OPENAI_API_KEY or ANTHROPIC_FOUNDRY_API_KEY."


@dataclass(slots=True)
class AzureResponsesAdapter:
    """Azure's Responses API, over plain HTTP."""

    base_url: str
    api_key: str
    timeout: float = TIMEOUT_SECONDS
    credential_hint: str = CREDENTIAL_HINT

    def __post_init__(self) -> None:
        self.base_url = self.base_url.rstrip("/")

    @property
    def endpoint(self) -> str:
        return f"azure-responses:{self.base_url}"

    @property
    def reads_pdf(self) -> bool:
        return True

    @property
    def schema_enforcement(self) -> Literal["try", "skip", "never"]:
        return "never"

    def send(self, call: Call) -> Reply:
        if call.schema is not None:
            # Never asked for by `core` (see `schema_enforcement`); refused in the words that make
            # it state the schema in the prompt, should anything else ask.
            raise LLMRejected(NO_ENFORCED_SCHEMA, reason="schema-unsupported")
        body: dict[str, Any] = {
            "model": call.model,
            "input": [{"role": "user", "content": _parts(call.prompt)}],
            "max_output_tokens": call.max_tokens,
        }
        # A cache marker means nothing here and is dropped.
        if call.system:
            body["instructions"] = call.system
        if call.effort is not None:
            body["reasoning"] = {"effort": call.effort}
        url = f"{self.base_url}/responses"
        try:
            reply = httpx.post(url, headers={"api-key": self.api_key}, json=body, timeout=self.timeout)
        except httpx.HTTPError as exc:
            raise unreachable(exc) from exc
        if reply.status_code >= 400:
            raise status_error(reply, classify=schema_rejection, credential_hint=self.credential_hint)
        try:
            return _answer(reply.json())
        except (ValueError, TypeError, AttributeError) as exc:
            raise LLMBadReply(f"the endpoint's answer was not a Responses reply: {reply.text[:200]}") from exc


def _parts(prompt: Prompt) -> list[dict[str, str]]:
    if isinstance(prompt, str):
        return [{"type": "input_text", "text": prompt}]
    parts: list[dict[str, str]] = []
    for part in prompt:
        if isinstance(part, PdfPart):
            data_url = f"data:{part.media_type};base64,{part.data}"
            parts.append({"type": "input_file", "filename": "document.pdf", "file_data": data_url})
        else:
            parts.append({"type": "input_text", "text": part.text})
    return parts


def _answer(data: dict[str, Any]) -> Reply:
    """A Responses reply: its text, a stop reason, refusal details."""
    texts: list[str] = []
    refused: str | None = None
    for item in data.get("output") or []:
        if item.get("type") != "message":
            continue  # reasoning summaries are not part of the answer
        for part in item.get("content") or []:
            if part.get("type") == "output_text":
                texts.append(part.get("text", ""))
            elif part.get("type") == "refusal":
                refused = part.get("refusal") or "refused"
    incomplete = (data.get("incomplete_details") or {}).get("reason")
    if refused is not None:
        stop = "refusal"
    elif data.get("status") == "incomplete" and incomplete == "max_output_tokens":
        stop = "max_tokens"
    elif data.get("status") == "incomplete":
        # A content filter, most often. Reported as a refusal, which every caller already says
        # out loud, rather than as a finished reply holding half a record.
        stop, refused = "refusal", incomplete or "incomplete"
    else:
        stop = "end_turn"
    counted = data.get("usage") or {}
    usage = usage_of(counted.get("input_tokens"), counted.get("output_tokens"))
    return Reply(text="".join(texts), stop=stop, refusal=refused, usage=usage)
