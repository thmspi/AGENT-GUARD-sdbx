"""AppConfig deployment readiness gate.

Purpose:
    Keep the live Runtime endpoint on its previous version until configuration is ready.

Responsibilities:
    - Poll the exact approved AppConfig deployment through read-only AWS CLI calls.
    - Require successful rollout and bake completion within a bounded deadline.
    - Stop deployment on rollback, unknown states or service errors.
"""

import json
import os
import subprocess  # nosec B404
import time


# AppConfig returns before gradual delivery and bake monitoring have completed.
def wait(application, environment, deployment):
    deadline = time.monotonic() + 1800
    while time.monotonic() < deadline:
        # Execute a fixed read-only operation with separately supplied arguments.
        result = subprocess.run(  # nosec B603 B607
            [
                "aws",
                "appconfig",
                "get-deployment",
                "--application-id",
                application,
                "--environment-id",
                environment,
                "--deployment-number",
                deployment,
                "--query",
                "State",
                "--output",
                "json",
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        )
        state = json.loads(result.stdout)
        if state == "COMPLETE":
            return
        if state not in {"VALIDATING", "DEPLOYING", "BAKING"}:
            raise RuntimeError("AppConfig deployment did not complete successfully")
        time.sleep(15)
    raise TimeoutError("AppConfig deployment readiness timed out")


def main():
    wait(
        os.environ["APPCONFIG_APPLICATION_ID"],
        os.environ["APPCONFIG_ENVIRONMENT_ID"],
        os.environ["APPCONFIG_DEPLOYMENT_NUMBER"],
    )


if __name__ == "__main__":
    main()
