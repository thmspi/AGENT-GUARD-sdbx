/*
 * Chat archive and AgentCore recall storage.
 *
 * Purpose:
 *   Store the UI archive and approved agent exchanges with customer-managed encryption.
 *
 * Responsibilities:
 *   - Create the chat history encryption key.
 *   - Retain the former DynamoDB table temporarily for rollback.
 *   - Configure the encrypted AgentCore archive without extraction.
 *   - Retain short-term events and extract approved long-term memories.
 */

resource "aws_kms_key" "chat_memory" {
  description         = "${local.name} chat history"
  enable_key_rotation = true
  policy              = data.aws_iam_policy_document.chat_memory.json
}

# Preserve the former archive only until the approved cutover and rollback review.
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

###############################
# Full conversation archive
###############################

# Keep full turns and lifecycle events for 365 days, without extraction strategies.
resource "aws_bedrockagentcore_memory" "archive" {
  name                  = replace("${local.name}_archive", "-", "_")
  description           = "Authenticated full conversation history"
  event_expiry_duration = 365
  encryption_key_arn    = aws_kms_key.chat_memory.arn
}

###############################
# Short-term agent recall
###############################

# Retain approved exchanges for seven days without long-term extraction strategies.
resource "aws_bedrockagentcore_memory" "chat" {
  name                  = replace("${local.name}_chat", "-", "_")
  description           = "Owned short-term chat exchanges"
  event_expiry_duration = 7
  encryption_key_arn    = aws_kms_key.chat_memory.arn
}

###############################
# Long-term extraction and cross-conversation recall
###############################

# Isolate user-level extraction from conversation-scoped short-term history.
resource "aws_bedrockagentcore_memory" "long_term" {
  name                  = replace("${local.name}_long_term", "-", "_")
  description           = "Approved facts, preferences and summaries"
  event_expiry_duration = 7
  encryption_key_arn    = aws_kms_key.chat_memory.arn
}

# Extract each built-in category into its authenticated user-generation namespace.
resource "aws_bedrockagentcore_memory_strategy" "long_term" {
  for_each = {
    facts       = "SEMANTIC"
    preferences = "USER_PREFERENCE"
    summaries   = "SUMMARIZATION"
  }
  name                = each.key
  memory_id           = aws_bedrockagentcore_memory.long_term.id
  type                = each.value
  namespace_templates = [each.key == "summaries" ? "/summaries/{actorId}/{sessionId}/" : "/${each.key}/{actorId}/"]
}
