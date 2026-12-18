"""Main tests.

Purpose:
    Verify the mock Lambda response contract.

Responsibilities:
    - Invoke the mock Lambda handler.
    - Check its deterministic successful response.
"""

from main import lambda_handler


# Verify the mock handler returns its fixed successful response.
def test_mock_handler():
    assert lambda_handler({}, None) == {"statusCode": 200, "body": "mock"}
