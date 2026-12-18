"""The provider-neutral model port, and the adapter for any OpenAI-compatible endpoint. All offline."""

from __future__ import annotations

import json

import httpx
import pytest
from pydantic import BaseModel

from cvscan.extract import Backend, ExtractionError, LLMExtractor, ask_for, build_extractor, configured_backend
from cvscan.llm import (
    LLM,
    LLMBadReply,
    LLMRejected,
    LLMUnavailable,
    Provider,
    build_adapter,
    build_llm,
    openai_chat,
    resolve_provider,
)
from cvscan.llm.openai_chat import OpenAIChatAdapter

from .conftest import make_cv, make_doc

BASE = "http://localhost:11434/v1"


class Verdict(BaseModel):
    word: str
    count: int


def completion(content: str, *, finish: str = "stop", refusal: str | None = None) -> dict:
    message: dict = {"role": "assistant", "content": content}
    if refusal is not None:
        message["refusal"] = refusal
    return {"choices": [{"index": 0, "finish_reason": finish, "message": message}]}


class Endpoint:
    """Stands in for `httpx.post`: records each request and plays back scripted replies in order."""

    def __init__(self, *replies: tuple[int, dict]):
        self.replies = list(replies)
        self.bodies: list[dict] = []
        self.headers: list[dict] = []
        self.urls: list[str] = []

    def __call__(self, url, *, headers, json, timeout):
        self.urls.append(url)
        self.bodies.append(json)
        self.headers.append(headers)
        status, payload = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        return httpx.Response(status, request=httpx.Request("POST", url), json=payload)


@pytest.fixture(autouse=True)
def _fresh_token_fields():
    openai_chat._TOKEN_FIELD.clear()
    yield
    openai_chat._TOKEN_FIELD.clear()


def on(endpoint: Endpoint, monkeypatch, *, key: str | None = None, model: str = "llama3.1") -> LLM:
    monkeypatch.setattr(openai_chat.httpx, "post", endpoint)
    return LLM(adapter=OpenAIChatAdapter(base_url=BASE, api_key=key), model=model)


class TestAnEnforcedSchema:
    def test_is_asked_for_with_json_schema_and_used_when_accepted(self, monkeypatch):
        endpoint = Endpoint((200, completion('{"word": "ok", "count": 3}')))
        llm = on(endpoint, monkeypatch)
        assert llm.structured(Verdict, system="Answer.", prompt="Say ok, 3.") == Verdict(word="ok", count=3)
        body = endpoint.bodies[0]
        assert body["response_format"]["type"] == "json_schema"
        assert body["response_format"]["json_schema"]["name"] == "Verdict"
        assert body["response_format"]["json_schema"]["schema"] == Verdict.model_json_schema()
        assert body["messages"] == [
            {"role": "system", "content": "Answer."},
            {"role": "user", "content": "Say ok, 3."},
        ]
        assert endpoint.urls == [f"{BASE}/chat/completions"]
        assert len(endpoint.bodies) == 1

    def test_refused_is_stated_in_the_prompt_instead_and_remembered(self, monkeypatch):
        refused = {"error": {"message": "response_format json_schema is not supported by this model"}}
        endpoint = Endpoint((400, refused), (200, completion('Sure: {"word": "ok", "count": 3}')))
        llm = on(endpoint, monkeypatch)
        assert llm.structured(Verdict, system="s", prompt="p").word == "ok"
        assert "response_format" in endpoint.bodies[0]
        assert "response_format" not in endpoint.bodies[1]
        assert "JSON Schema" in endpoint.bodies[1]["messages"][1]["content"]
        # Learned for the endpoint: the next call goes straight to prompt mode.
        again = on(endpoint, monkeypatch)
        again.structured(Verdict, system="s", prompt="p")
        assert len(endpoint.bodies) == 3
        assert "response_format" not in endpoint.bodies[2]

    def test_a_reply_that_does_not_validate_is_searched_for_one_that_does(self, monkeypatch):
        """An endpoint that accepts json_schema but only guides the model may wrap its answer."""
        endpoint = Endpoint((200, completion('Here you go: {"word": "ok", "count": 3} -- done')))
        assert on(endpoint, monkeypatch).structured(Verdict, system="s", prompt="p").count == 3


class TestAnInvalidReply:
    def test_no_object_in_the_schema_is_a_bad_reply(self, monkeypatch):
        endpoint = Endpoint((200, completion('{"word": "ok"}')))  # `count` missing
        with pytest.raises(LLMBadReply, match="did not match the schema"):
            on(endpoint, monkeypatch).structured(Verdict, system="s", prompt="p")

    def test_prose_alone_is_a_bad_reply(self, monkeypatch):
        endpoint = Endpoint((200, completion("I would rather not use JSON.")))
        with pytest.raises(LLMBadReply, match="no JSON object"):
            on(endpoint, monkeypatch).structured(Verdict, system="s", prompt="p")

    def test_callers_of_ask_for_meet_it_as_an_extraction_error(self, monkeypatch):
        endpoint = Endpoint((200, completion("no json here")))
        with pytest.raises(ExtractionError, match=r"llama3\.1: no JSON object"):
            ask_for(Verdict, "p", system="s", llm=on(endpoint, monkeypatch))

    def test_a_truncated_reply_is_not_passed_off_as_finished(self, monkeypatch):
        endpoint = Endpoint((200, completion('{"word": "ok", "cou', finish="length")))
        with pytest.raises(ExtractionError, match="token budget"):
            ask_for(Verdict, "p", system="s", llm=on(endpoint, monkeypatch))

    def test_a_refusal_is_reported_as_one(self, monkeypatch):
        endpoint = Endpoint((200, completion("", refusal="I can't help with that.")))
        with pytest.raises(ExtractionError, match="declined"):
            ask_for(Verdict, "p", system="s", llm=on(endpoint, monkeypatch))


class TestAnAnswerWrappingAList:
    """An unenforced reply is searched for its answer, largest object first. Largest by the text it
    spans: ranked by key count, an item of the list outranked the one-key wrapper, and since the
    wrapper's list has a default, every interview came back with no questions."""

    REPLY = json.dumps(
        {
            "questions": [
                {"ask": "Which decision did you own?", "probes": "ownership", "because": "the lead role"},
                {"ask": "Which paper shows it?", "probes": "depth", "because": "14 publications"},
            ]
        }
    )

    def test_the_wrapper_is_tried_before_what_it_holds(self):
        from cvscan.llm import objects_in

        assert list(objects_in(self.REPLY)[0]) == ["questions"]

    def test_a_structured_answer_keeps_its_list(self, monkeypatch):
        from cvscan.interview.models import Questions

        monkeypatch.setenv("CVSCAN_SERVER_SIDE_SCHEMA", "false")
        endpoint = Endpoint((200, completion(f"Here is the interview:\n{self.REPLY}")))
        found = ask_for(Questions, "p", system="s", llm=on(endpoint, monkeypatch))
        assert [one.probes for one in found.questions] == ["ownership", "depth"]
        assert "response_format" not in endpoint.bodies[0]


class TestAnUnrelatedObjectInTheReply:
    """Span alone would rank an echoed example or an envelope ahead of the answer; a schema with
    defaults validates either as an empty answer. The object naming the schema's fields wins."""

    class Answer(BaseModel):
        answer: str = ""
        confidence: int = 0

    def ask(self, text, monkeypatch):
        monkeypatch.setenv("CVSCAN_SERVER_SIDE_SCHEMA", "false")
        endpoint = Endpoint((200, completion(text)))
        return ask_for(self.Answer, "p", system="s", llm=on(endpoint, monkeypatch))

    def test_a_longer_example_before_the_answer(self, monkeypatch):
        text = json.dumps({"example": "x" * 100}) + "\n" + json.dumps({"answer": "yes", "confidence": 1})
        assert self.ask(text, monkeypatch) == self.Answer(answer="yes", confidence=1)

    def test_an_item_repeating_its_wrappers_fields_does_not_displace_it(self, monkeypatch):
        class Item(BaseModel):
            questions: list[str]
            summary: str

        class Wrapped(BaseModel):
            questions: list[Item] = []
            summary: str = ""

        monkeypatch.setenv("CVSCAN_SERVER_SIDE_SCHEMA", "false")
        text = json.dumps({"questions": [{"questions": [], "summary": "item"}]})
        endpoint = Endpoint((200, completion(text)))
        found = ask_for(Wrapped, "p", system="s", llm=on(endpoint, monkeypatch))
        assert [one.summary for one in found.questions] == ["item"]

    def test_a_malformed_answer_is_not_masked_by_an_unrelated_object(self, monkeypatch):
        text = json.dumps({"answer": "yes", "confidence": "high"}) + "\n" + json.dumps({"ok": True})
        with pytest.raises(ExtractionError, match="did not match the schema"):
            self.ask(text, monkeypatch)

    def test_an_envelope_around_the_answer(self, monkeypatch):
        text = json.dumps({"result": {"answer": "yes", "confidence": 1}})
        assert self.ask(text, monkeypatch) == self.Answer(answer="yes", confidence=1)


class TestCredentials:
    def test_a_local_endpoint_needs_no_key_and_is_sent_none(self, monkeypatch):
        endpoint = Endpoint((200, completion("hello")))
        assert on(endpoint, monkeypatch, key=None).text(system="s", prompt="p") == "hello"
        assert "Authorization" not in endpoint.headers[0]

    def test_a_key_goes_as_a_bearer_token(self, monkeypatch):
        endpoint = Endpoint((200, completion("hello")))
        on(endpoint, monkeypatch, key="sk-test").text(system="s", prompt="p")
        assert endpoint.headers[0] == {"Authorization": "Bearer sk-test"}

    def test_a_refused_key_is_unavailable_and_names_the_setting(self, monkeypatch):
        endpoint = Endpoint((401, {"error": {"message": "Incorrect API key provided"}}))
        with pytest.raises(LLMUnavailable, match="CVSCAN_LLM_API_KEY") as raised:
            on(endpoint, monkeypatch, key="wrong").text(system="s", prompt="p")
        assert raised.value.credentials is True
        assert raised.value.status_code == 401

    def test_through_ask_for_it_is_one_sentence(self, monkeypatch):
        endpoint = Endpoint((401, {"error": "unauthorized"}))  # some servers send a bare string
        with pytest.raises(ExtractionError, match="no credentials accepted"):
            ask_for(Verdict, "p", system="s", llm=on(endpoint, monkeypatch))

    def test_an_unreachable_server_is_unavailable(self, monkeypatch):
        def down(*_args, **_kwargs):
            raise httpx.ConnectError("connection refused")

        monkeypatch.setattr(openai_chat.httpx, "post", down)
        llm = LLM(adapter=OpenAIChatAdapter(base_url=BASE), model="m")
        with pytest.raises(LLMUnavailable, match="could not reach"):
            llm.text(system="s", prompt="p")


class TestWhatAnEndpointDoesNotTake:
    def test_the_token_cap_falls_back_to_max_tokens_and_is_remembered(self, monkeypatch):
        refused = {"error": {"message": "Unrecognized request argument supplied: max_completion_tokens"}}
        endpoint = Endpoint((400, refused), (200, completion("one")), (200, completion("two")))
        llm = on(endpoint, monkeypatch)
        assert llm.text(system="s", prompt="p", max_tokens=99) == "one"
        assert endpoint.bodies[0]["max_completion_tokens"] == 99
        assert endpoint.bodies[1]["max_tokens"] == 99
        assert "max_completion_tokens" not in endpoint.bodies[1]
        llm.text(system="s", prompt="p", max_tokens=99)
        assert len(endpoint.bodies) == 3
        assert "max_tokens" in endpoint.bodies[2]

    def test_reasoning_effort_is_dropped_when_refused(self, monkeypatch):
        refused = {"error": {"message": "Unrecognized request argument supplied: reasoning_effort"}}
        endpoint = Endpoint((400, refused), (200, completion("fine")))
        llm = on(endpoint, monkeypatch)
        assert llm.text(system="s", prompt="p", effort="medium") == "fine"
        assert endpoint.bodies[0]["reasoning_effort"] == "medium"
        assert "reasoning_effort" not in endpoint.bodies[1]
        assert "effort" in llm.capabilities.refused_features

    def test_an_unrelated_rejection_is_raised_not_retried(self, monkeypatch):
        endpoint = Endpoint((400, {"error": {"message": "model 'nope' not found"}}))
        with pytest.raises(LLMRejected, match="not found"):
            on(endpoint, monkeypatch).text(system="s", prompt="p")
        assert len(endpoint.bodies) == 1


class TestPdfs:
    """Chat Completions has no PDF input these endpoints share, so a CV goes as its text layer."""

    def test_a_cv_with_a_text_layer_is_sent_as_text(self, monkeypatch, tmp_path):
        reply = json.dumps(json.loads(make_cv(full_name="Amina Rahman").model_dump_json(exclude_none=True)))
        endpoint = Endpoint((200, completion(reply)))
        extractor = LLMExtractor(llm=on(endpoint, monkeypatch))
        doc = make_doc(tmp_path, text="Amina Rahman, engineer at Acme. " * 20)
        assert extractor.extract(doc).full_name == "Amina Rahman"
        sent = endpoint.bodies[0]["messages"][1]["content"]
        assert isinstance(sent, str)
        assert "<cv>\nAmina Rahman, engineer at Acme." in sent

    def test_a_scan_with_no_text_layer_fails_without_a_request(self, monkeypatch, tmp_path):
        endpoint = Endpoint((200, completion("{}")))
        extractor = LLMExtractor(llm=on(endpoint, monkeypatch))
        with pytest.raises(ExtractionError, match="does not read PDFs"):
            extractor.extract(make_doc(tmp_path, text=""))
        assert endpoint.bodies == []


class TestConfiguration:
    def clear(self, monkeypatch):
        for name in (
            "CVSCAN_PROVIDER",
            "CVSCAN_MODEL",
            "CVSCAN_LLM_BASE_URL",
            "CVSCAN_LLM_API_KEY",
            "OPENAI_API_KEY",
            "ANTHROPIC_API_KEY",
            "ANTHROPIC_AUTH_TOKEN",
            "ANTHROPIC_FOUNDRY_API_KEY",
            "LLM_API_KEY",
        ):
            monkeypatch.delenv(name, raising=False)

    def test_a_base_url_selects_the_openai_compatible_provider(self, monkeypatch):
        self.clear(monkeypatch)
        monkeypatch.setenv("CVSCAN_LLM_BASE_URL", BASE)
        assert resolve_provider() is Provider.openai

    def test_an_explicit_provider_still_wins(self, monkeypatch):
        self.clear(monkeypatch)
        monkeypatch.setenv("CVSCAN_LLM_BASE_URL", BASE)
        monkeypatch.setenv("CVSCAN_PROVIDER", "anthropic")
        assert resolve_provider() is Provider.anthropic

    def test_existing_setups_resolve_as_before(self, monkeypatch):
        self.clear(monkeypatch)
        assert resolve_provider() is Provider.anthropic
        monkeypatch.setenv("ANTHROPIC_FOUNDRY_API_KEY", "k")
        assert resolve_provider() is Provider.foundry

    def test_the_adapter_reads_its_settings(self, monkeypatch):
        self.clear(monkeypatch)
        monkeypatch.setenv("CVSCAN_LLM_BASE_URL", "https://gateway.example/v1/chat/completions")
        monkeypatch.setenv("CVSCAN_LLM_API_KEY", "gw-key")
        made = build_adapter()
        assert isinstance(made, OpenAIChatAdapter)
        assert made.base_url == "https://gateway.example/v1"
        assert made.api_key == "gw-key"

    def test_openai_itself_is_the_default_endpoint(self, monkeypatch):
        self.clear(monkeypatch)
        monkeypatch.setenv("CVSCAN_PROVIDER", "openai")
        monkeypatch.setenv("OPENAI_API_KEY", "sk-openai")
        made = build_adapter()
        assert isinstance(made, OpenAIChatAdapter)
        assert made.base_url == "https://api.openai.com/v1"
        assert made.api_key == "sk-openai"

    def test_no_model_named_is_said_plainly(self, monkeypatch):
        """An OpenAI-compatible server serves whatever its operator loaded; there is no default."""
        self.clear(monkeypatch)
        monkeypatch.setenv("CVSCAN_LLM_BASE_URL", BASE)
        with pytest.raises(LLMUnavailable, match="CVSCAN_MODEL"):
            build_llm()
        with pytest.raises(ExtractionError, match="CVSCAN_MODEL"):
            build_extractor(Backend.llm)


class TestTheBackendsOldName:
    def test_claude_still_means_the_model_backend(self):
        assert Backend("claude") is Backend.llm
        assert Backend(" Claude ") is Backend.llm

    def test_from_the_environment_too(self, monkeypatch):
        monkeypatch.setenv("CVSCAN_BACKEND", "claude")
        assert configured_backend() is Backend.llm

    def test_a_typo_still_fails(self):
        with pytest.raises(ValueError):
            Backend("cluade")

    def test_on_the_command_line(self, tmp_path):
        from typer.testing import CliRunner

        from cvscan.cli import app

        result = CliRunner().invoke(
            app, ["ingest", "--backend", "claude", "--db", str(tmp_path / "x.db"), str(tmp_path / "none")]
        )
        assert "not one of" not in result.output
        result = CliRunner().invoke(app, ["ingest", "--backend", "cluade", str(tmp_path)])
        assert result.exit_code != 0
        assert "not one of auto, llm, sidecar" in result.output


class TestReviewFindings:
    def test_a_malformed_schema_is_not_remembered_as_unsupported(self, monkeypatch):
        invalid = {"error": {"message": "Invalid schema for response_format 'Verdict': bad keyword"}}
        endpoint = Endpoint((400, invalid), (200, completion('{"word": "ok", "count": 1}')))
        llm = on(endpoint, monkeypatch)
        assert llm.structured(Verdict, system="s", prompt="p").word == "ok"
        assert llm.capabilities.enforces(Verdict)  # the next call tries the schema again

    @pytest.mark.parametrize(
        "payload",
        [None, {"choices": "nonsense"}, {"choices": [{"message": "x"}]}, {"choices": [{"message": {"content": 123}}]}],
    )
    def test_a_reply_of_the_wrong_shape_is_a_bad_reply(self, monkeypatch, payload):
        endpoint = Endpoint((200, payload))
        with pytest.raises(LLMBadReply):
            on(endpoint, monkeypatch).text(system="s", prompt="p")

    def test_a_complexity_rejection_is_remembered_even_when_worded_as_invalid(self):
        message = "Invalid schema for response_format 'CV': compiled grammar is too large"
        assert openai_chat.schema_rejection(message) == "schema-unsupported"
        assert openai_chat.schema_rejection("Invalid schema for response_format 'CV': bad") == "schema-invalid"
        assert openai_chat.schema_rejection("response_format json_schema is not supported") == "schema-unsupported"

    def test_an_explicit_provider_brings_its_own_default_model(self, monkeypatch):
        for name in ("CVSCAN_PROVIDER", "CVSCAN_MODEL", "CVSCAN_LLM_BASE_URL"):
            monkeypatch.delenv(name, raising=False)
        monkeypatch.setenv("CVSCAN_OPENAI_ENDPOINT", "https://res.example/openai/v1")
        monkeypatch.setenv("CVSCAN_OPENAI_API_KEY", "k")
        assert build_llm(provider=Provider.azure_openai).model == "gpt-6.1-sol"
        with pytest.raises(LLMUnavailable, match="CVSCAN_MODEL"):
            build_llm(provider=Provider.openai)

    def test_each_schema_is_probed_one_request_at_a_time(self, monkeypatch):
        """A proven endpoint must still serialize the first request for a schema it has not seen."""
        import threading
        import time

        from cvscan.llm import Call, Reply

        class Rejecting:
            endpoint = "fake:probe"
            reads_pdf = False
            schema_enforcement = "try"
            credential_hint = ""

            def __init__(self):
                self.enforced = 0
                self.lock = threading.Lock()

            def send(self, call: Call) -> Reply:
                if call.schema is not None:
                    with self.lock:
                        self.enforced += 1
                    time.sleep(0.05)
                    raise LLMRejected("Schema is too complex.", reason="schema-unsupported")
                return Reply(text='{"word": "ok", "count": 1}')

        adapter = Rejecting()
        llm = LLM(adapter=adapter, model="m")
        llm.text(system="s", prompt="p")  # proves the endpoint
        threads = [threading.Thread(target=lambda: llm.structured(Verdict, system="s", prompt="p")) for _ in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert adapter.enforced == 1
