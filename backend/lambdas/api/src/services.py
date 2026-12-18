"""User identity validation.

Purpose:
    Validate Cognito authorizer claims and extract the caller identity.

Responsibilities:
    - Require a valid user subject in Cognito authorizer claims.
    - Expose the authenticated user identifier and email.
"""


class UnauthorizedError(Exception):
    pass


def identity(event: dict) -> dict:
    claims = event.get("requestContext", {}).get("authorizer", {}).get("claims")
    if not isinstance(claims, dict) or not claims.get("sub"):
        raise UnauthorizedError
    return {"id": claims["sub"], "email": claims.get("email", "")}
