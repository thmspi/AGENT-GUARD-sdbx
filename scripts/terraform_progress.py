"""Public Terraform deployment progress.

Purpose:
    Stream bounded lifecycle metadata while retaining complete private diagnostics.

Responsibilities:
    - Run Terraform's JSON UI on the runner and preserve its exit status.
    - Publish resource names, actions, durations and counts without provider values.
    - Keep raw messages, resource identifiers and output values in the private log.
"""

import json
import re

# Execute the pinned runner tool without a shell.
import subprocess  # nosec B404
import sys
from pathlib import Path


def progress(event):
    if not isinstance(event, dict):
        return None
    kind = event.get("type")
    if kind == "diagnostic":
        diagnostic = event.get("diagnostic", {})
        if isinstance(diagnostic, dict) and diagnostic.get("severity") in (
            "error",
            "warning",
        ):
            return f"Terraform {diagnostic['severity']}; details saved in private diagnostics"
    if kind == "init_output":
        return {
            "initializing_backend_message": "Initializing Terraform backend",
            "initializing_provider_plugin_message": "Initializing Terraform providers",
            "output_init_success_message": "Terraform initialization complete",
        }.get(event.get("message_code"))
    if kind == "change_summary":
        changes = event.get("changes")
        if not isinstance(changes, dict) or changes.get("operation") not in (
            "plan",
            "apply",
            "destroy",
        ):
            return None
        if all(
            type(changes.get(key)) is int and 0 <= changes[key] <= 1000000
            for key in ("add", "change", "remove")
        ):
            return f"{changes['operation'].capitalize()}: {changes['add']} added, {changes['change']} changed, {changes['remove']} removed"
    stages = {
        "refresh_start": "refresh started",
        "refresh_complete": "refresh complete",
        "planned_change": "planned",
        "apply_start": "started",
        "apply_progress": "in progress",
        "apply_complete": "complete",
        "apply_errored": "failed",
    }
    if not isinstance(kind, str) or kind not in stages:
        return None
    hook = event.get("change" if kind == "planned_change" else "hook")
    if not isinstance(hook, dict) or not isinstance(hook.get("resource"), dict):
        return None
    resource = hook["resource"]
    identifiers = [resource.get("resource_type"), resource.get("resource_name")]
    if not all(
        isinstance(value, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]{0,127}", value)
        for value in identifiers
    ):
        return None
    action = hook.get("action")
    if not kind.startswith("refresh_") and action not in (
        "create",
        "update",
        "delete",
        "read",
        "replace",
        "noop",
        "no-op",
    ):
        return None
    label = ".".join(identifiers)
    state = stages[kind] if kind.startswith("refresh_") else f"{action} {stages[kind]}"
    elapsed = hook.get("elapsed_seconds")
    duration = (
        f" ({elapsed}s)" if type(elapsed) is int and 0 <= elapsed <= 604800 else ""
    )
    return f"{label}: {state}{duration}"


def main():
    log, operation, *arguments = sys.argv[1:]
    if operation not in ("init", "plan", "apply"):
        raise SystemExit("Unsupported Terraform operation")
    with Path(log).open("w", encoding="utf-8") as diagnostics:
        # Only trusted workflow arguments reach the pinned runner Terraform tool.
        process = subprocess.Popen(  # nosec B603, B607
            ["terraform", operation, "-json", *arguments],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        for line in process.stdout:
            diagnostics.write(line)
            diagnostics.flush()
            try:
                message = progress(json.loads(line))
            except (ValueError, TypeError):
                continue
            if message:
                print(message, flush=True)
        raise SystemExit(process.wait())


if __name__ == "__main__":
    main()
