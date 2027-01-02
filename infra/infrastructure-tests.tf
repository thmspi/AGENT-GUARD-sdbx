/*
 * Synthetic infrastructure acceptance tests.
 *
 * Purpose:
 *   Provision isolated playground identities and on-demand end-to-end canaries.
 *
 * Responsibilities:
 *   - Create encrypted browser and canary test credentials with existing permission profiles.
 *   - Isolate canary networking, private artifacts and bounded firewall exemptions.
 *   - Deploy unscheduled flow and load checks with scoped execution permissions.
 */

locals {
  e2e_profiles = var.environment == "playground" ? {
    reader        = "reader"
    evaluator     = "evaluator"
    "reader-2"    = "reader"
    "evaluator-2" = "evaluator"
    "reader-3"    = "reader"
    "evaluator-3" = "evaluator"
    "reader-4"    = "reader"
    "evaluator-4" = "elevated"
  } : {}
}

# Generate strong, independent passwords without embedding credentials in configuration.
resource "random_password" "e2e" {
  for_each    = local.e2e_profiles
  length      = 32
  min_lower   = 1
  min_upper   = 1
  min_numeric = 1
  min_special = 1
}

# Reserve synthetic email identities without delivering invitations to real mailboxes.
resource "aws_cognito_user" "e2e" {
  for_each     = local.e2e_profiles
  user_pool_id = aws_cognito_user_pool.users.id
  username     = "e2e-${each.key}@example.invalid"
  attributes = {
    email = "e2e-${each.key}@example.invalid"
  }
  password       = random_password.e2e[each.key].result
  message_action = "SUPPRESS"
}

# Put each account in its corresponding Cedar authorization profile.
resource "aws_cognito_user_in_group" "e2e" {
  for_each     = local.e2e_profiles
  user_pool_id = aws_cognito_user_pool.users.id
  username     = aws_cognito_user.e2e[each.key].username
  group_name   = aws_cognito_user_group.tools[each.value].name
}

# Encrypt test credentials with a separate rotating key, scoped to playground.
resource "aws_kms_key" "e2e" {
  count               = var.environment == "playground" ? 1 : 0
  description         = "${local.name} browser acceptance credentials"
  enable_key_rotation = true
  policy              = data.aws_iam_policy_document.chat_memory.json
}

# Make generated credentials available only through authorized, decrypted SSM reads.
resource "aws_ssm_parameter" "e2e" {
  for_each   = local.e2e_profiles
  name       = "/${local.name}/e2e/${each.key}"
  type       = "SecureString"
  key_id     = aws_kms_key.e2e[0].arn
  depends_on = [aws_cognito_user_in_group.e2e]
  value = jsonencode({
    email    = "e2e-${each.key}@example.invalid"
    password = random_password.e2e[each.key].result
  })
}

locals {
  # Alternate roles by number so any prefix of the accounts mixes readers and evaluators.
  canary_accounts = local.canary_enabled ? {
    for number in range(1, 101) : format("%s-%03d", number % 2 == 1 ? "reader" : "evaluator", number) => {
      group = number % 2 == 1 ? "reader" : "evaluator"
    }
  } : {}
}

###############################
# Canary accounts:
# One synthetic account per virtual user, separate from the browser acceptance accounts.
###############################

# Generate strong, independent passwords without embedding credentials in configuration.
resource "random_password" "canary" {
  for_each    = local.canary_accounts
  length      = 32
  min_lower   = 1
  min_upper   = 1
  min_numeric = 1
  min_special = 1
}

# Reserve synthetic email identities without delivering invitations to real mailboxes.
resource "aws_cognito_user" "canary" {
  for_each     = local.canary_accounts
  user_pool_id = aws_cognito_user_pool.users.id
  username     = "canary-${each.key}@example.invalid"
  attributes = {
    email = "canary-${each.key}@example.invalid"
  }
  password       = random_password.canary[each.key].result
  message_action = "SUPPRESS"
}

# Give each account exactly one existing tool permission group.
resource "aws_cognito_user_in_group" "canary" {
  for_each     = local.canary_accounts
  user_pool_id = aws_cognito_user_pool.users.id
  username     = aws_cognito_user.canary[each.key].username
  group_name   = aws_cognito_user_group.tools[each.value.group].name
}

# Store credentials encrypted with the playground test key, readable only through SSM.
resource "aws_ssm_parameter" "canary" {
  for_each   = local.canary_accounts
  name       = "/${local.name}/canary/${each.key}"
  type       = "SecureString"
  key_id     = aws_kms_key.e2e[0].arn
  depends_on = [aws_cognito_user_in_group.canary]
  value = jsonencode({
    email    = "canary-${each.key}@example.invalid"
    password = random_password.canary[each.key].result
  })
}

###############################
# Canary network:
# Canary interfaces sit in private subnets whose only default route is one NAT
# gateway, so every canary request leaves from a single known address.
###############################

# Hold the canary's network interfaces and its NAT path.
resource "aws_vpc" "canary" {
  count                = local.canary_enabled ? 1 : 0
  cidr_block           = "10.43.0.0/24"
  enable_dns_support   = true
  enable_dns_hostnames = true
  tags                 = { Name = "${local.name}-canary" }
}

# Remove all rules from the default security group so nothing uses it implicitly.
resource "aws_default_security_group" "canary" {
  count  = local.canary_enabled ? 1 : 0
  vpc_id = aws_vpc.canary[0].id
}

# Place canary interfaces in two zones.
resource "aws_subnet" "canary" {
  for_each                = local.canary_enabled ? { a = 0, b = 1 } : {}
  vpc_id                  = aws_vpc.canary[0].id
  availability_zone       = "${var.region}${each.key}"
  cidr_block              = cidrsubnet(aws_vpc.canary[0].cidr_block, 2, each.value)
  map_public_ip_on_launch = false
  tags                    = { Name = "${local.name}-canary-${each.key}" }
}

# Host only the NAT gateway; nothing else is placed in the public subnet.
resource "aws_subnet" "canary_egress" {
  count                   = local.canary_enabled ? 1 : 0
  vpc_id                  = aws_vpc.canary[0].id
  availability_zone       = "${var.region}a"
  cidr_block              = cidrsubnet(aws_vpc.canary[0].cidr_block, 2, 2)
  map_public_ip_on_launch = false
  tags                    = { Name = "${local.name}-canary-egress" }
}

resource "aws_internet_gateway" "canary" {
  count  = local.canary_enabled ? 1 : 0
  vpc_id = aws_vpc.canary[0].id
  tags   = { Name = "${local.name}-canary" }
}

# Reserve the fixed address that the web firewall exempts from its rate limit.
resource "aws_eip" "canary_nat" {
  count  = local.canary_enabled ? 1 : 0
  domain = "vpc"
  tags   = { Name = "${local.name}-canary-nat" }
}

# Translate canary traffic so no canary interface has a public address.
resource "aws_nat_gateway" "canary" {
  count         = local.canary_enabled ? 1 : 0
  allocation_id = aws_eip.canary_nat[0].id
  subnet_id     = aws_subnet.canary_egress[0].id
  tags          = { Name = "${local.name}-canary" }
  depends_on    = [aws_internet_gateway.canary]
}

resource "aws_route_table" "canary_egress" {
  count  = local.canary_enabled ? 1 : 0
  vpc_id = aws_vpc.canary[0].id
  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.canary[0].id
  }
  tags = { Name = "${local.name}-canary-egress" }
}

resource "aws_route_table_association" "canary_egress" {
  count          = local.canary_enabled ? 1 : 0
  subnet_id      = aws_subnet.canary_egress[0].id
  route_table_id = aws_route_table.canary_egress[0].id
}

# Send canary traffic only through the NAT gateway.
resource "aws_route_table" "canary" {
  count  = local.canary_enabled ? 1 : 0
  vpc_id = aws_vpc.canary[0].id
  route {
    cidr_block     = "0.0.0.0/0"
    nat_gateway_id = aws_nat_gateway.canary[0].id
  }
  tags = { Name = "${local.name}-canary" }
}

resource "aws_route_table_association" "canary" {
  for_each       = aws_subnet.canary
  subnet_id      = each.value.id
  route_table_id = aws_route_table.canary[0].id
}

# Allow HTTPS out only; DNS uses the VPC resolver, which security groups do not filter.
resource "aws_security_group" "canary" {
  #checkov:skip=CKV2_AWS_5:Attached to the canary vpc_config, which Checkov does not model.
  count       = local.canary_enabled ? 1 : 0
  name        = "${local.name}-canary"
  description = "Canary HTTPS egress only"
  vpc_id      = aws_vpc.canary[0].id
  egress {
    description = "HTTPS to the application, Cognito and AWS APIs"
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

# Keep a year of encrypted flow records for the only network that bypasses the rate limit.
resource "aws_cloudwatch_log_group" "canary_flow" {
  count             = local.canary_enabled ? 1 : 0
  name              = "/aws/vpc/${local.name}-canary"
  retention_in_days = 365
  kms_key_id        = aws_kms_key.logs.arn
}

# Let VPC Flow Logs deliver only to the canary flow log group.
data "aws_iam_policy_document" "canary_flow_trust" {
  provider = aws.policy
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["vpc-flow-logs.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [data.aws_caller_identity.current.account_id]
    }
  }
}

resource "aws_iam_role" "canary_flow" {
  count              = local.canary_enabled ? 1 : 0
  name               = "${local.name}-canary-flow"
  assume_role_policy = data.aws_iam_policy_document.canary_flow_trust.json
}

data "aws_iam_policy_document" "canary_flow" {
  provider = aws.policy
  count    = local.canary_enabled ? 1 : 0
  statement {
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogStreams"]
    resources = ["${aws_cloudwatch_log_group.canary_flow[0].arn}:*"]
  }
}

resource "aws_iam_role_policy" "canary_flow" {
  count  = local.canary_enabled ? 1 : 0
  role   = aws_iam_role.canary_flow[0].id
  policy = data.aws_iam_policy_document.canary_flow[0].json
}

# Record accepted and rejected canary connections.
resource "aws_flow_log" "canary" {
  count           = local.canary_enabled ? 1 : 0
  vpc_id          = aws_vpc.canary[0].id
  traffic_type    = "ALL"
  log_destination = aws_cloudwatch_log_group.canary_flow[0].arn
  iam_role_arn    = aws_iam_role.canary_flow[0].arn
}

###############################
# Rate-limit exemption:
# Only the canary NAT address skips the per-IP rate limit in frontend.tf; every
# managed rule group still inspects its requests.
###############################

# Hold the single canary egress address.
resource "aws_wafv2_ip_set" "canary" {
  count              = local.canary_enabled ? 1 : 0
  region             = "us-east-1"
  name               = "${local.name}-canary"
  scope              = "CLOUDFRONT"
  ip_address_version = "IPV4"
  addresses          = ["${aws_eip.canary_nat[0].public_ip}/32"]
}

###############################
# Canary code and results storage
###############################

# Hold canary code and run artifacts; results expire and nothing is public.
resource "aws_s3_bucket" "canary" {
  count         = local.canary_enabled ? 1 : 0
  bucket_prefix = substr("${local.name}-canary-", 0, 37)
}

resource "aws_s3_bucket_public_access_block" "canary" {
  count                   = local.canary_enabled ? 1 : 0
  bucket                  = aws_s3_bucket.canary[0].id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_versioning" "canary" {
  count  = local.canary_enabled ? 1 : 0
  bucket = aws_s3_bucket.canary[0].id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "canary" {
  count  = local.canary_enabled ? 1 : 0
  bucket = aws_s3_bucket.canary[0].id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

# Expire run artifacts after a month and retire superseded code versions.
resource "aws_s3_bucket_lifecycle_configuration" "canary" {
  count  = local.canary_enabled ? 1 : 0
  bucket = aws_s3_bucket.canary[0].id
  rule {
    id     = "expire-results"
    status = "Enabled"
    filter {
      prefix = "results/"
    }
    abort_incomplete_multipart_upload { days_after_initiation = 7 }
    expiration { days = 30 }
  }
  rule {
    id     = "retire-old-code"
    status = "Enabled"
    filter {
      prefix = "code/"
    }
    abort_incomplete_multipart_upload { days_after_initiation = 7 }
    noncurrent_version_expiration { noncurrent_days = 30 }
  }
}

# Refuse unencrypted transport to the canary bucket.
data "aws_iam_policy_document" "canary_bucket" {
  provider = aws.policy
  count    = local.canary_enabled ? 1 : 0
  statement {
    effect    = "Deny"
    actions   = ["s3:*"]
    resources = [aws_s3_bucket.canary[0].arn, "${aws_s3_bucket.canary[0].arn}/*"]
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

resource "aws_s3_bucket_policy" "canary" {
  count      = local.canary_enabled ? 1 : 0
  bucket     = aws_s3_bucket.canary[0].id
  policy     = data.aws_iam_policy_document.canary_bucket[0].json
  depends_on = [aws_s3_bucket_public_access_block.canary]
}

# Upload the approved canary package built from infra/canary.
resource "aws_s3_object" "canary_code" {
  count       = local.canary_enabled ? 1 : 0
  bucket      = aws_s3_bucket.canary[0].id
  key         = "code/canary.zip"
  source      = "${path.module}/../artifacts/canary.zip"
  source_hash = filebase64sha256("${path.module}/../artifacts/canary.zip")
  depends_on  = [aws_s3_bucket_versioning.canary]
}

locals {
  canary_enabled = var.environment == "playground"
  canary_runtime = "syn-nodejs-5.5"
  canaries = local.canary_enabled ? {
    # Load starts users over two minutes: Bedrock GetPrompt allows 10 requests per second per account.
    flows = { users = 2, max_prompts = 40, min_success = 100, timeout = 300, memory = 1024, ramp = 0 }
    load  = { users = 100, max_prompts = 1000, min_success = 95, timeout = 840, memory = 2048, ramp = 120 }
  } : {}
}

###############################
# Canary execution role:
# Write run artifacts, run in the VPC and read only the canary credentials.
###############################

data "aws_iam_policy_document" "canary_trust" {
  provider = aws.policy
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [data.aws_caller_identity.current.account_id]
    }
  }
}

# Let the canary function assume its role.
resource "aws_iam_role" "canary" {
  count              = local.canary_enabled ? 1 : 0
  name               = "${local.name}-canary"
  assume_role_policy = data.aws_iam_policy_document.canary_trust.json
}

# Grant the AWS-managed logging and network interface permissions Lambda needs inside a VPC.
resource "aws_iam_role_policy_attachment" "canary_vpc" {
  count      = local.canary_enabled ? 1 : 0
  role       = aws_iam_role.canary[0].name
  policy_arn = "arn:${data.aws_partition.current.partition}:iam::aws:policy/service-role/AWSLambdaVPCAccessExecutionRole"
}

data "aws_iam_policy_document" "canary" {
  provider = aws.policy
  count    = local.canary_enabled ? 1 : 0
  statement {
    actions   = ["s3:PutObject"]
    resources = ["${aws_s3_bucket.canary[0].arn}/results/*"]
  }
  statement {
    actions   = ["s3:GetBucketLocation"]
    resources = [aws_s3_bucket.canary[0].arn]
  }
  # Synthetics resolves the artifact bucket region and requires this account-level read.
  statement {
    actions   = ["s3:ListAllMyBuckets"]
    resources = ["*"]
  }
  statement {
    actions = ["ssm:GetParametersByPath"]
    resources = [
      "arn:${data.aws_partition.current.partition}:ssm:${var.region}:${data.aws_caller_identity.current.account_id}:parameter/${local.name}/canary",
      "arn:${data.aws_partition.current.partition}:ssm:${var.region}:${data.aws_caller_identity.current.account_id}:parameter/${local.name}/canary/*",
    ]
  }
  statement {
    actions   = ["kms:Decrypt"]
    resources = [aws_kms_key.e2e[0].arn]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["ssm.${var.region}.amazonaws.com"]
    }
  }
  # Synthetics publishes SuccessPercent and Duration for each run; PutMetricData has no resource ARN.
  statement {
    actions   = ["cloudwatch:PutMetricData"]
    resources = ["*"]
    condition {
      test     = "StringEquals"
      variable = "cloudwatch:namespace"
      values   = ["CloudWatchSynthetics"]
    }
  }
}

resource "aws_iam_role_policy" "canary" {
  count  = local.canary_enabled ? 1 : 0
  role   = aws_iam_role.canary[0].id
  policy = data.aws_iam_policy_document.canary[0].json
}

###############################
# On-demand flow and load canaries
###############################

# Run the scripted chat flows once per start, from inside the canary VPC.
resource "aws_synthetics_canary" "this" {
  for_each             = local.canaries
  name                 = "${local.name}-${each.key}"
  artifact_s3_location = "s3://${aws_s3_bucket.canary[0].id}/results/${each.key}/"
  execution_role_arn   = aws_iam_role.canary[0].arn
  handler              = "index.handler"
  runtime_version      = local.canary_runtime
  s3_bucket            = aws_s3_object.canary_code[0].bucket
  s3_key               = aws_s3_object.canary_code[0].key
  s3_version           = aws_s3_object.canary_code[0].version_id
  start_canary         = false
  delete_lambda        = true

  schedule {
    expression = "rate(0 minute)"
  }
  run_config {
    timeout_in_seconds = each.value.timeout
    memory_in_mb       = each.value.memory
    environment_variables = {
      BASE_URL            = "https://${aws_cloudfront_distribution.web.domain_name}"
      USER_POOL_ID        = aws_cognito_user_pool.users.id
      CLIENT_ID           = aws_cognito_user_pool_client.web.id
      CREDENTIALS_PATH    = "/${local.name}/canary/"
      CONCURRENCY         = tostring(each.value.users)
      MAX_TOTAL_PROMPTS   = tostring(each.value.max_prompts)
      RAMP_SECONDS        = tostring(each.value.ramp)
      MIN_SUCCESS_PERCENT = tostring(each.value.min_success)
      SCENARIOS           = "all"
    }
  }
  vpc_config {
    subnet_ids         = [for subnet in aws_subnet.canary : subnet.id]
    security_group_ids = [aws_security_group.canary[0].id]
  }
  depends_on = [
    aws_iam_role_policy.canary,
    aws_iam_role_policy_attachment.canary_vpc,
    aws_route_table_association.canary,
  ]
}

output "canary_names" {
  description = "Names of the synthetic canaries deployed in this environment."
  value       = [for canary in aws_synthetics_canary.this : canary.name]
}
