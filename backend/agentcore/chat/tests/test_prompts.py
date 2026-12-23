"""Managed prompt resolution regressions.

Purpose:
    Ensure only valid published prompt versions can reach an invocation.

Responsibilities:
    - Verify selection, template, variable and model validation fails closed.
    - Verify caching, immutability and rendering of schema-validated variables.
"""

import copy
from unittest.mock import Mock

import pytest

import prompts

ACCOUNT = "123456789012"
MODEL = f"arn:aws:bedrock:eu-west-3:{ACCOUNT}:inference-profile/eu.model-v1"


def prompt_arn(index):
    return f"arn:aws:bedrock:eu-west-3:{ACCOUNT}:prompt/ABCDEFGH{index:02d}"


def selection():
    return {
        role: {"arn": prompt_arn(i), "version": "3", "variant": "default"}
        for i, role in enumerate(prompts.ROLES)
    }


def response(arn, role, **changes):
    variables = sorted(prompts.EXPECTED_VARIABLES[role])
    value = {
        "arn": f"{arn}:3",
        "version": "3",
        "variants": [
            {
                "name": "default",
                "templateType": "TEXT",
                "templateConfiguration": {
                    "text": {
                        "text": "You are the "
                        + role
                        + ". "
                        + " ".join("{{" + v + "}}" for v in variables),
                        "inputVariables": [{"name": v} for v in variables],
                    }
                },
            }
        ],
    }
    value.update(changes)
    return value


def client(**changes):
    roles = {prompt_arn(i): role for i, role in enumerate(prompts.ROLES)}
    mock = Mock()
    mock.get_prompt.side_effect = lambda promptIdentifier, promptVersion: response(
        promptIdentifier, roles[promptIdentifier], **changes
    )
    return mock


@pytest.fixture(autouse=True)
def empty_cache():
    prompts.clear_cache()


# Resolve every role to its explicit published version and render validated variables.
def test_resolves_published_set_and_renders():
    mock = client()
    result = prompts.resolve(selection(), MODEL, "eu-west-3", mock)
    assert set(result) == set(prompts.ROLES)
    assert mock.get_prompt.call_args_list[0].kwargs == {
        "promptIdentifier": prompt_arn(0),
        "promptVersion": "3",
    }
    assert (
        result["research"].render({"tools": "read_document"}).endswith("read_document")
    )
    assert result["research"].identity == {
        "role": "research",
        "variant": "default",
        "prompt_version": "3",
    }


# Prevent mutation of a frozen prompt set after resolution.
def test_prompt_set_is_immutable():
    result = prompts.resolve(selection(), MODEL, "eu-west-3", client())
    with pytest.raises(TypeError):
        result["research"] = None


# Reuse validated versions without refetching them.
def test_cache_reuses_version():
    mock = client()
    prompts.resolve(selection(), MODEL, "eu-west-3", mock)
    prompts.resolve(selection(), MODEL, "eu-west-3", mock)
    assert mock.get_prompt.call_count == 3


# Bound the cache so many versions cannot grow memory without limit.
def test_cache_is_bounded(monkeypatch):
    monkeypatch.setattr(prompts, "CACHE_LIMIT", 2)
    prompts.resolve(selection(), MODEL, "eu-west-3", client())
    assert len(prompts._cache) == 2


# Reject DRAFT, floating, extra-field and missing-role selections before any call.
@pytest.mark.parametrize(
    "mutate",
    [
        lambda s: s["research"].update(version="DRAFT"),
        lambda s: s["research"].update(version="0"),
        lambda s: s["research"].update(arn="prompt/ABCDEFGHIJ"),
        lambda s: s["research"].update(variant="bad variant"),
        lambda s: s["research"].update(extra="x"),
        lambda s: s.pop("analysis"),
        lambda s: s.update(unknown=s["research"]),
    ],
)
def test_rejects_invalid_selection(mutate):
    chosen = selection()
    mutate(chosen)
    mock = client()
    with pytest.raises(prompts.PromptUnavailable):
        prompts.resolve(chosen, MODEL, "eu-west-3", mock)
    mock.get_prompt.assert_not_called()


# Fail closed on mismatched, missing, malformed or incompatible published content.
@pytest.mark.parametrize(
    "changes",
    [
        {"version": "4"},
        {"arn": prompt_arn(9) + ":3"},
        {"variants": []},
        {"variants": [{"name": "other"}]},
        {"variants": [{"name": "default", "templateType": "CHAT"}]},
    ],
)
def test_rejects_unexpected_response(changes):
    with pytest.raises(prompts.PromptUnavailable):
        prompts.resolve(selection(), MODEL, "eu-west-3", client(**changes))


# Fail closed on template variable, size and model problems.
@pytest.mark.parametrize(
    "edit",
    [
        lambda v: v["templateConfiguration"]["text"].update(text="  "),
        lambda v: v["templateConfiguration"]["text"].update(text="x" * 8001),
        lambda v: v["templateConfiguration"]["text"].update(
            text="{{secret}} {{tools}}"
        ),
        lambda v: v["templateConfiguration"]["text"].update(
            inputVariables=[{"name": "secret"}]
        ),
        lambda v: v.update(modelId="other-model"),
    ],
)
def test_rejects_malformed_template(edit):
    def build(promptIdentifier, promptVersion):
        value = response(promptIdentifier, "research")
        edit(value["variants"][0])
        return value

    mock = Mock()
    mock.get_prompt.side_effect = build
    with pytest.raises(prompts.PromptUnavailable):
        prompts.resolve(selection(), MODEL, "eu-west-3", mock)


# Accept a prompt pinned to the selected profile's model identifier.
def test_accepts_matching_model():
    def build(promptIdentifier, promptVersion):
        role = prompts.ROLES[int(promptIdentifier[-2:])]
        value = response(promptIdentifier, role)
        value["variants"][0]["modelId"] = "eu.model-v1"
        return value

    mock = Mock()
    mock.get_prompt.side_effect = build
    assert prompts.resolve(selection(), MODEL, "eu-west-3", mock)


# Treat denied or unavailable provider calls as unresolved prompts.
def test_provider_failure_fails_closed():
    mock = Mock()
    mock.get_prompt.side_effect = RuntimeError
    with pytest.raises(prompts.PromptUnavailable):
        prompts.resolve(selection(), MODEL, "eu-west-3", mock)


# Refuse variables that are missing, extra, non-string or carry template syntax.
@pytest.mark.parametrize(
    "values",
    [{}, {"tools": "a", "x": "b"}, {"tools": 1}, {"tools": "{{tools}}"}, None],
)
def test_render_rejects_invalid_values(values):
    result = prompts.resolve(selection(), MODEL, "eu-west-3", client())
    with pytest.raises(prompts.PromptUnavailable):
        result["research"].render(values)


# Create the Bedrock Agent client lazily with bounded timeouts and reuse it.
def test_default_client_is_created_once(monkeypatch):
    created = Mock()
    factory = Mock(return_value=created)
    monkeypatch.setattr(prompts.boto3, "client", factory)
    monkeypatch.setattr(prompts, "_client", None)
    assert prompts._bedrock("eu-west-3") is created
    assert prompts._bedrock("eu-west-3") is created
    factory.assert_called_once()
    assert copy.copy(factory.call_args.args) == ("bedrock-agent",)
