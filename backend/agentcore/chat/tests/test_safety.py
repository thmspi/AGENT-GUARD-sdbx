"""Passage safety adapter tests.

Purpose:
    Verify the Bedrock guardrail contract without invoking a paid service.

Responsibilities:
    - Preserve input/output sources and deployment-selected guardrail versions.
    - Reject missing configuration, malformed verdicts, and service failures.
"""

from unittest.mock import Mock

import pytest
from botocore.exceptions import ReadTimeoutError

import safety
from safety import Decision


@pytest.fixture
def provider(monkeypatch, runtime_resources):
    runtime_resources["region"] = "eu-west-3"
    runtime_resources["guardrail_id"] = "synthetic-guardrail"
    runtime_resources["guardrail_version"] = "1"
    client = Mock()
    factory = Mock(return_value=client)
    monkeypatch.setattr(safety.boto3, "client", factory)
    return factory, client


# Verify input and output checks use the configured immutable guardrail version.
@pytest.mark.parametrize("source", ["INPUT", "OUTPUT"])
@pytest.mark.parametrize(
    "action,expected",
    [("NONE", Decision.ALLOWED), ("GUARDRAIL_INTERVENED", Decision.BLOCKED)],
)
def test_verdict_and_request(provider, source, action, expected):
    factory, client = provider
    client.apply_guardrail.return_value = {"action": action}
    assert safety.check("Synthetic passage", source) == expected
    client.apply_guardrail.assert_called_once_with(
        guardrailIdentifier="synthetic-guardrail",
        guardrailVersion="1",
        source=source,
        content=[{"text": {"text": "Synthetic passage"}}],
    )
    assert factory.call_args.args == ("bedrock-runtime",)
    config = factory.call_args.kwargs["config"]
    assert config.connect_timeout == 3
    assert config.read_timeout == 10
    assert config.retries["total_max_attempts"] == 2


# Verify malformed and unknown verdicts fail closed.
@pytest.mark.parametrize(
    "response", [{}, None, [], {"action": "allow"}, {"action": []}]
)
def test_malformed_verdict(provider, response):
    _, client = provider
    client.apply_guardrail.return_value = response
    assert safety.check("Synthetic passage", "INPUT") == Decision.SERVICE_ERROR


# Verify service failures remain errors rather than allowed or policy-blocked decisions.
def test_service_failure(provider):
    _, client = provider
    client.apply_guardrail.side_effect = ReadTimeoutError(
        endpoint_url="https://synthetic.invalid"
    )
    assert safety.check("Synthetic passage", "OUTPUT") == Decision.SERVICE_ERROR


# Verify missing configuration never falls back to an unprotected passage.
@pytest.mark.parametrize(
    "name", ["AWS_REGION", "BEDROCK_GUARDRAIL_ID", "BEDROCK_GUARDRAIL_VERSION"]
)
def test_missing_configuration(provider, runtime_resources, monkeypatch, name):
    _, client = provider
    runtime_resources.pop(
        {
            "AWS_REGION": "region",
            "BEDROCK_GUARDRAIL_ID": "guardrail_id",
            "BEDROCK_GUARDRAIL_VERSION": "guardrail_version",
        }[name]
    )
    assert safety.check("Synthetic passage", "INPUT") == Decision.SERVICE_ERROR
    client.apply_guardrail.assert_not_called()


# Verify empty identifiers and unpublished or invalid guardrail versions cannot enable generation.
@pytest.mark.parametrize(
    "name,value",
    [
        ("BEDROCK_GUARDRAIL_ID", " "),
        ("BEDROCK_GUARDRAIL_VERSION", "DRAFT"),
        ("BEDROCK_GUARDRAIL_VERSION", "0"),
        ("BEDROCK_GUARDRAIL_VERSION", "123456789"),
    ],
)
def test_invalid_configuration(provider, runtime_resources, monkeypatch, name, value):
    _, client = provider
    runtime_resources[
        {
            "BEDROCK_GUARDRAIL_ID": "guardrail_id",
            "BEDROCK_GUARDRAIL_VERSION": "guardrail_version",
        }[name]
    ] = value
    assert safety.check("Synthetic passage", "INPUT") == Decision.SERVICE_ERROR
    client.apply_guardrail.assert_not_called()


# Verify unsupported passage sources are rejected before reaching Bedrock.
def test_invalid_source(provider):
    _, client = provider
    assert safety.check("Synthetic passage", "UNKNOWN") == Decision.SERVICE_ERROR
    client.apply_guardrail.assert_not_called()
