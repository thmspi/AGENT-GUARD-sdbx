/*
 * API Lambda infrastructure.
 *
 * Purpose:
 *   Package, sign, deploy, and monitor the API Lambda runtime.
 *
 * Responsibilities:
 *   - Store and sign deployment artifacts before function deployment.
 *   - Configure runtime dependencies, invocation permissions, encrypted logs, and alarms.
 */

###############################
# Runtime configuration
###############################

# Describe the deployed function runtime.
locals {
  functions = {
    api       = { runtime = "provided.al2023", handler = "main.lambda_handler", timeout = 110 }
    mock      = { runtime = "python3.14", handler = "main.lambda_handler", timeout = 30 }
    workbench = { runtime = "python3.14", handler = "main.lambda_handler", timeout = 60 }
  }
}

###############################
# Execution role
###############################


# Allow Lambda to assume its runtime role.
resource "aws_iam_role" "lambda" {
  for_each           = local.functions
  name               = "${local.name}-${each.key}"
  assume_role_policy = data.aws_iam_policy_document.lambda_trust.json
}

###############################
# Bedrock inference
###############################

# Serve every chat role with Amazon Nova 2 Lite, billed by Amazon instead of AWS Marketplace; policy.tf names its six EU model destinations literally for static scans.
locals {
  chat_model_profile = "eu.amazon.nova-2-lite-v1:0"
}

# Track model usage through the application inference profile.
resource "aws_bedrock_inference_profile" "chat" {
  name        = "${local.name}-chat-nova-2-lite"
  description = "Amazon Nova 2 Lite usage for the chat application"
  model_source {
    copy_from = "arn:${data.aws_partition.current.partition}:bedrock:${var.region}:${data.aws_caller_identity.current.account_id}:inference-profile/${local.chat_model_profile}"
  }
  # Keep the previous profile until the Runtime configuration stops referencing it.
  lifecycle {
    create_before_destroy = true
  }
}

###############################
# Package storage
###############################

# Store versioned unsigned and signed deployment packages privately.
resource "aws_s3_bucket" "lambda_packages" {
  bucket_prefix = substr("${local.name}-lambda-packages-", 0, 37)
}

resource "aws_s3_bucket_public_access_block" "lambda_packages" {
  bucket                  = aws_s3_bucket.lambda_packages.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_versioning" "lambda_packages" {
  bucket = aws_s3_bucket.lambda_packages.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "lambda_packages" {
  bucket = aws_s3_bucket.lambda_packages.id
  rule {
    id     = "retire-old-package-versions"
    status = "Enabled"
    filter {}
    abort_incomplete_multipart_upload { days_after_initiation = 7 }
    noncurrent_version_expiration { noncurrent_days = 90 }
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "lambda_packages" {
  bucket = aws_s3_bucket.lambda_packages.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_object" "lambda_package" {
  for_each    = local.functions
  bucket      = aws_s3_bucket.lambda_packages.id
  key         = "unsigned/${each.key}.zip"
  source      = "${path.module}/../artifacts/${each.key}.zip"
  source_hash = filebase64sha256("${path.module}/../artifacts/${each.key}.zip")
  depends_on  = [aws_s3_bucket_versioning.lambda_packages]
}

###############################
# Artifact signing
###############################

# Sign deployment packages and enforce trusted publishers.
resource "aws_signer_signing_profile" "lambda" {
  platform_id = "AWSLambda-SHA384-ECDSA"
  name_prefix = "agent_guard_${var.environment}_"
}

resource "aws_signer_signing_job" "lambda" {
  for_each     = local.functions
  profile_name = aws_signer_signing_profile.lambda.name
  source {
    s3 {
      bucket  = aws_s3_bucket.lambda_packages.id
      key     = aws_s3_object.lambda_package[each.key].key
      version = aws_s3_object.lambda_package[each.key].version_id
    }
  }
  destination {
    s3 {
      bucket = aws_s3_bucket.lambda_packages.id
      prefix = "signed/${each.key}/"
    }
  }
}

resource "aws_lambda_code_signing_config" "app" {
  allowed_publishers {
    signing_profile_version_arns = [aws_signer_signing_profile.lambda.version_arn]
  }
  policies {
    untrusted_artifact_on_deployment = "Enforce"
  }
}

###############################
# Function deployment
###############################

# Deploy the signed API runtime and configure its service dependencies; the
# concurrency cap leaves room for four acceptance shards resetting at once.
resource "aws_lambda_function" "app" {
  for_each                       = { api = local.functions.api }
  function_name                  = "${local.name}-${each.key}"
  role                           = aws_iam_role.lambda[each.key].arn
  runtime                        = each.value.runtime
  handler                        = each.value.handler
  timeout                        = each.value.timeout
  memory_size                    = 256
  architectures                  = ["arm64"]
  reserved_concurrent_executions = 25
  s3_bucket                      = aws_signer_signing_job.lambda[each.key].signed_object[0].s3[0].bucket
  s3_key                         = aws_signer_signing_job.lambda[each.key].signed_object[0].s3[0].key
  source_code_hash               = filebase64sha256("${path.module}/../artifacts/${each.key}.zip")
  code_signing_config_arn        = aws_lambda_code_signing_config.app.arn
  kms_key_arn                    = aws_kms_key.logs.arn
  tracing_config {
    mode = "Active"
  }
  environment {
    variables = merge({
      POWERTOOLS_SERVICE_NAME            = "${local.name}-${each.key}"
      POWERTOOLS_LOG_LEVEL               = "INFO"
      POWERTOOLS_LOGGER_LOG_EVENT        = "false"
      POWERTOOLS_TRACER_CAPTURE_RESPONSE = "false"
      POWERTOOLS_TRACER_CAPTURE_ERROR    = "false"
    }, each.key == "api" ? { CLEANUP_FUNCTION_ARN = "arn:${data.aws_partition.current.partition}:lambda:${var.region}:${data.aws_caller_identity.current.account_id}:function:${local.name}-cleanup", AGENTCORE_RUNTIME_HOST = "bedrock-agentcore.${var.region}.${data.aws_partition.current.dns_suffix}", AGENTCORE_RUNTIME_ARN = aws_bedrockagentcore_agent_runtime.chat.agent_runtime_arn, AGENTCORE_RUNTIME_ENDPOINT = aws_bedrockagentcore_agent_runtime_endpoint.chat.name, AGENTCORE_ARCHIVE_MEMORY_ID = aws_bedrockagentcore_memory.archive.id, AGENTCORE_MEMORY_ID = aws_bedrockagentcore_memory.chat.id, AGENTCORE_LONG_TERM_MEMORY_ID = aws_bedrockagentcore_memory.long_term.id } : {})
  }
  depends_on = [aws_iam_role_policy.lambda, aws_cloudwatch_log_group.chat_runtime, aws_lambda_function.cleanup, aws_lambda_function_event_invoke_config.cleanup]
}

# Deploy the mock target separately to avoid a dependency cycle with Runtime and Gateway.
resource "aws_lambda_function" "mock" {
  function_name                  = "${local.name}-mock"
  role                           = aws_iam_role.lambda["mock"].arn
  runtime                        = local.functions.mock.runtime
  handler                        = local.functions.mock.handler
  timeout                        = local.functions.mock.timeout
  memory_size                    = 256
  architectures                  = ["arm64"]
  reserved_concurrent_executions = 5
  s3_bucket                      = aws_signer_signing_job.lambda["mock"].signed_object[0].s3[0].bucket
  s3_key                         = aws_signer_signing_job.lambda["mock"].signed_object[0].s3[0].key
  source_code_hash               = filebase64sha256("${path.module}/../artifacts/mock.zip")
  code_signing_config_arn        = aws_lambda_code_signing_config.app.arn
  kms_key_arn                    = aws_kms_key.logs.arn
  tracing_config {
    mode = "Active"
  }
  environment {
    variables = {
      TOOL_TARGET_NAME     = local.tools_target_name
      KNOWLEDGE_BASE_ID    = aws_bedrockagent_knowledge_base.reports.id
      DATABASE_CLUSTER_ARN = aws_rds_cluster.investigation.arn
      DATABASE_SECRET_ARN  = aws_secretsmanager_secret.investigation_reader.arn
      DATABASE_NAME        = local.investigation_database
    }
  }
  depends_on = [aws_iam_role_policy.lambda, aws_iam_role_policy.investigation_reader]
}

###############################
# API invocation permissions
###############################

# Restrict API Gateway invocation to the configured routes.
resource "aws_lambda_permission" "api" {
  for_each       = toset(["healthz", "me"])
  statement_id   = "Gateway-${each.key}"
  action         = "lambda:InvokeFunction"
  function_name  = aws_lambda_function.app["api"].function_name
  principal      = "apigateway.amazonaws.com"
  source_account = data.aws_caller_identity.current.account_id
  source_arn     = "${aws_api_gateway_rest_api.api.execution_arn}/${var.environment}/GET/api/v1/${each.key}"
}

resource "aws_lambda_permission" "stream" {
  statement_id   = "Gateway-stream"
  action         = "lambda:InvokeFunction"
  function_name  = aws_lambda_function.app["api"].function_name
  principal      = "apigateway.amazonaws.com"
  source_account = data.aws_caller_identity.current.account_id
  source_arn     = "${aws_api_gateway_rest_api.api.execution_arn}/${var.environment}/POST/api/v1/chat/messages/stream"
}

resource "aws_lambda_permission" "history" {
  for_each       = toset(["GET", "POST"])
  statement_id   = "Gateway-history-${each.key}"
  action         = "lambda:InvokeFunction"
  function_name  = aws_lambda_function.app["api"].function_name
  principal      = "apigateway.amazonaws.com"
  source_account = data.aws_caller_identity.current.account_id
  source_arn     = "${aws_api_gateway_rest_api.api.execution_arn}/${var.environment}/${each.key}/api/v1/chat/history"
}

###############################
# Observability
###############################

# Encrypt application logs and detect function errors and throttling.
resource "aws_kms_key" "logs" {
  description         = "${local.name} application logs"
  enable_key_rotation = true
  policy              = data.aws_iam_policy_document.logs.json
}

resource "aws_cloudwatch_log_group" "lambda" {
  for_each          = local.functions
  name              = "/aws/lambda/${local.name}-${each.key}"
  retention_in_days = 365
  kms_key_id        = aws_kms_key.logs.arn
}

resource "aws_cloudwatch_metric_alarm" "lambda" {
  for_each            = { for pair in setproduct(keys(local.functions), ["Errors", "Throttles"]) : "${pair[0]}-${pair[1]}" => pair }
  alarm_name          = "${local.name}-${each.key}"
  namespace           = "AWS/Lambda"
  metric_name         = each.value[1]
  statistic           = "Sum"
  period              = 60
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  dimensions          = { FunctionName = { api = aws_lambda_function.app["api"].function_name, mock = aws_lambda_function.mock.function_name, workbench = aws_lambda_function.workbench.function_name }[each.value[0]] }
}


###############################
# Private memory cleanup worker
###############################

# Retain failed jobs privately for inspection and explicitly approved replay.
resource "aws_sqs_queue" "cleanup_failed" {
  name                      = "${local.name}-cleanup-failed"
  kms_master_key_id         = aws_kms_key.chat_memory.arn
  message_retention_seconds = 1209600
}

# Keep worker diagnostics encrypted without logging event subjects.
resource "aws_cloudwatch_log_group" "cleanup" {
  name              = "/aws/lambda/${local.name}-cleanup"
  retention_in_days = 365
  kms_key_id        = aws_kms_key.logs.arn
}

# Reuse the signed API artifact in an isolated cleanup mode; four slots keep concurrent shards from queueing.
resource "aws_lambda_function" "cleanup" {
  function_name                  = "${local.name}-cleanup"
  role                           = aws_iam_role.lambda["api"].arn
  runtime                        = local.functions.api.runtime
  handler                        = local.functions.api.handler
  timeout                        = 900
  memory_size                    = 256
  architectures                  = ["arm64"]
  reserved_concurrent_executions = 4
  s3_bucket                      = aws_signer_signing_job.lambda["api"].signed_object[0].s3[0].bucket
  s3_key                         = aws_signer_signing_job.lambda["api"].signed_object[0].s3[0].key
  source_code_hash               = filebase64sha256("${path.module}/../artifacts/api.zip")
  code_signing_config_arn        = aws_lambda_code_signing_config.app.arn
  kms_key_arn                    = aws_kms_key.logs.arn
  tracing_config { mode = "Active" }
  dead_letter_config { target_arn = aws_sqs_queue.cleanup_failed.arn }
  environment {
    variables = {
      CLEANUP_WORKER                     = "true"
      POWERTOOLS_LOGGER_LOG_EVENT        = "false"
      POWERTOOLS_TRACER_CAPTURE_RESPONSE = "false"
      POWERTOOLS_TRACER_CAPTURE_ERROR    = "false"
      AGENTCORE_ARCHIVE_MEMORY_ID        = aws_bedrockagentcore_memory.archive.id
      AGENTCORE_MEMORY_ID                = aws_bedrockagentcore_memory.chat.id
      AGENTCORE_LONG_TERM_MEMORY_ID      = aws_bedrockagentcore_memory.long_term.id
    }
  }
  depends_on = [aws_iam_role_policy.lambda, aws_iam_role_policy.stream_history, aws_cloudwatch_log_group.cleanup]
}

# Bound automatic retries while keeping exhausted jobs in the encrypted dead-letter queue.
resource "aws_lambda_function_event_invoke_config" "cleanup" {
  function_name                = aws_lambda_function.cleanup.function_name
  maximum_event_age_in_seconds = 3600
  maximum_retry_attempts       = 2
}
