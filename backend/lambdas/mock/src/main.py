"""Synthetic Gateway tool target.

Purpose:
    Return a fixed synthetic corpus after Gateway authorizes a tool invocation.

Responsibilities:
    - Dispatch only trusted Gateway tool names from Lambda client context.
    - Validate exact argument shapes before accessing fixture data.
    - Serve report search, read-only SQL and relationship tracing from one corpus.
"""

import os
import re
import sqlite3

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
MAX_NEIGHBORS = 25
ENTITY_ID = re.compile(r"[A-Za-z0-9-]{1,40}")
SCHEMA = {
    "sites": "id, name, kind, region",
    "employees": "id, name, role, team",
    "equipment": "id, site_id, component",
    "assignments": "employee_id, site_id",
    "events": "id, site_id, equipment_id, employee_id, event_date, cause, outcome, kwh_lost",
    "readings": "site_id, month, kwh",
}


def database():
    connection = sqlite3.connect(":memory:")
    for table, columns in SCHEMA.items():
        connection.execute(f"CREATE TABLE {table} ({columns})")
        rows = [row[: len(columns.split(","))] for row in corpus.DATA[table]]
        marks = ",".join("?" * len(columns.split(",")))
        # Table names come from the constant SCHEMA, never from a request.
        connection.executemany(f"INSERT INTO {table} VALUES ({marks})", rows)  # nosec B608
    # Reject everything except reading the corpus tables, whatever the statement is.
    connection.set_authorizer(authorize)
    return connection


def authorize(action, first, second, schema, source):
    if action in (
        sqlite3.SQLITE_SELECT,
        sqlite3.SQLITE_FUNCTION,
        sqlite3.SQLITE_RECURSIVE,
    ):
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_READ and first in SCHEMA:
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def search_reports(query):
    words = set(re.findall(r"[a-z0-9]{2,}", query.lower()))
    scored = []
    for source_id, (title, text) in corpus.REPORTS.items():
        haystack = set(
            re.findall(r"[a-z0-9]{2,}", f"{source_id} {title} {text}".lower())
        )
        score = len(words & haystack)
        if score:
            scored.append((-score, source_id, title, text))
    scored.sort()
    return {
        "query": query,
        "results": [
            {"source_id": source_id, "title": title, "passage": text}
            for _, source_id, title, text in scored[:MAX_RESULTS]
        ],
    }


def query_employees(sql):
    statement = sql.strip().rstrip(";").strip()
    if not statement.lower().startswith(("select", "with")) or ";" in statement:
        raise ValueError
    connection = database()
    try:
        # Bound runaway recursive or cross-joined queries by virtual machine steps.
        steps = 0

        def bound():
            nonlocal steps
            steps += 1
            return steps > 200

        connection.set_progress_handler(bound, 1000)
        try:
            cursor = connection.execute(statement)
            rows = cursor.fetchmany(MAX_ROWS + 1)
        except sqlite3.Error as error:
            raise ValueError from error
        result = {
            "columns": [column[0] for column in cursor.description],
            "rows": [list(row) for row in rows[:MAX_ROWS]],
        }
        if len(rows) > MAX_ROWS:
            result["truncated"] = True
        return result
    finally:
        connection.close()


def trace_relationships(entity_id):
    if entity_id not in corpus.EDGES:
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
        value = event.get(field)
        if (
            isinstance(value, str)
            and value.strip()
            and len(value) <= limit
            and (field != "entity_id" or ENTITY_ID.fullmatch(value))
        ):
            try:
                return handler(value)
            except ValueError:
                pass
    raise ValueError("Invalid tool request")
