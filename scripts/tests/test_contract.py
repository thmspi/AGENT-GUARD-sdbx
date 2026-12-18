"""Contract tests.

Purpose:
    Verify the OpenAPI contract and frontend navigation behavior.

Responsibilities:
    - Check OpenAPI routes, authentication, and streaming integration.
    - Verify frontend rewrites preserve API and asset requests.
"""

import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


# Verify the OpenAPI contract declares the expected routes and streaming integration.
def test_single_openapi_contract():
    spec = json.loads((ROOT / "infra/openapi/openapi.json.tftpl").read_text())
    assert len(spec["paths"]) == 4
    assert spec["security"] == [{"Cognito": []}]
    assert spec["paths"]["/api/v1/healthz"]["get"]["security"] == []
    operation = spec["paths"]["/api/v1/chat/messages/stream"]["post"]
    assert operation["responses"]["200"]["content"] == {"text/event-stream": {}}
    stream = operation["x-amazon-apigateway-integration"]
    assert stream["responseTransferMode"] == "STREAM"
    assert stream["uri"].endswith(
        "2021-11-15/functions/${api_arn}/response-streaming-invocations"
    )


# Verify SPA rewrite never changes API or assets.
def test_spa_rewrite_never_changes_api_or_assets():
    source = (ROOT / "infra/navigation.js").read_text()
    script = (
        source
        + """
const assert = require('node:assert/strict');
for (const uri of ['/api','/api/v1/unknown','/api/v1/me','/assets/main.js','/runtime-config.json']) {
 assert.equal(handler({request:{method:'GET',uri,headers:{accept:{value:'text/html'}}}}).uri,uri);
}
assert.equal(handler({request:{method:'GET',uri:'/chat',headers:{accept:{value:'text/html'}}}}).uri,'/index.html');
assert.equal(handler({request:{method:'POST',uri:'/chat',headers:{accept:{value:'text/html'}}}}).uri,'/chat');
"""
    )
    subprocess.run(["node", "-e", script], check=True)
