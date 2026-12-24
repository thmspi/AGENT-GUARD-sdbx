/*
 * Infrastructure input variables.
 *
 * Purpose:
 *   Declare environment, AWS region and monitoring access inputs.
 *
 * Responsibilities:
 *   - Declare the environment and AWS region inputs.
 *   - Declare the optional Grafana administrator that switches the monitoring workspace on.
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

variable "grafana_admin_user_id" {
  type        = string
  default     = ""
  description = "IAM Identity Center user ID of the Grafana administrator; empty keeps the monitoring workspace off."
  validation {
    condition     = var.grafana_admin_user_id == "" || can(regex("^([0-9a-f]{10}-)?[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", var.grafana_admin_user_id))
    error_message = "Use the Identity Center user ID, for example aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee."
  }
}
