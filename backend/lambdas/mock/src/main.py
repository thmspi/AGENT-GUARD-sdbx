"""Mock Lambda handler.

Purpose:
    Return simulated chat responses for backend development.

Responsibilities:
    - Expose a Lambda handler for simulated backend calls.
    - Return a deterministic successful mock response.
"""


def lambda_handler(event, context):
    return {"statusCode": 200, "body": "mock"}
