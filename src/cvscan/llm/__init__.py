"""The language-model port: everything in cvscan that asks a model goes through here.

    from cvscan.llm import build_llm

    llm = build_llm()                       # provider and model from the environment
    llm.text(system="...", prompt="...")    # what the model wrote
    llm.structured(Verdict, system="...", prompt="...")   # a validated `Verdict`

An `LLM` is an `Adapter` (one provider's wire format) plus a model name, plus what that endpoint
has been seen to support. Bundled adapters:

- `OpenAIChatAdapter` (`openai`): any OpenAI-compatible Chat Completions endpoint -- OpenAI, Azure
  OpenAI, Ollama, vLLM, LM Studio, OpenRouter, LiteLLM, Gemini/Mistral/DeepSeek/Groq compatible APIs.
- `AnthropicAdapter` (`anthropic`, and `foundry` for Claude on Microsoft Foundry).
- `AzureResponsesAdapter` (`azure-openai`): Azure's Responses API, which takes PDFs inline.

Adding a provider is one class with `endpoint`, `reads_pdf`, `schema_enforcement`,
`credential_hint` and `send(Call) -> Reply`, raising the `LLMError` subclasses below, and one
branch in `config.build_adapter`. The retry, downgrade and validation logic in `core` is shared.

Only `base`, `core` and `config` load at import; each adapter, and its SDK, loads when chosen.
"""

from .base import (
    OPTIONAL_FEATURES,
    Adapter,
    Call,
    LLMBadReply,
    LLMError,
    LLMRateLimited,
    LLMRefused,
    LLMRejected,
    LLMTruncated,
    LLMUnavailable,
    Part,
    PdfPart,
    Prompt,
    Reply,
    TextPart,
)
from .config import (
    DEFAULT_MODEL,
    FOUNDRY_ENDPOINT_ENV,
    FOUNDRY_KEY_VARS,
    LLM_API_KEY_ENV,
    LLM_BASE_URL_ENV,
    PROVIDER_MODELS,
    Provider,
    build_adapter,
    build_llm,
    chosen_model,
    default_model,
    foundry_endpoint,
    foundry_key,
    openai_base_url,
    resolve_provider,
)
from .core import (
    DEFAULT_MAX_TOKENS,
    LLM,
    MAX_ATTEMPTS,
    SCHEMA_INSTRUCTION,
    Capabilities,
    capabilities_for,
    objects_in,
    reset_capabilities,
    validated,
)

__all__ = [
    "DEFAULT_MAX_TOKENS",
    "DEFAULT_MODEL",
    "FOUNDRY_ENDPOINT_ENV",
    "FOUNDRY_KEY_VARS",
    "LLM",
    "LLM_API_KEY_ENV",
    "LLM_BASE_URL_ENV",
    "MAX_ATTEMPTS",
    "OPTIONAL_FEATURES",
    "PROVIDER_MODELS",
    "SCHEMA_INSTRUCTION",
    "Adapter",
    "Call",
    "Capabilities",
    "LLMBadReply",
    "LLMError",
    "LLMRateLimited",
    "LLMRefused",
    "LLMRejected",
    "LLMTruncated",
    "LLMUnavailable",
    "Part",
    "PdfPart",
    "Prompt",
    "Provider",
    "Reply",
    "TextPart",
    "build_adapter",
    "build_llm",
    "capabilities_for",
    "chosen_model",
    "default_model",
    "foundry_endpoint",
    "foundry_key",
    "objects_in",
    "openai_base_url",
    "reset_capabilities",
    "resolve_provider",
    "validated",
]
