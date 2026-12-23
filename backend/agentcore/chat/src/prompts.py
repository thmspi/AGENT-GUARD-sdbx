"""Managed role prompts.

Purpose:
    Resolve published Bedrock Prompt Management versions into an immutable prompt set.

Responsibilities:
    - Request only the explicit published versions selected by validated AppConfig.
    - Validate template format, variables and model compatibility, failing closed.
    - Cache validated versions with a bound and render only schema-validated variables.
"""

import re
import threading
from dataclasses import dataclass
from types import MappingProxyType

import boto3
from botocore.config import Config

ROLES = ("orchestrator", "research", "analysis")
# Variables each role template must declare; no other placeholder is accepted.
EXPECTED_VARIABLES = MappingProxyType(
    {
        "orchestrator": frozenset(),
        "research": frozenset({"tools"}),
        "analysis": frozenset({"tools"}),
    }
)
PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z0-9_]+)\s*\}\}")
VALUE = re.compile(r"^[A-Za-z0-9_, -]{0,200}$")
MAX_TEMPLATE_CHARACTERS = 8000
CACHE_LIMIT = 32


class PromptUnavailable(ValueError):
    """A prompt could not be resolved safely; the invocation must not proceed."""


@dataclass(frozen=True)
class ResolvedPrompt:
    role: str
    variant: str
    version: str
    template: str

    def render(self, values):
        expected = EXPECTED_VARIABLES[self.role]
        if (
            not isinstance(values, dict)
            or set(values) != expected
            or not all(
                isinstance(v, str) and VALUE.fullmatch(v) for v in values.values()
            )
        ):
            raise PromptUnavailable
        return PLACEHOLDER.sub(lambda m: values[m.group(1)], self.template)

    @property
    def identity(self):
        """Return only non-content identifiers that may appear in traces."""
        return {
            "role": self.role,
            "variant": self.variant,
            "prompt_version": self.version,
        }


_client = None
_cache = {}
_lock = threading.Lock()


def _bedrock(region):
    global _client
    if _client is None:
        _client = boto3.client(
            "bedrock-agent",
            region_name=region,
            config=Config(
                connect_timeout=3,
                read_timeout=5,
                retries={"total_max_attempts": 2, "mode": "standard"},
            ),
        )
    return _client


def _fetch(role, item, model_profile, client):
    response = client.get_prompt(
        promptIdentifier=item["arn"], promptVersion=item["version"]
    )
    # A missing variant raises StopIteration, which resolve() reports as unavailable.
    variant = next(v for v in response["variants"] if v["name"] == item["variant"])
    if (
        response["arn"] not in {item["arn"], f"{item['arn']}:{item['version']}"}
        or response["version"] != item["version"]
        or variant["templateType"] != "TEXT"
    ):
        raise PromptUnavailable
    model_id = variant.get("modelId")
    if model_id is not None and model_id != model_profile:
        raise PromptUnavailable
    text = variant["templateConfiguration"]["text"]
    template = text["text"]
    declared = {v["name"] for v in text.get("inputVariables", [])}
    used = set(PLACEHOLDER.findall(template))
    expected = EXPECTED_VARIABLES[role]
    if (
        not template.strip()
        or len(template) > MAX_TEMPLATE_CHARACTERS
        or declared != expected
        or used != expected
    ):
        raise PromptUnavailable
    return ResolvedPrompt(role, item["variant"], item["version"], template)


def resolve(selection, model_profile, region, client=None):
    """Resolve a schema-validated selection into a read-only role-to-prompt mapping."""
    resolved = {}
    try:
        for role in ROLES:
            item = selection[role]
            key = (item["arn"], item["version"], item["variant"], role, model_profile)
            with _lock:
                prompt = _cache.get(key)
            if prompt is None:
                prompt = _fetch(role, item, model_profile, client or _bedrock(region))
                with _lock:
                    if len(_cache) >= CACHE_LIMIT:
                        _cache.pop(next(iter(_cache)))
                    _cache[key] = prompt
            resolved[role] = prompt
    except PromptUnavailable:
        raise
    except Exception as error:
        raise PromptUnavailable from error
    return MappingProxyType(resolved)


def clear_cache():
    with _lock:
        _cache.clear()
