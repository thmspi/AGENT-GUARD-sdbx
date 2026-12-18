"""Runtime credential forwarding tests.

Purpose:
    Preserve the verified user's credential for AgentCore JWT revalidation.

Responsibilities:
    - Accept the application's raw ID token and a standard bearer header.
    - Reject missing, ambiguous or unsafe headers before invoking Runtime.
    - Keep credentials out of prompts and sanitized error responses.
"""

import json
from unittest.mock import Mock

import pytest

import runtime
from services import UnauthorizedError, bearer_token

TOKEN = "Synthetic.Jwt.Token_-09"


# Verify API Gateway header casing and bearer normalization preserve the original token.
@pytest.mark.parametrize("name", ["Authorization", "authorization", "AUTHORIZATION"])
@pytest.mark.parametrize("prefix", ["", "Bearer ", "bearer "])
def test_forwarded_credential(name, prefix):
    event = {"headers": {name: prefix + TOKEN}}
    assert bearer_token(event) == TOKEN
    event["multiValueHeaders"] = {name: [prefix + TOKEN]}
    assert bearer_token(event) == TOKEN


# Verify missing, duplicate, malformed and injected credentials cannot invoke the agent.
@pytest.mark.parametrize(
    "headers,multi",
    [
        (None, None),
        ({}, None),
        ([], None),
        ({1: TOKEN}, None),
        ({"Authorization": TOKEN}, []),
        ({"Authorization": TOKEN, "authorization": TOKEN}, None),
        ({"Authorization": TOKEN}, {"Authorization": [TOKEN, TOKEN]}),
        ({"Authorization": TOKEN}, {"Authorization": ["other.jwt.token"]}),
        (
            {"Authorization": TOKEN},
            {"Authorization": [TOKEN], "authorization": [TOKEN]},
        ),
        ({"Authorization": None}, None),
        ({"Authorization": [TOKEN]}, None),
        ({"Authorization": ""}, None),
        ({"Authorization": "Basic abc"}, None),
        ({"Authorization": "Bearer "}, None),
        ({"Authorization": "Bearer  " + TOKEN}, None),
        ({"Authorization": TOKEN + "\r\nX-Injected: yes"}, None),
        ({"Authorization": TOKEN + "\n"}, None),
        ({"Authorization": "a.b."}, None),
        ({"Authorization": "a.b.c.extra"}, None),
        ({"Authorization": "a" * 16381 + ".b.c"}, None),
    ],
)
def test_invalid_credentials_do_not_invoke(monkeypatch, headers, multi):
    event = {
        "headers": headers,
        "multiValueHeaders": multi,
        "requestContext": {"authorizer": {"claims": {"sub": "alice"}}},
        "body": json.dumps({"message": "question"}),
    }
    invoke = Mock()
    monkeypatch.setattr(runtime, "reply", invoke)
    with pytest.raises(UnauthorizedError):
        bearer_token(event)
    status, _, chunks = runtime.stream_response(event)
    assert status == 401
    assert b"".join(chunks) == b'{"error":"Authentication required"}'
    invoke.assert_not_called()


# Verify missing Cognito identity is rejected even when a token-shaped header is present.
def test_token_without_authorizer_claims_is_rejected(monkeypatch):
    invoke = Mock()
    monkeypatch.setattr(runtime, "reply", invoke)
    status, _, chunks = runtime.stream_response({"headers": {"Authorization": TOKEN}})
    assert status == 401
    assert b"".join(chunks) == b'{"error":"Authentication required"}'
    invoke.assert_not_called()


# Verify the credential size boundary accepts the largest permitted token.
def test_credential_size_boundary():
    token = "a" * 16380 + ".b.c"
    assert len(token) == 16384
    assert bearer_token({"headers": {"Authorization": token}}) == token
