"""Which provider and model to use, read from the environment.

Read per call rather than at import, so a test or a long-lived process sees the current values.
"""

from __future__ import annotations

import os
from enum import StrEnum

from .base import Adapter, LLMUnavailable
from .core import LLM


class Provider(StrEnum):
    """Where models are served from."""

    #: Any OpenAI-compatible Chat Completions endpoint: OpenAI, Azure OpenAI, Ollama, vLLM, LM
    #: Studio, OpenRouter, a LiteLLM proxy, ... at `CVSCAN_LLM_BASE_URL`.
    openai = "openai"
    #: api.anthropic.com, via ANTHROPIC_API_KEY or an `ant auth login` profile.
    anthropic = "anthropic"
    #: Claude on Microsoft Foundry (Azure), via an api key against a resource endpoint.
    foundry = "foundry"
    #: GPT on an Azure resource, through its Responses API. See `azure_responses`.
    azure_openai = "azure-openai"


#: The model each provider uses when neither the caller nor `CVSCAN_MODEL` names one. An
#: OpenAI-compatible endpoint serves whatever its operator loaded, so it has no default: name one.
PROVIDER_MODELS: dict[str, str] = {
    "openai": "",
    "anthropic": "claude-opus-5",
    "foundry": "claude-opus-5",
    "azure-openai": "gpt-6.1-sol",
}
#: The model used when the provider itself cannot be resolved.
DEFAULT_MODEL = PROVIDER_MODELS["anthropic"]

PROVIDER_ENV = "CVSCAN_PROVIDER"
MODEL_ENV = "CVSCAN_MODEL"
#: The OpenAI-compatible endpoint's root, e.g. http://localhost:11434/v1 for Ollama. Setting it
#: selects the `openai` provider when `CVSCAN_PROVIDER` is unset.
LLM_BASE_URL_ENV = "CVSCAN_LLM_BASE_URL"
#: Its key. Optional: a local server usually needs none.
LLM_API_KEY_ENV = "CVSCAN_LLM_API_KEY"
#: The Foundry resource's endpoint. Required for `foundry`, and the default root for `azure-openai`.
FOUNDRY_ENDPOINT_ENV = "CVSCAN_FOUNDRY_ENDPOINT"
#: Env vars searched for a Foundry key, in order. The second is a common generic name.
FOUNDRY_KEY_VARS = ("ANTHROPIC_FOUNDRY_API_KEY", "LLM_API_KEY")


def _env(name: str) -> str:
    """A variable's value, stripped; empty when unset. Compose passes unset variables as empty strings."""
    return (os.environ.get(name) or "").strip()


def foundry_key() -> str | None:
    for name in FOUNDRY_KEY_VARS:
        if value := os.environ.get(name):
            return value
    return None


def resolve_provider() -> Provider:
    """Which provider to use.

    An explicit `CVSCAN_PROVIDER` always wins. Otherwise `CVSCAN_LLM_BASE_URL` selects an
    OpenAI-compatible endpoint; then Foundry is chosen when a Foundry key is present and no
    first-party Anthropic key is, so dropping one key into the environment is enough; and the
    Anthropic API is the fallback, as it always was. Raises `ValueError` on an unknown name.
    """
    if explicit := _env(PROVIDER_ENV):
        return Provider(explicit)
    if _env(LLM_BASE_URL_ENV):
        return Provider.openai
    if foundry_key() and not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")):
        return Provider.foundry
    return Provider.anthropic


def default_model() -> str:
    """The model to use when neither the caller nor `CVSCAN_MODEL` names one: the provider's own."""
    try:
        provider = resolve_provider()
    except ValueError:
        return DEFAULT_MODEL
    return PROVIDER_MODELS.get(provider.value, DEFAULT_MODEL)


def chosen_model(model: str | None = "") -> str:
    """Which model will actually answer: the caller's, then `CVSCAN_MODEL`, then the provider's default.

    One function rather than the same `or` chain written out at every call site, because those
    copies disagreed. Empty only for a provider with no default and no model named.
    """
    return (model or "").strip() or _env(MODEL_ENV) or default_model()


def foundry_endpoint() -> str:
    """The Foundry resource's Messages API root, from `CVSCAN_FOUNDRY_ENDPOINT`. No default: a
    resource belongs to whoever deployed it."""
    from .anthropic_messages import foundry_base_url

    raw = _env(FOUNDRY_ENDPOINT_ENV)
    if not raw:
        raise LLMUnavailable(f"provider is foundry but no endpoint is set; set {FOUNDRY_ENDPOINT_ENV}")
    return foundry_base_url(raw)


def openai_base_url() -> str:
    """The Responses API root for `azure-openai`: `CVSCAN_OPENAI_ENDPOINT`, or the Foundry resource's.

    GPT and Claude are served from the same Azure resource, at `/openai/v1` and `/anthropic`, so a
    deployment that already names its Foundry endpoint has named this one too.
    """
    if explicit := _env("CVSCAN_OPENAI_ENDPOINT"):
        return explicit.rstrip("/")
    if not _env(FOUNDRY_ENDPOINT_ENV):
        raise LLMUnavailable(
            f"provider is azure-openai but no endpoint is set; set CVSCAN_OPENAI_ENDPOINT or {FOUNDRY_ENDPOINT_ENV}"
        )
    return foundry_endpoint().rstrip("/").removesuffix("/anthropic") + "/openai/v1"


def build_adapter(provider: Provider | None = None) -> Adapter:
    """The adapter for the configured provider. Raises `LLMUnavailable` when a setting it needs is missing.

    Each adapter's SDK, if it has one, is imported here, so a deployment pays only for its own.
    """
    provider = provider or resolve_provider()
    if provider is Provider.openai:
        from .openai_chat import DEFAULT_BASE_URL, OpenAIChatAdapter

        key = _env(LLM_API_KEY_ENV) or _env("OPENAI_API_KEY") or None
        return OpenAIChatAdapter(base_url=_env(LLM_BASE_URL_ENV) or DEFAULT_BASE_URL, api_key=key)
    if provider is Provider.azure_openai:
        from .azure_responses import AzureResponsesAdapter

        # The resource's key, whichever variable holds it: one Azure resource, one key.
        azure_key = _env("CVSCAN_OPENAI_API_KEY") or foundry_key()
        if not azure_key:
            raise LLMUnavailable(
                "provider is azure-openai but no key is set; set CVSCAN_OPENAI_API_KEY or "
                + " or ".join(FOUNDRY_KEY_VARS),
                credentials=True,
            )
        return AzureResponsesAdapter(base_url=openai_base_url(), api_key=azure_key)

    import anthropic

    from .anthropic_messages import FOUNDRY_HINT, AnthropicAdapter

    if provider is Provider.anthropic:
        return AnthropicAdapter(anthropic.Anthropic())
    resource_key = foundry_key()
    if not resource_key:
        raise LLMUnavailable(
            "provider is foundry but no key is set; set " + " or ".join(FOUNDRY_KEY_VARS), credentials=True
        )
    # Its own client class rather than a `base_url` override on the first-party one: it
    # authenticates differently, and the SDK's platform client handles that. Schemas are not tried
    # by default -- Foundry rejects the CV schema, and finding out costs about two minutes.
    client = anthropic.AnthropicFoundry(api_key=resource_key, base_url=foundry_endpoint())
    return AnthropicAdapter(client, schema_enforcement="skip", credential_hint=FOUNDRY_HINT)


def build_llm(model: str | None = None, *, provider: Provider | None = None) -> LLM:
    """The model cvscan is configured to use: `model`, else `CVSCAN_MODEL`, else the provider's default.

    The default is the given provider's when one is given, not the environment's.
    """
    if provider is None:
        name = chosen_model(model)
    else:
        name = (model or "").strip() or _env(MODEL_ENV) or PROVIDER_MODELS.get(provider.value, DEFAULT_MODEL)
    if not name:
        raise LLMUnavailable(
            f"no model named; set {MODEL_ENV} to a model your endpoint serves (e.g. llama3.1 on Ollama)"
        )
    return LLM(adapter=build_adapter(provider), model=name)
