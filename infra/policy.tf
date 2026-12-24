/*
 * Infrastructure access policies.
 *
 * Purpose:
 *   Define service trust, runtime permissions, encryption access, and private origin policies.
 *
 * Responsibilities:
 *   - Define service trust and scoped application permissions.
 *   - Restrict encryption key use and private frontend origin access.
 */

###############################
# Service trust : 
# allow AWS services to assume their execution roles.
###############################

data "aws_iam_policy_document" "lambda_trust" {
  provider = aws.policy

  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

data "aws_iam_policy_document" "gateway_trust" {
  provider = aws.policy

  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["apigateway.amazonaws.com"]
    }
  }
}

###############################
# Runtime execution permissions :
# Lambda logging, AgentCore model invocation and chat history access.
###############################

data "aws_iam_policy_document" "lambda_logs" {
  provider = aws.policy
  for_each = local.functions

  statement {
    effect = "Allow"
    actions = [
      "logs:CreateLogStream",
      "logs:PutLogEvents",
    ]
    resources = ["${aws_cloudwatch_log_group.lambda[each.key].arn}:*"]
  }

  statement {
    effect = "Allow"
    actions = [
      "xray:PutTraceSegments",
      "xray:PutTelemetryRecords",
    ]
    resources = ["*"]
    # X-Ray ingestion does not support resource-level permissions.

  }
}

# Bedrock streaming permissions scoped to the application profile.
data "aws_iam_policy_document" "stream_bedrock" {
  provider = aws.policy

  statement {
    effect    = "Allow"
    actions   = ["bedrock:InvokeModelWithResponseStream"]
    resources = [aws_bedrock_inference_profile.chat.arn]
  }

  statement {
    effect  = "Allow"
    actions = ["bedrock:InvokeModelWithResponseStream"]
    # The global profile routes to any supported Region, so the Region-less model ARN is required.
    resources = [
      "arn:${data.aws_partition.current.partition}:bedrock:${var.region}::foundation-model/amazon.ergo-1.0",
      "arn:${data.aws_partition.current.partition}:bedrock:::foundation-model/amazon.ergo-1.0",
    ]
    condition {
      test     = "StringEquals"
      variable = "bedrock:InferenceProfileArn"
      values   = [aws_bedrock_inference_profile.chat.arn]
    }
  }
}

# Chat history storage and encryption permissions.
data "aws_iam_policy_document" "stream_history" {
  provider = aws.policy

  statement {
    actions   = ["lambda:InvokeFunction"]
    resources = ["arn:${data.aws_partition.current.partition}:lambda:${var.region}:${data.aws_caller_identity.current.account_id}:function:${local.name}-cleanup"]
  }
  statement {
    actions   = ["sqs:SendMessage"]
    resources = [aws_sqs_queue.cleanup_failed.arn]
  }
  statement {
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.cleanup.arn}:*"]
  }

  statement {
    effect = "Allow"
    actions = [
      "bedrock-agentcore:ListSessions",
      "bedrock-agentcore:ListEvents",
      "bedrock-agentcore:CreateEvent",
      "bedrock-agentcore:DeleteEvent",
      "bedrock-agentcore:ListMemoryRecords",
      "bedrock-agentcore:BatchCreateMemoryRecords",
    ]
    resources = [aws_bedrockagentcore_memory.archive.arn]
  }

  statement {
    effect = "Allow"
    actions = [
      "bedrock-agentcore:ListSessions",
      "bedrock-agentcore:ListEvents",
      "bedrock-agentcore:DeleteEvent",
    ]
    resources = [aws_bedrockagentcore_memory.chat.arn, aws_bedrockagentcore_memory.long_term.arn]
  }

  statement {
    actions   = ["bedrock-agentcore:ListMemoryRecords", "bedrock-agentcore:DeleteMemoryRecord"]
    resources = [aws_bedrockagentcore_memory.long_term.arn]
  }

  statement {
    effect = "Allow"
    actions = [
      "kms:Decrypt",
      "kms:DescribeKey",
      "kms:GenerateDataKey",
    ]
    resources = [aws_kms_key.chat_memory.arn]
  }
}

###############################
# Encryption key access : 
# Chat history key administration.
###############################

data "aws_iam_policy_document" "chat_memory" {
  provider = aws.policy

  statement {
    sid       = "AccountAdministration"
    effect    = "Allow"
    actions   = ["kms:*"]
    resources = ["*"]
    principals {
      type        = "AWS"
      identifiers = ["arn:${data.aws_partition.current.partition}:iam::${data.aws_caller_identity.current.account_id}:root"]
    }
  }
}

# Application log key administration and CloudWatch encryption.
data "aws_iam_policy_document" "logs" {
  provider = aws.policy

  statement {
    sid       = "AccountAdministration"
    effect    = "Allow"
    actions   = ["kms:*"]
    resources = ["*"]
    principals {
      type        = "AWS"
      identifiers = ["arn:${data.aws_partition.current.partition}:iam::${data.aws_caller_identity.current.account_id}:root"]
    }
  }

  statement {
    sid    = "LogEncryption"
    effect = "Allow"
    actions = [
      "kms:Encrypt",
      "kms:Decrypt",
      "kms:ReEncrypt*",
      "kms:GenerateDataKey*",
      "kms:DescribeKey",
    ]
    resources = ["*"]
    principals {
      type        = "Service"
      identifiers = ["logs.${var.region}.amazonaws.com"]
    }
    condition {
      test     = "ArnLike"
      variable = "kms:EncryptionContext:aws:logs:arn"
      values = [
        "arn:${data.aws_partition.current.partition}:logs:${var.region}:${data.aws_caller_identity.current.account_id}:log-group:*${local.name}*",
        "arn:${data.aws_partition.current.partition}:logs:${var.region}:${data.aws_caller_identity.current.account_id}:log-group:/aws/bedrock-agentcore/runtimes/${local.chat_runtime_name}-*",
      ]
    }
  }
}

###############################
# API Gateway log delivery :
###############################

data "aws_iam_policy_document" "gateway_logs" {
  provider = aws.policy

  statement {
    effect = "Allow"
    actions = [
      "logs:CreateLogGroup",
      "logs:CreateLogStream",
      "logs:DescribeLogStreams",
      "logs:PutLogEvents",
      "logs:GetLogEvents",
      "logs:FilterLogEvents",
    ]
    resources = [
      "arn:${data.aws_partition.current.partition}:logs:${var.region}:${data.aws_caller_identity.current.account_id}:log-group:/aws/apigateway/agent-guard-*",
      "arn:${data.aws_partition.current.partition}:logs:${var.region}:${data.aws_caller_identity.current.account_id}:log-group:/aws/apigateway/welcome",
      "arn:${data.aws_partition.current.partition}:logs:${var.region}:${data.aws_caller_identity.current.account_id}:log-group:/aws/apigateway/welcome:*",
    ]
  }
  statement {
    effect    = "Allow"
    actions   = ["logs:DescribeLogGroups"]
    resources = ["*"]
  }
}

###############################
# Private frontend origins : 
# CloudFront origin access and HTTPS enforcement.
###############################

data "aws_iam_policy_document" "web" {
  provider = aws.policy

  statement {
    effect    = "Allow"
    actions   = ["s3:GetObject"]
    resources = ["${aws_s3_bucket.web.arn}/*"]
    principals {
      type        = "Service"
      identifiers = ["cloudfront.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "AWS:SourceArn"
      values   = [aws_cloudfront_distribution.web.arn]
    }
  }

  statement {
    effect  = "Deny"
    actions = ["s3:*"]
    resources = [
      aws_s3_bucket.web.arn,
      "${aws_s3_bucket.web.arn}/*",
    ]
    principals {
      type        = "*"
      identifiers = ["*"]
    }
    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }
}

# Backup origin access and HTTPS enforcement.
data "aws_iam_policy_document" "web_failover" {
  provider = aws.policy

  statement {
    effect    = "Allow"
    actions   = ["s3:GetObject"]
    resources = ["${aws_s3_bucket.web_failover.arn}/*"]
    principals {
      type        = "Service"
      identifiers = ["cloudfront.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "AWS:SourceArn"
      values   = [aws_cloudfront_distribution.web.arn]
    }
  }

  statement {
    effect  = "Deny"
    actions = ["s3:*"]
    resources = [
      aws_s3_bucket.web_failover.arn,
      "${aws_s3_bucket.web_failover.arn}/*",
    ]
    principals {
      type        = "*"
      identifiers = ["*"]
    }
    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }
}

###############################
# Policy attachments
###############################

# Attach runtime permissions to the existing execution roles.
resource "aws_iam_role_policy" "lambda" {
  for_each = local.functions
  role     = aws_iam_role.lambda[each.key].id
  policy   = data.aws_iam_policy_document.lambda_logs[each.key].json
}

resource "aws_iam_role_policy" "stream_bedrock" {
  role   = aws_iam_role.chat_runtime.id
  policy = data.aws_iam_policy_document.stream_bedrock.json
}

resource "aws_iam_role_policy" "stream_history" {
  role   = aws_iam_role.lambda["api"].id
  policy = data.aws_iam_policy_document.stream_history.json
}

resource "aws_iam_role_policy" "gateway_logs" {
  role   = aws_iam_role.gateway_logs.id
  policy = data.aws_iam_policy_document.gateway_logs.json
}

# Enforce distribution-scoped origin access and deny unencrypted requests.
resource "aws_s3_bucket_policy" "web" {
  bucket     = aws_s3_bucket.web.id
  policy     = data.aws_iam_policy_document.web.json
  depends_on = [aws_s3_bucket_public_access_block.web]
}

resource "aws_s3_bucket_policy" "web_failover" {
  bucket     = aws_s3_bucket.web_failover.id
  policy     = data.aws_iam_policy_document.web_failover.json
  depends_on = [aws_s3_bucket_public_access_block.web_failover]
}
