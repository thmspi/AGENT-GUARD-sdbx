/*
 * Managed agent prompts.
 *
 * Purpose:
 *   Publish the orchestrator, research and analysis system instructions through
 *   Bedrock Prompt Management as immutable, retained versions.
 *
 * Responsibilities:
 *   - Keep each role's draft identical to its reviewed template file.
 *   - Publish one version per recorded release and retain earlier releases for rollback.
 *   - Expose the newest release of each role to the AppConfig capability snapshot.
 */

###############################
# Role templates and releases:
# releases.json lists each role's published template hashes, oldest first.
# Append the new hash when a template changes; remove a hash only when no
# active or rollback configuration references its version.
###############################

locals {
  prompt_templates = { for role in ["orchestrator", "research", "analysis"] : role => file("${path.module}/prompts/${role}.txt") }
  prompt_variables = { orchestrator = [], research = ["tools"], analysis = ["tools"] }
  prompt_releases  = jsondecode(file("${path.module}/prompts/releases.json"))
  prompt_versions = merge([
    for role, hashes in local.prompt_releases : {
      for hash in hashes : "${role}-${substr(hash, 0, 16)}" => { role = role, hash = hash }
    }
  ]...)
  prompt_selection = {
    for role, hashes in local.prompt_releases : role => {
      arn     = aws_bedrockagent_prompt.chat[role].arn
      version = awscc_bedrock_prompt_version.chat["${role}-${substr(hashes[length(hashes) - 1], 0, 16)}"].version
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
      condition     = sha256(each.value) == local.prompt_releases[each.key][length(local.prompt_releases[each.key]) - 1]
      error_message = "Record the changed ${each.key} template hash as its newest release in prompts/releases.json."
    }
  }
}

# Snapshot the draft as an immutable version; earlier releases stay available for rollback.
resource "awscc_bedrock_prompt_version" "chat" {
  for_each   = local.prompt_versions
  prompt_arn = aws_bedrockagent_prompt.chat[each.value.role].arn
  # The description is create-only, so a model change republishes every release with the new model.
  description = "sha256:${each.value.hash} model:${local.chat_model_profile}"
  lifecycle {
    create_before_destroy = true
  }
}
