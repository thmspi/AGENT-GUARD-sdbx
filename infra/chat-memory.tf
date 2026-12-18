/*
 * Chat history storage infrastructure.
 *
 * Purpose:
 *   Store chat history in a protected DynamoDB table with customer-managed encryption.
 *
 * Responsibilities:
 *   - Create the chat history encryption key.
 *   - Configure partitioned storage, recovery, and deletion protection.
 */

resource "aws_kms_key" "chat_memory" {
  description         = "${local.name} chat history"
  enable_key_rotation = true
  policy              = data.aws_iam_policy_document.chat_memory.json
}

resource "aws_dynamodb_table" "chat_memory" {
  name                        = "${local.name}-chat-memory"
  billing_mode                = "PAY_PER_REQUEST"
  hash_key                    = "user_partition_key"
  range_key                   = "record_sort_key"
  deletion_protection_enabled = true

  attribute {
    name = "user_partition_key"
    type = "S"
  }
  attribute {
    name = "record_sort_key"
    type = "S"
  }

  point_in_time_recovery {
    enabled = true
  }

  server_side_encryption {
    enabled     = true
    kms_key_arn = aws_kms_key.chat_memory.arn
  }
}
