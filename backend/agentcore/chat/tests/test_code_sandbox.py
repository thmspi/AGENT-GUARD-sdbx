"""Code sandbox regressions.

Purpose:
    Verify bounded, isolated analysis code execution without AWS access.

Responsibilities:
    - Verify session lifecycle, configured interpreter use and request bounds.
    - Verify output validation, truncation, safety checks and fail-closed errors.
"""

import json
from unittest.mock import Mock

import pytest

import code_sandbox
from protected_tools import ToolSafetyError
from safety import Decision

INTERPRETER = "analysis_sandbox-abcdefghij"


def result(**content):
    return {"stream": [{"result": {"structuredContent": content, "content": []}}]}


@pytest.fixture
def service(monkeypatch):
    fake = Mock()
    fake.start_code_interpreter_session.return_value = {"sessionId": "session-1"}
    fake.invoke_code_interpreter.return_value = result(stdout="42\n", exitCode=0)
    factory = Mock(return_value=fake)
    monkeypatch.setattr(code_sandbox.boto3, "client", factory)
    check = Mock(return_value=Decision.ALLOWED)
    monkeypatch.setattr(code_sandbox, "check", check)
    return fake, factory, check


# Start one bounded session on the configured interpreter and reuse it for the request.
def test_runs_in_configured_session(service):
    fake, factory, check = service
    sandbox = code_sandbox.CodeSandbox()
    first = sandbox.run("print(6 * 7)")
    assert json.loads(first) == {"stdout": "42\n", "stderr": "", "exit_code": 0}
    sandbox.run("print(1)")
    factory.assert_called_once()
    assert factory.call_args.args == ("bedrock-agentcore",)
    assert factory.call_args.kwargs["region_name"] == "eu-west-3"
    config = factory.call_args.kwargs["config"]
    assert (config.connect_timeout, config.read_timeout) == (3, 30)
    assert config.retries == {"total_max_attempts": 1}
    start = fake.start_code_interpreter_session.call_args.kwargs
    assert start["codeInterpreterIdentifier"] == INTERPRETER
    assert start["sessionTimeoutSeconds"] == 60
    assert start["name"].startswith("analysis-") and len(start["name"]) == 21
    fake.start_code_interpreter_session.assert_called_once()
    assert fake.invoke_code_interpreter.call_args_list[0].kwargs == {
        "codeInterpreterIdentifier": INTERPRETER,
        "sessionId": "session-1",
        "name": "executeCode",
        "arguments": {"language": "python", "code": "print(6 * 7)"},
    }
    check.assert_called_with(json.dumps(json.loads(first)), "INPUT")


# Stop the session once and tolerate a failed stop because the timeout still bounds it.
def test_close(service, caplog):
    fake, _, _ = service
    sandbox = code_sandbox.CodeSandbox()
    sandbox.close()
    fake.stop_code_interpreter_session.assert_not_called()
    sandbox.run("print(1)")
    sandbox.close()
    sandbox.close()
    fake.stop_code_interpreter_session.assert_called_once_with(
        codeInterpreterIdentifier=INTERPRETER, sessionId="session-1"
    )
    sandbox.run("print(1)")
    fake.stop_code_interpreter_session.side_effect = RuntimeError("Private")
    sandbox.close()
    assert "Code session stop failed: RuntimeError" in caplog.messages
    assert "Private" not in caplog.text


# Refuse empty, oversized and excess executions before calling the service.
@pytest.mark.parametrize("code", ["", " ", None, "x" * 8001])
def test_rejects_invalid_code(service, code):
    fake, _, _ = service
    sandbox = code_sandbox.CodeSandbox()
    with pytest.raises(ValueError):
        sandbox.run(code)
    fake.start_code_interpreter_session.assert_not_called()
    with pytest.raises(ValueError):
        sandbox.run("print(1)")


# Accept code at the size limit and stop after the execution limit.
def test_execution_bounds(service):
    fake, _, _ = service
    sandbox = code_sandbox.CodeSandbox()
    sandbox.run("x" * 8000)
    sandbox.run("print(1)")
    with pytest.raises(ValueError):
        sandbox.run("print(2)")
    assert fake.invoke_code_interpreter.call_count == 2


# Return failing user code to the model so it can report or correct the error.
def test_code_error_is_a_result(service):
    fake, _, _ = service
    fake.invoke_code_interpreter.return_value = result(
        stderr="ZeroDivisionError", exitCode=1
    )
    value = json.loads(code_sandbox.CodeSandbox().run("1/0"))
    assert value == {"stdout": "", "stderr": "ZeroDivisionError", "exit_code": 1}


# Truncate long output and mark it so partial output is not mistaken for complete.
def test_truncates_output(service):
    fake, _, _ = service
    fake.invoke_code_interpreter.return_value = result(
        stdout="a" * 8001, stderr="b" * 8000, exitCode=0
    )
    value = json.loads(code_sandbox.CodeSandbox().run("print()"))
    assert value["stdout"] == "a" * 8000 and value["stdout_truncated"] is True
    assert value["stderr"] == "b" * 8000 and "stderr_truncated" not in value


# Fail closed on malformed or service-error responses without exposing details.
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
def test_malformed_response(service, response, caplog):
    fake, _, _ = service
    fake.invoke_code_interpreter.return_value = response
    sandbox = code_sandbox.CodeSandbox()
    with pytest.raises(ValueError):
        sandbox.run("print(1)")
    assert isinstance(sandbox.failure, ValueError)
    assert "Private" not in caplog.text
    assert caplog.messages[-1] in {
        "Code execution failed: ValueError",
        "Code execution failed: KeyError",
    }


# Block unsafe output and treat an unavailable safety check as a failure.
@pytest.mark.parametrize(
    "decision,error",
    [(Decision.BLOCKED, ToolSafetyError), (Decision.SERVICE_ERROR, ValueError)],
)
def test_output_safety(service, decision, error):
    _, _, check = service
    check.return_value = decision
    sandbox = code_sandbox.CodeSandbox()
    with pytest.raises(error):
        sandbox.run("print(1)")
    assert type(sandbox.failure) is error


# Expose one execution tool that runs through the bounded adapter.
def test_tool(service):
    import asyncio

    (execute,) = code_sandbox.CodeSandbox().tools()
    assert execute.tool_name == "execute_python"
    assert json.loads(asyncio.run(execute("print(6 * 7)")))["stdout"] == "42\n"


# Preserve non-ASCII output verbatim for the model and the safety check.
def test_unicode_output(service):
    fake, _, check = service
    fake.invoke_code_interpreter.return_value = result(stdout="Énergie", exitCode=0)
    text = code_sandbox.CodeSandbox().run("print('Énergie')")
    assert "Énergie" in text
    assert check.call_args.args[0] == text
