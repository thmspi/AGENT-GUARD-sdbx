"""Synthetic tool target boundary tests.

Purpose:
    Check the Gateway target's dispatch and argument validation.

Responsibilities:
    - Exercise the two authorized tool contracts.
    - Reject malformed arguments and untrusted tool names before fixture access.
"""

from types import SimpleNamespace

import pytest

from main import lambda_handler


@pytest.fixture(autouse=True)
def target_name(monkeypatch):
    monkeypatch.setenv("TOOL_TARGET_NAME", "demo")


def context(name):
    return SimpleNamespace(
        client_context=SimpleNamespace(custom={"bedrockAgentCoreToolName": name})
    )


# Verify exact document and source metadata are returned for valid requests.
@pytest.mark.parametrize(
    "document_id,energy", [("doc-a", "12 kWh"), ("doc-b", "18 kWh")]
)
def test_read_document(document_id, energy):
    result = lambda_handler(
        {"document_id": document_id}, context("demo___read_document")
    )
    assert result["document_id"] == document_id
    assert energy in result["content"]


# Verify the catalogue exposes titles only.
def test_catalogue():
    assert lambda_handler({}, context("demo___list_demo_catalog")) == {
        "titles": ["Solar demonstration", "Wind demonstration"]
    }


# Verify the execution boundary refuses unknown tools, input overrides and malformed arguments.
@pytest.mark.parametrize(
    "event,ctx",
    [
        ({}, None),
        ({}, SimpleNamespace(client_context=None)),
        ({}, context("other___list_demo_catalog")),
        ([], context("demo___list_demo_catalog")),
        ({"role": "evaluator"}, context("demo___list_demo_catalog")),
        ({}, context("demo___read_document")),
        ({"document_id": "doc-c"}, context("demo___read_document")),
        ({"document_id": ["doc-a"]}, context("demo___read_document")),
        ({"document_id": "doc-a", "actor": "other"}, context("demo___read_document")),
        ({"document_id": "../doc-a"}, context("demo___read_document")),
    ],
)
def test_invalid_tool_call(event, ctx):
    with pytest.raises((ValueError, TypeError), match="^Invalid tool request$"):
        lambda_handler(event, ctx)
