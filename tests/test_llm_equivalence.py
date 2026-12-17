"""The requests cvscan sends are the ones it sent before the provider-neutral `cvscan.llm` layer.

`tests/equivalence/capture_requests.py` runs every kind of model call (extraction of a text and of a
scanned CV with its assessment and questions; the typed judgements of interpret, focus, interview,
research and sourcing) under each provider setting against a fake transport, and records the HTTP
requests. `tests/data/llm_requests_baseline.json` holds the digest of that capture taken on the code
before the change (24ebcd3), retaken once since on purpose: hardening against CVs that try to steer
the model (os-inject) added a paragraph to the extraction, assessment and question prompts saying the
CV is data and not instructions, and the `addressed_to_screener` field to `ExtractedCV` -- so every
extraction request, and sourcing's, whose schema embeds `ExtractedCV`, changed by exactly those
insertions and nothing else (checked by diffing the full captures before and after). Byte-for-byte
the same requests, for the same calls:

- `anthropic`, `anthropic, schema refused` and `azure-openai` (the live deployment): every request.
- `foundry`: every extraction request. The typed judgements there differ on purpose: the old
  `ask_for` asked Foundry to enforce each schema even though Foundry's default, and the
  `CVSCAN_SERVER_SIDE_SCHEMA` setting, said not to; now they state the schema in the prompt, as
  extraction always did there. `test_foundry_judgements_state_the_schema` pins what they send.

A failure after an Anthropic SDK upgrade may be the SDK's own request format changing; rerun the
script on both versions to tell which.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from .equivalence.capture_requests import capture, digested

BASELINE = Path(__file__).parent / "data" / "llm_requests_baseline.json"
UNCHANGED = ("anthropic", "anthropic, schema refused", "azure-openai")


@pytest.fixture(scope="module")
def captured() -> dict:
    return capture()


@pytest.fixture(scope="module")
def baseline() -> dict:
    return json.loads(BASELINE.read_text(encoding="utf-8"))


@pytest.mark.parametrize("setting", UNCHANGED)
def test_every_request_is_unchanged(captured, baseline, setting):
    assert digested(captured)[setting] == baseline[setting]


def test_foundry_extraction_is_unchanged(captured, baseline):
    now = digested(captured)["foundry"]
    for call in ("extract+review text layer", "extract+review scanned"):
        assert now[call] == baseline["foundry"][call]


def test_foundry_judgements_state_the_schema(captured, baseline):
    for call, seen in captured["foundry"].items():
        if call.startswith("extract"):
            continue
        assert seen["outcome"] == "ok", call
        (request,) = seen["requests"]
        body = request["body"]
        assert "format" not in body.get("output_config", {}), call
        assert "Return only a JSON object matching this JSON Schema" in body["messages"][0]["content"], call
        # Everything else about the request is as it was.
        assert len(baseline["foundry"][call]["requests"]) == 1
        assert request["url"] == baseline["foundry"][call]["requests"][0]["url"]
