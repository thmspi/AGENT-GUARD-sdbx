/*
 * Managed agent prompts.
 *
 * Purpose:
 *   Publish the orchestrator, research and analysis system instructions through
 *   Bedrock Prompt Management as immutable versions.
 *
 * Responsibilities:
 *   - Keep each role's draft identical to its reviewed template file.
 *   - Publish one immutable version of the reviewed template per role and model.
 *   - Expose that version to the AppConfig capability snapshot.
 */

###############################
# Role templates and releases:
# releases.json records each role's reviewed template hash. Update it with the
# template. A change replaces that role's version; Terraform deletes the old one
# only after the new configuration deployment, including its rollback bake.
###############################

locals {
  prompt_templates = { for role in ["orchestrator", "research", "analysis"] : role => file("${path.module}/prompts/${role}.txt") }
  prompt_variables = { orchestrator = [], research = ["tools"], analysis = ["tools"] }
  prompt_releases  = jsondecode(file("${path.module}/prompts/releases.json"))
  prompt_selection = {
    for role in keys(local.prompt_templates) : role => {
      arn     = aws_bedrockagent_prompt.chat[role].arn
      version = awscc_bedrock_prompt_version.release[role].version
      variant = "default"
    }
  }
}

###############################
# Prompt drafts and published versions
###############################

# Hold each role's editable draft; serving requests only reference published versions.
resource "aws_bedrockagent_prompt" "chat" {
  for_each        = local.prompt_templates
  name            = "${local.name}-${each.key}"
  description     = "${each.key} system instructions for the chat orchestration"
  default_variant = "default"
  variant {
    name          = "default"
    model_id      = aws_bedrock_inference_profile.chat.arn
    template_type = "TEXT"
    template_configuration {
      text {
        text = each.value
        dynamic "input_variable" {
          for_each = local.prompt_variables[each.key]
          content {
            name = input_variable.value
          }
        }
      }
    }
  }
  lifecycle {
    precondition {
      condition     = sha256(each.value) == local.prompt_releases[each.key]
      error_message = "Record the changed ${each.key} template hash in prompts/releases.json."
    }
  }
}

# Snapshot the reviewed draft once per role; versions of one prompt must not be created concurrently.
resource "awscc_bedrock_prompt_version" "release" {
  for_each   = aws_bedrockagent_prompt.chat
  prompt_arn = each.value.arn
  # The description is create-only, so a template or model change publishes a replacement version.
  description = "sha256:${local.prompt_releases[each.key]} model:${local.chat_model_profile}"
  lifecycle {
    create_before_destroy = true
  }
}

# Forget the superseded per-release versions without deleting them; concurrent deletes on one prompt conflict.
removed {
  from = awscc_bedrock_prompt_version.chat
  lifecycle {
    destroy = false
  }
}
