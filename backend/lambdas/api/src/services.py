"""User identity validation.

Purpose:
    Validate Cognito authorizer claims and extract the caller identity.

Responsibilities:
    - Require a valid user subject in Cognito authorizer claims.
    - Expose the authenticated user identifier and email.
    - Extract an unambiguous bearer credential for Runtime revalidation.
"""

import re


class UnauthorizedError(Exception):
    pass


def identity(event: dict) -> dict:
    claims = event.get("requestContext", {}).get("authorizer", {}).get("claims")
    if not isinstance(claims, dict) or not claims.get("sub"):
        raise UnauthorizedError
    return {"id": claims["sub"], "email": claims.get("email", "")}


def bearer_token(event):
    headers = event.get("headers")
    multi_headers = event.get("multiValueHeaders")
    if multi_headers is None:
        multi_headers = {}
    if not isinstance(headers, dict) or not isinstance(multi_headers, dict):
        raise UnauthorizedError
    if any(not isinstance(key, str) for key in [*headers, *multi_headers]):
        raise UnauthorizedError
    values = []
    for key, value in headers.items():
        if key.lower() == "authorization":
            values.append(value)
    if len(values) != 1 or not isinstance(values[0], str):
        raise UnauthorizedError
    value = values[0]
    multi = [v for k, v in multi_headers.items() if k.lower() == "authorization"]
    if multi and multi != [[value]]:
        raise UnauthorizedError
    if value[:7].lower() == "bearer ":
        value = value[7:]
    if len(value) > 10233 or not re.fullmatch(
        r"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", value
    ):
        raise UnauthorizedError
    return value
