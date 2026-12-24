"""Approved Grafana content publication.

Purpose:
    Publish the reviewed data sources and dashboard to the Managed Grafana workspace during protected Terraform apply.

Responsibilities:
    - Require a GitHub Actions runner and the workspace endpoint of this account's Ireland Region.
    - Create or update each data source by its fixed UID, then overwrite the dashboard by UID.
    - Keep the service-account token and response bodies out of output and errors.
"""

import json
import os
import re
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ENDPOINT = re.compile(
    r"https://g-[a-z0-9]{10}\.grafana-workspace\.eu-west-1\.amazonaws\.com"
)
UID = re.compile(r"[a-z0-9-]{1,40}")


def call(endpoint, token, method, path, body=None):
    """Return the HTTP status of one Grafana API request, never its content."""
    request = Request(
        endpoint + path,
        method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    try:
        with urlopen(request, timeout=20) as response:  # nosec B310
            return response.status
    except HTTPError as error:
        return error.code


def publish():
    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise ValueError("Publication requires a GitHub Actions runner")
    endpoint = os.environ["GRAFANA_ENDPOINT"]
    token = os.environ["GRAFANA_TOKEN"]
    if not ENDPOINT.fullmatch(endpoint):
        raise ValueError("Unexpected Grafana endpoint")
    if not token or token != token.strip() or " " in token:
        raise ValueError("Invalid Grafana token")
    dashboard = json.loads(os.environ["GRAFANA_DASHBOARD"])
    sources = json.loads(os.environ["GRAFANA_DATASOURCES"])
    if (
        not isinstance(dashboard, dict)
        or not UID.fullmatch(str(dashboard.get("uid")))
        or "id" in dashboard
        or not isinstance(sources, list)
        or not sources
        or not all(
            isinstance(item, dict) and UID.fullmatch(str(item.get("uid")))
            for item in sources
        )
    ):
        raise ValueError("Invalid Grafana content")
    for source in sources:
        path = f"/api/datasources/uid/{source['uid']}"
        found = call(endpoint, token, "GET", path)
        if found not in (200, 404):
            raise RuntimeError(f"Reading data source {source['uid']} failed ({found})")
        status = call(
            endpoint,
            token,
            "PUT" if found == 200 else "POST",
            path if found == 200 else "/api/datasources",
            source,
        )
        if status != 200:
            raise RuntimeError(
                f"Publishing data source {source['uid']} failed ({status})"
            )
    status = call(
        endpoint,
        token,
        "POST",
        "/api/dashboards/db",
        {"dashboard": dashboard, "overwrite": True, "message": "Terraform apply"},
    )
    if status != 200:
        raise RuntimeError(f"Publishing dashboard {dashboard['uid']} failed ({status})")


if __name__ == "__main__":
    publish()
