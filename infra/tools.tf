/*
 * Protected synthetic research tools.
 *
 * Purpose:
 *   Enforce user permissions at AgentCore Gateway before invoking synthetic data tools.
 *
 * Responsibilities:
 *   - Define Cognito profiles, encrypted Gateway and Cedar authorization policies.
 *   - Restrict Gateway execution to its policy engine and signed tool Lambdas.
 */

###############################
# User profiles and policy engine
###############################

# Assign profiles administratively; users cannot change group membership themselves.
resource "aws_cognito_user_group" "tools" {
  for_each     = toset(["reader", "evaluator"])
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
    resources = [aws_lambda_function.mock.arn, aws_lambda_function.workbench.arn]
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
