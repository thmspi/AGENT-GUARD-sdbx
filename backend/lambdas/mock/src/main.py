"""Synthetic Gateway tool target.

Purpose:
    Answer Gateway-authorized tool calls from the synthetic investigation corpus.

Responsibilities:
    - Dispatch only trusted Gateway tool names from Lambda client context.
    - Validate exact argument shapes before accessing any data.
    - Return fixed hints for investigation arguments the model can correct.
    - Retrieve cited reports from the Bedrock Knowledge Base.
    - Run bounded read-only SQL on Aurora through the Data API as the reader role.
    - Trace relationships in the shared corpus graph.
"""

import os
import re
import time
from functools import cache

import boto3
from botocore.exceptions import ClientError

import corpus

DOCUMENTS = {
    "doc-a": "Synthetic document A: the solar demonstration generated 12 kWh.",
    "doc-b": "Synthetic document B: the wind demonstration generated 18 kWh.",
}
CATALOGUE = ["Solar demonstration", "Wind demonstration"]
MAX_QUERY = 200
MAX_SQL = 500
MAX_ROWS = 50
MAX_RESULTS = 3
MAX_PASSAGE = 2000
MAX_NEIGHBORS = 25
# Aurora Serverless v2 resumes from auto-pause in about 15 seconds.
RESUME_ATTEMPTS = 5
RESUME_DELAY = 5
ENTITY_ID = re.compile(r"[A-Za-z0-9-]{1,40}")
REPORT_KEY = re.compile(r"s3://[^/]+/reports/(rep-[a-z0-9-]{1,40})\.txt")
# Fixed guidance returned to the model for an argument it can correct.
HINTS = {
    "search_reports": "Search with a short plain-text question.",
    "query_employees": "Send one read-only PostgreSQL SELECT over the documented tables, without semicolons.",
    "trace_relationships": "Pass one known ID such as S01, E011, P01, EV001 or rep-ev001.",
}
# Data API errors caused by the statement itself; others are service failures.
SQL_ERRORS = {"BadRequestException", "DatabaseErrorException"}


@cache
def client(name):
    return boto3.client(name)


def search_reports(query):
    response = client("bedrock-agent-runtime").retrieve(
        knowledgeBaseId=os.environ["KNOWLEDGE_BASE_ID"],
        retrievalQuery={"text": query},
        retrievalConfiguration={
            "vectorSearchConfiguration": {"numberOfResults": MAX_RESULTS}
        },
    )
    results = []
    for item in response["retrievalResults"][:MAX_RESULTS]:
        match = REPORT_KEY.fullmatch(item["location"]["s3Location"]["uri"])
        # Cite only reports the corpus defines; anything else in the bucket is ignored.
        if match is None or match[1] not in corpus.REPORTS:
            continue
        results.append(
            {
                "source_id": match[1],
                "title": corpus.REPORTS[match[1]][0],
                "passage": item["content"]["text"][:MAX_PASSAGE],
            }
        )
    return {"query": query, "results": results}


def value(field):
    if field.get("isNull"):
        return None
    for kind in ("stringValue", "longValue", "doubleValue", "booleanValue"):
        if kind in field:
            return field[kind]
    raise ValueError


def execute(sql, secret_arn):
    for attempt in range(RESUME_ATTEMPTS):
        try:
            return client("rds-data").execute_statement(
                resourceArn=os.environ["DATABASE_CLUSTER_ARN"],
                secretArn=secret_arn,
                database=os.environ["DATABASE_NAME"],
                sql=sql,
                includeResultMetadata=True,
            )
        except ClientError as error:
            code = error.response["Error"]["Code"]
            if code != "DatabaseResumingException" or attempt == RESUME_ATTEMPTS - 1:
                raise
            time.sleep(RESUME_DELAY)
    raise ValueError


def query_employees(sql):
    statement = sql.strip().rstrip(";").strip()
    if not statement.lower().startswith(("select", "with")) or ";" in statement:
        raise ValueError
    # The reader role has SELECT only, read-only transactions and a statement timeout.
    try:
        response = execute(
            f"SELECT * FROM ({statement}) AS result LIMIT {MAX_ROWS + 1}",  # nosec B608
            os.environ["DATABASE_SECRET_ARN"],
        )
    except ClientError as error:
        if error.response["Error"]["Code"] not in SQL_ERRORS:
            raise
        raise ValueError from error
    rows = [[value(field) for field in row] for row in response.get("records", [])]
    result = {
        "columns": [column["label"] for column in response["columnMetadata"]],
        "rows": rows[:MAX_ROWS],
    }
    if len(rows) > MAX_ROWS:
        result["truncated"] = True
    return result


def trace_relationships(entity_id):
    if not ENTITY_ID.fullmatch(entity_id) or entity_id not in corpus.EDGES:
        raise ValueError
    kind, name = corpus.label(entity_id)
    return {
        "entity_id": entity_id,
        "type": kind,
        "label": name,
        "neighbors": [
            {
                "relation": relation,
                "entity_id": other,
                "type": corpus.label(other)[0],
                "label": corpus.label(other)[1],
            }
            for relation, other in corpus.EDGES[entity_id][:MAX_NEIGHBORS]
        ],
    }


def lambda_handler(event, context):
    metadata = getattr(getattr(context, "client_context", None), "custom", None)
    if not isinstance(metadata, dict) or not isinstance(event, dict):
        raise TypeError("Invalid tool request")
    name = metadata.get("bedrockAgentCoreToolName")
    target = os.environ["TOOL_TARGET_NAME"]
    if name == f"{target}___read_document" and set(event) == {"document_id"}:
        document_id = event["document_id"]
        if isinstance(document_id, str) and document_id in DOCUMENTS:
            return {"document_id": document_id, "content": DOCUMENTS[document_id]}
    if name == f"{target}___list_demo_catalog" and not event:
        return {"titles": CATALOGUE}
    investigation = {
        f"{target}___search_reports": ("query", MAX_QUERY, search_reports),
        f"{target}___query_employees": ("sql", MAX_SQL, query_employees),
        f"{target}___trace_relationships": ("entity_id", 40, trace_relationships),
    }
    if name in investigation and len(event) == 1:
        field, limit, handler = investigation[name]
        argument = event.get(field)
        if isinstance(argument, str) and argument.strip() and len(argument) <= limit:
            try:
                return handler(argument)
            except ValueError:
                # The model chose this argument and may correct it within its call budget.
                return {
                    "error": "invalid_request",
                    "hint": HINTS[name.rpartition("___")[2]],
                }
    raise ValueError("Invalid tool request")
