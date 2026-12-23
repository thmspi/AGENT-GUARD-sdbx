/*
 * Governed sandbox and browser tools.
 *
 * Purpose:
 *   Serve execute_python and browse_page through the tool Gateway, so Cedar
 *   policy authorizes every sandbox and browser call per user.
 *
 * Responsibilities:
 *   - Deploy the signed workbench Lambda that alone may drive the interpreter and browser.
 *   - Expose both tools as a Gateway target with fixed input schemas.
 *   - Permit the sandbox to both profiles and the browser to evaluators only.
 */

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
    }
  }
  depends_on = [aws_iam_role_policy.lambda, aws_iam_role_policy.workbench]
}

# Run sessions only on this deployment's isolated interpreter and allowlisted browser.
data "aws_iam_policy_document" "workbench" {
  provider = aws.policy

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
