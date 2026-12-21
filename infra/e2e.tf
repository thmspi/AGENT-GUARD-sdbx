/*
 * Playground browser acceptance test identities.
 *
 * Purpose:
 *   Provision disposable synthetic accounts with isolated tool permissions.
 *
 * Responsibilities:
 *   - Generate permanent passwords during approved Terraform deployment.
 *   - Store test credentials in encrypted Parameter Store parameters.
 *   - Grant each test user exactly one existing tool permission group.
 */

locals {
  e2e_profiles = var.environment == "playground" ? {
    reader        = "reader"
    evaluator     = "evaluator"
    "reader-2"    = "reader"
    "evaluator-2" = "evaluator"
    "reader-3"    = "reader"
    "evaluator-3" = "evaluator"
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

# Permit the existing read-only planning identity to refresh only the test secrets via SSM.
data "aws_iam_policy_document" "e2e" {
  count                   = var.environment == "playground" ? 1 : 0
  provider                = aws.policy
  source_policy_documents = [data.aws_iam_policy_document.chat_memory.json]

  statement {
    sid       = "ReadSyntheticCredentialsViaSSM"
    actions   = ["kms:Decrypt"]
    resources = ["*"]
    principals {
      type        = "AWS"
      identifiers = [var.e2e_plan_role_arn]
    }
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["ssm.${var.region}.${data.aws_partition.current.dns_suffix}"]
    }
    condition {
      test     = "StringEquals"
      variable = "kms:EncryptionContext:PARAMETER_ARN"
      values   = [for profile in keys(local.e2e_profiles) : "arn:${data.aws_partition.current.partition}:ssm:${var.region}:${data.aws_caller_identity.current.account_id}:parameter/${local.name}/e2e/${profile}"]
    }
  }
}

# Encrypt test credentials with a separate rotating key, scoped to playground.
resource "aws_kms_key" "e2e" {
  count               = var.environment == "playground" ? 1 : 0
  description         = "${local.name} browser acceptance credentials"
  enable_key_rotation = true
  policy              = data.aws_iam_policy_document.e2e[0].json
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
