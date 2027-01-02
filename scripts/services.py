"""Backend service tooling.

Purpose:
    Discover and validate backend services for CI and deployment packaging.

Responsibilities:
    - Discover backend services and validate packaging contracts.
    - Run service checks and report CI test and mutation results.
"""

import json
import os
import re
import shlex
import subprocess  # nosec B404
import sys
import tempfile
import time

# Reports are decoded as UTF-8 and DTD/entity declarations are rejected before parsing.
import xml.etree.ElementTree as ET  # nosec B405
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCANNER = "aquasec/trivy:0.76.2"
# Each entry identifies four exact mutations of a reviewed internal diagnostic.
# Both API routes sanitize these errors before returning a fixed HTTP response.
REVIEWED_API_DIAGNOSTICS = (
    ("archive_records.x_actor", 4, '        raise ValueError("Missing user identity")'),
    (
        "archive_records.x_actor_sessions",
        19,
        '                    raise ValueError("Unexpected memory actor")',
    ),
    (
        "archive_records.x_events",
        28,
        '                raise ValueError("Unexpected archive event scope")',
    ),
    (
        "archive_records.x_put",
        75,
        '        raise ValueError("Unexpected archive write scope")',
    ),
    (
        "archive_records.x_records",
        35,
        '                raise ValueError("Unexpected memory namespace")',
    ),
    (
        "archive_records.x_remember_generation",
        42,
        '        raise RuntimeError("Generation reference write incomplete")',
    ),
    (
        "history.x_profile_generations",
        12,
        '            raise ValueError("Invalid generation reference")',
    ),
    (
        "history.x_profile_generations",
        40,
        '            raise ValueError("Invalid memory profile")',
    ),
    (
        "history.x_active_profile",
        21,
        '            raise ValueError("Invalid memory profile")',
    ),
    (
        "history.x_get_conversation",
        4,
        '        raise ValueError("Invalid conversation identifier")',
    ),
    (
        "history.x_get_conversation",
        34,
        '                raise ValueError("Invalid deletion marker")',
    ),
    (
        "history.x_get_conversation",
        63,
        '            raise ValueError("Invalid conversation generation")',
    ),
    (
        "history.x_get_conversation",
        77,
        '            raise ValueError("Conflicting conversation generation")',
    ),
    (
        "history.x_get_conversation",
        90,
        '            raise ValueError("Invalid archive event")',
    ),
    (
        "history.x_get_conversation",
        130,
        '                    raise ValueError("Invalid archive turn")',
    ),
    (
        "history.x_get_conversation",
        149,
        '                        raise ValueError("Conflicting turn identity")',
    ),
    (
        "history.x_get_conversation",
        185,
        '        raise ValueError("Missing conversation title")',
    ),
    (
        "history.x_initialize_conversation",
        63,
        '        raise ValueError("Conversation unavailable")',
    ),
    (
        "history.x_save_turn",
        10,
        '        raise ValueError("Turn outside retention window")',
    ),
    ("history.x_save_turn", 26, '        raise ValueError("Conversation deleted")'),
    (
        "history.x_save_turn",
        64,
        '            raise ValueError("Conflicting turn identity")',
    ),
    (
        "history.x_save_turn",
        112,
        '        raise ValueError("Conversation unavailable after write")',
    ),
    (
        "history.x_rename_conversation",
        15,
        '        raise ValueError("Conversation unavailable")',
    ),
    (
        "history.x_cleanup",
        7,
        '            "Active profile unresolved; reset memory before retrying cleanup"',
    ),
    (
        "history.x_write_history",
        51,
        '        raise ValueError("Invalid history action")',
    ),
    (
        "stream_events.x_events",
        24,
        '            raise ValueError("Runtime frame too large")',
    ),
    (
        "stream_events.x_events",
        44,
        '            raise ValueError("Runtime event limit exceeded")',
    ),
    (
        "stream_events.x_events",
        81,
        '                raise ValueError("Invalid Runtime error")',
    ),
    (
        "stream_events.x_events",
        111,
        '                raise ValueError("Invalid Runtime delta")',
    ),
    (
        "stream_events.x_events",
        126,
        '                raise ValueError("Runtime answer too large")',
    ),
    (
        "stream_events.x_events",
        138,
        '            raise ValueError("Invalid Runtime event")',
    ),
    ("stream_events.x_status", 32, '        raise ValueError("Invalid activity")'),
    ("stream_events.x_status", 74, '        raise ValueError("Invalid activity")'),
    ("stream_events.x_status", 87, '            raise ValueError("Invalid activity")'),
    (
        "stream_events.x_status",
        109,
        '        raise ValueError("Invalid activity parent")',
    ),
    (
        "stream_events.x_status",
        126,
        '            raise ValueError("Invalid activity start")',
    ),
    (
        "stream_events.x_status",
        163,
        '        raise ValueError("Invalid activity completion")',
    ),
)


def reviewed_diagnostics(reviews):
    result = {}
    for function, first, line in reviews:
        prefix, message, suffix = line.split('"', 2)
        for offset, replacement in enumerate(
            (None, f"XX{message}XX", message.lower(), message.upper())
        ):
            changed = (
                prefix
                + ("None" if replacement is None else json.dumps(replacement))
                + suffix
            )
            result[f"{function}__mutmut_{first + offset}"] = (
                "-" + line,
                "+" + changed,
                "The HTTP boundary sanitizes this diagnostic; the exception type and control flow are unchanged.",
            )
    return result


EQUIVALENT_API_MUTATIONS = {
    "runtime.x_heartbeats__mutmut_13": (
        "-                    break",
        "+                    return",
        "After consumer termination, both branches leave the producer loop, skip the stopped queue put and run the same finally cleanup.",
    ),
    "runtime.x_invoke__mutmut_19": (
        "-    chunks = None",
        '+    chunks = ""',
        "Both initial placeholders lack a close method and are replaced whenever a streaming source exists.",
    ),
    "stream_events.x_events__mutmut_32": (
        '-            lines.append(line.decode("utf-8").rstrip("\\r\\n"))',
        '+            lines.append(line.decode("utf-8").rstrip(None))',
        "Only insignificant field whitespace is trimmed; event names are stripped and JSON decoding ignores surrounding whitespace.",
    ),
    "stream_events.x_events__mutmut_33": (
        '-            lines.append(line.decode("utf-8").rstrip("\\r\\n"))',
        '+            lines.append(line.decode("utf-8").lstrip("\\r\\n"))',
        "Retained line terminators are insignificant whitespace to event-name stripping and JSON decoding; frame boundaries were already consumed.",
    ),
    "stream_events.x_events__mutmut_36": (
        '-            lines.append(line.decode("utf-8").rstrip("\\r\\n"))',
        '+            lines.append(line.decode("UTF-8").rstrip("\\r\\n"))',
        "Python treats UTF-8 encoding names case-insensitively.",
    ),
    "stream_events.x_events__mutmut_48": (
        "-        name = None",
        '+        name = ""',
        "An absent event name is rejected identically for both placeholders whenever data is present.",
    ),
    "stream_events.x_events__mutmut_59": (
        "-                data.append(item[5:].lstrip())",
        "+                data.append(item[5:].rstrip())",
        "JSON decoding ignores surrounding whitespace on each joined field; quoted JSON string content is unchanged.",
    ),
    "history.x_revoke_conversation__mutmut_17": (
        '-        put_conversation(user_id, item, "delete", {}, key="delete")',
        '+        put_conversation(user_id, item, "delete", None, key="delete")',
        "Tombstone payloads are never read; revocation and cleanup scope use validated metadata only.",
    ),
    **reviewed_diagnostics(REVIEWED_API_DIAGNOSTICS),
    "http_helpers.x_history_request__mutmut_118": (
        '-        or not valid_text(t.get("reply"), 200 * 1024, False)',
        '+        or not valid_text(t.get("reply"), 200 * 1024, None)',
        "Both falsey values allow an empty reply.",
    ),
    "archive_records.x_encode__mutmut_2": (
        '-        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")',
        '+        value, ensure_ascii=None, sort_keys=True, separators=(",", ":")',
        "The JSON encoder treats both falsey values identically.",
    ),
    "history.x_refresh_profile__mutmut_30": (
        "-            issued=max(now_ms(), max(known.values(), default=0) + 1),",
        "+            issued=max(now_ms(), max(known.values(), default=1) + 1),",
        "The default is relevant only before a user has any generation; the current epoch milliseconds exceed both defaults.",
    ),
    "history.x_forget__mutmut_16": (
        "-    new_profile(user_id, issued=max(now_ms(), max(known.values(), default=0) + 1))",
        "+    new_profile(user_id, issued=max(now_ms(), max(known.values(), default=1) + 1))",
        "An empty profile uses the current epoch milliseconds, which exceed both defaults.",
    ),
    "runtime.x_heartbeats__mutmut_28": (
        "-    worker = threading.Thread(target=pump, daemon=True)",
        "+    worker = threading.Thread(target=pump, daemon=None)",
        "The daemon flag only matters at interpreter exit; the Lambda runtime loop never exits while a reply is pending.",
    ),
    "runtime.x_heartbeats__mutmut_30": (
        "-    worker = threading.Thread(target=pump, daemon=True)",
        "+    worker = threading.Thread(target=pump, )",
        "The daemon flag only matters at interpreter exit; the Lambda runtime loop never exits while a reply is pending.",
    ),
    "runtime.x_heartbeats__mutmut_31": (
        "-    worker = threading.Thread(target=pump, daemon=True)",
        "+    worker = threading.Thread(target=pump, daemon=False)",
        "The daemon flag only matters at interpreter exit; the Lambda runtime loop never exits while a reply is pending.",
    ),
    "runtime.x_heartbeats__mutmut_37": (
        "-                if time.monotonic() > deadline:",
        "+                if time.monotonic() >= deadline:",
        "Monotonic time never lands exactly on the deadline after a blocking wait, so both comparisons stop at the same poll.",
    ),
    "history.x_get_conversation__mutmut_173": (
        '-            turns[meta["turnId"]] = None',
        '+            turns[meta["turnId"]] = ""',
        "Metadata-only reads use the dictionary keys and truthiness, never its values.",
    ),
}
REVIEWED_CHAT_DIAGNOSTICS = (
    (
        "activity.xǁTimelineǁfinish",
        7,
        '        raise ValueError("Invalid activity state")',
    ),
    ("activity.xǁTimelineǁstart", 10, '        raise ValueError("Invalid activity")'),
    (
        "activity.xǁTimelineǁstart",
        16,
        '        raise ValueError("Activity limit exceeded")',
    ),
)
EQUIVALENT_CHAT_MUTATIONS = {
    "orchestration.xǁToolMonitorǁ__init____mutmut_4": (
        "-    self.model_activity = None",
        '+    self.model_activity = ""',
        "The model lifecycle always replaces this placeholder in before_model before after_model can read it.",
    ),
    "main.x_invoke__mutmut_65": (
        '-        for media in request.headers.get("accept", "").split(",")',
        '+        for media in request.headers.get("ACCEPT", "").split(",")',
        "Starlette Headers performs case-insensitive lookup, so both names select the same Accept value.",
    ),
    "main.x_invoke__mutmut_66": (
        '-        for media in request.headers.get("accept", "").split(",")',
        '+        for media in request.headers.get("accept", "XXXX").split(",")',
        "Both defaults select JSON when Accept is absent; neither default is an SSE media type.",
    ),
    "main.x_execute__mutmut_243": (
        "-        activity.finish(generation_activity, activity.outcome(failure))",
        "+        activity.finish(None, activity.outcome(failure))",
        "The immediately following close finishes every pending activity with the same failure outcome, including generation.",
    ),
    "main.x_frame__mutmut_2": (
        '-    return f"event: {name}\\ndata: {json.dumps(data, ensure_ascii=False)}\\n\\n".encode()',
        '+    return f"event: {name}\\ndata: {json.dumps(data, ensure_ascii=None)}\\n\\n".encode()',
        "The JSON encoder treats both falsey ensure_ascii values identically and preserves Unicode.",
    ),
    **reviewed_diagnostics(REVIEWED_CHAT_DIAGNOSTICS),
    "quota.x_consume__mutmut_12": (
        '-            base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))',
        '+            base64.urlsafe_b64decode(payload + "=" * (+len(payload) % 4))',
        "Valid base64 payloads have length modulo four of 0, 2 or 3; Python accepts the extra padding in the last case.",
    ),
    "protected_tools.x_caller_profile__mutmut_12": (
        '-            base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))',
        '+            base64.urlsafe_b64decode(payload + "=" * (+len(payload) % 4))',
        "Valid base64 payloads have length modulo four of 0, 2 or 3; Python accepts the extra padding in the last case.",
    ),
    "main.x_execute__mutmut_115": (
        "-                    records = []",
        "+                    records = None",
        "Records are read only by the following truthiness check, which skips both empty values.",
    ),
    "main.x_execute__mutmut_141": (
        "-                                    + json.dumps(records, ensure_ascii=False)",
        "+                                    + json.dumps(records, ensure_ascii=None)",
        "The JSON encoder treats both falsey values identically and preserves Unicode.",
    ),
    "main.x_execute__mutmut_177": (
        "-    invocation = None",
        '+    invocation = ""',
        "Both falsey placeholders make the error handler fall back to the raised error.",
    ),
    "orchestration.xǁInvocationǁ__init____mutmut_18": (
        "-    self.research_without_evidence = False",
        "+    self.research_without_evidence = None",
        "The evidence flag is read only for truthiness until a missing research source sets it to True.",
    ),
    "orchestration.xǁInvocationǁrun__mutmut_1": (
        "-    required_tool = None",
        '+    required_tool = ""',
        "Both falsey sentinels skip the required-tool evidence check until a source request sets the tool name.",
    ),
    "orchestration.xǁInvocationǁrun__mutmut_23": (
        '-            allowed = set(PROFILE_DOCUMENTS.get(self.profile, "").split(", "))',
        '+            allowed = set(PROFILE_DOCUMENTS.get(self.profile, None).split(", "))',
        "Only profiles with read_document reach this lookup; all such profiles have a document entry, so the default is unused.",
    ),
    "orchestration.xǁInvocationǁrun__mutmut_25": (
        '-            allowed = set(PROFILE_DOCUMENTS.get(self.profile, "").split(", "))',
        '+            allowed = set(PROFILE_DOCUMENTS.get(self.profile, ).split(", "))',
        "Only profiles with read_document reach this lookup; omitting its unused default preserves the selected document permissions.",
    ),
    "orchestration.xǁInvocationǁrun__mutmut_26": (
        '-            allowed = set(PROFILE_DOCUMENTS.get(self.profile, "").split(", "))',
        '+            allowed = set(PROFILE_DOCUMENTS.get(self.profile, "XXXX").split(", "))',
        "Only profiles with read_document reach this lookup; changing its unused default cannot grant document access.",
    ),
    "orchestration.xǁInvocationǁdelegate_task__mutmut_95": (
        "-        text = json.dumps(value.model_dump(), ensure_ascii=False)",
        "+        text = json.dumps(value.model_dump(), ensure_ascii=None)",
        "The JSON encoder treats both falsey values identically and preserves Unicode.",
    ),
    "protected_tools.xǁProtectedToolsǁcall__mutmut_36": (
        "-        passage = json.dumps(value, ensure_ascii=False)",
        "+        passage = json.dumps(value, ensure_ascii=None)",
        "The JSON encoder treats both falsey values identically and preserves Unicode.",
    ),
    "protected_tools.xǁProtectedToolsǁcall__mutmut_88": (
        '-        elif (name == "list_demo_catalog" and "titles" in value) or (',
        '+        elif (name == "list_demo_catalog" or "titles" in value) or (',
        "Gateway validation requires titles for catalogue results and forbids that field in every other tool result, making both tests equivalent.",
    ),
    "orchestration.xǁInvocationǁspecialist__mutmut_7": (
        '-    hooks = [self.protected] if role == "research" else []',
        '+    hooks = [self.protected] if (role == "research") or True else []',
        "The hook inspects only research tools, and RoleGuard already stops analysis after a recorded failure.",
    ),
    "telemetry.x_usage__mutmut_71": (
        "-        request.cost_known = False",
        "+        request.cost_known = None",
        "Both falsey values mark the request cost as unknown.",
    ),
    "telemetry.x_write_alerts__mutmut_22": (
        "-                ensure_ascii=False,",
        "+                ensure_ascii=None,",
        "The JSON encoder treats both falsey values identically and preserves Unicode.",
    ),
    "archive_scope.x_resolve__mutmut_8": (
        "-    retained = False",
        "+    retained = None",
        "Both falsey initial values deny a scope without a retained turn.",
    ),
    "memory.xǁConversationMemoryǁrecall__mutmut_92": (
        "-    text = json.dumps(records, ensure_ascii=False)",
        "+    text = json.dumps(records, ensure_ascii=None)",
        "The JSON encoder treats both falsey values identically and preserves Unicode.",
    ),
    "memory.xǁConversationMemoryǁ__init____mutmut_14": (
        '-        base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))',
        '+        base64.urlsafe_b64decode(payload + "=" * (+len(payload) % 4))',
        "Valid base64 payloads have length modulo four of 0, 2 or 3; Python accepts the extra padding in the last case.",
    ),
    "memory.xǁConversationMemoryǁsave__mutmut_8": (
        '-            "chat",',
        "+            None,",
        "The AgentCore manager ignores agent_id; the authenticated actor and session determine storage scope.",
    ),
    "memory.xǁConversationMemoryǁsave__mutmut_13": (
        '-            "chat",',
        '+            "XXchatXX",',
        "The AgentCore manager ignores agent_id; the authenticated actor and session determine storage scope.",
    ),
    "memory.xǁConversationMemoryǁsave__mutmut_14": (
        '-            "chat",',
        '+            "CHAT",',
        "The AgentCore manager ignores agent_id; the authenticated actor and session determine storage scope.",
    ),
    "memory.xǁConversationMemoryǁsave__mutmut_16": (
        "-                message_id=index,",
        "+                message_id=None,",
        "The index is discarded on text-only restore; AgentCore assigns the persisted event identity.",
    ),
}
EQUIVALENT_MOCK_MUTATIONS = {
    "corpus.x_build__mutmut_79": (
        "-        losses[key] = losses.get(key, 0) + event[7]",
        "+        losses[key] = losses.get(None, 0) + event[7]",
        "Each site has at most one event per month, so no loss total or event list ever combines two events.",
    ),
    "corpus.x_reports__mutmut_33": (
        '-            " Events: " + ", ".join(e[0] for e in events) + "."',
        '+            " Events: " + "XX, XX".join(e[0] for e in events) + "."',
        "Each site has at most one event per month, so no loss total or event list ever combines two events.",
    ),
    "loader.x_provision_reader__mutmut_2": (
        "-    password = secrets.token_urlsafe(32)",
        "+    password = secrets.token_urlsafe(None)",
        "token_urlsafe uses 32 random bytes when given None, the same as the explicit value.",
    ),
    "loader.x_lambda_handler__mutmut_5": (
        '-    if statistics.get("numberOfDocumentsFailed", 0):',
        '+    if statistics.get("numberOfDocumentsFailed", None):',
        "A missing failure count and the falsey default both mean no skipped documents.",
    ),
    "loader.x_lambda_handler__mutmut_7": (
        '-    if statistics.get("numberOfDocumentsFailed", 0):',
        '+    if statistics.get("numberOfDocumentsFailed", ):',
        "A missing failure count and the falsey default both mean no skipped documents.",
    ),
}
EQUIVALENT_WORKBENCH_MUTATIONS = {
    "quota.x_subject__mutmut_14": (
        '-        scheme, token = values[0].split(" ", 1)',
        '+        scheme, token = values[0].split(" ", )',
        "Gateway-authorized JWTs contain no spaces, so both splits yield the scheme and token.",
    ),
    "quota.x_subject__mutmut_15": (
        '-        scheme, token = values[0].split(" ", 1)',
        '+        scheme, token = values[0].rsplit(" ", 1)',
        "Gateway-authorized JWTs contain no spaces, so splitting from either end yields the same pair.",
    ),
    "quota.x_subject__mutmut_18": (
        '-        scheme, token = values[0].split(" ", 1)',
        '+        scheme, token = values[0].split(" ", 2)',
        "Gateway-authorized JWTs contain no spaces, so raising the split limit leaves the pair unchanged.",
    ),
    "quota.x_subject__mutmut_40": (
        '-            base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))',
        '+            base64.urlsafe_b64decode(payload + "=" * (+len(payload) % 4))',
        "Valid base64 payloads have length modulo four of 0, 2 or 3; Python accepts the extra padding in the last case.",
    ),
    "browser.xǁSessionǁclose__mutmut_3": (
        "-    stop_failed = False",
        "+    stop_failed = None",
        "Both falsey initial values avoid reporting a session-stop failure until one occurs.",
    ),
    "browser.x_public_url__mutmut_22": (
        '-        and HOST.fullmatch(parts.hostname or "") is not None',
        '+        and HOST.fullmatch(parts.hostname or "XXXX") is not None',
        "Neither placeholder is a dotted host name, so both reject a URL without a host.",
    ),
    "browser.xǁSessionǁ__init____mutmut_1": (
        "-    self.client = None",
        '+    self.client = ""',
        "The client is only read after a session exists, which assigns a real client first.",
    ),
    "browser.xǁSessionǁ__init____mutmut_4": (
        "-    self.page = None",
        '+    self.page = ""',
        "The page session is only read after open() assigns it.",
    ),
    "browser.xǁSessionǁread__mutmut_30": (
        "-        if time.monotonic() > deadline:",
        "+        if time.monotonic() >= deadline:",
        "A continuous monotonic clock makes equality with the deadline a measure-zero event.",
    ),
}


@dataclass(frozen=True)
class Service:
    path: Path
    kind: str
    language: str | None
    container: bool


def discover(root=ROOT):
    services = []
    names = set()
    for kind in ("lambdas", "agentcore"):
        directory = root / "backend" / kind
        if not directory.is_dir():
            raise ValueError(f"Missing service directory: {directory}")
        for path in sorted(directory.iterdir()):
            if path.name == ".gitkeep":
                continue
            if path.is_symlink() or not path.is_dir():
                raise ValueError(f"Expected a service directory: {path}")
            if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", path.name):
                raise ValueError(f"Invalid service name: {path}")
            if kind == "lambdas" and path.name in names:
                raise ValueError(f"Duplicate Lambda artifact name: {path.name}")
            if kind == "lambdas":
                names.add(path.name)
            npm = (path / "package.json").is_file()
            python = (path / "pyproject.toml").is_file()
            if npm != (path / "package-lock.json").is_file():
                raise ValueError(f"npm manifest and lockfile required: {path}")
            if python != (path / "uv.lock").is_file():
                raise ValueError(f"Python manifest and lockfile required: {path}")
            if npm and python:
                raise ValueError(f"Multiple language manifests: {path}")
            for source in path.rglob("*.py"):
                relative = source.relative_to(path)
                if any(
                    part in {".venv", "node_modules", "mutants", "__pycache__"}
                    for part in relative.parts
                ):
                    continue
                if not python:
                    raise ValueError(
                        f"Python source requires a Python service: {source}"
                    )
                if relative.parts[0] not in {"src", "tests"}:
                    raise ValueError(f"Python source must be in src or tests: {source}")
            container = (path / "Dockerfile").is_file()
            if kind == "agentcore" and not container:
                raise ValueError(f"AgentCore Dockerfile required: {path}")
            if kind == "lambdas" and not (npm or python):
                raise ValueError(f"Unsupported Lambda package: {path}")
            if npm:
                manifest = json.loads((path / "package.json").read_text())
                scripts = manifest.get("scripts", {})
                if not all(scripts.get(name) for name in ("lint", "test", "build")):
                    raise ValueError(
                        f"npm lint, test and build scripts required: {path}"
                    )
                files = manifest.get("files")
                if kind == "lambdas" and (
                    not isinstance(files, list)
                    or not files
                    or not all(isinstance(item, str) and item for item in files)
                ):
                    raise ValueError(f"npm Lambda requires a files list: {path}")
            if python and not all((path / name).is_dir() for name in ("src", "tests")):
                raise ValueError(f"Python src and tests directories required: {path}")
            language = "npm" if npm else "python" if python else None
            services.append(Service(path, kind, language, container))
    return services


def annotation(value):
    return str(value).replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def summary(markdown):
    target = os.environ.get("GITHUB_STEP_SUMMARY")
    if target:
        try:
            with open(target, "a") as output:
                output.write(markdown)
        except OSError:
            print(
                "::warning::Could not append CI execution summary. See the operation log.",
                file=sys.stderr,
                flush=True,
            )


def test_summary(name, report):
    if not os.environ.get("GITHUB_STEP_SUMMARY"):
        return
    try:
        document = Path(report).read_text(encoding="utf-8-sig")
        if "<!DOCTYPE" in document or "<!ENTITY" in document:
            raise ValueError(
                "DTD/entity declarations are not permitted in test reports"
            )
        root = ET.fromstring(document)  # nosec B314
    except (OSError, ValueError, ET.ParseError):
        print(
            "::warning::Could not read test results. See the test log.",
            file=sys.stderr,
            flush=True,
        )
        return
    counts = Counter()
    for case in root.iter("testcase"):
        result = next(
            (
                label
                for tag, label in (
                    ("failure", "failed"),
                    ("error", "errored"),
                    ("skipped", "skipped"),
                )
                if case.find(tag) is not None
            ),
            "passed",
        )
        counts[result] += 1
    results = (
        " · ".join(
            f"{counts[label]} {label}"
            for label in ("passed", "failed", "errored", "skipped")
            if counts[label]
        )
        or "No tests executed."
    )
    summary(f"### {name}\n\n{results}\n\n")


@contextmanager
def operation(name, reproduce):
    started = time.monotonic()
    code = 0
    print(
        f"::group::{annotation(name)}\nReproduce/context: {annotation(reproduce)}",
        file=sys.stderr,
        flush=True,
    )
    try:
        yield
    except BaseException as error:
        if isinstance(error, subprocess.CalledProcessError):
            code = error.returncode
        elif isinstance(error, KeyboardInterrupt):
            code = 130
        elif isinstance(error, SystemExit) and isinstance(error.code, int):
            code = error.code
        else:
            code = 1
        if code:
            print(
                f"::error::{annotation(name)} failed (exit {code}). {annotation(reproduce)}",
                file=sys.stderr,
                flush=True,
            )
        raise
    finally:
        elapsed = time.monotonic() - started
        status = "failure" if code else "success"
        print(
            f"{annotation(name)}: {status} (exit {code}, {elapsed:.3f}s)\n::endgroup::",
            file=sys.stderr,
            flush=True,
        )


def run(*command, cwd=None, capture_output=False):
    command_text = shlex.join(map(str, command))
    directory = Path(cwd or Path.cwd())
    reproduce = f"cd {shlex.quote(str(directory))} && {command_text}"
    with operation(f"{directory.name}: {command_text}", reproduce):
        try:
            # Tool arguments are passed without shell interpolation.

            result = subprocess.run(  # nosec B603
                command, cwd=cwd, check=True, capture_output=capture_output, text=True
            )
        except subprocess.CalledProcessError as error:
            if capture_output:
                print(error.stdout or "", end="", flush=True)
                print(error.stderr or "", end="", file=sys.stderr, flush=True)
            raise
        if capture_output:
            print(result.stdout or "", end="", flush=True)
            print(result.stderr or "", end="", file=sys.stderr, flush=True)
        return result


def cli(main):
    try:
        main()
    except subprocess.CalledProcessError as error:
        raise SystemExit(
            error.returncode if error.returncode >= 0 else 128 - error.returncode
        ) from None


def validate(service):
    path = service.path
    print(f"Checking {path}", flush=True)
    if service.language == "npm":
        run("npm", "ci", "--prefer-offline", "--no-audit", cwd=path)
        for task in ("lint", "test", "build"):
            run("npm", "run", task, cwd=path)
    if service.language == "python":
        run("uv", "sync", "--locked", cwd=path)
        for command in (
            ("bandit", "-r", "src"),
            ("ruff", "check", "."),
            ("ruff", "format", "--check", "."),
            ("pytest", "--cov=src", "--cov-fail-under=85"),
            ("python", "-m", "compileall", "-q", "src"),
        ):
            if command[0] == "pytest":
                with tempfile.TemporaryDirectory() as temp:
                    report = Path(temp) / "results.xml"
                    try:
                        run(
                            "uv",
                            "run",
                            "--locked",
                            *command,
                            "--junitxml",
                            str(report),
                            cwd=path,
                        )
                    finally:
                        test_summary(f"{path.name} tests", report)
            else:
                run("uv", "run", "--locked", *command, cwd=path)
    run(
        "docker",
        "run",
        "--rm",
        "-v",
        f"{path.resolve()}:/scan:ro",
        SCANNER,
        "fs",
        "--scanners",
        "vuln",
        "--include-dev-deps",
        "--exit-code",
        "1",
        "/scan",
    )
    if service.container:
        with tempfile.TemporaryDirectory() as temp:
            image = f"agent-guard-ci:{Path(temp).name}"
            run("docker", "build", "--platform", "linux/arm64", "-t", image, str(path))
            run("docker", "save", image, "-o", f"{temp}/image.tar")
            run(
                "docker",
                "run",
                "--rm",
                "-v",
                f"{temp}:/scan:ro",
                SCANNER,
                "image",
                "--scanners",
                "vuln",
                "--exit-code",
                "1",
                "--input",
                "/scan/image.tar",
            )


def mutation(service):
    if service.language != "python":
        return
    path = service.path
    mutmut = ("uv", "run", "--locked", "mutmut")
    run("uv", "sync", "--locked", cwd=path)
    run(*mutmut, "run", cwd=path)
    results = run(*mutmut, "results", cwd=path, capture_output=True).stdout
    equivalents = {
        ROOT / "backend/lambdas/api": EQUIVALENT_API_MUTATIONS,
        ROOT / "backend/agentcore/chat": EQUIVALENT_CHAT_MUTATIONS,
        ROOT / "backend/lambdas/workbench": EQUIVALENT_WORKBENCH_MUTATIONS,
        ROOT / "backend/lambdas/mock": EQUIVALENT_MOCK_MUTATIONS,
    }.get(path, {})
    unexpected = equivalent = 0
    for line in results.splitlines():
        name, _, status = line.strip().partition(": ")
        diff = run(*mutmut, "show", name, cwd=path, capture_output=True).stdout
        expected = equivalents.get(name) if status == "survived" else None
        changes = tuple(
            row
            for row in diff.splitlines()
            if row.startswith(("-", "+")) and not row.startswith(("--- ", "+++ "))
        )
        if expected and changes == expected[:2]:
            equivalent += 1
            print(f"Ignored equivalent mutation {name}. {expected[2]}", flush=True)
        else:
            unexpected += 1
    result = (
        f"{unexpected} unexpected mutation results"
        if unexpected
        else "No unexpected mutation results."
    )
    if equivalent:
        result += f" {equivalent} reviewed equivalent survivors."
    summary(f"### {path.name} mutation tests\n\n{result}\n\n")
    if unexpected:
        raise RuntimeError(f"Mutation survivors in {path}")


def mutation_report(services):
    failed = False
    for service in services:
        try:
            mutation(service)
        except (RuntimeError, subprocess.CalledProcessError) as error:
            print(error, file=sys.stderr, flush=True)
            failed = True
    if failed:
        raise SystemExit(1)


def main():
    operation = sys.argv[1]
    if operation == "test-summary" and len(sys.argv) == 4:
        test_summary(sys.argv[2], sys.argv[3])
        return
    if operation not in {"check", "mutation"}:
        raise SystemExit(
            "Usage: services.py {check|mutation} or test-summary <name> <junit-report>"
        )
    items = discover()
    if operation == "mutation":
        mutation_report(items)
    else:
        for item in items:
            validate(item)


if __name__ == "__main__":
    cli(main)
