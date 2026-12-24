/*
 * Terraform tooling and provider configuration.
 *
 * Purpose:
 *   Configure Terraform requirements, state backend, AWS provider, and shared context.
 *
 * Responsibilities:
 *   - Pin Terraform and provider requirements and configure the state backend.
 *   - Define providers, shared resource naming, and AWS account context.
 */

###############################
# Terraform and State Backend
###############################

terraform {
  required_version = "~> 1.13.5"
  backend "s3" {
    encrypt      = true
    use_lockfile = true
  }
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.74.0"
    }
    # Publishes Bedrock prompt versions, which the AWS provider does not manage.
    awscc = {
      source  = "hashicorp/awscc"
      version = "1.112.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "3.7.2"
    }
    time = {
      source  = "hashicorp/time"
      version = "0.14.2"
    }
  }
}

###############################
# AWS Provider
###############################

provider "aws" {
  region = var.region
  default_tags {
    tags = { Project = "AGENT-GUARD", Environment = var.environment, ManagedBy = "Terraform" }
  }
}

###############################
# Resource Naming and AWS Context
###############################

locals {
  name = "agent-guard-${var.environment}"
}

data "aws_caller_identity" "current" {}
data "aws_partition" "current" {}

# Publish managed prompt versions through Cloud Control in the deployment region.
provider "awscc" {
  region = var.region
}

# Render policy documents locally; tests replace this provider with an offline configuration.
provider "aws" {
  alias  = "policy"
  region = var.region
}

# Managed Grafana is offered in Ireland, not Paris; the workspace queries Paris telemetry.
provider "aws" {
  alias  = "grafana"
  region = "eu-west-1"
}
