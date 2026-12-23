"""Investigation corpus loader.

Purpose:
    Load the synthetic corpus into the Aurora database and the Knowledge Base
    during a Terraform apply, so every tool reads the same versioned data.

Responsibilities:
    - Recreate the relational tables and insert every structured record.
    - Provision the read-only reader role and publish its rotated password.
    - Upload one report object per source ID and run Knowledge Base ingestion.
"""

import json
import os
import secrets
import time

from botocore.exceptions import ClientError

import corpus
from main import client, execute

READER = "investigation_reader"
# Column names in corpus row order, then the table definition.
TABLES = {
    "sites": (
        ("id", "name", "kind", "region"),
        "id text PRIMARY KEY, name text NOT NULL, kind text NOT NULL, region text NOT NULL",
    ),
    "employees": (
        ("id", "name", "role", "team"),
        "id text PRIMARY KEY, name text NOT NULL, role text NOT NULL, team text NOT NULL",
    ),
    "equipment": (
        ("id", "site_id", "component"),
        "id text PRIMARY KEY, site_id text NOT NULL REFERENCES sites, component text NOT NULL",
    ),
    "assignments": (
        ("employee_id", "site_id"),
        (
            "employee_id text NOT NULL REFERENCES employees, "
            "site_id text NOT NULL REFERENCES sites, PRIMARY KEY (employee_id, site_id)"
        ),
    ),
    "events": (
        ("id", "site_id", "equipment_id", "employee_id")
        + ("event_date", "cause", "outcome", "kwh_lost"),
        (
            "id text PRIMARY KEY, site_id text NOT NULL REFERENCES sites, "
            "equipment_id text NOT NULL REFERENCES equipment, "
            "employee_id text REFERENCES employees, event_date date NOT NULL, "
            "cause text NOT NULL, outcome text NOT NULL, kwh_lost integer NOT NULL"
        ),
    ),
    "readings": (
        ("site_id", "month", "kwh"),
        (
            "site_id text NOT NULL REFERENCES sites, month text NOT NULL, "
            "kwh integer NOT NULL, PRIMARY KEY (site_id, month)"
        ),
    ),
}
INGESTION_POLLS = 80
INGESTION_DELAY = 10


def parameter(name, item):
    if item is None:
        return {"name": name, "value": {"isNull": True}}
    if isinstance(item, int):
        return {"name": name, "value": {"longValue": item}}
    return {"name": name, "value": {"stringValue": item}}


def admin(sql):
    return execute(sql, os.environ["ADMIN_SECRET_ARN"])


def load_database():
    # Drop in reverse dependency order, then recreate so each load is exact.
    for table in reversed(TABLES):
        admin(f"DROP TABLE IF EXISTS {table}")
    for table, (names, columns) in TABLES.items():
        admin(f"CREATE TABLE {table} ({columns})")
        marks = ", ".join(
            f"CAST(:{name} AS date)" if name == "event_date" else f":{name}"
            for name in names
        )
        client("rds-data").batch_execute_statement(
            resourceArn=os.environ["DATABASE_CLUSTER_ARN"],
            secretArn=os.environ["ADMIN_SECRET_ARN"],
            database=os.environ["DATABASE_NAME"],
            # Table and column names come from the constant TABLES, never from a request.
            sql=f"INSERT INTO {table} ({', '.join(names)}) VALUES ({marks})",  # nosec B608
            parameterSets=[
                # Sites also carry a seasonal peak used only to generate readings.
                [
                    parameter(name, item)
                    for name, item in zip(names, row[: len(names)], strict=True)
                ]
                for row in corpus.DATA[table]
            ],
        )
    return {table: len(corpus.DATA[table]) for table in TABLES}


def provision_reader():
    # token_urlsafe emits only [A-Za-z0-9_-], so the literal cannot break the statement.
    password = secrets.token_urlsafe(32)
    database = os.environ["DATABASE_NAME"]
    # Role, database and table names are constants or deployment configuration.
    admin(
        f"DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{READER}') "  # nosec B608
        f"THEN CREATE ROLE {READER} LOGIN; END IF; END $$"
    )
    for statement in (
        # The non-superuser administrator cannot name SUPERUSER, and cannot create a superuser either.
        f"ALTER ROLE {READER} WITH LOGIN NOCREATEDB NOCREATEROLE PASSWORD '{password}'",
        f"ALTER ROLE {READER} SET default_transaction_read_only = on",
        f"ALTER ROLE {READER} SET statement_timeout = '5s'",
        f"REVOKE ALL ON DATABASE {database} FROM PUBLIC",
        f"GRANT CONNECT ON DATABASE {database} TO {READER}",
        "REVOKE CREATE ON SCHEMA public FROM PUBLIC",
        f"GRANT USAGE ON SCHEMA public TO {READER}",
        f"GRANT SELECT ON {', '.join(TABLES)} TO {READER}",
    ):
        admin(statement)
    client("secretsmanager").put_secret_value(
        SecretId=os.environ["DATABASE_SECRET_ARN"],
        SecretString=json.dumps({"username": READER, "password": password}),
    )


def load_reports():
    bucket = os.environ["REPORTS_BUCKET"]
    for source_id, (title, text) in corpus.REPORTS.items():
        client("s3").put_object(
            Bucket=bucket,
            Key=f"reports/{source_id}.txt",
            Body=f"{title}\n\n{text}\n".encode(),
            ContentType="text/plain; charset=utf-8",
        )
    return len(corpus.REPORTS)


def ingest():
    agent = client("bedrock-agent")
    ids = {
        "knowledgeBaseId": os.environ["KNOWLEDGE_BASE_ID"],
        "dataSourceId": os.environ["DATA_SOURCE_ID"],
    }
    job = None
    for _ in range(INGESTION_POLLS):
        try:
            if job is None:
                job = agent.start_ingestion_job(**ids)["ingestionJob"]
            else:
                job = agent.get_ingestion_job(
                    **ids, ingestionJobId=job["ingestionJobId"]
                )["ingestionJob"]
        except ClientError as error:
            # Another ingestion job is still running; retry the start after it ends.
            if (
                job is not None
                or error.response["Error"]["Code"] != "ConflictException"
            ):
                raise
        if job is not None and job["status"] == "COMPLETE":
            return job["statistics"]
        if job is not None and job["status"] in ("FAILED", "STOPPED"):
            raise RuntimeError("Knowledge Base ingestion failed")
        time.sleep(INGESTION_DELAY)
    raise RuntimeError("Knowledge Base ingestion timed out")


def lambda_handler(event, context):
    tables = load_database()
    provision_reader()
    reports = load_reports()
    statistics = ingest()
    if statistics.get("numberOfDocumentsFailed", 0):
        raise RuntimeError("Knowledge Base ingestion skipped documents")
    return {"tables": tables, "reports": reports}
