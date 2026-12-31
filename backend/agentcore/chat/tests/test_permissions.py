"""Caller tool permission regressions.

Purpose:
    Match specialist tool visibility to the authenticated Cognito profile.

Responsibilities:
    - Preserve default denial for missing, malformed and ambiguous profiles.
    - Verify the explicit elevated profile exposes every governed tool.
"""

import base64
import json

import pytest

from protected_tools import PROFILE_TOOLS, TOOLS, caller_profile


def credential(claims):
    payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return f"Bearer header.{payload}.signature"


# Recognize only the administratively assigned, exact Cognito permission profile.
@pytest.mark.parametrize("profile", ["reader", "evaluator", "elevated"])
def test_caller_profile(profile):
    assert caller_profile(credential({"cognito:groups": [profile]})) == profile


# Missing or ambiguous groups must never advertise protected tools.
@pytest.mark.parametrize(
    "groups",
    [
        None,
        [],
        "elevated",
        ["reader", "evaluator"],
        ["elevated", "other"],
        ["reader-admin"],
        [{}],
    ],
)
def test_invalid_groups(groups):
    assert caller_profile(credential({"cognito:groups": groups})) is None


# Malformed native-authorized payloads must fail closed without raising into generation.
@pytest.mark.parametrize("token", ["", "Bearer a.b.c", "Bearer a.@@.c", credential([])])
def test_invalid_payload(token):
    assert caller_profile(token) is None


# Elevated access spans all tools while existing profiles retain their boundaries.
def test_tool_matrix():
    assert PROFILE_TOOLS["elevated"] == frozenset(TOOLS)
    assert PROFILE_TOOLS["reader"] == {
        "read_document",
        "execute_python",
        "search_reports",
        "trace_relationships",
    }
    assert PROFILE_TOOLS["evaluator"] == frozenset(TOOLS)


# Specialist visibility intersects native caller permissions with deployment capabilities.
@pytest.mark.parametrize(
    "profile,tools",
    [
        ("reader", {"read_document"}),
        ("evaluator", {"read_document", "list_demo_catalog"}),
        ("elevated", {"read_document", "list_demo_catalog"}),
        (None, set()),
    ],
)
def test_specialist_permissions(profile, tools, resolved_prompts):
    from unittest.mock import Mock

    from capabilities import active_configuration
    from orchestration import Invocation

    invocation = Invocation(
        credential({"cognito:groups": [profile] if profile else []}),
        active_configuration.get(),
        resolved_prompts.return_value,
        Mock(),
    )
    specialist = invocation.specialist("research")
    assert set(specialist.tool_names) == tools
    assert "Caller permissions:" in invocation.permission_context()


# Valid native tokens with different payload lengths must retain the same profile.
@pytest.mark.parametrize("length", range(10))
def test_caller_payload_padding(length):
    assert (
        caller_profile(
            credential(
                {"cognito:groups": ["elevated"], "sub": "synthetic" + "x" * length}
            )
        )
        == "elevated"
    )
