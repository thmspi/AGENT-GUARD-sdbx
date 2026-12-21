/*
 * Infrastructure input variables.
 *
 * Purpose:
 *   Declare environment and AWS region inputs.
 *
 * Responsibilities:
 *   - Declare the environment and AWS region inputs.
 *   - Validate supported environments and preserve deployment defaults.
 */

variable "environment" {
  type = string
  validation {
    condition     = contains(["dev", "prod", "playground"], var.environment)
    error_message = "Environment must be dev, prod, or playground."
  }
}

variable "region" {
  type    = string
  default = "eu-west-3"
}


variable "e2e_plan_role_arn" {
  type    = string
  default = null
  validation {
    condition     = var.environment != "playground" || can(regex("^arn:[a-z0-9-]+:iam::[0-9]{12}:role/.+$", var.e2e_plan_role_arn))
    error_message = "Playground requires the existing read-only Terraform planning role ARN."
  }
}
