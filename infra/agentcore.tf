/*
 * Agent runtime, memory and managed configuration.
 *
 * Purpose:
 *   Operate the authenticated chat agent with reviewed images, safety checks and versioned behavior.
 *
 * Responsibilities:
 *   - Deploy the Cognito-authenticated Runtime, immutable images and Guardrails.
 *   - Encrypt conversation memory, runtime logs and restricted security alert content.
 *   - Publish managed prompts and roll out validated AppConfig snapshots with rollback monitoring.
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
        input_strength  = "MEDIUM"
        output_strength = filters_config.value == "PROMPT_ATTACK" ? "NONE" : "MEDIUM"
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
    actions   = ["kms:Decrypt", "kms:DescribeKey", "kms:GenerateDataKey"]
    resources = [aws_kms_key.coordination.arn]
  }
  statement {
    actions   = ["dynamodb:UpdateItem"]
    resources = [aws_dynamodb_table.coordination.arn]
    condition {
      test     = "ForAllValues:StringLike"
      variable = "dynamodb:LeadingKeys"
      values   = ["quota#runtime#*"]
    }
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
    COORDINATION_TABLE       = aws_dynamodb_table.coordination.name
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

# Receive OpenTelemetry log records before the first export; AgentCore creates this stream only in groups it owns.
resource "aws_cloudwatch_log_stream" "chat_runtime_otel" {
  for_each       = aws_cloudwatch_log_group.chat_runtime
  name           = "otel-rt-logs"
  log_group_name = each.value.name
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

resource "aws_kms_key" "chat_memory" {
  description         = "${local.name} chat history"
  enable_key_rotation = true
  policy              = data.aws_iam_policy_document.chat_memory.json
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

###############################
# Role templates and releases:
# releases.json records each role's reviewed template hash. Update it with the
# template. A change replaces that role's version; Terraform deletes the old one
# only after the new configuration deployment, including its rollback bake.
###############################

locals {
  prompt_templates = { for role in ["orchestrator", "research", "analysis"] : role => file("${path.module}/prompts/${role}.txt") }
  prompt_variables = { orchestrator = [], research = ["tools"], analysis = ["tools"] }
  prompt_releases  = jsondecode(file("${path.module}/prompts/releases.json"))
  prompt_selection = {
    for role in keys(local.prompt_templates) : role => {
      arn     = aws_bedrockagent_prompt.chat[role].arn
      version = awscc_bedrock_prompt_version.release[role].version
      variant = "default"
    }
  }
}

###############################
# Prompt drafts and published versions
###############################

# Hold each role's editable draft; serving requests only reference published versions.
resource "aws_bedrockagent_prompt" "chat" {
  for_each        = local.prompt_templates
  name            = "${local.name}-${each.key}"
  description     = "${each.key} system instructions for the chat orchestration"
  default_variant = "default"
  variant {
    name          = "default"
    model_id      = aws_bedrock_inference_profile.chat.arn
    template_type = "TEXT"
    template_configuration {
      text {
        text = each.value
        dynamic "input_variable" {
          for_each = local.prompt_variables[each.key]
          content {
            name = input_variable.value
          }
        }
      }
    }
  }
  lifecycle {
    precondition {
      condition     = sha256(each.value) == local.prompt_releases[each.key]
      error_message = "Record the changed ${each.key} template hash in prompts/releases.json."
    }
  }
}

# Snapshot the reviewed draft once per role; versions of one prompt must not be created concurrently.
resource "awscc_bedrock_prompt_version" "release" {
  for_each   = aws_bedrockagent_prompt.chat
  prompt_arn = each.value.arn
  # The description is create-only, so a template or model change publishes a replacement version.
  description = "sha256:${local.prompt_releases[each.key]} model:${local.chat_model_profile}"
  lifecycle {
    create_before_destroy = true
  }
}

# Forget the superseded per-release versions without deleting them; concurrent deletes on one prompt conflict.
removed {
  from = awscc_bedrock_prompt_version.chat
  lifecycle {
    destroy = false
  }
}

###############################
# Validated hosted configuration
###############################

# Keep the initial behavior identical to the existing protected Runtime.
locals {
  chat_capabilities = {
    schema_version  = 5
    model_profile   = aws_bedrock_inference_profile.chat.arn
    memory          = "full"
    tools           = ["read_document", "list_demo_catalog", "browse_page", "execute_python", "search_reports", "query_employees", "trace_relationships"]
    prompts         = local.prompt_selection
    safety_provider = "bedrock"
    max_tokens      = 2048
    timeout_seconds = 90
    resources = {
      region               = var.region
      guardrail_id         = aws_bedrock_guardrail.chat.guardrail_id
      guardrail_version    = aws_bedrock_guardrail_version.chat.version
      tools_url            = aws_bedrockagentcore_gateway.tools.gateway_url
      memory_id            = aws_bedrockagentcore_memory.chat.id
      archive_memory_id    = aws_bedrockagentcore_memory.archive.id
      long_term_memory_id  = aws_bedrockagentcore_memory.long_term.id
      long_term_strategies = { for kind, strategy in aws_bedrockagentcore_memory_strategy.long_term : kind => strategy.memory_strategy_id }
    }
  }
}

# Isolate configuration lifecycle from application request data.
resource "aws_appconfig_application" "chat" {
  name = "${local.name}-chat"
}

# Reject unsupported capabilities before a hosted version can be deployed.
resource "aws_appconfig_configuration_profile" "chat" {
  application_id     = aws_appconfig_application.chat.id
  name               = "capabilities"
  location_uri       = "hosted"
  type               = "AWS.Freeform"
  kms_key_identifier = aws_kms_key.chat_images.arn
  validator {
    type    = "JSON_SCHEMA"
    content = file("${path.module}/../backend/agentcore/chat/src/capabilities.schema.json")
  }
}

# Publish a content-addressed immutable configuration without sensitive request data.
resource "aws_appconfig_hosted_configuration_version" "chat" {
  application_id           = aws_appconfig_application.chat.id
  configuration_profile_id = aws_appconfig_configuration_profile.chat.configuration_profile_id
  content_type             = "application/json"
  content                  = jsonencode(local.chat_capabilities)
  version_label            = "config-${substr(sha256(jsonencode(local.chat_capabilities)), 0, 56)}"
}

###############################
# Monitored gradual rollout
###############################

# Give AppConfig only the alarm visibility needed for automatic rollback.
data "aws_iam_policy_document" "chat_config_monitor_trust" {
  provider = aws.policy
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["appconfig.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [data.aws_caller_identity.current.account_id]
    }
  }
}

# Separate rollback monitoring from application execution permissions.
resource "aws_iam_role" "chat_config_monitor" {
  name               = "${local.name}-config-monitor"
  assume_role_policy = data.aws_iam_policy_document.chat_config_monitor_trust.json
}

# DescribeAlarms does not support resource-level permissions for all alarm types.
data "aws_iam_policy_document" "chat_config_monitor" {
  provider = aws.policy
  statement {
    actions   = ["cloudwatch:DescribeAlarms"]
    resources = ["*"]
  }
}

# Allow monitoring without granting deployment or application writes.
resource "aws_iam_role_policy" "chat_config_monitor" {
  role   = aws_iam_role.chat_config_monitor.id
  policy = data.aws_iam_policy_document.chat_config_monitor.json
}

# Count sanitized failures because application errors intentionally return HTTP 200.
resource "aws_cloudwatch_log_metric_filter" "chat_config_failure" {
  for_each       = aws_cloudwatch_log_group.chat_runtime
  name           = "${local.name}-config-failure-${each.key}"
  log_group_name = each.value.name
  pattern        = "?\"Capability configuration unavailable\" ?\"Prompt configuration unavailable\" ?\"Generation failed\" ?\"Memory\" ?\"Safety check failed\""
  metric_transformation {
    name      = "RuntimeFailures"
    namespace = "${local.name}/Configuration"
    value     = "1"
  }
}

# Stop a rollout after any observed Runtime failure during deployment or bake time.
resource "aws_cloudwatch_metric_alarm" "chat_config_failure" {
  alarm_name          = "${local.name}-config-failure"
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = 1
  threshold           = 1
  metric_name         = "RuntimeFailures"
  namespace           = "${local.name}/Configuration"
  statistic           = "Sum"
  period              = 60
  treat_missing_data  = "notBreaching"
}

# Watch Runtime failures while AppConfig shifts clients to the new configuration.
resource "aws_appconfig_environment" "chat" {
  application_id = aws_appconfig_application.chat.id
  name           = var.environment
  monitor {
    alarm_arn      = aws_cloudwatch_metric_alarm.chat_config_failure.arn
    alarm_role_arn = aws_iam_role.chat_config_monitor.arn
  }
  depends_on = [aws_iam_role_policy.chat_config_monitor]
}

# Shift twenty percent per step with rollback monitoring; playground shortens both to speed up applies.
resource "aws_appconfig_deployment_strategy" "chat" {
  name                           = "${local.name}-gradual"
  deployment_duration_in_minutes = var.environment == "playground" ? 2 : 5
  final_bake_time_in_minutes     = var.environment == "playground" ? 3 : 10
  growth_factor                  = 20
  growth_type                    = "LINEAR"
  replicate_to                   = "NONE"
}

# Apply configuration only through the same reviewed runner plan as the Runtime.
resource "aws_appconfig_deployment" "chat" {
  description              = "Schema-5 capabilities with successful rollout readiness gate"
  application_id           = aws_appconfig_application.chat.id
  environment_id           = aws_appconfig_environment.chat.environment_id
  configuration_profile_id = aws_appconfig_configuration_profile.chat.configuration_profile_id
  configuration_version    = aws_appconfig_hosted_configuration_version.chat.version_number
  deployment_strategy_id   = aws_appconfig_deployment_strategy.chat.id
  kms_key_identifier       = aws_kms_key.chat_images.arn
  depends_on               = [aws_cloudwatch_log_metric_filter.chat_config_failure]
}


# AppConfig creation returns immediately; require rollout and bake success before promotion.
resource "terraform_data" "chat_config_ready" {
  triggers_replace = [aws_appconfig_deployment.chat.id]
  provisioner "local-exec" {
    command = "python3 ../scripts/wait_appconfig.py"
    environment = {
      APPCONFIG_APPLICATION_ID    = aws_appconfig_application.chat.id
      APPCONFIG_ENVIRONMENT_ID    = aws_appconfig_environment.chat.environment_id
      APPCONFIG_DEPLOYMENT_NUMBER = tostring(aws_appconfig_deployment.chat.deployment_number)
    }
  }
}
