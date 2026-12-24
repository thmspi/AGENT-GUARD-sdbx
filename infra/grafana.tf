/*
 * Managed Grafana workspace for GenAI monitoring.
 *
 * Purpose:
 *   Give an authorized administrator one dashboard over the Runtime's OpenTelemetry records and traces.
 *
 * Responsibilities:
 *   - Create the workspace in Ireland with IAM Identity Center sign-in and one initial administrator.
 *   - Grant the workspace read-only access to the Runtime telemetry, alert content and traces.
 *   - Publish the CloudWatch and X-Ray data sources and the dashboard during protected apply.
 */

###############################
# Workspace switch
# Nothing here is created until an administrator's Identity Center user ID is supplied.
###############################

locals {
  grafana_enabled = var.grafana_admin_user_id != ""
  # Managed Grafana is not offered in Paris; it queries Paris telemetry across Regions.
  grafana_region = "eu-west-1"
}

###############################
# Data-source access
###############################

# Let Managed Grafana in this account assume the data-source role.
data "aws_iam_policy_document" "grafana_trust" {
  provider = aws.policy

  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["grafana.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [data.aws_caller_identity.current.account_id]
    }
    condition {
      test     = "ArnLike"
      variable = "aws:SourceArn"
      values   = ["arn:${data.aws_partition.current.partition}:grafana:${local.grafana_region}:${data.aws_caller_identity.current.account_id}:/workspaces/*"]
    }
  }
}

# Read Runtime logs, alert content, spans, metrics and traces; nothing can be written.
data "aws_iam_policy_document" "grafana_read" {
  provider = aws.policy

  statement {
    sid = "QueryRuntimeAndAlertLogs"
    actions = [
      "logs:StartQuery",
      "logs:GetQueryResults",
      "logs:StopQuery",
      "logs:GetLogGroupFields",
      "logs:GetLogRecord",
      "logs:GetLogEvents",
      "logs:FilterLogEvents",
      "logs:DescribeLogStreams",
    ]
    resources = [
      local.chat_logs_arn,
      "${local.chat_logs_arn}:*",
      "arn:${data.aws_partition.current.partition}:logs:${var.region}:${data.aws_caller_identity.current.account_id}:log-group:/agent-guard/${local.name}/security-alerts",
      "arn:${data.aws_partition.current.partition}:logs:${var.region}:${data.aws_caller_identity.current.account_id}:log-group:/agent-guard/${local.name}/security-alerts:*",
      "arn:${data.aws_partition.current.partition}:logs:${var.region}:${data.aws_caller_identity.current.account_id}:log-group:aws/spans",
      "arn:${data.aws_partition.current.partition}:logs:${var.region}:${data.aws_caller_identity.current.account_id}:log-group:aws/spans:*",
    ]
  }

  statement {
    sid       = "ListLogGroups"
    actions   = ["logs:DescribeLogGroups"]
    resources = ["*"]
    # Log group discovery does not support resource-level permissions.
  }

  statement {
    sid = "ReadMetricsAlarmsAndTraces"
    actions = [
      "cloudwatch:GetMetricData",
      "cloudwatch:GetMetricStatistics",
      "cloudwatch:ListMetrics",
      "cloudwatch:DescribeAlarms",
      "xray:GetTraceSummaries",
      "xray:BatchGetTraces",
      "xray:GetTraceGraph",
      "xray:GetServiceGraph",
      "xray:GetTimeSeriesServiceStatistics",
      "xray:GetInsightSummaries",
    ]
    resources = ["*"]
    # CloudWatch metric reads and X-Ray trace reads do not support resource-level permissions.
  }
}

# Assume-role identity Grafana uses to query the data sources.
resource "aws_iam_role" "grafana" {
  count              = local.grafana_enabled ? 1 : 0
  name               = "${local.name}-grafana"
  assume_role_policy = data.aws_iam_policy_document.grafana_trust.json
}

# Attach the read-only data-source permissions.
resource "aws_iam_role_policy" "grafana" {
  count  = local.grafana_enabled ? 1 : 0
  role   = aws_iam_role.grafana[0].id
  policy = data.aws_iam_policy_document.grafana_read.json
}

###############################
# Workspace and access
###############################

# Host the dashboard behind IAM Identity Center sign-in with the read-only role.
resource "aws_grafana_workspace" "monitoring" {
  count                    = local.grafana_enabled ? 1 : 0
  provider                 = aws.grafana
  name                     = "${local.name}-monitoring"
  description              = "GenAI observability for the ${var.environment} chat Runtime"
  account_access_type      = "CURRENT_ACCOUNT"
  authentication_providers = ["AWS_SSO"]
  permission_type          = "CUSTOMER_MANAGED"
  role_arn                 = aws_iam_role.grafana[0].arn
  grafana_version          = "12.4"
  data_sources             = ["CLOUDWATCH", "XRAY"]
}

# Make the supplied Identity Center user the workspace administrator.
resource "aws_grafana_role_association" "admin" {
  count        = local.grafana_enabled ? 1 : 0
  provider     = aws.grafana
  workspace_id = aws_grafana_workspace.monitoring[0].id
  role         = "ADMIN"
  user_ids     = [var.grafana_admin_user_id]
}

# Provision data sources and dashboards through the workspace API.
resource "aws_grafana_workspace_service_account" "provisioning" {
  count        = local.grafana_enabled ? 1 : 0
  provider     = aws.grafana
  name         = "${local.name}-provisioning"
  grafana_role = "ADMIN"
  workspace_id = aws_grafana_workspace.monitoring[0].id
}

# Issue a one-hour token for each publication; it is replaced whenever the content changes.
resource "aws_grafana_workspace_service_account_token" "provisioning" {
  count              = local.grafana_enabled ? 1 : 0
  provider           = aws.grafana
  name               = "${local.name}-provisioning"
  service_account_id = aws_grafana_workspace_service_account.provisioning[0].service_account_id
  seconds_to_live    = 3600
  workspace_id       = aws_grafana_workspace.monitoring[0].id
  lifecycle {
    replace_triggered_by = [terraform_data.grafana_content]
  }
}

###############################
# Published content
###############################

# Track the exact dashboard and data-source definitions so a change republishes them.
resource "terraform_data" "grafana_content" {
  count = local.grafana_enabled ? 1 : 0
  input = {
    dashboard  = local.grafana_dashboard_json
    datasource = local.grafana_datasources_json
    endpoint   = aws_grafana_workspace.monitoring[0].endpoint
  }
}

# The API is only reachable with the workspace token, so publication runs only inside approved apply.
resource "terraform_data" "grafana_publish" {
  count = local.grafana_enabled ? 1 : 0
  triggers_replace = {
    content = sha256(terraform_data.grafana_content[0].output.dashboard)
    sources = sha256(terraform_data.grafana_content[0].output.datasource)
    token   = aws_grafana_workspace_service_account_token.provisioning[0].id
  }
  provisioner "local-exec" {
    command = "python3 ../scripts/publish_grafana.py"
    environment = {
      GRAFANA_ENDPOINT    = "https://${aws_grafana_workspace.monitoring[0].endpoint}"
      GRAFANA_TOKEN       = aws_grafana_workspace_service_account_token.provisioning[0].key
      GRAFANA_DASHBOARD   = terraform_data.grafana_content[0].output.dashboard
      GRAFANA_DATASOURCES = terraform_data.grafana_content[0].output.datasource
    }
  }
  depends_on = [aws_grafana_role_association.admin, aws_iam_role_policy.grafana]
}
