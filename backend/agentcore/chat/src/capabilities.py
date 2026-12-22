"""Versioned Runtime capabilities.

Purpose:
    Freeze a validated AppConfig configuration for each authenticated invocation.

Responsibilities:
    - Serialize single-use polling tokens and respect service polling intervals.
    - Reject unsupported capabilities and fail closed when refresh fails.
    - Keep model selection inside the deployment's IAM-backed allowlist.
"""

import json
import os
import threading
import time
from dataclasses import dataclass

import boto3
from botocore.config import Config


@dataclass(frozen=True)
class Capabilities:
    version: str
    model_profile: str
    memory: str
    tools: tuple[str, ...]
    max_tokens: int
    timeout_seconds: int


def validate(value, version):
    if not isinstance(value, dict) or set(value) != {
        "schema_version",
        "model_profile",
        "memory",
        "tools",
        "safety_provider",
        "max_tokens",
        "timeout_seconds",
    }:
        raise ValueError
    if (
        type(value["schema_version"]) is not int
        or value["schema_version"] != 1
        or value["model_profile"] != "chat"
        or value["memory"] not in ("off", "short", "full")
        or value["safety_provider"] != "bedrock"
        or not isinstance(value["tools"], list)
        or any(
            tool not in ("read_document", "list_demo_catalog")
            for tool in value["tools"]
        )
        or len(set(value["tools"])) != len(value["tools"])
        or type(value["max_tokens"]) is not int
        or not 1 <= value["max_tokens"] <= 2048
        or type(value["timeout_seconds"]) is not int
        or not 1 <= value["timeout_seconds"] <= 40
        or not isinstance(version, str)
        or not version.strip()
    ):
        raise ValueError
    return Capabilities(
        version,
        value["model_profile"],
        value["memory"],
        tuple(value["tools"]),
        value["max_tokens"],
        value["timeout_seconds"],
    )


class Configuration:
    def __init__(self):
        self.lock = threading.Lock()
        self.client = None
        self.token = None
        self.current = None
        self.next_poll = 0

    def snapshot(self):
        with self.lock:
            if time.monotonic() < self.next_poll:
                if self.current is None:
                    raise ValueError
                return self.current
            try:
                if self.client is None:
                    self.client = boto3.client(
                        "appconfigdata",
                        region_name=os.environ["AWS_REGION"],
                        config=Config(
                            connect_timeout=3,
                            read_timeout=5,
                            retries={"total_max_attempts": 1},
                        ),
                    )
                if self.token is None:
                    self.token = self.client.start_configuration_session(
                        ApplicationIdentifier=os.environ["APPCONFIG_APPLICATION_ID"],
                        EnvironmentIdentifier=os.environ["APPCONFIG_ENVIRONMENT_ID"],
                        ConfigurationProfileIdentifier=os.environ[
                            "APPCONFIG_PROFILE_ID"
                        ],
                        RequiredMinimumPollIntervalInSeconds=60,
                    )["InitialConfigurationToken"]
                # A transport error may consume the token; never retry it.
                token, self.token = self.token, None
                response = self.client.get_latest_configuration(
                    ConfigurationToken=token
                )
                self.token = response["NextPollConfigurationToken"]
                interval = response["NextPollIntervalInSeconds"]
                if type(interval) is not int or not 60 <= interval <= 86400:
                    raise ValueError
                self.next_poll = time.monotonic() + interval
                with response["Configuration"] as stream:
                    payload = stream.read(16385)
                if len(payload) > 16384:
                    raise ValueError
                if payload:
                    if response["ContentType"] != "application/json":
                        raise ValueError
                    self.current = validate(
                        json.loads(payload), response["VersionLabel"]
                    )
                if self.current is None:
                    raise ValueError
                return self.current
            except Exception:
                self.current = None
                # Back off even after an uncertain transport failure or bad payload.
                self.next_poll = max(self.next_poll, time.monotonic() + 60)
                raise


configuration = Configuration()
