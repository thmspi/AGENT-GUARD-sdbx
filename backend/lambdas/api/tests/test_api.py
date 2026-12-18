"""Api tests.

Purpose:
    Verify API routes, authentication, and chat history request handling.

Responsibilities:
    - Exercise public and authenticated API routes.
    - Check malformed claims, unsupported routes, and sanitized failures.
"""

import json
from unittest.mock import patch

from main import lambda_handler
from runtime import context

CTX = context({"Lambda-Runtime-Aws-Request-Id": "test"})


def call(path, claims=None, method="GET"):
    event = {"httpMethod": method, "path": path, "headers": {}, "requestContext": {}}
    if claims is not None:
        event["requestContext"] = {"authorizer": {"claims": claims}}
    return lambda_handler(event, CTX)


# Verify the health endpoint responds without authentication.
def test_health():
    response = call("/api/v1/healthz")
    assert response["statusCode"] == 200
    assert json.loads(response["body"]) == {"status": "ok"}
    assert response["multiValueHeaders"]["Cache-Control"] == ["no-store"]


# Verify identity uses only authorizer claims.
def test_identity_uses_only_authorizer_claims():
    response = call(
        "/api/v1/me",
        {"sub": "user", "email": "demo@example.invalid", "secret": "hidden"},
    )
    assert response["statusCode"] == 200
    assert json.loads(response["body"]) == {
        "id": "user",
        "email": "demo@example.invalid",
    }


# Verify missing or malformed authorizer claims are rejected.
def test_missing_or_malformed_claims():
    for claims in [None, {}, "invalid"]:
        assert call("/api/v1/me", claims)["statusCode"] == 401
    event = {
        "httpMethod": "GET",
        "path": "/api/v1/me",
        "requestContext": {"authorizer": {}},
        "headers": {},
    }
    assert lambda_handler(event, CTX)["statusCode"] == 401
    assert json.loads(call("/api/v1/me", {"sub": "user"})["body"])["email"] == ""


# Verify missing request context is unauthorized.
def test_missing_request_context_is_unauthorized():
    event = {"httpMethod": "GET", "path": "/api/v1/me", "headers": {}}
    response = lambda_handler(event, CTX)
    assert response["statusCode"] == 401
    assert json.loads(response["body"]) == {"error": "Authentication required"}


# Verify unknown route and method.
def test_unknown_route_and_method():
    for response in [call("/missing"), call("/api/v1/me", method="POST")]:
        assert response["statusCode"] == 404
        assert response["statusCode"] == 404


# Verify unexpected errors do not expose internal details.
def test_sanitized_errors(capsys):
    with patch("main.app.resolve", side_effect=ValueError("private conversation")):
        response = call("/api/v1/healthz")
    assert response["statusCode"] == 500
    assert "private conversation" not in response["body"] + capsys.readouterr().out
