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

###############################
# Mock AWS resources and context
###############################

mock_provider "aws" {
  alias = "mocked"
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
  mock_data "aws_caller_identity" {
    defaults = { account_id = "000000000000" }
  }
  mock_data "aws_partition" {
    defaults = { partition = "aws" }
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
run "dev_security_boundaries" {
  command   = plan
  providers = { aws = aws.mocked, aws.policy = aws.policy }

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
  variables {
    environment = "dev"
  }

  ###############################
  # Identity and runtime
  ###############################

  # Authentication.
  assert {
    condition     = aws_cognito_user_pool.users.admin_create_user_config[0].allow_admin_create_user_only && !aws_cognito_user_pool_client.web.generate_secret
    error_message = "The user pool must be invitation-only with a public app client."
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
      jsondecode(data.aws_iam_policy_document.logs.json).Statement[1].Condition.ArnLike["kms:EncryptionContext:aws:logs:arn"] == "arn:aws:logs:eu-west-3:000000000000:log-group:*agent-guard-dev*" &&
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

  ###############################
  # Chat storage and model access
  ###############################

  # Chat history storage.
  assert {
    condition = (
      aws_dynamodb_table.chat_memory.hash_key == "user_partition_key" &&
      aws_dynamodb_table.chat_memory.range_key == "record_sort_key" &&
      aws_dynamodb_table.chat_memory.billing_mode == "PAY_PER_REQUEST" &&
      aws_dynamodb_table.chat_memory.deletion_protection_enabled &&
      aws_dynamodb_table.chat_memory.point_in_time_recovery[0].enabled &&
      aws_dynamodb_table.chat_memory.server_side_encryption[0].kms_key_arn == aws_kms_key.chat_memory.arn
    )
    error_message = "Chat history must use protected, recoverable, encrypted storage."
  }

  # Chat history routes.
  assert {
    condition = (
      aws_lambda_function.app["api"].environment[0].variables.CHAT_MEMORY_TABLE == aws_dynamodb_table.chat_memory.name &&
      aws_lambda_permission.history["POST"].statement_id == "Gateway-history-POST"
    )
    error_message = "History writes must target the chat table through the authenticated route."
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
      toset(data.aws_iam_policy_document.stream_bedrock.statement[1].resources) == toset([for region in ["eu-central-1", "eu-north-1", "eu-west-1", "eu-west-3"] : "arn:aws:bedrock:${region}::foundation-model/amazon.nova-micro-v1:0"]) &&
      length(data.aws_iam_policy_document.stream_bedrock.statement[1].condition) == 1 &&
      one(data.aws_iam_policy_document.stream_bedrock.statement[1].condition).test == "StringEquals" &&
      one(data.aws_iam_policy_document.stream_bedrock.statement[1].condition).variable == "bedrock:InferenceProfileArn" &&
      toset(one(data.aws_iam_policy_document.stream_bedrock.statement[1].condition).values) == toset([aws_bedrock_inference_profile.chat.arn]) &&
      aws_lambda_function.app["api"].environment[0].variables.BEDROCK_INFERENCE_PROFILE_ARN == aws_bedrock_inference_profile.chat.arn &&
      aws_bedrock_inference_profile.chat.model_source[0].copy_from == "arn:aws:bedrock:eu-west-3:000000000000:inference-profile/eu.amazon.nova-micro-v1:0"
    )
    error_message = "The streaming Lambda must only invoke the Nova Micro profile and its four EU model destinations."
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
  providers = { aws = aws.mocked, aws.policy = aws.policy }
  variables {
    environment = "prod"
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
  providers = { aws = aws.mocked, aws.policy = aws.policy }
  variables {
    environment = "playground"
  }

  # Keep resource names and stage separate from existing environments.
  assert {
    condition     = local.name == "agent-guard-playground" && aws_api_gateway_stage.api.stage_name == "playground" && length(aws_s3_bucket.lambda_packages.bucket_prefix) <= 37
    error_message = "Playground must have its own resource prefix and API stage."
  }

  # Preserve the existing account-level logging owner.
  assert {
    condition     = length(aws_api_gateway_account.logs) == 0
    error_message = "Playground must not change the shared API Gateway logging configuration."
  }
}
