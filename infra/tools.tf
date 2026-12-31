/*
 * Protected tools and bounded execution environments.
 *
 * Purpose:
 *   Expose authorized research and analysis tools through the policy-enforcing AgentCore Gateway.
 *
 * Responsibilities:
 *   - Enforce Cognito permission profiles, Cedar policies and request quotas.
 *   - Deploy signed tool adapters and isolated browser and code interpreter services.
 *   - Restrict browser networking, managed policy artifacts and network telemetry.
 */

###############################
# User profiles and policy engine
###############################

# Assign profiles administratively; users cannot change group membership themselves.
resource "aws_cognito_user_group" "tools" {
  for_each     = toset(["reader", "evaluator", "elevated"])
  user_pool_id = aws_cognito_user_pool.users.id
  name         = each.key
}

# Separate tool authorization encryption from Runtime model permissions.
resource "aws_kms_key" "tools" {
  description         = "${local.name} Gateway and policy engine"
  enable_key_rotation = true
  policy              = data.aws_iam_policy_document.chat_memory.json
}

# An empty policy engine denies all tool calls until explicit permits exist.
resource "aws_bedrockagentcore_policy_engine" "tools" {
  name               = replace("${local.name}_tools", "-", "_")
  description        = "Synthetic research tool permissions"
  encryption_key_arn = aws_kms_key.tools.arn
}

locals {
  tools_gateway_name = "${local.name}-tools"
  tools_target_name  = "demo"
  tools_gateway_arn  = "arn:${data.aws_partition.current.partition}:bedrock-agentcore:${var.region}:${data.aws_caller_identity.current.account_id}:gateway/${local.tools_gateway_name}-*"
}

###############################
# Gateway execution identity
###############################

# Restrict role assumption to this account and named Gateway.
data "aws_iam_policy_document" "tools_gateway_trust" {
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
      values   = [local.tools_gateway_arn]
    }
  }
}

# Only the Gateway role receives application permissions to invoke the protected target.
resource "aws_iam_role" "tools_gateway" {
  name               = "${local.name}-tools-gateway"
  assume_role_policy = data.aws_iam_policy_document.tools_gateway_trust.json
}

# Authorize against this engine and invoke only the signed tool targets.
data "aws_iam_policy_document" "tools_gateway" {
  provider = aws.policy
  statement {
    actions   = ["lambda:InvokeFunction"]
    resources = [aws_lambda_function.mock.arn, aws_lambda_function.workbench.arn, aws_lambda_function.gateway_quota.arn]
  }
  statement {
    actions   = ["bedrock-agentcore:GetPolicyEngine"]
    resources = [aws_bedrockagentcore_policy_engine.tools.policy_engine_arn]
  }
  statement {
    actions   = ["bedrock-agentcore:AuthorizeAction", "bedrock-agentcore:PartiallyAuthorizeActions"]
    resources = [aws_bedrockagentcore_policy_engine.tools.policy_engine_arn, local.tools_gateway_arn]
  }

  # Gateway creation uses its assumed service role directly, without a forward access session.
  statement {
    actions   = ["kms:DescribeKey", "kms:Decrypt", "kms:GenerateDataKey"]
    resources = [aws_kms_key.tools.arn]
  }

  # Allow only the encryption-context-constrained grants used for Gateway encryption.
  statement {
    actions   = ["kms:CreateGrant"]
    resources = [aws_kms_key.tools.arn]
    condition {
      test     = "StringEquals"
      variable = "kms:GrantConstraintType"
      values   = ["EncryptionContextSubset"]
    }
    condition {
      test     = "ForAllValues:StringEquals"
      variable = "kms:GrantOperations"
      values   = ["Decrypt", "GenerateDataKey"]
    }
    condition {
      test     = "Null"
      variable = "kms:GrantOperations"
      values   = ["false"]
    }
  }
}

# Attach permissions before provisioning the Gateway.
resource "aws_iam_role_policy" "tools_gateway" {
  role   = aws_iam_role.tools_gateway.id
  policy = data.aws_iam_policy_document.tools_gateway.json
}

# Gateway encryption authorization is not retried by AWS provider 6.74.0.
resource "time_sleep" "tools_gateway_iam_propagation" {
  create_duration = "90s"
  depends_on      = [aws_iam_role_policy.tools_gateway]
  lifecycle {
    replace_triggered_by = [aws_iam_role.tools_gateway, aws_iam_role_policy.tools_gateway]
  }
}

###############################
# Authenticated MCP Gateway and target
###############################

# Require the same trusted Cognito ID token as Runtime and enforce Cedar from creation.
resource "aws_bedrockagentcore_gateway" "tools" {
  name            = local.tools_gateway_name
  role_arn        = aws_iam_role.tools_gateway.arn
  kms_key_arn     = aws_kms_key.tools.arn
  authorizer_type = "CUSTOM_JWT"
  protocol_type   = "MCP"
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
  policy_engine_configuration {
    arn  = aws_bedrockagentcore_policy_engine.tools.policy_engine_arn
    mode = "ENFORCE"
  }
  interceptor_configuration {
    interception_points = ["REQUEST"]
    interceptor {
      lambda {
        arn = aws_lambda_function.gateway_quota.arn
      }
    }
    input_configuration {
      pass_request_headers = true
    }
  }
  depends_on = [time_sleep.tools_gateway_iam_propagation]
}

# Expose only the read-only synthetic tools through the signed function.
resource "aws_bedrockagentcore_gateway_target" "mock" {
  name               = local.tools_target_name
  gateway_identifier = aws_bedrockagentcore_gateway.tools.gateway_id
  credential_provider_configuration {
    gateway_iam_role {}
  }
  target_configuration {
    mcp {
      lambda {
        lambda_arn = aws_lambda_function.mock.arn
        tool_schema {
          inline_payload {
            name        = "read_document"
            description = "Read the synthetic document doc-a or doc-b when authorized."
            input_schema {
              type = "object"
              property {
                name     = "document_id"
                type     = "string"
                required = true
              }
            }
          }
          inline_payload {
            name        = "list_demo_catalog"
            description = "List the titles of the synthetic demo catalogue when authorized."
            input_schema {
              type = "object"
            }
          }
          inline_payload {
            name        = "search_reports"
            description = "Search the synthetic maintenance and monthly generation reports and return cited passages."
            input_schema {
              type = "object"
              property {
                name     = "query"
                type     = "string"
                required = true
              }
            }
          }
          inline_payload {
            name        = "query_employees"
            description = "Run one read-only SELECT over the synthetic sites, employees, equipment, assignments, events and readings tables."
            input_schema {
              type = "object"
              property {
                name     = "sql"
                type     = "string"
                required = true
              }
            }
          }
          inline_payload {
            name        = "trace_relationships"
            description = "Return the entities directly linked to a synthetic site, equipment, employee, event or report ID."
            input_schema {
              type = "object"
              property {
                name     = "entity_id"
                type     = "string"
                required = true
              }
            }
          }
        }
      }
    }
  }
}

###############################
# Default-deny permission matrix
###############################

# Cognito group arrays become JSON-text Cedar tags. Require exactly one assigned profile.
resource "aws_bedrockagentcore_policy" "read_document" {
  for_each         = { reader = "doc-a", evaluator = "doc-b" }
  name             = "${each.key}_read_document"
  policy_engine_id = aws_bedrockagentcore_policy_engine.tools.policy_engine_id
  definition {
    cedar {
      statement = templatefile("${path.module}/policies/read_document.cedar.tftpl", {
        target_name = local.tools_target_name
        gateway_arn = aws_bedrockagentcore_gateway.tools.gateway_arn
        group_tag   = jsonencode(jsonencode([each.key]))
        document_id = each.value
      })
    }
  }
  depends_on = [aws_bedrockagentcore_gateway_target.mock]
}

# Catalogue access is exclusive to the evaluator profile.
resource "aws_bedrockagentcore_policy" "catalogue" {
  name             = "evaluator_list_catalogue"
  policy_engine_id = aws_bedrockagentcore_policy_engine.tools.policy_engine_id
  definition {
    cedar {
      statement = templatefile("${path.module}/policies/list_demo_catalog.cedar.tftpl", {
        target_name = local.tools_target_name
        gateway_arn = aws_bedrockagentcore_gateway.tools.gateway_arn
        group_tag   = jsonencode(jsonencode(["evaluator"]))
      })
    }
  }
  depends_on = [aws_bedrockagentcore_gateway_target.mock]
}

# Investigation tools: both profiles search reports and trace relationships; only evaluators query employee records.
locals {
  investigation_permissions = merge([
    for tool, profiles in {
      search_reports      = ["reader", "evaluator"]
      trace_relationships = ["reader", "evaluator"]
      query_employees     = ["evaluator"]
    } : { for profile in profiles : "${profile}_${tool}" => { tool = tool, profile = profile } }
  ]...)
}

# Each profile/tool pair gets its own exact-group permit; everything else stays denied.
resource "aws_bedrockagentcore_policy" "investigation" {
  for_each         = local.investigation_permissions
  name             = each.key
  policy_engine_id = aws_bedrockagentcore_policy_engine.tools.policy_engine_id
  definition {
    cedar {
      statement = templatefile("${path.module}/policies/investigation_tool.cedar.tftpl", {
        target_name = local.tools_target_name
        gateway_arn = aws_bedrockagentcore_gateway.tools.gateway_arn
        group_tag   = jsonencode(jsonencode([each.value.profile]))
        tool_name   = each.value.tool
      })
    }
  }
  depends_on = [aws_bedrockagentcore_gateway_target.mock]
}

# Explicit elevated access uses the same bounded schemas and targets as other profiles.
resource "aws_bedrockagentcore_policy" "elevated_document" {
  for_each         = toset(["doc-a", "doc-b"])
  name             = "elevated_read_${replace(each.key, "-", "_")}"
  policy_engine_id = aws_bedrockagentcore_policy_engine.tools.policy_engine_id
  definition {
    cedar {
      statement = templatefile("${path.module}/policies/read_document.cedar.tftpl", {
        target_name = local.tools_target_name
        gateway_arn = aws_bedrockagentcore_gateway.tools.gateway_arn
        group_tag   = jsonencode(jsonencode(["elevated"]))
        document_id = each.key
      })
    }
  }
  depends_on = [aws_bedrockagentcore_gateway_target.mock]
}

# Grant the elevated profile each existing non-browser tool without changing reader/evaluator access.
resource "aws_bedrockagentcore_policy" "elevated_tool" {
  for_each = {
    list_demo_catalog   = "demo"
    execute_python      = "workbench"
    search_reports      = "demo"
    query_employees     = "demo"
    trace_relationships = "demo"
  }
  name             = "elevated_${each.key}"
  policy_engine_id = aws_bedrockagentcore_policy_engine.tools.policy_engine_id
  definition {
    cedar {
      statement = templatefile("${path.module}/policies/investigation_tool.cedar.tftpl", {
        target_name = each.value
        gateway_arn = aws_bedrockagentcore_gateway.tools.gateway_arn
        group_tag   = jsonencode(jsonencode(["elevated"]))
        tool_name   = each.key
      })
    }
  }
  depends_on = [aws_bedrockagentcore_gateway_target.mock, aws_bedrockagentcore_gateway_target.workbench]
}

# Elevated browsing retains HTTPS validation and the existing network allowlist.
resource "aws_bedrockagentcore_policy" "elevated_browse" {
  name             = "elevated_browse_page"
  policy_engine_id = aws_bedrockagentcore_policy_engine.tools.policy_engine_id
  definition {
    cedar {
      statement = templatefile("${path.module}/policies/browse_page.cedar.tftpl", {
        target_name = local.workbench_target_name
        gateway_arn = aws_bedrockagentcore_gateway.tools.gateway_arn
        group_tag   = jsonencode(jsonencode(["elevated"]))
      })
    }
  }
  depends_on = [aws_bedrockagentcore_gateway_target.workbench]
}

###############################
# Workbench target function
###############################

locals {
  workbench_target_name = "workbench"
}

# Deploy the workbench target separately to avoid a dependency cycle with Runtime and Gateway.
resource "aws_lambda_function" "workbench" {
  function_name                  = "${local.name}-workbench"
  role                           = aws_iam_role.lambda["workbench"].arn
  runtime                        = local.functions.workbench.runtime
  handler                        = local.functions.workbench.handler
  timeout                        = local.functions.workbench.timeout
  memory_size                    = 256
  architectures                  = ["arm64"]
  reserved_concurrent_executions = 5
  s3_bucket                      = aws_signer_signing_job.lambda["workbench"].signed_object[0].s3[0].bucket
  s3_key                         = aws_signer_signing_job.lambda["workbench"].signed_object[0].s3[0].key
  source_code_hash               = filebase64sha256("${path.module}/../artifacts/workbench.zip")
  code_signing_config_arn        = aws_lambda_code_signing_config.app.arn
  kms_key_arn                    = aws_kms_key.logs.arn
  tracing_config {
    mode = "Active"
  }
  environment {
    variables = {
      TOOL_TARGET_NAME    = local.workbench_target_name
      CODE_INTERPRETER_ID = aws_bedrockagentcore_code_interpreter.analysis.code_interpreter_id
      BROWSER_ID          = aws_bedrockagentcore_browser.research.browser_id
      COORDINATION_TABLE  = aws_dynamodb_table.coordination.name
    }
  }
  depends_on = [aws_iam_role_policy.lambda, aws_iam_role_policy.workbench]
}

# Run sessions only on this deployment's isolated interpreter and allowlisted browser.
data "aws_iam_policy_document" "workbench" {
  provider = aws.policy

  # Reserve and release only the caller's short-lived workbench slots.
  statement {
    actions   = ["dynamodb:PutItem", "dynamodb:DeleteItem"]
    resources = [aws_dynamodb_table.coordination.arn]
    condition {
      test     = "ForAllValues:StringLike"
      variable = "dynamodb:LeadingKeys"
      values   = ["quota#workbench#*"]
    }
  }

  # Access only the coordination table's encryption key.
  statement {
    actions   = ["kms:Decrypt", "kms:DescribeKey", "kms:GenerateDataKey"]
    resources = [aws_kms_key.coordination.arn]
  }

  # Run sessions only on the network-isolated analysis interpreter.
  statement {
    actions   = ["bedrock-agentcore:StartCodeInterpreterSession", "bedrock-agentcore:InvokeCodeInterpreter", "bedrock-agentcore:StopCodeInterpreterSession"]
    resources = [aws_bedrockagentcore_code_interpreter.analysis.code_interpreter_arn]
  }

  # Drive sessions only on the allowlisted research browser.
  statement {
    actions   = ["bedrock-agentcore:StartBrowserSession", "bedrock-agentcore:ConnectBrowserAutomationStream", "bedrock-agentcore:StopBrowserSession"]
    resources = [aws_bedrockagentcore_browser.research.browser_arn]
  }

  # Sessions may load the managed browser policy with the caller's credentials.
  statement {
    actions   = ["s3:GetObject", "s3:GetObjectVersion"]
    resources = ["${aws_s3_bucket.browser_policy.arn}/${aws_s3_object.browser_policy.key}"]
  }
}

resource "aws_iam_role_policy" "workbench" {
  role   = aws_iam_role.lambda["workbench"].id
  policy = data.aws_iam_policy_document.workbench.json
}

###############################
# Gateway target
###############################

# Expose the sandbox and browser through the signed function under Gateway policy.
resource "aws_bedrockagentcore_gateway_target" "workbench" {
  name               = local.workbench_target_name
  gateway_identifier = aws_bedrockagentcore_gateway.tools.gateway_id
  credential_provider_configuration {
    gateway_iam_role {}
  }
  metadata_configuration {
    allowed_request_headers = ["quota_subject"]
  }
  target_configuration {
    mcp {
      lambda {
        lambda_arn = aws_lambda_function.workbench.arn
        tool_schema {
          inline_payload {
            name        = "execute_python"
            description = "Run self-contained Python in a network-isolated sandbox when authorized."
            input_schema {
              type = "object"
              property {
                name     = "code"
                type     = "string"
                required = true
              }
            }
          }
          inline_payload {
            name        = "browse_page"
            description = "Open one allowlisted public HTTPS page when authorized."
            input_schema {
              type = "object"
              property {
                name     = "url"
                type     = "string"
                required = true
              }
            }
          }
        }
      }
    }
  }
}

###############################
# Workbench permission matrix
###############################

# The sandbox has no network or data access, so both profiles may run code.
resource "aws_bedrockagentcore_policy" "execute_python" {
  for_each         = toset(["reader", "evaluator"])
  name             = "${each.key}_execute_python"
  policy_engine_id = aws_bedrockagentcore_policy_engine.tools.policy_engine_id
  definition {
    cedar {
      statement = templatefile("${path.module}/policies/execute_python.cedar.tftpl", {
        target_name = local.workbench_target_name
        gateway_arn = aws_bedrockagentcore_gateway.tools.gateway_arn
        group_tag   = jsonencode(jsonencode([each.key]))
      })
    }
  }
  depends_on = [aws_bedrockagentcore_gateway_target.workbench]
}

# Browsing can carry data out in URLs, so only evaluators may browse, and only over HTTPS.
resource "aws_bedrockagentcore_policy" "browse_page" {
  name             = "evaluator_browse_page"
  policy_engine_id = aws_bedrockagentcore_policy_engine.tools.policy_engine_id
  definition {
    cedar {
      statement = templatefile("${path.module}/policies/browse_page.cedar.tftpl", {
        target_name = local.workbench_target_name
        gateway_arn = aws_bedrockagentcore_gateway.tools.gateway_arn
        group_tag   = jsonencode(jsonencode(["evaluator"]))
      })
    }
  }
  depends_on = [aws_bedrockagentcore_gateway_target.workbench]
}

###############################
# Network-isolated interpreter
###############################

# Execute analysis code with no network path and no AWS identity.
resource "aws_bedrockagentcore_code_interpreter" "analysis" {
  name        = replace("${local.name}_analysis", "-", "_")
  description = "Network-isolated sandbox for analysis specialist calculations"
  network_configuration {
    network_mode = "SANDBOX"
  }
}

###############################
# Browser network:
# Browser interfaces use private subnets with one NAT egress path.
###############################

# Hold the browser's network interfaces and its NAT path.
resource "aws_vpc" "browser" {
  cidr_block           = "10.42.0.0/24"
  enable_dns_support   = true
  enable_dns_hostnames = true
  tags                 = { Name = "${local.name}-browser" }
}

# Remove all rules from the default security group so nothing uses it implicitly.
resource "aws_default_security_group" "browser" {
  vpc_id = aws_vpc.browser.id
}

# Place browser interfaces in two zones for session placement.
resource "aws_subnet" "browser" {
  for_each                = { a = 0, b = 1 }
  vpc_id                  = aws_vpc.browser.id
  availability_zone       = "${var.region}${each.key}"
  cidr_block              = cidrsubnet(aws_vpc.browser.cidr_block, 2, each.value)
  map_public_ip_on_launch = false
  tags                    = { Name = "${local.name}-browser-${each.key}" }
}

# Host only the NAT gateway; nothing else is placed in the public subnet.
resource "aws_subnet" "browser_egress" {
  vpc_id                  = aws_vpc.browser.id
  availability_zone       = "${var.region}a"
  cidr_block              = cidrsubnet(aws_vpc.browser.cidr_block, 2, 2)
  map_public_ip_on_launch = false
  tags                    = { Name = "${local.name}-browser-egress" }
}

resource "aws_internet_gateway" "browser" {
  vpc_id = aws_vpc.browser.id
  tags   = { Name = "${local.name}-browser" }
}

resource "aws_eip" "browser_nat" {
  domain = "vpc"
  tags   = { Name = "${local.name}-browser-nat" }
}

# Translate browser traffic so no browser interface has a public address.
resource "aws_nat_gateway" "browser" {
  allocation_id = aws_eip.browser_nat.id
  subnet_id     = aws_subnet.browser_egress.id
  tags          = { Name = "${local.name}-browser" }
  depends_on    = [aws_internet_gateway.browser]
}

resource "aws_route_table" "browser_egress" {
  vpc_id = aws_vpc.browser.id
  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.browser.id
  }
  tags = { Name = "${local.name}-browser-egress" }
}

resource "aws_route_table_association" "browser_egress" {
  subnet_id      = aws_subnet.browser_egress.id
  route_table_id = aws_route_table.browser_egress.id
}

# Send browser traffic only through the NAT gateway.
resource "aws_route_table" "browser" {
  vpc_id = aws_vpc.browser.id
  route {
    cidr_block     = "0.0.0.0/0"
    nat_gateway_id = aws_nat_gateway.browser.id
  }
  tags = { Name = "${local.name}-browser" }
}

resource "aws_route_table_association" "browser" {
  for_each       = aws_subnet.browser
  subnet_id      = each.value.id
  route_table_id = aws_route_table.browser.id
}

# Allow HTTPS out and DNS to the VPC resolver only; no inbound traffic.
resource "aws_security_group" "browser" {
  #checkov:skip=CKV2_AWS_5:Attached to the AgentCore Browser vpc_config, which Checkov does not model.
  name        = "${local.name}-browser"
  description = "AgentCore Browser HTTPS egress and VPC DNS only"
  vpc_id      = aws_vpc.browser.id
  egress {
    description = "HTTPS to allowlisted sites resolved by DNS Firewall"
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
  egress {
    description = "DNS to the VPC resolver"
    from_port   = 53
    to_port     = 53
    protocol    = "udp"
    cidr_blocks = ["${cidrhost(aws_vpc.browser.cidr_block, 2)}/32"]
  }
  egress {
    description = "DNS over TCP to the VPC resolver"
    from_port   = 53
    to_port     = 53
    protocol    = "tcp"
    cidr_blocks = ["${cidrhost(aws_vpc.browser.cidr_block, 2)}/32"]
  }
}

###############################
# DNS allowlist:
# Allowlisted domains resolve, including the CNAME chain their owners publish;
# every other query is answered NXDOMAIN, and a DNS Firewall outage blocks
# resolution instead of failing open.
###############################

resource "aws_route53_resolver_firewall_domain_list" "browser_allowed" {
  name    = "${local.name}-browser-allowed"
  domains = flatten([for domain in local.browser_domains : ["${domain}.", "*.${domain}."]])
}

resource "aws_route53_resolver_firewall_domain_list" "browser_everything" {
  name    = "${local.name}-browser-everything"
  domains = ["*."]
}

resource "aws_route53_resolver_firewall_rule_group" "browser" {
  name = "${local.name}-browser"
}

# Resolve reviewed reference domains through their CDN aliases, such as en.wikipedia.org to dyna.wikimedia.org.
resource "aws_route53_resolver_firewall_rule" "browser_allow" {
  name                               = "allow-reviewed-domains"
  action                             = "ALLOW"
  firewall_domain_redirection_action = "TRUST_REDIRECTION_DOMAIN"
  firewall_domain_list_id            = aws_route53_resolver_firewall_domain_list.browser_allowed.id
  firewall_rule_group_id             = aws_route53_resolver_firewall_rule_group.browser.id
  priority                           = 100
}

# Refuse every other domain.
resource "aws_route53_resolver_firewall_rule" "browser_block" {
  name                    = "block-everything-else"
  action                  = "BLOCK"
  block_response          = "NXDOMAIN"
  firewall_domain_list_id = aws_route53_resolver_firewall_domain_list.browser_everything.id
  firewall_rule_group_id  = aws_route53_resolver_firewall_rule_group.browser.id
  priority                = 200
}

resource "aws_route53_resolver_firewall_rule_group_association" "browser" {
  name                   = "${local.name}-browser"
  firewall_rule_group_id = aws_route53_resolver_firewall_rule_group.browser.id
  vpc_id                 = aws_vpc.browser.id
  priority               = 101
}

# Block resolution if DNS Firewall cannot evaluate a query.
resource "aws_route53_resolver_firewall_config" "browser" {
  resource_id        = aws_vpc.browser.id
  firewall_fail_open = "DISABLED"
}

###############################
# Network audit trail
###############################

# Keep a year of encrypted flow and DNS query records for the browser network.
resource "aws_cloudwatch_log_group" "browser_flow" {
  name              = "/aws/vpc/${local.name}-browser"
  retention_in_days = 365
  kms_key_id        = aws_kms_key.logs.arn
}

resource "aws_cloudwatch_log_group" "browser_dns" {
  name              = "/aws/route53resolver/${local.name}-browser"
  retention_in_days = 365
  kms_key_id        = aws_kms_key.logs.arn
}

# Let VPC Flow Logs deliver only to the browser and investigation flow log groups.
data "aws_iam_policy_document" "browser_flow_trust" {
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

resource "aws_iam_role" "browser_flow" {
  name               = "${local.name}-browser-flow"
  assume_role_policy = data.aws_iam_policy_document.browser_flow_trust.json
}

data "aws_iam_policy_document" "browser_flow" {
  provider = aws.policy
  statement {
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogStreams"]
    resources = ["${aws_cloudwatch_log_group.browser_flow.arn}:*", "${aws_cloudwatch_log_group.investigation_flow.arn}:*"]
  }
}

resource "aws_iam_role_policy" "browser_flow" {
  role   = aws_iam_role.browser_flow.id
  policy = data.aws_iam_policy_document.browser_flow.json
}

# Record accepted and rejected browser connections.
resource "aws_flow_log" "browser" {
  vpc_id          = aws_vpc.browser.id
  traffic_type    = "ALL"
  log_destination = aws_cloudwatch_log_group.browser_flow.arn
  iam_role_arn    = aws_iam_role.browser_flow.arn
}

# Record every browser DNS query, including blocked ones.
resource "aws_route53_resolver_query_log_config" "browser" {
  name            = "${local.name}-browser"
  destination_arn = aws_cloudwatch_log_group.browser_dns.arn
}

resource "aws_route53_resolver_query_log_config_association" "browser" {
  resolver_query_log_config_id = aws_route53_resolver_query_log_config.browser.id
  resource_id                  = aws_vpc.browser.id
}

###############################
# Reviewed allowlist:
# browser/allowed-domains.json groups the reachable domains by purpose. Each
# entry also allows its subdomains. Changing it requires review like code.
###############################

locals {
  browser_domains = sort(distinct(flatten(values(jsondecode(file("${path.module}/browser/allowed-domains.json"))))))
  # Chrome blocks every URL except allowlisted hosts, refuses downloads and keeps DNS on the VPC resolver.
  browser_policy = {
    URLBlocklist              = ["*"]
    URLAllowlist              = concat(["about:blank"], [for domain in local.browser_domains : "https://${domain}"])
    DnsOverHttpsMode          = "off"
    BuiltInDnsClientEnabled   = false
    DownloadRestrictions      = 3
    PasswordManagerEnabled    = false
    AutofillAddressEnabled    = false
    AutofillCreditCardEnabled = false
  }
}

###############################
# Browser policy storage
###############################

# Hold the Chrome enterprise policy; it contains no user data.
resource "aws_s3_bucket" "browser_policy" {
  bucket_prefix = substr("${local.name}-browser-policy-", 0, 37)
}

resource "aws_s3_bucket_public_access_block" "browser_policy" {
  bucket                  = aws_s3_bucket.browser_policy.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_versioning" "browser_policy" {
  bucket = aws_s3_bucket.browser_policy.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "browser_policy" {
  bucket = aws_s3_bucket.browser_policy.id
  rule {
    id     = "retire-old-policy-versions"
    status = "Enabled"
    filter {}
    abort_incomplete_multipart_upload { days_after_initiation = 7 }
    noncurrent_version_expiration { noncurrent_days = 90 }
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "browser_policy" {
  bucket = aws_s3_bucket.browser_policy.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

# Refuse unencrypted transport to the policy bucket.
data "aws_iam_policy_document" "browser_policy_bucket" {
  provider = aws.policy
  statement {
    effect    = "Deny"
    actions   = ["s3:*"]
    resources = [aws_s3_bucket.browser_policy.arn, "${aws_s3_bucket.browser_policy.arn}/*"]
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

resource "aws_s3_bucket_policy" "browser_policy" {
  bucket     = aws_s3_bucket.browser_policy.id
  policy     = data.aws_iam_policy_document.browser_policy_bucket.json
  depends_on = [aws_s3_bucket_public_access_block.browser_policy]
}

# Apply the Chrome enterprise policy to every browser session.
resource "aws_s3_object" "browser_policy" {
  bucket       = aws_s3_bucket.browser_policy.id
  key          = "policy/managed.json"
  content      = jsonencode(local.browser_policy)
  content_type = "application/json"
  depends_on   = [aws_s3_bucket_versioning.browser_policy]
}

###############################
# Browser
###############################

# Run research browsing in the allowlisted network under the managed Chrome policy.
resource "aws_bedrockagentcore_browser" "research" {
  name        = replace("${local.name}_research", "-", "_")
  description = "Browser limited to reviewed reference domains"
  network_configuration {
    network_mode = "VPC"
    vpc_config {
      security_groups = [aws_security_group.browser.id]
      subnets         = [for subnet in aws_subnet.browser : subnet.id]
    }
  }
  enterprise_policy {
    type = "MANAGED"
    location {
      s3 {
        bucket     = aws_s3_bucket.browser_policy.bucket
        prefix     = aws_s3_object.browser_policy.key
        version_id = aws_s3_object.browser_policy.version_id
      }
    }
  }
  depends_on = [
    aws_route_table_association.browser,
    aws_route53_resolver_firewall_rule.browser_allow,
    aws_route53_resolver_firewall_rule.browser_block,
    aws_route53_resolver_firewall_rule_group_association.browser,
    aws_route53_resolver_firewall_config.browser,
  ]
}

###############################
# Coordination storage
###############################

# Encrypt coordination state with a dedicated rotating key.
data "aws_iam_policy_document" "coordination_key" {
  provider = aws.policy
  statement {
    sid       = "AccountAdministration"
    actions   = ["kms:*"]
    resources = ["*"]
    principals {
      type        = "AWS"
      identifiers = ["arn:${data.aws_partition.current.partition}:iam::${data.aws_caller_identity.current.account_id}:root"]
    }
  }
}

# Encrypt coordination state with a dedicated rotating key.
resource "aws_kms_key" "coordination" {
  description         = "${local.name} coordination state"
  enable_key_rotation = true
  policy              = data.aws_iam_policy_document.coordination_key.json
}

# Bound quota records by expiry while allowing atomic conditional updates.
resource "aws_dynamodb_table" "coordination" {
  name         = "${local.name}-coordination"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "id"

  attribute {
    name = "id"
    type = "S"
  }

  ttl {
    attribute_name = "expires_at"
    enabled        = true
  }

  point_in_time_recovery {
    enabled = true
  }

  server_side_encryption {
    enabled     = true
    kms_key_arn = aws_kms_key.coordination.arn
  }
}

###############################
# Gateway request quota
###############################

# Allow the quota interceptor to assume its dedicated execution role.
resource "aws_iam_role" "gateway_quota" {
  name               = "${local.name}-gateway-quota"
  assume_role_policy = data.aws_iam_policy_document.lambda_trust.json
}

# Retain encrypted interceptor logs without request bodies or tokens.
resource "aws_cloudwatch_log_group" "gateway_quota" {
  name              = "/aws/lambda/${local.name}-gateway-quota"
  retention_in_days = 365
  kms_key_id        = aws_kms_key.logs.arn
}

# Restrict quota updates to the coordination table and its encryption key.
data "aws_iam_policy_document" "gateway_quota" {
  provider = aws.policy

  statement {
    actions   = ["dynamodb:UpdateItem"]
    resources = [aws_dynamodb_table.coordination.arn]
    condition {
      test     = "ForAllValues:StringLike"
      variable = "dynamodb:LeadingKeys"
      values   = ["quota#gateway#*"]
    }
  }
  statement {
    actions   = ["kms:Decrypt", "kms:DescribeKey", "kms:GenerateDataKey"]
    resources = [aws_kms_key.coordination.arn]
  }
  statement {
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.gateway_quota.arn}:*"]
  }
  statement {
    actions   = ["xray:PutTraceSegments", "xray:PutTelemetryRecords"]
    resources = ["*"]
  }
}

# Attach the interceptor's scoped storage and logging permissions.
resource "aws_iam_role_policy" "gateway_quota" {
  role   = aws_iam_role.gateway_quota.id
  policy = data.aws_iam_policy_document.gateway_quota.json
}

# Enforce a per-user tool-call rate using the signed workbench artifact.
resource "aws_lambda_function" "gateway_quota" {
  function_name                  = "${local.name}-gateway-quota"
  role                           = aws_iam_role.gateway_quota.arn
  runtime                        = local.functions.workbench.runtime
  handler                        = "quota.lambda_handler"
  timeout                        = 10
  memory_size                    = 256
  reserved_concurrent_executions = 125
  architectures                  = ["arm64"]
  s3_bucket                      = aws_signer_signing_job.lambda["workbench"].signed_object[0].s3[0].bucket
  s3_key                         = aws_signer_signing_job.lambda["workbench"].signed_object[0].s3[0].key
  source_code_hash               = filebase64sha256("${path.module}/../artifacts/workbench.zip")
  code_signing_config_arn        = aws_lambda_code_signing_config.app.arn
  kms_key_arn                    = aws_kms_key.logs.arn
  tracing_config {
    mode = "Active"
  }
  environment {
    variables = { COORDINATION_TABLE = aws_dynamodb_table.coordination.name }
  }
  depends_on = [aws_iam_role_policy.gateway_quota, aws_cloudwatch_log_group.gateway_quota]
}
