"""Synthetic tool target boundary tests.

Purpose:
    Check the Gateway target's dispatch and argument validation.

Responsibilities:
    - Exercise the document, catalogue, report search, SQL and graph contracts.
    - Keep Knowledge Base and Data API calls bounded and read-only.
    - Reject malformed arguments and untrusted tool names before fixture access.
"""

import hashlib
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from botocore.exceptions import ClientError

import corpus
import main
from main import lambda_handler

CLUSTER = "arn:aws:rds:eu-west-3:000000000000:cluster:investigation"
READER_SECRET = "arn:aws:secretsmanager:eu-west-3:000000000000:secret:reader"


@pytest.fixture(autouse=True)
def target_name(monkeypatch):
    monkeypatch.setenv("TOOL_TARGET_NAME", "demo")
    monkeypatch.setenv("KNOWLEDGE_BASE_ID", "KB12345678")
    monkeypatch.setenv("DATABASE_CLUSTER_ARN", CLUSTER)
    monkeypatch.setenv("DATABASE_SECRET_ARN", READER_SECRET)
    monkeypatch.setenv("DATABASE_NAME", "investigation")
    monkeypatch.setattr(main.time, "sleep", Mock())


@pytest.fixture
def aws(monkeypatch):
    clients = {"bedrock-agent-runtime": Mock(), "rds-data": Mock()}
    monkeypatch.setattr(main, "client", clients.__getitem__)
    return clients


def error(code):
    return ClientError({"Error": {"Code": code, "Message": "synthetic"}}, "Op")


def hit(uri, text="passage"):
    return {"content": {"text": text}, "location": {"s3Location": {"uri": uri}}}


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


# Fingerprints of the generated corpus; update them only for a reviewed corpus change.
CORPUS_SHA256 = {
    "build": "c5e734f648d57f63617096014e95e61466ff261568db4d9520a842a6b43e0864",
    "reports": "4176dfd50d73884a0dfc89d5e60f7823af585a31b651c7c3290ce3a8ab3f823e",
    "graph": "3c358b6df165a68a5f870b6bacbc07e93b5dbfa6863f322494386bc9b4dc155e",
}


# Verify the generators reproduce the reviewed corpus that live acceptance relies on.
@pytest.mark.parametrize("generator", sorted(CORPUS_SHA256))
def test_corpus_is_reproducible(generator):
    value = json.dumps(getattr(corpus, generator)(), sort_keys=True)
    assert hashlib.sha256(value.encode()).hexdigest() == CORPUS_SHA256[generator]


# Verify the corpus facts that the live X03 and X09 cases assert.
def test_corpus_acceptance_facts():
    events = {event[0]: event for event in corpus.build()["events"]}
    assert events["EV012"] == (
        "EV012",
        "S06",
        "E062",
        "P07",
        "2025-04-02",
        "sensor drift",
        "resolved",
        2150,
    )
    assert sorted(p[1] for p in corpus.EMPLOYEES if p[3] == "Reliability") == [
        "Chidi Okafor",
        "Farah Nasser",
        "Ines Duarte",
    ]
    assert "rep-ev012" in corpus.reports()
    # Monthly totals and report event lists rely on one event per site and month.
    months = [(event[1], event[4][:7]) for event in events.values()]
    assert len(months) == len(set(months))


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
        ("trace_relationships", {"entity_id": ["S01"]}),
    ],
)
def test_investigation_argument_refusals(name, event):
    with pytest.raises(ValueError, match="^Invalid tool request$"):
        call(name, event)


# Verify an unknown or malformed entity ID returns a correctable error to the model.
@pytest.mark.parametrize("entity_id", ["../etc", "UNKNOWN", "Reliability team"])
def test_trace_unknown_entity(entity_id):
    assert call("trace_relationships", {"entity_id": entity_id}) == {
        "error": "invalid_request",
        "hint": main.HINTS["trace_relationships"],
    }


# Verify report search queries the Knowledge Base and cites only corpus report IDs.
def test_search_reports(aws):
    aws["bedrock-agent-runtime"].retrieve.return_value = {
        "retrievalResults": [
            hit("s3://bucket/reports/rep-ev001.txt", "x" * 3000),
            hit("s3://bucket/reports/rep-unknown.txt"),
            hit("s3://bucket/other/rep-ev002.txt"),
            hit("s3://bucket/reports/rep-s01-2025-01.txt"),
            hit("s3://bucket/reports/rep-ev003.txt"),
        ]
    }
    result = call("search_reports", {"query": "Aurora inverter drift"})
    aws["bedrock-agent-runtime"].retrieve.assert_called_once_with(
        knowledgeBaseId="KB12345678",
        retrievalQuery={"text": "Aurora inverter drift"},
        retrievalConfiguration={"vectorSearchConfiguration": {"numberOfResults": 3}},
    )
    assert result["query"] == "Aurora inverter drift"
    assert [item["source_id"] for item in result["results"]] == ["rep-ev001"]
    assert result["results"][0]["title"] == "Maintenance report EV001"
    assert len(result["results"][0]["passage"]) == 2000


# Verify SQL runs as the reader secret with a row cap and typed values.
def test_query_employees(aws):
    aws["rds-data"].execute_statement.return_value = {
        "columnMetadata": [
            {"label": "name"},
            {"label": "kwh"},
            {"label": "x"},
            {"label": "y"},
            {"label": "z"},
        ],
        "records": [
            [
                {"stringValue": "Alma Reyes"},
                {"longValue": 12},
                {"doubleValue": 1.5},
                {"booleanValue": True},
                {"isNull": True},
            ]
        ],
    }
    result = call("query_employees", {"sql": " SELECT name FROM employees; "})
    assert result == {
        "columns": ["name", "kwh", "x", "y", "z"],
        "rows": [["Alma Reyes", 12, 1.5, True, None]],
    }
    aws["rds-data"].execute_statement.assert_called_once_with(
        resourceArn=CLUSTER,
        secretArn=READER_SECRET,
        database="investigation",
        sql="SELECT * FROM (SELECT name FROM employees) AS result LIMIT 51",
        includeResultMetadata=True,
    )
    assert call("query_employees", {"sql": "WITH t AS (SELECT 1) SELECT * FROM t"})[
        "rows"
    ] == [["Alma Reyes", 12, 1.5, True, None]]


# Verify results are capped at fifty rows and flagged.
def test_query_row_limit(aws):
    aws["rds-data"].execute_statement.return_value = {
        "columnMetadata": [{"label": "n"}],
        "records": [[{"longValue": n}] for n in range(51)],
    }
    result = call("query_employees", {"sql": "SELECT n FROM readings"})
    assert len(result["rows"]) == 50 and result["truncated"] is True


# Verify the Data API is retried while Aurora resumes from auto-pause, then gives up.
def test_query_resumes_paused_database(aws):
    ok = {"columnMetadata": [{"label": "n"}], "records": []}
    aws["rds-data"].execute_statement.side_effect = [
        error("DatabaseResumingException"),
        ok,
    ]
    assert call("query_employees", {"sql": "SELECT 1"})["rows"] == []
    main.time.sleep.assert_called_once_with(main.RESUME_DELAY)
    aws["rds-data"].execute_statement.side_effect = error("DatabaseResumingException")
    aws["rds-data"].execute_statement.reset_mock()
    # An unavailable database is a service failure, not a query the model can fix.
    with pytest.raises(ClientError):
        call("query_employees", {"sql": "SELECT 1"})
    assert aws["rds-data"].execute_statement.call_count == 5


# Verify SQL errors and unknown value types return a correctable error to the model.
@pytest.mark.parametrize(
    "side_effect,reply",
    [
        (error("BadRequestException"), None),
        (error("DatabaseErrorException"), None),
        (None, {"columnMetadata": [{"label": "n"}], "records": [[{"arrayValue": {}}]]}),
    ],
)
def test_query_failures(aws, side_effect, reply):
    aws["rds-data"].execute_statement.side_effect = side_effect
    aws["rds-data"].execute_statement.return_value = reply
    assert call("query_employees", {"sql": "SELECT 1"}) == {
        "error": "invalid_request",
        "hint": main.HINTS["query_employees"],
    }


# Verify other Data API failures still fail the call.
def test_query_service_failure(aws):
    aws["rds-data"].execute_statement.side_effect = error("ForbiddenException")
    with pytest.raises(ClientError):
        call("query_employees", {"sql": "SELECT 1"})


# Verify writes, multiple statements and non-SELECT statements never reach the database.
@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM events",
        "INSERT INTO sites VALUES ('X','x','solar','n')",
        "DROP TABLE events",
        "SELECT 1; DELETE FROM events",
        "SET default_transaction_read_only = off",
        "   ",
        "x" * 501,
    ],
)
def test_query_refusals(aws, sql):
    if sql.strip() and len(sql) <= 500:
        assert call("query_employees", {"sql": sql}) == {
            "error": "invalid_request",
            "hint": main.HINTS["query_employees"],
        }
    else:
        with pytest.raises(ValueError, match="^Invalid tool request$"):
            call("query_employees", {"sql": sql})
    aws["rds-data"].execute_statement.assert_not_called()


# Verify the AWS clients are created once per service.
def test_client_cache(monkeypatch):
    factory = Mock(side_effect=lambda name: object())
    monkeypatch.setattr(main.boto3, "client", factory)
    main.client.cache_clear()
    assert main.client("rds-data") is main.client("rds-data")
    factory.assert_called_once_with("rds-data")
    main.client.cache_clear()


# Verify relationship results carry the exact entity, type and label of every neighbor.
def test_trace_result_shape():
    result = call("trace_relationships", {"entity_id": "EV001"})
    assert set(result) == {"entity_id", "type", "label", "neighbors"}
    assert result["entity_id"] == "EV001"
    assert result["label"] == "Maintenance event EV001"
    assert result["neighbors"] == [
        {
            "relation": relation,
            "entity_id": other,
            "type": corpus.label(other)[0],
            "label": corpus.label(other)[1],
        }
        for relation, other in corpus.EDGES["EV001"][: main.MAX_NEIGHBORS]
    ]


# Verify each entity kind is labelled with its own type and display name.
def test_corpus_labels():
    site, person = corpus.SITES[0], corpus.EMPLOYEES[0]
    assert corpus.label(site[0]) == ("site", site[1])
    assert corpus.label(person[0]) == ("employee", person[1])


# Verify arguments at their length limit are accepted and one past it is refused.
def test_argument_length_limits(aws):
    aws["bedrock-agent-runtime"].retrieve.return_value = {"retrievalResults": []}
    assert call("search_reports", {"query": "x" * 200})["results"] == []
    with pytest.raises(ValueError, match="^Invalid tool request$"):
        call("trace_relationships", {"entity_id": "A" * 41})


# Verify a hint is chosen by tool name even when the target name contains the separator.
def test_hint_uses_tool_name(monkeypatch):
    monkeypatch.setenv("TOOL_TARGET_NAME", "demo___x")
    result = lambda_handler(
        {"entity_id": "UNKNOWN"}, context("demo___x___trace_relationships")
    )
    assert result["hint"] == main.HINTS["trace_relationships"]


# Verify an ignored hit does not hide later valid report hits.
def test_search_skips_unknown_hits(aws):
    aws["bedrock-agent-runtime"].retrieve.return_value = {
        "retrievalResults": [
            hit("s3://bucket/reports/rep-unknown.txt"),
            hit("s3://bucket/reports/rep-ev001.txt"),
        ]
    }
    results = call("search_reports", {"query": "inverter"})["results"]
    assert [item["source_id"] for item in results] == ["rep-ev001"]


# Verify SQL ending in a letter keeps it, a result without records is empty, and fifty rows are not truncated.
def test_query_edges(aws):
    aws["rds-data"].execute_statement.return_value = {
        "columnMetadata": [{"label": "X"}]
    }
    assert call("query_employees", {"sql": "SELECT 1 AS X;"}) == {
        "columns": ["X"],
        "rows": [],
    }
    assert (
        aws["rds-data"].execute_statement.call_args.kwargs["sql"]
        == "SELECT * FROM (SELECT 1 AS X) AS result LIMIT 51"
    )
    aws["rds-data"].execute_statement.return_value = {
        "columnMetadata": [{"label": "n"}],
        "records": [[{"longValue": n}] for n in range(50)],
    }
    assert "truncated" not in call("query_employees", {"sql": "SELECT n FROM readings"})
