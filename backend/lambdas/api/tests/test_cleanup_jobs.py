"""Private cleanup job boundaries.

Purpose:
    Verify immediate revocation, queued cleanup and observable completion without AWS calls.

Responsibilities:
    - Keep public API requests separate from private worker execution.
    - Preserve failures for retries and isolate completion records by user and job.
"""

import json
from unittest.mock import Mock

import pytest
from botocore.exceptions import ReadTimeoutError
from test_ported_services import CONV, chat_turn

import cleanup_jobs
import history
import main

JOB = "00000000-0000-4000-8000-000000000001"
ENQUEUE = cleanup_jobs.enqueue


# Provide the real enqueue function with a stubbed Lambda service and owned archive.
@pytest.fixture
def queue(memory_service, monkeypatch):
    monkeypatch.setattr(cleanup_jobs, "enqueue", ENQUEUE)
    monkeypatch.setattr(cleanup_jobs, "uuid4", lambda: JOB)
    monkeypatch.setenv("CLEANUP_FUNCTION_ARN", "cleanup-worker")
    client = Mock()
    client.invoke.return_value = {"StatusCode": 202, "Payload": Mock()}
    factory = Mock(return_value=client)
    monkeypatch.setattr(cleanup_jobs.boto3, "client", factory)
    return client, factory


# A reset revokes recall before enqueueing and does not wait for physical deletion.
def test_reset_is_immediate(queue, memory_service, monkeypatch):
    history.save_turn("11111111-1111-4111-8111-111111111111", CONV, chat_turn())
    previous = history.active_profile("11111111-1111-4111-8111-111111111111")[
        "generation"
    ]
    cleanup = Mock(
        side_effect=AssertionError("cleanup must not run on the request path")
    )
    monkeypatch.setattr(history, "cleanup", cleanup)
    assert (
        history.write_history(
            "11111111-1111-4111-8111-111111111111", {"action": "forget"}
        )
        == JOB
    )
    assert (
        history.active_profile("11111111-1111-4111-8111-111111111111")["generation"]
        != previous
    )
    assert cleanup_jobs.status("11111111-1111-4111-8111-111111111111", JOB) == "pending"
    assert cleanup_jobs.status("22222222-2222-4222-8222-222222222222", JOB) is None
    assert (
        history.read_history("11111111-1111-4111-8111-111111111111")[0]["id"]
        == CONV["id"]
    )
    cleanup.assert_not_called()
    client, factory = queue
    client.invoke.assert_called_once_with(
        FunctionName="cleanup-worker",
        InvocationType="Event",
        Payload=json.dumps(
            {"user": "11111111-1111-4111-8111-111111111111", "jobId": JOB}
        ).encode(),
    )
    assert factory.call_args.args == ("lambda",)
    client.invoke.return_value["Payload"].close.assert_called_once_with()
    config = factory.call_args.kwargs["config"]
    assert config.connect_timeout == config.read_timeout == 3
    assert config.retries == {"total_max_attempts": 1}


# Worker completion is user-scoped, observable and idempotent on a repeated delivery.
def test_worker_completion(queue, memory_service, monkeypatch):
    cleanup_jobs.enqueue("11111111-1111-4111-8111-111111111111")
    cleanup = Mock()
    monkeypatch.setattr(history, "cleanup", cleanup)
    assert cleanup_jobs.run(
        {"user": "11111111-1111-4111-8111-111111111111", "jobId": JOB}
    ) == {"ok": True}
    assert (
        cleanup_jobs.status("11111111-1111-4111-8111-111111111111", JOB) == "complete"
    )
    assert cleanup_jobs.status("22222222-2222-4222-8222-222222222222", JOB) is None
    cleanup_jobs.run({"user": "11111111-1111-4111-8111-111111111111", "jobId": JOB})
    cleanup.assert_called_once_with("11111111-1111-4111-8111-111111111111")
    assert history.read_history("11111111-1111-4111-8111-111111111111") == []


# One worker run completes every job pending before it started, so a backlog costs one cleanup.
def test_worker_coalesces_pending_jobs(queue, memory_service, monkeypatch):
    user = "11111111-1111-4111-8111-111111111111"
    jobs = [f"00000000-0000-4000-8000-00000000000{n}" for n in (1, 2, 3, 4)]
    ids = iter(jobs)
    monkeypatch.setattr(cleanup_jobs, "uuid4", lambda: next(ids))
    for _ in jobs[:3]:
        cleanup_jobs.enqueue(user)
    # A job queued while the cleanup runs was not covered by it and must stay pending.
    cleanup = Mock(side_effect=lambda _user: cleanup_jobs.enqueue(user))
    monkeypatch.setattr(history, "cleanup", cleanup)
    cleanup_jobs.run({"user": user, "jobId": jobs[0]})
    assert [cleanup_jobs.status(user, job) for job in jobs] == [
        "complete",
        "complete",
        "complete",
        "pending",
    ]
    cleanup_jobs.run({"user": user, "jobId": jobs[1]})
    cleanup.assert_called_once_with(user)


# Worker failure remains pending and propagates so Lambda can retry or dead-letter the job.
def test_worker_failure(queue, memory_service, monkeypatch):
    cleanup_jobs.enqueue("11111111-1111-4111-8111-111111111111")
    monkeypatch.setattr(history, "cleanup", Mock(side_effect=RuntimeError("failure")))
    with pytest.raises(RuntimeError):
        cleanup_jobs.run({"user": "11111111-1111-4111-8111-111111111111", "jobId": JOB})
    assert cleanup_jobs.status("11111111-1111-4111-8111-111111111111", JOB) == "pending"


# Queue rejection leaves revocation committed and cleanup visibly pending for a later retry.
@pytest.mark.parametrize("outcome", [200, ReadTimeoutError(endpoint_url="synthetic")])
def test_enqueue_failure(queue, memory_service, outcome):
    history.save_turn("11111111-1111-4111-8111-111111111111", CONV, chat_turn())
    previous = history.active_profile("11111111-1111-4111-8111-111111111111")[
        "generation"
    ]
    client, _ = queue
    if isinstance(outcome, Exception):
        client.invoke.side_effect = outcome
    else:
        client.invoke.return_value = {"StatusCode": outcome, "Payload": Mock()}
    with pytest.raises((RuntimeError, ReadTimeoutError)):
        history.write_history(
            "11111111-1111-4111-8111-111111111111", {"action": "forget"}
        )
    assert (
        history.active_profile("11111111-1111-4111-8111-111111111111")["generation"]
        != previous
    )
    assert cleanup_jobs.status("11111111-1111-4111-8111-111111111111", JOB) == "pending"


# Reject malformed private events and prevent a job from selecting another user's cleanup state.
@pytest.mark.parametrize(
    "event",
    [
        None,
        {},
        {"user": "11111111-1111-4111-8111-111111111111"},
        {"user": "11111111-1111-4111-8111-111111111111", "jobId": "bad"},
        {"user": "", "jobId": JOB},
        {"user": "x" * 129, "jobId": JOB},
        {"user": 1, "jobId": JOB},
        {
            "user": "11111111-1111-4111-8111-111111111111",
            "jobId": JOB,
            "httpMethod": "POST",
        },
        {"user": "22222222-2222-4222-8222-222222222222", "jobId": JOB},
    ],
)
def test_worker_rejects_invalid_jobs(queue, memory_service, event):
    cleanup_jobs.enqueue("11111111-1111-4111-8111-111111111111")
    with pytest.raises(ValueError):
        cleanup_jobs.run(event)


# Only the deployment-selected private worker mode bypasses API routing; worker failures must escape.
def test_worker_handler(queue, memory_service, monkeypatch):
    from test_api import CTX

    cleanup_jobs.enqueue("11111111-1111-4111-8111-111111111111")
    monkeypatch.setenv("CLEANUP_WORKER", "true")
    assert main.lambda_handler(
        {"user": "11111111-1111-4111-8111-111111111111", "jobId": JOB}, CTX
    ) == {"ok": True}
    with pytest.raises(RuntimeError, match="^Memory cleanup failed$"):
        main.lambda_handler(
            {"user": "22222222-2222-4222-8222-222222222222", "jobId": JOB}, CTX
        )


# Public status requests read only the authenticated user's job and validate their shape.
def test_status_route(queue, memory_service):
    from test_history_round_trip import call

    cleanup_jobs.enqueue("11111111-1111-4111-8111-111111111111")
    assert call(
        "11111111-1111-4111-8111-111111111111",
        {"action": "cleanup_status", "jobId": JOB},
    ) == (
        200,
        {"state": "pending"},
    )
    assert call(
        "22222222-2222-4222-8222-222222222222",
        {"action": "cleanup_status", "jobId": JOB},
    ) == (
        200,
        {"state": None},
    )
    for value in [
        {"action": "cleanup_status"},
        {"action": "cleanup_status", "jobId": "bad"},
        {
            "action": "cleanup_status",
            "jobId": JOB,
            "user": "22222222-2222-4222-8222-222222222222",
        },
    ]:
        assert call("11111111-1111-4111-8111-111111111111", value)[0] == 400


# Malformed job metadata must never be treated as successful cleanup.
def test_invalid_status_metadata(queue, memory_service):
    cleanup_jobs.enqueue("11111111-1111-4111-8111-111111111111")
    event = next(
        event
        for event in memory_service.events.values()
        if event["sessionId"].startswith("cleanup-")
    )
    event["metadata"]["state"]["stringValue"] = "foreign"
    with pytest.raises(ValueError):
        cleanup_jobs.status("11111111-1111-4111-8111-111111111111", JOB)


# Public HTTP requests cannot select private worker mode or a different cleanup subject.
def test_public_request_cannot_select_worker(queue, memory_service, monkeypatch):
    from test_history_round_trip import call

    monkeypatch.delenv("CLEANUP_WORKER", raising=False)
    assert (
        call(
            "11111111-1111-4111-8111-111111111111",
            {
                "action": "cleanup",
                "user": "22222222-2222-4222-8222-222222222222",
                "CLEANUP_WORKER": "true",
            },
        )[0]
        == 400
    )


# Job status reads never load payloads, and pending/completed records contain no conversation text.
def test_job_storage_contract(queue, memory_service):
    user = "11111111-1111-4111-8111-111111111111"
    cleanup_jobs.enqueue(user)
    memory_service.reads.clear()
    cleanup_jobs.run({"user": user, "jobId": JOB})
    assert all(
        not args["includePayloads"]
        for method, args in memory_service.reads
        if method == "list_events"
    )
    events = [
        event
        for event in memory_service.events.values()
        if event["sessionId"] == f"cleanup-{JOB}"
    ]
    assert len(events) == 2
    assert all(history.archive.content(event) == {} for event in events)


# A first reset establishes a strictly positive generation timestamp even at the clock origin.
def test_first_reset_at_clock_origin(memory_service, monkeypatch):
    monkeypatch.setattr(history, "now_ms", lambda: 0)
    history.reset_profile("first-user")
    assert history.active_profile("first-user")["issued"] == 1


# Repeated revocation neither reloads payloads nor writes another deletion marker.
def test_revocation_is_idempotent(memory_service):
    history.save_turn("alice", CONV, chat_turn())
    memory_service.reads.clear()
    history.revoke_conversation("alice", CONV["id"])
    count = len(memory_service.events)
    history.revoke_conversation("alice", CONV["id"])
    assert len(memory_service.events) == count
    assert all(
        not args["includePayloads"]
        for method, args in memory_service.reads
        if method == "list_events"
    )


# Invalid subjects and job IDs are rejected before looking up or executing any job.
@pytest.mark.parametrize(
    "event",
    [
        {"user": "invalid", "jobId": JOB},
        {"user": "11111111-1111-4111-8111-111111111111", "jobId": "invalid"},
    ],
)
def test_worker_validates_before_lookup(monkeypatch, event):
    lookup = Mock(return_value="pending")
    monkeypatch.setattr(cleanup_jobs, "status", lookup)
    with pytest.raises(ValueError):
        cleanup_jobs.run(event)
    lookup.assert_not_called()


# Preserve the existing canonical deletion token when splitting revocation from physical cleanup.
def test_revocation_token_contract(memory_service):
    history.save_turn("alice", CONV, chat_turn())
    history.revoke_conversation("alice", CONV["id"])
    args = memory_service.client.create_event.call_args.kwargs
    assert args["clientToken"] == history.archive.digest(
        history.archive.encode([history.archive.actor("alice"), CONV["id"], "delete"])
    )
