"""AgentCore conversation history.

Purpose:
    Store user-owned UI history and memory generations separately from model recall.

Responsibilities:
    - Reconstruct complete conversation history from immutable archive events.
    - Enforce a 365-day turn lifetime and prevent deleted history resurrection.
    - Revoke recall before cleaning up retired namespaces and events.
"""

import hashlib
import os
import time
from concurrent.futures import ThreadPoolExecutor
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import archive_records as archive

TURN_FIELDS = ("id", "prompt", "reply", "state", "stage", "createdAt")
STATE_ORDER = ("pending", "checking", "generating", "failed", "stopped", "complete")
RETENTION_MS = 365 * 24 * 60 * 60 * 1000
PROFILE = "profile"
CLEANUP = "cleanup"


def valid_id(value):
    try:
        return isinstance(value, str) and str(UUID(value)) == value
    except ValueError:
        return False


def now_ms():
    return time.time_ns() // 1_000_000


def retained(turn):
    return turn["createdAt"] >= now_ms() - RETENTION_MS


def profile_generations(user):
    result = {}
    for generation in archive.generation_ledger(user):
        if (
            not valid_id(generation["generation"])
            or type(generation["issued"]) is not int
        ):
            raise ValueError("Invalid generation reference")
        result[generation["generation"]] = generation["issued"]
    for event in archive.events(user, PROFILE, payloads=False):
        meta = archive.metadata(event)
        if meta["kind"] != "profile" or not valid_id(meta["generation"]):
            raise ValueError("Invalid memory profile")
        result[meta["generation"]] = int(meta["issued"])
    return result


def active_profile(user):
    raw = []
    for event in archive.events(user, PROFILE, payloads=False):
        meta = archive.metadata(event)
        if meta["kind"] != "profile" or not valid_id(meta["generation"]):
            raise ValueError("Invalid memory profile")
        raw.append((int(meta["issued"]), meta["generation"]))
    if not raw:
        return None
    newest = max(raw)
    # A durable reference never grants access; it can only block an older refresh.
    if any(
        (issued, generation) > newest
        for generation, issued in profile_generations(user).items()
    ):
        return None
    return {"issued": newest[0], "generation": newest[1]}


def new_profile(user, *, issued, key=None):
    candidate = {"generation": str(uuid4()), "issued": issued}
    event = archive.put(
        user,
        PROFILE,
        {"kind": "profile", **candidate},
        {},
        key=key or f"profile-{candidate['generation']}",
        timestamp=candidate["issued"],
    )
    actual = archive.metadata(event)
    profile = {"generation": actual["generation"], "issued": int(actual["issued"])}
    archive.remember_generation(user, profile)
    return profile


def refresh_profile(user):
    profile = active_profile(user)
    if profile is None:
        known = profile_generations(user)
        last = max(known, key=known.get) if known else "initial"
        return new_profile(
            user,
            issued=max(now_ms(), max(known.values(), default=0) + 1),
            key=f"initialize-{last}",
        )
    archive.remember_generation(user, profile)
    # Retain active generations across a year of ongoing use; older refreshes
    # cannot supersede the immutable issuance time of a reset.
    day = now_ms() // 86400000
    archive.put(
        user,
        PROFILE,
        {"kind": "profile", **profile},
        {},
        key=f"refresh-{profile['generation']}-{day}",
        timestamp=day * 86400000,
    )
    return profile


def revision_order(turn):
    return (
        STATE_ORDER.index(turn["state"]),
        turn["stage"],
        len(turn["reply"]),
        turn["reply"],
    )


def get_conversation(user, identifier, *, payloads=True):
    if not valid_id(identifier):
        raise ValueError("Invalid conversation identifier")
    events = archive.events(user, identifier, payloads=payloads)
    scope = None
    turns = {}
    title = None
    for event in events:
        meta = archive.metadata(event)
        if meta["kind"] == "delete":
            if not valid_id(meta["generation"]) or not valid_id(meta["profile"]):
                raise ValueError("Invalid deletion marker")
            return {
                "id": identifier,
                "generation": meta["generation"],
                "profile": meta["profile"],
                "deleted": True,
            }
    for event in events:
        meta = archive.metadata(event)
        generation, baseline = meta["generation"], meta["profile"]
        if not valid_id(generation) or not valid_id(baseline):
            raise ValueError("Invalid conversation generation")
        coordinate = {"id": identifier, "generation": generation, "profile": baseline}
        if scope is None:
            scope = coordinate
        elif scope != coordinate:
            raise ValueError("Conflicting conversation generation")
        if meta["kind"] not in {"create", "rename", "turn"}:
            raise ValueError("Invalid archive event")
        if payloads:
            data = archive.content(event)
            title_entry = (data["titleVersion"], data["title"])
            title = max(title, title_entry) if title is not None else title_entry
            if meta["kind"] == "turn":
                turn = data["turn"]
                if not valid_id(turn["id"]) or set(turn) not in (
                    set(TURN_FIELDS),
                    set(TURN_FIELDS) | {"activity"},
                ):
                    raise ValueError("Invalid archive turn")
                previous = turns.get(turn["id"])
                if previous:
                    if (previous["createdAt"], previous["prompt"]) != (
                        turn["createdAt"],
                        turn["prompt"],
                    ):
                        raise ValueError("Conflicting turn identity")
                    if revision_order(previous) >= revision_order(turn):
                        continue
                if retained(turn):
                    turns[turn["id"]] = turn
        elif (
            meta["kind"] == "turn" and int(meta["createdAt"]) >= now_ms() - RETENTION_MS
        ):
            turns[meta["turnId"]] = None
    if scope is None:
        return None
    if not payloads:
        return scope | {"hasTurns": bool(turns)}
    if title is None:
        raise ValueError("Missing conversation title")
    return scope | {
        "title": title[1],
        "titleVersion": title[0],
        "turns": sorted(
            turns.values(), key=lambda item: (item["createdAt"], item["id"])
        ),
    }


def all_conversations(user, *, payloads=True):
    return [
        item
        for session in archive.sessions(user)
        if session != PROFILE and not session.startswith(f"{CLEANUP}-")
        if (item := get_conversation(user, session, payloads=payloads)) is not None
    ]


def list_conversations(user_id):
    return [
        item
        for item in all_conversations(user_id)
        if not item.get("deleted") and item["turns"]
    ]


def owns_conversation(user_id, conversation_id):
    if not valid_id(conversation_id):
        return False
    item = get_conversation(user_id, conversation_id, payloads=False)
    return bool(item and not item.get("deleted") and item["hasTurns"])


def put_conversation(user, scope, kind, value, *, key=None, timestamp=None, **extra):
    return archive.put(
        user,
        scope["id"],
        {
            "kind": kind,
            "generation": scope["generation"],
            "profile": scope["profile"],
            **extra,
        },
        value,
        key=key,
        timestamp=timestamp,
    )


def initialize_conversation(user, summary, profile, turn):
    candidate = {
        "id": summary["id"],
        "generation": str(
            uuid5(
                NAMESPACE_URL,
                f"{user}:{summary['id']}:{turn['id']}:{turn['createdAt']}",
            )
        ),
        "profile": profile["generation"],
    }
    put_conversation(
        user,
        candidate,
        "create",
        {"title": summary["title"], "titleVersion": 0},
        key="create",
        timestamp=turn["createdAt"],
    )
    # The stable timestamp and creation token make an initial-request retry idempotent.
    current = get_conversation(user, summary["id"])
    if not current or current.get("deleted"):
        raise ValueError("Conversation unavailable")
    return current


def save_turn(user_id, conversation, turn):
    if not retained(turn) or turn["createdAt"] > now_ms() + 300000:
        raise ValueError("Turn outside retention window")
    identifier = conversation["id"]
    current = get_conversation(user_id, identifier)
    if current and current.get("deleted"):
        raise ValueError("Conversation deleted")
    profile = refresh_profile(user_id)
    if current is None:
        current = initialize_conversation(user_id, conversation, profile, turn)
    previous = next(
        (item for item in current["turns"] if item["id"] == turn["id"]), None
    )
    if previous:
        if (previous["prompt"], previous["createdAt"]) != (
            turn["prompt"],
            turn["createdAt"],
        ):
            raise ValueError("Conflicting turn identity")
        if revision_order(previous) >= revision_order(turn):
            return
    put_conversation(
        user_id,
        current,
        "turn",
        {
            "title": current["title"],
            "titleVersion": current["titleVersion"],
            "turn": turn,
        },
        timestamp=turn["createdAt"],
        createdAt=turn["createdAt"],
        turnId=turn["id"],
    )
    if not owns_conversation(user_id, identifier):
        raise ValueError("Conversation unavailable after write")


def rename_conversation(user_id, conversation_id, title):
    current = get_conversation(user_id, conversation_id)
    if not current or current.get("deleted") or not current["turns"]:
        raise ValueError("Conversation unavailable")
    put_conversation(
        user_id,
        current,
        "rename",
        {"title": title, "titleVersion": max(now_ms(), current["titleVersion"] + 1)},
    )


def actor(user, generation):
    return hashlib.sha256(f"{user}:{generation}".encode()).hexdigest()


def short_actor(user, item, generation):
    original = item["generation"]
    return actor(
        user, original if generation == item["profile"] else f"{original}:{generation}"
    )


def remove_events(memory_id, actor_id, session_id):
    pages = (
        archive.client()
        .get_paginator("list_events")
        .paginate(
            memoryId=memory_id,
            actorId=actor_id,
            sessionId=session_id,
            includePayloads=False,
            maxResults=100,
        )
    )
    for event in [event for page in pages for event in page["events"]]:
        archive.delete_event(memory_id, actor_id, session_id, event["eventId"])


def clean_conversation(user, item, generations, *, retired=None):
    short = os.environ["AGENTCORE_MEMORY_ID"]
    long = os.environ["AGENTCORE_LONG_TERM_MEMORY_ID"]
    baseline = generations.get(item["profile"])
    for generation, issued in generations.items():
        # A conversation cannot have recall in a profile preceding its creation.
        if baseline is not None and (issued, generation) < (baseline, item["profile"]):
            continue
        if (
            retired is not None
            and generation not in retired
            and not item.get("deleted")
        ):
            continue
        remove_events(short, short_actor(user, item, generation), item["id"])
        # User-wide cleanup handles all retired long-term records in one pass.
        if retired is None or generation not in retired:
            user_actor = actor(user, generation)
            remove_events(long, user_actor, item["generation"])
            archive.delete_records(
                long, f"/summaries/{user_actor}/{item['generation']}/"
            )


def purge_archive(user, conversation_id):
    for event in archive.events(user, conversation_id, payloads=False):
        if archive.metadata(event)["kind"] != "delete":
            archive.delete_event(
                archive.memory_id(),
                archive.actor(user),
                conversation_id,
                event["eventId"],
            )


def revoke_conversation(user_id, conversation_id):
    item = get_conversation(user_id, conversation_id, payloads=False)
    if item is None:
        return
    if not item.get("deleted"):
        put_conversation(user_id, item, "delete", {}, key="delete")
    return item


def delete_conversation(user_id, conversation_id):
    item = revoke_conversation(user_id, conversation_id)
    if item is None:
        return
    # Revocation precedes all physical cleanup. The marker survives failed retries.
    clean_conversation(user_id, item, profile_generations(user_id))
    purge_archive(user_id, conversation_id)


def cleanup(user_id):
    generations = profile_generations(user_id)
    profile = active_profile(user_id)
    if profile is None and generations:
        raise ValueError(
            "Active profile unresolved; reset memory before retrying cleanup"
        )
    retired = set(generations) - ({profile["generation"]} if profile else set())

    def clean(item):
        clean_conversation(user_id, item, generations, retired=retired)
        if item.get("deleted"):
            purge_archive(user_id, item["id"])

    with ThreadPoolExecutor(max_workers=4) as executor:
        # Consume results so any failed conversation prevents cleanup completion.
        for _ in executor.map(clean, all_conversations(user_id, payloads=False)):
            pass
    long = os.environ["AGENTCORE_LONG_TERM_MEMORY_ID"]
    for generation in retired:
        user_actor = actor(user_id, generation)
        for session in archive.actor_sessions(long, user_actor):
            remove_events(long, user_actor, session)
        for kind in ("facts", "preferences", "summaries"):
            archive.delete_records(long, f"/{kind}/{user_actor}/", descendants=True)


def reset_profile(user_id):
    known = profile_generations(user_id)
    new_profile(user_id, issued=max(now_ms(), max(known.values(), default=0) + 1))


def forget(user_id):
    reset_profile(user_id)
    cleanup(user_id)


def read_history(user_id):
    return [
        {"id": item["id"], "title": item["title"], "turns": item["turns"]}
        for item in list_conversations(user_id)
    ]


def write_history(user_id, request):
    action = request["action"]
    if action == "save":
        save_turn(user_id, request["conversation"], request["turn"])
    elif action == "rename":
        rename_conversation(user_id, request["id"], request["title"])
    elif action in {"delete", "forget", "cleanup"}:
        from cleanup_jobs import enqueue

        if action == "delete":
            revoke_conversation(user_id, request["id"])
        elif action == "forget":
            reset_profile(user_id)
        return enqueue(user_id)
    else:
        raise ValueError("Invalid history action")
