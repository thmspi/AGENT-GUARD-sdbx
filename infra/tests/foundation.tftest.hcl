/*
 * Infrastructure security tests.
 *
 * Purpose:
 *   Verify legacy and playground infrastructure security boundaries without AWS calls.
 *
 * Responsibilities:
 *   - Provide isolated AWS mocks and offline policy rendering.
 *   - Assert security boundaries, shared account ownership and playground isolation.
 */

mock_provider "random" {}

# Supply distinct origin secrets during plan-only assertions.
override_resource {
  target          = random_password.api_origin["a"]
  override_during = plan
  values          = { result = "fixture-origin-a" }
}

# Keep both origin slots distinct for the WAF OR statement.
override_resource {
  target          = random_password.api_origin["b"]
  override_during = plan
  values          = { result = "fixture-origin-b" }
}

# Return a published version number for every planned prompt release.
mock_provider "awscc" {
  mock_resource "awscc_bedrock_prompt_version" {
    override_during = plan
    defaults        = { version = "1" }
  }
}

###############################
# Mock AWS resources and context
###############################

mock_provider "aws" {
  alias = "mocked"
  mock_resource "aws_dynamodb_table" {
    override_during = plan
    defaults        = { arn = "arn:aws:dynamodb:eu-west-3:000000000000:table/coordination" }
  }
  mock_resource "aws_api_gateway_stage" {
    override_during = plan
    defaults        = { arn = "arn:aws:apigateway:eu-west-3::/restapis/api/stages/dev" }
  }
  mock_resource "aws_sqs_queue" {
    override_during = plan
    defaults        = { arn = "arn:aws:sqs:eu-west-3:000000000000:cleanup-failed" }
  }
  mock_resource "aws_bedrockagent_prompt" {
    override_during = plan
    defaults        = { arn = "arn:aws:bedrock:eu-west-3:000000000000:prompt/PROMPT0001" }
  }
  mock_resource "aws_bedrockagentcore_browser" {
    override_during = plan
    defaults = {
      browser_id  = "research-abcdefghij"
      browser_arn = "arn:aws:bedrock-agentcore:eu-west-3:000000000000:browser-custom/research-abcdefghij"
    }
  }
  mock_resource "aws_vpc_endpoint" {
    override_during = plan
    defaults        = { id = "vpce-browser", prefix_list_id = "pl-s3" }
  }
  mock_resource "aws_bedrockagentcore_code_interpreter" {
    override_during = plan
    defaults = {
      code_interpreter_id  = "analysis-abcdefghij"
      code_interpreter_arn = "arn:aws:bedrock-agentcore:eu-west-3:000000000000:code-interpreter-custom/analysis-abcdefghij"
    }
  }
  mock_resource "aws_appconfig_application" {
    override_during = plan
    defaults = {
      id  = "app1234"
      arn = "arn:aws:appconfig:eu-west-3:000000000000:application/app1234"
    }
  }
  mock_resource "aws_appconfig_environment" {
    override_during = plan
    defaults        = { environment_id = "env1234" }
  }
  mock_resource "aws_appconfig_configuration_profile" {
    override_during = plan
    defaults        = { configuration_profile_id = "cfg1234" }
  }
  mock_resource "aws_bedrockagentcore_memory" {
    override_during = plan
    defaults = {
      id  = "chat_memory-abcdefghij"
      arn = "arn:aws:bedrock-agentcore:eu-west-3:000000000000:memory/chat_memory-abcdefghij"
    }
  }
  mock_resource "aws_bedrockagentcore_memory_strategy" {
    override_during = plan
    defaults        = { memory_strategy_id = "strategy-abcdefghij" }
  }
  mock_resource "aws_eip" {
    override_during = plan
    defaults        = { public_ip = "203.0.113.10" }
  }
  mock_resource "aws_wafv2_ip_set" {
    override_during = plan
    defaults        = { arn = "arn:aws:wafv2:us-east-1:000000000000:global/ipset/canary/test" }
  }
  mock_resource "aws_s3_object" {
    override_during = plan
    defaults        = { version_id = "version1" }
  }
  mock_resource "aws_wafv2_web_acl" {
    override_during = plan
    defaults        = { arn = "arn:aws:wafv2:us-east-1:000000000000:global/webacl/test/test" }
  }
  mock_resource "aws_cloudfront_distribution" {
    override_during = plan
    defaults        = { arn = "arn:aws:cloudfront::000000000000:distribution/test" }
  }
  mock_resource "aws_cloudfront_response_headers_policy" {
    override_during = plan
    defaults        = { id = "legacy-headers-policy" }
  }
  mock_resource "aws_bedrockagentcore_gateway" {
    override_during = plan
    defaults = {
      gateway_arn = "arn:aws:bedrock-agentcore:eu-west-3:000000000000:gateway/demo-gateway-abcdefghij"
      gateway_id  = "demo-gateway-abcdefghij"
      gateway_url = "https://demo-gateway-abcdefghij.gateway.bedrock-agentcore.eu-west-3.amazonaws.com/mcp"
    }
  }
  mock_resource "aws_bedrockagentcore_policy_engine" {
    override_during = plan
    defaults = {
      policy_engine_arn = "arn:aws:bedrock-agentcore:eu-west-3:000000000000:policy-engine/demo_engine-abcdefghij"
      policy_engine_id  = "demo_engine-abcdefghij"
    }
  }
  mock_resource "aws_s3vectors_index" {
    override_during = plan
    defaults        = { index_arn = "arn:aws:s3vectors:eu-west-3:000000000000:bucket/reports/index/reports" }
  }
  mock_resource "aws_secretsmanager_secret" {
    override_during = plan
    defaults        = { arn = "arn:aws:secretsmanager:eu-west-3:000000000000:secret:reader-abcdef" }
  }
  mock_resource "aws_rds_cluster" {
    override_during = plan
    defaults = {
      arn                = "arn:aws:rds:eu-west-3:000000000000:cluster:investigation"
      master_user_secret = [{ secret_arn = "arn:aws:secretsmanager:eu-west-3:000000000000:secret:admin-abcdef", kms_key_id = "key", secret_status = "active" }]
    }
  }
  mock_resource "aws_lambda_function" {
    override_during = plan
    defaults        = { arn = "arn:aws:lambda:eu-west-3:000000000000:function:mock-function" }
  }
  mock_resource "aws_bedrockagentcore_agent_runtime" {
    override_during = plan
    defaults = {
      agent_runtime_arn     = "arn:aws:bedrock-agentcore:eu-west-3:000000000000:runtime/agent_guard_dev_chat-abcdefghij"
      agent_runtime_id      = "agent_guard_dev_chat-abcdefghij"
      agent_runtime_version = "1"
    }
  }
  mock_resource "aws_grafana_workspace" {
    override_during = plan
    defaults = {
      id       = "g-abcdef1234"
      endpoint = "g-abcdef1234.grafana-workspace.eu-west-1.amazonaws.com"
    }
  }
  mock_resource "aws_bedrockagentcore_agent_runtime_endpoint" {
    override_during = plan
    defaults        = { agent_runtime_endpoint_arn = "arn:aws:bedrock-agentcore:eu-west-3:000000000000:runtime/agent_guard_dev_chat-abcdefghij/runtime-endpoint/live" }
  }
  mock_resource "aws_bedrock_guardrail" {
    override_during = plan
    defaults = {
      guardrail_arn = "arn:aws:bedrock:eu-west-3:000000000000:guardrail/testguardrail"
      guardrail_id  = "testguardrail"
    }
  }
  mock_resource "aws_bedrock_guardrail_version" {
    override_during = plan
    defaults        = { version = "1" }
  }
  mock_resource "aws_cognito_user_pool" {
    override_during = plan
    defaults        = { endpoint = "cognito-idp.eu-west-3.amazonaws.com/eu-west-3_example", id = "eu-west-3_example" }
  }
  mock_resource "aws_cognito_user_pool_client" {
    override_during = plan
    defaults        = { id = "webclient123" }
  }
  mock_data "aws_caller_identity" {
    defaults = { account_id = "000000000000" }
  }
  mock_data "aws_partition" {
    defaults = { partition = "aws", dns_suffix = "amazonaws.com" }
  }
  mock_data "aws_cloudfront_response_headers_policy" {
    defaults = { id = "67f7725c-6f97-4210-82d7-5512b31e9d03" }
  }
}

# Policy documents are evaluated by the real provider without contacting AWS.
provider "aws" {
  alias                       = "policy"
  region                      = "eu-west-3"
  access_key                  = "testing"
  secret_key                  = "testing"
  skip_credentials_validation = true
  skip_requesting_account_id  = true
  skip_metadata_api_check     = true
}

###############################
# Development security boundaries
###############################

# Verify development authentication, runtime, storage, and edge security.
# Give the archive a distinct identity to test isolation from extraction strategies.
override_resource {
  target          = aws_bedrockagentcore_memory.archive
  override_during = plan
  values = {
    id  = "archive-abcdefghij"
    arn = "arn:aws:bedrock-agentcore:eu-west-3:000000000000:memory/archive-abcdefghij"
  }
}

# Give the browser policy bucket a stable name for policy assertions.
override_resource {
  target          = aws_s3_bucket.browser_policy
  override_during = plan
  values = {
    bucket = "agent-guard-dev-browser-policy-abc"
    arn    = "arn:aws:s3:::agent-guard-dev-browser-policy-abc"
  }
}

# Give the alert log group a stable identity for Runtime policy assertions.
override_resource {
  target          = aws_cloudwatch_log_group.security_alerts
  override_during = plan
  values          = { arn = "arn:aws:logs:eu-west-3:000000000000:log-group:/agent-guard/security-alerts" }
}

# Give the rollback alarm a stable identity for plan-only monitor assertions.
override_resource {
  target          = aws_cloudwatch_metric_alarm.chat_config_failure
  override_during = plan
  values          = { arn = "arn:aws:cloudwatch:eu-west-3:000000000000:alarm:config-failure" }
}

# Give the monitoring role a stable identity without replacing its trust policy.
override_resource {
  target          = aws_iam_role.chat_config_monitor
  override_during = plan
  values          = { arn = "arn:aws:iam::000000000000:role/config-monitor" }
}

run "dev_security_boundaries" {
  command   = plan
  providers = { aws = aws.mocked, aws.grafana = aws.mocked, aws.policy = aws.policy, awscc = awscc, random = random }

  # Reject unsupported capabilities with the same schema shipped in the Runtime image.
  assert {
    condition = (
      one(aws_appconfig_configuration_profile.chat.validator).type == "JSON_SCHEMA" &&
      jsondecode(one(aws_appconfig_configuration_profile.chat.validator).content).additionalProperties == false &&
      jsondecode(aws_appconfig_hosted_configuration_version.chat.content) == local.chat_capabilities &&
      aws_appconfig_configuration_profile.chat.kms_key_identifier == aws_kms_key.chat_images.arn &&
      aws_appconfig_deployment.chat.kms_key_identifier == aws_kms_key.chat_images.arn
    )
    error_message = "Hosted configuration must be encrypted and validated against the Runtime schema."
  }

  # Preserve bounded rollout and monitored bake time for automatic rollback.
  assert {
    condition = (
      aws_appconfig_deployment_strategy.chat.growth_factor == 20 &&
      aws_appconfig_deployment_strategy.chat.growth_type == "LINEAR" &&
      aws_appconfig_deployment_strategy.chat.deployment_duration_in_minutes == 5 &&
      aws_appconfig_deployment_strategy.chat.final_bake_time_in_minutes == 10 &&
      one(aws_appconfig_environment.chat.monitor).alarm_arn == aws_cloudwatch_metric_alarm.chat_config_failure.arn &&
      one(aws_appconfig_environment.chat.monitor).alarm_role_arn == aws_iam_role.chat_config_monitor.arn &&
      aws_cloudwatch_metric_alarm.chat_config_failure.threshold == 1 &&
      length(aws_cloudwatch_log_metric_filter.chat_config_failure) == 2
    )
    error_message = "Configuration rollout must retain gradual delivery and failure-triggered rollback."
  }

  # Limit configuration data access to this environment and profile, without deployment writes.
  assert {
    condition = (
      anytrue([for statement in data.aws_iam_policy_document.chat_runtime.statement : toset(statement.actions) == toset(["appconfig:StartConfigurationSession", "appconfig:GetLatestConfiguration"]) && toset(statement.resources) == toset(["arn:aws:appconfig:eu-west-3:000000000000:application/app1234/environment/env1234/configuration/cfg1234"])]) &&
      aws_bedrockagentcore_agent_runtime.chat.environment_variables.APPCONFIG_APPLICATION_ID == "app1234" &&
      aws_bedrockagentcore_agent_runtime.chat.environment_variables.APPCONFIG_ENVIRONMENT_ID == "env1234" &&
      aws_bedrockagentcore_agent_runtime.chat.environment_variables.APPCONFIG_PROFILE_ID == "cfg1234" &&
      toset(keys(aws_bedrockagentcore_agent_runtime.chat.environment_variables)) == toset(["APPCONFIG_APPLICATION_ID", "APPCONFIG_ENVIRONMENT_ID", "APPCONFIG_PROFILE_ID", "COORDINATION_TABLE", "DEPLOYMENT_ENVIRONMENT", "MODEL_NAME", "MODEL_PRICE_USD_PER_MILLION_TOKENS", "OTEL_PYTHON_LOGGING_AUTO_INSTRUMENTATION_ENABLED", "OTEL_RESOURCE_ATTRIBUTES", "SECURITY_ALERT_LOG_GROUP"])
    )
    error_message = "Runtime must only poll the selected AppConfig profile and receive only telemetry settings."
  }

  # Read only the selected managed prompts and their versions, without edit or publish rights.
  assert {
    condition = (
      anytrue([for statement in data.aws_iam_policy_document.chat_runtime.statement : toset(statement.actions) == toset(["bedrock:GetPrompt"]) && toset(statement.resources) == toset(["arn:aws:bedrock:eu-west-3:000000000000:prompt/PROMPT0001", "arn:aws:bedrock:eu-west-3:000000000000:prompt/PROMPT0001:*"])]) &&
      length([for statement in data.aws_iam_policy_document.chat_runtime.statement : statement if length([for action in statement.actions : action if can(regex("^bedrock:(Create|Update|Delete)Prompt", action))]) > 0]) == 0
    )
    error_message = "Runtime must only read the selected managed prompts."
  }

  # Select an explicit published version of each role's newest reviewed template.
  assert {
    condition = (
      toset(keys(local.chat_capabilities.prompts)) == toset(["orchestrator", "research", "analysis"]) &&
      alltrue([for role, item in local.chat_capabilities.prompts : item.arn == aws_bedrockagent_prompt.chat[role].arn && item.version == "1" && item.variant == "default"]) &&
      alltrue([for role, prompt in aws_bedrockagent_prompt.chat : one(prompt.variant).model_id == aws_bedrock_inference_profile.chat.arn && one(prompt.variant).template_type == "TEXT"]) &&
      toset(keys(awscc_bedrock_prompt_version.release)) == toset(keys(local.prompt_templates)) &&
      alltrue([for role, version in awscc_bedrock_prompt_version.release : version.description == "sha256:${sha256(local.prompt_templates[role])} model:eu.amazon.nova-2-lite-v1:0"]) &&
      alltrue([for role, hash in local.prompt_releases : hash == sha256(local.prompt_templates[role])])
    )
    error_message = "Each role must serve one published version of its reviewed template and current model."
  }

  # Name every enabled tool to the orchestrator so tool requests are delegated instead of refused.
  assert {
    condition     = alltrue([for tool in local.chat_capabilities.tools : strcontains(local.prompt_templates.orchestrator, tool)])
    error_message = "The orchestrator prompt must name every enabled tool and its specialist."
  }

  # Run analysis code only on a network-isolated interpreter that only the workbench target may drive.
  assert {
    condition = (
      one(aws_bedrockagentcore_code_interpreter.analysis.network_configuration).network_mode == "SANDBOX" &&
      aws_bedrockagentcore_code_interpreter.analysis.execution_role_arn == null &&
      anytrue([for statement in data.aws_iam_policy_document.workbench.statement : toset(statement.actions) == toset(["bedrock-agentcore:StartCodeInterpreterSession", "bedrock-agentcore:InvokeCodeInterpreter", "bedrock-agentcore:StopCodeInterpreterSession"]) && toset(statement.resources) == toset(["arn:aws:bedrock-agentcore:eu-west-3:000000000000:code-interpreter-custom/analysis-abcdefghij"])]) &&
      aws_lambda_function.workbench.environment[0].variables.CODE_INTERPRETER_ID == "analysis-abcdefghij" &&
      !contains(keys(local.chat_capabilities.resources), "code_interpreter_id") &&
      contains(local.chat_capabilities.tools, "execute_python")
    )
    error_message = "Analysis code must run only in the isolated interpreter, through the workbench target."
  }

  # The Runtime reaches the sandbox and browser only through the Gateway, never directly.
  assert {
    condition = (
      alltrue([for statement in data.aws_iam_policy_document.chat_runtime.statement : alltrue([for action in statement.actions : !can(regex("CodeInterpreter|Browser", action))])]) &&
      alltrue([for statement in data.aws_iam_policy_document.chat_runtime.statement : !contains(statement.actions, "s3:GetObject")])
    )
    error_message = "The Runtime must not drive the interpreter or browser outside Gateway policy."
  }

  # Limit research browsing to the reviewed domains through Chrome policy and session-only access.
  assert {
    condition = (
      one(aws_bedrockagentcore_browser.research.network_configuration).network_mode == "VPC" &&
      aws_bedrockagentcore_browser.research.execution_role_arn == null &&
      one(one(one(aws_bedrockagentcore_browser.research.enterprise_policy).location).s3).prefix == "policy/managed.json" &&
      jsondecode(aws_s3_object.browser_policy.content).URLBlocklist == ["*"] &&
      contains(jsondecode(aws_s3_object.browser_policy.content).URLAllowlist, "https://wikipedia.org") &&
      length(jsondecode(aws_s3_object.browser_policy.content).URLAllowlist) == length(local.browser_domains) + 1 &&
      jsondecode(aws_s3_object.browser_policy.content).DnsOverHttpsMode == "off" &&
      jsondecode(aws_s3_object.browser_policy.content).DownloadRestrictions == 3 &&
      aws_lambda_function.workbench.environment[0].variables.BROWSER_ID == "research-abcdefghij" &&
      !contains(keys(local.chat_capabilities.resources), "browser_id") &&
      contains(local.chat_capabilities.tools, "browse_page") &&
      anytrue([for statement in data.aws_iam_policy_document.workbench.statement : toset(statement.actions) == toset(["bedrock-agentcore:StartBrowserSession", "bedrock-agentcore:ConnectBrowserAutomationStream", "bedrock-agentcore:StopBrowserSession"]) && toset(statement.resources) == toset(["arn:aws:bedrock-agentcore:eu-west-3:000000000000:browser-custom/research-abcdefghij"])]) &&
      anytrue([for statement in data.aws_iam_policy_document.workbench.statement : toset(statement.actions) == toset(["s3:GetObject", "s3:GetObjectVersion"]) && toset(statement.resources) == toset(["arn:aws:s3:::agent-guard-dev-browser-policy-abc/policy/managed.json"])])
    )
    error_message = "The research browser must use the reviewed Chrome policy and scoped workbench access."
  }

  # Resolve only reviewed domains and their CDN aliases, fail closed and refuse every other name.
  assert {
    condition = (
      contains(aws_route53_resolver_firewall_domain_list.browser_allowed.domains, "wikipedia.org.") &&
      contains(aws_route53_resolver_firewall_domain_list.browser_allowed.domains, "*.wikipedia.org.") &&
      length(aws_route53_resolver_firewall_domain_list.browser_allowed.domains) == 2 * length(local.browser_domains) &&
      aws_route53_resolver_firewall_domain_list.browser_everything.domains == toset(["*."]) &&
      aws_route53_resolver_firewall_rule.browser_allow.action == "ALLOW" &&
      aws_route53_resolver_firewall_rule.browser_allow.firewall_domain_redirection_action == "TRUST_REDIRECTION_DOMAIN" &&
      aws_route53_resolver_firewall_rule.browser_block.action == "BLOCK" &&
      aws_route53_resolver_firewall_rule.browser_block.block_response == "NXDOMAIN" &&
      aws_route53_resolver_firewall_rule.browser_allow.priority < aws_route53_resolver_firewall_rule.browser_block.priority &&
      aws_route53_resolver_firewall_config.browser.firewall_fail_open == "DISABLED" &&
      alltrue([for group, domains in jsondecode(file("browser/allowed-domains.json")) : length(domains) > 0 && alltrue([for domain in domains : can(regex("^[a-z0-9.-]+\\.[a-z]{2,}$", domain))])])
    )
    error_message = "Browser DNS must allow only the reviewed domains and fail closed."
  }

  # Give browser interfaces no public address, only NAT egress over HTTPS and DNS to the VPC resolver.
  assert {
    condition = (
      alltrue([for subnet in aws_subnet.browser : !subnet.map_public_ip_on_launch]) &&
      toset([for route in aws_route_table.browser.route : route.cidr_block]) == toset(["0.0.0.0/0"]) &&
      alltrue([for route in aws_route_table.browser.route : route.gateway_id == null]) &&
      length(aws_security_group.browser.egress) == 3 &&
      alltrue([for rule in aws_security_group.browser.egress : (rule.from_port == 443 && rule.protocol == "tcp") || (rule.from_port == 53 && toset(rule.cidr_blocks) == toset(["10.42.0.2/32"]))]) &&
      aws_flow_log.browser.traffic_type == "ALL" &&
      aws_cloudwatch_log_group.browser_flow.kms_key_id == aws_kms_key.logs.arn &&
      aws_cloudwatch_log_group.browser_dns.kms_key_id == aws_kms_key.logs.arn &&
      aws_s3_bucket_public_access_block.browser_policy.block_public_policy
    )
    error_message = "The browser network must expose no public interfaces and allow only HTTPS and VPC DNS."
  }

  # Keep the monitoring workspace off until an administrator is named.
  assert {
    condition     = length(aws_grafana_workspace.monitoring) == 0 && length(terraform_data.grafana_publish) == 0 && length(aws_iam_role.grafana) == 0
    error_message = "Without a Grafana administrator no monitoring resources may exist."
  }

  # Count prompt resolution failures toward automatic configuration rollback.
  assert {
    condition     = alltrue([for filter in aws_cloudwatch_log_metric_filter.chat_config_failure : strcontains(filter.pattern, "Prompt configuration unavailable")])
    error_message = "Prompt failures must trigger configuration rollback."
  }

  # Supply stable resource attributes for plan-time security assertions.
  override_resource {
    target          = aws_kms_key.logs
    override_during = plan
    values          = { arn = "arn:aws:kms:eu-west-3:000000000000:key/test" }
  }
  override_resource {
    target          = aws_kms_key.chat_memory
    override_during = plan
    values          = { arn = "arn:aws:kms:eu-west-3:000000000000:key/chat-memory" }
  }
  override_resource {
    target          = aws_lambda_code_signing_config.app
    override_during = plan
    values          = { arn = "arn:aws:lambda:eu-west-3:000000000000:code-signing-config:test" }
  }
  override_resource {
    target          = aws_bedrock_inference_profile.chat
    override_during = plan
    values          = { arn = "arn:aws:bedrock:eu-west-3:000000000000:application-inference-profile/test" }
  }
  override_resource {
    target          = aws_iam_role.chat_runtime
    override_during = plan
    values          = { id = "runtime-role", arn = "arn:aws:iam::000000000000:role/runtime-role" }
  }
  override_resource {
    target          = aws_iam_role.lambda["api"]
    override_during = plan
    values          = { id = "api-role", arn = "arn:aws:iam::000000000000:role/api-role" }
  }
  override_resource {
    target          = aws_kms_key.tools
    override_during = plan
    values          = { arn = "arn:aws:kms:eu-west-3:000000000000:key/tools-key" }
  }
  override_resource {
    target          = aws_kms_key.chat_images
    override_during = plan
    values          = { arn = "arn:aws:kms:eu-west-3:000000000000:key/runtime-images" }
  }
  override_resource {
    target          = aws_ecr_repository.chat
    override_during = plan
    values          = { repository_url = "000000000000.dkr.ecr.eu-west-3.amazonaws.com/agent-guard-dev-chat" }
  }
  variables {
    environment = "dev"
  }

  ###############################
  # Identity and runtime
  ###############################

  # Store bounded coordination records in an encrypted on-demand table with automatic expiry.
  assert {
    condition = (
      aws_dynamodb_table.coordination.billing_mode == "PAY_PER_REQUEST" &&
      aws_dynamodb_table.coordination.hash_key == "id" &&
      one(aws_dynamodb_table.coordination.ttl).attribute_name == "expires_at" &&
      one(aws_dynamodb_table.coordination.ttl).enabled
    )
    error_message = "Coordination records require on-demand capacity and expiry."
  }

  # Run the Gateway request interceptor with authenticated headers before target dispatch.
  assert {
    condition = (
      contains(one(aws_bedrockagentcore_gateway.tools.interceptor_configuration).interception_points, "REQUEST") &&
      one(one(aws_bedrockagentcore_gateway.tools.interceptor_configuration).input_configuration).pass_request_headers
    )
    error_message = "The Gateway must apply the authenticated per-user request quota."
  }

  # Forward only the interceptor's caller digest to the workbench target.
  assert {
    condition     = contains(one(aws_bedrockagentcore_gateway_target.workbench.metadata_configuration).allowed_request_headers, "quota_subject")
    error_message = "The workbench needs the interceptor's authenticated caller digest."
  }

  # Physical cleanup is private, bounded to four slots, retry-bounded and retains failures encrypted.
  assert {
    condition = (
      aws_lambda_function.cleanup.reserved_concurrent_executions == 4 &&
      aws_lambda_function.cleanup.timeout == 900 &&
      aws_lambda_function.cleanup.code_signing_config_arn == aws_lambda_code_signing_config.app.arn &&
      aws_lambda_function.cleanup.environment[0].variables.CLEANUP_WORKER == "true" &&
      aws_lambda_function.cleanup.environment[0].variables.POWERTOOLS_LOGGER_LOG_EVENT == "false" &&
      aws_lambda_function_event_invoke_config.cleanup.maximum_retry_attempts == 2 &&
      aws_lambda_function_event_invoke_config.cleanup.maximum_event_age_in_seconds == 3600 &&
      aws_lambda_function.cleanup.dead_letter_config[0].target_arn == aws_sqs_queue.cleanup_failed.arn &&
      aws_sqs_queue.cleanup_failed.kms_master_key_id == aws_kms_key.chat_memory.arn &&
      aws_sqs_queue.cleanup.fifo_queue &&
      aws_sqs_queue.cleanup.visibility_timeout_seconds >= 6 * aws_lambda_function.cleanup.timeout &&
      aws_sqs_queue.cleanup_fifo_failed.fifo_queue &&
      aws_lambda_event_source_mapping.cleanup.batch_size == 1 &&
      toset(data.aws_iam_policy_document.stream_history.statement[0].resources) == toset([aws_sqs_queue.cleanup.arn]) &&
      anytrue([for statement in data.aws_iam_policy_document.stream_history.statement : toset(statement.actions) == toset(["lambda:InvokeFunction"]) && toset(statement.resources) == toset(["arn:aws:lambda:eu-west-3:000000000000:function:agent-guard-dev-cleanup"])])
    )
    error_message = "Cleanup must use a signed private worker with scoped invocation and an encrypted failure queue."
  }

  # Authentication.
  assert {
    condition     = aws_cognito_user_pool.users.admin_create_user_config[0].allow_admin_create_user_only && !aws_cognito_user_pool_client.web.generate_secret
    error_message = "The user pool must be invitation-only with a public app client."
  }

  # Keep development free of live acceptance test identities.
  assert {
    condition     = length(aws_cognito_user.e2e) == 0 && length(aws_ssm_parameter.e2e) == 0
    error_message = "Development must not provision E2E test accounts."
  }

  # Only the intended AWS services may assume the execution roles.
  assert {
    condition = (
      jsondecode(aws_iam_role.lambda["api"].assume_role_policy).Statement[0].Principal.Service == "lambda.amazonaws.com" &&
      jsondecode(aws_iam_role.gateway_logs.assume_role_policy).Statement[0].Principal.Service == "apigateway.amazonaws.com"
    )
    error_message = "Execution roles must retain their service-specific trust principals."
  }

  # Log encryption must remain scoped to this application's CloudWatch log groups.
  assert {
    condition = (
      jsondecode(data.aws_iam_policy_document.logs.json).Statement[1].Principal.Service == "logs.eu-west-3.amazonaws.com" &&
      toset(jsondecode(data.aws_iam_policy_document.logs.json).Statement[1].Condition.ArnLike["kms:EncryptionContext:aws:logs:arn"]) == toset(["arn:aws:logs:eu-west-3:000000000000:log-group:*agent-guard-dev*", "arn:aws:logs:eu-west-3:000000000000:log-group:/aws/bedrock-agentcore/runtimes/agent_guard_dev_chat-*"]) &&
      jsondecode(data.aws_iam_policy_document.chat_memory.json).Statement[0].Principal.AWS == "arn:aws:iam::000000000000:root"
    )
    error_message = "KMS policies must retain account administration and application-scoped log encryption."
  }

  # Both frontend bucket policies must restrict CloudFront access and require HTTPS.
  assert {
    condition = alltrue([for document in [data.aws_iam_policy_document.web, data.aws_iam_policy_document.web_failover] :
      length(document.statement) == 2 &&
      document.statement[0].effect == "Allow" &&
      toset(document.statement[0].actions) == toset(["s3:GetObject"]) &&
      one(document.statement[0].principals).type == "Service" &&
      toset(one(document.statement[0].principals).identifiers) == toset(["cloudfront.amazonaws.com"]) &&
      one(document.statement[0].condition).test == "StringEquals" &&
      one(document.statement[0].condition).variable == "AWS:SourceArn" &&
      toset(one(document.statement[0].condition).values) == toset([aws_cloudfront_distribution.web.arn]) &&
      document.statement[1].effect == "Deny" &&
      toset(document.statement[1].actions) == toset(["s3:*"]) &&
      one(document.statement[1].principals).type == "*" &&
      toset(one(document.statement[1].principals).identifiers) == toset(["*"]) &&
      one(document.statement[1].condition).test == "Bool" &&
      one(document.statement[1].condition).variable == "aws:SecureTransport" &&
      toset(one(document.statement[1].condition).values) == toset(["false"])
    ])
    error_message = "Frontend access must remain distribution-scoped and deny insecure transport."
  }

  # Lambda runtime.
  assert {
    condition     = alltrue([for fn in aws_lambda_function.app : fn.architectures == tolist(["arm64"]) && fn.tracing_config[0].mode == "Active"])
    error_message = "All application Lambdas must run on ARM64 with tracing."
  }

  # Lambda runtime.
  assert {
    condition     = aws_lambda_function.app["api"].runtime == "provided.al2023"
    error_message = "The API Lambda must use the provided.al2023 custom runtime."
  }

  # Bound API concurrency with room for four acceptance shards resetting two accounts at once.
  assert {
    condition     = aws_lambda_function.app["api"].reserved_concurrent_executions == 25 && aws_lambda_function.mock.reserved_concurrent_executions == 5
    error_message = "Outside playground the API Lambda must reserve 25 and the tool target 5 concurrent executions."
  }

  ###############################
  # Chat storage and model access
  ###############################

  # Preserve the separate encrypted AgentCore archive without extraction.
  assert {
    condition = (
      aws_bedrockagentcore_memory.archive.event_expiry_duration == 365 &&
      aws_bedrockagentcore_memory.archive.encryption_key_arn == aws_kms_key.chat_memory.arn &&
      alltrue([for strategy in aws_bedrockagentcore_memory_strategy.long_term : strategy.memory_id != aws_bedrockagentcore_memory.archive.id])
    )
    error_message = "The full history archive must retain events for 365 days without extraction strategies."
  }

  # Verify short-term recall retention, encryption and least-privilege access.
  assert {
    condition = (
      aws_bedrockagentcore_memory.chat.event_expiry_duration == 7 &&
      aws_bedrockagentcore_memory.chat.encryption_key_arn == aws_kms_key.chat_memory.arn &&
      local.chat_capabilities.resources.memory_id == aws_bedrockagentcore_memory.chat.id &&
      local.chat_capabilities.resources.archive_memory_id == aws_bedrockagentcore_memory.archive.id &&
      anytrue([for statement in data.aws_iam_policy_document.chat_runtime.statement : toset(statement.actions) == toset(["bedrock-agentcore:ListEvents", "bedrock-agentcore:ListMemoryRecords"]) && toset(statement.resources) == toset([aws_bedrockagentcore_memory.archive.arn])]) &&
      anytrue([for statement in data.aws_iam_policy_document.chat_runtime.statement : toset(statement.actions) == toset(["bedrock-agentcore:ListEvents", "bedrock-agentcore:CreateEvent"]) && toset(statement.resources) == toset([aws_bedrockagentcore_memory.chat.arn])]) &&
      anytrue([for statement in data.aws_iam_policy_document.chat_runtime.statement : toset(statement.actions) == toset(["kms:Decrypt", "kms:DescribeKey", "kms:GenerateDataKey"]) && toset(statement.resources) == toset([aws_kms_key.chat_memory.arn])])
    )
    error_message = "Short-term recall must use seven-day encrypted storage with scoped ownership and event permissions."
  }

  # Verify all built-in long-term strategies, exact namespaces and scoped Runtime access.
  assert {
    condition = (
      aws_bedrockagentcore_memory.long_term.event_expiry_duration == 7 &&
      aws_bedrockagentcore_memory.long_term.encryption_key_arn == aws_kms_key.chat_memory.arn &&
      local.chat_capabilities.resources.long_term_memory_id == aws_bedrockagentcore_memory.long_term.id &&
      local.chat_capabilities.resources.long_term_strategies == { for kind, strategy in aws_bedrockagentcore_memory_strategy.long_term : kind => strategy.memory_strategy_id } &&
      alltrue([for kind, strategy in aws_bedrockagentcore_memory_strategy.long_term : strategy.memory_id == aws_bedrockagentcore_memory.long_term.id && toset(strategy.namespace_templates) == toset([kind == "summaries" ? "/summaries/{actorId}/{sessionId}/" : "/${kind}/{actorId}/"])]) &&
      aws_bedrockagentcore_memory_strategy.long_term["facts"].type == "SEMANTIC" &&
      aws_bedrockagentcore_memory_strategy.long_term["preferences"].type == "USER_PREFERENCE" &&
      aws_bedrockagentcore_memory_strategy.long_term["summaries"].type == "SUMMARIZATION" &&
      anytrue([for statement in data.aws_iam_policy_document.chat_runtime.statement : toset(statement.actions) == toset(["bedrock-agentcore:CreateEvent", "bedrock-agentcore:RetrieveMemoryRecords"]) && toset(statement.resources) == toset([aws_bedrockagentcore_memory.long_term.arn])])
    )
    error_message = "Long-term memory must extract all three categories into user namespaces with encrypted storage and scoped Runtime access."
  }

  # Restrict coordination writes while keeping chat content in AgentCore Memory.
  assert {
    condition = (
      length([for statement in data.aws_iam_policy_document.stream_history.statement : statement if contains(statement.actions, "dynamodb:PutItem")]) == 1 &&
      length([for statement in data.aws_iam_policy_document.chat_runtime.statement : statement if contains(statement.actions, "dynamodb:UpdateItem")]) == 1 &&
      alltrue([for statement in data.aws_iam_policy_document.stream_history.statement : anytrue([for action in statement.actions : startswith(action, "dynamodb:")]) ? (toset(statement.actions) == toset(["dynamodb:PutItem", "dynamodb:DeleteItem"]) && toset(statement.resources) == toset([aws_dynamodb_table.coordination.arn]) && one(statement.condition).test == "ForAllValues:StringLike" && one(statement.condition).variable == "dynamodb:LeadingKeys" && toset(one(statement.condition).values) == toset(["cleanup#*", "quota#history#*"])) : true]) &&
      alltrue([for statement in data.aws_iam_policy_document.chat_runtime.statement : anytrue([for action in statement.actions : startswith(action, "dynamodb:")]) ? (toset(statement.actions) == toset(["dynamodb:UpdateItem"]) && toset(statement.resources) == toset([aws_dynamodb_table.coordination.arn]) && one(statement.condition).test == "ForAllValues:StringLike" && one(statement.condition).variable == "dynamodb:LeadingKeys" && toset(one(statement.condition).values) == toset(["quota#runtime#*"])) : true]) &&
      anytrue([for statement in data.aws_iam_policy_document.stream_history.statement : contains(statement.actions, "bedrock-agentcore:CreateEvent") && toset(statement.resources) == toset([aws_bedrockagentcore_memory.archive.arn])]) &&
      anytrue([for statement in data.aws_iam_policy_document.stream_history.statement : contains(statement.actions, "bedrock-agentcore:DeleteMemoryRecord") && toset(statement.resources) == toset([aws_bedrockagentcore_memory.long_term.arn])])
    )
    error_message = "Chat content must stay in AgentCore Memory and coordination writes must use scoped keys."
  }

  # Chat history routes.
  assert {
    condition = (
      aws_lambda_function.app["api"].environment[0].variables.AGENTCORE_ARCHIVE_MEMORY_ID == aws_bedrockagentcore_memory.archive.id &&
      aws_lambda_function.app["api"].environment[0].variables.COORDINATION_TABLE == aws_dynamodb_table.coordination.name &&
      aws_lambda_permission.history["POST"].statement_id == "Gateway-history-POST"
    )
    error_message = "History writes must target AgentCore Memory through the authenticated route."
  }

  # Bedrock invocation.
  assert {

    # The profile is overridden at plan time; inspect statements before deferred JSON rendering.
    condition = (
      length(data.aws_iam_policy_document.stream_bedrock.statement) == 2 &&
      alltrue([for statement in data.aws_iam_policy_document.stream_bedrock.statement :
        toset(statement.actions) == toset(["bedrock:InvokeModelWithResponseStream"]) && statement.effect == "Allow"
      ]) &&
      toset(data.aws_iam_policy_document.stream_bedrock.statement[0].resources) == toset([aws_bedrock_inference_profile.chat.arn]) &&
      toset(data.aws_iam_policy_document.stream_bedrock.statement[1].resources) == toset([for region in ["eu-central-1", "eu-north-1", "eu-south-1", "eu-south-2", "eu-west-1", "eu-west-3"] : "arn:aws:bedrock:${region}::foundation-model/amazon.nova-2-lite-v1:0"]) &&
      length(data.aws_iam_policy_document.stream_bedrock.statement[1].condition) == 1 &&
      one(data.aws_iam_policy_document.stream_bedrock.statement[1].condition).test == "StringEquals" &&
      one(data.aws_iam_policy_document.stream_bedrock.statement[1].condition).variable == "bedrock:InferenceProfileArn" &&
      toset(one(data.aws_iam_policy_document.stream_bedrock.statement[1].condition).values) == toset([aws_bedrock_inference_profile.chat.arn]) &&
      jsondecode(aws_appconfig_hosted_configuration_version.chat.content).model_profile == aws_bedrock_inference_profile.chat.arn &&
      !contains(keys(aws_bedrockagentcore_agent_runtime.chat.environment_variables), "BEDROCK_INFERENCE_PROFILE_ARN") &&
      aws_bedrock_inference_profile.chat.model_source[0].copy_from == "arn:aws:bedrock:eu-west-3:000000000000:inference-profile/eu.amazon.nova-2-lite-v1:0"
    )
    error_message = "Only the Strands Runtime may invoke the Amazon Nova 2 Lite profile and its six EU model destinations."
  }

  ###############################
  # AgentCore deployment boundaries
  ###############################

  # Only the Runtime receives model permissions; the API forwards the user credential over HTTPS.
  assert {
    condition = (
      aws_iam_role_policy.stream_bedrock.role == aws_iam_role.chat_runtime.id &&
      aws_lambda_function.app["api"].environment[0].variables.AGENTCORE_RUNTIME_ARN == aws_bedrockagentcore_agent_runtime.chat.agent_runtime_arn &&
      aws_lambda_function.app["api"].environment[0].variables.AGENTCORE_RUNTIME_ENDPOINT == "live" &&
      aws_lambda_function.app["api"].environment[0].variables.AGENTCORE_RUNTIME_HOST == "bedrock-agentcore.eu-west-3.amazonaws.com" &&
      !contains(keys(aws_lambda_function.app["api"].environment[0].variables), "BEDROCK_INFERENCE_PROFILE_ARN")
    )
    error_message = "The API must use the live Runtime endpoint without direct Bedrock generation."
  }

  # Telemetry records have their export stream, alert content goes to an encrypted group the Runtime can write but not read, and labels match the chat model.
  assert {
    condition = (
      aws_cloudwatch_log_group.security_alerts.kms_key_id == aws_kms_key.logs.arn &&
      aws_cloudwatch_log_group.security_alerts.retention_in_days == 365 &&
      alltrue([for key, group in aws_cloudwatch_log_group.chat_runtime : aws_cloudwatch_log_stream.chat_runtime_otel[key].name == "otel-rt-logs" && aws_cloudwatch_log_stream.chat_runtime_otel[key].log_group_name == group.name]) &&
      aws_bedrockagentcore_agent_runtime.chat.environment_variables.SECURITY_ALERT_LOG_GROUP == aws_cloudwatch_log_group.security_alerts.name &&
      aws_bedrockagentcore_agent_runtime.chat.environment_variables.MODEL_NAME == "amazon.nova-2-lite-v1:0" &&
      aws_bedrockagentcore_agent_runtime.chat.environment_variables.MODEL_PRICE_USD_PER_MILLION_TOKENS == "0.484,4.059,0.121" &&
      aws_bedrockagentcore_agent_runtime.chat.environment_variables.DEPLOYMENT_ENVIRONMENT == "dev" &&
      anytrue([for statement in data.aws_iam_policy_document.chat_runtime.statement : toset(statement.actions) == toset(["logs:CreateLogStream", "logs:PutLogEvents"]) && toset(statement.resources) == toset(["${aws_cloudwatch_log_group.security_alerts.arn}:*"])]) &&
      anytrue([for statement in data.aws_iam_policy_document.chat_runtime.statement : contains(statement.actions, "xray:PutTraceSegments")]) &&
      alltrue([for statement in data.aws_iam_policy_document.chat_runtime.statement : !contains(statement.actions, "logs:GetLogEvents") && !contains(statement.actions, "logs:FilterLogEvents")])
    )
    error_message = "Security alert content must stay in the encrypted restricted group, writable but not readable by the Runtime."
  }

  # Image publication consumes only the plan-bound archive and immutable tag.
  assert {
    condition = (
      aws_ecr_repository.chat.image_tag_mutability == "IMMUTABLE" &&
      aws_ecr_repository.chat.image_scanning_configuration[0].scan_on_push &&
      aws_ecr_repository.chat.encryption_configuration[0].encryption_type == "KMS" &&
      aws_ecr_repository.chat.encryption_configuration[0].kms_key == aws_kms_key.chat_images.arn &&
      aws_kms_key.chat_images.enable_key_rotation &&
      terraform_data.chat_image.triggers_replace.image_id == local.chat_image.image_id &&
      terraform_data.chat_image.triggers_replace.archive_sha256 == local.chat_image.archive_sha256 &&
      aws_bedrockagentcore_agent_runtime.chat.agent_runtime_artifact[0].container_configuration[0].container_uri == "${aws_ecr_repository.chat.repository_url}:${replace(local.chat_image.image_id, ":", "-")}" &&
      aws_bedrockagentcore_agent_runtime_endpoint.chat.agent_runtime_version == aws_bedrockagentcore_agent_runtime.chat.agent_runtime_version
    )
    error_message = "Deploy the approved image without rebuilding or using a mutable tag, and pin the endpoint version."
  }

  # Runtime trust is account-scoped and inbound requests require the configured Cognito ID token.
  assert {
    condition = (
      jsondecode(aws_iam_role.chat_runtime.assume_role_policy).Statement[0].Principal.Service == "bedrock-agentcore.amazonaws.com" &&
      jsondecode(aws_iam_role.chat_runtime.assume_role_policy).Statement[0].Condition.StringEquals["aws:SourceAccount"] == "000000000000" &&
      jsondecode(aws_iam_role.chat_runtime.assume_role_policy).Statement[0].Condition.ArnLike["aws:SourceArn"] == "arn:aws:bedrock-agentcore:eu-west-3:000000000000:runtime/agent_guard_dev_chat-*" &&
      one(aws_bedrockagentcore_agent_runtime.chat.authorizer_configuration).custom_jwt_authorizer[0].discovery_url == "https://cognito-idp.eu-west-3.amazonaws.com/eu-west-3_example/.well-known/openid-configuration" &&
      toset(one(aws_bedrockagentcore_agent_runtime.chat.authorizer_configuration).custom_jwt_authorizer[0].allowed_audience) == toset([aws_cognito_user_pool_client.web.id]) &&
      one(aws_bedrockagentcore_agent_runtime.chat.authorizer_configuration).custom_jwt_authorizer[0].allowed_clients == null &&
      one(one(aws_bedrockagentcore_agent_runtime.chat.authorizer_configuration).custom_jwt_authorizer[0].custom_claim).inbound_token_claim_name == "token_use" &&
      one(one(aws_bedrockagentcore_agent_runtime.chat.authorizer_configuration).custom_jwt_authorizer[0].custom_claim).inbound_token_claim_value_type == "STRING" &&
      one(one(aws_bedrockagentcore_agent_runtime.chat.authorizer_configuration).custom_jwt_authorizer[0].custom_claim).authorizing_claim_match_value[0].claim_match_operator == "EQUALS" &&
      one(one(aws_bedrockagentcore_agent_runtime.chat.authorizer_configuration).custom_jwt_authorizer[0].custom_claim).authorizing_claim_match_value[0].claim_match_value[0].match_value_string == "id" &&
      toset(one(aws_bedrockagentcore_agent_runtime.chat.request_header_configuration).request_header_allowlist) == toset(["Authorization"]) &&
      aws_bedrockagentcore_agent_runtime.chat.protocol_configuration[0].server_protocol == "HTTP"
    )
    error_message = "AgentCore must require the trusted Cognito issuer, web-client audience and ID-token use before agent execution, with account-scoped service trust."
  }

  # Gateway revalidates the caller ID token and enforces the policy engine.
  assert {
    condition = (
      aws_bedrockagentcore_gateway.tools.authorizer_type == "CUSTOM_JWT" &&
      one(aws_bedrockagentcore_gateway.tools.authorizer_configuration).custom_jwt_authorizer == one(aws_bedrockagentcore_agent_runtime.chat.authorizer_configuration).custom_jwt_authorizer &&
      one(aws_bedrockagentcore_gateway.tools.policy_engine_configuration).mode == "ENFORCE" &&
      one(aws_bedrockagentcore_gateway.tools.policy_engine_configuration).arn == aws_bedrockagentcore_policy_engine.tools.policy_engine_arn &&
      local.chat_capabilities.resources.tools_url == aws_bedrockagentcore_gateway.tools.gateway_url &&
      toset(keys(aws_cognito_user_group.tools)) == toset(["reader", "evaluator", "elevated"])
    )
    error_message = "The original Cognito credential must be checked by the enforcing Gateway."
  }

  # Gateway is the only application role granted invocation of the signed tool targets.
  assert {
    condition = (
      alltrue([for function in [aws_lambda_function.mock, aws_lambda_function.workbench, aws_lambda_function.gateway_quota] : function.code_signing_config_arn == aws_lambda_code_signing_config.app.arn && function.runtime == "python3.14"]) &&
      toset(data.aws_iam_policy_document.tools_gateway.statement[0].resources) == toset([aws_lambda_function.mock.arn, aws_lambda_function.workbench.arn, aws_lambda_function.gateway_quota.arn]) &&
      toset(data.aws_iam_policy_document.tools_gateway.statement[0].actions) == toset(["lambda:InvokeFunction"]) &&
      alltrue([for statement in data.aws_iam_policy_document.chat_runtime.statement : !contains(statement.actions, "lambda:InvokeFunction")]) &&
      toset([for tool in aws_bedrockagentcore_gateway_target.mock.target_configuration[0].mcp[0].lambda[0].tool_schema[0].inline_payload : tool.name]) == toset(["read_document", "list_demo_catalog", "search_reports", "query_employees", "trace_relationships"]) &&
      aws_bedrockagentcore_gateway_target.workbench.name == "workbench" &&
      aws_lambda_function.workbench.environment[0].variables.TOOL_TARGET_NAME == "workbench" &&
      toset([for tool in aws_bedrockagentcore_gateway_target.workbench.target_configuration[0].mcp[0].lambda[0].tool_schema[0].inline_payload : tool.name]) == toset(["execute_python", "browse_page"])
    )
    error_message = "The Gateway must invoke only the signed tool Lambdas with their specified tools."
  }

  # Give IAM policy changes time to propagate before Gateway creation.
  assert {
    condition     = time_sleep.tools_gateway_iam_propagation.create_duration == "90s"
    error_message = "Gateway creation needs the bounded IAM propagation delay."
  }

  # Gateway role can encrypt using its own key even when KMS receives a direct assumed-role call.
  assert {
    condition = (
      toset(data.aws_iam_policy_document.tools_gateway.statement[3].actions) == toset(["kms:DescribeKey", "kms:Decrypt", "kms:GenerateDataKey"]) &&
      toset(data.aws_iam_policy_document.tools_gateway.statement[3].resources) == toset([aws_kms_key.tools.arn]) &&
      length(data.aws_iam_policy_document.tools_gateway.statement[3].condition) == 0 &&
      jsondecode(aws_iam_role.tools_gateway.assume_role_policy).Statement[0].Principal.Service == "bedrock-agentcore.amazonaws.com" &&
      jsondecode(aws_iam_role.tools_gateway.assume_role_policy).Statement[0].Condition.StringEquals["aws:SourceAccount"] == "000000000000" &&
      jsondecode(aws_iam_role.tools_gateway.assume_role_policy).Statement[0].Condition.ArnLike["aws:SourceArn"] == local.tools_gateway_arn
    )
    error_message = "The dedicated Gateway service role needs direct crypto access to the tools key only, with account- and Gateway-scoped trust."
  }

  # Grant creation is limited to the documented encryption-context constraint and crypto operations.
  assert {
    condition = (
      toset(data.aws_iam_policy_document.tools_gateway.statement[4].actions) == toset(["kms:CreateGrant"]) &&
      toset(data.aws_iam_policy_document.tools_gateway.statement[4].resources) == toset([aws_kms_key.tools.arn]) &&
      length(data.aws_iam_policy_document.tools_gateway.statement[4].condition) == 3 &&
      { for condition in data.aws_iam_policy_document.tools_gateway.statement[4].condition : "${condition.test}:${condition.variable}" => toset(condition.values) } == {
        "StringEquals:kms:GrantConstraintType"          = toset(["EncryptionContextSubset"])
        "ForAllValues:StringEquals:kms:GrantOperations" = toset(["Decrypt", "GenerateDataKey"])
        "Null:kms:GrantOperations"                      = toset(["false"])
      }
    )
    error_message = "Gateway grants must be limited to the tooling key and documented cryptographic operations."
  }

  # The deployed matrix must use the same policy templates evaluated by the Cedar tests.
  assert {
    condition = (
      toset(keys(aws_bedrockagentcore_policy.read_document)) == toset(["reader", "evaluator"]) &&
      alltrue([for profile, document in { reader = "doc-a", evaluator = "doc-b" } :
        one(one(aws_bedrockagentcore_policy.read_document[profile].definition).cedar).statement == templatefile("${path.module}/policies/read_document.cedar.tftpl", {
          target_name = "demo", gateway_arn = aws_bedrockagentcore_gateway.tools.gateway_arn, group_tag = jsonencode(jsonencode([profile])), document_id = document
        })
      ]) &&
      one(one(aws_bedrockagentcore_policy.catalogue.definition).cedar).statement == templatefile("${path.module}/policies/list_demo_catalog.cedar.tftpl", {
        target_name = "demo", gateway_arn = aws_bedrockagentcore_gateway.tools.gateway_arn, group_tag = jsonencode(jsonencode(["evaluator"]))
      }) &&
      toset(keys(aws_bedrockagentcore_policy.execute_python)) == toset(["reader", "evaluator"]) &&
      alltrue([for profile in ["reader", "evaluator"] :
        one(one(aws_bedrockagentcore_policy.execute_python[profile].definition).cedar).statement == templatefile("${path.module}/policies/execute_python.cedar.tftpl", {
          target_name = "workbench", gateway_arn = aws_bedrockagentcore_gateway.tools.gateway_arn, group_tag = jsonencode(jsonencode([profile]))
        })
      ]) &&
      one(one(aws_bedrockagentcore_policy.browse_page.definition).cedar).statement == templatefile("${path.module}/policies/browse_page.cedar.tftpl", {
        target_name = "workbench", gateway_arn = aws_bedrockagentcore_gateway.tools.gateway_arn, group_tag = jsonencode(jsonencode(["evaluator"]))
      })
    )
    error_message = "Cedar permissions must implement the specified reader/evaluator matrix."
  }

  # Elevated users receive the existing tool permits with document and browsing restrictions intact.
  assert {
    condition = (
      toset(keys(aws_bedrockagentcore_policy.elevated_document)) == toset(["doc-a", "doc-b"]) &&
      alltrue([for document, policy in aws_bedrockagentcore_policy.elevated_document :
        one(one(policy.definition).cedar).statement == templatefile("${path.module}/policies/read_document.cedar.tftpl", {
          target_name = "demo", gateway_arn = aws_bedrockagentcore_gateway.tools.gateway_arn, group_tag = jsonencode(jsonencode(["elevated"])), document_id = document
        })
      ]) &&
      toset(keys(aws_bedrockagentcore_policy.elevated_tool)) == toset(["list_demo_catalog", "execute_python", "search_reports", "query_employees", "trace_relationships"]) &&
      alltrue([for tool, policy in aws_bedrockagentcore_policy.elevated_tool :
        one(one(policy.definition).cedar).statement == templatefile("${path.module}/policies/investigation_tool.cedar.tftpl", {
          target_name = tool == "execute_python" ? "workbench" : "demo", gateway_arn = aws_bedrockagentcore_gateway.tools.gateway_arn, group_tag = jsonencode(jsonencode(["elevated"])), tool_name = tool
        })
      ]) &&
      one(one(aws_bedrockagentcore_policy.elevated_browse.definition).cedar).statement == templatefile("${path.module}/policies/browse_page.cedar.tftpl", {
        target_name = "workbench", gateway_arn = aws_bedrockagentcore_gateway.tools.gateway_arn, group_tag = jsonencode(jsonencode(["elevated"]))
      })
    )
    error_message = "Elevated access must retain exact groups, known document IDs, HTTPS and fixed targets."
  }

  # Investigation tools use one shared template with exactly one permit per allowed profile.
  assert {
    condition = (
      toset(keys(aws_bedrockagentcore_policy.investigation)) == toset(["reader_search_reports", "evaluator_search_reports", "reader_trace_relationships", "evaluator_trace_relationships", "evaluator_query_employees"]) &&
      alltrue([for key, permit in local.investigation_permissions :
        one(one(aws_bedrockagentcore_policy.investigation[key].definition).cedar).statement == templatefile("${path.module}/policies/investigation_tool.cedar.tftpl", {
          target_name = "demo", gateway_arn = aws_bedrockagentcore_gateway.tools.gateway_arn, group_tag = jsonencode(jsonencode([permit.profile])), tool_name = permit.tool
        })
      ])
    )
    error_message = "Investigation tools must be governed by the reader/evaluator Cedar permits."
  }

  # The Knowledge Base embeds with Titan v2 into the S3 Vectors index and ingests whole reports.
  assert {
    condition = (
      aws_bedrockagent_knowledge_base.reports.storage_configuration[0].type == "S3_VECTORS" &&
      aws_bedrockagent_knowledge_base.reports.storage_configuration[0].s3_vectors_configuration[0].index_arn == aws_s3vectors_index.reports.index_arn &&
      aws_bedrockagent_knowledge_base.reports.knowledge_base_configuration[0].vector_knowledge_base_configuration[0].embedding_model_arn == "arn:aws:bedrock:eu-west-3::foundation-model/amazon.titan-embed-text-v2:0" &&
      aws_s3vectors_index.reports.dimension == 1024 &&
      aws_s3vectors_index.reports.distance_metric == "cosine" &&
      toset(aws_bedrockagent_data_source.reports.data_source_configuration[0].s3_configuration[0].inclusion_prefixes) == toset(["reports/"]) &&
      aws_bedrockagent_data_source.reports.vector_ingestion_configuration[0].chunking_configuration[0].chunking_strategy == "NONE" &&
      jsondecode(aws_iam_role.knowledge_base.assume_role_policy).Statement[0].Principal.Service == "bedrock.amazonaws.com"
    )
    error_message = "The managed Knowledge Base must index the report bucket into S3 Vectors with Titan v2."
  }

  # Aurora Serverless v2 is encrypted, private, Data API only and scales to zero.
  assert {
    condition = (
      aws_rds_cluster.investigation.engine == "aurora-postgresql" &&
      aws_rds_cluster.investigation.enable_http_endpoint &&
      aws_rds_cluster.investigation.storage_encrypted &&
      aws_rds_cluster.investigation.manage_master_user_password &&
      aws_rds_cluster.investigation.serverlessv2_scaling_configuration[0].min_capacity == 0 &&
      aws_rds_cluster.investigation.serverlessv2_scaling_configuration[0].max_capacity == 1 &&
      aws_rds_cluster_instance.investigation.instance_class == "db.serverless" &&
      !aws_rds_cluster_instance.investigation.publicly_accessible &&
      aws_rds_cluster.investigation.deletion_protection == false
    )
    error_message = "The investigation database must be a private, encrypted Aurora Serverless v2 cluster reached through the Data API."
  }

  # The tool target reads only as the reader secret; only the loader holds the administrator secret.
  assert {
    condition = (
      toset(flatten([for statement in data.aws_iam_policy_document.investigation_reader.statement : statement.actions])) == toset(["bedrock:Retrieve", "rds-data:ExecuteStatement", "secretsmanager:GetSecretValue", "kms:Decrypt"]) &&
      data.aws_iam_policy_document.investigation_reader.statement[2].resources == toset([aws_secretsmanager_secret.investigation_reader.arn]) &&
      data.aws_iam_policy_document.investigation_loader.statement[3].resources == toset([aws_rds_cluster.investigation.master_user_secret[0].secret_arn]) &&
      aws_lambda_function.mock.environment[0].variables.DATABASE_SECRET_ARN == aws_secretsmanager_secret.investigation_reader.arn &&
      !contains(keys(aws_lambda_function.mock.environment[0].variables), "ADMIN_SECRET_ARN") &&
      aws_lambda_function.investigation_loader.handler == "loader.lambda_handler" &&
      aws_lambda_function.investigation_loader.code_signing_config_arn == aws_lambda_code_signing_config.app.arn &&
      aws_lambda_function.investigation_loader.reserved_concurrent_executions == 1
    )
    error_message = "Database access must separate the read-only tool target from the administrative loader."
  }

  # Runtime safety uses a published policy, and both endpoint log groups are encrypted.
  assert {
    condition = (
      local.chat_capabilities.resources.guardrail_id == aws_bedrock_guardrail.chat.guardrail_id &&
      local.chat_capabilities.resources.guardrail_version == aws_bedrock_guardrail_version.chat.version &&
      toset(data.aws_iam_policy_document.chat_runtime.statement[2].actions) == toset(["bedrock:ApplyGuardrail"]) &&
      toset(data.aws_iam_policy_document.chat_runtime.statement[2].resources) == toset([aws_bedrock_guardrail.chat.guardrail_arn]) &&
      toset(data.aws_iam_policy_document.chat_runtime.statement[3].actions) == toset(["kms:Decrypt"]) &&
      toset(data.aws_iam_policy_document.chat_runtime.statement[3].resources) == toset([aws_kms_key.chat_images.arn]) &&
      length(aws_bedrock_guardrail.chat.content_policy_config[0].filters_config) == 6 &&
      toset(keys(aws_cloudwatch_log_group.chat_runtime)) == toset(["DEFAULT", "live"]) &&
      alltrue([for group in aws_cloudwatch_log_group.chat_runtime : group.kms_key_id == aws_kms_key.logs.arn && group.retention_in_days == 365])
    )
    error_message = "Require published content safety checks and pre-created encrypted Runtime logs."
  }

  # Allow a 90-second Runtime answer; stream keepalives keep CloudFront's 60-second idle timeout from firing.
  assert {
    condition = (
      aws_lambda_function.app["api"].timeout == 110 &&
      one([for origin in aws_cloudfront_distribution.web.origin : origin.custom_origin_config[0].origin_read_timeout if origin.origin_id == "api"]) == 60 &&
      jsondecode(file("${path.module}/openapi/openapi.json.tftpl")).paths["/api/v1/chat/messages/stream"].post["x-amazon-apigateway-integration"].timeoutInMillis == 120000
    )
    error_message = "Lambda and API Gateway must outlast the Runtime adapter's 100-second wait."
  }

  # Let the employee database resume before its signed tool target is terminated.
  assert {
    condition     = aws_lambda_function.mock.timeout == 60 && aws_lambda_function.mock.timeout < aws_lambda_function.app["api"].timeout
    error_message = "The database target must allow a cold resume within the overall API deadline."
  }

  # Lambda encryption and signing.
  assert {
    condition     = alltrue([for fn in aws_lambda_function.app : fn.kms_key_arn == aws_kms_key.logs.arn && fn.code_signing_config_arn == aws_lambda_code_signing_config.app.arn]) && aws_lambda_code_signing_config.app.policies[0].untrusted_artifact_on_deployment == "Enforce"
    error_message = "All application Lambdas must use the customer-managed key and enforce signed packages."
  }

  ###############################
  # API observability
  ###############################

  # API tracing.
  assert {
    condition     = aws_api_gateway_stage.api.xray_tracing_enabled && !aws_api_gateway_method_settings.api.settings[0].data_trace_enabled
    error_message = "Keep tracing enabled and request body logging disabled."
  }

  # API logging permissions.
  assert {
    condition = (
      toset(jsondecode(aws_iam_role_policy.gateway_logs.policy).Statement[0].Action) == toset([
        "logs:CreateLogGroup", "logs:CreateLogStream", "logs:DescribeLogStreams",
        "logs:PutLogEvents", "logs:GetLogEvents", "logs:FilterLogEvents"
      ]) &&
      jsondecode(aws_iam_role_policy.gateway_logs.policy).Statement[0].Effect == "Allow" &&
      toset(jsondecode(aws_iam_role_policy.gateway_logs.policy).Statement[0].Resource) == toset([
        "arn:aws:logs:eu-west-3:000000000000:log-group:/aws/apigateway/agent-guard-*",
        "arn:aws:logs:eu-west-3:000000000000:log-group:/aws/apigateway/welcome",
        "arn:aws:logs:eu-west-3:000000000000:log-group:/aws/apigateway/welcome:*"
      ]) &&
      flatten([jsondecode(aws_iam_role_policy.gateway_logs.policy).Statement[1].Action]) == ["logs:DescribeLogGroups"] &&
      jsondecode(aws_iam_role_policy.gateway_logs.policy).Statement[1].Resource == "*"
    )
    error_message = "Allow API Gateway's welcome setup group and app log groups, including bare group ARNs used by CreateLogGroup."
  }

  ###############################
  # Frontend delivery and edge protection
  ###############################

  # Primary frontend privacy.
  assert {
    condition     = aws_s3_bucket_public_access_block.web.block_public_acls && aws_s3_bucket_public_access_block.web.block_public_policy && aws_s3_bucket_public_access_block.web.ignore_public_acls && aws_s3_bucket_public_access_block.web.restrict_public_buckets
    error_message = "The frontend origin must remain private."
  }

  # Backup frontend privacy.
  assert {
    condition     = aws_s3_bucket_public_access_block.web_failover.block_public_acls && aws_s3_bucket_public_access_block.web_failover.block_public_policy && aws_s3_bucket_public_access_block.web_failover.ignore_public_acls && aws_s3_bucket_public_access_block.web_failover.restrict_public_buckets && aws_cloudfront_distribution.web.default_cache_behavior[0].target_origin_id == "web" && length(aws_cloudfront_distribution.web.origin_group) == 0
    error_message = "The backup bucket must stay private and the distribution must use the primary origin."
  }

  # Response headers.
  assert {
    condition     = aws_cloudfront_distribution.web.default_cache_behavior[0].response_headers_policy_id == "67f7725c-6f97-4210-82d7-5512b31e9d03" && aws_cloudfront_distribution.web.ordered_cache_behavior[0].response_headers_policy_id == "67f7725c-6f97-4210-82d7-5512b31e9d03"
    error_message = "Both behaviors must use the AWS-managed security headers policy."
  }

  # Legacy header policy retention.
  assert {
    condition     = aws_cloudfront_response_headers_policy.web.name == "agent-guard-dev" && aws_cloudfront_distribution.web.default_cache_behavior[0].response_headers_policy_id != aws_cloudfront_response_headers_policy.web.id && aws_cloudfront_distribution.web.ordered_cache_behavior[0].response_headers_policy_id != aws_cloudfront_response_headers_policy.web.id
    error_message = "Keep the old headers policy managed while both behaviors switch away from it."
  }

  # API caching.
  assert {
    condition     = aws_cloudfront_distribution.web.ordered_cache_behavior[0].path_pattern == "/api/*" && aws_cloudfront_distribution.web.ordered_cache_behavior[0].cache_policy_id == "4135ea2d-6df8-44a3-9df3-4b5a84be39ad" && !aws_cloudfront_distribution.web.ordered_cache_behavior[0].compress
    error_message = "API responses must bypass caching and compression."
  }

  # Require both rotation slots at the regional API and emit only the active one at the edge.
  assert {
    condition = (
      aws_wafv2_web_acl_association.api.resource_arn == aws_api_gateway_stage.api.arn &&
      aws_wafv2_web_acl_association.api.web_acl_arn == aws_wafv2_web_acl.api.arn &&
      aws_wafv2_web_acl.api.scope == "REGIONAL" &&
      length(one(aws_wafv2_web_acl.api.default_action).block) == 1 &&
      one([for rule in aws_wafv2_web_acl.api.rule : rule if rule.name == "known-bad-inputs"]).priority < one([for rule in aws_wafv2_web_acl.api.rule : rule if rule.name == "origin-header"]).priority &&
      one(one(one([for rule in aws_wafv2_web_acl.api.rule : rule if rule.name == "known-bad-inputs"]).statement).managed_rule_group_statement).name == "AWSManagedRulesKnownBadInputsRuleSet" &&
      one([for rule in aws_wafv2_web_acl.api.rule : rule if rule.name == "anonymous-ip"]).priority < one([for rule in aws_wafv2_web_acl.api.rule : rule if rule.name == "origin-header"]).priority &&
      one(one(one([for rule in aws_wafv2_web_acl.api.rule : rule if rule.name == "anonymous-ip"]).statement).managed_rule_group_statement).name == "AWSManagedRulesAnonymousIpList" &&
      one(one([for origin in aws_cloudfront_distribution.web.origin : origin if origin.origin_id == "api"]).custom_header).name == "X-Origin-Verify" &&
      one(one([for origin in aws_cloudfront_distribution.web.origin : origin if origin.origin_id == "api"]).custom_header).value == random_password.api_origin[var.api_origin_active_slot].result &&
      toset([for statement in one(one([for rule in aws_wafv2_web_acl.api.rule : rule if rule.name == "origin-header"]).statement).or_statement[0].statement : one(statement.byte_match_statement).search_string]) == toset([for slot in random_password.api_origin : slot.result])
    )
    error_message = "The API must accept both header slots and CloudFront must use the active slot."
  }

  # Count cloud-hosting classification without overriding anonymous-proxy blocking.
  assert {
    condition = (
      length(one([for rule in aws_wafv2_web_acl.api.rule : rule if rule.name == "anonymous-ip"]).override_action[0].none) == 1 &&
      length(one(one(one([for rule in aws_wafv2_web_acl.api.rule : rule if rule.name == "anonymous-ip"]).statement).managed_rule_group_statement).rule_action_override) == 1 &&
      one(one(one(one([for rule in aws_wafv2_web_acl.api.rule : rule if rule.name == "anonymous-ip"]).statement).managed_rule_group_statement).rule_action_override).name == "HostingProviderIPList" &&
      length(one(one(one(one(one([for rule in aws_wafv2_web_acl.api.rule : rule if rule.name == "anonymous-ip"]).statement).managed_rule_group_statement).rule_action_override).action_to_use).count) == 1
    )
    error_message = "Count hosting-provider matches so legitimate cloud clients can reach the origin guard, while retaining all other managed-rule blocking."
  }

  # Exclude origin secrets from request logs and WAF samples.
  assert {
    condition = (
      !aws_api_gateway_method_settings.api.settings[0].data_trace_enabled &&
      aws_api_gateway_method_settings.api.settings[0].logging_level == "OFF" &&
      one(one(aws_wafv2_web_acl.api.data_protection_config).data_protection).action == "SUBSTITUTION" &&
      one(one(one(aws_wafv2_web_acl.api.data_protection_config).data_protection).field).field_type == "SINGLE_HEADER" &&
      toset(one(one(one(aws_wafv2_web_acl.api.data_protection_config).data_protection).field).field_keys) == toset(["x-origin-verify"]) &&
      alltrue([for rule in aws_wafv2_web_acl.api.rule : !one(rule.visibility_config).sampled_requests_enabled]) &&
      !one(aws_wafv2_web_acl.api.visibility_config).sampled_requests_enabled &&
      toset(keys(jsondecode(one(aws_api_gateway_stage.api.access_log_settings).format))) == toset(["requestId", "status", "responseLatency", "integrationLatency", "xrayTraceId"])
    )
    error_message = "API and WAF telemetry must exclude request headers and sampled requests."
  }

  # CloudFront WAF subscription.
  assert {
    condition = (
      aws_cloudfront_distribution.web.web_acl_id == aws_wafv2_web_acl.web.arn &&
      aws_cloudfront_distribution.web.price_class == "PriceClass_All" &&
      aws_wafv2_web_acl.web.region == "us-east-1" &&
      aws_wafv2_web_acl.web.scope == "CLOUDFRONT" &&
      length(aws_wafv2_web_acl.web.rule) == 3 &&
      aws_pricingplanmanager_subscription.web.plan_tier == "FREE" &&
      aws_pricingplanmanager_subscription.web.plan_family == "CloudFront" &&
      toset(aws_pricingplanmanager_subscription.web.resource_arns) == toset([aws_cloudfront_distribution.web.arn, aws_wafv2_web_acl.web.arn])
    )
    error_message = "Dev must associate its CloudFront WAF with a Free subscription."
  }

  # WAF rule configuration.
  assert {
    condition = (
      one([for r in aws_wafv2_web_acl.web.rule : r.statement[0].rate_based_statement[0].limit if r.name == "rate-limit"]) == 2000 &&
      toset([for r in aws_wafv2_web_acl.web.rule : r.statement[0].managed_rule_group_statement[0].name if r.name != "rate-limit"]) == toset(["AWSManagedRulesCommonRuleSet", "AWSManagedRulesKnownBadInputsRuleSet"])
    )
    error_message = "Dev must use the intended rate limit and managed rule groups."
  }
}

###############################
# Production ownership and edge protection
###############################

# Verify production shares account logging ownership and preserves edge protection.
run "prod_account_ownership" {
  command   = plan
  providers = { aws = aws.mocked, aws.grafana = aws.mocked, aws.policy = aws.policy, awscc = awscc, random = random }
  variables {
    environment = "prod"
  }

  # Evaluation storage, credentials access and workflow execution remain playground-only.
  assert {
    condition     = length(aws_sfn_state_machine.evaluation) == 0 && length(aws_lambda_function.evaluation) == 0 && length(aws_s3_bucket.evaluation) == 0 && length(aws_dynamodb_table.evaluation) == 0 && !contains(keys(local.functions), "evaluation")
    error_message = "Production must not provision the synthetic campaign runner."
  }

  # Synthetic test identities must remain exclusive to playground.
  assert {
    condition     = length(aws_cognito_user.e2e) == 0 && length(aws_ssm_parameter.e2e) == 0
    error_message = "Production must not provision E2E test accounts."
  }

  # Canaries, their accounts and the firewall exemption must remain exclusive to playground.
  assert {
    condition = (
      length(aws_cognito_user.canary) == 0 && length(aws_ssm_parameter.canary) == 0 &&
      length(aws_synthetics_canary.this) == 0 && length(aws_wafv2_ip_set.canary) == 0 &&
      length(aws_nat_gateway.canary) == 0 &&
      length([for statement in one([for rule in aws_wafv2_web_acl.web.rule : rule if rule.name == "rate-limit"]).statement : statement if length(statement.rate_based_statement[0].scope_down_statement) > 0]) == 0
    )
    error_message = "Production must not provision canaries or exempt any address from the rate limit."
  }

  # Shared account ownership.
  assert {
    condition     = length(aws_api_gateway_account.logs) == 0
    error_message = "Only dev may own the shared API Gateway account logging setting."
  }

  # Production edge protection.
  assert {
    condition     = aws_cloudfront_distribution.web.web_acl_id == aws_wafv2_web_acl.web.arn && aws_pricingplanmanager_subscription.web.plan_tier == "FREE" && length(aws_wafv2_web_acl.web.rule) == 3
    error_message = "Production must use the same WAF and Free plan configuration as dev."
  }
}

###############################
# Playground isolation
###############################

# Verify playground uses separate resource names without taking shared account ownership.
run "playground_isolation" {
  command   = plan
  providers = { aws = aws.mocked, aws.grafana = aws.mocked, aws.policy = aws.policy, awscc = awscc, random = random }
  variables {
    environment = "playground"
  }

  # Give the canary bucket a stable identity for policy assertions.
  override_resource {
    target          = aws_s3_bucket.canary[0]
    override_during = plan
    values = {
      bucket = "agent-guard-playground-canary-abc"
      arn    = "arn:aws:s3:::agent-guard-playground-canary-abc"
    }
  }

  # Resolve the signing configuration before comparing the worker's required publisher.
  override_resource {
    target          = aws_lambda_code_signing_config.app
    override_during = plan
    values          = { arn = "arn:aws:lambda:eu-west-3:000000000000:code-signing-config:csc-00000000000000000" }
  }

  # Resolve the reader credential ARN before checking the exact worker scope.
  override_resource {
    target          = aws_ssm_parameter.e2e["reader-4"]
    override_during = plan
    values          = { arn = "arn:aws:ssm:eu-west-3:000000000000:parameter/agent-guard-playground/e2e/reader-4" }
  }

  # Resolve the evaluator credential independently so an overbroad scope cannot pass.
  override_resource {
    target          = aws_ssm_parameter.e2e["evaluator-4"]
    override_during = plan
    values          = { arn = "arn:aws:ssm:eu-west-3:000000000000:parameter/agent-guard-playground/e2e/evaluator-4" }
  }

  # Run only signed, sequential manual tasks and keep payloads out of execution logging.
  assert {
    condition = (
      aws_sfn_state_machine.evaluation[0].type == "STANDARD" &&
      one(aws_sfn_state_machine.evaluation[0].logging_configuration).include_execution_data == false &&
      one(aws_sfn_state_machine.evaluation[0].encryption_configuration).type == "CUSTOMER_MANAGED_KMS_KEY" &&
      one(aws_sfn_state_machine.evaluation[0].tracing_configuration).enabled &&
      aws_lambda_function.evaluation[0].reserved_concurrent_executions == 1 &&
      aws_lambda_function.evaluation[0].code_signing_config_arn == aws_lambda_code_signing_config.app.arn &&
      aws_lambda_function.evaluation[0].environment[0].variables["JUDGE_REGION"] == "eu-west-3"
    )
    error_message = "Campaigns need encrypted Standard execution, metadata-only logs and a signed sequential worker in Paris."
  }

  # Encrypt and expire private captures while preserving the durable atomic budget ledger.
  assert {
    condition = (
      aws_s3_bucket_public_access_block.evaluation[0].block_public_policy &&
      one(one(aws_s3_bucket_server_side_encryption_configuration.evaluation[0].rule).apply_server_side_encryption_by_default).sse_algorithm == "aws:kms" &&
      one(one(aws_s3_bucket_lifecycle_configuration.evaluation[0].rule).expiration).days == 30 &&
      one(aws_dynamodb_table.evaluation[0].server_side_encryption).enabled &&
      one(aws_dynamodb_table.evaluation[0].point_in_time_recovery).enabled
    )
    error_message = "Captures require private expiring KMS storage and a recoverable encrypted ledger."
  }

  # The worker may read exactly the fourth CI account pair and cannot deploy or bypass Cognito.
  assert {
    condition = (
      one([for statement in data.aws_iam_policy_document.evaluation_worker[0].statement : statement.resources if contains(statement.actions, "ssm:GetParameter")]) == toset([aws_ssm_parameter.e2e["reader-4"].arn, aws_ssm_parameter.e2e["evaluator-4"].arn]) &&
      alltrue([for statement in data.aws_iam_policy_document.evaluation_worker[0].statement : !contains(statement.actions, "bedrock-agentcore:InvokeAgentRuntime") && !contains(statement.actions, "appconfig:StartDeployment")]) &&
      alltrue([for statement in data.aws_iam_policy_document.evaluation_workflow[0].statement : !contains(statement.actions, "ssm:GetParameter") && !contains(statement.actions, "s3:GetObject")])
    )
    error_message = "Campaign roles must separate orchestration from test credentials and preserve JWT-only application access."
  }

  # Evaluate authorizes the regional account ARN even though GetEvaluator returns a global built-in ARN.
  assert {
    condition     = one([for statement in data.aws_iam_policy_document.evaluation_worker[0].statement : statement.resources if contains(statement.actions, "bedrock-agentcore:Evaluate")]) == toset(["arn:aws:bedrock-agentcore:eu-west-3:000000000000:evaluator/Builtin.Helpfulness"])
    error_message = "The worker must evaluate only Helpfulness through the regional account resource checked by the data plane."
  }

  # Keep resource names and stage separate from existing environments.
  assert {
    condition     = local.name == "agent-guard-playground" && aws_api_gateway_stage.api.stage_name == "playground" && length(aws_s3_bucket.lambda_packages.bucket_prefix) <= 37
    error_message = "Playground must have its own resource prefix and API stage."
  }

  # Provide only dedicated test identities with encrypted generated credentials.
  assert {
    condition = toset(keys(aws_cognito_user.e2e)) == toset(["reader", "evaluator", "reader-2", "evaluator-2", "reader-3", "evaluator-3", "reader-4", "evaluator-4"]) && alltrue([
      for profile, user in aws_cognito_user.e2e : user.message_action == "SUPPRESS" &&
      user.username == "e2e-${profile}@example.invalid" &&
      aws_cognito_user_in_group.e2e[profile].group_name == (profile == "evaluator-4" ? "elevated" : split("-", profile)[0]) &&
      aws_ssm_parameter.e2e[profile].type == "SecureString" &&
      random_password.e2e[profile].length == 32
    ])
    error_message = "Playground needs four isolated account pairs with elevated access for the existing shard-four analysis account with encrypted generated credentials."
  }

  # Preserve the existing account-level logging owner.
  assert {
    condition     = length(aws_api_gateway_account.logs) == 0
    error_message = "Playground must not change the shared API Gateway logging configuration."
  }

  # Provide 100 canary accounts that alternate roles, with generated encrypted credentials.
  assert {
    condition = (
      length(aws_cognito_user.canary) == 100 &&
      length([for name, user in aws_cognito_user.canary : name if startswith(name, "reader-")]) == 50 &&
      startswith(one([for name in keys(aws_cognito_user.canary) : name if endswith(name, "-001")]), "reader-") &&
      startswith(one([for name in keys(aws_cognito_user.canary) : name if endswith(name, "-002")]), "evaluator-") &&
      alltrue([
        for name, user in aws_cognito_user.canary : user.message_action == "SUPPRESS" &&
        user.username == "canary-${name}@example.invalid" &&
        aws_cognito_user_in_group.canary[name].group_name == split("-", name)[0] &&
        aws_ssm_parameter.canary[name].type == "SecureString" &&
        aws_ssm_parameter.canary[name].name == "/agent-guard-playground/canary/${name}" &&
        random_password.canary[name].length == 32
      ])
    )
    error_message = "Playground needs 100 canary accounts with generated, encrypted credentials."
  }

  # Run canaries only on request, with no schedule.
  assert {
    condition     = alltrue([for canary in aws_synthetics_canary.this : one(canary.schedule).expression == "rate(0 minute)" && canary.start_canary == false && canary.handler == "index.handler"])
    error_message = "Canaries must be unscheduled and started only on request."
  }

  # Size the canaries for 2 and 100 concurrent users within the 14-minute limit, ramping the load start.
  assert {
    condition = (
      toset(keys(aws_synthetics_canary.this)) == toset(["flows", "load"]) &&
      local.canaries["flows"].users == 2 &&
      local.canaries["load"].users == 100 &&
      local.canaries["load"].timeout == 840 &&
      local.canaries["load"].max_prompts >= 100 * 7 &&
      one(aws_synthetics_canary.this["flows"].run_config).environment_variables.RAMP_SECONDS == "0" &&
      one(aws_synthetics_canary.this["load"].run_config).environment_variables.RAMP_SECONDS == "120"
    )
    error_message = "Canaries must be sized for 2 and 100 users, and the load must start over two minutes."
  }

  # Attach both canaries to the two private canary subnets.
  assert {
    condition     = length(aws_subnet.canary) == 2 && alltrue([for canary in aws_synthetics_canary.this : length(canary.vpc_config) == 1])
    error_message = "Canaries must run inside the canary VPC."
  }

  # Exempt only the NAT address from the rate limit while keeping three rules and both managed groups.
  assert {
    condition = (
      aws_wafv2_ip_set.canary[0].addresses == toset(["203.0.113.10/32"]) &&
      aws_wafv2_ip_set.canary[0].scope == "CLOUDFRONT" &&
      length(aws_wafv2_web_acl.web.rule) == 3 &&
      length(one([for rule in aws_wafv2_web_acl.web.rule : rule if rule.name == "rate-limit"]).statement[0].rate_based_statement[0].scope_down_statement) == 1 &&
      one([for rule in aws_wafv2_web_acl.web.rule : rule if rule.name == "common-rules"]).priority > one([for rule in aws_wafv2_web_acl.web.rule : rule if rule.name == "rate-limit"]).priority
    )
    error_message = "The canary address may skip only the rate-limit rule."
  }

  # Give canary interfaces no public address.
  assert {
    condition     = alltrue([for subnet in aws_subnet.canary : !subnet.map_public_ip_on_launch])
    error_message = "Canary interfaces must have no public address."
  }

  # Route canary traffic only through the NAT gateway.
  assert {
    condition     = toset([for route in aws_route_table.canary[0].route : route.cidr_block]) == toset(["0.0.0.0/0"]) && alltrue([for route in aws_route_table.canary[0].route : route.gateway_id == null])
    error_message = "Canary traffic must leave only through the NAT gateway."
  }

  # Allow the canary only HTTPS out and nothing in, and record its flows.
  assert {
    condition     = length(aws_security_group.canary[0].egress) == 1 && one(aws_security_group.canary[0].egress).from_port == 443
    error_message = "The canary may only send HTTPS."
  }

  # Record every canary connection.
  assert {
    condition     = aws_flow_log.canary[0].traffic_type == "ALL"
    error_message = "Canary flows must be recorded."
  }

  # Let the canary read only its credential path and decrypt them only through SSM.
  assert {
    condition = (
      toset(data.aws_iam_policy_document.canary[0].statement[3].actions) == toset(["ssm:GetParametersByPath"]) &&
      alltrue([for resource in data.aws_iam_policy_document.canary[0].statement[3].resources : strcontains(resource, "parameter/agent-guard-playground/canary")]) &&
      toset(data.aws_iam_policy_document.canary[0].statement[4].actions) == toset(["kms:Decrypt"]) &&
      contains(one(data.aws_iam_policy_document.canary[0].statement[4].condition).values, "ssm.eu-west-3.amazonaws.com") &&
      !contains(flatten([for statement in data.aws_iam_policy_document.canary[0].statement : statement.actions]), "ssm:GetParameter")
    )
    error_message = "The canary role must read only its credentials."
  }

  # Let the canary publish only the Synthetics metrics namespace.
  assert {
    condition = (
      toset(data.aws_iam_policy_document.canary[0].statement[5].actions) == toset(["cloudwatch:PutMetricData"]) &&
      one(data.aws_iam_policy_document.canary[0].statement[5].condition).variable == "cloudwatch:namespace" &&
      toset(one(data.aws_iam_policy_document.canary[0].statement[5].condition).values) == toset(["CloudWatchSynthetics"])
    )
    error_message = "The canary may publish metrics only to the CloudWatchSynthetics namespace."
  }

  # Let the canary write only its own results, in a private bucket.
  assert {
    condition = (
      data.aws_iam_policy_document.canary[0].statement[0].actions == toset(["s3:PutObject"]) &&
      data.aws_iam_policy_document.canary[0].statement[0].resources == toset(["arn:aws:s3:::agent-guard-playground-canary-abc/results/*"]) &&
      aws_s3_bucket_public_access_block.canary[0].block_public_policy
    )
    error_message = "The canary role must write only its results."
  }

  # Give the API room for 100 concurrent canary users and the tool target room for their tool calls.
  assert {
    condition     = aws_lambda_function.app["api"].reserved_concurrent_executions == 150 && aws_lambda_function.mock.reserved_concurrent_executions == 25
    error_message = "Playground must reserve 150 API and 25 tool-target executions for the 100-user canary."
  }

  # Shorten playground rollout and bake while leaving time for the 60-second alarm to roll back.
  assert {
    condition = (
      aws_appconfig_deployment_strategy.chat.deployment_duration_in_minutes == 2 &&
      aws_appconfig_deployment_strategy.chat.final_bake_time_in_minutes == 3
    )
    error_message = "Playground AppConfig rollout must take two minutes with a three-minute bake."
  }
}

###############################
# Monitoring workspace
###############################

# Verify the workspace is read-only, administrator-gated and publishes a dashboard that links alerts to their content.
run "grafana_monitoring" {
  command   = plan
  providers = { aws = aws.mocked, aws.grafana = aws.mocked, aws.policy = aws.policy, awscc = awscc, random = random }
  variables {
    environment           = "dev"
    grafana_admin_user_id = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
  }
  override_resource {
    target          = aws_cloudwatch_log_group.chat_runtime["DEFAULT"]
    override_during = plan
    values          = { arn = "arn:aws:logs:eu-west-3:000000000000:log-group:/aws/bedrock-agentcore/runtimes/chat-DEFAULT" }
  }
  override_resource {
    target          = aws_cloudwatch_log_group.chat_runtime["live"]
    override_during = plan
    values          = { arn = "arn:aws:logs:eu-west-3:000000000000:log-group:/aws/bedrock-agentcore/runtimes/chat-live" }
  }

  # Sign in only through IAM Identity Center and give the supplied user the administrator role.
  assert {
    condition = (
      toset(aws_grafana_workspace.monitoring[0].authentication_providers) == toset(["AWS_SSO"]) &&
      aws_grafana_workspace.monitoring[0].account_access_type == "CURRENT_ACCOUNT" &&
      aws_grafana_workspace.monitoring[0].permission_type == "CUSTOMER_MANAGED" &&
      aws_grafana_role_association.admin[0].role == "ADMIN" &&
      toset(aws_grafana_role_association.admin[0].user_ids) == toset(["aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"])
    )
    error_message = "Grafana must authenticate through IAM Identity Center with the named administrator."
  }

  # Grafana may only read telemetry, and may assume the role only from this account's workspaces.
  assert {
    condition = (
      alltrue([for statement in data.aws_iam_policy_document.grafana_read.statement : statement.effect == "Allow" && alltrue([for action in statement.actions : can(regex("^(logs:(Start|Stop|Get|Filter|Describe)|cloudwatch:(Get|List|Describe)|xray:(Get|BatchGet))", action))])]) &&
      one([for statement in data.aws_iam_policy_document.grafana_read.statement : statement if statement.sid == "QueryRuntimeAndAlertLogs"]).resources == toset([
        "arn:aws:logs:eu-west-3:000000000000:log-group:/aws/bedrock-agentcore/runtimes/agent_guard_dev_chat-*",
        "arn:aws:logs:eu-west-3:000000000000:log-group:/aws/bedrock-agentcore/runtimes/agent_guard_dev_chat-*:*",
        "arn:aws:logs:eu-west-3:000000000000:log-group:/agent-guard/agent-guard-dev/security-alerts",
        "arn:aws:logs:eu-west-3:000000000000:log-group:/agent-guard/agent-guard-dev/security-alerts:*",
        "arn:aws:logs:eu-west-3:000000000000:log-group:aws/spans",
        "arn:aws:logs:eu-west-3:000000000000:log-group:aws/spans:*",
      ]) &&
      length([for statement in data.aws_iam_policy_document.grafana_trust.statement : statement if length(statement.condition) == 2]) == 1 &&
      one(data.aws_iam_policy_document.grafana_trust.statement[0].principals).identifiers == toset(["grafana.amazonaws.com"])
    )
    error_message = "The Grafana role must be read-only, scoped to Runtime, alert and span logs, and assumable only by this account's workspaces."
  }

  # Publish one dashboard whose panels all report no data explicitly and whose alert panel reads only the restricted group.
  assert {
    condition = (
      length(jsondecode(local.grafana_dashboard_json).panels) == length(local.grafana_panels) &&
      alltrue([for panel in jsondecode(local.grafana_dashboard_json).panels : panel.fieldConfig.defaults.noValue == "No data" && panel.targets[0].queryMode == "Logs"]) &&
      alltrue([for panel in jsondecode(local.grafana_dashboard_json).panels : length(panel.targets[0].logGroups) == (strcontains(panel.targets[0].expression, "$alert") ? 1 : 2)]) &&
      alltrue([for panel in jsondecode(local.grafana_dashboard_json).panels : strcontains(panel.targets[0].expression, "$alert") == (panel.targets[0].logGroups[0].name == aws_cloudwatch_log_group.security_alerts.name)]) &&
      alltrue([for panel in jsondecode(local.grafana_dashboard_json).panels : !strcontains(panel.targets[0].expression, "body.prompt") || panel.targets[0].logGroups[0].name == aws_cloudwatch_log_group.security_alerts.name])
    )
    error_message = "Only the alert-content panel may read the restricted alert group, and every panel must show an explicit no-data state."
  }

  # Link each alert to its prompt on this dashboard and to its trace in X-Ray.
  assert {
    condition = (
      length([for panel in jsondecode(local.grafana_dashboard_json).panels : panel if length(panel.fieldConfig.defaults.links) == 2]) == 1 &&
      one([for panel in jsondecode(local.grafana_dashboard_json).panels : panel if length(panel.fieldConfig.defaults.links) == 2]).fieldConfig.defaults.links[0].url == "/d/agent-guard-genai?var-alert=$${__data.fields[\"attributes.alert.id\"]}&$${__url_time_range}" &&
      strcontains(one([for panel in jsondecode(local.grafana_dashboard_json).panels : panel if length(panel.fieldConfig.defaults.links) == 2]).fieldConfig.defaults.links[1].url, "agent-guard-xray") &&
      jsondecode(local.grafana_dashboard_json).templating.list[0].name == "alert"
    )
    error_message = "Each alert must link to its prompt and trace."
  }

  # Every requested signal has a panel.
  assert {
    condition = alltrue([
      for needle in ["cost.estimated_usd", "duration_ms", "agent_guard.tool_call", "tool.timeouts", "attributes.outcome = \"timeout\"", "guardrail.phase", "guardrail.stage", "session.id", "agent_guard.security_alert", "gen_ai.usage.input_tokens"] :
      anytrue([for panel in local.grafana_panels : strcontains(panel.query, needle)])
    ])
    error_message = "The dashboard must cover cost, delay, tools, timeouts, sessions, guardrail phases and alerts."
  }
}

# Verify an administrator value that is not an Identity Center user ID is rejected before planning.
run "grafana_admin_user_id_rejects_non_ids" {
  command   = plan
  providers = { aws = aws.mocked, aws.grafana = aws.mocked, aws.policy = aws.policy, awscc = awscc, random = random }
  variables {
    environment           = "dev"
    grafana_admin_user_id = "thomas"
  }
  expect_failures = [var.grafana_admin_user_id]
}
