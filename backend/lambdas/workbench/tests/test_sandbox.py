"""Code sandbox target regressions.

Purpose:
    Verify bounded, isolated code execution without AWS access.

Responsibilities:
    - Verify the configured interpreter, one session per call and its cleanup.
    - Verify input bounds, output validation and truncation.
"""

from unittest.mock import Mock

import pytest

import sandbox

INTERPRETER = "analysis_sandbox-abcdefghij"


def result(**content):
    return {"stream": [{"result": {"structuredContent": content, "content": []}}]}


@pytest.fixture
def service(monkeypatch):
    fake = Mock()
    fake.start_code_interpreter_session.return_value = {"sessionId": "session-1"}
    fake.invoke_code_interpreter.return_value = result(stdout="42\n", exitCode=0)
    factory = Mock(return_value=fake)
    monkeypatch.setattr(sandbox.boto3, "client", factory)
    return fake, factory


# Run in a fresh bounded session on the configured interpreter and stop it afterwards.
def test_runs_in_configured_session(service):
    fake, factory = service
    assert sandbox.run("print(6 * 7)") == {
        "stdout": "42\n",
        "stderr": "",
        "exit_code": 0,
    }
    assert factory.call_args.args == ("bedrock-agentcore",)
    assert factory.call_args.kwargs["region_name"] == "eu-west-3"
    config = factory.call_args.kwargs["config"]
    assert (config.connect_timeout, config.read_timeout) == (3, 30)
    assert config.retries == {"total_max_attempts": 1}
    start = fake.start_code_interpreter_session.call_args.kwargs
    assert start["codeInterpreterIdentifier"] == INTERPRETER
    assert start["sessionTimeoutSeconds"] == 60
    assert start["name"].startswith("analysis-") and len(start["name"]) == 21
    assert fake.invoke_code_interpreter.call_args.kwargs == {
        "codeInterpreterIdentifier": INTERPRETER,
        "sessionId": "session-1",
        "name": "executeCode",
        "arguments": {"language": "python", "code": "print(6 * 7)"},
    }
    fake.stop_code_interpreter_session.assert_called_once_with(
        codeInterpreterIdentifier=INTERPRETER, sessionId="session-1"
    )


# Stop the session after a failed call and tolerate a failed stop.
def test_stops_after_failure(service, caplog):
    fake, _ = service
    fake.invoke_code_interpreter.return_value = {"stream": []}
    fake.stop_code_interpreter_session.side_effect = RuntimeError("Private")
    with pytest.raises(ValueError):
        sandbox.run("print(1)")
    fake.stop_code_interpreter_session.assert_called_once()
    assert caplog.messages == ["Code session stop failed: RuntimeError"]
    assert "Private" not in caplog.text


# Refuse empty and oversized code before starting a session; accept the size limit.
@pytest.mark.parametrize("code", ["", " ", None, "x" * 8001])
def test_rejects_invalid_code(service, code):
    fake, _ = service
    with pytest.raises(ValueError):
        sandbox.run(code)
    fake.start_code_interpreter_session.assert_not_called()
    sandbox.run("x" * 8000)
    fake.start_code_interpreter_session.assert_called_once()


# Return failing user code as a result so the model can report the error.
def test_code_error_is_a_result(service):
    fake, _ = service
    fake.invoke_code_interpreter.return_value = result(
        stderr="ZeroDivisionError", exitCode=1
    )
    assert sandbox.run("1/0") == {
        "stdout": "",
        "stderr": "ZeroDivisionError",
        "exit_code": 1,
    }


# Truncate long output and mark it so partial output is not mistaken for complete.
def test_truncates_output(service):
    fake, _ = service
    fake.invoke_code_interpreter.return_value = result(
        stdout="a" * 8001, stderr="b" * 8000, exitCode=0
    )
    value = sandbox.run("print()")
    assert value["stdout"] == "a" * 8000 and value["stdout_truncated"] is True
    assert value["stderr"] == "b" * 8000 and "stderr_truncated" not in value


# Fail closed on malformed or service-error responses.
@pytest.mark.parametrize(
    "response",
    [
        {"stream": []},
        {"stream": [{"result": {}}, {"result": {}}]},
        {"stream": [{"accessDeniedException": {"message": "Private"}}]},
        result(stdout="x"),
        result(stdout=1, exitCode=0),
        result(stderr=None, exitCode=0),
        result(stdout="x", exitCode="0"),
        result(stdout="x", exitCode=True),
    ],
)
def test_malformed_response(service, response):
    fake, _ = service
    fake.invoke_code_interpreter.return_value = response
    with pytest.raises((ValueError, KeyError)):
        sandbox.run("print(1)")
    fake.stop_code_interpreter_session.assert_called_once()
