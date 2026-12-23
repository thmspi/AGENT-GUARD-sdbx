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
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

import boto3
from botocore.config import Config
from jsonschema import Draft4Validator

VALIDATOR = Draft4Validator(
    json.loads(Path(__file__).with_name("capabilities.schema.json").read_text())
)


@dataclass(frozen=True)
class Capabilities:
    version: str
    model_profile: str
    memory: str
    tools: tuple[str, ...]
    prompts: MappingProxyType
    max_tokens: int
    timeout_seconds: int
    resources: MappingProxyType


def validate(value, version):
    if (
        not VALIDATOR.is_valid(value)
        or not isinstance(version, str)
        or not version.strip()
    ):
        raise ValueError
    return Capabilities(
        version,
        value["model_profile"],
        value["memory"],
        tuple(value["tools"]),
        MappingProxyType(
            {
                role: MappingProxyType(dict(item))
                for role, item in value["prompts"].items()
            }
        ),
        value["max_tokens"],
        value["timeout_seconds"],
        MappingProxyType(
            {
                **value["resources"],
                "long_term_strategies": MappingProxyType(
                    dict(value["resources"]["long_term_strategies"])
                ),
            }
        ),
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


active_configuration = ContextVar("active_configuration")


def resource(name):
    return active_configuration.get().resources[name]
