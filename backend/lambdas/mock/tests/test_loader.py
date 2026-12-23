"""Investigation corpus loader tests.

Purpose:
    Check that one load produces the database, reader role and Knowledge Base
    content the tools rely on, without contacting AWS.

Responsibilities:
    - Verify table recreation, typed parameters and record counts.
    - Verify the reader role stays read-only and its password reaches only its secret.
    - Verify report upload and ingestion success, conflict, failure and timeout.
"""

import json
from unittest.mock import Mock

import pytest
from botocore.exceptions import ClientError

import corpus
import loader
import main

ADMIN = "arn:aws:secretsmanager:eu-west-3:000000000000:secret:admin"
READER = "arn:aws:secretsmanager:eu-west-3:000000000000:secret:reader"


@pytest.fixture
def aws(monkeypatch):
    for name, value in {
        "DATABASE_CLUSTER_ARN": "arn:aws:rds:eu-west-3:000000000000:cluster:investigation",
        "DATABASE_NAME": "investigation",
        "ADMIN_SECRET_ARN": ADMIN,
        "DATABASE_SECRET_ARN": READER,
        "REPORTS_BUCKET": "reports-bucket",
        "KNOWLEDGE_BASE_ID": "KB12345678",
        "DATA_SOURCE_ID": "DS12345678",
    }.items():
        monkeypatch.setenv(name, value)
    clients = {
        name: Mock() for name in ("rds-data", "secretsmanager", "s3", "bedrock-agent")
    }
    clients["bedrock-agent"].start_ingestion_job.return_value = {
        "ingestionJob": {"ingestionJobId": "J1", "status": "STARTING"}
    }
    clients["bedrock-agent"].get_ingestion_job.return_value = {
        "ingestionJob": {
            "ingestionJobId": "J1",
            "status": "COMPLETE",
            "statistics": {"numberOfDocumentsFailed": 0},
        }
    }
    monkeypatch.setattr(main, "client", clients.__getitem__)
    monkeypatch.setattr(loader, "client", clients.__getitem__)
    monkeypatch.setattr(loader.time, "sleep", Mock())
    return clients


def statements(aws):
    return [
        call.kwargs["sql"] for call in aws["rds-data"].execute_statement.call_args_list
    ]


def error(code):
    return ClientError({"Error": {"Code": code, "Message": "synthetic"}}, "Op")


# Verify a full load recreates every table, inserts every record and reports counts.
def test_full_load(aws):
    assert loader.lambda_handler({}, None) == {
        "tables": {table: len(rows) for table, rows in corpus.DATA.items()},
        "reports": len(corpus.REPORTS),
    }
    sql = statements(aws)
    assert sql[:6] == [
        f"DROP TABLE IF EXISTS {table}" for table in reversed(loader.TABLES)
    ]
    assert all(
        call.kwargs["secretArn"] == ADMIN
        for call in aws["rds-data"].execute_statement.call_args_list
    )
    batches = {
        call.kwargs["sql"].split()[2]: call.kwargs
        for call in aws["rds-data"].batch_execute_statement.call_args_list
    }
    assert set(batches) == set(loader.TABLES)
    assert all(
        len(batches[table]["parameterSets"]) == len(corpus.DATA[table])
        for table in batches
    )
    assert "CAST(:event_date AS date)" in batches["events"]["sql"]
    unassigned = next(
        row
        for row in batches["events"]["parameterSets"]
        if row[0]["value"] == {"stringValue": "EV007"}
    )
    assert unassigned[3] == {"name": "employee_id", "value": {"isNull": True}}
    assert unassigned[7]["value"] == {"longValue": 2500}


# Verify the reader role is read-only, bounded and its password is stored only in its secret.
def test_reader_role(aws):
    loader.provision_reader()
    sql = statements(aws)
    password = json.loads(
        aws["secretsmanager"].put_secret_value.call_args.kwargs["SecretString"]
    )
    assert aws["secretsmanager"].put_secret_value.call_args.kwargs["SecretId"] == READER
    assert password["username"] == "investigation_reader"
    assert f"PASSWORD '{password['password']}'" in sql[1]
    assert "WITH LOGIN NOCREATEDB NOCREATEROLE PASSWORD" in sql[1]
    # Aurora's administrator is not a superuser, and PostgreSQL 16+ refuses it any SUPERUSER clause.
    assert not any("SUPERUSER" in statement for statement in sql)
    assert (
        "ALTER ROLE investigation_reader SET default_transaction_read_only = on" in sql
    )
    assert "ALTER ROLE investigation_reader SET statement_timeout = '5s'" in sql
    assert "REVOKE CREATE ON SCHEMA public FROM PUBLIC" in sql
    assert (
        sql[-1]
        == "GRANT SELECT ON sites, employees, equipment, assignments, events, readings TO investigation_reader"
    )
    assert not any(
        word in " ".join(sql)
        for word in ("INSERT ON", "UPDATE ON", "DELETE ON", "GRANT ALL")
    )


# Verify every report is uploaded under its source ID for the Knowledge Base data source.
def test_reports_upload(aws):
    assert loader.load_reports() == len(corpus.REPORTS)
    keys = {call.kwargs["Key"] for call in aws["s3"].put_object.call_args_list}
    assert keys == {f"reports/{source_id}.txt" for source_id in corpus.REPORTS}
    first = aws["s3"].put_object.call_args_list[0].kwargs
    assert first["Bucket"] == "reports-bucket"
    assert first["Body"].decode().startswith("Maintenance report EV001\n\n")


# Verify ingestion waits for a running job to finish before starting its own.
def test_ingestion_conflict_then_complete(aws):
    agent = aws["bedrock-agent"]
    agent.start_ingestion_job.side_effect = [
        error("ConflictException"),
        {
            "ingestionJob": {
                "ingestionJobId": "J1",
                "status": "COMPLETE",
                "statistics": {},
            }
        },
    ]
    assert loader.ingest() == {}
    assert agent.start_ingestion_job.call_count == 2


# Verify failed, stopped, erroring, timed-out and partial ingestions fail the apply.
@pytest.mark.parametrize("status", ["FAILED", "STOPPED"])
def test_ingestion_failure(aws, status):
    aws["bedrock-agent"].get_ingestion_job.return_value = {
        "ingestionJob": {"ingestionJobId": "J1", "status": status}
    }
    with pytest.raises(RuntimeError, match="^Knowledge Base ingestion failed$"):
        loader.ingest()


# Verify ingestion errors other than a running job are not swallowed.
def test_ingestion_errors(aws):
    aws["bedrock-agent"].get_ingestion_job.side_effect = error("ConflictException")
    with pytest.raises(ClientError):
        loader.ingest()
    aws["bedrock-agent"].start_ingestion_job.side_effect = error(
        "AccessDeniedException"
    )
    with pytest.raises(ClientError):
        loader.ingest()


# Verify ingestion that never completes stops at the poll bound.
def test_ingestion_timeout(aws):
    aws["bedrock-agent"].get_ingestion_job.return_value = {
        "ingestionJob": {"ingestionJobId": "J1", "status": "IN_PROGRESS"}
    }
    with pytest.raises(RuntimeError, match="^Knowledge Base ingestion timed out$"):
        loader.ingest()
    assert (
        aws["bedrock-agent"].get_ingestion_job.call_count == loader.INGESTION_POLLS - 1
    )


# Verify skipped documents fail the load instead of serving a partial index.
def test_partial_ingestion(aws):
    aws["bedrock-agent"].get_ingestion_job.return_value = {
        "ingestionJob": {
            "ingestionJobId": "J1",
            "status": "COMPLETE",
            "statistics": {"numberOfDocumentsFailed": 1},
        }
    }
    with pytest.raises(RuntimeError, match="skipped documents"):
        loader.lambda_handler({}, None)
