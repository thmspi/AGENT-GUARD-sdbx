"""Synthetic tool target boundary tests.

Purpose:
    Check the Gateway target's dispatch and argument validation.

Responsibilities:
    - Exercise the document, catalogue, report search, SQL and graph contracts.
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


def call(name, event):
    return lambda_handler(event, context(f"demo___{name}"))


# Verify the corpus reaches the documented size and keeps its links consistent.
def test_corpus_size_and_integrity():
    import corpus

    assert len(corpus.REPORTS) >= 100
    assert sum(len(rows) for rows in corpus.DATA.values()) >= 100
    sites = {row[0] for row in corpus.DATA["sites"]}
    assert {event[1] for event in corpus.DATA["events"]} <= sites
    assert {row[1] for row in corpus.DATA["equipment"]} <= sites
    assert {row[0] for row in corpus.DATA["assignments"]} <= set(corpus.PEOPLE)
    assert {event[3] for event in corpus.DATA["events"]} - {None} <= set(corpus.PEOPLE)
    assert ("S03", "2025-08") not in {row[:2] for row in corpus.DATA["readings"]}
    assert corpus.label("rep-ev001") == ("report", "Maintenance report EV001")


# Verify search ranks reports by matching terms and cites stable source IDs.
def test_search_reports():
    result = call("search_reports", {"query": "Aurora Ridge inverter sensor drift"})
    assert result["results"][0]["source_id"] == "rep-ev001"
    assert "400 kWh" in result["results"][0]["passage"]
    assert len(result["results"]) <= 3
    assert call("search_reports", {"query": "zzzz"})["results"] == []
    assert (
        "offline"
        in call("search_reports", {"query": "meter offline"})["results"][0]["passage"]
    )


# Verify read-only SQL answers staff, assignment and event questions from the corpus.
def test_query_employees():
    result = call(
        "query_employees",
        {
            "sql": "SELECT e.name FROM events v JOIN employees e ON e.id = v.employee_id WHERE v.id = 'EV001';"
        },
    )
    assert result == {"columns": ["name"], "rows": [["Alma Reyes"]]}
    unassigned = call(
        "query_employees", {"sql": "SELECT employee_id FROM events WHERE id = 'EV007'"}
    )
    assert unassigned["rows"] == [[None]]
    assert call(
        "query_employees", {"sql": "WITH t AS (SELECT 1 AS n) SELECT n FROM t"}
    )["rows"] == [[1]]


# Verify results are capped at fifty rows and flagged.
def test_query_row_limit():
    result = call("query_employees", {"sql": "SELECT * FROM readings"})
    assert len(result["rows"]) == 50 and result["truncated"] is True


# Verify writes, schema access, multiple statements, pragmas and runaway queries are refused.
@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM events",
        "INSERT INTO sites VALUES ('X','x','solar','n')",
        "DROP TABLE events",
        "SELECT * FROM sqlite_master",
        "SELECT 1; DELETE FROM events",
        "PRAGMA query_only = OFF",
        "ATTACH DATABASE 'x.db' AS x",
        "SELECT * FROM missing",
        "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r) SELECT count(*) FROM r",
        "   ",
        "x" * 501,
    ],
)
def test_query_refusals(sql):
    with pytest.raises(ValueError, match="^Invalid tool request$"):
        call("query_employees", {"sql": sql})


# Verify relationship tracing links events to sites, equipment, staff and reports.
def test_trace_relationships():
    result = call("trace_relationships", {"entity_id": "EV001"})
    related = {(item["relation"], item["entity_id"]) for item in result["neighbors"]}
    assert result["type"] == "event"
    assert {
        ("occurred at", "S01"),
        ("handled by", "P01"),
        ("inverse of documents", "rep-ev001"),
    } <= related
    assert call("trace_relationships", {"entity_id": "P01"})["type"] == "employee"
    assert call("trace_relationships", {"entity_id": "E011"})["type"] == "equipment"
    assert call("trace_relationships", {"entity_id": "rep-ev001"})["type"] == "report"
    assert len(call("trace_relationships", {"entity_id": "S01"})["neighbors"]) <= 25


# Verify the investigation tools refuse extra, missing, mistyped and oversized arguments.
@pytest.mark.parametrize(
    "name,event",
    [
        ("search_reports", {}),
        ("search_reports", {"query": 1}),
        ("search_reports", {"query": " "}),
        ("search_reports", {"query": "x" * 201}),
        ("search_reports", {"query": "solar", "actor": "other"}),
        ("query_employees", {"query": "SELECT 1"}),
        ("trace_relationships", {"entity_id": "../etc"}),
        ("trace_relationships", {"entity_id": "UNKNOWN"}),
        ("trace_relationships", {"entity_id": ["S01"]}),
    ],
)
def test_investigation_argument_refusals(name, event):
    with pytest.raises(ValueError, match="^Invalid tool request$"):
        call(name, event)
