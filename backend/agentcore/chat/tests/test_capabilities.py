"""AppConfig polling and validation regressions.

Purpose:
    Verify bounded, immutable capability snapshots without AWS access.

Responsibilities:
    - Reject unsupported settings and enforce service polling rules.
    - Verify concurrent access, rollback and fail-closed refresh errors.
"""

import io
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import FrozenInstanceError
from pathlib import Path
from unittest.mock import Mock

import pytest
from botocore.exceptions import ReadTimeoutError

import capabilities

BASELINE = {
    "schema_version": 1,
    "model_profile": "chat",
    "memory": "full",
    "tools": ["read_document", "list_demo_catalog"],
    "safety_provider": "bedrock",
    "max_tokens": 2048,
    "timeout_seconds": 40,
}


def response(value=BASELINE, version="v1", token="next"):
    return {
        "Configuration": io.BytesIO(
            b"" if value is None else json.dumps(value).encode()
        ),
        "ContentType": "application/json",
        "VersionLabel": version,
        "NextPollConfigurationToken": token,
        "NextPollIntervalInSeconds": 60,
    }


# Provide a controllable clock and an offline AppConfig client.
@pytest.fixture
def reader(monkeypatch):
    now = Mock(return_value=100)
    monkeypatch.setattr(capabilities.time, "monotonic", now)
    for key in ("APPLICATION", "ENVIRONMENT", "PROFILE"):
        monkeypatch.setenv(f"APPCONFIG_{key}_ID", key.lower())
    monkeypatch.setenv("AWS_REGION", "eu-west-3")
    client = Mock()
    client.start_configuration_session.return_value = {
        "InitialConfigurationToken": "initial"
    }
    client.get_latest_configuration.return_value = response()
    factory = Mock(return_value=client)
    monkeypatch.setattr(capabilities.boto3, "client", factory)
    return capabilities.Configuration(), client, now, factory


# Reject type confusion, overrides and unsupported or excessive settings.
@pytest.mark.parametrize(
    "value",
    [
        [],
        {**BASELINE, "unknown": True},
        {k: v for k, v in BASELINE.items() if k != "tools"},
        *[
            {**BASELINE, key: value}
            for key, values in {
                "schema_version": [True, 2, "1"],
                "model_profile": ["foreign", None],
                "memory": [None, "other"],
                "tools": [
                    None,
                    ["foreign"],
                    [[], "read_document"],
                    ["read_document"] * 2,
                ],
                "safety_provider": ["off", "llama_guard"],
                "max_tokens": [True, 0, 2049, 1.5],
                "timeout_seconds": [False, 0, 41, "40"],
            }.items()
            for value in values
        ],
    ],
)
def test_invalid_settings(value):
    with pytest.raises(ValueError):
        capabilities.validate(value, "v1")


# Require provenance for every changed configuration.
@pytest.mark.parametrize("version", [None, "", " ", 1])
def test_invalid_version(version):
    with pytest.raises(ValueError):
        capabilities.validate(BASELINE, version)


# Keep the Terraform schema's fields, allowlists and budgets aligned with Runtime.
def test_schema_contract():
    schema = json.loads(
        (Path(capabilities.__file__).parent / "capabilities.schema.json").read_text()
    )
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == set(BASELINE) == set(schema["properties"])
    for key, values in {
        "schema_version": [1],
        "model_profile": ["chat"],
        "memory": ["off", "short", "full"],
        "safety_provider": ["bedrock"],
    }.items():
        assert schema["properties"][key]["enum"] == values
    assert schema["properties"]["tools"]["uniqueItems"] is True
    assert schema["properties"]["tools"]["items"]["enum"] == BASELINE["tools"]
    for key in ("max_tokens", "timeout_seconds"):
        assert schema["properties"][key]["minimum"] == 1
        assert schema["properties"][key]["maximum"] == BASELINE[key]


# Serialize token consumption and preserve old snapshots across changes and rollback.
def test_polling_and_rollback(reader):
    config, client, now, factory = reader
    with ThreadPoolExecutor(max_workers=8) as pool:
        snapshots = list(pool.map(lambda _: config.snapshot(), range(16)))
    original = snapshots[0]
    assert all(item is original for item in snapshots)
    factory.assert_called_once()
    sdk = factory.call_args.kwargs["config"]
    assert sdk.connect_timeout == 3 and sdk.read_timeout == 5
    assert sdk.retries == {"total_max_attempts": 1}
    client.start_configuration_session.assert_called_once_with(
        ApplicationIdentifier="application",
        EnvironmentIdentifier="environment",
        ConfigurationProfileIdentifier="profile",
        RequiredMinimumPollIntervalInSeconds=60,
    )
    client.get_latest_configuration.assert_called_once_with(
        ConfigurationToken="initial"
    )
    now.return_value = 159.99
    assert config.snapshot() is original
    now.return_value = 160
    client.get_latest_configuration.return_value = response(
        {**BASELINE, "tools": []}, "v2", "third"
    )
    changed = config.snapshot()
    assert changed.version == "v2" and changed.tools == ()
    assert original.version == "v1" and original.tools == tuple(BASELINE["tools"])
    client.get_latest_configuration.assert_called_with(ConfigurationToken="next")
    with pytest.raises(FrozenInstanceError):
        changed.version = "override"
    now.return_value = 220
    client.get_latest_configuration.return_value = response(BASELINE, "v1", "fourth")
    assert config.snapshot() == original
    client.get_latest_configuration.assert_called_with(ConfigurationToken="third")
    now.return_value = 280
    client.get_latest_configuration.return_value = response(None)
    assert config.snapshot() == original
    client.get_latest_configuration.assert_called_with(ConfigurationToken="fourth")


# Drop stale settings on outage and never replay an uncertain single-use token.
def test_transport_failure(reader):
    config, client, now, _ = reader
    config.snapshot()
    now.return_value = 160
    client.get_latest_configuration.side_effect = ReadTimeoutError(
        endpoint_url="private"
    )
    with pytest.raises(ReadTimeoutError):
        config.snapshot()
    with pytest.raises(ValueError):
        config.snapshot()
    assert client.get_latest_configuration.call_count == 2
    now.return_value = 220
    client.get_latest_configuration.side_effect = None
    client.get_latest_configuration.return_value = response()
    assert config.snapshot().version == "v1"
    assert client.start_configuration_session.call_count == 2


# Reject malformed service data and recover using the next token after the polling delay.
@pytest.mark.parametrize(
    "kind", ["empty", "large", "json", "mime", "version", "interval", "settings"]
)
def test_bad_response(reader, kind):
    config, client, now, _ = reader
    config.snapshot()
    now.return_value = 160
    result = response()
    if kind == "empty":
        config.current = None
        result = response(None)
    elif kind in ("large", "json"):
        result["Configuration"] = io.BytesIO(b"x" * (16385 if kind == "large" else 3))
    elif kind == "mime":
        result["ContentType"] = "text/plain"
    elif kind == "version":
        result["VersionLabel"] = ""
    elif kind == "interval":
        result["NextPollIntervalInSeconds"] = 59
    else:
        result = response({**BASELINE, "safety_provider": "off"})
    client.get_latest_configuration.return_value = result
    with pytest.raises(ValueError):
        config.snapshot()
    with pytest.raises(ValueError):
        config.snapshot()
    now.return_value = 220
    client.get_latest_configuration.return_value = response()
    assert config.snapshot().version == "v1"
    client.get_latest_configuration.assert_called_with(ConfigurationToken="next")


# Accept every memory mode and preserve exact values at both execution-budget boundaries.
@pytest.mark.parametrize("mode", ["off", "short", "full"])
@pytest.mark.parametrize("tokens,seconds", [(1, 1), (2048, 40)])
def test_valid_settings(mode, tokens, seconds):
    value = {
        **BASELINE,
        "memory": mode,
        "tools": [],
        "max_tokens": tokens,
        "timeout_seconds": seconds,
    }
    assert capabilities.validate(value, "release") == capabilities.Capabilities(
        "release", "chat", mode, (), tokens, seconds
    )


# An initial empty response cannot authorize generation without a validated configuration.
def test_initial_empty_response(reader):
    config, client, _, _ = reader
    client.get_latest_configuration.return_value = response(None)
    with pytest.raises(ValueError):
        config.snapshot()


# Accept the payload byte limit and reject valid JSON padded one byte beyond it.
@pytest.mark.parametrize("size", [16384, 16385])
def test_payload_boundary(reader, size):
    config, client, _, factory = reader
    payload = json.dumps(BASELINE).encode()
    stream = Mock(wraps=io.BytesIO(payload + b" " * (size - len(payload))))
    stream.__enter__ = Mock(return_value=stream)
    stream.__exit__ = Mock(return_value=False)
    result = response()
    result["Configuration"] = stream
    client.get_latest_configuration.return_value = result
    if size == 16384:
        assert config.snapshot().version == "v1"
    else:
        with pytest.raises(ValueError):
            config.snapshot()
    stream.read.assert_called_once_with(16385)
    factory.assert_called_once()
    assert factory.call_args.args == ("appconfigdata",)
    assert factory.call_args.kwargs["region_name"] == "eu-west-3"


# Enforce integer polling intervals including the maximum supported token lifetime.
@pytest.mark.parametrize("interval", [True, 59, 86400, 86401])
def test_interval_boundary(reader, interval):
    config, client, now, _ = reader
    result = response()
    result["NextPollIntervalInSeconds"] = interval
    client.get_latest_configuration.return_value = result
    if interval == 86400:
        first = config.snapshot()
        now.return_value = 86499.99
        assert config.snapshot() is first
        assert client.get_latest_configuration.call_count == 1
    else:
        with pytest.raises(ValueError):
            config.snapshot()


# Poll immediately even when the process clock starts exactly at its reference point.
def test_initial_poll_at_clock_origin(reader):
    config, client, now, _ = reader
    now.return_value = 0
    assert config.snapshot().version == "v1"
    client.get_latest_configuration.assert_called_once_with(
        ConfigurationToken="initial"
    )
