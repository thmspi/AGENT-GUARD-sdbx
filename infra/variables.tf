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
