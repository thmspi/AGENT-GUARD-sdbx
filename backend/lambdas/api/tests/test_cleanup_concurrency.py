"""Bounded archive cleanup concurrency.

Purpose:
    Keep accumulated archive history from serializing independent remote reads.

Responsibilities:
    - Bound concurrent job-status and conversation cleanup operations.
    - Preserve user scope, retirement boundaries and failure propagation.
"""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event, Lock
from unittest.mock import Mock

import pytest

import cleanup_jobs
import history


# Each cleanup phase permits four remote operations and holds excess work until capacity is free.
@pytest.mark.parametrize("phase", ["jobs", "conversations"])
def test_cleanup_concurrency_bound(monkeypatch, phase):
    release = Event()
    first_wave = Event()
    excess = Event()
    lock = Lock()
    active = 0

    def remote(*args, **kwargs):
        nonlocal active
        with lock:
            active += 1
            if active == 4:
                first_wave.set()
            if active > 4:
                excess.set()
        assert release.wait(5)
        with lock:
            active -= 1
        return "pending"

    if phase == "jobs":
        monkeypatch.setattr(
            cleanup_jobs.archive,
            "sessions",
            lambda _: [f"cleanup-{n}" for n in range(8)],
        )
        monkeypatch.setattr(cleanup_jobs, "status", remote)
        operation = cleanup_jobs.pending
    else:
        monkeypatch.setattr(history, "profile_generations", lambda _: {})
        monkeypatch.setattr(history, "active_profile", lambda _: None)
        monkeypatch.setattr(
            history,
            "all_conversations",
            lambda *_, **__: [{"deleted": False} for _ in range(8)],
        )
        monkeypatch.setattr(history, "clean_conversation", remote)
        monkeypatch.setenv("AGENTCORE_LONG_TERM_MEMORY_ID", "long")
        operation = history.cleanup

    with ThreadPoolExecutor(max_workers=1) as caller:
        result = caller.submit(operation, "synthetic-user")
        try:
            assert first_wave.wait(5)
            assert not excess.wait(0.1)
        finally:
            release.set()
        result.result(timeout=5)


# Scan independent cleanup statuses concurrently while retaining only pending jobs.
def test_pending_status_concurrency(monkeypatch):
    jobs = [f"00000000-0000-4000-8000-{number:012d}" for number in range(8)]
    monkeypatch.setattr(
        cleanup_jobs.archive,
        "sessions",
        lambda _: ["profile", *[f"cleanup-{job}" for job in jobs]],
    )
    barrier = Barrier(4, timeout=5)

    def status(user, job):
        assert user == "synthetic-user"
        barrier.wait()
        return "pending" if jobs.index(job) % 2 == 0 else "complete"

    monkeypatch.setattr(cleanup_jobs, "status", status)
    assert cleanup_jobs.pending("synthetic-user") == jobs[::2]


# Clean independent conversations concurrently without losing retirement or purge ordering.
def test_conversation_cleanup_concurrency(monkeypatch):
    items = [{"id": str(number), "deleted": number % 2 == 0} for number in range(8)]
    monkeypatch.setattr(
        history, "profile_generations", lambda _: {"old": 1, "active": 2}
    )
    monkeypatch.setattr(history, "active_profile", lambda _: {"generation": "active"})
    monkeypatch.setattr(history, "all_conversations", lambda user, **_: items)
    monkeypatch.setattr(history.archive, "actor_sessions", lambda *_: [])
    monkeypatch.setenv("AGENTCORE_LONG_TERM_MEMORY_ID", "long")
    records = Mock()
    monkeypatch.setattr(history.archive, "delete_records", records)
    barrier = Barrier(4, timeout=5)
    cleaned = set()
    purged = set()
    lock = Lock()

    def clean(user, item, generations, *, retired):
        assert user == "synthetic-user"
        assert generations == {"old": 1, "active": 2}
        assert retired == {"old"}
        barrier.wait()
        with lock:
            cleaned.add(item["id"])

    def purge(user, identifier):
        assert user == "synthetic-user"
        with lock:
            assert identifier in cleaned
            purged.add(identifier)

    monkeypatch.setattr(history, "clean_conversation", clean)
    monkeypatch.setattr(history, "purge_archive", purge)
    history.cleanup("synthetic-user")
    assert cleaned == {item["id"] for item in items}
    assert purged == {item["id"] for item in items if item["deleted"]}
    assert records.call_count == 3


# A failed conversation sweep prevents successful completion and the later long-term sweep.
def test_conversation_failure_propagates(monkeypatch):
    monkeypatch.setattr(
        history, "profile_generations", lambda _: {"old": 1, "active": 2}
    )
    monkeypatch.setattr(history, "active_profile", lambda _: {"generation": "active"})
    monkeypatch.setattr(
        history, "all_conversations", lambda *_, **__: [{"id": "one", "deleted": True}]
    )
    monkeypatch.setattr(
        history, "clean_conversation", Mock(side_effect=RuntimeError("cleanup failed"))
    )
    records = Mock()
    monkeypatch.setattr(history.archive, "delete_records", records)
    with pytest.raises(RuntimeError, match="cleanup failed"):
        history.cleanup("synthetic-user")
    records.assert_not_called()
