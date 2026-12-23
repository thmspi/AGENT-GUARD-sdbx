"""Managed prompt resolution regressions.

Purpose:
    Ensure only valid published prompt versions can reach an invocation.

Responsibilities:
    - Verify selection, template, variable and model validation fails closed.
    - Verify caching, immutability and rendering of schema-validated variables.
"""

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


def edited_client(role, edit):
    roles = {prompt_arn(i): name for i, name in enumerate(prompts.ROLES)}

    def build(promptIdentifier, promptVersion):
        value = response(promptIdentifier, roles[promptIdentifier])
        if roles[promptIdentifier] == role:
            edit(value["variants"][0])
        return value

    mock = Mock()
    mock.get_prompt.side_effect = build
    return mock


# Fail closed on template variable, size and model problems in an otherwise valid set.
@pytest.mark.parametrize(
    "edit",
    [
        lambda v: v["templateConfiguration"]["text"].update(text="  "),
        lambda v: v["templateConfiguration"]["text"].update(
            text="{{tools}}" + "x" * 7992
        ),
        lambda v: v["templateConfiguration"]["text"].update(text="No placeholder"),
        lambda v: v["templateConfiguration"]["text"].update(
            text="{{secret}} {{tools}}"
        ),
        lambda v: v["templateConfiguration"]["text"].update(
            inputVariables=[{"name": "secret"}]
        ),
        lambda v: v["templateConfiguration"]["text"].update(inputVariables=[]),
        lambda v: v.update(modelId="other-model"),
    ],
)
def test_rejects_malformed_template(edit):
    with pytest.raises(prompts.PromptUnavailable):
        prompts.resolve(
            selection(), MODEL, "eu-west-3", edited_client("research", edit)
        )


# Accept a template exactly at the size limit and a pinned matching model.
def test_accepts_boundary_template_and_matching_model():
    def edit(variant):
        variant["templateConfiguration"]["text"]["text"] = "{{tools}}" + "x" * 7991
        variant["modelId"] = MODEL

    result = prompts.resolve(
        selection(), MODEL, "eu-west-3", edited_client("research", edit)
    )
    assert len(result["research"].template) == 8000


# Accept a variable-free template whose provider response omits the variable list.
def test_accepts_omitted_variables():
    def edit(variant):
        del variant["templateConfiguration"]["text"]["inputVariables"]

    result = prompts.resolve(
        selection(), MODEL, "eu-west-3", edited_client("orchestrator", edit)
    )
    assert result["orchestrator"].render({}) == "You are the orchestrator. "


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


# Create the Bedrock Agent client lazily in the configured region with bounded timeouts.
def test_default_client_is_created_once(monkeypatch):
    created = client()
    factory = Mock(return_value=created)
    monkeypatch.setattr(prompts.boto3, "client", factory)
    monkeypatch.setattr(prompts, "_client", None)
    prompts.resolve(selection(), MODEL, "eu-west-3")
    prompts.clear_cache()
    prompts.resolve(selection(), MODEL, "eu-west-3")
    factory.assert_called_once()
    assert factory.call_args.args == ("bedrock-agent",)
    assert factory.call_args.kwargs["region_name"] == "eu-west-3"
    config = factory.call_args.kwargs["config"]
    assert (config.connect_timeout, config.read_timeout) == (3, 5)
    assert config.retries == {"total_max_attempts": 2, "mode": "standard"}
    assert created.get_prompt.call_count == 6
