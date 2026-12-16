from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from types import SimpleNamespace

import anthropic
import httpx
import pytest

from cvscan.extract import (
    FOUNDRY_KEY_VARS,
    Backend,
    ExtractionError,
    FinishingExtractor,
    LLMAnalyst,
    LLMExtractor,
    Provider,
    SidecarExtractor,
    build_extractor,
    questions_from,
    reset_capabilities,
    resolve_provider,
    reviewed,
    sidecar_path,
    without_sidecars,
)
from cvscan.llm import LLM, LLMUnavailable, build_adapter
from cvscan.llm.anthropic_messages import AnthropicAdapter
from cvscan.models import DocumentKind, ExtractedCV
from cvscan.pdf import PdfDocument

from .conftest import make_cv, make_doc, make_role


@dataclass
class FakeMessages:
    """Stands in for `client.messages`, recording the request and replaying a response."""

    parsed_output: ExtractedCV | None = None
    stop_reason: str = "end_turn"
    stop_details: object | None = None
    error: Exception | None = None
    #: Raised on the first call only, then cleared: for testing a retry.
    error_once: Exception | None = None
    #: Returned by `create`, i.e. the prompt-and-validate path.
    create_response: object | None = None
    calls: list[dict] = field(default_factory=list)
    creates: list[dict] = field(default_factory=list)

    def create(self, **kwargs):
        self.creates.append(kwargs)
        if self.error:
            raise self.error
        if self.error_once:
            failure, self.error_once = self.error_once, None
            raise failure
        return self.create_response

    def parse(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        if self.error_once:
            failure, self.error_once = self.error_once, None
            raise failure
        return type(
            "Response",
            (),
            {
                "parsed_output": self.parsed_output,
                "stop_reason": self.stop_reason,
                "stop_details": self.stop_details,
            },
        )()


@dataclass
class SlowRejectingMessages(FakeMessages):
    """Rejects every `parse` after a delay, counting the attempts.

    The delay is what makes the concurrency test meaningful: it guarantees later workers reach
    the extractor while the first schema attempt is still in flight.
    """

    delay: float = 0.05
    schema_attempts: int = 0

    def parse(self, **kwargs):
        self.calls.append(kwargs)
        self.schema_attempts += 1
        time.sleep(self.delay)
        raise bad_request("Schema is too complex.")


@dataclass
class FakeClient:
    messages: FakeMessages
    #: Capabilities are keyed per endpoint, so a fake needs one too.
    base_url: str = "https://fake.example/anthropic/"


def on(client, model: str = "claude-opus-5") -> LLM:
    """A model reached through the Messages API adapter, with `client` standing in for the SDK's."""
    return LLM(adapter=AnthropicAdapter(client), model=model)


def api_error(status: int = 429) -> anthropic.APIStatusError:
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    response = httpx.Response(status, request=request, json={"error": {"message": "slow down"}})
    return anthropic.APIStatusError("slow down", response=response, body=None)


class TestLLMExtractor:
    def test_returns_the_parsed_cv(self, tmp_path):
        expected = make_cv()
        extractor = LLMExtractor(llm=on(FakeClient(FakeMessages(parsed_output=expected))))
        assert extractor.extract(make_doc(tmp_path)) == expected

    def test_sends_the_text_layer_when_there_is_one(self, tmp_path):
        messages = FakeMessages(parsed_output=make_cv())
        LLMExtractor(llm=on(FakeClient(messages))).extract(make_doc(tmp_path, text="Amina Rahman " * 100))
        content = messages.calls[0]["messages"][0]["content"]
        assert [block["type"] for block in content] == ["text"]
        assert "Amina Rahman" in content[0]["text"]

    def test_sends_the_pdf_itself_when_there_is_no_text_layer(self, tmp_path):
        messages = FakeMessages(parsed_output=make_cv())
        scanned = make_doc(tmp_path, text="")
        LLMExtractor(llm=on(FakeClient(messages))).extract(scanned)
        content = messages.calls[0]["messages"][0]["content"]
        assert [block["type"] for block in content] == ["document", "text"]
        assert content[0]["source"]["media_type"] == "application/pdf"

    def test_a_scanned_pdf_is_asked_for_a_searchable_transcript(self, tmp_path):
        """Without it, free-text search over a scanned CV sees only the extracted fields."""
        messages = FakeMessages(parsed_output=make_cv())
        LLMExtractor(llm=on(FakeClient(messages))).extract(make_doc(tmp_path, text=""))
        content = messages.calls[0]["messages"][0]["content"]
        assert "transcript" in content[-1]["text"]

    def test_a_text_pdf_is_not_asked_for_a_transcript(self, tmp_path):
        """Its text layer is already the searchable copy; asking would just cost tokens."""
        messages = FakeMessages(parsed_output=make_cv())
        LLMExtractor(llm=on(FakeClient(messages))).extract(make_doc(tmp_path, text="Amina Rahman " * 100))
        content = messages.calls[0]["messages"][0]["content"]
        assert "transcript" not in content[-1]["text"]

    def test_caches_the_static_system_prefix(self, tmp_path):
        messages = FakeMessages(parsed_output=make_cv())
        LLMExtractor(llm=on(FakeClient(messages))).extract(make_doc(tmp_path))
        system = messages.calls[0]["system"]
        assert system[-1]["cache_control"] == {"type": "ephemeral"}

    def test_passes_the_configured_model_and_effort(self, tmp_path):
        messages = FakeMessages(parsed_output=make_cv())
        LLMExtractor(llm=on(FakeClient(messages), "claude-sonnet-5"), effort="low").extract(make_doc(tmp_path))
        assert messages.calls[0]["model"] == "claude-sonnet-5"
        assert messages.calls[0]["output_config"]["effort"] == "low"
        assert messages.calls[0]["output_format"] is ExtractedCV

    def test_api_errors_become_extraction_errors_naming_the_file(self, tmp_path):
        extractor = LLMExtractor(llm=on(FakeClient(FakeMessages(error=api_error(429)))))
        with pytest.raises(ExtractionError, match=r"cv\.pdf"):
            extractor.extract(make_doc(tmp_path))

    def test_connection_errors_become_extraction_errors(self, tmp_path):
        failure = anthropic.APIConnectionError(request=httpx.Request("POST", "https://api.anthropic.com"))
        extractor = LLMExtractor(llm=on(FakeClient(FakeMessages(error=failure))))
        with pytest.raises(ExtractionError, match="could not reach"):
            extractor.extract(make_doc(tmp_path))

    @pytest.mark.parametrize(
        "failure",
        [
            TypeError("Could not resolve authentication method."),
            anthropic.AuthenticationError(
                "invalid key",
                response=httpx.Response(401, request=httpx.Request("POST", "https://api.anthropic.com")),
                body=None,
            ),
        ],
    )
    def test_missing_credentials_say_what_to_do(self, tmp_path, failure):
        """The commonest first-run failure must name the fix, not leak a TypeError."""
        extractor = LLMExtractor(llm=on(FakeClient(FakeMessages(error=failure))))
        with pytest.raises(ExtractionError, match="ANTHROPIC_API_KEY"):
            extractor.extract(make_doc(tmp_path))

    def test_a_refusal_is_reported_not_silently_empty(self, tmp_path):
        messages = FakeMessages(parsed_output=None, stop_reason="refusal")
        with pytest.raises(ExtractionError, match="declined"):
            LLMExtractor(llm=on(FakeClient(messages))).extract(make_doc(tmp_path))

    def test_a_reply_cut_short_by_the_token_budget_is_reported_with_the_flag_to_raise(self, tmp_path):
        """Whatever came back is half a record, and the fix is a flag, so say both."""
        messages = FakeMessages(parsed_output=None, stop_reason="max_tokens")
        with pytest.raises(ExtractionError, match=r"token budget|--max-tokens"):
            LLMExtractor(llm=on(FakeClient(messages))).extract(make_doc(tmp_path))

    def test_a_truncated_reply_is_not_saved_even_when_something_in_it_validates(self, tmp_path):
        """The dangerous case: the reply stopped mid-record but a fragment of it parses."""
        messages = FakeMessages(parsed_output=make_cv(education=[], experience=[]), stop_reason="max_tokens")
        with pytest.raises(ExtractionError, match=r"token budget|--max-tokens"):
            LLMExtractor(llm=on(FakeClient(messages))).extract(make_doc(tmp_path))

    def test_an_empty_extraction_is_asked_for_once_more(self, tmp_path):
        """A CV-length document that yields nothing is far more often a bad reply than a CV."""

        @dataclass
        class EmptyThenFull(FakeMessages):
            attempts: int = 0

            def parse(self, **kwargs):
                self.attempts += 1
                self.parsed_output = (
                    make_cv(full_name="Amina Rahman")
                    if self.attempts > 1
                    else make_cv(full_name="Amina Rahman", education=[], experience=[])
                )
                return super().parse(**kwargs)

        messages = EmptyThenFull()
        cv = LLMExtractor(llm=on(FakeClient(messages))).extract(make_doc(tmp_path))
        assert messages.attempts == 2
        assert cv.education  # the second reply is the one that was kept

    def test_a_document_that_really_is_empty_is_not_asked_about_forever(self, tmp_path):
        messages = FakeMessages(parsed_output=make_cv(education=[], experience=[]))
        cv = LLMExtractor(llm=on(FakeClient(messages))).extract(make_doc(tmp_path))
        assert len(messages.calls) == 2  # once, then once more, and that is all
        assert not cv.education

    def test_a_document_the_model_calls_something_else_is_not_retried(self, tmp_path):
        """Only a claimed CV with nothing in it is suspicious; a cover letter is just a letter."""
        letter = make_cv(document_kind=DocumentKind.cover_letter, education=[], experience=[])
        messages = FakeMessages(parsed_output=letter)
        LLMExtractor(llm=on(FakeClient(messages))).extract(make_doc(tmp_path))
        assert len(messages.calls) == 1

    def test_name_is_the_model(self):
        assert LLMExtractor(llm=on(FakeClient(FakeMessages(), "claude-opus-5"))).name == "claude-opus-5"


@dataclass
class RecordingExtractor:
    cv: ExtractedCV
    calls: int = 0

    @property
    def name(self) -> str:
        return "recording"

    def extract(self, doc: PdfDocument) -> ExtractedCV:
        self.calls += 1
        return self.cv


def bad_request(message: str) -> anthropic.BadRequestError:
    request = httpx.Request("POST", "https://example/anthropic/v1/messages")
    response = httpx.Response(400, request=request, json={"error": {"message": message}})
    return anthropic.BadRequestError(message, response=response, body={"error": {"message": message}})


class TestProviderSelection:
    def test_explicit_provider_wins(self, monkeypatch):
        monkeypatch.setenv("CVSCAN_PROVIDER", "anthropic")
        monkeypatch.setenv("LLM_API_KEY", "foundry-key")
        assert resolve_provider() is Provider.anthropic

    def test_a_foundry_key_alone_selects_foundry(self, monkeypatch):
        """Dropping one key into the environment should be enough to switch provider."""
        monkeypatch.delenv("CVSCAN_PROVIDER", raising=False)
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
        monkeypatch.setenv("ANTHROPIC_FOUNDRY_API_KEY", "foundry-key")
        assert resolve_provider() is Provider.foundry

    def test_a_first_party_key_takes_precedence_over_a_stray_foundry_key(self, monkeypatch):
        monkeypatch.delenv("CVSCAN_PROVIDER", raising=False)
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
        monkeypatch.setenv("LLM_API_KEY", "foundry-key")
        assert resolve_provider() is Provider.anthropic

    def test_nothing_configured_falls_back_to_the_first_party_api(self, monkeypatch):
        for name in ("CVSCAN_PROVIDER", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", *FOUNDRY_KEY_VARS):
            monkeypatch.delenv(name, raising=False)
        assert resolve_provider() is Provider.anthropic

    def test_an_unknown_provider_is_rejected(self, monkeypatch):
        monkeypatch.setenv("CVSCAN_PROVIDER", "azure")
        with pytest.raises(ValueError, match="not a valid Provider"):
            resolve_provider()

    def test_the_foundry_client_uses_the_configured_endpoint(self, monkeypatch):
        monkeypatch.setenv("ANTHROPIC_FOUNDRY_API_KEY", "foundry-key")
        monkeypatch.setenv("CVSCAN_FOUNDRY_ENDPOINT", "https://example.services.ai.azure.com/anthropic/v1")
        client = build_adapter(Provider.foundry).client
        assert isinstance(client, anthropic.AnthropicFoundry)
        assert str(client.base_url).startswith("https://example.services.ai.azure.com")

    @pytest.mark.parametrize("endpoint", [None, ""])
    def test_foundry_without_an_endpoint_says_which_variable_to_set(self, monkeypatch, endpoint):
        """Empty is as good as unset: docker compose passes absent variables as empty strings."""
        monkeypatch.setenv("ANTHROPIC_FOUNDRY_API_KEY", "foundry-key")
        if endpoint is None:
            monkeypatch.delenv("CVSCAN_FOUNDRY_ENDPOINT", raising=False)
        else:
            monkeypatch.setenv("CVSCAN_FOUNDRY_ENDPOINT", endpoint)
        with pytest.raises(LLMUnavailable, match="CVSCAN_FOUNDRY_ENDPOINT"):
            build_adapter(Provider.foundry)

    @pytest.mark.parametrize("value", [None, ""])
    def test_an_empty_provider_variable_is_treated_as_unset(self, monkeypatch, value):
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
        monkeypatch.setenv("ANTHROPIC_FOUNDRY_API_KEY", "foundry-key")
        if value is None:
            monkeypatch.delenv("CVSCAN_PROVIDER", raising=False)
        else:
            monkeypatch.setenv("CVSCAN_PROVIDER", value)
        assert resolve_provider() is Provider.foundry

    def test_foundry_without_a_key_says_which_variable_to_set(self, monkeypatch):
        for name in FOUNDRY_KEY_VARS:
            monkeypatch.delenv(name, raising=False)
        with pytest.raises(LLMUnavailable, match="ANTHROPIC_FOUNDRY_API_KEY"):
            build_adapter(Provider.foundry)


def model_layer(extractor):
    """The `LLMExtractor` inside whatever layers `build_extractor` wrapped it in."""
    while not isinstance(extractor, LLMExtractor):
        extractor = extractor.inner
    return extractor


class TestBuildExtractor:
    def test_env_defaults_apply_to_every_surface(self, monkeypatch):
        """CVSCAN_MODEL used to reach only the API; it has to mean the same everywhere."""
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
        monkeypatch.setenv("CVSCAN_MODEL", "claude-sonnet-5")
        monkeypatch.setenv("CVSCAN_EFFORT", "low")
        monkeypatch.setenv("CVSCAN_MAX_TOKENS", "4096")
        extractor = model_layer(build_extractor(Backend.llm))
        assert extractor.model == "claude-sonnet-5"
        assert extractor.effort == "low"
        assert extractor.max_tokens == 4096

    def test_explicit_arguments_beat_the_environment(self, monkeypatch):
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
        monkeypatch.setenv("CVSCAN_MODEL", "claude-sonnet-5")
        assert model_layer(build_extractor(Backend.llm, model="claude-opus-5")).model == "claude-opus-5"

    def test_auto_wraps_claude_in_the_sidecar_cache(self, monkeypatch):
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
        extractor = build_extractor(Backend.auto)
        assert isinstance(extractor, SidecarExtractor)
        assert isinstance(extractor.inner, LLMExtractor)

    def test_the_sidecar_finishes_the_analysis_so_a_cached_one_gains_it(self, monkeypatch):
        """The paragraph has to reach a sidecar written before the paragraph existed."""
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
        assert build_extractor(Backend.auto).finish is not None

    def test_the_analysis_can_be_left_out(self, monkeypatch):
        """A first ingest of a large corpus pays a second call per CV; a deployment may not want it."""
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
        monkeypatch.setenv("CVSCAN_ANALYSIS", "0")
        assert build_extractor(Backend.auto).finish is None
        assert isinstance(build_extractor(Backend.llm), LLMExtractor)

    def test_a_backend_with_no_sidecar_finishes_in_a_layer(self, monkeypatch):
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
        extractor = build_extractor(Backend.llm, model="claude-sonnet-5")
        assert isinstance(extractor, FinishingExtractor)
        assert model_layer(extractor).model == "claude-sonnet-5"

    def test_sidecar_backend_never_builds_a_client(self, monkeypatch):
        """It must work with no credentials at all, which is the point of that mode."""
        for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", *FOUNDRY_KEY_VARS):
            monkeypatch.delenv(name, raising=False)
        extractor = build_extractor(Backend.sidecar)
        assert isinstance(extractor, SidecarExtractor)
        assert extractor.inner is None


class TestOptionalFieldFallback:
    """Prompt caching and `effort` are beta on Foundry; a deployment may reject them."""

    def test_they_are_sent_by_default(self, tmp_path):
        messages = FakeMessages(parsed_output=make_cv())
        LLMExtractor(llm=on(FakeClient(messages))).extract(make_doc(tmp_path))
        call = messages.calls[0]
        assert call["system"][0]["cache_control"] == {"type": "ephemeral"}
        assert "output_config" in call

    def test_only_the_rejected_feature_is_given_up(self, tmp_path):
        """A deployment that refuses `effort` can still cache prompts, and vice versa."""
        messages = FakeMessages(parsed_output=make_cv())
        messages.error_once = bad_request("output_config: unsupported field")
        extractor = LLMExtractor(llm=on(FakeClient(messages)))
        assert extractor.extract(make_doc(tmp_path)) is not None
        assert len(messages.calls) == 2
        retry = messages.calls[1]
        assert "output_config" not in retry
        assert retry["system"][0]["cache_control"] == {"type": "ephemeral"}

    def test_a_caching_rejection_leaves_effort_alone(self, tmp_path):
        messages = FakeMessages(parsed_output=make_cv())
        messages.error_once = bad_request("system.0.cache_control: not supported")
        extractor = LLMExtractor(llm=on(FakeClient(messages)))
        assert extractor.extract(make_doc(tmp_path)) is not None
        retry = messages.calls[1]
        assert "cache_control" not in retry["system"][0]
        assert "output_config" in retry

    def test_the_downgrade_sticks_for_later_documents(self, tmp_path):
        messages = FakeMessages(parsed_output=make_cv())
        messages.error_once = bad_request("cache_control is not supported")
        extractor = LLMExtractor(llm=on(FakeClient(messages)))
        extractor.extract(make_doc(tmp_path, name="a.pdf"))
        extractor.extract(make_doc(tmp_path, name="b.pdf"))
        assert len(messages.calls) == 3  # failed, retry, then one plain call
        assert "cache_control" not in messages.calls[2]["system"][0]

    def test_an_unrelated_bad_request_is_not_retried(self, tmp_path):
        messages = FakeMessages(error=bad_request("messages: at least one message is required"))
        with pytest.raises(ExtractionError, match="API error 400"):
            LLMExtractor(llm=on(FakeClient(messages))).extract(make_doc(tmp_path))
        assert len(messages.calls) == 1


class TestSchemaFallback:
    """Foundry refuses to enforce the CV schema, so the extractor states it in the prompt
    and validates the reply itself. Both real rejection messages are covered."""

    @staticmethod
    def _reply(cv: ExtractedCV, prose: str = ""):
        """A `messages.create` shaped response: a thinking block, then JSON in a text block."""
        payload = json.dumps(cv.model_dump(mode="json"))
        blocks = [
            SimpleNamespace(type="thinking", thinking="considering the CV"),
            SimpleNamespace(type="text", text=f"{prose}{payload}"),
        ]
        return SimpleNamespace(content=blocks, stop_reason="end_turn", stop_details=None, parsed_output=None)

    @pytest.mark.parametrize("message", ["Schema is too complex.", "Grammar compilation timed out"])
    def test_a_schema_rejection_switches_to_prompt_and_validate(self, tmp_path, message):
        expected = make_cv(full_name="From Prompt Mode")
        messages = FakeMessages(parsed_output=None, create_response=self._reply(expected))
        messages.error_once = bad_request(message)
        extractor = LLMExtractor(llm=on(FakeClient(messages)))

        assert extractor.extract(make_doc(tmp_path)).full_name == "From Prompt Mode"
        assert extractor.server_side_schema is False
        # The retry states the schema in the prompt instead of asking the server to enforce it.
        retry = messages.creates[0]
        assert "output_format" not in retry
        assert "JSON Schema" in retry["messages"][0]["content"][-1]["text"]

    def test_the_switch_sticks_for_later_documents(self, tmp_path):
        messages = FakeMessages(parsed_output=None, create_response=self._reply(make_cv()))
        messages.error_once = bad_request("Schema is too complex.")
        extractor = LLMExtractor(llm=on(FakeClient(messages)))
        extractor.extract(make_doc(tmp_path, name="a.pdf"))
        extractor.extract(make_doc(tmp_path, name="b.pdf"))
        assert len(messages.calls) == 1  # only the first document tried the schema
        assert len(messages.creates) == 2

    def test_prose_around_the_json_is_tolerated(self, tmp_path):
        messages = FakeMessages(
            parsed_output=None, create_response=self._reply(make_cv(full_name="Wrapped"), prose="Here you go:\n")
        )
        messages.error_once = bad_request("Schema is too complex.")
        extractor = LLMExtractor(llm=on(FakeClient(messages)))
        assert extractor.extract(make_doc(tmp_path)).full_name == "Wrapped"

    def test_a_reply_with_no_json_is_an_error_naming_the_file(self, tmp_path):
        empty = SimpleNamespace(
            content=[SimpleNamespace(type="text", text="I cannot help with that.")],
            stop_reason="end_turn",
            stop_details=None,
            parsed_output=None,
        )
        messages = FakeMessages(parsed_output=None, create_response=empty)
        messages.error_once = bad_request("Schema is too complex.")
        with pytest.raises(ExtractionError, match=r"cv\.pdf: no JSON object naming any field"):
            LLMExtractor(llm=on(FakeClient(messages))).extract(make_doc(tmp_path))

    def test_json_that_does_not_match_the_schema_is_an_error(self, tmp_path):
        wrong = SimpleNamespace(
            content=[SimpleNamespace(type="text", text='{"education": "not a list"}')],
            stop_reason="end_turn",
            stop_details=None,
            parsed_output=None,
        )
        messages = FakeMessages(parsed_output=None, create_response=wrong)
        messages.error_once = bad_request("Schema is too complex.")
        with pytest.raises(ExtractionError, match="did not match the schema"):
            LLMExtractor(llm=on(FakeClient(messages))).extract(make_doc(tmp_path))

    def test_thinking_blocks_are_not_treated_as_the_answer(self, tmp_path):
        """This model thinks by default; a thinking block is not part of the reply."""
        cv = make_cv(full_name="Answer")
        reply = SimpleNamespace(
            content=[
                SimpleNamespace(type="thinking", thinking='{"full_name": "Not The Answer"}'),
                SimpleNamespace(type="text", text=json.dumps(cv.model_dump(mode="json"))),
            ],
            stop_reason="end_turn",
            stop_details=None,
            parsed_output=None,
        )
        messages = FakeMessages(parsed_output=None, create_response=reply)
        messages.error_once = bad_request("Schema is too complex.")
        assert LLMExtractor(llm=on(FakeClient(messages))).extract(make_doc(tmp_path)).full_name == "Answer"

    def test_a_wrapper_that_names_a_field_is_still_unwrapped(self, tmp_path):
        """`{"email": ..., "candidate": {...}}`: the wrapper looks slightly CV-like, but the
        record is inside it, under a key that is not a field of the record."""
        payload = json.dumps(
            {"email": "router@example.com", "candidate": make_cv(full_name="Inside").model_dump(mode="json")}
        )
        reply = SimpleNamespace(
            content=[SimpleNamespace(type="text", text=payload)],
            stop_reason="end_turn",
            stop_details=None,
            parsed_output=None,
        )
        messages = FakeMessages(parsed_output=None, create_response=reply)
        messages.error_once = bad_request("Schema is too complex.")
        extracted = LLMExtractor(llm=on(FakeClient(messages))).extract(make_doc(tmp_path))
        assert extracted.full_name == "Inside"

    def test_a_record_wrapped_under_a_field_name_is_still_found(self, tmp_path):
        """Pruning by key would miss this: the wrapper key happens to be a field of the record."""
        payload = json.dumps({"experience": make_cv(full_name="Oddly Wrapped").model_dump(mode="json")})
        reply = SimpleNamespace(
            content=[SimpleNamespace(type="text", text=payload)],
            stop_reason="end_turn",
            stop_details=None,
            parsed_output=None,
        )
        messages = FakeMessages(parsed_output=None, create_response=reply)
        messages.error_once = bad_request("Schema is too complex.")
        extracted = LLMExtractor(llm=on(FakeClient(messages))).extract(make_doc(tmp_path))
        assert extracted.full_name == "Oddly Wrapped"

    def test_a_correction_wins_even_when_it_arrives_wrapped(self, tmp_path):
        """Depth must not outrank recency: the second answer is the one to keep."""
        draft = json.dumps(make_cv(full_name="Draft").model_dump(mode="json"))
        final = json.dumps({"candidate": make_cv(full_name="Corrected").model_dump(mode="json")})
        reply = SimpleNamespace(
            content=[SimpleNamespace(type="text", text=f"{draft}\nactually:\n{final}")],
            stop_reason="end_turn",
            stop_details=None,
            parsed_output=None,
        )
        messages = FakeMessages(parsed_output=None, create_response=reply)
        messages.error_once = bad_request("Schema is too complex.")
        extracted = LLMExtractor(llm=on(FakeClient(messages))).extract(make_doc(tmp_path))
        assert extracted.full_name == "Corrected"

    def test_a_nested_role_does_not_outrank_the_record(self, tmp_path):
        """A role has a `location`, as the CV itself does, so it ties on field count. The
        record contains it, so the record wins."""
        role = make_role(location="Doha").model_dump(mode="json")
        record = {"experience": [role]}
        reply = SimpleNamespace(
            content=[SimpleNamespace(type="text", text=json.dumps({"candidate": record}))],
            stop_reason="end_turn",
            stop_details=None,
            parsed_output=None,
        )
        messages = FakeMessages(parsed_output=None, create_response=reply)
        messages.error_once = bad_request("Schema is too complex.")
        extracted = LLMExtractor(llm=on(FakeClient(messages))).extract(make_doc(tmp_path))
        assert [role.employer for role in extracted.experience] == ["Acme"]
        assert extracted.location is None  # the role's location is not the candidate's

    def test_a_wrapped_record_is_unwrapped_not_stored_blank(self, tmp_path):
        """`{"candidate": {...}}` validates as a completely empty CV, since every field is
        optional. Taking the wrapper would store a blank candidate and call it a success."""
        payload = json.dumps({"candidate": make_cv(full_name="Nested Answer").model_dump(mode="json")})
        reply = SimpleNamespace(
            content=[SimpleNamespace(type="text", text=payload)],
            stop_reason="end_turn",
            stop_details=None,
            parsed_output=None,
        )
        messages = FakeMessages(parsed_output=None, create_response=reply)
        messages.error_once = bad_request("Schema is too complex.")
        extracted = LLMExtractor(llm=on(FakeClient(messages))).extract(make_doc(tmp_path))
        assert extracted.full_name == "Nested Answer"

    def test_an_unrelated_bad_request_still_surfaces(self, tmp_path):
        messages = FakeMessages(error=bad_request("messages: at least one message is required"))
        with pytest.raises(ExtractionError, match="API error 400"):
            LLMExtractor(llm=on(FakeClient(messages))).extract(make_doc(tmp_path))

    def test_a_restated_record_supersedes_the_draft(self, tmp_path):
        """Two equally CV-shaped objects means the model corrected itself; take the correction."""
        draft = json.dumps(make_cv(full_name="Draft").model_dump(mode="json"))
        final = json.dumps(make_cv(full_name="Corrected").model_dump(mode="json"))
        reply = SimpleNamespace(
            content=[SimpleNamespace(type="text", text=f"{draft}\nactually:\n{final}")],
            stop_reason="end_turn",
            stop_details=None,
            parsed_output=None,
        )
        messages = FakeMessages(parsed_output=None, create_response=reply)
        messages.error_once = bad_request("Schema is too complex.")
        extracted = LLMExtractor(llm=on(FakeClient(messages))).extract(make_doc(tmp_path))
        assert extracted.full_name == "Corrected"

    def test_an_aside_before_the_record_does_not_hide_it(self, tmp_path):
        """Prompt mode has to pick the object that validates, not merely the first one."""
        payload = json.dumps(make_cv(full_name="Second Object").model_dump(mode="json"))
        reply = SimpleNamespace(
            content=[SimpleNamespace(type="text", text=f'{{"note": "here it is"}}\n{payload}')],
            stop_reason="end_turn",
            stop_details=None,
            parsed_output=None,
        )
        messages = FakeMessages(parsed_output=None, create_response=reply)
        messages.error_once = bad_request("Schema is too complex.")
        extracted = LLMExtractor(llm=on(FakeClient(messages))).extract(make_doc(tmp_path))
        assert extracted.full_name == "Second Object"


class TestEndpointCapabilities:
    """A rejection is learned once per endpoint, not once per extractor: the API builds a new
    extractor per request, and on Foundry a schema rejection costs ~2 minutes to discover."""

    def test_a_second_extractor_on_the_same_endpoint_starts_downgraded(self, tmp_path):
        client = FakeClient(FakeMessages(parsed_output=None, create_response=TestSchemaFallback._reply(make_cv())))
        client.messages.error_once = bad_request("Schema is too complex.")
        first = LLMExtractor(llm=on(client))
        first.extract(make_doc(tmp_path, name="a.pdf"))
        assert first.server_side_schema is False

        # A fresh extractor, same endpoint: it must not try the schema again.
        second = LLMExtractor(llm=on(client))
        assert second.server_side_schema is False
        second.extract(make_doc(tmp_path, name="b.pdf"))
        assert len(client.messages.calls) == 1  # the schema was attempted exactly once

    def test_a_different_endpoint_is_learned_separately(self, tmp_path):
        one = FakeClient(FakeMessages(parsed_output=make_cv()))
        one.base_url = "https://one.example/anthropic/"
        two = FakeClient(FakeMessages(parsed_output=make_cv()))
        two.base_url = "https://two.example/anthropic/"
        LLMExtractor(llm=on(one)).capabilities.server_side_schema = False
        assert LLMExtractor(llm=on(two)).server_side_schema is True

    def test_foundry_skips_the_schema_probe_by_default(self, monkeypatch):
        """Discovering the rejection costs ~2 minutes, and we already know the answer."""
        monkeypatch.delenv("CVSCAN_SERVER_SIDE_SCHEMA", raising=False)
        monkeypatch.setenv("ANTHROPIC_FOUNDRY_API_KEY", "foundry-key")
        monkeypatch.setenv("CVSCAN_FOUNDRY_ENDPOINT", "https://example.services.ai.azure.com")
        assert LLMExtractor(llm=LLM(build_adapter(Provider.foundry), "claude-opus-5")).server_side_schema is False

    def test_the_probe_can_be_forced_back_on(self, monkeypatch):
        monkeypatch.setenv("CVSCAN_SERVER_SIDE_SCHEMA", "true")
        monkeypatch.setenv("ANTHROPIC_FOUNDRY_API_KEY", "foundry-key")
        monkeypatch.setenv("CVSCAN_FOUNDRY_ENDPOINT", "https://example.services.ai.azure.com")
        assert LLMExtractor(llm=LLM(build_adapter(Provider.foundry), "claude-opus-5")).server_side_schema is True

    def test_the_first_party_api_enforces_schemas_so_it_is_used(self, monkeypatch):
        monkeypatch.delenv("CVSCAN_SERVER_SIDE_SCHEMA", raising=False)
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
        assert LLMExtractor(llm=LLM(build_adapter(Provider.anthropic), "claude-opus-5")).server_side_schema is True

    def test_reset_forgets_what_was_learned(self, tmp_path):
        client = FakeClient(FakeMessages(parsed_output=make_cv()))
        LLMExtractor(llm=on(client)).capabilities.server_side_schema = False
        reset_capabilities()
        assert LLMExtractor(llm=on(client)).server_side_schema is True

    def test_a_different_model_on_one_endpoint_is_learned_separately(self, tmp_path):
        """One deployment refusing schemas must not disable them for a capable sibling."""
        client = FakeClient(FakeMessages(parsed_output=make_cv()))
        LLMExtractor(llm=on(client, "claude-opus-5")).capabilities.server_side_schema = False
        assert LLMExtractor(llm=on(client, "claude-sonnet-5")).server_side_schema is True

    def test_concurrent_first_requests_discover_a_rejection_only_once(self, tmp_path):
        """The expensive case: without serializing the first request, every worker in a batch
        pays the same ~2 minute grammar compilation before the first 400 lands."""
        messages = SlowRejectingMessages(create_response=TestSchemaFallback._reply(make_cv()))
        extractor = LLMExtractor(llm=on(FakeClient(messages)))
        docs = [make_doc(tmp_path, name=f"cv{i}.pdf") for i in range(6)]
        with ThreadPoolExecutor(max_workers=6) as pool:
            assert all(cv is not None for cv in pool.map(extractor.extract, docs))
        assert messages.schema_attempts == 1
        assert len(messages.creates) == 6

    def test_a_failed_first_request_leaves_the_endpoint_unproven(self, tmp_path):
        """It learned nothing, so the next batch must still probe one request at a time."""
        messages = FakeMessages(error=anthropic.APIConnectionError(request=httpx.Request("POST", "https://x")))
        extractor = LLMExtractor(llm=on(FakeClient(messages)))
        with pytest.raises(ExtractionError):
            extractor.extract(make_doc(tmp_path))
        assert extractor.capabilities.proven is False

    def test_a_successful_request_proves_the_endpoint(self, tmp_path):
        extractor = LLMExtractor(llm=on(FakeClient(FakeMessages(parsed_output=make_cv()))))
        extractor.extract(make_doc(tmp_path))
        assert extractor.capabilities.proven is True

    def test_a_malformed_schema_is_worked_around_but_not_remembered(self, tmp_path):
        """ "Invalid schema" points at a bug here, so it must not be cached into a silent,
        permanent loss of server-side validation."""
        messages = FakeMessages(parsed_output=None, create_response=TestSchemaFallback._reply(make_cv()))
        messages.error_once = bad_request("invalid schema: unsupported keyword")
        extractor = LLMExtractor(llm=on(FakeClient(messages)))
        assert extractor.extract(make_doc(tmp_path)) is not None
        assert extractor.server_side_schema is True  # next document tries the schema again


class TestUploadsKeepTheFinishingStep:
    """Uploads strip the cache, which also carries the paragraph. It must not go with it."""

    def test_the_finisher_survives(self, monkeypatch):
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
        upload = without_sidecars(build_extractor(Backend.auto))
        assert isinstance(upload, FinishingExtractor)
        assert isinstance(upload.inner, LLMExtractor)

    def test_an_uploaded_cv_is_analysed(self, tmp_path):
        """The regression: a browser upload stored a candidate with no paragraph, while the same
        PDF ingested from a directory got one."""
        analyst_calls: list[str] = []

        def finish(cv, doc):
            analyst_calls.append(doc.path.name)
            return cv.model_copy(update={"analysis": "Written for an upload."})

        sidecar = SidecarExtractor(inner=_FixedExtractor(make_cv()), finish=finish)
        extracted = without_sidecars(sidecar).extract(make_doc(tmp_path))
        assert extracted.analysis == "Written for an upload."
        assert analyst_calls == ["cv.pdf"]

    def test_nothing_is_wrapped_when_the_analysis_is_off(self, monkeypatch):
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
        monkeypatch.setenv("CVSCAN_ANALYSIS", "0")
        assert isinstance(without_sidecars(build_extractor(Backend.auto)), LLMExtractor)


class TestWithoutSidecars:
    """Uploads land in a temp directory, so the sidecar layer can only cost I/O there."""

    def test_it_unwraps_the_sidecar_layer(self):
        extractor = build_extractor(Backend.llm)
        assert without_sidecars(SidecarExtractor(inner=extractor)) is extractor

    def test_a_bare_extractor_is_returned_unchanged(self):
        extractor = build_extractor(Backend.llm)
        assert without_sidecars(extractor) is extractor

    def test_a_sidecar_only_backend_is_left_alone(self):
        """Nothing to unwrap to: it must still refuse loudly rather than become a no-op."""
        sidecar = build_extractor(Backend.sidecar)
        assert without_sidecars(sidecar) is sidecar


def _refuse_to_read(self, *args, **kwargs):
    raise PermissionError(13, "Permission denied")


@dataclass
class _FixedExtractor:
    """An extraction backend that always returns the same CV, for the sidecar tests."""

    cv: ExtractedCV
    name: str = "fixed"

    def extract(self, doc: PdfDocument) -> ExtractedCV:
        del doc
        return self.cv


class _NoQuestions:
    """An interviewer that writes nothing, for tests about the paragraph alone."""

    def ask(self, cv, doc, *, today=None) -> list[str]:
        return []


class TestFinishingExtractor:
    """The hiring paragraph is a second call with its own prompt, layered over extraction."""

    @dataclass
    class FakeAnalyst:
        paragraph: str | None = "A short paragraph about the candidate."
        seen: list[str] = field(default_factory=list)

        def analyse(self, cv, doc) -> str | None:
            self.seen.append(doc.path.name)
            return self.paragraph

    def test_the_paragraph_is_added_to_the_extraction(self, tmp_path):
        analyst = self.FakeAnalyst()
        extractor = FinishingExtractor(
            inner=_FixedExtractor(make_cv()), finish=partial(reviewed, interviewer=_NoQuestions(), analyst=analyst)
        )
        extracted = extractor.extract(make_doc(tmp_path))
        assert extracted.analysis == "A short paragraph about the candidate."
        assert analyst.seen == ["cv.pdf"]

    def test_a_cached_extraction_is_not_analysed_again(self, tmp_path):
        """The sidecar holds the paragraph too, so re-reading one costs nothing."""
        analyst = self.FakeAnalyst()
        already = make_cv(analysis="Written on the first ingest.")
        extractor = FinishingExtractor(
            inner=_FixedExtractor(already), finish=partial(reviewed, interviewer=_NoQuestions(), analyst=analyst)
        )
        assert extractor.extract(make_doc(tmp_path)).analysis == "Written on the first ingest."
        assert analyst.seen == []

    def test_an_empty_cv_is_not_analysed(self, tmp_path):
        """Nothing to write about, and the document may not be a CV at all."""
        analyst = self.FakeAnalyst()
        extractor = FinishingExtractor(
            inner=_FixedExtractor(ExtractedCV()), finish=partial(reviewed, interviewer=_NoQuestions(), analyst=analyst)
        )
        assert extractor.extract(make_doc(tmp_path)).analysis is None
        assert analyst.seen == []

    def test_a_failed_analysis_leaves_the_extraction_intact(self, tmp_path):
        """A CV that cannot be summarized is still worth storing and scoring."""
        failing = partial(reviewed, interviewer=_NoQuestions(), analyst=self.FakeAnalyst(paragraph=None))
        extractor = FinishingExtractor(inner=_FixedExtractor(make_cv()), finish=failing)
        extracted = extractor.extract(make_doc(tmp_path))
        assert extracted.analysis is None
        assert extracted.full_name == "Test Candidate"

    def test_it_reports_the_inner_extractor_name(self):
        """The name is recorded against every candidate; the layer is not a different backend."""
        inner = _FixedExtractor(make_cv())
        assert (
            FinishingExtractor(
                inner=inner, finish=partial(reviewed, interviewer=_NoQuestions(), analyst=self.FakeAnalyst())
            ).name
            == inner.name
        )


def _refuse_to_write(self, *args, **kwargs):
    raise PermissionError(13, "Permission denied")


class TestWhatTheAnalystIsGiven:
    """The prose matters: a gap explained in a sentence is invisible in the structured fields."""

    def _sent(self, doc: PdfDocument, cv: ExtractedCV) -> str:
        messages = FakeMessages(create_response=SimpleNamespace(content=[SimpleNamespace(type="text", text="ok")]))
        LLMAnalyst(llm=on(FakeClient(messages))).analyse(cv, doc)
        return messages.creates[0]["messages"][0]["content"][0]["text"]

    def test_a_text_layer_is_passed_through(self, tmp_path):
        doc = make_doc(tmp_path, text="Career break in 2020 to care for family. " + "detail " * 60)
        assert "Career break in 2020" in self._sent(doc, make_cv())

    def test_a_scanned_cv_falls_back_to_the_transcript(self, tmp_path):
        """A scanned PDF has no text layer, and the transcript is the only prose there is."""
        doc = make_doc(tmp_path, text="")
        cv = make_cv(transcript="Career break in 2020 to care for family.")
        body = self._sent(doc, cv)
        assert "Career break in 2020" in body

    def test_the_paragraph_field_is_not_fed_back_in(self, tmp_path):
        cv = make_cv(analysis="An earlier paragraph that must not be echoed.")
        assert "must not be echoed" not in self._sent(make_doc(tmp_path), cv)


class TestInterviewQuestions:
    """Five questions, written after the assessment and aimed at what it leaves unsettled."""

    @dataclass
    class FakeInterviewer:
        questions: list[str] = field(default_factory=lambda: [f"Question {n}?" for n in range(1, 6)])
        seen: list[str | None] = field(default_factory=list)

        def ask(self, cv, doc, *, today=None) -> list[str]:
            self.seen.append(cv.analysis)
            return self.questions

    def _finish(self, analyst=None, interviewer=None):
        return partial(
            reviewed,
            analyst=analyst or TestFinishingExtractor.FakeAnalyst(),
            interviewer=interviewer or self.FakeInterviewer(),
        )

    def test_they_are_written_and_kept(self, tmp_path):
        extractor = FinishingExtractor(inner=_FixedExtractor(make_cv()), finish=self._finish())
        assert extractor.extract(make_doc(tmp_path)).interview_questions == [f"Question {n}?" for n in range(1, 6)]

    def test_the_interviewer_sees_the_assessment(self, tmp_path):
        """The concerns just named are what the questions should probe."""
        interviewer = self.FakeInterviewer()
        extractor = FinishingExtractor(inner=_FixedExtractor(make_cv()), finish=self._finish(interviewer=interviewer))
        extractor.extract(make_doc(tmp_path))
        assert interviewer.seen == ["A short paragraph about the candidate."]

    def test_a_cv_with_questions_already_is_not_asked_again(self, tmp_path):
        interviewer = self.FakeInterviewer()
        already = make_cv(analysis="Written earlier.", interview_questions=["Kept?"])
        extractor = FinishingExtractor(inner=_FixedExtractor(already), finish=self._finish(interviewer=interviewer))
        assert extractor.extract(make_doc(tmp_path)).interview_questions == ["Kept?"]
        assert interviewer.seen == []

    def test_a_paragraph_without_questions_gains_only_questions(self, tmp_path):
        """A sidecar from before the questions existed, or whose second call failed."""
        analyst = TestFinishingExtractor.FakeAnalyst()
        cached = make_cv(analysis="Written earlier.")
        extractor = FinishingExtractor(inner=_FixedExtractor(cached), finish=self._finish(analyst=analyst))
        extracted = extractor.extract(make_doc(tmp_path))
        assert extracted.analysis == "Written earlier."
        assert len(extracted.interview_questions) == 5
        assert analyst.seen == []  # the paragraph was not rewritten

    def test_a_failure_leaves_the_rest_intact(self, tmp_path):
        extractor = FinishingExtractor(
            inner=_FixedExtractor(make_cv()), finish=self._finish(interviewer=self.FakeInterviewer(questions=[]))
        )
        extracted = extractor.extract(make_doc(tmp_path))
        assert extracted.interview_questions == []
        assert extracted.analysis == "A short paragraph about the candidate."


class TestReadingTheQuestions:
    """The reply is a list, however the model chose to decorate it."""

    def test_plain_lines_are_taken(self):
        assert questions_from("Why did you leave?\nWhat did you own?") == ["Why did you leave?", "What did you own?"]

    def test_numbering_and_bullets_are_stripped(self):
        text = "1. Why the gap?\n2) What did you build?\n- Who reviewed it?\n* Which parts were yours?"
        assert questions_from(text) == [
            "Why the gap?",
            "What did you build?",
            "Who reviewed it?",
            "Which parts were yours?",
        ]

    def test_prose_around_them_is_dropped(self):
        text = "Here are the questions:\n\nWhy the gap?\n\nThat should cover it."
        assert questions_from(text) == ["Why the gap?"]

    def test_a_mark_that_is_not_last_still_counts(self):
        """Requiring it last silently returned four questions instead of five."""
        text = "What did you own? (probe for scope)\nWhy the gap? [2022]"
        assert questions_from(text) == ["What did you own? (probe for scope)", "Why the gap? [2022]"]

    def test_a_heading_is_not_a_question(self):
        assert questions_from("Questions for the interview:\nWhy the gap?") == ["Why the gap?"]

    def test_no_more_than_five_are_kept(self):
        assert len(questions_from("\n".join(f"Question {n}?" for n in range(10)))) == 5

    def test_an_empty_reply_reads_as_none(self):
        assert questions_from("") == []
        assert questions_from("I cannot help with that.") == []


class TestBackfillingTheAnalysis:
    """A sidecar written before the paragraph existed, or whose analyst call failed, must gain one."""

    def _analyst(self, paragraph: str | None = "A paragraph."):
        @dataclass
        class Analyst:
            calls: list[str] = field(default_factory=list)

            def analyse(self, cv, doc) -> str | None:
                self.calls.append(doc.path.name)
                return paragraph

        return Analyst()

    def _sidecar(self, tmp_path, cv: ExtractedCV) -> PdfDocument:
        doc = make_doc(tmp_path)
        sidecar_path(doc.path).write_text(cv.model_dump_json(), encoding="utf-8")
        return doc

    def test_a_cached_extraction_without_one_gains_it(self, tmp_path):
        analyst = self._analyst()
        doc = self._sidecar(tmp_path, make_cv())
        extractor = SidecarExtractor(inner=None, finish=partial(reviewed, interviewer=_NoQuestions(), analyst=analyst))

        assert extractor.extract(doc).analysis == "A paragraph."
        assert analyst.calls == ["cv.pdf"]

    def test_the_sidecar_is_updated_so_it_is_written_once(self, tmp_path):
        analyst = self._analyst()
        doc = self._sidecar(tmp_path, make_cv())
        extractor = SidecarExtractor(inner=None, finish=partial(reviewed, interviewer=_NoQuestions(), analyst=analyst))
        extractor.extract(doc)

        assert "A paragraph." in sidecar_path(doc.path).read_text(encoding="utf-8")
        extractor.extract(doc)
        assert analyst.calls == ["cv.pdf"]  # not asked twice

    def test_a_document_that_is_not_a_cv_is_never_assessed(self, tmp_path):
        """A folder of applications is mostly letters and certificates; assessing one is two
        model calls spent on something no reviewer will read."""
        analyst = self._analyst()
        letter = make_cv(document_kind=DocumentKind.cover_letter)
        doc = self._sidecar(tmp_path, letter)
        extractor = SidecarExtractor(inner=None, finish=partial(reviewed, interviewer=_NoQuestions(), analyst=analyst))

        assert extractor.extract(doc).analysis is None
        assert analyst.calls == []

    def test_a_cached_extraction_that_has_one_is_left_alone(self, tmp_path):
        analyst = self._analyst()
        doc = self._sidecar(tmp_path, make_cv(analysis="Already written."))
        extractor = SidecarExtractor(inner=None, finish=partial(reviewed, interviewer=_NoQuestions(), analyst=analyst))

        assert extractor.extract(doc).analysis == "Already written."
        assert analyst.calls == []

    def test_a_failed_analyst_leaves_the_sidecar_as_it_was(self, tmp_path):
        """And the next ingest tries again, rather than the gap becoming permanent."""
        analyst = self._analyst(paragraph=None)
        doc = self._sidecar(tmp_path, make_cv())
        extractor = SidecarExtractor(inner=None, finish=partial(reviewed, interviewer=_NoQuestions(), analyst=analyst))

        assert extractor.extract(doc).analysis is None
        assert extractor.extract(doc).analysis is None
        assert analyst.calls == ["cv.pdf", "cv.pdf"]

    def test_a_read_only_directory_still_returns_the_paragraph(self, tmp_path, monkeypatch):
        analyst = self._analyst()
        doc = self._sidecar(tmp_path, make_cv())
        monkeypatch.setattr(Path, "write_text", _refuse_to_write)
        extractor = SidecarExtractor(inner=None, finish=partial(reviewed, interviewer=_NoQuestions(), analyst=analyst))
        assert extractor.extract(doc).analysis == "A paragraph."


class TestSidecarExtractor:
    def test_an_unreadable_sidecar_falls_back_to_extraction(self, tmp_path, monkeypatch):
        """A cache we cannot read is not a reason to fail a CV we can still extract."""
        doc = make_doc(tmp_path)
        sidecar_path(doc.path).write_text("{}", encoding="utf-8")
        monkeypatch.setattr(Path, "read_text", _refuse_to_read)
        extractor = SidecarExtractor(inner=_FixedExtractor(make_cv(full_name="Extracted Fresh")))
        assert extractor.extract(doc).full_name == "Extracted Fresh"

    def test_an_unreadable_sidecar_with_no_backend_says_so(self, tmp_path, monkeypatch):
        doc = make_doc(tmp_path)
        sidecar_path(doc.path).write_text("{}", encoding="utf-8")
        monkeypatch.setattr(Path, "read_text", _refuse_to_read)
        with pytest.raises(ExtractionError, match="could not be read"):
            SidecarExtractor(inner=None).extract(doc)

    def test_reads_an_existing_sidecar_without_calling_the_inner_extractor(self, tmp_path):
        doc = make_doc(tmp_path)
        expected = make_cv(full_name="From Sidecar")
        sidecar_path(doc.path).write_text(expected.model_dump_json(), encoding="utf-8")
        inner = RecordingExtractor(cv=make_cv(full_name="From Model"))

        result = SidecarExtractor(inner=inner).extract(doc)
        assert result.full_name == "From Sidecar"
        assert inner.calls == 0

    def test_delegates_and_writes_a_sidecar_when_none_exists(self, tmp_path):
        doc = make_doc(tmp_path)
        inner = RecordingExtractor(cv=make_cv(full_name="From Model"))

        result = SidecarExtractor(inner=inner).extract(doc)
        assert result.full_name == "From Model"
        assert inner.calls == 1
        written = json.loads(sidecar_path(doc.path).read_text(encoding="utf-8"))
        assert written["full_name"] == "From Model"

    def test_a_second_pass_reuses_what_the_first_wrote(self, tmp_path):
        doc = make_doc(tmp_path)
        inner = RecordingExtractor(cv=make_cv())
        extractor = SidecarExtractor(inner=inner)
        extractor.extract(doc)
        extractor.extract(doc)
        assert inner.calls == 1

    def test_write_can_be_disabled(self, tmp_path):
        doc = make_doc(tmp_path)
        SidecarExtractor(inner=RecordingExtractor(cv=make_cv()), write=False).extract(doc)
        assert not sidecar_path(doc.path).exists()

    def test_without_a_sidecar_or_backend_it_says_so(self, tmp_path):
        with pytest.raises(ExtractionError, match="no extraction backend"):
            SidecarExtractor(inner=None).extract(make_doc(tmp_path))

    def test_a_corrupt_sidecar_is_a_clear_error(self, tmp_path):
        doc = make_doc(tmp_path)
        sidecar_path(doc.path).write_text('{"education": "not a list"}', encoding="utf-8")
        with pytest.raises(ExtractionError, match="does not match the extraction schema"):
            SidecarExtractor(inner=None).extract(doc)

    def test_an_unwritable_directory_does_not_lose_the_extraction(self, tmp_path, caplog):
        """The extraction was already paid for; a read-only CV folder costs only the cache."""
        directory = tmp_path / "readonly"
        directory.mkdir()
        doc = make_doc(directory)
        directory.chmod(0o500)
        try:
            result = SidecarExtractor(inner=RecordingExtractor(cv=make_cv(full_name="Kept"))).extract(doc)
        finally:
            directory.chmod(0o700)
        assert result.full_name == "Kept"
        assert not sidecar_path(doc.path).exists()

    def test_sidecar_path_sits_next_to_the_pdf(self):
        assert sidecar_path(Path("/cvs/amina.pdf")) == Path("/cvs/amina.pdf.cv.json")


class TestASchemaTooLargeToEnforceIsStatedInstead:
    """The provider refusing to compile a schema is a limit of the deployment, not a failed answer."""

    def test_the_grammar_too_large_wording_falls_back_to_the_prompt(self):
        from types import SimpleNamespace

        from pydantic import BaseModel

        from cvscan.extract import ask_for

        class Tiny(BaseModel):
            word: str

        message = (
            "The compiled grammar is too large, which would cause performance issues. Simplify your "
            "tool schemas or reduce the number of strict tools."
        )

        class Client:
            def __init__(self):
                self.messages = self

            def parse(self, **_kwargs):
                raise bad_request(message)

            def create(self, **_kwargs):
                return SimpleNamespace(content=[SimpleNamespace(type="text", text='{"word": "ok"}')], stop_reason="end")

        assert ask_for(Tiny, "prompt", system="system", llm=on(Client())).word == "ok"
