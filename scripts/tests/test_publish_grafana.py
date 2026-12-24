"""Approved Grafana publication tests.

Purpose:
    Verify Grafana content can only be published from an approved runner to this workspace.

Responsibilities:
    - Reject local execution, foreign endpoints, bad tokens and malformed content before any request.
    - Check create-or-update of data sources, dashboard overwrite and failure reporting without secrets.
"""

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock
from urllib.error import HTTPError

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import publish_grafana

ENDPOINT = "https://g-abcdef1234.grafana-workspace.eu-west-1.amazonaws.com"
TOKEN = "glsa_synthetic_token"
DASHBOARD = {"uid": "agent-guard-genai", "title": "Synthetic"}
SOURCES = [{"uid": "agent-guard-cloudwatch", "name": "CW"}, {"uid": "agent-guard-xray"}]


@pytest.fixture
def approved(monkeypatch):
    for key, value in {
        "GITHUB_ACTIONS": "true",
        "GRAFANA_ENDPOINT": ENDPOINT,
        "GRAFANA_TOKEN": TOKEN,
        "GRAFANA_DASHBOARD": json.dumps(DASHBOARD),
        "GRAFANA_DATASOURCES": json.dumps(SOURCES),
    }.items():
        monkeypatch.setenv(key, value)


def respond(statuses, requests):
    """Answer each request with the next status, recording what was sent."""
    queue = iter(statuses)

    def fake(request, timeout):
        requests.append(request)
        status = next(queue)
        if status >= 400:
            raise HTTPError(request.full_url, status, "failed", {}, None)
        response = MagicMock(status=status)
        response.__enter__.return_value = response
        return response

    return fake


# Create missing data sources, update existing ones and overwrite the dashboard.
def test_publishes_content(approved, monkeypatch):
    requests = []
    # xray exists (GET 200, PUT 200); cloudwatch does not (GET 404, POST 200); dashboard 200.
    monkeypatch.setattr(
        publish_grafana, "urlopen", respond([404, 200, 200, 200, 200], requests)
    )
    publish_grafana.publish()
    assert [(r.method, r.full_url.removeprefix(ENDPOINT)) for r in requests] == [
        ("GET", "/api/datasources/uid/agent-guard-cloudwatch"),
        ("POST", "/api/datasources"),
        ("GET", "/api/datasources/uid/agent-guard-xray"),
        ("PUT", "/api/datasources/uid/agent-guard-xray"),
        ("POST", "/api/dashboards/db"),
    ]
    assert all(r.get_header("Authorization") == f"Bearer {TOKEN}" for r in requests)
    sent = json.loads(requests[-1].data)
    assert sent["dashboard"] == DASHBOARD and sent["overwrite"] is True


# Refuse to run outside a GitHub Actions runner or against an unexpected workspace or token.
@pytest.mark.parametrize(
    "key,value",
    [
        ("GITHUB_ACTIONS", "false"),
        (
            "GRAFANA_ENDPOINT",
            "https://g-abcdef1234.grafana-workspace.us-east-1.amazonaws.com",
        ),
        (
            "GRAFANA_ENDPOINT",
            "http://g-abcdef1234.grafana-workspace.eu-west-1.amazonaws.com",
        ),
        ("GRAFANA_ENDPOINT", ENDPOINT + ".evil.example"),
        ("GRAFANA_TOKEN", ""),
        ("GRAFANA_TOKEN", "two words"),
        ("GRAFANA_DASHBOARD", "[]"),
        ("GRAFANA_DASHBOARD", json.dumps({"uid": "Bad UID"})),
        ("GRAFANA_DASHBOARD", json.dumps({"uid": "ok", "id": 4})),
        ("GRAFANA_DATASOURCES", "[]"),
        ("GRAFANA_DATASOURCES", json.dumps([{"uid": "../x"}])),
        ("GRAFANA_DATASOURCES", json.dumps({"uid": "ok"})),
    ],
)
def test_rejects_unapproved_input(approved, monkeypatch, key, value):
    monkeypatch.setenv(key, value)
    opener = MagicMock()
    monkeypatch.setattr(publish_grafana, "urlopen", opener)
    with pytest.raises(ValueError):
        publish_grafana.publish()
    opener.assert_not_called()


# Report failed steps by name and status without echoing the token or response.
@pytest.mark.parametrize(
    "statuses,message",
    [
        ([500], "Reading data source agent-guard-cloudwatch failed (500)"),
        ([404, 403], "Publishing data source agent-guard-cloudwatch failed (403)"),
        (
            [404, 200, 200, 200, 400],
            "Publishing dashboard agent-guard-genai failed (400)",
        ),
    ],
)
def test_reports_failures(approved, monkeypatch, statuses, message):
    monkeypatch.setattr(publish_grafana, "urlopen", respond(statuses, []))
    with pytest.raises(
        RuntimeError, match=message.replace("(", r"\(").replace(")", r"\)")
    ) as error:
        publish_grafana.publish()
    assert TOKEN not in str(error.value)
