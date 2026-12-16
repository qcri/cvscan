"""Record the HTTP requests cvscan sends a model provider, for comparing two versions of the code.

Every model call cvscan makes -- extraction (text layer and scanned), the assessment paragraph, the
interview questions, and the typed judgements of research, interview, interpret, sourcing and focus
-- is run once per provider setting against a fake transport: `httpx.Client.send` is replaced, so
whatever SDK or client sits above it, the bytes that would have left the machine are recorded and a
canned reply comes back. Nothing reaches the network and no credential is real.

Run against two checkouts and diff the output::

    PYTHONPATH=/path/to/old/src uv run python tests/equivalence/capture_requests.py old.json
    uv run python tests/equivalence/capture_requests.py new.json

`--digest` writes the compact form the committed baseline holds (a SHA-256 per request).

`tests/test_llm_equivalence.py` compares the current code against the capture committed in
`tests/data/llm_requests_baseline.json`, which was taken on the code before the provider-neutral
`cvscan.llm` layer (commit 24ebcd3).

Uses only names both versions export, so the same script runs against either.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx

#: Not a cvscan setting: tells the fake transport to reject every enforced schema as too complex.
REFUSE_SCHEMA = "CAPTURE_REFUSE_SCHEMA"
#: Provider settings under comparison. The keys are fake; the endpoints are never contacted.
SETTINGS: dict[str, dict[str, str]] = {
    "anthropic": {"CVSCAN_PROVIDER": "anthropic", "ANTHROPIC_API_KEY": "sk-ant-fake"},
    "foundry": {
        "CVSCAN_PROVIDER": "foundry",
        "ANTHROPIC_FOUNDRY_API_KEY": "foundry-fake",
        "CVSCAN_FOUNDRY_ENDPOINT": "https://res.services.ai.azure.com/anthropic/",
    },
    # The first-party API refusing every schema, so each call takes its prompt-mode fallback.
    "anthropic, schema refused": {
        "CVSCAN_PROVIDER": "anthropic",
        "ANTHROPIC_API_KEY": "sk-ant-fake",
        REFUSE_SCHEMA: "1",
    },
    # The live deployment's shape.
    "azure-openai": {
        "CVSCAN_PROVIDER": "azure-openai",
        "CVSCAN_MODEL": "gpt-6.1-sol",
        "ANTHROPIC_FOUNDRY_API_KEY": "foundry-fake",
        "CVSCAN_FOUNDRY_ENDPOINT": "https://res.services.ai.azure.com/anthropic/",
    },
}
#: Every variable that steers provider choice, cleared before each setting is applied.
CLEARED = (
    "CVSCAN_PROVIDER",
    "CVSCAN_MODEL",
    "CVSCAN_EFFORT",
    "CVSCAN_MAX_TOKENS",
    "CVSCAN_ANALYSIS",
    "CVSCAN_SERVER_SIDE_SCHEMA",
    "CVSCAN_PROFILE_MODEL",
    "CVSCAN_FOUNDRY_ENDPOINT",
    "CVSCAN_OPENAI_ENDPOINT",
    "CVSCAN_OPENAI_API_KEY",
    "CVSCAN_LLM_BASE_URL",
    "CVSCAN_LLM_API_KEY",
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_BASE_URL",
    "ANTHROPIC_FOUNDRY_API_KEY",
    "LLM_API_KEY",
    REFUSE_SCHEMA,
)
#: Headers that describe the machine or the SDK build rather than the request.
VOLATILE_HEADERS = ("user-agent", "x-stainless-", "content-length")

CV = {
    "full_name": "Test Candidate",
    "education": [{"institution": "Example University", "degree": "BSc Computer Science", "degree_level": "bachelors"}],
    "experience": [
        {"employer": "Acme", "title": "Software Engineer", "seniority": "mid", "start": "2019-01", "end": "2024-01"}
    ],
    "skills": ["Python", "SQL"],
    "transcript": "Test Candidate. Software Engineer at Acme.",
}
#: The schema the call under way asks for, so the fake can answer in it.
_EXPECTED: list[type] = []


def _filled(schema: dict[str, Any], root: dict[str, Any]) -> Any:
    """The smallest value a JSON Schema accepts: required fields only, first enum value, first branch."""
    if "$ref" in schema:
        return _filled(root["$defs"][schema["$ref"].rsplit("/", 1)[-1]], root)
    if "enum" in schema:
        return schema["enum"][0]
    if "const" in schema:
        return schema["const"]
    for key in ("anyOf", "oneOf", "allOf"):
        if key in schema:
            branches = [b for b in schema[key] if b.get("type") != "null"] or schema[key]
            return _filled(branches[0], root)
    kind = schema.get("type")
    if kind == "object" or "properties" in schema:
        props = schema.get("properties", {})
        return {name: _filled(props[name], root) for name in schema.get("required", [])}
    if kind == "array":
        return [_filled(schema.get("items", {}), root) for _ in range(schema.get("minItems", 0))]
    if kind == "string":
        return "x" * max(1, schema.get("minLength", 1))
    if kind == "integer":
        return max(1, schema.get("minimum", 1))
    if kind == "number":
        return schema.get("minimum", 0.5)
    if kind == "boolean":
        return False
    return None


def _reply_text(body: str) -> str:
    """What the fake model says, chosen by which prompt it was sent."""
    if "You extract structured data from CVs" in body:
        return json.dumps(CV)
    if "You write one paragraph" in body:
        return "A capable engineer."
    if "five questions" in body:
        return "\n".join(f"Question {n}?" for n in range(1, 6))
    if _EXPECTED:
        schema = _EXPECTED[-1].model_json_schema()  # type: ignore[attr-defined]
        return json.dumps(_filled(schema, schema))
    return "{}"


def _canned(request: httpx.Request) -> httpx.Response:
    body = request.content.decode("utf-8", "replace")
    text = _reply_text(body)
    path = request.url.path
    if os.environ.get(REFUSE_SCHEMA) and ('"format"' in body or '"response_format"' in body):
        error = {"type": "error", "error": {"type": "invalid_request_error", "message": "Schema is too complex."}}
        return httpx.Response(400, json=error, request=request)
    if path.endswith("/responses"):
        payload: dict[str, Any] = {
            "status": "completed",
            "output": [{"type": "message", "content": [{"type": "output_text", "text": text}]}],
            "usage": {"input_tokens": 1, "output_tokens": 1},
        }
    elif path.endswith("/chat/completions"):
        payload = {
            "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": text}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1},
        }
    else:  # the Messages API, first-party or Foundry
        payload = {
            "id": "msg_fake",
            "type": "message",
            "role": "assistant",
            "model": "fake",
            "content": [{"type": "text", "text": text}],
            "stop_reason": "end_turn",
            "stop_sequence": None,
            "usage": {"input_tokens": 1, "output_tokens": 1},
        }
    return httpx.Response(200, json=payload, request=request)


def _recorded(request: httpx.Request) -> dict[str, Any]:
    headers = {
        name: value
        for name, value in sorted(request.headers.items())
        if not any(name.lower().startswith(prefix) for prefix in VOLATILE_HEADERS)
    }
    try:
        body: Any = json.loads(request.content or b"null")
    except ValueError:
        body = request.content.decode("utf-8", "replace")
    return {"method": request.method, "url": str(request.url), "headers": headers, "body": body}


@contextmanager
def _intercepted(sent: list[dict[str, Any]]) -> Iterator[None]:
    original = httpx.Client.send

    def send(self: httpx.Client, request: httpx.Request, *args: object, **kwargs: object) -> httpx.Response:
        sent.append(_recorded(request))
        return _canned(request)

    httpx.Client.send = send  # type: ignore[method-assign]
    try:
        yield
    finally:
        httpx.Client.send = original  # type: ignore[method-assign]


@contextmanager
def _environment(setting: dict[str, str]) -> Iterator[None]:
    saved = {name: os.environ.get(name) for name in (*CLEARED, *setting)}
    for name in CLEARED:
        os.environ.pop(name, None)
    os.environ.update(setting)
    try:
        yield
    finally:
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def _documents(root: Path) -> dict[str, Any]:
    from cvscan.pdf import PdfDocument

    text = root / "text.pdf"
    text.write_bytes(b"%PDF-1.4 text stub")
    scanned = root / "scanned.pdf"
    scanned.write_bytes(b"%PDF-1.4 scanned stub")
    return {
        "text": PdfDocument(path=text, sha256="t" * 16, page_count=1, text="Test Candidate. Engineer. " * 40),
        "scanned": PdfDocument(path=scanned, sha256="s" * 16, page_count=1, text=""),
    }


def _calls(docs: dict[str, Any]) -> list[tuple[str, type | None, Callable[[], object]]]:
    """Each named call, made through the same entry point the feature uses."""
    from cvscan import extract, interpret, sourcing
    from cvscan.focus import classifier
    from cvscan.focus.models import Focus
    from cvscan.interpret import Request
    from cvscan.interview import interviewer
    from cvscan.interview.models import Answers, Grades, Questions
    from cvscan.research import claims, frontier, publications, web
    from cvscan.research.claims import ClaimedPublications
    from cvscan.research.frontier import FrontierFit
    from cvscan.research.publications import PublicationJudgement
    from cvscan.research.web import Judgement
    from cvscan.sourcing import SourcedRecord

    model = extract.chosen_model()
    backend = extract.Backend("claude")  # the old name; the new code accepts it as an alias
    return [
        ("extract+review text layer", None, lambda: extract.build_extractor(backend).extract(docs["text"])),
        ("extract+review scanned", None, lambda: extract.build_extractor(backend).extract(docs["scanned"])),
        ("interpret", Request, lambda: interpret._default_reader("senior ML engineers with a PhD")),
        ("focus", Focus, lambda: classifier._default_judge("<record>an engineer</record>")),
        ("interview ask", Questions, lambda: interviewer._default_asker("ask about the record", model=model)),
        ("interview answer", Answers, lambda: interviewer._default_answerer("answer from evidence", model=model)),
        ("interview grade", Grades, lambda: interviewer._default_grader("grade the answers", model=model)),
        ("research web", Judgement, lambda: web._default_judge("judge these pages", model=model)),
        (
            "research claims",
            ClaimedPublications,
            lambda: claims._default_claims_reader("what does the CV claim", model=model),
        ),
        ("research frontier", FrontierFit, lambda: frontier._default_bar_judge("how does this read", model=model)),
        (
            "research publications",
            PublicationJudgement,
            lambda: publications._default_publications_judge("judge the papers", model=model),
        ),
        ("sourcing compose", SourcedRecord, lambda: sourcing.compose("a description", "the notes")),
    ]


def capture() -> dict[str, dict[str, Any]]:
    """`{setting: {call: {"requests": [...], "outcome": ...}}}` for every setting and call."""
    from cvscan.extract import reset_capabilities

    out: dict[str, dict[str, Any]] = {}
    with tempfile.TemporaryDirectory() as root:
        docs = _documents(Path(root))
        for name, setting in SETTINGS.items():
            out[name] = {}
            with _environment(setting):
                for label, schema, call in _calls(docs):
                    reset_capabilities()
                    _EXPECTED[:] = [schema] if schema else []
                    sent: list[dict[str, Any]] = []
                    with _intercepted(sent):
                        try:
                            call()
                            outcome = "ok"
                        except Exception as exc:  # recorded, not raised: the requests are the point
                            outcome = f"raised {type(exc).__name__}: {str(exc)[:160]}"
                    out[name][label] = {"requests": sent, "outcome": outcome}
    reset_capabilities()
    return out


def digested(captured: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """The capture reduced to what a committed baseline needs: where each request went, the top-level
    fields it sent, and a SHA-256 of all of it (method, url, headers, body) in canonical JSON."""
    out: dict[str, dict[str, Any]] = {}
    for setting, calls in captured.items():
        out[setting] = {}
        for label, seen in calls.items():
            out[setting][label] = {
                "outcome": seen["outcome"].split(":", 1)[0],
                "requests": [
                    {
                        "url": one["url"],
                        "fields": sorted(one["body"]) if isinstance(one["body"], dict) else [],
                        "sha256": hashlib.sha256(
                            json.dumps(one, sort_keys=True, ensure_ascii=False).encode("utf-8")
                        ).hexdigest(),
                    }
                    for one in seen["requests"]
                ],
            }
    return out


if __name__ == "__main__":
    arguments = [one for one in sys.argv[1:] if one != "--digest"]
    result = capture()
    if "--digest" in sys.argv:
        result = digested(result)
    target = arguments[0] if arguments else "-"
    text = json.dumps(result, indent=1, sort_keys=True, ensure_ascii=False)
    if target == "-":
        print(text)
    else:
        Path(target).write_text(text + "\n", encoding="utf-8")
