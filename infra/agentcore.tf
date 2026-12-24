/*
 * Authenticated chat Runtime deployment.
 *
 * Purpose:
 *   Route the existing chat API through the reviewed Strands container and safety checks.
 *
 * Responsibilities:
 *   - Publish the approved ARM image only during protected Terraform apply.
 *   - Manage immutable image storage, Runtime, a version-pinned endpoint and Guardrails.
 *   - Separate API invocation permissions from model and safety permissions.
 */

###############################
# Immutable reviewed image
###############################

# Read the exact image identity captured in the encrypted deployment bundle.
locals {
  chat_image        = jsondecode(file("${path.module}/../artifacts/agentcore/chat/image.json"))
  chat_runtime_name = replace("${local.name}_chat", "-", "_")
  chat_logs_arn     = "arn:${data.aws_partition.current.partition}:logs:${var.region}:${data.aws_caller_identity.current.account_id}:log-group:/aws/bedrock-agentcore/runtimes/${local.chat_runtime_name}-*"
  # Label and EU on-demand USD price per million input, output and cached-input tokens of the chat model; change with chat_model_profile.
  chat_model_name  = "amazon.nova-2-lite-v1:0"
  chat_model_price = "0.484,4.059,0.121"
}

# Encrypt Runtime images and the safety policy with a rotating customer-managed key.
resource "aws_kms_key" "chat_images" {
  description         = "${local.name} Runtime images and safety policy"
  enable_key_rotation = true
  policy              = data.aws_iam_policy_document.chat_memory.json
}

# Keep immutable image tags available for deployment rollback.
resource "aws_ecr_repository" "chat" {
  name                 = "${local.name}-chat"
  image_tag_mutability = "IMMUTABLE"
  image_scanning_configuration {
    scan_on_push = true
  }
  encryption_configuration {
    encryption_type = "KMS"
    kms_key         = aws_kms_key.chat_images.arn
  }
}

# The AWS provider does not upload Docker layers; this runs only inside approved apply.
resource "terraform_data" "chat_image" {
  triggers_replace = {
    image_id       = local.chat_image.image_id
    archive_sha256 = local.chat_image.archive_sha256
    repository     = aws_ecr_repository.chat.repository_url
  }
  provisioner "local-exec" {
    command = "python3 ../scripts/publish_runtime.py"
    environment = {
      RUNTIME_REPOSITORY     = self.triggers_replace.repository
      RUNTIME_IMAGE_ID       = self.triggers_replace.image_id
      RUNTIME_ARCHIVE_SHA256 = self.triggers_replace.archive_sha256
    }
  }
  lifecycle {
    precondition {
      condition     = local.chat_image.platform == "linux/arm64" && can(regex("^sha256:[0-9a-f]{64}$", local.chat_image.image_id)) && can(regex("^[0-9a-f]{64}$", local.chat_image.archive_sha256))
      error_message = "The deployment bundle must contain a verified Linux ARM64 image manifest."
    }
  }
}

###############################
# Published content safety policy
###############################

# Block harmful passages and prompt attacks before generation or disclosure.
resource "aws_bedrock_guardrail" "chat" {
  name                      = "${local.name}-chat"
  description               = "Fail-closed input and output checks for chat"
  blocked_input_messaging   = "Input blocked by safety policy."
  blocked_outputs_messaging = "Output blocked by safety policy."
  kms_key_arn               = aws_kms_key.chat_images.arn
  content_policy_config {
    dynamic "filters_config" {
      for_each = toset(["HATE", "INSULTS", "SEXUAL", "VIOLENCE", "MISCONDUCT", "PROMPT_ATTACK"])
      content {
        type            = filters_config.value
        input_strength  = "HIGH"
        output_strength = filters_config.value == "PROMPT_ATTACK" ? "NONE" : "HIGH"
      }
    }
  }
  sensitive_information_policy_config {
    pii_entities_config {
      type   = "AWS_ACCESS_KEY"
      action = "BLOCK"
    }
    pii_entities_config {
      type   = "AWS_SECRET_KEY"
      action = "BLOCK"
    }
  }
}

# Publish a fresh numeric version whenever the safety policy changes.
resource "aws_bedrock_guardrail_version" "chat" {
  guardrail_arn = aws_bedrock_guardrail.chat.guardrail_arn
  skip_destroy  = true
  lifecycle {
    replace_triggered_by = [aws_bedrock_guardrail.chat]
  }
}

###############################
# Runtime service identity
###############################

# Only AgentCore in this account may assume the model execution role.
data "aws_iam_policy_document" "chat_runtime_trust" {
  provider = aws.policy
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["bedrock-agentcore.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [data.aws_caller_identity.current.account_id]
    }
    condition {
      test     = "ArnLike"
      variable = "aws:SourceArn"
      values   = ["arn:${data.aws_partition.current.partition}:bedrock-agentcore:${var.region}:${data.aws_caller_identity.current.account_id}:runtime/${local.chat_runtime_name}-*"]
    }
  }
}

# Runtime checks archive ownership but cannot modify the archive or invoke tool targets.
resource "aws_iam_role" "chat_runtime" {
  name               = "${local.name}-chat-runtime"
  assume_role_policy = data.aws_iam_policy_document.chat_runtime_trust.json
}

# Permit image pulls, safety checks, owned recall, published prompt reads, sandboxed analysis, isolated browsing and sanitized application logs.
data "aws_iam_policy_document" "chat_runtime" {
  provider = aws.policy
  statement {
    actions   = ["ecr:GetAuthorizationToken"]
    resources = ["*"]
  }
  statement {
    actions   = ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer"]
    resources = [aws_ecr_repository.chat.arn]
  }
  statement {
    actions   = ["bedrock:ApplyGuardrail"]
    resources = [aws_bedrock_guardrail.chat.guardrail_arn]
  }
  statement {
    actions   = ["kms:Decrypt"]
    resources = [aws_kms_key.chat_images.arn]
  }
  statement {
    actions   = ["kms:Decrypt", "kms:DescribeKey", "kms:GenerateDataKey"]
    resources = [aws_kms_key.chat_memory.arn]
  }
  statement {
    actions   = ["bedrock-agentcore:ListEvents", "bedrock-agentcore:ListMemoryRecords"]
    resources = [aws_bedrockagentcore_memory.archive.arn]
  }
  statement {
    actions   = ["bedrock-agentcore:ListEvents", "bedrock-agentcore:CreateEvent"]
    resources = [aws_bedrockagentcore_memory.chat.arn]
  }
  statement {
    actions   = ["bedrock-agentcore:CreateEvent", "bedrock-agentcore:RetrieveMemoryRecords"]
    resources = [aws_bedrockagentcore_memory.long_term.arn]
  }
  statement {
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogStreams"]
    resources = [local.chat_logs_arn, "${local.chat_logs_arn}:*"]
  }
  # GetPrompt authorizes both the prompt and the requested version; Runtime cannot edit or publish.
  statement {
    actions   = ["bedrock:GetPrompt"]
    resources = flatten([for prompt in aws_bedrockagent_prompt.chat : [prompt.arn, "${prompt.arn}:*"]])
  }
  statement {
    actions   = ["appconfig:StartConfigurationSession", "appconfig:GetLatestConfiguration"]
    resources = ["${aws_appconfig_application.chat.arn}/environment/${aws_appconfig_environment.chat.environment_id}/configuration/${aws_appconfig_configuration_profile.chat.configuration_profile_id}"]
  }
  # Write alert content only to the restricted group; the Runtime cannot read it back.
  statement {
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.security_alerts.arn}:*"]
  }
  statement {
    actions   = ["xray:PutTraceSegments", "xray:PutTelemetryRecords", "xray:GetSamplingRules", "xray:GetSamplingTargets"]
    resources = ["*"]
    # X-Ray ingestion and sampling do not support resource-level permissions.
  }
}

# Attach Runtime permissions separately from its scoped model inference policy.
resource "aws_iam_role_policy" "chat_runtime" {
  role   = aws_iam_role.chat_runtime.id
  policy = data.aws_iam_policy_document.chat_runtime.json
}

###############################
# Cognito-authenticated Runtime endpoint
###############################

# Verify Cognito signatures, issuer, expiry, web-client audience and ID-token use before agent execution.
resource "aws_bedrockagentcore_agent_runtime" "chat" {
  agent_runtime_name = local.chat_runtime_name
  role_arn           = aws_iam_role.chat_runtime.arn
  agent_runtime_artifact {
    container_configuration {
      container_uri = "${aws_ecr_repository.chat.repository_url}:${replace(local.chat_image.image_id, ":", "-")}"
    }
  }
  authorizer_configuration {
    custom_jwt_authorizer {
      discovery_url    = "https://${aws_cognito_user_pool.users.endpoint}/.well-known/openid-configuration"
      allowed_audience = [aws_cognito_user_pool_client.web.id]
      custom_claim {
        inbound_token_claim_name       = "token_use"
        inbound_token_claim_value_type = "STRING"
        authorizing_claim_match_value {
          claim_match_operator = "EQUALS"
          claim_match_value {
            match_value_string = "id"
          }
        }
      }
    }
  }
  request_header_configuration {
    request_header_allowlist = ["Authorization"]
  }
  network_configuration {
    network_mode = "PUBLIC"
  }
  protocol_configuration {
    server_protocol = "HTTP"
  }
  environment_variables = {
    APPCONFIG_APPLICATION_ID = aws_appconfig_application.chat.id
    APPCONFIG_ENVIRONMENT_ID = aws_appconfig_environment.chat.environment_id
    APPCONFIG_PROFILE_ID     = aws_appconfig_configuration_profile.chat.configuration_profile_id
    # Start the OpenTelemetry logs pipeline, label telemetry, and name the restricted destination for alert content.
    OTEL_PYTHON_LOGGING_AUTO_INSTRUMENTATION_ENABLED = "true"
    OTEL_RESOURCE_ATTRIBUTES                         = "deployment.environment.name=${var.environment}"
    DEPLOYMENT_ENVIRONMENT                           = var.environment
    MODEL_NAME                                       = local.chat_model_name
    MODEL_PRICE_USD_PER_MILLION_TOKENS               = local.chat_model_price
    SECURITY_ALERT_LOG_GROUP                         = aws_cloudwatch_log_group.security_alerts.name
  }
  depends_on = [terraform_data.chat_image, aws_iam_role_policy.chat_runtime, aws_iam_role_policy.stream_bedrock, aws_bedrockagentcore_policy.read_document, aws_bedrockagentcore_policy.catalogue, aws_bedrockagentcore_policy.execute_python, aws_bedrockagentcore_policy.browse_page]
}

# Encrypt Runtime logs before enabling API invocation.
resource "aws_cloudwatch_log_group" "chat_runtime" {
  for_each          = toset(["DEFAULT", "live"])
  name              = "/aws/bedrock-agentcore/runtimes/${aws_bedrockagentcore_agent_runtime.chat.agent_runtime_id}-${each.key}"
  retention_in_days = 365
  kms_key_id        = aws_kms_key.logs.arn
}

# Receive OpenTelemetry log records; AgentCore exports them to this stream, which only it creates in groups it owns.
resource "aws_cloudwatch_log_stream" "chat_runtime_otel" {
  for_each       = aws_cloudwatch_log_group.chat_runtime
  name           = "otel-rt-logs"
  log_group_name = each.value.name
}

# Adopt the live stream the playground Runtime created before Terraform managed it.
# shortcut: playground only, since no other environment has a deployed Runtime; delete after this applies to playground.
import {
  for_each = var.environment == "playground" ? toset(["live"]) : toset([])
  to       = aws_cloudwatch_log_stream.chat_runtime_otel[each.key]
  id       = "${aws_cloudwatch_log_group.chat_runtime[each.key].name}:otel-rt-logs"
}

###############################
# Security alert content
# Hold the prompt and flagged content behind each alert, apart from ordinary telemetry.
###############################

# Encrypt alert content; grant read access only to security reviewers and the dashboard data source.
resource "aws_cloudwatch_log_group" "security_alerts" {
  name              = "/agent-guard/${local.name}/security-alerts"
  retention_in_days = 365
  kms_key_id        = aws_kms_key.logs.arn
}

# Advance the live endpoint only to the Runtime version in this approved plan.
resource "aws_bedrockagentcore_agent_runtime_endpoint" "chat" {
  name                  = "live"
  agent_runtime_id      = aws_bedrockagentcore_agent_runtime.chat.agent_runtime_id
  agent_runtime_version = aws_bedrockagentcore_agent_runtime.chat.agent_runtime_version
  depends_on            = [aws_cloudwatch_log_group.chat_runtime, aws_cloudwatch_log_stream.chat_runtime_otel, terraform_data.chat_config_ready]
}
