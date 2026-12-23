/*
 * Versioned chat capabilities.
 *
 * Purpose:
 *   Deploy validated Runtime configuration gradually with monitored rollback.
 *
 * Responsibilities:
 *   - Encrypt hosted configurations and restrict Runtime to read-only polling.
 *   - Validate supported capabilities before deployment.
 *   - Roll back on sanitized Runtime failure metrics during rollout and bake time.
 */

###############################
# Validated hosted configuration
###############################

# Keep the initial behavior identical to the existing protected Runtime.
locals {
  chat_capabilities = {
    schema_version  = 4
    model_profile   = aws_bedrock_inference_profile.chat.arn
    memory          = "full"
    tools           = ["read_document", "list_demo_catalog", "browse_page", "execute_python"]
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
      code_interpreter_id  = aws_bedrockagentcore_code_interpreter.analysis.code_interpreter_id
      browser_id           = aws_bedrockagentcore_browser.research.browser_id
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
  description              = "Schema-4 capabilities with successful rollout readiness gate"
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
