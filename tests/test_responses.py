"""GPT on Azure's Responses API (`CVSCAN_PROVIDER=azure-openai`), through its `cvscan.llm` adapter."""

from __future__ import annotations

import base64
import json

import httpx
import pytest
from pydantic import BaseModel

from cvscan.extract import LLMExtractor, ask_for, chosen_model, default_model
from cvscan.llm import (
    LLM,
    Call,
    LLMError,
    LLMRateLimited,
    LLMRejected,
    LLMUnavailable,
    PdfPart,
    Provider,
    TextPart,
    build_adapter,
    openai_base_url,
)
from cvscan.llm import azure_responses as responses
from cvscan.llm.azure_responses import AzureResponsesAdapter
from cvscan.pdf import PdfDocument

from .conftest import make_cv

BASE = "https://resource.example/openai/v1"
#: A reply a CV extraction could give: enough that it is not retried as having come back empty.
A_CV = json.loads(make_cv(full_name="Amina Rahman").model_dump_json(exclude_none=True))


class Recorder:
    """Stands in for `httpx.post`: keeps each request body and answers with a canned reply."""

    def __init__(self, reply: dict | None = None, status: int = 200):
        self.bodies: list[dict] = []
        self.headers: list[dict] = []
        self.reply = reply if reply is not None else answered("hello")
        self.status = status

    def __call__(self, url, *, headers, json, timeout):
        self.bodies.append(json)
        self.headers.append(headers)
        return httpx.Response(self.status, request=httpx.Request("POST", url), json=self.reply)


def answered(text: str, *, status: str = "completed", reason: str | None = None) -> dict:
    return {
        "status": status,
        "incomplete_details": {"reason": reason} if reason else None,
        "output": [
            {"type": "reasoning", "summary": []},
            {"type": "message", "content": [{"type": "output_text", "text": text}]},
        ],
        "usage": {"input_tokens": 10, "output_tokens": 5},
    }


@pytest.fixture
def recorder(monkeypatch) -> Recorder:
    recording = Recorder()
    monkeypatch.setattr(responses.httpx, "post", recording)
    return recording


def client() -> AzureResponsesAdapter:
    return AzureResponsesAdapter(base_url=BASE + "/", api_key="the-key")


def hi(**overrides) -> Call:
    return Call(**({"model": "m", "system": "", "prompt": "Hi", "max_tokens": 10} | overrides))


class TestARequestIsTranslated:
    def test_the_system_prompt_model_budget_and_effort_go_where_the_responses_api_wants_them(self, recorder):
        client().send(
            Call(
                model="gpt-6.1-sol",
                max_tokens=1234,
                system="Be brief.",
                cache=True,
                prompt=[TextPart("Hi")],
                effort="low",
            )
        )
        body = recorder.bodies[0]
        assert body["model"] == "gpt-6.1-sol"
        assert body["instructions"] == "Be brief."
        assert body["max_output_tokens"] == 1234
        assert body["reasoning"] == {"effort": "low"}
        assert body["input"] == [{"role": "user", "content": [{"type": "input_text", "text": "Hi"}]}]
        assert recorder.headers[0] == {"api-key": "the-key"}

    def test_a_scanned_cv_goes_as_an_inline_pdf(self, recorder):
        client().send(hi(prompt=[PdfPart("QUJD"), TextPart("Read it.")]))
        file_part, text_part = recorder.bodies[0]["input"][0]["content"]
        assert file_part["type"] == "input_file"
        assert file_part["file_data"] == "data:application/pdf;base64,QUJD"
        assert text_part == {"type": "input_text", "text": "Read it."}

    def test_json_mode_is_never_asked_for(self, recorder):
        """It corrupted keys and values on four requests of five; the prompt states the schema instead."""
        client().send(hi())
        assert "text" not in recorder.bodies[0]

    def test_an_enforced_schema_is_refused_without_a_request(self, recorder):
        class Tiny(BaseModel):
            word: str

        with pytest.raises(LLMRejected) as raised:
            client().send(hi(schema=Tiny))
        assert raised.value.reason == "schema-unsupported"
        assert recorder.bodies == []


class TestAReplyIsRead:
    def test_the_answer_is_its_text_blocks_and_reasoning_is_left_out(self, recorder):
        reply = client().send(hi())
        assert reply.text == "hello"
        assert reply.stop == "end_turn"

    def test_running_out_of_budget_is_max_tokens(self, monkeypatch):
        monkeypatch.setattr(
            responses.httpx, "post", Recorder(answered("half a rec", status="incomplete", reason="max_output_tokens"))
        )
        assert client().send(hi()).stop == "max_tokens"

    def test_a_refusal_is_a_refusal_with_its_reason(self, monkeypatch):
        refused = {
            "status": "completed",
            "output": [{"type": "message", "content": [{"type": "refusal", "refusal": "no"}]}],
        }
        monkeypatch.setattr(responses.httpx, "post", Recorder(refused))
        reply = client().send(hi())
        assert reply.stop == "refusal"
        assert reply.refusal == "no"

    def test_a_filtered_reply_is_not_passed_off_as_finished(self, monkeypatch):
        monkeypatch.setattr(
            responses.httpx, "post", Recorder(answered("", status="incomplete", reason="content_filter"))
        )
        assert client().send(hi()).stop == "refusal"


class TestFailuresArriveAsTheNeutralErrors:
    """So every caller's `except` and message is the same whichever provider failed."""

    @pytest.mark.parametrize(
        ("status", "kind"),
        [
            (400, LLMRejected),
            (401, LLMUnavailable),
            (404, LLMError),
            (429, LLMRateLimited),
            (503, LLMError),
        ],
    )
    def test_each_status(self, monkeypatch, status, kind):
        monkeypatch.setattr(responses.httpx, "post", Recorder({"error": {"message": "nope"}}, status=status))
        with pytest.raises(kind, match="nope") as raised:
            client().send(hi())
        assert raised.value.status_code == status

    def test_no_connection(self, monkeypatch):
        def unreachable(*_args, **_kwargs):
            raise httpx.ConnectError("down")

        monkeypatch.setattr(responses.httpx, "post", unreachable)
        with pytest.raises(LLMUnavailable, match="could not reach"):
            client().send(hi())


class TestTheProviderIsChosenByConfiguration:
    def test_its_own_default_model(self, monkeypatch):
        monkeypatch.setenv("CVSCAN_PROVIDER", "azure-openai")
        monkeypatch.delenv("CVSCAN_MODEL", raising=False)
        assert default_model() == "gpt-6.1-sol"
        assert chosen_model() == "gpt-6.1-sol"

    def test_claude_keeps_its_own(self, monkeypatch):
        monkeypatch.setenv("CVSCAN_PROVIDER", "foundry")
        monkeypatch.delenv("CVSCAN_MODEL", raising=False)
        assert default_model() == "claude-opus-5"

    def test_cvscan_model_beats_the_provider_default_and_the_caller_beats_both(self, monkeypatch):
        monkeypatch.setenv("CVSCAN_PROVIDER", "azure-openai")
        monkeypatch.setenv("CVSCAN_MODEL", "from-env")
        assert chosen_model() == "from-env"
        assert chosen_model("from-caller") == "from-caller"

    def test_the_endpoint_is_the_foundry_resources_own(self, monkeypatch):
        monkeypatch.delenv("CVSCAN_OPENAI_ENDPOINT", raising=False)
        monkeypatch.setenv("CVSCAN_FOUNDRY_ENDPOINT", "https://res.services.ai.azure.com/anthropic/v1/messages")
        assert openai_base_url() == "https://res.services.ai.azure.com/openai/v1"

    def test_an_explicit_endpoint_wins(self, monkeypatch):
        monkeypatch.setenv("CVSCAN_OPENAI_ENDPOINT", "https://elsewhere.example/openai/v1/")
        assert openai_base_url() == "https://elsewhere.example/openai/v1"

    def test_no_endpoint_is_said_plainly(self, monkeypatch):
        """There is no default resource: one belongs to whoever deployed it."""
        monkeypatch.delenv("CVSCAN_OPENAI_ENDPOINT", raising=False)
        monkeypatch.setenv("CVSCAN_FOUNDRY_ENDPOINT", "")
        with pytest.raises(LLMUnavailable, match="CVSCAN_OPENAI_ENDPOINT or CVSCAN_FOUNDRY_ENDPOINT"):
            openai_base_url()

    def test_the_foundry_key_serves_the_whole_resource(self, monkeypatch):
        monkeypatch.delenv("CVSCAN_OPENAI_API_KEY", raising=False)
        monkeypatch.setenv("CVSCAN_FOUNDRY_ENDPOINT", "https://res.services.ai.azure.com/anthropic/")
        monkeypatch.setenv("ANTHROPIC_FOUNDRY_API_KEY", "resource-key")
        made = build_adapter(Provider.azure_openai)
        assert isinstance(made, AzureResponsesAdapter)
        assert made.api_key == "resource-key"

    def test_no_key_is_said_plainly(self, monkeypatch):
        for name in ("CVSCAN_OPENAI_API_KEY", "ANTHROPIC_FOUNDRY_API_KEY", "LLM_API_KEY"):
            monkeypatch.delenv(name, raising=False)
        with pytest.raises(LLMUnavailable, match="azure-openai"):
            build_adapter(Provider.azure_openai)


class TestEverythingAboveTheAdapterWorksUnchanged:
    def test_a_typed_answer_is_asked_with_the_schema_in_the_prompt(self, recorder):
        class Tiny(BaseModel):
            word: str

        recorder.reply = answered('{"word": "ok"}')
        assert ask_for(Tiny, "Say ok.", system="Answer in the schema.", llm=LLM(client(), "gpt-6.1-sol")).word == "ok"
        assert len(recorder.bodies) == 1  # no enforced attempt that is bound to be refused first
        assert "JSON Schema" in recorder.bodies[0]["input"][0]["content"][0]["text"]

    def test_a_cv_is_extracted_and_validated_here(self, recorder, tmp_path):
        recorder.reply = answered(json.dumps(A_CV))
        pdf = tmp_path / "cv.pdf"
        pdf.write_bytes(b"%PDF-1.4")
        doc = PdfDocument(path=pdf, sha256="x", page_count=1, text="Amina Rahman, engineer. " * 40)
        extractor = LLMExtractor(llm=LLM(client(), "gpt-6.1-sol"))
        assert not extractor.server_side_schema
        assert extractor.extract(doc).full_name == "Amina Rahman"
        assert len(recorder.bodies) == 1
        assert "JSON Schema" in recorder.bodies[0]["input"][0]["content"][-1]["text"]

    def test_a_scan_is_sent_as_the_pdf_itself(self, recorder, tmp_path):
        recorder.reply = answered(json.dumps(A_CV))
        pdf = tmp_path / "scan.pdf"
        pdf.write_bytes(b"%PDF-1.4 scan")
        doc = PdfDocument(path=pdf, sha256="x", page_count=1, text="")
        LLMExtractor(llm=LLM(client(), "gpt-6.1-sol")).extract(doc)
        part = recorder.bodies[0]["input"][0]["content"][0]
        assert part["type"] == "input_file"
        assert part["file_data"].endswith(base64.standard_b64encode(b"%PDF-1.4 scan").decode())
